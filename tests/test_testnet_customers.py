import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

from alken.chain.evidence import Pending
from alken.chain.signing import ReplayKey, sign
from alken.rounds import as_day, get
from alken_api import CustomerService
from alken_api.validation import PUBLIC_CONSENT

from deploy.testnet.customers import due, process
from deploy.testnet.trial import campaign


class CustomerWorkers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.rounds = campaign(as_day("2026-12-16"))
        self.r = self.rounds[1]
        self.now = self.r.seed_at - timedelta(days=1)
        key = ReplayKey()
        self.service = CustomerService(
            Path(tmp.name) / "customers.sqlite",
            clock=lambda: self.now,
            signer=(key.ss58_address, lambda msg: bytes.fromhex(sign(key, msg))),
        )

    def tasks(self, role):
        return list(due(self.service, self.rounds, role))

    def enroll(self, public=True):
        spec = {
            "market": "caiso",
            "template": "storage",
            "location": "TH_NP15_GEN-APND",
            "asset": {
                "power_mw": 20,
                "energy_mwh": 40,
                "round_trip_efficiency": "0.86",
                "wear_cost_per_mwh": 4,
            },
        }
        asset = self.service.register_asset("user", spec)["id"]
        inputs = {"state_basis": "expected", "start_energy_mwh": 20}
        if public:
            inputs.update(visibility="public", consent=PUBLIC_CONSENT)
        self.service.put_inputs("user", asset, str(self.r.day), "day-ahead", inputs)
        return asset

    def test_ranking_is_scoped_to_seeded_mechanisms(self):
        self.assertEqual(self.tasks("rank"), [])
        self.now = self.r.seed_at
        work = self.tasks("rank")
        self.assertEqual({get(t["round"]).mechanism for t in work}, {"day-ahead", "real-time"})
        self.assertEqual(len(work), 2)
        self.assertTrue(all(get(t["round"]).seed_at <= self.now for t in work))

    def test_observe_deduplicates_and_respects_public_consent_and_deadlines(self):
        self.enroll(False)
        start = self.now
        self.now = self.r.commit_at
        self.assertEqual(self.tasks("observe"), [])
        self.now = start
        self.enroll()
        self.enroll()
        self.now = self.r.commit_at - timedelta(seconds=1)
        self.assertEqual(self.tasks("observe"), [])
        self.now = self.r.commit_at
        self.assertEqual(
            self.tasks("observe"), [dict(command="observe-public", round=self.r.id, follow=False)]
        )
        self.now = self.r.reveal_at
        self.assertEqual(self.tasks("observe"), [])

    async def test_only_delivered_public_jobs_settle_and_pending_comparisons_retry(self):
        a, b = self.enroll(), self.enroll()
        self.enroll(False)
        unavailable = self.enroll()
        with self.service.store.connection(write=True) as db:
            db.execute(
                "UPDATE jobs SET delivery=? WHERE asset!=?",
                (json.dumps({"status": "delivered"}), unavailable),
            )
        self.now = self.r.checkpoint("storage") - timedelta(seconds=1)
        self.assertFalse(self.tasks("settle"))
        self.now += timedelta(seconds=1)
        self.service.advance()
        work = self.tasks("settle")
        self.assertEqual({t["asset"] for t in work}, {a, b})
        with patch(
            "deploy.testnet.customers.run_connected", AsyncMock(side_effect=[Pending("wait"), {}])
        ) as run:
            with self.assertLogs("deploy.testnet.customers", level="WARNING"):
                await process(self.service, None, work)
            self.assertEqual(run.await_count, 2)
        with self.service.store.connection(write=True) as db:
            for asset, status in ((a, "pending"), (b, "ready")):
                db.execute(
                    "UPDATE jobs SET result=? WHERE asset=?",
                    (json.dumps({"comparison_status": {"hindsight": status}}), asset),
                )
        self.assertEqual(
            self.tasks("settle"),
            [dict(command="settle-public", round=self.r.id, asset=a, solver_seconds=300)],
        )
