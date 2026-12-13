import type { ReactNode } from "react";

import { clock } from "@/components/journey-legs";
import { LinePlate } from "@/components/line-plate";
import { strings } from "@/lib/strings";
import type { Journey, JourneyTracking, TrackedLeg, TrackedStop } from "@/lib/types";
import { cn } from "@/lib/utils";

const t = strings.trip;
const word = { riding: t.riding, waiting: t.waiting, done: t.done } as const;

/** A stretch of the line: behind the bus, ahead of it, a later bus, or on foot. */
type Stretch = "passed" | "ahead" | "later" | "walk" | null;
const paint = { passed: "w-2 bg-passed", ahead: "w-2 bg-road", later: "w-2 bg-road-later", walk: "w-1.5 punto-walk-dots" } as const;

/** One row of the trip: the line runs through it, from the row above to the row below, with
 * its mark in the middle. Every row draws its own half, so the line never breaks. */
function Row({ kind, above, below, mark, as: Tag = "div", className, children, ...rest }: {
  kind: "stop" | "bus" | "walk" | "end";
  above: Stretch;
  below: Stretch;
  mark?: ReactNode;
  as?: "li" | "div";
  className?: string;
  children: ReactNode;
  "data-bus"?: string;
}) {
  return (
    <Tag data-row={kind} className={cn("relative flex items-center justify-between gap-2 py-1 ps-[62px]", className)} {...rest}>
      <span data-rail aria-hidden="true" className="absolute inset-y-0 start-0 flex w-12 items-center justify-center">
        {above && <span data-stretch={above} className={cn("absolute top-0 h-1/2", paint[above])} />}
        {below && <span data-stretch={below} className={cn("absolute bottom-0 h-1/2", paint[below])} />}
        <span className="relative flex">{mark}</span>
      </span>
      {children}
    </Tag>
  );
}

const ring = { passed: "border-passed", ahead: "border-road", later: "border-road-later" } as const;

function Stop({ stop, leg, above, below, colour }: { stop: TrackedStop; leg: TrackedLeg; above: Stretch; below: Stretch; colour: keyof typeof ring }) {
  const late = stop.expected_at !== stop.scheduled_at;
  const { role } = stop;
  const big = role !== "between";
  const riding = leg.state === "riding";
  const said = role === "alight" ? t.getOffHere : role === "board" ? (leg.state === "waiting" ? t.boardHere : t.boarded) : null;
  // How the bus's times are known: here, unless the bus itself is on the line saying it.
  const estimated = leg.bus.source === "estimated";
  const source = role !== "board" || leg.state === "done" ? null : estimated ? t.estimated : riding ? null : t.live(leg.bus.gps_age_min);
  const mark =
    role === "board" ? (
      <LinePlate line={leg.line.short_name} className="min-w-12 px-1" />
    ) : role === "alight" ? (
      <span className={cn("size-5 rounded-full border-[5px] bg-white", ring[colour])} />
    ) : (
      <span className="size-1.5 rounded-full bg-white" />
    );
  return (
    <Row as="li" kind="stop" above={above} below={below} mark={mark} className={cn(big ? "min-h-[46px]" : "min-h-[34px]", stop.passed && "text-ink-soft")}>
      <span className="flex min-w-0 flex-col leading-snug">
        <span className={big ? "font-semibold" : "text-[15px]"}>{stop.name_he}</span>
        {said && <span className="text-[13px] text-ink-soft">{said}</span>}
        {source && <span className={cn("text-[13px]", estimated ? "text-schedule" : "text-sure")}>{source}</span>}
      </span>
      <span className="flex shrink-0 items-baseline gap-1.5">
        {late && <s className="text-[13px] text-ink-soft">{clock(stop.scheduled_at)}</s>}
        <b className="font-semibold">{clock(stop.expected_at)}</b>
      </span>
    </Row>
  );
}

function BusHere({ leg, below }: { leg: TrackedLeg; below: Stretch }) {
  const estimated = leg.bus.source === "estimated";
  return (
    <Row
      as="li"
      kind="bus"
      data-bus="here"
      above="passed"
      below={below}
      className="min-h-11"
      mark={
        // Filled when seen live; a white middle when only estimated.
        <span className={cn("flex size-8 items-center justify-center rounded-full border-[3px] ring-3 ring-white", estimated ? "border-road bg-white text-road" : "border-road bg-road text-white")}>
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M5 5H19V17H5ZM5 11H19M8 17V20M16 17V20" />
          </svg>
        </span>
      }
    >
      <span className="flex flex-col leading-snug">
        <span className="text-[15px] font-semibold text-road">{t.busHere}</span>
        {!estimated && <span className="text-[13px] text-sure">{t.live(leg.bus.gps_age_min)}</span>}
      </span>
    </Row>
  );
}

/** The whole trip on one line: each bus's stops (only the rider's) and the walks between. */
export function TripStops({ journey, tracking }: { journey: Journey; tracking: JourneyTracking }) {
  const { legs, check, current_leg: current } = tracking;
  return (
    <div className="flex flex-col">
      {legs.map((leg, i) => {
        const ahead = leg.state === "waiting" && i !== current ? "later" : "ahead";
        const change = check.connections[i];
        const next = legs[i + 1];
        /** Between this bus's last stop and the next one's first: on foot, or the same stop. */
        const link = (at: number): Stretch => (legs[at + 1] && check.connections[at]?.walk_m === 0 ? "later" : "walk");
        const end = leg.stops.length - 1;
        return (
          <div key={leg.trip.id + i} className="flex flex-col">
            <section aria-label={`${t.line(leg.line.short_name)} · ${word[leg.state]}`} data-state={leg.state}>
              <ol className="m-0 list-none p-0">
                {leg.stops.map((stop, k) => {
                  const busHere = leg.state === "riding" && leg.bus_after === k;
                  const onward: Stretch = k === end ? link(i) : leg.stops[k + 1].passed ? "passed" : ahead;
                  return (
                    <Stopish key={stop.code + "-" + k} bus={busHere ? <BusHere leg={leg} below={onward} /> : null}>
                      <Stop
                        stop={stop}
                        leg={leg}
                        above={k === 0 ? (i === 0 ? null : link(i - 1)) : stop.passed ? "passed" : ahead}
                        below={busHere ? "passed" : onward}
                        colour={stop.passed ? "passed" : ahead}
                      />
                    </Stopish>
                  );
                })}
              </ol>
            </section>
            {next && change && (
              <Row kind="walk" above={link(i)} below={link(i)} className="min-h-14">
                <span className="flex flex-col text-[13px] leading-snug text-ink-soft">
                  <span className="text-sm text-ink">
                    {change.walk_m > 0 ? t.walkTo(change.walk_m, change.walk_min, next.stops[0]?.name_he ?? "") : strings.options.sameStop}
                  </span>
                  <span className={change.risk === "safe" ? undefined : "font-semibold text-partial"}>
                    {change.slack_min < 0
                      ? t.changeBroken
                      : t.spare(change.slack_min, next.line.short_name) +
                        ((change.risk === "tight" || change.risk === "likely_miss") && change.fallback_min !== null
                          ? t.ifMissed(change.fallback_min)
                          : "")}
                  </span>
                </span>
              </Row>
            )}
          </div>
        );
      })}
      <Row kind="end" above="walk" below={null} className="min-h-10" mark={<span className="size-4 rounded-[3px] bg-ink" />}>
        <span className="text-sm">{t.finalWalk(journey.egress_walk.walk_min, clock(tracking.arrive_at))}</span>
      </Row>
    </div>
  );
}

const Stopish = ({ children, bus }: { children: ReactNode; bus: ReactNode }) => (
  <>
    {children}
    {bus}
  </>
);
