from trip_planner.app.services.workspace_map_payloads import (
    build_runtime_map_view_payload,
)


def test_destination_only_labels_preserve_map_markers_and_legs() -> None:
    route_sequence = [
        "dest-origin-boston",
        "dest-city-chicago",
        "dest-city-denver",
        "dest-city-seattle",
    ]
    labels = ["Boston", "Chicago, IL", "Denver", "Seattle"]
    leg_durations = [256, 264, 277]
    payload = build_runtime_map_view_payload(
        scenario={"scenario_id": "destination-only"},
        summary={"feasible": True, "total_travel_minutes": sum(leg_durations)},
        route_sequence=route_sequence,
        route_stops=labels[1:],
        route_legs=[
            {
                "from_route_index": index,
                "to_route_index": index + 1,
                "duration_minutes": duration,
            }
            for index, duration in enumerate(leg_durations)
        ],
    )

    markers = payload["place_markers"]
    assert [(marker["source_id"], marker["label"]) for marker in markers] == list(
        zip(route_sequence, labels, strict=True)
    )
    assert markers[0]["description"] == "Where the journey starts."

    segments = payload["rough_route_geometry"]
    assert [
        (
            segment["from_stop_id"],
            segment["to_stop_id"],
            segment["from_label"],
            segment["to_label"],
            segment["duration_minutes"],
        )
        for segment in segments
    ] == [
        (
            route_sequence[index],
            route_sequence[index + 1],
            labels[index],
            labels[index + 1],
            duration,
        )
        for index, duration in enumerate(leg_durations)
    ]
