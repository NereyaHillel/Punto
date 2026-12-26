"use client";

import { useEffect, useRef, useState } from "react";

import { clock } from "@/components/journey-legs";
import { TripHeader } from "@/components/trip-header";
import { TripMap } from "@/components/trip-map-loader";
import { TripStops } from "@/components/trip-stops";
import { TrustStrip } from "@/components/trust-strip";
import { reasonText } from "@/lib/reason";
import { strings } from "@/lib/strings";
import type { TripData } from "@/lib/use-trip-data";
import { useWide } from "@/lib/use-wide";
import { cn } from "@/lib/utils";

const t = strings.trip;

type Props = {
  data: TripData;
  onBack: () => void;
  onReplan: () => void;
  onContinue?: () => void; // on to the next destination
  next?: string | null; // where the rider goes after this trip
  onArrived?: () => void; // once, when the rider is first seen to have arrived
  notice?: string; // something the trip screen must say (a failed re-plan)
};

/** Following the trip: what comes next, how far to trust it, and the whole route as one
 * line. On a phone a switch shows it on a map; a wide screen has the map beside it. */
export function TripScreen({ data, onBack, onReplan, onContinue, next, onArrived, notice }: Props) {
  const { journey, tracking, stale, map } = data;
  const wide = useWide();
  const [view, setView] = useState<"stops" | "map">("stops");
  const arrived = tracking?.current_leg === null;
  const told = useRef(false);
  useEffect(() => {
    if (arrived && !told.current) {
      told.current = true;
      onArrived?.();
    }
  }, [arrived, onArrived]);
  const trust = tracking ? tracking.check.trust : journey.trust;
  const reason = tracking ? reasonText(tracking.check.trust_reason, tracking.check.trust) : null;
  const missed = tracking?.missed ?? null;
  const onMap = wide === false && view === "map" && map !== null;
  const fresh = tracking && (
    <p aria-live="polite" className={cn("m-0 text-[13px]", stale ? "font-semibold text-partial" : "text-ink-soft")}>
      {stale ? t.stale(clock(tracking.as_of)) : t.fresh(clock(tracking.as_of))}
    </p>
  );

  return (
    <div dir="rtl" className="flex min-h-0 flex-1 flex-col">
      <TripHeader journey={journey} tracking={tracking} onBack={onBack} />
      <div className="on-light flex min-h-0 flex-1 flex-col bg-white text-ink">
        {!arrived && <TrustStrip trust={trust} reason={reason} className="shrink-0 px-5 lg:px-6" />}
        {missed && !arrived && (
          <div role="alert" className="mx-4 mt-3 flex shrink-0 flex-col gap-2 rounded-xl bg-schedule-bg p-4">
            <span className="font-semibold text-schedule">{missed.kind === "first_bus" ? t.busGone : t.changeBroken}</span>
            {missed.fallback_min !== null && <span className="text-sm text-ink-soft">{t.nextAfter(missed.fallback_min)}</span>}
            <button type="button" onClick={onReplan} className="mt-1 h-[52px] rounded-xl bg-road px-4 text-[17px] font-semibold text-white transition-colors hover:bg-road-dark">
              {t.replan}
            </button>
          </div>
        )}
        {arrived && next && (
          <div className="mx-4 mt-3 flex shrink-0 flex-col">
            <button type="button" onClick={onContinue} className="min-h-[52px] rounded-xl bg-road px-4 py-2 text-[17px] font-semibold text-white transition-colors hover:bg-road-dark">
              {t.continueTo(next)}
            </button>
          </div>
        )}
        {notice && (
          <p role="alert" className="m-0 shrink-0 px-5 pt-3 text-sm font-semibold text-schedule lg:px-6">
            {notice}
          </p>
        )}

        {onMap ? (
          <main className="relative min-h-0 flex-1">
            <TripMap {...map} />
            <div className="absolute end-3 bottom-3 rounded-lg bg-white px-3 py-1.5 shadow-[0_1px_3px_rgb(20_32_56/0.2)]">{fresh}</div>
          </main>
        ) : (
          <main className="relative min-h-0 flex-1 overflow-y-auto px-5 py-3 lg:px-6 lg:py-5">
            {tracking === undefined && <div role="status" aria-label={t.loading} className="h-40 rounded-xl bg-muted motion-safe:animate-pulse" />}
            {tracking === null && (
              <p role="status" className="m-0 text-[15px] text-ink-soft">
                {t.unavailable}
              </p>
            )}
            {tracking && (
              <>
                <TripStops journey={journey} tracking={tracking} />
                <div className="mt-2 flex flex-wrap items-center justify-between gap-x-3 border-t pt-1">
                  {!arrived && (
                    <button type="button" onClick={onReplan} className="-ms-2 min-h-11 rounded-lg px-2 text-sm font-medium text-road hover:underline">
                      {t.missedBus}
                    </button>
                  )}
                  {fresh}
                </div>
              </>
            )}
          </main>
        )}

        <div role="group" aria-label={t.view} className="mx-4 mt-2.5 mb-[max(1.125rem,env(safe-area-inset-bottom))] flex shrink-0 gap-1 rounded-xl bg-muted p-1 lg:hidden">
          {(["stops", "map"] as const).map((v) => (
            <button
              key={v}
              type="button"
              aria-pressed={view === v}
              onClick={() => setView(v)}
              className={cn("h-11 flex-1 rounded-[9px] font-semibold text-ink-soft transition-colors", view === v && "bg-white text-ink shadow-[0_1px_2px_rgb(20_32_56/0.12)]")}
            >
              {v === "stops" ? t.stops : t.map}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
