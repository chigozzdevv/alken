import asyncio
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from alken.chain.evidence import Event, Pending, RoundContext, Store, digest
from alken.chain.node import prepare
from alken.chain.signing import ReplayKey, sign
from alken.markets import Archive, normalized
from alken.protocol import bundle_hash, canonical, opt_in_message
from alken.rounds import for_market, get, intervals
from alken.scenarios import derive
from miner.runner import Miner, groups_at, run_lock


class LocalChain:
    """Finalized register history on a one-second block clock."""

    def __init__(self, time, owner, miner, permits):
        self.time = time
        self.owner = owner
        self.miner = miner
        self.permits = tuple(permits)
        self.client = self
        self.subnets = self
        self.posts = []

    async def timestamp(self, *, block):
        return datetime.fromtimestamp(block, UTC)

    async def finalized_block(self):
        return int(self.time)

    async def block_at_or_after(self, moment):
        if moment > self.time:
            raise ValueError("block in future")
        return int(moment)

    async def metagraph(self, netuid, *, block, commitments):
        return SimpleNamespace(owner_hotkey=self.owner)

    async def context(self, netuid, rounds, commit_at, reveal_at, seed_at):
        return RoundContext(
            "a" * 64,
            netuid,
            "b" * 64,
            tuple(sorted(rounds)),
            commit_at,
            reveal_at,
            self.permits,
            (self.miner,),
            signature_scheme=0,
        )

    async def commitments(self, ctx, at):
        available = [p for p in self.posts if p[0] <= at]
        if not available:
            return []
        timestamp, hashes = available[-1]
        return [
            Event(
                int(timestamp),
                0,
                timestamp,
                self.miner,
                "commit",
                {"netuid": ctx.netuid, "rounds": list(ctx.rounds), "hashes": list(hashes.values())},
            )
        ]

    async def commit(self, ctx, fields, wallet):
        self.posts.append((self.time, dict(fields)))


class ReferenceMinerTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.path = Path(td.name)
        self.archive = Archive(self.path / "market.sqlite")
        self.owner = ReplayKey()
        self.key = ReplayKey()
        self.peers = [ReplayKey().ss58_address for _ in range(3)]
        self.endpoints = {p: f"https://validator-{i}.example" for i, p in enumerate(self.peers)}
        self.r = for_market("2026-12-23", "caiso", "day-ahead")
        self.now = self.r.commit_at.timestamp() - 300
        self.chain = LocalChain(
            self.now, self.owner.ss58_address, self.key.ss58_address, self.peers[:2]
        )
        self.registries = []
        self.pushes = []
        self.unavailable = set()
        self.archive_day = "2026-12-20"
        rows = normalized(
            "caiso",
            "day-ahead",
            self.archive_day,
            "TH_NP15_GEN-APND",
            "price",
            [(t, 20) for t in intervals(self.archive_day, "caiso", "day-ahead")],
        )
        revision = self.archive.put(canonical(rows))
        with closing(sqlite3.connect(self.archive.path)) as db, db:
            db.execute(
                "INSERT INTO observations(series,observed,digest,sources) VALUES(?,?,?,?)",
                (
                    "caiso/day-ahead/TH_NP15_GEN-APND/price/" + self.archive_day,
                    "2026-12-21T10:00:00Z",
                    revision,
                    "[]",
                ),
            )

    def registry(self, rid):
        self.registries.append(rid)
        r = get(rid)
        public = []
        if r == self.r:
            first = next(
                s
                for s in derive(r, "b" * 64)
                if s["market"] == "caiso" and s["template"] == "storage"
            )
            public = [
                dict(
                    first,
                    source="customer",
                    id=rid + "/caiso/customer-a",
                    location="TH_NP15_GEN-APND",
                )
            ]
        return {
            "owner": self.owner.ss58_address,
            "round": rid,
            "scenarios": public,
            "signature": sign(self.owner, opt_in_message(rid, public)),
        }

    def send(self, url, path, signer, peer, *, body):
        self.pushes.append((body["round"], peer))
        if peer in self.unavailable:
            raise OSError("offline")
        return {"digest": digest(body)}

    def restart(self, registry=None):
        return Miner(
            Store(self.path / "miner.sqlite"),
            self.archive,
            1,
            None,
            self.key,
            self.endpoints,
            registry or self.registry,
            clock=lambda: self.now,
            send=self.send,
        )

    def tick(self, miner):
        return asyncio.run(miner.once(self.chain))

    def test_wait_for_fresh_history_before_planning(self):
        miner = self.restart()
        self.now = self.chain.time = self.r.commit_at.timestamp() - 3601
        self.assertEqual(self.tick(miner)[0]["result"], "waiting-for-planning-window")
        self.assertEqual(self.registries, [])
        self.assertEqual(self.chain.posts, [])
        self.now = self.chain.time = self.r.commit_at.timestamp() - 3599
        self.assertEqual(self.tick(miner)[0]["result"], "committed")
        self.assertEqual(self.tick(self.restart())[0]["result"], "already-finalized")

    def test_simultaneous_deadline_reuses_salts_and_waits_for_finality(self):
        miner = self.restart()
        self.assertEqual(self.tick(miner)[0]["result"], "committed")
        posted = self.chain.posts[0][1]
        shared = [r.id for r in groups_at(self.now)[0]]
        self.assertEqual(shared, ["2026-12-23/day-ahead-2", "2026-12-23/real-time-1"])
        self.assertEqual(list(posted), shared)
        saved = miner.store.choice(["miner", self.key.ss58_address, self.r.id])
        self.assertIn(
            self.r.id + "/caiso/customer-a", [p["scenario"] for p in saved["bundle"]["schedules"]]
        )
        self.assertEqual(
            bundle_hash(saved["bundle"], bytes.fromhex(saved["salt"])).hex(), posted[self.r.id]
        )
        restarted = self.restart()
        self.assertEqual(self.tick(restarted)[0]["result"], "already-finalized")
        self.assertEqual(self.registries, shared)
        self.assertEqual(len(self.chain.posts), 1)
        self.assertEqual(self.pushes, [])
        # Local time passes T while the latest finalized block is still precommit.
        self.now = self.r.commit_at.timestamp() + 3
        self.assertEqual(self.tick(restarted), [])
        self.assertEqual(self.pushes, [])
        self.assertEqual(len(self.chain.posts), 1)
        self.assertEqual(restarted.store.choice(["miner", self.key.ss58_address, self.r.id]), saved)
        self.chain.time = self.now
        self.unavailable.add(self.peers[1])
        self.tick(restarted)
        self.assertEqual(set(self.pushes), {(r, p) for r in shared for p in self.peers[:2]})
        self.pushes.clear()
        self.unavailable.clear()
        self.now += 10
        self.chain.time = self.now
        self.tick(self.restart())
        self.assertEqual(self.pushes, [(r, self.peers[1]) for r in shared])
        self.pushes.clear()
        self.now = self.r.reveal_at.timestamp()
        self.chain.time = self.now
        self.tick(self.restart())
        self.assertEqual(self.pushes, [])

    def test_runner_only_distributes_its_verified_public_drafts(self):
        miner = self.restart()
        shared = groups_at(self.now)[0]
        # The low-level CLI can prepare user-supplied schedules in this database.
        # The automated publisher must scope itself to its verified public registry.
        fields = {
            r.id: prepare(miner.store, r.id, self.key.ss58_address, [{"scenario": "unverified"}])
            for r in shared
        }
        self.chain.posts.append((self.now, fields))
        self.chain.time = self.now = self.r.commit_at.timestamp() + 7
        report = self.tick(miner)
        self.assertEqual(report[0]["result"], {rid: "no-reference-miner-draft" for rid in fields})
        self.assertEqual(self.pushes, [])

    def test_worker_exclusion_releases_after_interruption(self):
        path = self.path / "worker.sqlite"
        with self.assertRaises(KeyboardInterrupt), run_lock(path):
            with self.assertRaises(Pending), run_lock(path):
                self.fail("concurrent miner acquired the state")
            raise KeyboardInterrupt
        with run_lock(path):
            self.assertTrue(Path(str(path) + ".runner-lock").exists())

    def test_forged_public_list_keeps_entire_commitment_off_chain(self):
        def forged(rid):
            envelope = self.registry(rid)
            if rid.endswith("real-time-1"):
                envelope["signature"] = sign(ReplayKey(), opt_in_message(rid, []))
            return envelope

        report = self.tick(self.restart(forged))
        self.assertIn("pending", report[0]["result"])
        self.assertEqual(self.chain.posts, [])
        self.assertEqual(self.pushes, [])
