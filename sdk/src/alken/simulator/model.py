"""Numerical primitives shared by the forward model and hindsight optimizer."""

import re
from dataclasses import dataclass, replace
from decimal import ROUND_CEILING, ROUND_FLOOR, Context, Decimal, InvalidOperation, localcontext
from fractions import Fraction
from functools import wraps

D = Decimal
ZERO = D(0)
ONE = D(1)
GRID = D("0.001")
MODEL_VERSION = "alken/dispatch/1"
WIRE_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)\.[0-9]{3}\Z")
MODEL_CONTEXT = Context(prec=50)


def fixed_context(function):
    @wraps(function)
    def run(*args, **kwargs):
        with localcontext(MODEL_CONTEXT):
            return function(*args, **kwargs)

    return run


def number(value):
    try:
        n = D(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"invalid decimal {value!r}") from exc
    if not n.is_finite() or abs(n) > D("1e18"):
        raise ValueError("nonfinite or unrepresentable numeric input")
    return n


def series(values, count, label):
    if not isinstance(values, (list, tuple)) or len(values) != count:
        raise ValueError(f"{label} must contain exactly {count} values")
    return [number(v) for v in values]


def wire_values(proposal, key, count):
    values = proposal.get(key)
    if not isinstance(values, (list, tuple)) or len(values) != count:
        raise ValueError(f"{key} must contain exactly {count} wire values")
    if any(not isinstance(v, str) or not WIRE_NUMBER.fullmatch(v) for v in values):
        raise ValueError(f"{key} requires three-decimal strings")
    return [number(v) for v in values]


def floor_grid(value):
    return value.quantize(GRID, rounding=ROUND_FLOOR)


def ceil_grid(value):
    return value.quantize(GRID, rounding=ROUND_CEILING)


def wire(value):
    if value != value.quantize(GRID):
        raise ValueError("action not on the executable grid")
    return format(value or ZERO, ".3f")


def clip(request, low, high):
    lo, hi = ceil_grid(low), floor_grid(high)
    if hi < lo:
        raise ValueError("no feasible action on the executable grid")
    return min(max(request, lo), hi)


@dataclass(frozen=True)
class Battery:
    power: Decimal
    capacity: Decimal
    efficiency: Decimal
    wear: Decimal
    start: Decimal
    end: Decimal | None

    @classmethod
    def load(cls, asset):
        fields = [
            "power_mw",
            "energy_mwh",
            "round_trip_efficiency",
            "wear_cost_per_mwh",
            "start_energy_mwh",
        ]
        try:
            battery = cls(
                *(number(asset[k]) for k in fields),
                number(asset["end_energy_mwh"]) if "end_energy_mwh" in asset else None,
            )
        except (KeyError, TypeError) as exc:
            raise ValueError("missing battery parameters or starting state") from exc
        if battery.power <= 0 or battery.capacity <= 0 or not ZERO < battery.efficiency <= ONE:
            raise ValueError("invalid battery power, capacity or efficiency")
        if battery.wear < 0 or not ZERO <= battery.start <= battery.capacity:
            raise ValueError("invalid wear cost or starting charge")
        if battery.end is not None and not ZERO <= battery.end <= battery.capacity:
            raise ValueError("invalid required terminal charge")
        return battery

    @property
    def scale(self):
        # Internal inventory is 60 * sqrt(eta) * stored MWh. On the tick grid
        # this makes every state increment exact, including five-minute steps.
        return D(60) * self.efficiency.sqrt()

    def bounds(self, inventory, minutes):
        discharge = min(self.power, inventory / minutes)
        charge = min(
            self.power, (self.capacity * self.scale - inventory) / (self.efficiency * minutes)
        )
        return -charge, discharge

    def advance(self, inventory, action, minutes):
        return inventory - minutes * (action if action >= 0 else self.efficiency * action)


@dataclass(frozen=True)
class Consumer:
    low: Decimal
    high: Decimal
    ramp: Decimal
    requirement: Decimal
    value: Decimal
    start: Decimal
    target_ticks: int | None = None

    @classmethod
    def load(cls, asset):
        fields = [
            "min_mw",
            "max_mw",
            "ramp_mw_per_hour",
            "min_energy_mwh",
            "value_per_mwh",
            "start_load_mw",
        ]
        try:
            obj = cls(*(number(asset[k]) for k in fields))
        except (KeyError, TypeError) as exc:
            raise ValueError("missing consumer parameters or starting state") from exc
        if (
            not ZERO <= obj.low <= obj.start <= obj.high
            or obj.high <= 0
            or min(obj.ramp, obj.requirement) < 0
        ):
            raise ValueError("invalid consumer limits or starting load")
        return obj

    @fixed_context
    def with_target(self, target, count, minutes):
        energy = number(target)
        if energy <= 0 or energy < self.requirement:
            raise ValueError("Daily energy must be positive and meet the asset minimum.")
        if energy * 60 < GRID * minutes:
            raise ValueError("Daily energy is below one executable load step.")
        ticks = Fraction(energy) * 60 / (Fraction(GRID) * int(minutes))
        if ticks.denominator != 1:
            raise ValueError("Choose a daily energy target compatible with 0.001 MW load steps.")

        width = self.ramp * minutes / 60
        low = high = self.start
        minimum = maximum = ZERO
        for _ in range(count):
            low = ceil_grid(max(self.low, low - width))
            high = floor_grid(min(self.high, high + width))
            if low > high:
                raise ValueError("no feasible action on the executable grid")
            minimum += low
            maximum += high
        if not minimum <= ticks.numerator * GRID <= maximum or (
            width < GRID and ticks.numerator % count
        ):
            raise ValueError("Daily energy is unreachable with this starting load and ramp limit.")
        return replace(self, target_ticks=ticks.numerator)


def dimensions(scenario):
    count = scenario.get("intervals")
    interval = scenario.get("interval_minutes")
    if type(count) is not int or not 1 <= count <= 300 or interval not in (5, 15, 30, 60):
        raise ValueError("invalid interval count or duration")
    return count, D(interval)


def asset_model(scenario):
    try:
        name, asset = scenario["template"], scenario["asset"]
        if "target_energy_mwh" in scenario:
            if name != "consumer" or scenario.get("source") != "private":
                raise ValueError("Daily energy targets require a private flexible load.")
            return Consumer.load(asset).with_target(
                scenario["target_energy_mwh"], *dimensions(scenario)
            )
        if name == "storage":
            return Battery.load(asset)
        if name == "consumer":
            return Consumer.load(asset)
        if name == "producer":
            if type(asset["grid_charging"]) is not bool:
                raise ValueError("grid_charging must be boolean")
            if min(number(asset["capacity_mw"]), number(asset["connection_mw"])) <= 0:
                raise ValueError("invalid producer capacity")
            if number(asset["production_credit_per_mwh"]) < 0:
                raise ValueError("invalid production credit")
            return Battery.load(asset["battery"])
    except (KeyError, TypeError) as exc:
        raise ValueError("missing scenario or asset fields") from exc
    raise ValueError("unknown asset template")


def enforce_load(scenario):
    return scenario.get("source") in {"customer", "private"}
