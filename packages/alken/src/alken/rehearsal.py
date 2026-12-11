"""Reproducible, offline two-validator settlement and reward exercise with synthetic prices."""

from datetime import timedelta
from pathlib import Path

from alken.chain.evidence import Event, RoundContext, Store
from alken.chain.replay import certify_fixture_round
from alken.evaluation import Journal
from alken.markets import normalized
from alken.rounds import for_market, intervals
from alken.scenarios import derive


def replay(directory):
    path = Path(directory)
    seed = bytes(range(32))
    active = "forecast"
    journals = [Journal(path / f"window-{i}.sqlite") for i in range(2)]
    owner = None
    comparisons = []
    for day in ("2026-03-16", "2026-03-17"):
        r = for_market(day, "nyiso", "day-ahead")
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
            dict(original, id=f"{r.id}/nyiso/fixture-{i}", location="N.Y.C.", asset=battery)
            for i in range(5)
        ]
        historical_day = r.day - timedelta(days=2)

        def prices(operating, values):
            instants = intervals(operating, "nyiso", "day-ahead")
            return normalized(
                "nyiso",
                "day-ahead",
                operating,
                "N.Y.C.",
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
