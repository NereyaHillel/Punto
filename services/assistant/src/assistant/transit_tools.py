"""The only code that talks to transit: its MCP tools (spec §4). The assistant owns no
bus data and no bus rules."""

import logging
import re
from typing import Protocol

from mcp import Client

log = logging.getLogger(__name__)

# `CODE: detail`, with or without the SDK's "Error executing tool x: " in front.
_REFUSAL = re.compile(r"^(?:Error executing tool \w+: )?(VALIDATION|NOT_FOUND): (.*)", re.S)


# transit's words for the first minute after it starts, before trips can be planned.
_LOADING = "loading the timetable"


class TransitUnavailable(Exception):
    pass


class TransitLoading(TransitUnavailable):
    """transit is up but still reading its timetable: it can plan in about a minute."""


class TransitRefused(Exception):
    """transit understood and said no: `code` is VALIDATION or NOT_FOUND."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


class Transit(Protocol):
    async def find_place(
        self, text: str, *, lang: str, near: tuple[float, float] | None
    ) -> dict: ...

    async def plan_journey(self, args: dict) -> dict: ...

    async def check_journey(self, legs: list[dict], *, open: bool = False) -> dict: ...

    async def next_buses(self, stop_code: int, line_ref: int) -> dict: ...

    async def stop_reliability(self, line_ref: int, stop_code: int, at: str) -> dict: ...


class McpTransit:
    def __init__(self, server, *, timeout_s: float) -> None:
        """`server`: transit's /mcp URL (or an in-memory server in tests)."""
        self._server = server
        self._timeout = timeout_s

    async def find_place(self, text: str, *, lang: str, near: tuple[float, float] | None) -> dict:
        args = {"text": text, "lang": lang, "near": f"{near[0]},{near[1]}" if near else None}
        return await self._call("find_place", args)

    async def plan_journey(self, args: dict) -> dict:
        return await self._call("plan_journey", args)

    async def check_journey(self, legs: list[dict], *, open: bool = False) -> dict:
        return await self._call("check_journey", {"legs": legs, "open": open})

    async def next_buses(self, stop_code: int, line_ref: int) -> dict:
        return await self._call("next_buses", {"stop_code": stop_code, "line_ref": line_ref})

    async def stop_reliability(self, line_ref: int, stop_code: int, at: str) -> dict:
        return await self._call(
            "stop_reliability", {"line_ref": line_ref, "stop_code": stop_code, "at": at}
        )

    async def _call(self, name: str, args: dict) -> dict:
        sent = {k: v for k, v in args.items() if v is not None}
        try:
            # A session per call: transit's server is stateless.
            async with Client(self._server, read_timeout_seconds=self._timeout) as client:
                result = await client.call_tool(name, sent)
        except Exception as exc:
            log.warning("transit unavailable for %s: %s", name, type(exc).__name__)
            raise TransitUnavailable(type(exc).__name__) from exc
        if result.is_error:
            text = result.content[0].text
            if refusal := _REFUSAL.match(text):
                raise TransitRefused(refusal[1], refusal[2])
            if _LOADING in text:
                log.info("transit is loading its timetable: no %s yet", name)
                raise TransitLoading(name)
            log.warning("transit failed for %s", name)
            raise TransitUnavailable(name)
        return result.structured_content
