"""Native v8 routing forms. Use fixture management responses, never a live key."""

from copy import deepcopy
from unittest import TestCase

from cpa_deck.managed import deck_upstream as api
from tests.pool_tools import PoolTools
from tests.support import MEMBER, site
from tests.test_issuance import PREFIX, edit


class RoutingTests(TestCase):
    def setUp(self):
        self.site = self.enterContext(site(upstream=True))
        self.pool = self.site.a.number
        self.native = self.enterContext(PoolTools().standalone(self.site.a))
        edit(self.site, "advanced")

    def send(self, op="routeView", status=200, **fields):
        command = dict(pool=self.pool, action=op, **fields)
        response = self.site.request(PREFIX + "upstream", MEMBER, body=command)
        self.assertEqual(response.status_code, status, op)
        return response.json().get("result", {})

    def change(self, op, **fields):
        version = self.send()["version"]
        self.assertEqual(self.send(op, version=version, **fields), {"changed": True})

    def modify(self, op, index, status=200, **fields):
        current = self.send()
        return self.send(
            op,
            status,
            version=current["version"],
            ref=current["routes"][index]["ref"],
            **fields,
        )

    def test_multiple_accounts_and_providers_keep_their_native_settings(self):
        state = self.send()
        self.assertEqual(state["mode"], "round-robin")
        self.assertTrue(state["writable"])
        self.assertEqual([r["kind"] for r in state["routes"]], ["account", "account", "provider"])
        self.assertEqual(state["catalogs"], [[self.native.model]])
        self.assertEqual(state["skipped"], 1)
        for private in (
            self.native.private,
            self.native.provider,
            self.native.client,
            self.native.etag,
            "other.example.com",
            "auth_index",
        ):
            self.assertNotIn(private, str(state))
        self.assertEqual(len(self.native.native), 2)
        self.modify("routeWeight", 0, 400, weight=5)
        self.modify("routePriority", 0, 400, priority=True)
        self.modify("routePriority", 0, priority=-2)
        self.assertEqual(self.native.files[0]["priority"], -2)
        self.assertEqual(self.native.files[1]["priority"], 1)
        self.send("routeMode", 409, version=state["version"], mode="fill-first")
        self.change("routeMode", mode="weighted-round-robin")
        original = deepcopy(self.native.groups)
        self.modify("routePriority", 2, priority=5)
        self.modify("routeWeight", 2, weight=7)
        original[self.native.family][0]["priority"] = 5
        original[self.native.family][0]["keys"][0]["weight"] = 7
        self.assertEqual(self.native.groups, original)
        self.modify("routeWeight", 1, weight=4)
        self.assertEqual(self.native.files[1]["weight"], 4)
        self.assertEqual(self.native.generation, 3)
        self.assertFalse(self.native.probes)

    def test_default_fields_affinity_and_strict_rules(self):
        self.native.routing.clear()
        state = self.send()
        self.assertEqual(
            state["affinity"], dict(enabled=False, ttl="1h", subagents=True, rebind="any")
        )
        self.assertFalse(self.native.routing)
        self.change("routeAffinity", changes=dict(enabled=True))
        self.assertEqual(self.native.routing, {"session-affinity": True})
        for invalid in (
            dict(enabled=0),
            dict(enabled=False, subagents=False),
            dict(ttl="0h"),
            dict(ttl="30"),
            dict(unknown=True),
            dict(rebind="never"),
        ):
            self.send("routeAffinity", 400, version=self.send()["version"], changes=invalid)
        self.change("routeAffinity", changes=dict(ttl="30m", subagents=False, rebind="quota"))
        self.assertEqual(
            self.send()["affinity"],
            dict(enabled=True, ttl="30m", subagents=False, rebind="quota"),
        )
        self.native.routing["session-affinity-rebind-on-models"] = ["protected"]
        state = self.send()
        self.assertTrue(state["strict"])
        self.assertNotIn("protected", str(state["affinity"]))
        self.send("routeAffinity", 409, version=state["version"], changes=dict(enabled=False))
        self.assertEqual(self.native.generation, 2)

    def test_unknown_contract_and_group_priority_remain_read_only(self):
        for release in ("", "v8.1.30", "v8.1.40-dev", "v9.0.0"):
            self.native.release = release
            state = self.send()
            self.assertFalse(state["writable"])
            self.send("routeMode", 409, version=state["version"], mode="fill-first")
        self.native.release = "v8.1.40"
        self.native.routing["strategy"] = "custom"
        self.assertFalse(self.send()["writable"])
        self.native.routing["strategy"] = "round-robin"
        self.native.groups[self.native.family][0]["keys"].append({"api-key": "fixture-extra"})
        self.assertTrue(self.send()["routes"][2]["groupPriority"])
        self.modify("routePriority", 2, 403, priority=5)
        self.assertEqual(self.native.generation, 0)

    def test_exclusion_and_restoration_require_separate_authority(self):
        self.change("routeMode", mode="weighted-round-robin")
        self.modify("routeWeight", 0, 403, weight=0)
        self.native.files[0]["weight"] = 0
        self.modify("routeWeight", 0, 403, weight=1)
        self.send("routeMode", 403, version=self.send()["version"], mode="fill-first")
        self.native.files[0].pop("weight")
        self.native.groups[self.native.family][1]["keys"][0]["weight"] = -1
        self.assertTrue(self.send()["exclusions"])
        self.send("routeMode", 403, version=self.send()["version"], mode="round-robin")
        self.assertEqual(self.native.generation, 1)
        edit(self.site, "lead", "Set")
        self.change("routeMode", mode="fill-first")
        self.assertEqual(self.native.generation, 2)

    def test_last_upstream_confirmation_is_bound_to_the_action_and_snapshot(self):
        self.native.files.pop()
        self.native.groups.clear()
        account = self.send("accounts")["accounts"][0]["ref"]
        self.send("accountStatus", 403, ref=account, disabled=True)
        self.assertFalse(self.native.files[0]["disabled"])
        edit(self.site, "lead", "Set")
        ref = self.send("accounts")["accounts"][0]["ref"]
        first = self.send("accountStatus", ref=ref, disabled=True)
        self.assertEqual(set(first), {"lastTicket"})
        self.send("accountDelete", 409, ref=ref, ticket=first["lastTicket"])
        self.native.generation += 1
        self.send("accountStatus", 409, ref=ref, disabled=True, ticket=first["lastTicket"])
        self.assertFalse(self.native.files[0]["disabled"])
        command = dict(ref=ref, disabled=True)
        ticket = self.send("accountStatus", **command)["lastTicket"]
        self.assertTrue(self.send("accountStatus", **command, ticket=ticket)["changed"])
        self.assertTrue(self.native.files[0]["disabled"])
        self.send("accountStatus", 409, **command, ticket=ticket)
        self.assertEqual([m for m, _ in self.native.native if m != "GET"], ["PATCH"])

    def test_last_check_also_covers_mode_weight_and_provider_removal(self):
        edit(self.site, "lead", "Set")
        self.native.files.clear()
        key = self.native.groups[self.native.family][0]["keys"][0]
        key["weight"] = 0
        state = self.send()
        mode = dict(version=state["version"], mode="weighted-round-robin")
        confirm = self.send("routeMode", **mode)
        self.assertEqual(set(confirm), {"lastTicket"})
        self.assertFalse(self.native.generation)
        self.send("routeMode", **mode, ticket=confirm["lastTicket"])
        self.modify("routeWeight", 0, weight=1)
        confirm = self.modify("routeWeight", 0, weight=0)
        self.assertEqual(set(confirm), {"lastTicket"})
        ref = self.send("providers")["providers"][0]["ref"]
        confirm = self.send("providerDelete", ref=ref)
        self.assertEqual(set(confirm), {"lastTicket"})
        self.assertEqual(self.native.generation, 2)
        self.send("providerDelete", ref=ref, ticket=confirm["lastTicket"])
        self.assertEqual(self.native.generation, 3)
        self.assertFalse(self.send()["routes"])

    def test_rights_are_scoped_and_snapshot_is_bound_to_actor(self):
        before = self.send()
        edit(self.site, "daily", "Set")
        self.send(status=403)
        self.send("routeMode", 403, version=before["version"], mode="fill-first")
        edit(self.site, "advanced", "Set", permissions=["routeView"])
        self.send("routeMode", 403, version=self.send()["version"], mode="fill-first")
        edit(self.site, "advanced", "Set", permissions=["routeMode"])
        self.send("routeMode", 403, version=before["version"], mode="fill-first")
        self.assertFalse(self.native.generation)

    def test_shared_instances_block_native_writes_before_dispatch(self):
        access = api.Access(
            dict(id="8317", slug="spruce", port=8317),
            "person",
            ["routeView", "routeMode"],
            "",
            lambda: True,
            False,
            client=self,
            shared=True,
        )
        command = dict(pool="8317", action="routeMode", mode="fill-first", version="1" * 64)
        with self.assertRaises(api.Refused) as caught:
            api.perform(access, command)
        self.assertEqual(caught.exception.reason, "shared")
        self.assertFalse(access.dispatched)

    def test_saved_test_binds_the_confirmed_billing_instance(self):
        ref = self.send("accounts")["accounts"][0]["ref"]
        ticket = self.send("accountTest", ref=ref)["ticket"]
        self.native.plugin["runtime_generation"] += 1
        self.send("accountTest", 409, ref=ref, ticket=ticket)
        self.native.plugin["management_routes"].pop()
        self.assertEqual(self.send("accountTest", 409, ref=ref), {"reason": "testUnavailable"})
        self.assertFalse(self.native.saved)
        self.assertTrue(all(path.startswith("/v8/management/") for _, path in self.native.native))
