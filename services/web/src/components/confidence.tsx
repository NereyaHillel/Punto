import { strings } from "@/lib/strings";
import type { Colour } from "@/lib/types";

const colour = { green: "text-sure", orange: "text-partial", red: "text-schedule" } as const;

/** How far to trust the minutes. Never by colour alone: filled circle = on its way,
 * half circle = old GPS, dashed circle = timetable only; the words always accompany it. */
export function Confidence({ kind, age }: { kind: Colour; age?: number | null }) {
  const label =
    kind === "green"
      ? strings.confidence.green
      : kind === "orange"
        ? age == null
          ? strings.confidence.orangeNoAge
          : strings.confidence.orange(age)
        : strings.confidence.red;
  return (
    <span data-confidence={kind} className={`inline-flex items-center gap-1 text-sm ${colour[kind]}`}>
      <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
        {kind === "green" && <circle cx="6" cy="6" r="5" fill="currentColor" />}
        {kind === "orange" && (
          <>
            <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <path d="M6 1.5a4.5 4.5 0 0 1 0 9z" fill="currentColor" />
          </>
        )}
        {kind === "red" && (
          <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeDasharray="2.5 2" />
        )}
      </svg>
      <span>{label}</span>
    </span>
  );
}
