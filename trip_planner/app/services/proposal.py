from __future__ import annotations

import logging
import math
import os
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, TypeGuard
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from trip_planner._option_contracts import MoneyRange
from trip_planner.app.schemas.proposal import (
    WorkspaceProposalHandoffResponse,
    WorkspaceProposalPrefillFields,
)
from trip_planner.app.services.auth import AuthenticatedUser
from trip_planner.app.services.trip_prices import (
    COMPONENT_LABELS,
    airfare_amount,
    comparison_evidence_url,
    policy_price_evidence,
    read_trip_prices_for_owner,
)
from trip_planner.business import (
    ExceptionRequest,
    PolicyEvaluationResult,
    TripPlanProposal,
)
from trip_planner.business.policy_contracts import (
    ComparableOption,
    ProposalCostSummary,
    SelectedOptionSummary,
)
from trip_planner.business.profile import TravelerContext
from trip_planner.integrations.tpp import (
    BaseTPPIntegrationClient,
    EvaluationResultIngestionError,
    HTTPTPPIntegrationClient,
    PolicyReoptimizationContext,
    TPPConfigurationError,
    TPPContractError,
    TPPCorrelationId,
    TPPErrorRecord,
    TPPEvaluationResultIngestionService,
    TPPExecutionStatus,
    TPPProposalSubmissionService,
    TPPReoptimizationService,
    TPPRequestEnvelope,
    TPPResponseEnvelope,
    TPPRetryMetadata,
    TPPTransportError,
    tpp_transport_error_from_exception,
)
from trip_planner.integrations.tpp.portal_handoff import (
    PORTAL_HANDOFF_SCHEMA_VERSION,
    build_portal_fields,
    portal_action_url,
    snapshot_hash,
)
from trip_planner.integrations.tpp.portal_receipt_client import OwnerPortalReceiptClient
from trip_planner.integrations.tpp.reoptimization import REOPTIMIZATION_SOURCE_LABELS
from trip_planner.itinerary.search import itinerary_bundle_id_from_scenario_id
from trip_planner.persistence.models.account import UserAccount
from trip_planner.persistence.models.policy import PersistedPolicyState
from trip_planner.persistence.models.proposal import PersistedProposalState
from trip_planner.persistence.models.trip import PersistedTrip
from trip_planner.persistence.models.trip_price import PersistedTripPrice
from trip_planner.state import ScenarioVersion

logger = logging.getLogger(__name__)
_PORTAL_PREFILL_FIELDS = TypeAdapter(WorkspaceProposalPrefillFields)


class WorkspaceProposalNotFoundError(ValueError):
    """Raised when workspace proposal state or trip ownership is missing."""


class WorkspacePolicyMissingForSubmissionError(ValueError):
    """The trip must have a synced policy before proposal submission."""


class WorkspacePolicyStaleForSubmissionError(ValueError):
    """The stored trip policy is stale, invalidated, or invalid and must be refreshed."""


class WorkspaceProposalRouteUnavailableError(ValueError):
    """The requested route, or every measured route, has been rejected."""


class WorkspaceProposalHandoffNotReadyError(ValueError):
    """The saved proposal does not yet have a verdict-bound portal handoff."""


class WorkspaceProposalHandoffStaleError(ValueError):
    """Trip facts changed after the saved verdict that authorized the handoff."""


def _require_unchanged_portal_traveler(db_session: Session, *, user: AuthenticatedUser) -> None:
    """Re-read the persisted name rather than trusting the request's identity snapshot."""
    current_name = db_session.scalar(
        select(UserAccount.display_name).where(UserAccount.user_id == user.user_id)
    )
    if current_name != user.display_name:
        raise WorkspaceProposalHandoffStaleError(
            "Traveler facts changed during portal preparation. Run the policy check again."
        )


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
        raise WorkspaceProposalNotFoundError(f"Trip '{trip_id}' was not found.")
    return record


def _get_latest_proposal_state(
    db_session: Session,
    *,
    trip_id: str,
    user_id: str,
) -> PersistedProposalState | None:
    return db_session.scalar(
        select(PersistedProposalState)
        .where(PersistedProposalState.trip_id == trip_id)
        .where(PersistedProposalState.user_id == user_id)
        .order_by(PersistedProposalState.updated_at.desc())
    )


_UNSET_POLICY_STATE: Any = object()


def _get_latest_policy_record(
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


def _normalize_policy_requirement_items(items: Any) -> list[dict[str, str]]:
    if not isinstance(items, list):
        return []
    normalized: list[dict[str, str]] = []
    for item in items:
        raw = item.to_dict() if hasattr(item, "to_dict") else item
        if not isinstance(raw, dict):
            continue
        raw_severity = str(raw.get("severity") or "").strip().lower()
        if raw_severity == "error":
            severity = "blocking"
        elif raw_severity:
            severity = raw_severity
        else:
            severity = "warning"
        normalized.append(
            {
                "code": str(raw.get("code") or ""),
                "summary": str(raw.get("summary") or ""),
                "severity": severity,
            }
        )
    return normalized


def _mapping_copy(source: dict[str, Any], key: str) -> dict[str, Any]:
    value = source.get(key)
    return deepcopy(dict(value)) if isinstance(value, dict) else {}


def _list_copy(source: dict[str, Any], key: str) -> list[Any]:
    value = source.get(key)
    return list(value) if isinstance(value, list) else []


def _normalized_policy_status(org_context: dict[str, Any], blocking_issues: list[Any]) -> str:
    raw_status = org_context.get("policy_status")
    if raw_status is not None and str(raw_status):
        return str(raw_status)
    return "policy_unavailable" if blocking_issues else "pass"


def _policy_rules_evidence(
    constraint_set: dict[str, Any],
    org_context: dict[str, Any],
) -> dict[str, Any]:
    blocking_issues = _normalize_policy_requirement_items(org_context.get("blocking_issues"))
    return {
        "required_booking_channels": _list_copy(constraint_set, "required_booking_channels"),
        "airfare_rules": _mapping_copy(constraint_set, "airfare_rules"),
        "lodging_rules": _mapping_copy(constraint_set, "lodging_rules"),
        "ground_transport_rules": _mapping_copy(constraint_set, "ground_transport_rules"),
        "meal_rules": _mapping_copy(constraint_set, "meal_rules"),
        "budget_rules": _mapping_copy(constraint_set, "budget_rules"),
        "approval_rules": _list_copy(constraint_set, "approval_rules"),
        "documentation_rules": _list_copy(constraint_set, "documentation_rules"),
        "allowed_exception_types": _list_copy(constraint_set, "allowed_exception_types"),
        "policy_status": _normalized_policy_status(org_context, blocking_issues),
        "approved_channels": _list_copy(org_context, "approved_channels"),
        "organization_documentation_rules": _list_copy(org_context, "documentation_rules"),
        "comparable_requirements": _mapping_copy(org_context, "comparable_requirements"),
        "comfort_preferences": _mapping_copy(org_context, "comfort_preferences"),
        "class_of_service_limits": _mapping_copy(org_context, "class_of_service_limits"),
        "booking_requirements": _normalize_policy_requirement_items(
            org_context.get("booking_requirements")
        ),
        "blocking_issues": blocking_issues,
        "approval_triggers": _list_copy(org_context, "approval_triggers"),
    }


def _policy_record_fields(
    policy_record: PersistedPolicyState | dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], str, str, str]:
    if isinstance(policy_record, dict):
        constraint_set = _mapping_copy(policy_record, "constraint_set")
        org_context = _mapping_copy(policy_record, "organization_context")
        organization_id = str(
            policy_record.get("organization_id") or constraint_set.get("organization_id") or ""
        )
        policy_id = str(policy_record.get("policy_id") or constraint_set.get("policy_id") or "")
        policy_version = str(
            policy_record.get("policy_version") or constraint_set.get("policy_version") or ""
        )
        return constraint_set, org_context, organization_id, policy_id, policy_version
    constraint_set = dict(policy_record.constraint_set or {})
    org_context = dict(policy_record.organization_context or {})
    organization_id = str(
        policy_record.organization_id or constraint_set.get("organization_id") or ""
    )
    policy_id = str(policy_record.policy_id or constraint_set.get("policy_id") or "")
    policy_version = str(policy_record.policy_version or constraint_set.get("policy_version") or "")
    return constraint_set, org_context, organization_id, policy_id, policy_version


def policy_context_evidence(
    policy_record: PersistedPolicyState | dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Stable snapshot of the policy identity and rules a proposal verdict covers.

    Freshness windows, sync timestamps, and request identifiers are excluded so a
    freshness-only policy refresh preserves an existing verdict.
    """

    if policy_record is None:
        return None
    constraint_set, org_context, organization_id, policy_id, policy_version = _policy_record_fields(
        policy_record
    )
    if not organization_id and not policy_id and not policy_version:
        return None
    return {
        "organization_id": organization_id,
        "policy_id": policy_id,
        "policy_version": policy_version,
        "rules": _policy_rules_evidence(constraint_set, org_context),
    }


def _retained_evaluation_history(
    existing: PersistedProposalState | None,
) -> list[dict[str, Any]]:
    """Keep prior evaluated proposal snapshots when a trip is resubmitted."""

    if existing is None:
        return []
    history = [
        deepcopy(entry)
        for entry in (existing.proposal_payload.get("evaluation_history") or [])
        if isinstance(entry, dict)
    ]
    evaluation_result = dict((existing.evaluation_record or {}).get("evaluation_result") or {})
    if evaluation_result:
        history.append(
            {
                "proposal_id": existing.proposal_id,
                "proposal_version": existing.proposal_version,
                "execution_id": existing.execution_id,
                "evaluation_status": existing.evaluation_status,
                "evaluation_result": deepcopy(evaluation_result),
                "policy_context": deepcopy(existing.proposal_payload.get("policy_context")),
            }
        )
    return history


def _policy_context_matches_current(
    db_session: Session,
    *,
    proposal_state: PersistedProposalState,
    policy_state: Any = _UNSET_POLICY_STATE,
) -> tuple[bool, dict[str, Any] | None, dict[str, Any] | None]:
    evaluated_policy = proposal_state.proposal_payload.get("policy_context")
    current_source = (
        _get_latest_policy_record(
            db_session,
            trip_id=proposal_state.trip_id,
            user_id=proposal_state.user_id,
        )
        if policy_state is _UNSET_POLICY_STATE
        else policy_state
    )
    current_policy = policy_context_evidence(current_source)
    if not isinstance(evaluated_policy, dict):
        if current_policy is None:
            return True, None, None
        return False, None, current_policy
    return evaluated_policy == current_policy, deepcopy(evaluated_policy), current_policy


PUBLIC_PROPOSAL_SUMMARY_KEYS: frozenset[str] = frozenset(
    {
        "submission_summary",
        "submission_outcome",
        "submission_blocking_codes",
        "evaluation_result_status",
        "approval_ready",
        "comparable_count",
        "highlights",
        "follow_up_status",
        "follow_up_title",
        "follow_up_summary",
        "follow_up",
        "recheck_required",
        "recheck_reason",
        "historical_evaluation_status",
    }
)


def public_policy_trip_limit(policy_context: Any) -> dict[str, Any] | None:
    """Extract only the public numeric trip limit and rule id from a policy context."""

    if not isinstance(policy_context, dict):
        return None
    rules = policy_context.get("rules")
    budget_rules = (
        rules.get("budget_rules") if isinstance(rules, dict) else policy_context.get("budget_rules")
    )
    if not isinstance(budget_rules, dict):
        return None
    amount = budget_rules.get("max_trip_total_usd")
    if (
        isinstance(amount, bool)
        or not isinstance(amount, (int, float))
        or not math.isfinite(amount)
        or amount <= 0
    ):
        return None
    rule_id = budget_rules.get("rule_id")
    return {
        "amount": amount,
        "rule_id": rule_id if isinstance(rule_id, str) and rule_id else "policy limit",
    }


def public_workspace_policy_recheck(proposal_state: dict[str, Any]) -> dict[str, Any] | None:
    """Expose policy-recheck status for the public workspace without raw diagnostics."""

    recheck = proposal_state.get("policy_recheck")
    if not isinstance(recheck, dict) or not recheck.get("required"):
        return None
    public_recheck: dict[str, Any] = {
        "required": True,
        "reason": str(recheck.get("reason") or "policy_changed"),
    }
    historical_status = recheck.get("historical_evaluation_status")
    if isinstance(historical_status, str) and historical_status:
        public_recheck["historical_evaluation_status"] = historical_status
    evaluated_limit = public_policy_trip_limit(recheck.get("evaluated_policy_context"))
    if evaluated_limit is not None:
        public_recheck["evaluated_policy_trip_limit"] = evaluated_limit
    return public_recheck


def _serialize_proposal_state_with_policy_recheck(
    db_session: Session,
    *,
    proposal_state: PersistedProposalState,
) -> dict[str, Any]:
    serialized = _serialize_proposal_state(proposal_state)
    policy_matches, evaluated_policy, current_policy = _policy_context_matches_current(
        db_session,
        proposal_state=proposal_state,
    )
    if not policy_matches:
        _mark_proposal_state_recheck_for_policy_change(
            serialized,
            evaluated_policy=evaluated_policy,
            current_policy=current_policy,
        )
    return {
        "proposal_state": serialized,
        "summary": serialized["summary"],
    }


def _mark_proposal_state_recheck_for_policy_change(
    serialized: dict[str, Any],
    *,
    evaluated_policy: dict[str, Any] | None,
    current_policy: dict[str, Any] | None,
) -> dict[str, Any]:
    prior_evaluation = dict(serialized.get("evaluation") or {})
    prior_evaluation_result = dict(prior_evaluation.get("evaluation_result") or {})
    prior_status = (
        prior_evaluation_result.get("status")
        or serialized["summary"].get("evaluation_result_status")
        or None
    )
    reason = "policy_changed" if evaluated_policy is not None else "policy_context_missing"
    serialized["evaluation"] = {}
    if prior_evaluation_result or prior_status:
        serialized["historical_evaluation"] = {
            "is_historical": True,
            "status": prior_status,
            "reason": reason,
            "evaluation_result": prior_evaluation_result or None,
            "policy_context": evaluated_policy,
        }
    serialized["policy_recheck"] = {
        "required": True,
        "reason": reason,
        "historical_evaluation_status": prior_status,
        "evaluated_policy_context": evaluated_policy,
        "current_policy_context": current_policy,
    }
    guidance = (
        "Travel policy changed after the earlier check. "
        "The prior verdict is historical and does not apply to the current policy; "
        "re-run the policy check before approval."
        if evaluated_policy is not None
        else "The earlier policy check did not record the travel policy it was evaluated against. "
        "The prior verdict is historical and does not apply to the current policy; "
        "re-run the policy check before approval."
    )
    follow_up = {
        "status": "stale",
        "path": "policy_recheck",
        "title": "Needs a new policy check",
        "summary": guidance,
        "guidance": [guidance],
    }
    serialized["follow_up"] = follow_up
    serialized["summary"].update(
        follow_up=follow_up,
        follow_up_status="stale",
        follow_up_title=follow_up["title"],
        follow_up_summary=guidance,
        highlights=[guidance],
        approval_ready=False,
        evaluation_result_status="stale",
        submission_requires_polling=False,
        submission_outcome="stale",
        recheck_required=True,
        recheck_reason=reason,
        historical_evaluation_status=prior_status,
    )
    handoff = serialized.get("portal_handoff")
    if handoff:
        handoff.update(
            receipt_status="stale",
            manager_submission_status="unknown",
            manager_decision=None,
        )
    return serialized


_TPP_EXPENSE_CATEGORY_MAP = {
    "air": "airfare",
    "airfare": "airfare",
    "flight": "airfare",
    "flights": "airfare",
    "hotel": "lodging",
    "lodging": "lodging",
    "ground": "ground_transport",
    "ground_transport": "ground_transport",
    "rental_car": "ground_transport",
    "car": "ground_transport",
    "meals": "meals",
    "meal": "meals",
    "food": "meals",
    "conference": "conference_fees",
    "conference_fees": "conference_fees",
}


#: TPP categories for Budget entries with no transport classification to resolve.
_PRICE_COMPONENT_TPP_CATEGORY: dict[str, str] = {
    "lodging": "lodging",
    "activities": "meals",
    "other": "other",
}


def _price_lines(row: PersistedTripPrice) -> list[tuple[str, str, float]]:
    """Allocate a saved Budget total to TPP expense lines."""
    if row.component == "transport":
        flight = airfare_amount(row)
        if row.transport_category == "air" and flight is not None:
            return [("airfare", "Airfare", flight)]
        if row.transport_category == "ground":
            return [("ground_transport", "Ground travel", row.amount)]
        if row.transport_category == "mixed" and flight is not None:
            ground = float(Decimal(str(row.amount)) - Decimal(str(flight)))
            return [("airfare", "Airfare", flight), ("ground_transport", "Ground travel", ground)]
    return [
        (
            _PRICE_COMPONENT_TPP_CATEGORY.get(row.component, "other"),
            COMPONENT_LABELS.get(row.component, row.component),
            row.amount,
        )
    ]


#: What `_home_airport_from_workspace` returns when the trip has no origin. The traveller
#: context requires a non-empty value, so it exists; it must never reach TPP as a city.
_NO_ORIGIN_PLACEHOLDER = "workspace"


class WorkspaceProposalUnpricedError(ValueError):
    """Raised when a trip is submitted with no price from any approved source."""


def _tpp_expense_category(category: str) -> str:
    normalized = category.strip().lower().replace("-", "_")
    return _TPP_EXPENSE_CATEGORY_MAP.get(normalized, "other")


def _required_tpp_trip_date(value: str | None, field_name: str) -> str:
    if not value:
        raise ValueError(f"Live TPP proposal submission requires trip {field_name}.")
    return value


def _aggregate_tpp_costs(proposal: TripPlanProposal) -> dict[str, float]:
    costs: dict[str, float] = {}
    for category, amount in proposal.cost_summary.category_estimates.items():
        tpp_category = _tpp_expense_category(category)
        costs[tpp_category] = costs.get(tpp_category, 0.0) + float(amount)
    for option in proposal.selected_options:
        if option.estimated_cost is None or option.estimated_cost.typical_amount is None:
            continue
        tpp_category = _tpp_expense_category(option.category)
        costs.setdefault(tpp_category, float(option.estimated_cost.typical_amount))
    return costs


def _tpp_origin_city(record: PersistedTrip, home_airport: str | None) -> str | None:
    """The trip's own origin, else the traveller's home airport — never the internal
    placeholder, which was reaching TPP as the city of departure."""

    if record.origin:
        return record.origin
    if home_airport and home_airport != _NO_ORIGIN_PLACEHOLDER:
        return home_airport
    return None


def _traveller_supplied_policy_fields(
    trip_prices: list[PersistedTripPrice] | None, *, departure_date: str
) -> dict[str, Any]:
    """What TPP's fare, cabin and expense rules read, exactly as the traveller entered it.

    Each value is the traveller's own entry or it is absent: a rule that fails because
    something was not supplied must keep failing, and must never be made to pass by a value
    the software filled in.
    """

    rows = list(trip_prices or [])
    flight = next(
        (
            row
            for row in rows
            if row.component == "transport" and row.transport_category != "ground"
        ),
        None,
    )
    expenses = [
        {
            "category": category,
            "description": f"{label}: {row.note}" if row.note else label,
            "vendor": row.note or None,
            "amount": amount,
            "expense_date": departure_date,
            # TPP's ExpenseItem.receipt_url is its only link field. Before the trip the page
            # behind the fare is the evidence; receipt_attached stays unset (it is not one).
            **(
                {"receipt_url": row.evidence_url}
                if category == "airfare" and row.evidence_url
                else {}
            ),
        }
        for row in rows
        for category, label, amount in _price_lines(row)
    ]
    if flight is None:
        return {
            "lowest_fare": None,
            "fare_evidence_attached": None,
            "cabin_class": None,
            "flight_duration_hours": None,
            "expenses": expenses or None,
        }
    # A row saved before transport_category existed has none. Its airfare amount is unknown, but
    # its cabin, flight time and attestation are still the traveller's own. An unattested row
    # with no flight facts may be ground travel, so it says nothing about fare evidence.
    describes_flight = (
        flight.transport_category is not None
        or flight.cabin_class is not None
        or flight.flight_hours is not None
    )
    return {
        "lowest_fare": flight.lowest_amount if comparison_evidence_url(flight) else None,
        "fare_evidence_attached": (
            bool(flight.evidence_attested) if flight.evidence_attested or describes_flight else None
        ),
        "cabin_class": flight.cabin_class,
        "flight_duration_hours": flight.flight_hours,
        "expenses": expenses or None,
    }


def _tpp_trip_plan_payload(
    record: PersistedTrip,
    *,
    user: AuthenticatedUser,
    proposal: TripPlanProposal,
    trip_prices: list[PersistedTripPrice] | None = None,
) -> dict[str, Any]:
    primary_regions = [region for region in record.primary_regions if region]
    if not primary_regions:
        raise ValueError("Live TPP proposal submission requires at least one primary region.")
    costs = _aggregate_tpp_costs(proposal)
    selected_providers = {
        _tpp_expense_category(option.category): option.vendor
        for option in proposal.selected_options
        if option.vendor
    }
    comparable_hotels = [
        comparable.estimated_cost.typical_amount
        for comparable in proposal.comparables
        if _tpp_expense_category(comparable.category) == "lodging"
        and comparable.estimated_cost.typical_amount is not None
    ]
    airfare_cost = costs.get("airfare")
    transportation_mode = (
        "air" if airfare_cost is not None and "ground_transport" not in costs else "mixed"
    )
    departure_date = _required_tpp_trip_date(record.start_date, "start_date")
    home_airport = proposal.traveler_context.home_airport

    payload: dict[str, Any] = {
        "trip_id": proposal.trip_id,
        "traveler_name": user.display_name,
        "traveler_role": proposal.traveler_context.employee_type,
        "destination": ", ".join(primary_regions),
        "origin_city": _tpp_origin_city(record, home_airport),
        "destination_city": primary_regions[0],
        "departure_date": departure_date,
        "return_date": _required_tpp_trip_date(record.end_date, "end_date"),
        "purpose": record.summary or record.title,
        "transportation_mode": transportation_mode,
        "expected_costs": costs,
        "estimated_cost": proposal.cost_summary.total_estimated_cost,
        "status": "submitted",
        "expense_breakdown": costs,
        "selected_fare": airfare_cost,
        "flight_cost": airfare_cost,
        **_traveller_supplied_policy_fields(trip_prices, departure_date=departure_date),
        "comparable_hotels": comparable_hotels or None,
        "selected_providers": selected_providers,
        "validation_results": [],
        "approval_history": [],
        "exception_requests": [],
    }
    # `department` and `funding_source` were filled with the policy id. Nothing in the trip
    # says what they are, so they are not sent until the traveller can supply them.
    return payload


class _PassiveTPPClient(BaseTPPIntegrationClient):
    def __init__(self, response: TPPResponseEnvelope) -> None:
        self.response = response

    def execute(self, request: TPPRequestEnvelope) -> TPPResponseEnvelope:
        return self.response


def _resolve_submission_response(
    request: TPPRequestEnvelope,
    response_payload: dict[str, Any] | None,
    *,
    proposal_version: str,
    trip_record: PersistedTrip,
    user: AuthenticatedUser,
    proposal: TripPlanProposal,
    trip_prices: list[PersistedTripPrice] | None = None,
) -> TPPResponseEnvelope:
    if response_payload is not None:
        return TPPResponseEnvelope.from_dict(response_payload)
    live_request = request
    live_payload = dict(request.payload)
    if not live_payload.get("proposal_version"):
        live_payload["proposal_version"] = proposal_version
    if not isinstance(live_payload.get("trip_plan"), dict):
        live_payload["trip_plan"] = _tpp_trip_plan_payload(
            trip_record,
            user=user,
            proposal=proposal,
            trip_prices=trip_prices,
        )
    if live_payload != request.payload:
        live_request = TPPRequestEnvelope(
            operation=request.operation,
            request_id=request.request_id,
            correlation_id=request.correlation_id,
            payload=live_payload,
            transport_pattern=request.transport_pattern,
            organization_id=request.organization_id,
            trip_id=request.trip_id,
            proposal_id=request.proposal_id,
            submitted_at=request.submitted_at,
            metadata=dict(request.metadata),
        )
    return HTTPTPPIntegrationClient().submit_proposal(live_request)


def _transport_error_details(error: Exception, *, source: str) -> dict[str, str]:
    details: dict[str, str] = {"source": source}
    error_code = getattr(error, "error_code", None)
    status_code = getattr(error, "status_code", None)
    if error_code:
        details["error_code"] = str(error_code)
    if status_code is not None:
        details["status_code"] = str(status_code)
    return details


def _should_persist_stored_policy_fallback(error: TPPTransportError) -> bool:
    return error.error_code in {"breaker_open", "timeout"}


def _fallback_submission_response(
    *,
    request: TPPRequestEnvelope,
    error: TPPTransportError,
) -> TPPResponseEnvelope:
    if error.error_code == "breaker_open":
        summary = (
            "Live TPP transport circuit breaker is open; the workspace is using stored-policy "
            "posture until the next retry window."
        )
    else:
        summary = (
            "Live TPP transport timed out; the workspace is using stored-policy posture until "
            "the next retry."
        )
    return TPPResponseEnvelope(
        operation=request.operation,
        request_id=request.request_id,
        correlation_id=request.correlation_id,
        transport_pattern="deferred",
        execution_status=TPPExecutionStatus(
            state="retry_scheduled",
            terminal=False,
            summary=summary,
            updated_at=_now_iso(),
        ),
        result_payload={},
        error=TPPErrorRecord(
            code=error.error_code,
            message=str(error) or summary,
            category="transport",
            retryable=True,
            details=_transport_error_details(error, source="workspace_proposal_submission"),
        ),
        retry=TPPRetryMetadata(
            attempt=1,
            max_attempts=5,
            retryable=True,
            reason=summary,
        ),
        received_at=_now_iso(),
    )


def _fallback_evaluation_record(
    *,
    request: TPPRequestEnvelope,
    error: TPPTransportError,
    existing: PersistedProposalState,
) -> dict[str, Any]:
    if error.error_code == "breaker_open":
        summary = (
            "Live TPP transport circuit breaker is open; the workspace is using stored-policy "
            "posture until the next retry window."
        )
    else:
        summary = (
            "Live TPP transport timed out; the workspace is using stored-policy posture until "
            "the next retry."
        )
    return {
        "linkage": {
            "trip_id": existing.trip_id,
            "proposal_id": existing.proposal_id,
            "proposal_version": existing.proposal_version,
            "scenario_id": existing.scenario_id,
            "execution_id": existing.execution_id,
            "organization_id": existing.organization_id,
        },
        "request_id": request.request_id,
        "correlation_id": request.correlation_id.value,
        "transport_pattern": "deferred",
        "execution_status": TPPExecutionStatus(
            state="retry_scheduled",
            terminal=False,
            summary=summary,
            updated_at=_now_iso(),
        ).to_dict(),
        "request_payload": dict(request.payload),
        "response_payload": {},
        "retry": TPPRetryMetadata(
            attempt=1,
            max_attempts=5,
            retryable=True,
            reason=summary,
        ).to_dict(),
        "error": TPPErrorRecord(
            code=error.error_code,
            message=str(error) or summary,
            category="transport",
            retryable=True,
            details=_transport_error_details(error, source="workspace_proposal_evaluation"),
        ).to_dict(),
        "received_at": _now_iso(),
    }


def _normalize_evaluation_request(
    request: TPPRequestEnvelope,
    *,
    existing: PersistedProposalState,
    proposal_version: str,
) -> TPPRequestEnvelope:
    live_payload = dict(request.payload)
    live_payload["proposal_version"] = existing.proposal_version or proposal_version
    if existing.execution_id:
        live_payload["execution_id"] = existing.execution_id

    organization_id = existing.organization_id or request.organization_id
    if (
        live_payload != request.payload
        or request.trip_id != existing.trip_id
        or request.proposal_id != existing.proposal_id
        or request.organization_id != organization_id
    ):
        return TPPRequestEnvelope(
            operation=request.operation,
            request_id=request.request_id,
            correlation_id=request.correlation_id,
            payload=live_payload,
            transport_pattern=request.transport_pattern,
            organization_id=organization_id,
            trip_id=existing.trip_id,
            proposal_id=existing.proposal_id,
            submitted_at=request.submitted_at,
            metadata=dict(request.metadata),
        )
    return request


def _resolve_evaluation_response(
    request: TPPRequestEnvelope,
    response_payload: dict[str, Any] | None,
    *,
    existing: PersistedProposalState,
    proposal_version: str,
) -> TPPResponseEnvelope:
    if response_payload is not None:
        return TPPResponseEnvelope.from_dict(response_payload)
    live_request = _normalize_evaluation_request(
        request,
        existing=existing,
        proposal_version=proposal_version,
    )
    try:
        return HTTPTPPIntegrationClient().fetch_evaluation_result(live_request)
    except TPPTransportError:
        raise
    except Exception as exc:
        transport_error = tpp_transport_error_from_exception(
            exc,
            operation="fetch_evaluation_result",
        )
        if transport_error is None:
            reference_id = uuid4().hex
            logger.exception(
                "TPP evaluation transport failed unexpectedly (reference_id=%s)",
                reference_id,
            )
            transport_error = TPPTransportError(
                "TPP fetch_evaluation_result transport failed unexpectedly. "
                f"Reference ID: {reference_id}.",
                error_code="unknown",
                status_code=502,
                retryable=False,
                reference_id=reference_id,
            )
        raise transport_error from exc


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _public_portal_handoff(value: dict[str, Any] | None) -> dict[str, Any] | None:
    if not value:
        return None
    public_keys = {
        "schema_version",
        "source_snapshot_hash",
        "prepared_at",
        "status",
        "manager_submission_status",
        "manager_decision",
        "manager_decision_at",
        "receipt_status",
        "receipt_observed_at",
        "last_manager_submission_status",
        "last_manager_decision",
    }
    return {key: value.get(key) for key in public_keys if key in value}


def _no_scenario_lineage_follow_up() -> dict[str, Any]:
    return {
        "status": "no_scenario_lineage",
        "path": "manual_review",
        "title": "Plan a scenario before reoptimization",
        "summary": "This submission has no saved scenario lineage. Plan a scenario and submit it before reoptimizing.",
        "recommended_action": "materialize_scenario",
        "recommended_label": "Plan a scenario",
    }


def _supported_source_version(payload: Any) -> TypeGuard[dict[str, Any]]:
    return isinstance(payload, dict) and payload.get("label") in REOPTIMIZATION_SOURCE_LABELS


def _non_compliant_follow_up(
    preferred_alternatives: list[Any], proposal_payload: dict[str, Any]
) -> dict[str, Any]:
    alternative = preferred_alternatives[0] if preferred_alternatives else None
    follow_up = {
        "status": "reoptimization_required",
        "path": "reoptimization",
        "title": "Reoptimization path required",
        "summary": (
            alternative.get("summary")
            if isinstance(alternative, dict) and alternative.get("summary")
            else "The current proposal is non-compliant. Rebuild it around a policy-safe alternative."
        ),
        "recommended_action": "reoptimize",
        "recommended_label": "Reoptimize plan",
        "selected_alternative": alternative if isinstance(alternative, dict) else None,
    }
    if not _supported_source_version(proposal_payload.get("source_version")):
        follow_up.update(_no_scenario_lineage_follow_up())
    return follow_up


def _apply_persisted_follow_up(
    follow_up: dict[str, Any], persisted_follow_up: dict[str, Any] | None
) -> dict[str, Any]:
    if persisted_follow_up and persisted_follow_up.get("manual"):
        for key in (
            "status",
            "path",
            "title",
            "summary",
            "recommended_action",
            "recommended_label",
            "selected_alternative",
            "reoptimization_plan",
            "notes",
            "updated_at",
        ):
            if key in persisted_follow_up and persisted_follow_up[key] not in (None, ""):
                follow_up[key] = persisted_follow_up[key]
        if persisted_follow_up.get("requested_exception") is not None:
            follow_up["requested_exception"] = persisted_follow_up["requested_exception"]

    return follow_up


def _derive_follow_up_state(
    *,
    proposal_payload: dict[str, Any],
    evaluation_record: dict[str, Any],
    persisted_follow_up: dict[str, Any] | None = None,
    submission_record: dict[str, Any] | None = None,
) -> dict[str, Any]:
    evaluation_result = dict(evaluation_record.get("evaluation_result") or {})
    preferred_alternatives = list(evaluation_result.get("preferred_alternatives") or [])
    approval_requirements = list(evaluation_result.get("approval_requirements") or [])
    failure_reasons = list(evaluation_result.get("failure_reasons") or [])
    exception_guidance = list(evaluation_result.get("exception_guidance") or [])
    requested_exception = proposal_payload.get("requested_exception")
    status = evaluation_result.get("status")

    follow_up: dict[str, Any]

    if status == "compliant":
        follow_up = {
            "status": "resolved",
            "path": "approval",
            "title": "Approval-ready proposal",
            "summary": "Policy evaluation passed. Move the workspace packet into final approval handling.",
            "recommended_action": "prepare_approval",
            "recommended_label": "Advance to approval",
        }
    elif status == "non_compliant":
        follow_up = _non_compliant_follow_up(preferred_alternatives, proposal_payload)
    elif status == "exception_required":
        follow_up = {
            "status": "exception_requested" if requested_exception else "exception_required",
            "path": "exception",
            "title": "Exception path required",
            "summary": (
                requested_exception.get("reason")
                if isinstance(requested_exception, dict) and requested_exception.get("reason")
                else "The workspace needs an exception-oriented next step before booking can proceed."
            ),
            "recommended_action": (
                "await_approval" if requested_exception else "request_exception"
            ),
            "recommended_label": (
                "Review drafted exception" if requested_exception else "Prepare exception request"
            ),
        }
    else:
        evaluation_transport = dict(evaluation_record.get("execution_status") or {})
        follow_up = {
            "status": "awaiting_evaluation",
            "path": "pending",
            "title": "Awaiting policy verdict",
            "summary": (
                evaluation_transport.get("summary")
                or dict(evaluation_record.get("retry") or {}).get("reason")
                or dict(submission_record or {}).get("execution_status", {}).get("summary")
                or "Proposal transport is stored. Wait for the policy result before choosing a follow-up path."
            ),
            "recommended_action": "monitor_submission",
            "recommended_label": "Monitor evaluation",
        }

    follow_up["alternatives"] = preferred_alternatives
    follow_up["approval_requirements"] = approval_requirements
    follow_up["failure_reasons"] = failure_reasons
    follow_up["guidance"] = exception_guidance
    follow_up["requested_exception"] = requested_exception
    follow_up["selected_alternative"] = follow_up.get("selected_alternative")
    follow_up["notes"] = []

    return _apply_persisted_follow_up(follow_up, persisted_follow_up)


def _submission_outcome(*, state: Any, queue_state: Any, error_category: Any) -> str:
    """Tell a policy refusal apart from a transport failure.

    Both arrive as `state == "failed"`, and they mean opposite things. A transport
    failure means we could not ask. A policy block means we asked, TPP answered, and the
    answer was no — which is the most useful thing this product produces and must not be
    reported as though the request never landed.
    """

    if str(queue_state) == "blocked_by_policy" or str(error_category) == "policy":
        return "blocked_by_policy"
    if state in {None, ""}:
        return "not_submitted"
    if str(state) == "failed":
        return "failed"
    return str(state)


def _build_summary(
    *,
    submission_record: dict[str, Any],
    evaluation_record: dict[str, Any],
    proposal_payload: dict[str, Any],
    persisted_follow_up: dict[str, Any] | None = None,
) -> dict[str, Any]:
    execution_status = dict(submission_record.get("execution_status") or {})
    evaluation_transport = dict(evaluation_record.get("execution_status") or {})
    evaluation_result = dict(evaluation_record.get("evaluation_result") or {})
    failure_reasons = list(evaluation_result.get("failure_reasons") or [])
    # TPP refuses a proposal that breaks policy, and says exactly which rules it broke.
    # Those codes arrive in the submission's own response payload, before any evaluation
    # record exists, and were being dropped on the floor.
    submission_response = dict(submission_record.get("response_payload") or {})
    submission_error = dict(submission_record.get("error") or {})
    blocking_codes = [str(code) for code in (submission_response.get("blocking_codes") or [])]
    submission_outcome = _submission_outcome(
        state=execution_status.get("state"),
        # `queue_state` is lifted to the top level of the record and also left in the
        # response payload. Read both: a record that carries it in only one place must
        # still be recognised.
        queue_state=submission_record.get("queue_state") or submission_response.get("queue_state"),
        error_category=submission_error.get("category"),
    )
    follow_up = _derive_follow_up_state(
        proposal_payload=proposal_payload,
        evaluation_record=evaluation_record,
        persisted_follow_up=persisted_follow_up,
        submission_record=submission_record,
    )
    highlights = (
        list(evaluation_result.get("notes") or [])[:2]
        if evaluation_result
        else list(proposal_payload.get("approval_notes") or [])[:2]
    )
    if submission_outcome == "blocked_by_policy" and blocking_codes:
        highlights = [
            "Policy blocked this proposal: " + ", ".join(blocking_codes),
            *highlights,
        ][:3]
    if follow_up.get("summary"):
        highlights = [str(follow_up["summary"]), *highlights][:3]
    submission_requires_polling = (
        execution_status.get("terminal") is False or evaluation_transport.get("terminal") is False
    )
    return {
        "trip_id": proposal_payload.get("trip_id"),
        "proposal_id": proposal_payload.get("proposal_id"),
        "proposal_version": submission_record.get("linkage", {}).get("proposal_version"),
        "submission_status": execution_status.get("state"),
        "submission_summary": execution_status.get("summary"),
        "submission_outcome": submission_outcome,
        "submission_blocking_codes": blocking_codes,
        "submission_requires_polling": submission_requires_polling,
        "evaluation_transport_status": evaluation_transport.get("state"),
        "evaluation_result_status": evaluation_result.get("status"),
        "approval_ready": evaluation_result.get("status") == "compliant",
        "comparable_count": len(proposal_payload.get("comparables") or []),
        "approval_requirement_count": len(evaluation_result.get("approval_requirements") or []),
        "blocking_failure_count": len(
            [item for item in failure_reasons if item.get("severity") == "blocking"]
        ),
        "highlights": highlights,
        "follow_up_status": follow_up.get("status"),
        "follow_up_title": follow_up.get("title"),
        "follow_up_summary": follow_up.get("summary"),
        "follow_up": follow_up,
        "submission_error": submission_record.get("error"),
        "submission_retry": submission_record.get("retry"),
        "evaluation_error": evaluation_record.get("error"),
        "evaluation_retry": evaluation_record.get("retry"),
    }


_FOLLOW_UP_PATH_BY_STATUS: dict[str, str] = {
    "awaiting_evaluation": "pending",
    "reoptimization_required": "reoptimization",
    "reoptimized": "reoptimization",
    "exception_required": "exception",
    "exception_requested": "exception",
}
_FOLLOW_UP_STATUSES_USING_EXISTING_PATH = {"approval_pending", "resolved"}


def _resolved_follow_up_payload(record: PersistedProposalState) -> dict[str, Any]:
    follow_up = dict(record.summary.get("follow_up") or {})
    if follow_up:
        if follow_up.get("status") in {
            "reoptimization_required",
            "reoptimized",
        } and not _supported_source_version(record.proposal_payload.get("source_version")):
            follow_up.update(_no_scenario_lineage_follow_up())
            follow_up.pop("reoptimization_plan", None)
        return follow_up
    return _derive_follow_up_state(
        proposal_payload=dict(record.proposal_payload),
        evaluation_record=dict(record.evaluation_record),
        submission_record=dict(record.submission_record),
    )


def _resolve_manual_follow_up_path(*, existing_follow_up: dict[str, Any], status: str) -> str:
    if status in _FOLLOW_UP_PATH_BY_STATUS:
        return _FOLLOW_UP_PATH_BY_STATUS[status]
    if status in _FOLLOW_UP_STATUSES_USING_EXISTING_PATH:
        existing_path = existing_follow_up.get("path")
        if existing_path in {"approval", "exception", "reoptimization", "manual_review"}:
            return str(existing_path)
        raise ValueError(
            f"Cannot store follow-up status '{status}' without an existing follow-up path."
        )
    raise ValueError(f"Unsupported workspace proposal follow-up status: {status}")


def _reset_evaluation_state(record: PersistedProposalState) -> None:
    record.evaluation_status = None
    record.evaluation_record = {}


def _portal_handoff_verdict(record: PersistedProposalState) -> dict[str, Any]:
    """Keep display metadata and the complete saved result in the hash input."""

    evaluation_result = dict(record.evaluation_record.get("evaluation_result") or {})
    failure_reasons = list(evaluation_result.get("failure_reasons") or [])
    blocking_codes = sorted(
        {
            str(reason.get("code"))
            for reason in failure_reasons
            if isinstance(reason, dict) and reason.get("code")
        }
    )
    return {
        "status": evaluation_result.get("status"),
        "outcome": record.summary.get("submission_outcome"),
        "blocking_codes": blocking_codes,
        "result": evaluation_result,
    }


def _portal_handoff_snapshot(
    *,
    record: PersistedProposalState,
    trip_record: PersistedTrip,
    user: AuthenticatedUser,
    trip_prices: list[PersistedTripPrice],
) -> dict[str, Any]:
    return {
        "schema_version": PORTAL_HANDOFF_SCHEMA_VERSION,
        "trip_id": record.trip_id,
        "proposal_id": record.proposal_id,
        "proposal_version": record.proposal_version,
        "scenario_id": record.scenario_id,
        "execution_id": record.execution_id,
        "traveler_name": user.display_name,
        "proposal": dict(record.proposal_payload),
        "trip": {
            "title": trip_record.title,
            "summary": trip_record.summary,
            "mode": trip_record.mode,
            "origin": trip_record.origin,
            "primary_regions": list(trip_record.primary_regions),
            "start_date": trip_record.start_date,
            "end_date": trip_record.end_date,
            "duration_days": trip_record.duration_days,
            "traveler_party": {
                "kind": trip_record.traveler_party_kind,
                "traveler_count": trip_record.traveler_count,
                "notes": trip_record.traveler_notes,
            },
        },
        "prices": [
            {
                "component": price.component,
                "label": COMPONENT_LABELS.get(price.component, price.component),
                "amount": price.amount,
                "currency": price.currency,
                "note": price.note,
                "source": {
                    "attributed_to": price.entered_by,
                    "captured_at": price.captured_at,
                },
                "transport_category": price.transport_category,
                "flight_amount": airfare_amount(price),
                "lowest_amount": price.lowest_amount,
                "lowest_evidence_url": comparison_evidence_url(price),
                "evidence_url": price.evidence_url,
                "evidence_attested": price.evidence_attested,
                "cabin_class": price.cabin_class,
                "flight_hours": price.flight_hours,
            }
            for price in trip_prices
        ],
        "verdict": _portal_handoff_verdict(record),
    }


def _bind_portal_handoff_snapshot(
    *,
    record: PersistedProposalState,
    trip_record: PersistedTrip,
    user: AuthenticatedUser,
    trip_prices: list[PersistedTripPrice],
    status: str,
) -> None:
    snapshot = _portal_handoff_snapshot(
        record=record,
        trip_record=trip_record,
        user=user,
        trip_prices=trip_prices,
    )
    record.portal_handoff = {
        **_retained_portal_history(record.portal_handoff),
        "schema_version": PORTAL_HANDOFF_SCHEMA_VERSION,
        "source_snapshot_hash": snapshot_hash(snapshot),
        "source_snapshot": snapshot,
        "prepared_at": None,
        "status": status,
        "manager_submission_status": "unknown",
        "manager_decision": None,
    }


def _retained_portal_history(stored: dict[str, Any] | None) -> dict[str, Any]:
    """Keep immutable producer preparations when a new policy snapshot replaces one."""
    stored = stored or {}
    history = list(stored.get("producer_history") or [])
    if stored.get("producer_binding"):
        history.append({key: value for key, value in stored.items() if key != "producer_history"})
    return {"producer_history": history} if history else {}


def _bind_portal_handoff_evaluation_snapshot(
    *,
    record: PersistedProposalState,
    current_snapshot: dict[str, Any],
) -> None:
    """Bind a verdict without rebasing it onto facts changed after submission."""

    stored_handoff = record.portal_handoff or {}
    stored_snapshot = dict(stored_handoff.get("source_snapshot") or {})
    if not stored_snapshot:
        # A legacy submission has no reliable record of the facts it evaluated.
        # Fetching its verdict cannot authorize today's trip and prices.
        record.portal_handoff = None
        return
    snapshot = {
        **stored_snapshot,
        "proposal_id": record.proposal_id,
        "proposal_version": record.proposal_version,
        "scenario_id": record.scenario_id,
        "execution_id": record.execution_id,
        "verdict": _portal_handoff_verdict(record),
    }
    bound_hash = snapshot_hash(snapshot)
    # Refreshing the same verdict must retain the preparation history. Changed
    # verdicts or current trip facts still require a newly prepared form, without
    # rebasing the evaluated snapshot onto facts edited after submission.
    still_prepared = (
        stored_handoff.get("status") == "prepared"
        and bound_hash == stored_handoff.get("source_snapshot_hash")
        and bound_hash == snapshot_hash(current_snapshot)
    )
    record.portal_handoff = {
        **(stored_handoff if still_prepared else _retained_portal_history(stored_handoff)),
        "schema_version": PORTAL_HANDOFF_SCHEMA_VERSION,
        "source_snapshot_hash": bound_hash,
        "source_snapshot": snapshot,
        "prepared_at": stored_handoff.get("prepared_at") if still_prepared else None,
        "status": "prepared" if still_prepared else "eligible",
        "manager_submission_status": (
            stored_handoff.get("manager_submission_status", "unknown")
            if still_prepared
            else "unknown"
        ),
        "manager_decision": stored_handoff.get("manager_decision") if still_prepared else None,
    }


def _serialize_proposal_state(record: PersistedProposalState) -> dict[str, Any]:
    follow_up = _resolved_follow_up_payload(record)
    summary = dict(record.summary)
    if follow_up != summary.get("follow_up"):
        summary = _build_summary(
            submission_record=dict(record.submission_record),
            evaluation_record=dict(record.evaluation_record),
            proposal_payload=dict(record.proposal_payload),
            persisted_follow_up=follow_up,
        )
    return {
        "proposal_state_id": record.proposal_state_id,
        "trip_id": record.trip_id,
        "owner_profile_id": record.owner_profile_id,
        "proposal_id": record.proposal_id,
        "proposal_version": record.proposal_version,
        "scenario_id": record.scenario_id,
        "organization_id": record.organization_id,
        "execution_id": record.execution_id,
        "submission_status": record.submission_status,
        "evaluation_status": record.evaluation_status,
        "proposal": dict(record.proposal_payload),
        "submission": dict(record.submission_record),
        "evaluation": dict(record.evaluation_record),
        "summary": summary,
        "follow_up": follow_up,
        "portal_handoff": _public_portal_handoff(record.portal_handoff),
    }


def _make_runtime_request(
    *,
    operation: str,
    record: PersistedProposalState,
    payload: dict[str, Any],
) -> TPPRequestEnvelope:
    submission_record = dict(record.submission_record)
    correlation_id = submission_record.get("correlation_id")
    if not correlation_id:
        raise ValueError("Persisted proposal state is missing correlation metadata.")
    return TPPRequestEnvelope(
        operation=operation,
        request_id=f"{operation}:{uuid4().hex}",
        correlation_id=TPPCorrelationId.from_value(str(correlation_id)),
        payload=payload,
        transport_pattern=str(submission_record.get("transport_pattern") or "async"),
        organization_id=record.organization_id,
        trip_id=record.trip_id,
        proposal_id=record.proposal_id,
        submitted_at=_now_iso(),
        metadata={"source": "workspace_proposal_refresh"},
    )


def _update_submission_record_from_poll(
    *,
    record: PersistedProposalState,
    request: TPPRequestEnvelope,
    response: TPPResponseEnvelope,
) -> None:
    submission_record = dict(record.submission_record)
    response_payload = dict(response.result_payload or {})
    execution_id = response_payload.get("execution_id") or record.execution_id

    submission_record["last_poll_request_id"] = request.request_id
    submission_record["last_poll_request_payload"] = dict(request.payload)
    submission_record["transport_pattern"] = response.transport_pattern
    submission_record["execution_status"] = response.execution_status.to_dict()
    submission_record["last_poll_response_payload"] = response_payload
    submission_record["last_poll_received_at"] = response.received_at
    submission_record["received_at"] = response.received_at
    submission_record["status_endpoint"] = response.status_endpoint or submission_record.get(
        "status_endpoint"
    )
    submission_record["last_poll_status_endpoint"] = (
        response.status_endpoint or submission_record.get("last_poll_status_endpoint")
    )
    submission_record["execution_id"] = execution_id
    if response_payload.get("queue_state") is not None:
        submission_record["queue_state"] = response_payload["queue_state"]
    if response.retry is not None:
        submission_record["retry"] = response.retry.to_dict()
    else:
        submission_record.pop("retry", None)
    if response.error is not None:
        submission_record["error"] = response.error.to_dict()
    else:
        submission_record.pop("error", None)

    record.execution_id = str(execution_id) if execution_id else None
    record.submission_status = response.execution_status.state
    record.submission_record = submission_record


def _persist_evaluation_refresh_failure(
    *,
    record: PersistedProposalState,
    request: TPPRequestEnvelope,
    error: Exception,
) -> None:
    details = _transport_error_details(error, source="workspace_proposal_refresh")

    if isinstance(error, TPPTransportError):
        category = "transport"
    elif isinstance(error, (EvaluationResultIngestionError, ValueError)):
        category = "contract"
    else:
        category = "application"

    record.evaluation_status = "retry_scheduled"
    record.evaluation_record = {
        "linkage": {
            "trip_id": record.trip_id,
            "proposal_id": record.proposal_id,
            "proposal_version": record.proposal_version,
            "scenario_id": record.scenario_id,
            "execution_id": record.execution_id,
            "organization_id": record.organization_id,
        },
        "request_id": request.request_id,
        "correlation_id": request.correlation_id.value,
        "transport_pattern": request.transport_pattern,
        "execution_status": TPPExecutionStatus(
            state="retry_scheduled",
            terminal=False,
            summary=(
                "Policy execution finished, but loading the evaluation result failed. "
                "Refresh live status to retry."
            ),
            updated_at=_now_iso(),
        ).to_dict(),
        "request_payload": dict(request.payload),
        "response_payload": {},
        "retry": TPPRetryMetadata(
            attempt=1,
            max_attempts=5,
            retryable=True,
            reason="Retry the live workspace refresh after evaluation retrieval fails.",
        ).to_dict(),
        "error": TPPErrorRecord(
            code="evaluation_refresh_failed",
            message=str(error) or "Live evaluation refresh failed.",
            category=category,
            retryable=True,
            details=details,
        ).to_dict(),
        "received_at": _now_iso(),
    }


def _persist_submission_refresh_failure(
    *,
    record: PersistedProposalState,
    request: TPPRequestEnvelope,
    error: Exception,
) -> None:
    details = _transport_error_details(error, source="workspace_proposal_refresh")

    if isinstance(error, TPPConfigurationError):
        category = "configuration"
        state = "failed"
        retryable = True
        terminal = True
        summary = "Workspace refresh needs live TPP configuration before status can be updated."
        code = "submission_refresh_configuration_failed"
    elif isinstance(error, TPPContractError):
        category = "contract"
        state = "failed"
        retryable = False
        terminal = True
        summary = "Workspace refresh received an invalid live TPP status payload."
        code = "submission_refresh_contract_failed"
    elif isinstance(error, TPPTransportError):
        category = "transport"
        state = "retry_scheduled"
        retryable = True
        terminal = False
        summary = "Workspace refresh could not reach the live proposal status endpoint. Retry the status check."
        code = f"submission_refresh_{error.error_code}"
    else:
        category = "application"
        state = "failed"
        retryable = False
        terminal = True
        summary = "Workspace refresh could not reconcile the stored proposal status."
        code = "submission_refresh_failed"

    submission_record = dict(record.submission_record)
    previous_execution_status = dict(submission_record.get("execution_status") or {})
    if previous_execution_status:
        submission_record["last_known_execution_status"] = previous_execution_status

    submission_record["last_poll_request_id"] = request.request_id
    submission_record["last_poll_request_payload"] = dict(request.payload)
    submission_record["last_poll_error_at"] = _now_iso()
    submission_record["execution_status"] = TPPExecutionStatus(
        state=state,
        terminal=terminal,
        summary=summary,
        external_status=str(previous_execution_status.get("external_status") or ""),
        updated_at=_now_iso(),
    ).to_dict()
    submission_record["error"] = TPPErrorRecord(
        code=code,
        message=str(error) or summary,
        category=category,
        retryable=retryable,
        details=details,
    ).to_dict()
    if retryable:
        previous_retry = dict(submission_record.get("retry") or {})
        next_attempt = int(previous_retry.get("attempt") or 0) + 1
        max_attempts = int(previous_retry.get("max_attempts") or 5)
        submission_record["retry"] = TPPRetryMetadata(
            attempt=min(next_attempt, max_attempts),
            max_attempts=max_attempts,
            retryable=True,
            reason=summary,
        ).to_dict()
    else:
        submission_record.pop("retry", None)

    record.submission_status = state
    record.submission_record = submission_record


def _route_comparison(workspace: dict[str, Any]) -> dict[str, Any]:
    comparison = workspace.get("route_comparison") or workspace.get("runtime_scenario_comparison")
    return comparison if isinstance(comparison, dict) else {}


def _dict_value(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _trip_level_scenario_id(trip_id: str) -> str:
    """The id a proposal carries when the planner measured no route for the trip."""

    return f"scenario:{trip_id}"


def _workspace_scenario_ids(workspace: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    comparison = _route_comparison(workspace)
    lead_scenario_id = comparison.get("lead_scenario_id")
    if lead_scenario_id:
        ids.add(str(lead_scenario_id))
    scenarios = comparison.get("scenarios")
    if isinstance(scenarios, list):
        for row in scenarios:
            if isinstance(row, dict) and row.get("scenario_id"):
                ids.add(str(row["scenario_id"]))
    if not scenarios:
        # No measured route: the proposal is for the trip itself (issue 1827).
        trip_id = _dict_value(_dict_value(workspace.get("trip_record")).get("trip")).get("trip_id")
        if trip_id:
            ids.add(_trip_level_scenario_id(str(trip_id)))

    saved_scenarios = workspace.get("saved_scenarios")
    if isinstance(saved_scenarios, list):
        for saved in saved_scenarios:
            if not isinstance(saved, dict):
                continue
            versions = saved.get("versions")
            if not isinstance(versions, list):
                continue
            for version in versions:
                if not isinstance(version, dict):
                    continue
                snapshot_refs = version.get("snapshot_refs")
                if isinstance(snapshot_refs, dict) and snapshot_refs.get("itinerary_scenario_id"):
                    ids.add(str(snapshot_refs["itinerary_scenario_id"]))
    return ids


def _fixture_proposal_flow_enabled() -> bool:
    environment = os.getenv("TRIP_PLANNER_ENV", "local").strip().lower()
    return environment in {"local", "development", "dev", "test", "testing"} and (
        os.getenv("TRIP_PLANNER_ALLOW_FIXTURE_TPP_RESPONSES", "").strip().lower()
        in {"1", "true", "yes"}
    )


def _looks_like_materialized_scenario_id(scenario_id: str) -> bool:
    return scenario_id.startswith("scenario:") and (
        ":trip-" in scenario_id
        or ":route-option:" in scenario_id
        or scenario_id.endswith(":workspace-bootstrap")
    )


def _validate_persisted_scenario_id(
    workspace: dict[str, Any],
    scenario_id: str | None,
    *,
    existing_scenario_id: str | None = None,
) -> str | None:
    """Reject client scenario identifiers that are not owned by this trip workspace."""

    if scenario_id is None:
        return None
    if existing_scenario_id is not None and scenario_id == existing_scenario_id:
        return scenario_id

    valid_ids = _workspace_scenario_ids(workspace)
    if scenario_id in valid_ids:
        return scenario_id
    if not valid_ids:
        return scenario_id
    if _looks_like_materialized_scenario_id(scenario_id):
        raise ValueError("Selected scenario is not in this trip's workspace.")
    if _fixture_proposal_flow_enabled():
        return scenario_id
    raise ValueError("Selected scenario is not in this trip's workspace.")


def _preferred_saved_scenario_id(workspace: dict[str, Any]) -> str | None:
    saved_scenarios = workspace.get("saved_scenarios")
    if isinstance(saved_scenarios, list) and saved_scenarios:
        session = workspace.get("session")
        current_saved_id = (
            session.get("current_saved_scenario_id") if isinstance(session, dict) else None
        )
        saved = next(
            (
                record
                for record in saved_scenarios
                if isinstance(record, dict) and record.get("saved_scenario_id") == current_saved_id
            ),
            saved_scenarios[0] if isinstance(saved_scenarios[0], dict) else None,
        )
        if isinstance(saved, dict):
            versions = saved.get("versions")
            current_version_id = saved.get("current_version_id")
            if isinstance(versions, list):
                active_version = next(
                    (
                        version
                        for version in versions
                        if isinstance(version, dict)
                        and version.get("version_id") == current_version_id
                    ),
                    None,
                )
                if isinstance(active_version, dict):
                    snapshot_refs = active_version.get("snapshot_refs")
                    if isinstance(snapshot_refs, dict):
                        itinerary_id = snapshot_refs.get("itinerary_scenario_id")
                        if itinerary_id:
                            return str(itinerary_id)

    return None


def _saved_comparison_row(
    workspace: dict[str, Any], scenarios: list[dict[str, Any]], resolved_id: str
) -> dict[str, Any] | None:
    saved_scenarios = workspace.get("saved_scenarios")
    if not isinstance(saved_scenarios, list):
        return None
    session = workspace.get("session")
    current_saved_id = (
        session.get("current_saved_scenario_id") if isinstance(session, dict) else None
    )
    ordered = sorted(
        (saved for saved in saved_scenarios if isinstance(saved, dict)),
        key=lambda saved: saved.get("saved_scenario_id") != current_saved_id,
    )
    for saved in ordered:
        versions = saved.get("versions")
        if not isinstance(versions, list):
            continue
        active_version = next(
            (
                v
                for v in versions
                if isinstance(v, dict) and v.get("version_id") == saved.get("current_version_id")
            ),
            None,
        )
        refs = active_version.get("snapshot_refs") if isinstance(active_version, dict) else None
        if not isinstance(refs, dict) or refs.get("itinerary_scenario_id") != resolved_id:
            continue
        return next(
            (row for row in scenarios if row.get("scenario_id") == saved.get("saved_scenario_id")),
            None,
        )
    return None


def _submission_comparison_rows(comparison: dict[str, Any]) -> list[dict[str, Any]]:
    rows = comparison.get("scenarios")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _trip_id_from_workspace(workspace: dict[str, Any]) -> str | None:
    trip_record = workspace.get("trip_record")
    if isinstance(trip_record, dict):
        trip = trip_record.get("trip")
        if isinstance(trip, dict) and trip.get("trip_id"):
            return str(trip["trip_id"])
    route_comparison = workspace.get("route_comparison")
    if isinstance(route_comparison, dict) and route_comparison.get("trip_id"):
        return str(route_comparison["trip_id"])
    return None


def _presentation_scenario_bundle_ids(
    workspace: dict[str, Any],
    rows: list[dict[str, Any]],
) -> dict[str, str]:
    merged: dict[str, str] = {}
    session = workspace.get("session")
    if isinstance(session, dict):
        for presentation in session.get("recent_option_presentations") or []:
            if not isinstance(presentation, dict):
                continue
            for option_id, bundle_id in (presentation.get("scenario_bundle_ids") or {}).items():
                if isinstance(option_id, str) and isinstance(bundle_id, str):
                    merged[option_id] = bundle_id
    for row in rows:
        scenario_id = row.get("scenario_id")
        bundle_id = row.get("bundle_id")
        if isinstance(scenario_id, str) and isinstance(bundle_id, str):
            merged[scenario_id] = bundle_id
    return merged


def _find_submission_comparison_row(
    workspace: dict[str, Any],
    rows: list[dict[str, Any]],
    scenario_id: str,
) -> dict[str, Any] | None:
    row = next((row for row in rows if row.get("scenario_id") == scenario_id), None)
    if row is not None:
        return row
    row = _saved_comparison_row(workspace, rows, scenario_id)
    if row is not None:
        return row
    trip_id = _trip_id_from_workspace(workspace)
    if trip_id is None:
        return None
    bundle_id = itinerary_bundle_id_from_scenario_id(
        scenario_id,
        trip_id=trip_id,
        scenario_bundle_ids=_presentation_scenario_bundle_ids(workspace, rows),
    )
    if bundle_id is None:
        return None
    return next((row for row in rows if row.get("bundle_id") == bundle_id), None)


def _submission_comparison_row(
    workspace: dict[str, Any],
    rows: list[dict[str, Any]],
    scenario_id: str | None,
    *,
    explicit: bool,
) -> dict[str, Any] | None:
    if not scenario_id:
        return None
    row = _find_submission_comparison_row(workspace, rows, scenario_id)
    if explicit and row is not None and row.get("state") == "rejected":
        raise WorkspaceProposalRouteUnavailableError(
            "Reopen the rejected route before submitting for approval."
        )
    return row


def _require_submission_route(rows: list[dict[str, Any]]) -> None:
    if rows and all(row.get("state") == "rejected" for row in rows):
        raise WorkspaceProposalRouteUnavailableError(
            "All measured routes have been rejected. Reopen a route before submitting for approval."
        )


def _selected_scenario_row(
    workspace: dict[str, Any],
    scenario_id: str | None,
) -> dict[str, Any] | None:
    comparison = _route_comparison(workspace)
    rows = _submission_comparison_rows(comparison)
    if not rows:
        return None
    preferred = _submission_comparison_row(
        workspace,
        rows,
        scenario_id if scenario_id is not None else _preferred_saved_scenario_id(workspace),
        explicit=scenario_id is not None,
    )
    if preferred is not None and preferred.get("state") != "rejected":
        return preferred
    if scenario_id is not None:
        raise ValueError("Selected scenario is not in this trip's workspace.")
    eligible = [row for row in rows if row.get("state") != "rejected"]
    if not eligible:
        return None
    lead_id = comparison.get("lead_scenario_id")
    return next((row for row in eligible if row.get("scenario_id") == lead_id), eligible[0])


def _policy_context_from_workspace(workspace: dict[str, Any]) -> tuple[str, str]:
    policy = workspace.get("policy_state")
    if not isinstance(policy, dict):
        msg = (
            "This trip has no travel policy yet. Sync the policy for your organization "
            "before submitting for approval."
        )
        raise WorkspacePolicyMissingForSubmissionError(msg)
    organization_id = str(policy.get("organization_id") or "")
    constraint_set = policy.get("constraint_set")
    constraint_set_id = ""
    if isinstance(constraint_set, dict):
        constraint_set_id = str(constraint_set.get("policy_id") or "")
    if not organization_id or not constraint_set_id:
        msg = (
            "This trip has no travel policy yet. Sync the policy for your organization "
            "before submitting for approval."
        )
        raise WorkspacePolicyMissingForSubmissionError(msg)
    return organization_id, constraint_set_id


def _money_range_from_estimated(estimated: Any, fallback_currency: str) -> MoneyRange:
    if isinstance(estimated, dict):
        currency = str(estimated.get("currency") or fallback_currency)
        typical_amount = estimated.get("typical_amount")
        if typical_amount is None:
            typical_amount = 0.0
        typical = float(typical_amount)
        return MoneyRange(
            currency=currency,
            typical_amount=typical,
            min_amount=typical,
            max_amount=typical,
        )
    return MoneyRange(
        currency=fallback_currency,
        typical_amount=0.0,
        min_amount=0.0,
        max_amount=0.0,
    )


def _home_airport_from_workspace(workspace: dict[str, Any]) -> str:
    trip_record = workspace.get("trip_record")
    if isinstance(trip_record, dict):
        trip = trip_record.get("trip")
        if isinstance(trip, dict):
            trip_frame = trip.get("trip_frame")
            if isinstance(trip_frame, dict) and trip_frame.get("origin"):
                return str(trip_frame["origin"])
    return _NO_ORIGIN_PLACEHOLDER


def _booking_channel_from_workspace(workspace: dict[str, Any]) -> str:
    policy_state = workspace.get("policy_state")
    org_context = policy_state.get("organization_context") if isinstance(policy_state, dict) else {}
    if isinstance(org_context, dict):
        raw_channels = org_context.get("required_booking_channels")
        if isinstance(raw_channels, list):
            channels = [str(channel) for channel in raw_channels if channel]
            if channels:
                return channels[0]
    return "workspace"


def _submission_source_version(
    workspace: dict[str, Any], scenario_id: str | None, trip_id: str
) -> dict[str, Any] | None:
    """Resolve only the selected persisted version; caller lineage is not authoritative."""
    if scenario_id is None:
        return None
    session = workspace.get("session")
    current_saved_id = (
        session.get("current_saved_scenario_id") if isinstance(session, dict) else None
    )
    ordered = sorted(
        (saved for saved in workspace.get("saved_scenarios") or [] if isinstance(saved, dict)),
        key=lambda saved: (
            saved.get("saved_scenario_id") != scenario_id,
            saved.get("saved_scenario_id") != current_saved_id,
        ),
    )
    for saved in ordered:
        for version in saved.get("versions") or []:
            if not isinstance(version, dict) or version.get("version_id") != saved.get(
                "current_version_id"
            ):
                continue
            refs = version.get("snapshot_refs")
            if not isinstance(refs, dict):
                continue
            if scenario_id not in (
                saved.get("saved_scenario_id"),
                refs.get("itinerary_scenario_id"),
            ):
                continue
            resolved = ScenarioVersion.from_dict(version)
            if resolved.trip_id != trip_id or resolved.saved_scenario_id != saved.get(
                "saved_scenario_id"
            ):
                raise ValueError("Saved scenario lineage must belong to this trip.")
            return resolved.to_dict() if resolved.label in REOPTIMIZATION_SOURCE_LABELS else None
    return None


def build_workspace_submission_proposal(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    scenario_id: str | None = None,
    trip_prices: list[PersistedTripPrice] | None = None,
) -> tuple[dict[str, Any], str]:
    """Build a costed proposal from the persisted workspace, not a policy preview.

    Returns the proposal and the id of the scenario it was built for. The scenario id is
    returned explicitly because the selected options are now one per priced component and
    no longer carry it.
    """

    from trip_planner.app.services.workspace import get_workspace_payload

    workspace = get_workspace_payload(db_session, user=user, trip_id=trip_id, include_debug=True)
    if workspace is None:
        raise WorkspaceProposalNotFoundError(f"Trip '{trip_id}' was not found.")

    organization_id, constraint_set_id = _policy_context_from_workspace(workspace)
    scenario_row = _selected_scenario_row(workspace, scenario_id)
    if scenario_row is None:
        _require_submission_route(_submission_comparison_rows(_route_comparison(workspace)))
        if scenario_id is not None:
            raise ValueError("Selected scenario is not in this trip's workspace.")
    # The proposal is priced from what the traveller entered, not from a route, so a trip
    # the planner could not map (no scenario) can still go to the policy check (issue 1827).
    resolved_scenario_id = str(
        (scenario_row or {}).get("scenario_id") or _trip_level_scenario_id(trip_id)
    )
    booking_channel = _booking_channel_from_workspace(workspace)

    # Budget entries are the approved price source for workspace submissions.
    price_rows = (
        trip_prices
        if trip_prices is not None
        else read_trip_prices_for_owner(db_session, user_id=user.user_id, trip_id=trip_id)
    )
    if not price_rows:
        raise WorkspaceProposalUnpricedError(
            "This trip has no price yet, so it cannot be submitted for approval. Enter the "
            "amounts you hold on the Budget tab first."
        )
    currencies = {row.currency for row in price_rows}
    if len(currencies) != 1:
        raise WorkspaceProposalUnpricedError(
            "The entered prices use more than one currency, so the trip has no single total. "
            "Enter every amount in the same currency."
        )
    currency = currencies.pop()

    def _money(amount: float) -> MoneyRange:
        return MoneyRange(
            currency=currency, typical_amount=amount, min_amount=amount, max_amount=amount
        )

    selected_options: list[SelectedOptionSummary] = []
    category_estimates: dict[str, float] = {}
    comparables: list[ComparableOption] = []
    for row in price_rows:
        lines = _price_lines(row)
        attribution = f"Entered by {row.entered_by} on {row.captured_at[:10]}"
        for category, label, amount in lines:
            option_id = row.trip_price_id if len(lines) == 1 else f"{row.trip_price_id}:{category}"
            selected_options.append(
                SelectedOptionSummary(
                    category=category,
                    option_id=option_id,
                    label=label,
                    vendor=row.note or f"Entered by {row.entered_by}",
                    booking_channel=booking_channel,
                    estimated_cost=_money(amount),
                    justification_refs=[
                        attribution,
                        *([row.evidence_url] if category == "airfare" and row.evidence_url else []),
                    ],
                )
            )
            category_estimates[category] = category_estimates.get(category, 0.0) + amount
        comparison_link = comparison_evidence_url(row)
        if comparison_link is None or row.lowest_amount is None:
            continue
        comparables.append(
            ComparableOption(
                category="airfare",
                label="Lowest available fare (for comparison)",
                vendor=f"Entered by {row.entered_by}",
                booking_channel=booking_channel,
                estimated_cost=_money(row.lowest_amount),
                notes=[attribution, f"Comparison fare link: {comparison_link}"],
            )
        )
    typical_amount = sum(row.amount for row in price_rows)
    summary_note = "Priced from amounts the traveller entered on the Budget tab."
    proposal = TripPlanProposal(
        proposal_id=f"proposal:{trip_id}",
        trip_id=trip_id,
        mode="business",
        traveler_context=TravelerContext(
            employee_type="employee",
            traveler_experience="occasional",
            home_airport=_home_airport_from_workspace(workspace),
            loyalty_programs=[],
            mobility_or_access_needs=[],
        ),
        selected_options=selected_options,
        cost_summary=ProposalCostSummary(
            currency=currency,
            total_estimated_cost=typical_amount,
            category_estimates=category_estimates,
            notes=[summary_note],
        ),
        comparables=comparables,
        approval_notes=["Submitted from the workspace Policy tab."],
        constraint_set_id=constraint_set_id,
    )
    proposal_payload = proposal.to_dict()
    source_version = _submission_source_version(
        workspace, scenario_id, trip_id
    ) or _submission_source_version(workspace, resolved_scenario_id, trip_id)
    if source_version is not None:
        proposal_payload["source_version"] = source_version
    return proposal_payload, resolved_scenario_id


def get_workspace_proposal_payload(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    trip_prices: list[PersistedTripPrice] | None = None,
    policy_state: Any = _UNSET_POLICY_STATE,
) -> dict[str, Any]:
    trip_record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    proposal_state = _get_latest_proposal_state(db_session, trip_id=trip_id, user_id=user.user_id)
    if proposal_state is None:
        return {
            "proposal_state": None,
            "summary": {"trip_id": trip_id, "status": "missing"},
        }
    serialized = _serialize_proposal_state(proposal_state)
    policy_matches, evaluated_policy, current_policy = _policy_context_matches_current(
        db_session,
        proposal_state=proposal_state,
        policy_state=policy_state,
    )
    if not policy_matches:
        _mark_proposal_state_recheck_for_policy_change(
            serialized,
            evaluated_policy=evaluated_policy,
            current_policy=current_policy,
        )
        return {"proposal_state": serialized, "summary": serialized["summary"]}
    evaluated_prices = proposal_state.proposal_payload.get("price_evidence")
    if evaluated_prices is not None:
        current_prices = (
            trip_prices
            if trip_prices is not None
            else read_trip_prices_for_owner(db_session, user_id=user.user_id, trip_id=trip_id)
        )
        if evaluated_prices != policy_price_evidence(current_prices):
            # Also reject a late result saved by a request that overlapped a price edit.
            serialized["evaluation"] = {}
            guidance = "Prices changed. Re-run the policy check before approval."
            follow_up = {
                "status": "stale",
                "title": "Needs a new policy check",
                "summary": guidance,
                "guidance": [guidance],
            }
            serialized["follow_up"] = follow_up
            serialized["summary"].update(
                follow_up=follow_up,
                follow_up_status="stale",
                follow_up_title=follow_up["title"],
                follow_up_summary=guidance,
                highlights=[guidance],
                approval_ready=False,
                evaluation_result_status="stale",
                submission_requires_polling=False,
                submission_outcome="stale",
                recheck_required=True,
                recheck_reason="prices_changed",
            )
            handoff = serialized.get("portal_handoff")
            if handoff:
                handoff.update(
                    receipt_status="stale",
                    manager_submission_status="unknown",
                    manager_decision=None,
                )
            return {"proposal_state": serialized, "summary": serialized["summary"]}
    handoff = serialized.get("portal_handoff")
    if handoff and handoff.get("receipt_status") == "current":
        current_snapshot = _portal_handoff_snapshot(
            record=proposal_state,
            trip_record=trip_record,
            user=user,
            trip_prices=read_trip_prices_for_owner(
                db_session, user_id=user.user_id, trip_id=trip_id
            ),
        )
        if snapshot_hash(current_snapshot) != handoff.get("source_snapshot_hash"):
            handoff.update(
                receipt_status="stale", manager_submission_status="unknown", manager_decision=None
            )
    return {
        "proposal_state": serialized,
        "summary": serialized["summary"],
    }


def _require_current_policy_for_submission(policy_payload: dict[str, Any]) -> str:
    policy_state = policy_payload.get("policy_state")
    if not isinstance(policy_state, dict):
        raise WorkspacePolicyMissingForSubmissionError(
            "This trip has no travel policy yet. Sync the policy for your organization "
            "before submitting for approval."
        )
    summary = policy_payload.get("summary")
    summary_dict = summary if isinstance(summary, dict) else {}
    freshness = policy_state.get("freshness")
    freshness_dict = freshness if isinstance(freshness, dict) else {}
    if (
        summary_dict.get("status") == "policy_state_invalid"
        or summary_dict.get("is_stale") is True
        or summary_dict.get("sync_status") != "current"
        or policy_state.get("sync_status") != "current"
        or freshness_dict.get("status") != "current"
    ):
        raise WorkspacePolicyStaleForSubmissionError(
            "This trip's saved travel policy has expired or is no longer current. "
            "Refresh the travel policy before submitting for approval."
        )
    organization_id = str(policy_state.get("organization_id") or "")
    constraint_set = policy_state.get("constraint_set")
    constraint_set_id = (
        str(constraint_set.get("policy_id") or "") if isinstance(constraint_set, dict) else ""
    )
    if not organization_id or not constraint_set_id:
        raise WorkspacePolicyMissingForSubmissionError(
            "This trip has no travel policy yet. Sync the policy for your organization "
            "before submitting for approval."
        )
    return organization_id


def submit_workspace_proposal_for_trip(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    scenario_id: str | None = None,
) -> dict[str, Any]:
    """Submit this trip to TPP for a policy verdict, building everything server-side.

    The traveller presses one button. The proposal and the TPP request envelope are
    derived from the persisted trip and its synced policy; no verdict is accepted from
    the caller, and no TPP payload is assembled in the browser.
    """

    from trip_planner.app.services.policy import get_workspace_policy_payload

    policy_payload = get_workspace_policy_payload(db_session, user=user, trip_id=trip_id)
    organization_id = _require_current_policy_for_submission(policy_payload)
    proposal_payload, resolved_scenario_id = build_workspace_submission_proposal(
        db_session,
        user=user,
        trip_id=trip_id,
        scenario_id=scenario_id,
    )

    proposal_id = str(proposal_payload["proposal_id"])
    request_payload = TPPRequestEnvelope(
        operation="submit_proposal",
        request_id=f"submit-proposal:{uuid4().hex}",
        correlation_id=TPPCorrelationId.from_value(f"submit-proposal:{trip_id}"),
        payload={"proposal": proposal_payload},
        transport_pattern="sync",
        organization_id=organization_id or None,
        trip_id=trip_id,
        proposal_id=proposal_id,
        submitted_at=_now_iso(),
        metadata={"source": "workspace_policy_tab"},
    ).to_dict()

    return save_workspace_proposal_submission(
        db_session,
        user=user,
        trip_id=trip_id,
        proposal_payload=proposal_payload,
        request_payload=request_payload,
        response_payload=None,
        proposal_version=str(proposal_payload.get("proposal_version") or "v1"),
        scenario_id=scenario_id or resolved_scenario_id,
    )


def save_workspace_proposal_submission(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    proposal_payload: dict[str, Any],
    request_payload: dict[str, Any],
    response_payload: dict[str, Any] | None,
    proposal_version: str,
    scenario_id: str | None,
) -> dict[str, Any]:
    trip_record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    if trip_record.mode != "business":
        raise ValueError("Only business trips can persist proposal lifecycle state.")

    from trip_planner.app.services.workspace import get_workspace_payload

    workspace = get_workspace_payload(db_session, user=user, trip_id=trip_id, include_debug=True)
    if workspace is None:
        raise WorkspaceProposalNotFoundError(f"Trip '{trip_id}' was not found.")
    rows = _submission_comparison_rows(_route_comparison(workspace))
    resolved_row = _submission_comparison_row(workspace, rows, scenario_id, explicit=True)
    _require_submission_route(rows)
    requested_scenario_id = scenario_id
    if resolved_row is not None:
        scenario_id = resolved_row["scenario_id"]
    elif rows and scenario_id is not None and scenario_id in _workspace_scenario_ids(workspace):
        raise WorkspaceProposalRouteUnavailableError(
            "The selected saved route could not be matched to a measured route."
        )
    scenario_id = _validate_persisted_scenario_id(workspace, scenario_id)
    source_version = _submission_source_version(
        workspace, requested_scenario_id, trip_id
    ) or _submission_source_version(workspace, scenario_id, trip_id)

    proposal = TripPlanProposal.from_dict(proposal_payload)
    if proposal.trip_id != trip_id:
        raise ValueError("proposal.trip_id must match the workspace trip.")

    request = TPPRequestEnvelope.from_dict(request_payload)
    if response_payload is None:
        # Every live submission needs a current saved policy, whichever route asked for it.
        from trip_planner.app.services.policy import get_workspace_policy_payload

        _require_current_policy_for_submission(
            get_workspace_policy_payload(db_session, user=user, trip_id=trip_id)
        )
    trip_prices = read_trip_prices_for_owner(db_session, user_id=user.user_id, trip_id=trip_id)
    try:
        response = _resolve_submission_response(
            request,
            response_payload,
            proposal_version=proposal_version,
            trip_record=trip_record,
            user=user,
            proposal=proposal,
            trip_prices=trip_prices,
        )
    except TPPTransportError as error:
        if not _should_persist_stored_policy_fallback(error):
            raise
        response = _fallback_submission_response(request=request, error=error)
    submission = TPPProposalSubmissionService(_PassiveTPPClient(response)).submit_proposal(
        request,
        proposal,
        proposal_version=proposal_version,
        scenario_id=scenario_id,
    )
    if resolved_row is not None:
        submission.linkage.scenario_id = scenario_id

    existing = _get_latest_proposal_state(db_session, trip_id=trip_id, user_id=user.user_id)
    proposal_state_id = (
        existing.proposal_state_id if existing is not None else f"proposal-state:{trip_id}"
    )
    record = existing or PersistedProposalState(
        proposal_state_id=proposal_state_id,
        trip_id=trip_id,
        user_id=user.user_id,
        owner_profile_id=_owner_profile_id(trip_record),
        proposal_id=proposal.proposal_id,
        proposal_version=proposal_version,
        scenario_id=submission.linkage.scenario_id,
        organization_id=submission.linkage.organization_id,
        execution_id=submission.execution_id,
        submission_status=submission.execution_status.state,
        evaluation_status=None,
        proposal_payload=proposal.to_dict(),
        submission_record=submission.to_dict(),
        evaluation_record={},
        summary={},
    )
    stored_proposal_payload = proposal.to_dict()
    stored_proposal_payload["price_evidence"] = policy_price_evidence(trip_prices)
    current_policy_context = policy_context_evidence(
        _get_latest_policy_record(db_session, trip_id=trip_id, user_id=user.user_id)
    )
    if current_policy_context is not None:
        stored_proposal_payload["policy_context"] = current_policy_context
    evaluation_history = _retained_evaluation_history(existing)
    if evaluation_history:
        stored_proposal_payload["evaluation_history"] = evaluation_history
    if source_version is not None:
        stored_proposal_payload["source_version"] = source_version

    record.owner_profile_id = _owner_profile_id(trip_record)
    record.proposal_id = proposal.proposal_id
    record.proposal_version = submission.linkage.proposal_version
    record.scenario_id = submission.linkage.scenario_id
    record.organization_id = submission.linkage.organization_id
    record.execution_id = submission.execution_id
    record.submission_status = submission.execution_status.state
    record.proposal_payload = stored_proposal_payload
    record.submission_record = submission.to_dict()
    _reset_evaluation_state(record)
    record.summary = _build_summary(
        submission_record=record.submission_record,
        evaluation_record={},
        proposal_payload=record.proposal_payload,
        persisted_follow_up=dict(existing.summary.get("follow_up") or {}) if existing else None,
    )
    _bind_portal_handoff_snapshot(
        record=record,
        trip_record=trip_record,
        user=user,
        trip_prices=trip_prices,
        status="awaiting_evaluation",
    )

    if existing is None:
        db_session.add(record)

    trip_record.updated_at = datetime.now(UTC)
    db_session.commit()
    db_session.refresh(record)
    return {
        "proposal_state": _serialize_proposal_state(record),
        "summary": dict(record.summary),
    }


def _evaluation_scenario_id(
    workspace: dict[str, Any],
    scenario_id: str | None,
    *,
    existing_scenario_id: str | None,
) -> str | None:
    """Keep the submission's recorded ID as the linkage a verdict without its own ID is
    checked against; an explicit alias must prove the same bundle to reuse it."""

    if scenario_id is None or scenario_id == existing_scenario_id:
        return scenario_id
    rows = _submission_comparison_rows(_route_comparison(workspace))
    resolved_row = _find_submission_comparison_row(workspace, rows, scenario_id)
    if resolved_row is None:
        return scenario_id
    stored_row = (
        _find_submission_comparison_row(workspace, rows, existing_scenario_id)
        if existing_scenario_id is not None
        else None
    )
    bundle_id = resolved_row.get("bundle_id")
    if stored_row is not None and (
        resolved_row is stored_row or (bool(bundle_id) and bundle_id == stored_row.get("bundle_id"))
    ):
        return existing_scenario_id
    return resolved_row.get("scenario_id")


def save_workspace_proposal_evaluation(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    request_payload: dict[str, Any],
    response_payload: dict[str, Any] | None,
    proposal_version: str,
    scenario_id: str | None,
) -> dict[str, Any]:
    trip_record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    if trip_record.mode != "business":
        raise ValueError("Only business trips can persist proposal lifecycle state.")

    existing = _get_latest_proposal_state(db_session, trip_id=trip_id, user_id=user.user_id)
    if existing is None:
        raise WorkspaceProposalNotFoundError(
            "Proposal evaluation cannot be stored before a proposal submission exists."
        )

    from trip_planner.app.services.workspace import get_workspace_payload

    workspace = get_workspace_payload(db_session, user=user, trip_id=trip_id, include_debug=True)
    if workspace is None:
        raise WorkspaceProposalNotFoundError(f"Trip '{trip_id}' was not found.")
    scenario_id = _validate_persisted_scenario_id(
        workspace,
        scenario_id,
        existing_scenario_id=existing.scenario_id,
    )
    scenario_id = _evaluation_scenario_id(
        workspace, scenario_id, existing_scenario_id=existing.scenario_id
    )

    request = _normalize_evaluation_request(
        TPPRequestEnvelope.from_dict(request_payload),
        existing=existing,
        proposal_version=proposal_version,
    )
    try:
        response = _resolve_evaluation_response(
            request,
            response_payload,
            existing=existing,
            proposal_version=proposal_version,
        )
        evaluation = TPPEvaluationResultIngestionService(
            _PassiveTPPClient(response)
        ).fetch_evaluation_result(
            request,
            proposal_version=proposal_version,
            scenario_id=scenario_id,
        )
    except TPPTransportError as error:
        if not _should_persist_stored_policy_fallback(error):
            raise
        existing.evaluation_status = "retry_scheduled"
        existing.evaluation_record = _fallback_evaluation_record(
            request=request,
            error=error,
            existing=existing,
        )
        existing.summary = _build_summary(
            submission_record=dict(existing.submission_record),
            evaluation_record=existing.evaluation_record,
            proposal_payload=dict(existing.proposal_payload),
            persisted_follow_up=dict(existing.summary.get("follow_up") or {}),
        )
        trip_record.updated_at = datetime.now(UTC)
        db_session.commit()
        db_session.refresh(existing)
        return {
            "proposal_state": _serialize_proposal_state(existing),
            "summary": dict(existing.summary),
        }
    if request.trip_id is not None and request.trip_id != trip_id:
        raise ValueError("evaluation request.trip_id must match the workspace trip.")
    if evaluation.linkage.trip_id != trip_id:
        raise ValueError("evaluation linkage.trip_id must match the workspace trip.")
    if evaluation.linkage.proposal_id != existing.proposal_id:
        raise ValueError("evaluation linkage.proposal_id must match the persisted proposal.")
    if evaluation.linkage.proposal_version != existing.proposal_version:
        raise ValueError(
            "evaluation linkage.proposal_version must match the persisted proposal version."
        )
    if (
        existing.scenario_id is not None
        and evaluation.linkage.scenario_id is not None
        and evaluation.linkage.scenario_id != existing.scenario_id
    ):
        raise ValueError("evaluation linkage.scenario_id must match the persisted proposal.")
    if (
        existing.organization_id is not None
        and evaluation.linkage.organization_id is not None
        and evaluation.linkage.organization_id != existing.organization_id
    ):
        raise ValueError("evaluation linkage.organization_id must match the persisted proposal.")

    existing.proposal_version = evaluation.linkage.proposal_version
    existing.scenario_id = evaluation.linkage.scenario_id
    existing.organization_id = evaluation.linkage.organization_id
    existing.execution_id = evaluation.linkage.execution_id or existing.execution_id
    existing.evaluation_status = evaluation.execution_status.state
    existing.evaluation_record = evaluation.to_dict()
    existing.summary = _build_summary(
        submission_record=dict(existing.submission_record),
        evaluation_record=existing.evaluation_record,
        proposal_payload=dict(existing.proposal_payload),
        persisted_follow_up=dict(existing.summary.get("follow_up") or {}),
    )
    _bind_portal_handoff_evaluation_snapshot(
        record=existing,
        current_snapshot=_portal_handoff_snapshot(
            record=existing,
            trip_record=trip_record,
            user=user,
            trip_prices=read_trip_prices_for_owner(
                db_session, user_id=user.user_id, trip_id=trip_id
            ),
        ),
    )

    trip_record.updated_at = datetime.now(UTC)
    db_session.commit()
    db_session.refresh(existing)
    return _serialize_proposal_state_with_policy_recheck(
        db_session,
        proposal_state=existing,
    )


def prepare_workspace_proposal_handoff(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    client: OwnerPortalReceiptClient | None = None,
    traveler_answers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Prepare a freshness-bound browser form without claiming it was submitted."""

    trip_record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    if trip_record.mode != "business":
        raise ValueError("Only business trips can prepare an approver portal handoff.")
    record = _get_latest_proposal_state(
        db_session,
        trip_id=trip_id,
        user_id=user.user_id,
    )
    if record is None or not record.evaluation_record.get("evaluation_result"):
        raise WorkspaceProposalHandoffNotReadyError(
            "Run and save the trip-planner policy check before preparing the handoff."
        )

    stored = dict(record.portal_handoff or {})
    retained_revision, record_id = record.updated_at, record.proposal_state_id
    # A fresh policy snapshot archives the active producer binding. Keep that
    # trip on the authenticated path even while only its prior versions remain;
    # losing the client must not downgrade it to an uncorrelated browser form.
    if (stored.get("producer_binding") or stored.get("producer_history")) and client is None:
        raise WorkspaceProposalHandoffNotReadyError(
            "This owner-bound handoff must use its authenticated browser review session."
        )
    if stored.get("status") not in {"eligible", "prepared"} or not stored.get("source_snapshot"):
        raise WorkspaceProposalHandoffNotReadyError(
            "Run the policy check again to bind this proposal to the portal handoff."
        )

    trip_prices = read_trip_prices_for_owner(
        db_session,
        user_id=user.user_id,
        trip_id=trip_id,
    )
    if not trip_prices:
        raise ValueError("Add at least one sourced trip price before preparing the handoff.")
    currencies = {price.currency for price in trip_prices}
    if currencies != {"USD"}:
        raise ValueError(
            "The approver portal currently accepts one USD price set; update the saved prices."
        )

    current_snapshot = _portal_handoff_snapshot(
        record=record,
        trip_record=trip_record,
        user=user,
        trip_prices=trip_prices,
    )
    policy_matches, _, _ = _policy_context_matches_current(db_session, proposal_state=record)
    if not policy_matches or snapshot_hash(current_snapshot) != stored.get("source_snapshot_hash"):
        raise WorkspaceProposalHandoffStaleError(
            "Trip facts, prices, or the saved policy result changed. Run the policy check again."
        )

    _require_unchanged_portal_traveler(db_session, user=user)
    action_url = portal_action_url()
    # Preparation is complete only once the outgoing form can be built. A mapping
    # failure must leave the saved verdict and any prior handoff state unchanged.
    try:
        fields: dict[str, str] = dict(
            _PORTAL_PREFILL_FIELDS.validate_python(build_portal_fields(current_snapshot)).items()
        )
    except ValidationError:
        # Reject mapper drift before either path can forward private facts or
        # establish producer authority. Validation errors contain input values.
        raise ValueError("The prepared portal form is invalid.") from None
    if client is not None:
        # Import here because preparation shares the saved-snapshot validation
        # above and the receipt service uses this module's ownership helpers.
        from trip_planner.app.services.portal_preparation import (
            prepare_owner_portal_handoff,
        )

        return prepare_owner_portal_handoff(
            db_session,
            user=user,
            record=record,
            trip_record=trip_record,
            snapshot=current_snapshot,
            fields=fields,
            client=client,
            traveler_answers=traveler_answers,
        )
    if traveler_answers:
        raise ValueError("Individual portal identity must be configured before completing answers.")
    # Retrying the same bound snapshot regenerates the form without rewriting
    # its preparation history. A changed saved verdict clears this timestamp.
    prepared_at = stored.get("prepared_at") if stored.get("status") == "prepared" else None
    handoff = {
        **stored,
        "status": "prepared",
        "prepared_at": prepared_at or _now_iso(),
        "manager_submission_status": "unknown",
        "manager_decision": None,
    }
    # Validate the complete public form before persisting preparation. The route's
    # response validation happens after this commit and cannot undo an invalid form.
    try:
        result = WorkspaceProposalHandoffResponse.model_validate(
            {
                "action_url": action_url,
                "method": "POST",
                "fields": fields,
                "handoff": _public_portal_handoff(handoff),
            }
        ).model_dump()
    except ValidationError:
        # Pydantic errors include input values; keep traveler facts out of logs.
        raise ValueError("The prepared portal form is invalid.") from None
    # A second workspace request can edit trip or price rows without updating
    # the proposal revision. Re-read those facts after mapping, just as the
    # authenticated preparation path does after its producer requests.
    db_session.expire_all()
    _require_unchanged_portal_traveler(db_session, user=user)
    trip_record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    latest_record = _get_latest_proposal_state(db_session, trip_id=trip_id, user_id=user.user_id)
    if latest_record is None:
        raise WorkspaceProposalHandoffStaleError(
            "The saved proposal was cleared while preparing the handoff. Run the policy check again."
        )
    latest_snapshot = _portal_handoff_snapshot(
        record=latest_record,
        trip_record=trip_record,
        user=user,
        trip_prices=read_trip_prices_for_owner(db_session, user_id=user.user_id, trip_id=trip_id),
    )
    latest_policy_matches, _, _ = _policy_context_matches_current(
        db_session, proposal_state=latest_record
    )
    if (
        not latest_policy_matches
        or snapshot_hash(latest_snapshot) != stored["source_snapshot_hash"]
    ):
        raise WorkspaceProposalHandoffStaleError(
            "Trip facts changed while preparing the handoff. Run the policy check again."
        )
    # Form mapping may overlap another policy check or authenticated preparation.
    # Commit only against the saved proposal we validated, so a delayed legacy
    # preparation cannot overwrite newer verdict or producer receipt authority.
    prepared = db_session.execute(
        update(PersistedProposalState)
        .where(PersistedProposalState.proposal_state_id == record_id)
        .where(PersistedProposalState.updated_at == retained_revision)
        .values(portal_handoff=handoff)
        .returning(PersistedProposalState.proposal_state_id)
        .execution_options(synchronize_session=False)
    ).scalar_one_or_none()
    if prepared is None:
        db_session.rollback()
        raise WorkspaceProposalHandoffStaleError(
            "The saved proposal changed while preparing the handoff. Run the policy check again."
        )
    trip_record.updated_at = datetime.now(UTC)
    db_session.commit()
    db_session.refresh(record)
    return result


def save_workspace_proposal_follow_up(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    status: str,
    summary: str,
    title: str | None,
    notes: list[str],
    selected_alternative: dict[str, Any] | None,
    requested_exception: dict[str, Any] | None,
) -> dict[str, Any]:
    trip_record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    if trip_record.mode != "business":
        raise ValueError("Only business trips can persist proposal lifecycle state.")

    existing = _get_latest_proposal_state(db_session, trip_id=trip_id, user_id=user.user_id)
    if existing is None:
        raise WorkspaceProposalNotFoundError(
            "Proposal follow-up cannot be stored before a proposal submission exists."
        )

    existing_follow_up = _resolved_follow_up_payload(existing)
    proposal_payload = dict(existing.proposal_payload)
    serialized_exception: dict[str, Any] | None = None
    if requested_exception is not None:
        serialized_exception = ExceptionRequest(**requested_exception).to_dict()
        proposal_payload["requested_exception"] = serialized_exception

    manual_follow_up = {
        "manual": True,
        "status": status,
        "path": _resolve_manual_follow_up_path(
            existing_follow_up=existing_follow_up,
            status=status,
        ),
        "title": title or existing.summary.get("follow_up_title") or "Workspace follow-up updated",
        "summary": summary,
        "notes": list(notes),
        "selected_alternative": dict(selected_alternative) if selected_alternative else None,
        "updated_at": _now_iso(),
    }
    if serialized_exception is not None:
        manual_follow_up["requested_exception"] = serialized_exception

    existing.proposal_payload = proposal_payload
    existing.summary = _build_summary(
        submission_record=dict(existing.submission_record),
        evaluation_record=dict(existing.evaluation_record),
        proposal_payload=proposal_payload,
        persisted_follow_up=manual_follow_up,
    )

    trip_record.updated_at = datetime.now(UTC)
    db_session.commit()
    db_session.refresh(existing)
    return _serialize_proposal_state_with_policy_recheck(
        db_session,
        proposal_state=existing,
    )


def save_workspace_proposal_reoptimize(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    comparable_refs: dict[str, list[str]],
    justification_refs: dict[str, list[str]],
) -> dict[str, Any]:
    trip_record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    if trip_record.mode != "business":
        raise ValueError("Only business trips can persist proposal lifecycle state.")

    existing = _get_latest_proposal_state(db_session, trip_id=trip_id, user_id=user.user_id)
    if existing is None:
        raise WorkspaceProposalNotFoundError(
            "Proposal reoptimization cannot run before a proposal submission exists."
        )

    proposal_payload = dict(existing.proposal_payload)
    evaluation_payload = dict(existing.evaluation_record.get("evaluation_result") or {})
    if not evaluation_payload:
        raise ValueError("Proposal reoptimization requires a stored policy evaluation result.")
    source_version_payload = proposal_payload.get("source_version")
    follow_up = _resolved_follow_up_payload(existing)
    follow_up["manual"] = True
    if _supported_source_version(source_version_payload):
        plan = TPPReoptimizationService().plan_reoptimization(
            TripPlanProposal.from_dict(proposal_payload),
            PolicyEvaluationResult.from_dict(evaluation_payload),
            PolicyReoptimizationContext(
                source_version=ScenarioVersion.from_dict(source_version_payload),
                comparable_refs=comparable_refs,
                justification_refs=justification_refs,
            ),
        )
        follow_up["reoptimization_plan"] = plan.to_dict()
        follow_up["status"] = "reoptimized"
        follow_up["path"] = "reoptimization"
        follow_up["title"] = follow_up.get("title") or "Reoptimization plan ready"
        follow_up["summary"] = follow_up.get("summary") or plan.target_title
    else:
        follow_up.pop("reoptimization_plan", None)
        follow_up.update(_no_scenario_lineage_follow_up())
    follow_up["updated_at"] = _now_iso()

    existing.summary = _build_summary(
        submission_record=dict(existing.submission_record),
        evaluation_record=dict(existing.evaluation_record),
        proposal_payload=proposal_payload,
        persisted_follow_up=follow_up,
    )

    trip_record.updated_at = datetime.now(UTC)
    db_session.commit()
    db_session.refresh(existing)
    return _serialize_proposal_state_with_policy_recheck(
        db_session,
        proposal_state=existing,
    )


def refresh_workspace_proposal_status(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
) -> dict[str, Any]:
    trip_record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    if trip_record.mode != "business":
        raise ValueError("Only business trips can persist proposal lifecycle state.")

    existing = _get_latest_proposal_state(db_session, trip_id=trip_id, user_id=user.user_id)
    if existing is None:
        raise WorkspaceProposalNotFoundError(
            "Proposal status cannot be refreshed before a proposal submission exists."
        )
    if not existing.execution_id:
        raise ValueError("Proposal status cannot be refreshed without an execution_id.")

    poll_request = _make_runtime_request(
        operation="poll_execution_status",
        record=existing,
        payload={
            "proposal_version": existing.proposal_version,
            "execution_id": existing.execution_id,
        },
    )
    try:
        polled_response = HTTPTPPIntegrationClient().poll_execution_status(poll_request)
        _update_submission_record_from_poll(
            record=existing,
            request=poll_request,
            response=polled_response,
        )
        existing.summary = _build_summary(
            submission_record=dict(existing.submission_record),
            evaluation_record=dict(existing.evaluation_record),
            proposal_payload=dict(existing.proposal_payload),
            persisted_follow_up=dict(existing.summary.get("follow_up") or {}),
        )
        trip_record.updated_at = datetime.now(UTC)
        db_session.commit()
        db_session.refresh(existing)
    except (TPPTransportError, ValueError) as error:
        _persist_submission_refresh_failure(
            record=existing,
            request=poll_request,
            error=error,
        )
        existing.summary = _build_summary(
            submission_record=dict(existing.submission_record),
            evaluation_record=dict(existing.evaluation_record),
            proposal_payload=dict(existing.proposal_payload),
            persisted_follow_up=dict(existing.summary.get("follow_up") or {}),
        )
        trip_record.updated_at = datetime.now(UTC)
        db_session.commit()
        db_session.refresh(existing)
        return {
            "proposal_state": _serialize_proposal_state(existing),
            "summary": dict(existing.summary),
        }

    # TPP reports an execution as "deferred" until a person APPROVES the trip — its status is
    # derived from the trip plan's approval state — while the policy verdict is available
    # from the result endpoint as soon as evaluation finishes. Waiting for "succeeded" before
    # reading the verdict latched a compliant trip at "deferred" forever, because approval
    # happens in TPP's manager portal, which this workspace never reached. So the verdict is
    # fetched for every non-terminal state too; if TPP has none yet, nothing is recorded.
    polled_state = polled_response.execution_status.state
    # A policy refusal also has a completed verdict, even though TPP marks the
    # submission execution as failed. Save that result for Print / Export and
    # the portal handoff; a transport failure still cannot authorize either.
    policy_refused = polled_state == "failed" and (
        polled_response.result_payload.get("queue_state") == "blocked_by_policy"
        or (polled_response.error is not None and polled_response.error.category == "policy")
    )
    verdict_may_exist = (
        polled_state in {"deferred", "running", "accepted"} or policy_refused
    ) and bool(existing.execution_id)
    if verdict_may_exist:
        early_request = _make_runtime_request(
            operation="fetch_evaluation_result",
            record=existing,
            payload={
                "proposal_version": existing.proposal_version,
                "execution_id": existing.execution_id,
            },
        )
        try:
            return save_workspace_proposal_evaluation(
                db_session,
                user=user,
                trip_id=trip_id,
                request_payload=early_request.to_dict(),
                response_payload=None,
                proposal_version=existing.proposal_version,
                scenario_id=existing.scenario_id,
            )
        except EvaluationResultIngestionError, TPPTransportError, ValueError:
            # No verdict yet is the normal answer while evaluation runs: keep the polled
            # status, and do not record it as a failure.
            db_session.rollback()
            db_session.refresh(existing)

    if polled_state == "succeeded":
        evaluation_request = _make_runtime_request(
            operation="fetch_evaluation_result",
            record=existing,
            payload={
                "proposal_version": existing.proposal_version,
                "execution_id": existing.execution_id,
            },
        )
        try:
            return save_workspace_proposal_evaluation(
                db_session,
                user=user,
                trip_id=trip_id,
                request_payload=evaluation_request.to_dict(),
                response_payload=None,
                proposal_version=existing.proposal_version,
                scenario_id=existing.scenario_id,
            )
        except (EvaluationResultIngestionError, TPPTransportError, ValueError) as error:
            _persist_evaluation_refresh_failure(
                record=existing,
                request=evaluation_request,
                error=error,
            )
            existing.summary = _build_summary(
                submission_record=dict(existing.submission_record),
                evaluation_record=dict(existing.evaluation_record),
                proposal_payload=dict(existing.proposal_payload),
                persisted_follow_up=dict(existing.summary.get("follow_up") or {}),
            )
            trip_record.updated_at = datetime.now(UTC)
            db_session.commit()
            db_session.refresh(existing)
            return {
                "proposal_state": _serialize_proposal_state(existing),
                "summary": dict(existing.summary),
            }

    return {
        "proposal_state": _serialize_proposal_state(existing),
        "summary": dict(existing.summary),
    }
