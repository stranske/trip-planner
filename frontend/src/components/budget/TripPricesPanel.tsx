import { useEffect, useState } from "react";

import type { TransportCategory, TripPriceComponent, TripPricesState } from "../../api/workspace";
import { formatInstantDate } from "../../lib/dates";
import { formatMoney } from "../../lib/money";

export type TripPricesPanelProps = {
  prices: TripPricesState | null;
  busy: boolean;
  errorMessage: string | null;
  /** Google Flights search for this trip, when it has an origin, destination and date. */
  fareSearchUrl?: string | null;
  onSave: (
    component: string,
    amount: number | null,
    currency: string,
    note: string,
    fareDetail?: FareDetail
  ) => void;
};

export type FareDetail = {
  transportCategory: TransportCategory | null;
  flightAmount: number | null;
  lowestAmount: number | null;
  lowestEvidenceUrl: string | null;
  evidenceAttested: boolean;
  cabinClass: string | null;
  flightHours: number | null;
  evidenceUrl: string | null;
};

const CABIN_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "economy", label: "Economy" },
  { value: "premium_economy", label: "Premium economy" },
  { value: "business", label: "Business" },
  { value: "first", label: "First" },
];

const FARE_COMPONENT = "transport";

function sourceLine(component: TripPriceComponent): string | null {
  if (component.price_source == null) {
    return null;
  }
  const captured = formatInstantDate(component.price_source.captured_at);
  return `Entered by ${component.price_source.attributed_to} on ${captured}`;
}

export function TripPricesPanel({
  prices,
  busy,
  errorMessage,
  fareSearchUrl = null,
  onSave,
}: TripPricesPanelProps) {
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [transportCategory, setTransportCategory] = useState<TransportCategory | "">("");
  const [flightAmount, setFlightAmount] = useState("");
  const [lowestFare, setLowestFare] = useState("");
  const [lowestEvidenceUrl, setLowestEvidenceUrl] = useState("");
  const [evidenceAttested, setEvidenceAttested] = useState(false);
  const [cabinClass, setCabinClass] = useState("");
  const [flightHours, setFlightHours] = useState("");
  const [evidenceUrl, setEvidenceUrl] = useState("");

  // Re-seed the inputs whenever saved prices arrive, so the fields show what is stored
  // rather than whatever was last typed.
  useEffect(() => {
    if (prices == null) {
      return;
    }
    setDrafts(
      Object.fromEntries(
        prices.components.map((component) => [
          component.component,
          component.typical_amount == null ? "" : String(component.typical_amount),
        ])
      )
    );
    setNotes(
      Object.fromEntries(
        prices.components.map((component) => [component.component, component.note])
      )
    );
    const fare = prices.components.find((component) => component.component === FARE_COMPONENT);
    setTransportCategory(fare?.transport_category ?? "");
    setFlightAmount(fare?.flight_amount == null ? "" : String(fare.flight_amount));
    setLowestFare(fare?.lowest_amount == null ? "" : String(fare.lowest_amount));
    setLowestEvidenceUrl(fare?.lowest_evidence_url ?? "");
    setEvidenceAttested(Boolean(fare?.evidence_attested));
    setCabinClass(fare?.cabin_class ?? "");
    setFlightHours(fare?.flight_hours == null ? "" : String(fare.flight_hours));
    setEvidenceUrl(fare?.evidence_url ?? "");
  }, [prices]);

  if (prices == null) {
    return (
      <section className="status-card">
        <p className="status-label">Trip cost</p>
        <p className="muted-copy">Loading the prices recorded for this trip…</p>
      </section>
    );
  }

  return (
    <section className="status-card" aria-label="Trip cost">
      <p className="status-label">Trip cost</p>
      <h2>What this trip costs</h2>
      <p className="field-hint">
        This planner does not have a pricing source connected yet, so it will not show you a
        figure it cannot stand behind. Enter the amounts you already have — from your
        corporate booking tool, an airline site, a quote — and they appear on the approval
        packet attributed to you.
      </p>

      {errorMessage != null ? (
        <p className="form-error" role="alert" data-testid="trip-prices-error">
          {errorMessage}
        </p>
      ) : null}

      <dl className="workspace-meta">
        <div>
          <dt>Total</dt>
          <dd data-testid="trip-prices-total">
            {formatMoney(prices.total)}
            {prices.total != null ? (
              <span className="muted-copy">
                {" "}
                — entered by {prices.total.price_source.attributed_to}
              </span>
            ) : null}
          </dd>
        </div>
        <div>
          <dt>Still unpriced</dt>
          {/* The blocking quantity and the drainable quantity in the same place: a panel
              that only reports what is missing reads as broken, not as awaiting input. */}
          <dd data-testid="trip-prices-unpriced-count">
            {prices.unpriced_component_count} of {prices.components.length} — enter a figure
            below to reduce this
          </dd>
        </div>
      </dl>

      <ul className="trip-price-list">
        {prices.components.map((component) => {
          const attribution = sourceLine(component);
          return (
            <li key={component.component} className="trip-price-row">
              <label htmlFor={`trip-price-${component.component}`}>{component.label}</label>
              <input
                id={`trip-price-${component.component}`}
                type="number"
                min="0"
                step="0.01"
                inputMode="decimal"
                placeholder="Not priced"
                value={drafts[component.component] ?? ""}
                disabled={busy}
                onChange={(event) =>
                  setDrafts((current) => ({
                    ...current,
                    [component.component]: event.target.value,
                  }))
                }
              />
              <span className="muted-copy" data-testid={`trip-price-currency-${component.component}`}>
                {component.currency}
              </span>
              <input
                type="text"
                aria-label={`Where the ${component.label} figure came from`}
                placeholder="Where did this come from?"
                value={notes[component.component] ?? ""}
                disabled={busy}
                onChange={(event) =>
                  setNotes((current) => ({
                    ...current,
                    [component.component]: event.target.value,
                  }))
                }
              />
              <button
                type="button"
                disabled={busy}
                aria-label={`${component.typical_amount == null ? "Save" : "Update"} ${component.label}`}
                onClick={() => {
                  const raw = (drafts[component.component] ?? "").trim();
                  const lowestRaw = lowestFare.trim();
                  const hasFlightDetails = transportCategory !== "ground";
                  onSave(
                    component.component,
                    raw === "" ? null : Number(raw),
                    component.currency,
                    notes[component.component] ?? "",
                    component.component === FARE_COMPONENT
                      ? {
                          transportCategory: transportCategory || null,
                          flightAmount: transportCategory === "mixed" && flightAmount !== ""
                            ? Number(flightAmount)
                            : null,
                          lowestAmount: hasFlightDetails && lowestRaw !== "" ? Number(lowestRaw) : null,
                          lowestEvidenceUrl: hasFlightDetails ? lowestEvidenceUrl.trim() || null : null,
                          evidenceAttested: hasFlightDetails && evidenceAttested,
                          cabinClass: hasFlightDetails ? cabinClass || null : null,
                          flightHours: hasFlightDetails && flightHours !== "" ? Number(flightHours) : null,
                          evidenceUrl: hasFlightDetails ? evidenceUrl.trim() || null : null,
                        }
                      : undefined
                  );
                }}
              >
                {component.typical_amount == null ? "Save" : "Update"}
              </button>
              {component.typical_amount != null ? (
                <button
                  type="button"
                  className="link-button"
                  disabled={busy}
                  aria-label={`Remove ${component.label}`}
                  onClick={() => onSave(component.component, null, component.currency, "")}
                >
                  Remove
                </button>
              ) : null}
              {component.component === FARE_COMPONENT ? (
                <div className="trip-price-fare-detail">
                  <label htmlFor="trip-price-transport-category">What does this amount cover?</label>
                  <select
                    id="trip-price-transport-category"
                    value={transportCategory}
                    disabled={busy}
                    onChange={(event) => setTransportCategory(event.target.value as TransportCategory | "")}
                  >
                    <option value="">Choose a travel mode</option>
                    <option value="air">Flights only</option>
                    <option value="ground">Ground travel only</option>
                    <option value="mixed">Flights and ground travel</option>
                  </select>
                  {transportCategory === "mixed" ? (
                    <>
                      <label htmlFor="trip-price-flight-amount">Airfare included in the transport total</label>
                      <input
                        id="trip-price-flight-amount"
                        type="number"
                        min="0"
                        step="0.01"
                        inputMode="decimal"
                        value={flightAmount}
                        disabled={busy}
                        onChange={(event) => setFlightAmount(event.target.value)}
                      />
                    </>
                  ) : null}
                </div>
              ) : null}
              {component.component === FARE_COMPONENT && transportCategory !== "ground" ? (
                <div className="trip-price-fare-detail">
                  {fareSearchUrl ? (
                    <p className="field-hint" data-testid="fare-search-link">
                      <a href={fareSearchUrl} target="_blank" rel="noopener noreferrer">
                        Find fares for this trip on Google Flights
                      </a>{" "}
                      (opens in a new tab).
                    </p>
                  ) : null}
                  <label htmlFor="trip-price-fare-link">Link to the fare you chose</label>
                  <input
                    id="trip-price-fare-link"
                    type="url"
                    inputMode="url"
                    placeholder="https://www.google.com/travel/flights/…"
                    value={evidenceUrl}
                    disabled={busy}
                    onChange={(event) => setEvidenceUrl(event.target.value)}
                  />
                  <label htmlFor="trip-price-lowest-fare">
                    Lowest fare you found for the same journey
                  </label>
                  <input
                    id="trip-price-lowest-fare"
                    type="number"
                    min="0"
                    step="0.01"
                    inputMode="decimal"
                    placeholder="Optional"
                    value={lowestFare}
                    disabled={busy}
                    onChange={(event) => setLowestFare(event.target.value)}
                  />
                  <label htmlFor="trip-price-comparison-link">Link to the separate comparison fare</label>
                  <input
                    id="trip-price-comparison-link"
                    type="url"
                    inputMode="url"
                    value={lowestEvidenceUrl}
                    disabled={busy}
                    onChange={(event) => setLowestEvidenceUrl(event.target.value)}
                  />
                  <label htmlFor="trip-price-cabin">Cabin booked</label>
                  <select
                    id="trip-price-cabin"
                    value={cabinClass}
                    disabled={busy}
                    onChange={(event) => setCabinClass(event.target.value)}
                  >
                    <option value="">Not given</option>
                    {CABIN_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                  <label htmlFor="trip-price-flight-hours">Longest flight, in hours</label>
                  <input
                    id="trip-price-flight-hours"
                    type="number"
                    min="0"
                    max="30"
                    step="0.25"
                    inputMode="decimal"
                    placeholder="From your itinerary"
                    value={flightHours}
                    disabled={busy}
                    onChange={(event) => setFlightHours(event.target.value)}
                  />
                  <label className="trip-price-attest">
                    <input
                      type="checkbox"
                      checked={evidenceAttested}
                      disabled={busy}
                      onChange={(event) => setEvidenceAttested(event.target.checked)}
                    />
                    I have a screenshot or other fare evidence to give my approver
                  </label>
                  <p className="field-hint">
                    Travel policy compares your chosen fare with the lowest fare you can document separately.
                  </p>
                </div>
              ) : null}
              <p className="field-hint" data-testid={`trip-price-source-${component.component}`}>
                {attribution ??
                  (component.component === "other"
                    ? "No source has priced this yet. Enter 0 if there are none, so the trip counts as fully priced."
                    : "No source has priced this yet.")}
              </p>
            </li>
          );
        })}
      </ul>
      <p className="field-hint">
        Clearing a figure removes it entirely. A stale number on an approval request is no
        better than an invented one.
      </p>
    </section>
  );
}
