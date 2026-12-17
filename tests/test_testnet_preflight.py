import asyncio
import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from alken.markets import Archive
from alken.rounds import intervals

from deploy.testnet import preflight

DAY = date(2026, 11, 1)
NOW = datetime(2026, 12, 17, 14, 30, tzinfo=UTC)


def report(archive, market, product, day, *, location, kind="price"):
    data = [(t, 1) for t in intervals(day, market, product)]
    sources = [{"locator": "test", "sha256": archive.put(b"report")}]
    return archive._record(market, product, day, location, kind, data, sources)


def generation(archive, day):
    for product in ("day-ahead", "real-time"):
        for kind in ("solar", "wind"):
            report(archive, "caiso", product, day, location="caiso", kind=kind)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(preflight, "datetime")).now.return_value = NOW
        self.client = self.enterContext(patch.object(preflight.bt, "Client"))
        self.rpc = self.client.return_value.__aenter__.return_value
        self.rpc._substrate.block_hash.return_value = preflight.TESTNET_GENESIS
        self.rpc.finalized_block.return_value = preflight.REGISTRATION + 1
        self.rpc.timestamp.return_value = NOW - timedelta(seconds=24)
        self.rpc.subnets.metagraph.return_value = SimpleNamespace(
            netuid=preflight.NETUID, network_registered_at=preflight.REGISTRATION
        )
        self.download = self.enterContext(patch.object(preflight.miso, "download"))
        self.download.return_value = json.dumps(
            {
                "headers": ["INTERVAL", "CPNODE", "LMP"],
                "data": [["2026-12-17T09:25:00", "ILLINOIS.HUB", "12"]],
            }
        ).encode()
        self.enterContext(patch.object(Archive, "fetch", report))
        self.enterContext(patch.object(Archive, "fetch_generation", generation))

    def run_cli(self, expected):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(preflight.main(["--day", str(DAY)]), expected)
        result = json.loads(out.getvalue())
        self.assertEqual(result["passed"], expected == 0)
        return result["checks"]

    def test_all_products_use_the_local_interval_grid(self):
        checks = self.run_cli(0)
        self.client.assert_called_once_with(
            preflight.TESTNET, fallback_endpoints=[preflight.TESTNET_ALIAS], archive_endpoints=[]
        )
        self.download.assert_called_once_with("Current")
        self.assertEqual(
            set(checks),
            {"testnet", "miso/current", "caiso/generation"}
            | {f"{m}/day-ahead" for m in ("ieso", "caiso", "miso")}
            | {f"{m}/real-time" for m in ("ieso", "caiso", "miso", "nem", "wem", "gb")},
        )
        self.assertEqual(checks["caiso/real-time"]["intervals"], 300)
        plants = checks["caiso/generation"]
        self.assertEqual(len(plants), 4)
        self.assertEqual(plants["day-ahead/solar"]["intervals"], 25)
        self.assertEqual(plants["real-time/wind"]["intervals"], 300)

    def test_failures_are_independent_and_redacted(self):
        def incomplete(archive, market, *args, **kwargs):
            if market == "miso":
                raise OSError("secret in operator URL")
            data = report(archive, market, *args, **kwargs)
            if market == "gb":
                data["intervals"] -= 1
            return data

        self.rpc._substrate.block_hash.return_value = "wrong genesis"
        self.download.return_value = self.download.return_value.replace(b"09:25", b"08:25")
        with patch.object(Archive, "fetch", incomplete), patch.object(Archive, "fetch_generation"):
            checks = self.run_cli(1)
        for name in (
            "testnet",
            "miso/current",
            "caiso/generation",
            "miso/real-time",
            "gb/real-time",
        ):
            self.assertIn("error", checks[name])
        self.assertNotIn("secret", json.dumps(checks))
        self.assertEqual(checks["wem/real-time"]["intervals"], 288)

    def test_reject_stale_head_and_recycled_subnet(self):
        self.rpc.timestamp.return_value = NOW - timedelta(minutes=6)
        with self.assertRaisesRegex(preflight.FailedCheck, "head"):
            asyncio.run(preflight.network())
        self.rpc.timestamp.return_value = NOW
        self.rpc.subnets.metagraph.return_value.network_registered_at += 1
        with self.assertRaisesRegex(preflight.FailedCheck, "registration"):
            asyncio.run(preflight.network())

    def test_requires_a_completed_day_and_ignores_pricing_credentials(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            preflight.main(["--day", str(NOW.date())])
        self.client.assert_not_called()
        name = "MISO_API_PRICING_SUBSCRIPTION_KEY"

        def public(day):
            self.assertNotIn(name, os.environ)
            return {"day": str(day), "passed": True, "checks": {}}

        with patch.dict(os.environ, {name: "unused"}), patch.object(preflight, "inspect", public):
            self.run_cli(0)
            self.assertEqual(os.environ[name], "unused")
