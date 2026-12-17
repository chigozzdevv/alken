import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from alken.chain.signing import ReplayKey
from alken.rounds import for_market
from alken_api import CustomerService, access
from alken_api.http import application
from ranking_helpers import qualified
from test_customer_service import DA, DAY, INPUT, RT, SPEC

PRICES = [10, 110] + [50] * 22
FLAT = [20] * 24
HALF_CYCLE = {"net_mw": ["-10.000", "8.600"] + ["0.000"] * 22}


class PrivateHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "registry.sqlite"
        self.first = date.fromisoformat(DAY)
        self.now = for_market(self.first, "caiso", DA).seed_at
        self.reopen()
        self.token = self.service.issue_key("customer", "org")
        self.asset = self.service.register_asset("org", SPEC)["id"]
        self.a, self.b = [ReplayKey().ss58_address for _ in range(2)]

    def reopen(self):
        self.service = CustomerService(self.path, clock=lambda: self.now)

    def get(self, path, *, token=None, expected=200):
        route, _, query = path.partition("?")
        env = {
            "REQUEST_METHOD": "GET",
            "PATH_INFO": "/v1/" + route,
            "QUERY_STRING": query,
            "HTTP_X_API_KEY": token or self.token,
        }
        status = []
        response = application(self.service)(env, lambda code, _: status.append(int(code[:3])))
        body = json.loads(b"".join(response))
        self.assertEqual(status, [expected], body)
        return body

    def profiles(self, asset=None, mechanism=DA):
        body = self.get(f"assets/{asset or self.asset}/planner-performance/{mechanism}")
        return {r["hotkey"]: r for r in body["planners"]}

    def start(self, offset, *, mechanism=DA):
        self.round = for_market(self.first + timedelta(days=offset), "caiso", mechanism)
        self.now = self.round.commit_at - timedelta(seconds=60)
        day = self.now.date() - timedelta(days=2 if mechanism == RT else 0)
        self.service.publish_ranking(
            mechanism,
            "caiso",
            "storage",
            [
                qualified(self.a, self.service.now(), last_day=str(day)),
                qualified(
                    self.b,
                    self.service.now(),
                    last_day=str(day),
                    sum_daily_per_mw="80",
                    without_best_day_per_mw="72",
                ),
            ],
            reference=f"window-{self.round.id}",
        )
        for key in (self.a, self.b):
            self.service.set_available(key, True, lease_seconds=240)

    def request(self, asset=None, *, org="org", planners=None, history=FLAT, automatic=False):
        asset = asset or self.asset
        r = self.round
        planners = [self.a] if planners is None else planners
        if automatic:
            access.configure(self.service, org, asset, r.mechanism, {"planners": planners})
            selection = {"planner_selection": "automatic"}
        else:
            selection = {"authorized_planners": planners}
        job = self.service.put_inputs(
            org, asset, str(r.day), r.mechanism, {**INPUT, "start_energy_mwh": 0, **selection}
        )
        if history is not None:
            self.service.prepare_baseline(
                asset,
                str(r.day),
                r.mechanism,
                history,
                source_day=str(r.day - timedelta(days=2)),
                published_at=self.now,
                reference=f"history-{r.id}",
            )
        return job["job"]

    def submit(self, job, planner=None):
        self.service.submit_private(
            planner or self.a, job["job"], job["input_revision"], HALF_CYCLE
        )

    def settle(self, asset=None, *, defer=False):
        day = str(self.round.day)
        self.now = self.round.checkpoint("storage") + timedelta(seconds=1)
        return self.service.settle_plan(
            asset or self.asset,
            day,
            DA,
            PRICES,
            reference=f"prices-{day}",
            defer_comparisons=defer,
        )

    def run_day(self, offset, *, history=FLAT, miss=False):
        self.start(offset)
        expected = self.request(history=history, automatic=True)
        self.now = self.round.commit_at
        (job,) = self.service.private_jobs(self.a)
        self.assertEqual(job["job"], expected)
        if not miss:
            self.submit(job)
        self.now = self.round.reveal_at
        delivered = self.service.schedule("org", self.asset, str(self.round.day), DA)
        self.assertEqual(delivered["source"], "baseline" if miss else "miner")
        return self.settle()

    def test_simultaneous_freezes_reserve_one_slot_across_assets(self):
        self.start(0)
        second = self.service.register_asset("org", SPEC)["id"]
        requests = {self.request(): self.asset, self.request(second): second}
        self.now = self.round.commit_at
        with ThreadPoolExecutor(max_workers=4) as pool:
            polls = list(pool.map(self.service.private_jobs, [self.a] * 4))
        (job,) = polls[0]
        self.assertTrue(all(poll == [job] for poll in polls))
        assigned = requests.pop(job["job"])
        (other,) = requests.values()
        self.submit(job)
        self.reopen()
        self.now = self.round.reveal_at
        for asset, source in ((assigned, "miner"), (other, "baseline")):
            delivered = self.service.schedule("org", asset, str(self.round.day), DA)
            self.assertEqual(delivered["source"], source)
        self.settle(other)
        self.settle(assigned, defer=True)
        profile = self.profiles(other)[self.a]
        self.assertEqual((profile["compared_days"], profile["missed"]), (0, 0))
        self.assertEqual(profile["outstanding"], 1)
        self.reopen()
        self.settle(assigned)
        self.settle(assigned)
        profile = self.profiles(other)[self.a]
        self.assertEqual((profile["compared_days"], profile["outstanding"]), (1, 0))
        self.assertEqual(Decimal(profile["net"]), Decimal("811.60"))

    def test_promotion_counts_distinct_operating_days_and_limits_batch_size(self):
        for day in range(3):
            self.run_day(day)
        self.assertEqual(self.profiles()[self.a]["limit"], 3)
        self.start(3)
        assets = [self.service.register_asset("org", SPEC)["id"] for _ in range(4)]
        requested = {self.request(asset): asset for asset in assets}
        self.now = self.round.commit_at
        jobs = self.service.private_jobs(self.a)
        self.assertEqual(len(jobs), 3)
        for job in jobs:
            self.submit(job)
        for job in jobs:
            self.settle(requested[job["job"]])
        self.assertEqual(self.profiles()[self.a]["compared_days"], 4)
        for day in range(4, 7):
            self.run_day(day)
        self.reopen()
        profile = self.profiles()[self.a]
        self.assertEqual((profile["compared_days"], profile["limit"]), (7, 10))

    def test_private_loss_changes_discovery_and_assignment_only_for_the_affected_org(self):
        self.run_day(0, history=PRICES)
        self.start(1)
        other = self.service.issue_key("customer", "other")
        public = self.get("planners", token=other)[0]["scores"]
        self.assertEqual([row["hotkey"] for row in public], [self.a, self.b])
        self.assertNotIn("private_history", public[0])
        ranked = self.get("planners?max_loss_per_mw=40.58")[0]["scores"]
        self.assertEqual([row["hotkey"] for row in ranked], [self.b, self.a])
        strict = self.get("planners?max_loss_per_mw=40.57")[0]["scores"]
        self.assertEqual([row["hotkey"] for row in strict], [self.b])
        job = self.request(planners=[self.a, self.b], automatic=True)
        self.now = self.round.commit_at
        self.assertEqual(self.service.private_jobs(self.a), [])
        self.assertEqual(self.service.private_jobs(self.b)[0]["job"], job)

    def test_late_baseline_comparison_cannot_change_the_next_frozen_assignment(self):
        self.start(0)
        self.request()
        self.now = self.round.commit_at
        self.submit(self.service.private_jobs(self.a)[0])
        self.settle(defer=True)
        self.start(1)
        expected = self.request(planners=[self.a, self.b])
        self.now = self.round.commit_at
        self.reopen()
        self.service.settle_plan(self.asset, DAY, DA, PRICES, reference=f"prices-{DAY}")
        self.assertEqual(self.profiles()[self.a]["compared_days"], 1)
        self.assertEqual(self.service.private_jobs(self.a), [])
        self.assertEqual(self.service.private_jobs(self.b)[0]["job"], expected)

    def test_profit_below_baseline_triggers_cooldown_and_routes_to_next_planner(self):
        for offset in (0, 1):
            result = self.run_day(offset, history=PRICES)
            self.assertEqual(Decimal(result["result"]["profit"]), Decimal("811.60"))
            self.assertEqual(Decimal(result["baseline"]["profit"]), Decimal("1623.20"))
        self.reopen()
        profile = self.profiles()[self.a]
        self.assertEqual(Decimal(profile["net"]), Decimal("-1623.20"))
        self.assertEqual(Decimal(profile["worst_loss_per_mw"]), Decimal("40.58"))
        self.assertIsNotNone(profile["suspended_until"])
        self.start(2)
        expected = self.request(planners=[self.a, self.b])
        self.now = self.round.commit_at
        self.assertEqual(self.service.private_jobs(self.a), [])
        (job,) = self.service.private_jobs(self.b)
        self.assertEqual(job["job"], expected)
        self.submit(job, self.b)
        self.settle()
        self.start(10)
        self.request()
        self.request(self.service.register_asset("org", SPEC)["id"])
        self.now = self.round.commit_at
        self.assertEqual(len(self.service.private_jobs(self.a)), 1)
        self.assertEqual(self.profiles()[self.a]["limit"], 1)

    def test_only_assigned_misses_count_and_baselines_never_earn_private_credit(self):
        self.run_day(0, miss=True)
        self.start(1)
        self.request(planners=[])
        self.settle()
        profile = self.profiles()[self.a]
        self.assertEqual((profile["missed"], profile["compared_days"]), (1, 0))
        self.assertIsNone(profile["suspended_until"])
        self.run_day(2, miss=True)
        self.reopen()
        profile = self.profiles()[self.a]
        self.assertEqual((profile["missed"], profile["compared_days"]), (2, 0))
        self.assertIsNotNone(profile["suspended_until"])
        self.start(3)
        self.request()
        self.now = self.round.commit_at
        self.assertEqual(self.service.private_jobs(self.a), [])
        self.now = self.round.reveal_at
        plan = self.service.schedule("org", self.asset, str(self.round.day), DA)
        self.assertEqual(plan["source"], "baseline")

    def test_suspension_is_private_to_the_organization_and_product(self):
        self.run_day(0, miss=True)
        self.run_day(1, history=PRICES)
        other = self.service.register_asset("other", SPEC)["id"]
        other_key = self.service.issue_key("customer", "other")
        planner_token = self.service.issue_key("planner", self.a)
        path = f"assets/{self.asset}/planner-performance/{DA}"
        self.get(path, token=other_key, expected=404)
        self.get(path, token=planner_token, expected=404)
        self.assertIsNotNone(self.profiles()[self.a]["suspended_until"])
        self.start(2)
        self.request()
        other_job = self.request(other, org="other")
        self.now = self.round.commit_at
        (job,) = self.service.private_jobs(self.a)
        self.assertEqual(job["job"], other_job)
        path = f"assets/{other}/planner-performance/{DA}"
        (profile,) = self.get(path, token=other_key)["planners"]
        self.assertEqual((profile["compared_days"], profile["missed"]), (0, 0))
        self.assertIsNone(profile["suspended_until"])
        self.start(2, mechanism=RT)
        rt_job = self.request(history=None)
        self.now = self.round.commit_at
        (job,) = self.service.private_jobs(self.a)
        self.assertEqual(job["job"], rt_job)
        self.assertIsNone(self.profiles(mechanism=RT)[self.a]["suspended_until"])
