import { Fragment } from "react";

import { Confidence } from "@/components/confidence";
import { LinePlate } from "@/components/line-plate";
import { Row, type Stretch, walker } from "@/components/trip-row";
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

/** Blank for the moment the answer takes, at its full height, so nothing jumps. */
function OnTime({ value }: { value: Reliability | null | undefined }) {
  const pct = value?.status === "ready" ? value.selected?.on_time_pct : null;
  const text = pct == null ? strings.options.noFigures : strings.options.onTimeOf(pct);
  return <span data-on-time>{value === undefined ? "\u00a0" : text}</span>;
}

const ring = <span className="size-5 rounded-full border-[5px] border-road bg-white" />;

/** The open card: the trip as one line, as on the trip screen. The walk to the first stop, each bus, where it is boarded
 * and how its minutes are known, the changes between them, where to get off at the end and the walk from there. */
export function JourneyLegs({ journey, check, reliability }: Props) {
  const { legs } = journey;
  const last = legs[legs.length - 1];
  const t = strings.options;
  const toFirst = journey.access_walk;
  return (
    <ol className="m-0 flex list-none flex-col px-4 py-4">
      {toFirst.walk_m > 0 && (
        <Row as="li" kind="walk" above={null} below="walk" mark={walker} clear={14} className="min-h-14">
          <span className="text-[13px] leading-normal text-ink-soft">{t.walkTo(toFirst.walk_m, toFirst.walk_min, legs[0].board.name_he)}</span>
        </Row>
      )}
      {legs.map((leg, i) => {
        const live = check?.legs[i];
        const source = live?.source ?? leg.source;
        const change = check?.connections[i] ?? journey.connections[i];
        const risky = change?.risk === "tight" || change?.risk === "likely_miss";
        const before = check?.connections[i - 1] ?? journey.connections[i - 1];
        const link = (walk: number | undefined): Stretch => (walk === 0 ? "wait" : "walk");
        return (
          <Fragment key={leg.trip.id + i}>
            <Row
              as="li"
              kind="stop"
              above={i > 0 ? link(before?.walk_m) : toFirst.walk_m > 0 ? "walk" : null}
              below="ahead"
              mark={<LinePlate line={leg.line.short_name} className="min-w-12 px-1" />}
              top
              className="items-start"
            >
              <span className="flex min-w-0 flex-1 flex-col gap-1 pb-3.5 text-[13px] leading-snug">
                <span className="flex items-baseline justify-between gap-3 text-base font-semibold">
                  <span className="min-w-0 break-words">
                    <span className="sr-only">{t.line(leg.line.short_name)}, </span>
                    <span>{leg.board.name_he}</span>
                  </span>
                  <span className="tabular-nums">{clock(live?.eta ?? leg.board.time)}</span>
                </span>
                <span className="flex flex-wrap items-center gap-x-2">
                  {live?.minutes != null && <span className="text-sm font-semibold tabular-nums">{t.inMinutes(live.minutes)}</span>}
                  <Confidence kind={mark[source]} age={live?.gps_age_min ?? leg.gps_age_min} />
                </span>
                <span className="text-ink-soft">
                  <OnTime value={reliability[i]} />
                </span>
              </span>
            </Row>
            {change && i < legs.length - 1 && (
              <>
                <Row as="li" kind="stop" above="ahead" below={link(change.walk_m)} mark={ring} clear={12} className="min-h-12">
                  <span className="text-sm">{t.getOff(leg.alight.name_he, clock(leg.alight.time))}</span>
                </Row>
                <Row as="li" kind="walk" above={link(change.walk_m)} below={link(change.walk_m)} mark={change.walk_m > 0 ? walker : undefined} clear={14} className="min-h-16">
                  <span className="flex flex-col text-[13px] leading-normal text-ink-soft">
                    <span>{change.walk_m > 0 ? t.walkTo(change.walk_m, change.walk_min, legs[i + 1].board.name_he) : t.sameStop}</span>
                    <span className={risky ? "font-semibold text-partial" : undefined}>
                      {change.slack_min < 0 ? t.changeBroken : t.spare(change.slack_min)}
                    </span>
                  </span>
                </Row>
              </>
            )}
          </Fragment>
        );
      })}
      {journey.egress_walk.walk_m > 0 ? (
        <>
          <Row as="li" kind="stop" above="ahead" below="walk" mark={ring} clear={12} className="min-h-12">
            <span className="text-sm">{t.getOff(last.alight.name_he, clock(last.alight.time))}</span>
          </Row>
          <Row as="li" kind="end" above="walk" below={null} clear={10} className="min-h-11" mark={<span className="size-4 rounded-[3px] bg-ink" />}>
            <span className="text-sm">{strings.trip.finalWalk(journey.egress_walk.walk_min, clock(journey.arrive_at))}</span>
          </Row>
        </>
      ) : (
        <Row as="li" kind="end" above="ahead" below={null} mark={ring} className="min-h-10">
          <span className="text-sm">{t.arriveAt(last.alight.name_he, clock(journey.arrive_at))}</span>
        </Row>
      )}
    </ol>
  );
}
