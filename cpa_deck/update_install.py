"""Verified Deck payloads and program-only activation for standard guided installs."""

from base64 import urlsafe_b64encode
from contextlib import contextmanager
import csv
from hashlib import sha256
import io
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

from .cpa_api import read_reply
from . import __version__, release_feed as feed
from .managed.maintenance import encode, ensure, unique, Rejected
from .managed.settings import trusted
from .managed.recovery import digest, sync
from .schedules import atomic

ROOT = Path("/opt/cpa-deck")
WEB = Path("/var/www/cpa-deck")
SYSTEM = Path("/etc/systemd/system")
CONTRACT = dict(format=1, storage=1, assets=17, agent=1, adapter=1)
ENV = {
    "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
    "HOME": "/root",
    "LANG": "C.UTF-8",
    "PIP_CONFIG_FILE": os.devnull,
}


def run(*args, cwd="/", timeout=120, data=None):
    return subprocess.run(
        args, check=True, input=data, capture_output=True, cwd=cwd, env=ENV, timeout=timeout
    ).stdout


def inspect_package(folder, version):
    """Check all source members, package payload and RECORD before starting any installer."""
    feed.version(version)
    source = folder / "source"
    source.mkdir(mode=0o700)
    prefix = f"cpa-deck-{version}/"
    seen = set()
    with tarfile.open(folder / (prefix[:-1] + ".tar.gz"), "r|gz") as files:
        for index, entry in enumerate(files):
            ensure(index < 512 and entry.offset_data + entry.size <= 64 << 20, "incompatible")
            ensure(
                entry.name.startswith(prefix) and entry.isreg() and not entry.issparse(),
                "incompatible",
            )
            name = entry.name[len(prefix) :]
            ensure(
                name
                and name not in seen
                and all(
                    re.fullmatch("[a-zA-Z0-9_+.-]{1,120}", p) and p not in {".", ".."}
                    for p in name.split("/")
                ),
                "incompatible",
            )
            seen.add(name)
            dest = source / name
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with files.extractfile(entry) as blob, dest.open("xb") as out:
                shutil.copyfileobj(blob, out, 128 * 1024)
                ensure(out.tell() == entry.size, "incompatible")
    ensure(
        {
            "deploy/update-contract.json",
            "deploy/stage.sh",
            "deploy/activate.sh",
            "tools/export_ui.py",
            "tools/verify_release.py",
            "requirements-linux.txt",
            "requirements-managed.txt",
            "cpa_deck/update_agent.py",
            "cpa_deck/__init__.py",
        }
        <= seen,
        "incompatible",
    )
    contract = json.loads(
        (source / "deploy/update-contract.json").read_bytes(), object_pairs_hook=unique
    )
    ensure(encode(contract) == encode(CONTRACT), "incompatible")
    ensure(
        f'__version__ = "{version}"'.encode() in (source / "cpa_deck/__init__.py").read_bytes(),
        "incompatible",
    )
    wheel = folder / f"cpa_deck-{version}-py3-none-any.whl"
    meta = f"cpa_deck-{version}.dist-info/"
    record = meta + "RECORD"
    expected = {p for p in seen if p.startswith("cpa_deck/")}
    expected.update(
        meta + p
        for p in (
            "WHEEL",
            "METADATA",
            "RECORD",
            "top_level.txt",
            "entry_points.txt",
            "licenses/LICENSE",
            "licenses/THIRD_PARTY_NOTICES.md",
        )
    )
    with zipfile.ZipFile(wheel) as z:
        ensure(len(z.namelist()) == len(expected) and set(z.namelist()) == expected, "incompatible")
        ensure(sum(e.file_size for e in z.infolist()) <= 64 << 20, "incompatible")
        rows = list(csv.reader(io.StringIO(z.read(record).decode("utf8")), strict=True))
        want = {(record, "", "")}
        for name in expected - {record}:
            data = z.read(name)
            value = urlsafe_b64encode(sha256(data).digest()).rstrip(b"=").decode("ascii")
            want.add((name, "sha256=" + value, str(len(data))))
            if not name.startswith(meta) or name.startswith(meta + "licenses/"):
                ensure(
                    (source / name.removeprefix(meta + "licenses/")).read_bytes() == data, "changed"
                )
        ensure(len(rows) == len(want) and set(map(tuple, rows)) == want, "changed")
        ensure(f"Version: {version}" in z.read(meta + "METADATA").decode().splitlines(), "changed")
    return source, wheel


def fetch(release, folder, managed):
    number = release["version"]
    old, new = feed.version(__version__), feed.version(number)
    ensure(new > old and new[0] == old[0] and release["component"] == "deck", "incompatible")
    ensure(shutil.disk_usage(folder).free > 512 << 20, "capacity")
    ensure(feed.latest("deck") == release, "changed")
    feed.download(release, folder)
    source, wheel = inspect_package(folder, number)
    house = folder / "wheelhouse"
    house.mkdir(mode=0o700)
    lock = source / ("requirements-managed.txt" if managed else "requirements-linux.txt")
    run(
        sys.executable,
        "-I",
        "-m",
        "pip",
        "--isolated",
        "--no-cache-dir",
        "--disable-pip-version-check",
        "download",
        "--require-hashes",
        "--only-binary=:all:",
        "--no-deps",
        "-r",
        lock,
        "-d",
        house,
        cwd=folder,
        timeout=440,
    )
    run(
        sys.executable,
        "-I",
        "-S",
        "-B",
        source / "tools/verify_release.py",
        house,
        "--wheel",
        wheel,
        "--checksums",
        folder / "SHA256SUMS",
        *(["--managed"] if managed else []),
        cwd=folder,
    )
    ensure(digest(wheel) == release["files"][wheel.name]["sha256"], "changed")
    return source, wheel, house


def window_capable(binding):
    """Built-in activation checks the deadline itself. External support must be pinned."""
    hook = binding.get("hook")
    if not hook:
        return True
    proof = binding.get("hookWindow")
    if not (
        isinstance(proof, dict)
        and set(proof) == {"schema", "sha256"}
        and type(proof["schema"]) is int
        and proof["schema"] == 2
        and isinstance(proof["sha256"], str)
        and re.fullmatch(r"[a-f0-9]{64}", proof["sha256"])
    ):
        return False
    try:
        return bool(trusted(hook).st_mode & stat.S_IXUSR) and digest(Path(hook)) == proof["sha256"]
    except (OSError, ValueError):
        return False


def external(hook, folder, release, job_id, *, switch_by=None, proof=None):
    """A trusted host binding owns its own locks, backup, activation and rollback."""
    ensure(trusted(hook).st_mode & stat.S_IXUSR, "protected")
    data = dict(
        schema=1,
        op="activate",
        current=__version__,
        version=release["version"],
        expected=feed.fingerprint(release),
        id=job_id,
        directory=str(folder),
        hashes={name: r["sha256"] for name, r in release["files"].items()},
    )
    if switch_by is not None:
        ensure(type(switch_by) is int and switch_by > 0, "invalid")
        ensure(window_capable(dict(hook=hook, hookWindow=proof)), "window_unsupported")
        if time.time() >= switch_by:
            return "window"
        data.update(schema=2, switchBy=switch_by)
    output = run(hook, data=encode(data), timeout=780)
    ensure(len(output) <= 4096, "review")
    result = json.loads(output, object_pairs_hook=unique)
    if switch_by is not None:
        ensure(
            type(result) is dict
            and type(result.get("schema")) is int
            and result["schema"] == 2
            and type(result.get("switchBy")) is int
            and result["switchBy"] == switch_by
            and result.get("id") == job_id
            and result.get("version") == release["version"],
            "review",
        )
        if result.get("ok") is False:
            ensure(
                set(result) == {"schema", "id", "version", "switchBy", "ok", "activated", "reason"}
                and result["activated"] is False
                and result["reason"] in ("window", "busy"),
                "review",
            )
            return result["reason"]
        ensure(
            set(result)
            == {"schema", "id", "version", "switchBy", "ok", "healthy", "backupVerified"},
            "review",
        )
    ensure(
        type(result) is dict
        and result.get("id") == job_id
        and result.get("ok") is True
        and result.get("version") == release["version"]
        and result.get("healthy") is True
        and result.get("backupVerified") is True,
        "review",
    )


def package_link(path, expected):
    trusted(path.parent, directory=True)
    ensure(path.is_symlink() and path.resolve(strict=True) == expected, "changed")
    trusted(expected, directory=True)


def flip(path, before, after):
    package_link(path, before)
    trusted(after, directory=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as scratch:
        temp = Path(scratch) / "candidate"
        temp.symlink_to(after)
        os.replace(temp, path)
        sync(path.parent)


def web_hash(root):
    trusted(root, directory=True)
    entries = {}
    for path in root.rglob("*"):
        if path.is_dir():
            trusted(path, directory=True)
            continue
        trusted(path)
        name = path.relative_to(root).as_posix()
        ensure(re.fullmatch(r"(?:internal|public)/[a-z-]+\.(?:html|css|js)", name), "changed")
        entries[name] = digest(path)
    ensure(len(entries) == CONTRACT["assets"], "changed")
    return feed.fingerprint(entries)


def snapshot(cfg, folder):
    from .managed.stack_adapter import save_data, validate_data, schema

    p = cfg.paths
    folder.mkdir(mode=0o700)
    items = {
        "config": cfg.source,
        "admins": p.roster,
        "registry": p.registry,
        "ops-proof": p.ops_proof,
        "portal-proof": p.portal_proof,
        "members": p.key_meta,
    }
    jobs = Path(p.jobs)
    for name in ("clocks.json", "job.json", "prices.json"):
        items[name] = jobs / name
    for name, raw in items.items():
        src = Path(raw)
        if not os.path.lexists(src) and name in (
            "members",
            "clocks.json",
            "job.json",
            "prices.json",
        ):
            continue
        trusted(src)
        target = folder / name
        shutil.copyfile(src, target)
        ensure(digest(src) == digest(target), "no_backup")
    for src in (Path(p.database), jobs / "maintenance.sqlite3"):
        if src.parent == jobs and not src.exists():
            continue
        trusted(src)
        target = folder / src.name
        ensure(not target.exists(), "protected")
        save_data(src, target)
        ensure(validate_data(target, schema(src)), "no_backup")
    atomic(folder / "manifest.json", encode({p.name: digest(p) for p in folder.iterdir()}))


def ready(site, version):
    from .managed.first_install import check_portal

    check_portal(site)
    conn = http.client.HTTPConnection("127.0.0.1", site.port, timeout=3)
    try:
        conn.request("GET", "/healthz")
        response = conn.getresponse()
        raw = read_reply(response, 1024)
        ensure(len(raw) <= 1024, "unhealthy")
        data = json.loads(raw, object_pairs_hook=unique)
        ensure(
            response.status == 200
            and isinstance(data, dict)
            and data.get("ok") is True
            and data.get("service") == "cpa-deck-managed"
            and data.get("version") == version,
            "unhealthy",
        )
    finally:
        conn.close()


def activate_managed(cfg, folder, old, new, staged_web, authorize, before_stop=None):
    from .managed import lifecycle

    unit = cfg.site.unit + ".service"
    live = ROOT / "managed-current"
    previous = staged_web.parent / "previous"
    expected = web_hash(WEB)
    candidate = web_hash(staged_web)
    package_link(live, old)
    lifecycle.idle()
    authorize()
    if before_stop:
        before_stop()
    moved = switched = published = False
    try:
        run("systemctl", "stop", unit)
        lifecycle.idle()
        snapshot(cfg, folder / "state")
        authorize()
        ensure(web_hash(WEB) == expected, "changed")
        os.rename(WEB, previous)
        moved = True
        os.rename(staged_web, WEB)
        published = True
        flip(live, old, new)
        switched = True
        run("systemctl", "start", unit)
        run("systemctl", "is-active", "--quiet", unit)
        ready(cfg.site, new.name)
        ensure(web_hash(WEB) == candidate, "changed")
        package_link(live, new)
    except BaseException:
        try:
            if switched:
                run("systemctl", "stop", unit)
            if published:
                # The pointer rename can succeed before flip() fails to sync the
                # directory. Only undo our own switch, never overwrite a third target.
                try:
                    package_link(live, old)
                except Rejected:
                    flip(live, new, old)
                ensure(web_hash(WEB) == candidate, "review")
                os.rename(WEB, staged_web)
            if moved:
                os.rename(previous, WEB)
            run("systemctl", "reset-failed", unit)
            run("systemctl", "start", unit)
            run("systemctl", "is-active", "--quiet", unit)
            ready(cfg.site, old.name)
            ensure(web_hash(WEB) == expected, "review")
            package_link(live, old)
        except Exception:
            raise Rejected("review") from None
        raise Rejected("restored") from None


@contextmanager
def upgrade_lock():
    import fcntl

    with open("/run/cpa-deck-upgrade.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Rejected("busy") from None
        yield


def builtin(binding, cfg, folder, prepared, release, authorize, *, before_stop=None):
    source, wheel, house = prepared
    managed = binding["profile"] == "managed"
    number = release["version"]
    releases = ROOT / ("managed-releases" if managed else "releases")
    old, new = releases / __version__, releases / number
    link = ROOT / ("managed-current" if managed else "current")
    unit = "cpa-deck-managed.service" if managed else "cpa-deck.service"
    package_link(link, old)
    if managed:
        ensure(
            cfg.site.unit + ".service" == unit
            and Path(cfg.paths.internal_root) == WEB / "internal"
            and Path(cfg.paths.public_root) == WEB / "public",
            "incompatible",
        )
    for path in (SYSTEM / unit, old / unit, source / "deploy" / unit):
        trusted(path)
    ensure(
        digest(SYSTEM / unit) == digest(old / unit) == digest(source / "deploy" / unit),
        "incompatible",
    )
    ensure(not os.path.lexists(new), "review")
    authorize()
    run(
        "bash",
        source / "deploy/stage.sh",
        wheel,
        house,
        *(["--managed"] if managed else []),
        cwd=folder,
        timeout=600,
    )
    trusted(new, directory=True)
    ensure(digest(new / unit) == digest(old / unit), "changed")
    package_link(link, old)
    authorize()
    if not managed:
        run("bash", source / "deploy/activate.sh", number, cwd=folder, timeout=240)
        package_link(link, new)
        return
    with upgrade_lock():
        run(
            new / "bin/python",
            "-I",
            "-B",
            "-m",
            "cpa_deck.managed",
            "--config",
            cfg.source,
            "check",
        )
        ensure(web_hash(WEB) == binding["webHash"], "changed")
        root = WEB.parent / (".cpa-deck-" + folder.name)
        root.mkdir(mode=0o700)
        preview = root / "next"
        run(
            new / "bin/python",
            "-I",
            "-B",
            source / "tools/export_ui.py",
            "--output",
            preview,
            "--timezone",
            cfg.site.timezone,
            cwd=folder,
        )
        for path in (preview, *preview.rglob("*")):
            trusted(path, directory=path.is_dir())
            path.chmod(0o755 if path.is_dir() else 0o644)
        activate_managed(cfg, folder, old, new, preview, authorize, before_stop)
        return web_hash(WEB)
