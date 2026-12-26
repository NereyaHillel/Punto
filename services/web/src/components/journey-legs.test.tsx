// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";

import { JourneyLegs } from "@/components/journey-legs";
import { strings } from "@/lib/strings";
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
