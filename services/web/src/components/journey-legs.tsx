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

/** The open card: the trip as a line through its buses, with the changes between them. */
export function JourneyLegs({ journey, check, reliability }: Props) {
  const { legs } = journey;
  const last = legs[legs.length - 1];
  return (
    <ol className="flex flex-col border-t p-3.5">
      {legs.map((leg, i) => {
        const live = check?.legs[i];
        const source = live?.source ?? leg.source;
        const change = check?.connections[i] ?? journey.connections[i];
        return (
          <li key={leg.trip.id + i} className="flex flex-col">
            <div className="flex gap-2.5">
              <div className="flex w-3.5 flex-col items-center" aria-hidden="true">
                <span className="mt-1 size-3 rounded-full bg-road" />
                <span className="w-[3px] flex-1 bg-road" />
              </div>
              <div className="flex flex-1 flex-col gap-1 pb-3">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="font-semibold">{strings.options.legTitle(leg.line.short_name, leg.board.name_he)}</span>
                  <span className="font-semibold">{clock(live?.eta ?? leg.board.time)}</span>
                </div>
                <span className="flex items-center gap-2 text-[13px]">
                  <Confidence kind={mark[source]} age={live?.gps_age_min ?? leg.gps_age_min} />
                  {live?.minutes != null && <span>{strings.options.inMinutes(live.minutes)}</span>}
                </span>
                <span className="text-[13px] text-ink-soft">
                  <OnTime value={reliability[i]} />
                </span>
              </div>
            </div>
            {change && i < legs.length - 1 && (
              <div className="flex gap-2.5">
                <div className="flex w-3.5 justify-center" aria-hidden="true">
                  <span className="border-r-[3px] border-dotted border-passed" />
                </div>
                <p className="m-0 flex-1 pb-3 text-[13px] leading-relaxed text-ink-soft">
                  <span>{strings.options.getOff(leg.alight.name_he, clock(leg.alight.time))}</span>
                  {", "}
                  <span>
                    {change.walk_m > 0
                      ? strings.options.walkTo(change.walk_m, change.walk_min, legs[i + 1].board.name_he)
                      : strings.options.sameStop}
                  </span>
                  <br />
                  <span className={change.risk === "tight" || change.risk === "likely_miss" ? "text-partial" : undefined}>
                    {change.slack_min < 0 ? strings.options.changeBroken : strings.options.spare(change.slack_min)}
                  </span>
                </p>
              </div>
            )}
          </li>
        );
      })}
      <li className="flex gap-2.5 text-[13px] text-ink-soft">
        <span className="flex w-3.5 justify-center" aria-hidden="true">
          <span className="size-3 rounded-sm bg-ink" />
        </span>
        <span>{strings.options.arriveAt(last.alight.name_he, clock(journey.arrive_at))}</span>
      </li>
    </ol>
  );
}
