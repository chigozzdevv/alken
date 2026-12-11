"""Time the certified optimizer on a reproducible synthetic five-minute CAISO day.

Example: uv run examples/time_realtime_benchmarks.py --seconds 30
Run each template in a separate process to measure individually if desired.
"""

import argparse
from decimal import Decimal
from time import perf_counter

from alken.rounds import get
from alken.scenarios import derive
from alken.scoring import BenchmarkUnavailable, baseline, best
from alken.simulator import settle


def inputs(count, asset, previous):
    # Interpolate hourly reference prices in USD/MWh, with a repeatable small
    # five-minute variation. Distinct neighboring days test historical replay.
    hourly = [
        24,
        19,
        18,
        16,
        19,
        31,
        46,
        54,
        50,
        35,
        12,
        -7,
        -18,
        -15,
        0,
        21,
        48,
        82,
        112,
        95,
        67,
        45,
        32,
        27,
        23,
    ]
    prices = []
    generation = []
    for i in range(count):
        h, m = divmod(i, 12)
        variation = ((17 * i + 7 * previous) % 23 - 11) / Decimal(10)
        prices.append(round(hourly[h] + Decimal(hourly[h + 1] - hourly[h]) * m / 12 + variation, 2))
        if "capacity_mw" in asset:
            if asset["plant"] == "solar":
                fraction = max(0, 85 - abs(i - (141 + 2 * previous))) / Decimal(85)
            else:
                fraction = (45 + abs(i % 96 - 48)) / Decimal(100)
            generation.append(round(fraction * Decimal(str(asset["capacity_mw"])), 3))
    return prices, generation or None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=30, help="maximum search seconds per solve")
    parser.add_argument("--template", choices=("storage", "producer", "consumer"))
    args = parser.parse_args()
    cases = derive(get("2026-12-07/real-time-2"), bytes(range(32)))
    for template in [args.template] if args.template else ("storage", "producer", "consumer"):
        case = next(s for s in cases if s["market"] == "caiso" and s["template"] == template)
        prices, generation = inputs(case["intervals"], case["asset"], 0)
        old_prices, old_generation = inputs(case["intervals"], case["asset"], 1)
        print(case["id"], case["template"], case["intervals"], case["asset"], flush=True)
        for name, solve, p, g in (
            ("hindsight", best, prices, generation),
            ("baseline", baseline, old_prices, old_generation),
        ):
            start = perf_counter()
            try:
                plan = solve(case, p, g, time_limit=args.seconds)
                realized = settle(case, plan, prices, generation)["profit"]
                output = f"proved; evaluated current-day profit USD {realized:.6f}"
            except BenchmarkUnavailable as exc:
                output = f"unresolved ({exc})"
            print(f"{name} {perf_counter() - start:.3f}s: {output}", flush=True)


if __name__ == "__main__":
    main()
