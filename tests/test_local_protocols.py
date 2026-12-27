"""Local adapters, locks and framed replies. No running installation required."""

from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import MagicMock, patch

from cpa_deck import __version__, update_agent, update_install, updates
from cpa_deck.managed import keeper_scope, maintenance, recovery


class AdapterTests(unittest.TestCase):
    def test_keeper_body_rules_match_only_the_registered_actions(self):
        empty = {
            "DELETE": [
                ("pricing/models", "billing"),
                ("quota/history/item/cycles/2", "deleteQuotaHistory"),
                ("auth/sessions/" + "a" * 64, "sessions"),
                ("usage/identities/82/subscription-billing", "subscriptions"),
            ],
            "POST": [
                ("quota/inspection", "refresh"),
                ("ranking/sync", "ranking"),
                ("ranking/register/complete", "ranking"),
                ("ranking/register/cancel", "ranking"),
                ("usage/identities/demo/stats/reset", "resetStats"),
            ],
        }
        for method, actions in empty.items():
            for path, grant in actions:
                with self.subTest(method=method, path=path):
                    query = "model=demo" if path == "pricing/models" else ""
                    self.assertTrue(keeper_scope.target(method, path, query, ()))
                    self.assertEqual(keeper_scope.required(method, path), (grant,))
                    self.assertTrue(keeper_scope.empty_body(method, path))
                    self.assertFalse(keeper_scope.empty_body("GET", path))
        for method, path in (
            ("POST", "quota/refresh"),
            ("PATCH", "credentials/status"),
            ("PUT", "pricing/models"),
        ):
            self.assertFalse(keeper_scope.empty_body(method, path))

    def test_update_frames_are_bounded_and_must_have_unique_fields(self):
        sock = MagicMock()
        for body in (
            b"{}",
            b"[]\n",
            b'{"code":403,"code":200}\n',
            b"{}".ljust(updates.LIMIT) + b"\n",
        ):
            with (
                self.subTest(size=len(body)),
                self.assertRaises((maintenance.Rejected, ValueError)),
            ):
                sock.makefile.return_value = BytesIO(body)
                updates.receive(sock)
        sock.makefile.return_value = BytesIO(b"{}".ljust(updates.LIMIT - 1) + b"\n")
        self.assertEqual(updates.receive(sock), {})

    def test_update_proof_is_sent_only_to_the_verified_peer_on_apply(self):
        with (
            patch.object(updates, "bound", return_value=True),
            patch.object(updates, "socket") as factory,
            patch.object(updates, "peer", return_value=9) as peer,
        ):
            client = factory.socket.return_value.__enter__.return_value
            with self.assertRaisesRegex(maintenance.Rejected, "forbidden"):
                updates.exchange("managed", "owner", dict(phase="apply"), "example")
            client.sendall.assert_not_called()
            peer.return_value = 0
            for scope in ("managed", "standalone"):
                for phase in (None, "preview", "apply"):
                    data = None if not phase else {"phase": phase}
                    client.makefile.return_value = BytesIO(
                        b'{"code":202,"body":{"ok":true}}' + b"\n"
                    )
                    self.assertEqual(
                        updates.exchange(scope, "owner", data, "example"), (202, {"ok": True})
                    )
                    frame = client.sendall.call_args.args[0]
                    self.assertTrue(frame.endswith(b"\n"))
                    self.assertEqual(
                        json.loads(frame),
                        dict(
                            profile=scope,
                            actor="owner",
                            data=data,
                            assertion="example" if phase == "apply" else "",
                            version=__version__,
                        ),
                    )
            self.assertEqual(client.sendall.call_count, 6)
            with self.assertRaisesRegex(maintenance.Rejected, "invalid"):
                updates.exchange("managed", "owner", {"phase": "apply"}, "x" * updates.LIMIT)
            self.assertEqual(client.sendall.call_count, 6)

    @unittest.skipUnless(os.name == "posix", "Linux adapter pipes")
    def test_real_pipe_accepts_chunked_input_and_reaps_invalid_adapters(self):
        # Replace only the external adapter. The selector, pipe I/O and process are real.
        spawn = subprocess.Popen
        cfg = NS(features=NS(maintenance=True), paths=NS(maintenance_adapter="/example/adapter"))
        payload = dict(op="status", info="a" * 12_000)
        processes = []

        def child(command, **opts):
            self.assertEqual(command, [cfg.paths.maintenance_adapter])
            proc = spawn([sys.executable, "-I", "-B", "-c", script], **opts)
            processes.append(proc)
            return proc

        with (
            patch.object(maintenance, "trusted", return_value=NS(st_mode=0o100700)),
            patch.object(maintenance.subprocess, "Popen", side_effect=child),
        ):
            script = 'import json,sys; assert len(json.load(sys.stdin)["info"])==12000; print(\'{"schema":1}\')'
            self.assertEqual(maintenance.exchange(cfg, payload), dict(schema=1))
            for script in (
                "print('{\"schema\":true}')",
                'print(\'{"schema":2,"schema":1}\')',
                'print("x"*70000)',
                "raise SystemExit(3)",
            ):
                with self.subTest(program=script), self.assertRaises(maintenance.Rejected):
                    maintenance.exchange(cfg, payload)
            with self.assertRaises(maintenance.Rejected):
                maintenance.exchange(cfg, dict(op="status", info="a" * 16384))
        self.assertEqual(len(processes), 5)
        for process in processes:
            self.assertIsNotNone(process.poll())
            self.assertTrue(process.stdout.closed and process.stdin.closed)

    @unittest.skipUnless(os.name == "posix", "Linux flock")
    def test_two_contenders_and_exception_release_for_each_lock(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)

            def local_open(path, mode):
                self.assertEqual(path, "/run/cpa-deck-upgrade.lock")
                return (root / "upgrade.lock").open(mode)

            with patch.object(update_install, "open", local_open, create=True):
                for factory in (
                    lambda: recovery.locked(root),
                    lambda: update_agent.exclusive(root),
                    update_install.upgrade_lock,
                ):
                    with self.assertRaises(InterruptedError), factory():
                        with self.assertRaisesRegex(maintenance.Rejected, "busy"), factory():
                            self.fail("concurrent writer")
                        raise InterruptedError
                    with factory():
                        pass
