import { strings } from "@/lib/strings";
import type { Place } from "@/lib/types";

const t = strings.confirm;

/** Where from and where to, in view while the rider chooses. No start: it isn't known
 * (chat-state's shownPlaces). */
export function PlacesStrip({ places, onChange }: { places: { origin: Place | null; destination: Place }; onChange: () => void }) {
  const { origin, destination } = places;
  return (
    <div role="group" aria-label={`${t.origin}, ${t.destination}`} className="on-dark mx-4 mb-1 flex items-center gap-2.5 rounded-2xl border-2 border-ink bg-ink px-4 py-0.5 font-semibold text-white lg:mx-6 lg:border-road-later">
      {origin && <span className="min-w-0 break-words">{origin.name}</span>}
      <svg aria-hidden="true" width="46" height="14" viewBox="0 0 46 14" className="shrink-0">
        <path d="M9 7H37" stroke="var(--color-road-later)" strokeWidth="4" />
        <circle cx="39" cy="7" r="5" fill="#fff" />
        <circle cx="7" cy="7" r="5" fill="var(--color-ink)" stroke="#fff" strokeWidth="3" />
      </svg>
      <span className="min-w-0 break-words">{destination.name}</span>
      <button type="button" onClick={onChange} className="ms-auto min-h-11 shrink-0 ps-2 text-sm font-normal underline">
        {t.change}
      </button>
    </div>
  );
}
