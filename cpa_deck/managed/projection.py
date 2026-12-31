"""A per-window projection for opt-in public usage charts."""

import re
import unicodedata

from . import money_usage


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
            r"|\b(?:\d{1,3}\.){3}\d{1,3}\b|[a-f0-9]{40,}"
            r"|\b(?:cf[au]t_|hf_[a-z0-9]{16,}|aiza[a-z0-9_-]{30,}|xox[baprs]-|eyj[\w-]+\.[\w-]+\.)",
            unicodedata.normalize("NFKC", value),
        )
    )


def people(rows, field, *, aliases, pad=1, limits=None):
    """Group within a single pool, model and window before numbering.

    The caller supplies verified links and projected counters. Keep identity
    and credential details out of the serialized public view.
    """
    groups = {}
    for member, alias, historical, usage in rows:
        if not isinstance(member, str) or not member.strip() or not usage.get("requests"):
            continue
        groups.setdefault(member, []).append((alias, historical, usage))
    totals = []
    for member, links in groups.items():
        past = sum(1 for _, historical, _ in links if historical)
        preferred = next((name for name, old, _ in links if not old), links[0][0])
        total = links[0][2]
        if len(links) > 1:
            total = dict(
                hours=total["hours"],
                available=True,
                requests=sum(u["requests"] for _, _, u in links),
                totalTokens=sum(u["totalTokens"] for _, _, u in links),
                money=money_usage.aggregate(u["money"] for _, _, u in links),
            )
        row = {field: total}
        if past:
            row["history"] = "only" if past == len(links) else "some"
        elif len(links) == 1 and limits and member in limits:
            row["limits"] = limits[member]
        if aliases and publishable_label(preferred, 48):
            row["label"] = preferred.strip().upper()
        totals.append(row)
    totals.sort(
        key=lambda row: (
            -(row[field]["money"]["amountUsd"] if row[field]["money"]["available"] else -1),
            -row[field]["requests"],
            row.get("label", ""),
        )
    )
    for number, row in enumerate(totals, 1):
        row.setdefault("label", f"#{number:0{pad}d}")
    return totals


def rankings(value, available, policy, project, *, limits=None):
    def window(hours):
        if not available or not policy.ranking:
            return []
        field = f"usage{hours}h"
        rows = value.get(f"items{hours}h", value.get("items"))
        if not isinstance(rows, list):
            return []

        def eligible():
            for row in rows:
                if not isinstance(row, dict):
                    continue
                archived = row.get("active") is False and row.get("historicalMember") is True
                if not archived and (row.get("active") is not True or row.get("deleted")):
                    continue
                yield (
                    row.get("memberId"),
                    row.get("alias"),
                    archived,
                    project(row.get(field), hours),
                )

        return people(eligible(), field, aliases=policy.aliases, limits=limits)

    day = window(24)
    return {"keyUsage": day, "keyUsage24h": day, "keyUsage72h": window(72)}
