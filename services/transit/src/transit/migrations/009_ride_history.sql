-- When each bus was at each stop, 30 days
-- (docs/superpowers/specs/2026-12-22-ride-history-design.md). import_history.py adds a
-- partition per day and drops the oldest.
-- One row per line, stop and day; a bus is one place in the three lists.
CREATE TABLE ride_history (
    line_ref INTEGER NOT NULL,
    stop_code INTEGER NOT NULL,          -- the stop's sign code
    day DATE NOT NULL,                   -- the local day the rides started on
    start_min SMALLINT[] NOT NULL,       -- the ride's scheduled start, minutes after midnight
    observed_s INTEGER[] NOT NULL,       -- when it was seen at the stop, seconds after its start
    planned_s INTEGER[] NOT NULL,        -- when it was planned there, seconds after its start
    CONSTRAINT pk_ride_history PRIMARY KEY (line_ref, stop_code, day)
) PARTITION BY RANGE (day);

-- The days that are in ride_history.
CREATE TABLE history_days (
    day DATE NOT NULL,
    revision INTEGER NOT NULL,           -- of the day's file: a higher one replaces it
    n_rows INTEGER NOT NULL,
    imported_at TIMESTAMP WITH TIME ZONE NOT NULL,
    CONSTRAINT pk_history_days PRIMARY KEY (day)
);

-- stop_stats and stop_stats_runs are no longer used. They are not dropped here: the version
-- before this one still reads them while the first import runs.
