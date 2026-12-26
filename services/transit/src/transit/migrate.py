"""Apply database migrations: `python -m transit.migrate` (run by every deploy).

Migrations are plain SQL files in transit/migrations/, named NNN_description.sql
and applied in name order. Each file runs in its own transaction and is recorded
in `schema_migrations` with a checksum, so:
- running again applies only new files (safe on every deploy);
- a file that fails leaves nothing behind and is not recorded;
- editing a file that was already applied is refused: add a new file instead.
"""

import hashlib
from pathlib import Path

import psycopg
from sqlalchemy.engine import make_url

from transit.settings import get_settings

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
# Shared with the timetable loader: a migration must not run while a load is
# building gtfs_new (it would change the old gtfs schema, which the swap then drops).
SCHEMA_LOCK_KEY = 7203001

_CREATE_LEDGER = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    checksum TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


class MigrationError(Exception):
    pass


def plain_url(url: str) -> str:
    """psycopg wants postgresql://; our settings carry postgresql+psycopg://."""
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


def _checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode()).hexdigest()


def _pending(conn: psycopg.Connection, files: list[Path]) -> list[tuple[str, str]]:
    """(version, SQL) of the files not applied yet, in order."""
    done = dict(conn.execute("SELECT version, checksum FROM schema_migrations").fetchall())
    pending = []
    for path in files:
        version, sql = path.stem, path.read_text(encoding="utf-8")
        if version not in done:
            pending.append((version, sql))
        elif done[version] != _checksum(sql):
            raise MigrationError(f"{version} was edited after it was applied")
    return pending


def upgrade(url: str | None = None, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending migrations; return the versions applied (empty if none)."""
    files = sorted(migrations_dir.glob("[0-9][0-9][0-9]_*.sql"))
    applied_now: list[str] = []
    # autocommit: each conn.transaction() below is a real transaction that commits
    # on its own (without it, they are savepoints inside one outer transaction and
    # a later failure would roll back files that already succeeded).
    with psycopg.connect(plain_url(url or get_settings().database_url), autocommit=True) as conn:
        # Most deploys have nothing to apply: they don't wait for a load (4-8 minutes).
        ledger = conn.execute("SELECT to_regclass('schema_migrations')").fetchone()[0]
        if ledger and not _pending(conn, files):
            return []
        conn.execute("SELECT pg_advisory_lock(%s)", (SCHEMA_LOCK_KEY,))  # waits for a load
        conn.execute(_CREATE_LEDGER)
        for version, sql in _pending(conn, files):
            try:
                with conn.transaction():
                    conn.execute(sql)
                    conn.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                        (version, _checksum(sql)),
                    )
            except psycopg.Error as exc:
                raise MigrationError(f"{version} failed: {exc}") from exc
            applied_now.append(version)
    return applied_now


def main() -> None:
    applied = upgrade()
    print("Applied: " + ", ".join(applied) if applied else "Database is up to date")


if __name__ == "__main__":
    main()
