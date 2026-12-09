"use client";

import { useEffect, useRef, useState } from "react";

import { getArrivals, getReliability } from "@/lib/api";
import type { Arrivals, Option, Reliability } from "@/lib/types";

const EVERY_MS = 30_000;
const visible = () => typeof document === "undefined" || document.visibilityState === "visible";

/** What the card shows beyond the plan: the bus's live minutes (every card) and the line's
 * reliability at the rider's stop (the open card only). `undefined` = still loading,
 * `null` = the request failed. */
export function useLive(option: Option, open: boolean, active = true) {
  const poll = useRef(active); // replaced lists load once and stop
  useEffect(() => {
    poll.current = active;
  }, [active]);
  const [arrivals, setArrivals] = useState<Arrivals | null | undefined>(undefined);
  const [reliability, setReliability] = useState<Reliability | null | undefined>(undefined);
  const stop = option.board.code;
  const line = option.line.line_ref;
  const at = option.board.time;

  useEffect(() => {
    const controller = new AbortController();
    const load = async () => {
      const result = await getArrivals(stop, line, controller.signal);
      if (!controller.signal.aborted) setArrivals(result);
    };
    void load();
    const timer = setInterval(() => poll.current && visible() && void load(), EVERY_MS);
    // Coming back to the tab: the minutes on screen may be old.
    const back = () => poll.current && visible() && void load();
    document.addEventListener("visibilitychange", back);
    return () => {
      controller.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", back);
    };
  }, [stop, line]);

  useEffect(() => {
    if (!open || !active) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = async () => {
      if (visible()) {
        const result = await getReliability(line, stop, at, controller.signal);
        if (controller.signal.aborted) return;
        setReliability(result);
        const wait = result?.status === "calculating" ? (result.retry_after_s ?? 5) * 1000 : EVERY_MS;
        timer = setTimeout(load, wait);
      } else {
        timer = setTimeout(load, EVERY_MS);
      }
    };
    void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [open, active, line, stop, at]);

  return { arrivals, reliability };
}
