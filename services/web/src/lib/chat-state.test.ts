import { describe, expect, it } from "vitest";

import { initial, lastDestination, reduce, shownPlaces, type State, type Update } from "@/lib/chat-state";
import type { ConfirmData, OptionsData, Place } from "@/lib/types";

const place = (name: string): Place => ({ name, lat: 32, lon: 34.8 });
const confirm = (id: string): ConfirmData => ({
  confirmation: id,
  origin: [place("המיקום שלי")],
  destination: [place("עזריאלי")],
});
const option = (id: string) => ({ id }) as unknown as OptionsData["options"][number];
const options = (...ids: string[]): OptionsData => ({
  options: ids.map(option),
  walk_direct: { walk_m: 3000, walk_min: 40 },
  walk_suggested: false,
  walk_line: 40,
  empty_reason: null,
  next_departure: null,
  sort: "fastest",
  time: "now",
  time_type: "depart_at",
});

const run = (...updates: Update[]): State => updates.reduce(reduce, initial);

describe("reduce", () => {
  it("starts empty and idle", () => {
    expect(initial).toMatchObject({ conversationId: null, items: [], busy: false });
  });

  it("shows what the rider sent and waits", () => {
    const state = run({ type: "sent", text: "לעזריאלי" });
    expect(state.busy).toBe(true);
    expect(state.items).toMatchObject([{ kind: "me", text: "לעזריאלי" }]);
  });

  it("a button sends nothing to show", () => {
    expect(run({ type: "sent" }).items).toEqual([]);
  });

  it("keeps the conversation id", () => {
    const state = run({
      type: "event",
      event: { event: "conversation", data: { conversation_id: "abc" } },
    });
    expect(state.conversationId).toBe("abc");
  });

  it("keeps the next destination until it is cleared, and a fresh start forgets it", () => {
    const next = (name: string | null): Update => ({ type: "event", event: { event: "next_destination", data: { name } } });
    expect(run(next("עזריאלי")).nextDestination).toBe("עזריאלי");
    expect(run(next("עזריאלי"), next(null)).nextDestination).toBeNull();
    expect(run(next("עזריאלי"), { type: "reset" }).nextDestination).toBeNull();
  });

  it("opens the named route in the newest list only", () => {
    const state = run(
      { type: "event", event: { event: "options", data: options("a", "b") } },
      { type: "event", event: { event: "options", data: options("a", "b") } },
      { type: "event", event: { event: "open_route", data: { option_id: "b" } } },
    );
    expect(state.items).toMatchObject([{ open: "a" }, { open: "b" }]);
  });

  it("adds the assistant's sentences and errors", () => {
    const state = run(
      { type: "event", event: { event: "text", data: { text: "שלום" } } },
      { type: "event", event: { event: "error", data: { code: "UNAVAILABLE", text: "תקלה" } } },
    );
    expect(state.items).toMatchObject([
      { kind: "bot", text: "שלום" },
      { kind: "error", text: "תקלה" },
    ]);
  });

  it("a new map makes the older one old", () => {
    const state = run(
      { type: "event", event: { event: "confirm_places", data: confirm("one") } },
      { type: "event", event: { event: "confirm_places", data: confirm("two") } },
    );
    expect(state.items).toMatchObject([
      { kind: "confirm", status: "old" },
      { kind: "confirm", status: "open" },
    ]);
  });

  it("confirming records the places chosen", () => {
    const first = run({ type: "event", event: { event: "confirm_places", data: confirm("one") } });
    const chosen = { origin: place("א"), destination: place("ב") };
    const state = reduce(first, { type: "confirmed", id: first.items[0].id, chosen });
    expect(state.items[0]).toMatchObject({ kind: "confirm", status: "confirmed", chosen });
  });

  it("lastDestination is the newest confirmed destination", () => {
    expect(lastDestination(initial)).toBeNull();
    const first = run(
      { type: "event", event: { event: "confirm_places", data: confirm("one") } },
      { type: "event", event: { event: "confirm_places", data: confirm("two") } },
    );
    const older = reduce(first, { type: "confirmed", id: first.items[0].id, chosen: { origin: place("א"), destination: { name: "ב", lat: 32.1, lon: 34.8 } } });
    const newer = reduce(older, { type: "confirmed", id: first.items[1].id, chosen: { origin: place("א"), destination: { name: "ג", lat: 32.2, lon: 34.9 } } });
    expect(lastDestination(older)).toEqual([32.1, 34.8]);
    expect(lastDestination(newer)).toEqual([32.2, 34.9]);
  });

  it("options open on the first option, and another can be opened", () => {
    const first = run({ type: "event", event: { event: "options", data: options("a", "b") } });
    expect(first.items[0]).toMatchObject({ kind: "options", open: "a" });
    const state = reduce(first, { type: "opened", id: first.items[0].id, journey: "b" });
    expect(state.items[0]).toMatchObject({ open: "b" });
  });

  it("no options leaves nothing open", () => {
    const state = run({ type: "event", event: { event: "options", data: options() } });
    expect(state.items[0]).toMatchObject({ kind: "options", open: "" });
  });

  it("done ends the wait", () => {
    const state = run({ type: "sent", text: "x" }, { type: "event", event: { event: "done", data: {} } });
    expect(state.busy).toBe(false);
  });

  it("a failed request says so and ends the wait", () => {
    const state = run({ type: "sent", text: "x" }, { type: "failed" });
    expect(state.busy).toBe(false);
    expect(state.items.at(-1)).toMatchObject({ kind: "error", text: "אין חיבור כרגע. נסו שוב." });
  });

  it("a confirmation answered with an error can be confirmed again, one that worked can't", () => {
    const asked: Update = { type: "event", event: { event: "confirm_places", data: confirm("m1") } };
    const chosen = { origin: place("א"), destination: place("ב") };
    const done: Update = { type: "event", event: { event: "done", data: {} } };
    const error: Update = { type: "event", event: { event: "error", data: { code: "UNAVAILABLE", text: "תקלה" } } };
    const failed = run(asked, { type: "confirmed", id: 1, chosen }, error, done);
    expect(failed.items).toMatchObject([{ kind: "confirm", status: "open" }, { kind: "error" }]);
    const later = run(asked, { type: "confirmed", id: 1, chosen }, done, error, done);
    expect(later.items[0]).toMatchObject({ status: "confirmed" });
  });

  it("gives every item its own id", () => {
    const state = run(
      { type: "sent", text: "a" },
      { type: "event", event: { event: "text", data: { text: "b" } } },
      { type: "failed" },
    );
    expect(new Set(state.items.map((item) => item.id)).size).toBe(3);
  });
});

describe("the walk suggestion", () => {
  it("becomes an item with its minutes, used once", () => {
    const state = run({ type: "event", event: { event: "walk_suggestion", data: { walk_min: 8 } } });
    expect(state.items[0]).toMatchObject({ kind: "walk", walk_min: 8, used: false });
    const used = reduce(state, { type: "walked", id: state.items[0].id });
    expect(used.items[0]).toMatchObject({ kind: "walk", used: true });
  });

  it("can be tapped again when its request failed, and not once it worked", () => {
    const tapped: Update[] = [
      { type: "event", event: { event: "walk_suggestion", data: { walk_min: 8 } } },
      { type: "walked", id: 1 },
    ];
    const done: Update = { type: "event", event: { event: "done", data: {} } };
    const error: Update = { type: "event", event: { event: "error", data: { code: "UNAVAILABLE", text: "תקלה" } } };
    expect(run(...tapped, error, done).items[0]).toMatchObject({ used: false });
    expect(run(...tapped, { type: "failed" }).items[0]).toMatchObject({ used: false });
    expect(run(...tapped, done, error, done).items[0]).toMatchObject({ used: true });
  });
});

describe("the places in view", () => {
  const asked = (id: string): Update => ({ type: "event", event: { event: "confirm_places", data: confirm(id) } });
  const done: Update = { type: "event", event: { event: "done", data: {} } };
  const [A, B, C, D] = ["א", "ב", "ג", "ד"].map(place);
  const first: Update[] = [asked("m1"), { type: "confirmed", id: 1, chosen: { origin: A, destination: B } }, done];

  it("none before a confirmation", () => expect(shownPlaces(initial)).toBeNull());
  it("the confirmed ones", () => expect(shownPlaces(run(...first))).toEqual({ origin: A, destination: B }));
  it("none while a newer map waits", () => expect(shownPlaces(run(...first, asked("m2")))).toBeNull());
  it("a confirmation that failed doesn't count", () =>
    expect(shownPlaces(run(first[0], first[1], { type: "failed" }))).toBeNull());
  it("after planning again only the destination is known", () =>
    expect(shownPlaces(run(...first, { type: "replanned" }))).toEqual({ origin: null, destination: B }));
  it("a new confirmation brings both back", () =>
    expect(
      shownPlaces(run(...first, { type: "replanned" }, asked("m2"), { type: "confirmed", id: 2, chosen: { origin: C, destination: D } })),
    ).toEqual({ origin: C, destination: D }));
  it("a fresh start clears them", () => expect(shownPlaces(run(...first, { type: "reset" }))).toBeNull());
});
