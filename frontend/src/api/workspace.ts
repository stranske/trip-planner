import { fetchJson } from "../lib/api/client";
import {
  buildProposalEvaluationPayload,
  buildProposalSubmissionPayload,
  type ProposalEvaluationPayload,
  type ProposalSubmissionPayload,
  readPolicyContext,
} from "../lib/proposalSubmission";
import type { PlannerPanelState } from "../../../bundle/planner/orchestration-contracts";

export type { ProposalEvaluationPayload, ProposalSubmissionPayload };

export type TripFrame = {
  start_date: string | null;
  end_date: string | null;
  duration_days: number | null;
  primary_regions: string[];
  traveler_party?: {
    kind: string;
    traveler_count: number;
    notes: string;
  };
};

export type TripRecord = {
  trip: {
    trip_id: string;
    title: string;
    summary: string;
    status: string;
    mode: string;
    trip_frame: TripFrame;
  };
  artifact_refs: {
    saved_scenario_ids: string[];
    scenario_search_id: string | null;
    session_state_id: string | null;
    budget_state_id: string | null;
  };
};

export type PlanningMode = "delegated" | "collaborative" | "revealed-preference" | "in-trip";
export type RouteOptionState = "active" | "baseline" | "fallback" | "rejected" | "needs_research";
export type RouteOptionActionType = "make_baseline" | "keep" | "reject" | "reopen" | "revise";

export type RouteOptionAction = {
  action_type: RouteOptionActionType;
  label: string;
  description: string;
};

export type SessionState = {
  current_saved_scenario_id: string | null;
  updated_at?: string;
  active_budget_plan_id: string | null;
  selected_planning_mode: PlanningMode;
  pending_decisions: Array<{
    decision_id: string;
    title: string;
    prompt: string;
    blocking: boolean;
  }>;
  interaction_state: {
    interaction_style: string;
    initiative_level: string;
    checkpoint_frequency: string;
  };
  recent_option_presentations: Array<{
    presentation_id: string;
    summary: string;
    surfaced_option_ids: string[];
  }>;
};

export type BudgetCategorySummary = {
  category_key: string;
  label: string;
  currency: string;
  planned_amount: number;
  actual_amount: number;
  remaining_amount: number;
  flexibility: string;
};

export type BudgetCategoryAllocation = {
  category_key: string;
  label: string;
  planned_amount: number;
  currency: string;
  flexibility: string;
  notes: string[];
};

export type BudgetScenario = {
  scenario_budget_id: string;
  saved_scenario_id: string | null;
  title: string;
  summary: string;
  tags: string[];
  notes: string[];
  allocations: BudgetCategoryAllocation[];
};

export type BudgetPlan = {
  budget_plan_id: string;
  trip_id: string;
  owner_profile_id: string;
  title: string;
  mode: string;
  created_at: string;
  updated_at: string;
  scenario_budgets: BudgetScenario[];
  current_scenario_budget_id: string | null;
  currency: string;
  schema_version: string;
  tags: string[];
  notes: string[];
};

export type BudgetVersion = {
  version_id: string;
  budget_plan_id: string;
  recorded_at: string;
  summary: string;
};

export type ActualSpendEvent = {
  spend_event_id: string;
  trip_id: string;
  budget_plan_id: string;
  category_key: string;
  amount: number;
  currency: string;
  occurred_at: string;
  source_kind: string;
  source_context: string;
  scenario_budget_id: string | null;
  saved_scenario_id: string | null;
  merchant_name: string;
  source_ref: string | null;
  notes: string[];
};

export type BudgetSummary = {
  currency: string;
  has_budget_plan: boolean;
  current_scenario_budget_id: string | null;
  current_scenario_title: string | null;
  planned_total: number;
  actual_total: number;
  remaining_total: number;
  spend_event_count: number;
  version_count: number;
  suggested_categories: string[];
  category_summaries: BudgetCategorySummary[];
};

export type BudgetWorkspaceState = {
  budget_plan: BudgetPlan | null;
  versions: BudgetVersion[];
  spend_events: ActualSpendEvent[];
  summary: BudgetSummary;
};

export type SavedScenarioRecord = {
  saved_scenario_id: string;
  current_version_id: string;
  versions: Array<{
    version_id: string;
    title: string;
    label: string;
    summary: string;
    snapshot_refs: {
      itinerary_scenario_id?: string;
    };
  }>;
};

export type ScenarioSearchResult = {
  title: string;
  scenarios: Array<{
    scenario_id: string;
    title: string;
    rank: number;
    score: number;
    scenario_summary: {
      headline: string;
      scenario_kind: string;
      recommended_for_selection: boolean;
      total_travel_minutes: number;
      total_transfer_count: number;
      route_sequence: string[];
    };
    unresolved_tradeoffs: Array<{
      tradeoff_id: string;
      summary: string;
      severity: string;
    }>;
  }>;
};

export type ScenarioRanking = {
  ranking_id: string;
  trip_id: string;
  title: string;
  summary: string;
  lead_scenario_id: string | null;
  source_result_set_id?: string | null;
  source_refs: string[];
  rows: Array<{
    scenario_id: string;
    title: string;
    rank: number;
    score: number;
    status: string;
    summary: string;
    scenario_kind: string;
    recommended_for_selection: boolean;
    feasible: boolean;
    route_sequence: string[];
    total_travel_minutes: number;
    total_transfer_count: number;
    estimated_total?: {
      currency: string;
      typical_amount: number | null;
      nightly_typical_amount?: number | null;
    } | null;
    source_result_id?: string | null;
    supporting_option_ids: string[];
    objective_refs: string[];
    unresolved_tradeoffs: Array<{
      tradeoff_id: string;
      summary: string;
      severity: string;
    }>;
  }>;
};

export type ScenarioPolicyViolation = {
  rule_id: string;
  message: string;
  cap_amount: number | null;
  actual_amount: number | null;
  currency: string | null;
};

export type ScenarioPolicyPreview = {
  status: string;
  status_label: string;
  compliant: boolean | null;
  snapshot_available: boolean;
  authoritative: boolean;
  disclaimer: string;
  violations: ScenarioPolicyViolation[];
};

export type RuntimeScenarioComparison = {
  title: string;
  summary: string;
  lead_scenario_id: string | null;
  comparison_axes: Array<{
    key: string;
    label: string;
    direction: "higher_better" | "lower_better";
  }>;
  scenarios: Array<{
    scenario_id: string;
    title: string;
    rank: number;
    status: string;
    state?: RouteOptionState;
    route_option_id?: string;
    purpose?: string;
    confidence?: number;
    unresolved_questions?: string[];
    open_question?: string | null;
    available_actions?: RouteOptionAction[];
    available_action?: RouteOptionAction | null;
    summary: string;
    comparison_note: string;
    option_count: number;
    /** The journey as place names, origin first, when the route was measured (issue 1844). */
    route_stops?: string[];
    route_sequence: string[];
    route_summary: string;
    recommended_for_selection: boolean;
    feasible: boolean;
    /** False when no provider was asked whether seats or rooms exist (issue 1839). */
    availability_checked?: boolean;
    metrics: {
      score: number;
      travel_minutes: number;
      /** Null when nothing counted the connections: shown as "Not measured". */
      transfers: number | null;
      estimated_total: {
        currency: string;
        typical_amount: number | null;
        nightly_typical_amount?: number | null;
      } | null;
    };
    delta: {
      score_delta: number;
      travel_minutes_delta: number;
      transfers_delta: number | null;
      estimated_total_delta: number | null;
    } | null;
    highlights: string[];
    policy_preview?: ScenarioPolicyPreview;
    map_view?: {
      active_scope: "global" | "regional" | "local";
      active_route_option_id: string;
      selected_segment_id: string | null;
      place_markers: Array<{
        id: string;
        source_id: string;
        label: string;
        description?: string;
        source_refs?: string[];
        route_index: number;
        x: number;
        y: number;
      }>;
      rough_route_geometry: Array<{
        id: string;
        from_marker_id: string;
        to_marker_id: string;
        from_stop_id?: string | null;
        to_stop_id?: string | null;
        from_route_index?: number | null;
        to_route_index?: number | null;
        from_label: string;
        to_label: string;
        x1: number;
        y1: number;
        x2: number;
        y2: number;
        warning: string | null;
        duration_minutes?: number | null;
        distance_km?: number | null;
        confidence?: "high" | "medium" | "low" | null;
        provider_distance_available?: boolean;
        distance_verification_state?: "scenario_distance_available" | "duration_estimate_only";
        distance_source?: string | null;
        source_refs?: string[];
        unavailable_reason?: string | null;
      }>;
      confidence: {
        level: "high" | "medium" | "low";
        summary: string;
      };
    };
    map_diagnostics?: {
      provider: {
        kind: string;
        status: string;
        details: string;
      };
      route_state: "ready" | "sparse";
      route_warning: string | null;
      source_result_id: string;
      objective_refs: string[];
    };
  }>;
  source_refs: string[];
};

export type FeasibilitySummary = {
  assessment_count: number;
  recommended_bundle_count: number;
  blocking_bundle_count: number;
  attention_bundle_count: number;
  notes: string[];
  assessments: Array<{
    bundle_id: string;
    bundle_title: string;
    bundle_context: string;
    status: string;
    total_travel_minutes: number;
    total_transfer_count: number;
    friction_penalty_total: number;
  }>;
};

export type PlannerCheckpoint = {
  checkpoint_id: string;
  checkpoint_kind: string;
  turn_index: number;
  message_count: number;
  summary: string;
  source_message_ids: string[];
  created_at: string;
  updated_at: string;
};

export type PlannerMemoryArtifact = {
  memory_artifact_id: string;
  checkpoint_id: string | null;
  artifact_kind: string;
  title: string;
  summary: string;
  detail: string;
  source_message_ids: string[];
  tags: string[];
  created_at: string;
  updated_at: string;
};

export type PlannerMemoryState = {
  current_checkpoint_id: string | null;
  checkpoints: PlannerCheckpoint[];
  artifacts: PlannerMemoryArtifact[];
};

export type PlanningLedgerEntryType =
  | "option_considered"
  | "option_rejected"
  | "decision"
  | "assumption"
  | "open_question"
  | "constraint"
  | "source_reference";

export type PlanningLedgerEntryStatus =
  | "active"
  | "completed"
  | "rejected"
  | "superseded"
  | "deferred";

export type PlanningLedgerEntry = {
  ledger_entry_id: string;
  trip_id: string;
  session_state_id: string;
  item_type: PlanningLedgerEntryType;
  status: PlanningLedgerEntryStatus;
  category: string;
  summary: string;
  detail: string;
  source_message_ids: string[];
  source_refs: string[];
  related_option_id: string | null;
  related_decision_id: string | null;
  supersedes_entry_id: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
};

export type PlanningLedgerState = {
  entries: PlanningLedgerEntry[];
  summary: {
    active_decisions: PlanningLedgerEntry[];
    open_questions: PlanningLedgerEntry[];
    active_options: PlanningLedgerEntry[];
    rejected_options: PlanningLedgerEntry[];
    constraints: PlanningLedgerEntry[];
    assumptions: PlanningLedgerEntry[];
    source_references: PlanningLedgerEntry[];
  };
};

export type NotebookCategory =
  | "route"
  | "lodging"
  | "activities"
  | "budget"
  | "documents"
  | "policy"
  | "other";

export type NotebookStatus = "active" | "completed" | "archived";
export type NotebookPriority = "low" | "normal" | "high";
export type NotebookSource = "user" | "planner";

export type PlanningNotebookItem = {
  notebook_item_id: string;
  trip_id: string;
  session_state_id: string;
  title: string;
  note: string;
  category: NotebookCategory;
  status: NotebookStatus;
  priority: NotebookPriority;
  source: NotebookSource;
  linked_ledger_entry_id: string | null;
  source_message_ids: string[];
  tags: string[];
  metadata: Record<string, unknown>;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
};

export type PlanningNotebookSummary = {
  total_count: number;
  active_count: number;
  completed_count: number;
  active_items: PlanningNotebookItem[];
  completed_items: PlanningNotebookItem[];
  by_category: Record<string, PlanningNotebookItem[]>;
};

export type PlanningNotebookFocus = {
  category: NotebookCategory | null;
  notebook_item_id: string | null;
};

export type PlanningNotebookState = {
  items: PlanningNotebookItem[];
  summary: PlanningNotebookSummary;
  focus: PlanningNotebookFocus;
};

export type ActivityLogEntry = {
  activity_event_id: string;
  occurred_at: string;
  event_kind: string;
  summary: string;
};

export type PlannerToolCallErrorCode = "stale_presentation" | (string & {});

export type PlannerToolCallResponse = {
  tool_name: string;
  status: string;
  summary: string;
  mutates_state: boolean;
  refs: string[];
  output: Record<string, unknown>;
  error_code?: PlannerToolCallErrorCode | null;
};

export type PlannerTurnMetadata = {
  plan_maturity: string;
  task_class: string;
  effort_class?: string;
  base_effort_class?: string;
  selected_planning_mode?: string | null;
  provider_state?: string;
  fallback_reason?: string | null;
  visible_response_blocks: Array<{
    kind: string;
    title: string;
    items: string[];
  }>;
  debug_routing_details: Record<string, unknown>;
};

export type PlannerStructuredBlock = {
  kind: string;
  title: string;
  body: string;
  items: string[];
  metadata: Record<string, unknown>;
  hidden: boolean;
};

export type PlannerMessage = {
  message_id: string;
  role: "user" | "planner" | string;
  content: string;
  created_at: string;
  refs: string[];
  tool_calls: PlannerToolCallResponse[];
  structured_blocks: PlannerStructuredBlock[];
  turn_metadata?: PlannerTurnMetadata | null;
};

export type PlannerSessionResponse = {
  trip_id: string;
  session_state_id: string;
  conversation_id: string;
  resumed_at: string | null;
  session: SessionState;
  planner_panel_state: PlannerPanelState;
  planner_memory: PlannerMemoryState;
  available_tools: Array<{
    tool_name: string;
    description?: string;
    mutates_state?: boolean;
    [key: string]: unknown;
  }>;
  activity_log: ActivityLogEntry[];
  messages: PlannerMessage[];
  /** How the planner answers: "model" (a language model) or "fallback" (offline, rules only). */
  runtime?: { mode: string; summary?: string | null } | null;
};

export type WorkspaceUserSummary = {
  trip_title: string;
  trip_mode: "leisure" | "business";
  mode_label: string;
  status: "ready" | "partial" | "empty";
  headline: string;
  decided: string[];
  uncertain: string[];
};

export type WorkspaceNextStep = {
  title: string;
  summary: string;
  action_label: string | null;
  action_target: string | null;
  blocked: boolean;
};

export type WorkspaceBusinessSummary = {
  approval_status:
    | "not_applicable"
    | "not_ready"
    | "in_review"
    | "approved"
    | "needs_attention";
  headline: string;
  blockers: string[];
};

export type WorkspaceDebugSection = {
  title: string;
  payload: unknown;
};

export type WorkspaceDebugState = {
  sections: Record<string, WorkspaceDebugSection>;
};

export type WorkspacePanelVisibility = {
  show_budget_panel: boolean;
  show_policy_posture: boolean;
  show_proposal_panel: boolean;
  show_approval_readiness_panel: boolean;
};

export type WorkspacePolicyPresentation = {
  active_policy_state: boolean;
  posture_label: string;
  approval_status_label: string;
  next_step_label: string;
  summary: string;
};

export type WorkspaceViewModel = {
  user_summary: WorkspaceUserSummary;
  next_step: WorkspaceNextStep;
  panel_visibility: WorkspacePanelVisibility;
  policy_presentation: WorkspacePolicyPresentation;
  business_summary: WorkspaceBusinessSummary | null;
  debug_state: WorkspaceDebugState;
};

export type WorkspaceData = {
  sample_data?: {
    is_sample: boolean;
    label: string;
    description: string;
  } | null;
  trip_record: TripRecord;
  session: SessionState;
  saved_scenarios: SavedScenarioRecord[];
  scenario_comparison: {
    summary: string;
    outcome: string;
    focus_areas: string[];
  } | null;
  scenario_search: ScenarioSearchResult;
  ranking: ScenarioRanking;
  route_comparison: RuntimeScenarioComparison;
  runtime_scenario_comparison: RuntimeScenarioComparison;
  activity_log: ActivityLogEntry[];
  planner_memory: PlannerMemoryState;
  planning_ledger?: PlanningLedgerState;
  planning_notebook?: PlanningNotebookState;
  planner_panel_state: PlannerPanelState;
  runtime_state: {
    status: "ready" | "partial" | "empty";
    title: string;
    summary: string;
    commerciality_preference?: number;
  };
  feasibility_summary: FeasibilitySummary;
  inventory_summary: {
    bundle_count: number;
    /** Whether a timetabled train was looked for, and what was found (issue: rail wiring). */
    rail_lookup?: { status: string; summary: string } | null;
    bundles: Array<{
      bundle_id: string;
      title: string;
      bundle_context: string;
      summary: string;
      destination_names: string[];
      option_count: number;
      strengths: string[];
      tradeoffs: string[];
    }>;
    notes: string[];
    runtime_state: {
      status: "ready" | "partial" | "empty";
      title: string;
      summary: string;
      commerciality_preference?: number;
    };
  };
  budget_state: BudgetWorkspaceState;
  policy_state?: {
    organization_id?: string;
    sync_status?: string;
    constraint_set?: { policy_id?: string } & Record<string, unknown>;
    freshness?: {
      status?: string;
      captured_at?: string;
      fresh_until?: string | null;
      invalidated_at?: string | null;
      invalidation_reason?: string | null;
    } | null;
  } | null;
  proposal_state: {
    proposal_state_id: string;
    trip_id: string;
    proposal_id: string;
    proposal_version: string;
    scenario_id: string | null;
    execution_id: string | null;
    submission_status: string;
    evaluation_status: string | null;
    proposal: {
      proposal_id: string;
      approval_notes?: string[];
      policy_context?: {
        organization_id?: string;
        policy_id?: string;
        policy_version?: string;
        rules?: {
          budget_rules?: {
            max_trip_total_usd?: number;
            rule_id?: string;
          } & Record<string, unknown>;
        } & Record<string, unknown>;
      } | null;
      comparables?: Array<{
        category: string;
        label: string;
        vendor: string;
        booking_channel: string;
        estimated_cost: {
          currency: string;
          typical_amount: number | null;
        };
        notes: string[];
      }>;
    };
    evaluation: {
      evaluation_result?: {
        evaluation_id: string;
        status: string;
        approval_requirements: Array<{
          role: string;
          reason: string;
          mandatory: boolean;
        }>;
        failure_reasons: Array<{
          code: string;
          message: string;
          severity: string;
          related_category: string;
        }>;
        notes: string[];
        compliance_score: number | null;
      } | null;
    };
    follow_up: {
      status: string;
      path: string;
      title: string;
      summary: string;
      recommended_action?: string;
      recommended_label?: string;
      alternatives?: Array<{
        category: string;
        summary: string;
        rationale: string;
        comparable_ref?: string | null;
      }>;
      guidance?: string[];
      notes?: string[];
      selected_alternative?: {
        category?: string;
        summary?: string;
        rationale?: string;
        comparable_ref?: string | null;
      } | null;
      requested_exception?: {
        exception_type: string;
        reason: string;
        requested_approval_roles: string[];
        notes: string[];
      } | null;
      reoptimization_plan?: ProposalReoptimizationPlan | null;
    } | null;
    summary: {
      submission_status?: string;
      /** blocked_by_policy | failed | not_submitted | an accepted state (PR #1835). */
      submission_outcome?: string;
      /** Rule codes TPP named when it refused the proposal. */
      submission_blocking_codes?: string[];
      submission_summary?: string;
      submission_requires_polling?: boolean;
      evaluation_transport_status?: string;
      evaluation_result_status?: string;
      approval_ready?: boolean;
      has_saved_verdict?: boolean;
      comparable_count?: number;
      highlights?: string[];
      follow_up_status?: string;
      follow_up_title?: string;
      follow_up_summary?: string;
      recheck_required?: boolean;
      recheck_reason?: string;
      historical_evaluation_status?: string | null;
      evaluated_policy_trip_limit?: {
        amount: number;
        rule_id: string;
      } | null;
      /** Public follow-up: carries TPP's own failure message for each rule code. */
      follow_up?: {
        failure_reasons?: Array<{ code: string; message: string; severity?: string }>;
        guidance?: string[];
      };
    };
    policy_recheck?: {
      required: boolean;
      reason: string;
      historical_evaluation_status?: string | null;
      evaluated_policy_trip_limit?: {
        amount: number;
        rule_id: string;
      } | null;
    } | null;
    portal_handoff?: {
      schema_version?: string;
      source_snapshot_hash?: string;
      prepared_at?: string | null;
      status?: "awaiting_evaluation" | "eligible" | "prepared";
      manager_submission_status?: "unknown" | "submitted" | "pending_review" | "decision_recorded";
      manager_decision?: "approved" | "rejected" | "changes_requested" | null;
      manager_decision_at?: string | null;
      receipt_status?: "current" | "unavailable" | "stale" | "not_found" | "unauthorized";
      receipt_observed_at?: string;
      last_manager_submission_status?: string;
      last_manager_decision?: "approved" | "rejected" | "changes_requested" | null;
    } | null;
  } | null;
  view_model: WorkspaceViewModel | null;
};

export type BudgetPlanUpsertPayload = {
  title: string;
  currency: string;
  current_scenario_budget_id?: string | null;
  expected_updated_at?: string | null;
  tags?: string[];
  notes?: string[];
  scenario_budgets: Array<{
    scenario_budget_id?: string | null;
    saved_scenario_id?: string | null;
    title: string;
    summary?: string;
    tags?: string[];
    notes?: string[];
    allocations: Array<{
      category_key: string;
      label: string;
      planned_amount: number;
      currency?: string;
      flexibility?: string;
      notes?: string[];
    }>;
  }>;
  summary?: string;
};

export type ActualSpendEventUpsertPayload = {
  category_key: string;
  amount: number;
  currency?: string | null;
  occurred_at?: string | null;
  source_kind: string;
  source_context: string;
  scenario_budget_id?: string | null;
  saved_scenario_id?: string | null;
  merchant_name?: string;
  source_ref?: string | null;
  notes?: string[];
};

export async function fetchWorkspace(tripId: string): Promise<WorkspaceData> {
  return fetchJson<WorkspaceData>({
    path: `/api/workspace/${tripId}`,
    credentials: "include",
  });
}

export async function fetchPlannerSession(tripId: string): Promise<PlannerSessionResponse> {
  return fetchJson<PlannerSessionResponse>({
    path: `/api/planner/${tripId}/session`,
    credentials: "include",
  });
}

export type PlannerToolCallRequest = {
  tool_name: string;
  arguments?: Record<string, unknown>;
};

export async function submitPlannerTurn(
  tripId: string,
  message: string,
  toolCalls: PlannerToolCallRequest[] = [],
  observedPresentationId?: string | null
): Promise<PlannerSessionResponse> {
  return fetchJson<PlannerSessionResponse>({
    path: `/api/planner/${tripId}/turns`,
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      message,
      tool_calls: toolCalls,
      ...(observedPresentationId ? { observed_presentation_id: observedPresentationId } : {}),
    }),
  });
}

export const IN_TRIP_TRIGGER_KINDS = [
  "closure",
  "delay",
  "fatigue_shift",
  "budget_drift",
  "preference_change",
  "weather",
] as const;

export const IN_TRIP_TRIGGER_SEVERITIES = [
  "informational",
  "advisory",
  "disruptive",
  "critical",
] as const;

export const IN_TRIP_CHANGE_SCOPES = [
  "local_stop",
  "day_segment",
  "full_day",
  "trip_wide",
] as const;

export type InTripTriggerKind = (typeof IN_TRIP_TRIGGER_KINDS)[number];
export type InTripTriggerSeverity = (typeof IN_TRIP_TRIGGER_SEVERITIES)[number];
export type InTripChangeScope = (typeof IN_TRIP_CHANGE_SCOPES)[number];

export type InTripTriggerEventPayload = {
  trigger_event_id: string;
  trip_id: string;
  session_state_id: string;
  trigger_kind: InTripTriggerKind;
  severity: InTripTriggerSeverity;
  change_scope: InTripChangeScope;
  observed_at: string;
  summary: string;
  actor?: string;
  source?: string;
  trigger_codes?: string[];
  affected_option_ids?: string[];
  affected_checkpoint_id?: string | null;
  affected_saved_scenario_id?: string | null;
  metadata?: Record<string, string>;
};

export async function submitInTripPlannerEvent(
  tripId: string,
  event: InTripTriggerEventPayload
): Promise<PlannerSessionResponse> {
  return fetchJson<PlannerSessionResponse>({
    path: `/api/planner/${tripId}/in-trip-events`,
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(event),
  });
}

export type ProposalReoptimizationPlan = {
  source_version?: {
    version_id: string;
    saved_scenario_id?: string;
    trip_id?: string;
    title?: string;
    label?: string;
  };
  proposal_id: string;
  evaluation_id: string;
  reaction_kind: string;
  target_label: string;
  comparison_outcome: string;
  target_title: string;
  candidate_categories: string[];
  ranking_focus_areas?: string[];
  preserved_comparable_refs?: string[];
  preserved_justification_refs?: string[];
  required_approval_roles?: string[];
  failure_codes?: string[];
  notes?: string[];
};

export type ProposalReoptimizePayload = {
  comparable_refs?: Record<string, string[]>;
  justification_refs?: Record<string, string[]>;
};

export async function refreshWorkspaceProposalStatus(tripId: string): Promise<WorkspaceData["proposal_state"]> {
  const response = await fetchJson<WorkspaceProposalApiResponse>({
    path: `/api/workspace/${tripId}/proposal/refresh`,
    method: "POST",
    credentials: "include",
  });
  return response?.proposal_state ?? null;
}

export async function reoptimizeWorkspaceProposal(
  tripId: string,
  body: ProposalReoptimizePayload = {}
): Promise<WorkspaceData["proposal_state"]> {
  const response = await fetchJson<WorkspaceProposalApiResponse>({
    path: `/api/workspace/${tripId}/proposal/reoptimize`,
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      comparable_refs: body.comparable_refs ?? {},
      justification_refs: body.justification_refs ?? {},
    }),
  });
  return response?.proposal_state ?? null;
}

export type WorkspaceProposalApiResponse = {
  proposal_state: WorkspaceData["proposal_state"];
  summary: NonNullable<WorkspaceData["proposal_state"]>["summary"] | Record<string, never>;
};

export type WorkspaceProposalHandoffResponse = {
  action_url: string;
  method: "POST";
  fields: Record<string, string>;
  handoff: NonNullable<WorkspaceData["proposal_state"]>["portal_handoff"];
};

export async function prepareWorkspaceProposalHandoff(
  tripId: string,
  travelerAnswers?: Record<string, string>
): Promise<WorkspaceProposalHandoffResponse> {
  return fetchJson<WorkspaceProposalHandoffResponse>({
    path: `/api/workspace/${encodeURIComponent(tripId)}/proposal/handoff`,
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(travelerAnswers ? { traveler_answers: travelerAnswers } : {}),
  });
}

export async function submitWorkspacePortalHandoff(tripId: string): Promise<WorkspaceProposalApiResponse> {
  return fetchJson<WorkspaceProposalApiResponse>({
    path: `/api/workspace/${encodeURIComponent(tripId)}/proposal/handoff/submit`,
    method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: "{}",
  });
}

export async function refreshWorkspacePortalReceipt(
  tripId: string
): Promise<WorkspaceProposalApiResponse> {
  return fetchJson<WorkspaceProposalApiResponse>({
    path: `/api/workspace/${encodeURIComponent(tripId)}/proposal/handoff/status`,
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  });
}

export async function submitWorkspaceProposal(
  tripId: string,
  payload: ProposalSubmissionPayload
): Promise<WorkspaceData["proposal_state"]> {
  const response = await fetchJson<WorkspaceProposalApiResponse>({
    path: `/api/workspace/${tripId}/proposal`,
    method: "PUT",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
  return response?.proposal_state ?? null;
}

/** Server-owned submission: proposal and TPP envelope are derived on the backend. */
export async function submitWorkspaceProposalViaServer(
  tripId: string,
  scenarioId?: string | null
): Promise<WorkspaceData["proposal_state"]> {
  const response = await fetchJson<WorkspaceProposalApiResponse>({
    path: `/api/workspace/${tripId}/proposal/submit`,
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ scenario_id: scenarioId ?? null }),
  });
  return response?.proposal_state ?? null;
}

export async function submitWorkspaceProposalEvaluation(
  tripId: string,
  payload: ProposalEvaluationPayload
): Promise<WorkspaceData["proposal_state"]> {
  const response = await fetchJson<WorkspaceProposalApiResponse>({
    path: `/api/workspace/${tripId}/proposal/evaluation`,
    method: "PUT",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
  return response?.proposal_state ?? null;
}

async function sleep(ms: number): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, ms));
}

async function pollForExecutionId(
  tripId: string,
  maxAttempts = 5
): Promise<WorkspaceData["proposal_state"]> {
  let proposalState: WorkspaceData["proposal_state"] = null;
  for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
    if (attempt > 0) {
      await sleep(500 * attempt);
    }
    proposalState = await refreshWorkspaceProposalStatus(tripId);
    if (proposalState?.execution_id) {
      return proposalState;
    }
    if (!proposalState?.summary.submission_requires_polling) {
      break;
    }
  }
  return proposalState;
}

export async function submitTripForApproval(
  workspace: WorkspaceData,
  scenarioId?: string | null
): Promise<WorkspaceData["proposal_state"]> {
  const tripId = workspace.trip_record.trip.trip_id;
  let proposalState = await submitWorkspaceProposalViaServer(tripId, scenarioId);
  if (proposalState?.evaluation.evaluation_result) {
    return proposalState;
  }

  let executionId = proposalState?.execution_id ?? null;
  if (!executionId && proposalState?.summary.submission_requires_polling) {
    const polledProposalState = await pollForExecutionId(tripId);
    if (polledProposalState != null) {
      proposalState = polledProposalState;
    }
    executionId = proposalState?.execution_id ?? null;
  }

  if (!executionId) {
    return proposalState;
  }

  const evaluation = buildProposalEvaluationPayload(
    workspace, executionId, proposalState?.scenario_id ?? scenarioId
  );
  const evaluated = await submitWorkspaceProposalEvaluation(tripId, evaluation);
  return evaluated ?? proposalState;
}

export type PrepareApprovalPacketHandlers = {
  focusPlanTab: () => void;
  preloadPlannerSession?: (tripId: string) => Promise<unknown>;
};

/** Fetch this trip's travel policy from TPP and store it on the workspace. */
export async function syncWorkspacePolicy(
  tripId: string
): Promise<WorkspaceData["policy_state"]> {
  const response = await fetchJson<{ policy_state: WorkspaceData["policy_state"] }>({
    path: `/api/workspace/${tripId}/policy/sync`,
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({}),
  });
  return response.policy_state;
}


/** Retry hook used by the service-unavailable policy state. */
export async function retryPolicyServiceCheck(
  tripId: string
): Promise<WorkspaceData["proposal_state"]> {
  return refreshWorkspaceProposalStatus(tripId);
}

/** What a flight search returned. In Duffel test mode no fare is ever included. */
export type FlightSearchResult = {
  status: string;
  summary: string;
  offer_count: number;
  origin_code: string;
  destination_code: string;
  prices_shown: boolean;
};

export async function searchTripFlights(tripId: string): Promise<FlightSearchResult> {
  return fetchJson<FlightSearchResult>({
    path: `/api/workspace/${tripId}/flights/search`,
    method: "POST",
    credentials: "include",
  });
}

export async function answerPlannerDecision(
  tripId: string,
  decisionId: string,
  choice: string
): Promise<WorkspaceData> {
  return fetchJson<WorkspaceData>({
    path: `/api/workspace/${tripId}/planner/decisions/${decisionId}/answer`,
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ choice }),
  });
}

export async function updateWorkspacePlanningMode(
  tripId: string,
  planningMode: PlanningMode
): Promise<WorkspaceData> {
  return fetchJson<WorkspaceData>({
    path: `/api/workspace/${tripId}/planning-mode`,
    method: "PUT",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ planning_mode: planningMode }),
  });
}

export async function setWorkspaceActiveSavedScenario(
  tripId: string,
  savedScenarioId: string
): Promise<WorkspaceData> {
  return fetchJson<WorkspaceData>({
    path: `/api/workspace/${tripId}/active-saved-scenario`,
    method: "PUT",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ saved_scenario_id: savedScenarioId }),
  });
}

export async function createPlanningLedgerEntry(
  tripId: string,
  payload: {
    item_type: PlanningLedgerEntryType;
    status?: PlanningLedgerEntryStatus;
    category?: string;
    summary: string;
    detail?: string;
    source_message_ids?: string[];
    source_refs?: string[];
    related_option_id?: string | null;
    related_decision_id?: string | null;
  }
): Promise<PlanningLedgerEntry> {
  return fetchJson<PlanningLedgerEntry>({
    path: `/api/workspace/${tripId}/planning-ledger`,
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
}

export async function updatePlanningLedgerEntry(
  tripId: string,
  ledgerEntryId: string,
  payload: Partial<Pick<
    PlanningLedgerEntry,
    "status" | "category" | "summary" | "detail" | "source_message_ids" | "source_refs" | "supersedes_entry_id"
  >>
): Promise<PlanningLedgerEntry> {
  return fetchJson<PlanningLedgerEntry>({
    path: `/api/workspace/${tripId}/planning-ledger/${ledgerEntryId}`,
    method: "PATCH",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
}

export async function submitPlannerOptionFeedback(
  tripId: string,
  optionId: string,
  actionType: "accept" | "reject" | "revise" | "save_as_fallback" | "do_more_before_asking_again",
  decisionId: string | null,
  presentationId: string
): Promise<WorkspaceData> {
  return fetchJson<WorkspaceData>({
    path: `/api/workspace/${tripId}/planner/options/${optionId}/feedback`,
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      action_type: actionType,
      decision_id: decisionId,
      presentation_id: presentationId,
    }),
  });
}

export async function submitRouteOptionAction(
  tripId: string,
  optionId: string,
  actionType: RouteOptionActionType
): Promise<WorkspaceData> {
  return fetchJson<WorkspaceData>({
    path: `/api/workspace/${tripId}/route-options/${optionId}/action`,
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      action_type: actionType,
    }),
  });
}

export async function fetchWorkspaceBudget(tripId: string): Promise<BudgetWorkspaceState> {
  return fetchJson<BudgetWorkspaceState>({
    path: `/api/workspace/${tripId}/budget`,
    method: "GET",
    credentials: "include",
  });
}

export async function saveWorkspaceBudget(
  tripId: string,
  payload: BudgetPlanUpsertPayload
): Promise<BudgetWorkspaceState> {
  return fetchJson<BudgetWorkspaceState>({
    path: `/api/workspace/${tripId}/budget`,
    method: "PUT",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
}

export async function recordWorkspaceSpendEvent(
  tripId: string,
  payload: ActualSpendEventUpsertPayload
): Promise<BudgetWorkspaceState> {
  return fetchJson<BudgetWorkspaceState>({
    path: `/api/workspace/${tripId}/budget/spend-events`,
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
}

export async function createNotebookItem(
  tripId: string,
  payload: {
    title: string;
    category: NotebookCategory;
    note?: string;
    priority?: NotebookPriority;
    linked_ledger_entry_id?: string | null;
  }
): Promise<PlanningNotebookItem> {
  return fetchJson<PlanningNotebookItem>({
    path: `/api/workspace/${tripId}/planning-notebook`,
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function updateNotebookItem(
  tripId: string,
  notebookItemId: string,
  payload: Partial<Pick<PlanningNotebookItem, "title" | "note" | "category" | "status" | "priority">>
): Promise<PlanningNotebookItem> {
  return fetchJson<PlanningNotebookItem>({
    path: `/api/workspace/${tripId}/planning-notebook/${notebookItemId}`,
    method: "PATCH",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function deleteNotebookItem(
  tripId: string,
  notebookItemId: string
): Promise<void> {
  await fetchJson<unknown>({
    path: `/api/workspace/${tripId}/planning-notebook/${notebookItemId}`,
    method: "DELETE",
    credentials: "include",
  });
}

export async function setNotebookFocus(
  tripId: string,
  payload: { category?: NotebookCategory | null; notebook_item_id?: string | null }
): Promise<PlanningNotebookFocus> {
  return fetchJson<PlanningNotebookFocus>({
    path: `/api/workspace/${tripId}/planning-notebook/focus`,
    method: "PUT",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export type TransportCategory = "air" | "ground" | "mixed";

export type TripPriceComponent = {
  component: string;
  label: string;
  currency: string;
  /** Null when nobody has priced this component. Never 0 as a stand-in for absent. */
  typical_amount: number | null;
  note: string;
  transport_category?: TransportCategory | null;
  flight_amount?: number | null;
  /** Lowest fare the traveller found for the same journey (flights row). */
  lowest_amount?: number | null;
  lowest_evidence_url?: string | null;
  /** The traveller states they hold fare evidence to give the approver. */
  evidence_attested?: boolean;
  cabin_class?: string | null;
  flight_hours?: number | null;
  /** Link to the fare chosen (Google Flights or the airline), printed as fare evidence. */
  evidence_url?: string | null;
  price_source: { kind: string; attributed_to: string; captured_at: string } | null;
};

export type TripPricesState = {
  components: TripPriceComponent[];
  total: {
    typical_amount: number;
    currency: string;
    price_source: { kind: string; attributed_to: string; captured_at: string };
  } | null;
  priced_component_count: number;
  unpriced_component_count: number;
};

export async function fetchTripPrices(tripId: string): Promise<TripPricesState> {
  return fetchJson<TripPricesState>({
    path: `/api/workspace/${tripId}/prices`,
    credentials: "include",
  });
}

export async function saveTripPrice(
  tripId: string,
  payload: {
    component: string;
    amount: number | null;
    currency?: string;
    note?: string;
    transport_category?: TransportCategory | null;
    flight_amount?: number | null;
    lowest_amount?: number | null;
    lowest_evidence_url?: string | null;
    evidence_attested?: boolean;
    cabin_class?: string | null;
    flight_hours?: number | null;
    evidence_url?: string | null;
  }
): Promise<TripPricesState> {
  return fetchJson<TripPricesState>({
    path: `/api/workspace/${tripId}/prices`,
    method: "PUT",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}
