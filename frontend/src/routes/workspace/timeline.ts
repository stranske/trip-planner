import type { RuntimeScenarioComparison } from "../../api/workspace";

export type TimelineStop = {
  key: string;
  stopId: string;
  markerId: string | null;
  label: string;
  routeIndex: number;
  startDay: number;
  endDay: number;
};

export type RouteSegmentFocus = {
  id: string;
  fromStopId: string | null;
  toStopId: string | null;
  fromMarkerId: string | null;
  toMarkerId: string | null;
  fromLabel: string;
  toLabel: string;
  fromIndex: number;
  toIndex: number;
  durationMinutes: number | null;
  confidence: "high" | "medium" | "low";
  unavailableReason: string | null;
};

type MapPlaceMarker = NonNullable<
  RuntimeScenarioComparison["scenarios"][number]["map_view"]
>["place_markers"][number];

type RouteGeometrySegment = NonNullable<
  RuntimeScenarioComparison["scenarios"][number]["map_view"]
>["rough_route_geometry"][number];

function isOriginStopId(stop: string | undefined): boolean {
  return Boolean(stop && /^dest[-_]origin[-_]/i.test(stop));
}

export function namedRouteOrigin(
  routeStops: string[] | undefined,
  routeSequence: string[],
  placeMarkers?: MapPlaceMarker[] | null
): string | null {
  const orderedMarkers = [...(placeMarkers ?? [])].sort(
    (left, right) => left.route_index - right.route_index
  );
  const leadingMarker = orderedMarkers.length > routeSequence.length ? orderedMarkers[0] : null;
  const leadingStopId = leadingMarker?.source_id || routeSequence[0];
  const stopCount = Math.max(orderedMarkers.length, routeSequence.length);

  if (stopCount > 1 && isOriginStopId(leadingStopId)) {
    const departureLabelOmitted =
      isOriginStopId(routeSequence[0]) && routeStops?.length === routeSequence.length - 1;
    const markerLabel =
      leadingMarker?.label ??
      orderedMarkers.find((marker) => marker.source_id === leadingStopId)?.label;
    // Map payloads can pair destination-only labels with IDs starting at the origin.
    if (
      departureLabelOmitted &&
      orderedMarkers.length === routeStops.length &&
      markerLabel === routeStops[0]
    ) {
      return readableInternalStop(leadingStopId, []);
    }
    if (
      !departureLabelOmitted &&
      routeStops?.[0] &&
      !/^dest[-_]/i.test(routeStops[0]) &&
      (routeStops.length === stopCount ||
        placeLabelMatchesStop(routeStops[0], leadingStopId) ||
        routeStops.length === routeSequence.length + 1)
    ) {
      return routeStops[0];
    }
    if (markerLabel && !/^dest[-_]/i.test(markerLabel)) {
      return markerLabel;
    }
    return readableInternalStop(leadingStopId, []);
  }

  if (!routeStops?.length || /^dest[-_]/i.test(routeStops[0])) {
    return null;
  }
  if (routeStops.length === routeSequence.length + 1) {
    return routeStops[0];
  }
  if (
    routeStops.length > 1 &&
    !placeLabelMatchesStop(routeStops[0], routeSequence[0]) &&
    routeStops
      .slice(1)
      .some((label) => routeSequence.some((stop) => placeLabelMatchesStop(label, stop)))
  ) {
    return routeStops[0];
  }
  return null;
}

const INTERNAL_STOP_PREFIXES = new Set(["dest"]);
const INTERNAL_STOP_ROLES = new Set(["airport", "city", "gateway", "origin", "station", "terminal"]);

function stopTokens(value: string): string[] {
  return value.toLocaleLowerCase().split(/[^a-z0-9]+/g).filter(Boolean);
}

function parseInternalStop(stop: string): {
  leadingRoles: string[];
  locationTokens: string[];
} {
  const tokens = stopTokens(stop);
  let cursor = 0;
  if (cursor < tokens.length && INTERNAL_STOP_PREFIXES.has(tokens[cursor])) {
    cursor += 1;
  }
  const leadingRoles: string[] = [];
  while (cursor < tokens.length - 1 && INTERNAL_STOP_ROLES.has(tokens[cursor])) {
    leadingRoles.push(tokens[cursor]);
    cursor += 1;
  }
  return {
    leadingRoles,
    locationTokens: tokens.slice(cursor),
  };
}

function placeLabelMatchesStop(label: string, stop: string | undefined): boolean {
  if (!stop) {
    return false;
  }
  const labelTokens = stopTokens(label);
  const { locationTokens } = parseInternalStop(stop);
  return labelTokens.length > 0 && labelTokens.every((token) => locationTokens.includes(token));
}

export function readableInternalStop(stop: string, destinationLabels: string[]): string {
  const { leadingRoles, locationTokens } = parseInternalStop(stop);
  const matchingDestination = destinationLabels.find((label) => placeLabelMatchesStop(label, stop));
  const visibleRole =
    leadingRoles.find((role) => role !== "city" && role !== "origin") ??
    locationTokens.find(
      (token) => INTERNAL_STOP_ROLES.has(token) && token !== "city" && token !== "origin"
    );
  if (matchingDestination) {
    return visibleRole ? `${matchingDestination} ${visibleRole}` : matchingDestination;
  }
  const visibleLeadingRoles = leadingRoles.filter((role) => role !== "city" && role !== "origin");
  return titleCaseStop([...visibleLeadingRoles, ...locationTokens].join("-"));
}

export function timelineStopLabels(
  routeSequence: string[],
  routeStops: string[] | undefined
): string[] {
  if (isOriginStopId(routeSequence[0]) && routeStops) {
    const labelOffset = routeSequence.length - routeStops.length;
    if (labelOffset === 0 || labelOffset === 1) {
      // Destination labels align by position even when the departure label is omitted.
      return routeSequence.map(
        (stop, index) => routeStops[index - labelOffset] || readableInternalStop(stop, [])
      );
    }
  }
  const origin = namedRouteOrigin(routeStops, routeSequence);
  const destinationLabels = routeStops ? (origin ? routeStops.slice(1) : routeStops) : [];
  const labelsByRouteIndex = new Map<number, string>();
  let searchBefore = routeSequence.length;
  for (let labelIndex = destinationLabels.length - 1; labelIndex >= 0; labelIndex -= 1) {
    const label = destinationLabels[labelIndex];
    for (let routeIndex = searchBefore - 1; routeIndex >= 0; routeIndex -= 1) {
      if (placeLabelMatchesStop(label, routeSequence[routeIndex])) {
        labelsByRouteIndex.set(routeIndex, label);
        searchBefore = routeIndex;
        break;
      }
    }
  }

  return routeSequence.map((stop, index) =>
    labelsByRouteIndex.get(index) ??
    (!origin && routeStops?.[index]
      ? routeStops[index]
      : readableInternalStop(stop, destinationLabels))
  );
}

/** Stop names used to build matching segment IDs in the map sketch and day plan. */
export function fallbackRouteStopNames(
  routeSequence: string[],
  routeStops: string[] | undefined
): string[] {
  if (!routeStops?.length) {
    return routeSequence;
  }
  const origin = routeSequence[0];
  if (isOriginStopId(origin) && routeStops.length === routeSequence.length - 1) {
    return [readableInternalStop(origin, []), ...routeStops];
  }
  return routeStops;
}

export function isTimelineStopFocused(
  stop: TimelineStop,
  segment: RouteSegmentFocus | null,
  duplicateStopIds?: ReadonlySet<string>
): boolean {
  if (segment == null) {
    return false;
  }
  if (
    stop.markerId != null &&
    (segment.fromMarkerId != null || segment.toMarkerId != null)
  ) {
    return stop.markerId === segment.fromMarkerId || stop.markerId === segment.toMarkerId;
  }
  if (segment.fromStopId != null || segment.toStopId != null) {
    const needsIndexMatch = duplicateStopIds?.has(stop.stopId) ?? false;
    return (
      (stop.stopId === segment.fromStopId && (!needsIndexMatch || stop.routeIndex === segment.fromIndex)) ||
      (stop.stopId === segment.toStopId && (!needsIndexMatch || stop.routeIndex === segment.toIndex))
    );
  }
  return stop.routeIndex === segment.fromIndex || stop.routeIndex === segment.toIndex;
}

function fallbackSegmentId(scenarioId: string, routeSequence: string[], index: number): string {
  const fromStop = routeSequence[index];
  const toStop = routeSequence[index + 1];
  return `${scenarioId}-${fromStop}-${index}-${scenarioId}-${toStop}-${index + 1}`;
}

export function routeSegmentFocusesFor(
  scenario: RuntimeScenarioComparison["scenarios"][number] | null
): RouteSegmentFocus[] {
  if (scenario == null) {
    return [];
  }

  const markers = scenario.map_view?.place_markers ?? [];
  const markerById = new Map(markers.map((marker) => [marker.id, marker]));
  const providerSegments = scenario.map_view?.rough_route_geometry ?? [];
  if (providerSegments.length > 0) {
    return providerSegments.flatMap((segment) => {
      const fromMarker = markerById.get(segment.from_marker_id);
      const toMarker = markerById.get(segment.to_marker_id);
      if (fromMarker == null || toMarker == null) {
        return [];
      }
      return [
        {
          id: segment.id,
          fromStopId: segment.from_stop_id ?? fromMarker.source_id,
          toStopId: segment.to_stop_id ?? toMarker.source_id,
          fromMarkerId: segment.from_marker_id,
          toMarkerId: segment.to_marker_id,
          fromLabel: segment.from_label,
          toLabel: segment.to_label,
          fromIndex: segment.from_route_index ?? fromMarker.route_index,
          toIndex: segment.to_route_index ?? toMarker.route_index,
          durationMinutes: segment.duration_minutes ?? null,
          confidence: segment.confidence ?? scenario.map_view?.confidence.level ?? "medium",
          unavailableReason: segment.unavailable_reason ?? null,
        },
      ];
    });
  }

  const rawStops = fallbackRouteStopNames(scenario.route_sequence, scenario.route_stops);
  const stops = scenario.route_stops?.length
    ? rawStops
    : rawStops.map((stop) => readableInternalStop(stop, []));
  return stops.slice(0, -1).map((fromStop, index) => ({
    id: fallbackSegmentId(scenario.scenario_id, rawStops, index),
    fromStopId: scenario.route_sequence[index] ?? rawStops[index] ?? null,
    toStopId: scenario.route_sequence[index + 1] ?? rawStops[index + 1] ?? null,
    fromMarkerId: null,
    toMarkerId: null,
    fromLabel: fromStop,
    toLabel: stops[index + 1],
    fromIndex: index,
    toIndex: index + 1,
    durationMinutes:
      stops.length > 1
        ? Math.max(0, Math.round(scenario.metrics.travel_minutes / (stops.length - 1)))
        : null,
    confidence: scenario.feasible ? "medium" : "low",
    unavailableReason:
      "Provider distance is not available; duration is estimated from ranked scenario timing.",
  }));
}

export function resolveRouteSegmentFocus(
  scenario: RuntimeScenarioComparison["scenarios"][number] | null,
  selectedSegmentId: string | null
): RouteSegmentFocus | null {
  const segments = routeSegmentFocusesFor(scenario);
  if (segments.length === 0) {
    return null;
  }
  return segments.find((segment) => segment.id === selectedSegmentId) ?? segments[0];
}

function titleCaseStop(stop: string): string {
  return stop
    .split(/[-_]/g)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function allocateDaySpans(duration: number, weights: number[]): number[] {
  if (weights.length === 0) {
    return [];
  }
  if (duration <= weights.length) {
    return weights.map((_, index) => (index < duration ? 1 : 0));
  }

  const totalWeight = weights.reduce((sum, weight) => sum + weight, 0);
  if (totalWeight <= 0) {
    return [];
  }

  const spans = weights.map(() => 1);
  const distributableDays = duration - weights.length;
  let remainingDays = distributableDays;
  const fractional = weights
    .map((weight, index) => {
      const exact = (weight / totalWeight) * distributableDays;
      const whole = Math.floor(exact);
      spans[index] += whole;
      remainingDays -= whole;
      return { index, remainder: exact - whole };
    })
    .sort((a, b) => b.remainder - a.remainder);

  for (let index = 0; index < remainingDays; index += 1) {
    spans[fractional[index % fractional.length].index] += 1;
  }

  return spans;
}

function timelineWeightsFromSegments(
  routeSequence: string[],
  routeSegments?: RouteGeometrySegment[] | null
): number[] | null {
  if (routeSegments == null || routeSegments.length < routeSequence.length - 1) {
    return null;
  }

  const legDurations = routeSegments
    .slice(0, Math.max(0, routeSequence.length - 1))
    .map((segment) => segment.duration_minutes ?? 0);
  if (legDurations.some((duration) => duration <= 0)) {
    return null;
  }

  return routeSequence.map((_, index) => {
    const previousLeg = legDurations[index - 1];
    const nextLeg = legDurations[index];
    if (previousLeg == null && nextLeg == null) {
      return 1;
    }
    if (previousLeg == null) {
      return nextLeg;
    }
    if (nextLeg == null) {
      return previousLeg;
    }
    return (previousLeg + nextLeg) / 2;
  });
}

export function buildTimelineStops(
  routeSequence: string[],
  tripDuration: number | null,
  routeSegments?: RouteGeometrySegment[] | null,
  stopLabels?: string[],
  placeMarkers?: MapPlaceMarker[] | null
): TimelineStop[] {
  if (tripDuration == null || tripDuration <= 0) {
    return [];
  }
  const orderedMarkers = [...(placeMarkers ?? [])].sort(
    (left, right) => left.route_index - right.route_index
  );
  const markerByRouteIndex = new Map(
    orderedMarkers.map((marker) => [marker.route_index, marker])
  );
  const markerBySourceId = new Map(
    orderedMarkers.map((marker) => [marker.source_id, marker])
  );

  const rawCheckpoints =
    orderedMarkers.length > routeSequence.length
      ? orderedMarkers.map((marker) => ({
          stopId: marker.source_id || routeSequence[marker.route_index] || marker.id,
          markerId: marker.id,
          label: marker.label,
          routeIndex: marker.route_index,
        }))
      : routeSequence.map((stop, index) => {
          const indexMarker = markerByRouteIndex.get(index) ?? null;
          const matchedMarker =
            (indexMarker?.source_id === stop ? indexMarker : null) ??
            markerBySourceId.get(stop) ??
            indexMarker;
          return {
            stopId: stop,
            markerId: matchedMarker?.id ?? null,
            label: stopLabels?.[index] ?? matchedMarker?.label ?? readableInternalStop(stop, []),
            routeIndex: matchedMarker?.route_index ?? index,
          };
        });

  const removedOrigin =
    rawCheckpoints.length > 1 && isOriginStopId(rawCheckpoints[0].stopId)
      ? rawCheckpoints[0]
      : null;
  const checkpoints = removedOrigin ? rawCheckpoints.slice(1) : rawCheckpoints;

  if (checkpoints.length === 0) {
    return [];
  }

  const checkpointSegments =
    removedOrigin && routeSegments
      ? routeSegments.filter((segment, index) => {
          if (removedOrigin.markerId != null && segment.from_marker_id != null) {
            return segment.from_marker_id !== removedOrigin.markerId;
          }
          if (segment.from_stop_id != null) {
            return segment.from_stop_id !== removedOrigin.stopId;
          }
          if (segment.from_route_index != null) {
            return segment.from_route_index !== removedOrigin.routeIndex;
          }
          return index > 0;
        })
      : routeSegments;

  const duration = tripDuration;
  const stopIds = checkpoints.map((checkpoint) => checkpoint.stopId);
  const weights =
    timelineWeightsFromSegments(stopIds, checkpointSegments) ?? checkpoints.map(() => 1);
  const spans = allocateDaySpans(duration, weights);
  let nextDay = 1;

  return checkpoints.map((checkpoint, index) => {
    const span = spans[index] ?? 0;
    const startDay = Math.min(duration, nextDay);
    const endDay =
      index === checkpoints.length - 1
        ? duration
        : Math.min(duration, startDay + Math.max(1, span) - 1);
    nextDay = endDay + 1;

    return {
      key: `${checkpoint.stopId}-${checkpoint.routeIndex}`,
      stopId: checkpoint.stopId,
      markerId: checkpoint.markerId,
      label: checkpoint.label,
      routeIndex: checkpoint.routeIndex,
      startDay,
      endDay,
    };
  });
}
