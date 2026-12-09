import { Button } from "@/components/ui/button";
import { strings } from "@/lib/strings";

/** The first screen: where to, and examples to tap. */
export function Opening({ onExample, disabled }: { onExample: (text: string) => void; disabled: boolean }) {
  return (
    // mt-auto keeps the opening near the input, and still lets a short screen scroll.
    <div className="mt-auto flex flex-col gap-5">
      <div className="flex flex-col gap-3">
        <h1 className="font-heading text-[2.5rem] leading-[1.1]">{strings.opening.heading}</h1>
        <p className="max-w-[19rem] text-[1.0625rem] text-ink-soft">{strings.opening.intro}</p>
      </div>
      <ul className="flex flex-col gap-2.5">
        {strings.opening.examples.map((example) => (
          <li key={example}>
            <Button
              type="button"
              variant="outline"
              disabled={disabled}
              onClick={() => onExample(example)}
              className="h-auto min-h-12 w-full justify-start border-[1.5px] bg-white px-4 text-start text-base font-normal whitespace-normal"
            >
              {example}
            </Button>
          </li>
        ))}
      </ul>
      <p className="text-sm text-ink-soft">{strings.opening.location}</p>
    </div>
  );
}
