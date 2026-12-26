import { OpeningLine } from "@/components/opening-line";
import { strings } from "@/lib/strings";

/** The first screen: where to, how the location is used, and examples to tap. An example is
 * only written in the message box, for the rider to change or send. */
export function Opening({ onExample }: { onExample?: (text: string) => void }) {
  return (
    <div className="flex flex-1 flex-col [@media(max-height:559px)]:pt-20">
      {/* What room the words leave; the box runs to the screen's edges, under the header. */}
      <div className="relative -mx-4 min-h-0 flex-1 overflow-hidden lg:-mx-6 [@media(max-height:559px)]:hidden">
        <OpeningLine />
      </div>
      <div className="flex shrink-0 flex-col gap-2 px-1 pt-4">
        <h1 className="m-0 font-heading text-[40px] leading-tight font-bold tracking-tight">{strings.opening.heading}</h1>
        <p className="m-0 text-[17px] leading-normal text-pretty">{strings.opening.intro}</p>
        <p className="m-0 text-sm leading-normal text-ink-soft">{strings.opening.location}</p>
      </div>
      <div role="group" aria-label={strings.opening.examplesLabel} className="flex shrink-0 flex-wrap gap-2 px-1 pt-4 pb-1">
        {strings.opening.examples.map((example) => (
          <button
            key={example}
            type="button"
            onClick={() => onExample?.(example)}
            className="min-h-11 rounded-xl border bg-white px-3.5 text-[15px] font-medium transition-colors hover:border-road hover:text-road"
          >
            {example}
          </button>
        ))}
      </div>
    </div>
  );
}
