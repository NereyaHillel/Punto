import { strings } from "@/lib/strings";
import { cn } from "@/lib/utils";

/** One message: the rider's in a bubble, the assistant's as plain text on the page, so its
 * answer and the cards under it read as one. */
export function Bubble({ kind, text }: { kind: "me" | "bot" | "error"; text: string }) {
  return (
    <div
      data-kind={kind}
      className={cn(
        "leading-normal text-pretty break-words",
        kind === "me" && "max-w-[20rem] self-start rounded-2xl rounded-ss-sm bg-ink px-4 py-2.5 text-white",
        kind === "bot" && "px-1 text-ink",
        kind === "error" && "rounded-xl bg-schedule-bg px-4 py-3 text-schedule",
      )}
    >
      {text}
    </div>
  );
}

/** The assistant is working on an answer. */
export function Waiting() {
  return (
    <div role="status" aria-label={strings.loading} className="flex gap-1.5 px-1 py-2">
      {[0, 1, 2].map((dot) => (
        <span key={dot} aria-hidden="true" className="size-2 motion-safe:animate-pulse rounded-full bg-passed" style={{ animationDelay: `${dot * 200}ms` }} />
      ))}
    </div>
  );
}
