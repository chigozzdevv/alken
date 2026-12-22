import asyncio
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from alken.chain.evidence import (
    Event,
    Pending,
    RoundContext,
    Store,
    digest,
    encode,
    verify_receipt_batches,
)
from alken.chain.node import prepare, remarks
from alken.chain.settlement import select_snapshot, snapshot_header
from alken.chain.signing import ReplayKey, public_key, sign
from alken.execution import bounded
from alken.markets import Archive
from alken.rounds import ACTIVE_LOCATIONS, intervals, on
from alken.scenarios import derive
from miner.runner import load_planner, validate_plans
from validator.exchange import Exchange
from validator.observations import publish, refresh
from validator.runner import Validator, deadlines, receipt


class RunnerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.r = on("2026-12-12")[0]
        self.keys = sorted([ReplayKey(), ReplayKey()], key=lambda k: public_key(k.ss58_address))
        self.miner = ReplayKey().ss58_address
        self.ctx = RoundContext(
            "11" * 32,
            7,
            "22" * 32,
            (self.r.id,),
            self.r.commit_at.timestamp(),
            self.r.reveal_at.timestamp(),
            tuple(k.ss58_address for k in self.keys),
            (self.miner,),
            20,
            0,
        )
        self.peers = {}
        self.now = self.r.commit_at + timedelta(seconds=30)

        def send(endpoint, path, signer, peer, body=None):
            return self.peers[peer].dispatch(
                "POST" if body is not None else "GET", path, body, signer.ss58_address
            )

        for i, k in enumerate(self.keys):
            self.peers[k.ss58_address] = Exchange(
                k,
                dict.fromkeys(self.ctx.permits, "loopback"),
                Store(self.root / f"node-{i}"),
                Archive(self.root / f"archive-{i}"),
                send=send,
                clock=lambda: self.now.timestamp(),
            )
        self.a, self.b = self.peers.values()
        self.events = []

        async def anchor(kind, data, wallet):
            self.events.append(
                Event(
                    2 + len(self.events), 0, self.now.timestamp(), wallet.ss58_address, kind, data
                )
            )

        self.chain = SimpleNamespace(anchor=anchor)

    async def test_independent_receivers_batch_recovery_and_close(self):
        rid = self.r.id
        store = Store(self.root / "miner")
        commitment = prepare(store, rid, self.miner, [])
        entry = store.choice(["miner", self.miner, rid])
        self.events.append(
            Event(
                1,
                0,
                self.ctx.commit_at - 1,
                self.miner,
                "commit",
                {"rounds": [rid], "netuid": 7, "hashes": [commitment]},
            )
        )
        for peer in (self.a, self.b):
            peer.open(self.ctx, self.events)
            with self.assertRaises(ValueError):
                peer.dispatch("POST", "/v1/reveal", entry, self.a.address)
            self.assertEqual(
                peer.dispatch("POST", "/v1/reveal", entry, self.miner), {"digest": digest(entry)}
            )
        for peer in (self.b, self.a, self.a):
            await receipt(self.chain, self.ctx, self.events, self.now, peer, peer.signer)
        self.assertEqual(len(self.events), 2)
        self.b.store = Store(self.root / "restarted")
        await self.b.recover_batches(self.ctx, self.events, rid)
        accepted, _ = verify_receipt_batches(self.ctx, self.events, self.b.store, rid)
        self.assertEqual(accepted, {self.miner: entry})
        self.now = self.r.reveal_at
        with self.assertRaises(Pending):
            self.a.dispatch("POST", "/v1/reveal", entry, self.miner)

    async def test_one_scenario_certifies_independently_and_restarts(self):
        r = self.r
        scenario = derive(r, self.ctx.seed)[-1]
        rid = r.id
        store = Store(self.root / "miner")
        plan = {"scenario": scenario["id"], "load_mw": ["1.000"] * 24}
        commitment = prepare(store, rid, self.miner, [plan])
        self.events.append(
            Event(
                1,
                0,
                self.ctx.commit_at - 1,
                self.miner,
                "commit",
                {"rounds": [rid], "netuid": 7, "hashes": [commitment]},
            )
        )
        entry = store.choice(["miner", self.miner, rid])
        for peer in (self.b, self.a):
            peer.open(self.ctx, self.events)
            peer.dispatch("POST", "/v1/reveal", entry, self.miner)
            await receipt(self.chain, self.ctx, self.events, self.now, peer, peer.signer)
        for day, stamp in (
            (r.day - timedelta(days=2), self.ctx.commit_at - 1),
            (r.day, self.ctx.reveal_at + 1),
        ):
            for peer in (self.a, self.b):
                info = peer.archive._record(
                    "ieso",
                    r.mechanism,
                    day,
                    scenario["location"],
                    "price",
                    [(t, 25 + i) for i, t in enumerate(intervals(day, "ieso", r.mechanism))],
                    [],
                )
            meta = dict(series=info["series"], digest=info["digest"], intervals=24, complete=True)
            signatures = {
                k.ss58_address: sign(k, encode(snapshot_header(self.ctx, meta))) for k in self.keys
            }
            self.events.append(
                Event(
                    len(self.events) + 4,
                    0,
                    stamp,
                    self.a.address,
                    "snapshot",
                    {"snapshots": [{"source": meta, "signatures": signatures}]},
                )
            )

        async def anchor(kind, data, wallet):
            self.events.append(
                Event(
                    20 + len(self.events),
                    0,
                    r.checkpoint("consumer").timestamp(),
                    wallet.ss58_address,
                    kind,
                    data,
                )
            )

        async def settle(peer):
            args = SimpleNamespace(
                workers=1,
                journal=self.root / peer.address,
                once=True,
                solver_seconds=5,
                customer_api="https://customer.example",
            )
            validator = Validator(args, peer.signer, peer)
            return await validator.settlement(
                SimpleNamespace(anchor=anchor),
                self.ctx,
                self.events,
                20 + len(self.events),
                scenario,
                20,
            )

        self.assertEqual(await settle(self.a), "proposed")
        self.assertEqual(await settle(self.b), "waiting for quorum")
        self.assertEqual(await settle(self.a), "anchored quorum")
        for peer in (self.a, self.b):
            self.assertEqual(await settle(peer), "scored")
            self.assertEqual(await settle(peer), "scored")

    async def test_failed_proof_backs_off_without_blocking_other_inputs(self):
        args = SimpleNamespace(
            workers=1,
            journal=self.root / "journal",
            once=False,
            customer_api="https://customer.example",
        )
        worker = Validator(args, self.a.signer, self.a)
        worker.prove = AsyncMock(side_effect=[Pending("time limit"), {"proof": 1}, {"proof": 2}])
        cases = derive(self.r, self.ctx.seed)

        async def step(s):
            return await worker.settlement(self.chain, self.ctx, [], 2, s, 1)

        with (
            patch("validator.runner.time") as clock,
            patch(
                "validator.runner.from_snapshots", side_effect=lambda *a: {"key": [a[-1][0]["id"]]}
            ),
            patch("validator.runner.certified_digest", return_value=None),
            patch("validator.runner.advance", new=AsyncMock(return_value="proposed")),
        ):
            clock.monotonic.return_value = 10
            self.assertEqual(await step(cases[0]), "proving")
            await asyncio.sleep(0)
            with self.assertRaisesRegex(Pending, "time limit"):
                await step(cases[0])
            clock.monotonic.return_value = 309
            self.assertEqual(await step(cases[0]), "proof retry scheduled")
            self.assertEqual(await step(cases[1]), "proving")
            await asyncio.sleep(0)
            self.assertEqual(await step(cases[1]), "proposed")
            self.assertEqual(worker.prove.await_count, 2)
            clock.monotonic.return_value = 310
            self.assertEqual(await step(cases[0]), "proving")
            await asyncio.sleep(0)
            self.assertEqual(await step(cases[0]), "proposed")
            self.assertFalse(worker.retry_after)

    def test_live_miso_is_fetched_once_and_never_before_market_close(self):
        now = datetime(2026, 12, 22, 1, tzinfo=UTC)
        seen = []

        def capture(market, mechanism, day, **kwargs):
            if (market, mechanism) == ("miso", "real-time"):
                seen.append(day.day)

        with (
            patch.object(self.a.archive, "fetch", side_effect=capture),
            patch.object(self.a.archive, "fetch_generation"),
        ):
            refresh(self.a.archive, now)
            self.assertEqual(seen.count(20), 1)
            self.assertNotIn(21, seen)
            seen.clear()
            refresh(self.a.archive, now, history=False)
            self.assertEqual(seen, [20])

    async def test_snapshot_requires_independent_approval_and_recovers_by_digest(self):
        loc = ACTIVE_LOCATIONS["ieso"]
        name = f"ieso/day-ahead/{loc}/price/{self.r.day}"

        def save(peer, value):
            data = [(t, value) for t in intervals(self.r.day, "ieso", "day-ahead")]
            return peer.archive._record(
                "ieso",
                "day-ahead",
                self.r.day,
                loc,
                "price",
                data,
                [{"sha256": peer.archive.put(encode(value))}],
            )

        async def propose(peer):
            return await publish(
                self.chain, self.ctx, self.events, [self.r], self.now, peer, peer.signer
            )

        save(self.b, 3)
        info = save(self.a, 4)
        await propose(self.b)
        self.assertEqual(await propose(self.a), 0)
        save(self.b, 4)
        await propose(self.b)
        self.assertEqual(await propose(self.a), 1)
        self.assertEqual(await propose(self.a), 0)
        selected = select_snapshot(self.ctx, self.events, name, self.now.timestamp())
        self.assertEqual(selected["digest"], info["digest"])
        self.b.archive = Archive(self.root / "new")
        await self.b.recover_source(self.ctx, info["digest"])
        self.assertEqual(self.b.archive.read(info["digest"]), self.a.archive.read(info["digest"]))
        with self.assertRaises(Pending):
            await self.b.recover_source(self.ctx, "44" * 32)
        with self.assertRaises(LookupError):
            self.a.dispatch("POST", "/v1/signatures", [info["digest"]], self.miner)

    def test_operator_time_wins_over_anchor_order_and_conflicts_wait(self):
        def event(height, published, edition, amount):
            meta = dict(
                series="price",
                complete=True,
                intervals=24,
                digest=digest(amount),
                published_at=published,
                edition=edition,
            )
            signatures = {
                k.ss58_address: sign(k, encode(snapshot_header(self.ctx, meta))) for k in self.keys
            }
            return Event(
                height,
                0,
                50 + height,
                self.a.address,
                "snapshot",
                {"snapshots": [{"source": meta, "signatures": signatures}]},
            )

        events = [event(1, 46, 2, 7), event(2, 42, 1, 1), event(3, 60, 3, 9)]
        self.assertEqual(select_snapshot(self.ctx, events, "price", 55)["digest"], digest(7))
        with self.assertRaises(Pending):
            select_snapshot(self.ctx, events + [event(4, 46, 2, 8)], "price", 55)

    async def test_finalized_cache_grows_and_cannot_leak_future_remarks(self):
        async def events(ctx, start, end):
            return [Event(i, 0, i, self.a.address, "proposal", {}) for i in range(start, end + 1)]

        chain = SimpleNamespace(events=AsyncMock(side_effect=events))
        for end in (128, 130, 128):
            rows = await remarks(chain, self.ctx, self.a.store, 125, end)
            self.assertEqual([e.height for e in rows], list(range(125, end + 1)))
        self.assertEqual(
            [c.args[1:] for c in chain.events.await_args_list], [(125, 127), (128, 128), (129, 130)]
        )

    async def test_one_mechanism_can_retry_while_the_other_is_finalized(self):
        args = SimpleNamespace(
            netuid=7,
            workers=1,
            journal=self.root / "journal",
            customer_api="https://customer.example",
        )
        actor = SimpleNamespace(hotkey=self.a.address, uid=0)
        graph = SimpleNamespace(
            tempo=20, last_step=15, owner_hotkey=self.a.address, validators=[actor], neurons=[actor]
        )
        client = SimpleNamespace(
            subnets=SimpleNamespace(metagraph=AsyncMock(return_value=graph)),
            _substrate=SimpleNamespace(block_hash=AsyncMock(return_value=self.ctx.genesis)),
        )
        chain = SimpleNamespace(
            client=client,
            registrations=AsyncMock(return_value=(graph, {self.a.address: self.r.seed_at})),
            weights=AsyncMock(return_value=SimpleNamespace(extrinsic_id="22-1")),
        )
        with patch(
            "validator.runner.reconcile_window",
            new=AsyncMock(side_effect=[Pending("missing"), {}, {}]),
        ):
            for _ in range(3):
                worker = Validator(args, self.a.signer, self.a)
                await worker.weights(chain, self.now, 22)
        self.assertEqual([c.args[1] for c in chain.weights.await_args_list], [1, 0])

    def test_deadlines_and_trusted_planner(self):
        r = on(self.r.day)[1]
        grouped = deadlines(self.r.day, r.commit_at)
        self.assertEqual([x.name for x in grouped[0]], ["day-ahead-2", "real-time-1"])
        cases = derive(r, self.ctx.seed)
        self.assertIs(load_planner("alken.reference:plan_from_archive"), load_planner(None))
        with self.assertRaises(ValueError):
            load_planner("alken.reference:__name__")
        item = {"scenario": cases[0]["id"], "net_mw": ["0.000"] * cases[0]["intervals"]}
        validate_plans(cases, [item])
        for invalid in ([item, item], [dict(item, scenario="unknown")]):
            with self.assertRaises(ValueError):
                validate_plans(cases, invalid)

    async def test_native_time_limit_is_enforced_outside_worker(self):
        with self.assertRaises(Pending):
            await asyncio.to_thread(bounded, 0.05, sleep, 10)
        self.assertEqual(await asyncio.to_thread(bounded, 10, digest, [1]), digest([1]))
