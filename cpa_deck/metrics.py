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
from .managed.projection import people, publishable_label
from .pool_display import pool_status
from .state import Problem, member_revision, version

from .plans import (
    PLANS,
    SHARED_KEYS,
    latest_samples,
    quota_reply_ok,
    quota_poll_targets,
    quota_timestamp,
    quota_window_seconds,
    shared_windows,
    subscription,
    weekly_estimate,
)


def aggregate(stats, hours):
    requests, failures = f"requests_{hours}h", f"failures_{hours}h"
    tokens, money = f"total_tokens_{hours}h", f"money_{hours}h"
    count = failed = total = 0
    costs = []
    for stat in stats:
        if stat[requests]:
            count += stat[requests]
            failed += stat[failures]
            total += stat[tokens]
            costs.append(stat[money])
    return dict(
        hours=hours,
        available=True,
        successRate=round(100 * (count - failed) / count, 2) if count else None,
        requests=count,
        failures=failed,
        totalTokens=total,
        money=_aggregate_money(costs),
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
                keyId=kid if profile else "",
                label=name,
                memberId=profile["memberId"]
                if profile and not profile.get("generatedName")
                else None,
                maskedKey=profile.get("maskedKey") or "•••• " + kid[:6] if profile else "",
                active=bool(profile) and not profile.get("historical", False),
                **summarize([stat]),
            )
        )
    return dict(items=items, byMember=True, **summarize(stats.values()))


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


def publication(pool, data, quota, generated, directory, *, limits=None, minimum=1):
    # Never serialize the administrative stack. Slugs, labels and models require explicit opt-in.
    stack = dict(
        name=pool.public_name if publishable_label(pool.public_name, 48) else pool.public_slug,
        publicSlug=pool.public_slug,
        poolStatus=pool_status("unknown", quota),
        publicPath=f"/{pool.public_slug}/",
        weeklyQuota={"available": False},
        usageSummary={"available": False},
        modelUsage=[],
    )
    if pool.public_quota:
        stack["weeklyQuota"] = weekly_estimate(quota, minimum)
    if data["available"]:

        def ranks(stats, hours):
            if not pool.public_ranking:
                return []

            def eligible():
                for kid, stat in stats.items():
                    person = directory.get(kid)
                    if not person or person.get("generatedName") or stat[f"requests_{hours}h"] <= 0:
                        continue
                    usage = aggregate([stat], hours)
                    yield (
                        person.get("memberId"),
                        person.get("alias"),
                        person.get("historical") is True,
                        {
                            k: usage[k]
                            for k in ("hours", "available", "requests", "totalTokens", "money")
                        },
                    )

            return people(
                eligible(), f"usage{hours}h", aliases=pool.public_aliases, pad=2, limits=limits
            )

        # Preserve the complete totals when only part of the breakdown is eligible.
        stack["usageSummary"] = summarize(data["stats"].values())
        stack["billingCoverage"] = {
            k: data["coverage"][k] for k in ("fullWindow24h", "fullWindow72h")
        }
        for h in (24, 72):
            stack[f"keyUsage{h}h"] = ranks(data["stats"], h)
        for name in pool.public_models:
            stats = data["modelStats"].get(name)
            if stats and publishable_label(name, 80):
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


def quotas(ids, items, now):
    windows = defaultdict(list)
    plans = Counter()
    latest = latest_samples(items, ids, now)
    now = int(now)
    times = []
    ready = limited = stale = 0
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
        if not stamp or item.get("status") not in (None, "", "completed"):
            continue
        if now - stamp > 3600:
            stale += 1
            continue
        used_windows = set()
        readable, conflict = shared_windows(rows, code)
        exhausted = False
        allowed = not conflict
        for w in readable:
            if not isinstance(w, dict):
                continue
            # Do not mix model/feature-specific caps into the shared account allowance.
            if w.get("key") not in SHARED_KEYS:
                continue
            seconds = quota_window_seconds(w)
            used = w.get("usedPercent")
            reset = quota_timestamp(w.get("resetAt"))
            if (
                seconds not in (18000, 604800)
                or seconds in used_windows
                or type(used) not in (int, float)
                or not 0 <= used <= 1e12
                or (w.get("resetAt") not in (None, "") and reset is None)
                or (reset is not None and reset <= now)
            ):
                allowed = False
                continue
            used_windows.add(seconds)
            available = w.get("limitReached") is not True and w.get("allowed") is not False
            exhausted |= not available or used >= 100
            allowed &= w.get("allowed") is True
            # shared_windows already discarded conflicting durations. Preserve a
            # verified short window for diagnostics even if the weekly sample
            # was invalid. Ambiguous accounts never feed the weekly estimate.
            if not conflict or seconds == 18000:
                windows[code, seconds].append(max(0, 100 - used) if available else 0)
        if used_windows:
            times.append(stamp)
            if exhausted and not conflict:
                limited += 1
            elif allowed:
                ready += 1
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
    result = dict(
        sourceAvailable=True,
        codexAccounts=len(ids),
        cachedAccounts=len(times),
        capacity=dict(
            available=True,
            totalAccounts=len(ids),
            readyAccounts=ready,
            limitedAccounts=limited,
            staleAccounts=stale,
            unknownAccounts=len(ids) - ready - limited - stale,
        ),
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
    result["weeklyEstimate"] = weekly_estimate(result)
    return result


class Keeper:
    """Snapshots are cache-only. An explicit, separately authorized request can enqueue once."""

    def __init__(self, pool):
        self.pool = pool
        self.retry = 0

    def get(self, now=None):
        return self._request(now)

    def enqueue(self, allowed, watch=None):
        if not self.pool.keeper_refresh or not allowed():
            raise Problem("forbidden", 403)
        return self._request(None, allowed, watch)

    def _request(self, now, allowed=None, watch=None):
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
                selected = (
                    watch.select(db)
                    if watch
                    else [
                        r[0]
                        for r in db.execute(
                            """SELECT identity FROM usage_identities WHERE lower(type)='codex'
                    AND lower(auth_type_name)='oauth' AND coalesce(disabled,0)=0
                    AND coalesce(is_deleted,0)=0 AND identity<>'' LIMIT 2001"""
                        )
                    ]
                )
            ids = set(selected)
            check(len(selected) <= 2000)
            if allowed is not None:
                check(
                    len(ids) == len(selected)
                    and all(
                        isinstance(i, str)
                        and 0 < len(i) <= 256
                        and i.strip() == i
                        and i.isprintable()
                        for i in ids
                    )
                )
            if not ids:
                # Only the database was read. Do not attempt (or imply) a login.
                stamp = int(time.time()) if now is None else now
                return dict(quotas(ids, [], stamp), cacheChecked=False)

            def request(route, body, headers):
                return exchange(
                    p.keeper_port,
                    p.keeper_base_path + "/api/v1/" + route,
                    {"X-CPA-Usage-Keeper-Request": "fetch", **headers},
                    "POST" if body is not None else "GET",
                    body,
                )

            if allowed is not None and not allowed():
                raise Problem("forbidden", 403)
            _, headers = request("auth/login", {"password": p.keeper_secret}, {})
            jar = SimpleCookie()
            for value in headers.get_all("Set-Cookie", []):
                jar.load(value)
            check(jar)
            session = {"Cookie": "; ".join(f"{k}={v.coded_value}" for k, v in jar.items())}

            def query(route, body=None):
                return request(route, body, session)[0]

            try:
                if allowed is not None:
                    if not allowed():
                        raise Problem("forbidden", 403)
                    started = time.time()
                    reply = query("quota/refresh", {"auth_indexes": sorted(ids)})
                    counts = {"rejected": 0}
                    targets = quota_poll_targets(reply, ids, counts)
                    # An acknowledgement is not evidence of successful collection.
                    # Never send identifiers or raw upstream errors back to the browser.
                    confirmed = counts["accepted"] + counts["duplicate"]
                    receipt = dict(requested=len(ids), acknowledged=confirmed)
                    if watch:
                        watch.observe(receipt, targets, started, query)
                    return receipt
                data = query("quota/cache", {"auth_indexes": sorted(ids)})
                check(quota_reply_ok(data) and isinstance(data.get("items"), list))
                # A cache refresh can finish after collection starts. Compare
                # with receipt time while continuing to reject future samples.
                stamp = time.time() if now is None else now
                return dict(quotas(ids, data["items"], stamp), cacheChecked=True)
            finally:
                query("auth/logout", {})
        except Problem as exc:
            if exc.code == "forbidden":
                raise
            if exc.code == "upstream-auth":
                self.retry = float("inf")
                return {"sourceAvailable": False, "authBlocked": True}
            self.retry = time.monotonic() + 60
            return {"sourceAvailable": False}
        except Exception:
            self.retry = time.monotonic() + 60
            return {"sourceAvailable": False}


def collect(state, native, keeper, *, limit_fields=(), minimum=1):
    pool = native.pool
    now = datetime.now(timezone.utc)
    history = {}
    retained = {}
    try:
        keys, tag = native.keys()
        directory, pending = state.directory_snapshot(
            pool.id,
            keys,
            check_pending=pool.keys_write or pool.billing_write,
            retained=retained,
            history=history,
            observe=bool(tag),
            # Status and usage never grant profile editing. Avoid a scan of
            # all other pools on each refresh. The directory reads it afresh.
            include_edits=False,
        )
        ok = True
    except Exception:
        keys, tag, directory, pending, ok = [], None, {}, None, False
    data = ledger(pool, keys, now)
    quota = keeper.get()
    known = {**history, **directory} if ok and history else directory
    usage = management_usage(data, known)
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
        # A successful management read alone does not verify the model route.
        poolStatus=pool_status("unknown", quota),
        statusText="管理接口在线" if ok else "管理接口不可用",
        apiKeyCount=len(keys) if ok else None,
        apiKeysAvailable=ok,
        writePending=pending,
        memberRevision=member_revision(pool.id, tag, directory) if ok else None,
        keyUsage=usage,
        quotaSummary=quota,
        checks=checks,
    )
    if ok and retained:
        # Expiration does not change the active keys or their write precondition.
        stack["retainedRevision"] = version(
            [pool.id, {mid: [m["inactiveSince"], m["version"]] for mid, m in retained.items()}]
        )
    if not pool.public_slug:
        return stack, None
    limits = None
    if limit_fields and ok and not pending and data["available"] and keys and tag:
        from .issuance import public_limits

        try:
            records, plans = native.policies()
            if native.keys() == (keys, tag):
                limits = public_limits(pool, keys, directory, records, plans, limit_fields)
        except Exception:
            # A missing or changing plan must not suppress other public information.
            pass
    return stack, publication(
        pool, data, quota, int(time.time()), known, limits=limits, minimum=minimum
    )
