import json
import unittest
from datetime import timedelta
from decimal import Decimal

import test_workspace
from alken.chain.signing import ReplayKey, sign
from alken.rounds import for_market
from alken_api import APIError
from alken_api.validation import PUBLIC_CONSENT, asset_spec, operating_job
from test_customer_service import DA, DAY, INPUT, SPEC

LOAD = {
    **SPEC,
    "template": "consumer",
    "asset": {
        "profile": "data-center",
        "min_mw": 0,
        "max_mw": 1,
        "min_energy_mwh": 24,
        "ramp_mw_per_hour": "0.1",
        "value_per_mwh": 0,
    },
}


class EquipmentLimits(unittest.TestCase):
    def test_fixed_daily_energy_requires_a_private_load_and_a_feasible_day(self):
        inputs = {"state_basis": "expected", "start_load_mw": 1, "target_energy_mwh": 24}
        spec = asset_spec(LOAD)
        operating_job(spec, DAY, DA, inputs, "test")
        for day, overrides in [
            ("2026-03-08", {}),
            (DAY, {"target_energy_mwh": 23}),
            (DAY, {"visibility": "public", "consent": PUBLIC_CONSENT}),
        ]:
            with self.subTest(day=day, overrides=overrides), self.assertRaises(ValueError):
                operating_job(spec, day, DA, inputs | overrides, "test")
        with self.assertRaisesRegex(ValueError, "private flexible load"):
            operating_job(SPEC, DAY, DA, INPUT | {"target_energy_mwh": 24}, "test")

    def test_registration_rejects_impossible_daily_load(self):
        for change in ({"min_energy_mwh": 26}, {"min_mw": 0.0001, "max_mw": 0.0009}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "load|Load"):
                asset_spec({**LOAD, "asset": LOAD["asset"] | change})

    def test_feasible_load_uses_actual_day_length_and_starting_ramp(self):
        spec = asset_spec(LOAD)
        for access in ({}, {"visibility": "public", "consent": PUBLIC_CONSENT}):
            with self.subTest(access=access):
                inputs = {"state_basis": "expected", "start_load_mw": 1, **access}
                operating_job(spec, DAY, DA, inputs, "test")
                with self.assertRaisesRegex(ValueError, "23-hour"):
                    operating_job(spec, "2026-03-08", DA, inputs, "test")
                with self.assertRaisesRegex(ValueError, "ramp limit"):
                    operating_job(spec, DAY, DA, inputs | {"start_load_mw": 0}, "test")

    def test_unreachable_first_interval_reports_the_power_step(self):
        values = LOAD["asset"] | {"min_energy_mwh": 0, "ramp_mw_per_hour": 0}
        spec = asset_spec(LOAD | {"asset": values})
        inputs = {"state_basis": "measured", "start_load_mw": "0.0005"}
        with self.assertRaisesRegex(ValueError, "0.001 MW steps"):
            operating_job(spec, DAY, DA, inputs, "test")


class AssetManagement(unittest.TestCase):
    call = test_workspace.Workspace.call
    setUp = test_workspace.Workspace.setUp

    @property
    def path_asset(self):
        return "assets/" + self.asset

    def test_daily_target_survives_recurrence_preview_and_replay(self):
        spec = LOAD | {"asset": LOAD["asset"] | {"min_energy_mwh": 10, "value_per_mwh": 1000}}
        asset = self.call("POST", "assets", spec, expected=201)["id"]
        inputs = {"state_basis": "expected", "start_load_mw": "0.5", "target_energy_mwh": "12"}
        self.call("PUT", f"assets/{asset}/recurrences/{DA}", {"start": DAY, "inputs": inputs})
        preview = self.call("GET", f"assets/{asset}/inputs/{DAY}/{DA}")["current"]
        self.assertTrue(preview["recurring"])
        self.assertEqual(preview["inputs"], inputs)
        self.assertEqual(self.call("GET", "jobs/" + preview["job"])["inputs"], inputs)
        self.now += timedelta(days=5)
        for day in ("2026-12-21", DAY):
            test_workspace.Workspace.report(self, day)
        replay = {"spec": spec, "inputs": inputs, "day": DAY, "mechanism": DA}
        result = self.call("POST", "replay/assets", replay)
        for key in ("plan", "comparison_plan"):
            self.assertEqual(sum(map(Decimal, result[key]["load_mw"])), 12)
        replay["usual"] = {"load_mw": ["0.600"] * 24}
        self.call("POST", "replay/assets", replay, expected=422)
        replay["usual"] = {"load_mw": ["0.500"] * 24}
        self.assertEqual(
            self.call("POST", "replay/assets", replay)["comparison_source"], "customer"
        )

    def test_update_keeps_id_and_frozen_requests_and_detects_stale_changes(self):
        path = self.path_asset
        original = self.call("GET", path)
        self.assertEqual(self.call("GET", "assets")[0]["revision"], original["revision"])
        self.assertFalse(original["context_locked"])
        job = self.call("PUT", f"{path}/inputs/{DAY}/{DA}", INPUT)
        self.now = for_market(DAY, SPEC["market"], DA).commit_at
        modified = {**SPEC, "name": "North", "asset": SPEC["asset"] | {"power_mw": 12}}
        payload = {"revision": original["revision"], "spec": modified}
        self.call("PUT", path, payload, self.foreign, 404)
        updated = self.call("PUT", path, payload)
        self.assertEqual(updated["id"], original["id"])
        self.assertTrue(updated["context_locked"])
        self.assertEqual(updated["name"], "North")
        self.assertEqual(self.call("GET", "billing/usage")["registered_mw"], "12")
        self.call("PUT", path, payload, expected=409)
        self.call("DELETE", path + "?revision=" + original["revision"], expected=409)
        payload = {
            "revision": updated["revision"],
            "spec": SPEC | {"market": "gb", "location": "GB"},
        }
        self.call("PUT", path, payload, expected=409)
        with self.service.store.connection() as db:
            row = db.execute("SELECT scenario FROM jobs WHERE id=?", (job["job"],)).fetchone()
        self.assertEqual(json.loads(row["scenario"])["asset"]["power_mw"], 20)

    def test_resume_preserves_history_without_restarting_cancelled_jobs(self):
        self.call("PUT", self.rule, {"start": DAY, "inputs": INPUT})
        self.now = for_market(DAY, SPEC["market"], DA).commit_at
        first = self.call("GET", self.path_asset)["revision"]
        self.call("DELETE", self.path_asset + "?revision=" + first)
        stopped = self.call("GET", self.path_asset)
        self.assertEqual(stopped["status"], "stopped")
        endpoint = self.path_asset + "/resume"
        body = {"revision": stopped["revision"]}
        self.call("POST", endpoint, {"revision": first}, expected=409)
        self.call("POST", endpoint, body, self.foreign, 404)
        active = self.call("POST", endpoint, body)
        self.assertEqual(active["status"], "active")
        self.assertEqual([job["day"] for job in self.call("GET", "jobs")], [DAY])
        self.assertEqual(self.call("GET", "recurrences"), [])
        self.assertEqual(self.call("GET", "billing/usage")["active_assets"], 1)

    def test_active_rule_must_remain_feasible(self):
        self.call("PUT", self.rule, {"start": DAY, "inputs": INPUT})
        current = self.call("GET", self.path_asset)
        spec = {**SPEC, "asset": SPEC["asset"] | {"energy_mwh": 10}}
        body = {"revision": current["revision"], "spec": spec}
        self.call("PUT", self.path_asset, body, expected=409)
        self.assertEqual(self.call("GET", self.path_asset), current)
        self.assertEqual(len(self.call("GET", "recurrences")), 1)

    def test_editors_cannot_change_equipment_pending_publication(self):
        owner = ReplayKey()
        self.service.signer = owner.ss58_address, lambda msg: bytes.fromhex(sign(owner, msg))
        self.service.put_inputs(
            "customer-a",
            self.asset,
            DAY,
            DA,
            {**INPUT, "visibility": "public", "consent": PUBLIC_CONSENT},
        )
        current = self.call("GET", self.path_asset)
        self.assertTrue(current["pending_publication"])
        payload = {"revision": current["revision"], "spec": SPEC | {"name": "New"}}
        with self.assertRaises(APIError) as edit:
            self.service.update_asset("customer-a", self.asset, payload, can_publish=False)
        with self.assertRaises(APIError) as stop:
            self.service.stop_asset("customer-a", self.asset, can_publish=False)
        self.assertEqual((edit.exception.status, stop.exception.status), (403, 403))
        self.assertEqual(self.call("GET", self.path_asset), current)
