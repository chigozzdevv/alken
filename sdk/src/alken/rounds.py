"""UTC deadlines and the local operating-day calendar for each product."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Market:
    timezone: str
    rt_minutes: int
    currency: str
    locations: tuple[str, ...]


MARKETS = {
    "ercot": Market(
        "America/Chicago", 15, "USD", ("HB_NORTH", "HB_HOUSTON", "HB_SOUTH", "HB_WEST")
    ),
    "caiso": Market(
        "America/Los_Angeles",
        5,
        "USD",
        ("TH_NP15_GEN-APND", "TH_SP15_GEN-APND", "TH_ZP26_GEN-APND"),
    ),
    "pjm": Market("America/New_York", 5, "USD", ("WESTERN HUB",)),
    "miso": Market(
        "Etc/GMT+5",
        5,
        "USD",
        (
            "ILLINOIS.HUB",
            "INDIANA.HUB",
            "MICHIGAN.HUB",
            "MINN.HUB",
            "ARKANSAS.HUB",
            "LOUISIANA.HUB",
            "TEXAS.HUB",
            "MS.HUB",
        ),
    ),
    "spp": Market("America/Chicago", 5, "USD", ("SPPNORTH_HUB", "SPPSOUTH_HUB")),
    "nyiso": Market("America/New_York", 5, "USD", ("N.Y.C.", "LONGIL", "CAPITL", "WEST")),
    "iso-ne": Market(
        "America/New_York",
        5,
        "USD",
        (
            ".H.INTERNAL_HUB",
            ".Z.MAINE",
            ".Z.NEWHAMPSHIRE",
            ".Z.VERMONT",
            ".Z.CONNECTICUT",
            ".Z.RHODEISLAND",
            ".Z.SEMASS",
            ".Z.WCMASS",
            ".Z.NEMASSBOST",
        ),
    ),
    "ieso": Market("Etc/GMT+5", 5, "CAD", ("Ontario Zonal Price",)),
    "nem": Market("Australia/Brisbane", 5, "AUD", ("NSW1", "QLD1", "VIC1", "SA1", "TAS1")),
    "wem": Market("Australia/Perth", 5, "AUD", ("WEM",)),
    "gb": Market("Europe/London", 30, "GBP", ("GB",)),
}

# Commit hour on D-1, default settlement day offset/hour, and stable market order.
_TABLE = {
    "day-ahead-1": (8, 0, 0, ("ieso",)),
    "day-ahead-2": (13, 0, 0, ("caiso", "miso")),
    "real-time-1": (13, 1, 16, ("nem", "wem")),
    "real-time-2": (22, 2, 8, ("gb", "caiso", "miso", "ieso")),
}

ACTIVE_LOCATIONS = {
    market: MARKETS[market].locations[0]
    for _, _, _, markets in _TABLE.values()
    for market in markets
}


def as_day(value: str | date) -> date:
    if type(value) is date:
        return value
    if isinstance(value, str):
        day = date.fromisoformat(value)
        if value == day.isoformat():
            return day
    raise ValueError("expected an ISO operating day (YYYY-MM-DD)")


@dataclass(frozen=True)
class Round:
    day: date
    name: str

    def __post_init__(self):
        if self.name not in _TABLE or type(self.day) is not date:
            raise ValueError("unknown round or invalid operating day")

    @property
    def id(self) -> str:
        return f"{self.day.isoformat()}/{self.name}"

    @property
    def mechanism(self) -> str:
        return self.name.rsplit("-", 1)[0]

    @property
    def markets(self) -> tuple[str, ...]:
        return _TABLE[self.name][3]

    @property
    def commit_at(self) -> datetime:
        return datetime.combine(self.day - timedelta(days=1), time(_TABLE[self.name][0]), UTC)

    @property
    def reveal_at(self) -> datetime:
        return self.commit_at + timedelta(minutes=30)

    @property
    def seed_at(self) -> datetime:
        return self.commit_at - timedelta(days=1)

    def checkpoint(self, template: str) -> datetime:
        if template not in {"storage", "producer", "consumer"}:
            raise ValueError("unknown asset template")
        _, offset, hour, _ = _TABLE[self.name]
        if template == "producer" and self.name == "day-ahead-2":
            offset, hour = 2, 8
        return datetime.combine(self.day + timedelta(days=offset), time(hour), UTC)


def get(round_id: str) -> Round:
    day, name = round_id.split("/")
    return Round(as_day(day), name)


def on(day: str | date) -> tuple[Round, ...]:
    return tuple(Round(as_day(day), name) for name in _TABLE)


def for_market(day: str | date, market: str, mechanism: str) -> Round:
    for round_ in on(day):
        if round_.mechanism == mechanism and market in round_.markets:
            return round_
    raise ValueError(f"unsupported market/product: {market}/{mechanism}")


def intervals(day: str | date, market: str, mechanism: str) -> tuple[datetime, ...]:
    if market not in MARKETS or mechanism not in ("day-ahead", "real-time"):
        raise ValueError("unknown market or price product")
    if mechanism == "day-ahead" and market in {"gb", "nem", "wem"}:
        raise ValueError("market has no day-ahead adapter")
    day = as_day(day)
    config = MARKETS[market]
    tz = ZoneInfo(config.timezone)
    start = datetime.combine(day, time(), tz).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time(), tz).astimezone(UTC)
    step = timedelta(minutes=60 if mechanism == "day-ahead" else config.rt_minutes)
    return tuple(start + i * step for i in range((end - start) // step))
