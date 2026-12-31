import json
from collections.abc import Iterator
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from tests.app.tpp_intercept import save_current_policy
from trip_planner.app.main import create_app
from trip_planner.app.services import planner as planner_service
from trip_planner.app.services import planner_tools as planner_tools_service
from trip_planner.app.services import policy as policy_service
from trip_planner.app.services import proposal as proposal_service
from trip_planner.app.services import scenarios as scenarios_service
from trip_planner.app.services import workspace as workspace_service
from trip_planner.app.services import workspace_fixtures, workspace_view_model
from trip_planner.app.services.auth import AuthenticatedUser, create_account
from trip_planner.app.services.feasibility import (
    build_feasibility_planner_outputs,
    build_feasibility_summary_payload,
)
from trip_planner.app.services.planner_runtime_config import PlannerRuntimeConfig
from trip_planner.app.services.planner_tools import (
    execute_planner_tool_call,
    list_planner_tools,
)
from trip_planner.app.services.scenarios import _runtime_business_profile
from trip_planner.app.services.trips import create_trip
from trip_planner.app.services.workspace import (
    WorkspaceStalePresentationError,
    get_workspace_payload,
)
from trip_planner.integrations.tpp import TPPTransportError
from trip_planner.options import InventoryBundle
from trip_planner.persistence.db import (
    ensure_database_ready,
    get_engine,
    get_session_factory,
    reset_database_state,
)
from trip_planner.persistence.models.account import UserAccount
from trip_planner.persistence.models.activity import PersistedPlannerAction
from trip_planner.persistence.models.policy import PersistedPolicyState
from trip_planner.persistence.models.proposal import PersistedProposalState
from trip_planner.persistence.models.session import PersistedPlanningSessionState
from trip_planner.persistence.models.trip import PersistedTrip
from trip_planner.ranking.models import RankedResultSet

_LEGACY_FIXTURE_BUNDLE_IDS = {
    "bundle-osaka-gateway",
    "bundle-kyoto-culture-day",
    "bundle-osaka-arrival",
}


def _planner_feedback_body(
    workspace_payload: dict[str, Any],
    *,
    action_type: str,
    decision_id: str | None = None,
) -> dict[str, Any]:
    presentation_id = workspace_payload["session"]["recent_option_presentations"][0][
        "presentation_id"
    ]
    return {
        "action_type": action_type,
        "decision_id": decision_id,
        "presentation_id": presentation_id,
    }


def _workspace_owner_user(email: str = "workspace@example.com") -> AuthenticatedUser:
    with get_session_factory()() as db_session:
        account = db_session.scalar(select(UserAccount).where(UserAccount.email == email))
        assert account is not None
        return AuthenticatedUser(
            user_id=account.user_id,
            email=account.email,
            display_name=account.display_name,
        )


def _rank_controlled_bundles_fixture(
    monkeypatch: pytest.MonkeyPatch,
    *,
    bundle_count: int = 2,
) -> tuple[list[dict[str, Any]], list[str]]:
    fixture = (
        Path(__file__).resolve().parents[1]
        / "fixtures"
        / "itinerary"
        / "feasibility"
        / "coherent_low_friction_route.json"
    )
    one_base = json.loads(fixture.read_text(encoding="utf-8"))
    two_bases = deepcopy(one_base)
    two_bases["bundle_id"] = "bundle:kyoto-and-osaka"
    osaka_lodging = deepcopy(one_base["lodging_options"][0])
    osaka_lodging.update(option_id="lodg-osaka", name="Osaka Hotel", destination_id="dest-osaka")
    osaka_lodging["location_summary"]["destination_id"] = "dest-osaka"
    two_bases["lodging_options"].append(osaka_lodging)
    two_bases["composition_summary"]["component_option_ids"].append("lodg-osaka")
    payloads = [one_base, two_bases]
    if bundle_count >= 3:
        three_bases = deepcopy(two_bases)
        three_bases["bundle_id"] = "bundle:kyoto-osaka-nara"
        nara_destination = deepcopy(one_base["destinations"][0])
        nara_destination.update(destination_id="dest-nara", name="Nara")
        three_bases["destinations"].append(nara_destination)
        nara_lodging = deepcopy(one_base["lodging_options"][0])
        nara_lodging.update(option_id="lodg-nara", name="Nara Ryokan", destination_id="dest-nara")
        nara_lodging["location_summary"]["destination_id"] = "dest-nara"
        three_bases["lodging_options"].append(nara_lodging)
        three_bases["composition_summary"]["component_option_ids"].append("lodg-nara")
        payloads.append(three_bases)
    bundles = [InventoryBundle.from_dict(payload) for payload in payloads]
    monkeypatch.setattr(
        workspace_service, "assemble_inventory_bundles_for_trip", lambda **_: bundles
    )
    visible_bundle_order = [payload["bundle_id"] for payload in payloads]
    original_runtime_search = workspace_service._build_runtime_scenario_search_for_trip

    def rank_controlled_bundles(**kwargs: Any) -> dict[str, Any]:
        search = original_runtime_search(**kwargs)
        by_bundle = {scenario["bundle_id"]: scenario for scenario in search["scenarios"]}
        ordered = [
            by_bundle[bundle_id] for bundle_id in visible_bundle_order if bundle_id in by_bundle
        ]
        return {
            **search,
            "scenarios": [
                {
                    **scenario,
                    "rank": rank,
                    "scenario_id": f"scenario:{kwargs['record'].trip_id}:{rank}",
                }
                for rank, scenario in enumerate(ordered, start=1)
            ],
        }

    monkeypatch.setattr(
        workspace_service, "_build_runtime_scenario_search_for_trip", rank_controlled_bundles
    )
    return payloads, visible_bundle_order


_FIXTURE_ADAPTER_MARKERS = {
    "PersistedTripInventoryFixtureAdapter",
    "persisted-trip-fixture-inventory",
    "urban-historian",
    "client_meeting_profile",
    "policy_round_trip_exception",
    "Kyoto ranked scenario workspace",
    "Client summit ranked scenarios",
}
_WORKSPACE_MODULE_LINE_CEILING = 3900


def test_workspace_module_stays_under_size_ceiling() -> None:
    workspace_path = Path(workspace_service.__file__)

    assert (
        len(workspace_path.read_text(encoding="utf-8").splitlines())
        <= _WORKSPACE_MODULE_LINE_CEILING
    )


def test_load_saved_scenarios_allows_entries_without_a_comparison(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "no-comparison.json").write_text('{"records": []}', encoding="utf-8")
    monkeypatch.setattr(workspace_fixtures, "_state_fixture_dir", lambda _kind: tmp_path)

    records, comparison = workspace_fixtures.load_saved_scenarios("no-comparison.json")

    assert records == []
    assert comparison is None


def test_workspace_payload_resolves_without_tests_directory() -> None:
    """Built-in sample workspace data must resolve from packaged resources."""
    state_path = workspace_fixtures._state_fixture_dir("trips")

    assert state_path.joinpath("leisure_draft_trip.json").is_file()
    normalized_state_path = str(state_path).replace("\\", "/")
    assert "tests/fixtures/state" not in normalized_state_path
    record = workspace_fixtures.load_trip_record("leisure_draft_trip.json")
    assert record.trip.trip_id == "trip-leisure-kyoto-draft"


def _assert_payload_avoids_fixture_or_default_inventory_data(payload: dict[str, Any]) -> None:
    bundle_ids = {bundle["bundle_id"] for bundle in payload["inventory_summary"]["bundles"]}
    assert bundle_ids.isdisjoint(_LEGACY_FIXTURE_BUNDLE_IDS)

    serialized_payload = json.dumps(payload, sort_keys=True).lower()
    for marker in _FIXTURE_ADAPTER_MARKERS:
        assert marker.lower() not in serialized_payload
    for seeded_trip_id in ("trip-leisure-kyoto-draft", "trip-business-client-summit"):
        assert seeded_trip_id not in serialized_payload


def _assert_runtime_ranking_and_route_comparison(payload: dict[str, Any]) -> None:
    assert payload["ranking"]["rows"]
    assert (
        payload["ranking"]["lead_scenario_id"]
        == payload["scenario_search"]["scenarios"][0]["scenario_id"]
    )
    assert payload["ranking"]["rows"][0]["scenario_id"] == payload["ranking"]["lead_scenario_id"]
    assert payload["ranking"]["source_refs"]
    assert payload["route_comparison"] == payload["runtime_scenario_comparison"]
    assert (
        payload["route_comparison"]["lead_scenario_id"]
        == payload["scenario_search"]["scenarios"][0]["scenario_id"]
    )
    assert payload["route_comparison"]["scenarios"]
    assert payload["route_comparison"]["source_refs"]


def test_runtime_business_profile_normalizes_punctuated_regions_to_home_airports() -> None:
    profile = _runtime_business_profile(
        trip_title="Kyoto kickoff",
        primary_regions=("Kyoto, Japan",),
        traveler_party_kind="team",
    )

    assert profile.traveler_context.home_airport == "KIX"


def test_runtime_business_profile_uses_valid_default_home_airport_for_unknown_regions() -> None:
    profile = _runtime_business_profile(
        trip_title="Regional kickoff",
        primary_regions=("Remote client campus",),
        traveler_party_kind=None,
    )

    assert profile.traveler_context.home_airport == "ORD"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("TRIP_PLANNER_DATABASE_URL", f"sqlite:///{tmp_path / 'workspace.db'}")
    reset_database_state()
    ensure_database_ready()
    app = create_app()

    with TestClient(app) as test_client:
        test_client.post(
            "/api/auth/signup",
            json={
                "email": "workspace@example.com",
                "password": "password123",
                "display_name": "Workspace Owner",
            },
        )
        yield test_client

    reset_database_state()


def test_workspace_endpoint_returns_trip_scenario_payload(client: TestClient) -> None:
    response = client.get("/api/workspace/trip-leisure-kyoto-draft")

    assert response.status_code == 200
    payload = response.json()
    assert payload["sample_data"] == {
        "is_sample": True,
        "label": "Sample planning data",
        "description": "These scenarios demonstrate the workspace and are not a generated trip plan.",
    }
    assert payload["trip_record"]["trip"]["trip_id"] == "trip-leisure-kyoto-draft"
    assert payload["session"]["selected_planning_mode"] == "collaborative"
    _assert_runtime_ranking_and_route_comparison(payload)
    assert payload["session"]["current_saved_scenario_id"] == "saved-scenario:kyoto-baseline"
    assert payload["scenario_search"]["title"] == "Kyoto ranked scenario workspace"
    assert payload["scenario_search"]["scenarios"][0]["title"] == "Kyoto cultural anchor"
    assert payload["scenario_search"]["scenarios"][0]["scenario_summary"]["route_sequence"] == [
        "dest-city-osaka",
        "dest-city-kyoto",
    ]
    assert payload["inventory_summary"]["bundle_count"] == 2
    assert payload["inventory_summary"]["bundles"][0]["title"] == "Osaka arrival buffer"
    assert payload["feasibility_summary"]["assessment_count"] == 2
    assert payload["feasibility_summary"]["attention_bundle_count"] == 2
    assert payload["planner_panel_state"]["outputs"][0]["output_id"].endswith(
        ":feasibility-summary"
    )
    assert payload["planner_panel_state"]["outputs"][0]["tags"][0] == "feasibility"
    assert payload["planner_panel_state"]["outputs"][3]["title"] == "Scenario ranking summary"
    assert payload["planner_panel_state"]["outputs"][4]["title"].startswith("Rank #1 ")
    assert (
        payload["runtime_scenario_comparison"]["lead_scenario_id"]
        == payload["scenario_search"]["scenarios"][0]["scenario_id"]
    )
    assert payload["runtime_state"]["status"] == "ready"
    assert payload["inventory_summary"]["runtime_state"]["status"] == "ready"
    assert payload["runtime_scenario_comparison"]["comparison_axes"][-1]["key"] == "estimated_total"
    assert payload["runtime_scenario_comparison"]["scenarios"][0]["delta"]["transfers_delta"] == 0
    assert payload["runtime_scenario_comparison"]["scenarios"][0]["route_summary"] == (
        "dest-city-osaka -> dest-city-kyoto"
    )
    assert payload["planner_panel_state"]["trip"]["trip_id"] == "trip-leisure-kyoto-draft"
    assert payload["planner_panel_state"]["option_set"]["options"][0]["option_id"].startswith(
        "scenario:"
    )
    assert payload["activity_log"] == []
    assert payload["planner_panel_state"]["pending_decisions"][0]["choices"] == [
        "save baseline",
        "keep exploring",
    ]
    assert payload["budget_state"]["summary"]["planned_total"] > 0
    assert payload["budget_state"]["summary"]["actual_total"] > 0
    assert payload["budget_state"]["summary"]["current_scenario_title"]


def _persisted_trip_query_count(client: TestClient, path: str) -> tuple[int, int]:
    statements: list[str] = []

    def record_statement(
        _connection: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: object,
    ) -> None:
        if statement.lstrip().upper().startswith("SELECT") and "FROM persisted_trips" in statement:
            statements.append(statement)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", record_statement)
    try:
        response = client.get(path)
    finally:
        event.remove(engine, "before_cursor_execute", record_statement)
    return response.status_code, len(statements)


def test_workspace_payload_queries_persisted_trip_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Persisted fixture identifier",
            "summary": "Regression coverage for the fixture-to-persisted lookup path.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-06-04",
                "end_date": "2026-06-07",
                "duration_days": 4,
                "primary_regions": ["Lisbon"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]
    monkeypatch.setitem(
        workspace_service.FIXTURES,
        trip_id,
        workspace_service.FIXTURES["trip-leisure-kyoto-draft"],
    )

    status_code, query_count = _persisted_trip_query_count(client, f"/api/workspace/{trip_id}")

    assert status_code == 200
    assert query_count == 1


def test_workspace_payload_queries_fixture_trip_once(client: TestClient) -> None:
    status_code, query_count = _persisted_trip_query_count(
        client, "/api/workspace/trip-leisure-kyoto-draft"
    )

    assert status_code == 200
    assert query_count == 1


def test_workspace_planning_mode_route_persists_mode(client: TestClient) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Planning mode workshop",
            "summary": "Persist the selected planner mode.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-06-04",
                "end_date": "2026-06-07",
                "duration_days": 4,
                "primary_regions": ["Lisbon"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    updated = client.put(
        f"/api/workspace/{trip_id}/planning-mode",
        json={"planning_mode": "revealed-preference"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["session"]["selected_planning_mode"] == "revealed-preference"

    reloaded = client.get(f"/api/workspace/{trip_id}")
    assert reloaded.status_code == 200
    assert reloaded.json()["session"]["selected_planning_mode"] == "revealed-preference"

    rejected = client.put(
        f"/api/workspace/{trip_id}/planning-mode",
        json={"planning_mode": "solo-auto"},
    )
    assert rejected.status_code == 400


def test_workspace_planning_ledger_api_persists_entries_across_reload(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Ledger workshop",
            "summary": "Persist trip planning decisions and questions.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-06-04",
                "end_date": "2026-06-07",
                "duration_days": 4,
                "primary_regions": ["Lisbon"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    saved = client.post(
        f"/api/workspace/{trip_id}/planning-ledger",
        json={
            "item_type": "open_question",
            "category": "lodging",
            "summary": "Should the apartment be near Baixa or Alfama?",
            "detail": "Traveler wants quieter evenings but quick transit.",
        },
    )
    assert saved.status_code == 200, saved.text
    entry = saved.json()
    assert entry["status"] == "active"
    assert entry["ledger_entry_id"].startswith("ledger:")
    assert len(entry["ledger_entry_id"]) <= 64
    assert trip_id not in entry["ledger_entry_id"]

    patched = client.patch(
        f"/api/workspace/{trip_id}/planning-ledger/{entry['ledger_entry_id']}",
        json={
            "status": "completed",
            "related_option_id": "option:lisbon-central",
            "related_decision_id": "decision:lodging-area",
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["status"] == "completed"
    assert patched.json()["related_option_id"] == "option:lisbon-central"
    assert patched.json()["related_decision_id"] == "decision:lodging-area"

    reloaded = client.get(f"/api/workspace/{trip_id}")
    assert reloaded.status_code == 200
    ledger_entries = reloaded.json()["planning_ledger"]["entries"]
    assert ledger_entries[0]["summary"] == "Should the apartment be near Baixa or Alfama?"
    assert ledger_entries[0]["status"] == "completed"
    assert ledger_entries[0]["related_option_id"] == "option:lisbon-central"
    assert ledger_entries[0]["related_decision_id"] == "decision:lodging-area"


def test_workspace_planning_notebook_api_persists_items_and_focus_across_reload(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Notebook workshop",
            "summary": "Capture quick notes, switch focus, archive done.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-06-04",
                "end_date": "2026-06-07",
                "duration_days": 4,
                "primary_regions": ["Lisbon"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    workspace_before = client.get(f"/api/workspace/{trip_id}")
    assert workspace_before.status_code == 200
    notebook_before = workspace_before.json()["planning_notebook"]
    assert notebook_before["items"] == []
    assert notebook_before["focus"] == {"category": None, "notebook_item_id": None}

    lodging_capture = client.post(
        f"/api/workspace/{trip_id}/planning-notebook",
        json={
            "title": "Check whether the Alfama apartment allows late check-in.",
            "note": "Traveler arrives at 23:50 from Madrid.",
            "category": "lodging",
            "priority": "high",
        },
    )
    assert lodging_capture.status_code == 200, lodging_capture.text
    lodging_item = lodging_capture.json()
    assert lodging_item["notebook_item_id"].startswith("notebook:")
    assert len(lodging_item["notebook_item_id"]) <= 64
    assert trip_id not in lodging_item["notebook_item_id"]
    assert lodging_item["status"] == "active"
    assert lodging_item["completed_at"] is None
    assert lodging_item["source"] == "user"

    route_capture = client.post(
        f"/api/workspace/{trip_id}/planning-notebook",
        json={
            "title": "Compare overnight train vs. early morning flight to Porto.",
            "category": "route",
            "source": "planner",
            "source_message_ids": ["msg:planner:turn-3"],
            "tags": ["lisbon-porto"],
        },
    )
    assert route_capture.status_code == 200, route_capture.text
    route_item = route_capture.json()

    with get_session_factory()() as db_session:
        before_update = db_session.get(PersistedTrip, trip_id)
        assert before_update is not None
        trip_updated_at = before_update.updated_at

    completed = client.patch(
        f"/api/workspace/{trip_id}/planning-notebook/{lodging_item['notebook_item_id']}",
        json={"status": "completed", "note": "Confirmed: late check-in is fine."},
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    assert completed.json()["completed_at"] is not None
    assert completed.json()["note"] == "Confirmed: late check-in is fine."

    with get_session_factory()() as db_session:
        after_update = db_session.get(PersistedTrip, trip_id)
        assert after_update is not None
        assert after_update.updated_at > trip_updated_at

    mismatched_focus = client.put(
        f"/api/workspace/{trip_id}/planning-notebook/focus",
        json={"category": "lodging", "notebook_item_id": route_item["notebook_item_id"]},
    )
    assert mismatched_focus.status_code == 400
    assert mismatched_focus.json()["detail"].startswith("The workspace request was invalid.")

    focus_to_route = client.put(
        f"/api/workspace/{trip_id}/planning-notebook/focus",
        json={"notebook_item_id": route_item["notebook_item_id"]},
    )
    assert focus_to_route.status_code == 200, focus_to_route.text
    assert focus_to_route.json() == {
        "category": "route",
        "notebook_item_id": route_item["notebook_item_id"],
    }

    reloaded = client.get(f"/api/workspace/{trip_id}")
    assert reloaded.status_code == 200
    notebook = reloaded.json()["planning_notebook"]
    assert {item["notebook_item_id"] for item in notebook["items"]} == {
        lodging_item["notebook_item_id"],
        route_item["notebook_item_id"],
    }
    summary = notebook["summary"]
    assert [item["notebook_item_id"] for item in summary["active_items"]] == [
        route_item["notebook_item_id"]
    ]
    assert [item["notebook_item_id"] for item in summary["completed_items"]] == [
        lodging_item["notebook_item_id"]
    ]
    assert summary["by_category"]["route"][0]["notebook_item_id"] == route_item["notebook_item_id"]
    assert summary["by_category"]["lodging"] == []
    assert notebook["focus"] == {
        "category": "route",
        "notebook_item_id": route_item["notebook_item_id"],
    }

    focus_category_only = client.put(
        f"/api/workspace/{trip_id}/planning-notebook/focus",
        json={"category": "lodging"},
    )
    assert focus_category_only.status_code == 200
    assert focus_category_only.json() == {
        "category": "lodging",
        "notebook_item_id": None,
    }

    deleted = client.delete(
        f"/api/workspace/{trip_id}/planning-notebook/{route_item['notebook_item_id']}"
    )
    assert deleted.status_code == 204

    after_delete = client.get(f"/api/workspace/{trip_id}")
    assert after_delete.status_code == 200
    notebook_after = after_delete.json()["planning_notebook"]
    assert [item["notebook_item_id"] for item in notebook_after["items"]] == [
        lodging_item["notebook_item_id"]
    ]
    assert notebook_after["focus"]["category"] == "lodging"
    assert notebook_after["focus"]["notebook_item_id"] is None


def test_workspace_planning_notebook_rejects_invalid_category(client: TestClient) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Notebook validation",
            "summary": "Reject unknown categories.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-06-04",
                "end_date": "2026-06-07",
                "duration_days": 4,
                "primary_regions": ["Lisbon"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    rejected = client.post(
        f"/api/workspace/{trip_id}/planning-notebook",
        json={"title": "Something to remember", "category": "transport"},
    )
    assert rejected.status_code == 422


def test_workspace_planning_ledger_rejects_supersedes_cycles(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Ledger supersedes trip",
            "summary": "Prevent circular ledger history.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-06-04",
                "end_date": "2026-06-07",
                "duration_days": 4,
                "primary_regions": ["Lisbon"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    first = client.post(
        f"/api/workspace/{trip_id}/planning-ledger",
        json={
            "item_type": "decision",
            "category": "lodging",
            "summary": "Stay near Baixa.",
        },
    )
    assert first.status_code == 200, first.text
    first_id = first.json()["ledger_entry_id"]
    second = client.post(
        f"/api/workspace/{trip_id}/planning-ledger",
        json={
            "item_type": "decision",
            "category": "lodging",
            "summary": "Stay near Alfama instead.",
        },
    )
    assert second.status_code == 200, second.text
    second_id = second.json()["ledger_entry_id"]

    valid_chain = client.patch(
        f"/api/workspace/{trip_id}/planning-ledger/{second_id}",
        json={"supersedes_entry_id": first_id},
    )
    assert valid_chain.status_code == 200, valid_chain.text
    assert valid_chain.json()["supersedes_entry_id"] == first_id

    self_cycle = client.patch(
        f"/api/workspace/{trip_id}/planning-ledger/{first_id}",
        json={"supersedes_entry_id": first_id},
    )
    assert self_cycle.status_code == 400
    assert self_cycle.json()["detail"].startswith("The workspace request was invalid.")

    indirect_cycle = client.patch(
        f"/api/workspace/{trip_id}/planning-ledger/{first_id}",
        json={"supersedes_entry_id": second_id},
    )
    assert indirect_cycle.status_code == 400
    assert indirect_cycle.json()["detail"].startswith("The workspace request was invalid.")

    missing_target = client.patch(
        f"/api/workspace/{trip_id}/planning-ledger/{first_id}",
        json={"supersedes_entry_id": "ledger:does-not-exist"},
    )
    assert missing_target.status_code == 400
    assert missing_target.json()["detail"].startswith("The workspace request was invalid.")

    other_trip = client.post(
        "/api/trips",
        json={
            "title": "Other ledger trip",
            "summary": "Keep supersedes chains scoped to one trip.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-06-08",
                "end_date": "2026-06-10",
                "duration_days": 3,
                "primary_regions": ["Porto"],
            },
        },
    )
    assert other_trip.status_code == 201
    other_trip_id = other_trip.json()["trip"]["trip_id"]
    other_entry = client.post(
        f"/api/workspace/{other_trip_id}/planning-ledger",
        json={
            "item_type": "decision",
            "category": "lodging",
            "summary": "Stay near Ribeira.",
        },
    )
    assert other_entry.status_code == 200, other_entry.text

    other_trip_target = client.patch(
        f"/api/workspace/{trip_id}/planning-ledger/{first_id}",
        json={"supersedes_entry_id": other_entry.json()["ledger_entry_id"]},
    )
    assert other_trip_target.status_code == 400
    assert other_trip_target.json()["detail"].startswith("The workspace request was invalid.")

    blank_target = client.patch(
        f"/api/workspace/{trip_id}/planning-ledger/{second_id}",
        json={"supersedes_entry_id": "   "},
    )
    assert blank_target.status_code == 200, blank_target.text
    assert blank_target.json()["supersedes_entry_id"] is None

    with get_session_factory()() as db_session:
        with pytest.raises(ValueError, match="existing ledger entry"):
            workspace_service._validate_planning_ledger_supersedes_target(
                db_session,
                trip_id=trip_id,
                ledger_entry_id=second_id,
                supersedes_entry_id="   ",
            )


def test_route_option_actions_create_durable_ledger_history(client: TestClient) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Ledger route trip",
            "summary": "Track rejected route options.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-06-04",
                "end_date": "2026-06-07",
                "duration_days": 4,
                "primary_regions": ["Lisbon"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]
    response = client.get(f"/api/workspace/{trip_id}")
    assert response.status_code == 200
    scenario_id = response.json()["route_comparison"]["scenarios"][0]["scenario_id"]

    updated = client.post(
        f"/api/workspace/{trip_id}/route-options/{scenario_id}/action",
        json={"action_type": "reject"},
    )

    assert updated.status_code == 200, updated.text
    ledger = updated.json()["planning_ledger"]
    assert ledger["summary"]["rejected_options"]
    assert ledger["summary"]["rejected_options"][0]["related_option_id"] == scenario_id

    reloaded = client.get(f"/api/workspace/{trip_id}")
    assert reloaded.status_code == 200
    assert (
        reloaded.json()["planning_ledger"]["summary"]["rejected_options"][0]["related_option_id"]
        == scenario_id
    )


def test_planner_turn_extracts_constraints_into_planning_ledger(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Planner ledger trip",
            "summary": "Capture planner turn signals.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-07-01",
                "end_date": "2026-07-06",
                "duration_days": 6,
                "primary_regions": ["Kyoto"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    turn = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": (
                "Remember we need a hotel near transit; budget should stay under 3500. "
                "Maybe add a quiet food-focused day?"
            )
        },
    )
    assert turn.status_code == 200, turn.text
    planner_payload = turn.json()
    planner_ledger_summary = planner_payload["planning_ledger"]["summary"]
    assert planner_ledger_summary["constraints"]
    planner_reply = planner_payload["messages"][-1]
    assert "Planning ledger remembers" in planner_reply["content"]
    structured_kinds = {block["kind"] for block in planner_reply["structured_blocks"]}
    assert "planning_ledger" in structured_kinds

    reloaded = client.get(f"/api/workspace/{trip_id}")
    assert reloaded.status_code == 200
    ledger_summary = reloaded.json()["planning_ledger"]["summary"]
    assert ledger_summary["constraints"]
    assert ledger_summary["open_questions"]


def test_workspace_endpoint_surfaces_business_ranked_scenarios(client: TestClient) -> None:
    response = client.get("/api/workspace/trip-business-client-summit")

    assert response.status_code == 200
    payload = response.json()
    _assert_runtime_ranking_and_route_comparison(payload)
    assert payload["scenario_search"]["title"] == "Client summit ranked scenarios"
    assert payload["scenario_search"]["scenarios"][0]["title"] == "Airport arrival bundle"
    assert (
        payload["runtime_scenario_comparison"]["lead_scenario_id"]
        == payload["runtime_scenario_comparison"]["scenarios"][0]["scenario_id"]
    )
    assert payload["runtime_scenario_comparison"]["scenarios"][0]["status"] == "fallback"
    assert payload["planner_panel_state"]["outputs"][2]["title"] == "Scenario ranking summary"
    assert payload["planner_panel_state"]["outputs"][3]["title"] == "Rank #1 Airport arrival bundle"
    assert (
        payload["planner_panel_state"]["option_set"]["options"][0]["label"]
        == "Airport arrival bundle"
    )
    previews = [
        scenario["policy_preview"]
        for scenario in payload["runtime_scenario_comparison"]["scenarios"]
    ]
    assert previews
    assert previews[0]["snapshot_available"] is True
    assert previews[0]["authoritative"] is False


def test_workspace_scenario_comparison_endpoint_returns_runtime_surface(
    client: TestClient,
) -> None:
    response = client.get("/api/workspace/trip-leisure-kyoto-draft/scenarios/compare")

    assert response.status_code == 200
    payload = response.json()
    assert payload["trip_id"] == "trip-leisure-kyoto-draft"
    assert payload["comparison_axes"][0]["key"] == "score"
    assert payload["comparison_axes"][-1]["key"] == "estimated_total"
    assert payload["scenarios"][0]["delta"]["transfers_delta"] == 0
    assert payload["lead_scenario_id"] == payload["scenarios"][0]["scenario_id"]
    assert payload["scenarios"][0]["map_view"]["active_scope"] == "regional"
    assert (
        payload["scenarios"][0]["map_view"]["active_route_option_id"]
        == payload["scenarios"][0]["scenario_id"]
    )
    assert payload["scenarios"][0]["map_view"]["place_markers"][0]["label"]
    assert payload["scenarios"][0]["map_view"]["rough_route_geometry"][0]["from_label"]
    segment = payload["scenarios"][0]["map_view"]["rough_route_geometry"][0]
    assert isinstance(segment["duration_minutes"], int)
    assert segment["duration_minutes"] > 0
    assert "distance_km" in segment
    assert segment["confidence"] in {"high", "medium", "low"}
    assert "unavailable_reason" in segment
    assert (
        payload["scenarios"][0]["map_view"]["selected_segment_id"]
        == payload["scenarios"][0]["map_view"]["rough_route_geometry"][0]["id"]
    )
    assert "provider" in payload["scenarios"][0]["map_diagnostics"]
    assert "provider" not in payload["scenarios"][0]["map_view"]
    assert "route option" in payload["summary"].lower()


def test_build_planner_option_set_returns_option_set_for_scenarios() -> None:
    option_set = workspace_service._build_planner_option_set(
        {
            "trip_id": "trip-unit",
            "title": "Unit trip",
            "mode": "leisure",
            "trip_frame": {"primary_regions": ["Kyoto"]},
        },
        {
            "title": "Runtime scenarios",
            "explanation": ["Ranked by current workspace context."],
            "scenarios": [
                {
                    "scenario_id": "scenario:unit:1",
                    "title": "Kyoto food walk",
                    "rank": 1,
                    "score": 0.91,
                    "scenario_summary": {
                        "headline": "A compact food-focused day.",
                        "route_sequence": ["Nishiki Market", "Gion"],
                    },
                    "unresolved_tradeoffs": [{"summary": "Some backtracking remains."}],
                }
            ],
        },
    )

    assert option_set["option_set_id"] == "option-set:trip-unit:workspace-panel"
    assert option_set["purpose"] == "workspace_review"
    assert option_set["options"][0]["option_id"] == "scenario:unit:1"


def test_workspace_endpoint_returns_not_found_for_unknown_trip(
    client: TestClient,
) -> None:
    response = client.get("/api/workspace/trip-unknown")

    assert response.status_code == 404

    comparison_response = client.get("/api/workspace/trip-unknown/scenarios/compare")

    assert comparison_response.status_code == 404


def test_workspace_openapi_documents_inventory_runtime_state_issue_schema() -> None:
    app = create_app()
    openapi_payload = app.openapi()
    schemas = openapi_payload["components"]["schemas"]
    workspace_schema = schemas["WorkspaceResponse"]
    inventory_ref = workspace_schema["properties"]["inventory_summary"]["$ref"]
    inventory_schema = schemas[inventory_ref.rsplit("/", maxsplit=1)[-1]]

    runtime_state_ref = inventory_schema["properties"]["runtime_state"]["$ref"]
    runtime_state_schema = schemas[runtime_state_ref.rsplit("/", maxsplit=1)[-1]]
    assert runtime_state_schema["properties"]["issues"]["type"] == "array"

    issue_ref = runtime_state_schema["properties"]["issues"]["items"]["$ref"]
    issue_schema = schemas[issue_ref.rsplit("/", maxsplit=1)[-1]]
    assert issue_schema["properties"]["code"]["anyOf"]
    assert issue_schema["properties"]["reason"]["anyOf"]
    assert issue_schema["properties"]["message"]["anyOf"]


def test_workspace_endpoint_bootstraps_persisted_workspace_scaffolding_for_business_trip(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Chicago kickoff",
            "summary": "Get into the workspace quickly.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
                "traveler_party": {
                    "kind": "team",
                    "traveler_count": 3,
                    "notes": "Customer kickoff",
                },
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    response = client.get(f"/api/workspace/{trip_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["trip_record"]["trip"]["trip_id"] == trip_id
    assert payload["trip_record"]["trip"]["title"] == "Chicago kickoff"
    assert payload["trip_record"]["artifact_refs"]["session_state_id"] == f"session:{trip_id}"
    assert payload["session"]["trip_id"] == trip_id
    assert (
        payload["session"]["current_saved_scenario_id"]
        == payload["saved_scenarios"][0]["saved_scenario_id"]
    )
    assert payload["session"]["pending_decisions"][0]["decision_id"].startswith("decision:")
    assert len(payload["saved_scenarios"]) == 2
    lead_saved_scenario_id = payload["saved_scenarios"][0]["saved_scenario_id"]
    assert payload["saved_scenarios"][0]["versions"][0]["label"] == "baseline"
    assert payload["saved_scenarios"][1]["versions"][0]["label"] == "fallback"
    assert payload["scenario_comparison"]["baseline_scenario_id"] == lead_saved_scenario_id
    assert payload["runtime_state"]["status"] == "ready"
    assert payload["inventory_summary"]["runtime_state"]["status"] == "ready"
    assert payload["inventory_summary"]["bundle_count"] > 0
    assert payload["inventory_summary"]["bundles"][0]["option_count"] > 0
    assert len(payload["scenario_search"]["scenarios"]) > 0
    assert payload["scenario_search"]["scenarios"][0]["scenario_id"].startswith("scenario:")
    assert payload["scenario_search"]["source_refs"]
    _assert_runtime_ranking_and_route_comparison(payload)
    assert payload["runtime_scenario_comparison"]["lead_scenario_id"].startswith("scenario:")
    assert len(payload["runtime_scenario_comparison"]["scenarios"]) > 0
    assert payload["runtime_scenario_comparison"]["source_refs"]
    assert "->" in payload["runtime_scenario_comparison"]["scenarios"][0]["route_summary"]
    assert all(
        seeded_id not in payload["trip_record"]["trip"]["trip_id"]
        for seeded_id in ("trip-leisure-kyoto-draft", "trip-business-client-summit")
    )
    assert payload["feasibility_summary"]["assessment_count"] > 0
    assert payload["activity_log"] == []
    assert payload["budget_state"]["summary"]["planned_total"] == 0
    assert payload["budget_state"]["summary"]["actual_total"] == 0
    assert payload["budget_state"]["summary"]["has_budget_plan"] is False
    assert payload["planner_panel_state"]["trip"]["trip_id"] == trip_id
    assert payload["planner_panel_state"]["option_set"]["purpose"] == "workspace_review"
    planner_output_titles = [item["title"] for item in payload["planner_panel_state"]["outputs"]]
    assert "Scenario ranking summary" in planner_output_titles
    assert payload["policy_state"] is None
    assert payload["proposal_state"] is None

    scenario_history = client.get(f"/api/trips/{trip_id}/scenario-history")
    assert scenario_history.status_code == 200
    history_payload = scenario_history.json()
    assert len(history_payload["saved_scenarios"]) == 2
    assert (
        history_payload["planning_sessions"][0]["current_saved_scenario_id"]
        == payload["session"]["current_saved_scenario_id"]
    )


def test_workspace_endpoint_bootstraps_persisted_workspace_scaffolding_for_leisure_trip(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Lisbon weekend",
            "summary": "Bootstrap a new leisure workspace.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-06-04",
                "end_date": "2026-06-07",
                "duration_days": 4,
                "primary_regions": ["Lisbon"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    payload = client.get(f"/api/workspace/{trip_id}").json()

    assert payload["runtime_state"]["status"] == "ready"
    assert payload["saved_scenarios"][0]["versions"][0]["title"].startswith("Lisbon")
    assert payload["inventory_summary"]["bundle_count"] > 0
    assert payload["scenario_search"]["scenarios"]
    _assert_runtime_ranking_and_route_comparison(payload)
    assert payload["scenario_search"]["title"] == "Lisbon weekend runtime scenarios"
    assert payload["scenario_search"]["source_refs"]
    assert payload["runtime_scenario_comparison"]["lead_scenario_id"].startswith("scenario:")
    assert payload["runtime_scenario_comparison"]["scenarios"][0]["scenario_id"].startswith(
        "scenario:"
    )
    assert payload["runtime_scenario_comparison"]["source_refs"]
    assert "->" in payload["runtime_scenario_comparison"]["scenarios"][0]["route_summary"]
    assert all(
        seeded_id not in payload["trip_record"]["trip"]["trip_id"]
        for seeded_id in ("trip-leisure-kyoto-draft", "trip-business-client-summit")
    )
    assert payload["planner_panel_state"]["option_set"]["purpose"] == "workspace_review"
    assert payload["planner_memory"]["current_checkpoint_id"] is None


def test_workspace_endpoint_creates_non_seeded_persisted_leisure_trip_with_runtime_frame(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Lisbon solo long weekend",
            "summary": "Create a persisted leisure trip from runtime context.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-07-18",
                "end_date": "2026-07-21",
                "duration_days": 4,
                "primary_regions": ["Lisbon"],
                "traveler_party": {
                    "kind": "solo",
                    "traveler_count": 1,
                    "notes": "Prioritize museums and walkable neighborhoods.",
                },
            },
        },
    )
    assert created.status_code == 201

    trip = created.json()["trip"]
    trip_id = trip["trip_id"]
    assert trip_id
    assert all(
        seeded_id not in trip_id
        for seeded_id in ("trip-leisure-kyoto-draft", "trip-business-client-summit")
    )
    assert trip["trip_frame"]["primary_regions"] == ["Lisbon"]
    assert trip["trip_frame"]["start_date"] == "2026-07-18"
    assert trip["trip_frame"]["end_date"] == "2026-07-21"
    assert trip["trip_frame"]["traveler_party"]["kind"] == "solo"
    assert trip["trip_frame"]["traveler_party"]["traveler_count"] == 1

    workspace = client.get(f"/api/workspace/{trip_id}")
    assert workspace.status_code == 200
    workspace_payload = workspace.json()
    workspace_trip = workspace_payload["trip_record"]["trip"]
    assert workspace_trip["trip_id"] == trip_id
    assert workspace_trip["trip_frame"]["primary_regions"] == ["Lisbon"]
    assert workspace_trip["trip_frame"]["start_date"] == "2026-07-18"
    assert workspace_trip["trip_frame"]["end_date"] == "2026-07-21"
    assert workspace_trip["trip_frame"]["traveler_party"]["kind"] == "solo"
    assert workspace_trip["trip_frame"]["traveler_party"]["traveler_count"] == 1
    assert isinstance(workspace_payload["inventory_summary"]["bundle_count"], int)
    assert workspace_payload["inventory_summary"]["bundle_count"] > 0
    assert workspace_payload["scenario_comparison"] is not None
    assert workspace_payload["scenario_comparison"]["baseline_scenario_id"]
    assert workspace_payload["scenario_comparison"]["candidate_scenario_id"]
    runtime_comparison = workspace_payload["runtime_scenario_comparison"]
    runtime_scenarios = runtime_comparison["scenarios"]
    assert runtime_scenarios
    for scenario in runtime_scenarios:
        assert scenario["scenario_id"]
        # No source has priced this scenario, so it carries no amount. Asserting a
        # price exists here is what let invented figures pass for months.
        assert "estimated_total" in scenario["metrics"]
        estimated_total = scenario["metrics"]["estimated_total"]
        # None means no priced component reached the bundle at all; a dict means the
        # money shape survived with its amount still absent. Both are honest answers.
        # A number is not, and neither form above can be satisfied by one.
        assert estimated_total is None or estimated_total["typical_amount"] is None
        assert any(
            scenario["metrics"][key] is not None for key in ("score", "travel_minutes", "transfers")
        )
    source_metadata = workspace_payload["inventory_summary"]["source_metadata"]
    assert source_metadata["source_type"] == "persisted_trip"
    assert source_metadata["origin"] == "runtime"
    assert source_metadata["adapter_name"] == "persisted-trip-source-inventory"
    provenance_context = source_metadata["provenance_context"]
    assert provenance_context["trip_id"] == trip_id
    assert provenance_context["trip_mode"] == "leisure"
    assert provenance_context["source_id"] == "persisted-trip-runtime-source"
    assert provenance_context["query_id"] == f"inventory-query:{trip_id}"
    assert provenance_context["handoff_id"] == f"handoff:{trip_id}:inventory"
    assert provenance_context["input_record_ids"]
    assert provenance_context["issue_codes"] == []
    assert provenance_context["filters"]["trip_mode"] == "leisure"
    assert provenance_context["notes"]
    serialized_source_metadata = json.dumps(source_metadata, sort_keys=True).lower()
    for forbidden_marker in ("fixture", "seed", "demo", "persistedtripinventoryfixtureadapter"):
        assert forbidden_marker not in serialized_source_metadata


def test_workspace_endpoint_creates_non_seeded_persisted_business_trip_with_runtime_frame(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Chicago client renewal sprint",
            "summary": "Business purpose: prepare Q3 renewal strategy with client stakeholders.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-08-11",
                "end_date": "2026-08-14",
                "duration_days": 4,
                "primary_regions": ["Chicago"],
                "traveler_party": {
                    "kind": "team",
                    "traveler_count": 4,
                    "notes": "Client workshops and executive readout.",
                },
            },
        },
    )
    assert created.status_code == 201

    trip = created.json()["trip"]
    trip_id = trip["trip_id"]
    assert trip_id
    assert all(
        seeded_id not in trip_id
        for seeded_id in ("trip-leisure-kyoto-draft", "trip-business-client-summit")
    )
    assert trip["trip_frame"]["primary_regions"] == ["Chicago"]
    assert trip["trip_frame"]["start_date"] == "2026-08-11"
    assert trip["trip_frame"]["end_date"] == "2026-08-14"
    assert trip["trip_frame"]["traveler_party"]["kind"] == "team"
    assert trip["trip_frame"]["traveler_party"]["traveler_count"] == 4
    assert "Business purpose:" in trip["summary"]

    workspace = client.get(f"/api/workspace/{trip_id}")
    assert workspace.status_code == 200
    workspace_payload = workspace.json()

    assert isinstance(workspace_payload["inventory_summary"]["bundle_count"], int)
    assert workspace_payload["inventory_summary"]["bundle_count"] > 0
    assert workspace_payload["inventory_summary"]["bundles"]

    assert workspace_payload["scenario_comparison"] is not None
    assert workspace_payload["scenario_comparison"]["baseline_scenario_id"]
    assert workspace_payload["scenario_comparison"]["candidate_scenario_id"]
    runtime_comparison = workspace_payload["runtime_scenario_comparison"]
    runtime_scenarios = runtime_comparison["scenarios"]
    assert runtime_scenarios
    for scenario in runtime_scenarios:
        assert scenario["scenario_id"]
        # No source has priced this scenario, so it carries no amount. Asserting a
        # price exists here is what let invented figures pass for months.
        assert "estimated_total" in scenario["metrics"]
        estimated_total = scenario["metrics"]["estimated_total"]
        # None means no priced component reached the bundle at all; a dict means the
        # money shape survived with its amount still absent. Both are honest answers.
        # A number is not, and neither form above can be satisfied by one.
        assert estimated_total is None or estimated_total["typical_amount"] is None
        assert any(
            scenario["metrics"][key] is not None for key in ("score", "travel_minutes", "transfers")
        )

    budget_summary = workspace_payload["budget_state"]["summary"]
    for numeric_field in ("planned_total", "actual_total", "remaining_total"):
        assert budget_summary[numeric_field] is not None
        assert isinstance(budget_summary[numeric_field], (int, float))
    category_totals = budget_summary["category_summaries"]
    assert category_totals
    for category in category_totals:
        for numeric_field in ("planned_amount", "actual_amount", "remaining_amount"):
            assert category[numeric_field] is not None
            assert isinstance(category[numeric_field], (int, float))

    source_metadata = workspace_payload["inventory_summary"]["source_metadata"]
    assert source_metadata["source_type"] == "persisted_trip"
    assert source_metadata["origin"] == "runtime"
    assert source_metadata["adapter_name"] == "persisted-trip-source-inventory"
    provenance_context = source_metadata["provenance_context"]
    assert provenance_context["trip_id"] == trip_id
    assert provenance_context["trip_mode"] == "business"
    assert provenance_context["source_id"] == "persisted-trip-runtime-source"
    assert provenance_context["query_id"] == f"inventory-query:{trip_id}"
    assert provenance_context["handoff_id"] == f"handoff:{trip_id}:inventory"
    assert provenance_context["input_record_ids"]
    assert provenance_context["issue_codes"] == []
    assert provenance_context["filters"]["trip_mode"] == "business"
    assert provenance_context["notes"]
    serialized_source_metadata = json.dumps(source_metadata, sort_keys=True).lower()
    for forbidden_marker in ("fixture", "seed", "demo", "persistedtripinventoryfixtureadapter"):
        assert forbidden_marker not in serialized_source_metadata
    serialized_business_metadata = json.dumps(
        {"source_metadata": source_metadata, "provenance_context": provenance_context},
        sort_keys=True,
    ).lower()
    for business_fixture_marker in (
        "client_meeting_profile",
        "conference_profile",
        "site_visit_profile",
        "policy_round_trip_exception",
    ):
        assert business_fixture_marker not in serialized_business_metadata


@pytest.mark.parametrize(
    ("mode", "title", "summary", "trip_frame"),
    [
        (
            "leisure",
            "Lisbon weekend",
            "Runtime workspace should avoid fixture bundle IDs.",
            {
                "start_date": "2026-06-04",
                "end_date": "2026-06-07",
                "duration_days": 4,
                "primary_regions": ["Lisbon"],
            },
        ),
        (
            "business",
            "Chicago kickoff",
            "Runtime workspace should avoid fixture adapter identities.",
            {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
                "traveler_party": {
                    "kind": "team",
                    "traveler_count": 3,
                    "notes": "Customer kickoff",
                },
            },
        ),
    ],
)
def test_workspace_endpoint_avoids_fixture_bundle_ids_and_fixture_adapter_markers_for_persisted_trips(
    client: TestClient,
    mode: str,
    title: str,
    summary: str,
    trip_frame: dict[str, Any],
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": title,
            "summary": summary,
            "mode": mode,
            "trip_frame": trip_frame,
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    response = client.get(f"/api/workspace/{trip_id}")

    assert response.status_code == 200
    payload = response.json()
    bundle_ids = {bundle["bundle_id"] for bundle in payload["inventory_summary"]["bundles"]}
    assert bundle_ids
    assert bundle_ids.isdisjoint(_LEGACY_FIXTURE_BUNDLE_IDS)

    serialized_runtime_payload = json.dumps(
        {
            "inventory_summary": payload["inventory_summary"],
            "scenario_search": payload["scenario_search"],
            "runtime_scenario_comparison": payload["runtime_scenario_comparison"],
        },
        sort_keys=True,
    )
    for marker in _FIXTURE_ADAPTER_MARKERS:
        assert marker not in serialized_runtime_payload


def test_workspace_scenario_comparison_endpoint_returns_runtime_surface_for_persisted_leisure_trip(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Lisbon weekend",
            "summary": "Comparison endpoint should use persisted runtime inputs.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-06-04",
                "end_date": "2026-06-07",
                "duration_days": 4,
                "primary_regions": ["Lisbon"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    response = client.get(f"/api/workspace/{trip_id}/scenarios/compare")

    assert response.status_code == 200
    payload = response.json()
    assert payload["lead_scenario_id"].startswith("scenario:")
    assert payload["title"] == "Lisbon weekend runtime scenarios"
    assert payload["scenarios"][0]["scenario_id"].startswith("scenario:")
    assert payload["scenarios"][0]["option_count"] > 0
    assert payload["scenarios"][0]["route_sequence"]
    assert payload["source_refs"]
    assert "route option" in payload["summary"].lower()


def test_workspace_scenario_comparison_endpoint_returns_runtime_surface_for_persisted_business_trip(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Chicago kickoff",
            "summary": "Comparison endpoint should use persisted runtime inputs.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
                "traveler_party": {
                    "kind": "team",
                    "traveler_count": 3,
                    "notes": "Customer kickoff",
                },
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    response = client.get(f"/api/workspace/{trip_id}/scenarios/compare")

    assert response.status_code == 200
    payload = response.json()
    assert payload["lead_scenario_id"].startswith("scenario:")
    assert payload["title"] == "Chicago kickoff ranked scenarios"
    assert payload["scenarios"][0]["scenario_id"].startswith("scenario:")
    assert payload["scenarios"][0]["status"] in {"recommended", "fallback", "alternative"}
    assert payload["scenarios"][0]["route_sequence"]
    assert payload["source_refs"]
    assert "route option" in payload["summary"].lower()


def test_workspace_comparison_endpoint_matches_persisted_prices_and_policy(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Chicago policy comparison",
            "summary": "Comparison endpoint must match workspace prices and policy preview.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
                "traveler_party": {
                    "kind": "team",
                    "traveler_count": 2,
                    "notes": "Policy parity check",
                },
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    # Missing-price control: both routes report a null estimated_total before any price write.
    initial_workspace = client.get(f"/api/workspace/{trip_id}")
    initial_compare = client.get(f"/api/workspace/{trip_id}/scenarios/compare")
    assert initial_workspace.status_code == 200
    assert initial_compare.status_code == 200
    for row in initial_compare.json()["scenarios"]:
        assert row["metrics"]["estimated_total"] is None

    fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "integrations"
            / "tpp"
            / "policy"
            / "standard_policy_sync.json"
        ).read_text(encoding="utf-8")
    )
    constraint_set = fixture["response"]["result_payload"]["constraint_set"]
    constraint_set["budget_rules"] = {"rule_id": "BUD-001", "max_trip_total_usd": 2300}
    constraint_set["lodging_rules"]["max_nightly_rate_usd"] = 125

    imported = client.put(
        f"/api/workspace/{trip_id}/policy",
        json={
            "request": fixture["request"],
            "response": fixture["response"],
            "notes": ["Import USD 125 lodging cap and USD 2300 budget cap."],
        },
    )
    assert imported.status_code == 200

    for expected_amount in (250.0, 700.0):
        saved_price = client.put(
            f"/api/workspace/{trip_id}/prices",
            json={"component": "lodging", "amount": expected_amount, "currency": "USD"},
        )
        assert saved_price.status_code == 200

        workspace_response = client.get(f"/api/workspace/{trip_id}")
        compare_response = client.get(f"/api/workspace/{trip_id}/scenarios/compare")
        assert workspace_response.status_code == 200
        assert compare_response.status_code == 200

        workspace_rows = {
            row["scenario_id"]: row
            for row in workspace_response.json()["route_comparison"]["scenarios"]
        }
        compare_rows = {row["scenario_id"]: row for row in compare_response.json()["scenarios"]}
        assert workspace_rows
        assert set(compare_rows) == set(workspace_rows)

        for scenario_id, workspace_row in workspace_rows.items():
            compare_row = compare_rows[scenario_id]
            workspace_total = workspace_row["metrics"]["estimated_total"]
            compare_total = compare_row["metrics"]["estimated_total"]
            assert compare_total is not None
            assert compare_total["typical_amount"] == expected_amount
            assert workspace_total["typical_amount"] == expected_amount
            assert compare_total == workspace_total

            workspace_preview = workspace_row["policy_preview"]
            compare_preview = compare_row["policy_preview"]
            assert compare_preview["snapshot_available"] is True
            assert compare_preview["snapshot_available"] == workspace_preview["snapshot_available"]
            assert compare_preview["status"] == "preview_incomplete"
            assert compare_preview["status"] == workspace_preview["status"]
            assert compare_preview == workspace_preview

    # Non-USD entered price with a USD cap yields currency_uncheckable (not not_applicable).
    eur_price = client.put(
        f"/api/workspace/{trip_id}/prices",
        json={"component": "lodging", "amount": 250.0, "currency": "EUR"},
    )
    assert eur_price.status_code == 200
    eur_workspace = client.get(f"/api/workspace/{trip_id}").json()
    eur_compare = client.get(f"/api/workspace/{trip_id}/scenarios/compare").json()
    eur_workspace_rows = {
        row["scenario_id"]: row for row in eur_workspace["route_comparison"]["scenarios"]
    }
    eur_compare_rows = {row["scenario_id"]: row for row in eur_compare["scenarios"]}
    assert set(eur_compare_rows) == set(eur_workspace_rows)
    for scenario_id, compare_row in eur_compare_rows.items():
        workspace_row = eur_workspace_rows[scenario_id]
        assert compare_row["metrics"]["estimated_total"]["currency"] == "EUR"
        assert compare_row["policy_preview"]["status"] == "preview_incomplete"
        assert compare_row["policy_preview"]["status"] != "not_applicable"
        assert compare_row["policy_preview"] == workspace_row["policy_preview"]
        assert any(
            item.get("reason") == "currency_uncheckable"
            for item in compare_row["policy_preview"]["violations"]
        )

    # Leisure control still reports not_applicable.
    leisure_trip = client.post(
        "/api/trips",
        json={
            "title": "Lisbon leisure control",
            "summary": "Leisure comparison keeps not_applicable policy preview.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-06-04",
                "end_date": "2026-06-07",
                "duration_days": 4,
                "primary_regions": ["Lisbon"],
            },
        },
    )
    assert leisure_trip.status_code == 201
    leisure_id = leisure_trip.json()["trip"]["trip_id"]
    leisure_compare = client.get(f"/api/workspace/{leisure_id}/scenarios/compare")
    assert leisure_compare.status_code == 200
    assert all(
        row["policy_preview"]["status"] == "not_applicable"
        for row in leisure_compare.json()["scenarios"]
    )

    # Cross-owner control still returns HTTP 404.
    other_signup = client.post(
        "/api/auth/signup",
        json={
            "email": "other-workspace-owner@example.com",
            "password": "password123",
            "display_name": "Other Workspace Owner",
        },
    )
    assert other_signup.status_code == 201
    assert client.get(f"/api/workspace/{trip_id}/scenarios/compare").status_code == 404


def test_workspace_endpoint_returns_bounded_empty_runtime_state_when_trip_frame_is_sparse(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Flexible weekend",
            "summary": "Exercise sparse persisted leisure trip inputs.",
            "mode": "leisure",
            "trip_frame": {},
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    initial = client.get(f"/api/workspace/{trip_id}")
    reloaded = client.get(f"/api/workspace/{trip_id}")

    assert initial.status_code == 200
    assert reloaded.status_code == 200
    initial_payload = initial.json()
    reloaded_payload = reloaded.json()
    assert initial_payload["runtime_state"]["status"] == "empty"
    assert initial_payload["inventory_summary"]["runtime_state"]["status"] == "empty"
    # No inventory, no scenario (issue 1827): a sparse trip used to be shown two saved
    # drafts with invented timings. Compare is empty and says why.
    assert initial_payload["scenario_search"]["scenarios"] == []
    assert initial_payload["runtime_scenario_comparison"]["scenarios"] == []
    assert reloaded_payload["scenario_search"]["scenarios"] == []
    assert (
        initial_payload["planner_panel_state"]["option_set"]["purpose"]
        == reloaded_payload["planner_panel_state"]["option_set"]["purpose"]
    )
    assert (
        initial_payload["runtime_scenario_comparison"]["lead_scenario_id"]
        == reloaded_payload["runtime_scenario_comparison"]["lead_scenario_id"]
    )


def test_workspace_endpoint_surfaces_partial_runtime_state_for_under_scoped_trip(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Chicago kickoff draft",
            "summary": "Primary region exists but runtime inputs are incomplete.",
            "mode": "business",
            "trip_frame": {
                "primary_regions": ["Chicago"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    response = client.get(f"/api/workspace/{trip_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["runtime_state"]["status"] == "partial"
    assert payload["inventory_summary"]["runtime_state"]["status"] == "partial"
    # No inventory, no scenario (issue 1827): a sparse trip used to be shown two saved
    # drafts with invented timings. Compare is empty and says why.
    assert payload["scenario_search"]["scenarios"] == []
    assert payload["runtime_scenario_comparison"]["scenarios"] == []

    comparison_response = client.get(f"/api/workspace/{trip_id}/scenarios/compare")

    assert comparison_response.status_code == 200
    comparison_payload = comparison_response.json()
    assert comparison_payload["scenarios"] == []
    assert comparison_payload["lead_scenario_id"] is None
    assert "nothing to compare" in comparison_payload["summary"]


def test_workspace_endpoint_returns_coherent_partial_response_when_trip_dates_are_missing(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Dates missing draft",
            "summary": "Verify degraded runtime behavior when persisted trip dates are absent.",
            "mode": "business",
            "trip_frame": {
                "primary_regions": ["Chicago"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    response = client.get(f"/api/workspace/{trip_id}")
    assert response.status_code == 200
    payload = response.json()

    inventory_summary = payload["inventory_summary"]
    runtime_state = inventory_summary["runtime_state"]
    assert runtime_state["status"] == "partial"
    assert isinstance(runtime_state.get("issues"), list)
    assert runtime_state["issues"]
    assert any(issue["reason"] == "missing_dates" for issue in runtime_state["issues"])

    assert inventory_summary["bundle_count"] == 0
    assert inventory_summary["bundles"] == []
    # No inventory, no scenario (issue 1827): a sparse trip used to be shown two saved
    # drafts with invented timings. Compare is empty and says why.
    assert payload["scenario_search"]["scenarios"] == []
    assert payload["runtime_scenario_comparison"]["scenarios"] == []
    assert payload["runtime_scenario_comparison"]["lead_scenario_id"] is None
    _assert_payload_avoids_fixture_or_default_inventory_data(payload)


def test_workspace_endpoint_returns_coherent_partial_response_when_destination_and_dates_are_missing(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Destination and dates missing draft",
            "summary": "Verify degraded runtime behavior when destination and trip dates are absent.",
            "mode": "leisure",
            "trip_frame": {},
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    response = client.get(f"/api/workspace/{trip_id}")
    assert response.status_code == 200
    payload = response.json()

    inventory_summary = payload["inventory_summary"]
    runtime_state = inventory_summary["runtime_state"]
    assert runtime_state["status"] == "empty"
    assert isinstance(runtime_state.get("issues"), list)
    assert runtime_state["issues"]
    reasons = {issue["reason"] for issue in runtime_state["issues"]}
    assert {"missing_destination", "missing_dates"}.issubset(reasons)

    assert inventory_summary["bundle_count"] == 0
    assert inventory_summary["bundles"] == []
    # No inventory, no scenario (issue 1827): a sparse trip used to be shown two saved
    # drafts with invented timings. Compare is empty and says why.
    assert payload["scenario_search"]["scenarios"] == []
    assert payload["runtime_scenario_comparison"]["scenarios"] == []
    assert payload["runtime_scenario_comparison"]["lead_scenario_id"] is None
    _assert_payload_avoids_fixture_or_default_inventory_data(payload)


@pytest.mark.parametrize(
    ("title", "trip_frame", "expected_issue_codes", "expected_reasons"),
    [
        (
            "Missing destination draft",
            {
                "start_date": "2026-09-05",
                "end_date": "2026-09-08",
                "duration_days": 4,
            },
            {"missing_inventory_primary_regions"},
            {"missing_destination"},
        ),
        (
            "Missing dates draft",
            {
                "primary_regions": ["Lisbon"],
            },
            {"missing_inventory_trip_duration"},
            {"missing_dates"},
        ),
        (
            "Missing destination and dates draft",
            {},
            {"missing_inventory_primary_regions", "missing_inventory_trip_duration"},
            {"missing_destination", "missing_dates"},
        ),
    ],
)
def test_workspace_endpoint_returns_coherent_partial_response_for_missing_trip_inputs(
    client: TestClient,
    title: str,
    trip_frame: dict[str, Any],
    expected_issue_codes: set[str],
    expected_reasons: set[str],
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": title,
            "summary": "Verify degraded persisted-trip runtime behavior when required inputs are missing.",
            "mode": "leisure",
            "trip_frame": trip_frame,
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    response = client.get(f"/api/workspace/{trip_id}")
    assert response.status_code == 200
    payload = response.json()

    inventory_summary = payload["inventory_summary"]
    runtime_state = inventory_summary["runtime_state"]
    assert isinstance(runtime_state.get("issues"), list)
    assert runtime_state["issues"]

    issue_codes = {issue["code"] for issue in runtime_state["issues"]}
    issue_reasons = {issue["reason"] for issue in runtime_state["issues"]}
    assert expected_issue_codes.issubset(issue_codes)
    assert expected_reasons.issubset(issue_reasons)

    assert inventory_summary["bundle_count"] == 0
    assert inventory_summary["bundles"] == []
    # No inventory, no scenario (issue 1827): a sparse trip used to be shown two saved
    # drafts with invented timings. Compare is empty and says why.
    assert payload["scenario_search"]["scenarios"] == []
    assert payload["runtime_scenario_comparison"]["scenarios"] == []
    assert payload["runtime_scenario_comparison"]["lead_scenario_id"] is None
    _assert_payload_avoids_fixture_or_default_inventory_data(payload)


def test_workspace_endpoint_treats_whitespace_only_primary_regions_as_missing(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Whitespace regions",
            "summary": "Whitespace-only regions should not unlock runtime inventory.",
            "mode": "business",
            "trip_frame": {
                "duration_days": 3,
                "primary_regions": [" ", ""],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    payload = client.get(f"/api/workspace/{trip_id}").json()

    assert payload["runtime_state"]["status"] == "empty"
    assert payload["inventory_summary"]["runtime_state"]["status"] == "empty"
    assert any(
        "add at least one destination" in note.lower()
        for note in payload["inventory_summary"]["notes"]
    )


def test_workspace_endpoint_surfaces_persisted_policy_readiness_for_business_trip(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Supply stable inventory at the adapter boundary; the policy import, persistence,
    # objective derivation and ranking remain real throughout both HTTP reads.
    bundles = workspace_service.assemble_inventory_bundles_for_trip(
        trip_id="trip-business-client-summit", trip_mode="business"
    )
    for bundle in bundles:
        for transport in bundle.transport_options:
            transport.booking_terms.comparable_reference_ids = [
                f"cmp-{index}" for index in range(10)
            ]
    monkeypatch.setattr(
        workspace_service,
        "_build_workspace_inventory_inputs",
        lambda record: (bundles, workspace_service.build_inventory_summary_payload(bundles)),
    )
    created = client.post(
        "/api/trips",
        json={
            "title": "Policy-backed workspace",
            "summary": "Business workspace should load stored policy posture.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
            },
        },
    )
    trip_id = created.json()["trip"]["trip_id"]
    fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "integrations"
            / "tpp"
            / "policy"
            / "standard_policy_sync.json"
        ).read_text(encoding="utf-8")
    )
    baseline_response = client.get(f"/api/workspace/{trip_id}")
    assert baseline_response.status_code == 200
    baseline_scenarios = baseline_response.json()["scenario_search"]["scenarios"]
    assert baseline_scenarios
    fixture["response"]["result_payload"]["organization_context"]["comparable_requirements"] = {
        "airfare": 100,
        "lodging": 100,
    }
    imported = client.put(
        f"/api/workspace/{trip_id}/policy",
        json={
            "request": fixture["request"],
            "response": fixture["response"],
            "notes": ["Policy-backed workspace test import."],
        },
    )
    assert imported.status_code == 200

    response = client.get(f"/api/workspace/{trip_id}")

    assert response.status_code == 200
    payload = response.json()
    reranked_scenarios = payload["scenario_search"]["scenarios"]
    assert reranked_scenarios
    assert max(item["score"] for item in reranked_scenarios) < max(
        item["score"] for item in baseline_scenarios
    )
    comparison_response = client.get(f"/api/workspace/{trip_id}/scenarios/compare")
    assert comparison_response.status_code == 200
    assert [row["metrics"]["score"] for row in comparison_response.json()["scenarios"]] == [
        item["score"] for item in reranked_scenarios
    ]
    assert "policy_id" not in payload["policy_state"]
    assert payload["policy_state"]["constraint_set"]["required_booking_channels"] == [
        "Navan",
        "Concur",
    ]
    assert payload["planner_panel_state"]["policy_evaluation"]["notes"]
    assert "status" not in payload["planner_panel_state"]["policy_evaluation"]
    assert payload["planner_panel_state"]["outputs"][-1]["title"] == "Approval readiness loaded"
    assert payload["planner_panel_state"]["next_step_actions"][0]["target_section"] == "approval"
    assert "Navan" in payload["planner_panel_state"]["policy_evaluation"]["notes"][-2]
    assert payload["view_model"]["policy_presentation"]["active_policy_state"] is True

    debug_response = client.get(f"/api/workspace/{trip_id}?debug=true")
    assert debug_response.status_code == 200
    debug_payload = debug_response.json()
    assert debug_payload["policy_state"]["policy_id"] == "policy-standard-2026-02"
    assert (
        debug_payload["planner_panel_state"]["proposal"]["constraint_set_id"]
        == "policy-standard-2026-02"
    )


def test_business_ranking_receives_saved_policy_constraint_set(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundles = workspace_service.assemble_inventory_bundles_for_trip(
        trip_id="trip-business-client-summit", trip_mode="business"
    )
    for bundle in bundles:
        for transport in bundle.transport_options:
            transport.booking_terms.comparable_reference_ids = [
                f"cmp-{index}" for index in range(10)
            ]
    monkeypatch.setattr(
        workspace_service,
        "_build_workspace_inventory_inputs",
        lambda record: (bundles, workspace_service.build_inventory_summary_payload(bundles)),
    )
    captured_derive: list[Any] = []
    captured_rank: list[Any] = []
    original_derive = scenarios_service.derive_business_planning_objectives
    original_rank = scenarios_service.BusinessRankingEngine.rank_bundles

    def capture_derive(*args: Any, **kwargs: Any) -> Any:
        captured_derive.append(kwargs.get("constraint_set"))
        return original_derive(*args, **kwargs)

    def capture_rank(self: Any, *args: Any, **kwargs: Any) -> Any:
        captured_rank.append(kwargs.get("constraint_set"))
        return original_rank(self, *args, **kwargs)

    monkeypatch.setattr(scenarios_service, "derive_business_planning_objectives", capture_derive)
    monkeypatch.setattr(scenarios_service.BusinessRankingEngine, "rank_bundles", capture_rank)

    created = client.post(
        "/api/trips",
        json={
            "title": "Constraint set wiring",
            "summary": "Ranking must see saved policy constraints.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
            },
        },
    )
    trip_id = created.json()["trip"]["trip_id"]
    fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "integrations"
            / "tpp"
            / "policy"
            / "standard_policy_sync.json"
        ).read_text(encoding="utf-8")
    )
    fixture["response"]["result_payload"]["organization_context"]["comparable_requirements"] = {
        "airfare": 100,
        "lodging": 100,
    }
    freshness = fixture["response"]["result_payload"]["freshness"]
    freshness.update(
        {
            "captured_at": "2026-12-01T12:00:00Z",
            "fresh_until": "2027-12-01T12:00:00Z",
            "status": "current",
            "invalidated_at": None,
        }
    )
    imported = client.put(
        f"/api/workspace/{trip_id}/policy",
        json={
            "request": fixture["request"],
            "response": fixture["response"],
            "notes": ["Constraint set wiring test import."],
        },
    )
    assert imported.status_code == 200

    captured_derive.clear()
    captured_rank.clear()
    workspace_response = client.get(f"/api/workspace/{trip_id}")
    assert workspace_response.status_code == 200
    assert captured_derive and captured_derive[-1] is not None
    assert captured_rank and captured_rank[-1] is not None
    assert captured_derive[-1] is captured_rank[-1]
    assert captured_derive[-1].policy_id == "policy-standard-2026-02"
    assert captured_rank[-1].required_booking_channels == ["Navan", "Concur"]

    captured_derive.clear()
    captured_rank.clear()
    compare_response = client.get(f"/api/workspace/{trip_id}/scenarios/compare")
    assert compare_response.status_code == 200
    assert captured_derive and captured_derive[-1] is not None
    assert captured_rank and captured_rank[-1] is not None
    assert captured_derive[-1] is captured_rank[-1]
    assert captured_derive[-1].policy_id == captured_rank[-1].policy_id == "policy-standard-2026-02"
    assert captured_derive[-1].required_booking_channels == ["Navan", "Concur"]
    workspace_scores = [
        item["score"] for item in workspace_response.json()["scenario_search"]["scenarios"]
    ]
    compare_scores = [row["metrics"]["score"] for row in compare_response.json()["scenarios"]]
    assert compare_scores == workspace_scores


@pytest.mark.parametrize(
    "policy_rejection_case",
    ["missing", "invalid", "expired", "invalidated"],
)
def test_business_ranking_omits_constraint_set_for_rejected_policy_states(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    policy_rejection_case: str,
) -> None:
    bundles = workspace_service.assemble_inventory_bundles_for_trip(
        trip_id="trip-business-client-summit", trip_mode="business"
    )
    for bundle in bundles:
        for transport in bundle.transport_options:
            transport.booking_terms.comparable_reference_ids = [
                f"cmp-{index}" for index in range(10)
            ]
    monkeypatch.setattr(
        workspace_service,
        "_build_workspace_inventory_inputs",
        lambda record: (bundles, workspace_service.build_inventory_summary_payload(bundles)),
    )
    captured_derive: list[Any] = []
    captured_rank: list[Any] = []
    original_derive = scenarios_service.derive_business_planning_objectives
    original_rank = scenarios_service.BusinessRankingEngine.rank_bundles

    def capture_derive(*args: Any, **kwargs: Any) -> Any:
        captured_derive.append(kwargs.get("constraint_set"))
        return original_derive(*args, **kwargs)

    def capture_rank(self: Any, *args: Any, **kwargs: Any) -> Any:
        captured_rank.append(kwargs.get("constraint_set"))
        return original_rank(self, *args, **kwargs)

    monkeypatch.setattr(scenarios_service, "derive_business_planning_objectives", capture_derive)
    monkeypatch.setattr(scenarios_service.BusinessRankingEngine, "rank_bundles", capture_rank)

    created = client.post(
        "/api/trips",
        json={
            "title": "Rejected policy constraint wiring",
            "summary": "Ranking must not see constraints for rejected policy states.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
            },
        },
    )
    trip_id = created.json()["trip"]["trip_id"]

    if policy_rejection_case == "missing":
        pass
    elif policy_rejection_case == "invalid":
        fixture = json.loads(
            (
                Path(__file__).resolve().parents[1]
                / "fixtures"
                / "integrations"
                / "tpp"
                / "policy"
                / "standard_policy_sync.json"
            ).read_text(encoding="utf-8")
        )
        fixture["response"]["result_payload"]["organization_context"]["comparable_requirements"] = {
            "airfare": 100,
            "lodging": 100,
        }
        assert (
            client.put(
                f"/api/workspace/{trip_id}/policy",
                json={
                    "request": fixture["request"],
                    "response": fixture["response"],
                    "notes": ["Invalid policy constraint regression."],
                },
            ).status_code
            == 200
        )
        with get_session_factory()() as db_session:
            state = db_session.get(PersistedPolicyState, f"policy-state:{trip_id}")
            assert state is not None
            state.organization_context = {
                **state.organization_context,
                "comparable_requirements": {"airfare": True},
            }
            db_session.commit()
        policy_read = client.get(f"/api/workspace/{trip_id}/policy")
        assert policy_read.status_code == 200
        assert policy_read.json()["summary"]["status"] == "policy_state_invalid"
    elif policy_rejection_case == "expired":
        clock = [datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)]
        monkeypatch.setattr(policy_service, "_current_utc_time", lambda: clock[0])
        fixture = json.loads(
            (
                Path(__file__).resolve().parents[1]
                / "fixtures"
                / "integrations"
                / "tpp"
                / "policy"
                / "standard_policy_sync.json"
            ).read_text(encoding="utf-8")
        )
        fixture["response"]["result_payload"]["organization_context"]["comparable_requirements"] = {
            "airfare": 100,
            "lodging": 100,
        }
        freshness = fixture["response"]["result_payload"]["freshness"]
        freshness.update(
            {
                "captured_at": "2026-12-01T12:00:00Z",
                "fresh_until": "2026-12-02T12:00:00Z",
                "status": "current",
                "invalidated_at": None,
            }
        )
        assert (
            client.put(
                f"/api/workspace/{trip_id}/policy",
                json={
                    "request": fixture["request"],
                    "response": fixture["response"],
                    "notes": ["Expired policy constraint regression."],
                },
            ).status_code
            == 200
        )
        clock[0] = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)
        policy_read = client.get(f"/api/workspace/{trip_id}/policy")
        assert policy_read.status_code == 200
        assert policy_read.json()["summary"]["is_stale"] is True
    else:
        fixture = json.loads(
            (
                Path(__file__).resolve().parents[1]
                / "fixtures"
                / "integrations"
                / "tpp"
                / "policy"
                / "invalidated_policy_sync.json"
            ).read_text(encoding="utf-8")
        )
        fixture["response"]["result_payload"]["organization_context"]["comparable_requirements"] = {
            "airfare": 100,
            "lodging": 100,
        }
        assert (
            client.put(
                f"/api/workspace/{trip_id}/policy",
                json={
                    "request": fixture["request"],
                    "response": fixture["response"],
                    "notes": ["Invalidated policy constraint regression."],
                },
            ).status_code
            == 200
        )
        policy_read = client.get(f"/api/workspace/{trip_id}/policy")
        assert policy_read.status_code == 200
        assert policy_read.json()["policy_state"]["freshness"]["status"] == "invalidated"

    captured_derive.clear()
    captured_rank.clear()
    workspace_response = client.get(f"/api/workspace/{trip_id}")
    assert workspace_response.status_code == 200
    workspace_payload = workspace_response.json()
    assert captured_derive and captured_derive[-1] is None
    assert captured_rank and captured_rank[-1] is None

    captured_derive.clear()
    captured_rank.clear()
    compare_response = client.get(f"/api/workspace/{trip_id}/scenarios/compare")
    assert compare_response.status_code == 200
    assert captured_derive and captured_derive[-1] is None
    assert captured_rank and captured_rank[-1] is None

    if policy_rejection_case == "missing":
        policy_detail = client.get(f"/api/workspace/{trip_id}/policy").json()
        assert policy_detail["policy_evaluation"] is None
        assert policy_detail["summary"]["status"] == "missing"

    if policy_rejection_case in {"invalid", "expired"}:
        panel = workspace_payload["planner_panel_state"]
        policy_evaluation = panel["policy_evaluation"]
        assert policy_evaluation is not None
        assert policy_evaluation["notes"]
        policy_detail = client.get(f"/api/workspace/{trip_id}/policy").json()
        assert policy_detail["policy_evaluation"]["status"] != "compliant"


def _policy_import_fixture_with_channels(required_channels: list[str]) -> dict[str, Any]:
    fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "integrations"
            / "tpp"
            / "policy"
            / "standard_policy_sync.json"
        ).read_text(encoding="utf-8")
    )
    fixture["response"]["result_payload"]["organization_context"]["comparable_requirements"] = {
        "airfare": 100,
        "lodging": 100,
    }
    fixture["response"]["result_payload"]["constraint_set"][
        "required_booking_channels"
    ] = required_channels
    freshness = fixture["response"]["result_payload"]["freshness"]
    freshness.update(
        {
            "captured_at": "2026-12-01T12:00:00Z",
            "fresh_until": "2027-12-01T12:00:00Z",
            "status": "current",
            "invalidated_at": None,
        }
    )
    return fixture


def _business_inventory_with_navan_channel() -> list[InventoryBundle]:
    bundles = workspace_service.assemble_inventory_bundles_for_trip(
        trip_id="trip-business-client-summit", trip_mode="business"
    )
    for bundle in bundles:
        for transport in bundle.transport_options:
            transport.booking_terms.booking_channel = "Navan"
            transport.booking_terms.approved_channels = ["Navan"]
            transport.policy_summary.approved_booking_channel = False
            transport.booking_terms.comparable_reference_ids = [
                f"cmp-{index}" for index in range(10)
            ]
    return bundles


def _aligned_workspace_compare_scores(
    workspace_payload: dict[str, Any],
    compare_payload: dict[str, Any],
) -> dict[str, float]:
    workspace_scores = {
        item["scenario_id"]: item["score"]
        for item in workspace_payload["scenario_search"]["scenarios"]
    }
    compare_scores = {
        row["scenario_id"]: row["metrics"]["score"] for row in compare_payload["scenarios"]
    }
    assert workspace_scores.keys() == compare_scores.keys()
    assert workspace_scores == compare_scores
    return workspace_scores


def test_required_booking_channel_change_updates_scores_on_both_surfaces(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundles = _business_inventory_with_navan_channel()
    monkeypatch.setattr(
        workspace_service,
        "_build_workspace_inventory_inputs",
        lambda record: (bundles, workspace_service.build_inventory_summary_payload(bundles)),
    )
    created = client.post(
        "/api/trips",
        json={
            "title": "Channel-sensitive ranking",
            "summary": "Required channels should move bundle scores.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
            },
        },
    )
    trip_id = created.json()["trip"]["trip_id"]
    navan_fixture = _policy_import_fixture_with_channels(["Navan"])
    concur_fixture = _policy_import_fixture_with_channels(["Concur"])
    assert (
        client.put(
            f"/api/workspace/{trip_id}/policy",
            json={
                "request": navan_fixture["request"],
                "response": navan_fixture["response"],
                "notes": ["Navan-only channel policy."],
            },
        ).status_code
        == 200
    )
    workspace_navan = client.get(f"/api/workspace/{trip_id}").json()
    compare_navan = client.get(f"/api/workspace/{trip_id}/scenarios/compare").json()
    navan_by_scenario = _aligned_workspace_compare_scores(workspace_navan, compare_navan)

    assert (
        client.put(
            f"/api/workspace/{trip_id}/policy",
            json={
                "request": concur_fixture["request"],
                "response": concur_fixture["response"],
                "notes": ["Concur-only channel policy."],
            },
        ).status_code
        == 200
    )
    workspace_concur = client.get(f"/api/workspace/{trip_id}").json()
    compare_concur = client.get(f"/api/workspace/{trip_id}/scenarios/compare").json()
    concur_by_scenario = _aligned_workspace_compare_scores(workspace_concur, compare_concur)
    assert navan_by_scenario != concur_by_scenario
    changed_scenarios = [
        scenario_id
        for scenario_id in navan_by_scenario
        if navan_by_scenario[scenario_id] != concur_by_scenario[scenario_id]
    ]
    assert changed_scenarios
    assert all(
        navan_by_scenario[scenario_id] > concur_by_scenario[scenario_id]
        for scenario_id in changed_scenarios
    )


def test_workspace_endpoint_handles_null_constraint_set_for_business_policy_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRIP_PLANNER_DATABASE_URL", f"sqlite:///{tmp_path / 'workspace.db'}")
    reset_database_state()
    ensure_database_ready()

    with get_session_factory()() as db_session:
        account = create_account(
            db_session,
            email="workspace-null-constraint@example.com",
            password="password123",
            display_name="Workspace Owner",
        )
        user = AuthenticatedUser(
            user_id=account.user_id,
            email=account.email,
            display_name=account.display_name,
        )
        trip = create_trip(
            db_session,
            user=user,
            title="Null constraint set workspace",
            summary="Business workspace should tolerate null policy constraint_set payloads.",
            mode="business",
            start_date="2026-05-12",
            end_date="2026-05-15",
            duration_days=4,
            primary_regions=["Chicago"],
            traveler_kind="team",
            traveler_count=3,
            traveler_notes="Business travel",
        )
        trip_id = trip["trip_id"]
        trip_record = db_session.scalar(
            select(PersistedTrip).where(PersistedTrip.trip_id == trip_id)
        )
        assert trip_record is not None
        db_session.add(
            PersistedPolicyState(
                policy_state_id=f"policy-state:{trip_id}:null-constraint-set",
                trip_id=trip_id,
                user_id=trip_record.user_id,
                owner_profile_id=trip_record.business_profile_id or f"profile:{trip_id}:business",
                source_kind="tpp_sync",
                source_request_id=f"request:{trip_id}",
                source_correlation_id=f"correlation:{trip_id}",
                policy_id="policy-standard-2026-02",
                organization_id="org-enterprise",
                policy_version="2026-02",
                sync_status="current",
                imported_at="2026-05-01T00:00:00Z",
                constraint_set=None,
                organization_context=None,
                freshness=None,
                raw_payload=None,
                tags=[],
                notes=["Inserted by regression test."],
            )
        )
        db_session.commit()
        payload = get_workspace_payload(db_session, user=user, trip_id=trip_id)

    assert payload is not None
    runtime_scenarios = payload["runtime_scenario_comparison"]["scenarios"]
    assert runtime_scenarios
    assert runtime_scenarios[0]["scenario_id"]
    assert runtime_scenarios[0]["metrics"]["score"] is not None
    assert payload["policy_state"]["constraint_set"]["policy_id"] == "policy-standard-2026-02"
    assert payload["policy_state"]["constraint_set"]["required_booking_channels"] == []

    reset_database_state()


def test_workspace_endpoint_surfaces_user_visible_planner_memory(client: TestClient) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Planner memory workspace",
            "summary": "Surface summarized memory in the workspace.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-07-01",
                "end_date": "2026-07-04",
                "duration_days": 4,
                "primary_regions": ["Kyoto"],
            },
        },
    )
    trip_id = created.json()["trip"]["trip_id"]

    planner_turn = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Keep the Kyoto baseline and remember that recovery time matters."},
    )
    assert planner_turn.status_code == 200

    response = client.get(f"/api/workspace/{trip_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["planner_memory"]["current_checkpoint_id"].startswith("planner-chk:")
    assert payload["planner_memory"]["artifacts"][0]["title"] == "Planner checkpoint 1"
    assert "Traveler focus:" in payload["planner_memory"]["artifacts"][0]["detail"]


def test_workspace_endpoint_prefers_persisted_proposal_lifecycle_for_business_trip(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Proposal lifecycle workspace",
            "summary": "Business workspace should load persisted proposal state.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
            },
        },
    )
    trip_id = created.json()["trip"]["trip_id"]
    submission_fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "integrations"
            / "tpp"
            / "proposal_submit_deferred.json"
        ).read_text(encoding="utf-8")
    )
    submission_fixture["request"]["trip_id"] = trip_id
    submission_fixture["request"]["proposal_id"] = f"proposal:{trip_id}"
    submission_fixture["request"]["payload"]["proposal_ref"] = f"proposal:{trip_id}"
    evaluation_fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "integrations"
            / "tpp"
            / "results"
            / "approved_evaluation.json"
        ).read_text(encoding="utf-8")
    )
    evaluation_fixture["request"]["trip_id"] = trip_id
    evaluation_fixture["request"]["proposal_id"] = f"proposal:{trip_id}"
    evaluation_fixture["response"]["result_payload"]["trip_id"] = trip_id
    evaluation_fixture["response"]["result_payload"]["proposal_id"] = f"proposal:{trip_id}"
    evaluation_fixture["response"]["result_payload"]["evaluation_result"][
        "proposal_id"
    ] = f"proposal:{trip_id}"
    proposal_payload = {
        "proposal_id": f"proposal:{trip_id}",
        "trip_id": trip_id,
        "mode": "business",
        "traveler_context": {
            "employee_type": "employee",
            "traveler_experience": "frequent",
            "home_airport": "ORD",
            "loyalty_programs": ["United"],
            "mobility_or_access_needs": [],
        },
        "selected_options": [
            {
                "category": "airfare",
                "option_id": "flight-1",
                "label": "United 123",
                "vendor": "United",
                "booking_channel": "Navan",
                "estimated_cost": {
                    "currency": "USD",
                    "typical_amount": 620.0,
                    "min_amount": 620.0,
                    "max_amount": 620.0,
                },
                "justification_refs": ["fare-policy"],
            }
        ],
        "cost_summary": {
            "currency": "USD",
            "total_estimated_cost": 620.0,
            "category_estimates": {"airfare": 620.0},
            "notes": ["Costs include taxes."],
        },
        "comparables": [
            {
                "category": "airfare",
                "label": "Flexible fare",
                "vendor": "United",
                "booking_channel": "Concur",
                "estimated_cost": {
                    "currency": "USD",
                    "typical_amount": 710.0,
                    "min_amount": 710.0,
                    "max_amount": 710.0,
                },
                "notes": ["Refundable alternative."],
            }
        ],
        "approval_notes": ["Manager review required before booking."],
        "constraint_set_id": "policy-standard-2026-02",
    }

    submitted = client.put(
        f"/api/workspace/{trip_id}/proposal",
        json={
            "proposal": proposal_payload,
            "request": submission_fixture["request"],
            "response": submission_fixture["response"],
            "proposal_version": "proposal-v3",
            "scenario_id": "scenario-a",
        },
    )
    assert submitted.status_code == 200
    evaluated = client.put(
        f"/api/workspace/{trip_id}/proposal/evaluation",
        json={
            "request": evaluation_fixture["request"],
            "response": evaluation_fixture["response"],
            "proposal_version": "proposal-v3",
            "scenario_id": "scenario-a",
        },
    )
    assert evaluated.status_code == 200

    response = client.get(f"/api/workspace/{trip_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["proposal_state"]["summary"]["approval_ready"] is True
    assert "proposal_id" not in payload["planner_panel_state"]["proposal"]
    assert "evaluation_id" not in payload["planner_panel_state"]["policy_evaluation"]
    assert payload["planner_panel_state"]["policy_evaluation"]["notes"]
    titles = [item["title"] for item in payload["planner_panel_state"]["outputs"]]
    assert "Approval packet loaded" in titles
    assert "Approval-ready proposal" in titles
    assert payload["proposal_state"]["follow_up"]["status"] == "resolved"

    debug_response = client.get(f"/api/workspace/{trip_id}?debug=true")
    assert debug_response.status_code == 200
    debug_payload = debug_response.json()
    assert debug_payload["planner_panel_state"]["proposal"]["proposal_id"] == f"proposal:{trip_id}"
    assert (
        debug_payload["planner_panel_state"]["policy_evaluation"]["evaluation_id"]
        == "eval-approved-001"
    )


def test_workspace_endpoint_does_not_mix_policy_preview_with_pending_proposal_state(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Pending proposal workspace",
            "summary": "Workspace should not mix policy preview artifacts with persisted proposals.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
            },
        },
    )
    trip_id = created.json()["trip"]["trip_id"]

    policy_fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "integrations"
            / "tpp"
            / "policy"
            / "standard_policy_sync.json"
        ).read_text(encoding="utf-8")
    )
    imported = client.put(
        f"/api/workspace/{trip_id}/policy",
        json={
            "request": policy_fixture["request"],
            "response": policy_fixture["response"],
            "notes": ["Policy-backed workspace test import."],
        },
    )
    assert imported.status_code == 200

    submission_fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "integrations"
            / "tpp"
            / "proposal_submit_deferred.json"
        ).read_text(encoding="utf-8")
    )
    submission_fixture["request"]["trip_id"] = trip_id
    submission_fixture["request"]["proposal_id"] = f"proposal:{trip_id}"
    submission_fixture["request"]["payload"]["proposal_ref"] = f"proposal:{trip_id}"
    proposal_payload = {
        "proposal_id": f"proposal:{trip_id}",
        "trip_id": trip_id,
        "mode": "business",
        "traveler_context": {
            "employee_type": "employee",
            "traveler_experience": "frequent",
            "home_airport": "ORD",
            "loyalty_programs": ["United"],
            "mobility_or_access_needs": [],
        },
        "selected_options": [
            {
                "category": "airfare",
                "option_id": "flight-1",
                "label": "United 123",
                "vendor": "United",
                "booking_channel": "Navan",
                "estimated_cost": {
                    "currency": "USD",
                    "typical_amount": 620.0,
                    "min_amount": 620.0,
                    "max_amount": 620.0,
                },
                "justification_refs": ["fare-policy"],
            }
        ],
        "cost_summary": {
            "currency": "USD",
            "total_estimated_cost": 620.0,
            "category_estimates": {"airfare": 620.0},
            "notes": ["Costs include taxes."],
        },
        "comparables": [],
        "approval_notes": ["Manager review required before booking."],
        "constraint_set_id": "policy-standard-2026-02",
    }

    submitted = client.put(
        f"/api/workspace/{trip_id}/proposal",
        json={
            "proposal": proposal_payload,
            "request": submission_fixture["request"],
            "response": submission_fixture["response"],
            "proposal_version": "proposal-v3",
            "scenario_id": "scenario-a",
        },
    )
    assert submitted.status_code == 200

    response = client.get(f"/api/workspace/{trip_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["planner_panel_state"]["proposal"] is not None
    assert "proposal_id" not in payload["planner_panel_state"]["proposal"]
    assert payload["planner_panel_state"]["policy_evaluation"] is None
    assert "Approval readiness loaded" not in [
        item["title"] for item in payload["planner_panel_state"]["outputs"]
    ]


def test_workspace_endpoint_surfaces_reoptimization_follow_up_for_non_compliant_results(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Non-compliant workspace",
            "summary": "Workspace should expose the next follow-up action.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
            },
        },
    )
    trip_id = created.json()["trip"]["trip_id"]
    submission_fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "integrations"
            / "tpp"
            / "proposal_submit_deferred.json"
        ).read_text(encoding="utf-8")
    )
    submission_fixture["request"]["trip_id"] = trip_id
    submission_fixture["request"]["proposal_id"] = f"proposal:{trip_id}"
    submission_fixture["request"]["payload"]["proposal_ref"] = f"proposal:{trip_id}"
    evaluation_fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "integrations"
            / "tpp"
            / "results"
            / "non_compliant_evaluation.json"
        ).read_text(encoding="utf-8")
    )
    evaluation_fixture["request"]["trip_id"] = trip_id
    evaluation_fixture["request"]["proposal_id"] = f"proposal:{trip_id}"
    evaluation_fixture["response"]["result_payload"]["trip_id"] = trip_id
    evaluation_fixture["response"]["result_payload"]["proposal_id"] = f"proposal:{trip_id}"
    evaluation_fixture["response"]["result_payload"]["evaluation_result"][
        "proposal_id"
    ] = f"proposal:{trip_id}"
    proposal_payload = {
        "proposal_id": f"proposal:{trip_id}",
        "trip_id": trip_id,
        "mode": "business",
        "traveler_context": {
            "employee_type": "employee",
            "traveler_experience": "frequent",
            "home_airport": "ORD",
            "loyalty_programs": ["United"],
            "mobility_or_access_needs": [],
        },
        "selected_options": [
            {
                "category": "airfare",
                "option_id": "flight-1",
                "label": "United 123",
                "vendor": "United",
                "booking_channel": "Navan",
                "estimated_cost": {
                    "currency": "USD",
                    "typical_amount": 620.0,
                    "min_amount": 620.0,
                    "max_amount": 620.0,
                },
                "justification_refs": ["fare-policy"],
            }
        ],
        "cost_summary": {
            "currency": "USD",
            "total_estimated_cost": 620.0,
            "category_estimates": {"airfare": 620.0},
            "notes": ["Costs include taxes."],
        },
        "comparables": [
            {
                "category": "lodging",
                "label": "Downtown compliant hotel",
                "vendor": "Hilton",
                "booking_channel": "Navan",
                "estimated_cost": {
                    "currency": "USD",
                    "typical_amount": 245.0,
                    "min_amount": 245.0,
                    "max_amount": 245.0,
                },
                "notes": ["Compliant alternative for resubmission."],
            }
        ],
        "approval_notes": ["Manager review required before booking."],
        "constraint_set_id": "policy-standard-2026-02",
    }

    client.put(
        f"/api/workspace/{trip_id}/proposal",
        json={
            "proposal": proposal_payload,
            "request": submission_fixture["request"],
            "response": submission_fixture["response"],
            "proposal_version": "proposal-v3",
            "scenario_id": "scenario-a",
        },
    )
    client.put(
        f"/api/workspace/{trip_id}/proposal/evaluation",
        json={
            "request": evaluation_fixture["request"],
            "response": evaluation_fixture["response"],
            "proposal_version": "proposal-v3",
            "scenario_id": "scenario-a",
        },
    )

    response = client.get(f"/api/workspace/{trip_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["proposal_state"]["follow_up"]["status"] == "no_scenario_lineage"
    assert (
        payload["planner_panel_state"]["next_step_actions"][0]["action_kind"]
        == "materialize_scenario"
    )
    assert (
        payload["planner_panel_state"]["outputs"][-1]["title"]
        == "Plan a scenario before reoptimization"
    )


def test_workspace_endpoint_surfaces_exception_follow_up_for_live_policy_results(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Exception workflow workspace",
            "summary": "Workspace should expose the exception-oriented follow-up lane.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
            },
        },
    )
    trip_id = created.json()["trip"]["trip_id"]
    submission_fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "integrations"
            / "tpp"
            / "proposal_submit_deferred.json"
        ).read_text(encoding="utf-8")
    )
    submission_fixture["request"]["trip_id"] = trip_id
    submission_fixture["request"]["proposal_id"] = f"proposal:{trip_id}"
    submission_fixture["request"]["payload"]["proposal_ref"] = f"proposal:{trip_id}"
    evaluation_fixture: dict[str, Any] = {
        "request": {
            "operation": "fetch_evaluation_result",
            "request_id": "req-result-exception-required",
            "correlation_id": {
                "value": "corr-result-exception-required",
                "issued_by": "trip-planner",
            },
            "payload": {
                "execution_id": "exec-exception-001",
            },
            "transport_pattern": "async",
            "organization_id": "org-acme",
            "trip_id": "trip-100",
            "proposal_id": "proposal-123",
            "submitted_at": "2026-04-03T02:18:00Z",
        },
        "response": {
            "operation": "fetch_evaluation_result",
            "request_id": "req-result-exception-required",
            "correlation_id": {
                "value": "corr-result-exception-required",
                "issued_by": "trip-planner",
            },
            "transport_pattern": "async",
            "execution_status": {
                "state": "succeeded",
                "terminal": True,
                "summary": "Policy evaluation completed with an exception requirement",
                "external_status": "200 OK",
                "updated_at": "2026-04-03T02:18:08Z",
            },
            "result_payload": {
                "execution_id": "exec-exception-001",
                "trip_id": "trip-100",
                "proposal_id": "proposal-123",
                "proposal_version": "proposal-v3",
                "scenario_id": "scenario-a",
                "evaluation_result": {
                    "evaluation_id": "eval-exception-001",
                    "proposal_id": "proposal-123",
                    "status": "exception_required",
                    "approval_requirements": [
                        {
                            "role": "manager",
                            "reason": "Schedule exception requires manager approval.",
                            "mandatory": True,
                        }
                    ],
                    "failure_reasons": [
                        {
                            "code": "arrival_window_conflict",
                            "message": "The compliant itinerary misses the client workshop start time.",
                            "severity": "blocking",
                            "related_category": "flight",
                        }
                    ],
                    "preferred_alternatives": [],
                    "exception_guidance": [
                        "Attach the compliant comparable to the exception packet.",
                        "Explain why the earlier arrival is required for the client meeting.",
                    ],
                    "notes": ["Exception review is required before approval can continue."],
                    "compliance_score": 0.61,
                },
            },
            "received_at": "2026-04-03T02:18:08Z",
            "status_endpoint": "https://tpp.example.test/executions/exec-exception-001",
        },
    }
    evaluation_fixture["request"]["trip_id"] = trip_id
    evaluation_fixture["request"]["proposal_id"] = f"proposal:{trip_id}"
    evaluation_fixture["response"]["result_payload"]["trip_id"] = trip_id
    evaluation_fixture["response"]["result_payload"]["proposal_id"] = f"proposal:{trip_id}"
    evaluation_fixture["response"]["result_payload"]["evaluation_result"][
        "proposal_id"
    ] = f"proposal:{trip_id}"
    proposal_payload = {
        "proposal_id": f"proposal:{trip_id}",
        "trip_id": trip_id,
        "mode": "business",
        "traveler_context": {
            "employee_type": "employee",
            "traveler_experience": "frequent",
            "home_airport": "ORD",
            "loyalty_programs": ["United"],
            "mobility_or_access_needs": [],
        },
        "selected_options": [
            {
                "category": "airfare",
                "option_id": "flight-1",
                "label": "United 123",
                "vendor": "United",
                "booking_channel": "Navan",
                "estimated_cost": {
                    "currency": "USD",
                    "typical_amount": 620.0,
                    "min_amount": 620.0,
                    "max_amount": 620.0,
                },
                "justification_refs": ["schedule-policy"],
            }
        ],
        "cost_summary": {
            "currency": "USD",
            "total_estimated_cost": 620.0,
            "category_estimates": {"airfare": 620.0},
            "notes": ["Costs include taxes."],
        },
        "comparables": [
            {
                "category": "airfare",
                "label": "Compliant later departure",
                "vendor": "United",
                "booking_channel": "Navan",
                "estimated_cost": {
                    "currency": "USD",
                    "typical_amount": 610.0,
                    "min_amount": 610.0,
                    "max_amount": 610.0,
                },
                "notes": ["Compliant arrival misses the workshop setup window."],
            }
        ],
        "approval_notes": ["Schedule exception needs a manager decision before booking."],
        "constraint_set_id": "policy-standard-2026-02",
    }

    client.put(
        f"/api/workspace/{trip_id}/proposal",
        json={
            "proposal": proposal_payload,
            "request": submission_fixture["request"],
            "response": submission_fixture["response"],
            "proposal_version": "proposal-v3",
            "scenario_id": "scenario-a",
        },
    )
    client.put(
        f"/api/workspace/{trip_id}/proposal/evaluation",
        json={
            "request": evaluation_fixture["request"],
            "response": evaluation_fixture["response"],
            "proposal_version": "proposal-v3",
            "scenario_id": "scenario-a",
        },
    )

    response = client.get(f"/api/workspace/{trip_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["proposal_state"]["follow_up"]["status"] == "exception_required"
    assert (
        payload["planner_panel_state"]["next_step_actions"][0]["action_kind"] == "request_exception"
    )
    assert (
        payload["planner_panel_state"]["next_step_actions"][0]["label"]
        == "Prepare exception request"
    )
    assert payload["planner_panel_state"]["outputs"][-1]["title"] == "Exception path required"
    assert payload["planner_panel_state"]["outputs"][-1]["status"] == "caution"


@pytest.mark.parametrize(
    ("error_code", "expected_title"),
    [
        ("timeout", "Approval service request timed out"),
        ("breaker_open", "Approval service is temporarily unavailable"),
    ],
)
def test_workspace_endpoint_persists_transport_fallback_notice_for_live_submission_errors(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    error_code: str,
    expected_title: str,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Live transport fallback workspace",
            "summary": "Proposal submission should preserve stored-policy posture on transport failures.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
            },
        },
    )
    trip_id = created.json()["trip"]["trip_id"]
    save_current_policy(client, trip_id)
    submission_fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "integrations"
            / "tpp"
            / "proposal_submit_deferred.json"
        ).read_text(encoding="utf-8")
    )
    submission_fixture["request"]["trip_id"] = trip_id
    submission_fixture["request"]["proposal_id"] = f"proposal:{trip_id}"
    submission_fixture["request"]["payload"]["proposal_ref"] = f"proposal:{trip_id}"
    proposal_payload = {
        "proposal_id": f"proposal:{trip_id}",
        "trip_id": trip_id,
        "mode": "business",
        "traveler_context": {
            "employee_type": "employee",
            "traveler_experience": "frequent",
            "home_airport": "ORD",
            "loyalty_programs": ["United"],
            "mobility_or_access_needs": [],
        },
        "selected_options": [
            {
                "category": "airfare",
                "option_id": "flight-1",
                "label": "United 123",
                "vendor": "United",
                "booking_channel": "Navan",
                "estimated_cost": {
                    "currency": "USD",
                    "typical_amount": 620.0,
                    "min_amount": 620.0,
                    "max_amount": 620.0,
                },
                "justification_refs": ["fare-policy"],
            }
        ],
        "cost_summary": {
            "currency": "USD",
            "total_estimated_cost": 620.0,
            "category_estimates": {"airfare": 620.0},
            "notes": ["Costs include taxes."],
        },
        "comparables": [],
        "approval_notes": ["Manager review required before booking."],
        "constraint_set_id": "policy-standard-2026-02",
    }

    def _raise_live_transport_error(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise TPPTransportError(
            f"Simulated live transport failure: {error_code}",
            error_code=error_code,  # type: ignore[arg-type]
            status_code=503,
            retryable=True,
        )

    monkeypatch.setattr(
        proposal_service,
        "_resolve_submission_response",
        _raise_live_transport_error,
    )

    submitted = client.put(
        f"/api/workspace/{trip_id}/proposal",
        json={
            "proposal": proposal_payload,
            "request": submission_fixture["request"],
            "response": None,
            "proposal_version": "proposal-v3",
            "scenario_id": "scenario-a",
        },
    )
    assert submitted.status_code == 200
    submission_body = submitted.json()
    assert submission_body["proposal_state"]["summary"]["submission_error"]["code"] == error_code

    panel_state = workspace_service._build_planner_panel_state(
        trip={
            "trip_id": trip_id,
            "title": "Live transport fallback workspace",
            "mode": "business",
            "trip_frame": {"primary_regions": ["Chicago"]},
        },
        scenario_search={"scenarios": [], "explanation": [], "source_refs": []},
        session={"pending_decisions": [], "interaction_state": {}},
        saved_scenarios=[],
        activity_log=[],
        feasibility_summary={"assessment_count": 0, "assessments": []},
        policy_context=None,
        proposal_context={"proposal_state": submission_body["proposal_state"]},
    )
    panel_outputs = panel_state["outputs"]
    fallback_output = next(
        (
            output
            for output in panel_outputs
            if output["output_id"].endswith(":proposal-transport-fallback")
        ),
        None,
    )
    assert fallback_output is not None
    assert fallback_output["title"] == expected_title
    assert "latest saved approval information" in fallback_output["body"]
    assert fallback_output["highlights"][0] == "Saved approval information is still available."


def test_workspace_planner_decision_answer_persists_across_reload(client: TestClient) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Austin workshop",
            "summary": "Bootstrap the workspace flow.",
            "mode": "business",
            "trip_frame": {"duration_days": 2, "primary_regions": ["Austin"]},
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    initial = client.get(f"/api/workspace/{trip_id}")
    decision = initial.json()["session"]["pending_decisions"][0]

    answered = client.post(
        f"/api/workspace/{trip_id}/planner/decisions/{decision['decision_id']}/answer",
        json={"choice": decision["choices"][0]},
    )

    assert answered.status_code == 200
    payload = answered.json()
    assert payload["session"]["pending_decisions"] == []
    assert payload["activity_log"][0]["event_kind"] == "decision_recorded"
    assert decision["title"] in payload["activity_log"][0]["summary"]

    reloaded = client.get(f"/api/workspace/{trip_id}")
    reloaded_payload = reloaded.json()
    assert reloaded_payload["session"]["pending_decisions"] == []
    assert reloaded_payload["activity_log"][0]["event_kind"] == "decision_recorded"

    with get_session_factory()() as db_session:
        actions = db_session.scalars(
            select(PersistedPlannerAction)
            .where(PersistedPlannerAction.trip_id == trip_id)
            .order_by(PersistedPlannerAction.occurred_at.desc())
        ).all()

    assert actions[0].action_type == "decision_answer"
    assert actions[0].decision_id == decision["decision_id"]
    assert actions[0].choice == decision["choices"][0]
    assert actions[0].activity_event_id == payload["activity_log"][0]["activity_event_id"]
    assert actions[0].occurred_at == payload["activity_log"][0]["occurred_at"]


def test_workspace_planner_decision_answer_returns_not_found_for_unknown_trip(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/workspace/trip-unknown/planner/decisions/decision:missing/answer",
        json={"choice": "Anything"},
    )

    assert response.status_code == 404


def test_workspace_option_feedback_feeds_preference_evidence(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve = scenarios_service.resolve_leisure_profile
    resolutions = []

    def capture_resolution(profile, evidence):
        resolved = resolve(profile, evidence)
        resolutions.append((list(evidence), resolved))
        return resolved

    monkeypatch.setattr(scenarios_service, "resolve_leisure_profile", capture_resolution)
    response = client.post(
        "/api/trips",
        json={
            "title": "Kyoto revisit",
            "mode": "leisure",
            "trip_frame": {"duration_days": 4, "primary_regions": ["Kyoto"]},
        },
    )
    assert response.status_code == 201, response.text
    trip_id = response.json()["trip"]["trip_id"]
    url = f"/api/workspace/{trip_id}"
    initial = client.get(url)
    assert initial.status_code == 200, initial.text
    scenario = initial.json()["scenario_search"]["scenarios"][0]
    option_id = scenario["scenario_id"]
    before_evidence, before = resolutions[-1]
    assert before_evidence == []

    updated = client.post(
        f"{url}/planner/options/{option_id}/feedback",
        json=_planner_feedback_body(initial.json(), action_type="accept"),
    )
    assert updated.status_code == 200, updated.text
    evidence, after = resolutions[-1]
    dimension = "breadth_vs_depth"
    assert len(evidence) == 1
    assert evidence[0].option_evidence.option_id == option_id
    assert evidence[0].affected_dimensions == [dimension]
    assert before.profile.tradeoff_dimensions[dimension].value == pytest.approx(-0.2)
    assert after.profile.tradeoff_dimensions[dimension].value > -0.2


def test_workspace_option_feedback_preference_evidence_respects_presentation_revision(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve = scenarios_service.resolve_leisure_profile
    resolutions: list[tuple[list[Any], Any]] = []
    payloads, visible_bundle_order = _rank_controlled_bundles_fixture(monkeypatch, bundle_count=2)
    one_base, two_bases = payloads

    def capture_resolution(profile: Any, evidence: Any) -> Any:
        resolved = resolve(profile, evidence)
        resolutions.append((list(evidence), resolved))
        return resolved

    monkeypatch.setattr(scenarios_service, "resolve_leisure_profile", capture_resolution)

    created = client.post(
        "/api/trips",
        json={
            "title": "Kyoto bundle comparison",
            "mode": "leisure",
            "trip_frame": {"duration_days": 4, "primary_regions": ["Kyoto"]},
        },
    )
    assert created.status_code == 201, created.text
    trip_id = created.json()["trip"]["trip_id"]
    workspace_url = f"/api/workspace/{trip_id}"

    initial = client.get(workspace_url)
    assert initial.status_code == 200, initial.text
    initial_payload = initial.json()
    initial_scenarios = initial_payload["scenario_search"]["scenarios"]
    assert [scenario["bundle_id"] for scenario in initial_scenarios] == [
        one_base["bundle_id"],
        two_bases["bundle_id"],
    ]
    rank_one = initial_scenarios[0]["scenario_id"]
    rank_two = initial_scenarios[1]["scenario_id"]
    feedback_url = f"{workspace_url}/planner/options/{rank_one}/feedback"
    stale_body = _planner_feedback_body(initial_payload, action_type="accept")

    original_acceptance = client.post(feedback_url, json=stale_body)
    assert original_acceptance.status_code == 200, original_acceptance.text
    initial_evidence, initial_profile = resolutions[-1]
    assert len(initial_evidence) == 1
    dimension = "breadth_vs_depth"
    assert initial_profile.profile.tradeoff_dimensions[dimension].value > -0.2

    # Fixed-presentation accept-A, accept-B, replay-A must record A and B once and not duplicate A.
    accept_b = client.post(
        f"{workspace_url}/planner/options/{rank_two}/feedback",
        json=_planner_feedback_body(initial_payload, action_type="accept"),
    )
    assert accept_b.status_code == 200, accept_b.text
    evidence_after_ab, profile_after_ab = resolutions[-1]
    assert len(evidence_after_ab) == 2
    assert evidence_after_ab[0] == initial_evidence[0]

    replay_a = client.post(feedback_url, json=stale_body)
    assert replay_a.status_code == 200, replay_a.text
    assert resolutions[-1] == (evidence_after_ab, profile_after_ab)

    # Rerank so the two-base bundle reuses rank 1.
    visible_bundle_order[:] = [two_bases["bundle_id"], one_base["bundle_id"]]
    refreshed = client.get(workspace_url)
    assert refreshed.status_code == 200, refreshed.text
    refreshed_payload = refreshed.json()
    fresh_lead, prior_lead = refreshed_payload["scenario_search"]["scenarios"]
    assert fresh_lead["scenario_id"] == rank_one
    assert fresh_lead["bundle_id"] == two_bases["bundle_id"]

    stale_feedback = client.post(feedback_url, json=stale_body)
    assert stale_feedback.status_code == 409, stale_feedback.text
    after_stale = client.get(workspace_url)
    assert after_stale.status_code == 200, after_stale.text
    assert after_stale.json()["activity_log"] == refreshed_payload["activity_log"]
    assert after_stale.json()["route_comparison"]["lead_scenario_id"] == prior_lead["scenario_id"]
    assert resolutions[-1][0] == evidence_after_ab

    tool_user = _workspace_owner_user()
    with get_session_factory()() as db_session:
        with pytest.raises(ValueError, match="requires presentation_id"):
            execute_planner_tool_call(
                db_session,
                user=tool_user,
                trip_id=trip_id,
                tool_name="record_option_feedback",
                arguments={"action_type": "accept", "option_id": rank_one},
            )
        with pytest.raises(WorkspaceStalePresentationError):
            execute_planner_tool_call(
                db_session,
                user=tool_user,
                trip_id=trip_id,
                tool_name="record_option_feedback",
                arguments={
                    "action_type": "accept",
                    "option_id": rank_one,
                    "presentation_id": stale_body["presentation_id"],
                },
            )

    after_stale_tool = client.get(workspace_url)
    assert after_stale_tool.status_code == 200, after_stale_tool.text
    assert after_stale_tool.json()["activity_log"] == refreshed_payload["activity_log"]
    assert (
        after_stale_tool.json()["route_comparison"]["lead_scenario_id"] == prior_lead["scenario_id"]
    )
    assert resolutions[-1][0] == evidence_after_ab

    fresh_body = _planner_feedback_body(refreshed_payload, action_type="accept")
    fresh_acceptance = client.post(feedback_url, json=fresh_body)
    assert fresh_acceptance.status_code == 200, fresh_acceptance.text
    evidence_after_fresh, profile_after_fresh = resolutions[-1]
    assert len(evidence_after_fresh) == 3
    assert evidence_after_fresh[0] == initial_evidence[0]
    assert evidence_after_fresh[1] == evidence_after_ab[1]
    assert evidence_after_fresh[2].option_evidence.option_id == rank_one
    assert (
        profile_after_fresh.profile.tradeoff_dimensions[dimension].value
        < profile_after_ab.profile.tradeoff_dimensions[dimension].value
    )

    retry = client.post(feedback_url, json=fresh_body)
    assert retry.status_code == 200, retry.text
    assert resolutions[-1] == (evidence_after_fresh, profile_after_fresh)


def test_workspace_option_feedback_rank_alias_reorder_and_dropout_stays_on_selected_bundle(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    payloads, visible_bundle_order = _rank_controlled_bundles_fixture(monkeypatch, bundle_count=3)
    bundle_a, bundle_b, bundle_c = [payload["bundle_id"] for payload in payloads]
    created = client.post(
        "/api/trips",
        json={
            "title": "Rank alias stability",
            "mode": "leisure",
            "trip_frame": {"duration_days": 4, "primary_regions": ["Kyoto"]},
        },
    )
    assert created.status_code == 201, created.text
    trip_id = created.json()["trip"]["trip_id"]
    url = f"/api/workspace/{trip_id}"

    initial = client.get(url)
    assert initial.status_code == 200, initial.text
    initial_payload = initial.json()
    rank_one, rank_two, rank_three = [
        scenario["scenario_id"] for scenario in initial_payload["scenario_search"]["scenarios"]
    ]

    accepted = client.post(
        f"{url}/planner/options/{rank_one}/feedback",
        json=_planner_feedback_body(initial_payload, action_type="accept"),
    )
    assert accepted.status_code == 200, accepted.text
    rejected = client.post(
        f"{url}/planner/options/{rank_two}/feedback",
        json=_planner_feedback_body(accepted.json(), action_type="reject"),
    )
    assert rejected.status_code == 200, rejected.text
    fallback = client.post(
        f"{url}/planner/options/{rank_three}/feedback",
        json=_planner_feedback_body(rejected.json(), action_type="save_as_fallback"),
    )
    assert fallback.status_code == 200, fallback.text

    # Drop bundle C and swap B and A across rank aliases [1, 2].
    visible_bundle_order[:] = [bundle_b, bundle_a]
    reordered = client.get(url)
    assert reordered.status_code == 200, reordered.text
    reordered_presentation = _stored_presentation(trip_id)
    assert reordered_presentation["selected_option_id"] == rank_two
    assert reordered_presentation["rejected_option_ids"] == [rank_one]
    assert reordered_presentation["rejected_bundle_ids"] == [bundle_b]
    assert reordered_presentation["bundle_ids_by_option"] == {
        rank_one: bundle_b,
        rank_two: bundle_a,
    }
    reordered_presentation_id = reordered_presentation["presentation_id"]

    # Repeated unchanged syncs must keep selection on bundle A (rank_two) and not alternate.
    for _ in range(2):
        repeat = client.get(url)
        assert repeat.status_code == 200, repeat.text
        stored = _stored_presentation(trip_id)
        assert stored["selected_option_id"] == rank_two
        assert stored["rejected_option_ids"] == [rank_one]
        assert stored["presentation_id"] == reordered_presentation_id


def test_workspace_option_feedback_accepts_max_length_trip_id_presentation_id(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "A" * 120,
            "mode": "leisure",
            "trip_frame": {"duration_days": 4, "primary_regions": ["Kyoto"]},
        },
    )
    assert created.status_code == 201, created.text
    trip_id = created.json()["trip"]["trip_id"]
    assert len(trip_id) == 96

    initial = client.get(f"/api/workspace/{trip_id}")
    assert initial.status_code == 200, initial.text
    payload = initial.json()
    option_id = payload["planner_panel_state"]["option_set"]["options"][0]["option_id"]
    presentation_id = payload["session"]["recent_option_presentations"][0]["presentation_id"]
    assert len(presentation_id) > 128

    updated = client.post(
        f"/api/workspace/{trip_id}/planner/options/{option_id}/feedback",
        json=_planner_feedback_body(payload, action_type="accept"),
    )
    assert updated.status_code == 200, updated.text


def test_record_option_feedback_tool_requires_explicit_option_id(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Explicit option id check",
            "mode": "leisure",
            "trip_frame": {"duration_days": 4, "primary_regions": ["Kyoto"]},
        },
    )
    assert created.status_code == 201, created.text
    trip_id = created.json()["trip"]["trip_id"]
    initial = client.get(f"/api/workspace/{trip_id}")
    assert initial.status_code == 200, initial.text
    payload = initial.json()
    option_id = payload["planner_panel_state"]["option_set"]["options"][0]["option_id"]
    presentation_id = payload["session"]["recent_option_presentations"][0]["presentation_id"]

    submit_calls: list[dict[str, Any]] = []
    real_submit = planner_tools_service.submit_workspace_option_feedback

    def spy_submit(*args: Any, **kwargs: Any) -> dict[str, Any]:
        submit_calls.append({"args": args, "kwargs": kwargs})
        return real_submit(*args, **kwargs)

    monkeypatch.setattr(planner_tools_service, "submit_workspace_option_feedback", spy_submit)
    tool_user = _workspace_owner_user()

    with get_session_factory()() as db_session:
        with pytest.raises(ValueError, match="requires option_id"):
            execute_planner_tool_call(
                db_session,
                user=tool_user,
                trip_id=trip_id,
                tool_name="record_option_feedback",
                arguments={
                    "action_type": "accept",
                    "presentation_id": presentation_id,
                },
            )
        with pytest.raises(ValueError, match="requires option_id"):
            execute_planner_tool_call(
                db_session,
                user=tool_user,
                trip_id=trip_id,
                tool_name="record_option_feedback",
                arguments={
                    "action_type": "accept",
                    "option_id": "   ",
                    "presentation_id": presentation_id,
                },
            )
        assert submit_calls == []

        result = execute_planner_tool_call(
            db_session,
            user=tool_user,
            trip_id=trip_id,
            tool_name="record_option_feedback",
            arguments={
                "action_type": "accept",
                "option_id": option_id,
                "presentation_id": presentation_id,
            },
        )
        assert result.status == "completed"
        assert result.output["option_id"] == option_id
        assert result.output["presentation_id"] == presentation_id

    assert len(submit_calls) == 1
    assert _stored_presentation(trip_id)["selected_option_id"] == option_id


def test_openai_planner_chat_model_binds_tool_parameters_and_fallback_schema() -> None:
    bound_tools: list[dict[str, Any]] = []

    class _FakeBoundModel:
        def invoke(self, messages: Any, **kwargs: Any) -> Any:
            del messages, kwargs
            return type("_Response", (), {"content": "Recorded.", "tool_calls": []})()

    class _FakeChatModel:
        def bind_tools(self, tools: list[dict[str, Any]]) -> _FakeBoundModel:
            bound_tools.extend(tools)
            return _FakeBoundModel()

    adapter = object.__new__(planner_service._OpenAIPlannerChatModel)
    adapter._model = cast(Any, _FakeChatModel())

    response = adapter.invoke(
        {
            "message": "Accept option 1",
            "available_tools": list_planner_tools(),
            "runtime_context": {"observed_option_presentation_id": "presentation:trip:1"},
        }
    )
    assert response == {"content": "Recorded.", "tool_calls": []}

    tools_by_name = {entry["function"]["name"]: entry["function"] for entry in bound_tools}
    feedback_schema = tools_by_name["record_option_feedback"]["parameters"]
    assert feedback_schema["required"] == ["option_id", "action_type", "presentation_id"]
    assert feedback_schema["additionalProperties"] is False
    assert set(feedback_schema["properties"]) == {
        "option_id",
        "action_type",
        "presentation_id",
        "decision_id",
    }

    fallback_schema = tools_by_name["read_workspace_state"]["parameters"]
    assert fallback_schema == {
        "type": "object",
        "properties": {},
        "additionalProperties": True,
    }


@pytest.mark.parametrize(
    "mixed_feedback", [False, True], ids=["single-feedback", "partial-success"]
)
def test_planner_model_turn_binds_option_feedback_to_observed_presentation_revision(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, mixed_feedback: bool
) -> None:
    resolve = scenarios_service.resolve_leisure_profile
    resolutions: list[tuple[list[Any], Any]] = []
    payloads, visible_bundle_order = _rank_controlled_bundles_fixture(monkeypatch, bundle_count=2)
    one_base, two_bases = payloads

    def capture_resolution(profile: Any, evidence: Any) -> Any:
        resolved = resolve(profile, evidence)
        resolutions.append((list(evidence), resolved))
        return resolved

    monkeypatch.setattr(scenarios_service, "resolve_leisure_profile", capture_resolution)

    created = client.post(
        "/api/trips",
        json={
            "title": "Model turn presentation revision",
            "mode": "leisure",
            "trip_frame": {"duration_days": 4, "primary_regions": ["Kyoto"]},
        },
    )
    assert created.status_code == 201, created.text
    trip_id = created.json()["trip"]["trip_id"]

    feedback_tool = next(
        tool for tool in list_planner_tools() if tool["tool_name"] == "record_option_feedback"
    )
    assert feedback_tool["parameters"]["required"] == [
        "option_id",
        "action_type",
        "presentation_id",
    ]

    seen_payloads: list[dict[str, Any]] = []
    override_presentation_id: list[str | None] = [None]
    extra_feedback_calls: list[dict[str, Any]] = []

    class _FeedbackCapturingModel:
        def invoke(self, payload: dict[str, Any]) -> dict[str, Any]:
            if payload.get("task") == "classify_planner_intent":
                return {
                    "content": json.dumps({"task_class": "option_feedback", "intent": "accept"})
                }
            seen_payloads.append(payload)
            options = payload["runtime_context"]["option_set"]["options"]
            option_id = options[0]["option_id"]
            presentation_id = (
                override_presentation_id[0]
                or payload["runtime_context"]["observed_option_presentation_id"]
            )
            return {
                "content": "Recording feedback for the observed option.",
                "tool_calls": [
                    {
                        "tool_name": "record_option_feedback",
                        "arguments": {
                            "option_id": option_id,
                            "action_type": "accept",
                            "presentation_id": presentation_id,
                        },
                    },
                    *extra_feedback_calls,
                ],
            }

    model_config = PlannerRuntimeConfig(
        mode="model",
        provider="fake",
        model="fake-model",
        status="ready",
        title="Fake planner model",
        summary="Test model runtime for presentation revision coverage.",
    )
    monkeypatch.setattr(planner_service, "get_planner_runtime_config", lambda: model_config)
    monkeypatch.setattr(
        planner_service, "_planner_chat_model", lambda _config: _FeedbackCapturingModel()
    )

    initial = client.get(f"/api/workspace/{trip_id}")
    assert initial.status_code == 200, initial.text
    initial_payload = initial.json()
    initial_presentation_id = initial_payload["session"]["recent_option_presentations"][0][
        "presentation_id"
    ]
    rank_one = initial_payload["scenario_search"]["scenarios"][0]["scenario_id"]

    # Without observed_presentation_id, the runtime context must not leak the latest revision
    # and model-generated feedback must be rejected even if the model guesses the current ID.
    override_presentation_id[0] = initial_presentation_id
    unobserved_turn = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Accept the first option"},
    )
    assert unobserved_turn.status_code == 200, unobserved_turn.text
    assert seen_payloads[-1]["runtime_context"]["observed_option_presentation_id"] is None
    assert initial_presentation_id not in json.dumps(seen_payloads[-1]["runtime_context"])
    unobserved_assistant = [
        m for m in unobserved_turn.json()["messages"] if m["role"] == "planner"
    ][-1]
    unobserved_calls = [
        call
        for call in unobserved_assistant["tool_calls"]
        if call["tool_name"] == "record_option_feedback"
    ]
    assert len(unobserved_calls) == 1
    assert unobserved_calls[0]["status"] == "error"
    assert unobserved_calls[0]["error_code"] == "stale_presentation"
    assert unobserved_calls[0]["output"]["error_code"] == "stale_presentation"
    assert unobserved_calls[0]["output"]["rejected_presentation_id"] is None
    assert "Option feedback was not recorded" in unobserved_assistant["content"]
    assert "Recording feedback for the observed option." not in unobserved_assistant["content"]
    assert any(
        block["kind"] == "stale_option_feedback" and not block["hidden"]
        for block in unobserved_assistant["structured_blocks"]
    )
    assert _stored_presentation(trip_id)["selected_option_id"] is None
    assert resolutions[-1][0] == []

    # Supplying the traveler's observed presentation_id allows feedback against that revision.
    override_presentation_id[0] = None
    if mixed_feedback:
        extra_feedback_calls.append(
            {
                "tool_name": "record_option_feedback",
                "arguments": {
                    "option_id": rank_one,
                    "action_type": "reject",
                    "presentation_id": "presentation:mismatched",
                },
            }
        )
    turn = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Accept the top Kyoto option",
            "observed_presentation_id": initial_presentation_id,
        },
    )
    extra_feedback_calls.clear()
    assert turn.status_code == 200, turn.text
    assert (
        seen_payloads[-1]["runtime_context"]["observed_option_presentation_id"]
        == initial_presentation_id
    )
    assistant_messages = [m for m in turn.json()["messages"] if m["role"] == "planner"]
    feedback_calls = [
        call
        for call in assistant_messages[-1]["tool_calls"]
        if call["tool_name"] == "record_option_feedback"
    ]
    assert len(feedback_calls) == (2 if mixed_feedback else 1)
    assert feedback_calls[0]["status"] == "completed"
    if mixed_feedback:
        assert feedback_calls[1]["status"] == "error"
        assert feedback_calls[1]["error_code"] == "stale_presentation"
        assert "Recorded 'accept' feedback" in assistant_messages[-1]["content"]
        assert "Some option feedback was not recorded" in assistant_messages[-1]["content"]
        stale_block = next(
            block
            for block in assistant_messages[-1]["structured_blocks"]
            if block["kind"] == "stale_option_feedback"
        )
        assert stale_block["title"] == "Some option feedback not recorded"
        assert "Some option feedback was not recorded" in stale_block["body"]
    assert _stored_presentation(trip_id)["selected_option_id"] == rank_one
    evidence_after_first, _ = resolutions[-1]
    assert len(evidence_after_first) == 1

    # Rerank so bundle B reuses rank 1 under a new revision (P2).
    visible_bundle_order[:] = [two_bases["bundle_id"], one_base["bundle_id"]]
    refreshed = client.get(f"/api/workspace/{trip_id}")
    assert refreshed.status_code == 200, refreshed.text
    refreshed_payload = refreshed.json()
    refreshed_presentation_id = refreshed_payload["session"]["recent_option_presentations"][0][
        "presentation_id"
    ]
    assert refreshed_presentation_id != initial_presentation_id
    lead_before_stale_turn = refreshed_payload["route_comparison"]["lead_scenario_id"]
    decision_events_before = [
        entry
        for entry in refreshed_payload["activity_log"]
        if entry["event_kind"] == "decision_recorded"
    ]

    # A turn carrying the stale observed revision (P1) must not receive P2 in runtime context
    # and must reject model feedback against P1 without mutating selection, activity, or evidence.
    stale_turn = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Accept the first one",
            "observed_presentation_id": initial_presentation_id,
        },
    )
    assert stale_turn.status_code == 200, stale_turn.text
    assert (
        seen_payloads[-1]["runtime_context"]["observed_option_presentation_id"]
        == initial_presentation_id
    )
    assert refreshed_presentation_id not in json.dumps(seen_payloads[-1]["runtime_context"])
    stale_assistant = [m for m in stale_turn.json()["messages"] if m["role"] == "planner"][-1]
    stale_calls = [
        call
        for call in stale_assistant["tool_calls"]
        if call["tool_name"] == "record_option_feedback"
    ]
    assert len(stale_calls) == 1
    assert stale_calls[0]["status"] == "error"
    assert stale_calls[0]["error_code"] == "stale_presentation"
    assert stale_calls[0]["output"]["error_code"] == "stale_presentation"
    assert stale_calls[0]["output"]["rejected_presentation_id"] == initial_presentation_id
    assert "Option feedback was not recorded" in stale_assistant["content"]
    assert "Recording feedback for the observed option." not in stale_assistant["content"]
    assert any(
        block["kind"] == "stale_option_feedback" and not block["hidden"]
        for block in stale_assistant["structured_blocks"]
    )
    after_stale = client.get(f"/api/workspace/{trip_id}").json()
    assert after_stale["route_comparison"]["lead_scenario_id"] == lead_before_stale_turn
    assert [
        entry for entry in after_stale["activity_log"] if entry["event_kind"] == "decision_recorded"
    ] == decision_events_before
    assert resolutions[-1][0] == evidence_after_first

    # Even if the model attempts to submit the newer revision (P2) during a turn that observed P1,
    # the server must reject it and leave selection, activity, and evidence unchanged.
    override_presentation_id[0] = refreshed_presentation_id
    mismatched_turn = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Accept the first one",
            "observed_presentation_id": initial_presentation_id,
        },
    )
    assert mismatched_turn.status_code == 200, mismatched_turn.text
    mismatched_assistant = [
        m for m in mismatched_turn.json()["messages"] if m["role"] == "planner"
    ][-1]
    mismatched_calls = [
        call
        for call in mismatched_assistant["tool_calls"]
        if call["tool_name"] == "record_option_feedback"
    ]
    assert len(mismatched_calls) == 1
    assert mismatched_calls[0]["status"] == "error"
    assert mismatched_calls[0]["error_code"] == "stale_presentation"
    assert mismatched_calls[0]["output"]["error_code"] == "stale_presentation"
    assert mismatched_calls[0]["output"]["rejected_presentation_id"] is None
    assert "Option feedback was not recorded" in mismatched_assistant["content"]
    assert "Recording feedback for the observed option." not in mismatched_assistant["content"]
    assert any(
        block["kind"] == "stale_option_feedback" and not block["hidden"]
        for block in mismatched_assistant["structured_blocks"]
    )
    after_mismatched = client.get(f"/api/workspace/{trip_id}").json()
    assert after_mismatched["route_comparison"]["lead_scenario_id"] == lead_before_stale_turn
    assert [
        entry
        for entry in after_mismatched["activity_log"]
        if entry["event_kind"] == "decision_recorded"
    ] == decision_events_before
    assert resolutions[-1][0] == evidence_after_first


def test_workspace_option_feedback_persists_across_reload(client: TestClient) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Kyoto revisit",
            "summary": "Exercise option feedback persistence.",
            "mode": "leisure",
            "trip_frame": {"duration_days": 5, "primary_regions": ["Kyoto"]},
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    initial = client.get(f"/api/workspace/{trip_id}")
    option_id = initial.json()["planner_panel_state"]["option_set"]["options"][0]["option_id"]

    updated = client.post(
        f"/api/workspace/{trip_id}/planner/options/{option_id}/feedback",
        json=_planner_feedback_body(
            initial.json(), action_type="save_as_fallback", decision_id=None
        ),
    )

    assert updated.status_code == 200
    payload = updated.json()
    assert payload["activity_log"][0]["event_kind"] == "decision_recorded"
    assert payload["planner_panel_state"]["option_set"]["options"][0]["label"].endswith(
        "(fallback)"
    )

    reloaded = client.get(f"/api/workspace/{trip_id}")
    reloaded_payload = reloaded.json()
    assert reloaded_payload["activity_log"][0]["summary"] == payload["activity_log"][0]["summary"]
    assert reloaded_payload["planner_panel_state"]["option_set"]["options"][0]["label"].endswith(
        "(fallback)"
    )

    with get_session_factory()() as db_session:
        actions = db_session.scalars(
            select(PersistedPlannerAction)
            .where(PersistedPlannerAction.trip_id == trip_id)
            .order_by(PersistedPlannerAction.occurred_at.desc())
        ).all()

    assert actions[0].action_type == "save_as_fallback"
    assert actions[0].option_id == option_id
    assert actions[0].activity_event_id == payload["activity_log"][0]["activity_event_id"]
    assert actions[0].occurred_at == payload["activity_log"][0]["occurred_at"]


@pytest.mark.parametrize(
    "action_path",
    ["route-options/{option_id}/action", "planner/options/{option_id}/feedback"],
)
def test_workspace_reject_only_route_survives_reload(client: TestClient, action_path: str) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Kyoto revisit",
            "summary": "Compare a measured route through Kyoto.",
            "mode": "leisure",
            "trip_frame": {"duration_days": 5, "primary_regions": ["Kyoto"]},
        },
    )
    assert created.status_code == 201, created.text
    url = f"/api/workspace/{created.json()['trip']['trip_id']}"
    initial = client.get(url)
    assert initial.status_code == 200, initial.text
    (route,) = initial.json()["route_comparison"]["scenarios"]
    option_id = route["route_option_id"]

    feedback_body: dict[str, Any] = {"action_type": "reject"}
    if action_path.startswith("planner/"):
        feedback_body = _planner_feedback_body(initial.json(), action_type="reject")
    rejected = client.post(f"{url}/{action_path.format(option_id=option_id)}", json=feedback_body)
    assert rejected.status_code == 200, rejected.text
    reloaded = client.get(url)
    assert reloaded.status_code == 200, reloaded.text
    payload = reloaded.json()
    comparison = payload["route_comparison"]
    assert comparison["lead_scenario_id"] is None
    (row,) = comparison["scenarios"]
    assert row["route_option_id"] == option_id
    assert row["state"] == "rejected"
    assert row["status"] != "recommended"
    assert row["recommended_for_selection"] is False
    assert row["delta"] is None
    option_set = payload["planner_panel_state"]["option_set"]
    assert option_set["options"] == []
    assert option_set["is_empty"] is True
    assert not any(
        "scenario-ranking" in output.get("tags", [])
        for output in payload["planner_panel_state"]["outputs"]
    )

    reopened = client.post(
        f"{url}/route-options/{option_id}/action", json={"action_type": "reopen"}
    )
    assert reopened.status_code == 200, reopened.text
    payload = reopened.json()
    assert payload["route_comparison"]["lead_scenario_id"] == option_id
    assert payload["planner_panel_state"]["option_set"]["is_empty"] is False
    reopened_event, rejected_event = payload["activity_log"][:2]
    assert reopened_event["metadata"]["action_type"] == "reopen"
    assert rejected_event["event_kind"] == "option_rejected"


@pytest.mark.parametrize("rejection_surface", ["planner", "route_comparison"])
@pytest.mark.parametrize("accept_surface", ["feedback", "client_tool"])
def test_workspace_stale_accept_preserves_committed_rejection(
    client: TestClient, rejection_surface: str, accept_surface: str
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Kyoto revisit",
            "mode": "leisure",
            "trip_frame": {"duration_days": 5, "primary_regions": ["Kyoto"]},
        },
    )
    assert created.status_code == 201, created.text
    url = f"/api/workspace/{created.json()['trip']['trip_id']}"
    first_tab = client.get(url)
    second_tab = client.get(url)
    assert first_tab.status_code == second_tab.status_code == 200
    (option,) = second_tab.json()["planner_panel_state"]["option_set"]["options"]
    option_id = option["option_id"]
    feedback_url = f"{url}/planner/options/{option_id}/feedback"

    if rejection_surface == "planner":
        rejected = client.post(
            feedback_url,
            json=_planner_feedback_body(first_tab.json(), action_type="reject"),
        )
    else:
        rejected = client.post(
            f"{url}/route-options/{option_id}/action", json={"action_type": "reject"}
        )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["planner_panel_state"]["option_set"]["options"] == []

    feedback_body = _planner_feedback_body(second_tab.json(), action_type="accept")
    presentation_id = feedback_body["presentation_id"]
    if accept_surface == "client_tool":
        stale_accept = client.post(
            f"/api/planner/{created.json()['trip']['trip_id']}/turns",
            json={
                "message": "Accept this route",
                "observed_presentation_id": presentation_id,
                "tool_calls": [
                    {
                        "tool_name": "record_option_feedback",
                        "arguments": {**feedback_body, "option_id": option_id},
                    }
                ],
            },
        )
    else:
        stale_accept = client.post(feedback_url, json=feedback_body)
    reloaded = client.get(url)
    assert reloaded.status_code == 200, reloaded.text
    payload = reloaded.json()
    presentation = payload["session"]["recent_option_presentations"][0]
    assert option_id in presentation["rejected_option_ids"]
    assert presentation["selected_option_id"] is None
    assert payload["route_comparison"]["lead_scenario_id"] is None
    if accept_surface == "feedback":
        assert stale_accept.status_code == 409, stale_accept.text
    else:
        assert stale_accept.status_code == 200, stale_accept.text
        reply = stale_accept.json()["messages"][-1]
        assert "Review the updated options" in reply["content"]
        (call,) = [
            call for call in reply["tool_calls"] if call["tool_name"] == "record_option_feedback"
        ]
        assert call["status"] == "error"
        assert call["mutates_state"] is False
        assert call["error_code"] == call["output"]["error_code"] == "stale_presentation"
        assert call["output"]["rejected_presentation_id"] == presentation_id


def test_workspace_option_feedback_reuses_recent_presentation_ids(client: TestClient) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Kyoto revisit",
            "summary": "Exercise option feedback persistence.",
            "mode": "leisure",
            "trip_frame": {"duration_days": 5, "primary_regions": ["Kyoto"]},
        },
    )
    trip_id = created.json()["trip"]["trip_id"]

    initial = client.get(f"/api/workspace/{trip_id}")
    options = initial.json()["planner_panel_state"]["option_set"]["options"]
    option_index = min(1, len(options) - 1)
    option_id = options[option_index]["option_id"]

    updated = client.post(
        f"/api/workspace/{trip_id}/planner/options/{option_id}/feedback",
        json=_planner_feedback_body(initial.json(), action_type="accept", decision_id=None),
    )

    assert updated.status_code == 200
    payload = updated.json()
    assert payload["planner_panel_state"]["option_set"]["options"][option_index]["label"].endswith(
        "(saved direction)"
    )


def _route_option_scenario(
    scenario_id: str,
    *,
    feasible: bool,
    recommended: bool,
    rank: int,
) -> dict[str, Any]:
    return {
        "scenario_id": scenario_id,
        "source_result_id": f"source:{scenario_id}",
        "title": f"Route {rank}",
        "rank": rank,
        "score": 0.9 - (rank / 10),
        "supporting_option_ids": [f"option:{rank}"],
        "objective_refs": [],
        "unresolved_tradeoffs": [],
        "scenario_summary": {
            "headline": f"Route {rank} summary",
            "scenario_kind": "alternative",
            "recommended_for_selection": recommended,
            "feasible": feasible,
            "route_sequence": ["Stockholm", "Oslo"],
            "total_travel_minutes": 120 + rank,
            "total_transfer_count": rank,
            "estimated_total": {"amount": 1000 + rank, "currency": "USD"},
        },
    }


def test_runtime_route_options_hold_blocked_scenarios_for_research() -> None:
    comparison = workspace_service._build_runtime_scenario_comparison(
        trip_id="trip-route-blocked",
        trip_title="Blocked route comparison",
        scenario_search={
            "title": "Route comparison",
            "source_refs": ["test"],
            "scenarios": [
                _route_option_scenario(
                    "scenario:blocked", feasible=False, recommended=True, rank=1
                ),
                _route_option_scenario("scenario:open", feasible=True, recommended=False, rank=2),
            ],
        },
        session=None,
    )

    blocked = comparison["scenarios"][0]
    assert blocked["status"] == "blocked"
    assert blocked["state"] == "needs_research"
    assert "make_baseline" not in [action["action_type"] for action in blocked["available_actions"]]


def test_workspace_reject_top_ranked_route_keeps_active_lead(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "fixtures/itinerary/feasibility/coherent_low_friction_route.json"
    )
    one_base = json.loads(fixture_path.read_text(encoding="utf-8"))
    two_bases = deepcopy(one_base)
    two_bases["bundle_id"] = "bundle:lead-regression-alt"
    alt_lodging = deepcopy(one_base["lodging_options"][0])
    alt_lodging.update(option_id="lodg-lead-alt", name="Alt Hotel", destination_id="dest-osaka")
    alt_lodging["location_summary"]["destination_id"] = "dest-osaka"
    two_bases["lodging_options"].append(alt_lodging)
    two_bases["composition_summary"]["component_option_ids"].append("lodg-lead-alt")
    lead_bundles = [InventoryBundle.from_dict(payload) for payload in (one_base, two_bases)]

    def search_with_two_routes(**kwargs: Any) -> dict[str, Any]:
        from trip_planner.itinerary.search import materialized_itinerary_scenario_id

        trip_id = kwargs["record"].trip_id
        scenarios = []
        for rank, bundle in enumerate(lead_bundles, start=1):
            scenario_id = materialized_itinerary_scenario_id(trip_id, bundle.bundle_id)
            scenarios.append(
                {
                    **_route_option_scenario(
                        scenario_id,
                        feasible=True,
                        recommended=rank == 1,
                        rank=rank,
                    ),
                    "bundle_id": bundle.bundle_id,
                }
            )
        return {
            "title": "Lead regression routes",
            "explanation": ["Ranked by current workspace context."],
            "scenarios": scenarios,
            "source_refs": ["test"],
        }

    monkeypatch.setattr(
        workspace_service, "assemble_inventory_bundles_for_trip", lambda **_kwargs: lead_bundles
    )

    monkeypatch.setattr(
        workspace_service, "_build_runtime_scenario_search_for_trip", search_with_two_routes
    )
    created = client.post(
        "/api/trips",
        json={
            "title": "Compare routes for Kyoto",
            "summary": "Exercise feedback with two measured routes.",
            "mode": "leisure",
            "trip_frame": {"duration_days": 5, "primary_regions": ["Kyoto"]},
        },
    )
    assert created.status_code == 201, created.text
    url = f"/api/workspace/{created.json()['trip']['trip_id']}"
    initial = client.get(url)
    assert initial.status_code == 200, initial.text
    first, second = initial.json()["route_comparison"]["scenarios"]
    action_url = f"{url}/route-options/{first['route_option_id']}/action"

    rejected = client.post(action_url, json={"action_type": "reject"})
    assert rejected.status_code == 200, rejected.text
    comparison = rejected.json()["route_comparison"]
    assert comparison["lead_scenario_id"] == second["scenario_id"]
    rejected_row, active_row = comparison["scenarios"]
    assert rejected_row["state"] == "rejected"
    assert rejected_row["recommended_for_selection"] is False
    assert active_row["state"] == "baseline"

    reopened = client.post(action_url, json={"action_type": "reopen"})
    assert reopened.status_code == 200, reopened.text
    reloaded = client.get(url)
    assert reloaded.status_code == 200, reloaded.text
    payload = reloaded.json()
    assert payload["route_comparison"]["lead_scenario_id"] == first["scenario_id"]
    assert payload["route_comparison"]["scenarios"][0]["recommended_for_selection"] is True
    assert [event["metadata"]["action_type"] for event in payload["activity_log"][:2]] == [
        "reopen",
        "reject",
    ]


@pytest.mark.parametrize("legacy_rejection", [False, True], ids=["current-ids", "recorded-alias"])
def test_workspace_reject_after_rerank_keeps_bundle_rejection_and_reopen_restores_eligibility(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, legacy_rejection: bool
) -> None:
    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "fixtures/itinerary/feasibility/coherent_low_friction_route.json"
    )
    one_base = json.loads(fixture_path.read_text(encoding="utf-8"))
    one_base["bundle_id"] = "bundle:route-a"
    two_bases = deepcopy(one_base)
    two_bases["bundle_id"] = "bundle:route-b"
    alt_lodging = deepcopy(one_base["lodging_options"][0])
    alt_lodging.update(option_id="lodg-alt", name="Alt Hotel", destination_id="dest-osaka")
    alt_lodging["location_summary"]["destination_id"] = "dest-osaka"
    two_bases["lodging_options"].append(alt_lodging)
    two_bases["composition_summary"]["component_option_ids"].append("lodg-alt")
    bundles = [InventoryBundle.from_dict(payload) for payload in (one_base, two_bases)]

    def inventory(**_kwargs: Any) -> list[InventoryBundle]:
        return bundles

    bundle_order = ["bundle:route-a", "bundle:route-b"]
    bundle_ranked_results = scenarios_service._bundle_ranked_results

    def controlled_ranks(
        ranked_results: RankedResultSet, bundles: list[InventoryBundle]
    ) -> RankedResultSet:
        ranked = bundle_ranked_results(ranked_results, bundles)
        ranks = {bundle_id: rank for rank, bundle_id in enumerate(bundle_order, start=1)}
        for result in ranked.results:
            assert result.target_bundle_id is not None
            result.rank = ranks[result.target_bundle_id]
        return ranked

    monkeypatch.setattr(workspace_service, "assemble_inventory_bundles_for_trip", inventory)
    monkeypatch.setattr(scenarios_service, "_bundle_ranked_results", controlled_ranks)

    created = client.post(
        "/api/trips",
        json={
            "title": "Rerank rejection regression",
            "mode": "leisure",
            "trip_frame": {"duration_days": 4, "primary_regions": ["Kyoto"]},
        },
    )
    assert created.status_code == 201, created.text
    trip_id = created.json()["trip"]["trip_id"]
    url = f"/api/workspace/{trip_id}"

    initial = client.get(url)
    assert initial.status_code == 200, initial.text
    scenario_by_bundle = {
        scenario["bundle_id"]: scenario
        for scenario in initial.json()["scenario_search"]["scenarios"]
    }
    rejected_bundle_id = "bundle:route-a"
    rejected_scenario_id = scenario_by_bundle[rejected_bundle_id]["scenario_id"]
    other_bundle_id = "bundle:route-b"
    other_scenario_id = scenario_by_bundle[other_bundle_id]["scenario_id"]
    assert scenario_by_bundle[rejected_bundle_id]["rank"] == 1
    assert scenario_by_bundle[other_bundle_id]["rank"] == 2
    action_url = f"{url}/route-options/{rejected_scenario_id}/action"

    if legacy_rejection:
        # Simulate a persisted presentation spanning the ID rollout. The recorded
        # rank-2 ID belongs to B even after A takes that rank.
        legacy_id = f"scenario:{trip_id}:2"
        with get_session_factory()() as db_session:
            session = db_session.get(PersistedPlanningSessionState, f"session:{trip_id}")
            assert session is not None
            presentation = session.recent_option_presentations[0]
            session.recent_option_presentations = [
                {
                    **presentation,
                    "surfaced_option_ids": [*presentation["surfaced_option_ids"], legacy_id],
                    "rejected_option_ids": [legacy_id],
                    "rejected_bundle_ids": [],
                    "scenario_bundle_ids": {
                        **presentation["scenario_bundle_ids"],
                        legacy_id: other_bundle_id,
                    },
                }
            ]
            db_session.commit()

    rejected = client.post(action_url, json={"action_type": "reject"})
    assert rejected.status_code == 200, rejected.text
    after_reject = {
        row["bundle_id"]: row for row in rejected.json()["route_comparison"]["scenarios"]
    }
    assert after_reject[rejected_bundle_id]["state"] == "rejected"

    bundle_order.reverse()
    reranked = client.get(url)
    assert reranked.status_code == 200, reranked.text
    reranked_scenarios = reranked.json()["scenario_search"]["scenarios"]
    assert [(scenario["rank"], scenario["scenario_id"]) for scenario in reranked_scenarios] == [
        (1, other_scenario_id),
        (2, rejected_scenario_id),
    ]
    reranked_rows = {
        row["bundle_id"]: row for row in reranked.json()["route_comparison"]["scenarios"]
    }
    assert reranked_rows[rejected_bundle_id]["state"] == "rejected"
    assert reranked_rows[other_bundle_id]["state"] == (
        "rejected" if legacy_rejection else "baseline"
    )

    reopened = client.post(action_url, json={"action_type": "reopen"})
    assert reopened.status_code == 200, reopened.text
    reloaded = client.get(url)
    assert reloaded.status_code == 200, reloaded.text
    reopened_rows = {
        row["bundle_id"]: row for row in reloaded.json()["route_comparison"]["scenarios"]
    }
    assert reopened_rows[rejected_bundle_id]["recommended_for_selection"] is True
    assert reopened_rows[rejected_bundle_id]["scenario_id"] == rejected_scenario_id
    assert reopened_rows[other_bundle_id]["state"] == reranked_rows[other_bundle_id]["state"]


def _rerank_routes(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, list[InventoryBundle], list[str], dict[str, str]]:
    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "fixtures/itinerary/feasibility/coherent_low_friction_route.json"
    )
    one_base = json.loads(fixture_path.read_text(encoding="utf-8"))
    one_base["bundle_id"] = "bundle:route-a"
    two_bases = deepcopy(one_base)
    two_bases["bundle_id"] = "bundle:route-b"
    alt_lodging = deepcopy(one_base["lodging_options"][0])
    alt_lodging.update(option_id="lodg-alt", name="Alt Hotel", destination_id="dest-osaka")
    alt_lodging["location_summary"]["destination_id"] = "dest-osaka"
    two_bases["lodging_options"].append(alt_lodging)
    two_bases["composition_summary"]["component_option_ids"].append("lodg-alt")
    all_bundles = [InventoryBundle.from_dict(payload) for payload in (one_base, two_bases)]
    visible = list(all_bundles)
    bundle_order = ["bundle:route-a", "bundle:route-b"]
    bundle_ranked_results = scenarios_service._bundle_ranked_results

    def controlled_ranks(
        ranked_results: RankedResultSet, bundles: list[InventoryBundle]
    ) -> RankedResultSet:
        ranked = bundle_ranked_results(ranked_results, bundles)
        ranks = {bundle_id: rank for rank, bundle_id in enumerate(bundle_order, start=1)}
        for result in ranked.results:
            assert result.target_bundle_id is not None
            result.rank = ranks[result.target_bundle_id]
        return ranked

    monkeypatch.setattr(
        workspace_service, "assemble_inventory_bundles_for_trip", lambda **_kwargs: visible
    )
    monkeypatch.setattr(scenarios_service, "_bundle_ranked_results", controlled_ranks)
    created = client.post(
        "/api/trips",
        json={
            "title": "Rerank feedback regression",
            "mode": "leisure",
            "trip_frame": {"duration_days": 4, "primary_regions": ["Kyoto"]},
        },
    )
    assert created.status_code == 201, created.text
    trip_id = created.json()["trip"]["trip_id"]
    initial = client.get(f"/api/workspace/{trip_id}")
    assert initial.status_code == 200, initial.text
    scenario_ids = {
        scenario["bundle_id"]: scenario["scenario_id"]
        for scenario in initial.json()["scenario_search"]["scenarios"]
    }
    return trip_id, visible, bundle_order, scenario_ids


def _route_states(response: Any) -> dict[str, str]:
    assert response.status_code == 200, response.text
    return {
        row["bundle_id"]: row["state"] for row in response.json()["route_comparison"]["scenarios"]
    }


def _stored_presentation(trip_id: str) -> dict[str, Any]:
    with get_session_factory()() as db_session:
        session = db_session.get(PersistedPlanningSessionState, f"session:{trip_id}")
        assert session is not None
        return dict(session.recent_option_presentations[0])


def test_workspace_reject_after_rerank_keeps_unbound_upgrade_rejection_without_rank_binding(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    trip_id, _visible, bundle_order, scenario_ids = _rerank_routes(client, monkeypatch)
    url = f"/api/workspace/{trip_id}"
    legacy_id = f"scenario:{trip_id}:1"
    with get_session_factory()() as db_session:
        session = db_session.get(PersistedPlanningSessionState, f"session:{trip_id}")
        assert session is not None
        presentation = dict(session.recent_option_presentations[0])
        # A pre-upgrade record: rank-only rejection and neither new metadata field.
        presentation.pop("rejected_bundle_ids", None)
        presentation.pop("scenario_bundle_ids", None)
        presentation["surfaced_option_ids"] = [legacy_id, f"scenario:{trip_id}:2"]
        presentation["highlighted_option_id"] = legacy_id
        presentation["selected_option_id"] = None
        presentation["rejected_option_ids"] = [legacy_id]
        session.recent_option_presentations = [presentation]
        db_session.commit()

    bundle_order.reverse()
    upgraded = client.get(url)
    # The current rank never proves which bundle the old rank-1 ID named.
    assert set(_route_states(upgraded).values()) <= {"baseline", "active", "fallback"}
    stored = _stored_presentation(trip_id)
    assert stored["unbound_rejected_option_ids"] == [legacy_id]
    assert client.get(url).status_code == 200
    assert _stored_presentation(trip_id)["unbound_rejected_option_ids"] == [legacy_id]

    with get_session_factory()() as db_session:
        session = db_session.get(PersistedPlanningSessionState, f"session:{trip_id}")
        assert session is not None
        presentation = dict(session.recent_option_presentations[0])
        presentation["scenario_bundle_ids"] = {
            **presentation["scenario_bundle_ids"],
            legacy_id: "bundle:route-a",
        }
        presentation["surfaced_option_ids"] = list(reversed(presentation["surfaced_option_ids"]))
        session.recent_option_presentations = [presentation]
        db_session.commit()

    bound = client.get(url)
    assert _route_states(bound)["bundle:route-a"] == "rejected"
    assert _route_states(bound)["bundle:route-b"] != "rejected"
    assert _stored_presentation(trip_id)["rejected_bundle_ids"] == ["bundle:route-a"]
    assert scenario_ids["bundle:route-a"] in _stored_presentation(trip_id)["rejected_option_ids"]


def test_workspace_reject_after_rerank_feedback_survives_disappearance_and_return(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    trip_id, visible, bundle_order, scenario_ids = _rerank_routes(client, monkeypatch)
    url = f"/api/workspace/{trip_id}"
    route_a, route_b = visible
    for bundle_id, action_type in (("bundle:route-a", "reject"), ("bundle:route-b", "keep")):
        acted = client.post(
            f"{url}/route-options/{scenario_ids[bundle_id]}/action",
            json={"action_type": action_type},
        )
        assert acted.status_code == 200, acted.text
    before = _route_states(client.get(url))
    fallback_note = f"fallback:{scenario_ids['bundle:route-b']}"

    visible[:] = [route_a]
    assert _route_states(client.get(url)) == {"bundle:route-a": "rejected"}
    assert fallback_note in _stored_presentation(trip_id)["notes"]

    # Saved-only interval: no measured routes at all.
    visible[:] = []
    saved_only = client.get(url)
    assert saved_only.status_code == 200, saved_only.text
    assert client.get(url).status_code == 200
    stored = _stored_presentation(trip_id)
    assert stored["rejected_bundle_ids"] == ["bundle:route-a"]
    assert set(stored["rejected_option_ids"]) <= set(stored["surfaced_option_ids"])
    assert stored["selected_option_id"] in {None, *stored["surfaced_option_ids"]}

    visible[:] = [route_b, route_a]
    bundle_order.reverse()
    assert _route_states(client.get(url)) == before
    assert before["bundle:route-a"] == "rejected"
    assert fallback_note in _stored_presentation(trip_id)["notes"]


def test_workspace_reject_after_rerank_stale_refresh_cannot_overwrite_rejection(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    trip_id, _visible, bundle_order, scenario_ids = _rerank_routes(client, monkeypatch)
    url = f"/api/workspace/{trip_id}"
    with get_session_factory()() as db_session:
        record = db_session.get(PersistedTrip, trip_id)
        assert record is not None
        user = AuthenticatedUser(user_id=record.user_id, email="", display_name="")
    build_search = workspace_service._build_runtime_scenario_search_for_trip
    interleaved: list[str] = []

    def search_then_commit_rejection(**kwargs: Any) -> dict[str, Any]:
        result = build_search(**kwargs)
        if not interleaved:
            # The refresh has already read its session; a route action commits now.
            interleaved.append("reject")
            with get_session_factory()() as other_session:
                workspace_service.submit_workspace_route_option_action(
                    other_session,
                    user=user,
                    trip_id=trip_id,
                    option_id=scenario_ids["bundle:route-a"],
                    action_type="reject",
                )
        return result

    monkeypatch.setattr(
        workspace_service, "_build_runtime_scenario_search_for_trip", search_then_commit_rejection
    )
    bundle_order.reverse()
    assert client.get(url).status_code == 200
    assert interleaved == ["reject"]
    assert _stored_presentation(trip_id)["rejected_bundle_ids"] == ["bundle:route-a"]
    assert _route_states(client.get(url))["bundle:route-a"] == "rejected"


def test_workspace_reject_after_rerank_direct_baseline_requires_reopen(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    trip_id, _visible, bundle_order, scenario_ids = _rerank_routes(client, monkeypatch)
    url = f"/api/workspace/{trip_id}"
    action_url = f"{url}/route-options/{scenario_ids['bundle:route-a']}/action"
    assert client.post(action_url, json={"action_type": "reject"}).status_code == 200
    bundle_order.reverse()
    assert _route_states(client.get(url))["bundle:route-a"] == "rejected"

    def baseline_events() -> list[PersistedPlannerAction]:
        with get_session_factory()() as db_session:
            return list(
                db_session.scalars(
                    select(PersistedPlannerAction).where(
                        PersistedPlannerAction.trip_id == trip_id,
                        PersistedPlannerAction.action_type == "route_option_make_baseline",
                    )
                ).all()
            )

    refused = client.post(action_url, json={"action_type": "make_baseline"})
    assert refused.status_code == 400, refused.text
    assert baseline_events() == []
    assert _route_states(client.get(url))["bundle:route-a"] == "rejected"

    assert client.post(action_url, json={"action_type": "reopen"}).status_code == 200
    promoted = client.post(action_url, json={"action_type": "make_baseline"})
    assert _route_states(promoted)["bundle:route-a"] == "baseline"
    assert len(baseline_events()) == 1


def test_workspace_route_option_actions_update_comparison_and_ledger(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Scandinavia route workbench",
            "summary": "Keep multiple route options available for comparison.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-07-04",
                "end_date": "2026-07-12",
                "duration_days": 9,
                # Two stops: real travel burden stays inside the feasibility guard so this
                # test keeps exercising route-option actions rather than feasibility.
                "primary_regions": ["Stockholm", "Oslo"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    initial = client.get(f"/api/workspace/{trip_id}")
    assert initial.status_code == 200
    initial_payload = initial.json()
    route_options = initial_payload["route_comparison"]["scenarios"]
    assert route_options
    # Only options the pipeline derived. The comparison used to be padded to three with
    # fixed-offset clones of the lead, which this test's ">= 2" was relying on.
    assert 1 <= len(route_options) <= 4
    assert route_options[0]["state"] == "baseline"
    assert route_options[0]["purpose"]
    assert isinstance(route_options[0]["confidence"], float)
    assert isinstance(route_options[0]["unresolved_questions"], list)
    assert "open_question" in route_options[0]
    assert route_options[0]["available_actions"]
    assert "available_action" in route_options[0]
    if route_options[0]["unresolved_questions"]:
        assert route_options[0]["open_question"] == route_options[0]["unresolved_questions"][0]
    else:
        assert route_options[0]["open_question"] is None
    assert route_options[0]["available_action"] == route_options[0]["available_actions"][0]
    marker = route_options[0]["map_view"]["place_markers"][0]
    assert marker["description"] == "First stop on this route."
    assert marker["source_refs"]
    segment = route_options[0]["map_view"]["rough_route_geometry"][0]
    assert segment["source_refs"] == marker["source_refs"]
    assert segment["provider_distance_available"] is False
    assert segment["distance_verification_state"] == "duration_estimate_only"
    assert segment["unavailable_reason"]

    candidate = route_options[min(1, len(route_options) - 1)]
    candidate_id = candidate["route_option_id"]
    baseline_response = client.post(
        f"/api/workspace/{trip_id}/route-options/{candidate_id}/action",
        json={"action_type": "make_baseline"},
    )

    assert baseline_response.status_code == 200, baseline_response.text
    baseline_payload = baseline_response.json()
    assert baseline_payload["route_comparison"]["lead_scenario_id"] == candidate_id
    baseline_row = next(
        item
        for item in baseline_payload["route_comparison"]["scenarios"]
        if item["route_option_id"] == candidate_id
    )
    assert baseline_row["state"] == "baseline"
    assert baseline_payload["activity_log"][0]["event_kind"] == "decision_recorded"
    assert "comparison baseline" in baseline_payload["activity_log"][0]["summary"]

    rejected_id = route_options[0]["route_option_id"]
    rejected_response = client.post(
        f"/api/workspace/{trip_id}/route-options/{rejected_id}/action",
        json={"action_type": "reject"},
    )

    assert rejected_response.status_code == 200, rejected_response.text
    rejected_payload = rejected_response.json()
    rejected_row = next(
        item
        for item in rejected_payload["route_comparison"]["scenarios"]
        if item["route_option_id"] == rejected_id
    )
    assert rejected_row["state"] == "rejected"
    assert [action["action_type"] for action in rejected_row["available_actions"]] == ["reopen"]
    assert rejected_payload["activity_log"][0]["event_kind"] == "option_rejected"

    reopened_response = client.post(
        f"/api/workspace/{trip_id}/route-options/{rejected_id}/action",
        json={"action_type": "reopen"},
    )

    assert reopened_response.status_code == 200, reopened_response.text
    reopened_payload = reopened_response.json()
    reopened_row = next(
        item
        for item in reopened_payload["route_comparison"]["scenarios"]
        if item["route_option_id"] == rejected_id
    )
    # A reopened option rejoins the comparison. When it is the only option the pipeline
    # derived, it is necessarily the baseline again; otherwise it returns as an alternative.
    expected_states = {"baseline"} if len(route_options) == 1 else {"active", "fallback"}
    assert reopened_row["state"] in expected_states
    if len(route_options) > 1:
        # An alternative can be promoted; the sole option already is the baseline.
        assert any(
            action["action_type"] == "make_baseline" for action in reopened_row["available_actions"]
        )
    assert f"reopened:{rejected_id}" not in json.dumps(reopened_payload)

    reloaded = client.get(f"/api/workspace/{trip_id}")
    assert reloaded.status_code == 200
    assert reloaded.json()["route_comparison"]["lead_scenario_id"] == candidate_id

    with get_session_factory()() as db_session:
        actions = db_session.scalars(
            select(PersistedPlannerAction)
            .where(PersistedPlannerAction.trip_id == trip_id)
            .order_by(PersistedPlannerAction.occurred_at.desc())
        ).all()

    assert actions[0].action_type == "route_option_reopen"
    assert actions[1].action_type == "route_option_reject"
    assert actions[2].action_type == "route_option_make_baseline"
    assert actions[2].option_id == candidate_id
    assert actions[2].payload["route_option_action"] == "make_baseline"


def test_workspace_option_feedback_rejects_unknown_option_id(client: TestClient) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Lisbon revisit",
            "summary": "Reject invalid option identifiers.",
            "mode": "leisure",
            "trip_frame": {"duration_days": 4, "primary_regions": ["Lisbon"]},
        },
    )
    trip_id = created.json()["trip"]["trip_id"]
    initial = client.get(f"/api/workspace/{trip_id}")

    invalid = client.post(
        f"/api/workspace/{trip_id}/planner/options/option:missing/feedback",
        json=_planner_feedback_body(
            initial.json(), action_type="save_as_fallback", decision_id=None
        ),
    )

    assert invalid.status_code == 400
    assert invalid.json()["detail"].startswith("The workspace request was invalid.")


def test_workspace_activity_log_is_capped_for_persisted_trips(client: TestClient) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Tokyo sprint",
            "summary": "Exercise workspace activity log caps.",
            "mode": "business",
            "trip_frame": {"duration_days": 2, "primary_regions": ["Tokyo"]},
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]
    initial = client.get(f"/api/workspace/{trip_id}")
    assert initial.status_code == 200, initial.text
    workspace_payload = initial.json()
    option_id = workspace_payload["planner_panel_state"]["option_set"]["options"][0]["option_id"]
    for index in range(55):
        action_type = "save_as_fallback" if index % 2 == 0 else "reject"
        response = client.post(
            f"/api/workspace/{trip_id}/planner/options/{option_id}/feedback",
            json=_planner_feedback_body(
                workspace_payload, action_type=action_type, decision_id=None
            ),
        )
        assert response.status_code == 200

    reloaded = client.get(f"/api/workspace/{trip_id}")

    assert reloaded.status_code == 200
    assert len(reloaded.json()["activity_log"]) == 50


def test_workspace_endpoint_hides_other_users_persisted_trips(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Kyoto Spring",
            "summary": "Food and gardens",
            "mode": "leisure",
            "trip_frame": {"duration_days": 7},
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]

    client.post("/api/auth/logout")
    client.post(
        "/api/auth/signup",
        json={
            "email": "other@example.com",
            "password": "password123",
            "display_name": "Other User",
        },
    )

    response = client.get(f"/api/workspace/{trip_id}")

    assert response.status_code == 404


def test_planner_panel_state_surfaces_stored_policy_fallback_notice_for_breaker_open() -> None:
    panel_state = workspace_service._build_planner_panel_state(
        trip={
            "trip_id": "trip-fallback",
            "title": "Fallback trip",
            "mode": "business",
            "trip_frame": {"primary_regions": ["Chicago"]},
        },
        scenario_search={"scenarios": [], "explanation": [], "source_refs": []},
        session={"pending_decisions": [], "interaction_state": {}},
        saved_scenarios=[],
        activity_log=[],
        feasibility_summary={"assessment_count": 0, "assessments": []},
        policy_context=None,
        proposal_context={
            "proposal_state": {
                "proposal": {"proposal_id": "proposal:trip-fallback"},
                "summary": {
                    "submission_error": {
                        "code": "breaker_open",
                        "message": "TPP circuit breaker is open for host.",
                    }
                },
            }
        },
    )

    fallback_output = next(
        (
            item
            for item in panel_state["outputs"]
            if item["output_id"].endswith(":proposal-transport-fallback")
        ),
        None,
    )
    assert fallback_output is not None
    assert fallback_output["title"] == "Approval service is temporarily unavailable"
    assert "latest saved approval information" in fallback_output["body"]
    assert fallback_output["status"] == "caution"
    assert fallback_output["highlights"][0] == "Saved approval information is still available."


def test_planner_panel_state_surfaces_policy_sync_fallback_notice_for_breaker_open() -> None:
    panel_state = workspace_service._build_planner_panel_state(
        trip={
            "trip_id": "trip-policy-fallback",
            "title": "Policy fallback trip",
            "mode": "business",
            "trip_frame": {"primary_regions": ["Chicago"]},
        },
        scenario_search={"scenarios": [], "explanation": [], "source_refs": []},
        session={"pending_decisions": [], "interaction_state": {}},
        saved_scenarios=[],
        activity_log=[],
        feasibility_summary={"assessment_count": 0, "assessments": []},
        policy_context={
            "proposal": {"proposal_id": "proposal:trip-policy-fallback"},
            "policy_evaluation": {"status": "compliant", "notes": []},
            "summary": {
                "status": "stored_policy_fallback",
                "transport_error": {
                    "error_code": "breaker_open",
                    "message": "TPP circuit breaker is open for host.",
                },
            },
        },
        proposal_context=None,
    )

    fallback_output = next(
        (
            item
            for item in panel_state["outputs"]
            if item["output_id"].endswith(":policy-transport-fallback")
        ),
        None,
    )
    assert fallback_output is not None
    assert fallback_output["title"] == "Approval service is temporarily unavailable"
    assert "latest saved approval information" in fallback_output["body"]
    assert fallback_output["status"] == "caution"
    assert fallback_output["highlights"][0] == "Saved approval information is still available."


def test_planner_panel_state_surfaces_stored_policy_fallback_notice_for_timeout() -> None:
    panel_state = workspace_service._build_planner_panel_state(
        trip={
            "trip_id": "trip-timeout-fallback",
            "title": "Timeout fallback trip",
            "mode": "business",
            "trip_frame": {"primary_regions": ["Chicago"]},
        },
        scenario_search={"scenarios": [], "explanation": [], "source_refs": []},
        session={"pending_decisions": [], "interaction_state": {}},
        saved_scenarios=[],
        activity_log=[],
        feasibility_summary={"assessment_count": 0, "assessments": []},
        policy_context=None,
        proposal_context={
            "proposal_state": {
                "proposal": {"proposal_id": "proposal:trip-timeout-fallback"},
                "summary": {
                    "submission_error": {
                        "code": "timeout",
                        "message": "Live TPP request exceeded transport timeout.",
                    }
                },
            }
        },
    )

    fallback_output = next(
        (
            item
            for item in panel_state["outputs"]
            if item["output_id"].endswith(":proposal-transport-fallback")
        ),
        None,
    )
    assert fallback_output is not None
    assert fallback_output["title"] == "Approval service request timed out"
    assert "latest saved approval information" in fallback_output["body"]
    assert fallback_output["status"] == "caution"
    assert fallback_output["highlights"][0] == "Saved approval information is still available."


def test_planner_panel_state_uses_submission_error_details_code_for_timeout_fallback() -> None:
    panel_state = workspace_service._build_planner_panel_state(
        trip={
            "trip_id": "trip-timeout-details-fallback",
            "title": "Timeout details fallback trip",
            "mode": "business",
            "trip_frame": {"primary_regions": ["Chicago"]},
        },
        scenario_search={"scenarios": [], "explanation": [], "source_refs": []},
        session={"pending_decisions": [], "interaction_state": {}},
        saved_scenarios=[],
        activity_log=[],
        feasibility_summary={"assessment_count": 0, "assessments": []},
        policy_context=None,
        proposal_context={
            "proposal_state": {
                "proposal": {"proposal_id": "proposal:trip-timeout-details-fallback"},
                "summary": {
                    "submission_error": {
                        "message": "Live TPP request exceeded transport timeout.",
                        "details": {"error_code": "timeout"},
                    }
                },
            }
        },
    )

    fallback_output = next(
        (
            item
            for item in panel_state["outputs"]
            if item["output_id"].endswith(":proposal-transport-fallback")
        ),
        None,
    )
    assert fallback_output is not None
    assert fallback_output["title"] == "Approval service request timed out"
    assert "latest saved approval information" in fallback_output["body"]
    assert fallback_output["status"] == "caution"
    assert fallback_output["highlights"][0] == "Saved approval information is still available."


def test_planner_panel_state_surfaces_stored_policy_fallback_notice_for_evaluation_timeout() -> (
    None
):
    panel_state = workspace_service._build_planner_panel_state(
        trip={
            "trip_id": "trip-evaluation-timeout-fallback",
            "title": "Evaluation timeout fallback trip",
            "mode": "business",
            "trip_frame": {"primary_regions": ["Chicago"]},
        },
        scenario_search={"scenarios": [], "explanation": [], "source_refs": []},
        session={"pending_decisions": [], "interaction_state": {}},
        saved_scenarios=[],
        activity_log=[],
        feasibility_summary={"assessment_count": 0, "assessments": []},
        policy_context=None,
        proposal_context={
            "proposal_state": {
                "proposal": {"proposal_id": "proposal:trip-evaluation-timeout-fallback"},
                "summary": {
                    "evaluation_error": {
                        "code": "timeout",
                        "message": "Live TPP evaluation transport timed out.",
                    }
                },
            }
        },
    )

    fallback_output = next(
        (
            item
            for item in panel_state["outputs"]
            if item["output_id"].endswith(":proposal-transport-fallback")
        ),
        None,
    )
    assert fallback_output is not None
    assert fallback_output["title"] == "Approval service request timed out"
    assert "latest saved approval information" in fallback_output["body"]
    assert fallback_output["status"] == "caution"
    assert fallback_output["highlights"][0] == "Saved approval information is still available."


def test_planner_panel_state_surfaces_policy_sync_fallback_notice_for_timeout() -> None:
    panel_state = workspace_service._build_planner_panel_state(
        trip={
            "trip_id": "trip-policy-timeout",
            "title": "Policy timeout fallback trip",
            "mode": "business",
            "trip_frame": {"primary_regions": ["Chicago"]},
        },
        scenario_search={"scenarios": [], "explanation": [], "source_refs": []},
        session={"pending_decisions": [], "interaction_state": {}},
        saved_scenarios=[],
        activity_log=[],
        feasibility_summary={"assessment_count": 0, "assessments": []},
        policy_context={
            "proposal": {"proposal_id": "proposal:trip-policy-timeout"},
            "policy_evaluation": {"status": "compliant", "notes": []},
            "summary": {
                "status": "stored_policy_fallback",
                "transport_error": {
                    "error_code": "timeout",
                    "message": "Live TPP request exceeded transport timeout.",
                },
            },
        },
        proposal_context=None,
    )

    fallback_output = next(
        (
            item
            for item in panel_state["outputs"]
            if item["output_id"].endswith(":policy-transport-fallback")
        ),
        None,
    )
    assert fallback_output is not None
    assert fallback_output["title"] == "Approval service request timed out"
    assert "latest saved approval information" in fallback_output["body"]
    assert fallback_output["status"] == "caution"
    assert fallback_output["highlights"][0] == "Saved approval information is still available."


def _load_feasibility_fixture(name: str) -> InventoryBundle:
    fixture_path = (
        Path(__file__).resolve().parents[1] / "fixtures" / "itinerary" / "feasibility" / name
    )
    return InventoryBundle.from_dict(json.loads(fixture_path.read_text(encoding="utf-8")))


def test_feasibility_summary_payload_keeps_ready_and_blocked_bundles_distinct() -> None:
    payload = build_feasibility_summary_payload(
        [
            _load_feasibility_fixture("coherent_low_friction_route.json"),
            _load_feasibility_fixture("unrealistic_same_day_chaining.json"),
        ]
    )

    assert payload["assessment_count"] == 2
    assert payload["recommended_bundle_count"] == 1
    assert payload["blocking_bundle_count"] == 1
    statuses = {
        assessment["bundle_id"]: assessment["status"] for assessment in payload["assessments"]
    }
    assert statuses["bundle:kyoto-low-friction"] == "positive"
    assert statuses["bundle:unrealistic-same-day"] == "critical"


def test_feasibility_planner_outputs_surface_blocking_transition_details() -> None:
    summary = build_feasibility_summary_payload(
        [_load_feasibility_fixture("unrealistic_same_day_chaining.json")]
    )

    outputs = build_feasibility_planner_outputs(
        trip_id="trip-test-feasibility",
        feasibility_summary=summary,
    )

    assert outputs[0]["status"] == "critical"
    assert outputs[1]["status"] == "critical"
    assert any(
        "activity_start_window_missed" in highlight.lower().replace(" ", "_")
        or "cannot be reached inside its advertised start window" in highlight.lower()
        for highlight in outputs[1]["highlights"]
    )


_RAW_DEBUG_TOKENS_FORBIDDEN_IN_USER_COPY = (
    "runtime provider",
    "runtime_state_id",
    "fallback mode",
    "policy_state_id",
    "proposal_state_id",
    "session_state_id",
    "scenario_search_id",
)


_RAW_POLICY_PROPOSAL_RESPONSE_TOKENS = (
    "policy_state_id",
    "proposal_state_id",
    "source_request_id",
    "source_correlation_id",
    "policy-standard-2026-02",
    "org-acme",
    "sync_status",
    "execution_id",
    "exec-diagnostic-001",
    "submission_status",
    "evaluation_status",
    "submission_requires_polling",
    "polling_interval_seconds",
    "result_payload",
    "status_endpoint",
    "eval-diagnostic-001",
    "proposal:trip-diagnostic-workspace",
)


def _diagnostic_policy_state(trip_id: str) -> dict[str, Any]:
    return {
        "policy_state_id": f"policy-state:{trip_id}",
        "trip_id": trip_id,
        "owner_profile_id": f"profile:{trip_id}:business",
        "source_kind": "tpp_sync",
        "source_request_id": "policy-sync-req-diagnostic",
        "source_correlation_id": "corr-policy-diagnostic",
        "policy_id": "policy-standard-2026-02",
        "organization_id": "org-acme",
        "policy_version": "2026-02",
        "sync_status": "current",
        "imported_at": "2026-05-01T00:00:00Z",
        "constraint_set": {
            "policy_id": "policy-standard-2026-02",
            "organization_id": "org-acme",
            "policy_version": "2026-02",
            "required_booking_channels": ["Navan"],
            "approval_rules": ["international_travel"],
            "documentation_rules": ["attach_comparables"],
        },
        "organization_context": {
            "organization_id": "org-acme",
            "approved_channels": ["Navan"],
            "approval_triggers": ["international_travel"],
        },
        "freshness": {"status": "current", "last_synced_at": "2026-05-01T00:00:00Z"},
        "raw_payload": {
            "status_endpoint": "https://tpp.example.test/policies/policy-standard-2026-02",
            "result_payload": {"policy_id": "policy-standard-2026-02"},
        },
        "tags": ["diagnostic"],
        "notes": ["Use Navan for booking."],
    }


def _diagnostic_proposal_state(trip_id: str) -> dict[str, Any]:
    proposal_id = f"proposal:{trip_id}"
    follow_up = {
        "status": "resolved",
        "path": "approval",
        "title": "Ready for approval",
        "summary": "Approval packet can be sent.",
        "recommended_label": "Prepare approval packet",
        "guidance": ["Attach the saved comparable before sending."],
    }
    return {
        "proposal_state_id": f"proposal-state:{trip_id}",
        "trip_id": trip_id,
        "owner_profile_id": f"profile:{trip_id}:business",
        "proposal_id": proposal_id,
        "proposal_version": "proposal-v1",
        "scenario_id": "scenario-a",
        "organization_id": "org-acme",
        "execution_id": "exec-diagnostic-001",
        "submission_status": "succeeded",
        "evaluation_status": "succeeded",
        "proposal": {
            "proposal_id": proposal_id,
            "trip_id": trip_id,
            "constraint_set_id": "policy-standard-2026-02",
            "approval_notes": ["Manager review required before booking."],
            "comparables": [
                {
                    "category": "airfare",
                    "label": "Flexible fare",
                    "vendor": "United",
                    "booking_channel": "Navan",
                    "estimated_cost": {"currency": "USD", "typical_amount": 710.0},
                    "notes": ["Refundable alternative."],
                }
            ],
        },
        "submission": {
            "status_endpoint": "https://tpp.example.test/executions/exec-diagnostic-001",
            "polling_interval_seconds": 30,
            "execution_status": {"state": "succeeded", "terminal": True},
        },
        "evaluation": {
            "status_endpoint": "https://tpp.example.test/executions/exec-diagnostic-001",
            "result_payload": {
                "execution_id": "exec-diagnostic-001",
                "proposal_id": proposal_id,
            },
            "evaluation_result": {
                "evaluation_id": "eval-diagnostic-001",
                "proposal_id": proposal_id,
                "status": "compliant",
                "approval_requirements": [
                    {
                        "role": "manager",
                        "reason": "Manager review required before booking.",
                        "mandatory": True,
                    }
                ],
                "failure_reasons": [],
                "notes": ["Ready for approval."],
                "compliance_score": 0.98,
            },
        },
        "summary": {
            "submission_status": "succeeded",
            "submission_summary": "Packet submitted.",
            "submission_requires_polling": True,
            "evaluation_transport_status": "succeeded",
            "evaluation_result_status": "compliant",
            "approval_ready": True,
            "comparable_count": 1,
            "highlights": ["Manager review required before booking."],
            "follow_up_status": "resolved",
            "follow_up_title": follow_up["title"],
            "follow_up_summary": follow_up["summary"],
            "follow_up": follow_up,
        },
        "follow_up": follow_up,
    }


def _diagnostic_policy_context(trip_id: str) -> dict[str, Any]:
    proposal_id = f"proposal:{trip_id}"
    return {
        "policy_state": _diagnostic_policy_state(trip_id),
        "proposal": {
            "proposal_id": proposal_id,
            "trip_id": trip_id,
            "constraint_set_id": "policy-standard-2026-02",
            "approval_notes": ["Manager review required before booking."],
            "selected_options": [
                {
                    "option_id": "flight-diagnostic",
                    "label": "United 123",
                    "justification_refs": ["fare-policy"],
                }
            ],
        },
        "policy_evaluation": {
            "evaluation_id": "eval-diagnostic-001",
            "proposal_id": proposal_id,
            "status": "compliant",
            "notes": ["Policy looks ready."],
        },
        "summary": {"status": "current"},
    }


def _diagnostic_proposal_context(trip_id: str) -> dict[str, Any]:
    return {
        "proposal_state": _diagnostic_proposal_state(trip_id),
        "summary": {"status": "current"},
    }


def _diagnostic_trip_record(*, mode: str = "business") -> PersistedTrip:
    trip_id = f"trip-diagnostic-workspace-{mode}"
    timestamp = datetime(2026, 5, 1, tzinfo=UTC)
    return PersistedTrip(
        trip_id=trip_id,
        user_id="user:test",
        title="Diagnostic workspace",
        summary="Workspace with policy and proposal diagnostics.",
        mode=mode,
        status="draft",
        start_date="2026-05-04",
        end_date="2026-05-06",
        duration_days=3,
        primary_regions=["Chicago"],
        traveler_party_kind="team" if mode == "business" else "pair",
        traveler_count=2,
        traveler_notes="",
        leisure_profile_id=f"profile:{trip_id}:leisure" if mode == "leisure" else None,
        business_profile_id=f"profile:{trip_id}:business" if mode == "business" else None,
        option_set_ids=[],
        created_at=timestamp,
        updated_at=timestamp,
    )


def _build_diagnostic_workspace_payload(
    *,
    mode: str = "business",
    include_debug: bool,
) -> dict[str, Any]:
    record = _diagnostic_trip_record(mode=mode)
    return workspace_service._build_persisted_trip_workspace(
        record,
        context=workspace_service.WorkspaceBuildContext(
            policy_context=_diagnostic_policy_context(record.trip_id),
            proposal_context=_diagnostic_proposal_context(record.trip_id),
            inventory_bundles=[],
            inventory_summary={
                "bundle_count": 0,
                "bundles": [],
                "notes": [],
                "runtime_state": {
                    "status": "empty",
                    "title": "No inventory yet",
                    "summary": "No inventory has been assembled yet.",
                },
            },
            scenario_search={
                "title": "Diagnostic scenarios",
                "scenarios": [],
                "explanation": [],
                "source_refs": [],
            },
            feasibility_summary={
                "assessment_count": 0,
                "recommended_bundle_count": 0,
                "blocking_bundle_count": 0,
                "attention_bundle_count": 0,
                "notes": [],
                "assessments": [],
            },
            include_debug=include_debug,
        ),
    )


def _assert_raw_policy_proposal_tokens_absent(payload: dict[str, Any]) -> None:
    serialized = json.dumps(payload, sort_keys=True)
    for token in _RAW_POLICY_PROPOSAL_RESPONSE_TOKENS:
        assert token not in serialized


def _persist_diagnostic_policy_and_proposal(trip_id: str) -> None:
    policy_state = _diagnostic_policy_state(trip_id)
    proposal_state = _diagnostic_proposal_state(trip_id)
    with get_session_factory()() as db_session:
        trip_record = db_session.scalar(
            select(PersistedTrip).where(PersistedTrip.trip_id == trip_id)
        )
        assert trip_record is not None
        db_session.add(
            PersistedPolicyState(
                policy_state_id=policy_state["policy_state_id"],
                trip_id=trip_id,
                user_id=trip_record.user_id,
                owner_profile_id=policy_state["owner_profile_id"],
                source_kind=policy_state["source_kind"],
                source_request_id=policy_state["source_request_id"],
                source_correlation_id=policy_state["source_correlation_id"],
                policy_id=policy_state["policy_id"],
                organization_id=policy_state["organization_id"],
                policy_version=policy_state["policy_version"],
                sync_status=policy_state["sync_status"],
                imported_at=policy_state["imported_at"],
                constraint_set=policy_state["constraint_set"],
                organization_context=policy_state["organization_context"],
                freshness=policy_state["freshness"],
                raw_payload=policy_state["raw_payload"],
                tags=policy_state["tags"],
                notes=policy_state["notes"],
            )
        )
        db_session.add(
            PersistedProposalState(
                proposal_state_id=proposal_state["proposal_state_id"],
                trip_id=trip_id,
                user_id=trip_record.user_id,
                owner_profile_id=proposal_state["owner_profile_id"],
                proposal_id=proposal_state["proposal_id"],
                proposal_version=proposal_state["proposal_version"],
                scenario_id=proposal_state["scenario_id"],
                organization_id=proposal_state["organization_id"],
                execution_id=proposal_state["execution_id"],
                submission_status=proposal_state["submission_status"],
                evaluation_status=proposal_state["evaluation_status"],
                proposal_payload=proposal_state["proposal"],
                submission_record=proposal_state["submission"],
                evaluation_record=proposal_state["evaluation"],
                summary=proposal_state["summary"],
            )
        )
        if trip_record.mode == "business":
            trip_record.policy_state_id = policy_state["policy_state_id"]
        db_session.commit()


def test_workspace_response_filters_business_policy_proposal_diagnostics_by_default() -> None:
    payload = _build_diagnostic_workspace_payload(include_debug=False)

    assert payload["policy_state"]["organization_id"] == "org-acme"
    assert payload["policy_state"]["constraint_set"]["policy_id"] == "policy-standard-2026-02"
    # Only the two submission fields are public; verify diagnostics everywhere else.
    diagnostic_payload = deepcopy(payload)
    diagnostic_payload["policy_state"].pop("organization_id")
    diagnostic_payload["policy_state"]["constraint_set"].pop("policy_id")
    _assert_raw_policy_proposal_tokens_absent(diagnostic_payload)
    assert payload["policy_state"]["constraint_set"]["required_booking_channels"] == ["Navan"]
    assert "organization_id" not in payload["policy_state"]["constraint_set"]
    assert "policy_version" not in payload["policy_state"]["constraint_set"]
    assert payload["proposal_state"]["summary"]["approval_ready"] is True
    assert payload["proposal_state"]["follow_up"]["title"] == "Ready for approval"
    assert payload["proposal_state"]["evaluation"]["evaluation_result"] is None
    # `evaluation_result` is nulled for the public payload, so the summary must still say
    # whether a verdict exists; otherwise the UI cannot enable print/export for it.
    assert payload["proposal_state"]["summary"]["has_saved_verdict"] is True
    assert payload["planner_panel_state"]["policy_evaluation"]["notes"]
    assert "evaluation_id" not in payload["planner_panel_state"]["policy_evaluation"]
    assert "policy_state" not in payload["view_model"]["debug_state"]["sections"]
    assert "proposal_state" not in payload["view_model"]["debug_state"]["sections"]


@pytest.mark.parametrize("evaluation_result", [None, {}, "compliant", ["compliant"], True, 1])
def test_public_proposal_state_reports_missing_saved_verdict(evaluation_result: Any) -> None:
    proposal_state = {
        "proposal": {"proposal_id": "proposal:no-verdict"},
        "evaluation": {
            "status_endpoint": "https://tpp.example.test/executions/exec-no-verdict",
            "evaluation_result": evaluation_result,
        },
        "summary": {"approval_ready": True, "submission_summary": "Packet submitted."},
        "follow_up": None,
    }

    public_state = workspace_service._public_workspace_proposal_state(proposal_state)

    assert public_state is not None
    assert public_state["summary"]["approval_ready"] is True
    assert public_state["summary"]["has_saved_verdict"] is False


def test_workspace_response_includes_policy_proposal_diagnostics_in_debug_mode() -> None:
    payload = _build_diagnostic_workspace_payload(include_debug=True)
    serialized = json.dumps(payload, sort_keys=True)

    assert payload["policy_state"]["policy_state_id"] == (
        "policy-state:trip-diagnostic-workspace-business"
    )
    assert payload["proposal_state"]["proposal_state_id"] == (
        "proposal-state:trip-diagnostic-workspace-business"
    )
    assert payload["proposal_state"]["execution_id"] == "exec-diagnostic-001"
    assert "result_payload" in serialized
    assert "polling_interval_seconds" in serialized
    assert "policy_state" in payload["view_model"]["debug_state"]["sections"]
    assert "proposal_state" in payload["view_model"]["debug_state"]["sections"]


def test_workspace_endpoint_gates_leisure_policy_proposal_diagnostics(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Leisure diagnostics workspace",
            "summary": "Leisure workspace with persisted policy data should stay traveler-facing.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
            },
        },
    )
    assert created.status_code == 201
    trip_id = created.json()["trip"]["trip_id"]
    _persist_diagnostic_policy_and_proposal(trip_id)

    response = client.get(f"/api/workspace/{trip_id}")

    assert response.status_code == 200
    normal_payload = response.json()
    assert normal_payload["policy_state"] is None
    assert normal_payload["proposal_state"] is None
    assert "policy_state_id" not in normal_payload["trip_record"]["artifact_refs"]
    assert "policy_state" not in normal_payload["view_model"]["debug_state"]["sections"]
    assert "proposal_state" not in normal_payload["view_model"]["debug_state"]["sections"]
    _assert_raw_policy_proposal_tokens_absent(normal_payload)

    debug_response = client.get(f"/api/workspace/{trip_id}?debug=true")

    assert debug_response.status_code == 200
    debug_payload = debug_response.json()
    assert debug_payload["policy_state"]["policy_state_id"] == f"policy-state:{trip_id}"
    assert debug_payload["proposal_state"]["proposal_state_id"] == f"proposal-state:{trip_id}"
    assert debug_payload["proposal_state"]["execution_id"] == "exec-diagnostic-001"
    serialized_debug = json.dumps(debug_payload, sort_keys=True)
    assert "result_payload" in serialized_debug
    assert "polling_interval_seconds" in serialized_debug
    assert "policy_state" in debug_payload["view_model"]["debug_state"]["sections"]
    assert "proposal_state" in debug_payload["view_model"]["debug_state"]["sections"]


def _assert_user_summary_avoids_raw_runtime_language(view_model: dict[str, Any]) -> None:
    user_summary = view_model["user_summary"]
    next_step = view_model["next_step"]
    user_facing_strings = [user_summary["headline"], next_step["title"], next_step["summary"]]
    user_facing_strings.extend(user_summary.get("decided", []))
    user_facing_strings.extend(user_summary.get("uncertain", []))
    business_summary = view_model.get("business_summary")
    if business_summary is not None:
        user_facing_strings.append(business_summary["headline"])
        user_facing_strings.extend(business_summary.get("blockers", []))
    for value in user_facing_strings:
        lowered = value.lower()
        for token in _RAW_DEBUG_TOKENS_FORBIDDEN_IN_USER_COPY:
            assert (
                token not in lowered
            ), f"User-facing view-model copy must not leak '{token}': {value!r}"


def test_workspace_endpoint_includes_typed_view_model_for_leisure_trip(
    client: TestClient,
) -> None:
    response = client.get("/api/workspace/trip-leisure-kyoto-draft")

    assert response.status_code == 200
    payload = response.json()
    view_model = payload["view_model"]
    assert view_model is not None
    user_summary = view_model["user_summary"]
    assert user_summary["trip_mode"] == "leisure"
    assert user_summary["mode_label"] == "Leisure trip"
    assert user_summary["status"] in {"ready", "partial", "empty"}
    assert user_summary["trip_title"]
    assert user_summary["headline"]

    next_step = view_model["next_step"]
    assert next_step["title"]
    assert next_step["summary"]

    assert view_model["business_summary"] is None
    assert view_model["panel_visibility"] == {
        "show_budget_panel": True,
        "show_policy_posture": False,
        "show_proposal_panel": False,
        "show_approval_readiness_panel": False,
    }
    assert view_model["policy_presentation"]["active_policy_state"] is False
    assert view_model["policy_presentation"]["posture_label"] == "Not applicable"

    debug_state = view_model["debug_state"]
    assert "runtime_state" in debug_state["sections"]
    assert "policy_state" not in debug_state["sections"]
    assert "proposal_state" not in debug_state["sections"]
    assert (
        debug_state["sections"]["runtime_state"]["payload"]["status"]
        == payload["runtime_state"]["status"]
    )

    _assert_user_summary_avoids_raw_runtime_language(view_model)


def test_workspace_endpoint_includes_typed_view_model_for_business_trip(
    client: TestClient,
) -> None:
    response = client.get("/api/workspace/trip-business-client-summit")

    assert response.status_code == 200
    payload = response.json()
    view_model = payload["view_model"]
    assert view_model is not None
    user_summary = view_model["user_summary"]
    assert user_summary["trip_mode"] == "business"
    assert user_summary["mode_label"] == "Business trip"

    business_summary = view_model["business_summary"]
    assert business_summary is not None
    assert business_summary["approval_status"] in {
        "not_applicable",
        "not_ready",
        "in_review",
        "approved",
        "needs_attention",
    }
    assert business_summary["headline"]
    assert view_model["panel_visibility"]["show_policy_posture"] is True
    assert view_model["panel_visibility"]["show_proposal_panel"] is True
    assert view_model["panel_visibility"]["show_approval_readiness_panel"] is True
    assert view_model["policy_presentation"]["posture_label"] in {
        "Approval not started",
        "Ready for approval",
        "Waiting for policy review",
        "Needs exception",
        "Needs follow-up",
        "Not ready for approval",
        "Policy state available",
    }

    debug_state = view_model["debug_state"]
    assert "runtime_state" in debug_state["sections"]

    _assert_user_summary_avoids_raw_runtime_language(view_model)


def test_workspace_view_model_builder_handles_empty_runtime_state() -> None:
    payload = {
        "trip_record": {
            "trip": {"title": "Bare workspace", "mode": "leisure"},
        },
        "runtime_state": {"status": "empty", "title": "", "summary": ""},
        "saved_scenarios": [],
        "inventory_summary": {"bundle_count": 0},
        "feasibility_summary": {"attention_bundle_count": 0},
    }

    view_model = workspace_service._build_workspace_view_model(payload)

    assert view_model["user_summary"]["status"] == "empty"
    assert view_model["next_step"]["blocked"] is True
    assert view_model["business_summary"] is None
    assert view_model["debug_state"]["sections"]["runtime_state"]["payload"]["status"] == "empty"


def test_business_trip_with_no_proposal_is_not_ready() -> None:
    status, headline, blockers = workspace_view_model._workspace_approval_status(
        {}, trip_mode="business"
    )

    assert status == "not_ready"
    assert headline == "Approval is not ready yet."
    assert "not required" not in headline.lower()
    assert blockers == []


def test_workspace_view_model_builder_preserves_business_empty_proposal_status() -> None:
    payload = {
        "trip_record": {
            "trip": {"title": "Business approval workspace", "mode": "business"},
        },
        "runtime_state": {"status": "empty", "title": "", "summary": ""},
        "saved_scenarios": [],
        "inventory_summary": {"bundle_count": 0},
        "feasibility_summary": {"attention_bundle_count": 0},
        "proposal_state": {},
    }

    view_model = workspace_service._build_workspace_view_model(payload)

    assert view_model["business_summary"]["approval_status"] == "not_ready"
    assert view_model["business_summary"]["blockers"] == []
    # The headline names the first missing step rather than stopping at "not ready" (#1840).
    assert view_model["business_summary"]["headline"].startswith(
        "Approval is not ready yet: this trip still needs a destination"
    )


def test_leisure_trip_still_reports_approval_not_required() -> None:
    status, headline, blockers = workspace_view_model._workspace_approval_status(
        {}, trip_mode="leisure"
    )

    assert status == "not_applicable"
    assert headline == "Approval is not required yet."
    assert blockers == []


def test_workspace_view_model_keeps_active_leisure_policy_state_visible() -> None:
    payload = {
        "trip_record": {
            "trip": {"title": "Leisure exception workspace", "mode": "leisure"},
        },
        "runtime_state": {"status": "ready", "title": "Ready", "summary": "Ready"},
        "saved_scenarios": [{"saved_scenario_id": "scenario-1"}],
        "inventory_summary": {"bundle_count": 1},
        "feasibility_summary": {"attention_bundle_count": 0},
        "proposal_state": {
            "execution_id": "exec-active-leisure",
            "submission_status": "submitted",
            "evaluation_status": "completed",
            "summary": {
                "submission_status": "submitted",
                "evaluation_result_status": "failed",
                "follow_up_status": "exception_required",
                "approval_ready": False,
                "highlights": ["A lodging exception needs review."],
            },
        },
    }

    view_model = workspace_service._build_workspace_view_model(payload)

    assert view_model["business_summary"] is None
    assert view_model["panel_visibility"]["show_policy_posture"] is True
    assert view_model["panel_visibility"]["show_proposal_panel"] is True
    assert view_model["policy_presentation"]["posture_label"] == "Needs exception"
    assert "proposal_state" in view_model["debug_state"]["sections"]


def test_workspace_view_model_debug_sections_preserve_raw_payload_shapes() -> None:
    saved_scenarios = [{"saved_scenario_id": "scenario-1"}]
    activity_log = [{"activity_event_id": "activity-1"}]
    payload = {
        "trip_record": {
            "trip": {"title": "Raw debug workspace", "mode": "leisure"},
        },
        "runtime_state": {"status": "ready", "title": "Ready", "summary": "Ready"},
        "saved_scenarios": saved_scenarios,
        "inventory_summary": {"bundle_count": 1},
        "feasibility_summary": {"attention_bundle_count": 0},
        "activity_log": activity_log,
    }

    view_model = workspace_service._build_workspace_view_model(payload)
    debug_sections = view_model["debug_state"]["sections"]

    assert debug_sections["saved_scenarios"]["payload"] == saved_scenarios
    assert debug_sections["activity_log"]["payload"] == activity_log


def test_get_workspace_payload_shape_unchanged(client: TestClient) -> None:
    """Refactor guard for #1371: get_workspace_payload's top-level contract is stable
    across the seeded leisure and business trips (the fixture-path it now delegates to)."""
    expected_keys = {
        "trip_record",
        "sample_data",
        "session",
        "saved_scenarios",
        "scenario_comparison",
        "scenario_search",
        "ranking",
        "route_comparison",
        "runtime_scenario_comparison",
        "activity_log",
        "planning_ledger",
        "planning_notebook",
        "planner_memory",
        "planner_panel_state",
        "runtime_state",
        "feasibility_summary",
        "inventory_summary",
        "budget_state",
        "policy_state",
        "proposal_state",
        "view_model",
    }
    for trip_id in ("trip-leisure-kyoto-draft", "trip-business-client-summit"):
        response = client.get(f"/api/workspace/{trip_id}")
        assert response.status_code == 200, trip_id
        payload = response.json()
        assert set(payload.keys()) == expected_keys, trip_id
        assert payload["view_model"]
        assert payload["planner_panel_state"]["trip"]["trip_id"] == trip_id

    # Content that flows through the #1371 extracted sub-builders
    # (_load_persisted_workspace_inputs -> _assemble_persisted_workspace_context):
    leisure = client.get("/api/workspace/trip-leisure-kyoto-draft").json()
    assert leisure["scenario_search"]["scenarios"]
    assert "bundle_count" in leisure["inventory_summary"]
    assert leisure["runtime_state"]["status"]


@pytest.mark.parametrize(
    "counts", [{"airfare": True}, {"airfare": -1}, {"airfare": "2"}, [1], {"": 2}]
)
def test_workspace_invalid_stored_comparable_counts_remain_unavailable(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    counts: Any,
) -> None:
    bundles = workspace_service.assemble_inventory_bundles_for_trip(
        trip_id="trip-business-client-summit", trip_mode="business"
    )
    monkeypatch.setattr(
        workspace_service,
        "_build_workspace_inventory_inputs",
        lambda record: (bundles, workspace_service.build_inventory_summary_payload(bundles)),
    )
    created = client.post(
        "/api/trips",
        json={
            "title": "Invalid comparable counts",
            "summary": "Retain explicit policy errors",
            "mode": "business",
            "trip_frame": {"duration_days": 2, "primary_regions": ["Chicago"]},
        },
    )
    trip_id = created.json()["trip"]["trip_id"]
    fixture = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "tests/fixtures/integrations/tpp/policy/standard_policy_sync.json"
        ).read_text()
    )
    assert (
        client.put(
            f"/api/workspace/{trip_id}/policy",
            json={
                "request": fixture["request"],
                "response": fixture["response"],
            },
        ).status_code
        == 200
    )
    with get_session_factory()() as db_session:
        state = db_session.get(PersistedPolicyState, f"policy-state:{trip_id}")
        assert state is not None
        state.organization_context = {
            **state.organization_context,
            "comparable_requirements": counts,
        }
        db_session.commit()
    policy = client.get(f"/api/workspace/{trip_id}/policy")
    assert policy.status_code == 200
    assert policy.json()["summary"]["status"] == "policy_state_invalid"
    assert policy.json()["policy_evaluation"]["status"] == "policy_unavailable"
    response = client.get(f"/api/workspace/{trip_id}")
    assert response.status_code == 200
    assert response.json()["scenario_search"]["scenarios"]
    assert client.get(f"/api/workspace/{trip_id}/scenarios/compare").status_code == 200


def test_malformed_date_regression_seeded_bad_date_returns_200_with_inventory_issue(
    client: TestClient,
) -> None:
    """Malformed date regression: seeded bad-date workspace returns 200 with an inventory issue."""
    from trip_planner.persistence.db import get_session_factory
    from trip_planner.persistence.models.trip import PersistedTrip

    # First, create a valid trip via API to get authentication working
    # The client fixture signs up workspace@example.com but doesn't login
    # So we need to create a trip that belongs to that user
    client.post(
        "/api/auth/login",
        json={"email": "workspace@example.com", "password": "password123"},
    )

    # Create a valid trip first
    create_response = client.post(
        "/api/trips",
        json={
            "title": "Malformed date test",
            "summary": "Test",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-10-05",
                "duration_days": 5,
                "primary_regions": ["Kyoto"],
            },
        },
    )
    assert create_response.status_code == 201
    trip_id = create_response.json()["trip"]["trip_id"]

    # Now manually update the database to have a malformed date
    with get_session_factory()() as session:
        trip = session.scalar(select(PersistedTrip).where(PersistedTrip.trip_id == trip_id))
        assert trip is not None
        trip.start_date = "not-a-date"  # Malformed date
        session.commit()

    # Force a new request to ensure we get fresh data
    # Get workspace should return 200
    response = client.get(f"/api/workspace/{trip_id}")
    assert response.status_code == 200, response.text

    # Check for inventory issue
    payload = response.json()
    assert "inventory_summary" in payload
    assert "runtime_state" in payload["inventory_summary"]
    issues = payload["inventory_summary"]["runtime_state"].get("issues", [])
    malformed_date_issues = [
        issue for issue in issues if issue.get("code") == "malformed_inventory_date"
    ]
    assert (
        len(malformed_date_issues) >= 1
    ), f"Expected malformed_inventory_date issue in runtime_state.issues, got: {issues}"
    assert "malformed" in malformed_date_issues[0]["message"].lower()
    assert payload["inventory_summary"]["runtime_state"]["status"] == "partial"
