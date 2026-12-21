"""Build only from audited, committed blobs, with a reproducible source archive."""

from base64 import urlsafe_b64encode
import csv
from gzip import GzipFile
from hashlib import sha256
from io import BytesIO, StringIO
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from time import gmtime
import tomllib
import zipfile

if __package__:
    from .audit import ROOT, audit, git, require, snapshot
else:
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


def record_entry(name, blob):
    digest = urlsafe_b64encode(sha256(blob).digest()).rstrip(b"=").decode("ascii")
    return name, "sha256=" + digest, str(len(blob))


def check_record(wheel, record):
    rows = list(csv.reader(StringIO(wheel.read(record).decode("utf-8")), strict=True))
    expected = {record_entry(name, wheel.read(name)) for name in wheel.namelist() if name != record}
    expected.add((record, "", ""))
    require(
        len(rows) == len(expected) and set(map(tuple, rows)) == expected, "wheel RECORD mismatch"
    )


def normalize_wheel(filename, version):
    """Remove build host differences before computing public release digests."""
    meta = f"cpa_deck-{version}.dist-info/"
    record = meta + "RECORD"
    output = BytesIO()
    rows = StringIO(newline="")
    writer = csv.writer(rows, lineterminator="\n")
    with zipfile.ZipFile(filename) as source, zipfile.ZipFile(output, "w") as dest:
        check_record(source, record)
        # Keep dist-info at the end and RECORD last on every platform.
        names = sorted(
            source.namelist(), key=lambda name: (name == record, name.startswith(meta), name)
        )
        for name in names:
            if name == record:
                writer.writerow((name, "", ""))
                blob = rows.getvalue().encode("utf-8")
            else:
                blob = source.read(name)
                if name == meta + "METADATA":
                    blob = blob.replace(b"\r\n", b"\n")
                writer.writerow(record_entry(name, blob))
            info = zipfile.ZipInfo(name, gmtime(EPOCH)[:6])
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            dest.writestr(info, blob, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    filename.write_bytes(output.getvalue())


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
        check_record(wheel, meta + "RECORD")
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


def check_release_guidance(files, version):
    policy = files["SECURITY.md"].decode()
    current = version.rsplit(".", 1)[0]
    # Check Deck's support statement without constraining dependency versions.
    lines = re.findall(r"维护线为\s*(\d+\.\d+)\.x|\bthe (\d+\.\d+)\.x line\b", policy)
    require(
        all((zh or en) == current for zh, en in lines),
        "review the supported release line in SECURITY.md",
    )


def main():
    require(
        not git("status", "--porcelain", "--untracked-files=normal"), "commit reviewed files first"
    )
    commit = git("rev-parse", "HEAD").decode().strip()
    files = snapshot("head")
    audit(files)
    version = tomllib.loads(files["pyproject.toml"].decode())["project"]["version"]
    check_release_guidance(files, version)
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
        normalize_wheel(wheel, version)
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
