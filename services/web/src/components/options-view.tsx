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
    <div className="flex w-full flex-col gap-3">
      {walk !== null && (
        <p className="m-0 flex items-center gap-2 text-[15px] text-ink-soft">
          {strings.options.walkLine(walk)}
        </p>
      )}
      <div className="flex items-center justify-between gap-2">
        <h2 className="m-0 font-heading text-xl leading-tight font-bold">{strings.options.count(options.length)}</h2>
        <div role="group" aria-label={strings.options.sortLabel} className="flex rounded-xl bg-muted p-[3px]">
          {sorts.map(([value, label]) => (
            <button
              key={value}
              type="button"
              aria-pressed={sort === value}
              disabled={busy || !active}
              onClick={() => onSort(value)}
              className={cn("h-10 rounded-[9px] px-3 text-sm font-medium text-ink-soft transition-colors hover:text-ink disabled:opacity-50", sort === value && "bg-white text-ink shadow-[0_1px_2px_rgb(20_32_56/0.12)]")}
            >
              {label}
            </button>
          ))}
        </div>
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
