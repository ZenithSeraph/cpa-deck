"""One issuance, optional policy, and ordered replacement without live upstreams."""

from unittest import TestCase
from unittest.mock import patch

from cpa_deck import issuance
from cpa_deck.native import BILLING, KEYS, scope
from tests.support import MEMBER, rid, site

LIMITS = dict(amount="12.34", period="weekly", concurrency=3)
PREFIX = "/ops-pool-api/spruce/"


def edit(s, name="daily", action="Add", **extra):
    data = s.data("/ops-api/admins")
    s.data(
        "/ops-api/admins",
        body={
            "action": action,
            "version": data["version"],
            "profile": name,
            "global": False,
            "email": MEMBER,
            "alias": "operator",
            "fullname": "Operator",
            "pools": [s.a.number],
            **extra,
        },
    )


def change(s, policy):
    return s.data(
        "/ops-api/keys/template",
        body=dict(
            pool=s.a.number,
            requestId=rid(),
            template=policy,
            templateVersion=s.directory()["templateVersion"],
        ),
    )["templateVersion"]


class StandaloneToolTests(TestCase):
    def test_quota_refresh_rechecks_identity_and_does_not_report_completion(self):
        from pathlib import Path
        from cpa_deck.metrics import Keeper

        with (
            site(keeper_db=Path(__file__).parent / "unavailable", keeper_refresh=True) as s,
            patch.object(Keeper, "enqueue") as send,
        ):
            path = PREFIX + "quota/refresh"
            command = dict(pool=s.a.number)
            s.grant([s.b.number], permissions=[])
            self.assertFalse(s.data("/ops-access", MEMBER)["pools"][0]["keeperRefresh"])
            self.assertEqual(s.request(path, MEMBER, body=command).status_code, 403)
            self.assertEqual(
                s.request(
                    "/ops-pool-api/ocean/quota/refresh", MEMBER, body=dict(pool=s.b.number)
                ).status_code,
                404,
            )
            s.grant(permissions=[])
            self.assertEqual(s.state.roster()["permissions"][MEMBER], [])
            self.assertTrue(s.data("/ops-access", MEMBER)["pools"][0]["keeperRefresh"])
            self.assertEqual(
                s.request(path, MEMBER, body=dict(command, auth_indexes=["x"])).status_code, 400
            )
            self.assertEqual(s.request(path, MEMBER, body=dict(pool=s.b.number)).status_code, 400)
            self.assertEqual(
                s.request("/ops-api/quota/refresh", MEMBER, body=command).status_code, 404
            )
            send.assert_not_called()
            for confirmed, status in [(2, "queued"), (1, "partial"), (0, "unknown")]:
                send.return_value = dict(requested=2, acknowledged=confirmed)
                reply = s.request(path, MEMBER, body=command)
                self.assertEqual(reply.status_code, 202 if confirmed else 502)
                self.assertEqual(reply.json()["refreshStatus"], status)
            self.assertEqual(send.call_count, 3)
            s.grant([s.b.number], permissions=[])
            self.assertEqual(s.request(path, MEMBER, body=command).status_code, 403)
            self.assertEqual(send.call_count, 3)

    def test_fixed_provider_routes_respect_person_and_pool_in_standalone(self):
        from tests.pool_tools import PoolTools

        with site(upstream=True) as s, PoolTools().standalone(s.a) as tools:
            tools.official_groups()
            s.grant(permissions=[])
            edit(s, "daily", "Set")

            def send(action, **values):
                body = dict(pool=s.a.number, action=action, **values)
                return s.request(PREFIX + "upstream", MEMBER, body=body)

            result = send("providers").json()["result"]
            seen = {p["type"]: p["ref"] for p in result["providers"]}
            self.assertEqual(set(seen), {"moonshotCN", "glm", "glmGlobal", "deepseekCodex"})
            self.assertNotIn("fixture-", str(result))
            for ref in seen.values():
                self.assertEqual(send("providerReveal", ref=ref).status_code, 403)
                self.assertEqual(send("savedModels", ref=ref).status_code, 200)
            self.assertEqual(len(tools.probes), len(seen))
            edit(s, "lead", "Set")
            rows = send("providers").json()["result"]
            ref = next(r["ref"] for r in rows["providers"] if r["type"] == "deepseekCodex")
            self.assertEqual(send("providerEdit", ref=ref, key="", models=[]).status_code, 400)
            self.assertEqual(
                send(
                    "providerAdd",
                    type="deepseekCodex",
                    name="",
                    key="new-sample",
                    version=rows["version"],
                    models=[],
                ).status_code,
                400,
            )
            self.assertEqual(tools.generation, 0)
            self.assertEqual(
                send("providerEdit", ref=ref, key="updated-test", models=None).status_code, 200
            )
            entry = tools.groups["codex"][0]["keys"][0]
            self.assertEqual(
                entry,
                {"api-key": "updated-test", "websockets": False, "disable-codex-cloaking": True},
            )
            self.assertEqual(send("providerDelete", ref=ref).status_code, 409)
            self.assertEqual(tools.generation, 1)

    def test_supplier_and_account_controls_follow_pool_and_person(self):
        import json
        from tests.pool_tools import PoolTools

        with site(upstream=True) as s, PoolTools().standalone(s.a) as tools:
            s.grant(permissions=[])
            pool = s.a.number
            route = PREFIX + "upstream"

            def command(action, **args):
                return s.request(route, MEMBER, body=dict(pool=pool, action=action, **args))

            def result(action, **args):
                reply = command(action, **args)
                self.assertEqual(reply.status_code, 200)
                return reply.json()["result"]

            self.assertEqual(
                set(s.data("/ops-access", MEMBER)["permissions"]),
                {"providerAdd", "oauth", "refresh"},
            )
            self.assertTrue(s.data("/ops-access", MEMBER)["capabilities"]["providerForms"])
            self.assertEqual(command("providerReveal", ref="sample").status_code, 403)
            self.assertEqual(s.state.roster()["permissions"][MEMBER], [])
            edit(s, "daily", "Set")
            self.assertTrue(s.data("/ops-access", MEMBER)["capabilities"]["providerForms"])
            self.assertEqual(s.request(route, MEMBER).status_code, 405)
            self.assertEqual(
                s.request(
                    "/ops-api/upstream", MEMBER, body=dict(pool=pool, action="accounts")
                ).status_code,
                404,
            )
            self.assertEqual(
                s.request(
                    route, MEMBER, body=dict(pool=s.b.number, action="providers")
                ).status_code,
                400,
            )
            self.assertEqual(
                s.request(
                    "/ops-pool-api/ocean/upstream", body=dict(pool=s.b.number, action="providers")
                ).status_code,
                403,
            )
            self.assertFalse(tools.native)
            listing = result("providers")
            self.assertNotIn("nativeOnly", listing)
            self.assertEqual(listing["skipped"], 1)
            self.assertNotIn(tools.provider, json.dumps(listing))
            ref = listing["providers"][0]["ref"]
            self.assertEqual(command("providerReveal", ref=ref).status_code, 403)
            self.assertEqual(
                command("providerEdit", ref=ref, key="next-sample", models=None).status_code, 403
            )
            account = result("accounts")["accounts"][0]
            self.assertNotIn("note", account)
            self.assertEqual(
                command("accountStatus", ref=account["ref"], disabled=True).status_code, 403
            )
            self.assertEqual(result("accountModels", ref=account["ref"])["models"][0], tools.model)
            preview = result("accountTest", ref=account["ref"])
            self.assertFalse(tools.saved)
            self.assertTrue(
                result("accountTest", ref=account["ref"], ticket=preview["ticket"])["tested"]
            )
            self.assertEqual(
                command("accountTest", ref=account["ref"], ticket=preview["ticket"]).status_code,
                409,
            )
            self.assertEqual(len(tools.saved), 1)
            edit(s, "advanced", "Set")
            self.assertEqual(
                command("providerEdit", ref=ref, key="next-sample", models=None).status_code, 409
            )
            ref = result("providers")["providers"][0]["ref"]
            self.assertEqual(command("providerReveal", ref=ref).status_code, 403)
            self.assertTrue(
                result("providerEdit", ref=ref, key="next-sample", models=None)["changed"]
            )
            account = result("accounts")["accounts"][0]
            self.assertEqual(account["note"], tools.private)
            self.assertTrue(
                result("accountEdit", ref=account["ref"], priority=3, note="edited")["changed"]
            )
            self.assertEqual(command("accountDelete", ref=account["ref"]).status_code, 403)
            edit(s, "lead", "Set")
            ref = result("providers")["providers"][0]["ref"]
            self.assertEqual(result("providerReveal", ref=ref)["secret"], "next-sample")
            account = result("accounts")["accounts"][0]
            self.assertTrue(result("accountStatus", ref=account["ref"], disabled=True)["changed"])
            self.assertEqual(
                command("accountStatus", ref=account["ref"], disabled=False).status_code, 409
            )
            self.assertEqual(len(tools.probes), 0)

    def test_reveal_requires_permission_writable_keys_and_the_current_member(self):
        for writable in (True, False):
            with site(keys_write=writable) as s:
                edit(s)
                key = s.directory()["keys"][0]
                body = dict(
                    pool=s.a.number,
                    keyId=key["id"],
                    memberId=key["memberId"],
                    memberVersion=key["memberVersion"],
                )

                def reveal(**change):
                    return s.request(PREFIX + "keys/reveal", MEMBER, body=body | change)

                self.assertEqual(reveal().status_code, 403)
                edit(s, "lead", "Set")
                self.assertEqual(reveal().status_code, 200 if writable else 403)
                if writable:
                    self.assertIn(reveal().json()["result"]["secret"], s.cpa.keys)
                    for invalid in (
                        dict(memberVersion=True),
                        dict(memberId=None),
                        dict(memberVersion=0),
                    ):
                        self.assertEqual(reveal(**invalid).status_code, 409)
                    edit(s, "lead", "Set", permissions=[])
                    self.assertEqual(reveal().status_code, 403)


class TemplateTests(TestCase):
    def test_malformed_never_implies_unlimited(self):
        self.assertEqual(issuance.template("a", {})["template"], issuance.UNLIMITED)
        for raw in (None, [], {}, 0, {"policy": None}, {"policy": LIMITS, "revision": "bad"}):
            with self.assertRaises(ValueError):
                issuance.template("a", {"a": raw})
        for raw in (
            None,
            [],
            {},
            dict(LIMITS, extra=True),
            dict(LIMITS, period="hour"),
            *(dict(LIMITS, amount=v) for v in (0.5, None, "0", "1e3", "0.001", "1000001", True)),
            *(dict(LIMITS, concurrency=v) for v in (False, "3", -1, 10001)),
        ):
            with self.assertRaises(ValueError):
                issuance.normalize(raw)

    def test_template_version_is_bound_even_after_restore(self):
        with site() as s:
            old = s.create()
            stale = dict(old, templateVersion=s.directory()["templateVersion"])
            change(s, LIMITS)
            change(s, issuance.UNLIMITED)
            self.assertNotEqual(stale["templateVersion"], s.directory()["templateVersion"])
            for body in old, stale:
                self.assertEqual(s.request("/ops-api/keys/create", body=body).status_code, 409)
            self.assertFalse(any(method != "GET" for method, _ in s.cpa.trace))

    def test_daily_cannot_see_or_override_limits_and_advanced_can_rotate(self):
        with site() as s:
            edit(s)
            rev = change(s, LIMITS)
            create = dict(s.create(), templateVersion=rev)
            for path in ("template", "limits"):
                self.assertEqual(
                    s.request(PREFIX + "keys/" + path + "?pool=" + s.a.number, MEMBER).status_code,
                    403,
                )
            self.assertEqual(
                s.request(
                    PREFIX + "keys/create", MEMBER, dict(create, override=issuance.UNLIMITED)
                ).status_code,
                403,
            )
            issued = s.data(PREFIX + "keys/create", MEMBER, create)
            self.assertNotIn("template", issued)
            self.assertEqual(s.cpa.active[scope(issued["apiKey"])]["concurrency_limit"], 3)
            self.assertEqual(s.cpa.submitted_window["period_seconds"], 604800)
            member = s.directory()["keys"][-1]["memberId"]
            rotate = dict(
                pool=s.a.number,
                requestId=rid(),
                keyId=issued["keyId"],
                templateVersion=rev,
                configVersion=s.directory()["configVersion"],
            )
            self.assertEqual(s.request(PREFIX + "keys/rotate", MEMBER, rotate).status_code, 403)
            edit(s, "advanced", "Set")
            replaced = s.data(
                PREFIX + "keys/rotate", MEMBER, dict(rotate, override=issuance.UNLIMITED)
            )
            self.assertNotIn(issued["apiKey"], s.cpa.keys)
            self.assertEqual(s.cpa.keys[-1], replaced["apiKey"])
            self.assertEqual(s.directory()["keys"][-1]["memberId"], member)
            self.assertNotIn("plan_id", s.cpa.active[scope(replaced["apiKey"])])
            self.assertEqual(s.cpa.trace.count(("PUT", KEYS)), 3)
            receipt = s.data(
                PREFIX + "operations",
                MEMBER,
                dict(pool=s.a.number, requestId=rotate["requestId"], action="rotate"),
            )
            self.assertEqual(receipt["operationStatus"], "succeeded")
            self.assertNotIn("apiKey", receipt)
            for actor, expected in ((MEMBER, rotate["requestId"]), (None, None)):
                path = PREFIX + "operations"
                data = s.data(path, actor) if actor else s.data(path)
                event = next(row for row in data["events"] if row["kind"] == "rotate")
                self.assertEqual(event["title"], "轮换 Key")
                self.assertEqual(event.get("receipt"), expected)

    def test_rotation_without_limits_uses_only_the_current_template_version(self):
        with site() as s:
            edit(s, permissions=["issue", "revoke"])
            initial = s.directory()["templateVersion"]
            issued = s.data(
                PREFIX + "keys/create", MEMBER, dict(s.create(), templateVersion=initial)
            )
            before = s.directory()
            revision = change(s, LIMITS)
            path = PREFIX + "keys?pool=" + s.a.number + "&view=members"
            current = s.data(path, MEMBER)
            self.assertNotIn("template", current)
            self.assertNotIn("concurrencyLimit", current["keys"][-1])
            self.assertEqual(current["configVersion"], before["configVersion"])
            self.assertEqual(current["templateVersion"], revision)
            self.assertEqual(
                s.request(PREFIX + "keys/template?pool=" + s.a.number, MEMBER).status_code, 403
            )
            command = dict(
                pool=s.a.number,
                requestId=rid(),
                keyId=issued["keyId"],
                configVersion=current["configVersion"],
                templateVersion=initial,
            )
            url = PREFIX + "keys/rotate"
            self.assertEqual(s.request(url, MEMBER, command).status_code, 409)
            self.assertEqual(s.cpa.trace.count(("PUT", KEYS)), 1)
            self.assertIn(issued["apiKey"], s.cpa.keys)
            command.update(templateVersion=revision, requestId=rid())
            denied = dict(command, override=issuance.UNLIMITED, requestId=rid())
            self.assertEqual(s.request(url, MEMBER, denied).status_code, 403)
            self.assertEqual(s.cpa.trace.count(("PUT", KEYS)), 1)
            result = s.data(url, MEMBER, command)
            self.assertNotIn("template", result)
            self.assertNotIn(issued["apiKey"], s.cpa.keys)
            self.assertEqual(s.cpa.active[scope(result["apiKey"])]["concurrency_limit"], 3)
            self.assertEqual(s.cpa.trace.count(("PUT", KEYS)), 3)

    def test_template_only_cannot_read_or_change_an_existing_limit(self):
        with site() as s:
            edit(s, permissions=["template"])
            self.assertEqual(
                s.request(PREFIX + "keys/limits?pool=" + s.a.number, MEMBER).status_code, 403
            )
            command = dict(
                pool=s.a.number,
                requestId=rid(),
                template=LIMITS,
                templateVersion=s.directory()["templateVersion"],
            )
            saved = s.data(PREFIX + "keys/template", MEMBER, command)
            self.assertEqual(saved["template"], LIMITS)
            self.assertEqual(s.request(PREFIX + "keys/template", MEMBER, command).status_code, 409)
            self.assertEqual(s.request(PREFIX + "keys/create", MEMBER, s.create()).status_code, 403)
            self.assertFalse(any(method != "GET" for method, _ in s.cpa.trace))

    def test_only_top_level_billing_failures_stop_provisioning(self):
        from cpa_deck.cpa_api import billing_reply

        for body in ({}, {"status": "ok", "error": None}, {"keys": [{"status": "failed"}]}):
            self.assertIs(billing_reply(body), body)
        for body in (
            {"status": " FAILED "},
            {"status": 502},
            {"status": "aborted"},
            {"ok": False},
            {"success": 0},
            {"error": "unconfirmed"},
            [],
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                billing_reply(body)

    def test_membership_accepts_legacy_rows_without_treating_unknown_flags_as_live(self):
        from cpa_deck.cpa_api import billing_scopes

        rows = {
            "legacy": {},
            "new": dict(in_config=True, deleted_at=None),
            "departed": dict(in_config=False),
            "gone": dict(deleted_at="2026-01-01T00:00:00Z"),
            "removed": dict(in_config=False, deleted_at=123),
        }
        self.assertEqual(billing_scopes(rows), {"legacy", "new"})
        for field, values in (
            ("in_config", [0, 1, None, [], {}, "false", "true"]),
            ("deleted_at", [False, 0, -1, "unknown", [], {}]),
        ):
            for val in values:
                with self.subTest(field=field, value=val), self.assertRaises(ValueError):
                    billing_scopes({"unknown": {field: val}})

    def test_partial_rotation_never_retires_before_limits_or_repeats(self):
        for step in ("plan", "remove", "receipt", "readback", "drift"):
            with self.subTest(step=step), site() as s:
                issued = s.data("/ops-api/keys/create", body=s.create())
                rev = change(s, LIMITS)
                rotate = dict(
                    pool=s.a.number,
                    requestId=rid(),
                    keyId=issued["keyId"],
                    templateVersion=rev,
                    configVersion=s.directory()["configVersion"],
                )
                answer = s.cpa.answer

                apply = issuance.Provision.apply

                def after_apply(provision, *args):
                    apply(provision, *args)
                    if step == "drift":
                        s.cpa.active[provision.sid]["concurrency_limit"] = 0

                def flaky(req):
                    status, data = answer(req)
                    if req.command == "POST" and req.path == BILLING + "/plans":
                        if step == "plan":
                            return 503, {}
                        if step == "receipt":
                            return 200, dict(status=" FAILED ")
                        if step == "remove":
                            s.cpa.reject_put = True
                    if step == "readback" and req.path == BILLING + "/keys" and s.cpa.plans:
                        return status, dict(data, success=False)
                    return status, data

                with (
                    patch.object(s.cpa, "answer", flaky),
                    patch.object(issuance.Provision, "apply", after_apply),
                ):
                    result = s.request("/ops-api/keys/rotate", body=rotate)
                    self.assertEqual(result.json()["code"], "pending")
                    self.assertNotIn("apiKey", result.json())
                    self.assertIn(issued["apiKey"], s.cpa.keys)
                    self.assertEqual(s.state.pending(s.a.id), rotate["requestId"])
                    before = list(s.cpa.trace)
                    self.assertEqual(
                        s.request("/ops-api/keys/rotate", body=rotate).status_code, 409
                    )
                    self.assertEqual(before, s.cpa.trace)
                    self.assertEqual(before.count(("POST", BILLING + "/plans")), 1)
