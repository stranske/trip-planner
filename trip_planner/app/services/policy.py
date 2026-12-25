from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from trip_planner.app.services.auth import AuthenticatedUser
from trip_planner.business import (
    ApprovalRequirement,
    PolicyConstraintSet,
    PolicyEvaluationResult,
    PolicyFailureReason,
    ProposalCostSummary,
    SelectedOptionSummary,
    TravelerContext,
    TripPlanProposal,
)
from trip_planner.integrations.tpp import (
    BaseTPPIntegrationClient,
    HTTPTPPIntegrationClient,
    OrganizationContextSnapshot,
    PolicyConstraintImport,
    PolicyFreshness,
    TPPCorrelationId,
    TPPPolicyRequirement,
    TPPPolicySyncService,
    TPPRequestEnvelope,
    TPPResponseEnvelope,
    TPPTransportError,
)
from trip_planner.integrations.tpp.policy_sync import parse_policy_requirements
from trip_planner.persistence.models.policy import PersistedPolicyState
from trip_planner.persistence.models.trip import PersistedTrip


class WorkspacePolicyNotFoundError(ValueError):
    """Raised when workspace policy state or trip ownership is missing."""


class PersistedPolicyStateValidationError(ValueError):
    """Raised when stored policy JSON can no longer satisfy the policy contract."""


def _current_utc_time() -> datetime:
    return datetime.now(UTC)


def _isoformat(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _owner_profile_id(record: PersistedTrip) -> str:
    if record.mode == "business" and record.business_profile_id:
        return record.business_profile_id
    if record.leisure_profile_id:
        return record.leisure_profile_id
    return f"profile:{record.trip_id}:{record.mode}"


def _get_owned_trip_record(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
) -> PersistedTrip:
    record = db_session.scalar(
        select(PersistedTrip)
        .where(PersistedTrip.trip_id == trip_id)
        .where(PersistedTrip.user_id == user.user_id)
    )
    if record is None:
        raise WorkspacePolicyNotFoundError(f"Trip '{trip_id}' was not found.")
    return record


def _get_latest_policy_state(
    db_session: Session,
    *,
    trip_id: str,
    user_id: str,
) -> PersistedPolicyState | None:
    return db_session.scalar(
        select(PersistedPolicyState)
        .where(PersistedPolicyState.trip_id == trip_id)
        .where(PersistedPolicyState.user_id == user_id)
        .order_by(PersistedPolicyState.updated_at.desc())
    )


def _required_tpp_trip_date(value: str | None, field_name: str) -> str:
    if not value:
        raise ValueError(f"Live TPP policy sync requires trip {field_name}.")
    return value


def _tpp_trip_plan_payload(record: PersistedTrip, *, user: AuthenticatedUser) -> dict[str, Any]:
    primary_regions = [region for region in record.primary_regions if region]
    if not primary_regions:
        raise ValueError("Live TPP policy sync requires at least one primary region.")
    return {
        "trip_id": record.trip_id,
        "traveler_name": user.display_name,
        "traveler_role": "business traveler",
        "department": _owner_profile_id(record),
        "destination": ", ".join(primary_regions),
        "destination_city": primary_regions[0],
        "departure_date": _required_tpp_trip_date(record.start_date, "start_date"),
        "return_date": _required_tpp_trip_date(record.end_date, "end_date"),
        "purpose": record.summary or record.title,
        "transportation_mode": "mixed",
        "expected_costs": {},
        "estimated_cost": 0,
        "status": "draft",
        "expense_breakdown": {},
        "selected_providers": {},
        "validation_results": [],
        "approval_history": [],
        "exception_requests": [],
    }


class _PassiveTPPClient(BaseTPPIntegrationClient):
    def __init__(self, response: TPPResponseEnvelope) -> None:
        self.response = response

    def execute(self, request: TPPRequestEnvelope) -> TPPResponseEnvelope:
        return self.response


def _resolve_policy_response(
    request: TPPRequestEnvelope,
    response_payload: dict[str, Any] | None,
    *,
    trip_plan_payload: dict[str, Any],
) -> TPPResponseEnvelope:
    if response_payload is not None:
        return TPPResponseEnvelope.from_dict(response_payload)
    live_request = request
    if not isinstance(request.payload.get("trip_plan"), dict):
        live_request = TPPRequestEnvelope(
            operation=request.operation,
            request_id=request.request_id,
            correlation_id=request.correlation_id,
            payload={**request.payload, "trip_plan": trip_plan_payload},
            transport_pattern=request.transport_pattern,
            organization_id=request.organization_id,
            trip_id=request.trip_id,
            proposal_id=request.proposal_id,
            submitted_at=request.submitted_at,
            metadata=dict(request.metadata),
        )
    return HTTPTPPIntegrationClient().fetch_policy_constraints(live_request)


def _is_effectively_stale(
    imported: PolicyConstraintImport,
    *,
    reference_time: str | datetime | None = None,
) -> bool:
    ref = _current_utc_time() if reference_time is None else reference_time
    return imported.is_stale(ref)


def _effective_sync_status(
    imported: PolicyConstraintImport,
    *,
    reference_time: str | datetime | None = None,
) -> str:
    if imported.freshness.status == "invalidated" or imported.freshness.invalidated_at is not None:
        return "invalidated"
    if _is_effectively_stale(imported, reference_time=reference_time):
        return "stale"
    return imported.freshness.status


def _summarize_policy_import(
    imported: PolicyConstraintImport,
    *,
    reference_time: str | datetime | None = None,
) -> dict[str, Any]:
    constraint_set = imported.constraint_set
    org = imported.organization_context
    freshness = imported.freshness
    ref = _current_utc_time() if reference_time is None else reference_time
    stale = _is_effectively_stale(imported, reference_time=ref)
    effective_status = _effective_sync_status(imported, reference_time=ref)
    return {
        "policy_id": constraint_set.policy_id,
        "organization_id": constraint_set.organization_id,
        "policy_version": constraint_set.policy_version,
        "policy_status": org.policy_status,
        "contract_version": org.contract_version,
        "compatible_with_planner_cache": org.compatible_with_planner_cache,
        "booking_requirements": [requirement.to_dict() for requirement in org.booking_requirements],
        "blocking_issues": [requirement.to_dict() for requirement in org.blocking_issues],
        "sync_status": effective_status,
        "is_stale": stale,
        "required_booking_channels": list(constraint_set.required_booking_channels),
        "approval_triggers": list(org.approval_triggers),
        "documentation_rules": list(constraint_set.documentation_rules),
        "allowed_exception_types": list(constraint_set.allowed_exception_types),
        "fresh_until": freshness.fresh_until,
        "captured_at": freshness.captured_at,
    }


def _proposal_from_import(
    record: PersistedTrip, imported: PolicyConstraintImport
) -> TripPlanProposal:
    notes = [
        f"Imported policy {imported.constraint_set.policy_id} v{imported.constraint_set.policy_version}.",
        (
            "Final proposal submission is available from the workspace Policy tab; imported policy"
            " snapshots remain advisory until a traveler submits the selected scenario."
        ),
    ]
    if imported.constraint_set.documentation_rules:
        notes.append(
            "Required documentation: " + ", ".join(imported.constraint_set.documentation_rules)
        )
    return TripPlanProposal(
        proposal_id=f"proposal-preview:{record.trip_id}",
        trip_id=record.trip_id,
        mode="business",
        traveler_context=TravelerContext(
            employee_type="employee",
            traveler_experience="occasional",
            home_airport="policy-import",
            loyalty_programs=[],
            mobility_or_access_needs=[],
        ),
        selected_options=[
            SelectedOptionSummary(
                category="policy_constraints",
                option_id=f"policy-preview:{record.trip_id}",
                label="Imported policy constraint set",
                vendor=imported.organization_id,
                booking_channel=(
                    imported.constraint_set.required_booking_channels[0]
                    if imported.constraint_set.required_booking_channels
                    else "policy-sync"
                ),
                estimated_cost=None,
                justification_refs=[f"policy-state:{record.trip_id}"],
            )
        ],
        cost_summary=ProposalCostSummary(
            currency="USD",
            total_estimated_cost=0.0,
            category_estimates={},
            notes=[
                (
                    "Cost summary is not populated for imported policy snapshots;"
                    " submit the selected scenario to produce a costed proposal."
                )
            ],
        ),
        approval_notes=notes,
        constraint_set_id=imported.constraint_set.policy_id,
    )


def _policy_evaluation_from_import(
    record: PersistedTrip,
    imported: PolicyConstraintImport,
    *,
    reference_time: str | datetime | None = None,
) -> PolicyEvaluationResult:
    stale = _is_effectively_stale(imported, reference_time=reference_time)
    approval_requirements = [
        ApprovalRequirement(role="manager", reason=f"Review trigger: {trigger}", mandatory=True)
        for trigger in imported.organization_context.approval_triggers
    ]
    failure_reasons: list[PolicyFailureReason] = []
    notes = [
        f"Imported {imported.constraint_set.policy_id} for organization {imported.organization_id}.",
        "Constraint storage is local to planning; final compliance decisions remain external.",
    ]
    compliance_score = 1.0
    status = "compliant"

    if not imported.organization_context.compatible_with_planner_cache:
        status = "policy_unavailable"
        compliance_score = 0.25
        failure_reasons.append(
            PolicyFailureReason(
                code="incompatible_policy_cache",
                message=(
                    "TPP reports that this policy snapshot is incompatible with the planner "
                    "cache; the stored policy state was not replaced."
                ),
                severity="blocking",
                related_category="policy_sync",
            )
        )
        notes.append("TPP policy cache compatibility check failed; refresh is required.")
    elif (
        imported.organization_context.policy_status == "fail"
        or imported.organization_context.blocking_issues
    ):
        status = "non_compliant"
        compliance_score = 0.0
        blocking_issues = imported.organization_context.blocking_issues
        if not blocking_issues:
            failure_reasons.append(
                PolicyFailureReason(
                    code="tpp_policy_failed",
                    message="TPP reported a blocking policy failure without a rule-level reason.",
                    severity="blocking",
                    related_category="policy_sync",
                )
            )
        else:
            failure_reasons.extend(
                PolicyFailureReason(
                    code=issue.code,
                    message=issue.summary,
                    severity="blocking",
                    related_category="policy_sync",
                )
                for issue in blocking_issues
            )
        if imported.organization_context.policy_status == "fail":
            notes.append("TPP reported a failing policy verdict.")
        else:
            notes.append(
                "TPP reported blocking policy issues while preserving the upstream pass verdict."
            )
    elif stale:
        status = "non_compliant"
        compliance_score = 0.35
        failure_reasons.append(
            PolicyFailureReason(
                code="stale_policy_snapshot",
                message="Stored policy inputs are stale or invalidated and should be refreshed before submission.",
                severity="blocking",
                related_category="policy_sync",
            )
        )
    elif approval_requirements:
        compliance_score = 0.82
        notes.append(
            "Approval-readiness remains active because the imported policy defines approval triggers."
        )

    if not record.start_date or not record.end_date:
        compliance_score = min(compliance_score, 0.65)
        failure_reasons.append(
            PolicyFailureReason(
                code="trip_window_incomplete",
                message="Trip dates should be finalized before the approval packet is treated as complete.",
                severity="warning",
                related_category="trip_frame",
            )
        )
    if not record.primary_regions:
        compliance_score = min(compliance_score, 0.65)
        failure_reasons.append(
            PolicyFailureReason(
                code="trip_region_missing",
                message="Primary travel regions are missing from the persisted trip frame.",
                severity="warning",
                related_category="trip_frame",
            )
        )

    if imported.constraint_set.required_booking_channels:
        notes.append(
            "Approved booking channels: "
            + ", ".join(imported.constraint_set.required_booking_channels)
        )
    if imported.constraint_set.documentation_rules:
        notes.append(
            "Documentation rules: " + ", ".join(imported.constraint_set.documentation_rules)
        )

    return PolicyEvaluationResult(
        evaluation_id=f"policy-eval:{record.trip_id}:{imported.constraint_set.policy_id}",
        proposal_id=f"proposal-preview:{record.trip_id}",
        status=status,
        approval_requirements=approval_requirements,
        failure_reasons=failure_reasons,
        preferred_alternatives=[],
        exception_guidance=(
            ["Refresh the policy import before preparing a final approval packet."]
            if stale
            else [
                "Use the stored constraint set as planning guidance until proposal submission is wired."
            ]
        ),
        notes=notes,
        compliance_score=compliance_score,
    )


def _normalize_json_object(payload: object) -> dict[str, Any]:
    if isinstance(payload, dict):
        return dict(payload)
    return {}


def _normalize_string_list(payload: object) -> list[str]:
    if not isinstance(payload, list):
        return []
    return [value for value in payload if isinstance(value, str) and value]


def _normalize_policy_requirements(
    payload: object, *, field_name: str
) -> list[TPPPolicyRequirement]:
    try:
        return parse_policy_requirements(payload, field_name)
    except ValueError as error:
        raise PersistedPolicyStateValidationError(str(error)) from error


def _optional_policy_requirements_payload(organization_context: dict[str, Any], key: str) -> object:
    """Default only absent persisted requirements; preserve malformed values for validation."""

    value = organization_context.get(key)
    return [] if value is None else value


def _normalize_constraint_set_payload(record: PersistedPolicyState) -> dict[str, Any]:
    constraint_set = _normalize_json_object(record.constraint_set)
    return {
        "policy_id": str(constraint_set.get("policy_id") or record.policy_id),
        "organization_id": str(constraint_set.get("organization_id") or record.organization_id),
        "policy_version": str(constraint_set.get("policy_version") or record.policy_version),
        "required_booking_channels": _normalize_string_list(
            constraint_set.get("required_booking_channels")
        ),
        "airfare_rules": _normalize_json_object(constraint_set.get("airfare_rules")),
        "lodging_rules": _normalize_json_object(constraint_set.get("lodging_rules")),
        "ground_transport_rules": _normalize_json_object(
            constraint_set.get("ground_transport_rules")
        ),
        "meal_rules": _normalize_json_object(constraint_set.get("meal_rules")),
        "budget_rules": _normalize_json_object(constraint_set.get("budget_rules")),
        "approval_rules": _normalize_string_list(constraint_set.get("approval_rules")),
        "documentation_rules": _normalize_string_list(constraint_set.get("documentation_rules")),
        "allowed_exception_types": _normalize_string_list(
            constraint_set.get("allowed_exception_types")
        ),
    }


def _normalize_organization_context_payload(record: PersistedPolicyState) -> dict[str, Any]:
    organization_context = _normalize_json_object(record.organization_context)
    comparable_requirements_payload = organization_context.get("comparable_requirements")
    comparable_requirements: dict[str, int] = {}
    if comparable_requirements_payload is not None:
        if not isinstance(comparable_requirements_payload, dict):
            raise PersistedPolicyStateValidationError("comparable_requirements must be an object")
        for key, value in comparable_requirements_payload.items():
            if not isinstance(key, str) or not key:
                raise PersistedPolicyStateValidationError(
                    "comparable_requirements must use non-empty string keys"
                )
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise PersistedPolicyStateValidationError(
                    "comparable_requirements counts must be non-negative integers"
                )
            comparable_requirements[key] = value
    blocking_issues_payload = _optional_policy_requirements_payload(
        organization_context, "blocking_issues"
    )
    if organization_context.get("policy_status") is not None:
        # Preserve the explicit upstream verdict for validation and display. Evaluation
        # independently honors blocking issues, even when this verdict says pass.
        policy_status = str(organization_context.get("policy_status"))
    elif blocking_issues_payload:
        # Blocking issues without an explicit TPP verdict must not be treated as pass.
        # The sentinel is invalid for OrganizationContextSnapshot and routes through
        # the existing validation failure path as policy_unavailable.
        policy_status = "policy_unavailable"
    else:
        policy_status = "pass"
    return {
        "organization_id": str(
            organization_context.get("organization_id") or record.organization_id
        ),
        "policy_status": policy_status,
        "contract_version": str(organization_context.get("contract_version") or "2026-04-11"),
        "compatible_with_planner_cache": organization_context.get(
            "compatible_with_planner_cache", True
        ),
        "booking_requirements": _normalize_policy_requirements(
            _optional_policy_requirements_payload(organization_context, "booking_requirements"),
            field_name="organization_context.booking_requirements",
        ),
        "blocking_issues": _normalize_policy_requirements(
            _optional_policy_requirements_payload(organization_context, "blocking_issues"),
            field_name="organization_context.blocking_issues",
        ),
        "approved_channels": _normalize_string_list(organization_context.get("approved_channels")),
        "comparable_requirements": comparable_requirements,
        "documentation_rules": _normalize_string_list(
            organization_context.get("documentation_rules")
        ),
        "approval_triggers": _normalize_string_list(organization_context.get("approval_triggers")),
        "comfort_preferences": _normalize_json_object(
            organization_context.get("comfort_preferences")
        ),
        "class_of_service_limits": _normalize_json_object(
            organization_context.get("class_of_service_limits")
        ),
        "metadata": _normalize_json_object(organization_context.get("metadata")),
    }


def _normalize_freshness_payload(record: PersistedPolicyState) -> dict[str, Any]:
    freshness = _normalize_json_object(record.freshness)
    return {
        "snapshot_version": str(freshness.get("snapshot_version") or record.policy_version),
        "captured_at": str(freshness.get("captured_at") or record.imported_at),
        "fresh_until": (
            freshness.get("fresh_until") if isinstance(freshness.get("fresh_until"), str) else None
        ),
        "invalidated_at": (
            freshness.get("invalidated_at")
            if isinstance(freshness.get("invalidated_at"), str)
            else None
        ),
        "invalidation_reason": (
            freshness.get("invalidation_reason")
            if isinstance(freshness.get("invalidation_reason"), str)
            else None
        ),
        "status": str(freshness.get("status") or record.sync_status or "current"),
    }


def _serialize_policy_state(
    record: PersistedPolicyState,
    *,
    effective_sync_status: str | None = None,
) -> dict[str, Any]:
    freshness = _normalize_freshness_payload(record)
    sync_status = effective_sync_status or record.sync_status
    if effective_sync_status is not None:
        freshness["status"] = effective_sync_status
    return {
        "policy_state_id": record.policy_state_id,
        "trip_id": record.trip_id,
        "owner_profile_id": record.owner_profile_id,
        "source_kind": record.source_kind,
        "source_request_id": record.source_request_id,
        "source_correlation_id": record.source_correlation_id,
        "policy_id": record.policy_id,
        "organization_id": record.organization_id,
        "policy_version": record.policy_version,
        "sync_status": sync_status,
        "imported_at": record.imported_at,
        "constraint_set": _normalize_constraint_set_payload(record),
        "organization_context": _normalize_organization_context_payload(record),
        "freshness": freshness,
        "raw_payload": _normalize_json_object(record.raw_payload),
        "tags": list(record.tags),
        "notes": list(record.notes),
    }


def _build_workspace_policy_payload(
    *,
    trip_record: PersistedTrip,
    policy_record: PersistedPolicyState,
    reference_time: str | datetime | None = None,
) -> dict[str, Any]:
    ref = _current_utc_time() if reference_time is None else reference_time
    try:
        imported = PolicyConstraintImport(
            constraint_set=PolicyConstraintSet(**_normalize_constraint_set_payload(policy_record)),
            organization_context=OrganizationContextSnapshot(
                **_normalize_organization_context_payload(policy_record)
            ),
            freshness=PolicyFreshness(**_normalize_freshness_payload(policy_record)),
            source_request_id=policy_record.source_request_id,
            source_correlation_id=policy_record.source_correlation_id,
            raw_payload=_normalize_json_object(policy_record.raw_payload),
        )
    except ValueError as error:
        return _invalid_policy_state_payload(
            trip_record=trip_record,
            policy_record=policy_record,
            error=PersistedPolicyStateValidationError(str(error)),
        )
    effective_status = _effective_sync_status(imported, reference_time=ref)
    proposal = _proposal_from_import(trip_record, imported)
    policy_evaluation = _policy_evaluation_from_import(
        trip_record,
        imported,
        reference_time=ref,
    )
    return {
        "policy_state": _serialize_policy_state(
            policy_record,
            effective_sync_status=effective_status,
        ),
        "proposal": proposal.to_dict(),
        "policy_evaluation": policy_evaluation.to_dict(),
        "summary": _summarize_policy_import(imported, reference_time=ref),
    }


def _invalid_policy_state_payload(
    *,
    trip_record: PersistedTrip,
    policy_record: PersistedPolicyState,
    error: PersistedPolicyStateValidationError,
) -> dict[str, Any]:
    """Expose invalid stored policy data as an explicit unavailable evaluation."""

    failure = PolicyFailureReason(
        code="invalid_persisted_policy_state",
        message=(
            "Stored TPP policy requirements are invalid and cannot be used for compliance "
            f"evaluation: {error}"
        ),
        severity="blocking",
        related_category="policy_sync",
    )
    evaluation = PolicyEvaluationResult(
        evaluation_id=f"policy-eval:{trip_record.trip_id}:{policy_record.policy_id}",
        proposal_id=f"proposal-preview:{trip_record.trip_id}",
        status="policy_unavailable",
        failure_reasons=[failure],
        exception_guidance=["Refresh the policy import before preparing a final approval packet."],
        notes=["The stored policy state failed validation and was not silently degraded."],
        compliance_score=0.0,
    )
    return {
        "policy_state": {
            "policy_state_id": policy_record.policy_state_id,
            "policy_id": policy_record.policy_id,
            "organization_id": policy_record.organization_id,
            "policy_version": policy_record.policy_version,
            "sync_status": policy_record.sync_status,
            "organization_context": _normalize_json_object(policy_record.organization_context),
        },
        "proposal": None,
        "policy_evaluation": evaluation.to_dict(),
        "summary": {
            "policy_id": policy_record.policy_id,
            "organization_id": policy_record.organization_id,
            "status": "policy_state_invalid",
            "validation_error": str(error),
        },
    }


def _transport_error_details(error: TPPTransportError, *, source: str) -> dict[str, Any]:
    return {
        "source": source,
        "error_code": error.error_code,
        "status_code": error.status_code,
        "retryable": error.retryable,
        "message": str(error),
    }


def _should_use_stored_policy_fallback(error: TPPTransportError) -> bool:
    return error.error_code in {"breaker_open", "timeout"}


def _build_stored_policy_fallback_payload(
    *,
    trip_record: PersistedTrip,
    policy_record: PersistedPolicyState,
    error: TPPTransportError,
) -> dict[str, Any]:
    payload = _build_workspace_policy_payload(
        trip_record=trip_record,
        policy_record=policy_record,
    )
    summary = dict(payload["summary"])
    if error.error_code == "breaker_open":
        fallback_reason = (
            "Live TPP policy sync circuit breaker is open; the workspace is rendering "
            "stored-policy posture until the reset window."
        )
    else:
        fallback_reason = (
            "Live TPP policy sync timed out; the workspace is rendering stored-policy "
            "posture until the next retry."
        )
    summary.update(
        {
            "status": "stored_policy_fallback",
            "fallback_reason": fallback_reason,
            "transport_error": _transport_error_details(
                error,
                source="workspace_policy_sync",
            ),
        }
    )
    payload["summary"] = summary
    return payload


def policy_ranking_constraint_set(
    policy_context: dict[str, Any] | None,
) -> PolicyConstraintSet | None:
    """Supply booking-channel rules to ranking only when stored policy is current and valid."""
    if not policy_context:
        return None
    summary = policy_context.get("summary") or {}
    if summary.get("status") == "policy_state_invalid" or summary.get("is_stale") is True:
        return None
    policy_state = policy_context.get("policy_state")
    if not isinstance(policy_state, dict):
        return None
    if policy_state.get("sync_status") != "current":
        return None
    freshness = policy_state.get("freshness")
    if not isinstance(freshness, dict) or freshness.get("status") != "current":
        return None
    constraint_payload = policy_state.get("constraint_set")
    if not isinstance(constraint_payload, dict):
        return None
    try:
        return PolicyConstraintSet(**constraint_payload)
    except ValueError:
        return None


def get_workspace_policy_payload(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
) -> dict[str, Any]:
    trip_record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    policy_record = _get_latest_policy_state(
        db_session,
        trip_id=trip_id,
        user_id=user.user_id,
    )
    if policy_record is None:
        return {
            "policy_state": None,
            "proposal": None,
            "policy_evaluation": None,
            "summary": {"trip_id": trip_id, "status": "missing"},
        }
    return _build_workspace_policy_payload(
        trip_record=trip_record,
        policy_record=policy_record,
    )


def build_policy_sync_request(
    record: PersistedTrip, *, user: AuthenticatedUser, organization_id: str
) -> dict[str, Any]:
    """Build the TPP fetch request for a trip, server-side.

    The traveller cannot be expected to hand-assemble a TPPRequestEnvelope, and the
    frontend must never be the thing that decides what policy applies. Everything here
    is derived from the persisted trip.
    """

    return TPPRequestEnvelope(
        operation="fetch_policy_constraints",
        request_id=f"policy-sync:{uuid4().hex}",
        correlation_id=TPPCorrelationId.from_value(f"policy-sync:{record.trip_id}"),
        payload={"trip_plan": _tpp_trip_plan_payload(record, user=user)},
        transport_pattern="sync",
        organization_id=organization_id,
        trip_id=record.trip_id,
        proposal_id=None,
        submitted_at=_current_utc_time().isoformat(),
        metadata={"source": "workspace_policy_sync"},
    ).to_dict()


class PolicyConfigurationError(ValueError):
    """The deployment is missing configuration the traveller cannot supply.

    Distinguished from a normal ValueError because its message names a config key and
    contains no user data, so it is safe — and necessary — to show the operator rather
    than replacing it with a correlation id.
    """


def resolve_configured_organization_id() -> str:
    """The organization whose travel policy applies, from deployment config.

    Deployment-level, not per-trip: a traveller should never be asked to type an
    organization id, and the UI must not be the thing that decides what policy applies.
    """

    organization_id = os.getenv("TPP_ORGANIZATION_ID", "").strip()
    if not organization_id:
        msg = (
            "No organization is configured for policy sync. Set TPP_ORGANIZATION_ID "
            "so the planner knows whose travel policy applies."
        )
        raise PolicyConfigurationError(msg)
    return organization_id


def sync_workspace_policy_from_tpp(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
) -> dict[str, Any]:
    """Fetch this trip's policy from TPP and persist it as the workspace policy state.

    This is the step that was missing: `policy_state` stayed absent for every trip, so
    the approval path could never begin. No verdict is accepted from the caller.
    """

    trip_record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    resolved_organization = resolve_configured_organization_id()
    return import_workspace_policy_constraints(
        db_session,
        user=user,
        trip_id=trip_id,
        request_payload=build_policy_sync_request(
            trip_record, user=user, organization_id=resolved_organization
        ),
        response_payload=None,
        source_kind="tpp_sync",
        tags=["workspace-sync"],
        notes=["Synced from the workspace Policy tab."],
    )


def import_workspace_policy_constraints(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    request_payload: dict[str, Any],
    response_payload: dict[str, Any] | None,
    source_kind: str,
    tags: list[str],
    notes: list[str],
) -> dict[str, Any]:
    trip_record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    if trip_record.mode != "business":
        raise ValueError("Only business trips can import workspace policy constraints.")

    request = TPPRequestEnvelope.from_dict(request_payload)
    existing = _get_latest_policy_state(
        db_session,
        trip_id=trip_id,
        user_id=user.user_id,
    )
    try:
        response = _resolve_policy_response(
            request,
            response_payload,
            trip_plan_payload=(
                _tpp_trip_plan_payload(trip_record, user=user) if response_payload is None else {}
            ),
        )
    except TPPTransportError as error:
        if (
            response_payload is None
            and existing is not None
            and _should_use_stored_policy_fallback(error)
        ):
            return _build_stored_policy_fallback_payload(
                trip_record=trip_record,
                policy_record=existing,
                error=error,
            )
        raise

    imported = TPPPolicySyncService(_PassiveTPPClient(response)).import_policy_constraints(request)
    if existing is not None and not imported.organization_context.compatible_with_planner_cache:
        preserved = _build_workspace_policy_payload(
            trip_record=trip_record,
            policy_record=existing,
        )
        preserved["policy_evaluation"] = _policy_evaluation_from_import(
            trip_record, imported
        ).to_dict()
        preserved["summary"] = {
            **_summarize_policy_import(imported),
            "status": "cache_incompatible",
            "fallback_reason": (
                "TPP rejected the planner cache version, so the stored policy state remains "
                "unchanged until a compatible snapshot is available."
            ),
        }
        return preserved
    now = _current_utc_time()
    imported_at = _isoformat(now)
    policy_state_id = (
        existing.policy_state_id if existing is not None else f"policy-state:{trip_id}"
    )

    record = existing or PersistedPolicyState(
        policy_state_id=policy_state_id,
        trip_id=trip_id,
        user_id=user.user_id,
        owner_profile_id=_owner_profile_id(trip_record),
        source_kind=source_kind,
        source_request_id=imported.source_request_id,
        source_correlation_id=imported.source_correlation_id,
        policy_id=imported.constraint_set.policy_id,
        organization_id=imported.organization_id,
        policy_version=imported.constraint_set.policy_version,
        sync_status=imported.freshness.status,
        imported_at=imported_at,
        constraint_set=imported.constraint_set.to_dict(),
        organization_context=imported.organization_context.to_dict(),
        freshness=imported.freshness.to_dict(),
        raw_payload=imported.raw_payload,
        tags=[],
        notes=[],
    )
    record.owner_profile_id = _owner_profile_id(trip_record)
    record.source_kind = source_kind
    record.source_request_id = imported.source_request_id
    record.source_correlation_id = imported.source_correlation_id
    record.policy_id = imported.constraint_set.policy_id
    record.organization_id = imported.organization_id
    record.policy_version = imported.constraint_set.policy_version
    record.sync_status = imported.freshness.status
    record.imported_at = imported_at
    record.constraint_set = imported.constraint_set.to_dict()
    record.organization_context = imported.organization_context.to_dict()
    record.freshness = imported.freshness.to_dict()
    record.raw_payload = imported.raw_payload
    record.tags = list(dict.fromkeys([*record.tags, *tags]))
    record.notes = list(
        dict.fromkeys(
            [
                *record.notes,
                *notes,
                "Persisted policy storage is limited to imported constraint sets and readiness context.",
                "Proposal submission and final policy evaluation remain separate later workflow stages.",
            ]
        )
    )

    if existing is None:
        db_session.add(record)

    trip_record.policy_state_id = policy_state_id
    trip_record.updated_at = now
    db_session.commit()
    db_session.refresh(record)
    return _build_workspace_policy_payload(
        trip_record=trip_record,
        policy_record=record,
        reference_time=now,
    )
