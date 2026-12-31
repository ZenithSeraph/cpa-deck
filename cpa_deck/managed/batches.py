"""One administrator decision per component, with one independent adapter target per pool."""

from hashlib import sha256

from . import maintenance as m
from . import restore_options


def common(values, default=""):
    values = set(values)
    return next(iter(values)) if len(values) == 1 else default


def destination(items, action):
    """A pool already on the chosen release needs neither an offer nor a restart."""
    field = "candidate" if action == "upgrade" else "pointVersion"
    choices = None
    for row in items:
        # The executor can skip a pool only when it is already healthy at the
        # destination. An unhealthy pool may still offer its own recovery action.
        allowed = {row["current"]} if row["healthy"] else set()
        if action in row["actions"]:
            allowed.add(row[field])
        choices = allowed if choices is None else choices & allowed
    if not choices:
        return ""
    if action == "upgrade" and not consistent(items):
        return ""
    return common(v for v in choices if v and any(r["current"] != v for r in items))


def consistent(items):
    releases = {
        (r["candidate"], r.get("candidateDigest", "")) for r in items if "upgrade" in r["actions"]
    }
    return len(releases) <= 1


def policy(items, hidden, pools):
    # Include stale, disabled-pool rules for revocation. Never inherit them on enable.
    all_rows = items + hidden
    rules = [row.get("daily", {}) for row in all_rows]
    if not any(rules):
        return {}
    clocks = [(r["at"], r["timezone"]) for r in rules if r]
    at, timezone = common(clocks, ("", ""))
    context = [[r["scope"], r.get("daily", {}).get("revoke", "")] for r in all_rows]
    token = sha256(m.encode([pools, context])).hexdigest()
    expected = sha256(m.encode([token, [r.get("expected", "") for r in rules]])).hexdigest()

    # Include the newest wave even when a failure withdrew its grant. A pool
    # with no grant and no result in this wave is not a pending participant.
    def stamp(rule):
        return rule.get("startedAt") or rule.get("updated", 0)

    newest = max(map(stamp, rules))
    wave = [r for r in rules if r.get("updates") or r.get("backups") or stamp(r) == newest]
    value = dict(
        at=at,
        timezone=timezone,
        expected=expected,
        revoke=token,
        enabledAt=min(
            (r.get("enabledAt", 0) for r in rules if r.get("updates") or r.get("backups")),
            default=0,
        ),
        **receipt(wave),
        backupStale=any(r.get("backupStale") for r in rules),
    )
    for field in ("updates", "backups"):
        flags = [bool(r.get(field)) for r in rules]
        value[field] = any(flags)
        value[field + "Mixed"] = any(flags) and (
            not all(flags) or any(r.get("daily", {}).get(field) for r in hidden)
        )
    # A failed dispatch can turn off its own grant. Keep its evidence for
    # the window summary without changing the latest dispatch shown above.
    earlier = [
        r
        for r in rules
        if stamp(r) < newest
        and not (r.get("updates") or r.get("backups"))
        and r.get("status") in ("failed", "interrupted", "skipped")
    ]
    if earlier or (len(wave) > 1 and not value["startedAt"]):
        fields = ("enabledAt", "startedAt", "updated", "status", "updates", "backups", "outcome")
        value["windowRecords"] = [{k: r[k] for k in fields if k in r} for r in wave + earlier]
    return value


def receipt(wave):
    problems = [r for r in wave if r.get("status") in ("failed", "interrupted")]
    skipped = [r for r in wave if r.get("status") == "skipped"]
    last = max(problems or skipped or wave, key=lambda r: r.get("updated", 0))
    started = common((r.get("startedAt", 0) for r in wave), 0)
    updated = max(r.get("updated", 0) for r in wave) if started else last.get("updated", 0)
    status = last.get("status", "")
    if started and not (problems or skipped):
        states = {r.get("status") for r in wave}
        if "running" in states:
            status = "running"
        elif "updated" in states:
            status = "updated"
    return dict(
        startedAt=started,
        updated=updated,
        status=status,
        reason=last.get("reason", ""),
        backupSucceeded=all(r.get("backupSucceeded") for r in wave),
    )


def explain(row):
    # Legacy adapters combine identity, scope and compatibility in one code.
    # Preserve the adapter's actions and revision; describe the limit next to rollback.
    if (
        row["healthy"]
        and row["reason"] == "incompatible"
        and "rollback" not in row["actions"]
        and "check" in row["actions"]
        and "backup" in row["actions"]
    ):
        legacy = "" if row.get("rollbackDetail") else "incompatible"
        return dict(row, reason="", rollbackReason=legacy)
    return row


def component(name, rows, pools):
    """Build an allowlisted summary. Hash every member's original revision and order."""
    by_slug = {row["scope"]: row for row in rows if row["component"] == name}
    if not by_slug:
        return None
    if name == "cpa":
        return explain(by_slug["all"])
    items = [explain(by_slug[slug]) for slug in pools if slug in by_slug]
    hidden = [r for s, r in sorted(by_slug.items()) if s not in pools]
    complete = bool(items) and len(items) == len(pools) and all(r.get("expected") for r in items)
    latest = [r.get("latest", {}).get("created") or r.get("backupAt", 0) for r in items]
    reason = next((r["reason"] for r in items if r["reason"]), "")
    healthy = complete and all(r["healthy"] for r in items)
    if not complete:
        reason = "incomplete"
    available = []
    candidate = point = ""
    history = any("restoreOptions" in item for item in items)
    if complete:
        available = [a for a in ("check", "backup") if all(a in r["actions"] for r in items)]
        candidate = destination(items, "upgrade") if healthy else ""
        point = "" if history else destination(items, "rollback")
        if candidate:
            available.append("upgrade")
        elif any("upgrade" in r["actions"] for r in items):
            reason = reason or "versions"
        if point:
            available.append("rollback")
    row = dict(
        component=name,
        scope="all",
        current=common(r["current"] for r in items),
        mixed=len({r["current"] for r in items if r["current"]}) > 1,
        candidate=candidate,
        pointVersion=point,
        backupAt=min(latest) if complete else 0,
        healthy=healthy,
        reason=reason,
        actions=available,
        expected=sha256(m.encode([name, pools, [r.get("expected") for r in items]])).hexdigest(),
        members=[
            dict(
                scope=r["scope"],
                current=r["current"],
                healthy=r["healthy"],
                reason=r["reason"],
                rollbackReason=r.get("rollbackReason", ""),
                rollbackDetail=r.get("rollbackDetail", ""),
                rollbackVersion=r["pointVersion"] if "rollback" in r["actions"] else "",
                rollbackCheckedAt=r.get("rollbackCheckedAt", 0),
                backupVersion=r.get("latest", {}).get("version") or r.get("pointVersion", ""),
                backupAt=stamp,
                verifiedAt=r.get("latest", {}).get("verifiedAt", 0),
                reused=r.get("latest", {}).get("reused"),
                dailyStatus=r.get("daily", {}).get("status", ""),
                dailyReason=r.get("daily", {}).get("reason", ""),
                updatePause=r.get("daily", {}).get("updatePause"),
                outcome=r.get("daily", {}).get("outcome", {}),
                backupStale=r.get("daily", {}).get("backupStale", False),
                **({"restoreOptions": r["restoreOptions"]} if "restoreOptions" in r else {}),
            )
            for r, stamp in zip(items, latest)
        ],
    )
    if history:
        row["restoreOptions"] = restore_options.common(items) if complete else []
    daily = policy(items, hidden, pools)
    if daily:
        row["daily"] = daily
        for flag in ("automatic", "snapshots", "timeGuard"):
            row[flag] = complete and all(r.get(flag) is True for r in items)
    return row


def summarize(rows, pools):
    return [item for name in ("cpa", "keeper", "billing") if (item := component(name, rows, pools))]


def plan(cfg, pools, request, targets=None):
    targets = m.targets(cfg, pools) if targets is None else targets
    data = component(request["component"], [row for row, _, _ in targets.values()], pools)
    m.ensure(
        data and request["scope"] == "all" and data["expected"] == request["expected"],
        "changed",
    )
    return restore_options.select(data, request), targets


def execute(cfg, job):
    from . import pool_registry

    m.ensure(m.allowed(job["actor"]), "forbidden")
    pools = [p["slug"] for p in pool_registry.active_pools()]
    data, targets = plan(cfg, pools, job)
    name, action = job["component"], job["action"]
    goal = {
        "upgrade": data["candidate"],
        "rollback": data["pointVersion"],
        "verify": data["pointVersion"],
    }.get(action)
    job.update(completed=[], skipped=[], total=len(pools))
    original = {s: targets[name, s][0]["expected"] for s in pools}
    versions = {s: targets[name, s][0]["current"] for s in pools}
    for index, slug in enumerate(pools):
        job["atPool"] = slug
        m.ensure(m.allowed(job["actor"]), "forbidden")
        m.ensure([p["slug"] for p in pool_registry.active_pools()] == pools, "changed")
        for pending in pools[index:]:
            m.ensure(
                targets.get((name, pending), ({},))[0].get("expected") == original[pending],
                "changed",
            )
        before = targets[name, slug][0]
        if goal and before["current"] == goal:
            m.ensure(before["healthy"], "unhealthy")
            job["skipped"].append(slug)
            continue
        child = dict(
            job,
            scope=slug,
            id=sha256(m.encode([job["id"], slug])).hexdigest()[:32],
            expected=original[slug],
        )
        if action == "upgrade":
            job["switching"] = True
        m.record(cfg, job, "running")
        _, targets = m.execute_one(cfg, child, pools, targets)
        job.pop("switching", None)
        job["completed"].append(slug)
        job.pop("atPool", None)
        m.record(cfg, job, "running")
    job.pop("atPool", None)
    if goal:
        for slug in pools:
            row = targets.get((name, slug), ({},))[0]
            expected = versions[slug] if action == "verify" else goal
            m.ensure(row.get("current") == expected and row.get("healthy"), "changed")
            if action == "verify" and slug not in job["skipped"]:
                point = restore_options.option(row, goal)
                m.ensure(
                    point
                    and point["compatibility"] == "passed"
                    and point["checkedAt"] >= job["created"],
                    "review",
                )
