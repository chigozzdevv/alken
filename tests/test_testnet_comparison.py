import json
import unittest
from contextlib import closing
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alken.markets import Archive
from alken.rounds import for_market, intervals
from alken.scenarios import derive
from alken.scoring.window import ScenarioResult
from alken.simulator import project, settle

from deploy.testnet.comparison import dispatch_report, replay
from deploy.testnet.dispatch import LEAD_MINUTES, DispatchPairs


class DispatchComparison(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.archive = Archive(Path(folder.name) / "market.sqlite")
        r = for_market("2026-12-21", "caiso", "day-ahead")
        s = next(
            s for s in derive(r, "ab" * 32) if s["market"] == "caiso" and s["template"] == "storage"
        )
        self.checkpoint = r.checkpoint("storage")
        self.pairs = DispatchPairs(Path(folder.name), r.day)
        ticks = intervals(r.day, s["market"], r.mechanism)
        self.archive._record(
            s["market"],
            r.mechanism,
            r.day,
            s["location"],
            "price",
            [(t, 30) for t in ticks],
            [],
        )
        self.observe(self.checkpoint - timedelta(seconds=1))
        plan = project(s, {"net_mw": ["0.000"] * s["intervals"]})
        self.row = ScenarioResult(
            s,
            r.commit_at,
            Decimal(0),
            Decimal(1),
            dict.fromkeys(LEAD_MINUTES, Decimal(0)),
            dict.fromkeys(LEAD_MINUTES, plan),
        )
        self.status = {
            "participants": [
                {"role": "miner", "node": key, "hotkey": key, "uid": uid}
                for uid, key in enumerate(LEAD_MINUTES)
            ],
            "registrations": {key: {"at": r.seed_at.isoformat()} for key in LEAD_MINUTES},
        }

    def observe(self, at):
        with closing(self.archive.connect()) as db, db:
            db.execute("UPDATE observations SET observed=?", (at.isoformat(),))

    def test_rejects_unreproducible_profit_and_late_prices(self):
        keys = {"m2": "m2"}
        self.assertEqual(replay(self.row, keys, self.archive), {"m2": (0, 0)})
        self.row.profits["m2"] = Decimal(1)
        with self.assertRaisesRegex(ValueError, "did not reproduce"):
            replay(self.row, keys, self.archive)
        self.observe(self.checkpoint)
        with self.assertRaises(KeyError):
            replay(self.row, keys, self.archive)

    def test_forward_requires_every_miner_to_start_after_freeze_and_submit(self):
        cutoff = self.row.commit_time - timedelta(minutes=max(LEAD_MINUTES.values()))
        earlier = cutoff - timedelta(seconds=1)
        with patch("deploy.testnet.comparison.verified_records", return_value=[self.row]):
            past = dispatch_report(self.status, {}, {}, self.archive, cutoff)
            future = dispatch_report(self.status, {}, {}, self.archive, earlier)
            self.row.profits.pop("m7")
            missing = dispatch_report(self.status, {}, {}, self.archive, earlier)
        self.assertEqual(past["historical"]["cases"], 1)
        self.assertEqual(past["forward"]["cases"], 0)
        self.assertEqual(future["forward"]["cases"], 1)
        self.assertEqual(missing["forward"]["cases"], 0)
        self.assertEqual(missing["excluded"], {self.row.scenario["id"]: "missing submission"})

    def capture(self):
        s = self.row.scenario
        prior = self.pairs.start - timedelta(days=2)
        ticks = intervals(prior, "caiso", "day-ahead")
        self.archive._record(
            "caiso", "day-ahead", prior, s["location"], "price", [(t, 30) for t in ticks], []
        )
        self.observe(self.row.commit_time - timedelta(hours=2))
        raw = project(s, {"net_mw": ["1.000"] + ["0.000"] * 23})
        at = self.row.commit_time - timedelta(minutes=52)
        with patch("deploy.testnet.dispatch.now_utc", return_value=at):
            for name in (*LEAD_MINUTES, "m4"):
                (self.pairs.root / name).mkdir()
                revised = self.pairs.adjust(name, name, s, raw, self.archive)
                self.assertEqual(revised, self.row.plans["m2"])
                self.assertNotEqual(revised, raw)
        return raw

    def test_live_replays_original_against_certified_revision_once(self):
        raw = self.capture()
        s = self.row.scenario
        with patch("deploy.testnet.comparison.verified_records", return_value=[self.row]):
            report = dispatch_report(
                self.status, {}, {}, self.archive, self.row.commit_time, self.pairs
            )
        self.assertFalse(report["excluded"])
        self.assertEqual(report["live"]["cases"], 1)
        self.assertEqual(report["historical"]["cases"], 0)
        old = settle(s, raw, [30] * 24)["profit"]
        for entry in report["live"]["miners"].values():
            self.assertEqual(entry["improved"], 1)
            self.assertEqual(entry["original"]["miner"], format(old, ".2f"))
            self.assertEqual(entry["revised"]["miner"], "0.00")
        self.assertEqual(self.pairs.read("m4", "m4", s), (raw, self.row.plans["m2"]))

    def test_restart_keeps_first_pair_and_mismatches_are_excluded(self):
        raw = self.capture()
        s = self.row.scenario
        keys = {"m6": "m6"}
        path = self.pairs.path("m6", s)
        first = path.read_bytes()
        self.pairs.adjust("m6", "m6", s, self.row.plans["m6"], self.archive)
        self.assertEqual(path.read_bytes(), first)
        for change in (
            {"recorded": self.row.commit_time.isoformat()},
            {"hotkey": "m7"},
            {"revised": raw},
            {"version": "old"},
        ):
            path.write_text(json.dumps({**json.loads(first), **change}))
            with self.assertRaisesRegex(ValueError, "m6"):
                replay(self.row, keys, self.archive, self.pairs)
        path.unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            replay(self.row, keys, self.archive, self.pairs)

    def test_record_failure_keeps_original_and_scope_is_public_us_only(self):
        s = self.row.scenario
        original = self.row.plans["m2"]
        with patch("deploy.testnet.dispatch.protect") as guard:
            for other in (
                dict(s, source="private"),
                dict(s, source="customer"),
                dict(s, market="ieso"),
                dict(s, day="2026-12-20"),
            ):
                self.assertIs(self.pairs.adjust("m2", "k", other, original, self.archive), original)
            guard.assert_not_called()
            guard.return_value = project(s, {"net_mw": ["1.000"] + ["0.000"] * 23})
            at = self.row.commit_time - timedelta(minutes=45)
            with (
                patch("deploy.testnet.dispatch.now_utc", return_value=at),
                self.assertLogs("deploy.testnet.dispatch", "ERROR"),
            ):
                self.assertIs(self.pairs.adjust("m2", "k", s, original, self.archive), original)
        self.assertFalse(self.pairs.path("m2", s).exists())
