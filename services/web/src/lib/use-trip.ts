"use client";

import { useEffect, useRef, useState } from "react";

import { getShape, trackJourney } from "@/lib/api";
import type { Journey, JourneyTracking } from "@/lib/types";

const EVERY_MS = 30_000;
/** An answer older than this is said to be old ("אין עדכון מאז"). */
export const STALE_MS = 120_000;
const visible = () => typeof document === "undefined" || document.visibilityState === "visible";

/** The trip screen's data: transit's journey tracking every 30 s while the page is visible
 * (and when it comes back), each bus's line cut to the rider's stops (once), and whether
 * the answer on screen is old. A failed poll keeps the last answer; arriving stops it.
 * `undefined` = still loading, `null` = the first request failed. */
export function useTrip(journey: Journey, startedAt?: string) {
  const [tracking, setTracking] = useState<JourneyTracking | null | undefined>(undefined);
  const [shapes, setShapes] = useState<([number, number][] | null | undefined)[]>([]);
  const [now, setNow] = useState(() => Date.now());
  const arrived = useRef(false);
  const current = useRef(journey);
  useEffect(() => {
    current.current = journey; // before the loads below, which read it
  });
  const key = journey.id;

  useEffect(() => {
    arrived.current = false;
    const controller = new AbortController();
    const load = async () => {
      if (arrived.current) return;
      const result = await trackJourney(current.current, startedAt, controller.signal);
      if (controller.signal.aborted) return;
      setTracking((last) => result ?? (last === undefined ? null : last));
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
    const controller = new AbortController();
    const legs = current.current.legs;
    setShapes(legs.map(() => undefined));
    void Promise.all(
      legs.map((leg) =>
        getShape(leg.trip.id, leg.board.stop_index, leg.alight.stop_index, controller.signal),
      ),
    ).then((found) => {
      if (!controller.signal.aborted) setShapes(found.map((s) => (s ? s.points : null)));
    });
    return () => controller.abort();
  }, [key]);

  // An arrived trip isn't refreshed any more, so it is never "old".
  const stale = Boolean(
    tracking && tracking.current_leg !== null && now - new Date(tracking.as_of).getTime() > STALE_MS,
  );
  return { tracking, shapes, stale };
}
