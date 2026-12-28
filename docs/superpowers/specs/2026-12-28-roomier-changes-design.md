# Roomier changes: a bus you can catch

**Status:** built 2026-12-28, waiting for review. Transit only. Adds a step to section 4 of the [transfers design](2026-12-09-transfers-design.md).

## Intent

The search takes the first bus that a change can catch, and 3 spare minutes after the walk are enough for it (`transfer_min_slack_minutes`). So the changes it finds are as tight as the timetable allows, and many are red: the first line is usually later than that. The same lines with the next bus are often fine, but were never offered.

A rider who misses the change waits for that next bus anyway. So the later arrival is the honest one, and the first bus stays the same: if it is on time, the rider can still catch the earlier connection.

## The rules

After the options are chosen and the figures are read:

1. Only an option with a change that is `likely_miss` is looked at. `safe`, `tight` and `unknown` stay as they are.
2. Same lines, same stops. After each change the rider takes the first bus that leaves enough time. For *arrive by* it is the other way round: an earlier bus before the change, so the arrival holds.
3. Enough time is the incoming line's bad-day (p90) delay. If that makes the trip too long, its median delay: the change is then tight, not red. Without figures, `transfer_tight_minutes`.
4. The safer route **replaces** the red one if the trip gets at most `transfer_safer_max_extra_minutes` (20) longer: a later arrival, or an earlier start for *arrive by*. Otherwise the red one stays, with its reason.
5. The options are then sorted again as the rider asked.

## Not goals

- No more red or orange routes. A line that is always very late, a rare next bus, or a first bus whose time can't be counted on still show.
- `tight` changes. In the measured plans the next bus always came more than 5 minutes after the first, so 5 more minutes would change nothing. A larger limit is a separate decision.
- Another variant of the line that also passes the stop. Only buses on the same route pattern are looked at.
- The next departure shown when there is no service in the window.

## Approaches

1. **After choosing, for the red ones only (chosen).** The figures are known by then, and at most five routes are looked at.
2. **Raise the 3-minute minimum.** Simple, but it also throws away short changes from lines that are always on time.
3. **Add the next bus to every route the search found.** The rules that choose don't know the lines' delays, so they couldn't tell which one to keep, and every plan would do the work.

## Where

- `journeys/roomier.py`, a new pure module: a found route in, the same route with roomier changes out.
- `journeys/trust.py`: `room_needed`, beside the rule it must satisfy.
- `journeys/plan.py` puts them together. The API doesn't change.

## Results (2026-12-28)

The real timetable, 96 plans in the Tel Aviv area on a Monday (24 pairs; leaving at 8:00, 13:00 and 18:00, arriving by 9:00), no live data. The ride history wasn't available, so every line got the **same assumed delay**: these numbers show the size of the effect, not the real share of colours.

43% of the options with a change have exactly 3 spare minutes at their tightest change, and 76% have 5 or less.

| Assumed delay (median / p90) | | Likely missed | Tight | Safe |
|---|---|---|---|---|
| 4 / 10 minutes | before | 43% | 54% | 4% |
| | **after** | **7%** | 59% | **35%** |
| 2 / 6 minutes | before and after | 0% | 76% | 24% |

Planning time (local, the same 96 plans, twice each): median 78-89 ms before and 80-92 ms after, p95 275-286 ms and 263-293 ms. No measurable difference.
