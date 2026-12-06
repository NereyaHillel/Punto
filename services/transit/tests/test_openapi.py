import json
from pathlib import Path

from transit.main import create_app
from transit.openapi import render

CONTRACT = Path(__file__).parents[3] / "contracts" / "openapi" / "transit.json"


def test_render_is_deterministic():
    assert render(create_app()) == render(create_app())


def test_committed_contract_is_current():
    assert CONTRACT.read_text(encoding="utf-8") == render(create_app())


def test_health_in_contract():
    assert "/health" in json.loads(render(create_app()))["paths"]


def test_main_writes_contract(tmp_path):
    from transit.openapi import main

    out = tmp_path / "nested" / "transit.json"
    assert main([str(out)]) == 0
    assert out.read_text(encoding="utf-8") == render(create_app())


def test_main_without_path_is_usage_error():
    from transit.openapi import main

    assert main([]) == 2
