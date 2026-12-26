import type { ReactNode, Ref } from "react";

import { Logo } from "@/components/logo";
import { strings } from "@/lib/strings";
import { cn } from "@/lib/utils";

/** The chat: header, the places once confirmed, the conversation, the place to write. */
export function ChatShell({
  children,
  composer,
  places,
  opening = false,
  logRef,
  onFreshStart,
}: {
  children: ReactNode;
  composer: ReactNode;
  places?: ReactNode;
  opening?: boolean; // nothing said yet: the drawing runs up behind the header
  logRef?: Ref<HTMLDivElement>;
  onFreshStart?: () => void; // shown once the conversation has begun
}) {
  return (
    <div className="relative flex min-h-0 flex-1 flex-col">
      <header className="relative z-10 flex h-[68px] shrink-0 items-center gap-2.5 px-5 lg:px-6">
        <Logo />
        <span dir="ltr" className="font-plate text-[22px] leading-none" translate="no">
          Punto
        </span>
        {onFreshStart && (
          <button type="button" onClick={onFreshStart} className="-me-3 ms-auto min-h-11 rounded-lg px-3 text-[15px] font-medium text-road hover:bg-muted">
            {strings.freshStart}
          </button>
        )}
      </header>
      {places}
      {/* `relative` keeps the cards' screen-reader text inside the scroll: without it, that
          text makes the whole page taller, and the message box scrolls away. */}
      <main
        ref={logRef}
        role="log"
        aria-live="polite"
        aria-label="השיחה"
        className={cn("relative flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto overscroll-contain px-4 py-3 lg:px-6", opening && "-mt-[68px] pt-0")}
      >
        {children}
      </main>
      {composer}
    </div>
  );
}
