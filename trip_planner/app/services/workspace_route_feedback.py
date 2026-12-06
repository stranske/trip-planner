"""Durable route feedback that survives workspace scenario projection."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from trip_planner.itinerary.search import (
    bundle_ids_for_itinerary_scenario_ids,
    itinerary_bundle_id_from_scenario_id,
    itinerary_scenario_ids_for_bundles,
)
from trip_planner.state import OptionPresentationRecord, PlanningSessionState


def _is_rank_alias(scenario_id: str, *, trip_id: str) -> bool:
    return scenario_id.removeprefix(f"scenario:{trip_id}:").isdigit()


def _rendered_bundle_ids(scenarios: Sequence[dict[str, Any]] | None) -> dict[str, str] | None:
    if not scenarios:
        return None
    return {
        str(scenario["scenario_id"]): str(scenario["bundle_id"])
        for scenario in scenarios
        if isinstance(scenario.get("scenario_id"), str)
        and isinstance(scenario.get("bundle_id"), str)
    }


def _merged_scenario_bundle_ids(
    presentation: dict[str, Any],
    scenarios: Sequence[dict[str, Any]],
    *,
    trip_id: str,
) -> dict[str, str]:
    merged = {
        str(option_id): str(bundle_id)
        for option_id, bundle_id in (presentation.get("scenario_bundle_ids") or {}).items()
        if isinstance(option_id, str) and isinstance(bundle_id, str)
    }
    for option_id, bundle_id in (presentation.get("bundle_ids_by_option") or {}).items():
        if isinstance(option_id, str) and isinstance(bundle_id, str):
            merged[option_id] = bundle_id
    for scenario in scenarios:
        scenario_id = scenario.get("scenario_id")
        bundle_id = scenario.get("bundle_id")
        if (
            isinstance(scenario_id, str)
            and isinstance(bundle_id, str)
            # Rank aliases are historical evidence only when already recorded.
            and not _is_rank_alias(scenario_id, trip_id=trip_id)
        ):
            merged[scenario_id] = bundle_id
    return merged


def _stored_scenario_bundle_ids(
    presentation: dict[str, Any],
    scenarios: Sequence[dict[str, Any]],
    *,
    trip_id: str,
) -> dict[str, str]:
    """Persist durable scenario bindings without leaving stale rendered rank aliases."""
    rendered = _rendered_bundle_ids(scenarios) or {}
    stored = {
        str(option_id): str(bundle_id)
        for option_id, bundle_id in (presentation.get("scenario_bundle_ids") or {}).items()
        if isinstance(option_id, str) and isinstance(bundle_id, str)
    }
    for scenario_id, bundle_id in rendered.items():
        if not _is_rank_alias(scenario_id, trip_id=trip_id) or scenario_id in stored:
            stored[scenario_id] = bundle_id
    return stored


def _rejected_bundle_ids(
    presentation: dict[str, Any], *, trip_id: str, scenario_bundle_ids: dict[str, str]
) -> set[str]:
    rejected = {
        item
        for item in presentation.get("rejected_bundle_ids", [])
        if isinstance(item, str) and item
    } or bundle_ids_for_itinerary_scenario_ids(
        presentation.get("rejected_option_ids", []),
        trip_id=trip_id,
        scenario_bundle_ids=scenario_bundle_ids,
    )
    # Unbound legacy rejections attach only once a recorded binding proves their bundle.
    return rejected | bundle_ids_for_itinerary_scenario_ids(
        presentation.get("unbound_rejected_option_ids", []),
        trip_id=trip_id,
        scenario_bundle_ids=scenario_bundle_ids,
    )


def _unbound_rejected_option_ids(
    presentation: dict[str, Any], *, trip_id: str, scenario_bundle_ids: dict[str, str]
) -> set[str]:
    """Rejected IDs with no recorded bundle, kept for recovery and never bound by rank."""
    candidates = [
        *presentation.get("unbound_rejected_option_ids", []),
        *presentation.get("rejected_option_ids", []),
    ]
    return {
        option_id
        for option_id in candidates
        if isinstance(option_id, str)
        and option_id
        and itinerary_bundle_id_from_scenario_id(
            option_id, trip_id=trip_id, scenario_bundle_ids=scenario_bundle_ids
        )
        is None
    }


def _normalize_option_ids_for_bundles(
    option_ids: Iterable[str],
    *,
    trip_id: str,
    scenario_bundle_ids: dict[str, str],
    scenarios: Sequence[dict[str, Any]],
) -> set[str]:
    bundle_ids = bundle_ids_for_itinerary_scenario_ids(
        option_ids,
        trip_id=trip_id,
        scenario_bundle_ids=scenario_bundle_ids,
    )
    return itinerary_scenario_ids_for_bundles(bundle_ids, scenarios)


def _project_feedback_option_ids(
    option_ids: Iterable[str],
    *,
    trip_id: str,
    scenario_bundle_ids: dict[str, str],
    scenarios: Sequence[dict[str, Any]],
) -> set[str]:
    projected: set[str] = set()
    for option_id in option_ids:
        visible = _normalize_option_ids_for_bundles(
            [option_id],
            trip_id=trip_id,
            scenario_bundle_ids=scenario_bundle_ids,
            scenarios=scenarios,
        )
        # Feedback for a bundle outside the visible window returns with that bundle.
        projected |= visible or {option_id}
    return projected


def _reconcile_saved_only_presentation(
    presentation: dict[str, Any], *, trip_id: str
) -> dict[str, Any]:
    surfaced_option_ids = list(presentation.get("surfaced_option_ids") or [])
    scenario_bundle_ids = _merged_scenario_bundle_ids(presentation, (), trip_id=trip_id)
    rejected_bundles = _rejected_bundle_ids(
        presentation, trip_id=trip_id, scenario_bundle_ids=scenario_bundle_ids
    )
    unbound_rejected = _unbound_rejected_option_ids(
        presentation, trip_id=trip_id, scenario_bundle_ids=scenario_bundle_ids
    )
    selected_option_id = presentation.get("selected_option_id")
    return {
        **presentation,
        "selected_option_id": (
            selected_option_id if selected_option_id in surfaced_option_ids else None
        ),
        "rejected_option_ids": [
            option_id
            for option_id in presentation.get("rejected_option_ids", [])
            if option_id in surfaced_option_ids
        ],
        "rejected_bundle_ids": sorted(rejected_bundles),
        "unbound_rejected_option_ids": sorted(unbound_rejected),
        "scenario_bundle_ids": scenario_bundle_ids,
    }


def _workspace_option_is_rejected(
    stored_presentations: list[dict[str, Any]],
    presentation: OptionPresentationRecord,
    *,
    trip_id: str,
    option_id: str,
) -> bool:
    if option_id in presentation.rejected_option_ids:
        return True
    stored = stored_presentations[0] if stored_presentations else {}
    bindings = _merged_scenario_bundle_ids(stored, (), trip_id=trip_id)
    bundle_id = itinerary_bundle_id_from_scenario_id(
        option_id, trip_id=trip_id, scenario_bundle_ids=bindings
    )
    return bundle_id is not None and bundle_id in _rejected_bundle_ids(
        stored, trip_id=trip_id, scenario_bundle_ids=bindings
    )


def _apply_workspace_option_feedback_action(
    session: PlanningSessionState,
    presentation: OptionPresentationRecord,
    *,
    option_id: str,
    action_type: str,
) -> tuple[str, str]:
    if action_type == "accept":
        presentation.selected_option_id = option_id
        presentation.rejected_option_ids = [
            item for item in presentation.rejected_option_ids if item != option_id
        ]
        event_kind = "decision_recorded"
        summary = f"Traveler accepted option '{option_id}' from the workspace planner panel."
    elif action_type == "reject":
        if option_id not in presentation.rejected_option_ids:
            presentation.rejected_option_ids.append(option_id)
        if presentation.selected_option_id == option_id:
            presentation.selected_option_id = None
        event_kind = "option_rejected"
        summary = f"Traveler rejected option '{option_id}' from the workspace planner panel."
    elif action_type == "save_as_fallback":
        presentation.notes = [
            note for note in presentation.notes if not note.startswith("fallback:")
        ]
        presentation.notes.append(f"fallback:{option_id}")
        event_kind = "decision_recorded"
        summary = (
            f"Traveler saved option '{option_id}' as a fallback in the workspace planner panel."
        )
    else:
        session.interaction_state.auto_advance_research_passes += 1
        event_kind = "rerank_requested"
        summary = f"Traveler requested '{action_type}' for option '{option_id}' in the workspace planner panel."
    return event_kind, summary
