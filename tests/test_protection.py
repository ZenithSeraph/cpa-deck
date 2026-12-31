"""Standalone Credit protection uses Keeper observations and loopback CPA only."""

from contextlib import closing
from dataclasses import replace
from email.message import Message
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import time
from unittest import TestCase
from unittest.mock import patch

from cpa_deck.cpa_api import CREDENTIALS
from cpa_deck.managed import codex_quota_guard as guard
from cpa_deck.protection import Check
from cpa_deck.service import Service
from tests.support import MEMBER, OWNER, site
from tests.test_issuance import PREFIX, edit


class ProtectionTests(TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        db = self.enterContext(closing(sqlite3.connect(Path(tmp) / "accounts")))
        self.db = db
        self.index = "abcd1234aa001122"
        self.file = dict(
            name="example.json",
            auth_index=self.index,
            provider="codex",
            disabled=False,
            modtime="revision-1",
            source="file",
            account_type="oauth",
            id_token={"chatgpt_account_id": "example"},
        )
        db.execute(
            "CREATE TABLE usage_identities(identity,type,auth_type_name,disabled,is_deleted,file_name,account_id)"
        )
        db.execute(
            "INSERT INTO usage_identities VALUES(?,'codex','oauth',0,0,?,'example')",
            (self.index, self.file["name"]),
        )
        db.commit()
        self.actions = []
        self.calls = []
        self.used = 100
        self.status = "completed"
        self.task_index = self.index
        self.offset = 0
        self.enterContext(patch("cpa_deck.metrics.exchange", self.keeper))
        self.site = self.enterContext(
            site(
                keeper_db=Path(tmp) / "accounts",
                keeper_port=8320,
                keeper_secret="test",
                upstream=True,
                keeper_refresh=True,
                quota_guard=True,
            )
        )

    def service(self):
        service = Service(self.site.cfg)
        self.addCleanup(service.shutdown)
        service.enable_protection()
        self.enterContext(patch.object(service.native["spruce"], "call", self.cpa))
        return service.protection["spruce"]

    def keeper(self, port, path, headers, method, body):
        route = path.removeprefix("/api/v1/")
        self.calls.append(route)
        cookie = Message()
        cookie.add_header("Set-Cookie", "session=test")
        if route in ("auth/login", "auth/logout"):
            return {}, cookie
        if route == "quota/refresh":
            self.assertEqual(body["auth_indexes"], [self.index])
            return {"tasks": [dict(authIndex=self.index)]}, cookie
        if route == "quota/refresh/" + self.index:
            self.assertEqual(method, "GET")
            return dict(authIndex=self.task_index, status=self.status), cookie
        self.assertEqual(route, "quota/cache")
        row = dict(
            key="rate_limit.primary_window",
            windowSeconds=604800,
            usedPercent=self.used,
            allowed=True,
            limitReached=False,
        )
        item = dict(
            auth_index=self.index,
            refreshed_at=time.time() + self.offset,
            status="completed",
            quota={"quota": [row], "subscription": {"plan": "pro"}},
        )
        return dict(items=[item]), cookie

    def cpa(self, path, method="GET", body=None):
        if method == "GET":
            self.assertIn(path, (CREDENTIALS, CREDENTIALS + "?auth_index=" + self.index))
            return dict(files=[dict(self.file)]), {}
        self.assertEqual((method, path), ("PATCH", CREDENTIALS + "/status"))
        self.assertEqual(
            body,
            dict(auth_index=self.index, name=self.file["name"], disabled=not self.file["disabled"]),
        )
        self.actions.append(body["disabled"])
        self.file.update(
            disabled=body["disabled"], modtime="revision-" + str(len(self.actions) + 1)
        )
        return dict(status="ok", disabled=body["disabled"]), {}

    def change(self, owner, action="enable"):
        cmd = dict(
            pool=self.site.a.number, action=action, expectedVersion=owner.policy()["version"]
        )
        result, code = owner.configure(OWNER, cmd, lambda: OWNER)
        self.assertEqual(code, 200)
        return result

    def test_signed_access_and_current_policy_required(self):
        s = self.site
        edit(s)
        route = PREFIX + "quota/guard"

        def policy():
            return s.data(PREFIX + "status", MEMBER)["cliproxyStacks"][0]

        self.assertNotIn("quotaGuard", policy())
        self.assertFalse(s.data("/ops-access", MEMBER)["pools"][0]["quotaGuard"])
        cmd = dict(pool=s.a.number, action="enable", expectedVersion="invalid")
        self.assertEqual(s.request(route, MEMBER, cmd).status_code, 403)
        self.assertEqual(s.request("/ops-pool-api/ocean/quota/guard", MEMBER, cmd).status_code, 404)
        edit(s, "advanced", "Set")
        self.assertTrue(s.data("/ops-access", MEMBER)["pools"][0]["quotaGuard"])
        self.assertFalse(policy()["quotaGuard"]["enabled"])
        cmd.update(expectedVersion=policy()["quotaGuard"]["version"])
        self.assertTrue(s.data(route, MEMBER, cmd)["guard"]["enabled"])
        self.assertEqual(s.request(route, MEMBER, cmd).status_code, 409)
        cmd.update(action="disable-resume", expectedVersion=policy()["quotaGuard"]["version"])
        self.assertEqual(s.request(route, MEMBER, cmd).status_code, 403)
        self.assertEqual(
            s.request(route, MEMBER, dict(cmd, action="disable-wait")).status_code, 403
        )
        edit(s, "lead", "Set")
        self.assertFalse(
            s.data(route, MEMBER, dict(cmd, action="disable-wait"))["guard"]["enabled"]
        )
        edit(s, "daily", "Set")
        self.assertNotIn("quotaGuard", policy())
        self.assertNotIn("quota/refresh", self.calls)

    def test_guard_visibility_rebinds_only_the_pool_with_an_overlay(self):
        s = self.site
        url = PREFIX + "status?compact=2"
        edit(s, "advanced")
        first = s.data(url, MEMBER)
        self.assertIn("quotaGuard", first["cliproxyStacks"][0])
        poll = url + "&since=" + first["snapshotId"]
        self.assertTrue(s.data(poll, MEMBER)["unchanged"])
        edit(s, "daily", "Set")
        revoked = s.data(poll, MEMBER)
        self.assertNotIn("quotaGuard", revoked["cliproxyStacks"][0])
        self.assertNotEqual(first["snapshotId"], revoked["snapshotId"])
        edit(s, "advanced", "Set")
        restored = s.data(url + "&since=" + revoked["snapshotId"], MEMBER)
        policy = restored["cliproxyStacks"][0]["quotaGuard"]
        self.assertFalse(policy["enabled"])
        s.data(
            PREFIX + "quota/guard",
            MEMBER,
            dict(pool=s.a.number, action="enable", expectedVersion=policy["version"]),
        )
        changed = s.data(url + "&since=" + restored["snapshotId"], MEMBER)
        self.assertTrue(changed["cliproxyStacks"][0]["quotaGuard"]["enabled"])
        self.assertEqual(changed["accessRevision"], restored["accessRevision"])
        self.assertNotEqual(changed["snapshotId"], restored["snapshotId"])

    def test_disabled_by_default_then_exact_pause_resume_even_after_restart(self):
        owner = self.service()
        self.assertIsNone(owner.start())
        Check(owner, None).run()
        self.assertEqual(self.calls, [])
        self.change(owner)
        Check(owner, None).run()
        self.assertEqual(self.actions, [True])
        self.assertEqual(owner.policy()["paused"], 1)
        self.assertIsNone(owner.start())
        self.assertTrue(
            next(iter(owner.service.reset_client(self.site.a).rows().values()))["autoPaused"]
        )
        owner.service.shutdown()
        self.db.execute("UPDATE usage_identities SET disabled=1")
        self.db.commit()
        self.used = 5
        owner = self.service()
        self.change(owner, "disable-wait")
        self.assertFalse(owner.policy()["enabled"])
        with patch("time.time", return_value=time.time() + 60):
            Check(owner, None).run()
        self.assertEqual(self.actions, [True, False])
        self.assertEqual(owner.policy()["paused"], 0)
        self.assertEqual(self.calls.count("quota/refresh"), 2)
        self.assertEqual(self.calls.count("auth/logout"), 2)
        Check(owner, None).run()
        self.assertEqual(self.calls.count("quota/refresh"), 2)

    def test_failed_keeper_replies_neither_pause_nor_resume(self):
        owner = self.service()
        self.change(owner)
        task = "quota/refresh/" + self.index

        def simulate(*args):
            payload, headers = self.keeper(*args)
            if self.calls[-1] == route:
                target = payload[nested][0] if nested else payload
                target.update(flags)
            return payload, headers

        for paused in (False, True):
            if paused:
                Check(owner, None).run()
                self.assertEqual(self.actions, [True])
                self.db.execute("UPDATE usage_identities SET disabled=1")
                self.db.commit()
                self.used = 5
            for route, nested in (
                ("quota/refresh", None),
                ("quota/refresh", "tasks"),
                (task, None),
                ("quota/cache", None),
                ("quota/cache", "items"),
            ):
                for flags in (dict(success=False), dict(status=503), dict(status="503")):
                    with (
                        self.subTest(paused=paused, route=route, nested=nested, flags=flags),
                        patch("cpa_deck.metrics.exchange", simulate),
                    ):
                        owner.service.keeper["spruce"].retry = 0
                        self.calls.clear()
                        Check(owner, None).run()
                        self.assertIn(route, self.calls)
                        self.assertTrue(owner.failed)
                        self.assertEqual(self.actions, [True] if paused else [])
                        self.assertEqual(owner.policy()["paused"], int(paused))
            owner.service.keeper["spruce"].retry = 0
        with patch("time.time", return_value=time.time() + 60):
            Check(owner, None).run()
        self.assertEqual(self.actions, [True, False])

    def test_manual_resume_requires_a_matching_finalized_marker(self):
        owner = self.service()
        self.change(owner)
        Check(owner, None).run()
        result = self.change(owner, "disable-resume")
        self.assertEqual((result["resumed"], result["unconfirmed"]), (1, 0))
        self.assertEqual(self.actions, [True, False])
        self.change(owner)
        Check(owner, None).run()
        self.file["modtime"] = "out-of-band"
        result = self.change(owner, "disable-resume")
        self.assertEqual((result["resumed"], result["unconfirmed"]), (0, 1))
        self.assertEqual(self.actions, [True, False, True])

    def test_bad_observations_manual_disable_and_conflicting_identity_do_nothing(self):
        owner = self.service()
        self.change(owner)
        for number, status, target, offset in (
            (100, "failed", self.index, 0),
            (100, "completed", "other", 0),
            (100, "completed", self.index, -60),
            (100, "completed", self.index, 10),
            ("100", "completed", self.index, 0),
        ):
            self.used, self.status, self.task_index, self.offset = number, status, target, offset
            Check(owner, None).run()
            self.assertTrue(owner.failed)
        self.assertEqual(self.actions, [])
        self.file["disabled"] = True
        self.used = 100
        Check(owner, None).run()
        self.assertEqual(guard.pauses(owner.cfg), {})
        self.file["disabled"] = False
        self.db.execute("INSERT INTO usage_identities SELECT * FROM usage_identities")
        self.db.commit()
        self.calls.clear()
        Check(owner, None).run()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.actions, [])

    def test_disabled_option_retains_ownership_but_does_not_schedule(self):
        owner = self.service()
        self.change(owner)
        Check(owner, None).run()
        owner.service.shutdown()
        s = self.site
        pool = replace(s.a, quota_guard=False)
        service = Service(replace(s.cfg, pools={pool.id: pool}))
        self.addCleanup(service.shutdown)
        service.enable_protection()
        self.assertFalse(service.protection)
        with (
            self.assertRaises(guard.ProtectedAccount),
            guard.delegated_edit(service.guard_configs[pool.id], [self.index]),
        ):
            self.fail("editor reached a protected account")
        self.assertEqual(self.actions, [True])

    def test_manual_refresh_and_policy_change_during_verification(self):
        owner = self.service()
        service = owner.service
        pool = self.site.a
        body, code = service.refresh_quota(OWNER, pool.id, {"pool": pool.number}, lambda: OWNER)
        self.assertEqual((body["refreshStatus"], code), ("queued", 202))
        self.assertNotIn("quota/cache", self.calls)
        self.assertIsNone(owner.start())
        self.change(owner)
        for mode in ("revoke", "timeout"):
            current = True
            checkup = Check(owner, lambda: current)

            def change(action, target):
                nonlocal current
                if action == "list":
                    if mode == "timeout":
                        checkup.deadline = 0
                    else:
                        current = False
                return request(action, target)

            request = owner.request
            with patch.object(owner, "request", change):
                checkup.run()
            self.assertTrue(owner.failed)
            self.assertEqual(self.actions, [])
            self.assertEqual(owner.policy()["paused"], 0)
        self.assertEqual(self.calls.count("quota/refresh"), 3)

    def test_busy_or_cancelled_worker_releases_both_slots(self):
        owner = self.service()
        self.change(owner)
        with owner.service.guard_slots, owner.service.guard_slots:
            self.assertIsNone(owner.start())
        from concurrent.futures import Future

        task = Future()
        with patch.object(owner.service.workers, "submit", return_value=task):
            receipt = owner.start()
            self.assertTrue(task.cancel())
            self.assertEqual(receipt.result(1), {})
        with patch.object(owner.service.workers, "submit", side_effect=RuntimeError):
            self.assertIsNone(owner.start())
        self.assertFalse(owner.busy.locked())
        self.assertEqual(self.calls, [])

    def test_revoked_before_pause_never_owns_a_later_manual_disable(self):
        owner = self.service()
        self.change(owner)
        allowed = True
        reads = 0

        def revoke_after_list(action, target):
            nonlocal allowed, reads
            self.assertEqual(action, "list")
            if reads:
                raise OSError("readback unavailable")
            reads += 1
            allowed = False
            return request(action, target)

        request = owner.request
        with patch.object(owner, "request", revoke_after_list):
            Check(owner, lambda: allowed).run()
        self.assertTrue(owner.failed)
        self.assertEqual(reads, 1)
        self.assertEqual(self.actions, [])
        self.assertEqual(guard.pauses(owner.cfg), {})
        self.manual_disable_and_recheck(owner, int(time.time()) + 9)
        self.assertEqual(self.actions, [])

    def manual_disable_and_recheck(self, owner, when):
        owner.service.shutdown()
        self.file.update(
            disabled=True, modtime=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when))
        )
        self.db.execute("UPDATE usage_identities SET disabled=1")
        self.db.commit()
        self.used = 1
        owner = self.service()
        with patch("time.time", return_value=when + 90):
            Check(owner, None).run()
        self.assertTrue(self.file["disabled"])
        self.assertEqual(owner.policy()["paused"], 0)

    def test_only_a_new_credential_version_can_establish_ownership(self):
        owner = self.service()
        self.change(owner)
        request = owner.request

        def stale(action, target):
            response = request(action, target)
            if self.actions and action == "list":
                return dict(files=[dict(self.file, modtime=version)])
            return response

        for version in ("revision-1", " \t", 1, True, "revision-1 ", "\n", "unconfirmed:pause"):
            with self.subTest(version=version):
                self.used = 100
                self.actions.clear()
                self.file.update(disabled=False, modtime="revision-1")
                with patch.object(owner, "request", stale):
                    Check(owner, None).run()
                self.assertEqual(self.actions, [True])
                self.assert_pause_stays_unconfirmed(owner)

    def test_invalid_credential_version_cannot_authorize_a_write(self):
        owner = self.service()
        self.change(owner)
        for version in ("", " ", "\t", True, 1, "rev\n1", "rev1 ", None):
            with self.subTest(version=version):
                self.file["modtime"] = version
                Check(owner, None).run()
                self.assertTrue(owner.failed)
                self.assertEqual(self.actions, [])
                self.assertEqual(guard.pauses(owner.cfg), {})

    def test_incomplete_credential_catalog_is_never_actionable(self):
        from unittest.mock import Mock

        from cpa_deck import banked
        from cpa_deck.managed import deck_upstream

        owner = self.service()
        self.change(owner)
        request = owner.request

        def incomplete(action, target):
            self.assertEqual(action, "list")
            return dict(request(action, target), **flags)

        for flags in (
            dict(success=False),
            dict(status="pending"),
            dict(total=True),
            dict(total=2),
            dict(has_more=True),
        ):
            with self.subTest(flags=flags):
                response = dict(files=[self.file], **flags)
                with patch.object(owner, "request", incomplete):
                    Check(owner, None).run()
                self.assertEqual(self.actions, [])
                with self.assertRaises(banked.Refused):
                    banked.credentials(owner.cfg, lambda *args: response)
                access = Mock(spec=deck_upstream.Access)
                access.read.return_value = response
                with self.assertRaises(deck_upstream.Refused):
                    deck_upstream._accounts(access)

    def test_only_final_matching_readback_establishes_pause_ownership(self):
        owner = self.service()
        self.change(owner)
        request = owner.request

        def unresolved(action, target):
            response = request(action, target)
            if self.actions and action == "list":
                return dict(response, **overrides)
            return response

        for overrides in (dict(status="pending"), dict(total=True), dict(has_more=True)):
            with self.subTest(overrides=overrides):
                self.used = 100
                self.actions.clear()
                self.file.update(disabled=False, modtime="revision-1")
                with patch.object(owner, "request", unresolved):
                    Check(owner, None).run()
                self.assert_pause_stays_unconfirmed(owner)

    def assert_pause_stays_unconfirmed(self, owner):
        self.assertTrue(owner.failed)
        self.assertEqual(owner.policy()["paused"], 1)
        self.used = 5
        with patch("time.time", return_value=time.time() + 90):
            Check(owner, None).run()
        self.assertTrue(self.file["disabled"])
        self.assertEqual(self.actions, [True])
        self.assertEqual(owner.policy()["paused"], 0)

    def test_pending_reply_cannot_claim_a_concurrent_manual_disable(self):
        owner = self.service()
        self.change(owner)
        request = owner.request
        writes = []

        def concurrent(action, target):
            if action != "status":
                return request(action, target)
            writes.append(target["disabled"])
            self.file.update(disabled=True, modtime="other-operator")
            return dict(status="queued", disabled=True)

        with patch.object(owner, "request", concurrent):
            Check(owner, None).run()
        self.assertTrue(owner.failed)
        self.assertEqual(writes, [True])
        self.assertEqual(self.actions, [])
        self.used = 5
        with patch("time.time", return_value=time.time() + 90):
            Check(owner, None).run()
        self.assertEqual(self.actions, [])
        self.assertTrue(self.file["disabled"])
        self.assertEqual(owner.policy()["paused"], 0)

    def test_interrupted_pause_cannot_be_confirmed_by_the_clock(self):
        owner = self.service()
        self.change(owner)
        request = owner.request

        def interrupt(action, target):
            if action == "status":
                request(action, target)
                raise TimeoutError("write outcome unknown")
            if self.actions:
                raise OSError("readback unavailable")
            return request(action, target)

        with patch.object(owner, "request", interrupt):
            Check(owner, None).run()
        self.assertTrue(owner.failed)
        self.assertEqual(self.actions, [True])
        pending = guard.pauses(owner.cfg)[self.index]
        self.manual_disable_and_recheck(owner, pending["paused_at"] + 60)
        self.assertEqual(self.actions, [True])

    def test_contradictory_pause_cannot_authorize_recovery(self):
        owner = self.service()
        self.change(owner)
        request = owner.request

        def unexpected(action, target):
            value = request(action, target)
            return reply if action == "status" else value

        ack = dict(status="ok", disabled=True)
        for reply in (
            None,
            {},
            dict(ok=True),
            dict(disabled=True),
            dict(status="ok"),
            dict(ack, status="queued"),
            dict(ack, status="pending"),
            dict(ack, status="unknown"),
            dict(ack, status="failed"),
            dict(ack, error="rejected"),
            dict(ack, disabled=False),
            dict(ack, disabled=1),
            dict(ack, success=False),
            dict(ack, authIndex="other"),
            dict(ack, auth_index="other"),
            dict(ack, name="other.json"),
        ):
            with self.subTest(reply=reply):
                self.used = 100
                self.actions.clear()
                self.file.update(disabled=False, modtime="revision-1")
                with patch.object(owner, "request", unexpected):
                    Check(owner, None).run()
                self.assertEqual(self.actions, [True])
                self.assert_pause_stays_unconfirmed(owner)

    def test_legacy_pending_pause_cannot_claim_a_manual_disable(self):
        owner = self.service()
        self.change(owner)
        now = int(time.time())
        row = dict(identity=self.index, account_id="example", file_name=self.file["name"])
        guard._record(owner.cfg, row, {604800}, now)
        guard._version(owner.cfg, row, "")
        self.manual_disable_and_recheck(owner, now)
        self.assertEqual(self.actions, [])

    def test_pending_check_is_shared_and_invalidated_when_the_pool_changes(self):
        owner = self.service()
        self.change(owner)
        held, released = threading.Event(), threading.Event()

        def hold(*args):
            if args[1].endswith("/" + self.index):
                held.set()
                self.assertTrue(released.wait(4))
            return self.keeper(*args)

        with patch("cpa_deck.metrics.exchange", hold):
            try:
                job = owner.start()
                self.assertEqual(job.result(3)["acknowledged"], 1)
                self.assertTrue(held.wait(3))
                self.assertIsNone(owner.start(lambda: True))
                owner.service.directory_generation = "disabled-and-enabled"
            finally:
                released.set()
            self.assertTrue(owner.busy.acquire(timeout=3))
            owner.busy.release()
        self.assertEqual(self.actions, [])
        self.assertEqual(self.calls.count("quota/refresh"), 1)
        self.assertEqual(self.calls.count("auth/logout"), 1)
