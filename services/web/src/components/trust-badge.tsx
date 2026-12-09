import { strings } from "@/lib/strings";
import type { Trust } from "@/lib/types";
import { cn } from "@/lib/utils";

const look = {
  green: "bg-[#e7f4ec] text-sure",
  orange: "bg-[#fff4e5] text-partial",
  red: "bg-[#fbeaea] text-schedule",
} as const;

/** How much to trust the whole route, in words and a shape (never colour alone): green a
 * filled circle, orange a half circle, red a triangle (so it can't be taken for one bus's
 * dashed "timetable only" mark). */
export function TrustBadge({ trust }: { trust: Trust }) {
  return (
    <span
      data-trust={trust}
      className={cn("inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-[13px] font-semibold", look[trust])}
    >
      <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
        {trust === "green" && <circle cx="6" cy="6" r="5" fill="currentColor" />}
        {trust === "orange" && (
          <>
            <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <path d="M6 1.5a4.5 4.5 0 0 1 0 9z" fill="currentColor" />
          </>
        )}
        {trust === "red" && (
          <path d="M6 1l5 9H1z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
        )}
      </svg>
      {strings.trust[trust]}
    </span>
  );
}
