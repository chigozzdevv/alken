import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from alken.markets import Archive, normalized
from alken.protocol import canonical
from alken.rounds import for_market, intervals
from alken_api import CustomerService, accounts, reset_mail
from alken_api.http import _client_address, application
from alken_api.recurrence import schedule_pending
from alken_api.replay import LoadReplay
from ranking_helpers import qualified
from test_customer_service import DA, DAY, INPUT, SPEC

FACTORY = {
    "profile": "factory",
    "min_mw": 1,
    "max_mw": 10,
    "min_energy_mwh": 100,
    "ramp_mw_per_hour": 3,
    "value_per_mwh": 0,
}


def invite_member(test, email, role="viewer", owner=None):
    invitation = test.call(
        "POST", "team/invitations", {"email": email, "role": role}, token=owner, expected=201
    )
    test.assertNotIn("token", invitation)
    sent = []
    reset_mail.send_invitation(
        test.service, lambda to, token, *, kind: sent.append((to, token, kind))
    )
    test.assertEqual(len(sent), 1)
    to, token, kind = sent[0]
    test.assertEqual((to, kind), (email.casefold(), "invite"))
    return {**invitation, "token": token}


class Workspace(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.now = for_market(DAY, "caiso", DA).seed_at - timedelta(hours=2)
        self.service = CustomerService(self.path / "registry.sqlite", clock=lambda: self.now)
        self.archive = Archive(self.path / "market.sqlite")
        self.app = application(self.service, replay=LoadReplay(self.archive), reset_enabled=True)
        self.key = self.service.issue_key("customer", "customer-a")
        self.foreign = self.service.issue_key("customer", "customer-b")
        self.asset = self.call("POST", "assets", {**SPEC, "name": "Battery"}, expected=201)["id"]
        self.rule = f"assets/{self.asset}/recurrences/{DA}"

    def call(self, method, path, data=None, token=None, expected=200):
        raw = json.dumps(data).encode() if data is not None else b""
        url = urlsplit(path)
        env = {
            "PATH_INFO": "/v1/" + url.path,
            "QUERY_STRING": url.query,
            "REQUEST_METHOD": method,
            "HTTP_AUTHORIZATION": "Bearer " + (self.key if token is None else token),
            "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": str(len(raw)),
            "wsgi.input": io.BytesIO(raw),
        }
        code = []
        out = json.loads(
            b"".join(self.app(env, lambda status, headers: code.append(int(status[:3]))))
        )
        self.assertEqual(
            code, [expected], (path, out.get("error") if isinstance(out, dict) else None)
        )
        return out

    def signup(self, email):
        return self.call(
            "POST",
            "auth/signup",
            {"email": email, "password": "a test password", "organization": "Plant"},
            token="",
            expected=201,
        )["token"]

    def test_account_session_and_keys(self):
        email = "test@example.com"
        token = self.signup(email)
        self.call(
            "POST",
            "auth/signup",
            {"email": email.upper(), "password": "a test password", "organization": "Plant"},
            expected=409,
        )
        self.call(
            "POST", "auth/login", {"email": email, "password": "wrong password"}, expected=401
        )
        self.call("POST", "auth/logout", token=token)
        self.call("GET", "assets", token=token, expected=401)
        token = self.call("POST", "auth/login", {"email": email, "password": "a test password"})[
            "token"
        ]
        self.call("PUT", "organization", {"name": "Site"}, token)
        self.assertEqual(self.call("GET", "auth/session", token=token)["name"], "Site")
        key = self.call("POST", "keys", {"name": "integration", "scope": "manage"}, token, 201)
        self.call("GET", "keys", token=key["key"], expected=401)
        self.assertNotIn("key", self.call("GET", "keys", token=token)[0])
        self.call("POST", "assets", SPEC, key["key"], 201)
        self.assertEqual(len(self.call("GET", "assets", token=token)), 1)
        self.assertEqual(self.call("GET", "assets", token=self.foreign), [])
        self.call("DELETE", "keys/" + key["id"], token=token)
        self.call("GET", "assets", token=key["key"], expected=401)
        self.now += timedelta(hours=13)
        self.call("GET", "assets", token=token, expected=401)
        with self.service.store.connection() as db:
            dump = " ".join(db.iterdump())
        for value in [token, key["key"], "a test password"]:
            self.assertNotIn(value, dump)

    def request_link(self, email):
        sent = []
        self.call("POST", "auth/forgot-password", {"email": email}, token="", expected=202)
        reset_mail.send_next(self.service, lambda to, token: sent.append((to, token)))
        self.assertEqual(len(sent), 1)
        recipient, token = sent[0]
        self.assertEqual(recipient, email.casefold())
        return {"token": token, "password": "a new password"}

    def test_password_length_limits_for_signup_login_and_reset(self):
        account = {"email": "length@example.com", "organization": "Plant"}
        for length in (7, 257):
            self.call("POST", "auth/signup", account | {"password": "a" * length}, expected=422)
        self.call("POST", "auth/signup", account | {"password": "a" * 8}, expected=201)
        login = {"email": account["email"], "password": "a" * 8}
        self.call("POST", "auth/login", login)
        reset = self.request_link(account["email"])
        self.call("POST", "auth/reset-password", reset | {"password": "b" * 7}, expected=422)
        self.call("POST", "auth/reset-password", reset | {"password": "b" * 8})
        self.call("POST", "auth/login", login | {"password": "b" * 8})

    def test_reset_revokes_all_memberships_sessions_and_queued_links(self):
        email = "member@example.com"
        original = {"email": email, "password": "a test password"}
        signup = self.call("POST", "auth/signup", original | {"organization": "Wind"}, expected=201)
        self.assertNotIn("recovery_code", signup)
        member = signup["token"]
        self.call("POST", "auth/recovery-code", {"password": "a test password"}, member, 404)
        owner = self.signup("owner@example.com")
        invite = invite_member(self, "member@example.com", owner=owner)
        viewer = self.call("POST", "team/accept", {"token": invite["token"]}, member)["token"]
        reset = self.request_link(email.upper())
        with self.service.store.connection() as db:
            self.assertNotIn(reset["token"], " ".join(db.iterdump()))
        self.call("POST", "auth/reset-password", reset | {"password": "short"}, expected=422)
        self.call("POST", "auth/forgot-password", {"email": email}, expected=202)
        reply = self.call("POST", "auth/reset-password", reset, token="")
        self.assertEqual(reply, {"ok": True})
        reset_mail.send_next(self.service, lambda *_: self.fail("queued reset survived"))
        for token in (member, viewer):
            self.call("GET", "auth/session", token=token, expected=401)
        self.call("GET", "auth/session", token=owner)
        self.call("POST", "auth/reset-password", reset, expected=400)
        self.call("POST", "auth/login", original, expected=401)
        updated = original | {"password": reset["password"]}
        login = self.call("POST", "auth/login", updated)
        self.call("GET", "auth/session", token=login["token"])

    def test_request_does_not_disclose_accounts_or_send_to_unknown_email(self):
        email = "existing@example.com"
        self.signup(email)
        addresses = (email, "unknown@example.com")
        for address in addresses:
            reply = self.call("POST", "auth/forgot-password", {"email": address}, expected=202)
            self.assertEqual(reply, {"ok": True})
        self.signup(addresses[1])
        sent = []
        for _ in addresses:
            reset_mail.send_next(self.service, lambda to, _: sent.append(to))
        self.assertEqual(sent, [email])
        self.app = application(self.service)
        for address in addresses:
            self.call("POST", "auth/forgot-password", {"email": address}, expected=503)

    def test_reset_links_expire_and_newly_delivered_links_supersede_older_ones(self):
        email = "member@example.com"
        self.signup(email)
        older = self.request_link(email)
        newer = self.request_link(email)
        invalid = self.call("POST", "auth/reset-password", older, expected=400)
        self.now += timedelta(minutes=30)
        self.assertEqual(invalid, self.call("POST", "auth/reset-password", newer, expected=400))
        legacy = {"code": "old-code", "password": "a new password", "email": email}
        self.call("POST", "auth/reset-password", legacy, expected=422)

    def test_delivery_failure_keeps_existing_link_and_redacts_mail_errors(self):
        email = "member@example.com"
        self.signup(email)
        older = self.request_link(email)
        self.call("POST", "auth/forgot-password", {"email": email}, expected=202)
        failed = []

        def fail(to, token):
            failed.append(token)
            raise OSError(to + token)

        with self.assertLogs(reset_mail.__name__, "WARNING") as log:
            reset_mail.send_next(self.service, fail)
        self.assertNotIn(email, str(log.output))
        self.assertNotIn(failed[0], str(log.output))
        self.call("POST", "auth/reset-password", older | {"token": failed[0]}, expected=400)
        self.call("POST", "auth/reset-password", older)

    def test_login_cannot_finish_with_stale_password_after_reset(self):
        login = {"email": "member@example.com", "password": "a test password"}
        self.signup(login["email"])
        reset = self.request_link(login["email"])
        derive = accounts._derive_password

        def reset_during_login(*args):
            result = derive(*args)
            self.call("POST", "auth/reset-password", reset)
            return result

        with patch.object(accounts, "_derive_password", side_effect=reset_during_login):
            self.call("POST", "auth/login", login, expected=401)
        self.call("POST", "auth/login", login | {"password": "a new password"})

    def test_reset_throttles_requests_and_trusts_only_local_proxy(self):
        forwarded = {"HTTP_X_ALKEN_ADDRESS": "203.0.113.9"}
        self.assertEqual(_client_address(forwarded | {"REMOTE_ADDR": "::1"}), "203.0.113.9")
        remote = "198.51.100.2"
        self.assertEqual(_client_address(forwarded | {"REMOTE_ADDR": remote}), remote)
        local = {"REMOTE_ADDR": "127.0.0.1", "HTTP_X_ALKEN_ADDRESS": "not-an-address"}
        self.assertEqual(_client_address(local), "127.0.0.1")
        target = {"email": "test@example.com"}
        self.signup(target["email"])
        for _ in range(3):
            self.call("POST", "auth/forgot-password", target, expected=202)
        self.call("POST", "auth/forgot-password", target, expected=429)
        invalid = {"password": "short", "token": "x" * 43}
        for _ in range(10):
            self.call("POST", "auth/reset-password", invalid, expected=422)
        self.call("POST", "auth/reset-password", invalid, expected=429)
        self.call("POST", "auth/login", target | {"password": "a test password"})

    def test_profile_name_belongs_to_the_user_across_memberships(self):
        owner = self.signup("owner@example.com")
        self.assertIsNone(self.call("GET", "auth/session", token=owner)["display_name"])
        data = {
            "email": "member@example.com",
            "password": "a test password",
            "organization": "Wind",
        }
        self.call("POST", "auth/signup", data | {"display_name": " "}, expected=422)
        member = self.call("POST", "auth/signup", data | {"display_name": " Ada "}, expected=201)[
            "token"
        ]
        self.assertEqual(self.call("GET", "auth/session", token=member)["display_name"], "Ada")
        invite = invite_member(self, "member@example.com", owner=owner)
        viewer = self.call("POST", "team/accept", {"token": invite["token"]}, member)["token"]
        for name in ("", "too\nlong", "X" * 81, None):
            self.call("POST", "auth/profile", {"display_name": name}, viewer, 422)
        change = {"display_name": "Ada A."}
        self.call("POST", "auth/profile", change, "", 401)
        self.call("POST", "auth/profile", change | {"user": "someone-else"}, viewer, 422)
        self.assertEqual(self.call("POST", "auth/profile", change, viewer), change)
        for token, org in ((member, "Wind"), (viewer, "Plant")):
            session = self.call("GET", "auth/session", token=token)
            self.assertEqual(session["display_name"], "Ada A.")
            self.assertEqual(session["name"], org)
        self.assertIsNone(self.call("GET", "auth/session", token=owner)["display_name"])

    def test_invitation_is_single_use_and_access_ends_on_removal(self):
        owner = self.signup("owner@example.com")
        viewer = self.signup("viewer@example.com")
        invite = invite_member(self, "viewer@example.com", owner=owner)
        accepted = self.call("POST", "team/accept", {"token": invite["token"]}, viewer)["token"]
        self.call("POST", "team/accept", {"token": invite["token"]}, viewer, 404)
        self.call("POST", "assets", SPEC, owner, 201)
        self.assertEqual(len(self.call("GET", "assets", token=accepted)), 1)
        self.call("POST", "assets", SPEC, accepted, 403)
        self.call("POST", "keys", {"name": "key"}, accepted, 403)
        self.call("POST", "team/invitations", {"role": "owner"}, owner, 422)
        who = self.call("GET", "auth/session", token=accepted)["user"]
        self.call("DELETE", "team/" + who, token=owner)
        self.call("GET", "assets", token=accepted, expected=401)
        self.assertEqual(self.call("GET", "assets", token=viewer), [])

    def test_switch_rotates_one_session_and_applies_target_membership(self):
        owner = self.signup("owner@example.com")
        self.call("PUT", "organization", {"name": "alpha"}, owner)
        equipment = self.call("POST", "assets", SPEC, owner, 201)["id"]
        member = self.signup("member@example.com")
        home = self.call("GET", "auth/session", token=member)
        invite = invite_member(self, "member@example.com", owner=owner)
        joined = self.call("POST", "team/accept", {"token": invite["token"]}, member)
        login = self.call(
            "POST", "auth/login", {"email": home["email"], "password": "a test password"}
        )
        self.assertEqual(login["organization"], joined["organization"])
        session = self.call("GET", "auth/session", token=login["token"])
        self.assertEqual([m["name"] for m in session["organizations"]], ["alpha", "Plant"])

        self.now += timedelta(hours=11)
        target = {"organization": joined["organization"]}
        switched = self.call("POST", "auth/switch", target, login["token"])
        self.assertEqual(switched["organization"], joined["organization"])
        self.assertEqual(switched["expires_at"], login["expires_at"])
        token = switched["token"]
        self.assertNotEqual(token, login["token"])
        self.call("GET", "auth/session", token=login["token"], expected=401)
        self.call("POST", "auth/switch", target, login["token"], 401)
        self.assertEqual(self.call("GET", "auth/session", token=token)["role"], "viewer")
        self.assertEqual(self.call("GET", "assets", token=token)[0]["id"], equipment)
        self.call("POST", "assets", SPEC, token, 403)
        self.assertEqual(self.call("GET", "assets", token=member), [])

        back = self.call("POST", "auth/switch", {"organization": home["org"]}, token)
        self.call("GET", "assets", token=token, expected=401)
        self.call("GET", "assets/" + equipment, token=back["token"], expected=404)
        self.call("POST", "assets", SPEC, back["token"], 201)
        self.call("DELETE", "team/" + home["user"], token=owner)
        self.call("POST", "auth/switch", target, back["token"], 403)
        self.call("GET", "assets", token=back["token"])
        self.now += timedelta(hours=1)
        self.call("POST", "auth/switch", target, back["token"], 401)

    def test_invalid_switch_preserves_active_session(self):
        owner = self.signup("owner@example.com")
        other = self.signup("other@example.com")
        org = self.call("GET", "auth/session", token=other)["org"]
        self.call("POST", "auth/switch", {"organization": org}, self.key, 401)
        for body in ({}, {"organization": None}, {"organization": org, "role": "owner"}):
            self.call("POST", "auth/switch", body, owner, 422)
        for target in (org, "unknown"):
            self.call("POST", "auth/switch", {"organization": target}, owner, 403)
        self.call("GET", "auth/session", token=owner)

    def test_history_is_private_and_usage_tracks_active_assets(self):
        created = self.call("PUT", f"assets/{self.asset}/inputs/{DAY}/{DA}", INPUT)
        self.assertEqual(self.call("GET", "billing/usage")["registered_mw"], "20")
        self.assertEqual(self.call("GET", "assets?status=active")[0]["name"], "Battery")
        self.assertEqual(
            self.call("GET", "jobs?from=" + DAY + "&limit=1")[0]["delivery"], "pending"
        )
        self.assertEqual(self.call("GET", "jobs/" + created["job"])["inputs"], INPUT)
        self.call("GET", "jobs/" + created["job"], token=self.foreign, expected=404)
        self.call("GET", f"assets/{self.asset}/jobs", token=self.foreign, expected=404)
        self.assertEqual(self.call("GET", "jobs", token=self.foreign), [])
        self.call("GET", "jobs?limit=-1", expected=422)
        self.call("DELETE", f"assets/{self.asset}")
        self.assertEqual(self.call("GET", "billing/usage")["registered_mw"], "0")

    def test_recurring_jobs_never_replace_manual_inputs(self):
        rule = {"inputs": INPUT, "start": DAY}
        self.call("PUT", self.rule, rule)
        self.call("PUT", self.rule, rule)
        self.assertEqual(len(self.call("GET", "recurrences")), 1)
        self.assertEqual(len(self.call("GET", "jobs")), 2)
        self.call("PUT", self.rule, rule, self.foreign, 404)
        override = {**INPUT, "start_energy_mwh": 10}
        path = f"assets/{self.asset}/inputs/{DAY}/{DA}"
        self.call("PUT", path, override, expected=409)
        previous = self.call("GET", path)["current"]
        self.assertTrue(previous["recurring"])
        manual = self.call("PUT", path, {**override, "expected_revision": previous["revision"]})
        self.now += timedelta(days=1)
        service = CustomerService(self.service.store.path, clock=lambda: self.now)
        schedule_pending(service)
        schedule_pending(service)
        self.assertEqual(len(self.call("GET", "jobs")), 3)
        self.call("DELETE", self.rule)
        self.assertEqual(len(self.call("GET", "jobs")), 1)
        self.assertEqual(self.call("GET", "jobs/" + manual["job"])["inputs"], override)
        self.assertEqual(self.call("GET", "recurrences"), [])

    def test_recurrence_stops_and_retains_committed_jobs(self):
        for disallowed in (
            {"visibility": "public"},
            {"state_basis": "measured"},
            {"contracted_mwh": [1]},
        ):
            self.call(
                "PUT", self.rule, {"inputs": {**INPUT, **disallowed}, "start": DAY}, expected=422
            )
        self.call(
            "PUT",
            self.rule,
            {"inputs": INPUT, "start": DAY, "weekdays": [self.now.date().isoweekday()]},
            expected=200,
        )
        previous = self.call("GET", "recurrences")[0]
        self.call(
            "PUT",
            self.rule,
            {"inputs": INPUT, "start": DAY, "expected_revision": previous["revision"]},
        )
        self.now = for_market(DAY, "caiso", DA).commit_at
        self.call("DELETE", f"assets/{self.asset}")
        self.assertEqual(self.call("GET", "recurrences"), [])
        self.assertEqual(len(self.call("GET", "jobs")), 1)

    def report(self, day):
        ticks = intervals(day, "caiso", DA)
        rows = normalized(
            "caiso", DA, day, SPEC["location"], "price", [(t, i - 4) for i, t in enumerate(ticks)]
        )
        revision = self.archive.put(canonical(rows))
        with closing(sqlite3.connect(self.archive.path)) as db, db:
            db.execute(
                "INSERT INTO observations(series,observed,digest,sources) VALUES(?,?,?,?)",
                (
                    f"caiso/{DA}/{SPEC['location']}/price/{day}",
                    (self.now - timedelta(seconds=1)).isoformat(),
                    revision,
                    "[]",
                ),
            )
        return revision

    def test_price_integrity_and_replay_isolation(self):
        self.assertEqual(len(self.call("GET", "markets")), 6)
        query = f"markets/caiso/prices/{DAY}/day-ahead"
        self.call("GET", query, expected=503)
        self.call("GET", "markets/caiso/latest/day-ahead", expected=503)
        self.call("GET", f"markets/gb/prices/{DAY}/day-ahead", expected=422)
        payload = {"day": DAY, "mechanism": DA, "inputs": INPUT, "spec": SPEC}
        self.call("POST", "replay/assets", payload, expected=409)
        self.now += timedelta(days=5)
        revised = self.report(DAY)
        prices = self.call("GET", query)
        self.assertEqual(self.call("GET", "markets/caiso/latest/day-ahead"), prices)
        self.assertEqual(prices["negative_intervals"], 4)
        self.assertEqual(prices["source"]["digest"], revised)
        self.report("2026-12-22")
        self.call("POST", "replay/assets", payload, expected=503)
        previous = self.report("2026-12-21")
        replay = self.call("POST", "replay/assets", payload)
        self.assertEqual(replay["forecast_price_digests"], {"2026-12-21": previous})
        self.assertEqual(replay["source_manifest"]["price"]["digest"], revised)
        self.assertEqual(len(replay["plan"]["net_mw"]), 24)
        self.assertEqual(self.call("GET", "jobs"), [])
        self.assertEqual(self.call("GET", "events"), [])

    @unittest.skipUnless(os.getenv("ALKEN_REPLAY_ARCHIVE"), "requires operator reports")
    def test_archived_customer_replays(self):
        day = os.environ["ALKEN_REPLAY_DAY"]
        uri = Path(os.environ["ALKEN_REPLAY_ARCHIVE"]).resolve(strict=True).as_uri() + "?mode=ro"
        with (
            closing(sqlite3.connect(uri, uri=True)) as source,
            closing(sqlite3.connect(self.archive.path)) as copy,
        ):
            source.backup(copy)
        self.now = datetime.now(UTC)
        assets = {
            "storage": SPEC["asset"],
            "consumer": FACTORY,
            "producer": {
                "plant": "solar",
                "capacity_mw": 100,
                "connection_mw": 80,
                "grid_charging": False,
                "production_credit_per_mwh": 0,
                "generation_region": "caiso",
                "battery": SPEC["asset"],
            },
        }
        markets = self.call("GET", "markets")
        self.assertTrue(markets)
        load = {"state_basis": "expected", "start_load_mw": 5}
        for market in markets:
            name, location = market["market"], market["location"]
            for product in market["interval_minutes"]:
                with self.subTest(market=name, mechanism=product):
                    prices = self.call("GET", f"markets/{name}/prices/{day}/{product}")
                    report = self.archive.latest(f"{name}/{product}/{location}/price/{day}")
                    self.assertEqual(report["digest"], prices["source"]["digest"])
                    self.assertTrue(report["sources"])
                    for original in report["sources"]:
                        self.assertTrue(self.archive.read(original["sha256"]))
                    for kind in market["templates"]:
                        spec = {
                            "market": name,
                            "location": location,
                            "template": kind,
                            "asset": assets[kind],
                        }
                        inputs = load if kind == "consumer" else INPUT
                        data = {"spec": spec, "day": day, "mechanism": product, "inputs": inputs}
                        with self.subTest(template=kind):
                            self.check_replay(data, prices)
        self.assertEqual(self.call("GET", "jobs"), [])
        self.assertEqual(self.call("GET", "events"), [])

    def check_replay(self, data, prices):
        result = self.call("POST", "replay/assets", data)
        self.assertEqual(result["source_manifest"]["price"], prices["source"])
        for key in ("plan", "comparison_plan"):
            for field, series in result[key].items():
                if field != "scenario":
                    self.assertEqual(len(series), len(prices["prices"]))
        for key in ("result", "comparison"):
            self.assertTrue(result[key]["simulated"])

    def test_calendar_tracks_market_products_and_price_history_has_gaps(self):
        rounds = self.call("GET", f"markets/caiso/calendar/{DAY}")
        self.assertEqual([r["intervals"] for r in rounds], [24, 288])
        self.assertEqual(rounds[0]["private_cutoff"], "2026-12-22T13:00:00+00:00")
        self.assertEqual(rounds[0]["public_cutoff"], "2026-12-21T13:00:00+00:00")
        self.assertEqual(len(self.call("GET", f"markets/gb/calendar/{DAY}")), 1)
        self.call("GET", f"markets/ercot/calendar/{DAY}", expected=422)
        self.now += timedelta(days=5)
        self.report(DAY)
        history = self.call("GET", f"markets/caiso/history/day-ahead?from=2026-12-22&to={DAY}")
        self.assertEqual([day["status"] for day in history], ["unavailable", "complete"])
        self.assertNotIn("average", history[0])
        self.assertEqual(history[1]["intervals"], 24)
        self.assertEqual(history[1]["average"], "7.5")
        self.call(
            "GET", "markets/caiso/history/day-ahead?from=2026-01-01&to=2026-02-01", expected=422
        )

    def test_available_planners_require_both_eligibility_and_presence(self):
        from alken.chain.signing import ReplayKey

        planner = ReplayKey().ss58_address
        second = ReplayKey().ss58_address
        self.service.publish_ranking(
            DA,
            "caiso",
            "storage",
            [
                qualified(planner, self.service.now(), 0.6),
                {**qualified(second, self.service.now(), 0.7), "eligible": False},
            ],
            reference="rank",
        )
        self.service.set_available(second, True)
        self.assertEqual(self.call("GET", "planners"), [])
        self.service.set_available(planner, True, lease_seconds=90)
        group = self.call("GET", "planners")[0]
        self.assertEqual([x["hotkey"] for x in group["scores"]], [planner])
        self.now += timedelta(seconds=91)
        self.assertEqual(self.call("GET", "planners"), [])

    def test_consumer_with_readings_preserves_daily_energy_and_bounds(self):
        self.now += timedelta(days=5)
        self.report(DAY)
        self.report("2026-12-21")
        spec = {**SPEC, "template": "consumer", "asset": FACTORY}
        data = {
            "spec": spec,
            "day": DAY,
            "mechanism": DA,
            "inputs": {"state_basis": "measured", "start_load_mw": 5},
            "usual": {"load_mw": ["5.000"] * 24},
        }
        result = self.call("POST", "replay/assets", data)
        plan = result["plan"]["load_mw"]
        self.assertAlmostEqual(sum(map(float, plan)), 120)
        self.assertEqual([plan[0], plan[-1]], ["5.000", "5.000"])
        data["usual"]["load_mw"][0] = "80.000"
        self.call("POST", "replay/assets", data, expected=422)

    def test_revoking_invitations_and_credentials_is_owner_scoped(self):
        one = self.signup("member@example.com")
        two = self.signup("other@example.com")
        key = self.call("POST", "keys", {"name": "data"}, one, 201)
        self.call("DELETE", "keys/" + key["id"], token=two, expected=404)
        self.call("GET", "assets", token=key["key"])
        invitation = invite_member(self, "other@example.com", "editor", one)
        self.call("DELETE", "team/invitations/" + invitation["id"], token=two, expected=404)
        self.call("DELETE", "team/invitations/" + invitation["id"], token=one)
        self.call("POST", "team/accept", {"token": invitation["token"]}, two, 404)

    def test_account_throttle_and_isolation_from_planners(self):
        for _ in range(10):
            self.call(
                "POST",
                "auth/login",
                {"email": "test@example.com", "password": "short"},
                expected=422,
            )
        self.call(
            "POST",
            "auth/login",
            {"email": "test@example.com", "password": "short"},
            expected=429,
        )
        self.now += timedelta(minutes=6)
        self.call(
            "POST",
            "auth/login",
            {"email": "test@example.com", "password": "a test password"},
            expected=401,
        )
        self.call("GET", "planner/jobs", expected=404)
