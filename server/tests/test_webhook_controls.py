import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import test_workspace
from alken.rounds import for_market
from alken_api import APIError, CustomerService
from alken_api.http import application
from alken_api.webhooks import send_next
from test_customer_service import DA, DAY, INPUT, SPEC

URL = "https://hooks.example:8443/private/secret?token=secret"


class WebhookControlsTests(unittest.TestCase):
    call = test_workspace.Workspace.call
    signup = test_workspace.Workspace.signup

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.round = for_market(DAY, SPEC["market"], DA)
        self.now = self.round.seed_at - timedelta(hours=2)
        self.service = CustomerService(
            Path(tmp.name) / "customers.sqlite",
            clock=lambda: self.now,
            webhook_urls={"ada": [URL], "bob": [URL]},
        )
        self.app = application(self.service, reset_enabled=True)

    def create_job(self, owner, name=None):
        spec = SPEC | {"name": name} if name else SPEC
        asset = self.service.register_asset(owner, spec)["id"]
        return self.service.put_inputs(owner, asset, DAY, DA, INPUT)["job"]

    def test_http_webhook_permissions_and_removal(self):
        self.key = self.signup("owner@example.com")
        org = self.call("GET", "auth/session")["org"]
        self.service.webhook_urls[org] = [URL]
        member = self.signup("member@example.com")
        invite = test_workspace.invite_member(self, "member@example.com")
        viewer = self.call("POST", "team/accept", {"token": invite["token"]}, member)["token"]
        self.call("GET", "webhooks", token="", expected=401)
        self.call("POST", "webhooks", {"url": URL}, viewer, 403)
        hook = self.call("POST", "webhooks", {"url": URL}, expected=201)
        path = "webhooks/" + hook["id"]
        self.call("DELETE", path, token=member, expected=404)
        self.call("DELETE", path, token=viewer, expected=403)
        entry = {"id": hook["id"], "endpoint": "hooks.example", "active": True}
        self.call("GET", "webhooks", token=viewer, expected=403)
        self.assertEqual(
            self.call("GET", "webhooks"),
            {"available": True, "subscriptions": [entry]},
        )
        self.assertEqual(self.call("DELETE", path), {"removed": True})
        self.assertEqual(self.call("GET", "webhooks")["subscriptions"], [])
        self.call("DELETE", path, expected=404)

    def test_http_recent_events_cursor_and_isolation(self):
        self.key = self.service.issue_key("customer", "ada")
        other = self.service.issue_key("customer", "bob")
        path = "notifications/recent"
        job = self.create_job("ada", "Battery")
        self.now = self.round.reveal_at
        self.call("GET", path, token="", expected=401)
        self.assertEqual(self.call("GET", path, token=other), {"items": [], "more": False})
        (event,) = self.call("GET", path)["items"]
        self.assertEqual((event["job"], event["asset_name"]), (job, "Battery"))
        page = self.call("GET", f"{path}?before={event['sequence']}")
        self.assertEqual(page, {"items": [], "more": False})
        for cursor in ("bad", "-1", "0", str(2**63)):
            with self.subTest(cursor=cursor):
                self.call("GET", f"{path}?before={cursor}", expected=400)
        self.call("GET", f"{path}?before=2&before=3", expected=422)

    def test_list_redacts_credentials_and_tracks_permission(self):
        service = self.service
        hook = service.subscribe("ada", URL)
        entry = {"id": hook["id"], "endpoint": "hooks.example", "active": True}
        self.assertEqual(
            service.list_webhooks("ada"), {"available": True, "subscriptions": [entry]}
        )
        self.assertEqual(service.list_webhooks("bob"), {"available": True, "subscriptions": []})
        self.assertEqual(service.subscribe("ada", URL), {"id": hook["id"]})
        self.create_job("ada")
        self.now = self.round.reveal_at
        service.advance()
        service.webhook_urls["ada"] = ["https://hooks.example/changed"]
        self.assertEqual(service.list_webhooks("ada")["subscriptions"], [entry | {"active": False}])
        self.assertTrue(send_next(service, lambda *_: self.fail("revoked webhook was called")))

    def test_invalid_allowlist_cannot_enable_delivery(self):
        service = self.service
        invalid = [
            "http://hooks.example",
            "https://@hooks.example",
            "https://user:pass@hooks.example",
            "https://hooks.example:99999",
            "https://hooks.example%2Fsecret",
            "https://hooks.example/#fragment",
            "https://[broken",
            None,
        ]
        service.webhook_urls["ada"] = invalid
        self.assertFalse(service.list_webhooks("ada")["available"])
        for url in [*invalid, URL]:
            with self.subTest(url=url), self.assertRaises(APIError) as caught:
                service.subscribe("ada", url)
            self.assertEqual(caught.exception.status, 422)
        service.webhook_urls["ada"] = URL
        with self.assertRaises(APIError):
            service.subscribe("ada", "https://hooks.example")

    def test_removal_cancels_only_own_queue_and_registration_rotates_secret(self):
        service = self.service
        hook = service.subscribe("ada", URL)
        service.subscribe("bob", URL)
        self.create_job("ada")
        other = self.create_job("bob")
        self.now = self.round.reveal_at
        service.advance()
        with self.assertRaises(APIError) as caught:
            service.unsubscribe("bob", hook["id"])
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(service.unsubscribe("ada", hook["id"]), {"removed": True})
        self.assertEqual(service.list_webhooks("ada"), {"available": True, "subscriptions": []})
        fresh = service.subscribe("ada", URL)
        self.assertNotEqual(fresh["id"], hook["id"])
        self.assertNotEqual(fresh["signing_secret"], hook["signing_secret"])
        sent = []
        self.assertTrue(send_next(service, lambda url, body, headers: sent.append(headers) or True))
        self.assertEqual([h["X-Alken-Event"] for h in sent], ["delivery_" + other])
        self.assertFalse(send_next(service, lambda *_: self.fail("removed webhook was called")))
        self.assertEqual(len(service.events("ada")), 1)

    def test_recent_events_page_by_sequence_with_tenant_scoped_job_names(self):
        service = self.service
        jobs = {self.create_job("ada"): "Unnamed asset"}
        for index in range(20):
            name = f"Battery {index}"
            jobs[self.create_job("ada", name)] = name
        self.create_job("bob", "Other organization")
        self.assertEqual(service.recent_events("ada"), {"items": [], "more": False})
        self.now = self.round.reveal_at
        first = service.recent_events("ada")
        self.assertTrue(first["more"])
        self.assertEqual(len(first["items"]), 20)
        second = service.recent_events("ada", first["items"][-1]["sequence"])
        self.assertFalse(second["more"])
        events = first["items"] + second["items"]
        self.assertEqual(
            [e["sequence"] for e in events],
            [e["sequence"] for e in reversed(service.events("ada"))],
        )
        self.assertEqual({e["job"]: e["asset_name"] for e in events}, jobs)
        for event in events:
            self.assertEqual(
                (event["day"], event["mechanism"], event["status"]), (DAY, DA, "unavailable")
            )
        for cursor in (0, -1, True, "1", 2**63):
            with self.subTest(cursor=cursor), self.assertRaises(APIError):
                service.recent_events("ada", cursor)
