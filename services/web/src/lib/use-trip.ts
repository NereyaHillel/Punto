"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { getShape, trackJourney } from "@/lib/api";
import type { Journey, JourneyTracking } from "@/lib/types";

/** How often the trip is refreshed, and so how long the bus glides to its new place. */
export const EVERY_MS = 30_000;
/** An answer older than this is said to be old ("אין עדכון מאז"). */
export const STALE_MS = 120_000;
const visible = () => typeof document === "undefined" || document.visibilityState === "visible";

type Shapes = ([number, number][] | null | undefined)[];

/** The trip screen's data: transit's journey tracking every 30 s while the page is visible
 * (and when it comes back), each bus's line cut to the rider's stops (once), and whether
 * the answer on screen is old. A failed poll keeps the last answer; arriving stops it.
 * `undefined` = still loading, `null` = the first request failed. No journey: nothing is
 * asked. Answers are kept with the trip they are for, so one trip never shows another's. */
export function useTrip(journey: Journey | null, startedAt?: string) {
  const key = journey ? `${journey.id}|${startedAt ?? ""}` : null;
  const [answer, setAnswer] = useState<{ key: string; tracking: JourneyTracking | null } | null>(null);
  const [lines, setLines] = useState<{ key: string; shapes: Shapes } | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const arrived = useRef(false);
  const current = useRef(journey);
  useEffect(() => {
    current.current = journey; // before the loads below, which read it
  });

  useEffect(() => {
    if (key === null) return;
    arrived.current = false;
    const controller = new AbortController();
    const load = async () => {
      if (arrived.current || !current.current) return;
      const result = await trackJourney(current.current, startedAt, controller.signal);
      if (controller.signal.aborted) return;
      setAnswer((last) => (result || last?.key !== key ? { key, tracking: result } : last));
      if (result && result.current_leg === null) arrived.current = true;
    };
    void load();
    const timer = setInterval(() => {
      setNow(Date.now());
      if (visible()) void load();
    }, EVERY_MS);
    const back = () => visible() && void load();
    document.addEventListener("visibilitychange", back);
    return () => {
      controller.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", back);
    };
  }, [key, startedAt]);

  useEffect(() => {
    const legs = current.current?.legs;
    if (key === null || !legs) return;
    const controller = new AbortController();
    void Promise.all(
      legs.map((leg) =>
        getShape(leg.trip.id, leg.board.stop_index, leg.alight.stop_index, controller.signal),
      ),
    ).then((found) => {
      if (!controller.signal.aborted) setLines({ key, shapes: found.map((s) => (s ? s.points : null)) });
    });
    return () => controller.abort();
  }, [key]);

  const tracking = answer && answer.key === key ? answer.tracking : undefined;
  const buses = journey?.legs.length ?? 0;
  const loading = useMemo<Shapes>(() => Array(buses).fill(undefined), [buses]);
  const shapes = lines && lines.key === key ? lines.shapes : loading;
  // An arrived trip isn't refreshed any more, so it is never "old".
  const stale = Boolean(
    tracking && tracking.current_leg !== null && now - new Date(tracking.as_of).getTime() > STALE_MS,
  );
  return { tracking, shapes, stale };
}
