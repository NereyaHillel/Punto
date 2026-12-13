import { Confidence } from "@/components/confidence";
import { strings } from "@/lib/strings";
import type { Journey, JourneyCheck, Reliability, Source } from "@/lib/types";

/** The time as the service wrote it ("…T15:04:00+02:00" → "15:04"), whatever the browser's zone. */
export const clock = (iso: string) => /T(\d\d:\d\d)/.exec(iso)?.[1] ?? "";

const mark = { live: "green", old_gps: "orange", timetable: "red" } as const satisfies Record<Source, string>;

type Props = {
  journey: Journey;
  check: JourneyCheck | null | undefined;
  reliability: (Reliability | null | undefined)[];
};

function OnTime({ value }: { value: Reliability | null | undefined }) {
  if (value === undefined || value?.status === "calculating")
    return <span role="status" aria-label={strings.loading} className="inline-block h-3 w-28 animate-pulse rounded bg-line" />;
  const pct = value?.status === "ready" ? value.selected?.on_time_pct : null;
  return <span>{pct == null ? strings.options.noFigures : strings.options.onTimeOf(pct)}</span>;
}

/** The open card: each bus, where it is boarded and how its minutes are known, with the
 * changes between them and where to get off at the end. */
export function JourneyLegs({ journey, check, reliability }: Props) {
  const { legs } = journey;
  const last = legs[legs.length - 1];
  const t = strings.options;
  return (
    <ol className="m-0 flex list-none flex-col gap-3 p-4">
      {legs.map((leg, i) => {
        const live = check?.legs[i];
        const source = live?.source ?? leg.source;
        const change = check?.connections[i] ?? journey.connections[i];
        const risky = change?.risk === "tight" || change?.risk === "likely_miss";
        return (
          <li key={leg.trip.id + i} className="flex flex-col gap-3">
            <div className="flex flex-col gap-0.5">
              <div className="flex items-baseline justify-between gap-3 text-[15px] font-semibold">
                <span>{t.legTitle(leg.line.short_name, leg.board.name_he)}</span>
                <span>{clock(live?.eta ?? leg.board.time)}</span>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-x-3 text-[13px]">
                <span className="text-ink-soft">
                  <OnTime value={reliability[i]} />
                </span>
                <span className="flex items-center gap-1.5">
                  <Confidence kind={mark[source]} age={live?.gps_age_min ?? leg.gps_age_min} />
                  {live?.minutes != null && <span className="font-semibold">{t.inMinutes(live.minutes)}</span>}
                </span>
              </div>
            </div>
            {change && i < legs.length - 1 && (
              <div className="flex flex-col rounded-xl bg-ground px-3 py-2 text-[13px] leading-relaxed text-ink-soft">
                <span>{t.getOff(leg.alight.name_he, clock(leg.alight.time))}</span>
                <span>{change.walk_m > 0 ? t.walkTo(change.walk_m, change.walk_min, legs[i + 1].board.name_he) : t.sameStop}</span>
                <span className={risky ? "text-partial" : undefined}>
                  {change.slack_min < 0 ? t.changeBroken : t.spare(change.slack_min)}
                </span>
              </div>
            )}
          </li>
        );
      })}
      <li className="text-[13px] text-ink-soft">{t.arriveAt(last.alight.name_he, clock(journey.arrive_at))}</li>
    </ol>
  );
}
