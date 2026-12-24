import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from alken.chain.signing import ReplayKey
from alken.evaluation import Journal
from alken.rounds import as_day
from alken.scenarios import derive
from alken.scoring import ScenarioResult
from alken.scoring.performance import RANKING_RULE

from deploy.testnet.dashboard import (
    credit_evidence,
    evaluations,
    observed_scores,
    reporting_days,
    round_activity,
    snapshot,
    standings,
    worker_report,
)
from deploy.testnet.results import export_final, export_reports, public_results
from deploy.testnet.runtime import NODES, REGISTRATION, extra_participants, score_digests
from deploy.testnet.status import TESTNET_GENESIS
from deploy.testnet.trial import campaign, campaign_starts, closes_at, planned_slots

ONTARIO_SEED = "b29521c1effd0d718f90d8774aa765a5a25766c5eeaa579863481dbb847dc82b"


class RoundActivity(unittest.IsolatedAsyncioTestCase):
    async def test_report_includes_only_registered_additions_and_keeps_original_roster(self):
        day = as_day("2026-12-16")
        now = campaign(day)[0].seed_at - timedelta(seconds=1)
        keys = {node: ReplayKey().ss58_address for node in NODES}
        additions = {node: ReplayKey().ss58_address for node in ("m6", "m7", "m8")}
        neurons = {
            address: SimpleNamespace(
                uid=uid,
                validator_permit=node.startswith("v"),
                incentive=0,
                dividends=0,
                emission=SimpleNamespace(rao=0),
                alpha_stake=SimpleNamespace(rao=0),
                block_at_registration=uid + 1,
            )
            for uid, (node, address) in enumerate((keys | additions).items())
        }
        graph = SimpleNamespace(
            owner_hotkey=keys["v1"],
            network_registered_at=REGISTRATION,
            by_hotkey=neurons.get,
            raw={"dividends": [0] * len(neurons)},
        )
        client = SimpleNamespace(
            _substrate=SimpleNamespace(block_hash=AsyncMock(return_value=TESTNET_GENESIS)),
            finalized_block=AsyncMock(return_value=50),
            subnets=SimpleNamespace(
                metagraph=AsyncMock(return_value=graph),
                mechanism_count=AsyncMock(return_value=2),
                mechanism_emission_split=AsyncMock(return_value=[]),
            ),
            timestamp=AsyncMock(return_value=now),
            query=AsyncMock(return_value=1),
            weights=SimpleNamespace(weights=AsyncMock(return_value={})),
        )
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / "extras.json"
            self.assertEqual(extra_participants(keys, path), {})
            original = await snapshot(client, keys, day, root)
            path.write_text(json.dumps(additions))
            extras = extra_participants(keys, path)
            last = neurons.pop(extras["m8"])
            partial = await snapshot(client, keys, day, root, original, extra_keys=extras)
            neurons[extras["m8"]] = last
            graph.raw["dividends"].pop()
            full = await snapshot(client, keys, day, root, partial, extra_keys=extras)
        self.assertEqual(list(keys), list(NODES))
        self.assertEqual(original["voterEnrollment"], full["voterEnrollment"])
        self.assertEqual(full["voterEnrollment"]["firstSeed"], "2026-12-19T22:00:00+00:00")
        self.assertEqual(full["voterEnrollment"]["lastSeed"], "2027-01-10T22:00:00+00:00")
        self.assertEqual(full["voterEnrollment"]["requiredSignatures"], 2)
        self.assertEqual(original["participants"], full["participants"][:7])
        self.assertNotIn(extras["m8"], partial["registrations"])
        self.assertIsNone(full["participants"][-1]["dividends"])
        self.assertEqual(full["participants"][-2]["dividends"], 0)
        self.assertEqual(
            [p["role"] for p in full["participants"][7:]],
            ["statistical", "learned", "risk-aware"],
        )
        for report, count in ((original, 5), (partial, 7), (full, 8)):
            self.assertEqual(len(report["registrations"]), count)
            for board in report["leaderboard"].values():
                self.assertEqual(len(board["rows"]), count)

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
    @patch.dict(os.environ, ALKEN_NEXT_TRIAL="2026-12-30")
    def test_dashboard_keeps_the_first_trial_primary_through_grace(self):
        first, second = campaign_starts(as_day("2026-12-16"))
        start = campaign(second)[0].seed_at
        self.assertEqual(reporting_days(first, start - timedelta(seconds=1)), (first,))
        self.assertEqual(reporting_days(first, start), (first, second))
        self.assertEqual(
            reporting_days(first, closes_at(first) - timedelta(seconds=1)), (first, second)
        )
        self.assertEqual(reporting_days(first, closes_at(first)), (second,))
        self.assertEqual(closes_at(second).isoformat(), "2027-01-15T08:00:00+00:00")
        for wrong in ("2026-12-29", "2026-12-31"):
            with patch.dict(os.environ, ALKEN_NEXT_TRIAL=wrong), self.assertRaises(ValueError):
                campaign_starts(first)

    @patch.dict(os.environ, ALKEN_NEXT_TRIAL="2026-12-30")
    def test_followup_freezes_only_its_own_journal_and_registries(self):
        first, second = campaign_starts(as_day("2026-12-16"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = Journal(root / "journal.sqlite").path
            reports = root / "reports"
            for d in (first, second):
                for r in campaign(d):
                    file = root / "registries" / (r.id + ".json")
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_text(json.dumps({"round": r.id}))
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute(
                        "INSERT INTO groups VALUES (?,?,?,?,?)",
                        (f"{TESTNET_GENESIS[2:]}/713/{d}", "real-time", str(d), "a" * 64, "[]"),
                    )
            export_reports(path, reports / "results.json", first, closes_at(first))
            frozen = (reports / "final.sqlite").read_bytes()
            self.assertFalse((reports / str(second) / "final.sqlite").exists())
            export_reports(path, reports / "results.json", first, closes_at(second))
            self.assertEqual((reports / "final.sqlite").read_bytes(), frozen)
            for d, folder in ((first, reports), (second, reports / str(second))):
                with closing(sqlite3.connect(folder / "final.sqlite")) as db:
                    self.assertEqual(db.execute("SELECT day FROM groups").fetchall(), [(str(d),)])
                self.assertEqual(len(list((folder / "registries").glob("*/*.json"))), 56)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM groups").fetchone()[0], 2)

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
        expanded = standings(
            records,
            {**miners, "new": 7, "waiting": 8},
            {
                **registrations,
                "new": {"at": records[3].commit_time.isoformat()},
                "waiting": {"at": records[-1].commit_time.isoformat()},
            },
            day + timedelta(days=3),
        )["day-ahead"]
        by_uid = {r["uid"]: r for r in expanded["rows"]}
        self.assertEqual([by_uid[uid] for uid in miners.values()], rows)
        self.assertEqual(by_uid[7]["due"], 6)
        self.assertEqual(by_uid[8]["due"], 0)
        self.assertIsNone(by_uid[8]["reliability"])
        self.assertEqual(expanded["total"], latest["day-ahead"]["total"])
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
            "dividends": 0,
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
        miner["permit"] = True
        credit = credit_evidence(before, now)["miner"]
        self.assertTrue(credit["permit"])
        self.assertEqual(credit["dividends"], 0)
        for key, value in (
            ("dividends", 0.1),
            ("dividends", None),
            ("incentive", 0),
            ("emissionRao", 0),
            ("alphaRao", 0),
            ("uid", 4),
        ):
            with self.subTest(key=key):
                changed = deepcopy(now)
                changed["participants"][-1][key] = value
                self.assertEqual(credit_evidence(before, changed), {})
        for earlier in (False, True):
            start, end = deepcopy(before), deepcopy(now)
            selected = start if earlier else end
            selected["participants"][-1]["dividends"] = 0.1
            self.assertEqual(credit_evidence(start, end), {})
            selected["participants"][-1]["dividends"] = 0
            selected["weights"]["dayAhead"]["3"] = {"4": 0.5}
            self.assertEqual(credit_evidence(start, end), {})
        now["credits"] = {"miner": credit}
        later = deepcopy(now)
        later["height"] += 1
        later["participants"][-1]["dividends"] = 0.1
        self.assertEqual(credit_evidence(now, later), now["credits"])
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
