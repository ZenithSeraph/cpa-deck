from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPResponse, IncompleteRead
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4
from cpa_deck.cpa_api import read_reply
from cpa_deck.native import BILLING, KEYS, Native, exchange, scope, key_id
from cpa_deck.state import Problem
from tests.support import site, rid, edit_snapshot, MEMBER, OWNER


class ReplyTests(TestCase):
    def response(self, framing, body, status=200):
        socket = Mock()
        socket.makefile.return_value = BytesIO(
            f"HTTP/1.1 {status} test\r\n".encode() + framing + b"\r\n\r\n" + body
        )
        response = self.enterContext(HTTPResponse(socket))
        response.begin()
        return response

    def test_valid_json_prefix_is_not_a_complete_management_reply(self):
        for framing, status in ((b"Content-Length: 20", 200), (b"Content-Length: 2", 206)):
            with self.subTest(code=status):
                with self.assertRaises(OSError):
                    read_reply(self.response(framing, b"{}", status), 32)
        with self.assertRaises(IncompleteRead):
            read_reply(self.response(b"Transfer-Encoding: chunked", b"2\r\n{}\r\n"), 32)
        with patch("cpa_deck.native.HTTPConnection") as client:
            connection = client.return_value
            connection.getresponse.return_value = self.response(b"Content-Length: 5", b"[]")
            with self.assertRaises(OSError):
                exchange(8001, KEYS, {}, "PUT", [])
            connection.request.assert_called_once()
            connection.close.assert_called_once()

    def test_size_observer_counts_decoded_transfer_bytes_only_on_complete_reads(self):
        from types import SimpleNamespace

        sizes = []
        client = Native(SimpleNamespace(port=8001, secret="example"))
        body = b'{"sample":0.000001}'
        chunks = b"%x\r\n" % len(body) + body + b"\r\n0\r\n\r\n"
        with patch("cpa_deck.native.HTTPConnection") as http:
            conn = http.return_value
            conn.getresponse.return_value = self.response(b"Transfer-Encoding: chunked", chunks)
            data, _ = client.call("/v8/management/config", report_size=sizes.append)
            self.assertEqual(data["sample"], 1e-6)
            self.assertEqual(sizes, [len(body)])
            conn.getresponse.return_value = self.response(b"Content-Length: 100", body)
            with self.assertRaises(OSError):
                client.call("/v8/management/config", report_size=sizes.append)
            self.assertEqual(sizes, [len(body)])

    def test_read_limit_preserves_overflow_byte_and_complete_replies(self):
        for framing in (b"Content-Length: 2", b"Connection: close"):
            self.assertEqual(read_reply(self.response(framing, b"{}"), 2), b"{}")
        chunked = self.response(b"Transfer-Encoding: chunked", b"2\r\n{}\r\n0\r\n\r\n")
        self.assertEqual(read_reply(chunked, 2), b"{}")
        self.assertEqual(read_reply(self.response(b"Content-Length: 4", b"null"), 2), b"nul")
        self.assertEqual(read_reply(self.response(b"Content-Length: 0", b"", 204), 2), b"")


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
            confirmed = s.create()
            s.cpa.omit_etag = True
            stale = s.request("/ops-api/keys/create", body=confirmed)
            self.assertEqual((stale.status_code, stale.json()["code"]), (409, "changed"))
            self.assertEqual(s.request("/ops-api/keys/create", body=s.create()).status_code, 400)
            limits = s.data("/ops-api/keys/limits?pool=" + s.a.number)
            self.assertIsNone(limits["configVersion"])
            self.assertIsNone(limits["keys"][0]["version"])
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

    def test_incomplete_cpa_key_list_is_an_upstream_failure_before_any_write(self):
        with site() as s:
            cmd = s.create()
            original = s.cpa.keys[:]
            for bad in (original * 2, [""], [None], {"keys": original}):
                s.cpa.keys = bad
                reply = s.request("/ops-api/keys/create", body=cmd)
                self.assertEqual(reply.status_code, 503)
                self.assertEqual(reply.json()["code"], "keys-unavailable")
                self.assertNotIn(original[0], reply.text)
            self.assertIsNone(s.state.pending(s.a.id))
            self.assertTrue(all(method == "GET" for method, _ in s.cpa.trace))
            s.cpa.keys = original
            self.assertEqual(s.request("/ops-api/keys/create", body=cmd).status_code, 200)

    def test_rename_invalidates_a_stale_confirmation_in_this_pool_only(self):
        with site() as s:
            s.grant()
            s.data("/ops-api/keys/create", body=s.create("Cedar"))
            before = s.directory()
            other = "/ops-api/keys?pool=" + s.b.number
            other_version = s.data(other)["configVersion"]
            key = before["keys"][-1]
            create = s.create("Lotus")
            limit = s.policy(key["id"], concurrency=5)
            budget = s.policy(key["id"], enabled=True, amount="2.50", period="weekly")
            delete = dict(
                requestId=rid(),
                pool=s.a.number,
                keyId=key["id"],
                configVersion=before["configVersion"],
            )
            s.data(
                "/ops-pool-api/spruce/members/update",
                MEMBER,
                dict(
                    pool=s.a.number,
                    requestId=rid(),
                    memberId=key["memberId"],
                    expectedVersion=key["version"],
                    expectedProfile=edit_snapshot(key),
                    alias="Cedar",
                    fullname="Updated Member",
                ),
            )
            current = s.directory()["configVersion"]
            self.assertNotEqual(current, before["configVersion"])
            self.assertEqual(other_version, s.data(other)["configVersion"])
            s.cpa.trace.clear()
            for action, cmd in (
                ("create", create),
                ("delete", delete),
                ("limits", limit),
                ("limits", budget),
            ):
                response = s.request("/ops-api/keys/" + action, body=cmd)
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.json()["code"], "changed")
            self.assertFalse(any(method != "GET" for method, _ in s.cpa.trace))
            self.assertEqual(len(s.cpa.keys), 2)
            limits = s.data("/ops-api/keys/limits?pool=" + s.a.number)
            self.assertEqual(limits["configVersion"], current)
            self.assertFalse(limits["writePending"])
            s.data("/ops-api/keys/limits", body=s.policy(key["id"], concurrency=5))
            s.data(
                "/ops-api/keys/delete", body=dict(delete, configVersion=current, requestId=rid())
            )
            self.assertEqual(len(s.cpa.keys), 1)

    def test_recovery_after_unconfirmed_write(self):
        for attr in ["forget", "reject_sync"]:
            with self.subTest(attr=attr), site() as s:
                setattr(s.cpa, attr, True)
                cmd = s.create()
                res = s.request("/ops-api/keys/create", body=cmd)
                self.assertEqual(res.json()["code"], "pending")
                self.assertEqual(s.state.pending(s.a.id), cmd["requestId"])
                query = dict(pool=s.a.number, requestId=cmd["requestId"], action="create")
                before = list(s.cpa.trace)
                again = s.request("/ops-api/keys/create", body=cmd)
                self.assertEqual(again.json()["operationStatus"], "reconcile_required")
                receipt = s.data("/ops-api/operations", body=query)
                self.assertEqual(receipt["operationStatus"], "reconcile_required")
                self.assertEqual(s.cpa.trace, before)
                res = s.request("/ops-api/keys/create", body=s.create())
                self.assertEqual(res.json()["code"], "pool-held")
                self.assertEqual(res.json()["operationStatus"], "failed")
                self.assertEqual(s.cpa.trace.count(("PUT", KEYS)), 1)
                s.state.resolve(cmd["requestId"])
                self.assertIsNone(s.state.pending(s.a.id))
                receipt = s.data("/ops-api/operations", body=query)
                self.assertEqual(receipt["operationStatus"], "reviewed")

    def test_another_operators_hold_is_a_rejection_not_a_lost_reply(self):
        for fault in ("forget", "reject_sync"):
            with self.subTest(fault=fault), site() as s:
                s.grant()
                owner = s.create("First")
                second = s.create("Second")
                kid = key_id(s.cpa.keys[0])
                change = s.policy(kid, concurrency=3)
                setattr(s.cpa, fault, True)
                failed = s.request("/ops-api/keys/create", body=owner)
                self.assertEqual(failed.json()["operationStatus"], "reconcile_required")
                start = list(s.cpa.trace)
                base = "/ops-pool-api/spruce/"
                for endpoint, cmd, action in (
                    ("keys/create", second, "create"),
                    ("keys/create", owner, "create"),
                    ("keys/limits", change, "concurrency"),
                ):
                    reply = s.request(base + endpoint, MEMBER, cmd)
                    self.assertEqual(reply.status_code, 409)
                    self.assertEqual(reply.json()["code"], "pool-held")
                    self.assertEqual(reply.json()["operationStatus"], "failed")
                    self.assertNotIn(owner["requestId"], reply.text)
                    lookup = dict(pool=s.a.number, requestId=cmd["requestId"], action=action)
                    result = s.data(base + "operations", MEMBER, lookup)
                    self.assertEqual(result["operationStatus"], "unknown")
                # The same check must also hold at the transactional boundary.
                with self.assertRaisesRegex(Problem, "^pool-held$"):
                    s.state.prepare(
                        MEMBER, s.a.id, dict(request=second["requestId"], action="create"), kid
                    )
                self.assertEqual(s.cpa.trace, start)
                status = s.data(base + "status", MEMBER)
                self.assertTrue(status["cliproxyStacks"][0]["writePending"])
                self.assertNotIn(owner["requestId"], json.dumps(status))
                self.assertNotIn(
                    owner["requestId"], json.dumps(s.data(base + "operations", MEMBER))
                )
                self.assertIn(
                    owner["requestId"], s.data("/ops-api/operations")["events"][0]["detail"]
                )
                self.assertEqual(s.state.pending(s.a.id), owner["requestId"])
                self.assertFalse(s.data("/ops-api/keys?pool=" + s.b.number)["writePending"])
                s.state.resolve(owner["requestId"])
                self.assertFalse(s.directory()["writePending"])

    def test_check_lost_replies_never_repeats_a_write_or_returns_a_key(self):
        with site() as s:
            create = s.create()
            original = s.data("/ops-api/keys/create", body=create)
            kid = original["keyId"]
            budget = s.policy(kid, enabled=True, amount="9.00", period="daily")
            s.data("/ops-api/keys/limits", body=budget)
            concurrent = s.policy(kid, concurrency=2)
            s.data("/ops-api/keys/limits", body=concurrent)
            revoke = dict(
                requestId=rid(),
                pool=s.a.number,
                keyId=kid,
                configVersion=s.directory()["configVersion"],
            )
            s.data("/ops-api/keys/delete", body=revoke)
            trace = list(s.cpa.trace)
            history = s.state.recent(s.a.id, True)
            for action, cmd in (
                ("create", create),
                ("budget", budget),
                ("concurrency", concurrent),
                ("revoke", revoke),
            ):
                query = dict(pool=s.a.number, action=action, requestId=cmd["requestId"])
                for _ in range(2):
                    result = s.data("/ops-api/operations", body=query)
                    self.assertEqual(result["operationStatus"], "succeeded")
                    self.assertEqual(result["keyId"], kid)
                    self.assertNotIn(original["apiKey"], json.dumps(result))
                    self.assertNotIn("actor", result)
            self.assertEqual(s.cpa.trace, trace)
            self.assertEqual(s.state.recent(s.a.id, True), history)

    def test_receipts_require_current_grant_original_actor_pool_and_action(self):
        with site() as s:
            s.grant()
            base = "/ops-pool-api/spruce/"
            cmd = s.create()
            original = s.data(base + "keys/create", MEMBER, cmd)
            query = dict(pool=s.a.number, requestId=cmd["requestId"], action="create")
            url = base + "operations"
            self.assertEqual(s.data(url, MEMBER, query)["keyId"], original["keyId"])
            own = s.data(url, MEMBER)["events"][0]
            self.assertEqual(own["receipt"], cmd["requestId"])
            self.assertNotIn(MEMBER, json.dumps(own))
            owner_event = s.data(url)["events"][0]
            self.assertNotIn("receipt", owner_event)
            self.assertIn(cmd["requestId"], owner_event["detail"])
            for result in (
                s.data(url, body=query),
                s.data("/ops-api/operations", body=dict(query, pool=s.b.number)),
                s.data(url, MEMBER, dict(query, action="revoke")),
                s.data(url, MEMBER, dict(query, requestId=rid())),
            ):
                self.assertEqual(result["operationStatus"], "unknown")
                self.assertNotIn("keyId", result)
            self.assertEqual(s.request(url, MEMBER, dict(query, pool=s.b.number)).status_code, 403)
            self.assertEqual(s.request("/ops-api/operations", MEMBER, query).status_code, 403)
            for wrong in (
                dict(query, action="rename"),
                dict(query, actor=MEMBER),
                dict(query, requestId="invalid"),
            ):
                self.assertEqual(s.request(url, MEMBER, wrong).status_code, 400)
            s.grant([s.b.number])
            self.assertEqual(s.request(url, MEMBER, query).status_code, 403)
            other = s.data("/ops-pool-api/ocean/operations", MEMBER, dict(query, pool=s.b.number))
            self.assertEqual(other["operationStatus"], "unknown")
            self.assertNotIn("keyId", other)

    def test_copy_browser_request_id_for_review_and_reopen_write_access(self):
        with site() as s:
            uid = uuid4()
            cmd = dict(s.create(), requestId=str(uid))
            s.cpa.reject_sync = True
            result = s.request("/ops-api/keys/create", body=cmd)
            self.assertEqual(result.json()["code"], "pending")
            self.assertTrue(s.directory()["writePending"])
            self.assertEqual(s.state.pending(s.a.id), uid.hex)
            query = dict(pool=s.a.number, requestId=uid.hex, action="create")
            for value in [uid.hex, str(uid)]:
                row = s.data("/ops-api/operations", body=dict(query, requestId=value))
                self.assertEqual(row["operationStatus"], "reconcile_required")
                self.assertEqual(row["requestId"], value)
            for value in [None, 1, "-" + uid.hex, str(uid).replace("-", "--", 1)]:
                with self.assertRaises(ValueError):
                    s.state.resolve(value)
                r = s.request("/ops-api/operations", body=dict(query, requestId=value))
                self.assertEqual(r.status_code, 400)
            self.assertTrue(s.directory()["writePending"])
            s.state.resolve(str(uid))
            self.assertFalse(s.directory()["writePending"])
            self.assertEqual(
                s.data("/ops-api/operations", body=query)["operationStatus"], "reviewed"
            )

    def test_precondition_failure_not_blindly_retried(self):
        with site() as s:
            s.cpa.reject_put = True
            cmd = s.create()
            result = s.request("/ops-api/keys/create", body=cmd)
            self.assertEqual(result.json()["code"], "changed")
            receipt = s.data(
                "/ops-api/operations",
                body=dict(action="create", pool=s.a.number, requestId=cmd["requestId"]),
            )
            self.assertEqual(receipt["operationStatus"], "conflict")
            history = s.data("/ops-api/operations")["events"]
            event = next(e for e in history if e.get("receipt") == cmd["requestId"])
            self.assertEqual(event["status"], receipt["operationStatus"])
            self.assertIsNone(s.state.pending(s.a.id))
            self.assertEqual(s.cpa.trace.count(("PUT", KEYS)), 1)
            self.assertEqual(
                s.request("/ops-api/keys/create", body=cmd).json()["code"], "duplicate"
            )

    def test_same_member_multiple_keys_and_scope(self):
        with site() as s:
            s.grant()
            key = s.directory()["keys"][0]
            self.assertTrue(key["unlinked"])
            link = dict(s.create("first"), keyId=key["id"])
            linked = s.data("/ops-pool-api/spruce/members/link", MEMBER, link)
            directory = s.directory()
            self.assertEqual(len(directory["members"]), 1)
            self.assertEqual(len(directory["keys"]), 1)
            self.assertEqual(directory["keys"][0]["memberId"], linked["memberId"])
            self.assertFalse(directory["keys"][0].get("generatedName"))
            self.assertEqual(s.request("/ops-api/members/link", body=link).status_code, 409)
            cmd = dict(s.create("first"), memberId=linked["memberId"], memberMode="existing")
            for path, actor in (("/ops-api/", OWNER), ("/ops-pool-api/spruce/", MEMBER)):
                reply = s.request(path + "keys/create", actor, cmd)
                self.assertEqual((reply.status_code, reply.json()["code"]), (409, "member-key"))
            cmd.update(memberId="member-" + rid())
            self.assertEqual(s.request("/ops-api/keys/create", body=cmd).status_code, 409)
            self.assertFalse(any(method != "GET" for method, _ in s.cpa.trace))
            self.assertEqual(len(s.cpa.keys), 1)

    def test_expiration_uses_pool_links_and_preserves_rejoined_and_recent_members(self):
        from cpa_deck.state import RETENTION

        with site() as s:
            pool = s.a.id
            now = RETENTION + 100
            mids = [f"member-{i:032x}" for i in range(64)]
            active_key = key_id(s.cpa.keys[0])
            with s.state.db() as db:
                s.state._member_tables(db)
                for pid in (pool, s.b.id):
                    db.executemany(
                        "INSERT INTO profiles VALUES(?,?,?,?,1)",
                        [(pid, mid, f"name{i}", f"Person {i}") for i, mid in enumerate(mids)],
                    )
                    db.executemany(
                        "INSERT INTO members VALUES(?,?,?)",
                        [(pid, f"{i:018x}", mid) for i, mid in enumerate(mids)],
                    )
                    db.executemany(
                        "INSERT INTO member_idle VALUES(?,?,?)",
                        [(pid, mid, 101 if i == 1 else 100) for i, mid in enumerate(mids)],
                    )
                db.execute("INSERT INTO members VALUES(?,?,?)", (pool, active_key, mids[0]))
                db.execute("INSERT INTO members VALUES(?,?,?)", (pool, "extra", mids[2]))
            retained = {}
            with patch("cpa_deck.state.time.time", return_value=now):
                directory, pending = s.state.directory_snapshot(
                    pool, s.cpa.keys, retained=retained, observe=True
                )
            self.assertFalse(pending)
            self.assertEqual(directory[active_key]["memberId"], mids[0])
            self.assertEqual(set(retained), {mids[1]})
            with s.state.db() as db:
                for table, field, expected in (
                    ("members", "label", [mids[0], mids[0], mids[1]]),
                    ("profiles", "mid", mids[:2]),
                    ("member_idle", "mid", [mids[1]]),
                ):
                    query = f"SELECT {field} FROM {table} WHERE pool=?"
                    self.assertCountEqual([r[0] for r in db.execute(query, (pool,))], expected)
                    self.assertCountEqual([r[0] for r in db.execute(query, (s.b.id,))], mids)

    def test_retained_identity_reissue_and_explicit_detach_are_pool_local(self):
        from cpa_deck.ledger import history_id

        with site() as s:
            s.grant(permissions=[])
            s.data("/ops-api/keys/create", body=s.create())
            active = s.directory()
            original = next(r for r in active["keys"] if r["alias"] == "sample")
            mid = original["memberId"]
            key = s.cpa.keys[-1]

            def revoke(row, version):
                s.data(
                    "/ops-api/keys/delete",
                    body=dict(
                        pool=s.a.number, requestId=rid(), keyId=row["id"], configVersion=version
                    ),
                )
                return next(r for r in s.directory()["members"] if r["memberId"] == mid)

            inactive = revoke(original, active["configVersion"])
            history = {}
            s.state.directory_snapshot(s.a.id, s.cpa.keys, history=history)
            self.assertEqual(history[history_id(scope(key))]["memberId"], mid)
            self.assertTrue(inactive["inactiveSince"])
            remove = dict(
                pool=s.a.number,
                requestId=rid(),
                expectedVersion=1,
                memberId=mid,
                inactiveSince=inactive["inactiveSince"],
            )
            self.assertEqual(
                s.request("/ops-pool-api/spruce/members/delete", MEMBER, body=remove).status_code,
                403,
            )
            self.assertEqual(
                s.request(
                    "/ops-api/keys/create", body=dict(s.create("Other"), fullname="MEMBER")
                ).status_code,
                409,
            )
            reissue = dict(s.create(), memberMode="existing", memberId=mid)
            denied = s.request("/ops-api/keys/create", body=reissue)
            self.assertEqual((denied.status_code, denied.json()["code"]), (409, "continuity"))
            s.cpa.active[scope(key)] = dict(scope=scope(key), in_config=False, concurrency_limit=0)
            s.data("/ops-api/keys/create", body=dict(reissue, requestId=rid()))
            live = s.directory()
            self.assertNotIn(
                "inactiveSince", next(m for m in live["members"] if m["memberId"] == mid)
            )
            self.assertEqual(s.request("/ops-api/members/delete", body=remove).status_code, 409)
            row = next(r for r in live["keys"] if r["memberId"] == mid)
            inactive = revoke(row, live["configVersion"])
            remove.update(inactiveSince=inactive["inactiveSince"])
            s.data("/ops-api/members/delete", body=remove)
            self.assertEqual(s.request("/ops-api/members/delete", body=remove).status_code, 409)
            self.assertFalse(any(r["memberId"] == mid for r in s.directory()["members"]))
            held = s.request("/ops-api/keys/create", body=s.create())
            self.assertEqual((held.status_code, held.json()["code"]), (409, "alias-in-use"))
            self.assertNotIn(mid, str(s.directory()))
            self.assertNotIn(key.encode(), s.state.path.read_bytes())

    def test_inactive_import_cannot_be_linked_by_an_outdated_edit(self):
        with site() as s:
            original = s.directory()["keys"][0]
            command = dict(s.create("imported"), keyId=original["id"], fullname="Imported")
            update = dict(
                pool=s.a.number,
                requestId=rid(),
                memberId=original["memberId"],
                expectedVersion=1,
                expectedProfile=edit_snapshot(original),
                alias="from-import",
                fullname="Imported",
            )
            self.assertEqual(s.request("/ops-api/members/update", body=update).status_code, 403)
            s.data("/ops-api/keys/create", body=dict(s.create(), fullname="未命名"))
            self.assertEqual(s.request("/ops-api/members/link", body=command).status_code, 409)
            before = s.directory()
            request = dict(
                pool=s.a.number,
                keyId=original["id"],
                requestId=rid(),
                configVersion=before["configVersion"],
            )
            response = s.request(
                "/ops-api/keys/rotate",
                body=dict(request, templateVersion=before["templateVersion"]),
            )
            self.assertEqual(response.status_code, 409)
            self.assertEqual(len(s.cpa.keys), 2)
            s.data("/ops-api/keys/delete", body=dict(request, requestId=rid()))
            self.assertEqual(s.request("/ops-api/members/link", body=command).status_code, 409)
            self.assertEqual(s.request("/ops-api/members/update", body=update).status_code, 409)
            self.assertFalse(s.directory()["members"][0].get("generatedName"))
            self.assertNotIn(original["memberId"], str(s.directory()))

    def test_status_skips_edit_grants_but_preserves_identity_and_directory_version(self):
        with site() as s:
            s.data("/ops-api/keys/create", body=s.create())
            named = s.directory()["keys"][-1]
            state = s.state
            with state.db() as db:
                db.execute(
                    "INSERT INTO profiles VALUES(?,?,?,?,1)",
                    (s.b.id, named["memberId"], named["alias"], named["fullname"]),
                )
            keys = s.cpa.keys
            scoped, _ = state.directory_snapshot(s.a.id, keys)
            owner, _ = state.directory_snapshot(s.a.id, keys, owner=True)
            with state.db() as db, patch.object(state, "db") as connection:
                queries = []
                db.set_trace_callback(queries.append)
                connection.return_value.__enter__.return_value = db
                sampled, _ = state.directory_snapshot(s.a.id, keys, include_edits=False)
            self.assertFalse(any("pool<>" in sql for sql in queries))
            self.assertEqual(list(sampled), list(map(key_id, keys)))
            self.assertFalse(any(row["canEditMember"] for row in sampled.values()))
            self.assertFalse(scoped[named["id"]]["canEditMember"])
            self.assertFalse(owner[named["id"]]["canEditMember"])
            for items in (scoped, owner):
                self.assertEqual(
                    state.directory_version(s.a.id, "test", sampled),
                    state.directory_version(s.a.id, "test", items),
                )

    def test_existing_member_picker_and_issue_use_only_local_profiles(self):
        with site() as s:
            mid = "member-" + "c" * 32
            cmd = dict(pool="third", member=mid, alias="shared", fullname="Shared name")
            expected = (mid, cmd["alias"], cmd["fullname"], None)
            for primary, other in ((s.a, s.b), (s.b, s.a)):
                with s.state.db() as db:
                    db.executemany(
                        "INSERT OR REPLACE INTO profiles VALUES(?,?,?,?,1)",
                        [
                            (primary.id, mid, cmd["alias"], cmd["fullname"]),
                            (other.id, mid, "different", "Different name"),
                        ],
                    )
                    db.execute("INSERT OR REPLACE INTO pools VALUES(?,1)", (primary.id,))
                    db.execute("INSERT OR REPLACE INTO pools VALUES(?,0)", (other.id,))
                for enabled in (0, 1):
                    with s.state.db() as db:
                        db.execute("UPDATE pools SET enabled=?", (enabled,))
                    with self.assertRaisesRegex(Problem, "changed"):
                        s.state.proposal({}, cmd)
                    self.assertEqual(s.state.proposal({}, dict(cmd, pool=primary.id)), expected)

    def test_same_names_in_different_pools_never_link_or_rename_each_other(self):
        with site() as s:
            source = "/ops-api/keys?pool=" + s.b.number
            mid = s.data(source)["keys"][0]["id"]
            other = s.data(
                "/ops-api/members/link",
                body=dict(
                    s.create("linked"),
                    pool=s.b.number,
                    keyId=mid,
                    configVersion=s.data(source)["configVersion"],
                ),
            )
            issue = dict(s.create("linked"), memberMode="existing", memberId=other["memberId"])
            self.assertEqual(s.request("/ops-api/keys/create", body=issue).status_code, 409)
            s.data("/ops-api/keys/create", body=s.create("linked"))
            local = s.directory()["keys"][-1]
            self.assertNotEqual(local["memberId"], other["memberId"])
            before = s.data(source)
            self.assertNotIn(other["memberId"], str(s.directory()))
            edit = dict(
                pool=s.a.number,
                memberId=local["memberId"],
                expectedVersion=1,
                expectedProfile=edit_snapshot(local),
                requestId=rid(),
                alias="linked",
                fullname="未命名",
            )
            self.assertEqual(s.request("/ops-api/members/update", body=edit).status_code, 400)
            s.data("/ops-api/members/update", body=dict(edit, fullname="Renamed"))
            self.assertEqual(s.data(source)["members"], before["members"])
            self.assertEqual(s.directory()["keys"][-1]["fullname"], "Renamed")

    def test_retired_import_origin_is_not_required_to_protect_a_confirmed_name(self):
        for action in ("delete", "rotate"):
            with self.subTest(action=action), site() as s:
                original = s.directory()["keys"][0]
                linked = s.data(
                    "/ops-api/members/link",
                    body=dict(s.create("first"), keyId=original["id"], fullname="First"),
                )
                mid = linked["memberId"]
                update = "/ops-api/members/update"
                body = dict(memberId=mid, alias="first", fullname="First", expectedVersion=1)
                s.data("/ops-api/keys/create", body=s.create("second"))
                with s.state.db() as db:
                    db.execute(
                        "INSERT INTO profiles VALUES(?,?,?,?,1)", (s.b.id, mid, "first", "First")
                    )
                    db.execute(
                        "INSERT INTO members VALUES(?,?,?)", (s.b.id, key_id(s.other.keys[0]), mid)
                    )
                current = s.directory()
                cmd = dict(
                    pool=s.a.number,
                    keyId=original["id"],
                    requestId=rid(),
                    configVersion=current["configVersion"],
                )
                if action == "rotate":
                    cmd["templateVersion"] = current["templateVersion"]
                s.data("/ops-api/keys/" + action, body=cmd)
                # The named member outlives both the old link and its short history.
                with s.state.db() as db:
                    old = db.execute("SELECT 1 FROM members WHERE kid=?", (original["id"],))
                    self.assertIsNone(old.fetchone())
                    db.execute("UPDATE former_keys SET at=1")
                s.directory()
                for pool, revision in ((s.a, 1), (s.b, 1)):
                    rows = s.data("/ops-api/keys?pool=" + pool.number)["members"]
                    current = next(m for m in rows if m["memberId"] == mid)
                    attempt = dict(
                        body,
                        pool=pool.number,
                        requestId=rid(),
                        fullname="未命名",
                        expectedVersion=revision,
                        expectedProfile=edit_snapshot(current),
                    )
                    reply = s.request(update, body=attempt)
                    self.assertEqual(reply.status_code, 403)
                with s.state.db() as db:
                    self.assertFalse(db.execute("SELECT 1 FROM former_keys").fetchone())
                    names = db.execute("SELECT fullname FROM profiles WHERE mid=?", (mid,))
                    self.assertEqual([row[0] for row in names], ["First", "First"])

    def test_native_link_permission_is_independent_of_writing_keys_and_billing(self):
        with site(keys_write=False, billing_write=False) as s:
            s.grant(permissions=[])
            read = "/ops-pool-api/spruce/keys?pool=" + s.a.number
            write = "/ops-pool-api/spruce/members/link"
            row = s.data(read, MEMBER)["keys"][0]
            self.assertTrue(row["unlinked"])
            self.assertNotIn("canLinkMember", row)
            body = dict(s.create("birch"), keyId=row["id"])
            self.assertEqual(s.request(write, MEMBER, body).status_code, 403)
            s.grant()
            s.grant(permissions=["linkMember"])
            self.assertTrue(s.data(read, MEMBER)["keys"][0]["canLinkMember"])
            saved = s.data(write, MEMBER, body)
            current = s.data(read, MEMBER)["keys"][0]
            self.assertEqual(current["memberId"], saved["memberId"])
            self.assertNotIn("canLinkMember", current)
            self.assertIn(("GET", KEYS), s.cpa.trace)
            self.assertTrue(all(method == "GET" for method, _ in s.cpa.trace))

    def test_expired_membership_reimport_needs_owner_and_matching_profile(self):
        with site() as s:
            state = s.state
            kid = key_id(s.cpa.keys[0])
            mid = state.directory(s.a.id, s.cpa.keys)[kid]["memberId"]
            with state.db() as db:
                db.execute(
                    "INSERT INTO profiles VALUES(?,?,?,?,4)", (s.b.id, mid, "second", "Other name")
                )
                db.execute(
                    "INSERT INTO members VALUES(?,?,?)", (s.b.id, key_id(s.other.keys[0]), mid)
                )
            s.grant()
            scoped = s.data("/ops-pool-api/spruce/keys?pool=" + s.a.number, MEMBER)
            self.assertNotIn("Other name", str(scoped))
            self.assertFalse(scoped["members"][0]["canEditMember"])
            self.assertTrue(scoped["members"][0]["linkRequired"])
            self.assertTrue(scoped["keys"][0]["canLinkMember"])
            view = s.directory()
            self.assertTrue(view["keys"][0]["canLinkMember"])
            imported = view["members"][0]
            self.assertFalse(imported["canEditMember"])
            self.assertTrue(imported["linkRequired"])
            self.assertEqual(view["configVersion"], scoped["configVersion"])
            issue = dict(
                s.create(imported["alias"]), memberMode="existing", memberId=mid, fullname="未命名"
            )
            self.assertEqual(s.request("/ops-api/keys/create", body=issue).status_code, 409)
            self.assertEqual(len(s.cpa.keys), 1)
            body = dict(pool=s.a.number, memberId=mid, alias="second", expectedVersion=1)
            body["expectedProfile"] = edit_snapshot(imported)
            for name in ("未命名", "Not the same"):
                response = s.request(
                    "/ops-api/members/update", body=dict(body, requestId=rid(), fullname=name)
                )
                self.assertEqual(response.status_code, 403)
            matched = dict(s.create("second"), keyId=kid, fullname="Other name")
            s.data("/ops-api/members/link", body=matched)
            self.assertNotIn("canLinkMember", s.directory()["keys"][0])
            linked = s.directory()["members"][0]
            self.assertNotEqual(linked["memberId"], mid)
            self.assertEqual(linked["fullname"], "Other name")
            self.assertEqual(linked["alias"], "second")
            self.assertNotIn("linkRequired", linked)
            other = state.directory(s.b.id, s.other.keys)
            self.assertEqual(other[key_id(s.other.keys[0])]["version"], 4)

    def test_expiration_or_reentry_during_rename_does_not_restore_old_membership(self):
        from cpa_deck.state import RETENTION

        with site() as s:
            pool, mid = s.a.id, "member-" + "b" * 32
            snapshot = s.state.directory_snapshot
            with s.state.db() as db:
                s.state._member_tables(db)
                for pid in (pool, s.b.id):
                    db.execute("INSERT INTO profiles VALUES(?,?,?,?,1)", (pid, mid, "name", "Name"))
                db.execute("INSERT INTO member_idle VALUES(?,?,100)", (pool, mid))
            cmd = dict(memberId=mid, alias="updated", fullname="Changed", expectedVersion=1)
            prior = dict(alias="name", fullname="Name", inactiveSince=100)
            cmd["expectedProfile"] = edit_snapshot(prior)

            # Interleave another connection after the original read, before BEGIN IMMEDIATE.
            def interleave(*args, **kwargs):
                result = snapshot(*args, **kwargs)
                if expire:
                    with patch("cpa_deck.state.time.time", return_value=RETENTION + 101):
                        snapshot(pool, s.cpa.keys, observe=True)
                else:
                    with s.state.db() as other:
                        other.execute("UPDATE member_idle SET since=101 WHERE pool=?", (pool,))
                return result

            for expire in (False, True):
                with patch.object(s.state, "directory_snapshot", side_effect=interleave):
                    with self.assertRaisesRegex(Problem, "changed"):
                        s.state.update_member(
                            OWNER, pool, lambda: s.cpa.keys, dict(cmd, request=rid())
                        )
                with s.state.db() as db:
                    rows = dict(db.execute("SELECT pool,fullname FROM profiles"))
                    expected = {s.b.id: "Name"} if expire else {pool: "Name", s.b.id: "Name"}
                    self.assertEqual(rows, expected)

    def test_legacy_member_receipt_rechecks_identity_without_reading_cpa(self):
        from cpa_deck.state import version

        with site() as s:
            s.grant()
            row = s.directory()["members"][0]
            route = "/ops-api/members/update"
            req = rid()
            body = dict(
                pool=s.a.number,
                memberId=row["memberId"],
                expectedVersion=1,
                requestId=req,
                alias="legacy",
                fullname="Saved",
            )
            issued = dict(body, pool=s.a.id, request=req)
            with s.state.db() as db:
                db.execute(
                    "INSERT INTO confirmations VALUES(?,?)", (req, version([OWNER, s.a.id, issued]))
                )
            with patch.object(Native, "keys", side_effect=AssertionError) as read:
                s.data(route, body=body)
                for change in (dict(alias="changed"), dict(pool=s.b.number), dict(requestId=rid())):
                    self.assertEqual(s.request(route, body=dict(body, **change)).status_code, 409)
                self.assertEqual(s.request(route, MEMBER, body).status_code, 403)
                scoped = "/ops-pool-api/spruce/members/update"
                self.assertEqual(s.request(scoped, MEMBER, body).status_code, 409)
                read.assert_not_called()
            self.assertEqual(s.directory()["members"][0], row)

    def test_old_edit_cannot_rename_a_recreated_membership_at_the_same_revision(self):
        with site() as s:
            endpoint = "/ops-api/members/update"
            s.data("/ops-api/keys/create", body=s.create())
            before = s.directory()
            key = before["keys"][-1]
            mid = key["memberId"]

            def edit(who, name):
                return dict(
                    pool=s.a.number,
                    memberId=mid,
                    expectedVersion=who["version"],
                    expectedProfile=edit_snapshot(who),
                    requestId=rid(),
                    alias=name.lower(),
                    fullname=name,
                )

            active_form = edit(key, "Old")
            s.data(
                "/ops-api/keys/delete",
                body=dict(
                    pool=s.a.number,
                    keyId=key["id"],
                    requestId=rid(),
                    configVersion=before["configVersion"],
                ),
            )
            idle = next(m for m in s.directory()["members"] if m["memberId"] == mid)
            idle_form = edit(idle, "Late")
            self.assertEqual(s.request(endpoint, body=active_form).status_code, 409)
            s.data(
                "/ops-api/members/delete",
                body=dict(
                    pool=s.a.number,
                    requestId=rid(),
                    memberId=mid,
                    expectedVersion=idle["version"],
                    inactiveSince=idle["inactiveSince"],
                ),
            )
            # Simulate a legacy import reusing the same ID and revision.
            with s.state.db() as db:
                db.execute("INSERT INTO profiles VALUES(?,?,?,?,1)", (s.a.id, mid, "two", "Two"))
                db.execute(
                    "INSERT INTO members VALUES(?,?,?)", (s.a.id, key_id(s.cpa.keys[0]), mid)
                )
            fresh = s.directory()["members"][0]
            self.assertEqual(fresh["version"], 1)
            legacy = edit(fresh, "Legacy")
            del legacy["expectedProfile"]
            for body in (idle_form, active_form, legacy):
                response = s.request(endpoint, body=dict(body, requestId=rid()))
                self.assertEqual(response.status_code, 409)
            self.assertEqual(s.directory()["members"][0], fresh)
            final = edit(fresh, "Final")
            s.data(endpoint, body=final)
            s.data(endpoint, body=final)
            self.assertEqual(s.directory()["members"][0]["version"], 2)

    def test_saved_import_placeholder_requires_matching_relink_even_while_idle(self):
        for inactive in (False, True):
            with self.subTest(inactive=inactive), site() as s:
                original = s.directory()["keys"][0]
                mid = original["memberId"]
                with s.state.db() as db:
                    db.execute(
                        "INSERT INTO profiles VALUES(?,?,?,?,1)", (s.a.id, mid, "local", "未命名")
                    )
                    db.execute("INSERT INTO members VALUES(?,?,?)", (s.a.id, original["id"], mid))
                    db.execute(
                        "INSERT INTO profiles VALUES(?,?,?,?,4)", (s.b.id, mid, "prior", "Private")
                    )
                if inactive:
                    s.cpa.keys.clear()
                s.grant()
                scoped = s.data("/ops-pool-api/spruce/keys?pool=" + s.a.number, MEMBER)
                self.assertNotIn("Private", str(scoped))
                local = scoped["members"][0]
                self.assertEqual("inactiveSince" in local, inactive)
                self.assertTrue(local["linkRequired"])
                self.assertFalse(local["canEditMember"])
                if not inactive:
                    self.assertNotIn("canLinkMember", scoped["keys"][0])
                    body = dict(s.create("other"), keyId=original["id"])
                    reply = s.request("/ops-api/members/link", body=body)
                    self.assertEqual(reply.status_code, 409)
                owner = s.directory()["members"][0]
                self.assertFalse(owner["canEditMember"])
                self.assertTrue(owner["linkRequired"])
                cmd = dict(
                    memberId=mid,
                    expectedProfile=edit_snapshot(owner),
                    expectedVersion=1,
                    alias="PRIOR",
                    fullname="Private",
                    request=rid(),
                )
                update = s.state.update_member
                with self.assertRaisesRegex(Problem, "forbidden"):
                    update(OWNER, s.a.id, lambda: s.cpa.keys, cmd)
                linked = s.directory()["members"][0]
                self.assertEqual(linked["alias"], "local")
                self.assertTrue(linked["linkRequired"])
                self.assertEqual("inactiveSince" in linked, inactive)

    def test_old_relink_form_cannot_turn_into_a_local_rename(self):
        with site() as s:
            mid = s.directory()["members"][0]["memberId"]
            with s.state.db() as db:
                db.execute(
                    "INSERT INTO profiles VALUES(?,?,?,?,1)", (s.b.id, mid, "origin", "Original")
                )
            original = s.directory()["members"][0]
            self.assertTrue(original["linkRequired"])
            with s.state.db() as db:
                db.execute("DELETE FROM profiles WHERE pool=?", (s.b.id,))
            body = dict(
                memberId=mid,
                pool=s.a.number,
                requestId=rid(),
                expectedVersion=1,
                expectedProfile=edit_snapshot(original),
                alias="origin",
                fullname="Original",
            )
            self.assertEqual(s.request("/ops-api/members/update", body=body).status_code, 403)
            self.assertTrue(s.directory()["members"][0]["generatedName"])

    def test_placeholder_text_is_unique_only_for_operator_named_members(self):
        with site() as s:
            first = s.directory()["members"][0]
            self.assertTrue(first["generatedName"])
            s.data("/ops-api/keys/create", body=dict(s.create(), fullname="未命名"))
            other = s.data("/ops-api/keys?pool=" + s.b.number + "&view=members")
            self.assertNotIn("sample", [row["alias"] for row in other["members"]])
            self.assertNotIn("imported", [row["alias"] for row in other["members"]])
            count = len(s.cpa.keys)
            for full, short in (("未命名", "Second"), ("Example", "ＳＡＭＰＬＥ")):
                result = s.request(
                    "/ops-api/keys/create", body=dict(s.create(short), fullname=full)
                )
                self.assertEqual(result.status_code, 409)
                self.assertEqual(len(s.cpa.keys), count)

    def test_imported_member_placeholder_is_distinct_from_an_explicit_display_name(self):
        with site() as s:
            first = s.directory()["keys"][0]
            self.assertTrue(first["generatedName"])
            self.assertFalse(first["canEditMember"])
            body = dict(s.create("updated"), keyId=first["id"], fullname="Actual name")
            linked = s.data("/ops-api/members/link", body=body)
            self.assertNotEqual(linked["memberId"], first["memberId"])
            s.data("/ops-api/keys/create", body=dict(s.create(), fullname="未命名"))
            explicit = s.directory()["members"][-1]
            self.assertEqual(explicit["fullname"], "未命名")
            self.assertFalse(explicit.get("generatedName"))


class BillingTests(TestCase):
    @staticmethod
    def bind_first(s):
        row = s.directory()["keys"][0]
        body = dict(s.create("first"), keyId=row["id"], fullname="First member")
        s.data("/ops-api/members/link", body=body)

    def test_batch_limits_chain_only_verified_versions_for_each_key(self):
        with site() as s:
            path = "/ops-api/keys/limits"
            unlinked = s.data(path + "?pool=" + s.a.number)
            denied = s.policy(unlinked["keys"][0]["keyId"], concurrency=2)
            denied["batchVersion"] = unlinked["batchVersion"]
            self.assertEqual(s.request(path, body=denied).status_code, 409)
            self.assertFalse(any(method != "GET" for method, _ in s.cpa.trace))
            self.bind_first(s)
            s.data("/ops-api/keys/create", body=s.create())
            preview = s.data(path + "?pool=" + s.a.number)
            self.assertTrue(s.data("/ops-access")["capabilities"]["batchLimits"])
            self.assertEqual(preview["configVersion"], s.directory()["configVersion"])
            self.assertEqual(len(preview["keys"]), 2)
            for i, row in enumerate(preview["keys"], 1):
                change = dict(
                    pool=s.a.number,
                    requestId=rid(),
                    keyId=row["keyId"],
                    policy=dict(concurrency=5),
                    expectedVersion=row["version"],
                    batchVersion=preview["batchVersion"],
                )
                result = s.data(path, body=change)
                self.assertFalse(result["replayed"])
                self.assertEqual(result["requestId"], change["requestId"])
                self.assertNotIn("keys", result)
                change.update(
                    requestId=rid(), policy=dict(enabled=True, amount="10.00", period="weekly")
                )
                conflict = s.request(path, body=change)
                self.assertEqual(conflict.status_code, 409)
                self.assertEqual(conflict.json()["operationStatus"], "conflict")
                for field in ("requestId", "keyId", "pool"):
                    self.assertEqual(conflict.json()[field], change[field])
                change.update(requestId=rid(), expectedVersion=result["nextVersion"])
                self.assertEqual(s.data(path, body=change)["operationStatus"], "succeeded")
                self.assertEqual(len(s.cpa.plans), i)
            final = s.data(path + "?pool=" + s.a.number)
            for row in final["keys"]:
                self.assertEqual(row["concurrencyLimit"], 5)
                self.assertEqual(row["policy"], change["policy"])
            self.assertEqual(final["batchVersion"], preview["batchVersion"])

    def test_batch_limits_bind_actor_and_grant_even_after_reinstatement(self):
        with site() as s:
            s.grant()
            self.bind_first(s)
            path = "/ops-pool-api/spruce/keys/limits"
            preview = s.data(path + "?pool=" + s.a.number, MEMBER)
            cmd = s.policy(key_id(s.cpa.keys[0]), concurrency=3)
            cmd["batchVersion"] = preview["batchVersion"]
            owner = "/ops-api/keys/limits"
            self.assertEqual(s.request(owner, body=cmd).status_code, 409)
            s.grant(permissions=[])
            self.assertEqual(s.request(path, MEMBER, cmd).status_code, 403)
            s.grant()
            self.assertEqual(s.request(path, MEMBER, cmd).status_code, 409)
            self.assertFalse(any(method != "GET" for method, _ in s.cpa.trace))
            cmd["batchVersion"] = s.data(path + "?pool=" + s.a.number, MEMBER)["batchVersion"]
            changed = s.data(path, MEMBER, cmd)
            self.assertEqual(changed["operationStatus"], "succeeded")
            self.assertEqual(sum(method == "POST" for method, _ in s.cpa.trace), 1)

    def test_one_bad_limit_does_not_hide_other_keys_or_enable_unsafe_writes(self):
        with site() as s:
            s.cpa.keys.append(rid())
            s.cpa.sync(s.cpa.keys)
            path = "/ops-api/keys/limits"
            command = s.policy(key_id(s.cpa.keys[0]), concurrency=2)
            s.cpa.active[scope(s.cpa.keys[0])]["concurrency_limit"] = "unknown"
            rows = s.data(path + "?pool=" + s.a.number)["keys"]
            self.assertEqual([r["state"] for r in rows], ["unavailable", "unlimited"])
            self.assertIsNone(rows[0]["version"])
            self.assertTrue(rows[1]["version"])
            refused = s.request(path, body=command)
            self.assertEqual(refused.status_code, 503)
            self.assertEqual(refused.json()["code"], "billing-unavailable")
            self.assertFalse(s.state.pending(s.a.id))
            self.assertTrue(all(method == "GET" for method, _ in s.cpa.trace))
            s.data(path, body=s.policy(rows[1]["keyId"], concurrency=4))
            self.assertEqual(s.cpa.active[scope(s.cpa.keys[1])]["concurrency_limit"], 4)

    def test_generation_changes_and_missing_routes_stop_before_any_write(self):
        with site() as s:
            path = "/ops-api/keys/limits"
            policy = dict(enabled=True, amount="8.00", period="daily")
            kid = key_id(s.cpa.keys[0])
            old = s.policy(kid, **policy)
            s.cpa.generation += 1
            self.assertEqual(s.request(path, body=old).status_code, 409)
            current = s.policy(kid, **policy)
            routes = s.cpa.routes
            s.cpa.routes = [r for r in routes if r["method"] == "GET"]
            for url, data in ((path, current), ("/ops-api/keys/create", s.create())):
                denied = s.request(url, body=data)
                self.assertEqual(denied.status_code, 503)
                self.assertEqual(denied.json()["code"], "billing-unavailable")
            for bad in (None, routes + [routes[0]], []):
                s.cpa.routes = bad
                self.assertEqual(s.request(path + "?pool=" + s.a.number).status_code, 503)
            self.assertFalse(s.state.pending(s.a.id))
            self.assertTrue(all(method == "GET" for method, _ in s.cpa.trace))
            self.assertFalse(any(url.startswith("/v0/") for _, url in s.cpa.trace))

    def test_billing_not_ready_is_not_bad_input_or_a_pending_write(self):
        with site() as s:
            limits = "/ops-api/keys/limits?pool=" + s.a.number
            command = s.create()
            s.cpa.billing_available = False
            for result in (s.request(limits), s.request("/ops-api/keys/create", body=command)):
                self.assertEqual(result.status_code, 503)
                self.assertEqual(result.json()["code"], "billing-unavailable")
                self.assertEqual(result.json()["operationStatus"], "failed")
            self.assertFalse(s.directory()["writePending"])
            self.assertTrue(all(method == "GET" for method, _ in s.cpa.trace))
            self.assertEqual(len(s.cpa.keys), 1)
            s.cpa.billing_available = True
            self.assertTrue(s.data(limits)["pluginHealth"]["available"])
            self.assertTrue(s.data("/ops-api/keys/create", body=command)["ok"])
            self.assertEqual(len(s.cpa.keys), 2)

    def test_only_limit_writes_still_require_a_strong_cpa_version(self):
        with site(keys_write=False, billing_write=True) as s:
            s.cpa.omit_etag = True
            row = s.data("/ops-api/status")["cliproxyStacks"][0]
            writable = [c["ok"] for c in row["checks"] if c["detail"] == "强 ETag"]
            self.assertEqual(writable, [False])
            self.assertIsNone(s.data("/ops-api/keys/limits?pool=" + s.a.number)["configVersion"])
            self.assertTrue(all(method == "GET" for method, _ in s.cpa.trace))

    def test_missing_from_billing_roster_is_pending_and_cannot_be_edited(self):
        with site() as s:
            sid = scope(s.cpa.keys[0])
            original = s.cpa.active.pop(sid)
            for pending, expected in (
                (None, "syncing"),
                ({"in_config": False}, "syncing"),
                ({"deleted_at": "2026-01-01"}, "unavailable"),
                ({"in_config": False, "plan_id": "shared"}, "unavailable"),
            ):
                if pending is not None:
                    s.cpa.active[sid] = dict(original, **pending)
                row = s.data("/ops-api/keys/limits?pool=" + s.a.number)["keys"][0]
                self.assertEqual(row["state"], expected)
                self.assertIsNone(row["version"])
                self.assertIsNone(row["concurrencyLimit"])
            self.assertTrue(all(method == "GET" for method, _ in s.cpa.trace))

    def test_subcent_balance_is_not_reported_as_zero_or_exhausted(self):
        with site() as s:
            sid, kid = scope(s.cpa.keys[0]), key_id(s.cpa.keys[0])
            cmd = s.policy(kid, enabled=True, amount="1.25", period="daily")
            s.data("/ops-api/keys/limits", body=cmd)
            dim = s.cpa.active[sid]["windows"][0]["dimensions"][0]
            for used, remaining, state in (
                ("1.24999", "0.00001", "active"),
                ("1.24999999999999999", "0.00000000000000001", "active"),
                ("1.25", "0.0000", "exhausted"),
                ("1.2501", "0.0000", "exhausted"),
            ):
                for supplied in (True, False):
                    dim["used"] = used
                    if supplied:
                        dim["remaining"] = remaining
                    else:
                        dim.pop("remaining")
                    row = s.data("/ops-api/keys/limits?pool=" + s.a.number)["keys"][0]
                    self.assertEqual((row["state"], row["usage"]["remaining"]), (state, remaining))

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
            self.assertNotIn("cycle_anchor_at", first)
            # An older client adjusts an existing anchored plan without a cycle field.
            first["cycle_anchor_at"] = "2026-01-01T00:00:00Z"
            save(enabled=True, amount="25.00", period="weekly")
            latest = s.cpa.plans[plan]["windows"][0]
            self.assertEqual(s.cpa.submitted_window["cycle_anchor_at"], first["cycle_anchor_at"])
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
            # The plan remains, but unbinding ended the subscription. Model
            # a new rolling window before its first billable request.
            answer = s.cpa.answer

            def new_cycle(req):
                result = answer(req)
                if req.command == "PATCH":
                    view = s.cpa.active[sid]["windows"][0]
                    view.pop("start_at")
                    view.pop("end_at")
                    view["dimensions"][0]["used"] = 0
                return result

            s.cpa.answer = new_cycle
            save(enabled=True, amount="8.00", period="weekly")
            self.assertNotIn("cycle_anchor_at", s.cpa.submitted_window)
            self.assertEqual(s.cpa.submitted_window["id"], first["id"])
            self.assertFalse(s.state.pending(s.a.id))
            self.assertEqual(s.cpa.active[sid]["concurrency_limit"], 3)

    def test_unified_budget_preserves_phase_until_explicitly_cleared(self):
        with site() as s, patch("cpa_deck.budget_cycle.time") as clock:
            clock.time.return_value = 1767312000  # 2026-01-02 UTC
            anchor = 1767830400  # 2026-01-08 UTC
            path = "/ops-api/keys/limits"
            kid = key_id(s.cpa.keys[0])
            policy = dict(enabled=True, amount="10.00", period="weekly", cycleAnchor=anchor)

            def save(**changes):
                cmd = s.policy(kid, **(policy | changes))
                self.assertEqual(s.data(path, body=cmd)["operationStatus"], "succeeded")
                return s.data(path + "?pool=" + s.a.number)["keys"][0]

            row = save()
            self.assertEqual(row["policy"], policy)
            self.assertEqual(s.cpa.submitted_window["cycle_anchor_at"], "2026-01-08T00:00:00Z")
            stale = s.policy(kid, **policy)
            # Billing can retain an older UTC spelling of the same weekly phase.
            window = next(iter(s.cpa.plans.values()))["windows"][0]
            window["cycle_anchor_at"] = "2026-01-01T00:00:00.000Z"
            self.assertEqual(s.request(path, body=stale).status_code, 409)
            self.assertNotIn(("PATCH", BILLING + "/plans"), s.cpa.trace)
            updated = save(amount="14.00")
            self.assertEqual(s.cpa.submitted_window["id"], window["id"])
            self.assertEqual(s.cpa.submitted_window["cycle_anchor_at"], window["cycle_anchor_at"])
            self.assertEqual(updated["policy"]["cycleAnchor"], anchor - 604800)
            self.assertEqual(updated["usage"], dict(row["usage"], remaining="12.0000"))
            shifted = save(cycleAnchor=anchor - 3600)
            self.assertEqual(shifted["policy"]["cycleAnchor"], anchor - 3600)
            self.assertEqual(s.cpa.submitted_window["cycle_anchor_at"], "2026-01-07T23:00:00Z")
            independent = save(cycleAnchor=None)
            self.assertNotIn("cycle_anchor_at", s.cpa.submitted_window)
            self.assertEqual(
                independent["policy"], dict(enabled=True, amount="10.00", period="weekly")
            )
            self.assertFalse(s.state.pending(s.a.id))

    def test_unified_budget_preflight_and_batch_conflicts_do_not_write(self):
        with site() as s, patch("cpa_deck.budget_cycle.time") as clock:
            now = clock.time.return_value = 1767312000
            self.bind_first(s)
            path = "/ops-api/keys/limits"
            query = path + "?pool=" + s.a.number
            preview = s.data(query)
            self.assertTrue(preview["pluginHealth"]["usdBudgets"])
            kid = preview["keys"][0]["keyId"]
            policy = dict(enabled=True, amount="8.00", period="daily")

            def conflict(anchor, code):
                cmd = s.policy(kid, **policy, cycleAnchor=anchor)
                cmd["batchVersion"] = preview["batchVersion"]
                reply = s.request(path, body=cmd)
                self.assertEqual(reply.status_code, 409)
                self.assertEqual(reply.json()["code"], code)
                self.assertEqual(reply.json()["operationStatus"], "conflict")
                for field in ("requestId", "pool", "keyId"):
                    self.assertEqual(reply.json()[field], cmd[field])

            for anchor in (now - 1, now, now + 86401):
                with self.subTest(anchor=anchor):
                    conflict(anchor, "changed")
            for version in (None, "unknown", "1.3.9", "1.4.12"):
                with self.subTest(version=version):
                    s.cpa.billing_version = version
                    health = s.data(query)["pluginHealth"]
                    self.assertEqual(health, dict(available=True, usdBudgets=False))
                    conflict(now + 86400, "billing-cycle")
            conflict(None, "billing-cycle")
            self.assertFalse(s.state.pending(s.a.id))
            self.assertTrue(all(method == "GET" for method, _ in s.cpa.trace))
            s.cpa.billing_version = "v1.4.13"
            s.data(path, body=s.policy(kid, **policy))
            self.assertNotIn("cycle_anchor_at", s.cpa.submitted_window)
            self.assertEqual(s.cpa.submitted_window["amount"], 8)
            s.data(path, body=s.policy(kid, **policy, cycleAnchor=now + 86400))
            self.assertEqual(s.cpa.submitted_window["amount"], 8)
            self.assertEqual(s.cpa.submitted_window["cycle_anchor_at"], "2026-01-03T00:00:00Z")

    def test_unconfirmed_cycle_anchor_holds_the_original_request_without_retry(self):
        with site() as s, patch("cpa_deck.budget_cycle.time") as clock:
            clock.time.return_value = 1767312000
            path = "/ops-api/keys/limits"
            policy = dict(enabled=True, amount="8.00", period="weekly", cycleAnchor=1767830400)
            cmd = s.policy(key_id(s.cpa.keys[0]), **policy)
            answer = s.cpa.answer

            def ignore_anchor(req):
                result = answer(req)
                if req.command == "POST" and req.path == BILLING + "/plans":
                    next(iter(s.cpa.plans.values()))["windows"][0].pop("cycle_anchor_at", None)
                return result

            s.cpa.answer = ignore_anchor
            for _ in range(2):
                reply = s.request(path, body=cmd)
                self.assertEqual(reply.status_code, 409)
                self.assertEqual(reply.json()["operationStatus"], "reconcile_required")
                self.assertEqual(s.state.pending(s.a.id), cmd["requestId"])
            receipt = s.data(
                "/ops-api/operations",
                body=dict(pool=s.a.number, requestId=cmd["requestId"], action="budget"),
            )
            self.assertEqual(receipt["operationStatus"], "reconcile_required")
            self.assertEqual(receipt["keyId"], cmd["keyId"])
            self.assertEqual(s.cpa.submitted_window["cycle_anchor_at"], "2026-01-08T00:00:00Z")
            self.assertEqual(s.cpa.trace.count(("POST", BILLING + "/plans")), 1)

    def test_live_cycle_must_not_lose_usage_when_only_amount_changes(self):
        with site() as s:
            kid = key_id(s.cpa.keys[0])
            path = "/ops-api/keys/limits"
            s.data(path, body=s.policy(kid, enabled=True, amount="10.00", period="weekly"))
            cmd = s.policy(kid, enabled=True, amount="12.00", period="weekly")
            sid = scope(s.cpa.keys[0])
            # Emulate an already active cycle with more usage than the
            # nominal response after PATCH, while still inside the period.
            s.cpa.active[sid]["windows"][0]["dimensions"][0]["used"] = 3
            with patch("cpa_deck.native.time") as clock:
                clock.monotonic.return_value = 1
                clock.time.return_value = 1767312000
                result = s.request(path, body=cmd)
            self.assertEqual(result.json()["operationStatus"], "reconcile_required")
            self.assertEqual(s.state.pending(s.a.id), cmd["requestId"])
            self.assertEqual(sum(m == "PATCH" for m, _ in s.cpa.trace), 1)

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
                dict(concurrency=4, cycleAnchor=None),
                dict(enabled=False, amount=None, period=None, cycleAnchor=None),
                *(
                    dict(enabled=True, amount="9", period="daily", cycleAnchor=value)
                    for value in (True, 0, 1.5, "1", 253402300800)
                ),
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
