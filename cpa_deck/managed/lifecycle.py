"""Ops pool lifecycle. Scoped profiles can only edit an active pool's name and summary."""

import http.client
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

from . import gateway as web
from . import pool_registry as registry
from . import pool_service as service
from . import storage, summary_receipts
from .settings import current as settings

CONFIG = settings()
P, S = CONFIG.paths, CONFIG.site
STATE = Path(P.jobs)
JOB = STATE / "job.json"
ROSTER = Path(P.roster)
LOCKS = (P.maintenance_lock, P.price_lock)
IMPACT = {
    "edit": "保留服务、端口、账号、密钥、账本和授权。显示名称也用于已开放的公开页。",
    "create": "将创建独立的空号池、管理凭据、初始化 Key、计费账本和 Keeper，并发布内外页。上游账号、成员和管理员授权均需另行添加。",
    "disable": "将关闭本池的 API、公开页、管理入口和后台服务。现有请求可能中断。保留密钥、账本、用量和管理员授权，恢复后继续使用。",
    "enable": "将检查账本兼容性，按保留的密钥、数据和管理员授权恢复本池服务及内外页。",
}


class Conflict(Exception):
    pass


def check(value, message):
    if not value:
        raise Conflict(message)


def command(*args, timeout=60):
    subprocess.run(args, check=True, timeout=timeout, capture_output=True)


def atomic(path, data, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        try:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
            os.replace(stream.name, path)
        finally:
            Path(stream.name).unlink(missing_ok=True)


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def lock(stack, path):
    import fcntl

    path = Path(path)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    fd = stack.enter_context(path.open("ab"))
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise Conflict("已有维护任务正在进行，请稍后重试") from None


def idle():
    db = sqlite3.connect(Path(P.database).as_uri() + "?mode=ro", uri=True)
    try:
        check(
            not db.execute(
                "SELECT 1 FROM jobs WHERE status IN ('queued','running','pending') LIMIT 1"
            ).fetchone(),
            "Ops 中有进行中的操作，请完成后重试",
        )
    finally:
        db.close()


gateway = web.files


def current(data):
    old = gateway(data)
    mismatch = "网关存在独立变更，已停止以免覆盖，请先核对网关配置"
    for path, rendered in old.items():
        check(path.resolve() == path, mismatch)
        existing = path.read_bytes()
        check(web.installed_layout(path, rendered, existing, data) == existing, mismatch)
        old[path] = existing
    check(registry.load_registry() == data, "号池目录已变更，请刷新")
    return old


def reload_ops(data):
    proof = Path(P.ops_proof).read_text().strip()
    conn = http.client.HTTPConnection("127.0.0.1", S.port, timeout=12)
    try:
        conn.request(
            "POST",
            "/_ops/reload-pools",
            headers={
                "Host": f"127.0.0.1:{S.port}",
                "X-Ops-Proxy-Proof": proof,
                "X-Ops-Registry-Version": registry.registry_version(data),
            },
        )
        response = conn.getresponse()
        check(
            response.status == 200 and json.loads(response.read()).get("ok") is True,
            "Ops 未接受号池目录，请核对正在执行的管理操作",
        )
    finally:
        conn.close()
    conn = http.client.HTTPConnection("127.0.0.1", S.port, timeout=3)
    try:
        conn.request(
            "GET",
            "/ops-public-api/pools",
            headers={
                "Host": S.maintenance_host or S.public_host or S.api_host,
                "X-Ops-Proxy-Proof": proof,
            },
        )
        response = conn.getresponse()
        expected = [p["slug"] for p in data["pools"] if p["enabled"]]
        check(
            response.status == 200
            and [p["publicSlug"] for p in json.loads(response.read())["pools"]] == expected,
            "Ops 未加载预期的号池目录",
        )
    finally:
        conn.close()


def refresh_catalog(pool):
    from .prices import refresh_pool

    for _ in range(12):
        row = refresh_pool(pool["slug"], pool["port"], only_if_needed=True)
        if row["status"] == "passed":
            return
        if row.get("reason") != "native_refresh_in_progress":
            break
        time.sleep(2)
    raise Conflict("首次价格目录校验未通过")


def publish(old, new, init=None, *, summary=None, pool_grant=None):
    before = current(old)
    after = {
        path: web.installed_layout(path, content, before[path], new)
        for path, content in gateway(new).items()
    }
    idle()
    reg = registry.REGISTRY_PATH
    original, candidate = reg.read_bytes(), encode(new)
    check(registry.load_registry() == old, "号池目录已变更，请刷新")
    pending = None
    if summary and before == after:
        pending = summary_receipts.prepare(
            STATE / "summary-receipts.json", original, candidate, **summary
        )
    if pool_grant is not None:
        from .portal_admin_roster import edit_grant

        check(
            before == after and pool_grant == edit_grant(summary["actor"], summary["slug"]),
            "号池目录已变更，请刷新",
        )
    written = []
    ops_attempted = nginx_attempted = False
    try:
        atomic(reg, candidate)
        if init:
            refresh_catalog(init)
        check(reg.read_bytes() == candidate, "号池目录已被其他操作更新")
        for path, content in after.items():
            check(
                path.resolve() == path and path.read_bytes() == before[path], "网关已被其他操作更新"
            )
            if content != before[path]:
                atomic(path, content, 0o644)
                written.append(path)
        if written:
            command("nginx", "-t")
        ops_attempted = True
        reload_ops(new)
        if written:
            current(new)
            nginx_attempted = True
            command("systemctl", "reload", "nginx.service")
    except Exception:
        if reg.read_bytes() == candidate:
            atomic(reg, original)
        for path in written:
            if path.resolve() == path and path.read_bytes() == after[path]:
                atomic(path, before[path], 0o644)
        # Restore only steps that might already have been applied.
        try:
            if ops_attempted:
                reload_ops(old)
        finally:
            if nginx_attempted:
                current(old)
                command("nginx", "-t")
                command("systemctl", "reload", "nginx.service")
        raise
    summary_receipts.finish(pending)


def plan(data):
    old = registry.load_registry()
    check(data["version"] == registry.registry_version(old), "号池目录已更新，请刷新后重试")
    action = data["action"]
    new, pool = registry.plan_request(old, data)
    from .maintenance import allowed

    # The worker runs separately and may start after ownership or grants changed.
    if "poolGrant" in data:
        from .portal_admin_roster import edit_grant

        check(
            action == "edit"
            and pool["enabled"]
            and data.get("actor")
            and data["poolGrant"]
            and data["poolGrant"] == edit_grant(data["actor"], pool["slug"]),
            "请核对可管理的号池。",
        )
        permitted = {"displayName", "summary"}
        previous = next(item for item in old["pools"] if item["slug"] == pool["slug"])
        check(
            {k: v for k, v in previous.items() if k not in permitted}
            == {k: v for k, v in pool.items() if k not in permitted},
            "请核对号池操作和目录版本",
        )
    else:
        check(data.get("actor") and allowed(data["actor"]), "需要全局管理员权限")
    if action == "edit":
        current(old)
        idle()
        return old, new, pool
    if action == "create":
        accounts = json.loads(ROSTER.read_bytes())["accounts"]
        check(
            not any(pool["slug"] in a.get("poolRoles", {}) for a in accounts.values()),
            "存在同名号池的历史授权，请先清理授权",
        )
    current(old)
    idle()
    try:
        service.preflight(pool, action)
    except storage.StorageError as exc:
        raise Conflict(storage.REASONS[exc.reason]) from None
    except (RuntimeError, OSError):
        raise Conflict("服务、端口或部署文件预检失败，请核对名称及服务器状态") from None
    return old, new, pool


def change(data, *, request_id=None):
    old, new, pool = plan(data)
    action = data["action"]
    if action == "edit":
        summary = dict(request_id=request_id, actor=data["actor"], slug=pool["slug"])
        if "poolGrant" in data:
            publish(old, new, summary=summary, pool_grant=data["poolGrant"])
        else:
            publish(old, new, summary=summary)
        return
    if action == "enable":
        from .ledger_probe import NAME, probe

        probe(pool["slug"], Path(P.data_root, pool["slug"], "plugins", NAME + ".so"), "installed")
    try:
        if action == "disable":
            service.stop(pool)
        else:
            if action == "create":
                service.provision(pool)
            service.start(pool)
            service.health(pool)
        publish(old, new, pool if action == "create" else None)
    except Exception:
        if action == "create":
            service.rollback_create(pool)
        elif action == "enable":
            service.stop(pool)
        else:
            service.start(pool)
            service.health(pool)
        raise
    if action == "create":
        service.commit_create(pool)


def record(job, status, message):
    job.update(status=status, message=message)
    atomic(JOB, encode(job))


def worker(job_id):
    job = json.loads(JOB.read_bytes())
    check(job["id"] == job_id and job["status"] == "queued", "任务已失效")
    record(job, "running", "正在检查服务、更新号池目录和入口")
    try:
        with ExitStack() as stack:
            for path in LOCKS:
                lock(stack, path)
            # Keep administrator changes out of a pool switch and its rollback.
            lock(stack, ROSTER.parent / ".portal-admin.lock")
            change(job["request"], request_id=job_id)
    except Exception as exc:
        message = (
            str(exc) if isinstance(exc, Conflict) else "操作未完成，请核对服务、网关及号池目录"
        )
        message = storage.REASONS.get(storage.reason(exc), message)
        record(job, "failed", message)
        print(type(exc).__name__, file=sys.stderr)
        return 1
    record(job, "succeeded", "号池已更新，内外页目录已同步")
    return 0


def submit(data):
    STATE.mkdir(mode=0o700, exist_ok=True)
    with ExitStack() as stack:
        lock(stack, STATE / "submit.lock")
        if CONFIG.features.maintenance:
            from .maintenance import busy, last

            check(not busy(last(CONFIG)), "已有维护任务正在进行，请稍后重试")
        if JOB.exists():
            last = json.loads(JOB.read_bytes())
            if last["status"] in ("running", "queued"):
                check(time.time() - JOB.stat().st_mtime > 900, "已有号池任务，请稍后刷新")
        job = dict(id=secrets.token_hex(12), action=data["action"], slug=data["slug"], request=data)
        record(job, "queued", "号池任务已提交")
        try:
            command(
                "systemd-run",
                "--quiet",
                "--collect",
                "--unit=cpa-pool-change-" + job["id"],
                "--property=UMask=0077",
                "--property=RuntimeMaxSec=900",
                *CONFIG.command("pool-worker", "run", job["id"]),
                timeout=6,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            # A lost acknowledgement does not stop the independent worker.
            # Never overwrite its result or reopen the queue on a timeout.
            latest = json.loads(JOB.read_bytes())
            if latest.get("id") != job["id"]:
                raise
            if latest["status"] == "queued" and not isinstance(exc, subprocess.TimeoutExpired):
                record(job, "failed", "无法启动号池任务")
                raise
            job = latest
        return {k: v for k, v in job.items() if k != "request"}


def execute(args):
    os.umask(0o077)
    check(os.geteuid() == 0 and CONFIG.features.lifecycle, "pool management disabled")
    if len(args) == 2 and args[0] == "run" and re.fullmatch("[a-f0-9]{24}", args[1]):
        return worker(args[1])
    check(args in (["preview"], ["submit"]), "invalid worker action")
    mode = args[0]
    data = json.loads(sys.stdin.buffer.read(4097))
    check((mode, data["phase"]) in (("preview", "preview"), ("submit", "apply")), "请求无效")
    old, _, pool = plan(data)
    if mode == "preview":
        output = dict(
            version=registry.registry_version(old), pool=pool, message=IMPACT[data["action"]]
        )
    else:
        output = dict(job=submit(data))
    print(json.dumps(dict(ok=True, **output)))
    return 0


def main(args):
    try:
        return execute(args)
    except Exception as exc:
        print(
            json.dumps(
                dict(
                    ok=False, error=str(exc) if isinstance(exc, Conflict) else "号池管理暂时不可用"
                )
            )
        )
        return 1
