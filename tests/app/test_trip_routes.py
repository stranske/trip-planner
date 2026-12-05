from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.app.tpp_intercept import seed_policy
from trip_planner.app.main import create_app
from trip_planner.persistence.db import get_session_factory, reset_database_state
from trip_planner.persistence.models.proposal import PersistedProposalState
from trip_planner.persistence.models.trip import PersistedTrip


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("TRIP_PLANNER_DATABASE_URL", f"sqlite:///{tmp_path / 'trips.db'}")
    reset_database_state()
    app = create_app()

    with TestClient(app) as test_client:
        yield test_client

    reset_database_state()


def signup(
    client: TestClient,
    *,
    email: str,
    display_name: str,
    password: str = "password123",
) -> None:
    response = client.post(
        "/api/auth/signup",
        json={
            "email": email,
            "password": password,
            "display_name": display_name,
        },
    )
    assert response.status_code == 201


def test_trip_create_list_and_detail_flow(client: TestClient) -> None:
    signup(client, email="owner@example.com", display_name="Owner")

    create = client.post(
        "/api/trips",
        json={
            "title": "Kyoto Spring",
            "summary": "Food and gardens",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-04-20",
                "end_date": "2026-04-26",
                "duration_days": 7,
                "primary_regions": ["Kyoto", "Osaka"],
                "traveler_party": {
                    "kind": "solo",
                    "traveler_count": 1,
                    "notes": "Window seat preferred",
                },
            },
        },
    )

    assert create.status_code == 201
    trip = create.json()["trip"]
    assert trip["title"] == "Kyoto Spring"
    assert trip["profile_refs"]["leisure_profile_id"].startswith("profile:")

    listing = client.get("/api/trips")
    assert listing.status_code == 200
    assert listing.json()["trips"] == [trip]

    detail = client.get(f"/api/trips/{trip['trip_id']}")
    assert detail.status_code == 200
    assert detail.json()["trip"]["trip_id"] == trip["trip_id"]
    assert detail.json()["trip"]["trip_frame"]["traveler_party"]["notes"] == "Window seat preferred"


def test_trip_delete_removes_owned_trip_and_workspace_state(client: TestClient) -> None:
    signup(client, email="owner@example.com", display_name="Owner")

    create = client.post(
        "/api/trips",
        json={
            "title": "Kyoto Spring",
            "summary": "Food and gardens",
            "mode": "leisure",
            "trip_frame": {"duration_days": 7},
        },
    )
    assert create.status_code == 201
    trip_id = create.json()["trip"]["trip_id"]

    workspace = client.get(f"/api/workspace/{trip_id}")
    assert workspace.status_code == 200
    notebook = client.post(
        f"/api/workspace/{trip_id}/planning-notebook",
        json={"title": "Remember museum tickets", "category": "activities"},
    )
    assert notebook.status_code == 200

    delete = client.delete(f"/api/trips/{trip_id}")
    assert delete.status_code == 200
    assert delete.json() == {"deleted": True}

    listing = client.get("/api/trips")
    assert listing.status_code == 200
    assert listing.json()["trips"] == []
    assert client.get(f"/api/trips/{trip_id}").status_code == 404
    assert client.get(f"/api/workspace/{trip_id}").status_code == 404


def test_trip_routes_require_authentication(client: TestClient) -> None:
    assert client.get("/api/trips").status_code == 401
    assert (
        client.post(
            "/api/trips",
            json={
                "title": "Kyoto Spring",
                "summary": "",
                "mode": "leisure",
                "trip_frame": {},
            },
        ).status_code
        == 401
    )


def test_trip_detail_hides_other_users_records(client: TestClient) -> None:
    signup(client, email="owner@example.com", display_name="Owner")
    create = client.post(
        "/api/trips",
        json={
            "title": "Kyoto Spring",
            "summary": "Food and gardens",
            "mode": "leisure",
            "trip_frame": {"duration_days": 7},
        },
    )
    trip_id = create.json()["trip"]["trip_id"]

    client.post("/api/auth/logout")
    signup(client, email="other@example.com", display_name="Other")

    detail = client.get(f"/api/trips/{trip_id}")
    assert detail.status_code == 404


def test_trip_delete_hides_other_users_records(client: TestClient) -> None:
    signup(client, email="owner@example.com", display_name="Owner")
    create = client.post(
        "/api/trips",
        json={
            "title": "Kyoto Spring",
            "summary": "Food and gardens",
            "mode": "leisure",
            "trip_frame": {"duration_days": 7},
        },
    )
    trip_id = create.json()["trip"]["trip_id"]

    client.post("/api/auth/logout")
    signup(client, email="other@example.com", display_name="Other")

    delete = client.delete(f"/api/trips/{trip_id}")
    assert delete.status_code == 404

    client.post("/api/auth/logout")
    client.post(
        "/api/auth/login",
        json={"email": "owner@example.com", "password": "password123"},
    )
    assert client.get(f"/api/trips/{trip_id}").status_code == 200


def test_trip_create_rejects_invalid_mode(client: TestClient) -> None:
    signup(client, email="owner@example.com", display_name="Owner")

    response = client.post(
        "/api/trips",
        json={
            "title": "Kyoto Spring",
            "summary": "",
            "mode": "unsupported",
            "trip_frame": {"duration_days": 7},
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Trip mode must be either 'leisure' or 'business'."


def test_trip_create_truncates_generated_trip_id_to_model_limit(client: TestClient) -> None:
    signup(client, email="owner@example.com", display_name="Owner")

    response = client.post(
        "/api/trips",
        json={
            "title": "a" * 160,
            "summary": "",
            "mode": "leisure",
            "trip_frame": {"duration_days": 7},
        },
    )

    assert response.status_code == 201
    assert len(response.json()["trip"]["trip_id"]) <= 96


def test_trip_create_rejects_invalid_traveler_party_kind(client: TestClient) -> None:
    signup(client, email="owner@example.com", display_name="Owner")

    response = client.post(
        "/api/trips",
        json={
            "title": "Kyoto Spring",
            "summary": "",
            "mode": "leisure",
            "trip_frame": {
                "traveler_party": {
                    "kind": "unsupported",
                    "traveler_count": 2,
                    "notes": "",
                }
            },
        },
    )

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert any(
        error["loc"][-3:] == ["trip_frame", "traveler_party", "kind"]
        and error["type"] == "literal_error"
        for error in detail
    )


def test_trip_scenario_history_create_list_and_reload_flow(client: TestClient) -> None:
    signup(client, email="owner@example.com", display_name="Owner")
    create_trip = client.post(
        "/api/trips",
        json={
            "title": "Kyoto Spring",
            "summary": "Food and gardens",
            "mode": "leisure",
            "trip_frame": {"duration_days": 7},
        },
    )
    trip_id = create_trip.json()["trip"]["trip_id"]

    create_scenario = client.post(
        f"/api/trips/{trip_id}/saved-scenarios",
        json={
            "title": "Kyoto baseline",
            "label": "baseline",
            "summary": "Persist the calm Kyoto-first route for future comparison.",
            "snapshot_refs": {
                "scenario_search_id": "scenario-search:kyoto-spring",
                "itinerary_scenario_id": f"scenario:{trip_id}:1",
                "leisure_profile_id": f"profile:{trip_id}:leisure",
            },
        },
    )
    assert create_scenario.status_code == 201
    saved_scenario = create_scenario.json()["saved_scenario"]

    create_history = client.post(
        f"/api/trips/{trip_id}/planning-history",
        json={
            "event_kind": "scenario_saved",
            "summary": "Saved the Kyoto baseline after the first ranking pass.",
            "actor": "planner",
            "saved_scenario_id": saved_scenario["saved_scenario_id"],
            "metadata": {"surface": "trip-detail"},
        },
    )
    assert create_history.status_code == 201

    create_session = client.post(
        f"/api/trips/{trip_id}/planning-sessions",
        json={
            "activity_log_id": "activity-log:kyoto-spring",
            "current_saved_scenario_id": saved_scenario["saved_scenario_id"],
            "pending_decisions": [
                {
                    "decision_id": "decision:lodging",
                    "prompt": "Choose the Kyoto base neighborhood.",
                    "created_at": "2026-04-10T15:15:00Z",
                    "choices": ["Gion", "Downtown"],
                }
            ],
            "recent_option_presentations": [
                {
                    "presentation_id": "presentation:kyoto-1",
                    "option_set_id": "option-set:kyoto-1",
                    "shown_at": "2026-04-10T15:10:00Z",
                    "surfaced_option_ids": ["lodging:gion", "lodging:downtown"],
                }
            ],
        },
    )
    assert create_session.status_code == 201

    listing = client.get(f"/api/trips/{trip_id}/scenario-history")
    assert listing.status_code == 200
    payload = listing.json()
    assert payload["planning_sessions"][0]["activity_log_id"] == "activity-log:kyoto-spring"
    assert payload["planning_sessions"][0]["current_saved_scenario_id"] == (
        saved_scenario["saved_scenario_id"]
    )
    assert payload["saved_scenarios"][0]["saved_scenario_id"] == saved_scenario["saved_scenario_id"]
    assert payload["saved_scenarios"][0]["versions"][0]["title"] == "Kyoto baseline"
    assert payload["planning_history"][0]["event_kind"] == "scenario_saved"
    assert (
        payload["planning_history"][0]["saved_scenario_id"] == saved_scenario["saved_scenario_id"]
    )

    repeat_listing = client.get(f"/api/trips/{trip_id}/scenario-history")
    assert repeat_listing.status_code == 200
    assert repeat_listing.json() == payload


def test_trip_scenario_history_orders_planning_sessions_by_payload_updated_at(
    client: TestClient,
) -> None:
    signup(client, email="owner@example.com", display_name="Owner")
    create_trip = client.post(
        "/api/trips",
        json={
            "title": "Kyoto Spring",
            "summary": "Food and gardens",
            "mode": "leisure",
            "trip_frame": {"duration_days": 7},
        },
    )
    trip_id = create_trip.json()["trip"]["trip_id"]

    older = client.post(
        f"/api/trips/{trip_id}/planning-sessions",
        json={
            "session_state_id": "session-state:older",
            "started_at": "2026-04-10T15:00:00Z",
            "updated_at": "2026-04-10T15:05:00Z",
        },
    )
    assert older.status_code == 201

    newer = client.post(
        f"/api/trips/{trip_id}/planning-sessions",
        json={
            "session_state_id": "session-state:newer",
            "started_at": "2026-04-10T14:00:00Z",
            "updated_at": "2026-04-10T16:05:00Z",
        },
    )
    assert newer.status_code == 201

    listing = client.get(f"/api/trips/{trip_id}/scenario-history")
    assert listing.status_code == 200
    assert [item["session_state_id"] for item in listing.json()["planning_sessions"]] == [
        "session-state:newer",
        "session-state:older",
    ]


def test_trip_planning_session_create_rejects_malformed_nested_payloads(
    client: TestClient,
) -> None:
    signup(client, email="owner@example.com", display_name="Owner")
    create_trip = client.post(
        "/api/trips",
        json={
            "title": "Kyoto Spring",
            "summary": "Food and gardens",
            "mode": "leisure",
            "trip_frame": {"duration_days": 7},
        },
    )
    trip_id = create_trip.json()["trip"]["trip_id"]

    response = client.post(
        f"/api/trips/{trip_id}/planning-sessions",
        json={
            "recent_option_presentations": [
                {
                    "presentation_id": "presentation:kyoto-1",
                    "option_set_id": "option-set:kyoto-1",
                    "surfaced_option_ids": ["lodging:gion", "lodging:downtown"],
                }
            ]
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "shown_at is required"


def test_trip_scenario_history_create_truncates_generated_ids_to_model_limits(
    client: TestClient,
) -> None:
    signup(client, email="owner@example.com", display_name="Owner")
    create_trip = client.post(
        "/api/trips",
        json={
            "title": "Kyoto Spring",
            "summary": "Food and gardens",
            "mode": "leisure",
            "trip_frame": {"duration_days": 7},
        },
    )
    trip_id = create_trip.json()["trip"]["trip_id"]

    create_scenario = client.post(
        f"/api/trips/{trip_id}/saved-scenarios",
        json={
            "title": "a" * 160,
            "label": "baseline",
            "snapshot_refs": {
                "itinerary_scenario_id": f"scenario:{trip_id}:1",
            },
        },
    )

    assert create_scenario.status_code == 201
    payload = create_scenario.json()["saved_scenario"]
    assert len(payload["saved_scenario_id"]) <= 93
    assert len(payload["current_version_id"]) <= 96


def test_trip_scenario_history_rejects_invalid_domain_payloads_with_422(
    client: TestClient,
) -> None:
    signup(client, email="owner@example.com", display_name="Owner")
    create_trip = client.post(
        "/api/trips",
        json={
            "title": "Kyoto Spring",
            "summary": "Food and gardens",
            "mode": "leisure",
            "trip_frame": {"duration_days": 7},
        },
    )
    trip_id = create_trip.json()["trip"]["trip_id"]

    invalid_scenario = client.post(
        f"/api/trips/{trip_id}/saved-scenarios",
        json={
            "title": "Kyoto baseline",
            "label": "invalid",
            "snapshot_refs": {
                "itinerary_scenario_id": f"scenario:{trip_id}:1",
            },
        },
    )
    assert invalid_scenario.status_code == 422
    assert invalid_scenario.json()["detail"][0]["ctx"]["error"].startswith("label must be one of")

    invalid_history = client.post(
        f"/api/trips/{trip_id}/planning-history",
        json={
            "event_kind": "invalid_kind",
            "summary": "Bad payload",
        },
    )
    assert invalid_history.status_code == 422

    invalid_session = client.post(
        f"/api/trips/{trip_id}/planning-sessions",
        json={
            "status": "invalid",
        },
    )
    assert invalid_session.status_code == 422


def test_trip_scenario_history_routes_hide_other_users_records(client: TestClient) -> None:
    signup(client, email="owner@example.com", display_name="Owner")
    create_trip = client.post(
        "/api/trips",
        json={
            "title": "Kyoto Spring",
            "summary": "Food and gardens",
            "mode": "leisure",
            "trip_frame": {"duration_days": 7},
        },
    )
    trip_id = create_trip.json()["trip"]["trip_id"]

    scenario = client.post(
        f"/api/trips/{trip_id}/saved-scenarios",
        json={
            "title": "Kyoto baseline",
            "label": "baseline",
            "snapshot_refs": {
                "scenario_search_id": "scenario-search:kyoto-spring",
                "itinerary_scenario_id": f"scenario:{trip_id}:1",
                "leisure_profile_id": f"profile:{trip_id}:leisure",
            },
        },
    )
    assert scenario.status_code == 201

    client.post("/api/auth/logout")
    signup(client, email="other@example.com", display_name="Other")

    assert client.get(f"/api/trips/{trip_id}/scenario-history").status_code == 404
    assert (
        client.post(
            f"/api/trips/{trip_id}/saved-scenarios",
            json={
                "title": "Other user scenario",
                "label": "baseline",
                "snapshot_refs": {
                    "scenario_search_id": "scenario-search:kyoto-spring",
                    "itinerary_scenario_id": f"scenario:{trip_id}:1",
                    "leisure_profile_id": f"profile:{trip_id}:leisure",
                },
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/trips/{trip_id}/planning-history",
            json={
                "event_kind": "scenario_saved",
                "summary": "Blocked by ownership guard.",
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/trips/{trip_id}/planning-sessions",
            json={},
        ).status_code
        == 404
    )


_TRIP_PERSISTED_FIELDS = (
    "title",
    "summary",
    "mode",
    "start_date",
    "end_date",
    "duration_days",
    "origin",
    "primary_regions",
    "traveler_party_kind",
    "traveler_count",
    "traveler_notes",
)

_PATCH_INVALID_DATE_CASES = (
    ("start_date", "not-a-date"),
    ("end_date", "not-a-date"),
    ("start_date", "2026-02-30"),
    ("end_date", "2026-02-30"),
    ("start_date", "20261005"),
    ("end_date", "20261005"),
    ("start_date", "2026W10"),
    ("end_date", "2026W10"),
    ("start_date", "2026-W10-1"),
    ("end_date", "2026-W10-1"),
)

_SERVICE_INVALID_DATE_CASES = (
    *_PATCH_INVALID_DATE_CASES,
    ("start_date", ""),
    ("end_date", "  "),
    ("start_date", " 2026-10-05"),
    ("end_date", "2026-10-07 "),
    ("start_date", 20261005),
    ("end_date", 20261007),
)


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _trip_persisted_bytes(session_trip: PersistedTrip) -> bytes:
    return _json_bytes({field: getattr(session_trip, field) for field in _TRIP_PERSISTED_FIELDS})


def _seed_submitted_trip_with_terminal_evaluation(tpp_client: TestClient) -> str:
    created = tpp_client.post(
        "/api/trips",
        json={
            "title": "Date patch guard",
            "summary": "Proposal must survive invalid date patches.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-10-05",
                "end_date": "2026-10-07",
                "duration_days": 3,
                "primary_regions": ["Chicago, IL"],
            },
        },
    )
    assert created.status_code == 201, created.text
    trip_id = str(created.json()["trip"]["trip_id"])
    seed_policy(tpp_client, trip_id)
    assert (
        tpp_client.put(
            f"/api/workspace/{trip_id}/prices",
            json={"component": "lodging", "amount": 400.0},
        ).status_code
        == 200
    )
    assert tpp_client.post(f"/api/workspace/{trip_id}/proposal/submit", json={}).status_code == 200
    with get_session_factory()() as session:
        proposal = session.scalar(
            select(PersistedProposalState).where(PersistedProposalState.trip_id == trip_id)
        )
        assert proposal is not None
        assert proposal.proposal_payload
        proposal.evaluation_status = "succeeded"
        proposal.evaluation_record = {
            "linkage": {
                "trip_id": trip_id,
                "proposal_id": proposal.proposal_id,
                "proposal_version": proposal.proposal_version,
                "scenario_id": proposal.scenario_id,
                "execution_id": proposal.execution_id,
                "organization_id": proposal.organization_id,
            },
            "execution_status": {
                "state": "succeeded",
                "terminal": True,
                "summary": "Policy evaluation completed",
            },
            "evaluation_result": {
                "status": "compliant",
                "proposal_id": proposal.proposal_id,
            },
        }
        session.commit()
    with get_session_factory()() as session:
        proposal = session.scalar(
            select(PersistedProposalState).where(PersistedProposalState.trip_id == trip_id)
        )
        assert proposal is not None
        assert proposal.evaluation_record.get("evaluation_result")
        assert proposal.evaluation_record.get("execution_status", {}).get("terminal") is True
    return trip_id


def _persisted_snapshot(trip_id: str) -> tuple[bytes, bytes, bytes]:
    with get_session_factory()() as session:
        trip = session.scalar(select(PersistedTrip).where(PersistedTrip.trip_id == trip_id))
        proposal = session.scalar(
            select(PersistedProposalState).where(PersistedProposalState.trip_id == trip_id)
        )
        assert trip is not None
        assert proposal is not None
        return (
            _trip_persisted_bytes(trip),
            _json_bytes(proposal.proposal_payload),
            _json_bytes(proposal.evaluation_record),
        )


@pytest.mark.parametrize(("field", "invalid_value"), _PATCH_INVALID_DATE_CASES)
def test_date_validation_rejects_invalid_dates_on_patch_without_mutating_persistence(
    tpp_client: TestClient, field: str, invalid_value: str
) -> None:
    trip_id = _seed_submitted_trip_with_terminal_evaluation(tpp_client)
    trip_before, proposal_before, evaluation_before = _persisted_snapshot(trip_id)

    response = tpp_client.patch(
        f"/api/trips/{trip_id}",
        json={"trip_frame": {field: invalid_value}},
    )
    assert response.status_code == 422
    assert field in response.text

    trip_after, proposal_after, evaluation_after = _persisted_snapshot(trip_id)
    assert trip_after == trip_before
    assert proposal_after == proposal_before
    assert evaluation_after == evaluation_before


def test_update_trip_request_validates_before_update_trip_reaches_verdict_invalidation(
    tpp_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trip_planner.app.routes import trips as trips_routes

    trip_id = _seed_submitted_trip_with_terminal_evaluation(tpp_client)
    called: list[dict[str, object]] = []

    def _forbidden_update_trip(*_args: object, **kwargs: object) -> None:
        called.append(dict(kwargs))
        raise AssertionError("update_trip must not run for invalid date patches")

    monkeypatch.setattr(trips_routes, "update_trip", _forbidden_update_trip)

    response = tpp_client.patch(
        f"/api/trips/{trip_id}",
        json={"trip_frame": {"start_date": "not-a-date"}},
    )
    assert response.status_code == 422
    assert "start_date" in response.text
    assert called == []


def _tpp_authenticated_user(session):
    from trip_planner.app.services.auth import AuthenticatedUser
    from trip_planner.persistence.models.account import UserAccount

    account = session.scalar(select(UserAccount).where(UserAccount.email == "p@example.com"))
    assert account is not None
    return AuthenticatedUser(
        user_id=account.user_id,
        email=account.email,
        display_name=account.display_name,
    )


@pytest.mark.parametrize(("field", "invalid_value"), _SERVICE_INVALID_DATE_CASES)
def test_date_service_rejects_invalid_dates_on_direct_create_without_inserting_row(
    tpp_client: TestClient, field: str, invalid_value: str | int
) -> None:
    from fastapi import HTTPException

    from trip_planner.app.services.trips import create_trip

    del tpp_client  # uses seeded DB and signup from tpp_client fixture
    dates = {"start_date": "2026-10-05", "end_date": "2026-10-07"}
    dates[field] = cast(str, invalid_value)
    with get_session_factory()() as session:
        user = _tpp_authenticated_user(session)
        trip_ids_before = {
            record.trip_id
            for record in session.scalars(
                select(PersistedTrip).where(PersistedTrip.user_id == user.user_id)
            ).all()
        }
        with pytest.raises(HTTPException) as raised:
            create_trip(
                session,
                user=user,
                title="Direct create date guard",
                summary="Service-layer validation",
                mode="business",
                start_date=dates["start_date"],
                end_date=dates["end_date"],
                duration_days=3,
                primary_regions=["Chicago, IL"],
                traveler_kind="solo",
                traveler_count=1,
                traveler_notes="",
            )
        assert raised.value.status_code == 400
        assert str(raised.value.detail).startswith(f"{field}:")
        assert not session.new
        trip_ids_after = {
            record.trip_id
            for record in session.scalars(
                select(PersistedTrip).where(PersistedTrip.user_id == user.user_id)
            ).all()
        }
        assert trip_ids_after == trip_ids_before


@pytest.mark.parametrize(("field", "invalid_value"), _SERVICE_INVALID_DATE_CASES)
def test_date_service_rejects_invalid_dates_on_direct_update_without_mutating_persistence(
    tpp_client: TestClient, field: str, invalid_value: str | int
) -> None:
    from fastapi import HTTPException

    from trip_planner.app.services.trips import update_trip

    trip_id = _seed_submitted_trip_with_terminal_evaluation(tpp_client)
    trip_before, proposal_before, evaluation_before = _persisted_snapshot(trip_id)

    with get_session_factory()() as session:
        user = _tpp_authenticated_user(session)
        with pytest.raises(HTTPException) as raised:
            update_trip(
                session,
                user=user,
                trip_id=trip_id,
                changes={"title": "Changed title", field: invalid_value},
            )
        assert raised.value.status_code == 400
        assert str(raised.value.detail).startswith(f"{field}:")
        assert not session.dirty

    trip_after, proposal_after, evaluation_after = _persisted_snapshot(trip_id)
    assert trip_after == trip_before
    assert proposal_after == proposal_before
    assert evaluation_after == evaluation_before


def test_date_service_patch_clears_explicit_null_and_keeps_omitted_date(
    tpp_client: TestClient,
) -> None:
    from trip_planner.app.services.trips import update_trip

    trip_id = _seed_submitted_trip_with_terminal_evaluation(tpp_client)
    with get_session_factory()() as session:
        result = update_trip(
            session,
            user=_tpp_authenticated_user(session),
            trip_id=trip_id,
            changes={"start_date": None},
        )

    assert result is not None
    trip, determinants = result
    assert determinants == ["start_date"]
    assert trip["trip_frame"]["start_date"] is None
    assert trip["trip_frame"]["end_date"] == "2026-10-07"
