"""Validate customer data before it can enter a private assignment or public round."""

import re
from copy import deepcopy
from decimal import Decimal, InvalidOperation

from alken.rounds import ACTIVE_LOCATIONS, MARKETS, for_market, intervals
from alken.scenarios import validate_asset, validate_customer_constraints, validate_public
from alken.simulator.model import asset_model, ceil_grid, floor_grid

PUBLIC_CONSENT = "publish-equipment-starting-state-submissions-and-scores"
RISK_SETTINGS = {"risk_preference", "max_loss_per_mw"}
PLANNER_SETTINGS = {"planner_selection", "authorized_planners", *RISK_SETTINGS}


def fields(obj, required, optional=()):
    if (
        not isinstance(obj, dict)
        or set(obj) - set(required) - set(optional)
        or set(required) - set(obj)
    ):
        raise ValueError("unexpected or missing fields")


def num(value, *, low=None, high=None):
    if not isinstance(value, (int, float, str, Decimal)) or isinstance(value, bool):
        raise TypeError("expected a number")
    try:
        n = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("invalid number") from exc
    if not n.is_finite() or abs(n.adjusted()) > 60:
        raise ValueError("number out of range")
    if low is not None and n < low or high is not None and n > high:
        raise ValueError("number outside supported range")
    return n


def risk_options(inputs):
    preference = inputs.get("risk_preference", "balanced")
    if preference not in ("conservative", "balanced", "aggressive"):
        raise ValueError("unknown risk preference")
    if "max_loss_per_mw" not in inputs:
        return preference, None
    value = inputs["max_loss_per_mw"]
    if isinstance(value, str) and not re.fullmatch(
        r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value
    ):
        raise ValueError("expected a nonnegative loss limit per MW")
    return preference, num(value, low=0)


def planner_list(planners):
    if (
        not isinstance(planners, list)
        or len(planners) > 256
        or any(not isinstance(p, str) or not 1 <= len(p) <= 128 for p in planners)
        or len(set(planners)) != len(planners)
    ):
        raise ValueError("invalid authorized planner list")


def asset_spec(spec):
    fields(spec, {"template", "market", "location", "asset"}, {"name"})
    if "name" in spec:
        name = spec["name"]
        if (
            not isinstance(name, str)
            or not name.strip()
            or not name.isprintable()
            or len(name) > 100
        ):
            raise ValueError("invalid asset name")
    market, loc, kind = spec["market"], spec["location"], spec["template"]
    if market not in ACTIVE_LOCATIONS or loc != ACTIVE_LOCATIONS[market]:
        raise ValueError("unsupported market or location")
    equipment = deepcopy(spec["asset"])
    if not isinstance(equipment, dict):
        raise TypeError("asset must be an object")
    if kind == "producer":
        if market not in {"ercot", "caiso"} or equipment.get("generation_region") != market:
            raise ValueError("producer requires a supported regional generation series")
        battery = equipment.get("battery")
    else:
        battery = equipment
    state = "start_load_mw" if kind == "consumer" else "start_energy_mwh"
    if not isinstance(battery, dict) or state in battery:
        raise ValueError("supply the operating state with each dated job")
    # Use a valid temporary state to validate equipment at registration.
    battery[state] = equipment.get("min_mw") if kind == "consumer" else 0
    try:
        validate_asset(kind, equipment)
        asset_model({"template": kind, "asset": equipment})
        if kind == "consumer":
            maximum = floor_grid(num(equipment["max_mw"]))
            if maximum <= 0 or maximum < ceil_grid(num(equipment["min_mw"])):
                raise ValueError("Load limits must allow a positive setting in 0.001 MW steps.")
            daily = maximum * 24
            if num(equipment["min_energy_mwh"]) > daily:
                raise ValueError(
                    f"Minimum daily energy cannot exceed {daily.normalize():f} MWh "
                    "at this maximum load over 24 hours."
                )
    except InvalidOperation as exc:
        raise ValueError("invalid numeric equipment parameter") from exc
    return deepcopy(spec)


def operating_job(spec, day, mechanism, inputs, job_id):
    if mechanism not in {"day-ahead", "real-time"}:
        raise ValueError("unknown mechanism")
    r = for_market(day, spec["market"], mechanism)
    times = intervals(day, spec["market"], mechanism)
    a, kind = deepcopy(spec["asset"]), spec["template"]
    state = "start_load_mw" if kind == "consumer" else "start_energy_mwh"
    fields(
        inputs,
        {"state_basis", state},
        {
            "visibility",
            "consent",
            "target_energy_mwh",
            *PLANNER_SETTINGS,
            "contracted_mwh",
            "contract_prices",
            "balancing_mwh",
        },
    )
    if inputs["state_basis"] not in ("expected", "measured"):
        raise ValueError("state_basis must be measured or expected")
    visibility = inputs.get("visibility", "private")
    if visibility not in ("private", "public"):
        raise ValueError("unknown visibility")
    if visibility == "public":
        if inputs.get("consent") != PUBLIC_CONSENT:
            raise ValueError("explicit publication consent required")
        if PLANNER_SETTINGS.intersection(inputs):
            raise ValueError("planner settings require a private job")
    else:
        if "consent" in inputs:
            raise ValueError("publication consent requires a public job")
        if "planner_selection" in inputs and (
            inputs["planner_selection"] != "automatic" or "authorized_planners" in inputs
        ):
            raise ValueError("choose automatic selection or an explicit planner list")
        planner_list(inputs.get("authorized_planners", []))
        risk_options(inputs)
    if kind == "consumer":
        if not num(a["min_mw"]) <= num(inputs[state]) <= num(a["max_mw"]):
            raise ValueError(f"Starting load must be between {a['min_mw']} and {a['max_mw']} MW.")
    else:
        battery = a if kind == "storage" else a["battery"]
        if not 0 <= num(inputs[state]) <= num(battery["energy_mwh"]):
            raise ValueError(f"Starting energy must be between 0 and {battery['energy_mwh']} MWh.")
    if (
        "contract_prices" in inputs or "balancing_mwh" in inputs
    ) and "contracted_mwh" not in inputs:
        raise ValueError("contract volumes are required with contract prices or adjustments")
    if visibility == "public" and any(
        k in inputs for k in ("contracted_mwh", "contract_prices", "balancing_mwh")
    ):
        raise ValueError(
            "contracts are private inputs; public GB benchmarks have a zero contract position"
        )
    for f in ("contracted_mwh", "contract_prices", "balancing_mwh"):
        if f in inputs:
            if (
                spec["market"] != "gb"
                or not isinstance(inputs[f], list)
                or len(inputs[f]) != len(times)
            ):
                raise ValueError("contract inputs require one value per GB interval")
            for val in inputs[f]:
                num(val)
    (a["battery"] if kind == "producer" else a)[state] = inputs[state]
    scenario = {
        "id": f"{r.id}/{spec['market']}/customer-{job_id}",
        "round": r.id,
        "market": spec["market"],
        "location": spec["location"],
        "template": kind,
        "day": r.day.isoformat(),
        "start": times[0].isoformat().replace("+00:00", "Z"),
        "interval_minutes": 60 if mechanism == "day-ahead" else MARKETS[spec["market"]].rt_minutes,
        "intervals": len(times),
        "currency": MARKETS[spec["market"]].currency,
        "product": "da" if mechanism == "day-ahead" else "rt",
        "source": "customer" if visibility == "public" else "private",
        "asset": a,
    }
    if "target_energy_mwh" in inputs:
        if kind != "consumer" or visibility != "private":
            raise ValueError("Daily energy targets require a private flexible load.")
        num(inputs["target_energy_mwh"])
        scenario["target_energy_mwh"] = inputs["target_energy_mwh"]
    validate_asset(kind, a)
    try:
        if visibility == "public":
            validate_public(r, scenario)
        else:
            validate_customer_constraints(scenario)
    except ValueError as exc:
        if kind != "consumer":
            raise
        if str(exc) == "no feasible action on the executable grid":
            raise ValueError(
                "The starting load and ramp limit must allow a first interval in 0.001 MW steps."
            ) from exc
        if str(exc) != "plan does not supply required daily energy":
            raise
        hours = len(times) * scenario["interval_minutes"] / 60
        raise ValueError(
            f"This starting load and ramp limit cannot supply {a['min_energy_mwh']} MWh "
            f"over this {hours:g}-hour market day. Check the starting load or edit the asset limits."
        ) from exc
    return r, scenario
