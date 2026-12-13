import { expect, it } from "vitest";

import { tripHeadline } from "@/lib/trip-headline";
import { JOURNEY, RIDING, RIDING_173, WAITING_444 } from "@/lib/trip-samples";
import type { JourneyTracking } from "@/lib/types";

const on173 = (over: object): JourneyTracking => ({ ...RIDING, legs: [{ ...RIDING_173, ...over }, WAITING_444] });
const waiting = on173({ state: "waiting", bus_after: -1, stops_to_go: 4 });
const on444: JourneyTracking = {
  ...RIDING, current_leg: 1,
  legs: [{ ...RIDING_173, state: "done" }, { ...WAITING_444, state: "riding", bus_after: 0, stops_to_go: 2 }],
};

it.each<[string, JourneyTracking | null | undefined, string, string | null, string | null]>([
  ["a change ahead", RIDING, "עוד 2 תחנות", "12:45", "עד ההחלפה בצומת חבל מודיעין"],
  ["the last bus", on444, "עוד 2 תחנות", "12:58", "עד שיורדים בשוהם מרכז"],
  ["one stop left", on173({ stops_to_go: 1 }), "עוד תחנה אחת", "12:45", "עד ההחלפה בצומת חבל מודיעין"],
  ["waiting for a bus", waiting, "קו 173", "12:36", "עולים בברקת"],
  ["no stop count", on173({ stops_to_go: null }), "צומת חבל מודיעין", "12:45", "יורדים כאן"],
  ["the first bus already left", { ...waiting, missed: { kind: "first_bus", fallback_min: null } }, "שוהם מרכז", null, null],
  ["arrived", { ...RIDING, current_leg: null }, "הגעתם", null, "שוהם מרכז"],
  ["loading", undefined, "שוהם מרכז", "13:00", null],
  ["no data", null, "שוהם מרכז", "13:00", null],
])("%s", (_name, tracking, title, time, detail) => {
  expect(tripHeadline(JOURNEY, tracking)).toEqual({ title, time, detail });
});
