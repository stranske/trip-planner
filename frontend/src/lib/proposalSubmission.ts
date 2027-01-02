import type { RuntimeScenarioComparison, WorkspaceData } from "../api/workspace";

export const PROPOSAL_VERSION = "proposal-v3";

export const STALE_SAVED_SCENARIO_ERROR =
  "Your saved route is no longer available. Reselect a route in Compare, then try again.";

type PolicyContext = {
  organizationId: string;
  constraintSetId: string;
};

type ScenarioOption = RuntimeScenarioComparison["scenarios"][number];

export type ProposalSubmissionPayload = {
  proposal: Record<string, unknown>;
  request: Record<string, unknown>;
  proposal_version: string;
  scenario_id: string | null;
};

export type ProposalEvaluationPayload = {
  request: Record<string, unknown>;
  proposal_version: string;
  scenario_id: string | null;
};

function routeComparison(workspace: WorkspaceData): RuntimeScenarioComparison {
  return workspace.route_comparison ?? workspace.runtime_scenario_comparison;
}

export function resolveSubmissionScenarioId(
  workspace: WorkspaceData,
  scenarioId?: string | null
): string | null {
  if (scenarioId) {
    return scenarioId;
  }

  const savedScenarioId = workspace.session.current_saved_scenario_id;
  const savedScenario = savedScenarioId
    ? workspace.saved_scenarios.find((record) => record.saved_scenario_id === savedScenarioId)
    : workspace.saved_scenarios[0];
  if (savedScenarioId && savedScenario == null) {
    throw new Error(STALE_SAVED_SCENARIO_ERROR);
  }
  const activeVersion = savedScenario?.versions.find(
    (version) => version.version_id === savedScenario.current_version_id
  );
  const itineraryScenarioId = activeVersion?.snapshot_refs.itinerary_scenario_id;
  if (itineraryScenarioId) {
    return itineraryScenarioId;
  }

  const comparison = routeComparison(workspace);
  return comparison.lead_scenario_id ?? comparison.scenarios[0]?.scenario_id ?? null;
}

function selectedScenario(
  workspace: WorkspaceData,
  scenarioId: string | null
): ScenarioOption | null {
  const comparison = routeComparison(workspace);
  if (!scenarioId) {
    return comparison.scenarios[0] ?? null;
  }
  return comparison.scenarios.find((scenario) => scenario.scenario_id === scenarioId) ?? null;
}

export function readPolicyContext(workspace: WorkspaceData): PolicyContext | null {
  return (
    policyContextFromPayload(workspace.policy_state) ??
    policyContextFromPayload(workspace.view_model?.debug_state?.sections?.policy_state?.payload)
  );
}

function policyContextFromPayload(policyPayload: unknown): PolicyContext | null {
  if (policyPayload != null && typeof policyPayload === "object") {
    const policy = policyPayload as Record<string, unknown>;
    const organizationId =
      typeof policy.organization_id === "string" ? policy.organization_id : null;
    const constraintSet =
      policy.constraint_set != null && typeof policy.constraint_set === "object"
        ? (policy.constraint_set as Record<string, unknown>)
        : null;
    const constraintSetId =
      constraintSet != null && typeof constraintSet.policy_id === "string"
        ? constraintSet.policy_id
        : null;
    if (organizationId && constraintSetId) {
      return { organizationId, constraintSetId };
    }
  }

  return null;
}

function moneyRange(
  amount: number,
  currency: string
): { currency: string; typical_amount: number; min_amount: number; max_amount: number } {
  return {
    currency,
    typical_amount: amount,
    min_amount: amount,
    max_amount: amount,
  };
}

export function buildProposalSubmissionPayload(
  workspace: WorkspaceData,
  scenarioId?: string | null
): ProposalSubmissionPayload {
  const resolvedId = resolveSubmissionScenarioId(workspace, scenarioId);
  const scenario = selectedScenario(workspace, resolvedId);
  const resolvedScenarioId = scenario?.scenario_id ?? resolvedId;
  const trip = workspace.trip_record.trip;
  const tripId = trip.trip_id;
  const proposalId = `proposal:${tripId}`;
  const policyContext = readPolicyContext(workspace);
  if (policyContext == null) {
    throw new Error("Policy context is not available for this workspace.");
  }
  const { constraintSetId, organizationId } = policyContext;
  const estimatedTotal = scenario?.metrics.estimated_total;
  const currency =
    estimatedTotal?.currency ?? workspace.budget_state.summary.currency ?? "USD";
  // The old fallback chain ended in `?? 0`, so an unpriced trip was submitted to the
  // policy engine as costing nothing — and a $0 trip passes every spend rule there is.
  // A budget cap is not a price either: it is what the traveller is allowed to spend,
  // not what this trip costs. Refuse instead, and let the caller ask for a real figure.
  const typicalAmount = estimatedTotal?.typical_amount;
  if (typicalAmount == null) {
    throw new Error(
      "This trip has no price yet, so it cannot be submitted for approval. Enter the " +
        "amounts you hold on the Budget tab, or connect a pricing source."
    );
  }
  if (!Number.isFinite(typicalAmount)) {
    throw new Error("Proposal cost must be a finite number.");
  }
  const scenarioLabel = scenario?.title ?? trip.title;

  const selectedOption: Record<string, unknown> = {
    category: "itinerary",
    option_id: resolvedScenarioId ?? `option:${tripId}`,
    label: scenarioLabel,
    estimated_cost: moneyRange(typicalAmount, currency),
    justification_refs: scenario?.highlights?.length
      ? scenario.highlights
      : ["workspace-scenario"],
  };

  const proposal = {
    proposal_id: proposalId,
    trip_id: tripId,
    mode: "business",
    traveler_context: {
      employee_type: "employee",
      traveler_experience: "occasional",
      loyalty_programs: [],
      mobility_or_access_needs: [],
    },
    selected_options: [selectedOption],
    cost_summary: {
      currency,
      total_estimated_cost: typicalAmount,
      category_estimates: typicalAmount > 0 ? { itinerary: typicalAmount } : {},
      notes: scenario?.summary ? [scenario.summary] : ["Built from the selected workspace scenario."],
    },
    comparables: [
      {
        category: "itinerary",
        label: scenarioLabel,
        estimated_cost: moneyRange(typicalAmount, currency),
        notes: scenario?.highlights?.length ? scenario.highlights.slice(0, 2) : ["Selected scenario"],
      },
    ],
    approval_notes: ["Submitted from the workspace Policy tab."],
    constraint_set_id: constraintSetId,
  };

  const requestId = `req-submit-${tripId}`;
  const request = {
    operation: "submit_proposal",
    request_id: requestId,
    correlation_id: {
      value: `corr-submit-${tripId}`,
      issued_by: "trip-planner",
    },
    payload: {
      proposal_ref: proposalId,
      submission_mode: "queue",
    },
    transport_pattern: "deferred",
    organization_id: organizationId,
    trip_id: tripId,
    proposal_id: proposalId,
    submitted_at: new Date().toISOString(),
  };

  return {
    proposal,
    request,
    proposal_version: PROPOSAL_VERSION,
    scenario_id: resolvedScenarioId,
  };
}

export function buildProposalEvaluationPayload(
  workspace: WorkspaceData,
  executionId: string,
  scenarioId?: string | null
): ProposalEvaluationPayload {
  const resolvedScenarioId = resolveSubmissionScenarioId(workspace, scenarioId);
  const tripId = workspace.trip_record.trip.trip_id;
  const proposalId = `proposal:${tripId}`;
  const policyContext = readPolicyContext(workspace);
  if (policyContext == null) {
    throw new Error("Policy context is not available for this workspace.");
  }
  const { organizationId } = policyContext;
  const requestId = `req-eval-${tripId}`;

  return {
    request: {
      operation: "fetch_evaluation_result",
      request_id: requestId,
      correlation_id: {
        value: `corr-eval-${tripId}`,
        issued_by: "trip-planner",
      },
      payload: {
        execution_id: executionId,
      },
      transport_pattern: "async",
      organization_id: organizationId,
      trip_id: tripId,
      proposal_id: proposalId,
      submitted_at: new Date().toISOString(),
    },
    proposal_version: PROPOSAL_VERSION,
    scenario_id: resolvedScenarioId,
  };
}
