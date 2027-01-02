import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { registerHooks } from "node:module";
import { extname } from "node:path";
import test from "node:test";
import { promisify } from "node:util";

import {
  buildTimelineStops,
  isTimelineStopFocused,
  namedRouteOrigin,
  resolveRouteSegmentFocus,
  timelineStopLabels,
} from "../../frontend/src/routes/workspace/timeline.ts";

const routeSequence = [
  "dest-origin-boston",
  "dest-city-chicago",
  "dest-city-denver",
  "dest-city-seattle",
];
const routeStops = ["Boston", "Chicago", "Denver", "Seattle"];
const markers = routeSequence.map((stopId, index) => ({
  id: `route-stop:${index + 1}`,
  source_id: stopId,
  label: routeStops[index],
  route_index: index,
}));
const segments = [256, 264, 277].map((duration, index) => ({
  id: `route-segment:${index + 1}`,
  from_marker_id: markers[index].id,
  to_marker_id: markers[index + 1].id,
  from_stop_id: markers[index].source_id,
  to_stop_id: markers[index + 1].source_id,
  from_route_index: index,
  to_route_index: index + 1,
  from_label: markers[index].label,
  to_label: markers[index + 1].label,
  duration_minutes: duration,
}));

test("an explicit first stop supplies the separate departure label", () => {
  assert.equal(namedRouteOrigin(routeStops, routeSequence, markers), "Boston");
  assert.equal(namedRouteOrigin(routeStops, routeSequence), "Boston");
  assert.equal(namedRouteOrigin(routeStops.slice(1), routeSequence.slice(1)), null);
});

test("an aligned map marker supplies the departure name when route labels are absent", () => {
  const labeledMarkers = [{ ...markers[0], label: "Boston, MA" }, ...markers.slice(1)];
  assert.equal(namedRouteOrigin(undefined, routeSequence, labeledMarkers), "Boston, MA");
});

test("aligned route stops preserve the departure name when the ID loses the original spelling", () => {
  const sequence = ["dest-origin-destination", "dest-city-chicago", "dest-city-denver"];
  const names = ["東京", "Chicago", "Denver"];

  assert.equal(namedRouteOrigin(names, sequence), "東京");
});

test("destination-only route_stops do not replace the explicit origin departure name", () => {
  const destOnlyStops = ["Chicago", "Denver", "Seattle"];
  assert.equal(namedRouteOrigin(destOnlyStops, routeSequence, markers), "Boston");
});

const destinationOnlyScenario = {
  scenario_id: "destination-only",
  route_sequence: routeSequence,
  route_stops: routeStops.slice(1),
  feasible: true,
  metrics: { travel_minutes: 795 },
};

// Vite resolves the map model's extensionless TypeScript imports in the app.
const mapSurfaceUrl = new URL("../../frontend/src/components/maps/mapSurface.ts", import.meta.url);
const mapSurfaceImports = registerHooks({
  resolve(specifier, context, nextResolve) {
    if (context.parentURL === mapSurfaceUrl.href && specifier.startsWith(".") && !extname(specifier)) {
      return nextResolve(`${specifier}.ts`, context);
    }
    return nextResolve(specifier, context);
  },
});
const { buildTripMapSurfaceModel } = await import(mapSurfaceUrl.href).finally(() => {
  mapSurfaceImports.deregister();
});
const mapModelInputs = {
  bundles: [],
  feasibilitySummary: {
    assessment_count: 0,
    blocking_bundle_count: 0,
    attention_bundle_count: 0,
  },
};
const { routeSegments: fallbackMapSegments } = buildTripMapSurfaceModel({
  ...mapModelInputs,
  activeScenario: destinationOnlyScenario,
});

test("destination-only route labels focus Denver and Seattle for the final fallback leg", () => {
  const lastLeg = fallbackMapSegments.find(({ fromLabel, toLabel }) =>
    fromLabel === "Denver" && toLabel === "Seattle"
  );
  assert.ok(lastLeg);
  const selected = resolveRouteSegmentFocus(destinationOnlyScenario, lastLeg.id);
  assert.equal(selected?.id, lastLeg.id);
  const labels = timelineStopLabels(routeSequence, destinationOnlyScenario.route_stops);
  const stops = buildTimelineStops(routeSequence, 8, undefined, labels);

  assert.deepEqual(
    stops
      .filter((stop) => isTimelineStopFocused(stop, selected))
      .map(({ stopId, label }) => [stopId, label]),
    [
      ["dest-city-denver", "Denver"],
      ["dest-city-seattle", "Seattle"],
    ],
  );
});

test("destination-only route labels allow selecting the departure leg in fallback review", () => {
  assert.deepEqual(
    fallbackMapSegments.map(({ fromLabel, toLabel }) => [fromLabel, toLabel]),
    [["Boston", "Chicago"], ["Chicago", "Denver"], ["Denver", "Seattle"]],
  );

  const departureLeg = fallbackMapSegments[0];
  const selected = resolveRouteSegmentFocus(destinationOnlyScenario, departureLeg.id);
  assert.equal(selected?.id, departureLeg.id);
  assert.equal(selected.fromStopId, "dest-origin-boston");
  assert.equal(selected.toStopId, "dest-city-chicago");

  const labels = timelineStopLabels(routeSequence, destinationOnlyScenario.route_stops);
  const stops = buildTimelineStops(routeSequence, 8, undefined, labels);
  assert.deepEqual(
    stops.filter((stop) => isTimelineStopFocused(stop, selected)).map(({ stopId }) => stopId),
    ["dest-city-chicago"],
  );
});

test("the server map and day plan focus the same leg for destination-only labels", async () => {
  const buildMap = `
import json
import sys

from trip_planner.app.services.workspace_map_payloads import build_runtime_map_view_payload

print(json.dumps(build_runtime_map_view_payload(**json.loads(sys.argv[1]))))
`;
  const mapInput = JSON.stringify({
    scenario: { scenario_id: destinationOnlyScenario.scenario_id },
    summary: {
      feasible: destinationOnlyScenario.feasible,
      total_travel_minutes: destinationOnlyScenario.metrics.travel_minutes,
    },
    route_sequence: destinationOnlyScenario.route_sequence,
    route_stops: destinationOnlyScenario.route_stops,
  });
  const { stdout } = await promisify(execFile)("python", ["-c", buildMap, mapInput], {
    cwd: new URL("../../", import.meta.url),
  });
  const mapView = JSON.parse(stdout);
  const scenario = { ...destinationOnlyScenario, map_view: mapView };
  const labels = timelineStopLabels(routeSequence, scenario.route_stops);
  const stops = buildTimelineStops(
    routeSequence, 8, mapView.rough_route_geometry, labels, mapView.place_markers
  );
  const { routeSegments: reviewLegs } = buildTripMapSurfaceModel({
    ...mapModelInputs,
    activeScenario: scenario,
  });
  assert.deepEqual(
    reviewLegs.map(({ fromLabel, toLabel }) => [fromLabel, toLabel]),
    [["Boston", "Chicago"], ["Chicago", "Denver"], ["Denver", "Seattle"]],
  );

  for (const [index, leg] of reviewLegs.entries()) {
    const localMap = buildTripMapSurfaceModel({
      ...mapModelInputs,
      activeScenario: scenario,
      activeScope: "local",
      selectedSegmentId: leg.id,
    });
    const expectedStopIds = routeSequence.slice(index, index + 2);
    assert.equal(localMap.workspaceView.selectedSegmentId, leg.id);
    assert.deepEqual(localMap.visibleRouteStops.map(({ sourceId }) => sourceId), expectedStopIds);

    const selected = resolveRouteSegmentFocus(scenario, leg.id);
    assert.equal(selected?.id, leg.id);
    assert.deepEqual(
      stops.filter((stop) => isTimelineStopFocused(stop, selected)).map(({ stopId }) => stopId),
      expectedStopIds.filter((stopId) => stopId !== routeSequence[0]),
    );
  }
});

test("destination-only route stops preserve day-plan labels when IDs lose the original spelling", () => {
  const sequence = ["dest-origin-boston", "dest-city-montr-al", "dest-city-toronto"];
  const names = ["Montréal", "Toronto"];
  const labels = timelineStopLabels(sequence, names);
  const stops = buildTimelineStops(sequence, 4, undefined, labels);

  assert.deepEqual(
    stops.map(({ label, startDay, endDay }) => [label, startDay, endDay]),
    [
      ["Montréal", 1, 2],
      ["Toronto", 3, 4],
    ],
  );
});

test("a destination with an overlapping name does not replace an omitted departure label", () => {
  const sequence = ["dest-origin-west-new-york", "dest-city-new-york", "dest-city-boston"];
  const destinationNames = ["New York", "Boston"];
  const routeMarkers = sequence.map((source_id, index) => ({
    ...markers[index],
    source_id,
    label: ["West New York, NJ", ...destinationNames][index],
  }));

  assert.equal(namedRouteOrigin(destinationNames, sequence, routeMarkers), "West New York, NJ");
  assert.equal(namedRouteOrigin(destinationNames, sequence), "West New York");
});

test("a map marker with a shifted destination label does not rename the departure", () => {
  const destOnlyStops = routeStops.slice(1);
  const shiftedMarkers = destOnlyStops.map((label, index) => ({ ...markers[index], label }));

  assert.equal(namedRouteOrigin(destOnlyStops, routeSequence, shiftedMarkers), "Boston");
});

test("the departure is excluded from checkpoints and all eight days go to destinations", () => {
  const labels = timelineStopLabels(routeSequence, routeStops);
  const stops = buildTimelineStops(routeSequence, 8, segments, labels, markers);
  const dayPlan = (checkpoints) =>
    checkpoints.map(({ label, startDay, endDay }) => [label, startDay, endDay]);

  assert.deepEqual(
    stops.map(({ stopId, markerId, routeIndex }) => [stopId, markerId, routeIndex]),
    [
      ["dest-city-chicago", "route-stop:2", 1],
      ["dest-city-denver", "route-stop:3", 2],
      ["dest-city-seattle", "route-stop:4", 3],
    ],
  );
  assert.deepEqual(dayPlan(stops), [
    ["Chicago", 1, 2],
    ["Denver", 3, 5],
    ["Seattle", 6, 8],
  ]);

  const fallbackStops = buildTimelineStops(routeSequence, 8, undefined, labels);
  assert.deepEqual(dayPlan(fallbackStops), [
    ["Chicago", 1, 3],
    ["Denver", 4, 6],
    ["Seattle", 7, 8],
  ]);
});

test("a long departure leg does not change how days are allocated to destinations", () => {
  const longerDeparture = [{ ...segments[0], duration_minutes: 900 }, ...segments.slice(1)];
  const labels = timelineStopLabels(routeSequence, routeStops);
  const stops = buildTimelineStops(routeSequence, 8, longerDeparture, labels, markers);

  assert.deepEqual(
    stops.map(({ label, startDay, endDay }) => [label, startDay, endDay]),
    [
      ["Chicago", 1, 2],
      ["Denver", 3, 5],
      ["Seattle", 6, 8],
    ],
  );
});

test("aligned day-plan labels stay with their own stops when city names overlap", () => {
  const sequence = ["dest-origin-boston", "dest-city-london", "dest-city-city-of-london"];
  const names = ["Boston", "London", "City of London"];
  const labels = timelineStopLabels(sequence, names);
  const stops = buildTimelineStops(sequence, 4, undefined, labels);

  assert.deepEqual(
    stops.map(({ stopId, label, startDay, endDay }) => [stopId, label, startDay, endDay]),
    [
      ["dest-city-london", "London", 1, 2],
      ["dest-city-city-of-london", "City of London", 3, 4],
    ],
  );
});
