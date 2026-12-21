"""Installer preparation must keep trusted release files separate from source exports."""

from hashlib import sha256
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tools import first_run as launch


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.src = self.base / "export"
        self.src.mkdir()
        self.project = self.src / "pyproject.toml"
        self.project.write_text('[project]\nversion="1.2.3"\n', encoding="utf8")

    def test_release_checks_both_digests_without_fallback(self):
        archive = self.base / "cpa-deck-1.2.3.tar.gz"
        wheel = self.base / "cpa_deck-1.2.3-py3-none-any.whl"
        sums = self.base / "SHA256SUMS"
        for artifact in (archive, wheel):
            artifact.write_bytes(artifact.name.encode())
        sums.write_text(
            "".join(
                sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n" for p in (archive, wheel)
            ),
            encoding="ascii",
        )
        with patch.object(launch, "safe"), patch.object(launch, "build_source") as build:
            self.assertEqual(launch.verified_release(self.src), (wheel, ("--checksums", sums)))
            for path in (archive, wheel, sums):
                original = path.read_bytes()
                path.write_bytes(original + b"changed")
                with self.assertRaises(ValueError):
                    launch.verified_release(self.src)
                path.write_bytes(original)
            sums.unlink()
            with self.assertRaises(FileNotFoundError):
                launch.verified_release(self.src)
            build.assert_not_called()

    def test_source_export_must_be_clean_before_subprocess(self):
        cmd = Mock()
        for name in ("setup.py", "build.pth", ".git/config", ".venv/pyvenv.cfg", "deck.toml"):
            item = self.src / name
            item.parent.mkdir(exist_ok=True)
            item.write_bytes(b"unexpected")
            with self.assertRaises(ValueError):
                launch.build_source(self.src, self.base, cmd)
            item.unlink()
        with self.assertRaises(ValueError):
            launch.build_source(self.src, self.base, cmd)
        cmd.assert_not_called()

    def test_unsafe_owner_links_special_files_and_permissions(self):
        for uid, mode, links in (
            (1, stat.S_IFREG | 0o600, 1),
            (0, stat.S_IFDIR | 0o775, 2),
            (0, stat.S_IFLNK | 0o700, 1),
            (0, stat.S_IFIFO | 0o600, 1),
            (0, stat.S_IFREG | 0o600, 2),
        ):
            info = SimpleNamespace(st_uid=uid, st_mode=mode, st_nlink=links)
            with patch.object(Path, "lstat", return_value=info), self.assertRaises(ValueError):
                launch.safe(self.project)

    def test_invalid_version_cannot_define_build_paths(self):
        for value in ("../other", "v1.2.3", "1.2.3+local", "1.2"):
            self.project.write_text('[project]\nversion="' + value + '"', encoding="utf8")
            with self.assertRaises(ValueError):
                launch.version_of(self.src)

    def test_preparation_advice_distinguishes_the_tree_from_a_demo_environment(self):
        good = SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o700)
        shared = SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o1777)
        with (
            patch.object(Path, "lstat", side_effect=[good, shared]),
            self.assertRaisesRegex(launch.PreparationError, "parent permissions"),
        ):
            launch.safe(self.src)
        venv = self.src / ".venv"
        venv.mkdir()
        (venv / "python").touch()

        def reject_link(path):
            if path.name == "python":
                raise launch.PreparationError("links")

        with (
            patch.object(launch, "safe", side_effect=reject_link),
            self.assertRaisesRegex(launch.PreparationError, "demo environment"),
        ):
            launch.check_tree(self.src)

    def test_preparation_errors_do_not_repeat_local_data(self):
        for error, expected in (
            (FileNotFoundError("private-value"), "SHA256SUMS"),
            (subprocess.CalledProcessError(1, ["private-value"]), "venv"),
            (subprocess.TimeoutExpired("private-value", 60), "venv"),
            (ValueError("private-value"), "trusted release"),
        ):
            hint = launch.preparation_hint(error)
            self.assertIn(expected, hint)
            self.assertNotIn("private-value", hint)

    def test_build_is_isolated_and_rejects_an_unexpected_wheel(self):
        files = {
            "cpa_deck/__init__.py": b'__version__ = "1.2.3"',
            "pyproject.toml": self.project.read_bytes(),
            "README.md": b"not a build input",
        }
        cmd = Mock()
        with (
            patch.object(launch, "source_files", return_value=files),
            self.assertRaises(FileNotFoundError),
        ):
            launch.build_source(self.src, self.base, cmd)
        self.assertEqual(cmd.call_count, 3)
        install, build = [c.args for c in cmd.call_args_list[1:]]
        self.assertIn("--require-hashes", install)
        self.assertIn("--only-binary=:all:", install)
        self.assertIn(self.src / "requirements-build.txt", install)
        self.assertIn("--no-index", build)
        self.assertIn("--no-deps", build)
        self.assertIn("--no-build-isolation", build)
        self.assertEqual(build[-1], self.base / "project")
        self.assertFalse((build[-1] / "README.md").exists())
        self.assertTrue((build[-1] / "cpa_deck/__init__.py").exists())
        self.assertFalse((self.src / "build").exists())
