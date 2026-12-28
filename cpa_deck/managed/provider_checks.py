"""The two fixed actions on CPAMC's provider form, without a general API relay."""

import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit

from ..cpa_api import reports_failure


_CHAT_HOSTS = (
    "api.deepseek.com",
    "api.openai.com",
    "api.moonshot.cn",
    "api.moonshot.ai",
    "api.kimi.com",
    "api.x.ai",
)
# Deck routes are fixed by the server. A port, a similar host or the same host
# with a different API prefix does not select one of these endpoints.
GLM = "https://open.bigmodel.cn/api/paas/v4"
GLM_GLOBAL = "https://api.z.ai/api/paas/v4"
DEEPSEEK_RESPONSES = "https://api.deepseek.com"
_MODELS = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,159}")
_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{1,1024}")
_HI = [{"role": "user", "content": "Hi"}]
_CHECKS = threading.BoundedSemaphore(4)
_DEFAULTS = {
    "codex": "api.openai.com",
    "claude": "api.anthropic.com",
    "gemini": "generativelanguage.googleapis.com",
    "interactions": "generativelanguage.googleapis.com",
    "xai": "api.x.ai",
}


def canonical_base(base):
    """Compare approved base URLs without accepting arbitrary URL rewrites."""
    if not isinstance(base, str):
        return None
    return re.sub(r"^(https://[a-z0-9.-]+):443(?=/|$)", r"\1", base.removesuffix("/"))


def _scope(base):
    base = canonical_base(base)
    if base and base.endswith("/v1"):
        root = base.removesuffix("/v1")
        if root.removeprefix("https://") in (*_CHAT_HOSTS, _DEFAULTS["claude"]):
            return root
    if base == "https://generativelanguage.googleapis.com/v1beta":
        return base.removesuffix("/v1beta")
    return base


def bindings(groups, *, scoped=False):
    """Index explicit keys by their original destination, never by a browser id."""
    if not isinstance(groups, dict):
        raise ValueError
    result = {}
    for family, rows in groups.items():
        if not isinstance(rows, list):
            if rows is None:
                continue
            raise ValueError
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError
            entries = []
            for field in ("keys", "api-key-entries"):
                values = row.get(field)
                if values is not None:
                    if not isinstance(values, list):
                        raise ValueError
                    entries.extend(values)
            for entry in [row, *entries]:
                if not isinstance(entry, dict):
                    raise ValueError
                if "api-key" in entry and "api_key" in entry:
                    raise ValueError
                key = entry.get("api-key", entry.get("api_key"))
                if not key:
                    continue
                if not isinstance(key, str):
                    raise ValueError
                base = (
                    entry.get("base-url")
                    or entry.get("base_url")
                    or row.get("base-url")
                    or row.get("base_url")
                )
                if base and not isinstance(base, str):
                    raise ValueError
                if base:
                    parsed = urlsplit(base)
                    host = (
                        parsed.hostname
                        if parsed.scheme == "https" and parsed.port in (None, 443)
                        else None
                    )
                else:
                    host = _DEFAULTS.get(family)
                proxied = any(
                    item.get("proxy-url") or item.get("proxy_url") for item in (row, entry)
                )
                if scoped:
                    # A saved key is not a hand-entered credential for a different
                    # route on the same service. Never bypass its custom transport.
                    host = _scope(base) if base else ("https://" + host if host else None)
                    proxied = proxied or any(item.get("headers") for item in (row, entry))
                result.setdefault(key.strip(), set()).add((host, bool(proxied)))
    return result


def check_origin(config, url, key, *, base=None):
    """Do not bypass a configured proxy or retarget a stored key."""
    settings = config.get("requests") or {}
    access = config.get("access") or {}
    if not isinstance(settings, dict) or not isinstance(access, dict):
        raise ValueError
    clients = access.get("api-keys")
    if clients is None:
        clients = []
    if (
        not isinstance(clients, list)
        or not all(isinstance(value, str) for value in clients)
        or any(field.get("proxy-url") or field.get("proxy_url") for field in (settings, config))
        or any(key == value.strip() for value in clients)
    ):
        raise ValueError
    if base is not None and not url.startswith(base + "/"):
        raise ValueError
    target = _scope(base) if base is not None else urlsplit(url).hostname
    current = bindings(config.get("api-keys", {}), scoped=base is not None)
    if key in current and (target, False) not in current[key]:
        raise ValueError


def _endpoint(hostname):
    # Pin the checked address for the connection, retaining the original name
    # for both TLS and the Host header. Only the fixed targets in _target reach here.
    answers = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    if not answers:
        raise OSError
    for family, _, _, _, addr in answers:
        ip = ipaddress.ip_address(addr[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global or ip.is_multicast:
            raise ValueError
    return answers[0]


def _request(request, authorize):
    """One verified HTTPS exchange. No proxy, redirects or connection retries."""
    url = urlsplit(request["url"])
    deadline = time.monotonic() + 12

    def remaining():
        delay = deadline - time.monotonic()
        if delay <= 0:
            raise TimeoutError
        return delay

    family, socktype, proto, _, addr = _endpoint(url.hostname)
    tls = ssl.create_default_context()
    with socket.socket(family, socktype, proto) as sock:
        sock.settimeout(remaining())
        sock.connect(addr)
        sock.settimeout(remaining())
        with tls.wrap_socket(sock, server_hostname=url.hostname) as stream:
            conn = http.client.HTTPSConnection(url.hostname, context=tls)
            conn.auto_open = False
            conn.sock = stream
            try:
                authorize()
                stream.settimeout(remaining())
                conn.request(
                    request["method"],
                    url.path,
                    request.get("data"),
                    {**request["header"], "Connection": "close", "Accept": "application/json"},
                )
                stream.settimeout(remaining())
                with conn.getresponse() as response:
                    if not 200 <= response.status < 300:
                        return {"status_code": response.status}
                    limit = 1024 * 1024 if request["method"] == "GET" else 128 * 1024
                    if response.length is not None and response.length > limit:
                        raise ValueError
                    raw = bytearray()
                    while not response.isclosed() and len(raw) <= limit:
                        stream.settimeout(remaining())
                        piece = response.read1(min(65536, limit + 1 - len(raw)))
                        if not piece:
                            break
                        raw.extend(piece)
                    if len(raw) > limit or response.length:
                        raise ValueError
                    return {"status_code": response.status, "body": raw.decode("utf-8")}
            finally:
                conn.close()


def exchange(request, authorize, *, before_send=None):
    if not _CHECKS.acquire(blocking=False):
        raise BlockingIOError
    try:
        authorize()
        return _request(request, before_send or authorize)
    finally:
        _CHECKS.release()


class UnsupportedEndpoint(ValueError):
    """The panel selected a route outside the fixed list of direct checks."""


def _target(method, url, *, deck=False):
    # Compare the entire URL. No normalization, query, redirect parameter,
    # alternate port, user info, path escaping or browser-selected hostname.
    if not isinstance(url, str):
        raise ValueError
    if deck:
        for base in (GLM, GLM_GLOBAL):
            if method == "GET" and url == base + "/models":
                return "models"
            if method == "POST" and url == base + "/chat/completions":
                return "chat"
        if method == "POST" and url == DEEPSEEK_RESPONSES + "/responses":
            return "responses"
    for host in _CHAT_HOSTS:
        for base in (f"https://{host}", f"https://{host}:443"):
            if method == "GET" and url in (base + "/models", base + "/v1/models"):
                return "models"
            if method == "POST" and url in (
                base + "/chat/completions",
                base + "/v1/chat/completions",
            ):
                return "chat"
            if (
                method == "POST"
                and host in ("api.openai.com", "api.x.ai")
                and url == base + "/v1/responses"
            ):
                return "responses"
    if method == "GET" and url == "https://api.anthropic.com/v1/models":
        return "claude-models"
    if method == "POST" and url == "https://api.anthropic.com/v1/messages":
        return "claude"
    if method == "GET" and url == "https://generativelanguage.googleapis.com/v1beta/models":
        return "gemini-models"
    if method == "POST" and re.fullmatch(
        r"https://generativelanguage\.googleapis\.com/v1beta/models/[A-Za-z0-9][A-Za-z0-9._-]{0,127}:generateContent",
        url,
    ):
        return "gemini"
    raise UnsupportedEndpoint


def _sample(kind, data):
    if not isinstance(data, dict):
        raise ValueError
    if kind == "gemini":
        fixed = {
            "contents": [{"parts": [{"text": "Hi"}]}],
            "generationConfig": {"maxOutputTokens": 8},
        }
    else:
        model = data.get("model")
        if not isinstance(model, str) or not _MODELS.fullmatch(model):
            raise ValueError
        if kind == "chat":
            limit = "max_completion_tokens" if "max_completion_tokens" in data else "max_tokens"
            fixed = {"model": model, "messages": _HI, "stream": False, limit: 5}
        elif kind == "responses":
            fixed = {"model": model, "input": "Hi", "stream": False}
        elif kind == "claude":
            fixed = {"model": model, "max_tokens": 8, "messages": _HI}
        else:
            raise ValueError
    if json.dumps(data, sort_keys=True) != json.dumps(fixed, sort_keys=True):
        raise ValueError
    if kind == "responses":
        fixed.update(max_output_tokens=16, store=False)
    return json.dumps(fixed, separators=(",", ":"))


def prepare(call, management_secret, parse, *, deck=False):
    """Use only an explicit form key. Never resolve a CPA credential or a proxy."""
    method, url = call.get("method"), call.get("url")
    kind = _target(method, url, deck=deck)
    expected = {"method", "url", "header"}
    if method == "POST":
        expected.add("data")
    if set(call) != expected or not isinstance(call["header"], dict):
        raise ValueError
    supplied = call["header"]
    fields = {k.lower(): v for k, v in supplied.items()}
    headers = {"Content-Type": "application/json"} if method == "POST" else {}
    if kind.startswith("claude"):
        key = fields.get("x-api-key")
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    elif kind.startswith("gemini"):
        key = fields.get("x-goog-api-key")
        headers["x-goog-api-key"] = key
    else:
        bearer = fields.get("authorization")
        if not isinstance(bearer, str) or not bearer.startswith("Bearer "):
            raise ValueError
        key = bearer[7:]
        headers["Authorization"] = bearer
    if (
        len(fields) != len(supplied)
        or fields != {k.lower(): v for k, v in headers.items()}
        or not isinstance(key, str)
        or not _TOKEN.fullmatch(key)
        or key in (management_secret, "ops-portal-session")
    ):
        raise ValueError
    body = {"method": method, "url": url, "header": headers}
    if method == "POST":
        if not isinstance(call["data"], str):
            raise ValueError
        body["data"] = _sample(kind, parse(call["data"].encode()))
    return kind, key, body


def _items(value):
    if not isinstance(value, list) or not value or not all(isinstance(v, dict) for v in value):
        raise ValueError
    return value


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def sample_received(kind, payload):
    """Require a text sample from the fixed prompt, not just an HTTP success."""
    if payload.get("status", "completed") != "completed" or payload.get("incomplete_details"):
        return False
    if kind == "responses":
        messages = []
        for item in _items(payload.get("output")):
            if item.get("status", "completed") != "completed":
                return False
            if item.get("type") == "reasoning":
                continue
            if item.get("type") != "message" or item.get("role", "assistant") != "assistant":
                return False
            messages.extend(_items(item.get("content")))
        return not any(m.get("type") == "refusal" for m in messages) and any(
            m.get("type") == "output_text" and _text(m.get("text")) for m in messages
        )
    if kind == "chat":
        for item in _items(payload.get("choices")):
            message = item.get("message", {})
            if (
                not isinstance(message, dict)
                or message.get("role", "assistant") != "assistant"
                or message.get("refusal")
                or item.get("finish_reason", "stop") not in ("stop", "length")
                or not _text(message.get("content", item.get("text")))
            ):
                return False
        return True
    if kind == "claude":
        return payload.get("stop_reason", "end_turn") in ("end_turn", "max_tokens") and any(
            block.get("type") == "text" and _text(block.get("text"))
            for block in _items(payload.get("content"))
        )
    if kind == "gemini":
        for candidate in _items(payload.get("candidates")):
            content = candidate.get("content")
            if (
                candidate.get("finishReason", "STOP") not in ("STOP", "MAX_TOKENS")
                or not isinstance(content, dict)
                or not any(
                    not part.get("thought") and _text(part.get("text"))
                    for part in _items(content.get("parts"))
                )
            ):
                return False
        return True
    return False


def valid_envelope(payload):
    return (
        isinstance(payload, dict) and payload.get("error") is None and not reports_failure(payload)
    )


def catalog_ids(payload, *, limit=None):
    """Accept a valid empty pool, but never a failed or malformed catalog."""
    if not valid_envelope(payload) or not isinstance(payload.get("data"), list):
        return None
    if limit is not None and len(payload["data"]) > limit:
        return None
    ids = []
    for row in payload["data"]:
        name = row.get("id") if isinstance(row, dict) else None
        if not isinstance(name, str) or not name.strip():
            return None
        ids.append(name)
    return ids


def result(kind, envelope, secrets, parse):
    """CPAMC needs model IDs or the test outcome, never headers or generated text."""
    status = envelope.get("status_code") if isinstance(envelope, dict) else None
    if type(status) is not int or not (200 <= status < 300 or 400 <= status < 600):
        raise ValueError
    result = {"status_code": status, "header": {}, "body": {}}
    if status >= 400:
        result["body"] = {"error": "Provider returned HTTP " + str(status)}
        return result
    payload = envelope.get("body")
    if isinstance(payload, str):
        payload = parse(payload.encode())
    if not valid_envelope(payload):
        raise ValueError
    if kind.endswith("models"):
        field, identifier = ("models", "name") if kind == "gemini-models" else ("data", "id")
        rows = payload.get(field)
        if not isinstance(rows, list) or len(rows) > 4096:
            raise ValueError
        values = []
        for item in rows:
            name = item.get(identifier) if isinstance(item, dict) else None
            if (
                not isinstance(name, str)
                or not _MODELS.fullmatch(name)
                or any(k in name for k in secrets)
            ):
                raise ValueError
            values.append({identifier: name})
        result["body"] = {field: values}
    elif not sample_received(kind, payload):
        raise ValueError
    return result
