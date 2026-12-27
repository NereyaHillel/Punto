// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { OptionsView } from "@/components/options-view";
import type { Item } from "@/lib/chat-state";
import type { Connection, Journey, JourneyCheck, Leg, OptionsData, Reason } from "@/lib/types";

const call = (code: number, name: string, time: string, index: number) => ({
  code, name_he: name, name_en: null, lat: 32, lon: 34.9,
  time: `2026-12-09T${time}:00+02:00`, scheduled_time: `2026-12-09T${time}:00+02:00`, stop_index: index,
});
const leg = (line: string, board: [number, string, string], alight: [number, string, string]): Leg => ({
  line: { short_name: line, line_ref: Number(line), agency_id: 3, headsign: "" },
  trip: { id: `T${line}`, service_date: "2026-12-09" },
  board: call(board[0], board[1], board[2], 0), alight: call(alight[0], alight[1], alight[2], 4),
  delay_min: null, gps_age_min: null, source: "timetable",
});
const change = (over: Partial<Connection> = {}): Connection => ({
  walk_m: 116, walk_min: 2, slack_min: 4, risk: "tight", basis: "history", fallback_min: 55, ...over,
});
const REASON: Reason = {
  kind: "change_risk", stop_code: 35537, stop_name_he: "בן גוריון/האלה", stop_name_en: null,
  line: "173", slack_min: 4, delay_min: 6, on_time_pct: null, gps_age_min: null,
};
const L173 = leg("173", [39781, "הגפן/סמטת הרימון", "12:35"], [35537, "בן גוריון/האלה", "12:45"]);
const L444 = leg("444", [35526, "בן גוריון/השקד", "12:51"], [40001, "שוהם מרכז", "12:54"]);
const L500 = leg("500", [40010, "צומת", "13:40"], [40001, "שוהם מרכז", "13:55"]);
const journey = (legs: Leg[], over: Partial<Journey> = {}): Journey => ({
  id: legs.map((g) => `${g.trip.id}@2026-12-09`).join("+"),
  legs,
  connections: legs.slice(1).map(() => change()),
  access_walk: { walk_m: 300, walk_min: 4 }, egress_walk: { walk_m: 130, walk_min: 2 },
  leave_at: "2026-12-09T12:31:00+02:00", arrive_at: "2026-12-09T12:56:00+02:00",
  total_min: 25, walk_m: 546, buses: legs.length, slower_than_walking: false,
  trust: "orange", trust_reason: REASON, ...over,
});
const TWO = journey([L173, L444]);
const ONE = journey([leg("85", [39781, "הגפן", "12:40"], [40001, "שוהם מרכז", "13:05"])], {
  trust: "green", trust_reason: null, connections: [],
});
const THREE = journey([L173, L444, L500], { trust: "red", trust_reason: { ...REASON, delay_min: 5, slack_min: 3 } });
const data = (options: Journey[], over: Partial<OptionsData> = {}): OptionsData => ({
  options, walk_direct: { walk_m: 2600, walk_min: 32 }, walk_suggested: false, walk_line: 32,
  empty_reason: null, next_departure: null, sort: "fastest", time: null, time_type: "depart_at", ...over,
});
const item = (options: Journey[], open = options[0]?.id ?? "", over: Partial<OptionsData> = {}) =>
  ({ id: 7, kind: "options", data: data(options, over), open }) as Extract<Item, { kind: "options" }>;

let checks: Record<string, JourneyCheck | null> = {};
const urls: string[] = [];
beforeEach(() => {
  checks = {};
  urls.length = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      urls.push(url);
      if (url === "/api/v1/journey-checks") {
        const ids = JSON.parse(String(init?.body)).legs.map((l: { trip_id: string }) => l.trip_id).join("+");
        const found = Object.entries(checks).find(([key]) => key === ids)?.[1];
        return found ? Response.json(found) : new Response("no", { status: 503 });
      }
      if (url.includes("/reliability"))
        return Response.json({ status: "ready", retry_after_s: null,
          selected: { on_time_pct: 78, median_delay_min: 2, p90_delay_min: 6, n_buses: 40 } });
      return new Response("no", { status: 404 });
    }),
  );
});
afterEach(cleanup);

const view = (it: Extract<Item, { kind: "options" }>, props: Partial<Parameters<typeof OptionsView>[0]> = {}) =>
  render(<OptionsView item={it} busy={false} onOpen={vi.fn()} onSort={vi.fn()} {...props} />);
const card = (n: number) => screen.getAllByRole("article")[n];

describe("journey cards", () => {
  it("closed cards show plates, walks and the badge in words and shape", () => {
    view(item([TWO, ONE, THREE], ONE.id));
    const two = within(card(0));
    expect(two.getByText("173")).toBeTruthy();
    expect(two.getByText("444")).toBeTruthy();
    // The bar's walks and waits, in words.
    expect(two.getByText("הליכה 4 דקות, קו 173, הליכה 2 דקות, המתנה 4 דקות, קו 444, הליכה 2 דקות")).toBeTruthy();
    expect(two.getByText("כדאי לשים לב")).toBeTruthy();
    expect(card(0).querySelector('[data-trust="orange"]')).toBeTruthy();
    expect(within(card(1)).getByText("אפשר לסמוך")).toBeTruthy();
    expect(card(1).querySelector('[data-trust="green"]')).toBeTruthy();
    expect(within(card(2)).getByText("לא כדאי לסמוך")).toBeTruthy();
    expect(card(2).querySelector('[data-trust="red"] path')).toBeTruthy(); // the triangle
    expect(within(card(2)).getByText("500")).toBeTruthy();
  });

  it("the reason line per kind, with stop names", () => {
    view(item([TWO, THREE]));
    expect(screen.getByText("חיבור צפוף בבן גוריון/האלה: קו 173 מאחר לפעמים 6 דק', יש לכם 4.")).toBeTruthy();
    expect(screen.getByText("כנראה תפספסו את ההחלפה בבן גוריון/האלה: קו 173 מאחר בדרך כלל 5 דק', יש לכם 3.")).toBeTruthy();
  });

  it("test_reason_without_delay", () => {
    view(item([journey([L173, L444], { trust_reason: { ...REASON, delay_min: null } })]));
    expect(screen.getByText("חיבור צפוף בבן גוריון/האלה: יש לכם 4 דק'.")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/null|undefined/);
  });

  it.each<[Reason, string]>([
    [{ ...REASON, kind: "line_reliability", line: "85", stop_name_he: "הגפן", on_time_pct: 55 }, "קו 85 בזמן ב-55% מהנסיעות בהגפן."],
    [{ ...REASON, kind: "first_bus_gps", gps_age_min: 18 }, "האוטובוס הראשון נראה לאחרונה לפני 18 דק'."],
    [{ ...REASON, kind: "first_bus_gps", gps_age_min: null }, "האוטובוס הראשון עוד לא נראה בדרך."],
    [{ ...REASON, kind: "line_varies", line: "85", stop_name_he: "הגפן" }, "זמני ההגעה של קו 85 בתחנה הגפן משתנים מנסיעה לנסיעה."],
    [{ ...REASON, kind: "bus_far", gps_age_min: 14 }, "האוטובוס הראשון עוד רחוק. הזמן יהיה מדויק יותר כשיתקרב."],
    [{ ...REASON, kind: "first_bus_missing" }, "האוטובוס הראשון היה אמור כבר לנסוע, אבל הוא לא נראה."],
    [{ ...REASON, kind: "live_unavailable" }, "נתוני זמן אמת לא זמינים כרגע."],
    [{ ...REASON, kind: "no_history", line: "444", stop_name_he: "בן גוריון/השקד" }, "אין עדיין נתונים לקו 444 בבן גוריון/השקד."],
  ])("reason %#", (reason, text) => {
    view(item([journey([L173, L444], { trust_reason: reason })]));
    expect(screen.getByText(text)).toBeTruthy();
  });

  it("the fallback only for risky changes", () => {
    const safe = journey([L173, L444], { id: "safe", connections: [change({ risk: "safe" })] });
    view(item([TWO, safe]));
    expect(within(card(0)).getByText("אם תפספסו: ה-444 הבא בעוד 55 דק'.")).toBeTruthy();
    expect(within(card(1)).queryByText(/אם תפספסו/)).toBeNull();
  });

  it("the check's trust replaces the plan's", async () => {
    checks["T173+T444"] = { legs: [], connections: [change()], trust: "green", trust_reason: null, catchable: true };
    view(item([TWO]));
    await waitFor(() => expect(within(card(0)).getByText("אפשר לסמוך")).toBeTruthy());
    expect(within(card(0)).queryByText(/חיבור צפוף/)).toBeNull();
  });

  it("test_not_catchable_card", async () => {
    const gone = { minutes: null, eta: "2026-12-09T12:35:00+02:00", delay_min: -3, gps_age_min: 1, source: "live" as const, passed: "yes" as const };
    const reason: Reason = { ...REASON, kind: "first_bus_gps", gps_age_min: null };
    checks["T85"] = { legs: [gone], connections: [], trust: "orange", trust_reason: reason, catchable: false };
    view(item([ONE]));
    await waitFor(() => expect(within(card(0)).getByText("האוטובוס כבר עבר")).toBeTruthy());
    // Nothing that contradicts it, and no "if you miss it" for a change that isn't the problem.
    expect(within(card(0)).queryByText("האוטובוס הראשון עוד לא נראה בדרך.")).toBeNull();
    expect(within(card(0)).queryByText(/אם תפספסו/)).toBeNull();
  });

  it("a change broken by a late bus never shows a negative number", async () => {
    const late = { minutes: 9, eta: "2026-12-09T12:44:00+02:00", delay_min: 9, gps_age_min: 2, source: "live" as const, passed: "no" as const };
    const reason: Reason = { ...REASON, slack_min: -3, delay_min: 4 }; // what transit sends
    checks["T173+T444"] = { legs: [late, late], connections: [change({ slack_min: -3, risk: "likely_miss" })], trust: "red", trust_reason: reason, catchable: false };
    view(item([TWO], TWO.id));
    await waitFor(() => expect(within(card(0)).getByText("ההחלפה בבן גוריון/האלה כבר לא תצליח: קו 173 מאחר.")).toBeTruthy());
    expect(within(card(0)).getByText("אם תפספסו: ה-444 הבא בעוד 55 דק'.")).toBeTruthy();
    expect(card(0).textContent).not.toMatch(/-3/);
  });

  it("a change broken by a late bus says so", async () => {
    const late = { minutes: 9, eta: "2026-12-09T12:44:00+02:00", delay_min: 9, gps_age_min: 2, source: "live" as const, passed: "no" as const };
    checks["T173+T444"] = { legs: [late, late], connections: [change({ slack_min: -5, risk: "likely_miss" })], trust: "red", trust_reason: null, catchable: false };
    view(item([TWO]));
    // The card's status, and the open card's line where the spare minutes would be.
    await waitFor(() => expect(within(card(0)).getAllByText("ההחלפה כבר לא תצליח")).toHaveLength(2));
  });

  it("the open card lists each leg with its mark, minutes and on-time %", async () => {
    const live = { minutes: 6, eta: "2026-12-09T12:35:00+02:00", delay_min: 2, gps_age_min: 3, source: "live" as const, passed: "no" as const };
    const later = { minutes: 22, eta: "2026-12-09T12:51:00+02:00", delay_min: null, gps_age_min: null, source: "timetable" as const, passed: "no" as const };
    checks["T173+T444"] = { legs: [live, later], connections: [change()], trust: "orange", trust_reason: REASON, catchable: true };
    view(item([TWO]));
    const open = within(card(0));
    await waitFor(() => expect(open.getByText("בעוד 6 דק'")).toBeTruthy());
    expect(open.getByText("בעוד 22 דק'")).toBeTruthy();
    expect(card(0).querySelector('[data-confidence="green"]')).toBeTruthy(); // live
    expect(card(0).querySelector('[data-confidence="red"]')).toBeTruthy(); // timetable
    expect(open.getByText("הגפן/סמטת הרימון")).toBeTruthy();
    expect(open.getByText("קו 173,")).toBeTruthy(); // for a screen reader: the plate is a drawing
    expect(open.getByText("הולכים 116 מ' (2 דק') לבן גוריון/השקד")).toBeTruthy();
    await waitFor(() => expect(open.getAllByText("בזמן ב-78% מהנסיעות")).toHaveLength(2));
  });

  it("three buses and a long line number keep whole plates", () => {
    const L480 = leg("480א", [35526, "בן גוריון/השקד", "12:51"], [40010, "צומת", "13:20"]);
    view(item([journey([L173, L480, L500], { connections: [change(), change()] })], ""));
    const buses = [...card(0).querySelectorAll('[data-part="bus"]')];
    expect(buses.map((b) => b.textContent)).toEqual(["173", "480א", "500"]);
    for (const bus of buses) expect(bus.className).toContain("min-w-fit");
  });

  it("the open card draws its route once: the bar is only for closed ones", () => {
    view(item([TWO, ONE], TWO.id));
    expect(card(0).querySelector("[data-part]")).toBeNull();
    expect([...card(0).querySelectorAll("[data-plate]")].map((p) => p.textContent)).toEqual(["173", "444"]);
    expect(card(1).querySelector('[data-part="bus"]')).toBeTruthy();
  });

  it("the open card keeps the change, and where to get off at the end", () => {
    view(item([TWO]));
    const open = within(card(0));
    expect(open.getByText("יורדים בבן גוריון/האלה (12:45)")).toBeTruthy();
    expect(open.getByText("4 דק' לפני האוטובוס הבא")).toBeTruthy();
    expect(open.getByText("יורדים בשוהם מרכז (12:54)")).toBeTruthy();
    expect(open.getByText("הולכים 2 דק' ליעד · מגיעים 12:56")).toBeTruthy();
  });

  it("says how many options there are", () => {
    const { unmount } = view(item([TWO, ONE, THREE]));
    expect(screen.getByRole("heading", { name: "3 אפשרויות" })).toBeTruthy();
    unmount();
    view(item([ONE]));
    expect(screen.getByRole("heading", { name: "אפשרות אחת" })).toBeTruthy();
  });

  it("the walking line shows when walk_line is set", () => {
    const { unmount } = view(item([TWO]));
    expect(screen.getByText("או ללכת ברגל: 32 דק'")).toBeTruthy();
    unmount();
    view(item([TWO], TWO.id, { walk_line: null }));
    expect(screen.queryByText(/או ללכת ברגל/)).toBeNull();
  });

  it("opening another card reports its id", () => {
    const onOpen = vi.fn();
    view(item([TWO, ONE]), { onOpen });
    fireEvent.click(within(card(1)).getAllByRole("button")[0]);
    expect(onOpen).toHaveBeenCalledWith(ONE.id);
  });

  it("no request goes anywhere but /api/v1/*", async () => {
    view(item([TWO, ONE]));
    await waitFor(() => expect(urls.length).toBeGreaterThan(0));
    expect(urls.every((u) => u.startsWith("/api/v1/"))).toBe(true);
  });

  it("empty results render nothing", () => {
    const { container } = view(item([], "", { walk_line: null }));
    expect(container.textContent).toBe("");
  });
});
