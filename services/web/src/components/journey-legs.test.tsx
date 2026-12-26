// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";

import { JourneyLegs } from "@/components/journey-legs";
import { strings } from "@/lib/strings";
import { JOURNEY } from "@/lib/trip-samples";
import type { Reliability } from "@/lib/types";
import { journey } from "@/lib/use-journey.test";

const answer = (status: Reliability["status"], pct: number | null = null) =>
  ({ status, retry_after_s: null, selected: pct == null ? null : { on_time_pct: pct } }) as Reliability;

afterEach(cleanup);

it.each([
  ["loading", undefined, "\u00a0"],
  ["failed", null, strings.options.noFigures],
  ["unavailable", answer("unavailable"), strings.options.noFigures],
  ["calculating", answer("calculating"), strings.options.noFigures],
  ["ready", answer("ready", 62), strings.options.onTimeOf(62)],
])("shows no loading animation when %s, and the line keeps its height", (_, value, text) => {
  const { container } = render(<JourneyLegs journey={journey()} check={null} reliability={[value, value]} />);
  expect(container.querySelector(".animate-pulse")).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
  const shown = [...container.querySelectorAll("[data-on-time]")].map((e) => e.textContent);
  expect(shown).toEqual([text, text]);
});

it("begins with the walk to the first stop, unless there is none", () => {
  const { container, rerender } = render(<JourneyLegs journey={JOURNEY} check={null} reliability={[]} />);
  const first = container.querySelector("li")!;
  expect(first.textContent).toBe("הולכים 300 מ' (4 דק') לברקת");
  expect(first.querySelector("[data-walker]")).toBeTruthy();
  rerender(<JourneyLegs journey={{ ...JOURNEY, access_walk: { walk_m: 0, walk_min: 0 } }} check={null} reliability={[]} />);
  expect(container.querySelector("li")!.textContent).toContain("173");
});

it("ends with the walk to the destination, or at the last stop when there is none", () => {
  const { container, rerender } = render(<JourneyLegs journey={JOURNEY} check={null} reliability={[]} />);
  const last = () => [...container.querySelectorAll("li")].slice(-2).map((li) => li.textContent);
  expect(last()).toEqual(["יורדים בשוהם מרכז (12:58)", "הולכים 2 דק' ליעד · מגיעים 13:00"]);
  rerender(<JourneyLegs journey={{ ...JOURNEY, egress_walk: { walk_m: 0, walk_min: 0 } }} check={null} reliability={[]} />);
  expect(last()[1]).toBe("יורדים בשוהם מרכז. מגיעים 13:00.");
});
