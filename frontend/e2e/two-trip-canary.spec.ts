/**
 * Required browser canary for the first-use journey.
 *
 * Covered: account signup, trip creation, workspace navigation, workspace title,
 * scenario comparison, returning to the persisted trip list, and an in-trip
 * disruption whose saved revision survives a reload.
 * Not covered: live travel-provider calls, paid map rendering, planner-LLM output,
 * policy approval, or production deployment/authentication configuration.
 */
import { expect, test, type Page, type TestInfo } from "@playwright/test";

type TripInput = {
  title: string;
  summary: string;
  mode: "business" | "leisure";
  origin: string;
  regions: string;
  startDate: string;
  endDate: string;
  durationDays: string;
  travelerKind: "solo" | "team";
  travelerCount: string;
  travelerNotes: string;
};

function isoDate(daysFromToday: number): string {
  const value = new Date();
  value.setUTCDate(value.getUTCDate() + daysFromToday);
  return value.toISOString().slice(0, 10);
}

async function createTripThroughApp(page: Page, input: TripInput): Promise<string> {
  return test.step(`create trip: ${input.title}`, async () => {
    await page.goto("/trips/new");
    await page.getByRole("radio", { name: input.mode === "business" ? "Business trip" : "Personal trip" }).check();
    await page.getByLabel("Trip name", { exact: true }).fill(input.title);
    await page.getByLabel(input.mode === "business" ? "Business purpose" : "What is this trip for?", { exact: true }).fill(input.summary);
    await page.getByLabel("Travelling from", { exact: true }).fill(input.origin);
    await page.getByLabel("Destinations", { exact: true }).fill(input.regions);
    await page.getByLabel("First day of travel", { exact: true }).fill(input.startDate);
    await page.getByLabel("Last day of travel", { exact: true }).fill(input.endDate);
    await page.getByLabel("Trip length (days)", { exact: true }).fill(input.durationDays);
    await page.locator('select[name="travelerKind"]').selectOption(input.travelerKind);
    await page.getByLabel("Number of travellers", { exact: true }).fill(input.travelerCount);
    await page.getByLabel("Anything the planner should know", { exact: true }).fill(input.travelerNotes);
    await page.getByRole("button", { name: "Create trip", exact: true }).click();

    await test.step(`open workspace: ${input.title}`, async () => {
      await expect(page).toHaveURL(/\/workspace\/trip-/);
      await expect(page.getByRole("heading", { name: input.title, exact: true }).first()).toBeVisible();
      await page.getByRole("tab", { name: "Compare", exact: true }).click();
      await expect(page.getByRole("tab", { name: "Compare", exact: true })).toHaveAttribute(
        "aria-selected",
        "true",
      );
    });
    return page.url();
  });
}

async function signUpThroughApp(page: Page): Promise<void> {
  await test.step("signup through the real interface", async () => {
    const uniqueEmail = `two-trip-canary-${Date.now()}@example.com`;
    await page.goto("/signup");
    await page.getByLabel("Display name", { exact: true }).fill("Two Trip Canary");
    await page.getByLabel("Email", { exact: true }).fill(uniqueEmail);
    await page.getByLabel("Password", { exact: true }).fill("canary-password-2026");
    await page.getByRole("button", { name: "Create account", exact: true }).click();
    await expect(page).toHaveURL(/\/trips$/);
  });
}

test("signup, trip creation, and workspace navigation work in the real app", async ({ page }, testInfo: TestInfo) => {
  await signUpThroughApp(page);

  const businessUrl = await createTripThroughApp(page, {
    title: "Canary Washington DC client visit",
    summary: "Three travelers attending a two-day client meeting with an arrival buffer.",
    mode: "business",
    origin: "Chicago",
    regions: "Washington DC",
    startDate: isoDate(75),
    endDate: isoDate(77),
    durationDays: "3",
    travelerKind: "team",
    travelerCount: "3",
    travelerNotes: "Economy travel, central lodging, explicit budget, and manager review.",
  });
  await testInfo.attach("business-workspace", {
    body: await page.screenshot({ fullPage: true }),
    contentType: "image/png",
  });

  const leisureUrl = await createTripThroughApp(page, {
    title: "Canary Kyoto cultural week",
    summary: "Seven days focused on Kyoto culture, food, and low-transfer neighborhood exploration.",
    mode: "leisure",
    origin: "Chicago",
    regions: "Kyoto",
    startDate: isoDate(90),
    endDate: isoDate(96),
    durationDays: "7",
    travelerKind: "solo",
    travelerCount: "1",
    travelerNotes: "Moderate budget, cultural sites, local food, and simple transfers via Osaka.",
  });
  await testInfo.attach("leisure-workspace", {
    body: await page.screenshot({ fullPage: true }),
    contentType: "image/png",
  });

  await test.step("reopen both trips from the saved-trips interface", async () => {
    await page.goto("/trips");
    for (const title of [
      "Canary Washington DC client visit",
      "Canary Kyoto cultural week",
    ]) {
      const tripCard = page.getByRole("heading", { name: title, exact: true }).locator("..");
      await tripCard.getByRole("link", { name: "Open planner", exact: true }).click();
      await expect(page).toHaveURL(/\/workspace\/trip-/);
      await expect(page.getByRole("heading", { name: title, exact: true }).first()).toBeVisible();
      await page.goto("/trips");
    }
  });
  await testInfo.attach("two-trip-canary-summary", {
    body: Buffer.from(JSON.stringify({ businessUrl, leisureUrl }, null, 2)),
    contentType: "application/json",
  });
});

type SavedRevision = { saved_scenario_id: string; versions: { label: string; title: string }[] };

async function readInTripRevisions(page: Page, action: () => Promise<unknown>): Promise<SavedRevision[]> {
  const [response] = await Promise.all([
    page.waitForResponse(
      (candidate) =>
        candidate.request().method() === "GET" &&
        /^\/api\/workspace\/trip-[^/]+$/.test(new URL(candidate.url()).pathname),
    ),
    action(),
  ]);
  expect(response.ok()).toBe(true);
  const workspace = (await response.json()) as { saved_scenarios: SavedRevision[] };
  return workspace.saved_scenarios.filter((saved) => saved.versions[0].label === "in_trip_revision");
}

test("in-trip disruption saves a revision that survives a reload", async ({ page }) => {
  await signUpThroughApp(page);
  await createTripThroughApp(page, {
    title: "Canary Kyoto disruption",
    summary: "A Kyoto week interrupted by a museum closure.",
    mode: "leisure",
    origin: "Chicago",
    regions: "Kyoto",
    startDate: isoDate(90),
    endDate: isoDate(96),
    durationDays: "7",
    travelerKind: "solo",
    travelerCount: "1",
    travelerNotes: "Moderate budget and cultural sites.",
  });
  await page.getByRole("tab", { name: "Plan", exact: true }).click();
  await page.getByRole("radiogroup", { name: "Planning mode" }).getByText("In-trip", { exact: true }).click();
  await expect(page.getByRole("radio", { name: /In-trip/ })).toBeChecked();

  const form = page.getByTestId("in-trip-event-form");
  await form.getByLabel("What happened").fill("The museum is closed today.");
  await form.locator("#in-trip-kind").selectOption("closure");
  await form.locator("#in-trip-severity").selectOption("disruptive");
  const saved = await readInTripRevisions(page, () => form.getByTestId("in-trip-event-submit").click());
  expect(saved).toHaveLength(1);

  const savedIdea = page
    .locator("section")
    .filter({ has: page.getByText("Saved ideas", { exact: true }) })
    .last()
    .getByRole("heading", { name: saved[0].versions[0].title, exact: true });
  const showSavedIdea = async () => {
    if (!(await savedIdea.isVisible())) {
      await page.getByText("Planning details", { exact: true }).click();
    }
    await expect(savedIdea).toBeVisible();
  };
  await expect(form.getByText(/queued a pending revision under Saved ideas/)).toBeVisible();
  await showSavedIdea();

  const reloaded = await readInTripRevisions(page, () => page.reload());
  expect(reloaded).toEqual(saved);
  await expect(page.getByTestId("in-trip-event-form")).toBeVisible();
  await showSavedIdea();
});
