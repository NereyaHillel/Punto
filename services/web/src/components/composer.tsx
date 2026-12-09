"use client";

import { SendHorizontal } from "lucide-react";
import { useState, type Ref } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { strings } from "@/lib/strings";

/** Where the rider writes. Disabled while a request is out. */
export function Composer({
  placeholder,
  disabled,
  onSend,
  inputRef,
}: {
  placeholder: string;
  disabled: boolean;
  onSend: (text: string) => boolean | void; // false = not sent, keep the text
  inputRef?: Ref<HTMLInputElement>;
}) {
  const [text, setText] = useState("");
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        const message = text.trim();
        if (!message || disabled) return;
        if (onSend(message) !== false) setText("");
      }}
      className="flex items-center gap-2.5 border-t bg-white px-4 pt-3 pb-[max(1.125rem,env(safe-area-inset-bottom))]"
    >
      <label htmlFor="message" className="sr-only">
        {strings.composer.label}
      </label>
      <Input
        id="message"
        name="message"
        ref={inputRef}
        autoComplete="off"
        maxLength={500}
        value={text}
        disabled={disabled}
        onChange={(event) => setText(event.target.value)}
        placeholder={placeholder}
        className="h-12 flex-1 rounded-full bg-[#f8f9fb] px-[1.125rem] text-base md:text-base"
      />
      <Button
        type="submit"
        aria-label={strings.composer.send}
        disabled={disabled}
        className="size-12 rounded-full"
      >
        {/* The arrow points the way Hebrew reads. */}
        <SendHorizontal className="size-5 -scale-x-100" aria-hidden="true" />
      </Button>
    </form>
  );
}
