"""Local contracts for the management adapters. No vendor sessions or upstream I/O."""

from copy import deepcopy
from email.message import Message
import json
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import yaml

from cpa_deck.managed import settings
from tests.managed_support import configure


def setUpModule():
    global native
    temp = TemporaryDirectory()
    unittest.addModuleCleanup(temp.cleanup)
    configure(temp.name)
    unittest.addModuleCleanup(setattr, settings, "_active", None)
    from cpa_deck.managed import native_management as native


class PanelFormatTests(unittest.TestCase):
    def refused(self, status, fn, *args):
        with self.assertRaises(native.NativeError) as exc:
            fn(*args)
        self.assertEqual(exc.exception.status, status)

    def test_source_rejects_group_type_changes_in_isolation(self):
        # Keep the server section unchanged so its own policy cannot mask this check.
        original = b"routing:\n  strategy: round-robin\nserver:\n  port: 1234\n"
        for value in (b"7", b"null", b"[]"):
            changed = original.replace(b"\n  strategy: round-robin", b" " + value)
            for before, after in ((original, changed), (changed, original)):
                with self.subTest(value=value, restoring=before == changed):
                    self.refused(403, native._pool_source, after, before, {"settings"})

    def test_source_applies_only_permitted_changes_to_one_document(self):
        current = b"routing:\n  strategy: round-robin\nserver:\n  port: 1234\n"
        proposed = current.replace(b"round-robin", b"fill-first")
        updated = native._pool_source(proposed, current, {"settings"})
        self.assertEqual(yaml.safe_load(updated), yaml.safe_load(proposed))
        self.refused(403, native._pool_source, proposed, current, set())
        self.refused(
            403, native._pool_source, proposed.replace(b"1234", b"2345"), current, {"settings"}
        )
        for malformed in (
            b"[]",
            b"routing: 1\nrouting: 2",
            b"keys:\n  name: one\n  name: two\n",
            b"a: &anchor 1\nb: *anchor\n",
            b"1: ok",
            b"a: !!bool true",
            b"{}\n---\n{}",
        ):
            for first, second in ((malformed, current), (current, malformed)):
                with self.subTest(value=malformed, original=second == malformed):
                    self.refused(400, native._pool_source, first, second, {"settings"})

    def test_retained_config_projections_keep_the_two_key_namespaces_separate(self):
        providers = {"openai-compatibility": [{"metadata": "see /var/example", "weight": 0}]}
        for version, upstream, clients, fields in (
            (
                "v8",
                "api-keys",
                "access",
                {"api-keys": providers, "access": {"api-keys": ["example"]}},
            ),
            ("v0", "claude-api-key", "api-keys", {"api-keys": ["example"], "claude-api-key": []}),
        ):
            source = dict(
                fields,
                management=True,
                plugins=None,
                routing={"strategy": "round-robin", "path": "/var/example"},
            )
            copy = deepcopy(source)
            for grants in (set(), {"keyView"}, {"providers"}, {"keyView", "providers"}):
                with self.subTest(version=version, grants=grants):
                    doc = native._config_for_grant(
                        native._config_view(source, version), version, grants
                    )
                    self.assertEqual(upstream in doc, "providers" in grants)
                    self.assertEqual(clients in doc, "keyView" in grants)
                    self.assertEqual(doc["routing"], {"strategy": "round-robin"})
                    self.assertNotIn("management", doc)
                    self.assertNotIn("plugins", doc)
                    self.assertNotIn("/var/example", json.dumps(doc))
                    self.assertEqual(source, copy)

    def test_conflicting_or_weak_versions_stop_before_a_panel_write(self):
        tag = '"' + "d" * 64 + '"'
        handler = SimpleNamespace(headers=Message(), _access_role=lambda: "full-admin")
        source = {"api-keys": {}}
        fetch = Mock(return_value=(200, {"eTag": tag}, json.dumps(source).encode()))
        self.assertEqual(native._provider_snapshot(handler, fetch), (source, {"If-Match": tag}))
        fetch.assert_called_once_with("GET", "/v8/management/config", b"")
        body = b'{"routing":{"strategy":"fill-first"}}'
        args = handler, "panel-patch", "/config", body, "application/json"
        self.refused(428, native._panel_write_body, *args)
        handler.headers["If-Match"] = tag
        self.assertEqual(json.loads(native._panel_write_body(*args)), json.loads(body))
        for versions in ([tag, tag], ["W/" + tag], ['"old"'], [tag.replace("d", "c")]):
            with self.subTest(versions=versions):
                handler.headers = Message()
                for value in versions:
                    handler.headers["If-Match"] = value
                self.refused(412, native._provider_snapshot, handler, fetch)
        handler.headers = Message()
        for status, headers, raw, expected in (
            (200, {}, b"{}", 412),
            (200, {"ETag": tag, "etag": tag}, b"{}", 412),
            (200, {"ETag": tag}, b'{"api-keys":[]}', 503),
            (503, {}, b"{}", 503),
        ):
            with self.subTest(status=status, expected=expected):
                fetch.return_value = status, headers, raw
                self.refused(expected, native._provider_snapshot, handler, fetch)

    def test_missing_field_only_accepts_the_exact_native_error(self):
        self.assertTrue(native._missing_config_field(b' {"error":"not_found"} '))
        for body in (
            b"\xff",
            b"invalid",
            b"{}",
            b'{"error":"not_found"}' + b" " * 256,
            b'{"error":"not_found","message":"other"}',
            b'{"error":"unavailable","error":"not_found"}',
        ):
            self.assertFalse(native._missing_config_field(body))

    def test_validate_all_upload_parts_before_reporting_any_filename(self):
        def part(filename, body=b'{"provider":"demo"}'):
            return (
                b'--batch\r\nContent-Disposition: form-data; name="file"; filename="'
                + filename
                + b'"\r\nContent-Type: application/json\r\n\r\n'
                + body
                + b"\r\n"
            )

        end = b"--batch--\r\n"
        media = "multipart/form-data; boundary=batch"
        raw = part(b"one.json") + part(b"two.json") + end
        names = []
        self.assertEqual(native._multipart(raw, media, names), raw)
        self.assertEqual(names, ["one.json", "two.json"])
        for status, extra in (
            (400, part(b"bad.json", b"[]")),
            (400, part(b"bad.json", b"broken")),
            (403, part(b"bad.json", b'{"path":"ignored"}')),
            (403, part(b"bad.txt")),
            (400, part(b"one.json")),
        ):
            with self.subTest(status=status, extra=extra):
                names = []
                self.refused(
                    status, native._multipart, part(b"one.json") + extra + end, media, names
                )
                self.assertEqual(names, [])
        for suffix in ("\nextra", "é"):
            self.refused(400, native._multipart, raw, media + suffix)
        full = b"".join(part(str(i).encode() + b".json") for i in range(100))
        self.assertEqual(native._multipart(full + end, media), full + end)
        self.refused(400, native._multipart, full + part(b"extra.json") + end, media)
