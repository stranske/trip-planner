import { useEffect, useRef, useState } from "react";

import type { PlannerPanelState } from "../../../../bundle/planner/orchestration-contracts";

type PlannerSidePanelController = {
  replaceState: (nextData: PlannerPanelState) => void;
  destroy: () => void;
};

type PlannerDecisionAnswerEvent = CustomEvent<{
  trip_id: string;
  decision_id: string;
  choice: string;
}>;

type PlannerResponseEvent = CustomEvent<{
  action_type?: string;
  option_id: string;
  decision_id: string | null;
  presentation_id?: string | null;
}>;

const plannerStylesheetHref = new URL("../../../../bundle/style.css", import.meta.url).href;

function attachPresentationId(
  state: PlannerPanelState,
  presentationId: string | null
): PlannerPanelState {
  if (!presentationId) {
    return state;
  }
  return {
    ...state,
    option_set: {
      ...state.option_set,
      presentation_id: presentationId,
    },
  };
}

export function PlannerSidePanelSurface({
  state,
  presentationId = null,
  onRenderedPresentationChange,
  onDecisionAnswer,
  onOptionFeedback,
}: {
  state: PlannerPanelState;
  presentationId?: string | null;
  onRenderedPresentationChange?: (presentationId: string | null) => void;
  onDecisionAnswer: (decisionId: string, choice: string) => void;
  onOptionFeedback: (
    optionId: string,
    actionType: string,
    decisionId: string | null,
    presentationId: string | null
  ) => void;
}) {
  const mountRef = useRef<HTMLDivElement | null>(null);
  const controllerRef = useRef<PlannerSidePanelController | null>(null);
  const latestStateRef = useRef(state);
  const latestPresentationIdRef = useRef<string | null>(presentationId);
  const renderedPresentationIdRef = useRef<string | null>(null);
  const onRenderedPresentationChangeRef = useRef(onRenderedPresentationChange);
  onRenderedPresentationChangeRef.current = onRenderedPresentationChange;
  const [plannerMountNode, setPlannerMountNode] = useState<HTMLDivElement | null>(null);

  useEffect(() => {
    let isCancelled = false;

    async function mountPlannerPanel() {
      const host = mountRef.current;
      if (!host) {
        return;
      }

      const shadowRoot = host.shadowRoot ?? host.attachShadow({ mode: "open" });
      shadowRoot.replaceChildren();

      const stylesheet = document.createElement("link");
      stylesheet.rel = "stylesheet";
      stylesheet.href = plannerStylesheetHref;

      const plannerMount = document.createElement("div");
      shadowRoot.append(stylesheet, plannerMount);
      setPlannerMountNode(plannerMount);

      // @ts-expect-error The planner bundle ships as plain JS outside the frontend package.
      const plannerModule = await import("../../../../bundle/planner/side-panel.js");

      if (isCancelled || !mountRef.current) {
        return;
      }

      const initialPresentationId = latestPresentationIdRef.current;
      controllerRef.current = plannerModule.renderPlannerSidePanel(
        plannerMount,
        attachPresentationId(latestStateRef.current, initialPresentationId)
      );
      renderedPresentationIdRef.current = initialPresentationId;
      onRenderedPresentationChangeRef.current?.(initialPresentationId);
    }

    void mountPlannerPanel();

    return () => {
      isCancelled = true;
      controllerRef.current?.destroy();
      controllerRef.current = null;
      renderedPresentationIdRef.current = null;
      onRenderedPresentationChangeRef.current?.(null);
      setPlannerMountNode(null);
      mountRef.current?.shadowRoot?.replaceChildren();
    };
  }, []);

  useEffect(() => {
    latestStateRef.current = state;
    latestPresentationIdRef.current = presentationId;
    if (controllerRef.current) {
      controllerRef.current.replaceState(attachPresentationId(state, presentationId));
      renderedPresentationIdRef.current = presentationId;
      onRenderedPresentationChangeRef.current?.(presentationId);
    }
  }, [state, presentationId]);

  useEffect(() => {
    const mountNode = plannerMountNode;
    if (!mountNode) {
      return;
    }

    function handleDecisionAnswer(event: Event) {
      const detail = (event as PlannerDecisionAnswerEvent).detail;
      onDecisionAnswer(detail.decision_id, detail.choice);
    }

    function handlePlannerResponse(event: Event) {
      const detail = (event as PlannerResponseEvent).detail;
      const eventPresentationId =
        typeof detail.presentation_id === "string" && detail.presentation_id.trim()
          ? detail.presentation_id.trim()
          : renderedPresentationIdRef.current;
      onOptionFeedback(
        detail.option_id,
        detail.action_type ?? "accept",
        detail.decision_id ?? null,
        eventPresentationId
      );
    }

    mountNode.addEventListener("planner-decision-answer", handleDecisionAnswer as EventListener);
    mountNode.addEventListener("planner-response-accept", handlePlannerResponse as EventListener);
    mountNode.addEventListener("planner-response-reject", handlePlannerResponse as EventListener);
    mountNode.addEventListener("planner-response-revise", handlePlannerResponse as EventListener);
    mountNode.addEventListener(
      "planner-response-save-as-fallback",
      handlePlannerResponse as EventListener
    );
    mountNode.addEventListener(
      "planner-response-do-more-before-asking-again",
      handlePlannerResponse as EventListener
    );

    return () => {
      mountNode.removeEventListener(
        "planner-decision-answer",
        handleDecisionAnswer as EventListener
      );
      mountNode.removeEventListener("planner-response-accept", handlePlannerResponse as EventListener);
      mountNode.removeEventListener("planner-response-reject", handlePlannerResponse as EventListener);
      mountNode.removeEventListener("planner-response-revise", handlePlannerResponse as EventListener);
      mountNode.removeEventListener(
        "planner-response-save-as-fallback",
        handlePlannerResponse as EventListener
      );
      mountNode.removeEventListener(
        "planner-response-do-more-before-asking-again",
        handlePlannerResponse as EventListener
      );
    };
  }, [onDecisionAnswer, onOptionFeedback, plannerMountNode]);

  return <div ref={mountRef} className="planner-panel-host" />;
}
