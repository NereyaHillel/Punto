import os
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from transit.main import create_app
from transit.settings import ENV_FILE, Settings

DEFAULT_TEST_DB = "postgresql+psycopg://punto:punto@127.0.0.1:5432/punto_test"


def _env_file_value(key: str) -> str | None:
    """Read KEY=value from services/transit/.env, if the file exists."""
    if not ENV_FILE.exists():
        return None
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.partition("=")
        if sep and name.strip() == key:
            return value.strip()
    return None


def require_test_database(url: str) -> str:
    """Tests drop the whole schema: refuse any database not named *_test."""
    name = make_url(url).database or ""
    if not name.endswith("_test"):
        raise pytest.UsageError(f"TEST_DATABASE_URL must point at a *_test database, not {name!r}")
    return url


@pytest.fixture(scope="session")
def test_db_url() -> str:
    """The test database. Never the dev database `punto`."""
    url = (
        os.environ.get("TEST_DATABASE_URL")
        or _env_file_value("TEST_DATABASE_URL")
        or DEFAULT_TEST_DB
    )
    return require_test_database(Settings(_env_file=None, database_url=url).database_url)


@pytest.fixture
def make_client() -> Callable[[str], TestClient]:
    """make_client(url) -> TestClient for an app on that database; use it in a `with`."""

    def _make(database_url: str) -> TestClient:
        app = create_app(Settings(_env_file=None, database_url=database_url))
        return TestClient(app, raise_server_exceptions=False)

    return _make
