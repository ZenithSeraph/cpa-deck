"""The systemd worker cannot import the installed Deck environment."""

from contextlib import closing
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import bcrypt
import yaml

from cpa_deck.managed import ledger_probe as probe, ledger_worker as worker, settings


class ProbeTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.policy = dict(allow_unpriced_models=False, codex_fast_mode_billing=True)

    def test_preflight_runs_an_isolated_interpreter_only_after_trust_check(self):
        with (
            patch.object(probe, "SYSTEM_PYTHON", sys.executable),
            patch.object(settings, "trusted", return_value=SimpleNamespace(st_mode=0o755)) as trust,
            patch.object(subprocess, "run", wraps=subprocess.run) as run,
        ):
            probe.check_interpreter()
            trust.assert_called_once_with(Path(sys.executable).resolve())
            self.assertEqual(run.call_args.args[0][:5], [sys.executable, "-I", "-S", "-B", "-c"])
            trust.return_value.st_mode = 0o750
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                probe.check_interpreter()
            self.assertEqual(run.call_count, 1)

    def test_worker_pipe_requires_unprivileged_process_and_exact_booleans(self):
        key = "k" * 43

        def check(uid, data):
            stdin = SimpleNamespace(buffer=io.BytesIO(json.dumps(data).encode()))
            with (
                patch.object(worker, "os", SimpleNamespace(geteuid=lambda: uid)),
                patch.object(sys, "argv", ["probe", "--isolated", "installed"]),
                patch.object(sys, "stdin", stdin),
                patch("builtins.print") as log,
            ):
                result = worker.main()
                self.assertNotIn(key, str(log.call_args_list))
                return result

        payload = dict(key=key, policy=self.policy)
        with patch.object(worker, "sandbox") as launch:
            self.assertEqual(check(0, payload), 2)
            for bad in (
                dict(self.policy, allow_unpriced_models=0),
                {},
                dict(self.policy, extra=True),
            ):
                self.assertEqual(check(1001, dict(payload, policy=bad)), 1)
            self.assertEqual(check(1001, dict(payload, key="")), 1)
            launch.assert_not_called()
            self.assertEqual(check(1001, payload), 0)
            launch.assert_called_once_with("installed", key, self.policy)

    def test_worker_rejects_partial_or_oversized_management_replies_and_closes(self):
        with patch.object(worker.http.client, "HTTPConnection") as client:
            connection = client.return_value
            response = connection.getresponse.return_value
            response.status = 200
            limit = 2 * 1024 * 1024
            response.read.return_value = b"{}" + b" " * (limit - 2)
            self.assertEqual(worker.get("/check", "demo"), {})
            client.assert_called_once_with("127.0.0.1", worker.PORT, timeout=3)
            connection.request.assert_called_once_with(
                "GET", "/check", headers={"Authorization": "Bearer demo"}
            )
            response.read.assert_called_once_with(limit + 1)
            response.read.return_value += b" "
            with self.assertRaisesRegex(RuntimeError, "management-response"):
                worker.get("/check", "demo")
            response.status = 206
            with self.assertRaisesRegex(RuntimeError, "management"):
                worker.get("/check", "demo")
            self.assertEqual(connection.close.call_count, 3)
            self.assertEqual(response.read.call_count, 2)

    def test_archive_starts_without_venv_site_packages_or_import_path(self):
        archive = self.root / "probe.pyz"
        probe.worker_archive(archive)
        with ZipFile(archive) as bundle:
            self.assertEqual(
                set(bundle.namelist()),
                {
                    "__main__.py",
                    "cpa_deck/__init__.py",
                    "cpa_deck/managed/__init__.py",
                    "cpa_deck/cpa_api.py",
                    "cpa_deck/managed/ledger_worker.py",
                },
            )
        # Deliberately omit the private pipe payload. The entry point must load
        # and refuse to start CPA, even in an empty directory without site.
        run = subprocess.run(
            [sys.executable, "-I", "-S", "-B", str(archive), "--isolated", "installed"],
            input=b"",
            cwd=self.root,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(run.stderr, b"")
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            self.assertEqual(run.returncode, 1)
            self.assertEqual(run.stdout.strip(), b"probe-error JSONDecodeError")
        else:
            self.assertEqual(run.returncode, 2)
            self.assertEqual(run.stdout, b"")

    def test_parent_hashes_ephemeral_key_and_redirects_only_the_copy(self):
        original = dict(self.policy, state_file="original", request_event_retention_days=14)
        payload = json.loads(probe.prepare(self.root, original))
        raw = (self.root / "config.yaml").read_bytes()
        self.assertNotIn(payload["key"].encode(), raw)
        config = yaml.safe_load(raw)
        self.assertTrue(
            bcrypt.checkpw(payload["key"].encode(), config["management"]["secret-key"].encode())
        )
        self.assertEqual(payload["policy"], self.policy)
        plugin = config["plugins"]["configs"][probe.NAME]
        self.assertEqual(plugin["state_file"], str(self.root / probe.DB))
        self.assertEqual(original["state_file"], "original")
        self.assertEqual(original["request_event_retention_days"], 14)
        self.assertEqual(config["server"]["host"], "127.0.0.1")
        self.assertFalse(config["management"]["allow-remote"])

    def test_worker_checks_the_loaded_binary_and_effective_v8_policy(self):
        folder = self.root / "plugins"
        folder.mkdir()
        (folder / (probe.NAME + ".so")).write_bytes(b"fixture")
        entry = dict(
            id=probe.NAME,
            metadata={"version": "v1.5.6"},
            registered=True,
            enabled=True,
            effective_enabled=True,
            fused=False,
            artifact_sha256=sha256(b"fixture").hexdigest(),
        )
        inventory = dict(plugins_enabled=True, plugins=[entry])
        with (
            patch.object(Path, "cwd", return_value=self.root),
            patch.object(worker.subprocess, "Popen") as start,
            patch.object(worker, "get") as read,
        ):
            process = start.return_value
            process.poll.return_value = None
            read.side_effect = [
                inventory,
                self.policy,
                inventory,
                dict(self.policy, codex_fast_mode_billing=False),
            ]
            worker.sandbox("installed", "example", self.policy)
            self.assertEqual(
                [item.args[0] for item in read.call_args_list],
                [
                    "/v8/management/plugins",
                    "/v8/management/config/plugins/configs/cpa-key-billing",
                ],
            )
            with self.assertRaisesRegex(RuntimeError, "policy-codex_fast_mode_billing"):
                worker.sandbox("installed", "example", self.policy)
            self.assertEqual(process.terminate.call_count, 2)
            self.assertEqual(start.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_worker_accepts_only_exact_release_versions_or_installed(self):
        for value in ("1.0.0", "12.42.4", "installed"):
            self.assertTrue(worker.valid_version(value))
        for value in ("", None, "0", "1.1", "1.1.0-beta", "1.0.0\\n", "v1.0.0"):
            self.assertFalse(worker.valid_version(value))

    def test_copy_and_sandbox_never_depend_on_the_private_release(self):
        root = self.root
        pool = root / "spruce"
        (pool / "billing").mkdir(parents=True)
        source = pool / "billing" / probe.DB
        with closing(sqlite3.connect(source)) as db:
            db.executescript("""
            CREATE TABLE api_keys(scope,plan_id,cycles_json);
            CREATE TABLE plans(id,name,windows_json,currency);
            CREATE TABLE prices(model_id,input_per_1m,output_per_1m,cache_read_per_1m,cache_write_per_1m,currency);
            CREATE TABLE request_events(id,at,scope,total_cost,currency);
            INSERT INTO request_events VALUES(1,0,'fictional',2,'USD');
            """)
        original = source.read_bytes()
        plugin = dict(self.policy, enabled=True, state_file=str(source))
        (pool / "config.yaml").write_text(
            yaml.safe_dump({"plugins": {"configs": {probe.NAME: plugin}}}), encoding="utf-8"
        )
        binary = root / "binary"
        binary.write_bytes(b"fixture")
        paths = SimpleNamespace(
            **dict.fromkeys(
                (
                    "config_root",
                    "data_root",
                    "backups",
                    "key_meta",
                    "roster",
                    "ops_proof",
                    "portal_proof",
                    "database",
                ),
                str(root),
            ),
            cpa_binary=str(binary),
        )
        config = SimpleNamespace(paths=paths, source=str(root / "example.toml"))
        self.enterContext(patch.object(settings, "current", return_value=config))
        self.enterContext(patch.object(probe, "check_interpreter"))
        self.enterContext(patch.object(probe.shutil, "chown", create=True))
        self.enterContext(
            patch.object(
                probe.tempfile,
                "TemporaryDirectory",
                side_effect=lambda prefix, dir: TemporaryDirectory(prefix=prefix, dir=root),
            )
        )
        self.enterContext(patch.object(probe.bcrypt, "hashpw", return_value=b"fixture"))
        change = False
        expected = "installed"

        def simulate(command, *, input, **kwargs):
            archive = Path(command[-3])
            self.assertEqual(
                command[-7:],
                ["/usr/bin/python3", "-I", "-S", "-B", str(archive), "--isolated", expected],
            )
            self.assertNotIn(str(Path(probe.__file__).parent), " ".join(command))
            self.assertNotIn(json.loads(input)["key"], " ".join(command))
            self.assertEqual(archive.stat().st_mode & 0o222, 0)
            work = archive.parent / "work"
            for rule in (
                "--pipe",
                "User=nobody",
                "Group=nogroup",
                "PrivateNetwork=yes",
                "NoNewPrivileges=yes",
                "ProtectSystem=strict",
                "ReadWritePaths=" + str(work),
            ):
                self.assertIn(rule, command)
            with closing(sqlite3.connect(work / probe.DB)) as copy:
                if change == "schema":
                    copy.execute("CREATE TABLE added (n INTEGER)")
                    copy.commit()
                elif change:
                    copy.execute("DELETE FROM request_events")
                    copy.commit()
            return subprocess.CompletedProcess(command, 0, "", "")

        self.enterContext(patch.object(probe.subprocess, "run", side_effect=simulate))
        probe.probe("spruce", binary, "installed")
        expected = "1.1.0"
        probe.probe("spruce", binary, expected)
        change = "schema"
        with self.assertRaisesRegex(RuntimeError, "schema-change"):
            probe.probe("spruce", binary, expected)
        with self.assertRaisesRegex(RuntimeError, "input"):
            probe.probe("spruce", binary, "1.1.0 --flag")
        expected = "installed"
        change = True
        with self.assertRaisesRegex(RuntimeError, "changed-request_events"):
            probe.probe("spruce", binary, "installed")
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(list(root.glob("cpa-ledger-*")), [])
