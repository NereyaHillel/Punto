// The shapes of what the services send, as far as the interface reads them (see the
// contracts in contracts/openapi/). Nothing here is worked out by web.

export type Place = { name: string; lat: number; lon: number };

export type ConfirmData = { confirmation: string; origin: Place[]; destination: Place[] };

export type Sort = "fastest" | "least_walking";

export type Call = {
  code: number;
  name_he: string;
  name_en: string | null;
  lat: number;
  lon: number;
  time: string;
  scheduled_time: string;
  walk_m: number;
  walk_min: number;
};

export type Option = {
  line: { short_name: string; line_ref: number; agency_id: number; headsign: string };
  trip: { id: string; service_date: string };
  board: Call;
  alight: Call;
  leave_at: string;
  arrive_at: string;
  total_min: number;
  walk_m: number;
  delay_min: number | null;
  gps_age_min: number | null;
};

export type OptionsData = {
  options: Option[];
  walk_direct: { walk_m: number; walk_min: number };
  empty_reason: string | null;
  next_departure: Option | null;
  sort: Sort;
  time: string | null;
  time_type: "depart_at" | "arrive_by";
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
  | { type: "set_sort"; sort: Sort };
