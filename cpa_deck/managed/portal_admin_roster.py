"""Read or atomically update the CPA administrator roster on its origin."""

import hashlib
import json
import os
import re
import secrets
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import portal_auth
from .settings import current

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


def owner_member_id(document):
    owner = document.get("ownerMemberId")
    if not isinstance(owner, str) or not re.fullmatch(r"member-[a-f0-9]{32}", owner):
        raise ValueError("The administrator owner must be explicitly configured")
    accounts = document.get("accounts", {})
    if not any(
        isinstance(account, dict)
        and account.get("memberId") == owner
        and account.get("globalAdmin") is True
        and account.get("enabled", True) is True
        for account in accounts.values()
    ):
        raise ValueError("The administrator owner must be an enabled global administrator")
    return owner


def pools():
    from . import peer_policy

    return sorted(peer_policy.POOLS)


def suspended_pools(account):
    from . import peer_policy

    if not account or not account.get("enabled", True) or account.get("globalAdmin"):
        return []
    return sorted(
        row["slug"]
        for row in peer_policy.REGISTRY["pools"]
        if not row["enabled"] and account.get("poolRoles", {}).get(row["slug"]) == "admin"
    )


def propose(request, email, accounts, pool_names, owner_id):
    from . import member_identity, portal_auth

    if "memberId" in request:
        raise ValueError(MEMBER_BINDING_ERROR)
    current = accounts.get(email)
    if request["action"] == "Add" and current is not None:
        raise RosterConflict("该邮箱已在管理员名单中，请从名单编辑权限。")
    if request["action"] == "Remove":
        if current and current["memberId"] == owner_id:
            raise ValueError("不能撤销所有者的管理员权限")
        return {**current, "enabled": False} if current else None

    assigned = sorted(set(request["pools"]))
    is_global = request["global"]
    # Retain suspended assignments while editing profile data. A revoked user
    # returning to the roster must be explicitly granted new permissions.
    suspended = [] if is_global else suspended_pools(current)
    if (
        (is_global and assigned)
        or (not is_global and not assigned and not suspended)
        or set(assigned) - set(pool_names)
    ):
        raise ValueError("Select global access or one or more active pools")
    if current:
        if not is_global and current["memberId"] == owner_id:
            raise ValueError("不能降低所有者的管理员权限")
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
        portal_auth._display_name(account[field])
    roles = dict.fromkeys([*assigned, *suspended], "admin")
    updated = {**account, "globalAdmin": is_global, "poolRoles": roles}
    if updated.get("enabled") is False:
        updated["enabled"] = True
    return updated


def write_roster(previous, accounts):
    document = json.loads(previous)
    document["ownerMemberId"] = owner_member_id(document)
    document["accounts"] = accounts
    owner_member_id(document)
    data = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode()
    if len(data) > 131072:
        raise ValueError("The updated roster exceeds its configured size limit")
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


def execute(request, actor_member_id=None):
    data, accounts = read_roster()
    owner_id = owner_member_id(json.loads(data))
    if actor_member_id is not None and not any(
        account["memberId"] == actor_member_id
        and account.get("globalAdmin")
        and account.get("enabled", True) is True
        for account in accounts.values()
    ):
        raise PermissionError("需要有效的全局管理员权限")
    digest = hashlib.sha256(data).hexdigest()
    pool_names = pools()
    if request["phase"] == "Read":
        return {
            "accounts": accounts,
            "pools": pool_names,
            "digest": digest,
            "ownerMemberId": owner_id,
        }
    if request["phase"] == "Apply" and request["digest"] != digest:
        raise RosterConflict("管理员名单已有更新，请刷新后重试")
    from .portal_auth import canonical_email

    email = canonical_email(request.get("email"))
    before = accounts.get(email)
    if before and before["memberId"] == owner_id and actor_member_id not in (None, owner_id):
        raise PermissionError("Only the owner can edit their administrator profile")
    after = propose(request, email, accounts, pool_names, owner_id)
    if request["phase"] == "Apply" and after != before:
        accounts[email] = after
        write_roster(data, accounts)
        if read_roster()[1] != accounts:
            raise ValueError("Could not verify the written administrator roster")
    return {"before": before, "after": after, "digest": digest}


def apply_change(request, actor_member_id=None):
    import fcntl

    with (ROSTER.parent / ".portal-admin.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return execute(request, actor_member_id)
