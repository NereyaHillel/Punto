"use client";

import { useState } from "react";

import { PlaceMap } from "@/components/place-map-loader";
import { Button } from "@/components/ui/button";
import type { Chosen, Item } from "@/lib/chat-state";
import { strings } from "@/lib/strings";
import type { Place } from "@/lib/types";
import { cn } from "@/lib/utils";

type Props = {
  item: Extract<Item, { kind: "confirm" }>;
  busy?: boolean; // a request is out: nothing can be sent now
  onConfirm: (chosen: Chosen) => void;
  onChange: () => void;
};

/** "Is this where you mean?": the places in words and on a map, to confirm, adjust or change. */
export function ConfirmCard({ item, busy = false, onConfirm, onChange }: Props) {
  const { origin, destination } = item.data;
  const [from, setFrom] = useState<Place>(item.chosen?.origin ?? origin[0]);
  const [to, setTo] = useState<Place>(item.chosen?.destination ?? destination[0]);
  const open = item.status === "open";

  const pick = (end: "origin" | "destination", place: Place) => (end === "origin" ? setFrom(place) : setTo(place));
  const move = (end: "origin" | "destination", lat: number, lon: number) =>
    pick(end, { name: strings.confirm.onMap, lat, lon });

  const row = (label: string, place: Place, end: "origin" | "destination", all: Place[]) => (
    <div className="flex flex-col gap-1">
      <div className="flex gap-2">
        <span className="text-ink-soft">{label}</span>
        <span className="font-medium">{place.name}</span>
      </div>
      {open && all.length > 1 && (
        <div className="flex flex-wrap gap-1.5" aria-label={strings.confirm.others}>
          {all
            .filter((p) => p !== place)
            .map((p, i) => (
              <button
                key={`${i}-${p.lat},${p.lon}`}
                type="button"
                className="rounded-full border px-2.5 py-1 text-sm"
                onClick={() => pick(end, p)}
              >
                {p.name}
              </button>
            ))}
        </div>
      )}
    </div>
  );

  return (
    <div
      data-kind="confirm"
      className={cn("flex w-full max-w-[22rem] flex-col gap-2.5 self-start rounded-2xl border bg-white p-3", !open && "opacity-80")}
    >
      {open && (
        <div role="group" aria-label={strings.confirm.mapLabel}>
          <PlaceMap
            origin={from}
            destination={to}
            originCandidates={origin}
            destinationCandidates={destination}
            onMove={move}
            onPick={pick}
          />
          <p className="mt-1 text-sm text-ink-soft">{strings.confirm.hint}</p>
        </div>
      )}
      {row(strings.confirm.origin, from, "origin", origin)}
      {row(strings.confirm.destination, to, "destination", destination)}
      {open && (
        <div className="flex gap-2">
          <Button
            type="button"
            disabled={busy}
            onClick={() => onConfirm({ origin: from, destination: to })}
          >
            {strings.confirm.confirm}
          </Button>
          <Button type="button" variant="outline" onClick={onChange}>
            {strings.confirm.change}
          </Button>
        </div>
      )}
      {item.status === "confirmed" && <span className="text-sm text-sure">{strings.confirm.confirmed}</span>}
    </div>
  );
}
