"""Check a dedicated offline wheel directory or ZIP against a trusted Deck release."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
import sys
import tomllib
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 256 * 1024 * 1024
MAX_ENTRIES = 1024
HEX = re.compile("[0-9a-f]{64}")


class Invalid(ValueError):
    """Messages must not contain arbitrary archive names, paths or file contents."""


def check(ok, message):
    if not ok:
        raise Invalid(message)


def valid_name(name):
    return len(name) <= 512 and all(
        re.fullmatch(r"[A-Za-z0-9_+.-]+", part) and not part.endswith(".")
        for part in name.split("/")
    )


def package_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def digest(stream, size):
    check(0 <= size <= LIMIT, "file size limit exceeded")
    h = sha256()
    for block in iter(lambda: stream.read(1 << 18), b""):
        size -= len(block)
        check(size >= 0, "file grew during verification")
        h.update(block)
    check(size == 0, "truncated file")
    return h.hexdigest()


def inspect_path(path):
    info = path.lstat()
    check(
        not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        and not stat.S_ISLNK(info.st_mode),
        "links are not supported",
    )
    return info


def file_hash(path):
    info = inspect_path(path)
    check(stat.S_ISREG(info.st_mode), "expected a regular file")
    with path.open("rb") as stream:
        result = digest(stream, info.st_size)
    after = path.lstat()
    check(
        info.st_ino == after.st_ino
        and info.st_mtime_ns == after.st_mtime_ns
        and info.st_size == after.st_size,
        "input changed during verification",
    )
    return result


def inventory(container, archive_sha=None):
    """Read entries in place. Never extract, import, install or execute them."""
    files, seen, parents, regular = {}, set(), set(), set()
    total = 0

    def register(name, size, directory=False):
        nonlocal total
        check(valid_name(name), "unsafe entry name")
        key = name.casefold()
        check(key not in seen, "duplicate entry")
        seen.add(key)
        if not directory:
            check(key not in parents, "conflicting file and directory")
            regular.add(key)
        while "/" in key:
            key = key.rsplit("/", 1)[0]
            check(key not in regular, "conflicting file and directory")
            parents.add(key)
        total += size
        check(len(seen) <= MAX_ENTRIES and total <= LIMIT, "inventory limit exceeded")

    info = inspect_path(container)
    if stat.S_ISDIR(info.st_mode):
        check(archive_sha is None, "archive digest requires a ZIP")
        pending = [container]
        while pending:
            for path in pending.pop().iterdir():
                name = path.relative_to(container).as_posix()
                info = inspect_path(path)
                if stat.S_ISDIR(info.st_mode):
                    register(name, 0, directory=True)
                    pending.append(path)
                else:
                    register(name, info.st_size)
                    files[name] = file_hash(path)
    else:
        check(stat.S_ISREG(info.st_mode) and info.st_size <= LIMIT, "expected a directory or ZIP")
        with container.open("rb") as handle:
            if archive_sha is not None:
                check(digest(handle, info.st_size) == archive_sha, "archive digest mismatch")
                handle.seek(0)
            with zipfile.ZipFile(handle) as bundle:
                for item in bundle.infolist():
                    name = item.filename
                    kind = stat.S_IFMT(item.external_attr >> 16)
                    check(
                        item.orig_filename == name and not item.flag_bits & 1, "invalid ZIP entry"
                    )
                    if item.is_dir():
                        check(kind in (0, stat.S_IFDIR) and not item.file_size, "invalid directory")
                        register(name[:-1], 0, directory=True)
                        continue
                    check(
                        kind in (0, stat.S_IFREG)
                        and item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                        "unsupported ZIP entry",
                    )
                    register(name, item.file_size)
                    with bundle.open(item) as stream:
                        files[name] = digest(stream, item.file_size)
        after = container.lstat()
        check(
            info.st_ino == after.st_ino
            and info.st_mtime_ns == after.st_mtime_ns
            and info.st_size == after.st_size,
            "archive changed during verification",
        )
    return files


def read_locks(source, managed):
    """Only accept Deck's pinned binary lock format, never arbitrary pip options."""
    locks = ["requirements-linux.txt"]
    if managed:
        locks.append("requirements-managed.txt")
    pins, hashes = {}, {}
    for lock in locks:
        content = (source / lock).read_bytes()
        hashes[lock] = sha256(content).hexdigest()
        lines = content.decode("utf-8").replace("\r\n", "\n").replace("\\\n", " ").splitlines()
        if lock == "requirements-managed.txt":
            check(
                sum(line.strip() == "-r requirements-linux.txt" for line in lines) == 1,
                "invalid base lock reference",
            )
        count = len(pins)
        for line in lines:
            line = line.strip()
            if (
                not line
                or line.startswith("#")
                or (lock == "requirements-managed.txt" and line == "-r requirements-linux.txt")
            ):
                continue
            spec, *options = line.split()
            match = re.fullmatch(r"([\w.-]+)(?:\[[\w,-]+\])?==([\w.+!]+)", spec)
            check(match and options, "unsupported lock entry")
            name = package_name(match[1])
            check(name not in pins and name != "cpa-deck", "duplicate lock entry")
            check(
                all(re.fullmatch("--hash=sha256:[0-9a-f]{64}", opt) for opt in options),
                "unhashed dependency or unsupported lock option",
            )
            pins[name] = (match[2], {opt.split(":")[1] for opt in options})
        check(len(pins) > count and "pip" in pins, "incomplete dependency locks")
    return pins, hashes


def checksum(path, wheel_name):
    lines = path.read_text(encoding="ascii").splitlines()
    entries = [row.split() for row in lines if row.strip()]
    check(
        all(len(row) == 2 and HEX.fullmatch(row[0]) and valid_name(row[1]) for row in entries),
        "invalid checksum file",
    )
    matches = [value for value, name in entries if name == wheel_name]
    check(len(matches) == 1, "expected one checksum for this Deck version")
    return matches[0]


def verify(
    container,
    *,
    source=ROOT,
    managed=False,
    wheel=None,
    checksums=None,
    wheel_sha=None,
    archive_sha=None,
    required=(),
):
    version = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf8"))["project"][
        "version"
    ]
    check(
        isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+", version),
        "invalid source version",
    )
    deck = f"cpa_deck-{version}-py3-none-any.whl"
    check((checksums is None) != (wheel_sha is None), "supply one trusted Deck digest")
    trusted = checksum(checksums, deck) if checksums is not None else wheel_sha
    check(
        HEX.fullmatch(trusted) and (archive_sha is None or HEX.fullmatch(archive_sha)),
        "invalid SHA-256 digest",
    )
    pins, locks = read_locks(source, managed)
    files = inventory(container, archive_sha)
    if wheel is not None:
        check(wheel.name == deck and deck not in files, "wrong or duplicate Deck wheel")
        files[deck] = file_hash(wheel)
    check(files.pop(deck, None) == trusted, "missing Deck wheel or digest mismatch")
    for name, value in locks.items():
        if name in files:
            check(files[name] == value, "bundled lock differs from the trusted source")
    for name, value in required:
        check(
            valid_name(name) and not name.lower().endswith(".whl") and HEX.fullmatch(value),
            "invalid extra file specification",
        )
        check(files.pop(name, None) == value, "missing extra file or digest mismatch")
    for name in locks:
        files.pop(name, None)
    remaining = set(pins)
    for name, value in files.items():
        match = re.fullmatch(r"([\w.]+)-([\w.+!]+)-(?:\d[\w.]*-)?[\w.]+-[\w.]+-[\w.]+\.whl", name)
        check(match, "unexpected file in offline materials")
        package = package_name(match[1])
        check(package in remaining, "duplicate or unpinned dependency")
        pinned, digests = pins[package]
        check(match[2] == pinned and value in digests, f"version or digest mismatch for {package}")
        remaining.remove(package)
    check(not remaining, "missing dependencies: " + ", ".join(sorted(remaining)))
    return dict(
        version=version,
        profile="managed" if managed else "standalone",
        dependencies=len(pins),
        extra_files=len(required),
        wheel_sha256=trusted,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("container", type=Path, help="dedicated wheel directory or ZIP")
    parser.add_argument(
        "--source", type=Path, default=ROOT, help="trusted source tree for this release"
    )
    parser.add_argument("--managed", action="store_true", help="include managed dependencies")
    parser.add_argument("--wheel", type=Path, help="Deck wheel if stored outside the container")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--checksums", type=Path, help="trusted release SHA256SUMS")
    group.add_argument("--wheel-sha256", dest="wheel_sha", help="trusted Deck wheel digest")
    parser.add_argument(
        "--archive-sha256", dest="archive_sha", help="trusted digest of the entire ZIP"
    )
    parser.add_argument(
        "--require",
        dest="required",
        nargs=2,
        metavar=("MEMBER", "SHA256"),
        action="append",
        default=[],
        help="additional file to verify, repeatable",
    )
    parser.add_argument("--json", action="store_true", dest="as_json")
    options = vars(parser.parse_args(argv))
    as_json = options.pop("as_json")
    try:
        result = verify(**options)
    except Invalid as exc:
        reason = str(exc)
    except (
        OSError,
        ValueError,
        EOFError,
        KeyError,
        TypeError,
        NotImplementedError,
        zipfile.BadZipFile,
        zlib.error,
    ):
        reason = "unreadable input or malformed archive"
    else:
        print(
            json.dumps({"ok": True, **result})
            if as_json
            else "OK {profile} {version} · {dependencies} dependencies · {extra_files} extras".format(
                **result
            )
        )
        return 0
    print(
        json.dumps({"ok": False, "error": reason}) if as_json else "ERROR " + reason,
        file=sys.stdout if as_json else sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
