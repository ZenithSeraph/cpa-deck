"""Local release catalog and recovery adapter for Deck's own first-run layout."""

from contextlib import closing
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time

from . import settings, component_feed
from .daily import newer
from .link_adapter import switch
from .maintenance import Rejected, VERSION, encode, ensure, unique
from .recovery import Store, digest, sync, walk
from .settings import trusted


CATALOG_DIR = Path("/etc/cpa-deck")


def checksum(value):
    return sha256(encode(value)).hexdigest()


def database(path):
    # Never open a link, a non-regular file, or a companion owned by another database.
    ensure(path.is_absolute() and path.resolve(strict=True) == path, "protected")
    for suffix in ("", "-wal", "-shm", "-journal"):
        item = Path(str(path) + suffix)
        if suffix and not os.path.lexists(item):
            continue
        info = item.lstat()
        ensure(item.is_file() and not item.is_symlink() and info.st_nlink == 1, "protected")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA query_only=ON")
    return db


def schema(path):
    with closing(database(path)) as db:
        definitions = db.execute("SELECT name,sql FROM sqlite_master ORDER BY type,name").fetchall()
        ensure(definitions, "no_backup")
        return checksum([definitions, db.execute("PRAGMA user_version").fetchone()])


def save_data(source, target):
    deadline = time.monotonic() + 90

    def progress(*_):
        ensure(time.monotonic() < deadline, "busy")

    with closing(database(source)) as db, closing(sqlite3.connect(target)) as output:
        db.backup(output, pages=1024, progress=progress)
        output.execute("PRAGMA journal_mode=DELETE")


def validate_data(path, signature):
    with closing(database(path)) as db:
        return (
            db.execute("PRAGMA quick_check").fetchall() == [("ok",)] and schema(path) == signature
        )


def verify_keeper(path, record):
    """Verify a Docker save archive without loading images or extracting file paths."""
    try:
        with tarfile.open(path, "r:*") as archive:
            _verify_keeper_export(archive, record)
    except (
        OSError,
        tarfile.TarError,
        EOFError,
        LookupError,
        ValueError,
        TypeError,
        AttributeError,
        Rejected,
    ):
        raise Rejected("no_backup") from None


def _verify_keeper_export(archive, record):
    def read(name):
        entry = archive.getmember(name)
        ensure(entry.isfile() and 0 < entry.size < 1048576, "no_backup")
        return archive.extractfile(entry).read()

    exports = json.loads(read("manifest.json"), object_pairs_hook=unique)
    ensure(len(exports) == 1, "no_backup")
    config = read(exports[0]["Config"])
    layers = exports[0]["Layers"]
    expected = record.get("image_config", record["sha256"])
    ensure(sha256(config).hexdigest() == expected, "no_backup")
    ensure(layers and all(archive.getmember(n).isfile() for n in layers), "no_backup")
    if "image_config" in record:
        # With the containerd store the pinned local ID names the platform
        # manifest. Require that exact manifest and its config in the archive.
        raw = read("blobs/sha256/" + record["sha256"])
        ensure(sha256(raw).hexdigest() == record["sha256"], "no_backup")
        manifest = json.loads(raw, object_pairs_hook=unique)
        platform = json.loads(config)
        ensure(
            manifest["schemaVersion"] == 2
            and manifest["config"]["digest"] == "sha256:" + expected
            and exports[0]["Config"] == "blobs/sha256/" + expected
            and platform["os"] == "linux"
            and platform["architecture"] == "amd64"
            and all(re.fullmatch(r"blobs/sha256/[a-f0-9]{64}", n) for n in layers)
            and layers == ["blobs/" + d["digest"].replace(":", "/") for d in manifest["layers"]],
            "no_backup",
        )
        for name in layers:
            with archive.extractfile(name) as content:
                ensure(
                    file_digest(content, "sha256").hexdigest() == name.split("/")[-1],
                    "no_backup",
                )


def swap_compose(path, previous, updated):
    trusted(path, private=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        draft = Path(tmp.name)
        try:
            tmp.write(encode(updated) + b"\n")
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            ensure(json.loads(path.read_bytes(), object_pairs_hook=unique) == previous, "changed")
            os.replace(draft, path)
            sync(path.parent)
        finally:
            draft.unlink(missing_ok=True)


def swap_plugin(live, previous, artifact, expected):
    """Install a validated program only. Never move or restore a live ledger."""
    trusted(live, private=True)
    trusted(artifact)
    with tempfile.NamedTemporaryFile(dir=live.parent, delete=False) as tmp:
        draft = Path(tmp.name)
        try:
            with artifact.open("rb") as src:
                shutil.copyfileobj(src, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            ensure(digest(draft) == expected and digest(live) == previous, "changed")
            os.replace(draft, live)
            sync(live.parent)
        finally:
            draft.unlink(missing_ok=True)


def probe_plugin(pool, artifact, version):
    from .ledger_probe import probe

    try:
        probe(pool.slug, artifact, version)
    except Exception:
        raise Rejected("incompatible") from None


def path_hashes(files):
    return {key: digest(path) for key, path in files.items()}


class Target:
    def __init__(self, component, selected, catalog, store, service):
        self.service = service
        self.component = component
        self.pools = selected
        self.scope = "all" if component == "cpa" else selected[0].slug
        self.key = component + "/" + self.scope
        self.store = store
        self.meta = store.catalog["targets"].get(self.key, {})
        self.mapping = {p.slug: p.port for p in selected}
        self.p = selected[0]
        self.versions = catalog["versions"]
        self.online = catalog.get("channel") == "github"
        self.offer = component_feed.selected(catalog, self.scope) if self.online else {}
        self.candidate = (
            self.offer.get("version", "") if self.online else catalog.get("candidate", "")
        )
        self.switchable = component != "billing" or catalog.get("verified_switch") is True
        self.link = Path(service.P.cpa_binary)
        self.db = None
        self.files = {}
        self.artifacts = {}
        self.ids = {}
        for version, record in self.versions.items():
            ensure(
                re.fullmatch(VERSION, version) and re.fullmatch("[a-f0-9]{64}", record["sha256"])
            )
            self.ids[version] = record["sha256"]
            if component == "cpa":
                path = Path(record["file"])
                ensure(
                    path.parent == self.link.parent and path.name.startswith(self.link.name + "-")
                )
                self.artifacts[version] = path
            elif component == "keeper":
                ensure(re.fullmatch("[a-f0-9]{64}", record.get("image_config", record["sha256"])))
                self.artifacts[version] = "sha256:" + record["sha256"]
        ensure(len(set(self.ids.values())) == len(self.ids))
        ensure(self.online or not self.candidate or self.candidate in self.versions)
        if component == "cpa":
            trusted(self.link.parent, directory=True)
            ensure(len(set(self.artifacts.values())) == len(self.artifacts))
            live = self.link.readlink()
            ensure(live in self.artifacts.values() and trusted(live).st_mode & 0o100, "changed")
            for pool in selected:
                self.files.update(
                    {
                        pool.slug + "/config.yaml": pool.config / "config.yaml",
                        pool.slug + "/management.html": pool.page,
                        **{pool.slug + "/" + unit.name: unit for unit in pool.units},
                    }
                )
        elif component == "keeper":
            trusted(self.p.compose, private=True)
            actual = json.loads(self.p.compose.read_bytes(), object_pairs_hook=unique)
            live = actual["services"]["keeper"]["image"]
            ensure(service._compose(self.p, live) == actual, "changed")
            self.files = {"compose.yaml": self.p.compose, "keeper.env": self.p.keeper / ".env"}
            self.db = self.p.keeper / "data/app.db"
        else:
            ensure(component == "billing" and (self.switchable or not self.candidate))
            trusted(self.p.binary)
            self.artifacts = self.ids.copy()
            live = digest(self.p.binary)
            self.files = {"plugin": self.p.binary}
            self.db = self.p.ledger
        self.version = next(v for v, value in self.artifacts.items() if value == live)
        self.identity = self.ids[self.version]
        self.rollback = self.meta.get("rollback", "")
        self.old = store.inspect(self.key, self.rollback, full=False) if self.rollback else {}
        # Other pools can check and cache the same release without invalidating a
        # reviewed decision. Bind only this pool's live and rollback artifacts.
        self.catalog = (
            dict(
                channel="github",
                offer=self.offer,
                switchable=self.switchable,
                active=self.versions[self.version],
                rollback=self.versions.get(self.old.get("version")),
            )
            if self.online
            else catalog
        )

    def plugin_file(self, version, point=""):
        ensure(
            self.switchable and re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,8}){2}", version),
            "incompatible",
        )
        if point:
            source = self.store.inspect(self.key, point)
            ensure(
                source["version"] == version and source["identity"] == self.ids[version],
                "no_backup",
            )
            path = self.store.root / point / "plugin"
        else:
            path = Path(self.versions[version].get("file", ""))
            ensure(path == CATALOG_DIR / f"billing-{version}.so", "protected")
        trusted(path)
        ensure(digest(path) == self.ids[version], "changed")
        return path

    def program(self, version):
        value = self.artifacts[version]
        if self.component == "cpa":
            ensure(trusted(value).st_mode & 0o100 and digest(value) == self.ids[version], "changed")
        elif self.component == "keeper":
            ensure(
                self.service._run("docker", "image", "inspect", "--format", "{{.Id}}", value)
                == value,
                "unavailable",
            )
        elif version != self.version:
            return self.plugin_file(version)
        else:
            ensure(digest(self.p.binary) == value, "changed")
        return value

    def healthy(self, version):
        if self.component == "keeper":
            live = self.service._run(
                "docker", "inspect", "--format", "{{.Image}} {{.State.Running}}", self.p.keeper.name
            )
            config = self.versions[version].get("image_config", self.ids[version])
            return live in (self.artifacts[version] + " true", "sha256:" + config + " true")
        for pool in self.pools:
            pid = self.service._run("systemctl", "show", "-p", "MainPID", "--value", pool.names[0])
            if not pid.isdigit() or not int(pid):
                return False
            if (
                self.component == "cpa"
                and (Path("/proc") / pid / "exe").readlink() != self.artifacts[version]
            ):
                return False
        return True

    def rollback_issue(self):
        """Explain the first failed status check without starting a compatibility probe."""
        if not self.old:
            return "no_target"
        if not self.switchable:
            return "unverified"
        if self.meta.get("successor") != self.identity:
            return "identity"
        if self.old["pools"] != self.mapping:
            return "scope"
        version = self.old["version"]
        if version not in self.ids:
            return "materials"
        if self.ids[version] != self.old["identity"]:
            return "image" if self.component == "keeper" else "identity"
        try:
            if not newer(version, self.version):
                return "version"
        except Rejected:
            return "version"
        if self.db and self.old["objects"]["schema"] != self.schemas():
            return "schema"
        return ""

    def status(self):
        healthy = self.healthy(self.version)
        reason = "" if healthy else "unhealthy"
        actions = ["check", "backup"] if healthy else []
        offer = self.candidate if self.candidate != self.version else ""
        if healthy and offer:
            try:
                if newer(self.version, offer):
                    actions.append("upgrade")
                else:
                    offer = ""
            except Rejected:
                reason = "candidate_incompatible"
        issue = self.rollback_issue()
        if not issue:
            actions.append("rollback")
        elif self.old and not reason:
            reason = "incompatible"
        if self.meta.get("pending"):
            actions, reason, issue = [], "review", ""
        latest = self.store.summary(self.key)
        point = self.old or latest
        return dict(
            component=self.component,
            scope=self.scope,
            current=self.version,
            candidate=offer,
            healthy=healthy,
            actions=actions,
            reason=reason,
            revision=checksum(
                [self.mapping, self.catalog, self.meta, self.version, actions, issue]
            ),
            **({"rollbackReason": issue} if issue else {}),
            **({"candidateDigest": checksum(self.offer)} if self.offer and offer else {}),
            automatic=self.switchable,
            timeGuard=True,
            snapshots=True,
            point=self.rollback or self.meta.get("latest", ""),
            pointVersion=point.get("version", ""),
            backupAt=point.get("created", 0),
            **({"latest": latest} if latest else {}),
        )

    def schemas(self):
        if self.db:
            return schema(self.db)
        return checksum({pool.slug: schema(pool.ledger) for pool in self.pools})

    def snapshot_files(self):
        files = self.files.copy()
        for path in files.values():
            trusted(path)
        if self.component == "cpa":
            for pool in self.pools:
                folder = pool.data / "auths"
                trusted(folder, directory=True)
                for path, size in walk(folder):
                    if size is not None:
                        trusted(path)
                        files[pool.slug + "/auths/" + path.relative_to(folder).as_posix()] = path
        return files

    def state(self, *, include_database=True):
        state = dict(files=checksum(path_hashes(self.snapshot_files())), schema=self.schemas())
        if self.component == "billing" and self.switchable:
            settings_file = self.p.config / "config.yaml"
            trusted(settings_file)
            state["config"] = digest(settings_file)
        if self.db and include_database:
            # Include uncheckpointed writes, not only size and mtime.
            wal = Path(str(self.db) + "-wal")
            state["database"] = checksum([digest(self.db), digest(wal) if wal.exists() else None])
        return state

    def create(self, folder):
        for name, path in self.snapshot_files().items():
            dest = folder / name
            dest.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            shutil.copyfile(path, dest)
        if self.component == "cpa":
            shutil.copyfile(self.program(self.version), folder / "program")
        elif self.component == "keeper":
            self.service._run(
                "docker",
                "image",
                "save",
                "--output",
                str(folder / "keeper.tar"),
                self.program(self.version),
            )
        if self.db:
            save_data(self.db, folder / "data.db")

    def verify(self, folder):
        files = self.snapshot_files()
        if path_hashes({name: folder / name for name in files}) != path_hashes(files):
            return False
        if self.component == "cpa":
            return digest(folder / "program") == self.identity
        if self.component == "keeper":
            verify_keeper(folder / "keeper.tar", self.versions[self.version])
        return validate_data(folder / "data.db", self.schemas())

    def compatible(self, obj, current=None):
        if current is None:
            current = self.state(include_database=False)
        ensure(
            obj["pools"] == self.mapping and obj["objects"]["schema"] == current["schema"],
            "incompatible",
        )
        if self.component == "keeper":
            archived = self.store.root / obj["id"]
            ensure(digest(archived / "keeper.env") == digest(self.files["keeper.env"]), "changed")
        elif self.component == "cpa":
            ensure(obj["objects"]["files"] == current["files"], "changed")
        elif self.component == "billing":
            ensure(obj["objects"].get("config") == current.get("config"), "changed")

    def check_plugin(self, version, point, baseline):
        probe_plugin(self.p, self.plugin_file(version, point), version)
        ensure(self.state() == baseline, "changed")

    def change(self, before, version, point=""):
        if self.component == "billing":
            artifact = self.plugin_file(version, point)
            swap_plugin(self.p.binary, self.ids[before], artifact, self.ids[version])
            return
        old, new = self.program(before), self.program(version)
        if self.component == "cpa":
            switch(self.link, old, new)
        else:
            swap_compose(
                self.p.compose,
                self.service._compose(self.p, old),
                self.service._compose(self.p, new),
            )

    def activate(self, version):
        if self.component in ("cpa", "billing"):
            self.service._run("systemctl", "restart", *(pool.names[0] for pool in self.pools))
        else:
            self.service._run(
                "docker",
                "compose",
                "-f",
                str(self.p.compose),
                "up",
                "-d",
                "--no-build",
                "--pull",
                "never",
                "keeper",
            )
        for pool in self.pools:
            if self.component == "billing":
                self.service.verify_pool(pool, expected_billing=(version, self.ids[version]))
                ensure(digest(pool.binary) == self.ids[version], "changed")
            else:
                self.service.verify_pool(pool)
        ensure(self.healthy(version), "unhealthy")

    def run(self, request):
        item = self.status()
        action = request["action"]
        ensure(request["expected"] == item["revision"], "changed")
        ensure(
            action in item["actions"],
            "incompatible"
            if action == "rollback" and item["reason"] == "incompatible"
            else "changed",
        )
        ensure(request["point"] == (self.rollback if action == "rollback" else ""), "changed")
        current = self.program(self.version)
        if action == "check":
            if "upgrade" in item["actions"] and not self.online:
                self.program(self.candidate)
            return
        if action == "upgrade":
            for pool in self.pools:
                self.service.verify_pool(pool)
        source = self.rollback if action == "rollback" else ""
        origin = self.store.inspect(self.key, source) if source else None
        probe_state = self.state() if self.component == "billing" and action != "backup" else None
        if origin:
            self.compatible(origin, probe_state)
        target = self.old["version"] if source else self.candidate
        if action != "backup":
            if self.component == "billing":
                # Require the same schema and a matching loaded version on an isolated copy.
                self.check_plugin(target, source, probe_state)
            else:
                self.program(target)
        estimate = sum(p.stat().st_size for p in self.snapshot_files().values())
        if self.db:
            estimate += self.db.stat().st_size
            wal = Path(str(self.db) + "-wal")
            if os.path.lexists(wal):
                estimate += wal.lstat().st_size
        if self.component == "cpa":
            estimate += current.stat().st_size
        if self.component == "keeper":
            estimate += int(
                self.service._run("docker", "image", "inspect", "--format", "{{.Size}}", current)
            )
        check_time(request)
        pid = self.store.capture(
            self.key,
            self.version,
            self.identity,
            self.mapping,
            self.state,
            self.create,
            self.verify,
            estimate=estimate,
            switching=action != "backup",
        )
        if action == "backup":
            return
        obj = self.store.inspect(self.key, pid)
        snapshot = self.state()
        ensure(obj["objects"] == snapshot, "changed")
        # A change before capture can be present in a perfectly valid new
        # backup but absent from the rollback or plugin preflight above.
        if origin:
            self.compatible(origin, snapshot)
        if probe_state is not None:
            ensure(probe_state == snapshot, "changed")
        check_time(request)
        self.store.begin(self.key, pid, source)
        self.change(self.version, target, source)
        try:
            self.activate(target)
        except Exception:
            # A schema change or a modified account prevents blind automatic recovery.
            restore = self.store.inspect(self.key, pid)
            if self.component == "billing":
                baseline = self.state()
                self.compatible(restore, baseline)
                self.check_plugin(self.version, pid, baseline)
            else:
                self.compatible(restore)
            self.change(target, self.version, pid)
            self.activate(self.version)
            self.store.finish(self.key, pid)
            raise
        self.store.finish(self.key, pid, self.ids[target])


def check_time(request):
    if "switchBy" in request:
        ensure(request["action"] == "upgrade" and type(request["switchBy"]) is int, "invalid")
        ensure(time.time() < request["switchBy"], "window")


def dispatch(cfg, request, catalog, store, service, pools):
    ensure(
        type(request["schema"]) is int
        and request["schema"] == 1
        and request["pools"] == [p.slug for p in pools]
        and pools
    )
    targets = {("cpa", "all"): pools}
    for pool in pools:
        for component in ("keeper", "billing"):
            targets[component, pool.slug] = [pool]

    def get(key):
        return Target(key[0], targets[key], catalog[key[0]], store, service)

    if request["op"] == "status":
        ensure(set(request) == {"schema", "op", "pools"})
        items = []
        for key in targets:
            try:
                items.append(get(key).status())
            except Exception:
                items.append(
                    dict(
                        component=key[0],
                        scope=key[1],
                        healthy=False,
                        actions=[],
                        reason="unavailable",
                        revision="0" * 64,
                        current="",
                        candidate="",
                        point="",
                        pointVersion="",
                        backupAt=0,
                    )
                )
        return dict(schema=1, items=items)
    ensure(
        request["op"] == "run"
        and set(request) - {"switchBy"}
        == {"schema", "op", "pools", "component", "scope", "action", "expected", "point", "id"}
        and re.fullmatch("[a-f0-9]{32}", request["id"])
    )
    with store.writer():
        check_time(request)
        name, scope = request["component"], request["scope"]
        target = get((name, scope))
        if target.online and request["action"] in ("check", "upgrade"):
            before = target.status()
            ensure(
                request["expected"] == before["revision"]
                and not request["point"]
                and request["action"] in before["actions"],
                "changed",
            )
            config = catalog[name]
            if request["action"] == "check":
                try:
                    target.run(request)
                    replacement = component_feed.checked(config, name, scope)
                except Exception:
                    # Invalidate only this scope's stale offer. Independent backups
                    # and the other pools' checks must remain available.
                    offers = dict(config.get("offers", {}))
                    if offers.pop(scope, None) is not None:
                        cleared = dict(config, offers=offers)
                        swap_compose(
                            CATALOG_DIR / "releases.json", catalog, {**catalog, name: cleared}
                        )
                        catalog[name] = cleared
                    raise
            else:
                record = component_feed.prepare(target, CATALOG_DIR)
                replacement = dict(
                    config, versions={**config["versions"], target.candidate: record}
                )
            next_catalog = {**catalog, name: replacement}
            swap_compose(CATALOG_DIR / "releases.json", catalog, next_catalog)
            catalog[name] = replacement
            if request["action"] == "upgrade":
                get((name, scope)).run(request)
        else:
            target.run(request)
    return dict(schema=1, ok=True, reason="")


def main():
    os.umask(0o077)
    os.environ.clear()
    os.environ.update(
        PATH="/usr/sbin:/usr/bin:/sbin:/bin",
        LANG="C.UTF-8",
        HOME="/root",
        DOCKER_HOST="unix:///var/run/docker.sock",
    )
    try:
        cfg = settings.load("/etc/cpa-deck/managed.toml")
        settings.activate(cfg)
        from . import pool_registry, pool_service

        path = CATALOG_DIR / "releases.json"
        trusted(path, private=True)
        catalog = json.loads(path.read_bytes(), object_pairs_hook=unique)
        store = Store(Path(cfg.paths.backups) / "components", **catalog.get("retention", {}))
        pools = [pool_service._Pool(p) for p in pool_registry.active_pools()]
        payload = sys.stdin.buffer.read(16385)
        ensure(len(payload) <= 16384)
        result = dispatch(
            cfg, json.loads(payload, object_pairs_hook=unique), catalog, store, pool_service, pools
        )
    except Exception as exc:
        result = dict(
            schema=1, ok=False, reason=str(exc) if isinstance(exc, Rejected) else "failed"
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
