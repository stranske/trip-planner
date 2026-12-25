/**
 * Mirror of trip_planner.app.services.workspace._journey_stops for fixtures and contract tests.
 */
export function journeyStopsFromTripFrame(
  origin: string | null | undefined,
  primaryRegions: string[]
): string[] {
  return [origin, ...primaryRegions].filter(
    (stop): stop is string => Boolean(stop && String(stop).trim())
  );
}