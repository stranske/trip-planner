"""Scenario comparison row assembly for workspace runtime payloads."""

from __future__ import annotations

from typing import Any


def build_runtime_comparison_scenario_row(
    *,
    scenario: dict[str, Any],
    lead: dict[str, Any] | None,
    lead_id: str | None,
    rejected_option_ids: set[str],
    selected_option_id: str | None,
    fallback_option_ids: set[str],
    needs_research_option_ids: set[str],
    entered_total: dict[str, Any] | None,
    route_stops: list[str] | None,
    trip_origin: str | None,
    policy_state: dict[str, Any] | None,
    trip_mode: str,
) -> dict[str, Any]:
    from trip_planner.app.services.inventory import availability_checked_with_provider
    from trip_planner.app.services.scenario_policy_preview import (
        attach_policy_preview_to_row,
    )
    from trip_planner.app.services.workspace import (
        _apply_entered_total,
        _comparison_highlights,
        _comparison_status_label,
        _display_route_stops,
        _estimated_total_delta,
        _measured_transfers,
        _route_option_available_actions,
        _route_option_confidence,
        _route_option_purpose,
        _route_option_state,
        _route_option_unresolved_questions,
        _transfers_delta,
    )
    from trip_planner.app.services.workspace_map_payloads import (
        build_runtime_map_diagnostics_payload,
        build_runtime_map_view_payload,
    )

    summary = scenario["scenario_summary"]
    estimated_total = _apply_entered_total(
        summary.get("estimated_total"), entered_total
    )
    rejected = scenario["scenario_id"] in rejected_option_ids
    status = "rejected" if rejected else _comparison_status_label(scenario)
    state = _route_option_state(
        scenario_id=scenario["scenario_id"],
        status=status,
        lead_scenario_id=lead_id,
        rejected_option_ids=rejected_option_ids,
        selected_option_id=selected_option_id,
        fallback_option_ids=fallback_option_ids,
        needs_research_option_ids=needs_research_option_ids,
    )
    unresolved_questions = _route_option_unresolved_questions(
        scenario=scenario,
        state=state,
    )
    available_actions = _route_option_available_actions(state)
    route_sequence = list(summary.get("route_sequence") or [])
    display_stops = _display_route_stops(scenario, route_stops, route_sequence)
    row = {
        "scenario_id": scenario["scenario_id"],
        "route_option_id": scenario["scenario_id"],
        "bundle_id": scenario.get("bundle_id"),
        "title": scenario["title"],
        "rank": scenario["rank"],
        "status": status,
        "state": state,
        "purpose": _route_option_purpose(
            state=state,
            status=status,
            scenario=scenario,
        ),
        "confidence": _route_option_confidence(scenario=scenario, state=state),
        "unresolved_questions": unresolved_questions,
        "available_actions": available_actions,
        "open_question": unresolved_questions[0] if unresolved_questions else None,
        "available_action": available_actions[0] if available_actions else None,
        "summary": summary["headline"],
        "comparison_note": (
            "Lead route for the current workspace comparison set."
            if scenario["scenario_id"] == lead_id
            else (
                "Rejected route kept in comparison history."
                if rejected
                else "Alternative route preserved for direct scenario comparison."
            )
        ),
        "option_count": max(
            1,
            len(scenario.get("supporting_option_ids") or []),
        ),
        "checkpoint_id": None,
        "budget_variant_id": None,
        "route_sequence": route_sequence,
        "route_stops": display_stops,
        "route_summary": (
            " → ".join(display_stops) or " -> ".join(route_sequence) or "route pending"
        ),
        "recommended_for_selection": not rejected
        and summary["recommended_for_selection"],
        "feasible": summary["feasible"],
        "metrics": {
            "score": scenario["score"],
            "travel_minutes": summary["total_travel_minutes"],
            "transfers": _measured_transfers(scenario),
            "estimated_total": estimated_total,
        },
        "availability_checked": availability_checked_with_provider(
            scenario.get("bundle_id")
        ),
        "delta": (
            {
                "score_delta": round(
                    float(scenario["score"]) - float(lead["score"]), 2
                ),
                "travel_minutes_delta": (
                    summary["total_travel_minutes"]
                    - lead["scenario_summary"]["total_travel_minutes"]
                ),
                "transfers_delta": _transfers_delta(scenario, lead),
                "estimated_total_delta": _estimated_total_delta(scenario, lead),
            }
            if lead is not None
            else None
        ),
        "highlights": _comparison_highlights(
            scenario=scenario, lead=lead, route_stops=route_stops
        ),
        "source_result_id": scenario["source_result_id"],
        "objective_refs": list(scenario.get("objective_refs") or []),
        "map_view": build_runtime_map_view_payload(
            scenario=scenario,
            summary=summary,
            route_sequence=route_sequence,
            route_stops=route_stops,
            departure_origin_label=trip_origin,
        ),
        "map_diagnostics": build_runtime_map_diagnostics_payload(
            scenario=scenario,
            summary=summary,
            route_sequence=route_sequence,
        ),
    }
    attach_policy_preview_to_row(
        row,
        policy_state=policy_state,
        trip_mode=trip_mode,
        estimated_total=estimated_total,
        unresolved_tradeoffs=list(scenario.get("unresolved_tradeoffs") or []),
        scenario_label=scenario.get("label"),
    )
    return row
