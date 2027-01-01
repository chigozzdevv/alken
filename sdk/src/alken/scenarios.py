"""Reproducible public scenarios; private assignments never enter this list."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256

from .protocol import opt_in_message
from .rounds import ACTIVE_LOCATIONS, MARKETS, Round, intervals

_STORAGE = {
    "power_mw",
    "energy_mwh",
    "round_trip_efficiency",
    "wear_cost_per_mwh",
    "start_energy_mwh",
}
_PRODUCER = {
    "plant",
    "capacity_mw",
    "connection_mw",
    "grid_charging",
    "production_credit_per_mwh",
    "generation_region",
    "battery",
}
_CONSUMER = {
    "profile",
    "max_mw",
    "min_mw",
    "ramp_mw_per_hour",
    "min_energy_mwh",
    "value_per_mwh",
    "start_load_mw",
}
_FX = {"USD": 100, "GBP": 75, "CAD": 135, "AUD": 150}


def _base(round_: Round, market: str, template: str, location: str) -> dict:
    instants = intervals(round_.day, market, round_.mechanism)
    return {
        "round": round_.id,
        "market": market,
        "location": location,
        "template": template,
        "product": "da" if round_.mechanism == "day-ahead" else "rt",
        "day": round_.day.isoformat(),
        "start": instants[0].isoformat().replace("+00:00", "Z"),
        "interval_minutes": 60 if round_.mechanism == "day-ahead" else MARKETS[market].rt_minutes,
        "intervals": len(instants),
        "currency": MARKETS[market].currency,
    }


def _numeric(asset: dict, key: str) -> Decimal:
    val = asset[key]
    if isinstance(val, bool) or not isinstance(val, (float, int, str, Decimal)):
        raise ValueError(f"invalid numeric asset field: {key}")
    try:
        x = Decimal(str(val))
    except InvalidOperation as exc:
        raise ValueError(f"invalid numeric asset field: {key}") from exc
    if not x.is_finite() or x < 0 or abs(x.adjusted()) > 60:
        raise ValueError(f"invalid numeric asset field: {key}")
    return x


def validate_asset(template: str, asset: dict) -> None:
    fields = {"storage": _STORAGE, "producer": _PRODUCER, "consumer": _CONSUMER}.get(template)
    if fields is None or not isinstance(asset, dict) or set(asset) != fields:
        raise ValueError(f"unexpected {template} asset fields")
    if template == "producer":
        if asset["plant"] not in ("solar", "wind") or type(asset["grid_charging"]) is not bool:
            raise ValueError("invalid plant or charging mode")
        if not 0 < _numeric(asset, "connection_mw") <= _numeric(asset, "capacity_mw"):
            raise ValueError("invalid producer connection or capacity")
        if not isinstance(asset["generation_region"], str) or not asset["generation_region"]:
            raise ValueError("missing generation region")
        _numeric(asset, "production_credit_per_mwh")
        validate_asset("storage", asset["battery"])
        return
    n = {key: _numeric(asset, key) for key in fields - {"profile"}}
    if template == "storage":
        valid = (
            0 < n["round_trip_efficiency"] <= 1
            and n["power_mw"] > 0
            and n["energy_mwh"] > 0
            and n["start_energy_mwh"] <= n["energy_mwh"]
        )
    else:
        valid = (
            asset["profile"]
            in ("data-center", "data_center", "factory", "crypto", "crypto-miner", "crypto_miner")
            and n["max_mw"] > 0
            and n["min_mw"] <= n["start_load_mw"] <= n["max_mw"]
        )
    if not valid:
        raise ValueError(f"infeasible {template} attributes")


def validate_customer_constraints(scenario):
    """Reject an unreachable daily service requirement at enrollment."""
    if scenario["template"] == "consumer":
        from alken.simulator import project
        from alken.simulator.model import asset_model, floor_grid, wire

        if "target_energy_mwh" in scenario:
            asset_model(scenario)
            return
        maximum = wire(floor_grid(_numeric(scenario["asset"], "max_mw")))
        project(scenario, {"load_mw": [maximum] * scenario["intervals"]})


def validate_public(round_: Round, s: dict) -> None:
    if (
        not isinstance(s, dict)
        or not {"market", "template", "location", "start", "id", "asset"} <= s.keys()
    ):
        raise ValueError("incomplete public scenario")
    market, template, location = s["market"], s["template"], s["location"]
    if market not in round_.markets or location != ACTIVE_LOCATIONS[market]:
        raise ValueError("asset location is outside this round")
    if template == "producer" and market not in ("caiso", "ercot"):
        raise ValueError("no certified producer series for this market")
    base = _base(round_, market, template, location)
    if (
        set(s) != set(base) | {"id", "source", "asset"}
        or s["source"] != "customer"
        or not isinstance(s["id"], str)
        or not s["id"].startswith(f"{round_.id}/{market}/")
        or not s["id"].rsplit("/", 1)[-1]
        or any(s[k] != val for k, val in base.items() if k != "start")
    ):
        raise ValueError("invalid public scenario")
    if datetime.fromisoformat(s["start"]) != datetime.fromisoformat(base["start"]):
        raise ValueError("mismatched market opening time")
    validate_asset(template, s["asset"])
    validate_customer_constraints(s)
    if template == "producer" and s["asset"]["generation_region"] != market:
        raise ValueError("unsupported public generation region")


def verify_public_assets(round_: Round, envelope: dict, expected_owner: str, verify) -> list[dict]:
    if set(envelope) != {"round", "scenarios", "signature", "owner"}:
        raise ValueError("unexpected public-asset list fields")
    items = envelope["scenarios"]
    if (
        envelope["round"] != round_.id
        or envelope["owner"] != expected_owner
        or not isinstance(items, list)
        or not verify(
            expected_owner, opt_in_message(round_.id, items), bytes.fromhex(envelope["signature"])
        )
    ):
        raise ValueError("unverified public asset list")
    ids = []
    for s in items:
        validate_public(round_, s)
        ids.append(s["id"])
    if ids != sorted(set(ids)):
        raise ValueError("public list must have unique, sorted IDs")
    return items


def derive(round_: Round, seed: bytes | str, public_assets=()) -> list[dict]:
    if isinstance(seed, str):
        seed = bytes.fromhex(seed.removeprefix("0x"))
    if not isinstance(seed, bytes) or len(seed) != 32:
        raise ValueError("seed must be a 32-byte block hash")
    index = 0

    def draw(low: int, high: int) -> int:
        nonlocal index
        digest = sha256(seed + round_.id.encode() + index.to_bytes(8, "big")).digest()
        index += 1
        return low + (int.from_bytes(digest, "big") * (high - low + 1) >> 256)

    def battery(power, energy, fx):
        return {
            "power_mw": power,
            "energy_mwh": energy,
            "round_trip_efficiency": draw(800, 920) / 1000,
            "wear_cost_per_mwh": draw(200, 1000) * fx / 10000,
            "start_energy_mwh": energy / 2,
        }

    scenarios = []
    for market in round_.markets:
        fx = _FX[MARKETS[market].currency]
        middle = (
            ("producer", "producer") if market in ("ercot", "caiso") else ("storage", "consumer")
        )
        for slot, template in enumerate(("storage", "storage", *middle, "consumer", "consumer")):
            location = ACTIVE_LOCATIONS[market]
            s = _base(round_, market, template, location)
            if template == "storage":
                power = (1, 2, 5, 10, 20, 50, 100)[draw(0, 6)]
                asset = battery(power, power * (1, 2, 4, 8)[draw(0, 3)], fx)
            elif template == "producer":
                capacity = draw(20, 300)
                power = capacity * draw(25, 100) / 100
                asset = {
                    "plant": ("solar", "wind")[draw(0, 1)],
                    "capacity_mw": capacity,
                    "connection_mw": capacity * draw(80, 100) / 100,
                    "grid_charging": bool(draw(0, 1)),
                    "production_credit_per_mwh": draw(0, 3000) * fx / 10000,
                    "generation_region": market,
                    "battery": battery(power, round(power * (2, 4)[draw(0, 1)], 3), fx),
                }
            else:
                profile = ("data-center", "factory", "crypto-miner")[draw(0, 2)]
                minimum, maximum, low_load, need, ramp, value = {
                    "data-center": (10, 300, 75, 95, 100, 1000),
                    "factory": (5, 100, 50, 80, 50, 300),
                    "crypto-miner": (5, 200, 0, 0, 100, None),
                }[profile]
                max_mw = draw(minimum, maximum)
                hours = s["intervals"] * s["interval_minutes"] / 60
                asset = {
                    "profile": profile,
                    "max_mw": max_mw,
                    "min_mw": max_mw * low_load / 100,
                    "min_energy_mwh": round(max_mw * need * hours / 100, 3),
                    "ramp_mw_per_hour": max_mw * ramp / 100,
                    "value_per_mwh": (value if value is not None else draw(30, 80)) * fx / 100,
                    "start_load_mw": max_mw,
                }
            scenarios.append(
                dict(s, id=f"{round_.id}/{market}/{slot:02}", source="synthetic", asset=asset)
            )
    seen = {s["id"] for s in scenarios}
    for item in sorted(public_assets, key=lambda s: s["id"]):
        validate_public(round_, item)
        if item["id"] in seen:
            raise ValueError("duplicate public scenario ID")
        scenarios.append(item)
        seen.add(item["id"])
    return scenarios
