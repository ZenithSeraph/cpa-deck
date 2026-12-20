"""Only freshly created temporary points. No system services or host stores."""

from contextlib import nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cpa_deck.managed import recovery as r
from cpa_deck.managed.maintenance import Rejected


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(r, "trusted", side_effect=lambda p, **kw: Path(p).lstat()))
        if os.name != "posix":
            self.enterContext(patch.object(r, "locked", return_value=nullcontext()))
        self.store = r.Store(self.root, keep=2, free_bytes=0)
        self.key = "cpa/all"
        self.value = b"state"
        self.good = True
        self.created = 0
        self.clock = self.enterContext(patch.object(r.time, "time", return_value=10001))

    def state(self):
        return dict(data=sha256(self.value).hexdigest())

    def capture(self, value=None, key=None, **kw):
        def create(stage):
            self.created += 1
            (stage / "objects").mkdir()
            (stage / "objects" / "ledger").write_bytes(self.value)

        if value is not None:
            self.value = value
        with self.store.writer():
            return self.store.capture(
                key or self.key,
                "1.0",
                "a" * 64,
                ["spruce"],
                self.state,
                create,
                lambda stage: self.good and (stage / "objects/ledger").read_bytes() == self.value,
                **kw,
            )

    def test_verified_reuse_never_extends_creation_age(self):
        pid = self.capture()
        self.clock.return_value += self.store.reuse - 1
        self.assertEqual(self.capture(), pid)
        self.assertEqual(self.created, 1)
        meta = self.store.summary(self.key)
        self.assertTrue(meta["reused"])
        self.assertEqual(meta["created"], 10001)
        self.clock.return_value += 1
        self.assertNotEqual(self.capture(), pid)
        self.assertNotEqual(self.capture(purpose="program"), pid)

    def test_changes_in_target_state_or_purpose_are_not_duplicates(self):
        ids = [
            self.capture(),
            self.capture(b"new"),
            self.capture(key="keeper/spruce"),
            self.capture(purpose="program"),
        ]
        self.assertEqual(len(set(ids)), len(ids))

    def test_keep_by_target_even_when_clocks_tie(self):
        foreign = self.capture(key="keeper/spruce")
        old, middle, latest = (self.capture(v) for v in (b"a", b"b", b"c"))
        self.assertFalse((self.root / old).exists())
        for pid in (foreign, middle, latest):
            self.assertTrue((self.root / pid).exists())

    def test_rollback_and_pending_points_survive_pressure(self):
        before = self.capture(switching=True)
        with self.store.writer():
            self.store.begin(self.key, before)
        with self.assertRaisesRegex(Rejected, "review"):
            self.capture(b"new")
        other = self.capture(b"other", "keeper/spruce")
        with self.store.writer():
            self.store.finish(self.key, before, "f" * 64)
        latest = self.capture(b"fresh")
        self.store.limit = self.store.usage() - 1
        with self.assertRaisesRegex(Rejected, "capacity"):
            self.capture(b"fresh")
        for pid in (before, other, latest):
            self.assertTrue((self.root / pid).exists())
        self.assertEqual(self.store.catalog["targets"][self.key]["rollback"], before)

    def test_exact_limit_and_one_byte_under(self):
        pid = self.capture()
        self.store.limit = self.store.usage()
        self.assertEqual(self.capture(), pid)
        self.store.limit -= 1
        with self.assertRaisesRegex(Rejected, "capacity"):
            self.capture()
        self.store.inspect(self.key, pid)

    def test_reclaim_before_rejecting_historical_usage(self):
        self.store.keep = 9
        first, second = self.capture(b"a"), self.capture(b"b")
        self.store.limit = self.store.usage()
        last = self.capture(b"c")
        self.assertFalse((self.root / first).exists())
        self.assertLessEqual(self.store.usage(), self.store.limit)
        for pid in (second, last):
            self.store.inspect(self.key, pid)

    def test_tampered_and_unknown_points_are_not_touched(self):
        old = self.capture()
        unknown = self.root / ("0" * 32)
        unknown.mkdir()
        (unknown / "note").write_bytes(b"foreign")
        (self.root / old / "extra").write_bytes(b"untracked")
        self.capture(b"b")
        self.capture(b"c")
        self.assertTrue((self.root / old / "extra").exists())
        self.assertEqual((unknown / "note").read_bytes(), b"foreign")
        self.store.limit = 1
        with self.assertRaisesRegex(Rejected, "capacity"):
            self.capture(b"more")
        self.assertTrue(unknown.is_dir())

    def test_foreign_catalog_scope_is_never_rotated(self):
        pid = self.capture()
        index = json.loads(self.store.index.read_bytes())
        index["targets"]["other/all"] = index["targets"].pop(self.key)
        index["points"][pid]["target"] = "other/all"
        self.store.index.write_bytes(r.encode(index))
        with self.assertRaisesRegex(Rejected, "protected"):
            self.capture(b"changed")
        self.assertEqual((self.root / pid / "objects/ledger").read_bytes(), b"state")

    def test_untrusted_hard_link_blocks_rotation(self):
        old = self.capture()
        os.link(self.root / old / "objects/ledger", self.root / "alias")
        with self.assertRaisesRegex(Rejected, "protected"):
            self.capture(b"other")
        self.assertEqual((self.root / "alias").read_bytes(), b"state")

    def test_failed_check_or_publication_preserves_verified_point(self):
        pid = self.capture()
        before = self.store.index.read_bytes()
        self.good = False
        with self.assertRaisesRegex(Rejected, "no_backup"):
            self.capture(b"bad")
        self.good = True
        with patch.object(r.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            self.capture(b"changed")
        self.assertEqual(self.store.index.read_bytes(), before)
        self.store.inspect(self.key, pid)

    def test_failed_publish_does_not_consume_the_retry_budget(self):
        with patch.object(r.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            self.capture()
        self.assertFalse(self.store.index.exists())
        self.assertEqual(self.store.usage(), 0)
        old = self.capture()
        limit = self.store.usage()
        self.store.limit = limit
        sync = r.sync
        rename = Path.rename

        def lost_rename_result(stage, folder):
            rename(stage, folder)
            raise OSError("rename result unavailable")

        def before_index(path):
            if path == self.root:
                raise OSError("sync before index")
            sync(path)

        for failure in (
            patch.object(Path, "rename", lost_rename_result),
            patch.object(r.os, "replace", side_effect=OSError),
            patch.object(r, "sync", side_effect=before_index),
        ):
            with failure, self.assertRaises(OSError):
                self.capture(b"other")
            self.store = r.Store(self.root, limit_bytes=limit, free_bytes=0)
            self.store.inspect(self.key, old)
            self.assertEqual(self.store.usage(), limit)
        new = self.capture(b"other")
        self.assertNotEqual(old, new)
        self.store.inspect(self.key, new)
        self.assertEqual(self.store.usage(), limit)

    def test_failed_sync_or_lost_replace_receipt_keeps_the_published_point(self):
        old = self.capture()
        replace, sync = r.os.replace, r.sync

        def lost_receipt(src, dst):
            replace(src, dst)
            raise OSError("no receipt")

        def after_index(path):
            if path == self.root and self.store.catalog["targets"][self.key]["latest"] != old:
                raise OSError("sync after index")
            sync(path)

        for value, failure in (
            (b"next", patch.object(r.os, "replace", side_effect=lost_receipt)),
            (b"last", patch.object(r, "sync", side_effect=after_index)),
        ):
            with failure, self.assertRaises(OSError):
                self.capture(value)
            self.store = r.Store(self.root, free_bytes=0)
            new = self.store.catalog["targets"][self.key]["latest"]
            self.assertNotEqual(old, new)
            self.store.inspect(self.key, old)
            self.store.inspect(self.key, new)
            self.assertEqual(self.capture(value), new)
            old = new

    def test_failed_publish_never_cleans_an_unproven_folder(self):
        original = self.capture()
        for change in ("contents", "manifest", "index", "identity"):

            def interrupt(src, dst):
                nonlocal folder
                data = json.loads(Path(src).read_bytes())
                folder = self.root / data["targets"][self.key]["latest"]
                if change == "contents":
                    (folder / "unexpected").write_bytes(b"other")
                elif change == "manifest":
                    (folder / r.MANIFEST).write_bytes(b"other")
                elif change == "index":
                    Path(dst).write_bytes(b"{}")
                else:
                    folder.rename(self.root / "moved")
                    r.shutil.copytree(self.root / "moved", folder)
                raise OSError("write failed")

            folder = None
            before = self.store.index.read_bytes()
            with patch.object(r.os, "replace", side_effect=interrupt), self.assertRaises(OSError):
                self.capture(b"other")
            self.assertTrue((folder / "objects/ledger").is_file())
            self.store.index.write_bytes(before)
            self.store.inspect(self.key, original)

    def test_rollback_source_and_current_backup_are_both_pinned(self):
        old = self.capture(switching=True)
        with self.store.writer():
            self.store.begin(self.key, old)
            self.store.finish(self.key, old, "f" * 64)
        fresh = self.capture(b"data2", switching=True)
        with self.store.writer():
            self.store.begin(self.key, fresh, old)
            self.assertEqual(self.store.catalog["targets"][self.key]["pending"], [fresh, old])
            self.store.finish(self.key, fresh)
            self.assertEqual(self.store.catalog["targets"][self.key]["rollback"], old)

    def test_no_store_mutation_outside_lock_and_no_disk_space(self):
        with self.assertRaises(Rejected):
            self.store.commit({})
        self.store.free = 1 << 62
        with self.assertRaisesRegex(Rejected, "capacity"):
            self.capture()
        self.assertEqual(self.created, 0)

    @unittest.skipUnless(os.name == "posix", "Linux flock")
    def test_writers_are_exclusive(self):
        with self.store.writer(), self.assertRaisesRegex(Rejected, "busy"):
            with r.Store(self.root).writer():
                self.fail("unexpected second writer")
