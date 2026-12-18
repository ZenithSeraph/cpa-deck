"""Migrate a consistent copy in a network-isolated CPA. Never mount the live ledger in CPA."""

import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

NAME = "cpa-key-billing"
DB = "key-billing-v1.db"
PORT = 17899


def require(value, phase):
    if not value:
        raise RuntimeError(phase)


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


def get(path, key):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=3)
    try:
        c.request("GET", path, headers={"Authorization": "Bearer " + key})
        res = c.getresponse()
        require(res.status == 200, "management")
        return json.loads(res.read())
    finally:
        c.close()


def sandbox(version):
    import bcrypt

    folder = Path.cwd()
    key = secrets.token_urlsafe(32)
    plugin = json.loads(Path("settings").read_text())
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
    Path("config.yaml").write_text(yaml.safe_dump(cfg))
    proc = subprocess.Popen(
        [str(folder / "cliproxy"), "-config", str(folder / "config.yaml")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(80):
            require(proc.poll() is None, "process")
            try:
                data = get("/v8/management/plugins", key)
                rows = data["plugins"] if isinstance(data, dict) else data
                active = next((r for r in rows if r["id"] == NAME and r["effective_enabled"]), None)
                if active:
                    break
            except (ConnectionError, TimeoutError):
                pass
            time.sleep(0.25)
        else:
            raise RuntimeError("startup")
        actual = active["metadata"]["version"].lstrip("v")
        require(
            (
                actual == version
                or (version == "installed" and re.fullmatch(r"\d+\.\d+\.\d+", actual))
            )
            and active["registered"]
            and not active["fused"]
            and active["artifact_sha256"]
            == hashlib.sha256(Path("plugins", NAME + ".so").read_bytes()).hexdigest(),
            "version",
        )
        settings = get("/v0/management/plugins/" + NAME + "/config", key)
        if "config" in settings:
            settings = settings["config"]
        for opt in ("allow_unpriced_models", "codex_fast_mode_billing"):
            require(settings.get(opt) is plugin.get(opt, False), "policy-" + opt)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(12)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise RuntimeError("shutdown")


def probe(pool, candidate, version):
    require(
        re.fullmatch("[a-z][a-z0-9]{1,19}", pool)
        and (version == "installed" or re.fullmatch(r"\d+\.\d+\.\d+", version)),
        "input",
    )
    from .settings import current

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
        work = Path(work)
        file = work / DB
        with (
            sqlite3.connect(src.as_uri() + "?mode=ro", uri=True) as source,
            sqlite3.connect(file) as copy,
        ):
            source.backup(copy, pages=256, sleep=0.02)
        source.close()
        copy.close()
        old_version, before = fingerprint(file)
        shutil.copyfile(paths.cpa_binary, work / "cliproxy")
        (work / "plugins").mkdir()
        (work / "auth").mkdir()
        shutil.copyfile(candidate, work / "plugins" / (NAME + ".so"))
        (work / "settings").write_text(json.dumps(settings))
        for path in list(work.rglob("*")) + [work]:
            path.chmod(0o700 if path.is_dir() or path.name == "cliproxy" else 0o600)
            shutil.chown(path, user="nobody", group="nogroup")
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
        command += [
            sys.executable,
            "-I",
            "-B",
            str(Path(__file__).resolve()),
            "--isolated",
            version,
        ]
        run = subprocess.run(command, capture_output=True, text=True, timeout=90)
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
        for table in before:
            require(before[table] == after[table], "changed-" + table)


if __name__ == "__main__":
    if os.geteuid() == 0 or sys.argv[1:] != ["--isolated", "installed"]:
        sys.exit(2)
    try:
        sandbox("installed")
    except Exception as exc:
        print("probe-error", type(exc).__name__)
        sys.exit(1)
