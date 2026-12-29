"""Opt-in local adapter for pinned program files behind absolute symbolic links."""

from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib

from .maintenance import ENV, VERSION, Rejected, encode, ensure, numeric_version, unique
from .settings import trusted
from .recovery import Store, fingerprint


def digest(path):
    trusted(path)
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def switch(link, previous, target):
    trusted(link.parent, directory=True)
    trusted(target)
    ensure(link.readlink() == previous, "changed")
    pending = link.with_name(".deck-" + secrets.token_hex(12))
    pending.symlink_to(target)
    try:
        os.replace(pending, link)
    finally:
        pending.unlink(missing_ok=True)


class Component:
    def __init__(self, config, pools, store=None):
        self.config = config
        self.component = config["component"]
        self.scope = config["scope"]
        ensure(
            (self.component == "cpa" and self.scope == "all" and pools)
            or (self.component in ("keeper", "billing") and self.scope in pools)
        )
        self.pools = pools if self.component == "cpa" else [self.scope]
        self.link = Path(config["link"])
        self.state = Path(config["state"])
        self.hook = Path(config["hook"])
        trusted(self.link.parent, directory=True)
        trusted(self.state, directory=True, private=True)
        ensure(trusted(self.hook, private=True).st_mode & 0o100)
        self.versions = {}
        for version, artifact in config["versions"].items():
            ensure(
                re.fullmatch(VERSION, version) and re.fullmatch("[0-9a-f]{64}", artifact["sha256"])
            )
            path = Path(artifact["file"])
            trusted(path)
            ensure(path not in self.versions.values())
            self.versions[version] = path
        self.current = next(v for v, path in self.versions.items() if path == self.link.readlink())
        self.candidate = config.get("candidate", "")
        ensure(not self.candidate or self.candidate in self.versions)
        self.pointer = self.state / "latest.json"
        self.store = store
        self.key = f"{self.component}/{self.scope}"
        self.meta = {}
        self.point = {}
        if store:
            ensure(not os.path.lexists(self.pointer), "review")
            self.read_points()
        elif self.pointer.exists():
            trusted(self.pointer, private=True)
            self.point = json.loads(self.pointer.read_bytes(), object_pairs_hook=unique)
            ensure(
                re.fullmatch("[a-f0-9]{32}", self.point["id"])
                and self.point["version"] in self.versions
            )
            ensure([self.component, self.scope] == self.point["target"])

    def read_points(self):
        self.meta = self.store.catalog["targets"].get(self.key, {})
        pid = self.meta.get("rollback") or self.meta.get("latest")
        if pid:
            self.point = self.store.inspect(self.key, pid, full=False)

    def verify(self, version):
        path = self.versions[version]
        ensure(digest(path) == self.config["versions"][version]["sha256"], "changed")
        return path

    def event(self, phase, version, point=None):
        # The local operator owns the data compatibility and service health checks.
        # A hook sees exactly one target. It receives no browser input or command line.
        event = dict(
            phase=phase,
            component=self.component,
            scope=self.scope,
            pools=self.pools,
            version=version,
            file=str(self.versions[version]),
            point=str(point) if point else "",
        )
        return encode(event)

    def hook_ok(self, phase, version, point=None):
        result = subprocess.run(
            [str(self.hook)],
            input=self.event(phase, version, point),
            cwd="/",
            env=ENV,
            timeout=120,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return result.returncode == 0

    def rollback_issue(self, old):
        if not old or (self.store and self.meta.get("rollback") != self.point["id"]):
            return "no_target"
        if not self.store and old == self.current:
            return "no_target"
        if old not in self.versions:
            return "materials"
        if self.point["pools"] != self.pools:
            return "scope"
        versions = self.config["versions"]
        if self.store and self.meta.get("successor") != versions[self.current]["sha256"]:
            return "identity"
        if self.point["identity" if self.store else "sha256"] != versions[old]["sha256"]:
            return "identity"
        if old == self.current:
            return "version"
        # Custom hooks may know the order of their own labelled builds.
        # Do not let aliases or a newer numeric version stand in for an older one.
        before, after = numeric_version(old), numeric_version(self.current)
        if before and after and before >= after:
            return "version"
        root = self.store.root if self.store else self.state
        if not self.hook_ok("compatible", old, root / self.point["id"]):
            return "unverified"
        return ""

    def status(self):
        healthy = self.hook_ok("health", self.current)
        actions = ["check"]
        old = self.point.get("version", "")
        reason = "" if healthy else "unhealthy"
        if healthy:
            actions.append("backup")
            if self.candidate and self.candidate != self.current:
                if self.hook_ok("compatible", self.candidate):
                    actions.append("upgrade")
                else:
                    reason = "candidate_incompatible"
        issue = self.rollback_issue(old)
        if not issue:
            actions.append("rollback")
        elif not old and not reason:
            reason = "no_backup"
        elif issue != "no_target" and not reason:
            reason = "incompatible"
        extras = {}
        if self.store:
            if self.meta.get("pending"):
                actions, reason, issue = [], "review", ""
            if self.meta:
                extras["latest"] = self.store.summary(self.key)
            extras["snapshots"] = True
            extras["automatic"] = self.component in ("keeper", "cpa")
        if issue:
            extras["rollbackReason"] = issue
        revision = sha256(
            encode([self.config, self.pools, self.current, self.point, self.meta, actions, issue])
        ).hexdigest()
        return dict(
            **extras,
            component=self.component,
            scope=self.scope,
            current=self.current,
            candidate=self.candidate,
            revision=revision,
            healthy=healthy,
            actions=actions,
            point=self.point.get("id", ""),
            pointVersion=old,
            backupAt=self.point.get("created", 0),
            reason=reason,
        )

    def backup(self):
        program = self.verify(self.current)
        point_id = secrets.token_hex(16)
        folder = self.state / point_id
        folder.mkdir(mode=0o700)
        copy = folder / "program"
        with program.open("rb") as source, copy.open("xb") as out:
            shutil.copyfileobj(source, out)
            out.flush()
            os.fsync(out.fileno())
        expected = self.config["versions"][self.current]["sha256"]
        ensure(digest(copy) == expected, "no_backup")
        ensure(
            self.hook_ok("snapshot", self.current, folder)
            and self.hook_ok("verify", self.current, folder)
            and digest(copy) == expected,
            "no_backup",
        )
        record = dict(
            id=point_id,
            version=self.current,
            created=int(time.time()),
            target=[self.component, self.scope],
            pools=self.pools,
            sha256=expected,
        )
        with tempfile.NamedTemporaryFile(dir=self.state, delete=False) as f:
            f.write(encode(record))
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, self.pointer)
        return folder

    def live_state(self):
        # The local hook must fingerprint ALL restore inputs using a consistent view.
        with tempfile.TemporaryFile() as output:
            result = subprocess.run(
                [str(self.hook)],
                input=self.event("fingerprint", self.current),
                cwd="/",
                env=ENV,
                timeout=120,
                stdout=output,
                stderr=subprocess.DEVNULL,
            )
            ensure(result.returncode == 0 and output.tell() <= 4096, "no_backup")
            output.seek(0)
            report = fingerprint(json.loads(output.read(4096), object_pairs_hook=unique))
        ensure(set(report) == set(self.config["coverage"]) and "program" not in report, "no_backup")
        ensure(self.link.readlink() == self.verify(self.current), "changed")
        return report

    def protected(self, action, previous):
        store, key = self.store, self.key
        source = self.point["id"] if action == "rollback" else ""
        version = self.point["version"] if source else self.candidate
        identity = self.config["versions"][self.current]["sha256"]

        def snapshot(folder):
            copy = folder / "program"
            with previous.open("rb") as src, copy.open("xb") as out:
                shutil.copyfileobj(src, out)
            ensure(self.hook_ok("snapshot", self.current, folder), "no_backup")

        def validate(folder):
            return digest(folder / "program") == identity and self.hook_ok(
                "verify", self.current, folder
            )

        if source:
            store.inspect(key, source)
            ensure(self.hook_ok("verify", version, store.root / source), "no_backup")
        if action != "backup":
            target = self.verify(version)
        point = store.capture(
            key,
            self.current,
            identity,
            self.pools,
            self.live_state,
            snapshot,
            validate,
            estimate=previous.stat().st_size + self.config.get("snapshot_bytes", 0),
            switching=action != "backup",
        )
        if action == "backup":
            return
        folder = store.root / (source or point)
        ensure(self.hook_ok("compatible", version, folder), "incompatible")
        ensure(store.inspect(key, point)["objects"] == self.live_state(), "changed")
        ensure(self.verify(version) == target, "changed")
        store.begin(key, point, source)
        switch(self.link, previous, target)
        try:
            ensure(
                self.hook_ok("activate", version) and self.hook_ok("health", version), "unhealthy"
            )
            ensure(self.link.readlink() == self.verify(version), "changed")
        except Exception:
            store.inspect(key, point)
            ensure(self.hook_ok("compatible", self.current, store.root / point), "incompatible")
            switch(self.link, target, self.verify(self.current))
            ensure(
                self.hook_ok("activate", self.current) and self.hook_ok("health", self.current),
                "unhealthy",
            )
            store.finish(key, point)
            raise
        store.finish(key, point, self.config["versions"][version]["sha256"])

    def run(self, request):
        if self.store:
            with self.store.writer():
                self.read_points()
                self.execute(request)
        else:
            self.execute(request)

    def execute(self, request):
        row = self.status()
        action = request["action"]
        ensure(row["revision"] == request["expected"] and action in row["actions"], "changed")
        ensure(request["point"] == (row["point"] if action == "rollback" else ""), "changed")
        previous = self.verify(self.current)
        if action == "check":
            ensure(row["healthy"], "unhealthy")
            return
        if self.store:
            self.protected(action, previous)
            return
        if action == "backup":
            self.backup()
            return
        if action == "upgrade":
            version = self.candidate
            folder = self.backup()
        else:
            version = self.point["version"]
            folder = self.state / self.point["id"]
            trusted(folder, private=True, directory=True)
            ensure(
                digest(folder / "program")
                == self.point["sha256"]
                == self.config["versions"][version]["sha256"]
                and self.hook_ok("verify", version, folder),
                "no_backup",
            )
        target = self.verify(version)
        ensure(self.hook_ok("compatible", version, folder), "incompatible")
        switch(self.link, previous, target)
        try:
            ensure(
                self.hook_ok("activate", version) and self.hook_ok("health", version), "unhealthy"
            )
        except Exception:
            # Never restore a data file, including when a failed start migrated the schema.
            ensure(self.hook_ok("compatible", self.current, folder), "incompatible")
            switch(self.link, target, self.verify(self.current))
            ensure(
                self.hook_ok("activate", self.current) and self.hook_ok("health", self.current),
                "unhealthy",
            )
            raise


def dispatch(config, request):
    ensure(type(request.get("schema")) is int and request["schema"] == 1)
    pools = request["pools"]
    ensure(
        type(pools) is list
        and pools
        and len(set(pools)) == len(pools)
        and all(re.fullmatch("[a-z][a-z0-9-]{0,47}", s) for s in pools)
    )
    entries = config["target"]
    for attr in ("link", "state"):
        ensure(len({str(Path(e[attr])) for e in entries}) == len(entries))
    store = Store(**config["recovery"]) if "recovery" in config else None
    targets = {}
    for entry in entries:
        if entry["component"] in ("keeper", "billing") and entry["scope"] not in pools:
            continue
        target = Component(entry, pools, store)
        key = (target.component, target.scope)
        ensure(key not in targets)
        targets[key] = target
    if request["op"] == "status":
        ensure(set(request) == {"schema", "op", "pools"})
        return dict(schema=1, items=[t.status() for t in targets.values()])
    ensure(
        request["op"] == "run"
        and set(request)
        == {"schema", "op", "pools", "component", "scope", "action", "id", "expected", "point"}
        and re.fullmatch("[a-f0-9]{32}", request["id"])
    )
    targets[request["component"], request["scope"]].run(request)
    return dict(schema=1, ok=True, reason="")


def main():
    os.umask(0o077)
    try:
        catalog = Path(sys.argv[1])
        trusted(catalog, private=True)
        raw = sys.stdin.buffer.read(16385)
        ensure(len(raw) <= 16384)
        result = dispatch(
            tomllib.loads(catalog.read_text("utf8")), json.loads(raw, object_pairs_hook=unique)
        )
    except Exception as exc:
        result = dict(
            schema=1, ok=False, reason=str(exc) if isinstance(exc, Rejected) else "failed"
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
