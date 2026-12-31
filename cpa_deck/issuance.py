"""Per-pool issuance policy. An existing key never follows later template edits."""

from collections import Counter
from decimal import Decimal
import re
import secrets
from types import SimpleNamespace

from . import budget_cycle
from .config import check, strict
from .cpa_api import billing_key_active, billing_reply, billing_scopes, plan_members
from .ledger import history_id
from .native import budget, key_id, plan_binding, scope, valid_budget_amount
from .state import Problem, expect, version

PERIODS = budget_cycle.PERIODS
UNLIMITED = {"amount": None, "period": None, "concurrency": 0}
LIMIT_RIGHTS = {"limits", "concurrency"}


def require(rights, *needed):
    if not set(needed).issubset(rights):
        raise Problem("forbidden", 403)


def bounded(policy):
    return policy["amount"] is not None and policy["concurrency"] > 0


def template_view(result, rights):
    """Apply after response validation. A hidden amount is not an unlimited amount."""
    visible = dict(result["template"])
    if "limits" not in rights:
        for field in ("amount", "period", "cycleAnchor"):
            visible.pop(field, None)
    if "concurrency" not in rights:
        visible.pop("concurrency", None)
    return dict(result, template=visible)


def limits_view(result, rights):
    if not LIMIT_RIGHTS.intersection(rights):
        raise Problem("forbidden", 403)
    hidden = set()
    if "limits" not in rights:
        hidden.update(("policy", "usage", "state"))
    if "concurrency" not in rights:
        hidden.add("concurrencyLimit")
    visible = dict(result)
    if hidden:
        visible["keys"] = [
            {k: v for k, v in row.items() if k not in hidden} for row in result["keys"]
        ]
    if "batchLimits" not in rights:
        visible.pop("batchVersion", None)
    return visible


def edit_rights(policy, rights, *, batch=False):
    check(isinstance(policy, dict))
    if batch:
        require(rights, "batchLimits")
    if "concurrency" in policy:
        require(rights, "concurrency")
        if policy["concurrency"] == 0:
            require(rights, "unlimitedConcurrency")
    else:
        require(rights, "limits")
        if policy.get("amount") is None:
            require(rights, "unlimitedBudget")


def cycle_rights(rights, *, same, previous, anchor):
    # Setting a first independent allowance does not reset a prior window.
    # A detached native plan is still a previous window.
    if not same and (previous or anchor is not None):
        require(rights, "budgetCycle")


def merge_policy(current, patch, rights):
    """Accept independent budget and concurrency edits, never invented defaults."""
    strict(patch, {*UNLIMITED, "cycleAnchor"})
    check(bool(patch))
    result = dict(current)
    if "concurrency" in patch:
        edit_rights({"concurrency": patch["concurrency"]}, rights)
    if patch.keys() - {"concurrency"}:
        check({"amount", "period"} <= patch.keys())
        edit_rights({"amount": patch["amount"]}, rights)
        if "cycleAnchor" in patch or current["period"] != patch["period"]:
            result.pop("cycleAnchor", None)
    result.update(patch)
    if result.get("cycleAnchor") is None:
        result.pop("cycleAnchor", None)
    result = normalize(result)
    if result["amount"] is not None:
        period = result["period"]
        anchor, old = result.get("cycleAnchor"), current.get("cycleAnchor")
        same = current["period"] == period and budget_cycle.equivalent(anchor, old, PERIODS[period])
        cycle_rights(rights, same=same, previous=old is not None, anchor=anchor)
        if same and old is not None:
            result["cycleAnchor"] = old
    return result


def authorize_issue(pool, rows, cmd, rights, *, replacement=False):
    """An explicit dual-limited saved template is the narrow grant for operators."""
    require(rights, "issue")
    current = template(pool, rows)
    if pool in rows or "templateVersion" in cmd or "override" in cmd:
        expect(cmd.get("templateVersion"), current["templateVersion"])
    if replacement:
        require(rights, "revoke")
        if "override" in cmd:
            raise Problem("continuity")
        return dict(UNLIMITED)
    policy = current["template"]
    if "override" in cmd:
        policy = merge_policy(policy, cmd["override"], rights)
    if policy["amount"] is None and not {"limits", "unlimitedBudget"}.issubset(rights):
        raise Problem("template-required", 403)
    if not policy["concurrency"] and not {"concurrency", "unlimitedConcurrency"}.issubset(rights):
        raise Problem("template-required", 403)
    return policy


def require_unrestricted(namespace, sid, records, plans, *, live):
    """Billing 1.x has no transfer of consumption or in-flight concurrency to a new scope."""
    row = records.get(sid)
    if (
        not row
        or billing_key_active(row) != live
        or row.get("plan_id")
        or "ops-key-" + namespace + "-" + sid in plans
        or row.get("windows")
        or row.get("route_bindings")
        or row.get("route_names")
        or type(row.get("concurrency_limit")) is not int
        or row.get("concurrency_limit") != 0
        or type(row.get("current_concurrency", 0)) is not int
        or row.get("current_concurrency", 0) != 0
    ):
        raise Problem("continuity")


def continuity(namespace, prior, old_key, records, plans, *, active_keys=()):
    if old_key:
        require_unrestricted(namespace, scope(old_key), records, plans, live=True)
    if prior:
        missing = set(prior)
        # A native import can precede Billing's next membership sync.
        if any(history_id(scope(key)) in missing for key in active_keys):
            raise Problem("continuity")
        for sid in records:
            hid = history_id(sid)
            if hid in missing:
                require_unrestricted(namespace, sid, records, plans, live=False)
                missing.remove(hid)
        if missing:
            raise Problem("continuity")


def public_limits(pool, keys, directory, records, plans, fields):
    """Use one authorized, current pool snapshot. Never look up a visitor's credentials."""
    if not fields or not keys:
        return {}
    if isinstance(pool, dict):
        pool = SimpleNamespace(id=pool["id"], billing_namespace=None)
    ids = [key_id(k) for k in keys]
    if len(set(ids)) != len(keys) or set(ids) != directory.keys():
        return {}
    people = Counter(row.get("memberId") for row in directory.values())
    bindings = plan_members(records)
    output = {}
    for key, kid in zip(keys, ids):
        person = directory[kid]
        mid = person.get("memberId")
        if (
            not mid
            or people[mid] != 1
            or any(person.get(k) for k in ("historical", "generatedName", "unlinked"))
        ):
            continue
        try:
            row = budget(pool, key, records, plans, bindings=bindings)
            if not row or not row["managed"]:
                continue
            values = {}
            if row["amount"] is not None and row["used"] is not None:
                if "amount" in fields:
                    values["amount"] = f"{row['amount']:.2f}"
                    values["period"] = next(k for k, v in PERIODS.items() if v == row["period"])
                if "remaining" in fields and row["remaining"] <= row["amount"]:
                    value = row["remaining"]
                    places = "f" if value.as_tuple().exponent < -4 else ".4f"
                    values["remaining"] = format(value, places)
            if "concurrency" in fields and row["concurrency"]:
                values["concurrency"] = row["concurrency"]
            if values:
                output[mid] = values
        except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError):
            continue
    return output


def normalize(value):
    strict(value, {*UNLIMITED, "cycleAnchor"}, UNLIMITED)
    amount, period, slots = (value[k] for k in ("amount", "period", "concurrency"))
    check(type(slots) is int and 0 <= slots <= 10000)
    if amount is None:
        check(period is None)
    else:
        check(type(amount) is str and valid_budget_amount(amount))
        check(type(period) is str and period in PERIODS)
        amount = format(Decimal(amount), ".2f")
    policy = dict(amount=amount, period=period, concurrency=slots)
    if "cycleAnchor" in value:
        check(amount is not None and budget_cycle.valid(value["cycleAnchor"]))
        policy["cycleAnchor"] = value["cycleAnchor"]
    return policy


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
    if "cycleAnchor" in updated:
        old = data["template"]
        seconds = PERIODS[updated["period"]]
        if old["period"] != updated["period"] or old.get("cycleAnchor") != updated["cycleAnchor"]:
            budget_cycle.require_next(updated["cycleAnchor"], seconds)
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
    if "cycleAnchor" in result:
        period = PERIODS[result["period"]]
        anchor = result["cycleAnchor"]
        if "override" in cmd and not (
            data["template"]["period"] == result["period"]
            and data["template"].get("cycleAnchor") == anchor
        ):
            budget_cycle.require_next(anchor, period)
        result = dict(result, cycleAnchor=budget_cycle.upcoming(anchor, period))
    return result


def binding(row, plans):
    slots = row.get("concurrency_limit", 0)
    check(type(slots) is int and 0 <= slots <= 10000)
    return slots, plan_binding(row, plans)


class Provision:
    """Check continuity before the atomic CPA replacement, then verify the fresh scope.

    Caller owns the pool lock and durable operation. All writes are single-shot.
    There is no compensating repeat after an uncertain response.
    """

    def __init__(self, namespace, old_keys, new_key, policy, read, post, *, replace=None, prior=()):
        self.read, self.post = read, post
        self.pool = SimpleNamespace(id=namespace, billing_namespace=namespace)
        self.key, self.policy = new_key, policy
        self.sid = scope(new_key)
        self.plan = "ops-key-" + namespace + "-" + self.sid
        records, plans = read()
        self.replace, self.prior = replace, prior
        if replace or prior:
            check(policy == UNLIMITED)
            continuity(namespace, prior, replace, records, plans, active_keys=old_keys)
        check(self.sid not in records and self.plan not in plans)
        live = billing_scopes(records)
        self.previous = {}
        for key in old_keys:
            sid = scope(key)
            if sid in live and key != replace:
                self.previous[sid] = binding(records[sid], plans)

    def before_replace(self):
        if self.replace or self.prior:
            continuity(self.pool.id, self.prior, self.replace, *self.read())

    def _verify(self, keys, confirm, policy):
        records, plans = self.read()
        check(billing_scopes(records) == set(map(scope, keys)))
        for sid, previous in self.previous.items():
            check(binding(records[sid], plans) == previous)
        row = budget(self.pool, self.key, records, plans)
        check(row and row["managed"] and row["concurrency"] == policy["concurrency"])
        if policy["amount"] is None:
            check(row["amount"] is None and self.plan not in plans)
        else:
            check(row["amount"] == Decimal(policy["amount"]))
            check(row["period"] == PERIODS[policy["period"]] and row["used"] is not None)
            check(row.get("cycleAnchor") == policy.get("cycleAnchor"))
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
            if "cycleAnchor" in self.policy:
                # Sync can straddle the next boundary. Keep the phase, never
                # write back the derived instant into the saved template.
                next_reset = budget_cycle.upcoming(self.policy["cycleAnchor"], PERIODS[period])
                self.policy = dict(self.policy, cycleAnchor=next_reset)
                budget_cycle.set_window(window, next_reset)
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
