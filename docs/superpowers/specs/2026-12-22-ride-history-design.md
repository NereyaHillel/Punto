# Ride history in our own database (design)

Replaces the "ask Stride when a card opens" part of [2026-12-08-reliability-design.md](2026-12-08-reliability-design.md). The rules of the figures (30 days, ±5 min, 20 buses, 200 m, hour → day-type fallback, first stop measured at the second) don't change.

Two PRs: `feat/ride-history` (download, nightly) and `feat/ride-history-cards` (import, cards).

## Intent

The rider opens an option card and sees *"on time 62%"* **at once, in milliseconds, with no grey placeholder**. Today the first rider on a line and stop waits 10–30 s, because Punto asks Stride then. Nothing fills the history ahead of time: the 05:30 job loads only the timetable (when buses should come), not the history (when they came).

What the user asked for:
- All 30 days of history in our own database.
- Topped up every night and on every startup, before any rider opens a card.
- The card ready in milliseconds, with its percentage.

## Facts (measured 2026-12-21/22 on live Stride, unless noted)

| What | Result |
|---|---|
| Line 40, one stop, 30 days, as the code does it today | stop id 7.4 s + ride ids 13.4 s + times at the stop 5.2 s = **26 s** |
| Splitting the 30-day ride query into 6 parallel ones | about **2× slower** on 4 of 4 lines: rejected |
| `siri_ride_stops` without a stop filter, 60 or 300 rides | **statement timeout**: always pass stop ids |
| 194 rides × 1 stop / × 10 stops | 2.9 s / 4.8 s: many stops per request is cheap |
| One line, one day: 72 rides × 45 stops | rides 0.4 s, then 7.7 s for 2,790 rows |
| Many lines in one request: 150 rides × 100 stops | works: 3.0 s, 433 rows |
| All rides in Israel, one hour | 4,526–8,398 rows, 4.5–12.6 s: under the 15,000 limit |
| Country (recorded 2026-12-07) | 6,672 lines (`line_ref`), 30,507 stops, 38 stops per trip on average |
| Reading a stored figure (recorded 2026-12-08) | 20–31 ms |
| Raw positions of every bus, one minute in rush hour | 7,300-11,000 rows; four such requests at once 8-11 s |
| Bulk download of this data | none found |

**Stride's own times at the stops have holes, and come late** (2026-12-22, evening). Days on which at least half of the line's buses had one: line 40, 20 of 31; line 6 in Haifa, 15 of 27. The other days had almost none, and the 21st had none at all for either line. **The raw GPS positions of those days are there**: only Stride's calculation of when a bus was at a stop is missing. So we do that calculation ourselves (below).

**Our calculation compared with Stride's, on days when Stride has both** (four lines, 1,690 buses at stops): the same within a minute for 96-100% of them, by line, and one of the 1,690 missing here. The planned times agree within a minute for 1,647 of 1,655.

**The first real day** (Sunday 2026-12-20, from a laptop): 36 minutes to download and about 2 more for the timetable; 11.4 MB; 4.06 million buses at stops in 189,867 rows; a bus seen on 118,923 of the timetable's 119,994 trips (99%). Peak memory while matching: 1.1 GB. Compared with Stride on 85 random lines of that day: Stride had no time for 5,944 of 7,270 buses at stops; where it had one within 200 m, ours was the same within a minute for 98.5% (99.5% within two) after the first stop, and 86% at the first. So 30 days are about **20 hours** and 350 MB.

**The server** (`t3.xlarge`, eu-north-1):
- 50 GiB disk, and the account's policy doesn't allow a bigger one. Free space is **unknown**: the machine was stopped when checked. The timetable takes 1.84 GB, twice that during its nightly swap.
- **It is often off.** The account's `aws-learning-budget-keeper-function` stopped it at 23:01 UTC on 14 and 15 December and at 14:01 UTC on the 16th, and it hasn't run since. Its disk, and the database on it, survive a stop.

**AWS and GitHub:** the account already has the GitHub Actions identity provider (`token.actions.githubusercontent.com`), so a workflow can get AWS access without stored keys. The user's IAM policies allow creating the bucket and the role.

## PR 2: measured, and changed while planning (2026-12-26)

On a laptop, with 30 synthetic days made from the real timetable (203,865 rows a day): 4 s to import a day; 2.65 GB for 30 days with the index; one line and stop read in 18 ms (95% under 39 ms); 30 random pairs in one query in 0.2 s (95% under 0.64 s). The server has 30 GB free.

The first real day (Friday 2026-12-25, 166,188 rows) took 3 s to import and 42 MB. With that one day in, 30 random pairs take 9 ms and one pair 6 ms (95% under 8 ms).

The sections below are the original design. These eight points replace what they say:

1. `stop_stats` and `stop_stats_runs` aren't dropped yet: the old version reads them while the first import runs. A later migration drops them.
2. The 7-day rule for green looks at the newest day in the history, not at when it was imported.
3. Of the timetable only each line's first two stops are needed, and every timetable load stores them (`gtfs.line_first_stops`, migration 010). Worked out per request they took about 1 s for a plan's 30 lines when the timetable wasn't in memory. The usual offsets aren't needed: every stored bus has its planned time.
4. The deploy writes `HISTORY_BUCKET` into transit's `.env` from the GitHub variable.
5. Each card asks for its percentages when it appears, not when it is opened.
6. transit reads the whole history once in the background at start, so the first plan after a boot doesn't wait for the disk (`history_warm_up`).
7. The import runs with a low CPU priority only (`Nice=10`), not a low disk priority.
8. Deploys no longer wait for a timetable load when there is nothing to migrate, and skip `npm ci` when the packages haven't changed.

## Goals

- `GET /v1/reliability` answers in **under 100 ms** on the server (target: 95% of requests), for every line, and never asks Stride.
- The last 30 days are kept: every night adds the days Stride has filled since, with the server on or off.
- After a startup, cards answer in ms from the first request, with the history already on the disk. The missed days follow within minutes.
- No grey placeholder on the card, in any state.

## Non-goals

Trends over time, history longer than 30 days, weather or holiday adjustments, showing the history to riders, changing the colour rules, changing the shape of the API's answer.

## Anti-goals

- Overloading Stride, a free volunteer-run service: more than 4 of our history requests at once.
- Downloading the same 30 days again every night: finished days don't change.
- Importing that slows down trip planning or live buses.
- A percentage from half a day that looks complete.
- A full disk: PostgreSQL stops, and Punto with it.
- AWS keys stored in GitHub.

## Approaches

| | How | Trade-off |
|---|---|---|
| **A. Download nightly on GitHub Actions, keep the days in S3, import on the server (picked by the user)** | One file per day; the server takes the days it lacks | Works with the server off, and startup catches up in minutes. One more moving part, and Actions minutes |
| B. Download on the server | The same loader as a timer there | The server must be on 40 minutes for each day of history, and a startup after missed nights takes hours. Always on is about $125 a month |
| C. Store only computed percentages | Smaller | A sliding 30 days must be downloaded again on every refresh |
| D. Only lines riders searched | Small and quick | The first rider on a new line still waits: fails the goal |
| E. Make the live requests faster | Parallel or smaller requests, compiled code (numba) | The time is Stride's database, not ours: seconds at best |

## Design

```mermaid
flowchart LR
  ST[Stride] -- "yesterday, about 40 min" --> GA[GitHub Actions, nightly]
  GA -- one file per day --> S3[(S3 bucket)]
  S3 -- "missed days: at startup, then every 30 min" --> PG[(Postgres on the server)]
  PG -- ms --> C[card]
```

### Download (PR 1): `python -m transit.download_history`

Needs no database, so it runs the same on GitHub Actions and on a laptop. All Stride URLs and fields stay in `stride.py`.

1. See which of the last `reliability_window_days` (30) full days are missing in S3, **newest first**. A day is taken from 06:00 Israel time the next morning; one asked for by name is refused until its last buses are in (03:00).
2. Read the Ministry's timetable file (through `gtfs_feed.py`): every trip's stops in order, with their planned times. Without it the run fails, and a later night makes the day up.
3. Download **every bus's raw positions** (`siri_vehicle_locations`) of the rides that start on that day, from 15 minutes before midnight until 03:00 the next night. `history_parallel` (**4**) requests at a time, each as long as fits in one answer: about a minute in rush hour, up to 10 minutes at night.
4. Save every half hour of the day as a part file, so a run that is cut off continues where it stopped.
5. When the whole day is there, work out when each bus was at each stop (below), write the day's file and then its manifest. **A day without a manifest doesn't exist for the server.** Delete the parts.

**When a bus was at a stop:**
- A ride's trip is the timetable's trip of the same line with the same start on that weekday (of the timetable period closest to the day), or else the line's nearest one within an hour. A ride with neither is left out: about 1% of rides, lines that left the timetable.
- Each stop is matched to the stretch between two positions that passes closest to it, and the time is interpolated along it. All stops of a trip are matched together in the timetable's order, because many lines pass the same place twice.
- Further than `gps_max_distance_m` (200) counts as not seen. Between two positions more than 5 minutes apart nothing is guessed.
- The planned time is the timetable's.

- **Files:** `days/v1/<date>.r<revision>.csv.gz` (one row per line and stop, ready for PostgreSQL `COPY`) and `days/v1/<date>.json` (row count, trips in the timetable, trips seen, checksum, a revision number).
- **Failures:** two more tries after a pause on transient errors (Stride gives odd HTTP 500s that pass within seconds), none on a statement timeout or a full answer (15,000 rows, so cut short): that request is halved, down to 1 second (on 14 December 2026 the feed got stuck and 15 seconds held too many rows), then its half hour is left for the next run. After 5 failed requests in a row the run fails: Stride is down.
- **A thin day:** if under 25% of the day's trips were seen, the day is published but downloaded again on later nights until it is 3 days old, with a higher revision. Stride may have been down and caught up.
- **Time limit:** a run stops cleanly after `history_max_hours` (**5**); GitHub ends a job at 6.

### The nightly workflow (PR 1): `.github/workflows/history.yml`

- Every day at **04:30 UTC** (06:30 or 07:30 in Israel), and by hand. One run at a time.
- It takes every missing day, so a skipped or failed night is made up by the next one. A failed run shows as failed in GitHub, which emails the owner.
- AWS access through GitHub's identity provider: a role that only this repository's `main` branch can take, and that can only read, write and delete in this bucket.
- **Cost:** about 1,200 minutes a month. Free on a public repository. On a private one it can pass the plan's free minutes: check the plan first.
- GitHub turns off scheduled workflows on a public repository after 60 days without activity, and may start them late.

### AWS (PR 1): `deploy/aws.yml`

- A private bucket: encrypted, no public access, files deleted after 40 days, kept if the stack is deleted. Expected size about 450 MB: cents a month.
- The workflow's role (above). The existing identity provider is only referenced, never changed.
- `punto-ec2-role` may list and read the bucket. This changes only an inline policy; the change set must show no replacement of `PuntoInstance`.

### Storage (PR 2): migration `009_ride_history.sql`

One row per line, stop and day, holding that day's buses as arrays. One row per bus would be about 120 million rows and roughly 10 GB; this is about 6 million rows and an estimated **2 GB**.

- `ride_history (line_ref int, stop_code int, day date, start_min smallint[], observed_s int[], planned_s int[])`, primary key `(line_ref, stop_code, day)`, partitioned by day so an old day is dropped at once. For each bus: the ride's scheduled start (minutes after local midnight of `day`), when it was seen at the stop and when it was planned there, both in seconds after that start.
- `day` is the local calendar day of the ride's scheduled start.
- One entry per ride that was seen at the stop: its first visit. The distance rule is fixed when downloading; the others (±5 min, 20 buses, 90 min maximum delay) stay settings applied when reading.
- `history_days (day date primary key, revision int, n_rows int, imported_at timestamptz)`: the days in the database.

A stop is its sign `code`, as everywhere outside the `gtfs` schema.

### Import (PR 2): `python -m transit.import_history`

`punto-history.service` with a timer: **at every boot**, then every 30 minutes. `setup.sh` and `deploy.yml` install and enable both.

1. Read the manifests; take the days that are missing here or have a higher revision, newest first.
2. Download, check the checksum, and import each day in one transaction. A half-imported day is never visible.
3. Drop days older than the 30-day window, **but never go below 30 days because new ones are late**: an old day goes only when a newer one has replaced it. `reliability_colour_max_age_days` (7) already keeps old history from turning a bus green.

- Expected: about a minute per day (to be measured).
- It stops with a clear log line when the disk has under `history_min_free_gb` (**8**) free. A PostgreSQL advisory lock keeps it to one run at a time. Low CPU and disk priority.
- On a developer's machine: the same command by hand.

### Reading (PR 2): `reliability.py`

- `ReliabilityService.get(line, stop)` reads the pair's rows (up to 30, by primary key) and runs the existing `observations` and `aggregate` on them. Status `ready`; `window` is the first and last imported day; `computed_at` is the newest `imported_at`.
- Few or no buses, or a line Stride doesn't have: `ready` with "not enough data", as today.
- Under `history_min_days` (**7**) days in the database: `unavailable`. That can only happen on a new machine before its first import.
- The line's timetable facts (which stop to measure at, the usual offset per start time) are kept in memory per line until the timetable changes. Computed figures are kept per line and stop until a new day is imported, up to `history_cache_entries` (**5,000**).
- **Ready before the tap:** making a trip plan already judges every option's colour from the same figures, so all of them are in memory before a card is opened.
- `usable_figure` (the card's colour, arrivals, change risk) uses the same source. **Cards can therefore be green before anyone opens them.**
- **Removed:** the background jobs that ask Stride per line and stop, `stop_history`, their settings, and the tables `stop_stats` and `stop_stats_runs`. `calculating` stays in the API contract, so nothing breaks, but is never sent.

### Web (PR 2)

`OnTime` has no grey bar. For the milliseconds the request takes, the line is blank but keeps its height, so nothing jumps. The polling for `calculating` goes.

### Settings (new)

`history_bucket` (no default; unset = no import), `history_parallel` 4, `history_max_hours` 5, `history_ready_hour` 6, `history_block_minutes` 30, `history_answer_rows` 10000, `history_slice_max_minutes` 10, `history_early_minutes` 15, `history_tail_hours` 3, `history_max_gap_minutes` 5, `history_start_slack_minutes` 60, `history_thin_share` 0.25, `history_thin_days` 3, `history_min_days` 7, `history_min_free_gb` 8, `history_cache_entries` 5000.

### Documents to change in the PRs

- `docs/spec.md`: §3 (history stored for 30 days for every line, not results for 1 day on expanding), §5 (the skeleton edge case goes), §6 (the tables), §7 (the bucket, the workflow, the timer), §8 (the nightly workflow), §9 (tests), §10 (the "< 10 s the first time" line goes).
- `docs/workflow.md`: a new step. `CLAUDE.md`: the two commands. `deploy/README.md`: the bucket, the role, the one-time steps. The `stride-api` skill: the new recipe and measurements.

## Tests

No test calls Stride, AWS or GitHub.

- **Figures:** the same buses give the same cells through download, import and read as through the rules directly. They differ a little from the old path's: more days have data, and the times are more exact.
- **Stride client:** positions parsed, broken rows skipped, a full answer and a statement timeout both "too wide".
- **When a bus was at a stop:** between two positions, a long gap, one position only, too far, a line that passes a stop twice, past midnight, daylight saving; the trip with the same start, the nearest one, another week's timetable.
- **Download:** newest day first; today never taken; the whole day asked for without a hole; longer requests in quiet hours and shorter in busy ones; continues from its parts after being cut off, with no duplicates; no manifest until the day is whole; a skipped night made up; a thin day downloaded again, then left alone; ends after 5 failures in a row; stops at the time limit; with nothing missing, no Stride request.
- **Import:** missed days, newest first; a higher revision replaces the day; a bad checksum or a cut-off import changes nothing; old days dropped only when replaced; the disk guard; the lock.
- **Reading:** never a Stride request; a line that runs twice a week, and one with no rides; a new day refreshes the memory; past midnight and daylight-saving days; first stop measured at the second.
- **Web:** no loading animation on the card in any state.
- **Workflow and stack:** `deploy/check.sh` covers the new workflow, units and template.

**By hand, recorded here afterwards:** time and size of one real day; import time per day; free disk before and after; response times for 50 random line and stop pairs on the server; line 40 at stop 21426 compared with the old path (close, not identical).

## Rollout

No rider sees a half-filled history: the cards change only after all 30 days are in.

1. **First, two checks:** one real day downloaded **from GitHub Actions**, to confirm that Stride and the Ministry's file answer GitHub's machines, and to measure time and size. GitHub starts a workflow by hand only once it is on `main`, so on the branch a temporary `push` trigger runs it and keeps the file as a build artifact, without AWS. Over 3 hours or 200 MB: stop and come back to this design.
2. Apply the stack change (change set first) and merge PR 1. The nightly runs start.
3. **Fill the other 29 days:** by starting the workflow by hand several times, or by running the same command on a laptop, which uses no Actions minutes. About 20 hours in total: 7-8 days in each 5-hour run.
4. Start the server and check free space (`df -h /`). Under 12 GB: bring the numbers to the user before going on. The first option then is a shorter window; removing other data is the user's decision.
5. With a manifest for every day more than 3 days old, merge PR 2. In its deploy, the import runs **before** transit restarts, so the first card opened has its figures. The first import may take about 30 minutes, so `deploy.yml`'s limit goes from 20 to 60 minutes. If the import fails, the deploy stops there and the old version keeps running.

## Limits to know

- A line with under 20 buses for the hour, and for the whole day type, still says "not enough data" instead of a percentage (mostly Friday, Saturday and rare lines). That is the existing rule, not missing history.
- Days on which Stride itself received nothing stay empty.
- The 30 days filled at the start use today's timetable for the planned times, also for days before a change of timetable. From then on each night uses that day's own.
- The first stop's time isn't exact: a bus waits there. That is why a line is measured at its second stop, as today.

## Left to the builder

Module and function names, the layout of the part files, the exact SQL, how the caches are built, log wording.
