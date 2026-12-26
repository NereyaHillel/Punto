import { cn } from "@/lib/utils";

/** A bus's number on its yellow plate, as on the bus. */
export function LinePlate({ line, className }: { line: string; className?: string }) {
  return (
    <span
      data-plate
      className={cn("inline-block rounded-md bg-plate px-2 text-center font-plate text-lg leading-7 whitespace-nowrap text-ink", className)}
    >
      {line}
    </span>
  );
}
