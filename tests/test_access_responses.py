"""Check the two Access clients against synthetic HTTP responses only."""

from contextlib import redirect_stdout
from email.message import Message
from http.client import IncompleteRead
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from cpa_deck import __version__, auth, cli
from cpa_deck.managed import portal_auth
from tests.support import HOST, Issuer, OWNER, rid


class Response(BytesIO):
    def __init__(self, data, status=200):
        super().__init__(data)
        self.status = status


class LocalVerificationTests(unittest.TestCase):
    def test_verify_rejects_incomplete_or_ambiguous_health_responses(self):
        data = json.dumps(dict(code="access", version=__version__)).encode()
        site = SimpleNamespace(port=8741, admin_host=HOST)
        with (
            patch("sys.argv", ["cpa-deck", "verify"]),
            patch.object(cli, "load", return_value=site),
            patch.object(cli.os, "umask"),
            patch.object(cli, "State"),
            patch.object(cli, "HTTPConnection") as connect,
            redirect_stdout(StringIO()) as log,
        ):
            conn = connect.return_value
            conn.getresponse.return_value = Response(data, 401)
            cli.main()
            self.assertIn("OK verify", log.getvalue())
            conn.request.assert_called_once_with("GET", "/ops-access", headers={"Host": HOST})
            responses = [
                Response(data, 200),
                Response(b"[]", 401),
                Response(b"null", 401),
                Response(data.ljust(4096) + b"extra", 401),
                Response(b'{"code":"other",' + data[1:], 401),
                Mock(status=401, read=Mock(side_effect=IncompleteRead(b"private"))),
            ]
            for response in responses:
                with self.subTest(reply=response):
                    conn.getresponse.return_value = response
                    with self.assertRaises(SystemExit) as stopped:
                        cli.main()
                    self.assertNotIn("private", str(stopped.exception))
            self.assertEqual(conn.close.call_count, len(responses) + 1)
            self.assertEqual(log.getvalue().count("OK verify"), 1)


class AccessResponseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = SimpleNamespace(
            issuer="https://example.cloudflareaccess.com", audience=rid() + rid()
        )
        cls.issuer = Issuer(cls.config)
        cls.keys = json.dumps({"keys": [cls.issuer.jwk]}).encode()

    def setUp(self):
        self.client = Mock()
        self.portal = portal_auth.PortalAuth(
            self.config.issuer, self.config.audience, "unused", opener=self.client
        )

    def test_fetch_rejects_partial_replies_in_both_modes(self):
        for code in (202, 206):
            with (
                self.subTest(status=code),
                patch.object(auth, "build_opener", return_value=self.client),
            ):
                self.client.open.side_effect = lambda *a, **kw: Response(self.keys, code)
                with self.assertRaises(ValueError):
                    auth.fetch(self.config.issuer)
                with self.assertRaises(ValueError):
                    self.portal._fetch_keys()

    def test_public_key_fetch_rejects_oversize_and_duplicate_fields(self):
        for payload in (self.keys + b" " * 131072, b'{"keys":[],"keys":[]}'):
            with (
                self.subTest(size=len(payload)),
                patch.object(auth, "build_opener", return_value=self.client),
            ):
                self.client.open.side_effect = lambda *a, **kw: Response(payload)
                with self.assertRaises(ValueError):
                    auth.fetch(self.config.issuer)
                with self.assertRaises(ValueError):
                    self.portal._fetch_keys()
        self.client.open.side_effect = None
        self.client.open.return_value = Response(self.keys)
        with patch.object(auth, "build_opener", return_value=self.client):
            self.assertEqual(auth.Access(self.config).verify(self.issuer.assertion()), OWNER)
        self.client.open.assert_called_with(self.config.issuer + "/cdn-cgi/access/certs", timeout=4)

    def test_failed_refresh_waits_and_does_not_extend_expired_cache(self):
        self.client.open.side_effect = [Response(self.keys), TimeoutError(), Response(self.keys)]
        kid = self.issuer.jwk["kid"]
        with patch.object(portal_auth.time, "monotonic") as now:
            now.return_value = 0
            first = self.portal._key_for(kid)
            self.assertIsNotNone(first)
            now.return_value = 299
            self.assertIs(self.portal._key_for(kid), first)
            now.return_value = 300
            self.assertIsNone(self.portal._key_for(kid))
            now.return_value = 314
            self.assertIsNone(self.portal._key_for(kid))
            self.assertEqual(self.client.open.call_count, 2)
            now.return_value = 315
            self.assertIsNotNone(self.portal._key_for(kid))
        self.assertEqual(self.client.open.call_count, 3)

    def test_roster_reads_current_file_and_refuses_oversize(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "accounts.json"
            self.portal._roster_path = p
            p.write_bytes(b"first")
            # On POSIX the real owner of a CI scratch file may not be root.
            info = p.stat()
            with patch.object(
                portal_auth.os,
                "fstat",
                return_value=SimpleNamespace(st_uid=0, st_mode=0o100600, st_size=info.st_size),
            ):
                self.assertEqual(self.portal._roster_bytes(), b"first")
                p.write_bytes(b"again")
                self.assertEqual(self.portal._roster_bytes(), b"again")
                p.write_bytes(b"x" * 131073)
                with self.assertRaises(ValueError):
                    self.portal._roster_bytes()
            with self.assertRaises(ValueError):
                self.portal._roster_bytes()

    def redirect(self, origin, query, code=302):
        headers = Message()
        headers["Location"] = f"{origin}/cdn-cgi/access/login/{HOST}?{query}"
        self.client.open.side_effect = HTTPError(
            "https://" + HOST, code, "test", headers, BytesIO()
        )
        return self.portal.passkey_management_url(HOST)

    def test_passkey_redirect_keeps_only_an_unambiguous_login_context(self):
        url = self.redirect(self.config.issuer, "kid=a&meta=demo&redirect_url=elsewhere")
        pieces = urlsplit(url)
        self.assertEqual(pieces.path, "/cdn-cgi/access/login/" + HOST)
        self.assertEqual(
            parse_qs(pieces.query),
            dict(kid=["a"], meta=["demo"], redirect_url=["/"], passkey_management=["true"]),
        )
        request = self.client.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://" + HOST + "/")
        self.assertIsNone(request.get_header("Cookie"))
        for query in (
            "kid=a",
            "kid=a&kid=b&meta=demo",
            "kid=&kid=a&meta=demo",
            "kid=a&meta=demo&meta=",
        ):
            with self.subTest(query=query), self.assertRaises(ValueError):
                self.redirect(self.config.issuer, query)
        with self.assertRaises(ValueError):
            self.redirect("https://elsewhere.example.com", "kid=a&meta=demo")
        with self.assertRaises(ValueError):
            self.redirect(self.config.issuer, "kid=a&meta=demo", 301)
        for policy in (auth.RefuseRedirects(), portal_auth._NoRedirect()):
            self.assertIsNone(policy.redirect_request(request, None, 302, "", Message(), url))
