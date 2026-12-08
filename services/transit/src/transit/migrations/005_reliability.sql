-- Reliability (step 6 design: docs/superpowers/specs/2026-12-08-reliability-design.md).
-- stop_stats.hour = -1 holds a whole day type (the fallback when an hour has too few buses).
ALTER TABLE stop_stats DROP CONSTRAINT ck_stop_stats_hour;
ALTER TABLE stop_stats ADD CONSTRAINT ck_stop_stats_hour CHECK (hour BETWEEN -1 AND 23);

-- That a line + stop was computed, even when nothing was usable (so it isn't redone
-- on every request).
CREATE TABLE stop_stats_runs (
    line_ref INTEGER NOT NULL,
    stop_id INTEGER NOT NULL,            -- the stop's sign code, as in stop_stats
    computed_at TIMESTAMP WITH TIME ZONE NOT NULL,
    window_from DATE NOT NULL,
    window_to DATE NOT NULL,
    CONSTRAINT pk_stop_stats_runs PRIMARY KEY (line_ref, stop_id)
);
