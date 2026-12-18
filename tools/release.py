"""Build only from audited, committed blobs, with a reproducible source archive."""

from gzip import GzipFile
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile

from audit import ROOT, audit, git, require, snapshot

EPOCH = 1767225600


def source_bundle(files, destination, prefix):
    with (
        destination.open("wb") as out,
        GzipFile(fileobj=out, filename="", mode="wb", mtime=0) as gz,
    ):
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            for name, raw in sorted(files.items()):
                info = tarfile.TarInfo(prefix + "/" + name)
                info.mode = 0o644
                info.mtime = EPOCH
                info.size = len(raw)
                archive.addfile(info, BytesIO(raw))
    with tarfile.open(destination, "r:gz") as archive:
        require(len(archive.getmembers()) == len(files), "source file count")
        for item in archive:
            require(
                item.isfile()
                and item.name.startswith(prefix + "/")
                and not item.uid
                and not item.gid
                and not item.uname
                and not item.gname,
                "invalid archive metadata",
            )
            require(
                archive.extractfile(item).read() == files[item.name[len(prefix) + 1 :]],
                "source mismatch",
            )


def verify_wheel(files, filename, version):
    expected = {name for name in files if name.startswith("cpa_deck/")}
    meta = f"cpa_deck-{version}.dist-info/"
    extra = {
        meta + suffix
        for suffix in (
            "METADATA",
            "WHEEL",
            "RECORD",
            "top_level.txt",
            "entry_points.txt",
            "licenses/LICENSE",
            "licenses/THIRD_PARTY_NOTICES.md",
        )
    }
    with zipfile.ZipFile(filename) as wheel:
        require(
            set(wheel.namelist()) == expected | extra
            and len(wheel.namelist()) == len(expected | extra),
            "unexpected wheel contents",
        )
        require(wheel.testzip() is None, "invalid compressed data")
        for name in expected:
            require(files[name] == wheel.read(name), "wheel content mismatch: " + name)
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            require(wheel.read(meta + "licenses/" + name) == files[name], "license mismatch")
        info = wheel.read(meta + "METADATA").decode().splitlines()
        require(
            "Version: " + version in info
            and not any(
                k.startswith(("Author:", "Author-email:", "Maintainer:", "Maintainer-email:"))
                for k in info
            ),
            "wheel metadata mismatch",
        )


def main():
    require(
        not git("status", "--porcelain", "--untracked-files=normal"), "commit reviewed files first"
    )
    commit = git("rev-parse", "HEAD").decode().strip()
    files = snapshot("head")
    audit(files)
    version = tomllib.loads(files["pyproject.toml"].decode())["project"]["version"]
    require(
        f'__version__ = "{version}"'.encode() in files["cpa_deck/__init__.py"], "version mismatch"
    )
    prefix = "cpa-deck-" + version
    (ROOT / ".work").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / ".work") as tmp:
        directory = Path(tmp)
        src = directory / "src"
        for name, raw in files.items():
            dest = src / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
        subprocess.run(
            [sys.executable, "-m", "build", "--wheel", "--no-isolation", "--outdir", tmp],
            cwd=src,
            env={**os.environ, "SOURCE_DATE_EPOCH": str(EPOCH)},
            check=True,
        )
        wheel = directory / f"cpa_deck-{version}-py3-none-any.whl"
        verify_wheel(files, wheel, version)
        bundle = directory / (prefix + ".tar.gz")
        source_bundle(files, bundle, prefix)
        sums = directory / "SHA256SUMS"
        sums.write_text(
            "".join(
                sha256(f.read_bytes()).hexdigest() + "  " + f.name + "\n" for f in (bundle, wheel)
            ),
            encoding="ascii",
            newline="\n",
        )
        require(git("rev-parse", "HEAD").decode().strip() == commit, "HEAD changed")
        dist = ROOT / "dist"
        dist.mkdir(exist_ok=True)
        for file in (bundle, wheel, sums):
            shutil.copyfile(file, dist / file.name)
        print("Commit", commit)
        print(sums.read_text(encoding="ascii"), end="")


if __name__ == "__main__":
    main()
