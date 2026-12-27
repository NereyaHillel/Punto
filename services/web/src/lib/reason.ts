import { strings } from "@/lib/strings";
import type { Reason, Trust } from "@/lib/types";

/** transit's trust_reason as a Hebrew sentence: its fields fill a template (web works out
 * nothing). A field transit left out picks the template that doesn't need it. */
export function reasonText(reason: Reason | null, trust: Trust): string | null {
  if (!reason) return null;
  const r = strings.reason;
  const stop = reason.stop_name_he ?? strings.options.changeAt;
  const line = reason.line ?? "";
  switch (reason.kind) {
    case "change_risk": {
      const slack = reason.slack_min;
      if (slack === null) return null;
      if (slack < 0) return r.changeBroken(stop, line); // a late bus broke it: never "-3"
      if (reason.delay_min === null) return r.changeTightDefault(stop, slack);
      return trust === "red"
        ? r.changeMiss(stop, line, reason.delay_min, slack)
        : r.changeTight(stop, line, reason.delay_min, slack);
    }
    case "line_reliability":
      return reason.on_time_pct === null ? null : r.line(line, stop, reason.on_time_pct);
    case "line_varies":
      return r.lineVaries(line, stop);
    case "bus_far":
      return r.busFar;
    case "first_bus_gps":
      return reason.gps_age_min === null ? r.gpsNone : r.gpsOld(reason.gps_age_min);
    case "first_bus_missing":
      return r.missing;
    case "live_unavailable":
      return r.liveUnavailable;
    case "no_history":
      return r.noHistory(line, stop);
  }
}
