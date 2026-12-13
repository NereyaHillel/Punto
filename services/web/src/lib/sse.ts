import type { ConfirmData, OptionsData } from "@/lib/types";

export type ServerEvent =
  | { event: "conversation"; data: { conversation_id: string } }
  | { event: "text"; data: { text: string } }
  | { event: "confirm_places"; data: ConfirmData }
  | { event: "options"; data: OptionsData }
  | { event: "walk_suggestion"; data: { walk_min: number } }
  | { event: "trip_started"; data: { option_id: string } }
  | { event: "open_route"; data: { option_id: string } }
  | { event: "next_destination"; data: { name: string | null } }
  | { event: "error"; data: { code: string; text: string } }
  | { event: "done"; data: Record<string, never> };

const KNOWN = new Set([
  "conversation",
  "text",
  "confirm_places",
  "options",
  "walk_suggestion",
  "trip_started",
  "open_route",
  "next_destination",
  "error",
  "done",
]);

function parseFrame(frame: string): ServerEvent | null {
  let name = "";
  const data: string[] = [];
  for (const line of frame.split("\n")) {
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  if (!KNOWN.has(name) || data.length === 0) return null;
  try {
    return { event: name, data: JSON.parse(data.join("\n")) } as ServerEvent;
  } catch {
    return null; // one bad frame must not end the conversation
  }
}

/** The events of a server-sent stream, as they arrive. Frames may be cut anywhere,
 * even inside a letter; unknown or broken frames are skipped. */
export async function* parseEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<ServerEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true }).replaceAll("\r\n", "\n");
      let end: number;
      while ((end = buffer.indexOf("\n\n")) !== -1) {
        const event = parseFrame(buffer.slice(0, end));
        buffer = buffer.slice(end + 2);
        if (event) yield event;
      }
    }
  } finally {
    reader.releaseLock();
  }
}
