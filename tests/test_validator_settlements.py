import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from alken.chain.evidence import Event, RoundContext, Store
from alken.chain.settlement import settlement_key
from alken.chain.signing import ReplayKey, public_key
from alken.chain.subtensor import expand_settlement
from alken.rounds import get
from alken.scenarios import derive
from validator.exchange import Exchange
from validator.follow import advance
from validator.runner import Validator
from validator.settlements import SettlementBatch

from deploy.testnet.runtime import TrialValidator


class SettlementCycle(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        keys = sorted((ReplayKey(), ReplayKey()), key=lambda k: public_key(k.ss58_address))
        self.r = get("2026-12-20/real-time-2")
        self.now = self.r.checkpoint("storage")
        permits = tuple(k.ss58_address for k in keys)
        self.ctx = RoundContext(
            "1" * 64,
            713,
            "2" * 64,
            (self.r.id,),
            self.r.commit_at.timestamp(),
            self.r.reveal_at.timestamp(),
            permits,
            (),
            60,
            0,
        )
        self.peers = {}

        def send(endpoint, path, signer, peer, body=None):
            return self.peers[peer].dispatch("POST", path, body, signer.ss58_address)

        for i, key in enumerate(keys):
            self.peers[key.ss58_address] = Exchange(
                key,
                dict.fromkeys(permits, "peer"),
                Store(self.root / f"state-{i}"),
                None,
                send=send,
            )
        self.a, self.b = self.peers.values()
        self.head = 100
        self.events = []
        self.tx = []
        self.client = SimpleNamespace(
            block=AsyncMock(side_effect=lambda: self.head),
            finalized_block=AsyncMock(side_effect=lambda: self.head),
            timestamp=AsyncMock(return_value=self.now),
        )
        self.chain = SimpleNamespace(client=self.client, anchor=self.anchor)
        self.progress = []
        self.cases = []
        for r in (self.r, get("2026-12-20/day-ahead-2")):
            for s in derive(r, self.ctx.seed):
                if r.checkpoint(s["template"]) == self.now:
                    ctx = replace(self.ctx, rounds=(r.id,))
                    key = settlement_key(
                        ctx, r.id, s["market"], s["template"], int(self.now.timestamp())
                    )
                    self.cases.append((ctx, {"key": [*key, s["id"]]}))

    async def anchor(self, kind, data, wallet):
        self.head += 3
        self.tx.append(kind)
        event = Event(self.head, 0, self.now.timestamp(), wallet.ss58_address, kind, data)
        self.events.extend(expand_settlement(event))

    async def cycle(self, peer, *, next_commit=None):
        batch = SettlementBatch()
        group = {}
        for ctx, expected in self.cases:
            group[expected["key"][-1]] = await advance(
                self.chain,
                ctx,
                self.events,
                peer.store,
                peer.signer,
                peer.signer,
                expected,
                100,
                self.head,
                peer.collect,
                batch=batch,
            )
        report = {"groups": [group], "height": self.head}
        await batch.flush(self.chain, peer.signer, peer, report, self.progress.append, next_commit)
        return list(group.values())

    async def test_two_validators_certify_the_full_morning_cohort_in_one_attempt(self):
        self.assertEqual(len(self.cases), 26)
        self.assertEqual(await self.cycle(self.a), ["proposed"] * 26)
        self.assertEqual(await self.cycle(self.a), ["waiting for quorum"] * 26)
        self.assertEqual(await self.cycle(self.b), ["waiting for proposer to anchor quorum"] * 26)
        self.assertEqual(await self.cycle(self.a), ["anchored quorum"] * 26)
        for voter in (self.a, self.b):
            self.assertEqual(await self.cycle(voter), ["certified"] * 26)
        self.assertEqual(self.tx, ["proposal"] * 3 + ["certificate"] * 3)
        self.assertEqual(self.progress, [103, 106, 109, 112, 115, 118])

    async def test_packet_failure_isolated_then_recovered_from_final_history(self):
        async def lost_response(kind, data, wallet):
            await self.anchor(kind, data, wallet)
            if len(self.tx) == 1:
                raise TimeoutError()

        self.chain.anchor = lost_response
        with self.assertLogs("validator.settlements", level="WARNING"):
            status = await self.cycle(self.a)
        self.assertEqual(status.count("proposed"), 14)
        self.assertEqual(status.count("proposal pending finalized scan"), 12)
        await self.cycle(self.b)
        self.assertEqual(await self.cycle(self.a), ["anchored quorum"] * 26)
        self.assertEqual(self.tx.count("proposal"), 3)

    async def test_recheck_each_window_and_protect_upcoming_receipts(self):
        self.assertEqual(
            await self.cycle(self.a, next_commit=self.now + timedelta(seconds=65)),
            ["deferred for live receipts"] * 26,
        )
        self.assertFalse(self.tx)
        self.head = 126
        statuses = await self.cycle(self.a)
        self.assertEqual(statuses.count("proposed"), 12)
        self.assertEqual(statuses.count("proposal window closed"), 14)
        self.assertEqual(self.tx, ["proposal"])

    async def test_invalid_item_does_not_block_other_scenarios(self):
        self.cases[0][1]["key"][-1] = "x" * 8192
        with self.assertLogs("validator.settlements", level="WARNING"):
            statuses = await self.cycle(self.a)
        self.assertEqual(statuses.count("invalid settlement packet"), 1)
        self.assertEqual(statuses.count("proposed"), 25)
        self.assertEqual(len(self.events), 25)

    async def test_unreachable_seed_quorum_skips_proposals_but_recovers_certificates(self):
        args = SimpleNamespace(
            workers=1,
            journal=self.root / "journal",
            netuid=713,
            customer_api="https://example.org",
            submit=True,
            first_day=self.r.day,
            once=False,
        )
        worker = TrialValidator(args, self.a.signer, self.a)
        ctx = replace(
            self.ctx,
            permits=(*self.ctx.permits, ReplayKey().ss58_address, ReplayKey().ss58_address),
        )
        worker.context = AsyncMock(return_value=ctx)
        case = derive(self.r, ctx.seed)[0]
        worker.registry = AsyncMock(return_value=[case])
        worker.settlement = AsyncMock(return_value="scored")
        self.chain.block_at_or_after = AsyncMock(return_value=100)
        with patch("validator.runner.history", return_value=([], 101)):
            report = await worker.group(self.chain, [self.r], self.now)
            self.assertIn("insufficient", report[case["id"]])
            worker.settlement.assert_not_called()
            with patch("validator.runner.certified_digest", return_value="a" * 64):
                await worker.group(self.chain, [self.r], self.now)
                worker.settlement.assert_awaited_once()
            self.assertFalse(self.tx)

    async def test_resume_skips_historical_rpc_for_a_complete_registry(self):
        args = SimpleNamespace(
            workers=1,
            journal=self.root / "journal",
            netuid=713,
            customer_api="https://example.org",
            submit=True,
            first_day=self.r.day,
            once=False,
        )
        worker = Validator(args, self.a.signer, self.a)
        worker.context = AsyncMock(return_value=self.ctx)
        scenarios = derive(self.r, self.ctx.seed)
        worker.registry = AsyncMock(return_value=scenarios)
        with (
            patch.object(worker.journal, "completed", return_value={s["id"] for s in scenarios}),
            patch("validator.runner.history") as history,
        ):
            await worker.group(self.chain, [self.r], self.now)
            history.assert_not_called()
        self.assertIn(self.r.id, worker.finished)
