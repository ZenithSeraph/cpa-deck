"""Read or atomically update the CPA administrator roster on its origin."""

import hashlib
import json
import os
import secrets
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import portal_auth
from .portal_auth import owner_member_id
from .settings import current
from .. import permissions

ROSTER = Path(current().paths.roster)
BACKUPS = Path(current().paths.backups)
MEMBER_BINDING_ERROR = "管理员权限与 CPA 成员分开设置。新增管理员请填写简称和姓名。"


class RosterConflict(ValueError):
    pass


def read_roster():
    with os.fdopen(os.open(ROSTER, os.O_RDONLY | os.O_NOFOLLOW), "rb") as file:
        mode = os.fstat(file.fileno())
        if not stat.S_ISREG(mode.st_mode) or mode.st_uid or mode.st_mode & 0o077:
            raise ValueError("The roster must be a root-only regular file")
        data = file.read(131073)
    if len(data) > 131072:
        raise ValueError("The roster exceeds its configured size limit")
    document = json.loads(data, object_pairs_hook=portal_auth._unique_object)
    accounts = document.get("accounts") if isinstance(document, dict) else None
    if not isinstance(accounts, dict):
        raise ValueError("The roster must contain administrator accounts")
    return data, accounts


def pools(registry=None):
    from . import peer_policy

    directory = peer_policy.REGISTRY if registry is None else registry
    return sorted(row["slug"] for row in directory["pools"] if row["enabled"])


def suspended_pools(account, registry=None):
    from . import peer_policy

    if not account or not account.get("enabled", True) or account.get("globalAdmin"):
        return []
    roles = permissions.managed_roles(account)
    directory = peer_policy.REGISTRY if registry is None else registry
    return sorted(
        row["slug"]
        for row in directory["pools"]
        if not row["enabled"] and roles.get(row["slug"]) == "admin"
    )


def propose(request, email, accounts, pool_names, owner_id):
    from . import member_identity, portal_auth

    if "memberId" in request:
        raise ValueError(MEMBER_BINDING_ERROR)
    current = accounts.get(email)
    if request["action"] == "Add" and current is not None:
        raise RosterConflict("该邮箱已在管理员名单中，请从名单编辑权限。")
    if request["action"] == "Set" and current is None:
        raise RosterConflict("管理员名单已有更新，请刷新后重试")
    if request["action"] == "Remove":
        if {"permissions", "profile", "poolPolicies"} & request.keys():
            raise ValueError("Cannot change permissions while revoking an administrator")
        if current and current["memberId"] == owner_id:
            raise ValueError("不能撤销所有者的管理员权限")
        return {**current, "enabled": False} if current else None

    assigned = sorted(set(request["pools"]))
    if len(assigned) != len(request["pools"]):
        raise ValueError("请核对可管理的号池。")
    is_global = current is not None and current["memberId"] == owner_id
    if request["global"] is not is_global:
        raise ValueError("只有所有者可以担任总管理员，其他管理员只能分配号池。")
    # Retain suspended assignments while editing profile data. A revoked user
    # returning to the roster must be explicitly granted new permissions.
    suspended = [] if is_global else suspended_pools(current)
    if (
        (is_global and assigned)
        or (not is_global and not assigned and not suspended)
        or set(assigned) - set(pool_names)
    ):
        raise ValueError("请核对可管理的号池。")
    if current:
        account = dict(current)
        if "alias" in request:
            account["alias"] = member_identity.alias(request["alias"])
        if "fullname" in request:
            account["fullname"] = member_identity.fullname(request["fullname"])
    else:
        alias = member_identity.alias(request.get("alias"))
        account = {
            "memberId": "member-" + secrets.token_hex(16),
            "identity": alias,
            "alias": alias,
            "fullname": member_identity.fullname(request.get("fullname")),
        }
    if any(
        key != email and value["memberId"] == account["memberId"] for key, value in accounts.items()
    ):
        raise ValueError("That member already has a portal administrator address")
    for field in ("identity", "alias", "fullname"):
        portal_auth._display_name(account.get(field, account["identity"]))
    if is_global and {"permissions", "profile", "poolPolicies"} & request.keys():
        raise ValueError("The owner's permissions cannot be changed")
    review = permissions.needs_review(account)
    if review and not {"poolPolicies", "profile"} & request.keys():
        raise ValueError("请重新选择可管理的号池和操作权限。")
    if is_global:
        updated = {**account, "globalAdmin": True, "poolRoles": {}}
    else:
        previous = permissions.pool_policies(current) if current and not review else {}
        policies = permissions.edit_assignments(request, assigned, previous, permissions.DELEGATED)
        policies.update({slug: previous[slug] for slug in suspended})
        updated = with_policies(account, policies)
    if updated.get("enabled") is False:
        updated["enabled"] = True
    return updated


def _roles(account, assigned):
    roles = {}
    if account.get("enabled", True) and not permissions.needs_review(account):
        roles = {
            slug: "user"
            for slug, role in permissions.managed_roles(account).items()
            if role == "user"
        }
    roles.update(dict.fromkeys(assigned, "user"))
    return roles


def with_policy(account, assigned, policy):
    return with_policies(
        account, {slug: dict(policy, actions=list(policy["actions"])) for slug in assigned}
    )


def with_policies(account, assignments):
    """Old clients see only inert roles. Remove all older grant fields together."""
    updated = dict(
        account,
        globalAdmin=False,
        poolRoles=_roles(account, assignments),
        poolPolicy={"assignments": assignments, "pools": sorted(assignments)},
    )
    for field in permissions.LEGACY_FIELDS:
        updated.pop(field, None)
    if permissions.needs_review(updated):
        raise ValueError("Invalid administrator policy")
    return updated


def with_grants(account, assigned, actions):
    """Legacy API. Never rewrite a newer profile as an old bundle."""
    if "poolPolicy" in account:
        raise RosterConflict("请刷新管理员名单并重新选择等级。")
    roles = _roles(account, assigned)
    selected = permissions.normalize(actions, permissions.DELEGATED)
    updated = dict(account, poolRoles=roles, deckPools=sorted(assigned), deckActions=selected)
    for field in ("poolPermissions", "poolActions"):
        updated.pop(field, None)
    if permissions.needs_review(updated):
        raise ValueError("Invalid delegated assignment")
    return updated


def roster_bytes(previous, accounts):
    document = json.loads(previous)
    document["ownerMemberId"] = owner_member_id(document)
    document["accounts"] = accounts
    owner_member_id(document)
    data = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode()
    if len(data) > 131072:
        raise ValueError("The updated roster exceeds its configured size limit")
    return data


def write_roster(previous, accounts):
    data = roster_bytes(previous, accounts)
    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    with (BACKUPS / (timestamp + ".json")).open("xb") as backup:
        backup.write(previous)
        backup.flush()
        os.fsync(backup.fileno())
    fd, name = tempfile.mkstemp(prefix=".portal-admin-", dir=ROSTER.parent)
    try:
        with os.fdopen(fd, "wb") as candidate:
            candidate.write(data)
            candidate.flush()
            os.fsync(candidate.fileno())
        os.replace(name, ROSTER)
    finally:
        Path(name).unlink(missing_ok=True)


def _generation(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size


def access_stamp():
    """Invalidate forms after a replacement even if the old contents are restored."""
    from . import pool_registry

    return _generation(ROSTER), _generation(pool_registry.REGISTRY_PATH)


def edit_grant(actor, slug):
    """Resolve only this pool from the same roster generation as the preview."""
    stamp = access_stamp()
    data, accounts = read_roster()
    owner = owner_member_id(json.loads(data, object_pairs_hook=portal_auth._unique_object))
    if owner != actor:
        row = next((r for r in accounts.values() if r["memberId"] == actor), None)
        if not row or "poolEdit" not in permissions.pool_policies(row).get(slug, {}).get(
            "actions", ()
        ):
            return None
    if access_stamp() != stamp:
        return None
    scope = json.dumps([permissions.POLICY_REVISION, actor, slug, stamp]).encode()
    return hashlib.sha256(scope + b"\0" + data).hexdigest()


def roster_version(data, registry):
    from . import peer_policy, pool_registry

    generation = access_stamp()
    if (
        pool_registry.runtime_registry() != registry
        or generation != access_stamp()
        or peer_policy.active_directory(registry) != peer_policy.POOLS
    ):
        raise RosterConflict("号池列表正在更新，请稍后刷新。")
    scope = pool_registry.registry_version(registry)
    # Invalidate previews whenever the meaning of a preset changes.
    return hashlib.sha256(
        permissions.POLICY_REVISION.encode()
        + b"\0"
        + data
        + b"\0"
        + json.dumps([scope, generation]).encode()
    ).hexdigest()


def read_versioned(registry):
    generation = _generation(ROSTER)
    data, accounts = read_roster()
    digest = roster_version(data, registry)
    if generation != _generation(ROSTER):
        raise RosterConflict("管理员名单或号池已变化，请刷新后重试。")
    return data, accounts, digest


def _batch(request, accounts, pool_names, owner_id, registry):
    """A batch never edits an unselected or suspended pool."""
    known = {row["slug"] for row in registry["pools"]}
    eligible = {}
    for address, row in accounts.items():
        if (
            row["memberId"] != owner_id
            and row.get("enabled", True)
            and not permissions.needs_review(row)
        ):
            roles = permissions.managed_roles(row)
            if roles.keys() <= known and "admin" in roles.values():
                eligible[address] = permissions.pool_policies(row)
    updates = permissions.batch_assignments(request, eligible, set(pool_names))
    return {email: with_policies(accounts[email], rows) for email, rows in updates.items()}


def execute(request, actor_member_id=None):
    from . import peer_policy

    registry = peer_policy.REGISTRY
    data, accounts, digest = read_versioned(registry)
    owner_id = owner_member_id(json.loads(data))
    if actor_member_id is not None and actor_member_id != owner_id:
        raise PermissionError("需要总管理员权限")
    pool_names = pools(registry)
    if request["phase"] == "Read":
        return {
            "accounts": accounts,
            "registry": registry,
            "pools": pool_names,
            "digest": digest,
            "ownerMemberId": owner_id,
        }
    if request["phase"] == "Apply" and request.get("digest") != digest:
        raise RosterConflict("管理员名单或号池已变化，请刷新后重试。")
    if request["action"] in ("Add", "Set") and len(request["pools"]) > len(pool_names):
        raise ValueError("请核对可管理的号池。")
    from .portal_auth import canonical_email

    if request["action"] == "Batch":
        after = _batch(request, accounts, pool_names, owner_id, registry)
        before = {address: accounts[address] for address in after}
        updates = after
    elif request["action"] == "Delete":
        # Removing a row is distinct from revoking access. A conflict or a
        # suspended assignment can also look inactive in a browser.
        if actor_member_id != owner_id:
            raise PermissionError("需要总管理员权限")
        if (
            request["phase"] != "Apply"
            or set(request) != {"action", "email", "version", "digest", "phase"}
            or request["version"] != digest
        ):
            raise ValueError("请核对邮箱和操作内容")
        email = canonical_email(request["email"])
        before = accounts.get(email)
        if before is None:
            raise RosterConflict("管理员名单已有更新，请刷新后重试")
        if before["memberId"] == owner_id or before.get("enabled") is not False:
            raise ValueError("只能删除已撤销权限的池管理员。")
        after = None
        updates = {}
    else:
        email = canonical_email(request.get("email"))
        before = accounts.get(email)
        after = propose(request, email, accounts, pool_names, owner_id)
        updates = {email: after}
    if request["phase"] == "Apply" and after != before:
        if roster_version(data, registry) != digest:
            raise RosterConflict("管理员名单或号池已变化，请刷新后重试。")
        if request["action"] == "Delete":
            del accounts[email]
        else:
            accounts.update(updates)
        write_roster(data, accounts)
        try:
            if read_roster()[1] != accounts:
                raise OSError("Could not verify the written administrator roster")
        except (ValueError, OSError) as exc:
            # The write was submitted. The browser must verify the current state.
            raise OSError("Unconfirmed administrator roster") from exc
    return {"before": before, "after": after, "digest": digest}


def apply_change(request, actor_member_id=None):
    import fcntl

    with (ROSTER.parent / ".portal-admin.lock").open("a") as lock:
        # The lifecycle worker may be waiting for reload_pool_directory, which
        # needs the caller's mutation lock. Never wait for it while saving.
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RosterConflict("管理员名单或号池正在更新，请稍后重试。") from None
        return execute(request, actor_member_id)
