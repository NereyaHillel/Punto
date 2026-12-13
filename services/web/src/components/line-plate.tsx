import { cn } from "@/lib/utils";

/** A bus's number on its yellow plate, as on the bus. */
export function LinePlate({ line, className }: { line: string; className?: string }) {
  return (
    <span
      data-plate
      className={cn("inline-block rounded-[7px] bg-plate px-2 text-center font-heading text-xl leading-[1.875rem] whitespace-nowrap text-ink", className)}
    >
      {line}
    </span>
  );
}
