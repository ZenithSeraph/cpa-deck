"""Optional public stable channel for the standard managed Linux x86-64 layout."""

import os
from pathlib import Path
import shutil
import tarfile
import tempfile
import time

from .. import release_feed as feed
from .maintenance import Rejected, ensure
from .recovery import digest, sync
from .settings import trusted

TTL = 86400


def selected(config, scope):
    offer = config.get("offers", {}).get(scope, {})
    if not offer or not 0 <= time.time() - offer["at"] < TTL:
        return {}
    return offer["release"]


def checked(config, component, scope):
    # A failure must be distinguishable from a successful no-update result.
    release = feed.latest(component)
    return dict(
        config,
        offers={**config.get("offers", {}), scope: dict(at=int(time.time()), release=release)},
    )


def unpack(archive, member, destination, limit):
    """Ignore all unrelated entries. A single exact regular ELF is the only output."""
    count = 0
    with tarfile.open(archive, "r|gz") as source:
        for index, entry in enumerate(source):
            ensure(
                index < 128 and entry.offset_data + entry.size <= limit + (32 << 20), "incompatible"
            )
            if entry.name != member:
                continue
            ensure(
                entry.isreg() and not entry.issparse() and not count and 20 < entry.size <= limit,
                "incompatible",
            )
            count += 1
            with source.extractfile(entry) as blob, destination.open("xb") as out:
                head = blob.read(20)
                ensure(
                    head[:6] == b"\x7fELF\x02\x01" and head[18:20] == b"\x3e\x00", "incompatible"
                )
                out.write(head)
                shutil.copyfileobj(blob, out, 128 * 1024)
                ensure(out.tell() == entry.size, "incompatible")
                out.flush()
                os.fsync(out.fileno())
    ensure(count == 1, "incompatible")


def stage_binary(release, base, link):
    component, number = release["component"], release["version"]
    feed.version(number)
    ensure(component in ("cpa", "billing"), "incompatible")
    cpa = component == "cpa"
    parent = link.parent if cpa else base
    trusted(parent, directory=True)
    name = next(x for x in feed.expected_names(component, number) if x.endswith(".tar.gz"))
    pin = release["files"][name]
    ensure(shutil.disk_usage(parent).free > (512 << 20) + pin["size"], "capacity")
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        folder = Path(tmp)
        feed.download(release, folder)
        draft = folder / "verified"
        unpack(
            folder / name,
            "cli-proxy-api" if cpa else "cpa-key-billing.so",
            draft,
            (256 if cpa else 64) << 20,
        )
        dest = (
            link.with_name(f"{link.name}-{number}-{pin['sha256'][:12]}")
            if cpa
            else base / f"billing-{number}.so"
        )
        identity = digest(draft)
        if not os.path.lexists(dest):
            draft.chmod(0o755 if cpa else 0o600)
            os.link(draft, dest)
            draft.unlink()
            sync(parent)
        trusted(dest)
        ensure(digest(dest) == identity, "changed")
        return dict(file=str(dest), sha256=identity)


def prepare(target, base):
    release = target.offer
    name, number = target.component, target.candidate
    ensure(release and release["component"] == name and release["version"] == number, "changed")
    ensure(feed.latest(name) == release, "changed")
    identity = feed.fingerprint(release)
    prior = target.versions.get(number)
    if prior:
        ensure(prior.get("release") == identity, "changed")
        return prior
    if name == "keeper":
        ref = f"{feed.REGISTRY}/{feed.IMAGE}@sha256:" + release["manifest"]
        run = target.service._run
        run("docker", "pull", "--platform", "linux/amd64", ref)
        local_id = run("docker", "image", "inspect", "--format", "{{.Id}}", ref)
        try:
            record = feed.keeper_record(local_id, release["manifest"], release["image"])
        except feed.ReleaseError:
            raise Rejected("changed") from None
    else:
        record = stage_binary(release, base, target.link)
    ensure(record["sha256"] not in target.ids.values(), "changed")
    return dict(record, release=identity)
