import { describe, expect, it, vi } from "vitest";

import type { WorkspaceData } from "../api/workspace";
import {
  buildProposalEvaluationPayload,
  buildProposalSubmissionPayload,
  STALE_SAVED_SCENARIO_ERROR,
} from "./proposalSubmission";

function businessWorkspaceWithAmount(
  typicalAmount: number
): WorkspaceData {
  return {
    trip_record: {
      trip: {
        trip_id: "trip-business-tokyo-summit",
        title: "Tokyo client summit",
        summary: "Business trip",
        status: "active",
        mode: "business",
        trip_frame: {
          start_date: "2026-05-02",
          end_date: "2026-05-06",
          duration_days: 5,
          primary_regions: ["Tokyo"],
        },
      },
      artifact_refs: {
        saved_scenario_ids: [],
        scenario_search_id: null,
        session_state_id: null,
        budget_state_id: null,
      },
    },
    session: {
      current_saved_scenario_id: null,
      active_budget_plan_id: null,
      selected_planning_mode: "collaborative",
      pending_decisions: [],
      interaction_state: {
        interaction_style: "collaborative",
        initiative_level: "balanced",
        checkpoint_frequency: "milestone",
      },
      recent_option_presentations: [],
    },
    saved_scenarios: [],
    activity_log: [],
    planner_memory: { current_checkpoint_id: null, checkpoints: [], artifacts: [] },
    budget_state: {
      summary: {
        currency: "USD",
        planned_total: typicalAmount,
      },
    },
    runtime_scenario_comparison: {
      title: "Scenario comparison",
      summary: "One scenario",
      lead_scenario_id: "scenario:tokyo:1",
      comparison_axes: [],
      scenarios: [
        {
          scenario_id: "scenario:tokyo:1",
          title: "Tokyo route",
          rank: 1,
          status: "lead",
          summary: "Primary route",
          comparison_note: "Lead",
          option_count: 1,
          route_sequence: ["tokyo"],
          route_summary: "tokyo",
          recommended_for_selection: true,
          feasible: true,
          metrics: {
            score: 0.9,
            travel_minutes: 120,
            transfers: 1,
            estimated_total: {
              currency: "USD",
              typical_amount: typicalAmount,
            },
          },
          delta: {
            score_delta: 0,
            travel_minutes_delta: 0,
            transfers_delta: 0,
            estimated_total_delta: 0,
          },
          highlights: ["Direct route"],
        },
      ],
      source_refs: [],
    },
    view_model: {
      debug_state: {
        sections: {
          policy_state: {
            title: "Policy state",
            payload: {
              organization_id: "org:test",
              constraint_set: {
                policy_id: "policy:tokyo",
              },
            },
          },
        },
      },
    },
  } as unknown as WorkspaceData;
}

function businessWorkspaceWithSavedRoutes(reverseSavedOrder: boolean): WorkspaceData {
  const workspace = businessWorkspaceWithAmount(100);
  const comparison = workspace.runtime_scenario_comparison;
  const leadRoute = comparison.scenarios[0]!;
  const alternateRoute = {
    ...leadRoute,
    scenario_id: "scenario:tokyo:2",
    title: "Alternate Tokyo route",
    rank: 2,
    metrics: {
      ...leadRoute.metrics,
      estimated_total: { currency: "USD", typical_amount: 200 },
    },
  };
  comparison.scenarios.push(alternateRoute);
  const savedRoutes = reverseSavedOrder ? [alternateRoute, leadRoute] : [leadRoute, alternateRoute];
  workspace.saved_scenarios = savedRoutes.map((route) => ({
    saved_scenario_id: `saved:${route.rank}`,
    current_version_id: `version:${route.rank}`,
    versions: [
      {
        version_id: `version:${route.rank}`,
        title: route.title,
        label: route.title,
        summary: route.summary,
        snapshot_refs: { itinerary_scenario_id: route.scenario_id },
      },
    ],
  }));
  return workspace;
}

describe("proposal payload route selection", () => {
  const reselectionPrompt = STALE_SAVED_SCENARIO_ERROR;

  it("rejects stale saved selection in both record orders before building either payload", () => {
    const errors: string[] = [];

    for (const reverse of [false, true]) {
      for (const build of [
        buildProposalSubmissionPayload,
        (workspace: WorkspaceData) => buildProposalEvaluationPayload(workspace, "exec:test"),
      ]) {
        const workspace = businessWorkspaceWithSavedRoutes(reverse);
        workspace.session.current_saved_scenario_id = "saved:missing";
        const tripRecord = workspace.trip_record;
        const policyState = workspace.policy_state;
        const readTripRecord = vi.fn(() => tripRecord);
        const readPolicyState = vi.fn(() => policyState);
        Object.defineProperty(workspace, "trip_record", { get: readTripRecord });
        Object.defineProperty(workspace, "policy_state", { get: readPolicyState });

        let caught: unknown;
        try {
          build(workspace);
        } catch (error) {
          caught = error;
        }

        expect(caught).toBeInstanceOf(Error);
        const message = (caught as Error).message;
        expect(message).toBe(reselectionPrompt);
        errors.push(message);
        expect(readTripRecord).not.toHaveBeenCalled();
        expect(readPolicyState).not.toHaveBeenCalled();
      }
    }

    expect(new Set(errors)).toEqual(new Set([reselectionPrompt]));
  });

  describe.each([false, true])("with saved record order reversed: %s", (reverse) => {
    const defaultId = reverse ? "scenario:tokyo:2" : "scenario:tokyo:1";
    const defaultPrice = reverse ? 200 : 100;
    it.each([
      ["explicit route", "saved:missing", "scenario:tokyo:2", "scenario:tokyo:2", 200],
      ["valid saved selection", "saved:2", undefined, "scenario:tokyo:2", 200],
      ["no saved selection", null, undefined, defaultId, defaultPrice],
      ["empty saved selection", "", undefined, defaultId, defaultPrice],
    ] satisfies [string, string | null, string | undefined, string, number][])(
      "selects the expected route and price with %s",
      (_name, savedId, explicitId, id, price) => {
        const workspace = businessWorkspaceWithSavedRoutes(reverse);
        workspace.session.current_saved_scenario_id = savedId;
        if (reverse) {
          workspace.runtime_scenario_comparison.scenarios.reverse();
        }

        expect(buildProposalSubmissionPayload(workspace, explicitId)).toMatchObject({
          scenario_id: id,
          proposal: {
            selected_options: [
              { option_id: id, estimated_cost: { currency: "USD", typical_amount: price } },
            ],
            cost_summary: { currency: "USD", total_estimated_cost: price },
          },
        });
        expect(buildProposalEvaluationPayload(workspace, "exec:test", explicitId).scenario_id).toBe(
          id
        );
      }
    );
  });
});

describe("buildProposalSubmissionPayload", () => {
  it("submits and fetches evaluation with public policy context and no debug sections", () => {
    const workspace = businessWorkspaceWithAmount(1250);
    workspace.policy_state = {
      organization_id: "org:public",
      constraint_set: { policy_id: "policy:public" },
    };
    workspace.view_model!.debug_state.sections = {};

    const payload = buildProposalSubmissionPayload(workspace);
    expect(payload.proposal.constraint_set_id).toBe("policy:public");
    expect(payload.request.organization_id).toBe("org:public");
    expect(payload.scenario_id).toBe("scenario:tokyo:1");
    expect(buildProposalEvaluationPayload(workspace, "exec:public").request).toMatchObject({
      organization_id: "org:public",
      payload: { execution_id: "exec:public" },
    });
  });

  it("prefers a complete public context over debug identifiers", () => {
    const workspace = businessWorkspaceWithAmount(1250);
    workspace.policy_state = {
      organization_id: "org:public",
      constraint_set: { policy_id: "policy:public" },
    };
    const payload = buildProposalSubmissionPayload(workspace);
    expect(payload.request.organization_id).toBe("org:public");
    expect(payload.proposal.constraint_set_id).toBe("policy:public");
  });

  it.each([undefined, null, {}, { organization_id: "org:partial" }])(
    "falls back to a complete debug context when public context is %j",
    (policyState) => {
      const workspace = businessWorkspaceWithAmount(1250);
      workspace.policy_state = policyState;
      const payload = buildProposalSubmissionPayload(workspace);
      expect(payload.request.organization_id).toBe("org:test");
      expect(payload.proposal.constraint_set_id).toBe("policy:tokyo");
    }
  );

  it("rejects an incomplete public context when no debug context is available", () => {
    const workspace = businessWorkspaceWithAmount(1250);
    workspace.policy_state = { organization_id: "org:partial" };
    workspace.view_model!.debug_state.sections = {};
    expect(() => buildProposalSubmissionPayload(workspace)).toThrow(
      "Policy context is not available for this workspace."
    );
  });

  it("refuses to submit a trip no source has priced", () => {
    // The old fallback chain ended in `?? 0`, so an unpriced trip reached the policy
    // engine as costing nothing — and a $0 trip satisfies every spend rule there is.
    // A verdict computed against a fabricated cost is worse than no verdict.
    const workspace = businessWorkspaceWithAmount(1250);
    workspace.runtime_scenario_comparison!.scenarios[0]!.metrics.estimated_total = {
      currency: "USD",
      typical_amount: null,
    };
    expect(() => buildProposalSubmissionPayload(workspace)).toThrow(
      /has no price yet/
    );
  });

  it("does not substitute the budget cap for a missing price", () => {
    // A cap is what the traveller may spend, not what this trip costs. Submitting the cap
    // as the cost would make every trip exactly compliant, by construction.
    const workspace = businessWorkspaceWithAmount(1250);
    workspace.budget_state.summary.planned_total = 9999;
    workspace.runtime_scenario_comparison!.scenarios[0]!.metrics.estimated_total = null;
    expect(() => buildProposalSubmissionPayload(workspace)).toThrow(
      /has no price yet/
    );
  });

  it("rejects NaN proposal costs", () => {
    expect(() => buildProposalSubmissionPayload(businessWorkspaceWithAmount(Number.NaN))).toThrow(
      "Proposal cost must be a finite number."
    );
  });

  it("rejects infinite proposal costs", () => {
    expect(() =>
      buildProposalSubmissionPayload(businessWorkspaceWithAmount(Number.POSITIVE_INFINITY))
    ).toThrow("Proposal cost must be a finite number.");
  });
});
