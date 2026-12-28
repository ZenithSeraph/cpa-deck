"""Render the CPA HTTPS API, public usage pages and local Access portal."""

import json
import re

# Installed helpers and the source tree share the Ops registry validator.
from ipaddress import IPv4Address
from pathlib import Path

from ..assets import PUBLIC_ROBOTS
from .pool_registry import active_pools, validate_registry
from .settings import current

CONFIG = current()
P = CONFIG.paths
LISTEN_ADDRESS = str(IPv4Address(0)) if CONFIG.gateway.wildcard else "127.0.0.1"


API_ROUTES = {
    "models": ("GET", "HEAD"),
    "chat/completions": ("POST",),
    "completions": ("POST",),
    "messages": ("POST",),
    "messages/count_tokens": ("POST",),
    "responses": ("GET", "POST"),
    "responses/compact": ("POST",),
}
OPTIONAL_API_ROUTES = {
    "alpha/search": ("POST",),
    "images/generations": ("POST",),
    "images/edits": ("POST",),
    "audio/speech": ("POST",),
    "tts": ("POST",),
}
OPS_ASSETS = {
    "styles.css": "text/css",
    "workspace.css": "text/css",
    "portal-workspace.css": "text/css",
    "fullname-forms.css": "text/css",
    "app.js": "application/javascript",
    "members.js": "application/javascript",
    "workspace.js": "application/javascript",
}
OPS_PROOF = P.proxy_include
OPS_PROOF_MAP = P.proof_map
PORTAL_PROOF = P.portal_include
DEFAULT_BILLING_ACCOUNT_PATHS = (
    "profile",
    "subscription",
    "routing",
    "currency",
    "prices",
    "analysis",
    "analysis/speed",
    "events",
    "errors",
    "auth-files",
    "auth-files/quota",
    "auth-files/history",
    "usage/models",
    "ai-providers",
)


def load_registry(path):
    """Validate a live or staged JSON registry, without publishing it."""
    return {pool["slug"]: pool for pool in active_pools(path)}, DEFAULT_BILLING_ACCOUNT_PATHS


def hostname(value):
    if not re.fullmatch(
        r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", value
    ):
        raise ValueError(f"Invalid public hostname: {value!r}")
    return value


def linux_path(value):
    if not re.fullmatch(r"/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+", value) or ".." in value.split(
        "/"
    ):
        raise ValueError(f"Invalid absolute Linux path: {value!r}")
    return value


def method_guard(methods):
    return '        if ($request_method !~ "^(' + "|".join(methods) + ')$") { return 405; }\n'


def clear_identity_headers(*, include_proxy_proof=True):
    return "".join(
        f'        proxy_set_header {name} "";\n'
        for name in (
            "X-Ops-Access-Mode",
            "X-Ops-Proxy-Proof",
            "X-Ops-Portal-Proof",
            "X-Ops-Portal-Scope",
            "Cf-Access-Jwt-Assertion",
            "Cf-Access-Authenticated-User-Email",
        )
        if include_proxy_proof or name != "X-Ops-Proxy-Proof"
    )


def api_location(slug, port, path, methods, *, model_detail=False, identity=None):
    if model_detail:
        # Nginx regex locations need a rewritten URI and a proxy_pass without a URI.
        location = f"~ ^/api/{slug}/v1/models/.+$"
        target = (
            f"        rewrite ^/api/{slug}(/v1/models/.+)$ $1 break;\n"
            f"        proxy_pass http://127.0.0.1:{port};\n"
        )
    else:
        location = f"= /api/{slug}/v1/{path}"
        target = f"        proxy_pass http://127.0.0.1:{port}/v1/{path};\n"
    return (
        f"    location {location} {{\n"
        + method_guard(methods)
        + "        client_max_body_size 200m;\n"
        + target
        + "        proxy_http_version 1.1;\n"
        + "        proxy_set_header Host $host;\n"
        + "        proxy_set_header X-Real-IP $remote_addr;\n"
        + "        proxy_set_header X-Forwarded-For $remote_addr;\n"
        + "        proxy_set_header X-Forwarded-Host $host;\n"
        + "        proxy_set_header X-Forwarded-Proto https;\n"
        + f'        proxy_set_header X-Ops-Pool "{identity or slug}";\n'
        + "        proxy_set_header Authorization $http_authorization;\n"
        + clear_identity_headers()
        + "        proxy_set_header Upgrade $http_upgrade;\n"
        + "        proxy_set_header Connection $cpa_public_api_connection;\n"
        + "        proxy_connect_timeout 10s;\n"
        + "        proxy_send_timeout 3600s;\n"
        + "        proxy_read_timeout 3600s;\n"
        + "        proxy_request_buffering off;\n"
        + "        proxy_buffering off;\n"
        + "        proxy_cache off;\n"
        + "        proxy_hide_header Cache-Control;\n"
        + "        gzip off;\n"
        + "    }\n"
    )


def render_api(host, cert, key, pools, extra_routes=(), origin_include=None):
    routes = API_ROUTES | {path: OPTIONAL_API_ROUTES[path] for path in extra_routes}
    text = (
        "# Public CPA data plane. Only the existing native API authentication is in scope here.\n"
        "map $http_upgrade $cpa_public_api_connection {\n"
        "    default close;\n"
        "    ~*^websocket$ upgrade;\n"
        "}\n"
        "log_format cpa_public_api '$remote_addr $request_method $uri $status $request_time';\n"
        "server {\n"
        f"    listen {LISTEN_ADDRESS}:443 ssl http2;\n"
        f"    server_name {host};\n"
        f"    if ($host != {host}) {{ return 404; }}\n"
        f"    ssl_certificate {cert};\n"
        f"    ssl_certificate_key {key};\n"
        "    ssl_protocols TLSv1.2 TLSv1.3;\n"
        "    ssl_session_cache shared:cpa_public_api_tls:10m;\n"
        '    add_header Cache-Control "private, no-store" always;\n'
        "    add_header X-Content-Type-Options nosniff always;\n"
        f"    access_log {P.api_log} cpa_public_api;\n"
    )
    if origin_include:
        text += f"    include {origin_include};\n"
    for slug, pool in pools.items():
        code = pool.get("code", slug)
        for path, methods in routes.items():
            text += api_location(code, pool["port"], path, methods, identity=slug)
        text += api_location(
            code, pool["port"], "models", ("GET", "HEAD"), model_detail=True, identity=slug
        )
    return text + (
        "    location / {\n"
        "        default_type application/json;\n"
        '        return 404 \'{"error":{"message":"API route not found"}}\';\n'
        "    }\n}\n"
    )


def render_acme(host, root):
    return (
        "server {\n"
        f"    listen {LISTEN_ADDRESS}:80;\n"
        f"    server_name {host};\n"
        f"    if ($host != {host}) {{ return 404; }}\n"
        "    location ^~ /.well-known/acme-challenge/ {\n"
        f"        root {root};\n"
        "        default_type text/plain;\n"
        "        try_files $uri =404;\n"
        "    }\n"
        f"    location / {{ return 308 https://{host}$request_uri; }}\n"
        "}\n"
    )


_ROBOTS_LOCATION = (
    "    location = /robots.txt {\n"
    + method_guard(("GET", "HEAD"))
    + "        default_type text/plain;\n"
    + f"        return 200 {json.dumps(PUBLIC_ROBOTS)};\n"
    + "    }\n"
)


def installed_layout(path, rendered, previous):
    """Preserve the installed generation. Callers check the entire file, byte for byte."""
    if path == Path(P.gateway_public) and _ROBOTS_LOCATION.encode() not in previous:
        # Through 0.10.2 neither public server had a robots location.
        return rendered.replace(_ROBOTS_LOCATION.encode(), b"")
    return rendered


def render_public_usage(
    host, portal_host, cert, key, pools, ops_port, web_root, acme_root, origin_include=None
):
    hosts = host + " www." + host
    origin_guard = f"    include {origin_include};\n" if origin_include else ""
    http = (
        "server {\n"
        f"    listen {LISTEN_ADDRESS}:80;\n"
        f"    server_name {hosts};\n"
        + origin_guard
        + _ROBOTS_LOCATION
        + "    location ^~ /.well-known/acme-challenge/ {\n"
        "        allow all;\n"
        f"        root {acme_root};\n"
        "        default_type text/plain;\n"
        "        try_files $uri =404;\n"
        "    }\n"
        f"    location / {{ return 308 https://{host}$request_uri; }}\n"
        "}\n"
    )
    tls = (
        "server {\n"
        f"    listen {LISTEN_ADDRESS}:443 ssl http2;\n"
        f"    server_name {hosts};\n" + origin_guard + f"    ssl_certificate {cert};\n"
        f"    ssl_certificate_key {key};\n"
        "    ssl_protocols TLSv1.2 TLSv1.3;\n"
        f"    ssl_session_cache shared:{CONFIG.gateway.public_cache}:10m;\n"
        "    ssl_session_timeout 1d;\n"
        '    add_header Cache-Control "private, no-store" always;\n'
        "    add_header X-Content-Type-Options nosniff always;\n"
        "    add_header Referrer-Policy no-referrer always;\n"
        '    add_header X-Robots-Tag "noindex, nofollow, noarchive, nosnippet, noimageindex" always;\n'
        + _ROBOTS_LOCATION
        + "    location ^~ /.well-known/acme-challenge/ {\n"
        "        allow all;\n"
        f"        root {acme_root};\n"
        "        default_type text/plain;\n"
        "        try_files $uri =404;\n"
        "    }\n"
    )
    for uri in ("= /ops", "^~ /ops/"):
        tls += (
            f"    location {uri} {{\n"
            + method_guard(("GET", "HEAD"))
            + f"        return 302 https://{portal_host}/;\n"
            + "    }\n"
        )
    for route in ("pools", "status", *(f"{slug}/status" for slug in pools)):
        tls += (
            f"    location = /ops-public-api/{route} {{\n"
            + method_guard(("GET", "HEAD"))
            + "        client_max_body_size 16k;\n"
            + f"        include {P.gzip_config};\n"
            + f"        proxy_pass http://127.0.0.1:{ops_port};\n"
            + f'        proxy_set_header Host "{host}";\n'
            + f'        proxy_set_header X-Forwarded-Host "{host}";\n'
            + "        proxy_set_header X-Real-IP $remote_addr;\n"
            + "        proxy_set_header X-Forwarded-For $remote_addr;\n"
            + "        proxy_set_header X-Forwarded-Proto https;\n"
            + '        proxy_set_header X-Ops-Pool "";\n'
            + clear_identity_headers(include_proxy_proof=False)
            + '        proxy_set_header Authorization "";\n'
            + '        proxy_set_header Cookie "";\n'
            + f"        include {OPS_PROOF};\n"
            + "        proxy_connect_timeout 5s;\n"
            + "        proxy_read_timeout 45s;\n"
            + "        proxy_send_timeout 30s;\n"
            + "        proxy_cache off;\n"
            + "        proxy_hide_header Cache-Control;\n"
            + "    }\n"
        )
    for slug in pools:
        tls += (
            f"    location = /{slug} {{ return 308 /{slug}/; }}\n"
            f"    location = /{slug}/ {{\n"
            + method_guard(("GET", "HEAD"))
            + f"        include {P.gzip_config};\n"
            + f"        root {web_root};\n"
            + "        try_files /index.html =404;\n"
            + "        default_type text/html;\n"
            + "    }\n"
        )
    for asset, mime in (("app.js", "application/javascript"), ("styles.css", "text/css")):
        tls += (
            f"    location = /{asset} {{\n"
            + method_guard(("GET", "HEAD"))
            + f"        include {P.gzip_config};\n"
            + f"        alias {web_root}/{asset};\n"
            + f"        default_type {mime};\n"
            + "        expires -1;\n"
            + "    }\n"
        )
    return http + tls + "    location / { return 404; }\n}\n"


def portal_headers(host, pool=""):
    return (
        f'        proxy_set_header Host "{host}";\n'
        f'        proxy_set_header X-Forwarded-Host "{host}";\n'
        "        proxy_set_header X-Forwarded-Proto https;\n"
        "        proxy_set_header X-Real-IP 127.0.0.1;\n"
        "        proxy_set_header X-Forwarded-For 127.0.0.1;\n"
        "        proxy_set_header X-Ops-Access-Mode https;\n"
        "        proxy_set_header Cf-Access-Jwt-Assertion $http_cf_access_jwt_assertion;\n"
        '        proxy_set_header Cf-Access-Authenticated-User-Email "";\n'
        f'        proxy_set_header X-Ops-Pool "{pool}";\n'
        f"        include {OPS_PROOF};\n"
        f"        include {PORTAL_PROOF};\n"
    )


def auth_uri(scope):
    return "/_cpa_portal_authorize_" + scope.replace(":", "_")


def portal_auth(host, ops_port, scope):
    return (
        f"    location = {auth_uri(scope)} {{\n"
        "        internal;\n"
        f"        proxy_pass http://127.0.0.1:{ops_port}/portal-authorize;\n"
        "        proxy_method GET;\n"
        "        proxy_pass_request_body off;\n"
        '        proxy_set_header Content-Length "";\n'
        '        proxy_set_header Authorization "";\n'
        '        proxy_set_header Cookie "";\n'
        f'        proxy_set_header X-Ops-Portal-Scope "{scope}";\n'
        + portal_headers(host)
        + "    }\n"
    )


OPS_GZIP = f"        include {P.gzip_config};\n"


def portal_proxy(location, host, ops_port, target="", pool="", read_timeout=60, compress=False):
    return (
        f"    location {location} {{\n"
        "        client_max_body_size 8m;\n"
        f"        proxy_pass http://127.0.0.1:{ops_port}{target};\n"
        + portal_headers(host, pool)
        + '        proxy_set_header X-Ops-Portal-Scope "";\n'
        + "        proxy_set_header Authorization $http_authorization;\n"
        + "        proxy_cache off;\n"
        + "        proxy_hide_header Cache-Control;\n"
        + "        proxy_connect_timeout 5s;\n"
        + f"        proxy_read_timeout {read_timeout}s;\n"
        + "        proxy_send_timeout 60s;\n"
        + (OPS_GZIP if compress else "")
        + "    }\n"
    )


def portal_ops_api(host, ops_port, pool=""):
    prefix = f"/ops-pool-api/{pool}/" if pool else "/ops-api/"
    return portal_proxy(
        f"= {prefix}status", host, ops_port, pool=pool, compress=True
    ) + portal_proxy(f"^~ {prefix}", host, ops_port, pool=pool)


def portal_file(uri, file_path, scope, mime, native_bootstrap=None):
    if uri.endswith("/"):
        directory, name = file_path.rsplit("/", 1)
        file_mapping = f"        root {directory};\n        try_files /{name} =404;\n"
    else:
        file_mapping = f"        alias {file_path};\n"
    text = (
        f"    location = {uri} {{\n"
        + method_guard(("GET", "HEAD"))
        + f"        auth_request {auth_uri(scope)};\n"
        + file_mapping
        + f"        default_type {mime};\n"
    )
    if uri.startswith("/ops/"):
        text += OPS_GZIP
    if native_bootstrap:
        text += (
            "        gzip_static off;\n"
            "        sub_filter_once on;\n"
            f"        sub_filter '<head>' '<head><script src=\"{native_bootstrap}\"></script>';\n"
        )
    return text + "    }\n"


def portal_native_billing(slug, port, bootstrap, paths):
    prefix = f"/pool-native/{slug}"
    upstream = "/v0/resource/plugins/cpa-key-billing/"
    scope = auth_uri(f"pool:{slug}")
    text = (
        f"    location = {prefix}{upstream}ui {{\n"
        + method_guard(("GET", "HEAD"))
        + f"        auth_request {scope};\n"
        + f"        proxy_pass http://127.0.0.1:{port}{upstream}ui;\n"
        + '        proxy_set_header Accept-Encoding "";\n'
        + '        proxy_set_header Authorization "";\n'
        + '        proxy_set_header Cookie "";\n'
        + f'        proxy_set_header X-Ops-Pool "{slug}";\n'
        + clear_identity_headers()
        + "        proxy_hide_header Content-Security-Policy;\n"
        + "        proxy_hide_header Cache-Control;\n"
        + "        sub_filter_once on;\n"
        + f"        sub_filter '<head>' '<head><script src=\"{bootstrap}\"></script>';\n"
        + "    }\n"
    )
    choices = "|".join(paths)
    return text + (
        f"    location ~ ^{prefix}{upstream}({choices})$ {{\n"
        + method_guard(("GET", "HEAD"))
        + f"        auth_request {scope};\n"
        + f"        rewrite ^{prefix}(/v0/resource/.*)$ $1 break;\n"
        + f"        proxy_pass http://127.0.0.1:{port};\n"
        + "        proxy_set_header Authorization $http_authorization;\n"
        + '        proxy_set_header Cookie "";\n'
        + f'        proxy_set_header X-Ops-Pool "{slug}";\n'
        + clear_identity_headers()
        + "        proxy_hide_header Cache-Control;\n"
        + "    }\n"
    )


def render_portal(host, port, ops_port, pools, billing_paths, web_root, native_root):
    text = (
        "# Management hostname is served only through the local Cloudflare Tunnel origin.\n"
        "# Keep the plugin's CSP. Permit only this pool's local bridge in its script policy.\n"
        "map $uri $cpa_billing_csp {\n"
        '    default "";\n'
        "    ~^/pool-native/(?<cpa_billing_slug>[a-z0-9-]+)/v0/resource/plugins/cpa-key-billing/ui$ $cpa_billing_scoped_csp;\n"
        "}\n"
        "map $upstream_http_content_security_policy $cpa_billing_scoped_csp {\n"
        "    default $upstream_http_content_security_policy;\n"
        r'    "~^(?<cpa_csp_before>(?:[^;]*;\\s*)*script-src\\s+)(?<cpa_csp_after>.+)$" '
        f'"${{cpa_csp_before}}https://{host}/pool-native/${{cpa_billing_slug}}/portal-native-scope.js ${{cpa_csp_after}}";\n'
        "}\n"
        "log_format cpa_local_portal '$remote_addr $request_method $uri $status $request_time';\n"
        "server {\n"
        f"    listen 127.0.0.1:{port};\n"
        f"    server_name {host};\n"
        f"    if ($host != {host}) {{ return 404; }}\n"
        "    absolute_redirect off;\n"
        '    add_header Cache-Control "private, no-store" always;\n'
        "    add_header X-Content-Type-Options nosniff always;\n"
        "    add_header X-Frame-Options SAMEORIGIN always;\n"
        "    add_header Content-Security-Policy $cpa_billing_csp always;\n"
        "    add_header Referrer-Policy no-referrer always;\n"
        '    add_header X-Robots-Tag "noindex, nofollow, noarchive" always;\n'
        "    access_log /var/log/nginx/cpa-portal-access.log cpa_local_portal;\n"
    )
    for scope in ("any", "global", *(f"pool:{slug}" for slug in pools)):
        text += portal_auth(host, ops_port, scope)
    text += portal_proxy("= /", host, ops_port, "/portal-entry")
    text += portal_proxy("= /ops-access", host, ops_port)
    text += portal_ops_api(host, ops_port)
    text += "    location = /ops { return 308 /ops/; }\n"
    text += "    location = /ops/pools { return 308 /ops/pools/; }\n"
    text += portal_file("/ops/", web_root + "/index.html", "global", "text/html")
    text += portal_file("/ops/index.html", web_root + "/index.html", "global", "text/html")
    for name, mime in (
        ("admins.html", "text/html"),
        ("admins.css", "text/css"),
        ("admins.js", "application/javascript"),
    ):
        text += portal_file("/ops/" + name, web_root + "/" + name, "global", mime)
    text += portal_file("/ops/pools/", web_root + "/pool-select.html", "any", "text/html")
    for name, mime in (
        ("pool-select.js", "application/javascript"),
        ("styles.css", "text/css"),
        ("workspace.css", "text/css"),
        ("portal-workspace.css", "text/css"),
    ):
        text += portal_file("/ops/pools/" + name, web_root + "/" + name, "any", mime)
    for name, mime in OPS_ASSETS.items():
        text += portal_file("/ops/" + name, web_root + "/" + name, "global", mime)
    for slug, pool in pools.items():
        scope = f"pool:{slug}"
        workspace = f"/ops/pools/{slug}"
        native = f"/pool-native/{slug}"
        bootstrap = native + "/portal-native-scope.js"
        text += f"    location = {workspace} {{ return 308 {workspace}/; }}\n"
        text += portal_file(workspace + "/", web_root + "/index.html", scope, "text/html")
        text += portal_file(workspace + "/index.html", web_root + "/index.html", scope, "text/html")
        for name, mime in OPS_ASSETS.items():
            text += portal_file(workspace + "/" + name, web_root + "/" + name, scope, mime)
        text += portal_ops_api(host, ops_port, slug)
        if not CONFIG.features.native:
            continue
        text += portal_file(
            bootstrap, web_root + "/portal-native-scope.js", scope, "application/javascript"
        )
        text += portal_file(
            native + "/management.html",
            native_root + f"/{slug}/management.html",
            scope,
            "text/html",
            native_bootstrap=bootstrap,
        )
        for version in ("v0", "v8"):
            text += portal_proxy(
                f"^~ {native}/{version}/management/", host, ops_port, pool=slug, read_timeout=65
            )
        text += portal_native_billing(slug, pool["port"], bootstrap, billing_paths)
    return text + "    location / { return 404; }\n}\n"


def files(data):
    pools = {p["slug"]: p for p in validate_registry(data)["pools"] if p["enabled"]}
    site = CONFIG.site

    def tls(host):
        root = P.cert_root + "/" + host
        return root + "/fullchain.pem", root + "/privkey.pem"

    result = {
        Path(P.gateway_api): render_api(
            site.api_host,
            *tls(site.api_host),
            pools,
            CONFIG.gateway.extra_api_routes,
            P.origin_policy,
        ).encode(),
        Path(P.gateway_portal): render_portal(
            site.portal_host,
            site.portal_port,
            site.port,
            pools,
            DEFAULT_BILLING_ACCOUNT_PATHS,
            P.internal_root,
            P.native_root,
        ).encode(),
    }
    if site.public_host:
        visible = {
            pool.get("code", slug): pool
            for slug, pool in pools.items()
            if CONFIG.public.includes(slug)
        }
        result[Path(P.gateway_public)] = render_public_usage(
            site.public_host,
            site.portal_host,
            *tls(site.public_host),
            visible,
            site.port,
            P.public_root,
            P.acme_root,
            P.origin_policy,
        ).encode()
    return result
