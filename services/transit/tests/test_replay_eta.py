"""The replay of past rides that measures the arrival times (typical-delay design)."""

from datetime import date

import pytest
from history_helpers import put_day

from transit import replay_eta
from transit.history_store import DirStore, S3Store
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
    rows, _ = replay(DirStore(folder), [LEARN], [TEST], Settings(_env_file=None))
    [row] = [r for r in rows if (r.wait_min, r.gps_age_min) == (5, 20)]
    # At stop 11 both are right; at stop 12 today's rule is 4 minutes off, the new one 1.
    assert sorted(row.now_s) == [0, 240] and sorted(row.new_s) == [0, 60]


def test_replay_colours(folder, monkeypatch):
    monkeypatch.setattr(replay_eta, "MOMENTS", 500)
    _, moments = replay(DirStore(folder), [LEARN], [TEST], Settings(_env_file=None))
    # Every bus did the same: steady at stops 11 and 12, and on time there (0 and 4 minutes).
    assert {m.gps_age_min for m in moments if m.green_before} == {2, 14}
    assert all(m.green_after == (m.gps_age_min + m.minutes <= 20) for m in moments)
    assert {m.green_after for m in moments} == {True, False}
    # Right at stop 11, at most 4 minutes off at stop 12; also when the bus is due now.
    assert all(0 <= m.late_s <= 240 and 0 <= m.minutes <= 20 for m in moments)
    assert min(m.minutes for m in moments) == 0


def test_prints_a_table(folder, capsys, monkeypatch):
    monkeypatch.setattr(replay_eta, "MOMENTS", 500)
    main(["--learn", str(LEARN), "--test", str(TEST), "--dir", str(folder)])
    printed = capsys.readouterr().out
    assert "GPS 20 min" in printed and "green before" in printed
    assert "GPS age + minutes over 15" in printed


def test_replay_leaves_out_a_ride_seen_out_of_order(tmp_path):
    store = DirStore(tmp_path)
    broken = RIDE | {12: (3600, 2900)}  # at stop 12 before stop 11
    for day in (LEARN, TEST):
        # Line 8 is the same ride seen properly.
        pairs = {(7, code): [(480, seen, plan)] for code, (plan, seen) in broken.items()}
        pairs |= {(8, code): [(480, seen, plan)] for code, (plan, seen) in RIDE.items()}
        put_day(store, day, pairs)
    rows, _ = replay(store, [LEARN], [TEST], Settings(_env_file=None))
    assert {len(row.now_s) for row in rows} == {2}  # stops 11 and 12 of line 8


def test_replay_takes_a_sample_of_many_arrivals(folder, monkeypatch):
    monkeypatch.setattr(replay_eta, "MAX_ARRIVALS", 1)
    rows, _ = replay(DirStore(folder), [LEARN], [TEST], Settings(_env_file=None))
    assert {len(row.now_s) for row in rows} == {1}


def test_a_day_without_history(folder):
    with pytest.raises(SystemExit, match="no ride history for 2026-12-01"):
        replay(DirStore(folder), [LEARN], [date(2026, 12, 1)], Settings(_env_file=None))


# --- the command --------------------------------------------------------------------------

DAYS = ["--learn", str(LEARN), "--test", str(TEST)]


@pytest.fixture
def ran(monkeypatch):
    seen = {}

    def fake(store, learn, test, settings):
        seen.update(store=store, learn=learn, test=test, settings=settings)
        return [], []

    monkeypatch.setattr(replay_eta, "replay", fake)
    # Not the developer's own .env.
    monkeypatch.setattr(replay_eta, "get_settings", lambda: Settings(_env_file=None))
    monkeypatch.delenv("HISTORY_BUCKET", raising=False)
    return seen


def test_the_command_with_a_folder_and_a_share(ran, tmp_path):
    main([*DAYS, "--dir", str(tmp_path), "--share", "0.5"])
    assert isinstance(ran["store"], DirStore) and (ran["learn"], ran["test"]) == ([LEARN], [TEST])
    assert ran["settings"].eta_typical_loss_share == 0.5


def test_the_command_with_s3(ran, monkeypatch):
    monkeypatch.setenv("HISTORY_BUCKET", "punto-history")
    main(DAYS)
    assert isinstance(ran["store"], S3Store)


def test_the_command_needs_somewhere_to_read(ran):
    with pytest.raises(SystemExit, match="HISTORY_BUCKET"):
        main(DAYS)
