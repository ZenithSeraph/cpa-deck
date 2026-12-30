"""The optional evidence reader must work without an activated site."""

from copy import deepcopy
from hashlib import sha256
import json
import unittest

from cpa_deck.managed import summary_receipts as receipts


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.first = dict(
            schema=1,
            sequence=1,
            previous="0" * 64,
            requestId="a" * 24,
            action="edit",
            status="succeeded",
            fields=["summary"],
            poolRef="1" * 64,
            actorRef="2" * 64,
            grantRef="3" * 64,
            beforeSha256="0" * 64,
            afterSha256="4" * 64,
            beforeVersion="5" * 64,
            afterVersion="6" * 64,
            completedAt=10,
        )
        self.second = dict(
            self.first,
            sequence=2,
            previous=receipts.record_hash(self.first),
            requestId="b" * 24,
            beforeSha256="4" * 64,
            afterSha256="7" * 64,
            beforeVersion="6" * 64,
            afterVersion="8" * 64,
            completedAt=11,
        )
        self.doc = dict(
            schema=1,
            baseSha256=self.first["previous"],
            head=receipts.record_hash(self.second),
            records=[self.first, self.second],
        )

    def test_fingerprints_and_continuity(self):
        pool = dict(slug="pine", port=8317, billingIntroducedAt="2026-01-01T00:00:00Z")
        raw = b'["pine",8317,"2026-01-01T00:00:00Z"]'
        self.assertEqual(receipts.pool_ref(pool), sha256(raw).hexdigest())
        self.assertEqual(receipts.pool_ref(dict(pool, summary="other")), receipts.pool_ref(pool))
        document = json.dumps(self.doc).encode()
        self.assertEqual(receipts.parse(document, now=11), self.doc)
        canonical = json.dumps(self.second, separators=(",", ":"), sort_keys=True).encode()
        self.assertEqual(self.doc["head"], sha256(canonical).hexdigest())
        initial = dict(self.doc, head=self.doc["baseSha256"], records=[])
        self.assertEqual(receipts.parse(json.dumps(initial).encode(), now=11), initial)

    def test_even_rehashed_invalid_records_are_rejected(self):
        for field, value in (
            ("schema", True),
            ("sequence", 2.0),
            ("sequence", 3),
            ("previous", "a" * 64),
            ("requestId", "a" * 24),
            ("requestId", "B" * 24),
            ("action", "enable"),
            ("status", "failed"),
            ("fields", ["summary", "code"]),
            ("poolRef", "1" * 63),
            ("actorRef", None),
            ("grantRef", False),
            ("completedAt", 12),
            ("completedAt", 9),
            ("completedAt", True),
            ("beforeSha256", "0" * 64),
            ("afterSha256", "4" * 64),
            ("beforeVersion", "9" * 64),
            ("afterVersion", "6" * 64),
            ("summary", "extra"),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                doc = deepcopy(self.doc)
                last = doc["records"][-1]
                last[field] = value
                doc["head"] = receipts.record_hash(last)
                receipts.parse(json.dumps(doc).encode(), now=11)

    def test_reject_unbounded_duplicate_and_ambiguous_inputs(self):
        payload = json.dumps(self.doc).encode()
        for raw in (
            payload.replace(b'"schema": 1', b'"schema": 1, "schema": 1', 1),
            payload.replace(b'"sequence": 1', b'"sequence": 1, "sequence": 1', 1),
            json.dumps(dict(self.doc, head="f" * 64)).encode(),
            json.dumps(dict(self.doc, schema=True)).encode(),
            json.dumps(dict(self.doc, records=[{}] * 1025)).encode(),
            json.dumps(dict(self.doc, extra=True)).encode(),
            payload + b" " * receipts.LIMIT,
            b"[" * 2000 + b"]" * 2000,
            b"\xff",
        ):
            with self.assertRaises(ValueError):
                receipts.parse(raw, now=11)
