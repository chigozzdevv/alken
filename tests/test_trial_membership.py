import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from alken.chain.committee import ENROLLED, FIRST_SEED, LAST_SEED, SUBNET, participants
from alken.chain.evidence import Pending
from alken.chain.signing import ReplayKey
from alken.chain.subtensor import Subtensor
from alken.rounds import get

from deploy.testnet.runtime import NETUID, REGISTRATION
from deploy.testnet.status import TESTNET_GENESIS


class TrialMembership(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.miners = tuple(ReplayKey().ss58_address for _ in range(3))
        self.all_keys = ENROLLED + self.miners
        self.permits = self.all_keys[:4]

    def test_only_declared_trial_seeds_use_enrollment(self):
        self.assertEqual(SUBNET, (TESTNET_GENESIS[2:], NETUID, REGISTRATION))
        for t in (
            FIRST_SEED,
            get("2026-12-29/real-time-2").seed_at.timestamp(),
            get("2026-12-30/day-ahead-1").seed_at.timestamp(),
            get("2027-01-12/real-time-2").seed_at.timestamp(),
        ):
            self.assertEqual(
                participants(SUBNET, t, self.permits, self.all_keys), (ENROLLED, self.miners)
            )
        for network, at in (
            (SUBNET, get("2026-12-21/day-ahead-1").seed_at.timestamp()),
            (SUBNET, get("2026-12-21/real-time-1").seed_at.timestamp()),
            (SUBNET, FIRST_SEED - 1),
            (SUBNET, LAST_SEED + 1),
            (("0" * 64, NETUID, REGISTRATION), FIRST_SEED),
            ((SUBNET[0], NETUID + 1, REGISTRATION), FIRST_SEED),
            ((SUBNET[0], NETUID, REGISTRATION + 1), FIRST_SEED),
        ):
            self.assertEqual(
                participants(network, at, self.permits, self.all_keys),
                (self.permits, self.all_keys),
            )

    def test_never_substitute_a_rewarded_miner_for_a_missing_validator(self):
        for v in ENROLLED:
            with self.assertRaises(Pending):
                participants(SUBNET, FIRST_SEED, (v, *self.miners), self.all_keys)

    async def test_context_uses_seed_permits_and_later_miner_registration(self):
        r = get("2026-12-21/real-time-2")
        seed = SimpleNamespace(
            network_registered_at=REGISTRATION,
            tempo=360,
            validators=[SimpleNamespace(hotkey=k) for k in self.permits],
        )
        client = SimpleNamespace(
            subnets=SimpleNamespace(
                metagraph=AsyncMock(side_effect=[seed, SimpleNamespace(hotkeys=self.all_keys)])
            ),
            _substrate=SimpleNamespace(
                block_hash=AsyncMock(side_effect=[TESTNET_GENESIS, "3" * 64])
            ),
            finalized_block=AsyncMock(return_value=200),
            timestamp=AsyncMock(return_value=r.commit_at),
        )
        chain = Subtensor(client)
        chain.block_at_or_after = AsyncMock(side_effect=[10, 110])
        ctx = await chain.context(
            NETUID, [r.id], r.commit_at.timestamp(), r.reveal_at.timestamp(), FIRST_SEED
        )
        self.assertEqual((ctx.permits, ctx.miners), (ENROLLED, self.miners))
        self.assertEqual(
            [c.kwargs["block"] for c in client.subnets.metagraph.await_args_list], [10, 109]
        )
