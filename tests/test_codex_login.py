"""Synthetic CPA authorization. These tests never open the identity provider."""

import unittest
from threading import Event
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
        from cpa_deck.http import UI
        from cpa_deck.native import Native
        from tests.support import site, OWNER, MEMBER

        route = "/ops-pool-api/spruce/codex/connect"
        with site() as s:
            self.assertEqual(
                s.request(route, OWNER, body=dict(pool=s.a.number, phase="start")).status_code, 404
            )
        original = Native.call
        retired = Event()
        sent = []

        def send(client, path, method="GET", body=None, etag=None):
            if not path.startswith("/v8/management/oauth/"):
                return original(client, path, method, body, etag)
            sent.append((client.pool.id, method, path.split("?")[0].split("/")[-1]))
            if method == "DELETE":
                retired.set()
                return dict(status="ok", cancelled=True), {}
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
            self.assertTrue(retired.wait(3))
            self.assertEqual(sent[-1], ("spruce", "DELETE", "session"))
            s.grant()
            self.assertEqual(s.request(route, MEMBER, body=callback).status_code, 409)
            self.assertEqual(len(sent), 2)
            fresh = s.data(route, MEMBER, body=start)["loginSession"]
            self.assertNotEqual(fresh, handle)
            handle = fresh
            callback.update(session=handle)
            wrong = callback | dict(redirect=CALLBACK.replace(STATE, "other"))
            response = s.request(route, MEMBER, body=wrong)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(
                response.json(),
                dict(ok=False, loginStatus="invalid", callbackIssue="mismatch", uiRevision=UI),
            )
            self.assertEqual(len(sent), 3)
            corrected = callback | dict(redirect=CALLBACK.replace("offline_access", "openid email"))
            self.assertEqual(s.data(route, MEMBER, body=corrected)["loginStatus"], "pending")
            status = s.data(
                route, MEMBER, body=dict(phase="status", pool=s.a.number, session=handle)
            )
            self.assertEqual(status["loginStatus"], "connected")
            self.assertEqual(
                sent,
                [
                    ("spruce", "GET", "auth-url"),
                    ("spruce", "DELETE", "session"),
                    ("spruce", "GET", "auth-url"),
                    ("spruce", "POST", "callback"),
                    ("spruce", "GET", "status"),
                ],
            )

    def test_standalone_explicit_upstream_allows_only_the_ten_fixed_flows(self):
        from urllib.parse import parse_qs, urlsplit

        from cpa_deck.native import Native
        from tests.support import site, MEMBER

        route = "/ops-pool-api/spruce/codex/connect"
        original = Native.call
        sent = []

        def send(client, path, method="GET", body=None, etag=None):
            if not path.startswith("/v8/management/oauth/"):
                return original(client, path, method, body, etag)
            sent.append(method)
            if method == "GET":
                provider = parse_qs(urlsplit(path).query)["provider"][0]
                return login_offer(provider, port=client.pool.port), {}
            self.assertEqual(method, "DELETE")
            return dict(status="ok", cancelled=True), {}

        with site(codex_login=True, upstream=True) as s, patch.object(Native, "call", send):
            s.grant(permissions=["oauth"])
            ids = s.data("/ops-access", MEMBER)["capabilities"]["loginProviders"]
            self.assertEqual(ids, list(codex_login.PROVIDERS))
            start = dict(phase="start", pool=s.a.number)
            self.assertEqual(
                s.request(route, MEMBER, body=dict(start, provider="other")).status_code, 400
            )
            for provider in ids:
                with self.subTest(provider=provider):
                    ready = s.data(route, MEMBER, body=dict(start, provider=provider))
                    self.assertEqual(ready["loginProvider"], provider)
                    self.assertEqual(ready["loginStatus"], "ready")
                    done = s.data(
                        route,
                        MEMBER,
                        body=dict(pool=s.a.number, phase="cancel", session=ready["loginSession"]),
                    )
                    self.assertEqual(done["loginStatus"], "cancelled")
            self.assertEqual(sent, ["GET", "DELETE"] * 10)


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

    def test_address_bar_forms_keep_the_original_code_and_never_forward_metadata(self):
        for host in ("localhost", "127.0.0.1"):
            redirect = REDIRECT.replace("localhost", host)
            for prefix, scope, separator, suffix in (
                (redirect, "openid+email", "&", ""),
                (redirect, "openid%20email", "&", "#"),
                (redirect, "openid profile email offline_access", "&", ""),
                (redirect.removeprefix("http://"), "openid email", "&", "&"),
                (redirect.replace(host, host.upper()), "openid", "&amp;", ""),
            ):
                with self.subTest(host=host, scope=scope):
                    self.calls.reset_mock()
                    self.calls.return_value = offer(redirect_uri=redirect)
                    self.run_step("start")
                    query = separator.join(
                        ["code=example%2B%2F%3D%252B", "scope=" + scope, "state=" + STATE]
                    )
                    url = "\r\n " + prefix + "?" + query + suffix + "\t"
                    self.assertEqual(self.run_step("callback", redirect=url), "pending")
                    self.calls.assert_called_with(
                        "/v8/management/oauth/callback",
                        "POST",
                        dict(provider="codex", state=STATE, code="example+/=%2B"),
                    )
                    with self.assertRaisesRegex(codex_login.Refused, "pending"):
                        self.run_step("callback", redirect=url)
                    self.assertEqual(self.calls.call_count, 2)
                    self.calls.return_value = dict(status="ok", saved=True, adopted=True)
                    self.assertEqual(self.run_step("status"), "connected")

    def test_invalid_paste_has_only_safe_labels_and_can_be_corrected(self):
        self.run_step("start")
        for url, issue in (
            (offer()["url"], "destination"),
            (CALLBACK.replace("localhost", "127.0.0.1"), "destination"),
            (CALLBACK.replace("http:", "https:"), "destination"),
            (CALLBACK.replace("1455", "1555"), "destination"),
            (CALLBACK.replace("callback", "Callback"), "destination"),
            (CALLBACK.replace("callback", "callback/"), "destination"),
            (CALLBACK.replace(STATE, "other"), "mismatch"),
            (REDIRECT + "?code=sample", "incomplete"),
            (REDIRECT + "?state=" + STATE + "&code=", "incomplete"),
            (CALLBACK + "&amp;%73tate=" + STATE, "duplicate"),
            (CALLBACK + "&%63ode=other", "duplicate"),
            (CALLBACK + "&error=cancelled", "denied"),
            (CALLBACK + "&error_description=private text", "denied"),
            (REDIRECT + "?error=access_denied&state=" + STATE, "denied"),
        ):
            with self.subTest(issue=issue), self.assertRaises(codex_login.Refused) as err:
                self.run_step("callback", redirect=url)
            self.assertEqual(
                err.exception.response(),
                (dict(ok=False, loginStatus="invalid", callbackIssue=issue), 400),
            )
        self.assertEqual(self.calls.call_count, 1)
        self.assertEqual(self.run_step("callback", redirect=CALLBACK), "pending")
        self.assertEqual(self.calls.call_count, 2)

    def test_corrupted_or_ambiguous_paste_never_consumes_the_login(self):
        self.run_step("start")
        for value in (
            CALLBACK + "#other",
            CALLBACK + "##",
            CALLBACK.replace("localhost", "localhost.example.com"),
            CALLBACK.replace("http://", "//"),
            CALLBACK.replace("/auth/", "/other/../auth/"),
            CALLBACK.replace("example", "ex ample"),
            CALLBACK.replace(STATE, STATE + "%00"),
            CALLBACK.replace("example", "ex\nample"),
            CALLBACK.replace("example", "%ZZ"),
            CALLBACK.replace("example", "%FF"),
            CALLBACK.replace("example", "x" * 4097),
            CALLBACK + "&extra=" + "a" * 8192,
            CALLBACK + "".join(f"&a{i}=test" for i in range(30)),
            CALLBACK.split("?", 1)[1],
            "example",
        ):
            with self.assertRaisesRegex(codex_login.Refused, "invalid"):
                self.run_step("callback", redirect=value)
        self.assertEqual(self.calls.call_count, 1)
        self.calls.return_value = dict(status="ok", cancelled=True)
        self.assertEqual(self.run_step("cancel"), "cancelled")

    def test_paste_normalization_does_not_apply_to_the_authorization_link(self):
        valid = offer()
        for url in (
            valid["url"] + "#",
            valid["url"] + "&scope=openid email",
            valid["url"].removeprefix("https://"),
            valid["url"].replace("&", "&amp;"),
            offer(redirect_uri=REDIRECT.removeprefix("http://"))["url"],
        ):
            self.calls.return_value = valid | {"url": url}
            with self.assertRaises(codex_login.Refused):
                self.run_step("start")
        self.assertFalse(self.logins.sessions)

    def test_permission_loss_before_dispatch_keeps_the_original_session(self):
        self.run_step("start")
        session = next(iter(self.logins.sessions.values()))
        deadline = session.expires
        self.grant.side_effect = [True, False]
        with self.assertRaisesRegex(codex_login.Refused, "forbidden"):
            self.run_step("callback", redirect=CALLBACK)
        self.assertFalse(session.submitted)
        self.assertEqual(session.expires, deadline)
        self.assertEqual(self.calls.call_count, 1)
        self.grant.side_effect = None
        self.assertEqual(self.run_step("callback", redirect=CALLBACK), "pending")
        self.assertEqual(self.calls.call_count, 2)

    def test_session_expiring_during_permission_check_is_not_sent(self):
        with patch.object(codex_login.time, "monotonic", side_effect=[1, 300, 301, 302]):
            self.run_step("start")
            with self.assertRaisesRegex(codex_login.Refused, "expired"):
                self.run_step("callback", redirect=CALLBACK)
            self.assertEqual(self.calls.call_count, 1)
            self.assertEqual(self.run_step("start"), "ready")

    def test_permission_loss_after_dispatch_keeps_the_replay_guard(self):
        self.run_step("start")
        self.grant.side_effect = [True, True, False]
        with self.assertRaisesRegex(codex_login.Refused, "forbidden"):
            self.run_step("callback", redirect=CALLBACK)
        self.grant.side_effect = None
        with self.assertRaisesRegex(codex_login.Refused, "pending"):
            self.run_step("callback", redirect=CALLBACK)
        self.assertEqual(self.calls.call_count, 2)
        self.calls.return_value = dict(status="ok", saved=True, adopted=True)
        self.assertEqual(self.run_step("status"), "connected")

    def test_missing_callback_can_be_cancelled_without_a_native_status_request(self):
        self.run_step("start")
        self.calls.reset_mock()
        with self.assertRaisesRegex(codex_login.Refused, "expired"):
            self.run_step("status", actor="other")
        for _ in range(2):
            self.assertEqual(self.run_step("status"), "awaiting_callback")
        self.calls.assert_not_called()
        self.calls.return_value = dict(status="ok", cancelled=True)
        self.assertEqual(self.run_step("cancel"), "cancelled")
        self.calls.assert_called_once_with(
            "/v8/management/oauth/session?state=" + STATE, "DELETE", None
        )
        old = self.session
        self.calls.return_value = offer()
        self.assertEqual(self.run_step("start"), "ready")
        with self.assertRaisesRegex(codex_login.Refused, "expired"):
            self.run_step("callback", session=old, redirect=CALLBACK)
        self.assertEqual(self.run_step("status"), "awaiting_callback")
        self.assertEqual(self.calls.call_count, 2)

    def test_callback_arriving_before_cancel_can_only_be_checked(self):
        self.run_step("start")
        self.assertEqual(self.run_step("status"), "awaiting_callback")
        self.assertEqual(self.run_step("callback", redirect=CALLBACK), "pending")
        with self.assertRaisesRegex(codex_login.Refused, "pending"):
            self.run_step("cancel")
        self.calls.return_value = dict(status="ok", saved=True, adopted=True)
        self.assertEqual(self.run_step("status"), "connected")
        self.assertEqual(
            [call.args[1] for call in self.calls.call_args_list], ["GET", "POST", "GET"]
        )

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


BROWSER_PAGES = {
    "codex": ("auth.openai.com/oauth/authorize", REDIRECT),
    "claude": ("claude.ai/oauth/authorize", "http://localhost:54545/callback"),
    "antigravity": (
        "accounts.google.com/o/oauth2/v2/auth",
        "http://localhost:51121/oauth-callback",
    ),
    "devin": ("app.devin.ai/auth/cli/continue", "http://127.0.0.1:8400/callback"),
    "google-ultra": (
        "accounts.google.com/o/oauth2/v2/auth",
        "http://127.0.0.1:8787/oauth2callback",
    ),
}
DEVICE_PAGES = {
    "kimi": "www.kimi.com/code/authorize_device",
    "kimi-ai": "www.kimi.ai/code/authorize_device",
    "xai": "accounts.x.ai/oauth2/device",
    "meta": "auth.meta.com/oauth/device/",
    "copilot": "github.com/login/device",
}


def login_offer(provider, *, port=8400):
    if provider in BROWSER_PAGES:
        endpoint, destination = BROWSER_PAGES[provider]
        query = dict(
            state=STATE,
            redirect_uri=destination.replace(":8400/", f":{port}/"),
            code_challenge="sample",
            code_challenge_method="S256",
        )
        if provider != "devin":
            query["response_type"] = "code"
        return dict(status="ok", state=STATE, url=f"https://{endpoint}?" + urlencode(query))
    page = DEVICE_PAGES[provider]
    url = "https://" + page + ("" if provider == "copilot" else "?user_code=SAMPLE-1")
    return dict(
        status="ok", state=STATE, flow="device", url=url, user_code="SAMPLE-1", expires_in=600
    )


class ManagedLoginTests(unittest.TestCase):
    def setUp(self):
        self.logins = codex_login.Logins()
        self.grant = Mock(return_value=True)
        self.calls = Mock()

    def step(self, action, actor="person", config=None, **extra):
        pool = config or (POOL | dict(port=8400))
        params = dict(pool=pool["id"], phase=action)
        if action != "start":
            params["session"] = self.handle
        result = self.logins.perform(
            pool, actor, params | extra, self.grant, self.calls, managed=True
        )
        if action == "start":
            self.handle = result["loginSession"]
        return result

    def start(self, provider, /, **fields):
        self.calls.return_value = login_offer(provider) | fields
        result = self.step("start", provider=provider)
        self.calls.assert_called_with(
            f"/v8/management/oauth/auth-url?provider={provider}&is_webui=false", "GET", None
        )
        self.assertEqual(result["loginProvider"], provider)
        self.assertEqual(result["loginStatus"], "ready")
        self.assertNotIn(STATE, repr(self.logins.sessions))
        return result

    def test_fixed_providers_and_no_replacement_selection(self):
        self.assertEqual(set(codex_login.PROVIDERS), BROWSER_PAGES.keys() | DEVICE_PAGES.keys())
        for provider in ("custom", "xai&proxy=1", "codex ", None, [], {}, False):
            with self.assertRaises(codex_login.Refused):
                self.step("start", provider=provider)
        for key in ("state", "url", "auth_index", "name", "proxy", "domain", "verify", "user_code"):
            with self.assertRaises(codex_login.Refused):
                self.step("start", provider="kimi", **{key: "unexpected"})
        for provider in codex_login.PROVIDERS:
            with self.assertRaises(codex_login.Refused):
                self.logins.perform(
                    POOL,
                    "person",
                    dict(pool=POOL["id"], phase="start", provider=provider),
                    self.grant,
                    self.calls,
                )
        self.calls.assert_not_called()

    def test_five_callback_contracts_and_opaque_status(self):
        for provider, (_, redirect) in BROWSER_PAGES.items():
            with self.subTest(provider=provider):
                result = self.start(provider)
                self.assertNotIn("loginUserCode", result)
                self.assertIn(
                    result["loginExpiresIn"],
                    (599, 600) if provider == "google-ultra" else (299, 300),
                )
                query = "?code=sample%2Bcode&state=" + STATE
                before = self.calls.call_count
                for target in (
                    redirect.replace("http", "https"),
                    redirect + "/",
                    redirect.replace(":", ":1", 2),
                ):
                    with self.assertRaises(codex_login.Refused):
                        self.step("callback", redirect=target + query)
                with self.assertRaises(codex_login.Refused):
                    self.step("callback", redirect=redirect + query + "#other")
                with self.assertRaises(codex_login.Refused):
                    self.step("callback", redirect=redirect + query, provider="codex")
                self.assertEqual(self.calls.call_count, before)
                self.calls.return_value = {"status": "ok"}
                callback = redirect + query + ("#" + STATE if provider == "claude" else "")
                self.assertEqual(self.step("callback", redirect=callback)["loginStatus"], "pending")
                self.calls.assert_called_with(
                    "/v8/management/oauth/callback",
                    "POST",
                    dict(provider=provider, state=STATE, code="sample+code"),
                )
                with self.assertRaisesRegex(codex_login.Refused, "pending"):
                    self.step("callback", redirect=callback)
                self.assertEqual(
                    self.step("status"),
                    {"loginStatus": "review" if provider == "codex" else "complete"},
                )

    def test_reject_untrusted_offers_including_cross_pool_devin(self):
        for provider in codex_login.PROVIDERS:
            valid = login_offer(provider)
            invalid = [
                dict(url=valid["url"].replace("https://", "http://")),
                dict(url=valid["url"].replace("https://", "https://elsewhere.invalid/")),
                dict(url=valid["url"] + "#fragment"),
                dict(state=""),
                dict(error="private"),
                dict(success=False),
                dict(ok=False),
                dict(provider="other"),
                dict(target_auth_id="not-supported"),
                dict(expires_in=False),
                dict(expires_in=0),
            ]
            if provider in DEVICE_PAGES:
                invalid += [
                    dict(flow="callback"),
                    dict(user_code="invalid value"),
                    dict(url="https://" + DEVICE_PAGES[provider] + "?user_code=other"),
                    dict(url="https://" + DEVICE_PAGES[provider] + "?device_code=private"),
                ]
            else:
                invalid += [
                    dict(flow="device"),
                    dict(state="unmatchedState"),
                    dict(url=valid["url"] + "&state=" + STATE),
                ]
            if provider == "devin":
                invalid += [login_offer("devin", port=8401)]
            for extra in invalid:
                with (
                    self.subTest(provider=provider),
                    self.assertRaisesRegex(codex_login.Refused, "unavailable"),
                ):
                    self.start(provider, **extra)
                self.assertFalse(self.logins.sessions)

    def test_five_device_flows_use_only_bound_status_or_cancel(self):
        for provider in DEVICE_PAGES:
            with self.subTest(provider=provider):
                result = self.start(provider, device_code="private", extra="private")
                self.assertEqual(result["loginUserCode"], "SAMPLE-1")
                self.assertNotIn("private", repr(result))
                self.assertNotIn("SAMPLE-1", str(vars(next(iter(self.logins.sessions.values())))))
                before = self.calls.call_count
                for phase, extra in (
                    ("callback", dict(redirect=CALLBACK)),
                    ("cancel", dict(actor="other")),
                    ("status", dict(session="wrong")),
                    ("status", dict(provider=provider)),
                    ("status", dict(config=POOL | dict(billingIntroducedAt="new"))),
                ):
                    with self.assertRaises(codex_login.Refused):
                        self.step(phase, **extra)
                self.assertEqual(self.calls.call_count, before)
                self.calls.return_value = dict(status="wait")
                self.assertEqual(self.step("status"), dict(loginStatus="pending"))
                self.calls.assert_called_with(
                    "/v8/management/oauth/status?state=" + STATE, "GET", None
                )
                self.calls.return_value = dict(
                    status="ok", saved=True, adopted=True, auth_id="private"
                )
                self.assertEqual(self.step("status"), dict(loginStatus="connected"))
                self.start(provider)
                self.calls.return_value = dict(status="ok", cancelled=True)
                self.assertEqual(self.step("cancel"), dict(loginStatus="cancelled"))
        self.assertNotIn("POST", [item.args[1] for item in self.calls.call_args_list])

    def test_native_time_limits_and_early_expiry(self):
        for provider, seconds in (
            ("xai", 1800),
            ("kimi", 900),
            ("kimi-ai", 900),
            ("meta", 900),
            ("copilot", 1800),
            ("google-ultra", 600),
            ("claude", 300),
        ):
            with patch.object(codex_login.time, "monotonic", side_effect=[1, 3, 1 + seconds]):
                self.assertEqual(
                    self.start(provider, expires_in=3600)["loginExpiresIn"], seconds - 2
                )
                with self.assertRaisesRegex(codex_login.Refused, "expired"):
                    self.step("status")
        with patch.object(codex_login.time, "monotonic", side_effect=[1, 6]):
            with self.assertRaisesRegex(codex_login.Refused, "expired"):
                self.start("xai", expires_in=5)
        self.assertFalse(self.logins.sessions)

    def test_cancellation_race_or_disconnect_never_replays(self):
        for reply in (dict(status="ok", cancelled=False), TimeoutError()):
            self.start("meta")
            self.calls.side_effect = [reply, dict(status="ok")]
            count = self.calls.call_count
            with self.assertRaises((codex_login.Refused, TimeoutError)):
                self.step("cancel")
            with self.assertRaisesRegex(codex_login.Refused, "pending"):
                self.step("cancel")
            self.assertEqual(self.step("status"), dict(loginStatus="complete"))
            self.assertEqual(self.calls.call_count, count + 2)
            self.calls.side_effect = None

    def test_revocation_at_start_and_during_status(self):
        self.grant.side_effect = [True, True, False]
        with self.assertRaisesRegex(codex_login.Refused, "forbidden"):
            self.start("kimi")
        self.calls.assert_called_with("/v8/management/oauth/session?state=" + STATE, "DELETE", None)
        self.assertFalse(self.logins.sessions)
        self.grant.side_effect = None
        self.start("xai")
        self.grant.side_effect = [True, True, False]
        self.calls.return_value = dict(status="ok", saved=True, adopted=True)
        with self.assertRaisesRegex(codex_login.Refused, "forbidden"):
            self.step("status")
        self.assertEqual(len(self.logins.revoke(lambda slug, actor: False)), 1)
        self.assertFalse(self.logins.revoke(lambda slug, actor: False))

    def test_lost_device_offer_only_original_actor_can_check_or_cancel(self):
        original = self.start("xai")
        for actor, provider in (("other", "xai"), ("person", "meta")):
            with self.assertRaisesRegex(codex_login.Refused, "busy"):
                self.step("start", actor=actor, provider=provider)
        recovered = self.step("start", provider="xai")
        self.assertEqual(
            recovered,
            dict(
                loginStatus="existing", loginSession=original["loginSession"], loginProvider="xai"
            ),
        )
        self.calls.assert_called_once()
        with self.assertRaisesRegex(codex_login.Refused, "invalid"):
            self.step("callback", redirect=CALLBACK)
        self.calls.return_value = dict(status="ok", cancelled=True)
        self.assertEqual(self.step("cancel"), dict(loginStatus="cancelled"))
        self.assertFalse(self.logins.sessions)

    def test_reopen_browser_flow_never_reissues_the_offer_or_resubmits(self):
        for provider, (_, target) in BROWSER_PAGES.items():
            self.calls.reset_mock()
            original = self.start(provider)
            with self.assertRaisesRegex(codex_login.Refused, "busy"):
                self.step("start", actor="other", provider=provider)
            info = dict(loginSession=original["loginSession"], loginProvider=provider)
            self.assertEqual(
                self.step("start", provider=provider), dict(loginStatus="existing", **info)
            )
            self.assertEqual(self.step("status"), dict(loginStatus="awaiting_callback"))
            self.calls.assert_called_once()
            self.calls.return_value = dict(status="ok")
            self.step("callback", redirect=target + "?code=example&state=" + STATE)
            self.assertEqual(
                self.step("start", provider=provider), dict(loginStatus="checking", **info)
            )
            with self.assertRaisesRegex(codex_login.Refused, "pending"):
                self.step("cancel")
            self.step("status")
            self.assertEqual([c.args[1] for c in self.calls.call_args_list], ["GET", "POST", "GET"])

    def test_offer_delivery_deadlines(self):
        for provider, limit in (("google-ultra", 8), ("xai", 40)):
            with patch.object(codex_login.time, "monotonic", side_effect=[1, 1 + limit - 0.01]):
                self.assertEqual(self.start(provider, expires_in=60)["loginExpiresIn"], 60 - limit)
            self.calls.return_value = dict(status="ok", cancelled=True)
            with patch.object(codex_login.time, "monotonic", return_value=1 + limit):
                self.step("cancel")
        for elapsed in (40, 44.5):
            self.calls.reset_mock()
            with patch.object(codex_login.time, "monotonic", side_effect=[1, 1 + elapsed]):
                with self.assertRaisesRegex(codex_login.Refused, "expired"):
                    self.start("xai", expires_in=1800)
            self.assertEqual([c.args[1] for c in self.calls.call_args_list], ["GET", "DELETE"])
            self.assertFalse(self.logins.sessions)

    def test_contradictory_result_only_allows_status_checks(self):
        self.start("kimi")
        for fields in (
            dict(ok=False),
            dict(success=False),
            dict(provider="kimi-ai"),
            dict(state="wrong"),
            dict(cancelled=True),
            dict(error="private"),
        ):
            self.calls.return_value = dict(status="ok", saved=True, adopted=True) | fields
            with self.assertRaisesRegex(codex_login.Refused, "unknown"):
                self.step("status")
        self.calls.return_value = dict(status="error", error="private")
        self.assertEqual(self.step("status"), dict(loginStatus="failed"))
        self.assertFalse(self.logins.sessions)
        self.assertTrue(all(c.args[1] == "GET" for c in self.calls.call_args_list))

    def test_expired_completion_is_not_proof_of_failure(self):
        self.start("kimi")
        self.calls.return_value = dict(status="error", error="unknown or expired state")
        self.assertEqual(self.step("status"), dict(loginStatus="review"))
        self.assertFalse(self.logins.sessions)
        for elapsed in (8, 13, 39):
            with patch.object(codex_login.time, "monotonic", side_effect=[1, 1 + elapsed]):
                with self.assertRaisesRegex(codex_login.Refused, "expired"):
                    self.start("google-ultra")
            self.calls.assert_called_with(
                "/v8/management/oauth/session?state=" + STATE, "DELETE", None
            )
            self.assertFalse(self.logins.sessions)
        self.assertFalse(self.logins.sessions)
