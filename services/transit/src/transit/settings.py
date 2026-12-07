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
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    nominatim_user_agent: str = "Punto/0.1"  # set a contact before launch (Nominatim policy)
    nominatim_timeout_s: float = 5
    nominatim_max_wait_s: float = 1
    nominatim_cache_hours: float = 24
    port: int = 8001

    # ETA colour (spec §3)
    gps_fresh_minutes: float = 2
    gps_stale_minutes: float = 5
    on_time_pct_green: float = 70

    # Reliability (spec §3)
    on_time_window_minutes: float = 5
    reliability_window_days: int = 30
    reliability_min_buses: int = 20
    gps_max_distance_m: float = 200
    stats_max_age_hours: float = 24

    # Planner (spec §4)
    stop_radius_m: float = 500
    walk_detour_factor: float = 1.3
    walk_speed_kmh: float = 5
    max_options: int = 5
    plan_window_minutes: float = 60  # departures (or arrivals for arrive_by) searched
    plan_horizon_days: int = 7  # how far ahead a plan may be asked for (user decision)
    plan_past_minutes: float = 60  # "the 8:00 bus" asked at 8:05 still works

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
