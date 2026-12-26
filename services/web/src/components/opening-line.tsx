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
        <path d="M72 -400V176Q72 190 82 200L176 294" stroke={ROAD} strokeWidth="9" strokeLinejoin="round" />
        <path d="M176 294L262 380" stroke={LATER} strokeWidth="9" />
        <path d="M276 394L326 444" stroke={PASSED} strokeWidth="7" strokeLinecap="round" strokeDasharray="0 15" />
        <g fill="#fff">
          <circle cx="72" cy="52" r="3" />
          <circle cx="72" cy="168" r="3" />
          <circle cx="124" cy="242" r="3" />
          <circle cx="219" cy="337" r="3" />
        </g>
        <circle cx="176" cy="294" r="11" fill="#fff" stroke={INK} strokeWidth="5" />
        <circle cx="262" cy="380" r="9" fill="#fff" stroke={LATER} strokeWidth="5" />
        <circle cx="341" cy="462" r="15" fill="var(--color-ground)" stroke={INK} strokeWidth="6" />
      </svg>
      {/* In the sidebar it comes in from the map's side. */}
      <svg {...drawing} width="440" height="360" viewBox="0 0 440 360" className={cn(place, "end-0 hidden lg:block")}>
        <path d="M-10 90H150Q164 90 174 100L250 176" stroke={ROAD} strokeWidth="9" strokeLinejoin="round" />
        <path d="M250 176L322 248" stroke={LATER} strokeWidth="9" />
        <path d="M336 262L372 298" stroke={PASSED} strokeWidth="7" strokeLinecap="round" strokeDasharray="0 15" />
        <g fill="#fff">
          <circle cx="50" cy="90" r="3" />
          <circle cx="130" cy="90" r="3" />
          <circle cx="212" cy="138" r="3" />
        </g>
        <circle cx="250" cy="176" r="11" fill="#fff" stroke={INK} strokeWidth="5" />
        <circle cx="322" cy="248" r="9" fill="#fff" stroke={LATER} strokeWidth="5" />
        <circle cx="390" cy="316" r="15" fill="var(--color-ground)" stroke={INK} strokeWidth="6" />
      </svg>
    </>
  );
}
