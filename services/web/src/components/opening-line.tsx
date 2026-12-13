import { cn } from "@/lib/utils";

const ROAD = "var(--color-road)";
const LATER = "var(--color-road-later)";
const PASSED = "var(--color-passed)";
const INK = "var(--color-ink)";

/** A line that has no destination yet: it ends at an open stop above the question. Only a
 * drawing, never a map. It is cut from the top when the screen is short. */
export function OpeningLine() {
  const drawing = { "aria-hidden": true, "data-opening-line": true, fill: "none" } as const;
  const place = "absolute bottom-0 max-w-none overflow-visible"; // the box around it does the cutting
  return (
    <>
      <svg {...drawing} width="390" height="500" viewBox="0 0 390 500" className={cn(place, "end-0 lg:hidden")}>
        <path d="M72 -400V176Q72 190 82 200L176 294" stroke={ROAD} strokeWidth="14" strokeLinejoin="round" />
        <path d="M176 294L262 380" stroke={LATER} strokeWidth="14" />
        <path d="M276 394L326 444" stroke={PASSED} strokeWidth="9" strokeLinecap="round" strokeDasharray="0 17" />
        <g fill="#fff">
          <circle cx="72" cy="52" r="5" />
          <circle cx="72" cy="168" r="5" />
          <circle cx="124" cy="242" r="5" />
          <circle cx="219" cy="337" r="5" />
        </g>
        <circle cx="176" cy="294" r="15" fill="#fff" stroke={INK} strokeWidth="6" />
        <circle cx="262" cy="380" r="12" fill="#fff" stroke={LATER} strokeWidth="6" />
        <circle cx="341" cy="462" r="19" fill="var(--color-ground)" stroke={INK} strokeWidth="7" />
      </svg>
      {/* In the sidebar it comes in from the map's side. */}
      <svg {...drawing} width="440" height="230" viewBox="0 0 440 230" className={cn(place, "end-0 hidden lg:block")}>
        <path d="M-10 20H196Q210 20 220 30L296 106" stroke="#fff" strokeWidth="20" strokeLinejoin="round" />
        <path d="M-10 20H196Q210 20 220 30L300 110" stroke={ROAD} strokeWidth="14" strokeLinejoin="round" />
        <path d="M324 134L352 162" stroke={PASSED} strokeWidth="8" strokeLinecap="round" strokeDasharray="0 15" />
        <circle cx="300" cy="110" r="13" fill="#fff" stroke={INK} strokeWidth="6" />
        <circle cx="384" cy="186" r="19" fill={INK} stroke="#fff" strokeWidth="7" />
      </svg>
    </>
  );
}
