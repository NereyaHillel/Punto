"use client";

import { useState } from "react";

import { PlaceMap } from "@/components/place-map-loader";
import { Button } from "@/components/ui/button";
import type { Chosen, Item } from "@/lib/chat-state";
import { strings } from "@/lib/strings";
import type { Place, StopItem } from "@/lib/types";
import { cn } from "@/lib/utils";

type Props = {
  item: Extract<Item, { kind: "confirm" }>;
  busy?: boolean; // a request is out: nothing can be sent now
  onConfirm: (chosen: Chosen) => void;
  onChange: () => void;
};

const gap = (a: Place, s: StopItem) => (a.lat - s.lat) ** 2 + (a.lon - s.lon) ** 2;

/** "Is this where you mean?": the places in words and on a map, to confirm, adjust or change.
 * A tapped bus stop replaces the nearer place and keeps its code: the trip boards or gets off
 * exactly there. A dragged pin is a point: any stop within walking distance. */
export function ConfirmCard({ item, busy = false, onConfirm, onChange }: Props) {
  const { origin, destination } = item.data;
  const [from, setFrom] = useState<Place>(item.chosen?.origin ?? origin[0]);
  const [to, setTo] = useState<Place>(item.chosen?.destination ?? destination[0]);
  const open = item.status === "open";

  const pick = (end: "origin" | "destination", place: Place) => (end === "origin" ? setFrom(place) : setTo(place));
  const move = (end: "origin" | "destination", lat: number, lon: number) =>
    pick(end, { name: strings.confirm.onMap, lat, lon });
  const tapStop = (stop: StopItem) =>
    pick(gap(from, stop) <= gap(to, stop) ? "origin" : "destination", {
      name: stop.name_he,
      lat: stop.lat,
      lon: stop.lon,
      stop_code: stop.code,
    });

  // Confirmed: the places stay in view above the conversation (PlacesStrip).
  if (item.status === "confirmed")
    return (
      <p data-kind="confirm" className="m-0 self-center rounded-full bg-sure-bg px-4 py-1.5 text-sm font-semibold text-sure">
        {strings.confirm.confirmed}
      </p>
    );

  const row = (label: string, place: Place) => (
    <div className="flex min-h-10 flex-col justify-center">
      <span className="text-[13px] leading-tight text-ink-soft">{label}</span>
      <span className="text-[17px] leading-tight font-semibold">{place.name}</span>
    </div>
  );

  return (
    <div
      data-kind="confirm"
      className={cn("on-light flex w-full shrink-0 flex-col gap-3.5 overflow-hidden rounded-[20px] border bg-white p-4 text-ink", !open && "opacity-80")}
    >
      {open && <h2 className="m-0 font-heading text-[26px] leading-tight">{strings.confirm.heading}</h2>}
      {open && (
        <div role="group" aria-label={strings.confirm.mapLabel}>
          <PlaceMap origin={from} destination={to} onMove={move} onStop={tapStop} />
          <p className="m-0 mt-2 text-sm text-ink-soft">{strings.confirm.hint}</p>
        </div>
      )}
      <div className="relative flex flex-col gap-3 ps-9">
        <svg aria-hidden="true" width="20" height="72" viewBox="0 0 20 72" className="absolute start-0 top-1/2 -translate-y-1/2">
          <path d="M10 10V62" stroke="var(--color-passed)" strokeWidth="5" strokeLinecap="round" strokeDasharray="0 10" />
          <circle cx="10" cy="10" r="7" fill="#fff" stroke="var(--color-ink)" strokeWidth="5" />
          <circle cx="10" cy="62" r="7" fill="#fff" stroke="var(--color-road)" strokeWidth="5" />
        </svg>
        {row(strings.confirm.origin, from)}
        {row(strings.confirm.destination, to)}
      </div>
      {open && (
        <div className="flex gap-2">
          <Button
            type="button"
            disabled={busy}
            className="h-[50px] flex-2 rounded-full text-[17px] font-semibold"
            onClick={() => onConfirm({ origin: from, destination: to })}
          >
            {strings.confirm.confirm}
          </Button>
          <Button type="button" variant="outline" onClick={onChange} className="h-[50px] flex-1 rounded-full border-2 border-ink bg-white text-[17px]">
            {strings.confirm.change}
          </Button>
        </div>
      )}
    </div>
  );
}
