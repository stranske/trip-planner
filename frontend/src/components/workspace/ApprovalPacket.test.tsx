/**
 * The gate for issue 1837: the approval packet may only say what a source said.
 *
 * Every assertion reads the rendered document an approver is handed. The defects it locks
 * out were all observed in a printed packet on 2026-09-22: a $0 budget cap the trip was
 * "above", a compliance percentage the policy service never produced, the cost attributed
 * to the policy engine, no traveller name, and "Not evaluated" after a reload for a trip
 * that had been reviewed.
 */

import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { TripPricesState, WorkspaceData } from "../../api/workspace";
import { ApprovalPacket } from "./ApprovalPacket";

// Vitest runs in Node; the frontend tsconfig carries no Node types, so reach the env this way.
const env = (globalThis as unknown as { process: { env: Record<string, string | undefined> } }).process.env;

afterEach(() => {
  cleanup();
});

const SOURCE = { kind: "manual", attributed_to: "Priya Raman", captured_at: "2026-09-22T10:00:00+00:00" };

const PRICED: TripPricesState = {
  components: [
    {
      component: "transport",
      label: "Flights and ground travel",
      currency: "USD",
      typical_amount: 486,
      note: "United.com economy",
      transport_category: "air",
      lowest_amount: 470,
      lowest_evidence_url: "https://fares.example/alternate",
      evidence_attested: true,
      cabin_class: "economy",
      flight_hours: 4.25,
      evidence_url: "https://www.google.com/travel/flights/booking?tfs=abc",
      price_source: SOURCE,
    },
    {
      component: "lodging",
      label: "Accommodation",
      currency: "USD",
      typical_amount: 612,
      note: "Hyatt corporate rate",
      price_source: SOURCE,
    },
    { component: "other", label: "Other costs", currency: "USD", typical_amount: null, note: "", price_source: null },
  ],
  total: { typical_amount: 1098, currency: "USD", price_source: SOURCE },
  priced_component_count: 2,
  unpriced_component_count: 1,
};

function workspace(
  overrides: { summary?: Record<string, unknown>; budget?: Record<string, unknown>; proposal?: boolean } = {}
): WorkspaceData {
  return {
    trip_record: {
      trip: {
        trip_id: "trip-chicago",
        title: "Chicago client review",
        summary: "Quarterly review with the client team.",
        mode: "business",
        trip_frame: {
          origin: "Seattle",
          start_date: "2026-10-05",
          end_date: "2026-10-07",
          duration_days: 3,
          primary_regions: ["Chicago, IL"],
          traveler_party: { kind: "solo", traveler_count: 1 },
        },
      },
    },
    session: { current_saved_scenario_id: null },
    saved_scenarios: [],
    proposal_state:
      overrides.proposal === false
        ? null
        : { evaluation: { evaluation_result: null }, summary: overrides.summary ?? {} },
    budget_state: {
      summary: {
        currency: "USD",
        has_budget_plan: false,
        planned_total: 0,
        remaining_total: 0,
        category_summaries: [],
        ...overrides.budget,
      },
    },
    runtime_scenario_comparison: { scenarios: [] },
  } as unknown as WorkspaceData;
}

function documentText(): string {
  return screen.getByTestId("approval-packet-document").textContent ?? "";
}

describe("ApprovalPacket", () => {
  it("names the requester and the whole journey, origin first", () => {
    render(<ApprovalPacket workspace={workspace()} prices={PRICED} requesterName="Priya Raman" onPrint={vi.fn()} />);

    expect(screen.getByTestId("approval-packet-requester")).toHaveTextContent("Priya Raman");
    expect(screen.getByTestId("approval-packet-journey")).toHaveTextContent("Seattle → Chicago, IL");
  });

  it("itemises every entered cost with its source and who entered it", () => {
    render(<ApprovalPacket workspace={workspace()} prices={PRICED} requesterName="Priya Raman" onPrint={vi.fn()} />);

    const costs = screen.getByTestId("approval-packet-costs");
    expect(costs).toHaveTextContent("Flights and ground travel");
    expect(costs).toHaveTextContent("$486");
    expect(costs).toHaveTextContent("United.com economy");
    expect(costs).toHaveTextContent("Entered by Priya Raman on September 22, 2026");
    expect(costs).toHaveTextContent("$612");
    expect(screen.getByTestId("approval-packet-trip-cost")).toHaveTextContent("$1,098");
    expect(costs).toHaveTextContent("1 item(s) not priced");
    // The cost belongs to the traveller's sources, never to the policy engine.
    expect(documentText()).not.toMatch(/from tpp/i);
  });

  it("prints a preserved EUR price with its stated unit", () => {
    const eurPrices: TripPricesState = {
      ...PRICED,
      components: [{ ...PRICED.components[0], currency: "EUR" }],
      total: { ...PRICED.total!, typical_amount: 486, currency: "EUR" },
      priced_component_count: 1,
      unpriced_component_count: 0,
    };
    render(<ApprovalPacket workspace={workspace()} prices={eurPrices} requesterName="Priya Raman" onPrint={vi.fn()} />);

    expect(screen.getByTestId("approval-packet-costs")).toHaveTextContent("€486");
    expect(screen.getByTestId("approval-packet-trip-cost")).toHaveTextContent("€486");
  });

  it("prints the flight details the policy checks, as the traveller gave them", () => {
    render(<ApprovalPacket workspace={workspace()} prices={PRICED} onPrint={vi.fn()} />);

    const fare = screen.getByTestId("approval-packet-fare-detail");
    expect(fare).toHaveTextContent("Lowest fare found for the same journey: $470");
    expect(fare).toHaveTextContent("Cabin: economy");
    expect(fare).toHaveTextContent("the traveller holds a screenshot or quote");
    // The fare link prints as text, so it survives on paper.
    expect(screen.getByTestId("approval-packet-fare-link")).toHaveTextContent(
      "Fare link: https://www.google.com/travel/flights/booking?tfs=abc"
    );
  });

  it("preserves saved facts when the airfare split is missing", () => {
    const [flight, ...others] = PRICED.components;
    const prices: TripPricesState = {
      ...PRICED,
      components: [{ ...flight, transport_category: "mixed", flight_amount: null }, ...others],
    };
    render(<ApprovalPacket workspace={workspace()} prices={prices} onPrint={vi.fn()} />);
    const fare = screen.getByTestId("approval-packet-fare-detail");
    expect(fare).toHaveTextContent("Airfare: not documented");
    expect(fare).toHaveTextContent("no separate quote documented");
    expect(fare).toHaveTextContent("Cabin: economy");
    expect(screen.getByTestId("approval-packet-fare-link")).toHaveTextContent(flight.evidence_url ?? "");
  });

  it("does not count the selected fare URL again with different casing and the default port", () => {
    const [flight, ...others] = PRICED.components;
    const prices: TripPricesState = {
      ...PRICED,
      components: [{ ...flight, lowest_evidence_url: "https://WWW.GOOGLE.COM:443/travel/flights/booking?tfs=abc#quote" }, ...others],
    };
    render(<ApprovalPacket workspace={workspace()} prices={prices} onPrint={vi.fn()} />);
    expect(screen.getByTestId("approval-packet-fare-detail")).toHaveTextContent("no separate quote documented");
  });

  it("keeps the saved link and missing-evidence notices for a legacy transport price", () => {
    const prices: TripPricesState = {
      ...PRICED,
      components: PRICED.components.map((component) =>
        component.component === "transport" ? { ...component, transport_category: null } : component
      ),
    };
    render(<ApprovalPacket workspace={workspace()} prices={prices} onPrint={vi.fn()} />);
    const fare = screen.getByTestId("approval-packet-fare-detail");
    expect(fare).toHaveTextContent("Airfare: not documented");
    expect(fare).toHaveTextContent("no separate quote documented");
    expect(screen.getByTestId("approval-packet-fare-link")).toHaveTextContent(
      "https://www.google.com/travel/flights/booking?tfs=abc"
    );
  });

  it("does not invent a budget cap when none was set", () => {
    render(<ApprovalPacket workspace={workspace()} prices={PRICED} onPrint={vi.fn()} />);

    expect(screen.getByTestId("approval-packet-budget")).toHaveTextContent(
      "No budget cap is set for this trip in the planner."
    );
    // The exact regression: an unset default printed as "$0" and compared against.
    expect(documentText()).not.toMatch(/\$0\b/);
    expect(documentText()).not.toMatch(/above the budget cap/);
  });

  it("compares against a cap the traveller actually set", () => {
    render(
      <ApprovalPacket
        workspace={workspace({ budget: { has_budget_plan: true, planned_total: 2000 } })}
        prices={PRICED}
        onPrint={vi.fn()}
      />
    );

    expect(screen.getByTestId("approval-packet-budget")).toHaveTextContent(
      "Budget cap $2,000: this trip is $902 under it."
    );
  });

  it("never prints a compliance score, which the policy service does not produce", () => {
    render(
      <ApprovalPacket
        workspace={workspace({ summary: { evaluation_result_status: "non_compliant" } })}
        prices={PRICED}
        onPrint={vi.fn()}
      />
    );

    expect(documentText()).not.toMatch(/compliance score/i);
    expect(documentText()).not.toMatch(/\d+%/);
  });

  it("prints a policy block with TPP's own reasons, from the reloaded payload", () => {
    // The shape a page load serves: outcome and codes in the summary, no evaluation record.
    render(
      <ApprovalPacket
        workspace={workspace({
          summary: {
            submission_outcome: "blocked_by_policy",
            submission_blocking_codes: ["fare_evidence"],
            follow_up: {
              failure_reasons: [
                { code: "fare_evidence", message: "Screenshot or fare evidence must be attached to the request." },
              ],
            },
          },
        })}
        prices={PRICED}
        onPrint={vi.fn()}
      />
    );

    expect(screen.getByTestId("approval-packet-verdict")).toHaveTextContent("Blocked by travel policy");
    expect(screen.getByTestId("approval-packet-policy-reasons")).toHaveTextContent(
      "Screenshot or fare evidence must be attached to the request."
    );
    expect(documentText()).not.toMatch(/Not evaluated/);
  });

  it("prints a passed policy check", () => {
    render(
      <ApprovalPacket
        workspace={workspace({ summary: { evaluation_result_status: "compliant" } })}
        prices={PRICED}
        onPrint={vi.fn()}
      />
    );

    expect(screen.getByTestId("approval-packet-verdict")).toHaveTextContent("Passed the travel policy check");
  });

  it("describes an exception as needing approval, not as unfinished review", () => {
    render(
      <ApprovalPacket
        workspace={workspace({ summary: { evaluation_result_status: "exception_required" } })}
        prices={PRICED}
        onPrint={vi.fn()}
      />
    );

    expect(screen.getByTestId("approval-packet-verdict")).toHaveTextContent(
      "Policy exception requires approval"
    );
    expect(documentText()).not.toMatch(/review has not finished|compliance score|\d+%/i);
  });

  it("says plainly when the trip has no price", () => {
    render(<ApprovalPacket workspace={workspace({ proposal: false })} prices={null} onPrint={vi.fn()} />);

    expect(screen.getByTestId("approval-packet-unpriced-notice")).toHaveTextContent("This trip has no price.");
    expect(documentText()).not.toMatch(/\$0\b/);
  });

  it("leaves room for the approver's decision", () => {
    render(<ApprovalPacket workspace={workspace()} prices={PRICED} onPrint={vi.fn()} />);

    const signoff = screen.getByRole("region", { name: "Approver decision" });
    expect(signoff).toHaveTextContent("Approver");
    expect(signoff).toHaveTextContent("Signature");
    expect(signoff).toHaveTextContent("Approved / Not approved");
  });

  it("prints the travel policy's own trip limit with its rule, when the policy publishes one", () => {
    // TPP enforces BUD-001 ($5,000) and, since TPP PR 1590, publishes it in the snapshot.
    const withLimit = workspace();
    withLimit.policy_state = {
      organization_id: "tpp",
      constraint_set: { policy_id: "p", budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 5000 } },
    };
    render(<ApprovalPacket workspace={withLimit} prices={PRICED} onPrint={vi.fn()} />);

    expect(screen.getByTestId("approval-packet-policy-limit")).toHaveTextContent(
      "Travel policy limit $5,000 (rule BUD-001): this trip is $3,902 under it."
    );
  });

  it("prints no policy limit when the policy publishes none", () => {
    render(<ApprovalPacket workspace={workspace()} prices={PRICED} onPrint={vi.fn()} />);
    expect(screen.queryByTestId("approval-packet-policy-limit")).toBeNull();
  });

  it("dates every line in the same calendar, the reader's own (issue 1853)", () => {
    // A US evening: 21:30 in New York is 01:30 the next day in UTC. The packet used to print
    // "Prepared September 22" beside "Entered … on 2026-09-23" for a price entered minutes earlier.
    const previousTz = env.TZ;
    env.TZ = "America/New_York";
    try {
      const lateSource = { ...SOURCE, captured_at: "2026-09-23T01:30:00+00:00" };
      const lateEntry: TripPricesState = {
        ...PRICED,
        components: PRICED.components.map((component) =>
          component.price_source ? { ...component, price_source: lateSource } : component
        ),
      };
      render(
        <ApprovalPacket
          workspace={workspace()}
          prices={lateEntry}
          preparedOn={new Date("2026-09-23T01:45:00+00:00")}
          onPrint={vi.fn()}
        />
      );

      const text = documentText();
      expect(text).toContain("September 22, 2026");
      expect(screen.getByTestId("approval-packet-costs")).toHaveTextContent("on September 22, 2026");
      expect(text).not.toMatch(/2026-09-23|September 23/);
      // Trip dates are calendar days and never shift with the reader's timezone.
      expect(text).toContain("October 5, 2026 to October 7, 2026");
    } finally {
      if (previousTz === undefined) {
        delete env.TZ;
      } else {
        env.TZ = previousTz;
      }
    }
  });
});


describe("price evidence validity", () => {
  it("requires a new policy check when the verdict was cleared", () => {
    render(<ApprovalPacket workspace={workspace({ proposal: false })} onPrint={vi.fn()} />);
    expect(screen.getByTestId("approval-packet-verdict")).toHaveTextContent("Needs a new policy check");
    expect(documentText()).not.toContain("Passed the travel policy check");
  });
  it("never prints an old compliant evaluation when the summary is stale", () => {
    const data = workspace({ summary: { evaluation_result_status: "stale", approval_ready: false } });
    data.proposal_state!.evaluation = { evaluation_result: { status: "compliant" } } as NonNullable<typeof data.proposal_state>["evaluation"];
    render(<ApprovalPacket workspace={data} onPrint={vi.fn()} />);
    expect(screen.getByTestId("approval-packet-verdict")).toHaveTextContent("Needs a new policy check");
    expect(documentText()).not.toContain("Passed the travel policy check");
  });
});


describe("policy revision validity", () => {
  it("never prints an unqualified pass from version A beside version B's lower trip limit", () => {
    const data = workspace({
      summary: {
        evaluation_result_status: "stale",
        submission_outcome: "stale",
        approval_ready: false,
        recheck_required: true,
        recheck_reason: "policy_changed",
        historical_evaluation_status: "compliant",
      },
    });
    data.policy_state = {
      organization_id: "org-acme",
      sync_status: "current",
      constraint_set: { policy_id: "policy-standard-2026-02", budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 900 } },
      freshness: { status: "current", fresh_until: "2099-02-17T11:58:00Z" },
    };
    data.proposal_state!.policy_recheck = {
      required: true,
      reason: "policy_changed",
      historical_evaluation_status: "compliant",
      evaluated_policy_trip_limit: { amount: 5000, rule_id: "BUD-001" },
    };
    render(<ApprovalPacket workspace={data} prices={PRICED} onPrint={vi.fn()} />);

    expect(screen.getByTestId("approval-packet-policy-limit")).toHaveTextContent(
      "Travel policy limit $900 (rule BUD-001): this trip is $198 over it."
    );
    expect(screen.getByTestId("approval-packet-verdict")).toHaveTextContent("Needs a new policy check");
    expect(screen.getByTestId("approval-packet-verdict")).toHaveTextContent("$5,000");
    expect(screen.getByTestId("approval-packet-verdict")).toHaveTextContent(/historical/i);
    expect(documentText()).not.toContain("Passed the travel policy check");
  });

  it("qualifies a compliant verdict when the evaluated limit differs from the current policyTripLimit", () => {
    const data = workspace({
      summary: {
        evaluation_result_status: "compliant",
        approval_ready: true,
        evaluated_policy_trip_limit: { amount: 5000, rule_id: "BUD-001" },
      },
    });
    data.policy_state = {
      organization_id: "org-acme",
      sync_status: "current",
      constraint_set: { policy_id: "policy-standard-2026-02", budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 900 } },
      freshness: { status: "current", fresh_until: "2099-02-17T11:58:00Z" },
    };
    render(<ApprovalPacket workspace={data} prices={PRICED} onPrint={vi.fn()} />);

    expect(screen.getByTestId("approval-packet-verdict")).toHaveTextContent("Needs a new policy check");
    expect(documentText()).not.toContain("Passed the travel policy check");
  });

  it("does not print an unqualified pass while the saved travel policy is expired", () => {
    const data = workspace({
      summary: {
        evaluation_result_status: "compliant",
        approval_ready: true,
        evaluated_policy_trip_limit: { amount: 5000, rule_id: "BUD-001" },
      },
    });
    data.policy_state = {
      organization_id: "org-acme",
      sync_status: "stale",
      constraint_set: { policy_id: "policy-standard-2026-02", budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 5000 } },
      freshness: { status: "stale", fresh_until: "2026-02-16T11:58:00Z" },
    };
    render(<ApprovalPacket workspace={data} prices={PRICED} onPrint={vi.fn()} />);

    expect(screen.getByTestId("approval-packet-verdict")).toHaveTextContent("Needs a new policy check");
    expect(documentText()).not.toContain("Passed the travel policy check");
  });

  it("never prints an unqualified earlier verdict next to policyTripLimit when no evaluated limit was recorded", () => {
    const data = workspace({
      summary: {
        evaluation_result_status: "compliant",
        approval_ready: true,
      },
    });
    data.policy_state = {
      organization_id: "org-acme",
      sync_status: "current",
      constraint_set: { policy_id: "policy-standard-2026-02", budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 900 } },
      freshness: { status: "current", fresh_until: "2099-02-17T11:58:00Z" },
    };
    render(<ApprovalPacket workspace={data} prices={PRICED} onPrint={vi.fn()} />);

    expect(screen.getByTestId("approval-packet-policy-limit")).toHaveTextContent(
      "Travel policy limit $900 (rule BUD-001): this trip is $198 over it."
    );
    expect(screen.getByTestId("approval-packet-verdict")).toHaveTextContent("Needs a new policy check");
    expect(screen.getByTestId("approval-packet-verdict")).toHaveTextContent(/historical/i);
    expect(documentText()).not.toContain("Passed the travel policy check");
  });

  it("does not mislabel a price-change recheck as a policy-limit change", () => {
    const data = workspace({
      summary: {
        evaluation_result_status: "stale",
        submission_outcome: "stale",
        approval_ready: false,
        recheck_required: true,
        recheck_reason: "prices_changed",
        evaluated_policy_trip_limit: { amount: 5000, rule_id: "BUD-001" },
      },
    });
    data.policy_state = {
      organization_id: "org-acme",
      sync_status: "current",
      constraint_set: { policy_id: "policy-standard-2026-02", budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 5000 } },
      freshness: { status: "current", fresh_until: "2099-02-17T11:58:00Z" },
    };
    render(<ApprovalPacket workspace={data} prices={PRICED} onPrint={vi.fn()} />);

    const verdict = screen.getByTestId("approval-packet-verdict");
    expect(verdict).toHaveTextContent("Needs a new policy check — re-run the policy check before approval");
    expect(verdict).not.toHaveTextContent(/previous policy limit|travel policy changed/i);
  });

  it("does not claim the limit changed when another policy rule changed at the same trip limit", () => {
    const data = workspace({
      summary: {
        evaluation_result_status: "stale",
        submission_outcome: "stale",
        approval_ready: false,
        recheck_required: true,
        recheck_reason: "policy_changed",
        historical_evaluation_status: "compliant",
      },
    });
    data.policy_state = {
      organization_id: "org-acme",
      sync_status: "current",
      constraint_set: { policy_id: "policy-standard-2026-02", budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 5000 } },
      freshness: { status: "current", fresh_until: "2099-02-17T11:58:00Z" },
    };
    data.proposal_state!.policy_recheck = {
      required: true,
      reason: "policy_changed",
      historical_evaluation_status: "compliant",
      evaluated_policy_trip_limit: { amount: 5000, rule_id: "BUD-001" },
    };
    render(<ApprovalPacket workspace={data} prices={PRICED} onPrint={vi.fn()} />);

    const verdict = screen.getByTestId("approval-packet-verdict");
    expect(verdict).toHaveTextContent("Needs a new policy check");
    expect(verdict).toHaveTextContent(/travel policy changed/i);
    expect(verdict).not.toHaveTextContent(/previous policy limit/i);
    expect(documentText()).not.toContain("Passed the travel policy check");
  });

  it("prints a passed verdict when the current policyTripLimit matches the evaluated limit", () => {
    const data = workspace({
      summary: {
        evaluation_result_status: "compliant",
        approval_ready: true,
        evaluated_policy_trip_limit: { amount: 5000, rule_id: "BUD-001" },
      },
    });
    data.policy_state = {
      organization_id: "org-acme",
      sync_status: "current",
      constraint_set: { policy_id: "policy-standard-2026-02", budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 5000 } },
      freshness: { status: "current", fresh_until: "2099-02-17T11:58:00Z" },
    };
    render(<ApprovalPacket workspace={data} prices={PRICED} onPrint={vi.fn()} />);

    expect(screen.getByTestId("approval-packet-policy-limit")).toHaveTextContent(
      "Travel policy limit $5,000 (rule BUD-001): this trip is $3,902 under it."
    );
    expect(screen.getByTestId("approval-packet-verdict")).toHaveTextContent("Passed the travel policy check");
  });

  it("qualifies an earlier verdict when a synced policy removes the published trip limit", () => {
    const data = workspace({
      summary: {
        evaluation_result_status: "compliant",
        approval_ready: true,
        evaluated_policy_trip_limit: { amount: 5000, rule_id: "BUD-001" },
      },
    });
    data.policy_state = {
      organization_id: "org-acme",
      sync_status: "current",
      constraint_set: { policy_id: "policy-standard-2026-02" },
      freshness: { status: "current", fresh_until: "2099-02-17T11:58:00Z" },
    };
    render(<ApprovalPacket workspace={data} prices={PRICED} onPrint={vi.fn()} />);

    expect(screen.queryByTestId("approval-packet-policy-limit")).toBeNull();
    const verdict = screen.getByTestId("approval-packet-verdict");
    expect(verdict).toHaveTextContent("Needs a new policy check");
    expect(verdict).toHaveTextContent("$5,000");
    expect(verdict).toHaveTextContent(/historical/i);
    expect(documentText()).not.toContain("Passed the travel policy check");
  });

  it("names the previous rule when the trip limit rule ID changes at the same amount", () => {
    const data = workspace({
      summary: {
        evaluation_result_status: "compliant",
        approval_ready: true,
        evaluated_policy_trip_limit: { amount: 5000, rule_id: "BUD-001" },
      },
    });
    data.policy_state = {
      organization_id: "org-acme",
      sync_status: "current",
      constraint_set: { policy_id: "policy-standard-2026-02", budget_rules: { rule_id: "BUD-002", max_trip_total_usd: 5000 } },
      freshness: { status: "current", fresh_until: "2099-02-17T11:58:00Z" },
    };
    render(<ApprovalPacket workspace={data} prices={PRICED} onPrint={vi.fn()} />);

    const verdict = screen.getByTestId("approval-packet-verdict");
    expect(verdict).toHaveTextContent("Needs a new policy check");
    expect(verdict).toHaveTextContent("$5,000, rule BUD-001");
    expect(verdict).toHaveTextContent(/historical/i);
    expect(documentText()).not.toContain("Passed the travel policy check");
  });

  it("never prints an earlier non-compliant verdict unqualified next to a changed policyTripLimit", () => {
    const data = workspace({
      summary: {
        evaluation_result_status: "non_compliant",
        submission_outcome: "blocked_by_policy",
        evaluated_policy_trip_limit: { amount: 900, rule_id: "BUD-001" },
      },
    });
    data.policy_state = {
      organization_id: "org-acme",
      sync_status: "current",
      constraint_set: { policy_id: "policy-standard-2026-02", budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 5000 } },
      freshness: { status: "current", fresh_until: "2099-02-17T11:58:00Z" },
    };
    render(<ApprovalPacket workspace={data} prices={PRICED} onPrint={vi.fn()} />);

    const verdict = screen.getByTestId("approval-packet-verdict");
    expect(verdict).toHaveTextContent("Needs a new policy check");
    expect(verdict).toHaveTextContent("$900");
    expect(verdict).toHaveTextContent(/historical/i);
    expect(documentText()).not.toContain("Blocked by travel policy");
  });

  it("qualifies an earlier verdict when the server reports policy_context_missing", () => {
    const data = workspace({
      summary: {
        evaluation_result_status: "stale",
        submission_outcome: "stale",
        approval_ready: false,
        recheck_required: true,
        recheck_reason: "policy_context_missing",
        historical_evaluation_status: "compliant",
      },
    });
    data.proposal_state!.policy_recheck = {
      required: true,
      reason: "policy_context_missing",
      historical_evaluation_status: "compliant",
    };
    data.policy_state = {
      organization_id: "org-acme",
      sync_status: "current",
      constraint_set: { policy_id: "policy-standard-2026-02", budget_rules: { rule_id: "BUD-001", max_trip_total_usd: 900 } },
      freshness: { status: "current", fresh_until: "2099-02-17T11:58:00Z" },
    };
    render(<ApprovalPacket workspace={data} prices={PRICED} onPrint={vi.fn()} />);

    const verdict = screen.getByTestId("approval-packet-verdict");
    expect(verdict).toHaveTextContent("Needs a new policy check");
    expect(verdict).toHaveTextContent(/does not record the travel policy it was checked against/i);
    expect(verdict).toHaveTextContent(/historical/i);
    expect(documentText()).not.toContain("Passed the travel policy check");
  });
});
