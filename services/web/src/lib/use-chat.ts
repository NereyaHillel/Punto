"use client";

import { useCallback, useEffect, useReducer, useRef } from "react";

import { chat, ChatHttpError, type Sendable } from "@/lib/api";
import { initial, reduce } from "@/lib/chat-state";
import { strings } from "@/lib/strings";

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

/** `onStarted(optionId)`: the assistant approved "התחלה" (gate 2), the trip screen opens. */
export function useChat(onStarted?: (optionId: string) => void) {
  const [state, dispatch] = useReducer(reduce, initial);
  const started = useRef(onStarted);
  useEffect(() => {
    started.current = onStarted;
  });
  const busy = useRef(false); // set at once: two taps in one tick must make one request
  const conversation = useRef<string | null>(null);
  const position = useRef<Promise<Position | null> | null>(null);
  const request = useRef<AbortController | null>(null);

  useEffect(() => () => request.current?.abort(), []);

  /** Starts a turn; false when one is already out (nothing was sent). `onDone(ok)` is
   * told how it ended. */
  const send = useCallback((input: Sendable, selected?: string, onDone?: (ok: boolean) => void): boolean => {
    if (busy.current) return false;
    if ("action" in input && conversation.current === null) {
      // A button from a conversation that has ended or expired: nothing to send it to.
      dispatch({ type: "failed", text: strings.expired });
      onDone?.(false);
      return false;
    }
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
          if (event.event === "trip_started") started.current?.(event.data.option_id);
          dispatch({ type: "event", event });
        }
        if (!finished) dispatch({ type: "failed" });
      } catch (error) {
        // The assistant forgot this conversation (expired or restarted): the next message starts a new one.
        const gone = error instanceof ChatHttpError && error.status === 404;
        if (gone) conversation.current = null;
        if (!controller.signal.aborted) dispatch({ type: "failed", text: gone ? strings.expired : undefined });
      } finally {
        busy.current = false;
        onDone?.(finished);
      }
    })();
    return true;
  }, []);

  /** Ends the conversation (the rider arrived, or asked for a fresh start): the
   * assistant forgets it, and the next message starts a new one. */
  const end = useCallback((reason: "arrived" | "fresh_start") => {
    const id = conversation.current;
    conversation.current = null;
    if (reason === "fresh_start") {
      request.current?.abort();
      busy.current = false;
      dispatch({ type: "reset" });
    }
    if (id === null) return;
    void (async () => {
      try {
        // Nothing to show: the stream is read only so the request completes.
        for await (const event of chat({ conversation_id: id, action: { type: "end", reason } }, new AbortController().signal)) void event;
      } catch {
        // Gone already (expired): nothing to end.
      }
    })();
  }, []);

  return { state, send, dispatch, end };
}
