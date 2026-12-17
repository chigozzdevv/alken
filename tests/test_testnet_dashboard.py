import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from alken.evaluation import Journal
from alken.rounds import as_day
from alken.scenarios import derive
from alken.scoring import ScenarioResult
from alken.scoring.performance import RANKING_RULE

from deploy.testnet.dashboard import (
    credit_evidence,
    evaluations,
    observed_scores,
    round_activity,
    standings,
    worker_report,
)
from deploy.testnet.results import export_final, public_results
from deploy.testnet.runtime import score_digests
from deploy.testnet.status import TESTNET_GENESIS
from deploy.testnet.trial import campaign, planned_slots

ONTARIO_SEED = "b29521c1effd0d718f90d8774aa765a5a25766c5eeaa579863481dbb847dc82b"


class RoundActivity(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_current_commitment_vector_counts(self):
        rounds = campaign(as_day("2026-12-16"))
        first, da, rt = rounds[:3]
        start = first.seed_at
        chain = SimpleNamespace(commitments=AsyncMock())
        miners = {"a": 2, "b": 3, "c": 4}

        def commit(signer, when, hashes):
            return SimpleNamespace(
                signer=signer, height=75, time=when.timestamp(), data={"hashes": hashes}
            )

        async def read(when):
            return await round_activity(chain, rounds, when, 78, miners)

        self.assertIsNone((await read(start - timedelta(seconds=1)))["open"])
        chain.commitments.assert_not_awaited()
        chain.commitments.return_value = [
            commit("a", start, ["a" * 64]),
            commit("b", start - timedelta(seconds=1), ["a" * 64]),
            commit("c", start, [None]),
        ]
        result = await read(start)
        self.assertEqual(result["open"]["blocks"], {"2": 75})
        self.assertEqual(result["nextSeed"], da.seed_at.isoformat())
        chain.commitments.return_value = [
            commit("a", start, ["a" * 64, "b" * 64]),
            commit("b", first.commit_at, ["c" * 64, "d" * 64]),
            commit("c", first.commit_at, ["e" * 64]),
        ]
        result = await read(first.commit_at)
        self.assertEqual(result["revealing"], [first.id])
        self.assertEqual(result["open"]["rounds"], [da.id, rt.id])
        self.assertEqual(result["open"]["blocks"], {"3": 75})
        self.assertEqual((await read(first.reveal_at))["revealing"], [])
        self.assertIsNone((await read(rounds[-1].reveal_at))["open"])


class PublicReports(unittest.TestCase):
    def test_final_snapshot_requires_all_registries_and_grace_period(self):
        day = as_day("2026-12-16")
        rounds = campaign(day)
        stop = rounds[-1].checkpoint("storage") + timedelta(days=1)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = Journal(root / "journal.sqlite").path
            reports = root / "reports"
            reports.mkdir()
            export_final(path, reports, day, stop - timedelta(seconds=1))
            self.assertFalse((reports / "final.sqlite").exists())
            with self.assertRaises(FileNotFoundError):
                export_final(path, reports, day, stop)
            for r in rounds:
                file = root / "registries" / (r.id + ".json")
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(json.dumps({"round": r.id}))
            export_final(path, reports, day, stop)
            self.assertEqual(len(list((reports / "registries").glob("*/*.json"))), 56)
            with closing(sqlite3.connect(reports / "final.sqlite")) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM groups").fetchone(), (0,))

    def test_ranking_counts_only_eligible_groups_and_splits_duplicates(self):
        day = as_day("2026-12-16")
        records = []
        miners = {"a": 2, "b": 3, "c": 4}
        registrations = {k: {"at": "2026-12-13T00:00:00+00:00"} for k in miners}
        for r in campaign(day):
            if r.name != "day-ahead-1" or r.day > day + timedelta(days=3):
                continue
            for s in derive(r, ONTARIO_SEED)[:3]:
                plans = {k: {"net_mw": ["0"] * s["intervals"]} for k in ("a", "b")}
                records.append(
                    ScenarioResult(
                        s,
                        r.commit_at,
                        Decimal(2),
                        Decimal(6),
                        {"a": Decimal(4), "b": Decimal(4)},
                        plans,
                    )
                )
        early = standings(records[:3], miners, registrations, day)
        self.assertEqual(early["day-ahead"]["rule"], RANKING_RULE)
        self.assertEqual(early["day-ahead"]["scope"], "matched-benchmarks")
        self.assertIsNone(early["day-ahead"]["rows"][0]["score"])
        self.assertEqual(early["day-ahead"]["groups"], {"ieso/storage": 3})
        latest = standings(records, miners, registrations, day + timedelta(days=3))
        self.assertEqual(latest["real-time"]["total"], 0)
        self.assertIsNone(latest["real-time"]["rows"][0]["reliability"])
        rows = latest["day-ahead"]["rows"]
        self.assertEqual([r["weight"] for r in rows], [0.5, 0.5, 0])
        self.assertEqual([r["eligible"] for r in rows], [True, True, False])
        self.assertEqual([r["due"] for r in rows], [12, 12, 12])
        self.assertEqual([r["reliability"] for r in rows], [1, 1, 0])
        self.assertEqual(rows[0]["wins"], 12)
        self.assertEqual(rows[2]["valid"], 0)
        self.assertEqual(
            standings(records, miners, registrations, day + timedelta(days=17))["day-ahead"][
                "total"
            ],
            0,
        )

    def test_seeded_cases_require_both_journals_at_the_checkpoint(self):
        day = as_day("2026-12-16")
        rounds = campaign(day)
        r = rounds[0]
        start = r.seed_at
        checkpoint = r.checkpoint("storage")
        seeds = {start.isoformat(): {"hash": ONTARIO_SEED, "height": 8657586}}
        workers = {key: {"scores": {}} for key in ("v1", "v2")}
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertFalse(evaluations(rounds, {}, start, workers, root, {}))
            cases = evaluations(rounds, seeds, start, workers, root, {})
            self.assertEqual(len(cases), 6)
            self.assertEqual([x["asset"]["energy_mwh"] for x in cases[:3]], [40, 80, 400])
            self.assertTrue(all(x["result"] is None for x in cases))
            path = Journal(root / "journal.sqlite").path
            self.assertEqual(public_results(path, day), {})
            scenario = derive(r, ONTARIO_SEED)[0]
            row = {
                "scenario": scenario,
                "profits": {"miner": "4"},
                "plans": {"miner": {"net_mw": []}},
                "baseline": "2",
                "hindsight": "6",
            }
            with closing(sqlite3.connect(path)) as db, db:
                db.execute(
                    "INSERT INTO groups VALUES (?,?,?,?,?)",
                    (
                        TESTNET_GENESIS[2:] + "/713/group",
                        r.mechanism,
                        str(day),
                        "a" * 64,
                        json.dumps([row]),
                    ),
                )
            output = public_results(path, day)
            for key, worker in workers.items():
                (root / key).mkdir()
                (root / key / "results.json").write_text(json.dumps(output))
                worker["scores"] = score_digests(path, day, day)

            def result(at):
                return evaluations(rounds, seeds, at, workers, root, {"miner": 3})[0]["result"]

            self.assertIsNone(result(start))
            self.assertEqual(result(checkpoint)["profits"], {"3": "4"})
            self.assertNotIn("plans", result(checkpoint))
            workers["v2"]["scores"] = {}
            self.assertIsNone(result(checkpoint))
            workers["v2"]["scores"] = workers["v1"]["scores"]
            (root / "v2/results.json").write_text("{}")
            self.assertIsNone(result(checkpoint))

    def test_slot_calendar_matches_competition(self):
        for r in campaign(as_day("2026-12-16"))[:4]:
            self.assertEqual(
                list(planned_slots(r)),
                [(s["id"], s["market"], s["template"]) for s in derive(r, ONTARIO_SEED)],
            )

    def test_credit_requires_a_matching_miner_and_observed_alpha_growth(self):
        validators = [
            {"uid": i, "hotkey": str(i), "role": "validator", "permit": True} for i in [0, 1]
        ]
        miner = {
            "uid": 3,
            "role": "forecast",
            "hotkey": "miner",
            "permit": False,
            "incentive": 0.1,
            "emissionRao": 240,
            "alphaRao": 240,
        }
        now = {
            "height": 102,
            "firstDay": "2026-12-16",
            "firstEmission": 99,
            "scores": {"matched": 108},
            "participants": [*validators, miner],
            "weights": {"dayAhead": {"0": {"3": 0.5}, "1": {"3": 0.4}}},
        }
        before = deepcopy(now)
        before["height"] = 101
        before["participants"][-1]["alphaRao"] = 0
        self.assertEqual(credit_evidence(None, now), {})
        self.assertEqual(credit_evidence(before, now)["miner"]["afterRao"], 240)
        for key, value in (
            ("permit", True),
            ("incentive", 0),
            ("emissionRao", 0),
            ("alphaRao", 0),
            ("uid", 4),
        ):
            with self.subTest(key=key):
                changed = deepcopy(now)
                changed["participants"][-1][key] = value
                self.assertEqual(credit_evidence(before, changed), {})
        del now["weights"]["dayAhead"]["1"]
        self.assertEqual(credit_evidence(before, now), {})

    def test_pairing_excludes_unscored_wrong_network_and_conflicting_outcomes(self):
        first = as_day("2026-12-16")
        rounds = campaign(first)
        scenarios = derive(rounds[0], bytes(32))
        with tempfile.TemporaryDirectory() as d:
            path = Journal(Path(d) / "journal.sqlite").path
            with closing(sqlite3.connect(path)) as db, db:
                for index, netuid in enumerate([713, 713, 714]):
                    sid = TESTNET_GENESIS[2:] + f"/{netuid}/{index}"
                    record = {
                        "scenario": scenarios[index],
                        "profits": {} if index == 1 else {"m": "3.1"},
                    }
                    db.execute(
                        "INSERT INTO groups VALUES (?,?,?,?,?)",
                        (sid, "day-ahead", str(first), "a" * 64, json.dumps([record])),
                    )
            left = score_digests(path, first, first)
            self.assertEqual(list(left), [scenarios[0]["id"]])
            now = rounds[0].seed_at
            self.assertIsNone(observed_scores(rounds, left, None, now, set()))
            both = observed_scores(rounds, left, left, now, set(left))
            self.assertEqual((both["matched"], both["expected"]), (0, 756))
            self.assertEqual(both["due"], 0)
            first = rounds[0].checkpoint("storage")
            self.assertEqual(both["nextCheckpoint"], first.isoformat())
            self.assertEqual(observed_scores(rounds, left, left, first, set())["matched"], 0)
            self.assertEqual(observed_scores(rounds, left, left, first, set(left))["matched"], 1)
            mismatch = observed_scores(
                rounds, left, dict.fromkeys(left, "b" * 64), first, set(left)
            )
            self.assertEqual(mismatch["due"], 16)
            self.assertEqual((mismatch["matched"], mismatch["disagreements"]), (0, 1))

    def test_worker_cannot_supply_a_symlink_or_another_workers_report(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "v1").mkdir()
            path = base / "v1/status.json"
            path.write_text('{"node":"v2","phase":"scheduled"}')
            self.assertEqual(worker_report(base, "v1"), {})
            (base / "v2").mkdir()
            (base / "v2/status.json").symlink_to(path)
            self.assertEqual(worker_report(base, "v2"), {})
