# Live Planner Fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** trip options reflect live delays: departed buses are replaced and the others show expected times.

**Architecture:** `plan_trip` chooses from the timetable, asks Stride about the chosen lines with a total time budget, shifts or removes those lines' candidates, and chooses again with the same rules.

**Tech Stack:** as transit today. No new dependencies.

**Spec:** [docs/superpowers/specs/2026-12-08-planner-live-design.md](../specs/2026-12-08-planner-live-design.md)

## Global Constraints

- Commands run in `services/transit/`: `uv run pytest`. Lint from the root: `uv run --project services/transit ruff check . && uv run --project services/transit ruff format --check .`
- **No git commands**; no commit steps.
- Coverage **100%**. Tests never reach the real Stride.
- Only `stride.py` talks to Stride and owns its timeouts.
- Planning never fails or hangs because of Stride.
- Settings: `plan_live_wait_s` 3, `plan_live_ahead_minutes` 45, `plan_late_lookback_minutes` 30.
- `delay_min` and `gps_age_min` are both null for a timetable-only option.

## Review Focus

- A loop trip that calls at the boarding stop twice: the bus is "gone" only for the call it has passed (Task 2).
- A bus after midnight (yesterday's service date) is matched and shifted (Task 2).
- Two trips of one line matched at once: each gets its own delay (Task 2).
- The database connection is not held while waiting for Stride (Task 2).
- Shutdown while a slow Stride request is still running (Task 1).

---

### Task 1: Ask about several lines within a time budget

**Files:** Modify `src/transit/stride.py`; Test `tests/test_stride.py`

**Interfaces:**
- Produces: `async StrideClient.live_positions_within(line_refs: Iterable[int], seconds: float) -> dict[int, list[LivePosition]]`: only the lines that answered in time; never raises for Stride. Unfinished requests keep running and fill the cache; `drain()` and `aclose()` wait for them.

- [ ] **Step 1: Failing tests**
  - two lines answer → both in the result;
  - one line 503 → only the other;
  - one line slower than `seconds` → absent, returned in about `seconds`; after `drain()` a second call has it **without a new request**;
  - `aclose()` right after a timed-out call finishes cleanly;
  - no lines → `{}`.
- [ ] **Step 2:** Run `uv run pytest tests/test_stride.py -q`. Expected: FAIL (no such method).
- [ ] **Step 3:** Implement: a task per line, `asyncio.wait(..., timeout=seconds)`; keep a reference to unfinished tasks and consume their exceptions.
- [ ] **Step 4:** Run. Expected: PASS.

---

### Task 2: The planner uses the delays

**Files:**
- Modify: `src/transit/planner.py`, `trip_candidates.py` (`Candidate.live`), `answers.py`, `api.py`, `mcp_server.py`, `settings.py`, `contracts/openapi/transit.json`
- Test: `tests/test_planner_live.py` (new), `tests/conftest.py`, `tests/test_trip_plans_api.py`

**Interfaces:**
- Consumes: `live_positions_within` (Task 1); `match_rides`, `trip_stops`, `believed` (`live.py`).
- Produces:

```python
# trip_candidates.py
@dataclass(frozen=True)
class Live:
    delay_s: int
    gps_age_min: int
# Candidate gains: live: Live | None = None   (board_s / alight_s already shifted by delay_s)
# planner.py
async def plan_trip(engine, req, *, settings, now, stride: StrideClient | None = None) -> TripPlan
# answers.py
trip_plan(engine, settings, *, body, now, stride=None)
```

`OptionOut` gains `delay_min: int | None`, `gps_age_min: int | None`; `CallOut` (board and alight) gains `scheduled_time: datetime`.

Rules for a candidate whose bus is matched and believed, with `i` the boarding call (same stop code and timetable departure):
- `located.segment >= i` and not `at_terminal` → remove;
- else shift boarding and alighting by `delay_s`; if the new boarding time is before `now`: at the first stop, shift so that it is `now`; otherwise remove.

Live applies only when `now - lookback <= some candidate's boarding <= now + ahead`. For `depart_at` the search window then starts `plan_late_lookback_minutes` earlier. Lines asked: those of the first choice, then those of candidates whose boarding time has passed, at most `max_options` lines.

- [ ] **Step 1: Keep tests off the real Stride.** At the top of `tests/conftest.py`, set `STRIDE_URL` to `http://stride.invalid` before settings are read. In `planner_client`, replace `app.state.stride` with a stub whose `live_positions_within` returns `{}` (with `aclose`). Run `uv run pytest -q`: all pass.
- [ ] **Step 2: Failing tests** in `tests/test_planner_live.py` (planner feed; Stride mocked with respx, rows per `siri_routes__line_ref`; clock fixed per test)

Friday's loop L6a (line_ref 106): B1 09:00 → A2 09:20 → A1 09:40 → FAR 09:50. `A2` = (32.0441, 34.8), `FAR` = (32.0, 34.8074), `B1` = (31.9991, 34.8); a point at lat 32.0216 on the first leg is due 09:10.

| Test | Given | Assert |
|---|---|---|
| `test_departed_bus_is_replaced` | Monday 08:00; L2a (08:05 from B1) seen at lat 32.0216 at 07:58 | line 2's option is `L2b` (08:35), timetable-only; line 1 unchanged |
| `test_early_bus_shows_the_earlier_time` | Fri 09:08, origin A2 → FAR; seen at 32.0216 at 09:05 | board 09:15, `scheduled_time` 09:20, `delay_min` -5, `gps_age_min` 3, alight 09:45 |
| `test_late_bus_is_still_offered` | Fri 09:22; seen at 32.0216 at 09:15 | board 09:25, `delay_min` 5; with no positions there is no L6a option |
| `test_arrive_by_drops_a_bus_too_late` | arrive by 09:52, same late bus | not offered; offered without positions at 09:08 |
| `test_waiting_at_the_first_stop` | Fri 09:02, origin B1; seen at B1 at 09:01 | board 09:02, `delay_min` 2 |
| `test_stale_gps_is_ignored` | position 30 min old | `delay_min` null, timetable time |
| `test_two_trips_of_a_line_each_get_their_delay` | L2a and L2b both seen | each matched to its own |
| `test_loop_second_call` | boarding a later call while the bus is between the two | kept |
| `test_after_midnight` | L2n (Mon service, 24:40) seen 3 min late at 00:35 on Tuesday | board 00:43, `service_date` Monday |
| `test_stride_down` | 500 | timetable options, status 200 |
| `test_stride_slow` | answers after 0.5 s, `plan_live_wait_s` 0.1 | timetable answer within 0.4 s; a second plan is live with one Stride call |
| `test_tomorrow_asks_nothing` | `time` tomorrow 08:00 | no Stride call |
| `test_mcp_plan_trip_is_live` | the early bus through the `plan_trip` tool | same as REST |
| `test_no_connection_held_while_waiting` | a stride stub that checks `engine.pool.checkedout()` | 0 |

- [ ] **Step 3:** Run. Expected: FAIL.
- [ ] **Step 4:** Implement. `plan_trip` closes its connection before asking Stride and opens another to match rides.
- [ ] **Step 5:** Update the expected option bodies in `test_trip_plans_api.py` with the new null fields and `scheduled_time`; regenerate the contract; run with the coverage gate and ruff. Expected: PASS.

---

### Task 3: Docs and a real check

**Files:** Modify `docs/spec.md`, the design (add "Measured and changed")

- [ ] **Step 1:** Spec §4 planner line: live delays, what is removed, the 3 s budget, `delay_min` null = timetable only.
- [ ] **Step 2:** On a spare port with real data: plan Rothschild/Allenby → Azrieli twice (cold, then within 60 s). Record time, how many options were live, and for each live option compare `board.time` with `/v1/stops/{code}/arrivals`.
- [ ] **Step 3:** From `services/assistant`: `uv run pytest -q`. Expected: PASS (it reads only fields that remain).
