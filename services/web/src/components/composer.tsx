"use client";

import { SendHorizontal } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

/** Where the rider writes. Sending arrives with the chat flow (workflow step 12). */
export function Composer({ placeholder }: { placeholder: string }) {
  return (
    <form
      onSubmit={(event) => event.preventDefault()}
      className="flex items-center gap-2.5 border-t bg-white px-4 pt-3 pb-[max(1.125rem,env(safe-area-inset-bottom))]"
    >
      <label htmlFor="message" className="sr-only">
        הודעה
      </label>
      <Input
        id="message"
        name="message"
        autoComplete="off"
        maxLength={500}
        placeholder={placeholder}
        className="h-12 flex-1 rounded-full bg-[#f8f9fb] px-[1.125rem] text-base md:text-base"
      />
      <Button type="submit" aria-label="שליחה" className="size-12 rounded-full">
        {/* The arrow points the way Hebrew reads. */}
        <SendHorizontal className="size-5 -scale-x-100" aria-hidden="true" />
      </Button>
    </form>
  );
}
