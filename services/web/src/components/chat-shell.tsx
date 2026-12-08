import type { ReactNode } from "react";

import { Composer } from "@/components/composer";
import { Logo } from "@/components/logo";

/** The app is one column: header, the conversation, the place to write. */
export function ChatShell({ children }: { children: ReactNode }) {
  return (
    <div className="mx-auto flex h-dvh w-full flex-col bg-background sm:max-w-[30rem] sm:border-x">
      <header className="flex items-center gap-2.5 border-b bg-white px-5 py-4">
        <Logo />
        <span dir="ltr" className="font-heading text-[1.375rem] leading-none">
          Punto
        </span>
      </header>
      <main className="flex min-h-0 flex-1 flex-col overflow-y-auto p-5">{children}</main>
      <Composer placeholder="למשל: לעזריאלי עד 9" />
    </div>
  );
}
