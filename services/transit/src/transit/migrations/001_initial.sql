-- transit's tables (spec §6). Times are timestamptz (UTC); delays in seconds.
-- Stops are keyed by the stop code on the sign (Stride's stop ids change daily).
-- Never edit this file once applied anywhere: add 002_*.sql instead.

CREATE TABLE stops (
    id INTEGER NOT NULL,
    name TEXT NOT NULL,
    lat FLOAT NOT NULL,
    lon FLOAT NOT NULL,
    CONSTRAINT pk_stops PRIMARY KEY (id)
);

CREATE TABLE routes (
    id SERIAL NOT NULL,
    line_ref INTEGER NOT NULL,
    short_name TEXT NOT NULL,
    CONSTRAINT pk_routes PRIMARY KEY (id),
    CONSTRAINT uq_routes_line_ref UNIQUE (line_ref)
);

CREATE TABLE trips (
    id SERIAL NOT NULL,
    route_id INTEGER NOT NULL,
    service_date DATE NOT NULL,
    start_time TIMESTAMP WITH TIME ZONE NOT NULL,
    CONSTRAINT pk_trips PRIMARY KEY (id),
    CONSTRAINT fk_trips_route_id_routes FOREIGN KEY (route_id) REFERENCES routes (id),
    CONSTRAINT uq_trips_route_id_start_time UNIQUE (route_id, start_time)
);

CREATE TABLE stop_times (
    trip_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    stop_id INTEGER NOT NULL,
    scheduled_time TIMESTAMP WITH TIME ZONE NOT NULL,
    CONSTRAINT pk_stop_times PRIMARY KEY (trip_id, seq),
    CONSTRAINT fk_stop_times_stop_id_stops FOREIGN KEY (stop_id) REFERENCES stops (id),
    CONSTRAINT fk_stop_times_trip_id_trips FOREIGN KEY (trip_id) REFERENCES trips (id) ON DELETE CASCADE
);

CREATE INDEX ix_stop_times_stop_id_scheduled_time ON stop_times (stop_id, scheduled_time);

CREATE TABLE stop_stats (
    line_ref INTEGER NOT NULL,
    stop_id INTEGER NOT NULL,
    hour SMALLINT NOT NULL,
    day_type TEXT NOT NULL,
    on_time_pct FLOAT,
    median_delay_s INTEGER,
    p90_delay_s INTEGER,
    n_buses INTEGER NOT NULL,
    computed_at TIMESTAMP WITH TIME ZONE NOT NULL,
    CONSTRAINT pk_stop_stats PRIMARY KEY (line_ref, stop_id, hour, day_type),
    CONSTRAINT ck_stop_stats_day_type CHECK (day_type IN ('sun_thu', 'fri', 'sat')),
    CONSTRAINT ck_stop_stats_hour CHECK (hour BETWEEN 0 AND 23)
);
