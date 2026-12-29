"""Fixed loopback API clients. A browser never chooses a network destination."""

from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import re
import secrets
import time
from threading import RLock

from .auth import unique
from .ledger import history_id
from .managed.codex_login import DEVICE_STARTS
from .config import check, strict
from .cpa_api import (
    API_CALL,
    BILLING,
    KEYS,
    PLUGINS,
    active_billing,
    billing_key_active,
    billing_reply,
    billing_scopes,
    plan_members,
    read_reply,
    response_etag,
)
from .state import Problem, expect, version

PERIODS = (86400, 604800, 2592000)
HEX = re.compile("[0-9a-f]{64}")
MAX_RESPONSE = 2 * 1024 * 1024


def key_id(key):
    return hashlib.sha256(key.encode()).hexdigest()[:18]


def scope(key):
    return hashlib.sha256(b"cli-proxy-api:caller-scope:v1\0" + key.encode()).hexdigest()


def exchange(port, path, headers, method="GET", body=None, *, report_size=None):
    connection = HTTPConnection(
        "127.0.0.1", port, timeout=40 if path == API_CALL or path in DEVICE_STARTS else 4
    )
    try:
        data = json.dumps(body, allow_nan=False).encode() if body is not None else None
        connection.request(method, path, data, {"Content-Type": "application/json", **headers})
        with connection.getresponse() as response:
            if response.status in (409, 412):
                raise Problem("changed")
            if response.status == 429:
                raise Problem("limited", 503)
            if response.status in (401, 403):
                raise Problem("upstream-auth", 503)
            if response.status not in (200, 201, 204):
                raise Problem("upstream", 503)
            raw = read_reply(response, MAX_RESPONSE)
            check(len(raw) <= MAX_RESPONSE)
            value = json.loads(raw or b"{}", object_pairs_hook=unique)
            if report_size is not None:
                report_size(len(raw))
            return value, response.headers
    finally:
        connection.close()


def index(rows, field):
    check(isinstance(rows, list))
    result = {}
    for row in rows:
        name = row[field]
        check(type(name) is str and name and name not in result)
        result[name] = row
    return result


def money(value):
    check(type(value) in (str, int, float))
    num = Decimal(str(value))
    check(num.is_finite() and 0 <= num <= 1_000_000_000 and num.as_tuple().exponent >= -324)
    return num or Decimal(0)


def valid_budget_amount(value):
    return (
        type(value) in (str, int, float)
        and re.fullmatch(r"(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,2})?", str(value)) is not None
        and 0 < Decimal(str(value)) <= 1_000_000
    )


def plan_binding(record, plans):
    """Ignore changing balances, but check the assigned limits and window anchors."""
    bound = record.get("plan_id") or ""
    plan = plans.get(bound) or {}
    fields = ("id", "period_seconds", "amount", "cycle_anchor_at", "request_limit", "token_limit")
    windows = [[w.get(k) for k in fields] for w in plan.get("windows") or []]
    return version([bound, plan.get("currency"), plan.get("shared_quota", False), windows])


def cycle_time(value):
    if value in (None, ""):
        return None
    check(isinstance(value, str) and len(value) <= 40)
    stamp = datetime.fromisoformat(value)
    check(stamp.tzinfo is not None and stamp.year >= 1970)
    return value


def limit_version(directory_version, policy_version):
    # The operator confirmed both the member and the current Billing policy.
    return version([directory_version, policy_version]) if directory_version else None


def budget(pool, key, records, plans, *, bindings=None, project=None):
    sid = scope(key)
    rid = "ops-key-" + (pool.billing_namespace or pool.id) + "-" + sid
    record = records.get(sid)
    if not record or not billing_key_active(record):
        return None
    bound = record.get("plan_id") or ""
    plan = plans.get(rid)
    concurrency = record.get("concurrency_limit", 0)
    check(type(concurrency) is int and 0 <= concurrency <= 10000)
    if bindings is None:
        bindings = plan_members(records)
    owners = bindings.get(rid, [])
    output = {
        "concurrency": concurrency,
        "amount": None,
        "period": None,
        "used": None,
        "binding": plan_binding(record, plans),
        "version": version([pool.id, sid, concurrency, bound, plan, owners]),
        "managed": False,
    }
    if project is not None:
        output["projectedVersion"] = version([pool.id, sid, project, bound, plan, owners])
    if (bound and bound != rid) or (bound and not plan) or any(s != sid for s in owners):
        return output
    if plan is not None:
        windows = plan.get("windows", [])
        if (
            plan.get("shared_quota", False) is not False
            or plan.get("currency") != "USD"
            or plan.get("scopes") not in (None, [], [sid])
            or len(windows) != 1
        ):
            return output
        win = windows[0]
        if (
            win.get("period_seconds") not in PERIODS
            or not win.get("id")
            or not valid_budget_amount(win.get("amount"))
            or win.get("token_limit", 0) != 0
            or win.get("request_limit", 0) != 0
        ):
            return output
        if bound:
            output.update(amount=money(win["amount"]), period=win["period_seconds"])
            views = record.get("windows") or []
            if len(views) == 1 and views[0].get("id") == win["id"]:
                view = views[0]
                balances = [
                    d
                    for d in view.get("dimensions") or []
                    if d.get("currency") == "USD" and d.get("metric") == "amount"
                ]
                if len(balances) == 1 and money(balances[0]["limit"]) == output["amount"]:
                    balance = balances[0]
                    output["used"] = money(balance["used"])
                    output["remaining"] = (
                        money(balance["remaining"])
                        if "remaining" in balance
                        else max(Decimal(0), output["amount"] - output["used"])
                    )
                    output["start"] = cycle_time(view.get("start_at"))
                    output["end"] = cycle_time(view.get("end_at"))
    output["managed"] = True
    return output


@contextmanager
def reading(code):
    """A malformed upstream response is not invalid browser input."""
    try:
        yield
    except Problem as exc:
        if exc.code != "upstream":
            raise
        raise Problem(code, 503) from None
    except (
        OSError,
        HTTPException,
        KeyError,
        TypeError,
        ValueError,
        ArithmeticError,
        AttributeError,
    ):
        raise Problem(code, 503) from None


class Native:
    def __init__(self, pool):
        self.pool = pool
        self.blocked = False
        self.retry = 0
        self.lock = RLock()

    def call(self, path, method="GET", body=None, etag=None, *, report_size=None):
        headers = {"Authorization": "Bearer " + self.pool.secret}
        if etag:
            headers["If-Match"] = etag
        with self.lock:
            if self.retry > time.monotonic():
                raise Problem("limited", 503)
            if self.blocked:
                raise Problem("upstream-auth", 503)
            try:
                options = {"report_size": report_size} if report_size is not None else {}
                data, fields = exchange(self.pool.port, path, headers, method, body, **options)
                if path.startswith(BILLING + "/"):
                    billing_reply(data)
                return data, fields
            except Problem as err:
                if err.code == "limited":
                    self.retry = time.monotonic() + 60
                if err.code == "upstream-auth":
                    self.blocked = True
                raise

    def keys(self):
        with reading("keys-unavailable"):
            rows, headers = self.call(KEYS)
            check(isinstance(rows, list) and all(type(k) is str and k.strip() for k in rows))
            check(len(set(map(key_id, rows))) == len(rows))
            tag = response_etag(headers)
            return rows, tag if re.fullmatch(r'"[a-f0-9]{64}"', tag) else None

    def policies(self):
        check(self.pool.billing)
        with reading("billing-unavailable"):
            status = self.call(PLUGINS)[0]
            if active_billing(status) is None:
                raise Problem("billing-unavailable", 503)
            records = index(self.call(BILLING + "/keys")[0]["keys"], "scope")
            check(all(HEX.fullmatch(s) for s in records))
            return records, index(self.call(BILLING + "/plans")[0]["plans"], "id")

    def change(self, state, actor, cmd):
        pid = self.pool.id
        from . import issuance

        action = cmd["action"]
        issuing = action in ("create", "rotate")
        changing = issuing or action == "revoke"
        common = {"request", "action", "pool", "version"}
        extra = {
            "create": {"alias", "fullname", "member"},
            "rotate": {"kid"},
            "revoke": {"kid"},
            "budget": {"kid", "period", "amount"},
            "concurrency": {"kid", "concurrency"},
        }
        fields = common | extra[action]
        strict(cmd, fields | ({"templateVersion", "override"} if issuing else set()), fields)
        if changing and not self.pool.keys_write:
            raise Problem("read-only", 403)
        if action in ("budget", "concurrency") and not self.pool.billing_write:
            raise Problem("read-only", 403)
        check(isinstance(cmd["version"], str) and HEX.fullmatch(cmd["version"]))
        with self.lock:
            state.check_hold(actor, pid, cmd)
            keys, tag = self.keys()
            if not tag:
                # An otherwise valid confirmation became stale while the
                # form was open. Reload the directory with writes disabled.
                raise Problem("changed")
            directory = state.directory(pid, keys)
            directory_version = state.directory_version(pid, tag, directory)
            if changing:
                expect(cmd["version"], directory_version)
            old_key = None
            offer = profile = provision = policy = None
            if action != "create":
                old_key = next((k for k in keys if key_id(k) == cmd["kid"]), None)
                if not old_key:
                    raise Problem("changed")
            preserved = {}
            if issuing:
                offer = issuance.choose(pid, state.templates(pid), cmd, self.pool.billing_write)
                if action == "create":
                    profile = state.proposal(directory, cmd, owner=state.role(actor)[0])
                else:
                    who = directory[cmd["kid"]]
                    if who.get("generatedName"):
                        raise Problem("changed")
                    profile = who["memberId"], who["alias"], who["fullname"], None
                key = "sk-" + secrets.token_urlsafe(32)
                check(key_id(key) not in directory)
                if self.pool.billing_write:
                    with reading("billing-unavailable"):
                        provision = issuance.Provision(
                            self.pool.billing_namespace or pid,
                            keys,
                            key,
                            offer,
                            self.policies,
                            lambda path, body: self.call(BILLING + path, "POST", body)[0],
                        )
            else:
                key = old_key
                if action == "revoke":
                    if len(keys) <= 1:
                        raise Problem("last-key")
                    if self.pool.billing_write:
                        records, plans = self.policies()
                        for existing in keys:
                            sid = scope(existing)
                            row = records.get(sid)
                            if existing != key and row and billing_key_active(row):
                                preserved[sid] = issuance.binding(row, plans)
            kid = key_id(key)
            if action in ("budget", "concurrency"):
                policy = self.policy_edit(key, cmd, directory_version)
                expect(self.keys(), (keys, tag))
            state.prepare(actor, pid, cmd, kid)
            writing_keys = False
            next_version = None
            try:
                if changing:
                    updated = keys + [key] if issuing else [k for k in keys if k != key]
                    writing_keys = True
                    self.call(KEYS, "PUT", updated, tag)
                    writing_keys = False
                    after, after_tag = self.keys()
                    check(after == updated and after_tag and after_tag != tag)
                    if provision:
                        provision.apply(updated, lambda: expect(self.keys(), (updated, after_tag)))
                    elif self.pool.billing_write:
                        self.sync(after, after_tag, preserved)
                    if action == "rotate":
                        final = [k for k in updated if k != old_key]
                        if provision:
                            provision.before_retire(
                                updated, lambda: expect(self.keys(), (updated, after_tag))
                            )
                        # Once issued, a stale second PUT is an unresolved pair.
                        # Do not mark the whole operation as a no-write conflict.
                        self.call(KEYS, "PUT", final, after_tag)
                        saved, final_tag = self.keys()
                        check(saved == final and final_tag and final_tag != after_tag)
                        if provision:
                            provision.retire(
                                final, old_key, lambda: expect(self.keys(), (final, final_tag))
                            )
                elif policy:
                    path, method, body, verify = policy
                    self.call(BILLING + path, method, body)
                    records, plans = self.policies()
                    next_version = verify(budget(self.pool, key, records, plans), plans)
                    check(self.keys() == (keys, tag))
                retired = None
                if action in ("revoke", "rotate"):
                    who = directory[cmd["kid"]]
                    last = not issuing and not any(
                        m["memberId"] == who["memberId"]
                        for other, m in directory.items()
                        if other != kid
                    )
                    retired = cmd["kid"], history_id(scope(old_key)), who, last
                state.finish(cmd["request"], pid, kid, profile, retire=retired)
            except Exception as err:
                # An unconfirmed write is never automatically repeated or undone.
                if writing_keys and isinstance(err, Problem) and err.code == "changed":
                    state.finish(cmd["request"], pid, kid, status="conflict")
                    raise
                raise Problem("pending") from None
            if next_version:
                return {"kid": kid, "nextVersion": next_version}
            return {"key": key, "kid": kid, "alias": profile[1]} if issuing else {"kid": kid}

    def sync(self, keys, tag, preserved):
        check(self.pool.billing_write and keys and tag)
        check(self.keys() == (keys, tag))
        self.call(BILLING + "/keys/sync", "POST", {"keys": keys, "allow_empty": False})
        records, plans = self.policies()
        live = billing_scopes(records)
        check(live == set(map(scope, keys)) and self.keys() == (keys, tag))
        for sid, previous in preserved.items():
            row = records[sid]
            check(previous == (row.get("concurrency_limit", 0), plan_binding(row, plans)))

    def policy_edit(self, key, cmd, directory_version):
        concurrent = cmd["action"] == "concurrency"
        value = cmd["concurrency"] if concurrent else None
        if concurrent:
            check(type(value) is int and 0 <= value <= 10000)
        records, plans = self.policies()
        with reading("billing-unavailable"):
            current = budget(self.pool, key, records, plans, project=value)
        if not current or (cmd["action"] == "budget" and not current["managed"]):
            raise Problem("external-plan")
        expect(limit_version(directory_version, current["version"]), cmd["version"])
        sid = scope(key)
        rid = "ops-key-" + (self.pool.billing_namespace or self.pool.id) + "-" + sid
        plan = plans.get(rid)
        if concurrent:

            def verify(row, _):
                check(row and row["concurrency"] == value and row["binding"] == current["binding"])
                # A second edit may only follow the exact projected change.
                if row["version"] == current["projectedVersion"]:
                    return limit_version(directory_version, row["version"])

            return "/keys/concurrency", "POST", {"scope": sid, "concurrency_limit": value}, verify

        check(current["amount"] is None or current["used"] is not None)
        old = plan["windows"][0] if plan else None
        # Unbinding stops the cycle, even though Billing keeps the plan.
        # A new subscription starts on its first request. Only an amount
        # change to an active window is allowed to carry its schedule over.
        same_cycle = current["period"] is not None and current["period"] == cmd["period"]

        def verify_budget(row, new_plans):
            check(row and row["managed"] and row["amount"] == amount and row["period"] == period)
            check(row["concurrency"] == current["concurrency"])
            if amount is not None:
                check(row["used"] is not None)
            if old and amount is not None:
                saved = new_plans[rid]["windows"][0]
                check(saved["id"] == old["id"])
                if same_cycle:
                    check(saved.get("cycle_anchor_at") == old.get("cycle_anchor_at"))
                    start, end = current.get("start"), current.get("end")
                    if start and end and datetime.fromisoformat(end).timestamp() > time.time():
                        check(row.get("start") == start and row.get("end") == end)
                        check(row["used"] >= current["used"])

        if cmd["amount"] is None:
            check(cmd["period"] is None and current["amount"] is not None)
            amount = period = None
            return "/keys/unbind", "POST", {"scope": sid}, verify_budget
        check(type(cmd["amount"]) is str and valid_budget_amount(cmd["amount"]))
        amount, period = money(cmd["amount"]), cmd["period"]
        check(amount > 0 and type(period) is int and period in PERIODS)
        window = {"name": "USD", "amount": float(amount), "period_seconds": period}
        body = {"id": rid, "currency": "USD", "windows": [window], "scopes": [sid]}
        if old:
            window["id"] = old["id"]
            if same_cycle and old.get("cycle_anchor_at"):
                window["cycle_anchor_at"] = old["cycle_anchor_at"]
        else:
            body["name"] = "Deck " + key_id(key)
        return "/plans", "PATCH" if plan else "POST", body, verify_budget
