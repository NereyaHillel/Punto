"use client";

import { useEffect, useRef, useState } from "react";

import { AppFrame } from "@/components/app-frame";
import { Bubble, Waiting } from "@/components/bubbles";
import { ChatShell } from "@/components/chat-shell";
import { ConfirmCard } from "@/components/confirm-card";
import { Composer } from "@/components/composer";
import { OptionsView } from "@/components/options-view";
import { Opening } from "@/components/opening";
import { PlacesStrip } from "@/components/places-strip";
import { PlainMap } from "@/components/plain-map-loader";
import { TripMap } from "@/components/trip-map-loader";
import { TripScreen } from "@/components/trip-screen";
import { lastDestination, shownPlaces } from "@/lib/chat-state";
import { strings } from "@/lib/strings";
import type { Journey } from "@/lib/types";
import { useChat } from "@/lib/use-chat";
import { useRoutePreview } from "@/lib/use-route-preview";
import { useWide } from "@/lib/use-wide";
import { type Trip, useTripData } from "@/lib/use-trip-data";

/** The whole conversation: the opening screen, then what was said. */
export function Chat() {
  // The trip screen, over the chat (which stays as it was, only hidden).
  const [trip, setTrip] = useState<Trip | null>(null);
  // Set after each render: opens the trip screen once the assistant approves a start.
  const openTrip = useRef<(optionId: string) => void>(() => {});
  const { state, send, dispatch, end: endConversation } = useChat((optionId) => openTrip.current(optionId));
  useEffect(() => {
    openTrip.current = (optionId) => {
      const journey = state.items
        .flatMap((item) => (item.kind === "options" ? item.data.options : []))
        .findLast((j) => j.id === optionId);
      if (!journey) return;
      window.history.pushState({ punto: "trip" }, "");
      setTrip({ journey, startedAt: new Date().toISOString() });
    };
  });
  const end = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const wasBusy = useRef(false);

  useEffect(() => {
    const closed = () => setTrip(null); // the browser's Back
    window.addEventListener("popstate", closed);
    return () => window.removeEventListener("popstate", closed);
  }, []);

  // "התחלה" asks the assistant first (gate 2: it checks the bus is still catchable); the
  // trip screen opens only when it answers trip_started.
  const start = (journey: Journey) => send({ action: { type: "start_trip", option_id: journey.id } });
  const back = () => {
    setTrip(null);
    if (window.history.state?.punto === "trip") window.history.back();
  };
  // "Plan again from here": the trip screen closes only once the new plan has arrived;
  // if it fails (the conversation expired, say), the trip screen stays and says so.
  const [replanFailed, setReplanFailed] = useState(false);
  const planFrom = (type: "replan" | "continue_trip") => {
    setReplanFailed(false);
    send({ action: { type } }, undefined, (ok) => {
      if (!ok) return setReplanFailed(true);
      dispatch({ type: "replanned" });
      back();
    });
  };

  // The card the rider has open in the newest options: their next question is about it.
  const newest = [...state.items].reverse().find((i) => i.kind === "options");
  const selected = newest?.open || undefined;
  const latestOptions = newest?.id;

  // The newest message is always in view. New routes show from the top of their list, where
  // the best one is: the assistant's words about them come after.
  const list = useRef<HTMLDivElement>(null);
  const after = state.items.slice(state.items.findLastIndex((i) => i.kind === "options") + 1);
  const routesAreNewest = Boolean(newest?.data.options.length) && after.every((i) => i.kind === "bot");
  useEffect(() => {
    if (routesAreNewest && !state.busy) list.current?.scrollIntoView?.({ block: "start" });
    else end.current?.scrollIntoView?.({ block: "end" });
  }, [state.items.length, state.busy, routesAreNewest]);

  // After an answer the rider can type at once, on a computer. On a phone the cursor opens
  // the keyboard over the answer: there it closes on sending, and opens when the box is tapped.
  useEffect(() => {
    const mouse = window.matchMedia?.("(pointer: fine)").matches ?? false;
    if (state.busy && !mouse) field.current?.blur();
    if (wasBusy.current && !state.busy && mouse) field.current?.focus();
    wasBusy.current = state.busy;
  }, [state.busy]);

  const places = shownPlaces(state);
  const from = places?.origin;
  const data = useTripData(trip, lastDestination(state) ?? undefined, from ? [from.lat, from.lon] : undefined);
  const write = () => field.current?.focus();
  const [example, setExample] = useState({ text: "", taps: 0 });

  // The open card's route, on the map beside the chat (a phone has none, and asks nothing).
  const wide = useWide();
  const lastMap = state.items.findLast((i) => i.kind === "options" || i.kind === "confirm");
  const shown = lastMap?.kind === "options" ? lastMap.data.options.find((j) => j.id === lastMap.open) : undefined;
  const preview = useRoutePreview(wide && !trip && shown ? shown : null, places);
  const map = data?.map ?? preview;

  const chat = (
    <ChatShell
      opening={state.items.length === 0}
      places={places && <PlacesStrip places={places} onChange={write} />}
      onFreshStart={state.items.length > 0 ? () => endConversation("fresh_start") : undefined}
      composer={
        <Composer
          key={example.taps} // a tapped example starts the box again, with its words
          initial={example.text}
          // A hint for the first message only: after that the rider knows what to write.
          placeholder={state.items.length === 0 ? strings.composer.placeholder : ""}
          disabled={state.busy}
          onSend={(message) => send({ message }, selected)}
          inputRef={field}
        />
      }
    >
      {state.items.length === 0 ? (
        <Opening onExample={(text) => setExample((last) => ({ text, taps: last.taps + 1 }))} />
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
                onChange={write}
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
                  className="min-h-11 rounded-xl border border-input bg-white px-5 text-[15px] font-semibold text-road disabled:opacity-50"
                >
                  {strings.options.byBus}
                </button>
              </div>
            );
          return (
            <div key={item.id} ref={item.id === latestOptions ? list : undefined} data-list={item.id === latestOptions ? "newest" : "old"} className="scroll-mt-3">
              <OptionsView
                item={item}
                busy={state.busy}
                active={item.id === latestOptions}
                onOpen={(journey) => dispatch({ type: "opened", id: item.id, journey })}
                onStart={start}
                onSort={(sort) => send({ action: { type: "set_sort", sort } })}
              />
            </div>
          );
        })
      )}
      {state.busy && <Waiting />}
      <div ref={end} />
    </ChatShell>
  );

  return (
    <AppFrame
      map={map ? <TripMap {...map} /> : <PlainMap />}
      sidebar={
        <>
          {trip && data && (
            <TripScreen
              key={trip.startedAt}
              data={data}
              onBack={back}
              onReplan={() => planFrom("replan")}
              onContinue={() => planFrom("continue_trip")}
              next={state.nextDestination}
              notice={replanFailed ? strings.trip.replanFailed : undefined}
              // With a next destination the conversation goes on: arriving here is a stop on the way.
              onArrived={() => state.nextDestination === null && endConversation("arrived")}
            />
          )}
          <div hidden={trip !== null} className="flex min-h-0 flex-1 flex-col">
            {chat}
          </div>
        </>
      }
    />
  );
}
