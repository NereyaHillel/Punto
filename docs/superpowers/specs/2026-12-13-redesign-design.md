# The redesign: phone and PC (design)

Two PRs, both in `services/web` only: `feat/redesign`, then `feat/stage-map`. They start after `feat/walking-routes` merges (same map components).

Mockups, approved by the user on 2026-12-13: [Punto app redesign](https://claude.ai/artifact/Uc7MXgxT6RXWLx5xgFwj2Z). Source: [mockups/redesign/](mockups/redesign/), phone (`Main`, `Confirm`, `Options`, `Stops`, `Map`) and PC (`MainPC`, `ConfirmPC`, `OptionsPC`, `TripPC`). **Exact sizes, colours and spacing are the mockups'**; this document says how they behave with real data, and wins where the two differ. The look in the [web design](2026-12-08-web-design.md) and the [trip screen design](2026-12-09-trip-screen-design.md) is replaced; their behaviour stays unless changed here. There is no separate UI spec file (the user removed it).

## The 2026-12-26 polish (`feat/ui-polish`) replaces parts of this

The owner asked for a more professional look, free of the earlier rules. Where the text below differs, this wins:

- **Type:** IBM Plex Sans Hebrew for everything, with digits of equal width. The sign face (Secular One) is only for the plates and the name.
- **PC sidebar** is light, not dark. The dark header stays, for a trip being followed.
- **Chat:** the assistant's words are plain text on the page; only the rider's are in a bubble.
- **Open card:** one vertical line with the trip screen's rows (`trip-row.tsx`), and no bar above it: the bar is for closed cards. Closed cards show their trust without a coloured band.
- **The walk to the first stop** is the first row of the open card and of the trip screen, and is drawn on the trip's map, until the first bus has left that stop. The open card ends with the walk to the destination, as the trip screen does.
- **A new list of routes** shows from its top, not its end.
- **Opening:** three example requests. A tap writes one in the message box and sends nothing.
- **PC map:** the open card's route is drawn on it (`use-route-preview.ts`), as PR 2 below describes. Confirming the places on the big map is still not built.
- **Map colours** are quieter, so the route is the strongest thing on it (`map-style.ts`).

## Intent

The user wants Punto to look better, and to be a real PC app as well as a phone one. They didn't give a deeper reason. The idea behind the look: **the trip is one line**. It starts as a line with no destination, becomes a bar on each route card, and ends as the line the rider follows.

## What the user decided

- Keep the colour palette.
- Keep the flow: the chat is the first screen; choosing a route leads to two views, the route's stops and the map.
- PC: a sidebar with the chat and a map beside it, on every step. Two earlier PC versions were rejected: a centred phone-width column, and the chat stretched over the whole window.
- No yellow line plate on the opening screen (they removed it from the mockup).
- No `docs/ui-design.md`.

## Goals

- Every phone and PC screen looks like its mockup, with real data.
- From 1024 px wide: sidebar + map on every step. Below: the phone layout, in a centred column of at most 480 px.
- Everything that works today still works: 30 s refreshes, old option lists, missed bus, stale data, browser Back, the trip screen when the AI is down.

## Non-goals

- Changes to `transit`, `assistant`, the contracts or `/api/v1/*`.
- Saved conversations, accounts, a menu of past chats, a dark theme, an English interface.
- New map styling: Protomaps' light style stays. The mockups' maps are drawings.

## Anti-goals

- Anything on a real map that looks like a bus line but isn't one.
- Losing a fact the rider sees today because a mockup left it out.
- The browser working out times, trust or positions. It only draws what it is sent.
- Trust shown by colour alone.

## Approaches

**How to split the work** (the user was shown A, and said to go ahead)

| | **A. Look first, then the PC map (picked)** | B. One PR |
|---|---|---|
| For | Each PR is reviewable; the look ships without waiting for new map behaviour | One release |
| Against | For a while the PC map is plain and the confirm map sits in the sidebar | Very large, mixes restyling with new behaviour |

**How the PC map works** (builder's side; my call)

| | **A. One map that stays, with changing contents (picked)** | B. Mount today's two maps full size |
|---|---|---|
| For | The map never flashes or jumps between steps, which is the point of keeping it beside the chat | Less work |
| Against | The drawing code moves out of the two map components into hooks that take a map | A new map loads at each step and loses the rider's zoom |

## PR 1: the look

### Shared

- **Tokens** in `globals.css`: today's, plus `road-later` `#6F8FDC` and the three trust backgrounds (`#E7F4EC`, `#FFF4E5`, `#FBEAEA`), so no component has a raw hex. No other new colours.
- **Fonts** unchanged: Secular One for headings, plates and large times; IBM Plex Sans Hebrew for the rest.
- **On dark surfaces** (PC sidebar, trip header) the focus ring is white.
- Touch targets are at least 44 px. Text contrast is at least 4.5:1.
- One source for the 1024 px breakpoint. The page is rendered on the server, so the sidebar and phone layouts switch in CSS, with no flash on load. Maps mount in the browser only, once the width is known, so there is never a second, hidden map.

### Opening

- The drawn line is decoration (`aria-hidden`), never a map. On a short window, or with the keyboard open, the line shrinks or hides first; the heading, text and input always fit.
- PC: the line enters the sidebar from its map edge and ends at the open circle above the heading. **The mockup's bus lines across the map are not built:** on a real map they would look like real routes. The map is plain and centred on the middle of the country. It never asks for the location: that still happens with the first message.

### Chat

- Rider bubble: `ink` on the phone, `road` in the PC sidebar. The assistant's bubble is white. Errors are white with a red border and red text.
- **Confirm card**: as the mockup, with today's behaviour (drag a pin, tap a stop, disabled while busy, "old" when replaced). "לזה התכוונתם?" is the card's heading. Once confirmed, it shrinks to one line, "אושר".
- **Trip strip**: after a confirmation, the two places stay pinned under the header. "שינוי" puts the cursor in the message box, as the card's button does. The strip shows the last confirmed places, hides while a newer confirm card is open, and goes away on a fresh start. After "לתכנן מחדש מכאן" it shows the destination only: the assistant may have moved the start to the rider's GPS, and doesn't tell web.
- **Message box**: the hint shows before the first message only (today's rule; the options mockup shows one later, ignore it).
- **While waiting** for an answer: a pulsing assistant bubble, announced to screen readers.
- "Walk instead" line, "באוטובוס בכל זאת", and empty results: today's behaviour in the new card and button styles.

### Route card

- **Always shown:** leaving time, total minutes, arrival time, the trip bar, and the trust strip (shape, words, reason). The missed-change fallback shows on closed cards too when there is a risky change, as today.
- **Trip bar**, in travel order from right to left: walks as grey dots, buses as solid `road` with the plate on them, and waiting time as a thin grey line. Waiting is any time between leaving and arriving that is neither a walk (`access_walk`, a change's `walk_min`, `egress_walk`) nor a ride (`board.time` to `alight.time`); at a change it is the `slack_min`. (The mockup merges walking and waiting; they are different things.) Widths follow the minutes in the route's own times, with a minimum wide enough for each plate; a route with three buses must fit a 390 px screen. Widths come from the planned times and don't move with live data. The bar is `aria-hidden`, with a text alternative naming the lines in order.
- **Open card**, per bus: line and stop, time, how its minutes are known **with the minutes to the bus** ("בדרך · בעוד 4 דק'"), and the on-time percentage or its loading and no-data states. Between two buses: where to get off, the walk and the minutes to spare, as today. The mockup left out the minutes and the change; both stay, and spec §2 requires the minutes.
- States kept from today: bus gone, change broken, first load, older lists read-only, one card open at a time.
- PC: the same card in the sidebar.

### Trip

- **Header**, dark, the same for stops and map:

| State | Large text | Time | Second line |
|---|---|---|---|
| On a bus, a change ahead | עוד N תחנות | expected at the change stop | עד ההחלפה ב{תחנה} |
| On the last bus | עוד N תחנות | expected at the last stop | עד שיורדים ב{תחנה} |
| One stop left | עוד תחנה אחת | same | same |
| Waiting for a bus | קו {מספר} | expected at the boarding stop | עולים ב{תחנה} |
| No stop count | {תחנת הירידה} | expected there | יורדים כאן |
| The first bus already left | destination | none | none (the alert below says it) |
| Arrived | הגעתם | none | destination |
| Loading or no data | destination | planned arrival | none |

  Above it: back to the chat, the destination and the arrival time. Long stop names wrap; they are never cut.
- **Trust strip** under the header, with the live trust and reason. Hidden on arrival.
- **Stops**: one unbroken line through all buses. The plate marks where each bus is boarded; rows behind the bus are grey; a later bus uses `road-later`; walks are dots. Kept from today: expected and struck-through times, the change's walk, spare minutes and fallback, "משוער לפי לוח הזמנים", live GPS age, an estimated bus that looks different from a live one, and the bus shown only once the rider is on it. The words "אתם עליו", "אחר כך" and "ירדתם" stay in each bus's label for screen readers.
- **Map** (phone): fills the space under the header. The next-stop card goes away, replaced by the header.
- **Switch** "תחנות / מפה" at the bottom, phone only.
- **Missed bus or broken change**: today's alert and "לתכנן מחדש מכאן", as a card right under the trust strip, above both views. "פספסתי את האוטובוס" sits at the end of the stop list.
- **Freshness**: "מתעדכן כל 30 שניות · עודכן 12:40" and "אין עדכון מאז 12:40" keep their words, at the end of the list and on the phone map.

### PC layout in PR 1

Sidebar of about 440 px on the right, full height, scrolling inside itself. The rest is a plain map during the chat and today's trip map during a trip. The confirm map stays in its card.

PR 1 builds the page frame for good: one sidebar slot (the chat, or the trip over the hidden chat) and one map slot beside it, above both. PR 2 changes only what fills the map slot.

## PR 2: the map beside the chat (PC only)

One map fills the area beside the sidebar and stays mounted from the opening to the trip. It shows the first of these that applies:

1. **A trip is open:** the trip, as on the phone map.
2. **The newest map item in the chat is a confirm card:** its two pins and the tappable stops. While the card is open the pins can be dragged; once confirmed they are fixed. The card in the sidebar has no map.
3. **The newest map item is a list of routes:** the open card's route.
4. **Otherwise:** the plain map.

Details:

- **The places being confirmed** must be shared by the card and the map, and survive a resize across 1024 px. They move from the card's own state to the chat's state.
- **A route from a card** is drawn from what exists today: each bus's line (`/api/v1/shapes/{id}` cut to the rider's stops), the walks (`/api/v1/walk-paths`) including the one from the confirmed origin to the first stop and from the last stop to the destination, the boarding and getting-off stops, and a plate per bus. The first bus is `road`, later ones `road-later`. No bus is drawn: the rider isn't on one yet.
- **Where the walks at each end go:** from and to the places last confirmed. Sorting, "באוטובוס בכל זאת" and typed refinements keep them. After "plan again from here" the start isn't known to web (as for the strip), so the first walk isn't drawn and the route begins at the first stop. The assistant sends no new data for this.
- Lines already fetched are reused when the rider reopens a card. Until a line arrives, or if it fails, it is straight between the stops. A late answer for a card that is no longer open is ignored.
- Only the open route is drawn. The mockup's faint lines for the other routes are not built: up to 15 extra requests for little help.
- The map frames its contents when the step or the open card changes, not on a refresh, so the rider's own zoom is kept. Movement is instant under `prefers-reduced-motion`.
- If the browser can't draw maps, the area says so and the sidebar still does everything, including confirming.
- Phone maps use the same drawing hooks with their own map.

## Docs changed by these PRs

- [spec.md](../../spec.md) §2 (*Confirm*, *Follow*) and §4 (the web row): PR 1 describes the new look in a line; PR 2 says that from 1024 px the map is beside the chat.
- [workflow.md](../../workflow.md): a step 14b, "redesign", with the two PRs.
- `services/web/OVERVIEW.md` if it is in the repo by then.

## Tests

- **Vitest, PR 1:** every row of the trip header table; the trip bar's order and proportions, waits, the plate minimum and three buses; the strip's show and hide rules, and after a re-plan; the hint rule; minutes and change details in the open card; layout on each side of 1024 px. Existing behaviour tests stay; only those tied to removed markup (the next-stop card, "אתם עליו" as visible text) change.
- **Vitest, PR 2:** which contents the map shows for each case above; dragging a pin on the big map then confirming sends the new place; switching cards quickly draws the last one; a failed line is straight; no first walk after a re-plan; a refresh doesn't reframe; the confirmed places survive a resize.
- **Playwright:** today's five tests pass on the phone size with updated selectors. PR 1 adds a PC-sized run from chat to trip. PR 2 adds: confirm on the big map, switch cards, start, and the same map element stays throughout.
- **By hand:** screenshots against the mockups at 390, 768, 1024 and 1440 px wide, a 667 px high phone, a real trip with a change, and keyboard-only use.

## Left to the builder

Component and hook names, how the line and bar are drawn, how trip data reaches both the sidebar and the map, and the exact wording of screen-reader labels.
