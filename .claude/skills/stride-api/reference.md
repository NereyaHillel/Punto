# Stride API reference (endpoints Punto uses)

Generated from `https://open-bus-stride-api.hasadna.org.il/openapi.json` (version `6bda55d25d1b`) on 2026-12-06. Regenerate rather than hand-edit.

Every list endpoint also takes `limit` (default 100, max 15000), `offset`, `get_count`, `order_by` (`"field asc,field2 desc"`). `*_ids` / `*_refs` / `codes` params take comma-separated values. `*_from`/`*_to` datetimes need a timezone offset; dates are `YYYY-MM-DD`.

## `GET /gtfs_stops/list`

**Filters:** `date_from`, `date_to`, `code`, `city`

**Fields:** `id`, `date`, `code`, `lat`, `lon`, `name`, `city`

## `GET /gtfs_routes/list`

**Filters:** `date_from`, `date_to`, `line_refs`, `operator_refs`, `route_short_name`, `route_long_name_contains`, `route_mkt`, `route_direction`, `route_alternative`, `agency_name`, `route_type`

**Fields:** `id`, `date`, `line_ref`, `operator_ref`, `route_short_name`, `route_long_name`, `route_mkt`, `route_direction`, `route_alternative`, `agency_name`, `route_type`

## `GET /gtfs_rides/list`

**Filters:** `gtfs_route_id`, `journey_ref_prefix`, `start_time_from`, `start_time_to`, `gtfs_route__date_from`, `gtfs_route__date_to`, `gtfs_route__line_refs`, `gtfs_route__operator_refs`, `gtfs_route__route_short_name`, `gtfs_route__route_long_name_contains`, `gtfs_route__route_mkt`, `gtfs_route__route_direction`, `gtfs_route__route_alternative`, `gtfs_route__agency_name`, `gtfs_route__route_type`

**Fields:** `id`, `gtfs_route_id`, `journey_ref`, `start_time`, `end_time`, `gtfs_route__date`, `gtfs_route__line_ref`, `gtfs_route__operator_ref`, `gtfs_route__route_short_name`, `gtfs_route__route_long_name`, `gtfs_route__route_mkt`, `gtfs_route__route_direction`, `gtfs_route__route_alternative`, `gtfs_route__agency_name`, `gtfs_route__route_type`

## `GET /gtfs_ride_stops/list`

**Required:** Due to large number of items in the table, you must filter the results by at least one of the following:  1. gtfs_ride_ids - containing a single gtfs ride id. 2. arrival_time_from and arrival_time_to - containing a time range.  Additional filters can be applied in addition to one of the above options to narrow down the results.

**Filters:** `arrival_time_from`, `arrival_time_to`, `gtfs_stop_ids`, `gtfs_ride_ids`, `gtfs_ride__gtfs_route_id`, `gtfs_ride__journey_ref_prefix`, `gtfs_ride__start_time_from`, `gtfs_ride__start_time_to`, `gtfs_stop__date_from`, `gtfs_stop__date_to`, `gtfs_stop__code`, `gtfs_stop__city`, `gtfs_route__date_from`, `gtfs_route__date_to`, `gtfs_route__line_refs`, `gtfs_route__operator_refs`, `gtfs_route__route_short_name`, `gtfs_route__route_long_name_contains`, `gtfs_route__route_mkt`, `gtfs_route__route_direction`, `gtfs_route__route_alternative`, `gtfs_route__agency_name`, `gtfs_route__route_type`

**Fields:** `id`, `gtfs_stop_id`, `gtfs_ride_id`, `arrival_time`, `departure_time`, `stop_sequence`, `pickup_type`, `drop_off_type`, `shape_dist_traveled`, `gtfs_ride__gtfs_route_id`, `gtfs_ride__journey_ref`, `gtfs_ride__start_time`, `gtfs_ride__end_time`, `gtfs_stop__date`, `gtfs_stop__code`, `gtfs_stop__lat`, `gtfs_stop__lon`, `gtfs_stop__name`, `gtfs_stop__city`, `gtfs_route__date`, `gtfs_route__line_ref`, `gtfs_route__operator_ref`, `gtfs_route__route_short_name`, `gtfs_route__route_long_name`, `gtfs_route__route_mkt`, `gtfs_route__route_direction`, `gtfs_route__route_alternative`, `gtfs_route__agency_name`, `gtfs_route__route_type`

## `GET /siri_stops/list`

**Filters:** `codes`

**Fields:** `id`, `code`

## `GET /siri_routes/list`

**Filters:** `line_refs`, `operator_refs`

**Fields:** `id`, `line_ref`, `operator_ref`

## `GET /siri_rides/list`

**Filters:** `gtfs_route__date_from`, `gtfs_route__date_to`, `gtfs_route__line_refs`, `gtfs_route__operator_refs`, `gtfs_route__route_short_name`, `gtfs_route__route_long_name_contains`, `gtfs_route__route_mkt`, `gtfs_route__route_direction`, `gtfs_route__route_alternative`, `gtfs_route__agency_name`, `gtfs_route__route_type`, `gtfs_ride__gtfs_route_id`, `gtfs_ride__journey_ref_prefix`, `gtfs_ride__start_time_from`, `gtfs_ride__start_time_to`, `siri_route_ids`, `siri_route__line_refs`, `siri_route__operator_refs`, `journey_ref_prefix`, `journey_refs`, `vehicle_refs`, `scheduled_start_time_from`, `scheduled_start_time_to`

**Fields:** `id`, `siri_route_id`, `journey_ref`, `scheduled_start_time`, `vehicle_ref`, `updated_first_last_vehicle_locations`, `first_vehicle_location_id`, `last_vehicle_location_id`, `updated_duration_minutes`, `duration_minutes`, `journey_gtfs_ride_id`, `route_gtfs_ride_id`, `gtfs_ride_id`, `siri_route__line_ref`, `siri_route__operator_ref`, `gtfs_ride__gtfs_route_id`, `gtfs_ride__journey_ref`, `gtfs_ride__start_time`, `gtfs_ride__end_time`, `gtfs_route__date`, `gtfs_route__line_ref`, `gtfs_route__operator_ref`, `gtfs_route__route_short_name`, `gtfs_route__route_long_name`, `gtfs_route__route_mkt`, `gtfs_route__route_direction`, `gtfs_route__route_alternative`, `gtfs_route__agency_name`, `gtfs_route__route_type`

## `GET /siri_ride_stops/list`

**Filters:** `siri_stop_ids`, `siri_ride_ids`, `siri_vehicle_location__lon__greater_or_equal`, `siri_vehicle_location__lon__lower_or_equal`, `siri_vehicle_location__lat__greater_or_equal`, `siri_vehicle_location__lat__lower_or_equal`, `siri_vehicle_location__recorded_at_time_from`, `siri_vehicle_location__recorded_at_time_to`, `siri_ride__scheduled_start_time_from`, `siri_ride__scheduled_start_time_to`, `gtfs_stop__lat__greater_or_equal`, `gtfs_stop__lat__lower_or_equal`, `gtfs_stop__lon__greater_or_equal`, `gtfs_stop__lon__lower_or_equal`, `gtfs_date_from`, `gtfs_date_to`

**Fields:** `id`, `siri_stop_id`, `siri_ride_id`, `order`, `gtfs_stop_id`, `nearest_siri_vehicle_location_id`, `siri_stop__code`, `siri_ride__siri_route_id`, `siri_ride__journey_ref`, `siri_ride__scheduled_start_time`, `siri_ride__vehicle_ref`, `siri_ride__updated_first_last_vehicle_locations`, `siri_ride__first_vehicle_location_id`, `siri_ride__last_vehicle_location_id`, `siri_ride__updated_duration_minutes`, `siri_ride__duration_minutes`, `siri_ride__journey_gtfs_ride_id`, `siri_ride__route_gtfs_ride_id`, `siri_ride__gtfs_ride_id`, `gtfs_stop__date`, `gtfs_stop__code`, `gtfs_stop__lat`, `gtfs_stop__lon`, `gtfs_stop__name`, `gtfs_stop__city`, `nearest_siri_vehicle_location__siri_snapshot_id`, `nearest_siri_vehicle_location__siri_ride_stop_id`, `nearest_siri_vehicle_location__recorded_at_time`, `nearest_siri_vehicle_location__lon`, `nearest_siri_vehicle_location__lat`, `nearest_siri_vehicle_location__bearing`, `nearest_siri_vehicle_location__velocity`, `nearest_siri_vehicle_location__distance_from_journey_start`, `nearest_siri_vehicle_location__distance_from_siri_ride_stop_meters`, `gtfs_ride_stop__gtfs_stop_id`, `gtfs_ride_stop__gtfs_ride_id`, `gtfs_ride_stop__arrival_time`, `gtfs_ride_stop__departure_time`, `gtfs_ride_stop__stop_sequence`, `gtfs_ride_stop__pickup_type`, `gtfs_ride_stop__drop_off_type`, `gtfs_ride_stop__shape_dist_traveled`, `gtfs_ride__gtfs_route_id`, `gtfs_ride__journey_ref`, `gtfs_ride__start_time`, `gtfs_ride__end_time`, `gtfs_route__date`, `gtfs_route__line_ref`, `gtfs_route__operator_ref`, `gtfs_route__route_short_name`, `gtfs_route__route_long_name`, `gtfs_route__route_mkt`, `gtfs_route__route_direction`, `gtfs_route__route_alternative`, `gtfs_route__agency_name`, `gtfs_route__route_type`

## `GET /siri_vehicle_locations/list`

**Filters:** `siri_vehicle_location_ids`, `siri_snapshot_ids`, `siri_ride_stop_ids`, `recorded_at_time_from`, `recorded_at_time_to`, `lon__greater_or_equal`, `lon__lower_or_equal`, `lat__greater_or_equal`, `lat__lower_or_equal`, `siri_routes__line_ref`, `siri_ride__vehicle_ref`, `siri_routes__operator_ref`, `siri_rides__ids`, `siri_routes__ids`, `siri_rides__schedualed_start_time_from`, `siri_rides__schedualed_start_time_to`, `siri_rides__scheduled_start_time_from`, `siri_rides__scheduled_start_time_to`

**Fields:** `id`, `siri_snapshot_id`, `siri_ride_stop_id`, `recorded_at_time`, `lon`, `lat`, `bearing`, `velocity`, `distance_from_journey_start`, `distance_from_siri_ride_stop_meters`, `siri_snapshot__snapshot_id`, `siri_route__id`, `siri_route__line_ref`, `siri_route__operator_ref`, `siri_ride__id`, `siri_ride__journey_ref`, `siri_ride__scheduled_start_time`, `siri_ride__vehicle_ref`, `siri_ride__first_vehicle_location_id`, `siri_ride__last_vehicle_location_id`, `siri_ride__duration_minutes`, `siri_ride__gtfs_ride_id`

