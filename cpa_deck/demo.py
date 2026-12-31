"""Static read-only examples for the UI. This module never loads an operator configuration."""

from types import SimpleNamespace
import time
from . import __version__
from .config import Pool
from .http import router, public_page, admin_read, answer, one
from .ledger import known
from .metrics import management_usage, publication, quotas
from .publication import LEGACY, project_stack
from .plans import PLANS
from .service import StatusRead
from .state import Problem, version

NAMES = ("Atlas", "Birch", "Coral", "Dune", "Ember", "Fern", "Glacier", "Harbor")
MODELS = ("Example Lite", "Example Pro", "Example Vision")


def fixtures(pool, n, now):
    people = {}
    stats = {}
    models = {m: {} for m in MODELS}
    for i, name in enumerate(NAMES[: 8 - n * 2]):
        name += ("", " Blue", " Peak")[n]
        kid = version([pool.id, name])[:18]
        people[kid] = dict(
            memberId="member-" + version([pool.id, name])[:32],
            alias=name,
            fullname="示例成员 " + str(i + 1).zfill(2),
            version=1,
            canEditMember=False,
        )
        stats[kid] = {}
        for m in MODELS:
            models[m][kid] = {}
        for hours in (24, 72):
            total = 0
            cost = 0
            for j, m in enumerate(MODELS):
                requests = int(
                    (2439 - i * 310) * (1 if hours == 24 else 2.8) * (3 - j) / (6 + n * 2)
                )
                amount = round(requests * (j + 1) * 0.012, 4)
                total += requests
                cost += amount
                for row, num, usd in (
                    (models[m][kid], requests, amount),
                    (stats[kid], total, cost),
                ):
                    row[f"requests_{hours}h"] = num
                    row[f"failures_{hours}h"] = 0
                    row[f"total_tokens_{hours}h"] = num * 1743
                    row[f"money_{hours}h"] = known(usd)
    cache, accounts = [], []
    for i in range(12):
        plan = "plus" if i < 8 else "pro-200"
        windows = [dict(windowSeconds=604800, usedPercent=(i * 8 + 5 + n * 9) % 100)]
        if plan == "plus":
            windows.append(dict(windowSeconds=18000, usedPercent=100 if i == 7 else i * 7 + n * 5))
        for window in windows:
            window.update(
                remainingPct=100 - window["usedPercent"],
                allowed=window["usedPercent"] < 100,
                label="5 小时" if window["windowSeconds"] == 18000 else "7 天",
                resetAt=now + window["windowSeconds"] // 2 + i * 60,
            )
        accounts.append(
            dict(
                label=f"{pool.id.title()} {i + 1:02d}",
                plan=plan,
                planLabel=PLANS[plan],
                cached=True,
                refreshedAt=now - i * 21,
                capacityStatus="limited" if i == 7 else "ready",
                primary=windows[1] if plan == "plus" else None,
                secondary=windows[0],
            )
        )
        cache.append(
            dict(
                auth_index=str(i),
                refreshed_at=now - i * 21,
                quota=dict(subscription=dict(plan=plan), quota=windows),
            )
        )
    quota = quotas({str(i) for i in range(12)}, cache, now)
    data = dict(
        available=True,
        stats=stats,
        modelStats=models,
        coverage={"fullWindow24h": True, "fullWindow72h": True},
    )
    usage = management_usage(data, people)
    stack = dict(
        name=pool.name,
        publicSlug=pool.id,
        id=pool.number,
        ok=True,
        statusText="管理接口在线",
        apiKeyCount=len(people),
        quotaSummary=dict(quota, accounts=accounts),
        keyUsage=usage,
        httpHealth=dict(available=True, sampleSize=100, clientErrors=n, serverErrors=0),
        serviceHistory=dict(
            available=True,
            coverage="current",
            start=now - 86000,
            through=now - 50,
            lastSample=now - 90,
            cases=[
                dict(
                    status="recovered",
                    start=now - 4820,
                    end=now - 4760,
                    recoveredAt=now - 4700,
                    requests=8,
                    failures=6,
                    codes={"200": 1, "429": 1, "503": 6},
                    waitAt=now - 4822,
                    retrySeconds=90,
                )
            ]
            if n == 0
            else [],
        ),
        recentHealth=dict(
            available=True,
            errorEvents=n,
            windowMinutes=15,
            categories=[dict(label="超时", count=n)],
        ),
        billingRefresh=dict(
            ok=True,
            catalogOk=True,
            refreshedAt=now - 1500,
            sampledAt=now - 1498,
            checkedAt=now - 1498,
            attempt="passed",
            source="scheduled",
            covered=3,
            available=5 if n == 0 else 3,
            pending=["Example Render", "Example Studio"] if n == 0 else [],
            protected=True,
        ),
        checks=[
            dict(label=name, ok=True, detail="演示") for name in ("CPA v8", "Billing", "Keeper")
        ],
    )
    public = publication(pool, data, quota, now, people)
    stack["poolStatus"] = public["stacks"][0]["poolStatus"] = "online"
    public["stacks"][0] = project_stack(public["stacks"][0], LEGACY, True, 1)
    rows = [
        {**people[row["keyId"]], **row, "id": row["keyId"], "maskedKey": "•••• " + row["keyId"][:6]}
        for row in usage["items"]
    ]
    limits = [
        dict(
            keyId=r["id"],
            label=r["alias"],
            maskedKey=r["maskedKey"],
            state="active",
            policy=dict(enabled=True, amount="100.00", period="daily"),
            concurrencyLimit=4,
            usage=dict(used="26.00", remaining="74.00"),
        )
        for r in rows
    ]
    return (
        stack,
        {**public, "demo": True},
        dict(pool=pool.number, keys=rows, members=list(people.values())),
        limits,
    )


class Examples:
    def public_enabled(self, pool):
        return True

    def __init__(self, port):
        self.host = f"127.0.0.1:{port}"
        self.pools = [
            Pool(
                slug,
                name,
                8001 + i,
                "",
                public_slug=slug,
                public_name=name,
                public_models=MODELS,
                public_quota=True,
                public_ranking=True,
            )
            for i, (slug, name) in enumerate(
                (("demo", "云杉"), ("ocean", "潮汐"), ("ridge", "山岚"))
            )
        ]
        self.config = SimpleNamespace(pools={p.id: p for p in self.pools})
        self.state = SimpleNamespace(enabled=lambda p: True)

    def public(self, slug, *, encode=None):
        for i, p in enumerate(self.pools):
            if slug == p.id:
                data = fixtures(p, i, int(time.time()))[1]
                return encode(data) if encode else data
        raise Problem("missing", 404)

    def maintenance(self):
        """Examples only. Never call a host adapter, release channel or updater socket."""
        now = int(time.time())
        from .managed.settings import DEFAULT_MAINTENANCE_TIMES
        from .update_setup import DEFAULT_TIME

        from .maintenance_window import reserve

        times = {**DEFAULT_MAINTENANCE_TIMES, "prices": "04:50:00", "deck": DEFAULT_TIME + ":00"}
        pools = [p.id for p in self.pools]
        items = []
        tomorrow = now // 86400 * 86400
        next_at = {}
        for index, (name, number) in enumerate(
            (("deck", __version__), ("cpa", "8.0.0"), ("keeper", "2.0.0"), ("billing", "1.0.0"))
        ):
            clock = times[name]
            hours, mins, _ = map(int, clock.split(":"))
            when = tomorrow + hours * 3600 + mins * 60
            next_at[name] = when if when > now else when + 86400
            last = next_at[name] - 86400
            row = dict(
                component=name,
                current=number,
                scope="all",
                actions=["check"],
                healthy=True,
                daily=dict(at=clock, timezone="Etc/UTC", status="unchanged", updated=last),
            )
            if name == "deck":
                row.update(checked=last)
                row["actions"] += ["schedule", "enable_daily", "disable_daily"]
                row["daily"]["checkOnly"] = True
            else:
                row.update(automatic=True, snapshots=True, backupAt=last, pointVersion="")
                row["actions"].append("backup")
                row["daily"].update(updates=name != "billing", backups=True, status="backed_up")
                if name == "billing":
                    row.update(candidate="1.1.0")
                    row["actions"].append("upgrade")
                if name == "cpa":
                    row["latest"] = dict(
                        version=number, created=last, verifiedAt=last, reused=False
                    )
                else:
                    row["members"] = [
                        dict(
                            scope=s,
                            current=number,
                            healthy=True,
                            backupAt=last,
                            backupVersion=number,
                            verifiedAt=last,
                            reused=False,
                        )
                        for s in pools
                    ]
            items.append(row)
        price_at = tomorrow + 4 * 3600 + 50 * 60
        next_at["prices"] = price_at if price_at > now else price_at + 86400
        valid_at = next_at["prices"] - 86400
        items.append(
            dict(
                component="prices",
                scope="all",
                actions=["refresh", "disable_prices"],
                automatic=True,
                bound=True,
                at=times["prices"],
                timezone="Etc/UTC",
                nextAt=next_at["prices"],
                last=dict(status="succeeded", updated=valid_at),
                pools=[
                    dict(
                        scope=s,
                        ok=True,
                        checkedAt=valid_at,
                        refreshedAt=valid_at,
                        covered=17 if i == 0 else 18,
                        available=18,
                        pending=int(i == 0),
                    )
                    for i, s in enumerate(pools)
                ],
            )
        )
        schedule = dict(
            timezone="Etc/UTC",
            deckActive=True,
            window="",
            reserve={k: reserve(None, k, len(pools)) for k in times},
            times=times,
            nextAt=next_at,
            suggested={k: v[:5] for k, v in times.items()},
        )
        return dict(demo=True, pools=pools, items=items, schedule=schedule)

    def authorized(self, actor):
        return True, self.pools

    def start_status(self, actor, slug, params, *, encode=None):
        def finish():
            data = self.read(actor, slug, "status", params)
            return encode(data) if encode else data

        return StatusRead([], finish)

    def read(self, actor, slug, route, params):
        if slug is not None and route in ("access", "admins", "pools"):
            raise Problem("missing", 404)
        now = int(time.time())
        pools = [
            dict(
                id=p.number,
                slug=p.id,
                role="admin",
                name=p.name,
                enabled=True,
                links={"Public": "/" + p.id + "/"},
                writable=False,
                limits=False,
            )
            for p in self.pools
        ]
        if route == "access":
            return dict(
                role="full-admin",
                sessionActor="example",
                canManagePools=True,
                accessMode="https",
                pools=pools,
                capabilities={"standalone": True, "demo": True, "version": __version__},
            )
        if route == "admins":
            return dict(
                pools=pools,
                accounts=[
                    dict(
                        email="owner@example.com",
                        fullname="示例管理员",
                        owner=True,
                        enabled=True,
                        pools=[],
                    ),
                    dict(
                        email="editor@example.com",
                        fullname="示例维护员",
                        enabled=True,
                        pools=["8001"],
                    ),
                ],
            )
        if route == "pools":
            return dict(pools=pools)
        chosen = [(i, p) for i, p in enumerate(self.pools) if not slug or slug == p.id]
        if not chosen:
            raise Problem("missing", 404)
        events = [
            dict(
                pool=p.number,
                title="额度缓存已读取",
                createdAt=now - 120,
                status="succeeded",
                detail="演示记录",
            )
            for _, p in chosen
        ]
        ops = dict(ok=True, jobs=[], events=events, updatedAt=now)
        if route == "operations":
            return ops
        if route == "status":
            return dict(
                generatedAt=now,
                operations=ops,
                role="pool-admin" if slug else "full-admin",
                scope=dict(pool=chosen[0][1].number, name=chosen[0][1].name) if slug else {},
                cliproxyStacks=[fixtures(p, i, now)[0] for i, p in chosen],
            )
        for i, p in chosen:
            if params.get("pool") == p.number:
                stack, _, directory, limits = fixtures(p, i, now)
                if route == "keys":
                    return directory
                if route == "keys/limits":
                    return dict(pool=p.number, keys=limits, pluginHealth={"available": True})
                if route == "latency" and params.get("hours") in ("24", "72"):
                    hours = int(params["hours"])
                    usage = stack["keyUsage"]

                    def sample(row, n, groups=1):
                        count = row[f"usage{hours}h"]["requests"]
                        return dict(
                            requests=count,
                            streams=count - groups,
                            failed=0,
                            nonStream=groups,
                            unknown=0,
                            zero=groups,
                            first=dict(n=count - 2 * groups, p50=340 + n * 46, p95=985 + n * 101),
                            duration=dict(n=count - groups, p50=1940 + n * 240, p95=5312 + n * 364),
                        )

                    rows = [
                        dict(model=row["model"], **sample(row, j))
                        for j, row in enumerate(usage["modelUsage"])
                    ]
                    total = sample(usage, 1, len(rows))
                    return dict(
                        ok=True,
                        pool=p.number,
                        latency=dict(
                            available=True,
                            hours=hours,
                            start=now - hours * 3600,
                            end=now,
                            total=total,
                            models=rows,
                            limited=False,
                        ),
                    )
        raise Problem("missing", 404)


def demo(port):
    examples = Examples(port)

    async def handle(req, path):
        if one(req, "host") != examples.host:
            raise Problem("host", 421)
        if req.method != "GET":
            raise Problem("demo", 405)
        if (
            path.startswith("/ops-public-api/")
            or path in ("/styles.css", "/app.js")
            or (
                not path.startswith(("/ops", "/admin/", "/pools/"))
                and path not in ("/", "/admin", "/pools")
            )
        ):
            return public_page(path, examples)
        if path == "/ops-api/maintenance":
            return answer(examples.maintenance())
        return admin_read(path, examples, "example", dict(req.query_params))

    return router(handle)
