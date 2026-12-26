import { clock } from "@/components/journey-legs";
import { strings } from "@/lib/strings";
import { tripHeadline } from "@/lib/trip-headline";
import type { Journey, JourneyTracking } from "@/lib/types";

/** The top of the trip: back to the chat, where and when it ends, and what comes next. */
export function TripHeader({ journey, tracking, onBack }: { journey: Journey; tracking: JourneyTracking | null | undefined; onBack: () => void }) {
  const { title, time, detail } = tripHeadline(journey, tracking);
  const destination = journey.legs[journey.legs.length - 1].alight.name_he;
  const arriving = tracking && tracking.current_leg !== null;
  return (
    <header className="on-dark flex shrink-0 flex-col gap-2.5 bg-ink px-5 pt-2 pb-5 text-white lg:px-6 lg:pt-4 lg:pb-6">
      <div className="flex items-center justify-between gap-4 text-[15px]">
        <button type="button" onClick={onBack} className="-ms-2 flex min-h-11 shrink-0 items-center gap-1.5 rounded-lg px-2 hover:bg-white/10">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M9 6l6 6-6 6" />
          </svg>
          {strings.trip.back}
        </button>
        {arriving && (
          <span className="flex flex-wrap justify-end gap-x-2">
            {title !== destination && <span>{destination}</span>}
            <b className="font-semibold">{strings.trip.arrive(clock(tracking.arrive_at))}</b>
          </span>
        )}
      </div>
      <div className="flex items-end justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1.5">
          <h1 className="m-0 font-heading text-[30px] leading-[1.15] font-bold tracking-tight break-words lg:text-[34px]">{title}</h1>
          {detail && <span className="text-base leading-snug break-words text-white/85">{detail}</span>}
        </div>
        {time && <span className="shrink-0 text-[34px] leading-[1.1] font-bold tracking-tight tabular-nums lg:text-[38px]">{time}</span>}
      </div>
    </header>
  );
}
