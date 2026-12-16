import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from alken.markets import Archive, IncompleteSeries, miso
from alken.rounds import intervals


class MisoRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archive = Archive(Path(tmp.name) / "prices.sqlite")
        self.day = date(2026, 12, 16)
        self.ticks = intervals(self.day, "miso", "real-time")
        self.hub = "ILLINOIS.HUB"
        self.now = self.ticks[-1] + timedelta(minutes=20)

    def body(self, times, price="23.54"):
        return json.dumps(
            {
                "headers": ["INTERVAL", "CPNODE", "LMP"],
                "data": [
                    [
                        (t + miso.STEP).astimezone(miso.ZONE).replace(tzinfo=None).isoformat(),
                        self.hub,
                        price,
                    ]
                    for t in times
                ],
            }
        ).encode()

    def capture(self, index, price="23.54"):
        t = self.ticks[index]
        with patch.object(miso, "download", return_value=self.body([t], price)):
            miso.capture(self.archive, t + miso.STEP)

    def test_recover_only_with_full_source_evidence(self):
        previous = self.body(self.ticks[1:-1])
        self.capture(0)
        with patch.object(miso, "download", side_effect=[previous, self.body([self.ticks[-1]])]):
            report = miso.recover(self.archive, self.day, self.hub, self.now)
        self.assertEqual(report["intervals"], 288)
        self.assertEqual(len(report["sources"]), 3)
        for source in report["sources"]:
            self.assertTrue(self.archive.read(source["sha256"]))

    def test_mixed_or_incomplete_reports_never_enter_archive(self):
        self.capture(0)
        self.capture(-1)
        self.capture(2, "-9.5")
        for partial in (
            self.body(self.ticks[1:-1]),
            self.body(self.ticks[3:-1]),
            self.body([self.ticks[-1]]),
        ):
            with (
                patch.object(miso, "download", return_value=partial),
                self.assertRaises(IncompleteSeries),
            ):
                miso.recover(self.archive, self.day, self.hub, self.now)
        self.assertIsNone(self.archive.latest("miso/real-time/ILLINOIS.HUB/price/2026-12-16"))

    def test_reject_duplicates_and_future_intervals(self):
        with self.assertRaises(IncompleteSeries):
            miso.points(self.body([self.ticks[0]] * 2), self.hub)
        with (
            patch.object(miso, "download", return_value=self.body([self.ticks[-1]])),
            self.assertRaises(IncompleteSeries),
        ):
            miso.capture(self.archive, self.ticks[0])
