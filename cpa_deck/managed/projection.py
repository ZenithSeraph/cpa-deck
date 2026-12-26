"""A per-window projection for opt-in public usage charts."""

import re


def publishable_label(value, limit):
    """Reject obvious contact details and credentials even on explicitly enabled charts."""
    return (
        isinstance(value, str)
        and bool(value.strip())
        and value.isprintable()
        and len(value) <= limit
        and not re.search(
            r"(?i)@|://|sk[-_]|(?:^|[^a-z0-9])(?:bearer\s|gh[pousr]_|github_pat_)"
            r"|(?:[?&]|\b)(?:api[-_]?key|token|password|secret)\s*[=:]"
            r"|\b(?:\d{1,3}\.){3}\d{1,3}\b|[a-f0-9]{40,}",
            value,
        )
    )


def rankings(value, available, policy, project):
    def window(hours):
        if not available or not policy.ranking:
            return []
        field = f"usage{hours}h"
        rows = value.get(f"items{hours}h", value.get("items"))
        if not isinstance(rows, list):
            return []
        output = []
        members = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            usage = project(row.get(field), hours)
            if not usage.get("requests"):
                continue
            identity = row.get("memberId")
            if (
                row.get("active") is not True
                or row.get("deleted")
                or not isinstance(identity, str)
                or not identity.strip()
            ):
                continue
            members.add(identity.strip())
            name = row.get("alias")
            label = f"#{len(output) + 1}"
            if policy.aliases and publishable_label(name, 48):
                label = name.strip().upper()
            output.append({"label": label, field: usage})
        return output if len(members) >= policy.minimum else []

    day = window(24)
    return {"keyUsage": day, "keyUsage24h": day, "keyUsage72h": window(72)}
