import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PortalTravelerAnswersForm } from "./PortalTravelerAnswersForm";

describe("Portal traveler answers", () => {
  afterEach(() => {
    cleanup();
  });

  it("reopens the stored immutable handoff without replacement answers", async () => {
    const submit = vi.fn();
    render(<PortalTravelerAnswersForm disabled={false} prepared onSubmit={submit} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Reopen approver portal" }));
    expect(submit).toHaveBeenCalledWith();
    expect(screen.queryByLabelText("Destination ZIP")).toBeNull();
  });

  it("collects explicit answers and omits optional unknown facts", async () => {
    const submit = vi.fn();
    render(<PortalTravelerAnswersForm disabled={false} onSubmit={submit} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Send to my approver" }));
    expect(submit).not.toHaveBeenCalled();
    await user.type(screen.getByLabelText("Destination ZIP"), "20001");
    await user.type(screen.getByLabelText("Booking date"), "2026-12-01");
    await user.selectOptions(screen.getByLabelText("Fare evidence attached"), "false");
    await user.click(screen.getByRole("button", { name: "Send to my approver" }));
    expect(submit).toHaveBeenCalledWith({
      destination_zip: "20001",
      booking_date: "2026-12-01",
      fare_evidence_attached: "false",
    });
  });

  it("applies stacked form classes and wraps every field control inside a fieldset label", () => {
    render(<PortalTravelerAnswersForm disabled={false} onSubmit={vi.fn()} />);

    const form = screen.getByRole("form", { name: "Complete approver portal answers" });
    expect(form).toHaveClass("auth-form", "portal-answers-form");

    const fieldset = screen.getByRole("group", { name: "Approver portal details" });
    expect(form).toContainElement(fieldset);
    expect(fieldset).toHaveClass("portal-answers-fieldset");
    expect(fieldset.querySelector("legend")).toHaveTextContent("Approver portal details");

    const controls = fieldset.querySelectorAll("input, select");
    expect(controls).toHaveLength(7);
    for (const control of controls) {
      const label = control.closest("label");
      expect(label).not.toBeNull();
      expect(fieldset).toContainElement(label);
    }

    expect(screen.getByLabelText("Booking date")).toHaveAttribute("type", "date");
    expect(screen.getByLabelText("Selected flight fare (USD)")).toHaveAttribute("type", "number");
    expect(screen.getByLabelText("Lowest available fare (USD)")).toHaveAttribute("type", "number");
    expect(screen.getByLabelText("Flight duration (hours)")).toHaveAttribute("type", "number");

    const submitButton = screen.getByRole("button", { name: "Send to my approver" });
    expect(fieldset).toContainElement(submitButton);
    expect(submitButton).toHaveClass("primary-button");
  });

  it("disables the stacked fieldset when disabled is true", () => {
    render(<PortalTravelerAnswersForm disabled onSubmit={vi.fn()} />);

    const fieldset = screen.getByRole("group", { name: "Approver portal details" });
    expect(fieldset).toBeDisabled();
  });
});
