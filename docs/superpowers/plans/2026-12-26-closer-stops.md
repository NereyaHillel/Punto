# Closer Stops Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every route Punto offers uses the stops with the least walking on the same buses, at the first stop, at changes and at the last stop.

**Architecture:** A pure step, `transit/journeys/closer.py`, takes the routes the search found and returns them with better stops. `plan.py` calls it between the search and `to_journey`, so ranking, live times, on-time figures and colours use the new stops. `raptor.py` is not touched.

**Tech Stack:** Python 3.14, numpy, pytest (`services/transit`, uv).

**Spec:** [2026-12-26-closer-stops-design.md](../specs/2026-12-26-closer-stops-design.md)

## Global Constraints

- The user does all version control and commits. Branch: `feat/closer-stops`.
- The buses never change, only where the rider gets on and off.
- New settings, exact names and defaults: `closer_stop_max_extra_minutes` = 2, `closer_stop_min_saving_m` = 50. No such number in code.
- A change never has less spare time than before (compared in seconds).
- No API change: `contracts/openapi/transit.json` stays the same.
- Tests never call Stride, OSRM or Nominatim.
- Run commands in `services/transit`. Lint from the repo root: `uv run --project services/transit ruff check . && uv run --project services/transit ruff format --check .`

## Review Focus

1. A late bus the rider can still catch: a move must not make it uncatchable. (Task 3)
2. A move at the first stop and one at the last each fit in 2 minutes, but not together: only the one that saves more. (Task 1)
3. A line that passes the same stop twice: the rider never gets off before getting on. (Task 1)
4. A three-bus trip: moving one change must not cross the stops of the next. (Task 2)
5. Many routes with the same pair of lines: the step must not make planning slow. (Task 4)

---

### Task 1: First and last stop

**Files:**
- Create: `src/transit/journeys/closer.py`, `tests/test_closer_stops.py`
- Modify: `src/transit/settings.py` (after `walk_only_max_minutes`)

**Interfaces:**
- Consumes: `Found`, `Ride`, `Access` (`raptor.py`); `Network` (`timetable.py`); `Walk` (`planner.py`); `tiny`, `DAY`, `H8` (`tests/test_journey_kernel.py`).
- Produces:

```python
@dataclass(frozen=True)
class Reach:
    """What the rider can still make, in seconds after the request date's midnight."""

    leave_from_s: int
    arrive_by_s: int | None = None


def closer_stops(
    founds: list[Found],
    network: Network,
    *,
    access: dict[int, Walk],  # every first stop the planner allows -> the walk to it
    egress: dict[int, Walk],  # every last stop -> the walk from it
    reach: Reach,
    settings: Settings,
) -> list[Found]: ...  # same length and order; an unchanged route is the same object
```

- [ ] **Step 1: Write the failing tests**

The base line stops at 0, 1, 2, 3. The rider boards at 1 and gets off at 2. `access = {0: Walk(200, 3), 1: Walk(600, 8)}`, `egress = {2: Walk(600, 8), 3: Walk(200, 3)}`. Unless a test says otherwise, only one end can move. Bus times are seconds after `H8`; at stop 1 it is always `+0`, so the old leave time is `H8 - 480`.

| Test | Bus at stop 0 | `leave_from_s` | Expected board stop |
|---|---|---|---|
| `test_boards_at_the_closer_stop` | -120 | `H8 - 3600` | 0, and `leave_s == H8 - 300`, `access == Access(0, 180)` |
| `test_two_minutes_longer_is_allowed` | -420 | `H8 - 3600` | 0 |
| `test_three_minutes_longer_is_not` | -480 | `H8 - 3600` | 1 |
| `test_never_before_the_rider_can_leave` | -420 | `H8 - 480` | 1 |
| `test_a_missed_bus_may_not_leave_earlier` | -420 | `H8` | 1 |
| `test_a_missed_bus_may_leave_later` | -120 | `H8` | 0 |

More tests:

- `test_gets_off_at_the_closer_stop`: bus at 2 `+600`, at 3 `+780` → alights at 3, `arrive_s == H8 + 960`.
- `test_never_arrives_after_the_asked_time`: bus at 2 `+600`, at 3 `+1020` (old arrival `+1080`, new `+1200`). `arrive_by_s = H8 + 1080` → stays at 2; `H8 + 1200` → moves to 3.
- `test_both_ends_share_the_two_minutes`: bus at 0 `-420` (2 min longer, saves 400 m); at 2 `+600`, at 3 `+960` (1 min longer) with `egress = {2: Walk(500, 8), 3: Walk(200, 3)}` (saves 300 m) → boards at 0, still alights at 2.
- `test_a_small_saving_is_not_worth_it`: `access[0] = Walk(551, 7)` → stays at 1; `Walk(550, 7)` → moves to 0 (bus at 0 `-120`).
- `test_only_where_the_bus_lets_people_on_and_off`: no pickup at 0 → stays at 1; no drop-off at 3 → stays at 2.
- `test_a_stop_the_rider_chose_stays`: `access` has only stop 1 → the route comes back as the same object.
- `test_a_line_that_passes_a_stop_twice`: line on stops `[0, 1, 0, 2]`, boarded at position 1, alighting at 3, times `-120, 0, +300, +900` → boards at position 2 (the shorter trip of two equal walks).

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest -q tests/test_closer_stops.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'transit.journeys.closer'`

- [ ] **Step 3: Add the settings**

```python
    # The same buses with less walking (closer-stops design): how much longer the whole trip
    # may get, and the least walking a move must save.
    closer_stop_max_extra_minutes: float = 2
    closer_stop_min_saving_m: int = 50
```

- [ ] **Step 4: Implement `Reach` and `closer_stops` for the two ends**

Try every allowed pair (first stop, last stop) together, the current ones included. For one bus, `board_pos < alight_pos`; for more, the first bus's alighting and the last bus's boarding stay as they are and bound the choice. Each end that moves must save at least `closer_stop_min_saving_m`. The pair must fit the 2 minutes over the old duration, `leave_s >= min(reach.leave_from_s, old leave_s)` and, when set, `arrive_s <= max(reach.arrive_by_s, old arrive_s)`. Take the least total walking in metres, then the shortest trip, then the current stops.

- [ ] **Step 5: Run the tests**

Run: `uv run pytest -q tests/test_closer_stops.py`
Expected: all pass

---

### Task 2: Changes

**Files:**
- Modify: `src/transit/journeys/closer.py`
- Test: `tests/test_closer_stops.py`

**Interfaces:**
- Consumes: `closer_stops` (Task 1); `Network.fp_start / fp_to / fp_walk / fp_dist`; `change_walk` (`timetable.py`) for the metres of the current change.
- Produces: the same `closer_stops`, which now also moves changes. `Found.walks[i]` is the new walk in seconds (0 at one stop).

- [ ] **Step 1: Write the failing tests**

Base: line A on stops 0, 1, 2 at `0, +600, +720`; line B on stops 2, 3, 4 at `+b, +1200, +1800`. The route is A from 0 to 1, a walk 1 → 3 of 300 s (`tiny` uses the same number as metres), then B from 3 to 4. Its spare time is 300 s.

- `test_changes_at_the_shared_stop`: `b = 1020` → A alights at 2, B boards at 2, `walks == (0,)`.
- `test_a_change_never_gets_tighter`: `b = 1019` → unchanged.
- `test_a_shorter_walk_between_other_stops`: B runs 5, 3, 4 at `+1100, +1200, +1800`, and there is a walk 2 → 5 of 60 s → A alights at 2, B boards at 5, `walks == (60,)`.
- `test_only_walks_the_planner_allows`: as above without the walk 2 → 5 → unchanged.
- `test_a_change_saves_at_least_fifty_metres`: a walk 1 → 3 of 49 s with the shared stop available → unchanged; of 50 s → moves. (`b` is chosen so the spare time allows both.)
- `test_a_change_respects_where_the_bus_stops_for_people`: no drop-off at 2 on A → unchanged; no pickup at 2 on B → unchanged.
- `test_three_buses_keep_their_order`: A, B, C with a better shared stop at both changes → every ride has `board_pos < alight_pos`, both walks are 0, and `leave_s` and `arrive_s` are as before.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest -q tests/test_closer_stops.py`
Expected: the tests that expect a move fail, showing the old stops; Task 1's pass

- [ ] **Step 3: Implement the changes**

After the ends, go through the changes in order. For each: where the first bus lets people off after the rider boards it, and where the second lets people on before the rider leaves it; the same stop (walk 0) or a footpath of the network. New spare time ≥ the old, in seconds. Take the least metres, then the most spare time, then the current stops. The list of (alight position, board position, metres, seconds) for a pair of patterns doesn't depend on the trip: keep it in a dict for the length of one `closer_stops` call.

- [ ] **Step 4: Run the tests**

Run: `uv run pytest -q tests/test_closer_stops.py`
Expected: all pass

---

### Task 3: In the plan

**Files:**
- Modify: `src/transit/journeys/plan.py` (`plan_journeys`: after both `_search` calls)
- Test: `tests/test_journey_plan.py`

**Interfaces:**
- Consumes: `closer_stops`, `Reach`.
- Produces: `POST /v2/trip-plans` and MCP `plan_journey` answers with the closer stops, in the same shape.

- [ ] **Step 1: Write the failing tests**

A fixture `closer_store` loads the journeys feed plus line 95, with `make_feed(tmp_path, replace={...}, source=JOURNEYS)` and rows appended to `routes.txt`, `trips.txt` (service 1) and `stop_times.txt`. Two trips on O1 (`stop_id` 1, 100 m away), O2 (2, 200 m away), D1 (3):

- `T95a`: 08:00, 08:02, 08:40
- `T95b`: 05:00, 05:02, 05:40

Tests:

- `test_plan_boards_at_the_closer_stop`: request 07:45 → line 95 boards at 40001, `access == walk(distance_m(ORIGIN, O1), rule)` with the settings' `WalkRule`, `leave_at` 07:58.
- `test_arrive_by_boards_at_the_closer_stop`: `time_type="arrive_by"`, 08:45 → 40001.
- `test_next_departure_boards_at_the_closer_stop`: request Saturday 07:45 → `next_departure` is `T95b`, boarding at 40001.
- `test_a_late_bus_is_still_offered`: request and now 08:01, `with_live` replaced by a `_fake_live` that makes `T95a` 360 s late → line 95 is offered with `board.time` ≥ request time + walk.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest -q tests/test_journey_plan.py -k "closer or late_bus"`
Expected: the first three fail with `40003 != 40001`. The fourth may already pass: it guards against losing the bus.

- [ ] **Step 3: Call `closer_stops`**

In `asyncio.to_thread`, on what `_search` returned, before `journeys_of`. Seconds come from `_seconds(moment, day)`.

| Search | `Reach` |
|---|---|
| leave at | `leave_from_s` = the requested time (not `start`, which looks back for late buses) |
| arrive by | `leave_from_s` = now, `arrive_by_s` = the requested time |
| next departure | `leave_from_s` = `after`, on the date `on` |

- [ ] **Step 4: Run all of transit's tests and the lint**

Run: `uv run pytest -q`, and the lint from Global Constraints
Expected: all pass. A test that expected a farther stop is changed only if the new stop follows the design's rules; say so in the summary.

- [ ] **Step 5: Check the contract**

Run: `uv run python -m transit.openapi <scratchpad>/transit.json`, then `cmp` it with `../../contracts/openapi/transit.json`
Expected: no difference

---

### Task 4: Measure on the real timetable, and the docs

**Files:**
- Modify: `docs/superpowers/specs/2026-12-09-transfers-design.md` (section 4 and the settings list in section 10), `docs/superpowers/specs/2026-12-26-closer-stops-design.md` (status, results), `docs/workflow.md` (a short "Step 14e: Closer stops" after 14d)

**Interfaces:**
- Consumes: the finished planner and the local dev database.

- [ ] **Step 1: Measure**

A throwaway script in the session's scratchpad, never in the repo, plans the same 18 routes at 8:00 and 17:00, `depart_at` and `arrive_by`, without live data. It builds the timetable once, then:

- plans everything once to warm up, then 5 times with `closer_stops` replaced by one that returns its input and 5 times with the real one, taking turns;
- reports the median and p95 of both;
- looks for a closer stop with its own code, not `closer_stops`, under the design's rules 1 to 8, at all three places.

Expected: 0 closer stops left that the rules allow, and a median and p95 at most 10% higher. If the time is over, profile `closer_stops` and fix it before going on. If closer stops are left, each one is a bug or a case for the user; don't adjust the script to hide it.

- [ ] **Step 2: Write it down**

The transfers design says the search's stops are then moved by the closer-stops design. The closer-stops design gets its results and "Status: built".

- [ ] **Step 3: Final review**

One fresh reviewer with `model: "sonnet"` on the changed files, the spec and the Review Focus. Fix what matters, each with a test that failed first. Then run `uv run pytest -q` and the lint again.

- [ ] **Step 4: Hand over**

Tell the user it is ready to commit, with one suggested message: `feat(transit): board, change and get off at the closest stops`. After the deploy, plan one trip on the live site and check its first stop.
