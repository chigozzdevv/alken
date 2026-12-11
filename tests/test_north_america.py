"""Contract checks against the columns and timestamp semantics of gridstatus 0.37."""

import os
import unittest
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo

import pandas as pd
from alken.markets import north_america as na
from alken.markets._gridstatus_archive import _locator, _report_locator
from alken.rounds import MARKETS, intervals


class OperatorDays(unittest.TestCase):
    def test_price_products_and_operator_locations(self):
        day = date(2026, 11, 1)
        routes = {
            "ercot": ("Ercot", "get_spp", "get_spp"),
            "caiso": ("CAISO", "get_lmp", "get_lmp"),
            "pjm": ("PJM", "get_lmp", "get_lmp"),
            "miso": ("MISO", "get_lmp_day_ahead_hourly", "get_lmp_real_time_5_min_final"),
            "spp": ("SPP", "get_lmp_day_ahead_hourly", "get_lmp_real_time_5_min_by_location"),
            "nyiso": ("NYISO", "_download_nyiso_archive", "_download_nyiso_archive"),
            "iso-ne": ("ISONE", "get_lmp", "get_lmp"),
            "ieso": (
                "IESO",
                "get_lmp_day_ahead_hourly_ontario_zonal",
                "get_lmp_real_time_5_min_ontario_zonal",
            ),
        }
        for market, (name, da, rt) in routes.items():
            for product, method in (("day-ahead", da), ("real-time", rt)):
                with self.subTest(market=market, product=product):
                    starts = intervals(day, market, product)
                    step = starts[1] - starts[0]
                    location = MARKETS[market].locations[0]
                    loc_col = {
                        "nyiso": "Name",
                        "pjm": "Location Name",
                        "iso-ne": "Location Id",
                    }.get(market, "Location")
                    price_col = {"nyiso": "LBMP ($/MWHr)", "ercot": "SPP"}.get(market, "LMP")
                    frame = pd.DataFrame(
                        {
                            "Interval Start": starts,
                            "Interval End": [t + step for t in starts],
                            loc_col: {"ieso": "ONZP", "iso-ne": 4000}.get(market, location),
                            price_col: ["-9.17"] * len(starts),
                        }
                    )
                    frame = pd.concat(
                        [
                            frame,
                            frame.iloc[:1].assign(
                                **{
                                    loc_col: "4999" if market == "iso-ne" else "OTHER",
                                    price_col: "1000000",
                                }
                            ),
                        ]
                    )
                    with (
                        patch.dict(
                            os.environ,
                            {
                                "ERCOT_PUBLIC_API_SUBSCRIPTION_KEY": "",
                                "PJM_API_KEY": "test-only",
                                "MISO_API_PRICING_SUBSCRIPTION_KEY": "",
                            },
                        ),
                        patch.object(na.gridstatus, name) as cls,
                    ):
                        getattr(cls.return_value, method).return_value = frame
                        if market == "pjm":  # The credentialed reader runs in a child process.
                            got = na._read(market, product, day, "price", location, starts)
                        else:
                            got = na.rows(market, product, day, location=location)
                        self.assertEqual(got, [(t, Decimal("-9.17")) for t in starts])
                        kwargs = getattr(cls.return_value, method).call_args.kwargs
                        if market in {"caiso", "pjm", "ieso"} and product == "real-time":
                            self.assertEqual(kwargs["end"] - starts[0], len(starts) * step)
                        if market == "pjm":
                            self.assertEqual(kwargs["locations"], [51217])

    def test_new_england_all_load_zones_resolved_by_operator_id(self):
        day = date(2026, 1, 8)
        starts = intervals(day, "iso-ne", "day-ahead")
        data = [
            {
                "Interval Start": t,
                "Interval End": t + timedelta(hours=1),
                "Location Id": str(node),
                "LMP": node - 4000,
            }
            for node in range(4000, 4009)
            for t in starts
        ]
        with patch.object(na.gridstatus, "ISONE") as cls:
            cls.return_value.get_lmp.return_value = pd.DataFrame(data)
            self.assertEqual(set(MARKETS["iso-ne"].locations), set(na.ISONE_IDS))
            for location, node in na.ISONE_IDS.items():
                self.assertEqual(
                    na.rows("iso-ne", "day-ahead", day, location=location),
                    [(t, node - 4000) for t in starts],
                )

    def test_new_york_interval_ending_midnight_may_be_in_next_file(self):
        d = date(2026, 11, 2)
        starts = intervals(d, "nyiso", "real-time")
        dt = timedelta(minutes=5)
        frame = pd.DataFrame(
            {
                "Interval Start": starts,
                "Interval End": [t + dt for t in starts],
                "Name": "WEST",
                "LBMP ($/MWHr)": "5",
            }
        )
        with patch.object(na.gridstatus, "NYISO") as cls:
            cls.return_value._download_nyiso_archive.side_effect = [
                frame.iloc[:-1],
                frame.iloc[-1:],
            ]
            self.assertEqual(len(na.rows("nyiso", "real-time", d, location="WEST")), 288)

    def test_missing_duplicate_wrong_duration_and_nan_are_unavailable(self):
        ticks = intervals(date(2026, 3, 8), "caiso", "day-ahead")
        dt = timedelta(hours=1)
        frame = pd.DataFrame(
            {"Interval Start": ticks, "Interval End": [t + dt for t in ticks], "LMP": 1}
        )
        for bad in (
            frame.iloc[1:],
            pd.concat([frame, frame.iloc[:1]]),
            frame.assign(LMP="NaN"),
            frame.assign(**{"Interval End": frame["Interval Start"]}),
        ):
            with self.assertRaises(na.Unavailable):
                na._checked(bad, ticks, dt, "LMP")

    def test_caiso_solar_both_clock_transitions_and_signed_meter(self):
        tz = ZoneInfo("America/Los_Angeles")
        for d in (date(2026, 3, 8), date(2026, 11, 1)):
            starts = intervals(d, "caiso", "real-time")
            report = ["Time,Solar,Wind"] + [
                f"{t.astimezone(tz):%H:%M},{i % 3 - 1},2" for i, t in enumerate(starts)
            ]
            response = Mock(content=("\n".join(report) + "\n00:00,0,0").encode())
            with patch.object(na.requests, "get", return_value=response):
                got = na.rows("caiso", "day-ahead", d, "solar")
            self.assertEqual(len(got), len(starts) // 12)
            self.assertTrue(all(abs(v - Decimal(1) / 3) < Decimal("1e-27") for t, v in got))
            response.content = "\n".join(report[:3] + report[4:]).encode()
            with (
                patch.object(na.requests, "get", return_value=response),
                self.assertRaises(na.Unavailable),
            ):
                na.rows("caiso", "day-ahead", d, "solar")

    def test_ercot_generation_lag_revisions_and_repeated_hour(self):
        d = date(2026, 11, 1)
        tz = ZoneInfo("America/Chicago")
        starts = intervals(d, "ercot", "real-time")
        five = timedelta(minutes=5)
        records = []
        for t in starts:
            for i in range(3):
                ending = (t + (i + 1) * five).astimezone(tz)
                for j in (0, 1):
                    records.append(
                        {
                            "IntervalEnding": ending.replace(tzinfo=None),
                            "DSTFlag": bool(ending.fold),
                            "GenSystemWide": i + j,
                            "PostedDatetime": f"2026-11-02 04:0{j}:00",
                        }
                    )
        with patch.object(na, "_ercot_api") as cls:
            cls.return_value.hit_ercot_api.return_value = pd.DataFrame(records)
            got = na.rows("ercot", "real-time", d, "wind")
            self.assertEqual(got, [(t, 2) for t in starts])
            cls.return_value.hit_ercot_api.return_value = pd.DataFrame(records[2:])
            with self.assertRaises(na.Unavailable):
                na.rows("ercot", "real-time", d, "wind")

    def test_access_failures_report_missing_settings_or_status_without_secrets(self):
        d = date(2026, 12, 9)
        with patch.dict(os.environ, {"PJM_API_KEY": "", "ERCOT_API_USERNAME": ""}):
            with self.assertRaisesRegex(na.Unavailable, "requires PJM_API_KEY"):
                na.rows("pjm", "real-time", d)
            with self.assertRaisesRegex(na.Unavailable, "requires ERCOT_API_USERNAME"):
                na.rows("ercot", "real-time", d, "wind")

        url = "https://example.com/secret"
        errors = (
            (na.requests.HTTPError(url, response=Mock(status_code=403)), "operator HTTP 403"),
            (HTTPError(url, 429, "rate limited", None, None), "operator HTTP 429"),
            (URLError(TimeoutError(url)), "TimeoutError"),
        )
        for error, expected in errors:
            with (
                self.subTest(error=error),
                patch.object(na, "_price", side_effect=error),
                self.assertRaisesRegex(na.Unavailable, expected) as raised,
            ):
                na.rows("nyiso", "real-time", d)
            self.assertNotIn(url, str(raised.exception))

    def test_source_locators_keep_public_filters_and_strip_credentials(self):
        self.assertEqual(
            _locator("https://api.pjm.com/prices?subscription-key=fake&pnode_id=51217"),
            "https://api.pjm.com/prices?pnode_id=51217",
        )
        url = "https://api.ercot.com/api/public-reports/archive/np4-190-cd/download"
        self.assertEqual(
            _report_locator("POST", url, "application/zip", b'{"docIds":["123",456]}'),
            f"POST {url} docIds=123,456",
        )
        self.assertIsNone(
            _report_locator("POST", url, "application/zip", b'{"password":"redacted"}')
        )
        self.assertIsNone(_report_locator("GET", "https://iso-ne.com/login-page", "text/html"))
        for url in ("https://ercot.com.evil.example/a", "https://api.ercot.com/oauth/token"):
            self.assertIsNone(_locator(url))
