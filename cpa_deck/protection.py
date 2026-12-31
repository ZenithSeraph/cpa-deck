"""Opt-in Credit protection for a standalone pool, using existing Keeper and CPA APIs."""

from collections import Counter
from concurrent.futures import Future
import re
import sqlite3
import threading
import time

from . import plans
from .config import check, strict
from .cpa_api import CREDENTIALS
from .managed import codex_quota_guard as guard
from .state import Problem


class Protection:
    def __init__(self, service, pool):
        self.service = service
        self.pool = pool
        self.cfg = dict(id=pool.number, slug=pool.id, port=pool.port, guardState=service.state)
        self.busy = threading.Lock()
        self.failed = False
        self.generation = object()
        self.reschedule()

    def reschedule(self, policy=None):
        policy = policy or self.policy()
        active = self.service.state.enabled(self.pool) and (policy["enabled"] or policy["paused"])
        self.due = 0 if active else float("inf")

    def policy(self):
        return dict(guard.policy(self.cfg), failed=self.failed)

    def request(self, action, target):
        client = self.service.native[self.pool.id]
        if action == "list":
            index = target["auth_index"]
            check(re.fullmatch("[a-f0-9]{16}", index))
            return client.call(CREDENTIALS + "?auth_index=" + index)[0]
        check(action == "status")
        return client.call(CREDENTIALS + "/status", "PATCH", target)[0]

    def configure(self, actor, body, verify_actor):
        fields = {"pool", "action", "expectedVersion"}
        strict(body, fields, fields)
        action = body["action"]
        check(body["pool"] == self.pool.number and type(body["expectedVersion"]) is str)
        check(action in ("enable", "disable-wait", "disable-resume"))
        service = self.service
        generation = service.directory_generation

        def authorize():
            _, pools, rights = service.state.access(actor, self.pool.id)
            return (
                verify_actor() == actor
                and self.pool.id in pools
                and ("guard" if action == "enable" else "guardDisable") in rights
                and (
                    action != "disable-resume" or {"accountEnable", "resumePaused"}.issubset(rights)
                )
                and not service.stop.is_set()
                and generation == service.directory_generation
            )

        def paused(cfg):
            return list(service.reset_client(self.pool).rows().values())

        with guard.pool_lock(self.pool.number):
            if not authorize():
                raise Problem("forbidden", 403)
            try:
                result = guard.configure(
                    self.cfg,
                    action,
                    body["expectedVersion"],
                    paused,
                    self.request,
                    authorize=authorize,
                )
            except PermissionError:
                raise Problem("forbidden", 403) from None
            if not result:
                raise Problem("changed")
            self.generation = object()
            self.reschedule(result["guard"])
            self.failed = bool(result["unconfirmed"])
        service.invalidate(self.pool, admin_only=True)
        if not authorize():
            raise Problem("forbidden", 403)
        return dict(ok=True, **result), 200

    def start(self, allowed=None):
        """The existing scheduler and an explicit refresh share one job per pool."""
        service = self.service
        if service.stop.is_set() or (allowed is None and time.monotonic() < self.due):
            return None
        if not self.busy.acquire(False):
            return None
        if not service.guard_slots.acquire(False):
            self.busy.release()
            return None

        def release(future):
            if future and future.cancelled():
                checkup.receipt.set_result({})
            service.guard_slots.release()
            self.busy.release()

        checkup = Check(self, allowed)
        try:
            task = service.workers.submit(checkup.run)
        except RuntimeError:
            release(None)
            return None
        task.add_done_callback(release)
        return checkup.receipt


class Check:
    """Only exact completed tasks with fresh, unambiguous samples may change status."""

    def __init__(self, owner, allowed):
        self.owner = owner
        self.service = owner.service
        self.generation = (self.service.directory_generation, owner.generation)
        self.allowed = allowed
        self.receipt = Future()
        self.deadline = time.monotonic() + 90
        self.samples = {}
        self.partial = False
        self.started = None

    def in_scope(self):
        return not self.service.stop.is_set() and self.generation == (
            self.service.directory_generation,
            self.owner.generation,
        )

    def current(self):
        return self.in_scope() and time.monotonic() < self.deadline

    def valid(self):
        return self.current() and (self.allowed is None or self.allowed())

    def select(self, db):
        db.row_factory = sqlite3.Row
        rows = [
            dict(row)
            for row in db.execute(
                """SELECT identity, file_name, account_id, disabled FROM usage_identities
               WHERE lower(type)='codex' AND lower(auth_type_name)='oauth'
               AND coalesce(is_deleted,0)=0 AND identity<>'' LIMIT 2001"""
            )
        ]
        check(len(rows) <= 2000)
        self.rows = {}
        counts = Counter(row["file_name"] for row in rows)
        for row in guard.tracked(self.owner.cfg, rows):
            name, index = row.get("file_name"), row["identity"]
            if (
                row.get("ambiguous")
                or not isinstance(index, str)
                or not re.fullmatch("[a-f0-9]{16}", index)
                or not isinstance(name, str)
                or not name.isprintable()
                or not 0 < len(name) <= 255
                or "/" in name
                or "\\" in name
                or counts[name] != 1
                or not isinstance(row.get("account_id"), str)
                or not re.fullmatch("[A-Za-z0-9_-]{1,128}", row["account_id"])
            ):
                self.partial = True
                continue
            self.rows[index] = row
        return list(self.rows)

    def observe(self, receipt, targets, started, query):
        self.receipt.set_result(receipt)
        self.started = started
        pending = set(targets)
        completed = set()
        while pending and self.current():
            for index in sorted(pending):
                if not self.current():
                    return
                reply = query("quota/refresh/" + index)
                status = plans.quota_task_status(reply, index)
                if status == "completed":
                    completed.add(index)
                if status not in ("queued", "running"):
                    pending.remove(index)
            if pending and self.service.stop.wait(2):
                return
        if completed and self.valid():
            data = query("quota/cache", {"auth_indexes": sorted(completed)})
            check(plans.quota_reply_ok(data) and isinstance(data.get("items"), list))
            self.samples = plans.latest_samples(data["items"], completed, time.time())

    def request(self, action, target):
        if action == "status":
            try:
                allowed = self.valid()
            except Exception:
                allowed = False
            if not allowed:
                raise guard.NotDispatched("quota check expired")
        return self.owner.request(action, target)

    def reconcile(self):
        ok = not self.partial and len(self.samples) == len(self.rows)
        for index, (stamp, item) in self.samples.items():
            quota = item.get("quota")
            rows = quota.get("quota") if isinstance(quota, dict) else None
            if not isinstance(rows, list) or not plans.quota_reply_ok(item):
                ok = False
                continue
            plan = plans.subscription(quota, rows)
            windows, conflict = plans.shared_windows(rows, plan)
            account = dict(
                plan=plan,
                status=item.get("status"),
                refreshedAt=stamp,
                refreshedAtText=item.get("refreshed_at", item.get("refreshedAt")),
                windows=[
                    plans.window_usage(w) for w in windows if w.get("key") in plans.WINDOW_KEYS
                ],
                windowConflict=conflict,
            )
            stop = guard.exhausted(account, int(time.time()))
            if not plans.sampled_since(account, self.started) or stop is None:
                ok = False
                continue
            if not stop and not self.rows[index]["autoPaused"]:
                continue
            # Never hold a mutation or database lock while polling Keeper.
            with guard.pool_lock(self.owner.pool.number):
                if not self.valid():
                    return False
                errors, _ = guard.reconcile(
                    self.owner.cfg,
                    [self.rows[index]],
                    [account],
                    {index},
                    self.started,
                    self.request,
                )
                if errors:
                    ok = False
        return ok

    def run(self):
        owner = self.owner
        pool = owner.pool
        response = {}
        try:
            with guard.pool_lock(pool.number):
                if not self.valid() or not self.service.state.enabled(pool):
                    return
                policy = owner.policy()
                protected = policy["enabled"] or policy["paused"]
                if protected:
                    owner.due = time.monotonic() + 900
                elif self.allowed is None:
                    return
            response = self.service.keeper[pool.id].enqueue(self.valid, self if protected else None)
            if protected and self.in_scope():
                if not self.valid():
                    failed = True
                elif response.get("cacheChecked") is False:
                    failed = self.partial or bool(policy["paused"])
                else:
                    failed = not response.get("acknowledged") or not self.reconcile()
                with guard.pool_lock(pool.number):
                    if self.in_scope():
                        owner.failed = failed
                        if not policy["enabled"] and not owner.policy()["paused"]:
                            owner.due = float("inf")
        except Exception:
            if self.in_scope():
                owner.failed = True
        finally:
            if not self.receipt.done():
                self.receipt.set_result(response)
            if not self.service.stop.is_set() and (response or owner.failed):
                self.service.invalidate(pool, admin_only=True)
