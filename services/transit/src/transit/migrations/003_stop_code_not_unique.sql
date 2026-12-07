-- Stop codes are not unique in the real feed: a central station's platforms are
-- separate GTFS stops sharing one sign code (e.g. 4170, Jerusalem Central Station
-- floor 3: 39 platform stops; 122 shared codes among stops buses use, 2026-12-07).
-- The code stays the public stop id and names a boarding place, which may have
-- several platforms; it is indexed, not unique.
ALTER TABLE gtfs.stops DROP CONSTRAINT uq_stops_code;
CREATE INDEX ix_stops_code ON gtfs.stops (code);
