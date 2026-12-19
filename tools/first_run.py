"""Launch the first-run UI from a verified source release, never from a live installation."""

import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib


def require(value):
    if not value:
        raise ValueError("Check the release, ownership, Python and terminal")


def safe(path):
    for parent in (path, *path.parents):
        info = parent.lstat()
        require(not info.st_uid and not info.st_mode & 0o022 and not stat.S_ISLNK(info.st_mode))


def run():
    require(
        sys.platform == "linux" and os.geteuid() == 0 and sys.stdin.isatty() and sys.flags.isolated
    )
    os.umask(0o077)
    os.environ.clear()
    os.environ.update(
        PATH="/usr/sbin:/usr/bin:/sbin:/bin",
        HOME="/root",
        LANG="C.UTF-8",
        DOCKER_HOST="unix:///var/run/docker.sock",
    )
    src = Path(__file__).absolute().parents[1]
    safe(src)
    for path in src.rglob("*"):
        safe(path)
    version = tomllib.loads((src / "pyproject.toml").read_text("utf8"))["project"]["version"]
    wheel = src.parent / f"cpa_deck-{version}-py3-none-any.whl"
    archive = src.parent / f"cpa-deck-{version}.tar.gz"
    sums = src.parent / "SHA256SUMS"
    for path in (wheel, archive, sums):
        safe(path)
    require(
        sums.read_text("ascii").splitlines()
        == [hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name for p in (archive, wheel)]
    )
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

        cmd(sys.executable, "-I", "-m", "venv", env)
        python = env / "bin/python"
        pip = [
            python,
            "-I",
            "-m",
            "pip",
            "--isolated",
            "--disable-pip-version-check",
            "--no-cache-dir",
        ]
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
            "--checksums",
            sums,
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
        sys.exit(
            "Installer preparation stopped. Check the trusted release and dependencies. "
            + type(error).__name__
        )
