"""Optional evidence for strictly bounded pool summary edits.

This file is neither a signature nor an update authorization. A site must
independently authenticate the original registry, roster and latest journal
head, reconstruct each edit, and still verify its other installation inputs.
"""

import hashlib
import json
import os
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path

LIMIT = 1024 * 1024
MAX_EDITS = 1024
HEX = re.compile("[a-f0-9]{64}")
REQUEST = re.compile("[a-f0-9]{24}")
HASHES = {
    "previous",
    "poolRef",
    "actorRef",
    "grantRef",
    "beforeSha256",
    "afterSha256",
    "beforeVersion",
    "afterVersion",
}
KEYS = HASHES | {"schema", "sequence", "requestId", "action", "status", "fields", "completedAt"}


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def record_hash(row: dict) -> str:
    return digest(
        json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    )


def pool_ref(pool: dict) -> str:
    identity = [pool["slug"], pool["port"], pool["billingIntroducedAt"]]
    return digest(json.dumps(identity, separators=(",", ":"), ensure_ascii=True).encode())


def _require(ok):
    if not ok:
        raise ValueError("Invalid summary receipt")


def _unique(pairs):
    obj = dict(pairs)
    _require(len(pairs) == len(obj))
    return obj


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value)


def parse(raw: bytes, *, now: int) -> dict:
    """Check structure and continuity only. No filesystem access or site configuration."""
    _require(type(now) is int and now > 0 and isinstance(raw, bytes) and 0 < len(raw) <= LIMIT)
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except RecursionError:
        raise ValueError("Invalid summary receipt") from None
    _require(isinstance(doc, dict) and set(doc) == {"schema", "baseSha256", "head", "records"})
    _require(type(doc["schema"]) is int and doc["schema"] == 1)
    rows = doc["records"]
    _require(isinstance(rows, list) and len(rows) <= MAX_EDITS)
    previous = before = doc["baseSha256"]
    _require(_matches(HEX, before))
    version, completed, requests = None, 0, set()
    for seq, row in enumerate(rows, 1):
        _require(isinstance(row, dict) and set(row) == KEYS)
        _require(type(row["schema"]) is int and row["schema"] == 1)
        _require(type(row["sequence"]) is int and row["sequence"] == seq)
        _require(row["action"] == "edit" and row["status"] == "succeeded")
        _require(row["fields"] == ["summary"])
        _require(all(_matches(HEX, row[k]) for k in HASHES))
        request = row["requestId"]
        _require(_matches(REQUEST, request) and request not in requests)
        requests.add(request)
        stamp = row["completedAt"]
        _require(type(stamp) is int and 0 < stamp <= now and stamp >= completed)
        _require(row["previous"] == previous and row["beforeSha256"] == before)
        _require(version is None or row["beforeVersion"] == version)
        _require(row["afterSha256"] != before and row["afterVersion"] != row["beforeVersion"])
        previous = record_hash(row)
        before, version, completed = row["afterSha256"], row["afterVersion"], stamp
    _require(doc["head"] == previous)
    return doc


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read(path: Path):
    parent = path.parent.stat()
    _require(path.parent.resolve() == path.parent and parent.st_uid == os.geteuid())
    _require(not parent.st_mode & 0o022)
    entry = path.lstat()
    _require(stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1)
    _require(entry.st_uid == os.geteuid() and stat.S_IMODE(entry.st_mode) == 0o600)
    _require(0 < entry.st_size <= LIMIT)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        _require(_stamp(os.fstat(stream.fileno())) == _stamp(entry))
        raw = stream.read(LIMIT + 1)
    _require(len(raw) == entry.st_size and _stamp(path.lstat()) == _stamp(entry))
    return raw, _stamp(entry)


def _grant(actor):
    from . import portal_admin_roster as roster
    from .portal_auth import owner_member_id

    stamp = _stamp(roster.ROSTER.lstat())
    raw, _ = roster.read_roster()
    _require(_stamp(roster.ROSTER.lstat()) == stamp)
    _require(owner_member_id(json.loads(raw, object_pairs_hook=_unique)) == actor)
    return digest(raw), stamp


@dataclass(frozen=True)
class _Pending:
    path: Path
    journal: tuple
    actor: str
    grant: tuple
    row: dict


def prepare(path, original, candidate, *, request_id, actor, slug):
    """Called only by the worker, under maintenance, price and administrator locks."""
    from . import pool_registry as registry
    from .lifecycle import encode

    if request_id is None:
        return None
    try:
        journal = _read(path)
        doc = parse(journal[0], now=int(time.time()))
        _require(_matches(REQUEST, request_id) and len(doc["records"]) < MAX_EDITS)
        before = json.loads(original.decode("utf-8"), object_pairs_hook=_unique)
        after = json.loads(candidate.decode("utf-8"), object_pairs_hook=_unique)
        old = registry.validate_registry(before)
        new = registry.validate_registry(after)
        _require(encode(before) == original and encode(new) == candidate)
        pool = next(p for p in new["pools"] if p["slug"] == slug)
        # Rebuild from the exact old document. Normalization of other rows,
        # renames, code changes and unrelated byte differences all disqualify it.
        target = next(p for p in before["pools"] if p["slug"] == slug)
        _require(target.get("summary", "") != pool["summary"])
        target["summary"] = pool["summary"]
        _require(encode(before) == candidate)
        grant = _grant(actor)
        row = dict(
            schema=1,
            sequence=len(doc["records"]) + 1,
            previous=doc["head"],
            requestId=request_id,
            action="edit",
            status="succeeded",
            fields=["summary"],
            poolRef=pool_ref(pool),
            actorRef=digest(actor.encode("utf-8")),
            grantRef=grant[0],
            beforeSha256=digest(original),
            afterSha256=digest(candidate),
            beforeVersion=registry.registry_version(old),
            afterVersion=registry.registry_version(new),
        )
        _require(registry.REGISTRY_PATH.read_bytes() == original)
        return _Pending(path, journal, actor, grant, row)
    except (OSError, ValueError, TypeError, KeyError, StopIteration, RecursionError):
        return None


def finish(pending):
    """Never convert a completed directory change into a retryable failure."""
    if pending is None:
        return
    from . import pool_registry as registry
    from .lifecycle import atomic

    try:
        now = int(time.time())
        doc = parse(pending.journal[0], now=now)
        row = dict(pending.row, completedAt=now)
        doc["records"].append(row)
        doc["head"] = record_hash(row)
        raw = (json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n").encode()
        parse(raw, now=now)
        _require(_grant(pending.actor) == pending.grant)
        _require(digest(registry.REGISTRY_PATH.read_bytes()) == row["afterSha256"])
        _require(_read(pending.path) == pending.journal)
        atomic(pending.path, raw)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        # No repair, restart, or acceptance of a new baseline on an evidence gap.
        return
