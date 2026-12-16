"""Offline competition using archived operator reports and signed local events."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from pathlib import Path
from time import monotonic

from .chain.evidence import (
    Event,
    Pending,
    RoundContext,
    Store,
    digest,
    last_commitments,
    sign_batch,
    verify_reveal,
)
from .chain.replay import _fixture_key
from .chain.settlement import make_manifest, settlement_key, vote
from .chain.signing import public_key
from .evaluation import Journal, prove_scenario, scoring_inputs
from .execution import bounded
from .forecast import storage_plan
from .markets import Archive
from .protocol import bundle_hash
from .rounds import as_day, get, on
from .scenarios import derive
from .scoring import BenchmarkUnavailable


def _reports(archive, s):
    r = get(s["round"])

    def read(day, kind):
        location = s["location"] if kind == "price" else s["market"]
        name = f"{s['market']}/{r.mechanism}/{location}/{kind}/{day}"
        row = archive.latest(name)
        if not row:
            return None
        if not row["sources"] or not all(archive.read(x["sha256"]) for x in row["sources"]):
            raise Pending("missing operator evidence")
        return json.loads(archive.read(row["digest"]))

    plant = s["asset"].get("plant")
    inputs = {"prices": read(r.day, "price")}
    if plant:
        inputs["generation"] = read(r.day, plant)
    history = []
    for offset in range(2, 63):
        day = r.day - timedelta(days=offset)
        if plant:
            output = read(day, plant)
            if not output:
                continue
            if len(history) < 30:
                history.append(output)
        if "baseline_prices" not in inputs:
            prices = read(day, "price")
            if prices:
                inputs["baseline_prices"] = prices
                if plant:
                    inputs["baseline_generation"] = output
        if "baseline_prices" in inputs and (not plant or len(history) == 30):
            break
    if plant and len(history) == 30:
        inputs["generation_history"] = [row for rows in reversed(history) for row in rows]
    if (
        not all(inputs.values())
        or "baseline_prices" not in inputs
        or (plant and len(history) != 30)
    ):
        raise Pending("incomplete operator history or settlement prices")
    return inputs


def _store_reports(store, reports):
    return {
        name: {"series": name, "digest": store.put(rows), "intervals": len(rows), "complete": True}
        for name, rows in reports.items()
    }


def _plan(path, archive, s, budget):
    archive = Archive(archive)
    reports = _reports(archive, s)
    storage = Store(path / "miner.sqlite")
    meta = _store_reports(storage, reports)
    roles = {"inputs": {name: name for name in meta}}
    _, _, base = scoring_inputs(s, roles, meta, storage, solver_seconds=budget)
    return base, storage_plan(s, archive, historical=True) or base


def _receipts(ctx, plans, validators, stores):
    events, reveals = [], []
    late = []
    for index, (miner, schedules) in enumerate(plans.items()):
        address = ctx.miners[index]
        hashes, entries = [], []
        for rid in ctx.rounds:
            rows = [plan for plan in schedules if plan["scenario"].startswith(rid + "/")]
            bundle = {"round": rid, "hotkey": address, "schedules": rows}
            salt = digest(["local", bundle])
            hashes.append(bundle_hash(bundle, bytes.fromhex(salt)).hex())
            entries.append({"round": rid, "hotkey": address, "bundle": bundle, "salt": salt})
        if miner == "copier":
            hashes = events[1].data["hashes"]
        events.append(
            Event(
                1,
                index,
                ctx.commit_at - 12,
                address,
                "commit",
                {"netuid": ctx.netuid, "rounds": list(ctx.rounds), "hashes": hashes},
            )
        )
        if miner == "copier":
            for entry in entries:
                try:
                    verify_reveal(ctx, last_commitments(ctx, events), entry)
                except ValueError:
                    continue
                raise RuntimeError("copied commitment accepted")
        elif miner == "late":
            late = entries
        else:
            reveals.extend(entries)
    for height, when, batch in ((2, ctx.commit_at + 12, reveals), (3, ctx.reveal_at, late)):
        signatures = {}
        for validator, store in zip(validators, stores, strict=True):
            header, sig = sign_batch(ctx, events, store, batch, validator)
            signatures[validator.ss58_address] = sig
        events.append(
            Event(
                height,
                0,
                when,
                ctx.permits[0],
                "receipt",
                {"header": header, "signatures": signatures},
            )
        )
    return events


def _score(path, archive, ctx, events, s, budget):
    reports = _reports(Archive(archive), s)
    r = get(s["round"])
    cutoff = int(r.checkpoint(s["template"]).timestamp())
    key = settlement_key(ctx, r.id, s["market"], s["template"], cutoff)
    validators = _validators()
    stores = [Store(path / f"validator-{i}.sqlite") for i in range(2)]
    manifests = []
    sid = s["id"]
    for store in stores:
        meta = _store_reports(store, reports)
        source = make_manifest(
            ctx,
            events,
            store,
            key,
            {sid: {name: name for name in meta}},
            meta,
            frozen_scenarios={sid: s},
            adapter_version="archived-replay/1",
            scoring_version="alken/2",
        )
        manifests.append(prove_scenario(ctx, events, store, source, s, solver_seconds=budget))
    if manifests[0] != manifests[1]:
        raise RuntimeError("validators disagree on inputs or scores")
    manifest = manifests[0]
    if set(manifest["accepted"]) != {ctx.miners[i] for i in (0, 1, 3)}:
        raise RuntimeError("incorrect receipt eligibility")
    key = manifest["key"]
    events = [
        *events,
        Event(
            4,
            0,
            cutoff,
            ctx.permits[0],
            "proposal",
            {"key": key, "digest": digest(manifest), "attempt": 0},
        ),
    ]
    signatures = {
        v.ss58_address: vote(ctx, events, store, key, 4, 0, v, manifest)
        for v, store in zip(validators, stores, strict=True)
    }
    events.append(
        Event(
            5,
            0,
            cutoff + 12,
            ctx.permits[0],
            "certificate",
            {"key": key, "attempt": 0, "proposal": [4, 0], "signatures": signatures},
        )
    )
    for i, store in enumerate(stores):
        (record,) = Journal(path / f"journal-{i}.sqlite").record(
            ctx, events, store, manifest, 4, [s]
        )
        if (
            record.profits[ctx.miners[0]] != record.baseline
            or record.profits[ctx.miners[1]] != record.profits[ctx.miners[3]]
        ):
            raise RuntimeError("benchmark or clone replay differs")
    return digest(manifest)


def _validators():
    return sorted(
        (_fixture_key("validator", str(i)) for i in range(2)),
        key=lambda k: public_key(k.ss58_address),
    )


def _work(pool, func, scenarios, params, budget):
    limit = (4 if func == _score else 1) * budget + 10
    pending = {pool.submit(bounded, limit, func, *params, s, budget): s["id"] for s in scenarios}
    for future in as_completed(pending):
        sid = pending[future]
        try:
            yield sid, future.result()
        except (BenchmarkUnavailable, Pending) as error:
            print(
                json.dumps({"scenario": sid, "step": func.__name__, "pending": str(error)}),
                flush=True,
            )


ROLES = ("baseline", "forecast", "copier", "clone", "late")


def standings(path, first_day, day):
    if first_day > day:
        raise ValueError("the enrollment day must precede or equal the ranking day")
    roles = {_fixture_key("miner", name).ss58_address: name for name in ROLES}
    registrations = dict.fromkeys(roles, on(first_day)[0].seed_at)
    owner = _validators()[0].ss58_address
    roles[owner] = "owner"
    files = [path / f"journal-{i}.sqlite" for i in range(2)]
    if not all(p.is_file() for p in files) or files[0].samefile(files[1]):
        raise ValueError("two separate rehearsal journals are required")
    result = {}
    for mechanism in ("day-ahead", "real-time"):
        left, right = (
            Journal(file).ranking(
                registrations,
                as_of=day,
                mechanism=mechanism,
                owner=owner,
                genesis=digest("archived-replay/1"),
                netuid=1,
            )
            for file in files
        )
        if left != right:
            raise RuntimeError("validators disagree on the ranking window")
        result[mechanism] = {
            "scores": {
                roles[k]: str(v) if v is not None else None for k, v in left["scores"].items()
            },
            "weights": {roles[k]: str(v) for k, v in left["weights"].items() if v},
            "certificates": len(left["certificates"]),
        }
    return result


def rehearse(archive, path, day, budget, workers, *, first_day=None):
    path.mkdir(parents=True, exist_ok=True)
    miners = tuple(_fixture_key("miner", n).ss58_address for n in ROLES)
    validators = _validators()
    stores = [Store(path / f"validator-{i}.sqlite") for i in range(2)]
    count = 0
    expected = 0
    start = monotonic()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        rounds = on(day)
        for deadline in sorted({r.commit_at for r in rounds}):
            group = [r for r in rounds if r.commit_at == deadline]
            r = group[0]
            seed = digest(["historical-replay", r.commit_at.isoformat()])
            ctx = RoundContext(
                digest("archived-replay/1"),
                1,
                seed,
                tuple(x.id for x in group),
                int(r.commit_at.timestamp()),
                int(r.reveal_at.timestamp()),
                tuple(v.ss58_address for v in validators),
                miners,
                10,
                0,
            )
            cases = [s for x in group for s in derive(x, seed)]
            expected += len(cases)
            planned = dict(_work(pool, _plan, cases, (path, archive), budget))
            ordered = [planned[s["id"]] for s in cases if s["id"] in planned]
            base = [item[0] for item in ordered]
            forecast = [item[1] for item in ordered]
            plans = dict(zip(ROLES, (base, forecast, forecast, forecast, forecast), strict=True))
            events = _receipts(ctx, plans, validators, stores)
            ready = [s for s in cases if s["id"] in planned]
            for sid, cert in _work(pool, _score, ready, (path, archive, ctx, events), budget):
                count += 1
                print(
                    json.dumps(
                        {
                            "scenario": sid,
                            "certificate": cert,
                            "seconds": round(monotonic() - start, 1),
                        }
                    ),
                    flush=True,
                )
    return {
        "mode": "offline historical replay",
        "standings": standings(path, first_day or day, day),
        "day": day.isoformat(),
        "expected": expected,
        "matched": count,
        "miners": ROLES,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--day", required=True, type=as_day)
    parser.add_argument("--solver-seconds", type=float, default=90)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--days", type=int, default=1, help="Operating days ending on --day")
    parser.add_argument(
        "--rank-only", action="store_true", help="Reconcile and rank two existing replay journals"
    )
    args = parser.parse_args()
    if args.days < 1 or not args.archive.is_file() or args.workers < 1 or args.solver_seconds <= 0:
        parser.error("provide a populated archive and positive worker and solver limits")
    first_day = args.day - timedelta(days=args.days - 1)
    if args.rank_only:
        print(json.dumps(standings(args.state, first_day, args.day), indent=2))
        return 0
    incomplete = False
    for offset in reversed(range(args.days)):
        day = args.day - timedelta(days=offset)
        result = rehearse(
            args.archive, args.state, day, args.solver_seconds, args.workers, first_day=first_day
        )
        print(json.dumps(result), flush=True)
        incomplete |= result["matched"] != result["expected"]
    return int(incomplete)


if __name__ == "__main__":
    raise SystemExit(main())
