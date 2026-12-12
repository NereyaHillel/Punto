-- Real change walks (walking-routes design, 2026-12-12): the walking distance between
-- stops close enough to change at, computed by `python -m transit.load_footpaths` from our
-- OSRM. Keyed by GTFS stop_id, so the rows belong to one feed: footpaths_run says which.
-- Every footpath the planner uses is here; a close pair that's missing was dropped on
-- purpose (its real walk is too long). `real` is false where OSRM had no answer and the
-- straight-line estimate was kept.
CREATE SCHEMA walking;

CREATE TABLE walking.footpaths (
    from_stop integer NOT NULL,
    to_stop integer NOT NULL,
    distance_m integer NOT NULL,
    real boolean NOT NULL,
    PRIMARY KEY (from_stop, to_stop)
);

-- One row: the feed (gtfs.feed.loaded_at) and OSRM build the footpaths were computed for.
CREATE TABLE walking.footpaths_run (
    feed_loaded_at timestamptz NOT NULL,
    computed_at timestamptz NOT NULL,
    osrm_build text
);
