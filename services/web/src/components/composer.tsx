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
  initial = "",
  onSend,
  inputRef,
}: {
  placeholder: string;
  disabled: boolean;
  initial?: string; // an example the rider tapped: written for them, not sent
  onSend: (text: string) => boolean | void; // false = not sent, keep the text
  inputRef?: Ref<HTMLInputElement>;
}) {
  const [text, setText] = useState(initial);
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        const message = text.trim();
        if (!message || disabled) return;
        if (onSend(message) !== false) setText("");
      }}
      className="mx-4 mt-2.5 mb-[max(1.125rem,env(safe-area-inset-bottom))] flex h-14 shrink-0 items-center gap-2 rounded-2xl border border-input bg-white ps-3 pe-1.5 text-ink shadow-[0_1px_2px_rgb(20_32_56/0.06)] transition-[border-color,box-shadow] focus-within:border-road focus-within:ring-3 focus-within:ring-road/15 lg:mx-6 lg:mb-6"
    >
      <label htmlFor="message" className="sr-only">
        {strings.composer.label}
      </label>
      <Input
        id="message"
        name="message"
        ref={inputRef}
        autoComplete="off"
        autoFocus={initial !== ""}
        maxLength={500}
        value={text}
        disabled={disabled}
        onChange={(event) => setText(event.target.value)}
        placeholder={placeholder}
        className="h-11 flex-1 border-0 bg-transparent px-1 text-base focus-visible:ring-0 disabled:bg-transparent md:text-base"
      />
      <Button
        type="submit"
        aria-label={strings.composer.send}
        disabled={disabled}
        className="size-11 rounded-xl"
      >
        {/* The arrow points the way Hebrew reads. */}
        <SendHorizontal className="size-5 -scale-x-100" aria-hidden="true" />
      </Button>
    </form>
  );
}
