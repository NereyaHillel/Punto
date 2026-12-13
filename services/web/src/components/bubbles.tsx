import { strings } from "@/lib/strings";
import { cn } from "@/lib/utils";

/** One message: the rider's on the leading side in ink (road blue on the dark sidebar),
 * the assistant's on white. */
export function Bubble({ kind, text }: { kind: "me" | "bot" | "error"; text: string }) {
  return (
    <div
      data-kind={kind}
      className={cn(
        "max-w-[20rem] rounded-[20px] px-4 py-2.5 leading-normal",
        kind === "me" && "self-start rounded-ss-sm bg-ink text-white lg:bg-road",
        kind === "bot" && "self-end rounded-se-sm bg-white text-ink",
        kind === "error" && "self-end rounded-se-sm border-2 border-schedule bg-white text-schedule",
      )}
    >
      {text}
    </div>
  );
}

/** The assistant is working on an answer. */
export function Waiting() {
  return (
    <div role="status" aria-label={strings.loading} className="flex gap-1.5 self-end rounded-[20px] rounded-se-sm bg-white px-4 py-4">
      {[0, 1, 2].map((dot) => (
        <span key={dot} aria-hidden="true" className="size-2 animate-pulse rounded-full bg-passed" style={{ animationDelay: `${dot * 200}ms` }} />
      ))}
    </div>
  );
}
