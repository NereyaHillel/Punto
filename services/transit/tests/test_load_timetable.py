from datetime import UTC, date, datetime

import httpx
import psycopg
import pytest
import respx
from gtfs_helpers import make_feed

from transit.load_timetable import main
from transit.migrate import plain_url
from transit.settings import Settings

TODAY = date(2026, 12, 7)
URL = Settings(_env_file=None).gtfs_url
LAST_MODIFIED = "Sun, 06 Dec 2026 17:58:04 GMT"


def q(url: str, sql: str):
    with psycopg.connect(plain_url(url)) as conn:
        return conn.execute(sql).fetchone()[0]


def n_stop_times(url: str) -> int:
    return q(url, "select count(*) from gtfs.stop_times")


@pytest.fixture
def loaded(timetable_db_env, tmp_path):
    """The tiny feed already loaded, as after a previous night."""
    assert main(["--file", str(make_feed(tmp_path, name="prev.zip"))], today=TODAY) == 0
    return timetable_db_env


def test_cli_loads_local_file(timetable_db_env, tmp_path, capsys):
    assert main(["--file", str(make_feed(tmp_path))], today=TODAY) == 0
    assert n_stop_times(timetable_db_env) == 7
    assert "2 routes" in capsys.readouterr().out


@respx.mock
def test_download_200_loads_and_stores_last_modified(timetable_db_env, tmp_path):
    body = make_feed(tmp_path).read_bytes()
    respx.get(URL).respond(200, content=body, headers={"Last-Modified": LAST_MODIFIED})
    assert main([], today=TODAY) == 0
    assert n_stop_times(timetable_db_env) == 7
    stored = q(timetable_db_env, "select last_modified from gtfs.feed")
    assert stored == datetime(2026, 12, 6, 17, 58, 4, tzinfo=UTC)


@respx.mock
def test_download_304_not_modified(timetable_db_env, tmp_path, capsys):
    body = make_feed(tmp_path).read_bytes()
    route = respx.get(URL)
    route.side_effect = [
        httpx.Response(200, content=body, headers={"Last-Modified": LAST_MODIFIED}),
        httpx.Response(304),
    ]
    assert main([], today=TODAY) == 0
    loaded_at = q(timetable_db_env, "select loaded_at from gtfs.feed")
    assert main([], today=TODAY) == 0
    assert route.calls.last.request.headers["If-Modified-Since"] == LAST_MODIFIED
    assert q(timetable_db_env, "select loaded_at from gtfs.feed") == loaded_at
    assert "not modified" in capsys.readouterr().out


@respx.mock
def test_force_skips_if_modified_since(timetable_db_env, tmp_path):
    body = make_feed(tmp_path).read_bytes()
    route = respx.get(URL).respond(200, content=body, headers={"Last-Modified": LAST_MODIFIED})
    assert main([], today=TODAY) == 0
    assert main(["--force"], today=TODAY) == 0
    assert "If-Modified-Since" not in route.calls.last.request.headers


@respx.mock
def test_download_500_keeps_old(loaded, capsys):
    respx.get(URL).respond(500)
    assert main([], today=TODAY) == 1
    assert n_stop_times(loaded) == 7
    assert "500" in capsys.readouterr().err


@respx.mock
def test_download_timeout_keeps_old(loaded):
    respx.get(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    assert main([], today=TODAY) == 1
    assert n_stop_times(loaded) == 7


@respx.mock
def test_truncated_download_keeps_old(loaded, tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", None)  # re-read TMPDIR
    respx.get(URL).respond(200, content=b"PK\x03\x04junk")
    assert main([], today=TODAY) == 1
    assert n_stop_times(loaded) == 7
    assert list((tmp_path / "tmp").iterdir()) == []  # no temp file left behind
