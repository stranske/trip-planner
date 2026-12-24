from __future__ import annotations

import hashlib
import secrets
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from trip_planner.app.services.auth import AuthenticatedUser
from trip_planner.app.services.budget import (
    build_fixture_budget_payload,
    load_budget_payload_for_workspace,
)
from trip_planner.app.services.feasibility import (
    build_feasibility_planner_outputs,
    build_feasibility_summary_payload,
)
from trip_planner.app.services.inventory import (
    _build_inventory_assembly_input,
    assemble_inventory_bundles_for_trip,
    availability_checked_with_provider,
    build_inventory_summary_payload,
    is_runtime_measured_bundle,
    is_trip_measured_bundle,
)
from trip_planner.app.services.planner_memory import build_planner_memory_payload
from trip_planner.app.services.planner_runtime_config import get_planner_runtime_config
from trip_planner.app.services.policy import get_workspace_policy_payload
from trip_planner.app.services.proposal import get_workspace_proposal_payload
from trip_planner.app.services.scenario_policy_preview import (
    attach_policy_preview_to_row,
)
from trip_planner.app.services.scenarios import (
    _runtime_leisure_profile,
    build_scenario_ranking_outputs,
    build_scenario_ranking_payload,
    build_workspace_scenario_search,
)
from trip_planner.app.services.trip_prices import (
    build_trip_prices_payload,
    read_trip_prices_for_owner,
)
from trip_planner.app.services.workspace_fixtures import (
    FIXTURES,
    load_fixture_policy_state,
    load_saved_scenarios,
    load_session,
    load_trip_record,
)
from trip_planner.app.services.workspace_map_payloads import (
    build_runtime_map_diagnostics_payload,
    build_runtime_map_view_payload,
)
from trip_planner.app.services.workspace_planner_policy import (
    build_planner_policy_proposal_block,
)
from trip_planner.app.services.workspace_presentation_revision import (
    WorkspaceStalePresentationError,
    require_matching_presentation,
    stamp_presentation_revision,
    workspace_panel_presentation_id,
)
from trip_planner.app.services.workspace_route_feedback import (
    _apply_workspace_option_feedback_action,
    _merged_scenario_bundle_ids,
    _normalize_option_ids_for_bundles,
    _project_feedback_option_ids,
    _reconcile_saved_only_presentation,
    _rejected_bundle_ids,
    _rendered_bundle_ids,
    _stored_scenario_bundle_ids,
    _unbound_rejected_option_ids,
    _workspace_option_is_rejected,
)
from trip_planner.app.services.workspace_view_model import build_workspace_view_model
from trip_planner.contracts.trip import Trip
from trip_planner.itinerary import (
    ScenarioSearchResult,
)
from trip_planner.itinerary.search import (
    itinerary_bundle_id_from_scenario_id,
    itinerary_scenario_ids_for_bundles,
)
from trip_planner.options import InventoryBundle
from trip_planner.persistence.models.activity import (
    PersistedActivityLogEvent,
    PersistedPlannerAction,
)
from trip_planner.persistence.models.planning_ledger import PersistedPlanningLedgerEntry
from trip_planner.persistence.models.planning_notebook import (
    PersistedPlanningNotebookItem,
)
from trip_planner.persistence.models.scenario import (
    PersistedSavedScenario,
)
from trip_planner.persistence.models.session import PersistedPlanningSessionState
from trip_planner.persistence.models.trip import PersistedTrip
from trip_planner.preferences.revealed_preference import (
    build_lodging_base_reaction_update,
)
from trip_planner.state import (
    PLANNING_MODES,
    ActivityLogEvent,
    OptionPresentationRecord,
    PendingDecision,
    PersistedTripArtifactRefs,
    PersistedTripRecord,
    PlanningSessionState,
    SavedScenarioRecord,
    TripLifecycle,
)


@dataclass(frozen=True, slots=True)
class WorkspaceBuildContext:
    session: dict[str, Any] | None = None
    saved_scenarios: list[dict[str, Any]] | None = None
    activity_log: list[dict[str, Any]] | None = None
    planning_ledger: dict[str, Any] | None = None
    planning_notebook: dict[str, Any] | None = None
    planner_memory: dict[str, Any] | None = None
    budget_state: dict[str, Any] | None = None
    policy_context: dict[str, Any] | None = None
    proposal_context: dict[str, Any] | None = None
    inventory_bundles: list[InventoryBundle] | None = None
    inventory_summary: dict[str, Any] | None = None
    scenario_search: dict[str, Any] | None = None
    feasibility_summary: dict[str, Any] | None = None
    #: Prices the traveller entered by hand. Until a provider adapter exists this is
    #: the only approved source of a price, so it is the only thing that can fill
    #: `estimated_total`.
    entered_prices: dict[str, Any] | None = None
    include_debug: bool = True


WORKSPACE_ACTIVITY_LOG_LIMIT = 50
PLANNING_LEDGER_LIMIT = 100
PLANNING_LEDGER_ITEM_TYPES: tuple[str, ...] = (
    "option_considered",
    "option_rejected",
    "decision",
    "assumption",
    "open_question",
    "constraint",
    "source_reference",
)
PLANNING_LEDGER_STATUSES: tuple[str, ...] = (
    "active",
    "completed",
    "rejected",
    "superseded",
    "deferred",
)
PLANNING_NOTEBOOK_LIMIT = 200
PLANNING_NOTEBOOK_CATEGORIES: tuple[str, ...] = (
    "route",
    "lodging",
    "activities",
    "budget",
    "documents",
    "policy",
    "other",
)
PLANNING_NOTEBOOK_STATUSES: tuple[str, ...] = ("active", "completed", "archived")
PLANNING_NOTEBOOK_PRIORITIES: tuple[str, ...] = ("low", "normal", "high")
PLANNING_NOTEBOOK_SOURCES: tuple[str, ...] = ("user", "planner")
ROUTE_OPTION_STATES: tuple[str, ...] = (
    "active",
    "baseline",
    "fallback",
    "rejected",
    "needs_research",
)
ROUTE_OPTION_ACTIONS: tuple[str, ...] = (
    "make_baseline",
    "keep",
    "reject",
    "reopen",
    "revise",
)


class WorkspaceTripNotFoundError(ValueError):
    """Raised when a workspace trip does not exist for the authenticated user."""


def _canonicalize_saved_scenario_ids(
    session: PlanningSessionState,
    saved_scenarios: list[SavedScenarioRecord],
) -> None:
    canonical_ids = {record.saved_scenario_id for record in saved_scenarios}

    def normalize(candidate: str | None) -> str | None:
        if candidate is None or candidate in canonical_ids:
            return candidate

        candidate_tokens = set(candidate.split(":")[-1].split("-"))
        matches = [
            record.saved_scenario_id
            for record in saved_scenarios
            if set(record.saved_scenario_id.split(":")[-1].split("-")) == candidate_tokens
        ]
        if len(matches) == 1:
            return matches[0]
        return candidate

    session.current_saved_scenario_id = normalize(session.current_saved_scenario_id)
    for decision in session.pending_decisions:
        decision.related_saved_scenario_id = normalize(decision.related_saved_scenario_id)


def _policy_comparable_requirements(policy_context: dict[str, Any] | None) -> dict[str, int]:
    """Use normalized imported counts; invalid policy remains on its error path."""
    if (
        not policy_context
        or (policy_context.get("summary") or {}).get("status") == "policy_state_invalid"
    ):
        return {}
    policy_state = policy_context.get("policy_state") or {}
    return dict(
        (policy_state.get("organization_context") or {}).get("comparable_requirements") or {}
    )


def _build_scenario_search(
    *,
    trip_id: str,
    trip_mode: str,
    bundles: list[Any],
    trip_title: str | None = None,
    primary_regions: tuple[str, ...] = (),
    duration_days: int | None = None,
    traveler_party_kind: str | None = None,
    organization_comparable_requirements: dict[str, int] | None = None,
    preference_evidence: list[dict[str, Any]] | None = None,
) -> ScenarioSearchResult:
    return build_workspace_scenario_search(
        trip_id=trip_id,
        trip_mode=trip_mode,
        bundles=bundles,
        trip_title=trip_title,
        primary_regions=primary_regions,
        duration_days=duration_days,
        traveler_party_kind=traveler_party_kind,
        organization_comparable_requirements=organization_comparable_requirements,
        preference_evidence=preference_evidence,
    )


def _build_runtime_scenario_search_for_trip(
    *,
    record: PersistedTrip,
    inventory_bundles: list[Any],
    saved_scenarios: list[dict[str, Any]],
    inventory_status: str = "ready",
    organization_comparable_requirements: dict[str, int] | None = None,
    preference_evidence: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    # No inventory, no scenario. A trip whose destination could not be located used to be
    # shown its saved baseline/fallback drafts with invented metrics (duration x 120 min,
    # +45 min and 1 / 2 transfers for the "fallback"), so an unmeasured trip looked
    # measured (issue 1827). The saved drafts stay on the trip; Compare says why it is empty.
    if inventory_status != "ready":
        return _empty_workspace_scenario_search()

    if inventory_bundles:
        # Only options the pipeline derived from this trip. The comparison used to be padded
        # to three by cloning the lead with fixed offsets (+45 / +90 minutes, +1 / +2
        # transfers, -0.08 / -0.14 score), so the "alternatives" were constant across every
        # trip. One real option is better than three where two are invented.
        return _build_scenario_search(
            trip_id=record.trip_id,
            trip_mode=record.mode,
            bundles=inventory_bundles,
            trip_title=record.title,
            primary_regions=tuple(record.primary_regions),
            duration_days=record.duration_days,
            traveler_party_kind=record.traveler_party_kind,
            organization_comparable_requirements=organization_comparable_requirements,
            preference_evidence=preference_evidence,
        ).to_dict()

    return _empty_workspace_scenario_search()


def _comparison_status_label(scenario: dict[str, Any]) -> str:
    summary = scenario["scenario_summary"]
    if not summary["feasible"]:
        return "blocked"
    if summary["scenario_kind"] == "fallback":
        return "fallback"
    if summary["recommended_for_selection"]:
        return "recommended"
    return "alternative"


def _estimated_total_delta(
    scenario: dict[str, Any],
    lead: dict[str, Any],
) -> float | None:
    scenario_total = scenario["scenario_summary"].get("estimated_total")
    lead_total = lead["scenario_summary"].get("estimated_total")
    if (
        scenario_total is None
        or lead_total is None
        or scenario_total.get("currency") != lead_total.get("currency")
    ):
        return None
    scenario_amount = scenario_total.get("typical_amount")
    lead_amount = lead_total.get("typical_amount")
    if scenario_amount is None or lead_amount is None:
        return None
    return round(float(scenario_amount) - float(lead_amount), 2)


def _journey_stops(record: PersistedTrip) -> list[str]:
    """Origin, then each destination, as the traveller entered them.

    Empty without an origin: the measured route then runs within the destination, and a
    single place name would draw a route with one point.
    """

    if not record.origin:
        return []
    return [stop for stop in [record.origin, *record.primary_regions] if stop]


def _display_route_stops(scenario: dict[str, Any], route_stops: list[str] | None) -> list[str]:
    if route_stops and is_trip_measured_bundle(scenario.get("bundle_id")):
        return list(route_stops)
    return []


def _transfers_measured(scenario: dict[str, Any]) -> bool:
    """Whether anything counted this scenario's connections.

    The distance-and-time adapter models one leg per hop and records zero changes on it,
    so every trip read "0 transfers", Seattle to Reykjavik included, where no nonstop
    exists (issue 1839). A count nobody measured is shown as not measured.
    """

    return not is_runtime_measured_bundle(scenario.get("bundle_id"))


def _measured_transfers(scenario: dict[str, Any]) -> int | None:
    if not _transfers_measured(scenario):
        return None
    return int(scenario["scenario_summary"]["total_transfer_count"])


def _transfers_delta(scenario: dict[str, Any], lead: dict[str, Any]) -> int | None:
    scenario_transfers = _measured_transfers(scenario)
    lead_transfers = _measured_transfers(lead)
    if scenario_transfers is None or lead_transfers is None:
        return None
    return scenario_transfers - lead_transfers


def _comparison_highlights(
    *,
    scenario: dict[str, Any],
    lead: dict[str, Any] | None,
    route_stops: list[str] | None = None,
) -> list[str]:
    summary = scenario["scenario_summary"]
    route_sequence = (
        " → ".join(_display_route_stops(scenario, route_stops))
        or " -> ".join(summary.get("route_sequence") or [])
        or "route sequence pending"
    )
    highlights = [
        f"Route: {route_sequence}.",
        (
            f"Travel {summary['total_travel_minutes']} minutes with "
            f"{summary['total_transfer_count']} transfer(s)."
            if _transfers_measured(scenario)
            else f"Travel {summary['total_travel_minutes']} minutes; connections not measured."
        ),
    ]
    if lead is not None and scenario["scenario_id"] == lead["scenario_id"]:
        highlights.append("Lead scenario for the current workspace comparison set.")
    elif lead is not None:
        score_delta = round(float(scenario["score"]) - float(lead["score"]), 2)
        travel_delta = (
            summary["total_travel_minutes"] - lead["scenario_summary"]["total_travel_minutes"]
        )
        transfers_delta = _transfers_delta(scenario, lead) or 0
        delta_parts = [f"Score {score_delta:+.2f} versus the lead scenario."]
        if travel_delta:
            delta_parts.append(f"Travel time {travel_delta:+d} minutes versus lead.")
        if transfers_delta:
            delta_parts.append(f"Transfers {transfers_delta:+d} versus lead.")
        estimated_total_delta = _estimated_total_delta(scenario, lead)
        if estimated_total_delta is not None:
            delta_parts.append(f"Estimated total {estimated_total_delta:+.2f} versus lead.")
        highlights.append(" ".join(delta_parts))
    highlights.extend(
        tradeoff["summary"] for tradeoff in scenario.get("unresolved_tradeoffs", [])[:2]
    )
    return highlights


def _trip_id_from_option_set_id(option_set_id: str) -> str | None:
    prefix = "option-set:"
    suffix = ":workspace-panel"
    if option_set_id.startswith(prefix) and option_set_id.endswith(suffix):
        return option_set_id[len(prefix) : -len(suffix)]
    return None


def _refresh_presentation_scenario_bindings(
    presentation: dict[str, Any],
    *,
    trip_id: str,
    scenarios: list[dict[str, Any]],
) -> dict[str, Any]:
    if not scenarios:
        return presentation

    scenario_bundle_ids = _merged_scenario_bundle_ids(presentation, scenarios, trip_id=trip_id)
    rendered_bundle_ids = _rendered_bundle_ids(scenarios)
    stored_scenario_bundle_ids = _stored_scenario_bundle_ids(
        presentation, scenarios, trip_id=trip_id
    )
    surfaced_option_ids = [str(scenario["scenario_id"]) for scenario in scenarios]
    rejected_bundles = _rejected_bundle_ids(
        presentation, trip_id=trip_id, scenario_bundle_ids=scenario_bundle_ids
    )
    unbound_rejected = _unbound_rejected_option_ids(
        presentation, trip_id=trip_id, scenario_bundle_ids=scenario_bundle_ids
    )
    rejected_option_ids = sorted(itinerary_scenario_ids_for_bundles(rejected_bundles, scenarios))
    selected_option_id = presentation.get("selected_option_id")
    normalized_selected: str | None = None
    if isinstance(selected_option_id, str) and selected_option_id:
        matches = _normalize_option_ids_for_bundles(
            [selected_option_id],
            trip_id=trip_id,
            scenario_bundle_ids=scenario_bundle_ids,
            scenarios=scenarios,
        )
        normalized_selected = next(iter(matches), None)

    fallback_ids = {
        note.split(":", 1)[1]
        for note in presentation.get("notes", [])
        if isinstance(note, str) and note.startswith("fallback:") and note.split(":", 1)[1]
    }
    fallback_notes = [
        f"fallback:{option_id}"
        for option_id in sorted(
            _project_feedback_option_ids(
                fallback_ids,
                trip_id=trip_id,
                scenario_bundle_ids=scenario_bundle_ids,
                scenarios=scenarios,
            )
        )
    ]
    needs_research_ids = {
        note.split(":", 1)[1]
        for note in presentation.get("notes", [])
        if isinstance(note, str) and note.startswith("needs_research:") and note.split(":", 1)[1]
    }
    needs_research_notes = [
        f"needs_research:{option_id}"
        for option_id in sorted(
            _project_feedback_option_ids(
                needs_research_ids,
                trip_id=trip_id,
                scenario_bundle_ids=scenario_bundle_ids,
                scenarios=scenarios,
            )
        )
    ]
    other_notes = [
        note
        for note in presentation.get("notes", [])
        if isinstance(note, str)
        and not note.startswith("fallback:")
        and not note.startswith("needs_research:")
    ]
    highlighted_option_id = presentation.get("highlighted_option_id")
    if highlighted_option_id not in surfaced_option_ids:
        highlighted_option_id = surfaced_option_ids[0]
    return {
        **presentation,
        "surfaced_option_ids": surfaced_option_ids,
        "highlighted_option_id": highlighted_option_id,
        "selected_option_id": normalized_selected,
        "rejected_option_ids": rejected_option_ids,
        "rejected_bundle_ids": sorted(rejected_bundles),
        "unbound_rejected_option_ids": sorted(unbound_rejected),
        "scenario_bundle_ids": stored_scenario_bundle_ids,
        "bundle_ids_by_option": rendered_bundle_ids,
        "notes": other_notes + fallback_notes + needs_research_notes,
    }


def _latest_presentation_for_option_set(
    session: dict[str, Any] | None,
    option_set_id: str,
) -> dict[str, Any] | None:
    if session is None:
        return None
    presentations = session.get("recent_option_presentations", [])
    if not isinstance(presentations, list):
        return None
    for presentation in reversed(presentations):
        if isinstance(presentation, dict) and presentation.get("option_set_id") == option_set_id:
            return presentation
    return None


def _note_option_ids(notes: list[Any], prefix: str) -> set[str]:
    marker = f"{prefix}:"
    return {
        note.split(":", 1)[1]
        for note in notes
        if isinstance(note, str) and note.startswith(marker) and note.split(":", 1)[1]
    }


def _session_route_option_state(
    session: dict[str, Any] | None,
    option_set_id: str,
    *,
    scenarios: Sequence[dict[str, Any]] | None = None,
) -> tuple[set[str], str | None, set[str], set[str]]:
    rejected_option_ids, selected_option_id, fallback_option_ids = _session_feedback_state(
        session or {},
        option_set_id,
        scenarios=scenarios,
    )
    presentation = _latest_presentation_for_option_set(session, option_set_id)
    if presentation is None:
        return rejected_option_ids, selected_option_id, fallback_option_ids, set()

    notes = list(presentation.get("notes") or [])
    return (
        rejected_option_ids,
        selected_option_id,
        fallback_option_ids,
        _note_option_ids(notes, "needs_research"),
    )


def _route_option_state(
    *,
    scenario_id: str,
    status: str,
    lead_scenario_id: str | None,
    rejected_option_ids: set[str],
    selected_option_id: str | None,
    fallback_option_ids: set[str],
    needs_research_option_ids: set[str],
) -> str:
    if scenario_id in rejected_option_ids:
        return "rejected"
    if status == "blocked":
        return "needs_research"
    if scenario_id == selected_option_id or (
        selected_option_id is None and scenario_id == lead_scenario_id
    ):
        return "baseline"
    if scenario_id in needs_research_option_ids:
        return "needs_research"
    if scenario_id in fallback_option_ids or status == "fallback":
        return "fallback"
    return "active"


def _route_option_purpose(*, state: str, status: str, scenario: dict[str, Any]) -> str:
    title = scenario.get("title") or "This route"
    if state == "baseline":
        return f"Use {title} as the route everything else is compared against."
    if state == "fallback":
        return f"Keep {title} available as a backup or later comparison lane."
    if state == "rejected":
        return f"Keep {title} in history so the reason for rejecting it is not lost."
    if state == "needs_research":
        return f"Send {title} back for a focused revision before treating it as settled."
    if status == "recommended":
        return f"Compare {title} as a strong candidate before making it the baseline."
    return f"Compare {title} as an active alternative while the route is still taking shape."


def _route_option_confidence(*, scenario: dict[str, Any], state: str) -> float:
    try:
        confidence = float(scenario.get("score", 0.5))
    except TypeError, ValueError:
        confidence = 0.5
    summary = scenario.get("scenario_summary") or {}
    if not summary.get("feasible", True):
        confidence = min(confidence, 0.35)
    if state == "needs_research":
        confidence = min(confidence, 0.55)
    if state == "rejected":
        confidence = min(confidence, 0.4)
    for tradeoff in scenario.get("unresolved_tradeoffs", []):
        if tradeoff.get("severity") == "critical" or tradeoff.get("blocking"):
            confidence = min(confidence, 0.58)
    return round(max(0.05, min(confidence, 0.98)), 2)


def _route_option_unresolved_questions(*, scenario: dict[str, Any], state: str) -> list[str]:
    summary = scenario.get("scenario_summary") or {}
    questions: list[str] = []
    if not summary.get("route_sequence"):
        questions.append("Which stops should anchor this route?")
    if summary.get("estimated_total") is None:
        questions.append("No price entered yet: enter the amounts you hold on the Budget tab.")
    for tradeoff in scenario.get("unresolved_tradeoffs", [])[:2]:
        tradeoff_summary = tradeoff.get("summary")
        if isinstance(tradeoff_summary, str) and tradeoff_summary:
            questions.append(f"Can this tradeoff work for the trip: {tradeoff_summary}")
    if state == "needs_research":
        questions.append("What should the planner change before comparing this route again?")
    return questions[:3]


def _route_option_available_actions(state: str) -> list[dict[str, str]]:
    if state not in ROUTE_OPTION_STATES:
        raise ValueError(f"state must be one of {', '.join(ROUTE_OPTION_STATES)}")
    if state == "rejected":
        return [
            {
                "action_type": "reopen",
                "label": "Reopen",
                "description": "Move this route back into the active comparison set.",
            }
        ]

    actions: list[dict[str, str]] = []
    if state not in {"baseline", "needs_research"}:
        actions.append(
            {
                "action_type": "make_baseline",
                "label": "Make baseline",
                "description": "Use this route as the main plan while keeping alternatives visible.",
            }
        )
    if state != "fallback":
        actions.append(
            {
                "action_type": "keep",
                "label": "Keep for later",
                "description": "Preserve this route as a backup option without making it the main plan.",
            }
        )
    actions.extend(
        [
            {
                "action_type": "reject",
                "label": "Reject",
                "description": "Move this route to history so it stops competing with active options.",
            },
            {
                "action_type": "revise",
                "label": "Revise",
                "description": "Ask the planner to improve this route before the next checkpoint.",
            },
        ]
    )
    return actions


def _apply_entered_total(
    planner_total: dict[str, Any] | None, entered_total: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Return the figure a source actually produced, preferring the human override.

    Returns the planner's own envelope untouched when nothing was entered, so a trip with
    no entered price keeps whatever the pipeline produced — today, an absent amount.
    """

    if entered_total is None:
        return planner_total
    if entered_total.get("typical_amount") is None:
        return planner_total
    return dict(entered_total)


def _comparison_summary(option_count: int, trip_title: str) -> str:
    """Say how many options exist and, when there is one, why there are not more."""

    if option_count == 1:
        return (
            f"One route option could be worked out for {trip_title}. Alternatives appear here "
            "only when the planner can measure them for this trip, not as variations on this one."
        )
    return f"{option_count} route options to compare for {trip_title}."


def _active_comparison_lead(
    scenarios: list[dict[str, Any]],
    rejected_option_ids: set[str],
    selected_option_id: str | None,
) -> tuple[dict[str, Any] | None, str | None]:
    active_scenarios = {
        scenario["scenario_id"]: scenario
        for scenario in scenarios
        if scenario["scenario_id"] not in rejected_option_ids
    }
    if selected_option_id is not None and selected_option_id in active_scenarios:
        return active_scenarios[selected_option_id], selected_option_id
    return next(iter(active_scenarios.values()), None), None


def _build_runtime_scenario_comparison(
    *,
    trip_id: str,
    trip_title: str,
    scenario_search: dict[str, Any],
    session: dict[str, Any] | None = None,
    policy_state: dict[str, Any] | None = None,
    trip_mode: str = "leisure",
    duration_days: int | None = None,
    entered_total: dict[str, Any] | None = None,
    route_stops: list[str] | None = None,
) -> dict[str, Any]:
    scenarios = list(scenario_search.get("scenarios", []))
    option_set_id = _bootstrap_option_set_id(trip_id)
    (
        rejected_option_ids,
        selected_option_id,
        fallback_option_ids,
        needs_research_option_ids,
    ) = _session_route_option_state(session, option_set_id, scenarios=scenarios)
    comparison_axes = [
        {"key": "score", "label": "Planner score", "direction": "higher_better"},
        {
            "key": "travel_minutes",
            "label": "Travel minutes",
            "direction": "lower_better",
        },
        {"key": "transfers", "label": "Transfers", "direction": "lower_better"},
        {
            "key": "estimated_total",
            "label": "Estimated total",
            "direction": "lower_better",
        },
    ]
    if not scenarios:
        return {
            "trip_id": trip_id,
            "title": "Workspace scenario comparison",
            "summary": (
                f"No route has been measured for {trip_title}, so there is nothing to compare."
            ),
            "comparison_axes": comparison_axes,
            "lead_scenario_id": None,
            "scenarios": [],
            "source_refs": list(scenario_search.get("source_refs") or []),
        }

    lead, selected_option_id = _active_comparison_lead(
        scenarios, rejected_option_ids, selected_option_id
    )
    lead_id = lead["scenario_id"] if lead is not None else None
    rows = []
    for scenario in scenarios:
        summary = scenario["scenario_summary"]
        # No source priced this scenario unless the traveller did. A human override is an
        # approved source and always wins, so it is applied here rather than being shown
        # beside a figure the planner could not produce.
        estimated_total = _apply_entered_total(summary.get("estimated_total"), entered_total)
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
            "route_sequence": list(summary.get("route_sequence") or []),
            # A measured route is shown as the traveller's journey, origin first; the route
            # sequence holds internal stop ids ("dest-gateway-chicago-il") that the page
            # used to title-case and print (issue 1844).
            "route_stops": _display_route_stops(scenario, route_stops),
            "route_summary": (
                " → ".join(_display_route_stops(scenario, route_stops))
                or " -> ".join(summary.get("route_sequence") or [])
                or "route pending"
            ),
            "recommended_for_selection": not rejected and summary["recommended_for_selection"],
            "feasible": summary["feasible"],
            "metrics": {
                "score": scenario["score"],
                "travel_minutes": summary["total_travel_minutes"],
                "transfers": _measured_transfers(scenario),
                "estimated_total": estimated_total,
            },
            # No provider has been asked whether seats or rooms exist. Say so rather than
            # labelling every option "Ready to review" (issue 1839).
            "availability_checked": availability_checked_with_provider(scenario.get("bundle_id")),
            "delta": (
                {
                    "score_delta": round(float(scenario["score"]) - float(lead["score"]), 2),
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
                route_sequence=list(summary.get("route_sequence") or []),
                route_stops=_display_route_stops(scenario, route_stops),
            ),
            "map_diagnostics": build_runtime_map_diagnostics_payload(
                scenario=scenario,
                summary=summary,
                route_sequence=list(summary.get("route_sequence") or []),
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
        rows.append(row)

    return {
        "trip_id": trip_id,
        "title": scenario_search.get("title") or "Workspace scenario comparison",
        "summary": (
            _comparison_summary(len(rows), trip_title)
            if lead is not None
            else "All measured routes have been rejected. Reopen a route to compare it again."
        ),
        "comparison_axes": comparison_axes,
        "lead_scenario_id": lead_id,
        "scenarios": rows,
        "source_refs": list(scenario_search.get("source_refs") or []),
    }


def _build_workspace_inventory_inputs(
    record: PersistedTrip,
) -> tuple[list[InventoryBundle], dict[str, Any]]:
    assembly_input = _build_inventory_assembly_input(
        persisted_trip=record,
        trip_id=record.trip_id,
        trip_mode=record.mode,
        start_date=record.start_date,
        end_date=record.end_date,
        trip_status=record.status,
        primary_regions=record.primary_regions,
        duration_days=record.duration_days,
        trip_title=record.title,
        trip_summary=record.summary,
        traveler_party_kind=record.traveler_party_kind,
        traveler_count=record.traveler_count,
    )
    bundles = assemble_inventory_bundles_for_trip(assembly_input=assembly_input)
    return bundles, build_inventory_summary_payload(
        bundles,
        assembly_input=assembly_input,
    )


def _isoformat(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _owner_profile_id(record: PersistedTrip) -> str:
    if record.mode == "business" and record.business_profile_id:
        return record.business_profile_id
    if record.leisure_profile_id:
        return record.leisure_profile_id
    return f"profile:{record.trip_id}:{record.mode}"


def _serialize_persisted_trip_record(record: PersistedTrip) -> dict[str, Any]:
    trip = Trip.from_dict(
        {
            "trip_id": record.trip_id,
            "user_id": record.user_id,
            "title": record.title,
            "summary": record.summary,
            "mode": record.mode,
            "status": record.status,
            "trip_frame": {
                "origin": record.origin,
                "start_date": record.start_date,
                "end_date": record.end_date,
                "duration_days": record.duration_days,
                "primary_regions": list(record.primary_regions),
                "traveler_party": {
                    "kind": record.traveler_party_kind,
                    "traveler_count": record.traveler_count,
                    "notes": record.traveler_notes,
                },
            },
            "profile_refs": record.profile_refs_payload(),
            "artifacts": record.artifacts_payload(),
        }
    )
    return PersistedTripRecord(
        trip=trip,
        owner_profile_id=_owner_profile_id(record),
        lifecycle=TripLifecycle(
            created_at=_isoformat(record.created_at),
            updated_at=_isoformat(record.updated_at),
        ),
        artifact_refs=PersistedTripArtifactRefs(
            objective_id=record.objective_id,
            option_set_ids=list(record.option_set_ids),
            itinerary_state_id=record.itinerary_state_id,
            budget_state_id=record.budget_state_id,
            policy_state_id=record.policy_state_id,
            session_state_id=f"session:{record.trip_id}",
            notes=["Workspace shell opened from persisted trip creation."],
        ),
        notes=["Minimal persisted workspace payload until scenario state exists."],
    ).to_dict()


def _default_workspace_decisions(trip_id: str) -> list[PendingDecision]:
    return [
        PendingDecision(
            decision_id=f"decision:{trip_id}:bootstrap-direction",
            title="Set the first planner direction",
            prompt="Should the workspace keep the current trip scope narrow, or compare another route option first?",
            created_at=_isoformat(datetime.now(UTC)),
            choices=[
                "Keep the current direction.",
                "Compare another route option first.",
            ],
            blocking=True,
            related_option_set_id=f"option-set:{trip_id}:workspace-bootstrap",
            notes=["Workspace bootstrap decision seeded for persisted planner interaction."],
        )
    ]


def _default_workspace_presentation(trip_id: str, shown_at: str) -> OptionPresentationRecord:
    return OptionPresentationRecord(
        presentation_id=f"presentation:{trip_id}:workspace-bootstrap",
        option_set_id=f"option-set:{trip_id}:workspace-bootstrap",
        shown_at=shown_at,
        surface_kind="scenario_comparison",
        surfaced_option_ids=[
            f"bootstrap:{trip_id}:keep-frame",
            f"bootstrap:{trip_id}:broaden-frame",
        ],
        highlighted_option_id=f"bootstrap:{trip_id}:keep-frame",
        summary="Workspace bootstrap options are ready for the first persisted planner action.",
        notes=["Initial workspace planner presentation."],
    )


def _default_workspace_session(record: PersistedTrip) -> PlanningSessionState:
    timestamp = _isoformat(record.updated_at)
    return PlanningSessionState(
        session_state_id=f"session:{record.trip_id}",
        trip_id=record.trip_id,
        user_id=record.user_id,
        owner_profile_id=_owner_profile_id(record),
        mode=record.mode,
        started_at=_isoformat(record.created_at),
        updated_at=timestamp,
        recent_option_presentations=[_default_workspace_presentation(record.trip_id, timestamp)],
        pending_decisions=_default_workspace_decisions(record.trip_id),
        activity_log_id=f"activity-log:{record.trip_id}",
        active_budget_plan_id=record.budget_state_id,
        notes=["Workspace opened before any saved scenarios or planner turns existed."],
    )


def _serialize_session_record(record: PersistedPlanningSessionState) -> dict[str, Any]:
    session = PlanningSessionState.from_dict(
        {
            "session_state_id": record.session_state_id,
            "trip_id": record.trip_id,
            "user_id": record.user_id,
            "owner_profile_id": record.owner_profile_id,
            "mode": record.mode,
            "started_at": record.started_at,
            "updated_at": record.last_updated_at,
            "interaction_state": dict(record.interaction_state),
            "recent_option_presentations": list(record.recent_option_presentations),
            "pending_decisions": list(record.pending_decisions),
            "status": record.status,
            "selected_planning_mode": record.selected_planning_mode,
            "current_checkpoint_id": record.current_checkpoint_id,
            "current_saved_scenario_id": record.current_saved_scenario_id,
            "active_budget_plan_id": record.active_budget_plan_id,
            "activity_log_id": record.activity_log_id,
            "schema_version": record.schema_version,
            "tags": list(record.tags),
            "notes": list(record.notes),
        }
    ).to_dict()
    for stored, serialized in zip(
        record.recent_option_presentations, session["recent_option_presentations"], strict=True
    ):
        serialized["scenario_bundle_ids"] = stored.get("scenario_bundle_ids", {})
        serialized["rejected_bundle_ids"] = stored.get("rejected_bundle_ids", [])
        if "bundle_ids_by_option" in stored:
            serialized["bundle_ids_by_option"] = stored.get("bundle_ids_by_option")
    return session


def _bootstrap_saved_scenario_id(*, trip_id: str, label: str) -> str:
    token = hashlib.sha1(f"{trip_id}:{label}".encode()).hexdigest()[:10]
    return f"saved-scenario:{label}-{token}"


def _bootstrap_option_set_id(trip_id: str) -> str:
    return f"option-set:{trip_id}:workspace-panel"


def _bootstrap_scope_label(record: PersistedTrip) -> str:
    primary_regions = [region for region in record.primary_regions if region]
    if primary_regions:
        return ", ".join(primary_regions[:2])
    return record.title


def _bootstrap_version_title(record: PersistedTrip, *, label: str) -> str:
    scope_label = _bootstrap_scope_label(record)
    if label == "baseline":
        return f"{scope_label} baseline"
    return f"{scope_label} fallback"


def _bootstrap_version_summary(record: PersistedTrip, *, label: str) -> str:
    scope_label = _bootstrap_scope_label(record)
    if label == "baseline":
        return (
            f"Capture the current trip scope for {scope_label} so the workspace "
            "has a stable first saved scenario to refine."
        )
    return (
        f"Keep an explicit fallback scaffold for {scope_label} before deeper ranking and "
        "route search are available."
    )


def _bootstrap_artifact_refs(
    record: PersistedTrip,
    *,
    session_state_id: str,
) -> dict[str, Any]:
    refs: dict[str, Any] = {
        "session_state_id": session_state_id,
        "scenario_search_id": f"scenario-search:{record.trip_id}:workspace-bootstrap",
        "itinerary_scenario_id": f"scenario:{record.trip_id}:workspace-bootstrap",
        "option_set_ids": [_bootstrap_option_set_id(record.trip_id)],
        "notes": ["Persisted workspace bootstrap scaffold."],
    }
    if record.objective_id:
        refs["objective_id"] = record.objective_id
    if record.budget_state_id:
        refs["budget_state_id"] = record.budget_state_id
    if record.policy_state_id:
        refs["policy_state_id"] = record.policy_state_id
    if record.leisure_profile_id:
        refs["leisure_profile_id"] = record.leisure_profile_id
    if record.business_profile_id:
        refs["business_profile_id"] = record.business_profile_id
    return refs


def _bootstrap_saved_scenario_records(
    record: PersistedTrip,
    *,
    session_state_id: str,
    created_at: str,
) -> tuple[SavedScenarioRecord, SavedScenarioRecord]:
    baseline_id = _bootstrap_saved_scenario_id(trip_id=record.trip_id, label="baseline")
    fallback_id = _bootstrap_saved_scenario_id(trip_id=record.trip_id, label="fallback")
    artifact_refs = _bootstrap_artifact_refs(record, session_state_id=session_state_id)
    baseline_version_id = f"{baseline_id}-v1"
    fallback_version_id = f"{fallback_id}-v1"

    baseline = SavedScenarioRecord.from_dict(
        {
            "saved_scenario_id": baseline_id,
            "trip_id": record.trip_id,
            "current_version_id": baseline_version_id,
            "versions": [
                {
                    "version_id": baseline_version_id,
                    "saved_scenario_id": baseline_id,
                    "trip_id": record.trip_id,
                    "title": _bootstrap_version_title(record, label="baseline"),
                    "label": "baseline",
                    "created_at": created_at,
                    "snapshot_refs": artifact_refs,
                    "created_by": "workspace-bootstrap",
                    "scope": "mixed",
                    "summary": _bootstrap_version_summary(record, label="baseline"),
                    "tags": ["workspace-bootstrap", record.mode],
                    "notes": ["Generated during persisted workspace bootstrap."],
                }
            ],
            "comparisons": [
                {
                    "comparison_id": f"comparison:{record.trip_id}:workspace-bootstrap",
                    "trip_id": record.trip_id,
                    "baseline_scenario_id": baseline_id,
                    "candidate_scenario_id": fallback_id,
                    "compared_at": created_at,
                    "outcome": "preferred",
                    "summary": (
                        "The baseline preserves the current trip scope while the fallback "
                        "keeps a broader comparison lane available."
                    ),
                    "focus_areas": ["scope", "comparison-readiness"],
                    "notes": ["Bootstrap comparison scaffold for persisted workspace rendering."],
                }
            ],
            "tags": ["workspace-bootstrap", "preferred"],
            "notes": ["Created automatically during the first persisted workspace bootstrap."],
        }
    )
    fallback = SavedScenarioRecord.from_dict(
        {
            "saved_scenario_id": fallback_id,
            "trip_id": record.trip_id,
            "current_version_id": fallback_version_id,
            "versions": [
                {
                    "version_id": fallback_version_id,
                    "saved_scenario_id": fallback_id,
                    "trip_id": record.trip_id,
                    "title": _bootstrap_version_title(record, label="fallback"),
                    "label": "fallback",
                    "created_at": created_at,
                    "snapshot_refs": artifact_refs,
                    "created_by": "workspace-bootstrap",
                    "scope": "mixed",
                    "summary": _bootstrap_version_summary(record, label="fallback"),
                    "tags": ["workspace-bootstrap", record.mode],
                    "notes": ["Generated during persisted workspace bootstrap."],
                }
            ],
            "comparisons": [],
            "tags": ["workspace-bootstrap", "fallback"],
            "notes": ["Created automatically during the first persisted workspace bootstrap."],
        }
    )
    return baseline, fallback


def _saved_scenario_priority(saved_scenario: dict[str, Any]) -> tuple[int, str]:
    version = saved_scenario["versions"][0]
    label = version.get("label", "")
    priority = {
        "baseline": 0,
        "preferred": 1,
        "compliant_first": 2,
        "fallback": 3,
        "exception_nearest": 4,
        "in_trip_revision": 5,
    }.get(label, 9)
    return priority, version.get("title", saved_scenario["saved_scenario_id"])


def _ordered_saved_scenarios(
    saved_scenarios: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return sorted(saved_scenarios, key=_saved_scenario_priority)


def _serialize_activity_record(record: PersistedActivityLogEvent) -> dict[str, Any]:
    return ActivityLogEvent.from_dict(
        {
            "activity_event_id": record.activity_event_id,
            "trip_id": record.trip_id,
            "session_state_id": record.session_state_id,
            "occurred_at": record.occurred_at,
            "event_kind": record.event_kind,
            "summary": record.summary,
            "actor": record.actor,
            "related_decision_id": record.related_decision_id,
            "related_option_set_id": record.related_option_set_id,
            "saved_scenario_id": record.saved_scenario_id,
            "budget_plan_id": record.budget_plan_id,
            "scenario_budget_id": record.scenario_budget_id,
            "checkpoint_id": record.checkpoint_id,
            "metadata": dict(record.metadata_payload),
            "tags": list(record.tags),
            "notes": list(record.notes),
        }
    ).to_dict()


def _session_feedback_state(
    session: dict[str, Any],
    option_set_id: str,
    *,
    scenarios: Sequence[dict[str, Any]] | None = None,
) -> tuple[set[str], str | None, set[str]]:
    presentation = _latest_presentation_for_option_set(session, option_set_id)
    if presentation is None:
        return set(), None, set()

    scenario_list = list(scenarios or ())
    trip_id = _trip_id_from_option_set_id(option_set_id)
    if trip_id and scenario_list:
        scenario_bundle_ids = _merged_scenario_bundle_ids(
            presentation, scenario_list, trip_id=trip_id
        )
        rejected_bundles = _rejected_bundle_ids(
            presentation, trip_id=trip_id, scenario_bundle_ids=scenario_bundle_ids
        )
        rejected_option_ids = itinerary_scenario_ids_for_bundles(
            rejected_bundles,
            scenario_list,
        )
        selected_option_id = presentation.get("selected_option_id")
        if not isinstance(selected_option_id, str) or selected_option_id == "":
            selected_option_id = None
        elif selected_option_id not in {scenario["scenario_id"] for scenario in scenario_list}:
            normalized = _normalize_option_ids_for_bundles(
                [selected_option_id],
                trip_id=trip_id,
                scenario_bundle_ids=scenario_bundle_ids,
                scenarios=scenario_list,
            )
            selected_option_id = next(iter(normalized), None)
        fallback_option_ids = _normalize_option_ids_for_bundles(
            _note_option_ids(list(presentation.get("notes") or []), "fallback"),
            trip_id=trip_id,
            scenario_bundle_ids=scenario_bundle_ids,
            scenarios=scenario_list,
        )
        return rejected_option_ids, selected_option_id, fallback_option_ids

    rejected_option_ids = {
        item for item in presentation.get("rejected_option_ids", []) if isinstance(item, str)
    }
    selected_option_id = presentation.get("selected_option_id")
    if not isinstance(selected_option_id, str) or selected_option_id == "":
        selected_option_id = None
    fallback_option_ids = _note_option_ids(list(presentation.get("notes") or []), "fallback")
    return rejected_option_ids, selected_option_id, fallback_option_ids


def _workspace_activity_outputs(
    trip_id: str,
    activity_log: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    outputs: list[dict[str, Any]] = []
    for entry in activity_log[:2]:
        outputs.append(
            {
                "output_id": f"output:{trip_id}:activity:{entry['activity_event_id']}",
                "title": entry["event_kind"].replace("_", " ").title(),
                "body": entry["summary"],
                "tags": ["activity", entry["event_kind"]],
            }
        )
    return outputs


def _serialize_ledger_entry(record: PersistedPlanningLedgerEntry) -> dict[str, Any]:
    return {
        "ledger_entry_id": record.ledger_entry_id,
        "trip_id": record.trip_id,
        "session_state_id": record.session_state_id,
        "item_type": record.item_type,
        "status": record.status,
        "category": record.category,
        "summary": record.summary,
        "detail": record.detail,
        "source_message_ids": list(record.source_message_ids or []),
        "source_refs": list(record.source_refs or []),
        "related_option_id": record.related_option_id,
        "related_decision_id": record.related_decision_id,
        "supersedes_entry_id": record.supersedes_entry_id,
        "metadata": dict(record.metadata_payload or {}),
        "created_at": _isoformat(record.created_at),
        "updated_at": _isoformat(record.updated_at),
    }


def _planning_ledger_summary(entries: list[dict[str, Any]]) -> dict[str, Any]:
    active = [entry for entry in entries if entry["status"] == "active"]
    return {
        "active_decisions": [entry for entry in active if entry["item_type"] == "decision"],
        "open_questions": [entry for entry in active if entry["item_type"] == "open_question"],
        "active_options": [entry for entry in active if entry["item_type"] == "option_considered"],
        "rejected_options": [entry for entry in entries if entry["item_type"] == "option_rejected"],
        "constraints": [entry for entry in active if entry["item_type"] == "constraint"],
        "assumptions": [entry for entry in active if entry["item_type"] == "assumption"],
        "source_references": [
            entry for entry in active if entry["item_type"] == "source_reference"
        ],
    }


def _planning_ledger_state(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return {"entries": entries, "summary": _planning_ledger_summary(entries)}


def _serialize_notebook_item(record: PersistedPlanningNotebookItem) -> dict[str, Any]:
    return {
        "notebook_item_id": record.notebook_item_id,
        "trip_id": record.trip_id,
        "session_state_id": record.session_state_id,
        "title": record.title,
        "note": record.note or "",
        "category": record.category,
        "status": record.status,
        "priority": record.priority,
        "source": record.source,
        "linked_ledger_entry_id": record.linked_ledger_entry_id,
        "source_message_ids": list(record.source_message_ids or []),
        "tags": list(record.tags or []),
        "metadata": dict(record.metadata_payload or {}),
        "completed_at": _isoformat(record.completed_at) if record.completed_at else None,
        "created_at": _isoformat(record.created_at),
        "updated_at": _isoformat(record.updated_at),
    }


def _planning_notebook_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    active = [item for item in items if item["status"] == "active"]
    completed = [item for item in items if item["status"] == "completed"]
    archived = [item for item in items if item["status"] == "archived"]
    by_category: dict[str, list[dict[str, Any]]] = {
        category: [] for category in PLANNING_NOTEBOOK_CATEGORIES
    }
    for item in active:
        by_category.setdefault(item["category"], []).append(item)
    return {
        "active_items": active,
        "completed_items": completed,
        "archived_items": archived,
        "by_category": by_category,
    }


def _planning_notebook_state(
    items: list[dict[str, Any]],
    *,
    focus_category: str | None = None,
    focus_item_id: str | None = None,
) -> dict[str, Any]:
    return {
        "items": items,
        "summary": _planning_notebook_summary(items),
        "focus": {
            "category": focus_category,
            "notebook_item_id": focus_item_id,
        },
    }


def _ledger_category_for_type(item_type: str) -> str:
    if item_type in {"option_considered", "option_rejected"}:
        return "route_options"
    if item_type == "open_question":
        return "questions"
    if item_type == "source_reference":
        return "sources"
    return item_type


def _add_planning_ledger_entry(
    db_session: Session,
    *,
    trip_id: str,
    session_state_id: str,
    item_type: str,
    summary: str,
    status: str = "active",
    category: str | None = None,
    detail: str = "",
    source_message_ids: list[str] | None = None,
    source_refs: list[str] | None = None,
    related_option_id: str | None = None,
    related_decision_id: str | None = None,
    supersedes_entry_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> PersistedPlanningLedgerEntry:
    if item_type not in PLANNING_LEDGER_ITEM_TYPES:
        raise ValueError(f"item_type must be one of {', '.join(PLANNING_LEDGER_ITEM_TYPES)}")
    if status not in PLANNING_LEDGER_STATUSES:
        raise ValueError(f"status must be one of {', '.join(PLANNING_LEDGER_STATUSES)}")
    now = datetime.now(UTC)
    entry = PersistedPlanningLedgerEntry(
        ledger_entry_id=f"ledger:{secrets.token_hex(16)}",
        trip_id=trip_id,
        session_state_id=session_state_id,
        item_type=item_type,
        status=status,
        category=category or _ledger_category_for_type(item_type),
        summary=summary[:280],
        detail=detail,
        source_message_ids=list(source_message_ids or []),
        source_refs=list(source_refs or []),
        related_option_id=related_option_id,
        related_decision_id=related_decision_id,
        supersedes_entry_id=supersedes_entry_id,
        metadata_payload=dict(metadata or {}),
        created_at=now,
        updated_at=now,
    )
    db_session.add(entry)
    return entry


def _validate_planning_ledger_supersedes_target(
    db_session: Session,
    *,
    trip_id: str,
    ledger_entry_id: str,
    supersedes_entry_id: str,
) -> None:
    if not supersedes_entry_id.strip():
        raise ValueError("supersedes_entry_id must reference an existing ledger entry.")
    if supersedes_entry_id == ledger_entry_id:
        raise ValueError("supersedes_entry_id cannot reference the same ledger entry.")

    seen: set[str] = {ledger_entry_id}
    current_id: str | None = supersedes_entry_id
    while current_id:
        if current_id in seen:
            raise ValueError("supersedes_entry_id cannot create a cycle.")
        seen.add(current_id)
        current = db_session.scalar(
            select(PersistedPlanningLedgerEntry)
            .where(PersistedPlanningLedgerEntry.trip_id == trip_id)
            .where(PersistedPlanningLedgerEntry.ledger_entry_id == current_id)
        )
        if current is None:
            raise ValueError("supersedes_entry_id must reference an existing ledger entry.")
        current_id = current.supersedes_entry_id


def _build_persisted_trip_workspace(
    record: PersistedTrip,
    *,
    context: WorkspaceBuildContext,
) -> dict[str, Any]:
    resolved_session = context.session or _default_workspace_session(record).to_dict()
    trip_record = _serialize_persisted_trip_record(record)
    resolved_activity_log = context.activity_log or []
    resolved_budget_state = context.budget_state or {
        "budget_plan": None,
        "versions": [],
        "spend_events": [],
        "summary": {
            "currency": "USD",
            "has_budget_plan": False,
            "current_scenario_budget_id": None,
            "current_scenario_title": None,
            "planned_total": 0.0,
            "actual_total": 0.0,
            "remaining_total": 0.0,
            "spend_event_count": 0,
            "version_count": 0,
            "suggested_categories": [],
            "category_summaries": [],
        },
    }
    ordered_saved_scenarios = _ordered_saved_scenarios(context.saved_scenarios or [])
    inventory_assembly_input = _build_inventory_assembly_input(
        persisted_trip=record,
        trip_id=record.trip_id,
        trip_mode=record.mode,
        start_date=record.start_date,
        end_date=record.end_date,
        trip_status=record.status,
        primary_regions=record.primary_regions,
        duration_days=record.duration_days,
        trip_title=record.title,
        trip_summary=record.summary,
        traveler_party_kind=record.traveler_party_kind,
        traveler_count=record.traveler_count,
        allow_fixture_fallback=False,
    )
    resolved_inventory_bundles = (
        context.inventory_bundles
        if context.inventory_bundles is not None
        else assemble_inventory_bundles_for_trip(
            assembly_input=inventory_assembly_input,
        )
    )
    resolved_inventory_summary = context.inventory_summary or build_inventory_summary_payload(
        resolved_inventory_bundles,
        assembly_input=inventory_assembly_input,
    )
    inventory_status = str(
        (resolved_inventory_summary.get("runtime_state") or {}).get("status") or "empty"
    )
    resolved_scenario_search = context.scenario_search or (
        _build_runtime_scenario_search_for_trip(
            record=record,
            inventory_bundles=resolved_inventory_bundles,
            saved_scenarios=ordered_saved_scenarios,
            inventory_status=inventory_status,
            organization_comparable_requirements=_policy_comparable_requirements(
                context.policy_context
            ),
        )
    )
    resolved_feasibility_summary = context.feasibility_summary or build_feasibility_summary_payload(
        resolved_inventory_bundles
    )
    raw_policy_state = (context.policy_context or {}).get("policy_state")
    entered_prices = context.entered_prices
    runtime_scenario_comparison = _build_runtime_scenario_comparison(
        trip_id=record.trip_id,
        trip_title=trip_record["trip"]["title"],
        scenario_search=resolved_scenario_search,
        session=resolved_session,
        policy_state=raw_policy_state if isinstance(raw_policy_state, dict) else None,
        trip_mode=record.mode,
        duration_days=record.duration_days,
        entered_total=(entered_prices or {}).get("total"),
        route_stops=_journey_stops(record),
    )
    ranking = build_scenario_ranking_payload(
        trip_id=record.trip_id,
        scenario_search=resolved_scenario_search,
    )
    runtime_state = _build_workspace_runtime_state(
        inventory_summary=resolved_inventory_summary,
        runtime_scenario_comparison=runtime_scenario_comparison,
    )

    raw_proposal_state = (context.proposal_context or {}).get("proposal_state")
    planner_panel_state = _build_planner_panel_state(
        trip=trip_record["trip"],
        scenario_search=resolved_scenario_search,
        session=resolved_session,
        saved_scenarios=ordered_saved_scenarios,
        activity_log=resolved_activity_log,
        feasibility_summary=resolved_feasibility_summary,
        policy_context=context.policy_context,
        proposal_context=context.proposal_context,
    )

    payload: dict[str, Any] = {
        "trip_record": trip_record,
        "session": resolved_session,
        "saved_scenarios": ordered_saved_scenarios,
        "scenario_comparison": (
            ordered_saved_scenarios[0]["comparisons"][0]
            if ordered_saved_scenarios and ordered_saved_scenarios[0].get("comparisons")
            else None
        ),
        "scenario_search": resolved_scenario_search,
        "ranking": ranking,
        "route_comparison": runtime_scenario_comparison,
        "runtime_scenario_comparison": runtime_scenario_comparison,
        "activity_log": resolved_activity_log,
        "planning_ledger": context.planning_ledger or _planning_ledger_state([]),
        "planning_notebook": context.planning_notebook or _planning_notebook_state([]),
        "planner_memory": context.planner_memory
        or {
            "current_checkpoint_id": resolved_session.get("current_checkpoint_id"),
            "checkpoints": [],
            "artifacts": [],
        },
        "planner_panel_state": planner_panel_state,
        "runtime_state": runtime_state,
        "feasibility_summary": resolved_feasibility_summary,
        "inventory_summary": resolved_inventory_summary,
        "budget_state": resolved_budget_state,
        "policy_state": raw_policy_state,
        "proposal_state": raw_proposal_state,
    }
    if not context.include_debug:
        payload["trip_record"] = _public_workspace_trip_record(trip_record)
        payload["policy_state"] = _public_workspace_policy_state(raw_policy_state)
        payload["proposal_state"] = _public_workspace_proposal_state(raw_proposal_state)
        payload["planner_panel_state"] = _public_workspace_planner_panel_state(planner_panel_state)
        payload = _strip_raw_workspace_diagnostic_keys(payload)
    payload["view_model"] = _build_workspace_view_model(
        payload,
        trip_mode=record.mode,
        include_debug=context.include_debug,
        entered_prices=entered_prices,
    )
    return payload


def _empty_workspace_scenario_search() -> dict[str, Any]:
    return {
        "title": "Trip setup workspace",
        "scenarios": [],
        "explanation": [
            "This workspace was opened from a newly created persisted trip.",
            "Scenario search and comparisons will appear after planning begins.",
        ],
        "source_refs": [],
    }


def _public_workspace_policy_state(policy_state: Any) -> dict[str, Any] | None:
    if not isinstance(policy_state, dict) or not policy_state:
        return None

    constraint_set = deepcopy(policy_state.get("constraint_set") or {})
    if isinstance(constraint_set, dict):
        for key in ("organization_id", "policy_version"):
            constraint_set.pop(key, None)
    else:
        constraint_set = {}

    organization_context = deepcopy(policy_state.get("organization_context") or {})
    if isinstance(organization_context, dict):
        organization_context.pop("organization_id", None)
    else:
        organization_context = {}

    public_state: dict[str, Any] = {}
    # Submission needs these routing identifiers even when diagnostics are hidden.
    organization_id = policy_state.get("organization_id")
    if isinstance(organization_id, str) and organization_id:
        public_state["organization_id"] = organization_id
    if constraint_set:
        public_state["constraint_set"] = constraint_set
    if organization_context:
        public_state["organization_context"] = organization_context
    freshness = policy_state.get("freshness")
    if isinstance(freshness, dict):
        public_freshness = {
            key: freshness[key]
            for key in ("status", "fresh_until", "invalidated_at")
            if freshness.get(key) is not None
        }
        if public_freshness:
            public_state["freshness"] = public_freshness
    notes = policy_state.get("notes")
    if isinstance(notes, list) and notes:
        public_state["notes"] = list(notes)
    tags = policy_state.get("tags")
    if isinstance(tags, list) and tags:
        public_state["tags"] = list(tags)
    return public_state or None


def _public_workspace_trip_record(trip_record: dict[str, Any]) -> dict[str, Any]:
    public_record = deepcopy(trip_record)
    trip = public_record.get("trip")
    if isinstance(trip, dict):
        artifacts = trip.get("artifacts")
        if isinstance(artifacts, dict):
            artifacts.pop("policy_state_id", None)
    artifact_refs = public_record.get("artifact_refs")
    if isinstance(artifact_refs, dict):
        artifact_refs.pop("policy_state_id", None)
    return public_record


def _strip_raw_workspace_diagnostic_keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_raw_workspace_diagnostic_keys(item)
            for key, item in value.items()
            if key not in {"policy_state_id", "proposal_state_id"}
        }
    if isinstance(value, list):
        return [_strip_raw_workspace_diagnostic_keys(item) for item in value]
    return value


def _public_workspace_follow_up(follow_up: Any) -> dict[str, Any] | None:
    if not isinstance(follow_up, dict) or not follow_up:
        return None
    public_keys = {
        "status",
        "path",
        "title",
        "summary",
        "recommended_action",
        "recommended_label",
        "alternatives",
        "guidance",
        "notes",
        "selected_alternative",
        "requested_exception",
        "reoptimization_plan",
    }
    return {key: deepcopy(value) for key, value in follow_up.items() if key in public_keys}


def _public_workspace_proposal_state(proposal_state: Any) -> dict[str, Any] | None:
    if not isinstance(proposal_state, dict) or not proposal_state:
        return None

    proposal = proposal_state.get("proposal") if isinstance(proposal_state, dict) else {}
    proposal = proposal if isinstance(proposal, dict) else {}
    public_proposal: dict[str, Any] = {}
    approval_notes = proposal.get("approval_notes")
    if isinstance(approval_notes, list) and approval_notes:
        public_proposal["approval_notes"] = list(approval_notes)
    comparables = proposal.get("comparables")
    if isinstance(comparables, list) and comparables:
        public_proposal["comparables"] = deepcopy(comparables)

    summary = proposal_state.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    public_summary_keys = {
        "submission_summary",
        # The verdict itself — its outcome, the rule codes it names and its status — is what
        # the traveller acts on and what the packet prints. These are enums and rule ids, not
        # diagnostics. Without them every reload showed a reviewed trip as "not evaluated".
        # Raw transport fields (`submission_status`, `evaluation_status`, execution ids) stay
        # debug-only, as decided in #1130 / #1152: `submission_outcome` carries the part of
        # them a traveller needs.
        "submission_outcome",
        "submission_blocking_codes",
        "evaluation_result_status",
        "approval_ready",
        "comparable_count",
        "highlights",
        "follow_up_status",
        "follow_up_title",
        "follow_up_summary",
        "follow_up",
    }
    public_summary = {
        key: deepcopy(value)
        for key, value in summary.items()
        if key in public_summary_keys and value is not None
    }
    # The public payload nulls `evaluation.evaluation_result` so raw diagnostics never
    # leave the service. Callers still need to know whether a verdict was saved at all,
    # otherwise the workspace cannot tell "approval ready with a stored verdict" apart
    # from "nothing evaluated yet" and ends up claiming compliance while blocking export.
    public_summary["has_saved_verdict"] = _proposal_state_has_saved_verdict(proposal_state)

    handoff = proposal_state.get("portal_handoff")
    public_handoff = deepcopy(handoff) if isinstance(handoff, dict) and handoff else None

    return {
        "proposal": public_proposal,
        "evaluation": {"evaluation_result": None},
        "summary": public_summary,
        "follow_up": _public_workspace_follow_up(proposal_state.get("follow_up")),
        "portal_handoff": public_handoff,
    }


def _proposal_state_has_saved_verdict(proposal_state: Any) -> bool:
    """Attest a nonempty verdict object without exposing its diagnostic fields."""

    if not isinstance(proposal_state, dict):
        return False
    evaluation = proposal_state.get("evaluation")
    if not isinstance(evaluation, dict):
        return False
    evaluation_result = evaluation.get("evaluation_result")
    return isinstance(evaluation_result, dict) and bool(evaluation_result)


def _public_workspace_planner_panel_state(
    planner_panel_state: dict[str, Any],
) -> dict[str, Any]:
    public_state = deepcopy(planner_panel_state)
    trip = public_state.get("trip")
    if isinstance(trip, dict):
        artifacts = trip.get("artifacts")
        if isinstance(artifacts, dict):
            artifacts.pop("policy_state_id", None)
    proposal = public_state.get("proposal")
    if isinstance(proposal, dict):
        for key in (
            "proposal_id",
            "trip_id",
            "proposal_version",
            "scenario_id",
            "constraint_set_id",
        ):
            proposal.pop(key, None)
        for option in proposal.get("selected_options") or []:
            if isinstance(option, dict):
                option.pop("option_id", None)
                option.pop("justification_refs", None)
        public_state["proposal"] = proposal or None
    policy_evaluation = public_state.get("policy_evaluation")
    if isinstance(policy_evaluation, dict):
        public_state["policy_evaluation"] = {
            key: deepcopy(value)
            for key, value in policy_evaluation.items()
            if key in {"notes", "recommendation", "summary"}
        } or None
    return public_state


def _build_workspace_view_model(
    payload: dict[str, Any],
    *,
    trip_mode: str | None = None,
    include_debug: bool = True,
    entered_prices: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compatibility seam for callers that imported the original private mapper."""

    return build_workspace_view_model(
        payload,
        trip_mode=trip_mode,
        include_debug=include_debug,
        entered_prices=entered_prices,
    )


def _build_workspace_runtime_state(
    *,
    inventory_summary: dict[str, Any],
    runtime_scenario_comparison: dict[str, Any],
) -> dict[str, str]:
    inventory_runtime_state = dict(inventory_summary.get("runtime_state") or {})
    runtime_scenarios = list(runtime_scenario_comparison.get("scenarios") or [])
    inventory_status = str(inventory_runtime_state.get("status") or "")

    if inventory_status == "ready" and runtime_scenarios:
        return {
            "status": "ready",
            "title": "Workspace runtime is ready",
            "summary": "Inventory, scenario ranking, and comparison surfaces are ready for review.",
        }
    if inventory_status in {"partial", "empty"}:
        return {
            "status": inventory_status,
            "title": str(
                inventory_runtime_state.get("title")
                or (
                    "Workspace runtime is partially assembled"
                    if inventory_status == "partial"
                    else "Workspace runtime is still empty"
                )
            ),
            "summary": str(
                inventory_runtime_state.get("summary")
                or (
                    "Inventory bundles are available, but scenario comparison is not ready yet."
                    if inventory_status == "partial"
                    else "Trip context is not complete enough for runtime workspace assembly yet."
                )
            ),
        }
    if inventory_summary.get("bundle_count", 0) > 0 or runtime_scenarios:
        return {
            "status": "partial",
            "title": "Workspace runtime is partially assembled",
            "summary": "Inventory bundles are available, but scenario comparison is not ready yet.",
        }
    return {
        "status": str(inventory_runtime_state.get("status") or "empty"),
        "title": str(inventory_runtime_state.get("title") or "Workspace runtime is still empty"),
        "summary": str(
            inventory_runtime_state.get("summary")
            or "Trip context is not complete enough for runtime workspace assembly yet."
        ),
    }


def _build_runtime_scenario_comparison_payload(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
) -> dict[str, Any] | None:
    fixture = FIXTURES.get(trip_id)
    if fixture is not None:
        _db_record = db_session.scalar(
            select(PersistedTrip)
            .where(PersistedTrip.trip_id == trip_id)
            .where(PersistedTrip.user_id == user.user_id)
        )
        if _db_record is not None:
            fixture = None
    if fixture is not None:
        trip_record = load_trip_record(fixture.trip_fixture)
        session = load_session(fixture.session_fixture)
        inventory_bundles = assemble_inventory_bundles_for_trip(
            trip_id=trip_id,
            trip_mode=trip_record.trip.mode,
        )
        fixture_policy_state = load_fixture_policy_state(trip_id)
        scenario_search = _build_scenario_search(
            trip_id=trip_id,
            trip_mode=trip_record.trip.mode,
            bundles=inventory_bundles,
            trip_title=trip_record.trip.title,
            primary_regions=tuple(trip_record.trip.trip_frame.primary_regions),
            duration_days=trip_record.trip.trip_frame.duration_days,
            traveler_party_kind=trip_record.trip.trip_frame.traveler_party.kind,
            organization_comparable_requirements=_policy_comparable_requirements(
                {"policy_state": fixture_policy_state}
            ),
        )
        return _build_runtime_scenario_comparison(
            trip_id=trip_id,
            trip_title=trip_record.trip.title,
            scenario_search=scenario_search.to_dict(),
            session=session.to_dict(),
            policy_state=fixture_policy_state,
            trip_mode=trip_record.trip.mode,
            duration_days=trip_record.trip.trip_frame.duration_days,
        )

    try:
        record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    except WorkspaceTripNotFoundError:
        return None

    session_record = _get_or_create_workspace_session_record(db_session, record=record)
    persisted_saved_scenarios_records = list(
        db_session.scalars(
            select(PersistedSavedScenario)
            .where(PersistedSavedScenario.trip_id == trip_id)
            .order_by(PersistedSavedScenario.updated_at.desc())
        ).all()
    )
    if not persisted_saved_scenarios_records:
        persisted_saved_scenarios_records = _create_bootstrap_saved_scenarios(
            db_session,
            record=record,
            session_record=session_record,
        )
        db_session.commit()
    persisted_saved_scenarios = [
        {
            "saved_scenario_id": scenario.saved_scenario_id,
            "trip_id": scenario.trip_id,
            "current_version_id": scenario.current_version_id,
            "versions": list(scenario.versions),
            "comparisons": list(scenario.comparisons),
            "tags": list(scenario.tags),
            "notes": list(scenario.notes),
        }
        for scenario in persisted_saved_scenarios_records
    ]
    persisted_inventory_bundles, inventory_summary = _build_workspace_inventory_inputs(record)
    inventory_status = str((inventory_summary.get("runtime_state") or {}).get("status") or "empty")
    policy_context = get_workspace_policy_payload(db_session, user=user, trip_id=trip_id)
    raw_policy_state = (policy_context or {}).get("policy_state")
    price_rows = read_trip_prices_for_owner(db_session, user_id=user.user_id, trip_id=trip_id)
    entered_prices = build_trip_prices_payload(price_rows)
    return _build_runtime_scenario_comparison(
        trip_id=trip_id,
        trip_title=record.title,
        scenario_search=_build_runtime_scenario_search_for_trip(
            record=record,
            inventory_bundles=persisted_inventory_bundles,
            saved_scenarios=persisted_saved_scenarios,
            inventory_status=inventory_status,
            organization_comparable_requirements=_policy_comparable_requirements(policy_context),
            preference_evidence=session_record.preference_evidence,
        ),
        session=_serialize_session_record(session_record),
        policy_state=raw_policy_state if isinstance(raw_policy_state, dict) else None,
        trip_mode=record.mode,
        duration_days=record.duration_days,
        entered_total=(entered_prices or {}).get("total"),
        route_stops=_journey_stops(record),
    )


def _create_bootstrap_saved_scenarios(
    db_session: Session,
    *,
    record: PersistedTrip,
    session_record: PersistedPlanningSessionState,
) -> list[PersistedSavedScenario]:
    created_at = _isoformat(datetime.now(UTC))
    baseline, fallback = _bootstrap_saved_scenario_records(
        record,
        session_state_id=session_record.session_state_id,
        created_at=created_at,
    )
    persisted_records = [
        PersistedSavedScenario(
            saved_scenario_id=scenario.saved_scenario_id,
            trip_id=scenario.trip_id,
            current_version_id=scenario.current_version_id,
            versions=[item.to_dict() for item in scenario.versions],
            comparisons=[item.to_dict() for item in scenario.comparisons],
            tags=list(scenario.tags),
            notes=list(scenario.notes),
        )
        for scenario in (baseline, fallback)
    ]
    try:
        with db_session.begin_nested():
            for persisted in persisted_records:
                db_session.add(persisted)
            if _bootstrap_option_set_id(record.trip_id) not in record.option_set_ids:
                record.option_set_ids = [
                    *record.option_set_ids,
                    _bootstrap_option_set_id(record.trip_id),
                ]
            record.updated_at = datetime.now(UTC)
            db_session.flush()
    except IntegrityError:
        existing = db_session.scalars(
            select(PersistedSavedScenario)
            .where(PersistedSavedScenario.trip_id == record.trip_id)
            .order_by(PersistedSavedScenario.updated_at.desc())
        ).all()
        if existing:
            return list(existing)
        raise
    return persisted_records


def _workspace_bootstrap_decision_needs_link(
    session: PersistedPlanningSessionState, trip_id: str
) -> bool:
    return any(
        item.get("decision_id") == f"decision:{trip_id}:bootstrap-direction"
        and (
            item.get("related_option_set_id") != _bootstrap_option_set_id(trip_id)
            or item.get("related_saved_scenario_id") is None
        )
        for item in session.pending_decisions
    )


def _sync_workspace_session_record(
    session_record: PersistedPlanningSessionState,
    *,
    record: PersistedTrip,
    saved_scenarios: list[PersistedSavedScenario],
    runtime_option_ids: list[str] | None = None,
    runtime_scenarios: list[dict[str, Any]] | None = None,
    lodging_base_counts: dict[str, int] | None = None,
) -> bool:
    ordered_ids = [
        scenario["saved_scenario_id"]
        for scenario in _ordered_saved_scenarios(
            [
                {
                    "saved_scenario_id": item.saved_scenario_id,
                    "versions": list(item.versions),
                }
                for item in saved_scenarios
            ]
        )
    ]
    if not ordered_ids:
        return False

    updated = False
    if session_record.current_saved_scenario_id is None:
        session_record.current_saved_scenario_id = ordered_ids[0]
        updated = True

    option_set_id = _bootstrap_option_set_id(record.trip_id)
    surfaced_option_ids = list(runtime_option_ids or ordered_ids)
    presentation = (
        session_record.recent_option_presentations[0]
        if session_record.recent_option_presentations
        else None
    )
    original_presentation = deepcopy(presentation)
    rebuilt = (
        presentation is None
        or presentation.get("option_set_id") != option_set_id
        or presentation.get("surfaced_option_ids") != surfaced_option_ids
        or presentation.get("highlighted_option_id") not in surfaced_option_ids
    )
    if rebuilt:
        previous = presentation or {}
        candidate: dict[str, Any] = {
            **previous,
            "presentation_id": previous.get("presentation_id")
            or workspace_panel_presentation_id(record.trip_id),
            "option_set_id": option_set_id,
            "shown_at": session_record.last_updated_at,
            "surface_kind": "scenario_comparison",
            "surfaced_option_ids": surfaced_option_ids,
            "highlighted_option_id": surfaced_option_ids[0],
            "summary": (
                "Runtime workspace scenarios are ready for comparison."
                if runtime_option_ids
                else "Persisted workspace bootstrap scenarios are ready for comparison."
            ),
            "notes": list(previous.get("notes") or ["Initial workspace planner presentation."]),
        }
    else:
        assert presentation is not None
        candidate = presentation

    if runtime_scenarios:
        candidate = _refresh_presentation_scenario_bindings(
            candidate,
            trip_id=record.trip_id,
            scenarios=runtime_scenarios,
        )
    elif rebuilt:
        candidate = {
            **_reconcile_saved_only_presentation(candidate, trip_id=record.trip_id),
            "bundle_ids_by_option": None,
        }
    elif candidate.get("bundle_ids_by_option") is not None:
        candidate = {**candidate, "bundle_ids_by_option": None}

    # Snapshot the bundles and features alongside the IDs that the traveler actually sees.
    snapshot = stamp_presentation_revision(
        original_presentation,
        {**candidate, "lodging_base_counts": lodging_base_counts},
        trip_id=record.trip_id,
    )
    if snapshot != original_presentation:
        session_record.recent_option_presentations = [snapshot]
        updated = True

    if _workspace_bootstrap_decision_needs_link(session_record, record.trip_id):
        bootstrap_id = f"decision:{record.trip_id}:bootstrap-direction"
        session_record.pending_decisions = [
            (
                {
                    **decision,
                    "related_saved_scenario_id": ordered_ids[0],
                    "related_option_set_id": option_set_id,
                }
                if decision["decision_id"] == bootstrap_id
                else decision
            )
            for decision in session_record.pending_decisions
        ]
        updated = True

    if updated:
        session_record.last_updated_at = _isoformat(datetime.now(UTC))
        notes = list(session_record.notes)
        if "workspace-bootstrap:scenario-scaffold" not in notes:
            notes.append("workspace-bootstrap:scenario-scaffold")
        session_record.notes = notes
    return updated


def _trip_region_summary(trip: dict[str, Any]) -> str:
    primary_regions = list(trip["trip_frame"].get("primary_regions") or [])
    return ", ".join(primary_regions[:2]) if primary_regions else "the current trip scope"


def _build_planner_option_set(
    trip: dict[str, Any],
    scenario_search: dict[str, Any],
) -> dict[str, Any]:
    scenarios = list(scenario_search.get("scenarios", []))
    region_summary = _trip_region_summary(trip)
    if scenarios:
        return {
            "option_set_id": f"option-set:{trip['trip_id']}:workspace-panel",
            "trip_id": trip["trip_id"],
            "purpose": "workspace_review",
            "scope": "scenario_selection",
            "title": scenario_search.get("title") or "Workspace planner scenarios",
            "comparison_axes": [
                {
                    "key": "score",
                    "label": "Planner score",
                    "direction": "higher_better",
                },
                {
                    "key": "travel_minutes",
                    "label": "Travel minutes",
                    "direction": "lower_better",
                },
                {"key": "transfers", "label": "Transfers", "direction": "lower_better"},
                {
                    "key": "estimated_total",
                    "label": "Estimated total",
                    "direction": "lower_better",
                },
            ],
            "explanation": list(scenario_search.get("explanation") or [])
            or [
                "This panel mirrors the current workspace scenarios through the app runtime.",
            ],
            "options": [
                {
                    "option_id": scenario["scenario_id"],
                    "kind": "scenario",
                    "label": scenario["title"],
                    "summary": scenario["scenario_summary"]["headline"],
                    "drawbacks": [
                        tradeoff["summary"] for tradeoff in scenario.get("unresolved_tradeoffs", [])
                    ]
                    or ["No explicit unresolved tradeoffs were recorded for this scenario yet."],
                    "explanation": [
                        f"Rank #{scenario['rank']} with score {scenario['score']:.2f}.",
                        f"Route sequence: {' -> '.join(scenario['scenario_summary'].get('route_sequence', [])) or 'not surfaced yet'}.",
                    ],
                }
                for scenario in scenarios
            ],
        }
    return {
        "option_set_id": f"option-set:{trip['trip_id']}:workspace-bootstrap",
        "trip_id": trip["trip_id"],
        "purpose": "workspace_bootstrap",
        "scope": "trip_setup",
        "title": "Planner workspace bootstrap",
        "comparison_axes": [
            {
                "key": "scope",
                "label": "Planning scope",
                "direction": "higher_better",
            },
            {
                "key": "specificity",
                "label": "Trip specificity",
                "direction": "higher_better",
            },
        ],
        "explanation": [
            "This starter panel is seeded from the persisted trip record until ranked planner scenarios exist.",
            "Later planner issues can replace these bootstrap options with live orchestration outputs.",
        ],
        "options": [
            {
                "option_id": f"bootstrap:{trip['trip_id']}:keep-frame",
                "kind": "trip_setup",
                "label": "Keep the current trip scope narrow",
                "summary": f"Use {region_summary} as the first planner pass boundary.",
                "drawbacks": ["You may need another pass if the trip should span more regions."],
                "explanation": [
                    "Best when the user wants to start from one durable trip container and iterate later.",
                ],
            },
            {
                "option_id": f"bootstrap:{trip['trip_id']}:broaden-frame",
                "kind": "trip_setup",
                "label": "Broaden the first planner pass",
                "summary": "Expand regions, dates, or traveler notes before the first ranked scenario run.",
                "drawbacks": ["A broader scope can delay the first saved scenario comparison."],
                "explanation": [
                    "Best when the trip shell is real but still intentionally under-specified.",
                ],
            },
        ],
    }


def _build_planner_base_outputs(
    trip: dict[str, Any],
    saved_scenarios: list[dict[str, Any]],
    *,
    has_measured_scenarios: bool,
    active_scenario_count: int,
) -> list[dict[str, Any]]:
    region_summary = _trip_region_summary(trip)
    if has_measured_scenarios:
        return [
            {
                "output_id": f"output:{trip['trip_id']}:workspace-summary",
                "title": "Workspace scenario feed",
                "body": f"The workspace now renders planner-side-panel content for {trip['title']} using trip-scoped API data.",
                "tags": ["workspace", "planner-panel"],
            },
            {
                "output_id": f"output:{trip['trip_id']}:scenario-count",
                "title": "Scenario coverage",
                "body": (
                    f"{active_scenario_count} scenario option(s) are currently available for {region_summary}."
                    if active_scenario_count
                    else "All measured routes have been rejected. Reopen a route to compare it again."
                ),
                "tags": ["scenarios", trip["mode"]],
            },
        ]
    return [
        {
            "output_id": f"output:{trip['trip_id']}:bootstrap-ready",
            "title": "Workspace bootstrap is ready",
            "body": f"{trip['title']} has enough persisted trip context to mount the planner surface inside the app.",
            "tags": ["bootstrap", "workspace"],
        },
        {
            "output_id": f"output:{trip['trip_id']}:bootstrap-scenarios",
            "title": "Saved scenario scaffold is ready",
            "body": (
                f"{len(saved_scenarios)} persisted saved scenario(s) are available for the first "
                "workspace comparison pass."
                if saved_scenarios
                else "Saved scenario scaffolding will appear once the persisted workspace path initializes it."
            ),
            "tags": ["bootstrap", "saved-scenarios"],
        },
        {
            "output_id": f"output:{trip['trip_id']}:next-pass",
            "title": "Next planning pass",
            "body": "Scenario search, ranking, and persistence issues can now build on the live planner panel in the workspace.",
            "tags": ["handoff", trip["mode"]],
        },
    ]


def _apply_session_feedback_to_option_set(
    option_set: dict[str, Any],
    session: dict[str, Any],
    *,
    scenarios: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    rejected_option_ids, selected_option_id, fallback_option_ids = _session_feedback_state(
        session,
        option_set["option_set_id"],
        scenarios=scenarios,
    )
    updated = dict(option_set)
    updated["options"] = [
        {
            **option,
            "label": (
                f"{option['label']} (saved direction)"
                if option["option_id"] == selected_option_id
                else (
                    f"{option['label']} (fallback)"
                    if option["option_id"] in fallback_option_ids
                    else option["label"]
                )
            ),
            "explanation": (
                ["You already chose this direction in the workspace."] + option["explanation"]
                if option["option_id"] == selected_option_id
                else (
                    ["This option was kept as an explicit fallback for later comparison."]
                    + option["explanation"]
                    if option["option_id"] in fallback_option_ids
                    else option["explanation"]
                )
            ),
        }
        for option in option_set["options"]
        if option["option_id"] not in rejected_option_ids
    ][:3]
    updated["is_empty"] = not updated["options"]
    return updated


def _build_planner_pending_decisions(session: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "decision_id": decision["decision_id"],
            "title": decision["title"],
            "prompt": decision["prompt"],
            "choices": (
                list(decision["choices"])
                if isinstance(decision.get("choices"), (list, tuple)) and decision["choices"]
                else [
                    "Keep the current direction.",
                    "Compare another route option first.",
                ]
            ),
        }
        for decision in session.get("pending_decisions", [])
    ]


def _build_planner_activity_region_outputs(
    *,
    trip: dict[str, Any],
    activity_log: list[dict[str, Any]],
    feasibility_summary: dict[str, Any],
    scenario_search: dict[str, Any],
    base_outputs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return (
        _workspace_activity_outputs(trip["trip_id"], activity_log)
        + build_feasibility_planner_outputs(
            trip_id=trip["trip_id"],
            feasibility_summary=feasibility_summary,
        )
        + build_scenario_ranking_outputs(
            trip_id=trip["trip_id"],
            scenario_search=scenario_search,
        )
        + base_outputs
    )


def _build_planner_policy_proposal_block(
    *,
    trip: dict[str, Any],
    policy_context: dict[str, Any] | None,
    proposal_context: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compatibility seam for the extracted planner policy presenter."""

    return build_planner_policy_proposal_block(
        trip=trip,
        policy_context=policy_context,
        proposal_context=proposal_context,
    )


def _build_planner_panel_state(
    *,
    trip: dict[str, Any],
    scenario_search: dict[str, Any],
    session: dict[str, Any],
    saved_scenarios: list[dict[str, Any]],
    activity_log: list[dict[str, Any]],
    feasibility_summary: dict[str, Any],
    policy_context: dict[str, Any] | None = None,
    proposal_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    scenarios = list(scenario_search.get("scenarios", []))
    option_set = _apply_session_feedback_to_option_set(
        _build_planner_option_set(trip, scenario_search),
        session,
        scenarios=scenarios,
    )
    rejected_option_ids, _, _ = _session_feedback_state(
        session,
        option_set["option_set_id"],
        scenarios=scenarios,
    )
    active_scenarios = [
        scenario for scenario in scenarios if scenario["scenario_id"] not in rejected_option_ids
    ]
    mapped_decisions = _build_planner_pending_decisions(session)
    base_outputs = _build_planner_base_outputs(
        trip,
        saved_scenarios,
        has_measured_scenarios=bool(scenarios),
        active_scenario_count=len(active_scenarios),
    )
    outputs = _build_planner_activity_region_outputs(
        trip=trip,
        activity_log=activity_log,
        feasibility_summary=feasibility_summary,
        scenario_search={**scenario_search, "scenarios": active_scenarios},
        base_outputs=base_outputs,
    )
    policy_proposal_block = _build_planner_policy_proposal_block(
        trip=trip,
        policy_context=policy_context,
        proposal_context=proposal_context,
    )
    outputs.extend(policy_proposal_block["outputs"])
    next_step_actions = [
        *policy_proposal_block["next_step_actions"],
        *(
            [
                {
                    "action_id": f"action:{trip['trip_id']}:answer-decision",
                    "action_kind": "answer_decision",
                    "label": "Answer the current planner decision",
                    "description": "Resolve the active planner question before the next planning checkpoint.",
                    "emphasis": "primary",
                    "target_section": "decisions",
                }
            ]
            if mapped_decisions
            else []
        ),
        {
            "action_id": f"action:{trip['trip_id']}:review-outputs",
            "action_kind": "review_outputs",
            "label": "Review planner outputs",
            "description": "Read the trip-scoped planner summary before saving or revising the workspace direction.",
            "emphasis": "secondary",
            "target_section": "outputs",
        },
        {
            "action_id": f"action:{trip['trip_id']}:compare-options",
            "action_kind": "compare_options",
            "label": "Compare planner options",
            "description": "Review the available route options in the trip workspace.",
            "emphasis": "primary",
            "target_section": "options",
        },
    ]
    runtime_config = get_planner_runtime_config()
    return {
        "trip": trip,
        "option_set": option_set,
        "proposal": policy_proposal_block["proposal"],
        "policy_evaluation": policy_proposal_block["policy_evaluation"],
        "pending_decisions": mapped_decisions,
        "outputs": outputs,
        "planner_behavior": {
            "trip_stage": "compare" if scenarios else "bootstrap",
            "runtime_mode": runtime_config.mode,
            "runtime_status": runtime_config.status,
            "runtime_label": runtime_config.title,
            "runtime_summary": runtime_config.summary,
            "ask_before_next_major_change": session["interaction_state"].get(
                "ask_before_major_change",
                True,
            ),
            "target_research_passes": max(
                1,
                session["interaction_state"].get("auto_advance_research_passes", 1) + 1,
            ),
            "target_options_before_checkpoint": max(2, min(3, len(option_set["options"]))),
            "surface_options_early": session["interaction_state"].get(
                "option_preview_timing",
                "balanced",
            )
            != "deferred",
            "explanation_density": "standard",
        },
        "next_step_actions": next_step_actions,
    }


@dataclass(slots=True)
class _PersistedWorkspaceInputs:
    """Loaded + bootstrapped persisted-workspace state, ready for context assembly."""

    session_record: Any
    saved_scenarios: Any
    inventory_bundles: Any
    inventory_summary: dict[str, Any]
    scenario_search: dict[str, Any]


def _build_fixture_workspace_payload(
    *,
    trip_id: str,
    include_debug: bool,
) -> dict[str, Any]:
    fixture = FIXTURES[trip_id]
    trip_record = load_trip_record(fixture.trip_fixture)
    saved_scenarios, scenario_comparison = load_saved_scenarios(fixture.scenarios_fixture)
    session = load_session(fixture.session_fixture)
    _canonicalize_saved_scenario_ids(session, saved_scenarios)
    inventory_assembly_input = _build_inventory_assembly_input(
        trip_id=trip_id,
        trip_mode=trip_record.trip.mode,
        primary_regions=tuple(trip_record.trip.trip_frame.primary_regions),
        duration_days=trip_record.trip.trip_frame.duration_days,
    )
    inventory_bundles = assemble_inventory_bundles_for_trip(
        assembly_input=inventory_assembly_input,
    )
    fixture_policy_state = load_fixture_policy_state(trip_id)
    scenario_search = _build_scenario_search(
        trip_id=trip_id,
        trip_mode=trip_record.trip.mode,
        bundles=inventory_bundles,
        trip_title=trip_record.trip.title,
        primary_regions=tuple(trip_record.trip.trip_frame.primary_regions),
        duration_days=trip_record.trip.trip_frame.duration_days,
        traveler_party_kind=trip_record.trip.trip_frame.traveler_party.kind,
        organization_comparable_requirements=_policy_comparable_requirements(
            {"policy_state": fixture_policy_state}
        ),
    )
    feasibility_summary = build_feasibility_summary_payload(inventory_bundles)
    runtime_scenario_comparison = _build_runtime_scenario_comparison(
        trip_id=trip_id,
        trip_title=trip_record.trip.title,
        scenario_search=scenario_search.to_dict(),
        session=session.to_dict(),
        policy_state=fixture_policy_state,
        trip_mode=trip_record.trip.mode,
        duration_days=trip_record.trip.trip_frame.duration_days,
    )
    ranking = build_scenario_ranking_payload(
        trip_id=trip_id,
        scenario_search=scenario_search.to_dict(),
    )
    inventory_summary = build_inventory_summary_payload(
        inventory_bundles,
        assembly_input=inventory_assembly_input,
    )

    fixture_payload: dict[str, Any] = {
        "sample_data": {
            "is_sample": True,
            "label": "Sample planning data",
            "description": "These scenarios demonstrate the workspace and are not a generated trip plan.",
        },
        "trip_record": trip_record.to_dict(),
        "session": session.to_dict(),
        "saved_scenarios": [record.to_dict() for record in saved_scenarios],
        "scenario_comparison": (scenario_comparison.to_dict() if scenario_comparison else None),
        "scenario_search": scenario_search.to_dict(),
        "ranking": ranking,
        "route_comparison": runtime_scenario_comparison,
        "runtime_scenario_comparison": runtime_scenario_comparison,
        "activity_log": [],
        "planning_ledger": _planning_ledger_state([]),
        "planning_notebook": _planning_notebook_state([]),
        "planner_memory": {
            "current_checkpoint_id": session.current_checkpoint_id,
            "checkpoints": [],
            "artifacts": [],
        },
        "planner_panel_state": _build_planner_panel_state(
            trip=trip_record.to_dict()["trip"],
            scenario_search=scenario_search.to_dict(),
            session=session.to_dict(),
            saved_scenarios=[record.to_dict() for record in saved_scenarios],
            activity_log=[],
            feasibility_summary=feasibility_summary,
            policy_context=None,
            proposal_context=None,
        ),
        "runtime_state": _build_workspace_runtime_state(
            inventory_summary=inventory_summary,
            runtime_scenario_comparison=runtime_scenario_comparison,
        ),
        "feasibility_summary": feasibility_summary,
        "inventory_summary": inventory_summary,
        "budget_state": build_fixture_budget_payload(
            trip_id=trip_id,
            trip_mode=trip_record.trip.mode,
        ),
        "policy_state": fixture_policy_state,
        "proposal_state": None,
    }
    fixture_payload["view_model"] = _build_workspace_view_model(
        fixture_payload,
        trip_mode=trip_record.trip.mode,
        include_debug=include_debug,
    )
    return fixture_payload


def _load_persisted_workspace_inputs(
    db_session: Session,
    *,
    record: PersistedTrip,
    trip_id: str,
    policy_context: dict[str, Any] | None = None,
) -> _PersistedWorkspaceInputs | None:
    session_record = _get_or_create_workspace_session_record(db_session, record=record)
    persisted_saved_scenarios = list(
        db_session.scalars(
            select(PersistedSavedScenario)
            .where(PersistedSavedScenario.trip_id == trip_id)
            .order_by(PersistedSavedScenario.updated_at.desc())
        ).all()
    )
    bootstrap_updated = False
    if not persisted_saved_scenarios:
        persisted_saved_scenarios = _create_bootstrap_saved_scenarios(
            db_session,
            record=record,
            session_record=session_record,
        )
        bootstrap_updated = True
    persisted_inventory_bundles, inventory_summary = _build_workspace_inventory_inputs(record)
    inventory_status = str((inventory_summary.get("runtime_state") or {}).get("status") or "empty")
    runtime_search = _build_runtime_scenario_search_for_trip(
        record=record,
        inventory_bundles=persisted_inventory_bundles,
        saved_scenarios=[
            {
                "saved_scenario_id": scenario.saved_scenario_id,
                "trip_id": scenario.trip_id,
                "current_version_id": scenario.current_version_id,
                "versions": list(scenario.versions),
                "comparisons": list(scenario.comparisons),
                "tags": list(scenario.tags),
                "notes": list(scenario.notes),
            }
            for scenario in persisted_saved_scenarios
        ],
        inventory_status=inventory_status,
        organization_comparable_requirements=_policy_comparable_requirements(policy_context),
        preference_evidence=session_record.preference_evidence,
    )
    runtime_scenarios = runtime_search["scenarios"]
    lodging_base_counts = None
    if record.mode == "leisure" and runtime_scenarios:
        bundle_base_counts = {
            bundle.bundle_id: len({option.destination_id for option in bundle.lodging_options})
            for bundle in persisted_inventory_bundles
        }
        lodging_base_counts = {
            scenario["scenario_id"]: bundle_base_counts[scenario["bundle_id"]]
            for scenario in runtime_scenarios
        }
    sync_inputs: dict[str, Any] = {
        "record": record,
        "saved_scenarios": persisted_saved_scenarios,
        "runtime_option_ids": [scenario["scenario_id"] for scenario in runtime_scenarios],
        "runtime_scenarios": runtime_scenarios,
        "lodging_base_counts": lodging_base_counts,
    }
    # Probe on a copy so the unlocked read is never written back.
    probe = SimpleNamespace(
        current_saved_scenario_id=session_record.current_saved_scenario_id,
        recent_option_presentations=deepcopy(session_record.recent_option_presentations),
        pending_decisions=deepcopy(session_record.pending_decisions),
        last_updated_at=session_record.last_updated_at,
        notes=list(session_record.notes),
    )
    if _sync_workspace_session_record(cast(Any, probe), **sync_inputs):
        # Serialize with route actions, then derive the replacement from the locked state.
        _lock_workspace_trip(db_session, trip_id=trip_id, user_id=record.user_id)
        db_session.flush()
        db_session.refresh(session_record)
        if _sync_workspace_session_record(session_record, **sync_inputs):
            bootstrap_updated = True
    if bootstrap_updated:
        db_session.commit()
        refreshed_session_record = db_session.get(
            PersistedPlanningSessionState,
            f"session:{trip_id}",
        )
        if refreshed_session_record is None:
            return None
        session_record = refreshed_session_record
        persisted_saved_scenarios = list(
            db_session.scalars(
                select(PersistedSavedScenario)
                .where(PersistedSavedScenario.trip_id == trip_id)
                .order_by(PersistedSavedScenario.updated_at.desc())
            ).all()
        )
    return _PersistedWorkspaceInputs(
        session_record=session_record,
        saved_scenarios=persisted_saved_scenarios,
        inventory_bundles=persisted_inventory_bundles,
        inventory_summary=inventory_summary,
        scenario_search=runtime_search,
    )


def _assemble_persisted_workspace_context(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    record: PersistedTrip,
    inputs: _PersistedWorkspaceInputs,
    include_debug: bool,
    policy_context: dict[str, Any] | None,
) -> WorkspaceBuildContext:
    session_record = inputs.session_record
    persisted_saved_scenarios = inputs.saved_scenarios
    persisted_inventory_bundles = inputs.inventory_bundles
    activity_records = db_session.scalars(
        select(PersistedActivityLogEvent)
        .where(PersistedActivityLogEvent.trip_id == trip_id)
        .order_by(PersistedActivityLogEvent.occurred_at.desc())
        .limit(WORKSPACE_ACTIVITY_LOG_LIMIT)
    ).all()
    ledger_records = db_session.scalars(
        select(PersistedPlanningLedgerEntry)
        .where(PersistedPlanningLedgerEntry.trip_id == trip_id)
        .order_by(PersistedPlanningLedgerEntry.updated_at.desc())
        .limit(PLANNING_LEDGER_LIMIT)
    ).all()
    notebook_records = db_session.scalars(
        select(PersistedPlanningNotebookItem)
        .where(PersistedPlanningNotebookItem.trip_id == trip_id)
        .order_by(PersistedPlanningNotebookItem.updated_at.desc())
        .limit(PLANNING_NOTEBOOK_LIMIT)
    ).all()
    feasibility_summary = build_feasibility_summary_payload(persisted_inventory_bundles)
    price_rows = read_trip_prices_for_owner(db_session, user_id=user.user_id, trip_id=trip_id)
    entered_prices = build_trip_prices_payload(price_rows)
    return WorkspaceBuildContext(
        session=(_serialize_session_record(session_record) if session_record is not None else None),
        saved_scenarios=[
            {
                "saved_scenario_id": scenario.saved_scenario_id,
                "trip_id": scenario.trip_id,
                "current_version_id": scenario.current_version_id,
                "versions": list(scenario.versions),
                "comparisons": list(scenario.comparisons),
                "tags": list(scenario.tags),
                "notes": list(scenario.notes),
            }
            for scenario in persisted_saved_scenarios
        ],
        activity_log=[_serialize_activity_record(item) for item in activity_records],
        planning_ledger=_planning_ledger_state(
            [_serialize_ledger_entry(item) for item in ledger_records]
        ),
        planning_notebook=_planning_notebook_state(
            [_serialize_notebook_item(item) for item in notebook_records],
            focus_category=session_record.notebook_focus_category,
            focus_item_id=session_record.notebook_focus_item_id,
        ),
        planner_memory=build_planner_memory_payload(
            db_session,
            trip_id=trip_id,
            session_state_id=session_record.session_state_id,
        ),
        budget_state=load_budget_payload_for_workspace(db_session, record=record),
        policy_context=policy_context,
        proposal_context=(
            get_workspace_proposal_payload(
                db_session, user=user, trip_id=trip_id, trip_prices=price_rows
            )
            if record.mode == "business" or include_debug
            else None
        ),
        inventory_bundles=persisted_inventory_bundles,
        inventory_summary=inputs.inventory_summary,
        scenario_search=inputs.scenario_search,
        feasibility_summary=feasibility_summary,
        entered_prices=entered_prices,
        include_debug=include_debug,
    )


def get_workspace_payload(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    include_debug: bool = True,
) -> dict[str, Any] | None:
    fixture = FIXTURES.get(trip_id)
    record: PersistedTrip | None = None
    if fixture is not None:
        record = db_session.scalar(
            select(PersistedTrip)
            .where(PersistedTrip.trip_id == trip_id)
            .where(PersistedTrip.user_id == user.user_id)
        )
        if record is None:
            return _build_fixture_workspace_payload(trip_id=trip_id, include_debug=include_debug)
    if record is None:
        record = db_session.scalar(
            select(PersistedTrip)
            .where(PersistedTrip.trip_id == trip_id)
            .where(PersistedTrip.user_id == user.user_id)
        )
    if record is None:
        return None
    policy_context = (
        get_workspace_policy_payload(db_session, user=user, trip_id=trip_id)
        if record.mode == "business" or include_debug
        else None
    )
    inputs = _load_persisted_workspace_inputs(
        db_session,
        record=record,
        trip_id=trip_id,
        policy_context=policy_context,
    )
    if inputs is None:
        return None
    context = _assemble_persisted_workspace_context(
        db_session,
        user=user,
        trip_id=trip_id,
        record=record,
        inputs=inputs,
        include_debug=include_debug,
        policy_context=policy_context,
    )
    return _build_persisted_trip_workspace(record, context=context)


def get_workspace_scenario_comparison_payload(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
) -> dict[str, Any] | None:
    payload = _build_runtime_scenario_comparison_payload(
        db_session,
        user=user,
        trip_id=trip_id,
    )
    if payload is None:
        return None
    return dict(payload)


def _lock_workspace_trip(db: Session, *, trip_id: str, user_id: str) -> None:
    """Serialize decisions on the trip row in PostgreSQL and the writer in SQLite."""
    locked = db.execute(
        update(PersistedTrip)
        .where(PersistedTrip.trip_id == trip_id, PersistedTrip.user_id == user_id)
        .values(updated_at=PersistedTrip.updated_at)
    )
    if cast(CursorResult[Any], locked).rowcount != 1:
        raise WorkspaceTripNotFoundError("The trip was not found.")


def _get_owned_trip_record(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
) -> PersistedTrip:
    record = db_session.scalar(
        select(PersistedTrip)
        .where(PersistedTrip.trip_id == trip_id)
        .where(PersistedTrip.user_id == user.user_id)
    )
    if record is None:
        raise WorkspaceTripNotFoundError(f"Trip '{trip_id}' was not found.")
    return record


def _get_or_create_workspace_session_record(
    db_session: Session,
    *,
    record: PersistedTrip,
) -> PersistedPlanningSessionState:
    session_state_id = f"session:{record.trip_id}"
    existing = db_session.get(PersistedPlanningSessionState, session_state_id)
    if existing is not None:
        return existing

    default_session = _default_workspace_session(record)
    persisted = PersistedPlanningSessionState(
        session_state_id=default_session.session_state_id,
        trip_id=default_session.trip_id,
        user_id=default_session.user_id,
        owner_profile_id=default_session.owner_profile_id,
        mode=default_session.mode,
        started_at=default_session.started_at,
        last_updated_at=default_session.updated_at,
        interaction_state=default_session.interaction_state.to_dict(),
        recent_option_presentations=[
            item.to_dict() for item in default_session.recent_option_presentations
        ],
        pending_decisions=[item.to_dict() for item in default_session.pending_decisions],
        status=default_session.status,
        selected_planning_mode=default_session.selected_planning_mode,
        current_checkpoint_id=default_session.current_checkpoint_id,
        current_saved_scenario_id=default_session.current_saved_scenario_id,
        active_budget_plan_id=default_session.active_budget_plan_id,
        activity_log_id=default_session.activity_log_id,
        schema_version=default_session.schema_version,
        tags=list(default_session.tags),
        notes=list(default_session.notes),
    )
    db_session.add(persisted)
    db_session.flush()
    return persisted


def update_workspace_planning_mode(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    planning_mode: str,
    include_debug: bool = True,
) -> dict[str, Any]:
    if planning_mode not in PLANNING_MODES:
        raise ValueError(f"planning_mode must be one of {', '.join(PLANNING_MODES)}")
    try:
        record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    except ValueError as error:
        raise WorkspaceTripNotFoundError(str(error)) from error

    session_record = _get_or_create_workspace_session_record(db_session, record=record)
    now = datetime.now(UTC)
    timestamp = _isoformat(now)
    session_record.selected_planning_mode = planning_mode
    session_record.last_updated_at = timestamp
    record.updated_at = now
    db_session.commit()

    payload = get_workspace_payload(
        db_session,
        user=user,
        trip_id=trip_id,
        include_debug=include_debug,
    )
    if payload is None:
        raise WorkspaceTripNotFoundError(f"Trip '{trip_id}' was not found.")
    return payload


def set_workspace_active_saved_scenario(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    saved_scenario_id: str,
    include_debug: bool = True,
) -> dict[str, Any]:
    record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    scenario_record = db_session.scalar(
        select(PersistedSavedScenario).where(
            PersistedSavedScenario.saved_scenario_id == saved_scenario_id
        )
    )
    if scenario_record is None or scenario_record.trip_id != trip_id:
        raise ValueError(
            f"Saved scenario '{saved_scenario_id}' is not available for trip '{trip_id}'."
        )

    session_record = _get_or_create_workspace_session_record(db_session, record=record)
    now = datetime.now(UTC)
    timestamp = _isoformat(now)
    session_record.current_saved_scenario_id = saved_scenario_id
    session_record.last_updated_at = timestamp
    record.updated_at = now
    db_session.commit()

    payload = get_workspace_payload(
        db_session,
        user=user,
        trip_id=trip_id,
        include_debug=include_debug,
    )
    if payload is None:
        raise WorkspaceTripNotFoundError(f"Trip '{trip_id}' was not found.")
    return payload


def create_planning_ledger_entry(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    item_type: str,
    summary: str,
    status: str = "active",
    category: str = "general",
    detail: str = "",
    source_message_ids: list[str] | None = None,
    source_refs: list[str] | None = None,
    related_option_id: str | None = None,
    related_decision_id: str | None = None,
) -> dict[str, Any]:
    record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    session_record = _get_or_create_workspace_session_record(db_session, record=record)
    entry = _add_planning_ledger_entry(
        db_session,
        trip_id=trip_id,
        session_state_id=session_record.session_state_id,
        item_type=item_type,
        status=status,
        category=category,
        summary=summary,
        detail=detail,
        source_message_ids=source_message_ids,
        source_refs=source_refs,
        related_option_id=related_option_id,
        related_decision_id=related_decision_id,
        metadata={"created_by": "workspace_api"},
    )
    record.updated_at = datetime.now(UTC)
    db_session.commit()
    db_session.refresh(entry)
    return _serialize_ledger_entry(entry)


def update_planning_ledger_entry(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    ledger_entry_id: str,
    updates: dict[str, Any],
) -> dict[str, Any]:
    _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    entry = db_session.scalar(
        select(PersistedPlanningLedgerEntry)
        .where(PersistedPlanningLedgerEntry.trip_id == trip_id)
        .where(PersistedPlanningLedgerEntry.ledger_entry_id == ledger_entry_id)
    )
    if entry is None:
        raise WorkspaceTripNotFoundError(f"Ledger entry '{ledger_entry_id}' was not found.")
    if updates.get("status") is not None:
        status = str(updates["status"])
        if status not in PLANNING_LEDGER_STATUSES:
            raise ValueError(f"status must be one of {', '.join(PLANNING_LEDGER_STATUSES)}")
        entry.status = status
    if "supersedes_entry_id" in updates:
        raw_supersedes_entry_id = updates["supersedes_entry_id"]
        supersedes_entry_id = (
            None
            if raw_supersedes_entry_id is None
            else str(raw_supersedes_entry_id).strip() or None
        )
        if supersedes_entry_id is not None:
            _validate_planning_ledger_supersedes_target(
                db_session,
                trip_id=trip_id,
                ledger_entry_id=ledger_entry_id,
                supersedes_entry_id=supersedes_entry_id,
            )
        entry.supersedes_entry_id = supersedes_entry_id
    for field in (
        "category",
        "summary",
        "detail",
        "related_option_id",
        "related_decision_id",
    ):
        if updates.get(field) is not None:
            setattr(entry, field, updates[field])
    if updates.get("source_message_ids") is not None:
        entry.source_message_ids = list(updates["source_message_ids"])
    if updates.get("source_refs") is not None:
        entry.source_refs = list(updates["source_refs"])
    entry.updated_at = datetime.now(UTC)
    db_session.commit()
    db_session.refresh(entry)
    return _serialize_ledger_entry(entry)


def _validate_notebook_choice(field: str, value: str, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise ValueError(f"{field} must be one of {', '.join(allowed)}")
    return value


def create_planning_notebook_item(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    title: str,
    note: str = "",
    category: str = "other",
    status: str = "active",
    priority: str = "normal",
    source: str = "user",
    linked_ledger_entry_id: str | None = None,
    source_message_ids: list[str] | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    _validate_notebook_choice("category", category, PLANNING_NOTEBOOK_CATEGORIES)
    _validate_notebook_choice("status", status, PLANNING_NOTEBOOK_STATUSES)
    _validate_notebook_choice("priority", priority, PLANNING_NOTEBOOK_PRIORITIES)
    _validate_notebook_choice("source", source, PLANNING_NOTEBOOK_SOURCES)
    record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    session_record = _get_or_create_workspace_session_record(db_session, record=record)
    now = datetime.now(UTC)
    item = PersistedPlanningNotebookItem(
        notebook_item_id=f"notebook:{secrets.token_hex(16)}",
        trip_id=trip_id,
        session_state_id=session_record.session_state_id,
        title=title[:240],
        note=note,
        category=category,
        status=status,
        priority=priority,
        source=source,
        linked_ledger_entry_id=linked_ledger_entry_id,
        source_message_ids=list(source_message_ids or []),
        tags=list(tags or []),
        metadata_payload={"created_by": "workspace_api"},
        completed_at=now if status == "completed" else None,
        created_at=now,
        updated_at=now,
    )
    db_session.add(item)
    record.updated_at = now
    db_session.commit()
    db_session.refresh(item)
    return _serialize_notebook_item(item)


def update_planning_notebook_item(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    notebook_item_id: str,
    updates: dict[str, Any],
) -> dict[str, Any]:
    record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    item = db_session.scalar(
        select(PersistedPlanningNotebookItem)
        .where(PersistedPlanningNotebookItem.trip_id == trip_id)
        .where(PersistedPlanningNotebookItem.notebook_item_id == notebook_item_id)
    )
    if item is None:
        raise WorkspaceTripNotFoundError(f"Notebook item '{notebook_item_id}' was not found.")
    if updates.get("category") is not None:
        item.category = _validate_notebook_choice(
            "category", str(updates["category"]), PLANNING_NOTEBOOK_CATEGORIES
        )
    if updates.get("priority") is not None:
        item.priority = _validate_notebook_choice(
            "priority", str(updates["priority"]), PLANNING_NOTEBOOK_PRIORITIES
        )
    if updates.get("status") is not None:
        new_status = _validate_notebook_choice(
            "status", str(updates["status"]), PLANNING_NOTEBOOK_STATUSES
        )
        now = datetime.now(UTC)
        if new_status == "completed" and item.status != "completed":
            item.completed_at = now
        elif new_status != "completed":
            item.completed_at = None
        item.status = new_status
    for field in ("title", "note", "linked_ledger_entry_id"):
        if updates.get(field) is not None:
            setattr(item, field, updates[field])
    if updates.get("source_message_ids") is not None:
        item.source_message_ids = list(updates["source_message_ids"])
    if updates.get("tags") is not None:
        item.tags = list(updates["tags"])
    now = datetime.now(UTC)
    item.updated_at = now
    record.updated_at = now
    db_session.commit()
    db_session.refresh(item)
    return _serialize_notebook_item(item)


def delete_planning_notebook_item(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    notebook_item_id: str,
) -> None:
    record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    item = db_session.scalar(
        select(PersistedPlanningNotebookItem)
        .where(PersistedPlanningNotebookItem.trip_id == trip_id)
        .where(PersistedPlanningNotebookItem.notebook_item_id == notebook_item_id)
    )
    if item is None:
        raise WorkspaceTripNotFoundError(f"Notebook item '{notebook_item_id}' was not found.")
    session_record = _get_or_create_workspace_session_record(db_session, record=record)
    if session_record.notebook_focus_item_id == notebook_item_id:
        session_record.notebook_focus_item_id = None
    db_session.delete(item)
    record.updated_at = datetime.now(UTC)
    db_session.commit()


def set_planning_notebook_focus(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    category: str | None,
    notebook_item_id: str | None,
) -> dict[str, Any]:
    if category is not None:
        _validate_notebook_choice("category", category, PLANNING_NOTEBOOK_CATEGORIES)
    record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    session_record = _get_or_create_workspace_session_record(db_session, record=record)
    if notebook_item_id is not None:
        item = db_session.scalar(
            select(PersistedPlanningNotebookItem)
            .where(PersistedPlanningNotebookItem.trip_id == trip_id)
            .where(PersistedPlanningNotebookItem.notebook_item_id == notebook_item_id)
        )
        if item is None:
            raise WorkspaceTripNotFoundError(f"Notebook item '{notebook_item_id}' was not found.")
        if category is None:
            category = item.category
        elif category != item.category:
            raise ValueError(
                f"category '{category}' does not match notebook item category '{item.category}'."
            )
    session_record.notebook_focus_category = category
    session_record.notebook_focus_item_id = notebook_item_id
    record.updated_at = datetime.now(UTC)
    db_session.commit()
    return {"category": category, "notebook_item_id": notebook_item_id}


def _current_workspace_option_set(
    session: PlanningSessionState,
    *,
    trip_id: str,
) -> tuple[str, list[str]]:
    presentation = (
        session.recent_option_presentations[0]
        if session.recent_option_presentations
        else _default_workspace_presentation(trip_id, session.updated_at)
    )
    option_set_id = presentation.option_set_id or f"option-set:{trip_id}:workspace-bootstrap"
    option_ids = [option_id for option_id in presentation.surfaced_option_ids if option_id]
    return option_set_id, option_ids


def _store_workspace_option_presentation(
    session_record: PersistedPlanningSessionState,
    presentation: OptionPresentationRecord,
    *,
    trip_id: str,
    option_id: str,
    rejected: bool | None,
) -> None:
    previous = session_record.recent_option_presentations
    stored = previous[0] if previous else {}
    updated = {**stored, **presentation.to_dict()}
    bindings = _merged_scenario_bundle_ids(stored, (), trip_id=trip_id)
    bundle_id = itinerary_bundle_id_from_scenario_id(
        option_id, trip_id=trip_id, scenario_bundle_ids=bindings
    )
    if rejected is False:
        unbound_rejected = _unbound_rejected_option_ids(
            stored, trip_id=trip_id, scenario_bundle_ids=bindings
        )
        unbound_rejected.discard(option_id)
        updated["unbound_rejected_option_ids"] = sorted(unbound_rejected)
    if rejected is not None and bundle_id:
        rejected_bundles = _rejected_bundle_ids(
            stored, trip_id=trip_id, scenario_bundle_ids=bindings
        )
        if rejected:
            rejected_bundles.add(bundle_id)
        else:
            rejected_bundles.discard(bundle_id)
        updated["rejected_bundle_ids"] = sorted(rejected_bundles)
        projected = set(presentation.rejected_option_ids)
        for surfaced_id in presentation.surfaced_option_ids:
            surfaced_bundle = itinerary_bundle_id_from_scenario_id(
                surfaced_id, trip_id=trip_id, scenario_bundle_ids=bindings
            )
            if surfaced_bundle in rejected_bundles:
                projected.add(surfaced_id)
            elif surfaced_bundle:
                projected.discard(surfaced_id)
        updated["rejected_option_ids"] = sorted(projected)
    session_record.recent_option_presentations = [updated]


def _append_activity_event(
    db_session: Session,
    *,
    activity_event_id: str,
    trip_id: str,
    session_state_id: str,
    occurred_at: str,
    event_kind: str,
    summary: str,
    actor: str = "traveler",
    related_decision_id: str | None = None,
    related_option_set_id: str | None = None,
    metadata: dict[str, str] | None = None,
) -> None:
    db_session.add(
        PersistedActivityLogEvent(
            activity_event_id=activity_event_id,
            trip_id=trip_id,
            session_state_id=session_state_id,
            occurred_at=occurred_at,
            event_kind=event_kind,
            summary=summary,
            actor=actor,
            related_decision_id=related_decision_id,
            related_option_set_id=related_option_set_id,
            metadata_payload=metadata or {},
            tags=["workspace", "planner-action"],
            notes=[],
        )
    )


def _record_planner_action(
    db_session: Session,
    *,
    trip_id: str,
    session_state_id: str,
    activity_event_id: str,
    occurred_at: str,
    action_type: str,
    decision_id: str | None = None,
    option_set_id: str | None = None,
    option_id: str | None = None,
    choice: str | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    db_session.add(
        PersistedPlannerAction(
            planner_action_id=f"planner-action:{trip_id}:{secrets.token_hex(4)}",
            trip_id=trip_id,
            session_state_id=session_state_id,
            activity_event_id=activity_event_id,
            occurred_at=occurred_at,
            action_type=action_type,
            decision_id=decision_id,
            option_set_id=option_set_id,
            option_id=option_id,
            choice=choice,
            payload=payload or {},
        )
    )


def answer_workspace_planner_decision(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    decision_id: str,
    choice: str,
    include_debug: bool = True,
) -> dict[str, Any]:
    _lock_workspace_trip(db_session, trip_id=trip_id, user_id=user.user_id)
    record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    session_record = _get_or_create_workspace_session_record(db_session, record=record)
    session = PlanningSessionState.from_dict(_serialize_session_record(session_record))
    matching = next(
        (decision for decision in session.pending_decisions if decision.decision_id == decision_id),
        None,
    )
    if matching is None:
        raise ValueError(f"Decision '{decision_id}' was not found in the workspace session.")
    if choice not in matching.choices:
        raise ValueError(f"Choice '{choice}' is not valid for decision '{decision_id}'.")

    session.pending_decisions = [
        decision for decision in session.pending_decisions if decision.decision_id != decision_id
    ]
    session.updated_at = _isoformat(datetime.now(UTC))
    session.notes.append(f"decision:{decision_id}:{choice}")
    session_record.pending_decisions = [item.to_dict() for item in session.pending_decisions]
    session_record.notes = list(session.notes)
    session_record.last_updated_at = session.updated_at
    record.updated_at = datetime.now(UTC)
    activity_event_id = f"activity:{trip_id}:{secrets.token_hex(4)}"
    occurred_at = _isoformat(datetime.now(UTC))
    _append_activity_event(
        db_session,
        activity_event_id=activity_event_id,
        trip_id=trip_id,
        session_state_id=session.session_state_id,
        occurred_at=occurred_at,
        event_kind="decision_recorded",
        summary=f"Traveler answered '{matching.title}' with '{choice}'.",
        related_decision_id=decision_id,
        related_option_set_id=matching.related_option_set_id,
        metadata={"choice": choice},
    )
    _record_planner_action(
        db_session,
        trip_id=trip_id,
        session_state_id=session.session_state_id,
        activity_event_id=activity_event_id,
        occurred_at=occurred_at,
        action_type="decision_answer",
        decision_id=decision_id,
        option_set_id=matching.related_option_set_id,
        choice=choice,
        payload={"decision_title": matching.title},
    )
    _add_planning_ledger_entry(
        db_session,
        trip_id=trip_id,
        session_state_id=session.session_state_id,
        item_type="decision",
        status="completed",
        category="decisions",
        summary=f"{matching.title}: {choice}",
        detail=matching.prompt,
        source_refs=[activity_event_id],
        related_decision_id=decision_id,
        metadata={"choice": choice},
    )
    db_session.commit()
    return (
        get_workspace_payload(
            db_session,
            user=user,
            trip_id=trip_id,
            include_debug=include_debug,
        )
        or {}
    )


def _record_workspace_preference_evidence(
    session_record: PersistedPlanningSessionState,
    *,
    record: PersistedTrip,
    presentation_snapshot: dict[str, Any],
    option_set_id: str,
    option_id: str,
    action_type: str,
    already_selected: bool,
    activity_event_id: str,
    occurred_at: str,
) -> None:
    if record.mode != "leisure" or action_type != "accept" or already_selected:
        return
    accepted_ids = [
        item
        for item in presentation_snapshot.get("accepted_evidence_option_ids", [])
        if isinstance(item, str)
    ]
    if option_id in accepted_ids:
        return
    lodging_base_counts = presentation_snapshot.get("lodging_base_counts") or {}
    preference_update = build_lodging_base_reaction_update(
        _runtime_leisure_profile(
            primary_regions=tuple(record.primary_regions),
            duration_days=record.duration_days,
            traveler_party_kind=record.traveler_party_kind,
        ),
        signal_id=activity_event_id,
        option_set_id=option_set_id,
        option_id=option_id,
        action_type=action_type,
        lodging_base_count=lodging_base_counts.get(option_id, 0),
    )
    if preference_update is None:
        return
    for evidence in preference_update.emitted_evidence:
        evidence.observed_at = occurred_at
    session_record.preference_evidence = [
        *session_record.preference_evidence,
        *(evidence.to_dict() for evidence in preference_update.emitted_evidence),
    ]
    session_record.recent_option_presentations = [
        {
            **session_record.recent_option_presentations[0],
            "accepted_evidence_option_ids": [*accepted_ids, option_id],
        }
    ]


def submit_workspace_option_feedback(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    option_id: str,
    action_type: str,
    decision_id: str | None = None,
    presentation_id: str,
    include_debug: bool = True,
) -> dict[str, Any]:
    _lock_workspace_trip(db_session, trip_id=trip_id, user_id=user.user_id)
    record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    session_record = _get_or_create_workspace_session_record(db_session, record=record)
    db_session.refresh(session_record)
    presentation_snapshot = require_matching_presentation(
        session_record.recent_option_presentations, presentation_id=presentation_id
    )
    session = PlanningSessionState.from_dict(_serialize_session_record(session_record))
    option_set_id, valid_option_ids = _current_workspace_option_set(session, trip_id=trip_id)
    if option_id not in valid_option_ids:
        raise ValueError(
            f"Option '{option_id}' is not available in the current workspace option set."
        )
    surfaced_option_ids = [
        item
        for item in presentation_snapshot.get("surfaced_option_ids", [])
        if isinstance(item, str)
    ]
    if option_id not in surfaced_option_ids:
        raise WorkspaceStalePresentationError(
            "Option is not part of the submitted workspace planner presentation; refresh the workspace."
        )
    presentation = (
        session.recent_option_presentations[0]
        if session.recent_option_presentations
        else _default_workspace_presentation(trip_id, session.updated_at)
    )
    already_selected = presentation_snapshot.get("selected_option_id") == option_id
    presentation.surfaced_option_ids = valid_option_ids
    presentation.option_set_id = option_set_id
    if presentation.highlighted_option_id not in valid_option_ids:
        presentation.highlighted_option_id = valid_option_ids[0]
    if presentation.selected_option_id not in valid_option_ids:
        presentation.selected_option_id = None
    presentation.rejected_option_ids = [
        item for item in presentation.rejected_option_ids if item in valid_option_ids
    ]

    event_kind, summary = _apply_workspace_option_feedback_action(
        session, presentation, option_id=option_id, action_type=action_type
    )

    presentation.summary = summary
    session.recent_option_presentations = [presentation]
    session.updated_at = _isoformat(datetime.now(UTC))
    session.notes.append(f"feedback:{action_type}:{option_id}")
    if action_type in {"revise", "do_more_before_asking_again"} and not session.pending_decisions:
        session.pending_decisions = [
            PendingDecision(
                decision_id=f"decision:{trip_id}:follow-up",
                title="Confirm the next planner pass",
                prompt="Should the planner keep iterating before another checkpoint?",
                created_at=session.updated_at,
                choices=[
                    "Keep the current direction.",
                    "Compare another route option first.",
                ],
                related_option_set_id=option_set_id,
                notes=["Generated after workspace option feedback."],
            )
        ]

    _store_workspace_option_presentation(
        session_record,
        presentation,
        trip_id=trip_id,
        option_id=option_id,
        rejected={"reject": True, "accept": False}.get(action_type),
    )
    session_record.pending_decisions = [item.to_dict() for item in session.pending_decisions]
    session_record.interaction_state = session.interaction_state.to_dict()
    session_record.notes = list(session.notes)
    session_record.last_updated_at = session.updated_at
    record.updated_at = datetime.now(UTC)
    activity_event_id = f"activity:{trip_id}:{secrets.token_hex(4)}"
    occurred_at = _isoformat(datetime.now(UTC))
    _record_workspace_preference_evidence(
        session_record,
        record=record,
        presentation_snapshot=presentation_snapshot,
        option_set_id=option_set_id,
        option_id=option_id,
        action_type=action_type,
        already_selected=already_selected,
        activity_event_id=activity_event_id,
        occurred_at=occurred_at,
    )
    _append_activity_event(
        db_session,
        activity_event_id=activity_event_id,
        trip_id=trip_id,
        session_state_id=session.session_state_id,
        occurred_at=occurred_at,
        event_kind=event_kind,
        summary=summary,
        related_decision_id=decision_id,
        related_option_set_id=option_set_id,
        metadata={"action_type": action_type, "option_id": option_id},
    )
    _record_planner_action(
        db_session,
        trip_id=trip_id,
        session_state_id=session.session_state_id,
        activity_event_id=activity_event_id,
        occurred_at=occurred_at,
        action_type=action_type,
        decision_id=decision_id,
        option_set_id=option_set_id,
        option_id=option_id,
        payload={"summary": summary},
    )
    ledger_type = "option_rejected" if action_type == "reject" else "option_considered"
    ledger_status = (
        "rejected"
        if action_type == "reject"
        else (
            "completed"
            if action_type == "accept"
            else "deferred" if action_type == "save_as_fallback" else "active"
        )
    )
    _add_planning_ledger_entry(
        db_session,
        trip_id=trip_id,
        session_state_id=session.session_state_id,
        item_type=ledger_type,
        status=ledger_status,
        summary=summary,
        detail=f"Planner panel feedback action: {action_type}",
        source_refs=[activity_event_id],
        related_option_id=option_id,
        related_decision_id=decision_id,
        metadata={"action_type": action_type, "option_set_id": option_set_id},
    )
    db_session.commit()
    return (
        get_workspace_payload(
            db_session,
            user=user,
            trip_id=trip_id,
            include_debug=include_debug,
        )
        or {}
    )


def _without_route_option_notes(notes: list[str], option_id: str) -> list[str]:
    managed_prefixes = ("fallback:", "needs_research:")
    managed_tokens = {f"{prefix}{option_id}" for prefix in managed_prefixes}
    return [note for note in notes if note not in managed_tokens]


def _apply_route_option_action(
    session: PlanningSessionState,
    presentation: OptionPresentationRecord,
    *,
    action_type: str,
    option_id: str,
) -> tuple[str, str]:
    """Apply one route-option transition and return its audit presentation."""

    presentation.rejected_option_ids = [
        item for item in presentation.rejected_option_ids if item != option_id
    ]
    if action_type == "make_baseline":
        presentation.selected_option_id = option_id
        return (
            "decision_recorded",
            f"Traveler made route option '{option_id}' the comparison baseline.",
        )
    if action_type == "keep":
        if presentation.selected_option_id == option_id:
            presentation.selected_option_id = None
        presentation.notes.append(f"fallback:{option_id}")
        return (
            "decision_recorded",
            f"Traveler kept route option '{option_id}' for later comparison.",
        )
    if action_type == "reject":
        presentation.rejected_option_ids.append(option_id)
        if presentation.selected_option_id == option_id:
            presentation.selected_option_id = None
        return "option_rejected", f"Traveler rejected route option '{option_id}'."
    if action_type == "reopen":
        return (
            "decision_recorded",
            f"Traveler reopened route option '{option_id}' for comparison.",
        )
    presentation.notes.append(f"needs_research:{option_id}")
    session.interaction_state.auto_advance_research_passes += 1
    return (
        "rerank_requested",
        f"Traveler asked the planner to revise route option '{option_id}'.",
    )


def _route_option_ledger_state(action_type: str) -> tuple[str, str]:
    item_type = "option_rejected" if action_type == "reject" else "option_considered"
    statuses = {
        "reject": "rejected",
        "make_baseline": "completed",
        "keep": "deferred",
    }
    return item_type, statuses.get(action_type, "active")


def submit_workspace_route_option_action(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    option_id: str,
    action_type: str,
    include_debug: bool = True,
) -> dict[str, Any]:
    if action_type not in ROUTE_OPTION_ACTIONS:
        raise ValueError(f"action_type must be one of {', '.join(ROUTE_OPTION_ACTIONS)}")

    _lock_workspace_trip(db_session, trip_id=trip_id, user_id=user.user_id)
    record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    session_record = _get_or_create_workspace_session_record(db_session, record=record)
    session = PlanningSessionState.from_dict(_serialize_session_record(session_record))
    option_set_id, valid_option_ids = _current_workspace_option_set(session, trip_id=trip_id)
    if option_id not in valid_option_ids:
        raise ValueError(
            f"Route option '{option_id}' is not available in the current workspace comparison."
        )

    presentation = (
        session.recent_option_presentations[0]
        if session.recent_option_presentations
        else _default_workspace_presentation(trip_id, session.updated_at)
    )
    presentation.surfaced_option_ids = valid_option_ids
    presentation.option_set_id = option_set_id
    if presentation.highlighted_option_id not in valid_option_ids:
        presentation.highlighted_option_id = valid_option_ids[0]
    if presentation.selected_option_id not in valid_option_ids:
        presentation.selected_option_id = None
    presentation.rejected_option_ids = [
        item for item in presentation.rejected_option_ids if item in valid_option_ids
    ]
    presentation.notes = _without_route_option_notes(list(presentation.notes), option_id)
    if action_type == "make_baseline" and _workspace_option_is_rejected(
        session_record.recent_option_presentations,
        presentation,
        trip_id=trip_id,
        option_id=option_id,
    ):
        raise ValueError("Reopen the rejected route before making it the baseline.")

    event_kind, summary = _apply_route_option_action(
        session, presentation, action_type=action_type, option_id=option_id
    )
    presentation.summary = summary
    session.recent_option_presentations = [presentation]
    session.updated_at = _isoformat(datetime.now(UTC))
    session.notes.append(f"route-option:{action_type}:{option_id}")
    if action_type == "revise" and not session.pending_decisions:
        session.pending_decisions = [
            PendingDecision(
                decision_id=f"decision:{trip_id}:route-option-revision",
                title="Confirm route revision focus",
                prompt="Should the planner revise this route before comparing options again?",
                created_at=session.updated_at,
                choices=[
                    "Revise this route option.",
                    "Keep comparing the current options.",
                ],
                related_option_set_id=option_set_id,
                notes=["Generated after a route-option revision request."],
            )
        ]

    _store_workspace_option_presentation(
        session_record,
        presentation,
        trip_id=trip_id,
        option_id=option_id,
        rejected={"reject": True, "reopen": False}.get(action_type),
    )
    session_record.pending_decisions = [item.to_dict() for item in session.pending_decisions]
    session_record.interaction_state = session.interaction_state.to_dict()
    session_record.notes = list(session.notes)
    session_record.last_updated_at = session.updated_at
    record.updated_at = datetime.now(UTC)
    activity_event_id = f"activity:{trip_id}:{secrets.token_hex(4)}"
    occurred_at = _isoformat(datetime.now(UTC))
    _append_activity_event(
        db_session,
        activity_event_id=activity_event_id,
        trip_id=trip_id,
        session_state_id=session.session_state_id,
        occurred_at=occurred_at,
        event_kind=event_kind,
        summary=summary,
        related_option_set_id=option_set_id,
        metadata={"action_type": action_type, "option_id": option_id},
    )
    _record_planner_action(
        db_session,
        trip_id=trip_id,
        session_state_id=session.session_state_id,
        activity_event_id=activity_event_id,
        occurred_at=occurred_at,
        action_type=f"route_option_{action_type}",
        option_set_id=option_set_id,
        option_id=option_id,
        payload={
            "summary": summary,
            "route_option_action": action_type,
        },
    )
    ledger_type, ledger_status = _route_option_ledger_state(action_type)
    _add_planning_ledger_entry(
        db_session,
        trip_id=trip_id,
        session_state_id=session.session_state_id,
        item_type=ledger_type,
        status=ledger_status,
        summary=summary,
        detail=f"Route option action: {action_type}",
        source_refs=[activity_event_id],
        related_option_id=option_id,
        metadata={"action_type": action_type, "option_set_id": option_set_id},
    )
    db_session.commit()
    return (
        get_workspace_payload(
            db_session,
            user=user,
            trip_id=trip_id,
            include_debug=include_debug,
        )
        or {}
    )
