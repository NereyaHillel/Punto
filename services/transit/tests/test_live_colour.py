"""ETA colour (spec §3, §9). Thresholds fitted to Stride's ~12 min delay."""

import pytest

from transit.live import colour
from transit.settings import Settings


@pytest.mark.parametrize(
    ("age", "minutes", "steady", "expected"),
    [
        (10, 5, 80, "green"),
        (10, 10, 80, "green"),
        (10, 11, 80, "orange"),
        (20, 0, 80, "green"),
        (10, 5, 69, "orange"),
        (10, 5, None, "orange"),
        (25, 0, 80, "orange"),
        (26, 0, 80, "red"),
        (None, 5, 80, "red"),
        (None, 5, None, "red"),
    ],
)
def test_colour(age, minutes, steady, expected):
    assert colour(age, minutes, steady, Settings(_env_file=None)) == expected


def test_settings_defaults_fit_stride_delay():
    s = Settings(_env_file=None)
    assert (s.gps_fresh_minutes, s.gps_stale_minutes, s.stride_live_timeout_s) == (15, 25, 12)
    assert (s.live_cache_seconds, s.live_stale_max_seconds) == (60, 300)
    assert (s.live_lookback_minutes, s.live_max_delay_minutes) == (30, 90)
    assert (s.arrivals_count, s.arrivals_ahead_minutes) == (3, 180)
