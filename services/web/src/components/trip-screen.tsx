"use client";

import { useEffect, useRef, useState } from "react";

import { clock } from "@/components/journey-legs";
import { TripMap } from "@/components/trip-map-loader";
import { TripStops } from "@/components/trip-stops";
import { TrustBadge } from "@/components/trust-badge";
import { reasonText } from "@/lib/reason";
import { strings } from "@/lib/strings";
import type { Journey, JourneyTracking } from "@/lib/types";
import { useTrip } from "@/lib/use-trip";
import { useWalkPaths } from "@/lib/use-walk-paths";
import { cn } from "@/lib/utils";

const t = strings.trip;
const WIDE = "(min-width: 1024px)";

function useWide(): boolean {
  // Read at once (the screen only renders in the browser): no narrow flash on a desktop.
  const [wide, setWide] = useState(() => typeof window !== "undefined" && window.matchMedia?.(WIDE).matches === true);
  useEffect(() => {
    const media = window.matchMedia(WIDE);
    const update = () => setWide(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  return wide;
}

function NextStop({ tracking }: { tracking: JourneyTracking }) {
  const current = tracking.current_leg;
  if (current === null) return null;
  const leg = tracking.legs[current];
  // Waiting for this bus: the next stop is where the rider boards, with no count yet.
  const riding = leg.state === "riding";
  const next = riding ? leg.stops[leg.bus_after + 1] : leg.stops[0];
  if (!next) return null;
  const last = current === tracking.legs.length - 1;
  return (
    <div className="flex flex-col gap-1 rounded-2xl border bg-white p-3.5 shadow-sm">
      <span className="text-[13px] text-ink-soft">{t.nextStop}</span>
      <span className="flex items-baseline justify-between text-[17px] font-bold">
        <span>{next.name_he}</span>
        <span>{clock(next.expected_at)}</span>
      </span>
      {riding && leg.stops_to_go !== null && (
        <span className="text-[13px] text-partial">{last ? t.toGetOff(leg.stops_to_go) : t.toChange(leg.stops_to_go)}</span>
      )}
    </div>
  );
}

type Props = {
  journey: Journey;
  startedAt: string;
  onBack: () => void;
  onReplan: () => void;
  onArrived?: () => void; // once, when the rider is first seen to have arrived
  notice?: string; // something the trip screen must say (a failed re-plan)
  destination?: [number, number]; // where the rider is going, when the chat knows it
};

/** Following the trip: the whole route on one line and on a map, refreshed every 30 s. */
export function TripScreen({ journey, startedAt, onBack, onReplan, onArrived, notice, destination }: Props) {
  const { tracking, shapes, stale } = useTrip(journey, startedAt);
  const wide = useWide();
  const [view, setView] = useState<"stops" | "map">("stops");
  const last = journey.legs[journey.legs.length - 1];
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

  // The walks: between buses, and from the last stop to the destination (when known).
  const pairs: [[number, number], [number, number]][] = tracking
    ? tracking.legs.slice(1).map((leg, i) => {
        const from = tracking.legs[i].stops[tracking.legs[i].stops.length - 1];
        const to = leg.stops[0];
        return [
          [from.lat, from.lon],
          [to.lat, to.lon],
        ];
      })
    : [];
  const end = tracking?.legs[tracking.legs.length - 1]?.stops.at(-1);
  if (end && destination && (end.lat !== destination[0] || end.lon !== destination[1])) {
    pairs.push([[end.lat, end.lon], destination]);
  }
  const walks = useWalkPaths(pairs);
  const current = tracking && tracking.current_leg !== null ? tracking.legs[tracking.current_leg] : null;
  // The bus is drawn only once the rider is on it (the design's anti-goal).
  const riding = current?.state === "riding" ? current : null;
  const map = tracking && (
    <div className="flex h-full min-h-96 flex-col gap-3">
      <div className="min-h-80 flex-1 overflow-hidden rounded-2xl border">
        <TripMap
          legs={tracking.legs}
          shapes={shapes}
          walks={walks}
          destination={[last.alight.lat, last.alight.lon]}
          bus={riding ? riding.bus : null}
        />
      </div>
      <NextStop tracking={tracking} />
    </div>
  );
  const stops = tracking && <TripStops journey={journey} tracking={tracking} onMissed={onReplan} />;

  return (
    <div dir="rtl" className="flex min-h-dvh flex-col bg-ground">
      <header className="flex flex-col gap-2.5 border-b bg-white px-3.5 pt-2.5 pb-3">
        <div className="flex items-center justify-between">
          <button type="button" onClick={onBack} className="flex min-h-11 items-center gap-1 text-[15px]">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <path d="M9 6l6 6-6 6" />
            </svg>
            {t.back}
          </button>
          <TrustBadge trust={trust} />
        </div>
        <div className="flex items-center justify-between gap-2">
          <div className="flex flex-col">
            <span className="text-xl font-bold">{arrived ? t.arrived : last.alight.name_he}</span>
            {tracking && !arrived && <span className="text-sm text-ink-soft">{t.arrive(clock(tracking.arrive_at))}</span>}
          </div>
          <span className="flex items-center gap-1.5">
            {journey.legs.map((leg, i) => (
              <span key={leg.trip.id + i} className="rounded-md bg-plate px-2 py-0.5 font-heading text-[17px]">
                {leg.line.short_name}
              </span>
            ))}
          </span>
        </div>
        {reason && !arrived && <p className="m-0 text-[13px] text-partial">{reason}</p>}
        {notice && (
          <p role="alert" className="m-0 text-[13px] font-semibold text-schedule">
            {notice}
          </p>
        )}
        {!wide && (
          <div role="group" aria-label={t.view} className="grid grid-cols-2 rounded-xl bg-ground p-[3px]">
            {(["stops", "map"] as const).map((v) => (
              <button
                key={v}
                type="button"
                aria-pressed={view === v}
                onClick={() => setView(v)}
                className={cn("min-h-10 rounded-[10px] text-sm", view === v ? "bg-white font-semibold shadow-sm" : "text-ink-soft")}
              >
                {v === "stops" ? t.stops : t.map}
              </button>
            ))}
          </div>
        )}
      </header>

      {missed && !arrived && (
        <div role="alert" className="mx-3.5 mt-3 flex flex-col gap-2 rounded-2xl border border-schedule bg-white p-3.5">
          <span className="font-semibold text-schedule">{missed.kind === "first_bus" ? t.busGone : t.changeBroken}</span>
          {missed.fallback_min !== null && <span className="text-sm text-ink-soft">{t.nextAfter(missed.fallback_min)}</span>}
          <button type="button" onClick={onReplan} className="min-h-11 rounded-full bg-road px-4 text-sm font-semibold text-white">
            {t.replan}
          </button>
        </div>
      )}

      <main className={cn("flex-1 p-3.5", wide && "grid grid-cols-2 gap-4")}>
        {tracking === undefined && <div role="status" aria-label={t.loading} className="h-40 animate-pulse rounded-2xl bg-line" />}
        {tracking === null && (
          <p role="status" className="m-0 rounded-2xl border bg-white p-3.5 text-sm text-ink-soft">
            {t.unavailable}
          </p>
        )}
        {wide ? (
          <>
            <div>{stops}</div>
            {map}
          </>
        ) : view === "stops" ? (
          stops
        ) : (
          map
        )}
        {tracking && (
          <p aria-live="polite" className={cn("m-0 mt-2 text-center text-xs", stale ? "text-partial" : "text-ink-soft", wide && "col-span-2")}>
            {stale ? t.stale(clock(tracking.as_of)) : t.fresh(clock(tracking.as_of))}
          </p>
        )}
      </main>
    </div>
  );
}
