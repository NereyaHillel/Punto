import { strings } from "@/lib/strings";
import type { Place } from "@/lib/types";

const t = strings.confirm;

/** Where from and where to, in view while the rider chooses. No start: it isn't known
 * (chat-state's shownPlaces). */
export function PlacesStrip({ places, onChange }: { places: { origin: Place | null; destination: Place }; onChange: () => void }) {
  const { origin, destination } = places;
  return (
    <div role="group" aria-label={`${t.origin}, ${t.destination}`} className="mx-4 mb-1 flex items-center gap-2.5 rounded-xl border bg-white px-4 py-0.5 text-[15px] font-semibold lg:mx-6">
      {origin && <span className="min-w-0 break-words">{origin.name}</span>}
      <svg aria-hidden="true" width="46" height="14" viewBox="0 0 46 14" className="shrink-0">
        <path d="M9 7H37" stroke="var(--color-road-later)" strokeWidth="4" />
        <circle cx="39" cy="7" r="5" fill="var(--color-ink)" />
        <circle cx="7" cy="7" r="5" fill="#fff" stroke="var(--color-ink)" strokeWidth="3" />
      </svg>
      <span className="min-w-0 break-words">{destination.name}</span>
      <button type="button" onClick={onChange} className="ms-auto -me-2 min-h-11 shrink-0 rounded-lg px-2 text-sm font-medium text-road hover:underline">
        {t.change}
      </button>
    </div>
  );
}
