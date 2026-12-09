"""Answers for trips with changes (transfers design §7): POST /v2/trip-plans and
POST /v1/journey-checks, also used by the MCP tools."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncEngine

from transit.answers import LineOut, TripOut, TripPlanIn, WalkOut, _plan_time, _point
from transit.journeys.check import LegRef, check_journey
from transit.journeys.choose import Leg
from transit.journeys.plan import PlannedOption, plan_journeys
from transit.journeys.store import JourneyStore
from transit.journeys.trust import Basis, Reason, ReasonKind, Risk, Source, Trust, source
from transit.planner import PlanRequest
from transit.settings import Settings
from transit.stride import StrideClient


class StopCallOut(BaseModel):
    code: int
    name_he: str
    name_en: str | None
    lat: float
    lon: float
    time: datetime  # expected: the timetable time shifted by a live bus's delay
    scheduled_time: datetime
    stop_index: int  # its position in the trip, from 0 (a loop line passes a stop twice)


class LegOut(BaseModel):
    line: LineOut
    trip: TripOut
    board: StopCallOut
    alight: StopCallOut
    delay_min: int | None  # null (with gps_age_min) = timetable times only
    gps_age_min: int | None
    source: Source  # how the minutes are known: live GPS, old GPS, timetable


class ConnectionOut(BaseModel):
    walk_m: int  # 0: the change is at the same stop
    walk_min: int
    slack_min: int  # time to spare after the walk
    risk: Risk
    basis: Basis  # history: the incoming line's delays at that stop; default: a fixed rule
    fallback_min: int | None  # the next bus of the next line there, minutes after; null: none soon


class ReasonOut(BaseModel):
    """The one fact that decided `trust`, with its numbers."""

    kind: ReasonKind
    stop_code: int | None
    line: str | None
    slack_min: int | None
    delay_min: int | None
    on_time_pct: int | None
    gps_age_min: int | None
    stop_name_he: str | None  # the stop `stop_code` names
    stop_name_en: str | None


class JourneyOut(BaseModel):
    id: str
    legs: list[LegOut]
    connections: list[ConnectionOut]
    access_walk: WalkOut
    egress_walk: WalkOut
    leave_at: datetime
    arrive_at: datetime
    total_min: int
    walk_m: int  # all walking: to the first stop, between stops, from the last stop
    buses: int
    slower_than_walking: bool
    trust: Trust  # how much to trust the whole route
    trust_reason: ReasonOut | None  # null when green


class TripPlanV2Out(BaseModel):
    options: list[JourneyOut]
    walk_direct: WalkOut
    walk_suggested: bool  # walking all the way is short: suggest it first
    empty_reason: (
        Literal["no_stops_near_origin", "no_stops_near_destination", "no_service", "no_route"]
        | None
    )
    next_departure: JourneyOut | None


def reason_out(reason: Reason | None) -> ReasonOut | None:
    if reason is None:
        return None
    return ReasonOut(
        kind=reason.kind,
        stop_code=reason.stop_code,
        line=reason.line,
        slack_min=reason.slack_min,
        delay_min=reason.delay_min,
        on_time_pct=reason.on_time_pct,
        gps_age_min=reason.gps_age_min,
        stop_name_he=reason.stop_name_he,
        stop_name_en=reason.stop_name_en,
    )


def _call(call, index: int) -> StopCallOut:
    s = call.stop
    return StopCallOut(
        stop_index=index,
        code=s.code,
        name_he=s.name_he,
        name_en=s.name_en,
        lat=s.lat,
        lon=s.lon,
        time=call.time,
        scheduled_time=call.scheduled_time,
    )


def _leg(leg: Leg, settings: Settings) -> LegOut:
    live = leg.live
    return LegOut(
        line=LineOut(
            short_name=leg.line.short_name,
            line_ref=leg.line.line_ref,
            agency_id=leg.line.agency_id,
            headsign=leg.headsign,
        ),
        trip=TripOut(id=leg.trip_id, service_date=leg.service_date),
        board=_call(leg.board, leg.board_index),
        alight=_call(leg.alight, leg.alight_index),
        delay_min=round(live.delay_s / 60) if live else None,
        gps_age_min=live.gps_age_min if live else None,
        source=source(live.gps_age_min if live else None, settings),
    )


def journey_out(o: PlannedOption, settings: Settings) -> JourneyOut:
    x = o.journey
    return JourneyOut(
        id=x.id,
        legs=[_leg(leg, settings) for leg in x.legs],
        connections=[
            ConnectionOut(
                walk_m=c.walk.walk_m,
                walk_min=c.walk.walk_min,
                slack_min=c.slack_min,
                risk=risk,
                basis=basis,
                fallback_min=c.fallback_min,
            )
            for c, (risk, basis) in zip(x.connections, o.risks, strict=True)
        ],
        access_walk=WalkOut(walk_m=x.access.walk_m, walk_min=x.access.walk_min),
        egress_walk=WalkOut(walk_m=x.egress.walk_m, walk_min=x.egress.walk_min),
        leave_at=x.leave_at,
        arrive_at=x.arrive_at,
        total_min=x.total_min,
        walk_m=x.walk_m,
        buses=len(x.legs),
        slower_than_walking=x.slower_than_walking,
        trust=o.trust,
        trust_reason=reason_out(o.reason),
    )


async def trip_plan_v2(
    store: JourneyStore,
    engine: AsyncEngine,
    settings: Settings,
    *,
    body: TripPlanIn,
    now: datetime,
    stride: StrideClient | None,
) -> TripPlanV2Out:
    req = PlanRequest(
        origin=_point(body.origin, "origin"),
        destination=_point(body.destination, "destination"),
        time=_plan_time(body.time, now, settings.plan_past_minutes, settings.plan_horizon_days),
        time_type=body.time_type,
        sort=body.sort,
        walk_radius_m=body.walk_radius_m or int(settings.stop_radius_m),
    )
    plan = await plan_journeys(store, engine, req, settings=settings, now=now, stride=stride)
    nxt = plan.next_departure
    return TripPlanV2Out(
        options=[journey_out(o, settings) for o in plan.options],
        walk_direct=WalkOut(walk_m=plan.walk_direct.walk_m, walk_min=plan.walk_direct.walk_min),
        walk_suggested=plan.walk_suggested,
        empty_reason=plan.empty_reason,
        next_departure=journey_out(nxt, settings) if nxt else None,
    )


# --- POST /v1/journey-checks ---------------------------------------------------------------


class LegRefIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trip_id: str = Field(description="legs[].trip.id from trip-plans")
    service_date: date
    line_ref: int
    board_code: int
    alight_code: int
    board_index: int | None = Field(None, ge=0, description="board.stop_index from trip-plans")
    alight_index: int | None = Field(None, ge=0, description="alight.stop_index from trip-plans")


class JourneyCheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    legs: list[LegRefIn] = Field(min_length=1, max_length=3)
    open: bool = Field(False, description="The card is open: also fetch missing figures")


class LegCheckOut(BaseModel):
    minutes: int | None  # until the bus is at the boarding stop
    eta: datetime
    delay_min: int | None  # null: no live bus for this trip
    gps_age_min: int | None
    source: Source
    passed: Literal["no", "maybe", "yes"]  # maybe: by its delay only, not its GPS


class JourneyCheckOut(BaseModel):
    legs: list[LegCheckOut]
    connections: list[ConnectionOut]
    trust: Trust
    trust_reason: ReasonOut | None
    catchable: bool  # false: the first bus has left, or a late bus broke a change


async def journey_check(
    store: JourneyStore,
    engine: AsyncEngine,
    stride: StrideClient,
    reliability,
    settings: Settings,
    *,
    body: JourneyCheckIn,
    now: datetime,
) -> JourneyCheckOut:
    refs = [
        LegRef(
            x.trip_id,
            x.service_date,
            x.line_ref,
            x.board_code,
            x.alight_code,
            x.board_index,
            x.alight_index,
        )
        for x in body.legs
    ]
    state = await check_journey(
        store, engine, stride, reliability, refs, open_card=body.open, now=now, settings=settings
    )
    out = journey_out(state.option, settings)
    return JourneyCheckOut(
        legs=[
            LegCheckOut(
                minutes=leg.minutes,
                eta=leg.eta,
                delay_min=leg.delay_min,
                gps_age_min=leg.gps_age_min,
                source=source(leg.gps_age_min, settings),
                passed=leg.passed,
            )
            for leg in state.legs
        ],
        connections=out.connections,
        trust=out.trust,
        trust_reason=out.trust_reason,
        catchable=state.catchable,
    )
