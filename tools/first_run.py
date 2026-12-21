"""Launch the first-run UI from verified release files or a trusted, clean source ZIP."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib


class PreparationError(ValueError):
    """Fixed operator guidance, without filenames, commands or credentials."""


def require(value, hint="Use a fresh, verified source archive and its matching release files."):
    if not value:
        raise PreparationError(hint)


def safe(path):
    for parent in (path, *path.parents):
        info = parent.lstat()
        require(
            stat.S_ISDIR(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1),
            "Use a fresh extraction without links or special files.",
        )
        require(
            not info.st_uid and not info.st_mode & 0o022,
            "Use a private root-owned directory outside shared folders. Check parent permissions.",
        )


def check_tree(src):
    safe(src)
    for path in src.rglob("*"):
        try:
            safe(path)
        except PreparationError:
            if path.relative_to(src).parts[0] == ".venv":
                raise PreparationError(
                    "Extract a clean archive separately from the demo environment."
                ) from None
            raise


def preparation_hint(error):
    if isinstance(error, PreparationError):
        return str(error)
    if isinstance(error, FileNotFoundError):
        return "Check the source, wheel, SHA256SUMS and required programs for this install method."
    if isinstance(error, (subprocess.SubprocessError, ImportError)):
        return "Check Python, venv, dependency downloads and the release verification output."
    return "Check the trusted release and dependencies. " + type(error).__name__


def version_of(src):
    version = tomllib.loads((src / "pyproject.toml").read_text("utf8"))["project"]["version"]
    require(isinstance(version, str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version))
    return version


def verified_release(src):
    version = version_of(src)
    wheel = src.parent / f"cpa_deck-{version}-py3-none-any.whl"
    archive = src.parent / f"cpa-deck-{version}.tar.gz"
    sums = src.parent / "SHA256SUMS"
    for path in (wheel, archive, sums):
        safe(path)
    require(
        sums.read_text("ascii").splitlines()
        == [hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name for p in (archive, wheel)]
    )
    return wheel, ("--checksums", sums)


def pip_in(env, cmd):
    cmd(sys.executable, "-I", "-m", "venv", env)
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return [
        python,
        "-I",
        "-m",
        "pip",
        "--isolated",
        "--disable-pip-version-check",
        "--no-cache-dir",
    ]


def source_files(src):
    """Read a clean export without Git, private files or links."""
    if __package__:
        from . import audit
    else:
        import audit
    files = {}
    total = 0
    for path in src.rglob("*"):
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            continue
        name = path.relative_to(src).as_posix()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        require(name in audit.TOP or audit.PATHS.fullmatch(name))
        total += info.st_size
        require(info.st_size <= 16 << 20 and total <= 48 << 20)
        files[name] = path.read_bytes()
    audit.audit(files)
    require(
        {
            "cpa_deck/managed/guide.py",
            "cpa_deck/managed/first_install.py",
            "deploy/activate.sh",
            "deploy/stage.sh",
            "deploy/cpa-deck.service",
            "deploy/cpa-deck-managed.service",
            "tools/export_ui.py",
            "tools/verify_release.py",
        }
        <= files.keys()
    )
    return files


def build_source(src, base, cmd):
    """Build only the package in a disposable environment, separate from the runtime."""
    if __package__:
        from . import release
    else:
        import release
    files = source_files(src)
    version = version_of(src)
    require(f'__version__ = "{version}"'.encode() in files["cpa_deck/__init__.py"])
    project = base / "project"
    for name, data in files.items():
        if name.startswith("cpa_deck/") or name in {
            "pyproject.toml",
            "LICENSE",
            "THIRD_PARTY_NOTICES.md",
        }:
            dest = project / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
    pip = pip_in(base / "builder", cmd)
    cmd(
        *pip,
        "install",
        "--ignore-installed",
        "--only-binary=:all:",
        "--require-hashes",
        "-r",
        src / "requirements-build.txt",
    )
    cmd(
        *pip,
        "wheel",
        "--no-index",
        "--no-deps",
        "--no-build-isolation",
        "--wheel-dir",
        base,
        project,
    )
    wheel = base / f"cpa_deck-{version}-py3-none-any.whl"
    release.verify_wheel(files, wheel, version)
    release.normalize_wheel(wheel, version)
    release.verify_wheel(files, wheel, version)
    return wheel, ("--wheel-sha256", hashlib.sha256(wheel.read_bytes()).hexdigest())


def run():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", action="store_true", help="build from a trusted GitHub ZIP")
    options = parser.parse_args()
    require(sys.platform == "linux" and os.geteuid() == 0, "Run setup as root on Linux.")
    require(sys.stdin.isatty(), "Start setup from an interactive terminal.")
    require(sys.flags.isolated, "Run the launcher with Python's -I option.")
    os.umask(0o077)
    os.environ.clear()
    os.environ.update(
        PATH="/usr/sbin:/usr/bin:/sbin:/bin",
        HOME="/root",
        LANG="C.UTF-8",
        DOCKER_HOST="unix:///var/run/docker.sock",
    )
    src = Path(__file__).absolute().parents[1]
    check_tree(src)
    print(
        "Preparing an isolated setup session. Press Ctrl+C to cancel before installation.",
        flush=True,
    )
    with TemporaryDirectory(dir="/var/lib") as temporary:
        base = Path(temporary)
        env = base / "runtime"
        wheels = base / "wheelhouse"
        requirements = src / "requirements-managed.txt"

        def cmd(*args):
            subprocess.run(args, check=True, cwd=base, timeout=600, stdout=subprocess.DEVNULL)

        if options.source:
            # Only import the build helpers after checking ownership of the entire export.
            sys.path.insert(0, str(src / "tools"))
            try:
                wheel, verification = build_source(src, base, cmd)
            finally:
                sys.path.pop(0)
        else:
            wheel, verification = verified_release(src)
        pip = pip_in(env, cmd)
        python = pip[0]
        pins = ["--only-binary=:all:", "--require-hashes", "-r", requirements]
        cmd(*pip, "download", *pins, "-d", wheels)
        cmd(
            sys.executable,
            "-I",
            "-S",
            "-B",
            src / "tools/verify_release.py",
            wheels,
            "--wheel",
            wheel,
            *verification,
            "--managed",
        )
        cmd(*pip, "install", "--no-index", "--find-links", wheels, *pins)
        cmd(*pip, "install", "--no-index", "--no-deps", wheel)
        cmd(*pip, "check")
        # No public listener. The temporary Python environment goes away on exit.
        return subprocess.call(
            [python, "-I", "-B", "-m", "cpa_deck.managed.guide", str(src), str(wheel), str(wheels)],
            cwd=base,
        )


if __name__ == "__main__":
    try:
        sys.exit(run())
    except Exception as error:
        sys.exit("Installer preparation stopped. " + preparation_hint(error))
