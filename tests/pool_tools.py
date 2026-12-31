"""Deterministic management responses for HTTP and browser tests. No network clients."""

from contextlib import contextmanager, nullcontext
from copy import deepcopy
import json
import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from cpa_deck import cpa_api
from cpa_deck.billing_compat import SCOPED_BILLING
from cpa_deck.demo import Examples, fixtures


class PoolTools:
    client = "demo-client-key"
    private = "private-sample-note"
    provider = "demo-provider-key"
    generated = "synthetic response"
    family = "openai-compatibility"

    def __init__(self):
        self.model = "example-chat"
        self.native = []
        self.probes = []
        self.generation = 0
        self.release = "v8.1.40"
        self.routing = {
            "strategy": "round-robin",
            "session-affinity": False,
            "session-affinity-ttl": "1h",
            "session-affinity-subagents": True,
            "session-affinity-rebind-on": "any",
            "session-affinity-rebind-on-models": [],
        }
        self.payload = {"filter": [{"models": [{"name": "*"}], "params": ["service_tier"]}]}
        self.billing_settings = {"enabled": True, "codex_fast_mode_billing": True}
        self.plugin = dict(
            id="cpa-key-billing",
            metadata=dict(version="v1.5.6"),
            enabled=True,
            effective_enabled=True,
            registered=True,
            runtime_generation=7,
            artifact_sha256="c" * 64,
            management_routes=[
                dict(method=method, path=cpa_api.BILLING + "/credentials/" + suffix)
                for method, suffix in (("GET", "test-model"), ("POST", "test"))
            ],
        )
        self.saved = []
        self.groups = {
            self.family: [
                {
                    "base-url": "https://api.deepseek.com/v1",
                    "name": "Example",
                    "keys": [{"api-key": self.provider}],
                    "models": [{"name": self.model}],
                },
                {
                    "base-url": "https://other.example.com/v1",
                    "name": "Custom",
                    "keys": [{"api-key": "custom-example"}],
                },
            ]
        }
        self.files = [
            {
                "account_type": "oauth",
                "source": "file",
                "runtime_only": False,
                "provider": "codex",
                "name": f"{name}.json",
                "id": f"{name}.json",
                "auth_index": name[0] * 16,
                "note": self.private,
                "priority": 1,
                "modtime": "2025-01-01T10:00:00Z",
                "disabled": False,
            }
            for name in ("amber", "birch")
        ]
        self.after_read = None
        self.before_transfer = None
        self.rejection = None
        self.model_ids = [self.model, "example-2"]
        self.mismatch = False

    def official_groups(self):
        """Non-default routes and inherited options from CPA's public v8 schema."""
        self.groups = {
            self.family: [
                {
                    "base-url": base,
                    "keys": [
                        {
                            "api-key": "fixture-" + label.replace(" ", "-"),
                            "connection-pool": {"enabled": False},
                        }
                    ],
                    "name": label,
                    "connection-pool": {
                        "enabled": True,
                        "max-idle-conns-per-host": 3,
                        "idle-conn-timeout": "45s",
                    },
                    "models": [{"name": self.model, "alias": "catalog-alias"}],
                }
                for label, base in (
                    ("Example North", "https://api.moonshot.cn/v1/"),
                    ("Example East", "https://open.bigmodel.cn/api/paas/v4"),
                    ("Example South", "https://api.z.ai/api/paas/v4/"),
                )
            ],
            "codex": [
                {
                    "base-url": "https://api.deepseek.com",
                    "keys": [
                        {
                            "api-key": "fixture-responses",
                            "websockets": False,
                            "disable-codex-cloaking": True,
                        }
                    ],
                    "disable-image-generation": False,
                    "models": [{"name": self.model, "alias": "catalog-alias"}],
                },
            ],
        }

    @property
    def etag(self):
        return f'"{self.generation:064x}"'

    def exchange(
        self,
        method,
        target,
        body,
        content_type,
        secret,
        headers,
        *,
        upstream_port,
        short=False,
        before_send=None,
    ):
        if short:
            assert (method, target) in {
                ("GET", "/v8/management/config"),
                ("PUT", "/v8/management/config/requests/payload/filter"),
            }
        if before_send is not None:
            before_send()
        assert upstream_port == 8317
        self.native.append((method, target.partition("?")[0]))
        args = json.loads(body) if body else {}
        cfg = "/v8/management/config"
        auth = cpa_api.CREDENTIALS
        billing = SCOPED_BILLING + "/credentials/"
        result = {"status": "ok"}
        fields = {}
        path = urlsplit(target)
        query = parse_qs(path.query)
        if path.path.startswith(billing):
            assert headers == {
                "X-CPA-Plugin-Generation": str(self.plugin["runtime_generation"]),
                "X-CPA-Plugin-SHA256": self.plugin["artifact_sha256"],
            }
        if method == "GET" and target == cpa_api.PLUGINS:
            result = dict(plugins_enabled=True, plugins=[self.plugin])
        elif method == "GET" and target == cfg:
            result = {
                "config-version": 8,
                "routing": self.routing,
                "api-keys": self.groups,
                "access": {"api-keys": [self.client]},
                "requests": {"payload": self.payload},
                "plugins": {"enabled": True, "configs": {"cpa-key-billing": self.billing_settings}},
            }
            fields["ETag"] = self.etag
            fields["X-CPA-Version"] = self.release
        elif method == "PATCH" and target == cfg:
            if headers != {"If-Match": self.etag}:
                return 412, {}, b"{}"
            assert set(args) == {"routing"}
            assert args["routing"].keys() <= {
                "strategy",
                "session-affinity",
                "session-affinity-ttl",
                "session-affinity-subagents",
                "session-affinity-rebind-on",
            }
            self.routing.update(args["routing"])
            self.generation += 1
            fields["ETag"] = self.etag
            result["config-version"] = 8
        elif method == "PUT" and target == cfg + "/requests/payload/filter":
            if headers != {"If-Match": self.etag}:
                return 412, {}, b"{}"
            assert type(args) is list
            self.payload["filter"] = args
            self.generation += 1
            fields["ETag"] = self.etag
            result["config-version"] = 8
        elif method == "PUT" and target.startswith(cfg + "/api-keys/"):
            if headers != {"If-Match": self.etag}:
                return 412, {}, b"{}"
            self.groups[target.split("/")[-1]] = args
            self.generation += 1
            fields["ETag"] = self.etag
            result["config-version"] = 8
        elif method == "GET" and target == auth:
            result = {"files": self.files}
        elif method == "GET" and path.path == auth + "/models":
            assert query["name"][0] in {f["name"] for f in self.files}
            result = {"models": [{"id": self.model}, {"id": "example-2"}]}
        elif method == "GET" and path.path == billing + "test-model":
            assert query["auth_index"][0] in {f["auth_index"] for f in self.files}
            result = {"model": self.model, "models": [self.model]}
        elif method == "POST" and target == billing + "test":
            assert args.keys() == {"auth_index"}
            self.saved.append(args["auth_index"])
            result = {"model": self.model, "latency_ms": 37, "extra": self.generated}
        elif method == "PATCH" and target in (auth + "/status", auth + "/fields"):
            account = next(row for row in self.files if row["name"] == args["name"])
            if target.endswith("/status"):
                assert args["auth_index"] == account["auth_index"]
                result["disabled"] = args["disabled"]
            account.update(args)
        elif method == "DELETE" and path.path == auth:
            self.files = [f for f in self.files if f["name"] != query["name"][0]]
        else:
            raise AssertionError("Unexpected local operation")
        raw = json.dumps({} if self.mismatch and method != "GET" else result).encode()
        if self.after_read:
            self.after_read()
        return 200, fields, raw

    def transfer(self, request, authorize, *, before_send=None):
        authorize()
        if self.before_transfer:
            self.before_transfer()
        before_send()
        self.probes.append((request["method"], request["url"]))
        if self.rejection is not None:
            return {"status_code": self.rejection, "body": {"error": self.private}}
        if request["method"] == "GET":
            if "googleapis" in request["url"]:
                reply = {"models": [{"name": "models/example"}]}
            else:
                reply = {"data": [{"id": model} for model in self.model_ids]}
        elif "anthropic" in request["url"]:
            reply = {"content": [{"type": "text", "text": self.generated}]}
        elif "googleapis" in request["url"]:
            reply = {"candidates": [{"content": {"parts": [{"text": self.generated}]}}]}
        elif request["url"].endswith("/responses"):
            part = {"type": "output_text", "text": self.generated}
            reply = {"output": [{"type": "message", "content": [part]}]}
        else:
            reply = {"choices": [{"message": {"content": self.generated}}]}
        return {"status_code": 200, "body": reply}

    @contextmanager
    def standalone(self, pool):
        from cpa_deck.native import Native
        from cpa_deck.managed import provider_checks

        original = Native.call

        def send(
            client, path, method="GET", body=None, etag=None, *, report_size=None, billing=None
        ):
            if path.startswith(("/v8/management/config/access/", "/v8/management/oauth/")):
                return original(client, path, method, body, etag)
            headers = {"If-Match": etag} if etag else {}
            if billing is not None and path.startswith("/credentials/"):
                path, headers = billing.request(method, path)
            routes = (
                "/v8/management/config",
                cpa_api.CREDENTIALS,
                SCOPED_BILLING + "/credentials/",
            )
            if path.startswith(routes) or path == cpa_api.PLUGINS:
                assert client.pool.id == pool.id
                status, headers, raw = self.exchange(
                    method,
                    path,
                    json.dumps(body) if body is not None else "",
                    "application/json",
                    pool.secret,
                    headers,
                    upstream_port=8317,
                )
                assert status == 200
                if report_size is not None:
                    assert path == "/v8/management/config" and method == "GET"
                    report_size(len(raw))
                return json.loads(raw), headers
            return original(client, path, method, body, etag, billing=billing)

        with (
            patch.object(Native, "call", send),
            patch.object(provider_checks, "exchange", self.transfer),
        ):
            yield self

    @contextmanager
    def running(self, server, *, issuance=False):
        from cpa_deck.managed import provider_checks

        target = server.stack_by_id("spruce")
        self.target = target
        self.key = server.key_id(self.client)
        self.member = "member-" + "f" * 32
        person = dict(memberId=self.member, alias="Oak", fullname="Example Member", version=1)
        self.meta = {"8317": {self.key: dict(person)}, "_members": {self.member: person}}
        stack = fixtures(Examples(8741).pools[0], 0, int(time.time()))[0]
        stack.update(
            id="8317",
            name="Spruce",
            publicSlug="spruce",
            quotaGuard={"enabled": True, "paused": 0, "version": "a" * 64},
            managementUrl="https://example.com/admin/",
            usagePath="/native/",
        )
        stack["quotaSummary"]["accounts"][0]["resetRef"] = "b" * 64
        summary = dict(
            ok=True,
            cached=True,
            generatedAt=int(time.time()),
            snapshotId="example",
            operations=dict(keyOperationsAvailable=True),
            cliproxyStacks=[stack],
        )

        def scoped(cfg, **kwargs):
            row = dict(stack, id=cfg["id"], name=cfg["name"], publicSlug=cfg["slug"])
            return dict(summary, cliproxyStacks=[row])

        def global_status(**kwargs):
            rows = [scoped(item)["cliproxyStacks"][0] for item in server.CLIPROXY_STACKS]
            return dict(summary, cliproxyStacks=deepcopy(rows))

        with (
            patch.object(server, "build_status_payload", side_effect=global_status),
            nullcontext()
            if issuance
            else patch.object(server, "read_api_keys", return_value=[self.client]),
            patch.object(server, "read_env_value", return_value="sample"),
            nullcontext()
            if issuance
            else patch.object(server, "load_key_meta", side_effect=lambda **_: deepcopy(self.meta)),
            patch.object(server, "usage_key_summary", return_value={"ok": True, "items": []}),
            patch.object(
                server, "get_key_limits", return_value={"ok": True, "pool": "8317", "keys": []}
            ),
            patch.object(server, "build_pool_status_payload", side_effect=scoped),
            patch.object(server.native_management, "_exchange", self.exchange),
            patch.object(provider_checks, "exchange", self.transfer),
        ):
            yield self
