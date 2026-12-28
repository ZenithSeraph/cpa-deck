"""Per-pool issuance policy. An existing key never follows later template edits."""

from decimal import Decimal
import re
import secrets
from types import SimpleNamespace

from .config import check, strict
from .cpa_api import billing_reply, billing_scopes
from .native import budget, key_id, plan_binding, scope, valid_budget_amount
from .state import Problem, expect, version

PERIODS = {"daily": 86400, "weekly": 604800, "monthly": 2592000}
UNLIMITED = {"amount": None, "period": None, "concurrency": 0}


def normalize(value):
    strict(value, UNLIMITED, UNLIMITED)
    amount, period, slots = (value[k] for k in ("amount", "period", "concurrency"))
    check(type(slots) is int and 0 <= slots <= 10000)
    if amount is None:
        check(period is None)
    else:
        check(type(amount) is str and valid_budget_amount(amount))
        check(type(period) is str and period in PERIODS)
        amount = format(Decimal(amount), ".2f")
    return dict(amount=amount, period=period, concurrency=slots)


def template(pool, rows):
    """A missing entry means unlimited. A damaged entry never does."""
    check(isinstance(rows, dict))
    if pool not in rows:
        return dict(templateVersion=version(["issue-v1", pool]), template=dict(UNLIMITED))
    entry = rows[pool]
    strict(entry, ("policy", "revision"), ("policy", "revision"))
    check(type(entry["revision"]) is str and re.fullmatch("[0-9a-f]{32}", entry["revision"]))
    return dict(
        templateVersion=version(["issue-v1", pool, entry]), template=normalize(entry["policy"])
    )


def revised(pool, rows, expected, policy):
    data = template(pool, rows)
    expect(expected, data["templateVersion"])
    updated = normalize(policy)
    if data["template"] == updated:
        return None
    return dict(policy=updated, revision=secrets.token_hex(16))


def choose(pool, rows, cmd, writable):
    # Old clients may issue only against untouched, unrestricted defaults.
    data = template(pool, rows)
    if "templateVersion" in cmd or pool in rows or "override" in cmd:
        expect(cmd.get("templateVersion"), data["templateVersion"])
    result = normalize(cmd["override"]) if "override" in cmd else data["template"]
    if not writable and (result != UNLIMITED or "override" in cmd):
        raise Problem("read-only", 403)
    return result


def binding(row, plans):
    slots = row.get("concurrency_limit", 0)
    check(type(slots) is int and 0 <= slots <= 10000)
    return slots, plan_binding(row, plans)


class Provision:
    """Create and verify a fresh Billing scope before delivery or retiring the old key.

    Caller owns the pool lock and durable operation. All writes are single-shot.
    There is no compensating repeat after an uncertain response.
    """

    def __init__(self, namespace, old_keys, new_key, policy, read, post):
        self.read, self.post = read, post
        self.pool = SimpleNamespace(id=namespace, billing_namespace=namespace)
        self.key, self.policy = new_key, policy
        self.sid = scope(new_key)
        self.plan = "ops-key-" + namespace + "-" + self.sid
        records, plans = read()
        check(self.sid not in records and self.plan not in plans)
        live = billing_scopes(records)
        self.previous = {}
        for key in old_keys:
            sid = scope(key)
            if sid in live:
                self.previous[sid] = binding(records[sid], plans)

    def _verify(self, keys, confirm, policy, *, retired=None):
        records, plans = self.read()
        check(billing_scopes(records) == set(map(scope, keys)))
        for sid, previous in self.previous.items():
            if sid != retired:
                check(binding(records[sid], plans) == previous)
        row = budget(self.pool, self.key, records, plans)
        check(row and row["managed"] and row["concurrency"] == policy["concurrency"])
        if policy["amount"] is None:
            check(row["amount"] is None and self.plan not in plans)
        else:
            check(row["amount"] == Decimal(policy["amount"]))
            check(row["period"] == PERIODS[policy["period"]] and row["used"] is not None)
        confirm()
        return row["binding"]

    def _write(self, path, body):
        billing_reply(self.post(path, body))

    def apply(self, keys, confirm):
        check(self.key in keys)
        confirm()
        self._write("/keys/sync", {"keys": keys, "allow_empty": False})
        binding_id = self._verify(keys, confirm, UNLIMITED)
        amount, period = self.policy["amount"], self.policy["period"]
        if amount is not None:
            window = dict(name="USD", amount=float(Decimal(amount)), period_seconds=PERIODS[period])
            self._write(
                "/plans",
                dict(
                    id=self.plan,
                    currency="USD",
                    scopes=[self.sid],
                    name="Deck " + key_id(self.key),
                    windows=[window],
                ),
            )
            binding_id = self._verify(keys, confirm, dict(self.policy, concurrency=0))
        if self.policy["concurrency"]:
            self._write(
                "/keys/concurrency",
                dict(scope=self.sid, concurrency_limit=self.policy["concurrency"]),
            )
            check(self._verify(keys, confirm, self.policy) == binding_id)
        self.binding = binding_id

    def before_retire(self, keys, confirm):
        # Billing has no shared transaction with CPA. Check the live binding and
        # limits again at the destructive step, then require the original CPA ETag.
        check(self._verify(keys, confirm, self.policy) == self.binding)

    def retire(self, keys, old_key, confirm):
        check(old_key not in keys and self.key in keys)
        confirm()
        self._write("/keys/sync", {"keys": keys, "allow_empty": False})
        check(self._verify(keys, confirm, self.policy, retired=scope(old_key)) == self.binding)
