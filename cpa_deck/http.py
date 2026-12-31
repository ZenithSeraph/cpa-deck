"""Separate authority and path allowlists for the portal and opt-in public snapshots."""

import asyncio
from contextlib import asynccontextmanager
from functools import lru_cache
import gzip
import hashlib
import base64
import re
from threading import Thread

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response, RedirectResponse
from starlette.routing import Route

from .assets import MANAGEMENT_UI as UI
from .assets import PUBLIC_ROBOTS, PUBLIC_UI, accepts_gzip, asset_bytes, entry_hint
from .auth import Access, parse
from . import __version__, updates
from .config import check
from .service import Service, StatusRead
from .state import Problem

NAME = r"[a-z][a-z0-9-]{0,35}"
SHELL_ASSETS = {
    "styles.css",
    "app.js",
    "workspace.css",
    "workspace.js",
    "portal-workspace.css",
    "fullname-forms.css",
    "members.js",
    "upstream.js",
    "upstream.css",
}
ADMIN_ASSETS = SHELL_ASSETS | {"admins.js", "admins.css"}
CHOOSER_ASSETS = {"styles.css", "workspace.css", "portal-workspace.css", "pool-select.js"}
POOL_PAGE = re.compile(r"/pools/(?P<slug>" + NAME + r")(?P<file>/[a-z.-]*)?")
MESSAGES = {
    "changed": "内容已变化，请刷新后再操作。",
    "last-key": "请保留至少一把有效 Key。",
    "member-key": "该成员在本池已有 Key，请先核对现有分配。",
    "continuity": "无法确认换发后保留已用额度及并发限制，本次未写入。需要停用时可单独撤销。",
    "template-required": "请先由有权管理员保存同时限制预算和并发的发放模板。",
    "alias-in-use": "姓名或公开简称已占用，请加上区分标识或选择已有成员。",
    "placeholder-name": "已填写的姓名不能改为“未命名”。请换一个姓名。",
    "confirm-link": "请核对并填写与原成员一致的姓名和简称。",
    "pending": "写入结果待核实，已暂停本池变更，请联系总管理员。",
    "pool-held": "本池有其他变更待核实。本次未执行，请联系总管理员。",
    "duplicate": "请求已登记，请先查阅操作记录。新密钥仅在首次成功时返回。",
    "upstream-auth": "上游拒绝认证，已暂停访问。请检查凭据及访问策略。",
    "billing-unavailable": "Billing 暂不可用，请确认插件已启用并就绪后重试。",
    "billing-cycle": "美元预算需要 Billing 1.4.13 或更高版本。",
    "keys-unavailable": "暂时无法读取 CPA 的 Key 列表，请稍后重试。",
    "limited": "上游限流，请稍后重试。",
    "external-plan": "此预算由外部管理或尚未同步。",
    "demo": "离线演示不保存修改。",
    "read-only": "此项未启用写入。",
}


def answer(value, code=200, *, revision=UI):
    return JSONResponse({"ok": code == 200, "uiRevision": revision, **value}, status_code=code)


def error(problem, *, public=False):
    message = MESSAGES.get(problem.code, "无法完成请求，请核对权限和配置。")
    if public:
        return answer(dict(code=problem.code, error=message), problem.status, revision=PUBLIC_UI)
    return answer(
        dict(
            code=problem.code,
            version=__version__,
            error=message,
            operationStatus="reconcile_required" if problem.code == "pending" else "failed",
        ),
        problem.status,
    )


@lru_cache(maxsize=24)
def asset(kind, name):
    # Both arguments must come from static allowlists.
    data = asset_bytes(kind, name).replace(b"?v=0.3.0", b"?v=" + __version__.encode("ascii"))
    media = {"css": "text/css", "html": "text/html", "js": "text/javascript"}[name.split(".")[-1]]
    return data, media


@lru_cache(maxsize=20)
def compressed(data):
    return gzip.compress(data, compresslevel=4, mtime=0)


class StaticPage(Response):
    """Only fixed packaged content. Never cache or compress API responses."""

    def negotiate(self, request):
        if len(self.body) < 1024:
            return
        self.headers["Vary"] = "Accept-Encoding"
        if accepts_gzip(request.headers.getlist("accept-encoding")):
            self.body = compressed(self.body)
            self.headers["Content-Encoding"] = "gzip"
            self.headers["Content-Length"] = str(len(self.body))


def page(kind, name):
    data, media = asset(kind, name)
    return StaticPage(data, media_type=media)


@lru_cache(maxsize=4)
def _inline_hashes(data):
    # Only fixed package pages reach this cache. Use browser newline normalization.
    return " ".join(
        "'sha256-" + base64.b64encode(hashlib.sha256(script).digest()).decode() + "'"
        for script in re.findall(b"<script>(.*?)</script>", data.replace(b"\r\n", b"\n"), re.S)
    )


def protect(response):
    hashes = ""
    if isinstance(response, StaticPage) and response.media_type == "text/html":
        hashes = _inline_hashes(response.body)
    response.headers.update(
        {
            "Content-Security-Policy": "default-src 'none'; script-src 'self' "
            + hashes
            + "; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        }
    )
    return response


def one(req, name):
    values = req.headers.getlist(name)
    if len(values) > 1:
        raise Problem("ambiguous", 400)
    return values[0] if values else ""


async def body(req, host, *, limit=16384):
    if (
        one(req, "origin") != "https://" + host
        or one(req, "x-deck-request") != "1"
        or one(req, "sec-fetch-site") not in ("", "same-origin")
    ):
        raise Problem("origin", 403)
    if one(req, "content-type").split(";")[0].strip().lower() != "application/json":
        raise Problem("type", 415)
    raw = bytearray()
    async for chunk in req.stream():
        raw.extend(chunk)
        if len(raw) > limit:
            raise Problem("size", 413)
    return parse(bytes(raw))


def public_page(path, service):
    if path in ("/styles.css", "/app.js"):
        return page("public", path[1:])
    stats = re.fullmatch(r"/ops-public-api/(" + NAME + r")/status", path)
    if stats:
        return service.public(stats[1], encode=lambda data: answer(data, revision=PUBLIC_UI))
    home = re.fullmatch(r"/(" + NAME + r")/(?:index\.html)?", path)
    if home and any(
        p.public_slug == home[1] and service.state.enabled(p) and service.public_enabled(p)
        for p in service.config.pools.values()
    ):
        return page("public", "index.html")
    raise Problem("missing", 404)


def _console(path, owner, allowed, language):
    suffix = "?lang=" + language if language in ("en", "zh") else ""
    if path == "/":
        destination = "/admin/" if owner else "/pools/"
        if not owner and len(allowed) == 1:
            destination += allowed[0].id + "/"
        return RedirectResponse(destination + suffix, 303)
    if path in ("/admin", "/pools"):
        return RedirectResponse(path + "/" + suffix, 303)
    if path == "/admin/":
        if not owner:
            return Response(entry_hint(), 403, media_type="text/html")
        return page("internal", "index.html")
    if path == "/pools/":
        return page("internal", "pool-select.html")
    directory, _, name = path.rpartition("/")
    if directory == "/pools" and name in CHOOSER_ASSETS:
        return page("internal", name)
    if directory == "/admin" and name in ADMIN_ASSETS:
        if not owner:
            raise Problem("forbidden", 403)
        return page("internal", name)
    match = POOL_PAGE.fullmatch(path)
    if match:
        slug, resource = match.groups()
        document = resource in (None, "/")
        if not any(p.id == slug for p in allowed):
            if document:
                return Response(entry_hint(), 403, media_type="text/html")
            raise Problem("forbidden", 403)
        if resource is None:
            return RedirectResponse(f"/pools/{slug}/" + suffix, 303)
        if document:
            return page("internal", "index.html")
        if name in SHELL_ASSETS:
            return page("internal", name)
    raise Problem("missing", 404)


def admin_read(path, service, actor, params, *, defer_status=False):
    if path == "/ops-access":
        return answer(service.read(actor, None, "access", params))
    if path.startswith(("/ops-api/", "/ops-pool-api/")):
        slug, route = api_route(path)
        if route in (
            "codex/connect",
            "keys/reveal",
            "upstream",
            "quota/refresh",
            "quota/guard",
            "quota/notice",
            "quota/weekly",
            "quota/display",
        ):
            raise Problem("method", 405)
        allowed_params = {
            "status": {"compact", "t", "refresh", "since", "noticePool"},
            "keys": {"pool", "t", "view"},
            "keys/limits": {"pool", "t"},
            "keys/template": {"pool", "t"},
            "latency": {"pool", "hours"},
        }
        check(params.keys() <= allowed_params.get(route, set()))
        if route == "status":
            request = service.start_status(actor, slug, params, encode=answer)
            if defer_status and any(not job.done() for job in request.jobs):
                return request
            return request.finish()
        return answer(service.read(actor, slug, route, params))
    return _console(path, *service.authorized(actor), params.get("lang"))


def api_route(path):
    m = re.fullmatch(
        r"/(?:ops-api|ops-pool-api/("
        + NAME
        + r"))/(status|latency|keys(?:/limits|/create|/delete|/rotate|/template|/reveal)?|upstream|members/(?:update|delete|link)|operations|admins|pools|quota/(?:reset|refresh|guard|notice|weekly|display)|codex/connect)",
        path,
    )
    if not m:
        raise Problem("missing", 404)
    return m[1], m[2]


def application(config):
    service = Service(config)
    access = Access(config)

    @asynccontextmanager
    async def lifecycle(app):
        service.initialize_publications()
        service.state.migrate_grants()
        service.enable_protection()
        task = Thread(target=service.scheduler, daemon=True)
        task.start()
        try:
            yield
        finally:
            service.shutdown()
            task.join(timeout=2)

    async def handle(req, path):
        host = one(req, "host")
        if host == config.public_host:
            if path == "/robots.txt" and req.method in ("GET", "HEAD"):
                reply = Response(PUBLIC_ROBOTS, media_type="text/plain")
            elif req.method == "GET":
                reply = await run_in_threadpool(public_page, path, service)
            else:
                raise Problem("read-only", 405)
            reply.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive, nosnippet, noimageindex"
            return reply
        if host != config.admin_host:
            raise Problem("host", 421)
        try:
            actor = await run_in_threadpool(access.verify, one(req, "cf-access-jwt-assertion"))
        except Exception:
            raise Problem("access", 401) from None
        if path in ("/account/", "/ops-api/account-security"):
            from .managed.portal_auth import team_portal_url

            head = req.method == "HEAD" and path == "/account/"
            if (req.method != "GET" and not head) or req.url.query:
                raise Problem("method", 405)
            await run_in_threadpool(service.authorized, actor)
            if one(req, "origin") not in ("", "https://" + host) or one(
                req, "sec-fetch-site"
            ) not in ("", "same-origin", "none"):
                if path == "/account/":
                    return Response(entry_hint(), 403, media_type="text/html")
                raise Problem("origin", 403)
            return RedirectResponse(team_portal_url(config.issuer), 302)
        if path == "/ops-api/maintenance" and updates.bound():
            if req.url.query or not (await run_in_threadpool(service.authorized, actor))[0]:
                raise Problem("forbidden", 403)
            subject = updates.identity(actor)
            if req.method == "GET":
                return answer(await run_in_threadpool(updates.dashboard, "standalone", subject))
            payload = await body(req, host)
            check(type(payload) is dict)
            code, result = await run_in_threadpool(
                updates.command, "standalone", subject, payload, one(req, "cf-access-jwt-assertion")
            )
            return answer(result, code)
        if req.method in ("GET", "HEAD"):
            params = dict(req.query_params)
            check(len(params) == len(req.query_params.multi_items()))
            result = await run_in_threadpool(
                admin_read, path, service, actor, params, defer_status=True
            )
            if isinstance(result, StatusRead):
                # Leave HTTP workers free for other pools. A disconnect must
                # not cancel another reader's job, even if it is still queued.
                pending = [asyncio.wrap_future(job) for job in result.jobs if not job.done()]
                if pending:
                    await asyncio.shield(asyncio.gather(*pending, return_exceptions=True))
                # finish() reads each original result and rechecks this caller's grant.
                return await run_in_threadpool(result.finish)
            return result
        slug, route = api_route(path)
        check(not req.url.query)
        limit = {"upstream": 65536, "quota/notice": 1024, "quota/weekly": 1024}.get(route, 16384)
        command = await body(req, host, limit=limit)
        if route in ("upstream", "keys/reveal"):
            token = one(req, "cf-access-jwt-assertion")
            result, code = await run_in_threadpool(
                service.deck_action, actor, slug, route, command, lambda: access.verify(token)
            )
            return answer(result, code)
        if route in (
            "quota/reset",
            "quota/refresh",
            "quota/guard",
            "quota/notice",
            "quota/weekly",
            "quota/display",
            "codex/connect",
        ):
            handle_action = {
                "quota/reset": service.redeem,
                "quota/guard": service.configure_protection,
                "quota/notice": service.configure_notice,
                "quota/weekly": service.configure_weekly,
                "quota/display": service.configure_publication,
                "quota/refresh": service.refresh_quota,
                "codex/connect": service.connect_codex,
            }[route]
            token = one(req, "cf-access-jwt-assertion")
            result, code = await run_in_threadpool(
                handle_action,
                actor,
                slug,
                command,
                lambda: access.verify(token),
            )
            return answer(result, code)
        try:
            result = await run_in_threadpool(service.write, actor, slug, route, command)
        except Problem as exc:
            # Only identified conflicts detected before the first Billing write
            # may clear a batch receipt. Transport and post-write failures cannot.
            if (
                route == "keys/limits"
                and "batchVersion" in command
                and exc.code in ("changed", "external-plan", "billing-cycle")
                and exc.status == 409
                and re.fullmatch(r"[0-9a-f]{18}", str(command.get("keyId", "")))
            ):
                return answer(
                    dict(
                        code=exc.code,
                        version=__version__,
                        error=MESSAGES[exc.code],
                        operationStatus="conflict",
                        requestId=command["requestId"],
                        pool=command["pool"],
                        keyId=command["keyId"],
                    ),
                    409,
                )
            raise
        return answer(result)

    return router(handle, lifecycle, public_host=config.public_host)


def router(handle, lifecycle=None, *, public_host=None):
    def failure(req, problem):
        # Only a single matching Host can select the public UI contract.
        public = bool(public_host and req.headers.getlist("host") == [public_host])
        return error(problem, public=public)

    async def endpoint(req):
        try:
            raw = req.scope.get("raw_path", b"")
            check(
                len(raw) <= 256
                and re.fullmatch(rb"/[a-z0-9/.-]*", raw)
                and b"//" not in raw
                and b".." not in raw
                and raw.decode() == req.scope["path"]
            )
            if req.method == "HEAD":
                public = bool(public_host and one(req, "host") == public_host)
                page = raw in (b"/", b"/account/") or raw.startswith((b"/admin/", b"/pools/"))
                if not (raw == b"/robots.txt" if public else page):
                    raise Problem("method", 405)
            elif req.method not in ("GET", "POST"):
                raise Problem("method", 405)
            if req.method in ("GET", "HEAD"):
                check(one(req, "content-length") in ("", "0") and not one(req, "transfer-encoding"))
            response = await handle(req, raw.decode())
        except Problem as exc:
            response = failure(req, exc)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            response = failure(req, Problem("invalid", 400))
        except Exception:
            response = failure(req, Problem("unavailable", 503))
        protect(response)
        if isinstance(response, StaticPage):
            response.negotiate(req)
        return response

    app = Starlette(
        routes=[
            Route(
                "/{path:path}",
                endpoint,
                methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH", "HEAD"],
            )
        ],
        lifespan=lifecycle,
    )
    app.router.redirect_slashes = False
    return app
