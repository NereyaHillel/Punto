"""transit's MCP tools at /mcp (step 8 design:
docs/superpowers/specs/2026-12-08-mcp-server-design.md). A tool only translates: the
work is the function in answers.py that its REST endpoint uses too.

The docstrings are what the calling AI reads. Errors read `CODE: detail` with the same
codes as REST."""

import functools
import logging
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Annotated

from fastapi import FastAPI
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from pydantic import AwareDatetime, Field, NaiveDatetime, ValidationError
from sqlalchemy.exc import OperationalError

from transit.answers import (
    MAX_INT,
    WALK_RADIUS_M,
    ArrivalsOut,
    BusPositionOut,
    PlacesOut,
    PointIn,
    ReliabilityOut,
    TripPlanIn,
    TripPlanOut,
    arrivals_answer,
    next_stops_only,
    places,
    reliability_answer,
    tracking_answer,
    trip_plan,
)
from transit.nominatim import Lang
from transit.planner import Sort
from transit.problems import Problem
from transit.trip_candidates import TimeType

log = logging.getLogger(__name__)

INSTRUCTIONS = (
    "Bus trips in Israel. Start with find_place for coordinates, then plan_trip. "
    "All times are Israel local time. Quote only numbers these tools return."
)


LineRef = Annotated[
    int,
    Field(
        ge=0,
        le=MAX_INT,
        description="`line.line_ref` from plan_trip: one line in one direction. "
        "NOT the number on the bus",
    ),
]
StopCode = Annotated[int, Field(ge=0, le=MAX_INT, description="The code on the stop's sign")]


class _Server(MCPServer):
    async def call_tool(self, name, arguments, context=None):
        """Every error we mean to send starts with its code; the SDK would put its own
        words first. A misspelled argument is refused: the SDK would ignore it, and the
        caller would believe it had been applied."""
        tool = next((t for t in await self.list_tools() if t.name == name), None)
        if tool is None:
            raise ToolError("NOT_FOUND: no such tool")
        if unknown := sorted(set(arguments) - set(tool.input_schema.get("properties", {}))):
            raise ToolError(f"VALIDATION: unknown argument(s): {', '.join(unknown)}")
        try:
            return await super().call_tool(name, arguments, context)
        except UnexpectedToolError:
            raise  # our bug, not the caller's: stays bare, and is logged with a traceback
        except ToolError as exc:
            cause = exc.__cause__
            if isinstance(cause, ValidationError):  # the arguments
                problems = "; ".join(
                    f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in cause.errors()
                )
                raise ToolError(f"VALIDATION: {problems}") from cause
            # Raised by _errors: its own text, without the SDK's words around it.
            raise ToolError(str(cause or exc)) from cause


def _errors[**P, R](tool: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    """The REST error codes as tool errors. Anything else stays a bare failure."""

    @functools.wraps(tool)  # the SDK reads the tool's own signature and docstring
    async def run(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await tool(*args, **kwargs)
        except Problem as exc:
            raise ToolError(f"{exc.code}: {exc.detail}") from exc
        except OperationalError as exc:
            # Type only: the exception text can contain the connection URL.
            log.warning("DB unavailable in %s: %s", tool.__name__, type(exc).__name__)
            raise ToolError("UNAVAILABLE: Database unavailable") from None

    return run


def build_mcp(app: FastAPI) -> MCPServer:
    """The server and its tools. Shared clients are read from `app.state` at call time
    (they are created when the app starts)."""
    mcp = _Server("punto-transit", instructions=INSTRUCTIONS)
    state = app.state

    @mcp.tool()
    @_errors
    async def find_place(
        text: Annotated[str, Field(description="A stop name or code, a place or an address")],
        near: Annotated[str | None, Field(description="'lat,lon': prefer stops near here")] = None,
        lang: Annotated[Lang, Field(description="Language of place and address names")] = "he",
    ) -> PlacesOut:
        """Find where something is: matching bus stops, then places and addresses, each
        with coordinates. `places_unavailable` means only stops could be searched."""
        return await places(
            state.engine, state.nominatim, state.settings, q=text, near=near, lang=lang
        )

    @mcp.tool()
    @_errors
    async def plan_trip(
        origin: Annotated[PointIn, Field(description="Coordinates from find_place")],
        destination: Annotated[PointIn, Field(description="Coordinates from find_place")],
        time: Annotated[
            AwareDatetime | NaiveDatetime | None,
            Field(description="ISO 8601, Israel local if without an offset. Default: now"),
        ] = None,
        time_type: Annotated[
            TimeType, Field(description="Whether `time` is when to leave or to arrive")
        ] = "depart_at",
        sort: Sort = "fastest",
        walk_radius_m: Annotated[
            int | None,
            Field(
                ge=WALK_RADIUS_M[0],
                le=WALK_RADIUS_M[1],
                description="How far to look for stops; raise it for 'more walking'",
            ),
        ] = None,
    ) -> TripPlanOut:
        """Up to 5 direct bus options, one per line. Each has the line's number
        (`short_name`) and `line_ref`, the trip id and date, and where and when to get on
        and off. When an option has `delay_min`, its times are expected from the bus's
        live position (`gps_age_min` old); when `delay_min` is null they are timetable
        times only. No options come with `empty_reason`."""
        body = TripPlanIn(
            origin=origin,
            destination=destination,
            time=time,
            time_type=time_type,
            sort=sort,
            walk_radius_m=walk_radius_m,
        )
        return await trip_plan(
            state.engine, state.settings, body=body, now=state.now(), stride=state.stride
        )

    @mcp.tool()
    @_errors
    async def stop_reliability(
        line_ref: LineRef,
        stop_code: StopCode,
        at: Annotated[
            AwareDatetime | NaiveDatetime | None,
            Field(description="When the rider boards; Israel local. Default: now"),
        ] = None,
    ) -> ReliabilityOut:
        """How often a line is on time at a stop over the last 30 days, with the typical
        (median) and bad-day (p90) delay. `line_ref` comes from plan_trip and is not the
        number on the bus. `status: calculating` means the figures are being worked out:
        ask again in 30 to 60 seconds."""
        return await reliability_answer(
            state.engine,
            state.reliability,
            state.settings,
            line_ref=line_ref,
            code=stop_code,
            at=at,
            now=state.now(),
        )

    @mcp.tool()
    @_errors
    async def next_buses(stop_code: StopCode, line_ref: LineRef) -> ArrivalsOut:
        """The next buses of a line at a stop: minutes, how late, how old the GPS is, and
        a colour for how far to trust it (green, orange, red = timetable only).
        `line_ref` comes from plan_trip and is not the number on the bus."""
        return await arrivals_answer(
            state.engine,
            state.stride,
            state.settings,
            code=stop_code,
            line_ref=line_ref,
            now=state.now(),
        )

    @mcp.tool()
    @_errors
    async def bus_position(
        trip_id: Annotated[str, Field(description="`trip.id` from plan_trip or next_buses")],
        service_date: Annotated[date, Field(description="`trip.service_date` with that id")],
    ) -> BusPositionOut:
        """Where one trip's bus should be now, `live` from recent GPS or `estimated` from
        the timetable, with its next stops and when it is expected at them."""
        found = await tracking_answer(
            state.engine,
            state.stride,
            state.route_lines,
            state.settings,
            trip_id=trip_id,
            service_date=service_date,
            now=state.now(),
        )
        return next_stops_only(found, state.settings.mcp_next_stops)

    return mcp
