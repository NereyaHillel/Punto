"use client";

import { useEffect, useRef, useState } from "react";

import { Bubble } from "@/components/bubbles";
import { ChatShell } from "@/components/chat-shell";
import { ConfirmCard } from "@/components/confirm-card";
import { Composer } from "@/components/composer";
import { OptionsView } from "@/components/options-view";
import { Opening } from "@/components/opening";
import { TripScreen } from "@/components/trip-screen";
import { strings } from "@/lib/strings";
import type { Journey } from "@/lib/types";
import { useChat } from "@/lib/use-chat";

/** The whole conversation: the opening screen, then what was said. */
export function Chat() {
  const { state, send, dispatch } = useChat();
  const end = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const wasBusy = useRef(false);
  // The trip screen, over the chat (which stays as it was, only hidden).
  const [trip, setTrip] = useState<{ journey: Journey; startedAt: string } | null>(null);

  useEffect(() => {
    const closed = () => setTrip(null); // the browser's Back
    window.addEventListener("popstate", closed);
    return () => window.removeEventListener("popstate", closed);
  }, []);

  const start = (journey: Journey) => {
    window.history.pushState({ punto: "trip" }, "");
    setTrip({ journey, startedAt: new Date().toISOString() });
  };
  const back = () => {
    setTrip(null);
    if (window.history.state?.punto === "trip") window.history.back();
  };
  const replan = () => {
    back();
    send({ action: { type: "replan" } });
  };

  // The card the rider has open in the newest options: their next question is about it.
  const newest = [...state.items].reverse().find((i) => i.kind === "options");
  const selected = newest?.open || undefined;
  const latestOptions = newest?.id;

  // The newest message is always in view.
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [state.items.length]);

  // After an answer the rider can type at once.
  useEffect(() => {
    if (wasBusy.current && !state.busy) field.current?.focus();
    wasBusy.current = state.busy;
  }, [state.busy]);

  return (
    <>
      {trip && <TripScreen journey={trip.journey} startedAt={trip.startedAt} onBack={back} onReplan={replan} />}
      <div hidden={trip !== null}>
    <ChatShell
      composer={
        <Composer
          placeholder={strings.composer.placeholder}
          disabled={state.busy}
          onSend={(message) => send({ message }, selected)}
          inputRef={field}
        />
      }
    >
      {state.items.length === 0 ? (
        <Opening disabled={state.busy} onExample={(message) => send({ message })} />
      ) : (
        state.items.map((item) => {
          if (item.kind === "me" || item.kind === "bot" || item.kind === "error")
            return <Bubble key={item.id} kind={item.kind} text={item.text} />;
          if (item.kind === "confirm")
            return (
              <ConfirmCard
                key={item.id}
                item={item}
                busy={state.busy}
                onChange={() => field.current?.focus()}
                onConfirm={(chosen) => {
                  const started = send({
                    action: { type: "confirm_places", confirmation: item.data.confirmation, ...chosen },
                  });
                  if (started) dispatch({ type: "confirmed", id: item.id, chosen });
                }}
              />
            );
          if (item.kind === "walk")
            return (
              <div key={item.id} className="flex">
                <button
                  type="button"
                  disabled={state.busy || item.used}
                  onClick={() => {
                    if (send({ action: { type: "by_bus" } })) dispatch({ type: "walked", id: item.id });
                  }}
                  className="min-h-11 rounded-full border border-road bg-white px-4 text-sm font-semibold text-road disabled:opacity-50"
                >
                  {strings.options.byBus}
                </button>
              </div>
            );
          return (
            <OptionsView
              key={item.id}
              item={item}
              busy={state.busy}
              active={item.id === latestOptions}
              onOpen={(journey) => dispatch({ type: "opened", id: item.id, journey })}
              onStart={start}
              onSort={(sort) => send({ action: { type: "set_sort", sort } })}
            />
          );
        })
      )}
      <div ref={end} />
    </ChatShell>
      </div>
    </>
  );
}
