"""Export the shared portal assets for a compatible, independently secured backend."""

import argparse
import hashlib
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cpa_deck.assets import asset_bytes  # noqa: E402

INTERNAL = (
    "admins.css admins.html admins.js app.js fullname-forms.css index.html members.js "
    "pool-select.html pool-select.js portal-native-scope.js portal-workspace.css "
    "styles.css workspace.css workspace.js"
).split()
PUBLIC = ["index.html", "app.js", "styles.css"]


def export(output, public_origin="", timezone="", timezone_label="", access_group=""):
    if public_origin and not re.fullmatch(
        r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", public_origin
    ):
        raise ValueError("expected a bare https:// DNS origin")
    if timezone:
        if not re.fullmatch(r"[A-Za-z0-9_+/-]{1,64}", timezone):
            raise ValueError("invalid time zone")
        ZoneInfo(timezone)
    if timezone_label and not timezone:
        raise ValueError("timezone label requires timezone")
    for text in (timezone_label, access_group):
        if text and not re.fullmatch(r"[\w .()+/-]{1,64}", text):
            raise ValueError("unsupported display label")
    root = Path(output)
    if root.exists() and any(root.iterdir()):
        raise ValueError("choose an empty output directory")
    payload = {}
    for area, names in (("internal", INTERNAL), ("public", PUBLIC)):
        for name in names:
            path = Path(area) / name
            text = asset_bytes(area, name).decode("utf-8")
            text = text.replace(
                'name="deck-zone" content=""', f'name="deck-zone" content="{timezone}"'
            )
            text = text.replace(
                'name="deck-public" content=""', f'name="deck-public" content="{public_origin}"'
            )
            if name == "index.html":
                text = text.replace(
                    'data-timezone-footer=""',
                    f'data-timezone-footer="{timezone_label or timezone}"',
                )
                if access_group:
                    text = text.replace(
                        "<strong data-access-rule>本应用的 Access 规则</strong>",
                        f"<strong data-access-rule data-custom-label>{access_group}</strong>",
                    )
            payload[path] = text
    digest = hashlib.sha256("".join(payload.values()).encode()).hexdigest()[:16]
    for path, text in payload.items():
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = re.sub(r"\?v=[\w.-]+", "?v=" + digest, text).encode("utf-8")
        dest.write_bytes(data)
        print(hashlib.sha256(data).hexdigest(), path.as_posix())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--public-origin", default="")
    parser.add_argument("--timezone", default="")
    parser.add_argument("--timezone-label", default="")
    parser.add_argument("--access-group", default="")
    export(**vars(parser.parse_args()))
