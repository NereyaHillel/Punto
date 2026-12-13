import { OpeningLine } from "@/components/opening-line";
import { strings } from "@/lib/strings";

/** The first screen: where to, and how the location is used. No suggested trips. */
export function Opening() {
  return (
    <div className="flex flex-1 flex-col lg:justify-center [@media(max-height:559px)]:pt-20">
      {/* What room the words leave; the box runs to the screen's edges, under the header. */}
      <div className="relative -mx-4 min-h-0 flex-1 overflow-hidden lg:-mx-6 lg:h-[230px] lg:flex-none [@media(max-height:559px)]:hidden">
        <OpeningLine />
      </div>
      <div className="flex shrink-0 flex-col gap-2.5 px-2 pt-3 lg:px-1 lg:pt-5">
        <h1 className="m-0 font-heading text-[54px] leading-[1.1] lg:text-[62px]">{strings.opening.heading}</h1>
        <p className="m-0 text-[17px] leading-normal">{strings.opening.intro}</p>
        <p className="m-0 text-sm leading-normal text-ink-soft lg:text-line">{strings.opening.location}</p>
      </div>
    </div>
  );
}
