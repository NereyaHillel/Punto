# Colour Rules Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Green means the time we show is usually right: the first bus was seen recently enough for how far it still has to go, and its line is steady at the rider's stop.

**Architecture:** `reliability.py` works out a steady % beside the on-time %. One new pure module, `transit/green.py`, says why a live bus isn't green, or that it is. The stop's bus list (`live.py`) and the route's colour (`journeys/trust.py`) both ask it. The web app and the assistant get two new sentences.

**Tech Stack:** Python 3.14, pytest (`services/transit`, `services/assistant`, uv); Next.js, vitest (`services/web`).

**Spec:** [2026-12-27-green-means-our-time-is-right-design.md](../specs/2026-12-27-green-means-our-time-is-right-design.md)

**Changed while building:** the limit became 20 instead of 25, the replay measures colours at random moments, and a bus over the limit gets the reason of the bigger part (`first_bus_gps` or `bus_far`). The numbers below are the original ones; the design has the final rules and results.

## Global Constraints

- The user does all version control and commits. Branch: `feat/colour-rules`, from an up-to-date `main`. One PR, so all services are deployed together.
- New settings, exact names and defaults: `steady_pct_green` = 70, `green_max_minutes` = 25. No such number in code.
- Steady % = share of buses within `on_time_window_minutes` (5) of the median delay of the same cell. It uses the same cell, minimum number of buses and 7-day limit as the on-time %.
- "Minutes until the bus" is the whole number the rider sees: minutes to its expected time, rounded up, never below 0. GPS age is `gps_age_min`.
- Only the first bus's rule changes. Later buses, changes between buses, every red rule, all minutes and the circle beside them stay as they are.
- The API only gains things: reasons `line_varies` and `bus_far`; `steady_pct_green` and `green_max_min` in `colour_rule`.
- Tests never call Stride, OSRM, S3 or a model. One transit test run at a time (they share a database).
- CI requires 100% coverage in the Python services. Always finish with `uv run pytest --cov=<service> --cov-report=term-missing:skip-covered --cov-fail-under=100`.
- Lint from the repo root: `uv run --project services/transit ruff check . && uv run --project services/transit ruff format --check .`

## Review Focus

1. The same bus on a route card and in its stop's bus list must not get two colours for the first-bus rule. (Task 2)
2. A bus that is due now or a moment ago has 0 minutes to go, not a negative number that hides an old position. (Task 2)
3. A line that is always late: green, while the card still shows a low on-time %. (Tasks 1, 2)
4. A route planned well ahead, whose bus isn't on the road yet: orange with "not seen yet", never "still far away". (Task 2)
5. A reason without a sentence breaks the chat's answer or leaves the card without a line. (Task 3)

---

### Task 1: The steady %

**Files:**
- Modify: `services/transit/src/transit/reliability.py` (`Cell`, `Figure`, `aggregate`, `select`), `services/transit/src/transit/settings.py` (after `on_time_pct_green`)
- Test: `tests/test_reliability_rules.py`, `tests/test_reliability_service.py`, `tests/test_settings.py`; add the new field where `tests/test_typical_delay.py` and `tests/test_journey_trust.py` build a `Cell` or `Figure`

**Interfaces:**
- Produces: `Cell.steady_pct: float` and `Figure.steady_pct: int | None`, each the last field and required (so positional calls end with it); `Settings.steady_pct_green: float = 70`; `Settings.green_max_minutes: float = 25`

- [ ] **Step 1: Write the failing tests** in `test_reliability_rules.py`

```python
def cell_of(minutes: list[int]) -> Cell:
    planned = datetime(2026, 11, 8, 9, 20, tzinfo=TZ)
    return aggregate([(planned, m * 60) for m in minutes], on_time_window_minutes=5)[0]


def test_always_late_is_steady():
    cell = cell_of([10] * 8 + [16, 4])
    assert (cell.on_time_pct, cell.steady_pct) == (10, 80)


def test_on_time_on_average_but_scattered_is_not_steady():
    cell = cell_of([-9, -8, -7, 0, 0, 0, 7, 8, 9, 10])
    assert (cell.median_delay_s, cell.steady_pct) == (0, 30)


def test_steady_includes_exactly_five_minutes_from_the_median():
    assert cell_of([0, 5, 5, 5, 10]).steady_pct == 100
```

In `test_known_answer` the hour's cell becomes `Cell("sun_thu", 9, 60.0, 180, 720, 10, 60.0)` (median 3; six of the ten lie between -2 and 8), and `KNOWN` in `test_reliability_service.py` gets the same last value. `test_select_hour_then_day_type`: give the cells steady 71.4 / 80.0 / 66.6 and expect 71 for the Friday fallback to the day type, 67 for Sun-Thu, and `None` where the scope is `None`. `test_settings.py`: both new defaults.

- [ ] **Step 2: Run to see them fail**

Run: `uv run pytest -q tests/test_reliability_rules.py tests/test_settings.py`
Expected: FAIL (`Cell` has no `steady_pct`; `Settings` has no `steady_pct_green`)

- [ ] **Step 3: Implement.** In `aggregate`, compare with the exact median, before it is rounded to a second. `select` rounds it as it does `on_time_pct`.

- [ ] **Step 4: Run to see them pass**

Run: `uv run pytest -q tests/test_reliability_rules.py tests/test_reliability_service.py tests/test_typical_delay.py tests/test_journey_trust.py tests/test_settings.py tests/test_reliability_api.py`
Expected: PASS. `test_reliability_api.py` needs no change: that endpoint doesn't show the new figure.

- [ ] **Step 5: Tell the user this part can be committed**

---

### Task 2: The rule, in the bus list and on routes

**Files:**
- Create: `services/transit/src/transit/green.py`, `services/transit/tests/test_green.py`
- Modify: `src/transit/live.py` (`colour`, its call in `arrivals`), `src/transit/journeys/trust.py` (`ReasonKind`, `FirstBus`, `LineFacts`, `route_trust`), `src/transit/journeys/plan.py` (`judge`), `src/transit/answers.py` (`ColourRuleOut`), `contracts/openapi/transit.json`
- Test: `tests/test_live_colour.py`, `tests/test_journey_trust.py`, `tests/test_arrivals_api.py`, `tests/test_journey_plan.py`

**Interfaces:**
- Consumes: `Figure.steady_pct`, `steady_pct_green`, `green_max_minutes` (Task 1)
- Produces:

```python
# green.py
type NotGreen = Literal["first_bus_gps", "no_history", "line_varies", "bus_far"]


def minutes_until(eta: datetime, now: datetime) -> int: ...  # rounded up, never below 0


def why_not_green(
    gps_age_min: float | None, minutes: int, steady_pct: float | None, settings: Settings
) -> NotGreen | None: ...  # None: green


# live.py
def colour(
    gps_age_min: float | None, minutes: int, steady_pct: float | None, settings: Settings
) -> Colour: ...


# journeys/trust.py
FirstBus(gps_age_min, started_min_ago, live_available, checked=True, minutes=0)
LineFacts(line, stop_code, on_time_pct, stop_name_he=None, stop_name_en=None, steady_pct=None)
# ReasonKind also has "line_varies" and "bus_far"
```

- [ ] **Step 1: Write the failing tests.** `test_green.py`:

```python
S = Settings(_env_file=None)  # steady 70%, 25 minutes, GPS at most 25


@pytest.mark.parametrize(
    ("age", "minutes", "steady", "expected"),
    [
        (14, 10, 70, None),
        (14, 11, 70, None),  # 25: just green
        (14, 12, 70, "bus_far"),
        (25, 0, 90, None),
        (24, 2, 90, "bus_far"),
        (26, 0, 90, "first_bus_gps"),
        (None, 5, 90, "first_bus_gps"),
        (5, 5, 69, "line_varies"),
        (5, 5, None, "no_history"),
        (20, 20, 50, "line_varies"),  # the line before the distance
        (None, 60, None, "no_history"),
    ],
)
def test_why_not_green(age, minutes, steady, expected):
    assert why_not_green(age, minutes, steady, S) == expected


def test_minutes_until():
    now = datetime(2026, 12, 27, 14, 0, tzinfo=TZ)
    waits = [timedelta(minutes=-3), timedelta(0), timedelta(seconds=61)]
    assert [minutes_until(now + w, now) for w in waits] == [0, 0, 2]
```

`test_live_colour.py`: `test_colour` becomes a table over (age, minutes, steady): `(10, 5, 80) green`, `(10, 15, 80) green`, `(10, 16, 80) orange`, `(20, 5, 80) green`, `(10, 5, 69) orange`, `(10, 5, None) orange`, `(25, 0, 80) green`, `(26, 0, 80) red`, `(None, 5, 80) red`, `(None, 5, None) red`.

`test_journey_trust.py`: `LIVE` gets `minutes=10`; `GOOD` gets `steady_pct=80`; lines used as the first line get a `steady_pct`. Then:

```python
def test_an_always_late_line_is_green_when_steady():
    assert route_trust(LIVE, [LineFacts("71", 40001, 5, steady_pct=90)], [], S) == ("green", None)


def test_a_line_that_varies_is_orange():
    trust, reason = route_trust(LIVE, [LineFacts("71", 40001, 90, steady_pct=60)], [], S)
    assert (trust, reason) == ("orange", Reason("line_varies", stop_code=40001, line="71"))


def test_a_far_bus_is_orange():
    far = FirstBus(gps_age_min=14, started_min_ago=30, live_available=True, minutes=12)
    trust, reason = route_trust(far, [GOOD], [], S)
    assert (trust, reason) == ("orange", Reason("bus_far", gps_age_min=14))


def test_a_later_line_still_has_to_be_on_time():
    trust, reason = route_trust(
        LIVE, [GOOD, LineFacts("22", 40010, 65, steady_pct=95)], [change(9)], S
    )
    assert (trust, reason.kind, reason.line) == ("orange", "line_reliability", "22")
```

Existing tests that change because the rule does: `test_direct_trip_green_and_orange` (its orange half becomes `line_varies`), `test_old_gps_is_orange` (age 26: `first_bus_gps`), `test_reason_order` (its first line gets steady 50: `line_varies`).

`test_arrivals_api.py`: a position halfway from A2 to A1 replaces the 09:15 one, so that the bus is near (seen 09:35, asked at 09:36, expected 09:45):

```python
@pytest.mark.parametrize(
    ("late", "on_time", "expected"),
    [(5, 80, "green"), (15, 40, "orange"), (25, 0, "green")],  # 25 of 25: always 10 min late
)
def test_a_steady_line_turns_green(arrivals_client, stride, planner_db, late, on_time, expected):
    store_figure(planner_db, date(2026, 12, 10), late=late)
    stride.respond(200, json=[ride("09:35", lat=HALFWAY_A2_A1)])
    bus = only_bus(get(arrivals_client, at(11, "09:36")))
    assert (bus["colour"], bus["on_time_pct"]) == (expected, on_time)


def test_a_far_bus_of_a_steady_line_is_orange(arrivals_client, stride, planner_db):
    store_figure(planner_db, date(2026, 12, 10), late=5)
    stride.respond(200, json=[ride("09:15")])  # expected 09:45, 30 minutes after it was seen
    assert only_bus(get(arrivals_client, at(11, "09:25")))["colour"] == "orange"
```

These replace `test_reliable_line_turns_green` and `test_unreliable_line_stays_orange`; `HALFWAY_A2_A1` moves to the top of the file. `test_old_figure_is_not_green` uses the near position too, or it would pass for the wrong reason. In `test_live_bus`, `colour_rule` gains `"steady_pct_green": 70, "green_max_min": 25`; `test_colour_rule_follows_the_settings` also changes `green_max_minutes`.

`test_journey_plan.py`, calling `judge` as the existing test there does, on one leg with `live=Live(600, 14)` and a fresh `Report` whose only cell has 25 buses, on time 0, steady 100:

```python
def test_judge_first_bus():  # board.time, the expected time, is 08:10
    assert judged(now="08:00").trust == "green"  # 14 + 10
    assert judged(now="07:58").reason.kind == "bus_far"  # 14 + 12
    assert judged(now="08:12").trust == "green"  # due 2 minutes ago: 0 to go
    assert judged(now="07:00", live=None).reason.kind == "first_bus_gps"
```

(`started` is 20 minutes before boarding, and in the last case the trip hasn't started.)

- [ ] **Step 2: Run to see them fail**

Run: `uv run pytest -q tests/test_green.py tests/test_live_colour.py tests/test_journey_trust.py tests/test_arrivals_api.py tests/test_journey_plan.py`
Expected: FAIL (no module `transit.green`; `colour` takes other arguments)

- [ ] **Step 3: Implement**
  - `why_not_green` checks in this order: no figure, line varies, no GPS or older than `gps_stale_minutes`, too far.
  - `colour`: red as today, else green when `why_not_green` is `None`, else orange. `arrivals` passes `bus.minutes` and `figure.steady_pct`.
  - `route_trust`: everything up to and including the `no_history` loop over lines stays. Then: the first line `line_varies`; later lines `line_reliability` as today; then the first bus's `first_bus_gps` or `bus_far` (with `gps_age_min`). The first bus's reasons all come from one call of `why_not_green`.
  - `judge` fills `FirstBus.minutes` with `minutes_until(first.board.time, now)` and `LineFacts.steady_pct` from the same figure as `on_time_pct`.
  - `ColourRuleOut`: two new fields and a docstring that gives the new rule and says `gps_fresh_min` is the age up to which a position counts as live.

- [ ] **Step 4: Run to see them pass**

Run: the command of Step 2
Expected: PASS

- [ ] **Step 5: Contract, then everything**

Run: `uv run python -m transit.openapi ../../contracts/openapi/transit.json`, then `uv run pytest -q --cov=transit --cov-report=term-missing:skip-covered --cov-fail-under=100`
Expected: the contract differs only by the two reasons, the two fields and the docstring; all pass, 100%. Any other test that expected green gets a near bus or a steady line, never a weaker assertion.

- [ ] **Step 6: Tell the user this part can be committed**

---

### Task 3: What the rider reads

**Files:**
- Modify: `services/web/src/lib/types.ts` (`Reason.kind`), `services/web/src/lib/strings.ts` (`reason`), `services/web/src/lib/reason.ts`, `services/assistant/src/assistant/words.py`, `services/assistant/src/assistant/routes.py` (`_reason`)
- Test: `services/web/src/components/options-view.test.tsx`, `services/assistant/tests/test_agent.py`, `tests/samples.py`, `tests/test_facts.py`

**Interfaces:**
- Consumes: reasons `line_varies` (line, stop names) and `bus_far` (Task 2)
- Produces: `strings.reason.lineVaries(line, stop)`, `strings.reason.busFar`; words `reason_line_varies` (`{line}`, `{stop}`), `reason_bus_far`

The copy, the same in both services:

| | Hebrew | English |
|---|---|---|
| line varies | `זמני ההגעה של קו {line} בתחנה {stop} משתנים מנסיעה לנסיעה.` | `Line {line}'s arrival times at {stop} vary from trip to trip.` |
| bus far | `האוטובוס הראשון עוד רחוק. הזמן יהיה מדויק יותר כשיתקרב.` | `The first bus is still far away. Its time will be more accurate as it gets closer.` |

- [ ] **Step 1: Write the failing tests.** Two rows in the web test's `it.each` (line 85, stop הגפן; and `bus_far` with `gps_age_min: 14`), with the Hebrew above. Two rows in `test_every_reason_has_its_sentence`: `("orange", reason("line_varies"), "reason_line_varies")` and `("orange", reason("bus_far", gps_age_min=14), "reason_bus_far")`. `RULE` in `samples.py` and the expected `colour_rule` in `test_facts.py` gain the two new limits.

- [ ] **Step 2: Run to see them fail**

Run: `npx vitest run src/components/options-view.test.tsx` in `services/web`; `uv run pytest -q tests/test_agent.py tests/test_facts.py` in `services/assistant`
Expected: FAIL on the new rows (no text on the card; `KeyError: 'line_varies'`)

- [ ] **Step 3: Implement** the types, sentences and the two branches in each service.

- [ ] **Step 4: Run every check of both services**

Run: `npm run lint && npm run typecheck && npm test && npm run build` in `services/web`; `uv run pytest -q --cov=assistant --cov-report=term-missing:skip-covered --cov-fail-under=100` in `services/assistant`
Expected: PASS, 100% in the assistant. No prompt or tool description changes, so the paid evals aren't needed.

- [ ] **Step 5: Tell the user this part can be committed**

---

### Task 4: Measure it, and write it down

**Files:**
- Modify: `services/transit/src/transit/replay_eta.py`, `services/transit/tests/test_replay_eta.py`, `docs/spec.md` (§3 colour table and the paragraph on GPS thresholds; the "Route colour" row of §9), `docs/workflow.md` (Step 14g), the design doc (Status, Results)

**Interfaces:**
- Consumes: `why_not_green`, `usable_figure`
- Produces: `Row.green_before: list[bool]`, `Row.green_after: list[bool]`, parallel to `new_s`; `GPS_AGES_MIN = (2, 14, 17, 20)`

- [ ] **Step 1: Write the failing tests**

```python
def test_replay_colours(folder):
    rows = replay(DirStore(folder), [LEARN], [TEST], Settings(_env_file=None))
    near, far = (
        next(r for r in rows if (r.wait_min, r.gps_age_min) == w) for w in ((5, 14), (20, 14))
    )
    # Every bus of the line did the same: steady at both stops, on time at both (0 and 4 minutes).
    assert near.green_before == near.green_after == [True, True]
    assert set(far.green_before) == {True} and set(far.green_after) == {False}
```

`test_prints_a_table` also expects `"green"` in the output. `test_replay_counts` stays as it is.

- [ ] **Step 2: Run to see them fail**

Run: `uv run pytest -q tests/test_replay_eta.py`
Expected: FAIL (`Row` has no `green_before`)

- [ ] **Step 3: Implement.** Before: GPS age ≤ `gps_fresh_minutes` and on time ≥ `on_time_pct_green`. After: `why_not_green(...) is None`, with the minutes to the *predicted* time, as the rider would see them. The figure is `usable_figure` of the line at that stop, at the planned time. For each row print, before and after, the share that is green and how many of those were within 5 minutes; then the same for the buses whose GPS age + minutes is over 20 and up to 25, over all rows.

- [ ] **Step 4: Run to see them pass, then run the real replay** (about 1.5 minutes; reads S3, writes nothing)

Run: `uv run pytest -q tests/test_replay_eta.py`, then `uv run python -m transit.replay_eta --learn 2026-12-09 2026-12-13 2026-12-15 2026-12-16 2026-12-17 2026-12-20 2026-12-21 --test 2026-12-22 2026-12-23 2026-12-24`
Expected: PASS; then, over all waits at GPS 14 minutes: greens right ≥ 85% and at least twice as many as before; in the 20-25 band right ≥ 80%. If a target is missed, stop and show the user the numbers: don't tune the settings to pass.

- [ ] **Step 5: Check the speed of planning.** Same measurement as for the typical delay (median 99 ms, p95 215 ms locally). Expected: no slower beyond noise; the steady % is one more pass over delays already in memory.

- [ ] **Step 6: Docs.** Spec §3: green = the first bus's GPS age + minutes until it comes ≤ 25 and its line within 5 minutes of its usual delay ≥ 70% of the time; later lines on time ≥ 70%; changes as before; and that the circle only shows the position's age. Workflow: Step 14g, with a link to the design. Design doc: "approved and built", and the replay's results.

- [ ] **Step 7: Full checks**

Run: the transit suite with coverage, lint and format, and the contract check (regenerate, no difference).
Expected: all pass, 100%.

- [ ] **Step 8: Tell the user this part can be committed.** After the deploy: a weekday sample of routes on the live site has some green ones, and a first bus has the same colour on its card and in its stop's bus list unless another part of the route decides the card.
