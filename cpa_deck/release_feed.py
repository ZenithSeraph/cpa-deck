"""Read stable public releases. No credentials, proxy settings or caller-supplied URLs."""

from hashlib import sha256
import io
import json
import re
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request

# The public project number survives repository renames. No account or token is needed.
CHANNELS = {
    "deck": "repositories/1502058307",
    "cpa": "repos/router-for-me/CLIProxyAPI",
    "billing": "repos/haowang02/cpa-plugin-key-billing",
    "keeper": "repos/Willxup/cpa-usage-keeper",
}
REGISTRY = "ghcr.io"
IMAGE = "willxup/cpa-usage-keeper"
ASSET_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
HEX = r"[a-f0-9]{64}"


class ReleaseError(ValueError):
    pass


def require(condition):
    if not condition:
        raise ReleaseError("unverified release")


def version(value):
    require(
        type(value) is str
        and re.fullmatch(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}", value)
    )
    return tuple(map(int, value.split(".")))


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Redirects(HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        require(urlsplit(req.full_url).netloc in {"api.github.com", *ASSET_HOSTS})
        require(dest.scheme == "https" and dest.netloc in ASSET_HOSTS and not dest.fragment)
        return Request(newurl, headers={"User-Agent": "CPA-Deck"})


def read(url, limit, *, headers=None, out=None, digest=None, size=None):
    # All paths below are constants, verified integer IDs or strict version/digest strings.
    parsed = urlsplit(url)
    require(parsed.scheme == "https" and parsed.netloc in {"api.github.com", REGISTRY})
    req = Request(url, headers={"User-Agent": "CPA-Deck", **(headers or {})})
    target = out if out is not None else io.BytesIO()
    end = time.monotonic() + 120
    count = 0
    actual = sha256()
    with build_opener(ProxyHandler({}), Redirects()).open(req, timeout=15) as response:
        require(response.status == 200)
        while chunk := response.read(131072):
            count += len(chunk)
            require(count <= limit and time.monotonic() < end)
            actual.update(chunk)
            target.write(chunk)
    require(count and (size is None or count == size))
    if digest:
        require(actual.hexdigest() == digest)
    if out is None:
        return target.getvalue()


def api(component):
    return "https://api.github.com/" + CHANNELS[component] + "/releases/"


def document(url, **kwargs):
    obj = json.loads(read(url, 1 << 20, **kwargs), object_pairs_hook=unique)
    require(type(obj) is dict)
    return obj


def positive(n):
    return type(n) is int and 0 < n < 2**63


def expected_names(component, number):
    version(number)
    if component == "deck":
        return {
            f"cpa-deck-{number}.tar.gz": 16 << 20,
            f"cpa_deck-{number}-py3-none-any.whl": 16 << 20,
            "SHA256SUMS": 4096,
        }
    if component == "keeper":
        return {}
    stem = {"billing": "cpa-key-billing", "cpa": "CLIProxyAPI"}[component]
    return {f"{stem}_{number}_linux_amd64.tar.gz": 128 << 20, "checksums.txt": 65536}


def latest(component):
    doc = document(api(component) + "latest")
    tag = doc["tag_name"]
    require(doc["draft"] is False and doc["prerelease"] is False and positive(doc["id"]))
    require(type(tag) is str and tag.startswith("v"))
    number = tag[1:]
    names = expected_names(component, number)
    files = {}
    for item in doc["assets"]:
        name = item["name"]
        if name not in names:
            continue
        require(name not in files and item["state"] == "uploaded" and positive(item["id"]))
        require(positive(item["size"]) and item["size"] <= names[name])
        require(type(item["digest"]) is str and re.fullmatch("sha256:" + HEX, item["digest"]))
        files[name] = dict(id=item["id"], size=item["size"], sha256=item["digest"][7:])
    require(files.keys() == names.keys() and len({f["id"] for f in files.values()}) == len(files))
    release = dict(component=component, version=number, id=doc["id"], files=files)
    if component == "keeper":
        release.update(keeper_image(number))
    return release


def keeper_record(local_id, manifest, config):
    """A pull by platform digest can return the manifest or the classic image config ID."""
    require(re.fullmatch(HEX, manifest) and re.fullmatch(HEX, config))
    require(local_id in ("sha256:" + manifest, "sha256:" + config))
    if local_id == "sha256:" + config:
        return dict(sha256=config)
    return dict(sha256=manifest, image_config=config)


def keeper_image(number):
    """Resolve only the upstream linux/amd64 image, never pull or run a floating tag."""
    version(number)
    token = document(f"https://{REGISTRY}/token?service={REGISTRY}&scope=repository:{IMAGE}:pull")[
        "token"
    ]
    require(type(token) is str and re.fullmatch(r"[A-Za-z0-9._=+/-]{1,4096}", token))
    path = f"https://{REGISTRY}/v2/{IMAGE}/manifests/"
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json",
    }
    index = document(path + "v" + number, headers=headers)
    matches = [
        m
        for m in index["manifests"]
        if m.get("platform", {}).get("os") == "linux"
        and m["platform"].get("architecture") == "amd64"
    ]
    require(len(matches) == 1 and re.fullmatch("sha256:" + HEX, matches[0]["digest"]))
    digest = matches[0]["digest"]
    image = document(path + digest, headers=headers, digest=digest[7:])
    identity = image["config"]["digest"]
    require(re.fullmatch("sha256:" + HEX, identity) and image["schemaVersion"] == 2)
    return dict(manifest=digest[7:], image=identity[7:])


def download(release, root):
    """Download into a fresh protected directory, with the release decision already frozen."""
    component, number = release["component"], release["version"]
    names = expected_names(component, number)
    require(names and release["files"].keys() == names.keys())
    for name, limit in names.items():
        pin = release["files"][name]
        require(positive(pin["id"]) and positive(pin["size"]) and pin["size"] <= limit)
        require(re.fullmatch(HEX, pin["sha256"]))
        with (root / name).open("xb") as out:
            read(
                api(component) + "assets/" + str(pin["id"]),
                limit,
                headers={"Accept": "application/octet-stream"},
                out=out,
                digest=pin["sha256"],
                size=pin["size"],
            )
    checks = "SHA256SUMS" if component == "deck" else "checksums.txt"
    hashes = {}
    for line in (root / checks).read_text("ascii").splitlines():
        entry = re.fullmatch("(" + HEX + r") [ *]([A-Za-z0-9.+_-]{1,180})", line)
        require(entry and entry[2] not in hashes)
        hashes[entry[2]] = entry[1]
    for name in names.keys() - {checks}:
        require(hashes.get(name) == release["files"][name]["sha256"])
