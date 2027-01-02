from itertools import pairwise
from typing import Any

import pytest

from trip_planner.app.services.workspace import _build_runtime_scenario_comparison
from trip_planner.app.services.workspace_map_payloads import (
    build_runtime_map_view_payload,
)

ROUTE_SEQUENCE = [
    "dest-origin-boston",
    "dest-city-chicago",
    "dest-city-denver",
    "dest-city-seattle",
]
LABELS = ["Boston", "Chicago, IL", "Denver", "Seattle"]
LEG_DURATIONS = [256, 264, 277]


@pytest.fixture(params=["destination-only", "fully-aligned"])
def map_payload(request: pytest.FixtureRequest) -> dict[str, Any]:
    return build_runtime_map_view_payload(
        scenario={"scenario_id": request.param},
        summary={"feasible": True, "total_travel_minutes": sum(LEG_DURATIONS)},
        route_sequence=ROUTE_SEQUENCE,
        route_stops=LABELS[1:] if request.param == "destination-only" else LABELS,
        route_legs=[
            {
                "from_route_index": index,
                "to_route_index": index + 1,
                "duration_minutes": duration,
            }
            for index, duration in enumerate(LEG_DURATIONS)
        ],
    )


def test_map_markers_pair_each_route_id_with_its_label(map_payload: dict[str, Any]) -> None:
    markers = map_payload["place_markers"]
    assert [
        (marker["route_index"], marker["source_id"], marker["label"]) for marker in markers
    ] == [
        (index, stop_id, label)
        for index, (stop_id, label) in enumerate(zip(ROUTE_SEQUENCE, LABELS, strict=True))
    ]
    assert markers[0]["description"] == "Where the journey starts."


@pytest.mark.parametrize(
    "index",
    [
        pytest.param(0, id="boston-chicago"),
        pytest.param(1, id="chicago-denver"),
        pytest.param(2, id="denver-seattle"),
    ],
)
def test_map_leg_preserves_endpoints_and_duration(map_payload: dict[str, Any], index: int) -> None:
    route_geometry = map_payload["rough_route_geometry"]
    matching_segments = [
        segment
        for segment in route_geometry
        if (segment["from_label"], segment["to_label"]) == (LABELS[index], LABELS[index + 1])
    ]
    assert len(matching_segments) == 1
    (segment,) = matching_segments
    assert (segment["from_stop_id"], segment["to_stop_id"]) == (
        ROUTE_SEQUENCE[index],
        ROUTE_SEQUENCE[index + 1],
    )
    assert (segment["from_route_index"], segment["to_route_index"]) == (index, index + 1)
    assert segment["from_marker_id"] == map_payload["place_markers"][index]["id"]
    assert segment["to_marker_id"] == map_payload["place_markers"][index + 1]["id"]
    assert segment["duration_minutes"] == LEG_DURATIONS[index]
    assert route_geometry[index] == segment
    assert len(route_geometry) == len(LEG_DURATIONS)


def test_workspace_comparison_selects_departure_leg_with_destination_only_labels() -> None:
    scenario: dict[str, Any] = {
        "scenario_id": "scenario:destination-only",
        "bundle_id": "bundle:trip-runtime-flight",
        "source_result_id": "source:destination-only",
        "title": "Boston to Seattle",
        "rank": 1,
        "score": 0.9,
        "scenario_summary": {
            "headline": "Measured route from Boston to Seattle",
            "scenario_kind": "alternative",
            "feasible": True,
            "recommended_for_selection": True,
            "route_sequence": ROUTE_SEQUENCE,
            "total_travel_minutes": sum(LEG_DURATIONS),
        },
    }
    comparison = _build_runtime_scenario_comparison(
        trip_id="trip-destination-only",
        trip_title=scenario["title"],
        scenario_search={"scenarios": [scenario]},
        route_stops=LABELS[1:],
    )

    (row,) = comparison["scenarios"]
    assert row["route_stops"] == LABELS[1:]
    map_view = row["map_view"]
    legs = map_view["rough_route_geometry"]
    assert [(leg["from_label"], leg["to_label"]) for leg in legs] == list(pairwise(LABELS))
    assert map_view["selected_segment_id"] == legs[0]["id"]
    assert [(leg["from_stop_id"], leg["to_stop_id"]) for leg in legs] == list(
        pairwise(ROUTE_SEQUENCE)
    )
