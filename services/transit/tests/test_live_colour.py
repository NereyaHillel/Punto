"""ETA colour (spec §3, §9). Thresholds fitted to Stride's ~12 min delay."""

import pytest

from transit.live import colour
from transit.settings import Settings


@pytest.mark.parametrize(
    ("age", "pct", "expected"),
    [
        (10, 80, "green"),
        (10, 50, "orange"),
        (10, None, "orange"),
        (20, 80, "orange"),
        (20, 50, "orange"),
        (20, None, "orange"),
        (30, 80, "red"),
        (30, 50, "red"),
        (30, None, "red"),
        (None, 80, "red"),
        (None, 50, "red"),
        (None, None, "red"),
        (15, 70, "green"),
        (16, 80, "orange"),
        (25, 80, "orange"),
        (26, 80, "red"),
    ],
)
def test_colour(age, pct, expected):
    assert colour(age, pct, fresh=15, stale=25, on_time_green=70) == expected


def test_settings_defaults_fit_stride_delay():
    s = Settings(_env_file=None)
    assert (s.gps_fresh_minutes, s.gps_stale_minutes, s.stride_live_timeout_s) == (15, 25, 12)
    assert (s.live_cache_seconds, s.live_stale_max_seconds) == (60, 300)
    assert (s.live_lookback_minutes, s.live_max_delay_minutes) == (30, 90)
    assert (s.arrivals_count, s.arrivals_ahead_minutes) == (3, 180)
