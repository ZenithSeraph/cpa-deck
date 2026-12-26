"""Quota policy for file-backed Codex OAuth credentials. No model probes or credit resets."""

import contextlib
import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from ..plans import WINDOW_KEYS, sampled_since, weekly_only
from . import ops_runtime
from .settings import current

# Serialize only credential transitions. No lock is held during Keeper polling.
_LOCKS = {}
# Keeper's identity mirror is asynchronous. Bridge a successful resume only
# until its next metadata sync; never use this hint to authorize a write.
_RESUMED = {}


def obsolete_window(plan, key, seconds):
    # Dedicated model and feature limits keep their own windows.
    return seconds == 18000 and key in WINDOW_KEYS and weekly_only(plan)


def main_windows(account):
    for w in account.get("windows", []):
        key, seconds = w.get("key"), w.get("windowSeconds")
        if (
            key in WINDOW_KEYS
            and seconds
            and not obsolete_window(account.get("plan"), key, seconds)
        ):
            yield w


def invalid_reset(window):
    # A missing reset date is supported. A supplied but unreadable date
    # cannot establish that this is still the current quota period.
    return bool(window.get("invalidReset"))


def exhausted(account, now):
    """True = stop, False = confirmed usable, None = insufficient evidence."""
    windows = list(main_windows(account))
    if not windows or account.get("windowConflict") or account.get("status") != "completed":
        return None
    ready = not weekly_only(account.get("plan")) or any(
        w["windowSeconds"] == 604800 for w in windows
    )
    for window in windows:
        used = window.get("usedPct")
        if invalid_reset(window) or (
            window.get("resetAt") is not None and window["resetAt"] <= now
        ):
            ready = False
            continue
        valid = type(used) in (int, float) and 0 <= used <= 1e12
        if (valid and used >= 100) or window.get("limitReached") is True:
            return True
        if not valid or window.get("allowed") is not True:
            ready = False
    return False if ready else None


def header_hit(cfg, since, connect):
    """A recent main-limit header can bring a check forward, never change state."""
    try:
        with connect(os.path.join(cfg["keeperDataDir"], "app.db")) as db:
            indexes = db.execute(
                "SELECT identity FROM usage_identities WHERE lower(type)='codex' "
                "AND lower(auth_type_name)='oauth' AND coalesce(is_deleted,0)=0 "
                "AND coalesce(disabled,0)=0"
            ).fetchall()
        if not indexes:
            return False
        with connect(cfg["billingDataFile"]) as db:
            # Equality on the first four columns keeps this an indexed range read.
            now = time.time_ns()
            return any(
                db.execute(
                    "SELECT 1 FROM quota_report_windows WHERE auth_index=? AND provider='codex' "
                    "AND limit_key='codex' AND seconds=? AND at>? AND at<=? "
                    "AND used_percent>=100 AND reset_at>? LIMIT 1",
                    (index, seconds, since * 10**9, now, now),
                ).fetchone()
                for (index,) in indexes
                for seconds in (18000, 604800)
            )
    except (sqlite3.Error, OSError, KeyError):
        # Empty pools and older Billing versions still use the normal Keeper cycle.
        return False


def pool_lock(pool):
    # Pool identifiers come only from the validated registry.
    return _LOCKS.setdefault(str(pool), threading.RLock())


class ProtectedAccount(PermissionError):
    pass


@contextlib.contextmanager
def delegated_edit(cfg, targets, *, all_files=False):
    """Check and forward under the same per-pool lock as automatic pauses."""
    with pool_lock(cfg["id"]):
        with ops_runtime.db() as db:
            locked = db.execute(
                "SELECT auth_index,name_hash FROM codex_quota_pauses WHERE pool=?",
                (str(cfg["id"]),),
            ).fetchall()
        names = {value.strip() for value in targets if isinstance(value, str) and value.strip()}
        hashes = {_digest(name) for name in names}
        if locked and (all_files or not names or any(i in names or h in hashes for i, h in locked)):
            raise ProtectedAccount(
                "所选账号已自动暂停。可等待额度恢复，或在本池概览确认恢复后再操作。"
            )
        yield


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _binding(cfg, row):
    return _digest(json.dumps([cfg["slug"], row["file_name"], row.get("account_id") or ""]))


def policy(cfg):
    """An untouched pool is protected. Bind an operator's confirmation to the exact paused set."""
    if not current().features.quota_guard:
        return {"enabled": False, "paused": len(pauses(cfg["id"])), "version": ""}
    with ops_runtime.db() as db:
        row = db.execute(
            "SELECT enabled,revision FROM codex_quota_policy WHERE pool=? AND slug=?",
            (cfg["id"], cfg["slug"]),
        ).fetchone()
        paused = db.execute(
            "SELECT auth_index,binding,paused_at,version FROM codex_quota_pauses "
            "WHERE pool=? ORDER BY auth_index",
            (cfg["id"],),
        ).fetchall()
    enabled, revision = row or (1, 0)
    stamp = [cfg["id"], cfg["slug"], revision, [tuple(p) for p in paused]]
    return {
        "enabled": bool(enabled),
        "paused": len(paused),
        "version": _digest(json.dumps(stamp))[:24],
    }


def configure(cfg, action, expected, get_rows, request, epoch, *, authorize=None):
    def verify():
        if authorize and not authorize():
            raise PermissionError("pool access changed")

    def checked_request(operation, target):
        if operation == "status":
            verify()
        return request(operation, target)

    """Serialize with CPA status edits. An explicit resume applies only to owned pauses at confirmation."""
    if not current().features.quota_guard:
        raise PermissionError("guard is disabled")
    with pool_lock(cfg["id"]):
        before = policy(cfg)
        if before["version"] != expected:
            return None
        enabled = action == "enable"
        resume = action == "disable-resume"
        if action not in ("enable", "disable-wait", "disable-resume"):
            raise ValueError("invalid quota policy action")
        if (resume and not before["paused"]) or (enabled and before["enabled"]):
            return None
        verify()
        rows = get_rows(cfg) if resume else []
        verify()
        if enabled != before["enabled"]:
            with ops_runtime.db() as db:
                db.execute(
                    "INSERT INTO codex_quota_policy(pool,slug,enabled,revision) VALUES (?,?,?,1) "
                    "ON CONFLICT(pool,slug) DO UPDATE SET enabled=excluded.enabled, revision=revision+1",
                    (cfg["id"], cfg["slug"], int(enabled)),
                )
        resumed = 0
        for row in rows:
            if not row.get("autoPaused"):
                continue
            try:
                if _transition(
                    cfg, row, None, False, checked_request, epoch, int(time.time()), immediate=True
                ):
                    resumed += 1
            except Exception:
                # Do not replay state-changing calls. Report any unconfirmed transitions to the operator.
                continue
        return {
            "guard": policy(cfg),
            "resumed": resumed,
            "unconfirmed": before["paused"] - resumed if resume else 0,
        }


def pauses(pool):
    with ops_runtime.db() as db:
        return {
            r["auth_index"]: dict(r)
            for r in db.execute("SELECT * FROM codex_quota_pauses WHERE pool=?", (str(pool),))
        }


def _forget(pool, index):
    with ops_runtime.db() as db:
        db.execute(
            "DELETE FROM codex_quota_pauses WHERE pool=? AND auth_index=?", (str(pool), index)
        )


def operator_changed(pool, names, index=""):
    """Forget only the operator's exact targets while holding the pool lock."""
    pool = str(pool)
    hashes = {_digest(n.strip()) for n in names if isinstance(n, str) and n.strip()}
    if hashes:
        with ops_runtime.db() as db:
            db.executemany(
                "DELETE FROM codex_quota_pauses WHERE pool=? AND name_hash=? "
                "AND (?='' OR auth_index=?)",
                [(pool, h, index, index) for h in hashes],
            )
        for h in hashes:
            _RESUMED.pop((pool, h), None)
    elif index:
        _forget(pool, index)


def manual_status(pool, body, send):
    """An acknowledged manual edit takes precedence, even a repeated disable."""
    with pool_lock(pool):
        response = send()
        if 200 <= response[0] < 300:
            data = json.loads(body)
            operator_changed(pool, [data.get("name")], str(data.get("auth_index") or "").strip())
        return response


def _target(row):
    return {"name": row["file_name"], "auth_index": row["identity"]}


def _credential(request, row):
    target = _target(row)
    listing = request("list", target)["files"]
    matches = [c for c in listing if all(c.get(k) == v for k, v in target.items())]
    if len(matches) != 1:
        raise ValueError("Codex credential changed")
    item = matches[0]
    account = (item.get("id_token") or {}).get("chatgpt_account_id")
    if (
        item.get("provider") != "codex"
        or item.get("account_type") != "oauth"
        or item.get("source") != "file"
        or item.get("runtime_only")
        or not item.get("modtime")
        or type(item.get("disabled")) is not bool
        or (row.get("account_id") and account != row["account_id"])
    ):
        raise ValueError("Codex account mismatch")
    return item


def _record(cfg, row, windows, when):
    with ops_runtime.db() as db:
        db.execute(
            "INSERT INTO codex_quota_pauses "
            "(pool, auth_index, binding, name_hash, paused_at, windows, version, renew_tried) "
            "VALUES (?,?,?,?,?,?,'',0)",
            (
                cfg["id"],
                row["identity"],
                _binding(cfg, row),
                _digest(row["file_name"]),
                when,
                json.dumps(sorted(windows)),
            ),
        )


def _version(cfg, row, version):
    with ops_runtime.db() as db:
        db.execute(
            "UPDATE codex_quota_pauses SET version=?,renew_tried=0 WHERE pool=? AND auth_index=?",
            (version, cfg["id"], row["identity"]),
        )


def _event(cfg, title, detail, status="succeeded"):
    ops_runtime.emit_event("quota_refresh", cfg["id"], status, {"title": title, "detail": detail})


def _owned(cfg, row, marker, current, epoch):
    # A pending record covers an interrupted status write. Never claim a
    # pre-existing disable or a later replacement of the credential.
    version = current["modtime"]
    ok = (
        current["disabled"]
        and marker["binding"] == _binding(cfg, row)
        and (
            version == marker["version"]
            if marker["version"]
            else marker["paused_at"] <= (epoch(version) or 0) <= marker["paused_at"] + 60
        )
    )
    if not ok:
        _forget(cfg["id"], row["identity"])
        _event(cfg, "已停止自动恢复", "账号状态或凭据已变更，保留当前设置。")
    elif not marker["version"]:
        _version(cfg, row, version)
    return ok


def _renew_if_due(cfg, row, marker, request, epoch, now):
    # An idle disabled OAuth file may outlive its access token. Let CPA perform
    # its own refresh, at most once per file version, without ever enabling it.
    name = row["file_name"]
    if marker["renew_tried"] or Path(name).name != name or not name.endswith(".json"):
        return
    path = Path(cfg["authDir"]) / name
    if path.is_symlink() or not path.is_file():
        return
    meta = json.loads(path.read_bytes())
    expires = epoch(meta.get("expired"))
    if (
        not expires
        or expires > now + 120
        or not meta.get("refresh_token")
        or not meta.get("disabled")
    ):
        return
    del meta
    current = _credential(request, row)
    if not _owned(cfg, row, marker, current, epoch) or current.get("requires_sign_in"):
        return
    with ops_runtime.db() as db:
        db.execute(
            "UPDATE codex_quota_pauses SET renew_tried=1 WHERE pool=? AND auth_index=?",
            (cfg["id"], row["identity"]),
        )
    request("refresh", _target(row))
    fresh = _credential(request, row)
    if not fresh["disabled"] or fresh["modtime"] == current["modtime"]:
        raise RuntimeError("paused credential renewal unconfirmed")
    _version(cfg, row, fresh["modtime"])


def tracked(cfg, rows):
    owned = pauses(cfg["id"])
    result = []
    # Keep the metadata and the cache in the same one-row-per-identity order.
    # Two source records for one identity cannot identify a unique credential.
    by_identity = {}
    for row in rows:
        index = row["identity"]
        by_identity[index] = None if index in by_identity else row
    for index, row in by_identity.items():
        if row is None:
            result.append(
                dict(identity=index, name="Codex account", autoPaused=False, ambiguous=True)
            )
            continue
        marker = owned.get(index)
        row["autoPaused"] = bool(marker and marker["binding"] == _binding(cfg, row))
        if row.get("disabled") and not row["autoPaused"]:
            key = (str(cfg["id"]), _digest(row.get("file_name") or ""))
            binding, until = _RESUMED.get(key, (None, 0))
            if until <= time.monotonic() or binding != _binding(cfg, row):
                continue
        result.append(row)
    return result


def verified_pauses(cfg, rows):
    """Only finalized, unchanged pause records permit explicit recovery or a banked reset."""
    owned = pauses(cfg["id"])
    for row in rows:
        marker = owned.get(row["identity"])
        row["autoPaused"] = bool(
            row["disabled"]
            and marker
            and marker["version"]
            and marker["version"] == row["revision"]
            and marker["binding"] == _binding(cfg, row)
        )
    return rows


def prepare(cfg, rows, request, epoch):
    if not current().features.quota_guard:
        return
    if not any(r["autoPaused"] for r in rows):
        return
    with pool_lock(cfg["id"]):
        owned = pauses(cfg["id"])
        for row in rows:
            marker = owned.get(row["identity"])
            if row["autoPaused"] and marker and marker["binding"] == _binding(cfg, row):
                try:
                    _renew_if_due(cfg, row, marker, request, epoch, int(time.time()))
                except Exception:
                    _event(
                        cfg,
                        "暂停账号的授权续签未确认",
                        "保留暂停状态，请检查本池 Codex 授权。",
                        "failed",
                    )


def _transition(cfg, row, account, stop, request, epoch, now, *, immediate=False):
    index = row["identity"]
    marker = pauses(cfg["id"]).get(index)
    if not stop and not marker:
        return
    if immediate and (stop or marker["binding"] != _binding(cfg, row) or not marker["version"]):
        return
    current = _credential(request, row)
    windows = {w["windowSeconds"] for w in main_windows(account or {})}
    if marker:
        if not _owned(cfg, row, marker, current, epoch):
            if stop and not current["disabled"]:
                raise RuntimeError("Codex status changed before confirmation")
            return
        if stop:
            return
        if current.get("requires_sign_in"):
            return
        if not immediate:
            required = set(json.loads(marker["windows"]))
            if weekly_only(account.get("plan")):
                # Older pauses may have recorded a now-retired shared 5h window.
                required.discard(18000)
                required.add(604800)
            if account["refreshedAt"] <= marker["paused_at"] or not required.issubset(windows):
                return
    elif (
        current["disabled"]
        or current.get("requires_sign_in")
        or row.get("disabled")
        or row["autoPaused"]
    ):
        return
    else:
        _record(cfg, row, windows, now)
    try:
        request("status", {**_target(row), "disabled": stop})
    finally:
        # An interrupted response can still have persisted the requested state.
        changed = _credential(request, row)
        if stop and not changed["disabled"]:
            _forget(cfg["id"], index)
    if changed["disabled"] is not stop:
        raise RuntimeError("Codex status write unconfirmed")
    if stop:
        _RESUMED.pop((str(cfg["id"]), _digest(row["file_name"])), None)
        _version(cfg, row, changed["modtime"])
        _event(cfg, "Codex 额度耗尽，已自动暂停", "暂停 1 个账号，继续查询额度。")
    else:
        _forget(cfg["id"], index)
        key = (str(cfg["id"]), marker["name_hash"])
        now_mono = time.monotonic()
        for k, (_, end) in list(_RESUMED.items()):
            if end <= now_mono:
                _RESUMED.pop(k, None)
        _RESUMED[key] = (marker["binding"], now_mono + 75)
        _event(
            cfg,
            "管理员立即恢复 Codex 账号" if immediate else "Codex 额度恢复，已自动启用",
            "已重新启用 1 个由额度策略暂停的账号。",
        )
        return True


def reconcile(cfg, rows, accounts, completed, started, request, epoch):
    if not current().features.quota_guard:
        return 0, None
    if len(rows) != len(accounts):
        return 1, None
    failed = 0
    next_check = None
    for row, account in zip(rows, accounts):
        if row["identity"] not in completed or not sampled_since(account, started):
            continue
        now = int(time.time())
        if not now - 120 <= account["refreshedAt"] <= now + 5:
            continue
        stop = exhausted(account, now)
        if stop is None or (not stop and not row["autoPaused"]):
            continue
        try:
            with pool_lock(cfg["id"]):
                # A Keeper refresh may have begun before the operator disabled the policy.
                if stop and not row["autoPaused"] and not policy(cfg)["enabled"]:
                    continue
                _transition(cfg, row, account, stop, request, epoch, now)
            if stop:
                for w in main_windows(account):
                    reset = w.get("resetAt")
                    if reset and reset > now:
                        next_check = min(next_check or reset, reset)
        except Exception:
            failed += 1
    return failed, next_check
