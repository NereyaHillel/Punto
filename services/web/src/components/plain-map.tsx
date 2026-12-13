"use client";

import { useRef } from "react";

import { strings } from "@/lib/strings";
import { useMapLibre } from "@/lib/use-maplibre";

/** The map beside the chat while there is nothing to draw on it. It never asks where the
 * rider is: the first message does that. */
export default function PlainMap() {
  const box = useRef<HTMLDivElement>(null);
  const { failed } = useMapLibre(box, { center: [34.95, 31.9], zoom: 9 });
  if (failed)
    return <div className="flex size-full items-center justify-center bg-ground text-sm text-ink-soft">{strings.mapUnavailable}</div>;
  return <div ref={box} className="size-full" />;
}
