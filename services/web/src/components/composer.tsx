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
      className="on-light mx-4 mt-2.5 mb-[max(1.125rem,env(safe-area-inset-bottom))] flex h-[60px] shrink-0 items-center gap-2 rounded-full border-2 border-ink bg-white ps-4 pe-[5px] text-ink focus-within:border-road lg:mx-6 lg:mb-6"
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
        className="h-11 flex-1 border-0 bg-transparent px-1 text-base focus-visible:ring-0 disabled:bg-transparent md:text-base"
      />
      <Button
        type="submit"
        aria-label={strings.composer.send}
        disabled={disabled}
        className="size-[46px] rounded-full"
      >
        {/* The arrow points the way Hebrew reads. */}
        <SendHorizontal className="size-5 -scale-x-100" aria-hidden="true" />
      </Button>
    </form>
  );
}
