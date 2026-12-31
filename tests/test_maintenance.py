"""Synthetic targets only. No third-party sessions, credits or running services."""

from contextlib import closing, nullcontext
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import os
import sqlite3
import time
import unittest
from unittest.mock import Mock, patch

from uuid import UUID
import json
from cpa_deck import banked
from cpa_deck.managed import maintenance as m, link_adapter as link, settings
from tests.managed_support import config_text


class BankedTests(unittest.TestCase):
    def setUp(self):
        self.pool = {"slug": "spruce", "id": "8317"}
        self.row = dict(
            auth_index="b" * 16,
            name="codex-one.json",
            source="file",
            provider="codex",
            account_type="oauth",
            disabled=False,
            runtime_only=False,
            modtime="rev1",
            id_token=dict(chatgpt_account_id="account_1", plan_type="pro"),
        )
        self.files = [self.row]
        self.credits = dict(
            available_count=2,
            credits=[
                dict(
                    id="late",
                    status="available",
                    reset_type="codex_rate_limits",
                    expires_at="2099-01-01T00:00:00Z",
                ),
                dict(
                    id="early",
                    status="available",
                    reset_type="codex_rate_limits",
                    expires_at="2098-01-01T00:00:00Z",
                ),
            ],
        )
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.client = banked.Resets(self.pool, self.call, lambda: self.conn, nullcontext())
        self.ref = next(iter(self.client.rows()))
        self.sent, self.cool = [], []
        self.code = "reset"
        self.restore = True

    def call(self, path, method, data):
        if path == banked.CREDENTIALS:
            self.assertEqual((method, data), ("GET", None))
            return {"files": self.files}
        self.assertEqual(method, "POST")
        if path == banked.COOLDOWN_RESET:
            self.cool.append(data)
            if not self.restore:
                raise TimeoutError
            return {"status": "ok", "auth_index": self.row["auth_index"]}
        self.assertEqual(path, banked.API_CALL)
        self.assertEqual(data["authIndex"], self.row["auth_index"])
        self.assertEqual(data["header"]["Authorization"], "Bearer $TOKEN$")
        self.assertEqual(data["header"]["Chatgpt-Account-Id"], "account_1")
        if data["method"] == "GET":
            self.assertEqual(data["url"], banked.CREDITS_URL)
            result = self.credits
        else:
            self.assertEqual(data["method"], "POST")
            self.assertEqual(data["url"], banked.CREDITS_URL + "/consume")
            self.sent.append(json.loads(data["data"]))
            if self.code is None:
                raise TimeoutError
            result = {"code": self.code}
        return {"status_code": 200, "body": json.dumps(result)}

    def request(self, data=None, actor="first", allowed=lambda: True):
        return self.client.redeem(data or dict(phase="preview", ref=self.ref), actor, allowed)

    def confirm(self, index=0):
        preview = self.request()
        self.assertEqual(preview["resetAvailable"], 2)
        self.assertEqual(preview["resetTicket"], preview["resetChoices"][0]["ticket"])
        for field in ("early", "late", "account_1", "codex-one.json", "b" * 16):
            self.assertNotIn(field, json.dumps(preview))
        return dict(phase="apply", ref=self.ref, ticket=preview["resetChoices"][index]["ticket"])

    def test_balance_query_has_no_ticket_and_does_not_consume(self):
        cmd = {"phase": "check", "ref": self.ref}
        for count in (0, 2):
            with patch.dict(self.credits, available_count=count, applicable_available_count=0):
                self.assertEqual(
                    self.request(cmd), dict(resetStatus="checked", resetAvailable=count)
                )
        with patch.dict(self.credits, available_count=False), self.assertRaises(banked.Refused):
            self.request(cmd)
        with self.assertRaisesRegex(banked.Refused, "invalid"):
            self.request(dict(cmd, ticket="fake"))
        self.assertFalse(self.sent or self.cool)

    def test_select_one_and_prevent_replay_across_workers(self):
        cmd = self.confirm(1)
        self.assertEqual(self.request(cmd), {"resetStatus": "reset"})
        self.client = banked.Resets(self.pool, self.call, lambda: self.conn, nullcontext())
        with self.assertRaisesRegex(banked.Refused, "recorded"):
            self.request(cmd)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["credit_id"], "late")
        self.assertEqual(UUID(self.sent[0]["redeem_request_id"]).version, 4)
        self.assertEqual(self.cool, [{"auth_index": self.row["auth_index"]}])
        self.assertNotIn("late", str(self.conn.execute("select * from deck_resets").fetchall()))

    def test_lost_response_is_not_replayed(self):
        self.code = None
        cmd = self.confirm()
        self.assertEqual(self.request(cmd)["resetStatus"], "unknown")
        with self.assertRaisesRegex(banked.Refused, "recorded"):
            self.request(self.confirm())
        self.assertEqual([item["credit_id"] for item in self.sent], ["early"])
        self.assertFalse(self.cool)

    def test_consumption_survives_local_failure(self):
        self.restore = False
        cmd = self.confirm()
        self.assertEqual(self.request(cmd)["resetStatus"], "recovery")
        with self.assertRaisesRegex(banked.Refused, "recorded"):
            self.request(cmd)
        self.assertEqual(len(self.sent), 1)

    def test_changed_actor_role_pool_credit_or_file(self):
        cmd = self.confirm()
        for fields in (
            {"actor": "other"},
            {"allowed": Mock(side_effect=[True, True, True, False])},
        ):
            with self.assertRaises(banked.Refused):
                self.request(cmd, **fields)
        with patch.dict(self.pool, slug="other"):
            with self.assertRaises(banked.Refused):
                self.request(cmd)
        for attrs in (
            {"name": "updated.json"},
            {"modtime": "rev2"},
            {"disabled": True},
            {"id_token": dict(chatgpt_account_id="other")},
            {"provider": "other"},
        ):
            with patch.dict(self.row, attrs), self.assertRaises(banked.Refused):
                self.request(cmd)
        self.credits["credits"].pop()
        with self.assertRaises(banked.Refused):
            self.request(cmd)
        self.assertEqual(self.sent, [])

    def test_disabled_duplicate_missing_and_cached_credentials(self):
        summary = {"accounts": [{"resetRef": "f" * 64}]}
        banked.attach(summary, self.client.rows())
        self.assertNotIn("resetRef", summary["accounts"][0])
        self.assertTrue(summary["accounts"][1]["nativeOnly"])
        self.row["disabled"] = True
        self.assertFalse(self.client.rows())
        self.client.tracked = lambda cfg, rows: [dict(r, autoPaused=True) for r in rows]
        self.assertTrue(self.client.rows()[self.ref]["autoPaused"])
        self.files.append(dict(self.row))
        self.assertFalse(self.client.rows())
        self.files.clear()
        self.assertFalse(self.client.rows())

    def test_stale_tampered_unavailable_or_inapplicable(self):
        cmd = self.confirm()
        for change in (
            {"url": "https://example.com/"},
            {"pool": "ocean"},
            {"ticket": "invalid"},
            {"credit_id": "late"},
        ):
            with self.assertRaisesRegex(banked.Refused, "invalid"):
                self.request({**cmd, **change})
        with (
            patch.object(banked.time, "time", return_value=time.time() + 121),
            self.assertRaises(banked.Refused),
        ):
            self.request(cmd)
        for change in (
            {"credits": []},
            {"available_count": False},
            {"available_count": 0},
            {"applicable_available_count": 0},
            {"credits": self.credits["credits"] * 2},
        ):
            with patch.dict(self.credits, change), self.assertRaises(banked.Refused):
                self.request(cmd)
        self.assertFalse(self.sent)

    def test_no_cooldown_on_non_success(self):
        for i, (code, result) in enumerate(
            (
                ("nothing_to_reset", "ineligible"),
                ("no_credit", "recorded"),
                ("already_redeemed", "recorded"),
                ("unsupported", "unknown"),
            )
        ):
            self.credits["credits"][0]["id"] = "credit-" + str(i)
            self.code = code
            self.assertEqual(self.request(self.confirm(1))["resetStatus"], result)
        self.assertFalse(self.cool)

    def test_standalone_cpa_only_http_authorization(self):
        from cpa_deck.native import Native
        from tests.support import site, MEMBER, OWNER
        from tests.test_issuance import edit

        original = Native.call

        def send(client, path, method="GET", body=None, etag=None):
            if path in (banked.CREDENTIALS, banked.API_CALL, banked.COOLDOWN_RESET):
                return self.call(path, method, body), {}
            return original(client, path, method, body, etag)

        root = "/ops-pool-api/spruce/"
        path = root + "quota/reset"
        with (
            site(banked_reset=True, billing=False, billing_write=False) as s,
            patch.object(Native, "call", send),
        ):
            edit(s, "daily")
            who = s.data("/ops-access", MEMBER)
            self.assertEqual([p["slug"] for p in who["pools"]], ["spruce"])
            self.assertTrue(who["pools"][0]["bankedReset"])
            stack = s.data(root + "status", MEMBER)["cliproxyStacks"][0]
            row = stack["quotaSummary"]["accounts"][0]
            preview = {"phase": "preview", "ref": row["resetRef"]}
            checked = s.data(path, MEMBER, body=dict(preview, phase="check"))
            self.assertEqual(checked["resetAvailable"], 2)
            self.assertNotIn("resetTicket", checked)
            self.assertEqual(s.request(path, MEMBER, body=preview).status_code, 403)
            edit(s, "advanced", "Set")
            for addr in (
                path.replace("spruce", "ocean"),
                "/ops-api/quota/reset",
                path + "?pool=ocean",
                "/ops-api/maintenance",
            ):
                self.assertGreaterEqual(s.request(addr, MEMBER, body=preview).status_code, 400)
            self.assertEqual(
                s.request(
                    path, MEMBER, body=preview, headers={"Origin": "https://other.example.com"}
                ).status_code,
                403,
            )
            ticket = s.data(path, MEMBER, body=preview)["resetTicket"]
            cmd = dict(preview, phase="apply", ticket=ticket)
            self.assertEqual(s.request(path, OWNER, body=cmd).status_code, 409)
            edit(s, "advanced", "Set", pools=[s.b.number])
            self.assertEqual(s.request(path, MEMBER, body=cmd).status_code, 403)
            self.assertEqual(self.sent, [])
            cmd["ticket"] = s.data(path, OWNER, body=preview)["resetTicket"]
            self.assertEqual(s.data(path, OWNER, body=cmd)["resetStatus"], "reset")
            self.assertEqual(len(self.sent), 1)


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cfg = NS(features=NS(maintenance=True), paths=NS(jobs=str(self.root)))
        self.item = dict(
            component="cpa",
            scope="all",
            healthy=True,
            current="1.0",
            candidate="2.0",
            revision="a" * 64,
            actions=["upgrade", "check", "backup", "rollback"],
            point="b" * 32,
            pointVersion="0.9",
            backupAt=123,
            reason="",
            log="private output",
        )
        self.adapter = self.enterContext(
            patch.object(m, "exchange", return_value=dict(items=[self.item]))
        )
        self.enterContext(patch.object(m, "trusted"))
        self.pools = ["spruce", "ocean"]

    def call(self, data=None, actor="owner", authorize=lambda: True):
        return m.api(self.cfg, self.pools, actor, data, authorize)[1]

    def draft(self):
        item = self.call()["items"][0]
        self.assertFalse({"point", "revision", "log"} & item.keys())
        preview = dict(
            phase="preview",
            component="cpa",
            scope="all",
            action="upgrade",
            expected=item["expected"],
        )
        return dict(preview, phase="apply", ticket=self.call(preview)["ticket"])

    def test_disabled_or_denied_never_calls_adapter(self):
        cfg = settings.parse(config_text().encode(), "example")
        self.assertFalse(cfg.features.maintenance or cfg.features.banked_reset)
        with self.assertRaises(settings.ValidationError):
            settings.parse((config_text() + "[features]\nmaintenance=true\n").encode(), "example")
        with self.assertRaises(m.Rejected):
            self.call(authorize=lambda: False)
        self.cfg.features.maintenance = False
        with self.assertRaises(m.Rejected):
            self.call()
        self.adapter.assert_not_called()

    def test_plan_binds_actor_scope_action_and_version(self):
        data = self.draft()
        with patch.object(m, "submit") as worker:
            for new in (
                dict(data, action="rollback"),
                dict(data, command="test"),
                dict(data, scope="ocean"),
                dict(data, point="a" * 32),
            ):
                with self.assertRaises(m.Rejected):
                    self.call(new)
            with self.assertRaises(m.Rejected):
                self.call(data, actor="other")
            self.item["revision"] = "c" * 64
            with self.assertRaises(m.Rejected):
                self.call(data)
            worker.assert_not_called()

    def test_replay_conflict_and_restart(self):
        def accept(cfg, job, *args):
            m.record(cfg, job, "queued")

        data = self.draft()
        with patch.object(m, "submit", side_effect=accept) as submit:
            first = self.call(data)
            self.assertEqual(first["job"], self.call(data)["job"])
            self.assertNotIn("actor", first["job"])
            self.assertEqual(self.call()["items"], [])
            submit.assert_called_once()
            job = m.last(self.cfg)
            job["created"] -= 1200
            m.record(self.cfg, job, "running")
            self.assertEqual(m.last(self.cfg)["status"], "interrupted")

    def test_rollback_explanation_is_bound_to_the_preview_and_cannot_grant_a_switch(self):
        self.item.update(actions=["check", "backup", "upgrade"], reason="incompatible")
        legacy = self.call()["items"][0]
        self.assertEqual(legacy["rollbackReason"], "incompatible")
        self.assertNotIn("rollbackCheckedAt", legacy)
        for code in m.ROLLBACK_REASONS:
            self.item.update(rollbackReason=code, rollbackCheckedAt=234)
            row = self.call()["items"][0]
            self.assertEqual((row["rollbackDetail"], row["rollbackCheckedAt"]), (code, 234))
            self.assertEqual(row["rollbackReason"], "")
            self.assertEqual(row["reason"], "")
            self.assertNotIn("rollback", row["actions"])
            self.assertNotIn("private output", str(row))
            self.assertNotEqual(row["expected"], legacy["expected"])
        draft = self.draft()
        self.item.update(rollbackCheckedAt=235)
        with self.assertRaises(m.Rejected):
            self.call(draft)
        self.item.pop("rollbackReason")
        with self.assertRaises(m.Rejected):
            self.call()
        for value in ("", "private output", "constructor", None, [], {}, True):
            self.item.update(rollbackReason=value)
            with self.assertRaises(m.Rejected):
                self.call()
        for stamp in (0, -1, True, "now", 253402300800):
            self.item.update(rollbackReason="schema", rollbackCheckedAt=stamp)
            with self.assertRaises(m.Rejected):
                self.call()

    def test_bad_target_or_rollback_fails_closed(self):
        for update in [
            dict(scope="spruce"),
            dict(component="other"),
            dict(reason="new_data"),
            dict(rollbackReason="schema"),
            dict(point=""),
            dict(current="https://example.com"),
            dict(healthy=1),
        ]:
            self.adapter.return_value = dict(items=[dict(self.item, **update)])
            with self.assertRaises(m.Rejected):
                self.call()

    def restore_options(self):
        point = dict(
            version="0.8",
            point="d" * 32,
            created=100,
            verifiedAt=110,
            sourceVerified=True,
            actions=["verify"],
            compatibility="unverified",
        )
        passed = dict(
            point,
            version="0.9",
            point="e" * 32,
            created=112,
            verifiedAt=115,
            checkedAt=120,
            preserves="configuration",
            compatibility="passed",
            evidence="f" * 64,
            actions=["verify", "rollback"],
        )
        self.item.update(actions=["check", "backup"], restorePoints=[point, passed])
        return point, passed

    def test_manual_history_needs_an_explicit_action_and_bound_verification(self):
        point, passed = self.restore_options()
        row = self.call()["items"][0]
        self.assertEqual([p["version"] for p in row["restoreOptions"]], ["0.9", "0.8"])
        self.assertFalse({"evidence", "point", "sourceVerified"} & row["restoreOptions"][0].keys())
        self.assertNotIn("rollback", row["actions"])
        draft = dict(
            phase="preview",
            component="cpa",
            scope="all",
            action="rollback",
            expected=row["expected"],
        )
        with self.assertRaises(m.Rejected):
            self.call(draft)
        with self.assertRaises(m.Rejected):
            self.call(dict(draft, restoreVersion=point["version"]))
        selected = dict(draft, restoreVersion=passed["version"])
        preview = self.call(selected)
        self.assertEqual(preview["item"]["pointVersion"], "0.9")
        apply = dict(selected, phase="apply", ticket=preview["ticket"])
        with patch.object(m, "submit") as submit:
            for changed in (dict(action="verify"), dict(restoreVersion="0.8")):
                with self.assertRaises(m.Rejected):
                    self.call(dict(apply, **changed))
            passed["evidence"] = "3" * 64
            with self.assertRaises(m.Rejected):
                self.call(apply)
            submit.assert_not_called()

    def test_verify_only_checks_the_selected_point_and_requires_a_fresh_receipt(self):
        point, _ = self.restore_options()
        data = dict(
            phase="preview",
            component="cpa",
            scope="all",
            action="verify",
            expected=self.call()["items"][0]["expected"],
            restoreVersion=point["version"],
        )
        preview = self.call(data)
        with patch.object(m, "submit") as submit:
            self.call(dict(data, phase="apply", ticket=preview["ticket"]))
        job = submit.call_args.args[1]
        before = m.targets(self.cfg, self.pools)
        runs = []

        def adapter(cfg, request):
            if request["op"] == "status":
                return dict(items=[self.item])
            runs.append(request)
            point.update(
                compatibility="passed",
                checkedAt=job["created"],
                evidence="9" * 64,
                preserves="configuration",
            )
            return dict(
                ok=True, reason="", id=job["id"], point=point["point"], compatibility="passed"
            )

        self.adapter.side_effect = adapter
        with patch.object(m, "allowed", return_value=True):
            with self.assertRaises(m.Rejected):
                m.execute_one(self.cfg, dict(job, scheduled=True), self.pools, before)
            after, _ = m.execute_one(self.cfg, job, self.pools, before)
            self.assertEqual(len(runs), 1)
            self.assertEqual((runs[0]["action"], runs[0]["point"]), ("verify", point["point"]))
            self.assertEqual(after["current"], "1.0")
            self.assertNotIn("rollback", after["restoreOptions"][1]["actions"])
            changed = m.targets(self.cfg, self.pools)
            job["expected"] = after["expected"]
            point["point"] = "5" * 32
            with self.assertRaisesRegex(m.Rejected, "review"):
                m.execute_one(self.cfg, job, self.pools, changed)

    def test_history_rejects_conflicts_and_missing_evidence(self):
        point, passed = self.restore_options()
        for change in (
            dict(sourceVerified=1),
            dict(actions=["upgrade"]),
            dict(actions=[{}]),
            dict(point=point["point"]),
            dict(version="v0.8.0"),
            dict(version="1.0"),
            dict(version="2.0"),
            dict(preserves="ledger"),
            dict(checkedAt=True),
            dict(compatibility="unverified"),
            dict(evidence=""),
        ):
            with patch.dict(passed, change), self.assertRaises(m.Rejected):
                self.call()
        with patch.dict(self.item, rollbackReason="unverified"), self.assertRaises(m.Rejected):
            self.call()
        self.item["actions"].append("rollback")
        with self.assertRaises(m.Rejected):
            self.call()

    def test_selected_rollback_requires_a_matching_receipt_even_after_a_version_change(self):
        _, passed = self.restore_options()
        rows = m.targets(self.cfg, self.pools)
        job = dict(
            component="cpa",
            scope="all",
            actor="owner",
            action="rollback",
            id="2" * 32,
            expected=rows["cpa", "all"][0]["expected"],
            restoreVersion=passed["version"],
        )
        current = dict(self.item, current=passed["version"], restorePoints=[])
        receipt = dict(ok=True, reason="", id=job["id"], point=passed["point"])
        with patch.object(m, "allowed", return_value=True):
            for reply in (
                dict(receipt, point="9" * 32),
                dict(receipt, id="3" * 32),
                dict(ok=True, reason=""),
            ):
                self.adapter.side_effect = [reply, dict(items=[current])]
                with self.assertRaisesRegex(m.Rejected, "review"):
                    m.execute_one(self.cfg, job, self.pools, rows)
            self.adapter.side_effect = [receipt, dict(items=[current])]
            result, _ = m.execute_one(self.cfg, job, self.pools, rows)
            self.assertEqual(result["current"], passed["version"])

    def test_common_target_requires_current_usage_or_ledger_in_every_pool(self):
        point, passed = self.restore_options()
        for component, preserved in (("keeper", "usage"), ("billing", "ledger")):
            passed["preserves"] = preserved
            entries = [dict(self.item, component=component, scope=slug) for slug in self.pools]
            self.adapter.return_value = dict(items=entries)
            entries[1]["restorePoints"] = [dict(passed, point="8" * 32)]
            row = self.call()["items"][0]
            self.assertEqual(len(row["restoreOptions"]), 1)
            self.assertEqual(row["restoreOptions"][0]["actions"], ["verify", "rollback"])
            entries[1]["restorePoints"] = [point]
            row = self.call()["items"][0]
            self.assertEqual(row["restoreOptions"][0]["actions"], ["verify"])
            entries[1]["restorePoints"] = []
            self.assertEqual(self.call()["items"][0]["restoreOptions"], [])
            with patch.dict(entries[1], rollbackReason="schema", rollbackCheckedAt=130):
                row = self.call()["items"][0]
                self.assertEqual(row["restoreOptions"], [])
                self.assertNotIn("rollback", row["actions"])
                first, second = row["members"]
                self.assertEqual(first["restoreOptions"][0]["version"], "0.9")
                self.assertEqual(second["rollbackDetail"], "schema")
                self.assertEqual(second["rollbackCheckedAt"], 130)
            entries[1].update(current="0.9")
            self.assertEqual(self.call()["items"][0]["restoreOptions"][0]["version"], "0.9")
            with patch.dict(passed, preserves="configuration"), self.assertRaises(m.Rejected):
                self.call()

    def test_records_read_is_bounded_scoped_and_never_runs_the_adapter(self):
        data = {"read": "records"}
        self.assertEqual(self.call(data)["records"], [])
        self.assertFalse(m.journal(self.cfg).exists())
        for index in range(52):
            job = dict(
                id=str(index),
                actor="owner",
                proof="private",
                component="billing",
                scope="spruce" if index != 51 else "inactive",
                action="check",
                created=int(time.time()),
                scheduled=True,
            )
            m.record(self.cfg, job, "succeeded")
        rows = self.call(data)["records"]
        self.assertEqual(len(rows), 49)
        for row in rows:
            self.assertFalse({"id", "proof", "actor"} & row.keys())
            self.assertTrue(row["scheduled"])
            self.assertEqual(row["scope"], "spruce")
        with self.assertRaisesRegex(m.Rejected, "forbidden"):
            self.call(data, authorize=Mock(side_effect=[True, False]))
        self.adapter.assert_not_called()

    def test_pool_list_and_expiration(self):
        data = self.draft()
        self.pools.pop()
        with self.assertRaises(m.Rejected):
            self.call(data)
        self.pools.append("ocean")
        with (
            patch.object(m.time, "time", return_value=time.time() + 130),
            self.assertRaises(m.Rejected),
        ):
            self.call(data)


@unittest.skipUnless(os.name == "posix", "Linux symbolic link adapter")
class LinkTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(link, "trusted", side_effect=lambda p, **kw: Path(p).stat()))
        self.hook = self.enterContext(patch.object(link.Component, "hook_ok", return_value=True))
        versions = {}
        for version in ("1.0", "2.0"):
            path = self.root / version
            path.write_text(version, encoding="ascii")
            versions[version] = dict(file=str(path), sha256=sha256(path.read_bytes()).hexdigest())
        self.link = self.root / "current"
        self.link.symlink_to(self.root / "1.0")
        self.config = dict(
            component="billing",
            scope="spruce",
            link=str(self.link),
            state=str(self.root),
            hook=str(self.root),
            versions=versions,
            candidate="2.0",
        )
        self.data = self.root / "live"
        self.data.write_bytes(b"current")

    def act(self, action):
        target = link.Component(self.config, ["spruce"])
        status = target.status()
        target.run(
            dict(
                action=action,
                point=status["point"] if action == "rollback" else "",
                expected=status["revision"],
            )
        )

    def test_pin_and_recovery(self):
        row = link.Component(self.config, ["spruce"]).status()
        self.assertEqual(row["rollbackReason"], "no_target")
        self.act("upgrade")
        self.assertEqual(self.link.read_bytes(), b"2.0")
        self.act("rollback")
        self.assertEqual(self.link.read_bytes(), b"1.0")
        self.assertEqual(self.data.read_bytes(), b"current")

    def test_refuse_data_change_and_bad_artifact(self):
        self.act("upgrade")
        self.data.write_bytes(b"new")
        self.hook.side_effect = lambda phase, *args: phase != "compatible"
        row = link.Component(self.config, ["spruce"]).status()
        self.assertEqual(row["rollbackReason"], "unverified")
        self.assertNotIn("rollback", row["actions"])
        with self.assertRaises(m.Rejected):
            self.act("rollback")
        self.assertEqual(self.data.read_bytes(), b"new")
        self.assertEqual(self.link.read_bytes(), b"2.0")
        self.hook.side_effect = None
        (self.root / "1.0").write_bytes(b"changed")
        with self.assertRaises(m.Rejected):
            self.act("rollback")

    def test_failed_activation_reverts_only_program(self):
        self.hook.side_effect = lambda phase, version, *args: not (
            phase == "activate" and version == "2.0"
        )
        with self.assertRaises(m.Rejected):
            self.act("upgrade")
        self.assertEqual(self.link.read_bytes(), b"1.0")
        self.assertEqual(self.data.read_bytes(), b"current")

    def test_compatible_hook_can_use_a_disposable_read_write_check(self):
        """Synthetic SQL clients stand in for two programs. No code is loaded from the point."""
        from cpa_deck.managed.stack_adapter import save_data, schema

        self.act("upgrade")
        path = self.root / "ledger.db"
        live = self.enterContext(closing(sqlite3.connect(path, isolation_level=None)))
        live.execute("PRAGMA journal_mode=WAL")
        live.execute("PRAGMA wal_autocheckpoint=0")
        live.execute("CREATE TABLE events (amount INTEGER NOT NULL)")
        live.execute("INSERT INTO events VALUES(5)")
        self.assertGreater(Path(str(path) + "-wal").stat().st_size, 0)

        def check_copy():
            with TemporaryDirectory(dir=self.root) as scratch:
                copy = Path(scratch) / "copy.db"
                save_data(path, copy)
                before = schema(copy)
                with closing(sqlite3.connect(copy)) as old, old:
                    self.assertEqual(old.execute("SELECT * FROM events").fetchall(), [(5,)])
                    old.execute("INSERT INTO events(amount) VALUES(7)")
                with closing(sqlite3.connect(copy)) as current:
                    total = current.execute("SELECT sum(amount) FROM events").fetchone()
                    self.assertEqual(total, (12,))
                self.assertEqual(schema(copy), before)
                return before, self.data.read_bytes()

        evidence = check_copy()

        def hook(phase, version, *args):
            if phase == "compatible" and version == "1.0":
                return evidence == (schema(path), self.data.read_bytes())
            return True

        self.hook.side_effect = hook
        target = link.Component(self.config, ["spruce"])
        preview = target.status()
        self.assertIn("rollback", preview["actions"])
        self.data.write_bytes(b"changed configuration")
        with self.assertRaises(m.Rejected):
            target.run(
                dict(action="rollback", expected=preview["revision"], point=preview["point"])
            )
        self.assertEqual(self.link.read_bytes(), b"2.0")
        evidence = check_copy()
        live.execute("INSERT INTO events VALUES(11)")
        self.act("rollback")
        self.assertEqual(self.link.read_bytes(), b"1.0")
        self.assertEqual(self.data.read_bytes(), b"changed configuration")
        amounts = live.execute("SELECT amount FROM events ORDER BY rowid").fetchall()
        self.assertEqual(amounts, [(5,), (11,)])
