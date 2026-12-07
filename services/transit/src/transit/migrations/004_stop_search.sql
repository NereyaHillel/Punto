-- Stop search (step 3 design: docs/superpowers/specs/2026-12-07-stop-search-design.md).
-- pg_trgm is a trusted extension: the database owner can create it.
-- The database must use a UTF-8 locale (C.UTF-8 or *.UTF-8) for Hebrew trigrams.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- From translations.txt (English) and stop_desc ("... עיר: <city> ..."); NULL when missing.
ALTER TABLE gtfs.stops
    ADD COLUMN name_en TEXT,
    ADD COLUMN city_he TEXT,
    ADD COLUMN city_en TEXT;

CREATE INDEX ix_stops_name_trgm ON gtfs.stops USING gin (name gin_trgm_ops);
CREATE INDEX ix_stops_name_en_trgm ON gtfs.stops USING gin (name_en gin_trgm_ops);
CREATE INDEX ix_stops_lat_lon ON gtfs.stops (lat, lon);
