"""Assemble the same localized entry points for the HTTP service and static exports."""

from functools import lru_cache
import json
import re
from pathlib import Path
from urllib.parse import quote

PACKAGE = Path(__file__).resolve().parent
WEB = PACKAGE / "web"
LOCALES = PACKAGE / "locales"
PUBLIC_ROBOTS = "User-agent: *\nDisallow: /\n"
PUBLIC_UI = "3.0.0-portal"
MANAGEMENT_UI = "3.0.0-portal"


@lru_cache(maxsize=1)
def entry_hint():
    """A self-contained denial page, also embedded in the managed gateway."""
    return (WEB / "internal" / "entry.html").read_text(encoding="utf-8")


# One local vector for the portal, setup, picker, public page and browser tab.
_MARK = (
    '<path fill-rule="evenodd" d="M9 2h10a11 11 0 0 1 0 22H9zM14 7v12h5a6 6 0 1 0 0-12z"/>'
    '<path d="M2 8h4v19h15v3H5a3 3 0 0 1-3-3z"/>'
)
MARK = f'<svg class="deck-mark" width="24" height="24" viewBox="0 0 32 32" fill="currentColor" aria-hidden="true" focusable="false">{_MARK}</svg>'
FAVICON = "data:image/svg+xml," + quote(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="-4 -4 40 40" fill="white">'
    '<rect width="40" height="40" x="-4" y="-4" fill="#101112" rx="9"/>' + _MARK + "</svg>"
)


@lru_cache(maxsize=5)
def language_script(area, name):
    catalog = json.loads((LOCALES / "en.json").read_bytes())
    if area == "internal" and name in ("admins.js", "upstream.js"):
        section = name[:-3]
        labels = json.dumps(catalog[section], ensure_ascii=False, separators=(",", ":"))
        return ("const deckT = deckLocale.withLabels(" + labels + ");\n").encode("utf-8")
    sections = ["common"]
    if area == "internal":
        sections.append("chooser")
        if name == "app.js":
            sections.extend(["console", "messages"])
    else:
        sections.append("public")
    phrases = {k: v for section in sections for k, v in catalog[section].items()}
    runtime = (LOCALES / "language.js").read_text(encoding="utf-8")
    encoded = json.dumps(phrases, ensure_ascii=False, separators=(",", ":"))
    script = runtime.replace("/* ENGLISH */ {}", encoded).encode("utf-8") + b"\n"
    if area == "internal":
        script += (WEB / "internal" / "navigation.js").read_bytes() + b"\n"
    if name == "app.js":
        for part in ("ranking.js", "reset-notice.js", "pool-status.js"):
            script += (WEB / "shared" / part).read_bytes() + b"\n"
    return script


def asset_bytes(area, name):
    """Callers must supply the route's fixed, allowlisted asset name."""
    source = (WEB / area / name).read_bytes()
    if area == "internal" and name == "app.js":
        source = (WEB / area / "budget-cycle.js").read_bytes() + b"\n" + source
    if area == "internal" and name == "members.js":
        source += b"\n" + (WEB / area / "batch-limits.js").read_bytes()
    if area == "internal" and name in ("index.html", "app.js", "workspace.js"):
        # The markup and either deferred script may be the only new file
        # during a switch. The first copy installs a single capture handler.
        guard = (WEB / area / "shell-check.js").read_bytes()
        if name == "index.html":
            source = source.replace(b"/* deck-shell */", guard)
        else:
            source = guard + b"\n" + source
    if name.endswith(".html"):
        return source.replace(b"<!--deck-mark-->", MARK.encode()).replace(
            b'href="data:,"', f'href="{FAVICON}"'.encode()
        )
    if name in {"app.js", "pool-select.js", "admins.js", "upstream.js"}:
        return language_script(area, name) + source
    if name == "styles.css":
        for part in ("ranking.css", "reset-notice.css", "theme.css"):
            source += b"\n" + (WEB / "shared" / part).read_bytes()
    return source


def accepts_gzip(values):
    for value in values:
        for choice in value.split(","):
            match = re.fullmatch(
                r"gzip(?:\s*;\s*q=(0(?:\.\d{0,3})?|1(?:\.0{0,3})?))?",
                choice.strip().lower(),
                re.ASCII,
            )
            if match and float(match[1] or "1") > 0:
                return True
    return False
