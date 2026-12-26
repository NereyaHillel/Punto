"use client";

import { useEffect, useMemo, useState } from "react";

import type { TripMapProps } from "@/components/trip-map";
import { getShape } from "@/lib/api";
import type { Journey, Place, StopCall, TrackedLeg, TrackedStop } from "@/lib/types";
import { useWalkPaths } from "@/lib/use-walk-paths";

type Point = [number, number];
const at = (place: { lat: number; lon: number }): Point => [place.lat, place.lon];

const stop = (call: StopCall, role: TrackedStop["role"]): TrackedStop => ({
  code: call.code, name_he: call.name_he, name_en: call.name_en, lat: call.lat, lon: call.lon,
  scheduled_at: call.scheduled_time, expected_at: call.time, passed: false, role,
});

/** The first bus in road blue and later ones lighter, as when the trip is followed. */
const drawn = (journey: Journey): TrackedLeg[] =>
  journey.legs.map((leg, i) => ({
    line: leg.line,
    trip: leg.trip,
    state: i === 0 ? "riding" : "waiting",
    stops: [stop(leg.board, "board"), stop(leg.alight, "alight")],
    bus: { source: "estimated", state: "not_started", lat: leg.board.lat, lon: leg.board.lon, delay_min: null, gps_age_min: null, last_seen: null },
    bus_after: -1,
    stops_to_go: null,
  }));

/** The open card's route for the map beside the chat, before the trip is started: each bus's
 * line, the walks between them, and those from and to the confirmed places when they are
 * known. No bus is drawn: the rider isn't on one. Lines are straight until they arrive, and
 * are kept for when a card is opened again. No journey: nothing is asked. */
export function useRoutePreview(journey: Journey | null, places: { origin: Place | null; destination: Place } | null): TripMapProps | null {
  const [lines, setLines] = useState<Record<string, (Point[] | null)[]>>({});
  const id = journey?.id;
  const known = id !== undefined && id in lines;
  useEffect(() => {
    if (!journey || known) return;
    const controller = new AbortController();
    void Promise.all(
      journey.legs.map((leg) => getShape(leg.trip.id, leg.board.stop_index, leg.alight.stop_index, controller.signal)),
    ).then((found) => {
      if (!controller.signal.aborted) setLines((all) => ({ ...all, [journey.id]: found.map((s) => s?.points ?? null) }));
    });
    return () => controller.abort();
  }, [journey, known]);

  const legs = useMemo(() => (journey ? drawn(journey) : []), [journey]);
  const origin = places?.origin;
  const destination = places?.destination;
  const pairs: [Point, Point][] = [];
  if (journey) {
    const { legs: buses } = journey;
    if (origin) pairs.push([at(origin), at(buses[0].board)]);
    buses.slice(1).forEach((leg, i) => pairs.push([at(buses[i].alight), at(leg.board)]));
    if (destination) pairs.push([at(buses[buses.length - 1].alight), at(destination)]);
  }
  const walks = useWalkPaths(pairs);
  if (!journey) return null;
  return {
    legs,
    shapes: lines[journey.id] ?? [],
    walks,
    destination: at(destination ?? journey.legs[journey.legs.length - 1].alight),
    bus: null,
    origin: origin ? at(origin) : null,
    frame: journey.id,
  };
}
