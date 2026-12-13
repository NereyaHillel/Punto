// @vitest-environment jsdom
import { act, cleanup, render, screen } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { AppFrame } from "@/components/app-frame";
import { stubWidth } from "@/test/width";

let resizeTo: (wide: boolean) => void;
beforeEach(() => {
  resizeTo = stubWidth(false);
});
afterEach(cleanup);

const page = <AppFrame sidebar={<p>צד</p>} map={<div data-testid="map" />} />;

it("a phone has no map beside the chat", () => {
  render(page);
  expect(screen.getByText("צד")).toBeTruthy();
  expect(screen.queryByTestId("map")).toBeNull();
});

it("a PC has the sidebar and the map", () => {
  stubWidth(true);
  render(page);
  expect(screen.getByText("צד")).toBeTruthy();
  expect(screen.getByTestId("map")).toBeTruthy();
});

it("follows the window across 1024 px", () => {
  render(page);
  act(() => resizeTo(true));
  expect(screen.getByTestId("map")).toBeTruthy();
  act(() => resizeTo(false));
  expect(screen.queryByTestId("map")).toBeNull();
});

it("the server renders the sidebar and no map", () => {
  const html = renderToString(page);
  expect(html).toContain("צד");
  expect(html).not.toContain("data-map-slot");
});

it("a browser without matchMedia gets the phone layout", () => {
  vi.stubGlobal("matchMedia", undefined);
  render(page);
  expect(screen.queryByTestId("map")).toBeNull();
});
