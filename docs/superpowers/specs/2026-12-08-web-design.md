# The web app (design for steps 11-13)

> The look described here is replaced by the [redesign](2026-12-13-redesign-design.md) (2026-12-13). The behaviour still holds where that design does not change it.

Workflow steps 11 (shell), 12 (chat flow) and 13 (tracking + Playwright). Spec: [§2](../../spec.md#2-the-solution), [§3](../../spec.md#3-user-flow), §4 (`web`). **Screens (approved mockup):** [Punto mockup](https://claude.ai/artifact/CKnDesD8bUbURVMfvYxtpG).

## Intent

A rider opens Punto, says where and when in a chat, confirms the places on a map inside that chat, compares options and asks about them, and then follows the chosen bus: on a map, or as a list of stops that shows at a glance where the bus is.

## Decisions (user, 2026-12-08)

- **The app's own words are Hebrew only**, right to left. The assistant still answers in the language the rider writes in.
- **Chat first.** The rider sees the chat alone; maps appear inside it and on the trip screen.
- The trip screen switches between **map** and **stop list**; the list shows the bus as a dot on a line through the stops.
- The look follows the approved mockup, with a better logo than its first mark.

## Approaches (layout)

- **Chat beside map** (the spec until now): both always visible, cramped on a phone.
- **Chat first, maps where needed (picked by the user).**

## Goals

- The mockup's five screens, working on a phone (390 px) and on a desktop.
- The browser calls only `web`'s `/api/v1/*`.
- Confidence is never shown by colour alone.

## Non-goals

English interface; accounts; offline use; exact walking routes; the plain search form for when the model is down (step 15).

## Anti-goals

- Bus rules or arithmetic in `web`: it renders what `transit` and `assistant` say.
- A timetable time or an estimated position looking like a live one.

## Look

| Token | Value | Use |
|---|---|---|
| ink | `#142038` | text, selected states |
| ground | `#F2F4F7` | page |
| road | `#1B4FD1` | actions, the route ahead |
| plate | `#FFC928` | line-number plates, the boarding stop |
| passed | `#9AA5B5` | route behind the bus |
| green / orange / red | `#0F7040` `#9A5300` `#A8261C` | confidence, **always with a shape (full, half, dashed circle) and a word** |

Type: **IBM Plex Sans Hebrew** for text, **Secular One** for line numbers, minutes and headings, self-hosted at build time. One piece of motion: a soft pulse on the bus, off for reduced motion. The route line with the bus on it is the one bold element; everything else stays quiet.

**Logo (user's pick, "the point"):** a stop-sign plate (rounded square, plate yellow) holding a *P* in ink whose bowl is a point with a yellow centre ("punto" is a point), beside the word *Punto*. Also the browser-tab icon. In a 48-unit square: plate `rx=13`; stem a rect at x=11 y=9, 8×31, `rx=4`; bowl a circle (26, 20) r=12; centre a yellow circle r=4.5.

## Screens

1. **Opening:** "לאן נוסעים?", three example requests that send on tap, the input, and one line about location. Location is asked for on the first send (browsers allow it only on HTTPS or `localhost`).
2. **Confirm (in the chat):** the assistant's `confirm_places` renders as a card: a map with origin (א) and destination (ב), other candidates as small dots to tap, draggable pins, **אישור** (sends the `confirm_places` action with the `confirmation` id and final points) and **שינוי** (focuses the input).
3. **Options (in the chat):** up to 5 cards from the `options` event, the first open. A closed card: line plate, leave and arrive times, minutes. The open card adds reliability at the boarding stop (bar, "בזמן ב-N%", typical delay) and **התחלה**. A sort switch (הכי מהר / פחות הליכה) sends `set_sort`. Questions go in the same input, with the open card as `selected`.
4. *(For trips with changes, see the [trip screen design](2026-12-09-trip-screen-design.md): one continuous line.)* **Trip, stops:** header with the line, destination, minutes and a תחנות / מפה switch; the stops from `tracking` on one vertical line, grey behind the bus and blue ahead; the bus dot between the last passed stop and the next one; boarding and alighting stops marked. Estimated (no GPS): a dashed dot labelled "משוער לפי לוח הזמנים".
5. **Trip, map:** the line from `shape` (fetched once), passed and ahead in the same colours, stops, the bus, and a card with the next stop. Real OpenStreetMap tiles with their attribution.

Desktop: the chat is one centred column; the trip screen shows list and map side by side. Back returns to the chat as it was.

## What each card shows

- Minutes and colour: `arrivals` for the boarding stop and line, the bus whose trip is the option's. Not among them → the option's own times, shown as timetable (red, "לוח זמנים"); in `passed` → "כבר עבר את התחנה".
- Reliability: `reliability` for the stop, line and boarding time; `calculating` → a skeleton and ask again after `retry_after_s`.
- Arrivals load for **every** card (the planner has just warmed those lines) and refresh every 30 s while the page is visible; reliability loads for the open card only, and also refreshes every 30 s. The open card's *התחלה* waits for step 13 (the trip screen).

## Step 11 (this step): the shell

- Next.js (App Router, TypeScript), Tailwind and shadcn/ui, `react-leaflet`, in `services/web/`, on port 3000, `<html lang="he" dir="rtl">`.
- The opening screen and the shell around it (header with logo, message area, input). Sending a message and rendering events is step 12.
- Route handlers, forwarding and nothing more:

| `web` | forwards to |
|---|---|
| `POST /api/v1/chat` | assistant `/v1/chat`, streaming the events through as they arrive |
| `GET /api/v1/stops` | transit `/v1/stops` |
| `GET /api/v1/reliability` | transit `/v1/reliability` |
| `GET /api/v1/arrivals?stop=&line=` | transit `/v1/stops/{stop}/arrivals?line=` |
| `GET /api/v1/tracking/{id}?service_date=` | transit `/v1/trips/{id}/tracking` |
| `GET /api/v1/shapes/{id}` | transit `/v1/trips/{id}/shape` |

- Only the listed query parameters are passed on; path values are validated. A service that is down or slow becomes problem+json `UNAVAILABLE`; the services' own problem answers pass through unchanged. Their addresses are server-side settings.
- `GET /health` for the deploy check.

**Done when:** route handler tests with the services mocked; `lint`, `typecheck` and `build` pass.

## Constraints

- CI builds with **Node 24**; this machine has 22.
- `web` has no coverage gate in CI today; tests run with `npm test`, added to the pipeline in this step.

## Spec changes

§2 and §4: chat first instead of chat beside map; the confirm map is inside the chat; *Follow* has a map and a stop list; Hebrew-only interface; the `/api/v1/shapes/{id}` route. Workflow steps 11-13 reworded to match.
