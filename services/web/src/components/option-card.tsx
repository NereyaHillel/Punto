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
    <article data-kind="option" className="on-light w-full shrink-0 overflow-hidden rounded-[20px] border bg-white text-ink">
      <button
        type="button"
        aria-expanded={open}
        onClick={onOpen}
        disabled={!active}
        className="flex w-full flex-col gap-2.5 px-4 pt-3.5 pb-3 text-start"
      >
        <span className="flex w-full items-baseline justify-between gap-2">
          <Time label={strings.options.leaves} at={journey.leave_at} />
          <span className="text-[15px] font-semibold">
            {journey.legs.length === 1 ? `${strings.options.direct} · ` : ""}
            {strings.options.total(journey.total_min)}
          </span>
          <Time label={strings.options.arrives} at={journey.arrive_at} />
        </span>
        <TripBar journey={journey} />
      </button>
      <TrustStrip trust={trust} reason={reason}>
        {status && <p className="m-0 font-semibold text-schedule">{status}</p>}
      </TrustStrip>
      {fallback && fallback.fallback_min !== null && (
        <p className={cn("m-0 px-4 pt-2.5 text-sm text-ink-soft", !open && "pb-3")}>
          {strings.options.fallback(journey.legs[fallbackAt + 1].line.short_name, fallback.fallback_min)}
        </p>
      )}
      {open && <JourneyLegs journey={journey} check={check} reliability={reliability} />}
      {open && onStart && (
        <div className="px-4 pb-4">
          <button type="button" onClick={onStart} className="h-[50px] w-full rounded-full bg-road text-[17px] font-semibold text-white">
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
      <span className="font-heading text-[25px] leading-none">{clock(at)}</span>
    </span>
  );
}
