import type { PlannerSessionResponse, SavedScenarioRecord } from "../../api/workspace";

function readOptionalString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

export function isPendingInTripRevision(
  savedScenario: SavedScenarioRecord | undefined,
  activeVersion: SavedScenarioRecord["versions"][number] | undefined,
  eligibleScenarioIds: ReadonlySet<string>
): boolean {
  const tags = new Set([...(savedScenario?.tags ?? []), ...(activeVersion?.tags ?? [])]);
  if (tags.has("pending-replan")) {
    return true;
  }
  if (activeVersion?.label !== "in_trip_revision") {
    return false;
  }
  const itineraryScenarioId = activeVersion.snapshot_refs?.itinerary_scenario_id?.trim() || null;
  if (!itineraryScenarioId) {
    return true;
  }
  return !eligibleScenarioIds.has(itineraryScenarioId);
}

export function findInTripTurnMetadata(
  plannerSession: Pick<PlannerSessionResponse, "messages">,
  triggerEventId: string
): Record<string, unknown> | null {
  for (let index = plannerSession.messages.length - 1; index >= 0; index -= 1) {
    const message = plannerSession.messages[index];
    for (const block of message.structured_blocks ?? []) {
      if (
        block.kind === "in_trip_turn" &&
        readOptionalString(block.metadata?.trigger_event_id) === triggerEventId
      ) {
        return block.metadata;
      }
    }
  }
  return null;
}

export function describeInTripSubmitOutcome(
  plannerSession: Pick<PlannerSessionResponse, "messages">,
  triggerEventId: string,
  previousSavedScenarios: readonly SavedScenarioRecord[],
  nextSavedScenarios: readonly SavedScenarioRecord[],
  eligibleScenarioIds: ReadonlySet<string>
): string {
  const turnMetadata = findInTripTurnMetadata(plannerSession, triggerEventId);
  let savedScenarioId: string | null = null;
  let replanningKind: string | null = null;
  let outputKind: string | null = null;

  if (turnMetadata !== null) {
    savedScenarioId = readOptionalString(turnMetadata.saved_scenario_id);
    const replanningRequest = turnMetadata.replanning_request;
    if (replanningRequest && typeof replanningRequest === "object") {
      replanningKind = readOptionalString(
        (replanningRequest as Record<string, unknown>).replanning_kind
      );
    }
    const revisionOutput = turnMetadata.revision_output;
    if (revisionOutput && typeof revisionOutput === "object") {
      outputKind = readOptionalString(
        (revisionOutput as Record<string, unknown>).output_kind
      );
    }
  } else {
    const previousIds = new Set(
      previousSavedScenarios.map((scenario) => scenario.saved_scenario_id)
    );
    const createdRevision = nextSavedScenarios.find((scenario) => {
      if (previousIds.has(scenario.saved_scenario_id)) {
        return false;
      }
      const version = scenario.versions.find(
        (item) => item.version_id === scenario.current_version_id
      );
      return version?.label === "in_trip_revision";
    });
    savedScenarioId = createdRevision?.saved_scenario_id ?? null;
  }

  if (savedScenarioId !== null) {
    const savedScenario = nextSavedScenarios.find(
      (scenario) => scenario.saved_scenario_id === savedScenarioId
    );
    const activeVersion = savedScenario?.versions.find(
      (version) => version.version_id === savedScenario.current_version_id
    );
    if (!savedScenario || isPendingInTripRevision(savedScenario, activeVersion, eligibleScenarioIds)) {
      return "Recorded the disruption and queued a pending revision under Saved ideas. It does not include a revised itinerary yet, so your active plan stays unchanged.";
    }
    return "Saved a proposed revision under Saved ideas. Choose Use this idea when you are ready to switch.";
  }

  if (replanningKind === "rerank" || outputKind === "reranked_options") {
    return "Recorded the change and requested refreshed alternatives. No saved revision was created, and your active plan is unchanged.";
  }
  return "Recorded the update in your trip log. No saved revision was created, and your active plan is unchanged.";
}
