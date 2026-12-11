import type { ReactNode, Ref } from "react";

import { Logo } from "@/components/logo";
import { strings } from "@/lib/strings";

/** The app is one column: header, the conversation, the place to write. */
export function ChatShell({
  children,
  composer,
  logRef,
  onFreshStart,
}: {
  children: ReactNode;
  composer: ReactNode;
  logRef?: Ref<HTMLDivElement>;
  onFreshStart?: () => void; // shown once the conversation has begun
}) {
  return (
    <div className="mx-auto flex h-dvh w-full flex-col bg-background sm:max-w-[30rem] sm:border-x">
      <header className="flex items-center gap-2.5 border-b bg-white px-5 py-4">
        <Logo />
        <span dir="ltr" className="font-heading text-[1.375rem] leading-none">
          Punto
        </span>
        {onFreshStart && (
          <button type="button" onClick={onFreshStart} className="ms-auto rounded-full border px-3 py-1 text-sm">
            {strings.freshStart}
          </button>
        )}
      </header>
      <main
        ref={logRef}
        role="log"
        aria-live="polite"
        aria-label="השיחה"
        className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-5"
      >
        {children}
      </main>
      {composer}
    </div>
  );
}
