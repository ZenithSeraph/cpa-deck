"""Installation and authorization with synthetic files, a fake manager, and local sockets."""

from contextlib import nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import socket
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from cpa_deck import __version__, auth, schedules, update_setup as setup, updates
from cpa_deck.managed import first_install, maintenance, portal_auth, settings
from cpa_deck.managed.maintenance import Rejected
from tests.managed_support import config_text

agent = setup.agent


class AgentBindingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.units = self.root / "units"
        self.units.mkdir()
        self.state = self.root / "state"
        self.config = self.root / "current.toml"
        self.config.write_text(config_text(), encoding="utf8")
        self.binding = self.root / "binding.json"
        self.runner = self.root / "python"
        self.runner.touch()
        self.executable = self.root / "activate"
        self.executable.touch(mode=0o700)
        self.actor = updates.identity("owner@example.com")

        def fake(p, **kw):
            return Path(p).stat()

        for module in (first_install, agent, setup, schedules):
            self.enterContext(patch.object(module, "trusted", side_effect=fake))
        self.enterContext(patch.object(setup, "absolute", side_effect=str))
        self.enterContext(patch.object(setup.os, "geteuid", return_value=0, create=True))
        self.enterContext(patch.object(schedules, "SYSTEM", self.units))
        self.enterContext(patch.object(agent, "current_owner", return_value=self.actor))
        self.enterContext(patch.object(first_install, "command", return_value="not-found"))
        self.enterContext(patch.object(updates, "SOCKET", self.root / "agent.sock"))
        self.enterContext(patch.object(Path, "is_socket", return_value=True))
        self.manager = self.enterContext(patch.object(setup.install, "run"))
        self.view = dict(times={"deck": "06:15:00"}, timezone="Etc/UTC", deckActive=False)
        self.enterContext(patch.object(schedules, "actual", return_value=self.view))
        self.enterContext(
            patch.object(
                settings, "load", side_effect=lambda p: settings.parse(Path(p).read_bytes(), str(p))
            )
        )

    def bind(self, *, managed=False, **options):
        def info(p, **kwargs):
            return NS(st_mode=0o700) if p == str(self.executable) else Path(p).stat()

        with patch.object(setup, "trusted", side_effect=info):
            setup.provision(
                managed,
                "06:15",
                config=str(self.config),
                runtime=str(self.runner),
                hook=str(self.executable),
                path=str(self.binding),
                state=str(self.state),
                **options,
            )

    def test_manual_binds_only_socket_no_daily_worker(self):
        self.bind()
        self.manager.assert_called_with("systemctl", "enable", "--now", setup.SOCKET)
        self.assertEqual({p.name for p in self.units.iterdir()}, set(setup.NAMES))
        self.assertEqual(agent.read(self.state / "state.json"), {})
        self.assertEqual(agent.read(self.binding)["owner"], self.actor)
        with self.assertRaises(settings.ValidationError):
            self.bind()

    def test_external_protocol_registration_is_reversible_only_while_manual(self):
        self.bind(managed=True, timers={})
        self.enterContext(patch.object(setup.os, "getuid", return_value=0, create=True))
        self.enterContext(patch.object(setup.install, "trusted", return_value=NS(st_mode=0o700)))
        if os.name != "posix":
            self.enterContext(patch.object(agent, "exclusive", side_effect=lambda _: nullcontext()))
        original = agent.read(self.binding)
        digest = sha256(self.executable.read_bytes()).hexdigest()
        previous = self.manager.call_count

        def bind():
            setup.bind_hook_window(self.binding, digest)

        self.view["deckActive"] = True
        with self.assertRaisesRegex(Rejected, "changed"):
            bind()
        self.view["deckActive"] = False
        for status in (
            dict(review=True),
            dict(job=dict(status="running")),
            dict(mode="upgrade"),
            dict(grant="owner"),
        ):
            (self.state / "state.json").write_text(json.dumps(status))
            with self.assertRaisesRegex(Rejected, "review"):
                bind()
        (self.state / "state.json").write_bytes(b"{}")
        with self.assertRaisesRegex(Rejected, "window_unsupported"):
            setup.bind_hook_window(self.binding, "1" * 64)
        self.assertEqual(agent.read(self.binding), original)
        bind()
        expected = dict(original, hookWindow=dict(schema=2, sha256=digest))
        self.assertEqual(agent.read(self.binding), expected)
        bind()
        self.executable.write_bytes(b"changed")
        self.assertFalse(setup.install.window_capable(expected))
        setup.bind_hook_window(self.binding, None)
        self.assertEqual(agent.read(self.binding), original)
        self.assertEqual(self.manager.call_count, previous)

    def test_explicit_utc_matches_systemd_normalized_zone(self):
        self.bind(zone="UTC")
        self.assertIn("06:15:00 UTC", (self.units / setup.TIMER).read_text(encoding="utf8"))
        self.manager.assert_called_with("systemctl", "enable", "--now", setup.SOCKET)

    def test_managed_utc_keeps_existing_second_precision_clocks(self):
        timers = {key: key + ".timer" for key in setup.daily.COMPONENTS}
        legacy = dict(cpa="02:00:22", keeper="02:30:15", billing="03:00:00")
        self.view["times"].update(legacy)
        config = NS(
            paths=NS(jobs=str(self.root / "jobs")),
            site=NS(timezone="UTC"),
            features=NS(scheduled_updates=True),
        )
        with (
            patch.object(settings, "load", return_value=config),
            patch.object(
                schedules, "actual", side_effect=[dict(self.view, times=legacy), self.view]
            ),
        ):
            self.bind(managed=True, timers=timers)
        self.manager.assert_called_with("systemctl", "enable", "--now", setup.SOCKET)
        self.assertEqual(agent.read(self.binding)["timers"], {**timers, "deck": setup.TIMER})
        self.assertEqual({p.name for p in self.units.iterdir()}, set(setup.NAMES))

    def test_missing_parent_and_existing_local_file_never_publish(self):
        path = self.binding
        self.binding = self.root / "missing" / "agent.json"
        with self.assertRaises(FileNotFoundError):
            self.bind()
        self.binding = path
        unit = self.units / setup.TIMER
        unit.write_bytes(b"local")
        with self.assertRaises(settings.ValidationError):
            self.bind()
        self.assertEqual(unit.read_bytes(), b"local")
        self.assertFalse(self.state.exists() or self.binding.exists())
        self.manager.assert_not_called()

    def test_mid_bind_collision_preserves_unrelated_unit_and_can_retry(self):
        original = setup.publish
        local = self.units / setup.SOCKET

        def claim(path, *args):
            if path == local:
                local.write_bytes(b"local")
            original(path, *args)

        with patch.object(setup, "publish", side_effect=claim), self.assertRaises(FileExistsError):
            self.bind()
        self.assertFalse(self.state.exists() or self.binding.exists())
        self.assertEqual(local.read_bytes(), b"local")
        local.unlink()
        self.bind()

    def test_failed_readback_disables_only_new_units(self):
        with self.assertRaises(Rejected):
            self.bind(mode="check", owner="owner@example.com")
        self.manager.assert_any_call("systemctl", "disable", "--now", setup.SOCKET, setup.TIMER)
        self.assertFalse(self.state.exists() or self.binding.exists() or any(self.units.iterdir()))
        self.view["deckActive"] = True
        self.bind(mode="check", owner="owner@example.com")
        self.manager.assert_called_with("systemctl", "enable", "--now", setup.SOCKET, setup.TIMER)
        self.assertEqual(
            agent.read(self.state / "state.json"), dict(mode="check", grant=self.actor)
        )

    def test_config_pointer_preserves_binding_and_can_reverse(self):
        old = str(self.config)
        new = self.root / "next.toml"
        before = dict(
            profile="managed",
            hook=str(self.executable),
            config=old,
            key=secrets.token_hex(32),
            timers=dict(deck=setup.TIMER),
            state=str(self.state),
        )
        self.binding.write_text(json.dumps(before), encoding="utf8")
        new.write_text(config_text(), encoding="utf8")
        with self.assertRaisesRegex(Rejected, "incompatible"):
            setup.rebind_config(self.binding, old, new)
        new.write_bytes(self.config.read_bytes())
        setup.rebind_config(self.binding, old, new)
        self.assertEqual(agent.read(self.binding), dict(before, config=str(new)))
        with self.assertRaisesRegex(Rejected, "changed"):
            setup.rebind_config(self.binding, old, new)
        setup.rebind_config(self.binding, new, old)
        self.assertEqual(agent.read(self.binding), before)

    def test_external_activation_rechecks_one_binding_and_reads_the_actual_timer(self):
        self.bind(managed=True, timers={})
        with (
            patch.object(settings, "_active", None),
            patch.object(maintenance, "allowed", return_value=True) as grant,
        ):
            client = agent.load(self.binding)
            state = client.state()
            client.operation(state, self.actor, "upgrade", secrets.token_hex(16), activation=True)
            # The updater still owns its job lock until the external process exits.
            for _ in range(2):
                client.authorize(self.actor)
                progress = client.view(client.state(), locked=True)
                self.assertEqual(progress["job"]["status"], "running")
                self.assertIsNone(progress["schedule"])
                self.assertEqual(client.effective()["times"]["deck"], "06:15:00")
            self.assertEqual(grant.call_count, 2)
            grant.return_value = False
            with self.assertRaisesRegex(Rejected, "forbidden"):
                client.authorize(self.actor)
            grant.return_value = True
            new = self.root / "next.toml"
            new.write_bytes(self.config.read_bytes())
            setup.rebind_config(self.binding, self.config, new)
            with self.assertRaisesRegex(Rejected, "changed"):
                client.authorize(self.actor)
            setup.rebind_config(self.binding, new, self.config)
            client.authorize(self.actor)


class AgentAuthorityTests(unittest.TestCase):
    def test_snapshot_cannot_authorize_another_actor_or_removed_grant(self):
        config = settings.parse(config_text().encode(), "sample")
        actor = "owner"
        profile = dict(profile="managed")
        principal = dict(enabled=True, globalAdmin=True, memberId=actor)
        with (
            patch.object(portal_auth, "PortalAuth") as auth_class,
            patch.object(settings, "load", return_value=config),
            patch.object(maintenance, "allowed", return_value=True) as allowed,
        ):
            session = auth_class.return_value.principal
            session.return_value = principal
            agent.authorized(profile, config, actor, "assertion")
            session.assert_called_once_with("assertion")
            for value in (
                None,
                dict(principal, enabled=False),
                dict(principal, memberId="other"),
                dict(principal, globalAdmin=False),
            ):
                session.return_value = value
                with self.assertRaisesRegex(Rejected, "forbidden"):
                    agent.authorized(profile, config, actor, "assertion")
            allowed.return_value = False
            with self.assertRaisesRegex(Rejected, "forbidden"):
                agent.authorized(profile, config, actor)

    def test_standalone_requires_both_live_owner_and_verified_assertion(self):
        actor = updates.identity("owner@example.com")
        profile = dict(profile="standalone", config="example", owner=actor)
        with (
            patch.object(auth, "Access") as auth_class,
            patch.object(agent, "current_owner", return_value=actor) as current,
        ):
            auth_class.return_value.verify.return_value = "owner@example.com"
            agent.authorized(profile, None, actor, "assertion")
            auth_class.return_value.verify.return_value = "other@example.com"
            with self.assertRaisesRegex(Rejected, "forbidden"):
                agent.authorized(profile, None, actor, "assertion")
            current.return_value = updates.identity("other@example.com")
            with self.assertRaisesRegex(Rejected, "forbidden"):
                agent.authorized(profile, None, actor)

    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Linux peer credentials")
    def test_live_socket_peer_profile_and_version_must_agree(self):
        host, client = socket.socketpair()
        with host, client:
            self.assertEqual(updates.peer(host), os.getuid())
        instance = NS(managed=True, binding=dict(profile="managed"), call=Mock())
        request = dict(
            version=__version__, profile="managed", actor="owner", data=None, assertion=""
        )

        def accept(actor, data, token, reply):
            reply(200, dict(ok=True))
            return True

        instance.call.side_effect = accept
        for uid, fields, code in (
            (0, {}, 200),
            (0, dict(version="0.0.0"), 409),
            (0, dict(profile="standalone"), 403),
            (1, {}, 403),
        ):
            host, client = socket.socketpair()
            with host, client, patch.object(updates, "peer", return_value=uid):
                client.settimeout(2)
                client.sendall(maintenance.encode(dict(request, **fields)) + b"\n")
                agent.serve(instance, host)
                self.assertEqual(updates.receive(client)["code"], code)
        instance.call.assert_called_once()
