"""Local two-validator exercises, isolated from the network's scoring journals."""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from alken.chain.evidence import Event, RoundContext, Store, digest
from alken.chain.replay import certify_fixture_round
from alken.evaluation import Journal, evaluate, read_series
from alken.markets import Archive, normalized
from alken.rounds import MARKETS, as_day, for_market, intervals
from alken.scenarios import derive
from alken.scoring import best, contribution


def replay_miso(directory, day=None):
    """Backtest a battery against operator data. Never claim historical chain evidence."""
    today = datetime.now(ZoneInfo(MARKETS["miso"].timezone)).date()
    day = today - timedelta(days=1) if day is None else as_day(day)
    if day >= today:
        raise ValueError("choose a completed MISO operating day")
    if not os.getenv("MISO_API_PRICING_SUBSCRIPTION_KEY"):
        raise ValueError(
            "MISO replay requires MISO_API_PRICING_SUBSCRIPTION_KEY (use --env-file .env)"
        )

    round_ = for_market(day, "miso", "real-time")
    seed = digest(["alken/miso-replay", round_.id])
    battery = next(
        s for s in derive(round_, seed) if s["market"] == "miso" and s["template"] == "storage"
    )
    scenario = dict(battery, location="ILLINOIS.HUB", id=f"{round_.id}/miso/local-storage")
    root = Path(directory) / "miso"
    archive = Archive(root / "reports.sqlite")
    inputs = {}

    def fetch(role, product, operating_day):
        item = archive.fetch("miso", product, operating_day, location=scenario["location"])
        inputs[role] = item["digest"]
        return json.loads(archive.read(item["digest"]))

    # The D-1 real-time day is still in progress at the D-1 22:00 UTC commit.
    # D-2 is the most recent complete one. These are current historical editions.
    prior = day - timedelta(days=2)
    historical = fetch("baseline", "real-time", prior)
    hourly = fetch("day_ahead", "day-ahead", day)
    da_round = for_market(day, "miso", "day-ahead")
    da = dict(scenario, round=da_round.id, product="da", interval_minutes=60, intervals=len(hourly))
    forecast = [
        p for p in read_series(da, hourly, day) for _ in range(60 // scenario["interval_minutes"])
    ]
    bundles = {
        "day_ahead": [best(scenario, forecast)],
        "idle": [{"scenario": scenario["id"], "net_mw": ["0.000"] * scenario["intervals"]}],
    }
    # Build both plans before loading the prices against which they will settle.
    actual = fetch("settlement", "real-time", day)
    run_path = root / day.isoformat() / digest(inputs)
    receipt = certify_fixture_round(
        [scenario],
        bundles,
        commit_at=round_.commit_at,
        checkpoint_at=round_.checkpoint("storage"),
        sources={"prices": actual, "baseline_prices": historical},
        directory=run_path,
        seed_hash=seed,
    )
    transcript = receipt["transcript"]
    ctx = RoundContext(**{**transcript["context"], "rounds": (round_.id,)})
    events = [Event(**e) for e in transcript["events"]]
    results = []
    for i in range(2):
        (result,) = evaluate(
            ctx,
            events,
            Store(run_path / f"validator-{i}.sqlite"),
            receipt["manifest"],
            transcript["checkpoint_height"],
            [scenario],
        )
        results.append(result)
    if results[0] != results[1]:
        raise RuntimeError("validators disagree on historical replay")
    record = results[0]
    profits = {name: record.profits[key] for name, key in receipt["miner_keys"].items()}
    summary = {
        "mode": "local MISO backtest",
        "day": day.isoformat(),
        "market": "miso",
        "location": scenario["location"],
        "battery": scenario["asset"],
        "intervals": len(actual),
        "baseline_day": prior.isoformat(),
        "profit_usd": {
            name: format(v, ".2f")
            for name, v in {
                **profits,
                "baseline": record.baseline,
                "hindsight": record.hindsight,
            }.items()
        },
        "contribution_usd": {
            name: format(contribution(p, record.baseline, record.hindsight), ".2f")
            for name, p in profits.items()
        },
        "validators_agree": True,
        "price_digests": inputs,
        "evidence": str(run_path),
    }
    (run_path / "result.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def replay(directory):
    path = Path(directory)
    seed = bytes(range(32))
    active = "forecast"
    journals = [Journal(path / f"window-{i}.sqlite") for i in range(2)]
    owner = None
    comparisons = []
    for day in ("2026-03-16", "2026-03-17"):
        r = for_market(day, "ieso", "day-ahead")
        # Small, lossless teaching fixtures make the reward arithmetic exact.
        # The production scenario generator, physical engine, receipts and scoring run separately.
        original = next(s for s in derive(r, seed) if s["template"] == "storage")
        battery = dict(
            power_mw=1,
            energy_mwh=1,
            round_trip_efficiency=1,
            start_energy_mwh=0,
            wear_cost_per_mwh=0,
        )
        scenarios = [
            dict(
                original,
                id=f"{r.id}/ieso/fixture-{i}",
                location="Ontario Zonal Price",
                asset=battery,
            )
            for i in range(5)
        ]
        historical_day = r.day - timedelta(days=2)

        def prices(operating, values):
            instants = intervals(operating, "ieso", "day-ahead")
            return normalized(
                "ieso",
                "day-ahead",
                operating,
                "Ontario Zonal Price",
                "price",
                zip(instants, values, strict=True),
            )

        actual = prices(r.day, [10, 90] * 12)
        historical = prices(historical_day, [90, 10] * 12)
        forecast = [{"scenario": s["id"], "net_mw": ["-1.000", "1.000"] * 12} for s in scenarios]
        idle = [{"scenario": s["id"], "net_mw": ["0.000"] * 24} for s in scenarios]
        run_path = path / day
        receipt = certify_fixture_round(
            scenarios,
            {active: forecast, "idle": idle, "missing": None},
            commit_at=r.commit_at,
            checkpoint_at=r.checkpoint("storage"),
            sources={"prices": actual, "baseline_prices": historical},
            directory=run_path,
            seed_hash=seed.hex(),
        )
        ctx = RoundContext(**{**receipt["transcript"]["context"], "rounds": (r.id,)})
        events = [Event(**item) for item in receipt["transcript"]["events"]]
        owner = ctx.permits[0]
        views = []
        registrations = {
            key: r.commit_at - timedelta(days=30) for key in receipt["miner_keys"].values()
        }
        for i, journal in enumerate(journals):
            records = journal.record(
                ctx,
                events,
                Store(run_path / f"validator-{i}.sqlite"),
                receipt["manifest"],
                receipt["transcript"]["checkpoint_height"],
                scenarios,
            )
            ranking = journal.ranking(
                registrations,
                as_of=r.day,
                mechanism=r.mechanism,
                owner=owner,
                genesis=ctx.genesis,
                netuid=ctx.netuid,
            )
            outcome = records[0]
            key = receipt["miner_keys"][active]
            views.append(
                {
                    "manifest": receipt["validators"][i]["manifest_digest"],
                    "settled": len(records),
                    "forecast_profit": str(outcome.profits[key]),
                    "baseline_profit": str(outcome.baseline),
                    "hindsight_profit": str(outcome.hindsight),
                    "accepted": len(receipt["validators"][i]["accepted"]),
                    "scores": {
                        k: str(ranking["scores"][v]) if ranking["scores"][v] is not None else None
                        for k, v in receipt["miner_keys"].items()
                    },
                    "weights": {
                        k: str(ranking["weights"].get(v, 0))
                        for k, v in {**receipt["miner_keys"], "owner": owner}.items()
                    },
                }
            )
        if views[0] != views[1]:
            raise RuntimeError("validators disagree on replay")
        comparisons.append({"day": day, **views[0]})
    return {
        "mode": "offline fixture",
        "validators": 2,
        "prices": "synthetic USD/MWh",
        "days": comparisons,
        "final_forecast_weight": comparisons[-1]["weights"][active],
    }
