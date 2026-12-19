from concurrent.futures import ThreadPoolExecutor
import json
from unittest import TestCase
from unittest.mock import patch
from cpa_deck.native import BILLING, KEYS, Native, scope, key_id
from cpa_deck.state import Problem
from tests.support import site, rid, MEMBER


class ClientTests(TestCase):
    def test_no_forward_proxy_or_redirect(self):
        with site() as s, patch.dict("os.environ", {"HTTP_PROXY": "http://192.0.2.1:3128"}):
            s.cpa.fail = 302
            with self.assertRaises(Problem):
                Native(s.a).keys()
            self.assertEqual(s.cpa.trace, [("GET", KEYS)])

    def test_denied_credential_stops_and_throttle_is_temporary(self):
        with site() as s:
            client = Native(s.a)
            s.cpa.fail = 429
            with self.assertRaises(Problem):
                client.keys()
            s.cpa.fail = 0
            with self.assertRaises(Problem):
                client.keys()
            self.assertEqual(len(s.cpa.trace), 1)
            client.retry = 0
            self.assertTrue(client.keys())
            s.cpa.fail = 401
            for _ in range(2):
                with self.assertRaises(Problem):
                    client.keys()
            self.assertEqual(len(s.cpa.trace), 3)
            self.assertTrue(client.blocked)

    def test_preserve_active_set_and_last_key(self):
        with site() as s:
            initial = s.cpa.keys[:]
            delete = dict(
                pool=s.a.number,
                keyId=key_id(initial[0]),
                configVersion=s.directory()["configVersion"],
                requestId=rid(),
            )
            self.assertEqual(
                s.request("/ops-api/keys/delete", body=delete).json()["code"], "last-key"
            )
            cmd = s.create()
            result = s.data("/ops-api/keys/create", body=cmd)
            issued = result["apiKey"]
            self.assertTrue(issued in s.cpa.keys)
            self.assertIn(("POST", BILLING + "/keys/sync"), s.cpa.trace)
            self.assertEqual(s.request("/ops-api/keys/create", body=cmd).status_code, 409)
            directory = s.directory()
            for path in (
                "/ops-access",
                "/ops-api/status",
                "/ops-api/operations",
                "/ops-api/keys?pool=" + s.a.number,
            ):
                data = json.dumps(s.data(path))
                self.assertFalse(any(value in data for value in [s.cpa.secret, *s.cpa.keys]))
            delete.update(
                configVersion=directory["configVersion"], keyId=result["keyId"], requestId=rid()
            )
            s.data("/ops-api/keys/delete", body=delete)
            self.assertEqual(s.cpa.keys == initial, True)
            self.assertNotIn(scope(issued), s.cpa.active)
            self.assertFalse(s.state.pending(s.a.id))
            self.assertFalse(issued.encode() in s.state.path.read_bytes())

    def test_disabled_writes_and_stale_list(self):
        with site(keys_write=False, billing_write=False) as s:
            self.assertEqual(s.request("/ops-api/keys/create", body=s.create()).status_code, 403)
            cmd = s.policy(key_id(s.cpa.keys[0]), concurrency=5)
            self.assertEqual(s.request("/ops-api/keys/limits", body=cmd).status_code, 403)
            self.assertFalse(any(method != "GET" for method, _ in s.cpa.trace))
        with site() as s:
            before = s.create()
            s.cpa.keys.append(rid())
            self.assertEqual(s.request("/ops-api/keys/create", body=before).status_code, 409)
            s.cpa.omit_etag = True
            self.assertEqual(s.request("/ops-api/keys/create", body=s.create()).status_code, 400)
            self.assertFalse(any(method != "GET" for method, _ in s.cpa.trace))

    def test_single_writer_even_when_clients_race(self):
        with site() as s:
            first = s.create()
            second = dict(first, requestId=rid(), alias="another")
            with ThreadPoolExecutor(max_workers=2) as ex:
                results = list(
                    ex.map(
                        lambda body: s.request("/ops-api/keys/create", body=body).status_code,
                        [first, second],
                    )
                )
            self.assertEqual(sorted(results), [200, 409])
            self.assertEqual(len(s.cpa.keys), 2)
            self.assertEqual(s.cpa.trace.count(("PUT", KEYS)), 1)

    def test_recovery_after_unconfirmed_write(self):
        for attr in ["forget", "reject_sync"]:
            with self.subTest(attr=attr), site() as s:
                setattr(s.cpa, attr, True)
                cmd = s.create()
                res = s.request("/ops-api/keys/create", body=cmd)
                self.assertEqual(res.json()["code"], "pending")
                self.assertEqual(s.state.pending(s.a.id), cmd["requestId"])
                res = s.request("/ops-api/keys/create", body=s.create())
                self.assertEqual(res.json()["code"], "pending")
                self.assertEqual(s.cpa.trace.count(("PUT", KEYS)), 1)
                s.state.resolve(cmd["requestId"])
                self.assertIsNone(s.state.pending(s.a.id))

    def test_precondition_failure_not_blindly_retried(self):
        with site() as s:
            s.cpa.reject_put = True
            cmd = s.create()
            result = s.request("/ops-api/keys/create", body=cmd)
            self.assertEqual(result.json()["code"], "changed")
            self.assertIsNone(s.state.pending(s.a.id))
            self.assertEqual(s.cpa.trace.count(("PUT", KEYS)), 1)
            self.assertEqual(
                s.request("/ops-api/keys/create", body=cmd).json()["code"], "duplicate"
            )

    def test_same_member_multiple_keys_and_scope(self):
        with site() as s:
            s.grant()
            key = s.directory()["keys"][0]
            cmd = s.create(key["alias"])
            cmd.update(memberId=key["memberId"], memberMode="existing", fullname=key["fullname"])
            s.data("/ops-pool-api/spruce/keys/create", MEMBER, body=cmd)
            self.assertEqual(len(s.directory()["members"]), 1)
            self.assertEqual(len(s.directory()["keys"]), 2)
            cmd = s.create()
            cmd.update(memberId="member-" + rid(), memberMode="existing")
            self.assertEqual(s.request("/ops-api/keys/create", body=cmd).status_code, 409)
            self.assertEqual(len(s.cpa.keys), 2)


class BillingTests(TestCase):
    def test_budget_lifecycle_and_concurrency(self):
        with site() as s:
            kid = s.data("/ops-api/keys/create", body=s.create())["keyId"]
            sid = scope(s.cpa.keys[-1])

            def save(**policy):
                return s.data("/ops-api/keys/limits", body=s.policy(kid, **policy))

            save(concurrency=3)
            self.assertEqual(s.cpa.active[sid]["concurrency_limit"], 3)
            save(enabled=True, amount="10.00", period="weekly")
            plan = "ops-key-8317-" + sid
            first = s.cpa.plans[plan]["windows"][0]
            save(enabled=True, amount="25.00", period="weekly")
            latest = s.cpa.plans[plan]["windows"][0]
            self.assertEqual(
                (first["id"], first["cycle_anchor_at"]), (latest["id"], latest["cycle_anchor_at"])
            )
            self.assertEqual(latest["amount"], 25.0)
            row = next(
                k
                for k in s.data("/ops-api/keys/limits?pool=" + s.a.number)["keys"]
                if k["keyId"] == kid
            )
            self.assertEqual(row["usage"]["periodStart"], "2026-01-01T00:00:00Z")
            self.assertEqual(row["usage"]["remaining"], "23.0000")
            self.assertEqual(s.cpa.active[sid]["concurrency_limit"], 3)
            save(enabled=False, amount=None, period=None)
            self.assertFalse(s.cpa.active[sid].get("plan_id"))
            self.assertIn(plan, s.cpa.plans)

    def test_external_policy_allows_only_independent_concurrency(self):
        with site() as s:
            sid = scope(s.cpa.keys[0])
            kid = key_id(s.cpa.keys[0])
            s.cpa.active[sid]["plan_id"] = "outside"
            cmd = s.policy(kid, enabled=True, amount="2.00", period="weekly")
            self.assertEqual(
                s.request("/ops-api/keys/limits", body=cmd).json()["code"], "external-plan"
            )
            s.data("/ops-api/keys/limits", body=s.policy(kid, concurrency=7))
            self.assertEqual(s.cpa.active[sid]["concurrency_limit"], 7)
            self.assertEqual(s.cpa.active[sid]["plan_id"], "outside")

    def test_invalid_and_stale_policy(self):
        with site() as s:
            kid = key_id(s.cpa.keys[0])
            for policy in [
                dict(concurrency=True),
                dict(concurrency=-1),
                dict(concurrency=10001),
                dict(enabled=True, amount="0", period="daily"),
                dict(enabled=True, amount=True, period="daily"),
                dict(enabled=True, amount=False, period="daily"),
                dict(enabled=True, amount=1, period="daily"),
                dict(enabled=True, amount="0.001", period="daily"),
                dict(enabled=True, amount="1e2", period="daily"),
                dict(enabled=True, amount="-0.01", period="daily"),
                dict(enabled=True, amount="Infinity", period="daily"),
                dict(enabled=True, amount="1000000.01", period="daily"),
                dict(enabled=True, amount="1000001", period="daily"),
                dict(enabled=True, amount="１.００", period="daily"),
                dict(enabled=True, amount="nan", period="weekly"),
                dict(enabled=True, amount="9", period="hourly"),
                dict(concurrency=4, amount="500"),
            ]:
                body = s.policy(kid, **policy)
                self.assertEqual(s.request("/ops-api/keys/limits", body=body).status_code, 400)
            old = s.policy(kid, concurrency=2)
            s.cpa.active[scope(s.cpa.keys[0])]["concurrency_limit"] = 6
            self.assertEqual(s.request("/ops-api/keys/limits", body=old).status_code, 409)
            self.assertFalse(any(method != "GET" for method, _ in s.cpa.trace))

    def test_existing_limits_survive_key_sync(self):
        with site() as s:
            original = s.cpa.keys[0]
            kid = key_id(original)
            sid = scope(original)
            for value in ["0.01", "1000000.00"]:
                s.data(
                    "/ops-api/keys/limits",
                    body=s.policy(kid, enabled=True, amount=value, period="daily"),
                )
            s.data("/ops-api/keys/limits", body=s.policy(kid, concurrency=4))
            before = s.cpa.active[sid].copy()
            issued = s.data("/ops-api/keys/create", body=s.create())
            self.assertEqual(s.cpa.active[sid], before)
            s.data(
                "/ops-api/keys/delete",
                body=dict(
                    keyId=issued["keyId"],
                    pool=s.a.number,
                    requestId=rid(),
                    configVersion=s.directory()["configVersion"],
                ),
            )
            self.assertEqual(s.cpa.active[sid], before)
            plan = s.cpa.plans[before["plan_id"]]
            plan["windows"][0]["amount"] = 0.001
            row = s.data("/ops-api/keys/limits?pool=" + s.a.number)["keys"][0]
            self.assertEqual(row["state"], "unmanaged")
            self.assertEqual(row["concurrencyLimit"], 4)

    def test_policy_loss_blocks_confirmation(self):
        with site() as s:
            sid = scope(s.cpa.keys[0])
            s.cpa.active[sid]["plan_id"] = "external"
            sync = s.cpa.sync

            def drops_binding(keys):
                sync(keys)
                s.cpa.active[sid].pop("plan_id")

            s.cpa.sync = drops_binding
            body = s.create()
            result = s.request("/ops-api/keys/create", body=body)
            self.assertEqual(result.json()["code"], "pending")
            self.assertNotIn("apiKey", result.json())
            self.assertEqual(s.state.pending(s.a.id), body["requestId"])
