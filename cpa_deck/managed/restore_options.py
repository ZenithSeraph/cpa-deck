"""Optional schema-1 history from a trusted maintenance adapter.

The adapter owns the artifacts, isolated verification and evidence. The browser
selects a release, never a file, service, adapter command or recovery-point id.
"""

from hashlib import sha256
import re

from . import maintenance as m

PRESERVED = {"cpa": "configuration", "keeper": "usage", "billing": "ledger"}
OPERATIONS = ("verify", "rollback")


class Targets(dict):
    """Do not expose private execution identifiers in dashboard rows."""

    def __init__(self):
        super().__init__()
        self.points = {}


def parse(item, now):
    """Accept one complete, source-checked program per distinct older release."""
    points = item["restorePoints"]
    m.ensure(type(points) is list and len(points) <= 128)
    # Legacy pointer and selected-point execution are mutually exclusive.
    m.ensure("rollback" not in item["actions"])
    current = m.numeric_version(item["current"])
    versions, indexes, rows = set(), {}, []
    for point in points:
        m.ensure(type(point) is dict)
        version = point.get("version")
        m.ensure(type(version) is str and re.fullmatch(m.VERSION, version))
        number = m.numeric_version(version)
        m.ensure(current and number and number < current and number not in versions)
        versions.add(number)
        pointer = point.get("point")
        m.ensure(
            type(pointer) is str
            and re.fullmatch("[0-9a-f]{32}", pointer)
            and pointer not in indexes.values()
        )
        created, verified = point.get("created"), point.get("verifiedAt")
        m.ensure(
            type(created) is int
            and type(verified) is int
            and 0 < created <= verified <= now
            and point.get("sourceVerified") is True
        )
        result = point.get("compatibility")
        actions = point.get("actions")
        m.ensure(
            result in ("passed", *m.ROLLBACK_REASONS)
            and type(actions) is list
            and all(type(action) is str for action in actions)
            and len(actions) == len(set(actions))
            and set(actions) <= set(OPERATIONS)
        )
        row = dict(
            version=version,
            created=created,
            verifiedAt=verified,
            compatibility=result,
            actions=[name for name in OPERATIONS if name in actions],
        )
        if "checkedAt" in point:
            stamp = point["checkedAt"]
            m.ensure(type(stamp) is int and created <= stamp <= now)
            row["checkedAt"] = stamp
        if result == "passed":
            proof = point.get("evidence")
            m.ensure(
                "checkedAt" in row
                and type(proof) is str
                and re.fullmatch("[0-9a-f]{64}", proof)
                and point.get("preserves") == PRESERVED[item["component"]]
            )
        if "rollback" in actions:
            m.ensure(
                result == "passed"
                and "rollbackReason" not in item
                and item["reason"] not in ("incompatible", "new_data", "no_backup")
            )
        indexes[version] = pointer
        rows.append(row)
    rows.sort(key=lambda row: row["created"], reverse=True)
    return rows, indexes, sha256(m.encode(points)).hexdigest()


def common(items):
    """One release for the component. Healthy pools there already are skipped."""
    versions = {p["version"] for item in items for p in item.get("restoreOptions", [])}
    options = []
    for version in sorted(versions):
        points = []
        for item in items:
            if item["healthy"] and item["current"] == version:
                continue
            entry = option(item, version)
            if not entry:
                break
            points.append(entry)
        else:
            if not points:
                continue
            codes = {point["compatibility"] for point in points}
            actions = [op for op in OPERATIONS if all(op in p["actions"] for p in points)]
            row = dict(
                version=version,
                created=min(p["created"] for p in points),
                verifiedAt=min(p["verifiedAt"] for p in points),
                actions=actions,
                compatibility=codes.pop() if len(codes) == 1 else "mixed",
            )
            if all("checkedAt" in point for point in points):
                row["checkedAt"] = min(point["checkedAt"] for point in points)
            options.append(row)
    return sorted(options, key=lambda row: row["created"], reverse=True)


def option(item, version):
    return next((p for p in item.get("restoreOptions", []) if p["version"] == version), None)


def select(row, request):
    version = request.get("restoreVersion")
    if version is None:
        m.ensure(request["action"] in row["actions"], "changed")
        return row
    point = option(row, version)
    m.ensure(point and request["action"] in point["actions"], "changed")
    return dict(row, pointVersion=version)
