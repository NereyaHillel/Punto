"use client";

import { JourneyLegs, clock } from "@/components/journey-legs";
import { TrustBadge } from "@/components/trust-badge";
import { reasonText } from "@/lib/reason";
import { strings } from "@/lib/strings";
import type { Journey } from "@/lib/types";
import { useJourney } from "@/lib/use-journey";
import { cn } from "@/lib/utils";

const tone = { green: "text-sure", orange: "text-partial", red: "text-schedule" } as const;

function Arrow() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true" className="text-ink-soft">
      <path d="M19 12H5M11 6l-6 6 6 6" />
    </svg>
  );
}

function Walker() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <circle cx="13" cy="4" r="2" />
      <path d="M10 22l2-7 3 3v6M9 12l2-4 4 2 2 3" />
    </svg>
  );
}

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
  const shownFallback = fallback !== null;

  return (
    <article data-kind="option" className="w-full max-w-[22rem] self-start overflow-hidden rounded-2xl border bg-white">
      <button
        type="button"
        aria-expanded={open}
        onClick={onOpen}
        disabled={!active}
        className="flex w-full flex-col gap-2.5 p-3.5 text-start"
      >
        <span className="flex w-full items-center justify-between gap-2">
          <span className="flex flex-wrap items-center gap-1.5">
            {journey.legs.map((leg, i) => (
              <span key={leg.trip.id + i} className="flex items-center gap-1.5">
                {i > 0 && <Arrow />}
                {i > 0 && journey.connections[i - 1].walk_m > 0 && (
                  <>
                    <span className="flex items-center gap-0.5 text-xs text-ink-soft">
                      <Walker />
                      {strings.options.total(journey.connections[i - 1].walk_min)}
                    </span>
                    <Arrow />
                  </>
                )}
                <span className="rounded-md bg-plate px-2 py-0.5 font-heading text-lg">{leg.line.short_name}</span>
              </span>
            ))}
          </span>
          <TrustBadge trust={trust} />
        </span>
        <span className="flex gap-3.5 text-sm text-ink-soft">
          <span>
            {strings.options.leaves} <b className="text-foreground">{clock(journey.leave_at)}</b>
          </span>
          <span>
            {strings.options.arrives} <b className="text-foreground">{clock(journey.arrive_at)}</b>
          </span>
          <span>
            {journey.legs.length === 1 ? `${strings.options.direct} · ` : ""}
            {strings.options.total(journey.total_min)}
          </span>
        </span>
      </button>
      {(reason || status || (shownFallback && fallback)) && (
        <div className="flex flex-col gap-1 px-3.5 pb-3.5">
          {status && <p className={cn("m-0 text-sm font-semibold", tone.red)}>{status}</p>}
          {reason && <p className={cn("m-0 text-sm leading-relaxed", tone[trust])}>{reason}</p>}
          {shownFallback && fallback && fallback.fallback_min !== null && (
            <p className="m-0 text-[13px] text-ink-soft">
              {strings.options.fallback(journey.legs[fallbackAt + 1].line.short_name, fallback.fallback_min)}
            </p>
          )}
        </div>
      )}
      {open && <JourneyLegs journey={journey} check={check} reliability={reliability} />}
      {open && onStart && (
        <div className="px-3.5 pb-3.5">
          <button type="button" onClick={onStart} className="min-h-11 w-full rounded-full bg-road text-sm font-semibold text-white">
            {strings.trip.start}
          </button>
        </div>
      )}
    </article>
  );
}
