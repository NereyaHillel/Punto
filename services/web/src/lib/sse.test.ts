import { describe, expect, it } from "vitest";

import { parseEvents, type ServerEvent } from "@/lib/sse";

const encoder = new TextEncoder();

function streamOf(chunks: Uint8Array[]): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(chunk);
      controller.close();
    },
  });
}

async function read(chunks: Uint8Array[]): Promise<ServerEvent[]> {
  const events: ServerEvent[] = [];
  for await (const event of parseEvents(streamOf(chunks))) events.push(event);
  return events;
}

const FRAME =
  'event: conversation\ndata: {"conversation_id":"abc"}\n\n' +
  'event: text\ndata: {"text":"אלו המקומות? אשרו על המפה."}\n\n' +
  "event: done\ndata: {}\n\n";
const EXPECTED: ServerEvent[] = [
  { event: "conversation", data: { conversation_id: "abc" } },
  { event: "text", data: { text: "אלו המקומות? אשרו על המפה." } },
  { event: "done", data: {} },
];

describe("parseEvents", () => {
  it("reads the walk suggestion", async () => {
    const got = await read([encoder.encode('event: walk_suggestion\ndata: {"walk_min": 8}\n\n')]);
    expect(got).toEqual([{ event: "walk_suggestion", data: { walk_min: 8 } }]);
  });

  it("reads whole frames", async () => {
    expect(await read([encoder.encode(FRAME)])).toEqual(EXPECTED);
  });

  it("reads the same events however the bytes are cut, even inside a Hebrew letter", async () => {
    const bytes = encoder.encode(FRAME);
    for (let cut = 1; cut < bytes.length; cut++) {
      expect(await read([bytes.slice(0, cut), bytes.slice(cut)])).toEqual(EXPECTED);
    }
    expect(await read([...bytes].map((byte) => Uint8Array.of(byte)))).toEqual(EXPECTED);
  });

  it("reads CRLF line ends", async () => {
    expect(await read([encoder.encode(FRAME.replaceAll("\n", "\r\n"))])).toEqual(EXPECTED);
  });

  it("skips comments, unknown events and frames that are not JSON, and carries on", async () => {
    const text =
      ": keep-alive\n\n" +
      'event: surprise\ndata: {"x":1}\n\n' +
      "event: text\ndata: {oops\n\n" +
      'event: text\ndata: {"text":"hi"}\n\n';
    expect(await read([encoder.encode(text)])).toEqual([
      { event: "text", data: { text: "hi" } },
    ]);
  });

  it("joins a frame's data lines", async () => {
    const text = 'event: text\ndata: {"text":\ndata: "two lines"}\n\n';
    expect(await read([encoder.encode(text)])).toEqual([
      { event: "text", data: { text: "two lines" } },
    ]);
  });

  it("ignores a frame the stream ends in the middle of", async () => {
    expect(await read([encoder.encode('event: text\ndata: {"text":"cut')])).toEqual([]);
  });
});
