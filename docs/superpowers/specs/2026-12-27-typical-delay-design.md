# Typical delay: arrival times that expect the usual traffic

**Status:** approved and built 2026-12-27. Branch `feat/typical-delay` (transit only). Changes the ETA rule in [spec §3](../../spec.md).

## Intent

Today a bus that is 3 minutes late now is expected to be 3 minutes late at the rider's stop. Buses usually lose more time on the way, most of all in rush hour, so riders are told a time that is too early. The ride history already knows how much each line usually loses. Use it.

Measured by replaying real rides of 22-24 December (a third of the lines, about 255,000 arrivals), with typical delays from seven earlier Sunday-Thursday days. The bus is 10 minutes away and its GPS is 15 minutes old:

| Arrived within 5 minutes of our prediction | Now | With the typical delay, per hour |
|---|---|---|
| Morning rush (7:00-8:59) | 31% | 69% |
| Afternoon rush (15:00-18:59) | 22% | 69% |
| Other hours | 43% | 75% |

## Goals

- A bus seen by GPS gets a more accurate time at the rider's stop, at every hour.
- Few riders miss a bus because it came earlier than we said.
- The card, the plan, the live check and the trip screen show the same time for the same bus.

## Not goals

- Buses without GPS: they keep the timetable's time. (The same idea took them from 18% to 50%; a later step.)
- The colour rules and the 15-minute GPS limit. They come next, once this is measured.
- Showing a range ("8-12 minutes"), today's traffic, weather or machine learning.

## Approaches

1. **Add the typical loss between the bus and the stop (chosen).** Uses figures we already compute, and is easy to explain and check.
2. **Always add a fixed number of minutes.** Simpler, but lines and hours differ too much.
3. **Train a prediction model.** Could be more accurate, but needs more history, training and monitoring. Approach 1 is the baseline it would have to beat.

## The rules

1. **Expected delay at the stop = the bus's delay now + 75% of the typical loss.** The typical loss is the line's median delay at the rider's stop, minus its median delay where the bus was seen (between two stops: in proportion to the way between them). It can be negative: some lines catch up.
2. **Why 75%:** it is the safety margin (`eta_typical_loss_share`). A bus that comes more than 2 minutes before our time may be missed:

   | Bus 10 minutes away, GPS 15 minutes old | Within 5 minutes | More than 2 minutes early |
   |---|---|---|
   | Now | 36% | 8% |
   | 50% of the loss | 62% | 12% |
   | **75% of the loss** | **71%** | **18%** |
   | All of the loss | 73% | 28% |

3. **Rush hour:** the medians are for the day type (Sun-Thu / Fri / Sat) and the hour, as on the card. With fewer than 20 buses in that hour at either stop, both use the whole day type, so an hour is never compared with a day. About half the arrivals had enough buses in their own hour with seven days of history; 30 days will cover more.
4. **No figures, or history that ended more than 7 days ago:** the delay stays as it is now.
5. **Each stop gets its own expected delay.** A route's boarding stop, its last stop and every stop on the trip screen can differ, so whether a change still works uses the delay at the stop where the rider gets off.
6. **What the rider sees:** the minutes and the lateness beside them are those expected at the rider's stop, so timetable + lateness = the time shown. On the trip screen, the bus's own lateness stays its lateness now.
7. The API's fields don't change.
8. **A bus the rider is already on counts for the change ahead**, by its expected delay where they get off, however long the ride. Once that bus has reached the stop, the change is behind them and its delay no longer counts. (Before, a bus that had passed the boarding stop counted as on time.)
9. **On the map** the bus moves by the expected times, never backwards and never behind its last GPS point.
10. **On the trip screen a stop is never expected before the one ahead of it on the way.** A stop with too little history can therefore show a slightly later time there than on its card.
11. **A bus still waiting at its first stop is never expected before the timetable**, even on a line that usually catches up.

## Where

One new module in transit holds the rule. `live.py` (cards), `planner_live.py` (plans and checks) and `tracking.py` (the trip screen) all call it instead of adding `delay_s` themselves. The medians come from `ReliabilityService.reports`, all in one read.

## Known limits

- **Hourly figures aren't always better.** Where the hour had enough buses, they beat whole-day figures in the afternoon rush (76% against 66%) but not in the morning (68% against 72%). Measure again with 30 days, and choose then.
- The replay covers three December weekdays. It doesn't cover Fridays, Saturdays or holidays.
- It worked out each bus's delay from the times it passed stops, not from single GPS points as the live app does.

## Tests

- A bus that loses time on the way, one that catches up, and one between two stops.
- Too few buses in the hour at one stop: both use the whole day.
- No history or old history: today's result, unchanged.
- The card, the plan, the check and the trip screen agree on one bus.
- A change that works by the delay now but not by the expected delay is shown as broken.

## Done when

- The replay, run again with the real code on days it didn't learn from, gives at least 65% within 5 minutes and at most 20% more than 2 minutes early (bus 10 minutes away, GPS 15 minutes old, all lines), and beats today's rule in both rush hours.
- Planning stays about as fast: median 142 ms and p95 343 ms before, on the same measurement.
- All transit tests pass, and spec §3 describes the new rule.

## Results (2026-12-27)

`python -m transit.replay_eta`, the built code, 400 lines, learned from seven days (9-21 December) and tested on 22-24 December. The bus is 10 minutes away, its GPS 15 minutes old, 12,000 arrivals:

| | Within 5 minutes: before | after | Over 2 minutes early: before | after |
|---|---|---|---|---|
| All hours | 36% | 73% | 5% | 17% |
| 7:00-8:59 | 30% | 69% | 3% | 12% |
| 15:00-18:59 | 17% | 63% | 3% | 6% |
| The rest | 44% | 77% | 7% | 23% |

Planning with about 9 live buses per plan: median 98 ms before and 99 ms after, p95 202 ms and 215 ms (local, one day of history in the database; the server has more).
