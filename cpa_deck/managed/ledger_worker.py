"""Child of the managed ledger probe. Only Python's standard library is available."""

import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from ..cpa_api import BILLING_CONFIG, PLUGINS, active_billing, read_reply

NAME = "cpa-key-billing"
PORT = 17899


def valid_version(value):
    return isinstance(value, str) and (
        value == "installed" or re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,8}){2}", value)
    )


def require(value, phase):
    if not value:
        raise RuntimeError(phase)


def get(path, key):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=3)
    try:
        c.request("GET", path, headers={"Authorization": "Bearer " + key})
        res = c.getresponse()
        require(res.status == 200, "management")
        limit = 2 * 1024 * 1024
        raw = read_reply(res, limit)
        require(len(raw) <= limit, "management-response")
        return json.loads(raw)
    finally:
        c.close()


POLICIES = ("allow_unpriced_models", "codex_fast_mode_billing")


def sandbox(version, key, expected):
    folder = Path.cwd()
    proc = subprocess.Popen(
        [str(folder / "cliproxy"), "-config", str(folder / "config.yaml")],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(80):
            require(proc.poll() is None, "process")
            try:
                active = active_billing(get(PLUGINS, key))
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
            == hashlib.sha256((folder / "plugins" / (NAME + ".so")).read_bytes()).hexdigest(),
            "version",
        )
        settings = get(BILLING_CONFIG, key)
        require(isinstance(settings, dict), "plugin-config")
        for opt in POLICIES:
            require(settings.get(opt) is expected[opt], "policy-" + opt)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(12)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise RuntimeError("shutdown")


def main():
    if (
        not hasattr(os, "geteuid")
        or os.geteuid() == 0
        or len(sys.argv) != 3
        or sys.argv[1] != "--isolated"
        or not valid_version(sys.argv[2])
    ):
        return 2
    try:
        payload = json.loads(sys.stdin.buffer.read(1024))
        key = payload["key"]
        expected = payload["policy"]
        require(isinstance(key, str) and re.fullmatch("[a-zA-Z0-9_-]{43}", key), "key")
        require(
            set(expected) == set(POLICIES) and all(type(v) is bool for v in expected.values()),
            "policy",
        )
        sandbox(sys.argv[2], key, expected)
    except Exception as exc:
        print("probe-error", type(exc).__name__)
        return 1
    return 0
