"use client";

import { Confidence } from "@/components/confidence";
import { useLive } from "@/lib/use-live";
import { strings } from "@/lib/strings";
import type { Option, Reliability } from "@/lib/types";
import { cn } from "@/lib/utils";

/** The clock time exactly as the service wrote it ("…T15:04:00+02:00" → "15:04"):
 * never converted, so it does not depend on the browser's timezone. */
const clock = (iso: string) => /T(\d\d:\d\d)/.exec(iso)?.[1] ?? "";

function Skeleton({ w = "w-10" }: { w?: string }) {
  return <span aria-label={strings.loading} className={cn("inline-block h-4 animate-pulse rounded bg-line", w)} />;
}

function typical(median: number | null) {
  if (median === null || median === 0) return strings.options.usuallyOnTime;
  return median > 0 ? strings.options.late(median) : strings.options.early(-median);
}

function Reliability({ value }: { value: Reliability | null | undefined }) {
  if (value === undefined || value?.status === "calculating") return <Skeleton w="w-40" />;
  const figures = value?.status === "ready" ? value.selected : null;
  if (!figures || figures.on_time_pct === null) {
    return <p className="text-ink-soft">{strings.options.noFigures}</p>;
  }
  return (
    <div className="flex flex-col gap-1">
      <div
        role="img"
        aria-label={strings.options.onTimeBar(figures.on_time_pct)}
        className="h-2 overflow-hidden rounded-full bg-line"
      >
        <div className="h-full bg-sure" style={{ width: `${figures.on_time_pct}%` }} />
      </div>
      <p>
        <span className="font-medium">{strings.options.onTime(figures.on_time_pct)}</span>{" "}
        <span>{strings.options.ofTrips}</span>
      </p>
      <p>{typical(figures.median_delay_min)}</p>
    </div>
  );
}

type Props = { option: Option; open: boolean; active: boolean; onOpen: () => void };

export function OptionCard({ option, open, active, onOpen }: Props) {
  const { arrivals, reliability } = useLive(option, open, active);
  const tripId = option.trip.id;
  const bus = arrivals?.live === "ok" ? arrivals.buses.find((b) => b.trip.id === tripId) : undefined;
  const gone = arrivals?.live === "ok" ? arrivals.passed.find((p) => p.trip.id === tripId) : undefined;

  let live;
  if (arrivals === undefined) {
    live = <Skeleton />;
  } else if (gone) {
    // Only the delay says it left, not its GPS: say "may have", never state it as fact.
    live = <span className="text-passed">{gone.seen_past ? strings.options.passed : strings.options.maybePassed}</span>;
  } else if (bus) {
    live = (
      <span className="flex items-center gap-2">
        <span className="font-heading text-xl">{bus.minutes}</span>
        <span>{strings.options.minutes}</span>
        <Confidence kind={bus.colour} age={bus.gps_age_min} />
      </span>
    );
  } else {
    live = <Confidence kind="red" />; // no live data: the timetable's own times below
  }

  return (
    <article data-kind="option" className="w-full max-w-[22rem] self-start rounded-2xl border bg-white">
      <button
        type="button"
        aria-expanded={open}
        onClick={onOpen}
        disabled={!active}
        className="flex w-full flex-col gap-1.5 p-3 text-start"
      >
        <span className="flex items-center gap-3">
          <span className="rounded-md bg-plate px-2 py-0.5 font-heading text-lg">{option.line.short_name}</span>
          <span className="flex gap-1 text-ink-soft">
            <span>{strings.options.leaves}</span>
            <span className="text-foreground">{clock(option.leave_at)}</span>
          </span>
          <span className="flex gap-1 text-ink-soft">
            <span>{strings.options.arrives}</span>
            <span className="text-foreground">{clock(option.arrive_at)}</span>
          </span>
        </span>
        {live}
      </button>
      {open && (
        <div className="flex flex-col gap-2 border-t p-3">
          <p>{strings.options.walk(option.board.walk_min)}</p>
          <p className="text-ink-soft">{strings.options.atYourStop}</p>
          <Reliability value={reliability} />
        </div>
      )}
    </article>
  );
}
