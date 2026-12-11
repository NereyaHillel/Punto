"use client";

import L from "leaflet";
import { useEffect, useState } from "react";
import { CircleMarker, MapContainer, Marker, TileLayer, Tooltip, useMap, useMapEvents } from "react-leaflet";

import { getStopsInBox } from "@/lib/api";
import { stopsInView } from "@/lib/stops-in-view";
import type { Place, StopItem } from "@/lib/types";

import "leaflet/dist/leaflet.css";

export type End = "origin" | "destination";

export type PlaceMapProps = {
  origin: Place;
  destination: Place;
  onMove: (end: End, lat: number, lon: number) => void;
  /** A bus stop was tapped: the card decides which end it replaces. */
  onStop: (stop: StopItem) => void;
};

const pin = (end: End) =>
  L.divIcon({
    className: "",
    html: `<span class="punto-pin punto-pin-${end}"></span>`,
    iconSize: [22, 22],
    iconAnchor: [11, 11],
  });

/** Frames the places when the card opens, and only then: a tapped stop or a dragged pin
 * keeps the rider's zoom (stops show only when zoomed in). Each confirm card is its own map. */
export function Fit({ points }: { points: [number, number][] }) {
  const map = useMap();
  useEffect(() => {
    map.fitBounds(L.latLngBounds(points), { padding: [28, 28], maxZoom: 16, animate: false });
    // once, on the places the card opened with
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map]);
  return null;
}

/** The bus stops in view (zoomed in only), each a dot to tap, its name on hover. */
function Stops({ onStop }: { onStop: (stop: StopItem) => void }) {
  const [stops, setStops] = useState<StopItem[]>([]);
  const [view] = useState(() => stopsInView(getStopsInBox, setStops));
  const map = useMapEvents({
    moveend: () => look(),
  });
  const look = () => {
    const b = map.getBounds();
    view([b.getWest(), b.getSouth(), b.getEast(), b.getNorth()], map.getZoom());
  };
  useEffect(() => {
    look();
    return view.stop;
    // once, when the map is ready; moveend does the rest
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return stops.map((stop) => (
    <CircleMarker
      key={stop.code}
      center={[stop.lat, stop.lon]}
      radius={6}
      pathOptions={{ color: "#fff", weight: 2, fillColor: "#1b4fd1", fillOpacity: 0.9 }}
      eventHandlers={{ click: () => onStop(stop) }}
    >
      <Tooltip>{`${stop.name_he} (${stop.code})`}</Tooltip>
    </CircleMarker>
  ));
}

/** Origin and destination as draggable pins, and the bus stops around them to tap. */
export default function PlaceMap({ origin, destination, onMove, onStop }: PlaceMapProps) {
  const ends: [End, Place][] = [
    ["origin", origin],
    ["destination", destination],
  ];
  return (
    <MapContainer center={[origin.lat, origin.lon]} zoom={14} scrollWheelZoom={false} className="h-56 w-full rounded-xl">
      <TileLayer
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
        url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
      />
      <Fit points={ends.map(([, p]) => [p.lat, p.lon])} />
      <Stops onStop={onStop} />
      {ends.map(([end, place]) => (
        <Marker
          key={`${end}-${place.lat}-${place.lon}`}
          position={[place.lat, place.lon]}
          icon={pin(end)}
          draggable
          eventHandlers={{
            dragend: (e) => {
              const { lat, lng } = (e.target as L.Marker).getLatLng();
              onMove(end, lat, lng);
            },
          }}
        />
      ))}
    </MapContainer>
  );
}
