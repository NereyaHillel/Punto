-- The first two stops of each line's trips, and how many trips start that way: a line's
-- history at its first stop is measured at the second (reliability.py). Filled by every
-- timetable load (timetable.py): worked out per request it took over a second from the disk.
CREATE TABLE gtfs.line_first_stops (
    line_ref INTEGER NOT NULL,
    first_code INTEGER NOT NULL,         -- sign codes
    second_code INTEGER NOT NULL,
    n_trips INTEGER NOT NULL,
    CONSTRAINT pk_line_first_stops PRIMARY KEY (line_ref, first_code, second_code)
);

-- The timetable that is loaded now.
INSERT INTO gtfs.line_first_stops
SELECT t.line_ref, a.code, b.code, count(*)
FROM gtfs.trips t
CROSS JOIN LATERAL (
    SELECT array_agg(c.stop_id ORDER BY c.seq) AS stops
    FROM (SELECT stop_id, seq FROM gtfs.stop_times
          WHERE trip_id = t.id ORDER BY seq LIMIT 2) c
) f
JOIN gtfs.stops a ON a.id = f.stops[1]
JOIN gtfs.stops b ON b.id = f.stops[2]
GROUP BY 1, 2, 3;
