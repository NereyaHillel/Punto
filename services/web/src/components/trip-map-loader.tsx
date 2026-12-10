"use client";

import dynamic from "next/dynamic";

import { strings } from "@/lib/strings";

/** Leaflet needs a browser, so the map is never rendered on the server. */
export const TripMap = dynamic(() => import("@/components/trip-map"), {
  ssr: false,
  loading: () => <div role="status" aria-label={strings.loading} className="size-full min-h-80 bg-ground" />,
});
