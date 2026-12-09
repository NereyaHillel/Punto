"""House rules for every transit endpoint (CLAUDE.md "APIs"): versioned paths and
problem+json errors. Replaces the planned add-transit-endpoint skill."""

import re

from fastapi.testclient import TestClient
from test_problems import assert_problem

from transit.main import create_app

UNVERSIONED = {"/health"}
VERSIONED = re.compile(r"^/v\d+/")


def _paths() -> set[str]:
    """Every public path, as clients see them in the OpenAPI document."""
    return set(create_app().openapi()["paths"])


def test_every_route_is_versioned():
    assert {p for p in _paths() if not VERSIONED.match(p)} <= UNVERSIONED
    assert any(p.startswith("/v1/") for p in _paths())
    assert any(p.startswith("/v2/") for p in _paths())


def test_paths_are_lowercase_kebab_nouns():
    for path in _paths():
        static = [part for part in path.split("/") if part and "{" not in part]
        assert all(part == part.lower() and "_" not in part for part in static), path


def test_contract_errors_are_problem_json():
    # Clients read error shapes from the contract: every versioned operation must declare its
    # 422 and 503 as problem+json with `code`, not FastAPI's default HTTPValidationError.
    spec = create_app().openapi()
    for path, ops in spec["paths"].items():
        if not VERSIONED.match(path):
            continue
        for method, op in ops.items():
            for status in ("422", "503"):
                content = op["responses"][status]["content"]
                assert list(content) == ["application/problem+json"], (path, method, status)
                ref = content["application/problem+json"]["schema"]["$ref"]
                assert ref.endswith("/Problem"), ref
    schemas = spec["components"]["schemas"]
    assert "HTTPValidationError" not in schemas
    assert {"type", "title", "status", "code"} <= set(schemas["Problem"]["required"])


def test_unknown_v1_path_is_problem():
    client = TestClient(create_app(), raise_server_exceptions=False)
    assert_problem(client.get("/v1/nope"), 404, "NOT_FOUND")
