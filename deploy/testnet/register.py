"""Launch the wallet's interactive registration review for Alken on public testnet."""

import asyncio
from decimal import Decimal
import json
import os
from pathlib import Path
import sys

from bittensor.result import RpcConnectionError

from deploy.testnet.status import inspect


async def main():
    wallet_dir = Path.home() / ".bittensor/wallets/alken"
    address = json.loads((wallet_dir / "coldkeypub.txt").read_text())["ss58Address"]
    for attempt in range(6):
        try:
            state = await asyncio.wait_for(inspect(address), 120)
            break
        except (RpcConnectionError, TimeoutError, OSError):
            if attempt == 5:
                raise SystemExit(
                    "The official public testnet endpoint is still unreachable. No transaction was sent."
                )
            print(
                "Waiting for the public testnet connection. The wallet is still locked.", flush=True
            )
            await asyncio.sleep(15)
    print(json.dumps(state, indent=2), flush=True)
    if state["wallet_owned_subnets"] or state["alken_named_subnets"]:
        raise SystemExit(
            "Alken already has a subnet or a matching name. Inspect it before registering."
        )
    if state["pending_registrations"] or (
        state["active_non_root_subnets"] + state["pending_dissolutions"] >= state["network_limit"]
    ):
        raise SystemExit(
            "The registration queue or network capacity changed. Check the current state."
        )
    if Decimal(state["registration_cost_test_tao"]) != 1:
        raise SystemExit("The finalized registration quote has changed.")
    print(
        "Review the testnet quote in btcli. Continue only if it shows 1 test TAO plus the fee. "
        "The network sets the final cost at inclusion. Enter the wallet password only in this terminal.",
        flush=True,
    )
    cli = str(Path(sys.executable).parent / "btcli")
    os.execv(
        cli,
        [
            cli,
            "tx",
            "register-subnet",
            "--network",
            state["endpoint"],
            "--wallet",
            "alken",
            "--wallet-hotkey",
            "validator1",
        ],
    )


if __name__ == "__main__":
    asyncio.run(main())
