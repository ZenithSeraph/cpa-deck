"""Assemble the same localized entry points for the HTTP service and static exports."""

from functools import lru_cache
import json
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
WEB = PACKAGE / "web"
LOCALES = PACKAGE / "locales"


@lru_cache(maxsize=4)
def language_script(area, name):
    catalog = json.loads((LOCALES / "en.json").read_bytes())
    if area == "internal" and name == "admins.js":
        labels = json.dumps(catalog["admins"], ensure_ascii=False, separators=(",", ":"))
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
    return runtime.replace("/* ENGLISH */ {}", encoded).encode("utf-8") + b"\n"


def asset_bytes(area, name):
    """Callers must supply the route's fixed, allowlisted asset name."""
    source = (WEB / area / name).read_bytes()
    if name in {"app.js", "pool-select.js", "admins.js"}:
        return language_script(area, name) + source
    return source
