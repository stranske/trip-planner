/**
 * Drives the panel the way a traveller does: type a figure, save it, see it attributed.
 */

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { TripPricesState } from "../../api/workspace";
import { TripPricesPanel } from "./TripPricesPanel";

afterEach(() => {
  cleanup();
});

const EMPTY: TripPricesState = {
  components: [
    { component: "transport", label: "Flights and ground travel", currency: "USD", typical_amount: null, note: "", price_source: null },
    { component: "lodging", label: "Accommodation", currency: "USD", typical_amount: null, note: "", price_source: null },
  ],
  total: null,
  priced_component_count: 0,
  unpriced_component_count: 2,
};

const PRICED: TripPricesState = {
  components: [
    {
      component: "transport",
      label: "Flights and ground travel",
      currency: "USD",
      typical_amount: 486,
      note: "United.com",
      price_source: { kind: "manual", attributed_to: "Dana Chen", captured_at: "2026-09-21T10:00:00+00:00" },
    },
    { component: "lodging", label: "Accommodation", currency: "USD", typical_amount: null, note: "", price_source: null },
  ],
  total: {
    typical_amount: 486,
    currency: "USD",
    price_source: { kind: "manual", attributed_to: "Dana Chen", captured_at: "2026-09-21T10:00:00+00:00" },
  },
  priced_component_count: 1,
  unpriced_component_count: 1,
};

describe("TripPricesPanel", () => {
  it("shows no figure, and says what would supply one", () => {
    render(<TripPricesPanel prices={EMPTY} busy={false} errorMessage={null} onSave={vi.fn()} />);

    expect(screen.getByTestId("trip-prices-total")).toHaveTextContent("Not priced");
    expect(screen.getByTestId("trip-prices-total").textContent).not.toMatch(/\$0\b/);
    // Blocking quantity and drainable quantity in the same place.
    expect(screen.getByTestId("trip-prices-unpriced-count")).toHaveTextContent("2 of 2");
    expect(screen.getByTestId("trip-prices-unpriced-count")).toHaveTextContent("enter a figure");
  });

  it("sends the typed amount for the right component", async () => {
    const onSave = vi.fn();
    render(<TripPricesPanel prices={EMPTY} busy={false} errorMessage={null} onSave={onSave} />);

    fireEvent.change(screen.getByLabelText("Flights and ground travel"), {
      target: { value: "486" },
    });
    fireEvent.change(screen.getByLabelText("Where the Flights and ground travel figure came from"), {
      target: { value: "United.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save Flights and ground travel" }));

    await waitFor(() => {
      expect(onSave).toHaveBeenCalledWith("transport", 486, "USD", "United.com", {
        transportCategory: null,
        flightAmount: null,
        lowestAmount: null,
        lowestEvidenceUrl: null,
        evidenceAttested: false,
        cabinClass: null,
        flightHours: null,
        evidenceUrl: null,
      });
    });
  });

  it("names who entered a saved figure", () => {
    render(<TripPricesPanel prices={PRICED} busy={false} errorMessage={null} onSave={vi.fn()} />);

    expect(screen.getByTestId("trip-prices-total")).toHaveTextContent("$486");
    expect(screen.getByTestId("trip-prices-total")).toHaveTextContent("Dana Chen");
    expect(screen.getByTestId("trip-price-source-transport")).toHaveTextContent(
      "Entered by Dana Chen on September 21, 2026"
    );
    expect(screen.getByTestId("trip-price-source-lodging")).toHaveTextContent(
      "No source has priced this yet."
    );
  });

  it("withdraws a figure entirely rather than zeroing it", async () => {
    const onSave = vi.fn();
    render(<TripPricesPanel prices={PRICED} busy={false} errorMessage={null} onSave={onSave} />);

    fireEvent.click(screen.getByRole("button", { name: "Remove Flights and ground travel" }));

    await waitFor(() => {
      // null withdraws; 0 would assert the leg is free, which nobody said.
      expect(onSave).toHaveBeenCalledWith("transport", null, "USD", "");
    });
  });

  it("clearing the field withdraws rather than saving zero", async () => {
    const onSave = vi.fn();
    render(<TripPricesPanel prices={PRICED} busy={false} errorMessage={null} onSave={onSave} />);

    fireEvent.change(screen.getByLabelText("Flights and ground travel"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Update Flights and ground travel" }));

    await waitFor(() => {
      expect(onSave).toHaveBeenCalledWith("transport", null, "USD", "United.com", {
        transportCategory: null,
        flightAmount: null,
        lowestAmount: null,
        lowestEvidenceUrl: null,
        evidenceAttested: false,
        cabinClass: null,
        flightHours: null,
        evidenceUrl: null,
      });
    });
  });

  it("saves the air portion and the separate comparison evidence with a mixed total", async () => {
    const onSave = vi.fn();
    render(<TripPricesPanel prices={EMPTY} busy={false} errorMessage={null} onSave={onSave} />);

    fireEvent.change(screen.getByLabelText("Flights and ground travel"), { target: { value: "620" } });
    fireEvent.change(screen.getByLabelText("What does this amount cover?"), { target: { value: "mixed" } });
    fireEvent.change(screen.getByLabelText("Airfare included in the transport total"), {
      target: { value: "486" },
    });
    fireEvent.change(screen.getByLabelText("Lowest fare you found for the same journey"), {
      target: { value: "470" },
    });
    fireEvent.change(screen.getByLabelText("Link to the separate comparison fare"), {
      target: { value: "https://fares.example/alternate" },
    });
    fireEvent.click(
      screen.getByLabelText("I have a screenshot or other fare evidence to give my approver")
    );
    fireEvent.change(screen.getByLabelText("Cabin booked"), { target: { value: "economy" } });
    fireEvent.change(screen.getByLabelText("Longest flight, in hours"), { target: { value: "4.5" } });
    fireEvent.click(screen.getByRole("button", { name: "Save Flights and ground travel" }));

    await waitFor(() => {
      expect(onSave).toHaveBeenCalledWith("transport", 620, "USD", "", {
        transportCategory: "mixed",
        flightAmount: 486,
        lowestAmount: 470,
        lowestEvidenceUrl: "https://fares.example/alternate",
        evidenceAttested: true,
        cabinClass: "economy",
        flightHours: 4.5,
        evidenceUrl: null,
      });
    });
  });

  it("offers fare detail only on the flights row", () => {
    render(<TripPricesPanel prices={EMPTY} busy={false} errorMessage={null} onSave={vi.fn()} />);
    expect(screen.getAllByLabelText("Lowest fare you found for the same journey")).toHaveLength(1);
  });

  it("names every save button after its item, so a screen reader can tell them apart (issue 1843)", () => {
    const four: TripPricesState = {
      ...EMPTY,
      components: [
        ...EMPTY.components,
        { component: "activities", label: "Meals and activities", currency: "USD", typical_amount: null, note: "", price_source: null },
        { component: "other", label: "Other costs", currency: "USD", typical_amount: null, note: "", price_source: null },
      ],
      unpriced_component_count: 4,
    };
    render(<TripPricesPanel prices={four} busy={false} errorMessage={null} onSave={vi.fn()} />);

    const names = screen
      .getAllByRole("button")
      .map((button) => button.getAttribute("aria-label") ?? button.textContent ?? "");
    expect(names).toEqual([
      "Save Flights and ground travel",
      "Save Accommodation",
      "Save Meals and activities",
      "Save Other costs",
    ]);
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    expect(screen.getByTestId("trip-price-source-other")).toHaveTextContent("Enter 0 if there are none");
  });

  it("links to the trip's Google Flights search and saves the pasted fare link", async () => {
    const onSave = vi.fn();
    const url =
      "https://www.google.com/travel/flights?q=Flights%20to%20Chicago%20from%20Seattle%20on%202026-10-05%20through%202026-10-07";
    render(
      <TripPricesPanel prices={EMPTY} busy={false} errorMessage={null} fareSearchUrl={url} onSave={onSave} />
    );

    const link = screen.getByRole("link", { name: "Find fares for this trip on Google Flights" });
    expect(link).toHaveAttribute("href", url);
    expect(link).toHaveAttribute("target", "_blank");

    fireEvent.change(screen.getByLabelText("Flights and ground travel"), { target: { value: "486" } });
    fireEvent.change(screen.getByLabelText("Link to the fare you chose"), {
      target: { value: " https://www.google.com/travel/flights/booking?tfs=abc " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save Flights and ground travel" }));

    await waitFor(() => {
      expect(onSave).toHaveBeenCalledWith(
        "transport",
        486,
        "USD",
        "",
        expect.objectContaining({ evidenceUrl: "https://www.google.com/travel/flights/booking?tfs=abc" })
      );
    });
  });

  it("offers no search link when the trip cannot be searched", () => {
    render(<TripPricesPanel prices={EMPTY} busy={false} errorMessage={null} onSave={vi.fn()} />);
    expect(screen.queryByTestId("fare-search-link")).toBeNull();
  });

  it("shows and preserves a non-USD component currency when editing", async () => {
    const onSave = vi.fn();
    const eurPrices: TripPricesState = {
      ...PRICED,
      components: [{ ...PRICED.components[0], currency: "EUR" }, PRICED.components[1]],
      total: { ...PRICED.total!, currency: "EUR" },
    };
    render(<TripPricesPanel prices={eurPrices} busy={false} errorMessage={null} onSave={onSave} />);

    expect(screen.getByTestId("trip-price-currency-transport")).toHaveTextContent("EUR");
    fireEvent.click(screen.getByRole("button", { name: "Update Flights and ground travel" }));

    await waitFor(() => {
      expect(onSave).toHaveBeenCalledWith(
        "transport",
        486,
        "EUR",
        "United.com",
        expect.any(Object)
      );
    });
  });
});
