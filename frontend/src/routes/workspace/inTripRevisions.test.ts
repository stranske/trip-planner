import { describe, expect, it } from "vitest";

import type { PlannerSessionResponse, SavedScenarioRecord } from "../../api/workspace";
import { describeInTripSubmitOutcome, isPendingInTripRevision } from "./inTripRevisions";

const baseSavedScenario: SavedScenarioRecord = {
  saved_scenario_id: "saved-scenario:kyoto-baseline",
  current_version_id: "saved-scenario:kyoto-baseline-v1",
  tags: ["baseline"],
  versions: [
    {
      version_id: "saved-scenario:kyoto-baseline-v1",
      title: "Kyoto baseline route",
      label: "baseline",
      summary: "Original Kyoto itinerary.",
      tags: [],
      snapshot_refs: {
        itinerary_scenario_id: "scenario:kyoto-1",
      },
    },
  ],
};

function makeInTripSession(
  triggerEventId: string,
  metadata: Record<string, unknown>
): Pick<PlannerSessionResponse, "messages"> {
  return {
    messages: [
      {
        message_id: "planner-msg:in-trip",
        role: "planner",
        content: "Processed in-trip event.",
        created_at: "2026-04-12T10:00:00Z",
        refs: [],
        tool_calls: [],
        structured_blocks: [
          {
            kind: "in_trip_turn",
            title: "In-trip adjustment",
            body: "",
            items: [],
            hidden: false,
            metadata: {
              trigger_event_id: triggerEventId,
              ...metadata,
            },
          },
        ],
      },
    ],
  };
}

describe("isPendingInTripRevision", () => {
  const eligible = new Set(["scenario:kyoto-1", "scenario:kyoto-2"]);

  it("flags scenarios or versions tagged pending-replan", () => {
    const taggedScenario: SavedScenarioRecord = {
      saved_scenario_id: "saved-scenario:in-trip:1",
      current_version_id: "saved-scenario:in-trip:1-v1",
      tags: ["in-trip", "pending-replan"],
      versions: [
        {
          version_id: "saved-scenario:in-trip:1-v1",
          title: "Pending closure revision",
          label: "in_trip_revision",
          summary: "Pending replan.",
          tags: [],
          snapshot_refs: { itinerary_scenario_id: "scenario:kyoto-2" },
        },
      ],
    };
    expect(isPendingInTripRevision(taggedScenario, taggedScenario.versions[0], eligible)).toBe(true);
  });

  it("flags legacy in_trip_revision records without an eligible itinerary scenario id", () => {
    const missingItinerary: SavedScenarioRecord = {
      saved_scenario_id: "saved-scenario:in-trip:legacy",
      current_version_id: "saved-scenario:in-trip:legacy-v1",
      tags: ["in-trip"],
      versions: [
        {
          version_id: "saved-scenario:in-trip:legacy-v1",
          title: "Legacy revision",
          label: "in_trip_revision",
          summary: "No itinerary reference.",
          tags: [],
          snapshot_refs: {},
        },
      ],
    };
    const rejectedItinerary: SavedScenarioRecord = {
      ...missingItinerary,
      versions: [
        {
          ...missingItinerary.versions[0],
          snapshot_refs: { itinerary_scenario_id: "scenario:rejected-route" },
        },
      ],
    };
    expect(isPendingInTripRevision(missingItinerary, missingItinerary.versions[0], eligible)).toBe(
      true
    );
    expect(
      isPendingInTripRevision(rejectedItinerary, rejectedItinerary.versions[0], eligible)
    ).toBe(true);
  });

  it("allows completed in_trip_revision records pointing to an eligible scenario", () => {
    const readyRevision: SavedScenarioRecord = {
      saved_scenario_id: "saved-scenario:in-trip:ready",
      current_version_id: "saved-scenario:in-trip:ready-v1",
      tags: ["in-trip"],
      versions: [
        {
          version_id: "saved-scenario:in-trip:ready-v1",
          title: "Completed rainy-day revision",
          label: "in_trip_revision",
          summary: "Uses alternate indoor route.",
          tags: [],
          snapshot_refs: { itinerary_scenario_id: "scenario:kyoto-2" },
        },
      ],
    };
    expect(isPendingInTripRevision(readyRevision, readyRevision.versions[0], eligible)).toBe(false);
    expect(isPendingInTripRevision(baseSavedScenario, baseSavedScenario.versions[0], eligible)).toBe(
      false
    );
  });
});

describe("describeInTripSubmitOutcome", () => {
  const eligible = new Set(["scenario:kyoto-1", "scenario:kyoto-2"]);

  it("reports no saved revision for a disruptive day-segment delay", () => {
    const session = makeInTripSession("trigger:delay-segment", {
      saved_scenario_id: null,
      replanning_request: { replanning_kind: "ignore" },
      revision_output: { output_kind: "status_note" },
    });

    const notice = describeInTripSubmitOutcome(
      session,
      "trigger:delay-segment",
      [baseSavedScenario],
      [baseSavedScenario],
      eligible
    );

    expect(notice).toMatch(/No saved revision was created/i);
    expect(notice).not.toMatch(/Saved a proposed revision|Use this idea/i);
  });

  it("reports refreshed alternatives without a saved revision for budget drift", () => {
    const session = makeInTripSession("trigger:budget-drift", {
      saved_scenario_id: null,
      replanning_request: { replanning_kind: "rerank" },
      revision_output: { output_kind: "reranked_options" },
    });

    const notice = describeInTripSubmitOutcome(
      session,
      "trigger:budget-drift",
      [baseSavedScenario],
      [baseSavedScenario],
      eligible
    );

    expect(notice).toMatch(/refreshed alternatives/i);
    expect(notice).toMatch(/No saved revision was created/i);
    expect(notice).not.toMatch(/Saved a proposed revision|Use this idea/i);
  });

  it("reports a queued pending revision without prompting Use this idea when itinerary is missing", () => {
    const pendingRevision: SavedScenarioRecord = {
      saved_scenario_id: "saved-scenario:in-trip:closure",
      current_version_id: "saved-scenario:in-trip:closure-v1",
      tags: ["in-trip", "pending-replan"],
      versions: [
        {
          version_id: "saved-scenario:in-trip:closure-v1",
          title: "In-trip revision of Kyoto baseline route",
          label: "in_trip_revision",
          summary: "Pending replan for reported closure: Museum closed.",
          tags: ["pending-replan"],
          snapshot_refs: {},
        },
      ],
    };
    const session = makeInTripSession("trigger:closure", {
      saved_scenario_id: pendingRevision.saved_scenario_id,
      replanning_request: { replanning_kind: "scenario_revision" },
      revision_output: { output_kind: "scenario_revision" },
    });

    const notice = describeInTripSubmitOutcome(
      session,
      "trigger:closure",
      [baseSavedScenario],
      [baseSavedScenario, pendingRevision],
      eligible
    );

    expect(notice).toMatch(/queued a pending revision/i);
    expect(notice).not.toMatch(/Use this idea/i);
  });

  it("prompts Use this idea only when the saved revision references an eligible itinerary", () => {
    const readyRevision: SavedScenarioRecord = {
      saved_scenario_id: "saved-scenario:in-trip:ready",
      current_version_id: "saved-scenario:in-trip:ready-v1",
      tags: ["in-trip"],
      versions: [
        {
          version_id: "saved-scenario:in-trip:ready-v1",
          title: "Revised Kyoto indoor route",
          label: "in_trip_revision",
          summary: "Switched to indoor route.",
          tags: [],
          snapshot_refs: { itinerary_scenario_id: "scenario:kyoto-2" },
        },
      ],
    };
    const session = makeInTripSession("trigger:ready", {
      saved_scenario_id: readyRevision.saved_scenario_id,
      replanning_request: { replanning_kind: "scenario_revision" },
      revision_output: { output_kind: "scenario_revision" },
    });

    const notice = describeInTripSubmitOutcome(
      session,
      "trigger:ready",
      [baseSavedScenario],
      [baseSavedScenario, readyRevision],
      eligible
    );

    expect(notice).toBe(
      "Saved a proposed revision under Saved ideas. Choose Use this idea when you are ready to switch."
    );
  });

  it("reports no saved revision when turn metadata is absent and no new revision was saved", () => {
    const notice = describeInTripSubmitOutcome(
      { messages: [] },
      "trigger:no-metadata",
      [baseSavedScenario],
      [baseSavedScenario],
      eligible
    );

    expect(notice).toMatch(/No saved revision was created/i);
    expect(notice).not.toMatch(/Saved a proposed revision|Use this idea/i);
  });
});
