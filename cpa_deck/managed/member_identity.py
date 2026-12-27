"""Member metadata contract inside the existing key metadata transaction."""

import copy
import re
import secrets
import time

MEMBER_ID = re.compile(r"member-[0-9a-f]{32}")


def label(value, name, maximum):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > maximum
        or any(ord(char) < 32 for char in value)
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


def selection(
    meta,
    *,
    mode,
    member_id=None,
    alias_value=None,
    fullname_value=None,
    visible_ids=None,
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


def install(meta, member):
    registry = meta.setdefault("_members", {})
    previous = registry.get(member["memberId"])
    if previous is not None and previous != member:
        raise ValueError("Member metadata changed concurrently")
    registry[member["memberId"]] = copy.deepcopy(member)


def link_id(note):
    if isinstance(note, dict) and not note.get("deletedAt"):
        return note.get("memberId")
    return None


def linked_ids(meta, pool_id):
    """Keep paused pools in scope for shared profiles, even during rollback."""
    for row in meta.get(str(pool_id), {}).values():
        identifier = link_id(row)
        if valid_id(identifier):
            yield identifier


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
