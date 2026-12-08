-- Road routes (step 7 design: docs/superpowers/specs/2026-12-08-trip-tracking-design.md).
-- One row per shape, its points in order. Empty until the next timetable load.
CREATE TABLE gtfs.shapes (
    id TEXT NOT NULL,                   -- GTFS shape_id
    lats REAL[] NOT NULL,               -- REAL: ~0.4 m here, half the size of DOUBLE
    lons REAL[] NOT NULL,
    CONSTRAINT pk_shapes PRIMARY KEY (id)
);

ALTER TABLE gtfs.trips ADD COLUMN shape_id TEXT;
