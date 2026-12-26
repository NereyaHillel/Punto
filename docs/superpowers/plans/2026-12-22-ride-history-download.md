# Ride history, PR 1 (nightly download) Implementation Plan

> Built inline; no git commands: the owner commits. Rewritten on 2026-12-22, when the download moved from Stride's own times at the stops (`siri_ride_stops`, missing for whole days) to the raw positions.

**Goal:** Every night GitHub Actions saves when each bus in the country was at each stop yesterday to S3, one file per day.

**Architecture:** `stride.py` gets one bulk call, for raw positions. The rules (which days, which trip, when at each stop) sit in `history.py`, files and S3 in `history_store.py`, and the run itself in `download_history.py`. No database.

**Tech Stack:** Python 3.14, httpx, numpy, numba, boto3 (new), GitHub Actions with AWS OIDC, CloudFormation.

**Spec:** docs/superpowers/specs/2026-12-22-ride-history-design.md

## Global Constraints

- `history_parallel` 4 requests at once; an answer of 15,000 rows is cut short by Stride and never saved.
- A day is ready from 06:00 Israel time the next morning; window 30 days; newest first.
- A day exists only once its manifest is written, after its file.
- Only `stride.py` knows Stride; only `gtfs_feed.py` knows the Ministry's file.
- Tests never call Stride, AWS or GitHub. Coverage gate: 100%.
- No AWS keys in GitHub.

## Tasks

- [x] **1. Stride's bulk call** (`stride.py`, `tests/test_stride_bulk.py`): `StrideTooWide(StrideUnavailable)`; `StrideClient.positions_between(since, until, *, starting) -> list[tuple]`.
- [x] **2. The rules** (`history.py`, `tests/test_history_rules.py`): `wanted_days`, `day_bounds`, `clean(rows, day, *, early, longest)`, `Timetable(feed).on(day, *, slack_s).trip(line, start_s)`, `day_table(day, positions, timetable, rules) -> DayTable(csv, n_rows, trips, seen)`.
- [x] **3. Files** (`history_store.py`, `tests/test_history_store.py`): `DirStore`, `S3Store`, `Manifest`.
- [x] **4. The run** (`download_history.py`, `settings.py`, `tests/test_download_history.py`): the spec's "Download" list, and:
  - a run cut off between the file and the manifest finishes the day next time;
  - a broken part file is downloaded again;
  - parts of another block length are never mixed in.
- [x] **5. Workflow, stack, docs**: `history.yml`, `history-probe.yml` (temporary), `deploy/aws.yml`, `check-workflows.py`, README, CLAUDE.md, spec.md §7-8, workflow.md, the stride-api skill.
- [ ] **6. By hand:** the probe on GitHub, the stack, the variables, the merge, then the 30 days (deploy/README.md).
