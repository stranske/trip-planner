import assert from "node:assert/strict";
import test from "node:test";

import {
  describeInTripSubmitOutcome,
  isPendingInTripRevision,
} from "../../frontend/src/routes/workspace/inTripRevisions.ts";

const baseSavedScenario = {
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

function makeInTripSession(triggerEventId, metadata) {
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

test("isPendingInTripRevision blocks pending-replan and missing/ineligible itinerary revisions", () => {
  const eligible = new Set(["scenario:kyoto-1", "scenario:kyoto-2"]);
  const pendingTagged = {
    saved_scenario_id: "saved-scenario:in-trip:closure",
    current_version_id: "saved-scenario:in-trip:closure-v1",
    tags: ["in-trip", "pending-replan"],
    versions: [
      {
        version_id: "saved-scenario:in-trip:closure-v1",
        title: "In-trip revision of Kyoto baseline route",
        label: "in_trip_revision",
        summary: "Pending replan for reported closure: National museum closed.",
        tags: ["pending-replan"],
        snapshot_refs: {},
      },
    ],
  };
  const legacyMissingItinerary = {
    ...pendingTagged,
    saved_scenario_id: "saved-scenario:in-trip:legacy",
    tags: ["in-trip"],
    versions: [{ ...pendingTagged.versions[0], tags: [], snapshot_refs: {} }],
  };
  const readyRevision = {
    ...pendingTagged,
    saved_scenario_id: "saved-scenario:in-trip:ready",
    tags: ["in-trip"],
    versions: [
      {
        ...pendingTagged.versions[0],
        tags: [],
        snapshot_refs: { itinerary_scenario_id: "scenario:kyoto-2" },
      },
    ],
  };

  assert.equal(isPendingInTripRevision(pendingTagged, pendingTagged.versions[0], eligible), true);
  assert.equal(
    isPendingInTripRevision(legacyMissingItinerary, legacyMissingItinerary.versions[0], eligible),
    true
  );
  assert.equal(isPendingInTripRevision(readyRevision, readyRevision.versions[0], eligible), false);
  assert.equal(
    isPendingInTripRevision(baseSavedScenario, baseSavedScenario.versions[0], eligible),
    false
  );
});

test("describeInTripSubmitOutcome does not claim a revision was saved for day-segment delay or budget drift", () => {
  const eligible = new Set(["scenario:kyoto-1", "scenario:kyoto-2"]);

  const delaySession = makeInTripSession("trigger:delay-day-segment", {
    saved_scenario_id: null,
    replanning_request: { replanning_kind: "ignore" },
    revision_output: { output_kind: "status_note" },
  });
  const delayNotice = describeInTripSubmitOutcome(
    delaySession,
    "trigger:delay-day-segment",
    [baseSavedScenario],
    [baseSavedScenario],
    eligible
  );
  assert.match(delayNotice, /No saved revision was created/i);
  assert.doesNotMatch(delayNotice, /Saved a proposed revision|Use this idea/i);

  const budgetSession = makeInTripSession("trigger:budget-drift", {
    saved_scenario_id: null,
    replanning_request: { replanning_kind: "rerank" },
    revision_output: { output_kind: "reranked_options" },
  });
  const budgetNotice = describeInTripSubmitOutcome(
    budgetSession,
    "trigger:budget-drift",
    [baseSavedScenario],
    [baseSavedScenario],
    eligible
  );
  assert.match(budgetNotice, /refreshed alternatives/i);
  assert.match(budgetNotice, /No saved revision was created/i);
  assert.doesNotMatch(budgetNotice, /Saved a proposed revision|Use this idea/i);
});

test("describeInTripSubmitOutcome distinguishes pending revisions from ready-to-activate revisions", () => {
  const eligible = new Set(["scenario:kyoto-1", "scenario:kyoto-2"]);
  const pendingRevision = {
    saved_scenario_id: "saved-scenario:in-trip:closure",
    current_version_id: "saved-scenario:in-trip:closure-v1",
    tags: ["in-trip", "pending-replan"],
    versions: [
      {
        version_id: "saved-scenario:in-trip:closure-v1",
        title: "In-trip revision of Kyoto baseline route",
        label: "in_trip_revision",
        summary: "Pending replan for reported closure.",
        tags: ["pending-replan"],
        snapshot_refs: {},
      },
    ],
  };
  const pendingSession = makeInTripSession("trigger:closure", {
    saved_scenario_id: pendingRevision.saved_scenario_id,
    replanning_request: { replanning_kind: "scenario_revision" },
    revision_output: { output_kind: "scenario_revision" },
  });
  const pendingNotice = describeInTripSubmitOutcome(
    pendingSession,
    "trigger:closure",
    [baseSavedScenario],
    [baseSavedScenario, pendingRevision],
    eligible
  );
  assert.match(pendingNotice, /queued a pending revision/i);
  assert.doesNotMatch(pendingNotice, /Use this idea/i);

  const readyRevision = {
    saved_scenario_id: "saved-scenario:in-trip:ready",
    current_version_id: "saved-scenario:in-trip:ready-v1",
    tags: ["in-trip"],
    versions: [
      {
        version_id: "saved-scenario:in-trip:ready-v1",
        title: "Revised Kyoto indoor route",
        label: "in_trip_revision",
        summary: "Uses alternate indoor route.",
        tags: [],
        snapshot_refs: { itinerary_scenario_id: "scenario:kyoto-2" },
      },
    ],
  };
  const readySession = makeInTripSession("trigger:ready", {
    saved_scenario_id: readyRevision.saved_scenario_id,
    replanning_request: { replanning_kind: "scenario_revision" },
    revision_output: { output_kind: "scenario_revision" },
  });
  const readyNotice = describeInTripSubmitOutcome(
    readySession,
    "trigger:ready",
    [baseSavedScenario],
    [baseSavedScenario, readyRevision],
    eligible
  );
  assert.equal(
    readyNotice,
    "Saved a proposed revision under Saved ideas. Choose Use this idea when you are ready to switch."
  );
});
