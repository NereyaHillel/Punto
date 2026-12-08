import zipfile
from datetime import date

import pytest
from gtfs_helpers import SHAPES, make_feed

from transit.gtfs_feed import Feed, FeedError, parse_gtfs_time


@pytest.mark.parametrize(
    ("text", "secs"),
    [("00:00:00", 0), ("8:00:00", 28800), ("24:30:00", 88200), ("29:05:59", 104759)],
)
def test_parse_gtfs_time(text, secs):
    assert parse_gtfs_time(text) == secs


@pytest.mark.parametrize("bad", ["", "8:00", "aa:00:00", "08:60:00", "08:00:60"])
def test_parse_gtfs_time_rejects(bad):
    with pytest.raises(FeedError):
        parse_gtfs_time(bad)


def test_buses_only(tmp_path):
    feed = Feed(make_feed(tmp_path))
    assert [r[0] for r in feed.routes()] == [101, 102]
    assert [t[0] for t in feed.trips({101, 102})] == ["t1", "t2", "t3"]


def test_route_tuple_and_empty_long_name(tmp_path):
    routes = {r[0]: r for r in Feed(make_feed(tmp_path)).routes()}
    assert routes[101] == (101, 3, "1", "Central-North")
    assert routes[102][3] == ""


def test_all_stop_rows_read_and_quoted_comma_kept(tmp_path):
    # Station rows are read too: in the real feed buses stop at 58 of them (terminals).
    # Unused stops, stations included, are pruned by the loader.
    stops = {s[0]: s for s in Feed(make_feed(tmp_path)).stops()}
    assert 90 in stops
    assert stops[11] == (
        11,
        21002,
        "קניון עזריאלי, תל אביב",
        32.0745,
        34.792,
        "Azrieli Mall, Tel Aviv",
        "תל אביב יפו",
        "Tel Aviv Yafo",
    )
    assert stops[13][5] is None  # no English name
    assert stops[13][6:] == ("חיפה", "Haifa")
    assert stops[90][6:] == (None, None)  # empty stop_desc: no city


def test_feed_without_translations(tmp_path):
    stops = list(Feed(make_feed(tmp_path, drop=("translations.txt",))).stops())
    assert all(s[5] is None and s[7] is None for s in stops)
    assert {s[6] for s in stops} >= {"תל אביב יפו", "חיפה"}


def test_empty_optional_fields(tmp_path):
    feed = Feed(make_feed(tmp_path))
    t2 = next(t for t in feed.trips({101}) if t[0] == "t2")
    assert t2 == ("t2", 101, 2, "", None, None)  # no direction, no shape
    rows = list(feed.stop_times({"t2"}))
    assert rows[1][5] == 0  # empty pickup_type


def test_stop_times_filtered_and_seconds(tmp_path):
    rows = list(Feed(make_feed(tmp_path)).stop_times({"t3"}))
    assert rows == [("t3", 1, 13, 85800, 85800, 0, 1), ("t3", 2, 14, 88200, 88200, 1, 0)]


def test_one_digit_hour(tmp_path):
    first = next(iter(Feed(make_feed(tmp_path)).stop_times({"t1"})))
    assert first[3:5] == (28800, 28800)


def test_calendar(tmp_path):
    cal = {c[0]: c for c in Feed(make_feed(tmp_path)).calendar()}
    assert cal[1] == (
        1,
        True,
        True,
        True,
        True,
        True,
        False,
        False,
        date(2026, 12, 1),
        date(2027, 1, 31),
    )
    assert cal[2][6:8] == (True, True)


def test_missing_file(tmp_path):
    with pytest.raises(FeedError, match=r"stop_times\.txt"):
        Feed(make_feed(tmp_path, drop=("stop_times.txt",)))


def test_not_a_zip(tmp_path):
    p = tmp_path / "x.zip"
    p.write_bytes(b"PK\x03\x04truncated")
    with pytest.raises(FeedError):
        Feed(p)


def test_bad_time_names_the_file(tmp_path):
    bad = "trip_id,arrival_time,departure_time,stop_id,stop_sequence\nt1,8:00,8:00,10,1\n"
    feed = Feed(make_feed(tmp_path, replace={"stop_times.txt": bad}))
    with pytest.raises(FeedError, match=r"stop_times\.txt"):
        list(feed.stop_times({"t1"}))


def test_shapes_sorted_and_forgiving(tmp_path):
    feed = Feed(make_feed(tmp_path, {"shapes.txt": SHAPES}))
    [(shape_id, lats, lons)] = list(feed.shapes({"s1", "s2"}))
    assert shape_id == "s1"
    assert lats == pytest.approx([32.07, 32.0745, 32.08], abs=1e-5)
    assert lons == pytest.approx([34.79, 34.792, 34.795], abs=1e-5)


def test_no_shapes_file(tmp_path):
    assert list(Feed(make_feed(tmp_path)).shapes({"s1"})) == []


def test_unreadable_shapes_file_gives_no_shapes(tmp_path, caplog):
    path = make_feed(tmp_path)
    with zipfile.ZipFile(path, "a") as z:
        z.writestr("shapes.txt", SHAPES.encode() + b"s1,32.0,\xff,9\n")
    assert list(Feed(path).shapes({"s1"})) == []
    assert "shapes.txt is unreadable" in caplog.text
