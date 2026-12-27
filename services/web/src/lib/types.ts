// The shapes of what the services send, as far as the interface reads them (see the
// contracts in contracts/openapi/). Nothing here is worked out by web.

/** A place on the confirm card; `stop_code` when the rider tapped that bus stop. */
export type Place = { name: string; lat: number; lon: number; stop_code?: number };

/** A bus stop in a map view (transit's `/v1/stops?bbox=`). */
export type StopItem = { code: number; name_he: string; name_en: string | null; city_he: string | null; lat: number; lon: number };

export type ConfirmData = { confirmation: string; origin: Place[]; destination: Place[] };

export type Sort = "fastest" | "least_walking";

export type Walk = { walk_m: number; walk_min: number };

// A route's colour: how much to trust the whole route (spec §2). Each bus's `source` is
// only how its minutes are known.
export type Trust = "green" | "orange" | "red";
export type Source = "live" | "old_gps" | "timetable";
export type Risk = "safe" | "tight" | "likely_miss" | "unknown";

export type Reason = {
  kind:
    | "change_risk"
    | "line_reliability"
    | "first_bus_gps"
    | "first_bus_missing"
    | "live_unavailable"
    | "no_history"
    | "line_varies"
    | "bus_far";
  stop_code: number | null;
  stop_name_he: string | null;
  stop_name_en: string | null;
  line: string | null;
  slack_min: number | null;
  delay_min: number | null;
  on_time_pct: number | null;
  gps_age_min: number | null;
};

export type StopCall = {
  code: number;
  name_he: string;
  name_en: string | null;
  lat: number;
  lon: number;
  time: string;
  scheduled_time: string;
  stop_index: number;
};

export type Leg = {
  line: { short_name: string; line_ref: number; agency_id: number; headsign: string };
  trip: { id: string; service_date: string };
  board: StopCall;
  alight: StopCall;
  delay_min: number | null;
  gps_age_min: number | null;
  source: Source;
};

export type Connection = {
  walk_m: number;
  walk_min: number;
  slack_min: number;
  risk: Risk;
  basis: "history" | "default";
  fallback_min: number | null;
};

export type Journey = {
  id: string;
  legs: Leg[];
  connections: Connection[];
  access_walk: Walk;
  egress_walk: Walk;
  leave_at: string;
  arrive_at: string;
  total_min: number;
  walk_m: number;
  buses: number;
  slower_than_walking: boolean;
  trust: Trust;
  trust_reason: Reason | null;
};

export type OptionsData = {
  options: Journey[];
  walk_direct: Walk;
  walk_suggested: boolean;
  walk_line: number | null; // "or walk: N min" above the cards; null: not shown
  empty_reason: string | null;
  next_departure: Journey | null;
  sort: Sort;
  time: string | null;
  time_type: "depart_at" | "arrive_by";
};

export type LegCheck = {
  minutes: number | null;
  eta: string;
  delay_min: number | null;
  gps_age_min: number | null;
  source: Source;
  passed: "no" | "maybe" | "yes";
};

export type JourneyCheck = {
  legs: LegCheck[];
  connections: Connection[];
  trust: Trust;
  trust_reason: Reason | null;
  catchable: boolean;
};

// The trip screen (trip-screen design): transit's journey tracking, as it sends it.
export type TrackBus = {
  source: "live" | "estimated";
  state: "not_started" | "on_route" | "finished";
  lat: number;
  lon: number;
  delay_min: number | null;
  gps_age_min: number | null;
  last_seen: { lat: number; lon: number; at: string } | null;
};

export type TrackedStop = {
  code: number;
  name_he: string;
  name_en: string | null;
  lat: number;
  lon: number;
  scheduled_at: string;
  expected_at: string;
  passed: boolean;
  role: "board" | "alight" | "between";
};

export type TrackedLeg = {
  line: { short_name: string; line_ref: number; agency_id: number; headsign: string };
  trip: { id: string; service_date: string };
  state: "done" | "riding" | "waiting";
  stops: TrackedStop[]; // the rider's stops only
  bus: TrackBus;
  bus_after: number; // index in `stops` just passed; -1 before boarding
  stops_to_go: number | null; // the current leg only
};

export type JourneyTracking = {
  current_leg: number | null; // null: arrived
  legs: TrackedLeg[];
  check: JourneyCheck;
  // The trip can't be made as planned: plan again (first bus left before the rider started,
  // or a change ahead has no time left).
  missed?: { kind: "first_bus" | "change"; fallback_min: number | null } | null;
  arrive_at: string;
  as_of: string;
};

export type Colour = "green" | "orange" | "red";

export type Bus = {
  trip: { id: string; service_date: string };
  scheduled_at: string;
  eta: string;
  minutes: number;
  delay_min: number | null;
  gps_age_min: number | null;
  on_time_pct: number | null;
  colour: Colour;
};

export type Arrivals = {
  live: "ok" | "unavailable";
  buses: Bus[];
  passed: { trip: { id: string; service_date: string }; seen_past: boolean }[];
};

export type Reliability = {
  status: "ready" | "calculating" | "unavailable";
  retry_after_s: number | null;
  selected: {
    on_time_pct: number | null;
    median_delay_min: number | null;
    p90_delay_min: number | null;
    n_buses: number;
  } | null;
};

export type Action =
  | {
      type: "confirm_places";
      confirmation: string;
      origin: Place;
      destination: Place;
    }
  | { type: "set_sort"; sort: Sort }
  | { type: "by_bus" }
  | { type: "start_trip"; option_id: string }
  | { type: "end"; reason: "arrived" | "fresh_start" }
  | { type: "replan" }
  | { type: "continue_trip" };
