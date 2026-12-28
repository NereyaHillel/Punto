"""How much to trust a route (transfers design §5; spec §2 colour table). Pure.

A change's risk compares its slack with how late the incoming line usually is at that
stop (median) and on a bad day (p90). The route's colour: red when it is more likely to
fail than not, orange when something is uncertain, else green. "We don't know" is never
red. Each bus's `source` says how its minutes are known; it is not the colour.
"""

from dataclasses import dataclass
from typing import Literal

from transit.green import why_not_green
from transit.reliability import Figure
from transit.settings import Settings

type Risk = Literal["safe", "tight", "likely_miss", "unknown"]
type Basis = Literal["history", "default"]
type Source = Literal["live", "old_gps", "timetable"]
type Trust = Literal["green", "orange", "red"]
type ReasonKind = Literal[
    "change_risk",
    "line_reliability",
    "first_bus_gps",
    "first_bus_missing",
    "live_unavailable",
    "no_history",
    "line_varies",
    "bus_far",
]


@dataclass(frozen=True)
class Reason:
    """The one fact that decided the colour, with its numbers (from tools only)."""

    kind: ReasonKind
    stop_code: int | None = None
    line: str | None = None
    slack_min: int | None = None
    delay_min: int | None = None  # the median or p90 that decided
    on_time_pct: int | None = None
    gps_age_min: int | None = None
    stop_name_he: str | None = None
    stop_name_en: str | None = None


@dataclass(frozen=True)
class FirstBus:
    gps_age_min: int | None
    started_min_ago: float  # negative: its trip hasn't started yet
    live_available: bool
    checked: bool = True  # live data was looked at for this very bus: "missing" means something
    minutes: int = 0  # until it is expected at the rider's stop
    may_have_passed: bool = False  # by our time it did; its last GPS was before the stop
    boarded: bool = False  # the rider is on it: only what is ahead of them counts


@dataclass(frozen=True)
class ChangeFacts:
    slack_min: int
    incoming_line: str
    stop_code: int
    figure: Figure | None  # the incoming line at its alighting stop; None = no usable figure
    live_broken: bool = False  # its live delay already ate the slack
    stop_name_he: str | None = None
    stop_name_en: str | None = None


@dataclass(frozen=True)
class LineFacts:
    line: str
    stop_code: int  # its boarding stop
    on_time_pct: int | None  # None = no usable figure
    stop_name_he: str | None = None
    stop_name_en: str | None = None
    steady_pct: int | None = None  # of the same figure; asked of the first line only


def source(gps_age_min: int | None, settings: Settings) -> Source:
    if gps_age_min is None or gps_age_min > settings.gps_stale_minutes:
        return "timetable"
    return "live" if gps_age_min <= settings.gps_fresh_minutes else "old_gps"


def _usable(figure: Figure | None) -> Figure | None:
    if figure is None or figure.scope is None or figure.median_delay_min is None:
        return None
    return figure


def connection_risk(c: ChangeFacts, settings: Settings) -> tuple[Risk, Basis]:
    fig = _usable(c.figure)
    if c.live_broken:
        return "likely_miss", "history" if fig else "default"
    if fig is None:
        return ("tight" if c.slack_min < settings.transfer_tight_minutes else "unknown"), "default"
    if c.slack_min < fig.median_delay_min:
        return "likely_miss", "history"
    if c.slack_min < fig.p90_delay_min:
        return "tight", "history"
    return "safe", "history"


# From the safest to the worst.
RISKS: tuple[Risk, ...] = ("safe", "unknown", "tight", "likely_miss")


def room_needed(figure: Figure | None, settings: Settings, *, bad_day: bool) -> float:
    """The slack that takes a change from this line out of "tight" (`bad_day`), or only out
    of "likely_miss"."""
    fig = _usable(figure)
    if fig is None:
        delay = settings.transfer_tight_minutes
    else:
        delay = fig.p90_delay_min if bad_day else fig.median_delay_min
    return max(delay, settings.transfer_min_slack_minutes)


def _change_reason(c: ChangeFacts, risk: Risk) -> Reason:
    fig = _usable(c.figure)
    delay = None
    if fig:
        delay = fig.median_delay_min if risk == "likely_miss" else fig.p90_delay_min
    return Reason(
        "change_risk",
        stop_code=c.stop_code,
        line=c.incoming_line,
        slack_min=c.slack_min,
        delay_min=delay,
        stop_name_he=c.stop_name_he,
        stop_name_en=c.stop_name_en,
    )


def route_trust(
    first: FirstBus, lines: list[LineFacts], changes: list[ChangeFacts], settings: Settings
) -> tuple[Trust, Reason | None]:
    """The colour and the first reason that applies, red reasons before orange ones."""
    risks = [(c, connection_risk(c, settings)[0]) for c in changes]
    for c, risk in risks:
        if risk == "likely_miss":
            return "red", _change_reason(c, risk)
    if (
        not first.boarded
        and first.live_available
        and first.checked
        and first.gps_age_min is None
        and first.started_min_ago > settings.gps_stale_minutes
    ):
        return "red", Reason("first_bus_missing")
    for c, risk in risks:
        if risk == "tight":
            return "orange", _change_reason(c, risk)
    if not first.live_available:
        return "orange", Reason("live_unavailable")
    for c, risk in risks:
        if risk == "unknown":
            return "orange", Reason(
                "no_history",
                stop_code=c.stop_code,
                line=c.incoming_line,
                stop_name_he=c.stop_name_he,
                stop_name_en=c.stop_name_en,
            )
    for line in lines[1:] if first.boarded else lines:
        if line.on_time_pct is None:
            return "orange", Reason(
                "no_history",
                stop_code=line.stop_code,
                line=line.line,
                stop_name_he=line.stop_name_he,
                stop_name_en=line.stop_name_en,
            )
    # The first bus is live, so what counts is whether our time for it is usually right. A
    # later bus is known by its timetable: does its line keep to it?
    why = None
    if not first.boarded:
        why = why_not_green(first.gps_age_min, first.minutes, lines[0].steady_pct, settings)
        if first.may_have_passed:
            why = why or "first_bus_gps"
    if why == "line_varies":
        return "orange", Reason(
            why,
            stop_code=lines[0].stop_code,
            line=lines[0].line,
            stop_name_he=lines[0].stop_name_he,
            stop_name_en=lines[0].stop_name_en,
        )
    for line in lines[1:]:
        if line.on_time_pct < settings.on_time_pct_green:
            return "orange", Reason(
                "line_reliability",
                stop_code=line.stop_code,
                line=line.line,
                on_time_pct=line.on_time_pct,
                stop_name_he=line.stop_name_he,
                stop_name_en=line.stop_name_en,
            )
    if why:
        return "orange", Reason(why, gps_age_min=first.gps_age_min)
    return "green", None
