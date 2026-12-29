"""Small, typed pool operations. No general-purpose management proxy."""

from collections import Counter
import contextlib
import hmac
import json
import re
import secrets
import threading
import time
from urllib.parse import urlencode

from .. import cpa_api, permissions
from . import native_management as native, provider_checks

_SECRET = secrets.token_bytes(32)
_PENDING = {}
_TICKET_LOCK = threading.Lock()
_TESTS = threading.BoundedSemaphore(4)
CONFIG = "/v8/management/config"

# Each action has a closed schema. An edit can require two grants. List operations
# return only the fields needed by the caller's available actions.
_ACTIONS = {
    "providers": ((*permissions.PROVIDER, "models", "testSaved"), ()),
    "providerAdd": ("providerAdd", ("version", "type", "name", "key", "models")),
    "providerEdit": (("providerReplace", "providerModels"), ("ref", "key", "models")),
    "providerAppend": ("providerAdd", ("ref", "key")),
    "providerDelete": ("providerDelete", ("ref",)),
    "providerReveal": ("providerReveal", ("ref",)),
    "models": ("models", ("type", "key")),
    "savedModels": ("models", ("ref",)),
    "test": ("test", ("type", "key", "model")),
    "savedTest": ("testSaved", ("ref", "model")),
    "accounts": ((*permissions.ACCOUNT, "models", "testSaved", "deleteAccounts"), ()),
    "accountEdit": ("accountEdit", ("ref", "priority", "note")),
    "accountStatus": ("accountStatus", ("ref", "disabled")),
    "accountDelete": ("deleteAccounts", ("ref",)),
    "accountModels": ("models", ("ref",)),
    "accountTest": ("testSaved", ("ref",)),
    "fast": ("fast", ()),
    "fastSet": ("fast", ("version", "enabled")),
}
WRITES = frozenset(
    (
        "providerAdd",
        "providerAppend",
        "providerEdit",
        "providerDelete",
        "accountEdit",
        "accountStatus",
        "accountDelete",
        "fastSet",
    )
)
TESTS = frozenset(("test", "savedTest", "accountTest"))


class Refused(Exception):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code
        self.reason = reason


def check(condition, code=400, reason="invalid"):
    if not condition:
        raise Refused(code, reason)


def text(value, size):
    return type(value) is str and len(value) <= size and (not value or value.isprintable())


def model_id(item):
    return isinstance(item, str) and provider_checks._MODELS.fullmatch(item) is not None


def wire_body(data):
    return b"" if data is None else json.dumps(data, allow_nan=False).encode()


def _seal(*values):
    data = json.dumps(values, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    return hmac.digest(_SECRET, data, "sha256").hex()


def _confirm(command, model, scope):
    # Keep only a keyed digest and a short expiry. No keys, models or replies.
    arguments = {k: v for k, v in command.items() if k != "ticket"}
    target = _seal(scope, model, arguments)
    with _TICKET_LOCK:
        now = time.monotonic()
        for key in list(_PENDING):
            if _PENDING[key][1] <= now:
                del _PENDING[key]
        if "ticket" not in command:
            check(len(_PENDING) < 128, 429, "busy")
            ticket = secrets.token_hex(24)
            _PENDING[ticket] = target, now + 90
            return {"ticket": ticket, "model": model}
        ticket = command["ticket"]
        check(type(ticket) is str and len(ticket) == 48)
        check(_PENDING.get(ticket, (None,))[0] == target, 409, "changed")
        del _PENDING[ticket]
    return None


class Access:
    """Bind network work and any confirmation to the current actor, pool and grant."""

    def __init__(
        self, cfg, actor, allowed, secret, authorize, billing, *, owner=False, client=None
    ):
        self.client = client
        self.guard = None
        if client is None or "guardState" in cfg:
            from . import codex_quota_guard

            self.guard = codex_quota_guard
        self.cfg = cfg
        self.allowed = frozenset(permissions.expand(allowed))
        self.owner = owner
        self.scope = (cfg["slug"], cfg["id"], actor, sorted(allowed))
        self.secret = secret
        self.authorize = authorize
        self.billing = billing
        self.dispatched = False
        self.config_size = None

    def _measure_config(self, size):
        self.config_size = size

    def verify(self):
        check(self.authorize(), 403, "denied")

    def _before_write(self):
        self.verify()
        self.dispatched = True

    def local(self, path, method="GET", data=None, headers=None, *, short=False):
        body = wire_body(data)
        check(len(body) <= native.MAX_BODY)
        self.verify()
        options = {}
        measure = short and method == "GET" and path == CONFIG
        if measure:
            self.config_size = None
        if short and self.client is None:
            # A pool may be busy or paused. Revalidate after admission, and
            # only then distinguish a lost write from an unsent request.
            options = dict(
                short=True, before_send=self.verify if method == "GET" else self._before_write
            )
        elif measure:
            options["report_size"] = self._measure_config
        elif method != "GET":
            self.dispatched = True
        if self.client is not None:
            from ..state import Problem

            try:
                value, response = self.client.call(
                    path, method, data, (headers or {}).get("If-Match"), **options
                )
            except Problem as exc:
                if exc.code == "changed":
                    raise Refused(409, "changed") from None
                raise
            self.verify()
        else:
            status, response, raw = native._exchange(
                method,
                path,
                body,
                "application/json",
                self.secret,
                headers or {},
                upstream_port=self.cfg["port"],
                **options,
            )
            self.verify()
            if status == 412:
                raise Refused(409, "changed")
            check(status == 200, 502, "unconfirmed" if self.dispatched else "unavailable")
            value = native._parse_json(raw)
            if measure:
                self._measure_config(len(raw))
        check(
            isinstance(value, dict)
            and value.get("error") in (None, "")
            and not provider_checks.reports_failure(value),
            502,
            "unconfirmed" if self.dispatched else "unavailable",
        )
        return value, response

    def read(self, path):
        return self.local(path)[0]

    def ref(self, *fields):
        return _seal(self.scope, *fields)

    def test(self, request, model, run):
        check(model_id(model), 409, "model")
        preview = _confirm(request, model, self.scope)
        if preview:
            return preview
        check(_TESTS.acquire(blocking=False), 429, "busy")
        try:
            self.verify()
            self.dispatched = True
            run()
            self.verify()
        finally:
            _TESTS.release()
        return {"tested": True, "model": model}


def config_snapshot(access, *, short=False):
    doc, headers = access.local(CONFIG, short=short)
    tag = cpa_api.response_etag(headers)
    check(
        re.fullmatch(r'"[0-9a-f]{64}"', tag),
        502,
        "unconfirmed" if access.dispatched else "unavailable",
    )
    return doc, tag


def _accounts(access):
    files = cpa_api.credential_files(access.read(cpa_api.CREDENTIALS), 4096)
    check(files is not None, 502, "unavailable")
    # The CPA lookup accepts a file name OR an id. Any competing match is unsafe.
    names = Counter(value for f in files for value in {f.get("id"), f.get("name")} if value)
    indexes = Counter(f.get("auth_index") for f in files)
    result = {}
    missing = 0
    for f in files:
        index, name = f.get("auth_index"), f.get("name")
        if f.get("account_type") != "oauth" or f.get("source") != "file" or f.get("runtime_only"):
            continue
        try:
            native._filename(name)
        except native.NativeError:
            missing += 1
            continue
        if (
            not text(index, 128)
            or not index
            or not re.fullmatch(r"[A-Za-z0-9._-]+", index)
            or not text(name, 255)
            or names[name] != 1
            or indexes[index] != 1
            or type(f.get("disabled")) is not bool
            or not text(f.get("provider"), 64)
            or not f["provider"]
            or not cpa_api.credential_revision(f.get("modtime"))
        ):
            missing += 1
            continue
        fields = (
            "id",
            "provider",
            "name",
            "auth_index",
            "modtime",
            "updated_at",
            "note",
            "priority",
            "disabled",
            "last_refresh",
            "account_type",
            "source",
        )
        result[access.ref("account", [f.get(k) for k in fields])] = f
    return result, missing


def _inventory(access, files, missing):
    rows = []
    guard = access.guard
    paused = guard.pauses(access.cfg) if guard else {}
    hashed = {p["name_hash"] for p in paused.values()}
    for ref, f in files.items():
        protected = bool(
            guard and (f["auth_index"] in paused or guard._digest(f["name"]) in hashed)
        )
        row = {
            "ref": ref,
            "provider": f["provider"],
            "name": f["name"],
            "disabled": f["disabled"],
            "protected": protected,
        }
        if "accountEdit" in access.allowed:
            priority, note = f.get("priority", 0), f.get("note", "")
            if type(priority) is int and text(note, 256):
                row.update(priority=priority, note=note)
        rows.append(row)
    return {"accounts": rows, "skipped": missing}


def _check_protection(access, item, *, override=False):
    # A file can be replaced while a pause still refers to its previous
    # index. Only an exact pair is eligible for a deliberate manual override.
    index = item["auth_index"]
    guard = access.guard
    if not guard:
        return
    name_hash = guard._digest(item["name"])
    for key, value in guard.pauses(access.cfg).items():
        if key == index or value["name_hash"] == name_hash:
            check(override and key == index and value["name_hash"] == name_hash, 403, "protected")


def _test_reply(reply, index):
    # Billing normally returns just the model and either models or latency_ms.
    # If it also reports an outcome or a target, it must agree with this test.
    return reply.get("status", "ok") in ("ok", "success", "completed", "succeeded") and all(
        reply.get(key, index) == index for key in ("auth_index", "authIndex")
    )


def _account_read(access, f, data):
    index = f["auth_index"]
    if data["action"] == "accountModels":
        path = cpa_api.CREDENTIALS + "/models?" + urlencode({"name": f["name"]})
        rows = access.read(path).get("models")
        check(
            isinstance(rows, list)
            and len(rows) <= 4096
            and all(isinstance(row, dict) and model_id(row.get("id")) for row in rows),
            502,
            "unavailable",
        )
        check(data["ref"] in _accounts(access)[0], 409, "changed")
        return {"models": list(dict.fromkeys(row["id"] for row in rows))}
    # Billing's GET describes the pinned test. POST /test-model changes a
    # preference and is deliberately never used here.
    check(access.billing and not f["disabled"], 403, "denied")
    _check_protection(access, f)
    prefix = cpa_api.BILLING + "/credentials/"
    view = access.read(prefix + "test-model?" + urlencode({"auth_index": index}))
    check(_test_reply(view, index), 502, "unavailable")
    models = view.get("models")
    check(
        isinstance(models, list) and 0 < len(models) <= 4096 and all(map(model_id, models)),
        409,
        "model",
    )
    model = view.get("model", "")
    if model == "":
        model = models[0]
    check(model in models, 409, "model")

    def send():
        # Billing selected an existing credential. A slow model lookup may
        # have outlived that account, its enabled state or its pool grant.
        check(data["ref"] in _accounts(access)[0], 409, "changed")
        _check_protection(access, f)
        reply = access.local(prefix + "test", "POST", {"auth_index": index})[0]
        check(
            _test_reply(reply, index)
            and reply.get("model") == model
            and type(reply.get("latency_ms")) is int
            and reply["latency_ms"] >= 0,
            502,
            "unconfirmed",
        )

    return access.test(data, model, send)


def _change_account(access, f, data):
    action = data["action"]
    name = f["name"]
    index = f["auth_index"]
    target = {"name": name, "auth_index": index}
    path = cpa_api.CREDENTIALS
    expected = {}
    guard = access.guard
    override = action == "accountStatus" and "guard" in access.allowed
    protected = (
        contextlib.nullcontext()
        if override or not guard
        else guard.delegated_edit(access.cfg, [name, index])
    )
    with protected:
        if override:
            _check_protection(access, f, override=True)
        if action == "accountDelete":
            response = access.local(path + "?" + urlencode({"name": name}), "DELETE")[0]
        elif action == "accountStatus":
            disabled = data["disabled"]
            check(type(disabled) is bool and disabled != f["disabled"])
            expected["disabled"] = disabled
            response = access.local(path + "/status", "PATCH", {**target, **expected})[0]
            check(response.get("disabled") is disabled, 502, "unconfirmed")
        else:
            check(text(data["note"], 256) and data["note"].strip() == data["note"])
            check(type(data["priority"]) is int and -9999 <= data["priority"] <= 9999)
            for field, default in (("note", ""), ("priority", 0)):
                check(type(f.get(field, default)) is type(default))
                if f.get(field, default) != data[field]:
                    expected[field] = data[field]
            check(expected)
            response = access.local(path + "/fields", "PATCH", {"name": name, **expected})[0]
        check(response.get("status") == "ok", 502, "unconfirmed")
        # Absence from the editable list alone is not proof of removal.
        files = cpa_api.credential_files(access.read(path), 4096)
        check(files is not None, 502, "unconfirmed")
        matches = [
            row for row in files if row.get("name") == name or row.get("auth_index") == index
        ]
        if action == "accountDelete":
            check(not matches, 502, "unconfirmed")
        else:
            check(len(matches) == 1, 502, "unconfirmed")
            seen = matches[0]
            expected.update(target, provider=f["provider"], account_type="oauth", source="file")
            for field, value in expected.items():
                actual = seen.get(field, {"priority": 0, "note": ""}.get(field))
                check(type(actual) is type(value) and actual == value, 502, "unconfirmed")
            if action == "accountStatus" and guard:
                guard.operator_changed(access.cfg, [name], index)
    return {"changed": True}


def account_action(access, data):
    action = data["action"]
    guard = access.guard
    with (
        guard.pool_lock(access.cfg["id"])
        if guard and action in WRITES
        else contextlib.nullcontext()
    ):
        files, missing = _accounts(access)
        if action == "accounts":
            return _inventory(access, files, missing)
        item = files.get(data["ref"])
        check(item is not None, 409, "changed")
        if action in WRITES:
            return _change_account(access, item, data)
        return _account_read(access, item, data)


def validate(data, cfg, grants):
    action = data.get("action")
    check(isinstance(action, str) and action in _ACTIONS and data.get("pool") == cfg["id"])
    grants = permissions.expand(grants)
    required, fields = _ACTIONS[action]
    check(
        any(key in grants for key in required)
        if isinstance(required, tuple)
        else required in grants,
        403,
        "denied",
    )
    expected = {"pool", "action", *fields}
    if action in TESTS and "ticket" in data:
        expected.add("ticket")
    check(expected == data.keys())
    if action == "fastSet":
        check(type(data["enabled"]) is bool)
    if action == "providerEdit":
        check(data["key"] == "" or "providerReplace" in grants, 403, "denied")
        check(data["models"] is None or "providerModels" in grants, 403, "denied")
        check(data["key"] != "" or data["models"] is not None)
    for key in ("version", "ref"):
        if key in expected:
            check(text(data[key], 64) and re.fullmatch("[a-f0-9]{64}", data[key]))
    return action


def command_lock(action, mutation, client=None):
    if action == "fastSet":
        return _try_write(mutation, client)
    return mutation if action in WRITES else contextlib.nullcontext()


@contextlib.contextmanager
def _try_write(mutation, client):
    # Avoid queuing a switch behind another write or a slow native login.
    # Standalone Native.call re-enters the same per-pool RLock.
    with contextlib.ExitStack() as held:
        for lock in (mutation, client.lock) if client is not None else (mutation,):
            check(lock.acquire(blocking=False), 429, "busy")
            held.callback(lock.release)
        yield


def perform(access, data):
    from . import deck_providers

    protected = access.guard.ProtectedAccount if access.guard else ()
    action = validate(data, access.cfg, access.allowed)
    access.verify()
    try:
        if action in ("fast", "fastSet"):
            from . import fast_mode

            result = fast_mode.perform(access, data)
        elif action.startswith("account"):
            result = account_action(access, data)
        else:
            result = deck_providers.perform(access, data)
        access.verify()
        return result
    except protected:
        raise Refused(403, "protected") from None
    except (BlockingIOError, TimeoutError):
        raise Refused(502, "unconfirmed") if access.dispatched else Refused(429, "busy")
    except Refused:
        raise
    except Exception:
        # Never return, log or retry a raw management response.
        raise Refused(502, "unconfirmed" if access.dispatched else "unavailable") from None
