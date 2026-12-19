"""Migrate a consistent copy in a network-isolated CPA. Never mount the live ledger in CPA."""

import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

import bcrypt
import yaml

from .ledger_worker import NAME, POLICIES, PORT, require, valid_version

DB = "key-billing-v1.db"
SYSTEM_PYTHON = "/usr/bin/python3"
ISOLATION = ("-I", "-S", "-B")


def check_interpreter():
    from .settings import trusted

    executable = Path(SYSTEM_PYTHON)
    info = trusted(executable.resolve(strict=True))
    require(
        info.st_mode & 0o001 and os.access(executable, os.X_OK), "probe interpreter unavailable"
    )
    test = subprocess.run(
        [
            SYSTEM_PYTHON,
            *ISOLATION,
            "-c",
            "import hashlib, http.client, json, subprocess, sys, zipimport\n"
            "sys.exit(sys.version_info < (3, 11))",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10,
    )
    require(test.returncode == 0, "ledger checks require system Python 3.11+")


def worker_archive(destination):
    """Package just the child and the shared API contract, without site packages."""
    package = Path(__file__).resolve().parents[1]
    with ZipFile(destination, "x") as bundle:
        bundle.writestr(
            "__main__.py",
            "from cpa_deck.managed.ledger_worker import main\nraise SystemExit(main())\n",
        )
        bundle.writestr("cpa_deck/__init__.py", "")
        bundle.writestr("cpa_deck/managed/__init__.py", "")
        for name in ("cpa_api.py", "managed/ledger_worker.py"):
            bundle.writestr("cpa_deck/" + name, (package / name).read_bytes())


def prepare(folder, settings):
    # Only the privileged parent needs bcrypt and PyYAML. The ephemeral
    # management credential goes to the child through systemd-run --pipe.
    key = secrets.token_urlsafe(32)
    plugin = dict(settings)
    plugin["state_file"] = str(folder / DB)
    # Freeze the rolling cleanup window for the migration comparison only.
    plugin["request_event_retention_days"] = 3650
    cfg = {
        "config-version": 8,
        "server": {"host": "127.0.0.1", "port": PORT},
        "access": {"api-keys": [secrets.token_hex(24)]},
        "oauth": {"auth-dir": str(folder / "auth")},
        "management": {
            "allow-remote": False,
            "disable-control-panel": True,
            "secret-key": bcrypt.hashpw(key.encode(), bcrypt.gensalt()).decode(),
        },
        "plugins": {"enabled": True, "dir": str(folder / "plugins"), "configs": {NAME: plugin}},
    }
    (folder / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    policy = {opt: plugin.get(opt, False) for opt in POLICIES}
    require(all(type(v) is bool for v in policy.values()), "policy")
    return json.dumps({"key": key, "policy": policy})


def fingerprint(file):
    with sqlite3.connect(file.as_uri() + "?mode=ro", uri=True) as db:
        require(db.execute("pragma quick_check").fetchone() == ("ok",), "integrity")
        version = db.execute("pragma user_version").fetchone()[0]
        result = {}
        for table, fields in (
            ("api_keys", "scope,plan_id,cycles_json"),
            ("plans", "id,name,windows_json,currency"),
            (
                "prices",
                "model_id,input_per_1m,output_per_1m,cache_read_per_1m,cache_write_per_1m,currency",
            ),
            ("request_events", "id,at,scope,total_cost,currency"),
        ):
            h = hashlib.sha256()
            for row in db.execute(f"SELECT {fields} FROM {table} ORDER BY 1"):
                h.update(repr(row).encode())
            result[table] = h.digest()
    db.close()
    return version, result


def probe(pool, candidate, version):
    require(
        re.fullmatch("[a-z][a-z0-9]{1,19}", pool) and valid_version(version),
        "input",
    )
    from .settings import current

    check_interpreter()
    cfg = current()
    paths = cfg.paths
    root = Path(paths.data_root, pool)
    src = root / "billing" / DB
    require(
        src.is_file()
        and src.resolve() == src
        and candidate.is_file()
        and not candidate.is_symlink(),
        "paths",
    )
    live = yaml.safe_load(Path(paths.config_root, pool, "config.yaml").read_bytes())
    settings = live["plugins"]["configs"][NAME]
    require(
        settings["state_file"] == str(src)
        and settings.get("enabled")
        and not settings.get("allow_unpriced_models"),
        "guard",
    )
    with tempfile.TemporaryDirectory(prefix="cpa-ledger-", dir="/var/cache") as work:
        stage = Path(work)
        archive = stage / "probe.pyz"
        worker_archive(archive)
        shutil.chown(archive, group="nogroup")
        archive.chmod(0o440)
        work = stage / "work"
        work.mkdir(mode=0o700)
        file = work / DB
        with (
            sqlite3.connect(src.as_uri() + "?mode=ro", uri=True) as source,
            sqlite3.connect(file) as copy,
        ):
            source.backup(copy, pages=256, sleep=0.02)
        source.close()
        copy.close()
        old_version, before = fingerprint(file)
        if version != "installed":
            from .stack_adapter import schema

            old_schema = schema(file)
        shutil.copyfile(paths.cpa_binary, work / "cliproxy")
        (work / "plugins").mkdir()
        (work / "auth").mkdir()
        shutil.copyfile(candidate, work / "plugins" / (NAME + ".so"))
        payload = prepare(work, settings)
        for path in list(work.rglob("*")) + [work]:
            path.chmod(0o700 if path.is_dir() or path.name == "cliproxy" else 0o600)
            shutil.chown(path, user="nobody", group="nogroup")
        # Only the scratch directory is writable by the child. The parent
        # stays root-owned and cannot be listed or modified by the child.
        shutil.chown(stage, group="nogroup")
        stage.chmod(0o710)
        command = [
            "systemd-run",
            "--quiet",
            "--collect",
            "--wait",
            "--pipe",
            "--service-type=exec",
            "--working-directory=" + str(work),
            "--setenv=HOME=" + str(work),
        ]
        for rule in (
            "User=nobody",
            "Group=nogroup",
            "UMask=0077",
            "NoNewPrivileges=yes",
            "PrivateNetwork=yes",
            "PrivateTmp=yes",
            "PrivateDevices=yes",
            "ProtectHome=yes",
            "ProtectSystem=strict",
            "ProtectKernelTunables=yes",
            "ProtectControlGroups=yes",
            "ReadWritePaths=" + str(work),
            "RuntimeMaxSec=65",
            "MemoryMax=768M",
            "TasksMax=96",
            "InaccessiblePaths="
            + " ".join(
                "-" + p
                for p in [
                    paths.config_root,
                    paths.data_root,
                    paths.backups,
                    cfg.source,
                    paths.key_meta,
                    paths.roster,
                    paths.ops_proof,
                    paths.portal_proof,
                    paths.database,
                    "/run/docker.sock",
                ]
            ),
            "RestrictAddressFamilies=AF_INET AF_INET6",
        ):
            command += ["-p", rule]
        command += [SYSTEM_PYTHON, *ISOLATION, str(archive), "--isolated", version]
        run = subprocess.run(command, input=payload, capture_output=True, text=True, timeout=90)
        if run.returncode:
            phase = next(
                (
                    s
                    for s in run.stdout.splitlines()
                    if re.fullmatch(r"probe-error [A-Za-z0-9_-]+", s)
                ),
                "sandbox",
            )
            raise RuntimeError(phase)
        require(file.is_file() and not file.is_symlink(), "database")
        new_version, after = fingerprint(file)
        require(new_version >= old_version, "schema-downgrade")
        if version != "installed":
            require(new_version == old_version and old_schema == schema(file), "schema-change")
        for table in before:
            require(before[table] == after[table], "changed-" + table)
