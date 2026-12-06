"""transit's tables (spec §6). All times are timestamptz in UTC; delays in seconds.

Stops are keyed by the stop code on the sign: Stride's own stop ids change
every day (see the stride-api skill).
"""

from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    SmallInteger,
    Text,
    UniqueConstraint,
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


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


class Stop(Base):
    __tablename__ = "stops"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(Text)
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)


class Route(Base):
    __tablename__ = "routes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    line_ref: Mapped[int] = mapped_column(Integer, unique=True)
    short_name: Mapped[str] = mapped_column(Text)


class Trip(Base):
    __tablename__ = "trips"
    __table_args__ = (UniqueConstraint("route_id", "start_time"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id"))
    service_date: Mapped[date] = mapped_column(Date)
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StopTime(Base):
    __tablename__ = "stop_times"
    __table_args__ = (Index(None, "stop_id", "scheduled_time"),)

    trip_id: Mapped[int] = mapped_column(
        ForeignKey("trips.id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    stop_id: Mapped[int] = mapped_column(ForeignKey("stops.id"))
    scheduled_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StopStat(Base):
    __tablename__ = "stop_stats"
    __table_args__ = (
        CheckConstraint(f"day_type IN {DAY_TYPES!r}", name="day_type"),
        CheckConstraint("hour BETWEEN 0 AND 23", name="hour"),
    )

    line_ref: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    stop_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    hour: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    day_type: Mapped[str] = mapped_column(Text, primary_key=True)
    on_time_pct: Mapped[float | None] = mapped_column(Float)
    median_delay_s: Mapped[int | None] = mapped_column(Integer)
    p90_delay_s: Mapped[int | None] = mapped_column(Integer)
    n_buses: Mapped[int] = mapped_column(Integer)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
