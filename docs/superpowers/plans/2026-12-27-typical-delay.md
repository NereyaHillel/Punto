# Typical Delay Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A bus seen by GPS gets an arrival time that includes the delay its line usually picks up on the way to the rider's stop.

**Architecture:** One new pure module, `transit/typical_delay.py`, turns a bus's delay now plus the line's hourly medians into an expected delay at each stop asked for. Cards (`live.py`), plans (`planner_live.py`), the live check (`journeys/check.py`) and the trip screen (`tracking.py`) call it instead of adding `delay_s` themselves. The medians come from `ReliabilityService.reports`, which keeps them in memory.

**Tech Stack:** Python 3.14, Postgres, numpy, pytest (`services/transit`, uv).

**Spec:** [2026-12-27-typical-delay-design.md](../specs/2026-12-27-typical-delay-design.md)

## Global Constraints

- The user does all version control and commits. Branch: `feat/typical-delay`, after `fix/live-positions` is merged.
- New setting, exact name and default: `eta_typical_loss_share` = 0.75. No such number in code. At 0 every time is what it is today.
- Medians per day type and hour need `reliability_min_buses` (20) buses. Every stop in one calculation uses the same scope: all by hour, or all by whole day type.
- History that ended more than `reliability_colour_max_age_days` (7) days ago is not used.
- Buses without GPS, the colour rules and the GPS limits don't change.
- No API change: `contracts/openapi/transit.json` stays the same.
- Tests never call Stride, OSRM, Nominatim or S3.
- Run commands in `services/transit`. One transit test run at a time (they share a database). Lint from the repo root: `uv run --project services/transit ruff check . && uv run --project services/transit ruff format --check .`

## Review Focus

1. The rider is already on a late bus: the change ahead must use that bus's expected delay, not the timetable. (Task 3)
2. A line that passes the same stop twice: history knows only the first visit, so the second must not use its figure. (Task 1)
3. A bus waiting at its first stop: it must not be shown as gone, or as late before it leaves. (Tasks 1, 2)
4. Stops with and without figures on one trip: the bus on the map must never move backwards. (Task 4)
5. Reading figures for more stops must not make planning slow. (Task 5)

---

### Task 1: The rule

**Files:**
- Create: `src/transit/typical_delay.py`, `tests/test_typical_delay.py`
- Modify: `src/transit/settings.py` (under "Reliability"), `tests/test_reliability_rules.py`, `src/transit/reliability.py`

**Interfaces:**
- Consumes: `Located`, `TripStop` (`live.py`); `Cell`, `Report`, `Pair`, `WHOLE_DAY`, `day_type_of`, `ReliabilityService.reports` (`reliability.py`); `instant`, `TZ` (`trip_candidates.py`).
- Produces, in `typical_delay.py`:

```python
def stops_needed(stops: list[TripStop], located: Located, targets: Iterable[int]) -> set[int]:
    """Sign codes whose figures `expected_delays` reads: the targets, and the stops on
    either side of the bus."""


def expected_delays(
    stops: list[TripStop],
    service_date: date,
    located: Located,
    targets: Iterable[int],
    reports: dict[int, Report],
    *,
    settings: Settings,
    now: datetime,
) -> dict[int, int]:
    """Seconds late at each target (an index in `stops`)."""


async def delays_at(
    reliability: ReliabilityService,
    line_ref: int,
    stops: list[TripStop],
    service_date: date,
    located: Located,
    targets: Iterable[int],
    *,
    settings: Settings,
    now: datetime,
) -> dict[int, int]:
    """`expected_delays` with the figures read in one go."""
```

- Produces, in `reliability.py`: `def fresh(report: Report, *, settings: Settings, now: datetime) -> bool` (there is a run, and it ended at most 7 days ago), taken out of `usable_figure`, which now calls it.

To avoid an import cycle (`live.py` will call this module in Task 2), import `Located` and `TripStop` under `TYPE_CHECKING` only.

- [ ] **Step 1: Write the failing tests**

Fixture for all of them: Monday 2026-12-14, five stops with codes 1-5 at 08:00, 08:10, 08:20, 08:30 and 08:40. Every cell has `n_buses=20` unless the test says otherwise. Hour-8 medians in seconds: code 1: 0, code 2: 60, code 3: 240, code 4: 600, code 5: 600. The bus is `Located(segment=0, fraction=0.5, delay_s=120)`, so its typical delay there is 30.

```python
def test_a_bus_that_loses_time_on_the_way():
    # 120 + 0.75 * (240 - 30) and 120 + 0.75 * (600 - 30)
    assert expected(targets=[2, 3]) == {2: 278, 3: 548}


def test_a_line_that_catches_up():
    assert expected(targets=[2], medians={3: -120}) == {2: 8}  # 120 + 0.75 * (-120 - 30)


def test_stops_the_bus_has_passed_keep_its_delay():
    assert expected(targets=[0], located=Located(2, 0.5, 120)) == {0: 120}


def test_a_thin_hour_makes_every_stop_use_the_whole_day():
    # Code 3 has 19 buses at 08:00. Whole-day medians: 100 at codes 1 and 2, 300 at code 3.
    assert expected(targets=[2], thin={3}, whole_day={1: 100, 2: 100, 3: 300}) == {2: 270}


def test_one_thin_stop_does_not_change_the_others():
    assert expected(targets=[2, 3], thin={4}, whole_day={1: 0, 2: 0, 4: 400}) == {2: 278, 3: 420}


@pytest.mark.parametrize("case", ["no_report", "unavailable", "ended_8_days_ago", "too_few_buses"])
def test_without_usable_figures_the_delay_stays(case):
    assert expected(targets=[2], case=case) == {2: 120}


def test_share_zero_is_the_old_rule():
    assert expected(targets=[2, 3], share=0) == {2: 120, 3: 120}


def test_the_second_visit_of_a_stop_has_no_figure():
    # Stop 5 is stop 2 again: history holds a bus's first visit only.
    assert expected(targets=[4], codes=[1, 2, 3, 4, 2]) == {4: 120}


def test_a_bus_waiting_at_its_first_stop():
    waiting = Located(0, 0.0, 0, at_terminal=True)
    assert expected(targets=[0, 2], located=waiting) == {0: 0, 2: 180}


def test_stops_needed():
    assert stops_needed(STOPS, Located(1, 0.2, 0), [3]) == {2, 3, 4}
```

`expected(...)` is a small helper in the test file that builds the stops, reports and settings from these arguments. In `test_reliability_rules.py` add `test_fresh`: false without a run, true when it ended 7 days ago, false at 8.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest -q tests/test_typical_delay.py tests/test_reliability_rules.py`
Expected: FAIL, `No module named 'transit.typical_delay'`.

- [ ] **Step 3: Implement the setting, `fresh` and the module**

For each target after the bus: take the three figures (the stops on either side of the bus, and the target), each at that stop's own planned hour. If all three have 20 buses in their hour, use the hours; else if all three have 20 for the whole day type, use those; else the delay stays as it is. The bus's own typical delay is `(1 - fraction) * before + fraction * after`. Result: `round(delay_s + share * (typical at target - typical at the bus))`. A target the bus has left (index at or before `segment`, unless `at_terminal`) keeps `delay_s`. A stop whose code appears earlier in the trip has no figure.

Use the cells' `median_delay_s`, not `usable_figure`, which rounds to minutes.

- [ ] **Step 4: Run them to see them pass**

Run: `uv run pytest -q tests/test_typical_delay.py tests/test_reliability_rules.py`
Expected: PASS

---

### Task 2: Cards and plans

**Files:**
- Modify: `src/transit/live.py` (`Bus`, `PassedBus`, `arrivals`), `src/transit/planner_live.py` (`shifted`, `with_live`), `src/transit/journeys/plan.py` (`_live_first_bus` and its call)
- Test: `tests/test_arrivals_api.py`, `tests/test_planner_live.py`

**Interfaces:**
- Consumes: `delays_at` (Task 1).
- Produces:
  - `Bus` and `PassedBus` get a last field `located: Located | None = None` (internal, not in the API). Task 3 reads it.
  - `shifted(c, stops, located, *, board_delay_s: int, alight_delay_s: int, gps_age_min: int, now: datetime) -> Candidate | None`; `Live.delay_s` is the boarding stop's.
  - `with_live(..., reliability: ReliabilityService, ...)` as a required keyword.

- [ ] **Step 1: Write the failing tests**

Line 106 on Friday runs 30002 (09:00), 30003 (09:20), 30001 (09:40). `ride("09:15")` is a bus halfway along the first part, 5 minutes late. Add a helper `store_medians(db_url, {code: delay_s})` beside `store_figure`: 25 buses per stop, all with that delay, on Friday 2026-12-04, in one `write_history` call whose week ends on 2026-12-10. (The figure of a line's first stop is measured at its second, so 30002 has 30003's.)

```python
def test_the_usual_delay_on_the_way_is_expected(arrivals_client, stride, planner_db):
    store_medians(planner_db, {30003: 0, 30001: 240})
    stride.respond(200, json=[ride("09:15")])
    bus = only_bus(get(arrivals_client, at(11, "09:25")))
    # 5 minutes late now, and 75% of the usual 4 on the way
    assert (bus["eta"][11:16], bus["delay_min"]) == ("09:48", 8)
```

In `test_planner_live.py`:

- `test_the_plan_and_the_card_agree`: with the same history and the same bus, the plan's boarding time and `delay_min` at a stop equal the arrivals answer for that stop.
- `test_each_end_has_its_own_delay`: `shifted` with `board_delay_s=300, alight_delay_s=480` moves `board_s` by 300 and `alight_s` by 480, and `live.delay_s == 300`.
- `test_a_bus_due_now_at_its_first_stop_keeps_the_ride_length`: when the first-stop rule raises the boarding delay to "due now", the alighting delay rises by the same number of seconds.

Existing calls of `shifted` in the tests get both delays equal to the old one.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest -q tests/test_arrivals_api.py tests/test_planner_live.py`
Expected: the new tests FAIL (the card says 09:45 and 5; `shifted` has no `board_delay_s`).

- [ ] **Step 3: Implement**

- `arrivals`: find the stop's index first, then ask `delays_at` for it. That delay goes into `eta`, `delay_min` and, through `gone`, `PassedBus.expected_at` and `delay_min`.
- `with_live`: `found` holds the two delays as well. Call `delays_at` once per live trip with every board and alight index its candidates use, after the database connection used for matching is released.
- `plan.py` passes its `reliability` on.

- [ ] **Step 4: Run them to see them pass**

Run: `uv run pytest -q tests/test_arrivals_api.py tests/test_planner_live.py tests/test_journey_plan.py`
Expected: PASS

---

### Task 3: Changes and the live check

**Files:**
- Modify: `src/transit/journeys/check.py`
- Test: `tests/test_journey_checks_api.py`

**Interfaces:**
- Consumes: `delays_at` (Task 1), `Bus.located` and `PassedBus.located` (Task 2).

- [ ] **Step 1: Write the failing tests**

They patch `delays_at` in `check.py`, as `fake_arrivals` does for `arrivals`. `bus(...)` and the passed bus get an optional `located`.

- `test_a_change_breaks_by_the_expected_delay`: leg 1 is 0 minutes late now and expected 9 minutes late where the rider gets off. The change is broken and `catchable` is false; with 0 expected, it isn't.
- `test_riding_a_late_bus_counts_for_the_change`: leg 1's bus has passed the boarding stop (`seen_past=True`) and is expected 9 minutes late where the rider gets off: the change's slack drops by 9. (Today a passed bus counts as on time.)
- `test_without_a_position_the_boarding_delay_is_used`: `located=None` gives today's numbers.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest -q tests/test_journey_checks_api.py`
Expected: the first two new tests FAIL.

- [ ] **Step 3: Implement**

The alighting delay is `delays_at(...)` for the alight index when the bus or the passed bus has `located`; else the bus's `delay_min`; else 0. `Leg.live` and `LegState` stay as they are, from the boarding stop.

- [ ] **Step 4: Run them to see them pass**

Run: `uv run pytest -q tests/test_journey_checks_api.py tests/test_journey_trackings_api.py tests/test_mcp_journeys.py`
Expected: PASS

---

### Task 4: The trip screen

**Files:**
- Modify: `src/transit/tracking.py`, `src/transit/answers.py` (`tracking_answer`) and its callers (`api.py`, `mcp_server.py`), `src/transit/journeys/follow.py`
- Test: `tests/test_tracking_api.py`, `tests/test_tracking_rules.py`

**Interfaces:**
- Consumes: `delays_at` (Task 1).
- Produces: `tracking(engine, stride, lines, reliability, *, ...)` and `tracking_answer(engine, stride, lines, reliability, settings, *, ...)`; in `tracking.py`, `def moved(stops: list[TripStop], delays: list[int]) -> list[TripStop]`: the stops at their expected times, never earlier than the stop before.

- [ ] **Step 1: Write the failing tests**

- `test_moved_never_goes_back` (rules): stops at 0, 600 and 1200 seconds with delays 900, 0 and 0 come out at 900, 900 and 1200.
- `test_stops_ahead_expect_the_usual_delay` (API): with Task 2's history and bus, stop 30001 is expected at 09:48, `bus.delay_min` is still 5, and the card says 09:48 too.
- `test_the_bus_is_drawn_by_the_expected_times` (API): at the time a stop is expected, the bus is at that stop, and it is `passed` just after.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest -q tests/test_tracking_api.py tests/test_tracking_rules.py`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement**

Ask `delays_at` for every stop. `expected_at` is the timetable time plus that stop's own delay, so it equals the card's. The bus's place comes from `place_at(moved(stops, delays), now)`, and `passed` from the moved times. Without a live bus every delay is 0, as today.

- [ ] **Step 4: Run them to see them pass**

Run: `uv run pytest -q tests/test_tracking_api.py tests/test_tracking_rules.py tests/test_journey_trackings_api.py tests/test_mcp.py`
Expected: PASS

---

### Task 5: Replay real days, speed and docs

**Files:**
- Create: `src/transit/replay_eta.py`, `tests/test_replay_eta.py`
- Modify: `docs/spec.md` (§3, "ETA"), `docs/workflow.md` (Step 14f), the design doc (status and results), `CLAUDE.md` (Commands, one line)

**Interfaces:**
- Consumes: `expected_delays` (Task 1), `aggregate` (`reliability.py`), `Store`, `DirStore`, `S3Store`, `Manifest` (`history_store.py`).
- Produces: `python -m transit.replay_eta --learn DAY... --test DAY... [--dir PATH] [--share 0.75]`. It only reads. For waits of 5, 10 and 20 minutes and GPS ages of 2, 15 and 20 minutes, it prints how many arrivals came within 5 minutes of the prediction and how many more than 2 minutes early, by today's rule and the new one, for all hours, 7:00-8:59, 15:00-18:59 and the rest.

- [ ] **Step 1: Write the failing test**

`test_replay_counts`: a `DirStore` with one line, 20 buses on a learning day that lose 4 minutes between two stops, and one bus on the test day that does the same. The new rule's error is 1 minute (75% of 4 is expected), today's is 4.

- [ ] **Step 2: Run it to see it fail, implement, run it to see it pass**

Run: `uv run pytest -q tests/test_replay_eta.py`
Expected: FAIL (no module), then PASS. The bus's delay at a moment comes from the stops before and after it, in proportion to time. Sample the arrivals (fixed seed) so that a run takes about a minute.

- [ ] **Step 3: Replay the design's days with the real code**

Run: `uv run python -m transit.replay_eta --learn 2026-12-09 2026-12-13 2026-12-15 2026-12-16 2026-12-17 2026-12-20 2026-12-21 --test 2026-12-22 2026-12-23 2026-12-24`
Expected (bus 10 minutes away, GPS 15 minutes old, all lines): at least 65% within 5 minutes, at most 20% more than 2 minutes early, and better than today's rule in both rush hours. If not, stop and tell the user before changing the share or the rule.

- [ ] **Step 4: Measure planning**

Time the design's 36 trips against the local timetable with live buses faked on every first line, before and after (share 0 reads no figures and stands for before). Expected: median and p95 within 10%.

- [ ] **Step 5: Docs, then the whole suite**

Spec §3's ETA rule becomes: scheduled arrival + the bus's delay now + 75% of what the line usually loses between the bus and the stop at that hour. Record the replay's and the timing's results in the design doc.

Run: `uv run pytest -q`, both ruff commands, and `uv run python -m transit.openapi ../../contracts/openapi/transit.json`
Expected: all pass, and the contract file is unchanged.
