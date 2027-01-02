import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useLoaderData } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as workspaceApi from "../api/workspace";

import { ApiClientError } from "../lib/api/errors";
import {
  answerPlannerDecision,
  createNotebookItem,
  deleteNotebookItem,
  fetchPlannerSession,
  searchTripFlights,
  prepareWorkspaceProposalHandoff,
  submitWorkspacePortalHandoff,
  recordWorkspaceSpendEvent,
  refreshWorkspaceProposalStatus,
  reoptimizeWorkspaceProposal,
  saveWorkspaceBudget,
  setNotebookFocus,
  setWorkspaceActiveSavedScenario,
  submitInTripPlannerEvent,
  submitPlannerTurn,
  submitPlannerOptionFeedback,
  submitRouteOptionAction,
  submitTripForApproval,
  fetchWorkspace,
  syncWorkspacePolicy,
  updateNotebookItem,
  updateWorkspacePlanningMode,
  type PlanningLedgerEntry,
  type PlannerSessionResponse,
  type WorkspaceData,
  type WorkspaceProposalHandoffResponse,
} from "../api/workspace";
import { TestMemoryRouter } from "../test/router";
import type { TripRecord } from "../api/trips";
import { WorkspacePage } from "./WorkspacePage";
import { submitTppPortalHandoff } from "../lib/tppPortalHandoff";

vi.mock("../lib/tppPortalHandoff", () => ({ submitTppPortalHandoff: vi.fn() }));

vi.mock("../api/workspace", async () => {
  const actual = await vi.importActual<typeof import("../api/workspace")>("../api/workspace");
  return {
    ...actual,
    answerPlannerDecision: vi.fn(),
    fetchPlannerSession: vi.fn(),
    prepareWorkspaceProposalHandoff: vi.fn(),
    submitWorkspacePortalHandoff: vi.fn(),
    submitPlannerOptionFeedback: vi.fn(),
    submitRouteOptionAction: vi.fn(),
    submitPlannerTurn: vi.fn(),
    submitInTripPlannerEvent: vi.fn(),
    updateWorkspacePlanningMode: vi.fn(),
    saveWorkspaceBudget: vi.fn(),
    setWorkspaceActiveSavedScenario: vi.fn(),
    recordWorkspaceSpendEvent: vi.fn(),
    refreshWorkspaceProposalStatus: vi.fn(),
    reoptimizeWorkspaceProposal: vi.fn(),
    submitTripForApproval: vi.fn(),
    fetchWorkspace: vi.fn(),
    syncWorkspacePolicy: vi.fn(),
    createNotebookItem: vi.fn(),
    updateNotebookItem: vi.fn(),
    deleteNotebookItem: vi.fn(),
    setNotebookFocus: vi.fn(),
    searchTripFlights: vi.fn(),
  };
});

vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return {
    ...actual,
    useLoaderData: vi.fn(),
  };
});

const mockedUseLoaderData = vi.mocked(useLoaderData);
const mockedAnswerPlannerDecision = vi.mocked(answerPlannerDecision);
const mockedFetchPlannerSession = vi.mocked(fetchPlannerSession);
const mockedPrepareWorkspaceProposalHandoff = vi.mocked(prepareWorkspaceProposalHandoff);
const mockedSubmitTppPortalHandoff = vi.mocked(submitTppPortalHandoff);
const mockedSubmitPlannerOptionFeedback = vi.mocked(submitPlannerOptionFeedback);
const mockedSubmitRouteOptionAction = vi.mocked(submitRouteOptionAction);
const mockedSubmitPlannerTurn = vi.mocked(submitPlannerTurn);
const mockedSubmitInTripPlannerEvent = vi.mocked(submitInTripPlannerEvent);
const mockedUpdateWorkspacePlanningMode = vi.mocked(updateWorkspacePlanningMode);
const mockedSaveWorkspaceBudget = vi.mocked(saveWorkspaceBudget);
const mockedSetWorkspaceActiveSavedScenario = vi.mocked(setWorkspaceActiveSavedScenario);
const mockedRecordWorkspaceSpendEvent = vi.mocked(recordWorkspaceSpendEvent);
const mockedRefreshWorkspaceProposalStatus = vi.mocked(refreshWorkspaceProposalStatus);
const mockedReoptimizeWorkspaceProposal = vi.mocked(reoptimizeWorkspaceProposal);
const mockedSubmitTripForApproval = vi.mocked(submitTripForApproval);
const mockedFetchWorkspace = vi.mocked(fetchWorkspace);
const mockedSyncWorkspacePolicy = vi.mocked(syncWorkspacePolicy);
const mockedCreateNotebookItem = vi.mocked(createNotebookItem);
const mockedUpdateNotebookItem = vi.mocked(updateNotebookItem);
const mockedDeleteNotebookItem = vi.mocked(deleteNotebookItem);
const mockedSetNotebookFocus = vi.mocked(setNotebookFocus);

type WorkspaceTestWindow = Window & {
  __TRIP_PLANNER_WORKSPACE_BREAK__?: boolean;
};
const tripComparisonPayload: TripRecord[] = [
  {
    trip_id: "trip-leisure-kyoto-draft",
    user_id: "user:test",
    title: "Spring Kyoto anniversary draft",
    summary: "Initial leisure trip shell with routing and lodging options.",
    mode: "leisure",
    status: "draft",
    trip_frame: {
      start_date: "2026-04-10",
      end_date: "2026-04-24",
      duration_days: 14,
      primary_regions: ["JP-26", "JP-27"],
      traveler_party: {
        kind: "pair",
        traveler_count: 2,
        notes: "Anniversary planning",
      },
    },
    profile_refs: {
      leisure_profile_id: "profile:kyoto",
      business_profile_id: null,
    },
    artifacts: {
      objective_id: null,
      option_set_ids: [],
      itinerary_state_id: null,
      budget_state_id: null,
      policy_state_id: null,
    },
  },
  {
    trip_id: "trip-business-tokyo-summit",
    user_id: "user:test",
    title: "Tokyo client summit",
    summary: "Business trip with denser approval posture and shorter duration.",
    mode: "business",
    status: "active",
    trip_frame: {
      start_date: "2026-05-02",
      end_date: "2026-05-06",
      duration_days: 5,
      primary_regions: ["Tokyo", "Yokohama"],
      traveler_party: {
        kind: "team",
        traveler_count: 3,
        notes: "Client summit team",
      },
    },
    profile_refs: {
      leisure_profile_id: null,
      business_profile_id: "profile:tokyo-business",
    },
    artifacts: {
      objective_id: null,
      option_set_ids: [],
      itinerary_state_id: null,
      budget_state_id: null,
      policy_state_id: "policy:tokyo",
    },
  },
  {
    trip_id: "trip-leisure-seoul-weekend",
    user_id: "user:test",
    title: "Seoul gallery weekend",
    summary: "Shorter leisure trip with a tighter route envelope.",
    mode: "leisure",
    status: "draft",
    trip_frame: {
      start_date: "2026-06-12",
      end_date: "2026-06-15",
      duration_days: 4,
      primary_regions: ["Seoul"],
      traveler_party: {
        kind: "solo",
        traveler_count: 1,
        notes: "Gallery weekend",
      },
    },
    profile_refs: {
      leisure_profile_id: "profile:seoul",
      business_profile_id: null,
    },
    artifacts: {
      objective_id: null,
      option_set_ids: [],
      itinerary_state_id: null,
      budget_state_id: null,
      policy_state_id: null,
    },
  },
];

const workspacePayload = {
  trip_record: {
    trip: {
      trip_id: "trip-leisure-kyoto-draft",
      title: "Spring Kyoto anniversary draft",
      summary: "Initial leisure trip shell with routing and lodging options.",
      status: "draft",
      mode: "leisure",
      trip_frame: {
        start_date: "2026-04-10",
        end_date: "2026-04-24",
        duration_days: 14,
        primary_regions: ["JP-26", "JP-27"],
      },
    },
    artifact_refs: {
      saved_scenario_ids: ["saved-scenario:kyoto-baseline", "saved-scenario:osaka-fallback"],
      scenario_search_id: "scenario-search:kyoto-spring",
      session_state_id: "session-state:kyoto-spring",
      budget_state_id: null,
    },
  },
  session: {
    current_saved_scenario_id: "saved-scenario:kyoto-baseline",
    active_budget_plan_id: null,
    selected_planning_mode: "collaborative",
    pending_decisions: [
      {
        decision_id: "decision:save-baseline",
        title: "Save baseline scenario",
        prompt: "Should the current Kyoto route become the saved baseline?",
        blocking: true,
      },
    ],
    interaction_state: {
      interaction_style: "collaborative",
      initiative_level: "balanced",
      checkpoint_frequency: "milestone",
    },
    recent_option_presentations: [],
  },
  saved_scenarios: [
    {
      saved_scenario_id: "saved-scenario:kyoto-baseline",
      current_version_id: "saved-scenario:kyoto-baseline-v2",
      versions: [
        {
          version_id: "saved-scenario:kyoto-baseline-v2",
          title: "Kyoto spring preferred refinement",
          label: "preferred",
          summary: "Promoted the Kyoto baseline to the preferred scenario after refinement.",
          snapshot_refs: {
            itinerary_scenario_id: "scenario:trip-leisure-kyoto-draft:1",
          },
        },
      ],
    },
    {
      saved_scenario_id: "saved-scenario:osaka-fallback",
      current_version_id: "saved-scenario:osaka-fallback-v1",
      versions: [
        {
          version_id: "saved-scenario:osaka-fallback-v1",
          title: "Osaka rainy-day fallback",
          label: "fallback",
          summary: "Fallback route retained to preserve lower-friction rainy-day options.",
          snapshot_refs: {
            itinerary_scenario_id: "scenario:trip-leisure-kyoto-draft:2",
          },
        },
      ],
    },
  ],
  scenario_comparison: {
    summary: "Kyoto remains the preferred baseline while Osaka stays as an explicit fallback.",
    outcome: "preferred",
    focus_areas: ["recovery", "route_coherence", "weather_resilience"],
  },
  activity_log: [],
  planner_memory: {
    current_checkpoint_id: "planner-checkpoint:trip-leisure-kyoto-draft:1",
    checkpoints: [
      {
        checkpoint_id: "planner-checkpoint:trip-leisure-kyoto-draft:1",
        checkpoint_kind: "conversation_summary",
        turn_index: 1,
        message_count: 2,
        summary:
          "Turn 1 checkpoint keeps the latest traveler intent and planner guidance available for later resume.",
        source_message_ids: [
          "planner-action:trip-leisure-kyoto-draft:user-1",
          "planner-action:trip-leisure-kyoto-draft:planner-1",
        ],
        created_at: "2026-04-12T06:10:00+00:00",
        updated_at: "2026-04-12T06:10:00+00:00",
      },
    ],
    artifacts: [
      {
        memory_artifact_id: "planner-memory:trip-leisure-kyoto-draft:1",
        checkpoint_id: "planner-checkpoint:trip-leisure-kyoto-draft:1",
        artifact_kind: "conversation_summary",
        title: "Planner checkpoint 1",
        summary:
          "Turn 1 checkpoint keeps the latest traveler intent and planner guidance available for later resume.",
        detail:
          "Traveler focus: Keep the Kyoto baseline but protect recovery time. Planner summary: The planner recommends preserving the Kyoto baseline and revisiting transfers later.",
        source_message_ids: [
          "planner-action:trip-leisure-kyoto-draft:user-1",
          "planner-action:trip-leisure-kyoto-draft:planner-1",
        ],
        tags: ["planner-memory", "user-visible", "checkpoint-summary"],
        created_at: "2026-04-12T06:10:00+00:00",
        updated_at: "2026-04-12T06:10:00+00:00",
      },
    ],
  },
  scenario_search: {
    title: "Kyoto leisure scenario comparison",
    scenarios: [
      {
        scenario_id: "scenario:trip-leisure-kyoto-draft:1",
        title: "Kyoto base with Uji day trip",
        rank: 1,
        score: 0.93,
        scenario_summary: {
          headline: "Balanced Kyoto culture baseline",
          scenario_kind: "primary",
          recommended_for_selection: true,
          total_travel_minutes: 265,
          total_transfer_count: 4,
          route_sequence: ["kyoto", "uji", "kyoto"],
        },
        unresolved_tradeoffs: [],
      },
      {
        scenario_id: "scenario:trip-leisure-kyoto-draft:2",
        title: "Kyoto plus Osaka fallback",
        rank: 2,
        score: 0.88,
        scenario_summary: {
          headline: "Higher-energy fallback with extra transfers",
          scenario_kind: "alternative",
          recommended_for_selection: false,
          total_travel_minutes: 360,
          total_transfer_count: 7,
          route_sequence: ["kyoto", "osaka", "kyoto"],
        },
        unresolved_tradeoffs: [
          {
            tradeoff_id: "tradeoff:osaka-nightlife",
            summary: "Higher transfer load to preserve nightlife breadth.",
            severity: "info",
          },
        ],
      },
    ],
  },
  ranking: {
    ranking_id: "ranking:trip-leisure-kyoto-draft:workspace",
    trip_id: "trip-leisure-kyoto-draft",
    title: "Kyoto leisure scenario comparison",
    summary: "Two ranked scenarios are available for workspace review.",
    lead_scenario_id: "scenario:trip-leisure-kyoto-draft:1",
    source_result_set_id: "ranked-results:kyoto-spring",
    source_refs: ["ranked-results:kyoto-spring"],
    rows: [
      {
        scenario_id: "scenario:trip-leisure-kyoto-draft:1",
        title: "Kyoto base with Uji day trip",
        rank: 1,
        score: 0.93,
        status: "positive",
        summary: "Balanced Kyoto culture baseline",
        scenario_kind: "primary",
        recommended_for_selection: true,
        feasible: true,
        route_sequence: ["kyoto", "uji", "kyoto"],
        total_travel_minutes: 265,
        total_transfer_count: 4,
        estimated_total: {
          currency: "JPY",
          typical_amount: 3400,
        },
        source_result_id: "ranked-result:kyoto-spring:1",
        supporting_option_ids: ["bundle-osaka-gateway"],
        objective_refs: ["objective:kyoto-culture"],
        unresolved_tradeoffs: [],
      },
      {
        scenario_id: "scenario:trip-leisure-kyoto-draft:2",
        title: "Kyoto plus Osaka fallback",
        rank: 2,
        score: 0.88,
        status: "caution",
        summary: "Higher-energy fallback with extra transfers",
        scenario_kind: "alternative",
        recommended_for_selection: false,
        feasible: true,
        route_sequence: ["kyoto", "osaka", "kyoto"],
        total_travel_minutes: 360,
        total_transfer_count: 7,
        estimated_total: {
          currency: "JPY",
          typical_amount: 3250,
        },
        source_result_id: "ranked-result:kyoto-spring:2",
        supporting_option_ids: ["bundle-kyoto-culture-day"],
        objective_refs: ["objective:kyoto-breadth"],
        unresolved_tradeoffs: [
          {
            tradeoff_id: "tradeoff:osaka-nightlife",
            summary: "Higher transfer load to preserve nightlife breadth.",
            severity: "info",
          },
        ],
      },
    ],
  },
  get route_comparison() {
    return this.runtime_scenario_comparison;
  },
  runtime_scenario_comparison: {
    title: "Kyoto leisure scenario comparison",
    summary: "Two runtime scenarios are available for map-backed comparison.",
    lead_scenario_id: "scenario:trip-leisure-kyoto-draft:1",
    comparison_axes: [
      { key: "score", label: "Planner score", direction: "higher_better" },
      { key: "travel_minutes", label: "Travel minutes", direction: "lower_better" },
      { key: "transfers", label: "Transfers", direction: "lower_better" },
    ],
    scenarios: [
      {
        scenario_id: "scenario:trip-leisure-kyoto-draft:1",
        title: "Kyoto base with Uji day trip",
        rank: 1,
        status: "lead",
        summary: "Balanced Kyoto culture baseline",
        comparison_note: "Lead route for the current workspace comparison set.",
        option_count: 2,
        route_sequence: ["kyoto", "uji", "kyoto"],
        route_summary: "kyoto -> uji -> kyoto",
        recommended_for_selection: true,
        feasible: true,
        metrics: {
          score: 0.93,
          travel_minutes: 265,
          transfers: 4,
          estimated_total: {
            currency: "JPY",
            typical_amount: 3400,
          },
        },
        delta: {
          score_delta: 0,
          travel_minutes_delta: 0,
          transfers_delta: 0,
          estimated_total_delta: 0,
        },
        highlights: ["Moderate travel friction with a clear cultural center of gravity."],
      },
      {
        scenario_id: "scenario:trip-leisure-kyoto-draft:2",
        title: "Kyoto plus Osaka fallback",
        rank: 2,
        status: "alternative",
        summary: "Higher-energy fallback with extra transfers",
        comparison_note: "Alternative route preserved for direct scenario comparison.",
        option_count: 2,
        route_sequence: ["kyoto", "osaka", "kyoto"],
        route_summary: "kyoto -> osaka -> kyoto",
        recommended_for_selection: false,
        feasible: true,
        metrics: {
          score: 0.88,
          travel_minutes: 360,
          transfers: 7,
          estimated_total: {
            currency: "JPY",
            typical_amount: 3250,
          },
        },
        delta: {
          score_delta: -0.05,
          travel_minutes_delta: 95,
          transfers_delta: 3,
          estimated_total_delta: -150,
        },
        highlights: ["Higher transfer load to preserve nightlife breadth."],
      },
    ],
    source_refs: ["ranked-results:kyoto-spring"],
  },
  runtime_state: {
    status: "ready",
    title: "Workspace runtime is ready",
    summary: "Inventory, scenario ranking, and comparison surfaces are ready for review.",
  },
  inventory_summary: {
    bundle_count: 2,
    bundles: [
      {
        bundle_id: "bundle-osaka-gateway",
        title: "Osaka arrival buffer",
        bundle_context: "transport_lodging",
        summary: "Front-load the airport arrival and first-night stay into one inspectable bundle.",
        destination_names: ["KIX Airport", "Osaka"],
        option_count: 2,
        strengths: ["Low-friction arrival handoff"],
        tradeoffs: ["Station-area stay is functional rather than atmospheric."],
      },
      {
        bundle_id: "bundle-kyoto-culture-day",
        title: "Kyoto cultural anchor",
        bundle_context: "route_level_activity",
        summary: "Expose the Kyoto cultural day as a normalized mixed inventory bundle.",
        destination_names: ["Osaka", "Kyoto"],
        option_count: 3,
        strengths: ["Preserves activity detail"],
        tradeoffs: ["Requires a base change."],
      },
    ],
    notes: [
      "Bundle summaries are assembled from normalized destination, lodging, transport, and activity records.",
    ],
    runtime_state: {
      status: "ready",
      title: "Runtime inventory is ready",
      summary: "Persisted trip context is rich enough to assemble comparison-ready inventory bundles.",
    },
  },
  feasibility_summary: {
    assessment_count: 2,
    recommended_bundle_count: 1,
    blocking_bundle_count: 0,
    attention_bundle_count: 1,
    notes: ["Route feasibility is available for the current workspace bundle set."],
    assessments: [
      {
        bundle_id: "bundle-osaka-gateway",
        bundle_title: "Osaka arrival buffer",
        bundle_context: "transport_lodging",
        status: "positive",
        total_travel_minutes: 90,
        total_transfer_count: 1,
        friction_penalty_total: 0.4,
      },
      {
        bundle_id: "bundle-kyoto-culture-day",
        bundle_title: "Kyoto cultural anchor",
        bundle_context: "route_level_activity",
        status: "caution",
        total_travel_minutes: 175,
        total_transfer_count: 3,
        friction_penalty_total: 1.2,
      },
    ],
  },
  budget_state: {
    budget_plan: null,
    versions: [],
    spend_events: [],
    summary: {
      currency: "USD",
      has_budget_plan: false,
      current_scenario_budget_id: null,
      current_scenario_title: null,
      planned_total: 0,
      actual_total: 0,
      remaining_total: 0,
      spend_event_count: 0,
      version_count: 0,
      suggested_categories: ["lodging", "food", "activities", "local_mobility"],
      category_summaries: [
        {
          category_key: "lodging",
          label: "Lodging",
          currency: "USD",
          planned_amount: 0,
          actual_amount: 0,
          remaining_amount: 0,
          flexibility: "guardrail",
        },
        {
          category_key: "food",
          label: "Food",
          currency: "USD",
          planned_amount: 0,
          actual_amount: 0,
          remaining_amount: 0,
          flexibility: "flexible",
        },
      ],
    },
  },
  proposal_state: {
    proposal_state_id: "proposal-state:trip-leisure-kyoto-draft",
    trip_id: "trip-leisure-kyoto-draft",
    proposal_id: "proposal:trip-leisure-kyoto-draft",
    proposal_version: "proposal-v3",
    scenario_id: "scenario:trip-leisure-kyoto-draft:1",
    execution_id: "exec-approved-001",
    submission_status: "succeeded",
    evaluation_status: "succeeded",
    proposal: {
      proposal_id: "proposal:trip-leisure-kyoto-draft",
      comparables: [
        {
          category: "lodging",
          label: "Conference Hotel",
          vendor: "Marriott",
          booking_channel: "Navan",
          estimated_cost: {
            currency: "USD",
            typical_amount: 245,
          },
          notes: ["Near the venue."],
        },
      ],
      approval_notes: ["Manager review required."],
    },
    evaluation: {
      evaluation_result: {
        evaluation_id: "eval-approved-001",
        status: "compliant",
        approval_requirements: [
          {
            role: "manager",
            reason: "International travel",
            mandatory: true,
          },
        ],
        failure_reasons: [],
        notes: ["Policy constraints satisfied."],
        compliance_score: 0.98,
      },
    },
    follow_up: {
      status: "resolved",
      path: "approval",
      title: "Approval-ready proposal",
      summary: "Policy evaluation passed. Move the workspace packet into final approval handling.",
      recommended_action: "prepare_approval",
      recommended_label: "Advance to approval",
      alternatives: [],
      guidance: [],
      notes: [],
      selected_alternative: null,
      requested_exception: null,
    },
    summary: {
      submission_status: "succeeded",
      submission_summary: "Proposal submitted to the policy engine.",
      submission_requires_polling: false,
      evaluation_transport_status: "succeeded",
      evaluation_result_status: "compliant",
      approval_ready: true,
      comparable_count: 1,
      highlights: ["Policy constraints satisfied."],
      follow_up_status: "resolved",
      follow_up_title: "Approval-ready proposal",
      follow_up_summary:
        "Policy evaluation passed. Move the workspace packet into final approval handling.",
    },
  },
  planner_panel_state: {
    trip: {
      trip_id: "trip-leisure-kyoto-draft",
      user_id: "user:test",
      mode: "leisure",
      status: "draft",
      trip_frame: {
        start_date: "2026-04-10",
        end_date: "2026-04-24",
        duration_days: 14,
        primary_regions: ["JP-26", "JP-27"],
        traveler_party: {
          kind: "pair",
          traveler_count: 2,
          notes: "Anniversary planning",
        },
      },
      profile_refs: {
        leisure_profile_id: "profile:kyoto",
      },
      title: "Spring Kyoto anniversary draft",
      summary: "Initial leisure trip shell with routing and lodging options.",
    },
    option_set: {
      option_set_id: "option-set:workspace-panel",
      trip_id: "trip-leisure-kyoto-draft",
      purpose: "workspace_review",
      scope: "scenario_selection",
      title: "Kyoto leisure scenario comparison",
      comparison_axes: [
        { key: "score", label: "Planner score", direction: "higher_better" },
        { key: "travel_minutes", label: "Travel minutes", direction: "lower_better" },
      ],
      explanation: ["Workspace panel mirrors the current scenario feed."],
      options: [
        {
          option_id: "scenario:trip-leisure-kyoto-draft:1",
          kind: "scenario",
          label: "Kyoto base with Uji day trip",
          summary: "Balanced Kyoto culture baseline",
          drawbacks: ["Evening variety is lower than the Osaka-heavy fallback."],
          explanation: ["Rank #1 with score 0.93."],
        },
      ],
    },
    proposal: null,
    policy_evaluation: null,
    pending_decisions: [
      {
        decision_id: "decision:save-baseline",
        title: "Save baseline scenario",
        prompt: "Should the current Kyoto route become the saved baseline?",
        choices: ["Keep the current direction.", "Compare another planner-backed option first."],
      },
    ],
    outputs: [
      {
        output_id: "output:workspace-summary",
        title: "Workspace scenario feed",
        body: "Planner-side-panel content is now mounted inside the workspace route.",
        tags: ["workspace", "planner-panel"],
      },
    ],
    planner_behavior: {
      trip_stage: "compare",
      ask_before_next_major_change: true,
      target_research_passes: 3,
      target_options_before_checkpoint: 2,
      surface_options_early: true,
      explanation_density: "standard",
    },
    next_step_actions: [
      {
        action_id: "action:answer-decision",
        action_kind: "answer_decision",
        label: "Answer the current planner decision",
        description: "Resolve the active planner question before the next planning checkpoint.",
        emphasis: "primary",
        target_section: "decisions",
      },
    ],
  },
  view_model: null,
} satisfies WorkspaceData;

const plannerSessionPayload = {
  trip_id: "trip-leisure-kyoto-draft",
  session_state_id: "session:trip-leisure-kyoto-draft",
  conversation_id: "planner-conversation:trip-leisure-kyoto-draft",
  resumed_at: null,
  session: workspacePayload.session,
  planner_panel_state: workspacePayload.planner_panel_state,
  planner_memory: workspacePayload.planner_memory,
  available_tools: [
    {
      tool_name: "read_workspace_state",
      description: "Read the current persisted workspace state.",
      mutates_state: false,
    },
    {
      tool_name: "update_budget_plan",
      description: "Update the persisted workspace budget.",
      mutates_state: true,
    },
  ],
  activity_log: workspacePayload.activity_log,
  messages: [
    {
      message_id: "planner-action:trip-leisure-kyoto-draft:user-1",
      role: "user",
      content: "Can you summarize what I should compare next?",
      created_at: "2026-04-12T06:09:00+00:00",
      refs: ["session:trip-leisure-kyoto-draft"],
      tool_calls: [],
      structured_blocks: [],
    },
    {
      message_id: "planner-action:trip-leisure-kyoto-draft:planner-1",
      role: "planner",
      content: "Compare the Kyoto baseline against the Osaka fallback before locking the plan.",
      created_at: "2026-04-12T06:10:00+00:00",
      refs: ["session:trip-leisure-kyoto-draft", "scenario:trip-leisure-kyoto-draft:1"],
      tool_calls: [],
      structured_blocks: [],
    },
  ],
} satisfies PlannerSessionResponse;

function renderWorkspacePage(reactStrictMode = false) {
  return render(
    <TestMemoryRouter>
      <WorkspacePage />
    </TestMemoryRouter>,
    { reactStrictMode }
  );
}

function deferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

async function selectWorkspaceTab(
  label: "Plan" | "Compare" | "Map" | "Budget" | "Notebook" | "Policy"
) {
  await userEvent.setup().click(await screen.findByRole("tab", { name: label }));
}

function getPlannerHost() {
  const plannerHost = document.querySelector(".planner-panel-host");
  expect(plannerHost).toBeTruthy();
  return plannerHost as HTMLDivElement;
}

const originalMatchMedia = window.matchMedia;

function stubMatchMedia(matches: boolean) {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
}

function workspaceWithUnequalRouteGeometry(): WorkspaceData {
  const scenarios = workspacePayload.runtime_scenario_comparison.scenarios.map((scenario) =>
    scenario.scenario_id === "scenario:trip-leisure-kyoto-draft:1"
      ? {
          ...scenario,
          map_view: {
            active_scope: "global" as const,
            active_route_option_id: "route-option:kyoto-uji",
            selected_segment_id: "route-segment:kyoto-uji",
            place_markers: [
              {
                id: "marker:kyoto-start",
                source_id: "kyoto-start",
                label: "Kyoto",
                description: "Kyoto arrival and hotel base.",
                source_refs: ["ranked-result:kyoto-spring:1"],
                route_index: 0,
                x: 20,
                y: 50,
              },
              {
                id: "marker:uji",
                source_id: "uji",
                label: "Uji",
                description: "Uji tea and river day.",
                source_refs: ["ranked-result:kyoto-spring:1"],
                route_index: 1,
                x: 55,
                y: 45,
              },
              {
                id: "marker:kyoto-return",
                source_id: "kyoto-return",
                label: "Kyoto",
                description: "Return to Kyoto for recovery time.",
                source_refs: ["ranked-result:kyoto-spring:1"],
                route_index: 2,
                x: 78,
                y: 52,
              },
            ],
            rough_route_geometry: [
              {
                id: "route-segment:kyoto-uji",
                from_marker_id: "marker:kyoto-start",
                to_marker_id: "marker:uji",
                from_label: "Kyoto",
                to_label: "Uji",
                x1: 20,
                y1: 50,
                x2: 55,
                y2: 45,
                warning: null,
                duration_minutes: 720,
                distance_km: 56,
                confidence: "high" as const,
                provider_distance_available: true,
                distance_verification_state: "scenario_distance_available" as const,
                distance_source: "fixture",
                source_refs: ["ranked-result:kyoto-spring:1"],
                unavailable_reason: null,
              },
              {
                id: "route-segment:uji-kyoto",
                from_marker_id: "marker:uji",
                to_marker_id: "marker:kyoto-return",
                from_label: "Uji",
                to_label: "Kyoto",
                x1: 55,
                y1: 45,
                x2: 78,
                y2: 52,
                warning: null,
                duration_minutes: 120,
                distance_km: 21,
                confidence: "high" as const,
                provider_distance_available: true,
                distance_verification_state: "scenario_distance_available" as const,
                distance_source: "fixture",
                source_refs: ["ranked-result:kyoto-spring:1"],
                unavailable_reason: null,
              },
            ],
            confidence: {
              level: "high" as const,
              summary: "Fixture route geometry includes unequal per-leg timing.",
            },
          },
        }
      : scenario
  );
  const comparison = {
    ...workspacePayload.runtime_scenario_comparison,
    scenarios,
  };

  return {
    ...workspacePayload,
    route_comparison: comparison,
    runtime_scenario_comparison: comparison,
  };
}

describe("WorkspacePage", () => {
  beforeEach(() => {
    // Defensively clear the deliberate-break fault flag before every test. Even if
    // a prior test somehow leaks it, no later test can render the workspace into
    // the break hook with a stale `true` value.
    delete (window as WorkspaceTestWindow).__TRIP_PLANNER_WORKSPACE_BREAK__;
    mockedFetchPlannerSession.mockResolvedValue(plannerSessionPayload);
    mockedSubmitPlannerTurn.mockResolvedValue(plannerSessionPayload);
    mockedSubmitRouteOptionAction.mockResolvedValue(workspacePayload);
    // A workspace with no policy now syncs one before submitting; these fixtures have
    // none, so the sync is stubbed and returns the same workspace.
    mockedSyncWorkspacePolicy.mockResolvedValue(null);
  });

  afterEach(() => {
    cleanup();
    delete (window as WorkspaceTestWindow).__TRIP_PLANNER_WORKSPACE_BREAK__;
    vi.clearAllMocks();
    vi.unstubAllEnvs();
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      writable: true,
      value: originalMatchMedia,
    });
    mockedAnswerPlannerDecision.mockReset();
    mockedFetchPlannerSession.mockReset();
    mockedSubmitPlannerOptionFeedback.mockReset();
    mockedSyncWorkspacePolicy.mockReset();
    mockedSubmitRouteOptionAction.mockReset();
    mockedSubmitPlannerTurn.mockReset();
    mockedSubmitInTripPlannerEvent.mockReset();
    mockedUpdateWorkspacePlanningMode.mockReset();
    mockedSaveWorkspaceBudget.mockReset();
    mockedRecordWorkspaceSpendEvent.mockReset();
    mockedPrepareWorkspaceProposalHandoff.mockReset();
    mockedSubmitTppPortalHandoff.mockReset();
    mockedRefreshWorkspaceProposalStatus.mockReset();
    mockedReoptimizeWorkspaceProposal.mockReset();
    mockedSubmitTripForApproval.mockReset();
    mockedFetchWorkspace.mockReset();
    mockedCreateNotebookItem.mockReset();
    mockedUpdateNotebookItem.mockReset();
    mockedDeleteNotebookItem.mockReset();
    mockedSetNotebookFocus.mockReset();
    mockedSetWorkspaceActiveSavedScenario.mockReset();
  });

  it("switches the active saved idea", async () => {
    const switchedWorkspace = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        current_saved_scenario_id: "saved-scenario:osaka-fallback",
      },
    };
    mockedSetWorkspaceActiveSavedScenario.mockResolvedValue(switchedWorkspace);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    await userEvent.setup().click(screen.getByText("Planning details"));
    await userEvent.setup().click(
      await screen.findByRole("button", { name: "Use this idea" })
    );
    await waitFor(() => {
      expect(mockedSetWorkspaceActiveSavedScenario).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        "saved-scenario:osaka-fallback"
      );
    });
    const osakaCard = screen
      .getByRole("heading", { name: "Osaka rainy-day fallback" })
      .closest("article");
    expect(osakaCard).toHaveClass("scenario-card-active");
  });

  it("disables Use this idea while the active saved idea is saving", async () => {
    let resolveSwitch!: (workspace: WorkspaceData) => void;
    const switchPromise = new Promise<WorkspaceData>((resolve) => {
      resolveSwitch = resolve;
    });
    mockedSetWorkspaceActiveSavedScenario.mockReturnValue(switchPromise);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    const user = userEvent.setup();
    await user.click(screen.getByText("Planning details"));
    const useButton = await screen.findByRole("button", { name: "Use this idea" });
    await user.click(useButton);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled();
    });
    resolveSwitch({
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        current_saved_scenario_id: "saved-scenario:osaka-fallback",
      },
    });
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Saving…" })).not.toBeInTheDocument();
    });
  });

  it("shows an error when switching the active saved idea fails", async () => {
    mockedSetWorkspaceActiveSavedScenario.mockRejectedValueOnce(
      new Error("That saved idea is not available for this trip.")
    );
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    const user = userEvent.setup();
    await user.click(screen.getByText("Planning details"));
    await user.click(await screen.findByRole("button", { name: "Use this idea" }));
    expect(
      await screen.findByText("That saved idea is not available for this trip.")
    ).toBeInTheDocument();
    const osakaCard = screen
      .getByRole("heading", { name: "Osaka rainy-day fallback" })
      .closest("article");
    expect(osakaCard).not.toHaveClass("scenario-card-active");
  });

  const thirdSavedScenario = {
    saved_scenario_id: "saved-scenario:nara-alt",
    current_version_id: "saved-scenario:nara-alt-v1",
    versions: [
      {
        version_id: "saved-scenario:nara-alt-v1",
        title: "Nara day-trip variant",
        label: "alternate",
        summary: "A lighter cultural day-trip variant retained for comparison.",
        snapshot_refs: {
          itinerary_scenario_id: "scenario:trip-leisure-kyoto-draft:3",
        },
      },
    ],
  };

  function workspaceWithThirdSavedIdea() {
    return {
      ...workspacePayload,
      saved_scenarios: [...workspacePayload.saved_scenarios, thirdSavedScenario],
    };
  }

  it("submits the proposal using the itinerary scenario for the active saved idea", async () => {
    const businessWorkspace = {
      ...workspacePayload,
      trip_record: {
        ...workspacePayload.trip_record,
        trip: { ...workspacePayload.trip_record.trip, mode: "business" },
      },
      proposal_state: null,
    };
    const switchedWorkspace = {
      ...businessWorkspace,
      session: {
        ...businessWorkspace.session,
        current_saved_scenario_id: "saved-scenario:osaka-fallback",
      },
    };
    mockedSetWorkspaceActiveSavedScenario.mockResolvedValue(switchedWorkspace);
    mockedSubmitTripForApproval.mockResolvedValue(workspacePayload.proposal_state);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(businessWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    const user = userEvent.setup();
    await user.click(screen.getByText("Planning details"));
    await user.click(await screen.findByRole("button", { name: "Use this idea" }));
    await waitFor(() => {
      expect(mockedSetWorkspaceActiveSavedScenario).toHaveBeenCalled();
    });
    await selectWorkspaceTab("Policy");
    await user.click(await screen.findByRole("button", { name: "Submit for approval" }));
    await waitFor(() => {
      expect(mockedSubmitTripForApproval).toHaveBeenCalledWith(
        expect.objectContaining({
          session: expect.objectContaining({
            current_saved_scenario_id: "saved-scenario:osaka-fallback",
          }),
        }),
        "scenario:trip-leisure-kyoto-draft:2"
      );
    });
  });

  it("prevents overlapping active saved idea switches so a superseded PUT cannot overwrite persisted session state", async () => {
    // Chosen approach (issue #2198): the workspace client serializes active-saved
    // switches (disabling all non-active cards and returning early while a switch
    // is in flight) so a superseded PUT is never left in flight to commit last.
    const baseWorkspace = workspaceWithThirdSavedIdea();
    let persistedSavedScenarioId = baseWorkspace.session.current_saved_scenario_id;
    const pendingPuts: Array<{
      savedScenarioId: string;
      commitAndResolve: () => void;
    }> = [];

    mockedSetWorkspaceActiveSavedScenario.mockImplementation((_tripId, savedScenarioId) => {
      const request = deferred<WorkspaceData>();
      pendingPuts.push({
        savedScenarioId,
        commitAndResolve: () => {
          // Mirror backend set_workspace_active_saved_scenario unconditionally
          // writing session_record.current_saved_scenario_id when the PUT commits.
          persistedSavedScenarioId = savedScenarioId;
          request.resolve({
            ...baseWorkspace,
            session: {
              ...baseWorkspace.session,
              current_saved_scenario_id: persistedSavedScenarioId,
            },
          });
        },
      });
      return request.promise;
    });

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(baseWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    const user = userEvent.setup();
    await user.click(screen.getByText("Planning details"));

    const useButtons = await screen.findAllByRole("button", { name: "Use this idea" });
    expect(useButtons).toHaveLength(2);

    // Click Osaka first and leave its PUT unresolved.
    await user.click(useButtons[0]);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled();
    });
    // Every other non-active saved idea must also be disabled while a switch is in flight.
    expect(useButtons[1]).toBeDisabled();

    // Attempting to click Nara while Osaka is in flight must not send a second PUT.
    await user.click(useButtons[1]);

    // If a regression allowed a second PUT, resolve newer first and older second
    // to prove persisted session state would diverge from the UI.
    await act(async () => {
      for (let index = pendingPuts.length - 1; index >= 0; index -= 1) {
        pendingPuts[index].commitAndResolve();
      }
    });

    expect(pendingPuts).toHaveLength(1);
    expect(persistedSavedScenarioId).toBe("saved-scenario:osaka-fallback");
    await waitFor(() => {
      expect(
        screen
          .getByRole("heading", { name: "Osaka rainy-day fallback" })
          .closest("article")
      ).toHaveClass("scenario-card-active");
    });

    // Once the first switch settles, clicking Nara succeeds and persisted session
    // state matches the traveller's last clicked saved idea.
    const naraCard = screen
      .getByRole("heading", { name: "Nara day-trip variant" })
      .closest("article");
    expect(naraCard).not.toBeNull();
    const naraUseButton = within(naraCard as HTMLElement).getByRole("button", {
      name: "Use this idea",
    });
    expect(naraUseButton).toBeEnabled();

    await user.click(naraUseButton);
    expect(pendingPuts).toHaveLength(2);
    await act(async () => {
      pendingPuts[1].commitAndResolve();
    });

    expect(persistedSavedScenarioId).toBe("saved-scenario:nara-alt");
    await waitFor(() => {
      expect(naraCard).toHaveClass("scenario-card-active");
    });
    expect(
      screen
        .getByRole("heading", { name: "Osaka rainy-day fallback" })
        .closest("article")
    ).not.toHaveClass("scenario-card-active");
  });

  it("blocks same-tick overlapping active saved idea clicks inside handleUseSavedScenario", async () => {
    const baseWorkspace = workspaceWithThirdSavedIdea();
    let persistedSavedScenarioId = baseWorkspace.session.current_saved_scenario_id;
    const pendingPuts: Array<{
      savedScenarioId: string;
      commitAndResolve: () => void;
    }> = [];

    mockedSetWorkspaceActiveSavedScenario.mockImplementation((_tripId, savedScenarioId) => {
      const request = deferred<WorkspaceData>();
      pendingPuts.push({
        savedScenarioId,
        commitAndResolve: () => {
          persistedSavedScenarioId = savedScenarioId;
          request.resolve({
            ...baseWorkspace,
            session: {
              ...baseWorkspace.session,
              current_saved_scenario_id: persistedSavedScenarioId,
            },
          });
        },
      });
      return request.promise;
    });

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(baseWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    const user = userEvent.setup();
    await user.click(screen.getByText("Planning details"));

    const useButtons = await screen.findAllByRole("button", { name: "Use this idea" });
    expect(useButtons).toHaveLength(2);

    // Fire two clicks synchronously before React re-renders the disabled state;
    // handleUseSavedScenario itself must reject the overlapping second switch.
    act(() => {
      fireEvent.click(useButtons[0]);
      fireEvent.click(useButtons[1]);
    });

    await act(async () => {
      for (let index = pendingPuts.length - 1; index >= 0; index -= 1) {
        pendingPuts[index].commitAndResolve();
      }
    });

    expect(pendingPuts).toHaveLength(1);
    expect(persistedSavedScenarioId).toBe("saved-scenario:osaka-fallback");
    await waitFor(() => {
      expect(
        screen
          .getByRole("heading", { name: "Osaka rainy-day fallback" })
          .closest("article")
      ).toHaveClass("scenario-card-active");
    });
  });

  it("keeps the active saved switch guard across unmount and remount so a pending earlier PUT cannot overwrite a later choice", async () => {
    const baseWorkspace = workspaceWithThirdSavedIdea();
    let persistedSavedScenarioId = baseWorkspace.session.current_saved_scenario_id;
    const pendingPuts: Array<{
      savedScenarioId: string;
      commitAndResolve: () => void;
    }> = [];

    mockedSetWorkspaceActiveSavedScenario.mockImplementation((_tripId, savedScenarioId) => {
      const request = deferred<WorkspaceData>();
      pendingPuts.push({
        savedScenarioId,
        commitAndResolve: () => {
          persistedSavedScenarioId = savedScenarioId;
          request.resolve({
            ...baseWorkspace,
            session: {
              ...baseWorkspace.session,
              current_saved_scenario_id: persistedSavedScenarioId,
            },
          });
        },
      });
      return request.promise;
    });

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(baseWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });
    const firstMount = renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    const user = userEvent.setup();
    await user.click(screen.getByText("Planning details"));

    const firstUseButtons = await screen.findAllByRole("button", { name: "Use this idea" });
    await user.click(firstUseButtons[0]);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled();
    });
    expect(pendingPuts).toHaveLength(1);

    // Leave the workspace before the first PUT settles, then remount with stale loader data.
    firstMount.unmount();

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({ ...baseWorkspace }),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    await user.click(screen.getByText("Planning details"));

    expect(await screen.findByRole("button", { name: "Saving…" })).toBeDisabled();
    const naraCard = screen
      .getByRole("heading", { name: "Nara day-trip variant" })
      .closest("article");
    expect(naraCard).not.toBeNull();
    const naraButtonOnRemount = within(naraCard as HTMLElement).getByRole("button", {
      name: "Use this idea",
    });
    expect(naraButtonOnRemount).toBeDisabled();

    // Neither a user click nor a direct click event may start an overlapping PUT while A is pending.
    await user.click(naraButtonOnRemount);
    fireEvent.click(naraButtonOnRemount);
    expect(pendingPuts).toHaveLength(1);

    // Resolve any pending PUTs newest-first so an overlapping PUT would overwrite persisted state.
    await act(async () => {
      for (let index = pendingPuts.length - 1; index >= 0; index -= 1) {
        pendingPuts[index].commitAndResolve();
      }
    });

    expect(pendingPuts).toHaveLength(1);
    expect(persistedSavedScenarioId).toBe("saved-scenario:osaka-fallback");
    await waitFor(() => {
      expect(
        screen
          .getByRole("heading", { name: "Osaka rainy-day fallback" })
          .closest("article")
      ).toHaveClass("scenario-card-active");
    });

    // Once A has settled, the remounted page allows selecting B and persists B cleanly.
    const enabledNaraButton = within(naraCard as HTMLElement).getByRole("button", {
      name: "Use this idea",
    });
    expect(enabledNaraButton).toBeEnabled();
    await user.click(enabledNaraButton);
    expect(pendingPuts).toHaveLength(2);
    await act(async () => {
      pendingPuts[1].commitAndResolve();
    });

    expect(persistedSavedScenarioId).toBe("saved-scenario:nara-alt");
    await waitFor(() => {
      expect(naraCard).toHaveClass("scenario-card-active");
    });
  });

  it("keeps the active saved switch guard when the workspace prop refreshes for the same trip while a PUT is in flight", async () => {
    const baseWorkspace = workspaceWithThirdSavedIdea();
    let persistedSavedScenarioId = baseWorkspace.session.current_saved_scenario_id;
    const pendingPuts: Array<{
      savedScenarioId: string;
      commitAndResolve: () => void;
    }> = [];

    mockedSetWorkspaceActiveSavedScenario.mockImplementation((_tripId, savedScenarioId) => {
      const request = deferred<WorkspaceData>();
      pendingPuts.push({
        savedScenarioId,
        commitAndResolve: () => {
          persistedSavedScenarioId = savedScenarioId;
          request.resolve({
            ...baseWorkspace,
            session: {
              ...baseWorkspace.session,
              current_saved_scenario_id: persistedSavedScenarioId,
            },
          });
        },
      });
      return request.promise;
    });

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(baseWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });
    const view = renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    const user = userEvent.setup();
    await user.click(screen.getByText("Planning details"));

    const useButtons = await screen.findAllByRole("button", { name: "Use this idea" });
    await user.click(useButtons[0]);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled();
    });

    // Simulate a same-trip loader revalidation delivering a fresh workspace object reference.
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...baseWorkspace,
        session: { ...baseWorkspace.session },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });
    view.rerender(
      <TestMemoryRouter>
        <WorkspacePage />
      </TestMemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled();
    });
    const naraCard = screen
      .getByRole("heading", { name: "Nara day-trip variant" })
      .closest("article");
    expect(naraCard).not.toBeNull();
    const naraButton = within(naraCard as HTMLElement).getByRole("button", {
      name: "Use this idea",
    });
    expect(naraButton).toBeDisabled();
    fireEvent.click(naraButton);
    expect(pendingPuts).toHaveLength(1);

    await act(async () => {
      pendingPuts[0].commitAndResolve();
    });

    expect(persistedSavedScenarioId).toBe("saved-scenario:osaka-fallback");
    await waitFor(() => {
      expect(
        screen
          .getByRole("heading", { name: "Osaka rainy-day fallback" })
          .closest("article")
      ).toHaveClass("scenario-card-active");
    });
  });

  it("clears the active saved switch busy state and surfaces errors after a remount", async () => {
    const baseWorkspace = workspaceWithThirdSavedIdea();
    const switchRequest = deferred<WorkspaceData>();
    mockedSetWorkspaceActiveSavedScenario.mockReturnValueOnce(switchRequest.promise);

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(baseWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });
    const firstMount = renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    const user = userEvent.setup();
    await user.click(screen.getByText("Planning details"));

    const useButtons = await screen.findAllByRole("button", { name: "Use this idea" });
    await user.click(useButtons[0]);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled();
    });

    firstMount.unmount();

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({ ...baseWorkspace }),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    await user.click(screen.getByText("Planning details"));
    expect(await screen.findByRole("button", { name: "Saving…" })).toBeDisabled();

    await act(async () => {
      switchRequest.reject(new Error("Could not switch to Osaka."));
    });

    expect(await screen.findByText("Could not switch to Osaka.")).toBeInTheDocument();
    const reenabledButtons = await screen.findAllByRole("button", { name: "Use this idea" });
    expect(reenabledButtons).toHaveLength(2);
    for (const button of reenabledButtons) {
      expect(button).toBeEnabled();
    }
  });

  it("shows an active-saved error only on the card that failed when multiple exist", async () => {
    mockedSetWorkspaceActiveSavedScenario.mockImplementation((_, savedScenarioId) => {
      if (savedScenarioId === "saved-scenario:osaka-fallback") {
        return Promise.reject(new Error("Could not switch to Osaka."));
      }
      return Promise.resolve({
        ...workspaceWithThirdSavedIdea(),
        session: {
          ...workspaceWithThirdSavedIdea().session,
          current_saved_scenario_id: savedScenarioId,
        },
      });
    });
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspaceWithThirdSavedIdea()),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    const user = userEvent.setup();
    await user.click(screen.getByText("Planning details"));
    const useButtons = await screen.findAllByRole("button", { name: "Use this idea" });
    await user.click(useButtons[0]);
    expect(await screen.findByText("Could not switch to Osaka.")).toBeInTheDocument();
    const osakaCard = screen
      .getByRole("heading", { name: "Osaka rainy-day fallback" })
      .closest("article");
    const naraCard = screen.getByRole("heading", { name: "Nara day-trip variant" }).closest("article");
    expect(osakaCard?.querySelector(".form-error")).toHaveTextContent("Could not switch to Osaka.");
    expect(naraCard?.querySelector(".form-error")).toBeNull();
  });

  it("keeps the chosen saved idea when a slower planner-session fetch resolves afterward", async () => {
    const plannerSession = deferred<PlannerSessionResponse>();
    mockedFetchPlannerSession.mockReturnValue(plannerSession.promise);
    mockedSetWorkspaceActiveSavedScenario.mockResolvedValue({
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        current_saved_scenario_id: "saved-scenario:osaka-fallback",
      },
    });
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    const user = userEvent.setup();
    await user.click(screen.getByText("Planning details"));
    await user.click(await screen.findByRole("button", { name: "Use this idea" }));
    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Osaka rainy-day fallback" }).closest("article")
      ).toHaveClass("scenario-card-active");
    });

    await act(async () => {
      // The fetch started before the switch, so its session still names the old idea.
      plannerSession.resolve(plannerSessionPayload);
    });

    expect(
      await screen.findByText(
        "Compare the Kyoto baseline against the Osaka fallback before locking the plan."
      )
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Osaka rainy-day fallback" }).closest("article")
    ).toHaveClass("scenario-card-active");
    expect(
      screen
        .getByRole("heading", { name: "Kyoto spring preferred refinement" })
        .closest("article")
    ).not.toHaveClass("scenario-card-active");
  });

  it("keeps a notebook item created while Use this idea is in flight", async () => {
    const notebookWorkspace: WorkspaceData = {
      ...workspacePayload,
      planning_notebook: {
        items: [],
        summary: {
          total_count: 0,
          active_count: 0,
          completed_count: 0,
          active_items: [],
          completed_items: [],
          by_category: {},
        },
        focus: { category: null, notebook_item_id: null },
      },
    };
    const newItem = {
      notebook_item_id: "nb-item:during-switch",
      trip_id: "trip-leisure-kyoto-draft",
      session_state_id: "session-state:kyoto-spring",
      title: "Pack a rain jacket for Osaka",
      note: "",
      category: "other" as const,
      status: "active" as const,
      priority: "normal" as const,
      source: "user" as const,
      linked_ledger_entry_id: null,
      source_message_ids: [],
      tags: [],
      metadata: {},
      completed_at: null,
      created_at: "2026-04-12T08:00:00Z",
      updated_at: "2026-04-12T08:00:00Z",
    };
    const switchRequest = deferred<WorkspaceData>();
    mockedSetWorkspaceActiveSavedScenario.mockReturnValue(switchRequest.promise);
    mockedCreateNotebookItem.mockResolvedValue(newItem);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(notebookWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await screen.findByLabelText("Message the planner");
    const user = userEvent.setup();
    await user.click(screen.getByText("Planning details"));
    await user.click(await screen.findByRole("button", { name: "Use this idea" }));
    await waitFor(() => {
      expect(mockedSetWorkspaceActiveSavedScenario).toHaveBeenCalled();
    });

    await selectWorkspaceTab("Notebook");
    await user.type(screen.getByLabelText("Notebook item title"), newItem.title);
    await user.click(screen.getByRole("button", { name: "Add to notebook" }));
    expect(await screen.findByText(newItem.title)).toBeInTheDocument();

    await act(async () => {
      // The switch response was built before the item existed, so its notebook is empty.
      switchRequest.resolve({
        ...notebookWorkspace,
        session: {
          ...notebookWorkspace.session,
          current_saved_scenario_id: "saved-scenario:osaka-fallback",
        },
      });
    });

    await selectWorkspaceTab("Plan");
    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Osaka rainy-day fallback" }).closest("article")
      ).toHaveClass("scenario-card-active");
    });
    await selectWorkspaceTab("Notebook");
    expect(await screen.findByText(newItem.title)).toBeInTheDocument();
  });

  it("states the offline limit beside the planner composer (issue 1845)", async () => {
    const workspace = deferred<WorkspaceData>();
    const trips = deferred<TripRecord[]>();
    const plannerSession = deferred<PlannerSessionResponse>();
    mockedFetchPlannerSession.mockReturnValue(plannerSession.promise);
    mockedUseLoaderData.mockReturnValue({
      workspace: workspace.promise,
      trips: trips.promise,
    });
    renderWorkspacePage();

    expect(
      screen.getByRole("heading", { name: "Opening your trip workspace" })
    ).toBeInTheDocument();

    await act(async () => {
      workspace.resolve(workspacePayload);
      trips.resolve(tripComparisonPayload);
    });

    expect(await screen.findByLabelText("Message the planner")).toBeInTheDocument();
    expect(screen.queryByTestId("planner-offline-note")).not.toBeInTheDocument();

    await act(async () => {
      plannerSession.resolve({
        ...plannerSessionPayload,
        runtime: { mode: "fallback" },
      });
    });

    expect(await screen.findByTestId("planner-offline-note")).toHaveTextContent(
      "The planner is offline"
    );
  });

  it("keeps the offline note hidden when the planner model is available", async () => {
    const workspace = deferred<WorkspaceData>();
    const trips = deferred<TripRecord[]>();
    const plannerSession = deferred<PlannerSessionResponse>();
    mockedFetchPlannerSession.mockReturnValue(plannerSession.promise);
    mockedUseLoaderData.mockReturnValue({
      workspace: workspace.promise,
      trips: trips.promise,
    });
    renderWorkspacePage();

    await act(async () => {
      workspace.resolve(workspacePayload);
      trips.resolve(tripComparisonPayload);
    });

    expect(await screen.findByLabelText("Message the planner")).toBeInTheDocument();

    await act(async () => {
      plannerSession.resolve({
        ...plannerSessionPayload,
        runtime: { mode: "model" },
      });
    });

    expect(screen.queryByTestId("planner-offline-note")).not.toBeInTheDocument();
  });

  it("shows a measured route from where the traveller starts, in place names (issue 1844)", async () => {
    const [first] = workspacePayload.route_comparison.scenarios;
    const measured = {
      ...first,
      title: "Seattle → Chicago, IL",
      route_sequence: ["dest-gateway-chicago-il", "dest-city-chicago-il"],
      route_stops: ["Seattle", "Chicago, IL"],
      route_summary: "Seattle → Chicago, IL",
      map_view: undefined,
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        route_comparison: { ...workspacePayload.route_comparison, scenarios: [measured] },
        runtime_scenario_comparison: {
          ...workspacePayload.runtime_scenario_comparison,
          lead_scenario_id: measured.scenario_id,
          scenarios: [measured],
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();

    await selectWorkspaceTab("Compare");
    // One comparison leads; the detail view sits closed with a single route.
    expect(await screen.findByLabelText("Scenario review board")).toBeInTheDocument();
    expect(screen.getByTestId("compare-detail-disclosure")).not.toHaveAttribute("open");

    const user = userEvent.setup();
    const detailDisclosure = screen.getByTestId("compare-detail-disclosure");
    if (!detailDisclosure.hasAttribute("open")) {
      await user.click(
        screen.getByText("Compare in detail, and keep or reject a route")
      );
    }
    await user.click(screen.getAllByRole("button", { name: "View route" })[0]!);
    expect(screen.getByRole("tab", { name: "Map" })).toHaveAttribute("aria-selected", "true");

    expect(screen.getByTestId("timeline-departure-origin")).toHaveTextContent(
      "Departure from Seattle"
    );
    const timeline = within(screen.getByRole("list", { name: "Trip timeline sequence" }));
    expect(timeline.getByRole("heading", { name: "Chicago, IL gateway" })).toBeInTheDocument();
    expect(timeline.getByRole("heading", { name: "Chicago, IL" })).toBeInTheDocument();
    const text = document.body.textContent ?? "";
    expect(text).not.toMatch(/Dest[- ]Gateway|dest-city|runtime bundle|persisted/i);
    const stops = screen.getAllByText(/^(Seattle|Chicago, IL)$/);
    expect(stops[0]).toHaveTextContent("Seattle");
  });

  it("highlights Denver and Seattle in the day plan when Denver to Seattle is selected in fallback map mode", async () => {
    const [first] = workspacePayload.route_comparison.scenarios;
    const multiStopRouteSequence = [
      "dest-origin-boston",
      "dest-city-chicago",
      "dest-city-denver",
      "dest-city-seattle",
    ];
    const multiStopNames = ["Boston", "Chicago", "Denver", "Seattle"];
    const multiStopScenario = {
      ...first,
      title: "Boston → Chicago → Denver → Seattle",
      route_sequence: multiStopRouteSequence,
      route_stops: multiStopNames,
      route_summary: "Boston → Chicago → Denver → Seattle",
      map_view: {
        active_scope: "regional" as const,
        active_route_option_id: first.scenario_id,
        selected_segment_id: "route-segment:1",
        place_markers: [
          {
            id: "route-stop:1",
            source_id: "dest-origin-boston",
            label: "Boston",
            description: "Where the journey starts.",
            source_refs: ["ranked-result:multi:1"],
            route_index: 0,
            x: 0.12,
            y: 0.34,
          },
          {
            id: "route-stop:2",
            source_id: "dest-city-chicago",
            label: "Chicago",
            description: "Stop 2 of 4.",
            source_refs: ["ranked-result:multi:1"],
            route_index: 1,
            x: 0.3733,
            y: 0.7,
          },
          {
            id: "route-stop:3",
            source_id: "dest-city-denver",
            label: "Denver",
            description: "Stop 3 of 4.",
            source_refs: ["ranked-result:multi:1"],
            route_index: 2,
            x: 0.6267,
            y: 0.34,
          },
          {
            id: "route-stop:4",
            source_id: "dest-city-seattle",
            label: "Seattle",
            description: "Final destination.",
            source_refs: ["ranked-result:multi:1"],
            route_index: 3,
            x: 0.88,
            y: 0.7,
          },
        ],
        rough_route_geometry: [
          {
            id: "route-segment:1",
            from_marker_id: "route-stop:1",
            to_marker_id: "route-stop:2",
            from_stop_id: "dest-origin-boston",
            to_stop_id: "dest-city-chicago",
            from_route_index: 0,
            to_route_index: 1,
            from_label: "Boston",
            to_label: "Chicago",
            x1: 0.12,
            y1: 0.34,
            x2: 0.3733,
            y2: 0.7,
            warning: null,
            duration_minutes: 256,
            distance_km: null,
            confidence: "medium" as const,
            provider_distance_available: false,
            distance_verification_state: "duration_estimate_only" as const,
            distance_source: null,
            source_refs: ["ranked-result:multi:1"],
            unavailable_reason:
              "Provider distance is not available; duration is estimated from ranked scenario timing.",
          },
          {
            id: "route-segment:2",
            from_marker_id: "route-stop:2",
            to_marker_id: "route-stop:3",
            from_stop_id: "dest-city-chicago",
            to_stop_id: "dest-city-denver",
            from_route_index: 1,
            to_route_index: 2,
            from_label: "Chicago",
            to_label: "Denver",
            x1: 0.3733,
            y1: 0.7,
            x2: 0.6267,
            y2: 0.34,
            warning: null,
            duration_minutes: 264,
            distance_km: null,
            confidence: "medium" as const,
            provider_distance_available: false,
            distance_verification_state: "duration_estimate_only" as const,
            distance_source: null,
            source_refs: ["ranked-result:multi:1"],
            unavailable_reason:
              "Provider distance is not available; duration is estimated from ranked scenario timing.",
          },
          {
            id: "route-segment:3",
            from_marker_id: "route-stop:3",
            to_marker_id: "route-stop:4",
            from_stop_id: "dest-city-denver",
            to_stop_id: "dest-city-seattle",
            from_route_index: 2,
            to_route_index: 3,
            from_label: "Denver",
            to_label: "Seattle",
            x1: 0.6267,
            y1: 0.34,
            x2: 0.88,
            y2: 0.7,
            warning: null,
            duration_minutes: 277,
            distance_km: null,
            confidence: "medium" as const,
            provider_distance_available: false,
            distance_verification_state: "duration_estimate_only" as const,
            distance_source: null,
            source_refs: ["ranked-result:multi:1"],
            unavailable_reason:
              "Provider distance is not available; duration is estimated from ranked scenario timing.",
          },
        ],
        confidence: {
          level: "high" as const,
          summary: "This route outline is drawn from ranked scenario data.",
        },
      },
    };

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: {
          ...workspacePayload.trip_record,
          trip: {
            ...workspacePayload.trip_record.trip,
            title: "Chicago / Denver / Seattle",
            trip_frame: {
              ...workspacePayload.trip_record.trip.trip_frame,
              start_date: "2026-10-05",
              end_date: "2026-10-12",
              duration_days: 8,
              primary_regions: ["Chicago", "Denver", "Seattle"],
            },
          },
        },
        scenario_search: {
          ...workspacePayload.scenario_search,
          scenarios: [
            {
              ...workspacePayload.scenario_search.scenarios[0],
              scenario_id: multiStopScenario.scenario_id,
              title: multiStopScenario.title,
              scenario_summary: {
                ...workspacePayload.scenario_search.scenarios[0].scenario_summary,
                route_sequence: multiStopRouteSequence,
              },
            },
          ],
        },
        route_comparison: {
          ...workspacePayload.route_comparison,
          lead_scenario_id: multiStopScenario.scenario_id,
          scenarios: [multiStopScenario],
        },
        runtime_scenario_comparison: {
          ...workspacePayload.runtime_scenario_comparison,
          lead_scenario_id: multiStopScenario.scenario_id,
          scenarios: [multiStopScenario],
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Map");

    expect(await screen.findByText("Route sketch mode")).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Segment" }));
    const segmentSelector = screen.getByLabelText("Local segment selector");
    await user.click(
      within(segmentSelector).getByRole("button", { name: /Denver to Seattle/i })
    );

    expect(screen.getByTestId("timeline-departure-origin")).toHaveTextContent(
      "Departure from Boston"
    );
    const timeline = screen.getByRole("list", { name: "Trip timeline sequence" });
    const timelineItems = within(timeline).getAllByRole("listitem");
    expect(
      timelineItems.map((item) => within(item).getByRole("heading").textContent)
    ).toEqual(["Chicago", "Denver", "Seattle"]);

    const focusedHeadings = timelineItems
      .filter((item) => item.classList.contains("timeline-stop-focused"))
      .map((item) => within(item).getByRole("heading").textContent);
    expect(focusedHeadings).toEqual(["Denver", "Seattle"]);

    const denverItem = timelineItems.find(
      (item) => within(item).getByRole("heading").textContent === "Denver"
    )!;
    const seattleItem = timelineItems.find(
      (item) => within(item).getByRole("heading").textContent === "Seattle"
    )!;
    expect(denverItem).toHaveAttribute("data-stop-id", "dest-city-denver");
    expect(seattleItem).toHaveAttribute("data-stop-id", "dest-city-seattle");
    expect(denverItem).toHaveTextContent("Highlighted for the selected segment-level review.");
    expect(seattleItem).toHaveTextContent("Highlighted for the selected segment-level review.");

    // Also verify fallback map mode when map_view is absent: selecting Denver to Seattle
    // still joins stop identities and highlights Denver and Seattle instead of falling back
    // to index 0/1.
    cleanup();
    const fallbackOnlyScenario = {
      ...multiStopScenario,
      map_view: undefined,
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: {
          ...workspacePayload.trip_record,
          trip: {
            ...workspacePayload.trip_record.trip,
            title: "Chicago / Denver / Seattle",
            trip_frame: {
              ...workspacePayload.trip_record.trip.trip_frame,
              start_date: "2026-10-05",
              end_date: "2026-10-12",
              duration_days: 8,
              primary_regions: ["Chicago", "Denver", "Seattle"],
            },
          },
        },
        scenario_search: {
          ...workspacePayload.scenario_search,
          scenarios: [
            {
              ...workspacePayload.scenario_search.scenarios[0],
              scenario_id: fallbackOnlyScenario.scenario_id,
              title: fallbackOnlyScenario.title,
              scenario_summary: {
                ...workspacePayload.scenario_search.scenarios[0].scenario_summary,
                route_sequence: multiStopRouteSequence,
              },
            },
          ],
        },
        route_comparison: {
          ...workspacePayload.route_comparison,
          lead_scenario_id: fallbackOnlyScenario.scenario_id,
          scenarios: [fallbackOnlyScenario],
        },
        runtime_scenario_comparison: {
          ...workspacePayload.runtime_scenario_comparison,
          lead_scenario_id: fallbackOnlyScenario.scenario_id,
          scenarios: [fallbackOnlyScenario],
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Map");
    expect(await screen.findByText("Route sketch mode")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Segment" }));
    const fallbackSegmentSelector = screen.getByLabelText("Local segment selector");
    await user.click(
      within(fallbackSegmentSelector).getByRole("button", { name: /Denver to Seattle/i })
    );

    const fallbackTimeline = screen.getByRole("list", { name: "Trip timeline sequence" });
    const fallbackFocused = within(fallbackTimeline)
      .getAllByRole("listitem")
      .filter((item) => item.classList.contains("timeline-stop-focused"))
      .map((item) => within(item).getByRole("heading").textContent);
    expect(fallbackFocused).toEqual(["Denver", "Seattle"]);

    // Verify a multi-destination trip without an origin keeps Chicago, Denver, and Seattle
    // and highlights Denver and Seattle when Denver to Seattle is selected in fallback mode.
    cleanup();
    const noOriginRouteSequence = [
      "dest-city-chicago",
      "dest-city-denver",
      "dest-city-seattle",
    ];
    const noOriginNames = ["Chicago", "Denver", "Seattle"];
    const noOriginScenario = {
      ...first,
      title: "Chicago → Denver → Seattle",
      route_sequence: noOriginRouteSequence,
      route_stops: noOriginNames,
      route_summary: "Chicago → Denver → Seattle",
      map_view: undefined,
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: {
          ...workspacePayload.trip_record,
          trip: {
            ...workspacePayload.trip_record.trip,
            title: "Chicago / Denver / Seattle",
            trip_frame: {
              ...workspacePayload.trip_record.trip.trip_frame,
              start_date: "2026-10-05",
              end_date: "2026-10-12",
              duration_days: 8,
              primary_regions: ["Chicago", "Denver", "Seattle"],
            },
          },
        },
        scenario_search: {
          ...workspacePayload.scenario_search,
          scenarios: [
            {
              ...workspacePayload.scenario_search.scenarios[0],
              scenario_id: noOriginScenario.scenario_id,
              title: noOriginScenario.title,
              scenario_summary: {
                ...workspacePayload.scenario_search.scenarios[0].scenario_summary,
                route_sequence: noOriginRouteSequence,
              },
            },
          ],
        },
        route_comparison: {
          ...workspacePayload.route_comparison,
          lead_scenario_id: noOriginScenario.scenario_id,
          scenarios: [noOriginScenario],
        },
        runtime_scenario_comparison: {
          ...workspacePayload.runtime_scenario_comparison,
          lead_scenario_id: noOriginScenario.scenario_id,
          scenarios: [noOriginScenario],
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Map");
    expect(await screen.findByText("Route sketch mode")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Segment" }));
    const noOriginSegmentSelector = screen.getByLabelText("Local segment selector");
    await user.click(
      within(noOriginSegmentSelector).getByRole("button", { name: /Denver to Seattle/i })
    );

    const noOriginTimeline = screen.getByRole("list", { name: "Trip timeline sequence" });
    const noOriginItems = within(noOriginTimeline).getAllByRole("listitem");
    expect(
      noOriginItems.map((item) => within(item).getByRole("heading").textContent)
    ).toEqual(["Chicago", "Denver", "Seattle"]);
    expect(
      noOriginItems
        .filter((item) => item.classList.contains("timeline-stop-focused"))
        .map((item) => within(item).getByRole("heading").textContent)
    ).toEqual(["Denver", "Seattle"]);

    // Verify stop-identity join when a legacy route_sequence is truncated to two stops while
    // map_view.place_markers supplies all four stops: Denver and Seattle still render and focus.
    cleanup();
    const truncatedSequenceScenario = {
      ...multiStopScenario,
      route_sequence: ["dest-gateway-chicago", "dest-city-chicago"],
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: {
          ...workspacePayload.trip_record,
          trip: {
            ...workspacePayload.trip_record.trip,
            title: "Chicago / Denver / Seattle",
            trip_frame: {
              ...workspacePayload.trip_record.trip.trip_frame,
              start_date: "2026-10-05",
              end_date: "2026-10-12",
              duration_days: 8,
              primary_regions: ["Chicago", "Denver", "Seattle"],
            },
          },
        },
        scenario_search: {
          ...workspacePayload.scenario_search,
          scenarios: [
            {
              ...workspacePayload.scenario_search.scenarios[0],
              scenario_id: truncatedSequenceScenario.scenario_id,
              title: truncatedSequenceScenario.title,
              scenario_summary: {
                ...workspacePayload.scenario_search.scenarios[0].scenario_summary,
                route_sequence: truncatedSequenceScenario.route_sequence,
              },
            },
          ],
        },
        route_comparison: {
          ...workspacePayload.route_comparison,
          lead_scenario_id: truncatedSequenceScenario.scenario_id,
          scenarios: [truncatedSequenceScenario],
        },
        runtime_scenario_comparison: {
          ...workspacePayload.runtime_scenario_comparison,
          lead_scenario_id: truncatedSequenceScenario.scenario_id,
          scenarios: [truncatedSequenceScenario],
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Map");
    expect(await screen.findByText("Route sketch mode")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Segment" }));
    const joinedSegmentSelector = screen.getByLabelText("Local segment selector");
    await user.click(
      within(joinedSegmentSelector).getByRole("button", { name: /Denver to Seattle/i })
    );

    expect(screen.getByTestId("timeline-departure-origin")).toHaveTextContent(
      "Departure from Boston"
    );
    const joinedTimeline = screen.getByRole("list", { name: "Trip timeline sequence" });
    const joinedItems = within(joinedTimeline).getAllByRole("listitem");
    expect(joinedItems.map((item) => item.getAttribute("data-stop-id"))).toEqual([
      "dest-city-chicago",
      "dest-city-denver",
      "dest-city-seattle",
    ]);
    expect(
      joinedItems
        .filter((item) => item.classList.contains("timeline-stop-focused"))
        .map((item) => within(item).getByRole("heading").textContent)
    ).toEqual(["Denver", "Seattle"]);
  });

  it("renders the separate departure label when route_sequence starts with an explicit dest-origin stop", async () => {
    const [first] = workspacePayload.route_comparison.scenarios;
    const multiStopRouteSequence = [
      "dest-origin-boston",
      "dest-city-chicago",
      "dest-city-denver",
      "dest-city-seattle",
    ];
    const multiStopNames = ["Boston", "Chicago", "Denver", "Seattle"];
    const multiStopScenario = {
      ...first,
      title: "Boston → Chicago → Denver → Seattle",
      route_sequence: multiStopRouteSequence,
      route_stops: multiStopNames,
      route_summary: "Boston → Chicago → Denver → Seattle",
      map_view: {
        active_scope: "regional" as const,
        active_route_option_id: first.scenario_id,
        selected_segment_id: "route-segment:1",
        place_markers: [
          {
            id: "route-stop:1",
            source_id: "dest-origin-boston",
            label: "Boston",
            description: "Where the journey starts.",
            source_refs: ["ranked-result:multi:1"],
            route_index: 0,
            x: 0.12,
            y: 0.34,
          },
          {
            id: "route-stop:2",
            source_id: "dest-city-chicago",
            label: "Chicago",
            description: "Stop 2 of 4.",
            source_refs: ["ranked-result:multi:1"],
            route_index: 1,
            x: 0.3733,
            y: 0.7,
          },
          {
            id: "route-stop:3",
            source_id: "dest-city-denver",
            label: "Denver",
            description: "Stop 3 of 4.",
            source_refs: ["ranked-result:multi:1"],
            route_index: 2,
            x: 0.6267,
            y: 0.34,
          },
          {
            id: "route-stop:4",
            source_id: "dest-city-seattle",
            label: "Seattle",
            description: "Final destination.",
            source_refs: ["ranked-result:multi:1"],
            route_index: 3,
            x: 0.88,
            y: 0.7,
          },
        ],
        rough_route_geometry: [
          {
            id: "route-segment:1",
            from_marker_id: "route-stop:1",
            to_marker_id: "route-stop:2",
            from_stop_id: "dest-origin-boston",
            to_stop_id: "dest-city-chicago",
            from_route_index: 0,
            to_route_index: 1,
            from_label: "Boston",
            to_label: "Chicago",
            x1: 0.12,
            y1: 0.34,
            x2: 0.3733,
            y2: 0.7,
            warning: null,
            duration_minutes: 256,
            distance_km: null,
            confidence: "medium" as const,
            provider_distance_available: false,
            distance_verification_state: "duration_estimate_only" as const,
            distance_source: null,
            source_refs: ["ranked-result:multi:1"],
            unavailable_reason:
              "Provider distance is not available; duration is estimated from ranked scenario timing.",
          },
          {
            id: "route-segment:2",
            from_marker_id: "route-stop:2",
            to_marker_id: "route-stop:3",
            from_stop_id: "dest-city-chicago",
            to_stop_id: "dest-city-denver",
            from_route_index: 1,
            to_route_index: 2,
            from_label: "Chicago",
            to_label: "Denver",
            x1: 0.3733,
            y1: 0.7,
            x2: 0.6267,
            y2: 0.34,
            warning: null,
            duration_minutes: 264,
            distance_km: null,
            confidence: "medium" as const,
            provider_distance_available: false,
            distance_verification_state: "duration_estimate_only" as const,
            distance_source: null,
            source_refs: ["ranked-result:multi:1"],
            unavailable_reason:
              "Provider distance is not available; duration is estimated from ranked scenario timing.",
          },
          {
            id: "route-segment:3",
            from_marker_id: "route-stop:3",
            to_marker_id: "route-stop:4",
            from_stop_id: "dest-city-denver",
            to_stop_id: "dest-city-seattle",
            from_route_index: 2,
            to_route_index: 3,
            from_label: "Denver",
            to_label: "Seattle",
            x1: 0.6267,
            y1: 0.34,
            x2: 0.88,
            y2: 0.7,
            warning: null,
            duration_minutes: 277,
            distance_km: null,
            confidence: "medium" as const,
            provider_distance_available: false,
            distance_verification_state: "duration_estimate_only" as const,
            distance_source: null,
            source_refs: ["ranked-result:multi:1"],
            unavailable_reason:
              "Provider distance is not available; duration is estimated from ranked scenario timing.",
          },
        ],
        confidence: {
          level: "high" as const,
          summary: "This route outline is drawn from ranked scenario data.",
        },
      },
    };

    const loadScenario = (scenario: typeof multiStopScenario | (Omit<typeof multiStopScenario, "map_view"> & { map_view: undefined })) => {
      mockedUseLoaderData.mockReturnValue({
        workspace: Promise.resolve({
          ...workspacePayload,
          trip_record: {
            ...workspacePayload.trip_record,
            trip: {
              ...workspacePayload.trip_record.trip,
              title: "Chicago / Denver / Seattle",
              trip_frame: {
                ...workspacePayload.trip_record.trip.trip_frame,
                start_date: "2026-10-05",
                end_date: "2026-10-12",
                duration_days: 8,
                primary_regions: ["Chicago", "Denver", "Seattle"],
              },
            },
          },
          scenario_search: {
            ...workspacePayload.scenario_search,
            scenarios: [
              {
                ...workspacePayload.scenario_search.scenarios[0],
                scenario_id: scenario.scenario_id,
                title: scenario.title,
                scenario_summary: {
                  ...workspacePayload.scenario_search.scenarios[0].scenario_summary,
                  route_sequence: scenario.route_sequence,
                },
              },
            ],
          },
          route_comparison: {
            ...workspacePayload.route_comparison,
            lead_scenario_id: scenario.scenario_id,
            scenarios: [scenario],
          },
          runtime_scenario_comparison: {
            ...workspacePayload.runtime_scenario_comparison,
            lead_scenario_id: scenario.scenario_id,
            scenarios: [scenario],
          },
        }),
        trips: Promise.resolve(tripComparisonPayload),
      });
    };

    loadScenario(multiStopScenario);
    renderWorkspacePage();
    await selectWorkspaceTab("Map");
    expect(await screen.findByTestId("timeline-departure-origin")).toHaveTextContent(
      "Departure from Boston"
    );

    cleanup();
    loadScenario({
      ...multiStopScenario,
      route_stops: ["Chicago", "Denver", "Seattle"],
    });
    renderWorkspacePage();
    await selectWorkspaceTab("Map");
    expect(await screen.findByTestId("timeline-departure-origin")).toHaveTextContent(
      "Departure from Boston"
    );

    cleanup();
    loadScenario({ ...multiStopScenario, map_view: undefined });
    renderWorkspacePage();
    await selectWorkspaceTab("Map");
    expect(await screen.findByTestId("timeline-departure-origin")).toHaveTextContent(
      "Departure from Boston"
    );

    cleanup();
    loadScenario({
      ...multiStopScenario,
      title: "Chicago → Denver → Seattle",
      route_sequence: ["dest-city-chicago", "dest-city-denver", "dest-city-seattle"],
      route_stops: ["Chicago", "Denver", "Seattle"],
      route_summary: "Chicago → Denver → Seattle",
      map_view: undefined,
    });
    renderWorkspacePage();
    await selectWorkspaceTab("Map");
    expect(
      await screen.findByRole("list", { name: "Trip timeline sequence" })
    ).toBeInTheDocument();
    expect(screen.queryByTestId("timeline-departure-origin")).not.toBeInTheDocument();
  });

  it("keeps explicit dest-origin stops out of the day-plan list and allocates trip days across destination stops", async () => {
    const [first] = workspacePayload.route_comparison.scenarios;
    const multiStopRouteSequence = [
      "dest-origin-boston",
      "dest-city-chicago",
      "dest-city-denver",
      "dest-city-seattle",
    ];
    const multiStopNames = ["Boston", "Chicago", "Denver", "Seattle"];
    const multiStopScenario = {
      ...first,
      title: "Boston → Chicago → Denver → Seattle",
      route_sequence: multiStopRouteSequence,
      route_stops: multiStopNames,
      route_summary: "Boston → Chicago → Denver → Seattle",
      map_view: {
        active_scope: "regional" as const,
        active_route_option_id: first.scenario_id,
        selected_segment_id: "route-segment:1",
        place_markers: [
          {
            id: "route-stop:1",
            source_id: "dest-origin-boston",
            label: "Boston",
            description: "Where the journey starts.",
            source_refs: ["ranked-result:multi:1"],
            route_index: 0,
            x: 0.12,
            y: 0.34,
          },
          {
            id: "route-stop:2",
            source_id: "dest-city-chicago",
            label: "Chicago",
            description: "Stop 2 of 4.",
            source_refs: ["ranked-result:multi:1"],
            route_index: 1,
            x: 0.3733,
            y: 0.7,
          },
          {
            id: "route-stop:3",
            source_id: "dest-city-denver",
            label: "Denver",
            description: "Stop 3 of 4.",
            source_refs: ["ranked-result:multi:1"],
            route_index: 2,
            x: 0.6267,
            y: 0.34,
          },
          {
            id: "route-stop:4",
            source_id: "dest-city-seattle",
            label: "Seattle",
            description: "Final destination.",
            source_refs: ["ranked-result:multi:1"],
            route_index: 3,
            x: 0.88,
            y: 0.7,
          },
        ],
        rough_route_geometry: [
          {
            id: "route-segment:1",
            from_marker_id: "route-stop:1",
            to_marker_id: "route-stop:2",
            from_stop_id: "dest-origin-boston",
            to_stop_id: "dest-city-chicago",
            from_route_index: 0,
            to_route_index: 1,
            from_label: "Boston",
            to_label: "Chicago",
            x1: 0.12,
            y1: 0.34,
            x2: 0.3733,
            y2: 0.7,
            warning: null,
            duration_minutes: 256,
            distance_km: null,
            confidence: "medium" as const,
            provider_distance_available: false,
            distance_verification_state: "duration_estimate_only" as const,
            distance_source: null,
            source_refs: ["ranked-result:multi:1"],
            unavailable_reason:
              "Provider distance is not available; duration is estimated from ranked scenario timing.",
          },
          {
            id: "route-segment:2",
            from_marker_id: "route-stop:2",
            to_marker_id: "route-stop:3",
            from_stop_id: "dest-city-chicago",
            to_stop_id: "dest-city-denver",
            from_route_index: 1,
            to_route_index: 2,
            from_label: "Chicago",
            to_label: "Denver",
            x1: 0.3733,
            y1: 0.7,
            x2: 0.6267,
            y2: 0.34,
            warning: null,
            duration_minutes: 264,
            distance_km: null,
            confidence: "medium" as const,
            provider_distance_available: false,
            distance_verification_state: "duration_estimate_only" as const,
            distance_source: null,
            source_refs: ["ranked-result:multi:1"],
            unavailable_reason:
              "Provider distance is not available; duration is estimated from ranked scenario timing.",
          },
          {
            id: "route-segment:3",
            from_marker_id: "route-stop:3",
            to_marker_id: "route-stop:4",
            from_stop_id: "dest-city-denver",
            to_stop_id: "dest-city-seattle",
            from_route_index: 2,
            to_route_index: 3,
            from_label: "Denver",
            to_label: "Seattle",
            x1: 0.6267,
            y1: 0.34,
            x2: 0.88,
            y2: 0.7,
            warning: null,
            duration_minutes: 277,
            distance_km: null,
            confidence: "medium" as const,
            provider_distance_available: false,
            distance_verification_state: "duration_estimate_only" as const,
            distance_source: null,
            source_refs: ["ranked-result:multi:1"],
            unavailable_reason:
              "Provider distance is not available; duration is estimated from ranked scenario timing.",
          },
        ],
        confidence: {
          level: "high" as const,
          summary: "This route outline is drawn from ranked scenario data.",
        },
      },
    };

    const loadScenario = (scenario: typeof multiStopScenario | (Omit<typeof multiStopScenario, "map_view"> & { map_view: undefined })) => {
      mockedUseLoaderData.mockReturnValue({
        workspace: Promise.resolve({
          ...workspacePayload,
          trip_record: {
            ...workspacePayload.trip_record,
            trip: {
              ...workspacePayload.trip_record.trip,
              title: "Chicago / Denver / Seattle",
              trip_frame: {
                ...workspacePayload.trip_record.trip.trip_frame,
                start_date: "2026-10-05",
                end_date: "2026-10-12",
                duration_days: 8,
                primary_regions: ["Chicago", "Denver", "Seattle"],
              },
            },
          },
          scenario_search: {
            ...workspacePayload.scenario_search,
            scenarios: [
              {
                ...workspacePayload.scenario_search.scenarios[0],
                scenario_id: scenario.scenario_id,
                title: scenario.title,
                scenario_summary: {
                  ...workspacePayload.scenario_search.scenarios[0].scenario_summary,
                  route_sequence: scenario.route_sequence,
                },
              },
            ],
          },
          route_comparison: {
            ...workspacePayload.route_comparison,
            lead_scenario_id: scenario.scenario_id,
            scenarios: [scenario],
          },
          runtime_scenario_comparison: {
            ...workspacePayload.runtime_scenario_comparison,
            lead_scenario_id: scenario.scenario_id,
            scenarios: [scenario],
          },
        }),
        trips: Promise.resolve(tripComparisonPayload),
      });
    };

    loadScenario(multiStopScenario);
    renderWorkspacePage();
    await selectWorkspaceTab("Map");

    const timeline = await screen.findByRole("list", { name: "Trip timeline sequence" });
    const items = within(timeline).getAllByRole("listitem");
    expect(items.map((item) => within(item).getByRole("heading").textContent)).toEqual([
      "Chicago",
      "Denver",
      "Seattle",
    ]);
    expect(items.map((item) => item.getAttribute("data-stop-id"))).toEqual([
      "dest-city-chicago",
      "dest-city-denver",
      "dest-city-seattle",
    ]);
    expect(items[0]).toHaveTextContent("Days 1-2");
    expect(items[1]).toHaveTextContent("Days 3-5");
    expect(items[2]).toHaveTextContent("Days 6-8");
    expect(screen.getByRole("heading", { name: "3 review checkpoints" })).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Segment" }));
    const segmentSelector = screen.getByLabelText("Local segment selector");
    await user.click(within(segmentSelector).getByRole("button", { name: /Boston to Chicago/i }));
    expect(
      within(timeline)
        .getAllByRole("listitem")
        .filter((item) => item.classList.contains("timeline-stop-focused"))
        .map((item) => within(item).getByRole("heading").textContent)
    ).toEqual(["Chicago"]);

    await user.click(within(segmentSelector).getByRole("button", { name: /Chicago to Denver/i }));
    expect(
      within(timeline)
        .getAllByRole("listitem")
        .filter((item) => item.classList.contains("timeline-stop-focused"))
        .map((item) => within(item).getByRole("heading").textContent)
    ).toEqual(["Chicago", "Denver"]);

    await user.click(within(segmentSelector).getByRole("button", { name: /Denver to Seattle/i }));
    expect(
      within(timeline)
        .getAllByRole("listitem")
        .filter((item) => item.classList.contains("timeline-stop-focused"))
        .map((item) => within(item).getByRole("heading").textContent)
    ).toEqual(["Denver", "Seattle"]);

    // Verify fallback mode (no map_view) also excludes Boston from day-plan checkpoints.
    cleanup();
    loadScenario({ ...multiStopScenario, map_view: undefined });
    renderWorkspacePage();
    await selectWorkspaceTab("Map");

    const fallbackTimeline = await screen.findByRole("list", { name: "Trip timeline sequence" });
    const fallbackItems = within(fallbackTimeline).getAllByRole("listitem");
    expect(fallbackItems.map((item) => within(item).getByRole("heading").textContent)).toEqual([
      "Chicago",
      "Denver",
      "Seattle",
    ]);
    expect(fallbackItems[0]).toHaveTextContent("Days 1-3");
    expect(fallbackItems[1]).toHaveTextContent("Days 4-6");
    expect(fallbackItems[2]).toHaveTextContent("Days 7-8");
  });

  it("preserves trailing city words when route_stops is absent", async () => {
    const [first] = workspacePayload.route_comparison.scenarios;
    const cityWordRouteSequence = ["mexico-city", "dest-city-salt-lake-city"];
    const cityWordScenario = {
      ...first,
      title: "Mexico City → Salt Lake City",
      route_sequence: cityWordRouteSequence,
      route_stops: undefined,
      route_summary: "Mexico City → Salt Lake City",
      map_view: undefined,
    };

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        scenario_search: {
          ...workspacePayload.scenario_search,
          scenarios: [
            {
              ...workspacePayload.scenario_search.scenarios[0],
              scenario_id: cityWordScenario.scenario_id,
              title: cityWordScenario.title,
              scenario_summary: {
                ...workspacePayload.scenario_search.scenarios[0].scenario_summary,
                route_sequence: cityWordRouteSequence,
              },
            },
          ],
        },
        route_comparison: {
          ...workspacePayload.route_comparison,
          lead_scenario_id: cityWordScenario.scenario_id,
          scenarios: [cityWordScenario],
        },
        runtime_scenario_comparison: {
          ...workspacePayload.runtime_scenario_comparison,
          lead_scenario_id: cityWordScenario.scenario_id,
          scenarios: [cityWordScenario],
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Map");

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Segment" }));
    const segmentSelector = screen.getByLabelText("Local segment selector");
    expect(
      within(segmentSelector).getByRole("button", { name: /Mexico City to Salt Lake City/i })
    ).toBeInTheDocument();

    const timeline = screen.getByRole("list", { name: "Trip timeline sequence" });
    const items = within(timeline).getAllByRole("listitem");
    expect(items.map((item) => within(item).getByRole("heading").textContent)).toEqual([
      "Mexico City",
      "Salt Lake City",
    ]);
  });

  it("runs a flight search on request and shows what it found, with no fare", async () => {
    vi.mocked(searchTripFlights).mockResolvedValue({
      status: "test_mode",
      summary:
        "Flight search is connected to Duffel in test mode: 1 offer(s) for CHI → NYC on 2026-11-10. Test-mode offers come from a fictional airline, so none is shown as a price.",
      offer_count: 1,
      origin_code: "CHI",
      destination_code: "NYC",
      prices_shown: false,
    });
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await selectWorkspaceTab("Compare");

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Search flights" }));

    const result = await screen.findByTestId("flight-search-result");
    expect(result).toHaveTextContent("Duffel in test mode");
    expect(result.textContent ?? "").not.toMatch(/\$\d/);
    expect(vi.mocked(searchTripFlights)).toHaveBeenCalledWith(workspacePayload.trip_record.trip.trip_id);
  });

  it("shows a rejected flight search inline", async () => {
    vi.mocked(searchTripFlights).mockRejectedValueOnce(new Error("Provider temporarily unavailable"));
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspacePayload) });
    renderWorkspacePage();
    await selectWorkspaceTab("Compare");
    await userEvent.setup().click(screen.getByRole("button", { name: "Search flights" }));
    expect(await screen.findByText("Provider temporarily unavailable")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Search flights" })).toBeEnabled();
  });

  it.each(["completed", "completed-error", "resolved", "rejected"])(
    "clears flight search state and ignores a %s old-trip response", async (outcome) => {
      const result = {
        status: "test_mode", summary: "Old trip flight result", offer_count: 1,
        origin_code: "CHI", destination_code: "NYC", prices_shown: false,
      };
      const pending = deferred<typeof result>();
      vi.mocked(searchTripFlights).mockReturnValueOnce(pending.promise);
      mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspacePayload) });
      const page = renderWorkspacePage();
      await selectWorkspaceTab("Compare");
      const user = userEvent.setup();
      await user.click(screen.getByRole("button", { name: "Search flights" }));
      if (outcome === "completed") {
        await act(async () => { pending.resolve(result); });
        expect(screen.getByTestId("flight-search-result")).toHaveTextContent(result.summary);
      } else if (outcome === "completed-error") {
        await act(async () => { pending.reject(new Error("Old trip failure")); });
        expect(screen.getByText("Old trip failure")).toBeInTheDocument();
      }
      const nextWorkspace = {
        ...workspacePayload,
        trip_record: {
          ...workspacePayload.trip_record,
          trip: { ...workspacePayload.trip_record.trip, trip_id: "next-flight-trip", title: "Next flight trip" },
        },
      };
      mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(nextWorkspace) });
      page.rerender(<TestMemoryRouter><WorkspacePage /></TestMemoryRouter>);
      await waitFor(() => {
        expect(screen.getByRole("button", { name: "Search flights" })).toBeEnabled();
        expect(screen.queryByTestId("flight-search-result")).not.toBeInTheDocument();
        expect(screen.queryByText("Old trip failure")).not.toBeInTheDocument();
      });
      const fresh = deferred<typeof result>();
      vi.mocked(searchTripFlights).mockReturnValueOnce(fresh.promise);
      await user.click(screen.getByRole("button", { name: "Search flights" }));
      expect(vi.mocked(searchTripFlights)).toHaveBeenLastCalledWith("next-flight-trip");
      await act(async () => {
        if (outcome === "resolved") pending.resolve(result);
        if (outcome === "rejected") pending.reject(new Error("Old trip failure"));
      });
      expect(screen.getByRole("button", { name: "Searching flights…" })).toBeDisabled();
      expect(screen.queryByText("Old trip failure")).not.toBeInTheDocument();
      expect(screen.queryByTestId("flight-search-result")).not.toBeInTheDocument();
      await act(async () => { fresh.resolve({ ...result, summary: "New trip flight result" }); });
      expect(await screen.findByTestId("flight-search-result")).toHaveTextContent("New trip flight result");
    }
  );

  it("says on Compare what the train timetable found for this journey", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        inventory_summary: {
          ...workspacePayload.inventory_summary,
          rail_lookup: {
            status: "found",
            summary: "Amtrak Acela: Boston South Station 06:00 → New York Penn Station 09:40, 3 h 40 min, direct. Scheduled to run on 2026-10-13.",
          },
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await selectWorkspaceTab("Compare");

    const note = await screen.findByTestId("rail-lookup-note");
    expect(note).toHaveTextContent("Trains: Amtrak Acela");
    // Train and flight notes share one full-width row, not two narrow grid columns.
    const row = screen.getByTestId("compare-sources");
    expect(row).toContainElement(note);
    expect(row).toContainElement(screen.getByTestId("flight-search"));
    expect(note).toHaveTextContent("Scheduled to run on 2026-10-13.");
    expect(note).toHaveTextContent("Fares are not in the timetable");
  });

  it("offers to edit the trip setup from the workspace header (issue 1841)", async () => {
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspacePayload) });
    renderWorkspacePage();

    const link = await screen.findByRole("link", { name: "Edit trip setup" });
    expect(link).toHaveAttribute("href", `/trips/${workspacePayload.trip_record.trip.trip_id}/edit`);
  });

  it("does not render a panel from two tabs", async () => {
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspacePayload) });
    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByRole("tab", { name: "Plan" })).toHaveAttribute("aria-selected", "true");
    });
    expect(screen.queryByRole("heading", { name: "Budget vs actual" })).not.toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Budget" }));
    expect(screen.getByRole("heading", { name: "Budget vs actual" })).toBeInTheDocument();
    // The optional tracker sits behind a disclosure, open only once the traveller uses it
    // (issue 1843), so it is not read as a second trip total.
    const tracker = screen.getByTestId("budget-tracking-disclosure");
    const summary = workspacePayload.budget_state.summary;
    expect(tracker.hasAttribute("open")).toBe(summary.has_budget_plan || summary.spend_event_count > 0);
    expect(tracker).toHaveTextContent("Track your own budget and actual spend (optional)");

    await user.click(screen.getByRole("tab", { name: "Plan" }));
    expect(screen.queryByRole("heading", { name: "Budget vs actual" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Trip rhythm and day sequence" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Review route tradeoffs" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Map" }));
    expect(screen.getByRole("heading", { name: "Trip rhythm and day sequence" })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Compare" }));
    expect(screen.getByRole("heading", { name: "Review route tradeoffs" })).toBeInTheDocument();
  });

  it("labels sample workspace scenarios as demonstration data", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        sample_data: {
          is_sample: true,
          label: "Sample planning data",
          description: "These scenarios demonstrate the workspace and are not a generated trip plan.",
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    expect(await screen.findByRole("status")).toHaveTextContent(
      "Sample planning data: These scenarios demonstrate the workspace"
    );
  });

  it("keeps approval details in Policy and expands older activity on request", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        activity_log: [
          { activity_event_id: "activity:1", occurred_at: "2026-04-10T00:00:00Z", event_kind: "first", summary: "First activity" },
          { activity_event_id: "activity:2", occurred_at: "2026-04-11T00:00:00Z", event_kind: "second", summary: "Second activity" },
          { activity_event_id: "activity:3", occurred_at: "2026-04-12T00:00:00Z", event_kind: "older", summary: "Older activity" },
        ],
      }),
    });
    renderWorkspacePage();

    await waitFor(() => expect(screen.getByText("Latest trip planning actions")).toBeInTheDocument());
    expect(screen.queryByText("Options and readiness signals")).not.toBeInTheDocument();
    expect(screen.queryByText("Older activity")).not.toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "View all activity" }));
    expect(screen.getByText("Older activity")).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Policy" }));
    expect(screen.getByText("Options and readiness signals")).toBeInTheDocument();
  });

  it("throws only when the workspace deliberate-break hook is enabled", async () => {
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspacePayload) });
    const workspaceWindow = window as WorkspaceTestWindow;
    workspaceWindow.__TRIP_PLANNER_WORKSPACE_BREAK__ = true;

    try {
      expect(() => renderWorkspacePage()).toThrow("Workspace deliberate break enabled");
    } finally {
      // Clear the fault flag and unmount synchronously, before yielding to the
      // event loop. React's concurrent error recovery re-renders <WorkspacePage>
      // on a later task; if that retry lands while the flag is still set it raises
      // an uncaught "deliberate break" error that vitest attributes to whichever
      // test happens to be running, intermittently failing the whole suite.
      delete workspaceWindow.__TRIP_PLANNER_WORKSPACE_BREAK__;
      cleanup();
    }

    // Drain any pending recovery render / loader microtasks now that the flag is
    // cleared, so nothing can re-enter the deliberate-break hook in a later test.
    await act(async () => {
      await Promise.resolve();
    });
  });

  it("renders normally when the workspace deliberate-break hook is disabled", async () => {
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspacePayload) });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Traveler planning workspace" })).toBeInTheDocument();
    });
  });

  it("sends an unpriced trip's next step to the Budget tab (issue 1840)", async () => {
    const unpriced: WorkspaceData = {
      ...workspacePayload,
      view_model: {
        user_summary: {
          trip_title: workspacePayload.trip_record.trip.title,
          trip_mode: "leisure",
          mode_label: "Leisure trip",
          status: "ready",
          headline: "Trip setup is saved. No prices have been entered yet.",
          decided: [],
          uncertain: [],
        },
        next_step: {
          title: "Enter the prices you have",
          summary: "The planner measures routes and travel time but does not quote prices.",
          action_label: "Open Budget",
          action_target: "budget",
          blocked: false,
        },
        panel_visibility: {
          show_budget_panel: true,
          show_policy_posture: false,
          show_proposal_panel: false,
          show_approval_readiness_panel: false,
        },
        policy_presentation: {
          active_policy_state: false,
          posture_label: "Not applicable",
          approval_status_label: "Not applicable",
          next_step_label: "No policy action needed",
          summary: "Policy approval is not part of this workspace yet.",
        },
        business_summary: null,
        debug_state: { sections: {} },
      },
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(unpriced),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Open Budget" }));
    expect(screen.getByRole("tab", { name: "Budget" })).toHaveAttribute("aria-selected", "true");
  });

  it("does not render raw runtime/provider/debug labels for default leisure workspaces", async () => {
    const leisureWorkspaceWithViewModel: WorkspaceData = {
      ...workspacePayload,
      view_model: {
        user_summary: {
          trip_title: workspacePayload.trip_record.trip.title,
          trip_mode: "leisure",
          mode_label: "Leisure trip",
          status: "ready",
          headline: "Your trip plan is ready to review.",
          decided: ["2 saved scenario draft(s)"],
          uncertain: [],
        },
        next_step: {
          title: "Review and pick a scenario",
          summary:
            "Compare the saved scenarios and choose one to keep planning around.",
          action_label: "Open scenario comparison",
          action_target: "scenario-comparison",
          blocked: false,
        },
        panel_visibility: {
          show_budget_panel: true,
          show_policy_posture: false,
          show_proposal_panel: false,
          show_approval_readiness_panel: false,
        },
        policy_presentation: {
          active_policy_state: false,
          posture_label: "Not applicable",
          approval_status_label: "Not applicable",
          next_step_label: "No policy action needed",
          summary: "Policy approval is not part of this workspace yet.",
        },
        business_summary: null,
        debug_state: { sections: {} },
      },
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(leisureWorkspaceWithViewModel),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(
        screen.getAllByRole("heading", { name: "Spring Kyoto anniversary draft" }).length
      ).toBeGreaterThan(0);
    });
    expect(screen.getAllByText("Leisure trip").length).toBeGreaterThan(0);
    expect(screen.getByText("Your trip plan is ready to review.")).toBeInTheDocument();
    expect(screen.getByText("2 saved scenario draft(s)")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Review and pick a scenario" })).toBeInTheDocument();
    expect(
      screen.getByText("Compare the saved scenarios and choose one to keep planning around.")
    ).toBeInTheDocument();
    const helpDisclosure = screen.getByText("How to use this trip workspace").closest("details");
    expect(helpDisclosure).not.toBeNull();
    expect(helpDisclosure).not.toHaveAttribute("open");

    const renderedText = document.body.textContent ?? "";
    const forbiddenRawLabels = [
      "runtime provider",
      "fallback mode",
      "trip-scoped",
      "runtime-backed",
      "api client",
      "policy_state_id",
      "proposal_state_id",
      "session_state_id",
      "scenario_search_id",
    ];
    for (const label of forbiddenRawLabels) {
      expect(renderedText.toLowerCase()).not.toContain(label.toLowerCase());
    }
  });

  it("renders planning ledger summary buckets including rejected options and sources", async () => {
    const ledgerTimestamp = "2026-04-12T06:10:00+00:00";
    const makeLedgerEntry = (
      overrides: Partial<PlanningLedgerEntry>
    ): PlanningLedgerEntry => ({
      ledger_entry_id: "ledger:test-entry",
      trip_id: "trip-leisure-kyoto-draft",
      session_state_id: "session:trip-leisure-kyoto-draft",
      item_type: "decision",
      status: "active",
      category: "decision",
      summary: "Keep Kyoto as the baseline.",
      detail: "",
      source_message_ids: [],
      source_refs: [],
      related_option_id: null,
      related_decision_id: null,
      supersedes_entry_id: null,
      metadata: {},
      created_at: ledgerTimestamp,
      updated_at: ledgerTimestamp,
      ...overrides,
    });
    const decisionEntry = makeLedgerEntry({
      ledger_entry_id: "ledger:decision",
      item_type: "decision",
      summary: "Keep Kyoto as the baseline.",
    });
    const rejectedEntry = makeLedgerEntry({
      ledger_entry_id: "ledger:rejected-option",
      item_type: "option_rejected",
      status: "rejected",
      category: "route_options",
      summary: "Reject Osaka-heavy fallback for this trip.",
      related_option_id: "scenario:trip-leisure-kyoto-draft:2",
    });
    const sourceEntry = makeLedgerEntry({
      ledger_entry_id: "ledger:source",
      item_type: "source_reference",
      category: "sources",
      summary: "Traveler preferred lower transfer pressure.",
      source_refs: ["planner-action:trip-leisure-kyoto-draft:user-2"],
    });
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        planning_ledger: {
          entries: [decisionEntry, rejectedEntry, sourceEntry],
          summary: {
            active_decisions: [decisionEntry],
            open_questions: [],
            active_options: [],
            rejected_options: [rejectedEntry],
            constraints: [],
            assumptions: [],
            source_references: [sourceEntry],
          },
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    const ledgerPanel = await screen.findByLabelText("Planning ledger");
    expect(within(ledgerPanel).getByRole("heading", { name: "Decisions" })).toBeInTheDocument();
    expect(within(ledgerPanel).getByText("Keep Kyoto as the baseline.")).toBeInTheDocument();
    expect(
      within(ledgerPanel).getByRole("heading", { name: "Rejected options" })
    ).toBeInTheDocument();
    expect(
      within(ledgerPanel).getByText("Reject Osaka-heavy fallback for this trip.")
    ).toBeInTheDocument();
    expect(within(ledgerPanel).getByRole("heading", { name: "Sources" })).toBeInTheDocument();
    expect(
      within(ledgerPanel).getByText("Traveler preferred lower transfer pressure.")
    ).toBeInTheDocument();
  });

  it("does not render policy posture, proposal lifecycle, approval packet, or tpp label elements for leisure mode when advanced debug is disabled", async () => {
    const leisureWorkspaceWithViewModel: WorkspaceData = {
      ...workspacePayload,
      view_model: {
        user_summary: {
          trip_title: workspacePayload.trip_record.trip.title,
          trip_mode: "leisure",
          mode_label: "Leisure trip",
          status: "ready",
          headline: "Your trip plan is ready to review.",
          decided: ["2 saved scenario draft(s)"],
          uncertain: [],
        },
        next_step: {
          title: "Review and pick a scenario",
          summary: "Compare the saved scenarios and choose one to keep planning around.",
          action_label: "Open scenario comparison",
          action_target: "scenario-comparison",
          blocked: false,
        },
        panel_visibility: {
          show_budget_panel: true,
          show_policy_posture: false,
          show_proposal_panel: false,
          show_approval_readiness_panel: false,
        },
        policy_presentation: {
          active_policy_state: false,
          posture_label: "Not applicable",
          approval_status_label: "Not applicable",
          next_step_label: "No policy action needed",
          summary: "Policy approval is not part of this workspace yet.",
        },
        business_summary: null,
        debug_state: { sections: {} },
      },
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(leisureWorkspaceWithViewModel),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(
        screen.getAllByRole("heading", { name: "Spring Kyoto anniversary draft" }).length
      ).toBeGreaterThan(0);
    });

    const suppressedSelectors = [
      "policy-posture",
      "proposal-lifecycle",
      "approval-packet",
      "tpp-label",
    ] as const;
    for (const selector of suppressedSelectors) {
      expect(screen.queryAllByTestId(selector)).toHaveLength(0);
      expect(screen.queryAllByLabelText(selector)).toHaveLength(0);
    }
  });

  it("renders policy posture, proposal lifecycle, approval packet, and tpp label elements for leisure mode when advanced debug is enabled", async () => {
    const leisureWorkspaceWithAdvancedViewModel: WorkspaceData = {
      ...workspacePayload,
      view_model: {
        user_summary: {
          trip_title: workspacePayload.trip_record.trip.title,
          trip_mode: "leisure",
          mode_label: "Leisure trip",
          status: "ready",
          headline: "Your trip plan is ready to review.",
          decided: ["2 saved scenario draft(s)"],
          uncertain: [],
        },
        next_step: {
          title: "Review and pick a scenario",
          summary: "Compare the saved scenarios and choose one to keep planning around.",
          action_label: "Open scenario comparison",
          action_target: "scenario-comparison",
          blocked: false,
        },
        panel_visibility: {
          show_budget_panel: true,
          show_policy_posture: true,
          show_proposal_panel: true,
          show_approval_readiness_panel: true,
        },
        policy_presentation: {
          active_policy_state: true,
          posture_label: "Approval-ready",
          approval_status_label: "Ready for approval",
          next_step_label: "Advance to approval",
          summary: "Policy evaluation passed for the saved scenario.",
        },
        business_summary: null,
        debug_state: { sections: {} },
      },
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(leisureWorkspaceWithAdvancedViewModel),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Compare");

    await waitFor(() => {
      expect(
        screen.getAllByRole("heading", { name: "Spring Kyoto anniversary draft" }).length
      ).toBeGreaterThan(0);
    });

    expect(screen.getAllByTestId("policy-posture")[0]).toHaveTextContent(
      "No policy snapshot available"
    );

    await selectWorkspaceTab("Policy");
    expect(screen.getByTestId("proposal-lifecycle")).toHaveTextContent(
      "Approval packet is ready"
    );
    expect(screen.getByTestId("approval-packet")).toHaveTextContent("Approval readiness");
    expect(screen.getByTestId("approval-packet")).toHaveTextContent("Ready for approval");
    expect(screen.getByTestId("approval-packet")).toHaveTextContent("Advance to approval");
    expect(screen.getByTestId("tpp-label")).toHaveTextContent("Options and readiness signals");
    expect(screen.getByTestId("tpp-label")).toHaveTextContent("Advance to approval");
  });

  it("renders timeline structure from persisted trip and scenario state", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspaceWithUnequalRouteGeometry()),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getAllByRole("heading", { name: "Spring Kyoto anniversary draft" }).length).toBeGreaterThan(0);
    });

    await selectWorkspaceTab("Map");
    const routeContextMap = screen.getByLabelText("Route context map");

    expect(screen.getAllByRole("heading", { name: "Kyoto base with Uji day trip" }).length).toBeGreaterThan(0);
    expect(screen.getByRole("heading", { name: "Route sketch for Kyoto base with Uji day trip" })).toBeInTheDocument();
    expect(within(routeContextMap).getAllByText("Kyoto").length).toBeGreaterThan(0);
    expect(within(routeContextMap).getAllByText("Uji").length).toBeGreaterThan(0);

    await selectWorkspaceTab("Plan");
    expect(screen.getByText("Save baseline scenario")).toBeInTheDocument();

    await selectWorkspaceTab("Plan");
    expect(screen.getByRole("heading", { name: "Traveler planning workspace" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "How should the planner work?" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Collaborative/ })).toBeChecked();
    await waitFor(() => {
      expect(mockedFetchPlannerSession).toHaveBeenCalledWith("trip-leisure-kyoto-draft");
    });
    expect(screen.getByRole("heading", { name: "Message your planner" })).toBeInTheDocument();
    await waitFor(() => {
      expect(
        screen.getByText("Compare the Kyoto baseline against the Osaka fallback before locking the plan.")
      ).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "Compare routes" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Planner tools available")).not.toBeInTheDocument();

    await selectWorkspaceTab("Map");
    expect(screen.getByRole("heading", { name: "Trip rhythm and day sequence" })).toBeInTheDocument();
    expect(screen.getByLabelText("Timeline summary")).toBeInTheDocument();
    expect(
      screen.getByText("Days 1-7 keep this stop visible in the selected route review path.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Days 8-12 keep this stop visible in the selected route review path.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Days 13-14 keep this stop visible in the selected route review path.")
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Days 1-5 keep this stop visible in the selected route review path.")
    ).not.toBeInTheDocument();

    await selectWorkspaceTab("Compare");
    expect(screen.getByRole("heading", { name: "Review route tradeoffs" })).toBeInTheDocument();
    expect(screen.getByLabelText("Scenario review board")).toBeInTheDocument();
    expect(screen.getAllByText("Policy preview").length).toBeGreaterThan(0);

    await selectWorkspaceTab("Plan");
    expect(screen.queryByRole("heading", { name: "Trip rhythm and day sequence" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Review route tradeoffs" })).not.toBeInTheDocument();

    expect(screen.getByRole("heading", { name: "Places and options to review" })).toBeInTheDocument();
    expect(screen.getAllByText("Osaka arrival buffer").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Kyoto cultural anchor").length).toBeGreaterThan(0);

    await selectWorkspaceTab("Policy");
    expect(screen.getByRole("heading", { name: "Approval packet is ready" })).toBeInTheDocument();
    expect(screen.getByText("Ready for approval")).toBeInTheDocument();
    expect(screen.getAllByText("Advance to approval").length).toBeGreaterThan(0);
    expect(screen.getByRole("heading", { name: "Options and readiness signals" })).toBeInTheDocument();
    expect(screen.queryByText("Conference Hotel")).not.toBeInTheDocument();
    expect(screen.queryByText("proposal-state:trip-leisure-kyoto-draft")).not.toBeInTheDocument();

    await selectWorkspaceTab("Notebook");
    expect(screen.getByRole("heading", { name: "Planner notes to keep" })).toBeInTheDocument();
    expect(screen.getByText("Planner checkpoint 1")).toBeInTheDocument();

    await selectWorkspaceTab("Compare");
    expect(screen.getByRole("heading", { name: "Compare this workspace with other saved trips" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Compare 2. Kyoto plus Osaka fallback" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Compare with Tokyo client summit" })).toBeInTheDocument();

    await selectWorkspaceTab("Plan");
    await waitFor(() => {
      const plannerPanel = getPlannerHost().shadowRoot?.querySelector(
        '[aria-label="Planner side panel"]'
      );
      expect(plannerPanel).toBeTruthy();
    });
  });

  it("default tab renders at most N top-level panels and exposes real tab content", async () => {
    const user = userEvent.setup();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByTestId("workspace-tabs")).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.getByTestId("workspace-panel-plan")).toBeInTheDocument();
    });

    const planTab = screen.getByRole("tab", { name: "Plan" });
    expect(planTab).toHaveAttribute("aria-controls", "workspace-panel-plan");
    expect(screen.getByTestId("workspace-panel-plan")).toHaveAttribute(
      "aria-labelledby",
      planTab.id
    );
    const topLevelPanels = document.querySelectorAll('[data-testid^="workspace-panel-"]');
    const maxDefaultPanels = 2;
    expect(topLevelPanels.length).toBeLessThanOrEqual(maxDefaultPanels);

    const compareTab = screen.getByRole("tab", { name: "Compare" });
    await user.click(compareTab);

    expect(await screen.findByTestId("workspace-panel-compare")).toHaveAttribute(
      "aria-labelledby",
      compareTab.id
    );
    expect(screen.getByRole("heading", { name: "Compare this workspace with other saved trips" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Compare possible route plans" })).toBeInTheDocument();
  });

  it("hides proposal and approval panels for leisure workspaces without active policy state", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: null,
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getAllByRole("heading", { name: "Spring Kyoto anniversary draft" }).length).toBeGreaterThan(0);
    });

    expect(screen.queryByText("Approval packet")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Options and readiness signals" })).not.toBeInTheDocument();
    expect(screen.queryByText("Policy preview")).not.toBeInTheDocument();
    expect(screen.queryByText("Policy posture")).not.toBeInTheDocument();
  });

  it("keeps business approval readiness visible in user-facing language", async () => {
    const businessWorkspace: WorkspaceData = {
      ...workspacePayload,
      trip_record: {
        ...workspacePayload.trip_record,
        trip: {
          ...workspacePayload.trip_record.trip,
          trip_id: "trip-business-tokyo-summit",
          title: "Tokyo client summit",
          summary: "Business trip with approval-ready policy posture.",
          mode: "business",
          status: "active",
          trip_frame: {
            ...workspacePayload.trip_record.trip.trip_frame,
            duration_days: 5,
            primary_regions: ["Tokyo", "Yokohama"],
          },
        },
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        trip: {
          ...workspacePayload.planner_panel_state.trip,
          trip_id: "trip-business-tokyo-summit",
          title: "Tokyo client summit",
          mode: "business",
          status: "active",
        },
      },
      view_model: {
        user_summary: {
          trip_title: "Tokyo client summit",
          trip_mode: "business",
          mode_label: "Business trip",
          status: "ready",
          headline: "Approval readiness is available for this trip.",
          decided: ["Approval packet is ready."],
          uncertain: [],
        },
        next_step: {
          title: "Review approval packet",
          summary: "Policy evaluation passed and the packet can move to approval handling.",
          action_label: "Advance to approval",
          action_target: "approval",
          blocked: false,
        },
        panel_visibility: {
          show_budget_panel: true,
          show_policy_posture: true,
          show_proposal_panel: true,
          show_approval_readiness_panel: true,
        },
        policy_presentation: {
          active_policy_state: true,
          posture_label: "Ready for approval",
          approval_status_label: "Ready for approval",
          next_step_label: "Advance to approval",
          summary: "Policy evaluation passed and the approval packet is ready.",
        },
        business_summary: {
          approval_status: "approved",
          headline: "Approval packet is ready",
          blockers: [],
        },
        debug_state: {
          sections: {
            proposal_state: {
              title: "Proposal state",
              payload: workspacePayload.proposal_state,
            },
          },
        },
      },
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(businessWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getAllByRole("heading", { name: "Tokyo client summit" }).length).toBeGreaterThan(0);
    });

    expect(screen.getAllByText("Business trip").length).toBeGreaterThan(0);
    expect(screen.getByRole("heading", { name: "Review approval packet" })).toBeInTheDocument();
    expect(screen.getByText("Approval readiness is available for this trip.")).toBeInTheDocument();
    expect(screen.getAllByText("Advance to approval").length).toBeGreaterThan(0);

    await selectWorkspaceTab("Policy");
    expect(screen.getAllByText("Ready for approval").length).toBeGreaterThan(0);

    await selectWorkspaceTab("Compare");
    expect(screen.getAllByText("Policy preview").length).toBeGreaterThan(0);

    await selectWorkspaceTab("Plan");
    expect(screen.getByText("Advanced diagnostics")).toBeInTheDocument();
    expect(document.body.textContent ?? "").not.toContain("proposal_state_id");

    fireEvent.click(screen.getByText("Advanced diagnostics"));

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Proposal diagnostics" })).toBeInTheDocument();
    });
    expect(document.body.textContent ?? "").toContain("proposal_state_id");
  });

  it("Compare shows per-scenario policy violations with rule ids and cap-vs-actual", async () => {
    const compliantPreview = {
      status: "compliant",
      status_label: "In policy (preview)",
      compliant: true,
      snapshot_available: true,
      authoritative: false,
      disclaimer: "Policy preview only — not the final TPP verdict.",
      violations: [],
    };
    const nonCompliantPreview = {
      status: "non_compliant",
      status_label: "Policy issues (preview)",
      compliant: false,
      snapshot_available: true,
      authoritative: false,
      disclaimer: "Policy preview only — not the final TPP verdict.",
      violations: [
        {
          rule_id: "BUD-001",
          message: "Estimated trip total exceeds the configured spend cap (BUD-001).",
          cap_amount: 1200,
          actual_amount: 1280,
          currency: "USD",
        },
      ],
    };
    const updatedScenarios = workspacePayload.runtime_scenario_comparison.scenarios.map(
      (scenario, index) => ({
        ...scenario,
        policy_preview: index === 0 ? compliantPreview : nonCompliantPreview,
      })
    );
    const updatedComparison = {
      ...workspacePayload.runtime_scenario_comparison,
      scenarios: updatedScenarios,
    };
    const businessCompareWorkspace: WorkspaceData = {
      ...workspacePayload,
      trip_record: {
        ...workspacePayload.trip_record,
        trip: {
          ...workspacePayload.trip_record.trip,
          mode: "business",
        },
      },
      runtime_scenario_comparison: updatedComparison,
      route_comparison: updatedComparison,
      view_model: {
        user_summary: {
          trip_title: workspacePayload.trip_record.trip.title,
          trip_mode: "business",
          mode_label: "Business trip",
          status: "ready",
          headline: "Compare scenarios with policy preview.",
          decided: [],
          uncertain: [],
        },
        next_step: {
          title: "Compare routes",
          summary: "Review policy preview per scenario.",
          action_label: "Open compare",
          action_target: "compare",
          blocked: false,
        },
        panel_visibility: {
          show_budget_panel: true,
          show_policy_posture: true,
          show_proposal_panel: true,
          show_approval_readiness_panel: true,
        },
        policy_presentation: {
          active_policy_state: true,
          posture_label: "Approval not started",
          approval_status_label: "Approval not started",
          next_step_label: "Build approval packet",
          summary: "Policy snapshot loaded for preview.",
        },
        business_summary: {
          approval_status: "not_ready",
          headline: "Approval not started",
          blockers: [],
        },
        debug_state: { sections: {} },
      },
    };

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(businessCompareWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getAllByRole("heading", { name: "Spring Kyoto anniversary draft" }).length).toBeGreaterThan(0);
    });
    await selectWorkspaceTab("Compare");

    const policyValues = screen.getAllByTestId("policy-posture").map((node) => node.textContent);
    expect(policyValues).toContain("In policy (preview)");
    expect(policyValues.some((value) => value?.includes("BUD-001"))).toBe(true);
    expect(policyValues.some((value) => value?.includes("$1,200"))).toBe(true);
    expect(policyValues.some((value) => value?.includes("$1,280"))).toBe(true);
    expect(screen.getAllByTestId("policy-preview-disclaimer").length).toBeGreaterThan(0);
  });

  it("approval packet view renders verdict and rule ids and is reachable from the Policy tab", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        route_comparison: undefined as unknown as WorkspaceData["route_comparison"],
        trip_record: {
          ...workspacePayload.trip_record,
          trip: {
            ...workspacePayload.trip_record.trip,
            mode: "business",
            trip_frame: {
              ...workspacePayload.trip_record.trip.trip_frame,
              traveler_party: {
                kind: "pair",
                traveler_count: 2,
                notes: "Anniversary planning",
              },
            },
          },
        },
        proposal_state: {
          ...workspacePayload.proposal_state!,
          evaluation: {
            evaluation_result: {
              ...workspacePayload.proposal_state!.evaluation.evaluation_result!,
              status: "non_compliant",
              failure_reasons: [
                { code: "daily_cap", message: "Daily cap exceeded.", severity: "blocking", related_category: "lodging" },
              ],
            },
          },
          summary: { ...workspacePayload.proposal_state!.summary, evaluation_result_status: "non_compliant" },
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Policy");
    await userEvent.setup().click(
      screen.getByRole("button", { name: "Open approval packet from Policy tab" })
    );

    const packet = screen.getByTestId("approval-packet-document");
    expect(packet).toBeInTheDocument();
    const packetScope = within(packet);
    // The packet prints the party in words and the verdict as a sentence, not raw enums.
    expect(packetScope.getByText("2 travellers")).toBeInTheDocument();
    expect(packetScope.getByTestId("approval-packet-verdict")).toHaveTextContent(
      "Blocked by travel policy"
    );
    // TPP's own reason and its rule id still reach the approver.
    expect(packetScope.getByTestId("approval-packet-policy-reasons")).toHaveTextContent(
      "Daily cap exceeded"
    );
    expect(packetScope.getByTestId("approval-packet-policy-reasons")).toHaveTextContent(
      "daily_cap"
    );
    // Costs come only from prices the traveller entered; with none, the packet says so
    // instead of itemising proposal comparables under a vendor nobody chose.
    expect(packetScope.getByTestId("approval-packet-unpriced-notice")).toBeInTheDocument();
    expect(packet.textContent).not.toMatch(/Compliance score/i);
  });

  it("persists planning mode selections through the workspace API", async () => {
    const user = userEvent.setup();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    mockedUpdateWorkspacePlanningMode.mockResolvedValue({
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        selected_planning_mode: "delegated",
      },
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "How should the planner work?" })).toBeInTheDocument();
    });
    await user.click(screen.getByRole("radio", { name: /Delegated/ }));

    expect(mockedUpdateWorkspacePlanningMode).toHaveBeenCalledWith(
      "trip-leisure-kyoto-draft",
      "delegated"
    );
    await waitFor(() => {
      expect(screen.getByRole("radio", { name: /Delegated/ })).toBeChecked();
    });
  });

  it("releases the planning mode control when its request settles after a loader replacement", async () => {
    const pending = deferred<WorkspaceData>();
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspacePayload) });
    mockedUpdateWorkspacePlanningMode.mockReturnValue(pending.promise);
    const view = renderWorkspacePage();

    const delegated = await screen.findByRole("radio", { name: /Delegated/ });
    await userEvent.setup().click(delegated);
    expect(delegated).toBeDisabled();

    const replacement = {
      ...workspacePayload,
      trip_record: {
        ...workspacePayload.trip_record,
        trip: { ...workspacePayload.trip_record.trip, title: "Reloaded Kyoto workspace" },
      },
    };
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(replacement) });
    view.rerender(
      <TestMemoryRouter>
        <WorkspacePage />
      </TestMemoryRouter>
    );
    await screen.findByRole("heading", { name: "Reloaded Kyoto workspace" });

    await act(async () => {
      pending.resolve({
        ...workspacePayload,
        session: { ...workspacePayload.session, selected_planning_mode: "delegated" },
      });
    });
    expect(screen.getByRole("radio", { name: /Delegated/ })).toBeEnabled();
    expect(screen.getByRole("radio", { name: /Collaborative/ })).toBeChecked();
  });

  it("submits an in-trip disruption and shows the revised saved idea", async () => {
    const user = userEvent.setup();
    const inTripWorkspace = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        selected_planning_mode: "in-trip" as const,
      },
    };
    const revision = {
      saved_scenario_id: "saved-scenario:in-trip:revision-1",
      current_version_id: "saved-scenario:in-trip:revision-1-v1",
      versions: [
        {
          version_id: "saved-scenario:in-trip:revision-1-v1",
          title: "In-trip revision after museum closure",
          label: "in_trip_revision",
          summary: "Proposed adjustment after a closure.",
          snapshot_refs: { itinerary_scenario_id: "scenario:trip-leisure-kyoto-draft:9" },
        },
      ],
    };
    const reloadedWorkspace = {
      ...inTripWorkspace,
      saved_scenarios: [...inTripWorkspace.saved_scenarios, revision],
    };
    const plannerSessionReply = {
      trip_id: "trip-leisure-kyoto-draft",
      session_state_id: "session-state:kyoto-spring",
      conversation_id: "planner-conversation:test",
      resumed_at: null,
      session: inTripWorkspace.session,
      planner_panel_state: inTripWorkspace.planner_panel_state,
      planner_memory: inTripWorkspace.planner_memory,
      available_tools: [],
      activity_log: [],
      messages: [],
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    mockedUpdateWorkspacePlanningMode.mockResolvedValue(inTripWorkspace);
    mockedSubmitInTripPlannerEvent.mockResolvedValue(plannerSessionReply);
    mockedFetchWorkspace.mockResolvedValue(reloadedWorkspace);

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "How should the planner work?" })).toBeInTheDocument();
    });
    await user.click(screen.getByRole("radio", { name: /In-trip/ }));

    const inTripForm = () => within(screen.getByTestId("in-trip-event-form"));
    await waitFor(() => {
      expect(inTripForm().getByTestId("in-trip-event-submit")).toBeInTheDocument();
    });
    await user.type(
      inTripForm().getByLabelText("What happened"),
      "A museum closed so the afternoon plan needs to change."
    );
    await user.click(inTripForm().getByTestId("in-trip-event-submit"));

    await waitFor(() => {
      expect(mockedSubmitInTripPlannerEvent).toHaveBeenCalledTimes(1);
    });
    expect(mockedSubmitInTripPlannerEvent.mock.calls[0][0]).toBe("trip-leisure-kyoto-draft");
    expect(mockedSubmitInTripPlannerEvent.mock.calls[0][1].session_state_id).toBe(
      "session-state:kyoto-spring"
    );
    expect(mockedSubmitInTripPlannerEvent.mock.calls[0][1].summary).toContain("museum closed");

    await user.click(screen.getByText("Planning details"));
    await waitFor(() => {
      expect(screen.getByText("In-trip revision after museum closure")).toBeInTheDocument();
    });
    expect(screen.getAllByRole("button", { name: "Use this idea" }).length).toBeGreaterThan(0);
  });

  it("does not show the in-trip disruption form outside in-trip mode", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "How should the planner work?" })).toBeInTheDocument();
    });
    expect(screen.queryByTestId("in-trip-event-form")).not.toBeInTheDocument();
  });

  it.each([
    { status: 503, message: "Temporary outage", replaysOriginal: true },
    { status: 400, message: "Refresh the page and try again.", replaysOriginal: false },
  ])("retries an unchanged in-trip draft safely after a $status", async ({ status, message, replaysOriginal }) => {
    const user = userEvent.setup();
    const inTripWorkspace = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        selected_planning_mode: "in-trip" as const,
      },
    };
    const switchedWorkspace = {
      ...inTripWorkspace,
      session: {
        ...inTripWorkspace.session,
        current_saved_scenario_id: "saved-scenario:osaka-fallback",
      },
    };
    mockedSetWorkspaceActiveSavedScenario.mockResolvedValue(switchedWorkspace);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    mockedUpdateWorkspacePlanningMode.mockResolvedValue(inTripWorkspace);
    mockedSubmitInTripPlannerEvent
      .mockRejectedValueOnce(new ApiClientError(message, { path: "/in-trip", status }))
      .mockResolvedValueOnce({
        trip_id: "trip-leisure-kyoto-draft",
        session_state_id: "session-state:kyoto-spring",
        conversation_id: "planner-conversation:test",
        resumed_at: null,
        session: inTripWorkspace.session,
        planner_panel_state: inTripWorkspace.planner_panel_state,
        planner_memory: inTripWorkspace.planner_memory,
        available_tools: [],
        activity_log: [],
        messages: [],
      });
    mockedFetchWorkspace.mockResolvedValue(inTripWorkspace);

    renderWorkspacePage();
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "How should the planner work?" })).toBeInTheDocument();
    });
    await user.click(screen.getByRole("radio", { name: /In-trip/ }));
    await waitFor(() =>
      expect(within(screen.getByTestId("in-trip-event-form")).getByTestId("in-trip-event-submit")).toBeInTheDocument()
    );

    const summary = "Ferry cancelled; need a new transfer plan.";
    const form = () => within(screen.getByTestId("in-trip-event-form"));
    await user.type(form().getByLabelText("What happened"), summary);
    await user.click(form().getByTestId("in-trip-event-submit"));
    await waitFor(() => {
      expect(form().getByRole("alert")).toHaveTextContent(message);
    });
    await user.click(screen.getByText("Planning details"));
    await user.click(await screen.findByRole("button", { name: "Use this idea" }));
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Osaka rainy-day fallback" }).closest("article")).toHaveClass(
        "scenario-card-active"
      );
    });
    await user.click(form().getByTestId("in-trip-event-submit"));
    await waitFor(() => {
      expect(mockedSubmitInTripPlannerEvent).toHaveBeenCalledTimes(2);
    });
    const [first, retry] = mockedSubmitInTripPlannerEvent.mock.calls.map(([, body]) => body);
    expect(first.affected_saved_scenario_id).not.toBe("saved-scenario:osaka-fallback");
    // A lost response replays the original; a definite rejection picks up the repaired workspace.
    expect(retry).toEqual(
      replaysOriginal
        ? first
        : { ...first, affected_saved_scenario_id: "saved-scenario:osaka-fallback" }
    );
  });

  it("uses a new trigger event id when the in-trip draft changes after a failed submit", async () => {
    const user = userEvent.setup();
    const inTripWorkspace = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        selected_planning_mode: "in-trip" as const,
      },
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    mockedUpdateWorkspacePlanningMode.mockResolvedValue(inTripWorkspace);
    mockedSubmitInTripPlannerEvent.mockRejectedValue(
      new ApiClientError("Temporary outage", { path: "/in-trip", status: 503 })
    );

    renderWorkspacePage();
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "How should the planner work?" })).toBeInTheDocument();
    });
    await user.click(screen.getByRole("radio", { name: /In-trip/ }));
    const form = () => within(screen.getByTestId("in-trip-event-form"));
    await waitFor(() => expect(form().getByTestId("in-trip-event-submit")).toBeInTheDocument());

    await user.type(form().getByLabelText("What happened"), "Initial ferry cancellation.");
    await user.click(form().getByTestId("in-trip-event-submit"));
    await waitFor(() => {
      expect(form().getByRole("alert")).toHaveTextContent("Temporary outage");
    });
    const firstId = mockedSubmitInTripPlannerEvent.mock.calls[0][1].trigger_event_id;

    await user.clear(form().getByLabelText("What happened"));
    await user.type(form().getByLabelText("What happened"), "Updated closure near the station.");
    await user.click(form().getByTestId("in-trip-event-submit"));
    await waitFor(() => {
      expect(mockedSubmitInTripPlannerEvent).toHaveBeenCalledTimes(2);
    });
    const secondId = mockedSubmitInTripPlannerEvent.mock.calls[1][1].trigger_event_id;
    expect(secondId).not.toBe(firstId);
  });

  it("shows server errors from the in-trip disruption form", async () => {
    const user = userEvent.setup();
    const inTripWorkspace = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        selected_planning_mode: "in-trip" as const,
      },
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    mockedUpdateWorkspacePlanningMode.mockResolvedValue(inTripWorkspace);
    mockedSubmitInTripPlannerEvent.mockRejectedValue(
      new ApiClientError(
        "The saved scenario must reference a scenario search. Reference ID: abc.",
        { path: "/api/planner/trip/in-trip-events", status: 400 }
      )
    );

    renderWorkspacePage();
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "How should the planner work?" })).toBeInTheDocument();
    });
    await user.click(screen.getByRole("radio", { name: /In-trip/ }));
    const form = () => within(screen.getByTestId("in-trip-event-form"));
    await waitFor(() => expect(form().getByTestId("in-trip-event-submit")).toBeInTheDocument());
    await user.type(form().getByLabelText("What happened"), "Unexpected venue closure downtown.");
    await user.click(form().getByTestId("in-trip-event-submit"));

    await waitFor(() => {
      expect(form().getByRole("alert")).toHaveTextContent(
        "The saved scenario must reference a scenario search."
      );
    });
  });

  it("does not let travellers activate a pending in-trip revision without a revised itinerary", async () => {
    const user = userEvent.setup();
    const inTripWorkspace = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        selected_planning_mode: "in-trip" as const,
      },
    };
    const pendingRevision = {
      saved_scenario_id: "saved-scenario:in-trip:closure-1",
      current_version_id: "saved-scenario:in-trip:closure-1-v1",
      tags: ["in-trip", "pending-replan"],
      versions: [
        {
          version_id: "saved-scenario:in-trip:closure-1-v1",
          title: "In-trip revision of Kyoto spring preferred refinement",
          label: "in_trip_revision",
          summary:
            "Pending replan for reported closure: National museum closed unexpectedly. (The event requires a revised in-trip scenario tied to the current saved plan.)",
          tags: ["pending-replan"],
          snapshot_refs: {},
        },
      ],
    };
    const reloadedWorkspace = {
      ...inTripWorkspace,
      saved_scenarios: [...inTripWorkspace.saved_scenarios, pendingRevision],
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    mockedUpdateWorkspacePlanningMode.mockResolvedValue(inTripWorkspace);
    mockedSubmitInTripPlannerEvent.mockImplementation(async (_tripId, payload) => ({
      trip_id: "trip-leisure-kyoto-draft",
      session_state_id: "session-state:kyoto-spring",
      conversation_id: "planner-conversation:test",
      resumed_at: null,
      session: inTripWorkspace.session,
      planner_panel_state: inTripWorkspace.planner_panel_state,
      planner_memory: inTripWorkspace.planner_memory,
      available_tools: [],
      activity_log: [],
      messages: [
        {
          message_id: "planner-msg:in-trip-1",
          role: "planner",
          content: "The event requires a revised in-trip scenario tied to the current saved plan.",
          created_at: "2026-04-12T10:00:00Z",
          refs: [pendingRevision.saved_scenario_id],
          tool_calls: [],
          structured_blocks: [
            {
              kind: "in_trip_turn",
              title: "In-trip adjustment",
              body: "",
              items: ["Complete the revised scenario and confirm it before replacing the current path."],
              hidden: false,
              metadata: {
                trigger_event_id: payload.trigger_event_id,
                saved_scenario_id: pendingRevision.saved_scenario_id,
                revision_output: { output_kind: "scenario_revision" },
                replanning_request: { replanning_kind: "scenario_revision" },
              },
            },
          ],
        },
      ],
    }));
    mockedFetchWorkspace.mockResolvedValue(reloadedWorkspace);

    renderWorkspacePage();
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "How should the planner work?" })).toBeInTheDocument();
    });
    await user.click(screen.getByRole("radio", { name: /In-trip/ }));
    const form = () => within(screen.getByTestId("in-trip-event-form"));
    await waitFor(() => expect(form().getByTestId("in-trip-event-submit")).toBeInTheDocument());
    await user.type(
      form().getByLabelText("What happened"),
      "National museum closed unexpectedly."
    );
    await user.click(form().getByTestId("in-trip-event-submit"));

    await waitFor(() => {
      expect(form().getByRole("status")).toHaveTextContent(/pending revision/i);
    });
    expect(form().getByRole("status")).not.toHaveTextContent(/Use this idea/i);

    await user.click(screen.getByText("Planning details"));
    const revisionCard = (
      await screen.findByRole("heading", {
        name: "In-trip revision of Kyoto spring preferred refinement",
      })
    ).closest("article");
    expect(revisionCard).not.toBeNull();
    expect(
      within(revisionCard!).queryByRole("button", { name: "Use this idea" })
    ).not.toBeInTheDocument();
    expect(within(revisionCard!).getByText(/no revised itinerary/i)).toBeInTheDocument();
    expect(mockedSetWorkspaceActiveSavedScenario).not.toHaveBeenCalled();
  });

  it("does not fall back to the disrupted route when an active in-trip revision has no revised itinerary", async () => {
    const user = userEvent.setup();
    const pendingRevision = {
      saved_scenario_id: "saved-scenario:in-trip:closure-active",
      current_version_id: "saved-scenario:in-trip:closure-active-v1",
      tags: ["in-trip", "pending-replan"],
      versions: [
        {
          version_id: "saved-scenario:in-trip:closure-active-v1",
          title: "In-trip revision of Kyoto spring preferred refinement",
          label: "in_trip_revision",
          summary: "Pending replan without a revised itinerary yet.",
          tags: ["pending-replan"],
          snapshot_refs: {},
        },
      ],
    };
    const pendingActiveWorkspace = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        selected_planning_mode: "in-trip" as const,
        current_saved_scenario_id: pendingRevision.saved_scenario_id,
      },
      saved_scenarios: [...workspacePayload.saved_scenarios, pendingRevision],
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(pendingActiveWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: pendingActiveWorkspace.session,
    });

    renderWorkspacePage();
    await waitFor(() => {
      expect(screen.getByRole("tab", { name: "Map" })).toBeInTheDocument();
    });
    await user.click(screen.getByRole("tab", { name: "Map" }));

    expect(await screen.findByRole("heading", { name: "Day plan is not ready yet" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Revised route is not ready yet" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /Trip rhythm and day sequence/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Kyoto spring preferred refinement" })).not.toBeInTheDocument();
  });

  it("allows activating an in-trip revision that references an eligible revised itinerary", async () => {
    const user = userEvent.setup();
    const inTripWorkspace = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        selected_planning_mode: "in-trip" as const,
      },
    };
    const readyRevision = {
      saved_scenario_id: "saved-scenario:in-trip:ready-1",
      current_version_id: "saved-scenario:in-trip:ready-1-v1",
      tags: ["in-trip"],
      versions: [
        {
          version_id: "saved-scenario:in-trip:ready-1-v1",
          title: "Revised Osaka rainy-day route",
          label: "in_trip_revision",
          summary: "Switched afternoon stops to the indoor Osaka fallback route.",
          tags: [],
          snapshot_refs: {
            itinerary_scenario_id: "scenario:trip-leisure-kyoto-draft:2",
          },
        },
      ],
    };
    const reloadedWorkspace = {
      ...inTripWorkspace,
      saved_scenarios: [...inTripWorkspace.saved_scenarios, readyRevision],
    };
    const activatedWorkspace = {
      ...reloadedWorkspace,
      session: {
        ...reloadedWorkspace.session,
        current_saved_scenario_id: readyRevision.saved_scenario_id,
      },
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    mockedUpdateWorkspacePlanningMode.mockResolvedValue(inTripWorkspace);
    mockedSubmitInTripPlannerEvent.mockImplementation(async (_tripId, payload) => ({
      trip_id: "trip-leisure-kyoto-draft",
      session_state_id: "session-state:kyoto-spring",
      conversation_id: "planner-conversation:test",
      resumed_at: null,
      session: inTripWorkspace.session,
      planner_panel_state: inTripWorkspace.planner_panel_state,
      planner_memory: inTripWorkspace.planner_memory,
      available_tools: [],
      activity_log: [],
      messages: [
        {
          message_id: "planner-msg:in-trip-ready",
          role: "planner",
          content: "Built a revised Osaka rainy-day route.",
          created_at: "2026-04-12T10:10:00Z",
          refs: [readyRevision.saved_scenario_id],
          tool_calls: [],
          structured_blocks: [
            {
              kind: "in_trip_turn",
              title: "In-trip adjustment",
              body: "",
              items: ["Confirm the revised route."],
              hidden: false,
              metadata: {
                trigger_event_id: payload.trigger_event_id,
                saved_scenario_id: readyRevision.saved_scenario_id,
                revision_output: { output_kind: "scenario_revision" },
                replanning_request: { replanning_kind: "scenario_revision" },
              },
            },
          ],
        },
      ],
    }));
    mockedFetchWorkspace.mockResolvedValue(reloadedWorkspace);
    mockedSetWorkspaceActiveSavedScenario.mockResolvedValue(activatedWorkspace);

    renderWorkspacePage();
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "How should the planner work?" })).toBeInTheDocument();
    });
    await user.click(screen.getByRole("radio", { name: /In-trip/ }));
    const form = () => within(screen.getByTestId("in-trip-event-form"));
    await waitFor(() => expect(form().getByTestId("in-trip-event-submit")).toBeInTheDocument());
    await user.type(form().getByLabelText("What happened"), "Heavy rain forced an indoor shift.");
    await user.click(form().getByTestId("in-trip-event-submit"));

    await waitFor(() => {
      expect(form().getByRole("status")).toHaveTextContent(
        "Saved a proposed revision under Saved ideas. Choose Use this idea when you are ready to switch."
      );
    });

    await user.click(screen.getByText("Planning details"));
    const revisionCard = (
      await screen.findByRole("heading", { name: "Revised Osaka rainy-day route" })
    ).closest("article");
    expect(revisionCard).not.toBeNull();
    await user.click(within(revisionCard!).getByRole("button", { name: "Use this idea" }));

    await waitFor(() => {
      expect(mockedSetWorkspaceActiveSavedScenario).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        readyRevision.saved_scenario_id
      );
    });
  });

  it.each([
    {
      name: "disruptive day-segment delay",
      triggerKind: "delay",
      severity: "disruptive",
      replanningKind: "ignore",
      outputKind: "status_note",
      expectedNotice: /No saved revision was created/i,
    },
    {
      name: "budget-drift report",
      triggerKind: "budget_drift",
      severity: "disruptive",
      replanningKind: "rerank",
      outputKind: "reranked_options",
      expectedNotice: /refreshed alternatives.*No saved revision was created/i,
    },
    {
      name: "informational closure report",
      triggerKind: "closure",
      severity: "informational",
      replanningKind: "ignore",
      outputKind: "status_note",
      expectedNotice: /No saved revision was created/i,
    },
  ])(
    "does not claim a revision was saved when a $name creates no saved idea",
    async ({ triggerKind, severity, replanningKind, outputKind, expectedNotice }) => {
      const user = userEvent.setup();
      const inTripWorkspace = {
        ...workspacePayload,
        session: {
          ...workspacePayload.session,
          selected_planning_mode: "in-trip" as const,
        },
      };
      mockedUseLoaderData.mockReturnValue({
        workspace: Promise.resolve(workspacePayload),
        trips: Promise.resolve(tripComparisonPayload),
      });
      mockedUpdateWorkspacePlanningMode.mockResolvedValue(inTripWorkspace);
      mockedSubmitInTripPlannerEvent.mockImplementation(async (_tripId, payload) => ({
        trip_id: "trip-leisure-kyoto-draft",
        session_state_id: "session-state:kyoto-spring",
        conversation_id: "planner-conversation:test",
        resumed_at: null,
        session: inTripWorkspace.session,
        planner_panel_state: inTripWorkspace.planner_panel_state,
        planner_memory: inTripWorkspace.planner_memory,
        available_tools: [],
        activity_log: [],
        messages: [
          {
            message_id: `planner-msg:${triggerKind}`,
            role: "planner",
            content: "Recorded in-trip event without saving a revised scenario.",
            created_at: "2026-04-12T10:05:00Z",
            refs: [],
            tool_calls: [],
            structured_blocks: [
              {
                kind: "in_trip_turn",
                title: "In-trip adjustment",
                body: "",
                items: ["Keep monitoring or refresh alternatives."],
                hidden: false,
                metadata: {
                  trigger_event_id: payload.trigger_event_id,
                  saved_scenario_id: null,
                  revision_output: { output_kind: outputKind },
                  replanning_request: { replanning_kind: replanningKind },
                },
              },
            ],
          },
        ],
      }));
      mockedFetchWorkspace.mockResolvedValue(inTripWorkspace);

      renderWorkspacePage();
      await waitFor(() => {
        expect(screen.getByRole("heading", { name: "How should the planner work?" })).toBeInTheDocument();
      });
      await user.click(screen.getByRole("radio", { name: /In-trip/ }));
      const form = () => within(screen.getByTestId("in-trip-event-form"));
      await waitFor(() => expect(form().getByTestId("in-trip-event-submit")).toBeInTheDocument());

      await user.selectOptions(form().getByLabelText("Kind of change"), triggerKind);
      await user.selectOptions(form().getByLabelText("Severity"), severity);
      await user.selectOptions(form().getByLabelText("Scope"), "day_segment");
      await user.type(form().getByLabelText("What happened"), `Reported ${triggerKind} update.`);
      await user.click(form().getByTestId("in-trip-event-submit"));

      await waitFor(() => {
        expect(form().getByRole("status")).toHaveTextContent(expectedNotice);
      });
      expect(form().getByRole("status")).not.toHaveTextContent(/Saved a proposed revision/i);
      expect(form().getByRole("status")).not.toHaveTextContent(/Use this idea/i);
    }
  );

  it("does not prompt Use this idea when a reported revision is missing from the refreshed workspace", async () => {
    const user = userEvent.setup();
    const inTripWorkspace = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        selected_planning_mode: "in-trip" as const,
      },
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    mockedUpdateWorkspacePlanningMode.mockResolvedValue(inTripWorkspace);
    mockedSubmitInTripPlannerEvent.mockImplementation(async (_tripId, payload) => ({
      trip_id: "trip-leisure-kyoto-draft",
      session_state_id: "session-state:kyoto-spring",
      conversation_id: "planner-conversation:test",
      resumed_at: null,
      session: inTripWorkspace.session,
      planner_panel_state: inTripWorkspace.planner_panel_state,
      planner_memory: inTripWorkspace.planner_memory,
      available_tools: [],
      activity_log: [],
      messages: [
        {
          message_id: "planner-msg:in-trip-missing-saved",
          role: "planner",
          content: "The event requires a revised in-trip scenario tied to the current saved plan.",
          created_at: "2026-04-12T10:15:00Z",
          refs: ["saved-scenario:in-trip:not-yet-refreshed"],
          tool_calls: [],
          structured_blocks: [
            {
              kind: "in_trip_turn",
              title: "In-trip adjustment",
              body: "",
              items: ["Complete the revised scenario and confirm it before replacing the current path."],
              hidden: false,
              metadata: {
                trigger_event_id: payload.trigger_event_id,
                saved_scenario_id: "saved-scenario:in-trip:not-yet-refreshed",
                revision_output: { output_kind: "scenario_revision" },
                replanning_request: { replanning_kind: "scenario_revision" },
              },
            },
          ],
        },
      ],
    }));
    mockedFetchWorkspace.mockResolvedValue(inTripWorkspace);

    renderWorkspacePage();
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "How should the planner work?" })).toBeInTheDocument();
    });
    await user.click(screen.getByRole("radio", { name: /In-trip/ }));
    const form = () => within(screen.getByTestId("in-trip-event-form"));
    await waitFor(() => expect(form().getByTestId("in-trip-event-submit")).toBeInTheDocument());
    await user.type(form().getByLabelText("What happened"), "Bridge closed unexpectedly.");
    await user.click(form().getByTestId("in-trip-event-submit"));

    await waitFor(() => {
      expect(form().getByRole("status")).toHaveTextContent(/pending revision/i);
    });
    expect(form().getByRole("status")).not.toHaveTextContent(/Use this idea/i);
  });

  it("shows the pending replan note on an active legacy pending revision card and clears notices across trip switches", async () => {
    const user = userEvent.setup();
    const pendingRevision = {
      saved_scenario_id: "saved-scenario:in-trip:legacy-active",
      current_version_id: "saved-scenario:in-trip:legacy-active-v1",
      tags: ["in-trip", "pending-replan"],
      versions: [
        {
          version_id: "saved-scenario:in-trip:legacy-active-v1",
          title: "Legacy active pending revision",
          label: "in_trip_revision",
          summary: "Pending replan without an itinerary.",
          tags: ["pending-replan"],
          snapshot_refs: {},
        },
      ],
    };
    const tripOneWorkspace = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        selected_planning_mode: "in-trip" as const,
        current_saved_scenario_id: pendingRevision.saved_scenario_id,
      },
      saved_scenarios: [...workspacePayload.saved_scenarios, pendingRevision],
    };
    const tripTwoWorkspace = {
      ...workspacePayload,
      trip_record: {
        ...workspacePayload.trip_record,
        trip: {
          ...workspacePayload.trip_record.trip,
          trip_id: "trip-leisure-osaka-second",
          title: "Osaka second trip",
        },
      },
      session: {
        ...workspacePayload.session,
        selected_planning_mode: "in-trip" as const,
      },
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(tripOneWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: tripOneWorkspace.session,
    });
    mockedSubmitInTripPlannerEvent.mockImplementation(async (_tripId, payload) => ({
      trip_id: "trip-leisure-kyoto-draft",
      session_state_id: "session-state:kyoto-spring",
      conversation_id: "planner-conversation:test",
      resumed_at: null,
      session: tripOneWorkspace.session,
      planner_panel_state: tripOneWorkspace.planner_panel_state,
      planner_memory: tripOneWorkspace.planner_memory,
      available_tools: [],
      activity_log: [],
      messages: [
        {
          message_id: "planner-msg:in-trip-budget",
          role: "planner",
          content: "Recorded budget drift.",
          created_at: "2026-04-12T10:20:00Z",
          refs: [],
          tool_calls: [],
          structured_blocks: [
            {
              kind: "in_trip_turn",
              title: "In-trip adjustment",
              body: "",
              items: ["Refresh alternatives."],
              hidden: false,
              metadata: {
                trigger_event_id: payload.trigger_event_id,
                saved_scenario_id: null,
                revision_output: { output_kind: "reranked_options" },
                replanning_request: { replanning_kind: "rerank" },
              },
            },
          ],
        },
      ],
    }));
    mockedFetchWorkspace.mockResolvedValue(tripOneWorkspace);

    const view = renderWorkspacePage();
    await waitFor(() => {
      expect(screen.getByTestId("in-trip-event-form")).toBeInTheDocument();
    });

    await user.click(screen.getByText("Planning details"));
    const activeRevisionCard = (
      await screen.findByRole("heading", { name: "Legacy active pending revision" })
    ).closest("article");
    expect(activeRevisionCard).not.toBeNull();
    expect(activeRevisionCard).toHaveClass("scenario-card-active");
    expect(within(activeRevisionCard!).getByText(/no revised itinerary/i)).toBeInTheDocument();
    expect(
      within(activeRevisionCard!).queryByRole("button", { name: "Use this idea" })
    ).not.toBeInTheDocument();

    const form = () => within(screen.getByTestId("in-trip-event-form"));
    await user.selectOptions(form().getByLabelText("Kind of change"), "budget_drift");
    await user.type(form().getByLabelText("What happened"), "Hotel prices jumped overnight.");
    await user.click(form().getByTestId("in-trip-event-submit"));
    await waitFor(() => {
      expect(form().getByRole("status")).toHaveTextContent(/No saved revision was created/i);
    });

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(tripTwoWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });
    view.rerender(
      <TestMemoryRouter>
        <WorkspacePage />
      </TestMemoryRouter>
    );
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Osaka second trip" })).toBeInTheDocument();
    });
    expect(form().queryByRole("status")).not.toBeInTheDocument();
  });

  it("shows a decision answer when its activity displaces the oldest event", async () => {
    const activityLog = Array.from({ length: 50 }, (_, index) => ({
      activity_event_id: `activity:existing:${index}`,
      occurred_at: new Date(Date.UTC(2026, 3, 12, 9, 0, -index)).toISOString(),
      event_kind: "planner_message",
      summary: "Existing activity",
    }));
    const fullWorkspace = { ...workspacePayload, activity_log: activityLog };
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(fullWorkspace) });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      activity_log: activityLog,
    });
    mockedAnswerPlannerDecision.mockResolvedValue({
      ...fullWorkspace,
      session: { ...fullWorkspace.session, pending_decisions: [] },
      planner_panel_state: { ...fullWorkspace.planner_panel_state, pending_decisions: [] },
      activity_log: [
        {
          activity_event_id: "activity:answer",
          occurred_at: "2026-04-12T09:01:00Z",
          event_kind: "decision_recorded",
          summary: "Recorded the Kyoto baseline decision.",
        },
        ...activityLog.slice(0, -1),
      ],
    });
    renderWorkspacePage();
    const choice = await waitFor(() => {
      const button = getPlannerHost().shadowRoot?.querySelector<HTMLButtonElement>(
        '[data-planner-decision-choice="Keep the current direction."]'
      );
      expect(button).toBeTruthy();
      return button!;
    });
    await userEvent.setup().click(choice);
    expect(mockedAnswerPlannerDecision).toHaveBeenCalledWith(
      "trip-leisure-kyoto-draft",
      "decision:save-baseline",
      "Keep the current direction."
    );

    await screen.findByText("Recorded the Kyoto baseline decision.");
  });

  it("submits planner conversation turns through the trip-scoped planner API", async () => {
    const user = userEvent.setup();
    const nextPlannerSession = {
      ...plannerSessionPayload,
      messages: [
        ...plannerSessionPayload.messages,
        {
          message_id: "planner-action:trip-leisure-kyoto-draft:user-2",
          role: "user",
          content: "Keep Uji, but reduce transfer pressure.",
          created_at: "2026-04-12T06:15:00+00:00",
          refs: ["session:trip-leisure-kyoto-draft"],
          tool_calls: [],
          structured_blocks: [
            {
              kind: "traveler_input_summary",
              title: "Traveler input summary",
              body: "Key details pulled out of the traveler message.",
              items: ["Preferences: Keep Uji, reduce transfer pressure"],
              metadata: {
                preferences: ["Keep Uji, but reduce transfer pressure"],
              },
              hidden: false,
            },
          ],
        },
        {
          message_id: "planner-action:trip-leisure-kyoto-draft:planner-2",
          role: "planner",
          content: "Keep the Uji day trip and compare fewer evening moves before the next checkpoint.",
          created_at: "2026-04-12T06:16:00+00:00",
          refs: ["session:trip-leisure-kyoto-draft", "scenario:trip-leisure-kyoto-draft:1"],
          turn_metadata: {
            plan_maturity: "coherent_plan",
            task_class: "route_comparison",
            visible_response_blocks: [
              {
                kind: "next_steps",
                title: "Next planning moves",
                items: ["Compare fewer evening moves.", "Preserve Uji as the baseline day trip."],
              },
            ],
            debug_routing_details: {
              runtime_mode: "fallback",
              runtime_provider: null,
            },
          },
          structured_blocks: [
            {
              kind: "summary",
              title: "Planner summary",
              body: "Keep the Uji day trip and reduce evening movement.",
              items: ["Preserve the preferred Kyoto baseline."],
              metadata: {},
              hidden: false,
            },
            {
              kind: "question",
              title: "Questions to settle",
              body: "",
              items: ["How much evening variety should the route preserve?"],
              metadata: {},
              hidden: false,
            },
            {
              kind: "decision",
              title: "Open decisions",
              body: "",
              items: ["Should the current Kyoto route become the saved baseline?"],
              metadata: {
                decision_ids: ["decision:save-baseline"],
              },
              hidden: false,
            },
            {
              kind: "route_option",
              title: "Route options in view",
              body: "",
              items: ["Kyoto base with Uji day trip: Balanced Kyoto culture baseline"],
              metadata: {
                option_ids: ["scenario:trip-leisure-kyoto-draft:1"],
              },
              hidden: false,
            },
            {
              kind: "comparison",
              title: "Comparison frame",
              body: "",
              items: [
                "Kyoto baseline has fewer transfers; Osaka fallback has more evening variety.",
              ],
              metadata: {},
              hidden: false,
            },
            {
              kind: "saved_note",
              title: "Saved planning notes",
              body: "",
              items: ["Traveler wants Uji preserved unless it creates a transfer-heavy evening."],
              metadata: {},
              hidden: false,
            },
            {
              kind: "rejected_option",
              title: "Ideas not moving forward",
              body: "",
              items: ["Skip the Osaka-heavy night route for now."],
              metadata: {},
              hidden: false,
            },
            {
              kind: "next_action",
              title: "Next actions",
              body: "",
              items: ["Compare fewer evening moves.", "Preserve Uji as the baseline day trip."],
              metadata: {},
              hidden: false,
            },
            {
              kind: "debug",
              title: "Planner diagnostics",
              body: "Routing details and tool traces are hidden from the normal traveler view.",
              items: [],
              metadata: {
                routing: {
                  runtime_mode: "fallback",
                },
              },
              hidden: true,
            },
          ],
          tool_calls: [
            {
              tool_name: "read_workspace_state",
              status: "succeeded",
              summary: "Read the current workspace state.",
              mutates_state: false,
              refs: ["session:trip-leisure-kyoto-draft"],
              output: {},
            },
          ],
        },
      ],
    } satisfies PlannerSessionResponse;
    mockedSubmitPlannerTurn.mockResolvedValue(nextPlannerSession);

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByText("Can you summarize what I should compare next?")).toBeInTheDocument();
    });

    await user.type(screen.getByLabelText("Message the planner"), "Keep Uji, but reduce transfer pressure.");
    await user.click(screen.getByRole("button", { name: "Send message" }));

    await waitFor(() => {
      expect(mockedSubmitPlannerTurn).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        "Keep Uji, but reduce transfer pressure.",
        [
          {
            tool_name: "build_daily_menu",
            arguments: {
              commercial_target: 0.5,
              time_budget_minutes: 360,
            },
          },
        ]
      );
    });
    await waitFor(() => {
      expect(
        screen.getByText("Keep the Uji day trip and compare fewer evening moves before the next checkpoint.")
      ).toBeInTheDocument();
    });
    expect(screen.getByText("coherent plan")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Next step" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Options considered" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Tradeoffs" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Saved notes" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Rejected options" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Open questions" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Decisions to make" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Summary" })).toBeInTheDocument();
    expect(screen.getByText("Traveler input summary")).toBeInTheDocument();
    expect(screen.getByText("Compare fewer evening moves.")).toBeInTheDocument();
    expect(screen.getByText("Traveler wants Uji preserved unless it creates a transfer-heavy evening.")).toBeInTheDocument();
    expect(screen.getByText("Skip the Osaka-heavy night route for now.")).toBeInTheDocument();
    expect(screen.queryByText("Planner diagnostics")).not.toBeInTheDocument();
    expect(screen.queryByText("read_workspace_state: Read the current workspace state.")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Diagnostics" }));
    expect(screen.getByText("Planner diagnostics")).toBeInTheDocument();
    expect(screen.getByText("read_workspace_state: Read the current workspace state.")).toBeInTheDocument();
    expect(screen.getByLabelText("Message the planner")).toHaveValue("");
  });

  it("sends the stored source mix with planner turns; there is no slider to change it (issue 1844)", async () => {
    const user = userEvent.setup();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        inventory_summary: {
          ...workspacePayload.inventory_summary,
          runtime_state: {
            ...workspacePayload.inventory_summary.runtime_state,
            commerciality_preference: 0.25,
          },
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await user.type(await screen.findByLabelText("Message the planner"), "Build a balanced day menu.");
    expect(screen.queryByLabelText("Commercial source mix target")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Send message" }));

    await waitFor(() => {
      expect(mockedSubmitPlannerTurn).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        "Build a balanced day menu.",
        [
          {
            tool_name: "build_daily_menu",
            arguments: {
              commercial_target: 0.25,
              time_budget_minutes: 360,
            },
          },
        ]
      );
    });
  });

  it("fills traveler-friendly prompt suggestions into the planner message box", async () => {
    const user = userEvent.setup();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Summarize decisions" })).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Summarize decisions" }));

    expect(screen.getByLabelText("Message the planner")).toHaveValue(
      "Summarize what we have decided, what is still open, and what you recommend next."
    );
  });

  it("offers natural input starts for notes, decisions, checklist items, and follow-up questions", async () => {
    const user = userEvent.setup();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Save a note" })).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Record decision" }));
    expect(screen.getByLabelText("Message the planner")).toHaveValue("I decided to ");

    await user.click(screen.getByRole("button", { name: "Update checklist" }));
    expect(screen.getByLabelText("Message the planner")).toHaveValue(
      "Add this to my planning checklist: "
    );

    await user.click(screen.getByRole("button", { name: "Save a note" }));
    expect(screen.getByLabelText("Message the planner")).toHaveValue(
      "Please remember this for later: "
    );
  });

  it("labels the planner panel as deterministic fallback when runtime metadata is absent", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByLabelText("Planner availability")).toBeInTheDocument();
    });

    const runtime = screen.getByLabelText("Planner availability");
    expect(within(runtime).getByText("Guided planner")).toHaveClass(
      "planner-runtime-pill--fallback"
    );
    expect(within(runtime).getByText("Planning guide")).toBeInTheDocument();
  });

  it("merges fetched planner session state into the workspace surface", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });
    mockedFetchPlannerSession.mockResolvedValueOnce({
      ...plannerSessionPayload,
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        planner_behavior: {
          ...workspacePayload.planner_panel_state.planner_behavior,
          runtime_status: "ready",
          runtime_mode: "model",
          runtime_label: "Model-backed planner",
          runtime_summary: "Planner model configuration is active for this workspace.",
        },
      },
      activity_log: [
        {
          activity_event_id: "activity:session-refresh",
          occurred_at: "2026-04-12T07:09:00+00:00",
          event_kind: "planner_session_loaded",
          summary: "Planner session loaded model-backed workspace context.",
        },
      ],
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByLabelText("Planner availability")).toBeInTheDocument();
    });

    const runtime = screen.getByLabelText("Planner availability");
    await waitFor(() => {
      expect(within(runtime).getByText("AI-assisted planner")).toHaveClass(
        "planner-runtime-pill--ready"
      );
    });
    expect(screen.getByText("Planner session loaded model-backed workspace context.")).toBeInTheDocument();
  });

  it("labels the planner panel as model-backed when runtime metadata reports a configured model", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        planner_panel_state: {
          ...workspacePayload.planner_panel_state,
          planner_behavior: {
            ...workspacePayload.planner_panel_state.planner_behavior,
            runtime_status: "ready",
            runtime_mode: "model",
            runtime_label: "Model-backed planner",
            runtime_summary: "Planner model configuration is active for this workspace.",
          },
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByLabelText("Planner availability")).toBeInTheDocument();
    });

    const runtime = screen.getByLabelText("Planner availability");
    expect(within(runtime).getByText("AI-assisted planner")).toHaveClass("planner-runtime-pill--ready");
    expect(within(runtime).getByText("Live assistance")).toBeInTheDocument();
  });

  it("updates the map surface when a different scenario preview is selected", async () => {
    const user = userEvent.setup();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Map");

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "2. Kyoto plus Osaka fallback" })).toBeInTheDocument();
    });

    expect(
      screen.getByRole("heading", { name: "Route sketch for Kyoto base with Uji day trip" })
    ).toBeInTheDocument();
    expect(screen.getAllByText("kyoto -> uji -> kyoto").length).toBeGreaterThan(0);
    await user.click(screen.getByRole("button", { name: "2. Kyoto plus Osaka fallback" }));

    expect(
      screen.getByRole("heading", { name: "Route sketch for Kyoto plus Osaka fallback" })
    ).toBeInTheDocument();
    expect(screen.getAllByText("kyoto -> osaka -> kyoto").length).toBeGreaterThan(0);
    expect(within(screen.getByLabelText("Route context map")).getAllByText("Osaka").length).toBeGreaterThan(0);

    expect(screen.getByText("88 / 100 planner score")).toBeInTheDocument();
    expect(screen.getAllByText("Higher-energy fallback with extra transfers").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Higher transfer load to preserve nightlife breadth.").length).toBeGreaterThan(0);

    expect(screen.getByRole("heading", { name: "Selected scenario affordances" })).toBeInTheDocument();
    expect(screen.getByText("Alternative scenario")).toBeInTheDocument();
    expect(screen.getByText("7 transfer checkpoint(s)")).toBeInTheDocument();
  });

  it("does not treat configured environment state as observed provider readiness", async () => {
    vi.stubEnv("VITE_GOOGLE_MAPS_BROWSER_API_KEY", "test-key");
    vi.stubEnv("VITE_GOOGLE_MAPS_PROVIDER_STATE", "ready");
    const user = userEvent.setup();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });

    const { container } = renderWorkspacePage();

    await selectWorkspaceTab("Map");

    await waitFor(() => {
      expect(screen.getByLabelText("Fallback option markers")).toBeInTheDocument();
    });

    expect(screen.queryByLabelText("Interactive map for Kyoto base with Uji day trip")).not.toBeInTheDocument();
    expect(screen.getByText("Schematic preview — not a live map")).toBeInTheDocument();
    expect(container.querySelector("iframe")).toBeNull();
    expect(screen.queryByTitle(/google maps/i)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Fallback option markers")).toBeInTheDocument();
    expect(screen.getByLabelText("Selected route option route drawing")).toHaveClass(
      "map-route-fallback"
    );
    expect(screen.getByLabelText("Map view confidence")).toHaveTextContent("Regional route review");
    expect(screen.getByLabelText("Schematic preview — not a live map")).toBeInTheDocument();
    expect(
      screen.getAllByText("Medium confidence: this is an approximate sketch from the current route stops.")
        .length
    ).toBeGreaterThan(0);
    expect(screen.queryByText("Google Maps JavaScript adapter")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /lodging marker: Osaka arrival buffer/ }));
    expect(screen.getAllByRole("heading", { name: "Osaka arrival buffer" }).length).toBeGreaterThan(0);
    await user.click(screen.getByRole("button", { name: /activity marker: Kyoto cultural anchor/ }));
    expect(screen.getAllByRole("heading", { name: "Kyoto cultural anchor" }).length).toBeGreaterThan(0);
    await user.click(screen.getByRole("button", { name: /policy marker: Route burden warning/ }));
    expect(screen.getByRole("heading", { name: "Route burden warning" })).toBeInTheDocument();
    expect(screen.getAllByText("Feasibility warning active").length).toBeGreaterThan(0);

    await user.click(screen.getByRole("button", { name: "2. Kyoto plus Osaka fallback" }));

    expect(screen.getByRole("heading", { name: "Route sketch for Kyoto plus Osaka fallback" })).toBeInTheDocument();
    expect(screen.getAllByText("Osaka").length).toBeGreaterThan(0);
  });

  it("uses the legacy embed API key env var as a compatibility fallback", async () => {
    vi.stubEnv("VITE_GOOGLE_MAPS_EMBED_API_KEY", "legacy-test-key");
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Map");

    await waitFor(() => {
      expect(screen.getByLabelText("Fallback option markers")).toBeInTheDocument();
    });

    expect(screen.getByLabelText("Map view confidence")).toHaveTextContent("Regional route review");
    expect(screen.queryByText("Google Maps JavaScript adapter")).not.toBeInTheDocument();
  });

  it("updates the dedicated comparison surfaces when scenario and trip selections change", async () => {
    const user = userEvent.setup();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Compare");

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Compare 2. Kyoto plus Osaka fallback" })).toBeInTheDocument();
    });

    expect(screen.getAllByText("Moderate travel friction with a clear cultural center of gravity.").length).toBeGreaterThan(0);
    await user.click(screen.getByRole("button", { name: "Compare 2. Kyoto plus Osaka fallback" }));

    await selectWorkspaceTab("Map");
    expect(
      screen.getByRole("heading", { name: "Route sketch for Kyoto plus Osaka fallback" })
    ).toBeInTheDocument();

    await selectWorkspaceTab("Compare");
    expect(screen.getAllByText("Osaka rainy-day fallback").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Higher transfer load to preserve nightlife breadth.").length).toBeGreaterThan(0);

    expect(screen.getByText("Tokyo client summit")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Compare with Seoul gallery weekend" }));
    expect(screen.getByText("Compared trip: Seoul")).toBeInTheDocument();
    expect(screen.getByText("Seoul gallery weekend is stored as a leisure trip with 1 traveler(s).")).toBeInTheDocument();
  });

  it("reveals raw proposal diagnostics only through advanced diagnostics", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        view_model: {
          user_summary: {
            trip_title: workspacePayload.trip_record.trip.title,
            trip_mode: "leisure",
            mode_label: "Leisure trip",
            status: "ready",
            headline: "Your trip plan is ready to review.",
            decided: ["2 saved scenario draft(s)"],
            uncertain: [],
          },
          next_step: {
            title: "Review and pick a scenario",
            summary:
              "Compare the saved scenarios and choose one to keep planning around.",
            action_label: "Open scenario comparison",
            action_target: "scenario-comparison",
            blocked: false,
          },
          panel_visibility: {
            show_budget_panel: true,
            show_policy_posture: true,
            show_proposal_panel: true,
            show_approval_readiness_panel: true,
          },
          policy_presentation: {
            active_policy_state: true,
            posture_label: "Ready for approval",
            approval_status_label: "Ready for approval",
            next_step_label: "Advance to approval",
            summary: "Policy evaluation passed and the approval packet is ready.",
          },
          business_summary: null,
          debug_state: {
            sections: {},
          },
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Options and readiness signals" })).toBeInTheDocument();
    });
    expect(screen.getByText("Advanced diagnostics")).toBeInTheDocument();
    expect(screen.queryByText("Proposal diagnostics")).not.toBeInTheDocument();
    expect(document.body.textContent ?? "").not.toContain("proposal_state_id");

    fireEvent.click(screen.getByText("Advanced diagnostics"));

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Proposal diagnostics" })).toBeInTheDocument();
    });
    expect(document.body.textContent ?? "").toContain("proposal_state_id");
  });

  it("closes advanced diagnostics when the workspace changes", async () => {
    const firstWorkspace: WorkspaceData = {
      ...workspacePayload,
      proposal_state: {
        ...workspacePayload.proposal_state,
        proposal_state_id: "proposal-state-first",
      },
    };
    const nextWorkspace: WorkspaceData = {
      ...workspacePayload,
      proposal_state: {
        ...workspacePayload.proposal_state,
        proposal_state_id: "proposal-state-next",
      },
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(firstWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });

    const { rerender } = renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByText("Advanced diagnostics")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByText("Advanced diagnostics"));
    await waitFor(() => {
      expect(document.body.textContent ?? "").toContain("proposal-state-first");
    });

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(nextWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });
    rerender(
      <TestMemoryRouter>
        <WorkspacePage />
      </TestMemoryRouter>
    );

    await waitFor(() => {
      const disclosure = document.querySelector(".workspace-debug-disclosure");
      expect(disclosure).not.toHaveAttribute("open");
    });
    expect(document.body.textContent ?? "").not.toContain("proposal-state-next");
  });

  it("shows an empty-state message when no route sequence is available", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        saved_scenarios: [],
        scenario_search: {
          ...workspacePayload.scenario_search,
          scenarios: [],
        },
        route_comparison: {
          ...workspacePayload.route_comparison,
          lead_scenario_id: null,
          scenarios: [],
        },
        runtime_scenario_comparison: {
          ...workspacePayload.runtime_scenario_comparison,
          lead_scenario_id: null,
          scenarios: [],
        },
        planner_panel_state: {
          ...workspacePayload.planner_panel_state,
          option_set: {
            ...workspacePayload.planner_panel_state.option_set,
            title: "Planner workspace bootstrap",
            purpose: "workspace_bootstrap",
            options: [
              {
                option_id: "bootstrap:keep-frame",
                kind: "trip_setup",
                label: "Keep the current trip frame narrow",
                summary: "Use the current trip shell as the first planner boundary.",
                drawbacks: ["You may need another pass if the trip should span more regions."],
                explanation: ["Best when the user wants to iterate later."],
              },
            ],
          },
          pending_decisions: [],
          outputs: [
            {
              output_id: "output:bootstrap-ready",
              title: "Workspace bootstrap is ready",
              body: "The workspace has enough persisted trip context to mount the planner surface.",
              tags: ["bootstrap"],
            },
          ],
        },
      }),
      trips: Promise.resolve([tripComparisonPayload[0]]),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Map");
    await waitFor(() => {
      expect(screen.getByText("Day plan is not ready yet")).toBeInTheDocument();
    });
    expect(
      screen.getByText(
        "Ask the planner to compare routes or draft a first sequence of stops."
      )
    ).toBeInTheDocument();
    await selectWorkspaceTab("Plan");
    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });
  });

  it("renders the fallback map state and compact review copy on small screens", async () => {
    stubMatchMedia(true);
    vi.stubEnv("VITE_GOOGLE_MAPS_BROWSER_API_KEY", "");
    vi.stubEnv("VITE_GOOGLE_MAPS_EMBED_API_KEY", "");
    vi.stubEnv("VITE_GOOGLE_MAPS_PROVIDER_STATE", "missing");
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Compare");
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Compact route tradeoffs" })).toBeInTheDocument();
    });

    expect(screen.getByText("Compact review keeps route, day plan, and next choices close together.")).toBeInTheDocument();
    await selectWorkspaceTab("Map");
    await waitFor(() => {
      expect(screen.getByLabelText("Map view confidence")).toHaveTextContent("Regional route review");
    });
    expect(
      screen.getAllByText("Medium confidence: this is an approximate sketch from the current route stops.")
        .length
    ).toBeGreaterThan(0);
    expect(screen.queryByText(/Google Maps JavaScript is not configured in this environment/)).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Compact day-by-day review" })).toBeInTheDocument();
  });

  it("renders a loading fallback state while the provider adapter is initializing", async () => {
    vi.stubEnv("VITE_GOOGLE_MAPS_BROWSER_API_KEY", "test-key");
    vi.stubEnv("VITE_GOOGLE_MAPS_PROVIDER_STATE", "loading");
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Map");

    await waitFor(() => {
      expect(screen.getByLabelText("Map view confidence")).toHaveTextContent("Regional route review");
    });

    expect(screen.queryByText(/Google Maps JavaScript is loading/)).not.toBeInTheDocument();
    expect(within(screen.getByLabelText("Route context map")).getAllByText("Kyoto").length).toBeGreaterThan(0);
  });

  it("renders a provider-error fallback state and keeps route context visible", async () => {
    vi.stubEnv("VITE_GOOGLE_MAPS_BROWSER_API_KEY", "test-key");
    vi.stubEnv("VITE_GOOGLE_MAPS_PROVIDER_STATE", "error");
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Map");

    await waitFor(() => {
      expect(screen.getByLabelText("Map view confidence")).toHaveTextContent("Regional route review");
    });

    expect(screen.queryByText(/failed to load/)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Fallback option markers")).toBeInTheDocument();
    expect(within(screen.getByLabelText("Route context map")).getAllByText("Kyoto").length).toBeGreaterThan(0);
  });

  it("renders a sparse-route fallback state and keeps map context visible", async () => {
    vi.stubEnv("VITE_GOOGLE_MAPS_BROWSER_API_KEY", "test-key");
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        route_comparison: {
          ...workspacePayload.route_comparison,
          scenarios: workspacePayload.route_comparison.scenarios.map((scenario) =>
            scenario.scenario_id === "scenario:trip-leisure-kyoto-draft:1"
              ? {
                  ...scenario,
                  route_sequence: ["kyoto"],
                  route_summary: "kyoto",
                }
              : scenario
          ),
        },
        runtime_scenario_comparison: {
          ...workspacePayload.runtime_scenario_comparison,
          scenarios: workspacePayload.runtime_scenario_comparison.scenarios.map((scenario) =>
            scenario.scenario_id === "scenario:trip-leisure-kyoto-draft:1"
              ? {
                  ...scenario,
                  route_sequence: ["kyoto"],
                  route_summary: "kyoto",
                }
              : scenario
          ),
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Map");

    await waitFor(() => {
      expect(
        screen.getAllByText("Low confidence: the route needs more stops before the map can show its shape.")
          .length
      ).toBeGreaterThan(0);
    });

    expect(screen.queryByText(/needs at least an origin and destination/)).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Route sketch for Kyoto base with Uji day trip" })).toBeInTheDocument();
    expect(within(screen.getByLabelText("Route context map")).getAllByText("Kyoto").length).toBeGreaterThan(0);
  });

  it("renders an explicit empty state when runtime scenarios are unavailable", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        route_comparison: {
          ...workspacePayload.route_comparison,
          lead_scenario_id: null,
          scenarios: [],
        },
        runtime_scenario_comparison: {
          ...workspacePayload.runtime_scenario_comparison,
          lead_scenario_id: null,
          scenarios: [],
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Compare");
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Review route tradeoffs" })).toBeInTheDocument();
    });

    expect(screen.queryByLabelText("Scenario review board")).not.toBeInTheDocument();
    expect(
      screen.getByText("No route has been measured for this trip, so there is nothing to compare.")
    ).toBeInTheDocument();
  });

  it("shows an unmeasured connection count and unchecked availability as such (issue 1839)", async () => {
    const [first] = workspacePayload.route_comparison.scenarios;
    const unmeasured = {
      ...first,
      availability_checked: false,
      metrics: { ...first.metrics, transfers: null },
      delta: { ...first.delta, transfers_delta: null },
    };
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        route_comparison: { ...workspacePayload.route_comparison, scenarios: [unmeasured] },
        runtime_scenario_comparison: {
          ...workspacePayload.runtime_scenario_comparison,
          scenarios: [unmeasured],
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Compare");

    const board = await screen.findByLabelText("Scenario review board");
    expect(board).toHaveTextContent("Not measured");
    expect(board).toHaveTextContent("Availability not checked with a provider");
    expect(board).not.toHaveTextContent("Ready to review");
    expect(board.textContent ?? "").not.toMatch(/Transfers\s*null/);
  });

  it("says why Compare is empty when the destination could not be located (issue 1827)", async () => {
    const summary =
      "Without a location for Zzqxwv the planner cannot measure a route or travel time, so Compare has nothing to show.";
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        runtime_state: { status: "empty", title: "The planner could not locate Zzqxwv", summary },
        route_comparison: { ...workspacePayload.route_comparison, lead_scenario_id: null, scenarios: [] },
        runtime_scenario_comparison: {
          ...workspacePayload.runtime_scenario_comparison,
          lead_scenario_id: null,
          scenarios: [],
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Compare");

    expect(await screen.findByText(summary)).toBeInTheDocument();
    expect(screen.queryByLabelText("Scenario review board")).not.toBeInTheDocument();
  });

  it("shows created-trip metadata even when the workspace has no seeded scenario state yet", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: {
          trip: {
            ...workspacePayload.trip_record.trip,
            trip_id: "trip-chicago-kickoff",
            title: "Chicago kickoff",
            summary: "Get into the workspace quickly.",
            mode: "business",
            trip_frame: {
              start_date: null,
              end_date: null,
              duration_days: null,
              primary_regions: ["Chicago"],
            },
          },
          artifact_refs: {
            saved_scenario_ids: [],
            scenario_search_id: null,
            session_state_id: "session:trip-chicago-kickoff",
            budget_state_id: null,
          },
        },
        session: {
          ...workspacePayload.session,
          current_saved_scenario_id: null,
          active_budget_plan_id: null,
          pending_decisions: [],
        },
        saved_scenarios: [],
        scenario_search: {
          title: "Trip setup workspace",
          scenarios: [],
        },
        runtime_state: {
          status: "partial",
          title: "Workspace runtime is partially assembled",
          summary: "Add trip dates or duration to replace the bounded fallback with runtime bundle assembly.",
        },
        inventory_summary: {
          bundle_count: 0,
          bundles: [],
          notes: ["Trip dates or duration are still missing, so inventory assembly stays partial."],
          runtime_state: {
            status: "partial",
            title: "Runtime inventory is partially specified",
            summary: "Add trip dates or duration to replace the bounded fallback with runtime bundle assembly.",
          },
        },
        planner_panel_state: {
          ...workspacePayload.planner_panel_state,
          trip: {
            ...workspacePayload.planner_panel_state.trip,
            trip_id: "trip-chicago-kickoff",
            title: "Chicago kickoff",
            summary: "Get into the workspace quickly.",
            mode: "business",
            trip_frame: {
              start_date: null,
              end_date: null,
              duration_days: null,
              primary_regions: ["Chicago"],
              traveler_party: {
                kind: "team",
                traveler_count: 3,
                notes: "Customer kickoff",
              },
            },
          },
          option_set: {
            ...workspacePayload.planner_panel_state.option_set,
            purpose: "workspace_bootstrap",
            title: "Planner workspace bootstrap",
          },
          pending_decisions: [],
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getAllByRole("heading", { name: "Chicago kickoff" }).length).toBeGreaterThan(0);
    });

    expect(screen.getByText("Dates not set yet")).toBeInTheDocument();
    expect(screen.getByText("Duration not set yet")).toBeInTheDocument();
    expect(screen.getByText("Options need more trip detail")).toBeInTheDocument();
    expect(screen.getByText("The planner needs a little more trip detail before it can group options.")).toBeInTheDocument();
    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });
  });

  it("formats single persisted trip dates without shifting date-only values across time zones", async () => {
    expect(new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric" }).format(new Date("2026-05-04"))).toBe(
      "May 3",
    );

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: {
          ...workspacePayload.trip_record,
          trip: {
            ...workspacePayload.trip_record.trip,
            trip_id: "trip-chicago-arrival",
            title: "Chicago arrival",
            trip_frame: {
              ...workspacePayload.trip_record.trip.trip_frame,
              start_date: "2026-05-04",
              end_date: null,
            },
          },
        },
      }),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Chicago arrival" })).toBeInTheDocument();
    });

    expect(screen.getByText("May 4")).toBeInTheDocument();
    expect(screen.queryByText("2026-05-04")).not.toBeInTheDocument();
  });

  it("keeps the approval packet printable on a sanitized proposal state with a saved verdict", async () => {
    // Mirrors a default (non-debug) API load: `evaluation_result` and
    // `evaluation_result_status` are stripped, and `has_saved_verdict` is the only public
    // signal that a verdict was stored. Identifier/transport fields are kept only to satisfy
    // the shared payload type.
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state!,
          evaluation: { evaluation_result: null },
          summary: {
            submission_summary: "Proposal submitted to the policy engine.",
            approval_ready: true,
            has_saved_verdict: true,
            comparable_count: 1,
            highlights: ["Policy constraints satisfied."],
            follow_up_status: "resolved",
            follow_up_title: "Approval-ready proposal",
            follow_up_summary:
              "Policy evaluation passed. Move the workspace packet into final approval handling.",
          },
        },
      }),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Policy compliant" })).toBeInTheDocument();
    });
    expect(
      screen.getByRole("button", { name: "Print / Export approval packet" })
    ).toBeEnabled();
    expect(
      screen.getByRole("button", { name: "Open approval packet from Policy tab" })
    ).toBeEnabled();
    expect(
      screen.queryByText("A saved policy verdict is required before an approval packet can be printed.")
    ).not.toBeInTheDocument();
  });

  it("displays unknown manager state after preparing a handoff and after reloading", async () => {
    const metadata = {
      status: "prepared" as const,
      prepared_at: "2026-10-03T12:00:00Z",
      source_snapshot_hash: "sha256:saved-facts",
      manager_submission_status: "unknown" as const,
      manager_decision: null,
    };
    const handoff = {
      action_url: "https://tpp.example/portal/handoff",
      method: "POST" as const,
      fields: { traveler_name: "Morgan Planner" },
      handoff: metadata,
    };
    const workspace: WorkspaceData = {
      ...workspacePayload,
      proposal_state: {
        ...workspacePayload.proposal_state!,
        evaluation: { evaluation_result: null },
        summary: { ...workspacePayload.proposal_state!.summary, has_saved_verdict: true },
        portal_handoff: { ...metadata, status: "eligible", prepared_at: null },
      },
    };
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspace) });
    mockedPrepareWorkspaceProposalHandoff.mockResolvedValue(handoff);
    const page = renderWorkspacePage();
    await selectWorkspaceTab("Policy");
    expect(screen.queryByRole("status", { name: "Approver portal handoff status" })).toBeNull();
    await completePortalAnswers();
    await userEvent.setup().click(screen.getByRole("button", { name: "Send to my approver" }));

    function assertUnknownManagerState() {
      const status = screen.getByRole("status", { name: "Approver portal handoff status" });
      expect(within(status).getByText("Handoff prepared.")).toBeInTheDocument();
      expect(within(status).getByText("Manager submission")).toBeInTheDocument();
      expect(within(status).getByText("Manager decision")).toBeInTheDocument();
      expect(within(status).getAllByText("Unknown")).toHaveLength(2);
      expect(within(status).getByText(/Complete and submit the request there/)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Open approval packet from Policy tab" })).toBeEnabled();
      expect(screen.queryByText(/Submitted for approval:/)).toBeNull();
    }

    await waitFor(assertUnknownManagerState);
    expect(mockedPrepareWorkspaceProposalHandoff).toHaveBeenCalledWith(workspace.trip_record.trip.trip_id, { destination_zip: "20001", booking_date: "2026-12-01" });
    expect(mockedSubmitTppPortalHandoff).toHaveBeenCalledWith(handoff);
    page.unmount();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspace,
        proposal_state: { ...workspace.proposal_state!, portal_handoff: metadata },
      }),
    });
    renderWorkspacePage();
    await selectWorkspaceTab("Policy");
    assertUnknownManagerState();
    expect(mockedPrepareWorkspaceProposalHandoff).toHaveBeenCalledTimes(1);
  });

  it("submits a reviewed request through the authenticated consumer route", async () => {
    const handoff = {
      status: "prepared" as const,
      prepared_at: "2026-10-03T12:00:00Z",
      source_snapshot_hash: "sha256:saved-facts",
      receipt_status: "current" as const,
      manager_submission_status: "unknown" as const,
      manager_decision: null,
    };
    const proposal = { ...workspacePayload.proposal_state!, portal_handoff: handoff };
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve({
      ...workspacePayload, proposal_state: proposal,
    }) });
    vi.mocked(submitWorkspacePortalHandoff).mockResolvedValue({
      summary: workspacePayload.proposal_state!.summary,
      proposal_state: { ...proposal, portal_handoff: {
        ...handoff, manager_submission_status: "pending_review",
      } },
    } as Awaited<ReturnType<typeof submitWorkspacePortalHandoff>>);
    renderWorkspacePage();
    await selectWorkspaceTab("Policy");
    await userEvent.setup().click(screen.getByRole("button", { name: "Submit reviewed request" }));
    expect(submitWorkspacePortalHandoff).toHaveBeenCalledWith(workspacePayload.trip_record.trip.trip_id);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Submit reviewed request" })).toBeNull());
  });

  it("does not post a delayed handoff after leaving the workspace", async () => {
    const pending = deferred<WorkspaceProposalHandoffResponse>();
    const workspace: WorkspaceData = {
      ...workspacePayload,
      proposal_state: {
        ...workspacePayload.proposal_state!,
        summary: { ...workspacePayload.proposal_state!.summary, has_saved_verdict: true },
      },
    };
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspace) });
    mockedPrepareWorkspaceProposalHandoff.mockReturnValue(pending.promise);
    const page = renderWorkspacePage();
    await selectWorkspaceTab("Policy");
    await completePortalAnswers();
    await userEvent.setup().click(screen.getByRole("button", { name: "Send to my approver" }));
    expect(mockedPrepareWorkspaceProposalHandoff).toHaveBeenCalledOnce();

    page.unmount();
    await act(async () => {
      pending.resolve({
        action_url: "https://tpp.example/portal/handoff",
        method: "POST",
        fields: { traveler_name: "Morgan Planner" },
        handoff: { status: "prepared", manager_submission_status: "unknown", manager_decision: null },
      });
    });

    expect(mockedSubmitTppPortalHandoff).not.toHaveBeenCalled();
  });

  it.each(["resolved", "rejected"])(
    "ignores a %s handoff response after the workspace reloads and allows a fresh attempt",
    async (outcome) => {
      const pending = deferred<WorkspaceProposalHandoffResponse>();
      const workspace: WorkspaceData = {
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state!,
          summary: { ...workspacePayload.proposal_state!.summary, has_saved_verdict: true },
          portal_handoff: { status: "eligible" },
        },
      };
      const handoff: WorkspaceProposalHandoffResponse = {
        action_url: "https://tpp.example/portal/handoff",
        method: "POST",
        fields: { traveler_name: "Morgan Planner" },
        handoff: { status: "prepared", manager_submission_status: "unknown", manager_decision: null },
      };
      mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspace) });
      mockedPrepareWorkspaceProposalHandoff.mockReturnValueOnce(pending.promise);
      const page = renderWorkspacePage();
      await selectWorkspaceTab("Policy");
      const user = userEvent.setup();
      await completePortalAnswers();
      await user.click(screen.getByRole("button", { name: "Send to my approver" }));
      expect(screen.getByRole("button", { name: "Send to my approver" })).toBeDisabled();

      mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve({ ...workspace }) });
      page.rerender(
        <TestMemoryRouter>
          <WorkspacePage />
        </TestMemoryRouter>
      );
      await waitFor(() => {
        expect(screen.getByRole("button", { name: "Send to my approver" })).toBeEnabled();
      });
      const fresh = deferred<WorkspaceProposalHandoffResponse>();
      mockedPrepareWorkspaceProposalHandoff.mockReturnValueOnce(fresh.promise);
      await completePortalAnswers();
      await user.click(screen.getByRole("button", { name: "Send to my approver" }));
      expect(mockedPrepareWorkspaceProposalHandoff).toHaveBeenCalledTimes(2);
      await act(async () => {
        if (outcome === "resolved") {
          pending.resolve(handoff);
        } else {
          pending.reject(new Error("Old workspace preparation failed"));
        }
      });
      expect(mockedSubmitTppPortalHandoff).not.toHaveBeenCalled();
      expect(screen.queryByRole("status", { name: "Approver portal handoff status" })).toBeNull();
      expect(screen.queryByText("Old workspace preparation failed")).toBeNull();
      expect(screen.getByRole("button", { name: "Send to my approver" })).toBeDisabled();

      await act(async () => {
        fresh.resolve(handoff);
      });
      expect(mockedSubmitTppPortalHandoff).toHaveBeenCalledOnce();
      expect(mockedSubmitTppPortalHandoff).toHaveBeenCalledWith(handoff);
      expect(screen.getByRole("status", { name: "Approver portal handoff status" })).toBeInTheDocument();
    }
  );

  it("does not claim policy compliance on a sanitized proposal state without a saved verdict", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state!,
          evaluation: { evaluation_result: null },
          summary: {
            submission_summary: "Proposal submitted to the policy engine.",
            approval_ready: true,
            has_saved_verdict: false,
            comparable_count: 1,
            highlights: [],
            follow_up_status: "resolved",
            follow_up_title: "Approval-ready proposal",
            follow_up_summary: "Awaiting a saved policy verdict.",
          },
        },
      }),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(screen.getByTestId("policy-state-not-evaluated")).toBeInTheDocument();
    });
    expect(screen.queryByRole("heading", { name: "Policy compliant" })).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Print / Export approval packet" })
    ).toBeDisabled();
  });

  it("surfaces a pending execution state before the proposal is sent", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state,
          submission_status: "pending",
          evaluation_status: null,
          follow_up: null,
          summary: {
            submission_status: "pending",
            submission_summary: "",
            submission_requires_polling: false,
            evaluation_transport_status: undefined,
            evaluation_result_status: undefined,
            approval_ready: false,
            comparable_count: 1,
            highlights: [],
            follow_up_status: undefined,
            follow_up_title: undefined,
            follow_up_summary: undefined,
          },
        },
      }),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(
        screen.getByText(
          "Build and submit the approval packet to start live policy execution for this workspace."
        )
      ).toBeInTheDocument();
    });
    expect(screen.getByText("Waiting for policy review")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Refresh live status" })).not.toBeInTheDocument();
  });

  it("reports a completed policy check and keeps the verdict printable", async () => {
    const submittedProposalState = {
      ...workspacePayload.proposal_state!,
      submission_status: "succeeded",
      evaluation_status: "succeeded",
      summary: {
        ...workspacePayload.proposal_state!.summary,
        submission_status: "succeeded",
        evaluation_transport_status: "succeeded",
        evaluation_result_status: "compliant",
        approval_ready: true,
      },
      evaluation: {
        evaluation_result: {
          evaluation_id: "eval-business-submit-001",
          status: "compliant",
          approval_requirements: [],
          failure_reasons: [],
          notes: ["Policy constraints satisfied."],
          compliance_score: 0.99,
        },
      },
    };
    mockedSubmitTripForApproval.mockResolvedValue(submittedProposalState);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: {
          ...workspacePayload.trip_record,
          trip: tripComparisonPayload[1],
        },
        proposal_state: null,
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Submit for approval" }));

    await waitFor(() => {
      expect(mockedSubmitTripForApproval).toHaveBeenCalledTimes(1);
      expect(screen.getByText(/Policy check completed:/)).toBeInTheDocument();
      expect(screen.getByRole("heading", { name: "Policy compliant" })).toBeInTheDocument();
    });
    expect(screen.queryByText(/Submitted for approval:/)).toBeNull();
    const print = vi.spyOn(window, "print").mockImplementation(() => {});
    try {
      await user.click(screen.getByRole("button", { name: "Open approval packet from Policy tab" }));
      const packet = screen.getByTestId("approval-packet-document");
      await user.click(within(packet).getByRole("button", { name: "Print / Export" }));
      expect(print).toHaveBeenCalledOnce();
    } finally {
      print.mockRestore();
    }
  });

  it("takes the server's readiness labels after submitting, without a reload", async () => {
    // Observed on merged main: straight after a compliant submission the readiness rows kept
    // the pre-submission view model ("Needs follow-up") beside "Policy compliant" until the
    // page was reloaded. The page now merges a fresh view model after submitting.
    const submittedProposalState = {
      ...workspacePayload.proposal_state!,
      submission_status: "succeeded",
      evaluation_status: "succeeded",
      summary: {
        ...workspacePayload.proposal_state!.summary,
        submission_status: "succeeded",
        evaluation_result_status: "compliant",
        approval_ready: true,
      },
    };
    mockedSubmitTripForApproval.mockResolvedValue(submittedProposalState);
    const viewModel = (approvalStatus: string, nextStep: string) => ({
      user_summary: {
        trip_title: tripComparisonPayload[1].title,
        trip_mode: "business",
        mode_label: "Business trip",
        status: "ready",
        headline: "Trip setup is saved.",
        decided: [],
        uncertain: [],
      },
      next_step: {
        title: "Submit for approval",
        summary: "Send the trip to the policy service.",
        action_label: "Open policy",
        action_target: "approval",
        blocked: false,
      },
      panel_visibility: {
        show_budget_panel: true,
        show_policy_posture: true,
        show_proposal_panel: true,
        show_approval_readiness_panel: true,
      },
      policy_presentation: {
        active_policy_state: true,
        posture_label: "Approval-ready",
        approval_status_label: approvalStatus,
        next_step_label: nextStep,
        summary: "Policy evaluation passed.",
      },
      business_summary: null,
      debug_state: { sections: {} },
    });
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const basePayload = workspacePayload as any;
    const staleWorkspace = {
      ...basePayload,
      trip_record: { ...workspacePayload.trip_record, trip: tripComparisonPayload[1] },
      proposal_state: null,
      view_model: viewModel("Needs follow-up", "Resolve policy follow-up"),
    };
    mockedFetchWorkspace.mockResolvedValue({
      ...staleWorkspace,
      proposal_state: submittedProposalState,
      view_model: viewModel("Ready for approval", "Prepare approval packet"),
    } as typeof workspacePayload);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(staleWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Policy");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Submit for approval" }));

    await waitFor(() => {
      expect(mockedFetchWorkspace).toHaveBeenCalled();
      expect(screen.getByTestId("approval-packet")).toHaveTextContent("Ready for approval");
    });
    expect(screen.getByTestId("approval-packet")).not.toHaveTextContent("Needs follow-up");
  });

  it("offers a direct path to submit for approval when none exists", async () => {
    mockedSubmitTripForApproval.mockResolvedValue({
      ...workspacePayload.proposal_state!,
      submission_status: "deferred",
      evaluation_status: null,
      follow_up: null,
      summary: {
        ...workspacePayload.proposal_state!.summary,
        submission_status: "deferred",
        submission_summary: "Proposal queued for evaluation",
        submission_requires_polling: true,
        evaluation_result_status: undefined,
        follow_up_status: undefined,
        follow_up_summary: undefined,
        approval_ready: false,
      },
    });
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: {
          ...workspacePayload.trip_record,
          trip: tripComparisonPayload[1],
        },
        proposal_state: null,
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Submit for approval" }));

    await waitFor(() => {
      expect(mockedSubmitTripForApproval).toHaveBeenCalledWith(
        expect.objectContaining({
          trip_record: expect.objectContaining({
            trip: expect.objectContaining({ trip_id: "trip-business-tokyo-summit" }),
          }),
        }),
        "scenario:trip-leisure-kyoto-draft:1"
      );
    });
    expect(screen.getByText(/Policy check pending:/)).toBeInTheDocument();
    expect(screen.queryByText(/Policy check completed:|Submitted for approval:/)).toBeNull();
  });

  it("syncs the travel policy before submitting when the workspace has none", async () => {
    // Issue #1731: policy_state was absent for every trip, so buildProposalSubmissionPayload
    // threw "Policy context is not available for this workspace" and the button appeared
    // to do nothing. Nothing in the product ever fetched a policy.
    const syncedPolicy = {
      organization_id: "org-northwind",
      constraint_set: { policy_id: "policy-northwind" },
    };
    let resolvePolicy!: (policy: typeof syncedPolicy) => void;
    mockedSyncWorkspacePolicy.mockReturnValue(
      new Promise((resolve) => {
        resolvePolicy = resolve;
      })
    );
    mockedSubmitTripForApproval.mockResolvedValue(workspacePayload.proposal_state);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: { ...workspacePayload.trip_record, trip: tripComparisonPayload[1] },
        proposal_state: null,
        policy_state: null,
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Policy");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Submit for approval" }));

    await waitFor(() => {
      expect(mockedSyncWorkspacePolicy).toHaveBeenCalledWith("trip-business-tokyo-summit");
    });
    expect(screen.getByText("Fetching your travel policy…")).toBeInTheDocument();
    expect(mockedSubmitTripForApproval).not.toHaveBeenCalled();
    resolvePolicy(syncedPolicy);
    await waitFor(() => {
      expect(mockedSubmitTripForApproval).toHaveBeenCalledWith(
        expect.objectContaining({ policy_state: syncedPolicy }),
        expect.anything()
      );
    });
    expect(mockedSyncWorkspacePolicy.mock.invocationCallOrder[0]).toBeLessThan(
      mockedSubmitTripForApproval.mock.invocationCallOrder[0]
    );
  });

  it("refreshes an expired business policy once in StrictMode and restores submission", async () => {
    const expiredPolicy = {
      organization_id: "org-northwind",
      constraint_set: { policy_id: "policy-standard-2026-02" },
      freshness: {
        status: "stale",
        fresh_until: "2026-02-16T11:58:00Z",
      },
    };
    const refreshedPolicy = {
      organization_id: "org-northwind",
      constraint_set: { policy_id: "policy-standard-2026-02" },
      sync_status: "current",
      freshness: {
        status: "current",
        fresh_until: "2099-02-17T11:58:00Z",
      },
    };
    mockedSyncWorkspacePolicy.mockResolvedValue(refreshedPolicy);
    mockedSubmitTripForApproval.mockResolvedValue(workspacePayload.proposal_state);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: { ...workspacePayload.trip_record, trip: tripComparisonPayload[1] },
        proposal_state: null,
        policy_state: expiredPolicy,
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage(true);

    await waitFor(() => {
      expect(mockedSyncWorkspacePolicy).toHaveBeenCalledWith("trip-business-tokyo-summit");
    });

    await selectWorkspaceTab("Policy");
    await waitFor(() => {
      expect(screen.getByText("Travel policy refreshed.")).toBeInTheDocument();
    });

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Submit for approval" }));

    await waitFor(() => {
      expect(mockedSubmitTripForApproval).toHaveBeenCalledWith(
        expect.objectContaining({ policy_state: refreshedPolicy }),
        expect.anything()
      );
    });
    expect(mockedSyncWorkspacePolicy).toHaveBeenCalledTimes(1);
  });

  it("treats server-current policy as fresh even when fresh_until is behind the browser clock", async () => {
    const clockSkewedCurrentPolicy = {
      organization_id: "org-northwind",
      constraint_set: { policy_id: "policy-standard-2026-02" },
      sync_status: "current",
      freshness: {
        status: "current",
        fresh_until: "2020-01-01T00:00:00Z",
      },
    };
    mockedSyncWorkspacePolicy.mockResolvedValue(clockSkewedCurrentPolicy);
    mockedSubmitTripForApproval.mockResolvedValue(workspacePayload.proposal_state);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: { ...workspacePayload.trip_record, trip: tripComparisonPayload[1] },
        proposal_state: null,
        policy_state: clockSkewedCurrentPolicy,
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Submit for approval" }));

    await waitFor(() => {
      expect(mockedSubmitTripForApproval).toHaveBeenCalledWith(
        expect.objectContaining({ policy_state: clockSkewedCurrentPolicy }),
        expect.anything()
      );
    });
    expect(mockedSyncWorkspacePolicy).not.toHaveBeenCalled();
  });

  it("keeps advisory policy when pre-submit sync returns null", async () => {
    const expiredPolicy = {
      organization_id: "org-northwind",
      constraint_set: { policy_id: "policy-standard-2026-02" },
      freshness: {
        status: "stale",
        fresh_until: "2026-02-16T11:58:00Z",
      },
    };
    mockedSyncWorkspacePolicy.mockResolvedValue(null);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: { ...workspacePayload.trip_record, trip: tripComparisonPayload[1] },
        proposal_state: null,
        policy_state: expiredPolicy,
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage(true);

    await waitFor(() => {
      expect(mockedSyncWorkspacePolicy).toHaveBeenCalled();
    });

    await selectWorkspaceTab("Policy");
    await waitFor(() => {
      expect(
        screen.getByText(/saved travel policy has expired and could not be refreshed/i)
      ).toBeInTheDocument();
    });

    const user = userEvent.setup();
    mockedSyncWorkspacePolicy.mockClear();
    mockedSyncWorkspacePolicy.mockResolvedValue(null);
    await user.click(await screen.findByRole("button", { name: "Submit for approval" }));

    await waitFor(() => {
      expect(mockedSyncWorkspacePolicy).toHaveBeenCalled();
      expect(mockedSubmitTripForApproval).not.toHaveBeenCalled();
    });
  });

  it("keeps expired policy advisory and blocks submission when refresh fails", async () => {
    const expiredPolicy = {
      organization_id: "org-northwind",
      constraint_set: { policy_id: "policy-standard-2026-02" },
      freshness: {
        status: "stale",
        fresh_until: "2026-02-16T11:58:00Z",
      },
    };
    mockedSyncWorkspacePolicy.mockResolvedValue(expiredPolicy);
    mockedSubmitTripForApproval.mockResolvedValue(workspacePayload.proposal_state);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: { ...workspacePayload.trip_record, trip: tripComparisonPayload[1] },
        proposal_state: null,
        policy_state: expiredPolicy,
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(mockedSyncWorkspacePolicy).toHaveBeenCalledWith("trip-business-tokyo-summit");
    });

    await selectWorkspaceTab("Policy");
    await waitFor(() => {
      expect(
        screen.getByText(/saved travel policy has expired and could not be refreshed/i)
      ).toBeInTheDocument();
    });

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Submit for approval" }));

    await waitFor(() => {
      expect(mockedSyncWorkspacePolicy).toHaveBeenCalledTimes(2);
    });
    expect(mockedSubmitTripForApproval).not.toHaveBeenCalled();
  });

  it("reloads proposal state on expired-policy refresh so version B's limit is never paired with an unqualified pass from A", async () => {
    const tripPrices: workspaceApi.TripPricesState = {
      components: [
        {
          component: "transport",
          label: "Flights and ground travel",
          currency: "USD",
          typical_amount: 486,
          note: "Economy fare",
          transport_category: "air",
          lowest_amount: 470,
          lowest_evidence_url: "https://fares.example/lowest",
          evidence_attested: true,
          cabin_class: "economy",
          flight_hours: 4,
          evidence_url: "https://fares.example/selected",
          price_source: { kind: "manual", attributed_to: "Priya Raman", captured_at: "2026-09-22T10:00:00Z" },
        },
        {
          component: "lodging",
          label: "Accommodation",
          currency: "USD",
          typical_amount: 612,
          note: "Corporate hotel",
          price_source: { kind: "manual", attributed_to: "Priya Raman", captured_at: "2026-09-22T10:00:00Z" },
        },
      ],
      total: {
        typical_amount: 1098,
        currency: "USD",
        price_source: { kind: "manual", attributed_to: "Priya Raman", captured_at: "2026-09-22T10:00:00Z" },
      },
      priced_component_count: 2,
      unpriced_component_count: 2,
    };
    const fetchPricesSpy = vi.spyOn(workspaceApi, "fetchTripPrices").mockResolvedValue(tripPrices);
    const expiredPolicyA = {
      organization_id: "org-acme",
      sync_status: "stale",
      constraint_set: {
        policy_id: "policy-standard-2026-02",
        budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 5000 },
      },
      freshness: {
        status: "stale",
        fresh_until: "2026-02-16T11:58:00Z",
      },
    };
    const refreshedPolicyB = {
      organization_id: "org-acme",
      sync_status: "current",
      constraint_set: {
        policy_id: "policy-standard-2026-02",
        budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 900 },
      },
      freshness: {
        status: "current",
        fresh_until: "2099-02-17T11:58:00Z",
      },
    };
    const savedVerdictFromA: NonNullable<WorkspaceData["proposal_state"]> = {
      ...workspacePayload.proposal_state!,
      evaluation: { evaluation_result: null },
      summary: {
        ...workspacePayload.proposal_state!.summary,
        approval_ready: true,
        has_saved_verdict: true,
        evaluation_result_status: "compliant",
        submission_outcome: "succeeded",
        evaluated_policy_trip_limit: { amount: 5000, rule_id: "BUD-001" },
      },
    };
    const recheckProposalForB: NonNullable<WorkspaceData["proposal_state"]> = {
      ...savedVerdictFromA,
      evaluation: { evaluation_result: null },
      policy_recheck: {
        required: true,
        reason: "policy_changed",
        historical_evaluation_status: "compliant",
        evaluated_policy_trip_limit: { amount: 5000, rule_id: "BUD-001" },
      },
      follow_up: {
        status: "stale",
        path: "policy_recheck",
        title: "Needs a new policy check",
        summary: "Travel policy changed after the earlier check. Re-run the policy check before approval.",
        guidance: ["Travel policy changed after the earlier check. Re-run the policy check before approval."],
      },
      summary: {
        ...savedVerdictFromA.summary,
        approval_ready: false,
        has_saved_verdict: false,
        evaluation_result_status: "stale",
        submission_outcome: "stale",
        recheck_required: true,
        recheck_reason: "policy_changed",
        historical_evaluation_status: "compliant",
        follow_up_status: "stale",
        follow_up_title: "Needs a new policy check",
        follow_up_summary: "Travel policy changed after the earlier check. Re-run the policy check before approval.",
      },
    };
    const reloadedWorkspaceB: WorkspaceData = {
      ...workspacePayload,
      trip_record: { ...workspacePayload.trip_record, trip: tripComparisonPayload[1] },
      policy_state: refreshedPolicyB,
      proposal_state: recheckProposalForB,
      view_model: null,
    };
    const freshVerdictUnderB: NonNullable<WorkspaceData["proposal_state"]> = {
      ...savedVerdictFromA,
      evaluation: { evaluation_result: null },
      policy_recheck: null,
      follow_up: {
        status: "reoptimization_required",
        path: "reoptimization",
        title: "Blocked by travel policy",
        summary: "Trip total $1,098 exceeds the $900 travel policy limit.",
      },
      summary: {
        ...savedVerdictFromA.summary,
        approval_ready: false,
        has_saved_verdict: true,
        evaluation_result_status: "non_compliant",
        submission_outcome: "blocked_by_policy",
        submission_blocking_codes: ["BUD-001"],
        recheck_required: false,
        evaluated_policy_trip_limit: { amount: 900, rule_id: "BUD-001" },
        follow_up: {
          failure_reasons: [
            { code: "BUD-001", message: "Trip total $1,098 exceeds the $900 travel policy limit." },
          ],
        },
      },
    };

    const workspaceReloadDeferred = deferred<WorkspaceData>();
    mockedSyncWorkspacePolicy.mockResolvedValue(refreshedPolicyB);
    mockedFetchWorkspace.mockReturnValueOnce(workspaceReloadDeferred.promise);
    mockedSubmitTripForApproval.mockResolvedValue(freshVerdictUnderB);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: { ...workspacePayload.trip_record, trip: tripComparisonPayload[1] },
        policy_state: expiredPolicyA,
        proposal_state: savedVerdictFromA,
        view_model: null,
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    try {
      const firstRender = renderWorkspacePage();
      await waitFor(() => {
        expect(mockedSyncWorkspacePolicy).toHaveBeenCalledWith("trip-business-tokyo-summit");
        expect(mockedFetchWorkspace).toHaveBeenCalledWith("trip-business-tokyo-summit");
      });

      // Even before the reloaded workspace settles, B's limit is never paired with an unqualified pass from A.
      await selectWorkspaceTab("Policy");
      const user = userEvent.setup();
      await user.click(screen.getByRole("button", { name: "Open approval packet from Policy tab" }));
      const packetBeforeReload = within(screen.getByTestId("approval-packet-document"));
      expect(packetBeforeReload.getByTestId("approval-packet-verdict")).not.toHaveTextContent(
        "Passed the travel policy check"
      );

      // Resolve the reload with version B ($900) and the server's policy-recheck state.
      await act(async () => {
        workspaceReloadDeferred.resolve(reloadedWorkspaceB);
      });
      await waitFor(() => {
        expect(packetBeforeReload.getByTestId("approval-packet-policy-limit")).toHaveTextContent(
          "Travel policy limit $900 (rule BUD-001): this trip is $198 over it."
        );
      });
      expect(packetBeforeReload.getByTestId("approval-packet-verdict")).toHaveTextContent(
        "Needs a new policy check"
      );
      expect(packetBeforeReload.getByTestId("approval-packet-verdict")).toHaveTextContent(
        /historical/i
      );
      expect(screen.getByTestId("approval-packet-document").textContent).not.toContain(
        "Passed the travel policy check"
      );

      // Simulate reloading the page with B's limit and the recheck proposal state.
      firstRender.unmount();
      mockedUseLoaderData.mockReturnValue({
        workspace: Promise.resolve(reloadedWorkspaceB),
        trips: Promise.resolve(tripComparisonPayload),
      });
      renderWorkspacePage();
      await selectWorkspaceTab("Policy");
      await user.click(screen.getByRole("button", { name: "Open approval packet from Policy tab" }));
      const packetAfterReload = within(screen.getByTestId("approval-packet-document"));
      expect(packetAfterReload.getByTestId("approval-packet-policy-limit")).toHaveTextContent(
        "Travel policy limit $900 (rule BUD-001): this trip is $198 over it."
      );
      expect(packetAfterReload.getByTestId("approval-packet-verdict")).toHaveTextContent(
        "Needs a new policy check"
      );
      expect(screen.getByTestId("approval-packet-document").textContent).not.toContain(
        "Passed the travel policy check"
      );

      // Running a fresh TPP evaluation restores a current verdict under B.
      mockedFetchWorkspace.mockResolvedValueOnce({
        ...reloadedWorkspaceB,
        proposal_state: freshVerdictUnderB,
      });
      await user.click(screen.getByRole("button", { name: "Submit for approval" }));
      await waitFor(() => {
        expect(mockedSubmitTripForApproval).toHaveBeenCalledTimes(1);
        expect(packetAfterReload.getByTestId("approval-packet-verdict")).toHaveTextContent(
          "Blocked by travel policy"
        );
      });
      expect(packetAfterReload.getByTestId("approval-packet-policy-reasons")).toHaveTextContent(
        "Trip total $1,098 exceeds the $900 travel policy limit."
      );
    } finally {
      fetchPricesSpy.mockRestore();
    }
  });

  it("keeps the saved compliant verdict when an expired-policy refresh only extends freshness", async () => {
    const expiredPolicyA = {
      organization_id: "org-acme",
      sync_status: "stale",
      constraint_set: {
        policy_id: "policy-standard-2026-02",
        budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 5000 },
      },
      freshness: {
        status: "stale",
        fresh_until: "2026-02-16T11:58:00Z",
      },
    };
    const renewedPolicyA = {
      ...expiredPolicyA,
      sync_status: "current",
      freshness: {
        status: "current",
        fresh_until: "2099-02-17T11:58:00Z",
      },
    };
    const compliantProposalA: NonNullable<WorkspaceData["proposal_state"]> = {
      ...workspacePayload.proposal_state!,
      evaluation: { evaluation_result: null },
      summary: {
        ...workspacePayload.proposal_state!.summary,
        approval_ready: true,
        has_saved_verdict: true,
        evaluation_result_status: "compliant",
        submission_outcome: "succeeded",
        evaluated_policy_trip_limit: { amount: 5000, rule_id: "BUD-001" },
      },
    };

    mockedSyncWorkspacePolicy.mockResolvedValue(renewedPolicyA);
    mockedFetchWorkspace.mockResolvedValueOnce({
      ...workspacePayload,
      trip_record: { ...workspacePayload.trip_record, trip: tripComparisonPayload[1] },
      policy_state: renewedPolicyA,
      proposal_state: compliantProposalA,
      view_model: null,
    });
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: { ...workspacePayload.trip_record, trip: tripComparisonPayload[1] },
        policy_state: expiredPolicyA,
        proposal_state: compliantProposalA,
        view_model: null,
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();
    await waitFor(() => {
      expect(mockedSyncWorkspacePolicy).toHaveBeenCalledWith("trip-business-tokyo-summit");
      expect(mockedFetchWorkspace).toHaveBeenCalledWith("trip-business-tokyo-summit");
    });

    await selectWorkspaceTab("Policy");
    await userEvent.setup().click(screen.getByRole("button", { name: "Open approval packet from Policy tab" }));
    const packet = within(screen.getByTestId("approval-packet-document"));
    expect(packet.getByTestId("approval-packet-policy-limit")).toHaveTextContent(
      "Travel policy limit $5,000 (rule BUD-001)"
    );
    expect(packet.getByTestId("approval-packet-verdict")).toHaveTextContent(
      "Passed the travel policy check"
    );
  });

  it("keeps existing state and shows an error instead of fabricating policy change when reload fails after expired-policy sync", async () => {
    const expiredPolicyA = {
      organization_id: "org-acme",
      sync_status: "stale",
      constraint_set: {
        policy_id: "policy-standard-2026-02",
        budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 5000 },
      },
      freshness: {
        status: "stale",
        fresh_until: "2026-02-16T11:58:00Z",
      },
    };
    const refreshedPolicyB = {
      organization_id: "org-acme",
      sync_status: "current",
      constraint_set: {
        policy_id: "policy-standard-2026-02",
        budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 900 },
      },
      freshness: {
        status: "current",
        fresh_until: "2099-02-17T11:58:00Z",
      },
    };
    const compliantProposalA: NonNullable<WorkspaceData["proposal_state"]> = {
      ...workspacePayload.proposal_state!,
      evaluation: { evaluation_result: null },
      summary: {
        ...workspacePayload.proposal_state!.summary,
        approval_ready: true,
        has_saved_verdict: true,
        evaluation_result_status: "compliant",
        submission_outcome: "succeeded",
        evaluated_policy_trip_limit: { amount: 5000, rule_id: "BUD-001" },
      },
    };

    mockedSyncWorkspacePolicy.mockResolvedValue(refreshedPolicyB);
    mockedFetchWorkspace.mockRejectedValueOnce(new Error("transient network error"));
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: { ...workspacePayload.trip_record, trip: tripComparisonPayload[1] },
        policy_state: expiredPolicyA,
        proposal_state: compliantProposalA,
        view_model: null,
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();
    await waitFor(() => {
      expect(mockedSyncWorkspacePolicy).toHaveBeenCalledWith("trip-business-tokyo-summit");
      expect(mockedFetchWorkspace).toHaveBeenCalledWith("trip-business-tokyo-summit");
    });

    await selectWorkspaceTab("Policy");
    await waitFor(() => {
      expect(
        screen.getByText(/saved policy check could not be reloaded/i)
      ).toBeInTheDocument();
    });
    expect(screen.queryByText("Travel policy refreshed.")).toBeNull();
    expect(screen.queryByText(/Travel policy changed/i)).toBeNull();

    await userEvent.setup().click(screen.getByRole("button", { name: "Open approval packet from Policy tab" }));
    const packet = within(screen.getByTestId("approval-packet-document"));
    expect(packet.getByTestId("approval-packet-policy-limit")).toHaveTextContent("$5,000");
    expect(packet.getByTestId("approval-packet-policy-limit")).not.toHaveTextContent("$900");
    expect(packet.getByTestId("approval-packet-verdict")).not.toHaveTextContent(
      "Passed the travel policy check"
    );
    expect(packet.getByTestId("approval-packet-verdict")).toHaveTextContent(/expired/i);
  });

  it("keeps a saved compliant verdict when pre-submit expired-policy sync only extends freshness", async () => {
    const expiredPolicyA = {
      organization_id: "org-acme",
      sync_status: "stale",
      constraint_set: {
        policy_id: "policy-standard-2026-02",
        budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 5000 },
      },
      freshness: {
        status: "stale",
        fresh_until: "2026-02-16T11:58:00Z",
      },
    };
    const renewedPolicyA = {
      ...expiredPolicyA,
      sync_status: "current",
      freshness: {
        status: "current",
        fresh_until: "2099-02-17T11:58:00Z",
      },
    };
    const compliantProposalA: NonNullable<WorkspaceData["proposal_state"]> = {
      ...workspacePayload.proposal_state!,
      evaluation: { evaluation_result: null },
      summary: {
        ...workspacePayload.proposal_state!.summary,
        approval_ready: true,
        has_saved_verdict: true,
        evaluation_result_status: "compliant",
        submission_outcome: "succeeded",
        evaluated_policy_trip_limit: { amount: 5000, rule_id: "BUD-001" },
      },
    };
    const refreshedWorkspaceA: WorkspaceData = {
      ...workspacePayload,
      trip_record: { ...workspacePayload.trip_record, trip: tripComparisonPayload[1] },
      policy_state: renewedPolicyA,
      proposal_state: compliantProposalA,
      view_model: null,
    };

    // First auto-refresh fails so the policy remains expired; user then triggers pre-submit sync.
    mockedSyncWorkspacePolicy
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce(renewedPolicyA);
    mockedFetchWorkspace.mockResolvedValueOnce(refreshedWorkspaceA);
    mockedSubmitTripForApproval.mockRejectedValueOnce(new Error("Policy gateway temporarily unavailable."));
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: { ...workspacePayload.trip_record, trip: tripComparisonPayload[1] },
        policy_state: expiredPolicyA,
        proposal_state: compliantProposalA,
        view_model: null,
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Policy");
    await waitFor(() => {
      expect(
        screen.getByText(/saved travel policy has expired and could not be refreshed/i)
      ).toBeInTheDocument();
    });

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Submit for approval" }));
    await waitFor(() => {
      expect(mockedSyncWorkspacePolicy).toHaveBeenCalledTimes(2);
      expect(mockedFetchWorkspace).toHaveBeenCalledWith("trip-business-tokyo-summit");
      expect(screen.getByText("Policy gateway temporarily unavailable.")).toBeInTheDocument();
    });

    expect(screen.queryByText(/Travel policy changed/i)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Open approval packet from Policy tab" }));
    const packet = within(screen.getByTestId("approval-packet-document"));
    expect(packet.getByTestId("approval-packet-policy-limit")).toHaveTextContent(
      "Travel policy limit $5,000 (rule BUD-001)"
    );
    expect(packet.getByTestId("approval-packet-verdict")).toHaveTextContent(
      "Passed the travel policy check"
    );
  });

  it("surfaces an error when approval submission fails", async () => {
    mockedSubmitTripForApproval.mockRejectedValue(new Error("Policy gateway unavailable."));
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: {
          ...workspacePayload.trip_record,
          trip: tripComparisonPayload[1],
        },
        proposal_state: null,
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Submit for approval" }));

    await waitFor(() => {
      expect(screen.getByText("Policy gateway unavailable.")).toBeInTheDocument();
    });
  });

  it("surfaces a deferred execution state while the remote verdict is queued", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state,
          submission_status: "deferred",
          evaluation_status: null,
          follow_up: null,
          summary: {
            ...workspacePayload.proposal_state.summary,
            submission_status: "deferred",
            submission_summary: "Proposal queued for evaluation",
            submission_requires_polling: true,
            evaluation_transport_status: undefined,
            evaluation_result_status: undefined,
            approval_ready: false,
            follow_up_status: undefined,
            follow_up_title: undefined,
            follow_up_summary: undefined,
          },
        },
      }),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Policy review is deferred" })).toBeInTheDocument();
    });
    expect(screen.getByText("Waiting for policy review")).toBeInTheDocument();
    expect(screen.getByText("Proposal queued for evaluation")).toBeInTheDocument();
    expect(screen.getByText("Keep the workspace open for remote results")).toBeInTheDocument();
  });

  it("surfaces a running execution state while live polling is still in progress", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state,
          submission_status: "submitted",
          evaluation_status: "running",
          follow_up: null,
          summary: {
            ...workspacePayload.proposal_state.summary,
            submission_status: "submitted",
            submission_summary: "Policy engine accepted the packet and is still evaluating it.",
            submission_requires_polling: true,
            evaluation_transport_status: "running",
            evaluation_result_status: undefined,
            approval_ready: false,
            follow_up_status: undefined,
            follow_up_title: undefined,
            follow_up_summary: undefined,
          },
        },
      }),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Policy review is running" })).toBeInTheDocument();
    });
    expect(screen.getByText("Waiting for policy review")).toBeInTheDocument();
    expect(screen.getByText("Policy engine accepted the packet and is still evaluating it.")).toBeInTheDocument();
    expect(screen.getByText("Keep the workspace open for remote results")).toBeInTheDocument();
  });

  it("keeps awaiting evaluation refreshable after execution succeeds", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state,
          submission_status: "succeeded",
          evaluation_status: "retry_scheduled",
          follow_up: {
            ...workspacePayload.proposal_state.follow_up,
            status: "awaiting_evaluation",
            title: "Awaiting policy verdict",
            summary: "Policy execution finished, but the evaluation result still needs to load.",
          },
          summary: {
            ...workspacePayload.proposal_state.summary,
            submission_status: "succeeded",
            submission_summary: "Policy execution completed and the evaluation result is ready.",
            submission_requires_polling: true,
            evaluation_transport_status: "retry_scheduled",
            evaluation_result_status: undefined,
            approval_ready: false,
            follow_up_status: "awaiting_evaluation",
            follow_up_title: "Awaiting policy verdict",
            follow_up_summary:
              "Policy execution finished, but the evaluation result still needs to load.",
          },
        },
      }),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Awaiting policy evaluation result" })).toBeInTheDocument();
    });
    expect(
      screen.getAllByText("Policy execution finished, but the evaluation result still needs to load.").length
    ).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Refresh live status" })).toBeInTheDocument();
  });

  it("keeps refresh affordances visible when execution succeeded but evaluation is still missing", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state,
          submission_status: "succeeded",
          evaluation_status: "succeeded",
          follow_up: null,
          summary: {
            ...workspacePayload.proposal_state.summary,
            submission_status: "succeeded",
            submission_summary: "Execution finished, but the evaluation payload still needs to be persisted.",
            submission_requires_polling: false,
            evaluation_transport_status: "succeeded",
            evaluation_result_status: null,
            approval_ready: false,
            follow_up_status: null,
            follow_up_title: null,
            follow_up_summary: null,
          },
        },
      }),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Awaiting policy evaluation result" })).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "Refresh live status" })).toBeInTheDocument();
    expect(
      screen.getByText("Execution finished, but the evaluation payload still needs to be persisted.")
    ).toBeInTheDocument();
  });

  it("refreshes the proposal lifecycle when the workspace requests live status", async () => {
    mockedRefreshWorkspaceProposalStatus.mockResolvedValue({
      ...workspacePayload.proposal_state,
      submission_status: "succeeded",
      evaluation_status: "succeeded",
      follow_up: {
        status: "reoptimization_required",
        path: "reoptimization",
        title: "Reoptimization path required",
        summary: "Use a compliant downtown property before resubmitting the approval packet.",
        recommended_action: "reoptimize",
        recommended_label: "Reoptimize plan",
        alternatives: [
          {
            category: "lodging",
            summary: "Use a compliant downtown property",
            rationale: "Alternative meets nightly cap and booking-channel requirements.",
            comparable_ref: "lodging-alt-2",
          },
        ],
        guidance: ["Keep the policy-safe lodging alternative attached to the next submission."],
        notes: [],
        selected_alternative: {
          category: "lodging",
          summary: "Use a compliant downtown property",
          rationale: "Alternative meets nightly cap and booking-channel requirements.",
          comparable_ref: "lodging-alt-2",
        },
        requested_exception: null,
      },
      summary: {
        ...workspacePayload.proposal_state.summary,
        submission_status: "succeeded",
        submission_summary: "Policy evaluation completed",
        submission_requires_polling: false,
        evaluation_transport_status: "succeeded",
        evaluation_result_status: "non_compliant",
        approval_ready: false,
        follow_up_status: "reoptimization_required",
        follow_up_title: "Reoptimization path required",
        follow_up_summary: "Use a compliant downtown property before resubmitting the approval packet.",
      },
    });
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state,
          submission_status: "deferred",
          evaluation_status: null,
          follow_up: null,
          summary: {
            ...workspacePayload.proposal_state.summary,
            submission_status: "deferred",
            submission_summary: "Proposal queued for evaluation",
            submission_requires_polling: true,
            evaluation_transport_status: null,
            evaluation_result_status: null,
            approval_ready: false,
            follow_up_status: null,
            follow_up_title: null,
            follow_up_summary: null,
          },
        },
      }),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Refresh live status" })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Refresh live status" }));

    await waitFor(() => {
      expect(mockedRefreshWorkspaceProposalStatus).toHaveBeenCalledWith("trip-leisure-kyoto-draft");
    });
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Policy review finished with follow-up" })).toBeInTheDocument();
    });
    expect(
      screen.getAllByText("Use a compliant downtown property before resubmitting the approval packet.").length
    ).toBeGreaterThan(0);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Policy status refreshed: Use a compliant downtown property before resubmitting the approval packet."
    );
    expect(screen.queryByRole("button", { name: "Refresh live status" })).not.toBeInTheDocument();
  });

  it("surfaces a failed execution state when the live transport breaks", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state,
          submission_status: "failed",
          evaluation_status: "failed",
          follow_up: null,
          summary: {
            ...workspacePayload.proposal_state.summary,
            submission_status: "failed",
            submission_summary: "TPP gateway returned a 502 response for the proposal submission.",
            submission_requires_polling: false,
            evaluation_transport_status: "failed",
            evaluation_result_status: undefined,
            approval_ready: false,
            follow_up_status: undefined,
            follow_up_title: undefined,
            follow_up_summary: undefined,
          },
        },
      }),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Live policy execution needs attention" })).toBeInTheDocument();
    });
    expect(screen.getByText("Needs policy retry")).toBeInTheDocument();
    expect(screen.getByText("TPP gateway returned a 502 response for the proposal submission.")).toBeInTheDocument();
    expect(screen.getByText("Review the live transport failure")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry policy check" })).toBeInTheDocument();
  });

  it("surfaces reoptimization follow-up guidance for non-compliant policy results", async () => {
    const initialFollowUp = {
      status: "reoptimization_required",
      path: "reoptimization",
      title: "Reoptimization path required",
      summary: "Use a compliant downtown property before resubmitting the approval packet.",
      recommended_action: "reoptimize",
      recommended_label: "Reoptimize plan",
      alternatives: [
        {
          category: "lodging",
          summary: "Use a compliant downtown property",
          rationale: "Alternative meets nightly cap and booking-channel requirements.",
          comparable_ref: "lodging-alt-2",
        },
      ],
      guidance: ["Keep the policy-safe lodging alternative attached to the next submission."],
      notes: [],
      selected_alternative: {
        category: "lodging",
        summary: "Use a compliant downtown property",
        rationale: "Alternative meets nightly cap and booking-channel requirements.",
        comparable_ref: "lodging-alt-2",
      },
      requested_exception: null,
    };
    const reoptimizationPlan = {
      source_version: {
        version_id: "saved-scenario:kyoto-baseline-v2",
        saved_scenario_id: "saved-scenario:kyoto-baseline",
        trip_id: "trip-leisure-kyoto-draft",
        title: "Kyoto spring preferred refinement",
        label: "baseline",
      },
      proposal_id: "proposal:trip-leisure-kyoto-draft",
      evaluation_id: "eval-kyoto-non-compliant",
      reaction_kind: "narrow_candidates",
      target_label: "compliant_first",
      comparison_outcome: "preferred",
      target_title: "Narrow candidate search around policy-preferred alternatives",
      candidate_categories: ["lodging"],
    };
    const reoptimizedProposalState = {
      ...workspacePayload.proposal_state,
      follow_up: {
        ...initialFollowUp,
        status: "reoptimized",
        reoptimization_plan: reoptimizationPlan,
      },
      evaluation: {
        evaluation_result: {
          ...workspacePayload.proposal_state.evaluation.evaluation_result,
          status: "non_compliant",
          failure_reasons: [
            {
              code: "lodging_cap_exceeded",
              message: "Nightly lodging exceeds the allowed cap.",
              severity: "blocking",
              related_category: "lodging",
            },
          ],
          notes: ["Proposal requires lodging changes before submission can pass."],
          compliance_score: 0.42,
        },
      },
      summary: {
        ...workspacePayload.proposal_state.summary,
        approval_ready: false,
        has_saved_verdict: true,
        evaluation_result_status: "non_compliant",
        follow_up_status: "reoptimized",
        follow_up_title: "Reoptimization path required",
        follow_up_summary:
          "Use a compliant downtown property before resubmitting the approval packet.",
      },
    };
    mockedReoptimizeWorkspaceProposal.mockResolvedValueOnce(reoptimizedProposalState);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state,
          follow_up: initialFollowUp,
          evaluation: reoptimizedProposalState.evaluation,
          summary: {
            ...workspacePayload.proposal_state.summary,
            approval_ready: false,
            evaluation_result_status: "non_compliant",
            follow_up_status: "reoptimization_required",
            follow_up_title: "Reoptimization path required",
            follow_up_summary:
              "Use a compliant downtown property before resubmitting the approval packet.",
          },
        },
      }),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Policy review finished with follow-up" })).toBeInTheDocument();
    });
    expect(screen.getByTestId("policy-state-non-compliant")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Policy non-compliant" })).toBeInTheDocument();
    expect(screen.getByText("Needs exception")).toBeInTheDocument();
    expect(screen.getAllByText("Reoptimize plan").length).toBeGreaterThan(0);
    expect(screen.getByText("Use a compliant downtown property")).toBeInTheDocument();
    expect(document.body.textContent ?? "").not.toContain("Nightly lodging exceeds the allowed cap.");

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Reoptimize" }));

    await waitFor(() => {
      expect(mockedReoptimizeWorkspaceProposal).toHaveBeenCalledTimes(1);
    });
    expect(mockedReoptimizeWorkspaceProposal).toHaveBeenCalledWith("trip-leisure-kyoto-draft", {
      comparable_refs: { lodging: ["lodging-alt-2"] },
      justification_refs: {},
    });

    const renderedPlan = await screen.findByTestId("reoptimization-plan");
    expect(renderedPlan).toHaveTextContent(
      "Narrow candidate search around policy-preferred alternatives"
    );
    expect(renderedPlan).toHaveTextContent("Action: narrow_candidates");
    expect(renderedPlan).toHaveTextContent("Affected categories: lodging");
    expect(
      screen.getByText(
        "Reoptimization plan ready: Narrow candidate search around policy-preferred alternatives"
      )
    ).toBeInTheDocument();
    expect(screen.getByTestId("policy-state-non-compliant")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Advanced diagnostics"));
    await waitFor(() => {
      expect(document.body.textContent ?? "").toContain("Nightly lodging exceeds the allowed cap.");
    });

    // Simulate a workspace reload returning the public persisted workspace payload.
    cleanup();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...reoptimizedProposalState,
          evaluation: { evaluation_result: null },
        },
      }),
    });
    renderWorkspacePage();
    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(screen.getByTestId("policy-state-non-compliant")).toBeInTheDocument();
      expect(screen.getByRole("heading", { name: "Policy non-compliant" })).toBeInTheDocument();
    });
    expect(screen.getByText("reoptimized")).toBeInTheDocument();
    const reloadedPlan = await screen.findByTestId("reoptimization-plan");
    expect(reloadedPlan).toHaveTextContent(
      "Narrow candidate search around policy-preferred alternatives"
    );
    expect(reloadedPlan).toHaveTextContent("Action: narrow_candidates");
    expect(reloadedPlan).toHaveTextContent("Affected categories: lodging");
    expect(mockedReoptimizeWorkspaceProposal).toHaveBeenCalledTimes(1);
  });

  it("renders the materialize_scenario disposition without a reoptimize button for no-lineage reoptimization follow-up", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state,
          follow_up: {
            status: "no_scenario_lineage",
            path: "manual_review",
            title: "Plan a scenario before reoptimization",
            summary:
              "This submission has no saved scenario lineage. Plan a scenario and submit it before reoptimizing.",
            recommended_action: "materialize_scenario",
            recommended_label: "Plan a scenario",
            alternatives: [],
            guidance: [],
            notes: [],
            selected_alternative: null,
            requested_exception: null,
          },
          evaluation: {
            evaluation_result: {
              ...workspacePayload.proposal_state.evaluation.evaluation_result,
              status: "non_compliant",
              failure_reasons: [
                {
                  code: "lodging_cap_exceeded",
                  message: "Nightly lodging exceeds the allowed cap.",
                  severity: "blocking",
                  related_category: "lodging",
                },
              ],
              notes: ["Proposal requires lodging changes before submission can pass."],
              compliance_score: 0.42,
            },
          },
          summary: {
            ...workspacePayload.proposal_state.summary,
            approval_ready: false,
            evaluation_result_status: "non_compliant",
            follow_up_status: "no_scenario_lineage",
            follow_up_title: "Plan a scenario before reoptimization",
            follow_up_summary:
              "This submission has no saved scenario lineage. Plan a scenario and submit it before reoptimizing.",
          },
        },
      }),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Plan a scenario" })).toBeInTheDocument();
    });
    const detailsSection = screen.getByTestId("tpp-label");
    expect(
      within(detailsSection).getByText(
        "This submission has no saved scenario lineage. Plan a scenario and submit it before reoptimizing."
      )
    ).toBeInTheDocument();
    expect(within(detailsSection).getByTestId("reoptimization-no-lineage-disposition")).toHaveTextContent(
      "Disposition: Plan a scenario before reoptimization (materialize_scenario)"
    );
    expect(screen.queryByRole("button", { name: "Reoptimize" })).not.toBeInTheDocument();
    expect(screen.queryByTestId("reoptimization-plan")).not.toBeInTheDocument();
    expect(mockedReoptimizeWorkspaceProposal).not.toHaveBeenCalled();
  });

  it("transitions to the materialize_scenario disposition when reoptimization returns HTTP 200 no_scenario_lineage", async () => {
    const noLineageFollowUp = {
      status: "no_scenario_lineage",
      path: "manual_review",
      title: "Plan a scenario before reoptimization",
      summary:
        "This submission has no saved scenario lineage. Plan a scenario and submit it before reoptimizing.",
      recommended_action: "materialize_scenario",
      recommended_label: "Plan a scenario",
      alternatives: [],
      guidance: [],
      notes: [],
      selected_alternative: null,
      requested_exception: null,
    };
    mockedReoptimizeWorkspaceProposal.mockResolvedValueOnce({
      ...workspacePayload.proposal_state,
      follow_up: noLineageFollowUp,
      summary: {
        ...workspacePayload.proposal_state.summary,
        approval_ready: false,
        evaluation_result_status: "non_compliant",
        follow_up_status: "no_scenario_lineage",
        follow_up_title: noLineageFollowUp.title,
        follow_up_summary: noLineageFollowUp.summary,
      },
    });
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state,
          follow_up: {
            status: "reoptimization_required",
            path: "reoptimization",
            title: "Reoptimization path required",
            summary: "Rebuild around a compliant alternative.",
            recommended_action: "reoptimize",
            recommended_label: "Reoptimize plan",
            alternatives: [],
            guidance: [],
            notes: [],
            selected_alternative: null,
            requested_exception: null,
          },
          summary: {
            ...workspacePayload.proposal_state.summary,
            approval_ready: false,
            evaluation_result_status: "non_compliant",
            follow_up_status: "reoptimization_required",
          },
        },
      }),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Policy");

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Reoptimize" }));

    await waitFor(() => {
      expect(mockedReoptimizeWorkspaceProposal).toHaveBeenCalledWith("trip-leisure-kyoto-draft", {
        comparable_refs: {},
        justification_refs: {},
      });
    });
    expect(await screen.findByTestId("reoptimization-no-lineage-disposition")).toHaveTextContent(
      "Disposition: Plan a scenario before reoptimization (materialize_scenario)"
    );
    expect(screen.queryByRole("button", { name: "Reoptimize" })).not.toBeInTheDocument();
    expect(screen.queryByTestId("reoptimization-plan")).not.toBeInTheDocument();
    expect(screen.getByTestId("policy-state-non-compliant")).toBeInTheDocument();
  });

  it("surfaces an inline error when reoptimization request fails", async () => {
    mockedReoptimizeWorkspaceProposal.mockRejectedValueOnce(
      new Error("Proposal reoptimization requires a stored policy evaluation result.")
    );
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state,
          follow_up: {
            status: "reoptimization_required",
            path: "reoptimization",
            title: "Reoptimization path required",
            summary: "Rebuild around a compliant alternative.",
            recommended_action: "reoptimize",
            recommended_label: "Reoptimize plan",
            alternatives: [],
            guidance: [],
            notes: [],
            selected_alternative: null,
            requested_exception: null,
          },
          summary: {
            ...workspacePayload.proposal_state.summary,
            approval_ready: false,
            evaluation_result_status: "non_compliant",
            follow_up_status: "reoptimization_required",
          },
        },
      }),
    });

    renderWorkspacePage();
    await selectWorkspaceTab("Policy");

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Reoptimize" }));

    expect(
      await screen.findByText(
        "Proposal reoptimization requires a stored policy evaluation result."
      )
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reoptimize" })).toBeEnabled();
  });

  it("surfaces exception guidance and approval requirements from live policy results", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state,
          follow_up: {
            status: "exception_required",
            path: "exception",
            title: "Exception review required",
            summary: "Document the schedule exception and route the packet for manager approval.",
            recommended_action: "request_exception",
            recommended_label: "Prepare exception packet",
            alternatives: [],
            guidance: [
              "Attach the compliant comparable to the exception packet.",
              "Explain why the earlier arrival is required for the client meeting.",
            ],
            notes: [],
            selected_alternative: null,
            requested_exception: {
              exception_type: "schedule_protection",
              reason: "The client workshop starts before the first compliant arrival window.",
              requested_approval_roles: ["manager"],
              notes: ["Reference the supported comparable in the packet."],
            },
          },
          evaluation: {
            evaluation_result: {
              ...workspacePayload.proposal_state.evaluation.evaluation_result,
              status: "exception_required",
              approval_requirements: [
                {
                  role: "manager",
                  reason: "Schedule exception requires manager approval.",
                  mandatory: true,
                },
              ],
              failure_reasons: [
                {
                  code: "arrival_window_conflict",
                  message: "The compliant itinerary misses the client workshop start time.",
                  severity: "blocking",
                  related_category: "flight",
                },
              ],
              notes: ["Exception review is required before approval can continue."],
              compliance_score: 0.61,
            },
          },
          summary: {
            ...workspacePayload.proposal_state.summary,
            approval_ready: false,
            evaluation_result_status: "exception_required",
            follow_up_status: "exception_required",
            follow_up_title: "Exception review required",
            follow_up_summary:
              "Document the schedule exception and route the packet for manager approval.",
          },
        },
      }),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Policy review finished with follow-up" })).toBeInTheDocument();
    });
    expect(screen.getByText("Needs exception")).toBeInTheDocument();
    expect(screen.getAllByText("Prepare exception packet").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Attach the compliant comparable to the exception packet.")).toHaveLength(2);
    expect(
      screen.getByText("Explain why the earlier arrival is required for the client meeting."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Exception rationale: The client workshop starts before the first compliant arrival window."),
    ).toBeInTheDocument();
    expect(document.body.textContent ?? "").not.toContain(
      "Schedule exception requires manager approval.",
    );

    fireEvent.click(screen.getByText("Advanced diagnostics"));
    await waitFor(() => {
      expect(document.body.textContent ?? "").toContain(
        "Schedule exception requires manager approval.",
      );
    });
  });

  it("skips the follow-up card when legacy records expose an empty follow-up object", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state,
          follow_up: {} as typeof workspacePayload.proposal_state.follow_up,
        },
      }),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Policy");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Approval packet is ready" })).toBeInTheDocument();
    });

    expect(screen.queryByRole("heading", { name: "Approval-ready proposal" })).not.toBeInTheDocument();
    expect(screen.getByText("Ready for approval")).toBeInTheDocument();
    expect(screen.queryByText("undefined")).not.toBeInTheDocument();
    expect(screen.queryByText(/Selected alternative:/)).not.toBeInTheDocument();
  });

  it("saves a budget plan and refreshes the workspace totals", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(workspacePayload),
    });
    mockedSaveWorkspaceBudget.mockResolvedValue({
      budget_plan: {
        budget_plan_id: "budget-plan:trip-leisure-kyoto-draft",
        trip_id: "trip-leisure-kyoto-draft",
        owner_profile_id: "profile:kyoto",
        title: "Kyoto spring guardrails",
        mode: "leisure",
        created_at: "2026-04-10T15:00:00Z",
        updated_at: "2026-04-10T15:10:00Z",
        scenario_budgets: [
          {
            scenario_budget_id: "budget-scenario:kyoto-baseline",
            saved_scenario_id: null,
            title: "Baseline budget",
            summary: "",
            tags: [],
            notes: [],
            allocations: [
              {
                category_key: "lodging",
                label: "Lodging",
                planned_amount: 600,
                currency: "USD",
                flexibility: "guardrail",
                notes: [],
              },
              {
                category_key: "food",
                label: "Food",
                planned_amount: 180,
                currency: "USD",
                flexibility: "flexible",
                notes: [],
              },
            ],
          },
        ],
        current_scenario_budget_id: "budget-scenario:kyoto-baseline",
        currency: "USD",
        schema_version: "v1",
        tags: [],
        notes: [],
      },
      versions: [
        {
          version_id: "budget-plan:trip-leisure-kyoto-draft-v1",
          budget_plan_id: "budget-plan:trip-leisure-kyoto-draft",
          recorded_at: "2026-04-10T15:10:00Z",
          summary: "Initial workspace budget",
        },
      ],
      spend_events: [],
      summary: {
        currency: "USD",
        has_budget_plan: true,
        current_scenario_budget_id: "budget-scenario:kyoto-baseline",
        current_scenario_title: "Baseline budget",
        planned_total: 780,
        actual_total: 0,
        remaining_total: 780,
        spend_event_count: 0,
        version_count: 1,
        suggested_categories: ["lodging", "food", "activities", "local_mobility"],
        category_summaries: [
          {
            category_key: "lodging",
            label: "Lodging",
            currency: "USD",
            planned_amount: 600,
            actual_amount: 0,
            remaining_amount: 600,
            flexibility: "guardrail",
          },
          {
            category_key: "food",
            label: "Food",
            currency: "USD",
            planned_amount: 180,
            actual_amount: 0,
            remaining_amount: 180,
            flexibility: "flexible",
          },
        ],
      },
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Budget");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Budget vs actual" })).toBeInTheDocument();
    });

    const user = userEvent.setup();
    await user.clear(screen.getByLabelText("Budget title"));
    await user.type(screen.getByLabelText("Budget title"), "Kyoto spring guardrails");
    await user.clear(screen.getByLabelText("Lodging cap"));
    await user.type(screen.getByLabelText("Lodging cap"), "600");
    await user.clear(screen.getByLabelText("Food cap"));
    await user.type(screen.getByLabelText("Food cap"), "180");
    await user.click(screen.getByRole("button", { name: "Save budget plan" }));

    await waitFor(() => {
      expect(mockedSaveWorkspaceBudget).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        expect.objectContaining({
          title: "Kyoto spring guardrails",
        })
      );
    });

    await waitFor(() => {
      expect(screen.getAllByText("$780.00").length).toBeGreaterThan(0);
      expect(screen.getByDisplayValue("Baseline budget")).toBeInTheDocument();
    });
  });

  it("records a spend event and surfaces the updated merchant entry", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        budget_state: {
          budget_plan: {
            budget_plan_id: "budget-plan:trip-leisure-kyoto-draft",
            trip_id: "trip-leisure-kyoto-draft",
            owner_profile_id: "profile:kyoto",
            title: "Kyoto spring guardrails",
            mode: "leisure",
            created_at: "2026-04-10T15:00:00Z",
            updated_at: "2026-04-10T15:10:00Z",
            scenario_budgets: [
              {
                scenario_budget_id: "budget-scenario:kyoto-baseline",
                saved_scenario_id: null,
                title: "Baseline budget",
                summary: "",
                tags: [],
                notes: [],
                allocations: [
                  {
                    category_key: "food",
                    label: "Food",
                    planned_amount: 180,
                    currency: "USD",
                    flexibility: "flexible",
                    notes: [],
                  },
                ],
              },
            ],
            current_scenario_budget_id: "budget-scenario:kyoto-baseline",
            currency: "USD",
            schema_version: "v1",
            tags: [],
            notes: [],
          },
          versions: [],
          spend_events: [],
          summary: {
            currency: "USD",
            has_budget_plan: true,
            current_scenario_budget_id: "budget-scenario:kyoto-baseline",
            current_scenario_title: "Baseline budget",
            planned_total: 180,
            actual_total: 0,
            remaining_total: 180,
            spend_event_count: 0,
            version_count: 1,
            suggested_categories: ["food"],
            category_summaries: [
              {
                category_key: "food",
                label: "Food",
                currency: "USD",
                planned_amount: 180,
                actual_amount: 0,
                remaining_amount: 180,
                flexibility: "flexible",
              },
            ],
          },
        },
      }),
    });
    mockedRecordWorkspaceSpendEvent.mockResolvedValue({
      budget_plan: {
        budget_plan_id: "budget-plan:trip-leisure-kyoto-draft",
        trip_id: "trip-leisure-kyoto-draft",
        owner_profile_id: "profile:kyoto",
        title: "Kyoto spring guardrails",
        mode: "leisure",
        created_at: "2026-04-10T15:00:00Z",
        updated_at: "2026-04-10T15:10:00Z",
        scenario_budgets: [
          {
            scenario_budget_id: "budget-scenario:kyoto-baseline",
            saved_scenario_id: null,
            title: "Baseline budget",
            summary: "",
            tags: [],
            notes: [],
            allocations: [
              {
                category_key: "food",
                label: "Food",
                planned_amount: 180,
                currency: "USD",
                flexibility: "flexible",
                notes: [],
              },
            ],
          },
        ],
        current_scenario_budget_id: "budget-scenario:kyoto-baseline",
        currency: "USD",
        schema_version: "v1",
        tags: [],
        notes: [],
      },
      versions: [],
      spend_events: [
        {
          spend_event_id: "spend:trip-leisure-kyoto-draft:1",
          trip_id: "trip-leisure-kyoto-draft",
          budget_plan_id: "budget-plan:trip-leisure-kyoto-draft",
          category_key: "food",
          amount: 42.5,
          currency: "USD",
          occurred_at: "2026-04-10T16:00:00Z",
          source_kind: "manual",
          source_context: "Dinner near Gion",
          scenario_budget_id: "budget-scenario:kyoto-baseline",
          saved_scenario_id: null,
          merchant_name: "Kyoto Kitchen",
          source_ref: null,
          notes: [],
        },
      ],
      summary: {
        currency: "USD",
        has_budget_plan: true,
        current_scenario_budget_id: "budget-scenario:kyoto-baseline",
        current_scenario_title: "Baseline budget",
        planned_total: 180,
        actual_total: 42.5,
        remaining_total: 137.5,
        spend_event_count: 1,
        version_count: 1,
        suggested_categories: ["food"],
        category_summaries: [
          {
            category_key: "food",
            label: "Food",
            currency: "USD",
            planned_amount: 180,
            actual_amount: 42.5,
            remaining_amount: 137.5,
            flexibility: "flexible",
          },
        ],
      },
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Budget");

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Record spend event" })).toBeInTheDocument();
    });

    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Amount"), "42.5");
    await user.type(screen.getByLabelText("Spend context"), "Dinner near Gion");
    await user.type(screen.getByLabelText("Merchant"), "Kyoto Kitchen");
    await user.click(screen.getByRole("button", { name: "Record spend event" }));

    await waitFor(() => {
      expect(mockedRecordWorkspaceSpendEvent).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        expect.objectContaining({
          amount: 42.5,
          source_context: "Dinner near Gion",
          merchant_name: "Kyoto Kitchen",
        })
      );
    });

    await waitFor(() => {
      expect(screen.getByText("Kyoto Kitchen")).toBeInTheDocument();
      expect(screen.getAllByText("$137.50").length).toBeGreaterThan(0);
    });
  });

  it("restores persisted planner feedback after a workspace reload", async () => {
    const presentationId = "presentation:kyoto:shown-options";
    const shownWorkspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: presentationId,
            summary: "Options shown for comparison",
            surfaced_option_ids: ["scenario:trip-leisure-kyoto-draft:1"],
          },
        ],
      },
    };
    const updatedWorkspace = {
      ...shownWorkspace,
      activity_log: [
        {
          activity_event_id: "activity:trip-leisure-kyoto-draft:1",
          occurred_at: "2026-04-10T05:40:00Z",
          event_kind: "decision_recorded",
          summary:
            "Traveler saved option 'scenario:trip-leisure-kyoto-draft:1' as a fallback in the workspace planner panel.",
        },
      ],
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Kyoto base with Uji day trip (fallback)",
              explanation: ["This option was kept as an explicit fallback for later comparison."],
            },
          ],
        },
      },
    } satisfies WorkspaceData;
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: shownWorkspace.session,
    });
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(shownWorkspace),
    });
    mockedSubmitPlannerOptionFeedback.mockResolvedValue(updatedWorkspace);

    const view = renderWorkspacePage();

    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    const host = view.container.querySelector(".planner-panel-host");
    const plannerMountNode = host?.shadowRoot?.lastElementChild;
    expect(plannerMountNode).not.toBeNull();
    await waitFor(() => {
      fireEvent(
        plannerMountNode as Element,
        new CustomEvent("planner-response-save-as-fallback", {
          detail: {
            option_id: "scenario:trip-leisure-kyoto-draft:1",
            action_type: "save_as_fallback",
            decision_id: null,
          },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        "scenario:trip-leisure-kyoto-draft:1",
        "save_as_fallback",
        null,
        presentationId
      );
    });
    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain(
        "Kyoto base with Uji day trip (fallback)"
      );
    });

    view.unmount();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(updatedWorkspace),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain(
        "Kyoto base with Uji day trip (fallback)"
      );
    });
  });

  it("keeps a retained old planner panel bound to its original presentation revision", async () => {
    const oldPresentationId = "presentation:kyoto:old-panel";
    const newPresentationId = "presentation:kyoto:newer-session";
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const loadedWorkspace: WorkspaceData = {
      ...workspacePayload,
      activity_log: [
        {
          activity_event_id: "activity:trip-leisure-kyoto-draft:local-only",
          occurred_at: "2026-04-10T05:45:00Z",
          event_kind: "decision_recorded",
          summary: "Local workspace activity missing from the planner session response.",
        },
      ],
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: oldPresentationId,
            summary: "Original shown panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Original Kyoto route",
            },
          ],
        },
      },
    };
    const plannerSessionDeferred = deferred<PlannerSessionResponse>();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(loadedWorkspace),
    });
    mockedFetchPlannerSession.mockReturnValue(plannerSessionDeferred.promise);
    mockedSubmitPlannerOptionFeedback.mockResolvedValue(loadedWorkspace);

    const view = renderWorkspacePage();

    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain("Original Kyoto route");
    });

    plannerSessionDeferred.resolve({
      ...plannerSessionPayload,
      activity_log: [],
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: newPresentationId,
            summary: "Newer planner session presentation",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Newer Kyoto route",
            },
          ],
        },
      },
    });

    await waitFor(() => {
      expect(screen.queryByText("Loading planner conversation...")).not.toBeInTheDocument();
    });
    expect(getPlannerHost().shadowRoot?.textContent).toContain("Original Kyoto route");
    expect(getPlannerHost().shadowRoot?.textContent).not.toContain("Newer Kyoto route");

    await waitFor(() => {
      const host = view.container.querySelector(".planner-panel-host");
      const plannerMountNode = host?.shadowRoot?.lastElementChild;
      expect(plannerMountNode).not.toBeNull();
      fireEvent(
        plannerMountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: {
            option_id: optionId,
            action_type: "accept",
            decision_id: null,
          },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        optionId,
        "accept",
        null,
        oldPresentationId
      );
    });
    expect(mockedSubmitPlannerOptionFeedback).not.toHaveBeenCalledWith(
      expect.anything(),
      expect.anything(),
      expect.anything(),
      expect.anything(),
      newPresentationId
    );
  });

  it("refreshes the planner panel after stale option feedback before another submission", async () => {
    const stalePresentationId = "presentation:kyoto:stale-panel";
    const refreshedPresentationId = "presentation:kyoto:refreshed-panel";
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const stalePanelWorkspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: stalePresentationId,
            summary: "Stale planner comparison",
            surfaced_option_ids: [optionId],
          },
        ],
      },
    };
    const refreshedWorkspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: refreshedPresentationId,
            summary: "Refreshed planner comparison",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Refreshed Kyoto route",
            },
          ],
        },
      },
    };

    const refreshDeferred = deferred<WorkspaceData>();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(stalePanelWorkspace),
    });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: stalePanelWorkspace.session,
      activity_log: [],
    });
    mockedFetchWorkspace.mockReturnValue(refreshDeferred.promise);
    let feedbackAttempts = 0;
    mockedSubmitPlannerOptionFeedback.mockImplementation(async () => {
      feedbackAttempts += 1;
      if (feedbackAttempts === 1) {
        throw new ApiClientError("Workspace planner presentation is stale.", {
          path: "/api/workspace/trip-leisure-kyoto-draft/planner/options/scenario:trip-leisure-kyoto-draft:1/feedback",
          status: 409,
          statusText: "Conflict",
        });
      }
      return refreshedWorkspace;
    });

    const view = renderWorkspacePage();

    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    await waitFor(() => {
      const host = view.container.querySelector(".planner-panel-host");
      const plannerMountNode = host?.shadowRoot?.lastElementChild;
      expect(plannerMountNode).not.toBeNull();
      fireEvent(
        plannerMountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: {
            option_id: optionId,
            action_type: "accept",
            decision_id: null,
          },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        optionId,
        "accept",
        null,
        stalePresentationId
      );
    });

    await waitFor(() => {
      expect(mockedFetchWorkspace).toHaveBeenCalledWith("trip-leisure-kyoto-draft");
    });

    // Feedback events dispatched while the stale-panel refresh is still pending must be blocked.
    const pendingMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
    expect(pendingMountNode).not.toBeNull();
    fireEvent(
      pendingMountNode as Element,
      new CustomEvent("planner-response-accept", {
        detail: {
          option_id: optionId,
          action_type: "accept",
          decision_id: null,
        },
      })
    );
    expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(1);

    refreshDeferred.resolve(refreshedWorkspace);

    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain("Refreshed Kyoto route");
    });

    await waitFor(() => {
      const refreshedHost = view.container.querySelector(".planner-panel-host");
      const refreshedPlannerMountNode = refreshedHost?.shadowRoot?.lastElementChild;
      expect(refreshedPlannerMountNode).not.toBeNull();
      fireEvent(
        refreshedPlannerMountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: {
            option_id: optionId,
            action_type: "accept",
            decision_id: null,
          },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(2);
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenLastCalledWith(
        "trip-leisure-kyoto-draft",
        optionId,
        "accept",
        null,
        refreshedPresentationId
      );
    });
  });

  it("keeps option feedback blocked when stale refresh fails until a retry installs a fresh panel", async () => {
    const stalePresentationId = "presentation:kyoto:stale-retry";
    const refreshedPresentationId = "presentation:kyoto:retried-panel";
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const stalePanelWorkspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: stalePresentationId,
            summary: "Stale planner comparison",
            surfaced_option_ids: [optionId],
          },
        ],
      },
    };
    const refreshedWorkspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: refreshedPresentationId,
            summary: "Retried planner comparison",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Recovered Kyoto route",
            },
          ],
        },
      },
    };

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(stalePanelWorkspace),
    });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: stalePanelWorkspace.session,
      activity_log: [],
    });
    mockedFetchWorkspace
      .mockRejectedValueOnce(new Error("Temporary refresh failure"))
      .mockResolvedValueOnce(refreshedWorkspace);
    mockedSubmitPlannerOptionFeedback
      .mockRejectedValueOnce(
        new ApiClientError("Workspace planner presentation is stale.", {
          path: "/api/workspace/trip-leisure-kyoto-draft/planner/options/scenario:trip-leisure-kyoto-draft:1/feedback",
          status: 409,
          statusText: "Conflict",
        })
      )
      .mockResolvedValueOnce(refreshedWorkspace);

    const view = renderWorkspacePage();

    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    await waitFor(() => {
      const mountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(mountNode).not.toBeNull();
      fireEvent(
        mountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(1);
    });

    const retryButton = await screen.findByRole("button", { name: "Refresh planner options" });
    expect(screen.getByText("Temporary refresh failure")).toBeInTheDocument();

    // Still blocked until refresh actually succeeds.
    const blockedMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
    fireEvent(
      blockedMountNode as Element,
      new CustomEvent("planner-response-accept", {
        detail: { option_id: optionId, action_type: "accept", decision_id: null },
      })
    );
    expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(1);

    fireEvent.click(retryButton);

    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain("Recovered Kyoto route");
    });

    await waitFor(() => {
      const refreshedMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(refreshedMountNode).not.toBeNull();
      fireEvent(
        refreshedMountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(2);
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenLastCalledWith(
        "trip-leisure-kyoto-draft",
        optionId,
        "accept",
        null,
        refreshedPresentationId
      );
    });
  });

  it("ignores a superseded stale-panel recovery response after a planner turn installs newer state", async () => {
    const stalePresentationId = "presentation:kyoto:p1";
    const supersededRecoveryId = "presentation:kyoto:p2";
    const turnPresentationId = "presentation:kyoto:p3";
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const stalePanelWorkspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: stalePresentationId,
            summary: "P1 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
    };
    const supersededWorkspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: supersededRecoveryId,
            summary: "P2 recovery panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Superseded P2 route",
            },
          ],
        },
      },
    };
    const turnPlannerSession: PlannerSessionResponse = {
      ...plannerSessionPayload,
      activity_log: stalePanelWorkspace.activity_log,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: turnPresentationId,
            summary: "P3 turn panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Fresh P3 turn route",
            },
          ],
        },
      },
    };

    const recoveryDeferred = deferred<WorkspaceData>();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(stalePanelWorkspace),
    });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: stalePanelWorkspace.session,
      activity_log: stalePanelWorkspace.activity_log,
    });
    mockedFetchWorkspace.mockReturnValue(recoveryDeferred.promise);
    mockedSubmitPlannerTurn.mockResolvedValue(turnPlannerSession);
    mockedSubmitPlannerOptionFeedback
      .mockRejectedValueOnce(
        new ApiClientError("Workspace planner presentation is stale.", {
          path: "/api/workspace/trip-leisure-kyoto-draft/planner/options/scenario:trip-leisure-kyoto-draft:1/feedback",
          status: 409,
          statusText: "Conflict",
        })
      )
      .mockResolvedValueOnce({
        ...stalePanelWorkspace,
        session: turnPlannerSession.session,
        planner_panel_state: turnPlannerSession.planner_panel_state,
      });

    const view = renderWorkspacePage();

    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    await waitFor(() => {
      const mountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(mountNode).not.toBeNull();
      fireEvent(
        mountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(1);
    });

    await waitFor(() => {
      expect(mockedFetchWorkspace).toHaveBeenCalledWith("trip-leisure-kyoto-draft");
    });

    const composer = screen.getByLabelText("Message the planner");
    fireEvent.change(composer, { target: { value: "Refresh options for Kyoto" } });
    fireEvent.submit(composer.closest("form") as HTMLFormElement);

    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain("Fresh P3 turn route");
    });

    // Resolve the older P2 recovery GET after P3 is already installed; P3 must remain active.
    recoveryDeferred.resolve(supersededWorkspace);
    await Promise.resolve();

    expect(getPlannerHost().shadowRoot?.textContent).toContain("Fresh P3 turn route");
    expect(getPlannerHost().shadowRoot?.textContent).not.toContain("Superseded P2 route");

    await waitFor(() => {
      const latestMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(latestMountNode).not.toBeNull();
      fireEvent(
        latestMountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(2);
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenLastCalledWith(
        "trip-leisure-kyoto-draft",
        optionId,
        "accept",
        null,
        turnPresentationId
      );
    });
  });

  it("preserves newer notebook items when a stale planner refresh resolves", async () => {
    const stalePresentationId = "presentation:kyoto:stale-notebook";
    const refreshedPresentationId = "presentation:kyoto:refreshed-notebook";
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const emptyNotebook = {
      items: [],
      summary: {
        total_count: 0,
        active_count: 0,
        completed_count: 0,
        active_items: [],
        completed_items: [],
        by_category: {},
      },
      focus: { category: null, notebook_item_id: null },
    };
    const stalePanelWorkspace: WorkspaceData = {
      ...workspacePayload,
      planning_notebook: emptyNotebook,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: stalePresentationId,
            summary: "Stale panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
    };
    const refreshedWorkspace: WorkspaceData = {
      ...workspacePayload,
      planning_notebook: emptyNotebook,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: refreshedPresentationId,
            summary: "Refreshed panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Refreshed notebook-safe route",
            },
          ],
        },
      },
    };
    const newItem = {
      notebook_item_id: "nb-item:concurrent",
      trip_id: "trip-leisure-kyoto-draft",
      session_state_id: "session-state:kyoto-spring",
      title: "Book Kaiseki dinner in Gion",
      note: "",
      category: "other" as const,
      status: "active" as const,
      priority: "normal" as const,
      source: "user" as const,
      linked_ledger_entry_id: null,
      source_message_ids: [],
      tags: [],
      metadata: {},
      completed_at: null,
      created_at: "2026-04-12T08:00:00Z",
      updated_at: "2026-04-12T08:00:00Z",
    };

    const refreshDeferred = deferred<WorkspaceData>();
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(stalePanelWorkspace) });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: stalePanelWorkspace.session,
      activity_log: [],
    });
    mockedFetchWorkspace.mockReturnValue(refreshDeferred.promise);
    mockedCreateNotebookItem.mockResolvedValue(newItem);
    mockedSubmitPlannerOptionFeedback
      .mockRejectedValueOnce(
        new ApiClientError("Workspace planner presentation is stale.", {
          path: "/api/workspace/trip-leisure-kyoto-draft/planner/options/scenario:trip-leisure-kyoto-draft:1/feedback",
          status: 409,
          statusText: "Conflict",
        })
      )
      .mockResolvedValueOnce(refreshedWorkspace);

    const view = renderWorkspacePage();

    await waitFor(() => {
      expect(screen.queryByText("Loading planner conversation...")).not.toBeInTheDocument();
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    await waitFor(() => {
      const mountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(mountNode).not.toBeNull();
      fireEvent(
        mountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(1);
    });

    await waitFor(() => {
      expect(mockedFetchWorkspace).toHaveBeenCalledWith("trip-leisure-kyoto-draft");
    });

    await selectWorkspaceTab("Notebook");
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Planning notebook" })).toBeInTheDocument();
    });

    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Notebook item title"), "Book Kaiseki dinner in Gion");
    await user.click(screen.getByRole("button", { name: "Add to notebook" }));

    await waitFor(() => {
      expect(screen.getByText("Book Kaiseki dinner in Gion")).toBeInTheDocument();
    });

    // Resolve the older refresh (whose snapshot does not contain the new notebook item).
    refreshDeferred.resolve(refreshedWorkspace);

    await selectWorkspaceTab("Plan");
    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain("Refreshed notebook-safe route");
    });

    // Return to Notebook after the refreshed panel has committed to confirm the item survived.
    await selectWorkspaceTab("Notebook");
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Planning notebook" })).toBeInTheDocument();
      expect(screen.getByText("Book Kaiseki dinner in Gion")).toBeInTheDocument();
    });

    await selectWorkspaceTab("Plan");
    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain("Refreshed notebook-safe route");
    });

    await waitFor(() => {
      const refreshedMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(refreshedMountNode).not.toBeNull();
      fireEvent(
        refreshedMountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenLastCalledWith(
        "trip-leisure-kyoto-draft",
        optionId,
        "accept",
        null,
        refreshedPresentationId
      );
    });
  });

  it("uses the clicked rendered panel presentation revision and sends observed revision on chat turns", async () => {
    const p1 = "presentation:kyoto:rendered-p1";
    const p2 = "presentation:kyoto:rendered-p2";
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const p1Workspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: p1,
            summary: "P1 rendered panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
    };
    const p2TurnSession: PlannerSessionResponse = {
      ...plannerSessionPayload,
      activity_log: p1Workspace.activity_log,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: p2,
            summary: "P2 rendered panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Rendered P2 Kyoto route",
            },
          ],
        },
      },
    };

    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(p1Workspace) });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: p1Workspace.session,
      activity_log: p1Workspace.activity_log,
    });
    mockedSubmitPlannerTurn.mockResolvedValue(p2TurnSession);
    mockedSubmitPlannerOptionFeedback.mockRejectedValueOnce(
      new ApiClientError("Workspace planner presentation is stale.", {
        path: "/api/workspace/trip-leisure-kyoto-draft/planner/options/scenario:trip-leisure-kyoto-draft:1/feedback",
        status: 409,
        statusText: "Conflict",
      })
    );

    const view = renderWorkspacePage();

    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    const shadowRoot = getPlannerHost().shadowRoot as ShadowRoot;
    const optionsTab = shadowRoot.querySelector('[data-planner-section="options"]') as HTMLButtonElement;
    expect(optionsTab).not.toBeNull();
    fireEvent.click(optionsTab);

    const acceptButton = shadowRoot.querySelector(
      `[data-planner-response-action="accept"][data-planner-option-id="${optionId}"]`
    ) as HTMLButtonElement;
    expect(acceptButton).not.toBeNull();
    expect(acceptButton.dataset.plannerPresentationId).toBe(p1);

    const composer = screen.getByLabelText("Message the planner");
    fireEvent.change(composer, { target: { value: "Accept the first option" } });
    fireEvent.submit(composer.closest("form") as HTMLFormElement);

    await waitFor(() => {
      expect(mockedSubmitPlannerTurn).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        "Accept the first option",
        [
          {
            tool_name: "build_daily_menu",
            arguments: {
              commercial_target: 0.5,
              time_budget_minutes: 360,
            },
          },
        ],
        p1
      );
    });

    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain("Rendered P2 Kyoto route");
    });

    // Even after P2 is active in workspace state, a feedback event carrying the old P1 revision
    // must submit P1 (never P2 from currentWorkspaceRef).
    const mountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
    expect(mountNode).not.toBeNull();
    fireEvent(
      mountNode as Element,
      new CustomEvent("planner-response-accept", {
        detail: {
          option_id: optionId,
          action_type: "accept",
          decision_id: null,
          presentation_id: p1,
        },
      })
    );

    await waitFor(() => {
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        optionId,
        "accept",
        null,
        p1
      );
    });
    expect(mockedSubmitPlannerOptionFeedback).not.toHaveBeenCalledWith(
      expect.anything(),
      expect.anything(),
      expect.anything(),
      expect.anything(),
      p2
    );
  });

  it("ignores a late 409 conflict after a planner turn replaces the panel", async () => {
    const p1 = "presentation:kyoto:late-409-p1";
    const p2 = "presentation:kyoto:late-409-p2";
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const p1Workspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: p1,
            summary: "P1 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
    };
    const p2TurnSession: PlannerSessionResponse = {
      ...plannerSessionPayload,
      activity_log: p1Workspace.activity_log,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: p2,
            summary: "P2 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Replaced P2 Kyoto route",
            },
          ],
        },
      },
    };

    const staleFeedbackDeferred = deferred<WorkspaceData>();
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(p1Workspace) });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: p1Workspace.session,
      activity_log: p1Workspace.activity_log,
    });
    mockedSubmitPlannerTurn.mockResolvedValue(p2TurnSession);
    mockedFetchWorkspace.mockRejectedValue(new Error("Should not refresh replaced P1"));
    mockedSubmitPlannerOptionFeedback
      .mockReturnValueOnce(staleFeedbackDeferred.promise)
      .mockResolvedValueOnce({
        ...p1Workspace,
        session: p2TurnSession.session,
        planner_panel_state: p2TurnSession.planner_panel_state,
      });

    const view = renderWorkspacePage();

    await waitFor(() => {
      expect(screen.queryByText("Loading planner conversation...")).not.toBeInTheDocument();
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    await waitFor(() => {
      const p1MountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(p1MountNode).not.toBeNull();
      fireEvent(
        p1MountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(1);
    });

    // Planner turn installs P2 while P1 feedback POST is still pending.
    const composer = screen.getByLabelText("Message the planner");
    fireEvent.change(composer, { target: { value: "Show updated routes" } });
    fireEvent.submit(composer.closest("form") as HTMLFormElement);

    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain("Replaced P2 Kyoto route");
    });

    // Late 409 from P1 must not trigger recovery GET or block P2 feedback.
    staleFeedbackDeferred.reject(
      new ApiClientError("Workspace planner presentation is stale.", {
        path: "/api/workspace/trip-leisure-kyoto-draft/planner/options/scenario:trip-leisure-kyoto-draft:1/feedback",
        status: 409,
        statusText: "Conflict",
      })
    );
    await Promise.resolve();
    await Promise.resolve();

    expect(mockedFetchWorkspace).not.toHaveBeenCalled();

    await waitFor(() => {
      const p2MountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(p2MountNode).not.toBeNull();
      fireEvent(
        p2MountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(2);
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenLastCalledWith(
        "trip-leisure-kyoto-draft",
        optionId,
        "accept",
        null,
        p2
      );
    });
  });

  it("keeps stale recovery active when a delayed planner turn returns the rejected presentation revision", async () => {
    const rejectedP1 = "presentation:kyoto:rejected-p1";
    const recoveredP2 = "presentation:kyoto:recovered-p2";
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const p1Workspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: rejectedP1,
            summary: "Rejected P1 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
    };
    const delayedP1TurnSession: PlannerSessionResponse = {
      ...plannerSessionPayload,
      activity_log: [
        {
          activity_event_id: "activity:turn-before-rerank",
          occurred_at: "2026-04-12T09:00:00Z",
          event_kind: "planner_message",
          summary: "Planner turn captured before rerank.",
        },
        ...p1Workspace.activity_log,
      ],
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: rejectedP1,
            summary: "Rejected P1 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Stale P1 route from turn",
            },
          ],
        },
      },
    };
    const recoveredP2Workspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: recoveredP2,
            summary: "Recovered P2 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Fresh P2 recovered route",
            },
          ],
        },
      },
    };

    const delayedTurnDeferred = deferred<PlannerSessionResponse>();
    const recoveryDeferred = deferred<WorkspaceData>();
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(p1Workspace) });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: p1Workspace.session,
      activity_log: p1Workspace.activity_log,
    });
    mockedSubmitPlannerTurn.mockReturnValue(delayedTurnDeferred.promise);
    mockedFetchWorkspace.mockReturnValue(recoveryDeferred.promise);
    mockedSubmitPlannerOptionFeedback
      .mockRejectedValueOnce(
        new ApiClientError("Workspace planner presentation is stale.", {
          path: "/api/workspace/trip-leisure-kyoto-draft/planner/options/scenario:trip-leisure-kyoto-draft:1/feedback",
          status: 409,
          statusText: "Conflict",
        })
      )
      .mockResolvedValueOnce(recoveredP2Workspace);

    const view = renderWorkspacePage();

    await waitFor(() => {
      expect(screen.queryByText("Loading planner conversation...")).not.toBeInTheDocument();
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    // Start a planner turn that captured P1 before another client reranked.
    const composer = screen.getByLabelText("Message the planner");
    fireEvent.change(composer, { target: { value: "Compare Kyoto bases" } });
    fireEvent.submit(composer.closest("form") as HTMLFormElement);

    // P1 feedback gets a 409 and starts recovery GET.
    await waitFor(() => {
      const mountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(mountNode).not.toBeNull();
      fireEvent(
        mountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(1);
    });

    await waitFor(() => {
      expect(mockedFetchWorkspace).toHaveBeenCalledWith("trip-leisure-kyoto-draft");
    });

    // The delayed turn arrives with all local activity IDs, but still carries rejected P1.
    delayedTurnDeferred.resolve(delayedP1TurnSession);
    await waitFor(() => {
      expect(screen.getByLabelText("Message the planner")).toHaveValue("");
    });

    // Recovery must remain active and feedback against rejected P1 must stay blocked.
    const blockedMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
    expect(blockedMountNode).not.toBeNull();
    fireEvent(
      blockedMountNode as Element,
      new CustomEvent("planner-response-accept", {
        detail: { option_id: optionId, action_type: "accept", decision_id: null },
      })
    );
    expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(1);

    // Once recovery GET resolves with P2, P2 is installed and feedback is re-enabled.
    recoveryDeferred.resolve(recoveredP2Workspace);
    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain("Fresh P2 recovered route");
    });

    await waitFor(() => {
      const recoveredMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(recoveredMountNode).not.toBeNull();
      fireEvent(
        recoveredMountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(2);
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenLastCalledWith(
        "trip-leisure-kyoto-draft",
        optionId,
        "accept",
        null,
        recoveredP2
      );
    });
  });

  it("keeps stale recovery active when planning-mode or decision-answer mutations return the rejected revision", async () => {
    const rejectedP1 = "presentation:kyoto:mutation-rejected-p1";
    const recoveredP2 = "presentation:kyoto:mutation-recovered-p2";
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const decisionId = "decision:kyoto-lodging-base";
    const pendingDecision = {
      decision_id: decisionId,
      title: "Choose Kyoto base neighborhood",
      prompt: "Stay near Higashiyama or Kyoto Station?",
      blocking: true,
    };
    const panelPendingDecision = {
      decision_id: decisionId,
      title: "Choose Kyoto base neighborhood",
      prompt: "Stay near Higashiyama or Kyoto Station?",
      choices: ["Higashiyama", "Kyoto Station"],
      blocking: true,
      related_option_set_id: workspacePayload.planner_panel_state.option_set.option_set_id,
    };
    const p1Workspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        pending_decisions: [pendingDecision],
        recent_option_presentations: [
          {
            presentation_id: rejectedP1,
            summary: "Rejected P1 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        pending_decisions: [panelPendingDecision],
      },
    };
    const planningModeP1Response: WorkspaceData = {
      ...p1Workspace,
      session: {
        ...p1Workspace.session,
        selected_planning_mode: "delegated",
      },
    };
    const decisionAnswerP1Response: WorkspaceData = {
      ...p1Workspace,
      session: {
        ...p1Workspace.session,
        pending_decisions: [],
      },
      planner_panel_state: {
        ...p1Workspace.planner_panel_state,
        pending_decisions: [],
      },
    };
    const recoveredP2Workspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        pending_decisions: [pendingDecision],
        recent_option_presentations: [
          {
            presentation_id: recoveredP2,
            summary: "Recovered P2 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        pending_decisions: [panelPendingDecision],
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Fresh P2 mutation-safe route",
            },
          ],
        },
      },
    };

    const planningModeDeferred = deferred<WorkspaceData>();
    const decisionAnswerDeferred = deferred<WorkspaceData>();
    const recoveryDeferred = deferred<WorkspaceData>();
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(p1Workspace) });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: p1Workspace.session,
      planner_panel_state: p1Workspace.planner_panel_state,
      activity_log: p1Workspace.activity_log,
    });
    mockedUpdateWorkspacePlanningMode.mockReturnValue(planningModeDeferred.promise);
    mockedAnswerPlannerDecision.mockReturnValue(decisionAnswerDeferred.promise);
    mockedFetchWorkspace.mockReturnValue(recoveryDeferred.promise);
    mockedSubmitPlannerOptionFeedback
      .mockRejectedValueOnce(
        new ApiClientError("Workspace planner presentation is stale.", {
          path: "/api/workspace/trip-leisure-kyoto-draft/planner/options/scenario:trip-leisure-kyoto-draft:1/feedback",
          status: 409,
          statusText: "Conflict",
        })
      )
      .mockResolvedValueOnce(recoveredP2Workspace);

    const user = userEvent.setup();
    const view = renderWorkspacePage();

    await waitFor(() => {
      expect(screen.queryByText("Loading planner conversation...")).not.toBeInTheDocument();
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    // Start planning-mode change and decision answer before the feedback conflict happens.
    await user.click(screen.getByRole("radio", { name: /Delegated/ }));
    expect(mockedUpdateWorkspacePlanningMode).toHaveBeenCalledWith(
      "trip-leisure-kyoto-draft",
      "delegated"
    );

    const mountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
    expect(mountNode).not.toBeNull();
    fireEvent(
      mountNode as Element,
      new CustomEvent("planner-decision-answer", {
        detail: {
          trip_id: "trip-leisure-kyoto-draft",
          decision_id: decisionId,
          choice: "Higashiyama",
        },
      })
    );
    await waitFor(() => {
      expect(mockedAnswerPlannerDecision).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        decisionId,
        "Higashiyama"
      );
    });

    // Trigger 409 conflict on P1 feedback to start recovery GET.
    fireEvent(
      mountNode as Element,
      new CustomEvent("planner-response-accept", {
        detail: { option_id: optionId, action_type: "accept", decision_id: null },
      })
    );
    await waitFor(() => {
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(1);
      expect(mockedFetchWorkspace).toHaveBeenCalledWith("trip-leisure-kyoto-draft");
    });

    // Flush both rejected P1 mutation responses before checking the remounted panel.
    await act(async () => {
      planningModeDeferred.resolve(planningModeP1Response);
      decisionAnswerDeferred.resolve(decisionAnswerP1Response);
    });
    expect(screen.getByRole("radio", { name: /Delegated/ })).toBeChecked();

    // Recovery must remain active: feedback against rejected P1 must stay blocked.
    const blockedMountNode = await waitFor(() => {
      const shadowRoot = getPlannerHost().shadowRoot;
      const mountNode = shadowRoot?.lastElementChild;
      expect(mountNode?.querySelector('[aria-label="Planner side panel"]')).toBeInTheDocument();
      expect(mountNode?.textContent).not.toContain("Choose Kyoto base neighborhood");
      return mountNode as Element;
    });
    fireEvent(
      blockedMountNode,
      new CustomEvent("planner-response-accept", {
        detail: { option_id: optionId, action_type: "accept", decision_id: null },
      })
    );
    expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(1);

    // Recovery GET resolves with P2: P2 is installed, mutations are preserved, feedback unlocks.
    recoveryDeferred.resolve(recoveredP2Workspace);
    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain("Fresh P2 mutation-safe route");
    });
    expect(screen.getByRole("radio", { name: /Delegated/ })).toBeChecked();
    expect(getPlannerHost().shadowRoot?.textContent).not.toContain("Choose Kyoto base neighborhood");

    await waitFor(() => {
      const recoveredMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(recoveredMountNode).not.toBeNull();
      fireEvent(
        recoveredMountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(2);
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenLastCalledWith(
        "trip-leisure-kyoto-draft",
        optionId,
        "accept",
        null,
        recoveredP2
      );
    });
  });

  it("keeps stale recovery active when a pre-conflict planner turn returns an intermediate revision", async () => {
    const p1 = "presentation:kyoto:pre-conflict-p1";
    const p2 = "presentation:kyoto:pre-conflict-p2";
    const p3 = "presentation:kyoto:recovered-p3";
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const p1Workspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: p1,
            summary: "P1 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
    };
    const delayedP2TurnSession: PlannerSessionResponse = {
      ...plannerSessionPayload,
      activity_log: [
        {
          activity_event_id: "activity:turn-captured-p2",
          occurred_at: "2026-04-12T09:05:00Z",
          event_kind: "planner_message",
          summary: "Turn captured intermediate P2 before P3 conflict.",
        },
        ...p1Workspace.activity_log,
      ],
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: p2,
            summary: "Intermediate P2 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Intermediate P2 turn route",
            },
          ],
        },
      },
    };
    const recoveredP3Workspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: p3,
            summary: "Recovered P3 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Recovered P3 latest route",
            },
          ],
        },
      },
    };

    const delayedTurnDeferred = deferred<PlannerSessionResponse>();
    const recoveryDeferred = deferred<WorkspaceData>();
    const planningModeDeferred = deferred<WorkspaceData>();
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(p1Workspace) });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: p1Workspace.session,
      activity_log: p1Workspace.activity_log,
    });
    mockedSubmitPlannerTurn.mockReturnValue(delayedTurnDeferred.promise);
    mockedFetchWorkspace.mockReturnValue(recoveryDeferred.promise);
    mockedUpdateWorkspacePlanningMode.mockReturnValue(planningModeDeferred.promise);
    mockedSubmitPlannerOptionFeedback
      .mockRejectedValueOnce(
        new ApiClientError("Workspace planner presentation is stale.", {
          path: "/api/workspace/trip-leisure-kyoto-draft/planner/options/scenario:trip-leisure-kyoto-draft:1/feedback",
          status: 409,
          statusText: "Conflict",
        })
      )
      .mockResolvedValueOnce(recoveredP3Workspace);

    const view = renderWorkspacePage();

    await waitFor(() => {
      expect(screen.queryByText("Loading planner conversation...")).not.toBeInTheDocument();
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    // Turn begins while P1 is displayed (before the P1 conflict occurs).
    const composer = screen.getByLabelText("Message the planner");
    fireEvent.change(composer, { target: { value: "Compare updated routes" } });
    fireEvent.submit(composer.closest("form") as HTMLFormElement);
    await userEvent.setup().click(screen.getByRole("radio", { name: /Delegated/ }));

    // P1 feedback receives 409 and starts recovery GET for P3.
    await waitFor(() => {
      const mountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(mountNode).not.toBeNull();
      fireEvent(
        mountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(1);
    });

    await waitFor(() => {
      expect(mockedFetchWorkspace).toHaveBeenCalledWith("trip-leisure-kyoto-draft");
    });

    await act(async () => {
      planningModeDeferred.resolve({
        ...p1Workspace,
        session: { ...p1Workspace.session, selected_planning_mode: "delegated" },
      });
    });

    // Pre-conflict turn finishes carrying P2 (not in rejectedPresentationIdsRef).
    delayedTurnDeferred.resolve(delayedP2TurnSession);
    await waitFor(() => {
      expect(screen.getByLabelText("Message the planner")).toHaveValue("");
    });

    // Pre-conflict turn must not install P2 or cancel recovery.
    expect(getPlannerHost().shadowRoot?.textContent).not.toContain("Intermediate P2 turn route");
    expect(screen.getByRole("radio", { name: /Delegated/ })).toBeChecked();
    const blockedMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
    expect(blockedMountNode).not.toBeNull();
    fireEvent(
      blockedMountNode as Element,
      new CustomEvent("planner-response-accept", {
        detail: { option_id: optionId, action_type: "accept", decision_id: null },
      })
    );
    expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(1);

    // Recovery GET resolves with P3 and re-enables feedback on P3.
    recoveryDeferred.resolve(recoveredP3Workspace);
    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain("Recovered P3 latest route");
    });

    await waitFor(() => {
      const recoveredMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(recoveredMountNode).not.toBeNull();
      fireEvent(
        recoveredMountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(2);
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenLastCalledWith(
        "trip-leisure-kyoto-draft",
        optionId,
        "accept",
        null,
        p3
      );
    });
  });

  it("shows stale option feedback in normal conversation without replaying when a turn installs a fresh panel", async () => {
    const p1 = "presentation:kyoto:turn-stale-p1";
    const p2 = "presentation:kyoto:turn-fresh-p2";
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const p1Workspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: p1,
            summary: "P1 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
    };
    const turnWithFreshP2: PlannerSessionResponse = {
      ...plannerSessionPayload,
      activity_log: p1Workspace.activity_log,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: p2,
            summary: "P2 fresh panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Fresh P2 post-stale-turn route",
            },
          ],
        },
      },
      messages: [
        ...plannerSessionPayload.messages,
        {
          message_id: "planner-action:trip-leisure-kyoto-draft:user-stale",
          role: "user",
          content: "Accept the first option",
          created_at: "2026-04-12T09:10:00+00:00",
          refs: ["session:trip-leisure-kyoto-draft"],
          tool_calls: [],
          structured_blocks: [],
          turn_metadata: null,
        },
        {
          message_id: "planner-action:trip-leisure-kyoto-draft:planner-stale",
          role: "planner",
          content: "Recording feedback for the observed option.",
          created_at: "2026-04-12T09:10:01+00:00",
          refs: ["session:trip-leisure-kyoto-draft"],
          tool_calls: [
            {
              tool_name: "record_option_feedback",
              status: "error",
              error_code: "stale_presentation",
              summary: "Workspace planner presentation is stale; refresh the workspace before submitting feedback.",
              mutates_state: false,
              refs: [],
              output: {
                error: "Workspace planner presentation is stale; refresh the workspace before submitting feedback.",
                error_code: "stale_presentation",
                observed_presentation_id: p1,
                submitted_presentation_id: p1,
                rejected_presentation_id: p1,
              },
            },
          ],
          structured_blocks: [],
          turn_metadata: null,
        },
      ],
    };

    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(p1Workspace) });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: p1Workspace.session,
      activity_log: p1Workspace.activity_log,
    });
    mockedSubmitPlannerTurn.mockResolvedValue(turnWithFreshP2);

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.queryByText("Loading planner conversation...")).not.toBeInTheDocument();
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    const composer = screen.getByLabelText("Message the planner");
    fireEvent.change(composer, { target: { value: "Accept the first option" } });
    fireEvent.submit(composer.closest("form") as HTMLFormElement);

    // Visible in normal conversation without opening Diagnostics, and installs P2 without replaying.
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/Option feedback was not recorded/i);
      expect(getPlannerHost().shadowRoot?.textContent).toContain("Fresh P2 post-stale-turn route");
    });
    expect(mockedSubmitPlannerTurn).toHaveBeenCalledTimes(1);
    expect(mockedFetchWorkspace).not.toHaveBeenCalled();
  });

  it("uses existing recovery when a turn reports stale option feedback without installing a current panel", async () => {
    const p1 = "presentation:kyoto:turn-recovery-p1";
    const p2 = "presentation:kyoto:turn-recovery-p2";
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const p1Workspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: p1,
            summary: "P1 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
    };
    const turnStillCarryingP1: PlannerSessionResponse = {
      ...plannerSessionPayload,
      activity_log: p1Workspace.activity_log,
      session: p1Workspace.session,
      planner_panel_state: p1Workspace.planner_panel_state,
      messages: [
        ...plannerSessionPayload.messages,
        {
          message_id: "planner-action:trip-leisure-kyoto-draft:planner-stale-no-panel",
          role: "planner",
          content: "Option feedback was not recorded because the planner options changed.",
          created_at: "2026-04-12T09:12:00+00:00",
          refs: ["session:trip-leisure-kyoto-draft"],
          tool_calls: [
            {
              tool_name: "record_option_feedback",
              status: "error",
              error_code: "stale_presentation",
              summary: "Workspace planner presentation is stale; refresh the workspace before submitting feedback.",
              mutates_state: false,
              refs: [],
              output: {
                error: "Workspace planner presentation is stale; refresh the workspace before submitting feedback.",
                error_code: "stale_presentation",
                observed_presentation_id: p1,
                submitted_presentation_id: p1,
                rejected_presentation_id: p1,
              },
            },
          ],
          structured_blocks: [
            {
              kind: "stale_option_feedback",
              title: "Option feedback not recorded",
              body: "Option feedback was not recorded because the planner options changed before your request was applied. Review the updated options before submitting feedback again.",
              items: [],
              metadata: {
                error_code: "stale_presentation",
                tool_name: "record_option_feedback",
              },
              hidden: false,
            },
          ],
          turn_metadata: null,
        },
      ],
    };
    const recoveredP2Workspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: p2,
            summary: "Recovered P2 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "Recovered P2 after stale turn",
            },
          ],
        },
      },
    };

    const recoveryDeferred = deferred<WorkspaceData>();
    const secondTurn = deferred<PlannerSessionResponse>();
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(p1Workspace) });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: p1Workspace.session,
      activity_log: p1Workspace.activity_log,
    });
    mockedSubmitPlannerTurn
      .mockResolvedValueOnce(turnStillCarryingP1)
      .mockReturnValueOnce(secondTurn.promise);
    mockedFetchWorkspace.mockReturnValue(recoveryDeferred.promise);
    mockedSubmitPlannerOptionFeedback.mockResolvedValue(recoveredP2Workspace);

    const view = renderWorkspacePage();

    await waitFor(() => {
      expect(screen.queryByText("Loading planner conversation...")).not.toBeInTheDocument();
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    const composer = screen.getByLabelText("Message the planner");
    fireEvent.change(composer, { target: { value: "Accept the first option" } });
    fireEvent.submit(composer.closest("form") as HTMLFormElement);

    // Visible notice appears in normal conversation, recovery GET starts, and turn is not replayed.
    await waitFor(() => {
      expect(screen.getByText("Option feedback not recorded")).toBeInTheDocument();
      expect(mockedFetchWorkspace).toHaveBeenCalledWith("trip-leisure-kyoto-draft");
    });
    expect(mockedSubmitPlannerTurn).toHaveBeenCalledTimes(1);

    // Option feedback on stale P1 is blocked while recovery is in flight.
    const blockedMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
    expect(blockedMountNode).not.toBeNull();
    fireEvent(
      blockedMountNode as Element,
      new CustomEvent("planner-response-accept", {
        detail: { option_id: optionId, action_type: "accept", decision_id: null },
      })
    );
    expect(mockedSubmitPlannerOptionFeedback).not.toHaveBeenCalled();

    fireEvent.change(composer, { target: { value: "Compare Kyoto routes" } });
    fireEvent.submit(composer.closest("form") as HTMLFormElement);
    expect(mockedSubmitPlannerTurn).toHaveBeenCalledTimes(2);

    // Once recovery resolves with P2, P2 is installed and feedback submits P2.
    recoveryDeferred.resolve(recoveredP2Workspace);
    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain("Recovered P2 after stale turn");
    });
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();

    await act(async () => {
      secondTurn.resolve({
        ...plannerSessionPayload,
        activity_log: recoveredP2Workspace.activity_log,
        session: {
          ...p1Workspace.session,
          recent_option_presentations: [
            {
              presentation_id: `${p1}:intermediate`,
              summary: "Intermediate panel",
              surfaced_option_ids: [optionId],
            },
          ],
        },
      });
    });
    expect(screen.queryByText("Sending planner turn...")).not.toBeInTheDocument();
    expect(getPlannerHost().shadowRoot?.textContent).toContain("Recovered P2 after stale turn");

    await waitFor(() => {
      const recoveredMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(recoveredMountNode).not.toBeNull();
      fireEvent(
        recoveredMountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        optionId,
        "accept",
        null,
        p2
      );
    });
  });

  it("renders the planning notebook panel when planning_notebook is present in the workspace", async () => {
    const notebookWorkspace: WorkspaceData = {
      ...workspacePayload,
      planning_notebook: {
        items: [
          {
            notebook_item_id: "nb-item:1",
            trip_id: "trip-leisure-kyoto-draft",
            session_state_id: "session-state:kyoto-spring",
            title: "Check shinkansen pass options",
            note: "Compare 7-day vs 14-day pass costs",
            category: "route",
            status: "active",
            priority: "high",
            source: "user",
            linked_ledger_entry_id: null,
            source_message_ids: [],
            tags: [],
            metadata: {},
            completed_at: null,
            created_at: "2026-04-12T06:00:00Z",
            updated_at: "2026-04-12T06:00:00Z",
          },
          {
            notebook_item_id: "nb-item:2",
            trip_id: "trip-leisure-kyoto-draft",
            session_state_id: "session-state:kyoto-spring",
            title: "Confirm Nishiki Market visit",
            note: "",
            category: "activities",
            status: "completed",
            priority: "normal",
            source: "user",
            linked_ledger_entry_id: null,
            source_message_ids: [],
            tags: [],
            metadata: {},
            completed_at: "2026-04-12T07:00:00Z",
            created_at: "2026-04-12T06:00:00Z",
            updated_at: "2026-04-12T07:00:00Z",
          },
        ],
        summary: {
          total_count: 2,
          active_count: 1,
          completed_count: 1,
          active_items: [
            {
              notebook_item_id: "nb-item:1",
              trip_id: "trip-leisure-kyoto-draft",
              session_state_id: "session-state:kyoto-spring",
              title: "Check shinkansen pass options",
              note: "Compare 7-day vs 14-day pass costs",
              category: "route",
              status: "active",
              priority: "high",
              source: "user",
              linked_ledger_entry_id: null,
              source_message_ids: [],
              tags: [],
              metadata: {},
              completed_at: null,
              created_at: "2026-04-12T06:00:00Z",
              updated_at: "2026-04-12T06:00:00Z",
            },
          ],
          completed_items: [
            {
              notebook_item_id: "nb-item:2",
              trip_id: "trip-leisure-kyoto-draft",
              session_state_id: "session-state:kyoto-spring",
              title: "Confirm Nishiki Market visit",
              note: "",
              category: "activities",
              status: "completed",
              priority: "normal",
              source: "user",
              linked_ledger_entry_id: null,
              source_message_ids: [],
              tags: [],
              metadata: {},
              completed_at: "2026-04-12T07:00:00Z",
              created_at: "2026-04-12T06:00:00Z",
              updated_at: "2026-04-12T07:00:00Z",
            },
          ],
          by_category: {
            route: [],
            activities: [],
          },
        },
        focus: { category: null, notebook_item_id: null },
      },
    };
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(notebookWorkspace) });

    renderWorkspacePage();

    await selectWorkspaceTab("Notebook");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Planning notebook" })).toBeInTheDocument();
    });

    expect(screen.getByText("Check shinkansen pass options")).toBeInTheDocument();
    expect(screen.getByText("Compare 7-day vs 14-day pass costs")).toBeInTheDocument();
    expect(screen.getByLabelText("Notebook item title")).toBeInTheDocument();

    const completedToggle = screen.getByText(/Completed \(1\)/);
    expect(completedToggle).toBeInTheDocument();
  });

  it("captures a new notebook item and surfaces it in the active list", async () => {
    const emptyNotebookWorkspace: WorkspaceData = {
      ...workspacePayload,
      planning_notebook: {
        items: [],
        summary: {
          total_count: 0,
          active_count: 0,
          completed_count: 0,
          active_items: [],
          completed_items: [],
          by_category: {},
        },
        focus: { category: null, notebook_item_id: null },
      },
    };
    const newItem = {
      notebook_item_id: "nb-item:new",
      trip_id: "trip-leisure-kyoto-draft",
      session_state_id: "session-state:kyoto-spring",
      title: "Book luggage storage at Kyoto Station",
      note: "",
      category: "route" as const,
      status: "active" as const,
      priority: "normal" as const,
      source: "user" as const,
      linked_ledger_entry_id: null,
      source_message_ids: [],
      tags: [],
      metadata: {},
      completed_at: null,
      created_at: "2026-04-12T08:00:00Z",
      updated_at: "2026-04-12T08:00:00Z",
    };

    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(emptyNotebookWorkspace) });
    mockedCreateNotebookItem.mockResolvedValue(newItem);

    renderWorkspacePage();

    await selectWorkspaceTab("Notebook");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Planning notebook" })).toBeInTheDocument();
    });

    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Notebook item title"), "Book luggage storage at Kyoto Station");
    await user.click(screen.getByRole("button", { name: "Add to notebook" }));

    await waitFor(() => {
      expect(mockedCreateNotebookItem).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        expect.objectContaining({ title: "Book luggage storage at Kyoto Station", category: "other" })
      );
    });

    await waitFor(() => {
      expect(screen.getByText("Book luggage storage at Kyoto Station")).toBeInTheDocument();
    });
  });

  it("completes an active notebook item and moves it to the completed section", async () => {
    const activeItem = {
      notebook_item_id: "nb-item:active",
      trip_id: "trip-leisure-kyoto-draft",
      session_state_id: "session-state:kyoto-spring",
      title: "Research tea ceremony venues",
      note: "",
      category: "activities" as const,
      status: "active" as const,
      priority: "normal" as const,
      source: "user" as const,
      linked_ledger_entry_id: null,
      source_message_ids: [],
      tags: [],
      metadata: {},
      completed_at: null,
      created_at: "2026-04-12T06:00:00Z",
      updated_at: "2026-04-12T06:00:00Z",
    };
    const completedItem = { ...activeItem, status: "completed" as const, completed_at: "2026-04-12T09:00:00Z" };

    const notebookWorkspace: WorkspaceData = {
      ...workspacePayload,
      planning_notebook: {
        items: [activeItem],
        summary: {
          total_count: 1,
          active_count: 1,
          completed_count: 0,
          active_items: [activeItem],
          completed_items: [],
          by_category: { activities: [activeItem] },
        },
        focus: { category: null, notebook_item_id: null },
      },
    };

    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(notebookWorkspace) });
    mockedUpdateNotebookItem.mockResolvedValue(completedItem);

    renderWorkspacePage();

    await selectWorkspaceTab("Notebook");

    await waitFor(() => {
      expect(screen.getByText("Research tea ceremony venues")).toBeInTheDocument();
    });

    const user = userEvent.setup();
    await user.click(
      within(screen.getByLabelText("Research tea ceremony venues")).getByRole("button", { name: "Complete" })
    );

    await waitFor(() => {
      expect(mockedUpdateNotebookItem).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        "nb-item:active",
        { status: "completed" }
      );
    });

    await waitFor(() => {
      expect(screen.getByText(/Completed \(1\)/)).toBeInTheDocument();
    });
  });

  it("deletes a notebook item and removes it from the active list", async () => {
    const itemToDelete = {
      notebook_item_id: "nb-item:delete-me",
      trip_id: "trip-leisure-kyoto-draft",
      session_state_id: "session-state:kyoto-spring",
      title: "Draft lodging short-list",
      note: "",
      category: "lodging" as const,
      status: "active" as const,
      priority: "normal" as const,
      source: "user" as const,
      linked_ledger_entry_id: null,
      source_message_ids: [],
      tags: [],
      metadata: {},
      completed_at: null,
      created_at: "2026-04-12T06:00:00Z",
      updated_at: "2026-04-12T06:00:00Z",
    };

    const notebookWorkspace: WorkspaceData = {
      ...workspacePayload,
      planning_notebook: {
        items: [itemToDelete],
        summary: {
          total_count: 1,
          active_count: 1,
          completed_count: 0,
          active_items: [itemToDelete],
          completed_items: [],
          by_category: { lodging: [itemToDelete] },
        },
        focus: { category: null, notebook_item_id: null },
      },
    };

    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(notebookWorkspace) });
    mockedDeleteNotebookItem.mockResolvedValue(undefined);

    renderWorkspacePage();

    await selectWorkspaceTab("Notebook");

    await waitFor(() => {
      expect(screen.getByText("Draft lodging short-list")).toBeInTheDocument();
    });

    const user = userEvent.setup();
    await user.click(
      within(screen.getByLabelText("Draft lodging short-list")).getByRole("button", { name: "Delete" })
    );

    await waitFor(() => {
      expect(mockedDeleteNotebookItem).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        "nb-item:delete-me"
      );
    });

    await waitFor(() => {
      expect(screen.queryByText("Draft lodging short-list")).not.toBeInTheDocument();
    });
  });

  it("sets the active focus on a notebook item when the user clicks Focus", async () => {
    const item = {
      notebook_item_id: "nb-item:focus-target",
      trip_id: "trip-leisure-kyoto-draft",
      session_state_id: "session-state:kyoto-spring",
      title: "Map out Arashiyama day hike",
      note: "",
      category: "activities" as const,
      status: "active" as const,
      priority: "normal" as const,
      source: "user" as const,
      linked_ledger_entry_id: null,
      source_message_ids: [],
      tags: [],
      metadata: {},
      completed_at: null,
      created_at: "2026-04-12T06:00:00Z",
      updated_at: "2026-04-12T06:00:00Z",
    };

    const notebookWorkspace: WorkspaceData = {
      ...workspacePayload,
      planning_notebook: {
        items: [item],
        summary: {
          total_count: 1,
          active_count: 1,
          completed_count: 0,
          active_items: [item],
          completed_items: [],
          by_category: { activities: [item] },
        },
        focus: { category: null, notebook_item_id: null },
      },
    };

    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(notebookWorkspace) });
    mockedSetNotebookFocus.mockResolvedValue({ category: null, notebook_item_id: "nb-item:focus-target" });

    renderWorkspacePage();

    await selectWorkspaceTab("Notebook");

    await waitFor(() => {
      expect(screen.getByText("Map out Arashiyama day hike")).toBeInTheDocument();
    });

    const user = userEvent.setup();
    await user.click(
      within(screen.getByLabelText("Map out Arashiyama day hike")).getByRole("button", { name: "Focus" })
    );

    await waitFor(() => {
      expect(mockedSetNotebookFocus).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        expect.objectContaining({ notebook_item_id: "nb-item:focus-target" })
      );
    });

    await waitFor(() => {
      expect(screen.getByText("Active focus:")).toBeInTheDocument();
    });
  });

  it("hides the planning notebook panel when planning_notebook is absent", async () => {
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspacePayload) });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Planning ledger" })).toBeInTheDocument();
    });

    expect(screen.queryByRole("heading", { name: "Planning notebook" })).not.toBeInTheDocument();
  });

  it("renders the shared route error card when the workspace loader rejects", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.reject(
        new ApiClientError("Backend warming up", {
          path: "/api/workspace/trip-leisure-kyoto-draft",
          status: 503,
          statusText: "Service Unavailable",
        })
      ),
    });

    renderWorkspacePage();

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Trip workspace could not load" })).toBeInTheDocument();
    });

    expect(screen.getByText("Backend warming up")).toBeInTheDocument();
  });

  it("keeps the workspace tabs within the mobile layout contract with no horizontal overflow at 375px", async () => {
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspacePayload) });

    renderWorkspacePage();

    const tablist = await screen.findByRole("tablist", { name: "Workspace sections" });
    expect(tablist).toHaveClass("workspace-tabs");
    expect(tablist.querySelectorAll("button")).toHaveLength(6);
    expect(screen.getByRole("tab", { name: "Plan" })).toHaveAttribute("tabindex", "0");
  });

  it("renders the trip name as the page heading on workspace routes", async () => {
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspacePayload) });

    renderWorkspacePage();

    expect(
      await screen.findByRole("heading", { level: 1, name: "Spring Kyoto anniversary draft" })
    ).toBeInTheDocument();
  });

  it("moves workspace tab focus and selection with ArrowRight", async () => {
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(workspacePayload) });
    const user = userEvent.setup();

    renderWorkspacePage();

    const planTab = await screen.findByRole("tab", { name: "Plan" });
    planTab.focus();
    await user.keyboard("{ArrowRight}");

    const compareTab = screen.getByRole("tab", { name: "Compare" });
    expect(compareTab).toHaveFocus();
    expect(compareTab).toHaveAttribute("aria-selected", "true");
    expect(compareTab).toHaveAttribute("tabindex", "0");
    expect(planTab).toHaveAttribute("tabindex", "-1");
  });
  it("opens a packet requiring a fresh check for a stale saved verdict", async () => {
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        trip_record: { ...workspacePayload.trip_record, trip: { ...workspacePayload.trip_record.trip, mode: "business" } },
        proposal_state: {
          ...workspacePayload.proposal_state!,
          summary: {
            ...workspacePayload.proposal_state!.summary,
            approval_ready: false, evaluation_result_status: "stale", submission_outcome: "stale",
          },
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });
    renderWorkspacePage();
    await selectWorkspaceTab("Policy");
    await userEvent.setup().click(screen.getByRole("button", { name: "Open approval packet from Policy tab" }));
    expect(within(screen.getByTestId("approval-packet-document")).getByTestId("approval-packet-verdict"))
      .toHaveTextContent("Needs a new policy check");
  });

  it("clears the prior verdict after saving prices even if workspace refresh fails", async () => {
    const prices = {
      components: [{ component: "transport", label: "Flights and ground travel", currency: "USD", typical_amount: 620, note: "", price_source: null }],
      total: null, priced_component_count: 1, unpriced_component_count: 0,
    };
    const fetchPrices = vi.spyOn(workspaceApi, "fetchTripPrices").mockResolvedValue(prices);
    const savePrice = vi.spyOn(workspaceApi, "saveTripPrice").mockResolvedValue(prices);
    mockedFetchWorkspace.mockRejectedValueOnce(new Error("workspace refresh unavailable"));
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        view_model: {
          user_summary: { trip_title: "Trip", trip_mode: "business", mode_label: "Business trip", status: "ready", headline: "Old approval-ready headline", decided: [], uncertain: [] },
          next_step: { title: "Advance to approval", summary: "Old approved next step", action_label: "Approve", action_target: "approval-packet", blocked: false },
          panel_visibility: { show_budget_panel: true, show_policy_posture: true, show_proposal_panel: true, show_approval_readiness_panel: true },
          policy_presentation: { active_policy_state: true, posture_label: "Approval-ready", approval_status_label: "Ready for approval", next_step_label: "Advance to approval", summary: "Old policy passed" },
          business_summary: null, debug_state: { sections: {} },
        },
        trip_record: { ...workspacePayload.trip_record, trip: { ...workspacePayload.trip_record.trip, mode: "business" } },
        proposal_state: { ...workspacePayload.proposal_state!, summary: { ...workspacePayload.proposal_state!.summary, evaluation_result_status: "compliant", approval_ready: true } },
      }), trips: Promise.resolve(tripComparisonPayload),
    });
    try {
      renderWorkspacePage();
      await selectWorkspaceTab("Budget");
      await userEvent.setup().click(await screen.findByRole("button", { name: "Update Flights and ground travel" }));
      await waitFor(() => expect(savePrice).toHaveBeenCalled());
      await selectWorkspaceTab("Policy");
      expect(screen.queryByText("Reviewed — policy passed")).not.toBeInTheDocument();
      expect(screen.queryByText("Approval-ready")).not.toBeInTheDocument();
      expect(screen.queryByText("Advance to approval")).not.toBeInTheDocument();
      expect(screen.queryByText("Old approval-ready headline")).not.toBeInTheDocument();
    } finally {
      fetchPrices.mockRestore(); savePrice.mockRestore();
    }
  });

  it("forwards the displayed EUR component currency when the traveller edits its note", async () => {
    const prices = {
      components: [{ component: "transport", label: "Flights and ground travel", currency: "EUR", typical_amount: 620, note: "Original fare note", price_source: null }],
      total: { typical_amount: 620, currency: "EUR", price_source: { kind: "manual", attributed_to: "Morgan Planner", captured_at: "2026-10-18T12:00:00Z" } },
      priced_component_count: 1, unpriced_component_count: 0,
    };
    const fetchPrices = vi.spyOn(workspaceApi, "fetchTripPrices").mockResolvedValue(prices);
    const savePrice = vi.spyOn(workspaceApi, "saveTripPrice").mockResolvedValue(prices);
    mockedFetchWorkspace.mockResolvedValue({ ...workspacePayload, proposal_state: null, view_model: null });
    try {
      mockedUseLoaderData.mockReturnValue({
        workspace: Promise.resolve(workspacePayload),
        trips: Promise.resolve(tripComparisonPayload),
      });
      renderWorkspacePage();
      await selectWorkspaceTab("Budget");
      const note = await screen.findByLabelText("Where the Flights and ground travel figure came from");
      await userEvent.setup().clear(note);
      await userEvent.setup().type(note, "Corrected fare note");
      await userEvent.setup().click(screen.getByRole("button", { name: "Update Flights and ground travel" }));
      await waitFor(() => {
        expect(savePrice).toHaveBeenCalledWith(workspacePayload.trip_record.trip.trip_id, expect.objectContaining({
          component: "transport", amount: 620, currency: "EUR", note: "Corrected fare note",
        }));
      });
    } finally {
      fetchPrices.mockRestore(); savePrice.mockRestore();
    }
  });


  it("cancels a prepared handoff when a price save starts", async () => {
    const pending = deferred<WorkspaceProposalHandoffResponse>();
    const prices = { components: [{ component: "transport", label: "Flights and ground travel", currency: "USD", typical_amount: 620, note: "", price_source: null }], total: null, priced_component_count: 1, unpriced_component_count: 0 };
    const fetchPrices = vi.spyOn(workspaceApi, "fetchTripPrices").mockResolvedValue(prices);
    const savePrice = vi.spyOn(workspaceApi, "saveTripPrice").mockResolvedValue(prices);
    mockedFetchWorkspace.mockResolvedValue({ ...workspacePayload, proposal_state: null, view_model: null });
    mockedPrepareWorkspaceProposalHandoff.mockReturnValue(pending.promise);
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve({
      ...workspacePayload, proposal_state: { ...workspacePayload.proposal_state!, summary: { ...workspacePayload.proposal_state!.summary, has_saved_verdict: true } },
    }) });
    try {
      renderWorkspacePage(); await selectWorkspaceTab("Policy"); await completePortalAnswers();
      await userEvent.setup().click(screen.getByRole("button", { name: "Send to my approver" }));
      expect(mockedPrepareWorkspaceProposalHandoff).toHaveBeenCalledOnce();
      await selectWorkspaceTab("Budget");
      await userEvent.setup().click(await screen.findByRole("button", { name: "Update Flights and ground travel" }));
      await waitFor(() => expect(savePrice).toHaveBeenCalled());
      await act(async () => { pending.resolve({ action_url: "https://tpp.example/portal/handoff", method: "POST", fields: { traveler_name: "Morgan Planner" }, handoff: { status: "prepared", manager_submission_status: "unknown", manager_decision: null } }); });
      expect(mockedSubmitTppPortalHandoff).not.toHaveBeenCalled();
    } finally { fetchPrices.mockRestore(); savePrice.mockRestore(); }
  });


  it("ignores a pre-save policy refresh response after prices are saved", async () => {
    const pending = deferred<WorkspaceData["proposal_state"]>();
    const prices = { components: [{ component: "transport", label: "Flights and ground travel", currency: "USD", typical_amount: 620, note: "", price_source: null }], total: null, priced_component_count: 1, unpriced_component_count: 0 };
    const fetchPrices = vi.spyOn(workspaceApi, "fetchTripPrices").mockResolvedValue(prices);
    const savePrice = vi.spyOn(workspaceApi, "saveTripPrice").mockResolvedValue(prices);
    mockedFetchWorkspace.mockResolvedValue({ ...workspacePayload, proposal_state: null, view_model: null });
    mockedRefreshWorkspaceProposalStatus.mockReturnValue(pending.promise);
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve({
      ...workspacePayload, proposal_state: {
        ...workspacePayload.proposal_state!, submission_status: "deferred", evaluation_status: null, follow_up: null,
        summary: { ...workspacePayload.proposal_state!.summary, submission_status: "deferred", submission_requires_polling: true, evaluation_result_status: null, approval_ready: false, follow_up_status: undefined },
      },
    }) });
    try {
      renderWorkspacePage(); await selectWorkspaceTab("Policy");
      await userEvent.setup().click(screen.getByRole("button", { name: "Refresh live status" }));
      expect(mockedRefreshWorkspaceProposalStatus).toHaveBeenCalledOnce();
      await selectWorkspaceTab("Budget");
      await userEvent.setup().click(await screen.findByRole("button", { name: "Update Flights and ground travel" }));
      await waitFor(() => expect(savePrice).toHaveBeenCalled());
      await act(async () => { pending.resolve({ ...workspacePayload.proposal_state!, summary: { ...workspacePayload.proposal_state!.summary, evaluation_result_status: "compliant", approval_ready: true } }); });
      await selectWorkspaceTab("Policy");
      expect(screen.queryByText("Reviewed — policy passed")).not.toBeInTheDocument();
    } finally { fetchPrices.mockRestore(); savePrice.mockRestore(); }
  });

  it("ignores an in-flight reoptimization response and clears busy state when the workspace changes", async () => {
    const pending = deferred<WorkspaceData["proposal_state"]>();
    const reoptimizeFollowUp = {
      status: "reoptimization_required",
      path: "reoptimization",
      title: "Reoptimization path required",
      summary: "Use a compliant downtown property before resubmitting the approval packet.",
      recommended_action: "reoptimize",
      recommended_label: "Reoptimize plan",
      alternatives: [],
      guidance: [],
      notes: [],
      selected_alternative: null,
      requested_exception: null,
    };
    const tripAWorkspace: WorkspaceData = {
      ...workspacePayload,
      proposal_state: {
        ...workspacePayload.proposal_state!,
        follow_up: reoptimizeFollowUp,
        summary: {
          ...workspacePayload.proposal_state!.summary,
          approval_ready: false,
          evaluation_result_status: "non_compliant",
          follow_up_status: "reoptimization_required",
        },
      },
    };
    const tripBWorkspace: WorkspaceData = {
      ...workspacePayload,
      trip_record: {
        ...workspacePayload.trip_record,
        trip: {
          ...workspacePayload.trip_record.trip,
          trip_id: "trip-business-osaka-other",
          title: "Osaka client briefing",
        },
      },
      proposal_state: {
        ...workspacePayload.proposal_state!,
        trip_id: "trip-business-osaka-other",
        proposal_id: "proposal:trip-business-osaka-other",
        follow_up: reoptimizeFollowUp,
        summary: {
          ...workspacePayload.proposal_state!.summary,
          approval_ready: false,
          evaluation_result_status: "non_compliant",
          follow_up_status: "reoptimization_required",
        },
      },
    };
    mockedReoptimizeWorkspaceProposal.mockReturnValueOnce(pending.promise);
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(tripAWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });

    const rendered = render(
      <TestMemoryRouter>
        <WorkspacePage />
      </TestMemoryRouter>
    );
    await selectWorkspaceTab("Policy");
    await userEvent.setup().click(await screen.findByRole("button", { name: "Reoptimize" }));
    expect(mockedReoptimizeWorkspaceProposal).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Reoptimize" })).toBeDisabled();

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(tripBWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });
    rendered.rerender(
      <TestMemoryRouter>
        <WorkspacePage />
      </TestMemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Osaka client briefing" })).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "Reoptimize" })).not.toBeDisabled();

    await act(async () => {
      pending.resolve({
        ...tripAWorkspace.proposal_state!,
        follow_up: {
          ...reoptimizeFollowUp,
          status: "reoptimized",
          reoptimization_plan: {
            proposal_id: "proposal:trip-leisure-kyoto-draft",
            evaluation_id: "eval-kyoto-stale",
            reaction_kind: "narrow_candidates",
            target_label: "compliant_first",
            comparison_outcome: "preferred",
            target_title: "Stale trip A reoptimization plan",
            candidate_categories: ["lodging"],
          },
        },
      });
    });

    expect(screen.queryByTestId("reoptimization-plan")).not.toBeInTheDocument();
    expect(screen.queryByText("Stale trip A reoptimization plan")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reoptimize" })).not.toBeDisabled();
  });

  it("disables Reoptimize while a trip price save is in progress", async () => {
    const prices = {
      components: [
        {
          component: "transport",
          label: "Flights and ground travel",
          currency: "USD",
          typical_amount: 620,
          note: "",
          price_source: null,
        },
      ],
      total: null,
      priced_component_count: 1,
      unpriced_component_count: 0,
    };
    const pendingSave = deferred<typeof prices>();
    const fetchPrices = vi.spyOn(workspaceApi, "fetchTripPrices").mockResolvedValue(prices);
    const savePrice = vi.spyOn(workspaceApi, "saveTripPrice").mockReturnValue(pendingSave.promise);
    mockedFetchWorkspace.mockResolvedValue({
      ...workspacePayload,
      proposal_state: null,
      view_model: null,
    });
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve({
        ...workspacePayload,
        proposal_state: {
          ...workspacePayload.proposal_state!,
          follow_up: {
            status: "reoptimization_required",
            path: "reoptimization",
            title: "Reoptimization path required",
            summary: "Use a compliant downtown property before resubmitting the approval packet.",
            recommended_action: "reoptimize",
            recommended_label: "Reoptimize plan",
            alternatives: [],
            guidance: [],
            notes: [],
            selected_alternative: null,
            requested_exception: null,
          },
          summary: {
            ...workspacePayload.proposal_state!.summary,
            approval_ready: false,
            evaluation_result_status: "non_compliant",
            follow_up_status: "reoptimization_required",
          },
        },
      }),
      trips: Promise.resolve(tripComparisonPayload),
    });

    try {
      renderWorkspacePage();
      await selectWorkspaceTab("Budget");
      await userEvent.setup().click(
        await screen.findByRole("button", { name: "Update Flights and ground travel" })
      );
      await waitFor(() => expect(savePrice).toHaveBeenCalledTimes(1));

      await selectWorkspaceTab("Policy");
      const reoptimizeButton = await screen.findByRole("button", { name: "Reoptimize" });
      expect(reoptimizeButton).toBeDisabled();
      expect(mockedReoptimizeWorkspaceProposal).not.toHaveBeenCalled();

      await act(async () => {
        pendingSave.resolve(prices);
      });
    } finally {
      fetchPrices.mockRestore();
      savePrice.mockRestore();
    }
  });

  it("keeps the newer planning mode and panel when an older feedback success arrives", async () => {
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const firstPresentation = "presentation:kyoto:before-mode-change";
    const updatedPresentation = "presentation:kyoto:after-mode-change";
    const initialWorkspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          { presentation_id: firstPresentation, summary: "Initial panel", surfaced_option_ids: [optionId] },
        ],
      },
    };
    const updatedWorkspace: WorkspaceData = {
      ...initialWorkspace,
      session: {
        ...initialWorkspace.session,
        selected_planning_mode: "delegated",
        recent_option_presentations: [
          { presentation_id: updatedPresentation, summary: "Updated panel", surfaced_option_ids: [optionId] },
        ],
      },
    };
    const earlierFeedback = deferred<WorkspaceData>();
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(initialWorkspace) });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: initialWorkspace.session,
      activity_log: initialWorkspace.activity_log,
    });
    mockedUpdateWorkspacePlanningMode.mockResolvedValue(updatedWorkspace);
    mockedSubmitPlannerOptionFeedback
      .mockReturnValueOnce(earlierFeedback.promise)
      .mockResolvedValueOnce(updatedWorkspace);

    const user = userEvent.setup();
    renderWorkspacePage();
    await waitFor(() => {
      expect(screen.queryByText("Loading planner conversation...")).not.toBeInTheDocument();
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    async function acceptRenderedOption(presentationId: string) {
      const button = await waitFor(() => {
        const button = getPlannerHost().shadowRoot?.querySelector<HTMLButtonElement>(
          `[data-planner-response-action="accept"][data-planner-option-id="${optionId}"]` +
            `[data-planner-presentation-id="${presentationId}"]`
        );
        if (!button) {
          throw new Error(`The accept button for ${presentationId} is not rendered`);
        }
        return button;
      });
      await user.click(button);
    }

    await acceptRenderedOption(firstPresentation);
    expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledWith(
      "trip-leisure-kyoto-draft", optionId, "accept", "decision:save-baseline", firstPresentation
    );
    const delegated = screen.getByRole("radio", { name: /Delegated/ });
    await user.click(delegated);
    await waitFor(() => expect(delegated).toBeChecked());

    await act(async () => {
      earlierFeedback.resolve(initialWorkspace);
      await earlierFeedback.promise;
    });

    expect(delegated).toBeChecked();
    await acceptRenderedOption(updatedPresentation);
    expect(mockedSubmitPlannerOptionFeedback).toHaveBeenLastCalledWith(
      "trip-leisure-kyoto-draft", optionId, "accept", "decision:save-baseline", updatedPresentation
    );
  });

  it.each([
    {
      name: "preserves the first feedback success when the second request fails",
      outcome: "fails",
      expectedLabel: "Route updated by the first feedback",
    },
    {
      name: "keeps a newer feedback success when the first response arrives late",
      outcome: "succeeds",
      expectedLabel: "Route updated by the second feedback",
    },
  ])("$name", async ({ outcome, expectedLabel }) => {
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const presentationId = "presentation:kyoto:concurrent-feedback";
    const originalWorkspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          { presentation_id: presentationId, summary: "Current panel", surfaced_option_ids: [optionId] },
        ],
      },
    };
    const workspaceWithRouteLabel = (label: string): WorkspaceData => ({
      ...originalWorkspace,
      planner_panel_state: {
        ...originalWorkspace.planner_panel_state,
        option_set: {
          ...originalWorkspace.planner_panel_state.option_set,
          options: [{
            ...originalWorkspace.planner_panel_state.option_set.options[0],
            label,
          }],
        },
      },
    });
    const firstFeedback = deferred<WorkspaceData>();
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(originalWorkspace) });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: originalWorkspace.session,
      activity_log: originalWorkspace.activity_log,
    });
    mockedSubmitPlannerOptionFeedback.mockReturnValueOnce(firstFeedback.promise);
    if (outcome === "fails") {
      mockedSubmitPlannerOptionFeedback.mockRejectedValueOnce(new Error("The second feedback request failed"));
    } else {
      mockedSubmitPlannerOptionFeedback.mockResolvedValueOnce(workspaceWithRouteLabel(expectedLabel));
    }

    const user = userEvent.setup();
    renderWorkspacePage();
    const button = await waitFor(() => {
      const button = getPlannerHost().shadowRoot?.querySelector<HTMLButtonElement>(
        `[data-planner-response-action="accept"][data-planner-option-id="${optionId}"]` +
          `[data-planner-presentation-id="${presentationId}"]`
      );
      if (!button) {
        throw new Error("The current accept button is not rendered");
      }
      return button;
    });

    await user.click(button);
    await user.click(button);
    expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(2);
    if (outcome === "fails") {
      expect(await screen.findByText("The second feedback request failed")).toBeInTheDocument();
    } else {
      await waitFor(() => expect(getPlannerHost().shadowRoot?.textContent).toContain(expectedLabel));
    }

    await act(async () => {
      firstFeedback.resolve(workspaceWithRouteLabel("Route updated by the first feedback"));
      await firstFeedback.promise;
    });

    expect(getPlannerHost().shadowRoot?.textContent).toContain(expectedLabel);
  });

  it("keeps stale recovery active when a delayed feedback success arrives after a 409 conflict starts recovery", async () => {
    const p1 = "presentation:kyoto:delayed-success-p1";
    const p2 = "presentation:kyoto:delayed-success-p2";
    const optionId = "scenario:trip-leisure-kyoto-draft:1";
    const p1Workspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: p1,
            summary: "P1 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
    };
    const p2Workspace: WorkspaceData = {
      ...workspacePayload,
      session: {
        ...workspacePayload.session,
        recent_option_presentations: [
          {
            presentation_id: p2,
            summary: "P2 panel",
            surfaced_option_ids: [optionId],
          },
        ],
      },
      planner_panel_state: {
        ...workspacePayload.planner_panel_state,
        option_set: {
          ...workspacePayload.planner_panel_state.option_set,
          options: [
            {
              ...workspacePayload.planner_panel_state.option_set.options[0],
              label: "P2 route",
            },
          ],
        },
      },
    };

    const firstFeedbackDeferred = deferred<WorkspaceData>();
    const recoveryDeferred = deferred<WorkspaceData>();
    mockedUseLoaderData.mockReturnValue({ workspace: Promise.resolve(p1Workspace) });
    mockedFetchPlannerSession.mockResolvedValue({
      ...plannerSessionPayload,
      session: p1Workspace.session,
      activity_log: p1Workspace.activity_log,
    });
    mockedFetchWorkspace.mockReturnValue(recoveryDeferred.promise);
    let feedbackCallCount = 0;
    mockedSubmitPlannerOptionFeedback.mockImplementation(async () => {
      feedbackCallCount += 1;
      if (feedbackCallCount === 1) {
        return firstFeedbackDeferred.promise;
      }
      throw new ApiClientError("Workspace planner presentation is stale.", {
        path: "/api/workspace/trip-leisure-kyoto-draft/planner/options/scenario:trip-leisure-kyoto-draft:1/feedback",
        status: 409,
        statusText: "Conflict",
      });
    });

    const view = renderWorkspacePage();

    await waitFor(() => {
      expect(screen.queryByText("Loading planner conversation...")).not.toBeInTheDocument();
      expect(getPlannerHost().shadowRoot?.querySelector('[aria-label="Planner side panel"]')).toBeTruthy();
    });

    await waitFor(() => {
      const mountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(mountNode).not.toBeNull();
      fireEvent(
        mountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(1);
    });

    await waitFor(() => {
      const mountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(mountNode).not.toBeNull();
      fireEvent(
        mountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(2);
    });

    await waitFor(() => {
      expect(mockedFetchWorkspace).toHaveBeenCalledWith("trip-leisure-kyoto-draft");
      expect(screen.getByText("Refreshing planner panel...")).toBeInTheDocument();
    });

    await act(async () => {
      firstFeedbackDeferred.resolve(p1Workspace);
      await firstFeedbackDeferred.promise;
    });
    expect(screen.getByText("Refreshing planner panel...")).toBeInTheDocument();

    const blockedMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
    expect(blockedMountNode).not.toBeNull();
    fireEvent(
      blockedMountNode as Element,
      new CustomEvent("planner-response-accept", {
        detail: { option_id: optionId, action_type: "accept", decision_id: null },
      })
    );
    expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(2);

    recoveryDeferred.resolve(p2Workspace);
    await waitFor(() => {
      expect(getPlannerHost().shadowRoot?.textContent).toContain("P2 route");
    });

    await waitFor(() => {
      const recoveredMountNode = view.container.querySelector(".planner-panel-host")?.shadowRoot?.lastElementChild;
      expect(recoveredMountNode).not.toBeNull();
      fireEvent(
        recoveredMountNode as Element,
        new CustomEvent("planner-response-accept", {
          detail: { option_id: optionId, action_type: "accept", decision_id: null },
        })
      );
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenCalledTimes(3);
      expect(mockedSubmitPlannerOptionFeedback).toHaveBeenLastCalledWith(
        "trip-leisure-kyoto-draft",
        optionId,
        "accept",
        null,
        p2
      );
    });
  });

  it("clears map and day plan after rejecting the sole route across tab transition and reload, and restores them on reopen without creating a new trip", async () => {
    vi.stubEnv("VITE_GOOGLE_MAPS_BROWSER_API_KEY", "test-key");
    const soleScenario = {
      ...workspacePayload.runtime_scenario_comparison.scenarios[0],
      route_option_id: "scenario:trip-leisure-kyoto-draft:1",
      state: "baseline" as const,
      status: "recommended",
      recommended_for_selection: true,
    };
    const soleActiveWorkspace: WorkspaceData = {
      ...workspacePayload,
      saved_scenarios: [workspacePayload.saved_scenarios[0]],
      scenario_search: {
        ...workspacePayload.scenario_search,
        scenarios: [workspacePayload.scenario_search.scenarios[0]],
      },
      route_comparison: {
        ...workspacePayload.runtime_scenario_comparison,
        lead_scenario_id: soleScenario.scenario_id,
        scenarios: [soleScenario],
      },
      runtime_scenario_comparison: {
        ...workspacePayload.runtime_scenario_comparison,
        lead_scenario_id: soleScenario.scenario_id,
        scenarios: [soleScenario],
      },
    };
    const rejectedScenario = {
      ...soleScenario,
      state: "rejected" as const,
      status: "rejected",
      recommended_for_selection: false,
      comparison_note: "Rejected route kept in comparison history.",
      delta: null,
    };
    const rejectedComparison = {
      ...workspacePayload.runtime_scenario_comparison,
      summary: "All measured routes have been rejected. Reopen a route to compare it again.",
      lead_scenario_id: null,
      scenarios: [rejectedScenario],
    };
    const soleRejectedWorkspace: WorkspaceData = {
      ...soleActiveWorkspace,
      route_comparison: rejectedComparison,
      runtime_scenario_comparison: rejectedComparison,
    };

    mockedSubmitRouteOptionAction
      .mockResolvedValueOnce(soleRejectedWorkspace)
      .mockResolvedValueOnce(soleActiveWorkspace);

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(soleActiveWorkspace),
      trips: Promise.resolve([tripComparisonPayload[0]]),
    });

    const firstMount = renderWorkspacePage();

    await selectWorkspaceTab("Compare");
    const detailDisclosure = screen.getByTestId("compare-detail-disclosure");
    fireEvent.click(within(detailDisclosure).getByText("Compare in detail, and keep or reject a route"));
    const routeActions = screen.getByLabelText("Kyoto base with Uji day trip route actions");
    fireEvent.click(within(routeActions).getByRole("button", { name: "Reject" }));

    await waitFor(() => {
      expect(mockedSubmitRouteOptionAction).toHaveBeenCalledWith(
        "trip-leisure-kyoto-draft",
        "scenario:trip-leisure-kyoto-draft:1",
        "reject"
      );
      expect(screen.getByText("All measured routes have been rejected.")).toBeInTheDocument();
    });

    // Tab transition without reload: Map and Day plan agree that no route is active.
    await selectWorkspaceTab("Map");
    expect(screen.getByRole("heading", { name: "No active route" })).toBeInTheDocument();
    const mapPreviewChips = screen.getByLabelText("Map scenario previews");
    expect(
      within(mapPreviewChips).getByRole("button", { name: "1. Kyoto base with Uji day trip" })
    ).toHaveAttribute("aria-pressed", "false");
    expect(within(mapPreviewChips).queryByRole("button", { pressed: true })).not.toBeInTheDocument();
    expect(screen.queryByText(/Route sketch for/i)).not.toBeInTheDocument();
    expect(screen.queryByText("Schematic preview — not a live map")).not.toBeInTheDocument();
    expect(screen.queryByRole("group", { name: /Google map/i })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Day plan is not ready yet" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Trip timeline sequence")).not.toBeInTheDocument();

    // Reload with the persisted rejected-only workspace.
    firstMount.unmount();
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(soleRejectedWorkspace),
      trips: Promise.resolve([tripComparisonPayload[0]]),
    });

    renderWorkspacePage();

    await selectWorkspaceTab("Compare");
    expect(screen.getByText("All measured routes have been rejected.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "No active route" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Reopen Kyoto base with Uji day trip" })
    ).toBeInTheDocument();

    await selectWorkspaceTab("Map");
    expect(screen.getByRole("heading", { name: "No active route" })).toBeInTheDocument();
    const reloadedPreviewChips = screen.getByLabelText("Map scenario previews");
    expect(
      within(reloadedPreviewChips).getByRole("button", { name: "1. Kyoto base with Uji day trip" })
    ).toHaveAttribute("aria-pressed", "false");
    expect(
      within(reloadedPreviewChips).queryByRole("button", { pressed: true })
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/Route sketch for/i)).not.toBeInTheDocument();
    expect(screen.queryByText("Schematic preview — not a live map")).not.toBeInTheDocument();
    expect(screen.queryByRole("group", { name: /Google map/i })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Day plan is not ready yet" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Trip timeline sequence")).not.toBeInTheDocument();

    // Reopen the sole rejected route and confirm Map + Day plan restore on the same trip.
    await selectWorkspaceTab("Compare");
    fireEvent.click(screen.getByRole("button", { name: "Reopen Kyoto base with Uji day trip" }));
    await waitFor(() => {
      expect(mockedSubmitRouteOptionAction).toHaveBeenLastCalledWith(
        "trip-leisure-kyoto-draft",
        "scenario:trip-leisure-kyoto-draft:1",
        "reopen"
      );
      expect(screen.getByText("Route returned to the active comparison.")).toBeInTheDocument();
    });

    await selectWorkspaceTab("Map");
    expect(
      screen.getByRole("heading", { level: 2, name: /Kyoto base with Uji day trip/ })
    ).toBeInTheDocument();
    const restoredPreviewChips = screen.getByLabelText("Map scenario previews");
    expect(
      within(restoredPreviewChips).getByRole("button", { name: "1. Kyoto base with Uji day trip" })
    ).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("heading", { name: "Trip rhythm and day sequence" })).toBeInTheDocument();
    expect(screen.getByLabelText("Trip timeline sequence")).toHaveTextContent(/Kyoto/i);
    expect(screen.getByText("Spring Kyoto anniversary draft")).toBeInTheDocument();
  });

  it("selects the second eligible lead on refresh when the implicitly selected first route becomes rejected", async () => {
    const initialWorkspace: WorkspaceData = {
      ...workspacePayload,
      route_comparison: {
        ...workspacePayload.runtime_scenario_comparison,
        lead_scenario_id: "scenario:trip-leisure-kyoto-draft:1",
        scenarios: workspacePayload.runtime_scenario_comparison.scenarios.map((scenario, index) => ({
          ...scenario,
          state: index === 0 ? ("baseline" as const) : ("active" as const),
        })),
      },
      runtime_scenario_comparison: {
        ...workspacePayload.runtime_scenario_comparison,
        lead_scenario_id: "scenario:trip-leisure-kyoto-draft:1",
        scenarios: workspacePayload.runtime_scenario_comparison.scenarios.map((scenario, index) => ({
          ...scenario,
          state: index === 0 ? ("baseline" as const) : ("active" as const),
        })),
      },
    };
    const refreshedComparison = {
      ...workspacePayload.runtime_scenario_comparison,
      lead_scenario_id: "scenario:trip-leisure-kyoto-draft:2",
      scenarios: [
        {
          ...workspacePayload.runtime_scenario_comparison.scenarios[0],
          state: "rejected" as const,
          status: "rejected",
          recommended_for_selection: false,
          delta: null,
        },
        {
          ...workspacePayload.runtime_scenario_comparison.scenarios[1],
          state: "baseline" as const,
          status: "recommended",
          recommended_for_selection: true,
        },
      ],
    };
    const refreshedWorkspace: WorkspaceData = {
      ...initialWorkspace,
      route_comparison: refreshedComparison,
      runtime_scenario_comparison: refreshedComparison,
    };

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(initialWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });

    const view = renderWorkspacePage();
    await selectWorkspaceTab("Map");
    expect(
      screen.getByRole("heading", { name: "Route sketch for Kyoto base with Uji day trip" })
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Trip timeline sequence")).toHaveTextContent(/Uji/i);

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(refreshedWorkspace),
      trips: Promise.resolve(tripComparisonPayload),
    });
    view.rerender(
      <TestMemoryRouter>
        <WorkspacePage />
      </TestMemoryRouter>
    );

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Route sketch for Kyoto plus Osaka fallback" })
      ).toBeInTheDocument();
    });
    const previewChips = screen.getByLabelText("Map scenario previews");
    expect(
      within(previewChips).getByRole("button", { name: "1. Kyoto base with Uji day trip" })
    ).toHaveAttribute("aria-pressed", "false");
    expect(
      within(previewChips).getByRole("button", { name: "2. Kyoto plus Osaka fallback" })
    ).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByLabelText("Trip timeline sequence")).toHaveTextContent(/Osaka/i);
  });

  it("clears an implicitly selected sole route that becomes rejected on refresh while preserving explicit selection from Compare", async () => {
    const soleActiveScenario = {
      ...workspacePayload.runtime_scenario_comparison.scenarios[0],
      route_option_id: "scenario:trip-leisure-kyoto-draft:1",
      state: "baseline" as const,
      status: "recommended",
      recommended_for_selection: true,
    };
    const soleActiveWorkspace: WorkspaceData = {
      ...workspacePayload,
      saved_scenarios: [workspacePayload.saved_scenarios[0]],
      scenario_search: {
        ...workspacePayload.scenario_search,
        scenarios: [workspacePayload.scenario_search.scenarios[0]],
      },
      route_comparison: {
        ...workspacePayload.runtime_scenario_comparison,
        lead_scenario_id: soleActiveScenario.scenario_id,
        scenarios: [soleActiveScenario],
      },
      runtime_scenario_comparison: {
        ...workspacePayload.runtime_scenario_comparison,
        lead_scenario_id: soleActiveScenario.scenario_id,
        scenarios: [soleActiveScenario],
      },
    };
    const makeRejectedWorkspace = (): WorkspaceData => {
      const rejectedComparison = {
        ...workspacePayload.runtime_scenario_comparison,
        summary: "All measured routes have been rejected. Reopen a route to compare it again.",
        lead_scenario_id: null,
        scenarios: [
          {
            ...soleActiveScenario,
            state: "rejected" as const,
            status: "rejected",
            recommended_for_selection: false,
            delta: null,
          },
        ],
      };
      return {
        ...soleActiveWorkspace,
        route_comparison: rejectedComparison,
        runtime_scenario_comparison: rejectedComparison,
      };
    };

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(soleActiveWorkspace),
      trips: Promise.resolve([tripComparisonPayload[0]]),
    });

    const view = renderWorkspacePage();
    await selectWorkspaceTab("Map");
    expect(
      screen.getByRole("heading", { name: "Route sketch for Kyoto base with Uji day trip" })
    ).toBeInTheDocument();

    // Refresh where the implicitly selected route became rejected -> Map and Day plan clear.
    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(makeRejectedWorkspace()),
      trips: Promise.resolve([tripComparisonPayload[0]]),
    });
    view.rerender(
      <TestMemoryRouter>
        <WorkspacePage />
      </TestMemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "No active route" })).toBeInTheDocument();
    });
    expect(screen.getByRole("heading", { name: "Day plan is not ready yet" })).toBeInTheDocument();

    // Explicit inspection from Compare keeps the rejected route selected across another refresh.
    await selectWorkspaceTab("Compare");
    fireEvent.click(
      screen.getByRole("button", { name: "Compare 1. Kyoto base with Uji day trip" })
    );

    mockedUseLoaderData.mockReturnValue({
      workspace: Promise.resolve(makeRejectedWorkspace()),
      trips: Promise.resolve([tripComparisonPayload[0]]),
    });
    view.rerender(
      <TestMemoryRouter>
        <WorkspacePage />
      </TestMemoryRouter>
    );

    await selectWorkspaceTab("Map");
    expect(
      screen.getByRole("heading", { name: "Route sketch for Kyoto base with Uji day trip" })
    ).toBeInTheDocument();
    const previewChips = screen.getByLabelText("Map scenario previews");
    expect(
      within(previewChips).getByRole("button", { name: "1. Kyoto base with Uji day trip" })
    ).toHaveAttribute("aria-pressed", "true");
    expect(
      screen.queryByRole("heading", { name: "Day plan is not ready yet" })
    ).not.toBeInTheDocument();
    expect(screen.getByLabelText("Trip timeline sequence")).toHaveTextContent(/Uji/i);
  });

});

async function completePortalAnswers() {
  const user = userEvent.setup();
  const zip = screen.getByLabelText("Destination ZIP");
  await user.clear(zip);
  await user.type(zip, "20001");
  const booking = screen.getByLabelText("Booking date");
  await user.clear(booking);
  await user.type(booking, "2026-12-01");
}
