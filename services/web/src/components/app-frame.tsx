"use client";

import type { ReactNode } from "react";

import { useWide } from "@/lib/use-wide";

/** The page: one column on a phone, a dark sidebar beside a map on a wide screen. The
 * layout is CSS, so the server's page is already right; the map comes once the width is
 * known, so a phone never loads one it doesn't show. */
export function AppFrame({ sidebar, map }: { sidebar: ReactNode; map: ReactNode }) {
  const wide = useWide();
  return (
    <div className="mx-auto flex h-dvh w-full max-w-[30rem] lg:max-w-none">
      <div className="relative flex min-w-0 flex-1 flex-col lg:w-[27.5rem] lg:flex-none lg:on-dark lg:bg-ink lg:text-white">
        {sidebar}
      </div>
      {wide && (
        <div data-map-slot className="relative min-w-0 flex-1">
          {map}
        </div>
      )}
    </div>
  );
}
