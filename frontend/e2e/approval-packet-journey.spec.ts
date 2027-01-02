/**
 * Policy-to-approval-packet browser canary (simulated TPP transport).
 *
 * Covered: signup, business trip creation with origin, entered prices, native policy
 * submission through the live backend + local HTTP TPP stub, approval packet rendering,
 * print/export, and printable PDF text verification.
 *
 * Regression anchor: the packet DOM is mounted from WorkspacePage when
 * showApprovalPacket is true (ApprovalPacket at Policy tab). Removing that mount
 * makes getByTestId("approval-packet-document") fail here.
 */
import { execSync } from "node:child_process";
import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test, type Page } from "@playwright/test";

const require = createRequire(import.meta.url);
const pdfParse = require("pdf-parse/lib/pdf-parse.js") as (buffer: Buffer) => Promise<{ text: string }>;

const TRIP_TITLE = "Canary Denver client briefing";
const TRIP_ORIGIN = "Chicago";
const TRIP_DESTINATION = "Denver";
const FARE_AMOUNT = "486";
const LOWEST_FARE = "486";
const FARE_TEXT = "$486";
const VERDICT_TEXT = "Passed the travel policy check";
const WORKSPACE_NAVIGATION_TEXT = ["Compare", "Notebook"];

const JOURNEY_ID = "approval-packet-journey";
const RESULT_BASENAME = "approval-packet-browser-result.json";
const PDF_BASENAME = "approval-packet-print.pdf";
const SCHEMA_VERSION = 1;

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const ARTIFACT_DIR =
  process.env.TRIP_PLANNER_CANARY_ARTIFACT_DIR ?? "/tmp/trip-planner-two-trip-canary-artifacts";

function isoDate(daysFromToday: number): string {
  const value = new Date();
  value.setUTCDate(value.getUTCDate() + daysFromToday);
  return value.toISOString().slice(0, 10);
}

function resolveGitCommit(): string {
  const fromCi = process.env.GITHUB_SHA?.trim();
  if (fromCi) {
    return fromCi;
  }
  return execSync("git rev-parse HEAD", { cwd: REPO_ROOT, encoding: "utf8" }).trim();
}

function writeBrowserCanaryResult(payload: Record<string, unknown>): void {
  fs.mkdirSync(ARTIFACT_DIR, { recursive: true });
  fs.writeFileSync(path.join(ARTIFACT_DIR, RESULT_BASENAME), `${JSON.stringify(payload, null, 2)}\n`);
}

async function signUp(page: Page): Promise<void> {
  const uniqueEmail = `approval-packet-canary-${Date.now()}@example.com`;
  await page.goto("/signup");
  await page.getByLabel("Display name", { exact: true }).fill("Approval Packet Canary");
  await page.getByLabel("Email", { exact: true }).fill(uniqueEmail);
  await page.getByLabel("Password", { exact: true }).fill("canary-password-2026");
  await page.getByRole("button", { name: "Create account", exact: true }).click();
  await expect(page).toHaveURL(/\/trips$/);
}

async function createBusinessTrip(page: Page): Promise<void> {
  await page.goto("/trips/new");
  await page.getByRole("radio", { name: "Business trip" }).check();
  await page.getByLabel("Trip name", { exact: true }).fill(TRIP_TITLE);
  await page
    .getByLabel("Business purpose", { exact: true })
    .fill("Two-day client briefing with one travel day on each side.");
  await page.getByLabel("Travelling from", { exact: true }).fill(TRIP_ORIGIN);
  await page.getByLabel("Destinations", { exact: true }).fill(TRIP_DESTINATION);
  await page.getByLabel("First day of travel", { exact: true }).fill(isoDate(45));
  await page.getByLabel("Last day of travel", { exact: true }).fill(isoDate(47));
  await page.getByLabel("Trip length (days)", { exact: true }).fill("3");
  await page.locator('select[name="travelerKind"]').selectOption("solo");
  await page.getByLabel("Number of travellers", { exact: true }).fill("1");
  await page
    .getByLabel("Anything the planner should know", { exact: true })
    .fill("Economy airfare and central lodging with manager review.");
  await page.getByRole("button", { name: "Create trip", exact: true }).click();
  await expect(page).toHaveURL(/\/workspace\/trip-/);
  await expect(page.getByRole("heading", { name: TRIP_TITLE, exact: true }).first()).toBeVisible();
}

test("policy (check -> native submit -> approval packet print (real frontend/backend + local HTTP TPP stub verifies packet renders trip title, fare, verdict, and triggers window.print)", async ({
  page,
}) => {
  const journeyTestTitle =
    "policy (check -> native submit -> approval packet print (real frontend/backend + local HTTP TPP stub verifies packet renders trip title, fare, verdict, and triggers window.print)";

  let outcome: "pass" | "fail" = "fail";
  let printInvoked = false;
  let pdfVerified = false;
  let pdfWritten = false;
  let documentAssertions = {
    contains_trip_title: false,
    contains_fare: false,
    contains_verdict: false,
    excludes_print_controls: false,
    excludes_workspace_navigation: false,
  };

  try {
    await signUp(page);
    await createBusinessTrip(page);

    await page.getByRole("tab", { name: "Budget", exact: true }).click();
    await page.getByLabel("Flights and ground travel", { exact: true }).fill(FARE_AMOUNT);
    await page
      .getByLabel("Lowest fare you found for the same journey", { exact: true })
      .fill(LOWEST_FARE);
    await page.getByRole("button", { name: "Save Flights and ground travel", exact: true }).click();
    await expect(page.getByText(/\$486\b/)).toBeVisible();

    await page.getByRole("tab", { name: "Policy", exact: true }).click();
    await page.getByRole("button", { name: "Submit for approval", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Policy compliant" })).toBeVisible({
      timeout: 45_000,
    });
    await expect(page.getByText(/Policy check completed:/)).toBeVisible();

    const printButton = page.getByRole("button", {
      name: "Open approval packet from Policy tab",
      exact: true,
    });
    await expect(printButton).toBeEnabled();
    await printButton.click();

    const packet = page.getByTestId("approval-packet-document");
    await expect(packet).toBeVisible();
    await expect(packet.getByRole("heading", { level: 2, name: TRIP_TITLE })).toBeVisible();
    await expect(packet.getByTestId("approval-packet-journey")).toContainText(
      `${TRIP_ORIGIN} → ${TRIP_DESTINATION}`,
    );
    await expect(packet.getByTestId("approval-packet-trip-cost")).toContainText("$486");
    await expect(packet.getByTestId("approval-packet-verdict")).toContainText(VERDICT_TEXT);

    await page.evaluate(() => {
      window.print = () => {
        (window as unknown as { __canaryPrintInvoked?: boolean }).__canaryPrintInvoked = true;
      };
    });
    await packet.getByRole("button", { name: "Print / Export", exact: true }).click();
    printInvoked = await page.evaluate(
      () => (window as unknown as { __canaryPrintInvoked?: boolean }).__canaryPrintInvoked === true,
    );
    expect(printInvoked).toBe(true);

    await page.emulateMedia({ media: "print" });
    const pdfBuffer = await page.pdf({ format: "Letter", printBackground: true });
    fs.mkdirSync(ARTIFACT_DIR, { recursive: true });
    const pdfPath = path.join(ARTIFACT_DIR, PDF_BASENAME);
    fs.writeFileSync(pdfPath, pdfBuffer);
    pdfWritten = true;

    const pdfText = (await pdfParse(pdfBuffer)).text.normalize("NFKC").replace(/\s+/g, " ").trim();
    documentAssertions = {
      contains_trip_title: pdfText.includes(TRIP_TITLE),
      contains_fare: pdfText.includes(FARE_TEXT),
      contains_verdict: pdfText.includes(VERDICT_TEXT),
      excludes_print_controls: !pdfText.includes("Print / Export"),
      excludes_workspace_navigation: WORKSPACE_NAVIGATION_TEXT.every(
        (label) => !pdfText.includes(label),
      ),
    };
    expect(documentAssertions.contains_trip_title).toBe(true);
    expect(documentAssertions.contains_fare, "PDF must include the fare").toBe(true);
    expect(documentAssertions.contains_verdict, "PDF must include the policy verdict").toBe(true);
    expect(documentAssertions.excludes_print_controls).toBe(true);
    expect(documentAssertions.excludes_workspace_navigation).toBe(true);

    pdfVerified = true;
    outcome = "pass";
  } finally {
    writeBrowserCanaryResult({
      schema_version: SCHEMA_VERSION,
      git_commit: resolveGitCommit(),
      ci_run_id: process.env.GITHUB_RUN_ID?.trim() || null,
      journey: JOURNEY_ID,
      journey_test_title: journeyTestTitle,
      outcome,
      print_invoked: printInvoked,
      pdf_verified: pdfVerified,
      pdf_filename: pdfWritten ? PDF_BASENAME : null,
      trip_title: TRIP_TITLE,
      fare_text: FARE_TEXT,
      verdict_text: VERDICT_TEXT,
      document_assertions: documentAssertions,
    });
  }
});
