from fastapi.testclient import TestClient

from assistant import main
from assistant.settings import get_settings


def test_health():
    with TestClient(main.create_app()) as client:
        r = client.get("/health")
    assert (r.status_code, r.json()) == (200, {"status": "ok"})


def test_run_serves_on_the_configured_port(monkeypatch):
    served = []
    monkeypatch.setattr(main.uvicorn, "run", lambda app, **kw: served.append((app, kw)))
    main.run()
    port = get_settings().port
    assert served == [("assistant.main:app", {"host": "127.0.0.1", "port": port})]
