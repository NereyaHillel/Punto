"""The replay of past rides that measures the arrival times (typical-delay design)."""

from datetime import date

import pytest
from history_helpers import put_day

from transit.history_store import DirStore
from transit.replay_eta import main, replay
from transit.settings import Settings

LEARN, TEST = date(2026, 12, 14), date(2026, 12, 15)  # Monday, Tuesday
# Stop: (planned, seen), seconds after the start at 08:00. 4 minutes are lost before stop 12.
RIDE = {10: (0, 0), 11: (3000, 3000), 12: (3600, 3840), 13: (4200, 4440)}


@pytest.fixture
def folder(tmp_path):
    store = DirStore(tmp_path)
    for day, buses in ((LEARN, 20), (TEST, 1)):
        pairs = {(7, code): [(480, seen, plan)] * buses for code, (plan, seen) in RIDE.items()}
        put_day(store, day, pairs)
    return tmp_path


def test_replay_counts(folder):
    rows = replay(DirStore(folder), [LEARN], [TEST], Settings(_env_file=None))
    [row] = [r for r in rows if (r.wait_min, r.gps_age_min) == (5, 20)]
    # At stop 11 both are right; at stop 12 today's rule is 4 minutes off, the new one 1.
    assert sorted(row.now_s) == [0, 240] and sorted(row.new_s) == [0, 60]


def test_prints_a_table(folder, capsys):
    main(["--learn", str(LEARN), "--test", str(TEST), "--dir", str(folder)])
    assert "GPS 20 min" in capsys.readouterr().out
