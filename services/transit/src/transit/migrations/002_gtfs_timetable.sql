-- Bus timetable from the Ministry of Transport GTFS file (step 2 design:
-- docs/superpowers/specs/2026-12-07-timetable-load-design.md).
-- Replaces step 1's public stops/routes/trips/stop_times (never filled).
-- The loader rebuilds these tables in schema gtfs_new with LIKE ... INCLUDING ALL
-- and swaps it in, so this file is the only definition of their shape.
-- No foreign keys: each load is one consistent set, checked by the loader.

DROP TABLE public.stop_times;
DROP TABLE public.trips;
DROP TABLE public.routes;
DROP TABLE public.stops;

CREATE SCHEMA gtfs;

CREATE TABLE gtfs.routes (
    line_ref INTEGER NOT NULL,          -- GTFS route_id = Stride line_ref
    agency_id INTEGER NOT NULL,
    short_name TEXT NOT NULL,           -- the public line number
    long_name TEXT NOT NULL,
    CONSTRAINT pk_routes PRIMARY KEY (line_ref)
);

CREATE TABLE gtfs.stops (
    id INTEGER NOT NULL,                -- GTFS stop_id: joins inside gtfs only
    code INTEGER NOT NULL,              -- the code on the sign: the public stop id
    name TEXT NOT NULL,
    lat DOUBLE PRECISION NOT NULL,
    lon DOUBLE PRECISION NOT NULL,
    CONSTRAINT pk_stops PRIMARY KEY (id),
    CONSTRAINT uq_stops_code UNIQUE (code)
);

CREATE TABLE gtfs.calendar (
    service_id INTEGER NOT NULL,
    sun BOOLEAN NOT NULL,
    mon BOOLEAN NOT NULL,
    tue BOOLEAN NOT NULL,
    wed BOOLEAN NOT NULL,
    thu BOOLEAN NOT NULL,
    fri BOOLEAN NOT NULL,
    sat BOOLEAN NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    CONSTRAINT pk_calendar PRIMARY KEY (service_id)
);

CREATE TABLE gtfs.trips (
    id TEXT NOT NULL,                   -- GTFS trip_id
    line_ref INTEGER NOT NULL,
    service_id INTEGER NOT NULL,
    headsign TEXT NOT NULL,
    direction_id SMALLINT,
    CONSTRAINT pk_trips PRIMARY KEY (id)
);
CREATE INDEX ix_trips_line_ref ON gtfs.trips (line_ref);

-- Times: seconds since the service day's midnight, local time; may exceed 86400.
CREATE TABLE gtfs.stop_times (
    trip_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    stop_id INTEGER NOT NULL,
    arrival_s INTEGER NOT NULL,
    departure_s INTEGER NOT NULL,
    pickup_type SMALLINT NOT NULL,
    drop_off_type SMALLINT NOT NULL,
    CONSTRAINT pk_stop_times PRIMARY KEY (trip_id, seq)
);
CREATE INDEX ix_stop_times_stop_id_departure_s ON gtfs.stop_times (stop_id, departure_s);

-- The loaded feed: 0 or 1 row.
CREATE TABLE gtfs.feed (
    last_modified TIMESTAMPTZ,
    loaded_at TIMESTAMPTZ NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    n_routes INTEGER NOT NULL,
    n_stops INTEGER NOT NULL,
    n_trips INTEGER NOT NULL,
    n_stop_times INTEGER NOT NULL
);
