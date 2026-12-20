"""Project one ledger snapshot into management and separately allowlisted public views."""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone, timedelta
from http.cookies import SimpleCookie
import sqlite3
import time

from .config import check
from .ledger import read_usage, _aggregate_money
from .native import exchange, key_id, scope
from .state import Problem, member_revision

from .plans import PLANS, shared_windows, subscription


def aggregate(stats, hours):
    active = [s for s in stats if s[f"requests_{hours}h"]]
    count = sum(s[f"requests_{hours}h"] for s in active)
    failed = sum(s[f"failures_{hours}h"] for s in active)
    return dict(
        hours=hours,
        available=True,
        successRate=round(100 * (count - failed) / count, 2) if count else None,
        requests=count,
        failures=failed,
        totalTokens=sum(s[f"total_tokens_{hours}h"] for s in active),
        money=_aggregate_money(s[f"money_{hours}h"] for s in active),
    )


def summarize(groups):
    return {"usage24h": aggregate(groups, 24), "usage72h": aggregate(groups, 72), "available": True}


def detailed(stats, directory):
    items = []
    for kid, stat in stats.items():
        profile = directory.get(kid)
        name = profile["alias"] if profile else "历史 / 未匹配"
        items.append(
            dict(
                keyId=kid if profile else "", label=name, active=bool(profile), **summarize([stat])
            )
        )
    return dict(items=items, **summarize(stats.values()))


def ledger(pool, keys, now):
    if not pool.ledger:
        return {"available": False}
    cutoffs = {h: now - timedelta(hours=h) for h in (24, 72)}
    return read_usage(
        pool.ledger,
        {scope(k): key_id(k) for k in keys},
        cutoffs,
        now=now,
        introduced_at=pool.history_start,
        retention_days=pool.retention_days,
    )


def management_usage(data, directory):
    if not data["available"]:
        return dict(available=False, error="未配置 Billing 账本或无法读取，金额未知")
    return dict(
        **detailed(data["stats"], directory),
        moneySource="billing-recorded-cost",
        billingCoverage=data["coverage"],
        modelUsage=[
            dict(model=m, label=m, **detailed(group, directory))
            for m, group in data["modelStats"].items()
        ],
    )


def publication(pool, data, quota, generated, directory):
    # Never serialize the administrative stack. Slugs, labels and models require explicit opt-in.
    stack = dict(
        name=pool.public_name,
        publicSlug=pool.public_slug,
        publicPath=f"/{pool.public_slug}/",
        weeklyQuota={"available": False},
        usageSummary={"available": False},
        modelUsage=[],
    )
    if pool.public_quota:
        groups = []
        for row in quota.get("windows", []):
            if row["windowSeconds"] != 604800 or row["sampleCount"] < 3:
                continue
            groups.append(
                {
                    k: row[k]
                    for k in ("plan", "planLabel", "sampleCount", "accountCount", "remainingPct")
                }
            )
        stack["weeklyQuota"] = {"available": bool(groups), "groups": groups}
    if data["available"]:

        def ranks(stats, hours):
            # No stable aliases or historical identifiers. Omit sparse groups.
            if not pool.public_ranking:
                return []
            period = f"usage{hours}h"
            by_member = defaultdict(list)
            for kid, stat in stats.items():
                if kid in directory and stat[f"requests_{hours}h"] > 0:
                    by_member[directory[kid]["memberId"]].append(stat)
            if len(by_member) < 3:
                return []
            rows = [{period: aggregate(group, hours)} for group in by_member.values()]
            rows.sort(
                key=lambda r: (
                    -(r[period]["money"]["amountUsd"] if r[period]["money"]["available"] else -1),
                    -r[period]["requests"],
                )
            )
            return [dict(label=f"#{i:02d}", **r) for i, r in enumerate(rows, 1)]

        # Preserve the complete totals when only part of the breakdown is eligible.
        stack["usageSummary"] = summarize(data["stats"].values())
        stack["billingCoverage"] = {
            k: data["coverage"][k] for k in ("fullWindow24h", "fullWindow72h")
        }
        for h in (24, 72):
            stack[f"keyUsage{h}h"] = ranks(data["stats"], h)
        for name in pool.public_models:
            stats = data["modelStats"].get(name)
            if stats:
                stack["modelUsage"].append(
                    dict(
                        model=name,
                        label=name,
                        keyUsage24h=ranks(stats, 24),
                        keyUsage72h=ranks(stats, 72),
                        **summarize(stats.values()),
                    )
                )
    return {"public": True, "generatedAt": generated, "stacks": [stack]}


def timestamp(raw):
    if type(raw) in (float, int):
        return int(raw) if 0 <= raw <= 253402300799 else None
    if isinstance(raw, str):
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo:
                return int(dt.timestamp())
        except (OverflowError, ValueError):
            pass
    return None


def quotas(ids, items, now):
    windows = defaultdict(list)
    plans = Counter()
    latest = {}
    times = []
    for item in items:
        if not isinstance(item, dict):
            continue
        auth = item.get("auth_index") or item.get("authIndex")
        if not isinstance(auth, str) or auth not in ids:
            continue
        stamp = timestamp(item.get("refreshed_at") or item.get("refreshedAt"))
        # A late duplicate must not override a newer, successful read for the same account.
        if stamp is None or stamp > now:
            continue
        if auth not in latest or latest[auth][0] < stamp:
            latest[auth] = (stamp, item)
    missing = len(ids) - len(latest)
    if missing:
        plans["unknown"] += missing
    for stamp, item in latest.values():
        quota = item.get("quota")
        if not isinstance(quota, dict):
            quota = {}
        rows = quota.get("quota")
        if not isinstance(rows, list):
            rows = []
        code = subscription(quota, rows)
        plans[code] += 1
        if not stamp or now - stamp > 3600 or item.get("status") not in (None, "", "completed"):
            continue
        used_windows = set()
        readable, _ = shared_windows(rows, code)
        for w in readable:
            if not isinstance(w, dict):
                continue
            # Do not mix model/feature-specific caps into the shared account allowance.
            if w.get("key") not in (
                None,
                "",
                "rate_limit.primary_window",
                "rate_limit.secondary_window",
                "weekly",
                "5h",
            ):
                continue
            window = w.get("window")
            seconds = window.get("seconds") if isinstance(window, dict) else None
            if seconds is None:
                seconds = w.get("windowSeconds")
            used = w.get("usedPercent")
            reset = timestamp(w.get("resetAt"))
            if (
                type(seconds) not in (int, float)
                or seconds not in (18000, 604800)
                or seconds in used_windows
                or type(used) not in (int, float)
                or not 0 <= used <= 1e12
                or (w.get("resetAt") not in (None, "") and reset is None)
                or (reset is not None and reset <= now)
            ):
                continue
            used_windows.add(seconds)
            available = w.get("limitReached") is not True and w.get("allowed") is not False
            windows[code, seconds].append(max(0, 100 - used) if available else 0)
        if used_windows:
            times.append(stamp)
    groups = []
    for (plan, seconds), samples in sorted(windows.items()):
        remaining = round(sum(samples) / len(samples), 2)
        groups.append(
            dict(
                plan=plan,
                planLabel=PLANS.get(plan, "其他"),
                windowSeconds=seconds,
                label="7 天" if seconds == 604800 else "5 小时",
                remainingPct=remaining,
                usedPct=100 - remaining,
                sampleCount=len(samples),
                accountCount=plans[plan],
            )
        )
    oldest = min(times, default=None)
    return dict(
        sourceAvailable=True,
        codexAccounts=len(ids),
        cachedAccounts=len(times),
        plans=[
            dict(plan=plan, label=PLANS.get(plan, "其他"), count=n)
            for plan, n in sorted(plans.items())
        ],
        windows=groups,
        freshness=dict(
            ok=len(times) == len(ids),
            updatedAt=oldest,
            ageSec=now - oldest if oldest else None,
            label="有效" if times and len(times) == len(ids) else "缺失或过期",
        ),
    )


class Keeper:
    """Read only cached quota. Never invoke a provider or request a quota refresh."""

    def __init__(self, pool):
        self.pool = pool
        self.retry = 0

    def get(self, now=None):
        p = self.pool
        if self.retry == float("inf"):
            return {"sourceAvailable": False, "authBlocked": True}
        if not p.keeper_db or time.monotonic() < self.retry:
            return {"sourceAvailable": False}
        try:
            with closing(
                sqlite3.connect(p.keeper_db.as_uri() + "?mode=ro", uri=True, timeout=0.2)
            ) as db:
                db.execute("PRAGMA query_only=ON")
                db.execute("PRAGMA trusted_schema=OFF")
                deadline = time.monotonic() + 2
                db.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
                ids = {
                    r[0]
                    for r in db.execute(
                        """SELECT identity FROM usage_identities WHERE lower(type)='codex'
                    AND lower(auth_type_name)='oauth' AND coalesce(disabled,0)=0
                    AND coalesce(is_deleted,0)=0 AND identity<>'' LIMIT 2001"""
                    )
                }
            check(len(ids) <= 2000)
            if not ids:
                # Only the database was read. Do not attempt (or imply) a login.
                stamp = int(time.time()) if now is None else now
                return dict(quotas(ids, [], stamp), cacheChecked=False)

            def post(route, body, headers):
                return exchange(
                    p.keeper_port,
                    p.keeper_base_path + "/api/v1/" + route,
                    {"X-CPA-Usage-Keeper-Request": "fetch", **headers},
                    "POST",
                    body,
                )

            _, headers = post("auth/login", {"password": p.keeper_secret}, {})
            jar = SimpleCookie()
            for value in headers.get_all("Set-Cookie", []):
                jar.load(value)
            check(jar)
            session = {"Cookie": "; ".join(f"{k}={v.coded_value}" for k, v in jar.items())}
            try:
                data, _ = post("quota/cache", {"auth_indexes": sorted(ids)}, session)
                check(isinstance(data.get("items"), list))
                # A cache refresh can finish after collection starts. Compare
                # with receipt time while continuing to reject future samples.
                stamp = int(time.time()) if now is None else now
                return dict(quotas(ids, data["items"], stamp), cacheChecked=True)
            finally:
                post("auth/logout", {}, session)
        except Problem as exc:
            if exc.code == "upstream-auth":
                self.retry = float("inf")
                return {"sourceAvailable": False, "authBlocked": True}
            self.retry = time.monotonic() + 60
            return {"sourceAvailable": False}
        except Exception:
            self.retry = time.monotonic() + 60
            return {"sourceAvailable": False}


def collect(state, native, keeper):
    pool = native.pool
    now = datetime.now(timezone.utc)
    try:
        keys, tag = native.keys()
        directory, pending = state.directory_snapshot(
            pool.id, keys, check_pending=pool.keys_write or pool.billing_write
        )
        ok = True
    except Exception:
        keys, tag, directory, pending, ok = [], None, {}, None, False
    data = ledger(pool, keys, now)
    quota = keeper.get()
    usage = management_usage(data, directory)
    # Rankings are sparse. Only an identified directory and a successful ledger
    # read can prove a missing key had no activity in either window.
    usage["keysAvailable"] = ok
    if ok and data["available"] and not directory.keys() <= data["stats"].keys():
        usage["idleKey"] = summarize([])
    checks = [dict(label="CPA v8", ok=ok, detail="客户端密钥列表")]
    if pool.keys_write or pool.billing_write:
        checks.append(dict(label="条件写入", ok=bool(tag), detail="强 ETag"))
    if pool.ledger:
        checks.append(dict(label="Billing", ok=data["available"], detail="账本只读连接"))
    if pool.keeper_db:
        detail = "额度缓存"
        if quota.get("authBlocked"):
            detail = "Keeper 拒绝认证，已暂停连接。请核对配置后重启 Deck。"
        elif quota.get("cacheChecked") is False:
            detail = "暂无可查询账号，未验证缓存连接。"
        checks.append(dict(label="Usage Keeper", ok=quota["sourceAvailable"], detail=detail))
    stack = dict(
        id=pool.number,
        name=pool.name,
        publicSlug=pool.id,
        apiExternalUrl=pool.api_url,
        ok=ok,
        statusText="管理接口在线" if ok else "管理接口不可用",
        apiKeyCount=len(keys) if ok else None,
        apiKeysAvailable=ok,
        writePending=pending,
        memberRevision=member_revision(pool.id, tag, directory) if ok else None,
        keyUsage=usage,
        quotaSummary=quota,
        checks=checks,
    )
    return stack, publication(
        pool, data, quota, int(time.time()), directory
    ) if pool.public_slug else None
