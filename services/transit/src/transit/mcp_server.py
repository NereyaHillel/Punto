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
from transit.journey_answers import (
    JourneyCheckIn,
    JourneyCheckOut,
    LegRefIn,
    TripPlanV2Out,
    journey_check,
    trip_plan_v2,
)
from transit.nominatim import Lang
from transit.planner import Sort
from transit.problems import Problem
from transit.trip_candidates import TimeType

log = logging.getLogger(__name__)

INSTRUCTIONS = (
    "Bus trips in Israel. Start with find_place for coordinates, then plan_trip (one bus) "
    "or plan_journey (with changes between buses). "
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

    @mcp.tool()
    @_errors
    async def plan_journey(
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
    ) -> TripPlanV2Out:
        """Up to 5 options with 1 to 3 buses, changing at the same stop or after a short
        walk. Each option has `legs` (line number `short_name`, `line_ref`, trip id and
        date, where and when to get on and off), `connections` between legs (walk,
        `slack_min` to spare, `risk`: safe / tight / likely_miss / unknown, and
        `fallback_min`: the next bus of that line there if this one is missed), and
        `trust`: how much to trust the whole route (green / orange / red) with
        `trust_reason`, the one fact that decided it. `walk_direct` is walking all the
        way; `walk_suggested` means it is short. No options come with `empty_reason`."""
        body = TripPlanIn(
            origin=origin,
            destination=destination,
            time=time,
            time_type=time_type,
            sort=sort,
            walk_radius_m=walk_radius_m,
        )
        return await trip_plan_v2(
            state.journeys,
            state.engine,
            state.settings,
            body=body,
            now=state.now(),
            stride=state.stride,
        )

    @mcp.tool()
    @_errors
    async def check_journey(
        legs: Annotated[
            list[LegRefIn],
            Field(
                min_length=1,
                max_length=3,
                description="An option's legs from plan_journey: trip id, service date, "
                "line_ref, and the board and alight stop codes",
            ),
        ],
        open: Annotated[bool, Field(description="The rider has this option open")] = False,
    ) -> JourneyCheckOut:
        """A route from plan_journey as it stands now: each bus's `minutes`, its delay and
        how its time is known (`source`: live / old_gps / timetable), whether it has passed,
        each change's `slack_min` with expected times, its `risk` and `fallback_min`, and
        `trust` with `trust_reason`. `catchable` false: the first bus has left or a late bus
        broke a change. Use it for "will I make the change?" or "why orange?"."""
        body = JourneyCheckIn(legs=legs, open=open)
        return await journey_check(
            state.journeys,
            state.engine,
            state.stride,
            state.reliability,
            state.settings,
            body=body,
            now=state.now(),
        )

    return mcp
