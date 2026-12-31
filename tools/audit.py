"""Check release paths, obvious secrets, PNG metadata and relative documentation links."""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import struct
import subprocess
import zlib

ROOT = Path(__file__).resolve().parents[1]
TOP = {
    ".gitattributes",
    ".gitignore",
    "LICENSE",
    "README.md",
    "README.en.md",
    "README.zh-CN.md",
    ".github/ISSUE_TEMPLATE/bug_report.yml",
    ".github/ISSUE_TEMPLATE/feature_request.yml",
    ".github/pull_request_template.md",
    "CHANGELOG.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "THIRD_PARTY_NOTICES.md",
    "pyproject.toml",
    "requirements.txt",
    "requirements-linux.txt",
    "requirements-managed.txt",
    "requirements-dev.txt",
    "requirements-build.txt",
}
PATHS = re.compile(
    r"(?:\.github/workflows/ci\.yml|cpa_deck/(?:managed/)?[a-z_]+\.py|"
    r"cpa_deck/locales/(?:en\.json|language\.js)|"
    r"cpa_deck/web/(?:internal|public)/[a-z-]+\.(?:html|css|js)|"
    r"cpa_deck/web/shared/(?:(?:ranking|reset-notice)\.(?:css|js)|pool-status\.js|theme\.css)|"
    r"deploy/(?:update-contract\.json|compat/(?:pool_registry|management_check)\.py|cpa-deck-managed\.service|managed-stage\.sh|activate\.sh|stage\.sh|credential\.py|cpa-deck\.service|tunnel\.example\.yml)|"
    r"docs/[A-Z_]+\.md|docs/images/(?:coffee|members|(?:setup|console|maintenance)(?:-mobile|-en)?|"
    r"(?:quick-start|pool-guide|pool-admin)(?:-en)?|usage(?:-mobile|-en-mobile)?)\.png|"
    r"examples/(?:deck|managed)\.toml|(?:tests|tools)/[a-z0-9_]+\.py)"
)
DANGERS = [
    re.compile(
        r"(?:^|[^\w])(?:sk-[A-Za-z0-9_-]{24,}|github_pat_\w{36,}|gh[pousr]_\w{30,}|AKIA[A-Z0-9]{16})"
    ),
    re.compile(r"\bcf(?:u|a)t_[A-Za-z0-9_-]{20,}"),
    re.compile(r"\beyJ[\w-]{15,}\.[\w-]{12,}\.[\w-]{12,}"),
    re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----"),
    re.compile(r"(?i)(?:[a-z]:[\\/](?:Users|Projects)[\\/]|(?<!/v1)/(?:Users|home)/[a-z0-9_.-]+/)"),
    re.compile(r"(?i)https?://[^\s/\"']+:[^\s/\"']+@"),
]
IP = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
EMAIL = re.compile(r"[\w.+%-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def git(*args, data=None):
    return subprocess.check_output(["git", *args], cwd=ROOT, input=data)


def snapshot(source):
    if source == "files":
        paths = (
            git("ls-files", "--cached", "--others", "--exclude-standard", "-z").decode().split("\0")
        )
        files = {}
        for path in paths:
            if not path:
                continue
            file = ROOT / path
            require(
                file.is_file() and not file.is_symlink() and ROOT in file.resolve().parents,
                "missing file or symlink",
            )
            files[path] = file.read_bytes()
        return files
    rows = (
        git("ls-files", "--stage", "-z")
        if source == "index"
        else git("ls-tree", "-r", "-z", "HEAD")
    )
    ids = {}
    for row in rows.split(b"\x00"):
        if not row:
            continue
        meta, path = row.split(b"\t", 1)
        mode, first, last = meta.split()
        require(mode in (b"100644", b"100755"), "links and submodules are not distributable")
        if source == "index":
            require(last == b"0", "unmerged file")
        ids[path.decode()] = first if source == "index" else last
    raw = git("cat-file", "--batch", data=b"".join(h + b"\n" for h in ids.values()))
    pos = 0
    files = {}
    for path, digest in ids.items():
        end = raw.index(b"\n", pos)
        oid, kind, size = raw[pos:end].split()
        require(kind == b"blob" and oid == digest, "missing git object")
        pos = end + 1
        files[path] = raw[pos : pos + int(size)]
        pos += int(size) + 1
    return files


def check_png(name, raw):
    require(raw.startswith(b"\x89PNG\r\n\x1a\n"), name)
    offset = 8
    chunks = []
    while offset < len(raw):
        length, kind = struct.unpack_from(">I4s", raw, offset)
        require(
            kind in {b"IHDR", b"IDAT", b"IEND", b"sRGB", b"gAMA", b"cHRM"},
            "unexpected PNG chunk in " + name,
        )
        end = offset + 8 + length
        require(struct.unpack_from(">I", raw, end)[0] == zlib.crc32(raw[offset + 4 : end]), name)
        chunks.append(kind)
        offset = end + 4
    require(
        chunks
        and chunks[0] == b"IHDR"
        and chunks[-1] == b"IEND"
        and b"IDAT" in chunks
        and chunks.count(b"IEND") == 1
        and offset == len(raw),
        name,
    )


def check_heading(document, anchor, path):
    """Check local links to the simple ATX headings used in the shipped guides."""
    titles = re.findall(r"^#{1,6} +(.+)$", document.decode(), re.MULTILINE)
    require(
        any(re.sub(r"[^\w -]", "", t.strip().lower()).replace(" ", "-") == anchor for t in titles),
        "broken section link in " + path,
    )


def audit(files):
    require(TOP <= files.keys(), "missing release files: " + str(sorted(TOP - files.keys())))
    require(
        "examples/deck.toml" in files and ".github/workflows/ci.yml" in files,
        "missing examples or CI",
    )
    # Only the original 17 static assets are exported. Authenticated pool
    # tools ship in the package and are served by the workspace handler.
    internal = (
        "admins.css admins.html admins.js app.js fullname-forms.css index.html members.js "
        "pool-select.html pool-select.js portal-native-scope.js portal-workspace.css "
        "styles.css workspace.css workspace.js"
    ).split()
    exported = {f"cpa_deck/web/internal/{name}" for name in internal}
    exported.update(
        f"cpa_deck/web/public/{name}" for name in ("index.html", "app.js", "styles.css")
    )
    # Navigation is embedded in the two private entry bundles. The denial
    # document is returned by the web server, never a new static export.
    private = {
        "cpa_deck/web/internal/" + name
        for name in (
            "upstream.js",
            "upstream.css",
            "navigation.js",
            "entry.html",
            "shell-check.js",
            "batch-limits.js",
            "budget-cycle.js",
        )
    }
    web = {name for name in files if name.startswith("cpa_deck/web/")}
    shared = {
        f"cpa_deck/web/shared/{name}.{suffix}"
        for name in ("ranking", "reset-notice")
        for suffix in ("js", "css")
    }
    shared.update({"cpa_deck/web/shared/pool-status.js", "cpa_deck/web/shared/theme.css"})
    require(len(exported) == 17 and web == exported | private | shared, "unexpected UI assets")
    for path, data in files.items():
        require(path in TOP or PATHS.fullmatch(path), "unexpected path: " + path)
        if path.endswith(".png"):
            check_png(path, data)
            continue
        text = data.decode("utf-8")
        require("\0" not in text and "\r" not in text, "binary or non-LF text: " + path)
        for line, entry in enumerate(text.splitlines(), 1):
            location = f"{path} line {line}"
            require(
                not any(p.search(entry) for p in DANGERS), "review sensitive content in " + location
            )
            for domain in EMAIL.findall(entry):
                require(
                    (domain.lower() == "example.com" or domain.lower().endswith(".example.com")),
                    "unexpected email in " + location,
                )
            for ip in IP.findall(entry):
                require(
                    ip == "127.0.0.1" or ip.startswith(("192.0.2.", "198.51.100.", "203.0.113.")),
                    "review address in " + location,
                )
        if path.endswith(".md"):
            for ref in re.findall(r'\]\(([^)]+)\)|<img src="([^"]+)"', text):
                link, _, anchor = (ref[0] or ref[1]).partition("#")
                if link.startswith(("https://", "http://127.0.0.1:")):
                    continue
                target = (ROOT / path).parent.joinpath(link or Path(path).name).resolve()
                name = target.relative_to(ROOT).as_posix()
                require(name in files, "broken relative link in " + path)
                if anchor and name.endswith(".md"):
                    check_heading(files[name], anchor, path)
    digest = sha256()
    for name, data in sorted(files.items()):
        digest.update(name.encode() + b"\0" + sha256(data).digest())
    print("Validated", len(files), "files. Content digest", digest.hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=["files", "index", "head"], default="files")
    audit(snapshot(parser.parse_args().source))
