# Colour rules: green means our time is usually right

**Status:** approved and built 2026-12-27, with a limit of 20 (see "Decision"). Suggested branch: `feat/colour-rules`. Changes the colour table in [spec §3](../../spec.md); builds on the [typical delay](2026-12-27-typical-delay-design.md).

## Intent

Green should tell the rider "you can count on the time you see". Today it asks something else: does the line keep to its **timetable**? A line that is always 10 minutes late is never green, although we now expect those 10 minutes and usually get its time right. At the same time a bus 20 minutes away can be green, although our time is then right only two times in three.

"Right" here means that the bus came within 5 minutes of the time we showed.

## What past rides show

Learned from seven days (9-21 December), tested on 22-24 December, a third of the lines, with the typical-delay rule. A line is **steady** at a stop when at least 70% of its past buses came within 5 minutes of its *usual* delay there, whatever that delay is.

**1. Steady lines are as predictable as lines that are on time, and there are more of them.** 63% of buses at stops belong to a steady line; 39% to a line that is on time at least 70% of the time. Almost every on-time line is also steady (all but 0.7% of buses).

**2. What decides is how long ago we saw the bus plus how far it still has to go.** A position from 15 minutes ago for a bus 5 minutes away is about as good as one from 5 minutes ago for a bus 15 minutes away.

| GPS age + minutes until the bus | Steady line: our time was right | Other lines |
|---|---|---|
| Up to 10 | 98% | 95% |
| 10-15 | 94% | 88% |
| 15-20 | 88% | 79% |
| **20-25** | **82%** | 72% |
| 25-30 | 75% | 66% |
| 30-35 | 67% | 59% |

**3. Together they give more greens that are just as right.** Buses 3-20 minutes away, by how old the GPS is:

| | GPS 14 min old: green | right | GPS 17 min old: green | right |
|---|---|---|---|---|
| Today's rule | 8% | 87% | none | - |
| **Steady, sum up to 25** | **24%** | **87%** | **18%** | **85%** |
| Steady, sum up to 30 | 28% | 85% | 24% | 83% |
| Steady, GPS up to 20 min, any distance | 31% | 84% | 31% | 79% |

## Goals

- Green is right at least 8 times in 10, also for the weakest greens.
- About three times as many greens as today (the result: 1.7 times) when Stride's positions are 14 minutes old, and still some when they are 17.
- One line on the card says why a route isn't green, in words that fit the new rule.

## Not goals

- Better arrival times. Only the colour changes, never the minutes.
- Buses without GPS. They stay as they are, so a trip planned well ahead still can't be green.
- The rules for changes between buses, and every red rule.

## Approaches

1. **Steady line, and GPS age + minutes until the bus up to a limit (chosen).** Two facts, both from data we already have, and easy to explain.
2. **Keep today's rule and only allow GPS up to 20 minutes old.** The smallest change, but always-late lines stay orange and far-away buses still turn green too easily.
3. **Work out every night how often our prediction was right, for each line, stop and hour.** The most direct answer, but it adds a heavy nightly job and new tables. Worth it only if approach 1 turns out not to be good enough.

## The rules

1. **The first bus is green** when all three are true:
   - it has a GPS position we use today (at most 25 minutes old);
   - its GPS age + the minutes until it reaches the rider's stop is **at most 20** (`green_max_minutes`);
   - its line is steady at that stop: **at least 70%** (`steady_pct_green`) of past buses came within 5 minutes of the line's median delay.
2. **Steadiness uses the same history as the on-time %:** the rider's hour and day type if it has 20 buses, else the whole day type. No figure, or history that ended more than 7 days ago: not green.
3. **Later buses on a route keep today's rule** (on time at least 70% at their boarding stop). Their time usually comes from the timetable, so keeping to the timetable is what matters.
4. **Changes keep today's rule:** green needs more slack than the first line's bad-day delay.
5. **The colour changes as the bus comes closer.** A route can start orange because its bus is far and turn green on the next live check.
6. **The card and the stop's bus list use the same rule** for the same bus. In the bus list red still means no GPS, or GPS older than 25 minutes.
7. **The on-time % stays on the card.** It answers another question: does the line keep to its timetable? A green route can therefore show a low on-time %. The delay beside the minutes explains it.
8. **The circle beside the minutes doesn't change.** It shows how old the position is, so a green route can have a half circle (GPS over 15 minutes old).

## What the rider reads

The first reason that applies, after the red reasons and the ones about changes:

| Why it isn't green | Hebrew | English |
|---|---|---|
| The line isn't steady | זמני ההגעה של קו 85 בתחנה הגפן משתנים מנסיעה לנסיעה. | Line 85's arrival times at HaGefen vary from trip to trip. |
| Too far for its GPS age, and the way left is the longer part | האוטובוס הראשון עוד רחוק. הזמן יהיה מדויק יותר כשיתקרב. | The first bus is still far away. Its time will be more accurate as it gets closer. |
| Too far for its GPS age, and the age is the longer part | האוטובוס הראשון נראה לאחרונה לפני 14 דק'. | The first bus was last seen 14 minutes ago. |
| Not seen yet, no history, live data down, a later line often off its timetable | as today | as today |

## Where

- **transit:** the steady % is worked out beside the on-time % in `reliability.py`. `live.py` (bus list) and `journeys/trust.py` (routes) ask one shared function. Two new settings and two new reasons (`line_varies`, `bus_far`).
- **web and assistant:** the two new sentences.
- **API:** only additions: the two reasons, and the two limits in `colour_rule`. `gps_fresh_min` and `on_time_pct_green` stay, for the circle and for later buses.
- **spec §3:** the colour table.

## Known limits

- The test covers three December weekdays, no Fridays, Saturdays or holidays, and only stops at least 23-40 minutes into a ride. Real shares of green will differ.
- It knows only buses that came. A bus that breaks down after we saw it isn't counted.
- About 10% of the greens came more than 2 minutes before our time, as with today's rule (11%).

## Tests

- Always 10 minutes late, but steady: green. On time on average, but scattered: orange, "arrival times vary".
- The sum of GPS age and minutes just under, at and over 20.
- Too few buses in the hour: the whole day type decides. No history or old history: never green.
- A later bus on the route still needs its on-time %.
- The bus list and the route give the same first bus the same colour.
- Every reason has a sentence in Hebrew and English.

## Done when

- `replay_eta`, extended with the colour and run on days it didn't learn from, shows greens right at least 80% of the time in the last 5 minutes before the limit and at least 85% overall (GPS 14 minutes old), and at least twice as many greens as today.
- Planning stays as fast as now, all checks pass with 100% coverage, and spec §3 describes the new rules.
- On the live site, a weekday sample of routes shows some green ones.

## Decision: the limit is 20

The design was approved with 25. The replay with the built code then showed that the first estimate (the tables in "What past rides show") was too good. It stood a fixed time before each bus *really* came. A rider looks at any moment, and sees only our time. Measured that way, 25 missed two targets, so the limit became **20** (2026-12-27).

## Results (2026-12-27)

The built code, 400 lines, learned from seven days (9-21 December) and tested on 22-24 December. Buses shown up to 20 minutes away, looked at in random moments. "Weakest" are the greens within 5 minutes of the limit.

| | GPS 14 min old: green | right | weakest right | GPS 17 min old: green | right |
|---|---|---|---|---|---|
| Before | 10% | 84% | - | none | - |
| **Limit 20 (built)** | **17%** | **85%** | **84%** | **8%** | **85%** |
| Limit 22 | 21% | 84% | 82% | 13% | 83% |
| Limit 25 | 26% | 83% | 78% | 18% | 81% |

- The accuracy targets are met. The number of greens is 1.7 times the old one with GPS 14 minutes old, not twice.
- With GPS 20 minutes old almost nothing is green, so when Stride runs very late there are few greens. The limit is one setting (`green_max_minutes`).
