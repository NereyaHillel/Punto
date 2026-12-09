"use client";

import { useEffect, useRef, useState } from "react";

import { checkJourney, getReliability } from "@/lib/api";
import type { Journey, JourneyCheck, Reliability } from "@/lib/types";

const EVERY_MS = 30_000;
const visible = () => typeof document === "undefined" || document.visibilityState === "visible";

/** A card's live state: transit's journey check (every card, every 30 s while the page is
 * visible) and, for the open card, each bus's reliability at its boarding stop.
 * `undefined` = still loading, `null` = the request failed. A replaced list loads once
 * and stops; an answer for journeys this card no longer shows is dropped. */
export function useJourney(journey: Journey, open: boolean, active = true) {
  const poll = useRef(active);
  useEffect(() => {
    poll.current = active;
  }, [active]);
  const [check, setCheck] = useState<JourneyCheck | null | undefined>(undefined);
  const [reliability, setReliability] = useState<(Reliability | null | undefined)[]>([]);
  // Re-run only when the journey (or open) changes, not on every new object for it.
  const key = journey.id;
  const current = useRef(journey);
  useEffect(() => {
    current.current = journey; // before the loads below, which read it
  });

  useEffect(() => {
    const controller = new AbortController();
    const load = async () => {
      const result = await checkJourney(current.current, open, controller.signal);
      // A failed poll keeps the last answer: the plan's colour never comes back over live data.
      if (!controller.signal.aborted) setCheck((last) => result ?? (last === undefined ? null : last));
    };
    void load();
    const timer = setInterval(() => poll.current && visible() && void load(), EVERY_MS);
    const back = () => poll.current && visible() && void load();
    document.addEventListener("visibilitychange", back);
    return () => {
      controller.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", back);
    };
  }, [key, open]);

  useEffect(() => {
    if (!open || !active) return;
    const controller = new AbortController();
    const legs = current.current.legs;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = async () => {
      const found = await Promise.all(
        legs.map((leg) =>
          getReliability(leg.line.line_ref, leg.board.code, leg.board.time, controller.signal),
        ),
      );
      if (controller.signal.aborted) return;
      setReliability(found);
      // Still being calculated somewhere: ask again when transit says, else in 30 s.
      const waits = found.filter((r) => r?.status === "calculating").map((r) => r?.retry_after_s ?? 5);
      timer = setTimeout(() => void load(), waits.length ? Math.min(...waits) * 1000 : EVERY_MS);
    };
    void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [key, open, active]);

  return { check, reliability };
}
