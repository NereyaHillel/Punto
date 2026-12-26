"use client";

import { useEffect, useRef, useState } from "react";

import { checkJourney, getReliability } from "@/lib/api";
import type { Journey, JourneyCheck, Reliability } from "@/lib/types";

const EVERY_MS = 30_000;
const NONE: (Reliability | null | undefined)[] = [];
const visible = () => typeof document === "undefined" || document.visibilityState === "visible";

/** A card's live state: transit's journey check (every card, every 30 s while the page is
 * visible) and each bus's reliability at its boarding stop, asked for as soon as the card
 * appears, so that it is there before a tap.
 * `undefined` = still loading, `null` = the request failed. A replaced list loads once
 * and stops; an answer for journeys this card no longer shows is dropped. */
export function useJourney(journey: Journey, open: boolean, active = true) {
  const poll = useRef(active);
  useEffect(() => {
    poll.current = active;
  }, [active]);
  const [check, setCheck] = useState<JourneyCheck | null | undefined>(undefined);
  // With the journey they are about: a card can switch to another one.
  const [figures, setFigures] = useState({ key: journey.id, found: NONE });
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
    if (!active) return;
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
      setFigures({ key, found });
      // They change once a day: ask again only for what is missing.
      if (found.some((r) => r?.status !== "ready")) timer = setTimeout(() => void load(), EVERY_MS);
    };
    void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [key, active]);

  return { check, reliability: figures.key === key ? figures.found : NONE };
}
