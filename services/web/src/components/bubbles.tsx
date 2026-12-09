import { cn } from "@/lib/utils";

/** One message: the rider's on the leading side in ink, the assistant's on white. */
export function Bubble({ kind, text }: { kind: "me" | "bot" | "error"; text: string }) {
  return (
    <div
      data-kind={kind}
      className={cn(
        "max-w-[19.5rem] rounded-[1.125rem] px-3.5 py-2.5",
        kind === "me" && "self-end rounded-se-sm bg-ink text-white",
        kind === "bot" && "self-start rounded-ss-sm border bg-white",
        kind === "error" && "self-start rounded-ss-sm border border-schedule bg-white text-schedule",
      )}
    >
      {text}
    </div>
  );
}
