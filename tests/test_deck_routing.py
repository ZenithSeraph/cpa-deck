"""Native v8 routing forms. Use fixture management responses, never a live key."""

from copy import deepcopy
from unittest import TestCase

from cpa_deck import cpa_api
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

    def writes(self):
        return [call for call in self.native.native if call[0] != "GET"]

    def step(self, op, version, target, **fields):
        before = self.writes()
        reply = self.send(op, version=version, **fields)
        self.assertEqual(self.writes(), [*before, target])
        state = self.send()
        self.assertNotEqual(state["version"], version)
        self.assertEqual(reply, {"changed": True, "version": state["version"]})
        return state

    def neutral(self):
        for item in self.native.files:
            item["priority"] = 0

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
        self.modify("routePriority", 0, 400, priority=-2)
        self.assertFalse(self.writes())
        self.native.groups[self.native.family][0]["priority"] = 5
        version = self.send()["version"]
        mode = "weighted-round-robin"
        patch = ("PATCH", cpa_api.CREDENTIALS + "/fields")
        put = ("PUT", api.CONFIG + "/api-keys/" + self.native.family)
        self.send("routeLevel", 409, version=version, mode=mode, index=1)
        self.send("routeLevel", 400, version=version, mode=mode, index=False)
        self.send("routeLevel", 400, version=version, mode="fill-first", index=0)
        for index, target in enumerate([patch, patch, put]):
            self.send("routeMode", 409, version=version, mode=mode, weights=[1, 1, 1])
            saved = self.step("routeLevel", version, target, mode=mode, index=index)
            self.send("routeLevel", 409, version=version, mode=mode, index=index)
            self.assertEqual(saved["mode"], "round-robin")
            self.assertEqual(saved["routes"][index]["priority"], 0)
            version = saved["version"]
        self.send("routeMode", 409, version=state["version"], mode="fill-first")
        self.change("routeMode", mode=mode, weights=[1, 1, 1])
        original = deepcopy(self.native.groups)
        self.modify("routeWeight", 2, weight=7)
        original[self.native.family][0]["keys"][0]["weight"] = 7
        self.assertEqual(self.native.groups, original)
        self.modify("routeWeight", 1, weight=4)
        self.assertEqual(self.native.files[1]["weight"], 4)
        self.assertEqual(self.native.generation, 3)
        self.assertFalse(self.native.probes)

    def test_distribution_clears_only_movable_rows_and_never_resets_weights(self):
        self.native.routing["strategy"] = "fill-first"
        self.native.files[0].update(priority=-3, weight=9)
        self.native.files[1]["disabled"] = True
        group = self.native.groups[self.native.family][0]
        group["keys"].append({"api-key": "fixture-extra"})
        group["priority"] = 4
        original = deepcopy(self.native.groups)
        version = self.send()["version"]
        self.send("routeMode", 409, version=version, mode="round-robin")
        self.assertFalse(self.writes())
        patch = ("PATCH", cpa_api.CREDENTIALS + "/fields")
        saved = self.step("routeLevel", version, patch, mode="round-robin", index=0)
        self.assertEqual([row["priority"] for row in saved["routes"]], [0, 1, 4, 4])
        self.assertEqual(self.native.files[0]["weight"], 9)
        self.change("routeMode", mode="round-robin")
        self.assertEqual(self.native.groups, original)
        self.assertEqual(self.writes(), [patch, ("PATCH", api.CONFIG)])

    def test_normalizing_the_current_strategy_rejects_a_reordered_readback(self):
        command = dict(version=self.send()["version"], mode="round-robin", index=0)

        def reorder():
            if self.native.native[-1][0] == "PATCH":
                self.native.after_read = None
                self.native.files.reverse()

        self.native.after_read = reorder
        self.assertEqual(self.send("routeLevel", 502, **command), {"reason": "unconfirmed"})
        self.send("routeLevel", 409, **command)
        self.assertEqual(self.writes(), [("PATCH", cpa_api.CREDENTIALS + "/fields")])
        self.assertEqual([row["priority"] for row in self.native.files], [1, 0])

    def test_omitted_default_only_applies_to_the_requested_provider(self):
        self.neutral()
        self.native.groups[self.native.family][0]["priority"] = 5

        def omit_default():
            if self.native.native[-1][0] == "PUT":
                self.native.after_read = None
                self.native.groups[self.native.family][0].pop("priority")

        self.native.after_read = omit_default
        put = ("PUT", api.CONFIG + "/api-keys/" + self.native.family)
        state = self.step("routeLevel", self.send()["version"], put, mode="round-robin", index=2)
        self.assertEqual(state["routes"][2]["priority"], 0)
        self.native.groups[self.native.family][0]["priority"] = 4

        def change_sibling():
            if self.native.native[-1][0] == "PUT":
                omit_default()
                self.native.groups[self.native.family][1]["name"] = "Changed"

        self.native.after_read = change_sibling
        self.send("routeLevel", 502, version=self.send()["version"], mode="round-robin", index=2)
        self.assertEqual(self.writes(), [put, put])

    def test_leveling_requires_current_pool_strategy_and_order_permissions(self):
        for missing in ("routePriority", "routeView", "routeMode", "routeWeight"):
            rights = ["routePriority", "routeView", "routeMode", "routeWeight"]
            rights.remove(missing)
            edit(self.site, "advanced", "Set", permissions=rights)
            version = self.send()["version"] if "routeView" in rights else "1" * 64
            self.send("routeLevel", 403, version=version, mode="weighted-round-robin", index=0)
            if missing == "routePriority":
                self.send("routePrepare", 403, version=version, weights=[2, 1, 1])
        self.assertFalse(self.writes())

    def test_weight_preparation_requires_one_confirmation_per_write_and_an_explicit_switch(self):
        self.neutral()
        plan = dict(weights=[3, 2, 7])
        mode = dict(mode="weighted-round-robin", **plan)
        old = deepcopy(self.native.routing)
        files, groups = deepcopy(self.native.files), deepcopy(self.native.groups)
        version = self.send()["version"]
        self.send("routeMode", 409, version=version, **mode)
        self.assertFalse(self.writes())
        patch = ("PATCH", cpa_api.CREDENTIALS + "/fields")
        put = ("PUT", api.CONFIG + "/api-keys/" + self.native.family)
        for index, target in enumerate((patch, patch, put)):
            state = self.step("routePrepare", version, target, **plan)
            if index < 2:
                files[index]["weight"] = plan["weights"][index]
            else:
                groups[self.native.family][0]["keys"][0]["weight"] = 7
            self.assertEqual((self.native.files, self.native.groups), (files, groups))
            self.assertEqual(self.native.routing, old)
            self.send("routePrepare", 409, version=version, **plan)
            version = state["version"]
            if index < 2:
                self.send("routeMode", 409, version=version, **mode)
        self.send("routePrepare", 400, version=version, **plan)
        self.send("routeMode", 409, version=version, mode=mode["mode"], weights=[2, 3, 7])
        self.assertEqual(self.writes(), [patch, patch, put])
        self.assertEqual(self.send("routeMode", version=version, **mode), {"changed": True})
        self.assertEqual(self.native.routing, {**old, "strategy": mode["mode"]})
        self.send("routePrepare", 409, version=self.send()["version"], weights=[8, 2, 7])
        self.change("routeMode", mode="round-robin")
        self.assertEqual(self.native.routing, old)
        self.assertEqual((self.native.files, self.native.groups), (files, groups))
        self.assertEqual(self.writes(), [patch, patch, put] + [("PATCH", api.CONFIG)] * 2)

    def test_weight_vector_is_complete_and_bound_to_the_displayed_order(self):
        version = self.send()["version"]
        switch = dict(mode="weighted-round-robin", version=version)
        self.send("routeMode", 400, **switch)
        self.send("routeMode", 400, mode="fill-first", version=version, weights=[1, 1, 1])
        self.send("routePrepare", 400, version=version, weights=[1, 1, 1])
        self.send("routeOrder", 409, version=version, priorities=[3, 2, 1])
        invalid_vectors = (
            None,
            {},
            [],
            [2, 1],
            [2, 1, 1, 1],
            [2, 1, True],
            [2, 1, ""],
            [2, 1, -1],
            [2, 1, 1_000_001],
        )
        for invalid in invalid_vectors:
            with self.subTest(weights=invalid):
                self.send("routePrepare", 400, version=version, weights=invalid)
                self.send("routeMode", 400, **switch, weights=invalid)
        self.send("routePrepare", 403, version=version, weights=[2, 1, 0])
        self.send("routeMode", 403, **switch, weights=[1, 1, 0])
        self.native.files.reverse()
        self.assertNotEqual(self.send()["version"], version)
        self.send("routePrepare", 409, version=version, weights=[3, 2, 1])
        self.send("routeMode", 409, **switch, weights=[1, 1, 1])
        self.assertFalse(self.writes())

    def test_fill_order_preserves_unchanged_rows_and_rejects_an_invalid_tail_before_writing(self):
        self.native.routing["strategy"] = "fill-first"
        self.native.files[1]["disabled"] = True
        self.native.files[0]["weight"] = 8
        self.native.groups[self.native.family][0]["keys"].append({"api-key": "fixture-extra"})
        current = self.send()
        version = current["version"]
        self.assertEqual([row["priority"] for row in current["routes"]], [1, 1, 0, 0])
        for invalid in ([2, 1, 0], [2, 1, 0, False], [10000, 1, 0, 0], [1, 1, 0, 0]):
            self.send("routeOrder", 400, version=version, priorities=invalid)
        for locked in ([2, 0, 0, 0], [2, 1, 0, 1]):
            self.send("routeOrder", 403, version=version, priorities=locked)
        self.modify("routePriority", 1, 400, priority=2)
        self.assertFalse(self.writes())
        untouched = deepcopy(self.native.files[1])
        before = deepcopy(self.native.groups)
        command = dict(priorities=[-2, 1, 0, 0])
        patch = ("PATCH", cpa_api.CREDENTIALS + "/fields")
        state = self.step("routeOrder", version, patch, **command)
        self.assertEqual([row["priority"] for row in state["routes"]], command["priorities"])
        self.assertEqual(self.native.files[0]["weight"], 8)
        self.assertEqual(self.native.files[1], untouched)
        self.assertEqual(self.native.groups, before)
        self.send("routeOrder", 409, version=version, **command)
        self.assertEqual(self.writes(), [patch])

    def test_weight_preparation_stops_if_the_credential_order_changes_during_readback(self):
        version = self.send()["version"]

        def reorder_after_write():
            if self.native.native[-1][0] == "PATCH":
                self.native.after_read = None
                self.native.files.reverse()

        self.native.after_read = reorder_after_write
        command = dict(weights=[5, 3, 2], version=version)
        result = self.send("routePrepare", 502, **command)
        self.assertEqual(result, {"reason": "unconfirmed"})
        self.assertEqual([row.get("weight") for row in self.native.files], [None, 5])
        self.send("routePrepare", 409, **command)
        self.assertEqual(self.writes(), [("PATCH", cpa_api.CREDENTIALS + "/fields")])
        self.assertEqual(self.native.routing["strategy"], "round-robin")

    def test_entering_weighted_rechecks_credentials_after_the_config_write(self):
        self.neutral()
        version = self.send()["version"]

        def exclude_after_write():
            if self.native.native[-1][0] == "PATCH":
                self.native.after_read = None
                self.native.files[0]["weight"] = 0

        self.native.after_read = exclude_after_write
        command = dict(mode="weighted-round-robin", version=version, weights=[1, 1, 1])
        self.assertEqual(self.send("routeMode", 502, **command), {"reason": "unconfirmed"})
        self.assertEqual(self.native.routing["strategy"], command["mode"])
        self.send("routeMode", 409, **command)
        self.assertEqual(self.writes(), [("PATCH", api.CONFIG)])

    def test_preparation_and_order_require_their_own_grants(self):
        for missing in ("routeMode", "routeWeight", "routeView"):
            rights = ["routeMode", "routeWeight", "routeView"]
            rights.remove(missing)
            edit(self.site, "advanced", "Set", permissions=rights)
            version = self.send()["version"] if "routeView" in rights else "1" * 64
            self.send("routePrepare", 403, version=version, weights=[2, 1, 1])
            self.send(
                "routeMode", 403, version=version, mode="weighted-round-robin", weights=[1] * 3
            )
        self.native.routing["strategy"] = "fill-first"
        edit(self.site, "advanced", "Set", permissions=["routeView", "routeMode", "routeWeight"])
        self.send("routeOrder", 403, version=self.send()["version"], priorities=[3, 2, 1])
        self.assertFalse(self.writes())

    def test_fill_first_draft_binds_the_next_confirmation_to_unchanged_rows(self):
        before = self.send()
        saved = self.step("routeMode", before["version"], ("PATCH", api.CONFIG), mode="fill-first")
        self.assertEqual(saved["mode"], "fill-first")
        self.assertEqual(
            [r["priority"] for r in saved["routes"]], [r["priority"] for r in before["routes"]]
        )
        self.send("routeOrder", 409, version=before["version"], priorities=[3, 2, 1])
        self.native.files.reverse()
        self.send("routeOrder", 409, version=saved["version"], priorities=[3, 2, 1])
        self.assertEqual(self.writes(), [("PATCH", api.CONFIG)])

    def test_fill_first_mode_alone_does_not_grant_priority_edits(self):
        edit(self.site, "advanced", "Set", permissions=["routeView", "routeMode"])
        self.change("routeMode", mode="fill-first")
        self.send("routeOrder", 403, version=self.send()["version"], priorities=[3, 2, 1])
        self.assertEqual(self.writes(), [("PATCH", api.CONFIG)])

    def test_fill_first_draft_cannot_continue_across_a_reordered_directory(self):
        version = self.send()["version"]

        def reorder_after_write():
            if self.native.native[-1][0] == "PATCH":
                self.native.after_read = None
                self.native.files.reverse()

        self.native.after_read = reorder_after_write
        result = self.send("routeMode", 502, version=version, mode="fill-first")
        self.assertEqual(result, {"reason": "unconfirmed"})
        self.assertEqual(self.native.routing["strategy"], "fill-first")
        self.assertEqual(self.writes(), [("PATCH", api.CONFIG)])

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

    def test_affinity_activation_is_one_conditional_patch_with_only_supported_options(self):
        state = self.send()
        self.send("routeAffinity", 409, version=state["version"], changes={"ttl": "5m"})
        draft = dict(enabled=True, ttl="15m", subagents=False, rebind="quota")
        for invalid in (dict(ttl="0s"), dict(subagents=0), dict(rebind="other")):
            self.send("routeAffinity", 400, version=state["version"], changes=draft | invalid)
        self.assertEqual(self.writes(), [])
        self.send("routeAffinity", version=state["version"], changes=draft)
        self.assertEqual(self.writes(), [("PATCH", api.CONFIG)])
        self.assertEqual(self.send()["affinity"], draft)
        self.send("routeAffinity", 409, version=state["version"], changes=draft)
        self.change("routeAffinity", changes=dict(enabled=False))
        self.assertEqual(self.send()["affinity"], draft | {"enabled": False})
        self.assertEqual(self.writes(), [("PATCH", api.CONFIG)] * 2)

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
        self.modify("routePriority", 2, 400, priority=5)
        self.assertEqual(self.native.generation, 0)

    def test_exclusion_and_restoration_require_separate_authority(self):
        self.neutral()
        self.change("routeMode", mode="weighted-round-robin", weights=[1, 1, 1])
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
        self.step("routeMode", self.send()["version"], ("PATCH", api.CONFIG), mode="fill-first")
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
        mode = dict(version=state["version"], mode="weighted-round-robin", weights=[0])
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
            ["routeView", "routeMode", "routeWeight", "routePriority"],
            "",
            lambda: True,
            False,
            client=self,
            shared=True,
        )
        for command in (
            dict(action="routeMode", mode="fill-first"),
            dict(action="routePrepare", weights=[3, 1]),
            dict(action="routeLevel", mode="round-robin", index=0),
            dict(action="routeOrder", priorities=[1, 2]),
        ):
            with self.assertRaises(api.Refused) as caught:
                api.perform(access, dict(command, pool="8317", version="1" * 64))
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
