"""Run Alken's market, planner and replay tools."""

import argparse
import json
from pathlib import Path

from alken.markets import Archive
from alken.rounds import MARKETS, get
from alken.scenarios import derive, verify_public_assets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    s = commands.add_parser("scenarios", help="Derive the frozen public scenario list")
    s.add_argument("--round", required=True)
    s.add_argument("--seed", required=True, help="32-byte finalized seed hash in hex")
    s.add_argument("--public-assets", type=Path, help="Optional frozen, owner-signed JSON envelope")
    s.add_argument("--owner", help="Expected subnet owner hotkey for the signed envelope")
    s = commands.add_parser("fetch", help="Archive an independent observation of a market day")
    s.add_argument("--market", choices=sorted(MARKETS), required=True)
    s.add_argument("--mechanism", choices=("day-ahead", "real-time"), required=True)
    s.add_argument("--day", required=True)
    s.add_argument("--series", choices=("price", "wind", "solar"), default="price")
    s.add_argument("--location")
    s.add_argument("--archive", default=".alken/market.sqlite")
    s = commands.add_parser(
        "plan", help="Create reference miner schedules from pre-commit market history"
    )
    s.add_argument("--scenarios", type=Path, required=True)
    inputs = s.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--history", type=Path, help="Pre-commit history keyed by scenario ID")
    inputs.add_argument(
        "--archive", type=Path, help="Local archive of timestamped operator observations"
    )
    s = commands.add_parser("replay", help="Run a local replay with two validator stores")
    s.add_argument(
        "--state", default=".alken/rehearsal", help="Directory for local replay evidence"
    )
    dates = s.add_mutually_exclusive_group()
    dates.add_argument(
        "--yesterday", action="store_true", help="Replay yesterday using MISO prices (fixed EST)"
    )
    dates.add_argument(
        "--day", help="Replay a completed MISO day (YYYY-MM-DD). Omit both flags for fixtures."
    )
    args = parser.parse_args()
    if args.command == "scenarios":
        r = get(args.round)
        assets = []
        if args.public_assets:
            if not args.owner:
                parser.error("--public-assets requires the expected --owner")
            from alken.chain.signing import verify

            assets = verify_public_assets(
                r,
                json.loads(args.public_assets.read_text()),
                args.owner,
                lambda key, message, sig: verify(key, message, sig.hex()),
            )
        result = derive(r, args.seed, assets)
    elif args.command == "plan":
        from alken.reference import plan, plan_from_archive

        scenarios = json.loads(args.scenarios.read_text())
        result = (
            plan_from_archive(scenarios, Archive(args.archive))
            if args.archive
            else plan(scenarios, json.loads(args.history.read_text()))
        )
    elif args.command == "fetch":
        result = Archive(args.archive).fetch(
            args.market, args.mechanism, args.day, location=args.location, series=args.series
        )
    elif args.yesterday or args.day is not None:
        from alken.rehearsal import replay_miso

        try:
            result = replay_miso(args.state, args.day)
        except ValueError as exc:
            parser.error(str(exc))
    else:
        from alken.rehearsal import replay

        result = replay(args.state)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
