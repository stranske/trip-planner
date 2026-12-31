import type { TripPricesState, WorkspaceData } from "../../api/workspace";
import { formatMoney } from "../../lib/money";
import { formatCalendarDate, formatInstantDate } from "../../lib/dates";
import { explainPolicyCode } from "../../lib/policyCodes";

/**
 * The document a traveller hands to the person who approves their trip.
 *
 * Every line on it must be something the product can stand behind. Observed 2026-09-22 in a
 * printed packet: "Budget cap: $0 … $1,238 above the budget cap" when no cap had been set, a
 * "Compliance score 15%" that the policy service never produced, the cost attributed to the
 * policy engine, no traveller name, and "Policy verdict: Not evaluated" after a reload for a
 * trip that had been reviewed. So this renders only what a source said, and says plainly when
 * something is absent.
 */

type ApprovalPacketProps = {
  workspace: WorkspaceData;
  onPrint: () => void;
  /** Prices the traveller entered, with who entered them. */
  prices?: TripPricesState | null;
  /** The signed-in traveller making the request. */
  requesterName?: string | null;
  /** Injected for tests; the date the packet is prepared. */
  preparedOn?: Date;
};

type PolicyResult = {
  label: string;
  reasons: Array<{ code: string; text: string; whatToDo: string | null }>;
};

function evaluatedPolicyTripLimit(
  proposal: NonNullable<WorkspaceData["proposal_state"]>
): { amount: number; ruleId: string } | null {
  const explicit =
    proposal.policy_recheck?.evaluated_policy_trip_limit ??
    proposal.summary.evaluated_policy_trip_limit;
  if (
    explicit != null &&
    typeof explicit.amount === "number" &&
    Number.isFinite(explicit.amount) &&
    explicit.amount > 0
  ) {
    return {
      amount: explicit.amount,
      ruleId: typeof explicit.rule_id === "string" && explicit.rule_id ? explicit.rule_id : "policy limit",
    };
  }
  const budgetRules = proposal.proposal?.policy_context?.rules?.budget_rules;
  if (budgetRules == null || typeof budgetRules !== "object") {
    return null;
  }
  const amount = budgetRules.max_trip_total_usd;
  if (typeof amount !== "number" || !Number.isFinite(amount) || amount <= 0) {
    return null;
  }
  return {
    amount,
    ruleId: typeof budgetRules.rule_id === "string" && budgetRules.rule_id ? budgetRules.rule_id : "policy limit",
  };
}

function isPolicyExpiredOrInvalidated(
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
  if (
    freshness?.status === "stale" ||
    freshness?.status === "invalidated" ||
    Boolean(freshness?.invalidated_at)
  ) {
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

function policyContextDiffers(
  policyState: WorkspaceData["policy_state"] | null | undefined,
  proposal: NonNullable<WorkspaceData["proposal_state"]>
): boolean {
  const evaluatedContext = proposal.proposal?.policy_context;
  if (policyState == null || evaluatedContext == null) {
    return false;
  }
  if (
    typeof evaluatedContext.organization_id === "string" &&
    evaluatedContext.organization_id &&
    typeof policyState.organization_id === "string" &&
    policyState.organization_id &&
    evaluatedContext.organization_id !== policyState.organization_id
  ) {
    return true;
  }
  const currentPolicyId =
    typeof policyState.constraint_set?.policy_id === "string"
      ? policyState.constraint_set.policy_id
      : null;
  if (
    typeof evaluatedContext.policy_id === "string" &&
    evaluatedContext.policy_id &&
    currentPolicyId &&
    evaluatedContext.policy_id !== currentPolicyId
  ) {
    return true;
  }
  const currentPolicyVersion =
    typeof (policyState as { policy_version?: unknown }).policy_version === "string"
      ? ((policyState as { policy_version?: string }).policy_version ?? null)
      : null;
  if (
    typeof evaluatedContext.policy_version === "string" &&
    evaluatedContext.policy_version &&
    currentPolicyVersion &&
    evaluatedContext.policy_version !== currentPolicyVersion
  ) {
    return true;
  }
  return false;
}

function describePolicyResult(workspace: WorkspaceData): PolicyResult {
  const proposal = workspace.proposal_state;
  if (proposal == null) {
    return { label: "Needs a new policy check — re-run the policy check before approval", reasons: [] };
  }
  const summary = proposal.summary;
  const policyRecheck = proposal.policy_recheck;
  const currentLimit = policyTripLimit(workspace);
  const evaluatedLimit = evaluatedPolicyTripLimit(proposal);
  const limitMismatch =
    currentLimit != null &&
    evaluatedLimit != null &&
    (currentLimit.amount !== evaluatedLimit.amount || currentLimit.ruleId !== evaluatedLimit.ruleId);
  const limitRemoved =
    workspace.policy_state != null && currentLimit == null && evaluatedLimit != null;
  const policyChangedRecheck =
    policyRecheck?.required === true ||
    summary.recheck_reason === "policy_changed" ||
    summary.recheck_reason === "policy_context_missing" ||
    limitMismatch ||
    limitRemoved ||
    policyContextDiffers(workspace.policy_state, proposal);

  if (policyChangedRecheck) {
    if (
      policyRecheck?.reason === "policy_context_missing" ||
      summary.recheck_reason === "policy_context_missing"
    ) {
      return {
        label:
          "Needs a new policy check — the earlier verdict does not record the travel policy it was checked against and is historical; re-run the policy check before approval",
        reasons: [],
      };
    }
    if (evaluatedLimit != null && (currentLimit == null || limitMismatch)) {
      const limitDescriptor =
        currentLimit != null &&
        currentLimit.amount === evaluatedLimit.amount &&
        currentLimit.ruleId !== evaluatedLimit.ruleId
          ? `${formatMoney({ currency: "USD", typical_amount: evaluatedLimit.amount })}, rule ${evaluatedLimit.ruleId}`
          : formatMoney({ currency: "USD", typical_amount: evaluatedLimit.amount });
      return {
        label: `Needs a new policy check — the earlier verdict was under a previous policy limit (${limitDescriptor}) and is historical; re-run the policy check before approval`,
        reasons: [],
      };
    }
    return {
      label: "Needs a new policy check — the travel policy changed after the earlier verdict, which is now historical; re-run the policy check before approval",
      reasons: [],
    };
  }
  if (
    summary.recheck_required === true ||
    summary.evaluation_result_status === "stale" ||
    summary.submission_outcome === "stale"
  ) {
    return { label: "Needs a new policy check — re-run the policy check before approval", reasons: [] };
  }
  if (isPolicyExpiredOrInvalidated(workspace.policy_state)) {
    return {
      label: "Needs a new policy check — the saved travel policy has expired and must be refreshed before relying on an earlier verdict",
      reasons: [],
    };
  }
  const verdictStatus =
    proposal.evaluation?.evaluation_result?.status ?? summary.evaluation_result_status ?? null;
  const hasVerdict =
    verdictStatus === "compliant" ||
    verdictStatus === "non_compliant" ||
    verdictStatus === "exception_required" ||
    summary.submission_outcome === "blocked_by_policy";

  if (currentLimit != null && evaluatedLimit == null && hasVerdict) {
    return {
      label:
        "Needs a new policy check — the earlier verdict does not record the travel policy limit it was checked against and is historical; re-run the policy check before approval",
      reasons: [],
    };
  }

  const messages: Record<string, string> = {};
  for (const reason of summary.follow_up?.failure_reasons ?? []) {
    if (reason.code && reason.message) {
      messages[reason.code] = reason.message;
    }
  }
  for (const reason of proposal.evaluation?.evaluation_result?.failure_reasons ?? []) {
    if (reason.code && reason.message) {
      messages[reason.code] = reason.message;
    }
  }
  const codes =
    summary.submission_blocking_codes && summary.submission_blocking_codes.length > 0
      ? summary.submission_blocking_codes
      : Object.keys(messages);
  const reasons = codes.map((code) => {
    const explained = explainPolicyCode(code, messages[code]);
    return { code, text: explained.meaning, whatToDo: explained.whatToDo };
  });

  if (verdictStatus === "compliant") {
    return { label: "Passed the travel policy check", reasons: [] };
  }
  if (summary.submission_outcome === "blocked_by_policy" || verdictStatus === "non_compliant") {
    return { label: "Blocked by travel policy until the items below are resolved", reasons };
  }
  if (verdictStatus === "exception_required") {
    return { label: "Policy exception requires approval", reasons };
  }
  if (summary.submission_outcome === "failed") {
    return { label: "Not reviewed — the policy service could not be reached", reasons: [] };
  }
  return { label: "Submitted; the policy review has not finished", reasons: [] };
}

/** The trip limit the travel policy enforces, when the synced policy publishes one. */
function policyTripLimit(workspace: WorkspaceData): { amount: number; ruleId: string } | null {
  const budgetRules = workspace.policy_state?.constraint_set?.budget_rules;
  if (budgetRules == null || typeof budgetRules !== "object") {
    return null;
  }
  const rules = budgetRules as { max_trip_total_usd?: unknown; rule_id?: unknown };
  const amount = rules.max_trip_total_usd;
  if (typeof amount !== "number" || !Number.isFinite(amount) || amount <= 0) {
    return null;
  }
  return { amount, ruleId: typeof rules.rule_id === "string" ? rules.rule_id : "policy limit" };
}


function fareEvidenceIdentity(url: string): string {
  return url.split("#", 1)[0].replace(/^https:\/\/[^/?#]+/i, (authority) => authority.toLowerCase().replace(/:0*443$/, ""))
    .replace(/^(https:\/\/[^/?#]+)(?=\?|$)/i, "$1/");
}

export function ApprovalPacket({
  workspace,
  onPrint,
  prices = null,
  requesterName = null,
  preparedOn = new Date(),
}: ApprovalPacketProps) {
  const trip = workspace.trip_record.trip;
  const frame = trip.trip_frame;
  const origin = (frame as { origin?: string | null }).origin ?? null;
  const destinations = frame.primary_regions.join(", ") || "Not set";
  const travelerParty = frame.traveler_party;
  const policy = describePolicyResult(workspace);

  const pricedComponents = (prices?.components ?? []).filter(
    (component) => component.typical_amount != null
  );
  const unpricedComponents = (prices?.components ?? []).filter(
    (component) => component.typical_amount == null
  );
  const flight = (prices?.components ?? []).find((component) => component.component === "transport");
  const airfare = flight?.transport_category === "air"
    ? flight.typical_amount
    : flight?.transport_category === "mixed" ? flight.flight_amount : null;
  const comparisonLink = flight?.lowest_evidence_url;
  const comparisonFare = airfare != null && comparisonLink &&
    fareEvidenceIdentity(comparisonLink) !== fareEvidenceIdentity(flight?.evidence_url ?? "")
    ? flight?.lowest_amount
    : null;
  const requester =
    requesterName?.trim() || prices?.total?.price_source.attributed_to || "Not recorded";

  const budget = workspace.budget_state.summary;
  const hasBudgetCap = budget.has_budget_plan === true && budget.planned_total > 0;
  const total = prices?.total ?? null;
  const totalAmount = total?.typical_amount ?? null;
  const headroom =
    hasBudgetCap && totalAmount != null && total?.currency === budget.currency
      ? budget.planned_total - totalAmount
      : null;

  return (
    <section className="approval-packet" aria-label="Approval packet" data-testid="approval-packet-document">
      <div className="approval-packet-actions no-print">
        <button type="button" onClick={onPrint}>Print / Export</button>
      </div>

      <p className="status-label">Travel approval request</p>
      <h2>{trip.title}</h2>
      {trip.summary ? <p data-testid="approval-packet-purpose">{trip.summary}</p> : null}

      <dl className="workspace-meta approval-packet-meta">
        <div>
          <dt>Requested by</dt>
          <dd data-testid="approval-packet-requester">{requester}</dd>
        </div>
        <div>
          <dt>Prepared</dt>
          <dd>{formatInstantDate(preparedOn)}</dd>
        </div>
        <div>
          <dt>Journey</dt>
          <dd data-testid="approval-packet-journey">
            {origin ? `${origin} → ${destinations}` : destinations}
          </dd>
        </div>
        <div>
          <dt>Dates</dt>
          <dd>
            {formatCalendarDate(frame.start_date)} to {formatCalendarDate(frame.end_date)}
          </dd>
        </div>
        <div>
          <dt>Travellers</dt>
          <dd>
            {travelerParty
              ? `${travelerParty.traveler_count} ${travelerParty.traveler_count === 1 ? "traveller" : "travellers"}`
              : "Not set"}
          </dd>
        </div>
        {travelerParty?.notes ? (
          <div>
            <dt>Notes</dt>
            <dd>{travelerParty.notes}</dd>
          </div>
        ) : null}
      </dl>

      <section>
        <h3>Costs</h3>
        {pricedComponents.length === 0 ? (
          <p data-testid="approval-packet-unpriced-notice" role="note">
            <strong>This trip has no price.</strong> No source has quoted it, so this packet
            carries no cost figure. Enter the amounts you already hold on the Budget tab and
            they will appear here, attributed to you.
          </p>
        ) : (
          <table className="approval-packet-costs" data-testid="approval-packet-costs">
            <thead>
              <tr>
                <th scope="col">Item</th>
                <th scope="col">Amount</th>
                <th scope="col">Source</th>
              </tr>
            </thead>
            <tbody>
              {pricedComponents.map((component) => (
                <tr key={component.component}>
                  <td>{component.label}</td>
                  <td>{formatMoney({ currency: component.currency, typical_amount: component.typical_amount })}</td>
                  <td>
                    {component.note ? `${component.note}. ` : ""}
                    {component.price_source
                      ? `Entered by ${component.price_source.attributed_to} on ${formatInstantDate(component.price_source.captured_at)}`
                      : null}
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr>
                <th scope="row">Total</th>
                <td data-testid="approval-packet-trip-cost">{formatMoney(total)}</td>
                <td>{unpricedComponents.length > 0 ? `${unpricedComponents.length} item(s) not priced` : null}</td>
              </tr>
            </tfoot>
          </table>
        )}
        {flight && flight.typical_amount != null && flight.transport_category !== "ground" ? (
          <ul className="approval-packet-fare-detail" data-testid="approval-packet-fare-detail">
            <li>
              Airfare:{" "}
              {airfare == null ? "not documented" : formatMoney({ currency: flight.currency, typical_amount: airfare })}
            </li>
            <li>
              Lowest fare found for the same journey:{" "}
              {comparisonFare != null
                ? formatMoney({ currency: flight.currency, typical_amount: comparisonFare })
                : "no separate quote documented"}
            </li>
            {comparisonFare != null && <li>Comparison fare link: {comparisonLink}</li>}
            <li>Cabin: {flight.cabin_class ? flight.cabin_class.replace(/_/g, " ") : "not given"}</li>
            {flight.evidence_url ? (
              <li data-testid="approval-packet-fare-link">
                Fare link: <span className="approval-packet-url">{flight.evidence_url}</span>
              </li>
            ) : null}
            <li>
              Fare evidence:{" "}
              {flight.evidence_attested
                ? "the traveller holds a screenshot or quote and will provide it"
                : "not stated"}
            </li>
          </ul>
        ) : null}
        {(() => {
          const limit = policyTripLimit(workspace);
          if (limit == null) {
            return null;
          }
          const limitMoney = { currency: "USD", typical_amount: limit.amount };
          const under =
            totalAmount != null && total?.currency === "USD" ? limit.amount - totalAmount : null;
          return (
            <p data-testid="approval-packet-policy-limit">
              {`Travel policy limit ${formatMoney(limitMoney)} (rule ${limit.ruleId})`}
              {under != null
                ? `: this trip is ${formatMoney({ currency: "USD", typical_amount: Math.abs(under) })} ${under >= 0 ? "under" : "over"} it.`
                : "."}
            </p>
          );
        })()}
        <p data-testid="approval-packet-budget">
          {hasBudgetCap
            ? headroom != null
              ? `Budget cap ${formatMoney({ currency: budget.currency, typical_amount: budget.planned_total })}: this trip is ${formatMoney({ currency: budget.currency, typical_amount: Math.abs(headroom) })} ${headroom >= 0 ? "under" : "over"} it.`
              : `Budget cap ${formatMoney({ currency: budget.currency, typical_amount: budget.planned_total })}.`
            : "No budget cap is set for this trip in the planner."}
        </p>
      </section>

      <section>
        <h3>Travel policy</h3>
        <p data-testid="approval-packet-verdict">
          <strong>{policy.label}</strong>
        </p>
        {policy.reasons.length > 0 ? (
          <ul data-testid="approval-packet-policy-reasons">
            {policy.reasons.map((reason) => (
              <li key={reason.code}>
                {reason.text}
                {reason.whatToDo ? ` ${reason.whatToDo}` : ""} <span className="muted-copy">(rule {reason.code})</span>
              </li>
            ))}
          </ul>
        ) : null}
      </section>

      <section className="approval-packet-signoff" aria-label="Approver decision">
        <h3>Approver decision</h3>
        <dl>
          <div><dt>Approver</dt><dd className="signoff-line" /></div>
          <div><dt>Decision</dt><dd className="signoff-line">Approved / Not approved</dd></div>
          <div><dt>Signature</dt><dd className="signoff-line" /></div>
          <div><dt>Date</dt><dd className="signoff-line" /></div>
        </dl>
      </section>
    </section>
  );
}
