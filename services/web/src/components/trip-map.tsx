"use client";

import L from "leaflet";
import { useEffect } from "react";
import { CircleMarker, MapContainer, Marker, Polyline, TileLayer, useMap } from "react-leaflet";

import type { TrackBus, TrackedLeg } from "@/lib/types";

import "leaflet/dist/leaflet.css";

type Point = [number, number];

export type TripMapProps = {
  legs: TrackedLeg[];
  shapes: (Point[] | null | undefined)[]; // each bus's line, cut to the rider's stops
  walks: [Point, Point][]; // between buses: from where one stops to where the next boards
  destination: Point;
  bus: TrackBus | null; // the current bus, if any
};

const ROAD = "#1b4fd1";
const PASSED = "#9aa5b5";
const LATER = "#6f8fdc";
const style = {
  done: { color: PASSED, weight: 6 },
  riding: { color: ROAD, weight: 6 },
  waiting: { color: LATER, weight: 5, dashArray: "10 7" },
} as const;

const busIcon = (estimated: boolean) =>
  L.divIcon({
    className: "",
    html: `<span class="punto-bus${estimated ? " punto-bus-estimated" : ""}"></span>`,
    iconSize: [30, 30],
    iconAnchor: [15, 15],
  });
const destinationIcon = L.divIcon({ className: "", html: '<span class="punto-pin punto-pin-origin"></span>', iconSize: [22, 22], iconAnchor: [11, 11] });

function Fit({ points }: { points: Point[] }) {
  const map = useMap();
  const key = points.length;
  useEffect(() => {
    if (points.length) map.fitBounds(L.latLngBounds(points), { padding: [28, 28], maxZoom: 16, animate: false });
    // fit once the trip's points are known, not on every refresh
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, key]);
  return null;
}

/** The trip on a map: each bus's line (ridden grey, current blue, later dashed), the walks
 * between them dotted, the rider's stops, the bus and the destination. */
export default function TripMap({ legs, shapes, walks, destination, bus }: TripMapProps) {
  const stops = legs.flatMap((leg) => leg.stops.map((s) => ({ s, state: leg.state })));
  const all: Point[] = [...stops.map(({ s }) => [s.lat, s.lon] as Point), destination];
  return (
    <MapContainer center={destination} zoom={13} className="size-full min-h-80">
      <TileLayer
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
        url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
      />
      <Fit points={all} />
      {legs.map((leg, i) => {
        const line = shapes[i] ?? leg.stops.map((s) => [s.lat, s.lon] as Point);
        return <Polyline key={leg.trip.id + i} positions={line} pathOptions={style[leg.state]} />;
      })}
      {walks.map((walk, i) => (
        <Polyline key={`walk-${i}`} positions={walk} pathOptions={{ color: "#4a5568", weight: 3, dashArray: "2 6" }} />
      ))}
      {stops.map(({ s, state }, i) => (
        <CircleMarker
          key={`${s.code}-${i}`}
          center={[s.lat, s.lon]}
          radius={s.role === "between" ? 5 : 8}
          pathOptions={{
            color: s.passed || state === "done" ? PASSED : state === "waiting" ? LATER : ROAD,
            fillColor: s.role === "between" ? (s.passed ? PASSED : ROAD) : "#fff",
            fillOpacity: 1,
            weight: s.role === "between" ? 0 : 4,
          }}
        />
      ))}
      {bus && <Marker position={[bus.lat, bus.lon]} icon={busIcon(bus.source === "estimated")} />}
      <Marker position={destination} icon={destinationIcon} />
    </MapContainer>
  );
}
