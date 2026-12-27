"""Update decisions use fake clocks, identities and installers. No remote hosts or system units."""

from contextlib import nullcontext
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from cpa_deck import (
    __version__,
    managed,
    release_feed as feed,
    schedules,
    update_agent as a,
    update_install as install,
    updates,
)
from cpa_deck.managed.maintenance import Rejected


def fake_stat(path, **_):
    return Path(path).stat()


def offer():
    major, minor, patch_number = feed.version(__version__)
    return dict(component="deck", version=f"{major}.{minor}.{patch_number + 1}", id=1, files={})


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.real_fetch = install.fetch
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = self.root / "deck.toml"
        self.config.write_text("sample", encoding="utf8")
        self.path = self.root / "local.json"
        self.actor = updates.identity("owner@example.com")
        self.binding = dict(
            key=secrets.token_hex(32),
            profile="standalone",
            config=str(self.config),
            owner=self.actor,
            state=str(self.root),
            timers={"deck": "sample.timer"},
        )
        self.path.write_text(json.dumps(self.binding), encoding="utf8")
        self.clock = dict(
            timezone="Europe/Paris",
            times=dict(deck="05:00:00"),
            nextAt=dict(deck=10),
            deckActive=False,
        )
        self.toggle = self.enterContext(
            patch.object(
                schedules,
                "set_deck_timer",
                side_effect=lambda _, view, on: self.clock.update(deckActive=on),
            )
        )
        self.agent = a.Agent(self.path, self.binding, None)
        self.calls = []
        self.auth = self.enterContext(patch.object(a, "authorized"))
        self.latest = self.enterContext(patch.object(feed, "latest", return_value=offer()))
        self.fetch = self.enterContext(patch.object(install, "fetch", return_value=()))
        self.switch = self.enterContext(patch.object(install, "builtin", return_value=None))
        self.enterContext(patch.object(schedules, "actual", return_value=self.clock))
        for module in (a, schedules):
            self.enterContext(patch.object(module, "trusted", side_effect=fake_stat))
        if os.name != "posix":
            self.enterContext(patch.object(a, "exclusive", side_effect=lambda _: nullcontext()))

    def reply(self, code, data):
        self.calls.append((code, deepcopy(data)))

    def view(self):
        self.agent.call(self.actor, None, "", self.reply)
        return self.calls[-1][1]

    def preview(self, action, **changes):
        data = dict(
            component="deck",
            scope="all",
            action=action,
            phase="preview",
            expected=self.view()["item"]["expected"],
        )
        data.update(changes)
        self.agent.call(self.actor, data, "", self.reply)
        return dict(data, phase="apply", ticket=self.calls[-1][1]["ticket"])

    def apply(self, request):
        return self.agent.call(self.actor, request, "sample-assertion", self.reply)

    def perform(self, action, **kwargs):
        return self.apply(self.preview(action, **kwargs))

    def test_manual_deck_outside_window_is_not_a_failed_run(self):
        self.clock.update(window="01:00-04:00", reserve={"deck": 15})
        row = self.view()["item"]
        self.assertEqual(row["reason"], "clock_window")
        self.assertTrue(row["healthy"])
        self.assertFalse(row["daily"]["updates"] or row["daily"]["checkOnly"])
        self.assertEqual(row["daily"]["status"], "")
        self.assertEqual(row["actions"], ["check", "schedule"])
        self.toggle.assert_not_called()

    def test_unstarted_deck_conflict_only_blocks_daily_activation(self):
        self.clock["times"]["billing"] = self.clock["times"]["deck"]
        row = self.view()["item"]
        self.assertIn("schedule", row["actions"])
        self.assertIn("check", row["actions"])
        self.assertNotIn("enable_check", row["actions"])
        self.assertNotIn("enable_daily", row["actions"])
        self.assertEqual(row["reason"], "clock_conflict")
        self.clock["times"]["deck"] = "06:00:00"
        self.assertIn("enable_daily", self.view()["item"]["actions"])

    def window_setup(self):
        hook = self.root / "switch.exe"
        hook.write_bytes(b"sample protocol 2")
        self.binding.update(profile="managed", hook=str(hook))
        self.path.write_text(json.dumps(self.binding), encoding="utf8")
        self.clock.update(window="04:00-06:00", reserve={"deck": 15})
        self.agent = a.Agent(self.path, self.binding, NS())
        self.enterContext(patch.object(self.agent, "locks", side_effect=nullcontext))
        self.enterContext(patch.object(managed, "lifecycle", NS(idle=lambda: None), create=True))
        self.enterContext(patch.object(install, "trusted", return_value=NS(st_mode=0o700)))
        self.deadline = int(a.time.time()) + 3 * 86400
        self.guard = self.enterContext(patch.object(a.window, "guard", return_value=self.deadline))
        self.run = self.enterContext(patch.object(install, "run"))
        self.hook = hook

    def enable_guarded_hook(self):
        self.window_setup()
        self.binding["hookWindow"] = dict(schema=2, sha256=install.digest(self.hook))
        self.path.write_text(json.dumps(self.binding), encoding="utf8")
        self.perform("enable_daily")
        self.assertEqual(self.agent.state()["guardedHook"], install.digest(self.hook))

    def test_missing_installer_protocol_does_not_hide_check_only_or_time_edit(self):
        self.window_setup()
        item = self.view()["item"]
        self.assertEqual(item["daily"]["blockers"], ["window_unsupported"])
        self.assertEqual(item["reason"], "window_unsupported")
        self.assertNotIn("enable_daily", item["actions"])
        self.assertIn("enable_check", item["actions"])
        self.clock["times"]["deck"] = "06:00:00"
        row = self.view()["item"]
        self.assertEqual(row["daily"]["blockers"], ["clock_window", "window_unsupported"])
        self.assertIn("schedule", row["actions"])
        self.assertNotIn("enable_check", row["actions"])
        self.clock["times"]["deck"] = "05:00:00"
        self.perform("enable_check")
        self.assertTrue(self.agent.scheduled())
        self.assertEqual(self.agent.state()["scheduled"]["result"], "available")
        self.fetch.assert_not_called()
        self.run.assert_not_called()

    def reply_v2(self, reason=None, change=False):
        def execute(hook, *, data, timeout):
            sent = json.loads(data)
            self.assertEqual(
                set(sent),
                {
                    "schema",
                    "op",
                    "current",
                    "version",
                    "id",
                    "directory",
                    "hashes",
                    "expected",
                    "switchBy",
                },
            )
            job = self.agent.state()["job"]
            self.assertTrue(job["activation"] and job["scheduled"])
            self.assertEqual(sent["schema"], 2)
            self.assertEqual((job["switchBy"], sent["switchBy"]), (self.deadline, self.deadline))
            self.assertEqual(job["digest"], sent["expected"])
            self.assertEqual(job["id"], sent["id"])
            if change:
                (Path(sent["directory"]) / "recovery").write_text("keep")
            result = {k: sent[k] for k in ("schema", "version", "id", "switchBy")}
            result.update(
                dict(ok=False, activated=False, reason=reason)
                if reason
                else dict(ok=True, healthy=True, backupVerified=True)
            )
            return json.dumps(result).encode()

        self.run.side_effect = execute

    def test_confirmed_pre_switch_skip_does_not_disable_or_repeat(self):
        self.enable_guarded_hook()
        self.fetch.side_effect = lambda _, folder, managed: (folder / "download").write_bytes(
            b"new"
        )
        self.reply_v2("busy")
        self.assertTrue(self.agent.scheduled())
        state = self.agent.state()
        self.assertEqual(state["mode"], "upgrade")
        self.assertEqual(state["scheduled"]["status"], "skipped")
        self.assertEqual(state["scheduled"]["reason"], "busy")
        self.assertFalse((self.root / state["job"]["id"]).exists())
        self.assertTrue(self.agent.scheduled())
        self.run.assert_called_once()
        self.reply_v2()
        with patch.object(a.time, "time", return_value=a.time.time() + 86400):
            self.assertTrue(self.agent.scheduled())
        self.assertEqual(self.run.call_count, 2)
        self.assertEqual(self.agent.state()["scheduled"]["result"], "updated")

    def test_changed_download_is_preserved_even_on_negative_receipt(self):
        self.enable_guarded_hook()
        self.reply_v2("window", change=True)
        self.assertFalse(self.agent.scheduled())
        state = self.agent.state()
        self.assertTrue(state["review"])
        self.assertFalse(state["mode"])
        self.assertEqual((self.root / state["job"]["id"] / "recovery").read_text(), "keep")

    def test_guarded_grant_never_sends_legacy_protocol_on_drift(self):
        self.enable_guarded_hook()
        self.guard.return_value = None
        self.assertFalse(self.agent.scheduled())
        self.assertEqual(self.agent.state()["job"]["reason"], "window_unsupported")
        self.guard.return_value = self.deadline
        self.hook.write_bytes(b"replaced")
        with patch.object(a.time, "time", return_value=a.time.time() + 86400):
            self.assertFalse(self.agent.scheduled())
        self.run.assert_not_called()
        self.latest.assert_not_called()
        self.perform("disable_daily")
        self.assertFalse(self.clock["deckActive"])

    def test_lost_external_reply_requires_review(self):
        self.enable_guarded_hook()
        self.run.side_effect = OSError()
        self.assertFalse(self.agent.scheduled())
        state = self.agent.state()
        self.assertTrue(state["review"])
        self.assertTrue((self.root / state["job"]["id"]).is_dir())
        self.assertFalse(state["grant"])

    def test_local_authority_rechecked_after_download_and_before_activation(self):
        from cpa_deck.managed import owner_policy

        self.enable_guarded_hook()
        self.agent.persist(dict(self.agent.state(), grantSource="local-root"))
        with patch.object(
            owner_policy, "verify_owner", side_effect=["owner", "owner", Rejected("forbidden")]
        ):
            self.assertFalse(self.agent.scheduled())
        self.fetch.assert_called_once()
        self.run.assert_not_called()
        self.assertFalse(self.agent.state()["grant"])
        self.assertFalse(self.clock["deckActive"])

    def test_preview_and_disconnect_do_not_repeat_upgrade(self):
        self.assertNotIn("upgrade", self.view()["item"]["actions"])
        self.latest.assert_not_called()
        self.assertTrue(self.perform("check"))
        self.assertEqual(self.calls[-1][0], 202)
        self.assertEqual(self.calls[-1][1]["job"]["status"], "running")
        self.assertEqual(self.view()["job"]["result"], "available")
        request = self.preview("upgrade")
        job_id = self.calls[-1][1]["jobId"]
        self.switch.assert_not_called()

        def replace(*args):
            self.assertEqual(self.agent.state()["job"]["status"], "running")
            self.assertTrue(self.agent.state()["job"]["activation"])
            args[-1]()

        self.switch.side_effect = replace
        self.assertTrue(self.apply(request))
        self.agent = a.Agent(self.path, self.binding, None)
        self.assertTrue(self.apply(request))
        self.assertEqual(self.calls[-1][0], 200)
        self.switch.assert_called_once()
        self.fetch.assert_called_once()
        self.assertEqual(self.agent.state()["history"][0]["action"], "check")
        public = self.view()
        self.assertEqual(public["job"]["id"], job_id)
        self.assertEqual(public["job"]["result"], "updated")
        self.assertFalse(public["item"]["candidate"])
        for private in (self.actor, self.binding["key"], "sample-assertion", self.root.name):
            self.assertNotIn(private, json.dumps(public))
        self.assertNotIn("sample-assertion", self.agent.file.read_text(encoding="utf8"))

    def test_cannot_supply_command_path_version_or_pool(self):
        for update in (
            dict(url="https://example.com"),
            dict(command="run"),
            dict(path="/tmp"),
            dict(version="1.0.0"),
            dict(scope="ocean"),
            dict(component="billing"),
            dict(timing={}),
        ):
            with self.subTest(update=update), self.assertRaisesRegex(Rejected, "invalid"):
                self.preview("check", **update)
        self.assertFalse(self.agent.state())

    def test_ticket_bound_to_actor_action_calendar_and_source(self):
        request = self.preview("check")
        with self.assertRaisesRegex(Rejected, "changed"):
            self.agent.call("another", request, "other-assertion", self.reply)
        with self.assertRaisesRegex(Rejected, "changed"):
            self.apply(dict(request, action="enable_daily"))
        self.clock["times"]["deck"] = "05:05:00"
        with self.assertRaisesRegex(Rejected, "changed"):
            self.apply(request)
        request = self.preview("check")
        self.config.write_text("reconfigured", encoding="utf8")
        with self.assertRaisesRegex(Rejected, "changed"):
            self.apply(request)
        self.assertFalse(self.agent.state())

    def test_expiry_and_old_response(self):
        request = self.preview("check")
        with patch.object(a.time, "time", return_value=int(request["ticket"].split(".")[0]) + 121):
            with self.assertRaisesRegex(Rejected, "changed"):
                self.apply(request)
        self.perform("enable_check")
        with self.assertRaisesRegex(Rejected, "changed"):
            self.apply(request)
        self.latest.assert_not_called()

    def test_revocation_before_staging_and_before_activation(self):
        request = self.preview("check")
        self.auth.side_effect = Rejected("forbidden")
        with self.assertRaisesRegex(Rejected, "forbidden"):
            self.apply(request)
        self.auth.side_effect = None
        self.apply(request)
        self.assertIn("sample-assertion", [c.args[-1] for c in self.auth.call_args_list])

        def revoke(*_):
            self.auth.side_effect = Rejected("forbidden")

        self.fetch.side_effect = revoke
        self.assertFalse(self.perform("upgrade"))
        self.assertEqual(self.view()["job"]["reason"], "forbidden")
        self.switch.assert_not_called()
        self.assertFalse((self.root / self.agent.state()["job"]["id"]).exists())

    def test_changed_release_requires_new_check_and_confirmation(self):
        self.perform("check")
        request = self.preview("upgrade")
        # Replacing an asset on the same tag also invalidates the approved offer.
        self.latest.return_value = dict(offer(), id=2)
        self.fetch.side_effect = self.real_fetch
        with (
            patch.object(install.shutil, "disk_usage", return_value=NS(free=900 << 20)),
            patch.object(feed, "download") as download,
        ):
            self.assertFalse(self.apply(request))
            download.assert_not_called()
        self.assertEqual(self.view()["job"]["reason"], "changed")
        self.assertNotIn("release", self.agent.state())
        self.assertFalse(self.view()["item"]["candidate"])
        self.assertNotIn("upgrade", self.view()["item"]["actions"])
        self.assertTrue(self.apply(request))  # duplicate returns the original failure receipt
        self.assertEqual(self.calls[-1][1]["job"]["status"], "failed")
        self.perform("check")
        self.assertEqual(self.agent.state()["release"]["id"], 2)
        self.assertIn("upgrade", self.view()["item"]["actions"])
        with self.assertRaisesRegex(Rejected, "changed"):
            self.apply(request)
        self.switch.assert_not_called()

    def test_failed_daily_preparation_discards_only_this_attempt(self):
        retained = self.root / secrets.token_hex(16)
        retained.mkdir()
        (retained / "snapshot").write_bytes(b"retain")

        def partially_download(_, directory, managed):
            (directory / "wheelhouse").mkdir()
            (directory / "wheelhouse" / "partial.whl").write_bytes(b"temporary")
            raise TimeoutError("private download log")

        self.fetch.side_effect = partially_download
        self.perform("enable_daily")
        for day in range(3):
            with patch.object(a.time, "time", return_value=1800000000 + 86400 * day):
                self.assertFalse(self.agent.scheduled())
                self.assertFalse(self.agent.scheduled())
            self.assertEqual([p for p in self.root.iterdir() if p.is_dir()], [retained])
            self.assertEqual((retained / "snapshot").read_bytes(), b"retain")
            self.assertNotIn("private download log", self.agent.file.read_text(encoding="utf8"))
            self.assertEqual(self.view()["job"]["status"], "failed")
        self.assertEqual(self.fetch.call_count, 3)
        self.switch.assert_not_called()

    def test_preexisting_job_directory_is_never_used_or_cleaned(self):
        self.perform("check")
        request = self.preview("upgrade")
        existing = self.root / request["ticket"].split(".")[1]
        existing.mkdir()
        (existing / "backup").write_bytes(b"retain")
        self.assertFalse(self.apply(request))
        self.fetch.assert_not_called()
        self.assertEqual((existing / "backup").read_bytes(), b"retain")

    def test_preparation_never_removes_a_replacement_directory(self):
        def replace(_, directory, managed):
            directory.rename(self.root / "original")
            directory.mkdir()
            (directory / "unrelated").write_bytes(b"retain")
            raise TimeoutError

        self.fetch.side_effect = replace
        self.perform("enable_daily")
        self.assertFalse(self.agent.scheduled())
        state = self.agent.state()
        self.assertTrue(state["review"])
        self.assertFalse(state["grant"])
        self.assertEqual(self.view()["job"]["reason"], "review")
        self.assertEqual((self.root / state["job"]["id"] / "unrelated").read_bytes(), b"retain")
        self.assertTrue((self.root / "original").is_dir())
        self.switch.assert_not_called()

    def test_skipped_update_keeps_only_the_last_proven_scheduled_success(self):
        self.perform("enable_daily")
        self.assertTrue(self.agent.scheduled())
        state = self.agent.state()
        job = state["job"]
        self.assertTrue(job["scheduled"])
        self.assertEqual(job["result"], "updated")
        # A later manual check and incomplete records do not provide evidence
        # of another scheduled success. Never send raw history to the browser.
        start = job["created"] - 86400
        prior = dict(job, created=start, updated=start + 30, id="a" * 32)
        newer = dict(prior, created=start + 60, updated=start + 90, id="b" * 32)
        state.update(
            history=[
                prior,
                dict(newer, scheduled=False),
                dict(newer, status="failed"),
                dict(newer, reason="busy"),
                dict(newer, result="unverified"),
                dict(newer, updated=True),
                dict(newer, action="check"),
                dict(newer, updated=job["created"] + 5),
            ],
            job=dict(newer, scheduled=False),
            scheduled=dict(status="skipped", reason="window", updated=job["created"]),
        )
        untouched = deepcopy(state)
        daily = self.agent.view(state)["item"]["daily"]
        self.assertEqual(state, untouched)
        self.assertEqual(daily["status"], "skipped")
        self.assertEqual(daily["lastSuccess"], dict(at=start + 30, result="updated"))
        self.assertTrue(daily["updates"])
        state["review"] = True
        row = self.agent.view(state)["item"]
        self.assertEqual(row["reason"], "review")
        self.assertFalse(row["daily"]["updates"])
        self.assertEqual(row["daily"]["lastSuccess"], daily["lastSuccess"])
        state["history"] = []
        self.assertNotIn("lastSuccess", self.agent.view(state)["item"]["daily"])
        state["job"] = dict(newer, result="available", action="check")
        self.assertEqual(
            self.agent.view(state)["item"]["daily"]["lastSuccess"],
            dict(at=start + 90, result="available"),
        )
        state["scheduled"] = dict(status="succeeded", result="unchanged")
        self.assertNotIn("lastSuccess", self.agent.view(state)["item"]["daily"])

    def test_active_and_interrupted_scheduled_runs_do_not_reuse_yesterdays_receipt(self):
        start = 1735779600  # 01:00 UTC
        yesterday = start - 86400
        with patch.object(a.time, "time", return_value=yesterday):
            self.perform("enable_check")
            self.assertTrue(self.agent.scheduled())
        state = self.agent.state()
        self.assertEqual(state["scheduled"]["result"], "available")
        with patch.object(a.time, "time", return_value=start):
            self.agent.operation(state, self.actor, "check", "e" * 32, scheduled=True)
        saved = self.agent.file.read_bytes()
        for busy, phase in ((False, "interrupted"), (True, "running")):
            with self.subTest(busy=busy), patch.object(a, "held", return_value=busy):
                data = self.view()
                self.assertEqual(data["job"]["status"], phase)
                item = data["item"]
                daily = item["daily"]
                self.assertEqual(daily["status"], phase)
                self.assertEqual(daily["startedAt"], start)
                self.assertNotIn("runVersion", daily)
                self.assertNotIn("actor", daily)
                self.assertFalse(item["actions"])
                self.assertEqual(daily["reason"], "" if busy else "review")
                self.assertEqual(daily["checkOnly"], busy)
                self.assertEqual(daily["lastSuccess"], dict(at=yesterday, result="available"))
                summary = a.window.summary(
                    [item], dict(window="00:30-02:30", timezone="Etc/UTC"), start + 60
                )
                self.assertEqual(summary["completed"], 0)
                self.assertEqual(summary["failed"], int(not busy))
                self.assertNotIn("finishedAt", summary)
                self.assertNotIn("lastFinishedAt", summary)
        with patch.object(a, "held", return_value=False):
            stale = dict(state, history=[], job=dict(state["job"], result="updated"))
            data = self.agent.view(stale)
            self.assertNotIn("result", data["job"])
            self.assertEqual(data["item"]["daily"]["status"], "interrupted")
            self.assertEqual(data["item"]["daily"]["lastSuccess"]["at"], yesterday)
            for flag in (False, None, 1, "yes"):
                manual = dict(state, job=dict(state["job"], scheduled=flag))
                data = self.agent.view(manual)
                self.assertEqual(data["job"]["status"], "interrupted")
                self.assertEqual(data["item"]["daily"]["status"], "available")
                self.assertEqual(data["item"]["daily"]["startedAt"], yesterday)
        self.assertEqual(self.agent.file.read_bytes(), saved)
        self.assertEqual(self.latest.call_count, 1)
        self.fetch.assert_not_called()
        self.switch.assert_not_called()

    def test_scheduled_window_expiry_is_a_skip_not_a_service_failure(self):
        self.perform("enable_daily")
        with patch.object(a.window, "guard", side_effect=Rejected("window")):
            self.assertTrue(self.agent.scheduled())
            self.assertTrue(self.agent.scheduled())
        receipt = self.agent.state()["scheduled"]
        self.assertEqual((receipt["status"], receipt["reason"]), ("skipped", "window"))
        self.assertTrue(self.agent.state()["grant"])
        self.latest.assert_not_called()
        self.switch.assert_not_called()

    def test_staging_cannot_move_an_automatic_switch_to_another_window(self):
        self.window_setup()
        del self.binding["hook"]
        self.path.write_text(json.dumps(self.binding), encoding="utf8")
        self.perform("enable_daily")
        self.guard.side_effect = [self.deadline, self.deadline, self.deadline + 86400]
        stopped = []

        def staged(*args, before_stop=None):
            if before_stop:
                before_stop()
            stopped.append(True)

        self.switch.side_effect = staged
        with patch.object(a.window, "policy", return_value="04:00-06:00"):
            self.assertFalse(self.agent.scheduled())
        self.switch.assert_called_once()
        self.assertFalse(stopped)
        state = self.agent.state()
        self.assertEqual(state["scheduled"]["reason"], "window")
        self.assertEqual(state["scheduled"]["status"], "failed")
        self.assertTrue(state["review"])
        self.assertFalse(state["grant"])
        self.assertTrue(self.agent.scheduled())
        self.switch.assert_called_once()

    def test_staging_within_same_window_allows_one_switch(self):
        self.window_setup()
        del self.binding["hook"]
        self.path.write_text(json.dumps(self.binding), encoding="utf8")
        self.perform("enable_daily")
        self.switch.side_effect = lambda *args, before_stop: before_stop()
        self.assertTrue(self.agent.scheduled())
        self.assertTrue(self.agent.scheduled())
        self.assertEqual(self.guard.call_count, 3)
        self.switch.assert_called_once()
        self.assertEqual(self.agent.state()["scheduled"]["result"], "updated")

    def test_revoked_scheduled_grant_does_not_return_with_the_role(self):
        for mode in ("enable_check", "enable_daily"):
            with self.subTest(mode=mode):
                self.perform(mode)
                self.auth.side_effect = Rejected("forbidden")
                now = self.agent.state().get("claimedAt", 1800000000) + 86400
                with patch.object(a.time, "time", return_value=now):
                    self.assertFalse(self.agent.scheduled())
                self.assertFalse(self.clock["deckActive"])
                self.assertFalse(self.agent.state()["grant"])
                self.assertFalse(self.agent.state()["mode"])
                self.assertEqual(self.view()["item"]["daily"]["reason"], "forbidden")
                self.auth.side_effect = None
                with patch.object(a.time, "time", return_value=now + 86400):
                    self.assertTrue(self.agent.scheduled())
                self.latest.assert_not_called()
                self.switch.assert_not_called()

    def test_revocation_after_fetch_survives_timer_failure(self):
        self.perform("enable_daily")
        self.fetch.side_effect = lambda *_: setattr(self.auth, "side_effect", Rejected("forbidden"))
        stopped = []

        def fail_disable(timers, preview, enable):
            state = self.agent.state()
            stopped.append((timers, enable, state["mode"], state["grant"]))
            raise OSError("manager failed")

        self.toggle.side_effect = fail_disable
        with patch.object(a.sys, "stderr") as stderr:
            self.assertFalse(self.agent.scheduled())
        self.assertEqual(stopped, [(self.binding["timers"], False, "", "")])
        self.assertNotIn("manager failed", str(stderr.write.call_args_list))
        self.assertEqual(self.view()["job"]["reason"], "forbidden")
        self.assertEqual(self.view()["item"]["reason"], "timer_mismatch")
        self.assertFalse(self.view()["item"]["daily"]["updates"])
        self.assertNotIn("upgrade", self.view()["item"]["actions"])
        self.auth.side_effect = None
        self.assertTrue(self.agent.scheduled())
        self.switch.assert_not_called()

    def test_clock_read_failure_is_not_reported_as_an_active_policy(self):
        self.perform("enable_check")
        with patch.object(self.agent, "effective", side_effect=Rejected("unavailable")):
            item = self.view()["item"]
        self.assertEqual(item["reason"], "schedule_unavailable")
        self.assertIn("disable_daily", item["actions"])
        self.assertFalse(item["daily"]["checkOnly"])
        self.assertEqual(self.agent.state()["grant"], self.actor)
        self.assertTrue(self.view()["item"]["daily"]["checkOnly"])

    def test_independent_automatic_modes_and_same_day_dedup(self):
        self.assertTrue(self.agent.scheduled())
        self.latest.assert_not_called()
        self.perform("enable_check")
        self.assertTrue(self.agent.scheduled())
        self.assertEqual(self.view()["item"]["daily"]["status"], "available")
        version = a.__version__
        with patch.object(a, "__version__", "8.0.0"):
            row = self.view()["item"]
            self.assertEqual(row["current"], "8.0.0")
            self.assertEqual(row["daily"]["runVersion"], version)
        self.switch.assert_not_called()
        self.perform("enable_daily")
        self.assertTrue(self.agent.scheduled())
        self.latest.assert_called_once_with("deck")
        self.switch.assert_not_called()
        tomorrow = self.agent.state()["claimedAt"] + 86400
        with patch.object(a.time, "time", return_value=tomorrow):
            self.assertTrue(self.agent.scheduled())
            self.assertTrue(self.agent.scheduled())
        self.switch.assert_called_once()
        self.assertEqual(self.view()["item"]["daily"]["status"], "updated")
        self.perform("disable_daily")
        self.assertFalse(self.agent.state()["mode"])

    def test_automatic_mode_requires_verified_timer_and_revocation_fails_closed(self):
        self.toggle.side_effect = Rejected("changed")
        with self.assertRaisesRegex(Rejected, "changed"):
            self.perform("enable_daily")
        self.assertFalse(self.view()["item"]["daily"]["updates"])
        self.toggle.side_effect = lambda _, view, on: self.clock.update(deckActive=on)
        self.perform("enable_check")
        self.assertTrue(self.clock["deckActive"])
        self.assertGreater(self.view()["item"]["daily"]["enabledAt"], 0)
        self.toggle.side_effect = Rejected("review")
        with self.assertRaisesRegex(Rejected, "review"):
            self.perform("disable_daily")
        self.assertTrue(self.agent.scheduled())
        self.latest.assert_not_called()
        self.assertFalse(self.agent.state()["grant"])
        self.assertEqual(self.view()["item"]["reason"], "timer_mismatch")

    def test_waiting_for_the_update_lock_does_not_take_the_next_site_day(self):
        self.clock.update(timezone="Asia/Tokyo", times=dict(deck="23:59:59"))
        self.perform("enable_check")
        with patch.object(a.time, "time", return_value=1735743599) as now:

            def wait(*args):
                now.return_value += 2
                return nullcontext()

            with patch.object(a, "exclusive", side_effect=wait):
                self.assertTrue(self.agent.scheduled())
            self.latest.assert_not_called()
            self.assertNotIn("claimedAt", self.agent.state())
            last = self.view()["item"]["daily"]
            self.assertTrue(last["checkOnly"])
            self.assertEqual((last["status"], last["reason"]), ("skipped", "day_changed"))
            now.return_value += 86400 - 2
            self.assertTrue(self.agent.scheduled())
            self.assertTrue(self.agent.scheduled())
            self.latest.assert_called_once_with("deck")
            self.switch.assert_not_called()
        self.assertIn("disable_daily", self.view()["item"]["actions"])

    def test_disabled_timer_requires_confirmation_before_resuming(self):
        self.perform("enable_daily")
        self.clock.update(deckActive=False, nextAt={"deck": 0})
        row = self.view()["item"]
        self.assertEqual(row["reason"], "timer_mismatch")
        self.assertFalse(row["daily"]["updates"])
        self.assertIn("enable_daily", row["actions"])
        self.assertIn("disable_daily", row["actions"])
        self.assertEqual(self.toggle.call_count, 1)
        with self.assertRaisesRegex(Rejected, "changed"):
            self.agent.scheduled()
        self.latest.assert_not_called()
        self.perform("enable_daily")
        self.assertTrue(self.view()["item"]["daily"]["updates"])
        self.assertEqual(self.view()["item"]["reason"], "")

    def test_no_upgrade_and_new_major_refused(self):
        self.perform("enable_daily")
        self.latest.return_value["version"] = __version__
        self.assertTrue(self.agent.scheduled())
        self.assertEqual(self.view()["job"]["result"], "unchanged")
        self.latest.return_value["version"] = f"{feed.version(__version__)[0] + 1}.0.0"
        with patch.object(a.time, "time", return_value=self.agent.state()["claimedAt"] + 86400):
            self.assertFalse(self.agent.scheduled())
            self.assertFalse(self.agent.scheduled())
            self.assertEqual(self.view()["job"]["reason"], "candidate_incompatible")
        self.switch.assert_not_called()

    def test_switch_failure_freezes_policy_and_preserves_recovery_receipt(self):
        self.perform("enable_daily")
        self.switch.side_effect = Rejected("restored")
        self.assertFalse(self.agent.scheduled())
        self.assertTrue(self.agent.scheduled())
        view = self.view()
        self.assertEqual(view["job"]["reason"], "restored")
        self.assertEqual(view["item"]["actions"], [])
        self.assertFalse(view["item"]["daily"]["updates"])
        self.assertEqual(self.agent.state()["job"]["digest"], feed.fingerprint(offer()))
        self.assertTrue((self.root / self.agent.state()["job"]["id"]).is_dir())
        self.switch.assert_called_once()

    def test_failed_check_forgets_offer_and_never_discloses_exception(self):
        self.perform("check")
        self.latest.side_effect = ValueError("private detail")
        self.assertFalse(self.perform("check"))
        self.assertNotIn("upgrade", self.view()["item"]["actions"])
        self.assertNotIn("private detail", self.agent.file.read_text(encoding="utf8"))

    def test_interrupted_unit_requires_review(self):
        self.perform("enable_daily")
        self.agent.operation(self.agent.state(), self.actor, "upgrade", secrets.token_hex(16))
        self.assertEqual(self.view()["job"]["status"], "interrupted")
        self.assertFalse(self.view()["item"]["actions"])
        self.assertFalse(self.view()["item"]["daily"]["updates"])
        self.assertFalse(self.view()["item"]["healthy"])
        with self.assertRaisesRegex(Rejected, "review"):
            self.agent.scheduled()

    def test_busy_lock_returns_receipt_before_client_timeout(self):
        request = self.preview("check")
        with patch.object(self.agent, "locks", side_effect=Rejected("busy")):
            self.assertFalse(self.apply(request))
        self.assertEqual(self.calls[-1], (409, dict(ok=False, error="busy")))
        self.assertEqual(self.agent.state()["job"]["reason"], "busy")
        self.latest.assert_not_called()

    def test_lock_contention_is_bounded_and_only_retries_before_work(self):
        self.perform("enable_daily")
        with (
            patch.object(
                self.agent, "locks", side_effect=[Rejected("busy"), Rejected("busy"), nullcontext()]
            ) as acquire,
            patch.object(a.time, "sleep") as sleep,
        ):
            self.assertTrue(self.agent.scheduled())
            self.assertTrue(self.agent.scheduled())
            self.assertEqual(acquire.call_count, 3)
            self.assertEqual([x.args[0] for x in sleep.call_args_list], [5, 15])
        self.switch.assert_called_once()
        self.latest.assert_called_once()
        with (
            patch.object(a.time, "time", return_value=self.agent.state()["claimedAt"] + 86400),
            patch.object(self.agent, "locks", side_effect=Rejected("busy")) as acquire,
            patch.object(a.time, "sleep") as sleep,
        ):
            self.assertTrue(self.agent.scheduled())
            self.assertEqual(acquire.call_count, 4)
            self.assertEqual(sleep.call_count, 3)
            self.assertEqual(self.view()["job"]["reason"], "busy")
            self.assertEqual(self.view()["job"]["status"], "skipped")
            self.assertTrue(self.agent.state()["job"]["notStarted"])
            self.assertEqual(self.agent.state()["mode"], "upgrade")
            self.assertTrue(self.agent.scheduled())
            self.assertEqual(acquire.call_count, 4)
        self.switch.assert_called_once()

    def test_no_replay_if_busy_after_activation_began(self):
        self.perform("enable_daily")
        self.switch.side_effect = Rejected("busy")
        with patch.object(a.time, "sleep") as sleep:
            self.assertFalse(self.agent.scheduled())
            sleep.assert_not_called()
        self.switch.assert_called_once()
        self.assertTrue(self.agent.state()["review"])
        self.assertEqual(self.agent.state()["job"]["status"], "failed")

    def test_updater_lock_never_overwrites_another_receipt(self):
        self.perform("enable_daily")
        before = self.agent.state()
        with (
            patch.object(a, "exclusive", side_effect=Rejected("busy")),
            patch.object(a.time, "sleep"),
            self.assertRaisesRegex(Rejected, "busy"),
        ):
            self.agent.scheduled()
        self.assertEqual(self.agent.state(), before)
        self.latest.assert_not_called()

    def test_unverified_installer_response_never_means_not_started(self):
        self.enable_guarded_hook()
        release = offer()
        current = self.agent.state()
        reply = dict(
            schema=2,
            id=current["job"]["id"],
            version=release["version"],
            switchBy=self.deadline,
            activated=False,
            ok=False,
            reason="busy",
        )

        def invoke():
            return install.external(
                str(self.hook),
                self.root,
                release,
                reply["id"],
                switch_by=self.deadline,
                proof=self.binding["hookWindow"],
            )

        with patch.object(a.time, "time", return_value=self.deadline):
            self.assertEqual(invoke(), "window")
        self.run.assert_not_called()
        for mutation in (
            dict(activated=0),
            dict(activated=True),
            dict(version=__version__),
            dict(schema=2.0),
            dict(switchBy=float(self.deadline)),
            dict(switchBy=self.deadline - 1),
            dict(id="wrong"),
            dict(reason="failed"),
            dict(extra=1),
            dict(ok=0),
        ):
            self.run.return_value = json.dumps({**reply, **mutation}).encode()
            with self.subTest(mutation=mutation), self.assertRaisesRegex(Rejected, "review"):
                invoke()
        self.run.return_value = json.dumps(reply).encode()
        self.assertEqual(invoke(), "busy")
        self.hook.write_bytes(b"changed before handoff")
        with self.assertRaisesRegex(Rejected, "window_unsupported"):
            invoke()

    def test_clock_only_binding_requires_separate_consent(self):
        self.agent.persist(dict(clockOnly=True))
        self.assertEqual(self.view()["item"]["actions"], ["enable_manual", "schedule"])
        with self.assertRaisesRegex(Rejected, "changed"):
            self.preview("enable_daily")
        self.perform("enable_manual")
        self.assertIn("check", self.view()["item"]["actions"])
        self.assertFalse(self.view()["item"]["daily"]["updates"])

    def test_schedule_confirmation_cannot_enable_or_retarget(self):
        desired = dict(timezone="Europe/Paris", times={"deck": "06:10"})
        saved = self.preview("schedule", timing=desired)
        with patch.object(schedules, "apply") as apply:
            with self.assertRaisesRegex(Rejected, "changed"):
                self.apply(dict(saved, timing=dict(desired, times={"deck": "06:20"})))
            apply.assert_not_called()
            self.apply(saved)
            self.assertEqual(apply.call_args.args[-1]["times"], {"deck": "06:10:00"})
        self.assertNotIn("grant", self.agent.state())
        self.latest.assert_not_called()

    def test_hook_uses_own_maintenance_locks(self):
        from contextlib import contextmanager

        events = []

        @contextmanager
        def locks():
            events.append("lock")
            try:
                yield
            finally:
                events.append("unlock")

        self.binding.update(profile="managed", hook="/opt/sample/activate")
        self.path.write_text(json.dumps(self.binding), encoding="utf8")
        self.agent = a.Agent(self.path, self.binding, NS())
        self.assertEqual(self.agent.clocks, self.root)
        with patch.object(self.agent, "locks", locks):
            self.perform("check")
        events.clear()
        with (
            patch.object(self.agent, "locks", locks),
            patch.object(managed, "lifecycle", NS(idle=lambda: events.append("idle")), create=True),
            patch.object(install, "external", side_effect=lambda *_: events.append("activate")),
        ):
            self.assertTrue(self.perform("upgrade"))
        self.assertEqual(events, ["lock", "idle", "unlock", "activate"])
        self.switch.assert_not_called()


class ActivationTests(unittest.TestCase):
    def setUp(self):
        root = self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.jobs = root / "jobs"
        self.jobs.mkdir()
        self.folder = root / "receipt"
        self.folder.mkdir()
        self.web = root / "web"
        self.draft = root / "stage" / "next"
        for base, word in ((self.web, "before"), (self.draft, "after")):
            for kind, count in (("internal", 14), ("public", 3)):
                assets = base / kind
                assets.mkdir(parents=True)
                for n in range(count):
                    (assets / (chr(ord("a") + n) + ".js")).write_text(word, encoding="utf8")
        self.old = root / __version__
        self.new = root / offer()["version"]
        self.old.mkdir()
        self.new.mkdir()
        self.active = self.old
        p = NS(jobs=str(self.jobs), database=str(root / "operations.db"))
        for key in ("roster", "registry", "ops_proof", "portal_proof", "key_meta", "source"):
            f = root / (key + ".txt")
            f.write_text("sample", encoding="utf8")
            setattr(p, key, str(f))
        self.cfg = NS(paths=p, source=p.source, site=NS(unit="example", port=18741))
        from contextlib import closing

        for file in (p.database, self.jobs / "maintenance.sqlite3"):
            with closing(sqlite3.connect(file)) as db, db:
                db.execute("CREATE TABLE events (value INTEGER)")
                db.execute("INSERT INTO events VALUES (1)")
        self.enterContext(patch.object(install, "ROOT", root))
        self.enterContext(patch.object(install, "WEB", self.web))
        for module in (install, schedules):
            self.enterContext(patch.object(module, "trusted", side_effect=fake_stat))
        self.enterContext(patch.object(managed, "lifecycle", NS(idle=lambda: None), create=True))
        self.run = self.enterContext(patch.object(install, "run", return_value=b""))
        self.before = install.web_hash(self.web)
        self.after = install.web_hash(self.draft)

    def link(self, path, expected):
        self.assertEqual(path, self.root / "managed-current")
        if self.active != expected:
            raise Rejected("changed")

    def change(self, path, before, after):
        self.link(path, before)
        self.active = after

    def activate(self):
        with (
            patch.object(install, "flip", self.change),
            patch.object(install, "package_link", self.link),
        ):
            install.activate_managed(
                self.cfg, self.folder, self.old, self.new, self.draft, lambda: None
            )

    def test_verified_state_snapshot_and_combined_switch(self):
        with patch.object(install, "ready") as ready:
            self.activate()
            ready.assert_called_once_with(self.cfg.site, self.new.name)
        self.assertEqual(self.active, self.new)
        self.assertEqual(install.web_hash(self.web), self.after)
        self.assertEqual(install.web_hash(self.draft.parent / "previous"), self.before)
        state = self.folder / "state"
        manifest = json.loads((state / "manifest.json").read_bytes())
        for name in (
            "operations.db",
            "maintenance.sqlite3",
            "config",
            "admins",
            "members",
            "ops-proof",
            "portal-proof",
            "registry",
        ):
            self.assertEqual(manifest[name], sha256((state / name).read_bytes()).hexdigest())
        self.assertTrue(
            all(
                c.args[0] == "systemctl" and c.args[-1] == "example.service"
                for c in self.run.call_args_list
            )
        )

    def test_bad_restart_restores_program_and_ui_without_replacing_data(self):
        from contextlib import closing

        versions = []

        def verify(site, version):
            versions.append(version)
            if version == self.new.name:
                with closing(sqlite3.connect(self.cfg.paths.database)) as db, db:
                    db.execute("INSERT INTO events VALUES (2)")
                raise Rejected("unhealthy")

        with (
            patch.object(install, "ready", side_effect=verify),
            self.assertRaisesRegex(Rejected, "restored"),
        ):
            self.activate()
        self.assertEqual(versions, [self.new.name, self.old.name])
        self.assertEqual(install.web_hash(self.web), self.before)
        self.assertEqual(self.active, self.old)
        with closing(sqlite3.connect(self.cfg.paths.database)) as db:
            self.assertEqual(
                db.execute("SELECT value FROM events ORDER BY value").fetchall(), [(1,), (2,)]
            )

    def test_failure_after_pointer_replace_restores_the_pair_before_restart(self):
        # The atomic rename can succeed and the directory fsync can still fail.
        change = self.change
        transitions = []

        def interrupted(path, before, after):
            change(path, before, after)
            transitions.append(after)
            if after == self.new:
                raise OSError("directory sync failed")

        started = []

        def command(tool, action, *args):
            if action == "start":
                started.append((self.active, install.web_hash(self.web)))

        self.run.side_effect = command
        with (
            patch.object(self, "change", interrupted),
            patch.object(install, "snapshot"),
            patch.object(install, "ready"),
            self.assertRaisesRegex(Rejected, "restored"),
        ):
            self.activate()
        self.assertEqual(transitions, [self.new, self.old])
        self.assertEqual(started, [(self.old, self.before)])
        self.assertEqual(self.active, self.old)
        self.assertEqual(install.web_hash(self.draft), self.after)

    def test_missing_snapshot_or_failed_stop_attempts_restart_on_old_release(self):
        with (
            patch.object(install, "snapshot", side_effect=Rejected("no_backup")),
            patch.object(install, "ready") as ready,
            self.assertRaisesRegex(Rejected, "restored"),
        ):
            self.activate()
        ready.assert_called_once_with(self.cfg.site, self.old.name)
        self.assertEqual(install.web_hash(self.web), self.before)
        self.run.side_effect = [OSError(), b"", b"", b""]
        with patch.object(install, "ready") as ready, self.assertRaisesRegex(Rejected, "restored"):
            self.activate()
        ready.assert_called_once_with(self.cfg.site, self.old.name)

    def test_cannot_claim_recovery_if_old_health_also_fails(self):
        with (
            patch.object(install, "ready", side_effect=OSError()),
            self.assertRaisesRegex(Rejected, "review"),
        ):
            self.activate()

    def test_real_health_requires_version_and_unauthenticated_rejection(self):
        with (
            patch("cpa_deck.managed.first_install.check_portal") as portal,
            patch.object(install.http.client, "HTTPConnection") as ctor,
        ):
            conn = ctor.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps(
                dict(ok=True, service="cpa-deck-managed", version=__version__)
            ).encode()
            install.ready(self.cfg.site, __version__)
            portal.assert_called_once()
            ctor.assert_called_once_with("127.0.0.1", 18741, timeout=3)
            with self.assertRaisesRegex(Rejected, "unhealthy"):
                install.ready(self.cfg.site, self.new.name)
            self.assertEqual(conn.close.call_count, 2)
            original = response.read.return_value
            for value in (b"[]", b"null", original.ljust(1025)):
                response.read.return_value = value
                with self.subTest(size=len(value)), self.assertRaisesRegex(Rejected, "unhealthy"):
                    install.ready(self.cfg.site, __version__)
            self.assertEqual(conn.close.call_count, 5)

    @unittest.skipUnless(os.name == "posix", "Linux release pointers")
    def test_real_pointer_atomic_replace_rejects_drift(self):
        live = self.root / "managed-current"
        live.symlink_to(self.old)
        install.flip(live, self.old, self.new)
        self.assertEqual(live.resolve(strict=True), self.new)
        with self.assertRaisesRegex(Rejected, "changed"):
            install.flip(live, self.old, self.new)

    def test_external_hook_requires_matched_healthy_receipt(self):
        path = self.root / "activate.exe"
        path.write_bytes(b"fixture")
        path.chmod(0o700)
        release = offer()
        job = secrets.token_hex(16)
        result = dict(
            ok=True, id=job, version=release["version"], healthy=True, backupVerified=True
        )
        self.run.return_value = json.dumps(result).encode()
        install.external(path, self.folder, release, job)
        payload = json.loads(self.run.call_args.kwargs["data"])
        self.assertEqual(
            set(payload),
            {"schema", "op", "current", "version", "id", "directory", "hashes", "expected"},
        )
        for edit in (
            dict(ok=1),
            dict(id="another"),
            dict(healthy=False),
            dict(version=__version__),
            dict(backupVerified=False),
        ):
            self.run.return_value = json.dumps({**result, **edit}).encode()
            with self.assertRaisesRegex(Rejected, "review"):
                install.external(path, self.folder, release, job)
