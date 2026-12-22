import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from alken.chain.evidence import Event, Pending, RoundContext, Store, digest, sign_batch
from alken.chain.settlement import make_manifest, settlement_key, vote
from alken.chain.signing import ReplayKey
from alken.evaluation import Journal, prove_scenario
from alken.markets import normalized
from alken.rounds import intervals, on
from alken.scenarios import derive


class JournalResume(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "store.sqlite")
        self.journal = Journal(Path(tmp.name) / "journal.sqlite")
        self.signer = ReplayKey()
        self.author = self.signer.ss58_address
        self.events = {}
        self.r = on("2026-12-22")[0]
        self.ctx = RoundContext(
            "a" * 64,
            713,
            "b" * 64,
            (self.r.id,),
            self.r.commit_at.timestamp(),
            self.r.reveal_at.timestamp(),
            (self.author,),
            (),
        )
        self.cases = derive(self.r, self.ctx.seed)[-3:]

    def certify(self, s, *, void=False):
        r, ctx, store = self.r, self.ctx, self.store
        sid = s["id"]
        cutoff = int(r.checkpoint("consumer").timestamp())
        key = settlement_key(ctx, r.id, "ieso", "consumer", cutoff)
        header, sig = sign_batch(ctx, [], store, [], self.signer)
        receipt = {"header": header, "signatures": {self.author: sig}}
        events = [Event(1, 0, ctx.commit_at, self.author, "receipt", receipt)]
        sources = {}
        for role, day in (("prices", r.day), ("baseline_prices", r.day - timedelta(days=2))):
            prices = [(t, 25) for t in intervals(day, "ieso", r.mechanism)]
            rows = normalized("ieso", r.mechanism, day, s["location"], "price", prices)
            sources[role] = {"digest": store.put(rows), "complete": True}
        if void:
            sources["prices"] = None
        source = make_manifest(
            ctx,
            events,
            store,
            key,
            {sid: {k: k for k in sources}},
            sources,
            frozen_scenarios={sid: s},
            adapter_version="alken-markets/1",
            scoring_version="alken/1",
        )
        proof = prove_scenario(ctx, events, store, source, s)
        store.bind(["proved", digest(source)], digest(proof))
        header = {"key": proof["key"], "attempt": 0}
        proposal = dict(header, digest=digest(proof))
        events.append(Event(10, 0, cutoff, self.author, "proposal", proposal))
        vote_sig = vote(ctx, events, store, proof["key"], 10, 0, self.signer, proof)
        certificate = dict(header, proposal=[10, 0], signatures={self.author: vote_sig})
        events.append(Event(11, 0, cutoff + 1, self.author, "certificate", certificate))
        self.journal.record(ctx, events, store, proof, 10, [s])
        self.events[sid] = events
        return proof

    def test_restart_skips_only_scored_and_void_entries_with_proof(self):
        a, b, _ = self.cases
        self.certify(a)
        self.certify(b, void=True)
        restarted = Journal(self.journal.path)
        store = Store(self.store.path)
        self.assertEqual(restarted.completed(self.ctx, self.cases, store), {a["id"], b["id"]})
        for ctx in (
            replace(self.ctx, seed="c" * 64),
            replace(self.ctx, genesis="d" * 64),
            replace(self.ctx, netuid=1),
            replace(self.ctx, rounds=("2026-12-23/day-ahead-1",)),
        ):
            self.assertFalse(restarted.completed(ctx, self.cases, store))
        changed = dict(a, asset=dict(a["asset"], value_per_mwh=0))
        self.assertFalse(restarted.completed(self.ctx, [changed], store))
        with closing(sqlite3.connect(store.path)) as db, db:
            db.execute("DELETE FROM choices")
        self.assertFalse(restarted.completed(self.ctx, self.cases, store))

    def test_tampered_row_or_missing_object_cannot_skip_settlement(self):
        a, b, c = self.cases
        first = self.certify(a)
        second = self.certify(b)
        self.certify(c)
        with closing(sqlite3.connect(self.journal.path)) as db, db:
            db.execute("UPDATE groups SET outcomes='[]' WHERE certificate=?", (digest(first),))
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("DELETE FROM objects WHERE hash=?", (digest(second),))
        self.assertEqual(self.journal.completed(self.ctx, self.cases, self.store), {c["id"]})

    def test_only_verified_replay_repairs_the_same_certificate(self):
        s = self.cases[0]
        proof = self.certify(s)
        events = self.events[s["id"]]

        def row():
            with closing(sqlite3.connect(self.journal.path)) as db:
                return db.execute("SELECT * FROM groups").fetchone()

        original = row()
        with closing(sqlite3.connect(self.journal.path)) as db, db:
            db.execute("UPDATE groups SET outcomes='[]', day='2026-12-21'")
        damaged = row()
        self.assertFalse(self.journal.completed(self.ctx, [s], self.store))
        with self.assertRaises(Pending):
            self.journal.record(self.ctx, events[:-1], self.store, proof, 10, [s])
        self.assertEqual(row(), damaged)
        self.journal.record(self.ctx, events, self.store, proof, 10, [s])
        self.assertEqual(row(), original)
        self.assertEqual(self.journal.completed(self.ctx, [s], self.store), {s["id"]})
        with closing(sqlite3.connect(self.journal.path)) as db, db:
            db.execute("UPDATE groups SET outcomes='[]', certificate=?", ("f" * 64,))
        conflict = row()
        with self.assertRaisesRegex(ValueError, "conflicting finalized settlement"):
            self.journal.record(self.ctx, events, self.store, proof, 10, [s])
        self.assertEqual(row(), conflict)
