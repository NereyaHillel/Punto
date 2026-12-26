import { LinePlate } from "@/components/line-plate";
import { strings } from "@/lib/strings";
import { type BarPart, barParts } from "@/lib/trip-bar";
import type { Journey } from "@/lib/types";
import { cn } from "@/lib/utils";

const words = (part: BarPart) =>
  part.kind === "bus" ? strings.options.line(part.line) : strings.options[part.kind](part.minutes);

/** The trip as one bar, in travel order: dots on foot, a thin line waiting, solid blue on
 * a bus, each as wide as it is long. The same is said in words for a screen reader. */
export function TripBar({ journey }: { journey: Journey }) {
  const parts = barParts(journey);
  const small = journey.legs.length > 2; // three plates must fit a narrow phone
  return (
    <>
      <span aria-hidden="true" className="flex h-8 w-full items-center">
        <span className="size-2.5 shrink-0 rounded-full bg-ink" />
        {parts.map((part, i) => {
          const style = { flexGrow: Math.max(part.minutes, 1), flexBasis: 0 };
          if (part.kind !== "bus")
            return part.kind === "walk" ? (
              <span key={i} data-part="walk" style={style} className="punto-walk-dots-x h-1.5 min-w-3.5" />
            ) : (
              <span key={i} data-part="wait" style={style} className="h-0.5 min-w-1.5 bg-passed" />
            );
          return (
            <span key={i} data-part="bus" style={style} className="flex h-1.5 min-w-fit items-center justify-center rounded-full bg-road px-1">
              <LinePlate line={part.line} className={cn("ring-3 ring-white", small ? "px-1.5 text-base leading-6" : "text-base leading-6")} />
            </span>
          );
        })}
        <span className="size-2.5 shrink-0 rounded-[2px] bg-ink" />
      </span>
      <span className="sr-only">{parts.map(words).join(", ")}</span>
    </>
  );
}
