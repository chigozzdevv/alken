import json
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from alken.markets import Archive, IncompleteSeries, utc_text
from alken.markets.miso import STEP, ZONE, _save

from deploy.testnet.miso_watch import HUB, coverage, observation, retain


class MisoWatch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archive = Archive(Path(tmp.name) / "validator.sqlite")
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.now = datetime(2026, 12, 22, 5, 1, tzinfo=UTC)
        self.end = self.now.replace(minute=0)

    def body(self, end, price="-1.42", hub=HUB):
        local = end.astimezone(ZONE)
        return json.dumps(
            {
                "LMPData": {
                    "RefId": local.strftime("%d-%b-%Y - Interval %H:%M EST"),
                    "FiveMinLMP": {
                        "HourAndMin": local.strftime("%H:%M"),
                        "PricingNode": [{"name": hub, "LMP": price}],
                    },
                }
            }
        ).encode()

    def test_midnight_is_prior_day_and_never_creates_settlement_evidence(self):
        body = self.body(self.end)
        for _ in range(2):
            self.assertEqual(retain(self.db, body, self.now), self.end - STEP)
        self.assertEqual(self.db.execute("SELECT count(*) FROM snapshots").fetchone()[0], 1)
        day = (self.end - STEP).astimezone(ZONE).date()
        stats = coverage(self.db, self.archive, day, self.now + 2 * STEP)
        self.assertEqual(stats["due"], 288)
        self.assertEqual(stats["display_only"], [utc_text(self.end - STEP)])
        self.assertEqual(len(stats["public_missing"]), 288)
        self.assertFalse(stats["complete_report"])
        self.assertIsNone(self.archive.latest(f"miso/real-time/{HUB}/price/{day}"))

    def test_disagreement_is_visible_and_never_overwrites_an_interval(self):
        start = self.end - STEP
        _save(self.archive, self.now, HUB, "Current", b"report", {start: "-1.42"})
        day = start.astimezone(ZONE).date()
        retain(self.db, self.body(self.end), self.now)
        self.assertEqual(coverage(self.db, self.archive, day, self.now + 2 * STEP)["matching"], 1)
        retain(self.db, self.body(self.end, "2"), self.now)
        stats = coverage(self.db, self.archive, day, self.now + 2 * STEP)
        self.assertEqual(stats["conflicts"], [utc_text(start)])
        self.assertEqual(stats["matching"], 0)
        self.assertEqual(stats["display_only"], [])

    def test_invalid_timestamp_price_location_and_duplicate_hub(self):
        table = json.loads(self.body(self.end))["LMPData"]
        table["FiveMinLMP"]["PricingNode"] *= 2
        for body in (
            b"{}",
            self.body(self.end + STEP),
            self.body(self.end - timedelta(minutes=15)),
            self.body(self.end, "NaN"),
            self.body(self.end, hub="INDIANA.HUB"),
            self.body(self.end).replace(b'"00:00"', b'"23:55"'),
            json.dumps({"LMPData": table}),
        ):
            with self.assertRaises(IncompleteSeries):
                observation(body, self.now)
