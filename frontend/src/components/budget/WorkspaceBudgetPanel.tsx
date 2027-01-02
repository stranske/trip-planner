import { useEffect, useRef, useState, type FormEvent } from "react";

import type {
  ActualSpendEventUpsertPayload,
  BudgetCategoryAllocation,
  BudgetPlanUpsertPayload,
  BudgetWorkspaceState,
} from "../../api/workspace";

type BudgetAllocationDraft = {
  category_key: string;
  label: string;
  planned_amount: string;
  flexibility: string;
  notes: string[];
};

type BudgetFormState = {
  syncedRevision: string;
  budgetPlanId: string | null;
  baseUpdatedAt: string | null;
  scenarioBudgetId: string | null;
  savedScenarioId: string | null;
  scenarioSummary: string;
  scenarioTags: string[];
  scenarioNotes: string[];
  title: string;
  currency: string;
  scenarioTitle: string;
  summary: string;
  allocations: BudgetAllocationDraft[];
};

type SpendFormState = {
  category_key: string;
  amount: string;
  source_context: string;
  merchant_name: string;
};

function titleCaseCategory(categoryKey: string): string {
  return categoryKey
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function formatCurrency(amount: number, currency: string): string {
  // Round first and fold negative zero, so an empty budget never reads "-$0.00" (issue 1843).
  const rounded = Math.round(amount * 100) / 100;
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(rounded === 0 ? 0 : rounded);
}

function getActiveScenario(budgetState: BudgetWorkspaceState) {
  const plan = budgetState.budget_plan;
  if (!plan) {
    return null;
  }
  return (
    plan.scenario_budgets.find(
      (scenario) => scenario.scenario_budget_id === plan.current_scenario_budget_id
    ) ??
    plan.scenario_budgets[0] ??
    null
  );
}

function buildAllocationDrafts(budgetState: BudgetWorkspaceState): BudgetAllocationDraft[] {
  const activeScenario = getActiveScenario(budgetState);
  const allocationMap = new Map<string, BudgetCategoryAllocation>();

  for (const allocation of activeScenario?.allocations ?? []) {
    allocationMap.set(allocation.category_key, allocation);
  }

  const orderedKeys = [
    ...budgetState.summary.category_summaries.map((item) => item.category_key),
    ...budgetState.summary.suggested_categories,
  ].filter((value, index, items) => items.indexOf(value) === index);

  return orderedKeys.map((categoryKey) => {
    const summary =
      budgetState.summary.category_summaries.find(
        (item) => item.category_key === categoryKey
      ) ?? null;
    const allocation = allocationMap.get(categoryKey);

    return {
      category_key: categoryKey,
      label: allocation?.label ?? summary?.label ?? titleCaseCategory(categoryKey),
      planned_amount:
        allocation?.planned_amount != null && allocation.planned_amount > 0
          ? allocation.planned_amount.toString()
          : "",
      flexibility: allocation?.flexibility ?? summary?.flexibility ?? "flexible",
      notes: allocation?.notes ? [...allocation.notes] : [],
    };
  });
}

function buildBudgetFormState(budgetState: BudgetWorkspaceState, tripMode: string): BudgetFormState {
  const plan = budgetState.budget_plan;
  const activeScenario = getActiveScenario(budgetState);

  return {
    syncedRevision: budgetRevision(budgetState, tripMode),
    budgetPlanId: plan?.budget_plan_id ?? null,
    baseUpdatedAt: plan?.updated_at ?? null,
    scenarioBudgetId: activeScenario?.scenario_budget_id ?? null,
    savedScenarioId: activeScenario?.saved_scenario_id ?? null,
    scenarioSummary: activeScenario?.summary ?? "",
    scenarioTags: activeScenario?.tags ? [...activeScenario.tags] : [],
    scenarioNotes: activeScenario?.notes ? [...activeScenario.notes] : [],
    title: plan?.title ?? `${titleCaseCategory(tripMode)} trip budget`,
    currency: plan?.currency ?? budgetState.summary.currency ?? "USD",
    scenarioTitle: activeScenario?.title ?? "Current working budget",
    summary:
      budgetState.versions[0]?.summary ??
      (plan ? "Updated workspace budget" : "Initial workspace budget"),
    allocations: buildAllocationDrafts(budgetState),
  };
}

function buildSpendFormState(budgetState: BudgetWorkspaceState): SpendFormState {
  return {
    category_key:
      budgetState.summary.category_summaries[0]?.category_key ??
      budgetState.summary.suggested_categories[0] ??
      "lodging",
    amount: "",
    source_context: "",
    merchant_name: "",
  };
}

function budgetRevision(budgetState: BudgetWorkspaceState, tripMode: string): string {
  const activeScenario = getActiveScenario(budgetState);
  const scenarioIds =
    budgetState.budget_plan?.scenario_budgets
      .map((scenario) => `${scenario.scenario_budget_id}@${scenario.saved_scenario_id ?? ""}`)
      .join(",") ?? "";
  return [
    budgetState.budget_plan?.budget_plan_id ?? "new-budget",
    budgetState.budget_plan?.updated_at ?? "",
    budgetState.versions[0]?.version_id ?? "",
    activeScenario?.scenario_budget_id ?? budgetState.summary.current_scenario_budget_id ?? "",
    activeScenario?.saved_scenario_id ?? "",
    scenarioIds,
    tripMode,
  ].join(":");
}

export function WorkspaceBudgetPanel({
  budgetState,
  tripMode,
  busyLabel,
  errorMessage,
  onRetryBudgetRefresh,
  onSaveBudget,
  onRecordSpend,
}: {
  budgetState: BudgetWorkspaceState;
  tripMode: string;
  busyLabel: string | null;
  errorMessage: string | null;
  onRetryBudgetRefresh?: () => Promise<void>;
  onSaveBudget: (payload: BudgetPlanUpsertPayload) => Promise<boolean | void>;
  onRecordSpend: (payload: ActualSpendEventUpsertPayload) => Promise<boolean | void>;
}) {
  const [budgetForm, setBudgetForm] = useState<BudgetFormState>(() =>
    buildBudgetFormState(budgetState, tripMode)
  );
  const [spendForm, setSpendForm] = useState<SpendFormState>(() =>
    buildSpendFormState(budgetState)
  );
  const [validationMessage, setValidationMessage] = useState<string | null>(null);
  const [refreshMessage, setRefreshMessage] = useState<string | null>(null);
  const [budgetDirty, setBudgetDirty] = useState(false);
  const [spendDirty, setSpendDirty] = useState(false);
  const budgetEditVersionRef = useRef(0);
  const spendEditVersionRef = useRef(0);
  const lastBudgetRevisionRef = useRef<string | null>(null);
  const activeScenario = getActiveScenario(budgetState);
  const persistedRevision = budgetRevision(budgetState, tripMode);
  const spendSyncedRevisionRef = useRef<string>(persistedRevision);
  const currentBudgetPlanId = budgetState.budget_plan?.budget_plan_id ?? null;
  const currentScenarioBudgetId = activeScenario?.scenario_budget_id ?? null;
  const currentSavedScenarioId = activeScenario?.saved_scenario_id ?? null;
  const currentUpdatedAt = budgetState.budget_plan?.updated_at ?? null;
  const formTargetsDifferentBudget =
    budgetForm.budgetPlanId !== currentBudgetPlanId ||
    budgetForm.scenarioBudgetId !== currentScenarioBudgetId ||
    budgetForm.savedScenarioId !== currentSavedScenarioId;
  const formRevisionIsStale =
    budgetForm.baseUpdatedAt !== currentUpdatedAt ||
    budgetForm.syncedRevision !== persistedRevision;
  const draftTargetsDifferentBudget = budgetDirty && formTargetsDifferentBudget;
  const draftRevisionIsStale = budgetDirty && formRevisionIsStale;

  useEffect(() => {
    const previousRevision = lastBudgetRevisionRef.current;
    const revisionChanged = previousRevision !== persistedRevision;
    lastBudgetRevisionRef.current = persistedRevision;

    if (!budgetDirty && budgetForm.syncedRevision !== persistedRevision) {
      setBudgetForm(buildBudgetFormState(budgetState, tripMode));
    }
    if (!spendDirty && spendSyncedRevisionRef.current !== persistedRevision) {
      spendSyncedRevisionRef.current = persistedRevision;
      setSpendForm(buildSpendFormState(budgetState));
    }
    if (!budgetDirty && !spendDirty) {
      if (revisionChanged) {
        setValidationMessage(null);
        setRefreshMessage(null);
      }
      return;
    }

    if (revisionChanged && previousRevision !== null) {
      if (draftTargetsDifferentBudget) {
        setRefreshMessage(
          "The active budget switched while you had unsaved edits. Load the latest budget before saving so your draft does not overwrite it."
        );
      } else if (draftRevisionIsStale) {
        setRefreshMessage(
          "A newer saved budget is available. Load the latest budget before saving so you do not overwrite newer changes."
        );
      } else if (spendDirty) {
        setRefreshMessage(
          "A newer saved budget is available. Your unsaved spend entry is still here."
        );
      } else {
        setRefreshMessage(null);
      }
    }
  }, [
    budgetDirty,
    budgetForm.syncedRevision,
    budgetState,
    draftRevisionIsStale,
    draftTargetsDifferentBudget,
    persistedRevision,
    spendDirty,
    tripMode,
  ]);

  function updateBudgetForm(updater: (current: BudgetFormState) => BudgetFormState) {
    budgetEditVersionRef.current += 1;
    setBudgetDirty(true);
    setBudgetForm(updater);
  }

  function updateSpendForm(updater: (current: SpendFormState) => SpendFormState) {
    spendEditVersionRef.current += 1;
    setSpendDirty(true);
    setSpendForm(updater);
  }

  function handleReloadLatestBudget() {
    budgetEditVersionRef.current += 1;
    setBudgetForm(buildBudgetFormState(budgetState, tripMode));
    setBudgetDirty(false);
    if (!spendDirty) {
      spendSyncedRevisionRef.current = persistedRevision;
      setSpendForm(buildSpendFormState(budgetState));
    } else {
      const availableCategories = budgetState.summary.category_summaries.map(
        (item) => item.category_key
      );
      if (
        availableCategories.length > 0 &&
        !availableCategories.includes(spendForm.category_key)
      ) {
        setSpendForm((current) => ({
          ...current,
          category_key: availableCategories[0],
        }));
      }
    }
    setValidationMessage(null);
    setRefreshMessage(null);
  }

  async function handleBudgetSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busyLabel !== null || onRetryBudgetRefresh) {
      return;
    }
    setValidationMessage(null);

    if (formTargetsDifferentBudget) {
      setValidationMessage(
        "The active budget changed since you started editing. Load the latest budget before saving."
      );
      return;
    }
    if (formRevisionIsStale) {
      setValidationMessage(
        "A newer saved budget revision is available. Load the latest budget before saving."
      );
      return;
    }

    const planCurrency = budgetForm.currency.trim().toUpperCase();
    const allocations = budgetForm.allocations
      .map((item) => ({
        category_key: item.category_key,
        label: item.label,
        planned_amount: Number(item.planned_amount),
        currency: planCurrency,
        flexibility: item.flexibility,
        notes: item.notes,
      }))
      .filter((item) => Number.isFinite(item.planned_amount) && item.planned_amount > 0);

    if (allocations.length === 0) {
      setValidationMessage("Add at least one positive category cap before saving the budget.");
      return;
    }

    const editedScenario = {
      scenario_budget_id: budgetForm.scenarioBudgetId,
      saved_scenario_id: budgetForm.savedScenarioId,
      title: budgetForm.scenarioTitle.trim(),
      summary: budgetForm.scenarioSummary,
      tags: budgetForm.scenarioTags,
      notes: budgetForm.scenarioNotes,
      allocations,
    };
    const existingScenarios = budgetState.budget_plan?.scenario_budgets ?? [];
    let replacedEditedScenario = false;
    const scenarioBudgets = existingScenarios.map((scenario) => {
      if (
        budgetForm.scenarioBudgetId !== null &&
        scenario.scenario_budget_id === budgetForm.scenarioBudgetId
      ) {
        replacedEditedScenario = true;
        return editedScenario;
      }
      return {
        scenario_budget_id: scenario.scenario_budget_id,
        saved_scenario_id: scenario.saved_scenario_id ?? null,
        title: scenario.title,
        summary: scenario.summary ?? "",
        tags: scenario.tags ?? [],
        notes: scenario.notes ?? [],
        allocations: scenario.allocations.map((item) => ({
          category_key: item.category_key,
          label: item.label,
          planned_amount: item.planned_amount,
          currency: planCurrency,
          flexibility: item.flexibility,
          notes: item.notes ?? [],
        })),
      };
    });
    if (!replacedEditedScenario) {
      scenarioBudgets.push(editedScenario);
    }

    const submitEditVersion = budgetEditVersionRef.current;
    const saved = await onSaveBudget({
      title: budgetForm.title.trim(),
      currency: planCurrency,
      current_scenario_budget_id: budgetForm.scenarioBudgetId,
      expected_updated_at: budgetForm.baseUpdatedAt,
      tags: budgetState.budget_plan?.tags ?? [],
      notes: budgetState.budget_plan?.notes ?? [],
      scenario_budgets: scenarioBudgets,
      summary: budgetForm.summary.trim(),
    });
    if (saved === false || budgetEditVersionRef.current !== submitEditVersion) {
      return;
    }
    setBudgetDirty(false);
    setRefreshMessage(null);
  }

  async function handleSpendSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setValidationMessage(null);

    const amount = Number(spendForm.amount);
    if (!Number.isFinite(amount) || amount <= 0) {
      setValidationMessage("Spend amount must be greater than zero.");
      return;
    }
    if (spendForm.source_context.trim().length === 0) {
      setValidationMessage("Add a short spend context so the event can be understood later.");
      return;
    }

    const submitEditVersion = spendEditVersionRef.current;
    const recorded = await onRecordSpend({
      category_key: spendForm.category_key,
      amount,
      currency:
        budgetState.budget_plan?.currency ??
        budgetState.summary.currency ??
        budgetForm.currency.trim().toUpperCase(),
      source_kind: "manual",
      source_context: spendForm.source_context.trim(),
      scenario_budget_id:
        activeScenario?.scenario_budget_id ?? budgetState.summary.current_scenario_budget_id,
      merchant_name: spendForm.merchant_name.trim(),
      notes: [],
    });
    if (recorded === false || spendEditVersionRef.current !== submitEditVersion) {
      return;
    }
    setSpendDirty(false);
    setRefreshMessage(null);
  }

  return (
    <section className="status-card budget-panel-card">
      <p className="status-label">Your own budget</p>
      <h2>Budget vs actual</h2>
      <p className="muted-copy">
        Optional. Set a cap per category and record what you actually spend during or after the
        trip. The approval packet itemises the prices above, and shows a cap you set here as
        your own budget.
      </p>
      {busyLabel ? <p className="muted-copy">{busyLabel}</p> : null}
      {errorMessage ? <p className="planner-inline-error">{errorMessage}</p> : null}
      {onRetryBudgetRefresh ? (
        <div className="planner-inline-notice">
          <p role="status">The latest budget could not be loaded. Your draft is still here.</p>
          <button
            className="budget-action-button"
            disabled={busyLabel !== null}
            onClick={onRetryBudgetRefresh}
            type="button"
          >
            Retry budget refresh
          </button>
        </div>
      ) : null}
      {validationMessage ? <p className="planner-inline-error">{validationMessage}</p> : null}
      {refreshMessage || draftTargetsDifferentBudget || draftRevisionIsStale ? (
        <div className="planner-inline-notice">
          {refreshMessage ? <p>{refreshMessage}</p> : null}
          {draftTargetsDifferentBudget || draftRevisionIsStale ? (
            <button
              className="budget-action-button"
              disabled={busyLabel !== null}
              onClick={handleReloadLatestBudget}
              type="button"
            >
              Load latest budget
            </button>
          ) : null}
        </div>
      ) : null}

      <dl className="budget-summary-grid">
        <div>
          <dt>Planned total</dt>
          <dd data-testid="budget-planned-total">
            {budgetState.summary.has_budget_plan
              ? formatCurrency(budgetState.summary.planned_total, budgetState.summary.currency)
              : "No budget set"}
          </dd>
        </div>
        <div>
          <dt>Actual total</dt>
          <dd>
            {budgetState.summary.spend_event_count > 0
              ? formatCurrency(budgetState.summary.actual_total, budgetState.summary.currency)
              : "Nothing recorded"}
          </dd>
        </div>
        <div>
          <dt>Remaining</dt>
          <dd data-testid="budget-remaining-total">
            {budgetState.summary.has_budget_plan
              ? formatCurrency(budgetState.summary.remaining_total, budgetState.summary.currency)
              : "No budget set"}
          </dd>
        </div>
        <div>
          <dt>Spend events</dt>
          <dd>{budgetState.summary.spend_event_count}</dd>
        </div>
      </dl>

      <div className="budget-layout">
        <form className="budget-form" onSubmit={handleBudgetSubmit}>
          <div className="budget-form-header">
            <label className="budget-field">
              <span>Budget title</span>
              <input
                aria-label="Budget title"
                value={budgetForm.title}
                onChange={(event) => {
                  updateBudgetForm((current) => ({ ...current, title: event.target.value }));
                }}
              />
            </label>

            <label className="budget-field">
              <span>Currency</span>
              <input
                aria-label="Currency"
                maxLength={3}
                value={budgetForm.currency}
                onChange={(event) => {
                  updateBudgetForm((current) => ({
                    ...current,
                    currency: event.target.value.toUpperCase(),
                  }));
                }}
              />
            </label>
          </div>

          <label className="budget-field">
            <span>Scenario label</span>
            <input
              aria-label="Scenario label"
              value={budgetForm.scenarioTitle}
              onChange={(event) => {
                updateBudgetForm((current) => ({ ...current, scenarioTitle: event.target.value }));
              }}
            />
          </label>

          <label className="budget-field">
            <span>Update summary</span>
            <input
              aria-label="Update summary"
              value={budgetForm.summary}
              onChange={(event) => {
                updateBudgetForm((current) => ({ ...current, summary: event.target.value }));
              }}
            />
          </label>

          <div className="budget-allocation-grid">
            {budgetForm.allocations.map((allocation) => (
              <label key={allocation.category_key} className="budget-field">
                <span>{allocation.label} cap</span>
                <input
                  aria-label={`${allocation.label} cap`}
                  inputMode="decimal"
                  type="number"
                  min="0"
                  step="0.01"
                  value={allocation.planned_amount}
                  onChange={(event) => {
                    updateBudgetForm((current) => ({
                      ...current,
                      allocations: current.allocations.map((item) =>
                        item.category_key === allocation.category_key
                          ? { ...item, planned_amount: event.target.value }
                          : item
                      ),
                    }));
                  }}
                />
              </label>
            ))}
          </div>

          <button
            className="budget-action-button"
            disabled={busyLabel !== null || Boolean(onRetryBudgetRefresh)}
            type="submit"
          >
            Save budget plan
          </button>
        </form>

        <form className="budget-form" onSubmit={handleSpendSubmit}>
          <label className="budget-field">
            <span>Spend category</span>
            <select
              aria-label="Spend category"
              value={spendForm.category_key}
              onChange={(event) => {
                updateSpendForm((current) => ({ ...current, category_key: event.target.value }));
              }}
            >
              {budgetState.summary.category_summaries.map((summary) => (
                <option key={summary.category_key} value={summary.category_key}>
                  {summary.label}
                </option>
              ))}
            </select>
          </label>

          <label className="budget-field">
            <span>Amount</span>
            <input
              aria-label="Amount"
              inputMode="decimal"
              type="number"
              min="0"
              step="0.01"
              value={spendForm.amount}
              onChange={(event) => {
                updateSpendForm((current) => ({ ...current, amount: event.target.value }));
              }}
            />
          </label>

          <label className="budget-field">
            <span>Spend context</span>
            <input
              aria-label="Spend context"
              value={spendForm.source_context}
              onChange={(event) => {
                updateSpendForm((current) => ({ ...current, source_context: event.target.value }));
              }}
            />
          </label>

          <label className="budget-field">
            <span>Merchant</span>
            <input
              aria-label="Merchant"
              value={spendForm.merchant_name}
              onChange={(event) => {
                updateSpendForm((current) => ({ ...current, merchant_name: event.target.value }));
              }}
            />
          </label>

          <button className="budget-action-button" disabled={busyLabel !== null} type="submit">
            Record spend event
          </button>
        </form>
      </div>

      <div className="budget-category-list">
        {budgetState.summary.category_summaries.map((summary) => (
          <article key={summary.category_key} className="budget-category-row">
            <div>
              <h3>{summary.label}</h3>
              <p className="muted-copy">{summary.flexibility.replace("_", " ")}</p>
            </div>
            <dl>
              <div>
                <dt>Plan</dt>
                <dd>{formatCurrency(summary.planned_amount, summary.currency)}</dd>
              </div>
              <div>
                <dt>Actual</dt>
                <dd>{formatCurrency(summary.actual_amount, summary.currency)}</dd>
              </div>
              <div>
                <dt>Remaining</dt>
                <dd>{formatCurrency(summary.remaining_amount, summary.currency)}</dd>
              </div>
            </dl>
          </article>
        ))}
      </div>

      <div className="decision-stack">
        {budgetState.spend_events.length === 0 ? (
          <p className="muted-copy">No actual spend has been recorded yet for this trip.</p>
        ) : (
          budgetState.spend_events.slice(0, 4).map((event) => (
            <article key={event.spend_event_id} className="decision-card">
              <h3>{event.source_context}</h3>
              <p>
                {formatCurrency(event.amount, event.currency)} in {titleCaseCategory(event.category_key)}
              </p>
              <p>{event.merchant_name || "Manual entry"}</p>
            </article>
          ))
        )}
      </div>
    </section>
  );
}
