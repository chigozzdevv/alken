import unittest
from datetime import date, timedelta
from decimal import Decimal

import test_workspace
from alken.rounds import for_market, intervals
from alken_api.store import encode
from test_customer_service import DA, DAY, INPUT, RT, SPEC


def day_after(offset):
    return (date.fromisoformat(DAY) + timedelta(days=offset)).isoformat()


def settled(profit, baseline="10"):
    return {
        "status": "settled",
        "comparison_status": {"baseline": "ready", "hindsight": "pending"},
        "result": {"profit": profit},
        "baseline": {"profit": baseline},
    }


class Dashboard(unittest.TestCase):
    setUp = test_workspace.Workspace.setUp
    call = test_workspace.Workspace.call
    signup = test_workspace.Workspace.signup

    def request_job(self, day=DAY, mechanism=DA, *, asset=None, inputs=INPUT, token=None):
        path = f"assets/{asset or self.asset}/inputs/{day}/{mechanism}"
        return self.call("PUT", path, inputs, token)["job"]

    def store_outcome(self, job, result, delivery=None):
        delivery = delivery or {"status": "delivered", "source": "miner"}
        with self.service.store.connection(write=True) as db:
            db.execute(
                "UPDATE jobs SET delivery=?, result=? WHERE id=?",
                (encode(delivery), encode(result) if result else None, job),
            )

    def test_summary_counts_all_pages_and_rounds_each_change_in_its_own_currency(self):
        for i, profit in enumerate(["10.005"] * 29 + ["9.995", "10.0049"]):
            self.store_outcome(self.request_job(day_after(i)), settled(profit))
        canada = SPEC | {"market": "ieso", "location": "Ontario Zonal Price", "name": "East"}
        east = self.call("POST", "assets", canada, expected=201)["id"]
        self.store_outcome(self.request_job(DAY, RT, asset=east), settled("12.345"))
        self.request_job(day_after(31))
        for i, status in enumerate(("pending", "unavailable"), start=32):
            result = settled("999") | {"baseline": None, "comparison_status": {"baseline": status}}
            self.store_outcome(self.request_job(day_after(i)), result)
        self.store_outcome(self.request_job(day_after(34)), {"status": "void"})
        self.store_outcome(self.request_job(day_after(35)), None, {"status": "unavailable"})

        usd = {"cents": 28, "higher": 29, "equal": 1, "lower": 1}
        cad = {"cents": 235, "higher": 1, "equal": 0, "lower": 0}
        self.assertEqual(len(self.call("GET", "jobs?limit=25")), 25)
        self.assertEqual(
            self.call("GET", "jobs/summary"),
            {
                "count": 37,
                "compared": 32,
                "pending": 2,
                "unavailable": 3,
                "totals": {"USD": usd, "CAD": cad},
            },
        )
        filtered = self.call(
            "GET", f"jobs/summary?asset={self.asset}&from={DAY}&to={day_after(30)}"
        )
        self.assertEqual(filtered["count"], 31)
        self.assertEqual(filtered["totals"], {"USD": usd})
        products = self.call("GET", f"jobs/summary?mechanism={RT}&from={DAY}&to={DAY}")
        self.assertEqual(products["totals"], {"CAD": cad})
        self.assertEqual(self.call("GET", f"jobs/summary?asset={east}&mechanism={DA}")["count"], 0)
        self.assertEqual(self.call("GET", "jobs/summary", token=self.foreign)["count"], 0)
        self.call("GET", f"jobs/summary?asset={east}", token=self.foreign, expected=404)
        for query in ("limit=25", "mechanism=hourly", f"from={day_after(1)}&to={DAY}"):
            self.call("GET", "jobs/summary?" + query, expected=422)

    def test_asset_options_include_stopped_and_older_assets_without_equipment_specs(self):
        for i in range(50):
            self.service.register_asset("customer-a", SPEC | {"name": f"Site {i:02d}"})
        stopped = self.call("POST", "assets", SPEC | {"name": "alpha"}, expected=201)["id"]
        self.call("DELETE", "assets/" + stopped)
        options = self.call("GET", "assets/options")
        self.assertEqual(len(options), 52)
        self.assertEqual(options[0]["id"], stopped)
        self.assertEqual(options[0]["status"], "stopped")
        self.assertEqual(options[1]["id"], self.asset)
        self.assertEqual(options[1]["status"], "active")
        self.assertEqual(options[1]["name"], "Battery")
        self.assertEqual(
            set(options[1]), {"id", "name", "market", "location", "template", "status"}
        )
        self.assertEqual(self.call("GET", "assets/options", token=self.foreign), [])

    def test_unavailable_request_does_not_hide_the_next_schedule(self):
        missed = self.request_job()
        later = self.request_job(day_after(1))
        self.store_outcome(missed, None, {"status": "unavailable"})
        self.assertEqual(self.call("GET", "jobs/next")["schedule"]["job"], later)

    def test_next_schedule_tracks_the_operating_window_and_named_asset(self):
        self.assertIsNone(self.call("GET", "jobs/next")["schedule"])
        later = self.request_job(day_after(1))
        today = self.request_job(inputs=INPUT | {"authorized_planners": []})
        self.store_outcome(later, None)
        self.store_outcome(today, None, {"status": "delivered", "source": "baseline"})
        self.assertEqual(self.call("GET", "jobs")[0]["job"], later)
        self.assertIsNone(self.call("GET", "jobs/next", token=self.foreign)["schedule"])
        times = intervals(DAY, "caiso", DA)
        self.now = times[-1]
        active = self.call("GET", "jobs/next")["schedule"]
        self.assertEqual(active["job"], today)
        self.assertTrue(active["baseline_requested"])
        self.assertEqual(active["asset_name"], "Battery")
        self.assertEqual(active["start"], times[0].isoformat())
        self.assertEqual(active["end"], (self.now + timedelta(hours=1)).isoformat())
        self.assertEqual(self.call("GET", "jobs/" + today)["asset_name"], "Battery")
        self.now += timedelta(hours=1)
        self.assertEqual(self.call("GET", "jobs/next")["schedule"]["job"], later)
        self.now += timedelta(days=1)
        self.assertIsNone(self.call("GET", "jobs/next")["schedule"])

    def test_viewer_and_read_key_can_review_actions_without_private_assignment_or_evidence(self):
        owner = self.signup("owner@example.com")
        email = "member@example.com"
        invite = test_workspace.invite_member(self, email, owner=owner)
        account = {"email": email, "password": "a test password", "invitation": invite["token"]}
        viewer = self.call("POST", "auth/signup", account, "", 201)["token"]
        key = self.call("POST", "keys", {"name": "Reports", "scope": "read"}, owner, 201)["key"]
        asset = self.call("POST", "assets", SPEC, owner, 201)["id"]
        inputs = INPUT | {"authorized_planners": ["private-planner"]}
        job = self.request_job(asset=asset, inputs=inputs, token=owner)
        actions = {"net_mw": ["0.000"] * 24}
        delivery = {
            **actions,
            "status": "delivered",
            "plan_id": "plan_1",
            "source": "miner",
            "planner": "private-planner",
            "selection": {"private_history": {"count": 3}},
            "submission_ref": "internal",
        }
        result = settled("15") | {"source_manifest": {"price": "internal"}, "source_revision": "v2"}
        result["result"].update(actions=actions, contract_cashflow="12")
        self.store_outcome(job, result, delivery)
        path = f"assets/{asset}"
        schedule = f"{path}/schedules/{DAY}/{DA}"
        outcome = f"{path}/results/{DAY}/{DA}"
        self.assertEqual(self.call("GET", "jobs/" + job, token=owner)["inputs"], inputs)
        self.assertEqual(self.call("GET", schedule, token=owner), delivery)
        self.assertEqual(self.call("GET", outcome, token=owner), result)
        for token in (viewer, key):
            detail = self.call("GET", "jobs/" + job, token=token)
            self.assertEqual(detail["asset_name"], "Unnamed asset")
            self.assertNotIn("inputs", detail)
            self.call("GET", f"{path}/inputs/{DAY}/{DA}", token=token, expected=403)
            plan = self.call("GET", schedule, token=token)
            self.assertEqual(plan["net_mw"], actions["net_mw"])
            self.assertFalse({"selection", "planner", "submission_ref"}.intersection(plan))
            report = self.call("GET", outcome, token=token)
            self.assertEqual(report["result"], {"profit": "15", "actions": actions})
            self.assertFalse({"source_revision", "source_manifest"}.intersection(report))
        for url in (schedule, outcome, "jobs/" + job):
            self.call("GET", url, token=self.foreign, expected=404)

    def test_gb_costs_require_a_priced_position_and_negate_energy_cashflow(self):
        prices = [20] * len(intervals(DAY, "gb", RT))
        contracts = INPUT | {"contracted_mwh": [1] * len(prices)}
        assets = []
        for inputs in (contracts, contracts | {"contract_prices": [15] * len(prices)}):
            spec = SPEC | {"market": "gb", "location": "GB"}
            asset = self.call("POST", "assets", spec, expected=201)["id"]
            job = self.request_job(DAY, RT, asset=asset, inputs=inputs)
            self.service.prepare_baseline(
                asset,
                DAY,
                RT,
                prices,
                source_day=day_after(-3),
                published_at=self.now,
                reference="history",
            )
            assets.append((asset, job))
        self.now = for_market(DAY, "gb", RT).checkpoint("storage")
        for asset, job in assets:
            self.service.settle_plan(asset, DAY, RT, prices, reference="actual")
        partial, complete = [self.call("GET", "jobs/" + job) for _, job in assets]
        self.assertEqual(partial["settlement_basis"], "imbalance-component-only")
        for field in ("profit", "energy_cost", "baseline_cost"):
            self.assertIsNone(partial[field])
        self.assertEqual(complete["settlement_basis"], "contract-and-imbalance")
        self.assertEqual(complete["currency"], "GBP")
        for field in ("energy_cost", "baseline_cost"):
            self.assertEqual(Decimal(complete[field]), 240)
        summary = self.call("GET", "jobs/summary")
        self.assertEqual((summary["compared"], summary["unavailable"]), (1, 1))
