// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Chat } from "@/components/chat";
import { ConfirmCard } from "@/components/confirm-card";
import type { Item } from "@/lib/chat-state";
import type { ConfirmData, Place, StopItem } from "@/lib/types";

// The real map needs a browser: this stand-in shows what it was given and can be
// told that a pin moved or a bus stop was tapped.
const NEAR_DESTINATION: StopItem = { code: 21002, name_he: "קניון עזריאלי", name_en: null, city_he: "תל אביב יפו", lat: 32.0746, lon: 34.7921 };
const NEAR_ORIGIN: StopItem = { code: 21001, name_he: "מרכז", name_en: null, city_he: "תל אביב יפו", lat: 32.0701, lon: 34.7901 };
vi.mock("@/components/place-map-loader", () => ({
  PlaceMap: (props: {
    origin: Place;
    destination: Place;
    onMove: (end: "origin" | "destination", lat: number, lon: number) => void;
    onStop: (stop: StopItem) => void;
  }) => (
    <div data-testid="map" data-origin={props.origin.name} data-destination={props.destination.name}>
      <button onClick={() => props.onMove("destination", 32.1, 34.9)}>move-destination</button>
      <button onClick={() => props.onStop(NEAR_DESTINATION)}>tap-stop-destination</button>
      <button onClick={() => props.onStop(NEAR_ORIGIN)}>tap-stop-origin</button>
    </div>
  ),
}));

const here: Place = { name: "המיקום שלי", lat: 32.07, lon: 34.79 };
const data: ConfirmData = {
  confirmation: "m1",
  origin: [here],
  destination: [{ name: "קניון עזריאלי, תל אביב", lat: 32.074, lon: 34.792 }],
};
const item = (status: "open" | "confirmed" | "old" = "open"): Extract<Item, { kind: "confirm" }> => ({
  id: 1,
  kind: "confirm",
  data,
  status,
});

beforeEach(() => vi.stubGlobal("fetch", vi.fn()));
afterEach(cleanup);

describe("ConfirmCard", () => {
  it("shows one name per end and no alternatives", () => {
    render(<ConfirmCard item={item()} onConfirm={vi.fn()} onChange={vi.fn()} />);
    expect(screen.getByText("המיקום שלי")).toBeTruthy();
    expect(screen.getByText("קניון עזריאלי, תל אביב")).toBeTruthy();
    expect(screen.queryByLabelText("מקומות אחרים")).toBeNull();
  });

  it("tapping a stop sets the nearer end with its code, and Confirm sends it", () => {
    const onConfirm = vi.fn();
    render(<ConfirmCard item={item()} onConfirm={onConfirm} onChange={vi.fn()} />);
    fireEvent.click(screen.getByText("tap-stop-destination"));
    expect(screen.getByTestId("map").dataset.destination).toBe("קניון עזריאלי");
    expect(screen.getByTestId("map").dataset.origin).toBe("המיקום שלי");
    fireEvent.click(screen.getByText("tap-stop-origin"));
    expect(screen.getByTestId("map").dataset.origin).toBe("מרכז");
    fireEvent.click(screen.getByRole("button", { name: "אישור" }));
    expect(onConfirm).toHaveBeenCalledWith({
      origin: { name: "מרכז", lat: 32.0701, lon: 34.7901, stop_code: 21001 },
      destination: { name: "קניון עזריאלי", lat: 32.0746, lon: 34.7921, stop_code: 21002 },
    });
  });

  it("dragging a pin clears the stop code", () => {
    const onConfirm = vi.fn();
    render(<ConfirmCard item={item()} onConfirm={onConfirm} onChange={vi.fn()} />);
    fireEvent.click(screen.getByText("tap-stop-destination"));
    fireEvent.click(screen.getByText("move-destination"));
    fireEvent.click(screen.getByRole("button", { name: "אישור" }));
    expect(onConfirm.mock.calls[0][0].destination).toEqual({ name: "על המפה", lat: 32.1, lon: 34.9 });
  });

  it("a moved pin is named after the map", () => {
    const onConfirm = vi.fn();
    render(<ConfirmCard item={item()} onConfirm={onConfirm} onChange={vi.fn()} />);
    fireEvent.click(screen.getByText("move-destination"));
    expect(screen.getByTestId("map").dataset.destination).toBe("על המפה");
    fireEvent.click(screen.getByRole("button", { name: "אישור" }));
    expect(onConfirm).toHaveBeenCalledWith({
      origin: here,
      destination: { name: "על המפה", lat: 32.1, lon: 34.9 },
    });
  });

  it("confirms with the places shown", () => {
    const onConfirm = vi.fn();
    render(<ConfirmCard item={item()} onConfirm={onConfirm} onChange={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "אישור" }));
    expect(onConfirm).toHaveBeenCalledOnce();
    expect(onConfirm).toHaveBeenCalledWith({ origin: here, destination: data.destination[0] });
  });

  it("change hands over to the writing", () => {
    const onChange = vi.fn();
    render(<ConfirmCard item={item()} onConfirm={vi.fn()} onChange={onChange} />);
    fireEvent.click(screen.getByRole("button", { name: "שינוי" }));
    expect(onChange).toHaveBeenCalledOnce();
  });

  it.each(["old", "confirmed"] as const)("a %s map has no buttons", (status) => {
    render(<ConfirmCard item={item(status)} onConfirm={vi.fn()} onChange={vi.fn()} />);
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByTestId("map")).toBeNull();
    // Once confirmed the places are in the strip above the conversation.
    expect(screen.getByText(status === "old" ? "המיקום שלי" : "אושר")).toBeTruthy();
  });
});

describe("confirming in the chat", () => {
  const frames = (...events: [string, object][]) =>
    events.map(([name, body]) => `event: ${name}\ndata: ${JSON.stringify(body)}\n\n`).join("");
  const sse = (text: string) => new Response(text, { headers: { "content-type": "text/event-stream" } });
  const map = (id: string) =>
    frames(
      ["conversation", { conversation_id: "c1" }],
      ["text", { text: "אלו המקומות? אשרו על המפה." }],
      ["confirm_places", { ...data, confirmation: id }],
      ["done", {}],
    );

  function chat(...responses: Response[]) {
    const fetch = vi.fn<typeof globalThis.fetch>(async () => responses.shift() ?? sse(frames(["done", {}])));
    vi.stubGlobal("fetch", fetch);
    Object.defineProperty(window, "isSecureContext", { value: false, configurable: true });
    return fetch;
  }
  const say = (text: string) => {
    fireEvent.change(screen.getByRole("textbox", { name: "הודעה" }), { target: { value: text } });
    fireEvent.submit(screen.getByRole("textbox", { name: "הודעה" }).closest("form")!);
  };

  it("sends the action with the map's id and the places, once", async () => {
    const fetch = chat(sse(map("m1")), sse(frames(["text", { text: "מצאתי" }], ["done", {}])));
    render(<Chat />);
    say("לעזריאלי עכשיו");
    const confirm = await screen.findByRole("button", { name: "אישור" });
    fireEvent.click(confirm);
    fireEvent.click(confirm);
    await screen.findByText("מצאתי");
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(JSON.parse(fetch.mock.calls[1][1]!.body as string)).toEqual({
      conversation_id: "c1",
      action: {
        type: "confirm_places",
        confirmation: "m1",
        origin: here,
        destination: data.destination[0],
      },
    });
    expect(screen.queryByRole("button", { name: "אישור" })).toBeNull();
  });

  it("only the newest map can be confirmed", async () => {
    chat(sse(map("m1")), sse(map("m2")));
    render(<Chat />);
    say("לעזריאלי");
    await screen.findByRole("button", { name: "אישור" });
    await waitFor(() => expect((screen.getByRole("textbox") as HTMLInputElement).disabled).toBe(false));
    say("בעצם לדיזנגוף");
    await waitFor(() => expect(screen.getAllByTestId("map")).toHaveLength(1));
    expect(screen.getAllByRole("button", { name: "אישור" })).toHaveLength(1);
  });

  it("a confirmed map is one line, and its places stay in view above", async () => {
    chat(sse(map("m1")));
    render(<Chat />);
    say("לעזריאלי");
    fireEvent.click(await screen.findByRole("button", { name: "אישור" }));
    await screen.findByText("אושר");
    const strip = within(screen.getByRole("group", { name: "מוצא, יעד" }));
    expect(strip.getByText("המיקום שלי")).toBeTruthy();
    expect(strip.getByText("קניון עזריאלי, תל אביב")).toBeTruthy();
    await waitFor(() => expect((screen.getByRole("textbox", { name: "הודעה" }) as HTMLInputElement).disabled).toBe(false));
    fireEvent.click(strip.getByRole("button", { name: "שינוי" }));
    expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "הודעה" }));
  });

  it("change puts the cursor in the message box", async () => {
    chat(sse(map("m1")));
    render(<Chat />);
    say("לעזריאלי");
    fireEvent.click(await screen.findByRole("button", { name: "שינוי" }));
    expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "הודעה" }));
  });
});
