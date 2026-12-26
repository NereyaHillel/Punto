"use client";

import { JourneyLegs, clock } from "@/components/journey-legs";
import { TripBar } from "@/components/trip-bar";
import { TrustStrip } from "@/components/trust-strip";
import { reasonText } from "@/lib/reason";
import { strings } from "@/lib/strings";
import type { Journey } from "@/lib/types";
import { useJourney } from "@/lib/use-journey";
import { cn } from "@/lib/utils";

type Props = {
  journey: Journey;
  open: boolean;
  active: boolean;
  onOpen: () => void;
  onStart?: () => void; // התחלה: follow this option on the trip screen
};

/** One option: its buses in order, the route's colour and why, and what if a change is
 * missed. The live check replaces the plan's colour once it answers. */
export function OptionCard({ journey, open, active, onOpen, onStart }: Props) {
  const { check, reliability } = useJourney(journey, open, active);
  const trust = check ? check.trust : journey.trust;
  const connections = check?.connections ?? journey.connections;
  const gone = Boolean(check && !check.catchable && check.legs[0]?.passed === "yes");
  const broken = connections.findIndex((c) => c.slack_min < 0);
  const status = gone
    ? strings.options.busGone
    : check && !check.catchable
      ? strings.options.changeBroken
      : null;
  // The bus has left: nothing else on the card may contradict that.
  const reason = gone ? null : reasonText(check ? check.trust_reason : journey.trust_reason, trust);
  // "If you miss it": the broken change's next bus, else the first risky change's.
  const risky = connections.findIndex(
    (c) => (c.risk === "tight" || c.risk === "likely_miss") && c.fallback_min !== null,
  );
  const fallbackAt = gone ? -1 : broken >= 0 ? broken : risky;
  const fallback = fallbackAt >= 0 ? connections[fallbackAt] : null;

  return (
    <article data-kind="option" className={cn("w-full shrink-0 overflow-hidden rounded-2xl border bg-white transition-colors", open && active ? "border-road ring-1 ring-road" : active && "hover:border-passed")}>
      <button
        type="button"
        aria-expanded={open}
        onClick={onOpen}
        disabled={!active}
        className="flex w-full flex-col gap-3 rounded-2xl px-4 pt-4 pb-3 text-start focus-visible:-outline-offset-2"
      >
        <span className="flex w-full items-baseline justify-between gap-2">
          <Time label={strings.options.leaves} at={journey.leave_at} />
          <span className="text-[15px] text-ink-soft tabular-nums">
            {journey.legs.length === 1 ? `${strings.options.direct} · ` : ""}
            {strings.options.total(journey.total_min)}
          </span>
          <Time label={strings.options.arrives} at={journey.arrive_at} />
        </span>
        {/* Open, the line below draws the same route. */}
        {!open && <TripBar journey={journey} />}
      </button>
      <TrustStrip trust={trust} reason={reason} className={open ? "mx-4 rounded-xl" : "bg-transparent pt-0 pb-3.5"}>
        {status && <p className="m-0 font-semibold text-schedule">{status}</p>}
      </TrustStrip>
      {fallback && fallback.fallback_min !== null && (
        <p className={cn("m-0 px-4 text-sm text-ink-soft", open ? "pt-2.5" : "-mt-2 ps-11 pb-3.5")}>
          {strings.options.fallback(journey.legs[fallbackAt + 1].line.short_name, fallback.fallback_min)}
        </p>
      )}
      {open && <JourneyLegs journey={journey} check={check} reliability={reliability} />}
      {open && onStart && (
        <div className="px-4 pb-4">
          <button type="button" onClick={onStart} className="h-[52px] w-full rounded-xl bg-road text-[17px] font-semibold text-white transition-colors hover:bg-road-dark active:bg-road-dark">
            {strings.trip.start}
          </button>
        </div>
      )}
    </article>
  );
}

function Time({ label, at }: { label: string; at: string }) {
  return (
    <span className="flex items-baseline gap-1.5">
      <span className="text-[13px] text-ink-soft">{label}</span>
      <span className="text-2xl leading-none font-bold tracking-tight tabular-nums">{clock(at)}</span>
    </span>
  );
}
