"""McpTransit against a small in-memory MCP server with transit's tool names."""

import pytest
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

from assistant.transit_tools import McpTransit, TransitLoading, TransitRefused, TransitUnavailable

pytestmark = pytest.mark.anyio


class Echo(BaseModel):
    got: dict


def server(fail: Exception | None = None) -> MCPServer:
    mcp = MCPServer("fake-transit")

    @mcp.tool()
    async def find_place(text: str, near: str | None = None, lang: str = "he") -> Echo:
        if fail:
            raise fail
        return Echo(got={"text": text, "near": near, "lang": lang})

    @mcp.tool()
    async def plan_journey(origin: dict, destination: dict, sort: str = "fastest") -> Echo:
        return Echo(got={"origin": origin, "sort": sort})

    @mcp.tool()
    async def check_journey(legs: list[dict], open: bool = False) -> Echo:
        return Echo(got={"legs": legs, "open": open})

    @mcp.tool()
    async def next_buses(stop_code: int, line_ref: int) -> Echo:
        return Echo(got={"stop_code": stop_code, "line_ref": line_ref})

    @mcp.tool()
    async def stop_reliability(line_ref: int, stop_code: int, at: str) -> Echo:
        return Echo(got={"line_ref": line_ref, "stop_code": stop_code, "at": at})

    return mcp


async def test_explain_calls():
    transit = McpTransit(server(), timeout_s=5)
    assert (await transit.next_buses(21426, 2444))["got"] == {"stop_code": 21426, "line_ref": 2444}
    got = await transit.stop_reliability(2444, 21426, "2026-12-08T14:12:00+02:00")
    assert got["got"] == {
        "line_ref": 2444,
        "stop_code": 21426,
        "at": "2026-12-08T14:12:00+02:00",
    }


async def test_returns_the_structured_answer():
    transit = McpTransit(server(), timeout_s=5)
    got = await transit.find_place("Azrieli", lang="en", near=(32.07, 34.79))
    assert got == {"got": {"text": "Azrieli", "near": "32.07,34.79", "lang": "en"}}
    got = await transit.find_place("Azrieli", lang="he", near=None)
    assert got["got"]["near"] is None


async def test_check_journey():
    transit = McpTransit(server(), timeout_s=5)
    legs = [
        {
            "trip_id": "T1",
            "service_date": "2026-12-09",
            "line_ref": 1,
            "board_code": 2,
            "alight_code": 3,
            "board_index": 0,
            "alight_index": 1,
        }
    ]
    assert (await transit.check_journey(legs, open=True))["got"] == {"legs": legs, "open": True}


async def test_plan_journey_omits_empty_arguments():
    transit = McpTransit(server(), timeout_s=5)
    args = {"origin": {"lat": 1}, "destination": {"lat": 2}, "sort": None}
    assert (await transit.plan_journey(args))["got"] == {"origin": {"lat": 1}, "sort": "fastest"}


@pytest.mark.parametrize("code", ["VALIDATION", "NOT_FOUND"])
async def test_refusals(code):
    transit = McpTransit(server(ToolError(f"{code}: nope")), timeout_s=5)
    # The real server strips the SDK's prefix; this one keeps it, as a safety net.
    with pytest.raises(TransitRefused) as raised:
        await transit.find_place("x", lang="he", near=None)
    assert (raised.value.code, raised.value.detail) == (code, "nope")


@pytest.mark.parametrize(
    "fail", [ToolError("UNAVAILABLE: Database unavailable"), RuntimeError("boom")]
)
async def test_unavailable(fail):
    transit = McpTransit(server(fail), timeout_s=5)
    with pytest.raises(TransitUnavailable):
        await transit.find_place("x", lang="he", near=None)


async def test_still_loading_its_timetable():
    """The words transit answers with (its test_mcp.py pins them too)."""
    fail = ToolError("UNAVAILABLE: journey planner is loading the timetable")
    with pytest.raises(TransitLoading):
        await McpTransit(server(fail), timeout_s=5).find_place("x", lang="he", near=None)


async def test_nothing_listening():
    transit = McpTransit("http://127.0.0.1:1/mcp", timeout_s=2)
    with pytest.raises(TransitUnavailable):
        await transit.find_place("x", lang="he", near=None)
