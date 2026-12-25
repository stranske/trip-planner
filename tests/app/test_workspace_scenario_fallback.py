"""Compare shows only what the planner measured (issues 1827, 1839).

Every assertion reads the served workspace payload. Before this:
- a destination the planner could not locate was shown two saved drafts with invented
  timings (duration x 120 minutes; +45 and 1 / 2 transfers for the "fallback");
- every trip read "0 transfers" (Seattle to Reykjavik included, which has no nonstop) and
  every card "Ready to review", though nothing counted connections or asked a provider
  about availability;
- a trip that flew to its first destination and drove to its second crashed the workspace
  with a 500, because its transport was labelled "mixed", which the contract rejects.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from trip_planner.app.main import create_app
from trip_planner.persistence.db import ensure_database_ready, reset_database_state


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("TRIP_PLANNER_DATABASE_URL", f"sqlite:///{tmp_path / 'measured.db'}")
    reset_database_state()
    ensure_database_ready()
    with TestClient(create_app()) as test_client:
        test_client.post(
            "/api/auth/signup",
            json={"email": "m@example.com", "password": "password123", "display_name": "Dana"},
        )
        yield test_client
    reset_database_state()


def _workspace(client: TestClient, *, origin: str, regions: list[str]) -> dict[str, Any]:
    created = client.post(
        "/api/trips",
        json={
            "title": " / ".join(regions),
            "summary": "Client review.",
            "mode": "business",
            "trip_frame": {
                "origin": origin,
                "start_date": "2026-10-05",
                "end_date": "2026-10-07",
                "duration_days": 3,
                "primary_regions": regions,
            },
        },
    )
    assert created.status_code == 201, created.text
    response = client.get(f"/api/workspace/{created.json()['trip']['trip_id']}")
    assert response.status_code == 200, response.text
    return dict(response.json())


def test_uncovered_destination_yields_no_substituted_scenarios(client: TestClient) -> None:
    payload = _workspace(client, origin="Seattle", regions=["Zzqxwv Nonexistent Place"])

    assert payload["runtime_scenario_comparison"]["scenarios"] == []
    assert payload["route_comparison"]["scenarios"] == []
    assert "nothing to compare" in payload["runtime_scenario_comparison"]["summary"]
    assert payload["runtime_state"]["title"] == (
        "The planner could not locate Zzqxwv Nonexistent Place"
    )
    # The traveller is not told planning has not started: setup is complete, and the next
    # step is the same as for any trip.
    assert payload["view_model"]["next_step"]["title"] == "Enter the prices you have"
    # No other city's itinerary stands in for this one.
    route_data = str([payload["scenario_search"], payload["runtime_scenario_comparison"]]).lower()
    assert "kyoto" not in route_data and "osaka" not in route_data


def test_covered_destination_keeps_its_measured_route(client: TestClient) -> None:
    seattle = _workspace(client, origin="Seattle", regions=["Chicago, IL"])
    boston = _workspace(client, origin="Boston", regions=["Chicago, IL"])

    (from_seattle,) = seattle["runtime_scenario_comparison"]["scenarios"]
    (from_boston,) = boston["runtime_scenario_comparison"]["scenarios"]
    assert from_seattle["metrics"]["travel_minutes"] != from_boston["metrics"]["travel_minutes"]
    # Single-destination trips keep their gateway + destination stop identities and origin label.
    assert from_seattle["route_sequence"] == ["dest-gateway-chicago-il", "dest-city-chicago-il"]
    assert from_seattle["route_stops"] == ["Seattle", "Chicago, IL"]
    assert from_seattle["map_view"]["place_markers"][0]["description"] == (
        "Where the journey starts."
    )


def test_an_unmeasured_connection_count_is_not_reported_as_zero(client: TestClient) -> None:
    for regions in (["Chicago, IL"], ["Reykjavik"]):
        payload = _workspace(client, origin="Seattle", regions=regions)
        (row,) = payload["runtime_scenario_comparison"]["scenarios"]
        assert row["metrics"]["transfers"] is None, regions
        assert row["delta"]["transfers_delta"] is None, regions
        assert row["availability_checked"] is False, regions
        assert not any("0 transfer" in item for item in row["highlights"]), row["highlights"]
        assert any("connections not measured" in item for item in row["highlights"])


def test_a_trip_that_flies_then_drives_is_served(client: TestClient) -> None:
    payload = _workspace(client, origin="Seattle", regions=["Austin, TX", "Dallas, TX"])

    (row,) = payload["runtime_scenario_comparison"]["scenarios"]
    assert row["metrics"]["travel_minutes"] > 0


@pytest.mark.parametrize(
    ("origin", "expected_stops", "expected_stop_ids"),
    [
        (
            "Boston",
            ["Boston", "Chicago", "Denver", "Seattle"],
            [
                "dest-origin-boston",
                "dest-city-chicago",
                "dest-city-denver",
                "dest-city-seattle",
            ],
        ),
        (
            "",
            ["Chicago", "Denver", "Seattle"],
            [
                "dest-city-chicago",
                "dest-city-denver",
                "dest-city-seattle",
            ],
        ),
    ],
)
def test_multi_destination_trip_keeps_every_stop_with_and_without_origin(
    client: TestClient,
    origin: str,
    expected_stops: list[str],
    expected_stop_ids: list[str],
) -> None:
    trip_frame: dict[str, Any] = {
        "start_date": "2026-10-05",
        "end_date": "2026-10-12",
        "duration_days": 8,
        "primary_regions": ["Chicago", "Denver", "Seattle"],
    }
    if origin:
        trip_frame["origin"] = origin

    created = client.post(
        "/api/trips",
        json={
            "title": "Chicago / Denver / Seattle",
            "summary": "Eight-day multi-city trip.",
            "mode": "business",
            "trip_frame": trip_frame,
        },
    )
    assert created.status_code == 201, created.text
    trip_id = created.json()["trip"]["trip_id"]

    workspace_response = client.get(f"/api/workspace/{trip_id}")
    assert workspace_response.status_code == 200, workspace_response.text
    workspace_payload = workspace_response.json()

    compare_response = client.get(f"/api/workspace/{trip_id}/scenarios/compare")
    assert compare_response.status_code == 200, compare_response.text
    compare_payload = compare_response.json()

    (search_scenario,) = workspace_payload["scenario_search"]["scenarios"]
    assert search_scenario["scenario_summary"]["route_sequence"] == expected_stop_ids

    (workspace_row,) = workspace_payload["route_comparison"]["scenarios"]
    (runtime_row,) = workspace_payload["runtime_scenario_comparison"]["scenarios"]
    (compare_row,) = compare_payload["scenarios"]

    expected_legs = [
        (
            index,
            index + 1,
            expected_stop_ids[index],
            expected_stop_ids[index + 1],
            expected_stops[index],
            expected_stops[index + 1],
        )
        for index in range(len(expected_stops) - 1)
    ]

    for label, row in (
        ("workspace.route_comparison", workspace_row),
        ("workspace.runtime_scenario_comparison", runtime_row),
        ("/scenarios/compare", compare_row),
    ):
        missing_stops = [stop for stop in expected_stops if stop not in row["route_stops"]]
        assert not missing_stops, f"{label} missing stops in route_stops: {missing_stops}"
        assert row["route_stops"] == expected_stops, label
        assert row["route_sequence"] == expected_stop_ids, label

        markers = row["map_view"]["place_markers"]
        assert [(m["route_index"], m["source_id"], m["label"]) for m in markers] == [
            (index, stop_id, stop_name)
            for index, (stop_id, stop_name) in enumerate(
                zip(expected_stop_ids, expected_stops, strict=True)
            )
        ], label

        segments = row["map_view"]["rough_route_geometry"]
        assert [
            (
                seg["from_route_index"],
                seg["to_route_index"],
                seg["from_stop_id"],
                seg["to_stop_id"],
                seg["from_label"],
                seg["to_label"],
            )
            for seg in segments
        ] == expected_legs, label
        assert [(seg["from_marker_id"], seg["to_marker_id"]) for seg in segments] == [
            (markers[index]["id"], markers[index + 1]["id"]) for index in range(len(markers) - 1)
        ], label
        assert all(seg["duration_minutes"] > 0 for seg in segments), label
        expected_first_description = (
            "Where the journey starts." if origin else "First stop on this route."
        )
        assert markers[0]["description"] == expected_first_description, label

    assert workspace_row["map_view"]["place_markers"] == compare_row["map_view"]["place_markers"]
    assert (
        workspace_row["map_view"]["rough_route_geometry"]
        == compare_row["map_view"]["rough_route_geometry"]
    )
