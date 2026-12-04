import type { RuntimeScenarioComparison, SavedScenarioRecord } from "../../api/workspace";
import { formatMoney } from "../../lib/money";
import { NOT_MEASURED, formatTransferDelta } from "../../lib/metrics";

type ComparisonScenario = RuntimeScenarioComparison["scenarios"][number];

function formatMetricValue(
  axisKey: string,
  scenario: ComparisonScenario
): string {
  if (axisKey === "estimated_total") {
    return formatMoney(scenario.metrics.estimated_total);
  }

  if (axisKey === "score") {
    return scenario.metrics.score.toFixed(2);
  }

  if (axisKey === "travel_minutes") {
    return `${scenario.metrics.travel_minutes} min`;
  }

  if (axisKey === "transfers") {
    return scenario.metrics.transfers == null ? NOT_MEASURED : `${scenario.metrics.transfers}`;
  }

  return "Unavailable";
}

function formatScenarioDelta(
  axisKey: string,
  delta: NonNullable<ComparisonScenario["delta"]>
): string {
  if (axisKey === "score") {
    return `${delta.score_delta >= 0 ? "+" : ""}${delta.score_delta.toFixed(2)}`;
  }
  if (axisKey === "travel_minutes") {
    return `${delta.travel_minutes_delta >= 0 ? "+" : ""}${delta.travel_minutes_delta} min`;
  }
  if (axisKey === "transfers") {
    return formatTransferDelta(delta.transfers_delta);
  }
  if (axisKey === "estimated_total") {
    if (delta.estimated_total_delta == null) {
      return "Pending";
    }
    return `${delta.estimated_total_delta >= 0 ? "+" : ""}${delta.estimated_total_delta.toFixed(0)}`;
  }
  return "0";
}

function findSavedScenarioDetails(
  savedScenarios: SavedScenarioRecord[],
  scenarioId: string
): { label: string; title: string; summary: string } | null {
  for (const savedScenario of savedScenarios) {
    const activeVersion =
      savedScenario.versions.find((version) => version.version_id === savedScenario.current_version_id) ??
      savedScenario.versions[0];
    if (
      activeVersion &&
      activeVersion.snapshot_refs.itinerary_scenario_id === scenarioId
    ) {
      return {
        label: activeVersion.label,
        title: activeVersion.title,
        summary: activeVersion.summary,
      };
    }
  }
  return null;
}

export function ScenarioComparison({
  comparison,
  savedScenarios,
  selectedScenarioId,
  onSelectScenario,
  onReopenRoute,
  reopenDisabled = false,
}: {
  comparison: RuntimeScenarioComparison;
  savedScenarios: SavedScenarioRecord[];
  selectedScenarioId: string | null;
  onSelectScenario: (scenarioId: string) => void;
  onReopenRoute: (optionId: string) => void;
  reopenDisabled?: boolean;
}) {
  const leadScenario =
    comparison.scenarios.find(
      (scenario) => scenario.state !== "rejected" && scenario.scenario_id === comparison.lead_scenario_id
    ) ?? null;
  const selectedScenario =
    comparison.scenarios.find((scenario) => scenario.scenario_id === selectedScenarioId) ??
    leadScenario;
  const secondaryScenario =
    selectedScenario?.scenario_id === leadScenario?.scenario_id
      ? comparison.scenarios.find((scenario) => scenario.scenario_id !== leadScenario?.scenario_id) ?? null
      : selectedScenario;
  const comparisonCandidates = [
    leadScenario,
    selectedScenario,
    secondaryScenario,
    ...comparison.scenarios,
  ];
  const comparedScenarios = comparisonCandidates.filter(
    (scenario, index, scenarios): scenario is ComparisonScenario =>
      scenario !== null &&
      scenarios.findIndex((candidate) => candidate?.scenario_id === scenario.scenario_id) === index
  ).slice(0, 4);

  if (comparison.scenarios.length === 0) {
    return (
      <section className="status-card">
        <p className="status-label">Scenario comparison</p>
        <h2>Nothing to compare yet</h2>
        <p className="muted-copy">No route has been measured for this trip yet.</p>
      </section>
    );
  }

  return (
    <section className="status-card">
      <p className="status-label">Scenario comparison</p>
      <h2>{leadScenario ? comparison.title : "No active route"}</h2>
      <p>{leadScenario ? comparison.summary : "Reopen a rejected route to compare it again."}</p>
      <div className="map-scenario-toggle" aria-label="Saved scenario comparison choices">
        {comparison.scenarios.map((scenario) => (
          <button
            key={scenario.scenario_id}
            type="button"
            className={`map-toggle-chip${
              scenario.scenario_id === selectedScenario?.scenario_id ? " map-toggle-chip-active" : ""
            }`}
            aria-pressed={scenario.scenario_id === selectedScenario?.scenario_id}
            onClick={() => onSelectScenario(scenario.scenario_id)}
          >
            Compare {scenario.rank}. {scenario.title}
          </button>
        ))}
      </div>
      <div className="scenario-stack">
        {comparedScenarios.map((scenario) => {
          const savedScenarioDetails = findSavedScenarioDetails(savedScenarios, scenario.scenario_id);
          const rejected = scenario.state === "rejected";
          return (
            <article
              key={scenario.scenario_id}
              className={`scenario-card${
                scenario.scenario_id === selectedScenario?.scenario_id ? " scenario-card-active" : ""
              }`}
            >
              <p className="scenario-kicker">
                {rejected
                  ? "rejected"
                  : scenario.scenario_id === leadScenario?.scenario_id
                    ? "baseline"
                    : savedScenarioDetails?.label ?? scenario.status}
              </p>
              <h3>{savedScenarioDetails?.title ?? scenario.title}</h3>
              <p>{savedScenarioDetails?.summary ?? scenario.summary}</p>
              <p className="muted-copy">{scenario.comparison_note}</p>
              <dl className="workspace-meta scenario-card-metrics">
                <div>
                  <dt>Time</dt>
                  <dd>{formatMetricValue("travel_minutes", scenario)}</dd>
                </div>
                <div>
                  <dt>Transfers</dt>
                  <dd>{formatMetricValue("transfers", scenario)}</dd>
                </div>
                <div>
                  <dt>Indicative cost</dt>
                  <dd>{formatMetricValue("estimated_total", scenario)}</dd>
                </div>
              </dl>
              {rejected ? (
                <button
                  type="button"
                  className="map-toggle-chip"
                  disabled={reopenDisabled}
                  onClick={() => onReopenRoute(scenario.route_option_id ?? scenario.scenario_id)}
                >
                  Reopen {scenario.title}
                </button>
              ) : null}
            </article>
          );
        })}
      </div>
      <div className="decision-stack" aria-label="Scenario comparison metrics">
        {comparison.comparison_axes.map((axis) => (
          <article key={axis.key} className="decision-card">
            <h3>{axis.label}</h3>
            {comparedScenarios.map((scenario) => (
              <p key={`${axis.key}-${scenario.scenario_id}`}>
                {scenario.title}: {formatMetricValue(axis.key, scenario)}
                {scenario.scenario_id === leadScenario?.scenario_id
                  ? " (lead)"
                  : leadScenario && scenario.delta
                    ? ` (${formatScenarioDelta(axis.key, scenario.delta)} vs lead)`
                    : null}
              </p>
            ))}
          </article>
        ))}
        {selectedScenario ? (
          <article className="decision-card">
            <h3>Selected scenario highlights</h3>
            <ul className="focus-area-list">
              {selectedScenario.highlights.slice(0, 3).map((highlight) => (
                <li key={highlight}>{highlight}</li>
              ))}
            </ul>
          </article>
        ) : null}
      </div>
    </section>
  );
}
