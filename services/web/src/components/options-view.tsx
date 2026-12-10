"use client";

import { OptionCard } from "@/components/option-card";
import type { Item } from "@/lib/chat-state";
import { strings } from "@/lib/strings";
import type { Journey, Sort } from "@/lib/types";
import { cn } from "@/lib/utils";

type Props = {
  item: Extract<Item, { kind: "options" }>;
  busy: boolean;
  /** The newest list. Older ones stay on screen but are read-only and stop refreshing. */
  active?: boolean;
  onOpen: (journey: string) => void;
  onSort: (sort: Sort) => void;
  onStart?: (journey: Journey) => void;
};

const sorts: [Sort, string][] = [
  ["fastest", strings.options.fastest],
  ["least_walking", strings.options.leastWalking],
];

/** The options as cards: one open at a time, with the sort switch above. No options → nothing
 * (the assistant's own sentence explains). */
export function OptionsView({ item, busy, active = true, onOpen, onSort, onStart }: Props) {
  const { options, sort, walk_line: walk } = item.data;
  if (options.length === 0) return null;
  return (
    <div className="flex w-full flex-col gap-2">
      {walk !== null && (
        <p className="m-0 flex items-center gap-2 rounded-xl border border-dashed border-passed bg-white px-3 py-2 text-sm text-ink-soft">
          {strings.options.walkLine(walk)}
        </p>
      )}
      <div role="group" aria-label={strings.options.sortLabel} className="flex gap-1.5">
        {sorts.map(([value, label]) => (
          <button
            key={value}
            type="button"
            aria-pressed={sort === value}
            disabled={busy || !active}
            onClick={() => onSort(value)}
            className={cn(
              "rounded-full border px-3 py-1 text-sm disabled:opacity-50",
              sort === value && "bg-ink text-white",
            )}
          >
            {label}
          </button>
        ))}
      </div>
      {options.map((journey) => (
        <OptionCard
          key={journey.id}
          journey={journey}
          open={item.open === journey.id}
          active={active}
          onOpen={() => onOpen(journey.id)}
          onStart={active && onStart ? () => onStart(journey) : undefined}
        />
      ))}
    </div>
  );
}
