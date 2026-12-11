-- Towns in the place search (place-choice design, 2026-12-11): a town matches by its
-- name in the timetable (city_he / city_en), like stop names.
CREATE INDEX ix_stops_city_he_trgm ON gtfs.stops USING gin (city_he gin_trgm_ops);
CREATE INDEX ix_stops_city_en_trgm ON gtfs.stops USING gin (city_en gin_trgm_ops);
