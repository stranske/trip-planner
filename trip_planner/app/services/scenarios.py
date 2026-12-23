from __future__ import annotations

import json
import re
import unicodedata
from copy import deepcopy
from dataclasses import dataclass
from importlib import resources
from typing import Any

from trip_planner.business import (
    ApprovalTargets,
    BusinessTravelProfile,
    ComfortFloors,
    CostControls,
    DocumentationRequirements,
    ExceptionStrategy,
    PolicyConstraints,
    PolicyConstraintSet,
    ScheduleRequirements,
    TravelerContext,
    TripPurpose,
    VendorConstraints,
    derive_business_planning_objectives,
)
from trip_planner.itinerary import (
    assemble_itinerary_scenarios,
    derive_itinerary_objectives,
    evaluate_bundle_feasibility,
)
from trip_planner.options import InventoryBundle
from trip_planner.preferences import (
    Anchor,
    BudgetModel,
    DateWindow,
    DurationBounds,
    HardConstraints,
    HybridFactor,
    LeisurePreferenceProfile,
    PreferenceEvidence,
    TradeoffDimension,
    TripFrame,
    resolve_leisure_profile,
)
from trip_planner.preferences import schema as leisure_schema
from trip_planner.preferences.fixture_corpus import load_fixture_map
from trip_planner.ranking import (
    BusinessRankingEngine,
    LeisureRankingEngine,
    RankedResult,
    RankedResultSet,
)


@dataclass(frozen=True, slots=True)
class ScenarioFixtureSeed:
    trip_mode: str
    title: str
    leisure_fixture_id: str | None = None
    business_profile_fixture: str | None = None
    business_constraint_fixture: str | None = None


_SCENARIO_FIXTURE_SEEDS: dict[str, ScenarioFixtureSeed] = {
    "trip-leisure-kyoto-draft": ScenarioFixtureSeed(
        trip_mode="leisure",
        title="Kyoto ranked scenario workspace",
        leisure_fixture_id="urban-historian",
    ),
    "trip-business-client-summit": ScenarioFixtureSeed(
        trip_mode="business",
        title="Client summit ranked scenarios",
        business_profile_fixture="client_meeting_profile.json",
        business_constraint_fixture="policy_round_trip_exception.json",
    ),
}

_DEFAULT_LEISURE_FIXTURE_ID = "urban-historian"
_DEFAULT_BUSINESS_PROFILE_FIXTURE = "client_meeting_profile.json"
_DEFAULT_BUSINESS_CONSTRAINT_FIXTURE = "policy_round_trip_exception.json"
_RUNTIME_LODGING_KEY = "lodging"
_RUNTIME_TRANSPORT_KEY = "transport"
_RUNTIME_ACTIVITIES_KEY = "activities"
_RUNTIME_DEFAULT_HOME_AIRPORT = "ORD"
_BUSINESS_HOME_AIRPORT_BY_REGION: dict[str, str] = {
    "austin": "AUS",
    "chicago": "ORD",
    "kyoto": "KIX",
    "lisbon": "LIS",
    "seattle": "SEA",
    "tokyo": "HND",
}
_RUNTIME_SPENDING_PRIORITIES: dict[str, float] = {
    _RUNTIME_LODGING_KEY: 0.42,
    _RUNTIME_TRANSPORT_KEY: 0.36,
    _RUNTIME_ACTIVITIES_KEY: 0.5,
}
_RUNTIME_QUALITY_FLOORS: dict[str, str] = {
    _RUNTIME_LODGING_KEY: "comfortable local base",
    _RUNTIME_TRANSPORT_KEY: "low-friction transfers",
}
_RUNTIME_COMPARISON_REQUIREMENTS: dict[str, int] = {
    _RUNTIME_LODGING_KEY: 1,
    _RUNTIME_TRANSPORT_KEY: 1,
}
_RUNTIME_REQUIRED_RECEIPT_CATEGORIES = [_RUNTIME_LODGING_KEY, _RUNTIME_TRANSPORT_KEY]
_RUNTIME_TRADEOFF_CONFIDENCE = 0.45
_RUNTIME_TRADEOFF_SALIENCE = 0.35
_RUNTIME_TRADEOFF_STABILITY = 0.4


_BUSINESS_RESOURCE_PACKAGE = "trip_planner.resources.business"


def _load_business_fixture_json(name: str) -> dict[str, Any]:
    payload = resources.files(_BUSINESS_RESOURCE_PACKAGE).joinpath(name).read_text(encoding="utf-8")
    return json.loads(payload)


def _default_scenario_title(
    *,
    trip_mode: str,
    trip_title: str | None,
    primary_regions: tuple[str, ...],
) -> str:
    subject = trip_title or ", ".join(primary_regions[:2]) or "Persisted trip"
    suffix = "ranked scenarios" if trip_mode == "business" else "runtime scenarios"
    return f"{subject} {suffix}"


def _slug(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    return "-".join(re.findall(r"[a-z0-9]+", normalized.lower())) or "destination"


def _home_airport_for_regions(primary_regions: tuple[str, ...]) -> str:
    for region in primary_regions:
        region_slug = _slug(region)
        for candidate in (region_slug, *region_slug.split("-")):
            if candidate in _BUSINESS_HOME_AIRPORT_BY_REGION:
                return _BUSINESS_HOME_AIRPORT_BY_REGION[candidate]
    return _RUNTIME_DEFAULT_HOME_AIRPORT


def _runtime_leisure_profile(
    *,
    primary_regions: tuple[str, ...],
    duration_days: int | None,
    traveler_party_kind: str | None,
) -> LeisurePreferenceProfile:
    traveler_party = (
        traveler_party_kind if traveler_party_kind in leisure_schema.TRAVELER_PARTIES else None
    )
    trip_frame = TripFrame(
        duration_days=duration_days,
        traveler_party=traveler_party,
        trip_stage="first_visit",
        regions_in_scope=list(primary_regions),
    )
    hard_constraints = HardConstraints(
        date_window=DateWindow(),
        duration_bounds=(
            DurationBounds(
                min_days=duration_days,
                max_days=duration_days,
            )
            if duration_days is not None
            else DurationBounds()
        ),
        must_include_places=list(primary_regions),
    )
    budget_model = BudgetModel(
        total_budget_sensitivity=0.45,
        spending_priorities=dict(_RUNTIME_SPENDING_PRIORITIES),
        quality_floors=dict(_RUNTIME_QUALITY_FLOORS),
    )
    tradeoffs = {
        key: TradeoffDimension(
            confidence=_RUNTIME_TRADEOFF_CONFIDENCE,
            salience=_RUNTIME_TRADEOFF_SALIENCE,
            stability=_RUNTIME_TRADEOFF_STABILITY,
        )
        for key in leisure_schema.TRADEOFF_DIMENSION_KEYS
    }
    tradeoffs["route_coherence_vs_eclectic_contrast"].value = 0.35
    tradeoffs["breadth_vs_depth"].value = -0.2 if duration_days and duration_days <= 4 else 0.1
    tradeoffs["self_reliance_vs_convenience"].value = -0.25
    tradeoffs["iconic_vs_discovery"].value = -0.15
    if duration_days and duration_days <= 4:
        tradeoffs["movement_vs_friction"].value = -0.25
        tradeoffs["recovery_vs_intensity"].value = 0.25

    anchors: dict[str, list[Anchor]] = {group: [] for group in leisure_schema.ANCHOR_GROUPS}
    anchors["place_anchors"] = [
        Anchor(
            type="primary_region",
            label=region,
            strength=0.72,
            flexibility=0.35,
            notes="Derived from persisted trip primary region.",
        )
        for region in primary_regions[:3]
    ]
    anchors["quality_floor_anchors"] = [
        Anchor(
            type="workspace_quality_floor",
            label="comparison-ready runtime inventory",
            strength=0.62,
            flexibility=0.45,
            notes="Protects source-backed workspace review for arbitrary persisted trips.",
        )
    ]
    return LeisurePreferenceProfile(
        trip_frame=trip_frame,
        hard_constraints=hard_constraints,
        budget_model=budget_model,
        tradeoff_dimensions=tradeoffs,
        hybrid_factors={
            "food": HybridFactor(mode="tradeoff", salience=0.35, tradeoff_role="atmosphere"),
            "rest": HybridFactor(
                mode="anchor", salience=0.45, anchor_strength=0.5, tradeoff_role="rhythm"
            ),
            "music": HybridFactor(mode="tradeoff", salience=0.2, tradeoff_role="atmosphere"),
            "route_modes": HybridFactor(
                mode="both", salience=0.45, anchor_strength=0.35, tradeoff_role="route_design"
            ),
        },
        anchors=anchors,
    )


def _runtime_business_profile(
    *,
    trip_title: str | None,
    primary_regions: tuple[str, ...],
    traveler_party_kind: str | None,
) -> BusinessTravelProfile:
    purpose_summary = trip_title or ", ".join(primary_regions[:2]) or "Persisted business trip"
    return BusinessTravelProfile(
        traveler_context=TravelerContext(
            employee_type="employee",
            traveler_experience="occasional",
            home_airport=_home_airport_for_regions(primary_regions),
            loyalty_programs=[],
            mobility_or_access_needs=[],
        ),
        trip_purpose=TripPurpose(
            purpose_type="client_meeting",
            business_justification=(f"Plan source-backed workspace options for {purpose_summary}."),
            required_presence_windows=[],
            trip_criticality="medium",
        ),
        policy_constraints=PolicyConstraints(
            required_booking_channels=[],
            documentation_rules=["retain runtime inventory provenance"],
        ),
        vendor_constraints=VendorConstraints(
            approved_vendors=[],
            comparison_requirements=dict(_RUNTIME_COMPARISON_REQUIREMENTS),
        ),
        schedule_requirements=ScheduleRequirements(
            arrival_buffer_preference="moderate",
            meeting_protection_priority=0.7,
            same_day_return_tolerance=0.4,
            red_eye_tolerance=0.15,
        ),
        cost_controls=CostControls(
            overall_cost_priority=0.55,
            policy_compliance_priority=0.65,
            employee_convenience_priority=0.55,
        ),
        comfort_floors=ComfortFloors(
            lodging_needs=["quiet workspace-ready base"],
            transport_needs=["low-risk arrival timing"],
            work_enablers=["reliable wifi"],
        ),
        documentation_requirements=DocumentationRequirements(
            required_receipt_categories=list(_RUNTIME_REQUIRED_RECEIPT_CATEGORIES),
            justification_fields=["business purpose", "source-backed option rationale"],
            comparable_capture_required=True,
            booking_link_retention_required=True,
        ),
        approval_targets=ApprovalTargets(
            needs_manager_approval=traveler_party_kind == "team",
            approval_roles=["manager"] if traveler_party_kind == "team" else [],
        ),
        exception_strategy=ExceptionStrategy(
            fallback_mode="nearest_compliant",
            require_additional_comparables=False,
            notes=["Prefer compliant runtime inventory before exception paths."],
        ),
    )


def _composition_note_json(bundle: InventoryBundle, prefix: str) -> list[Any] | None:
    for note in bundle.composition_summary.notes:
        if note.startswith(f"{prefix}="):
            parsed = json.loads(note.split("=", 1)[1])
            if isinstance(parsed, list):
                return parsed
    return None


def _measured_route_sequence(bundle: InventoryBundle) -> list[str] | None:
    parsed = _composition_note_json(bundle, "measured_route_sequence")
    if parsed is None:
        return None
    return [str(item) for item in parsed]


def _bundle_ranked_results(
    ranked_results: RankedResultSet,
    bundles: list[InventoryBundle],
) -> RankedResultSet:
    bundle_map = {bundle.bundle_id: bundle for bundle in bundles}

    return RankedResultSet(
        result_set_id=ranked_results.result_set_id,
        trip_id=ranked_results.trip_id,
        purpose=ranked_results.purpose,
        scope=ranked_results.scope,
        title=ranked_results.title,
        explanation=list(ranked_results.explanation),
        source_refs=list(ranked_results.source_refs),
        schema_version=ranked_results.schema_version,
        results=[
            RankedResult(
                result_id=result.result_id.replace("ranked:item:", "ranked:bundle:", 1),
                result_kind="bundle",
                rank=result.rank,
                score=result.score,
                target_bundle_id=(
                    result.target_option.option_id
                    if result.target_option is not None
                    else result.explanation_records[0].target_id
                ),
                supporting_option_ids=list(result.supporting_option_ids),
                supporting_destination_ids=list(result.supporting_destination_ids),
                route_sequence=list(
                    result.route_sequence
                    or _measured_route_sequence(
                        bundle_map[
                            (
                                result.target_option.option_id
                                if result.target_option is not None
                                else result.explanation_records[0].target_id
                            )
                        ]
                    )
                    or bundle_map[
                        (
                            result.target_option.option_id
                            if result.target_option is not None
                            else result.explanation_records[0].target_id
                        )
                    ].destination_ids
                ),
                score_breakdown=result.score_breakdown,
                confidence_summary=result.confidence_summary,
                explanation_records=list(result.explanation_records),
                unresolved_risks=list(result.unresolved_risks),
                source_refs=list(result.source_refs),
                notes=list(result.notes),
            )
            for result in ranked_results.results
        ],
    )


def build_workspace_scenario_search(
    *,
    trip_id: str,
    trip_mode: str,
    bundles: list[InventoryBundle],
    trip_title: str | None = None,
    primary_regions: tuple[str, ...] = (),
    duration_days: int | None = None,
    traveler_party_kind: str | None = None,
    organization_comparable_requirements: dict[str, int] | None = None,
    preference_evidence: list[dict[str, Any]] | None = None,
):
    fixture_seed = _SCENARIO_FIXTURE_SEEDS.get(trip_id)
    title = _default_scenario_title(
        trip_mode=trip_mode,
        trip_title=trip_title,
        primary_regions=primary_regions,
    )
    if fixture_seed is not None and fixture_seed.trip_mode != trip_mode:
        raise KeyError(f"Unsupported scenario fixture trip: {trip_id}")
    if not bundles:
        raise ValueError("Workspace scenario search requires at least one inventory bundle")

    feasibility_outputs = {
        bundle.bundle_id: evaluate_bundle_feasibility(bundle) for bundle in bundles
    }

    scenario_objectives: object

    if trip_mode == "leisure":
        if fixture_seed is not None:
            leisure_fixture_id = fixture_seed.leisure_fixture_id or _DEFAULT_LEISURE_FIXTURE_ID
            traveler_fixture = load_fixture_map()[leisure_fixture_id]
            leisure_profile = deepcopy(traveler_fixture.profile)
            evidence_records = traveler_fixture.evidence
            ranking_title = fixture_seed.title
        else:
            leisure_profile = _runtime_leisure_profile(
                primary_regions=primary_regions,
                duration_days=duration_days,
                traveler_party_kind=traveler_party_kind,
            )
            evidence_records = [
                PreferenceEvidence.from_dict(item) for item in preference_evidence or ()
            ]
            ranking_title = title
        resolved_profile = resolve_leisure_profile(leisure_profile, evidence_records)
        leisure_objectives = derive_itinerary_objectives(
            resolved_profile,
            trip_id=trip_id,
            objective_id=f"objective:{trip_id}:ranking",
        )
        ranked_results = LeisureRankingEngine().rank_bundles(
            resolved_profile.profile,
            leisure_objectives,
            bundles,
            trip_id=trip_id,
            title=ranking_title,
            feasibility_outputs=feasibility_outputs,
        )
        scenario_objectives = leisure_objectives
    else:
        if fixture_seed is not None:
            business_profile_fixture = (
                fixture_seed.business_profile_fixture or _DEFAULT_BUSINESS_PROFILE_FIXTURE
            )
            business_constraint_fixture = (
                fixture_seed.business_constraint_fixture or _DEFAULT_BUSINESS_CONSTRAINT_FIXTURE
            )
            business_profile = BusinessTravelProfile.from_dict(
                _load_business_fixture_json(business_profile_fixture)
            )
            constraint_payload = _load_business_fixture_json(business_constraint_fixture)
            constraint_set = PolicyConstraintSet(**constraint_payload["constraint_set"])
            ranking_title = fixture_seed.title
        else:
            business_profile = _runtime_business_profile(
                trip_title=trip_title,
                primary_regions=primary_regions,
                traveler_party_kind=traveler_party_kind,
            )
            constraint_set = None
            ranking_title = title
        business_objectives = derive_business_planning_objectives(
            business_profile,
            trip_id=trip_id,
            constraint_set=constraint_set,
            organization_comparable_requirements=organization_comparable_requirements,
        )
        ranked_results = BusinessRankingEngine().rank_bundles(
            business_profile,
            business_objectives,
            bundles,
            trip_id=trip_id,
            title=ranking_title,
            constraint_set=constraint_set,
            feasibility_outputs=feasibility_outputs,
        )
        scenario_objectives = business_objectives

    return assemble_itinerary_scenarios(
        _bundle_ranked_results(ranked_results, bundles),
        bundles=bundles,
        objectives=scenario_objectives,
        feasibility_outputs=feasibility_outputs,
        title=ranking_title,
    )


def _scenario_output_status(scenario: dict[str, Any]) -> str:
    if not scenario["scenario_summary"]["feasible"]:
        return "critical"
    if scenario["scenario_summary"]["recommended_for_selection"]:
        return "positive"
    return "caution"


def build_scenario_ranking_outputs(
    *,
    trip_id: str,
    scenario_search: dict[str, Any],
) -> list[dict[str, Any]]:
    scenarios = list(scenario_search.get("scenarios", []))
    if not scenarios:
        return []

    lead = scenarios[0]
    outputs: list[dict[str, Any]] = [
        {
            "output_id": f"output:{trip_id}:scenario-ranking-summary",
            "title": "Scenario ranking summary",
            "body": (
                f"{len(scenarios)} ranked scenario(s) are ready for workspace review. "
                f"Top scenario: {lead['title']}."
            ),
            "tags": ["scenario-ranking", "workspace-runtime"],
            "status": _scenario_output_status(lead),
            "highlights": [
                scenario_search.get("title") or "Scenario ranking is active.",
                f"Primary route: {' -> '.join(lead['scenario_summary'].get('route_sequence', [])) or 'not surfaced yet'}.",
                f"Generated from {scenario_search.get('source_result_set_id', 'ranked workspace scenarios')}.",
            ],
        }
    ]

    for scenario in scenarios[:3]:
        outputs.append(
            {
                "output_id": f"output:{trip_id}:scenario-rank:{scenario['rank']}",
                "title": f"Rank #{scenario['rank']} {scenario['title']}",
                "body": (
                    f"{scenario['scenario_summary']['headline']} "
                    f"Score {scenario['score']:.2f} with "
                    f"{scenario['scenario_summary']['total_travel_minutes']} travel minutes and "
                    f"{scenario['scenario_summary']['total_transfer_count']} transfer(s)."
                ),
                "tags": [
                    "scenario-ranking",
                    scenario["scenario_summary"]["scenario_kind"],
                    (
                        "recommended"
                        if scenario["scenario_summary"]["recommended_for_selection"]
                        else "fallback"
                    ),
                ],
                "status": _scenario_output_status(scenario),
                "highlights": [
                    f"Route: {' -> '.join(scenario['scenario_summary'].get('route_sequence', [])) or 'not surfaced yet'}.",
                    *[
                        tradeoff["summary"]
                        for tradeoff in scenario.get("unresolved_tradeoffs", [])[:2]
                    ],
                ],
            }
        )

    return outputs


def build_scenario_ranking_payload(
    *,
    trip_id: str,
    scenario_search: dict[str, Any],
) -> dict[str, Any]:
    scenarios = list(scenario_search.get("scenarios", []))
    lead = scenarios[0] if scenarios else None
    rows = []
    for scenario in scenarios:
        summary = scenario["scenario_summary"]
        rows.append(
            {
                "scenario_id": scenario["scenario_id"],
                "title": scenario["title"],
                "rank": scenario["rank"],
                "score": scenario["score"],
                "status": _scenario_output_status(scenario),
                "summary": summary["headline"],
                "scenario_kind": summary["scenario_kind"],
                "recommended_for_selection": summary["recommended_for_selection"],
                "feasible": summary["feasible"],
                "route_sequence": list(summary.get("route_sequence") or []),
                "total_travel_minutes": summary["total_travel_minutes"],
                "total_transfer_count": summary["total_transfer_count"],
                "estimated_total": summary.get("estimated_total"),
                "source_result_id": scenario.get("source_result_id"),
                "supporting_option_ids": list(scenario.get("supporting_option_ids") or []),
                "objective_refs": list(scenario.get("objective_refs") or []),
                "unresolved_tradeoffs": list(scenario.get("unresolved_tradeoffs") or []),
            }
        )

    return {
        "ranking_id": f"ranking:{trip_id}:workspace",
        "trip_id": trip_id,
        "title": scenario_search.get("title") or "Workspace scenario ranking",
        "summary": (
            f"{len(rows)} ranked scenario(s) are available for workspace review."
            if rows
            else "No ranked scenarios are available for this workspace yet."
        ),
        "lead_scenario_id": lead["scenario_id"] if lead else None,
        "source_result_set_id": scenario_search.get("source_result_set_id"),
        "source_refs": list(scenario_search.get("source_refs") or []),
        "rows": rows,
    }
