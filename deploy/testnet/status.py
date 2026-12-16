"""Inspect only finalized public testnet state using the owner's public wallet file."""

import argparse
import asyncio
from decimal import Decimal
import json
from pathlib import Path

import bittensor as bt
from bittensor.result import RpcConnectionError

TESTNET = "wss://test.finney.opentensor.ai:443"
TESTNET_ALIAS = "wss://test.chain.opentensor.ai:443"
TESTNET_GENESIS = "0x8f9cf856bf558a14440e75569c9e58594757048d7b3a84b5d25f6bd978263105"


def text_field(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, list) and all(isinstance(v, int) for v in value):
        return bytes(value).decode("utf-8", errors="replace")
    if isinstance(value, str) and value.startswith("0x"):
        return bytes.fromhex(value[2:]).decode("utf-8", errors="replace")
    return str(value)


async def inspect(public_key):
    try:
        return await _inspect(public_key, TESTNET)
    except (RpcConnectionError, OSError, TimeoutError):
        return await _inspect(public_key, TESTNET_ALIAS)


async def subnet_status(client, netuid, height):
    subnets = client.subnets
    graph = await subnets.metagraph(netuid, block=height, commitments=False)
    return {
        "netuid": netuid,
        "registered_at": graph.network_registered_at,
        "state": await subnets.subnet_state(netuid, block=height),
        "first_emission_block": await client.query(
            bt.storage.SubtensorModule.FirstEmissionBlockNumber, [netuid], block=height
        ),
        "mechanisms": await subnets.mechanism_count(netuid, block=height),
        "emission_split_raw": await subnets.mechanism_emission_split(netuid, block=height),
        "tempo": graph.tempo,
        "registered_hotkeys": graph.num_uids,
        "validator_permits": len(graph.validators),
        "owner_has_permit": any(n.hotkey == graph.owner_hotkey for n in graph.validators),
    }


async def _inspect(public_key, endpoint):
    async with bt.Client(endpoint, fallback_endpoints=[], archive_endpoints=[]) as client:
        if await client._substrate.block_hash(0) != TESTNET_GENESIS:
            raise ValueError("endpoint does not serve the public Bittensor testnet")
        height = await client.finalized_block()
        module = bt.storage.SubtensorModule
        owners = dict(await client.query_map(module.SubnetOwner, block=height))
        identities = dict(await client.query_map(module.SubnetIdentitiesV3, block=height))
        account = await client.query(bt.storage.System.Account, [public_key], block=height)
        cost = await client.subnets.subnet_registration_cost(block=height)
        networks = dict(await client.query_map(module.NetworksAdded, block=height))
        active = sum(bool(added) for netuid, added in networks.items() if int(netuid) != 0)
        limit = await client.query(module.SubnetLimit, block=height)
        clearing = await client.query(module.DissolveCleanupQueue, block=height)
        waiting = await client.query(module.NetworkRegistrationQueue, block=height)
        delay = await client.query(module.StartCallDelay, block=height)
        threshold = await client.query(module.StakeThreshold, block=height)
        mechanisms = await client.query(module.MaxMechanismCount, block=height)
        owned = sorted(int(n) for n, owner in owners.items() if owner == public_key)
        names = {
            n: text_field(v.get("subnet_name", ""))
            for n, v in identities.items()
            if isinstance(v, dict)
        }
        named = sorted(int(n) for n, name in names.items() if name.casefold().strip() == "alken")
        return {
            "endpoint": endpoint,
            "genesis": TESTNET_GENESIS,
            "finalized_block": height,
            "block_time": (await client.timestamp(block=height)).isoformat(),
            "subnets_checked": len(owners),
            "identified_subnets": len(names),
            "active_non_root_subnets": active,
            "network_limit": limit,
            "pending_dissolutions": len(clearing),
            "pending_registrations": len(waiting),
            "emissions_start_delay_blocks": delay,
            "validator_stake_threshold_base_units": threshold,
            "max_mechanisms": mechanisms,
            "wallet_owned_subnets": owned,
            "owned_subnet_status": [await subnet_status(client, n, height) for n in owned],
            "alken_named_subnets": named,
            "free_test_tao": str(Decimal(account["data"]["free"]) / 10**9),
            "registration_cost_test_tao": str(
                Decimal(int(cost.rao if hasattr(cost, "rao") else cost)) / 10**9
            ),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--public-key-file",
        type=Path,
        default=Path.home() / ".bittensor/wallets/alken/coldkeypub.txt",
    )
    args = parser.parse_args()
    address = json.loads(args.public_key_file.read_text())["ss58Address"]
    print(json.dumps(asyncio.run(asyncio.wait_for(inspect(address), 120)), indent=2))
