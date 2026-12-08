import time

from sqlalchemy.engine import URL

# A marker placed where a credential would be, to prove it never reaches responses or logs.
LEAK_MARKER = "leak-marker-7f3a"


def db_url(host: str, port: int, secret: str = LEAK_MARKER) -> str:
    """A URL built from parts, so no credential-looking string sits in the source."""
    url = URL.create("postgresql+psycopg", "punto", secret, host, port, "punto")
    return url.render_as_string(hide_password=False)


def test_health_ok(make_client, test_db_url):
    with make_client(test_db_url) as c:
        r = c.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_health_db_refused(make_client):
    with make_client(db_url("127.0.0.1", 1)) as c:
        r = c.get("/health")
    assert r.status_code == 503
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["code"] == "UNAVAILABLE"
    assert LEAK_MARKER not in r.text
    assert "127.0.0.1:1" not in r.text


def test_health_db_blackholed_is_bounded(make_client):
    t0 = time.monotonic()
    with make_client(db_url("10.255.255.1", 5432)) as c:
        r = c.get("/health")
    assert r.status_code == 503
    assert time.monotonic() - t0 < 3.5


def test_db_error_in_any_route_is_unavailable(make_client, test_db_url):
    from sqlalchemy.exc import OperationalError

    client = make_client(test_db_url)

    @client.app.get("/_t/db-down")
    def db_down() -> dict:
        raise OperationalError("SELECT 1", {}, Exception(f"connection failed for {LEAK_MARKER}"))

    with client as c:
        r = c.get("/_t/db-down")
    assert r.status_code == 503
    assert r.json()["code"] == "UNAVAILABLE"
    assert LEAK_MARKER not in r.text


def test_db_error_is_logged_without_secrets(make_client, test_db_url, caplog):
    from sqlalchemy.exc import OperationalError

    client = make_client(test_db_url)

    @client.app.get("/_t/db-down2")
    def db_down() -> dict:
        raise OperationalError("SELECT 1", {}, Exception(f"connection failed for {LEAK_MARKER}"))

    with caplog.at_level("WARNING"), client as c:
        c.get("/_t/db-down2")
    messages = [r.getMessage() for r in caplog.records]
    assert any("DB unavailable on /_t/db-down2" in m for m in messages)
    assert not any(LEAK_MARKER in m for m in messages)


def test_connections_have_a_statement_timeout(test_db_url):
    import asyncio

    from sqlalchemy import text

    from transit.db import make_engine

    async def show() -> str:
        engine = make_engine(test_db_url)
        try:
            async with engine.connect() as conn:
                return (await conn.execute(text("SHOW statement_timeout"))).scalar_one()
        finally:
            await engine.dispose()

    assert asyncio.run(show()) == "2s"


def test_health_server_that_never_replies_is_bounded(make_client):
    import socket
    import threading

    srv = socket.create_server(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    held: list[socket.socket] = []
    stop = threading.Event()

    def accept_and_hang() -> None:
        srv.settimeout(0.2)
        while not stop.is_set():
            try:
                held.append(srv.accept()[0])  # accept, never answer
            except TimeoutError:
                continue

    t = threading.Thread(target=accept_and_hang, daemon=True)
    t.start()
    try:
        t0 = time.monotonic()
        with make_client(db_url("127.0.0.1", port)) as c:
            r = c.get("/health")
        elapsed = time.monotonic() - t0
    finally:
        stop.set()
        t.join()
        for s in held:
            s.close()
        srv.close()
    assert r.status_code == 503
    assert elapsed < 3.5


def test_run_serves_on_the_configured_port(monkeypatch):
    from transit import main
    from transit.settings import get_settings

    served = []
    monkeypatch.setattr(main.uvicorn, "run", lambda app, **kw: served.append((app, kw)))
    main.run()
    port = get_settings().port
    assert served == [("transit.main:app", {"host": "127.0.0.1", "port": port})]
