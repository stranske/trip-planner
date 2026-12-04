import json
from copy import deepcopy
from pathlib import Path

import pytest

from tests.preferences.fixture_corpus import load_fixture_corpus
from trip_planner.app.services.scenarios import _runtime_leisure_profile
from trip_planner.itinerary import derive_itinerary_objectives
from trip_planner.options import InventoryBundle
from trip_planner.preferences.evidence import PreferenceEvidence
from trip_planner.preferences.models import Anchor
from trip_planner.preferences.resolution import resolve_leisure_profile
from trip_planner.preferences.revealed_preference import (
    REVEALED_PREFERENCE_FALLBACK_SEQUENCE,
    RevealedPreferenceSignal,
    build_lodging_base_reaction_update,
    build_revealed_preference_update,
)
from trip_planner.ranking import LeisureRankingEngine


def test_revealed_preference_update_emits_option_evidence() -> None:
    fixture = next(item for item in load_fixture_corpus() if item.id == "discovery-wanderer")
    signal = RevealedPreferenceSignal(
        signal_id="signal-1",
        trip_stage="inventory_selection",
        reaction_type="selected",
        option_set_id="options-1",
        option_id="option-1",
        option_kind="destination_bundle",
        signal_strength=0.8,
        dimension_biases={
            "structure_vs_elasticity": 0.7,
            "iconic_vs_discovery": 0.8,
        },
        hybrid_biases={"rest": 0.4},
        summary="Traveler chose the loose-structure discovery set over the fixed landmark schedule.",
    )

    update = build_revealed_preference_update(fixture.profile, signal)

    assert update.transient is False
    assert update.blocked_overwrites == []
    assert update.emitted_evidence[0].evidence_type == "option_selection"
    assert update.emitted_evidence[0].sequence == REVEALED_PREFERENCE_FALLBACK_SEQUENCE
    assert set(update.emitted_evidence[0].affected_dimensions) == {
        "structure_vs_elasticity",
        "iconic_vs_discovery",
    }


def test_revealed_preference_guardrail_blocks_overwrite_of_stable_dimension() -> None:
    fixture = next(item for item in load_fixture_corpus() if item.id == "urban-historian")
    profile = deepcopy(fixture.profile)
    profile.tradeoff_dimensions["breadth_vs_depth"].salience = 0.92
    profile.tradeoff_dimensions["breadth_vs_depth"].stability = 0.9

    signal = RevealedPreferenceSignal(
        signal_id="signal-2",
        trip_stage="inventory_selection",
        reaction_type="selected",
        option_set_id="options-2",
        option_id="option-2",
        option_kind="destination_bundle",
        signal_strength=0.9,
        dimension_biases={"breadth_vs_depth": -0.9},
        summary="Traveler clicked a wider multi-city option once.",
    )

    update = build_revealed_preference_update(profile, signal)

    assert update.blocked_overwrites == ["breadth_vs_depth"]
    assert update.emitted_evidence[0].signal_direction == "contradiction"
    assert "anchors" in update.protected_targets or "hard_constraints" in update.protected_targets


def test_revealed_preference_marks_transient_clicks() -> None:
    fixture = next(item for item in load_fixture_corpus() if item.id == "food-splurger")
    signal = RevealedPreferenceSignal(
        signal_id="signal-3",
        trip_stage="inventory_selection",
        reaction_type="ignored",
        option_set_id="options-3",
        option_id="option-3",
        option_kind="lodging",
        signal_strength=0.3,
        dimension_biases={"self_reliance_vs_convenience": 0.4},
        summary="Traveler glanced at a hotel but did not meaningfully engage.",
    )

    update = build_revealed_preference_update(fixture.profile, signal)

    assert update.transient is True
    assert update.emitted_evidence[0].confidence_hint < 0.2
    assert any("transient" in note for note in update.notes)


def test_revealed_preference_protects_all_active_constraint_and_anchor_groups() -> None:
    fixture = next(item for item in load_fixture_corpus() if item.id == "food-splurger")
    profile = deepcopy(fixture.profile)
    profile.hard_constraints.budget_ceiling = 2500.0
    profile.anchors["place_anchors"] = []
    profile.anchors["experience_anchors"] = []
    profile.anchors["calendar_anchors"] = []
    profile.anchors["mode_anchors"] = [
        Anchor(
            type="transport_mode",
            label="Rail-first",
            strength=0.7,
            flexibility=0.35,
            notes="Synthetic non-legacy anchor for regression coverage.",
        )
    ]

    signal = RevealedPreferenceSignal(
        signal_id="signal-4",
        trip_stage="inventory_selection",
        reaction_type="selected",
        option_set_id="options-4",
        option_id="option-4",
        option_kind="activity",
        signal_strength=0.8,
        dimension_biases={"movement_vs_friction": 0.5},
        summary="Traveler picked an activity that should not clear active guardrails.",
    )

    update = build_revealed_preference_update(profile, signal)

    assert "hard_constraints" in update.protected_targets
    assert "anchors" in update.protected_targets


def test_lodging_base_selection_changes_resolved_value_and_route_coherence_score() -> None:
    profile = _runtime_leisure_profile(
        primary_regions=("Kyoto",), duration_days=4, traveler_party_kind=None
    )
    fixture = (
        Path(__file__).resolve().parents[1]
        / "fixtures/itinerary/feasibility/coherent_low_friction_route.json"
    )
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    # A day-trip stop changes route fit while the itinerary keeps one lodging base.
    payload["destinations"].append(
        {
            "destination_id": "dest-nara",
            "place_kind": "city",
            "name": "Nara",
            "geo": {"latitude": 34.69, "longitude": 135.80, "country_code": "JP"},
        }
    )
    bundle = InventoryBundle.from_dict(payload)
    update = build_lodging_base_reaction_update(
        profile,
        signal_id="controlled-choice",
        option_set_id="controlled-options",
        option_id=bundle.bundle_id,
        action_type="accept",
        lodging_base_count=len({option.destination_id for option in bundle.lodging_options}),
    )
    assert update is not None
    before = resolve_leisure_profile(profile, [])
    after = resolve_leisure_profile(profile, update.emitted_evidence)
    dimension = "breadth_vs_depth"
    assert before.profile.tradeoff_dimensions[dimension].value == pytest.approx(-0.2)
    assert after.profile.tradeoff_dimensions[dimension].value == pytest.approx(-0.15008)

    before_objectives = derive_itinerary_objectives(before, trip_id="controlled-trip")
    after_objectives = derive_itinerary_objectives(after, trip_id="controlled-trip")
    assert before_objectives.route_shape == "regional_cluster"
    assert after_objectives.route_shape == "mixed"

    def coherence_impact(resolved, objectives):
        ranking = LeisureRankingEngine().rank_bundles(
            resolved.profile, objectives, [bundle], trip_id="controlled-trip"
        )
        return next(
            contribution.weighted_impact
            for contribution in ranking.results[0].score_breakdown.component_contributions
            if contribution.axis_key == "route_coherence"
        )

    assert coherence_impact(after, after_objectives) - coherence_impact(
        before, before_objectives
    ) == pytest.approx(0.0048)


@pytest.mark.parametrize("duration_days", [4, 5])
@pytest.mark.parametrize(
    ("base_count", "direction", "delta"),
    [(1, "positive", 0.04992), (2, "negative", -0.04992)],
)
def test_lodging_base_evidence_keeps_its_direction_after_duration_change(
    duration_days, base_count, direction, delta
) -> None:
    profile = _runtime_leisure_profile(
        primary_regions=("Kyoto",), duration_days=duration_days, traveler_party_kind=None
    )
    update = build_lodging_base_reaction_update(
        profile,
        signal_id="controlled-choice",
        option_set_id="controlled-options",
        option_id="controlled-route",
        action_type="accept",
        lodging_base_count=base_count,
    )
    assert update is not None
    (evidence,) = update.emitted_evidence
    replayed = PreferenceEvidence.from_dict(evidence.to_dict())
    assert replayed.absolute_dimension_direction
    assert replayed.signal_direction == direction

    dimension = "breadth_vs_depth"
    for days in (duration_days, 9 - duration_days):
        replay_profile = _runtime_leisure_profile(
            primary_regions=("Kyoto",), duration_days=days, traveler_party_kind=None
        )
        before = resolve_leisure_profile(replay_profile, []).profile
        after = resolve_leisure_profile(replay_profile, [replayed]).profile
        assert after.tradeoff_dimensions[dimension].value == pytest.approx(
            before.tradeoff_dimensions[dimension].value + delta
        )


@pytest.mark.parametrize(
    ("action_type", "base_count"), [("reject", 1), ("save_as_fallback", 1), ("accept", 0)]
)
def test_lodging_base_reaction_with_insufficient_evidence(action_type, base_count) -> None:
    profile = _runtime_leisure_profile(
        primary_regions=("Kyoto",), duration_days=4, traveler_party_kind=None
    )
    assert (
        build_lodging_base_reaction_update(
            profile,
            signal_id="weak-choice",
            option_set_id="options",
            option_id="option",
            action_type=action_type,
            lodging_base_count=base_count,
        )
        is None
    )


def test_conflicting_lodging_base_selection_preserves_stable_preferences() -> None:
    profile = _runtime_leisure_profile(
        primary_regions=("Kyoto",), duration_days=4, traveler_party_kind=None
    )
    dimension = profile.tradeoff_dimensions["breadth_vs_depth"]
    dimension.salience = dimension.stability = 0.9
    update = build_lodging_base_reaction_update(
        profile,
        signal_id="conflicting-choice",
        option_set_id="options",
        option_id="option",
        action_type="accept",
        lodging_base_count=1,
    )
    assert update is not None
    assert update.emitted_evidence[0].signal_direction == "contradiction"
    resolved = resolve_leisure_profile(profile, update.emitted_evidence)
    assert resolved.profile.tradeoff_dimensions["breadth_vs_depth"].value == dimension.value
    assert resolved.profile.hard_constraints == profile.hard_constraints
    assert resolved.profile.anchors == profile.anchors
