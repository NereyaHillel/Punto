"use client";

import { type GeoJSONSource, type Map, type MapLayerMouseEvent, Marker, Popup } from "maplibre-gl";
import { useEffect, useRef } from "react";

import { getStopsInBox } from "@/lib/api";
import { stopsInView } from "@/lib/stops-in-view";
import type { Place, StopItem } from "@/lib/types";
import { strings } from "@/lib/strings";
import { useMapLibre } from "@/lib/use-maplibre";

export type End = "origin" | "destination";

export type PlaceMapProps = {
  origin: Place;
  destination: Place;
  onMove: (end: End, lat: number, lon: number) => void;
  /** A bus stop was tapped: the card decides which end it replaces. */
  onStop: (stop: StopItem) => void;
};

const EMPTY = { type: "FeatureCollection" as const, features: [] };

const pinElement = (end: End) => {
  const element = document.createElement("div");
  element.innerHTML = `<span class="punto-pin punto-pin-${end}"></span>`;
  return element;
};

const stopsGeoJson = (stops: StopItem[]) => ({
  type: "FeatureCollection" as const,
  features: stops.map((s) => ({
    type: "Feature" as const,
    geometry: { type: "Point" as const, coordinates: [s.lon, s.lat] },
    properties: { code: s.code, label: `${s.name_he} (${s.code})` },
  })),
});

/** Frames both places once, when the card opens (a tap or a drag keeps the rider's zoom). */
function frame(map: Map, a: Place, b: Place) {
  const bounds: [[number, number], [number, number]] = [
    [Math.min(a.lon, b.lon), Math.min(a.lat, b.lat)],
    [Math.max(a.lon, b.lon), Math.max(a.lat, b.lat)],
  ];
  map.fitBounds(bounds, { padding: 28, maxZoom: 15, animate: false });
}

/** Origin and destination as draggable pins, and the bus stops around them to tap
 * (zoomed in only). MapLibre with Punto's own map (map-tiles design). */
export default function PlaceMap({ origin, destination, onMove, onStop }: PlaceMapProps) {
  const box = useRef<HTMLDivElement>(null);
  const latest = useRef({ origin, destination, onMove, onStop });
  useEffect(() => {
    latest.current = { origin, destination, onMove, onStop };
  });
  const { map, failed } = useMapLibre(box, {
    center: [origin.lon, origin.lat],
    zoom: 13,
    onReady: (m) => frame(m, latest.current.origin, latest.current.destination),
  });

  // The two pins, created once the map is ready, moved when the places change.
  const pins = useRef<Record<End, Marker> | null>(null);
  useEffect(() => {
    if (!map) return;
    const make = (end: End) => {
      const marker = new Marker({ element: pinElement(end), draggable: true });
      marker.on("dragend", () => {
        const { lng, lat } = marker.getLngLat();
        latest.current.onMove(end, lat, lng);
      });
      const place = latest.current[end];
      return marker.setLngLat([place.lon, place.lat]).addTo(map); // a position before addTo
    };
    pins.current = { origin: make("origin"), destination: make("destination") };
    return () => {
      pins.current?.origin.remove();
      pins.current?.destination.remove();
      pins.current = null;
    };
  }, [map]);
  useEffect(() => {
    pins.current?.origin.setLngLat([origin.lon, origin.lat]);
    pins.current?.destination.setLngLat([destination.lon, destination.lat]);
  }, [map, origin, destination]);

  // The bus stops in view, from zoom 14.
  useEffect(() => {
    if (!map) return;
    let shown: StopItem[] = [];
    map.addSource("stops", { type: "geojson", data: EMPTY });
    map.addLayer({
      id: "stops",
      type: "circle",
      source: "stops",
      paint: { "circle-radius": 6, "circle-color": "#1b4fd1", "circle-stroke-color": "#fff", "circle-stroke-width": 2 },
    });
    const view = stopsInView(getStopsInBox, (stops) => {
      shown = stops;
      (map.getSource("stops") as GeoJSONSource | undefined)?.setData(stopsGeoJson(stops));
    });
    const look = () => {
      const b = map.getBounds();
      view([b.getWest(), b.getSouth(), b.getEast(), b.getNorth()], map.getZoom());
    };
    const popup = new Popup({ closeButton: false, closeOnClick: false });
    const tap = (e: MapLayerMouseEvent) => {
      const code = e.features?.[0]?.properties?.code;
      const stop = shown.find((s) => s.code === code);
      if (stop) latest.current.onStop(stop);
    };
    const hover = (e: MapLayerMouseEvent) => {
      const feature = e.features?.[0];
      if (!feature || feature.geometry.type !== "Point") return;
      map.getCanvas().style.cursor = "pointer";
      popup.setLngLat(feature.geometry.coordinates as [number, number]).setText(String(feature.properties?.label)).addTo(map);
    };
    const leave = () => {
      map.getCanvas().style.cursor = "";
      popup.remove();
    };
    map.on("moveend", look);
    map.on("click", "stops", tap);
    map.on("mouseenter", "stops", hover);
    map.on("mouseleave", "stops", leave);
    look();
    return () => view.stop();
  }, [map]);

  if (failed)
    return (
      <div className="h-56 w-full overflow-hidden rounded-xl flex items-center justify-center bg-ground text-sm text-ink-soft">{strings.mapUnavailable}</div>
    );
  return <div ref={box} className="h-56 w-full overflow-hidden rounded-xl" />;
}
