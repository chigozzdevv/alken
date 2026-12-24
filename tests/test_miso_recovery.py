import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from alken.markets import Archive, IncompleteSeries, miso
from alken.markets.north_america import Unavailable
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

    def pricing_body(self, ticks):
        def local(t):
            return t.astimezone(miso.ZONE).replace(tzinfo=None).isoformat()

        data = [
            {
                "node": self.hub,
                "timeInterval": {
                    "start": local(t),
                    "end": local(t + miso.STEP),
                    "resolution": "5min",
                },
                "lmp": "35.01",
                "preliminaryFinal": "Preliminary",
            }
            for t in ticks
        ]
        page = {"pageNumber": 1, "totalPages": 1, "totalElements": len(data), "lastPage": True}
        return json.dumps({"page": page, "data": data}).encode()

    def capture(self, index, price="23.54"):
        t = self.ticks[index]
        with patch.object(miso, "download", return_value=self.body([t], price)):
            miso.capture(self.archive, t + miso.STEP)

    def save_day(self):
        self.capture(0)
        rolling = self.body(self.ticks[:-3])
        with patch.object(miso, "download", return_value=rolling):
            miso.backfill(self.archive, self.ticks[-1])
        for index in (-3, -2, -1):
            self.capture(index)
        return rolling

    def test_backfill_requests_only_old_gaps_including_prior_midnight(self):
        self.capture(0)
        midnight = self.ticks[0] - miso.STEP
        body = self.body([midnight, *self.ticks[:6]])
        with patch.object(miso, "download", return_value=body) as fetch:
            miso.backfill(self.archive, self.ticks[1])
            fetch.assert_not_called()
            miso.backfill(self.archive, self.ticks[5])
            miso.backfill(self.archive, self.ticks[5])
            fetch.assert_called_once_with("Rolling")
        with closing(sqlite3.connect(self.archive.path)) as db:
            saved = db.execute("SELECT start,digest FROM miso_rolling ORDER BY start").fetchall()
        self.assertEqual(
            [datetime.fromisoformat(t) for t, _ in saved], [midnight, *self.ticks[1:3]]
        )
        self.assertEqual(len({ref for _, ref in saved}), 1)
        self.assertEqual(self.archive.read(saved[0][1]), body)

    def test_rolling_rejects_conflicting_prices_and_unrelated_hubs(self):
        self.capture(0, "-1")
        for data in (
            self.body(self.ticks[:5]),
            self.body(self.ticks[:5]).replace(b"ILLINOIS.HUB", b"INDIANA.HUB"),
        ):
            with (
                patch.object(miso, "download", return_value=data),
                self.assertRaises(IncompleteSeries),
            ):
                miso.backfill(self.archive, self.ticks[5])

    def test_outage_proves_one_day_with_original_reports_once_each(self):
        rolling = self.save_day()
        with patch.object(miso, "download", side_effect=requests.Timeout):
            report = miso.recover(self.archive, self.day, self.hub, self.now)
        self.assertEqual(report["intervals"], 288)
        self.assertEqual(len(report["sources"]), 5)
        self.assertEqual(
            [
                self.archive.read(s["sha256"])
                for s in report["sources"]
                if s["locator"] == miso.BASE + "Rolling"
            ],
            [rolling],
        )

    def test_archive_uses_proven_day_after_previous_rotates_without_backdating(self):
        self.save_day()
        now = self.now + timedelta(days=1)
        with (
            patch("alken.markets.north_america.rows", side_effect=Unavailable("unavailable")),
            patch("alken.markets.datetime", wraps=datetime) as clock,
            patch.object(miso, "download") as download,
        ):
            clock.now.return_value = now
            report = self.archive.fetch("miso", "real-time", self.day, location=self.hub)
            download.assert_not_called()
            self.assertEqual(report["intervals"], 288)
            self.assertEqual(datetime.fromisoformat(report["observed_at"]), now)
            with self.assertRaises(Unavailable):
                self.archive.fetch("miso", "real-time", self.day, location="INDIANA.HUB")

    def test_cache_never_overwrites_an_existing_revision(self):
        self.save_day()
        original = self.archive._record(
            "miso",
            "real-time",
            self.day,
            self.hub,
            "price",
            [(t, "22") for t in self.ticks],
            [
                {
                    "locator": "https://apim.misoenergy.org/pricing",
                    "sha256": self.archive.put(b"price"),
                }
            ],
        )
        with patch.object(miso, "download") as download:
            report = miso.recover(self.archive, self.day, self.hub, self.now)
        download.assert_not_called()
        self.assertEqual(report["digest"], original["digest"])
        self.assertEqual(report["observed_at"], original["observed_at"])

    def test_tampered_price_or_report_cannot_fill_a_missing_interval(self):
        self.save_day()
        for statement in (
            "UPDATE miso_rolling SET price='-99'",
            "UPDATE content SET body=x'00' WHERE digest IN (SELECT digest FROM miso_rolling)",
        ):
            with closing(sqlite3.connect(self.archive.path)) as db, db:
                db.execute("UPDATE miso_rolling SET price='23.54'")
                db.execute(statement)
            with self.assertRaises(IncompleteSeries):
                miso.recover(self.archive, self.day, self.hub, self.now + timedelta(days=1))

    def test_outage_does_not_allow_an_incomplete_cache(self):
        self.capture(0)
        self.capture(-1)
        with (
            patch.object(miso, "download", side_effect=IncompleteSeries("HTTP 503")),
            self.assertRaisesRegex(IncompleteSeries, "286 intervals"),
        ):
            miso.recover(self.archive, self.day, self.hub, self.now)
        with self.assertRaisesRegex(IncompleteSeries, "286 intervals"):
            miso.recover(self.archive, self.day, self.hub, self.now + timedelta(days=1))

    def test_duplicate_capture_cannot_silently_overwrite_the_price(self):
        self.capture(0)
        with self.assertRaisesRegex(IncompleteSeries, "disagree"):
            self.capture(0, "-4")
        with closing(sqlite3.connect(self.archive.path)) as db:
            self.assertEqual(db.execute("SELECT price FROM miso_current").fetchall(), [("23.54",)])

    def test_rollover_keeps_midnight_even_if_previous_is_malformed_or_stale(self):
        close = self.body(self.ticks[-1:])
        for previous in (b"{}", self.body([self.ticks[0] - 2 * miso.STEP])):
            with self.subTest(previous=previous):
                with (
                    patch.object(miso, "download", side_effect=[previous, close]),
                    self.assertRaisesRegex(IncompleteSeries, "287 intervals"),
                ):
                    miso.recover(self.archive, self.day, self.hub, self.now)
                with closing(sqlite3.connect(self.archive.path)) as db, db:
                    self.assertEqual(
                        db.execute("SELECT count(*) FROM miso_rolling").fetchone()[0], 1
                    )
                    db.execute("DELETE FROM miso_rolling")

    def test_only_midnight_missing_skips_the_full_previous_report(self):
        body = self.body(self.ticks[:-1])
        miso._save(self.archive, self.now, self.hub, "Previous", body, miso.points(body, self.hub))
        with patch.object(miso, "download", return_value=self.body(self.ticks[-1:])) as fetch:
            report = miso.recover(self.archive, self.day, self.hub, self.now)
        fetch.assert_called_once_with("Rolling")
        self.assertEqual(report["intervals"], 288)

    def test_midnight_can_be_recovered_from_next_previous_report(self):
        body = self.body(self.ticks[:-1])
        miso._save(self.archive, self.now, self.hub, "Previous", body, miso.points(body, self.hub))
        now = self.now + timedelta(days=1, hours=1)
        following = self.body([self.ticks[-1], self.ticks[-1] + miso.STEP])
        with patch.object(miso, "download", return_value=following) as fetch:
            report = miso.recover(self.archive, self.day, self.hub, now)
        fetch.assert_called_once_with("Previous")
        self.assertEqual(report["intervals"], 288)
        self.assertEqual(len(report["sources"]), 2)
        self.assertEqual(self.archive.read(report["sources"][-1]["sha256"]), following)

    def test_delayed_rotation_recovers_interior_gap_without_moving_the_close(self):
        self.capture(-1)
        previous = self.body([self.ticks[0] - 2 * miso.STEP])
        rolling = self.body(self.ticks[:-1])
        with patch.object(miso, "download", side_effect=[previous, rolling]):
            report = miso.recover(self.archive, self.day, self.hub, self.now)
        self.assertEqual(report["intervals"], 288)
        self.assertEqual(
            {s["locator"] for s in report["sources"]},
            {miso.BASE + "Current", miso.BASE + "Rolling"},
        )

    def test_post_rotation_wrong_date_does_not_substitute_a_different_midnight(self):
        body = self.body(self.ticks[:-1])
        miso._save(self.archive, self.now, self.hub, "Previous", body, miso.points(body, self.hub))
        with patch.object(
            miso, "download", return_value=self.body([self.ticks[-1] + timedelta(days=1)])
        ):
            with self.assertRaisesRegex(IncompleteSeries, "missing 1 interval"):
                miso.recover(self.archive, self.day, self.hub, self.now + timedelta(days=1))
        self.assertIsNone(self.archive.latest("miso/real-time/ILLINOIS.HUB/price/2026-12-16"))

    def test_missing_close_rejects_timeout_malformed_rows_and_conflicts(self):
        self.capture(0)
        previous = self.body(self.ticks[1:-1])
        for bad in (
            requests.Timeout(),
            b"{}",
            b'{"headers":["INTERVAL","CPNODE","LMP"],"data":[[]]}',
            self.body([self.ticks[0], self.ticks[-1]], "-1"),
        ):
            with (
                patch.object(miso, "download", side_effect=[previous, bad]),
                self.assertRaises(IncompleteSeries),
            ):
                miso.recover(self.archive, self.day, self.hub, self.now)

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

    def test_recent_archive_prefers_one_complete_keyed_edition(self):
        self.capture(0, "-4.22")
        body = self.pricing_body(self.ticks)
        with (
            patch.dict(os.environ, {"MISO_API_PRICING_SUBSCRIPTION_KEY": "test-secret"}),
            patch("alken.markets.datetime", wraps=datetime) as clock,
            patch.object(miso.requests, "get", return_value=Mock(status_code=200, content=body)),
            patch.object(miso, "download") as public,
        ):
            clock.now.return_value = self.now + timedelta(days=1)
            report = self.archive.fetch("miso", "real-time", self.day)
        public.assert_not_called()
        self.assertEqual(report["intervals"], 288)
        self.assertNotIn("test-secret", json.dumps(report))
        self.assertEqual(len(report["sources"]), 1)
        self.assertEqual(self.archive.read(report["sources"][0]["sha256"]), body)
        prices = json.loads(self.archive.read(report["digest"]))
        self.assertEqual({p["price"] for p in prices}, {"35.01"})

    def test_blocked_or_unavailable_pricing_uses_public_day_without_gridstatus(self):
        with (
            patch.dict(os.environ, {"MISO_API_PRICING_SUBSCRIPTION_KEY": "test-secret"}),
            patch("alken.markets.datetime", wraps=datetime) as clock,
            patch.object(miso.requests, "get", return_value=Mock(status_code=403)),
            patch.object(
                miso,
                "download",
                side_effect=[
                    self.body(self.ticks[:-1]),
                    self.body(self.ticks[-1:]),
                ],
            ),
            patch("alken.markets.north_america.rows") as gridstatus,
        ):
            clock.now.return_value = self.now
            report = self.archive.fetch("miso", "real-time", self.day)
        gridstatus.assert_not_called()
        self.assertEqual(report["intervals"], 288)
        self.assertEqual(
            {s["locator"] for s in report["sources"]},
            {miso.BASE + name for name in ("Previous", "Rolling")},
        )

    def test_public_gap_cannot_be_patched_with_partial_keyed_data(self):
        hole = self.ticks[228]
        previous = self.body([t for t in self.ticks[:-1] if t != hole])
        with (
            patch.dict(os.environ, {"MISO_API_PRICING_SUBSCRIPTION_KEY": "test-secret"}),
            patch.object(
                miso.requests,
                "get",
                return_value=Mock(status_code=200, content=self.pricing_body([hole])),
            ),
            patch.object(miso, "download", side_effect=[previous, self.body(self.ticks[-1:])]),
            self.assertRaisesRegex(
                IncompleteSeries, "1 interval, first start 2026-12-17T00:00:00Z"
            ),
        ):
            miso.fetch_recent(self.archive, self.day, self.hub, self.now)
        self.assertIsNone(self.archive.latest(f"miso/real-time/{self.hub}/price/{self.day}"))
        self.capture(228)
        with patch.object(miso, "download") as download:
            report = miso.recover(self.archive, self.day, self.hub, self.now + timedelta(days=1))
        download.assert_not_called()
        self.assertEqual(report["intervals"], 288)
        self.assertEqual(len(report["sources"]), 3)
        self.assertTrue(all(s["locator"].startswith(miso.BASE) for s in report["sources"]))

    def test_pricing_transport_error_redacts_secrets(self):
        with (
            patch.dict(os.environ, {"MISO_API_PRICING_SUBSCRIPTION_KEY": "test-secret"}),
            patch.object(miso.requests, "get", side_effect=requests.Timeout("test-secret")),
            self.assertRaises(IncompleteSeries) as caught,
        ):
            miso.fetch_recent(self.archive, self.day, self.hub, self.now + timedelta(days=1))
        self.assertNotIn("test-secret", str(caught.exception))

    def test_public_reader_requires_complete_unambiguous_json(self):
        body = self.body([self.ticks[0]])
        report = json.loads(body)
        reordered = json.dumps({"data": report["data"], "headers": report["headers"]}, indent=2)
        self.assertEqual(miso.points(body, self.hub), miso.points(reordered, self.hub))
        for malformed in (body[:-1], body + b"x", body[:-1] + b',"data": []}', body[:-2] + b",]}"):
            with self.assertRaises(IncompleteSeries):
                miso.points(malformed, self.hub)
