import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from transit.settings import Settings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    fields = {name.upper() for name in Settings.model_fields}
    for key in list(os.environ):
        if key.upper() in fields:
            monkeypatch.delenv(key)


def test_defaults_match_spec():
    s = Settings(_env_file=None)
    assert (s.port, s.gps_fresh_minutes, s.gps_stale_minutes) == (8001, 15, 25)
    assert (s.on_time_pct_green, s.on_time_window_minutes) == (70, 5)
    assert (s.steady_pct_green, s.green_max_minutes) == (70, 20)
    assert (s.reliability_window_days, s.reliability_min_buses) == (30, 20)
    assert (s.gps_max_distance_m, s.history_min_days, s.history_min_free_gb) == (200, 7, 8)
    assert (s.stop_radius_m, s.walk_detour_factor, s.walk_speed_kmh, s.max_options) == (
        500,
        1.3,
        5,
        5,
    )


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("ON_TIME_PCT_GREEN", "65")
    assert Settings(_env_file=None).on_time_pct_green == 65


def test_malformed_env_fails_naming_field(monkeypatch):
    monkeypatch.setenv("GPS_FRESH_MINUTES", "abc")
    with pytest.raises(ValidationError, match="gps_fresh_minutes"):
        Settings(_env_file=None)


def test_plain_postgresql_url_uses_psycopg(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@localhost:5432/punto")
    assert Settings(_env_file=None).database_url == "postgresql+psycopg://u@localhost:5432/punto"


def test_reads_env_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text("DATABASE_URL=postgresql://u@db:5432/x\nMAX_OPTIONS=3\n")
    s = Settings(_env_file=env)
    assert (s.database_url, s.max_options) == ("postgresql+psycopg://u@db:5432/x", 3)


def test_env_file_is_the_service_folder():
    service_dir = Path(__file__).resolve().parents[1]
    assert Path(Settings.model_config["env_file"]) == service_dir / ".env"


def test_default_database_url_has_no_password():
    from sqlalchemy.engine import make_url

    assert make_url(Settings(_env_file=None).database_url).password is None
