import unittest
from datetime import date, timedelta

import test_workspace
from alken.chain.signing import ReplayKey, sign
from alken.rounds import intervals
from alken_api.recurrence import schedule_pending
from alken_api.validation import PUBLIC_CONSENT
from test_customer_service import DA, DAY, INPUT, RT, SPEC


class ScheduleReview(unittest.TestCase):
    setUp = test_workspace.Workspace.setUp
    call = test_workspace.Workspace.call
    report = test_workspace.Workspace.report

    def test_replacement_requires_the_reviewed_input_and_equipment_revisions(self):
        path = f"assets/{self.asset}/inputs/{DAY}/{DA}"
        self.assertIsNone(self.call("GET", path)["current"])
        self.call("GET", path, token=self.foreign, expected=404)
        self.call("PUT", path, {**INPUT, "asset_revision": "outdated"}, expected=409)
        self.assertEqual(self.call("GET", "jobs"), [])
        equipment = self.call("GET", f"assets/{self.asset}")["revision"]
        self.call("PUT", path, {**INPUT, "asset_revision": equipment})
        old = self.call("GET", path)["current"]
        self.assertEqual(old["inputs"], INPUT)
        replacement = {**INPUT, "start_energy_mwh": 9}
        self.call("PUT", path, replacement, expected=409)
        self.call("PUT", path, {**replacement, "expected_revision": old["revision"]})
        self.call("PUT", path, {**INPUT, "expected_revision": old["revision"]}, expected=409)
        latest = self.call("GET", path)["current"]
        self.assertEqual(latest["job"], old["job"])
        self.assertEqual(latest["inputs"], replacement)

    def test_public_manual_override_survives_recurrence_and_non_owner_edits(self):
        owner = ReplayKey()
        self.service.signer = owner.ss58_address, lambda msg: bytes.fromhex(sign(owner, msg))
        path = f"assets/{self.asset}/inputs/{DAY}/{DA}"
        self.call("PUT", self.rule, {"inputs": INPUT, "start": DAY})
        previous = self.call("GET", path)["current"]
        self.assertTrue(previous["recurring"])
        entry = {
            **INPUT,
            "visibility": "public",
            "consent": PUBLIC_CONSENT,
            "expected_revision": previous["revision"],
        }
        self.call("PUT", path, entry, expected=403)
        self.service.put_inputs("customer-a", self.asset, DAY, DA, entry, check_revision=True)
        published = self.call("GET", path)["current"]
        self.assertFalse(published["recurring"])
        self.assertEqual(published["visibility"], "public")
        self.call("PUT", path, {**INPUT, "expected_revision": published["revision"]}, expected=403)
        self.call("DELETE", self.rule)
        self.assertEqual(self.call("GET", path)["current"], published)

    def test_contract_fields_are_neither_returned_by_preview_nor_lost_on_replace(self):
        spec = {**SPEC, "market": "gb", "location": "GB"}
        asset = self.call("POST", "assets", spec, expected=201)["id"]
        path = f"assets/{asset}/inputs/{DAY}/{RT}"
        volumes = [1] * len(intervals(DAY, "gb", RT))
        inputs = {
            **INPUT,
            "contracted_mwh": volumes,
            "contract_prices": volumes,
            "balancing_mwh": volumes,
        }
        self.call("PUT", path, inputs)
        old = self.call("GET", path)["current"]
        self.assertTrue(old["has_contract"])
        self.assertEqual(old["inputs"], INPUT)
        partial = {**inputs, "expected_revision": old["revision"]}
        partial.pop("balancing_mwh")
        self.call("PUT", path, partial, expected=409)
        self.assertEqual(self.call("GET", "jobs/" + old["job"])["inputs"], inputs)

    def test_recurrence_requires_matching_dates_and_review_on_pause_and_resume(self):
        weekday = date.fromisoformat(DAY).isoweekday()
        body = {"inputs": INPUT, "start": DAY, "end": DAY}
        self.call("PUT", self.rule, {**body, "weekdays": [weekday % 7 + 1]}, expected=422)
        self.call("PUT", self.rule, {**body, "weekdays": [weekday]})
        rule = self.call("GET", "recurrences")[0]
        self.assertEqual(rule["next_days"], [DAY])
        self.assertEqual(rule["asset_name"], "Battery")
        revision = rule["revision"]
        self.call("PUT", self.rule, {"paused": True, "expected_revision": revision})
        schedule_pending(self.service)
        self.assertEqual(self.call("GET", "jobs"), [])
        paused = self.call("GET", "recurrences")[0]
        self.assertTrue(paused["paused"])
        self.assertEqual(paused["next_days"], [])
        self.call("PUT", self.rule, {"paused": False, "expected_revision": revision}, expected=409)
        self.call("PUT", self.rule, {"paused": False, "expected_revision": paused["revision"]})
        self.assertEqual(len(self.call("GET", "jobs")), 1)
        self.call("DELETE", self.rule + "?revision=" + paused["revision"], expected=409)
        self.call("DELETE", self.rule + "?revision=" + revision)
        self.assertEqual(self.call("GET", "jobs"), [])

    def test_latest_replay_day_needs_prior_history_and_excludes_the_preceding_day(self):
        path = f"assets/{self.asset}/replay-day/{DA}"
        self.call("GET", path, token=self.foreign, expected=404)
        self.now += timedelta(days=5)
        self.report(DAY)
        self.report("2026-12-22")
        self.assertIsNone(self.call("GET", path)["day"])
        self.report("2026-12-21")
        self.assertEqual(self.call("GET", path)["day"], DAY)
