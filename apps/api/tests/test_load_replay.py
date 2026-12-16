"""Private load trials must preserve energy and keep realized prices out of planning."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from alken.chain.signing import ReplayKey
from alken.markets import Archive, normalized
from alken.rounds import intervals
from alken_api import APIError, CustomerService
from alken_api.http import application, preview_application
from alken_api.replay import LoadReplay

DAY = "2026-12-11"
HUB = "ILLINOIS.HUB"
LOAD = dict(day=DAY, location=HUB, usual_kw=[1000], min_kw=500, max_kw=1500, step_kw=100)


class LoadTrial(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = Archive(self.root / "prices.sqlite")
        self.trial = LoadReplay(self.archive)
        self.enterContext(patch("alken_api.replay.yesterday", return_value=DAY))
        self.save("day-ahead", [-20, 60] * 12)
        self.actual = [-20] * 144 + [60] * 144
        self.save("real-time", self.actual)

    def save(self, mechanism, prices, *, incomplete=False):
        clock = intervals(DAY, "miso", mechanism)
        # A deliberately small tariff change across the day makes either sign testable.
        rows = normalized("miso", mechanism, DAY, HUB, "price", zip(clock, prices, strict=True))
        digest = self.archive.put(json.dumps(rows[:-1] if incomplete else rows).encode())
        with closing(sqlite3.connect(self.archive.path)) as db, db:
            db.execute(
                "INSERT INTO observations(series,observed,digest,sources) VALUES (?,?,?,?)",
                (f"miso/{mechanism}/{HUB}/price/{DAY}", "2026-12-12T12:00:00Z", digest, "[]"),
            )
        return digest

    def test_plans_from_day_ahead_only_and_prices_exact_loads(self):
        self.save("day-ahead", [-20] * 12 + [60] * 12)
        run = self.trial.run(LOAD)
        plan = run["planned_kw"]
        self.assertEqual(len(plan), 288)
        self.assertEqual(sum(plan), 288000)
        self.assertEqual((plan[0], plan[-1]), (1000, 1000))
        self.assertTrue(all(500 <= kw <= 1500 for kw in plan))
        self.assertTrue(all(abs(a - b) <= 100 for a, b in zip(plan, plan[1:])))
        self.assertGreater(Decimal(run["savings_usd"]), 0)
        self.assertEqual(run["usual_cost_usd"], "480.00")
        total = sum(k * p for k, p in zip(plan, self.actual, strict=True))
        self.assertEqual(run["planned_cost_usd"], format(Decimal(total) / 12000, ".2f"))
        revision = self.save("real-time", list(reversed(self.actual)))
        amended = self.trial.run(LOAD)
        self.assertEqual(amended["price_digests"]["real_time"], revision)
        self.assertEqual(amended["planned_kw"], plan)
        self.assertLess(Decimal(amended["savings_usd"]), 0)

    def test_unchangeable_load_and_profiles(self):
        fixed = self.trial.run(dict(LOAD, step_kw=0))
        self.assertEqual(fixed["planned_kw"], [1000] * 288)
        self.assertEqual(fixed["savings_usd"], "0.00")
        self.save("day-ahead", [-15] * 24)
        hourly = [950, 1000] * 12
        expanded = [kw for kw in hourly for _ in range(12)]
        self.assertEqual(self.trial.run(dict(LOAD, usual_kw=hourly))["usual_kw"], expanded)
        expanded[25] += 1
        run = self.trial.run(dict(LOAD, usual_kw=expanded))
        self.assertEqual(run["usual_kw"], expanded)
        self.assertEqual(run["planned_kw"], expanded)

    def test_invalid_input_and_stale_dates(self):
        for override in (
            {"usual_kw": [1000] * 287},
            {"usual_kw": [900, 1200] * 12},
            {"usual_kw": [False]},
            {"max_kw": 990},
            {"step_kw": -1},
            {"usual_kw": [500.9]},
            {"location": "UNKNOWN"},
            {"visibility": "public"},
            {"prices": [1] * 288},
        ):
            with self.subTest(override=list(override)), self.assertRaises(ValueError):
                self.trial.run(dict(LOAD, **override))
        with self.assertRaises(APIError) as caught:
            self.trial.run(dict(LOAD, day="2026-12-10"))
        self.assertEqual(caught.exception.status, 409)

    def test_missing_or_incomplete_day_never_uses_substitutes(self):
        with self.assertRaisesRegex(APIError, "day-ahead"):
            self.trial.run(dict(LOAD, location="INDIANA.HUB"))
        self.save("real-time", self.actual, incomplete=True)
        with self.assertRaisesRegex(APIError, "real-time"):
            self.trial.run(LOAD)

    def request(self, app, path="/v1/replay", body=None, **headers):
        data = json.dumps(body).encode() if body is not None else b""
        env = {
            "PATH_INFO": path,
            "REQUEST_METHOD": "POST" if data else "GET",
            "SERVER_PORT": "8796",
            "HTTP_HOST": "127.0.0.1:8796",
            "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": str(len(data)),
            "wsgi.input": io.BytesIO(data),
            **headers,
        }
        response = []
        raw = b"".join(app(env, lambda status, h: response.extend([int(status[:3]), dict(h)])))
        if response[0] == 200:
            self.assertEqual(response[1]["Cache-Control"], "no-store")
        return response[0], raw

    def test_local_app_has_no_live_routes_or_cross_origin_access(self):
        app = preview_application(self.archive)
        self.assertIn(b"Run replay", self.request(app, "/")[1])
        self.assertIn(b"<title>Alken</title>", self.request(app, "/alken.svg")[1])
        self.assertEqual(json.loads(self.request(app)[1])["day"], DAY)
        self.assertEqual(self.request(app, body=LOAD)[0], 200)
        self.assertEqual(self.request(app, "/.env")[0], 404)
        self.assertEqual(self.request(app, "/v1/assets", LOAD)[0], 404)
        self.assertEqual(self.request(app, HTTP_HOST="untrusted.test")[0], 403)
        self.assertEqual(self.request(app, body=LOAD, HTTP_ORIGIN="https://other.test")[0], 403)

    def test_live_api_requires_customer_key_and_creates_no_job(self):
        service = CustomerService(self.root / "service.sqlite")
        app = application(service, replay=self.trial)
        customer = service.issue_key("customer", "private")
        planner = service.issue_key("planner", ReplayKey().ss58_address)
        self.assertEqual(self.request(app, body=LOAD)[0], 401)
        self.assertEqual(self.request(app, body=LOAD, HTTP_X_API_KEY=planner)[0], 404)
        status, raw = self.request(app, body=LOAD, HTTP_X_API_KEY=customer)
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(raw)["planned_kw"]), 288)
        self.assertNotIn(b'"prices"', raw)
        with service.store.connection() as db:
            for table in ("jobs", "assets"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
