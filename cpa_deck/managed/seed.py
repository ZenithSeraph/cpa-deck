"""Verified first-pool artifacts for a clean Linux x86-64 installation only."""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import tarfile
import tempfile
from urllib.parse import urlsplit
import urllib.request

from ..release_feed import keeper_record
from . import storage
from .settings import require, trusted


@dataclass(frozen=True)
class Asset:
    repository: str
    version: str
    filename: str
    size: int
    digest: str
    member: str = ""
    unpacked: int = 0

    @property
    def url(self):
        return f"https://github.com/{self.repository}/releases/download/v{self.version}/{self.filename}"


CPA = Asset(
    "router-for-me/CLIProxyAPI",
    "8.1.31",
    "CLIProxyAPI_8.1.31_linux_amd64.tar.gz",
    30260927,
    "bda7e6a0c1f706afeef2034e4493972c2422a53748c3d843543ec4ea4aca3bb6",
    "cli-proxy-api",
    89465608,
)
BILLING = Asset(
    "haowang02/cpa-plugin-key-billing",
    "1.5.6",
    "cpa-key-billing_1.5.6_linux_amd64.tar.gz",
    4551939,
    "219fb1cf866b4517d4e4a9e1eaeb6e4b28e24f14c89b2bcde90c45eee4ec5d3f",
    "cpa-key-billing.so",
    11683328,
)
PANEL = Asset(
    "router-for-me/Cli-Proxy-API-Management-Center",
    "1.29.8",
    "management.html",
    4100885,
    "23a5c358055c0b9b7b1e80111d9e41c12de9aaa6017de4d0ecbccfb5c8ba8a56",
)
KEEPER_VERSION = "2.2.3"
KEEPER = "ghcr.io/willxup/cpa-usage-keeper@sha256:fb4e4ac8eeea6af08f6c19794ee231e631a1c0b61a2db7f4352c1dd0b48cd29c"
IMAGE = "sha256:0ffc4efe2bcd954a042a272126a87da1b94d4b45a352117e9b02b6222d49d87e"


class ReleaseRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        require(
            url.scheme == "https"
            and url.netloc
            in {
                "release-assets.githubusercontent.com",
                "objects.githubusercontent.com",
                "github.com",
            }
            and not url.fragment,
            "untrusted asset redirect",
        )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(asset, folder):
    path = folder / asset.filename
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), ReleaseRedirect())
    digest = hashlib.sha256()
    size = 0
    with opener.open(asset.url, timeout=35) as response, path.open("xb") as out:
        require(response.status == 200, "asset unavailable")
        while chunk := response.read(128 * 1024):
            size += len(chunk)
            require(size <= asset.size, "oversized asset")
            digest.update(chunk)
            out.write(chunk)
    require(size == asset.size and digest.hexdigest() == asset.digest, "asset verification failed")
    if not asset.member:
        return path
    # Extract one exact regular member. Never unpack an upstream tree, metadata or links.
    target = folder / asset.member
    with tarfile.open(path, mode="r:gz") as archive:
        matches = [entry for entry in archive if entry.name == asset.member]
        require(
            len(matches) == 1 and matches[0].isfile() and matches[0].size == asset.unpacked,
            "invalid release member",
        )
        with archive.extractfile(matches[0]) as source, target.open("xb") as out:
            shutil.copyfileobj(source, out, 128 * 1024)
            out.flush()
            os.fsync(out.fileno())
    with target.open("rb") as f:
        header = f.read(20)
    require(
        target.stat().st_size == asset.unpacked
        and header[:6] == b"\x7fELF\x02\x01"
        and header[18:20] == b"\x3e\x00",
        "incorrect executable platform",
    )
    return target


def first_registry(cfg, slug):
    from .pool_registry import _ports, validate_registry

    require(
        not cfg.site.existing_ports and cfg.site.bridge,
        "set the Docker bridge and omit existing ports",
    )
    require(not set(cfg.public.pools) - {slug}, "unexpected public pool")
    pool = dict(
        slug=slug,
        name=slug.upper(),
        enabled=True,
        summary="",
        billingIntroducedAt=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        **_ports(cfg.site.new_port_first),
    )
    return validate_registry(dict(version=1, pools=[pool]))


def binary_paths(cfg):
    link = Path(cfg.paths.cpa_binary)
    return link, link.with_name(f"{link.name}-{CPA.version}-{CPA.digest[:12]}")


def check_empty(cfg):
    p = cfg.paths
    for path in (p.registry, p.database, p.key_meta, *binary_paths(cfg)):
        trusted(Path(path).parent, directory=True)
        require(not os.path.lexists(path), "existing installation detected")
    require(not os.path.lexists(p.jobs), "existing jobs directory")


def storage_needs(cfg):
    paths = cfg.paths
    stage = sum(asset.size + asset.unpacked for asset in (CPA, BILLING, PANEL))
    return [
        ("stage", Path(paths.cpa_binary).parent, stage, 8),
        *storage.pool_needs(
            paths.data_root,
            paths.native_root,
            paths.keeper_root,
            paths.config_root,
            "/etc/systemd/system",
            BILLING.unpacked,
            PANEL.size,
            "/tmp",
        ),
    ]


def check_storage(cfg, *, pending=()):
    # Deck is still on disk when provision checks the CPA staging floor.
    # The floor already covers the component archives on that device.
    minimum = ("stage", Path(cfg.paths.cpa_binary).parent, (256 << 20) + 1, 1)
    storage.check([*pending, minimum])
    storage.check([*pending, *storage_needs(cfg)])


def requirements(cfg, service):
    require(platform.machine().lower() in ("x86_64", "amd64"), "Linux x86-64 required")
    for binary in ("systemctl", "socat", "docker"):
        path = Path("/usr/bin") / binary
        require(trusted(path).st_mode & 0o111, "required program missing")
    version = service._run("docker", "compose", "version", "--short")
    m = re.match(r"v?(\d+)\.(\d+)", version)
    require(m and tuple(map(int, m.groups())) >= (2, 30), "Compose 2.30 or newer required")
    address = service._run(
        "docker", "network", "inspect", "--format", "{{(index .IPAM.Config 0).Gateway}}", "bridge"
    )
    require(address == cfg.site.bridge, "Docker bridge mismatch")
    check_storage(cfg)


def prepare_roots(cfg):
    # Create only absent component parents. Do not change modes of existing directories.
    p = cfg.paths
    for name in (p.config_root, p.data_root, p.native_root, p.keeper_root, p.backups):
        directory = Path(name)
        missing = []
        while not os.path.lexists(directory):
            missing.append(directory)
            directory = directory.parent
        trusted(directory, directory=True)
        for path in reversed(missing):
            path.mkdir(mode=0o700)
            if name == p.native_root:
                path.chmod(0o755)


def keeper_version(identity):
    return keeper_record(identity, KEEPER.split("@sha256:")[1], IMAGE.removeprefix("sha256:"))


def keeper(service):
    service._run("docker", "pull", "--platform", "linux/amd64", KEEPER)
    identity = service._run("docker", "image", "inspect", "--format", "{{.Id}}", KEEPER)
    keeper_version(identity)
    return identity


def publish_registry(path, registry):
    # An atomic no-replace link is the commit point. Never truncate a concurrent registry.
    with tempfile.TemporaryDirectory(dir=path.parent, ignore_cleanup_errors=True) as stage:
        draft = Path(stage) / "registry.json"
        with draft.open("x", encoding="utf8") as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(json.dumps(registry, indent=2) + "\n")
            out.flush()
            os.fsync(out.fileno())
        os.link(draft, path)


def provision(cfg, registry, service, stage, approve, progress):
    pool = registry["pools"][0]
    check_empty(cfg)
    require(approve(), "grant changed")
    requirements(cfg, service)
    prepare_roots(cfg)
    service.preflight(pool, "create", first_install=True)
    progress("download")
    program = download(CPA, stage)
    plugin = download(BILLING, stage)
    page = download(PANEL, stage)
    require(approve(), "grant changed")
    image = keeper(service)
    check_empty(cfg)
    service.preflight(pool, "create", first_install=True)
    require(approve(), "grant changed")
    progress("install")
    link, binary = binary_paths(cfg)
    linked = False
    program.chmod(0o755)
    os.link(program, binary)
    try:
        link.symlink_to(binary)
        linked = True
        # The pinned Keeper entrypoint sets ownership of its fresh, empty /data mount.
        service.provision(pool, seed=(plugin, page, image, 0, 0))
        require(approve(), "grant changed")
        progress("verify")
        service.start(pool)
        service.health(pool)
        require(approve(), "grant changed")
        publish_registry(Path(cfg.paths.registry), registry)
    except BaseException:
        # If rollback itself fails, leave the program available to the affected services.
        service.rollback_create(pool)
        if linked and link.is_symlink() and os.readlink(link) == str(binary):
            link.unlink()
        if os.path.samefile(program, binary):
            binary.unlink()
        raise
    service.commit_create(pool)


def install(cfg, registry, approve, progress):
    import fcntl
    from . import pool_service
    from .settings import current

    require(cfg == current(), "wrong setup context")
    root = Path(cfg.paths.registry).parent
    trusted(root, directory=True)
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check_empty(cfg)
        with tempfile.TemporaryDirectory(dir=Path(cfg.paths.cpa_binary).parent) as tmp:
            provision(cfg, registry, pool_service, Path(tmp), approve, progress)
            os.fsync(fd)
    finally:
        os.close(fd)
