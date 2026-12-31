"""Refresh the active native Billing reference catalogs once; never reprice a ledger."""

import datetime as dt
import http.client
import json
import os
import re
import signal
import stat
import time
import urllib.parse
from functools import partial
from pathlib import Path

from ..billing_compat import BillingAPI
from ..config import ConfigError
from ..cpa_api import BILLING, BILLING_CONFIG, KEYS, PLUGINS, active_billing, read_reply
from . import provider_checks
from .pool_registry import active_pools
from .maintenance import Rejected
from .settings import current

POOLS = tuple((pool["slug"], pool["port"]) for pool in active_pools())
if not POOLS:
    raise RuntimeError("no_active_pools")
POOL_PORTS = frozenset(port for _, port in POOLS)
MEDIA_RATES = tuple(
    f"{kind}_{part}_per_1m"
    for kind in ("image", "audio")
    for part in ("input", "cache_read", "output")
)
PRICES = BILLING + "/prices"
BASE = PRICES + "/reference"
SOURCE_URL = current().site.price_source
LOCK_PATH = current().paths.price_lock
MAX_BODY = 128 * 1024
TOTAL_SECONDS = 195
MAX_MODELS = 512
OFFICIAL_PROVIDERS = (
    (("glm-",), ("zai", "zhipuai")),
    (("deepseek-",), ("deepseek", "deepseek-ai")),
    (("kimi-",), ("moonshotai", "kimi", "moonshot")),
)


class RefreshError(Exception):
    pass


def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def safe_error(error):
    # HTTP and file errors can contain arbitrary response bytes, paths or credentials.
    # The separate reason field already identifies locally classified failures.
    name = type(error).__name__
    if isinstance(error, OSError) and type(error.errno) is int:
        return f"{name}: errno {error.errno}"
    if isinstance(error, json.JSONDecodeError):
        return f"{name}: line {error.lineno}, column {error.colno}"
    return name


def timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})", value
    ):
        raise RefreshError("invalid_timestamp")
    value = re.sub(r"\.(\d{1,9})(?=Z|[+-])", lambda match: "." + (match[1] + "000000")[:6], value)
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def credential(port):
    if port not in POOL_PORTS:
        raise RefreshError("invalid_pool")
    path = Path(current().paths.keeper_root) / f"cpa-usage-keeper-{port}" / ".env"
    for parent in path.parents:
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise RefreshError("unsafe_credential_parent")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != 0
            or info.st_mode & 0o077
            or info.st_size > 64 * 1024
        ):
            raise RefreshError("unsafe_credential_file")
        raw = os.read(fd, 64 * 1024 + 1)
        if len(raw) > 64 * 1024:
            raise RefreshError("credential_file_too_large")
    finally:
        os.close(fd)
    values = []
    for line in raw.decode("utf-8").splitlines():
        name, separator, value = line.strip().partition("=")
        if separator and name == "CPA_MANAGEMENT_KEY":
            values.append(value.strip().strip("'\""))
    if (
        len(values) != 1
        or not values[0]
        or len(values[0]) > 4096
        or any(char in values[0] for char in "\r\n\0")
    ):
        raise RefreshError("invalid_management_credential")
    return values[0]


def _observe(billing, plugin):
    try:
        return billing.observe(plugin)
    except ConfigError:
        raise RefreshError("billing_routes_unavailable") from None


def _target(billing, method, route):
    if billing is None:
        raise RefreshError("billing_routes_unavailable")
    path, separator, query = route.removeprefix(BILLING).partition("?")
    try:
        scoped, headers = billing.request(method, path)
    except ConfigError:
        raise RefreshError("billing_routes_unavailable") from None
    return scoped + separator + query, headers


def request(port, method, route, secret, *, billing=None):
    if (
        port not in POOL_PORTS
        or (method, route) not in (("GET", BASE + "/status"), ("POST", BASE + "/refresh"))
        or not isinstance(secret, str)
        or not secret
        or any(char in secret for char in "\r\n\0")
    ):
        raise RefreshError("invalid_request_scope")
    route, extra = _target(billing, method, route)
    connection = http.client.HTTPConnection(
        "127.0.0.1", port, timeout=45 if method == "POST" else 8
    )
    try:
        connection.request(
            method,
            route,
            body=b"" if method == "POST" else None,
            headers={
                "Authorization": "Bearer " + secret,
                "Content-Type": "application/json",
                **extra,
            },
        )
        response = connection.getresponse()
        raw = read_reply(response, MAX_BODY)
        if response.status != 200:
            raise RefreshError("native_http_" + str(response.status))
        if len(raw) > MAX_BODY:
            raise RefreshError("native_response_too_large")
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise RefreshError("invalid_native_response")
        return value
    finally:
        connection.close()


def metadata(value, *, usable=False, before_refresh=False):
    if not isinstance(value, dict):
        raise RefreshError("invalid_reference_metadata")
    if value.get("source_url") not in (None, "", SOURCE_URL):
        raise RefreshError("unexpected_reference_source")
    if (
        type(value.get("version")) is not int
        or value["version"] < 0
        or type(value.get("model_count")) is not int
        or value["model_count"] < 0
        or type(value.get("usable")) is not bool
        or type(value.get("refreshing")) is not bool
        or type(value.get("consecutive_failures")) is not int
        or value["consecutive_failures"] < 0
    ):
        raise RefreshError("invalid_reference_metadata")
    # Schema migrations 28/31 invalidate the hash to force a fresh parse.
    # Only the pre-refresh snapshot may carry this sentinel.
    digest = value.get("content_hash")
    reparsing = before_refresh and not usable and digest == ""
    if value["usable"] and (
        value.get("source_url") != SOURCE_URL
        or value["version"] < 1
        or value["model_count"] < 1
        or not isinstance(digest, str)
        or not reparsing
        and not re.fullmatch("[0-9a-f]{64}", digest)
    ):
        raise RefreshError("invalid_reference_catalog")
    if usable and (
        not value["usable"]
        or value["refreshing"]
        or value.get("last_error")
        or value["consecutive_failures"] != 0
    ):
        raise RefreshError("reference_refresh_not_healthy")
    safe = {
        name: value[name]
        for name in ("version", "model_count", "usable", "refreshing", "consecutive_failures")
    }
    if value["usable"]:
        safe["content_hash"] = value["content_hash"]
    for name in ("fetched_at", "last_attempt_at", "retry_after"):
        if value.get(name):
            timestamp(value[name])
            safe[name] = value[name]
    safe["has_error"] = bool(value.get("last_error"))
    return safe


def model_tail(value):
    return str(value or "").strip().rsplit("/", 1)[-1].casefold()


def preferred_providers(model):
    normalized = str(model or "").strip().casefold()
    for prefixes, providers in OFFICIAL_PROVIDERS:
        if normalized.startswith(prefixes):
            return providers
    return ()


def numeric_rate(value):
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and value >= 0
        and value != float("inf")
    )


def price_rates(row):
    if not isinstance(row, dict):
        raise RefreshError("invalid_price_row")
    required = ("input_per_1m", "output_per_1m")
    if not all(numeric_rate(row.get(name)) for name in required):
        raise RefreshError("invalid_price_rates")
    for name in ("cache_read_per_1m", "cache_write_per_1m", *MEDIA_RATES):
        if row.get(name) is not None and not numeric_rate(row.get(name)):
            raise RefreshError("invalid_price_rates")
    long_context = row.get("long_context")
    if long_context is not None:
        if (
            not isinstance(long_context, dict)
            or type(long_context.get("threshold_input_tokens")) is not int
            or long_context["threshold_input_tokens"] < 0
        ):
            raise RefreshError("invalid_long_context_price")
        prices = {
            key: long_context.get(key)
            for key in (
                "input_per_1m",
                "output_per_1m",
                "cache_read_per_1m",
                "cache_write_per_1m",
            )
        }
        if not all(numeric_rate(prices[key]) for key in ("input_per_1m", "output_per_1m")):
            raise RefreshError("invalid_long_context_price")
        if any(
            prices[key] is not None and not numeric_rate(prices[key])
            for key in ("cache_read_per_1m", "cache_write_per_1m")
        ):
            raise RefreshError("invalid_long_context_price")
    return {
        name: row.get(name)
        for name in (
            "input_per_1m",
            "output_per_1m",
            "cache_read_per_1m",
            "cache_write_per_1m",
            *MEDIA_RATES,
        )
        if row.get(name) is not None
    } | ({"long_context": long_context} if isinstance(long_context, dict) else {})


def official_usd_price(model, rows):
    providers = preferred_providers(model)
    if not providers:
        raise RefreshError("unsupported_custom_price_family")
    tail = model_tail(model)
    for provider in providers:
        candidates = [
            row
            for row in rows
            if isinstance(row, dict)
            and str(row.get("provider_id") or "").casefold() == provider
            and model_tail(row.get("model_id")) == tail
            and row.get("input_per_1m") is not None
        ]
        if not candidates:
            continue
        # The native reference feed omits currency for its documented USD rates.
        if any(row.get("currency", "USD") != "USD" for row in candidates):
            raise RefreshError("unexpected_reference_currency")
        rates = price_rates(candidates[0])
        if any(price_rates(row) != rates for row in candidates[1:]):
            raise RefreshError("official_USD_price_ambiguous")
        return rates
    raise RefreshError("official_USD_price_unavailable")


def price_request(port, method, route, secret, body=None, *, billing=None):
    parsed = urllib.parse.urlsplit(route)
    allowed = (
        (
            method == "GET"
            and route
            in (
                KEYS,
                "/v1/models",
                PLUGINS,
                BILLING_CONFIG,
            )
        )
        or (
            method == "GET"
            and not parsed.scheme
            and not parsed.netloc
            and not parsed.fragment
            and parsed.path in (PRICES, BASE)
        )
        or (method == "PUT" and route == PRICES)
    )
    if (
        port not in POOL_PORTS
        or not allowed
        or not isinstance(secret, str)
        or not secret
        or any(char in secret for char in "\r\n\0")
    ):
        raise RefreshError("invalid_price_request_scope")
    headers = {"Authorization": "Bearer " + secret}
    if parsed.path in (PRICES, BASE):
        route, extra = _target(billing, method, route)
        headers.update(extra)
    if route == "/v1/models":
        # Price coverage must include models omitted by the first key's routing rules.
        headers["X-CPA-Key-Billing-Models"] = "all"
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, ensure_ascii=True, allow_nan=False).encode("utf-8")
    attempts = 6 if method == "GET" else 1
    last_status = None
    for attempt in range(attempts):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        try:
            connection.request(method, route, body=data, headers=headers)
            response = connection.getresponse()
            raw = read_reply(response, 2 * 1024 * 1024)
            last_status = response.status
            if response.status in (404, 503) and method == "GET" and attempt + 1 < attempts:
                time.sleep(0.5)
                continue
            if response.status != 200:
                raise RefreshError("price_http_{}:{}".format(response.status, parsed.path))
            if len(raw) > 2 * 1024 * 1024:
                raise RefreshError("price_response_too_large")
            value = json.loads(raw)
            if not isinstance(value, (dict, list)):
                raise RefreshError("invalid_price_response")
            return value
        finally:
            connection.close()
    raise RefreshError("price_http_{}".format(last_status))


def _bind(port, secret, billing):
    plugin = active_billing(price_request(port, "GET", PLUGINS, secret))
    return _observe(billing or BillingAPI(), plugin)


def unpriced_guard(port, secret, requester, *, billing=None):
    # Check the running plugin, not just the YAML defaults.
    plugin = active_billing(requester(port, "GET", PLUGINS, secret))
    if plugin is None:
        return False
    if billing is not None:
        _observe(billing, plugin)
    config = requester(port, "GET", BILLING_CONFIG, secret)
    return isinstance(config, dict) and config.get("allow_unpriced_models") is False


def check_coverage(models, prices, result, guard):
    """Only an explicit empty native price behind an active block is informational."""
    by_model = {}
    issues = set()
    for row in prices:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("model_id"), str)
            or not row["model_id"].strip()
        ):
            issues.add("invalid_price_row")
            continue
        model = row["model_id"]
        key = model.casefold()
        if key in by_model:
            issues.add("duplicate_price_row")
        by_model[key] = row
        source, currency = row.get("source"), row.get("currency")
        if currency not in ("USD", None, ""):
            result["nonUsdModels"].append(model)
            issues.add("unexpected_currency")
        if source == "none" and currency in (None, ""):
            continue
        if source not in ("custom", "builtin", "reference") or currency != "USD":
            issues.add("invalid_price_or_currency")
            continue
        try:
            price_rates(row)
        except RefreshError as exc:
            issues.add(str(exc))
    for model in models:
        row = by_model.get(model.casefold())
        if row is None:
            issues.add("price_readback_missing")
        elif row.get("source") == "none":
            try:
                rates = price_rates(row)
            except RefreshError as exc:
                issues.add(str(exc))
                continue
            if (
                row.get("currency") not in (None, "")
                or row.get("in_models") is not True
                or any(rates.values())
            ):
                issues.add("invalid_empty_price")
            else:
                result["unpricedModels"].append(model)
    if result["unpricedModels"]:
        try:
            result["unpricedProtected"] = guard() is True
        except Exception:
            result["unpricedProtected"] = False
            issues.add("unpriced_guard_unverified")
        if not result["unpricedProtected"]:
            issues.add("unpriced_not_protected")
    if issues:
        result.update(status="incomplete", reason=",".join(sorted(issues)))
    else:
        result["status"] = "protected_pending" if result["unpricedModels"] else "passed"
    return result


def sync_usd_prices(
    port,
    *,
    catalog_ok,
    requester=None,
    read_credential=credential,
    allow_overrides=True,
    billing=None,
):
    result = {
        "port": port,
        "status": "incomplete",
        "customPrices": 0,
        "usdOverridesUpdated": 0,
        "advertisedModels": 0,
        "unpricedModels": [],
        "nonUsdModels": [],
    }
    secret = read_credential(port)
    if requester is None:
        billing = _bind(port, secret, billing)
        requester = partial(price_request, billing=billing)

    def guard():
        return unpriced_guard(port, secret, requester, billing=billing)

    custom_route = PRICES + "?include_custom=true"
    custom_rows = requester(port, "GET", custom_route, secret)
    if not isinstance(custom_rows, list):
        raise RefreshError("invalid_custom_price_list")
    custom = [row for row in custom_rows if isinstance(row, dict) and row.get("source") == "custom"]
    result["customPrices"] = len(custom)
    keys = requester(port, "GET", KEYS, secret)
    if not isinstance(keys, list) or any(
        not isinstance(k, str) or not k.strip() or any(c in k for c in "\r\n\0") for k in keys
    ):
        raise RefreshError("invalid_caller_key_list")
    if not keys:
        raise RefreshError("caller_key_unavailable")
    catalog = requester(port, "GET", "/v1/models", keys[0])
    ids = provider_checks.catalog_ids(catalog, limit=MAX_MODELS)
    if ids is None:
        raise RefreshError("invalid_model_catalog")
    models = list(dict.fromkeys(ids))
    result["advertisedModels"] = len(models)
    if models:
        query = urllib.parse.urlencode(
            [("model", model) for model in models] + [("include_custom", "true")]
        )
        prices = requester(port, "GET", PRICES + "?" + query, secret)
    else:
        prices = custom_rows
    if not isinstance(prices, list):
        raise RefreshError("invalid_model_price_list")
    check_coverage(models, prices, result, guard)
    # Retain coverage and pending items even when a catalog or override fails.
    names = [row.get("model_id") for row in custom]
    if (
        any(not isinstance(row, dict) for row in custom_rows)
        or any(not isinstance(name, str) or not name.strip() for name in names)
        or len({name.casefold() for name in names}) != len(names)
    ):
        result.update(status="incomplete", reason="invalid_custom_price_list")
        return result
    bad_currency = [row["model_id"] for row in custom if row.get("currency") != "USD"]
    if bad_currency:
        result["nonUsdModels"] = list(dict.fromkeys(result["nonUsdModels"] + bad_currency))
        result.update(status="incomplete", reason="unexpected_custom_currency")
    if not allow_overrides:
        if not guard():
            result.update(status="incomplete", reason="unpriced_not_protected")
        return result
    if not catalog_ok or result["status"] == "incomplete" or not custom:
        return result

    # Validate the full change set before the first PUT. A failed PUT can have
    # committed, so report an unknown count until a separate GET confirms it.
    updates = {}
    try:
        for row in custom:
            model = row["model_id"]
            current = price_rates(row)
            if not preferred_providers(model):
                continue
            query = urllib.parse.urlencode({"q": model, "limit": "50"})
            refs = requester(port, "GET", BASE + "?" + query, secret)
            if not isinstance(refs, dict) or not isinstance(refs.get("prices"), list):
                raise RefreshError("invalid_reference_price_search")
            desired = official_usd_price(model, refs["prices"])
            # Native PUT replaces the entire record. Media overrides are managed
            # separately from the text rates (audio also depends on host support).
            for name in MEDIA_RATES:
                if name in current:
                    desired[name] = current[name]
                else:
                    desired.pop(name, None)
            if current != desired:
                updates[model] = desired
        if not updates:
            return result

        def verify_price(row, model, failure):
            if not isinstance(row, dict) or row.get("model_id") != model:
                raise RefreshError(failure)
            if row.get("currency") != "USD":
                result["nonUsdModels"].append(model)
                raise RefreshError(failure)
            if price_rates(row) != updates[model]:
                raise RefreshError(failure)

        result["usdOverridesUpdated"] = None
        for model, desired in updates.items():
            body = {"model_id": model, "currency": "USD", **desired}
            response = requester(port, "PUT", PRICES, secret, body)
            stored = response.get("price") if isinstance(response, dict) else None
            verify_price(stored, model, "usd_price_write_mismatch")
        saved = requester(port, "GET", custom_route, secret)
        if not isinstance(saved, list):
            raise RefreshError("invalid_custom_price_list")
        for model in updates:
            found = [r for r in saved if isinstance(r, dict) and r.get("model_id") == model]
            if len(found) != 1 or found[0].get("source") != "custom":
                raise RefreshError("usd_price_readback_mismatch")
            verify_price(found[0], model, "usd_price_readback_mismatch")
        result["usdOverridesUpdated"] = len(updates)
    except Exception as error:
        if isinstance(error, RefreshError) and str(error) == "unexpected_reference_currency":
            result["nonUsdModels"].append(model)
        result.update(
            status="incomplete",
            errorClass=type(error).__name__,
            reason=str(error) if isinstance(error, RefreshError) else "price_sync_failed",
        )
    return result


def refresh_pool(
    slug,
    port,
    *,
    requester=None,
    read_credential=credential,
    now=utcnow,
    only_if_needed=False,
    billing=None,
):
    result = {"pool": slug, "status": "incomplete", "refreshAttempts": 0}
    secret = read_credential(port)
    if requester is None:
        billing = _bind(port, secret, billing)
        requester = partial(request, billing=billing)
    before = requester(port, "GET", BASE + "/status", secret).get("metadata")
    result["before"] = metadata(before, before_refresh=True)
    if (
        only_if_needed
        and before["usable"]
        and before["content_hash"]
        and not before["refreshing"]
        and not before.get("last_error")
        and not before["consecutive_failures"]
        and before.get("fetched_at")
        and before.get("last_attempt_at")
    ):
        result.update(status="passed", changed=False)
        return result
    started = now()
    if before["refreshing"]:
        result["reason"] = "native_refresh_in_progress"
        return result
    if before.get("retry_after") and timestamp(before["retry_after"]) > started:
        result["reason"] = "native_backoff_active"
        return result
    if billing is not None:
        _target(billing, "POST", BASE + "/refresh")
    result["refreshAttempts"] = 1
    refreshed = None
    try:
        refreshed = requester(port, "POST", BASE + "/refresh", secret)
    except Rejected:
        raise
    except Exception as error:
        result["reason"] = (
            "refresh_result_unknown"
            if isinstance(error, (TimeoutError, OSError))
            else str(error)
            if isinstance(error, RefreshError)
            else "refresh_failed"
        )
    try:
        after = requester(port, "GET", BASE + "/status", secret).get("metadata")
        result["after"] = metadata(after)
    except Exception:
        result["reason"] = result.get("reason", "reference_readback_failed")
        return result
    if refreshed is None:
        return result
    accepted = refreshed.get("metadata")
    metadata(accepted, usable=True)
    metadata(after, usable=True)
    if (
        type(refreshed.get("changed")) is not bool
        or timestamp(accepted.get("fetched_at")) < started
        or timestamp(after.get("fetched_at")) < timestamp(accepted["fetched_at"])
        or timestamp(after.get("last_attempt_at")) < started
        or after["version"] != accepted["version"]
        or after["model_count"] != accepted["model_count"]
        or after.get("content_hash") != accepted.get("content_hash")
    ):
        result["reason"] = "reference_readback_mismatch"
        return result
    result.update(status="passed", changed=refreshed["changed"])
    return result


def reference_only(authorize, on_row=None):
    """Use the native catalog and read back current model coverage. Never PUT a custom rate."""

    sessions = {}

    def fetch(slug, port):
        authorize()
        secret = credential(port)
        billing = sessions[port] = BillingAPI()
        if not unpriced_guard(port, secret, price_request, billing=billing):
            raise RefreshError("unpriced_not_protected")

        def guarded(port, method, route, secret):
            if method == "POST":
                authorize()
            return request(port, method, route, secret, billing=billing)

        return refresh_pool(
            slug, port, requester=guarded, read_credential=lambda _: secret, billing=billing
        )

    def readback(port, *, catalog_ok):
        return sync_usd_prices(
            port,
            catalog_ok=catalog_ok,
            billing=sessions.get(port),
            read_credential=credential,
            allow_overrides=False,
        )

    return run_once(refresher=fetch, price_sync=readback, on_row=on_row)


def run_once(*, refresher=None, price_sync=None, on_row=None):
    result = {
        "status": "incomplete",
        "startedAt": utcnow().isoformat(),
        "scope": "daily-native-billing-reference-prices",
        "pools": [],
        "ledgerRepricing": False,
        "configurationWrites": 0,
        "keyMutations": 0,
        "budgetMutations": 0,
        "inferenceCalls": 0,
        "serviceRestarts": 0,
        "automaticRetries": 0,
    }
    for slug, port in POOLS:
        # A plugin reload between the reference update and coverage checks
        # must never authorize custom price writes to a different generation.
        billing = BillingAPI()
        try:
            row = (
                refresher(slug, port)
                if refresher is not None
                else refresh_pool(slug, port, billing=billing)
            )
        except Rejected:
            raise
        except Exception as error:
            row = {
                "pool": slug,
                "status": "incomplete",
                "reason": str(error) if isinstance(error, RefreshError) else "pool_refresh_failed",
            }
        row["refreshStatus"] = row["status"]
        try:
            catalog_ok = row["refreshStatus"] == "passed"
            prices = (
                price_sync(port, catalog_ok=catalog_ok)
                if price_sync is not None
                else sync_usd_prices(port, catalog_ok=catalog_ok, billing=billing)
            )
            if not isinstance(prices, dict):
                raise RefreshError("invalid_price_sync_result")
            row["priceSync"] = prices
            protected = (
                prices.get("status") == "protected_pending"
                and prices.get("unpricedProtected") is True
                and bool(prices.get("unpricedModels"))
                and not prices.get("nonUsdModels")
            )
            if prices.get("status") != "passed" and not protected:
                row["status"] = "incomplete"
        except Exception as error:
            row["status"] = "incomplete"
            row["priceSync"] = {
                "status": "incomplete",
                "errorClass": type(error).__name__,
                "diagnostic": safe_error(error),
                "reason": (str(error) if isinstance(error, RefreshError) else "price_sync_failed"),
            }
        result["pools"].append(row)
        if on_row:
            on_row(row)
    verified_write_counts = [row["priceSync"].get("usdOverridesUpdated") for row in result["pools"]]
    # A sync error can follow a PUT, so a missing count makes the total unknown.
    result["customPriceWrites"] = (
        None if None in verified_write_counts else sum(verified_write_counts)
    )
    result["status"] = (
        "passed" if all(row["status"] == "passed" for row in result["pools"]) else "incomplete"
    )
    result["finishedAt"] = utcnow().isoformat()
    return result


def main():
    import fcntl

    if os.geteuid() != 0:
        raise RefreshError("root_required")
    descriptor = os.open(LOCK_PATH, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
            raise RefreshError("unsafe_lock_file")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({"status": "incomplete", "reason": "already_running"}))
            return 75

        def deadline(signum, frame):
            raise SystemExit("daily_price_refresh_deadline")

        signal.signal(signal.SIGALRM, deadline)
        signal.alarm(TOTAL_SECONDS)
        started = time.monotonic()
        try:
            result = run_once()
        finally:
            signal.alarm(0)
        result["seconds"] = round(time.monotonic() - started, 3)
        print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
        return 0 if result["status"] == "passed" else 1
    finally:
        os.close(descriptor)
