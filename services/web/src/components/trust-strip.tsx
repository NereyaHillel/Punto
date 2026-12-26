import type { ReactNode } from "react";

import { strings } from "@/lib/strings";
import type { Trust } from "@/lib/types";
import { cn } from "@/lib/utils";

const look = {
  green: "bg-sure-bg text-sure",
  orange: "bg-partial-bg text-partial",
  red: "bg-schedule-bg text-schedule",
} as const;

/** How much to trust the whole route, in words and a shape (never colour alone) and why:
 * green a filled circle, orange a half circle, red a triangle (so it can't be taken for one
 * bus's dashed "timetable only" mark). `children`: more that belongs to it. */
export function TrustStrip({ trust, reason, children, className }: { trust: Trust; reason: string | null; children?: ReactNode; className?: string }) {
  return (
    <div data-trust={trust} className={cn("flex items-start gap-2.5 px-4 py-2.5 text-sm leading-normal text-pretty", look[trust], className)}>
      <svg width="18" height="18" viewBox="0 0 12 12" aria-hidden="true" className="mt-0.5 shrink-0">
        {trust === "green" && <circle cx="6" cy="6" r="5" fill="currentColor" />}
        {trust === "orange" && (
          <>
            <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <path d="M6 1.5a4.5 4.5 0 0 1 0 9z" fill="currentColor" />
          </>
        )}
        {trust === "red" && <path d="M6 1l5 9H1z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />}
      </svg>
      <div className="flex min-w-0 flex-col">
        <span className="text-[15px] font-semibold">{strings.trust[trust]}</span>
        {children}
        {reason && <p className="m-0 text-ink">{reason}</p>}
      </div>
    </div>
  );
}
