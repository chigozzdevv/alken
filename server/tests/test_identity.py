import unittest
from datetime import timedelta

import test_workspace
from alken.chain.signing import ReplayKey, sign
from alken_api import accounts, reset_mail
from alken_api.http import application
from alken_api.validation import PUBLIC_CONSENT
from test_customer_service import DA, DAY, INPUT, SPEC


class Identity(unittest.TestCase):
    call = test_workspace.Workspace.call
    signup = test_workspace.Workspace.signup

    def setUp(self):
        test_workspace.Workspace.setUp(self)
        self.owner = self.signup("owner@example.com")

    def invite(self, role="viewer"):
        return test_workspace.invite_member(self, "member@example.com", role, self.owner)

    def test_signup_verifies_the_recipient_and_only_joins_the_inviting_team(self):
        link = self.invite()
        invitation = {"token": link["token"]}
        details = self.call("POST", "auth/invitation", invitation, "")
        self.assertEqual(details, {"organization": "Plant", "role": "viewer", "existing": False})
        pending = self.call("GET", "team/invitations", token=self.owner)
        self.assertEqual(pending[0]["status"], "sent")
        self.assertNotIn(link["token"], str(pending))
        with self.service.store.connection() as db:
            self.assertNotIn(link["token"], " ".join(db.iterdump()))

        data = {
            "email": "wrong@example.com",
            "password": "a test password",
            "invitation": link["token"],
        }
        self.call("POST", "auth/signup", data, "", 404)
        self.signup("wrong@example.com")
        data["email"] = "Member@example.com"
        self.call("POST", "auth/signup", data | {"organization": "Extra"}, "", 422)
        member = self.call("POST", "auth/signup", data, "", 201)["token"]
        self.call("POST", "auth/invitation", invitation, "", 404)
        self.call("POST", "auth/login", data, "", 404)
        self.assertEqual(self.call("GET", "team/invitations", token=self.owner), [])
        session = self.call("GET", "auth/session", token=member)
        self.assertEqual(session["role"], "viewer")
        self.assertEqual(len(session["organizations"]), 1)
        for path in ("team", "team/invitations", "keys", "webhooks", "planners"):
            self.call("GET", path, token=member, expected=403)

    def test_existing_member_recipient_login_and_workspace_fallback_after_removal(self):
        email = "member@example.com"
        home = self.signup(email)
        old = self.call("GET", "auth/session", token=home)
        link = self.invite("editor")
        login = {"email": email, "password": "a test password"}
        self.call("POST", "team/accept", {"token": link["token"]}, self.owner, 404)
        accepted = self.call("POST", "auth/login", login | {"invitation": link["token"]}, "")
        self.assertNotEqual(accepted["organization"], old["org"])
        self.assertEqual(
            self.call("POST", "auth/login", login, "")["organization"], accepted["organization"]
        )
        self.call("GET", "team", token=accepted["token"], expected=403)
        self.call("DELETE", "team/" + old["user"], token=self.owner)
        self.call("GET", "auth/session", token=accepted["token"], expected=401)
        self.assertEqual(self.call("POST", "auth/login", login, "")["organization"], old["org"])
        self.call("POST", "auth/login", login | {"organization": accepted["organization"]}, "", 403)

    def test_invitation_expiry_and_delivery_failures(self):
        sent = self.invite()
        self.now += timedelta(hours=24)
        self.call("POST", "auth/invitation", {"token": sent["token"]}, "", 404)
        owner = self.signup("other@example.com")
        body = {"email": "member@example.com", "role": "viewer"}
        link = self.call("POST", "team/invitations", body, owner, 201)
        self.call("POST", "team/invitations", body, owner, 409)

        def fail(*args, **kwargs):
            raise OSError("private failure details")

        for delay in (0, 30, 60):
            self.now += timedelta(seconds=delay)
            with self.assertLogs("alken_api.reset_mail") as log:
                reset_mail.send_invitation(self.service, fail)
            self.assertNotIn("private failure details", str(log.output))
        status = self.call("GET", "team/invitations", token=owner)
        self.assertEqual(status[0]["status"], "failed")
        self.call("DELETE", "team/invitations/" + link["id"], token=owner)
        self.assertFalse(reset_mail.send_invitation(self.service, fail))
        self.app = application(self.service)
        self.call("POST", "team/invitations", body, owner, 503)

    def test_api_key_permissions_expiry_and_publication(self):
        signer = ReplayKey()
        self.service.signer = (signer.ss58_address, lambda data: bytes.fromhex(sign(signer, data)))
        asset = self.call("POST", "assets", SPEC, self.owner, 201)["id"]
        path = f"assets/{asset}/inputs/{DAY}/{DA}"
        read = self.call("POST", "keys", {"name": "Billing", "expires_in_days": 1}, self.owner, 201)
        self.assertEqual(read["scope"], "read")
        key = read["key"]
        self.call("GET", "assets", token=key)
        self.call("GET", path, token=key, expected=403)
        self.call("PUT", path, INPUT, key, 403)
        self.call("POST", "assets", SPEC, key, 403)
        for params in (
            {"scope": "publish"},
            {"expires_in_days": 0},
            {"expires_in_days": True},
            {"expires_in_days": 366},
        ):
            self.call("POST", "keys", {"name": "Invalid"} | params, self.owner, 422)
        creds = [
            self.call("POST", "keys", {"name": scope, "scope": scope}, self.owner, 201)["key"]
            for scope in ("schedule", "manage")
        ]
        schedule, manage = creds
        self.call("POST", "assets", SPEC, schedule, 403)
        self.call("PUT", f"assets/{asset}/planner-access/{DA}", {"planners": []}, schedule, 403)
        self.call("GET", "webhooks", token=schedule, expected=403)
        self.call("POST", "assets", SPEC, manage, 201)
        editor = self.call(
            "POST",
            "auth/signup",
            {
                "email": "member@example.com",
                "password": "a test password",
                "invitation": self.invite("editor")["token"],
            },
            "",
            201,
        )["token"]
        public = {**INPUT, "visibility": "public", "consent": PUBLIC_CONSENT}
        for token in (*creds, editor):
            self.call("PUT", path, public, token, 403)
        manual = {**INPUT, "authorized_planners": ["unapproved"]}
        self.call("PUT", path, manual, schedule, 403)
        self.call(
            "PUT",
            f"assets/{asset}/recurrences/{DA}",
            {"start": DAY, "inputs": manual},
            schedule,
            403,
        )
        private = self.call("PUT", path, INPUT, schedule)
        detail = self.call("GET", "jobs/" + private["job"], token=key)
        self.assertNotIn("inputs", detail)
        previous = self.call("GET", path, token=schedule)["current"]
        published = self.call(
            "PUT", path, public | {"expected_revision": previous["revision"]}, self.owner
        )
        for token in (*creds, editor):
            self.call(
                "PUT", path, {**INPUT, "expected_revision": published["input_revision"]}, token, 403
            )
        self.now += timedelta(days=1)
        self.call("GET", "assets", token=key, expected=401)
        self.call("GET", "assets", token=schedule)

    def test_preexisting_credentials_retain_operating_access(self):
        org = self.call("GET", "auth/session", token=self.owner)["org"]
        legacy = self.service.issue_key("customer", org)
        with self.service.store.connection(write=True) as db:
            db.execute(
                "INSERT INTO access_keys VALUES(?,?,?,?,?)",
                (
                    "old",
                    accounts.fingerprint(legacy),
                    org,
                    "Import",
                    self.service.now(),
                ),
            )
        key = self.call("GET", "keys", token=self.owner)[0]
        self.assertEqual(key["scope"], "manage")
        self.assertIsNone(key["expires"])
        self.now += timedelta(days=400)
        self.call("POST", "assets", SPEC, legacy, 201)
        self.call("GET", "assets", token=self.key)
