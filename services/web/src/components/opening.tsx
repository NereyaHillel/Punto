import { strings } from "@/lib/strings";

/** The first screen: where to, and how the location is used. No suggested trips. */
export function Opening() {
  return (
    // mt-auto keeps the opening near the input, and still lets a short screen scroll.
    <div className="mt-auto flex flex-col gap-5">
      <div className="flex flex-col gap-3">
        <h1 className="font-heading text-[2.5rem] leading-[1.1]">{strings.opening.heading}</h1>
        <p className="max-w-[19rem] text-[1.0625rem] text-ink-soft">{strings.opening.intro}</p>
      </div>
      <p className="text-sm text-ink-soft">{strings.opening.location}</p>
    </div>
  );
}
