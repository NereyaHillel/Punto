"use client";

import dynamic from "next/dynamic";

import { strings } from "@/lib/strings";

/** The map needs a browser (MapLibre needs WebGL and `window`), so it is never rendered on the server. */
export const PlaceMap = dynamic(() => import("@/components/place-map"), {
  ssr: false,
  loading: () => <div className="h-56 w-full rounded-xl bg-ground" aria-label={strings.loading} />,
});
