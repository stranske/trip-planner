import { describe, expect, it } from "vitest";

import { journeyStopsFromTripFrame } from "./journeyStops";

describe("journeyStopsFromTripFrame", () => {
  it("keeps every destination with and without a Boston origin", () => {
    const regions = ["Chicago, IL", "Denver, CO", "Seattle, WA"];
    const withOrigin = journeyStopsFromTripFrame("Boston", regions);
    expect(withOrigin).toEqual(["Boston", ...regions]);
    expect(withOrigin).toContain("Denver, CO");
    expect(withOrigin).toContain("Seattle, WA");

    const withoutOrigin = journeyStopsFromTripFrame("", regions);
    expect(withoutOrigin).toEqual(regions);
    const missing = regions.filter((region) => !withoutOrigin.includes(region));
    expect(missing, `missing Denver and Seattle stops: ${missing.join(", ")}`).toEqual([]);
  });
});