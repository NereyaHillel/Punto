"""transit settings, read from environment variables and services/transit/.env.

Every threshold the spec names lives here (CLAUDE.md: thresholds are settings,
not constants). Defaults are the spec's values. Environment variables win over
the .env file.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"  # services/transit/.env


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    # No credentials in code: the real URL comes from DATABASE_URL / services/transit/.env.
    database_url: str = "postgresql+psycopg://punto@127.0.0.1:5432/punto"

    # Timetable: Ministry of Transport GTFS file, loaded nightly (step 2)
    gtfs_url: str = "https://gtfs.mot.gov.il/gtfsfiles/israel-public-transportation.zip"
    gtfs_timeout_s: float = 120

    # Search (step 3)
    stop_search_min_similarity: float = 0.4
    place_towns: int = 2  # towns listed first in /v1/places and find_place
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    nominatim_user_agent: str = "Punto/0.1"  # set a contact before launch (Nominatim policy)
    nominatim_timeout_s: float = 5
    nominatim_max_wait_s: float = 1
    nominatim_cache_hours: float = 24
    port: int = 8001

    # ETA colour (spec §3). Fitted to Stride's ~12 min delay; with the Ministry's
    # real-time feed these go back to 2 and 5.
    gps_fresh_minutes: float = 15
    gps_stale_minutes: float = 25
    on_time_pct_green: float = 70
    # A route's first bus (colour rules design): green when its line usually comes within
    # on_time_window_minutes of its usual delay, and GPS age + minutes until it comes is small.
    steady_pct_green: float = 70
    green_max_minutes: float = 20

    # Live buses (step 5)
    stride_url: str = "https://open-bus-stride-api.hasadna.org.il"
    stride_user_agent: str = "Punto/0.1"
    stride_live_timeout_s: float = 12  # includes the one retry; a line takes 3-10 s
    # Every bus's position, fetched in the background so no rider waits for Stride. Off, or
    # when it has failed for live_stale_max_seconds: one line at a time, when asked for.
    live_poll: bool = True
    live_poll_seconds: float = 60
    live_poll_max_pages: int = 4  # 15,000 positions each; rush hour is ~7,500 a minute
    live_cache_seconds: float = 60
    live_stale_max_seconds: float = 300  # older positions are served while refreshing
    live_lookback_minutes: float = 30
    live_ride_max_hours: float = 8  # longest ride asked for (Tel Aviv - Eilat is ~5 h)
    live_max_delay_minutes: float = 90
    live_off_route_m: float = 300  # farther from the route than this: not this ride
    live_off_route_share: float = 0.25  # ... or this share of a long stop-to-stop gap
    live_terminal_radius_m: float = 50  # this close to the first stop = still waiting
    # Tracking: a stop further than this from the road shape is not matched to it.
    route_match_max_m: float = 100
    mcp_next_stops: int = 3  # stops ahead that the bus_position tool lists
    arrivals_count: int = 3
    arrivals_ahead_minutes: float = 180

    # Reliability (spec §3)
    on_time_window_minutes: float = 5
    reliability_window_days: int = 30
    reliability_min_buses: int = 20
    gps_max_distance_m: float = 200
    reliability_colour_max_age_days: float = 7  # history that ended before: no bus is green
    # A bus is expected to lose this share of what its line usually loses on the way to the
    # stop (typical-delay design). Less than all of it: a bus that comes early is missed.
    eta_typical_loss_share: float = 0.75

    # Ride history (ride-history design): downloaded nightly on GitHub Actions into S3.
    history_bucket: str | None = None
    history_region: str = "eu-north-1"
    history_stride_timeout_s: float = 75  # per request; Stride's own limit is ~60 s
    history_ready_hour: int = 6  # yesterday's last buses have arrived by then (Israel time)
    history_parallel: int = 4  # requests to Stride at once: a free service, be gentle
    history_block_minutes: float = 30  # saved together; a cut-off run repeats at most these
    history_answer_rows: int = 10000  # aim for this many in an answer: Stride's most is 15,000
    history_slice_max_minutes: float = 10  # one request, at night when few buses run
    history_early_minutes: float = 15  # a bus's positions count from this long before its start
    history_tail_hours: float = 3  # the day's last buses are followed until 03:00
    history_max_gap_minutes: float = 5  # positions further apart say nothing about the way between
    history_start_slack_minutes: float = 60  # not in the timetable: use the line's nearest trip
    history_max_hours: float = 5  # GitHub ends a job at 6
    history_max_failures: int = 5  # in a row: Stride is down
    history_thin_share: float = 0.25  # fewer trips seen than this: try the day again
    history_thin_days: int = 3  # older than this, a day stays as it is
    # ... and imported from there into our own database (import_history.py).
    history_min_free_gb: float = 8  # with less free disk nothing is imported
    history_min_days: int = 7  # with fewer days there are no figures at all
    history_cache_entries: int = 5000  # figures kept in memory, one per line and stop
    history_warm_up: bool = True  # read the history once at start, so the first plan is quick

    # Planner (spec §4)
    stop_radius_m: float = 500
    walk_detour_factor: float = 1.3
    walk_speed_kmh: float = 5
    # Real walking routes (walking-routes design): our own OSRM, foot profile. When it is
    # down, slow or has no answer, walks fall back to the straight line x walk_detour_factor.
    osrm_url: str = "http://127.0.0.1:5000"
    osrm_timeout_s: float = 2
    osrm_max_snap_m: float = 75  # a point farther than this from any footpath: no answer
    osrm_max_table_points: int = 1000  # punto-osrm runs with --max-table-size 1000
    walk_real_drop_factor: float = 1.5  # a first/last stop whose real walk exceeds radius x this
    walk_paths_max_m: float = 3000  # straight line: longer walks are never routed
    walk_paths_cache_entries: int = 2000
    walk_paths_cache_hours: float = 24
    walking_dir: str = "/var/lib/punto/walking"  # the OSRM builds; `current` is the live one
    max_options: int = 5
    plan_window_minutes: float = 60  # departures (or arrivals for arrive_by) searched
    plan_horizon_days: int = 7  # how far ahead a plan may be asked for (user decision)
    # Live delays in trip plans: how long to wait for Stride, which departures count as
    # "about now", and how far back a late bus is looked for.
    plan_next_departure_timeout_s: float = 10  # the week-ahead search, when no service
    plan_live_wait_s: float = 3
    plan_live_ahead_minutes: float = 45
    plan_late_lookback_minutes: float = 30
    plan_live_late_lines: int = 3  # lines asked beyond the chosen ones, to find late buses
    plan_past_minutes: float = 60  # "the 8:00 bus" asked at 8:05 still works
    # Trips with changes (transfers design: docs/superpowers/specs/2026-12-09-transfers-design.md)
    journey_max_buses: int = 3
    transfer_walk_max_m: float = 400  # straight line between two stops
    transfer_walk_max_real_m: float = 600  # the real walk of a change, when OSRM knows it
    transfer_min_slack_minutes: float = 3  # never offer a change with less
    transfer_prefer_slack_minutes: float = 5  # arriving this much later for a safer change is fine
    transfer_tight_minutes: float = 5  # no history: a change with less slack is shown as tight
    # A change that will probably be missed: how much longer the trip may take with a safer bus
    # of the same lines (roomier-changes design).
    transfer_safer_max_extra_minutes: float = 20
    direct_keep_minutes: float = 15  # a direct bus this close to the fastest stays in the top 5
    walk_only_max_minutes: float = 10  # walking alone is suggested up to this
    # The same buses with less walking (closer-stops design): how much longer the whole trip
    # may get, and the least walking a move must save.
    closer_stop_max_extra_minutes: float = 2
    closer_stop_min_saving_m: int = 50
    journey_memory_budget_mb: float = 600
    journey_reload_check_minutes: float = 10
    journey_build_timeout_s: float = 300  # the query that reads every trip (42 s locally)
    journey_fallback_ahead_minutes: float = 180
    # The trip screen: a first bus GPS saw leave this long before the rider pressed start
    # was missed; less, and the rider is probably on it (pressed start just after boarding).
    follow_start_grace_minutes: float = 2
    journey_store_autostart: bool = True  # build and keep the timetable in memory at start

    @field_validator("database_url")
    @classmethod
    def _use_psycopg(cls, url: str) -> str:
        """Accept the usual postgresql:// form; SQLAlchemy needs the psycopg driver named."""
        for plain in ("postgresql://", "postgres://"):
            if url.startswith(plain):
                return "postgresql+psycopg://" + url.removeprefix(plain)
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
