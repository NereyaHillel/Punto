// A stand-in for maplibre-gl in jsdom (no WebGL): records what the maps ask of it.
import { vi } from "vitest";

type Handler = (event?: unknown) => void;

export class FakeMap {
  static last: FakeMap | null = null;
  static noWebGl = false; // the next map fails as on a browser without WebGL
  handlers: Record<string, Handler[]> = {};
  layerHandlers: Record<string, Handler[]> = {};
  sources: Record<string, { data: unknown; setData: (d: unknown) => void }> = {};
  layers: Record<string, unknown>[] = [];
  zoom: number;
  fitBounds = vi.fn();
  removed = false;
  constructor(public options: { zoom: number; center: [number, number] }) {
    if (FakeMap.noWebGl) throw new Error("Failed to initialize WebGL");
    this.zoom = options.zoom;
    FakeMap.last = this;
  }
  on(event: string, layerOrFn: string | Handler, fn?: Handler) {
    if (typeof layerOrFn === "string") (this.layerHandlers[`${event}:${layerOrFn}`] ??= []).push(fn!);
    else (this.handlers[event] ??= []).push(layerOrFn);
    return this;
  }
  once(event: string, fn: Handler) {
    return this.on(event, fn);
  }
  off() {
    return this;
  }
  fire(event: string, payload?: unknown) {
    for (const fn of this.handlers[event] ?? []) fn(payload);
  }
  fireLayer(event: string, layer: string, payload?: unknown) {
    for (const fn of this.layerHandlers[`${event}:${layer}`] ?? []) fn(payload);
  }
  addControl = vi.fn();
  addSource(id: string, spec: { data: unknown }) {
    const source = { data: spec.data, setData: (d: unknown) => (source.data = d) };
    this.sources[id] = source;
  }
  getSource(id: string) {
    return this.sources[id];
  }
  addLayer(layer: Record<string, unknown>) {
    this.layers.push(layer);
  }
  getLayer(id: string) {
    return this.layers.find((l) => l.id === id);
  }
  getZoom() {
    return this.zoom;
  }
  getBounds() {
    return { getWest: () => 34.7, getSouth: () => 32, getEast: () => 34.9, getNorth: () => 32.2 };
  }
  getCanvas() {
    return { style: {} as Record<string, string> };
  }
  getContainer() {
    return document.createElement("div");
  }
  remove() {
    this.removed = true;
  }
}

export class FakeMarker {
  static all: FakeMarker[] = [];
  lngLat: [number, number] = [0, 0];
  handlers: Record<string, Handler> = {};
  constructor(public options: { element?: HTMLElement; draggable?: boolean } = {}) {
    FakeMarker.all.push(this);
  }
  setLngLat(ll: [number, number]) {
    this.lngLat = ll;
    return this;
  }
  getLngLat() {
    return { lng: this.lngLat[0], lat: this.lngLat[1] };
  }
  addTo() {
    return this;
  }
  on(event: string, fn: Handler) {
    this.handlers[event] = fn;
    return this;
  }
  getElement() {
    return this.options.element!;
  }
  removed = false;
  remove() {
    this.removed = true;
  }
}

export class FakePopup {
  setLngLat() {
    return this;
  }
  setText() {
    return this;
  }
  addTo() {
    return this;
  }
  remove() {}
}

const named = {
  Map: FakeMap,
  Marker: FakeMarker,
  Popup: FakePopup,
  AttributionControl: class {},
  getVersion: () => "0.0.0",
  getRTLTextPluginStatus: () => "loaded",
  setRTLTextPlugin: vi.fn(),
  setWorkerUrl: vi.fn(),
};
// maplibre-gl 6 has named exports only.
export const fakeMaplibre = { ...named, default: named };

export function resetFakes() {
  FakeMap.last = null;
  FakeMap.noWebGl = false;
  FakeMarker.all = [];
}
