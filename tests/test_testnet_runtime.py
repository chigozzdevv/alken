import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from alken.chain.committee import ENROLLED
from alken.chain.evidence import Event, Pending, RoundContext, Store, digest
from alken.chain.signing import ReplayKey
from alken.evaluation import Journal
from alken.markets import Archive
from alken.rounds import on
from miner.runner import load_planner

from deploy.testnet.runtime import (
    EXTRA_ROLES,
    NODES,
    TrialMiner,
    WorkerStatus,
    certified_voids,
    check_seed,
    extra_participants,
    pending_reasons,
    planner_spec,
    registered,
    snapshot,
)
from deploy.testnet.status import TESTNET_GENESIS


class StatusTests(unittest.TestCase):
    def test_diagnostics_include_only_public_ids_and_verified_reason_codes(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(Path(root) / "state.sqlite")
            key = [TESTNET_GENESIS[2:], 713, "round", "ieso", "storage", 1, "public"]
            evidence = {"status": "void", "reason": "missing-data"}
            cert = store.put({"key": key, "scenarios": {"public": evidence}})
            identity = f"{TESTNET_GENESIS[2:]}/713/{digest(key)}"
            rows = {identity: (cert, [])}
            self.assertEqual(certified_voids(rows, store, set()), {})
            self.assertEqual(certified_voids({"other": (cert, [])}, store, {"public"}), {})
            self.assertEqual(
                certified_voids(rows, store, {"public"}),
                {"public": {"certificate": cert, "reason": "missing-data"}},
            )
        report = [{"private": "proving", "public": {"pending": "benchmark proof pending: hidden"}}]
        self.assertEqual(pending_reasons(report, {"public"}), {"public": "benchmark"})

    def test_progress_requires_work_and_completion_flushes_the_current_journal(self):
        day = on("2026-12-16")[0].day
        with tempfile.TemporaryDirectory() as tmp, patch("deploy.testnet.runtime.time") as clock:
            directory = Path(tmp)
            path = Journal(directory / "journal.sqlite").path
            status = WorkerStatus("v1", directory, day, day, path)
            clock.monotonic.return_value = clock.time.return_value = 100
            status.progress(21)
            report = json.loads(status.path.read_text())
            self.assertTrue(report["inCycle"])
            self.assertEqual(report["scores"], {})
            clock.monotonic.return_value = clock.time.return_value = 110
            status.progress(22)
            self.assertEqual(json.loads(status.path.read_text()), report)
            clock.monotonic.return_value = clock.time.return_value = 400
            self.assertEqual(json.loads(status.path.read_text())["updated"], 100)
            status.progress(27)
            self.assertEqual(json.loads(status.path.read_text())["height"], 27)
            entry = {"scenario": {"source": "synthetic", "id": "s"}, "profits": {"m": "2"}}
            with closing(sqlite3.connect(path)) as db, db:
                db.execute(
                    "INSERT INTO groups VALUES (?,?,?,?,?)",
                    (
                        f"{TESTNET_GENESIS[2:]}/713/a",
                        "day-ahead",
                        str(day),
                        "a" * 64,
                        json.dumps([entry]),
                    ),
                )
            status.write("running", 28)
            report = json.loads(status.path.read_text())
            self.assertNotIn("inCycle", report)
            self.assertEqual(report["height"], 28)
            self.assertEqual(list(report["scores"]), ["s"])
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE groups SET outcomes='invalid'")
            with self.assertLogs("deploy.testnet.runtime", "ERROR"):
                status.write("running", 29)
            report = json.loads(status.path.read_text())
            self.assertEqual(report["phase"], "retrying")
            self.assertIsNone(report["scores"])

    def test_report_io_error_does_not_interrupt_worker_or_claim_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            status = WorkerStatus("m1", Path(tmp), None, None)
            status.write("scheduled", 21)
            before = json.loads(status.path.read_text())
            self.assertEqual(before["scores"], {})
            with (
                patch("deploy.testnet.runtime.publish", side_effect=OSError),
                self.assertLogs("deploy.testnet.runtime", "ERROR"),
            ):
                status.write("running", 22)
            self.assertEqual(json.loads(status.path.read_text()), before)
            status.write("retrying")
            self.assertEqual(json.loads(status.path.read_text())["phase"], "retrying")


class TrialWorkerTests(unittest.IsolatedAsyncioTestCase):
    def test_miners_cannot_replace_or_duplicate_original_roles(self):
        miners = [ReplayKey().ss58_address for _ in range(3)]
        keys = dict(zip(("v1", "v2"), ENROLLED))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "extra.json"
            extras = dict(zip(EXTRA_ROLES, miners))
            p.write_text(json.dumps(extras))
            self.assertEqual(extra_participants(keys, p), extras)
            for node in extras:
                self.assertTrue(callable(load_planner(planner_spec(node))))
            for bad in (
                {"m6": ENROLLED[0]},
                {"v2": miners[0]},
                {"m6": "bad"},
                dict(extras, m6=miners[1]),
            ):
                p.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):
                    extra_participants(keys, p)

    def test_worker_waits_for_a_distinct_finalized_registration(self):
        graph = SimpleNamespace(neurons=[], by_hotkey=lambda k: roster.get(k))
        roster = {}
        self.assertFalse(registered(graph, "new"))
        roster["new"] = SimpleNamespace(hotkey="new", coldkey="second")
        graph.neurons = [roster["new"], SimpleNamespace(hotkey="old", coldkey="first")]
        self.assertTrue(registered(graph, "new"))
        roster["new"].coldkey = "first"
        with self.assertRaises(ValueError):
            registered(graph, "new")

    def test_snapshot_reader_cannot_mutate_published_prices_and_sees_next_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Archive(Path(tmp) / "source.sqlite")
            path = Path(tmp) / "shared prices.sqlite"
            with self.assertRaises(FileNotFoundError):
                Archive(path, snapshot=True)
            first = src.put(b"one")
            snapshot(src.path, path)
            reader = Archive(path, snapshot=True)
            self.assertEqual(reader.read(first), b"one")
            with self.assertRaises(sqlite3.OperationalError):
                reader.put(b"two")
            second = src.put(b"two")
            snapshot(src.path, path)
            self.assertEqual(reader.read(second), b"two")

    async def test_copier_uses_only_this_deadlines_forecast_hash(self):
        keys = [ReplayKey().ss58_address for _ in range(3)]
        r = on("2026-12-16")[0]
        ctx = RoundContext(
            "1" * 64,
            713,
            "2" * 64,
            (r.id,),
            r.commit_at.timestamp(),
            r.reveal_at.timestamp(),
            (keys[0],),
            tuple(keys[1:]),
        )
        m = TrialMiner(
            None,
            None,
            713,
            None,
            SimpleNamespace(ss58_address=keys[2]),
            {keys[0]: "http://localhost:8781"},
            None,
            role="copier",
            forecast_hotkey=keys[1],
            trial_start=r.day,
        )
        m.context = AsyncMock(return_value=ctx)

        def entry(sender, seconds):
            return Event(
                1,
                0,
                ctx.commit_at - seconds,
                sender,
                "commit",
                {"netuid": 713, "rounds": [r.id], "hashes": ["c" * 64]},
            )

        chain = SimpleNamespace(
            client=SimpleNamespace(finalized_block=AsyncMock(return_value=100)),
            commitments=AsyncMock(),
            commit=AsyncMock(),
        )
        chain.commitments.return_value = [entry(keys[1], 86401)]
        with self.assertRaises(Pending):
            await m.commit(chain, [r])
        chain.commit.assert_not_awaited()
        chain.commitments.return_value = [entry(keys[1], 86300)]
        await m.commit(chain, [r])
        chain.commit.assert_awaited_once_with(ctx, {r.id: "c" * 64}, None)
        chain.commitments.return_value.append(entry(keys[2], 90))
        self.assertEqual(await m.commit(chain, [r]), "already-finalized")
        self.assertEqual(chain.commit.await_count, 1)
        m.trial_start = on("2026-12-15")[0].day
        with self.assertRaises(Pending):
            await m.commit(chain, [r])
        self.assertEqual(await m.push(chain, [r]), "copied-hash-has-no-valid-reveal")
        m.role = "late"
        self.assertEqual(await m.push(chain, [r]), "withheld-for-deadline-test")

    async def test_trial_requires_both_permits_and_separate_miner_owners(self):
        keys = {k: k for k in NODES}
        g = SimpleNamespace(
            owner_hotkey="v1",
            owner_coldkey="owner",
            validators=[SimpleNamespace(hotkey="v1")],
            by_hotkey=lambda k: SimpleNamespace(coldkey=k),
        )
        sub = SimpleNamespace(
            metagraph=AsyncMock(return_value=g),
            mechanism_count=AsyncMock(return_value=2),
            mechanism_emission_split=AsyncMock(return_value=[]),
        )
        c = SimpleNamespace(
            client=SimpleNamespace(subnets=sub, query=AsyncMock(return_value=1)),
            block_at_or_after=AsyncMock(return_value=21),
        )
        seed = on("2026-12-16")[0].seed_at
        with self.assertRaisesRegex(Pending, "permits"):
            await check_seed(c, seed, keys)
        g.validators.append(SimpleNamespace(hotkey="v2"))
        await check_seed(c, seed, keys)
        g.by_hotkey = lambda k: SimpleNamespace(coldkey="owner")
        with self.assertRaisesRegex(Pending, "separately"):
            await check_seed(c, seed, keys)

    def test_price_snapshot_contains_committed_rows_and_replaces_old_copy(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "markets.sqlite", Path(d) / "copy.sqlite"
            with closing(sqlite3.connect(src)) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE prices (value INTEGER)")
                for i in range(2):
                    db.execute("INSERT INTO prices VALUES (?)", (i,))
                    db.commit()
                    snapshot(src, dst)
                    with closing(sqlite3.connect(dst)) as copy:
                        self.assertEqual(
                            copy.execute("SELECT COUNT(*) FROM prices").fetchone()[0], i + 1
                        )
