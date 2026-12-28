"""Offline checks use synthetic files and never install or import a test wheel."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from tools import release, verify_release as verify


def digest(blob):
    return sha256(blob).hexdigest()


class OfflineReleaseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.house = self.root / "house"
        self.house.mkdir()
        (self.root / "pyproject.toml").write_text(
            '[project]\nversion = "1.2.3"\n', encoding="ascii"
        )
        self.deck = self.root / "cpa_deck-1.2.3-py3-none-any.whl"
        self.deck.write_bytes(b"sample")
        self.sums = self.root / "SHA256SUMS"
        self.line = digest(b"sample") + "  " + self.deck.name + "\n"
        self.sums.write_text(self.line, encoding="ascii")
        self.linux = self.root / "requirements-linux.txt"
        self.managed = self.root / "requirements-managed.txt"
        self.linux.write_text(self.pin("pip") + self.pin("demo-lib[feature]"), encoding="ascii")
        self.managed.write_text(
            "-r requirements-linux.txt\n" + self.pin("bcrypt") + self.pin("PyYAML"),
            encoding="ascii",
        )

    def pin(self, name):
        package = name.split("[")[0].replace("-", "_").lower()
        value = package.encode()
        (self.house / f"{package}-2.0-py3-none-any.whl").write_bytes(value)
        return f"{name}==2.0 \\\n  --hash=sha256:{digest(value)}\n"

    def inspect(self, **kwargs):
        return verify.verify(
            self.house,
            source=self.root,
            managed=True,
            wheel=self.deck,
            checksums=self.sums,
            **kwargs,
        )

    def archive(self, extras=()):
        path = self.root / "offline.zip"
        with zipfile.ZipFile(path, "w") as bundle:
            for file in [*self.house.iterdir(), self.deck, self.linux, self.managed]:
                bundle.write(file, file.name)
            for name, data in extras:
                bundle.writestr(name, data)
        return path

    def inspect_zip(self, archive, **kwargs):
        return verify.verify(
            archive, source=self.root, managed=True, wheel_sha=digest(b"sample"), **kwargs
        )

    def test_both_profiles_and_real_cli_without_site(self):
        self.assertEqual(self.inspect()["dependencies"], 4)
        for path in self.house.glob("*.whl"):
            if path.name.startswith(("pyyaml-", "bcrypt-")):
                path.unlink()
        with self.assertRaisesRegex(verify.Invalid, "missing dependencies"):
            self.inspect()
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                verify.__file__,
                self.house,
                "--wheel",
                self.deck,
                "--source",
                self.root,
                "--checksums",
                self.sums,
                "--json",
            ],
            cwd=self.root,
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(json.loads(result.stdout)["dependencies"], 2)

    def test_version_digest_and_duplicate_checksums(self):
        for value in (
            "",
            self.line * 2,
            self.line.replace("1.2.3", "2.0.0"),
            self.line.replace(digest(b"sample"), digest(b"different")),
        ):
            self.sums.write_text(value, encoding="ascii")
            with self.assertRaises(verify.Invalid):
                self.inspect()

    def test_managed_lock_requires_base_and_own_pins(self):
        ref = "-r requirements-linux.txt\n"
        for body in [ref, ref + ref + self.pin("bcrypt"), self.pin("bcrypt")]:
            self.managed.write_text(body, encoding="ascii")
            with self.assertRaisesRegex(verify.Invalid, "lock"):
                self.inspect()

    def test_zip_rejects_file_as_parent_in_either_order(self):
        extras = [("helper", b"one"), ("HELPER/extra", b"two")]
        for members in [extras, extras[::-1]]:
            with self.assertRaisesRegex(verify.Invalid, "conflicting"):
                self.inspect_zip(
                    self.archive(members),
                    required=[(name, digest(data)) for name, data in members],
                )

    def test_changed_dependency_or_lock(self):
        wheel = next(self.house.glob("pip-*.whl"))
        wheel.write_bytes(b"wrong")
        with self.assertRaisesRegex(verify.Invalid, "pip"):
            self.inspect()
        wheel.write_bytes(b"pip")
        self.linux.write_text("pip==2.0\n", encoding="ascii")
        with self.assertRaisesRegex(verify.Invalid, "unsupported lock"):
            self.inspect()

    def test_renamed_and_duplicate_packages(self):
        wheel = next(self.house.glob("pip-*.whl"))
        second = self.house / "Pip-2.0-cp311-abi3-linux_x86_64.whl"
        second.write_bytes(wheel.read_bytes())
        with self.assertRaisesRegex(verify.Invalid, "duplicate"):
            self.inspect()
        second.unlink()
        wheel.rename(self.house / "pip-2.1-py3-none-any.whl")
        with self.assertRaisesRegex(verify.Invalid, "pip"):
            self.inspect()

    def test_trusted_archive_and_custom_extras(self):
        name = "helpers/example.py"
        body = b"raise RuntimeError('never execute this')"
        archive = self.archive([(name, body)])
        expected = [(name, digest(body))]
        self.assertEqual(
            self.inspect_zip(archive, required=expected, archive_sha=digest(archive.read_bytes()))[
                "extra_files"
            ],
            1,
        )
        with self.assertRaisesRegex(verify.Invalid, "unexpected file"):
            self.inspect_zip(archive)
        with self.assertRaisesRegex(verify.Invalid, "archive digest"):
            self.inspect_zip(archive, required=expected, archive_sha=digest(b"wrong"))
        for member in (name, "missing"):
            with self.assertRaisesRegex(verify.Invalid, "extra file"):
                self.inspect_zip(archive, required=[(member, digest(b"wrong"))])

    def test_untrusted_archive_cannot_supply_new_locks(self):
        archive = self.archive()
        with self.linux.open("a", encoding="ascii") as output:
            output.write("# different release\n")
        with self.assertRaisesRegex(verify.Invalid, "bundled lock"):
            self.inspect_zip(archive)

    def test_archive_has_no_link_duplicate_or_unsafe_member(self):
        link = zipfile.ZipInfo("helper")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name in (
            link,
            "../escape",
            "bad\\name",
            "folder//file",
            "/absolute",
            "REQUIREMENTS-LINUX.txt",
        ):
            with self.subTest(entry=name), self.assertRaises(verify.Invalid):
                self.inspect_zip(self.archive([(name, b"example")]))
        self.assertEqual(
            {p.name for p in self.root.iterdir()},
            {
                "house",
                "pyproject.toml",
                self.deck.name,
                "SHA256SUMS",
                self.linux.name,
                self.managed.name,
                "offline.zip",
            },
        )

    def test_limits_and_redacted_errors(self):
        archive = self.archive([("private-name.txt", b"private-content")])
        with (
            patch.object(verify, "MAX_ENTRIES", 2),
            self.assertRaisesRegex(verify.Invalid, "limit"),
        ):
            self.inspect_zip(archive)
        with patch.object(verify, "LIMIT", 32), self.assertRaises(verify.Invalid):
            self.inspect_zip(archive)
        output = StringIO()
        with redirect_stdout(output):
            rc = verify.main(
                [
                    str(archive),
                    "--checksums",
                    str(self.sums),
                    "--source",
                    str(self.root),
                    "--managed",
                    "--json",
                ]
            )
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(output.getvalue())["ok"])
        self.assertNotIn("private-", output.getvalue())
        self.assertNotIn(str(self.root), output.getvalue())


class ReleaseNumberTests(unittest.TestCase):
    @staticmethod
    def files(version, *older):
        return {
            "pyproject.toml": f'[project]\nversion = "{version}"\n'.encode(),
            "cpa_deck/__init__.py": f'__version__ = "{version}"\n'.encode(),
            "CHANGELOG.md": "".join(f"## {v}\n\nNotes\n" for v in (version, *older)).encode(),
        }

    def test_numeric_steps_with_or_without_a_local_tag(self):
        history = ["1.0.0", "0.7.0", "0.6.13", "0.6.12", "0.6.11", "0.6.10", "0.6.9"]
        for i, version in enumerate(history):
            files = self.files(*history[i:])
            self.assertEqual(release.release_version(files), version)
            self.assertEqual(release.release_version(files, ["v" + version]), version)

    def test_bad_numbers_and_out_of_order_history(self):
        for version in ("0.6", "v0.7.0", "0.06.0", "0.7.0rc1", "0.7.0+local", "0.6.1000000"):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "X.Y.Z"):
                release.release_version(self.files(version))
        for version in ("0.6.11", "0.6.12", "0.6.14", "0.7.1", "0.8.0", "1.0.1"):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "version step"):
                release.release_version(self.files(version, "0.6.12"))

    def test_disagreement_between_release_sources(self):
        files = self.files("0.7.0", "0.6.12")
        for path, blob in self.files("0.6.12").items():
            with self.subTest(path=path), self.assertRaises(ValueError):
                release.release_version({**files, path: blob})
        with self.assertRaisesRegex(ValueError, "Git tag"):
            release.release_version(files, ["v0.7.0", "v0.6.12"])


class ReleaseGuidanceTests(unittest.TestCase):
    def test_local_heading_links_and_private_token_markers(self):
        from tools.audit import DANGERS, check_heading

        for kind in ("u", "a"):
            example = "cf" + kind + "t_" + ("x1_" * 10)
            self.assertTrue(any(pattern.search(example) for pattern in DANGERS))
        heading = "## 2. 先设置 Access\n### Pool settings\n".encode()
        check_heading(heading, "2-先设置-access", "README.md")
        check_heading(heading, "pool-settings", "README.md")
        with self.assertRaisesRegex(ValueError, "README.md"):
            check_heading(heading, "missing", "README.md")

    def test_maintenance_line_must_match_the_release_in_both_languages(self):
        for notice in (
            "Latest stable release using Python 3.11.x",
            "当前维护线为 1.2.x",
            "Use the latest release on the 1.2.x line",
        ):
            release.check_release_guidance({"SECURITY.md": notice.encode()}, "1.2.4")
        for notice in ("当前维护线为 1.1.x。", "Use the 1.1.x line.", "Stay on the 1.1.x line."):
            with self.assertRaisesRegex(ValueError, "SECURITY.md"):
                release.check_release_guidance({"SECURITY.md": notice.encode()}, "1.2.4")


class WheelFormatTests(unittest.TestCase):
    version = "1.2.3"
    meta = "cpa_deck-1.2.3.dist-info/"

    def wheel(self, platform, broken=False):
        path = Path(self.enterContext(TemporaryDirectory())) / "test.whl"
        files = {
            "cpa_deck/__init__.py": b"sample\n",
            self.meta + "METADATA": b"Version: 1.2.3" + (b"\n" if platform else b"\r\n"),
        }
        record = self.meta + "RECORD"
        rows = [",".join(release.record_entry(k, v)) for k, v in files.items()]
        if broken:
            rows.pop()
        files[record] = ("\n".join([*rows, record + ",,"]) + "\n").encode()
        with zipfile.ZipFile(path, "w") as bundle:
            for name in sorted(files, reverse=bool(platform)):
                info = zipfile.ZipInfo(name)
                info.create_system = platform
                info.external_attr = (0o100664 if platform else 0o100666) << 16
                bundle.writestr(info, files[name])
        return path

    def test_equal_output_across_platform_metadata_and_order(self):
        win, linux = self.wheel(0), self.wheel(3)
        self.assertNotEqual(win.read_bytes(), linux.read_bytes())
        for path in (win, linux):
            release.normalize_wheel(path, self.version)
            with zipfile.ZipFile(path) as bundle:
                release.check_record(bundle, self.meta + "RECORD")
                self.assertEqual(bundle.read("cpa_deck/__init__.py"), b"sample\n")
        self.assertEqual(win.read_bytes(), linux.read_bytes())
        release.normalize_wheel(win, self.version)
        self.assertEqual(win.read_bytes(), linux.read_bytes())

    def test_reject_incomplete_record_before_repacking(self):
        path = self.wheel(0, broken=True)
        unchanged = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "RECORD"):
            release.normalize_wheel(path, self.version)
        self.assertEqual(path.read_bytes(), unchanged)
