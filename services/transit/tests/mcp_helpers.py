"""Call transit's MCP tools from tests, with the SDK's in-memory client."""

from mcp import Client


def call_tool(client, name: str, args: dict):
    async def go():
        async with Client(client.app.state.mcp) as mcp:
            return await mcp.call_tool(name, args)

    return client.portal.call(go)  # the app's own event loop, where its engine lives


def list_tools(client) -> list:
    async def go():
        async with Client(client.app.state.mcp) as mcp:
            return (await mcp.list_tools()).tools

    return client.portal.call(go)


def answer(client, name: str, args: dict) -> dict:
    result = call_tool(client, name, args)
    assert not result.is_error, result.content[0].text
    return result.structured_content


def error(client, name: str, args: dict) -> str:
    result = call_tool(client, name, args)
    assert result.is_error, result.structured_content
    return result.content[0].text
