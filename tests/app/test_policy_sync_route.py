"""The workspace must be able to obtain a policy, or approval can never begin.

Issue #1731 was closed as completed while `policy_state` stayed absent for every trip,
so `buildProposalSubmissionPayload` threw "Policy context is not available for this
workspace" and the Policy tab's button appeared to do nothing. Nothing in the product
called `PUT /workspace/{id}/policy`, and no caller could reasonably hand-assemble a
TPPRequestEnvelope.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from trip_planner.app.main import create_app
from trip_planner.app.services import workspace as workspace_service
from trip_planner.app.services.policy import resolve_configured_organization_id
from trip_planner.app.services.proposal import (
    WorkspaceProposalRouteUnavailableError,
    _home_airport_from_workspace,
    _selected_scenario_row,
    _validate_persisted_scenario_id,
)
from trip_planner.integrations.tpp import (
    TPPRequestEnvelope,
    TPPResponseEnvelope,
    TPPTransportError,
)
from trip_planner.itinerary.search import materialized_itinerary_scenario_id
from trip_planner.persistence.db import get_session_factory, reset_database_state
from trip_planner.persistence.models.policy import PersistedPolicyState
from trip_planner.persistence.models.session import PersistedPlanningSessionState


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("TRIP_PLANNER_DATABASE_URL", f"sqlite:///{tmp_path / 'sync.db'}")
    reset_database_state()
    app = create_app()
    with TestClient(app) as test_client:
        test_client.post(
            "/api/auth/signup",
            json={
                "email": "sync@example.com",
                "password": "password123",
                "display_name": "Sync Owner",
            },
        )
        yield test_client
    reset_database_state()


def _business_trip(client: TestClient) -> str:
    created = client.post(
        "/api/trips",
        json={
            "title": "Client visit",
            "summary": "Quarterly review",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-10-12",
                "end_date": "2026-10-15",
                "duration_days": 4,
                "primary_regions": ["Chicago"],
                "traveler_party": {"kind": "solo", "traveler_count": 1, "notes": ""},
            },
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["trip"]["trip_id"]


def test_sync_endpoint_is_reachable_and_not_a_404(client: TestClient) -> None:
    """The route must exist. Before this change there was no way to obtain a policy."""
    trip_id = _business_trip(client)
    response = client.post(f"/api/workspace/{trip_id}/policy/sync", json={})
    # Whatever the TPP outcome, the endpoint must be routed and must not 404/405.
    assert response.status_code not in {404, 405}


def test_sync_persists_policy_from_successful_tpp_response(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import trip_planner.app.services.policy as policy_service

    monkeypatch.setenv("TPP_ORGANIZATION_ID", "org-acme")
    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "fixtures/integrations/tpp/policy/standard_policy_sync.json"
    )
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))

    def tpp_response(
        request: TPPRequestEnvelope,
        _response_payload: dict[str, Any] | None,
        *,
        trip_plan_payload: dict[str, Any],
    ) -> TPPResponseEnvelope:
        assert request.organization_id == "org-acme"
        assert request.trip_id == trip_id
        assert trip_plan_payload
        response = fixture["response"].copy()
        response["request_id"] = request.request_id
        response["correlation_id"] = request.correlation_id.to_dict()
        return TPPResponseEnvelope.from_dict(response)

    monkeypatch.setattr(policy_service, "_resolve_policy_response", tpp_response)
    trip_id = _business_trip(client)
    response = client.post(f"/api/workspace/{trip_id}/policy/sync", json={})
    assert response.status_code == 200, response.text
    policy_state = response.json()["policy_state"]
    assert policy_state["organization_id"] == "org-acme"
    assert policy_state["constraint_set"]["policy_id"] == "policy-standard-2026-02"
    workspace = client.get(f"/api/workspace/{trip_id}")
    assert workspace.status_code == 200, workspace.text
    persisted = workspace.json()["policy_state"]
    assert persisted["organization_id"] == "org-acme"
    assert persisted["constraint_set"]["policy_id"] == "policy-standard-2026-02"


def test_submission_rejects_scenario_outside_trip_workspace() -> None:
    workspace = {
        "route_comparison": {
            "scenarios": [{"scenario_id": "scenario:trip-one:1", "title": "Own scenario"}]
        }
    }
    assert (
        _selected_scenario_row(workspace, "scenario:trip-one:1")
        == workspace["route_comparison"]["scenarios"][0]
    )
    with pytest.raises(ValueError, match="not in this trip's workspace"):
        _selected_scenario_row(workspace, "scenario:trip-two:1")


def test_submission_maps_current_saved_snapshot_to_materialized_row() -> None:
    saved_row = {"scenario_id": "saved:one", "title": "Saved itinerary"}
    comparison = {
        "lead_scenario_id": "other",
        "scenarios": [
            {"scenario_id": "other"},
            saved_row,
        ],
    }
    workspace = {
        "route_comparison": comparison,
        "session": {"current_saved_scenario_id": "saved:one"},
        "saved_scenarios": [
            {
                "saved_scenario_id": "saved:one",
                "current_version_id": "version:one",
                "versions": [
                    {
                        "version_id": "version:one",
                        "snapshot_refs": {
                            "itinerary_scenario_id": "snapshot:one",
                        },
                    }
                ],
            }
        ],
    }
    assert _selected_scenario_row(workspace, None) == saved_row
    assert _selected_scenario_row(workspace, "snapshot:one") == saved_row
    with pytest.raises(ValueError, match="not in this trip's workspace"):
        _selected_scenario_row(workspace, "snapshot:foreign")

    saved_row["state"] = "rejected"
    comparison["lead_scenario_id"] = "saved:one"
    assert _selected_scenario_row(workspace, None) == {"scenario_id": "other"}
    for scenario_id in ("saved:one", "snapshot:one"):
        with pytest.raises(WorkspaceProposalRouteUnavailableError, match="rejected route"):
            _selected_scenario_row(workspace, scenario_id)


def test_submission_resolves_snapshot_and_legacy_rank_id_after_rerank() -> None:
    saved_row = {
        "scenario_id": "saved:one",
        "title": "Saved itinerary",
        "bundle_id": "bundle:lead",
        "state": "baseline",
    }
    workspace: dict[str, Any] = {
        "trip_record": {"trip": {"trip_id": "trip-one"}},
        "route_comparison": {
            "trip_id": "trip-one",
            "lead_scenario_id": "scenario:trip-one:bundle:lead",
            "scenarios": [
                {
                    "scenario_id": "scenario:trip-one:bundle:lead",
                    "bundle_id": "bundle:lead",
                    "state": "baseline",
                },
                {
                    "scenario_id": "scenario:trip-one:bundle:rejected",
                    "bundle_id": "bundle:rejected",
                    "state": "rejected",
                },
                saved_row,
            ],
        },
        "session": {
            "current_saved_scenario_id": "saved:one",
            "recent_option_presentations": [
                {
                    "option_set_id": "option-set:trip-one:workspace-panel",
                    "rejected_option_ids": ["scenario:trip-one:1"],
                    "scenario_bundle_ids": {"scenario:trip-one:1": "bundle:rejected"},
                    "surfaced_option_ids": [
                        "scenario:trip-one:bundle:lead",
                        "scenario:trip-one:bundle:rejected",
                    ],
                }
            ],
        },
        "saved_scenarios": [
            {
                "saved_scenario_id": "saved:one",
                "current_version_id": "version:one",
                "versions": [
                    {
                        "version_id": "version:one",
                        "snapshot_refs": {"itinerary_scenario_id": "snapshot:one"},
                    }
                ],
            }
        ],
    }
    assert _selected_scenario_row(workspace, "snapshot:one") == saved_row
    with pytest.raises(WorkspaceProposalRouteUnavailableError, match="rejected route"):
        _selected_scenario_row(workspace, "scenario:trip-one:1")
    workspace["route_comparison"]["scenarios"][1]["state"] = "active"
    reopened = _selected_scenario_row(workspace, "scenario:trip-one:1")
    assert reopened is not None
    assert reopened["scenario_id"] == "scenario:trip-one:bundle:rejected"


def test_submission_implicit_selection_uses_comparison_when_saved_ref_is_stale() -> None:
    lead = {"scenario_id": "scenario:lead"}
    workspace = {
        "route_comparison": {"lead_scenario_id": "scenario:lead", "scenarios": [lead]},
        "saved_scenarios": [
            {
                "saved_scenario_id": "saved:stale",
                "current_version_id": "version:stale",
                "versions": [
                    {
                        "version_id": "version:stale",
                        "snapshot_refs": {
                            "itinerary_scenario_id": "snapshot:stale",
                        },
                    }
                ],
            }
        ],
    }
    assert _selected_scenario_row(workspace, None) == lead


def test_submission_uses_persisted_origin_not_destination_regions() -> None:
    workspace = {
        "trip_record": {"trip": {"trip_frame": {"origin": "Boston", "primary_regions": ["Japan"]}}}
    }
    assert _home_airport_from_workspace(workspace) == "Boston"


def test_persisted_scenario_validation_allows_legacy_fixture_ids_without_workspace() -> None:
    assert _validate_persisted_scenario_id({}, "scenario-a") == "scenario-a"


def test_persisted_scenario_validation_rejects_foreign_ids_when_workspace_has_scenarios(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TRIP_PLANNER_ALLOW_FIXTURE_TPP_RESPONSES", raising=False)
    workspace = {
        "route_comparison": {
            "scenarios": [{"scenario_id": "scenario:trip-one:1", "title": "Own scenario"}]
        }
    }
    assert (
        _validate_persisted_scenario_id(workspace, "scenario:trip-one:1") == "scenario:trip-one:1"
    )
    with pytest.raises(ValueError, match="not in this trip's workspace"):
        _validate_persisted_scenario_id(workspace, "scenario:trip-two:1")
    with pytest.raises(ValueError, match="not in this trip's workspace"):
        _validate_persisted_scenario_id(workspace, "scenario-a")


def test_sync_without_configured_organization_says_so(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TPP_ORGANIZATION_ID", raising=False)
    trip_id = _business_trip(client)
    response = client.post(f"/api/workspace/{trip_id}/policy/sync", json={})
    assert response.status_code == 503
    assert "TPP_ORGANIZATION_ID" in response.text


def test_organization_comes_from_deployment_config_not_the_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A traveller must never be asked to type an organization id."""
    monkeypatch.delenv("TPP_ORGANIZATION_ID", raising=False)
    with pytest.raises(ValueError, match="TPP_ORGANIZATION_ID"):
        resolve_configured_organization_id()
    monkeypatch.setenv("TPP_ORGANIZATION_ID", "org-northwind")
    assert resolve_configured_organization_id() == "org-northwind"


def test_sync_rejects_caller_selected_organization(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TPP_ORGANIZATION_ID", "org-northwind")
    trip_id = _business_trip(client)
    response = client.post(
        f"/api/workspace/{trip_id}/policy/sync",
        json={"organization_id": "org-unrelated"},
    )
    assert response.status_code == 422


def test_submit_missing_trip_returns_not_found(client: TestClient) -> None:
    response = client.post("/api/workspace/missing-trip/proposal/submit", json={})
    assert response.status_code == 404


def test_submit_without_a_policy_explains_the_missing_step(client: TestClient) -> None:
    """The old failure mode was a silent no-op; it must now say what is missing."""
    trip_id = _business_trip(client)
    response = client.post(f"/api/workspace/{trip_id}/proposal/submit", json={})
    assert response.status_code == 400
    assert "policy" in response.text.lower()


@pytest.mark.parametrize("reject_route", [False, True], ids=["active-route", "reopened-route"])
def test_submit_builds_costed_proposal_not_policy_preview(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, reject_route: bool
) -> None:
    """Server submit must not reuse the zero-cost policy preview envelope."""
    for key, value in _focused_live_tpp_env().items():
        monkeypatch.setenv(key, value)
    calls = _install_focused_live_tpp_transport(monkeypatch)

    trip_id = _business_trip(client)
    sync_response = client.post(f"/api/workspace/{trip_id}/policy/sync", json={})
    assert sync_response.status_code == 200, sync_response.text

    price_response = client.put(
        f"/api/workspace/{trip_id}/prices",
        json={
            "component": "transport",
            "transport_category": "air",
            "amount": 620.0,
            "evidence_url": "https://example.com/test/selected-fare",
            "lowest_evidence_url": "https://example.com/test/comparison-fare",
            "lowest_amount": 400.0,
            "currency": "USD",
            "note": "Entered fare for native proposal submit test",
            "evidence_attested": True,
            "cabin_class": "economy",
            "flight_hours": 2.5,
        },
    )
    assert price_response.status_code == 200, price_response.text

    workspace_url = f"/api/workspace/{trip_id}"
    submit_url = f"{workspace_url}/proposal/submit"
    if reject_route:
        workspace = client.get(workspace_url)
        assert workspace.status_code == 200, workspace.text
        (route,) = workspace.json()["route_comparison"]["scenarios"]
        scenario_id = route["scenario_id"]
        action_url = f"{workspace_url}/route-options/{route['route_option_id']}/action"
        rejected = client.post(action_url, json={"action_type": "reject"})
        assert rejected.status_code == 200, rejected.text
        assert _selected_scenario_row(rejected.json(), None) is None
        with pytest.raises(ValueError, match="rejected route"):
            _selected_scenario_row(rejected.json(), scenario_id)

        implicit = client.post(submit_url, json={})
        assert implicit.status_code == 400, implicit.text
        assert "Reopen a route" in implicit.json()["detail"]
        explicit = client.post(submit_url, json={"scenario_id": scenario_id})
        assert explicit.status_code == 400, explicit.text
        assert "rejected route" in explicit.json()["detail"]
        direct = client.put(
            f"{workspace_url}/proposal",
            json={
                "scenario_id": scenario_id,
                "proposal_version": "v1",
                "proposal": {},
                "request": {},
            },
        )
        assert direct.status_code == 400, direct.text
        assert "rejected route" in direct.json()["detail"]
        assert not any(call["path"] == "/api/planner/proposals" for call in calls)

        reopened = client.post(action_url, json={"action_type": "reopen"})
        assert reopened.status_code == 200, reopened.text

    submit_response = client.post(submit_url, json={})
    assert submit_response.status_code == 200, submit_response.text
    proposal_state = submit_response.json()["proposal_state"]
    proposal_payload = proposal_state["proposal"]
    assert proposal_state["organization_id"] == "org-northwind"
    assert proposal_payload["proposal_id"] == f"proposal:{trip_id}"
    assert "proposal-preview" not in proposal_payload["proposal_id"]
    assert proposal_payload["cost_summary"]["total_estimated_cost"] == 620.0
    assert sum(call["path"] == "/api/planner/proposals" for call in calls) == 1


@pytest.mark.parametrize("reference", ["current-id", "recorded-alias", "unbound-snapshot"])
def test_direct_proposal_submission_refuses_rejected_route_when_another_is_eligible(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, reference: str
) -> None:
    from scripts import check_full_product_verification as verifier

    for key, value in _focused_live_tpp_env().items():
        monkeypatch.setenv(key, value)
    calls = _install_focused_live_tpp_transport(monkeypatch)
    build_search = workspace_service._build_runtime_scenario_search_for_trip
    reranked = False

    def search_with_alternate(**kwargs: Any) -> dict[str, Any]:
        search = build_search(**kwargs)
        if search["scenarios"]:
            lead, *_ = search["scenarios"]
            bundle_id = "bundle:proposal-alternate"
            alternate = {
                **lead,
                "bundle_id": bundle_id,
                "rank": 2,
                "scenario_id": materialized_itinerary_scenario_id(
                    kwargs["record"].trip_id, bundle_id
                ),
            }
            search["scenarios"] = (
                [{**alternate, "rank": 1}, {**lead, "rank": 2}] if reranked else [lead, alternate]
            )
        return search

    monkeypatch.setattr(
        workspace_service, "_build_runtime_scenario_search_for_trip", search_with_alternate
    )
    trip_id = _business_trip(client)
    url = f"/api/workspace/{trip_id}"
    initial = client.get(url)
    assert initial.status_code == 200, initial.text
    target, alternate = initial.json()["route_comparison"]["scenarios"]
    target_id = target["scenario_id"]
    action_url = f"{url}/route-options/{target_id}/action"
    rejected = client.post(action_url, json={"action_type": "reject"})
    assert rejected.status_code == 200, rejected.text
    scenario_id = target_id if reference == "current-id" else f"scenario:{trip_id}:1"
    saved = None
    if reference != "current-id":
        base_saved = initial.json()["saved_scenarios"][0]
        base_version = next(
            version
            for version in base_saved["versions"]
            if version["version_id"] == base_saved["current_version_id"]
        )
        saved_response = client.post(
            f"/api/trips/{trip_id}/saved-scenarios",
            json={
                "title": "Saved route before reranking",
                "label": "compliant_first",
                "snapshot_refs": {
                    **base_version["snapshot_refs"],
                    "itinerary_scenario_id": scenario_id,
                    "policy_state_id": f"policy-state:{trip_id}",
                },
            },
        )
        assert saved_response.status_code == 201, saved_response.text
        saved = saved_response.json()["saved_scenario"]
    if reference == "recorded-alias":
        with get_session_factory()() as db_session:
            session = db_session.get(PersistedPlanningSessionState, f"session:{trip_id}")
            assert session is not None
            presentation = session.recent_option_presentations[0]
            session.recent_option_presentations = [
                {
                    **presentation,
                    "scenario_bundle_ids": {
                        **presentation["scenario_bundle_ids"],
                        scenario_id: target["bundle_id"],
                    },
                }
            ]
            db_session.commit()

    reranked = True
    comparison_response = client.get(url)
    assert comparison_response.status_code == 200, comparison_response.text
    workspace = comparison_response.json()
    first, second = workspace["route_comparison"]["scenarios"]
    assert (first["scenario_id"], second["scenario_id"]) == (alternate["scenario_id"], target_id)
    assert second["state"] == "rejected"
    assert _selected_scenario_row(workspace, None) == first

    proposal = verifier._proposal_payload(trip_id)
    payload = {
        "scenario_id": scenario_id,
        "proposal_version": "v1",
        "proposal": proposal,
        "request": verifier._prepared_submission_request(trip_id, proposal["proposal_id"]),
    }
    direct = client.put(f"{url}/proposal", json=payload)
    assert direct.status_code == 400
    expected_error = "could not be matched" if reference == "unbound-snapshot" else "rejected route"
    assert expected_error in direct.json()["detail"]
    assert not any(call["path"] == "/api/planner/proposals" for call in calls)
    if reference == "unbound-snapshot":
        return

    reopened = client.post(action_url, json={"action_type": "reopen"})
    assert reopened.status_code == 200, reopened.text
    if saved is not None:
        response = verifier._fixture("proposal_submit_deferred.json")["response"]
        payload["response"] = {
            **response,
            "result_payload": {**response["result_payload"], "scenario_id": scenario_id},
        }
    synced = client.post(f"{url}/policy/sync", json={})
    assert synced.status_code == 200, synced.text
    submitted = client.put(f"{url}/proposal", json=payload)
    assert submitted.status_code == 200, submitted.text
    state = submitted.json()["proposal_state"]
    assert state["scenario_id"] == target_id
    if saved is not None:
        assert state["submission"]["linkage"]["scenario_id"] == target_id
        assert state["proposal"]["source_version"]["version_id"] == saved["current_version_id"]


def _focused_live_tpp_env() -> dict[str, str]:
    return {
        "TPP_BASE_URL": "http://tpp.example.test",
        "TPP_ACCESS_TOKEN": "live-verifier-token",
        "TPP_OIDC_PROVIDER": "okta",
        "TPP_ORGANIZATION_ID": "org-northwind",
    }


def _install_focused_live_tpp_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> list[dict[str, Any]]:
    from trip_planner.integrations.tpp import client as tpp_client_module

    calls: list[dict[str, Any]] = []
    outcomes_by_execution: dict[str, str] = {}

    def fake_send_json_request(
        self: Any,
        *,
        method: str,
        path: str,
        url: str,
        json_payload: dict[str, Any],
    ) -> dict[str, Any]:
        calls.append(
            {
                "method": method,
                "path": path,
                "url": url,
                "payload": json.loads(json.dumps(json_payload)),
            }
        )
        if method == "GET" and path == "/api/planner/policy-snapshot":
            req = dict(json_payload.get("request") or {})
            now = datetime.now(UTC)
            return {
                "trip_id": req.get("trip_id", "trip-unknown"),
                "freshness": "current",
                "generated_at": now.isoformat().replace("+00:00", "Z"),
                "expires_at": (now + timedelta(days=1)).isoformat().replace("+00:00", "Z"),
                "invalidated_at": None,
                "invalidation_reason": None,
                "policy_status": "pass",
                "booking_requirements": [
                    {
                        "code": "approved_channel",
                        "summary": "Book through an approved channel.",
                    }
                ],
                "documentation_rules": [
                    {
                        "code": "fare_evidence",
                        "summary": "Attach lowest fare evidence.",
                    }
                ],
                "approval_triggers": [
                    {
                        "code": "manager_review",
                        "summary": "Manager approval required.",
                    }
                ],
                "airfare_rules": {
                    "max_cabin": "economy",
                    "max_over_lowest_fare_usd": 100,
                },
                "lodging_rules": {"max_nightly_rate_usd": 325},
                "ground_transport_rules": {},
                "meal_rules": {},
                "budget_rules": {},
                "comparable_requirements": {"lodging": 1},
                "versioning": {
                    "contract_version": "2026-04-11",
                    "policy_version": "2026.11",
                    "planner_known_policy_version": None,
                    "compatible_with_planner_cache": True,
                    "etag": "policy-ext-northwind-2026-11",
                },
            }
        if method == "POST" and path == "/api/planner/proposals":
            req = dict(json_payload.get("request") or {})
            trip_plan = dict(json_payload.get("trip_plan") or {})
            trip_id = str(req.get("trip_id") or trip_plan.get("trip_id") or "trip-unknown")
            proposal_id = str(req.get("proposal_id") or f"proposal:{trip_id}")
            selected_fare = float(trip_plan.get("selected_fare") or 0.0)
            lowest_fare = float(trip_plan.get("lowest_fare") or selected_fare)
            execution_id = "exec-ext-northwind-001"
            is_compliant = selected_fare <= lowest_fare
            outcomes_by_execution[execution_id] = "compliant" if is_compliant else "non_compliant"
            if is_compliant:
                return {
                    "operation": "submit_proposal",
                    "submission_status": "submitted",
                    "request_id": "tpp-submit-ext-001",
                    "correlation_id": {
                        "value": f"submit-proposal:{trip_id}",
                        "issued_by": "tpp",
                    },
                    "transport_pattern": "deferred",
                    "execution_status": {
                        "state": "deferred",
                        "terminal": False,
                        "summary": "Proposal queued for evaluation",
                        "poll_after_seconds": 0,
                        "external_status": "202 Accepted",
                        "updated_at": "2026-11-20T12:00:01Z",
                    },
                    "result_payload": {
                        "execution_id": execution_id,
                        "queue_state": "waiting_for_policy_engine",
                        "trip_id": trip_id,
                        "proposal_id": proposal_id,
                    },
                    "received_at": "2026-11-20T12:00:01Z",
                    "status_endpoint": (
                        f"http://tpp.example.test/api/planner/proposals/{proposal_id}"
                        f"/executions/{execution_id}"
                    ),
                }
            return {
                "operation": "submit_proposal",
                "submission_status": "rejected",
                "request_id": "tpp-submit-ext-001",
                "correlation_id": {
                    "value": f"submit-proposal:{trip_id}",
                    "issued_by": "tpp",
                },
                "transport_pattern": "sync",
                "execution_status": {
                    "state": "failed",
                    "terminal": True,
                    "summary": "Proposal blocked by policy",
                    "external_status": "200 OK",
                    "updated_at": "2026-11-20T12:00:01Z",
                },
                "result_payload": {
                    "execution_id": execution_id,
                    "queue_state": "blocked_by_policy",
                    "trip_id": trip_id,
                    "proposal_id": proposal_id,
                    "blocking_codes": ["fare_above_lowest"],
                },
                "error": {
                    "code": "proposal_blocked_by_policy",
                    "message": "Selected fare exceeds lowest available fare.",
                    "category": "policy",
                    "retryable": False,
                },
                "received_at": "2026-11-20T12:00:01Z",
                "status_endpoint": (
                    f"http://tpp.example.test/api/planner/proposals/{proposal_id}"
                    f"/executions/{execution_id}"
                ),
            }
        if method == "GET" and "/executions/" in path and not path.endswith("/evaluation-result"):
            execution_id = path.rsplit("/", 1)[-1]
            proposal_id = str(json_payload.get("proposal_id") or "proposal-unknown")
            outcome = outcomes_by_execution.get(execution_id, "compliant")
            if execution_id == "exec-001" or outcome == "compliant":
                return {
                    "operation": "poll_execution_status",
                    "transport_pattern": "deferred",
                    "execution_status": {
                        "state": "deferred",
                        "terminal": False,
                        "summary": "Awaiting evaluator completion",
                        "updated_at": "2026-11-20T12:00:02Z",
                    },
                    "result_payload": {
                        "execution_id": execution_id,
                        "proposal_id": proposal_id,
                        "queue_state": "waiting_for_policy_engine",
                    },
                    "received_at": "2026-11-20T12:00:02Z",
                    "status_endpoint": (
                        f"http://tpp.example.test/api/planner/proposals/{proposal_id}"
                        f"/executions/{execution_id}"
                    ),
                }
            return {
                "operation": "poll_execution_status",
                "transport_pattern": "sync",
                "execution_status": {
                    "state": "failed",
                    "terminal": True,
                    "summary": "Proposal blocked by policy",
                    "updated_at": "2026-11-20T12:00:02Z",
                },
                "result_payload": {
                    "execution_id": execution_id,
                    "proposal_id": proposal_id,
                    "queue_state": "blocked_by_policy",
                    "blocking_codes": ["fare_above_lowest"],
                },
                "error": {
                    "code": "proposal_blocked_by_policy",
                    "message": "Selected fare exceeds lowest available fare.",
                    "category": "policy",
                    "retryable": False,
                },
                "received_at": "2026-11-20T12:00:02Z",
                "status_endpoint": (
                    f"http://tpp.example.test/api/planner/proposals/{proposal_id}"
                    f"/executions/{execution_id}"
                ),
            }
        if method == "GET" and path.endswith("/evaluation-result"):
            execution_id = path.split("/executions/", 1)[1].split("/", 1)[0]
            trip_id = str(json_payload.get("trip_id") or "trip-unknown")
            proposal_id = str(json_payload.get("proposal_id") or f"proposal:{trip_id}")
            proposal_version = str(json_payload.get("proposal_version") or "v1")
            outcome = outcomes_by_execution.get(execution_id, "non_compliant")
            return {
                "trip_id": trip_id,
                "proposal_id": proposal_id,
                "proposal_version": proposal_version,
                "execution_id": execution_id,
                "request_id": "eval-ext-northwind-001",
                "correlation_id": {
                    "value": f"submit-proposal:{trip_id}",
                    "issued_by": "tpp",
                },
                "outcome": outcome,
                "result_endpoint": f"GET /api/planner/executions/{execution_id}/evaluation-result",
                "status_endpoint": (
                    f"http://tpp.example.test/api/planner/proposals/{proposal_id}"
                    f"/executions/{execution_id}"
                ),
                "policy_result": {
                    "status": "fail" if outcome == "non_compliant" else "pass",
                    "issues": [],
                    "policy_version": "2026.11",
                },
                "blocking_issues": (
                    [
                        {
                            "code": "fare_above_lowest",
                            "summary": "Selected fare exceeds lowest available fare threshold.",
                            "category": "airfare",
                        }
                    ]
                    if outcome == "non_compliant"
                    else []
                ),
                "preferred_alternatives": (
                    [
                        {
                            "category": "airfare",
                            "summary": "Rebook the lowest available economy fare.",
                            "rationale": "Matches the $400 lowest fare threshold.",
                        }
                    ]
                    if outcome == "non_compliant"
                    else []
                ),
                "exception_requirements": [],
                "reoptimization_guidance": [],
                "generated_at": "2026-11-20T12:00:03Z",
            }
        raise AssertionError(f"Unexpected TPP transport call: {method} {path}")

    monkeypatch.setattr(
        tpp_client_module.HTTPTPPIntegrationClient,
        "_send_json_request",
        fake_send_json_request,
    )
    return calls


def test_live_tpp_journey_uses_configured_org_native_sync_submit_and_verdict_readback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import check_full_product_verification as verifier

    env = _focused_live_tpp_env()
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    calls = _install_focused_live_tpp_transport(monkeypatch)

    trip_id = verifier._create_trip(
        client,
        mode="business",
        title="Native live verification",
        region="Chicago",
    )
    workspace_before = client.get(f"/api/workspace/{trip_id}?debug=true")
    assert workspace_before.status_code == 200, workspace_before.text

    live_details = verifier._run_live_tpp_journey(
        client,
        trip_id,
        env,
        expected_evaluation_status="non_compliant",
    )

    readback = client.get(f"/api/workspace/{trip_id}/proposal")
    assert readback.status_code == 200, readback.text
    readback_state = readback.json()["proposal_state"]
    source_version = readback_state["proposal"]["source_version"]
    assert readback_state["organization_id"] == "org-northwind"
    assert readback_state["execution_id"] == "exec-ext-northwind-001"
    assert (
        readback_state["evaluation"]["evaluation_result"]["evaluation_id"]
        == "eval-ext-northwind-001"
    )
    assert readback_state["evaluation"]["evaluation_result"]["status"] == "non_compliant"
    assert readback.json()["summary"]["follow_up_status"] == "reoptimized"
    assert source_version["trip_id"] == trip_id
    assert source_version["saved_scenario_id"] == live_details["saved_scenario_id"]
    assert source_version["version_id"] == live_details["source_version_id"]

    assert live_details["organization_id"] == "org-northwind"
    assert live_details["external_ids"]["policy_id"] == "policy-ext-northwind-2026-11"
    assert live_details["external_ids"]["execution_id"] == "exec-ext-northwind-001"
    assert live_details["external_ids"]["evaluation_id"] == "eval-ext-northwind-001"
    assert live_details["external_ids"]["policy_request_id"].startswith("policy-sync:")
    assert live_details["external_ids"]["submission_request_id"].startswith("submit-proposal:")
    assert live_details["verdict_readback"] == {
        "evaluation_id": "eval-ext-northwind-001",
        "status": "non_compliant",
        "follow_up_status": "reoptimization_required",
        "scenario_id": readback_state["scenario_id"],
        "saved_scenario_id": source_version["saved_scenario_id"],
        "source_version_id": source_version["version_id"],
    }
    assert live_details["input"]["organization_id"] == "org-northwind"
    assert live_details["input"]["scenario_id"] == readback_state["scenario_id"]
    assert live_details["input"]["saved_scenario_id"] == source_version["saved_scenario_id"]
    assert live_details["input"]["source_version_id"] == source_version["version_id"]
    assert live_details["observed_output"]["organization_id"] == "org-northwind"
    assert live_details["observed_output"]["policy_id"] == "policy-ext-northwind-2026-11"
    assert live_details["observed_output"]["execution_id"] == "exec-ext-northwind-001"
    assert live_details["observed_output"]["evaluation_id"] == "eval-ext-northwind-001"
    assert live_details["observed_output"]["evaluation_status"] == "non_compliant"
    assert live_details["observed_output"]["follow_up_status"] == "reoptimized"
    assert live_details["compatibility_control"]["offline_fixture_journey_retained"] is True
    assert live_details["compatibility_control"]["compatible_with_planner_cache"] is True
    assert live_details["compatibility_control"]["organization_id"] == "org-northwind"
    assert live_details["compatibility_control"]["saved_scenario_lineage_preserved"] is True

    submit_call = next(
        call
        for call in calls
        if call["method"] == "POST" and call["path"] == "/api/planner/proposals"
    )
    submit_request = dict(submit_call["payload"]["request"])
    assert submit_request["organization_id"] == "org-northwind"
    assert submit_request["payload"]["proposal"]["source_version"] == source_version


def test_same_focused_input_fails_with_previous_staged_put_behavior_and_passes_after_native_change(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import check_full_product_verification as verifier

    env = _focused_live_tpp_env()
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    _install_focused_live_tpp_transport(monkeypatch)

    trip_id = verifier._create_trip(
        client,
        mode="business",
        title="Previous vs native live verification",
        region="Chicago",
    )
    selected_scenario_id, expected_source_version = verifier._ensure_live_saved_scenario_lineage(
        client,
        trip_id=trip_id,
        policy_state_id=f"policy-state:{trip_id}",
    )

    # Previous behavior: stage caller-built PUT payloads with fixture envelopes/scenario-a.
    previous_transitions: list[tuple[str, str]] = []
    policy_put = client.put(
        f"/api/workspace/{trip_id}/policy",
        json={
            "request": verifier._prepared_policy_request(trip_id),
            "response": None,
            "tags": ["full-product-live"],
        },
    )
    previous_transitions.append(("PUT", f"/api/workspace/{trip_id}/policy"))
    assert policy_put.status_code == 200, policy_put.text

    price_put = client.put(
        f"/api/workspace/{trip_id}/prices",
        json={
            "component": "transport",
            "transport_category": "air",
            "amount": 620.0,
            "evidence_url": "https://example.com/test/selected-fare",
            "lowest_evidence_url": "https://example.com/test/comparison-fare",
            "lowest_amount": 400.0,
            "currency": "USD",
            "note": "Synthetic full-product verification fare evidence",
            "evidence_attested": True,
            "cabin_class": "economy",
            "flight_hours": 2.5,
        },
    )
    previous_transitions.append(("PUT", f"/api/workspace/{trip_id}/prices"))
    assert price_put.status_code == 200, price_put.text

    proposal = verifier._proposal_payload(trip_id)
    submission_put = client.put(
        f"/api/workspace/{trip_id}/proposal",
        json={
            "proposal": proposal,
            "request": verifier._prepared_submission_request(trip_id, proposal["proposal_id"]),
            "response": None,
            "proposal_version": "proposal-v3",
            "scenario_id": "scenario-a",
        },
    )
    previous_transitions.append(("PUT", f"/api/workspace/{trip_id}/proposal"))
    assert submission_put.status_code == 200, submission_put.text
    previous_submitted_state = submission_put.json()["proposal_state"]

    refresh_post = client.post(f"/api/workspace/{trip_id}/proposal/refresh")
    previous_transitions.append(("POST", f"/api/workspace/{trip_id}/proposal/refresh"))
    assert refresh_post.status_code == 200, refresh_post.text

    evaluation_put = client.put(
        f"/api/workspace/{trip_id}/proposal/evaluation",
        json={
            "request": verifier._prepared_evaluation_request(
                trip_id,
                proposal["proposal_id"],
                previous_submitted_state["execution_id"],
                fixture_name="non_compliant_evaluation.json",
            ),
            "response": None,
            "proposal_version": "proposal-v3",
            "scenario_id": "scenario-a",
        },
    )
    previous_transitions.append(("PUT", f"/api/workspace/{trip_id}/proposal/evaluation"))
    assert evaluation_put.status_code == 200, evaluation_put.text

    previous_readback = client.get(f"/api/workspace/{trip_id}/proposal")
    previous_transitions.append(("GET", f"/api/workspace/{trip_id}/proposal"))
    assert previous_readback.status_code == 200, previous_readback.text
    previous_readback_payload = previous_readback.json()
    previous_readback_state = previous_readback_payload["proposal_state"]

    # The previous behavior ignored TPP_ORGANIZATION_ID ("org-northwind") and lost saved lineage.
    assert previous_readback_state["organization_id"] == "org-acme"
    assert "source_version" not in previous_readback_state["proposal"]
    assert previous_readback_payload["summary"]["follow_up_status"] == "no_scenario_lineage"

    with pytest.raises(verifier.VerificationFailure, match="bypassed native transition"):
        verifier._assert_native_live_tpp_transitions(
            trip_id=trip_id,
            configured_organization_id="org-northwind",
            selected_scenario_id=selected_scenario_id,
            expected_source_version=expected_source_version,
            expected_evaluation_status="non_compliant",
            observed_transitions=previous_transitions,
            policy_state=policy_put.json()["policy_state"],
            submitted_state=previous_submitted_state,
            readback_state=previous_readback_state,
            readback_summary=previous_readback_payload["summary"],
        )

    # Updated behavior on the same trip/input: native POST sync and submit + persisted readback pass.
    live_details = verifier._run_live_tpp_journey(
        client,
        trip_id,
        env,
        expected_evaluation_status="non_compliant",
    )
    passing_readback = client.get(f"/api/workspace/{trip_id}/proposal")
    assert passing_readback.status_code == 200, passing_readback.text
    passing_state = passing_readback.json()["proposal_state"]
    assert passing_state["organization_id"] == "org-northwind"
    assert passing_state["proposal"]["source_version"] == expected_source_version
    assert passing_readback.json()["summary"]["follow_up_status"] == "reoptimized"
    assert live_details["verdict_readback"]["evaluation_id"] == "eval-ext-northwind-001"
    assert live_details["verdict_readback"]["saved_scenario_id"] == (
        expected_source_version["saved_scenario_id"]
    )


def test_native_two_app_verification_gate_retains_offline_cases_and_fails_when_native_transitions_are_bypassed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import check_full_product_verification as verifier

    env = _focused_live_tpp_env()
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    for name in (
        "TRIP_PLANNER_DATA_ZONE",
        "TRIP_PLANNER_OPENAI_AUTHORIZED_ENDPOINT",
        "TRIP_PLANNER_PLANNER_MODEL_PROVIDER",
        "TRIP_PLANNER_PLANNER_MODEL",
        "OPENAI_API_KEY",
        "VITE_GOOGLE_MAPS_PROVIDER_STATE",
        "VITE_GOOGLE_MAPS_BROWSER_API_KEY",
        "VITE_GOOGLE_MAPS_EMBED_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    _install_focused_live_tpp_transport(monkeypatch)

    checks = verifier.run_product_journeys(live_tpp="required")
    by_name = {check.name: check for check in checks}

    assert by_name["local-leisure-journey"].status == "PASS"
    assert by_name["local-business-journey"].status == "PASS"
    assert by_name["local-business-journey"].details["evaluation_status"] == "non_compliant"
    assert by_name["local-business-journey"].details["follow_up_status"] == "no_scenario_lineage"
    assert by_name["live-tpp"].status == "PASS"
    live_details = by_name["live-tpp"].details
    assert live_details["organization_id"] == "org-northwind"
    assert live_details["external_ids"]["policy_id"] == "policy-ext-northwind-2026-11"
    assert live_details["external_ids"]["execution_id"] == "exec-ext-northwind-001"
    assert live_details["external_ids"]["evaluation_id"] == "eval-ext-northwind-001"
    assert live_details["verdict_readback"]["status"] == "non_compliant"
    assert live_details["verdict_readback"]["follow_up_status"] == "reoptimization_required"
    assert live_details["compatibility_control"]["offline_control_scope"] == "two_app_gate"
    assert live_details["compatibility_control"]["offline_fixture_journey_retained"] is True
    assert (
        live_details["compatibility_control"]["offline_business_proposal_id"]
        == by_name["local-business-journey"].details["proposal_id"]
    )
    assert (
        live_details["compatibility_control"]["offline_business_evaluation_status"]
        == "non_compliant"
    )
    assert (
        live_details["compatibility_control"]["offline_business_follow_up_status"]
        == "no_scenario_lineage"
    )
    assert live_details["compatibility_control"]["saved_scenario_lineage_preserved"] is True

    # Verify the gate reports failure when a required native transition is omitted/bypassed.
    with pytest.raises(verifier.VerificationFailure, match="bypassed required native transition"):
        verifier._assert_native_live_tpp_transitions(
            trip_id=live_details["trip_id"],
            configured_organization_id="org-northwind",
            selected_scenario_id=live_details["scenario_id"],
            expected_source_version=live_details["source_version"],
            expected_evaluation_status="non_compliant",
            observed_transitions=[
                ("POST", f"/api/workspace/{live_details['trip_id']}/policy/sync"),
                ("POST", f"/api/workspace/{live_details['trip_id']}/proposal/refresh"),
                ("GET", f"/api/workspace/{live_details['trip_id']}/proposal"),
            ],
            policy_state={},
            submitted_state={},
            readback_state={},
            readback_summary={},
        )


def test_native_two_app_verification_gate_supports_compliant_readback_and_records_compatibility_control(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import check_full_product_verification as verifier

    env = _focused_live_tpp_env()
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    for name in (
        "TRIP_PLANNER_DATA_ZONE",
        "TRIP_PLANNER_OPENAI_AUTHORIZED_ENDPOINT",
        "TRIP_PLANNER_PLANNER_MODEL_PROVIDER",
        "TRIP_PLANNER_PLANNER_MODEL",
        "OPENAI_API_KEY",
        "VITE_GOOGLE_MAPS_PROVIDER_STATE",
        "VITE_GOOGLE_MAPS_BROWSER_API_KEY",
        "VITE_GOOGLE_MAPS_EMBED_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    _install_focused_live_tpp_transport(monkeypatch)

    checks = verifier.run_product_journeys(
        live_tpp="required",
        expected_business_evaluation_status="compliant",
    )
    by_name = {check.name: check for check in checks}

    assert by_name["local-leisure-journey"].status == "PASS"
    assert by_name["local-business-journey"].status == "PASS"
    assert by_name["local-business-journey"].details["evaluation_status"] == "compliant"
    assert by_name["live-tpp"].status == "PASS"
    live_details = by_name["live-tpp"].details
    assert live_details["organization_id"] == "org-northwind"
    assert live_details["external_ids"]["policy_id"] == "policy-ext-northwind-2026-11"
    assert live_details["external_ids"]["execution_id"] == "exec-ext-northwind-001"
    assert live_details["external_ids"]["evaluation_id"] == "eval-ext-northwind-001"
    assert live_details["verdict_readback"]["status"] == "compliant"
    assert live_details["verdict_readback"]["follow_up_status"] == "resolved"
    assert live_details["compatibility_control"]["offline_control_scope"] == "two_app_gate"
    assert live_details["compatibility_control"]["offline_fixture_journey_retained"] is True
    assert live_details["compatibility_control"]["compatible_with_planner_cache"] is True
    assert live_details["compatibility_control"]["saved_scenario_lineage_preserved"] is True


def test_live_tpp_journey_fails_when_native_submit_returns_canned_execution_or_wrong_org(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import check_full_product_verification as verifier
    from trip_planner.integrations.tpp import client as tpp_client_module

    env = _focused_live_tpp_env()
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    _install_focused_live_tpp_transport(monkeypatch)
    real_fake = tpp_client_module.HTTPTPPIntegrationClient._send_json_request

    def canned_exec_transport(
        self: Any,
        *,
        method: str,
        path: str,
        url: str,
        json_payload: dict[str, Any],
    ) -> dict[str, Any]:
        payload = real_fake(self, method=method, path=path, url=url, json_payload=json_payload)
        if method == "POST" and path == "/api/planner/proposals":
            payload["result_payload"]["execution_id"] = "exec-001"
        return payload

    monkeypatch.setattr(
        tpp_client_module.HTTPTPPIntegrationClient,
        "_send_json_request",
        canned_exec_transport,
    )
    trip_id = verifier._create_trip(
        client,
        mode="business",
        title="Canned exec rejection",
        region="Chicago",
    )
    with pytest.raises(
        verifier.VerificationFailure,
        match="native external submission identifiers",
    ):
        verifier._run_live_tpp_journey(
            client,
            trip_id,
            env,
            expected_evaluation_status="non_compliant",
        )


def test_live_tpp_gate_fails_when_runtime_bypasses_native_transition_with_put(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import check_full_product_verification as verifier

    env = _focused_live_tpp_env()
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    _install_focused_live_tpp_transport(monkeypatch)

    trip_id = verifier._create_trip(
        client,
        mode="business",
        title="Runtime PUT bypass detection",
        region="Chicago",
    )
    original_request = client.request

    def inject_caller_put(method: str, url: str, *args: Any, **kwargs: Any) -> Any:
        if method.upper() == "POST" and str(url) == f"/api/workspace/{trip_id}/policy/sync":
            # Simulate a regression that stages caller-built PUT /policy during the live run.
            client.put(
                f"/api/workspace/{trip_id}/policy",
                json={
                    "request": verifier._prepared_policy_request(trip_id),
                    "response": None,
                    "tags": ["bypassed-put"],
                },
            )
        return original_request(method, url, *args, **kwargs)

    monkeypatch.setattr(client, "request", inject_caller_put)

    with pytest.raises(
        verifier.VerificationFailure,
        match="bypassed native transition with caller-staged PUT",
    ):
        verifier._run_live_tpp_journey(
            client,
            trip_id,
            env,
            expected_evaluation_status="non_compliant",
        )


def test_started_tpp_service_forwards_configured_organization_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from scripts import check_full_product_verification as verifier

    repo_path = tmp_path / "Travel-Plan-Permission"
    venv_python = repo_path / ".venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("#!/usr/bin/env python\n", encoding="utf-8")

    captured_env: dict[str, str] = {}

    class FakeProcess:
        def __init__(self, _command: Any, **kwargs: Any) -> None:
            captured_env.update(kwargs["env"])

        def poll(self) -> int | None:
            return 0

        def terminate(self) -> None:
            return None

    monkeypatch.setattr(verifier.subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(verifier, "_wait_for_http", lambda _url: None)
    monkeypatch.setattr(verifier, "_free_local_port", lambda _preferred: 42199)

    with verifier._started_tpp_service(
        {
            "TPP_REPO_PATH": str(repo_path),
            "TPP_ACCESS_TOKEN": "token",
            "TPP_OIDC_PROVIDER": "okta",
            "TPP_ORGANIZATION_ID": "org-northwind",
        }
    ):
        pass

    assert captured_env["TPP_ORGANIZATION_ID"] == "org-northwind"


def test_live_tpp_journey_fails_on_wrong_org_or_incompatible_policy_cache_or_stored_fallback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import check_full_product_verification as verifier
    from trip_planner.integrations.tpp import client as tpp_client_module

    env = _focused_live_tpp_env()
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    _install_focused_live_tpp_transport(monkeypatch)
    real_fake = tpp_client_module.HTTPTPPIntegrationClient._send_json_request

    # 1) Wrong organization recorded on policy state fails native transition verification.
    trip_id = verifier._create_trip(
        client,
        mode="business",
        title="Wrong org rejection",
        region="Chicago",
    )
    with pytest.raises(verifier.VerificationFailure, match="configured organization"):
        verifier._assert_native_live_tpp_policy_state(
            trip_id=trip_id,
            configured_organization_id="org-northwind",
            policy_state={
                "organization_id": "org-acme",
                "policy_id": "policy-ext-northwind-2026-11",
                "policy_version": "2026.11",
                "source_kind": "tpp_sync",
                "source_request_id": "policy-sync:test",
                "source_correlation_id": f"policy-sync:{trip_id}",
                "tags": ["workspace-sync"],
            },
        )

    # 2) Stored-policy fallback summary must be rejected even when policy_state looks native.
    with pytest.raises(verifier.VerificationFailure, match="fell back to stored policy"):
        verifier._assert_native_live_tpp_policy_state(
            trip_id=trip_id,
            configured_organization_id="org-northwind",
            policy_state={
                "organization_id": "org-northwind",
                "policy_id": "policy-ext-northwind-2026-11",
                "policy_version": "2026.11",
                "source_kind": "tpp_sync",
                "source_request_id": "policy-sync:test",
                "source_correlation_id": f"policy-sync:{trip_id}",
                "tags": ["workspace-sync"],
            },
            policy_summary={
                "status": "stored_policy_fallback",
                "compatible_with_planner_cache": True,
                "sync_status": "current",
                "is_stale": False,
            },
        )

    # 3) Incompatible planner cache from live TPP policy sync fails closed at the sync boundary.
    def incompatible_cache_transport(
        self: Any,
        *,
        method: str,
        path: str,
        url: str,
        json_payload: dict[str, Any],
    ) -> dict[str, Any]:
        payload = real_fake(self, method=method, path=path, url=url, json_payload=json_payload)
        if method == "GET" and path == "/api/planner/policy-snapshot":
            payload["versioning"]["compatible_with_planner_cache"] = False
        return payload

    monkeypatch.setattr(
        tpp_client_module.HTTPTPPIntegrationClient,
        "_send_json_request",
        incompatible_cache_transport,
    )
    with pytest.raises(verifier.VerificationFailure, match="incompatible planner cache"):
        verifier._run_live_tpp_journey(
            client,
            trip_id,
            env,
            expected_evaluation_status="non_compliant",
        )


def test_supported_cli_entrypoint_records_native_two_app_gate_and_compatibility_control(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts import check_full_product_verification as verifier

    env = _focused_live_tpp_env()
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    for name in (
        "TRIP_PLANNER_DATA_ZONE",
        "TRIP_PLANNER_OPENAI_AUTHORIZED_ENDPOINT",
        "TRIP_PLANNER_PLANNER_MODEL_PROVIDER",
        "TRIP_PLANNER_PLANNER_MODEL",
        "OPENAI_API_KEY",
        "VITE_GOOGLE_MAPS_PROVIDER_STATE",
        "VITE_GOOGLE_MAPS_BROWSER_API_KEY",
        "VITE_GOOGLE_MAPS_EMBED_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    _install_focused_live_tpp_transport(monkeypatch)

    exit_code = verifier.main(["--live-tpp", "required", "--skip-frontend-smoke"])
    assert exit_code == 0

    output_lines = capsys.readouterr().out.splitlines()
    parsed: dict[str, dict[str, Any]] = {}
    for line in output_lines:
        if line.startswith("- PASS "):
            name_and_json = line[len("- PASS ") :]
            name, payload_text = name_and_json.split(": ", 1)
            parsed[name] = json.loads(payload_text)

    assert {"local-leisure-journey", "local-business-journey", "live-tpp"} <= set(parsed)
    live_output = parsed["live-tpp"]
    trip_id = live_output["trip_id"]
    assert live_output["organization_id"] == "org-northwind"
    assert live_output["native_transitions"] == {
        "policy_sync": f"POST /api/workspace/{trip_id}/policy/sync",
        "proposal_submit": f"POST /api/workspace/{trip_id}/proposal/submit",
        "proposal_refresh": f"POST /api/workspace/{trip_id}/proposal/refresh",
        "verdict_readback": f"GET /api/workspace/{trip_id}/proposal",
        "reoptimize": f"POST /api/workspace/{trip_id}/proposal/reoptimize",
    }
    assert live_output["external_ids"]["policy_id"] == "policy-ext-northwind-2026-11"
    assert live_output["external_ids"]["execution_id"] == "exec-ext-northwind-001"
    assert live_output["external_ids"]["evaluation_id"] == "eval-ext-northwind-001"
    assert live_output["verdict_readback"]["status"] == "non_compliant"
    assert live_output["verdict_readback"]["evaluation_id"] == "eval-ext-northwind-001"
    assert live_output["verdict_readback"]["saved_scenario_id"] == (
        live_output["input"]["saved_scenario_id"]
    )
    assert live_output["verdict_readback"]["source_version_id"] == (
        live_output["input"]["source_version_id"]
    )
    assert live_output["observed_output"]["organization_id"] == "org-northwind"
    assert live_output["compatibility_control"]["offline_control_scope"] == "two_app_gate"
    assert live_output["compatibility_control"]["offline_fixture_journey_retained"] is True
    assert live_output["compatibility_control"]["compatible_with_planner_cache"] is True
    assert live_output["compatibility_control"]["organization_id"] == "org-northwind"
    assert live_output["compatibility_control"]["saved_scenario_lineage_preserved"] is True

    # Bypassing native submission at runtime causes the supported CLI gate to exit non-zero.
    original_request = TestClient.request

    def inject_proposal_put_bypass(
        self: TestClient, method: str, url: str, *args: Any, **kwargs: Any
    ) -> Any:
        if method.upper() == "POST" and str(url).endswith("/proposal/submit"):
            trip_segment = str(url).split("/api/workspace/", 1)[1].split("/", 1)[0]
            proposal = verifier._proposal_payload(trip_segment)
            self.put(
                f"/api/workspace/{trip_segment}/proposal",
                json={
                    "proposal": proposal,
                    "request": verifier._prepared_submission_request(
                        trip_segment, proposal["proposal_id"]
                    ),
                    "response": None,
                    "proposal_version": "proposal-v3",
                    "scenario_id": "scenario-a",
                },
            )
        return original_request(self, method, url, *args, **kwargs)

    monkeypatch.setattr(TestClient, "request", inject_proposal_put_bypass)
    failed_exit = verifier.main(["--live-tpp", "required", "--skip-frontend-smoke"])
    assert failed_exit == 1
    assert "bypassed native transition with caller-staged PUT" in capsys.readouterr().err


def _load_standard_policy_fixture() -> dict[str, Any]:
    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "fixtures/integrations/tpp/policy/standard_policy_sync.json"
    )
    return json.loads(fixture_path.read_text(encoding="utf-8"))


def test_saved_standard_policy_reads_current_before_expiry_and_requires_refresh_at_boundary(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import trip_planner.app.services.policy as policy_service

    monkeypatch.setenv("TPP_ORGANIZATION_ID", "org-acme")
    fixture = _load_standard_policy_fixture()
    clock = [datetime(2026, 2, 16, 11, 57, 59, tzinfo=UTC)]
    monkeypatch.setattr(policy_service, "_current_utc_time", lambda: clock[0])

    def tpp_response(
        request: TPPRequestEnvelope,
        _response_payload: dict[str, Any] | None,
        *,
        trip_plan_payload: dict[str, Any],
    ) -> TPPResponseEnvelope:
        assert trip_plan_payload
        response = copy.deepcopy(fixture["response"])
        response["request_id"] = request.request_id
        response["correlation_id"] = request.correlation_id.to_dict()
        return TPPResponseEnvelope.from_dict(response)

    monkeypatch.setattr(policy_service, "_resolve_policy_response", tpp_response)

    trip_id = _business_trip(client)
    synced = client.post(f"/api/workspace/{trip_id}/policy/sync", json={})
    assert synced.status_code == 200, synced.text
    policy_state_id = synced.json()["policy_state"]["policy_state_id"]
    with get_session_factory()() as db_session:
        stored = db_session.get(PersistedPolicyState, policy_state_id)
        assert stored is not None
        assert stored.sync_status == stored.freshness["status"] == "current"
        stored_freshness = dict(stored.freshness)
        stored_updated_at = stored.updated_at

    before_policy = client.get(f"/api/workspace/{trip_id}/policy")
    assert before_policy.status_code == 200, before_policy.text
    before_payload = before_policy.json()
    assert before_payload["policy_state"]["sync_status"] == "current"
    assert before_payload["policy_state"]["freshness"]["status"] == "current"
    assert before_payload["policy_state"]["freshness"]["fresh_until"] == "2026-02-16T11:58:00Z"
    assert before_payload["summary"]["sync_status"] == "current"
    assert before_payload["summary"]["is_stale"] is False
    assert before_payload["policy_evaluation"]["status"] == "compliant"

    before_workspace = client.get(f"/api/workspace/{trip_id}")
    assert before_workspace.status_code == 200, before_workspace.text
    assert before_workspace.json()["policy_state"]["freshness"] == {
        "status": "current",
        "fresh_until": "2026-02-16T11:58:00Z",
    }

    # Advance to the exact fresh_until boundary without changing the stored record.
    clock[0] = datetime(2026, 2, 16, 11, 58, 0, tzinfo=UTC)

    at_expiry_policy = client.get(f"/api/workspace/{trip_id}/policy")
    assert at_expiry_policy.status_code == 200, at_expiry_policy.text
    expired_payload = at_expiry_policy.json()
    assert expired_payload["policy_state"]["sync_status"] == "stale"
    assert expired_payload["policy_state"]["freshness"]["status"] == "stale"
    assert expired_payload["summary"]["sync_status"] == "stale"
    assert expired_payload["summary"]["is_stale"] is True
    assert expired_payload["policy_evaluation"]["status"] == "non_compliant"
    assert any(
        reason["code"] == "stale_policy_snapshot" and reason["severity"] == "blocking"
        for reason in expired_payload["policy_evaluation"]["failure_reasons"]
    )

    at_expiry_workspace = client.get(f"/api/workspace/{trip_id}")
    assert at_expiry_workspace.status_code == 200, at_expiry_workspace.text
    assert at_expiry_workspace.json()["policy_state"]["freshness"] == {
        "status": "stale",
        "fresh_until": "2026-02-16T11:58:00Z",
    }
    with get_session_factory()() as db_session:
        stored = db_session.get(PersistedPolicyState, policy_state_id)
        assert stored is not None
        assert stored.sync_status == "current"
        assert stored.freshness == stored_freshness
        assert stored.updated_at == stored_updated_at


def test_weekly_review_require_a_policy_refresh_when_a_saved_business_trip_returns_after_expiry(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import trip_planner.app.services.policy as policy_service
    import trip_planner.app.services.proposal as proposal_service
    from scripts import check_full_product_verification as verifier

    monkeypatch.setenv("TPP_ORGANIZATION_ID", "org-acme")
    fixture = _load_standard_policy_fixture()
    clock = [datetime(2026, 2, 16, 11, 57, 59, tzinfo=UTC)]
    monkeypatch.setattr(policy_service, "_current_utc_time", lambda: clock[0])

    sync_mode: dict[str, Any] = {"mode": "initial"}
    submitted_requests: list[TPPRequestEnvelope] = []

    def fake_policy_response(
        request: TPPRequestEnvelope,
        _response_payload: dict[str, Any] | None,
        *,
        trip_plan_payload: dict[str, Any],
    ) -> TPPResponseEnvelope:
        assert trip_plan_payload
        mode = sync_mode["mode"]
        if mode == "timeout":
            raise TPPTransportError(
                "TPP policy snapshot timed out.",
                error_code="timeout",
                status_code=504,
                retryable=True,
            )
        if mode == "unavailable":
            raise TPPTransportError(
                "TPP policy service is unavailable.",
                error_code="connection_error",
                status_code=503,
                retryable=True,
            )
        response = copy.deepcopy(fixture["response"])
        response["request_id"] = request.request_id
        response["correlation_id"] = request.correlation_id.to_dict()
        if mode == "refreshed":
            response["result_payload"]["constraint_set"]["policy_version"] = "2026.02-refreshed"
            response["result_payload"]["freshness"] = {
                "snapshot_version": "snapshot-2026-02-16-b",
                "captured_at": "2026-02-16T11:58:00Z",
                "fresh_until": "2026-02-17T11:58:00Z",
                "status": "current",
            }
        return TPPResponseEnvelope.from_dict(response)

    def fake_submission_response(
        request: TPPRequestEnvelope,
        _response_payload: dict[str, Any] | None,
        *,
        proposal_version: str,
        trip_record: Any,
        user: Any,
        proposal: Any,
        trip_prices: Any = None,
    ) -> TPPResponseEnvelope:
        del proposal_version, trip_record, user, proposal, trip_prices
        submitted_requests.append(request)
        return TPPResponseEnvelope.from_dict(
            {
                "operation": "submit_proposal",
                "request_id": request.request_id,
                "correlation_id": request.correlation_id.to_dict(),
                "transport_pattern": "deferred",
                "execution_status": {
                    "state": "deferred",
                    "terminal": False,
                    "summary": "Proposal queued for evaluation",
                    "updated_at": "2026-02-16T11:58:05Z",
                },
                "result_payload": {
                    "execution_id": "exec-refreshed-001",
                    "queue_state": "waiting_for_policy_engine",
                    "trip_id": request.trip_id,
                    "proposal_id": request.proposal_id,
                },
                "received_at": "2026-02-16T11:58:05Z",
            }
        )

    monkeypatch.setattr(policy_service, "_resolve_policy_response", fake_policy_response)
    monkeypatch.setattr(proposal_service, "_resolve_submission_response", fake_submission_response)

    trip_id = _business_trip(client)
    priced = client.put(
        f"/api/workspace/{trip_id}/prices",
        json={
            "component": "transport",
            "transport_category": "air",
            "amount": 620.0,
            "evidence_url": "https://example.com/test/selected-fare",
            "lowest_evidence_url": "https://example.com/test/comparison-fare",
            "lowest_amount": 620.0,
            "currency": "USD",
            "note": "Entered fare for policy expiry lifecycle check",
            "evidence_attested": True,
            "cabin_class": "economy",
            "flight_hours": 2.5,
        },
    )
    assert priced.status_code == 200, priced.text

    def put_proposal() -> Any:
        """Send the caller-built envelope through the direct PUT submission route."""
        proposal = verifier._proposal_payload(trip_id)
        return client.put(
            f"/api/workspace/{trip_id}/proposal",
            json={
                "proposal": proposal,
                "request": verifier._prepared_submission_request(trip_id, proposal["proposal_id"]),
                "proposal_version": "proposal-v3",
            },
        )

    def assert_put_blocked() -> None:
        blocked = put_proposal()
        assert blocked.status_code == 409, blocked.text
        assert "refresh" in blocked.json()["detail"].lower()
        assert submitted_requests == []
        saved = client.get(f"/api/workspace/{trip_id}/proposal")
        assert saved.status_code == 200, saved.text
        assert saved.json()["proposal_state"] is None

    # Without any saved policy, the direct route cannot reach TPP either.
    unsynced = put_proposal()
    assert unsynced.status_code == 400, unsynced.text
    assert "sync" in unsynced.json()["detail"].lower()
    assert submitted_requests == []

    initial_sync = client.post(f"/api/workspace/{trip_id}/policy/sync", json={})
    assert initial_sync.status_code == 200, initial_sync.text
    assert initial_sync.json()["summary"]["sync_status"] == "current"
    assert initial_sync.json()["summary"]["is_stale"] is False
    assert initial_sync.json()["policy_evaluation"]["status"] == "compliant"

    # Before expiry, the stored fixture reads current.
    before_workspace = client.get(f"/api/workspace/{trip_id}")
    assert before_workspace.status_code == 200, before_workspace.text
    assert before_workspace.json()["policy_state"]["freshness"]["status"] == "current"

    # At the expiry boundary, the same stored fixture requires refresh and blocks submission.
    clock[0] = datetime(2026, 2, 16, 11, 58, 0, tzinfo=UTC)

    expired_policy = client.get(f"/api/workspace/{trip_id}/policy")
    assert expired_policy.status_code == 200, expired_policy.text
    assert expired_policy.json()["summary"]["sync_status"] == "stale"
    assert expired_policy.json()["summary"]["is_stale"] is True
    assert expired_policy.json()["policy_evaluation"]["status"] == "non_compliant"
    assert any(
        reason["code"] == "stale_policy_snapshot"
        for reason in expired_policy.json()["policy_evaluation"]["failure_reasons"]
    )

    expired_workspace = client.get(f"/api/workspace/{trip_id}")
    assert expired_workspace.status_code == 200, expired_workspace.text
    assert expired_workspace.json()["policy_state"]["freshness"]["status"] == "stale"

    blocked_without_refresh = client.post(f"/api/workspace/{trip_id}/proposal/submit", json={})
    assert blocked_without_refresh.status_code == 409, blocked_without_refresh.text
    assert "refresh" in blocked_without_refresh.json()["detail"].lower()
    assert submitted_requests == []
    assert_put_blocked()

    # Failed refresh (timeout -> stored_policy_fallback) keeps old data advisory and blocks submit.
    sync_mode["mode"] = "timeout"
    fallback_sync = client.post(f"/api/workspace/{trip_id}/policy/sync", json={})
    assert fallback_sync.status_code == 200, fallback_sync.text
    fallback_payload = fallback_sync.json()
    assert fallback_payload["summary"]["status"] == "stored_policy_fallback"
    assert fallback_payload["summary"]["sync_status"] == "stale"
    assert fallback_payload["summary"]["is_stale"] is True
    assert fallback_payload["policy_state"]["policy_id"] == "policy-standard-2026-02"
    assert fallback_payload["policy_state"]["constraint_set"]["required_booking_channels"] == [
        "Navan",
        "Concur",
    ]
    assert fallback_payload["policy_evaluation"]["status"] == "non_compliant"

    blocked_after_timeout = client.post(f"/api/workspace/{trip_id}/proposal/submit", json={})
    assert blocked_after_timeout.status_code == 409, blocked_after_timeout.text
    assert submitted_requests == []
    assert_put_blocked()

    # Failed refresh (hard transport outage) also preserves advisory data and blocks submit.
    sync_mode["mode"] = "unavailable"
    failed_sync = client.post(f"/api/workspace/{trip_id}/policy/sync", json={})
    assert failed_sync.status_code == 503, failed_sync.text
    advisory_read = client.get(f"/api/workspace/{trip_id}/policy")
    assert advisory_read.status_code == 200, advisory_read.text
    assert advisory_read.json()["policy_state"]["policy_id"] == "policy-standard-2026-02"
    assert advisory_read.json()["summary"]["is_stale"] is True

    blocked_after_outage = client.post(f"/api/workspace/{trip_id}/proposal/submit", json={})
    assert blocked_after_outage.status_code == 409, blocked_after_outage.text
    assert submitted_requests == []
    assert_put_blocked()

    # Successful refresh restores the normal business submission path.
    sync_mode["mode"] = "refreshed"
    refreshed_sync = client.post(f"/api/workspace/{trip_id}/policy/sync", json={})
    assert refreshed_sync.status_code == 200, refreshed_sync.text
    refreshed_payload = refreshed_sync.json()
    assert refreshed_payload["policy_state"]["policy_version"] == "2026.02-refreshed"
    assert refreshed_payload["policy_state"]["sync_status"] == "current"
    assert refreshed_payload["policy_state"]["freshness"]["status"] == "current"
    assert refreshed_payload["summary"]["sync_status"] == "current"
    assert refreshed_payload["summary"]["is_stale"] is False
    assert refreshed_payload["policy_evaluation"]["status"] == "compliant"

    restored_workspace = client.get(f"/api/workspace/{trip_id}")
    assert restored_workspace.status_code == 200, restored_workspace.text
    assert restored_workspace.json()["policy_state"]["freshness"] == {
        "status": "current",
        "fresh_until": "2026-02-17T11:58:00Z",
    }

    submitted = client.post(f"/api/workspace/{trip_id}/proposal/submit", json={})
    assert submitted.status_code == 200, submitted.text
    proposal_state = submitted.json()["proposal_state"]
    assert proposal_state["organization_id"] == "org-acme"
    assert proposal_state["execution_id"] == "exec-refreshed-001"
    assert proposal_state["proposal"]["cost_summary"]["total_estimated_cost"] == 620.0
    assert len(submitted_requests) == 1

    direct = put_proposal()
    assert direct.status_code == 200, direct.text
    assert len(submitted_requests) == 2


def _install_versioned_policy_and_tpp_submission(
    monkeypatch: pytest.MonkeyPatch,
    *,
    policy_state_holder: dict[str, Any],
    clock: list[datetime],
) -> None:
    import trip_planner.app.services.policy as policy_service
    import trip_planner.app.services.proposal as proposal_service
    from trip_planner.integrations.tpp import client as tpp_client_module

    monkeypatch.setenv("TPP_BASE_URL", "http://tpp.example.test")
    monkeypatch.setenv("TPP_ACCESS_TOKEN", "live-verifier-token")
    monkeypatch.setenv("TPP_OIDC_PROVIDER", "okta")
    monkeypatch.setenv("TPP_ORGANIZATION_ID", "org-acme")
    monkeypatch.setattr(policy_service, "_current_utc_time", lambda: clock[0])
    fixture = _load_standard_policy_fixture()
    outcomes_by_execution: dict[str, dict[str, Any]] = {}
    submission_counter = [0]

    def fake_policy_response(
        request: TPPRequestEnvelope,
        _response_payload: dict[str, Any] | None,
        *,
        trip_plan_payload: dict[str, Any],
    ) -> TPPResponseEnvelope:
        assert trip_plan_payload
        current = policy_state_holder["current"]
        response = copy.deepcopy(fixture["response"])
        response["request_id"] = request.request_id
        response["correlation_id"] = request.correlation_id.to_dict()
        constraint_set = response["result_payload"]["constraint_set"]
        constraint_set["policy_id"] = current["policy_id"]
        constraint_set["policy_version"] = current["policy_version"]
        constraint_set["budget_rules"] = copy.deepcopy(current["budget_rules"])
        if "organization_context_updates" in current:
            response["result_payload"]["organization_context"].update(
                copy.deepcopy(current["organization_context_updates"])
            )
        response["result_payload"]["freshness"] = copy.deepcopy(current["freshness"])
        return TPPResponseEnvelope.from_dict(response)

    def fake_submission_response(
        request: TPPRequestEnvelope,
        _response_payload: dict[str, Any] | None,
        *,
        proposal_version: str,
        trip_record: Any,
        user: Any,
        proposal: Any,
        trip_prices: Any = None,
    ) -> TPPResponseEnvelope:
        del proposal_version, trip_record, user, trip_prices
        submission_counter[0] += 1
        execution_id = f"exec-policy-rev-{submission_counter[0]:03d}"
        current = policy_state_holder["current"]
        limit = float(current["budget_rules"]["max_trip_total_usd"])
        total = float(proposal.cost_summary.total_estimated_cost)
        is_compliant = total <= limit
        outcomes_by_execution[execution_id] = {
            "status": "compliant" if is_compliant else "non_compliant",
            "policy_version": current["policy_version"],
            "limit": limit,
            "total": total,
        }
        return TPPResponseEnvelope.from_dict(
            {
                "operation": "submit_proposal",
                "request_id": request.request_id,
                "correlation_id": request.correlation_id.to_dict(),
                "transport_pattern": "deferred",
                "execution_status": {
                    "state": "deferred",
                    "terminal": False,
                    "summary": "Proposal queued for evaluation",
                    "updated_at": clock[0].isoformat().replace("+00:00", "Z"),
                },
                "result_payload": {
                    "execution_id": execution_id,
                    "queue_state": "waiting_for_policy_engine",
                    "trip_id": request.trip_id,
                    "proposal_id": request.proposal_id,
                },
                "received_at": clock[0].isoformat().replace("+00:00", "Z"),
            }
        )

    def fake_poll_status(
        self: Any,
        request: TPPRequestEnvelope,
    ) -> TPPResponseEnvelope:
        del self
        execution_id = str(request.payload["execution_id"])
        return TPPResponseEnvelope.from_dict(
            {
                "operation": "poll_execution_status",
                "request_id": request.request_id,
                "correlation_id": request.correlation_id.to_dict(),
                "transport_pattern": "sync",
                "execution_status": {
                    "state": "succeeded",
                    "terminal": True,
                    "summary": "Evaluation completed",
                    "updated_at": clock[0].isoformat().replace("+00:00", "Z"),
                },
                "result_payload": {
                    "execution_id": execution_id,
                    "trip_id": request.trip_id,
                    "proposal_id": request.proposal_id,
                },
                "received_at": clock[0].isoformat().replace("+00:00", "Z"),
            }
        )

    def fake_fetch_evaluation(
        self: Any,
        request: TPPRequestEnvelope,
    ) -> TPPResponseEnvelope:
        del self
        execution_id = str(request.payload["execution_id"])
        outcome = outcomes_by_execution[execution_id]
        is_compliant = outcome["status"] == "compliant"
        failure_reasons = (
            []
            if is_compliant
            else [
                {
                    "code": "BUD-001",
                    "message": (
                        f"Trip total ${outcome['total']:.0f} exceeds the "
                        f"${outcome['limit']:.0f} travel policy limit."
                    ),
                    "severity": "blocking",
                    "related_category": "budget",
                }
            ]
        )
        return TPPResponseEnvelope.from_dict(
            {
                "operation": "fetch_evaluation_result",
                "request_id": request.request_id,
                "correlation_id": request.correlation_id.to_dict(),
                "transport_pattern": "sync",
                "execution_status": {
                    "state": "succeeded",
                    "terminal": True,
                    "summary": "Policy evaluation result ready",
                    "updated_at": clock[0].isoformat().replace("+00:00", "Z"),
                },
                "result_payload": {
                    "trip_id": request.trip_id,
                    "proposal_id": request.proposal_id,
                    "proposal_version": request.payload.get("proposal_version", "v1"),
                    "execution_id": execution_id,
                    "evaluation_result": {
                        "evaluation_id": f"eval-{execution_id}",
                        "proposal_id": request.proposal_id,
                        "status": outcome["status"],
                        "approval_requirements": [],
                        "failure_reasons": failure_reasons,
                        "preferred_alternatives": [],
                        "exception_guidance": [],
                        "notes": [f"Evaluated under policy version {outcome['policy_version']}."],
                        "compliance_score": 1.0 if is_compliant else 0.0,
                    },
                },
                "received_at": clock[0].isoformat().replace("+00:00", "Z"),
            }
        )

    monkeypatch.setattr(policy_service, "_resolve_policy_response", fake_policy_response)
    monkeypatch.setattr(proposal_service, "_resolve_submission_response", fake_submission_response)
    monkeypatch.setattr(
        tpp_client_module.HTTPTPPIntegrationClient,
        "poll_execution_status",
        fake_poll_status,
    )
    monkeypatch.setattr(
        tpp_client_module.HTTPTPPIntegrationClient,
        "fetch_evaluation_result",
        fake_fetch_evaluation,
    )


def _enter_1098_trip_prices(client: TestClient, trip_id: str) -> None:
    transport = client.put(
        f"/api/workspace/{trip_id}/prices",
        json={
            "component": "transport",
            "transport_category": "air",
            "amount": 486.0,
            "evidence_url": "https://example.com/test/selected-fare",
            "lowest_evidence_url": "https://example.com/test/comparison-fare",
            "lowest_amount": 470.0,
            "currency": "USD",
            "note": "Economy fare",
            "evidence_attested": True,
            "cabin_class": "economy",
            "flight_hours": 4.0,
        },
    )
    assert transport.status_code == 200, transport.text
    lodging = client.put(
        f"/api/workspace/{trip_id}/prices",
        json={
            "component": "lodging",
            "amount": 612.0,
            "currency": "USD",
            "note": "Corporate hotel rate",
        },
    )
    assert lodging.status_code == 200, lodging.text


@pytest.mark.parametrize(
    ("version_b", "description"),
    [
        ("2026.03", "same-id-bumped-version"),
        ("2026.02", "same-id-same-version-lower-limit"),
    ],
    ids=["same-id-bumped-version", "same-id-same-version-lower-limit"],
)
def test_same_id_policy_revision_marks_prior_compliant_verdict_historical_and_requires_recheck(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    version_b: str,
    description: str,
) -> None:
    """Saving a compliant result under A, syncing B with a lower limit, and reopening the trip
    must keep A's result identifiable as historical without establishing compliance under B."""
    del description
    from trip_planner.persistence.models.proposal import PersistedProposalState

    clock = [datetime(2026, 2, 16, 11, 57, 0, tzinfo=UTC)]
    policy_holder: dict[str, Any] = {
        "current": {
            "policy_id": "policy-standard-2026-02",
            "policy_version": "2026.02",
            "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 5000},
            "freshness": {
                "snapshot_version": "snapshot-a",
                "captured_at": "2026-02-16T11:50:00Z",
                "fresh_until": "2026-02-16T11:58:00Z",
                "status": "current",
            },
        }
    }
    _install_versioned_policy_and_tpp_submission(
        monkeypatch,
        policy_state_holder=policy_holder,
        clock=clock,
    )

    trip_id = _business_trip(client)
    _enter_1098_trip_prices(client, trip_id)

    # 1) Sync version A ($5,000 limit) and obtain a compliant TPP verdict for the $1,098 trip.
    sync_a = client.post(f"/api/workspace/{trip_id}/policy/sync", json={})
    assert sync_a.status_code == 200, sync_a.text
    submit_a = client.post(f"/api/workspace/{trip_id}/proposal/submit", json={})
    assert submit_a.status_code == 200, submit_a.text
    eval_a = client.post(f"/api/workspace/{trip_id}/proposal/refresh")
    assert eval_a.status_code == 200, eval_a.text
    assert eval_a.json()["summary"]["approval_ready"] is True
    assert eval_a.json()["summary"]["evaluation_result_status"] == "compliant"
    saved_context = eval_a.json()["proposal_state"]["proposal"]["policy_context"]
    assert saved_context["organization_id"] == "org-acme"
    assert saved_context["policy_id"] == "policy-standard-2026-02"
    assert saved_context["policy_version"] == "2026.02"
    assert saved_context["rules"]["budget_rules"] == {
        "rule_id": "BUD-001",
        "max_trip_total_usd": 5000,
    }

    # 2) Sync version B with the same policy_id and a lower $900 trip limit.
    clock[0] = datetime(2026, 2, 16, 11, 58, 5, tzinfo=UTC)
    policy_holder["current"] = {
        "policy_id": "policy-standard-2026-02",
        "policy_version": version_b,
        "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 900},
        "freshness": {
            "snapshot_version": "snapshot-b",
            "captured_at": "2026-02-16T11:58:05Z",
            "fresh_until": "2026-02-17T11:58:05Z",
            "status": "current",
        },
    }
    sync_b = client.post(f"/api/workspace/{trip_id}/policy/sync", json={})
    assert sync_b.status_code == 200, sync_b.text
    assert sync_b.json()["policy_state"]["constraint_set"]["budget_rules"] == {
        "rule_id": "BUD-001",
        "max_trip_total_usd": 900,
    }

    # 3) Reopen the trip: direct proposal readback keeps A's record as historical and blocks compliance.
    proposal_readback = client.get(f"/api/workspace/{trip_id}/proposal")
    assert proposal_readback.status_code == 200, proposal_readback.text
    readback_state = proposal_readback.json()["proposal_state"]
    assert readback_state["evaluation"] == {}
    assert readback_state["summary"]["approval_ready"] is False
    assert readback_state["summary"]["evaluation_result_status"] == "stale"
    assert readback_state["summary"]["submission_outcome"] == "stale"
    assert readback_state["summary"]["recheck_required"] is True
    assert readback_state["summary"]["recheck_reason"] == "policy_changed"
    assert readback_state["summary"]["historical_evaluation_status"] == "compliant"
    assert readback_state["historical_evaluation"]["is_historical"] is True
    assert readback_state["historical_evaluation"]["status"] == "compliant"
    assert readback_state["historical_evaluation"]["policy_context"] == saved_context
    assert readback_state["policy_recheck"]["required"] is True
    assert (
        readback_state["policy_recheck"]["current_policy_context"]["rules"]["budget_rules"][
            "max_trip_total_usd"
        ]
        == 900
    )

    # 4) Reopen the public workspace: exposes recheck state without leaking raw diagnostics.
    reopened = client.get(f"/api/workspace/{trip_id}")
    assert reopened.status_code == 200, reopened.text
    public_workspace = reopened.json()
    assert public_workspace["policy_state"]["constraint_set"]["budget_rules"] == {
        "rule_id": "BUD-001",
        "max_trip_total_usd": 900,
    }
    public_proposal = public_workspace["proposal_state"]
    assert public_proposal["evaluation"] == {"evaluation_result": None}
    assert public_proposal["summary"]["approval_ready"] is False
    assert public_proposal["summary"]["has_saved_verdict"] is False
    assert public_proposal["summary"]["evaluation_result_status"] == "stale"
    assert public_proposal["summary"]["submission_outcome"] == "stale"
    assert public_proposal["summary"]["recheck_required"] is True
    assert public_proposal["summary"]["recheck_reason"] == "policy_changed"
    assert public_proposal["summary"]["historical_evaluation_status"] == "compliant"
    assert public_proposal["policy_recheck"] == {
        "required": True,
        "reason": "policy_changed",
        "historical_evaluation_status": "compliant",
        "evaluated_policy_trip_limit": {"amount": 5000, "rule_id": "BUD-001"},
    }
    serialized_public_proposal = json.dumps(public_proposal, sort_keys=True)
    for forbidden in (
        "policy-standard-2026-02",
        "org-acme",
        "2026.02",
        "exec-policy-rev-001",
        "eval-exec-policy-rev-001",
        "proposal_state_id",
        "policy_state_id",
    ):
        assert forbidden not in serialized_public_proposal

    # Historical persisted proposal row in DB remains intact.
    with get_session_factory()() as db_session:
        persisted = db_session.query(PersistedProposalState).filter_by(trip_id=trip_id).one()
        assert persisted.evaluation_record["evaluation_result"]["status"] == "compliant"
        assert persisted.proposal_payload["policy_context"] == saved_context

    # 5) Fresh TPP evaluation under B restores a current verdict and keeps version A in history.
    submit_b = client.post(f"/api/workspace/{trip_id}/proposal/submit", json={})
    assert submit_b.status_code == 200, submit_b.text
    eval_b = client.post(f"/api/workspace/{trip_id}/proposal/refresh")
    assert eval_b.status_code == 200, eval_b.text
    after_b = client.get(f"/api/workspace/{trip_id}/proposal").json()["proposal_state"]
    assert after_b["evaluation"]["evaluation_result"]["status"] == "non_compliant"
    assert after_b["summary"]["evaluation_result_status"] == "non_compliant"
    assert after_b["summary"].get("recheck_required") is not True
    assert "policy_recheck" not in after_b
    assert len(after_b["proposal"]["evaluation_history"]) == 1
    assert (
        after_b["proposal"]["evaluation_history"][0]["evaluation_result"]["status"] == "compliant"
    )
    assert after_b["proposal"]["evaluation_history"][0]["policy_context"] == saved_context


def test_freshness_only_policy_refresh_preserves_saved_compliant_verdict(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refresh with unchanged version and rules that only extends freshness keeps the verdict."""
    clock = [datetime(2026, 2, 16, 11, 57, 0, tzinfo=UTC)]
    policy_holder: dict[str, Any] = {
        "current": {
            "policy_id": "policy-standard-2026-02",
            "policy_version": "2026.02",
            "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 5000},
            "freshness": {
                "snapshot_version": "snapshot-a",
                "captured_at": "2026-02-16T11:50:00Z",
                "fresh_until": "2026-02-16T11:58:00Z",
                "status": "current",
            },
        }
    }
    _install_versioned_policy_and_tpp_submission(
        monkeypatch,
        policy_state_holder=policy_holder,
        clock=clock,
    )

    trip_id = _business_trip(client)
    _enter_1098_trip_prices(client, trip_id)

    assert client.post(f"/api/workspace/{trip_id}/policy/sync", json={}).status_code == 200
    assert client.post(f"/api/workspace/{trip_id}/proposal/submit", json={}).status_code == 200
    eval_a = client.post(f"/api/workspace/{trip_id}/proposal/refresh")
    assert eval_a.status_code == 200, eval_a.text
    assert eval_a.json()["summary"]["approval_ready"] is True

    # Policy expires, then refreshes with identical organization/id/version/rules and extended freshness.
    clock[0] = datetime(2026, 2, 16, 11, 58, 5, tzinfo=UTC)
    policy_holder["current"] = {
        "policy_id": "policy-standard-2026-02",
        "policy_version": "2026.02",
        "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 5000},
        "freshness": {
            "snapshot_version": "snapshot-a-renewed",
            "captured_at": "2026-02-16T11:58:05Z",
            "fresh_until": "2026-02-17T11:58:05Z",
            "status": "current",
        },
    }
    refreshed = client.post(f"/api/workspace/{trip_id}/policy/sync", json={})
    assert refreshed.status_code == 200, refreshed.text

    proposal_readback = client.get(f"/api/workspace/{trip_id}/proposal")
    assert proposal_readback.status_code == 200, proposal_readback.text
    readback_state = proposal_readback.json()["proposal_state"]
    assert readback_state["summary"]["approval_ready"] is True
    assert readback_state["summary"]["evaluation_result_status"] == "compliant"
    assert readback_state["summary"].get("recheck_required") is not True
    assert "policy_recheck" not in readback_state
    assert readback_state["evaluation"]["evaluation_result"]["status"] == "compliant"

    reopened = client.get(f"/api/workspace/{trip_id}")
    assert reopened.status_code == 200, reopened.text
    public_proposal = reopened.json()["proposal_state"]
    assert public_proposal["summary"]["approval_ready"] is True
    assert public_proposal["summary"]["has_saved_verdict"] is True
    assert public_proposal["summary"]["evaluation_result_status"] == "compliant"
    assert public_proposal["summary"].get("recheck_required") is not True
    assert "policy_recheck" not in public_proposal


def test_late_evaluation_after_policy_revision_is_marked_historical_immediately(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An evaluation arriving after a newer policy revision syncs must not claim compliance."""
    from trip_planner.persistence.models.proposal import PersistedProposalState

    clock = [datetime(2026, 2, 16, 11, 57, 0, tzinfo=UTC)]
    policy_holder: dict[str, Any] = {
        "current": {
            "policy_id": "policy-standard-2026-02",
            "policy_version": "2026.02",
            "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 5000},
            "freshness": {
                "snapshot_version": "snapshot-a",
                "captured_at": "2026-02-16T11:50:00Z",
                "fresh_until": "2026-02-16T11:58:00Z",
                "status": "current",
            },
        }
    }
    _install_versioned_policy_and_tpp_submission(
        monkeypatch,
        policy_state_holder=policy_holder,
        clock=clock,
    )

    trip_id = _business_trip(client)
    _enter_1098_trip_prices(client, trip_id)

    assert client.post(f"/api/workspace/{trip_id}/policy/sync", json={}).status_code == 200
    assert client.post(f"/api/workspace/{trip_id}/proposal/submit", json={}).status_code == 200

    # Sync version B ($900) before version A's deferred evaluation finishes.
    clock[0] = datetime(2026, 2, 16, 11, 58, 5, tzinfo=UTC)
    policy_holder["current"] = {
        "policy_id": "policy-standard-2026-02",
        "policy_version": "2026.03",
        "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 900},
        "freshness": {
            "snapshot_version": "snapshot-b",
            "captured_at": "2026-02-16T11:58:05Z",
            "fresh_until": "2026-02-17T11:58:05Z",
            "status": "current",
        },
    }
    assert client.post(f"/api/workspace/{trip_id}/policy/sync", json={}).status_code == 200

    # Late evaluation from A is persisted historically, but the response immediately requires recheck.
    late_eval = client.post(f"/api/workspace/{trip_id}/proposal/refresh")
    assert late_eval.status_code == 200, late_eval.text
    late_state = late_eval.json()["proposal_state"]
    assert late_state["evaluation"] == {}
    assert late_state["summary"]["approval_ready"] is False
    assert late_state["summary"]["evaluation_result_status"] == "stale"
    assert late_state["summary"]["recheck_required"] is True
    assert late_state["summary"]["recheck_reason"] == "policy_changed"
    assert late_state["historical_evaluation"]["is_historical"] is True
    assert late_state["historical_evaluation"]["status"] == "compliant"
    assert late_state["policy_recheck"]["required"] is True

    with get_session_factory()() as db_session:
        persisted = db_session.query(PersistedProposalState).filter_by(trip_id=trip_id).one()
        assert persisted.evaluation_record["evaluation_result"]["status"] == "compliant"


def test_same_id_organization_context_rule_change_requires_recheck(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Changing organization-context rules under the same policy ID and version requires recheck."""
    clock = [datetime(2026, 2, 16, 11, 57, 0, tzinfo=UTC)]
    policy_holder: dict[str, Any] = {
        "current": {
            "policy_id": "policy-standard-2026-02",
            "policy_version": "2026.02",
            "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 5000},
            "organization_context_updates": {
                "approved_channels": ["navan", "concur"],
            },
            "freshness": {
                "snapshot_version": "snapshot-a",
                "captured_at": "2026-02-16T11:50:00Z",
                "fresh_until": "2026-02-16T11:58:00Z",
                "status": "current",
            },
        }
    }
    _install_versioned_policy_and_tpp_submission(
        monkeypatch,
        policy_state_holder=policy_holder,
        clock=clock,
    )

    trip_id = _business_trip(client)
    _enter_1098_trip_prices(client, trip_id)

    assert client.post(f"/api/workspace/{trip_id}/policy/sync", json={}).status_code == 200
    assert client.post(f"/api/workspace/{trip_id}/proposal/submit", json={}).status_code == 200
    eval_a = client.post(f"/api/workspace/{trip_id}/proposal/refresh")
    assert eval_a.status_code == 200, eval_a.text
    assert eval_a.json()["summary"]["approval_ready"] is True

    clock[0] = datetime(2026, 2, 16, 11, 58, 5, tzinfo=UTC)
    policy_holder["current"] = {
        "policy_id": "policy-standard-2026-02",
        "policy_version": "2026.02",
        "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 5000},
        "organization_context_updates": {
            "approved_channels": ["navan"],
        },
        "freshness": {
            "snapshot_version": "snapshot-b",
            "captured_at": "2026-02-16T11:58:05Z",
            "fresh_until": "2026-02-17T11:58:05Z",
            "status": "current",
        },
    }
    assert client.post(f"/api/workspace/{trip_id}/policy/sync", json={}).status_code == 200

    readback = client.get(f"/api/workspace/{trip_id}/proposal")
    assert readback.status_code == 200, readback.text
    state = readback.json()["proposal_state"]
    assert state["summary"]["approval_ready"] is False
    assert state["summary"]["recheck_required"] is True
    assert state["summary"]["recheck_reason"] == "policy_changed"
    assert state["historical_evaluation"]["is_historical"] is True
    assert state["policy_recheck"]["required"] is True


def test_version_only_policy_revision_marks_prior_compliant_verdict_historical_and_requires_recheck(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Changing only policy_version with identical ID, org, and rules must require recheck."""
    clock = [datetime(2026, 2, 16, 11, 57, 0, tzinfo=UTC)]
    policy_holder: dict[str, Any] = {
        "current": {
            "policy_id": "policy-standard-2026-02",
            "policy_version": "2026.02",
            "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 5000},
            "freshness": {
                "snapshot_version": "snapshot-a",
                "captured_at": "2026-02-16T11:50:00Z",
                "fresh_until": "2026-02-16T11:58:00Z",
                "status": "current",
            },
        }
    }
    _install_versioned_policy_and_tpp_submission(
        monkeypatch,
        policy_state_holder=policy_holder,
        clock=clock,
    )

    trip_id = _business_trip(client)
    _enter_1098_trip_prices(client, trip_id)

    assert client.post(f"/api/workspace/{trip_id}/policy/sync", json={}).status_code == 200
    assert client.post(f"/api/workspace/{trip_id}/proposal/submit", json={}).status_code == 200
    eval_a = client.post(f"/api/workspace/{trip_id}/proposal/refresh")
    assert eval_a.status_code == 200, eval_a.text
    assert eval_a.json()["summary"]["approval_ready"] is True

    # Bump only policy_version; keep policy_id, organization_id, and all rules unchanged.
    clock[0] = datetime(2026, 2, 16, 11, 58, 5, tzinfo=UTC)
    policy_holder["current"] = {
        "policy_id": "policy-standard-2026-02",
        "policy_version": "2026.03",
        "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 5000},
        "freshness": {
            "snapshot_version": "snapshot-b",
            "captured_at": "2026-02-16T11:58:05Z",
            "fresh_until": "2026-02-17T11:58:05Z",
            "status": "current",
        },
    }
    assert client.post(f"/api/workspace/{trip_id}/policy/sync", json={}).status_code == 200

    readback = client.get(f"/api/workspace/{trip_id}/proposal")
    assert readback.status_code == 200, readback.text
    state = readback.json()["proposal_state"]
    assert state["evaluation"] == {}
    assert state["summary"]["approval_ready"] is False
    assert state["summary"]["evaluation_result_status"] == "stale"
    assert state["summary"]["recheck_required"] is True
    assert state["summary"]["recheck_reason"] == "policy_changed"
    assert state["summary"]["historical_evaluation_status"] == "compliant"
    assert state["historical_evaluation"]["is_historical"] is True
    assert state["policy_recheck"]["required"] is True
    assert state["policy_recheck"]["evaluated_policy_context"]["policy_version"] == "2026.02"
    assert state["policy_recheck"]["current_policy_context"]["policy_version"] == "2026.03"

    reopened = client.get(f"/api/workspace/{trip_id}")
    assert reopened.status_code == 200, reopened.text
    public_proposal = reopened.json()["proposal_state"]
    assert public_proposal["summary"]["approval_ready"] is False
    assert public_proposal["summary"]["has_saved_verdict"] is False
    assert public_proposal["summary"]["recheck_required"] is True
    assert public_proposal["policy_recheck"]["required"] is True


def test_legacy_proposal_without_policy_context_requires_recheck_and_refuses_handoff(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A proposal saved without policy_context must require recheck and block portal handoff."""
    from trip_planner.persistence.models.proposal import PersistedProposalState

    clock = [datetime(2026, 2, 16, 11, 57, 0, tzinfo=UTC)]
    policy_holder: dict[str, Any] = {
        "current": {
            "policy_id": "policy-standard-2026-02",
            "policy_version": "2026.02",
            "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 5000},
            "freshness": {
                "snapshot_version": "snapshot-a",
                "captured_at": "2026-02-16T11:50:00Z",
                "fresh_until": "2026-02-16T11:58:00Z",
                "status": "current",
            },
        }
    }
    _install_versioned_policy_and_tpp_submission(
        monkeypatch,
        policy_state_holder=policy_holder,
        clock=clock,
    )

    trip_id = _business_trip(client)
    _enter_1098_trip_prices(client, trip_id)

    assert client.post(f"/api/workspace/{trip_id}/policy/sync", json={}).status_code == 200
    assert client.post(f"/api/workspace/{trip_id}/proposal/submit", json={}).status_code == 200
    eval_a = client.post(f"/api/workspace/{trip_id}/proposal/refresh")
    assert eval_a.status_code == 200, eval_a.text
    assert eval_a.json()["summary"]["approval_ready"] is True

    # Simulate a legacy row saved before policy_context was recorded.
    with get_session_factory()() as db_session:
        persisted = db_session.query(PersistedProposalState).filter_by(trip_id=trip_id).one()
        legacy_payload = dict(persisted.proposal_payload)
        legacy_payload.pop("policy_context", None)
        persisted.proposal_payload = legacy_payload
        db_session.commit()

    # Sync version B with a lower $900 trip limit.
    clock[0] = datetime(2026, 2, 16, 11, 58, 5, tzinfo=UTC)
    policy_holder["current"] = {
        "policy_id": "policy-standard-2026-02",
        "policy_version": "2026.03",
        "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 900},
        "freshness": {
            "snapshot_version": "snapshot-b",
            "captured_at": "2026-02-16T11:58:05Z",
            "fresh_until": "2026-02-17T11:58:05Z",
            "status": "current",
        },
    }
    assert client.post(f"/api/workspace/{trip_id}/policy/sync", json={}).status_code == 200

    readback = client.get(f"/api/workspace/{trip_id}/proposal")
    assert readback.status_code == 200, readback.text
    state = readback.json()["proposal_state"]
    assert state["evaluation"] == {}
    assert state["summary"]["approval_ready"] is False
    assert state["summary"]["recheck_required"] is True
    assert state["summary"]["recheck_reason"] == "policy_context_missing"
    assert state["historical_evaluation"]["is_historical"] is True
    assert state["historical_evaluation"]["status"] == "compliant"
    assert state["policy_recheck"]["required"] is True
    assert state["policy_recheck"]["reason"] == "policy_context_missing"

    reopened = client.get(f"/api/workspace/{trip_id}")
    assert reopened.status_code == 200, reopened.text
    public_proposal = reopened.json()["proposal_state"]
    assert public_proposal["summary"]["approval_ready"] is False
    assert public_proposal["summary"]["has_saved_verdict"] is False
    assert public_proposal["summary"]["recheck_required"] is True
    assert public_proposal["policy_recheck"] == {
        "required": True,
        "reason": "policy_context_missing",
        "historical_evaluation_status": "compliant",
    }

    handoff = client.post(f"/api/workspace/{trip_id}/proposal/handoff", json={})
    assert handoff.status_code == 409, handoff.text


def test_combined_price_and_policy_change_retains_historical_policy_recheck(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When both trip prices and travel policy change, the earlier verdict stays historical."""
    clock = [datetime(2026, 2, 16, 11, 57, 0, tzinfo=UTC)]
    policy_holder: dict[str, Any] = {
        "current": {
            "policy_id": "policy-standard-2026-02",
            "policy_version": "2026.02",
            "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 5000},
            "freshness": {
                "snapshot_version": "snapshot-a",
                "captured_at": "2026-02-16T11:50:00Z",
                "fresh_until": "2026-02-16T11:58:00Z",
                "status": "current",
            },
        }
    }
    _install_versioned_policy_and_tpp_submission(
        monkeypatch,
        policy_state_holder=policy_holder,
        clock=clock,
    )

    trip_id = _business_trip(client)
    _enter_1098_trip_prices(client, trip_id)

    assert client.post(f"/api/workspace/{trip_id}/policy/sync", json={}).status_code == 200
    assert client.post(f"/api/workspace/{trip_id}/proposal/submit", json={}).status_code == 200
    eval_a = client.post(f"/api/workspace/{trip_id}/proposal/refresh")
    assert eval_a.status_code == 200, eval_a.text
    assert eval_a.json()["summary"]["approval_ready"] is True

    # Simulate an overlapping price edit (leaving the saved proposal row in place)
    # alongside a policy revision so both price evidence and policy context differ.
    from trip_planner.persistence.models.trip_price import PersistedTripPrice

    with get_session_factory()() as db_session:
        lodging_price = (
            db_session.query(PersistedTripPrice)
            .filter_by(trip_id=trip_id, component="lodging")
            .one()
        )
        lodging_price.amount = 650.0
        db_session.commit()

    clock[0] = datetime(2026, 2, 16, 11, 58, 5, tzinfo=UTC)
    policy_holder["current"] = {
        "policy_id": "policy-standard-2026-02",
        "policy_version": "2026.03",
        "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 5000},
        "freshness": {
            "snapshot_version": "snapshot-b",
            "captured_at": "2026-02-16T11:58:05Z",
            "fresh_until": "2026-02-17T11:58:05Z",
            "status": "current",
        },
    }
    assert client.post(f"/api/workspace/{trip_id}/policy/sync", json={}).status_code == 200

    readback = client.get(f"/api/workspace/{trip_id}/proposal")
    assert readback.status_code == 200, readback.text
    state = readback.json()["proposal_state"]
    assert state["summary"]["approval_ready"] is False
    assert state["summary"]["recheck_required"] is True
    assert state["summary"]["recheck_reason"] == "policy_changed"
    assert state["summary"]["historical_evaluation_status"] == "compliant"
    assert state["historical_evaluation"]["is_historical"] is True
    assert state["policy_recheck"]["required"] is True

    reopened = client.get(f"/api/workspace/{trip_id}")
    assert reopened.status_code == 200, reopened.text
    public_proposal = reopened.json()["proposal_state"]
    assert public_proposal["summary"]["recheck_reason"] == "policy_changed"
    assert public_proposal["summary"]["historical_evaluation_status"] == "compliant"
    assert public_proposal["policy_recheck"]["required"] is True
