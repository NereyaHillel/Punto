"use client";

import dynamic from "next/dynamic";

/** MapLibre needs a browser, so the map is never rendered on the server. */
export const PlainMap = dynamic(() => import("@/components/plain-map"), {
  ssr: false,
  loading: () => <div className="size-full bg-muted" />,
});
