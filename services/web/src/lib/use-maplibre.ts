"use client";

// One MapLibre map per mounted component (map-tiles design): our style, our protocols,
// the credit; removed on unmount (safe under React's strict-mode double mount).
import { addProtocol, getRTLTextPluginStatus, Map, setRTLTextPlugin, setWorkerUrl } from "maplibre-gl";
import { Protocol } from "pmtiles";
import { type RefObject, useEffect, useState } from "react";

import { addCredit } from "@/lib/map-credit";
import { mapFiles, mapStyle } from "@/lib/map-style";

import "maplibre-gl/dist/maplibre-gl.css";

let registered = false;

/** MapLibre's worker, the pmtiles:// protocol and the right-to-left text plugin, once per page. */
export function registerMapProtocols(origin: string): void {
  if (registered) return;
  registered = true;
  // The worker that draws tiles: copied into public/ at build (scripts/copy-maplibre-worker.mjs).
  setWorkerUrl(`${origin}/maplibre/maplibre-gl-worker.mjs`);
  addProtocol("pmtiles", new Protocol().tile);
  if (getRTLTextPluginStatus() === "unavailable") {
    void setRTLTextPlugin(`${mapFiles(origin)}/mapbox-gl-rtl-text.js`, true);
  }
}

export type MapOptions = {
  center: [number, number]; // [lon, lat]: MapLibre's order
  zoom: number;
  onReady?: (map: Map) => void; // once the style is ready (tiles may still be coming)
};

/** `map` once its style is ready: our pins and layers go on then, without waiting for the
 * background tiles. `failed` when no map can be made (no WebGL): show something else. */
export function useMapLibre(
  container: RefObject<HTMLDivElement | null>,
  options: MapOptions,
): { map: Map | null; failed: boolean } {
  const [map, setMap] = useState<Map | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const element = container.current;
    if (!element) return;
    const origin = window.location.origin;
    let created: Map;
    try {
      registerMapProtocols(origin);
      created = new Map({
        container: element,
        style: mapStyle(origin),
        center: options.center,
        zoom: options.zoom,
        attributionControl: false,
      });
    } catch {
      // A browser without WebGL: the rest of the screen must keep working.
      queueMicrotask(() => setFailed(true));
      return;
    }
    addCredit(created);
    // A missing map file (a fresh server) is not an error worth a console shout: our own
    // layers still draw on the plain background.
    created.on("error", () => {});
    created.once("style.load", () => {
      setMap(created);
      options.onReady?.(created);
    });
    return () => {
      created.remove();
      setMap(null);
    };
    // once per mount: later option changes are the component's to apply
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return { map, failed };
}
