"""Global-only maintenance. Never accept executable names, service names or URLs over HTTP."""

from contextlib import ExitStack, closing
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import signal
import sqlite3
import subprocess
import time

from .settings import require, trusted

ACTIONS = ("check", "backup", "upgrade", "rollback")
# Optional adapter diagnostics. Never turn an explanation into an action.
ROLLBACK_REASONS = (
    "no_target",
    "identity",
    "version",
    "scope",
    "materials",
    "image",
    "configuration",
    "credentials",
    "schema",
    "read_write",
    "unverified",
    "expired",
    "unknown",
    "incompatible",
)
REASONS = (
    "",
    "busy",
    "changed",
    "unavailable",
    "no_backup",
    "incompatible",
    "candidate_incompatible",
    "incomplete",
    "versions",
    "new_data",
    "capacity",
    "protected",
    "forbidden",
    "review",
    "unhealthy",
    "window",
    "window_unsupported",
    "price_failed",
    "currency",
    "protection",
    "timeout",
    "failed",
)
VERSION = r"v?[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}(?:[-+][0-9A-Za-z.-]{1,24})?"
KEY = secrets.token_bytes(32)
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"}


class Rejected(Exception):
    pass


def ensure(ok, reason="unavailable"):
    if not ok:
        raise Rejected(reason)


def numeric_version(version):
    """Order numeric release names only, treating missing trailing parts as zero."""
    if not re.fullmatch(r"v?[0-9]+(?:\.[0-9]+){1,3}", version):
        return None
    parts = tuple(map(int, version.lstrip("v").split(".")))
    return parts + (0,) * (4 - len(parts))


def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def unique(pairs):
    result = dict(pairs)
    ensure(len(result) == len(pairs))
    return result


def executable(cfg):
    path = cfg.paths.maintenance_adapter
    require(
        cfg.features.maintenance and trusted(path, private=True).st_mode & 0o100,
        "invalid maintenance executable",
    )
    return path


def exchange(cfg, payload):
    """One bounded local protocol. No shell, inherited secrets or stderr in the response."""
    raw = encode(payload)
    ensure(len(raw) <= 16384)
    deadline = time.monotonic() + (6 if payload["op"] == "status" else 900)
    with (
        subprocess.Popen(
            [executable(cfg)],
            cwd="/",
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=ENV,
            start_new_session=True,
            bufsize=0,
        ) as process,
        selectors.DefaultSelector() as selector,
    ):
        try:
            selector.register(process.stdin, selectors.EVENT_WRITE)
            selector.register(process.stdout, selectors.EVENT_READ)
            output = bytearray()
            while selector.get_map():
                events = selector.select(max(0, deadline - time.monotonic()))
                ensure(events and time.monotonic() < deadline)
                for key, _ in events:
                    if key.fileobj is process.stdin:
                        raw = raw[os.write(key.fd, raw[:4096]) :]
                        if not raw:
                            selector.unregister(key.fileobj)
                            process.stdin.close()
                    else:
                        block = os.read(key.fd, 8192)
                        if not block:
                            selector.unregister(key.fileobj)
                        output.extend(block)
                        ensure(len(output) <= 65536)
            ensure(process.wait(timeout=max(0, deadline - time.monotonic())) == 0)
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
    reply = json.loads(output, object_pairs_hook=unique)
    ensure(type(reply) is dict and type(reply.get("schema")) is int and reply["schema"] == 1)
    return reply


def targets(cfg, pools):
    from . import restore_options

    items = exchange(cfg, dict(schema=1, op="status", pools=pools))["items"]
    ensure(type(items) is list and len(items) <= 2 * len(pools) + 1)
    result = restore_options.Targets()
    now = int(time.time())
    for item in items:
        component, scope = item["component"], item["scope"]
        key = (component, scope)
        ensure(
            key not in result
            and (
                (component == "cpa" and scope == "all" and pools)
                or (component in ("keeper", "billing") and scope in pools)
            )
        )
        actions = item["actions"]
        ensure(
            type(actions) is list
            and len(actions) == len(set(actions))
            and set(actions) <= set(ACTIONS)
        )
        ensure(type(item["healthy"]) is bool and item["reason"] in REASONS)
        ensure(re.fullmatch("[a-f0-9]{64}", item["revision"]))
        for field in ("current", "candidate", "pointVersion"):
            ensure(item[field] == "" or re.fullmatch(VERSION, item[field]))
        ensure(type(item["backupAt"]) is int and 0 <= item["backupAt"] <= 253402300799)
        point = item["point"]
        ensure(point == "" or re.fullmatch("[a-f0-9]{32}", point))
        ensure(bool(point) == bool(item["pointVersion"]) == bool(item["backupAt"]))
        allowed = [a for a in ACTIONS if a in actions]
        if "upgrade" in allowed:
            ensure(
                item["healthy"]
                and item["current"]
                and item["candidate"]
                and item["candidate"] != item["current"]
            )
        if "rollback" in allowed:
            ensure(
                point
                and item["pointVersion"] != item["current"]
                and item["reason"] not in ("incompatible", "new_data", "no_backup")
            )
        public = {
            field: item[field]
            for field in (
                "component",
                "scope",
                "current",
                "candidate",
                "pointVersion",
                "backupAt",
                "healthy",
                "reason",
            )
        }
        if "rollbackReason" in item:
            detail = item["rollbackReason"]
            ensure(type(detail) is str and detail in ROLLBACK_REASONS)
            ensure("rollback" not in allowed)
            # Older pages translate every non-empty rollbackReason as a failed
            # compatibility check. Keep the specific explanation additive.
            public["rollbackDetail"] = detail
        if "rollbackCheckedAt" in item:
            stamp = item["rollbackCheckedAt"]
            ensure(type(stamp) is int and 0 < stamp <= 253402300799)
            ensure("rollback" in allowed or "rollbackDetail" in public)
            public["rollbackCheckedAt"] = stamp
        if "timeGuard" in item:
            ensure(type(item["timeGuard"]) is bool)
            public["timeGuard"] = item["timeGuard"]
        if "candidateDigest" in item:
            ensure(re.fullmatch("[a-f0-9]{64}", item["candidateDigest"]))
            public["candidateDigest"] = item["candidateDigest"]
        if "latest" in item:
            latest = item["latest"]
            ensure(type(latest) is dict and type(latest["reused"]) is bool)
            ensure(re.fullmatch(VERSION, latest["version"]))
            ensure(
                all(
                    type(latest[k]) is int and latest[k] >= 0
                    for k in ("created", "verifiedAt", "bytes")
                )
            )
            ensure(0 < latest["created"] <= latest["verifiedAt"] <= 253402300799)
            public["latest"] = {
                k: latest[k] for k in ("version", "created", "verifiedAt", "bytes", "reused")
            }
        if (
            item.get("automatic") is True
            and (component != "billing" or item.get("snapshots") is True)
            and getattr(cfg.features, "scheduled_updates", False)
        ):
            public["automatic"] = True
        if item.get("snapshots") is True and getattr(cfg.features, "scheduled_updates", False):
            public["snapshots"] = True
        public["actions"] = allowed
        binding = [public, pools, point, item["revision"]]
        if "restorePoints" in item:
            options, indexes, evidence = restore_options.parse(item, now)
            public["restoreOptions"] = options
            result.points[key] = indexes
            binding.append(evidence)
        public["expected"] = sha256(encode(binding)).hexdigest()
        result[key] = (public, item["revision"], point)
    return result


def journal(cfg):
    return Path(cfg.paths.jobs) / "maintenance.sqlite3"


def journal_entry(cfg, job_id=None):
    path = journal(cfg)
    if not path.exists():
        return None
    trusted(path.parent, directory=True)
    trusted(path, private=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        if job_id is None:
            row = db.execute("SELECT body FROM maintenance ORDER BY rowid DESC LIMIT 1").fetchone()
        else:
            row = db.execute("SELECT body FROM maintenance WHERE id=?", (job_id,)).fetchone()
    if not row:
        return None
    return json.loads(row[0], object_pairs_hook=unique)


def last(cfg):
    job = journal_entry(cfg)
    if not job:
        return None
    heartbeat = job["updated"] if job.get("completed") is not None else job["created"]
    if job["status"] in ("queued", "running") and time.time() - heartbeat > 990:
        job.update(status="interrupted", reason="failed")
    return job


def record(cfg, job, status, reason=""):
    job.update(status=status, reason=reason, updated=int(time.time()))
    path = journal(cfg)
    trusted(path.parent, directory=True)
    if path.exists():
        trusted(path, private=True)
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS maintenance (id TEXT PRIMARY KEY, body BLOB NOT NULL)"
        )
        db.execute(
            "INSERT INTO maintenance VALUES (?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
            (job["id"], encode(job)),
        )
        db.execute(
            "DELETE FROM maintenance WHERE rowid <= (SELECT max(rowid)-500 FROM maintenance)"
        )


def busy(job):
    return job and job["status"] in ("queued", "running")


def needs_review(job):
    return (
        job
        and job["status"] == "interrupted"
        and not job.get("reviewed")
        and job.get("action") == "upgrade"
        and (job.get("completed") or job.get("switching"))
    )


def review_interruption(cfg, job):
    """Caller holds submit and maintenance locks. Reconcile once before the next write."""
    if needs_review(job):
        from .daily import suspend

        job["updatesPaused"] = suspend(cfg, job, source="batch_interrupted")
        job["reviewed"] = True
        record(cfg, job, "interrupted", "review")


def preflight(cfg, startup):
    executable(cfg)
    if not startup:
        require(not busy(last(cfg)), "outstanding maintenance job")


def public_job(job):
    if job:
        return {
            k: job[k]
            for k in (
                "id",
                "component",
                "scope",
                "action",
                "created",
                "updated",
                "status",
                "reason",
                "atPool",
                "total",
                "completed",
                "skipped",
                "updatesPaused",
                "result",
                "restoreVersion",
            )
            if k in job
        }


def recent_jobs(cfg, pools):
    """Project at most 50 local receipts, only on an explicit owner read."""
    path = journal(cfg)
    if not path.exists():
        return []
    trusted(path.parent, directory=True)
    trusted(path, private=True)
    records = []
    now = time.time()
    actions = (*ACTIONS, "verify", "schedule", "refresh", "enable_prices", "disable_prices")
    statuses = ("queued", "running", "interrupted", "skipped", "failed", "succeeded")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        for (raw,) in db.execute("SELECT body FROM maintenance ORDER BY rowid DESC LIMIT 50"):
            job = json.loads(raw, object_pairs_hook=unique)
            if job.get("scope") not in ("all", *pools):
                continue
            ensure(
                job.get("component") in ("deck", "cpa", "keeper", "billing", "prices")
                and job.get("action") in actions
                and job.get("status") in statuses
                and type(job.get("created")) is int
                and type(job.get("updated")) is int
                and 0 < job["created"] <= job["updated"] <= 253402300799
            )
            fields = ("component", "scope", "action", "status", "created", "updated")
            row = {field: job[field] for field in fields}
            row["scheduled"] = job.get("scheduled") is True
            if job.get("reason") in (*REASONS, "day_changed", "manual"):
                row["reason"] = job["reason"]
            if busy(job) and now - job["updated"] > 990:
                row.update(status="interrupted", reason="failed")
            if "restoreVersion" in job:
                ensure(re.fullmatch(VERSION, job["restoreVersion"]))
                row["restoreVersion"] = job["restoreVersion"]
            if type(job.get("total")) is int and job["total"] >= 0:
                row["total"] = job["total"]
                for field in ("completed", "skipped"):
                    row[field] = [slug for slug in job.get(field, []) if slug in pools]
                if job.get("atPool") in pools:
                    row["atPool"] = job["atPool"]
            records.append(row)
    return records


def plan(cfg, pools, request, rows=None):
    from . import restore_options

    key = (request["component"], request["scope"])
    rows = targets(cfg, pools) if rows is None else rows
    row, revision, point = rows.get(key, (None, None, None))
    ensure(row and row["expected"] == request["expected"], "changed")
    row = restore_options.select(row, request)
    if "restoreVersion" in request:
        point = rows.points[key][request["restoreVersion"]]
        return row, revision, point
    return row, revision, point if request["action"] == "rollback" else ""


def signature(prefix, actor, request, previous):
    return hmac.new(KEY, encode([prefix, actor, request, previous]), "sha256").hexdigest()


def api(cfg, pools, actor, data, authorize):
    from . import batches

    ensure(cfg.features.maintenance and authorize(), "forbidden")
    if data == {"read": "records"}:
        records = recent_jobs(cfg, pools)
        ensure(authorize(), "forbidden")
        return 200, dict(ok=True, records=records)
    job = last(cfg)
    if getattr(cfg.features, "scheduled_updates", False):
        from . import daily

        if data is None and not busy(job):
            return 200, dict(
                ok=True,
                items=batches.summarize(daily.view(cfg, pools), pools),
                job=public_job(job),
                pools=pools,
                recordsAvailable=True,
            )
        if data is not None and data.get("action") in daily.CONTROLS:
            return daily.control(cfg, pools, actor, data, authorize)
    if data is None:
        rows = [] if busy(job) else [row for row, _, _ in targets(cfg, pools).values()]
        return 200, dict(
            ok=True,
            items=batches.summarize(rows, pools),
            job=public_job(job),
            pools=pools,
            recordsAvailable=True,
        )
    phase = data.get("phase")
    fields = {"action", "component", "scope", "expected"}
    if "restoreVersion" in data:
        ensure(
            data.get("action") in ("verify", "rollback")
            and data.get("component") in ("cpa", "keeper", "billing")
            and type(data["restoreVersion"]) is str
            and re.fullmatch(VERSION, data["restoreVersion"]),
            "invalid",
        )
        fields.add("restoreVersion")
    ensure(
        phase in ("preview", "apply")
        and set(data) == fields | {"phase"} | ({"ticket"} if phase == "apply" else set())
        and all(type(value) is str for value in data.values()),
        "invalid",
    )
    request = {k: data[k] for k in fields}
    ensure(
        (
            "restoreVersion" in data
            or (data["action"] in ACTIONS and data["component"] in ("cpa", "keeper", "billing"))
            or (
                data["component"] == "prices"
                and data["action"] in ("refresh", "enable_prices", "disable_prices")
            )
        )
        and data["scope"] == "all"
        and re.fullmatch("[a-f0-9]{64}", data["expected"]),
        "invalid",
    )
    previous = job and job["id"]
    if phase == "apply":
        ticket = data["ticket"]
        ensure(re.fullmatch(r"[0-9]{10}\.[a-f0-9]{32}\.[a-f0-9]{64}", ticket), "invalid")
        stamp, nonce, mac = ticket.split(".")
        ensure(0 <= time.time() - int(stamp) <= 120, "changed")
        if job and nonce == previous:
            ensure(
                hmac.compare_digest(
                    job["proof"], sha256(encode([actor, request, ticket])).hexdigest()
                ),
                "changed",
            )
            return 200, dict(ok=True, job=public_job(job))
        ensure(
            hmac.compare_digest(mac, signature(stamp + "." + nonce, actor, request, previous)),
            "changed",
        )
    ensure(not busy(job), "busy")
    if request["component"] == "prices":
        from . import price_jobs

        row = price_jobs.plan(cfg, pools, request)
    else:
        row, _ = batches.plan(cfg, pools, request)
    ensure(authorize(), "forbidden")
    if phase == "preview":
        if request["action"] == "rollback" and getattr(cfg.features, "scheduled_updates", False):
            enabled = any(
                r.get("updates")
                for (k, _), r in daily.rules(cfg).items()
                if k == request["component"]
            )
            row = dict(row, daily=dict(updates=enabled))
        job_id = secrets.token_hex(16)
        prefix = f"{int(time.time())}.{job_id}"
        return 200, dict(
            ok=True,
            item=row,
            pools=pools,
            jobId=job_id,
            ticket=prefix + "." + signature(prefix, actor, request, previous),
        )
    job = dict(
        **request,
        actor=actor,
        created=int(time.time()),
        id=nonce,
        proof=sha256(encode([actor, request, ticket])).hexdigest(),
    )
    if job["component"] not in ("cpa", "prices"):
        job["total"] = len(pools)
    submit(cfg, job, previous, authorize)
    return 202, dict(ok=True, job=public_job(job))


def submit(cfg, job, previous, authorize):
    from . import lifecycle as life

    folder = journal(cfg).parent
    folder.mkdir(mode=0o700, exist_ok=True)
    trusted(folder, directory=True)
    try:
        with ExitStack() as stack:
            life.lock(stack, folder / "submit.lock")
            active = last(cfg)
            ensure((active and active["id"]) == previous and not busy(active), "busy")
            for lock in life.LOCKS:
                life.lock(stack, lock)
            if life.JOB.exists():
                other = json.loads(life.JOB.read_bytes())
                ensure(not busy(other) or time.time() - life.JOB.stat().st_mtime > 900, "busy")
            ensure(authorize(), "forbidden")
            review_interruption(cfg, active)
            if job["action"] == "rollback":
                from .daily import suspend

                suspend(cfg, job)
            record(cfg, job, "queued")
        try:
            life.command(
                "systemd-run",
                "--quiet",
                "--collect",
                "--unit=cpa-deck-maintenance-" + job["id"],
                "--property=UMask=0077",
                f"--property=RuntimeMaxSec={960 * max(1, job.get('total', 1))}",
                *cfg.command("maintenance-worker", job["id"]),
                timeout=6,
            )
        except subprocess.TimeoutExpired:
            # A lost acknowledgement may mean the independent service has already started.
            return
        except Exception:
            with ExitStack() as stack:
                life.lock(stack, folder / "submit.lock")
                latest = last(cfg)
                if latest and latest["id"] == job["id"] and latest["status"] == "queued":
                    record(cfg, job, "failed", "unavailable")
            raise
    except life.Conflict:
        raise Rejected("busy") from None


def allowed(actor):
    from .portal_auth import owner_member_id
    from . import portal_admin_roster

    try:
        data, _ = portal_admin_roster.read_roster()
        return actor == owner_member_id(json.loads(data, object_pairs_hook=unique))
    except ValueError:
        return False


def execute(cfg, job, recheck=None):
    if job["component"] == "prices":
        from . import price_jobs

        return price_jobs.execute(cfg, job)
    from . import pool_registry

    if job["scope"] == "all" and job["component"] != "cpa" and not job.get("scheduled"):
        from . import batches

        ensure(not recheck and not job.get("scheduled"), "invalid")
        return batches.execute(cfg, job)
    ensure(allowed(job["actor"]), "forbidden")
    pools = [p["slug"] for p in pool_registry.active_pools()]
    return execute_one(cfg, job, pools, targets(cfg, pools), recheck)[0]


def execute_one(cfg, job, pools, rows, recheck=None, *, on_dispatch=None):
    before, revision, point = plan(cfg, pools, job, rows)
    if "restoreVersion" in job:
        ensure(not job.get("scheduled") and not recheck, "invalid")
    if recheck:
        ensure(before.get("snapshots" if job["action"] == "backup" else "automatic"), "changed")
        recheck()
    ensure(allowed(job["actor"]), "forbidden")
    bounds = {}
    if "switchBy" in job:
        ensure(
            recheck
            and job.get("scheduled")
            and job["action"] == "upgrade"
            and before.get("timeGuard"),
            "window_unsupported",
        )
        ensure(type(job["switchBy"]) is int and time.time() < job["switchBy"], "window")
        bounds["switchBy"] = job["switchBy"]
    # Only after all local checks does a lost reply imply an uncertain change.
    if on_dispatch:
        on_dispatch((job["component"], job["scope"]))
    reply = exchange(
        cfg,
        dict(
            **bounds,
            schema=1,
            op="run",
            pools=pools,
            action=job["action"],
            component=job["component"],
            scope=job["scope"],
            expected=revision,
            point=point,
            id=job["id"],
        ),
    )
    reason = reply.get("reason")
    ensure(reason in REASONS and type(reply.get("ok")) is bool)
    ensure(reply["ok"] and not reason, reason or "failed")
    updated = targets(cfg, pools)
    after = updated[job["component"], job["scope"]][0]
    ensure(after["healthy"], "unhealthy")
    expected = {"upgrade": before["candidate"], "rollback": before["pointVersion"]}.get(
        job["action"], before["current"]
    )
    ensure(after["current"] == expected, "changed")
    if "restoreVersion" in job:
        ensure(reply.get("id") == job["id"] and reply.get("point") == point, "review")
    if job["action"] == "verify":
        from . import restore_options

        # Never trust a successful subprocess exit alone. A fresh, scoped
        # verdict must be readable for the selected, unchanged recovery point.
        key = job["component"], job["scope"]
        version = job["restoreVersion"]
        receipt = restore_options.option(after, version)
        ensure(
            receipt
            and updated.points[key].get(version) == point
            and receipt.get("checkedAt", 0) >= job["created"]
            and reply.get("compatibility") == receipt["compatibility"]
            and receipt["compatibility"] in ("passed", "incompatible", "read_write"),
            "review",
        )
        ensure(receipt["compatibility"] == "passed", "incompatible")
    if job["action"] == "backup" or (job["action"] == "upgrade" and (recheck or "latest" in after)):
        latest = after.get("latest")
        if latest:
            ensure(
                latest["verifiedAt"] >= job["created"] and latest["version"] == before["current"],
                "no_backup",
            )
        else:
            ensure(
                after["backupAt"] >= job["created"] and after["pointVersion"] == before["current"],
                "no_backup",
            )
    return after, updated


def worker(cfg, job_id):
    from . import lifecycle as life

    with ExitStack() as stack:
        life.lock(stack, journal(cfg).parent / "submit.lock")
        job = last(cfg)
        ensure(job and job["id"] == job_id and job["status"] == "queued", "changed")
        record(cfg, job, "running")
    try:
        with ExitStack() as stack:
            for lock in life.LOCKS:
                life.lock(stack, lock)
            life.idle()
            try:
                execute(cfg, job)
            except Exception:
                if job["action"] == "upgrade" and (job.get("completed") or job.get("switching")):
                    from .daily import suspend

                    job["updatesPaused"] = suspend(cfg, job, source="batch_failed")
                raise
    except Exception as exc:
        reason = "busy" if isinstance(exc, life.Conflict) else "failed"
        if isinstance(exc, Rejected) and str(exc) in REASONS:
            reason = str(exc)
        record(cfg, job, "failed", reason)
        return 1
    record(cfg, job, "succeeded")
    return 0
