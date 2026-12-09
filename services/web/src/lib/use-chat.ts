"use client";

import { useCallback, useEffect, useReducer, useRef } from "react";

import { chat, ChatHttpError, type Sendable } from "@/lib/api";
import { initial, reduce } from "@/lib/chat-state";

type Position = { lat: number; lon: number };

/** Where the rider is, if the browser lets us ask (only on a secure page). Asked once;
 * a refusal is remembered too, so the rider isn't asked again. */
function askPosition(): Promise<Position | null> {
  if (typeof window === "undefined" || window.isSecureContext !== true) return Promise.resolve(null);
  const geolocation = navigator.geolocation;
  if (!geolocation) return Promise.resolve(null);
  return new Promise((resolve) => {
    // The browser's own timeout starts only after permission is given; an unanswered
    // prompt must not keep the chat waiting.
    const giveUp = setTimeout(() => resolve(null), 6000);
    geolocation.getCurrentPosition(
      ({ coords }) => {
        clearTimeout(giveUp);
        resolve({ lat: coords.latitude, lon: coords.longitude });
      },
      () => {
        clearTimeout(giveUp);
        resolve(null);
      },
      { timeout: 5000, maximumAge: 300_000 },
    );
  });
}

export function useChat() {
  const [state, dispatch] = useReducer(reduce, initial);
  const busy = useRef(false); // set at once: two taps in one tick must make one request
  const conversation = useRef<string | null>(null);
  const position = useRef<Promise<Position | null> | null>(null);
  const request = useRef<AbortController | null>(null);

  useEffect(() => () => request.current?.abort(), []);

  /** Starts a turn; false when one is already out (nothing was sent). */
  const send = useCallback((input: Sendable, selected?: string): boolean => {
    if (busy.current) return false;
    busy.current = true;
    const controller = new AbortController();
    request.current = controller;
    dispatch({ type: "sent", text: "message" in input ? input.message : undefined });
    void (async () => {
      let finished = false;
      try {
        position.current ??= askPosition();
        const where = await position.current;
        const body = {
          conversation_id: conversation.current,
          ...input,
          ...(where && { location: where }),
          ...(selected && { selected: { option_id: selected } }),
        };
        for await (const event of chat(body, controller.signal)) {
          if (event.event === "conversation") conversation.current = event.data.conversation_id;
          if (event.event === "done") finished = true;
          dispatch({ type: "event", event });
        }
        if (!finished) dispatch({ type: "failed" });
      } catch (error) {
        // The assistant forgot this conversation (expired or restarted): the next message starts a new one.
        if (error instanceof ChatHttpError && error.status === 404) conversation.current = null;
        if (!controller.signal.aborted) dispatch({ type: "failed" });
      } finally {
        busy.current = false;
      }
    })();
    return true;
  }, []);

  return { state, send, dispatch };
}
