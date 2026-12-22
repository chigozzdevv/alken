"""Reconstruct certified public outcomes and persist the 14-day scoring journal."""

import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from alken.chain.evidence import Pending, digest, verify_receipt_batches
from alken.chain.settlement import settlement_key, verified_manifest
from alken.rounds import MARKETS, get, intervals
from alken.scoring import (
    BENCHMARK_VERSION,
    BenchmarkUnavailable,
    ScenarioResult,
    baseline,
    best,
    contribution,
    rank,
    ranking_plan,
)
from alken.simulator import MODEL_VERSION, available_generation, project, settle


def read_series(scenario, rows, day, *, generation=False):
    """Check every interval and its market, location, product and units."""
    r = get(scenario["round"])
    market = scenario["market"]
    clock = intervals(day, market, r.mechanism)
    if len(clock) != len(rows):
        raise ValueError("certified source has the wrong number of intervals")
    values = []
    for t, row in zip(clock, rows, strict=True):
        expected = {
            "market": market,
            "product": scenario["product"],
            "minutes": scenario["interval_minutes"],
        }
        if generation:
            expected.update(
                location=scenario["asset"]["generation_region"], plant=scenario["asset"]["plant"]
            )
        else:
            expected.update(location=scenario["location"], currency=scenario["currency"])
        if (
            any(row.get(k) != v for k, v in expected.items())
            or datetime.fromisoformat(row["interval_start"]) != t
        ):
            raise ValueError("certified source coordinates differ from the scenario")
        value = Decimal(str(row["generation_mw" if generation else "price"]))
        if not value.is_finite() or (generation and value < 0):
            raise ValueError("invalid certified observation")
        values.append(value)
    return values


def market_inputs(s, outcome, sources, store):
    """Load verified settlement and historical reference data without running an optimizer."""
    r = get(s["round"])
    market, template = s["market"], s["template"]

    def source(role):
        meta = sources[outcome["inputs"][role]]
        if not meta or not meta["complete"]:
            raise Pending(f"{role} unavailable")
        return store.get(meta["digest"])

    history = source("baseline_prices")
    if not history:
        raise Pending("baseline prices unavailable")
    from zoneinfo import ZoneInfo

    zone = ZoneInfo(MARKETS[market].timezone)
    historical_day = datetime.fromisoformat(history[0]["interval_start"]).astimezone(zone).date()
    if historical_day >= r.day:
        raise ValueError("baseline must use a previous operating day")
    prices = read_series(s, source("prices"), r.day)
    previous = read_series(s, history, historical_day)
    generation = historical_generation = None
    if template == "producer":
        rows_by_day = {}
        for row in source("generation_history"):
            day = datetime.fromisoformat(row["interval_start"]).astimezone(zone).date()
            rows_by_day.setdefault(day, []).append(row)
        if len(rows_by_day) != 30 or max(rows_by_day) >= r.day:
            raise ValueError("producer reference must cover thirty complete historical days")
        reference = [
            value
            for day, rows in rows_by_day.items()
            for value in read_series(s, rows, day, generation=True)
        ]
        generation = available_generation(
            s, read_series(s, source("generation"), r.day, generation=True), reference
        )
        historical_generation = available_generation(
            dict(s, intervals=len(previous)),
            read_series(s, source("baseline_generation"), historical_day, generation=True),
            reference,
        )
    history_inputs = {
        "historical_prices": previous,
        "historical_generation": historical_generation,
        "historical_start": history[0]["interval_start"],
        "timezone": zone,
    }
    return prices, generation, history_inputs


def scoring_inputs(s, outcome, sources, store, *, solver_seconds=90):
    """Load verified inputs and calculate the executable public scoring fallback."""
    prices, generation, history = market_inputs(s, outcome, sources, store)
    key = [
        "baseline",
        MODEL_VERSION,
        BENCHMARK_VERSION,
        digest(s),
        {role: sources[ref]["digest"] for role, ref in outcome["inputs"].items()},
    ]
    cached = store.choice(key)
    if cached is None:
        plan = baseline(s, **history, time_limit=solver_seconds)
        cached = store.bind(key, store.put(plan))
    return prices, generation, store.get(cached)


def _write_result(r):
    return {
        "scenario": r.scenario,
        "commit_time": r.commit_time.isoformat(),
        "baseline": str(r.baseline),
        "hindsight": str(r.hindsight),
        "profits": {k: str(v) for k, v in r.profits.items()},
        "plans": r.plans,
    }


def _read_result(r):
    return ScenarioResult(
        r["scenario"],
        datetime.fromisoformat(r["commit_time"]),
        Decimal(r["baseline"]),
        Decimal(r["hindsight"]),
        {k: Decimal(v) for k, v in r["profits"].items()},
        r["plans"],
    )


def _evaluate_scenario(s, outcome, sources, store, by_miner, solver_seconds):
    prices, generation, fallback = scoring_inputs(
        s, outcome, sources, store, solver_seconds=solver_seconds
    )
    low = settle(s, fallback, prices, generation)["profit"]
    high = settle(s, best(s, prices, generation, time_limit=solver_seconds), prices, generation)[
        "profit"
    ]
    plans, profits = {}, {}
    contribution(None, low, high)
    for miner, proposals in by_miner.items():
        if s["id"] not in proposals:
            continue
        try:
            plan = project(s, proposals[s["id"]])
        except (TypeError, ValueError, ArithmeticError):
            continue
        settled = settle(s, plan, prices, generation)
        profit = settled["profit"]
        contribution(profit, low, high)
        plans[miner], profits[miner] = ranking_plan(s, plan, settled), profit
    return ScenarioResult(s, get(s["round"]).commit_at, low, high, profits, plans)


def evaluate(ctx, events, store, expected, checkpoint_height, scenarios, *, solver_seconds=90):
    """Use a locally reconstructed manifest and frozen public scenario registry."""
    if (
        expected.get("benchmark_version") != BENCHMARK_VERSION
        or expected.get("model_version") != MODEL_VERSION
    ):
        raise Pending("the recorded benchmark and model versions are required")
    r = get(expected["round"])
    market, template = expected["market"], expected["template"]
    key = settlement_key(ctx, r.id, market, template, int(r.checkpoint(template).timestamp()))
    single = "result_digest" in expected
    if single:
        if len(expected["scenarios"]) != 1:
            raise ValueError("one result per scenario certificate")
        key.append(next(iter(expected["scenarios"])))
    if verified_manifest(ctx, events, store, key, checkpoint_height, expected) is None:
        raise Pending("waiting for validator quorum")
    inputs = dict(expected)
    if single:
        inputs.pop("result_digest")
    records = _compute(ctx, events, store, inputs, scenarios, solver_seconds)
    if single and digest([_write_result(x) for x in records]) != expected["result_digest"]:
        raise ValueError("certified result differs from local replay")
    return records


def prove_scenario(ctx, events, store, manifest, scenario, *, solver_seconds=90):
    """Only proved results or certified data voids can enter a scenario proposal."""
    sid = scenario["id"]
    if set(manifest["scenarios"]) != {sid} or len(manifest["key"]) != 6:
        raise ValueError("expected a single unscored scenario manifest")
    inputs = dict(manifest, key=[*manifest["key"], sid], scoring_version="alken/2")
    records = _compute(ctx, events, store, inputs, [scenario], solver_seconds)
    result = dict(inputs, result_digest=digest([_write_result(x) for x in records]))
    store.put(result)
    return result


def _compute(ctx, events, store, expected, scenarios, solver_seconds):
    r = get(expected["round"])
    market, template = expected["market"], expected["template"]
    group = {
        s["id"]: s
        for s in scenarios
        if (len(expected["key"]) == 6 or s["id"] == expected["key"][6])
        and s["round"] == r.id
        and s["market"] == market
        and s["template"] == template
        and s["source"] in {"synthetic", "customer"}
    }
    if set(group) != set(expected["scenarios"]):
        raise ValueError("certified scenario list differs from the frozen registry")
    accepted, receipts = verify_receipt_batches(ctx, events, store, r.id)
    if (
        receipts != expected["batches"]
        or {k: digest(v) for k, v in accepted.items()} != expected["accepted"]
    ):
        raise ValueError("certified submissions differ from the finalized receipts")
    by_miner = {}
    for miner, reveal in accepted.items():
        proposals = [
            p
            for p in reveal["bundle"]["schedules"]
            if isinstance(p, dict) and isinstance(p.get("scenario"), str)
        ]
        counts = Counter(p["scenario"] for p in proposals)
        by_miner[miner] = {p["scenario"]: p for p in proposals if counts[p["scenario"]] == 1}
    records, pending = [], []
    certificate = digest(expected)
    for sid, outcome in expected["scenarios"].items():
        if outcome.get("scenario_digest") != digest(group[sid]):
            raise ValueError("frozen asset inputs differ from the certified scenario")
        if outcome["status"] == "void":
            continue
        if outcome["status"] != "scored":
            raise ValueError("unknown settlement outcome")
        s = group[sid]

        cache_key = ["replayed-scenario", MODEL_VERSION, BENCHMARK_VERSION, certificate, sid]
        cached = store.choice(cache_key)
        if cached:
            records.append(_read_result(store.get(cached)))
            continue
        try:
            result = _evaluate_scenario(
                s, outcome, expected["sources"], store, by_miner, solver_seconds
            )
        except BenchmarkUnavailable as exc:
            pending.append(f"{sid}: {exc}")
            continue
        store.bind(cache_key, store.put(_write_result(result)))
        records.append(result)
    if pending:
        raise Pending("benchmark proof pending: " + ", ".join(pending))
    return records


def _matches_proof(store, ctx, r, s, key, certificate, payload):
    proof = store.get(certificate)
    sid = s["id"]
    if (
        proof["key"] != key
        or proof["seed"] != ctx.seed
        or proof["round"] != r.id
        or proof["market"] != s["market"]
        or proof["template"] != s["template"]
        or proof["operating_day"] != r.day.isoformat()
        or proof["mechanism"] != r.mechanism
        or proof["model_version"] != MODEL_VERSION
        or proof["benchmark_version"] != BENCHMARK_VERSION
        or proof["adapter_version"] != "alken-markets/1"
        or proof["scoring_version"] != "alken/2"
        or set(proof["scenarios"]) != {sid}
        or proof["scenarios"][sid]["scenario_digest"] != digest(s)
        or proof["result_digest"] != digest(payload)
    ):
        return False
    source = dict(proof, key=key[:-1], scoring_version="alken/1")
    del source["result_digest"]
    if store.choice(["proved", digest(source)]) != certificate:
        return False
    status = proof["scenarios"][sid]["status"]
    if status == "void":
        return payload == []
    return (
        status == "scored"
        and isinstance(payload, list)
        and len(payload) == 1
        and payload[0]["scenario"] == s
        and payload[0]["commit_time"] == r.commit_at.isoformat()
    )


class Journal:
    """Atomically store one group per certified settlement key, including empty groups."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS groups(
                    identity TEXT PRIMARY KEY, mechanism TEXT, day TEXT, certificate TEXT, outcomes TEXT
                );
                CREATE INDEX IF NOT EXISTS groups_by_day ON groups(mechanism,day);
            """)

    def completed(self, ctx, scenarios, store):
        """Resume verified local work. Weight submission still reconciles chain certificates."""
        finished = set()
        with closing(sqlite3.connect(self.path)) as db:
            for s in scenarios:
                r = get(s["round"])
                if (
                    r.id not in ctx.rounds
                    or r.commit_at.timestamp() != ctx.commit_at
                    or r.reveal_at.timestamp() != ctx.reveal_at
                ):
                    continue
                cutoff = int(r.checkpoint(s["template"]).timestamp())
                key = settlement_key(ctx, r.id, s["market"], s["template"], cutoff) + [s["id"]]
                identity = f"{ctx.genesis}/{ctx.netuid}/{digest(key)}"
                row = db.execute(
                    "SELECT certificate, outcomes FROM groups "
                    "WHERE identity=? AND mechanism=? AND day=?",
                    (identity, r.mechanism, r.day.isoformat()),
                ).fetchone()
                if row is None:
                    continue
                try:
                    if _matches_proof(store, ctx, r, s, key, row[0], json.loads(row[1])):
                        finished.add(s["id"])
                except (Pending, ValueError, TypeError, KeyError):
                    continue
        return finished

    def record(
        self, ctx, events, store, expected, checkpoint_height, scenarios, *, solver_seconds=90
    ):
        records = evaluate(
            ctx,
            events,
            store,
            expected,
            checkpoint_height,
            scenarios,
            solver_seconds=solver_seconds,
        )
        payload = [_write_result(x) for x in records]
        identity = f"{ctx.genesis}/{ctx.netuid}/{digest(expected['key'])}"
        certificate = digest(expected)
        fields = expected["mechanism"], expected["operating_day"], json.dumps(payload)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO groups(identity,certificate,mechanism,day,outcomes) "
                "VALUES (?,?,?,?,?)",
                (identity, certificate, *fields),
            )
            existing = db.execute(
                "SELECT certificate,mechanism,day,outcomes FROM groups WHERE identity=?",
                (identity,),
            ).fetchone()
            if existing[0] != certificate:
                raise ValueError("conflicting finalized settlement")
            if existing[1:] != fields and expected.get("result_digest") == digest(payload):
                db.execute(
                    "UPDATE groups SET mechanism=?,day=?,outcomes=? WHERE identity=? AND certificate=?",
                    (*fields, identity, certificate),
                )
        return records

    def ranking(
        self, registrations, *, as_of, mechanism, owner, genesis, netuid, certificates=None
    ):
        from datetime import timedelta

        from alken.rounds import as_day

        day = as_day(as_of)
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                "SELECT identity, certificate, outcomes FROM groups WHERE mechanism=? AND day BETWEEN ? AND ? AND identity LIKE ? ORDER BY day,identity",
                (
                    mechanism,
                    (day - timedelta(days=13)).isoformat(),
                    day.isoformat(),
                    f"{genesis}/{netuid}/%",
                ),
            ).fetchall()

        revisions = {key: ref for key, ref, _ in rows}
        if certificates is not None and certificates != revisions:
            raise Pending("journal changed since finalized-window verification")

        def records():
            for _, _, payload in rows:
                for r in json.loads(payload):
                    yield _read_result(r)

        return {
            **rank(records(), registrations, as_of=day, mechanism=mechanism, owner=owner),
            "certificates": revisions,
        }
