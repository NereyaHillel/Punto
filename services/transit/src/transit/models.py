"""transit's tables, mirroring the SQL migrations (test_models_match_schema checks it).

The bus timetable lives in schema `gtfs` (loaded nightly from the Ministry of
Transport GTFS file, migration 002). Inside `gtfs`, stops join on the GTFS
`stop_id`; everywhere else a stop is identified by its sign `code`.
Timetable times are seconds since the service day's midnight (local), and can
exceed 86400 for trips after midnight. `gtfs.feed` (one bookkeeping row, no key)
is used only by the loader and has no model.
"""

from datetime import date, datetime

from sqlalchemy import (
    ARRAY,
    REAL,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    Integer,
    MetaData,
    SmallInteger,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

DAY_TYPES = ("sun_thu", "fri", "sat")
GTFS_SCHEMA = {"schema": "gtfs"}  # __table_args__ for the timetable tables


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _key(type_=Integer):
    return mapped_column(type_, primary_key=True, autoincrement=False)


class GtfsRoute(Base):
    __tablename__ = "routes"
    __table_args__ = GTFS_SCHEMA

    line_ref: Mapped[int] = _key()
    agency_id: Mapped[int] = mapped_column(Integer)
    short_name: Mapped[str] = mapped_column(Text)
    long_name: Mapped[str] = mapped_column(Text)


class GtfsStop(Base):
    __tablename__ = "stops"
    __table_args__ = GTFS_SCHEMA

    id: Mapped[int] = _key()
    code: Mapped[int] = mapped_column(Integer, index=True)  # shared by a station's platforms
    name: Mapped[str] = mapped_column(Text)
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    name_en: Mapped[str | None] = mapped_column(Text)
    city_he: Mapped[str | None] = mapped_column(Text)
    city_en: Mapped[str | None] = mapped_column(Text)


class GtfsCalendar(Base):
    __tablename__ = "calendar"
    __table_args__ = GTFS_SCHEMA

    service_id: Mapped[int] = _key()
    sun: Mapped[bool] = mapped_column(Boolean)
    mon: Mapped[bool] = mapped_column(Boolean)
    tue: Mapped[bool] = mapped_column(Boolean)
    wed: Mapped[bool] = mapped_column(Boolean)
    thu: Mapped[bool] = mapped_column(Boolean)
    fri: Mapped[bool] = mapped_column(Boolean)
    sat: Mapped[bool] = mapped_column(Boolean)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)


class GtfsTrip(Base):
    __tablename__ = "trips"
    __table_args__ = GTFS_SCHEMA

    id: Mapped[str] = _key(Text)
    line_ref: Mapped[int] = mapped_column(Integer, index=True)
    service_id: Mapped[int] = mapped_column(Integer)
    headsign: Mapped[str] = mapped_column(Text)
    direction_id: Mapped[int | None] = mapped_column(SmallInteger)
    shape_id: Mapped[str | None] = mapped_column(Text)


class GtfsShape(Base):
    __tablename__ = "shapes"
    __table_args__ = GTFS_SCHEMA

    id: Mapped[str] = _key(Text)
    lats: Mapped[list[float]] = mapped_column(ARRAY(REAL))
    lons: Mapped[list[float]] = mapped_column(ARRAY(REAL))


class GtfsStopTime(Base):
    __tablename__ = "stop_times"
    __table_args__ = GTFS_SCHEMA

    trip_id: Mapped[str] = _key(Text)
    seq: Mapped[int] = _key()
    stop_id: Mapped[int] = mapped_column(Integer)
    arrival_s: Mapped[int] = mapped_column(Integer)
    departure_s: Mapped[int] = mapped_column(Integer)
    pickup_type: Mapped[int] = mapped_column(SmallInteger)
    drop_off_type: Mapped[int] = mapped_column(SmallInteger)


class StopStat(Base):
    """Reliability results (step 6). `stop_id` holds the stop's sign code."""

    __tablename__ = "stop_stats"
    __table_args__ = (
        CheckConstraint(f"day_type IN {DAY_TYPES!r}", name="day_type"),
        CheckConstraint("hour BETWEEN -1 AND 23", name="hour"),  # -1: whole day type,
    )

    line_ref: Mapped[int] = _key()
    stop_id: Mapped[int] = _key()
    hour: Mapped[int] = _key(SmallInteger)
    day_type: Mapped[str] = mapped_column(Text, primary_key=True)
    on_time_pct: Mapped[float | None] = mapped_column(Float)
    median_delay_s: Mapped[int | None] = mapped_column(Integer)
    p90_delay_s: Mapped[int | None] = mapped_column(Integer)
    n_buses: Mapped[int] = mapped_column(Integer)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StopStatRun(Base):
    """That a line + stop was computed (even with nothing usable)."""

    __tablename__ = "stop_stats_runs"

    line_ref: Mapped[int] = _key()
    stop_id: Mapped[int] = _key()
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_from: Mapped[date] = mapped_column(Date)
    window_to: Mapped[date] = mapped_column(Date)
