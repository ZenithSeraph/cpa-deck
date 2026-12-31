import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
import json
import sqlite3
from threading import Event
import time
import unittest
from unittest.mock import patch

from anyio.to_thread import current_default_thread_limiter
from cpa_deck.auth import Access, parse
from cpa_deck.demo import demo
from cpa_deck.http import application
from cpa_deck.pool_display import Choice
from cpa_deck.service import Service
from cpa_deck.state import Problem, State
from tests.support import (
    site,
    OWNER,
    MEMBER,
    PUBLIC,
    BILLING_LINK,
    Issuer,
    local_server,
    rid,
    edit_snapshot,
)
import httpx


class IdentityTests(unittest.TestCase):
    def test_public_errors_keep_the_public_revision_and_omit_admin_write_metadata(self):
        from cpa_deck.assets import MANAGEMENT_UI, PUBLIC_UI

        with site(legacy_public=True, public_slug="one", public_name="One") as s:
            route = "/ops-public-api/one/status"
            headers = {"Host": PUBLIC}
            missing = s.request("/ops-public-api/missing/status", None, headers=headers)
            with patch.object(Service, "public", side_effect=OSError("fixture")):
                failed = s.request(route, None, headers=headers)
            invalid = s.request("/admin/", None, headers=headers, body={})
            for response, status in ((missing, 404), (failed, 503), (invalid, 405)):
                self.assertEqual(response.status_code, status)
                data = response.json()
                self.assertEqual(data["uiRevision"], PUBLIC_UI)
                self.assertFalse(data["ok"])
                self.assertNotIn("version", data)
                self.assertNotIn("operationStatus", data)
                self.assertNotIn("fixture", response.text)
            denied = s.request("/admin/", None)
            self.assertEqual(denied.status_code, 401)
            self.assertEqual(denied.json()["uiRevision"], MANAGEMENT_UI)

    def test_crawler_guidance_is_read_only_and_public_host_only(self):
        with site(legacy_public=True, public_slug="one", public_name="One") as s:
            path = "/robots.txt"
            headers = {"Host": PUBLIC}
            text = b"User-agent: *\nDisallow: /\n"
            for method in ("GET", "HEAD"):
                result = s.request(path, None, headers=headers, method=method)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.content, text if method == "GET" else b"")
                self.assertEqual(result.headers["content-length"], str(len(text)))
                self.assertTrue(result.headers["content-type"].startswith("text/plain"))
                self.assertIn("noindex", result.headers["x-robots-tag"])
            self.assertEqual(s.request(path, None, headers=headers, body={}).status_code, 405)
            self.assertEqual(s.request(path, None).status_code, 401)
            self.assertEqual(s.request(path, OWNER).status_code, 404)
            self.assertEqual(s.request(path + "/", None, headers=headers).status_code, 404)
            public = s.request("/" + s.a.public_slug + "/", None, headers=headers)
            self.assertEqual(public.status_code, 200)
            self.assertIn("noindex", public.headers["x-robots-tag"])

    def test_portal_redirect_is_local_to_this_team_and_never_forwards_parameters(self):
        with site() as s:
            path = "/ops-api/account-security"
            self.assertEqual(s.request(path, None).status_code, 401)
            self.assertEqual(s.request(path, MEMBER).status_code, 403)
            s.grant(permissions=[])
            for actor in (OWNER, MEMBER):
                self.assertTrue(s.data("/ops-access", actor)["capabilities"]["accountSecurity"])
                res = s.request(path, actor, follow_redirects=False)
                self.assertEqual(res.status_code, 302)
                self.assertEqual(res.headers["location"], s.cfg.issuer + "/")
                self.assertIn("no-store", res.headers["cache-control"])
                self.assertEqual(res.headers["referrer-policy"], "no-referrer")
                self.assertNotIn("set-cookie", res.headers)
            for res in (
                s.request(path, body={}),
                s.request(path + "?redirect_url=elsewhere"),
                s.request(path, headers={"Host": PUBLIC}),
            ):
                self.assertIn(res.status_code, (404, 405))
                self.assertNotIn("location", res.headers)

    def test_valid_signature_required_everywhere(self):
        with site() as s:
            for route in (
                "/",
                "/admin/",
                "/account/",
                "/pools/",
                "/pools/spruce/",
                "/pools/spruce/app.js",
                "/ops/",
                "/ops-access",
                "/ops/app.js",
                "/ops/pools/",
                "/ops/pools/spruce/",
                "/ops-api/status",
                "/ops-api/keys",
                "/ops-pool-api/spruce/status",
                "/ops-api/admins",
                "/ops-api/pools",
            ):
                invalid = s.request(
                    route,
                    None,
                    headers={
                        "Cf-Access-Authenticated-User-Email": OWNER,
                        "X-Forwarded-User": OWNER,
                        "Authorization": "Bearer " + s.cpa.secret,
                        "Cookie": "CF_Authorization=" + s.issuer.assertion(),
                    },
                )
                self.assertEqual(invalid.status_code, 401, route)
            self.assertEqual(s.fetch.call_count, 0)
            self.assertEqual(s.cpa.trace, [])
            data = s.request("/admin/")
            self.assertEqual(data.status_code, 200)
            self.assertIn("frame-ancestors 'none'", data.headers["content-security-policy"])
            self.assertIn("no-store", data.headers["cache-control"])
            self.assertEqual(s.request("/ops-access", "missing@example.com").status_code, 403)

    def test_source_flags_and_checks_do_not_imply_missing_addons_are_broken(self):
        with site(keys_write=False, billing=False, billing_write=False, links={}) as s:
            info = s.request("/ops-access").json()
            entry = next(p for p in info["pools"] if p["slug"] == "spruce")
            for flag in ("ledger", "keeper", "billing", "limits", "writable"):
                self.assertIs(entry[flag], False)
            stack = next(
                p
                for p in s.request("/ops-api/status").json()["cliproxyStacks"]
                if p["publicSlug"] == "spruce"
            )
            self.assertTrue(stack["ok"])
            self.assertEqual([c["label"] for c in stack["checks"]], ["CPA v8"])
            self.assertTrue(stack["checks"][0]["ok"])
            self.assertFalse(stack["quotaSummary"]["sourceAvailable"])
            self.assertFalse(stack["keyUsage"]["available"])
            self.assertNotIn("billing", str(s.cpa.trace).lower())

    def test_only_fixed_static_responses_negotiate_gzip(self):
        from cpa_deck import __version__

        with site() as s:
            for path in ("/admin/", "/admin/app.js", "/admin/admins.css", "/admin/admins.js"):
                raw = s.request(path, headers={"Accept-Encoding": "br, gzip;q=0"})
                packed = s.request(path, headers={"Accept-Encoding": "gzip;q=0.9, br"})
                self.assertNotIn("content-encoding", raw.headers)
                self.assertEqual(packed.headers["content-encoding"], "gzip")
                self.assertEqual(packed.headers["vary"], "Accept-Encoding")
                self.assertEqual(packed.content, raw.content)
                self.assertLess(int(packed.headers["content-length"]), len(raw.content))
                self.assertEqual(
                    packed.headers["content-security-policy"],
                    raw.headers["content-security-policy"],
                )
                self.assertIn("no-store", packed.headers["cache-control"])
            self.assertIn("?v=" + __version__, s.request("/admin/").text)
            for response in (
                s.request("/ops/", None),
                s.request("/ops-access"),
                s.request("/ops-api/status"),
            ):
                self.assertNotIn("content-encoding", response.headers)

    def test_claims_and_key_binding(self):
        with site() as s:
            now = int(time.time())
            for delta in [
                dict(iss="https://unrelated.example.com"),
                dict(aud=["other"]),
                dict(aud=None),
                dict(nbf=now + 400),
                dict(exp=now - 2),
                dict(iat=now + 25),
                dict(iat=True),
                dict(nbf=None),
                dict(sub=""),
                dict(type="org"),
                dict(email=None),
                dict(type=None),
                dict(common_name="machine"),
                dict(headers={"jku": "https://example.com/"}),
            ]:
                token = s.issuer.assertion(**delta)
                self.assertEqual(
                    s.request(
                        "/ops-access", None, headers={"Cf-Access-Jwt-Assertion": token}
                    ).status_code,
                    401,
                    delta.keys(),
                )
            for bad in [Issuer(s.cfg).assertion(), "eyJhbGciOiJub25lIn0.e30.", ".", "a.b.c"]:
                self.assertEqual(
                    s.request(
                        "/ops-access", None, headers={"Cf-Access-Jwt-Assertion": bad}
                    ).status_code,
                    401,
                )
            self.assertEqual(s.request("/ops-access").status_code, 200)
            self.assertEqual(s.fetch.call_count, 1)
            with self.assertRaises(ValueError):
                parse(b'{"alg":"none","alg":"RS256"}')

    def test_duplicate_headers_and_keys(self):
        with site() as s:
            assertion = s.issuer.assertion()
            r = s.client.get(
                "/ops-access",
                headers=[
                    ("Host", s.cfg.admin_host),
                    ("Cf-Access-Jwt-Assertion", assertion),
                    ("cf-access-jwt-assertion", assertion),
                ],
            )
            self.assertNotEqual(r.status_code, 200)
            s.fetch.return_value = [s.issuer.jwk, s.issuer.jwk]
            self.assertEqual(s.request("/ops-access").status_code, 401)

    def test_key_rotation_outage_and_throttling(self):
        with site() as s:
            validator = Access(s.cfg)
            self.assertEqual(validator.verify(s.issuer.assertion()), OWNER)
            replacement = Issuer(s.cfg)
            replacement.jwk["kid"] = "next"
            s.fetch.return_value = [replacement.jwk]
            with self.assertRaises(ValueError):
                validator.verify(replacement.assertion())
            self.assertEqual(s.fetch.call_count, 1)
            validator.refresh_after = 0
            self.assertEqual(validator.verify(replacement.assertion()), OWNER)
            validator.expires = validator.refresh_after = 0
            s.fetch.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                validator.verify(replacement.assertion())

    def test_no_cross_host_confusion(self):
        with site() as s:
            for path in [
                "/ops/",
                "/ops-access",
                "/ops-api/status",
                "/ops-api/admins",
                "/ops/pools/",
            ]:
                self.assertEqual(
                    s.request(
                        path, headers={"Host": PUBLIC, "X-Forwarded-Host": s.cfg.admin_host}
                    ).status_code,
                    404,
                )
            self.assertEqual(
                s.request("/ops/", headers={"Host": "unknown.example.com"}).status_code, 421
            )
            self.assertEqual(s.request("/ops/", body={}, headers={"Host": PUBLIC}).status_code, 405)
            self.assertEqual(
                s.request("/ops-public-api/spruce/status", headers={"Host": PUBLIC}).status_code,
                404,
            )
            self.assertFalse(s.fetch.called)
            self.assertFalse(s.cpa.trace)

    def test_origin_content_size_and_scope(self):
        with site() as s:
            for headers in [
                {"Origin": "null"},
                {"Origin": "https://usage.example.com"},
                {"Origin": "https://deck.example.com:443"},
                {"X-Deck-Request": ""},
                {"Sec-Fetch-Site": "cross-site"},
                {"Content-Type": "text/plain"},
            ]:
                self.assertIn(
                    s.request("/ops-api/admins", body={}, headers=headers).status_code, (403, 415)
                )
            self.assertEqual(s.request("/ops-api/admins", body={"a": "a" * 17000}).status_code, 413)
            for path in [
                "/ops-api/keys?pool=1&pool=2",
                "/ops-api/status?pool=x",
                "/ops-api//status",
                "/ops-api/%73tatus",
                "/v8/management/config",
                "/ops-pool-api/ocean/keeper-native/",
                "/pool-native/spruce/management.html",
                "/ops-api/status.json",
            ]:
                self.assertIn(s.request(path).status_code, (400, 403, 404))
            self.assertEqual(s.request("/ops-api/keys", body={}, method="PUT").status_code, 405)
            self.assertFalse(s.cpa.trace)


class PublicRefreshTests(unittest.TestCase):
    def setUp(self):
        s = self.enterContext(site())
        self.a = replace(s.a, public_slug="one", public_name="One")
        self.b = replace(s.b, public_slug="two", public_name="Two")
        self.service = Service(replace(s.cfg, pools={p.id: p for p in (self.a, self.b)}))
        self.addCleanup(self.service.shutdown)

    def test_display_zone_can_change_on_the_same_public_and_compact_snapshot(self):
        service = self.service
        with patch("cpa_deck.updates.display_zone", return_value="Europe/Paris") as zone:
            first = service.read(OWNER, None, "status", {"compact": "2"})
            self.assertEqual(first["displayTimeZone"], "Europe/Paris")
            self.assertEqual(service.public("one")["displayTimeZone"], "Europe/Paris")
            zone.return_value = "Asia/Singapore"
            query = dict(compact="2", since=first["snapshotId"])
            same = service.read(OWNER, None, "status", query)
            self.assertTrue(same["unchanged"])
            self.assertEqual(same["displayTimeZone"], "Asia/Singapore")
            self.assertEqual(service.public("one")["displayTimeZone"], "Asia/Singapore")
            self.assertNotIn("displayTimeZone", service.published[self.a.id][1])
            self.assertNotIn("tibosay", same)

    def test_reset_notice_does_not_enter_pool_cache_or_authorize_any_read(self):
        service = self.service
        self.assertIsNone(service.reset_notices)
        enabled = Service(replace(service.config, tibosay=True))
        self.addCleanup(enabled.shutdown)
        feed = enabled.reset_notices
        by = int(time.time()) + 7200
        with patch("cpa_deck.reset_notice.HTTPSConnection") as transport:
            normal = service.read(OWNER, None, "status", {"compact": "2"})
            self.assertNotIn("codexReset", normal)
            self.assertNotIn("codexReset", service.public("one"))
            feed._finish(by)
            full = enabled.read(OWNER, None, "status", dict(compact="2", noticePool=self.a.number))
            self.assertEqual(full["codexReset"]["by"], by)
            for name in ("one", "two"):
                notice = enabled.public(name)["codexReset"]
                self.assertEqual(set(notice), {"by", "validFor"})
                self.assertEqual(notice["by"], by)
            self.assertNotIn("codexReset", enabled.published[self.a.id][1])
            with self.assertRaises(Problem):
                enabled.public("missing")
            with self.assertRaises(Problem):
                enabled.read(MEMBER, self.a.id, "status", {})
            feed._finish(None)
            poll = dict(compact="2", since=full["snapshotId"], noticePool=self.a.number)
            unchanged = enabled.read(OWNER, None, "status", poll)
            self.assertTrue(unchanged["unchanged"])
            self.assertNotIn("codexReset", unchanged)
            self.assertNotIn("codexReset", enabled.public("one"))
            transport.assert_not_called()

    def test_notice_refresh_requires_successful_encoding_and_the_original_choice(self):
        enabled = Service(replace(self.service.config, tibosay=True))
        self.addCleanup(enabled.shutdown)
        feed = enabled.reset_notices
        params = dict(compact="2", noticePool=self.a.number)
        feed._finish(int(time.time()) + 3600)

        def fail(data):
            self.assertIn("codexReset", data)
            raise ValueError("encoding failed")

        def status(encode):
            return enabled.start_status(OWNER, None, params, encode=encode).finish()

        def change_directory(data):
            encoded = json.dumps(data)
            enabled.directory_generation = str(enabled.directory_generation) + "x"
            return encoded

        def public(encode):
            return enabled.public("one", encode=encode)

        with patch.object(feed, "refresh_if_due") as refresh:
            for read in (status, public):
                with self.assertRaisesRegex(ValueError, "encoding failed"):
                    read(fail)
                if read is status:
                    with self.assertRaises(Problem) as problem:
                        read(change_directory)
                    self.assertEqual(problem.exception.code, "changed")
                refresh.assert_not_called()
                states = [True, False] if read is status else [False]
                with patch.object(feed, "current", side_effect=states):
                    result = json.loads(read(json.dumps))
                self.assertNotIn("codexReset", result)
                self.assertNotIn("tibosay", result)
                refresh.assert_not_called()
                self.assertIn("codexReset", json.loads(read(json.dumps)))
                refresh.assert_called_once()
                refresh.reset_mock()

    def test_final_scope_check_covers_disabled_missing_and_active_notices(self):
        service = self.service
        params = dict(compact="2", noticePool=self.a.number)
        service.snapshot(self.a)
        enabled = Service(replace(service.config, tibosay=True))
        self.addCleanup(enabled.shutdown)
        enabled.snapshot(self.a)
        feed = enabled.reset_notices
        key = enabled._notice_key(self.a)
        feed._finish(int(time.time()) + 3600)

        def change(pool, value):
            with active.state.db() as db:
                db.execute("INSERT OR REPLACE INTO pools VALUES(?,?)", (pool.id, int(value)))
            active.directory_generation = rid()

        def disable(pool):
            def encode(data):
                result = json.dumps(data)
                change(pool, False)
                return result

            return encode

        cases = (
            (service, None),
            (enabled, None),
            (enabled, Choice(False, "off")),
            (enabled, Choice(True, "on")),
        )
        for active, choice in cases:
            with self.subTest(enabled=active is enabled, choice=choice):
                feed.choices[key] = choice
                with patch.object(feed, "refresh_if_due") as refresh:
                    try:
                        raw = active.public("one", encode=disable(self.b))
                        visible = bool(choice and choice.enabled)
                        self.assertEqual("codexReset" in json.loads(raw), visible)
                        self.assertEqual(refresh.call_count, int(visible))
                        refresh.reset_mock()
                        with self.assertRaises(Problem) as missing:
                            active.public("one", encode=disable(self.a))
                        self.assertEqual(missing.exception.status, 404)
                        refresh.assert_not_called()
                        change(self.a, True)
                        change(self.b, True)
                        read = active.start_status(OWNER, None, params, encode=disable(self.a))
                        with self.assertRaisesRegex(Problem, "changed"):
                            read.finish()
                        refresh.assert_not_called()
                    finally:
                        change(self.a, True)
                        change(self.b, True)

    def test_public_weekly_choice_is_scoped_and_requires_no_optional_permission(self):
        with (
            site(legacy_public=True, public_slug="one", public_name="One", public_quota=True) as s,
            patch("cpa_deck.reset_notice.HTTPSConnection") as transport,
        ):
            path = "/ops-pool-api/spruce/quota/weekly"
            mine = "/ops-pool-api/spruce/status?compact=2&noticePool=" + s.a.number
            owner = "/ops-api/status?compact=2&noticePool="
            public = "/ops-public-api/one/status?compact=1"

            def published():
                data = s.data(public, None, headers={"Host": PUBLIC})
                self.assertTrue({"weeklyVisibility", "tibosay", "codexReset"}.isdisjoint(data))
                return data["stacks"][0]

            s.grant(permissions=[])
            access = s.data("/ops-access", MEMBER)
            self.assertEqual(access["capabilities"]["weeklyPools"], ["spruce"])
            self.assertNotIn("tibosay", access["capabilities"])
            self.assertNotIn("weeklyVisibility", s.data(owner + s.b.number))
            first = s.data(mine, MEMBER)
            row = first["weeklyVisibility"]
            self.assertTrue(row["enabled"])
            status = first["cliproxyStacks"][0]["poolStatus"]
            self.assertEqual(published()["poolStatus"], status)
            self.assertIn("weeklyQuota", published())
            body = dict(row, enabled=False)
            self.assertEqual(s.request(path, MEMBER).status_code, 405)
            self.assertEqual(s.request(path, OWNER, body=body).status_code, 409)
            for bad in (dict(body, enabled=0), dict(body, extra=True)):
                self.assertEqual(s.request(path, MEMBER, body=bad).status_code, 400)
            foreign = {"Origin": "https://other.example.com"}
            self.assertEqual(s.request(path, MEMBER, body, foreign).status_code, 403)
            self.assertEqual(s.request(path, MEMBER, dict(body, pool=s.b.number)).status_code, 403)
            self.assertTrue(s.data(path, MEMBER, body)["ok"])
            self.assertEqual(s.request(path, MEMBER, body).status_code, 409)
            same = s.data(mine + "&since=" + first["snapshotId"], MEMBER)
            self.assertTrue(same["unchanged"])
            self.assertFalse(same["weeklyVisibility"]["enabled"])
            self.assertNotIn("weeklyQuota", published())
            self.assertEqual(published()["poolStatus"], status)
            row = s.data(owner + s.a.number)["weeklyVisibility"]
            self.assertFalse(row["enabled"])
            self.assertTrue(s.data(path, OWNER, dict(row, enabled=True))["ok"])
            self.assertIn("weeklyQuota", published())
            s.grant([s.b.number], permissions=[])
            self.assertEqual(s.request(path, MEMBER, body).status_code, 403)
            self.assertNotIn("weeklyVisibility", s.data(owner + s.b.number))
            self.assertIn("weeklyQuota", published())
            transport.assert_not_called()

    def test_notice_scope_persists_independently_and_keeps_public_responses_minimal(self):
        path = "/ops-pool-api/spruce/quota/notice"
        other = "/ops-pool-api/ocean/quota/notice"
        with (
            patch("cpa_deck.reset_notice._read", return_value=None) as fetch,
            patch("cpa_deck.reset_notice.ResetNotices.refresh_if_due") as trigger,
            site(legacy_public=True, public_slug="one", public_name="One", tibosay=True) as s,
        ):
            a, b = s.a.number, s.b.number
            mine = "/ops-pool-api/spruce/status?compact=2&noticePool=" + a
            owner = "/ops-api/status?compact=2&noticePool="
            self.assertEqual(s.request(mine, MEMBER).status_code, 403)
            s.grant(permissions=[])
            access = s.data("/ops-access", MEMBER)
            self.assertTrue(access["capabilities"]["tibosay"])
            start = s.data(mine, MEMBER)
            enabled = start["tibosay"]
            self.assertTrue(enabled["enabled"])
            self.assertEqual(enabled["pool"], a)
            command = dict(enabled, enabled=False)
            self.assertEqual(s.request(other, MEMBER, body=command).status_code, 403)
            self.assertEqual(s.request(owner + b, MEMBER).status_code, 403)
            self.assertEqual(s.request(mine.replace(a, b), MEMBER).status_code, 403)
            self.assertEqual(s.request(path, OWNER, body=command).status_code, 409)
            self.assertEqual(s.request(path, MEMBER, body=dict(command, pool=b)).status_code, 403)
            self.assertEqual(s.request(path, MEMBER, body=dict(command, extra=1)).status_code, 400)
            for bad in (1, "true", None):
                self.assertEqual(
                    s.request(path, MEMBER, body=dict(command, enabled=bad)).status_code, 400
                )
            for headers in (
                {"Origin": "https://example.org"},
                {"Sec-Fetch-Site": "cross-site"},
                {"X-Deck-Request": ""},
            ):
                result = s.request(path, MEMBER, body=command, headers=headers)
                self.assertEqual(result.status_code, 403)
            self.assertTrue(s.data(path, MEMBER, body=command)["ok"])
            self.assertEqual(s.request(path, MEMBER, body=command).status_code, 409)
            trigger.reset_mock()
            updated = s.data(mine + "&since=" + start["snapshotId"], MEMBER)
            self.assertTrue(updated["unchanged"])
            self.assertFalse(updated["tibosay"]["enabled"])
            self.assertFalse(s.data(owner + a)["tibosay"]["enabled"])
            self.assertNotIn("tibosay", s.data("/ops-api/status"))
            public = s.data("/ops-public-api/one/status", None, headers={"Host": PUBLIC})
            self.assertNotIn("tibosay", public)
            self.assertNotIn("codexReset", public)
            trigger.assert_not_called()
            self.assertTrue(s.data(owner + b)["tibosay"]["enabled"])
            trigger.assert_called_once()
            self.assertEqual(trigger.call_args.args[0], Service._notice_key(s.b))
            restarted = Service(s.cfg)
            self.addCleanup(restarted.shutdown)
            persisted = restarted.read(OWNER, None, "status", dict(noticePool=a))
            self.assertFalse(persisted["tibosay"]["enabled"])
            stale = dict(updated["tibosay"], enabled=True)
            s.grant(permissions=["issue"])
            s.grant(permissions=[])
            self.assertEqual(s.request(path, MEMBER, body=stale).status_code, 409)
            current = s.data(mine, MEMBER)["tibosay"]
            self.assertTrue(s.data(path, MEMBER, body=dict(current, enabled=True))["ok"])
            self.assertTrue(s.data(owner + a)["tibosay"]["enabled"])
            fetch.assert_not_called()

    def test_repeated_admin_polls_reuse_only_current_generations(self):
        service = self.service
        params = dict(compact="2")
        first = service.read(OWNER, None, "status", params)
        params["since"] = first["snapshotId"]
        with (
            patch.object(service, "events", return_value={"events": [{"title": "Latest"}]}),
            patch("cpa_deck.service.collect") as collect,
        ):
            same = service.read(OWNER, None, "status", params)
            self.assertTrue(same["unchanged"])
            self.assertNotIn("cliproxyStacks", same)
            self.assertEqual(same["operations"]["events"], [{"title": "Latest"}])
            collect.assert_not_called()
        self.assertNotIn("snapshotId", service.public("one"))
        self.assertNotIn("accessRevision", service.public("one"))
        self.assertEqual(same["accessRevision"], first["accessRevision"])
        original = first["cliproxyStacks"]
        service.invalidate(self.b, refresh=False)
        self.assertIsNone(service._snapshot_id(OWNER, True, None, [self.a, self.b], original))
        renewed = service.read(OWNER, None, "status", params)
        self.assertNotEqual(first["snapshotId"], renewed["snapshotId"])
        self.assertIs(renewed["cliproxyStacks"][0], original[0])
        self.assertIsNot(renewed["cliproxyStacks"][1], original[1])
        live = replace(self.a, banked_reset=True)
        self.assertIsNone(service._snapshot_id(OWNER, True, live.id, [live], [original[0]]))

    def test_one_locked_read_skips_only_that_pool_then_recovers(self):
        service = self.service
        enabled = service.state.enabled
        failed = False
        reading, release, recovered, other = Event(), Event(), Event(), Event()

        def once(pool):
            nonlocal failed
            if pool == self.a and not failed:
                failed = True
                reading.set()
                self.assertTrue(release.wait(3))
                raise sqlite3.OperationalError("database is locked")
            return enabled(pool)

        def collect(state, native, keeper):
            (recovered if native.pool == self.a else other).set()
            return {"ok": True}, {"pool": native.pool.public_name}

        rounds = 0

        def tick(seconds):
            nonlocal rounds
            rounds += 1
            self.assertEqual(seconds, 25)
            if rounds == 1:
                # Another pool must finish while this read is still in flight.
                # Only advance the simulated 25s tick once the failed job has retired.
                try:
                    self.assertTrue(reading.wait(3))
                    self.assertTrue(other.wait(3))
                    with service.queue_lock:
                        first = service.queued[self.a.id]
                    self.assertIs(service._snapshot_job(self.a), first)
                finally:
                    release.set()
                self.assertIsNone(first.result(timeout=3))
                self.assertFalse(recovered.is_set())
                with self.assertRaisesRegex(Problem, "not-ready"):
                    service.public("one")
            else:
                self.assertTrue(recovered.wait(3))
                service.stop.set()

        with (
            patch.object(service.state, "enabled", side_effect=once),
            patch("cpa_deck.service.collect", side_effect=collect),
            patch.object(service.stop, "wait", side_effect=tick),
        ):
            service.scheduler()
            service.shutdown()
        self.assertEqual(rounds, 2)
        self.assertEqual(service.public("one"), {"pool": "One", "displayTimeZone": "Etc/UTC"})
        self.assertEqual(service.public("two"), {"pool": "Two", "displayTimeZone": "Etc/UTC"})

    def test_idle_members_change_only_the_private_retention_signal(self):
        service = self.service
        before = service.snapshot(self.a)
        mid = "member-" + rid()
        with service.state.db() as db:
            service.state._member_tables(db)
            db.execute(
                "INSERT INTO profiles VALUES(?,?,?,?,1)",
                (self.a.id, mid, "archived", "Past Member"),
            )
            db.execute("INSERT INTO member_idle VALUES(?,?,?)", (self.a.id, mid, int(time.time())))
        service.invalidate(self.a, refresh=False)
        after = service.snapshot(self.a)
        self.assertEqual(before["memberRevision"], after["memberRevision"])
        self.assertNotIn("retainedRevision", before)
        self.assertRegex(after["retainedRevision"], "^[0-9a-f]{64}$")
        self.assertNotIn("retainedRevision", service.snapshot(self.b))
        self.assertNotIn(mid, json.dumps(after))
        public = service.public("one")
        self.assertNotIn("retainedRevision", public)
        self.assertNotIn("writePending", public)
        self.assertNotIn("archived", json.dumps(public))

    def test_rename_keeps_anonymous_snapshot_and_replay_keeps_fresh_admin_data(self):
        service = self.service
        directory = service.directory(self.a)
        service.write(
            OWNER,
            None,
            "members/link",
            dict(
                memberMode="new",
                keyId=directory["keys"][0]["id"],
                requestId=rid(),
                configVersion=directory["configVersion"],
                alias="first",
                fullname="First Person",
                pool=self.a.number,
            ),
        )
        before = service.snapshot(self.a)
        other = service.snapshot(self.b)
        public = service.public("one")
        member = service.directory(self.a)["members"][0]
        body = dict(
            memberId=member["memberId"],
            expectedVersion=member["version"],
            expectedProfile=edit_snapshot(member),
            alias="ChangedAlias",
            fullname="Changed Name",
            requestId=rid(),
            pool=self.a.number,
        )
        service.write(OWNER, None, "members/update", body)
        self.assertEqual(service.public("one"), public)
        fresh = service.snapshot(self.a)
        self.assertNotEqual(fresh["memberRevision"], before["memberRevision"])
        service.write(OWNER, None, "members/update", body)
        self.assertIs(service.snapshot(self.a), fresh)
        self.assertIs(service.snapshot(self.b), other)
        self.assertNotIn("Changed", json.dumps(service.public("one")))

    def test_background_work_is_bounded_and_checks_activation_on_execution(self):
        service = self.service
        jobs = []
        with (
            patch.object(service.workers, "submit", side_effect=lambda *args: jobs.append(args)),
            patch("cpa_deck.service.collect") as collect,
        ):
            for _ in range(12):
                service.queue_public(self.a)
            self.assertEqual(len(jobs), 1)
            with patch.object(service.state, "enabled", return_value=False):
                func, pool = jobs.pop()
                func(pool)
            service.queue_public(self.a)
            service.shutdown()
            func, pool = jobs.pop()
            func(pool)
            service.queue_public(self.a)
            self.assertEqual(jobs, [])
            collect.assert_not_called()

    def test_public_and_admin_reads_share_a_slow_pool_without_starving_another(self):
        service = self.service
        started, release = Event(), Event()
        calls = []

        def collect(state, native, keeper):
            pool = native.pool
            calls.append(pool)
            if pool == self.a:
                started.set()
                release.wait(5)
            return {"id": pool.number}, {"pool": pool.public_name}

        with (
            patch("cpa_deck.service.collect", collect),
            patch.object(service.workers, "submit", wraps=service.workers.submit) as submit,
        ):
            service.queue_public(self.a)
            try:
                self.assertTrue(started.wait(3))
                waiting = [service._snapshot_job(self.a, bool(i % 2)) for i in range(12)]
                self.assertEqual(len(set(waiting)), 1)
                service.queue_public(self.b)
                fast = service._snapshot_job(self.b)
                self.assertEqual(fast.result(timeout=3), {"id": self.b.number})
                self.assertEqual(
                    service.public("two"), {"pool": "Two", "displayTimeZone": "Etc/UTC"}
                )
                self.assertFalse(waiting[0].done())
                self.assertEqual(submit.call_count, 2)
            finally:
                release.set()
            self.assertEqual(waiting[0].result(timeout=3), {"id": self.a.number})
            self.assertEqual(service.queued, {})
            self.assertEqual(calls, [self.a, self.b])
            service.invalidate(self.a, refresh=False)
            service.snapshot(self.a)
            self.assertEqual(calls, [self.a, self.b, self.a])

    def test_ordinary_hit_cannot_swallow_a_forced_refresh(self):
        service = self.service
        with (
            patch("cpa_deck.service.time", wraps=time) as clock,
            patch("cpa_deck.service.collect", side_effect=[({"v": n}, None) for n in range(3)]),
        ):
            clock.monotonic.return_value = 40
            first = service.snapshot(self.a)
            clock.monotonic.return_value = 42
            self.assertIs(service.snapshot(self.a, True), first)
            clock.monotonic.return_value = 43
            self.assertIs(service.snapshot(self.a), first)
            self.assertEqual(service.snapshot(self.a, True), {"v": 1})
            clock.monotonic.return_value = 63
            self.assertEqual(service.snapshot(self.a), {"v": 2})

    def test_failed_activation_lookup_does_not_cache_a_failure_or_fetch_balances(self):
        service = self.service
        with (
            patch.object(service.state, "enabled", side_effect=[sqlite3.OperationalError(), True]),
            patch("cpa_deck.service.collect", return_value=({"ok": True}, None)) as collect,
            patch("cpa_deck.service.banked.for_admin") as balances,
            patch.dict(service.config.pools, {self.a.id: replace(self.a, banked_reset=True)}),
        ):
            data = service.read(OWNER, self.a.id, "status", {"compact": "2"})
            self.assertTrue(data["cliproxyStacks"][0]["unavailable"])
            self.assertNotIn("snapshotId", data)
            self.assertEqual(service.queued, {})
            self.assertNotIn(self.a.id, service.cache)
            collect.assert_not_called()
            balances.assert_not_called()
            self.assertTrue(service.snapshot(self.a)["ok"])

    def test_status_only_fetches_reset_directory_with_the_individual_grant(self):
        service = self.service
        pool = replace(self.a, banked_reset=True)
        rights = []
        balance = dict(label="private-directory", resetRef="f" * 64)
        with (
            patch.dict(service.config.pools, {pool.id: pool}),
            patch.object(
                service.state, "access", side_effect=lambda *_: (False, {pool.id}, list(rights))
            ),
            patch("cpa_deck.service.collect", return_value=({"ok": True}, None)),
            patch("cpa_deck.service.banked.for_admin", return_value=balance) as directory,
        ):

            def status(**params):
                return service.read(MEMBER, pool.id, "status", params)

            for params in [{}, {"compact": "1"}, {"compact": "2"}]:
                self.assertNotIn("private-directory", str(status(**params)))
            snapshot = status(compact="2")["snapshotId"]
            self.assertTrue(status(compact="2", since=snapshot)["unchanged"])
            directory.assert_not_called()
            rights.append("reset")
            full = status(compact="2", since=snapshot)
            self.assertEqual(full["cliproxyStacks"], [balance])
            self.assertNotIn("snapshotId", full)
            directory.assert_called_once()

            def revoke(*args):
                rights.clear()
                return balance

            directory.side_effect = revoke
            with self.assertRaises(Problem) as stopped:
                status(compact="2")
            self.assertEqual(stopped.exception.status, 403)
            self.assertNotIn("private-directory", str(status(compact="2")))
            self.assertEqual(directory.call_count, 2)

    def test_revoked_reader_does_not_start_a_personal_balance_lookup(self):
        service = self.service
        active = self.a.id, self.b.id
        with (
            patch.dict(service.config.pools, {self.a.id: replace(self.a, banked_reset=True)}),
            patch.object(
                service.state, "access", side_effect=[(False, active, []), (False, {self.b.id}, [])]
            ),
            patch("cpa_deck.service.collect", return_value=({"ok": True}, None)),
            patch("cpa_deck.service.banked.for_admin") as balances,
        ):
            read = service.start_status(MEMBER, self.a.id, {})
            with self.assertRaises(Problem) as caught:
                read.finish()
            self.assertEqual(caught.exception.status, 403)
            balances.assert_not_called()


class ScopeTests(unittest.TestCase):
    def test_status_reuses_authorization_read_to_signal_personal_changes(self):
        with site() as s:
            s.grant([s.a.number, s.b.number])
            url = "/ops-pool-api/spruce/status?compact=2"
            first = s.data(url, MEMBER)
            revision = first["accessRevision"]
            self.assertEqual(revision, s.data("/ops-access", MEMBER)["accessRevision"])
            self.assertNotEqual(revision, s.data(url, OWNER)["accessRevision"])
            self.assertNotIn("accessRevision", s.data("/ops-api/status?compact=1"))
            endpoints = [
                f"/ops-pool-api/spruce/{path}?pool={s.a.number}" for path in ("keys", "keys/limits")
            ]
            for endpoint in endpoints:
                self.assertEqual(s.data(endpoint, MEMBER)["accessRevision"], revision)
            poll = url + "&since=" + first["snapshotId"]
            s.data(
                "/ops-api/admins",
                body={
                    "action": "Set",
                    "email": MEMBER,
                    "alias": "sample",
                    "fullname": "Sample",
                    "global": False,
                    "pools": [s.a.number, s.b.number],
                    "poolPolicies": {
                        s.a.number: dict(profile="daily", permissions=[]),
                        s.b.number: dict(profile="advanced", permissions=["limits"]),
                    },
                    "version": s.data("/ops-api/admins")["version"],
                },
            )
            changed = s.data(poll, MEMBER)
            self.assertTrue(changed["unchanged"])
            self.assertNotEqual(changed["accessRevision"], revision)
            self.assertEqual(
                changed["accessRevision"], s.data("/ops-access", MEMBER)["accessRevision"]
            )
            self.assertNotIn("permissions", changed)
            access = s.data("/ops-access", MEMBER)
            self.assertNotIn("limits", access["permissions"])
            self.assertNotIn("limits", access["poolPermissions"][s.a.id])
            self.assertIn("limits", access["poolPermissions"][s.b.id])
            self.assertEqual(s.state.role(MEMBER, "limits"), (False, {s.b.id}))
            self.assertEqual(
                s.data(endpoints[0], MEMBER)["accessRevision"], changed["accessRevision"]
            )
            self.assertEqual(s.request(endpoints[1], MEMBER).status_code, 403)
            s.grant([s.a.number])
            self.assertNotEqual(changed["accessRevision"], s.data(poll, MEMBER)["accessRevision"])

    def test_timing_is_optional_scoped_and_rechecked_after_wait(self):
        with (
            site() as s,
            patch("cpa_deck.service.timing.read", return_value={"available": False}) as query,
        ):
            s.grant([s.a.number, s.b.number])
            base = "/ops-pool-api/spruce/latency?pool="
            report = base + s.a.number + "&hours=24"
            s.data("/ops-pool-api/spruce/status", MEMBER)
            for url in (
                base + s.b.number + "&hours=24",
                report + "&hours=72",
                report + "&model=x",
                base + s.a.number + "&hours=1",
                "/ops-public-api/spruce/latency?hours=24&pool=" + s.a.number,
            ):
                self.assertGreaterEqual(s.request(url, MEMBER).status_code, 400)
            self.assertGreaterEqual(s.request(report, None).status_code, 400)
            query.assert_not_called()
            self.assertFalse(s.data(report, MEMBER)["latency"]["available"])
            self.assertEqual(query.call_args.args[1:], (24, s.a.id))
            self.assertEqual(
                s.data("/ops-api/latency?hours=72&pool=" + s.b.number)["pool"], s.b.number
            )

            def revoke(*args):
                s.grant([s.b.number])
                return dict(available=False, reason="private-data")

            query.side_effect = revoke
            response = s.request(report, MEMBER)
            self.assertEqual(response.status_code, 403)
            self.assertNotIn("latency", response.json())
            self.assertNotIn("private-data", response.text)

    def test_slow_status_releases_http_workers_and_survives_a_cancelled_reader(self):
        with site() as s:
            s.grant([s.a.number, s.b.number])
            service = Service(s.cfg)
            self.addCleanup(service.shutdown)
            with patch("cpa_deck.http.Service", return_value=service):
                app = application(s.cfg)
            slow = Future()
            fast = Future()
            fast.set_result({"id": s.b.number})

            async def exercise():
                loop = asyncio.get_running_loop()
                waiting = asyncio.Queue()
                limiter = current_default_thread_limiter()
                previous = limiter.total_tokens
                limiter.total_tokens = 2

                def job(pool, force):
                    if pool == s.b:
                        return fast
                    loop.call_soon_threadsafe(waiting.put_nowait, force)
                    return slow

                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="https://" + s.cfg.admin_host
                ) as client:

                    def read(pool, actor):
                        return client.get(
                            f"/ops-pool-api/{pool.id}/status?compact=2",
                            headers={"Cf-Access-Jwt-Assertion": s.issuer.assertion(actor)},
                        )

                    with patch.object(service, "_snapshot_job", job):
                        try:
                            tasks = []
                            # Six readers retain access, three disconnect and
                            # three lose this pool while the first job is queued.
                            for actor in [OWNER, MEMBER, OWNER] + [MEMBER] * 3 + [OWNER] * 6:
                                tasks.append(asyncio.create_task(read(s.a, actor)))
                                await asyncio.wait_for(waiting.get(), 3)
                            other = await asyncio.wait_for(read(s.b, MEMBER), 3)
                            self.assertEqual(other.json()["cliproxyStacks"], [{"id": s.b.number}])
                            for reader in tasks[:3]:
                                reader.cancel()
                            for reader in tasks[:3]:
                                with self.assertRaises(asyncio.CancelledError):
                                    await reader
                            s.grant([s.b.number])
                            self.assertFalse(slow.done())
                        finally:
                            limiter.total_tokens = previous
                            if not slow.done():
                                slow.set_result({"id": s.a.number})
                        results = await asyncio.wait_for(asyncio.gather(*tasks[3:]), 5)
                        for denied in results[:3]:
                            self.assertEqual(denied.status_code, 403)
                            self.assertNotIn("cliproxyStacks", denied.json())
                        for owner in results[3:]:
                            self.assertEqual(owner.status_code, 200)
                            self.assertEqual(owner.json()["cliproxyStacks"], [{"id": s.a.number}])

            asyncio.run(exercise())

    def test_standalone_poll_tokens_are_private_and_bound_to_the_exact_scope(self):
        with site() as s:
            s.grant([s.a.number, s.b.number])
            path = "/ops-pool-api/spruce/status?compact=2"
            data = s.data(path, MEMBER)
            tag = data["snapshotId"]
            self.assertEqual(data["role"], "pool-admin")
            self.assertNotIn("snapshotId", s.data("/ops-api/status?compact=1"))
            poll = path + "&since=" + tag
            unchanged = s.data(poll, MEMBER)
            self.assertTrue(unchanged["unchanged"])
            self.assertEqual(unchanged["scope"], data["scope"])
            self.assertIn("operations", unchanged)
            self.assertNotIn("cliproxyStacks", unchanged)
            for url, actor in (
                (poll, OWNER),
                (poll.replace("spruce", "ocean"), MEMBER),
                (poll.replace("/ops-pool-api/spruce", "/ops-api"), OWNER),
                (poll + "&refresh=1", MEMBER),
            ):
                self.assertIn("cliproxyStacks", s.data(url, actor))
            self.assertEqual(s.request(poll + "&since=" + tag, MEMBER).status_code, 400)
            s.grant([s.b.number])
            self.assertEqual(s.request(poll, MEMBER).status_code, 403)
            self.assertEqual(s.request(poll, None).status_code, 401)

    def test_slow_pool_read_rechecks_scope_before_returning(self):
        with site() as s, ThreadPoolExecutor(max_workers=1) as worker:
            for route, method, who in (
                ("status", "events", MEMBER),
                ("operations", "events", MEMBER),
                ("keys?pool=" + s.a.number, "directory", MEMBER),
                ("keys/limits?pool=" + s.a.number, "directory", MEMBER),
                ("keys?pool=" + s.a.number, "directory", OWNER),
            ):
                s.grant([s.a.number, s.b.number])
                if route == "status":
                    tag = s.data("/ops-pool-api/spruce/status?compact=2", who)["snapshotId"]
                    route += "?compact=2&since=" + tag
                collected, release = Event(), Event()
                original = getattr(Service, method)

                def slow(service, *args, **kwargs):
                    value = original(service, *args, **kwargs)
                    collected.set()
                    release.wait(5)
                    return value

                with (
                    self.subTest(route=route, owner=who == OWNER),
                    patch.object(Service, method, slow),
                ):
                    future = worker.submit(s.request, "/ops-pool-api/spruce/" + route, who)
                    try:
                        self.assertTrue(collected.wait(5))
                        if who == MEMBER:
                            s.grant([s.b.number])
                        else:
                            s.data(
                                "/ops-api/pools",
                                body=dict(
                                    action="disable",
                                    slug="spruce",
                                    phase="apply",
                                    version=s.data("/ops-api/admins")["version"],
                                ),
                            )
                    finally:
                        release.set()
                    reply = future.result()
                    self.assertEqual(reply.status_code, 403)
                    self.assertTrue({"keys", "events", "cliproxyStacks"}.isdisjoint(reply.json()))
                self.assertEqual(s.request("/ops-pool-api/ocean/operations", who).status_code, 200)

    def test_role_and_roster_each_use_one_snapshot(self):
        with site() as s:
            s.grant()
            with patch.object(s.state, "db", wraps=s.state.db) as opened:
                self.assertEqual(s.state.role(MEMBER), (False, {"spruce"}))
                self.assertEqual(opened.call_count, 1)
                self.assertEqual(s.state.role(OWNER), (True, {"spruce", "ocean"}))
                self.assertEqual(opened.call_count, 2)
                self.assertEqual(s.state.roster()["enabled"], {"spruce": True, "ocean": True})
                self.assertEqual(opened.call_count, 3)

    def test_only_language_survives_a_console_redirect(self):
        with site() as s:
            s.grant()
            for path, who, destination in [
                ("/?lang=en", OWNER, "/admin/?lang=en"),
                ("/", MEMBER, "/pools/spruce/"),
                ("/?lang=en&pool=ocean", MEMBER, "/pools/spruce/?lang=en"),
                ("/admin?lang=en", OWNER, "/admin/?lang=en"),
                ("/pools?lang=zh&pool=ocean", MEMBER, "/pools/?lang=zh"),
                ("/pools?lang=%2Focean", MEMBER, "/pools/"),
                ("/pools/spruce?lang=en", MEMBER, "/pools/spruce/?lang=en"),
                ("/pools?next=/admin/", MEMBER, "/pools/"),
            ]:
                reply = s.request(path, who, follow_redirects=False)
                self.assertEqual(reply.status_code, 303)
                self.assertEqual(reply.headers["location"], destination)
            self.assertEqual(s.request("/pools/ocean/?lang=en", MEMBER).status_code, 403)
            s.grant(pools=[s.a.number, s.b.number])
            check = s.request("/", MEMBER, follow_redirects=False)
            self.assertEqual(check.headers["location"], "/pools/")
            self.assertEqual(s.request("/ops/?lang=en", None).status_code, 401)

    def test_page_scope_is_live_and_separate_from_public_and_api_routes(self):
        with site() as s:
            s.grant()
            for base, actor, files in (
                ("/admin/", OWNER, ["admins.js", "admins.css", "app.js"]),
                ("/pools/", MEMBER, ["pool-select.js", "styles.css"]),
                ("/pools/spruce/", MEMBER, ["members.js", "app.js", "upstream.js"]),
                ("/pools/spruce/", OWNER, ["workspace.js"]),
            ):
                for file in ("", *files):
                    path = base + file
                    with self.subTest(path=path, actor=actor):
                        reply = s.request(path, actor)
                        self.assertEqual(reply.status_code, 200)
                        self.assertIn("no-store", reply.headers["cache-control"])
                        head = s.request(path, actor, method="HEAD")
                        self.assertEqual((head.status_code, head.content), (200, b""))
                        size = reply.headers["content-length"]
                        self.assertEqual(head.headers["content-length"], size)
                        self.assertEqual(s.request(path, headers={"Host": PUBLIC}).status_code, 404)
            for path in (
                "/ops",
                "/ops/?lang=en",
                "/ops/index.html",
                "/ops/admins.html",
                "/ops/pools",
                "/ops/pools/",
                "/ops/pools/spruce",
                "/ops/pools/spruce/",
                "/ops/pools/spruce/index.html?lang=zh",
                "/ops/pools/ocean/",
                "/ops/app.js",
                "/ops/pools/spruce/app.js",
                "/ops/pools/pool-select.js",
            ):
                for who in (OWNER, MEMBER):
                    reply = s.request(path, who, follow_redirects=False)
                    self.assertEqual(reply.status_code, 404, path)
                    self.assertNotIn("location", reply.headers)
            for path in ("/admin/", "/pools/ocean/"):
                denied = s.request(path, MEMBER)
                self.assertEqual(denied.status_code, 403)
                self.assertIn('href="/"', denied.text)
                self.assertNotIn("ocean", denied.text)
                self.assertNotIn("location", denied.headers)
            for path in (
                "/ops/admins.js",
                "/admin/admins.css",
                "/pools/ocean/styles.css",
                "/ops/pools/spruce/admins.js",
                "/pools/spruce/admins.js",
                "/pools/spruce/status",
                "/pools/spruce/index.html",
                "/pools/spruce/entry.html",
                "/admin/navigation.js",
            ):
                denied = s.request(path, MEMBER)
                self.assertIn(denied.status_code, (403, 404), path)
                self.assertIn("application/json", denied.headers["content-type"])
            self.assertEqual(s.request("/ops-api/status", method="HEAD").status_code, 405)
            s.grant(pools=[s.b.number])
            self.assertEqual(s.request("/pools/spruce/", MEMBER).status_code, 403)
            self.assertEqual(s.request("/pools/spruce/app.js", MEMBER).status_code, 403)
            self.assertEqual(s.request("/pools/ocean/", MEMBER).status_code, 200)
            self.assertEqual(s.cpa.trace, [])
            self.assertEqual(s.other.trace, [])

    def test_account_link_has_no_client_selected_destination(self):
        with site() as s:
            s.grant(permissions=[])
            for method in ("GET", "HEAD"):
                for site_name in ("none", "same-origin", "cross-site", "same-site"):
                    reply = s.request(
                        "/account/",
                        MEMBER,
                        method=method,
                        follow_redirects=False,
                        headers={"Sec-Fetch-Site": site_name},
                    )
                    if site_name in ("none", "same-origin"):
                        self.assertEqual(reply.status_code, 302)
                        self.assertEqual(reply.headers["location"], s.cfg.issuer + "/")
                    else:
                        self.assertEqual(reply.status_code, 403)
                        self.assertNotIn("location", reply.headers)
            for path, who in (("/account/?lang=en", OWNER), ("/account/", None)):
                reply = s.request(path, who, follow_redirects=False)
                self.assertIn(reply.status_code, (401, 405))
                self.assertNotIn("location", reply.headers)
            for path in ("/account/", "/ops-api/account-security"):
                reply = s.request(
                    path,
                    MEMBER,
                    headers={"Origin": "https://other.example.com"},
                    follow_redirects=False,
                )
                self.assertEqual(reply.status_code, 403)
                self.assertNotIn("location", reply.headers)

    def test_standalone_update_requires_owner_and_origin(self):
        from cpa_deck import updates

        route = "/ops-api/maintenance"
        payload = dict(phase="preview", component="deck", action="check")
        with (
            site() as s,
            patch.object(updates, "bound", return_value=True),
            patch.object(
                updates, "exchange", return_value=(200, dict(ok=True, item=dict(component="deck")))
            ) as call,
        ):
            s.grant()
            self.assertTrue(s.data("/ops-access")["capabilities"]["deckUpdates"])
            self.assertFalse(s.data("/ops-access", MEMBER)["capabilities"]["deckUpdates"])
            self.assertEqual(s.request(route, None).status_code, 401)
            self.assertEqual(s.request(route, MEMBER).status_code, 403)
            self.assertEqual(s.request(route, MEMBER, body=payload).status_code, 403)
            self.assertEqual(s.request(route + "?scope=all").status_code, 403)
            self.assertEqual(
                s.request(
                    route, body=payload, headers={"Origin": "https://other.example.com"}
                ).status_code,
                403,
            )
            call.assert_not_called()
            self.assertEqual(s.data(route)["items"][0]["component"], "deck")
            self.assertEqual(s.request(route, body=payload).status_code, 200)
            self.assertEqual(
                call.call_args.args[:3], ("standalone", updates.identity(OWNER), payload)
            )

    def test_multi_pool_visibility_and_instant_revocation(self):
        with site() as s:
            s.grant()
            access = s.data("/ops-access", MEMBER)
            self.assertEqual([p["slug"] for p in access["pools"]], ["spruce"])
            self.assertNotIn("Billing", access["pools"][0]["links"])
            self.assertEqual(s.data("/ops-access")["pools"][0]["links"]["Billing"], BILLING_LINK)
            self.assertNotIn("metrics.example.com", json.dumps(access))
            scoped = s.data("/ops-pool-api/spruce/status", MEMBER)
            self.assertEqual(scoped["role"], "pool-admin")
            self.assertNotIn(s.cpa.secret, json.dumps(scoped))
            for path in [
                "/ops-api/status",
                "/ops-api/pools",
                "/ops-api/admins",
                "/ops-api/operations",
                "/pools/ocean/",
                "/ops-pool-api/ocean/status",
                "/ops-pool-api/spruce/keys?pool=" + s.b.number,
            ]:
                self.assertEqual(s.request(path, MEMBER).status_code, 403, path)
            self.assertEqual(
                s.request(
                    "/ops-pool-api/spruce/keys/create", MEMBER, body=dict(pool=s.b.number)
                ).status_code,
                403,
            )
            self.assertEqual(s.request("/ops-api/admins", MEMBER, body={}).status_code, 403)
            self.assertFalse(s.other.trace)
            s.grant([s.a.number, s.b.number])
            self.assertEqual(len(s.data("/ops-access", MEMBER)["pools"]), 2)
            token = s.issuer.assertion(MEMBER)
            s.data(
                "/ops-api/admins",
                body=dict(
                    action="Remove", email=MEMBER, version=s.data("/ops-api/admins")["version"]
                ),
            )
            self.assertEqual(
                s.request(
                    "/ops-access", None, headers={"Cf-Access-Jwt-Assertion": token}
                ).status_code,
                403,
            )

    def test_batch_updates_only_existing_people_in_one_transaction(self):
        path = "/ops-api/admins"
        other = "another@example.com"
        with site() as s:
            s.grant([s.a.number, s.b.number])
            s.data(
                path,
                body={
                    "action": "Add",
                    "alias": "another",
                    "fullname": "Sample",
                    "email": other,
                    "global": False,
                    "pools": [s.a.number],
                    "version": s.data(path)["version"],
                    "permissions": [],
                },
            )
            form = s.data(path)
            self.assertTrue(form["batchPermissions"])
            initial = s.state.roster()
            body = dict(
                action="Batch",
                emails=[MEMBER, other],
                poolTargets={MEMBER: [s.a.number], other: [s.a.number]},
                profile="adjust",
                add=["issue"],
                remove=["revoke"],
                version=form["version"],
            )
            self.assertEqual(s.request(path, MEMBER, body).status_code, 403)
            for invalid in (
                dict(add=["providers"]),
                dict(add=["oauth"]),
                dict(remove=["oauth"]),
                dict(remove=["issue"]),
                dict(add=["issue", "issue"]),
                dict(add=[], remove=[]),
                dict(add=[None]),
                dict(emails=[]),
                dict(emails=[MEMBER, MEMBER]),
                dict(emails=[MEMBER, OWNER]),
                dict(emails=[MEMBER, "unknown@example.com"]),
                dict(emails=[MEMBER, None]),
                dict(pools=[s.a.number]),
                dict(poolTargets={MEMBER: [s.a.number]}),
                dict(poolTargets={MEMBER: [s.a.number], other: [s.b.number]}),
                dict(poolTargets={MEMBER: [], other: [s.a.number]}),
            ):
                self.assertEqual(s.request(path, body={**body, **invalid}).status_code, 400)
            self.assertEqual(s.state.roster(), initial)
            # A failure after the first change must roll back the entire batch.
            with patch.object(State, "event", side_effect=Problem("changed")):
                self.assertEqual(s.request(path, body=body).status_code, 409)
            self.assertEqual(s.state.roster(), initial)
            s.data(path, body=body)
            self.assertEqual(s.request(path, body=body).status_code, 409)
            after = s.state.roster()
            self.assertEqual(after["admins"], initial["admins"])
            self.assertEqual(after["names"], initial["names"])
            policies = after["poolPolicies"]
            self.assertEqual(policies[other][s.a.id]["actions"], ["issue"])
            self.assertNotIn("revoke", policies[MEMBER][s.a.id]["actions"])
            self.assertEqual(policies[MEMBER][s.b.id], initial["poolPolicies"][MEMBER][s.b.id])
            self.assertIn("revoke", policies[MEMBER][s.b.id]["actions"])
            s.data(
                path,
                body=dict(body, version=s.data(path)["version"], add=["revoke"], remove=["issue"]),
            )
            self.assertEqual(s.state.roster()["poolPolicies"][other][s.a.id]["actions"], ["revoke"])
            self.assertEqual(s.state.access(MEMBER)[1], {"spruce", "ocean"})
            self.assertEqual(s.state.access(other)[1], {"spruce"})
            current = s.data(path)["version"]
            s.data(path, body=dict(action="Remove", email=other, version=current))
            self.assertEqual(s.request(path, body=dict(body, version=current)).status_code, 409)
            self.assertEqual(
                s.request(path, body=dict(body, version=s.data(path)["version"])).status_code, 400
            )
            self.assertNotIn(other, s.state.roster()["admins"])
            self.assertNotIn("issue", s.state.access(MEMBER)[2])

    def test_pool_defaults_survive_old_exclusions_without_becoming_stored_grants(self):
        from tests.test_issuance import edit

        fixed = {"providerAdd", "oauth", "refresh"}
        with site() as s:

            def stored():
                return s.state.roster()["poolPolicies"][MEMBER][s.a.id]["actions"]

            s.grant(permissions=[])
            original = s.state.roster()
            self.assertEqual(set(s.data("/ops-access", MEMBER)["permissions"]), fixed)
            self.assertEqual(s.state.roster(), original)
            path = "/ops-api/admins"
            s.grant(permissions=["oauth", "revoke"])
            self.assertEqual(stored(), ["revoke"])
            edit(s, "legacy", "Set", permissions=["issue"])
            self.assertEqual(stored(), ["issue"])
            self.assertEqual(set(s.state.access(MEMBER)[2]), {"issue", *fixed})
            batch = dict(
                action="Batch",
                emails=[MEMBER],
                profile="adjust",
                poolTargets={MEMBER: [s.a.number]},
                add=["limits"],
                remove=[],
                version=s.data(path)["version"],
            )
            for key in fixed:
                self.assertEqual(s.request(path, body=dict(batch, remove=[key])).status_code, 400)
            s.data(path, body=batch)
            self.assertEqual(set(s.state.access(MEMBER)[2]), {"issue", "limits", *fixed})
            self.assertEqual(stored(), ["issue", "limits"])
            edit(s, "advanced", "Set", permissions=[])
            basic = {"models", "test", "testSaved", "members"}
            self.assertEqual(set(stored()), fixed | basic)
            self.assertEqual(set(s.state.access(MEMBER)[2]), fixed | basic)

    def test_advanced_upgrade_needs_an_explicit_choice(self):
        from cpa_deck import permissions

        extra = {"deleteMember", "limits", "template"}
        self.assertTrue(extra.isdisjoint(permissions.DAILY))
        self.assertTrue(extra <= set(permissions.PRESETS["advanced"]))
        self.assertEqual(len(permissions.PRESETS["advanced"]), 19)
        self.assertEqual(permissions.PRESETS["lead"], permissions.ACTIONS)
        with site() as s:
            path = "/ops-api/admins"
            initial = s.data(path)
            old = [k for k in permissions.PRESETS["advanced"] if k not in extra]
            cmd = dict(
                email=MEMBER,
                alias="elm",
                fullname="Elm",
                pools=[s.a.number],
                profile="advanced",
                permissions=old,
                **{"global": False},
            )
            s.data(path, body=dict(cmd, action="Add", version=initial["version"]))
            expected = {*old, *permissions.BASIC}
            self.assertEqual(set(s.state.access(MEMBER)[2]), expected)
            with patch.object(permissions, "POLICY_REVISION", "deck-policy-v4"):
                stale = s.data(path)["version"]
            preset = dict(
                action="Batch",
                emails=[MEMBER],
                poolTargets={MEMBER: [s.a.number]},
                profile="advanced",
                add=[],
                remove=[],
                version=stale,
            )
            self.assertEqual(s.request(path, body=preset).status_code, 409)
            self.assertEqual(set(s.state.access(MEMBER)[2]), expected)

            def submit(**body):
                s.data(path, body={**body, "version": s.data(path)["version"]})
                return set(s.state.access(MEMBER, s.a.id)[2])

            change = dict(cmd, action="Set", fullname="Renamed", pools=[s.a.number, s.b.number])
            with self.assertRaises(ValueError):
                permissions.edit_assignments(change, change["pools"], {}, permissions.STANDALONE)
            change.pop("profile")
            change.pop("permissions")
            change["poolPolicies"] = {
                s.a.number: dict(profile="advanced", permissions=old),
                s.b.number: dict(profile="daily", permissions=list(permissions.DAILY)),
            }
            self.assertEqual(submit(**change), expected)
            adjusted = dict(preset, profile="adjust", add=["fast"])
            self.assertEqual(submit(**adjusted), expected | {"fast"})
            self.assertEqual(submit(**preset), expected | extra)
            self.assertEqual(submit(**change), expected)
            self.assertEqual(s.state.access(MEMBER)[1], {"spruce", "ocean"})

            # The original 0.13 role already included limits. Reapplying adds just two.
            original = dict(
                change,
                poolPolicies={
                    **change["poolPolicies"],
                    s.a.number: dict(profile="advanced", permissions=[*old, "limits"]),
                },
            )
            kept = submit(**original)
            self.assertEqual(kept, expected | {"limits"})
            self.assertEqual(submit(**preset) - kept, {"deleteMember", "template"})
            self.assertEqual(submit(**original), kept)

    def test_presets_adjust_independently_and_downgrade_without_reviving_grants(self):
        from cpa_deck import permissions

        with site() as s:
            endpoint = "/ops-api/admins"

            def command(action, **fields):
                return dict(action=action, version=s.data(endpoint)["version"], **fields)

            def add(email, name, **extra):
                body = command(
                    "Add",
                    email=email,
                    alias=name,
                    fullname=name,
                    pools=[s.a.number],
                    **{"global": False},
                    **extra,
                )
                return s.data(endpoint, body=body)

            other = "new-admin@example.com"
            add(MEMBER, "Sample")
            add(other, "Second", profile="advanced")
            self.assertEqual(
                set(s.state.access(MEMBER)[2]), set(permissions.DAILY + permissions.BASIC)
            )
            self.assertEqual(
                s.state.access(other)[2],
                permissions.edit_policy({"profile": "advanced"})["actions"],
            )
            self.assertNotIn("limits", s.state.access(MEMBER)[2])
            self.assertIn("accountStatus", s.state.access(other)[2])
            self.assertNotIn("accountEnable", s.state.access(other)[2])
            self.assertNotIn("keyView", s.state.access(other)[2])
            # Pre-profile readers only see the name. Regranting on a previous
            # release removes that name and retires the new-format policy.
            with s.state.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM grants").fetchone()[0], 0)
            form = command(
                "Batch",
                emails=[MEMBER, other],
                poolTargets={MEMBER: [s.a.number], other: [s.a.number]},
                profile="adjust",
                add=["keyView"],
                remove=["issue"],
            )
            for invalid in (
                {"add": ["members"]},
                *({"remove": [k]} for k in permissions.POOL_DEFAULTS),
                {"remove": ["models"]},
                {"profile": "daily"},
                {"emails": [other, OWNER]},
                {"profile": None},
                {"profile": "legacy"},
            ):
                self.assertEqual(s.request(endpoint, body={**form, **invalid}).status_code, 400)
            self.assertEqual(s.request(endpoint, MEMBER, body=form).status_code, 403)
            s.data(endpoint, body=form)
            self.assertEqual(s.request(endpoint, body=form).status_code, 409)
            for email in (MEMBER, other):
                self.assertIn("keyView", s.state.access(email)[2])
                self.assertNotIn("issue", s.state.access(email)[2])
            self.assertIn("limits", s.state.access(other)[2])
            self.assertNotIn("limits", s.state.access(MEMBER)[2])
            s.data(
                endpoint,
                body=command(
                    "Batch",
                    emails=[other],
                    poolTargets={other: [s.a.number]},
                    profile="daily",
                    add=[],
                    remove=[],
                ),
            )
            self.assertEqual(s.state.access(other)[2], permissions.edit_policy({})["actions"])
            policy = command(
                "Set",
                email=other,
                profile="lead",
                permissions=[],
                pools=[s.a.number],
                **{"global": False},
            )
            s.data(endpoint, body=policy)
            self.assertEqual(s.state.access(other)[2], list(permissions.BASIC))
            old = {**policy, "version": s.data(endpoint)["version"]}
            del old["profile"]
            self.assertEqual(s.request(endpoint, body=old).status_code, 409)
            with s.state.db() as db:
                db.execute("DELETE FROM admin_names WHERE email=?", (other,))
                self.assertIsNone(
                    db.execute("SELECT 1 FROM pool_policies_v3 WHERE email=?", (other,)).fetchone()
                )
            self.assertEqual(s.request("/ops-access", other).status_code, 403)
            self.assertEqual(
                s.request(
                    endpoint, body={**policy, "version": s.data(endpoint)["version"]}
                ).status_code,
                409,
            )

    def test_personal_permissions_follow_assignments_and_never_create_legacy_grants(self):
        from cpa_deck import permissions

        with site(codex_login=True, banked_reset=True) as s:
            endpoint = "/ops-api/admins"
            roster = s.data(endpoint)
            self.assertEqual(roster["permissionOptions"], list(permissions.ACTIONS))
            fixed = ["providerAdd", "oauth", "refresh"]
            self.assertEqual(list(permissions.POOL_DEFAULTS), fixed)
            self.assertFalse(set(fixed).intersection(roster["permissionOptions"]))
            self.assertTrue(set(fixed) <= set(roster["basicPermissions"]))
            command = {
                "action": "Add",
                "email": MEMBER,
                "alias": "user",
                "fullname": "Sample",
                "global": False,
                "pools": [s.a.number],
                "permissions": [],
                "version": roster["version"],
            }
            for bad in ("*", ["unknown"], ["issue", "issue"], [None], {}, None, ["providers"]):
                self.assertEqual(
                    s.request(endpoint, body=dict(command, permissions=bad)).status_code, 400
                )
            s.data(endpoint, body=command)
            self.assertEqual(s.request(endpoint, body=command).status_code, 409)
            token = {"Cf-Access-Jwt-Assertion": s.issuer.assertion(MEMBER)}
            self.assertEqual(s.data("/ops-access", None, headers=token)["permissions"], fixed)
            # A new scope starts at daily. The first pool retains the empty grant.
            extend = dict(command, action="Set", version=s.data(endpoint)["version"])
            del extend["permissions"]
            s.data(
                endpoint,
                body=dict(extend, pools=[s.a.number, s.b.number]),
            )
            self.assertEqual(s.state.access(MEMBER), (False, {"spruce", "ocean"}, fixed))
            self.assertEqual(s.state.roster()["poolPolicies"][MEMBER][s.a.id]["actions"], [])
            self.assertEqual(s.state.role(MEMBER, "issue"), (False, {s.b.id}))
            self.assertEqual(
                set(s.state.access(MEMBER, s.b.id)[2]), set(permissions.BASIC + permissions.DAILY)
            )
            for pool in (s.a, s.b):
                for verb in ("keys/create", "keys/delete", "keys/limits", "members/update"):
                    if pool is s.b and verb in ("keys/create", "members/update"):
                        continue
                    response = s.request(
                        "/ops-pool-api/" + pool.id + "/" + verb,
                        None,
                        body={"pool": pool.number, "requestId": rid()},
                        headers=token,
                    )
                    self.assertEqual(response.status_code, 403, (verb, pool.id))
            for verb in ("quota/reset", "keys/rotate"):
                self.assertEqual(
                    s.request(
                        "/ops-pool-api/spruce/" + verb,
                        MEMBER,
                        body={"phase": "start", "pool": s.a.number},
                    ).status_code,
                    403,
                )
            self.assertFalse(s.cpa.trace or s.other.trace)
            self.assertTrue(s.data("/ops-pool-api/spruce/keys?pool=" + s.a.number, MEMBER)["keys"])
            command.update(
                action="Set",
                profile="legacy",
                permissions=["issue"],
                version=s.data(endpoint)["version"],
            )
            s.data(endpoint, body=command)
            self.assertEqual(
                s.data("/ops-access", None, headers=token)["permissions"], ["issue", *fixed]
            )
            self.assertEqual(s.request("/ops-pool-api/ocean/status", MEMBER).status_code, 403)
            from tests.test_issuance import LIMITS, change

            revision = change(s, LIMITS)
            issued = s.data(
                "/ops-pool-api/spruce/keys/create",
                MEMBER,
                body=dict(s.create("new"), templateVersion=revision),
            )
            self.assertTrue(issued["apiKey"])
            self.assertNotIn(issued["apiKey"], json.dumps(s.directory()))
            self.assertEqual(
                s.request(
                    "/ops-pool-api/spruce/keys/delete", MEMBER, body={"pool": s.a.number}
                ).status_code,
                403,
            )
            with s.state.db() as db:
                self.assertIsNone(
                    db.execute("SELECT 1 FROM grants WHERE email=?", (MEMBER,)).fetchone()
                )
                # v0.6.13 grant/revoke removes admin_names in the same transaction.
                db.execute("DELETE FROM admin_names WHERE email=?", (MEMBER,))
                self.assertIsNone(
                    db.execute("SELECT 1 FROM pool_policies_v3 WHERE email=?", (MEMBER,)).fetchone()
                )
            self.assertEqual(s.request("/ops-access", None, headers=token).status_code, 403)
            s.state.validate()

    def test_first_upgrade_replaces_exceptions_once_and_preserves_each_new_pool_grant(self):
        from cpa_deck import permissions

        with site() as s:
            previous = dict(profile="lead", actions=["fast", "keyView", *permissions.BASIC])
            with s.state.db() as db:
                db.execute(
                    "CREATE TABLE pool_policies_v2("
                    "email TEXT PRIMARY KEY, pools TEXT NOT NULL, permissions TEXT NOT NULL)"
                )
                db.execute(
                    "CREATE TRIGGER retire_pool_policy_v2 AFTER DELETE ON admin_names "
                    "BEGIN DELETE FROM pool_policies_v2 WHERE email=OLD.email; END"
                )
                db.execute("INSERT INTO admin_names VALUES(?,?,?)", (MEMBER, "M", "Sample"))
                db.execute(
                    "INSERT INTO pool_policies_v2 VALUES(?,?,?)",
                    (MEMBER, json.dumps([s.a.id, s.b.id]), json.dumps(previous)),
                )
            expected = set(permissions.BASIC + permissions.DAILY)
            self.assertEqual(set(s.state.access(MEMBER)[2]), expected)
            self.assertEqual(s.state.migrate_grants(), 1)
            self.assertEqual(s.state.migrate_grants(), 0)
            self.assertEqual(s.state.roster()["names"][MEMBER], ["M", "Sample"])
            path = "/ops-api/admins"
            body = dict(
                action="Set",
                email=MEMBER,
                pools=[s.a.number, s.b.number],
                poolPolicies={
                    s.a.number: dict(profile="advanced", permissions=["limits"]),
                    s.b.number: dict(profile="daily", permissions=["issue"]),
                },
                version=s.data(path)["version"],
                **{"global": False},
            )
            s.data(path, body=body)
            self.assertEqual(s.state.migrate_grants(), 0)
            self.assertEqual(s.state.role(MEMBER, "limits"), (False, {s.a.id}))
            self.assertEqual(s.state.role(MEMBER, "issue"), (False, {s.b.id}))
            self.assertEqual(set(s.state.access(MEMBER)[2]), set(permissions.BASIC))
            self.assertTrue(s.state.access(OWNER)[0])
            with s.state.db() as db:
                for table in ("grants", "pool_policies_v2"):
                    self.assertIsNone(db.execute(f"SELECT 1 FROM {table}").fetchone())

    def test_add_admin_cannot_replace_existing_grants(self):
        with site() as s:
            endpoint = "/ops-api/admins"
            body = {
                "action": "Add",
                "email": MEMBER,
                "alias": "Sample",
                "fullname": "Example User",
                "pools": [s.a.number],
                "global": False,
                "version": s.data(endpoint)["version"],
            }
            s.data(endpoint, body=body)
            saved = s.data(endpoint)
            body.update(pools=[s.b.number], email=MEMBER.upper())
            self.assertEqual(s.request(endpoint, body=body).status_code, 409)
            body["version"] = saved["version"]
            self.assertEqual(s.request(endpoint, body=body).status_code, 409)
            self.assertEqual(s.data(endpoint), saved)
            body["action"] = "Set"
            s.data(endpoint, body=body)
            self.assertEqual(s.state.role(MEMBER), (False, {s.b.id}))

    def test_roster_belongs_to_the_owner_at_read_and_on_return(self):
        with site() as s:
            initial = s.state.roster()
            changed = dict(initial, owner=MEMBER)

            def move_owner_after_read():
                # An offline role restoration can leave the former owner
                # authorized for one pool. Exercise the real final DB read.
                with s.state.db() as db:
                    db.execute("UPDATE owner SET email=?", (MEMBER,))
                    db.execute("INSERT INTO grants VALUES(?, ?)", (OWNER, s.a.id))
                return initial

            preview = dict(
                action="disable",
                slug="spruce",
                phase="preview",
                version=s.data("/ops-api/pools")["version"],
            )
            for path, body in (
                ("/ops-api/admins", None),
                ("/ops-api/pools", None),
                ("/ops-api/pools", preview),
            ):
                with self.subTest(path=path, preview=bool(body)):
                    with patch.object(State, "roster", return_value=changed):
                        reply = s.request(path, body=body)
                        self.assertEqual(reply.status_code, 403)
                        self.assertNotIn(MEMBER, reply.text)
                    with patch.object(State, "roster", side_effect=move_owner_after_read):
                        reply = s.request(path, body=body)
                    self.assertEqual(s.state.role(OWNER), (False, {s.a.id}))
                    with s.state.db() as db:
                        db.execute("DELETE FROM grants WHERE email=?", (OWNER,))
                        db.execute("UPDATE owner SET email=?", (OWNER,))
                    self.assertEqual(reply.status_code, 403)
                    self.assertTrue({"accounts", "pools", "pool"}.isdisjoint(reply.json()))
            s.data("/ops-api/pools", body={**preview, "phase": "apply"})
            self.assertEqual(len(s.data("/ops-api/pools")["pools"]), 2)
            self.assertEqual(len(s.data("/ops-access")["pools"]), 1)

    def test_owner_must_remain_unique_after_startup(self):
        with site() as s:
            s.grant()
            for actor in (OWNER, MEMBER):
                self.assertEqual(s.request("/ops-access", actor).status_code, 200)
            with s.state.db() as db:
                db.execute("INSERT INTO owner VALUES(?)", (MEMBER,))
            for actor in (OWNER, MEMBER):
                self.assertEqual(s.request("/ops-access", actor).status_code, 403)
            with self.assertRaises(Problem):
                s.state.roster()
            with s.state.db() as db:
                db.execute("DELETE FROM owner")
            self.assertEqual(s.request("/ops-access", MEMBER).status_code, 403)

    def test_owner_must_be_the_same_canonical_identity_on_every_read(self):
        from cpa_deck import config, update_agent, updates

        with site() as s, patch.object(config, "load", return_value=s.cfg):
            s.grant()
            self.assertEqual(update_agent.owner(None), updates.identity(OWNER))
            for address in (OWNER.upper(), " ", None, "not-an-email"):
                with s.state.db() as db:
                    db.execute("UPDATE owner SET email=?", (address,))
                with self.assertRaises(config.ConfigError):
                    s.state.validate()
                with self.assertRaises(config.ConfigError):
                    update_agent.owner(None)
                for actor in (OWNER, MEMBER):
                    self.assertEqual(s.request("/ops-access", actor).status_code, 403)
            with s.state.db() as db:
                db.execute("UPDATE owner SET email=?", (OWNER,))
            s.state.validate()
            self.assertEqual(s.state.role(MEMBER), (False, {"spruce"}))

    def test_admin_form_cannot_follow_another_pool_on_a_reused_port(self):
        with site() as s:
            endpoint = "/ops-api/admins"
            body = {
                "action": "Add",
                "email": MEMBER,
                "global": False,
                "alias": "sample",
                "fullname": "Sample",
                "pools": [s.a.number],
                "permissions": ["issue"],
                "version": s.data(endpoint)["version"],
            }
            # A restart may keep the same slugs and SQLite state while the
            # operator changes the display name or moves both CPA listeners.
            service = Service(s.cfg)
            self.addCleanup(service.shutdown)
            initial = service.administration(OWNER, "admins")["version"]
            self.assertNotEqual(initial, body["version"])
            body["version"] = initial
            for first, second in (
                (replace(s.a, name="Renamed"), s.b),
                (replace(s.a, port=s.b.port), replace(s.b, port=s.a.port)),
            ):
                config = replace(s.cfg, pools={first.id: first, second.id: second})
                with patch.object(service, "config", config):
                    with self.assertRaises(Problem) as error:
                        service.admin_write(OWNER, "admins", body)
                    self.assertEqual(error.exception.status, 409)
                    self.assertFalse(s.state.roster()["admins"])
            s.data(endpoint, body=dict(body, version=s.data(endpoint)["version"]))
            self.assertEqual(
                s.state.access(MEMBER),
                (False, {s.a.id}, ["issue", "providerAdd", "oauth", "refresh"]),
            )

    def test_admin_form_expires_when_pool_or_assignment_returns_to_original(self):
        with site() as s:
            endpoint = "/ops-api/admins"
            s.grant()
            original = s.data(endpoint)
            remove = dict(action="Remove", email=MEMBER, version=original["version"])
            for action in ("disable", "enable"):
                cmd = dict(
                    action=action, slug=s.a.id, phase="preview", version=s.data(endpoint)["version"]
                )
                preview = s.data("/ops-api/pools", body=cmd)
                self.assertEqual(preview["version"], cmd["version"])
                s.data("/ops-api/pools", body=dict(cmd, phase="apply"))
            self.assertEqual(s.request(endpoint, body=remove).status_code, 409)
            current = s.data(endpoint)
            self.assertEqual(original["accounts"], current["accounts"])
            self.assertEqual(original["pools"], current["pools"])
            remove["version"] = current["version"]
            s.data(endpoint, body=remove)
            s.grant()
            self.assertEqual(s.request(endpoint, body=remove).status_code, 409)
            self.assertEqual(s.state.role(MEMBER), (False, {s.a.id}))

    def test_admin_read_cannot_attach_a_new_generation_to_an_older_snapshot(self):
        with site() as s:
            s.grant()
            service = Service(s.cfg)
            self.addCleanup(service.shutdown)
            read = service.state.roster

            def paused_read():
                prior = read()
                with patch.object(service.state, "roster", read):
                    for action in ("disable", "enable"):
                        current = service.administration(OWNER, "pools")["version"]
                        service.write(
                            OWNER,
                            None,
                            "pools",
                            dict(phase="apply", action=action, slug=s.a.id, version=current),
                        )
                return prior

            with patch.object(service.state, "roster", paused_read):
                delayed = service.administration(OWNER, "admins")
            latest = service.administration(OWNER, "admins")
            self.assertEqual(delayed["pools"], latest["pools"])
            body = dict(action="Remove", email=MEMBER, version=delayed["version"])
            with self.assertRaises(Problem) as error:
                service.write(OWNER, None, "admins", body)
            self.assertEqual(error.exception.status, 409)
            self.assertEqual(s.state.role(MEMBER), (False, {s.a.id}))

    def test_owner_and_registry(self):
        with site() as s:
            s.grant()
            old = s.data("/ops-api/admins")["version"]
            self.assertEqual(
                s.request(
                    "/ops-api/admins", body=dict(action="Remove", email=OWNER, version=old)
                ).status_code,
                400,
            )
            cmd = dict(action="disable", slug="spruce", version=old, phase="preview")
            s.data("/ops-api/pools", body=cmd)
            self.assertTrue(s.state.enabled(s.a))
            cmd.update(phase="apply")
            s.data("/ops-api/pools", body=cmd)
            self.assertFalse(s.state.enabled(s.a))
            self.assertEqual(s.request("/ops-access", MEMBER).status_code, 403)
            self.assertEqual(s.request("/ops-api/pools", body=cmd).status_code, 409)
            cmd.update(slug="ocean", version=s.data("/ops-api/admins")["version"])
            self.assertNotEqual(s.request("/ops-api/pools", body=cmd).status_code, 200)
            cmd.update(slug="spruce", action="enable")
            s.data("/ops-api/pools", body=cmd)
            self.assertEqual(s.request("/ops-access", MEMBER).status_code, 200)

    def test_demo_cannot_use_live_state(self):
        with (
            patch("cpa_deck.native.exchange", side_effect=AssertionError),
            patch("cpa_deck.auth.fetch", side_effect=AssertionError),
            patch("cpa_deck.reset_notice._read", side_effect=AssertionError) as notice,
        ):
            with (
                local_server(demo(8741)) as address,
                httpx.Client(base_url=address, trust_env=False) as client,
            ):
                h = {"Host": "127.0.0.1:8741"}
                self.assertEqual(client.get("/ops-access", headers=h).status_code, 200)
                for route in ("admins", "pools"):
                    self.assertEqual(client.get("/ops-api/" + route, headers=h).status_code, 200)
                    for slug in ("demo", "unknown"):
                        denied = client.get(f"/ops-pool-api/{slug}/{route}", headers=h)
                        self.assertEqual(denied.status_code, 404)
                        self.assertTrue({"accounts", "pools"}.isdisjoint(denied.json()))
                response = client.get("/ops-pool-api/demo/status", headers=h)
                self.assertEqual(response.status_code, 200)
                view = response.json()
                self.assertEqual(view["role"], "pool-admin")
                self.assertEqual([s["publicSlug"] for s in view["cliproxyStacks"]], ["demo"])
                self.assertEqual(
                    client.get("/ops-pool-api/demo/keys?pool=8002", headers=h).status_code, 404
                )
                accounts = view["cliproxyStacks"][0]["quotaSummary"]["accounts"]
                self.assertEqual(sum(a["capacityStatus"] == "limited" for a in accounts), 1)
                response = client.get("/ops-public-api/demo/status", headers=h)
                self.assertEqual(response.status_code, 200)
                public = response.json()
                self.assertTrue(public["demo"])
                self.assertNotIn("capacityStatus", json.dumps(public))
                self.assertNotIn(accounts[0]["label"], json.dumps(public))
                global_view = client.get("/ops-api/status?compact=2&noticePool=8001", headers=h)
                self.assertEqual(global_view.status_code, 200)
                self.assertEqual(global_view.json()["role"], "full-admin")
                for result in (view, public, global_view.json()):
                    self.assertTrue({"tibosay", "codexReset"}.isdisjoint(result))
                notice.assert_not_called()
                self.assertEqual(client.post("/ops-api/keys/create", headers=h).status_code, 405)
                with (
                    patch("cpa_deck.updates.exchange", side_effect=AssertionError),
                    patch("cpa_deck.release_feed.latest", side_effect=AssertionError),
                ):
                    preview = client.get("/ops-api/maintenance", headers=h).json()
                    self.assertTrue(preview["demo"])
                    self.assertEqual(
                        [row["component"] for row in preview["items"]],
                        ["deck", "cpa", "keeper", "billing", "prices"],
                    )
                    prices = preview["items"][-1]
                    self.assertEqual(prices["at"], preview["schedule"]["times"]["prices"])
                    self.assertEqual([r["scope"] for r in prices["pools"]], preview["pools"])
                    self.assertTrue(
                        all(r["covered"] + r["pending"] == r["available"] for r in prices["pools"])
                    )
                    self.assertEqual(
                        client.post(
                            "/ops-api/maintenance",
                            headers=h,
                            json=dict(action="refresh", component="prices"),
                        ).status_code,
                        405,
                    )
                    self.assertEqual(
                        client.post("/ops-api/maintenance", headers=h).status_code, 405
                    )
                self.assertEqual(
                    client.get("/ops-access", headers={"Host": "deck.example.com"}).status_code, 421
                )


class JournalTests(unittest.TestCase):
    def test_recent_receipts_use_one_snapshot_and_keep_the_last_30_insertions_per_pool(self):
        with site() as s:
            service = Service(s.cfg)
            self.addCleanup(service.shutdown)
            # One pool is quiet for more than a thousand operations. A clock
            # correction must not hide its newest interrupted request.
            sequence = [s.b] * 34 + [s.a] * 1100 + [s.b, s.a]
            with s.state.db() as db:
                db.executemany(
                    "INSERT INTO journal VALUES(?,?,?,?,?,?,?)",
                    (
                        (
                            f"receipt-{i}",
                            1000 if i < len(sequence) - 2 else 500,
                            MEMBER if i % 2 == 0 else OWNER,
                            pool.id,
                            "budget",
                            "Example",
                            "pending" if i >= len(sequence) - 2 else "ok",
                        )
                        for i, pool in enumerate(sequence)
                    ),
                )
            with patch.object(service.state, "db", wraps=service.state.db) as connect:
                events = service.events([s.a, s.b], True, OWNER)["events"]
            self.assertEqual(connect.call_count, 1)
            for pool in (s.a, s.b):
                last = [i for i, item in enumerate(sequence) if item == pool][-30:]
                expected = [f"receipt-{i}" for i in reversed(last)]
                rows = s.state.recent(pool.id, True)
                self.assertEqual([r["request"] for r in rows], expected)
                group = [e for e in events if e["pool"] == pool.number]
                self.assertEqual(
                    [e["detail"].split()[-1] for e in group], expected[1:] + expected[:1]
                )
            private = service.events([s.b], False, MEMBER)["events"]
            self.assertEqual(len(private), 30)
            self.assertTrue(all(row["pool"] == s.b.number for row in private))
            self.assertNotIn(OWNER, str(private))
            self.assertNotIn("receipt-33", str(private))
            self.assertIn("receipt-1134", str(private))

            read = service.state.recent_by_pool
            s.grant([s.b.number])
            self.assertEqual(service.read(MEMBER, s.b.id, "operations", {})["events"], private)

            def restrict_after_snapshot(*args):
                result = read(*args)
                s.grant([s.b.number], permissions=["concurrency"])
                return result

            with patch.object(service.state, "recent_by_pool", restrict_after_snapshot):
                self.assertEqual(service.read(MEMBER, s.b.id, "operations", {})["events"], [])

            def revoke_after_snapshot(*args):
                result = read(*args)
                s.grant([s.a.number])
                return result

            with patch.object(service.state, "recent_by_pool", revoke_after_snapshot):
                with self.assertRaises(Problem) as error:
                    service.read(MEMBER, s.b.id, "operations", {})
            self.assertEqual(error.exception.status, 403)

    def test_member_retry_and_backup(self):
        with site() as s:
            s.data(
                "/ops-api/members/link", body=dict(s.create(), keyId=s.directory()["keys"][0]["id"])
            )
            m = s.directory()["members"][0]
            update = dict(
                memberId=m["memberId"],
                expectedVersion=m["version"],
                expectedProfile=edit_snapshot(m),
                alias="demo",
                fullname="Demo",
                requestId=rid(),
                pool=s.a.number,
            )
            with ThreadPoolExecutor(max_workers=2) as ex:
                statuses = list(
                    ex.map(
                        lambda _: s.request("/ops-api/members/update", body=update).status_code,
                        range(2),
                    )
                )
            self.assertEqual(statuses, [200, 200])
            self.assertEqual(s.directory()["members"][0]["version"], 2)
            update["alias"] = "changed"
            self.assertEqual(s.request("/ops-api/members/update", body=update).status_code, 409)
            s.grant()
            path = s.cfg.state.parent / "backup"
            s.state.backup(path)
            with self.assertRaises(ValueError):
                s.state.backup(path)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT revision FROM profiles").fetchone()[0], 2)
                self.assertEqual(
                    db.execute("SELECT email FROM pool_policies_v3").fetchone()[0], MEMBER
                )
            db.close()
            self.assertNotIn(s.cpa.keys[0].encode(), path.read_bytes())
            self.assertNotIn(s.cpa.secret.encode(), path.read_bytes())

    def test_no_implicit_state_creation_or_stamp_downgrade(self):
        with site() as s:
            with self.assertRaises(ValueError):
                s.state.initialize("another@example.com")
            with s.state.db() as db:
                db.execute("PRAGMA user_version=999")
            with self.assertRaises(ValueError):
                State(s.cfg).validate()
            with s.state.db() as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 999)
