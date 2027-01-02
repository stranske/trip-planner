import { startTransition, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Link, useLoaderData, useLocation, useNavigate } from "react-router-dom";

import { getApiClientErrorStatus, getErrorMessage } from "../lib/api/errors";
import { readPolicyContext } from "../lib/proposalSubmission";

import { fetchCurrentSession } from "../api/auth";
import type { TripRecord } from "../api/trips";
import {
  answerPlannerDecision,
  createNotebookItem,
  deleteNotebookItem,
  fetchPlannerSession,
  fetchTripPrices,
  fetchWorkspace,
  prepareWorkspaceProposalHandoff,
  submitWorkspacePortalHandoff,
  refreshWorkspacePortalReceipt,
  recordWorkspaceSpendEvent,
  refreshWorkspaceProposalStatus,
  reoptimizeWorkspaceProposal,
  syncWorkspacePolicy,
  retryPolicyServiceCheck,
  saveTripPrice,
  saveWorkspaceBudget,
  searchTripFlights,
  setNotebookFocus,
  setWorkspaceActiveSavedScenario,
  submitInTripPlannerEvent,
  IN_TRIP_CHANGE_SCOPES,
  IN_TRIP_TRIGGER_KINDS,
  IN_TRIP_TRIGGER_SEVERITIES,
  submitPlannerTurn,
  submitRouteOptionAction,
  submitTripForApproval,
  updateNotebookItem,
  updateWorkspacePlanningMode,
  type ActualSpendEventUpsertPayload,
  type FlightSearchResult,
  type BudgetPlanUpsertPayload,
  type BudgetWorkspaceState,
  type NotebookCategory,
  type NotebookPriority,
  type PlannerMessage,
  type PlannerSessionResponse,
  type PlannerStructuredBlock,
  type InTripChangeScope,
  type InTripTriggerEventPayload,
  type InTripTriggerKind,
  type InTripTriggerSeverity,
  type PlanningMode,
  type PlanningNotebookFocus,
  type PlanningNotebookItem,
  type PlanningNotebookState,
  type ProposalReoptimizePayload,
  type RouteOptionActionType,
  type RuntimeScenarioComparison,
  submitPlannerOptionFeedback,
  type PlannerToolCallRequest,
  type SavedScenarioRecord,
  type TripPricesState,
  type WorkspaceData,
} from "../api/workspace";
import { WorkspaceBudgetPanel } from "../components/budget/WorkspaceBudgetPanel";
import { TripPricesPanel, type FareDetail } from "../components/budget/TripPricesPanel";
import { TripMap } from "../components/maps/TripMap";
import type { MapViewScope } from "../components/maps/mapSurface";
import { PlanningModeSelector } from "../components/planner/PlanningModeSelector";
import { PlannerSidePanelSurface } from "../components/planner/PlannerSidePanelSurface";
import { TripComparison } from "../components/trips/TripComparison";
import { PlanningNotebookPanel } from "../components/workspace/PlanningNotebookPanel";
import { ApprovalPacket } from "../components/workspace/ApprovalPacket";
import { PortalTravelerAnswersForm, type PortalTravelerAnswers } from "../components/workspace/PortalTravelerAnswersForm";
import { PortalHandoffStatus } from "../components/workspace/PortalHandoffStatus";
import { PlannerPanel } from "../components/workspace/panels/PlannerPanel";
import {
  derivePolicyPanelView,
  hasSavedPolicyVerdict,
  PolicyPanel as WorkspacePolicyPanel,
} from "../components/workspace/panels/PolicyPanel";
import { RouteTradeoffsPanel } from "../components/workspace/panels/RouteTradeoffsPanel";
import {
  formatScenarioPolicyPreview,
  formatScenarioPolicyViolations,
  POLICY_PREVIEW_DISCLAIMER,
} from "../components/workspace/scenarioPolicyPreview";
import { RouteOptionWorkbench } from "../components/workspace/RouteOptionWorkbench";
import { ScenarioComparison } from "../components/workspace/ScenarioComparison";
import { AsyncRouteContent } from "../lib/routes/AsyncRouteContent";
import { BudgetPanel } from "./workspace/BudgetPanel";
import { ComparePanel } from "./workspace/ComparePanel";
import { MapPanel } from "./workspace/MapPanel";
import { NotebookPanel } from "./workspace/NotebookPanel";
import { PlanPanel } from "./workspace/PlanPanel";
import { PolicyPanel as PolicyTabPanel } from "./workspace/PolicyPanel";
import {
  buildTimelineStops,
  namedRouteOrigin,
  readableInternalStop,
  timelineStopLabels,
  type TimelineStop,
} from "./workspace/timeline";
import { formatMoney } from "../lib/money";
import { googleFlightsSearchUrl } from "../lib/fareSearch";
import { NOT_MEASURED, describeAvailability } from "../lib/metrics";
import { submitTppPortalHandoff } from "../lib/tppPortalHandoff";
import { policyCheckStatusMessage } from "../lib/policyCheckStatus";

type LoaderData = {
  workspace: Promise<WorkspaceData>;
  trips?: Promise<TripRecord[]>;
};

type WorkspaceTestWindow = Window & {
  __TRIP_PLANNER_WORKSPACE_BREAK__?: boolean;
};

type RouteSegmentFocus = {
  id: string;
  fromStopId: string | null;
  toStopId: string | null;
  fromMarkerId: string | null;
  toMarkerId: string | null;
  fromLabel: string;
  toLabel: string;
  fromIndex: number;
  toIndex: number;
  durationMinutes: number | null;
  confidence: "high" | "medium" | "low";
  unavailableReason: string | null;
};

type ScenarioReviewMetric = {
  label: string;
  value: string;
  testId?: string;
};

type WorkspacePanelVisibility = {
  showBudgetPanel: boolean;
  showPolicyPosture: boolean;
  showProposalPanel: boolean;
  showApprovalReadinessPanel: boolean;
};

type PlannerPromptSuggestion = {
  label: string;
  draft: string;
};

type WorkspaceTab = "plan" | "compare" | "map" | "budget" | "notebook" | "policy";

type ProposalLifecycleState =
  | "pending"
  | "deferred"
  | "running"
  | "failed"
  | "completed-with-follow-up"
  | "approval-ready";

type ProposalLifecyclePresentation = {
  state: ProposalLifecycleState;
  readinessLabel: string;
  title: string;
  summary: string;
};

const PLANNER_PROMPT_SUGGESTIONS: PlannerPromptSuggestion[] = [
  {
    label: "Compare routes",
    draft: "Compare the strongest route options and tell me the main tradeoffs.",
  },
  {
    label: "Save a note",
    draft: "Please remember this for later: ",
  },
  {
    label: "Record decision",
    draft: "I decided to ",
  },
  {
    label: "Update checklist",
    draft: "Add this to my planning checklist: ",
  },
  {
    label: "Revisit lodging",
    draft: "Revisit lodging options with budget, location, and transfer friction in mind.",
  },
  {
    label: "Summarize decisions",
    draft: "Summarize what we have decided, what is still open, and what you recommend next.",
  },
  {
    label: "Show rejected ideas",
    draft: "Show route or lodging ideas we considered and rejected, with the reason for each.",
  },
];

const PLANNER_BLOCK_PRESENTATION: Record<string, { label: string; order: number }> = {
  stale_option_feedback: { label: "Option feedback not recorded", order: 5 },
  next_action: { label: "Next step", order: 10 },
  next_actions: { label: "Next step", order: 10 },
  next_steps: { label: "Next step", order: 10 },
  route_option: { label: "Options considered", order: 20 },
  route_options: { label: "Options considered", order: 20 },
  options: { label: "Options considered", order: 20 },
  comparison: { label: "Tradeoffs", order: 30 },
  tradeoff: { label: "Tradeoffs", order: 30 },
  tradeoffs: { label: "Tradeoffs", order: 30 },
  notebook: { label: "Saved notes", order: 40 },
  planning_note: { label: "Saved notes", order: 40 },
  saved_note: { label: "Saved notes", order: 40 },
  saved_notes: { label: "Saved notes", order: 40 },
  rejected_option: { label: "Rejected options", order: 50 },
  rejected_options: { label: "Rejected options", order: 50 },
  question: { label: "Open questions", order: 60 },
  questions: { label: "Open questions", order: 60 },
  open_question: { label: "Open questions", order: 60 },
  decision: { label: "Decisions to make", order: 70 },
  decisions: { label: "Decisions to make", order: 70 },
  summary: { label: "Summary", order: 80 },
  traveler_input_summary: { label: "What I heard", order: 90 },
};

const ROUTE_OPTION_ACTION_SUCCESS: Record<RouteOptionActionType, string> = {
  make_baseline: "Route saved as the working baseline.",
  keep: "Route kept for later comparison.",
  reject: "Route moved out of the active comparison.",
  reopen: "Route returned to the active comparison.",
  revise: "Revision request saved for the planner.",
};

const STATUS_CARD_CLASS = "status-card";
const WORKSPACE_TABS: { id: WorkspaceTab; label: string }[] = [
  { id: "plan", label: "Plan" },
  { id: "compare", label: "Compare" },
  { id: "map", label: "Map" },
  { id: "budget", label: "Budget" },
  { id: "notebook", label: "Notebook" },
  { id: "policy", label: "Policy" },
];

function workspaceTabButtonId(tabId: WorkspaceTab) {
  return `workspace-tab-${tabId}`;
}

function workspaceTabPanelId(tabId: WorkspaceTab) {
  return `workspace-panel-${tabId}`;
}

function formatTravelerToken(value: string | null | undefined, fallback = "Not set yet"): string {
  if (!value) {
    return fallback;
  }
  return value
    .replace(/[_-]/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function formatDateRange(startDate: string | null, endDate: string | null): string {
  if (!startDate && !endDate) {
    return "Dates not set yet";
  }
  if (!startDate || !endDate) {
    const singleDate = startDate ?? endDate;
    return singleDate ? formatDate(singleDate) : "Dates not set yet";
  }
  return `${formatDate(startDate)} to ${formatDate(endDate)}`;
}

/** Place names for a route, origin first; internal stop ids only when nothing better exists. */
function displayStops(scenario: { route_sequence: string[]; route_stops?: string[] }): string[] {
  return scenario.route_stops && scenario.route_stops.length > 0
    ? scenario.route_stops
    : scenario.route_sequence.map((stop) => readableInternalStop(stop, []));
}

type ScenarioSelectionState = {
  scenarioId: string | null;
  isExplicit: boolean;
};

function isRejectedComparisonScenario(
  scenario: RuntimeScenarioComparison["scenarios"][number]
): boolean {
  return scenario.state === "rejected" || scenario.status === "rejected";
}

function resolveEligibleComparisonScenario(
  comparison: RuntimeScenarioComparison
): RuntimeScenarioComparison["scenarios"][number] | null {
  const eligible = comparison.scenarios.filter(
    (scenario) => !isRejectedComparisonScenario(scenario)
  );
  return (
    eligible.find((scenario) => scenario.scenario_id === comparison.lead_scenario_id) ??
    eligible[0] ??
    null
  );
}

function resolveEligibleScenarios(workspace: WorkspaceData) {
  const comparison = resolveRouteComparison(workspace);
  const rejectedIds = new Set(
    comparison.scenarios
      .filter((scenario) => isRejectedComparisonScenario(scenario))
      .map((scenario) => scenario.scenario_id)
  );
  const eligibleScenarios = workspace.scenario_search.scenarios.filter(
    (scenario) => !rejectedIds.has(scenario.scenario_id)
  );
  return {
    comparison,
    eligibleScenarios,
    eligibleScenarioIds: new Set(eligibleScenarios.map((scenario) => scenario.scenario_id)),
  };
}

function isPendingInTripRevision(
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

function resolveActiveScenario(workspace: WorkspaceData) {
  const currentSavedScenarioId = workspace.session.current_saved_scenario_id;
  const savedScenario =
    workspace.saved_scenarios.find((scenario) => scenario.saved_scenario_id === currentSavedScenarioId) ??
    workspace.saved_scenarios[0];

  const activeVersion = savedScenario?.versions.find(
    (version) => version.version_id === savedScenario.current_version_id
  );
  const itineraryScenarioId = activeVersion?.snapshot_refs.itinerary_scenario_id;
  const { comparison, eligibleScenarios, eligibleScenarioIds } = resolveEligibleScenarios(workspace);

  const matchedScenario = eligibleScenarios.find(
    (scenario) => scenario.scenario_id === itineraryScenarioId
  );
  const pendingRevision = isPendingInTripRevision(
    savedScenario,
    activeVersion,
    eligibleScenarioIds
  );

  return {
    savedScenario,
    activeVersion,
    isPendingRevision: pendingRevision,
    scenario: pendingRevision
      ? null
      : (matchedScenario ??
        eligibleScenarios.find((scenario) => scenario.scenario_id === comparison.lead_scenario_id) ??
        eligibleScenarios[0] ??
        null),
  };
}

function resolveRouteComparison(workspace: WorkspaceData) {
  return workspace.route_comparison ?? workspace.runtime_scenario_comparison;
}

function resolveMapScenarioId(workspace: WorkspaceData): string | null {
  const comparison = resolveRouteComparison(workspace);
  const eligibleIds = new Set(
    comparison.scenarios
      .filter((scenario) => !isRejectedComparisonScenario(scenario))
      .map((scenario) => scenario.scenario_id)
  );
  const activeResolution = resolveActiveScenario(workspace);
  if (activeResolution.isPendingRevision) {
    return null;
  }
  const activeScenario = activeResolution.scenario;
  if (
    activeScenario?.scenario_id &&
    (comparison.scenarios.length === 0 || eligibleIds.has(activeScenario.scenario_id))
  ) {
    return activeScenario.scenario_id;
  }
  return resolveEligibleComparisonScenario(comparison)?.scenario_id ?? null;
}

function reconcileScenarioSelection(
  current: ScenarioSelectionState,
  nextWorkspace: WorkspaceData
): ScenarioSelectionState {
  if (!current.isExplicit && resolveActiveScenario(nextWorkspace).isPendingRevision) {
    return {
      scenarioId: null,
      isExplicit: false,
    };
  }
  const scenarios = resolveRouteComparison(nextWorkspace).scenarios;
  if (current.scenarioId !== null) {
    const matched = scenarios.find((scenario) => scenario.scenario_id === current.scenarioId);
    if (matched && (current.isExplicit || !isRejectedComparisonScenario(matched))) {
      return current;
    }
  }
  return {
    scenarioId: resolveMapScenarioId(nextWorkspace),
    isExplicit: false,
  };
}

function isTimelineStopFocused(
  stop: TimelineStop,
  segment: RouteSegmentFocus | null,
  duplicateStopIds?: ReadonlySet<string>
): boolean {
  if (segment == null) {
    return false;
  }
  if (
    stop.markerId != null &&
    (segment.fromMarkerId != null || segment.toMarkerId != null)
  ) {
    return stop.markerId === segment.fromMarkerId || stop.markerId === segment.toMarkerId;
  }
  if (segment.fromStopId != null || segment.toStopId != null) {
    const needsIndexMatch = duplicateStopIds?.has(stop.stopId) ?? false;
    return (
      (stop.stopId === segment.fromStopId && (!needsIndexMatch || stop.routeIndex === segment.fromIndex)) ||
      (stop.stopId === segment.toStopId && (!needsIndexMatch || stop.routeIndex === segment.toIndex))
    );
  }
  return stop.routeIndex === segment.fromIndex || stop.routeIndex === segment.toIndex;
}

function fallbackSegmentId(scenarioId: string, routeSequence: string[], index: number): string {
  const fromStop = routeSequence[index];
  const toStop = routeSequence[index + 1];
  return `${scenarioId}-${fromStop}-${index}-${scenarioId}-${toStop}-${index + 1}`;
}

function routeSegmentFocusesFor(
  scenario: RuntimeScenarioComparison["scenarios"][number] | null
): RouteSegmentFocus[] {
  if (scenario == null) {
    return [];
  }

  const markers = scenario.map_view?.place_markers ?? [];
  const markerById = new Map(markers.map((marker) => [marker.id, marker]));
  const providerSegments = scenario.map_view?.rough_route_geometry ?? [];
  if (providerSegments.length > 0) {
    return providerSegments.flatMap((segment) => {
      const fromMarker = markerById.get(segment.from_marker_id);
      const toMarker = markerById.get(segment.to_marker_id);
      if (fromMarker == null || toMarker == null) {
        return [];
      }
      return [
        {
          id: segment.id,
          fromStopId: segment.from_stop_id ?? fromMarker.source_id,
          toStopId: segment.to_stop_id ?? toMarker.source_id,
          fromMarkerId: segment.from_marker_id,
          toMarkerId: segment.to_marker_id,
          fromLabel: segment.from_label,
          toLabel: segment.to_label,
          fromIndex: segment.from_route_index ?? fromMarker.route_index,
          toIndex: segment.to_route_index ?? toMarker.route_index,
          durationMinutes: segment.duration_minutes ?? null,
          confidence: segment.confidence ?? scenario.map_view?.confidence.level ?? "medium",
          unavailableReason: segment.unavailable_reason ?? null,
        },
      ];
    });
  }

  const stops = displayStops(scenario);
  const rawStops =
    scenario.route_stops && scenario.route_stops.length > 0
      ? scenario.route_stops
      : scenario.route_sequence;
  return stops.slice(0, -1).map((fromStop, index) => ({
    id: fallbackSegmentId(scenario.scenario_id, rawStops, index),
    fromStopId: scenario.route_sequence[index] ?? rawStops[index] ?? null,
    toStopId: scenario.route_sequence[index + 1] ?? rawStops[index + 1] ?? null,
    fromMarkerId: null,
    toMarkerId: null,
    fromLabel: fromStop,
    toLabel: stops[index + 1],
    fromIndex: index,
    toIndex: index + 1,
    durationMinutes:
      stops.length > 1
        ? Math.max(0, Math.round(scenario.metrics.travel_minutes / (stops.length - 1)))
        : null,
    confidence: scenario.feasible ? "medium" : "low",
    unavailableReason:
      "Provider distance is not available; duration is estimated from ranked scenario timing.",
  }));
}

function resolveRouteSegmentFocus(
  scenario: RuntimeScenarioComparison["scenarios"][number] | null,
  selectedSegmentId: string | null
): RouteSegmentFocus | null {
  const segments = routeSegmentFocusesFor(scenario);
  if (segments.length === 0) {
    return null;
  }
  return segments.find((segment) => segment.id === selectedSegmentId) ?? segments[0];
}

function timelineFocusNotes(
  ledger: WorkspaceData["planning_ledger"] | undefined,
  scenario: RuntimeScenarioComparison["scenarios"][number] | null,
  segment: RouteSegmentFocus | null
): string[] {
  const entries = ledger?.entries ?? [];
  if (entries.length === 0 || scenario == null) {
    return [];
  }
  const routeIds = new Set(
    [scenario.scenario_id, scenario.route_option_id, segment?.id].filter(
      (value): value is string => Boolean(value)
    )
  );
  return entries
    .filter((entry) => entry.status !== "superseded")
    .filter((entry) => {
      const metadata = entry.metadata ?? {};
      const refs = [
        entry.related_option_id,
        entry.related_decision_id,
        ...entry.source_refs,
        metadata["route_option_id"],
        metadata["scenario_id"],
        metadata["route_segment_id"],
        metadata["map_segment_id"],
        metadata["selected_segment_id"],
      ];
      return refs.some((ref) => typeof ref === "string" && routeIds.has(ref));
    })
    .map((entry) => entry.summary.trim())
    .filter(Boolean)
    .slice(0, 3);
}

function useCompactWorkspaceLayout(): boolean {
  const [isCompact, setIsCompact] = useState(() =>
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function"
      ? window.matchMedia("(max-width: 820px)").matches
      : false
  );

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }

    const mediaQuery = window.matchMedia("(max-width: 820px)");
    const updateLayout = (event: MediaQueryListEvent | MediaQueryList) => {
      setIsCompact(event.matches);
    };

    updateLayout(mediaQuery);

    if (typeof mediaQuery.addEventListener === "function") {
      mediaQuery.addEventListener("change", updateLayout);
      return () => mediaQuery.removeEventListener("change", updateLayout);
    }

    mediaQuery.addListener(updateLayout);
    return () => mediaQuery.removeListener(updateLayout);
  }, []);

  return isCompact;
}

function formatDate(value: string): string {
  const dateOnlyMatch = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (dateOnlyMatch) {
    const [, year, month, day] = dateOnlyMatch;
    return new Intl.DateTimeFormat("en-US", {
      month: "short",
      day: "numeric",
      timeZone: "UTC",
    }).format(new Date(Date.UTC(Number(year), Number(month) - 1, Number(day))));
  }

  return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric" }).format(new Date(value));
}

function formatCurrency(amount: number, currency: string): string {
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency,
      maximumFractionDigits: 0,
    }).format(amount);
  } catch {
    return new Intl.NumberFormat("en-US", {
      maximumFractionDigits: 0,
    }).format(amount);
  }
}

function formatScenarioScore(score: number): string {
  return `${Math.round(score * 100)} / 100`;
}

function formatPolicyPosture(workspace: WorkspaceData): string {
  const presentation = workspace.view_model?.policy_presentation;
  if (presentation?.active_policy_state && presentation.posture_label) {
    return presentation.posture_label;
  }

  const proposalState = workspace.proposal_state;
  if (proposalState == null) {
    return "No approval packet yet";
  }

  if (proposalState.summary.approval_ready) {
    return "Approval-ready";
  }

  if (proposalState.summary.follow_up_status) {
    return formatFollowUpStatus(proposalState.summary.follow_up_status);
  }

  return proposalState.summary.evaluation_result_status ?? "review pending";
}

const EXPIRED_POLICY_REFRESH_ERROR =
  "Your saved travel policy has expired and could not be refreshed. Stored policy details remain advisory until a refresh succeeds.";

function isPolicyStateExpired(
  policyState: WorkspaceData["policy_state"] | null | undefined,
  nowMs = Date.now()
): boolean {
  if (policyState == null) {
    return false;
  }
  if (policyState.sync_status === "stale" || policyState.sync_status === "invalidated") {
    return true;
  }
  const freshness = policyState.freshness;
  if (freshness?.status === "stale" || freshness?.status === "invalidated") {
    return true;
  }
  if (freshness?.invalidated_at) {
    return true;
  }
  const syncStatus = policyState.sync_status;
  const freshnessStatus = freshness?.status;
  if (syncStatus === "current" || freshnessStatus === "current") {
    return false;
  }
  const hasServerStatus =
    (syncStatus != null && syncStatus !== "") ||
    (freshnessStatus != null && freshnessStatus !== "");
  if (hasServerStatus) {
    return false;
  }
  if (freshness?.fresh_until) {
    const expiryMs = Date.parse(freshness.fresh_until);
    if (!Number.isNaN(expiryMs) && expiryMs <= nowMs) {
      return true;
    }
  }
  return false;
}

function hasActivePolicyState(proposalState: WorkspaceData["proposal_state"]): boolean {
  if (proposalState == null) {
    return false;
  }

  if (proposalState.execution_id) {
    return true;
  }

  if (proposalState.summary.approval_ready) {
    return true;
  }

  if (proposalState.summary.evaluation_result_status || proposalState.summary.follow_up_status) {
    return true;
  }

  return proposalState.submission_status !== "pending" || proposalState.evaluation_status != null;
}

function deriveWorkspacePanelVisibility(workspace: WorkspaceData): WorkspacePanelVisibility {
  const viewModelVisibility = workspace.view_model?.panel_visibility;
  if (viewModelVisibility) {
    return {
      showBudgetPanel: viewModelVisibility.show_budget_panel,
      showPolicyPosture: viewModelVisibility.show_policy_posture,
      showProposalPanel: viewModelVisibility.show_proposal_panel,
      showApprovalReadinessPanel: viewModelVisibility.show_approval_readiness_panel,
    };
  }

  const isBusinessTrip = workspace.trip_record.trip.mode === "business";
  const activePolicyState = hasActivePolicyState(workspace.proposal_state);
  const showPolicyPanels = isBusinessTrip || activePolicyState;

  return {
    showBudgetPanel: true,
    showPolicyPosture: showPolicyPanels,
    showProposalPanel: showPolicyPanels,
    showApprovalReadinessPanel: showPolicyPanels,
  };
}

function buildScenarioReviewMetrics(
  workspace: WorkspaceData,
  scenario: WorkspaceData["route_comparison"]["scenarios"][number],
  panelVisibility: WorkspacePanelVisibility
): ScenarioReviewMetric[] {
  const metrics: ScenarioReviewMetric[] = [
    {
      label: "Cost",
      value: formatMoney(scenario.metrics.estimated_total),
    },
    {
      label: "Travel minutes",
      value: `${scenario.metrics.travel_minutes} min`,
    },
    {
      label: "Transfers",
      value: scenario.metrics.transfers == null ? NOT_MEASURED : `${scenario.metrics.transfers}`,
    },
    {
      label: "Feasibility",
      value: describeAvailability(scenario),
    },
  ];

  if (panelVisibility.showPolicyPosture) {
    const preview = scenario.policy_preview;
    metrics.push({
      label: "Policy preview",
      value: formatScenarioPolicyPreview(preview),
      testId: "policy-posture",
    });
  }

  return metrics;
}

function ScenarioSummaryCard({
  savedScenario,
  activeVersion,
  isActive,
  pendingRevisionNote,
  useBusy,
  useDisabled,
  useError,
  onUse,
}: {
  savedScenario: SavedScenarioRecord;
  activeVersion: SavedScenarioRecord["versions"][number] | undefined;
  isActive: boolean;
  pendingRevisionNote: string | null;
  useBusy: boolean;
  useDisabled: boolean;
  useError: string | null;
  onUse: () => void;
}) {
  return (
    <article className={`scenario-card${isActive ? " scenario-card-active" : ""}`}>
      <p className="scenario-kicker">{activeVersion?.label ?? "saved"}</p>
      <h3>{activeVersion?.title ?? savedScenario.saved_scenario_id}</h3>
      <p>{activeVersion?.summary ?? "No saved summary yet."}</p>
      {isActive ? null : pendingRevisionNote ? (
        <p className="muted-copy">{pendingRevisionNote}</p>
      ) : (
        <>
          <button
            type="button"
            className="secondary-button"
            disabled={useBusy || useDisabled}
            onClick={onUse}
          >
            {useBusy ? "Saving…" : "Use this idea"}
          </button>
          {useError ? <p className="form-error">{useError}</p> : null}
        </>
      )}
    </article>
  );
}

function formatFollowUpStatus(status: string | undefined): string {
  if (!status) {
    return "pending";
  }
  return status.replace(/_/g, " ");
}

/**
 * The request's state in words a traveller can act on. The raw transport state is "failed"
 * both when the service could not be reached and when it answered "no", so it is never shown
 * on its own.
 */
function describeSubmissionOutcome(summary: {
  submission_outcome?: string;
  submission_status?: string;
}): string {
  switch (summary.submission_outcome) {
    case "blocked_by_policy":
      return "Reviewed — blocked by policy";
    case "failed":
      return "Could not reach the policy service";
    case "not_submitted":
      return "Not submitted yet";
    case undefined:
    case null:
      break;
    default:
      return summary.submission_outcome.replace(/_/g, " ");
  }
  return summary.submission_status ? summary.submission_status.replace(/_/g, " ") : "Not submitted yet";
}

function isFailedLifecycleStatus(status: string | null | undefined): boolean {
  return status != null && ["failed", "error", "errored", "rejected", "invalid"].includes(status);
}

function isRunningLifecycleStatus(status: string | null | undefined): boolean {
  return (
    status != null &&
    ["submitted", "queued", "running", "in_progress", "processing"].includes(status)
  );
}

function shouldShowProposalRefresh(
  proposalState: NonNullable<WorkspaceData["proposal_state"]>,
  followUp: NonNullable<WorkspaceData["proposal_state"]>["follow_up"]
): boolean {
  const submissionStatus = proposalState.summary.submission_status ?? proposalState.submission_status;
  const evaluationTransportStatus =
    proposalState.summary.evaluation_transport_status ?? proposalState.evaluation_status;
  const awaitingEvaluation =
    proposalState.summary.evaluation_result_status == null &&
    (followUp?.status === "awaiting_evaluation" ||
      proposalState.summary.follow_up_status === "awaiting_evaluation" ||
      submissionStatus === "succeeded" ||
      evaluationTransportStatus === "succeeded");
  return Boolean(
    proposalState.summary.submission_requires_polling ||
      awaitingEvaluation
  );
}

function isProposalRecheckRequired(
  proposalState: WorkspaceData["proposal_state"] | null | undefined
): boolean {
  if (proposalState == null) {
    return false;
  }
  return Boolean(
    proposalState.policy_recheck?.required === true ||
      proposalState.summary.recheck_required === true ||
      proposalState.summary.evaluation_result_status === "stale" ||
      proposalState.summary.submission_outcome === "stale"
  );
}

function deriveProposalLifecyclePresentation(
  proposalState: NonNullable<WorkspaceData["proposal_state"]>,
  followUp: NonNullable<WorkspaceData["proposal_state"]>["follow_up"]
): ProposalLifecyclePresentation {
  const summary = proposalState.summary;
  if (isProposalRecheckRequired(proposalState)) {
    const defaultSummary =
      summary.recheck_reason === "policy_context_missing" ||
      proposalState.policy_recheck?.reason === "policy_context_missing"
        ? "The earlier policy check did not record the travel policy it was evaluated against. Re-run the policy check before approval."
        : summary.recheck_reason === "policy_changed" || proposalState.policy_recheck?.required === true
          ? "Travel policy changed. Re-run the policy check before approval."
          : "Prices changed. Re-run the policy check before approval.";
    return {
      state: "pending",
      readinessLabel: "Needs a new policy check",
      title: "Needs a new policy check",
      summary: summary.follow_up_summary ?? defaultSummary,
    };
  }
  const submissionStatus = summary.submission_status ?? proposalState.submission_status;
  const evaluationTransportStatus =
    summary.evaluation_transport_status ?? proposalState.evaluation_status;
  const followUpStatus = followUp?.status ?? summary.follow_up_status;
  const awaitingEvaluation =
    summary.evaluation_result_status == null &&
    (followUpStatus === "awaiting_evaluation" ||
      submissionStatus === "succeeded" ||
      evaluationTransportStatus === "succeeded");

  if (summary.approval_ready || followUpStatus === "resolved") {
    return {
      state: "approval-ready",
      readinessLabel: "Ready for approval",
      title: "Approval packet is ready",
      summary:
        summary.follow_up_summary ??
        summary.submission_summary ??
        "Policy evaluation passed and the workspace is ready for approval handling.",
    };
  }

  if (summary.submission_outcome === "blocked_by_policy") {
    return {
      state: "completed-with-follow-up",
      readinessLabel: "Blocked by policy",
      title: "Travel policy blocked this request",
      summary:
        "The policy service answered: this trip needs the items listed before it can be approved.",
    };
  }

  if (isFailedLifecycleStatus(submissionStatus) || isFailedLifecycleStatus(evaluationTransportStatus)) {
    return {
      state: "failed",
      readinessLabel: "Needs policy retry",
      title: "Live policy execution needs attention",
      summary:
        summary.submission_summary ??
        "The proposal could not complete a live policy run. Review the transport failure before retrying.",
    };
  }

  if (
    summary.evaluation_result_status != null ||
    (followUpStatus != null && followUpStatus !== "awaiting_evaluation")
  ) {
    const needsException =
      followUpStatus === "exception_required" ||
      followUpStatus === "exception_requested" ||
      followUpStatus === "reoptimization_required" ||
      summary.evaluation_result_status === "non_compliant";
    return {
      state: "completed-with-follow-up",
      readinessLabel: needsException ? "Needs exception" : "Needs follow-up",
      title: "Policy review finished with follow-up",
      summary:
        summary.follow_up_summary ??
        "The live policy run completed and the workspace now needs remediation or exception handling.",
    };
  }

  if (submissionStatus === "deferred" || evaluationTransportStatus === "deferred") {
    return {
      state: "deferred",
      readinessLabel: "Waiting for policy review",
      title: "Policy review is deferred",
      summary:
        summary.submission_summary ??
        "The remote policy service accepted the proposal and deferred the final verdict.",
    };
  }

  if (
    awaitingEvaluation ||
    summary.submission_requires_polling ||
    isRunningLifecycleStatus(submissionStatus) ||
    isRunningLifecycleStatus(evaluationTransportStatus)
  ) {
    return {
      state: "running",
      readinessLabel: "Waiting for policy review",
      title: awaitingEvaluation ? "Awaiting policy evaluation result" : "Policy review is running",
      summary:
        summary.follow_up_summary ??
        summary.submission_summary ??
        "The workspace is waiting for the latest remote policy execution result.",
    };
  }

  return {
    state: "pending",
    readinessLabel: "Waiting for policy review",
    title: "Approval packet is pending",
    summary: "Build and submit the approval packet to start live policy execution for this workspace.",
  };
}

function hasRenderableFollowUp(
  followUp: NonNullable<WorkspaceData["proposal_state"]>["follow_up"]
): followUp is NonNullable<NonNullable<WorkspaceData["proposal_state"]>["follow_up"]> {
  return Boolean(followUp?.status && followUp?.title && followUp?.summary);
}

function buildProposalReoptimizePayload(
  followUp: NonNullable<WorkspaceData["proposal_state"]>["follow_up"]
): ProposalReoptimizePayload {
  const comparableRefs: Record<string, string[]> = {};
  const candidates = [
    ...(followUp?.selected_alternative ? [followUp.selected_alternative] : []),
    ...(followUp?.alternatives ?? []),
  ];
  for (const item of candidates) {
    const category = item.category?.trim();
    const ref = item.comparable_ref?.trim();
    if (!category || !ref) {
      continue;
    }
    const existing = comparableRefs[category] ?? [];
    if (!existing.includes(ref)) {
      comparableRefs[category] = [...existing, ref];
    }
  }
  return {
    comparable_refs: comparableRefs,
    justification_refs: {},
  };
}

function rebuildNotebookState(
  notebook: PlanningNotebookState,
  items: PlanningNotebookItem[]
): PlanningNotebookState {
  const activeItems = items.filter((i) => i.status === "active");
  const completedItems = items.filter((i) => i.status === "completed");
  const byCategory: Record<string, PlanningNotebookItem[]> = {};
  for (const item of activeItems) {
    (byCategory[item.category] ??= []).push(item);
  }
  return {
    ...notebook,
    items,
    summary: {
      total_count: items.length,
      active_count: activeItems.length,
      completed_count: completedItems.length,
      active_items: activeItems,
      completed_items: completedItems,
      by_category: byCategory,
    },
  };
}

function mergeWorkspaceBudgetState(
  workspace: WorkspaceData,
  budgetState: BudgetWorkspaceState
): WorkspaceData {
  const budgetPlanId = budgetState.budget_plan?.budget_plan_id ?? null;

  return {
    ...workspace,
    budget_state: budgetState,
    trip_record: {
      ...workspace.trip_record,
      artifact_refs: {
        ...workspace.trip_record.artifact_refs,
        budget_state_id: budgetPlanId,
      },
    },
    session: {
      ...workspace.session,
      active_budget_plan_id: budgetPlanId,
    },
  };
}

function workspacePresentationId(
  session: Pick<WorkspaceData["session"], "recent_option_presentations"> | null | undefined
): string | null {
  const presentationId = session?.recent_option_presentations?.[0]?.presentation_id?.trim();
  return presentationId ? presentationId : null;
}

function workspaceIncludesActivity(
  current: WorkspaceData,
  nextWorkspace: WorkspaceData
): boolean {
  const nextActivity = nextWorkspace.activity_log;
  const nextActivityIds = new Set(nextActivity.map((entry) => entry.activity_event_id));
  if (current.activity_log.every((entry) => nextActivityIds.has(entry.activity_event_id))) {
    return true;
  }

  // The workspace API returns at most 50 events, newest first. A full window
  // can drop an older tail, but must still include the newer part of our window.
  const activityWindowLimit = 50;
  if (nextActivity.length !== activityWindowLimit) {
    return false;
  }
  const oldestNextId = nextActivity[activityWindowLimit - 1].activity_event_id;
  const overlapEnd = current.activity_log.findIndex(
    (entry) => entry.activity_event_id === oldestNextId
  );
  return overlapEnd >= 0 && current.activity_log
    .slice(0, overlapEnd + 1)
    .every((entry) => nextActivityIds.has(entry.activity_event_id));
}

function mergePlanningModeMutation(
  current: WorkspaceData,
  nextWorkspace: WorkspaceData
): WorkspaceData {
  return {
    ...current,
    session: {
      ...current.session,
      selected_planning_mode: nextWorkspace.session.selected_planning_mode,
    },
  };
}

function mergeDecisionAnswerMutation(
  current: WorkspaceData,
  decisionId: string
): WorkspaceData {
  return {
    ...current,
    session: {
      ...current.session,
      pending_decisions: current.session.pending_decisions.filter(
        (decision) => decision.decision_id !== decisionId
      ),
    },
    planner_panel_state: {
      ...current.planner_panel_state,
      pending_decisions: current.planner_panel_state.pending_decisions.filter(
        (decision) => decision.decision_id !== decisionId
      ),
    },
  };
}

function plannerSessionIncludesWorkspaceActivity(
  workspace: WorkspaceData,
  plannerSession: PlannerSessionResponse
): boolean {
  const plannerActivityIds = new Set(
    plannerSession.activity_log.map((entry) => entry.activity_event_id)
  );
  return workspace.activity_log.every((entry) =>
    plannerActivityIds.has(entry.activity_event_id)
  );
}

function canInstallPlannerSessionPanel(
  workspace: WorkspaceData,
  plannerSession: PlannerSessionResponse,
  rejectedPresentationIds?: ReadonlySet<string>
): boolean {
  const nextPresentationId = workspacePresentationId(plannerSession.session);
  if (nextPresentationId !== null && rejectedPresentationIds?.has(nextPresentationId)) {
    return false;
  }
  return plannerSessionIncludesWorkspaceActivity(workspace, plannerSession);
}

function mergePlannerSessionState(
  workspace: WorkspaceData,
  plannerSession: PlannerSessionResponse,
  rejectedPresentationIds?: ReadonlySet<string>
): WorkspaceData {
  if (!canInstallPlannerSessionPanel(workspace, plannerSession, rejectedPresentationIds)) {
    return workspace;
  }

  return {
    ...workspace,
    session: plannerSession.session,
    planner_panel_state: plannerSession.planner_panel_state,
    planner_memory: plannerSession.planner_memory,
    activity_log: plannerSession.activity_log,
  };
}

function mergeActiveSavedScenarioSwitch(
  current: WorkspaceData,
  switched: WorkspaceData
): WorkspaceData {
  return {
    ...current,
    session: {
      ...current.session,
      current_saved_scenario_id: switched.session.current_saved_scenario_id,
      updated_at: switched.session.updated_at,
    },
  };
}

type ActiveSavedScenarioSwitchListener = {
  onStart: (savedScenarioId: string) => void;
  onSuccess: (nextWorkspace: WorkspaceData) => void;
  onError: (savedScenarioId: string, error: unknown) => void;
  onSettled: () => void;
};

type ActiveSavedScenarioSwitchEntry = {
  savedScenarioId: string;
};

// Keep in-flight active-saved-idea switches per trip outside component state so
// unmounting/remounting or workspace prop refreshes cannot drop the guard while
// an earlier PUT is still pending on the server.
const activeSavedScenarioSwitchesByTrip = new Map<string, ActiveSavedScenarioSwitchEntry>();
const activeSavedScenarioListenersByTrip = new Map<
  string,
  Set<ActiveSavedScenarioSwitchListener>
>();

function getInFlightActiveSavedScenarioId(tripId: string): string | null {
  return activeSavedScenarioSwitchesByTrip.get(tripId)?.savedScenarioId ?? null;
}

function subscribeActiveSavedScenarioSwitch(
  tripId: string,
  listener: ActiveSavedScenarioSwitchListener
): () => void {
  let listeners = activeSavedScenarioListenersByTrip.get(tripId);
  if (!listeners) {
    listeners = new Set();
    activeSavedScenarioListenersByTrip.set(tripId, listeners);
  }
  listeners.add(listener);
  return () => {
    const currentListeners = activeSavedScenarioListenersByTrip.get(tripId);
    if (!currentListeners) {
      return;
    }
    currentListeners.delete(listener);
    if (currentListeners.size === 0) {
      activeSavedScenarioListenersByTrip.delete(tripId);
    }
  };
}

async function runActiveSavedScenarioSwitch(
  tripId: string,
  savedScenarioId: string
): Promise<void> {
  if (activeSavedScenarioSwitchesByTrip.has(tripId)) {
    return;
  }
  const entry: ActiveSavedScenarioSwitchEntry = { savedScenarioId };
  activeSavedScenarioSwitchesByTrip.set(tripId, entry);
  for (const listener of [...(activeSavedScenarioListenersByTrip.get(tripId) ?? [])]) {
    listener.onStart(savedScenarioId);
  }
  try {
    const nextWorkspace = await setWorkspaceActiveSavedScenario(tripId, savedScenarioId);
    if (activeSavedScenarioSwitchesByTrip.get(tripId) === entry) {
      activeSavedScenarioSwitchesByTrip.delete(tripId);
    }
    for (const listener of [...(activeSavedScenarioListenersByTrip.get(tripId) ?? [])]) {
      listener.onSuccess(nextWorkspace);
      listener.onSettled();
    }
  } catch (error) {
    if (activeSavedScenarioSwitchesByTrip.get(tripId) === entry) {
      activeSavedScenarioSwitchesByTrip.delete(tripId);
    }
    for (const listener of [...(activeSavedScenarioListenersByTrip.get(tripId) ?? [])]) {
      listener.onError(savedScenarioId, error);
      listener.onSettled();
    }
  }
}

function mergeStalePlannerRefresh(
  current: WorkspaceData,
  refreshed: WorkspaceData,
  answeredDecisionIds?: ReadonlySet<string>
): WorkspaceData {
  const filterAnsweredDecisions = <T extends { decision_id: string }>(decisions: T[]): T[] =>
    answeredDecisionIds && answeredDecisionIds.size > 0
      ? decisions.filter((decision) => !answeredDecisionIds.has(decision.decision_id))
      : decisions;

  return {
    ...current,
    session: {
      ...refreshed.session,
      active_budget_plan_id: current.session.active_budget_plan_id,
      selected_planning_mode: current.session.selected_planning_mode,
      pending_decisions: filterAnsweredDecisions(refreshed.session.pending_decisions),
    },
    saved_scenarios: refreshed.saved_scenarios,
    scenario_comparison: refreshed.scenario_comparison,
    scenario_search: refreshed.scenario_search,
    ranking: refreshed.ranking,
    route_comparison: refreshed.route_comparison,
    runtime_scenario_comparison: refreshed.runtime_scenario_comparison,
    activity_log: refreshed.activity_log,
    planner_memory: refreshed.planner_memory,
    planning_ledger: refreshed.planning_ledger,
    planner_panel_state: {
      ...refreshed.planner_panel_state,
      pending_decisions: filterAnsweredDecisions(refreshed.planner_panel_state.pending_decisions),
    },
    runtime_state: refreshed.runtime_state,
    feasibility_summary: refreshed.feasibility_summary,
    inventory_summary: refreshed.inventory_summary,
  };
}

type StaleOptionFeedbackResult = {
  message: string;
  observedPresentationId: string | null;
  submittedPresentationId: string | null;
  rejectedPresentationId: string | null;
};

function findInTripTurnMetadata(
  plannerSession: PlannerSessionResponse,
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

function describeInTripSubmitOutcome(
  plannerSession: PlannerSessionResponse,
  triggerEventId: string,
  previousWorkspace: WorkspaceData,
  nextWorkspace: WorkspaceData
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
      previousWorkspace.saved_scenarios.map((scenario) => scenario.saved_scenario_id)
    );
    const createdRevision = nextWorkspace.saved_scenarios.find((scenario) => {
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
    const { eligibleScenarioIds } = resolveEligibleScenarios(nextWorkspace);
    const savedScenario = nextWorkspace.saved_scenarios.find(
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

function readOptionalString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function extractStaleOptionFeedbackResult(
  message: PlannerMessage | null | undefined
): StaleOptionFeedbackResult | null {
  if (!message || message.role !== "planner") {
    return null;
  }
  const staleCall = message.tool_calls.find((toolCall) => {
    if (toolCall.tool_name !== "record_option_feedback" || toolCall.status !== "error") {
      return false;
    }
    const errorCode =
      readOptionalString(toolCall.error_code) ??
      readOptionalString(toolCall.output?.error_code);
    return errorCode === "stale_presentation";
  });
  if (!staleCall) {
    return null;
  }
  return {
    message:
      "Option feedback was not recorded because the planner options changed before your request was applied. Review the updated options before submitting feedback again.",
    observedPresentationId: readOptionalString(staleCall.output?.observed_presentation_id),
    submittedPresentationId: readOptionalString(staleCall.output?.submitted_presentation_id),
    rejectedPresentationId: readOptionalString(staleCall.output?.rejected_presentation_id),
  };
}

function sourceMixTargetFromWorkspace(workspace: WorkspaceData): number {
  const rawPreference =
    workspace.inventory_summary.runtime_state.commerciality_preference ??
    workspace.runtime_state.commerciality_preference;
  const parsed = typeof rawPreference === "number" ? rawPreference : Number(rawPreference);
  return Number.isFinite(parsed) && parsed >= 0 && parsed <= 1 ? parsed : 0.5;
}

const hiddenPlannerBlockKinds = new Set(["debug", "tool_call", "tool_trace", "diagnostic"]);

function legacyStructuredBlocks(message: PlannerMessage): PlannerStructuredBlock[] {
  return (
    message.turn_metadata?.visible_response_blocks.map((block) => ({
      kind: block.kind,
      title: block.title,
      body: "",
      items: block.items,
      metadata: {},
      hidden: false,
    })) ?? []
  );
}

function messageStructuredBlocks(message: PlannerMessage): PlannerStructuredBlock[] {
  return (message.structured_blocks ?? []).length > 0
    ? message.structured_blocks
    : legacyStructuredBlocks(message);
}

function isPlannerDiagnosticBlock(block: PlannerStructuredBlock): boolean {
  return block.hidden || hiddenPlannerBlockKinds.has(block.kind);
}

function plannerBlockPresentation(block: PlannerStructuredBlock, index: number) {
  return (
    PLANNER_BLOCK_PRESENTATION[block.kind] ?? {
      label: formatTravelerToken(block.kind, "Planner note"),
      order: 100 + index,
    }
  );
}

function orderedPlannerBlocks(blocks: PlannerStructuredBlock[]): PlannerStructuredBlock[] {
  return blocks
    .map((block, index) => ({ block, index, order: plannerBlockPresentation(block, index).order }))
    .sort((left, right) => left.order - right.order || left.index - right.index)
    .map(({ block }) => block);
}

function plannerBlockHeading(block: PlannerStructuredBlock, index: number): string {
  const presentation = plannerBlockPresentation(block, index);
  return presentation.label;
}

function PlannerStructuredBlockList({ blocks }: { blocks: PlannerStructuredBlock[] }) {
  if (blocks.length === 0) {
    return null;
  }
  const orderedBlocks = orderedPlannerBlocks(blocks);

  return (
    <div className="planner-response-blocks">
      {orderedBlocks.map((block, blockIndex) => (
        <section
          key={`${block.kind}-${block.title}-${blockIndex}`}
          className={`planner-response-block planner-response-block-${block.kind}`}
        >
          <h4>{plannerBlockHeading(block, blockIndex)}</h4>
          {block.title && block.title !== plannerBlockHeading(block, blockIndex) ? (
            <p className="planner-block-source-title">{block.title}</p>
          ) : null}
          {block.body ? <p>{block.body}</p> : null}
          {block.items.length > 0 ? (
            <ul>
              {block.items.map((item, itemIndex) => (
                <li key={`${block.kind}-${block.title}-${itemIndex}`}>{item}</li>
              ))}
            </ul>
          ) : null}
        </section>
      ))}
    </div>
  );
}

function PlannerMessageDiagnostics({
  message,
  blocks,
}: {
  message: PlannerMessage;
  blocks: PlannerStructuredBlock[];
}) {
  if (blocks.length === 0 && message.tool_calls.length === 0) {
    return null;
  }

  return (
    <div className="planner-diagnostics">
      {blocks.map((block, blockIndex) => (
        <details key={`${message.message_id}-${block.kind}-${blockIndex}`}>
          <summary>{block.title}</summary>
          {block.body ? <p>{block.body}</p> : null}
          {block.items.length > 0 ? (
            <ul>
              {block.items.map((item, itemIndex) => (
                <li key={`${message.message_id}-${block.kind}-${itemIndex}`}>{item}</li>
              ))}
            </ul>
          ) : null}
          {Object.keys(block.metadata).length > 0 ? (
            <pre>{JSON.stringify(block.metadata, null, 2)}</pre>
          ) : null}
        </details>
      ))}
      {message.tool_calls.length > 0 ? (
        <details>
          <summary>Tool calls</summary>
          <ul className="planner-tool-call-list">
            {message.tool_calls.map((toolCall, toolCallIndex) => (
              <li key={`${message.message_id}-${toolCall.tool_name}-${toolCallIndex}`}>
                {toolCall.tool_name}: {toolCall.summary}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

function PlannerConversationMessage({
  message,
  showDiagnostics,
}: {
  message: PlannerMessage;
  showDiagnostics: boolean;
}) {
  const blocks = messageStructuredBlocks(message);
  const visibleBlocks = blocks.filter((block) => !isPlannerDiagnosticBlock(block));
  const diagnosticBlocks = blocks.filter(isPlannerDiagnosticBlock);
  const staleOptionFeedback = extractStaleOptionFeedbackResult(message);
  const hasStaleFeedbackBlock = visibleBlocks.some(
    (block) => block.kind === "stale_option_feedback"
  );

  return (
    <article className={`planner-message planner-message-${message.role}`}>
      <p className="scenario-kicker">{message.role === "user" ? "Traveler" : "Planner"}</p>
      <p>{message.content}</p>
      {staleOptionFeedback && !hasStaleFeedbackBlock ? (
        <p className="planner-inline-error" role="alert">
          {staleOptionFeedback.message}
        </p>
      ) : null}
      {message.turn_metadata?.plan_maturity ? (
        <span className="planner-routing-pill">
          {message.turn_metadata.plan_maturity.replace(/_/g, " ")}
        </span>
      ) : null}
      <PlannerStructuredBlockList blocks={visibleBlocks} />
      {showDiagnostics ? (
        <PlannerMessageDiagnostics message={message} blocks={diagnosticBlocks} />
      ) : null}
    </article>
  );
}

function PlanningLedgerPanel({
  ledger,
}: {
  ledger: WorkspaceData["planning_ledger"] | undefined;
}) {
  const resolvedLedger = ledger ?? {
    entries: [],
    summary: {
      active_decisions: [],
      open_questions: [],
      active_options: [],
      rejected_options: [],
      constraints: [],
      assumptions: [],
      source_references: [],
    },
  };
  const summaryGroups = [
    { label: "Decisions", entries: resolvedLedger.summary.active_decisions },
    { label: "Open questions", entries: resolvedLedger.summary.open_questions },
    { label: "Active options", entries: resolvedLedger.summary.active_options },
    { label: "Rejected options", entries: resolvedLedger.summary.rejected_options },
    { label: "Constraints", entries: resolvedLedger.summary.constraints },
    { label: "Assumptions", entries: resolvedLedger.summary.assumptions },
    { label: "Sources", entries: resolvedLedger.summary.source_references },
  ].filter((group) => group.entries.length > 0);

  return (
    <section className="status-card planning-ledger-card" aria-label="Planning ledger">
      <p className="status-label">Ledger</p>
      <h2>Planning ledger</h2>
      {resolvedLedger.entries.length === 0 ? (
        <p className="muted-copy">
          Decisions, questions, constraints, and route option history will appear here.
        </p>
      ) : (
        <div className="planning-ledger-grid">
          {summaryGroups.map((group) => (
            <section key={group.label} className="planning-ledger-group">
              <h3>{group.label}</h3>
              <ul>
                {group.entries.slice(0, 4).map((entry) => (
                  <li key={entry.ledger_entry_id}>
                    <span>{entry.summary}</span>
                    <small>{formatTravelerToken(entry.status)}</small>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
    </section>
  );
}

export function WorkspacePage() {
  const { workspace, trips } = useLoaderData() as LoaderData;
  const resolve = useMemo(
    () => Promise.all([workspace, trips ?? Promise.resolve([] as TripRecord[])]),
    [workspace, trips]
  );
  if (
    typeof window !== "undefined" &&
    (window as WorkspaceTestWindow).__TRIP_PLANNER_WORKSPACE_BREAK__
  ) {
    throw new Error("Workspace deliberate break enabled");
  }

  return (
    <AsyncRouteContent
      resolve={resolve}
      loading={{
        label: "Workspace",
        title: "Opening your trip workspace",
        message: "Loading the latest route ideas, notes, budget, and planning state.",
      }}
      error={{
        label: "Workspace",
        title: "Trip workspace could not load",
        message: "Refresh the page or try again after the latest trip data is available.",
      }}
    >
      {([resolvedWorkspace, resolvedTrips]) => (
        <WorkspacePageContent workspace={resolvedWorkspace} trips={resolvedTrips} />
      )}
    </AsyncRouteContent>
  );
}

function WorkspacePageContent({
  workspace,
  trips,
}: {
  workspace: WorkspaceData;
  trips: TripRecord[];
}) {
  const navigate = useNavigate();
  const [flightSearch, setFlightSearch] = useState<FlightSearchResult | null>(null);
  const [flightSearchBusy, setFlightSearchBusy] = useState(false);
  const [flightSearchError, setFlightSearchError] = useState<string | null>(null);
  const flightSearchRequestVersion = useRef(0);
  useEffect(() => {
    flightSearchRequestVersion.current += 1;
    setFlightSearch(null);
    setFlightSearchError(null);
    setFlightSearchBusy(false);
    return () => {
      flightSearchRequestVersion.current += 1;
    };
  }, [workspace.trip_record.trip.trip_id]);
  // Set by the trip setup form after an edit, e.g. to say a policy verdict was removed.
  const setupNotice = (useLocation().state as { setupNotice?: string } | null)?.setupNotice ?? null;
  const [currentWorkspace, setCurrentWorkspace] = useState(workspace);
  const [scenarioSelection, setScenarioSelection] = useState<ScenarioSelectionState>(() => ({
    scenarioId: resolveMapScenarioId(workspace),
    isExplicit: false,
  }));
  const selectedScenarioId = scenarioSelection.scenarioId;
  const [selectedMapScope, setSelectedMapScope] = useState<MapViewScope>("regional");
  const [selectedSegmentId, setSelectedSegmentId] = useState<string | null>(null);
  const [selectedTripComparisonId, setSelectedTripComparisonId] = useState<string | null>(
    () => trips.find((trip) => trip.trip_id !== workspace.trip_record.trip.trip_id)?.trip_id ?? null
  );
  const [plannerSession, setPlannerSession] = useState<PlannerSessionResponse | null>(null);
  const [plannerConversationDraft, setPlannerConversationDraft] = useState("");
  const [sourceMixTarget, setSourceMixTarget] = useState(() =>
    sourceMixTargetFromWorkspace(workspace)
  );
  const [plannerConversationNotice, setPlannerConversationNotice] = useState<string | null>(null);
  const [plannerConversationError, setPlannerConversationError] = useState<string | null>(null);
  const [plannerConversationBusyLabel, setPlannerConversationBusyLabel] = useState<string | null>(
    null
  );
  const [showPlannerDiagnostics, setShowPlannerDiagnostics] = useState(false);
  const [showAllActivity, setShowAllActivity] = useState(false);
  const [plannerError, setPlannerError] = useState<string | null>(null);
  const [plannerBusyLabel, setPlannerBusyLabel] = useState<string | null>(null);
  const [plannerOptionFeedbackBlocked, setPlannerOptionFeedbackBlocked] = useState(false);
  const [planningModeBusy, setPlanningModeBusy] = useState(false);
  const [planningModeError, setPlanningModeError] = useState<string | null>(null);
  const [inTripSummary, setInTripSummary] = useState("");
  const [inTripKind, setInTripKind] = useState<InTripTriggerKind>("closure");
  const [inTripSeverity, setInTripSeverity] = useState<InTripTriggerSeverity>("disruptive");
  const [inTripScope, setInTripScope] = useState<InTripChangeScope>("day_segment");
  const [inTripBusy, setInTripBusy] = useState(false);
  const [inTripError, setInTripError] = useState<string | null>(null);
  const [inTripNotice, setInTripNotice] = useState<string | null>(null);
  const [showWorkspaceDebugDetails, setShowWorkspaceDebugDetails] = useState(false);
  const [budgetError, setBudgetError] = useState<string | null>(null);
  const [tripPrices, setTripPrices] = useState<TripPricesState | null>(null);
  // Who is requesting approval, for the packet. Read from the session endpoint rather than
  // the root route's loader, so the page does not depend on which router renders it.
  const [requesterName, setRequesterName] = useState<string | null>(null);
  const [tripPricesError, setTripPricesError] = useState<string | null>(null);
  const [tripPricesBusy, setTripPricesBusy] = useState(false);
  const [budgetBusyLabel, setBudgetBusyLabel] = useState<string | null>(null);
  const [notebookError, setNotebookError] = useState<string | null>(null);
  const [notebookBusyLabel, setNotebookBusyLabel] = useState<string | null>(null);
  const [notebookSuccess, setNotebookSuccess] = useState<string | null>(null);
  const [proposalError, setProposalError] = useState<string | null>(null);
  const [proposalBusyLabel, setProposalBusyLabel] = useState<string | null>(null);
  const [proposalStatusMessage, setProposalStatusMessage] = useState<string | null>(null);
  const [routeOptionError, setRouteOptionError] = useState<string | null>(null);
  const [routeOptionBusyLabel, setRouteOptionBusyLabel] = useState<string | null>(null);
  const [routeOptionSuccess, setRouteOptionSuccess] = useState<string | null>(null);
  const [activeSavedScenarioBusyId, setActiveSavedScenarioBusyId] = useState<string | null>(() =>
    getInFlightActiveSavedScenarioId(workspace.trip_record.trip.trip_id)
  );
  const [activeSavedScenarioError, setActiveSavedScenarioError] = useState<{
    savedScenarioId: string;
    message: string;
  } | null>(null);
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("plan");
  const [showApprovalPacket, setShowApprovalPacket] = useState(false);
  const workspaceTabRefs = useRef<Record<WorkspaceTab, HTMLButtonElement | null>>({
    plan: null,
    compare: null,
    map: null,
    budget: null,
    notebook: null,
    policy: null,
  });
  const plannerSessionLoadVersion = useRef(0);
  const staleFeedbackRecoveryVersion = useRef(0);
  const staleFeedbackConflictVersionRef = useRef(0);
  const staleFeedbackRecoveryInstallVersion = useRef(0);
  const staleFeedbackRecoveryInFlightRef = useRef(false);
  const feedbackRequestVersionRef = useRef(0);
  // Advancing the applied state invalidates older responses. Submitting another request does not.
  const feedbackResponseFloorRef = useRef(0);
  const planningModeRequestVersionRef = useRef(0);
  const planningModeBusyOwner = useRef(0);
  const decisionAnswerRequestVersionRef = useRef(0);
  const activeSavedScenarioAppliedVersionRef = useRef(0);
  const workspaceEpochRef = useRef(0);
  const rejectedPresentationIdsRef = useRef<Set<string>>(new Set());
  const answeredDecisionIdsDuringRecoveryRef = useRef<Set<string>>(new Set());
  const renderedPresentationIdRef = useRef<string | null>(null);
  const plannerOptionFeedbackBlockedRef = useRef(false);
  const currentWorkspaceRef = useRef(currentWorkspace);
  currentWorkspaceRef.current = currentWorkspace;
  const isMountedRef = useRef(true);
  const proposalRefreshVersion = useRef(0);
  const portalHandoffAttempt = useRef<{ cancelled: boolean } | null>(null);
  const inTripRequestRef = useRef<{
    payload: InTripTriggerEventPayload;
    rejected: boolean;
  } | null>(null);
  const plannerConversationTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const previousWorkspaceRef = useRef(workspace);
  const isCompactLayout = useCompactWorkspaceLayout();

  function setOptionFeedbackBlocked(blocked: boolean) {
    plannerOptionFeedbackBlockedRef.current = blocked;
    setPlannerOptionFeedbackBlocked(blocked);
  }

  function invalidateStaleFeedbackRecovery(unblock = false) {
    staleFeedbackRecoveryVersion.current += 1;
    staleFeedbackRecoveryInFlightRef.current = false;
    if (unblock) {
      answeredDecisionIdsDuringRecoveryRef.current.clear();
      setOptionFeedbackBlocked(false);
    }
  }

  function invalidatePendingFeedbackResponses() {
    feedbackResponseFloorRef.current = ++feedbackRequestVersionRef.current;
  }

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      staleFeedbackRecoveryVersion.current += 1;
      staleFeedbackRecoveryInFlightRef.current = false;
    };
  }, []);

  useEffect(() => {
    const tripId = workspace.trip_record.trip.trip_id;
    setActiveSavedScenarioBusyId(getInFlightActiveSavedScenarioId(tripId));
    return subscribeActiveSavedScenarioSwitch(tripId, {
      onStart: (savedScenarioId) => {
        if (!isMountedRef.current) {
          return;
        }
        setActiveSavedScenarioError(null);
        setActiveSavedScenarioBusyId(savedScenarioId);
      },
      onSuccess: (nextWorkspace) => {
        if (!isMountedRef.current) {
          return;
        }
        activeSavedScenarioAppliedVersionRef.current += 1;
        currentWorkspaceRef.current = mergeActiveSavedScenarioSwitch(
          currentWorkspaceRef.current,
          nextWorkspace
        );
        setCurrentWorkspace((current) => {
          const merged = mergeActiveSavedScenarioSwitch(current, nextWorkspace);
          currentWorkspaceRef.current = merged;
          return merged;
        });
        setScenarioSelection({
          scenarioId: resolveMapScenarioId(currentWorkspaceRef.current),
          isExplicit: false,
        });
      },
      onError: (savedScenarioId, error) => {
        if (!isMountedRef.current) {
          return;
        }
        setActiveSavedScenarioError({
          savedScenarioId,
          message:
            error instanceof Error ? error.message : "Could not save that choice.",
        });
      },
      onSettled: () => {
        if (!isMountedRef.current) {
          return;
        }
        setActiveSavedScenarioBusyId(getInFlightActiveSavedScenarioId(tripId));
      },
    });
  }, [workspace.trip_record.trip.trip_id]);
  useEffect(() => {
    // A delayed response belongs to the workspace that requested it. Leaving or
    // reloading that workspace must not navigate the browser to its old form.
    if (portalHandoffAttempt.current !== null) {
      portalHandoffAttempt.current.cancelled = true;
      portalHandoffAttempt.current = null;
      setProposalBusyLabel(null);
    }
    return () => {
      if (portalHandoffAttempt.current !== null) {
        portalHandoffAttempt.current.cancelled = true;
      }
    };
  }, [workspace]);

  useEffect(() => {
    const previousWorkspace = previousWorkspaceRef.current;
    previousWorkspaceRef.current = workspace;
    if (previousWorkspace !== workspace) {
      workspaceEpochRef.current += 1;
      proposalRefreshVersion.current += 1;
      invalidatePendingFeedbackResponses();
      planningModeRequestVersionRef.current += 1;
      decisionAnswerRequestVersionRef.current += 1;
      staleFeedbackConflictVersionRef.current += 1;
      rejectedPresentationIdsRef.current.clear();
      answeredDecisionIdsDuringRecoveryRef.current.clear();
      setProposalBusyLabel(null);
      invalidateStaleFeedbackRecovery(true);
      setPlannerError(null);
      setPlannerBusyLabel(null);
      setActiveSavedScenarioBusyId(
        getInFlightActiveSavedScenarioId(workspace.trip_record.trip.trip_id)
      );
      setActiveSavedScenarioError(null);
    }
    currentWorkspaceRef.current = workspace;
    setCurrentWorkspace(workspace);
    const tripChanged = previousWorkspace.trip_record.trip.trip_id !== workspace.trip_record.trip.trip_id;
    if (tripChanged) {
      setSourceMixTarget(sourceMixTargetFromWorkspace(workspace));
      setScenarioSelection({
        scenarioId: resolveMapScenarioId(workspace),
        isExplicit: false,
      });
      setSelectedMapScope("regional");
      setSelectedSegmentId(null);
    } else {
      setScenarioSelection((current) => reconcileScenarioSelection(current, workspace));
    }
    setPlannerConversationNotice(null);
    setRouteOptionSuccess(null);
    setNotebookSuccess(null);
    if (previousWorkspace !== workspace) {
      setShowWorkspaceDebugDetails(false);
    }
  }, [workspace]);

  useEffect(() => {
    if (
      workspace.trip_record.trip.mode !== "business" ||
      !isPolicyStateExpired(workspace.policy_state)
    ) {
      return;
    }
    let cancelled = false;
    const tripId = workspace.trip_record.trip.trip_id;
    const startEpoch = workspaceEpochRef.current;
    const refreshVersion = ++proposalRefreshVersion.current;
    const isCurrentRefresh = () =>
      !cancelled &&
      isMountedRef.current &&
      workspaceEpochRef.current === startEpoch &&
      proposalRefreshVersion.current === refreshVersion;
    setProposalBusyLabel("Refreshing expired travel policy…");
    setProposalError(null);
    setProposalStatusMessage(null);

    // Let StrictMode discard its first effect before starting a policy sync.
    Promise.resolve()
      .then(() => (isCurrentRefresh() ? syncWorkspacePolicy(tripId) : undefined))
      .then(async (syncedPolicy) => {
        if (!isCurrentRefresh()) {
          return;
        }
        if (syncedPolicy == null || isPolicyStateExpired(syncedPolicy)) {
          if (syncedPolicy != null) {
            setCurrentWorkspace((current) => {
              if (current.proposal_state != null) {
                return current;
              }
              const updated = { ...current, policy_state: syncedPolicy };
              currentWorkspaceRef.current = updated;
              return updated;
            });
          }
          setProposalError(EXPIRED_POLICY_REFRESH_ERROR);
          return;
        }
        let refreshedWorkspace: WorkspaceData | undefined;
        try {
          refreshedWorkspace = await fetchWorkspace(tripId);
        } catch {
          refreshedWorkspace = undefined;
        }
        if (!isCurrentRefresh()) {
          return;
        }
        if (refreshedWorkspace == null && currentWorkspaceRef.current.proposal_state != null) {
          setProposalError(
            "The travel policy refreshed, but the saved policy check could not be reloaded. Reload the page before relying on the earlier verdict."
          );
          return;
        }
        setCurrentWorkspace((current) => {
          if (refreshedWorkspace == null && current.proposal_state != null) {
            return current;
          }
          const updated: WorkspaceData = {
            ...current,
            policy_state: refreshedWorkspace?.policy_state ?? syncedPolicy,
            proposal_state:
              refreshedWorkspace != null ? refreshedWorkspace.proposal_state : current.proposal_state,
            view_model:
              refreshedWorkspace != null ? refreshedWorkspace.view_model : current.view_model,
          };
          currentWorkspaceRef.current = updated;
          return updated;
        });
        setProposalError(null);
        setProposalStatusMessage("Travel policy refreshed.");
      })
      .catch(() => {
        if (isCurrentRefresh()) {
          setProposalError(EXPIRED_POLICY_REFRESH_ERROR);
        }
      })
      .finally(() => {
        if (isCurrentRefresh()) {
          setProposalBusyLabel(null);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [workspace]);

  useEffect(() => {
    setSelectedTripComparisonId((current) => {
      const currentTripId = workspace.trip_record.trip.trip_id;
      if (current !== null && current !== currentTripId && trips.some((trip) => trip.trip_id === current)) {
        return current;
      }
      return trips.find((trip) => trip.trip_id !== currentTripId)?.trip_id ?? null;
    });
  }, [trips, workspace.trip_record.trip.trip_id]);

  useEffect(() => {
    let isCancelled = false;
    plannerSessionLoadVersion.current += 1;
    const loadVersion = plannerSessionLoadVersion.current;
    const activeSavedScenarioAppliedVersionAtStart =
      activeSavedScenarioAppliedVersionRef.current;
    setPlannerSession(null);
    setPlannerConversationError(null);
    setPlannerConversationBusyLabel("Loading planner conversation...");

    fetchPlannerSession(workspace.trip_record.trip.trip_id)
      .then((nextPlannerSession) => {
        if (isCancelled || plannerSessionLoadVersion.current !== loadVersion) {
          return;
        }
        startTransition(() => {
          setPlannerSession(nextPlannerSession);
          const nextPresentationId = workspacePresentationId(nextPlannerSession.session);
          const installsFreshPanel = canInstallPlannerSessionPanel(
            currentWorkspaceRef.current,
            nextPlannerSession,
            rejectedPresentationIdsRef.current
          );
          const supersedesRecovery =
            installsFreshPanel &&
            (!plannerOptionFeedbackBlockedRef.current || nextPresentationId !== null);
          if (supersedesRecovery) {
            invalidatePendingFeedbackResponses();
            invalidateStaleFeedbackRecovery(true);
            setPlannerError(null);
            setPlannerBusyLabel(null);
          }
          setCurrentWorkspace((current) => {
            if (
              current.session === nextPlannerSession.session &&
              current.planner_panel_state === nextPlannerSession.planner_panel_state &&
              current.planner_memory === nextPlannerSession.planner_memory &&
              current.activity_log === nextPlannerSession.activity_log
            ) {
              return current;
            }
            let merged = mergePlannerSessionState(
              current,
              nextPlannerSession,
              rejectedPresentationIdsRef.current
            );
            if (
              merged !== current &&
              activeSavedScenarioAppliedVersionRef.current !==
                activeSavedScenarioAppliedVersionAtStart
            ) {
              // A saved-idea switch landed while this fetch was in flight, so the
              // fetched session still names the previous idea. Keep the new choice.
              merged = {
                ...merged,
                session: {
                  ...merged.session,
                  current_saved_scenario_id: current.session.current_saved_scenario_id,
                },
              };
            }
            currentWorkspaceRef.current = merged;
            return merged;
          });
        });
      })
      .catch((error) => {
        if (isCancelled || plannerSessionLoadVersion.current !== loadVersion) {
          return;
        }
        setPlannerConversationError(
          error instanceof Error ? error.message : "Planner conversation load failed."
        );
      })
      .finally(() => {
        if (!isCancelled && plannerSessionLoadVersion.current === loadVersion) {
          setPlannerConversationBusyLabel(null);
        }
      });

    return () => {
      isCancelled = true;
    };
  }, [workspace.trip_record.trip.trip_id]);

  const { trip } = currentWorkspace.trip_record;
  const productView = currentWorkspace.view_model;
  const activeScenario = resolveActiveScenario(currentWorkspace);
  const { eligibleScenarioIds } = resolveEligibleScenarios(currentWorkspace);
  const routeComparison = resolveRouteComparison(currentWorkspace);
  const selectedRuntimeScenario =
    routeComparison.scenarios.find(
      (scenario) => scenario.scenario_id === (selectedScenarioId ?? activeScenario.scenario?.scenario_id)
    ) ?? (activeScenario.isPendingRevision ? null : resolveEligibleComparisonScenario(routeComparison));
  const timelineRouteSequence =
    selectedRuntimeScenario?.route_sequence ??
    activeScenario.scenario?.scenario_summary.route_sequence ??
    [];
  const timelineDepartureOrigin = namedRouteOrigin(
    selectedRuntimeScenario?.route_stops,
    timelineRouteSequence,
    selectedRuntimeScenario?.map_view?.place_markers
  );
  const timelineStops = buildTimelineStops(
    timelineRouteSequence,
    trip.trip_frame.duration_days,
    selectedRuntimeScenario?.map_view?.rough_route_geometry,
    timelineStopLabels(timelineRouteSequence, selectedRuntimeScenario?.route_stops),
    selectedRuntimeScenario?.map_view?.place_markers
  );
  const selectedRouteSegment = resolveRouteSegmentFocus(selectedRuntimeScenario, selectedSegmentId);
  const selectedTimelineNotes = timelineFocusNotes(
    currentWorkspace.planning_ledger,
    selectedRuntimeScenario,
    selectedRouteSegment
  );
  const proposalFollowUp = currentWorkspace.proposal_state?.follow_up ?? null;
  const proposalNeedsRecheck = isProposalRecheckRequired(currentWorkspace.proposal_state);
  const hasSavedVerdict =
    currentWorkspace.proposal_state != null &&
    hasSavedPolicyVerdict(currentWorkspace.proposal_state);
  const renderableProposalFollowUp = hasRenderableFollowUp(proposalFollowUp)
    ? proposalFollowUp
    : null;
  const policyBlocked =
    currentWorkspace.proposal_state?.summary.submission_outcome === "blocked_by_policy";
  // TPP reports "deferred" until a person approves, while its policy verdict is already final;
  // so "compliant" here means the policy passed and the decision now rests with the approver.
  const policyPassed =
    currentWorkspace.proposal_state?.summary.evaluation_result_status === "compliant";
  const proposalLifecycle =
    currentWorkspace.proposal_state == null
      ? null
      : deriveProposalLifecyclePresentation(
          currentWorkspace.proposal_state,
          renderableProposalFollowUp
        );
  const scenarioPolicyPosture = formatPolicyPosture(currentWorkspace);
  const panelVisibility = deriveWorkspacePanelVisibility(currentWorkspace);
  const workspaceDebugSections = useMemo(() => {
    const sections = { ...(productView?.debug_state.sections ?? {}) };
    if (currentWorkspace.proposal_state != null) {
      sections.proposal_state = {
        title: "Proposal diagnostics",
        payload: currentWorkspace.proposal_state,
      };
    }
    return sections;
  }, [productView?.debug_state.sections, currentWorkspace.proposal_state]);
  const workspaceDebugDisclosureKey = [
    trip.trip_id,
    currentWorkspace.proposal_state?.proposal_state_id ?? "no-proposal",
    Object.keys(workspaceDebugSections).sort().join("|"),
  ].join(":");
  const activeRouteScenarios = routeComparison.scenarios.filter(
    (scenario) => !isRejectedComparisonScenario(scenario)
  );
  const allRoutesRejected = routeComparison.scenarios.length > 0 && activeRouteScenarios.length === 0;
  const routeTradeoffCards = activeRouteScenarios.map((scenario) => {
    const reviewMetrics = buildScenarioReviewMetrics(currentWorkspace, scenario, panelVisibility);

    return {
      id: scenario.scenario_id,
      kicker: scenario.recommended_for_selection ? "recommended" : scenario.status,
      title: scenario.title,
      summary: scenario.summary,
      comparisonNote: scenario.comparison_note,
      highlights: scenario.highlights,
      isSelected: scenario.scenario_id === selectedScenarioId,
      metrics: reviewMetrics.map((metric) => ({
        label: metric.label,
        value: metric.value,
        testId: metric.testId,
      })),
      policyViolations: panelVisibility.showPolicyPosture
        ? formatScenarioPolicyViolations(scenario.policy_preview)
        : [],
      policyDisclaimer: panelVisibility.showPolicyPosture
        ? scenario.policy_preview?.disclaimer ?? POLICY_PREVIEW_DISCLAIMER
        : null,
    };
  });
  async function handleFlightSearch() {
    const requestVersion = ++flightSearchRequestVersion.current;
    setFlightSearchBusy(true);
    setFlightSearchError(null);
    try {
      const result = await searchTripFlights(trip.trip_id);
      if (requestVersion === flightSearchRequestVersion.current) {
        setFlightSearch(result);
      }
    } catch (error) {
      if (requestVersion === flightSearchRequestVersion.current) {
        setFlightSearchError(error instanceof Error ? error.message : "The flight search failed.");
      }
    } finally {
      if (requestVersion === flightSearchRequestVersion.current) {
        setFlightSearchBusy(false);
      }
    }
  }

  function handleViewRoute(scenarioId: string) {
    handleScenarioSelection(scenarioId);
    setActiveTab("map");
    workspaceTabRefs.current.map?.focus();
  }

  function handleScenarioSelection(scenarioId: string) {
    setScenarioSelection({ scenarioId, isExplicit: true });
    setSelectedSegmentId(null);
  }

  async function handleUseSavedScenario(savedScenarioId: string) {
    const latestWorkspace = currentWorkspaceRef.current;
    const tripId = latestWorkspace.trip_record.trip.trip_id;
    const targetScenario = latestWorkspace.saved_scenarios.find(
      (scenario) => scenario.saved_scenario_id === savedScenarioId
    );
    const targetVersion = targetScenario?.versions.find(
      (version) => version.version_id === targetScenario.current_version_id
    );
    const { eligibleScenarioIds: latestEligibleScenarioIds } =
      resolveEligibleScenarios(latestWorkspace);
    if (
      getInFlightActiveSavedScenarioId(tripId) !== null ||
      savedScenarioId === latestWorkspace.session.current_saved_scenario_id ||
      isPendingInTripRevision(targetScenario, targetVersion, latestEligibleScenarioIds)
    ) {
      return;
    }
    await runActiveSavedScenarioSwitch(tripId, savedScenarioId);
  }

  function clearInTripRequest() {
    inTripRequestRef.current = null;
  }

  function inTripRequestForDraft(
    tripId: string,
    sessionStateId: string,
    summary: string
  ): InTripTriggerEventPayload {
    const retained =
      inTripRequestRef.current?.payload.trip_id === tripId ? inTripRequestRef.current : null;
    // A lost response may hide a saved event, so replay exactly what was sent first.
    if (retained !== null && !retained.rejected) {
      return retained.payload;
    }
    // After a 400 the traveller may have fixed the workspace, so read it again. Keeping the
    // event ID means the server still cannot save this draft twice.
    const payload: InTripTriggerEventPayload = {
      trigger_event_id: retained?.payload.trigger_event_id ?? `trigger:${crypto.randomUUID()}`,
      trip_id: tripId,
      session_state_id: sessionStateId,
      trigger_kind: inTripKind,
      severity: inTripSeverity,
      change_scope: inTripScope,
      observed_at: retained?.payload.observed_at ?? new Date().toISOString(),
      summary,
      affected_saved_scenario_id: currentWorkspace.session.current_saved_scenario_id,
      affected_checkpoint_id: currentWorkspace.planner_memory.current_checkpoint_id,
    };
    inTripRequestRef.current = { payload, rejected: false };
    return payload;
  }

  function resetInTripDisruptionForm() {
    setInTripSummary("");
    setInTripKind("closure");
    setInTripSeverity("disruptive");
    setInTripScope("day_segment");
  }

  async function handleInTripEventSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const summary = inTripSummary.trim();
    if (summary.length === 0 || summary.length > 600) {
      setInTripError(
        summary.length === 0
          ? "Describe what happened before reporting the disruption."
          : "Keep the summary to 600 characters or fewer."
      );
      return;
    }
    const sessionStateId = currentWorkspace.trip_record.artifact_refs.session_state_id;
    if (sessionStateId === null) {
      setInTripError("This trip does not have an active planner session yet.");
      return;
    }
    const tripId = trip.trip_id;
    const payload = inTripRequestForDraft(tripId, sessionStateId, summary);
    let eventAccepted = false;
    setInTripBusy(true);
    setInTripError(null);
    setInTripNotice(null);
    try {
      const nextPlannerSession = await submitInTripPlannerEvent(tripId, payload);
      eventAccepted = true;
      const refreshedWorkspace = await fetchWorkspace(tripId);
      if (
        !isMountedRef.current ||
        currentWorkspaceRef.current.trip_record.trip.trip_id !== tripId ||
        refreshedWorkspace.trip_record.trip.trip_id !== tripId
      ) {
        return;
      }
      clearInTripRequest();
      const installsFreshPanel = canInstallPlannerSessionPanel(
        refreshedWorkspace,
        nextPlannerSession,
        rejectedPresentationIdsRef.current
      );
      const mergedWorkspace = installsFreshPanel
        ? mergePlannerSessionState(
            refreshedWorkspace,
            nextPlannerSession,
            rejectedPresentationIdsRef.current
          )
        : refreshedWorkspace;
      invalidatePendingFeedbackResponses();
      if (installsFreshPanel) {
        invalidateStaleFeedbackRecovery(true);
        setPlannerError(null);
        setPlannerBusyLabel(null);
        setPlannerConversationBusyLabel(null);
      }
      const previousWorkspace = currentWorkspaceRef.current;
      const inTripSubmitNotice = describeInTripSubmitOutcome(
        nextPlannerSession,
        payload.trigger_event_id,
        previousWorkspace,
        mergedWorkspace
      );
      currentWorkspaceRef.current = mergedWorkspace;
      startTransition(() => {
        if (installsFreshPanel) {
          setPlannerSession(nextPlannerSession);
        }
        setCurrentWorkspace(mergedWorkspace);
        setScenarioSelection((current) => reconcileScenarioSelection(current, mergedWorkspace));
        resetInTripDisruptionForm();
        setInTripNotice(inTripSubmitNotice);
      });
    } catch (error) {
      if (
        !eventAccepted &&
        getApiClientErrorStatus(error) === 400 &&
        inTripRequestRef.current?.payload === payload
      ) {
        inTripRequestRef.current.rejected = true;
      }
      if (isMountedRef.current) {
        setInTripError(getErrorMessage(error, "The in-trip event could not be applied."));
      }
    } finally {
      if (isMountedRef.current) {
        setInTripBusy(false);
      }
    }
  }

  async function handlePlanningModeChange(mode: PlanningMode) {
    if (mode === currentWorkspace.session.selected_planning_mode) {
      return;
    }
    const requestVersion = ++planningModeRequestVersionRef.current;
    planningModeBusyOwner.current = requestVersion;
    const startConflictVersion = staleFeedbackConflictVersionRef.current;
    const startWorkspaceEpoch = workspaceEpochRef.current;
    setPlanningModeError(null);
    setPlanningModeBusy(true);
    plannerSessionLoadVersion.current += 1;
    try {
      const nextWorkspace = await updateWorkspacePlanningMode(trip.trip_id, mode);
      if (
        !isMountedRef.current ||
        workspaceEpochRef.current !== startWorkspaceEpoch ||
        planningModeRequestVersionRef.current !== requestVersion
      ) {
        return;
      }
      const nextPresentationId = workspacePresentationId(nextWorkspace.session);
      const isRejectedPresentation =
        nextPresentationId !== null && rejectedPresentationIdsRef.current.has(nextPresentationId);
      const conflictOccurred = startConflictVersion !== staleFeedbackConflictVersionRef.current;
      const canReplacePanel =
        !isRejectedPresentation &&
        !conflictOccurred &&
        workspaceIncludesActivity(currentWorkspaceRef.current, nextWorkspace) &&
        (!plannerOptionFeedbackBlockedRef.current || nextPresentationId !== null);
      if (canReplacePanel) {
        invalidatePendingFeedbackResponses();
        invalidateStaleFeedbackRecovery(true);
        setPlannerError(null);
        setPlannerBusyLabel(null);
        currentWorkspaceRef.current = nextWorkspace;
        setCurrentWorkspace(nextWorkspace);
        setScenarioSelection((current) => reconcileScenarioSelection(current, nextWorkspace));
      } else {
        currentWorkspaceRef.current = mergePlanningModeMutation(
          currentWorkspaceRef.current,
          nextWorkspace
        );
        setCurrentWorkspace((current) => {
          const merged = mergePlanningModeMutation(current, nextWorkspace);
          currentWorkspaceRef.current = merged;
          return merged;
        });
      }
    } catch (error) {
      if (
        isMountedRef.current &&
        workspaceEpochRef.current === startWorkspaceEpoch &&
        planningModeRequestVersionRef.current === requestVersion
      ) {
        setPlanningModeError(error instanceof Error ? error.message : "Planning mode update failed.");
      }
    } finally {
      if (isMountedRef.current && planningModeBusyOwner.current === requestVersion) {
        setPlanningModeBusy(false);
      }
    }
  }

  async function handleDecisionAnswer(decisionId: string, choice: string) {
    const requestVersion = ++decisionAnswerRequestVersionRef.current;
    const startConflictVersion = staleFeedbackConflictVersionRef.current;
    const startWorkspaceEpoch = workspaceEpochRef.current;
    const ownsPlannerStatus = !plannerOptionFeedbackBlockedRef.current;
    if (ownsPlannerStatus) {
      setPlannerError(null);
      setPlannerBusyLabel("Saving planner decision...");
    }
    plannerSessionLoadVersion.current += 1;
    try {
      const nextWorkspace = await answerPlannerDecision(trip.trip_id, decisionId, choice);
      if (!isMountedRef.current || workspaceEpochRef.current !== startWorkspaceEpoch) {
        return;
      }
      const nextPresentationId = workspacePresentationId(nextWorkspace.session);
      const isRejectedPresentation =
        nextPresentationId !== null && rejectedPresentationIdsRef.current.has(nextPresentationId);
      const conflictOccurred = startConflictVersion !== staleFeedbackConflictVersionRef.current;
      const isLatestDecisionRequest = decisionAnswerRequestVersionRef.current === requestVersion;
      const canReplacePanel =
        isLatestDecisionRequest &&
        !isRejectedPresentation &&
        !conflictOccurred &&
        workspaceIncludesActivity(currentWorkspaceRef.current, nextWorkspace) &&
        (!plannerOptionFeedbackBlockedRef.current || nextPresentationId !== null);
      if (canReplacePanel) {
        invalidatePendingFeedbackResponses();
        invalidateStaleFeedbackRecovery(true);
        setPlannerError(null);
        setPlannerBusyLabel(null);
        currentWorkspaceRef.current = nextWorkspace;
        setCurrentWorkspace(nextWorkspace);
        setScenarioSelection((current) => reconcileScenarioSelection(current, nextWorkspace));
      } else {
        if (plannerOptionFeedbackBlockedRef.current || conflictOccurred) {
          answeredDecisionIdsDuringRecoveryRef.current.add(decisionId);
        }
        currentWorkspaceRef.current = mergeDecisionAnswerMutation(
          currentWorkspaceRef.current,
          decisionId
        );
        setCurrentWorkspace((current) => {
          const merged = mergeDecisionAnswerMutation(current, decisionId);
          currentWorkspaceRef.current = merged;
          return merged;
        });
      }
    } catch (error) {
      if (
        isMountedRef.current &&
        workspaceEpochRef.current === startWorkspaceEpoch &&
        ownsPlannerStatus &&
        startConflictVersion === staleFeedbackConflictVersionRef.current &&
        !plannerOptionFeedbackBlockedRef.current &&
        decisionAnswerRequestVersionRef.current === requestVersion
      ) {
        setPlannerError(error instanceof Error ? error.message : "Planner decision update failed.");
      }
    } finally {
      if (
        isMountedRef.current &&
        workspaceEpochRef.current === startWorkspaceEpoch &&
        ownsPlannerStatus &&
        startConflictVersion === staleFeedbackConflictVersionRef.current &&
        !plannerOptionFeedbackBlockedRef.current &&
        decisionAnswerRequestVersionRef.current === requestVersion
      ) {
        setPlannerBusyLabel(null);
      }
    }
  }

  async function refreshStalePlannerPanel() {
    setOptionFeedbackBlocked(true);
    setPlannerError("Planner options changed. Refreshing the panel...");
    setPlannerBusyLabel("Refreshing planner panel...");
    plannerSessionLoadVersion.current += 1;
    staleFeedbackRecoveryVersion.current += 1;
    staleFeedbackRecoveryInFlightRef.current = true;
    const recoveryVersion = staleFeedbackRecoveryVersion.current;
    try {
      const refreshedWorkspace = await fetchWorkspace(trip.trip_id);
      if (!isMountedRef.current || staleFeedbackRecoveryVersion.current !== recoveryVersion) {
        return;
      }
      const answeredDecisionIds = new Set(answeredDecisionIdsDuringRecoveryRef.current);
      answeredDecisionIdsDuringRecoveryRef.current.clear();
      staleFeedbackRecoveryInstallVersion.current += 1;
      currentWorkspaceRef.current = mergeStalePlannerRefresh(
        currentWorkspaceRef.current,
        refreshedWorkspace,
        answeredDecisionIds
      );
      setCurrentWorkspace((current) => {
        const merged = mergeStalePlannerRefresh(current, refreshedWorkspace, answeredDecisionIds);
        currentWorkspaceRef.current = merged;
        return merged;
      });
      setScenarioSelection((current) => reconcileScenarioSelection(current, refreshedWorkspace));
      setPlannerError(null);
      setOptionFeedbackBlocked(false);
    } catch (refreshError) {
      if (!isMountedRef.current || staleFeedbackRecoveryVersion.current !== recoveryVersion) {
        return;
      }
      setPlannerError(
        refreshError instanceof Error
          ? refreshError.message
          : "Planner feedback refresh failed."
      );
    } finally {
      if (isMountedRef.current && staleFeedbackRecoveryVersion.current === recoveryVersion) {
        staleFeedbackRecoveryInFlightRef.current = false;
        setPlannerBusyLabel(null);
      }
    }
  }

  async function handleOptionFeedback(
    optionId: string,
    actionType: string,
    decisionId: string | null,
    presentationId: string | null
  ) {
    if (plannerOptionFeedbackBlockedRef.current) {
      return;
    }
    const requestVersion = ++feedbackRequestVersionRef.current;
    setPlannerError(null);
    setPlannerBusyLabel("Saving planner feedback...");
    plannerSessionLoadVersion.current += 1;
    const startWorkspaceEpoch = workspaceEpochRef.current;
    const startConflictVersion = staleFeedbackConflictVersionRef.current;
    let refreshingStalePanel = false;
    try {
      const normalizedPresentationId = presentationId?.trim() || null;
      if (!normalizedPresentationId) {
        throw new Error("Planner options are not ready for feedback yet.");
      }
      const nextWorkspace = await submitPlannerOptionFeedback(
        trip.trip_id,
        optionId,
        actionType as
          | "accept"
          | "reject"
          | "revise"
          | "save_as_fallback"
          | "do_more_before_asking_again",
        decisionId,
        normalizedPresentationId
      );
      if (
        isMountedRef.current &&
        requestVersion > feedbackResponseFloorRef.current &&
        workspaceEpochRef.current === startWorkspaceEpoch &&
        staleFeedbackConflictVersionRef.current === startConflictVersion
      ) {
        feedbackResponseFloorRef.current = requestVersion;
        invalidateStaleFeedbackRecovery(true);
        currentWorkspaceRef.current = nextWorkspace;
        setCurrentWorkspace(nextWorkspace);
        setScenarioSelection((current) => {
          if (actionType === "reject") {
            const rejectedScenario = resolveRouteComparison(nextWorkspace).scenarios.find(
              (scenario) =>
                scenario.scenario_id === optionId || scenario.route_option_id === optionId
            );
            if (
              current.scenarioId === optionId ||
              (rejectedScenario != null && current.scenarioId === rejectedScenario.scenario_id)
            ) {
              return {
                scenarioId: resolveMapScenarioId(nextWorkspace),
                isExplicit: false,
              };
            }
          }
          return reconcileScenarioSelection(current, nextWorkspace);
        });
      }
    } catch (error) {
      const normalizedPresentationId = presentationId?.trim() || null;
      if (getApiClientErrorStatus(error) === 409) {
        if (normalizedPresentationId) {
          rejectedPresentationIdsRef.current.add(normalizedPresentationId);
        }
        if (workspacePresentationId(currentWorkspaceRef.current.session) !== normalizedPresentationId) {
          return;
        }
        staleFeedbackConflictVersionRef.current += 1;
        refreshingStalePanel = true;
        await refreshStalePlannerPanel();
        return;
      }
      if (
        normalizedPresentationId &&
        workspacePresentationId(currentWorkspaceRef.current.session) !== normalizedPresentationId
      ) {
        return;
      }
      setPlannerError(error instanceof Error ? error.message : "Planner feedback update failed.");
    } finally {
      if (
        !refreshingStalePanel &&
        feedbackRequestVersionRef.current === requestVersion &&
        workspaceEpochRef.current === startWorkspaceEpoch &&
        staleFeedbackConflictVersionRef.current === startConflictVersion
      ) {
        setPlannerBusyLabel(null);
      }
    }
  }

  async function handleRouteOptionAction(optionId: string, actionType: RouteOptionActionType) {
    setRouteOptionError(null);
    setRouteOptionSuccess(null);
    setRouteOptionBusyLabel("Saving route option...");
    plannerSessionLoadVersion.current += 1;
    try {
      const nextWorkspace = await submitRouteOptionAction(trip.trip_id, optionId, actionType);
      invalidatePendingFeedbackResponses();
      invalidateStaleFeedbackRecovery(true);
      setPlannerError(null);
      setPlannerBusyLabel(null);
      currentWorkspaceRef.current = nextWorkspace;
      startTransition(() => {
        setCurrentWorkspace(nextWorkspace);
        setScenarioSelection({
          scenarioId: resolveMapScenarioId(nextWorkspace),
          isExplicit: false,
        });
        setRouteOptionSuccess(ROUTE_OPTION_ACTION_SUCCESS[actionType]);
      });
    } catch (error) {
      setRouteOptionError(error instanceof Error ? error.message : "Route option update failed.");
    } finally {
      setRouteOptionBusyLabel(null);
    }
  }

  async function handlePlannerTurnSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const message = plannerConversationDraft.trim();
    if (!message) {
      setPlannerConversationError("Enter a planner message before sending a turn.");
      return;
    }

    setPlannerConversationNotice(null);
    setPlannerConversationError(null);
    setPlannerConversationBusyLabel("Sending planner turn...");
    plannerSessionLoadVersion.current += 1;
    const toolCalls: PlannerToolCallRequest[] = [
      {
        tool_name: "build_daily_menu",
        arguments: {
          commercial_target: sourceMixTarget,
          time_budget_minutes: 360,
        },
      },
    ];
    const turnConflictVersion = staleFeedbackConflictVersionRef.current;
    const recoveryInstallVersionAtTurnStart = staleFeedbackRecoveryInstallVersion.current;
    const startWorkspaceEpoch = workspaceEpochRef.current;
    const previousPlannerMessageIds = new Set(
      (plannerSession?.messages ?? [])
        .filter((item) => item.role === "planner")
        .map((item) => item.message_id)
    );
    try {
      const observedPresentationId = renderedPresentationIdRef.current;
      const nextPlannerSession = observedPresentationId
        ? await submitPlannerTurn(trip.trip_id, message, toolCalls, observedPresentationId)
        : await submitPlannerTurn(trip.trip_id, message, toolCalls);
      if (!isMountedRef.current || workspaceEpochRef.current !== startWorkspaceEpoch) {
        return;
      }
      const latestTurnPlannerMessage = [...nextPlannerSession.messages]
        .reverse()
        .find(
          (item) =>
            item.role === "planner" && !previousPlannerMessageIds.has(item.message_id)
        );
      const staleOptionFeedback = extractStaleOptionFeedbackResult(latestTurnPlannerMessage);
      const staleRejectedPresentationId = staleOptionFeedback
        ? (staleOptionFeedback.rejectedPresentationId ??
          (observedPresentationId &&
          (!staleOptionFeedback.submittedPresentationId ||
            staleOptionFeedback.submittedPresentationId === observedPresentationId)
            ? observedPresentationId
            : null))
        : null;
      if (staleRejectedPresentationId) {
        rejectedPresentationIdsRef.current.add(staleRejectedPresentationId);
      }
      const nextPresentationId = workspacePresentationId(nextPlannerSession.session);
      const startedBeforeConflict =
        turnConflictVersion !== staleFeedbackConflictVersionRef.current;
      const installsFreshPanel =
        !startedBeforeConflict &&
        recoveryInstallVersionAtTurnStart === staleFeedbackRecoveryInstallVersion.current &&
        canInstallPlannerSessionPanel(
          currentWorkspaceRef.current,
          nextPlannerSession,
          rejectedPresentationIdsRef.current
        );
      const supersedesRecovery =
        installsFreshPanel &&
        (!plannerOptionFeedbackBlockedRef.current || nextPresentationId !== null);
      if (supersedesRecovery) {
        invalidatePendingFeedbackResponses();
        invalidateStaleFeedbackRecovery(true);
        setPlannerError(null);
        setPlannerBusyLabel(null);
      }
      const currentPresentationBeforeMerge = workspacePresentationId(
        currentWorkspaceRef.current.session
      );
      if (installsFreshPanel) {
        currentWorkspaceRef.current = mergePlannerSessionState(
          currentWorkspaceRef.current,
          nextPlannerSession,
          rejectedPresentationIdsRef.current
        );
      }
      startTransition(() => {
        setPlannerSession(nextPlannerSession);
        if (installsFreshPanel) {
          setCurrentWorkspace((current) => {
            const merged = mergePlannerSessionState(
              current,
              nextPlannerSession,
              rejectedPresentationIdsRef.current
            );
            currentWorkspaceRef.current = merged;
            return merged;
          });
        }
        setPlannerConversationDraft("");
      });
      if (staleOptionFeedback) {
        const installedCurrentPanel = installsFreshPanel && nextPresentationId !== null;
        const currentPanelStillNeedsRecovery =
          currentPresentationBeforeMerge === null ||
          currentPresentationBeforeMerge === observedPresentationId ||
          (staleRejectedPresentationId !== null &&
            currentPresentationBeforeMerge === staleRejectedPresentationId);
        if (
          !installedCurrentPanel &&
          !staleFeedbackRecoveryInFlightRef.current &&
          currentPanelStillNeedsRecovery
        ) {
          staleFeedbackConflictVersionRef.current += 1;
          void refreshStalePlannerPanel();
        }
      }
    } catch (error) {
      if (isMountedRef.current && workspaceEpochRef.current === startWorkspaceEpoch) {
        setPlannerConversationError(
          error instanceof Error ? error.message : "Planner conversation turn failed."
        );
      }
    } finally {
      if (isMountedRef.current && workspaceEpochRef.current === startWorkspaceEpoch) {
        setPlannerConversationBusyLabel(null);
      }
    }
  }

  function handlePlannerPromptSuggestion(draft: string) {
    setPlannerConversationDraft(draft);
    setPlannerConversationNotice("Draft added. Edit it if needed, then send it to the planner.");
    setPlannerConversationError(null);
    plannerConversationTextareaRef.current?.focus();
  }

  async function handleBudgetSave(payload: BudgetPlanUpsertPayload) {
    setBudgetError(null);
    setBudgetBusyLabel("Saving workspace budget...");
    try {
      const nextBudgetState = await saveWorkspaceBudget(trip.trip_id, payload);
      startTransition(() => {
        setCurrentWorkspace((current) => mergeWorkspaceBudgetState(current, nextBudgetState));
      });
    } catch (error) {
      setBudgetError(error instanceof Error ? error.message : "Budget plan update failed.");
    } finally {
      setBudgetBusyLabel(null);
    }
  }

  useEffect(() => {
    let cancelled = false;
    fetchCurrentSession()
      .then((session) => {
        if (!cancelled) {
          setRequesterName(session.user.display_name);
        }
      })
      .catch(() => {
        // The packet falls back to the name on the entered prices, then "Not recorded".
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchTripPrices(trip.trip_id)
      .then((next) => {
        if (!cancelled) {
          setTripPrices(next);
        }
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setTripPricesError(
            error instanceof Error ? error.message : "Loading trip prices failed."
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, [trip.trip_id]);

  async function handleTripPriceSave(
    component: string,
    amount: number | null,
    currency: string,
    note: string,
    fareDetail?: FareDetail
  ) {
    proposalRefreshVersion.current += 1;
    setProposalBusyLabel(null);
    if (portalHandoffAttempt.current !== null) {
      portalHandoffAttempt.current.cancelled = true;
      portalHandoffAttempt.current = null;
    }
    setTripPricesError(null);
    setTripPricesBusy(true);
    try {
      const next = await saveTripPrice(trip.trip_id, {
        component,
        amount,
        currency,
        note,
        ...(fareDetail
          ? {
              transport_category: fareDetail.transportCategory,
              flight_amount: fareDetail.flightAmount,
              lowest_amount: fareDetail.lowestAmount,
              lowest_evidence_url: fareDetail.lowestEvidenceUrl,
              evidence_attested: fareDetail.evidenceAttested,
              cabin_class: fareDetail.cabinClass,
              flight_hours: fareDetail.flightHours,
              evidence_url: fareDetail.evidenceUrl,
            }
          : {}),
      });
      setTripPrices(next);
      // Until the authoritative refresh succeeds, do not pair new prices with an old verdict.
      setCurrentWorkspace((current) => ({ ...current, proposal_state: null, view_model: null }));
      // Re-read the workspace so the entered figure reaches Compare and the approval
      // packet in the same interaction, rather than after a reload the traveller has no
      // reason to expect.
      const refreshed = await fetchWorkspace(trip.trip_id);
      startTransition(() => {
        setCurrentWorkspace(refreshed);
        setScenarioSelection((current) => reconcileScenarioSelection(current, refreshed));
        setProposalStatusMessage(
          refreshed.proposal_state == null || refreshed.proposal_state.summary.evaluation_result_status === "stale"
            ? "Needs a new policy check — re-run the policy check before approval."
            : null
        );
      });
    } catch (error) {
      setTripPricesError(error instanceof Error ? error.message : "Saving that price failed.");
    } finally {
      setTripPricesBusy(false);
    }
  }

  async function handleSpendRecord(payload: ActualSpendEventUpsertPayload) {
    setBudgetError(null);
    setBudgetBusyLabel("Recording actual spend...");
    try {
      const nextBudgetState = await recordWorkspaceSpendEvent(trip.trip_id, payload);
      startTransition(() => {
        setCurrentWorkspace((current) => mergeWorkspaceBudgetState(current, nextBudgetState));
      });
    } catch (error) {
      setBudgetError(error instanceof Error ? error.message : "Spend entry failed.");
    } finally {
      setBudgetBusyLabel(null);
    }
  }

  function mergeNotebookItem(
    current: WorkspaceData,
    updatedItem: PlanningNotebookItem
  ): WorkspaceData {
    const notebook = current.planning_notebook;
    if (!notebook) {
      return current;
    }
    const items = notebook.items.map((item) =>
      item.notebook_item_id === updatedItem.notebook_item_id ? updatedItem : item
    );
    const existingIds = new Set(notebook.items.map((i) => i.notebook_item_id));
    if (!existingIds.has(updatedItem.notebook_item_id)) {
      items.push(updatedItem);
    }
    return { ...current, planning_notebook: rebuildNotebookState(notebook, items) };
  }

  function mergeNotebookItemDeleted(
    current: WorkspaceData,
    notebookItemId: string
  ): WorkspaceData {
    const notebook = current.planning_notebook;
    if (!notebook) {
      return current;
    }
    const items = notebook.items.filter((item) => item.notebook_item_id !== notebookItemId);
    const nextFocus: PlanningNotebookFocus = {
      category: notebook.focus.category,
      notebook_item_id:
        notebook.focus.notebook_item_id === notebookItemId
          ? null
          : notebook.focus.notebook_item_id,
    };
    return {
      ...current,
      planning_notebook: { ...rebuildNotebookState(notebook, items), focus: nextFocus },
    };
  }

  function mergeNotebookFocus(
    current: WorkspaceData,
    nextFocus: PlanningNotebookFocus
  ): WorkspaceData {
    const notebook = current.planning_notebook;
    if (!notebook) {
      return current;
    }
    return { ...current, planning_notebook: { ...notebook, focus: nextFocus } };
  }

  async function handleNotebookCreate(payload: {
    title: string;
    category: NotebookCategory;
    note?: string;
    priority?: NotebookPriority;
  }) {
    setNotebookError(null);
    setNotebookSuccess(null);
    setNotebookBusyLabel("Adding notebook item...");
    try {
      const newItem = await createNotebookItem(trip.trip_id, payload);
      startTransition(() => {
        setCurrentWorkspace((current) => mergeNotebookItem(current, newItem));
        setNotebookSuccess("Notebook item added.");
      });
    } catch (error) {
      setNotebookError(error instanceof Error ? error.message : "Notebook item creation failed.");
    } finally {
      setNotebookBusyLabel(null);
    }
  }

  async function handleNotebookComplete(notebookItemId: string) {
    setNotebookError(null);
    setNotebookSuccess(null);
    try {
      const updatedItem = await updateNotebookItem(trip.trip_id, notebookItemId, {
        status: "completed",
      });
      startTransition(() => {
        setCurrentWorkspace((current) => mergeNotebookItem(current, updatedItem));
        setNotebookSuccess("Notebook item marked complete.");
      });
    } catch (error) {
      setNotebookError(error instanceof Error ? error.message : "Notebook item update failed.");
    }
  }

  async function handleNotebookReopen(notebookItemId: string) {
    setNotebookError(null);
    setNotebookSuccess(null);
    try {
      const updatedItem = await updateNotebookItem(trip.trip_id, notebookItemId, {
        status: "active",
      });
      startTransition(() => {
        setCurrentWorkspace((current) => mergeNotebookItem(current, updatedItem));
        setNotebookSuccess("Notebook item reopened.");
      });
    } catch (error) {
      setNotebookError(error instanceof Error ? error.message : "Notebook item reopen failed.");
    }
  }

  async function handleNotebookDelete(notebookItemId: string) {
    setNotebookError(null);
    setNotebookSuccess(null);
    try {
      await deleteNotebookItem(trip.trip_id, notebookItemId);
      startTransition(() => {
        setCurrentWorkspace((current) => mergeNotebookItemDeleted(current, notebookItemId));
        setNotebookSuccess("Notebook item deleted.");
      });
    } catch (error) {
      setNotebookError(error instanceof Error ? error.message : "Notebook item deletion failed.");
    }
  }

  function handleWorkspaceTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, tabId: WorkspaceTab) {
    const currentIndex = WORKSPACE_TABS.findIndex((tab) => tab.id === tabId);
    const direction = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!direction) {
      return;
    }

    event.preventDefault();
    const nextIndex = (currentIndex + direction + WORKSPACE_TABS.length) % WORKSPACE_TABS.length;
    const nextTab = WORKSPACE_TABS[nextIndex].id;
    setActiveTab(nextTab);
    workspaceTabRefs.current[nextTab]?.focus();
  }

  async function handleNotebookSetFocus(focus: {
    category?: NotebookCategory | null;
    notebook_item_id?: string | null;
  }) {
    setNotebookError(null);
    setNotebookSuccess(null);
    try {
      const nextFocus = await setNotebookFocus(trip.trip_id, focus);
      startTransition(() => {
        setCurrentWorkspace((current) => mergeNotebookFocus(current, nextFocus));
        setNotebookSuccess(
          focus.category || focus.notebook_item_id ? "Notebook focus updated." : "Notebook focus cleared."
        );
      });
    } catch (error) {
      setNotebookError(error instanceof Error ? error.message : "Notebook focus update failed.");
    }
  }

  async function handleProposalRefresh() {
    const refreshVersion = proposalRefreshVersion.current + 1;
    proposalRefreshVersion.current = refreshVersion;
    setProposalError(null);
    setProposalStatusMessage(null);
    setProposalBusyLabel("Refreshing live policy status...");
    try {
      const nextProposalState = await refreshWorkspaceProposalStatus(trip.trip_id);
      if (refreshVersion !== proposalRefreshVersion.current) {
        return;
      }
      if (nextProposalState == null) {
        startTransition(() => {
          setCurrentWorkspace((current) => ({
            ...current,
            proposal_state: null,
          }));
        });
        setProposalStatusMessage("Policy status refreshed: no approval packet is currently saved.");
        return;
      }
      const nextLifecycle = deriveProposalLifecyclePresentation(
        nextProposalState,
        nextProposalState.follow_up
      );
      // The readiness rows read the server's view model, which the submission changes. Take
      // only that from a fresh read — the rest of the screen stays as the traveller has it —
      // otherwise a passed trip read "Needs follow-up" beside "Policy compliant" until reload.
      let refreshedViewModel: WorkspaceData["view_model"] | undefined;
      try {
        refreshedViewModel = (await fetchWorkspace(currentWorkspace.trip_record.trip.trip_id))
          .view_model;
      } catch {
        refreshedViewModel = undefined;
      }
      if (refreshVersion !== proposalRefreshVersion.current) {
        return;
      }
      startTransition(() => {
        setCurrentWorkspace((current) => ({
          ...current,
          proposal_state: nextProposalState,
          ...(refreshedViewModel !== undefined ? { view_model: refreshedViewModel } : {}),
        }));
      });
      setProposalStatusMessage(
        nextLifecycle.state === "failed"
          ? `Policy refresh completed with a policy failure: ${nextLifecycle.summary}`
          : `Policy status refreshed: ${nextLifecycle.summary}`
      );
    } catch (error) {
      if (refreshVersion === proposalRefreshVersion.current) {
        setProposalError(error instanceof Error ? error.message : "Proposal status refresh failed.");
      }
    } finally {
      if (refreshVersion === proposalRefreshVersion.current) {
        setProposalBusyLabel(null);
      }
    }
  }

  async function handleProposalReoptimize() {
    if (tripPricesBusy) {
      return;
    }
    const refreshVersion = ++proposalRefreshVersion.current;
    setProposalError(null);
    setProposalStatusMessage(null);
    setProposalBusyLabel("Reoptimizing proposal...");
    try {
      const nextProposalState = await reoptimizeWorkspaceProposal(
        trip.trip_id,
        buildProposalReoptimizePayload(renderableProposalFollowUp)
      );
      if (refreshVersion !== proposalRefreshVersion.current) {
        return;
      }
      if (nextProposalState == null) {
        setProposalStatusMessage("Reoptimization returned no saved proposal state.");
        return;
      }
      startTransition(() => {
        setCurrentWorkspace((current) => ({
          ...current,
          proposal_state: nextProposalState,
        }));
      });
      const nextFollowUp = nextProposalState.follow_up;
      setProposalStatusMessage(
        nextFollowUp?.reoptimization_plan
          ? `Reoptimization plan ready: ${nextFollowUp.reoptimization_plan.target_title}`
          : nextFollowUp?.summary ?? "Proposal follow-up updated."
      );
    } catch (error) {
      if (refreshVersion === proposalRefreshVersion.current) {
        setProposalError(
          error instanceof Error ? error.message : "Proposal reoptimization failed."
        );
      }
    } finally {
      if (refreshVersion === proposalRefreshVersion.current) {
        setProposalBusyLabel(null);
      }
    }
  }

  function handlePrepareApprovalPacket() {
    void handleSubmitForApproval();
  }

  async function handleSubmitForApproval() {
    setProposalBusyLabel("Submitting for approval…");
    setProposalError(null);
    setProposalStatusMessage(null);
    const refreshVersion = ++proposalRefreshVersion.current;
    try {
      let submissionWorkspace = currentWorkspace;
      const hadExpiredPolicy = isPolicyStateExpired(submissionWorkspace.policy_state);
      if (readPolicyContext(submissionWorkspace) == null || hadExpiredPolicy) {
        // The step nothing ever performed. Without it buildProposalSubmissionPayload
        // throws "Policy context is not available for this workspace." and the button
        // appears to do nothing at all.
        setProposalBusyLabel("Fetching your travel policy…");
        const syncedPolicy = await syncWorkspacePolicy(
          submissionWorkspace.trip_record.trip.trip_id
        );
        if (refreshVersion !== proposalRefreshVersion.current) {
          return;
        }
        if (
          (syncedPolicy != null && isPolicyStateExpired(syncedPolicy)) ||
          (hadExpiredPolicy && syncedPolicy == null)
        ) {
          if (syncedPolicy != null && submissionWorkspace.proposal_state == null) {
            submissionWorkspace = { ...submissionWorkspace, policy_state: syncedPolicy };
            currentWorkspaceRef.current = submissionWorkspace;
            setCurrentWorkspace(submissionWorkspace);
          }
          setProposalError(EXPIRED_POLICY_REFRESH_ERROR);
          return;
        }
        if (syncedPolicy != null) {
          if (submissionWorkspace.proposal_state == null) {
            // Merge the synced policy in rather than refetching, so nothing else the
            // traveller has on screen is replaced underneath them.
            submissionWorkspace = { ...submissionWorkspace, policy_state: syncedPolicy };
            currentWorkspaceRef.current = submissionWorkspace;
            setCurrentWorkspace(submissionWorkspace);
          } else {
            let refreshedWorkspace: WorkspaceData | undefined;
            try {
              refreshedWorkspace = await fetchWorkspace(
                submissionWorkspace.trip_record.trip.trip_id
              );
            } catch {
              refreshedWorkspace = undefined;
            }
            if (refreshVersion !== proposalRefreshVersion.current) {
              return;
            }
            if (refreshedWorkspace != null) {
              submissionWorkspace = {
                ...submissionWorkspace,
                policy_state: refreshedWorkspace.policy_state ?? syncedPolicy,
                proposal_state: refreshedWorkspace.proposal_state,
                view_model: refreshedWorkspace.view_model,
              };
              currentWorkspaceRef.current = submissionWorkspace;
              setCurrentWorkspace(submissionWorkspace);
            } else {
              submissionWorkspace = { ...submissionWorkspace, policy_state: syncedPolicy };
            }
          }
        }
        setProposalBusyLabel("Submitting for approval…");
      }
      const nextProposalState = await submitTripForApproval(submissionWorkspace, selectedScenarioId);
      if (refreshVersion !== proposalRefreshVersion.current) {
        return;
      }
      if (nextProposalState == null) {
        setProposalStatusMessage("Policy check returned no saved result or approval packet.");
        return;
      }
      const nextLifecycle = deriveProposalLifecyclePresentation(
        nextProposalState,
        nextProposalState.follow_up
      );
      // As after a refresh: take the server's fresh view model, which the submission changes.
      let submittedViewModel: WorkspaceData["view_model"] | undefined;
      try {
        submittedViewModel = (await fetchWorkspace(submissionWorkspace.trip_record.trip.trip_id))
          .view_model;
      } catch {
        submittedViewModel = undefined;
      }
      if (refreshVersion !== proposalRefreshVersion.current) {
        return;
      }
      startTransition(() => {
        setCurrentWorkspace((current) => {
          const updated: WorkspaceData = {
            ...current,
            policy_state: submissionWorkspace.policy_state,
            proposal_state: nextProposalState,
            ...(submittedViewModel !== undefined ? { view_model: submittedViewModel } : {}),
          };
          currentWorkspaceRef.current = updated;
          return updated;
        });
      });
      setProposalStatusMessage(policyCheckStatusMessage(nextLifecycle));
    } catch (error) {
      if (refreshVersion === proposalRefreshVersion.current) {
        setProposalError(error instanceof Error ? error.message : "Approval submission failed.");
      }
    } finally {
      if (refreshVersion === proposalRefreshVersion.current) {
        setProposalBusyLabel(null);
      }
    }
  }

  async function handlePortalReceiptRefresh(submit = false) {
    if (portalHandoffAttempt.current !== null) portalHandoffAttempt.current.cancelled = true;
    const attempt = { cancelled: false };
    portalHandoffAttempt.current = attempt;
    setProposalBusyLabel(submit ? "Submitting reviewed request…" : "Refreshing approver status…");
    setProposalError(null);
    try {
      const result = await (submit ? submitWorkspacePortalHandoff(trip.trip_id) : refreshWorkspacePortalReceipt(trip.trip_id));
      if (!attempt.cancelled) {
        setCurrentWorkspace((current) => ({ ...current, proposal_state: result.proposal_state }));
      }
    } catch {
      if (!attempt.cancelled) {
        setCurrentWorkspace((current) => {
          const handoff = current.proposal_state?.portal_handoff;
          if (!current.proposal_state || !handoff) return current;
          return {
            ...current,
            proposal_state: {
              ...current.proposal_state,
              portal_handoff: {
                ...handoff,
                receipt_status: "unavailable",
                last_manager_submission_status:
                  handoff.last_manager_submission_status ?? handoff.manager_submission_status,
                last_manager_decision: handoff.last_manager_decision ?? handoff.manager_decision,
                manager_submission_status: "unknown",
                manager_decision: null,
              },
            },
          };
        });
        setProposalError(
          "Approver status could not be refreshed. Previously recorded state may be outdated."
        );
      }
    } finally {
      if (portalHandoffAttempt.current === attempt) {
        portalHandoffAttempt.current = null;
        if (!attempt.cancelled) setProposalBusyLabel(null);
      }
    }
  }

  async function handlePortalHandoff(answers?: PortalTravelerAnswers) {
    if (portalHandoffAttempt.current !== null) {
      portalHandoffAttempt.current.cancelled = true;
    }
    const attempt = { cancelled: false };
    portalHandoffAttempt.current = attempt;
    setProposalBusyLabel("Preparing approver portal handoff…");
    setProposalError(null);
    setProposalStatusMessage(null);
    try {
      const handoff = await prepareWorkspaceProposalHandoff(trip.trip_id, answers);
      if (attempt.cancelled) {
        return;
      }
      setCurrentWorkspace((current) => ({
        ...current,
        proposal_state:
          current.proposal_state == null
            ? null
            : { ...current.proposal_state, portal_handoff: handoff.handoff },
      }));
      submitTppPortalHandoff(handoff);
    } catch (error) {
      if (!attempt.cancelled) {
        setProposalError(
          error instanceof Error ? error.message : "Approver portal handoff failed."
        );
      }
    } finally {
      if (portalHandoffAttempt.current === attempt) {
        portalHandoffAttempt.current = null;
        if (!attempt.cancelled) {
          setProposalBusyLabel(null);
        }
      }
    }
  }

  function handleNextStepAction(actionTarget: string | null) {
    switch (actionTarget) {
      case "scenario-comparison":
        setActiveTab("compare");
        workspaceTabRefs.current.compare?.focus();
        return;
      case "planner":
        setActiveTab("plan");
        workspaceTabRefs.current.plan?.focus();
        return;
      case "approval":
        setActiveTab("policy");
        workspaceTabRefs.current.policy?.focus();
        return;
      case "budget":
        setActiveTab("budget");
        workspaceTabRefs.current.budget?.focus();
        return;
      case "trip-setup":
        // Setup is incomplete: open the setup form itself, not a tab that cannot edit it.
        navigate(`/trips/${trip.trip_id}/edit`);
        return;
      default:
        setActiveTab("plan");
        workspaceTabRefs.current.plan?.focus();
    }
  }

  async function handlePolicyServiceRetry() {
    setProposalBusyLabel("Retrying policy service check…");
    setProposalError(null);
    setProposalStatusMessage(null);
    const refreshVersion = ++proposalRefreshVersion.current;
    try {
      const nextProposalState = await retryPolicyServiceCheck(trip.trip_id);
      if (refreshVersion !== proposalRefreshVersion.current) {
        return;
      }
      setCurrentWorkspace((previous) =>
        previous
          ? {
              ...previous,
              proposal_state: nextProposalState,
            }
          : previous
      );
      setProposalStatusMessage(
        nextProposalState == null
          ? "Policy status refreshed: no approval packet is currently saved."
          : "Policy service check completed."
      );
    } catch (error) {
      if (refreshVersion === proposalRefreshVersion.current) {
        setProposalError(error instanceof Error ? error.message : "Policy service retry failed.");
      }
    } finally {
      if (refreshVersion === proposalRefreshVersion.current) {
        setProposalBusyLabel(null);
      }
    }
  }

  const policyPanelView = useMemo(
    () =>
      derivePolicyPanelView(currentWorkspace, {
        onPrepare: handlePrepareApprovalPacket,
        onRetry: handlePolicyServiceRetry,
        onSatisfyPrecondition: handlePrepareApprovalPacket,
      }),
    [currentWorkspace, trip.trip_id]
  );

  if (
    typeof window !== "undefined" &&
    (window as WorkspaceTestWindow).__TRIP_PLANNER_WORKSPACE_BREAK__
  ) {
    throw new Error("Workspace deliberate break enabled");
  }

  return (
    <section
      className={`workspace-layout${isCompactLayout ? " workspace-layout-compact" : ""}`}
      data-layout={isCompactLayout ? "compact" : "full"}
    >
      <div className={`workspace-hero ${STATUS_CARD_CLASS}`}>
        <p className="status-label">
          {productView?.user_summary.mode_label ?? "Trip workspace"}
        </p>
        <h1>{productView?.user_summary.trip_title ?? trip.title}</h1>
        <p>{productView?.user_summary.headline ?? trip.summary}</p>
        <p className="workspace-hero-actions">
          <Link to={`/trips/${trip.trip_id}/edit`}>Edit trip setup</Link>
        </p>
        {setupNotice ? (
          <p className="planner-inline-notice" role="status" data-testid="setup-notice">
            {setupNotice}
          </p>
        ) : null}
        {currentWorkspace.sample_data?.is_sample ? (
          <p className="muted-copy" role="status">
            {currentWorkspace.sample_data.label}: {currentWorkspace.sample_data.description}
          </p>
        ) : null}
        {productView ? (
          <div className="decision-stack" aria-label="Product workspace summary">
            {productView.user_summary.decided.length > 0 ? (
              <article className="decision-card">
                <p className="scenario-kicker">Decided</p>
                <ul>
                  {productView.user_summary.decided.map((item, index) => (
                    <li key={`${index}-${item}`}>{item}</li>
                  ))}
                </ul>
              </article>
            ) : null}
            {productView.user_summary.uncertain.length > 0 ? (
              <article className="decision-card">
                <p className="scenario-kicker">Still open</p>
                <ul>
                  {productView.user_summary.uncertain.map((item, index) => (
                    <li key={`${index}-${item}`}>{item}</li>
                  ))}
                </ul>
              </article>
            ) : null}
            <article className="decision-card">
              <p className="scenario-kicker">Next action</p>
              <h3>{productView.next_step.title}</h3>
              <p>{productView.next_step.summary}</p>
              {productView.next_step.action_label ? (
                productView.next_step.blocked ? (
                  <p className="muted-copy">{productView.next_step.action_label}</p>
                ) : (
                  <button
                    type="button"
                    className="secondary-button"
                    onClick={() => handleNextStepAction(productView.next_step.action_target)}
                  >
                    {productView.next_step.action_label}
                  </button>
                )
              ) : null}
            </article>
            {productView.business_summary ? (
              <article className="decision-card">
                <p className="scenario-kicker">Approval readiness</p>
                <h3>{productView.business_summary.headline}</h3>
                {productView.business_summary.blockers.length > 0 ? (
                  <ul>
                    {productView.business_summary.blockers.map((blocker, index) => (
                      <li key={`${index}-${blocker}`}>{blocker}</li>
                    ))}
                  </ul>
                ) : null}
              </article>
            ) : null}
          </div>
        ) : null}
        <dl className="workspace-meta">
          <div>
            <dt>Dates</dt>
            <dd>{formatDateRange(trip.trip_frame.start_date, trip.trip_frame.end_date)}</dd>
          </div>
          <div>
            <dt>Duration</dt>
            <dd>
              {trip.trip_frame.duration_days == null
                ? "Duration not set yet"
                : `${trip.trip_frame.duration_days} days`}
            </dd>
          </div>
          <div>
            <dt>Mode</dt>
            <dd>{productView?.user_summary.mode_label ?? formatTravelerToken(trip.mode)}</dd>
          </div>
          <div>
            <dt>Status</dt>
            <dd>{formatTravelerToken(trip.status)}</dd>
          </div>
        </dl>
        <p className="workspace-hero-emphasis">
          {isCompactLayout
            ? "Compact review keeps route, day plan, and next choices close together."
            : "Use this trip workspace to compare options, capture traveler notes, and move toward one clear next step."}
        </p>
        <button
          type="button"
          className="secondary-button no-print"
          aria-describedby={!hasSavedVerdict ? "approval-packet-verdict-help" : undefined}
          disabled={!hasSavedVerdict}
          onClick={() => {
            setActiveTab("policy");
            setShowApprovalPacket(true);
          }}
        >
          Print / Export approval packet
        </button>
        {!hasSavedVerdict ? (
          <p id="approval-packet-verdict-help" className="muted-copy">
            A saved policy verdict is required before an approval packet can be printed.
          </p>
        ) : null}
        <details className="workspace-help-disclosure">
          <summary>How to use this trip workspace</summary>
          <div className="workspace-help-grid">
            <article>
              <h3>Check the next decision</h3>
              <p>Start with trip status and open choices, then ask your planner for the next action to take.</p>
            </article>
            <article>
              <h3>Compare options</h3>
              <p>Use the map, route tradeoffs, day plan, and saved ideas to compare what fits this traveler goal.</p>
            </article>
            <article>
              <h3>Capture reminders</h3>
              <p>Send reminders to your planner so they stay with this trip and can be pulled into the next revision.</p>
            </article>
          </div>
        </details>
        {Object.keys(workspaceDebugSections).length > 0 ? (
          <details
            key={workspaceDebugDisclosureKey}
            className="workspace-debug-disclosure"
            open={showWorkspaceDebugDetails}
            onToggle={(event) => setShowWorkspaceDebugDetails(event.currentTarget.open)}
          >
            <summary>Advanced diagnostics</summary>
            <p className="muted-copy">
              {Object.keys(workspaceDebugSections).length} debug section
              {Object.keys(workspaceDebugSections).length === 1 ? "" : "s"} available for
              troubleshooting.
            </p>
            {showWorkspaceDebugDetails ? (
              <div className="workspace-debug-section-list">
                {Object.entries(workspaceDebugSections).map(([sectionId, section]) => (
                  <article key={sectionId} className="workspace-debug-section">
                    <h3>{section.title}</h3>
                    <pre>{JSON.stringify(section.payload, null, 2)}</pre>
                  </article>
                ))}
              </div>
            ) : null}
          </details>
        ) : null}
      </div>

      <div
        className="workspace-tabs"
        role="tablist"
        aria-label="Workspace sections"
        data-testid="workspace-tabs"
      >
        {WORKSPACE_TABS.map((tab) => (
          <button
            key={tab.id}
            ref={(element) => {
              workspaceTabRefs.current[tab.id] = element;
            }}
            id={workspaceTabButtonId(tab.id)}
            type="button"
            role="tab"
            aria-selected={activeTab === tab.id}
            aria-controls={workspaceTabPanelId(tab.id)}
            tabIndex={activeTab === tab.id ? 0 : -1}
            onClick={() => setActiveTab(tab.id)}
            onKeyDown={(event) => handleWorkspaceTabKeyDown(event, tab.id)}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {activeTab === "plan" ? (
        <PlanPanel labelledBy={workspaceTabButtonId("plan")}>
      <div className="workspace-grid">
        <PlannerPanel
          runtimeMode={currentWorkspace.planner_panel_state.planner_behavior.runtime_mode ?? "fallback"}
          runtimeStatus={currentWorkspace.planner_panel_state.planner_behavior.runtime_status ?? "fallback"}
          routeFocus={
            selectedRuntimeScenario
              ? {
                  title: selectedRuntimeScenario.title,
                  summary: selectedRouteSegment
                    ? `${selectedRouteSegment.fromLabel} to ${selectedRouteSegment.toLabel}`
                    : selectedRuntimeScenario.route_summary,
                }
              : null
          }
          timelineNotes={selectedTimelineNotes}
          planningModeControl={
            <PlanningModeSelector
              value={currentWorkspace.session.selected_planning_mode}
              busy={planningModeBusy}
              error={planningModeError}
              onChange={handlePlanningModeChange}
            />
          }
          busyLabel={plannerBusyLabel}
          errorMessage={plannerError}
          errorAction={
            plannerOptionFeedbackBlocked && !plannerBusyLabel ? (
              <button
                type="button"
                className="secondary-button"
                onClick={() => void refreshStalePlannerPanel()}
              >
                Refresh planner options
              </button>
            ) : null
          }
          plannerSurface={
            <PlannerSidePanelSurface
              key={currentWorkspace.planner_panel_state === workspace.planner_panel_state ? "loader" : "workspace"}
              state={currentWorkspace.planner_panel_state}
              presentationId={workspacePresentationId(currentWorkspace.session)}
              onRenderedPresentationChange={(nextPresentationId) => {
                renderedPresentationIdRef.current = nextPresentationId;
              }}
              onDecisionAnswer={handleDecisionAnswer}
              onOptionFeedback={handleOptionFeedback}
            />
          }
          conversationPanel={
            <section className="planner-conversation-card" aria-label="Planner conversation">
            <div className="planner-conversation-header">
              <div>
                <p className="scenario-kicker">Conversation</p>
                <h3>Message your planner</h3>
                <p>
                  Ask for comparisons, summaries, reminders, or a specific next step. The answer
                  stays with this trip.
                </p>
              </div>
              <div className="planner-conversation-actions">
                <span className="planner-conversation-pill">
                  {plannerSession?.messages.length ?? 0} message
                  {(plannerSession?.messages.length ?? 0) === 1 ? "" : "s"}
                </span>
                <button
                  type="button"
                  className="planner-diagnostics-toggle"
                  aria-pressed={showPlannerDiagnostics}
                  onClick={() => setShowPlannerDiagnostics((current) => !current)}
                >
                  Diagnostics
                </button>
              </div>
            </div>
            {plannerConversationBusyLabel ? (
              <p className="muted-copy">{plannerConversationBusyLabel}</p>
            ) : null}
            {plannerConversationNotice ? (
              <p className="planner-inline-success" role="status">
                {plannerConversationNotice}
              </p>
            ) : null}
            {plannerConversationError ? (
              <p className="planner-inline-error">{plannerConversationError}</p>
            ) : null}
            <div className="planner-message-list" aria-live="polite">
              {plannerSession == null || plannerSession.messages.length === 0 ? (
                <article className="planner-message planner-message-empty">
                  <p>
                    No planner conversation yet. Send a message to start shaping this trip.
                  </p>
                </article>
              ) : (
                plannerSession.messages.map((message) => (
                  <PlannerConversationMessage
                    key={message.message_id}
                    message={message}
                    showDiagnostics={showPlannerDiagnostics}
                  />
                ))
              )}
            </div>
            <div className="planner-prompt-suggestions" aria-label="Planner prompt suggestions">
              {PLANNER_PROMPT_SUGGESTIONS.map((suggestion) => (
                <button
                  key={suggestion.label}
                  type="button"
                  onClick={() => handlePlannerPromptSuggestion(suggestion.draft)}
                >
                  {suggestion.label}
                </button>
              ))}
            </div>
            {plannerSession?.runtime && plannerSession.runtime.mode !== "model" ? (
              // Stated beside the composer, before a question is asked (issue 1845).
              <p className="field-hint" data-testid="planner-offline-note">
                The planner is offline: it answers from this trip&apos;s own data (costs you entered,
                routes, the policy result, what to do next) and cannot answer other questions.
              </p>
            ) : null}
            <form className="planner-conversation-form" onSubmit={handlePlannerTurnSubmit}>
              <label>
                Message the planner
                <textarea
                  ref={plannerConversationTextareaRef}
                  value={plannerConversationDraft}
                  onChange={(event) => setPlannerConversationDraft(event.target.value)}
                  placeholder="Ask what to compare, what to remember, or what decision comes next."
                  rows={3}
                />
              </label>
              <button type="submit" disabled={Boolean(plannerConversationBusyLabel)}>
                Send message
              </button>
            </form>
          </section>
          }
        />

        {currentWorkspace.session.selected_planning_mode === "in-trip" ? (
          <section
            className={STATUS_CARD_CLASS}
            aria-labelledby="in-trip-event-form-title"
            data-testid="in-trip-event-form"
          >
            <p className="status-label">Mid-trip change</p>
            <h2 id="in-trip-event-form-title">Report what changed</h2>
            <p className="muted-copy">
              Describe what changed. The planner records the update and queues a pending revision
              when replanning is needed, without changing your active plan.
            </p>
            {inTripNotice ? (
              <p className="planner-inline-success" role="status">
                {inTripNotice}
              </p>
            ) : null}
            {inTripError ? (
              <p className="planner-inline-error" role="alert">
                {inTripError}
              </p>
            ) : null}
            <form className="planner-conversation-form" onSubmit={handleInTripEventSubmit}>
              <label htmlFor="in-trip-summary">
                What happened
                <textarea
                  id="in-trip-summary"
                  name="summary"
                  rows={4}
                  maxLength={600}
                  value={inTripSummary}
                  disabled={inTripBusy}
                  onChange={(changeEvent) => {
                    clearInTripRequest();
                    setInTripSummary(changeEvent.target.value);
                  }}
                />
              </label>
              <label htmlFor="in-trip-kind">
                Kind of change
                <select
                  id="in-trip-kind"
                  name="trigger_kind"
                  value={inTripKind}
                  disabled={inTripBusy}
                  onChange={(changeEvent) => {
                    clearInTripRequest();
                    setInTripKind(changeEvent.target.value as InTripTriggerKind);
                  }}
                >
                  {IN_TRIP_TRIGGER_KINDS.map((kind) => (
                    <option key={kind} value={kind}>
                      {formatTravelerToken(kind, kind)}
                    </option>
                  ))}
                </select>
              </label>
              <label htmlFor="in-trip-severity">
                Severity
                <select
                  id="in-trip-severity"
                  name="severity"
                  value={inTripSeverity}
                  disabled={inTripBusy}
                  onChange={(changeEvent) => {
                    clearInTripRequest();
                    setInTripSeverity(changeEvent.target.value as InTripTriggerSeverity);
                  }}
                >
                  {IN_TRIP_TRIGGER_SEVERITIES.map((severity) => (
                    <option key={severity} value={severity}>
                      {formatTravelerToken(severity, severity)}
                    </option>
                  ))}
                </select>
              </label>
              <label htmlFor="in-trip-scope">
                Scope
                <select
                  id="in-trip-scope"
                  name="change_scope"
                  value={inTripScope}
                  disabled={inTripBusy}
                  onChange={(changeEvent) => {
                    clearInTripRequest();
                    setInTripScope(changeEvent.target.value as InTripChangeScope);
                  }}
                >
                  {IN_TRIP_CHANGE_SCOPES.map((scope) => (
                    <option key={scope} value={scope}>
                      {formatTravelerToken(scope, scope)}
                    </option>
                  ))}
                </select>
              </label>
              <button type="submit" disabled={inTripBusy} data-testid="in-trip-event-submit">
                {inTripBusy ? "Reporting…" : "Report disruption"}
              </button>
            </form>
          </section>
        ) : null}

        <details className="workspace-plan-disclosure">
          <summary>Planning details</summary>
        <PlanningLedgerPanel ledger={currentWorkspace.planning_ledger} />
        <section className={STATUS_CARD_CLASS}>
          <p className="status-label">Things to consider</p>
          <h2>
            {workspace.inventory_summary.bundle_count > 0
              ? "Places and options to review"
              : "Options need more trip detail"}
          </h2>
          <p>
            {workspace.inventory_summary.bundle_count > 0
              ? "Grouped lodging, transport, and activity ideas are ready to inspect."
              : "Add dates, trip length, or route direction so the planner can group useful options."}
          </p>
          <p className="muted-copy">{workspace.inventory_summary.notes[0]}</p>
          {workspace.inventory_summary.bundle_count === 0 ? (
            <p className="muted-copy">
              {workspace.inventory_summary.runtime_state.status === "partial"
                ? "The planner needs a little more trip detail before it can group options."
                : "No option groups have been created for this trip yet."}
            </p>
          ) : (
            <div className="scenario-stack">
              {workspace.inventory_summary.bundles.map((bundle) => (
                <article key={bundle.bundle_id} className="scenario-card">
                  <p className="scenario-kicker">{formatTravelerToken(bundle.bundle_context)}</p>
                  <h3>{bundle.title}</h3>
                  <p>{bundle.summary}</p>
                  <p className="muted-copy">
                    {bundle.destination_names.join(" to ")} · {bundle.option_count} option
                    {bundle.option_count === 1 ? "" : "s"}
                  </p>
                </article>
              ))}
            </div>
          )}
        </section>

        {/* The editorial/commercial "source mix" slider was removed (issue 1844): it was
            not saved, and it tuned a daily-activity menu no traveller sees. */}

        <section className={STATUS_CARD_CLASS}>
          <p className="status-label">Saved ideas</p>
          <h2>{currentWorkspace.scenario_search.title}</h2>
          <div className="scenario-stack">
            {currentWorkspace.saved_scenarios.map((savedScenario) => {
              const activeVersion = savedScenario.versions.find(
                (version) => version.version_id === savedScenario.current_version_id
              );
              const isActive =
                savedScenario.saved_scenario_id ===
                currentWorkspace.session.current_saved_scenario_id;
              const pendingRevisionNote = isPendingInTripRevision(
                savedScenario,
                activeVersion,
                eligibleScenarioIds
              )
                ? "Pending replan — no revised itinerary is ready to use yet."
                : null;
              const useBusy = activeSavedScenarioBusyId === savedScenario.saved_scenario_id;
              const useDisabled = activeSavedScenarioBusyId !== null;

              return (
                <ScenarioSummaryCard
                  key={savedScenario.saved_scenario_id}
                  savedScenario={savedScenario}
                  activeVersion={activeVersion}
                  isActive={isActive}
                  pendingRevisionNote={pendingRevisionNote}
                  useBusy={useBusy}
                  useDisabled={useDisabled}
                  useError={
                    useBusy || isActive
                      ? null
                      : activeSavedScenarioError?.savedScenarioId ===
                          savedScenario.saved_scenario_id
                        ? activeSavedScenarioError.message
                        : null
                  }
                  onUse={() => {
                    void handleUseSavedScenario(savedScenario.saved_scenario_id);
                  }}
                />
              );
            })}
            {currentWorkspace.saved_scenarios.length === 0 ? (
              <p className="muted-copy">
                No saved route ideas exist yet. Ask the planner to compare routes or save a
                promising direction.
              </p>
            ) : null}
          </div>
        </section>
        </details>
      </div>

      <details className="workspace-plan-disclosure">
        <summary>More planning context</summary>
      <div className="workspace-grid">
        <section className={STATUS_CARD_CLASS}>
          <p className="status-label">Planning settings</p>
          <h2>Current collaboration style</h2>
          <dl className="workspace-meta">
            <div>
              <dt>Interaction</dt>
              <dd>{formatTravelerToken(currentWorkspace.session.interaction_state.interaction_style)}</dd>
            </div>
            <div>
              <dt>Initiative</dt>
              <dd>{formatTravelerToken(currentWorkspace.session.interaction_state.initiative_level)}</dd>
            </div>
            <div>
              <dt>Checkpointing</dt>
              <dd>{formatTravelerToken(currentWorkspace.session.interaction_state.checkpoint_frequency)}</dd>
            </div>
          </dl>
          <div className="decision-stack">
            {currentWorkspace.session.pending_decisions.length === 0 ? (
              <p className="muted-copy">No blocking decisions are waiting for you right now.</p>
            ) : (
              currentWorkspace.session.pending_decisions.map((decision) => (
                <article key={decision.decision_id} className="decision-card">
                  <h3>{decision.title}</h3>
                  <p>{decision.prompt}</p>
                </article>
              ))
            )}
          </div>
        </section>

        <section className={STATUS_CARD_CLASS}>
          <p className="status-label">Saved comparison</p>
          <h2>{currentWorkspace.scenario_comparison?.summary ?? "No comparison saved yet"}</h2>
          {currentWorkspace.scenario_comparison ? (
            <>
              <p>Outcome: {currentWorkspace.scenario_comparison.outcome}</p>
              <ul className="focus-area-list">
                {currentWorkspace.scenario_comparison.focus_areas.map((focusArea) => (
                  <li key={focusArea}>{focusArea.replace(/_/g, " ")}</li>
                ))}
              </ul>
            </>
          ) : (
            <p className="muted-copy">Saved route tradeoff comparisons will appear here.</p>
          )}
        </section>

        <section className={STATUS_CARD_CLASS}>
          <p className="status-label">Planning notes</p>
          <h2>
            {currentWorkspace.planner_memory.artifacts.length > 0
              ? "Planner notes to keep"
              : "No planner notes have been saved yet"}
          </h2>
          {currentWorkspace.planner_memory.artifacts.length === 0 ? (
            <p className="muted-copy">
              Important summaries and remembered decisions will appear here after the first planner
              conversation.
            </p>
          ) : (
            <div className="decision-stack">
              {currentWorkspace.planner_memory.artifacts.slice(0, 3).map((artifact) => (
                <article key={artifact.memory_artifact_id} className="decision-card">
                  <h3>{artifact.title}</h3>
                  <p>{artifact.summary}</p>
                  <p className="muted-copy">{artifact.detail}</p>
                </article>
              ))}
            </div>
          )}
        </section>

        <section className={STATUS_CARD_CLASS}>
          <p className="status-label">Recent activity</p>
          <h2>Latest trip planning actions</h2>
          <div className="decision-stack">
            {currentWorkspace.activity_log.length === 0 ? (
              <p className="muted-copy">Planner actions will appear here after the first decision or feedback event.</p>
            ) : (
              currentWorkspace.activity_log
                .slice(0, showAllActivity ? undefined : 2)
                .map((entry) => (
                <article key={entry.activity_event_id} className="decision-card">
                  <h3>{entry.event_kind.replace(/_/g, " ")}</h3>
                  <p>{entry.summary}</p>
                </article>
                ))
            )}
          </div>
          {currentWorkspace.activity_log.length > 2 ? (
            <button
              type="button"
              className="secondary-button"
              aria-expanded={showAllActivity}
              onClick={() => setShowAllActivity((current) => !current)}
            >
              {showAllActivity ? "Show recent activity" : "View all activity"}
            </button>
          ) : null}
        </section>
      </div>
      </details>
        </PlanPanel>
      ) : null}

      {activeTab === "compare" ? (
        <ComparePanel labelledBy={workspaceTabButtonId("compare")}>
          <div className="workspace-grid">
            {/* Train and flight sources share one full-width row above the route cards; as
                two loose grid items they were squeezed into narrow columns beside them. */}
            <div className="compare-sources" data-testid="compare-sources">
              {currentWorkspace.inventory_summary.rail_lookup ? (
                // What the train timetable said about this journey, including "no timetable on
                // this server", which must not read as "no trains".
                <p className="field-hint" role="note" data-testid="rail-lookup-note">
                  Trains: {currentWorkspace.inventory_summary.rail_lookup.summary}
                  {currentWorkspace.inventory_summary.rail_lookup.status === "found"
                    ? " Fares are not in the timetable; enter one on the Budget tab if you hold it."
                    : ""}
                </p>
              ) : null}
              {/* Runs only when asked: a provider search takes 10-25 s. In Duffel test mode it
                  reports what came back and never shows a fare (provider plan §5). */}
              <div className="flight-search" data-testid="flight-search">
                <button type="button" onClick={handleFlightSearch} disabled={flightSearchBusy}>
                  {flightSearchBusy ? "Searching flights…" : "Search flights"}
                </button>
                {flightSearch ? (
                  <p className="field-hint" role="status" data-testid="flight-search-result">
                    Flights: {flightSearch.summary}
                  </p>
                ) : null}
                {flightSearchError ? (
                  <p className="planner-inline-error">{flightSearchError}</p>
                ) : null}
              </div>
            </div>
            <RouteTradeoffsPanel
              compactLayout={isCompactLayout}
              showPolicyPosture={panelVisibility.showPolicyPosture}
              scenarios={routeTradeoffCards}
              emptyMessage={
                allRoutesRejected
                  ? "All measured routes have been rejected."
                  : currentWorkspace.runtime_state.status === "partial"
                  ? "Add a little more trip detail before route comparison can start."
                  : // Say what stopped it, e.g. a destination the planner could not locate.
                    (currentWorkspace.runtime_state.status === "empty" &&
                      currentWorkspace.runtime_state.summary) ||
                    "No route has been measured for this trip, so there is nothing to compare."
              }
            />

            {/* Open the detail view for multiple routes or when the traveler needs to reopen one. */}
            {routeComparison.scenarios.length > 0 ? (
              <details
                className="compare-detail-disclosure"
                data-testid="compare-detail-disclosure"
                open={allRoutesRejected || routeComparison.scenarios.length > 1}
              >
                <summary>
                  {allRoutesRejected ? "Rejected route history" : "Compare in detail, and keep or reject a route"}
                </summary>
                <ScenarioComparison
                  comparison={routeComparison}
                  savedScenarios={currentWorkspace.saved_scenarios}
                  selectedScenarioId={selectedScenarioId}
                  onSelectScenario={handleScenarioSelection}
                  onReopenRoute={(optionId) => void handleRouteOptionAction(optionId, "reopen")}
                  reopenDisabled={Boolean(routeOptionBusyLabel)}
                />

                <RouteOptionWorkbench
                  comparison={routeComparison}
                  selectedScenarioId={selectedScenarioId}
                  busyLabel={routeOptionBusyLabel}
                  successMessage={routeOptionSuccess}
                  errorMessage={routeOptionError}
                  onSelectScenario={handleScenarioSelection}
                  onViewRoute={handleViewRoute}
                  onRouteOptionAction={handleRouteOptionAction}
                />
              </details>
            ) : null}

            <TripComparison
              currentTrip={currentWorkspace.trip_record.trip}
              trips={trips}
              selectedTripId={selectedTripComparisonId}
              onSelectTrip={setSelectedTripComparisonId}
            />
          </div>
        </ComparePanel>
      ) : null}
      {activeTab === "map" ? (
        <MapPanel labelledBy={workspaceTabButtonId("map")}>
          <div className="workspace-grid">
            <TripMap
              comparison={routeComparison}
              scenarioComparisonSummary={currentWorkspace.scenario_comparison?.summary}
              scenarioFocusAreas={currentWorkspace.scenario_comparison?.focus_areas ?? []}
              activeScenarioId={selectedScenarioId}
              onSelectScenario={handleScenarioSelection}
              bundles={currentWorkspace.inventory_summary.bundles}
              feasibilitySummary={currentWorkspace.feasibility_summary}
              tripPrimaryRegions={trip.trip_frame.primary_regions}
              tripMode={trip.mode}
              policyPosture={panelVisibility.showPolicyPosture ? scenarioPolicyPosture : null}
              planningLedger={currentWorkspace.planning_ledger}
              activeScope={selectedMapScope}
              selectedSegmentId={selectedRouteSegment?.id ?? null}
              onScopeChange={setSelectedMapScope}
              onSelectSegment={setSelectedSegmentId}
              compactLayout={isCompactLayout}
              suppressFallbackRoute={activeScenario.isPendingRevision}
            />

            <section className={STATUS_CARD_CLASS}>
              <p className="status-label">Day plan</p>
              {timelineStops.length === 0 ||
              (selectedRuntimeScenario === null && activeScenario.scenario === null) ? (
                <>
                  <h2>Day plan is not ready yet</h2>
                  <p>
                    Choose or build a route idea before reviewing day-by-day pacing.
                  </p>
                  <p className="muted-copy">
                    Ask the planner to compare routes or draft a first sequence of stops.
                  </p>
                </>
              ) : (
                <>
                  <h2>{isCompactLayout ? "Compact day-by-day review" : "Trip rhythm and day sequence"}</h2>
                  <p>
                    {selectedRuntimeScenario?.summary ??
                      activeScenario.scenario?.scenario_summary.headline}
                  </p>
                  <div className="timeline-summary-grid" aria-label="Timeline summary">
                    <article className="timeline-summary-card">
                      <p className="scenario-kicker">Duration</p>
                      <h3>
                        {trip.trip_frame.duration_days == null
                          ? "Trip length pending"
                          : `${trip.trip_frame.duration_days} days planned`}
                      </h3>
                      <p>Dates: {formatDateRange(trip.trip_frame.start_date, trip.trip_frame.end_date)}</p>
                    </article>
                    <article className="timeline-summary-card">
                      <p className="scenario-kicker">Route shape</p>
                      <h3>{timelineStops.length} review checkpoints</h3>
                      <p>
                        {selectedRuntimeScenario?.route_summary ??
                          activeScenario.scenario?.scenario_summary.route_sequence.join(" -> ")}
                      </p>
                    </article>
                    <article className="timeline-summary-card">
                      <p className="scenario-kicker">Segment focus</p>
                      <h3>
                        {selectedRouteSegment
                          ? `${selectedRouteSegment.fromLabel} to ${selectedRouteSegment.toLabel}`
                          : "No segment selected"}
                      </h3>
                      <p>
                        {selectedRouteSegment?.durationMinutes != null
                          ? `${selectedRouteSegment.durationMinutes} minutes in the selected route option.`
                          : "Segment timing will appear when route geometry is available."}
                      </p>
                    </article>
                    <article className="timeline-summary-card">
                      <p className="scenario-kicker">Pacing</p>
                      <h3>
                        {selectedRuntimeScenario == null
                          ? "Planner score pending"
                          : `${formatScenarioScore(selectedRuntimeScenario.metrics.score)} planner score`}
                      </h3>
                      <p>
                        {panelVisibility.showPolicyPosture
                          ? `${scenarioPolicyPosture} approval posture for the current workspace.`
                          : "Pacing and route burden stay visible without approval details."}
                      </p>
                    </article>
                    <article className="timeline-summary-card">
                      <p className="scenario-kicker">Options</p>
                      <h3>
                        {selectedRuntimeScenario == null
                          ? "Option count pending"
                          : `${selectedRuntimeScenario.option_count} mapped options`}
                      </h3>
                      <p>
                        {selectedRuntimeScenario?.comparison_note ??
                          "Details update as route ideas become clearer."}
                      </p>
                    </article>
                  </div>
                  {selectedTimelineNotes.length > 0 ? (
                    <div className="timeline-focus-notes" aria-label="Timeline linked planning notes">
                      {selectedTimelineNotes.map((note) => (
                        <span key={note}>{note}</span>
                      ))}
                    </div>
                  ) : null}
                  {timelineDepartureOrigin ? (
                    <p className="muted-copy" data-testid="timeline-departure-origin">
                      Departure from {timelineDepartureOrigin}
                    </p>
                  ) : null}
                  <ol className="timeline-list" aria-label="Trip timeline sequence">
                    {(() => {
                      const stopIdCounts = new Map<string, number>();
                      for (const item of timelineStops) {
                        stopIdCounts.set(item.stopId, (stopIdCounts.get(item.stopId) ?? 0) + 1);
                      }
                      const duplicateStopIds = new Set(
                        Array.from(stopIdCounts.entries())
                          .filter(([, count]) => count > 1)
                          .map(([id]) => id)
                      );
                      return timelineStops.map((stop) => {
                      const isSegmentFocus = isTimelineStopFocused(
                        stop,
                        selectedRouteSegment,
                        duplicateStopIds
                      );
                      return (
                      <li
                        key={stop.key}
                        data-stop-id={stop.stopId}
                        className={`timeline-stop${isSegmentFocus ? " timeline-stop-focused" : ""}`}
                      >
                        <div className="timeline-dayband">
                          <span>Day {stop.startDay}</span>
                          <span>Day {stop.endDay}</span>
                        </div>
                        <div>
                          <h3>{stop.label}</h3>
                          <p>
                            Days {stop.startDay}-{stop.endDay} keep this stop visible in the selected
                            route review path.
                          </p>
                          {isSegmentFocus ? (
                            <p className="muted-copy">
                              Highlighted for the selected segment-level review.
                            </p>
                          ) : null}
                        </div>
                      </li>
                      );
                      });
                    })()}
                  </ol>
                </>
              )}
            </section>
          </div>
        </MapPanel>
      ) : null}
      {activeTab === "budget" ? (
        <BudgetPanel labelledBy={workspaceTabButtonId("budget")}>
          <TripPricesPanel
            prices={tripPrices}
            busy={tripPricesBusy}
            errorMessage={tripPricesError}
            fareSearchUrl={googleFlightsSearchUrl(trip.trip_frame)}
            onSave={handleTripPriceSave}
          />
          {panelVisibility.showBudgetPanel ? (
            // One money panel leads: the prices the packet uses. The optional budget tracker
            // sits behind a disclosure so the two are not read as rival totals (issue 1843).
            <details
              className="budget-tracking-disclosure"
              data-testid="budget-tracking-disclosure"
              open={
                currentWorkspace.budget_state.summary.has_budget_plan ||
                currentWorkspace.budget_state.summary.spend_event_count > 0
              }
            >
              <summary>Track your own budget and actual spend (optional)</summary>
              <WorkspaceBudgetPanel
                budgetState={currentWorkspace.budget_state}
                tripMode={trip.mode}
                busyLabel={budgetBusyLabel}
                errorMessage={budgetError}
                onSaveBudget={handleBudgetSave}
                onRecordSpend={handleSpendRecord}
              />
            </details>
          ) : (
            <section className={STATUS_CARD_CLASS}>
              <p className="status-label">Budget</p>
              <h2>Budget details are not visible for this workspace</h2>
              <p className="muted-copy">Budget planning appears when the workspace has budget state to review.</p>
            </section>
          )}
        </BudgetPanel>
      ) : null}
      {activeTab === "notebook" ? (
        <NotebookPanel labelledBy={workspaceTabButtonId("notebook")}>
          <div className="workspace-grid">
            {currentWorkspace.planning_notebook ? (
              <PlanningNotebookPanel
                notebookState={currentWorkspace.planning_notebook}
                busyLabel={notebookBusyLabel}
                successMessage={notebookSuccess}
                errorMessage={notebookError}
                onCreateItem={handleNotebookCreate}
                onCompleteItem={handleNotebookComplete}
                onReopenItem={handleNotebookReopen}
                onDeleteItem={handleNotebookDelete}
                onSetFocus={handleNotebookSetFocus}
              />
            ) : null}

            <section className={STATUS_CARD_CLASS}>
              <p className="status-label">Planning notes</p>
              <h2>
                {currentWorkspace.planner_memory.artifacts.length > 0
                  ? "Planner notes to keep"
                  : "No planner notes have been saved yet"}
              </h2>
              {currentWorkspace.planner_memory.artifacts.length === 0 ? (
                <p className="muted-copy">
                  Important summaries and remembered decisions will appear here after the first planner
                  conversation.
                </p>
              ) : (
                <div className="decision-stack">
                  {currentWorkspace.planner_memory.artifacts.slice(0, 3).map((artifact) => (
                    <article key={artifact.memory_artifact_id} className="decision-card">
                      <h3>{artifact.title}</h3>
                      <p>{artifact.summary}</p>
                      <p className="muted-copy">{artifact.detail}</p>
                    </article>
                  ))}
                </div>
              )}
            </section>
          </div>
        </NotebookPanel>
      ) : null}
      {activeTab === "policy" ? (
        <PolicyTabPanel labelledBy={workspaceTabButtonId("policy")}>
          <WorkspacePolicyPanel
            grid
            view={policyPanelView}
            busy={Boolean(proposalBusyLabel)}
            statusMessage={proposalStatusMessage ?? proposalBusyLabel ?? proposalError}
            lifecycleContent={
              panelVisibility.showApprovalReadinessPanel && currentWorkspace.proposal_state != null ? (
                <>
                  <p className="status-label">Approval packet</p>
                  <h2 data-testid="proposal-lifecycle">
                    {proposalLifecycle?.title ?? "Proposal lifecycle in progress"}
                  </h2>
                  <div aria-live="polite" role="status">
                    {proposalBusyLabel ? <p className="muted-copy">{proposalBusyLabel}</p> : null}
                    {proposalError ? <p className="planner-inline-error">{proposalError}</p> : null}
                    {proposalStatusMessage ? <p className="muted-copy">{proposalStatusMessage}</p> : null}
                  </div>
                  <dl className="workspace-meta">
                    <div>
                      <dt>Approval readiness</dt>
                      <dd>
                        {policyBlocked
                          ? "Blocked by policy"
                          : currentWorkspace.view_model?.policy_presentation.approval_status_label ??
                            proposalLifecycle?.readinessLabel ??
                            "Waiting for policy review"}
                      </dd>
                    </div>
                    <div>
                      <dt>Request status</dt>
                      <dd>
                        {policyPassed
                          ? "Reviewed — policy passed"
                          : describeSubmissionOutcome(currentWorkspace.proposal_state.summary)}
                      </dd>
                    </div>
                    <div>
                      <dt>Next step</dt>
                      <dd>
                        {policyBlocked
                          ? "Resolve the policy items listed, then submit again"
                          : currentWorkspace.view_model?.policy_presentation.next_step_label ??
                            formatFollowUpStatus(
                              renderableProposalFollowUp?.status ??
                                currentWorkspace.proposal_state.summary.follow_up_status
                            )}
                      </dd>
                    </div>
                  </dl>
                  <p>{proposalLifecycle?.summary ?? "Submission stored for later review."}</p>
                  <button
                    type="button"
                    className="secondary-button"
                    aria-label="Open approval packet from Policy tab"
                    disabled={!hasSavedVerdict}
                    onClick={() => setShowApprovalPacket(true)}
                  >
                    Print / Export approval packet
                  </button>
                  {proposalNeedsRecheck || isPolicyStateExpired(currentWorkspace.policy_state) ? (
                    <button
                      type="button"
                      className="primary-button"
                      disabled={Boolean(proposalBusyLabel)}
                      onClick={handlePrepareApprovalPacket}
                    >
                      Submit for approval
                    </button>
                  ) : null}
                  <PortalTravelerAnswersForm
                    prepared={Boolean(currentWorkspace.proposal_state.portal_handoff?.receipt_status)}
                    disabled={!hasSavedVerdict || proposalNeedsRecheck || Boolean(proposalBusyLabel)}
                    onSubmit={(answers) => void handlePortalHandoff(answers)}
                  />
                  <p className="muted-copy">
                    Continue in Travel-Plan-Permission to complete the request. Preparing this
                    handoff does not submit it.
                  </p>
                  {currentWorkspace.proposal_state.portal_handoff?.receipt_status === "current" &&
                    currentWorkspace.proposal_state.portal_handoff.manager_submission_status === "unknown" ? (
                    <button type="button" className="primary-button" disabled={Boolean(proposalBusyLabel)}
                      onClick={() => void handlePortalReceiptRefresh(true)}>
                      Submit reviewed request
                    </button>
                  ) : null}
                  <PortalHandoffStatus
                    handoff={currentWorkspace.proposal_state.portal_handoff}
                    busy={Boolean(proposalBusyLabel)}
                    onRefresh={() => void handlePortalReceiptRefresh()}
                  />
                  {!hasSavedVerdict ? (
                    <p className="muted-copy">A saved policy verdict is required before an approval packet can be printed.</p>
                  ) : null}
                  {shouldShowProposalRefresh(
                    currentWorkspace.proposal_state,
                    renderableProposalFollowUp
                  ) || proposalLifecycle?.state === "failed" ? (
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={Boolean(proposalBusyLabel)}
                      onClick={handleProposalRefresh}
                    >
                      {proposalLifecycle?.state === "failed"
                        ? "Retry policy check"
                        : "Refresh live status"}
                    </button>
                  ) : null}
                </>
              ) : null
            }
            approvalDetailsContent={
              panelVisibility.showProposalPanel ? (
                <>
                <p className="status-label">Approval details</p>
                <h2>Options and readiness signals</h2>
                {currentWorkspace.proposal_state == null ? (
                  <p className="muted-copy">Approval-packet details will render here once the packet is saved.</p>
                ) : (
                  <div className="decision-stack">
                    {renderableProposalFollowUp ? (
                      <article className="decision-card">
                        <h3>{renderableProposalFollowUp.recommended_label ?? renderableProposalFollowUp.title}</h3>
                        <p>{renderableProposalFollowUp.summary}</p>
                        {renderableProposalFollowUp.guidance?.length ? (
                          <p className="muted-copy">{renderableProposalFollowUp.guidance[0]}</p>
                        ) : null}
                        {renderableProposalFollowUp.selected_alternative?.summary ? (
                          <p className="muted-copy">
                            Selected alternative: {renderableProposalFollowUp.selected_alternative.summary}
                          </p>
                        ) : null}
                        {renderableProposalFollowUp.requested_exception?.reason ? (
                          <p className="muted-copy">
                            Exception rationale: {renderableProposalFollowUp.requested_exception.reason}
                          </p>
                        ) : null}
                        {renderableProposalFollowUp.reoptimization_plan ? (
                          <div className="reoptimization-plan" data-testid="reoptimization-plan">
                            <p>
                              <strong>Target plan:</strong>{" "}
                              {renderableProposalFollowUp.reoptimization_plan.target_title}
                            </p>
                            <p className="muted-copy">
                              Action: {renderableProposalFollowUp.reoptimization_plan.reaction_kind}
                            </p>
                            {(renderableProposalFollowUp.reoptimization_plan.candidate_categories ?? [])
                              .length > 0 ? (
                              <p className="muted-copy">
                                Affected categories:{" "}
                                {(
                                  renderableProposalFollowUp.reoptimization_plan
                                    .candidate_categories ?? []
                                ).join(", ")}
                              </p>
                            ) : null}
                          </div>
                        ) : renderableProposalFollowUp.recommended_action === "materialize_scenario" ? (
                          <p className="muted-copy" data-testid="reoptimization-no-lineage-disposition">
                            Disposition: {renderableProposalFollowUp.title} (materialize_scenario)
                          </p>
                        ) : null}
                        {renderableProposalFollowUp.recommended_action === "reoptimize" ? (
                          <button
                            type="button"
                            className="primary-button"
                            disabled={Boolean(proposalBusyLabel) || tripPricesBusy}
                            onClick={() => void handleProposalReoptimize()}
                          >
                            Reoptimize
                          </button>
                        ) : null}
                      </article>
                    ) : null}
                    {proposalLifecycle?.state === "running" || proposalLifecycle?.state === "deferred" ? (
                      <article className="decision-card">
                        <h3>Keep the workspace open for remote results</h3>
                        <p>
                          Reloading the workspace preserves the latest stored execution state, so you can safely return
                          after the remote policy service posts a new verdict.
                        </p>
                      </article>
                    ) : proposalLifecycle?.state === "failed" ? (
                      <article className="decision-card">
                        <h3>Review the live transport failure</h3>
                        <p>
                          Validate the remote TPP configuration and retry posture before asking travelers to treat this
                          workspace as approval-ready.
                        </p>
                      </article>
                    ) : null}
                    {(renderableProposalFollowUp?.guidance ?? []).map((guidance) => (
                      <article key={guidance} className="decision-card">
                        <h3>Guidance</h3>
                        <p>{guidance}</p>
                      </article>
                    ))}
                    {(renderableProposalFollowUp?.alternatives ?? []).map((alternative) => (
                      <article
                        key={`${alternative.category}-${alternative.summary}`}
                        className="decision-card"
                      >
                        <h3>{alternative.summary}</h3>
                        <p>{alternative.rationale}</p>
                      </article>
                    ))}
                  </div>
                )}
                </>
              ) : null
            }
          />
          {showApprovalPacket && currentWorkspace.proposal_state ? (
            <ApprovalPacket
              workspace={currentWorkspace}
              prices={tripPrices}
              requesterName={requesterName}
              onPrint={() => window.print()}
            />
          ) : null}
        </PolicyTabPanel>
      ) : null}
    </section>
  );
}
