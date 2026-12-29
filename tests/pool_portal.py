"""Route a synthetic portal origin to the same managed HTTP handler as unit tests."""

from contextlib import contextmanager
from dataclasses import replace
import http.client
import json
from unittest.mock import patch

from cpa_deck.assets import asset_bytes
import unittest
from urllib.parse import urlsplit

from . import test_managed as fixture
from .pool_tools import PoolTools


# Simulate the already-deployed exact static locations. Every document and
# subresource still needs the real server's decision for its nginx scope.
_SHELL = ("styles.css", "workspace.css", "portal-workspace.css")
_STATIC = {
    "/ops/pools/": ("any", "pool-select.html"),
    **{"/ops/pools/" + name: ("any", name) for name in (*_SHELL, "pool-select.js")},
    "/ops/": ("global", "index.html"),
    **{
        "/ops/" + name: ("global", name)
        for name in (
            *_SHELL,
            "fullname-forms.css",
            "app.js",
            "members.js",
            "workspace.js",
            "admins.js",
            "admins.css",
        )
    },
}
_STATIC.update(
    {
        path.replace("/ops/pools/", "/pools/").replace("/ops/", "/admin/"): row
        for path, row in _STATIC.items()
    }
)
for _slug in ("spruce", "ocean"):
    for _asset in ("", *_SHELL, "fullname-forms.css", "app.js", "members.js", "workspace.js"):
        _STATIC[f"/pools/{_slug}/{_asset}"] = ("workspace:" + _slug, _asset or "index.html")
_TYPES = {"html": "text/html", "js": "application/javascript", "css": "text/css"}


@contextmanager
def managed_site():
    fixture.setUpModule()
    try:
        fixture.AccessTests.setUpClass()
        try:
            yield
        finally:
            fixture.AccessTests.tearDownClass()
    finally:
        unittest.doModuleCleanups()


def signed_page(browser, test, actor, calls, failures):
    """Start an isolated browser with a signed identity on this test's roster."""
    headers = test.headers(actor)
    page = browser.new_page(
        viewport={"width": 1100, "height": 860},
        service_workers="block",
        locale="zh-CN",
        reduced_motion="reduce",
    )
    page.set_default_timeout(5000)
    page.on("pageerror", lambda e: failures.append(str(e)[:130]))

    def route_request(route):
        req = route.request
        url = urlsplit(req.url)
        if url.scheme != "https" or url.netloc != headers["Host"]:
            failures.append("Unexpected external request")
            return route.abort()
        path = url.path
        upstream = {"/": "/portal-home", "/account/": "/ops-api/account-security"}.get(path, path)
        target = upstream + ("?" + url.query if url.query else "")
        conn = http.client.HTTPConnection("127.0.0.1", test.app.server_port, timeout=4)
        outgoing = {k: v for k, v in headers.items() if k != "Origin"}
        if path.startswith("/ops-pool-api/"):
            outgoing["X-Ops-Pool"] = path.split("/")[2]
        if path in _STATIC:
            outgoing["X-Ops-Portal-Scope"], asset = _STATIC[path]
            target = "/portal-authorize"
        for field in ("origin", "content-type", "sec-fetch-site"):
            if field in req.headers:
                outgoing[field] = req.headers[field]
        try:
            conn.request(req.method, target, body=req.post_data_buffer, headers=outgoing)
            reply = conn.getresponse()
            data = reply.read()
            response = {
                k: v
                for k, v in reply.getheaders()
                if k.lower() not in ("server", "date", "connection", "content-length")
            }
            if path in _STATIC and reply.status == 204:
                calls.append((req.method, path, 200))
                mime = _TYPES[asset.rsplit(".", 1)[1]]
                policy = response.get("X-Deck-Page-Policy")
                page_headers = {}
                if policy and mime == "text/html" and not path.startswith("/ops/"):
                    page_headers["Content-Security-Policy"] = policy
                return route.fulfill(
                    content_type=mime + "; charset=utf-8",
                    headers=page_headers,
                    body=asset_bytes("internal", asset),
                )
            calls.append((req.method, path, reply.status))
            return route.fulfill(status=reply.status, headers=response, body=data)
        finally:
            conn.close()

    page.route("**/*", route_request)
    return page


@contextmanager
def portal(browser, actor="single", english=False, *, issuance=False):
    test = fixture.AccessTests()
    try:
        test.setUp()
        mock = test._issuance_site() if issuance else None
        calls, failures = [], []
        page = signed_page(browser, test, actor, calls, failures)
        origin = "https://" + test.headers(actor)["Host"]
        address = origin + "/ops-pool-api/spruce/workspace/" + ("?lang=en" if english else "")
        with (
            PoolTools().running(fixture.server, issuance=issuance) as api,
            patch.object(fixture.server, "F", replace(fixture.server.F, banked_reset=True)),
            patch.object(fixture.server, "reset_client") as reset,
        ):
            api.cpa = mock
            reset.return_value.rows.side_effect = lambda: {"b" * 64: {"autoPaused": False}}
            try:
                yield page, address, test, api, calls, failures
            finally:
                page.close()
    finally:
        test.doCleanups()


@contextmanager
def roster(test):
    """Use the actual roster validation and batch write with a disposable destination."""
    from cpa_deck.managed import portal_admin_roster as service

    writes = []
    for row in test.accounts.values():
        row.update(alias=row["identity"], fullname=row["identity"])
    test.restrict("single")
    test.restrict("multi", "models", "guard")

    def read():
        return json.dumps(test.document).encode(), json.loads(json.dumps(test.accounts))

    def write(previous, accounts):
        assert read()[0] == previous
        test.accounts.clear()
        test.accounts.update(accounts)
        writes.append(1)

    with (
        patch.object(service, "read_roster", side_effect=read),
        patch.object(service, "apply_change", side_effect=service.execute),
        patch.object(service, "write_roster", side_effect=write),
    ):
        yield writes
