// Sample answers for the trip screen's tests (not used by the app): a Barkat → Shoham
// trip on 173 then 444, as transit sends it.
import type { Journey, JourneyTracking, Leg, TrackedLeg, TrackedStop } from "@/lib/types";

const at = (hhmm: string) => `2026-12-09T${hhmm}:00+02:00`;

const call = (code: number, name: string, hhmm: string, index: number) => ({
  code, name_he: name, name_en: null, lat: 32 + code / 1e6, lon: 34.9,
  time: at(hhmm), scheduled_time: at(hhmm), stop_index: index,
});

const leg = (line: string, board: ReturnType<typeof call>, alight: ReturnType<typeof call>): Leg => ({
  line: { short_name: line, line_ref: Number(line), agency_id: 3, headsign: "שוהם" },
  trip: { id: `T${line}`, service_date: "2026-12-09" },
  board, alight, delay_min: null, gps_age_min: null, source: "timetable",
});

export const JOURNEY: Journey = {
  id: "j1",
  legs: [
    leg("173", call(39781, "ברקת", "12:35", 3), call(35537, "צומת חבל מודיעין", "12:44", 6)),
    leg("444", call(35526, "חבל מודיעין", "12:50", 2), call(40001, "שוהם מרכז", "12:58", 4)),
  ],
  connections: [{ walk_m: 116, walk_min: 2, slack_min: 4, risk: "tight", basis: "default", fallback_min: 55 }],
  access_walk: { walk_m: 300, walk_min: 4 }, egress_walk: { walk_m: 130, walk_min: 2 },
  leave_at: at("12:31"), arrive_at: at("13:00"), total_min: 29, walk_m: 546, buses: 2,
  slower_than_walking: false, trust: "orange",
  trust_reason: {
    kind: "change_risk", stop_code: 35537, stop_name_he: "צומת חבל מודיעין", stop_name_en: null,
    line: "173", slack_min: 4, delay_min: null, on_time_pct: null, gps_age_min: null,
  },
};

const stop = (
  code: number, name: string, scheduled: string, expected: string, passed: boolean,
  role: TrackedStop["role"],
): TrackedStop => ({
  code, name_he: name, name_en: null, lat: 32 + code / 1e6, lon: 34.9,
  scheduled_at: at(scheduled), expected_at: at(expected), passed, role,
});

export const RIDING_173: TrackedLeg = {
  line: JOURNEY.legs[0].line,
  trip: JOURNEY.legs[0].trip,
  state: "riding",
  stops: [
    stop(39781, "ברקת", "12:35", "12:36", true, "board"),
    stop(39790, "הגפן", "12:38", "12:39", true, "between"),
    stop(39795, "הזית", "12:41", "12:42", false, "between"),
    stop(35537, "צומת חבל מודיעין", "12:44", "12:45", false, "alight"),
  ],
  bus: {
    source: "live", state: "on_route", lat: 32.04, lon: 34.9, delay_min: 1, gps_age_min: 0,
    last_seen: { lat: 32.04, lon: 34.9, at: at("12:40") },
  },
  bus_after: 1,
  stops_to_go: 2,
};

export const WAITING_444: TrackedLeg = {
  line: JOURNEY.legs[1].line,
  trip: JOURNEY.legs[1].trip,
  state: "waiting",
  stops: [
    stop(35526, "חבל מודיעין", "12:50", "12:50", false, "board"),
    stop(35600, "שוהם צפון", "12:54", "12:54", false, "between"),
    stop(40001, "שוהם מרכז", "12:58", "12:58", false, "alight"),
  ],
  bus: {
    source: "estimated", state: "not_started", lat: 31.99, lon: 34.95, delay_min: null,
    gps_age_min: null, last_seen: null,
  },
  bus_after: -1,
  stops_to_go: null,
};

export const RIDING: JourneyTracking = {
  current_leg: 0,
  legs: [RIDING_173, WAITING_444],
  check: {
    legs: [
      { minutes: 0, eta: at("12:36"), delay_min: 1, gps_age_min: 0, source: "live", passed: "yes" },
      { minutes: 10, eta: at("12:50"), delay_min: null, gps_age_min: null, source: "timetable", passed: "no" },
    ],
    connections: [{ walk_m: 116, walk_min: 2, slack_min: 3, risk: "tight", basis: "default", fallback_min: 55 }],
    trust: "orange",
    trust_reason: JOURNEY.trust_reason,
    catchable: true,
  },
  arrive_at: at("13:00"),
  as_of: at("12:40"),
};
