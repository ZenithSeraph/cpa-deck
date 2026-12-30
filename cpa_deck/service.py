"""Business API for the shared portal. Slugs bind requests, not caller-supplied URLs."""

from collections.abc import Callable
from contextlib import nullcontext
from concurrent.futures import Future, ThreadPoolExecutor
import secrets
import sqlite3
import threading
import time
from typing import NamedTuple
from . import __version__, updates, banked, timing, permissions, issuance
from .config import check, email, label, strict
from .metrics import collect, Keeper
from .cpa_api import plan_members
from .native import Native, budget, key_id, limit_version, reading, scope
from .managed import codex_login
from .pool_display import PoolDisplay, WeeklyVisibility
from .reset_notice import ResetNotices
from .state import KEY_RESULTS, State, Problem, expect, member_revision, request_id, version

PERIODS = issuance.PERIODS


def usage_amount(value):
    """Keep the existing four places without rounding away smaller balances."""
    if value is None:
        return None
    return format(value, "f" if value.as_tuple().exponent < -4 else ".4f")


def policy_row(pool, key, records, plans, directory_version, *, bindings=None):
    data = dict(
        keyId=key_id(key),
        state="unavailable",
        version=None,
        policy={},
        usage={},
        concurrencyLimit=None,
        maskedKey="•••• " + key_id(key)[:6],
    )
    try:
        with reading("billing-unavailable"):
            value = budget(pool, key, records, plans, bindings=bindings)
    except Problem:
        # The roster is intact. Keep only the affected key uneditable.
        return data
    if value is None:
        # Missing from a valid roster is different from a failed plugin read.
        # This profile cannot enroll a key by saving a budget.
        row = records.get(scope(key))
        if row is None or (
            row.get("in_config") is False and not row.get("deleted_at") and not row.get("plan_id")
        ):
            data["state"] = "syncing"
    else:
        amount, used = value["amount"], value["used"]
        state = (
            "unlimited"
            if amount is None
            else ("unavailable" if used is None else "exhausted" if used >= amount else "active")
        )
        data.update(
            state=state if value["managed"] else "unmanaged",
            version=limit_version(directory_version, value["version"]),
            concurrencyLimit=value["concurrency"],
            policy=dict(
                enabled=amount is not None,
                amount=f"{amount:.2f}" if amount is not None else None,
                period=next((p for p, v in PERIODS.items() if v == value["period"]), None),
            ),
            usage=dict(
                used=usage_amount(used),
                remaining=usage_amount(value.get("remaining")),
                periodStart=value.get("start"),
                periodEnd=value.get("end"),
            ),
        )
    return data


class StatusRead(NamedTuple):
    """Only the pool jobs can be shared. The final projection belongs to one reader."""

    jobs: list[Future]
    finish: Callable[[], object]


class Service:
    def __init__(self, config):
        self.config = config
        self.state = State(config)
        self.state.validate()
        self.reset_notices = ResetNotices(self.state.db) if config.tibosay else None
        self.weekly_visibility = WeeklyVisibility(self.state.db)
        self.native = {p.id: Native(p) for p in config.pools.values()}
        self.keeper = {p.id: Keeper(p) for p in config.pools.values()}
        self.locks = {p: threading.Lock() for p in config.pools}
        self.cache = {}
        self.published = {}
        self.queued = {}
        self.queue_lock = threading.Lock()
        self.mutation = threading.Lock()
        self.logins = codex_login.Logins()
        self.workers = ThreadPoolExecutor(max_workers=6)
        self.stop = threading.Event()
        self.salt = secrets.token_hex(16)
        self.directory_generation = self.salt
        self.protection = {}
        self.guard_configs = {}

    def enable_protection(self):
        # Serving opt-in pools can add tables. Commands such as probe stay read-only.
        pools = [pool for pool in self.config.pools.values() if pool.quota_guard]
        if not pools and not any(p.banked_reset or p.upstream for p in self.config.pools.values()):
            return
        with self.state.db() as db:
            if pools:
                from .protection import Protection, guard

                db.executescript(guard.GUARD_SCHEMA)
            elif not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='codex_quota_pauses'"
            ).fetchone():
                return
            pending = {row[0] for row in db.execute("SELECT DISTINCT pool FROM codex_quota_pauses")}
        if pools:
            self.guard_slots = threading.BoundedSemaphore(2)
            self.protection = {p.id: Protection(self, p) for p in pools}
        # Withdrawing the site option stops scheduling, but never turns a
        # protected account into one that an ordinary editor can re-enable.
        for p in self.config.pools.values():
            if p.id in self.protection or f"{p.id}@{p.number}" in pending:
                self.guard_configs[p.id] = dict(
                    id=p.number, slug=p.id, port=p.port, guardState=self.state
                )

    def shutdown(self):
        self.stop.set()
        self.workers.shutdown(wait=True, cancel_futures=True)
        with self.queue_lock:
            self.queued.clear()

    def scheduler(self):
        while not self.stop.is_set():
            for p in self.config.pools.values():
                self.queue_public(p)
                if p.id in self.protection:
                    self.protection[p.id].start()
            self.stop.wait(25)

    def queue_public(self, pool):
        if not pool.public_slug or self.stop.is_set():
            return
        try:
            self._snapshot_job(pool)
        except RuntimeError:  # shutdown raced with submission
            if not self.stop.is_set():
                raise

    def _snapshot_job(self, pool, force=False):
        """Share collection, never a caller's permissions, events or reset balances."""
        with self.queue_lock:
            if pool.id in self.queued:
                return self.queued[pool.id]
            # Only a cache miss enters the executor. A concurrent forced read
            # can join actual collection, never an ordinary 20-second hit.
            entry = self.cache.get(pool.id)
            if entry and time.monotonic() - entry[0] < (3 if force else 20):
                job = Future()
                job.set_result(entry[1])
                return job
            job = self.workers.submit(self._refresh, pool)
            self.queued[pool.id] = job
            return job

    def _refresh(self, pool):
        with self.locks[pool.id]:
            try:
                try:
                    enabled = not self.stop.is_set() and self.state.enabled(pool)
                except (sqlite3.Error, OSError):
                    enabled = False
                if not enabled or self.stop.is_set():
                    return None
                return self._snapshot(pool)
            finally:
                # Retire this job before a mutation can invalidate its result.
                with self.queue_lock:
                    self.queued.pop(pool.id, None)

    def invalidate(self, pool, *, admin_only=False, refresh=True):
        with self.locks[pool.id]:
            self.cache.pop(pool.id, None)
            if not admin_only:
                self.published.pop(pool.id, None)
        if refresh and not admin_only:
            self.queue_public(pool)

    def snapshot(self, pool, force=False):
        return self._snapshot_job(pool, force).result() or self._unavailable(pool)

    @staticmethod
    def _unavailable(pool):
        return dict(
            id=pool.number,
            name=pool.name,
            publicSlug=pool.id,
            unavailable=True,
            ok=False,
            statusText="数据不可用",
        )

    def _snapshot(self, pool):
        try:
            stack, public = collect(self.state, self.native[pool.id], self.keeper[pool.id])
        except Exception:
            stack, public = self._unavailable(pool), None
        stamp = time.monotonic()
        self.cache[pool.id] = (stamp, stack, secrets.token_hex(12))
        if public:
            self.published[pool.id] = (stamp, public)
        else:
            self.published.pop(pool.id, None)
        return stack

    def reset_client(self, p):
        def call(path, method, data):
            return self.native[p.id].call(path, method, data)[0]

        if p.id in self.guard_configs:
            from .managed import codex_quota_guard as guard

            return banked.Resets(
                self.guard_configs[p.id],
                call,
                self.state.db,
                self.mutation,
                guard.verified_pauses,
                lambda: guard.pool_lock(p.number),
            )
        return banked.Resets({"slug": p.id, "id": p.number}, call, self.state.db, self.mutation)

    def deck_action(self, actor, slug, route, body, verify_actor):
        """Share the typed Deck controls without exposing a native proxy."""
        from .managed import deck_upstream as actions

        pool = self.config.pools.get(slug)
        if not pool or route not in ("keys/reveal", "upstream"):
            raise Problem("missing", 404)
        check(type(body) is dict and body.get("pool") == pool.number)
        cfg = self.guard_configs.get(slug) or dict(id=pool.number, slug=slug, port=pool.port)
        generation = self.directory_generation
        owner, active, rights = self.state.access(actor)

        def allowed():
            try:
                return (
                    slug in active
                    and verify_actor() == actor
                    and self.state.access(actor) == (owner, active, rights)
                    and generation == self.directory_generation
                )
            except Exception:
                return False

        access = None
        try:
            actions.check(allowed(), 403, "denied")
            client = self.native[slug]
            if route == "keys/reveal":
                actions.check(pool.keys_write and "keyView" in rights, 403, "denied")
                actions.check(body.keys() == {"pool", "keyId", "memberId", "memberVersion"})
                with self.mutation:
                    actions.check(allowed(), 403, "denied")
                    keys, _ = client.keys()
                    directory, pending = self.state.directory_snapshot(
                        slug, keys, include_edits=False
                    )
                    actions.check(not pending, 409, "pending")
                    matches = [key for key in keys if key_id(key) == body["keyId"]]
                    actions.check(len(matches) == 1, 409, "changed")
                    member = directory[body["keyId"]]
                    actions.check(
                        member["memberId"] == body["memberId"]
                        and type(body["memberVersion"]) is int
                        and member["version"] == body["memberVersion"],
                        409,
                        "changed",
                    )
                    result = {"secret": matches[0]}
            else:
                actions.check(pool.upstream, 403, "denied")
                action = actions.validate(body, cfg, rights)
                with actions.command_lock(action, self.mutation, client):
                    actions.check(allowed(), 403, "denied")
                    actions.check(not self.state.pending(slug), 409, "pending")
                    access = actions.Access(
                        cfg,
                        version([generation, actor]),
                        rights,
                        pool.secret,
                        allowed,
                        pool.billing,
                        owner=owner,
                        client=client,
                    )
                    result = actions.perform(access, body)
            actions.check(allowed(), 403, "denied")
        except actions.Refused as exc:
            return dict(ok=False, result=dict(reason=exc.reason)), exc.code
        except Exception:
            reason = "unconfirmed" if access and access.dispatched else "unavailable"
            return dict(ok=False, result=dict(reason=reason)), 502
        finally:
            if access and access.dispatched and action in actions.WRITES:
                self.invalidate(pool)
        return dict(ok=True, result=result), 200

    def connect_codex(self, actor, slug, body, verify_actor):
        pool = self.config.pools.get(slug)
        if not pool or not pool.codex_login:
            raise Problem("missing", 404)

        generation = self.directory_generation

        def allowed():
            try:
                return (
                    verify_actor() == actor
                    and pool in self.authorized(actor, "oauth")[1]
                    and self.directory_generation == generation
                )
            except Exception:
                return False

        def call(path, method, data):
            return self.native[slug].call(path, method, data)[0]

        try:
            # Never hold the site mutation lock while CPA obtains a device code.
            starting = isinstance(body, dict) and body.get("phase") == "start"
            with nullcontext() if starting else self.mutation:
                reply = self.logins.perform(
                    {"id": pool.number, "slug": slug, "port": pool.port},
                    version([self.salt, actor]),
                    body,
                    allowed,
                    call,
                    managed=pool.upstream,
                )
                if reply["loginStatus"] in ("connected", "review"):
                    self.invalidate(pool)
        except codex_login.Refused as exc:
            return exc.response()
        except Exception:
            reason = (
                "unknown"
                if isinstance(body, dict) and body.get("phase") == "callback"
                else "unavailable"
            )
            return dict(ok=False, loginStatus=reason), 503
        if not allowed():
            raise Problem("forbidden", 403)
        return dict(ok=True, **reply), 200

    def configure_protection(self, actor, slug, body, verify_actor):
        if slug not in self.protection:
            raise Problem("missing", 404)
        return self.protection[slug].configure(actor, body, verify_actor)

    @staticmethod
    def _offers_weekly(pool):
        return bool(pool and pool.public_slug and pool.public_quota)

    def configure_notice(self, actor, slug, body, verify_actor):
        return self._configure_display(self.reset_notices, actor, slug, body, verify_actor)

    def configure_weekly(self, actor, slug, body, verify_actor):
        if not self._offers_weekly(self.config.pools.get(slug)):
            raise Problem("missing", 404)
        return self._configure_display(self.weekly_visibility, actor, slug, body, verify_actor)

    def _configure_display(self, setting, actor, slug, body, verify_actor):
        pool = self.config.pools.get(slug)
        if not setting or not pool:
            raise Problem("missing", 404)
        generation = self.directory_generation
        grant = self.state.access(actor)

        def allowed():
            try:
                return (
                    slug in grant[1]
                    and generation == self.directory_generation
                    and verify_actor() == actor
                    and self.state.access(actor) == grant
                )
            except Exception:
                return False

        binding = (self._access_revision(actor, *grant), generation)
        with self.mutation:
            code = setting.save(self._notice_key(pool), pool.number, body, binding, allowed)
        if not allowed():
            raise Problem("forbidden", 403)
        return {"ok": code == 200}, code

    def refresh_quota(self, actor, slug, body, verify_actor):
        pool = self.config.pools.get(slug)
        if not pool or not pool.keeper_refresh or not pool.keeper_db:
            raise Problem("missing", 404)
        strict(body, {"pool"}, {"pool"})
        check(body["pool"] == pool.number)
        generation = self.directory_generation

        def allowed():
            try:
                return (
                    verify_actor() == actor
                    and pool in self.authorized(actor, "refresh")[1]
                    and generation == self.directory_generation
                )
            except Exception:
                return False

        if not allowed():
            raise Problem("forbidden", 403)
        lock = self.locks[slug]
        if not lock.acquire(blocking=False):
            return dict(ok=False, refreshStatus="busy"), 409
        try:
            if slug in self.protection:
                task = self.protection[slug].start(allowed)
                if task is None:
                    return dict(ok=False, refreshStatus="busy"), 409
                try:
                    receipt = task.result(timeout=12)
                except TimeoutError:
                    receipt = {}
            else:
                receipt = self.keeper[slug].enqueue(allowed)
        finally:
            lock.release()
        if not allowed():
            raise Problem("forbidden", 403)
        if receipt.get("cacheChecked") is False:
            return dict(ok=False, refreshStatus="empty"), 409
        confirmed = receipt.get("acknowledged", 0)
        if not confirmed:
            return dict(ok=False, refreshStatus="unknown"), 502
        status = "queued" if confirmed == receipt["requested"] else "partial"
        return dict(ok=True, refreshStatus=status), 202

    def redeem(self, actor, slug, body, verify_actor):
        p = self.config.pools.get(slug)
        if p is None or not p.banked_reset:
            raise Problem("missing", 404)

        def allowed():
            try:
                return verify_actor() == actor and p in self.authorized(actor, "reset")[1]
            except Exception:
                return False

        if not allowed():
            raise Problem("forbidden", 403)
        try:
            result = self.reset_client(p).redeem(body, version([self.salt, actor]), allowed)
        except banked.Refused as exc:
            code = {"forbidden": 403, "invalid": 400, "unavailable": 503}.get(str(exc), 409)
            return {"resetStatus": str(exc)}, code
        except Exception:
            return {
                "resetStatus": "unknown" if body.get("phase") == "apply" else "unavailable"
            }, 503
        if not allowed():
            raise Problem("forbidden", 403)
        return result, 200

    @staticmethod
    def _notice_key(pool):
        return version([pool.id, pool.number])[:24]

    def _status_encoder(self, encode, generation, public_pool=None):
        if not encode:
            return None

        def checked(data):
            response = encode(data)
            if generation != self.directory_generation:
                if public_pool is None:
                    raise Problem("changed")
                # A different pool or grant can change during a public status read.
                if not self.state.enabled(public_pool):
                    raise Problem("missing", 404)
            return response

        return checked

    def _display(self, pool):
        weekly = self.weekly_visibility if self._offers_weekly(pool) else None
        return PoolDisplay(self._notice_key(pool), self.reset_notices, weekly)

    def public(self, slug, *, encode=None):
        for pool in self.config.pools.values():
            if pool.public_slug != slug:
                continue
            generation = self.directory_generation
            if self.state.enabled(pool):
                cached = self.published.get(pool.id)
                if not cached or time.monotonic() - cached[0] > 120:
                    raise Problem("not-ready", 503)
                data = dict(cached[1], displayTimeZone=updates.display_zone(self.config))
                output = self._status_encoder(encode, generation, pool)
                return self._display(pool).response(data, output)
        raise Problem("missing", 404)

    def authorized(self, actor, permission=None):
        owner, allowed = (
            self.state.role(actor, permission) if permission else self.state.role(actor)
        )
        return owner, [p for p in self.config.pools.values() if p.id in allowed]

    def links(self, p):
        links = dict(p.links)
        if p.public_slug:
            links["Public"] = f"https://{self.config.public_host}/{p.public_slug}/"
        return links

    def _access_revision(self, actor, owner, active, rights):
        return version([self.salt, actor, owner, sorted(active), rights])[:24]

    def identity(self, actor, owner, allowed, rights=None):
        grants = (
            list(permissions.ALL if owner else permissions.STANDALONE) if rights is None else rights
        )
        options = {}
        if "limits" in grants and any(p.billing_write for p in allowed):
            options["batchLimits"] = True
        if self.reset_notices:
            options["tibosay"] = True
        weekly = [p.id for p in allowed if self._offers_weekly(p)]
        if weekly:
            options["weeklyPools"] = weekly
        if any(p.upstream for p in allowed):
            from .managed import deck_providers

            if "fast" in grants:
                options["fastControl"] = True
            if "oauth" in grants and any(p.upstream and p.codex_login for p in allowed):
                options["loginProviders"] = codex_login.PROVIDERS
            if set(grants).intersection((*permissions.PROVIDER, "models", "test", "testSaved")):
                options["providerForms"] = deck_providers.catalogue()
        return dict(
            role="full-admin" if owner else "pool-admin",
            displayTimeZone=updates.display_zone(self.config),
            permissions=grants,
            accessRevision=self._access_revision(actor, owner, (p.id for p in allowed), grants),
            accessMode="https",
            sessionActor=version([self.salt, actor]),
            canManagePools=owner,
            capabilities={
                "standalone": True,
                "accountSecurity": True,
                "version": __version__,
                "deckUpdates": bool(owner and updates.bound()),
                **options,
            },
            pools=[
                dict(
                    slug=p.id,
                    id=p.number,
                    name=p.name,
                    role="admin",
                    links={
                        name: url
                        for name, url in self.links(p).items()
                        if owner or name == "Public"
                    },
                    writable=p.keys_write,
                    publicAliases=p.public_aliases,
                    bankedReset=p.banked_reset,
                    codexLogin=p.codex_login,
                    upstream=p.upstream,
                    billing=p.billing,
                    ledger=bool(p.ledger),
                    keeper=bool(p.keeper_db),
                    keeperRefresh=p.keeper_refresh and "refresh" in grants,
                    quotaGuard=p.id in self.protection and "guard" in grants,
                    limits=p.billing_write,
                )
                for p in allowed
            ],
        )

    def events(self, pools, owner, actor):
        events = []
        names = {
            "create": "新建 Key",
            "rotate": "轮换 Key",
            "revoke": "撤销 Key",
            "budget": "更新预算",
            "concurrency": "更新并发",
            "rename": "更新成员资料",
            "quota_guard": "账号自动启停",
        }
        numbers = {p.id: p.number for p in pools}
        history = self.state.recent_by_pool(numbers, owner, actor)
        for slug, number in numbers.items():
            for row in history.pop(slug):
                # The owner needs the request ID for local reconciliation.
                # Other pool admins may see activity but only their own IDs.
                request = row["request"] if owner or row["own"] else None
                events.append(
                    dict(
                        pool=number,
                        kind=row["action"],
                        createdAt=row["at"],
                        title=names.get(row["action"], row["action"]),
                        detail=" · ".join(filter(None, [row.get("actor"), row["target"], request])),
                        status=KEY_RESULTS.get(row["status"], "failed"),
                    )
                )
                if row["own"] and row["action"] in (
                    "create",
                    "rotate",
                    "revoke",
                    "budget",
                    "concurrency",
                ):
                    events[-1]["receipt"] = row["request"]
        return dict(
            ok=True,
            events=sorted(events, key=lambda e: -e["createdAt"]),
            jobs=[],
            updatedAt=int(time.time()),
        )

    def _snapshot_id(
        self, actor, owner, slug, pools, stacks, *, live_resets=True, live_guard=False
    ):
        """Bind a short poll to the exact in-memory generations the caller read."""
        revisions = []
        for pool, stack in zip(pools, stacks):
            entry = self.cache.get(pool.id)
            # Live reset balances are attached after collection. A racing
            # invalidation or a new collection must not certify an old reply.
            if (pool.banked_reset and live_resets) or entry is None or entry[1] is not stack:
                return None
            # The guard is a private overlay. Other grants use accessRevision
            # without forcing an unchanged shared snapshot back over the wire.
            revisions.append((pool.id, entry[2], live_guard and pool.id in self.protection))
        return version([self.salt, actor, owner, slug, revisions])[:32]

    def _read_scope(self, actor, slug):
        owner, pools = self.authorized(actor)
        if slug is not None:
            pools = [p for p in pools if p.id == slug]
            if not pools:
                raise Problem("forbidden", 403)
        elif not owner:
            raise Problem("forbidden", 403)
        return owner, pools

    def _confirm_scope(self, actor, owner, pools):
        # Pool reads can outlive a role edit or a pause. Do not keep a DB
        # transaction open while waiting for CPA, Billing or Keeper.
        still_owner, active, rights = self.state.access(actor)
        if owner != still_owner or any(pool.id not in active for pool in pools):
            raise Problem("forbidden", 403)
        return active, rights

    def start_status(self, actor, slug, params, *, encode=None):
        owner, pools = self._read_scope(actor, slug)
        selected = params.get("noticePool")
        target = None
        if selected is not None:
            target = next((p for p in pools if p.number == selected), None)
            if target is None:
                raise Problem("forbidden", 403)
        force = params.get("refresh") == "1"
        jobs = [self._snapshot_job(p, force) for p in pools]

        def finish():
            stacks = []
            live_resets = False
            for pool, job in zip(pools, jobs):
                stack = job.result()
                if stack is None:
                    stack = self._unavailable(pool)
                elif pool.banked_reset:
                    # Collection may have waited. Confirm access before a
                    # separate credential lookup, then again before returning.
                    _, rights = self._confirm_scope(actor, owner, (pool,))
                    if "reset" in rights:
                        live_resets = True
                        stack = banked.for_admin(stack, self.reset_client(pool))
                stacks.append(stack)
            result = dict(
                role="pool-admin" if slug else "full-admin",
                generatedAt=int(time.time()),
                scope=dict(pool=pools[0].number, name=pools[0].name) if slug else {},
                cliproxyStacks=stacks,
                operations=self.events(pools, owner, actor),
            )
            display = self._display(target) if target else None
            generation = self.directory_generation
            active, rights = self._confirm_scope(actor, owner, pools)
            if live_resets and "reset" not in rights:
                raise Problem("forbidden", 403)
            if params.get("compact") == "2":
                result["accessRevision"] = self._access_revision(actor, owner, active, rights)
                tag = self._snapshot_id(
                    actor,
                    owner,
                    slug,
                    pools,
                    stacks,
                    live_resets="reset" in rights,
                    live_guard="guard" in rights,
                )
                if tag:
                    result["snapshotId"] = tag
                    if not force and params.get("since") == tag:
                        del result["cliproxyStacks"]
                        result["unchanged"] = True
            if self.protection and "guard" in rights and "cliproxyStacks" in result:
                # Overlay only on the authorized response, never the shared snapshot.
                result["cliproxyStacks"] = [
                    dict(stack, quotaGuard=self.protection[p.id].policy())
                    if p.id in self.protection
                    else stack
                    for p, stack in zip(pools, stacks)
                ]
                if "guard" not in self._confirm_scope(actor, owner, pools)[1]:
                    raise Problem("forbidden", 403)
            result["displayTimeZone"] = updates.display_zone(self.config)
            output = self._status_encoder(encode, generation)
            if display:
                revision = self._access_revision(actor, owner, active, rights)
                return display.response(
                    result, output, admin=(target.number, (revision, generation))
                )
            return output(result) if output else result

        return StatusRead(jobs, finish)

    def read(self, actor, slug, route, params):
        if route == "access" and slug is None:
            owner, ids, rights = self.state.access(actor)
            return self.identity(
                actor, owner, [p for p in self.config.pools.values() if p.id in ids], rights
            )
        if route == "status":
            return self.start_status(actor, slug, params).finish()
        owner, pools = self._read_scope(actor, slug)
        if route == "operations":
            result = self.events(pools, owner, actor)
        elif route == "latency":
            pool = self.select(pools, params.get("pool"))
            pools = [pool]
            check(params.get("hours") in ("24", "72"))
            result = dict(
                ok=True,
                pool=pool.number,
                latency=timing.read(pool.ledger, int(params["hours"]), pool.id),
            )
        elif route == "keys/template":
            pool = self.select(pools, params.get("pool"))
            pools = [pool]
            self._can_read_template(pool, self.state.access(actor)[2])
            result = dict(
                pool=pool.number, **issuance.template(pool.id, self.state.templates(pool.id))
            )
        elif route in ("keys", "keys/limits"):
            pool = self.select(pools, params.get("pool"))
            pools = [pool]
            if route == "keys/limits":
                self.state.role(actor, "limits")
            generation = self.directory_generation
            result = self.directory(pool, route == "keys/limits", owner=owner)
            if owner and slug is None and route == "keys" and params.get("view") == "members":
                result["members"] = self.state.owner_choices(actor, result["members"])
        elif slug is None and owner and route in ("admins", "pools"):
            result = self.administration(actor, route)
            # The site roster includes paused pools. Only ownership is required.
            pools = ()
        else:
            raise Problem("missing", 404)
        active, rights = self._confirm_scope(actor, owner, pools)
        if route == "keys/limits" and not owner and "limits" not in rights:
            raise Problem("forbidden", 403)
        if route == "keys/template":
            self._can_read_template(pool, rights)
        if route in ("keys", "keys/limits", "keys/template"):
            result["accessRevision"] = self._access_revision(actor, owner, active, rights)
        if (
            route == "keys/limits"
            and pool.billing_write
            and generation == self.directory_generation
            and not result.get("writePending")
        ):
            result["batchVersion"] = self._limit_batch_version(pool, result["accessRevision"])
        return result

    def _limit_batch_version(self, pool, revision):
        return version([self.directory_generation, pool.id, revision])

    @staticmethod
    def _can_read_template(pool, rights):
        if not (
            pool.keys_write
            and pool.billing_write
            and ("template" in rights or {"issue", "limits"}.issubset(rights))
        ):
            raise Problem("forbidden", 403)

    @staticmethod
    def select(pools, number):
        for pool in pools:
            if pool.number == number:
                return pool
        raise Problem("forbidden", 403)

    def directory(self, p, limits=False, *, owner=False):
        client = self.native[p.id]
        keys, etag = client.keys()
        if limits and not p.billing:
            return dict(pool=p.number, keys=[], pluginHealth=dict(available=False))
        if limits:
            records, plans = client.policies()
        retained = {}
        by_key, pending = self.state.directory_snapshot(
            p.id,
            keys,
            retained=None if limits else retained,
            observe=bool(etag),
            owner=owner,
            include_edits=not limits,
        )
        revision = self.state.directory_version(p.id, etag, by_key)
        if limits:
            bindings = plan_members(records)
            return dict(
                pool=p.number,
                keys=[policy_row(p, k, records, plans, revision, bindings=bindings) for k in keys],
                configVersion=revision,
                writePending=pending,
                pluginHealth=dict(available=True),
            )
        members = {m["memberId"]: m for m in by_key.values()}
        observed = revision or member_revision(p.id, etag, by_key)
        cached = self.cache.get(p.id)
        usage = {}
        if cached and time.monotonic() - cached[0] <= 120:
            stack = cached[1]
            if stack.get("memberRevision") == observed:
                usage = stack.get("keyUsage", {})
        stats = {s["keyId"]: s for s in usage.get("items", [])}
        rows = []
        for kid, m in by_key.items():
            windows = stats.get(kid) or usage.get("idleKey", {})
            rows.append(
                dict(
                    **m,
                    id=kid,
                    label=m["alias"],
                    memberVersion=m["version"],
                    maskedKey="•••• " + kid[:6],
                    usage24h=windows.get("usage24h", {"available": False}),
                    usage72h=windows.get("usage72h", {"available": False}),
                )
            )
        return dict(
            keys=rows,
            pool=p.number,
            memberRevision=observed,
            members=[*members.values(), *retained.values()],
            templateVersion=issuance.template(p.id, self.state.templates(p.id))["templateVersion"],
            configVersion=revision,
            writePending=pending,
        )

    def pool_view(self, p, roster):
        return dict(
            id=p.number,
            name=p.name,
            slug=p.id,
            enabled=roster["enabled"][p.id],
            summary="已配置 · " + ("允许管理 Key" if p.keys_write else "Key 只读"),
            publicUrl=self.links(p).get("Public", ""),
        )

    def _owner_directory(self, actor):
        # A delayed read must not inherit a later revoke/regrant generation.
        generation = self.directory_generation
        roster = self.state.roster()
        if roster["owner"] != actor:
            raise Problem("forbidden", 403)
        # The form selects a pool by port, while the database stores its slug.
        # A configuration change can reassign a port without changing SQLite.
        pools = [self.pool_view(p, roster) for p in self.config.pools.values()]
        return roster, dict(
            pools=pools, version=version([permissions.POLICY_REVISION, generation, roster, pools])
        )

    def administration(self, actor, route):
        roster, result = self._owner_directory(actor)
        if route == "admins":
            result.update(permissions.catalogue())
            result["accounts"] = [
                dict(email=roster["owner"], owner=True, enabled=True, fullname="总管理员", pools=[])
            ]
            for addr, ids in roster["admins"].items():
                meta = roster["names"].get(addr, ["", "池管理员"])
                result["accounts"].append(
                    dict(
                        email=addr,
                        alias=meta[0],
                        fullname=meta[1],
                        enabled=True,
                        permissions=permissions.for_pool_admin(
                            roster["permissions"].get(addr, permissions.STANDALONE)
                        ),
                        profile=roster["profiles"].get(addr, "legacy"),
                        pools=[self.config.pools[pid].number for pid in ids],
                    )
                )
        return result

    def admin_write(self, actor, route, body):
        roster, directory = self._owner_directory(actor)
        expect(body["version"], directory["version"])
        # State.change rechecks the underlying roster inside its write transaction.
        cmd = dict(version=version(roster), request=secrets.token_hex(16))
        if route == "admins" and body["action"] == "Batch":
            strict(
                body,
                {"action", "version", "profile"} | permissions.BATCH_FIELDS,
                permissions.BATCH_FIELDS,
            )
            if "profile" in body:
                cmd["profile"] = body["profile"]
            cmd.update(action="batch", **{key: body[key] for key in permissions.BATCH_FIELDS})
        elif route == "admins":
            remove = body["action"] == "Remove"
            check(remove or body["action"] in ("Add", "Set"))
            strict(
                body,
                {"action", "email", "version"}
                if remove
                else {
                    "action",
                    "email",
                    "alias",
                    "fullname",
                    "version",
                    "global",
                    "pools",
                    "permissions",
                    "profile",
                },
            )
            addr = email(body["email"])
            if body["action"] == "Add" and (addr in roster["admins"] or addr == roster["owner"]):
                raise Problem("changed")
            # Older standalone clients used Set to create an assignment too.
            # A modern edit cannot revive a revoked assignment.
            if "profile" in body and body["action"] == "Set" and addr not in roster["admins"]:
                raise Problem("changed")
            previous = roster["names"].get(addr, ["", ""])
            if not remove:
                check(body["global"] is False and type(body["pools"]) is list)
                if "profile" in body or (body["action"] == "Add" and "permissions" not in body):
                    cmd["profile"] = body.get("profile", "daily")
                    if "permissions" in body:
                        cmd["permissions"] = body["permissions"]
                elif "permissions" in body:
                    cmd["permissions"] = permissions.normalize(
                        body["permissions"], permissions.STANDALONE
                    )
                if addr not in roster["admins"]:
                    check("fullname" in body and "alias" in body)
                cmd.update(
                    alias=label(body.get("alias", previous[0])),
                    fullname=label(body.get("fullname", previous[1])),
                )
            ids = (
                []
                if remove
                else [self.select(self.config.pools.values(), n).id for n in body["pools"]]
            )
            if not remove:
                retained = [
                    pid for pid in roster["admins"].get(addr, ()) if not roster["enabled"][pid]
                ]
                check(all(roster["enabled"][pid] or pid in retained for pid in ids))
                check(ids)
            cmd.update(action="grant", email=addr, pools=ids)
        else:
            strict(body, {"phase", "action", "slug", "version"})
            check(body["action"] in ("enable", "disable"))
            pid = body["slug"]
            p = self.config.pools[pid]
            enabled = body["action"] == "enable"
            check(
                roster["enabled"][pid] != enabled
                and (enabled or sum(roster["enabled"].values()) > 1)
            )
            if body["phase"] == "preview":
                self._confirm_scope(actor, True, ())
                return dict(
                    version=directory["version"],
                    pool=self.pool_view(p, roster),
                    message="仅改变 Deck 访问和公开展示，不启停 CPA。重新启用时原授权会恢复。",
                )
            check(body["phase"] == "apply")
            cmd.update(action="enable", pool=pid, enabled=enabled)
        # Serialize a pool shutdown with the final native status check and change.
        lock = nullcontext()
        if route == "pools" and p.id in self.protection:
            from .managed import codex_quota_guard as guard

            lock = guard.pool_lock(p.number)
        with lock:
            self.state.change(actor, cmd)
            # Retire open forms even if a second change restores the same values.
            self.directory_generation = cmd["request"]
            if route == "pools" and p.id in self.protection:
                self.protection[p.id].reschedule()
        self._retire_logins()
        if route == "pools":
            self.invalidate(p, refresh=enabled)
            return dict(
                job=dict(status="succeeded", action=body["action"], slug=pid, message="已保存")
            )
        return {}

    def _retire_logins(self):
        # After a committed grant change, invalidate affected sessions first.
        # Native cancellation is best effort and never delays the roster receipt.
        if not self.logins.sessions:
            return
        authorized = set()
        try:
            roster = self.state.roster()
            for address, ids in {**roster["admins"], roster["owner"]: roster["enabled"]}.items():
                # OAuth follows the current pool assignment, including old restricted rows.
                subject = version([self.salt, address])
                authorized.update((pid, subject) for pid in ids if roster["enabled"][pid])
        except (KeyError, Problem, sqlite3.Error):
            authorized.clear()
        for (slug, _, _), path in self.logins.revoke(lambda pid, uid: (pid, uid) in authorized):
            self.workers.submit(codex_login.cancel_native, self.native[slug].call, path)

    def write(self, actor, slug, route, body):
        with self.mutation:
            owner, pools = self.authorized(actor, permissions.ROUTES.get(route))
            if slug is None and not owner:
                raise Problem("forbidden", 403)
            if slug is None and owner and route in ("admins", "pools"):
                return self.admin_write(actor, route, body)
            if slug is not None:
                pools = [p for p in pools if p.id == slug]
            p = self.select(pools, body["pool"])
            client = self.native[p.id]
            cmd = dict(pool=p.id, request=request_id(body["requestId"]))
            base = {"requestId", "pool"}
            if route == "operations":
                # A POST keeps the request ID out of proxy URLs. Serialize the
                # lookup with writes and authorize inside that same lock.
                strict(body, base | {"action"}, base | {"action"})
                return dict(
                    pool=p.number,
                    requestId=body["requestId"],
                    action=body["action"],
                    **self.state.key_receipt(actor, p.id, body["action"], cmd["request"]),
                )
            if route == "keys/template":
                if not p.keys_write or not p.billing_write:
                    raise Problem("read-only", 403)
                fields = base | {"templateVersion", "template"}
                strict(body, fields, fields)
                saved = self.state.set_template(
                    actor, p.id, dict(**body, request=cmd["request"], action="template")
                )
                return dict(pool=p.number, **saved)
            if route in ("keys/create", "keys/rotate"):
                for field in ("templateVersion", "override"):
                    if field in body:
                        cmd[field] = body[field]
                if "override" in body:
                    self.state.role(actor, "limits")
            if route == "members/delete":
                fields = base | {"expectedVersion", "memberId", "inactiveSince"}
                strict(body, fields, fields)
                check(
                    type(body["expectedVersion"]) is int
                    and type(body["inactiveSince"]) is int
                    and isinstance(body["memberId"], str)
                )
                keys, tag = client.keys()
                if not tag:
                    raise Problem("changed")
                self.state.remove_member(actor, p.id, keys, {**body, **cmd})
                self.invalidate(p)
                return {}
            if route == "members/update":
                fields = base | {"alias", "fullname", "expectedVersion", "memberId"}
                # A pre-upgrade request may still retrieve a confirmed receipt.
                # State requires the original profile on every new edit.
                strict(body, fields | {"expectedProfile"}, fields)
                check(type(body["expectedVersion"]) is int and isinstance(body["memberId"], str))
                affected = self.state.update_member(
                    actor, p.id, lambda: client.keys()[0], {**body, **cmd}
                )
                for pid in affected:
                    if pid in self.config.pools:
                        changed = self.config.pools[pid]
                        self.invalidate(changed, admin_only=not changed.public_aliases)
                return {}
            else:
                if route == "keys/create":
                    strict(
                        body,
                        base
                        | {
                            "configVersion",
                            "memberMode",
                            "alias",
                            "fullname",
                            "memberId",
                            "templateVersion",
                            "override",
                        },
                    )
                    check(
                        body["memberMode"] in ("new", "existing")
                        and (body["memberMode"] == "new") == ("memberId" not in body)
                    )
                    if "memberId" in body:
                        check(type(body["memberId"]) is str)
                    cmd.update(
                        action="create",
                        alias=body["alias"],
                        fullname=body["fullname"],
                        member=body.get("memberId"),
                        version=body["configVersion"],
                    )
                elif route == "keys/rotate":
                    self.state.role(actor, "revoke")
                    fields = base | {"keyId", "configVersion", "templateVersion"}
                    strict(body, fields | {"override"}, fields)
                    cmd.update(action="rotate", kid=body["keyId"], version=body["configVersion"])
                elif route == "keys/delete":
                    strict(body, base | {"keyId", "configVersion"})
                    cmd.update(action="revoke", kid=body["keyId"], version=body["configVersion"])
                elif route == "keys/limits":
                    fields = base | {"keyId", "expectedVersion", "policy"}
                    strict(body, fields | {"batchVersion"}, fields)
                    if "batchVersion" in body:
                        revision = self._access_revision(actor, *self.state.access(actor))
                        expect(self._limit_batch_version(p, revision), body["batchVersion"])
                    policy = body["policy"]
                    if "concurrency" in policy:
                        strict(policy, {"concurrency"})
                        cmd.update(action="concurrency", concurrency=policy["concurrency"])
                    else:
                        strict(policy, {"enabled", "amount", "period"})
                        check(type(policy["enabled"]) is bool)
                        enabled = policy["enabled"]
                        if enabled:
                            check(policy["period"] in PERIODS and type(policy["amount"]) is str)
                        else:
                            check(policy["amount"] is None and policy["period"] is None)
                        cmd.update(
                            action="budget",
                            amount=policy["amount"],
                            period=PERIODS.get(policy["period"]),
                        )
                    cmd.update(kid=body["keyId"], version=body["expectedVersion"])
                else:
                    raise Problem("missing", 404)
                native = client.change(self.state, actor, cmd)
                result = dict(operationStatus="succeeded", pool=p.number, keyId=native["kid"])
                if route == "keys/limits" and "batchVersion" in body:
                    result.update(requestId=body["requestId"], replayed=False)
                    if "nextVersion" in native:
                        result["nextVersion"] = native["nextVersion"]
                if route in ("keys/create", "keys/rotate"):
                    result.update(
                        apiKey=native["key"],
                        baseUrl=p.api_url,
                        poolName=p.name,
                        alias=native["alias"],
                    )
            self.invalidate(p, admin_only=route == "keys/limits")
            return result
