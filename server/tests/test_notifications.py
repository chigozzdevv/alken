import json
import os
import smtplib
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import test_workspace
from alken.rounds import for_market
from alken_api import CustomerService, cli, notifications, reset_mail, webhooks
from alken_api.http import application
from test_customer_service import DA, DAY, INPUT, SPEC
from test_reset_mail import CONFIG

EMAIL = "notifications/email"
CONFIRM = "notifications/confirm"


class NotificationTests(unittest.TestCase):
    call = test_workspace.Workspace.call
    signup = test_workspace.Workspace.signup

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "registry.sqlite"
        self.round = for_market(DAY, "caiso", DA)
        self.now = self.round.commit_at - timedelta(minutes=5)
        self.start()
        self.key = self.signup("operator@example.com")
        self.org = self.call("GET", "auth/session")["org"]
        self.sent = []

    def start(self):
        self.service = CustomerService(self.path, clock=lambda: self.now)
        self.app = application(self.service, reset_enabled=True)

    def capture(self, email, token, *, kind, message_id):
        self.sent.append((email, token, kind, message_id))

    def subscribe(self, token=None):
        self.assertEqual(self.call("PUT", EMAIL, {"enabled": True}, token)["status"], "pending")
        self.assertTrue(notifications.send_next(self.service, self.capture))
        self.assertEqual(self.sent[-1][2], "confirm")
        code = self.sent[-1][1]
        self.assertRegex(code, r"^[a-zA-Z0-9_-]{43}$")
        return {"token": code}

    def confirm(self, link):
        self.assertEqual(self.call("POST", CONFIRM, link, ""), {"ok": True})

    def prepare(self, baseline=False):
        asset = self.service.register_asset(self.org, SPEC)["id"]
        self.service.put_inputs(self.org, asset, DAY, DA, INPUT)
        if baseline:
            self.service.prepare_baseline(
                asset,
                DAY,
                DA,
                [20] * 24,
                source_day="2026-12-21",
                published_at=self.now - timedelta(minutes=2),
                reference="historic-7",
            )

    def deliver(self, baseline=False):
        self.prepare(baseline)
        self.now = self.round.reveal_at
        self.service.advance()
        self.service.advance()

    def test_only_the_session_holder_can_opt_in_and_confirmation_is_single_use(self):
        self.assertEqual(self.call("GET", EMAIL), {"status": "off", "available": True})
        for token in ("", self.service.issue_key("customer", self.org)):
            self.call("GET", EMAIL, token=token, expected=401)
            self.call("PUT", EMAIL, {"enabled": True}, token, 401)
        self.call("PUT", EMAIL, {"enabled": True, "email": "elsewhere@example.com"}, expected=422)
        self.call("PUT", EMAIL, {"enabled": 1}, expected=422)
        link = self.subscribe()
        self.assertEqual(self.sent[-1][0], "operator@example.com")
        with self.service.store.connection() as db:
            self.assertNotIn(link["token"], " ".join(db.iterdump()))
        self.call("GET", CONFIRM, token="", expected=401)
        self.assertEqual(self.call("GET", EMAIL)["status"], "pending")
        self.confirm(link)
        self.call("POST", CONFIRM, link, "", 400)
        self.assertEqual(self.call("GET", EMAIL)["status"], "on")
        self.assertEqual(self.call("PUT", EMAIL, {"enabled": True})["status"], "on")
        self.assertFalse(notifications.send_next(self.service, self.capture))

    def test_resend_supersedes_previous_link_and_expiry_and_rate_limit_apply(self):
        previous = self.subscribe()
        new = self.subscribe()
        self.call("POST", CONFIRM, previous, "", 400)
        self.call("PUT", EMAIL, {"enabled": False})
        self.call("POST", CONFIRM, new, "", 400)
        link = self.subscribe()
        self.call("PUT", EMAIL, {"enabled": True}, expected=429)
        self.now += timedelta(minutes=30)
        self.call("POST", CONFIRM, link, "", 400)
        self.assertEqual(self.call("GET", EMAIL)["status"], "off")

    def test_disabled_transport_blocks_only_new_requests(self):
        self.confirm(self.subscribe())
        self.app = application(self.service)
        self.assertEqual(self.call("GET", EMAIL), {"status": "on", "available": False})
        self.assertEqual(
            self.call("PUT", EMAIL, {"enabled": False}), {"status": "off", "available": False}
        )
        self.call("PUT", EMAIL, {"enabled": True}, expected=503)

    def test_separate_worker_queues_email_only_for_committed_delivery_events(self):
        self.confirm(self.subscribe())
        worker = CustomerService(self.path)
        with worker.store.connection(write=True) as db:
            for name in ("unrelated", "delivery_job"):
                db.execute(
                    "INSERT INTO events(owner,event_id,payload) VALUES(?,?,?)",
                    (self.org, name, json.dumps({"status": "unavailable"})),
                )
        self.assertTrue(notifications.send_next(self.service, self.capture))
        self.assertEqual(self.sent[-1][2], "unavailable")
        self.assertFalse(notifications.send_next(self.service, self.capture))

    def test_no_backfill_on_confirmation(self):
        self.prepare()
        self.now = self.round.reveal_at - timedelta(minutes=1)
        link = self.subscribe()
        self.now = self.round.reveal_at
        self.service.advance()
        self.assertFalse(notifications.send_next(self.service, self.capture))
        self.confirm(link)
        self.assertFalse(notifications.send_next(self.service, self.capture))

    def join(self, role):
        email = role + "@example.com"
        personal = self.signup(email)
        invitation = test_workspace.invite_member(self, email, role)
        link = {"token": invitation["token"]}
        return personal, self.call("POST", "team/accept", link, personal)["token"]

    def test_receipts_are_private_to_each_member_through_retries_and_removal(self):
        personal, viewer = self.join("viewer")
        _, editor = self.join("editor")
        self.confirm(self.subscribe())
        self.confirm(self.subscribe(viewer))
        key = self.service.issue_key("customer", self.org)
        self.deliver()

        def recent(token=None):
            (item,) = self.call("GET", "notifications/recent", token=token)["items"]
            self.assertNotIn("@", str(item))
            return item

        def send(email, token, *, kind, message_id):
            self.capture(email, token, kind=kind, message_id=message_id)
            if email == "operator@example.com":
                raise OSError(f"Failed sending to {email} for {token}")

        for member in (self.key, viewer):
            self.assertEqual(recent(member)["email"], "queued")
        with self.assertLogs(notifications.__name__, "WARNING") as logs:
            self.assertCountEqual(
                [notifications.send_next(self.service, send) for _ in range(2)], [True, False]
            )
        item = recent()
        self.assertNotIn("operator@example.com", str(logs.output))
        self.assertNotIn(item["job"], str(logs.output))
        self.assertEqual(item["email"], "retrying")
        self.assertEqual(recent(viewer)["email"], "accepted")
        path = "jobs/" + item["job"]
        self.call("GET", path, token=personal, expected=404)
        self.call("GET", path, token=viewer)
        self.assertEqual(self.call("GET", "notifications/recent", token=personal)["items"], [])
        self.start()
        for seconds in (30, 60, 120, 240):
            self.assertFalse(notifications.send_next(self.service, send))
            self.now += timedelta(seconds=seconds)
            with self.assertLogs(notifications.__name__, "WARNING"):
                self.assertFalse(notifications.send_next(self.service, send))
        self.now += timedelta(hours=1)
        self.assertFalse(notifications.send_next(self.service, send))
        self.assertEqual(recent()["email"], "failed")
        self.assertEqual(recent(viewer)["email"], "accepted")
        self.assertNotIn("email", recent(editor))
        self.assertNotIn("email", recent(key))
        user = self.call("GET", "auth/session", token=viewer)["user"]
        self.call("DELETE", "team/" + user)
        with self.service.store.connection() as db:
            rows = db.execute("SELECT status FROM email_receipts WHERE org=?", (self.org,))
            self.assertEqual([row[0] for row in rows], ["failed"])
        self.call("GET", "notifications/recent", token=viewer, expected=401)

    def test_webhook_approval_requires_operator_allowlist_and_separate_registration(self):
        personal, editor = self.join("editor")
        _, viewer = self.join("viewer")
        key = self.service.issue_key("customer", self.org)
        request = "webhooks/approval"
        endpoint = "https://hooks.example.com/energy/plant"
        body = {"url": endpoint}
        pending = {"status": "pending", "host": "hooks.example.com"}
        for token in (key, viewer):
            self.call("GET", request, token=token, expected=403)
            self.call("POST", request, body, token, 403)
            self.call("DELETE", request, token=token, expected=403)
        for url in (
            "http://hooks.example.com",
            "https://user:password@hooks.example.com",
            endpoint + "?secret=value",
            endpoint + "#fragment",
            endpoint + "a" * 1024,
        ):
            self.call("POST", request, {"url": url}, expected=422)
        self.assertEqual(self.call("GET", request), {"status": "none"})
        self.assertEqual(self.call("POST", request, body, editor), pending)
        self.assertEqual(self.call("GET", request, token=personal), {"status": "none"})
        self.call("DELETE", request, token=personal)
        self.start()
        self.assertEqual(self.call("GET", request), pending)
        self.assertEqual(self.call("GET", "webhooks"), {"available": False, "subscriptions": []})
        self.call("POST", "webhooks", body, expected=422)
        self.assertEqual(self.call("DELETE", request), {"status": "none"})
        self.assertEqual(self.call("POST", request, body), pending)
        self.service.webhook_urls[self.org] = [endpoint + "-other"]
        self.assertEqual(self.call("GET", request), pending)
        self.call("POST", "webhooks", body, expected=422)
        self.service.webhook_urls[self.org] = [endpoint]
        self.assertEqual(self.call("GET", request), pending | {"status": "approved"})
        self.assertEqual(self.call("GET", "webhooks")["subscriptions"], [])
        self.call("POST", request, body, expected=409)
        saved = self.call("POST", "webhooks", body, editor, 201)
        self.assertEqual(self.call("GET", request), {"status": "none"})
        self.assertNotIn("signing_secret", self.call("POST", "webhooks", body, expected=201))
        self.deliver()

        def recent(token):
            (item,) = self.call("GET", "notifications/recent", token=token)["items"]
            self.assertNotIn(saved["signing_secret"], str(item))
            self.assertNotIn(endpoint, str(item))
            return item

        self.assertEqual(recent(self.key)["webhook"], "queued")
        self.assertTrue(webhooks.send_next(self.service, lambda *_: False))
        self.assertEqual(recent(editor)["webhook"], "retrying")
        self.now += timedelta(seconds=2)
        self.assertTrue(webhooks.send_next(self.service, lambda *_: True))
        self.assertEqual(recent(self.key)["webhook"], "accepted")
        for token in (viewer, key):
            self.assertNotIn("webhook", recent(token))

    def test_viewer_receives_only_subscribed_membership_and_removal_cancels_mail(self):
        viewer = self.signup("viewer@example.com")
        invite = test_workspace.invite_member(self, "viewer@example.com")
        joined = self.call("POST", "team/accept", {"token": invite["token"]}, viewer)["token"]
        self.confirm(self.subscribe(joined))
        self.assertEqual(self.call("GET", EMAIL, token=viewer)["status"], "off")
        self.assertEqual(self.call("GET", EMAIL)["status"], "off")
        self.assertEqual(self.call("GET", EMAIL, token=joined)["status"], "on")
        self.deliver()
        with self.service.store.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM email_outbox").fetchone()[0], 1)
        user = self.call("GET", "auth/session", token=joined)["user"]
        self.call("DELETE", "team/" + user)
        self.assertFalse(notifications.send_next(self.service, self.capture))
        self.call("GET", EMAIL, token=joined, expected=401)

    def test_unavailable_event_and_disabling_cancels_retry(self):
        self.confirm(self.subscribe())
        self.deliver()

        def fail(*args, **options):
            self.capture(*args, **options)
            raise OSError("provider error")

        with self.assertLogs(notifications.__name__, "WARNING"):
            self.assertFalse(notifications.send_next(self.service, fail))
        self.assertEqual(self.sent[-1][0], "operator@example.com")
        self.assertEqual(self.sent[-1][1][1], self.org)
        self.assertRegex(self.sent[-1][1][0], r"^[a-f0-9]{32}$")
        self.assertEqual(self.sent[-1][2], "unavailable")
        self.call("PUT", EMAIL, {"enabled": False})
        self.now += timedelta(minutes=10)
        self.assertFalse(notifications.send_next(self.service, self.capture))

    def test_durable_delivery_retries_with_same_message_id_and_no_private_data(self):
        self.confirm(self.subscribe())
        self.deliver(baseline=True)

        def fail(*args, **options):
            with self.service.store.connection(write=True):
                self.capture(*args, **options)
            raise OSError("provider error")

        with self.assertLogs(notifications.__name__, "WARNING"):
            self.assertFalse(notifications.send_next(self.service, fail))
        self.start()
        self.assertFalse(notifications.send_next(self.service, self.capture))
        self.now += timedelta(seconds=30)
        self.assertTrue(notifications.send_next(self.service, self.capture))
        self.assertEqual(self.sent[-1][0], "operator@example.com")
        self.assertEqual(self.sent[-1][1][1], self.org)
        self.assertRegex(self.sent[-1][1][0], r"^[a-f0-9]{32}$")
        self.assertEqual(self.sent[-1][2], "delivered")
        self.assertEqual(self.sent[-1], self.sent[-2])
        self.assertFalse(notifications.send_next(self.service, self.capture))
        (event,) = self.call("GET", "notifications/recent")["items"]
        self.assertEqual(event["email"], "accepted")
        self.assertEqual(self.sent[-1][1], (event["job"], self.org))

    def test_transport_uses_fixed_links_and_separates_notifications_from_resets(self):
        with patch.dict(os.environ, CONFIG, clear=True), patch.object(smtplib, "SMTP") as mock:
            sender = reset_mail.smtp_sender()
            transport = mock.return_value.__enter__.return_value
            sender("test@example.com", "x" * 43, kind="confirm", message_id="1234")
            message = transport.send_message.call_args.args[0]
            self.assertIn(
                "https://app.example.com/confirm-notifications#token=" + "x" * 43,
                message.get_content(),
            )
            for kind in ("delivered", "unavailable"):
                sender("test@example.com", None, kind=kind, message_id="5678")
                message = transport.send_message.call_args.args[0]
                self.assertIn("https://app.example.com/dashboard/schedules", message.get_content())
                self.assertNotIn("token=", message.get_content())
                self.assertEqual(message["Message-ID"], "<5678@example.com>")
                job = "a" * 32
                sender("test@example.com", (job, self.org), kind=kind, message_id="9012")
                content = transport.send_message.call_args.args[0].get_content()
                links = [line for line in content.splitlines() if line.startswith("https://")]
                self.assertEqual(
                    links,
                    [f"https://app.example.com/dashboard/schedules/{job}?workspace={self.org}"],
                )
                self.assertNotIn("token=", content)
                self.assertNotIn("start_energy_mwh", content)

    def test_cli_allowlist_env_and_flag_override(self):
        defaults = {"org": ["https://example.com/first"]}
        override = {"org": ["https://example.com/second"]}
        first = self.path.with_suffix(".json")
        second = self.path.with_suffix(".other.json")
        first.write_text(json.dumps(defaults))
        second.write_text(json.dumps(override))
        with (
            patch.dict(os.environ, {"ALKEN_WEBHOOK_ALLOWLIST": str(first)}, clear=True),
            patch.object(cli, "CustomerService", wraps=CustomerService) as factory,
            patch.object(cli, "make_server", side_effect=StopIteration),
        ):
            for args, expected in (
                ([], defaults),
                (["--webhook-allowlist", str(second)], override),
            ):
                with self.assertRaises(StopIteration):
                    cli.main(["--db", str(self.path), "serve", *args])
                self.assertEqual(factory.call_args.kwargs["webhook_urls"], expected)
