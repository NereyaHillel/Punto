import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

/** A stretch of the line: behind the bus, ahead of it, a later bus, on foot, or
 * waiting at the same stop. */
export type Stretch = "passed" | "ahead" | "later" | "walk" | "wait" | null;
const paint = { passed: "w-1.5 bg-passed", ahead: "w-1.5 bg-road", later: "w-1.5 bg-road-later", walk: "w-1.5 punto-walk-dots", wait: "w-0.5 bg-passed" } as const;

/** In the middle of a walk between two buses: someone walking. */
export const walker = (
  <span data-walker className="flex size-6 items-center justify-center text-ink-soft">
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="11.5" cy="4" r="1.6" fill="currentColor" />
      <path d="M12 8.5L13 14L10 17L8.5 21M13 14L15.5 17L16.5 21M12 8.5L8.5 10.5L7.5 13.5M12 8.5L15 11.5L17.5 12.5" />
    </svg>
  </span>
);

/** One row of the trip: the line runs through it, from the row above to the row below, with
 * its mark in the middle. Every row draws its own half, so the line never breaks. */
export function Row({ kind, above, below, mark, clear = 0, top = false, as: Tag = "div", className, children, ...rest }: {
  kind: "stop" | "bus" | "walk" | "end";
  above: Stretch;
  below: Stretch;
  mark?: ReactNode;
  clear?: number; // px from the mark's middle where a walk's dots stop, so none hides behind it
  top?: boolean; // the mark is beside the first line of a tall row, not in its middle
  as?: "li" | "div";
  className?: string;
  children: ReactNode;
  "data-bus"?: string;
}) {
  const dots = (side: "top" | "bottom") => ({ [side]: `calc(50% + ${clear}px)`, height: "auto" });
  return (
    <Tag data-row={kind} className={cn("relative flex items-center justify-between gap-2 py-1 ps-[62px]", className)} {...rest}>
      <span data-rail aria-hidden="true" className={cn("absolute inset-y-0 start-0 flex w-12 justify-center", top ? "items-start" : "items-center")}>
        {above && <span data-stretch={above} className={cn("absolute top-0", top ? "h-4" : "h-1/2", paint[above], top && above === "walk" && "hidden")} style={above === "walk" && !top ? dots("bottom") : undefined} />}
        {below && <span data-stretch={below} className={cn("absolute bottom-0", top ? "top-4" : "h-1/2", paint[below])} style={below === "walk" && !top ? dots("top") : undefined} />}
        <span className="relative flex">{mark}</span>
      </span>
      {children}
    </Tag>
  );
}
