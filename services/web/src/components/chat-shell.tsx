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
      <header className="relative z-10 flex h-[68px] shrink-0 items-center gap-2.5 px-5 lg:h-20 lg:px-7">
        <Logo />
        <span dir="ltr" className="font-heading text-2xl leading-none">
          Punto
        </span>
        {onFreshStart && (
          <button type="button" onClick={onFreshStart} className="ms-auto min-h-11 text-[15px] font-medium text-road lg:text-white">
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
        className={cn("relative flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-4 py-3 lg:px-6", opening && "-mt-[68px] pt-0 lg:-mt-20")}
      >
        {children}
      </main>
      {composer}
    </div>
  );
}
