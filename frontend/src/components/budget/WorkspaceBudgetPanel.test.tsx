import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { BudgetWorkspaceState } from "../../api/workspace";
import { WorkspaceBudgetPanel } from "./WorkspaceBudgetPanel";

afterEach(() => {
  cleanup();
});

const budgetState: BudgetWorkspaceState = {
  budget_plan: {
    budget_plan_id: "budget:kyoto",
    trip_id: "trip:kyoto",
    owner_profile_id: "profile:traveler",
    title: "Leisure trip budget",
    mode: "leisure",
    created_at: "2026-08-01T00:00:00Z",
    updated_at: "2026-08-01T00:00:00Z",
    scenario_budgets: [
      {
        scenario_budget_id: "scenario-budget:kyoto",
        saved_scenario_id: "saved-scenario:kyoto",
        title: "Kyoto baseline",
        summary: "Baseline budget",
        tags: [],
        notes: [],
        allocations: [
          {
            category_key: "lodging",
            label: "Lodging",
            planned_amount: 1200,
            currency: "USD",
            flexibility: "flexible",
            notes: [],
          },
        ],
      },
    ],
    current_scenario_budget_id: "scenario-budget:kyoto",
    currency: "USD",
    schema_version: "1",
    tags: [],
    notes: [],
  },
  versions: [
    {
      version_id: "budget-version:1",
      budget_plan_id: "budget:kyoto",
      recorded_at: "2026-08-01T00:00:00Z",
      summary: "Initial budget",
    },
  ],
  spend_events: [],
  summary: {
    currency: "USD",
    has_budget_plan: true,
    current_scenario_budget_id: "scenario-budget:kyoto",
    current_scenario_title: "Kyoto baseline",
    planned_total: 1200,
    actual_total: 0,
    remaining_total: 1200,
    spend_event_count: 0,
    version_count: 1,
    suggested_categories: ["lodging"],
    category_summaries: [
      {
        category_key: "lodging",
        label: "Lodging",
        currency: "USD",
        planned_amount: 1200,
        actual_amount: 0,
        remaining_amount: 1200,
        flexibility: "flexible",
      },
    ],
  },
};

describe("WorkspaceBudgetPanel", () => {
  it("unsaved budget edits survive a refresh", async () => {
    const user = userEvent.setup();
    const onSaveBudget = vi.fn().mockResolvedValue(undefined);
    const onRecordSpend = vi.fn().mockResolvedValue(undefined);
    const props = {
      tripMode: "leisure",
      busyLabel: null,
      errorMessage: null,
      onSaveBudget,
      onRecordSpend,
    };
    const view = render(<WorkspaceBudgetPanel budgetState={budgetState} {...props} />);

    const title = screen.getByRole("textbox", { name: "Budget title" });
    await user.clear(title);
    await user.type(title, "Unsaved Kyoto edits");

    view.rerender(
      <WorkspaceBudgetPanel
        budgetState={{ ...budgetState, budget_plan: { ...budgetState.budget_plan! } }}
        {...props}
      />
    );

    expect(title).toHaveValue("Unsaved Kyoto edits");
  });

  it("never prints a negative zero, and says when no budget is set (issue 1843)", () => {
    const props = {
      tripMode: "business",
      busyLabel: null,
      errorMessage: null,
      onSaveBudget: vi.fn(),
      onRecordSpend: vi.fn(),
    };
    const unset: BudgetWorkspaceState = {
      ...budgetState,
      budget_plan: null,
      summary: {
        ...budgetState.summary,
        has_budget_plan: false,
        planned_total: 0,
        remaining_total: -0,
        category_summaries: [],
      },
    };
    const view = render(<WorkspaceBudgetPanel budgetState={unset} {...props} />);
    expect(view.container.textContent ?? "").not.toMatch(/-\$0/);
    expect(screen.getByTestId("budget-remaining-total")).toHaveTextContent("No budget set");
    view.unmount();

    const drained: BudgetWorkspaceState = {
      ...budgetState,
      summary: { ...budgetState.summary, remaining_total: -0.001 },
    };
    const second = render(<WorkspaceBudgetPanel budgetState={drained} {...props} />);
    expect(screen.getByTestId("budget-remaining-total")).toHaveTextContent("$0.00");
    expect(second.container.textContent ?? "").not.toMatch(/-\$0/);
    expect(second.container.textContent ?? "").not.toMatch(/should feed later planner/);
  });

  it("shows unallocated spend categories with negative remaining amounts", () => {
    const props = {
      tripMode: "leisure",
      busyLabel: null,
      errorMessage: null,
      onSaveBudget: vi.fn(),
      onRecordSpend: vi.fn(),
    };
    const withUnallocatedSpend: BudgetWorkspaceState = {
      ...budgetState,
      budget_plan: {
        ...budgetState.budget_plan!,
        scenario_budgets: [
          {
            ...budgetState.budget_plan!.scenario_budgets[0],
            allocations: [
              {
                category_key: "food",
                label: "Food",
                planned_amount: 100,
                currency: "USD",
                flexibility: "flexible",
                notes: [],
              },
            ],
          },
        ],
      },
      spend_events: [
        {
          spend_event_id: "spend:lodging-1",
          trip_id: "trip:kyoto",
          budget_plan_id: "budget:kyoto",
          category_key: "lodging",
          amount: 50,
          currency: "USD",
          occurred_at: "2026-08-02T00:00:00Z",
          source_kind: "manual",
          source_context: "Hotel deposit",
          scenario_budget_id: "scenario-budget:kyoto",
          saved_scenario_id: "saved-scenario:kyoto",
          merchant_name: "",
          source_ref: null,
          notes: [],
        },
      ],
      summary: {
        ...budgetState.summary,
        planned_total: 100,
        actual_total: 50,
        remaining_total: 50,
        spend_event_count: 1,
        suggested_categories: ["food"],
        category_summaries: [
          {
            category_key: "food",
            label: "Food",
            currency: "USD",
            planned_amount: 100,
            actual_amount: 0,
            remaining_amount: 100,
            flexibility: "flexible",
          },
          {
            category_key: "lodging",
            label: "Lodging",
            currency: "USD",
            planned_amount: 0,
            actual_amount: 50,
            remaining_amount: -50,
            flexibility: "flexible",
          },
        ],
      },
    };

    render(<WorkspaceBudgetPanel budgetState={withUnallocatedSpend} {...props} />);

    const lodgingHeading = screen.getByRole("heading", { name: "Lodging", level: 3 });
    const lodgingRow = lodgingHeading.closest("article");
    expect(lodgingRow).toHaveTextContent("$0.00");
    expect(lodgingRow).toHaveTextContent("$50.00");
    expect(lodgingRow).toHaveTextContent("-$50.00");
  });

  it("keeps untouched scenario budgets in the save payload for multi-variant plans", async () => {
    const user = userEvent.setup();
    const onSaveBudget = vi.fn().mockResolvedValue(undefined);
    const props = {
      tripMode: "leisure",
      busyLabel: null,
      errorMessage: null,
      onSaveBudget,
      onRecordSpend: vi.fn().mockResolvedValue(undefined),
    };
    const multiVariantState: BudgetWorkspaceState = {
      ...budgetState,
      budget_plan: {
        ...budgetState.budget_plan!,
        scenario_budgets: [
          {
            ...budgetState.budget_plan!.scenario_budgets[0],
            scenario_budget_id: "scenario-budget:kyoto-active",
            title: "Active Kyoto baseline",
            allocations: [
              {
                category_key: "lodging",
                label: "Lodging",
                planned_amount: 1200,
                currency: "USD",
                flexibility: "flexible",
                notes: [],
              },
            ],
          },
          {
            scenario_budget_id: "scenario-budget:kyoto-sibling",
            saved_scenario_id: "saved-scenario:fallback",
            title: "Sibling fallback",
            summary: "Sibling budget",
            tags: ["fallback"],
            notes: [],
            allocations: [
              {
                category_key: "lodging",
                label: "Lodging",
                planned_amount: 900,
                currency: "USD",
                flexibility: "flexible",
                notes: [],
              },
            ],
          },
        ],
        current_scenario_budget_id: "scenario-budget:kyoto-active",
      },
      summary: {
        ...budgetState.summary,
        current_scenario_budget_id: "scenario-budget:kyoto-active",
        current_scenario_title: "Active Kyoto baseline",
      },
    };

    render(<WorkspaceBudgetPanel budgetState={multiVariantState} {...props} />);

    const lodgingCap = screen.getByRole("spinbutton", { name: "Lodging cap" });
    await user.clear(lodgingCap);
    await user.type(lodgingCap, "1300");
    await user.click(screen.getByRole("button", { name: "Save budget plan" }));

    expect(onSaveBudget).toHaveBeenCalledTimes(1);
    const payload = onSaveBudget.mock.calls[0][0];
    expect(payload.scenario_budgets).toHaveLength(2);
    expect(
      payload.scenario_budgets.map(
        (scenario: { scenario_budget_id: string }) => scenario.scenario_budget_id
      )
    ).toEqual(["scenario-budget:kyoto-active", "scenario-budget:kyoto-sibling"]);
    const sibling = payload.scenario_budgets.find(
      (scenario: { scenario_budget_id: string }) =>
        scenario.scenario_budget_id === "scenario-budget:kyoto-sibling"
    );
    const active = payload.scenario_budgets.find(
      (scenario: { scenario_budget_id: string }) =>
        scenario.scenario_budget_id === "scenario-budget:kyoto-active"
    );
    expect(sibling?.allocations[0].planned_amount).toBe(900);
    expect(active?.allocations[0].planned_amount).toBe(1300);
    expect(payload.expected_updated_at).toBe("2026-08-01T00:00:00Z");
  });

  it("sends null expected_updated_at when saving an initial budget plan", async () => {
    const user = userEvent.setup();
    const onSaveBudget = vi.fn().mockResolvedValue(undefined);
    const unset: BudgetWorkspaceState = {
      ...budgetState,
      budget_plan: null,
      versions: [],
      summary: {
        ...budgetState.summary,
        has_budget_plan: false,
        current_scenario_budget_id: null,
        current_scenario_title: null,
        planned_total: 0,
        remaining_total: 0,
        version_count: 0,
      },
    };

    render(
      <WorkspaceBudgetPanel
        budgetState={unset}
        tripMode="leisure"
        busyLabel={null}
        errorMessage={null}
        onSaveBudget={onSaveBudget}
        onRecordSpend={vi.fn().mockResolvedValue(undefined)}
      />
    );

    const lodgingCap = screen.getByRole("spinbutton", { name: "Lodging cap" });
    await user.type(lodgingCap, "850");
    await user.click(screen.getByRole("button", { name: "Save budget plan" }));

    expect(onSaveBudget).toHaveBeenCalledTimes(1);
    expect(onSaveBudget.mock.calls[0][0].expected_updated_at).toBeNull();
  });

  it("does not overwrite active budget B with dirty draft A after a refresh switches active scenario", async () => {
    const user = userEvent.setup();
    const onSaveBudget = vi.fn().mockResolvedValue(undefined);
    const props = {
      tripMode: "leisure",
      busyLabel: null,
      errorMessage: null,
      onSaveBudget,
      onRecordSpend: vi.fn().mockResolvedValue(undefined),
    };
    const scenarioA = {
      scenario_budget_id: "scenario-budget:alpha",
      saved_scenario_id: "saved-scenario:alpha",
      title: "Alpha route",
      summary: "Alpha summary",
      tags: ["alpha"],
      notes: ["Alpha note"],
      allocations: [
        {
          category_key: "lodging",
          label: "Lodging",
          planned_amount: 1200,
          currency: "USD",
          flexibility: "flexible",
          notes: [],
        },
      ],
    };
    const scenarioB = {
      scenario_budget_id: "scenario-budget:beta",
      saved_scenario_id: "saved-scenario:beta",
      title: "Beta route",
      summary: "Beta summary",
      tags: ["beta"],
      notes: ["Beta note"],
      allocations: [
        {
          category_key: "lodging",
          label: "Lodging",
          planned_amount: 900,
          currency: "USD",
          flexibility: "flexible",
          notes: [],
        },
      ],
    };
    const stateA: BudgetWorkspaceState = {
      ...budgetState,
      budget_plan: {
        ...budgetState.budget_plan!,
        updated_at: "2026-08-01T00:00:00Z",
        scenario_budgets: [scenarioA, scenarioB],
        current_scenario_budget_id: "scenario-budget:alpha",
      },
      summary: {
        ...budgetState.summary,
        current_scenario_budget_id: "scenario-budget:alpha",
        current_scenario_title: "Alpha route",
        planned_total: 1200,
        remaining_total: 1200,
      },
    };
    const stateB: BudgetWorkspaceState = {
      ...stateA,
      budget_plan: {
        ...stateA.budget_plan!,
        updated_at: "2026-08-02T00:00:00Z",
        current_scenario_budget_id: "scenario-budget:beta",
      },
      versions: [
        {
          version_id: "budget-version:2",
          budget_plan_id: "budget:kyoto",
          recorded_at: "2026-08-02T00:00:00Z",
          summary: "Switched to Beta",
        },
        ...budgetState.versions,
      ],
      summary: {
        ...budgetState.summary,
        current_scenario_budget_id: "scenario-budget:beta",
        current_scenario_title: "Beta route",
        planned_total: 900,
        remaining_total: 900,
        version_count: 2,
      },
    };

    const view = render(<WorkspaceBudgetPanel budgetState={stateA} {...props} />);

    const scenarioLabel = screen.getByRole("textbox", { name: "Scenario label" });
    await user.clear(scenarioLabel);
    await user.type(scenarioLabel, "Alpha draft edit");
    const lodgingCap = screen.getByRole("spinbutton", { name: "Lodging cap" });
    await user.clear(lodgingCap);
    await user.type(lodgingCap, "1450");

    view.rerender(<WorkspaceBudgetPanel budgetState={stateB} {...props} />);

    // Trying to save the stale Alpha draft must not submit Alpha's values under Beta's IDs.
    await user.click(screen.getByRole("button", { name: "Save budget plan" }));
    expect(onSaveBudget).not.toHaveBeenCalled();

    // Loading the active budget replaces the stale draft with Beta and allows saving Beta cleanly.
    await user.click(screen.getByRole("button", { name: "Load latest budget" }));
    expect(screen.getByRole("textbox", { name: "Scenario label" })).toHaveValue("Beta route");
    expect(screen.getByRole("spinbutton", { name: "Lodging cap" })).toHaveValue(900);

    await user.clear(screen.getByRole("spinbutton", { name: "Lodging cap" }));
    await user.type(screen.getByRole("spinbutton", { name: "Lodging cap" }), "950");
    await user.click(screen.getByRole("button", { name: "Save budget plan" }));

    expect(onSaveBudget).toHaveBeenCalledTimes(1);
    const payload = onSaveBudget.mock.calls[0][0];
    expect(payload.expected_updated_at).toBe("2026-08-02T00:00:00Z");
    expect(payload.current_scenario_budget_id).toBe("scenario-budget:beta");
    const savedBeta = payload.scenario_budgets.find(
      (scenario: { scenario_budget_id: string }) =>
        scenario.scenario_budget_id === "scenario-budget:beta"
    );
    const savedAlpha = payload.scenario_budgets.find(
      (scenario: { scenario_budget_id: string }) =>
        scenario.scenario_budget_id === "scenario-budget:alpha"
    );
    expect(savedBeta?.title).toBe("Beta route");
    expect(savedBeta?.saved_scenario_id).toBe("saved-scenario:beta");
    expect(savedBeta?.allocations[0].planned_amount).toBe(950);
    expect(savedAlpha?.title).toBe("Alpha route");
    expect(savedAlpha?.allocations[0].planned_amount).toBe(1200);
  });

  it("blocks saving a stale draft when a refresh switches to a different budget plan ID", async () => {
    const user = userEvent.setup();
    const onSaveBudget = vi.fn().mockResolvedValue(undefined);
    const props = {
      tripMode: "leisure",
      busyLabel: null,
      errorMessage: null,
      onSaveBudget,
      onRecordSpend: vi.fn().mockResolvedValue(undefined),
    };
    const planBState: BudgetWorkspaceState = {
      ...budgetState,
      budget_plan: {
        ...budgetState.budget_plan!,
        budget_plan_id: "budget:osaka",
        trip_id: "trip:osaka",
        title: "Osaka trip budget",
        scenario_budgets: [
          {
            ...budgetState.budget_plan!.scenario_budgets[0],
            scenario_budget_id: "scenario-budget:osaka",
            saved_scenario_id: "saved-scenario:osaka",
            title: "Osaka baseline",
          },
        ],
        current_scenario_budget_id: "scenario-budget:osaka",
      },
      summary: {
        ...budgetState.summary,
        current_scenario_budget_id: "scenario-budget:osaka",
        current_scenario_title: "Osaka baseline",
      },
    };

    const view = render(<WorkspaceBudgetPanel budgetState={budgetState} {...props} />);
    const title = screen.getByRole("textbox", { name: "Budget title" });
    await user.clear(title);
    await user.type(title, "Unsaved Kyoto title");

    view.rerender(<WorkspaceBudgetPanel budgetState={planBState} {...props} />);

    await user.click(screen.getByRole("button", { name: "Save budget plan" }));
    expect(onSaveBudget).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Load latest budget" }));
    expect(screen.getByRole("textbox", { name: "Budget title" })).toHaveValue("Osaka trip budget");
  });

  it("keeps unsaved edits dirty when saving fails (for example on a 409 conflict)", async () => {
    const user = userEvent.setup();
    const onSaveBudget = vi.fn().mockResolvedValue(false);
    const props = {
      tripMode: "leisure",
      busyLabel: null,
      errorMessage: null,
      onSaveBudget,
      onRecordSpend: vi.fn().mockResolvedValue(undefined),
    };

    const view = render(<WorkspaceBudgetPanel budgetState={budgetState} {...props} />);
    const title = screen.getByRole("textbox", { name: "Budget title" });
    await user.clear(title);
    await user.type(title, "Draft before conflict");
    await user.click(screen.getByRole("button", { name: "Save budget plan" }));

    expect(onSaveBudget).toHaveBeenCalledTimes(1);

    // A refresh arriving after the failed save must not wipe the user's draft.
    view.rerender(
      <WorkspaceBudgetPanel
        budgetState={{
          ...budgetState,
          budget_plan: {
            ...budgetState.budget_plan!,
            updated_at: "2026-08-03T00:00:00Z",
          },
        }}
        {...props}
      />
    );
    expect(title).toHaveValue("Draft before conflict");
  });

  it("blocks saving a stale draft after a refresh updates the same active budget until reloaded", async () => {
    const user = userEvent.setup();
    const onSaveBudget = vi.fn().mockResolvedValue(undefined);
    const props = {
      tripMode: "leisure",
      busyLabel: null,
      errorMessage: null,
      onSaveBudget,
      onRecordSpend: vi.fn().mockResolvedValue(undefined),
    };

    const view = render(<WorkspaceBudgetPanel budgetState={budgetState} {...props} />);
    const lodgingCap = screen.getByRole("spinbutton", { name: "Lodging cap" });
    await user.clear(lodgingCap);
    await user.type(lodgingCap, "1350");

    const refreshedWithSibling: BudgetWorkspaceState = {
      ...budgetState,
      budget_plan: {
        ...budgetState.budget_plan!,
        updated_at: "2026-08-02T00:00:00Z",
        scenario_budgets: [
          ...budgetState.budget_plan!.scenario_budgets,
          {
            scenario_budget_id: "scenario-budget:kyoto-second",
            saved_scenario_id: "saved-scenario:kyoto-second",
            title: "Second variant",
            summary: "Added in tab two",
            tags: [],
            notes: [],
            allocations: [
              {
                category_key: "lodging",
                label: "Lodging",
                planned_amount: 950,
                currency: "USD",
                flexibility: "flexible",
                notes: [],
              },
            ],
          },
        ],
      },
      versions: [
        {
          version_id: "budget-version:2",
          budget_plan_id: "budget:kyoto",
          recorded_at: "2026-08-02T00:00:00Z",
          summary: "Added second variant",
        },
        ...budgetState.versions,
      ],
    };

    view.rerender(<WorkspaceBudgetPanel budgetState={refreshedWithSibling} {...props} />);

    await user.click(screen.getByRole("button", { name: "Save budget plan" }));
    expect(onSaveBudget).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Load latest budget" }));
    await user.clear(screen.getByRole("spinbutton", { name: "Lodging cap" }));
    await user.type(screen.getByRole("spinbutton", { name: "Lodging cap" }), "1350");
    await user.click(screen.getByRole("button", { name: "Save budget plan" }));

    expect(onSaveBudget).toHaveBeenCalledTimes(1);
    const payload = onSaveBudget.mock.calls[0][0];
    expect(payload.expected_updated_at).toBe("2026-08-02T00:00:00Z");
    expect(payload.scenario_budgets).toHaveLength(2);
  });

  it("blocks saving a stale draft when a refresh adds a variant or switches active budget with the same updated_at", async () => {
    const user = userEvent.setup();
    const onSaveBudget = vi.fn().mockResolvedValue(undefined);
    const props = {
      tripMode: "leisure",
      busyLabel: null,
      errorMessage: null,
      onSaveBudget,
      onRecordSpend: vi.fn().mockResolvedValue(undefined),
    };

    const view = render(<WorkspaceBudgetPanel budgetState={budgetState} {...props} />);
    const title = screen.getByRole("textbox", { name: "Budget title" });
    await user.clear(title);
    await user.type(title, "Stale Kyoto title");

    // Same updated_at string, but a new sibling variant appeared in the refreshed plan.
    const sameTimestampWithSibling: BudgetWorkspaceState = {
      ...budgetState,
      budget_plan: {
        ...budgetState.budget_plan!,
        scenario_budgets: [
          ...budgetState.budget_plan!.scenario_budgets,
          {
            scenario_budget_id: "scenario-budget:kyoto-variant-2",
            saved_scenario_id: "saved-scenario:kyoto-variant-2",
            title: "Variant two",
            summary: "Added concurrently",
            tags: [],
            notes: [],
            allocations: [
              {
                category_key: "lodging",
                label: "Lodging",
                planned_amount: 1000,
                currency: "USD",
                flexibility: "flexible",
                notes: [],
              },
            ],
          },
        ],
      },
    };

    view.rerender(<WorkspaceBudgetPanel budgetState={sameTimestampWithSibling} {...props} />);

    await user.click(screen.getByRole("button", { name: "Save budget plan" }));
    expect(onSaveBudget).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Load latest budget" })).toBeInTheDocument();
  });

  it("preserves unsaved spend form inputs when reloading the latest budget", async () => {
    const user = userEvent.setup();
    const onSaveBudget = vi.fn().mockResolvedValue(undefined);
    const onRecordSpend = vi.fn().mockResolvedValue(undefined);
    const props = {
      tripMode: "leisure",
      busyLabel: null,
      errorMessage: null,
      onSaveBudget,
      onRecordSpend,
    };

    const view = render(<WorkspaceBudgetPanel budgetState={budgetState} {...props} />);
    const lodgingCap = screen.getByRole("spinbutton", { name: "Lodging cap" });
    await user.clear(lodgingCap);
    await user.type(lodgingCap, "1400");

    await user.type(screen.getByRole("spinbutton", { name: "Amount" }), "85");
    await user.type(screen.getByRole("textbox", { name: "Spend context" }), "Airport rail pass");
    await user.type(screen.getByRole("textbox", { name: "Merchant" }), "JR West");

    const refreshedState: BudgetWorkspaceState = {
      ...budgetState,
      budget_plan: {
        ...budgetState.budget_plan!,
        updated_at: "2026-08-02T00:00:00Z",
        scenario_budgets: [
          {
            ...budgetState.budget_plan!.scenario_budgets[0],
            allocations: [
              {
                category_key: "lodging",
                label: "Lodging",
                planned_amount: 1250,
                currency: "USD",
                flexibility: "flexible",
                notes: [],
              },
            ],
          },
        ],
      },
      versions: [
        {
          version_id: "budget-version:2",
          budget_plan_id: "budget:kyoto",
          recorded_at: "2026-08-02T00:00:00Z",
          summary: "Updated lodging cap",
        },
        ...budgetState.versions,
      ],
    };

    view.rerender(<WorkspaceBudgetPanel budgetState={refreshedState} {...props} />);
    await user.click(screen.getByRole("button", { name: "Load latest budget" }));

    expect(screen.getByRole("spinbutton", { name: "Lodging cap" })).toHaveValue(1250);
    expect(screen.getByRole("spinbutton", { name: "Amount" })).toHaveValue(85);
    expect(screen.getByRole("textbox", { name: "Spend context" })).toHaveValue("Airport rail pass");
    expect(screen.getByRole("textbox", { name: "Merchant" })).toHaveValue("JR West");

    await user.click(screen.getByRole("button", { name: "Record spend event" }));
    expect(onRecordSpend).toHaveBeenCalledTimes(1);
    expect(onRecordSpend.mock.calls[0][0]).toMatchObject({
      category_key: "lodging",
      amount: 85,
      source_context: "Airport rail pass",
      merchant_name: "JR West",
    });
  });

  it("keeps budget edits made while a save is in flight instead of overwriting them on resolve", async () => {
    const user = userEvent.setup();
    let resolveSave!: (value: boolean) => void;
    const onSaveBudget = vi.fn().mockImplementation(
      () =>
        new Promise<boolean>((resolve) => {
          resolveSave = resolve;
        })
    );
    const props = {
      tripMode: "leisure",
      busyLabel: null,
      errorMessage: null,
      onSaveBudget,
      onRecordSpend: vi.fn().mockResolvedValue(undefined),
    };

    const view = render(<WorkspaceBudgetPanel budgetState={budgetState} {...props} />);
    const lodgingCap = screen.getByRole("spinbutton", { name: "Lodging cap" });
    await user.clear(lodgingCap);
    await user.type(lodgingCap, "1350");
    await user.click(screen.getByRole("button", { name: "Save budget plan" }));

    expect(onSaveBudget).toHaveBeenCalledTimes(1);

    // Edit another field while the first save is still in flight.
    const title = screen.getByRole("textbox", { name: "Budget title" });
    await user.clear(title);
    await user.type(title, "Edited while saving");

    // The server resolves the first save with the older title and a new revision timestamp.
    resolveSave(true);
    await Promise.resolve();

    const savedResponseState: BudgetWorkspaceState = {
      ...budgetState,
      budget_plan: {
        ...budgetState.budget_plan!,
        updated_at: "2026-08-02T00:00:00Z",
        scenario_budgets: [
          {
            ...budgetState.budget_plan!.scenario_budgets[0],
            allocations: [
              {
                category_key: "lodging",
                label: "Lodging",
                planned_amount: 1350,
                currency: "USD",
                flexibility: "flexible",
                notes: [],
              },
            ],
          },
        ],
      },
      versions: [
        {
          version_id: "budget-version:2",
          budget_plan_id: "budget:kyoto",
          recorded_at: "2026-08-02T00:00:00Z",
          summary: "Saved lodging cap",
        },
        ...budgetState.versions,
      ],
    };

    view.rerender(<WorkspaceBudgetPanel budgetState={savedResponseState} {...props} />);

    // The in-flight edit must remain intact and dirty rather than silently reverting.
    expect(screen.getByRole("textbox", { name: "Budget title" })).toHaveValue(
      "Edited while saving"
    );
    expect(screen.getByRole("button", { name: "Load latest budget" })).toBeInTheDocument();
  });
});
