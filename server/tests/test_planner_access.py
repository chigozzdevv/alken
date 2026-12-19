import io
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from alken.chain.signing import ReplayKey
from alken.markets import Archive
from alken.rounds import for_market
from alken_api import CustomerService
from alken_api.access import approved_planners
from alken_api.http import application
from alken_api.replay import LoadReplay
from alken_api.validation import PUBLIC_CONSENT
from ranking_helpers import qualified
from test_customer_service import DA, DAY, INPUT, RT, SPEC
from test_workspace import invite_member

AUTOMATIC = {**INPUT, "planner_selection": "automatic"}


class PlannerAccessTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.commit = for_market(DAY, "caiso", DA).commit_at
        self.now = self.commit - timedelta(seconds=90)
        self.path = Path(temporary.name) / "registry.sqlite"
        self.service = CustomerService(self.path, clock=lambda: self.now)
        archive = Archive(self.path.with_name("market.sqlite"))
        self.app = application(self.service, replay=LoadReplay(archive), reset_enabled=True)
        self.key = self.service.issue_key("customer", "org")
        self.asset = self.service.register_asset("org", SPEC)["id"]
        self.access = f"assets/{self.asset}/planner-access/{DA}"
        self.request = f"assets/{self.asset}/inputs/{DAY}/{DA}"
        self.recurrence = f"assets/{self.asset}/recurrences/{DA}"
        self.planner = ReplayKey().ss58_address
        self.grant = {"planners": [self.planner]}

    def call(self, method, path, body=None, *, token=None, expected=200):
        raw = json.dumps(body).encode() if body is not None else b""
        url = urlsplit(path)
        env = {
            "PATH_INFO": "/v1/" + url.path,
            "QUERY_STRING": url.query,
            "REQUEST_METHOD": method,
            "HTTP_X_API_KEY": token if token is not None else self.key,
            "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": str(len(raw)),
            "wsgi.input": io.BytesIO(raw),
        }
        status = []
        out = self.app(env, lambda code, headers: status.append(int(code[:3])))
        self.assertEqual(status, [expected], (path, out))
        return json.loads(b"".join(out))

    def publish(self, *keys):
        self.service.publish_ranking(
            DA,
            "caiso",
            "storage",
            [qualified(key, self.service.now()) for key in keys],
            reference=f"rank-{self.service.now()}",
        )
        for key in keys:
            self.service.set_available(key, True, lease_seconds=240)

    def test_explicit_pool_is_fixed_scoped_and_revocable(self):
        self.assertEqual(self.call("GET", self.access), {"planners": []})
        self.call("PUT", self.access, self.grant, expected=409)
        self.publish(self.planner)
        self.assertEqual(self.call("PUT", self.access, self.grant), self.grant)
        self.call("PUT", self.access, self.grant)
        self.call("PUT", f"assets/{self.asset}/planner-access/{RT}", self.grant, expected=409)
        self.call("GET", f"assets/{self.asset}/planner-access/invalid", expected=422)
        other = self.service.register_asset("org", SPEC)["id"]
        self.assertEqual(self.call("GET", f"assets/{other}/planner-access/{DA}"), {"planners": []})
        self.now += timedelta(seconds=1)
        second = ReplayKey().ss58_address
        self.publish(self.planner, second)
        self.assertEqual(self.call("GET", self.access), self.grant)
        self.call("PUT", self.access, {"planners": [second]})
        self.assertEqual(self.call("GET", self.access), {"planners": [second]})
        self.call("DELETE", self.access)
        self.call("DELETE", self.access)
        self.assertEqual(self.call("GET", self.access), {"planners": []})
        with self.service.store.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM planner_access").fetchone()[0], 3)
            self.assertEqual(
                approved_planners(db, self.asset, DA, self.service.now()), {self.planner}
            )
            self.assertEqual(approved_planners(db, self.asset, DA, self.commit.timestamp()), set())

    def test_revoked_before_commit_blocks_recurring_assignment(self):
        self.publish(self.planner)
        self.call("PUT", self.access, self.grant)
        inputs = {**AUTOMATIC, "max_loss_per_mw": "2.50", "risk_preference": "conservative"}
        self.call("PUT", self.recurrence, {"start": DAY, "inputs": inputs})
        jobs = self.call("GET", "jobs?from=" + DAY + "&to=" + DAY)
        self.assertEqual(self.call("GET", "jobs/" + jobs[0]["job"])["inputs"], inputs)
        self.now = self.commit - timedelta(seconds=1)
        self.call("DELETE", self.access)
        self.now = self.commit
        self.assertEqual(self.service.private_jobs(self.planner), [])

    def test_saved_consent_does_not_override_downside_limits(self):
        self.service.publish_ranking(
            DA,
            "caiso",
            "storage",
            [qualified(self.planner, self.service.now(), worst_loss_per_mw="60")],
            reference="loss-history",
        )
        self.service.set_available(self.planner, True, lease_seconds=240)
        self.assertEqual(self.call("GET", "planners?risk_preference=conservative"), [])
        self.assertEqual(self.call("GET", "planners?max_loss_per_mw=59.99"), [])
        groups = self.call("GET", "planners?max_loss_per_mw=60")
        self.assertEqual([s["hotkey"] for s in groups[0]["scores"]], [self.planner])
        self.call("PUT", self.access, self.grant)
        self.call("PUT", self.request, {**AUTOMATIC, "max_loss_per_mw": "59.99"})
        self.now = self.commit
        self.assertEqual(self.service.private_jobs(self.planner), [])

    def test_withdrawal_does_not_require_planners_to_remain_online(self):
        second = ReplayKey().ss58_address
        self.publish(self.planner, second)
        both = {"planners": [self.planner, second]}
        self.call("PUT", self.access, both)
        self.now += timedelta(seconds=1)
        for planner in both["planners"]:
            self.service.set_available(planner, False)
        self.assertEqual(self.call("PUT", self.access, self.grant), self.grant)
        self.call("PUT", self.access, both, expected=409)
        self.assertEqual(self.call("DELETE", self.access), {"planners": []})

    def test_recovery_uses_precommit_approvals(self):
        self.publish(self.planner)
        self.call("PUT", self.access, self.grant)
        job = self.call("PUT", self.request, AUTOMATIC)
        self.now = self.commit
        self.call("DELETE", self.access)
        self.now += timedelta(seconds=10)
        restarted = CustomerService(self.path, clock=lambda: self.now)
        assigned = restarted.private_jobs(self.planner)
        self.assertEqual([x["job"] for x in assigned], [job["job"]])
        self.assertNotIn("planner_selection", assigned[0]["scenario"])
        self.assertEqual(self.call("GET", self.access), {"planners": []})

    def test_grant_at_commit_cannot_authorize_existing_request(self):
        self.publish(self.planner)
        self.call("PUT", self.request, AUTOMATIC)
        self.now = self.commit
        self.call("PUT", self.access, self.grant)
        self.assertEqual(self.service.private_jobs(self.planner), [])

    def test_empty_custom_list_never_inherits_saved_pool(self):
        self.publish(self.planner)
        self.call("PUT", self.access, self.grant)
        self.call("PUT", self.request, {**INPUT, "authorized_planners": []})
        self.now = self.commit
        self.assertEqual(self.service.private_jobs(self.planner), [])

    def test_stop_asset_clears_grants(self):
        self.publish(self.planner)
        self.call("PUT", self.access, self.grant)
        self.call("DELETE", f"assets/{self.asset}")
        self.call("DELETE", f"assets/{self.asset}")
        self.assertEqual(self.call("GET", self.access), {"planners": []})
        self.call("PUT", self.access, self.grant, expected=409)

    def test_invalid_approval_does_not_modify_existing_pool(self):
        self.publish(self.planner)
        self.call("PUT", self.access, self.grant)
        for planners in [
            True,
            None,
            self.planner,
            [1],
            [""],
            [[]],
            [self.planner] * 2,
            ["x" * 129],
        ]:
            self.call("PUT", self.access, {"planners": planners}, expected=422)
        self.call("PUT", self.access, {**self.grant, "extra": 1}, expected=422)
        self.call("PUT", self.access, {"planners": [ReplayKey().ss58_address]}, expected=409)
        self.assertEqual(self.call("GET", self.access), self.grant)

    def test_no_foreign_or_planner_access(self):
        for token in (
            self.service.issue_key("customer", "other"),
            self.service.issue_key("planner", self.planner),
        ):
            self.call("GET", self.access, token=token, expected=404)
            self.call("PUT", self.access, self.grant, token=token, expected=404)
            self.call("DELETE", self.access, token=token, expected=404)
        self.call("GET", self.access, token="", expected=401)

    def test_only_editors_and_owner_can_change_approvals(self):
        def signup(name):
            result = self.call(
                "POST",
                "auth/signup",
                {
                    "email": name + "@example.com",
                    "password": "a test password",
                    "organization": name,
                },
                expected=201,
            )
            return result["token"]

        self.publish(self.planner)
        self.key = signup("owner")
        asset = self.call("POST", "assets", SPEC, expected=201)["id"]
        path = f"assets/{asset}/planner-access/{DA}"
        members = {}
        for role in ("viewer", "editor"):
            invite = invite_member(self, role + "@example.com", role)
            members[role] = self.call(
                "POST", "team/accept", {"token": invite["token"]}, token=signup(role)
            )["token"]
        self.call("PUT", path, self.grant, token=members["editor"])
        self.call("GET", path, token=members["viewer"], expected=403)
        self.assertEqual(self.call("GET", path, token=members["editor"]), self.grant)
        self.call("PUT", path, {"planners": []}, token=members["viewer"], expected=403)
        self.call("DELETE", path, token=members["viewer"], expected=403)
        self.assertEqual(self.call("DELETE", path), {"planners": []})

    def test_risk_and_selection_validation(self):
        for options in (
            {"planner_selection": "custom"},
            {"planner_selection": None},
            {"planner_selection": "automatic", "authorized_planners": []},
            {"risk_preference": "Balanced"},
            {"risk_preference": None},
            *({"max_loss_per_mw": x} for x in (None, True, -0.1, "", "NaN", "1_000", "1e99")),
        ):
            inputs = {**INPUT, **options}
            self.call("PUT", self.request, inputs, expected=422)
            self.call("PUT", self.recurrence, {"start": DAY, "inputs": inputs}, expected=422)
        owner = self.call(
            "POST",
            "auth/signup",
            {"email": "owner@example.com", "password": "a test password", "organization": "Plant"},
            expected=201,
        )["token"]
        asset = self.call("POST", "assets", SPEC, token=owner, expected=201)["id"]
        for options in (
            {"risk_preference": "balanced"},
            {"max_loss_per_mw": 0},
            {"planner_selection": "automatic"},
            {"authorized_planners": []},
        ):
            inputs = {**INPUT, **options}
            self.call(
                "PUT",
                f"assets/{asset}/inputs/{DAY}/{DA}",
                {**inputs, "visibility": "public", "consent": PUBLIC_CONSENT},
                token=owner,
                expected=422,
            )
            self.call(
                "POST",
                "replay/assets",
                {"day": DAY, "mechanism": DA, "spec": SPEC, "inputs": inputs},
                expected=422,
            )
        for params in (
            "risk_preference=none",
            "max_loss_per_mw=-1",
            "max_loss_per_mw=",
            "max_loss_per_mw=1&max_loss_per_mw=2",
            "unknown=1",
        ):
            self.call("GET", "planners?" + params, expected=422)
        revision = None
        for preference in ("balanced", "conservative", "aggressive"):
            self.call("GET", f"planners?risk_preference={preference}&max_loss_per_mw=0")
            revision = self.call(
                "PUT",
                self.request,
                {
                    **AUTOMATIC,
                    "risk_preference": preference,
                    "max_loss_per_mw": 0,
                    "expected_revision": revision,
                },
            )["input_revision"]
