"""Offline verification of release metadata, archives, OCI and pinned component updates."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import json
import tarfile
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request

from cpa_deck import release_feed as f
from cpa_deck.managed import component_feed as channel
from cpa_deck.managed.maintenance import Rejected


class FeedTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.number = "1.2.3"
        self.archive, self.sums = f.expected_names("billing", self.number)
        self.binary = b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\x00" + b"sample"
        self.data = b"fixture"
        self.raw = {
            self.archive: self.data,
            self.sums: (sha256(self.data).hexdigest() + "  " + self.archive + "\n").encode(),
        }
        self.record = dict(
            id=2,
            draft=False,
            prerelease=False,
            tag_name="v" + self.number,
            assets=[
                dict(
                    name=name,
                    id=i,
                    state="uploaded",
                    size=len(body),
                    digest="sha256:" + sha256(body).hexdigest(),
                )
                for i, (name, body) in enumerate(self.raw.items(), 100)
            ],
        )

    def latest(self):
        with patch.object(f, "document", return_value=self.record):
            return f.latest("billing")

    def test_stable_only_and_require_matching_assets(self):
        self.assertEqual(self.latest()["version"], self.number)
        item = self.record["assets"][0]
        for edit in (
            dict(draft=True),
            dict(prerelease=True),
            dict(id=True),
            dict(tag_name="1.2.3"),
            dict(tag_name="v1.2.3-rc1"),
            dict(assets=[item]),
            dict(assets=[*self.record["assets"], item]),
        ):
            with (
                self.subTest(edit=edit),
                patch.dict(self.record, edit),
                self.assertRaises(f.ReleaseError),
            ):
                self.latest()
        for edit in (
            dict(size=True),
            dict(size=0),
            dict(size=(128 << 20) + 1),
            dict(state="processing"),
            dict(digest=sha256(self.data).hexdigest()),
            dict(id=101),
            dict(digest="sha256:12"),
        ):
            with self.subTest(edit=edit), patch.dict(item, edit), self.assertRaises(f.ReleaseError):
                self.latest()

    def test_redirects_drop_headers_and_reject_non_github_hosts(self):
        req = Request(f.api("deck") + "assets/101", headers={"Authorization": "sample"})
        redirect = f.Redirects()

        def to(url):
            return redirect.redirect_request(req, None, 302, "", {}, url)

        self.assertFalse(
            to("https://release-assets.githubusercontent.com/demo").has_header("Authorization")
        )
        for path in (
            "http://release-assets.githubusercontent.com/a",
            "https://example.com/a",
            "https://objects.githubusercontent.com:8080/a",
            "https://objects.githubusercontent.com@other.example.com/a",
            "https://objects.githubusercontent.com/a#fragment",
        ):
            with self.assertRaises(f.ReleaseError):
                to(path)
        with self.assertRaises(f.ReleaseError):
            redirect.redirect_request(
                Request("https://ghcr.io/"),
                None,
                302,
                "",
                {},
                "https://objects.githubusercontent.com/a",
            )

    def test_download_hash_size_and_duplicate_manifest(self):
        def response(request, timeout):
            self.assertEqual(timeout, 15)
            raw = BytesIO(list(self.raw.values())[int(request.full_url.split("/")[-1]) - 100])
            raw.status = 200
            return raw

        with patch.object(f, "build_opener", return_value=NS(open=response)):
            original = self.latest()
            f.download(original, self.root)
            self.assertEqual((self.root / self.archive).read_bytes(), self.data)
            for bad in (dict(size=5), dict(sha256="a" * 64)):
                with (
                    self.subTest(bad=bad),
                    TemporaryDirectory(dir=self.root) as temp,
                    patch.dict(original["files"][self.archive], bad),
                    self.assertRaises(f.ReleaseError),
                ):
                    f.download(original, Path(temp))
            self.raw[self.sums] *= 2
            original["files"][self.sums].update(
                size=len(self.raw[self.sums]), sha256=sha256(self.raw[self.sums]).hexdigest()
            )
            with TemporaryDirectory(dir=self.root) as temp, self.assertRaises(f.ReleaseError):
                f.download(original, Path(temp))

    def test_keeper_rejects_ambiguous_architecture_or_manifest_digest(self):
        data = json.dumps({"schemaVersion": 2, "config": {"digest": "sha256:" + "1" * 64}}).encode()
        expected = sha256(data).hexdigest()
        item = dict(platform=dict(os="linux", architecture="amd64"), digest="sha256:" + expected)
        token = b'{"token":"opaque"}'

        def check(manifests, image):
            streams = iter([token, json.dumps(dict(manifests=manifests)).encode(), image])

            def response(request, timeout):
                raw = BytesIO(next(streams))
                raw.status = 200
                return raw

            with patch.object(f, "build_opener", return_value=NS(open=response)):
                return f.keeper_image(self.number)

        self.assertEqual(check([item], data), dict(manifest=expected, image="1" * 64))
        for rows, raw in (([item, item], data), ([], data), ([item], data + b" ")):
            with self.assertRaises(f.ReleaseError):
                check(rows, raw)

    def test_image_pull_pinned_to_digest_and_local_id_rechecked(self):
        release = dict(component="keeper", version=self.number, manifest="a" * 64, image="b" * 64)
        run = Mock(side_effect=["", "sha256:" + "b" * 64])
        target = NS(
            offer=release,
            component="keeper",
            candidate=self.number,
            ids={},
            versions={},
            service=NS(_run=run),
        )
        with patch.object(f, "latest", return_value=release):
            prepared = channel.prepare(target, self.root)
            self.assertEqual(prepared["sha256"], "b" * 64)
            self.assertTrue(run.call_args_list[0].args[-1].endswith("@sha256:" + "a" * 64))
            target.versions[self.number] = prepared
            self.assertEqual(channel.prepare(target, self.root), prepared)
            self.assertEqual(run.call_count, 2)
            target.versions.clear()
            run.side_effect = ["", "sha256:" + "a" * 64]
            pinned = channel.prepare(target, self.root)
            self.assertEqual(pinned["sha256"], "a" * 64)
            self.assertEqual(pinned["image_config"], "b" * 64)
            self.assertEqual(pinned["release"], prepared["release"])
            run.side_effect = ["", "sha256:" + "c" * 64]
            with self.assertRaisesRegex(Rejected, "changed"):
                channel.prepare(target, self.root)
        with (
            patch.object(f, "latest", return_value=dict(release, image="d" * 64)),
            self.assertRaisesRegex(Rejected, "changed"),
        ):
            channel.prepare(target, self.root)

    def test_extract_one_exact_regular_x64_binary(self):
        name = "cpa-key-billing.so"
        archive = self.root / "sample.tar.gz"

        def write(files):
            with tarfile.open(archive, "w:gz") as tar:
                for path, raw in files:
                    entry = tarfile.TarInfo(path)
                    if raw is None:
                        entry.type = tarfile.SYMTYPE
                        entry.linkname = "other"
                        tar.addfile(entry)
                    else:
                        entry.size = len(raw)
                        tar.addfile(entry, BytesIO(raw))

        entry = (name, self.binary)
        write([("../traversal", b"bad"), entry])
        output = self.root / "file"
        channel.unpack(archive, name, output, 128)
        self.assertEqual(output.read_bytes(), self.binary)
        self.assertFalse((self.root / "traversal").exists())
        for n, items in enumerate(
            (
                [entry, entry],
                [(name, None)],
                [(name, b"x" * 128)],
                [(name, b"x" * 129)],
                [("another", self.binary)],
            )
        ):
            write(items)
            with self.subTest(n=n), self.assertRaises(Rejected):
                channel.unpack(archive, name, self.root / str(n), 128)

    def test_offers_are_pool_local_and_expire(self):
        release = self.latest()
        with patch.object(f, "latest", return_value=release):
            config = channel.checked({}, "billing", "spruce")
        self.assertFalse(channel.selected(config, "ocean"))
        self.assertEqual(channel.selected(config, "spruce"), release)
        for shift in (-1, 86400):
            with patch.object(
                channel.time, "time", return_value=config["offers"]["spruce"]["at"] + shift
            ):
                self.assertFalse(channel.selected(config, "spruce"))
