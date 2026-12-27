# Closer stops: walk less on the same buses

**Status:** approved and built 2026-12-26. Branch `feat/closer-stops` (transit only). Changes section 4 of the [transfers design](2026-12-09-transfers-design.md).

## Intent

A route should start at the stop closest to the rider, so they walk less. Today, when a bus passes several stops the rider can reach, the search boards at the last of them ("less riding") and never compares the walks. The same happens at changes and at the last stop.

Measured on the real timetable (18 routes at 8:00 and 17:00, estimated walks, no live data, `depart_at`), counting stops at least 100 m closer: the first stop in 21 of 164 options (about 150 m extra), changes in 16 of 93 (about 190 m), the last stop in 2 of 164.

## Goals

- The same buses, with the least walking, in all three places: first stop, changes, last stop.
- For *leave at* and *arrive by*, and for the next departure shown when there is no service in the window.

## Not goals

- Finding a different bus that means less walking.
- Changing the search itself (`raptor.py`), the ranking or the walking radius.

## Approaches

1. **Tidy the stops after the search (chosen).** A separate step keeps each route's buses and picks better stops. Small, and the search stays as it is. It can't find another bus.
2. **Count walking inside the search.** It could also find other buses, but it is a large change to the most delicate code and slows planning. Every case measured was the right bus with the wrong stop, so it isn't needed now.

## The rules

For each route the search found, before the options are ranked:

1. The buses stay the same. Only the stops where the rider gets on and off may move, to stops where that bus lets people on or off.
2. The first and last stops are chosen from those the planner already allows (walking radius, real walks from OSRM). A stop the rider chose on the map stays.
3. At a change, the two stops are the same one, or a pair the planner already allows walking between.
4. **Least walking wins**; for equal walks, the shorter trip.
5. **The rider can still make it:**
   - *leave at*: leaving is not before the requested time;
   - *arrive by*: arriving is not after the requested time, and leaving is not before now;
   - a route already outside these (a late bus may still save it) must not get worse.
6. **A change never has less spare time than before.**
7. **The whole trip gets at most 2 minutes longer**, from leaving to arriving, over all its moves together (`closer_stop_max_extra_minutes`).
8. **A move must save at least 50 m** (`closer_stop_min_saving_m`), so a trip doesn't get longer for a few steps.

Rule 8 and the "must not get worse" part of rule 5 are my additions.

## How it fits

- A new pure module, `transit/journeys/closer.py`: a found route in, the same route with better stops out. No database, no clock, no requests.
- `plan.py` calls it between the search and `to_journey`, so ranking, live times, on-time figures and the route's colour all use the new stops.
- The API doesn't change, and neither do the assistant or the web app.

**One cost:** a closer stop is usually earlier on the bus's way. A bus running early may have passed it but not the farther stop, and that option is then dropped as "already left".

## Tests

- First stop, change and last stop each move to the closer one; both time types.
- Each rule blocks a move: can't reach it in time, less spare time, over 2 minutes longer in total, under 50 m saved, a stop where the bus doesn't let people on or off, a stop the rider chose.
- A bus that passes the same stop twice; a three-bus trip; a route with nothing to improve comes back unchanged.
- A late bus that can still be caught is not lost because of a move.

**Done when** these and transit's other tests pass, the same 36 trips show no closer stop that the rules allow, and planning is at most 10% slower.

## Results (2026-12-26, laptop, real timetable, estimated walks, no live data)

The same 18 routes at 8:00 and 17:00, *leave at* and *arrive by*: 319 options with 170 changes. "Closer stops left" counts every stop the rules allow (50 m and more), found by a separate check.

| | Before | After |
|---|---|---|
| Closer stops left: first / change / last | 61 / 24 / 19 | 0 / 0 / 0 |
| Average walking per option | 693 m | 648 m |
| Average trip | 30.4 min | 30.4 min |
| One plan, median / p95 | 142 / 343 ms | 142 / 343 ms |

The step itself takes 0.6 ms (p95 2.2 ms).
