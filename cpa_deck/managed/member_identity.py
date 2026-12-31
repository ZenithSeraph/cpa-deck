"""Member metadata contract inside the existing key metadata transaction."""

import copy
import hashlib
import re
import secrets
import time
import unicodedata

RETENTION = 30 * 86400
MEMBER_ID = re.compile(r"member-[0-9a-f]{32}")


def label(value, name, maximum):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > maximum
        or not value.isprintable()
    ):
        raise ValueError(name + " is required")
    return value.strip()


def alias(value):
    return label(value, "alias", 48).lower()


def fullname(value):
    value = label(value, "fullname", 160)
    if re.match(r"(?i)^full\s*name\s*:", value):
        raise ValueError("fullname must contain the bare full name")
    return value


def valid_id(value):
    return isinstance(value, str) and MEMBER_ID.fullmatch(value) is not None


def active_member(meta, member_id):
    """A stored name or an obsolete key note cannot establish current membership."""
    registry = meta.get("_members")
    if not isinstance(registry, dict) or not valid_id(member_id):
        return None
    member = registry.get(member_id)
    if (
        not isinstance(member, dict)
        or member.get("memberId") != member_id
        or member.get("deletedAt")
        or type(member.get("version")) is not int
        or member["version"] < 1
        or not isinstance(member.get("alias"), str)
        or not member["alias"].strip()
        or not isinstance(member.get("fullname"), str)
        or not member["fullname"].strip()
    ):
        return None
    return member


def normalized(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


class NameConflict(ValueError):
    def __init__(self):
        super().__init__("姓名或公开简称已占用，请加上区分标识或选择已有成员。")

    def payload(self):
        return {"ok": False, "code": "alias-in-use", "error": str(self)}


def _reservation(pool, field, value):
    return hashlib.sha256(f"{pool}\0{field}\0{normalized(value)}".encode()).hexdigest()


def check_names(meta, short, full, *, pool_id=None, except_id=None):
    """Check only members of the target pool, including the retention window."""
    local = set(linked_ids(meta, pool_id)) if pool_id is not None else None
    reserved = meta.get("_reservedNames", {}).get(str(pool_id), {})
    for field, value in (("alias", short), ("fullname", full)):
        if reserved.get(_reservation(pool_id, field, value), 0) > int(time.time()):
            raise NameConflict
    for mid, row in meta.get("_members", {}).items():
        if local is not None and mid not in local:
            continue
        if not isinstance(row, dict):
            raise ValueError("Member metadata requires reconciliation")
        if mid == except_id or row.get("deletedAt"):
            continue
        if normalized(row.get("alias", "")) == normalized(short) or normalized(
            row.get("fullname", "")
        ) == normalized(full):
            raise NameConflict


def selection(
    meta,
    *,
    mode,
    member_id=None,
    alias_value=None,
    fullname_value=None,
    visible_ids=None,
    pool_id=None,
    proposed=None,
):
    """Never select or combine people by alias or fullname."""
    if mode not in ("new", "existing"):
        raise ValueError("Explicit new or existing member selection is required")
    alias_text, full = alias(alias_value), fullname(fullname_value)
    members = meta.get("_members", {})
    if not isinstance(members, dict):
        raise ValueError("Member metadata requires reconciliation")
    if mode == "existing":
        member = active_member(meta, member_id)
        if not member or (visible_ids is not None and member_id not in visible_ids):
            raise ValueError("The authorized member does not exist")
        if member["alias"] != alias_text or member["fullname"] != full:
            raise ValueError("Member attributes changed; refresh before editing")
        return copy.deepcopy(member)
    if member_id:
        raise ValueError("A new member cannot select an existing identifier")
    check_names(
        meta,
        alias_text,
        full,
        pool_id=pool_id,
        except_id=proposed.get("memberId") if isinstance(proposed, dict) else None,
    )
    if proposed is not None:
        if (
            not isinstance(proposed, dict)
            or not valid_id(proposed.get("memberId"))
            or proposed.get("alias") != alias_text
            or proposed.get("fullname") != full
        ):
            raise ValueError("Stored member proposal differs")
        if proposed["memberId"] in members and members[proposed["memberId"]] != proposed:
            raise ValueError("Member identifier is already in use")
        return copy.deepcopy(proposed)
    identifier = "member-" + secrets.token_hex(16)
    while identifier in members:
        identifier = "member-" + secrets.token_hex(16)
    return {
        "memberId": identifier,
        "alias": alias_text,
        "fullname": full,
        "canonicalIdentity": alias_text,
        "version": 1,
        "createdAt": int(time.time()),
    }


def install(meta, member, *, pool_id=None):
    registry = meta.setdefault("_members", {})
    previous = registry.get(member["memberId"])
    if previous is None:
        check_names(
            meta,
            member["alias"],
            member["fullname"],
            pool_id=pool_id,
            except_id=member["memberId"],
        )
    if previous is not None and previous != member:
        raise ValueError("Member metadata changed concurrently")
    registry[member["memberId"]] = copy.deepcopy(member)


def can_link(note):
    """A hidden prior identity is not an unassigned native key."""
    return isinstance(note, dict) and all(
        note.get(field) is None
        for field in ("memberId", "memberVersion", "deletedAt", "removedAt", "retiredByDeck")
    )


def link_id(note):
    if isinstance(note, dict) and not note.get("deletedAt"):
        return note.get("memberId")
    return None


def linked_ids(meta, pool_id):
    """Keep paused pools and temporarily inactive members in scope."""
    yield from idle_ids(meta, pool_id)
    for row in meta.get(str(pool_id), {}).values():
        identifier = link_id(row)
        if valid_id(identifier):
            yield identifier


def idle_ids(meta, pool_id):
    return meta.get("_idleMembers", {}).get(str(pool_id), {})


def seen(meta, pool_id, mid):
    """Reissuing an existing member cancels only this pool's retention clock."""
    idle_ids(meta, pool_id).pop(mid, None)


def prior_scopes(meta, pool_id, mid):
    """Reject undocumented retirements, including keys removed outside Deck."""
    since = idle_ids(meta, pool_id).get(mid)
    rows = [
        note
        for note in meta.get(str(pool_id), {}).values()
        if note.get("memberId") == mid
        and not note.get("removedAt")
        and (note.get("deletedAt") or 0) >= int(time.time()) - RETENTION
    ]
    if (
        not since
        or not any(note["deletedAt"] == since for note in rows)
        or any(not note.get("historyId") or note.get("retiredByDeck") is not True for note in rows)
    ):
        return None
    return {note["historyId"] for note in rows}


def retired(meta, pool_id, kid, history_id, now):
    """Record only verified revocations. Hold membership for thirty days."""
    notes = meta.setdefault(str(pool_id), {})
    note = notes.setdefault(kid, {})
    mid = link_id(note)
    # A history ID can already exist at issuance. Inactivity observed later
    # by reconcile() alone is not proof of a confirmed revocation.
    note.update(deletedAt=now, historyId=history_id, retiredByDeck=True)
    if active_member(meta, mid) and not any(link_id(row) == mid for row in notes.values()):
        meta.setdefault("_idleMembers", {}).setdefault(str(pool_id), {})[mid] = now


def disconnect(meta, pool_id, mid, now):
    """Remove a pool link, retaining the historical public label for its window."""
    member = active_member(meta, mid)
    _disconnect_many(meta, pool_id, {mid}, now)
    if member:
        reserved = meta.setdefault("_reservedNames", {}).setdefault(str(pool_id), {})
        for digest in list(reserved):
            if reserved[digest] <= now:
                reserved.pop(digest)
        for field in ("alias", "fullname"):
            reserved[_reservation(pool_id, field, member[field])] = now + RETENTION


def _disconnect_many(meta, pool_id, mids, now):
    """Validate the batch before changing links. Scan other pools only once."""
    pid = str(pool_id)
    idle = idle_ids(meta, pid)
    notes = meta.get(pid, {}).values()
    if any(mid not in idle for mid in mids) or any(
        isinstance(mid, str) and mid in mids for mid in map(link_id, notes)
    ):
        raise ValueError("Member is still active or has changed")
    # A paused or temporarily deregistered pool still owns its profile.
    pools = {k for k in meta if not k.startswith("_") and isinstance(meta[k], dict)}
    pools.update(meta.get("_idleMembers", {}))
    unlinked = mids.copy()
    for other in pools - {pid}:
        unlinked.difference_update(linked_ids(meta, other))
        if not unlinked:
            break
    for note in notes:
        mid = note.get("memberId")
        if isinstance(mid, str) and mid in mids:
            note["removedAt"] = now
    for mid in mids:
        idle.pop(mid)
    for mid in unlinked:
        meta["_members"].pop(mid, None)


def reconcile(meta, pool_id, live, now):
    """Only run with an authoritative directory and no unresolved pool writes."""
    pid = str(pool_id)
    notes = meta.get(pid, {})
    if not isinstance(notes, dict):
        raise ValueError("Member metadata requires reconciliation")
    changed = False
    candidates = {}
    active = set()
    for kid, note in notes.items():
        if not isinstance(note, dict):
            raise ValueError("Member metadata requires reconciliation")
        mid = note.get("memberId")
        if note.get("removedAt") or not active_member(meta, mid):
            continue
        if kid in live:
            # A revoked credential that was reintroduced outside Deck cannot
            # re-establish a link, nor can we safely prove continuous absence.
            active.add(mid)
            continue
        if not note.get("deletedAt"):
            note["deletedAt"] = now
            changed = True
        stamp = note["deletedAt"]
        if type(stamp) is not int or not 0 < stamp <= now:
            stamp = now
        candidates[mid] = max(candidates.get(mid, 0), stamp)
    idle = idle_ids(meta, pid)
    for mid in active.intersection(idle):
        seen(meta, pid, mid)
        changed = True
    expired = set()
    for mid in candidates.keys() - active:
        stamp = idle.get(mid)
        if type(stamp) is not int or not 0 < stamp <= now:
            # An old tombstone proves when a key was revoked, not that
            # the member has been absent continuously since that event.
            meta.setdefault("_idleMembers", {}).setdefault(pid, {})[mid] = now
            changed = True
        elif now - max(stamp, candidates[mid]) >= RETENTION:
            expired.add(mid)
    if expired:
        _disconnect_many(meta, pid, expired, now)
        changed = True
    return changed


def public_member(member):
    return {field: member[field] for field in ("memberId", "alias", "fullname", "version")}


def key_fields(member):
    return {
        "memberId": member["memberId"],
        "alias": member["alias"],
        "fullname": member["fullname"],
        "note": member["fullname"],
    }


def current_note(meta, note):
    """Resolve only current links. Historical rankings read the original note directly."""
    if not isinstance(note, dict) or note.get("deletedAt"):
        return {}
    if note.get("memberId") is None and note.get("memberVersion") is None:
        return note  # Older keys may have a standalone label without a profile.
    member = active_member(meta, note.get("memberId"))
    if member is None:
        return {}
    return {**note, **key_fields(member), "memberVersion": member["version"]}
