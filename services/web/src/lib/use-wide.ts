"use client";

import { useSyncExternalStore } from "react";

/** From here up the app is a sidebar beside a map. Tailwind's `lg:` is the same 1024 px:
 * styles use that, and only what must not be mounted twice (a map) asks here. */
const WIDE = "(min-width: 1024px)";

const subscribe = (changed: () => void) => {
  const media = window.matchMedia?.(WIDE);
  media?.addEventListener("change", changed);
  return () => media?.removeEventListener("change", changed);
};

/** Whether the window is wide; `null` on the server and while the page wakes up. */
export const useWide = (): boolean | null =>
  useSyncExternalStore<boolean | null>(subscribe, () => window.matchMedia?.(WIDE).matches ?? false, () => null);
