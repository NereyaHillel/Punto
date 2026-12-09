"use client";

import { useEffect, useRef } from "react";

import { Bubble } from "@/components/bubbles";
import { ChatShell } from "@/components/chat-shell";
import { ConfirmCard } from "@/components/confirm-card";
import { Composer } from "@/components/composer";
import { OptionsView } from "@/components/options-view";
import { Opening } from "@/components/opening";
import { strings } from "@/lib/strings";
import { useChat } from "@/lib/use-chat";

/** The whole conversation: the opening screen, then what was said. */
export function Chat() {
  const { state, send, dispatch } = useChat();
  const end = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const wasBusy = useRef(false);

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
          return (
            <OptionsView
              key={item.id}
              item={item}
              busy={state.busy}
              active={item.id === latestOptions}
              onOpen={(trip) => dispatch({ type: "opened", id: item.id, trip })}
              onSort={(sort) => send({ action: { type: "set_sort", sort } })}
            />
          );
        })
      )}
      <div ref={end} />
    </ChatShell>
  );
}
