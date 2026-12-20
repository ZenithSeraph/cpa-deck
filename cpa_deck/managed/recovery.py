"""Component recovery points. Only indexed, byte-verified files in a private store can expire."""

from contextlib import contextmanager, suppress
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import tempfile
import time

from .maintenance import VERSION, Rejected, encode, ensure, unique
from .settings import trusted

MANIFEST = ".deck-manifest.json"
INDEX = "deck-points.json"
HEX = r"[0-9a-f]{64}"
TARGET = r"cpa/all|(?:keeper|billing)/[a-z][a-z0-9]{1,19}"


def digest(file):
    with file.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def sync(folder):
    if os.name == "posix":
        fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


@contextmanager
def locked(folder):
    import fcntl

    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Rejected("busy") from None
        yield
    finally:
        os.close(fd)


def walk(root):
    device = root.lstat().st_dev

    def visit(folder):
        for path in sorted(folder.iterdir()):
            info = path.lstat()
            ensure(info.st_dev == device and not path.is_mount(), "protected")
            if stat.S_ISDIR(info.st_mode):
                yield from visit(path)
                yield path, None
            else:
                ensure(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "protected")
                yield path, info.st_size

    yield from visit(root)


def inventory(folder, flush=False):
    files = {}
    for path, size in walk(folder):
        if path == folder / MANIFEST:
            continue
        if flush and os.name == "posix":
            if size is None:
                sync(path)
            else:
                with path.open("rb") as f:
                    os.fsync(f.fileno())
        files[path.relative_to(folder).as_posix()] = None if size is None else [size, digest(path)]
    ensure(any(v and v[0] for v in files.values()), "no_backup")
    return files


def _remove_verified(root, files):
    # Only names in the just-verified manifest. Never sweep a directory tree.
    for rel in sorted(files, key=lambda v: v.count("/"), reverse=True):
        path = root / rel
        if files[rel] is None:
            path.rmdir()
        else:
            path.unlink()
    (root / MANIFEST).unlink()
    root.rmdir()


def fingerprint(state):
    ensure(type(state) is dict and 1 <= len(state) <= 32, "no_backup")
    for name, value in state.items():
        ensure(
            re.fullmatch("[a-z][a-z0-9_-]{0,39}", name) and re.fullmatch(HEX, value), "no_backup"
        )
    return dict(state)


class Store:
    """One root shared by these components only. Call writers under both maintenance locks."""

    def __init__(
        self, directory, keep=3, limit_bytes=5 << 30, free_bytes=1 << 30, reuse_seconds=21600
    ):
        self.root = Path(directory)
        trusted(self.root, directory=True, private=True)
        ensure(all(type(n) is int for n in (keep, limit_bytes, free_bytes, reuse_seconds)))
        ensure(
            1 <= keep <= 100 and limit_bytes > 0 and free_bytes >= 0 and 0 <= reuse_seconds <= 86400
        )
        self.keep, self.limit, self.free, self.reuse = keep, limit_bytes, free_bytes, reuse_seconds
        self.index = self.root / INDEX
        self.writing = False
        self.read()

    def read(self):
        if not os.path.lexists(self.index):
            self.catalog = dict(schema=1, serial=0, points={}, targets={})
            return
        trusted(self.index, private=True)
        obj = json.loads(self.index.read_bytes(), object_pairs_hook=unique)
        ensure(obj["schema"] == 1 and type(obj["serial"]) is int, "protected")
        for pid, entry in obj["points"].items():
            ensure(
                re.fullmatch("[a-f0-9]{32}", pid) and re.fullmatch(HEX, entry["hash"]), "protected"
            )
            ensure(
                entry["target"] in obj["targets"]
                and type(entry["serial"]) is int
                and 0 < entry["serial"] <= obj["serial"],
                "protected",
            )
        for key, item in obj["targets"].items():
            ensure(re.fullmatch(TARGET, key) and item["latest"], "protected")
            for pid in [item["latest"], item.get("rollback"), *item.get("pending", [])]:
                if pid:
                    ensure(obj["points"][pid]["target"] == key, "protected")
        self.catalog = obj

    @contextmanager
    def writer(self):
        ensure(not self.writing, "busy")
        with locked(self.root):
            self.read()
            self.writing = True
            try:
                yield self
            finally:
                self.writing = False

    def commit(self, data):
        ensure(self.writing, "busy")
        data["serial"] += 1
        with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as out:
            path = Path(out.name)
            try:
                out.write(encode(data))
                out.flush()
                os.fsync(out.fileno())
                out.close()
                os.replace(path, self.index)
                self.catalog = data
                sync(self.root)
            finally:
                path.unlink(missing_ok=True)

    def inspect(self, key, pid, *, full=True):
        entry = self.catalog["points"][pid]
        ensure(entry["target"] == key, "protected")
        folder = self.root / pid
        trusted(folder, private=True, directory=True)
        ensure(not folder.is_mount(), "protected")
        manifest = folder / MANIFEST
        trusted(manifest)
        raw = manifest.read_bytes()
        ensure(sha256(raw).hexdigest() == entry["hash"], "no_backup")
        obj = json.loads(raw, object_pairs_hook=unique)
        ensure(
            obj["schema"] == 1
            and obj["target"] == key
            and obj["id"] == pid
            and obj["created"] == entry["created"],
            "protected",
        )
        if full:
            ensure(inventory(folder) == obj["files"], "no_backup")
        return obj

    def usage(self):
        return sum(size for path, size in walk(self.root) if size and path != self.index)

    def plan(self, used, targets, extra=None):
        """Plan against projected references. The entire batch must fit before publication."""
        points = self.catalog["points"]
        keep = set()
        counts = {}
        for key, info in targets.items():
            for pid in (info["latest"], info.get("rollback"), *info.get("pending", [])):
                if pid:
                    keep.add(pid)
            counts[key] = int(key == extra)
        candidates = []
        for pid, item in sorted(points.items(), key=lambda pair: pair[1]["serial"], reverse=True):
            key = item["target"]
            counts[key] += 1
            if pid not in keep:
                candidates.append((pid, key, counts[key] > self.keep))
        expired = []
        for pid, key, aged in reversed(candidates):
            if not aged and used <= self.limit:
                continue
            # Corrupt, unaccounted or pinned points are never scavenged.
            if targets[key].get("pending"):
                continue
            try:
                if key != extra:
                    self.inspect(key, targets[key]["latest"])
                obj = self.inspect(key, pid)
            except (OSError, ValueError, KeyError, Rejected):
                continue
            used -= (self.root / pid / MANIFEST).stat().st_size
            used -= sum(value[0] for value in obj["files"].values() if value)
            expired.append(pid)
        ensure(used <= self.limit, "capacity")
        return expired

    def expire(self, ids):
        ensure(self.writing, "busy")
        if not ids:
            return
        points = self.catalog["points"].copy()
        for pid in ids:
            item = points[pid]
            key = item["target"]
            info = self.catalog["targets"][key]
            ensure(
                pid not in [info["latest"], info.get("rollback"), *info.get("pending", [])],
                "protected",
            )
            self.inspect(key, info["latest"])
            manifest = self.inspect(key, pid)
            _remove_verified(self.root / pid, manifest["files"])
            del points[pid]
        self.commit(dict(self.catalog, points=points))

    def _undo_unpublished(self, folder, staged, raw, files, previous):
        """Under the writer lock, undo only our own failed rename-to-index handoff."""
        if self.catalog is not previous or not staged.st_ino:
            return
        actual = trusted(folder, private=True, directory=True)
        if not os.path.samestat(actual, staged) or folder.is_mount():
            return
        manifest = folder / MANIFEST
        if trusted(manifest).st_size != len(raw) or manifest.read_bytes() != raw:
            return
        if inventory(folder) != files:
            return
        # os.replace may have succeeded despite an exception. Prove the old
        # catalog is still authoritative, including an absent first index.
        try:
            trusted(self.index, private=True)
        except FileNotFoundError:
            if previous != dict(schema=1, serial=0, points={}, targets={}):
                return
        else:
            if self.index.read_bytes() != encode(previous):
                return
        _remove_verified(folder, files)
        sync(self.root)

    def capture(
        self,
        key,
        version,
        identity,
        pools,
        state,
        create,
        verify,
        *,
        estimate=0,
        purpose="recovery",
        switching=False,
    ):
        """Publish *only* a verified snapshot. state() must cover all mutable restore inputs."""
        ensure(self.writing and re.fullmatch(TARGET, key))
        ensure(re.fullmatch(VERSION, version) and re.fullmatch(HEX, identity))
        ensure(re.fullmatch("[a-z][a-z0-9_-]{0,31}", purpose))
        ensure(pools and type(estimate) is int and estimate >= 0)
        info = self.catalog["targets"].get(key, {})
        ensure(not info.get("pending"), "review")
        now = int(time.time())
        spec = dict(
            schema=1,
            target=key,
            version=version,
            identity=identity,
            pools=pools,
            purpose=purpose,
            objects=fingerprint(state()),
        )
        if self.reuse:
            matches = sorted(
                self.catalog["points"].items(), key=lambda kv: kv[1]["serial"], reverse=True
            )
            for pid, entry in matches:
                if entry["target"] != key or not 0 <= now - entry["created"] < self.reuse:
                    continue
                try:
                    obj = self.inspect(key, pid, full=False)
                    if not all(obj[k] == v for k, v in spec.items()):
                        continue
                    self.inspect(key, pid)
                except (KeyError, OSError, Rejected, ValueError):
                    continue
                folder = self.root / pid
                if not verify(folder):
                    continue
                self.inspect(key, pid)
                ensure(state() == spec["objects"], "changed")
                updated = dict(info, latest=pid, verifiedAt=int(time.time()), reused=True)
                targets = {**self.catalog["targets"], key: updated}
                expired = self.plan(self.usage(), targets)
                self.commit(dict(self.catalog, targets=targets))
                if not switching:
                    self.expire(expired)
                return pid
        # Stage on the same filesystem. Nothing is expired to finance an unverified replacement.
        ensure(
            estimate <= self.limit and shutil.disk_usage(self.root).free >= self.free + estimate,
            "capacity",
        )
        pid = secrets.token_hex(16)
        folder = self.root / pid
        ensure(not os.path.lexists(folder) and pid not in self.catalog["points"], "protected")
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            stage = Path(tmp)
            create(stage)
            ensure(not os.path.lexists(stage / MANIFEST), "protected")
            files = inventory(stage, flush=True)
            ensure(verify(stage) and inventory(stage) == files, "no_backup")
            ensure(state() == spec["objects"], "changed")
            raw = encode(dict(spec, id=pid, created=now, files=files))
            with (stage / MANIFEST).open("xb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            sync(stage)
            size = len(raw) + sum(v[0] for v in files.values() if v)
            ensure(
                size <= self.limit and shutil.disk_usage(self.root).free >= self.free, "capacity"
            )
            entry = dict(
                hash=sha256(raw).hexdigest(),
                created=now,
                target=key,
                serial=self.catalog["serial"] + 1,
                bytes=size,
            )
            updated = dict(info, latest=pid, verifiedAt=int(time.time()), reused=False)
            targets = {**self.catalog["targets"], key: updated}
            expired = self.plan(self.usage(), targets, key)
            staged, previous = stage.lstat(), self.catalog
            try:
                stage.rename(folder)
                sync(self.root)
                points = {**previous["points"], pid: entry}
                self.commit(dict(previous, targets=targets, points=points))
            except Exception:
                with suppress(OSError, ValueError, Rejected):
                    self._undo_unpublished(folder, staged, raw, files, previous)
                raise
        self.inspect(key, pid)
        if not switching:
            self.expire(expired)
        return pid

    def begin(self, key, point, source=""):
        info = self.catalog["targets"][key]
        ensure(not info.get("pending") and point == info["latest"], "review")
        ids = [point]
        if source:
            ensure(source == info.get("rollback"), "changed")
            ids.append(source)
        for pid in ids:
            self.inspect(key, pid)
        self.commit(
            dict(self.catalog, targets={**self.catalog["targets"], key: dict(info, pending=ids)})
        )

    def finish(self, key, point, successor=""):
        """Only after read-back. No successor means verified return to the original program."""
        info = dict(self.catalog["targets"][key])
        ensure(info.get("pending") and info["pending"][0] == point, "review")
        self.inspect(key, point)
        pending = info.pop("pending")
        if successor:
            ensure(re.fullmatch(HEX, successor))
            info.update(rollback=point if len(pending) == 1 else "", successor=successor)
        self.commit(dict(self.catalog, targets={**self.catalog["targets"], key: info}))
        if successor:
            self.expire(self.plan(self.usage(), self.catalog["targets"]))

    def summary(self, key):
        item = self.catalog["targets"].get(key)
        if not item:
            return {}
        point = self.inspect(key, item["latest"], full=False)
        return dict(
            version=point["version"],
            created=point["created"],
            verifiedAt=item["verifiedAt"],
            reused=item["reused"],
            bytes=self.catalog["points"][point["id"]]["bytes"],
        )
