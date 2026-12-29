"""Build usage rankings for one snapshot of a single pool."""

import hashlib

from . import billing_usage, member_identity, money_usage

_MAX_USD = float(billing_usage.MAX_AMOUNT)


def key_id(api_key):
    return hashlib.sha256((api_key or "").encode("utf-8")).hexdigest()[:18]


def mask_key(api_key):
    if not api_key:
        return "--"
    if len(api_key) <= 7:
        return "***"
    if len(api_key) <= 18:
        return api_key[:4] + "..." + api_key[-3:]
    return f"{api_key[:10]}...{api_key[-8:]}"


def display_label_for_key(api_key, meta_item=None, display_key="", key_alias=""):
    meta_item = meta_item or {}
    if meta_item.get("alias"):
        return str(meta_item["alias"]).upper()
    identity = (meta_item.get("identity") or "").strip()
    if identity:
        return identity
    return key_alias or display_key or mask_key(api_key)


def empty_usage_window(hours):
    return {
        "hours": hours,
        "available": True,
        "requests": 0,
        "successes": 0,
        "failures": 0,
        "totalTokens": 0,
        "totalTokensText": "0",
        "successRate": None,
        "money": billing_usage.known(),
    }


def unknown_usage_window(hours):
    return {
        "hours": hours,
        "available": False,
        "requests": None,
        "successes": None,
        "failures": None,
        "totalTokens": None,
        "totalTokensText": "--",
        "successRate": None,
        "money": billing_usage.unknown(),
    }


def usage_window_from_stat(stat, hours):
    suffix = f"{hours}h"
    requests = int(stat.get(f"requests_{suffix}") or 0)
    successes = int(stat.get(f"successes_{suffix}") or 0)
    failures = int(stat.get(f"failures_{suffix}") or 0)
    total_tokens = int(stat.get(f"total_tokens_{suffix}") or 0)
    return {
        "hours": hours,
        "available": True,
        "requests": requests,
        "successes": successes,
        "failures": failures,
        "totalTokens": total_tokens,
        "totalTokensText": f"{total_tokens:,}",
        "successRate": round((successes / requests * 100), 1) if requests else None,
        "money": money_usage.project(stat.get(f"money_{suffix}"))
        if f"money_{suffix}" in stat
        else (
            billing_usage.known()
            if not requests and not total_tokens
            else billing_usage.unknown(requests)
        ),
    }


def sum_usage_windows(items, key, hours):
    total = empty_usage_window(hours)
    money_values = []
    for item in items:
        usage = item.get(key) or {}
        total["requests"] += int(usage.get("requests") or 0)
        total["successes"] += int(usage.get("successes") or 0)
        total["failures"] += int(usage.get("failures") or 0)
        total["totalTokens"] += int(usage.get("totalTokens") or 0)
        if usage.get("requests") or usage.get("totalTokens"):
            money_values.append(usage.get("money"))
    total["totalTokensText"] = f"{total['totalTokens']:,}"
    total["successRate"] = (
        round((total["successes"] / total["requests"] * 100), 1) if total["requests"] else None
    )
    total["money"] = money_usage.aggregate(money_values) if money_values else billing_usage.known()
    return total


def sorted_usage_items_for_window(items, key):
    # Retain the counter ranking when no non-zero monetary estimate is usable.
    money_order = any(
        (
            ((item.get(key) or {}).get("money") or {}).get("available") is True
            and (((item.get(key) or {}).get("money") or {}).get("amountUsd") or 0) > 0
        )
        for item in items or []
    )
    return sorted(
        items or [],
        key=lambda item: (
            not bool(((item.get(key) or {}).get("money") or {}).get("available"))
            if money_order
            else False,
            -float((((item.get(key) or {}).get("money") or {}).get("amountUsd")) or 0)
            if money_order
            else 0,
            -int((item.get(key) or {}).get("totalTokens") or 0),
            -int((item.get(key) or {}).get("requests") or 0),
            str(item.get("label") or item.get("displayKey") or ""),
            str(item.get("keyId") or ""),
        ),
    )


def summarize_key_usage_stats(
    key_rows, stats, active_api_keys, pool_id, meta, cutoffs, limit=None, *, sparse=False
):
    """Only omit active keys absent from this model's complete ledger group."""
    active_set = active_api_keys if isinstance(active_api_keys, set) else set(active_api_keys or ())
    if sparse and (limit is not None or active_api_keys is None):
        raise ValueError("sparse model requires a complete directory")
    keys = stats.keys() if sparse else set(stats) | active_set
    if active_api_keys is None:
        keys.update(key_rows)
    notes = meta.get(str(pool_id), {}) if pool_id and isinstance(meta, dict) else {}
    items = []
    for key in keys:
        row = key_rows.get(key, {})
        stat = stats.get(key, {})
        historical = row.get("archivedKeyId") if key not in active_set else None
        kid = historical or key_id(key)
        meta_item = notes.get(kid, {}) if isinstance(notes, dict) else {}
        if not isinstance(meta_item, dict):
            meta_item = {}
        usage24h = usage_window_from_stat(stat, 24)
        usage72h = usage_window_from_stat(stat, 72)
        active = key in active_set if active_api_keys is not None else None
        deleted = not active if active is not None else None
        archived = False
        if active and meta_item:
            meta_item = member_identity.current_note(meta, meta_item)
        elif deleted and meta_item:
            mid = meta_item.get("memberId")
            archived = member_identity.valid_id(mid) and bool(
                member_identity.active_member(meta, mid)
                or (meta_item.get("removedAt") and meta_item.get("deletedAt"))
            )
        display = ("•••• " + kid[:6]) if historical else mask_key(key)
        items.append(
            {
                "keyId": kid,
                "label": display_label_for_key(key, meta_item, display),
                "alias": meta_item.get("alias"),
                "memberId": meta_item.get("memberId") if active or archived else None,
                "historicalMember": archived,
                "note": meta_item.get("note") or "",
                "createdAt": meta_item.get("createdAt"),
                "displayKey": display,
                "maskedKey": display,
                "active": active,
                "deleted": deleted,
                "usage24h": usage24h,
                "usage72h": usage72h,
                "lastSeen": stat.get("last_seen") or "",
            }
        )

    items.sort(
        key=lambda x: (
            bool(x["active"]),
            x["usage72h"]["totalTokens"],
            x["usage24h"]["totalTokens"],
            x["usage72h"]["requests"],
        ),
        reverse=True,
    )
    active_items = [item for item in items if item["active"]]
    omitted = len(active_set) - len(active_items) if sparse else 0
    visible = [
        item
        for item in items
        if item["active"] or item["usage72h"]["requests"] > 0 or item["active"] is None
    ]
    history_count = len(visible) - len(active_items)
    max_tokens_24h = max((item["usage24h"]["totalTokens"] for item in visible), default=0)
    max_tokens_72h = max((item["usage72h"]["totalTokens"] for item in visible), default=0)
    for item in visible:
        item["sharePct24h"] = (
            round((item["usage24h"]["totalTokens"] / max_tokens_24h * 100), 1)
            if max_tokens_24h
            else 0
        )
        item["sharePct72h"] = (
            round((item["usage72h"]["totalTokens"] / max_tokens_72h * 100), 1)
            if max_tokens_72h
            else 0
        )
    visible24h = sorted_usage_items_for_window(visible, "usage24h")
    visible72h = sorted_usage_items_for_window(visible, "usage72h")
    if limit is not None:
        visible24h, visible72h = visible24h[:limit], visible72h[:limit]
    total24 = sum_usage_windows(items, "usage24h", 24)
    total72 = sum_usage_windows(items, "usage72h", 72)

    def active_total(total, hours):
        if active_api_keys is None:
            return unknown_usage_window(hours)
        if len(items) == len(active_items):
            return dict(total, money=dict(total["money"]))
        return sum_usage_windows(active_items, f"usage{hours}h", hours)

    return {
        "ok": True,
        "available": True,
        "keysAvailable": active_api_keys is not None,
        "byMember": True,
        "items": visible24h,
        "items24h": visible24h,
        "items72h": visible72h,
        "hiddenHistoryCount": 0,
        "totalItems": len(visible) + omitted,
        "activeItems": len(active_set) if active_api_keys is not None else None,
        "historyItems": history_count if active_api_keys is not None else None,
        "hasMore": limit is not None and len(visible) > limit,
        "syncSource": "config.yaml + Billing recorded request ledger",
        "usageScope": "all-upstreams-all-models",
        "windowHours": [24, 72],
        "windowCutoffs": {"24h": cutoffs[24], "72h": cutoffs[72]},
        "maxTokens24h": max_tokens_24h,
        "maxTokens72h": max_tokens_72h,
        "usage24h": total24,
        "usage72h": total72,
        "activeUsage24h": active_total(total24, 24),
        "activeUsage72h": active_total(total72, 72),
    }


def model_idle():
    """The non-identity fields of a key with no events for this model."""
    return dict(
        usage24h=empty_usage_window(24),
        usage72h=empty_usage_window(72),
        lastSeen="",
        sharePct24h=0,
        sharePct72h=0,
    )


def expand_model_rows(usage):
    """Restore legacy lists on an authorized response, never on the stored snapshot."""
    idle = usage.pop("modelIdle", None)
    if not idle:
        return
    templates = {
        row["keyId"]: {**row, **idle} for row in usage["items"] if row.get("active") is True
    }
    for group in usage["modelUsage"]:
        if len(group["items"]) == group["totalItems"]:
            continue
        seen = {row["keyId"] for row in group["items"]}
        missing = [row for kid, row in templates.items() if kid not in seen]
        for suffix in ("24h", "72h"):
            field = "items" + suffix
            group[field] = sorted_usage_items_for_window(group[field] + missing, "usage" + suffix)
        group["items"] = group["items24h"]


def recorded_ranking(window):
    """Whitelist the three cells of a fully priced model ranking, if available."""
    if not isinstance(window, dict) or window.get("available") is not True:
        return None
    money = window.get("money")
    if not isinstance(money, dict):
        return None
    amount = money.get("amountUsd")
    unpriced = money.get("unpricedRequests")
    excluded = money.get("excludedRequests")
    requests = window.get("requests")
    rate = window.get("successRate")
    if (
        type(requests) is not int
        or requests < 0
        or (rate is not None and (type(rate) not in (int, float) or not 0 <= rate <= 100))
        or type(amount) not in (float, int)
        or not 0 <= amount <= (_MAX_USD if type(amount) is float else billing_usage.MAX_AMOUNT)
        or money.get("basis") != billing_usage.BASIS
        or money.get("currency") != "USD"
        or money.get("available") is not True
        or money.get("complete") is not True
        or type(unpriced) is not int
        or unpriced != 0
        or type(excluded) is not int
        or excluded != 0
    ):
        return None
    result = dict(requests=requests, successRate=rate, recordedUsd=float(amount))
    if type(window.get("successes")) is int and 0 <= window["successes"] <= requests:
        result["successes"] = window["successes"]
    return result


def _ranking_window(window):
    # This input is already authorized. Keep partial and estimated costs explicit.
    return recorded_ranking(window) or window


def _model_row(row):
    return dict(
        keyId=row.get("keyId"),
        label=row.get("label") or row.get("displayKey") or "",
        deleted=bool(row.get("deleted") or row.get("active") is False),
        usage24h=_ranking_window(row.get("usage24h")),
        usage72h=_ranking_window(row.get("usage72h")),
    )


def compact_status_rankings(payload, *, summary=False):
    """Trim duplicate permutations on the request's own projected copy.

    Both pages sort each period themselves. Preserve limited, empty or
    otherwise different windows, including ties between identical labels.
    """
    public = payload.get("public") is True
    field = "keyUsage" if public else "items"
    for stack in payload.get("stacks" if public else "cliproxyStacks", []):
        usage = stack if public else stack.get("keyUsage") or {}
        for group in (usage, *usage.get("modelUsage", [])):
            rows = group.get(field)
            if not isinstance(rows, list):
                continue

            def ordered(items):
                return sorted(
                    items, key=lambda row: str(row.get("label") or row.get("displayKey") or "")
                )

            common = None
            for period in ("24h", "72h"):
                window = group.get(field + period)
                if not isinstance(window, list) or len(window) != len(rows):
                    continue
                if window is rows or window == rows:
                    del group[field + period]
                    continue
                # Public periods normally carry disjoint projected fields,
                # even when the same number of people appear in both.
                if (
                    public
                    and rows
                    and "usage24h" in rows[0]
                    and not any("usage24h" in row for row in window)
                ):
                    continue
                if common is None:
                    common = ordered(rows)
                if ordered(window) == common:
                    del group[field + period]
            if summary and not public and group is not usage:
                # Replace lists only after tie handling. Never edit a cached
                # row, the member directory or the windows used for totals.
                for key in ("items", "items24h", "items72h"):
                    if isinstance(group.get(key), list):
                        group[key] = [_model_row(row) for row in group[key]]
