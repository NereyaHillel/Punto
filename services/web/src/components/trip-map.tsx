"use client";

import { type GeoJSONSource, type Map, Marker } from "maplibre-gl";
import { useEffect, useRef } from "react";

import type { TrackBus, TrackedLeg } from "@/lib/types";
import { glidePath, pointAlong } from "@/lib/glide";
import { strings } from "@/lib/strings";
import { useMapLibre } from "@/lib/use-maplibre";
import { EVERY_MS } from "@/lib/use-trip";

type Point = [number, number]; // [lat, lon], as the trip screen gives them

export type TripMapProps = {
  legs: TrackedLeg[];
  shapes: (Point[] | null | undefined)[]; // each bus's line, cut to the rider's stops
  walks: Point[][]; // between buses, and to the destination: along real footpaths, or straight
  destination: Point;
  bus: TrackBus | null; // the current bus, if any
  origin?: Point | null; // where the trip starts, when it is drawn before it is started
  frame?: string; // what is drawn: another value is framed again, a refresh is not
};

const ROAD = "#1b4fd1";
const PASSED = "#9aa5b5";
const LATER = "#6f8fdc";
/** Buses are solid lines (ridden grey, current blue, later light blue); only walks are dotted. */
export const lineStyle = {
  done: { color: PASSED, width: 8 },
  riding: { color: ROAD, width: 8 },
  waiting: { color: LATER, width: 8 },
} as const;
/** A walk: round grey dots (a zero-length dash with a round cap is a dot). */
export const WALK = { color: PASSED, width: 7, dash: [0, 2], cap: "round" } as const;

const lonLat = ([lat, lon]: Point): [number, number] => [lon, lat];
const collection = (features: GeoJSON.Feature[]): GeoJSON.FeatureCollection => ({ type: "FeatureCollection", features });

function linesOf(legs: TrackedLeg[], shapes: TripMapProps["shapes"]) {
  return collection(
    legs.map((leg, i) => ({
      type: "Feature",
      properties: { state: leg.state },
      geometry: { type: "LineString", coordinates: lineOf(leg, shapes[i]).map(lonLat) },
    })),
  );
}

function walksOf(walks: TripMapProps["walks"]) {
  return collection(walks.map((w) => ({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: w.map(lonLat) } })));
}

function stopsOf(legs: TrackedLeg[]) {
  return collection(
    legs.flatMap((leg) =>
      leg.stops.map((s) => {
        const between = s.role === "between";
        const ring = s.passed || leg.state === "done" ? PASSED : leg.state === "waiting" ? LATER : ROAD;
        return {
          type: "Feature" as const,
          properties: {
            role: s.role,
            radius: between ? 5 : 8,
            fill: between ? (s.passed ? PASSED : ROAD) : "#fff",
            ring,
            ringWidth: between ? 0 : 4,
          },
          geometry: { type: "Point" as const, coordinates: [s.lon, s.lat] },
        };
      }),
    ),
  );
}

const markerElement = (html: string) => {
  const element = document.createElement("div");
  element.innerHTML = html;
  return element;
};

/** The names of the stops where the rider boards or gets off. */
function namesOf(legs: TrackedLeg[]) {
  return collection(
    legs.flatMap((leg) =>
      leg.stops
        .filter((s) => s.role !== "between")
        .map((s) => ({
          type: "Feature" as const,
          properties: { name: s.name_he },
          geometry: { type: "Point" as const, coordinates: [s.lon, s.lat] },
        })),
    ),
  );
}

/** Halfway along a line, where its plate goes. */
function middle(line: Point[]): Point {
  const lengths = line.slice(1).map((p, i) => Math.hypot(p[0] - line[i][0], p[1] - line[i][1]));
  let left = lengths.reduce((sum, n) => sum + n, 0) / 2;
  for (const [i, length] of lengths.entries()) {
    if (length > 0 && left <= length) {
      const [a, b] = [line[i], line[i + 1]];
      const part = left / length;
      return [a[0] + (b[0] - a[0]) * part, a[1] + (b[1] - a[1]) * part];
    }
    left -= length;
  }
  return line[0];
}

const lineOf = (leg: TrackedLeg, shape: Point[] | null | undefined): Point[] =>
  shape?.length ? shape : leg.stops.map((s) => [s.lat, s.lon]);

function plateElement(line: string) {
  const element = document.createElement("div");
  element.className = "punto-plate";
  element.dataset.plate = "";
  element.textContent = line; // from the data: text, never HTML
  return element;
}

/** The trip on a map: each bus's line (ridden grey, current blue, later light blue), the walks
 * between them as grey dots, the rider's stops, each bus's plate, the bus and the
 * destination. */
export default function TripMap({ legs, shapes, walks, destination, bus, origin = null, frame = "" }: TripMapProps) {
  const box = useRef<HTMLDivElement>(null);
  const { map, failed } = useMapLibre(box, { center: lonLat(destination), zoom: 12 });
  const framed = useRef<string | null>(null);
  const originPin = useRef<Marker | null>(null);
  const destinationPin = useRef<Marker | null>(null);
  const drawnBus = useRef<DrawnBus | null>(null);

  // The layers, once the map is ready.
  useEffect(() => {
    if (!map) return;
    map.addSource("trip-lines", { type: "geojson", data: collection([]) });
    map.addSource("trip-walks", { type: "geojson", data: collection([]) });
    map.addSource("trip-stops", { type: "geojson", data: collection([]) });
    // Its own source: without the font files only the names are missing, not the stops.
    map.addSource("trip-names", { type: "geojson", data: collection([]) });
    map.addLayer({
      id: "trip-lines",
      type: "line",
      source: "trip-lines",
      layout: { "line-cap": "round", "line-join": "round" },
      paint: {
        "line-color": ["match", ["get", "state"], "done", lineStyle.done.color, "riding", lineStyle.riding.color, lineStyle.waiting.color],
        "line-width": ["match", ["get", "state"], "waiting", lineStyle.waiting.width, lineStyle.riding.width],
      },
    });
    map.addLayer({
      id: "trip-walks",
      type: "line",
      source: "trip-walks",
      layout: { "line-cap": WALK.cap },
      paint: { "line-color": WALK.color, "line-width": WALK.width, "line-dasharray": [...WALK.dash] },
    });
    map.addLayer({
      id: "trip-stops",
      type: "circle",
      source: "trip-stops",
      paint: {
        "circle-radius": ["get", "radius"],
        "circle-color": ["get", "fill"],
        "circle-stroke-color": ["get", "ring"],
        "circle-stroke-width": ["get", "ringWidth"],
      },
    });
    map.addLayer({
      id: "trip-names",
      type: "symbol",
      source: "trip-names",
      layout: {
        "text-field": ["get", "name"],
        "text-font": ["Noto Sans Medium"],
        "text-size": 14,
        // Beside the stop, wherever there is room; two names that collide: one shows.
        "text-variable-anchor": ["left", "right", "top", "bottom"],
        "text-radial-offset": 1,
      },
      paint: { "text-color": "#142038", "text-halo-color": "#ffffff", "text-halo-width": 2 },
    });
  }, [map]);

  // The data, on every refresh: the same map, new data.
  useEffect(() => {
    if (!map) return;
    const set = (id: string, value: GeoJSON.FeatureCollection) => (map.getSource(id) as GeoJSONSource | undefined)?.setData(value);
    set("trip-lines", linesOf(legs, shapes));
    set("trip-walks", walksOf(walks));
    set("trip-stops", stopsOf(legs));
    set("trip-names", namesOf(legs));
    destinationPin.current ??= new Marker({ element: markerElement('<span class="punto-pin punto-pin-origin"></span>') })
      .setLngLat(lonLat(destination))
      .addTo(map);
    destinationPin.current.setLngLat(lonLat(destination));
    if (!origin) {
      originPin.current?.remove();
      originPin.current = null;
    } else {
      originPin.current ??= new Marker({ element: markerElement('<span class="punto-pin punto-pin-start"></span>') })
        .setLngLat(lonLat(origin))
        .addTo(map);
      originPin.current.setLngLat(lonLat(origin));
    }
    const on = legs.findIndex((leg) => leg.state === "riding");
    drawnBus.current = moveBus(map, drawnBus.current, bus, on, on < 0 ? [] : lineOf(legs[on], shapes[on]));
    const points = [...legs.flatMap((l) => l.stops.map((s) => [s.lon, s.lat])), lonLat(destination), ...(origin ? [lonLat(origin)] : [])];
    if (framed.current !== frame && points.length > 1) {
      framed.current = frame; // once the trip's points are known, not on every refresh
      const lons = points.map((p) => p[0]);
      const lats = points.map((p) => p[1]);
      map.fitBounds(
        [
          [Math.min(...lons), Math.min(...lats)],
          [Math.max(...lons), Math.max(...lats)],
        ],
        // More room on the left: the plates hang there beside their line.
        { padding: { top: 48, bottom: 56, left: 92, right: 64 }, maxZoom: 15, animate: false },
      );
    }
  }, [map, legs, shapes, walks, destination, bus, origin, frame]);

  // Leaving the screen stops the bus.
  useEffect(() => () => cancelAnimationFrame(drawnBus.current?.frame ?? 0), []);

  // The plates: placed again only when a line changes, not on every refresh.
  const plates = JSON.stringify(legs.map((leg, i) => [leg.line.short_name, middle(lineOf(leg, shapes[i]))]));
  useEffect(() => {
    if (!map) return;
    const placed = (JSON.parse(plates) as [string, Point][]).map(([line, at]) =>
      new Marker({ element: plateElement(line), offset: [-38, 0] }) // beside the line: the bus is on it
        .setLngLat(lonLat(at)).addTo(map),
    );
    return () => placed.forEach((marker) => marker.remove());
  }, [map, plates]);

  if (failed)
    return (
      <div className="size-full flex items-center justify-center bg-ground text-sm text-ink-soft">{strings.mapUnavailable}</div>
    );
  return <div ref={box} className="size-full" />;
}

type DrawnBus = {
  marker: Marker;
  leg: number; // which of the trip's buses it is
  target: Point; // where it is, or is gliding to
  frame: number; // the glide's next frame
};

const busLook = (bus: TrackBus) => `punto-bus${bus.source === "estimated" ? " punto-bus-estimated" : ""}`;

/** The bus at its new place: it glides there along its line until the next refresh. It jumps
 * after a long gap, when it is another bus, and for a rider who asked for less motion. */
function moveBus(map: Map, drawn: DrawnBus | null, bus: TrackBus | null, leg: number, line: Point[]): DrawnBus | null {
  if (!bus || (drawn && drawn.leg !== leg)) {
    if (drawn) {
      cancelAnimationFrame(drawn.frame);
      drawn.marker.remove();
    }
    if (!bus) return null;
    drawn = null;
  }
  const target: Point = [bus.lat, bus.lon];
  if (!drawn) {
    const marker = new Marker({
      element: markerElement(`<span class="${busLook(bus)}"></span>`),
      subpixelPositioning: true, // a slow glide would step from pixel to pixel
    })
      .setLngLat(lonLat(target))
      .addTo(map);
    return { marker, leg, target, frame: 0 };
  }
  const { marker } = drawn;
  marker.getElement().firstElementChild!.className = busLook(bus);
  if (drawn.target[0] === target[0] && drawn.target[1] === target[1]) return drawn; // let it arrive
  cancelAnimationFrame(drawn.frame);
  const now = marker.getLngLat();
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const way = still ? null : glidePath(line, [now.lat, now.lng], target);
  const next: DrawnBus = { marker, leg, target, frame: 0 };
  if (!way) {
    marker.setLngLat(lonLat(target));
    return next;
  }
  const start = performance.now();
  const step = () => {
    const part = (performance.now() - start) / EVERY_MS;
    marker.setLngLat(lonLat(pointAlong(way, part)));
    if (part < 1) next.frame = requestAnimationFrame(step);
  };
  next.frame = requestAnimationFrame(step);
  return next;
}
