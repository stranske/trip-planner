"""Workspace active saved-scenario selection (issue #2178).

Acceptance criteria from #2178 map to the following commands:

- Proposal follows both switch directions:
  ``python3 -m pytest tests/app/test_active_saved_scenario.py::test_proposal_follows_the_chosen_idea -q -m 'not slow'``
- Foreign-trip idea is refused with 400:
  ``python3 -m pytest tests/app/test_active_saved_scenario.py::test_idea_from_another_trip_is_refused -q -m 'not slow'``
- Plan tab highlights the chosen card:
  ``npm --prefix frontend test -- --run src/routes/WorkspacePage.test.tsx -t "switches the active saved idea"``
- Deliberate-break gate (proposal must not follow an unpersisted switch):
  ``python3 -m pytest tests/app/test_active_saved_scenario.py::test_proposal_ignores_unpersisted_active_switch -q -m 'not slow'``

Manual deliberate break for ``test_proposal_follows_the_chosen_idea`` (comment out
``session_record.current_saved_scenario_id = saved_scenario_id`` in
``trip_planner/app/services/workspace_active_saved_scenario.py``) is recorded in PR #2184.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.app.tpp_intercept import seed_policy
from trip_planner.app.routes import workspace as workspace_routes
from trip_planner.app.services import (
    workspace_active_saved_scenario as active_saved_service,
)
from trip_planner.persistence.models.scenario import PersistedSavedScenario


def _prepare_trip_with_saved_ideas(
    client: TestClient,
) -> tuple[str, str, str]:
    created = client.post(
        "/api/trips",
        json={
            "title": "Active idea selection",
            "summary": "Switch the active saved route idea.",
            "mode": "business",
            "trip_frame": {
                "origin": "Seattle",
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
            },
        },
    )
    assert created.status_code == 201, created.text
    trip_id = created.json()["trip"]["trip_id"]
    seed_policy(client, trip_id)
    priced = client.put(
        f"/api/workspace/{trip_id}/prices",
        json={"component": "transport", "amount": 620.0, "currency": "USD"},
    )
    assert priced.status_code == 200, priced.text
    workspace = client.get(f"/api/workspace/{trip_id}?debug=true").json()
    scenario_rows = workspace["runtime_scenario_comparison"]["scenarios"]
    assert scenario_rows, workspace
    base_refs = dict(workspace["saved_scenarios"][0]["versions"][0]["snapshot_refs"])
    base_refs["itinerary_scenario_id"] = scenario_rows[0]["scenario_id"]
    base_refs["policy_state_id"] = workspace["policy_state"]["policy_state_id"]

    first = client.post(
        f"/api/trips/{trip_id}/saved-scenarios",
        json={
            "title": "Baseline route",
            "label": "compliant_first",
            "snapshot_refs": base_refs,
        },
    )
    assert first.status_code == 201, first.text
    first_id = first.json()["saved_scenario"]["saved_scenario_id"]

    second = client.post(
        f"/api/trips/{trip_id}/saved-scenarios",
        json={
            "title": "Alternate route",
            "label": "compliant_first",
            "snapshot_refs": base_refs,
        },
    )
    assert second.status_code == 201, second.text
    second_id = second.json()["saved_scenario"]["saved_scenario_id"]
    return trip_id, first_id, second_id


def _set_active_saved_scenario(client: TestClient, trip_id: str, saved_scenario_id: str) -> dict:
    response = client.put(
        f"/api/workspace/{trip_id}/active-saved-scenario",
        json={"saved_scenario_id": saved_scenario_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_proposal_follows_the_chosen_idea(
    tpp_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TRIP_PLANNER_ALLOW_FIXTURE_TPP_RESPONSES", "true")
    trip_id, first_id, second_id = _prepare_trip_with_saved_ideas(tpp_client)

    switched = _set_active_saved_scenario(tpp_client, trip_id, second_id)
    assert switched["session"]["current_saved_scenario_id"] == second_id
    submitted_second = tpp_client.post(f"/api/workspace/{trip_id}/proposal/submit", json={})
    assert submitted_second.status_code == 200, submitted_second.text
    source_second = submitted_second.json()["proposal_state"]["proposal"]["source_version"]
    assert source_second["saved_scenario_id"] == second_id

    restored = _set_active_saved_scenario(tpp_client, trip_id, first_id)
    assert restored["session"]["current_saved_scenario_id"] == first_id
    submitted_first = tpp_client.post(f"/api/workspace/{trip_id}/proposal/submit", json={})
    assert submitted_first.status_code == 200, submitted_first.text
    source_first = submitted_first.json()["proposal_state"]["proposal"]["source_version"]
    assert source_first["saved_scenario_id"] == first_id


def test_idea_from_another_trip_is_refused(tpp_client: TestClient) -> None:
    trip_a, active_first_id, _ = _prepare_trip_with_saved_ideas(tpp_client)
    _set_active_saved_scenario(tpp_client, trip_a, active_first_id)
    _trip_b, foreign_id, _ = _prepare_trip_with_saved_ideas(tpp_client)

    response = tpp_client.put(
        f"/api/workspace/{trip_a}/active-saved-scenario",
        json={"saved_scenario_id": foreign_id},
    )
    assert response.status_code == 400, response.text

    after = tpp_client.get(f"/api/workspace/{trip_a}").json()
    assert after["session"]["current_saved_scenario_id"] == active_first_id


def _set_active_without_persisting_choice(
    db_session: Session,
    *,
    user: Any,
    trip_id: str,
    saved_scenario_id: str,
    include_debug: bool = True,
) -> dict[str, Any]:
    """Deliberate-break helper: validate the idea but skip persisting the session choice."""
    record = active_saved_service._get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    scenario_record = db_session.scalar(
        select(PersistedSavedScenario).where(
            PersistedSavedScenario.saved_scenario_id == saved_scenario_id
        )
    )
    if scenario_record is None or scenario_record.trip_id != trip_id:
        raise ValueError(
            f"Saved scenario '{saved_scenario_id}' is not available for trip '{trip_id}'."
        )
    active_saved_service._get_or_create_workspace_session_record(db_session, record=record)
    payload = active_saved_service.get_workspace_payload(
        db_session,
        user=user,
        trip_id=trip_id,
        include_debug=include_debug,
    )
    if payload is None:
        raise active_saved_service.WorkspaceTripNotFoundError(f"Trip '{trip_id}' was not found.")
    return payload


def test_proposal_ignores_unpersisted_active_switch(
    tpp_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #2178 deliberate-break gate: proposal must follow a persisted active idea."""
    monkeypatch.setenv("TRIP_PLANNER_ALLOW_FIXTURE_TPP_RESPONSES", "true")
    trip_id, first_id, second_id = _prepare_trip_with_saved_ideas(tpp_client)
    _set_active_saved_scenario(tpp_client, trip_id, first_id)
    monkeypatch.setattr(
        workspace_routes,
        "set_workspace_active_saved_scenario",
        _set_active_without_persisting_choice,
    )

    broken_switch = tpp_client.put(
        f"/api/workspace/{trip_id}/active-saved-scenario",
        json={"saved_scenario_id": second_id},
    )
    assert broken_switch.status_code == 200, broken_switch.text
    after = tpp_client.get(f"/api/workspace/{trip_id}").json()
    assert after["session"]["current_saved_scenario_id"] == first_id

    submitted = tpp_client.post(f"/api/workspace/{trip_id}/proposal/submit", json={})
    assert submitted.status_code == 200, submitted.text
    source = submitted.json()["proposal_state"]["proposal"]["source_version"]
    assert source["saved_scenario_id"] == first_id
    assert source["saved_scenario_id"] != second_id


def test_unknown_saved_scenario_is_refused(tpp_client: TestClient) -> None:
    trip_id, active_first_id, _ = _prepare_trip_with_saved_ideas(tpp_client)
    _set_active_saved_scenario(tpp_client, trip_id, active_first_id)

    response = tpp_client.put(
        f"/api/workspace/{trip_id}/active-saved-scenario",
        json={"saved_scenario_id": "saved-scenario:missing"},
    )
    assert response.status_code == 400, response.text

    after = tpp_client.get(f"/api/workspace/{trip_id}").json()
    assert after["session"]["current_saved_scenario_id"] == active_first_id


def test_unknown_trip_active_saved_scenario_returns_404(tpp_client: TestClient) -> None:
    _, first_id, _ = _prepare_trip_with_saved_ideas(tpp_client)

    response = tpp_client.put(
        "/api/workspace/trip:does-not-exist/active-saved-scenario",
        json={"saved_scenario_id": first_id},
    )
    assert response.status_code == 404, response.text


@pytest.mark.parametrize("saved_scenario_id", ["", "x" * 97])
def test_invalid_saved_scenario_id_payload_is_rejected(
    tpp_client: TestClient, saved_scenario_id: str
) -> None:
    trip_id, active_first_id, _ = _prepare_trip_with_saved_ideas(tpp_client)
    _set_active_saved_scenario(tpp_client, trip_id, active_first_id)

    response = tpp_client.put(
        f"/api/workspace/{trip_id}/active-saved-scenario",
        json={"saved_scenario_id": saved_scenario_id},
    )
    assert response.status_code == 422, response.text

    after = tpp_client.get(f"/api/workspace/{trip_id}").json()
    assert after["session"]["current_saved_scenario_id"] == active_first_id


def test_switch_keeps_session_and_advances_updated_at(tpp_client: TestClient) -> None:
    trip_id, first_id, second_id = _prepare_trip_with_saved_ideas(tpp_client)
    before = _set_active_saved_scenario(tpp_client, trip_id, first_id)["session"]

    after = _set_active_saved_scenario(tpp_client, trip_id, second_id)["session"]

    assert after["current_saved_scenario_id"] == second_id
    assert after["session_state_id"] == before["session_state_id"]
    assert after["updated_at"] > before["updated_at"]


def test_completed_in_trip_revision_with_itinerary_can_be_activated(
    tpp_client: TestClient,
) -> None:
    trip_id, first_id, _ = _prepare_trip_with_saved_ideas(tpp_client)
    workspace = _set_active_saved_scenario(tpp_client, trip_id, first_id)
    scenario_rows = workspace["runtime_scenario_comparison"]["scenarios"]
    assert scenario_rows
    base_refs = dict(workspace["saved_scenarios"][0]["versions"][0]["snapshot_refs"])
    base_refs["itinerary_scenario_id"] = scenario_rows[0]["scenario_id"]
    base_refs["session_state_id"] = workspace["session"]["session_state_id"]

    created = tpp_client.post(
        f"/api/trips/{trip_id}/saved-scenarios",
        json={
            "title": "Completed in-trip route",
            "label": "in_trip_revision",
            "snapshot_refs": base_refs,
            "tags": ["in-trip"],
        },
    )
    assert created.status_code == 201, created.text
    ready_id = created.json()["saved_scenario"]["saved_scenario_id"]

    switched = _set_active_saved_scenario(tpp_client, trip_id, ready_id)
    assert switched["session"]["current_saved_scenario_id"] == ready_id


def test_legacy_in_trip_revision_without_itinerary_or_tag_is_refused(
    tpp_client: TestClient,
) -> None:
    trip_id, first_id, _ = _prepare_trip_with_saved_ideas(tpp_client)
    workspace = _set_active_saved_scenario(tpp_client, trip_id, first_id)
    base_refs = dict(workspace["saved_scenarios"][0]["versions"][0]["snapshot_refs"])
    base_refs.pop("itinerary_scenario_id", None)
    base_refs["session_state_id"] = workspace["session"]["session_state_id"]

    created = tpp_client.post(
        f"/api/trips/{trip_id}/saved-scenarios",
        json={
            "title": "Legacy pending in-trip revision",
            "label": "in_trip_revision",
            "snapshot_refs": base_refs,
            "tags": ["in-trip"],
        },
    )
    assert created.status_code == 201, created.text
    legacy_id = created.json()["saved_scenario"]["saved_scenario_id"]

    refused = tpp_client.put(
        f"/api/workspace/{trip_id}/active-saved-scenario",
        json={"saved_scenario_id": legacy_id},
    )
    assert refused.status_code == 400, refused.text
    assert "revised itinerary" in refused.json()["detail"]

    after = tpp_client.get(f"/api/workspace/{trip_id}").json()
    assert after["session"]["current_saved_scenario_id"] == first_id
