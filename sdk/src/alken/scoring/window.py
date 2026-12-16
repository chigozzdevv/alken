"""Mechanism-specific ranking over a certified, public settlement journal."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import combinations

from alken.simulator.model import ONE, ZERO, D, fixed_context, number

from .optimizer import BenchmarkUnavailable


@dataclass(frozen=True)
class ScenarioResult:
    scenario: dict
    commit_time: datetime
    baseline: Decimal
    hindsight: Decimal
    profits: dict[str, Decimal]  # only valid, accepted public plans have cashflows
    plans: dict[str, dict] = field(default_factory=dict)


@fixed_context
def contribution(profit, baseline, hindsight):
    baseline, hindsight = number(baseline), number(hindsight)
    gap = hindsight - baseline
    if gap < 0:
        raise BenchmarkUnavailable("hindsight benchmark is below the feasible baseline")
    if profit is None:
        return -gap
    profit = number(profit)
    if profit > hindsight:
        raise BenchmarkUnavailable("submitted plan beats the certified benchmark")
    return max(-gap, profit - baseline)


def ranking_plan(scenario, issued_plan, settled_result):
    """Preserve the issued policy and its measured physical actions for duplicate tests."""
    plan = dict(issued_plan)
    if scenario["template"] == "producer":
        actions = settled_result["actions"]
        plan["executed_battery_mw"] = [str(number(x)) for x in actions["battery_mw"]]
        plan["retained_generation_mw"] = [str(number(x)) for x in actions["generation_mw"]]
    return plan


def _duplicate_distance(record, left, right):
    scenario = record.scenario
    asset = scenario["asset"]
    count = scenario["intervals"]

    def mean_distance(field, divisor):
        try:
            a, b = record.plans[left][field], record.plans[right][field]
        except KeyError as exc:
            raise BenchmarkUnavailable(
                "duplicate comparison needs the settled physical actions"
            ) from exc
        if len(a) != count or len(b) != count or divisor <= 0:
            raise ValueError("invalid accepted schedule in ranking journal")
        return sum(abs(number(x) - number(y)) for x, y in zip(a, b, strict=True)) / (
            divisor * count
        )

    if scenario["template"] == "storage":
        return mean_distance("net_mw", 2 * number(asset["power_mw"]))
    if scenario["template"] == "consumer":
        return mean_distance("load_mw", 2 * number(asset["max_mw"]))
    return max(
        mean_distance("executed_battery_mw", 2 * number(asset["battery"]["power_mw"])),
        mean_distance("retained_generation_mw", number(asset["capacity_mw"])),
    )


def _share_duplicate_groups(raw, rounds):
    parent = {key: key for key in raw}

    def root(key):
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    for left, right in combinations(sorted(raw), 2):
        matches = shared = 0
        for records in rounds.values():
            if not (
                any(left in r.plans for r in records) and any(right in r.plans for r in records)
            ):
                continue
            shared += 1
            distances = [
                _duplicate_distance(r, left, right)
                for r in records
                if left in r.plans and right in r.plans
            ]
            if distances and sum(distances) < D("0.01") * len(distances):
                matches += 1
        if matches * 2 > shared:
            parent[root(right)] = root(left)
    groups = defaultdict(list)
    for key in raw:
        groups[root(key)].append(key)
    for members in groups.values():
        share = max(raw[k] for k in members) / len(members)
        for k in members:
            raw[k] = share


@fixed_context
def rank(records, registrations, *, as_of, mechanism, owner):
    """Call only after verifying the full authoritative journal. No writes or network."""
    end = date.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if isinstance(end, datetime):
        raise TypeError("provide the window's last operating date")
    product = {"day-ahead": "da", "real-time": "rt"}.get(mechanism)
    if product is None or not owner:
        raise ValueError("unknown mechanism or missing owner")
    if any(
        not isinstance(when, datetime) or when.utcoffset() is None
        for when in registrations.values()
    ):
        raise ValueError("registration times must include an offset")
    start = end - timedelta(days=13)
    # Store window totals keyed by miner, market and asset template.
    totals = defaultdict(lambda: [0, ZERO, ZERO, ZERO])
    active = defaultdict(set)
    rounds = defaultdict(list)
    seen = set()
    for r in records:
        s = r.scenario
        if s.get("source") not in {"synthetic", "customer"} or s["product"] != product:
            continue
        day = date.fromisoformat(s["day"])
        if not start <= day <= end:
            continue
        if s["id"] in seen:
            raise ValueError("duplicate public outcome in settlement journal")
        seen.add(s["id"])
        if r.commit_time.utcoffset() is None:
            raise ValueError("commit time must include an offset")
        low, high = number(r.baseline), number(r.hindsight)
        gap = high - low
        if gap < 0:
            raise BenchmarkUnavailable("hindsight below baseline; withhold the invalid scenario")
        rounds[s["round"]].append(r)
        if not gap:
            continue
        for miner, registered in registrations.items():
            if registered >= r.commit_time:
                continue
            profit = r.profits.get(miner)
            gain = contribution(profit, low, high)
            bucket = totals[miner, s["market"], s["template"]]
            bucket[0] += 1
            bucket[1] += gain
            bucket[2] += gap
            bucket[3] += abs(high)
            if profit is not None:
                active[miner].add(day)
    pairs = {key: {} for key in registrations}
    for (miner, market, template), (n, gain, gap, scale) in totals.items():
        if n >= 10 and gap > 0 and gap >= D("0.01") * scale:
            pairs[miner][market, template] = gain / gap
    scores = {}
    eligible = set()
    raw = {}
    precision = D(".000001")
    for miner, groups in pairs.items():
        markets = defaultdict(list)
        for (market, _), score in groups.items():
            markets[market].append(score)
        score = None
        if markets:
            score = (sum(sum(x) / len(x) for x in markets.values()) / len(markets)).quantize(
                precision
            )
            if len(active[miner]) >= 2:
                eligible.add(miner)
        scores[miner] = score
        if miner in eligible and score > 0:
            raw[miner] = score**2
    _share_duplicate_groups(raw, rounds)
    weights = {key: ZERO for key in registrations}
    mass = sum(raw.values())
    if mass:
        weights.update({key: v / mass for key, v in raw.items()})
    else:
        weights[owner] = ONE
    return {
        "pairs": {
            k: {g: s.quantize(precision) for g, s in vals.items()} for k, vals in pairs.items()
        },
        "scores": scores,
        "weights": weights,
        "eligible": eligible,
    }
