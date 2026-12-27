"""Durable, bounded operations history. Never persists keys or provider bodies."""

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager

from . import provider_checks
from .settings import current

DB_PATH = current().paths.database
LOCK = threading.RLock()
_ready_path = None
_monitor_started = False
KEYS_CHANGED = threading.Event()
MODEL = current().site.diagnostic_model
ALERT_TITLES = {
    "service": "CPA 请求异常",
    "upstream": "近期上游错误事件",
    "checks": "服务检查异常",
    "guard": "账号自动启停异常",
    "quota": "额度数据需关注",
    "membership": "Billing 名单同步",
}


def pool_ref(cfg):
    """Stable across display edits, distinct for a newly provisioned pool."""
    return hashlib.sha256(
        json.dumps([cfg["slug"], str(cfg["id"]), cfg.get("billingIntroducedAt")]).encode()
    ).hexdigest()[:24]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # All credentialed targets are fixed loopback endpoints. A redirect is
        # an unexpected configuration response, never permission to forward keys.
        return None


class _LoopbackHTTP(urllib.request.HTTPHandler):
    def http_request(self, req):
        if req.has_proxy() or not re.fullmatch(
            r"(?:127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", req.host or ""
        ):
            raise urllib.error.URLError("Expected a loopback HTTP endpoint")
        return super().http_request(req)


def loopback_opener(jar=None):
    """Direct local HTTP only. Keep each Keeper login in its own cookie jar."""
    # build_opener also constructs an HTTPS handler and loads the trust store
    # for every short-lived client, even when the URL is always loopback HTTP.
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.UnknownHandler())
    opener.add_handler(_LoopbackHTTP())
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    opener.add_handler(NoRedirect())
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    if jar is not None:
        opener.add_handler(urllib.request.HTTPCookieProcessor(jar))
    return opener


def safe_text(value, limit=500):
    value = str(value or "")
    value = re.sub(r"(?i)(?:bearer\s+|sk-)[A-Za-z0-9_.\-]+", "[redacted]", value)
    value = re.sub(
        r"(?i)(password|secret|token|api[_-]?key)\s*[:=]\s*[^\s,;]+", r"\1=[redacted]", value
    )
    return value[:limit]


@contextmanager
def db(*, timeout=5):
    global _ready_path
    with LOCK:
        if _ready_path != DB_PATH:
            os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
        conn = sqlite3.connect(DB_PATH, timeout=timeout)
        conn.row_factory = sqlite3.Row
        try:
            if _ready_path != DB_PATH:
                conn.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, request_id TEXT UNIQUE,
                  pool TEXT, status TEXT, created INTEGER, updated INTEGER, payload TEXT);
                CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  created INTEGER, payload TEXT);
                CREATE TABLE IF NOT EXISTS alerts (id TEXT PRIMARY KEY, payload TEXT);
                CREATE TABLE IF NOT EXISTS observations (
                  scope TEXT PRIMARY KEY, updated INTEGER NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS codex_quota_policy (
                  pool TEXT NOT NULL, slug TEXT NOT NULL, enabled INTEGER NOT NULL, revision INTEGER NOT NULL,
                  PRIMARY KEY(pool,slug));
                CREATE TABLE IF NOT EXISTS codex_quota_pauses (
                  pool TEXT NOT NULL, auth_index TEXT NOT NULL, binding TEXT NOT NULL,
                  name_hash TEXT NOT NULL, paused_at INTEGER NOT NULL, windows TEXT NOT NULL,
                  version TEXT NOT NULL, renew_tried INTEGER NOT NULL, PRIMARY KEY(pool, auth_index));
                """)
                # A restarted process cannot complete its old worker threads.
                for row in conn.execute(
                    "SELECT * FROM jobs WHERE status IN ('queued','pending','running')"
                ).fetchall():
                    payload = json.loads(row["payload"])
                    payload.update(
                        status="interrupted",
                        updatedAt=int(time.time()),
                        summary="服务重启，诊断中断；可重新运行",
                    )
                    conn.execute(
                        "UPDATE jobs SET status=?,updated=?,payload=? WHERE id=?",
                        ("interrupted", payload["updatedAt"], json.dumps(payload), row["id"]),
                    )
                conn.commit()
                if os.name != "nt":
                    os.chmod(DB_PATH, 0o600)
                _ready_path = DB_PATH
            yield conn
            conn.commit()
        finally:
            conn.close()


def _event(conn, kind, pool, status, detail, operation_id=None):
    detail = detail if isinstance(detail, dict) else {"detail": detail}
    # Explicit projection excludes command output, keys, cookies and payloads.
    item = {
        "kind": safe_text(kind, 60),
        "pool": safe_text(pool, 40),
        "status": safe_text(status, 30),
        "createdAt": int(time.time()),
        "title": safe_text(detail.get("title") or kind, 160),
        "detail": safe_text(detail.get("detail") or detail.get("summary") or ""),
        "operationId": safe_text(operation_id, 80),
    }
    if kind == "billing_membership" or (kind == "alert" and detail.get("category") in ALERT_TITLES):
        item["category"] = "membership" if kind == "billing_membership" else detail["category"]
        if detail.get("poolRef"):
            item["poolRef"] = detail["poolRef"]
        if type(detail.get("observedAt")) is int:
            item["createdAt"] = detail["observedAt"]
    cur = conn.execute(
        "INSERT INTO events(created,payload) VALUES (?,?)", (item["createdAt"], json.dumps(item))
    )
    item["id"] = str(cur.lastrowid)
    conn.execute(
        "DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 500)"
    )
    return item


def emit_event(kind, pool, status, detail, operation_id=None):
    with db() as conn:
        return _event(conn, kind, pool, status, detail, operation_id)


def observe_alerts(alerts, *, sources=None):
    try:
        _observe_alerts(alerts, sources=sources)
        return True
    except (OSError, sqlite3.Error, ValueError, TypeError):
        # Durable history is auxiliary; a storage failure must not prevent live
        # service, quota and host checks from reaching the operator.
        return False


def _observe_alerts(alerts, *, sources=None):
    current = {}
    for a in alerts:
        category = a.get("category")
        if category == "service":
            # Request transitions commit atomically with the journal cursor.
            continue
        identity = [a.get("target"), a.get("scope"), a.get("title")]
        if category in ALERT_TITLES:
            identity = [a.get("poolRef") or a["target"], category, a.get("check")]
        key = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()[:24]
        current[key] = {
            "title": safe_text(a.get("title"), 160),
            "detail": safe_text(a.get("detail")),
            "pool": safe_text(a.get("target"), 40),
            "severity": safe_text(a.get("severity"), 20),
        }
        if category in ALERT_TITLES:
            current[key].update(category=category, poolRef=a.get("poolRef"), check=a.get("check"))
            if category == "upstream":
                current[key]["observedAt"] = a.get("observedAt")
    with db() as conn:
        old = {r["id"]: json.loads(r["payload"]) for r in conn.execute("SELECT * FROM alerts")}
        for key, a in current.items():
            # Adopt one matching pre-upgrade alert without a second notification.
            if key not in old and a.get("category"):
                previous = next(
                    (
                        k
                        for k, item in old.items()
                        if not item.get("category")
                        and item["pool"] == a["pool"]
                        and item["title"] == a["title"]
                    ),
                    None,
                )
                if previous:
                    old[key] = old.pop(previous)
                    conn.execute("DELETE FROM alerts WHERE id=?", (previous,))
            if key not in old or old[key].get("severity") != a["severity"]:
                _event(conn, "alert", a["pool"], "active", a)
            if old.get(key) != a:
                conn.execute("INSERT OR REPLACE INTO alerts VALUES (?,?)", (key, json.dumps(a)))
        for key, a in old.items():
            if key not in current:
                if sources is not None and a["pool"].isdecimal():
                    proof = sources.get(a["pool"])
                    # Old, unmatched records have no stable check identity.
                    # Retire the active marker without inventing a recovery.
                    if (
                        not a.get("category")
                        or not proof
                        or (a.get("poolRef") and a["poolRef"] != proof["poolRef"])
                    ):
                        conn.execute("DELETE FROM alerts WHERE id=?", (key,))
                        continue
                    if a.get("category") == "upstream":
                        if (
                            not a.get("observedAt")
                            or not proof.get("upstream")
                            or proof["upstream"] <= a["observedAt"]
                        ):
                            continue
                    elif a.get("category") == "checks" and a.get("check") not in proof["checks"]:
                        continue
                    elif a.get("category") not in ("checks", "upstream") and not proof.get(
                        a["category"]
                    ):
                        continue
                _event(
                    conn,
                    "alert",
                    a["pool"],
                    "resolved",
                    {
                        "title": a["title"],
                        "detail": "本轮检查已恢复",
                        "category": a.get("category"),
                        "poolRef": a.get("poolRef"),
                    },
                )
                conn.execute("DELETE FROM alerts WHERE id=?", (key,))


def snapshot(pool=None, aliases=()):
    try:
        return _snapshot(pool, aliases)
    except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
        return {
            "ok": False,
            "error": "操作历史暂不可读取",
            "errorClass": type(exc).__name__,
            "jobs": [],
            "events": [],
            "updatedAt": int(time.time()),
        }


def _reconcile_expired_jobs(conn, pool=None):
    now = int(time.time())
    query = "SELECT * FROM jobs WHERE status IN ('queued','running') AND updated < ?"
    values = [now - 300]
    if pool is not None:
        query += " AND pool=?"
        values.append(str(pool))
    rows = conn.execute(query, values).fetchall()
    for row in rows:
        job = json.loads(row["payload"])
        job.update(
            status="interrupted",
            updatedAt=now,
            summary="诊断超过 5 分钟未更新，已标记中断；可重新运行",
        )
        conn.execute(
            "UPDATE jobs SET status=?,updated=?,payload=? WHERE id=?",
            ("interrupted", now, json.dumps(job), row["id"]),
        )
        _event(
            conn,
            "diagnostic",
            row["pool"],
            "interrupted",
            {"title": "诊断已中断", "detail": job["summary"]},
            row["id"],
        )


def _snapshot(pool=None, aliases=()):
    with db() as conn:
        _reconcile_expired_jobs(conn, pool)
        if pool is None:
            job_rows = conn.execute(
                "SELECT payload FROM jobs ORDER BY created DESC,rowid DESC LIMIT 20"
            )
            event_rows = conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 50")
        else:
            job_rows = conn.execute(
                "SELECT payload FROM jobs WHERE pool=? ORDER BY created DESC,rowid DESC LIMIT 20",
                (str(pool),),
            )
            names = tuple(sorted({str(value).casefold() for value in (pool, *aliases)}))
            placeholders = ",".join("?" for _ in names)
            event_rows = conn.execute(
                "SELECT * FROM events WHERE lower(json_extract(payload,'$.pool')) IN ("
                + placeholders
                + ") ORDER BY id DESC LIMIT 50",
                names,
            )
        jobs = [json.loads(r["payload"]) for r in job_rows]
        events = []
        for row in event_rows:
            item = json.loads(row["payload"])
            item["id"] = str(row["id"])
            events.append(item)
    return {"ok": True, "jobs": jobs, "events": events, "updatedAt": int(time.time())}


def _diagnostic_contract(cfg, key=None):
    return {
        "version": 1,
        "pool": str(cfg["id"]),
        "model": MODEL,
        "keyId": hashlib.sha256(key.encode()).hexdigest()[:18] if key else None,
        "keySelection": "first-configured-pool-key",
        "scope": "server-pool-loopback",
        "clientEndToEnd": False,
        "reasoningEffort": "low",
        "catalogModelPresent": None,
        "validateOutputs": True,
        "plannedGenerationChecks": 3,
        "generationChecksAttempted": 0,
    }


def _diagnostic_step(contract, label, kind):
    return {
        "label": label,
        "status": "running",
        "detail": "检查中",
        "contractVersion": contract["version"],
        "pool": contract["pool"],
        "model": contract["model"],
        "keyId": contract["keyId"],
        "scope": contract["scope"],
        "clientEndToEnd": False,
        "protocol": "models" if kind == "models" else "responses",
        "transport": "sse" if kind == "stream" else "json",
        "reasoningEffort": None if kind == "models" else "low",
        "generationAttempted": False,
    }


def _unrun_diagnostic_steps(job, reason):
    details = {
        "model_not_advertised": "未实测：本次模型目录未收录目标模型，未发起生成调用",
        "catalog_request_failed": "未实测：模型目录检查未通过，未发起生成调用",
        "no_api_key": "未实测：没有本池可用 Key，未发起生成调用",
        "deadline_exhausted": "未实测：本次检查时间预算已用尽",
    }
    existing = {step["label"] for step in job["steps"]}
    for label, kind in (
        ("模型目录", "models"),
        ("Responses · low", "response"),
        ("流式 Responses · low", "stream"),
        ("工具调用 · low", "tool"),
    ):
        if label in existing:
            continue
        step = _diagnostic_step(job["diagnosticContract"], label, kind)
        step.update(status="skipped", reason=reason, detail=details[reason])
        job["steps"].append(step)


def compatibility(pool, models):
    ids = models.get("ids", models.get("models", models.get("items", []))) or []
    ids = [item.get("id") if isinstance(item, dict) else item for item in ids]
    directory_readable = models.get("ok") is True or (
        models.get("validList") is True and models.get("code") == 200
    )
    advertised = MODEL in ids if directory_readable else None
    history_available = True
    try:
        with db() as conn:
            row = conn.execute(
                "SELECT payload FROM jobs WHERE pool=? AND status IN ('succeeded','failed') "
                "ORDER BY updated DESC,rowid DESC LIMIT 1",
                (str(pool),),
            ).fetchone()
        job = json.loads(row["payload"]) if row else None
    except (OSError, sqlite3.Error, ValueError, TypeError):
        history_available = False
        job = None
    contract = job.get("diagnosticContract", {}) if job else {}
    matches = (
        contract.get("version") == 1
        and contract.get("pool") == str(pool)
        and contract.get("model") == MODEL
        and contract.get("scope") == "server-pool-loopback"
        and contract.get("clientEndToEnd", contract.get("userWgEndToEnd")) is False
    )
    return {
        "model": MODEL,
        "advertised": advertised,
        "reasoningLevels": [],
        "historyAvailable": history_available,
        "historyScopeVerified": matches,
        "legacyHistoryAvailable": bool(job and not matches),
        "reasoningSource": "检查范围为服务器本池接口，不代表客户端端到端；目录只确认模型收录，人工生成仅实测 low。",
        "lastCheckedAt": job["updatedAt"] if matches else 0,
        "stale": not matches or time.time() - job["updatedAt"] > 86400,
        "checks": job.get("steps", []) if matches else [],
        "jobId": job["id"] if matches else None,
        "diagnosticContract": contract if matches else None,
        "scope": "server-pool-loopback",
        "clientEndToEnd": False,
    }


def _save_job(job):
    job["updatedAt"] = int(time.time())
    with db() as conn:
        conn.execute(
            "UPDATE jobs SET status=?,updated=?,payload=? WHERE id=?",
            (job["status"], job["updatedAt"], json.dumps(job), job["id"]),
        )


def _diagnostic_output(response, kind):
    if (
        not provider_checks.valid_envelope(response)
        or response.get("status") != "completed"
        or response.get("incomplete_details")
    ):
        return False
    if kind != "tool":
        return provider_checks.sample_received("responses", response)
    output = response.get("output")
    if not isinstance(output, list) or not all(
        provider_checks.valid_envelope(item) and item.get("status", "completed") == "completed"
        for item in output
    ):
        return False
    calls = [item for item in output if item.get("type") != "reasoning"]
    if (
        len(calls) != 1
        or calls[0].get("type") != "function_call"
        or calls[0].get("name") != "ops_probe"
    ):
        return False
    arguments = calls[0].get("arguments")
    return isinstance(arguments, str) and json.loads(arguments) == {"value": "OK"}


def _blocks(res, deadline):
    size = 0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        # Bound each read by the remaining whole-job budget.
        sock = getattr(getattr(getattr(res, "fp", None), "raw", None), "_sock", None)
        if sock is not None:
            sock.settimeout(min(25, remaining))
        block = res.read1(16384)
        if time.monotonic() > deadline:
            raise TimeoutError()
        if not block:
            return
        size += len(block)
        if size > 2 * 1024 * 1024:
            raise ValueError("response_too_large")
        yield block


def _event_lines(blocks):
    """Emit complete SSE lines once, including CRLF split across two reads."""
    pending = bytearray()
    cr = False
    for block in blocks:
        if cr and block.startswith(b"\n"):
            block = block[1:]
        cr = block.endswith(b"\r")
        lines = block.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n")
        for line in lines[:-1]:
            pending.extend(line)
            yield bytes(pending)
            pending.clear()
        pending.extend(lines[-1])


def _stream_response(blocks):
    data = bytearray()
    event = b""
    for line in _event_lines(blocks):
        if line:
            field, _, value = line.partition(b":")
            value = value.removeprefix(b" ")
            if field == b"event":
                event = value
                if event in (
                    b"error",
                    b"response.failed",
                    b"response.incomplete",
                    b"response.cancelled",
                ):
                    raise ValueError("stream_failed")
            elif field == b"data":
                data.extend(value + b"\n")
            continue
        if data:
            item = json.loads(data)
            data.clear()
            if not provider_checks.valid_envelope(item) or item.get("type") in (
                "error",
                "response.failed",
                "response.incomplete",
                "response.cancelled",
            ):
                raise ValueError("stream_failed")
            if item.get("type") == "response.completed":
                if event not in (b"", b"message", b"response.completed"):
                    raise ValueError("stream_not_completed")
                return item["response"]
        event = b""
    raise ValueError("stream_not_completed")


def _request(base, key, path, payload, deadline, stream=False):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError()
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        base + path,
        data=body,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )
    # Direct loopback; no environment proxy or response body enters the history.
    opener = loopback_opener()
    with opener.open(req, timeout=min(25, remaining)) as res:
        blocks = _blocks(res, deadline)
        return _stream_response(blocks) if stream else json.loads(b"".join(blocks))


def _diagnose(job, cfg, read_api_keys):
    job.update(status="running", summary="正在检查本池服务器接口，用户 HTTPS 端到端访问需单独验证")
    job["diagnosticContract"] = _diagnostic_contract(cfg)
    _save_job(job)
    deadline = time.monotonic() + 100
    try:
        keys = read_api_keys(cfg["configPath"])
        if not keys:
            _unrun_diagnostic_steps(job, "no_api_key")
            job.update(status="failed", summary="没有本池可用 Key，4 项均未实测")
            _save_job(job)
            emit_event(
                "diagnostic",
                job["pool"],
                job["status"],
                {"title": "本池接口检查", "detail": job["summary"]},
                job["id"],
            )
            return
        key = keys[0]
        contract = job["diagnosticContract"] = _diagnostic_contract(cfg, key)
        base = "http://127.0.0.1:" + str(cfg["port"]) + "/v1"
        probes = (
            ("模型目录", "models"),
            ("Responses · low", "response"),
            ("流式 Responses · low", "stream"),
            ("工具调用 · low", "tool"),
        )
        for label, kind in probes:
            step = _diagnostic_step(contract, label, kind)
            job["steps"].append(step)
            _save_job(job)
            if time.monotonic() >= deadline:
                step.update(
                    status="skipped",
                    reason="deadline_exhausted",
                    detail="未实测：本次检查时间预算已用尽",
                )
                _unrun_diagnostic_steps(job, "deadline_exhausted")
                break
            try:
                if kind == "models":
                    response = _request(base, key, "/models", None, deadline)
                    ids = provider_checks.catalog_ids(response)
                    if ids is None:
                        raise ValueError("invalid_model_directory")
                    ok = MODEL in ids
                    contract["catalogModelPresent"] = ok
                    step.update(
                        status="succeeded" if ok else "failed",
                        reason="model_advertised" if ok else "model_not_advertised",
                        detail="本次目录已收录目标模型；尚不代表生成成功"
                        if ok
                        else "本次目录未收录目标模型，后续 3 项生成检查未执行",
                    )
                else:
                    payload = {
                        "model": contract["model"],
                        "input": "Reply only OK.",
                        "reasoning": {"effort": "low"},
                        "max_output_tokens": 256,
                        "stream": kind == "stream",
                    }
                    if kind == "tool":
                        payload["input"] = "Call ops_probe with value OK."
                        payload["tools"] = [
                            {
                                "type": "function",
                                "name": "ops_probe",
                                "description": "Local diagnostic marker; no external execution.",
                                "parameters": {
                                    "type": "object",
                                    "properties": {"value": {"type": "string"}},
                                    "required": ["value"],
                                    "additionalProperties": False,
                                },
                                "strict": True,
                            }
                        ]
                        payload["tool_choice"] = {"type": "function", "name": "ops_probe"}
                    step["generationAttempted"] = True
                    contract["generationChecksAttempted"] += 1
                    response = _request(
                        base, key, "/responses", payload, deadline, stream=kind == "stream"
                    )
                    ok = _diagnostic_output(response, kind)
                    step.update(
                        status="succeeded" if ok else "failed",
                        reason="completed" if ok else "unexpected_response",
                        detail="本次本池服务器请求通过" if ok else "返回内容未满足本项检查条件",
                    )
            except urllib.error.HTTPError as exc:
                step.update(status="failed", reason="http_error", detail="HTTP " + str(exc.code))
                exc.close()
            except Exception as exc:
                step.update(
                    status="failed",
                    reason="request_error",
                    detail="检查失败：" + type(exc).__name__,
                )
            _save_job(job)
            if kind == "models" and step["status"] != "succeeded":
                reason = (
                    "model_not_advertised"
                    if contract["catalogModelPresent"] is False
                    else "catalog_request_failed"
                )
                _unrun_diagnostic_steps(job, reason)
                break
        ok = len(job["steps"]) == 4 and all(step["status"] == "succeeded" for step in job["steps"])
        job.update(
            status="succeeded" if ok else "failed",
            summary="本次本池服务器 4 项检查通过；用户 HTTPS 端到端及其他模型需单独验证"
            if ok
            else "本池检查未全部通过；未执行的项目已标记未实测",
        )
    except Exception as exc:
        _unrun_diagnostic_steps(job, "catalog_request_failed")
        job.update(status="failed", summary="诊断无法继续：" + type(exc).__name__)
    _save_job(job)
    emit_event(
        "diagnostic",
        job["pool"],
        job["status"],
        {"title": "本池接口检查", "detail": job["summary"]},
        job["id"],
    )


def submit_diagnostic(cfg, request_id, read_api_keys):
    if not current().features.diagnostics or not MODEL:
        raise ValueError("diagnostics disabled")
    if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", request_id):
        raise ValueError("requestId must contain 8-80 letters, digits, underscores or hyphens")
    pool = str(cfg["id"])
    with db() as conn:
        _reconcile_expired_jobs(conn, pool)
        row = conn.execute("SELECT * FROM jobs WHERE request_id=?", (request_id,)).fetchone()
        if row:
            if row["pool"] != pool:
                raise ValueError("requestId belongs to another pool")
            return json.loads(row["payload"])
        row = conn.execute(
            "SELECT payload FROM jobs WHERE pool=? AND status IN ('queued','running')", (pool,)
        ).fetchone()
        if row:
            return json.loads(row["payload"])
        # Bound repeated manual diagnostics to one new job per pool per minute.
        row = conn.execute(
            "SELECT created FROM jobs WHERE pool=? AND json_extract(payload,'$.startFailed') IS NOT 1 "
            "ORDER BY created DESC LIMIT 1",
            (pool,),
        ).fetchone()
        if row and time.time() - row["created"] < 60:
            raise ValueError("请稍等一分钟再运行诊断")
        now = int(time.time())
        job = {
            "id": uuid.uuid4().hex,
            "kind": "diagnostic",
            "pool": pool,
            "status": "queued",
            "createdAt": now,
            "updatedAt": now,
            "summary": "诊断已排队",
            "steps": [],
            "diagnosticContract": _diagnostic_contract(cfg),
        }
        conn.execute(
            "INSERT INTO jobs VALUES (?,?,?,?,?,?,?)",
            (job["id"], request_id, pool, "queued", now, now, json.dumps(job)),
        )
        conn.execute(
            "DELETE FROM jobs WHERE pool=? AND status NOT IN ('queued','running')"
            " AND id NOT IN (SELECT id FROM jobs WHERE pool=?"
            " ORDER BY created DESC,rowid DESC LIMIT 100)",
            (pool, pool),
        )
    # Copy prevents worker mutations from racing HTTP JSON serialization.
    answer = json.loads(json.dumps(job))
    try:
        threading.Thread(
            target=_diagnose, args=(job, dict(cfg), read_api_keys), daemon=True
        ).start()
    except (OSError, RuntimeError):
        job.update(
            status="interrupted",
            startFailed=True,
            summary="检查未启动，未发起模型请求，可立即重试。",
        )
        _save_job(job)
        return job
    return answer


def start_monitor(build_status, reconcile_keys, collect_incidents=None):
    global _monitor_started

    def worker():
        failed = set()

        def check(name, run):
            try:
                run()
            except Exception as exc:
                if name in failed:
                    return
                failed.add(name)
                status, detail = "failed", {"title": name + "失败", "detail": type(exc).__name__}
            else:
                if name not in failed:
                    return
                failed.remove(name)
                status, detail = "resolved", {"title": name + "恢复"}
            try:
                emit_event("monitor", "ops-monitor", status, detail)
            except Exception:
                pass  # History storage must not stop either periodic check.

        next_status = 0
        while True:
            KEYS_CHANGED.clear()
            check("Billing 名单核对", reconcile_keys)
            if time.monotonic() >= next_status:
                if collect_incidents:
                    check("请求记录采集", collect_incidents)
                check("状态采集", build_status)
                next_status = time.monotonic() + 60
            KEYS_CHANGED.wait(max(0, next_status - time.monotonic()))

    with LOCK:
        if _monitor_started:
            return
        threading.Thread(target=worker, daemon=True).start()
        _monitor_started = True
