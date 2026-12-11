import { Confidence } from "@/components/confidence";
import { clock } from "@/components/journey-legs";
import { strings } from "@/lib/strings";
import type { Journey, JourneyTracking, TrackedLeg, TrackedStop } from "@/lib/types";
import { cn } from "@/lib/utils";

const t = strings.trip;
const word = { riding: t.riding, waiting: t.waiting, done: t.done } as const;

function stopLabel(stop: TrackedStop, leg: TrackedLeg): string {
  if (stop.role === "alight") return `${stop.name_he} · ${t.getOffHere}`;
  if (stop.role === "board") return `${stop.name_he} · ${leg.state === "waiting" ? t.boardHere : t.boarded}`;
  return stop.name_he;
}

/** The bus's line, drawn under the dots so it runs through each of them: from the first
 * stop's dot, through every row, to the last stop's dot. `mid` is the dot's middle. */
function Rail({ passed, first, last, mid }: { passed: boolean; first: boolean; last: boolean; mid: number }) {
  if (first && last) return null;
  const style = { top: first ? mid : 0, ...(last ? { height: mid } : { bottom: 0 }) };
  return <span data-rail className={cn("absolute w-[3px]", passed ? "bg-passed" : "bg-road")} style={style} />;
}

type Place = { first: boolean; last: boolean };

function Stop({ stop, leg, first, last }: { stop: TrackedStop; leg: TrackedLeg } & Place) {
  const late = stop.expected_at !== stop.scheduled_at;
  const big = stop.role !== "between";
  return (
    <li className={cn("flex min-h-10 gap-3 text-sm", stop.passed ? "text-ink-soft" : "text-foreground")}>
      <span className="relative flex w-4 justify-center" aria-hidden="true">
        <Rail passed={stop.passed} first={first} last={last} mid={big ? 12 : 9} />
        <span className={cn("relative mt-1 size-2.5 rounded-full", stop.passed ? "bg-passed" : "bg-road", big && "size-4 border-4 bg-white", big && (stop.passed ? "border-passed" : "border-road"))} />
      </span>
      <span className="flex flex-1 justify-between gap-2">
        <span className={stop.role !== "between" ? "font-semibold" : undefined}>{stopLabel(stop, leg)}</span>
        <span>
          <b>{clock(stop.expected_at)}</b>
          {late && <s className="ms-1 text-xs text-ink-soft">{clock(stop.scheduled_at)}</s>}
        </span>
      </span>
    </li>
  );
}

function BusHere({ leg }: { leg: TrackedLeg }) {
  const estimated = leg.bus.source === "estimated";
  return (
    <li data-bus="here" className="flex min-h-8 items-center gap-3 text-[13px] font-semibold text-road">
      <span className="relative flex w-4 self-stretch items-center justify-center" aria-hidden="true">
        <Rail passed={false} first={false} last={false} mid={0} />
        {/* Filled when seen live; a white middle when only estimated. */}
        <span className={cn("relative size-5 rounded-full border-[3px] border-white bg-road shadow-[0_0_0_2px_var(--color-road)]", estimated && "border-road bg-white shadow-none")} />
      </span>
      <span>{t.busHere}</span>
    </li>
  );
}

type Props = { journey: Journey; tracking: JourneyTracking; onMissed: () => void };

/** The whole trip on one line: each bus's stops (only the rider's), the walks between them. */
export function TripStops({ journey, tracking, onMissed }: Props) {
  const { legs, check, current_leg: current } = tracking;
  return (
    <div className="flex flex-col">
      {legs.map((leg, i) => {
        const change = check.connections[i];
        const next = legs[i + 1];
        const estimated = leg.bus.source === "estimated";
        return (
          <div key={leg.trip.id + i} className="flex flex-col">
            <section
              aria-label={`קו ${leg.line.short_name}`}
              data-state={leg.state}
              className={cn("flex flex-col gap-2 rounded-2xl border p-3.5", leg.state === "waiting" ? "border-passed bg-ground" : "bg-white", leg.state === "done" && "opacity-70")}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-[15px] font-bold">
                  קו {leg.line.short_name} · <span>{word[leg.state]}</span>
                </span>
                {estimated ? (
                  <span className="flex items-center gap-1 text-[13px] text-schedule">
                    <Confidence kind="red" />
                    <span>{t.estimated}</span>
                  </span>
                ) : (
                  <span className="text-[13px] text-sure">{t.live(leg.bus.gps_age_min)}</span>
                )}
              </div>
              {i === current && (
                <button type="button" onClick={onMissed} className="self-start text-[13px] text-road underline">
                  {t.missedBus}
                </button>
              )}
              <ol className="m-0 list-none p-0">
                {leg.stops.map((stop, k) => (
                  <Stopish
                    key={stop.code + "-" + k}
                    stop={stop}
                    leg={leg}
                    first={k === 0}
                    last={k === leg.stops.length - 1}
                    busAfter={leg.state === "riding" && leg.bus_after === k}
                  />
                ))}
              </ol>
            </section>
            {next && change && (
              <p className="m-0 flex flex-col gap-0.5 px-3.5 py-2.5 text-[13px] text-ink-soft">
                <span>{t.walkTo(change.walk_m, change.walk_min, next.stops[0]?.name_he ?? "")}</span>
                <span className={change.risk === "safe" ? undefined : "font-semibold text-partial"}>
                  {change.slack_min < 0
                    ? t.changeBroken
                    : t.spare(change.slack_min, next.line.short_name) +
                      ((change.risk === "tight" || change.risk === "likely_miss") && change.fallback_min !== null
                        ? t.ifMissed(change.fallback_min)
                        : "")}
                </span>
              </p>
            )}
          </div>
        );
      })}
      <p className="m-0 px-3.5 py-2.5 text-[13px] text-ink-soft">
        {t.finalWalk(journey.egress_walk.walk_min, clock(tracking.arrive_at))}
      </p>
    </div>
  );
}

function Stopish({ stop, leg, first, last, busAfter }: { stop: TrackedStop; leg: TrackedLeg; busAfter: boolean } & Place) {
  return (
    <>
      <Stop stop={stop} leg={leg} first={first} last={last && !busAfter} />
      {busAfter && <BusHere leg={leg} />}
    </>
  );
}
