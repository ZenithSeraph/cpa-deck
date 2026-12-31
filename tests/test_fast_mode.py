"""Fast is a pool-wide forwarding rule. Tests never issue a model request."""

from copy import deepcopy
from unittest import TestCase

from cpa_deck import permissions
from cpa_deck.managed import deck_upstream as api
from tests.pool_tools import PoolTools
from tests.support import MEMBER, site
from tests.test_issuance import PREFIX, edit

FILTER = "/v8/management/config/requests/payload/filter"
BLOCK = {"models": [{"name": "*"}], "params": ["service_tier"]}
OTHER = {
    "models": [{"name": "example-*", "protocol": "codex"}],
    "params": ['tools.#(type=="image_generation")#'],
}


class FastTests(TestCase):
    def setUp(self):
        self.tools = PoolTools()
        self.pool = {"id": "8317", "slug": "spruce", "port": 8317}
        self.grants = ["fast"]
        self.reply = lambda value, fields: (value, fields)
        self.writer = self.access()
        self.read = dict(pool="8317", action="fast")

    def access(self, actor="member", **cfg):
        return api.Access(
            {**self.pool, **cfg}, actor, self.grants, "test", lambda: True, True, client=self
        )

    def call(self, path, method, body, etag, *, report_size=None):
        import json

        status, fields, raw = self.tools.exchange(
            method,
            path,
            "" if body is None else json.dumps(body),
            "",
            "",
            {"If-Match": etag} if etag else {},
            upstream_port=8317,
        )
        self.assertEqual(status, 200)
        result = json.loads(raw)
        if report_size is not None:
            self.assertEqual((method, path), ("GET", api.CONFIG))
            report_size(len(raw))
        return self.reply(result, fields) if method == "PUT" else (result, fields)

    def preview(self):
        return api.perform(self.writer, self.read)

    def save(self, **extra):
        state = self.preview()
        return {
            **self.read,
            "action": "fastSet",
            "version": state["version"],
            "enabled": not state["enabled"],
            **extra,
        }

    def denied(self, cmd, status, access=None):
        with self.assertRaises(api.Refused) as caught:
            api.perform(access or self.writer, cmd)
        self.assertEqual(caught.exception.code, status)
        return caught.exception.reason

    def test_only_one_filter_is_written_and_billing_does_not_follow_the_switch(self):
        for billing in (True, False):
            self.setUp()
            self.tools.billing_settings["codex_fast_mode_billing"] = billing
            self.tools.payload = {
                "override": [{"models": BLOCK["models"], "params": {"stream": True}}],
                "filter": [OTHER, BLOCK],
            }
            before = deepcopy(self.tools.payload)
            initial = self.preview()
            self.assertIs(initial["billing"], billing)
            self.assertIs(initial["enabled"], False)
            self.assertNotIn(self.tools.client, str(initial))
            self.assertNotIn(self.tools.etag, str(initial))
            for enabled in (True, False):
                cmd = self.save()
                self.tools.native.clear()
                self.assertEqual(
                    api.perform(self.writer, cmd), {"changed": True, "enabled": enabled}
                )
                self.assertEqual(
                    self.tools.native, [("GET", api.CONFIG), ("PUT", FILTER), ("GET", api.CONFIG)]
                )
                self.assertEqual(
                    self.tools.payload["filter"], [OTHER] if enabled else [OTHER, BLOCK]
                )
                self.assertIs(self.tools.billing_settings["codex_fast_mode_billing"], billing)
                self.assertEqual(self.denied(cmd, 409), "changed")
            self.assertEqual(self.tools.payload, before)
            self.assertEqual(self.tools.generation, 2)
            self.assertFalse(self.tools.probes)

    def test_preserves_other_paths_in_a_shared_rule(self):
        mixed = dict(
            BLOCK, models=[{"name": "*", "protocol": ""}], params=["first", "service_tier", "last"]
        )
        self.tools.payload["filter"] = [mixed, OTHER]
        api.perform(self.writer, self.save())
        self.assertEqual(
            self.tools.payload["filter"], [dict(mixed, params=["first", "last"]), OTHER]
        )
        self.tools.payload = {}
        self.assertTrue(self.preview()["enabled"])
        api.perform(self.writer, self.save())
        self.assertEqual(self.tools.payload, {"filter": [BLOCK]})

    def test_custom_filters_overrides_and_ambiguous_paths_are_read_only(self):
        cmd = self.save()
        cases = [
            {"filter": [BLOCK, BLOCK]},
            {"filter": None},
            {"filter": [None]},
            {"filter": [dict(BLOCK, models=[{"name": "example-*"}])]},
            {"filter": [dict(BLOCK, models=[{"name": "*", "protocol": "codex"}])]},
            {"filter": [dict(BLOCK, params=["service_tier", "service_tier"])]},
            {"filter": [dict(BLOCK, params=["request.service_tier"])]},
            {"filter": [dict(BLOCK, params=["service_*"])]},
            {"filter": [dict(BLOCK, params=["request.service_*"])]},
            {"filter": [dict(BLOCK, params=["interaction.service_?ier"])]},
            {"override": [{"params": {"request.service_*": True}}]},
            {"filter": [dict(BLOCK, params="service_tier")]},
            {"filter": [dict(BLOCK, condition={"anything": True})]},
            {"replace": [{"target": {"paths": ["service_tier"]}}]},
            {"replace": [{"target": {}}]},
            {"replace": [{"target": {"paths": []}}]},
            {"unknown": [BLOCK]},
            *[
                {k: [{"models": BLOCK["models"], "params": {"service_tier": "priority"}}]}
                for k in ("default", "default-raw", "override", "override-raw")
            ],
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                self.tools.payload = deepcopy(payload)
                self.assertEqual(self.preview(), {"custom": True})
                self.denied(cmd, 409)
                self.assertEqual(self.tools.payload, payload)
        self.assertEqual(self.tools.generation, 0)

    def test_grant_and_preview_bind_pool_actor_and_configuration(self):
        cmd = self.save()
        for actions in (
            permissions.DELEGATED,
            permissions.DAILY,
            permissions.MANAGED,
            permissions.PRESETS["advanced"],
            ["guard", "settings", "accountStatus"],
        ):
            self.grants = actions
            self.denied(self.read, 403, self.access())
            self.denied(cmd, 403, self.access())
        self.grants = ["fast"]
        self.denied(dict(cmd, pool="8402"), 400)
        for bad in (None, 1, "true", [], {}):
            self.denied(dict(cmd, enabled=bad), 400)
        for field in ("requests", "filter", "method", "billing", "params"):
            self.denied({**cmd, field: True}, 400)
        self.assertEqual(len(self.tools.native), 1)
        for access in (self.access("another"), self.access(slug="ocean"), self.access(port=8402)):
            self.denied(cmd, 409, access)
        self.denied(dict(cmd, enabled=False), 409)
        self.tools.generation += 1
        self.assertEqual(self.denied(cmd, 409), "changed")
        self.assertTrue(all(method == "GET" for method, _ in self.tools.native))

    def test_fast_save_does_not_queue_behind_a_mutation_or_pool_connection(self):
        from types import SimpleNamespace
        from threading import Lock

        mutation = Lock()
        client = SimpleNamespace(lock=Lock())
        for lock in (mutation, client.lock):
            with (
                lock,
                self.assertRaises(api.Refused) as error,
                api.command_lock("fastSet", mutation, client),
            ):
                self.fail("unexpected delayed write")
            self.assertEqual((error.exception.code, error.exception.reason), (429, "busy"))
            self.assertFalse(mutation.locked())
            self.assertFalse(client.lock.locked())
        with self.assertRaises(TimeoutError), api.command_lock("fastSet", mutation, client):
            self.assertTrue(mutation.locked() and client.lock.locked())
            raise TimeoutError
        self.assertFalse(mutation.locked() or client.lock.locked())

    def test_managed_fast_uses_bounded_loopback_without_changing_the_normal_gate(self):
        from unittest.mock import patch
        from cpa_deck.managed import upstream

        gate = upstream.ServiceGate()
        with gate.attempt("cpa", 8317):
            with self.assertRaises(BlockingIOError), gate.attempt("cpa", 8317, timeout=0):
                self.fail("must not enter the busy service")
            with gate.attempt("cpa", 8402, timeout=0):
                pass
        with (
            patch.object(upstream, "gate", gate),
            patch.object(api.native, "_send_local_request") as send,
        ):
            args = ("GET", api.CONFIG, b"", "application/json", "test", {})
            api.native._exchange(*args, upstream_port=8317, short=True)
            self.assertEqual(send.call_args.kwargs["timeout"], 4)
            api.native._exchange(*args, upstream_port=8317)
            self.assertNotIn("timeout", send.call_args.kwargs)

    def test_managed_rechecks_inside_gate_and_distinguishes_pending_writes(self):
        from contextlib import contextmanager
        from unittest.mock import patch
        from cpa_deck.managed import upstream

        for attempt, revoked, code, reason, writes in (
            (1, False, 429, "busy", 0),
            (2, False, 429, "busy", 0),
            (2, True, 403, "denied", 0),
            (3, False, 502, "unconfirmed", 1),
            (3, True, 403, "denied", 1),
        ):
            with self.subTest(attempt=attempt, revoked=revoked):
                self.setUp()
                command = self.save()
                self.writer.client = None
                self.tools.native.clear()
                calls = []

                @contextmanager
                def admit(service, port, *, timeout):
                    calls.append((service, port, timeout))
                    if len(calls) == attempt:
                        if not revoked:
                            raise BlockingIOError
                        self.writer.authorize = lambda: False
                    yield lambda *args: None

                def local(*args, upstream_port, report, timeout):
                    self.assertEqual(timeout, 4)
                    return self.tools.exchange(*args, upstream_port=upstream_port)

                with (
                    patch.object(upstream.gate, "attempt", admit),
                    patch.object(api.native, "_send_local_request", local),
                ):
                    self.assertEqual(self.denied(command, code), reason)
                self.assertEqual(calls, [("cpa", 8317, 1)] * attempt)
                self.assertEqual(self.tools.generation, writes)
                self.assertEqual(self.tools.native.count(("PUT", FILTER)), writes)
                self.assertIs(self.writer.dispatched, bool(writes))

    def test_no_false_success_or_retry_after_an_uncertain_save(self):
        def lost(reply, fields):
            raise TimeoutError

        def drift(reply, fields):
            self.tools.payload["filter"].append(OTHER)
            return reply, fields

        def billing_change(reply, fields):
            self.tools.billing_settings["codex_fast_mode_billing"] = False
            return reply, fields

        def other_change(reply, fields):
            self.tools.payload["default"] = [{"models": BLOCK["models"], "params": {"n": 1}}]
            return reply, fields

        def invalid_empty(reply, fields):
            self.tools.payload["filter"] = None
            return reply, fields

        for reply in (
            lost,
            drift,
            billing_change,
            other_change,
            invalid_empty,
            lambda r, h: (dict(r, success=False), h),
            lambda r, h: (dict(r, status="failed"), h),
            lambda r, h: ({}, h),
            lambda r, h: (r, {}),
            lambda r, h: (r, {"ETag": '"' + "9" * 64 + '"'}),
        ):
            with self.subTest(reply=reply):
                self.setUp()
                self.reply = reply
                cmd = self.save()
                self.assertEqual(self.denied(cmd, 502), "unconfirmed")
                self.assertEqual(self.tools.generation, 1)
                self.assertEqual(self.tools.native.count(("PUT", FILTER)), 1)

    def test_omitted_empty_filter_after_removing_last_rule(self):
        def omit(reply, fields):
            self.assertEqual(self.tools.payload.pop("filter"), [])
            return reply, fields

        self.reply = omit
        self.assertTrue(api.perform(self.writer, self.save())["enabled"])
        self.assertEqual(self.tools.generation, 1)

    def test_at_capacity_the_switch_always_has_room_to_change_back(self):
        mixed = dict(BLOCK, params=["service_tier", "other"])
        keep = dict(BLOCK, params=["other"])
        cmd = self.save()
        self.tools.payload["filter"] = [OTHER] * 4095 + [mixed]
        self.assertEqual(self.preview(), {"capacity": True})
        self.denied(cmd, 409)
        self.assertEqual(self.tools.generation, 0)
        for n, rule, rest in ((4095, BLOCK, []), (4094, mixed, [keep])):
            with self.subTest(n=n):
                self.tools.payload["filter"] = [OTHER] * n + [rule]
                self.assertTrue(api.perform(self.writer, self.save())["enabled"])
                self.assertEqual(self.tools.payload["filter"], [OTHER] * n + rest)
                self.assertFalse(api.perform(self.writer, self.save())["enabled"])
                self.assertEqual(self.tools.payload["filter"], [OTHER] * n + rest + [BLOCK])
        self.assertEqual(self.tools.generation, 4)

    def test_both_directions_fit_the_serialized_write_limit(self):
        from unittest.mock import patch

        mixed = dict(BLOCK, params=["service_tier", "其他"])
        rest = dict(BLOCK, params=["其他"])
        boundary = len(api.wire_body([rest, BLOCK]))
        self.assertLess(len(api.wire_body([mixed])), boundary)
        self.tools.payload["filter"] = [mixed]
        command = self.save()
        with patch.object(api.native, "MAX_BODY", boundary - 1):
            self.assertEqual(self.preview(), {"capacity": True})
            self.denied(command, 409)
            self.assertEqual(self.tools.generation, 0)
        with patch.object(api.native, "MAX_BODY", boundary):
            self.assertTrue(api.perform(self.writer, command)["enabled"])
            self.assertFalse(api.perform(self.writer, self.save())["enabled"])
        self.assertEqual(self.tools.payload["filter"], [rest, BLOCK])

    def test_full_configuration_must_fit_both_get_directions_before_any_put(self):
        from unittest.mock import patch

        from cpa_deck import native

        remaining = dict(BLOCK, params=["other"])
        mixed = dict(BLOCK, params=["service_tier", "other"])
        for backend in (native, api.native):
            for payload, base in (
                ({}, []),
                ({"filter": []}, []),
                ({"filter": [mixed]}, [remaining]),
            ):
                with (
                    self.subTest(backend=backend.__name__, payload=payload),
                    patch.object(api.native, "_exchange", self.tools.exchange),
                ):
                    self.tools.generation = 0
                    self.writer = self.access()
                    if backend is api.native:
                        self.writer.client = None
                    self.tools.payload = {"filter": [*base, BLOCK]}
                    blocked, _ = self.call(api.CONFIG, "GET", None, None)
                    limit = len(api.wire_body(blocked))
                    self.tools.payload = deepcopy(payload)
                    initial, _ = self.call(api.CONFIG, "GET", None, None)
                    self.assertLess(len(api.wire_body(initial)), limit)
                    command = self.save()
                    self.tools.native.clear()
                    with patch.object(backend, "MAX_RESPONSE", limit - 1):
                        self.assertEqual(self.preview(), {"capacity": True})
                        self.assertEqual(self.denied(command, 409), "changed")
                        self.assertEqual(self.tools.native, [("GET", api.CONFIG)] * 2)
                        self.assertEqual(self.tools.payload, payload)
                    with patch.object(backend, "MAX_RESPONSE", limit):
                        for _ in range(2):
                            self.assertTrue(api.perform(self.writer, self.save())["changed"])
                    self.assertEqual(self.tools.generation, 2)
                    self.assertEqual(
                        self.tools.payload, {"filter": [remaining, BLOCK] if base else []}
                    )

    def test_reply_budget_includes_missing_parents_and_html_escaping(self):
        from cpa_deck.managed import fast_mode

        doc = {"other": "测试<>&"}
        full = {**doc, "requests": {"payload": {"filter": [BLOCK]}}}
        limit = len(api.wire_body(full)) + 15
        received = len(api.wire_body(doc))
        self.assertEqual(fast_mode._policy(doc, limit - 1, received), (True, None))
        self.assertEqual(fast_mode._policy(doc, limit, received), (True, [BLOCK]))
        self.assertEqual(fast_mode._policy(full, limit, limit), (False, []))
        self.assertEqual(doc, {"other": "测试<>&"})

    def test_config_growth_counts_parents_and_only_the_changed_rule(self):
        import json
        from cpa_deck.managed import fast_mode

        def size(doc):
            return len(json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode())

        def payload(**fields):
            return {"requests": {"payload": fields}}

        blocked = payload(filter=[BLOCK])
        mixed = dict(BLOCK, params=["service_tier", "other"])
        rest = dict(BLOCK, params=["other"])
        for doc, projected, allowed in (
            ({"v": 8}, {"v": 8, **blocked}, True),
            ({"requests": {}}, blocked, True),
            ({"requests": {"a": 1}}, {"requests": {"a": 1, **blocked["requests"]}}, True),
            (payload(), blocked, True),
            (payload(override=[]), payload(override=[], filter=[BLOCK]), True),
            (payload(filter=[]), blocked, True),
            (payload(filter=[OTHER]), payload(filter=[OTHER, BLOCK]), True),
            (blocked, blocked, False),
            (payload(filter=[mixed]), payload(filter=[rest, BLOCK]), False),
        ):
            with self.subTest(doc=doc):
                count = len(projected["requests"]["payload"]["filter"])
                self.assertEqual(
                    fast_mode._growth(doc, allowed, count), size(projected) - size(doc)
                )

    def test_raw_config_size_survives_decimal_shortening_in_both_modes(self):
        import json
        from unittest.mock import patch
        from cpa_deck import native

        def raw_config(filters, padding=0):
            # The literal number spellings and byte counts are independent of Deck's writer.
            numbers = b"0.000001,-0.000001,0.00001,-0.00001," * 60 + b"10000000000000000"
            return (
                b'{"config-version":8,"requests":{"payload":{"override":[{"params":{"sample":[['
                + numbers
                + b']]}}],"filter":'
                + json.dumps(filters, separators=(",", ":")).encode()
                + b'}},"pad":"'
                + b"x" * padding
                + b'"}'
            )

        def get(method, path, *args, **kwargs):
            self.assertEqual((method, path), ("GET", api.CONFIG))
            if kwargs.get("before_send"):
                kwargs["before_send"]()
            calls.append(method)
            return 200, {"ETag": self.tools.etag}, raw

        mixed = dict(BLOCK, params=["service_tier", "other"])
        rest = dict(BLOCK, params=["other"])
        for backend in (native, api.native):
            for before, after in (([], [BLOCK]), ([mixed], [rest, BLOCK])):
                with (
                    self.subTest(mode=backend.__name__, before=before),
                    patch.object(self.tools, "exchange", get),
                    patch.object(api.native, "_exchange", get),
                ):
                    calls = []
                    self.writer = self.access()
                    if backend is api.native:
                        self.writer.client = None
                    pad = 8193 - len(raw_config(after))
                    raw = raw_config(before, pad)
                    self.assertEqual(len(raw), 8156 if before else 8142)
                    self.assertEqual(len(raw_config(after, pad)), 8193)
                    with patch.object(backend, "MAX_RESPONSE", 8193):
                        command = self.save()
                        self.assertEqual(self.writer.config_size, len(raw))
                    with patch.object(backend, "MAX_RESPONSE", 8192):
                        self.assertEqual(self.preview(), {"capacity": True})
                        self.assertEqual(self.denied(command, 409), "changed")
                    self.assertEqual(calls, ["GET"] * 3)
                    self.assertFalse(self.writer.dispatched)

    def test_normal_config_does_not_reserialize_unrelated_values(self):
        from cpa_deck.managed import fast_mode

        # A non-serializable sentinel makes any whole-document encoding fail.
        doc = {"other": object()}
        self.assertEqual(fast_mode._policy(doc, 2 << 20, 1024), (True, [BLOCK]))
        for size in (None, -1, 0, True):
            self.assertEqual(fast_mode._policy(doc, 2 << 20, size), (True, None))

    def test_cannot_create_an_oversized_filter_or_assume_a_malformed_selector(self):
        self.tools.payload["filter"] = [OTHER] * 4096
        self.assertEqual(self.preview(), {"capacity": True})
        self.tools.payload["filter"] = [dict(OTHER, models=[None])]
        self.assertEqual(self.preview(), {"custom": True})
        self.tools.payload = {
            "override": [
                {"models": BLOCK["models"], "params": {"request": {"service_tier": "priority"}}}
            ]
        }
        self.assertEqual(self.preview(), {"custom": True})
        self.assertEqual(self.tools.generation, 0)

    def test_missing_or_malformed_billing_is_not_assumed_off(self):
        for settings in (
            {},
            {"enabled": False},
            {"enabled": True, "codex_fast_mode_billing": "true"},
        ):
            self.tools.billing_settings = settings
            self.assertIsNone(self.preview()["billing"])
        self.tools.billing_settings = {"enabled": True}
        self.assertIs(self.preview()["billing"], False)
        self.writer.billing = False
        self.assertIsNone(self.preview()["billing"])


class StandaloneFastTests(TestCase):
    def test_follows_per_user_grants_and_retires_on_reassignment(self):
        with site(upstream=True) as s, PoolTools().standalone(s.a) as tools:
            path = PREFIX + "upstream"
            read = dict(action="fast", pool=s.a.number)
            edit(s, "lead", permissions=[k for k in permissions.ACTIONS if k != "fast"])
            self.assertNotIn("fastControl", s.data("/ops-access", MEMBER)["capabilities"])
            self.assertEqual(s.request(path, MEMBER, body=read).status_code, 403)
            self.assertFalse(tools.native)
            edit(s, "lead", "Set")
            self.assertTrue(s.data("/ops-access", MEMBER)["capabilities"]["fastControl"])
            s.state.validate()
            state = s.data(path, MEMBER, body=read)["result"]
            change = dict(read, action="fastSet", version=state["version"], enabled=True)
            self.assertEqual(s.request(path, body=change).status_code, 409)
            edit(s, "daily", "Set")
            self.assertEqual(s.request(path, MEMBER, body=change).status_code, 403)
            edit(s, "lead", "Set")
            self.assertEqual(s.request(path, MEMBER, body=change).status_code, 409)
            self.assertEqual(tools.generation, 0)
            change["version"] = s.data(path, MEMBER, body=read)["result"]["version"]
            self.assertTrue(s.data(path, MEMBER, body=change)["result"]["enabled"])
            self.assertEqual(s.request(path, MEMBER, body=change).status_code, 409)
            edit(s, "advanced", "Set")
            self.assertEqual(s.request(path, MEMBER, body=read).status_code, 403)
            edit(s, "daily", "Set", permissions=["fast"])
            self.assertTrue(s.data(path, MEMBER, body=read)["result"]["enabled"])
            with s.state.db() as db:
                self.assertFalse(
                    db.execute(
                        "SELECT 1 FROM sqlite_master WHERE name='pool_policies_v2'"
                    ).fetchone()
                )
                self.assertTrue(db.execute("SELECT 1 FROM pool_policies_v3").fetchone())
                # A roll-back reader ignores unknown policy tables. Its grant
                # and revoke flows remove the matching name in the same transaction.
                db.execute("DELETE FROM admin_names WHERE email=?", (MEMBER,))
                self.assertFalse(db.execute("SELECT 1 FROM pool_policies_v3").fetchone())
            s.state.validate()
            self.assertEqual(s.request(path, MEMBER, body=read).status_code, 403)
            self.assertEqual(tools.generation, 1)

    def test_disabled_integration_supersedes_even_the_owner(self):
        with site(upstream=False) as s, PoolTools().standalone(s.a) as tools:
            edit(s, "lead")
            for actor in (MEMBER, s.state.roster()["owner"]):
                self.assertNotIn("fastControl", s.data("/ops-access", actor)["capabilities"])
                self.assertEqual(
                    s.request(
                        PREFIX + "upstream", actor, body=dict(action="fast", pool=s.a.number)
                    ).status_code,
                    403,
                )
            self.assertFalse(tools.native)
