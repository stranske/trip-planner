"""Runtime map payload builders for workspace scenario comparison rows."""

from __future__ import annotations

from typing import Any


def _humanize_route_stop(stop: str) -> str:
    cleaned = stop
    for prefix in ("dest-origin-", "dest-city-", "dest-", "city-"):
        if cleaned.startswith(prefix):
            cleaned = cleaned.removeprefix(prefix)
            break
    return cleaned.replace("_", " ").replace("-", " ").strip().title()


def _map_coordinate_for_route_index(index: int, route_length: int) -> dict[str, float]:
    if route_length <= 1:
        return {"x": 0.5, "y": 0.5}

    progress = index / (route_length - 1)
    wave = -1 if index % 2 == 0 else 1
    return {
        "x": round(0.12 + progress * 0.76, 4),
        "y": round(0.52 + wave * 0.18, 4),
    }


def _stop_description(index: int, stop_count: int, *, starts_at_origin: bool) -> str:
    if index == 0:
        return "Where the journey starts." if starts_at_origin else "First stop on this route."
    if index == stop_count - 1:
        return "Final destination."
    return f"Stop {index + 1} of {stop_count}."


def _resolve_map_stops(
    route_sequence: list[str],
    route_stops: list[str] | None,
) -> tuple[list[tuple[str, str]], bool]:
    clean_sequence = [stop for stop in route_sequence if stop]
    clean_stops = [stop for stop in (route_stops or []) if stop]
    starts_at_origin = bool(clean_sequence and clean_sequence[0].startswith("dest-origin-"))
    if starts_at_origin and len(clean_stops) == len(clean_sequence) - 1:
        clean_stops.insert(0, _humanize_route_stop(clean_sequence[0]))
    if clean_stops and len(clean_stops) == len(clean_sequence):
        starts_at_origin = not clean_sequence[0].startswith("dest-city-")
        return list(zip(clean_sequence, clean_stops, strict=True)), starts_at_origin
    if clean_stops:
        resolved = [
            (clean_sequence[index] if index < len(clean_sequence) else label, label)
            for index, label in enumerate(clean_stops)
        ]
        return resolved, True
    return [
        (stop_id, _humanize_route_stop(stop_id)) for stop_id in clean_sequence
    ], starts_at_origin


def _build_runtime_map_place_markers(
    resolved_stops: list[tuple[str, str]],
    *,
    source_refs: list[str],
    starts_at_origin: bool = False,
) -> list[dict[str, Any]]:
    stop_count = len(resolved_stops)
    return [
        {
            "id": f"route-stop:{index + 1}",
            "source_id": stop_id,
            # Place names the traveller entered are shown as entered ("Chicago, IL"), not
            # title-cased slugs ("Gateway Chicago Il").
            "label": label,
            "description": _stop_description(index, stop_count, starts_at_origin=starts_at_origin),
            "source_refs": list(source_refs),
            "route_index": index,
            **_map_coordinate_for_route_index(index, stop_count),
        }
        for index, (stop_id, label) in enumerate(resolved_stops)
    ]


def _build_runtime_map_route_geometry(
    place_markers: list[dict[str, Any]],
    *,
    route_warning: str | None,
    total_travel_minutes: int,
    feasible: bool,
    source_refs: list[str],
    total_distance_km: float | None = None,
    route_legs: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    segment_count = max(1, len(place_markers) - 1)
    per_segment_minutes = max(0, round(total_travel_minutes / segment_count))
    per_segment_distance_km = (
        round(total_distance_km / segment_count, 1)
        if total_distance_km is not None and total_distance_km > 0
        else None
    )
    distance_available = per_segment_distance_km is not None
    legs_by_indices = {
        (int(leg["from_route_index"]), int(leg["to_route_index"])): leg
        for leg in (route_legs or [])
        if "from_route_index" in leg and "to_route_index" in leg
    }
    for index, marker in enumerate(place_markers[:-1]):
        next_marker = place_markers[index + 1]
        from_index = int(marker["route_index"])
        to_index = int(next_marker["route_index"])
        matched_leg = legs_by_indices.get((from_index, to_index))
        segment_minutes = (
            int(matched_leg["duration_minutes"])
            if matched_leg is not None and matched_leg.get("duration_minutes") is not None
            else per_segment_minutes
        )
        segments.append(
            {
                "id": f"route-segment:{index + 1}",
                "from_marker_id": marker["id"],
                "to_marker_id": next_marker["id"],
                "from_stop_id": marker["source_id"],
                "to_stop_id": next_marker["source_id"],
                "from_route_index": from_index,
                "to_route_index": to_index,
                "from_label": marker["label"],
                "to_label": next_marker["label"],
                "x1": marker["x"],
                "y1": marker["y"],
                "x2": next_marker["x"],
                "y2": next_marker["y"],
                "warning": route_warning if index == 0 else None,
                "duration_minutes": segment_minutes,
                "distance_km": per_segment_distance_km,
                "confidence": "medium" if feasible else "low",
                "provider_distance_available": distance_available,
                "distance_verification_state": (
                    "scenario_distance_available"
                    if distance_available
                    else "duration_estimate_only"
                ),
                "distance_source": "scenario_summary" if distance_available else None,
                "source_refs": list(source_refs),
                "unavailable_reason": (
                    None
                    if distance_available
                    else "Provider distance is not available; duration is estimated from ranked scenario timing."
                ),
            }
        )
    return segments


def build_runtime_map_view_payload(
    *,
    scenario: dict[str, Any],
    summary: dict[str, Any],
    route_sequence: list[str],
    route_stops: list[str] | None = None,
    route_legs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build markers and segment indices from one ordered stop list.

    `route_stops` may omit the label for an explicit origin in `route_sequence`.
    """

    confidence_level = "high" if summary.get("feasible", False) else "medium"
    route_warning = None if summary.get("feasible", False) else "Scenario feasibility needs review."
    source_refs = [
        ref
        for ref in [
            scenario.get("source_result_id"),
            *list(scenario.get("objective_refs") or []),
        ]
        if ref
    ]
    resolved_stops, starts_at_origin = _resolve_map_stops(route_sequence, route_stops)
    place_markers = _build_runtime_map_place_markers(
        resolved_stops,
        source_refs=source_refs,
        starts_at_origin=starts_at_origin,
    )
    rough_route_geometry = _build_runtime_map_route_geometry(
        place_markers,
        route_warning=route_warning,
        total_travel_minutes=int(summary.get("total_travel_minutes") or 0),
        total_distance_km=summary.get("total_distance_km"),
        feasible=bool(summary.get("feasible", False)),
        source_refs=source_refs,
        route_legs=route_legs,
    )
    return {
        "active_scope": "regional",
        "active_route_option_id": scenario["scenario_id"],
        "selected_segment_id": rough_route_geometry[0]["id"] if rough_route_geometry else None,
        "place_markers": place_markers,
        "rough_route_geometry": rough_route_geometry,
        "confidence": {
            "level": confidence_level,
            "summary": (
                "This route outline is drawn from ranked scenario data."
                if confidence_level == "high"
                else "This route outline is approximate while feasibility is still settling."
            ),
        },
    }


def build_runtime_map_diagnostics_payload(
    *,
    scenario: dict[str, Any],
    summary: dict[str, Any],
    route_sequence: list[str],
) -> dict[str, Any]:
    has_route = len(route_sequence) > 1
    return {
        "provider": {
            "kind": "fallback",
            "status": "sparse-route" if not has_route else "fallback",
            "details": "Route geometry is synthesized from scenario route_sequence.",
        },
        "route_state": "ready" if has_route else "sparse",
        "route_warning": None if summary.get("feasible", False) else "scenario_not_feasible",
        "source_result_id": scenario["source_result_id"],
        "objective_refs": list(scenario.get("objective_refs") or []),
    }
