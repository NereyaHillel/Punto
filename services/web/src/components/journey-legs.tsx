import { Confidence } from "@/components/confidence";
import { strings } from "@/lib/strings";
import type { Journey, JourneyCheck, Reliability, Source } from "@/lib/types";

/** The time as the service wrote it ("…T15:04:00+02:00" → "15:04"), whatever the browser's zone. */
export const clock = (iso: string) => /T(\d\d:\d\d)/.exec(iso)?.[1] ?? "";

/** Where a dot's middle is (mt-1 + half of size-3): the line starts and ends there. */
const DOT_MID = 10;
/** A walk: the same line as round grey dots. */
const WALK = "punto-walk-dots absolute w-[5px]";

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
        const before = i > 0 ? (check?.connections[i - 1] ?? journey.connections[i - 1]) : undefined;
        const walkedHere = (before?.walk_m ?? 0) > 0; // the line reaches this dot walking
        return (
          <li key={leg.trip.id + i} className="flex flex-col">
            <div className="flex gap-2.5">
              <div className="relative flex w-3.5 justify-center" aria-hidden="true">
                {walkedHere && <span data-line="walk" className={WALK} style={{ top: 0, height: DOT_MID }} />}
                <span data-line="bus" className="absolute w-[3px] bg-road" style={{ top: i === 0 || walkedHere ? DOT_MID : 0, bottom: 0 }} />
                <span className="relative mt-1 size-3 rounded-full bg-road" />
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
                <div className="relative flex w-3.5 justify-center" aria-hidden="true">
                  {/* The ride ends at the get-off dot; then on to the next bus's dot: dotted where
                      the rider walks, solid when it leaves from the same stop. */}
                  {change.walk_m > 0 ? (
                    <>
                      <span data-line="bus" className="absolute w-[3px] bg-road" style={{ top: 0, height: DOT_MID }} />
                      <span data-line="walk" className={WALK} style={{ top: DOT_MID, bottom: 0 }} />
                    </>
                  ) : (
                    <span data-line="bus" className="absolute w-[3px] bg-road" style={{ top: 0, bottom: 0 }} />
                  )}
                  <span data-dot="get-off" className="relative mt-1 size-3 rounded-full border-[3px] border-road bg-white" />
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
        <span className="relative flex w-3.5 justify-center" aria-hidden="true">
          <span data-line="bus" className="absolute w-[3px] bg-road" style={{ top: 0, height: DOT_MID }} />
          <span className="relative mt-1 size-3 rounded-sm bg-ink" />
        </span>
        <span>{strings.options.arriveAt(last.alight.name_he, clock(journey.arrive_at))}</span>
      </li>
    </ol>
  );
}
