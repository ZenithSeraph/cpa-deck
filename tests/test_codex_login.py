"""Synthetic CPA authorization. These tests never open the identity provider."""

import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from cpa_deck.managed import codex_login

REDIRECT = "http://localhost:1455/auth/callback"
STATE = "sampleState16xyz"
POOL = {"id": "8400", "slug": "spruce"}
CALLBACK = REDIRECT + "?state=" + STATE + "&code=example&scope=offline_access"


def offer(**extra):
    fields = dict(
        response_type="code",
        state=STATE,
        redirect_uri=REDIRECT,
        code_challenge="example",
        code_challenge_method="S256",
    )
    return {
        "status": "ok",
        "state": STATE,
        "url": "https://auth.openai.com/oauth/authorize?" + urlencode(fields | extra),
    }


class StandaloneLoginTests(unittest.TestCase):
    def test_explicit_cpa_only_grant_with_role_and_origin_recheck(self):
        from cpa_deck.native import Native
        from tests.support import site, OWNER, MEMBER

        route = "/ops-pool-api/spruce/codex/connect"
        with site() as s:
            self.assertEqual(
                s.request(route, OWNER, body=dict(pool=s.a.number, phase="start")).status_code, 404
            )
        original = Native.call
        sent = []

        def send(client, path, method="GET", body=None, etag=None):
            if not path.startswith("/v8/management/oauth/"):
                return original(client, path, method, body, etag)
            sent.append((client.pool.id, method, path.split("?")[0].split("/")[-1]))
            result = offer() if "/auth-url" in path else dict(status="ok", saved=True, adopted=True)
            return result, {}

        with (
            site(codex_login=True, keys_write=False, billing=False, billing_write=False) as s,
            patch.object(Native, "call", send),
        ):
            s.grant()
            pool = s.data("/ops-access", MEMBER)["pools"][0]
            self.assertTrue(pool["codexLogin"])
            self.assertFalse(pool["writable"] or pool["billing"] or pool["keeper"])
            start = dict(phase="start", pool=s.a.number)
            for path in (
                "/ops-api/codex/connect",
                route + "?pool=ocean",
                route.replace("spruce", "ocean"),
            ):
                self.assertGreaterEqual(s.request(path, MEMBER, body=start).status_code, 400)
            self.assertEqual(
                s.request(
                    route, MEMBER, body=start, headers={"Origin": "https://other.example.com"}
                ).status_code,
                403,
            )
            self.assertEqual(s.request(route, MEMBER).status_code, 405)
            self.assertFalse(sent)
            handle = s.data(route, MEMBER, body=start)["loginSession"]
            callback = dict(phase="callback", pool=s.a.number, session=handle, redirect=CALLBACK)
            self.assertEqual(s.request(route, OWNER, body=callback).status_code, 409)
            s.grant([s.b.number])
            self.assertEqual(s.request(route, MEMBER, body=callback).status_code, 403)
            self.assertEqual(len(sent), 1)
            s.grant()
            self.assertEqual(s.data(route, MEMBER, body=callback)["loginStatus"], "pending")
            status = s.data(
                route, MEMBER, body=dict(phase="status", pool=s.a.number, session=handle)
            )
            self.assertEqual(status["loginStatus"], "connected")
            self.assertEqual(
                sent,
                [
                    ("spruce", "GET", "auth-url"),
                    ("spruce", "POST", "callback"),
                    ("spruce", "GET", "status"),
                ],
            )


class LoginTests(unittest.TestCase):
    def setUp(self):
        self.logins = codex_login.Logins()
        self.calls = Mock(return_value=offer())
        self.grant = Mock(return_value=True)
        self.session = None

    def run_step(self, action, *, pool=POOL, actor="owner", **extra):
        data = dict(pool=pool["id"], phase=action)
        if action != "start":
            data.update(session=self.session)
        result = self.logins.perform(pool, actor, data | extra, self.grant, self.calls)
        if action == "start":
            self.session = result["loginSession"]
        return result["loginStatus"]

    def test_provider_endpoint_and_response_are_not_configurable_by_client(self):
        for extra in (
            dict(provider="other"),
            dict(redirect=REDIRECT),
            dict(session="not-a-session"),
        ):
            with self.assertRaises(codex_login.Refused):
                self.run_step("start", **extra)
        self.calls.assert_not_called()
        good = offer()
        for bad in (
            None,
            {},
            offer(state="anotherState"),
            offer(response_type="token"),
            offer(redirect_uri="https://auth.example.com/"),
            good | dict(url=good["url"].replace("openai.com", "openai.com.example.com")),
            good | dict(url=good["url"] + "&state=" + STATE),
            good | dict(url=good["url"] + "#ignored"),
        ):
            self.calls.return_value = bad
            with self.assertRaises(codex_login.Refused):
                self.run_step("start")
        self.assertFalse(self.logins.sessions)

    def test_authorization_is_bound_to_current_actor_pool_and_handle(self):
        self.assertEqual(self.run_step("start"), "ready")
        self.calls.assert_called_once_with(
            "/v8/management/oauth/auth-url?provider=codex&is_webui=false", "GET", None
        )
        for change in [
            dict(actor="other"),
            dict(pool=POOL | dict(slug="ocean")),
            dict(pool=POOL | dict(id="8402")),
            dict(session="a" * 32),
        ]:
            with self.assertRaisesRegex(codex_login.Refused, "expired"):
                self.run_step("callback", redirect=CALLBACK, **change)
        with self.assertRaisesRegex(codex_login.Refused, "busy"):
            self.run_step("start")
        self.grant.return_value = False
        with self.assertRaisesRegex(codex_login.Refused, "forbidden"):
            self.run_step("callback", redirect=CALLBACK)
        self.assertEqual(self.calls.call_count, 1)

    def test_only_original_loopback_and_one_current_code_accepted(self):
        self.run_step("start")
        for value in (
            None,
            "opaque",
            CALLBACK + "#data",
            CALLBACK + "&code=example2",
            CALLBACK + "&error=cancelled",
            CALLBACK.replace("localhost", "example.com"),
            CALLBACK.replace(STATE, "other"),
            CALLBACK.replace("example", "%0A"),
        ):
            with self.assertRaisesRegex(codex_login.Refused, "invalid"):
                self.run_step("callback", redirect=value)
        self.assertEqual(self.calls.call_count, 1)
        self.assertEqual(self.run_step("callback", redirect=CALLBACK), "pending")
        self.calls.assert_called_with(
            "/v8/management/oauth/callback",
            "POST",
            dict(state=STATE, code="example", provider="codex"),
        )
        with self.assertRaisesRegex(codex_login.Refused, "pending"):
            self.run_step("cancel")
        self.calls.return_value = {"status": "wait"}
        self.assertEqual(self.run_step("status"), "pending")
        self.calls.return_value = {
            "status": "ok",
            "saved": True,
            "adopted": True,
            "extra": "unused",
        }
        self.assertEqual(self.run_step("status"), "connected")
        self.calls.assert_called_with("/v8/management/oauth/status?state=" + STATE, "GET", None)
        self.assertFalse(self.logins.sessions)
        with self.assertRaisesRegex(codex_login.Refused, "expired"):
            self.run_step("callback", redirect=CALLBACK)

    def test_uncertain_callback_is_never_replayed(self):
        self.run_step("start")
        self.calls.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.run_step("callback", redirect=CALLBACK)
        with self.assertRaisesRegex(codex_login.Refused, "pending"):
            self.run_step("callback", redirect=CALLBACK)
        self.assertEqual(self.calls.call_count, 2)
        self.calls.side_effect = None
        self.calls.return_value = {"status": "ok", "saved": True, "adopted": False}
        self.assertEqual(self.run_step("status"), "review")

    def test_cancel_expiry_and_recheck(self):
        with patch.object(codex_login.time, "monotonic", side_effect=[1, 301]):
            self.run_step("start")
            with self.assertRaisesRegex(codex_login.Refused, "expired"):
                self.run_step("cancel")
        self.run_step("start")
        self.calls.return_value = {"status": "ok", "cancelled": True}
        self.assertEqual(self.run_step("cancel"), "cancelled")
        self.calls.assert_called_with("/v8/management/oauth/session?state=" + STATE, "DELETE", None)
        self.grant.side_effect = [True, True, False]
        with self.assertRaisesRegex(codex_login.Refused, "forbidden"):
            self.run_step("start")
        self.assertFalse(self.logins.sessions)
