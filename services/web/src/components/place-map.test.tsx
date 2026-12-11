// @vitest-environment jsdom
import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

const { fitBounds, map } = vi.hoisted(() => {
  const fitBounds = vi.fn();
  return { fitBounds, map: { fitBounds } }; // useMap gives the same map every render
});
vi.mock("leaflet", () => ({ default: { divIcon: () => ({}), latLngBounds: (p: unknown) => p } }));
vi.mock("leaflet/dist/leaflet.css", () => ({}));
vi.mock("react-leaflet", () => ({ useMap: () => map }));

import { Fit } from "@/components/place-map";

afterEach(cleanup);

it("frames the places once: a tap or a drag doesn't zoom the map back out", () => {
  const { rerender } = render(<Fit points={[[32, 34.8], [32.1, 34.9]]} />);
  rerender(<Fit points={[[32.05, 34.85], [32.1, 34.9]]} />);
  expect(fitBounds).toHaveBeenCalledOnce();
});
