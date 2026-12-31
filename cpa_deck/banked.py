"""One Codex reset on one verified CPA credential, shared by both profiles."""

from collections import Counter
from contextlib import nullcontext
from datetime import datetime
from hashlib import sha256
import hmac
import json
import re
import secrets
import time
from uuid import uuid4

from . import __version__
from .auth import unique
from .cpa_api import API_CALL, CREDENTIALS, COOLDOWN_RESET, credential_files, credential_revision

KEY = secrets.token_bytes(32)
CREDITS_URL = "https://chatgpt.com/backend-api/wham/rate-limit-reset-credits"
MAX_AGE = 120


class Refused(Exception):
    pass


def check(condition, reason="changed"):
    if not condition:
        raise Refused(reason)


def seal(*parts):
    raw = json.dumps(parts, separators=(",", ":")).encode()
    return hmac.new(KEY, raw, "sha256").hexdigest()


def reference(cfg, row):
    values = [row.get(k) for k in ("identity", "file_name", "account_id")]
    if not all(isinstance(v, str) and v.strip() for v in values):
        return ""
    return seal("account", cfg["slug"], cfg["id"], *values)


def credentials(cfg, call, tracked=None):
    """Discard everything except a verified, local file identity and its display fields."""
    files = credential_files(call(CREDENTIALS, "GET", None), 10000)
    check(files is not None, "unavailable")
    counts = Counter(f.get("auth_index") for f in files)
    rows = []
    for f in files:
        if f.get("provider") != "codex" or f.get("account_type") != "oauth":
            continue
        token = f.get("id_token")
        if (
            f.get("source") != "file"
            or f.get("runtime_only")
            or type(f.get("disabled")) is not bool
            or not isinstance(token, dict)
            or f.get("requires_sign_in")
            or not credential_revision(f.get("modtime"))
        ):
            continue
        identity, name, account = (
            f.get("auth_index"),
            f.get("name"),
            token.get("chatgpt_account_id"),
        )
        if not (
            isinstance(identity, str)
            and re.fullmatch("[a-f0-9]{16}", identity)
            and counts[identity] == 1
            and isinstance(name, str)
            and name.isprintable()
            and 0 < len(name) <= 255
            and "/" not in name
            and "\\" not in name
            and isinstance(account, str)
            and re.fullmatch("[A-Za-z0-9_-]{1,128}", account)
        ):
            continue
        rows.append(
            dict(
                identity=identity,
                file_name=name,
                account_id=account,
                disabled=f["disabled"],
                plan=token.get("plan_type"),
                revision=f["modtime"],
            )
        )
    if tracked and any(r["disabled"] for r in rows):
        rows = tracked(cfg, rows)
    return {reference(cfg, r): r for r in rows if not r["disabled"] or r.get("autoPaused")}


def without_resets(stack):
    """Keep Keeper's account and window data without privileged reset details."""
    quota = stack.get("quotaSummary")
    if not quota or (
        "resetUnavailable" not in quota
        and not any(
            "resetRef" in row or "resetCredits" in row or "nativeOnly" in row
            for row in quota.get("accounts") or ()
        )
    ):
        return stack
    summary = dict(quota)
    summary.pop("resetUnavailable", None)
    summary["accounts"] = [
        {k: v for k, v in row.items() if k not in ("resetRef", "resetCredits", "nativeOnly")}
        for row in summary.get("accounts") or ()
        if not row.get("nativeOnly")
    ]
    return dict(stack, quotaSummary=summary)


def for_admin(stack, client):
    """Keep privileged credential discovery out of the anonymous collector and shared cache."""
    summary = dict(stack.get("quotaSummary") or {"sourceAvailable": False})
    summary["accounts"] = [dict(account) for account in summary.get("accounts") or []]
    try:
        rows = client.rows()
    except Exception:
        rows = {}
        summary["resetUnavailable"] = True
    attach(summary, rows)
    return dict(stack, quotaSummary=summary)


def attach(summary, rows):
    """Match cached windows by the complete binding. The directory itself always comes from CPA."""
    from .plans import PLANS, plan_code

    accounts = summary.setdefault("accounts", [])
    for cached in accounts:
        ref = cached.pop("resetRef", "")
        if ref in rows:
            cached["resetRef"] = ref
            cached["autoPaused"] = bool(rows[ref].get("autoPaused"))
            cached["resetCredits"] = None
            rows.pop(ref)
    for ref, row in rows.items():
        plan = plan_code(row["plan"])
        accounts.append(
            dict(
                label=row["file_name"],
                planLabel=PLANS.get(plan, ""),
                resetRef=ref,
                cached=False,
                nativeOnly=True,
                autoPaused=bool(row.get("autoPaused")),
            )
        )


def request(call, row, *, credit=None, request_id=None):
    """The browser cannot supply a URL, headers, OAuth details, auth index or credit ID."""
    headers = {
        "Authorization": "Bearer $TOKEN$",
        "Content-Type": "application/json",
        "User-Agent": "CPA-Deck/" + __version__,
        "Chatgpt-Account-Id": row["account_id"],
    }
    payload = {"authIndex": row["identity"], "method": "GET", "url": CREDITS_URL, "header": headers}
    if credit is None:
        headers.update(
            {"Accept": "application/json", "OpenAI-Beta": "codex-1", "Originator": "Codex Desktop"}
        )
    else:
        payload.update(
            method="POST",
            url=CREDITS_URL + "/consume",
            data=json.dumps(
                {"credit_id": credit, "redeem_request_id": request_id}, separators=(",", ":")
            ),
        )
    envelope = call(API_CALL, "POST", payload)
    status = envelope.get("status_code")
    check(type(status) is int and 200 <= status < 300, "unavailable")
    body = envelope["body"]
    check(isinstance(body, str) and len(body) <= 256 * 1024, "unavailable")
    result = json.loads(body, object_pairs_hook=unique)
    check(type(result) is dict, "unavailable")
    return result


def choices(data, now):
    def field(obj, name, alias):
        return obj.get(name, obj.get(alias))

    count = field(data, "available_count", "availableCount")
    applicable = field(data, "applicable_available_count", "applicableAvailableCount")
    for value in (count, applicable):
        check(value is None or (type(value) is int and 0 <= value <= 1000), "unavailable")
    check(count != 0, "empty")
    check(applicable != 0, "ineligible")
    entries = data.get("credits")
    check(type(entries) is list and len(entries) <= 1000, "unavailable")
    options = {}
    for credit in entries:
        if (
            not isinstance(credit, dict)
            or credit.get("status") != "available"
            or field(credit, "reset_type", "resetType") != "codex_rate_limits"
        ):
            continue
        cid = credit.get("id")
        check(
            isinstance(cid, str)
            and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,200}", cid)
            and cid not in options
        )
        expiry = field(credit, "expires_at", "expiresAt")
        if not expiry:
            continue
        value = datetime.fromisoformat(expiry)
        check(value.tzinfo is not None)
        until = int(value.timestamp())
        if until > now:
            options[cid] = until
    check(options, "empty" if not count else "unavailable")
    check(len(options) <= 100 and (count is None or len(options) <= count), "unavailable")
    return sorted(options.items(), key=lambda row: (row[1], row[0]))


def reserve(db, key, actor, now, request_id, issued):
    # A failed or lost response must never cause another submission of the same credit.
    with db() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS deck_resets (credit TEXT PRIMARY KEY, actor TEXT, created INTEGER, result TEXT, request TEXT UNIQUE)"
        )
        changed = conn.execute(
            """INSERT INTO deck_resets VALUES (?,?,?,?,?)
            ON CONFLICT(credit) DO UPDATE SET actor=excluded.actor,created=excluded.created,
            request=excluded.request,result=excluded.result
            WHERE deck_resets.result='ineligible' AND deck_resets.created < ?""",
            (key, actor, now, "unknown", request_id, issued),
        ).rowcount
        check(changed == 1, "recorded")


class Resets:
    def __init__(self, cfg, call, db, lock, tracked=None, scope_lock=nullcontext):
        self.cfg = cfg
        self.call = call
        self.db = db
        self.lock = lock
        self.tracked = tracked
        self.scope_lock = scope_lock

    def rows(self):
        return credentials(self.cfg, self.call, self.tracked)

    def match(self, ref):
        row = self.rows().get(ref)
        check(row)
        return row

    def apply(self, row, ref, cid, expiry, actor, authorize, stamp):
        key = sha256(json.dumps([row["account_id"], cid]).encode()).hexdigest()
        request_id = str(uuid4())
        with self.lock, self.scope_lock():
            check(self.match(ref) == row)
            now = int(time.time())
            check(0 <= now - stamp <= MAX_AGE and expiry > now)
            check(authorize(), "forbidden")
            reserve(self.db, key, actor, now, request_id, stamp)
            result = "unknown"
            try:
                reply = request(self.call, row, credit=cid, request_id=request_id)
                if reply.get("code") == "reset":
                    result = "recovery"
                    # A success already consumed the reset. Never retry to fix local routing.
                    if authorize() and self.match(ref) == row:
                        restored = self.call(
                            COOLDOWN_RESET, "POST", {"auth_index": row["identity"]}
                        )
                        if (
                            restored.get("status") == "ok"
                            and restored.get("auth_index") == row["identity"]
                        ):
                            result = "reset"
                elif reply.get("code") == "nothing_to_reset":
                    result = "ineligible"
                elif reply.get("code") in ("no_credit", "already_redeemed"):
                    result = "recorded"
            except Exception:
                pass
            try:
                with self.db() as conn:
                    conn.execute(
                        "UPDATE deck_resets SET result=? WHERE credit=? AND request=?",
                        (result, key, request_id),
                    )
            except Exception:
                # The committed reservation still blocks replay.
                pass
        return dict(resetStatus=result)

    def redeem(self, data, actor, authorize):
        check(actor and authorize(), "forbidden")
        phase, ref = data.get("phase"), data.get("ref")
        check(
            phase in ("check", "preview", "apply")
            and set(data) == ({"ref", "phase", "ticket"} if phase == "apply" else {"ref", "phase"})
            and all(type(x) is str for x in data.values())
            and re.fullmatch("[a-f0-9]{64}", ref),
            "invalid",
        )
        stamp = int(time.time())
        if phase == "apply":
            check(re.fullmatch(r"[0-9]{10}\.[a-f0-9]{64}", data["ticket"]), "invalid")
            stamp = int(data["ticket"].split(".")[0])
            check(0 <= time.time() - stamp <= MAX_AGE)
        row = self.match(ref)
        check(authorize(), "forbidden")
        credits = request(self.call, row)
        check(authorize(), "forbidden")
        if phase == "check":
            # A balance can exist before a reset is applicable. Do not issue a
            # redemption ticket or expose any individual credit to a viewer.
            count = credits.get("available_count", credits.get("availableCount"))
            if count is None:
                count = len(choices(credits, time.time()))
            check(type(count) is int and 0 <= count <= 1000, "unavailable")
            return dict(resetStatus="checked", resetAvailable=count)
        options = choices(credits, time.time())

        def ticket(cid, expiry):
            return (
                str(stamp)
                + "."
                + seal(
                    "consume",
                    actor,
                    ref,
                    stamp,
                    row["revision"],
                    row["disabled"],
                    cid,
                    expiry,
                    options,
                )
            )

        if phase == "preview":
            choices_out = [
                dict(expires=expiry, ticket=ticket(cid, expiry)) for cid, expiry in options
            ]
            return dict(
                resetStatus="preview",
                resetAvailable=len(options),
                resetChoices=choices_out,
                resetExpires=choices_out[0]["expires"],
                resetTicket=choices_out[0]["ticket"],
            )
        for cid, expiry in options:
            if hmac.compare_digest(data["ticket"], ticket(cid, expiry)):
                return self.apply(row, ref, cid, expiry, actor, authorize, stamp)
        raise Refused("changed")
