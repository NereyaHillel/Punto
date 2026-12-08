"""McpTransit against a small in-memory MCP server with transit's tool names."""

import pytest
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

from assistant.transit_tools import McpTransit, TransitRefused, TransitUnavailable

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
    async def plan_trip(origin: dict, destination: dict, sort: str = "fastest") -> Echo:
        return Echo(got={"origin": origin, "sort": sort})

    return mcp


async def test_returns_the_structured_answer():
    transit = McpTransit(server(), timeout_s=5)
    got = await transit.find_place("Azrieli", lang="en", near=(32.07, 34.79))
    assert got == {"got": {"text": "Azrieli", "near": "32.07,34.79", "lang": "en"}}
    got = await transit.find_place("Azrieli", lang="he", near=None)
    assert got["got"]["near"] is None


async def test_plan_trip_omits_empty_arguments():
    transit = McpTransit(server(), timeout_s=5)
    args = {"origin": {"lat": 1}, "destination": {"lat": 2}, "sort": None}
    assert (await transit.plan_trip(args))["got"] == {"origin": {"lat": 1}, "sort": "fastest"}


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


async def test_nothing_listening():
    transit = McpTransit("http://127.0.0.1:1/mcp", timeout_s=2)
    with pytest.raises(TransitUnavailable):
        await transit.find_place("x", lang="he", near=None)
