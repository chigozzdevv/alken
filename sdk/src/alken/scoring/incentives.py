"""Offline alternative to the live ranking rule. No validator submission path."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import combinations

from alken.rounds import MARKETS, on
from alken.simulator import settle
from alken.simulator.model import ONE, ZERO, D, fixed_context, number, series

from .penalties import profit_floor
from .performance import MIN_RELIABILITY_PERCENT, pair_score, rounded_score
from .recovery import _Recovery
from .window import ScenarioResult, contribution, ranking_plan

RULE = "alken/offline/physical-loss/2"
MARKET_RULE = "alken/offline/guarded-markets/2"
KNEE = D(MIN_RELIABILITY_PERCENT) / 100
CUTOFF = D("0.80")


@fixed_context
def multiplier(reliability, graduated=True):
    r = number(reliability)
    if not ZERO <= r <= ONE:
        raise ValueError("Invalid reliability")
    if r >= KNEE:
        return r
    return r * max(ZERO, r - CUTOFF) / (KNEE - CUTOFF) if graduated else ZERO


def _actions(s, plan):
    asset = s["asset"]
    if s["template"] == "producer":
        fields = {
            "executed_battery_mw": asset["battery"]["power_mw"],
            "retained_generation_mw": asset["capacity_mw"],
        }
    elif s["template"] == "consumer":
        fields = {"load_mw": asset["max_mw"]}
    else:
        fields = {"net_mw": asset["power_mw"]}
    return [
        [x / number(scale) for x in series(plan[field], s["intervals"], field)]
        for field, scale in fields.items()
    ]


def _similarity(a, b, economic_distance):
    physical = ZERO
    for left, right in zip(a, b, strict=True):
        errors = [abs(x - y) for x, y in zip(left, right, strict=True)]
        mean = sum(errors) / len(errors)
        rms = (sum(x * x for x in errors) / len(errors)).sqrt()
        physical = max(physical, mean / D("0.01"), rms / D("0.02"))
    # A small physical edit cannot buy independence by sacrificing profit.
    distance = max(physical, min(2 * physical - ONE, economic_distance / D("0.01")))
    return max(ZERO, min(ONE, (3 - distance) / 2))


@dataclass(frozen=True)
class Case:
    row: ScenarioResult
    penalty: Decimal
    overlap: dict
    late_losses: dict[str, Decimal] = field(default_factory=dict)
    equivalent: frozenset = frozenset()


@fixed_context
def prepare(row, prices, generation=None, *, recovery: _Recovery | None = None):
    """Check original settlement and bind the miss penalty to external evidence."""
    s = row.scenario
    floor = profit_floor(s, prices, generation)
    gap = row.hindsight - row.baseline
    if gap < 0 or row.baseline < floor or row.plans.keys() != row.profits.keys():
        raise ValueError("Inconsistent benchmark or submissions")
    actions = {}
    for key, plan in row.plans.items():
        issued = {
            k: v
            for k, v in plan.items()
            if k not in ("executed_battery_mw", "retained_generation_mw")
        }
        result = settle(s, issued, prices, generation)
        profit = row.profits[key]
        if result["profit"] != profit or ranking_plan(s, issued, result) != plan or profit < floor:
            raise ValueError(f"Settlement did not reproduce for {s['id']}")
        contribution(profit, row.baseline, row.hindsight)
        actions[key] = _actions(s, plan)
    overlap = {}
    equivalent = set()
    for a, b in combinations(sorted(actions), 2):
        diff = abs(row.profits[a] - row.profits[b]) / gap if gap else ZERO
        similarity = _similarity(actions[a], actions[b], diff)
        if similarity == ONE:
            equivalent.add((a, b))
        if similarity and min(row.profits[a], row.profits[b]) > row.baseline:
            overlap[a, b] = overlap[b, a] = similarity
    penalty = max(gap, row.baseline - floor)
    late = recovery.losses(row, prices, generation) if recovery is not None else {}
    if any(change < -penalty for change in late.values()):
        raise ValueError("Recovered loss exceeds physical bound")
    return Case(row, penalty, overlap, late, frozenset(equivalent))


def _allocate(offers, overlap):
    shares = dict.fromkeys(offers, ZERO)
    previous = ZERO
    for level in sorted(set(offers.values())):
        active = [k for k, value in offers.items() if value >= level]
        # Equal closed neighborhoods form cliques. A bridge cannot merge its endpoints.
        profiles = defaultdict(list)
        for key in active:
            neighbors = tuple(k for k in active if k == key or overlap.get((key, k)) == ONE)
            profiles[neighbors].append(key)
        for members in profiles.values():
            exposure = ONE
            for peers in profiles.values():
                if peers is not members:
                    # Charge a group for its closest member. Peers see only shared overlap.
                    exposure += max(min(overlap.get((a, b), ZERO) for b in peers) for a in members)
            credit = (level - previous) / exposure / len(members)
            for miner in members:
                shares[miner] += credit
        previous = level
    return shares.items()


def _repeat_cap(credits, missing):
    # Exclude the top decile so sporadic distinct wins cannot undo repeated sharing.
    n = len(credits) + missing
    total = ZERO
    for i, value in enumerate(sorted(credits), start=missing):
        width = min(10 * (i + 1), 9 * n) - max(10 * i, 8 * n)
        total += value * max(0, width)
    return total / n


def _score(cases, miner, skipped, graduated, per_market):
    groups = defaultdict(list)
    active = defaultdict(set)
    balances = defaultdict(Decimal)
    valid = recovered = 0
    for case in cases:
        row = case.row
        s = row.scenario
        profit = None if s["id"] in skipped else row.profits.get(miner)
        gap = row.hindsight - row.baseline
        scope = s["market"] if per_market else "all"
        if profit is not None:
            valid += 1
            if gap:
                active[scope].add(s["day"])
            change = profit - row.baseline
        elif miner in case.late_losses:
            change = case.late_losses[miner]
            if not -case.penalty <= change <= ZERO:
                raise ValueError("Invalid recovered loss")
            recovered += 1
        else:
            change = -case.penalty
        currency = MARKETS[s["market"]].currency
        if s.get("currency", currency) != currency:
            raise ValueError("Scenario currency differs from its market")
        balances[currency] += change
        groups[s["market"], s["template"]].append((s["id"], gap, abs(row.hindsight), change))
    qualified = {}
    for group, entries in groups.items():
        _, gaps, highs, changes = zip(*entries, strict=True)
        gap = sum(gaps)
        scale = sum(h for g, h in zip(gaps, highs, strict=True) if g)
        value = pair_score(sum(g > 0 for g in gaps), gap, scale, sum(changes), ZERO)
        if value is not None:
            qualified[group] = value, gap
    markets = Counter(market for market, _ in qualified)
    positive = defaultdict(dict)
    scores = defaultdict(Decimal)
    for group, (value, gap) in qualified.items():
        market = group[0]
        scope = market if per_market else "all"
        divisor = markets[market] * (1 if per_market else len(markets))
        scores[scope] += value / divisor
        for sid, _, _, change in groups[group]:
            if change > ZERO:
                positive[scope][sid] = change / (gap * divisor)
    reliability = D(valid) / len(cases) if cases else ZERO
    factor = multiplier(reliability, graduated)
    score = sum(scores.values()) / len(scores) if scores else None
    blocked = []
    if per_market:
        if score is None:
            blocked.append("insufficient_evidence")
        elif rounded_score(score) <= 0:
            blocked.append("nonpositive_score")
        if any(value < 0 for value in balances.values()):
            blocked.append("currency_loss")
        elif not any(value > 0 for value in balances.values()):
            blocked.append("no_positive_balance")
    total_raw = ZERO
    offers = {}
    for scope, value in scores.items():
        if blocked or value <= 0 or len(active[scope]) < 2 or not factor:
            continue
        raw = value**2 * factor / len(scores)
        total = sum(positive[scope].values())
        offers.update({sid: raw * x / total for sid, x in positive[scope].items()})
        total_raw += raw
    return {
        "valid": valid,
        "recovered": recovered,
        "due": len(cases),
        "score": score,
        "market_scores": dict(scores) if per_market else {},
        "accounted_change": dict(balances),
        "blocked": blocked,
        "factor": factor,
        "raw": total_raw,
    }, offers


def _credits(stats, bids, window):
    offers = defaultdict(dict)
    for miner, entries in bids.items():
        for sid, amount in entries.items():
            offers[sid][miner] = amount
    credits = dict.fromkeys(stats, ZERO)
    limits = defaultdict(list)
    for sid, amounts in offers.items():
        case = window[sid]
        for miner, value in _allocate(amounts, case.overlap):
            credits[miner] += value
        raw = {k: stats[k]["raw"] for k in amounts}
        for miner, cap in _allocate(raw, case.overlap):
            limits[miner].append(cap)
    for miner, values in limits.items():
        credits[miner] = min(
            credits[miner], _repeat_cap(values, stats[miner]["due"] - stats[miner]["valid"])
        )
    return credits


def _family_credits(stats, bids, window, submitted):
    # Collapse equivalent histories before any per-case allocation or repeat cap.
    active = sorted(k for k, entries in bids.items() if entries)
    neighbors = {k: {k} for k in active}
    for a, b in combinations(active, 2):
        if submitted[a] == submitted[b] and all(
            (a, b) in window[sid].equivalent for sid in submitted[a]
        ):
            neighbors[a].add(b)
            neighbors[b].add(a)
    families = defaultdict(list)
    for key, peers in neighbors.items():
        families[tuple(sorted(peers))].append(key)
    leaders = {max(group, key=lambda k: stats[k]["raw"]): group for group in families.values()}
    amounts = _credits(stats, {k: bids[k] for k in leaders}, window)
    credits = dict.fromkeys(stats, ZERO)
    for leader, members in leaders.items():
        total = sum(stats[k]["raw"] for k in members)
        for k in members:
            credits[k] = amounts[leader] * (stats[k]["raw"] / total)
    return credits


@fixed_context
def evaluate(
    cases, registrations, *, as_of, mechanism, owner, omit=None, graduated=True, per_market=False
):
    """Recompute hypothetical weights from prepared cases in a single 14-day window."""
    product = {"day-ahead": "da", "real-time": "rt"}[mechanism]
    if type(as_of) is not date or not owner or owner in registrations:
        raise ValueError("Expected a window end date and separate owner")
    if any(at.utcoffset() is None for at in registrations.values()):
        raise ValueError("Registration times must include an offset")
    start = as_of - timedelta(days=13)
    window = {}
    for case in cases:
        s = case.row.scenario
        if s["product"] != product or not start <= date.fromisoformat(s["day"]) <= as_of:
            continue
        if case.late_losses and not per_market:
            raise ValueError("Receipt recovery requires per-market scoring")
        if case.row.commit_time.utcoffset() is None or s["source"] not in {"synthetic", "customer"}:
            raise ValueError("Expected a dated public record")
        if s["id"] in window:
            raise ValueError("Repeated public outcome")
        window[s["id"]] = case
    ordered = [window[k] for k in sorted(window)]
    stats = {}
    bids = {}
    submitted = {}
    for miner in sorted(registrations):
        due = [c for c in ordered if registrations[miner] < c.row.commit_time]
        skipped = (omit or {}).get(miner, ())
        stats[miner], bids[miner] = _score(due, miner, skipped, graduated, per_market)
        submitted[miner] = tuple(
            c.row.scenario["id"]
            for c in due
            if miner in c.row.profits and c.row.scenario["id"] not in skipped
        )
    credits = _family_credits(stats, bids, window, submitted)
    mass = sum(credits.values())
    weights = {k: v / mass if mass else ZERO for k, v in credits.items()}
    if not mass:
        weights[owner] = ONE
    return {
        "rule": MARKET_RULE if per_market else RULE,
        "per_market": per_market,
        "stats": stats,
        "credits": credits,
        "weights": weights,
    }


@dataclass(frozen=True)
class Specialist:
    miner: str
    market: str
    mechanism: str
    first_day: date
    observed_at: datetime


@fixed_context
def specialists(
    cases, registrations, declarations, *, first_day, as_of, mechanism, owner, omit=None
):
    """Offline 14-day cohort. Declarations need externally verified observation times."""
    rounds = [r for r in on(first_day) if r.mechanism == mechanism]
    if (
        not rounds
        or not first_day <= as_of < first_day + timedelta(days=14)
        or not owner
        or owner in registrations
    ):
        raise ValueError("Invalid specialist window")
    cutoff = min(r.seed_at for r in rounds)
    markets = {m: {} for r in rounds for m in r.markets}
    seen = set()
    for entry in declarations:
        registered = registrations.get(entry.miner)
        if (
            entry.first_day != first_day
            or entry.mechanism != mechanism
            or entry.market not in markets
            or entry.miner in seen
            or registered is None
            or registered.utcoffset() is None
            or entry.observed_at.utcoffset() is None
            or not registered <= entry.observed_at < cutoff
        ):
            raise ValueError("Invalid or late specialist declaration")
        seen.add(entry.miner)
        markets[entry.market][entry.miner] = registered
    by_market = defaultdict(list)
    for case in cases:
        s = case.row.scenario
        if str(first_day) <= s["day"] <= str(as_of):
            by_market[s["market"]].append(case)
    panels = {}
    weights = dict.fromkeys(registrations, ZERO)
    weights[owner] = ZERO
    for market, roster in markets.items():
        board = evaluate(
            by_market[market],
            roster,
            as_of=as_of,
            mechanism=mechanism,
            owner=owner,
            per_market=True,
            omit=omit,
        )
        panels[market] = board
        for miner, w in board["weights"].items():
            weights[miner] += w / len(markets)
    return {"rule": "alken/offline/specialists/1", "markets": panels, "weights": weights}
