import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from alken.chain.signing import ReplayKey, public_key
from alken.evaluation import Journal, _write_result
from alken.rounds import for_market
from alken.scoring import ScenarioResult
from alken.scoring.performance import RANKING_RULE
from alken_api import CustomerService, access
from alken_api.selection import POLICY
from ranking_helpers import qualified
from test_customer_service import DA, DAY, INPUT, SPEC


class CustomerSelectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "registry.sqlite"
        self.r = for_market(DAY, "caiso", DA)
        self.now = self.r.commit_at - timedelta(seconds=60)
        self.service = CustomerService(self.path, clock=lambda: self.now)
        self.asset = self.service.register_asset("customer", SPEC)["id"]
        self.a, self.b = [ReplayKey().ss58_address for _ in range(2)]

    def publish(self, *scores, revision="r1"):
        self.service.publish_ranking(DA, "caiso", "storage", scores, reference=revision)
        for row in scores:
            self.service.set_available(row["hotkey"], True)

    def order(self, **settings):
        return [
            row["hotkey"]
            for group in self.service.available_planners(**settings)
            for row in group["scores"]
        ]

    def request(self, **settings):
        return self.service.put_inputs("customer", self.asset, DAY, DA, {**INPUT, **settings})

    def test_certificate_window_to_automatic_delivery(self):
        journal = Journal(self.path.with_name("journal.sqlite"))
        genesis = "a" * 64
        certificates = {}
        tail = ReplayKey().ss58_address
        end = self.now.date()
        with closing(sqlite3.connect(journal.path)) as db, db:
            for i in range(10):
                day = (end - timedelta(days=i)).isoformat()
                r = for_market(day, "caiso", DA)
                s = {
                    **SPEC,
                    "day": day,
                    "round": r.id,
                    "product": "da",
                    "id": f"{r.id}/caiso/00",
                    "source": "synthetic",
                    "intervals": 24,
                }
                profits = {
                    self.a: 300 if i else -500,
                    self.b: 200,
                    tail: 300 if i else -6000,
                }
                plans = {
                    key: {"net_mw": [value] * 24}
                    for key, value in zip(profits, ("1.000", "2.000", "3.000"), strict=True)
                }
                record = ScenarioResult(s, r.commit_at, Decimal(0), Decimal(300), profits, plans)
                identity = f"{genesis}/1/{day}"
                certificates[identity] = f"certificate-{i}"
                db.execute(
                    "INSERT INTO groups VALUES(?,?,?,?,?)",
                    (
                        identity,
                        DA,
                        day,
                        certificates[identity],
                        json.dumps([_write_result(record)]),
                    ),
                )
        registration = self.now - timedelta(days=20)
        newcomer = ReplayKey().ss58_address
        registrations = dict.fromkeys(profits, registration)
        registrations[newcomer] = self.now - timedelta(days=3)
        publication = self.service.publish_window(
            journal,
            registrations,
            as_of=end,
            mechanism=DA,
            owner="owner",
            genesis=genesis,
            netuid=1,
            certificates=certificates,
        )
        evidence = self.service.window_evidence(publication["reference"])
        self.assertEqual(evidence["rule"], RANKING_RULE)
        self.assertEqual(evidence["certificates"], certificates)
        (unscored,) = evidence["unscored"]
        self.assertEqual(unscored["hotkey"], newcomer)
        self.assertEqual(unscored["metrics"]["due"], 3)
        self.assertEqual(unscored["metrics"]["missed_opportunity"], "900")
        group = next(g for g in self.service.leaderboard() if g["scores"])
        self.assertEqual([s["hotkey"] for s in group["scores"]], [self.a, self.b, tail])
        self.assertEqual(Decimal(group["scores"][-1]["score"]), Decimal("-1.1"))
        for key in profits:
            self.service.set_available(key, True)
        self.assertEqual(self.order(risk_preference="aggressive"), [self.a, self.b])
        self.assertEqual(self.order(), [self.b, self.a])
        self.assertEqual(self.order(max_loss_per_mw="24.99"), [self.b])
        access.configure(self.service, "customer", self.asset, DA, {"planners": [self.a, self.b]})
        job = self.request(planner_selection="automatic")
        self.now = self.r.commit_at
        self.assertEqual(self.service.private_jobs(self.a), [])
        self.assertEqual(self.service.private_jobs(self.b)[0]["job"], job["job"])
        self.service.submit_private(
            self.b, job["job"], job["input_revision"], {"net_mw": ["0.000"] * 24}
        )
        self.now = self.r.reveal_at
        delivered = self.service.schedule("customer", self.asset, DAY, DA)
        self.assertEqual(delivered["planner"], self.b)
        decision = delivered["selection"]
        self.assertEqual(decision["policy"], POLICY)
        self.assertEqual(decision["risk_preference"], "balanced")
        self.assertEqual(decision["reference"], publication["reference"])
        self.assertEqual(Decimal(decision["adjusted_per_mw"]), 10)
        self.assertEqual(decision["metrics"]["net"], "2000")
        reopened = CustomerService(self.path, clock=lambda: self.now)
        self.assertEqual(reopened.schedule("customer", self.asset, DAY, DA), delivered)

    def test_independent_evidence_checks_even_with_explicit_authorization(self):
        row = qualified(self.a, self.service.now())
        for i, changed in enumerate(
            [
                {"valid": 18},
                {"opportunities": 9},
                {"opportunities": 21},
                {"gap": "500"},
                {"scale": "50000"},
                {"missed_opportunity": "200"},
                {"valid_days": 6},
                {"valid_days": 15},
                {"net_without_best_day": "0"},
                {"without_best_day_per_mw": "-1"},
                {"worst_loss_per_mw": "-1"},
                {"net": "NaN"},
                {"due": True},
                {"last_day": str(self.now.date() - timedelta(days=2))},
                {"last_day": DAY},
            ]
        ):
            with self.subTest(changed=changed):
                self.publish(qualified(self.a, self.service.now(), **changed), revision=str(i))
                self.assertEqual(self.order(risk_preference="aggressive"), [])
        for i, change in enumerate(
            [{"eligible": False}, {"score": 0}, {"rule": "prior"}, {"metrics": {}}]
        ):
            self.publish({**row, **change}, revision=f"row-{i}")
            self.assertEqual(self.order(), [])
        self.publish({"hotkey": self.a, "score": 1, "eligible": True}, revision="legacy")
        self.request(authorized_planners=[self.a])
        self.now = self.r.commit_at
        self.assertEqual(self.service.private_jobs(self.a), [])

    def test_boundary_coverage_and_deterministic_ties(self):
        expected = sorted([self.a, self.b], key=public_key)
        rows = [
            qualified(key, self.service.now(), valid=19, valid_days=7) for key in reversed(expected)
        ]
        self.publish(*rows)
        self.assertEqual(self.order(max_loss_per_mw=0), expected)
        self.publish(qualified(self.a, self.service.now(), valid=94, due=100), revision="too-few")
        self.assertEqual(self.order(), [])

    def test_fresh_check_of_same_revision_survives_restart(self):
        self.now -= timedelta(hours=2)
        row = qualified(self.a, self.service.now())
        self.publish(row)
        self.request(authorized_planners=[self.a])
        self.now = self.r.commit_at - timedelta(seconds=10)
        self.service.set_available(self.a, True)
        self.assertEqual(self.order(), [])
        self.publish(row)
        self.assertEqual(self.order(), [self.a])
        self.now = self.r.commit_at
        self.service.set_available(self.a, False)
        self.service.publish_ranking(DA, "caiso", "storage", [], reference="after-cutoff")
        self.now += timedelta(seconds=10)
        restarted = CustomerService(self.path, clock=lambda: self.now)
        self.assertEqual(len(restarted.private_jobs(self.a)), 1)
        self.assertEqual(restarted.available_planners(), [])

    def test_post_cutoff_recheck_cannot_resurrect_stale_evidence(self):
        self.now -= timedelta(hours=2)
        row = qualified(self.a, self.service.now())
        self.publish(row)
        self.request(authorized_planners=[self.a])
        self.service.prepare_baseline(
            self.asset,
            DAY,
            DA,
            list(range(24, 0, -1)),
            source_day="2026-12-20",
            published_at=self.now,
            reference="previous",
        )
        self.now = self.r.commit_at - timedelta(seconds=10)
        self.service.set_available(self.a, True)
        self.now = self.r.commit_at
        self.publish(row)
        self.assertEqual(self.order(), [self.a])
        self.assertEqual(self.service.private_jobs(self.a), [])
        self.now = self.r.reveal_at
        plan = self.service.schedule("customer", self.asset, DAY, DA)
        self.assertEqual(plan["source"], "baseline")
        self.assertNotIn("metrics", plan["selection"])
        self.assertEqual(
            plan["selection"]["checked_at"],
            (self.r.commit_at - timedelta(hours=2, minutes=1)).timestamp(),
        )
