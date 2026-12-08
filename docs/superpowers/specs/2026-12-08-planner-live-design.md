# Fix: the planner uses live bus delays (design)

A fix between steps 10 and 11. Spec: [§4](../../spec.md#4-service-architecture) (planner), §10 ("degrade, don't fail"). Reuses step 5's live matching ([live-buses design](2026-12-07-live-buses-design.md)).

## Intent

Punto's point is whether the bus will really come, yet the planner reads only the timetable: on 2026-12-08 it offered line 65 leaving in minutes while that bus was 13 minutes early and gone. Options should reflect where the buses are, and agree with arrivals and tracking.

## Approaches

- **A. Drop departed buses only.** Early buses not yet at the stop would still show the wrong time.
- **B. Use each bus's delay (picked by the user):** departed buses replaced, early and late ones shown at their expected times.
- **C. Keep the list and add warnings.** Still offers a bus the rider can't catch.

## Goals

- No option whose bus has already left, by GPS or by its delay.
- Boarding, leaving and arrival times shifted by the delay; the option says it is live.
- A late bus still on its way is offered even after its timetable time.
- Planning waits **at most 3 s** for live data, and never fails because of it.

## Non-goals

Predicting how a delay changes; live data for `next_departure`; trips more than a short while ahead; changing arrivals, tracking or the colour rules.

## Anti-goals

- A slow or broken Stride making planning slow or failing.
- A timetable time presented as live.

## Design

1. **Plan from the timetable as now.** When the request is about now (some option boards within `plan_live_ahead_minutes`, 45), also search departures from `plan_late_lookback_minutes` (30) earlier, so a late bus can be found.
2. **Ask Stride about the lines of the options chosen** (at most `max_options`, 5), in parallel, waiting `plan_live_wait_s` (3 s) in total. A request still running when the time is up **carries on** and fills the cache for the next one.
3. **Apply** to every candidate of those lines whose bus is matched and believed (step 5's rules: recent GPS, on the route, delay within limits):
   - GPS beyond the boarding stop → **gone**: removed.
   - Else expected = timetable + delay at boarding and alighting. If expected boarding is already past → **gone**, except a bus still at its first stop, which is expected now.
4. **Choose again** from the adjusted candidates with the existing rules (catchable, not slower than walking, best per line, sort), so a removed bus is replaced by the line's next one and an early bus the rider can't reach drops out.

### Answer

Each option gains `delay_min` and `gps_age_min` (**both null = timetable only**), and `board` gains `scheduled_time`. `time`, `leave_at`, `arrive_at` and `total_min` are the expected ones. Same in REST and `plan_trip`.

### Callers

The chat needs no change: its summary quotes `leave_at`, which is now the expected one. The web cards (step 12) can mark timetable-only options.

### Settings

`plan_live_wait_s` 3, `plan_live_ahead_minutes` 45, `plan_late_lookback_minutes` 30.

## Limits

- Stride takes 3-10 s for a line it hasn't been asked about, so **the first search can still come back timetable-only**; a repeat within a minute is live.
- Live data is ~12 min old (step 5), so a delay is as of then.
- Only the lines first chosen are checked: a line that live data would have promoted into the list from further down stays on timetable times.
- A chat or REST plan can take up to 3 s longer than before (spec §10 aims for a reply within 3 s).

## Tests (done when these pass)

An early bus that left is replaced by the next one; an early bus not yet there shows the earlier times; a late bus is offered after its timetable time; *arrive by* drops a bus too late to make it; at the first stop; stale GPS ignored; Stride down and Stride slow → timetable answer within the limit, and the slow request still fills the cache; no Stride call for tomorrow. Coverage stays at 100%. A real check records how long planning takes cold and warm.

## Measured (real data, Rothschild/Allenby → Azrieli, late evening)

| Search | Time | Live options |
|---|---|---|
| First (nothing cached) | 3.6 s | 0 of 5: Stride answered after the 3 s limit |
| 12 s later | 0.5 s | 2 of 5 |
| Again | 0.1 s | 2 of 5 |

Each live option's boarding time equalled `/arrivals` for the same trip to the second. The positions were 2 minutes old that evening (12 earlier in the day). The other three lines had no believed bus: not started, or no GPS.

**Changed after the final review:** up to 3 more lines (`plan_live_late_lines`) are asked beyond the 5 chosen, for buses whose timetable time looks missed; "still at the first stop, so due now" applies only to a rider boarding there; a bus that left is excluded from `next_departure`, which never starts before the time asked for.
