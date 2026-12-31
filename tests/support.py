from contextlib import contextmanager
from dataclasses import replace
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import secrets
from pathlib import Path
import tempfile
import threading
import time
from unittest.mock import patch

import httpx
import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa

from cpa_deck.config import Config, Pool
from cpa_deck.http import application
from cpa_deck.native import scope
from cpa_deck.state import State, version

# The fixture models CPA independently of the paths chosen by the client.
KEYS = "/v8/management/config/access/api-keys"
PLUGINS = "/v8/management/plugins"
PLUGIN_PATH = "/v0/management/plugins/cpa-key-billing"
BILLING = "/v8/management/plugin-routes/cpa-key-billing/plugins/cpa-key-billing"

OWNER = "owner@example.com"
MEMBER = "member@example.com"
ORIGIN = "https://deck.example.com"
HOST = "deck.example.com"
PUBLIC = "usage.example.com"
BILLING_LINK = "https://panel.example.com/management.html#/plugin-pages/cpa-key-billing/0"


def rid():
    return secrets.token_hex(16)


def edit_snapshot(member):
    """Mirror the fields captured by the standalone member form."""
    return dict(
        alias=member["alias"],
        fullname=member["fullname"],
        inactiveSince=member.get("inactiveSince"),
        generatedName=member.get("generatedName", False),
        linkRequired=member.get("linkRequired", False),
    )


class MockCPA:
    def __init__(self):
        self.keys = [secrets.token_hex(32)]
        self.secret = secrets.token_hex(32)
        self.plans = {}
        self.trace = []
        self.active = {}
        self.sync(self.keys)
        self.fail = 0
        self.omit_etag = False
        self.forget = False
        self.reject_put = False
        self.reject_sync = False
        self.billing_available = True
        self.billing_version = "1.5.6"
        self.generation = 17
        self.routes = [
            dict(method=method, path=PLUGIN_PATH + suffix)
            for method, suffix in (
                ("GET", "/keys"),
                ("GET", "/plans"),
                ("POST", "/plans"),
                ("PATCH", "/plans"),
                ("POST", "/keys/sync"),
                ("POST", "/keys/unbind"),
                ("POST", "/keys/concurrency"),
            )
        ]
        self.oauth = None

    def sync(self, keys):
        self.active = {
            scope(k): self.active.get(
                scope(k), dict(scope=scope(k), in_config=True, concurrency_limit=0)
            )
            for k in keys
        }

    def answer(self, req):
        path = req.path
        payload = json.loads(req.rfile.read(int(req.headers.get("Content-Length", 0))) or "{}")
        self.trace.append((req.command, path))
        if req.headers.get("Authorization") != "Bearer " + self.secret:
            return 401, {}
        if self.fail:
            return self.fail, {}
        if self.oauth and path.startswith("/v8/management/oauth/"):
            return self.oauth(req.command, path.removeprefix("/v8/management/oauth/"), payload)
        if path == KEYS:
            if req.command == "PUT":
                if req.headers.get("If-Match") != '"' + version(self.keys) + '"' or self.reject_put:
                    return 412, {}
                if not self.forget:
                    self.keys = payload
                return 200, {}
            return 200, self.keys
        if path == PLUGINS:
            if not self.billing_available:
                return 200, dict(plugins_enabled=False, plugins=[])
            return 200, dict(
                plugins_enabled=True,
                plugins=[
                    dict(
                        id="cpa-key-billing",
                        registered=True,
                        enabled=True,
                        effective_enabled=True,
                        metadata=dict(version=self.billing_version),
                        runtime_generation=self.generation,
                        artifact_sha256="7" * 64,
                        management_routes=self.routes,
                    )
                ],
            )
        if path.startswith(BILLING + "/"):
            headers = {k.lower(): v for k, v in req.headers.items()}
            if (
                headers.get("x-cpa-plugin-generation") != str(self.generation)
                or headers.get("x-cpa-plugin-sha256") != "7" * 64
            ):
                return 409, {}
        if path == BILLING + "/keys":
            return 200, dict(keys=list(self.active.values()))
        if path == BILLING + "/plans":
            if req.command == "GET":
                return 200, dict(plans=list(self.plans.values()))
            win = payload["windows"][0]
            balance = dict(metric="amount", currency="USD", used=2, limit=win["amount"])
            self.submitted_window = dict(win)
            win.setdefault("id", rid())
            self.plans[payload["id"]] = payload
            record = self.active[payload["scopes"][0]]
            record["plan_id"] = payload["id"]
            record["windows"] = [
                dict(
                    id=win["id"],
                    start_at="2026-01-01T00:00:00Z",
                    end_at="2026-01-08T00:00:00Z",
                    dimensions=[balance],
                )
            ]
            return 200, {}
        if path == BILLING + "/keys/sync":
            if self.reject_sync or not payload["keys"] or payload["allow_empty"]:
                return 500, {}
            self.sync(payload["keys"])
        elif path == BILLING + "/keys/concurrency":
            self.active[payload["scope"]]["concurrency_limit"] = payload["concurrency_limit"]
        elif path == BILLING + "/keys/unbind":
            self.active[payload["scope"]].pop("plan_id")
        else:
            return 404, {}
        return 200, {}

    @contextmanager
    def server(self):
        obj = self

        class Handler(BaseHTTPRequestHandler):
            def handle_api(self):
                status, reply, *headers = obj.answer(self)
                raw = json.dumps(reply).encode()
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                if not obj.omit_etag:
                    self.send_header("ETag", '"' + version(obj.keys) + '"')
                if status == 302:
                    self.send_header("Location", "/unexpected")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_api

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as srv:
            th = threading.Thread(target=srv.serve_forever, args=(0.05,), daemon=True)
            th.start()
            try:
                yield srv.server_port
            finally:
                srv.shutdown()
                th.join()


class Issuer:
    def __init__(self, config):
        self.cfg = config
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.jwk = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        self.jwk.update(kid="rotation-1", use="sig", alg="RS256")

    def assertion(self, actor=OWNER, headers=None, **extra):
        now = int(time.time())
        claims = {
            "iss": self.cfg.issuer,
            "aud": [self.cfg.audience],
            "iat": now - 30,
            "nbf": now - 30,
            "exp": now + 600,
            "sub": "demo-subject",
            "email": actor,
            "type": "app",
        }
        claims.update(extra)
        return jwt.encode(
            {k: v for k, v in claims.items() if v is not None},
            self.key,
            algorithm="RS256",
            headers={"kid": self.jwk["kid"], **(headers or {})},
        )


@contextmanager
def local_server(app, *, factory=False):
    import errno
    import socket

    with socket.socket() as sock:
        if factory:
            # Some hosts assign port 6669 (or another browser-blocked port)
            # for bind(0). Reserve a dynamic high port for browser fixtures.
            for _ in range(16):
                try:
                    sock.bind(("127.0.0.1", 49152 + secrets.randbelow(16384)))
                    break
                except OSError as err:
                    # Windows may also reserve individual dynamic ports.
                    if err.errno != errno.EADDRINUSE and getattr(err, "winerror", None) != 10013:
                        raise
            else:
                raise RuntimeError("no local browser test port available")
            app = app(sock.getsockname()[1])
        else:
            sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(app, access_log=False, log_level="error", proxy_headers=False, ws="none")
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        for _ in range(500):
            if server.started:
                break
            time.sleep(0.01)
        if not server.started:
            raise RuntimeError("test server did not start")
        try:
            yield "http://127.0.0.1:" + str(sock.getsockname()[1])
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            if thread.is_alive():
                raise RuntimeError("test server still running")


class Site:
    def request(self, path, actor=OWNER, body=None, headers=None, **kw):
        h = {"Host": HOST}
        if actor:
            h["Cf-Access-Jwt-Assertion"] = self.issuer.assertion(actor)
        if body is not None:
            h.update({"Origin": ORIGIN, "X-Deck-Request": "1"})
        return self.client.request(
            kw.pop("method", "GET" if body is None else "POST"),
            path,
            headers={**h, **(headers or {})},
            json=body,
            **kw,
        )

    def data(self, *args, **kw):
        response = self.request(*args, **kw)
        if response.status_code != 200:
            raise AssertionError((response.status_code, response.json().get("code")))
        return response.json()

    def grant(self, pools=None, *, permissions=None):
        from cpa_deck.permissions import ACTIONS

        data = self.data("/ops-api/admins")
        previous = next((row for row in data["accounts"] if row["email"] == MEMBER), None)
        cmd = {
            "action": "Set" if previous else "Add",
            "email": MEMBER,
            "alias": "sample",
            "fullname": "Sample",
            "global": False,
            "pools": pools or [self.a.number],
            "version": data["version"],
        }
        if (
            permissions is not None
            and len(cmd["pools"]) == 1
            and (not previous or previous["profile"] == "legacy")
        ):
            cmd["permissions"] = permissions
        else:
            cmd["poolPolicies"] = {
                pid: {
                    "profile": "lead",
                    "permissions": ACTIONS if permissions is None else permissions,
                }
                for pid in cmd["pools"]
            }
        return self.data("/ops-api/admins", body=cmd)

    def directory(self):
        return self.data("/ops-api/keys?pool=" + self.a.number)

    def create(self, alias="sample"):
        return dict(
            pool=self.a.number,
            requestId=rid(),
            alias=alias,
            fullname="Member",
            memberMode="new",
            configVersion=self.directory()["configVersion"],
        )

    def policy(self, kid, **policy):
        rows = self.data("/ops-api/keys/limits?pool=" + self.a.number)["keys"]
        row = next(r for r in rows if r["keyId"] == kid)
        return dict(
            pool=self.a.number,
            requestId=rid(),
            keyId=kid,
            policy=policy,
            expectedVersion=row["version"],
        )


@contextmanager
def site(*, tibosay=False, legacy_public=False, **overrides):
    s = Site()
    s.cpa = MockCPA()
    s.other = MockCPA()
    with tempfile.TemporaryDirectory() as tmp, s.cpa.server() as a, s.other.server() as b:
        s.a = replace(
            Pool(
                "spruce",
                "Spruce",
                a,
                s.cpa.secret,
                True,
                True,
                True,
                billing_namespace="8317",
                links={
                    "CPAMC": "https://panel.example.com/management.html",
                    "Keeper": "https://keeper.example.com/",
                    "Billing": BILLING_LINK,
                },
            ),
            **overrides,
        )
        s.b = Pool(
            "ocean", "Ocean", b, s.other.secret, links={"Keeper": "https://metrics.example.com/"}
        )
        s.cfg = Config(
            HOST,
            PUBLIC,
            "https://example.cloudflareaccess.com",
            secrets.token_hex(32),
            Path(tmp) / "state",
            8740,
            {"spruce": s.a, "ocean": s.b},
            tibosay=tibosay,
        )
        with running(s, legacy_public=legacy_public):
            yield s


@contextmanager
def running(s, *, legacy_public=False):
    s.state = State(s.cfg)
    s.state.initialize(OWNER)
    if legacy_public:
        # Simulate the last released schema; no per-pool publication table yet.
        with s.state.db() as db:
            db.execute("DROP TABLE pool_publication")
    s.issuer = Issuer(s.cfg)
    with (
        patch("cpa_deck.auth.fetch", return_value=[s.issuer.jwk]) as s.fetch,
        local_server(application(s.cfg)) as address,
    ):
        with httpx.Client(base_url=address, trust_env=False, timeout=8) as s.client:
            yield s
