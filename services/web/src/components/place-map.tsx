"use client";

import L from "leaflet";
import { useEffect } from "react";
import { MapContainer, Marker, TileLayer, useMap } from "react-leaflet";

import type { Place } from "@/lib/types";

import "leaflet/dist/leaflet.css";

export type End = "origin" | "destination";

export type PlaceMapProps = {
  origin: Place;
  destination: Place;
  /** Other places the rider might have meant, shown as small dots to tap. */
  originCandidates: Place[];
  destinationCandidates: Place[];
  onMove: (end: End, lat: number, lon: number) => void;
  onPick: (end: End, place: Place) => void;
};

const pin = (end: End) =>
  L.divIcon({
    className: "",
    html: `<span class="punto-pin punto-pin-${end}"></span>`,
    iconSize: [22, 22],
    iconAnchor: [11, 11],
  });
const dot = L.divIcon({
  className: "",
  html: `<span class="punto-pin punto-pin-dot"></span>`,
  iconSize: [14, 14],
  iconAnchor: [7, 7],
});

function Fit({ points }: { points: [number, number][] }) {
  const map = useMap();
  const key = points.map((p) => p.join(",")).join(";");
  useEffect(() => {
    map.fitBounds(L.latLngBounds(points), { padding: [28, 28], maxZoom: 16, animate: false });
    // re-fit only when the places change
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, key]);
  return null;
}

/** Origin and destination as draggable pins, other candidates as tappable dots. */
export default function PlaceMap(props: PlaceMapProps) {
  const { origin, destination } = props;
  const ends: [End, Place][] = [
    ["origin", origin],
    ["destination", destination],
  ];
  const others: [End, Place][] = [
    ...props.originCandidates.filter((p) => p !== origin).map((p): [End, Place] => ["origin", p]),
    ...props.destinationCandidates.filter((p) => p !== destination).map((p): [End, Place] => ["destination", p]),
  ];
  return (
    <MapContainer
      center={[origin.lat, origin.lon]}
      zoom={14}
      scrollWheelZoom={false}
      className="h-56 w-full rounded-xl"
    >
      <TileLayer
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
        url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
      />
      {/* Frame the two chosen places; far-away candidates stay off-screen until tapped. */}
      <Fit points={ends.map(([, p]) => [p.lat, p.lon])} />
      {ends.map(([end, place]) => (
        <Marker
          key={`${end}-${place.lat}-${place.lon}`}
          position={[place.lat, place.lon]}
          icon={pin(end)}
          draggable
          eventHandlers={{
            dragend: (e) => {
              const { lat, lng } = (e.target as L.Marker).getLatLng();
              props.onMove(end, lat, lng);
            },
          }}
        />
      ))}
      {others.map(([end, place]) => (
        <Marker
          key={`dot-${end}-${place.lat}-${place.lon}`}
          position={[place.lat, place.lon]}
          icon={dot}
          eventHandlers={{ click: () => props.onPick(end, place) }}
        />
      ))}
    </MapContainer>
  );
}
