"""Private Deck-only workspace. No filenames or redirects supplied by the client."""

from base64 import b64encode
from functools import lru_cache
from hashlib import sha256
import gzip
import html
import re

from .. import __version__
from ..assets import accepts_gzip, asset_bytes
from .settings import current

_FILES = frozenset(
    "styles.css workspace.css portal-workspace.css fullname-forms.css app.js members.js workspace.js upstream.js upstream.css".split()
)
# This prefix already carries the trusted pool header in existing installations.
_ROUTE = re.compile(r"/ops-pool-api/([a-z][a-z0-9]{1,19})/workspace/([a-z.-]*)")


def route(path):
    match = _ROUTE.fullmatch(path)
    if match and (not match[2] or match[2] in _FILES):
        return match[1], match[2] or "index.html"
    return None


@lru_cache(maxsize=2 * (len(_FILES) + 1))
def _content(name, compress, zone, public):
    # Cache only unpersonalized package bytes. Reread the user's grant on every request.
    if name not in _FILES and name != "index.html":
        raise ValueError("Unknown asset")
    data = asset_bytes("internal", name)
    if name == "index.html":
        origin = "https://" + public if public else ""
        data = (
            data.replace(b"?v=0.3.0", b"?v=" + __version__.encode("ascii"))
            .replace(
                b'name="deck-zone" content=""',
                f'name="deck-zone" content="{html.escape(zone)}"'.encode(),
            )
            .replace(
                b'name="deck-public" content=""',
                f'name="deck-public" content="{html.escape(origin)}"'.encode(),
            )
            .replace(
                b'data-timezone-footer=""', f'data-timezone-footer="{html.escape(zone)}"'.encode()
            )
        )
    return gzip.compress(data, compresslevel=4, mtime=0) if compress else data


@lru_cache(maxsize=1)
def _preload():
    # Authorize exactly the packaged early Access read, not arbitrary inline scripts.
    page = asset_bytes("internal", "index.html").replace(b"\r\n", b"\n")
    script = page.split(b"<script>", 1)[1].split(b"</script>", 1)[0]
    return b64encode(sha256(script).digest()).decode("ascii")


@lru_cache(maxsize=1)
def document_policy():
    """Keep the same preload and framing policy for both delivery paths."""
    return (
        f"default-src 'self'; script-src 'self' 'sha256-{_preload()}'; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
        "img-src 'self' data:; style-src 'self' 'unsafe-inline'; form-action 'none'"
    )


def serve(handler, slug, name, query):
    from . import server

    def allowed():
        peer = handler._principal()
        return (
            peer
            and peer.get("accessMode") == "https"
            and handler.headers.get_all("X-Ops-Pool", []) == [slug]
            and server.peer_policy.can_admin(peer, slug)
        )

    if not allowed():
        return handler._deny_request()
    valid_query = r"v=[a-zA-Z0-9._-]{1,64}"
    if name == "index.html":
        valid_query = r"(?:lang=(?:en|zh)&)?_ops_ui=[A-Za-z0-9._-]{1,64}|lang=(?:en|zh)"
    if query and not re.fullmatch(valid_query, query):
        return handler._deny_request(400)
    site = current().site
    compress = accepts_gzip(handler.headers.get_all("Accept-Encoding", []))
    data = _content(name, compress, site.timezone, site.public_host)
    if not allowed():
        return handler._deny_request()
    media = {"css": "text/css", "js": "application/javascript", "html": "text/html"}[
        name.rsplit(".", 1)[1]
    ]
    handler.send_response(200)
    handler.send_header("Cache-Control", "private, no-store")
    handler.send_header("Vary", "Accept-Encoding")
    handler.send_header("Content-Type", media + "; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Referrer-Policy", "no-referrer")
    if compress:
        handler.send_header("Content-Encoding", "gzip")
    if name == "index.html":
        handler.send_header("Content-Security-Policy", document_policy())
    handler.end_headers()
    handler.wfile.write(data)
