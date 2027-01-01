"""Short-lived first-run UI. The normal managed server never registers these routes."""

from html import escape
import json
from ..assets import LOCALES, MARK, FAVICON
from http.server import BaseHTTPRequestHandler, HTTPServer
import hmac
import os
import secrets
import socket
from threading import Thread
import time

from . import preflight, seed, storage
from .portal_auth import PortalAuth
from .settings import load, require, trusted


_catalog = json.loads((LOCALES / "en.json").read_bytes())
TRANSLATIONS = _catalog["setup"]
TRANSLATIONS.update({key: _catalog["messages"][key] for key in storage.REASONS.values()})
del _catalog
AREAS = {
    "deck": "Deck 安装目录",
    "stage": "CPA 下载与解包",
    "data": "号池数据和插件",
    "web": "管理页面",
    "temp": "临时工作区",
    "shared": "共用分区",
}
ROUTE = "/ops/setup/"
COPY = {
    "ready": "安装第一个号池",
    "check": "正在检查本机环境",
    "download": "正在下载并校验发行文件",
    "install": "正在创建独立服务",
    "verify": "正在核对服务和账本",
    "done": "首池已就绪",
    "failed": "安装未完成",
}
STYLE = """
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%;text-size-adjust:100%}
body{margin:0;background:#0c0f11;color:#edf0ef;font:16px/1.6 system-ui,sans-serif;overflow-wrap:anywhere}
main{margin:clamp(24px,8vh,100px) auto;padding:0 22px;max-width:640px}
header,li{display:flex;align-items:center;justify-content:space-between;gap:12px}
header{color:#bdc7c8;font-weight:600;flex-wrap:wrap}header a{display:inline-flex;align-items:center;min-height:44px}
.wordmark{display:inline-flex;align-items:center;gap:9px;font-size:20px;letter-spacing:-.03em;color:#fff;font-weight:700}a{color:#8fd6c3}h1{font-size:clamp(25px,5vw,36px);line-height:1.25;
margin:42px 0 10px;letter-spacing:-.02em}p{margin:12px 0;color:#b8c1c4}
strong{overflow-wrap:anywhere}ul{padding:2px 18px;margin:28px 0;background:#151a1d;border-radius:14px}
li{min-height:52px;border-bottom:1px solid #2c3539}li:last-child{border:0}span{font-variant-numeric:tabular-nums;color:#bcc7cc}
label{display:flex;gap:10px;align-items:flex-start;margin:24px 0 16px}input{accent-color:#8fd6c3}
input[type=checkbox]{flex:none;width:18px;height:18px;margin:4px 0 0}
button{width:100%;min-height:48px;padding:10px 14px;font:inherit;font-weight:600;color:#081a16;background:#97d9c8;
cursor:pointer;border:0;border-radius:10px}button:hover{background:#b4e9dc}
@media(max-width:480px){main{margin:24px auto;padding:0 16px}h1{margin-top:18px}}
:focus-visible{outline:3px solid #c7fdee;outline-offset:4px}
"""


def page(english, pool, state, ticket="", failed_at="", issue=""):
    def t(zh, en=None):
        return (en or TRANSLATIONS[zh]) if english else zh

    lang = t("zh-Hans", "en")
    path = ROUTE + t("", "?lang=en")
    other = ROUTE + t("?lang=en", "?lang=zh")
    title = t(COPY[state])
    lines = [
        ("CLIProxyAPI", seed.CPA.version),
        ("Key Billing", seed.BILLING.version),
        ("Usage Keeper", seed.KEEPER_VERSION),
        ("CPAMC", seed.PANEL.version),
    ]
    versions = "".join(f"<li>{name}<span>{version}</span></li>" for name, version in lines)
    status = ""
    if state == "ready":
        body = f"""<p>{t("从原项目下载并核对固定版本。启动 CPA、Billing、Keeper 及本机中继，创建独立凭据。不会配置公网入口。")}</p>
        <p>{t("请在两分钟内确认。超时后请重新核对。")}</p>
        <form action="{path}" method="post">
        <input type="hidden" name="ticket" value="{ticket}">
        <label><input type="checkbox" name="confirm" value="yes" required>{t("我确认在这台新主机上安装并启用开机启动。")}</label>
        <button type="submit">{t("下载并安装")}</button></form>"""
    elif state == "done":
        body = (
            "<p>"
            + t(
                "已通过健康检查。请在终端结束安装向导，然后按托管指南配置网关、接入账号并启动 Deck。"
            )
            + "</p>"
        )
    elif state == "failed":
        body = (
            "<p>"
            + t("失败阶段")
            + " · "
            + t(COPY[failed_at])
            + (f'</p><p role="alert">{escape(issue)}' if issue else "")
            + "</p><p>"
            + t("请在本机核实服务、文件和回退结果。向导不会自动重试。")
            + "</p>"
        )
    else:
        status = '<meta http-equiv="refresh" content="4">'
        body = "<p>" + t("请保持终端运行。可以离开页面，稍后再查看。") + "</p>"
    return f"""<!doctype html><html lang="{lang}"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">{status}
    <link rel="icon" href="{FAVICON}"><title>{title} · CPA Deck</title><style>{STYLE}</style></head><body>
    <main><header><span class="wordmark">{MARK}CPA Deck</span><a href="{other}">{t("English", "中文")}</a></header>
    <h1 role="status">{title}</h1><strong>{escape(pool["name"])} · {pool["port"]}</strong>
    <ul>{versions}</ul>{body}</main></body></html>""".encode()


class Setup:
    def __init__(self, cfg, registry):
        self.cfg = cfg
        self.registry = registry
        self.auth = PortalAuth(cfg.site.issuer, cfg.site.audience, cfg.paths.roster)
        self.key = secrets.token_bytes(32)
        self.state = "ready"
        self.failed_at = ""
        self.storage_issue = ("", "")
        self.deadline = time.monotonic() + 900
        self.worker = None

    max_body = 256

    def render(self, english, actor):
        return page(
            english,
            self.registry["pools"][0],
            self.state,
            self.ticket(actor, int(time.time())),
            self.failed_at,
            self.storage_message(english),
        )

    @staticmethod
    def conflict(english):
        def t(zh):
            return TRANSLATIONS[zh] if english else zh

        title = t("此表单已失效")
        hint = t("请返回当前步骤重新核对。这次请求未启动安装。")
        link = t("返回引导")
        path = ROUTE + ("?lang=en" if english else "")
        return f"""<!doctype html><html lang="{"en" if english else "zh-Hans"}"><head>
        <meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
        <link rel="icon" href="{FAVICON}"><title>{title} · CPA Deck</title><style>{STYLE}</style></head>
        <body><main><h1>{title}</h1><p>{hint}</p><a href="{path}">{link}</a></main></body></html>""".encode()

    def actor(self, token):
        peer = self.auth.principal(token)
        if not peer or not peer["globalAdmin"] or peer.get("accessMode") != "https":
            return None
        return peer["memberId"]

    def ticket(self, actor, stamp):
        value = f"{actor}.{stamp}".encode()
        return f"{stamp}." + hmac.new(self.key, value, "sha256").hexdigest()

    def progress(self, state):
        self.state = state

    def storage_message(self, english):
        reason, area = self.storage_issue
        if reason not in storage.REASONS:
            return ""
        parts = (AREAS.get(area), storage.REASONS[reason])
        return " · ".join(TRANSLATIONS[text] if english else text for text in parts if text)

    def stopped(self, error):
        self.failed_at = self.state
        area = error.area if isinstance(error, storage.StorageError) else ""
        self.storage_issue = (storage.reason(error), area)
        self.state = "failed"
        print(
            "Setup stopped:",
            self.failed_at,
            type(error).__name__,
            self.storage_message(True),
            flush=True,
        )

    def run(self, actor, token):
        def approve():
            return self.actor(token) == actor and load(self.cfg.source) == self.cfg

        try:
            seed.install(self.cfg, self.registry, approve, self.progress)
        except Exception as err:
            self.stopped(err)
        else:
            self.state = "done"
            print("First pool installed and verified.", flush=True)
        finally:
            self.deadline = time.monotonic() + 300

    def start(self, actor, token, body):
        # Requests are serialized by HTTPServer. The worker owns all host mutations.
        if self.state != "ready" or time.monotonic() >= self.deadline:
            return False
        stamp = body.removeprefix(b"ticket=").partition(b".")[0]
        if len(stamp) != 10 or not stamp.isdigit() or not 0 <= time.time() - int(stamp) <= 120:
            return False
        expected = f"ticket={self.ticket(actor, int(stamp))}&confirm=yes".encode()
        if not hmac.compare_digest(body, expected) or self.actor(token) != actor:
            return False
        self.state = "check"
        self.worker = Thread(target=self.run, args=(actor, token), daemon=False)
        self.worker.start()
        return True


class Handler(BaseHTTPRequestHandler):
    timeout = 6

    def log_message(self, *args):
        pass

    def reply(self, code, body=b""):
        self.send_response(code)
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; img-src data:; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        if code == 303:
            self.send_header("Location", self.path)
        self.end_headers()
        if body:
            self.wfile.write(body)
        if code in (403, 404) and self.command == "POST":
            # A late form packet can reset an early refusal on close. Finish sending
            # the refusal first, then discard at most one bounded read without parsing.
            self.close_connection = True
            self.wfile.flush()
            try:
                self.connection.shutdown(socket.SHUT_WR)
                self.connection.settimeout(0.1)
                self.rfile.read1(self.server.app.max_body)
            except OSError:
                pass

    def handle_setup(self):
        app = self.server.app
        host = app.cfg.site.portal_host

        def values(name):
            return self.headers.get_all(name, [])

        if self.path not in (ROUTE, ROUTE + "?lang=en", ROUTE + "?lang=zh"):
            return self.reply(404)
        tokens = values("Cf-Access-Jwt-Assertion")
        if (
            values("Host") != [host]
            or values("X-Forwarded-Proto") != ["https"]
            or len(tokens) != 1
            or values("Transfer-Encoding")
            or values("Sec-Fetch-Site") not in ([], ["same-origin"], ["none"])
            and self.command == "POST"
        ):
            return self.reply(403)
        actor = app.actor(tokens[0])
        if not actor:
            return self.reply(403)
        if self.command == "GET":
            return self.reply(
                200,
                app.render(self.path.endswith("lang=en"), actor),
            )
        sizes = values("Content-Length")
        if (
            values("Origin") != ["https://" + host]
            or values("Content-Type") != ["application/x-www-form-urlencoded"]
            or len(sizes) != 1
            or len(sizes[0]) > len(str(app.max_body))
            or not sizes[0].isascii()
            or not sizes[0].isdigit()
            or not 0 < int(sizes[0]) <= app.max_body
        ):
            return self.reply(403)
        raw = self.rfile.read(int(sizes[0]))
        if len(raw) != int(sizes[0]) or not app.start(actor, tokens[0], raw):
            return self.reply(409, app.conflict(self.path.endswith("lang=en")))
        self.reply(303)

    do_GET = do_POST = handle_setup


class LocalServer(HTTPServer):
    def handle_error(self, request, client_address):
        # Never log headers, URL parameters, signed download URLs or third-party output.
        pass


def serve(cfg, slug):
    require(os.geteuid() == 0, "privileged installation required")
    # This dedicated CLI process must never follow a caller's remote Docker or systemd context.
    os.chdir("/")
    os.environ.clear()
    os.environ.update(
        PATH="/usr/sbin:/usr/bin:/sbin:/bin",
        LANG="C.UTF-8",
        HOME="/root",
        DOCKER_HOST="unix:///var/run/docker.sock",
    )
    registry = seed.first_registry(cfg, slug)
    seed.check_empty(cfg)
    preflight.proxy_tokens(cfg.paths)
    preflight.validate_roster(registry)
    trusted(cfg.paths.roster, private=True)
    # Use the tunnel's normal loopback destination while the permanent gateway is absent.
    with LocalServer(("127.0.0.1", cfg.site.portal_port), Handler) as server:
        server.timeout = 1
        app = server.app = Setup(cfg, registry)
        print("Open the Access-protected portal at /ops/setup/ within 15 minutes.", flush=True)
        while time.monotonic() < app.deadline or (app.worker and app.worker.is_alive()):
            server.handle_request()
    return 0 if app.state == "done" else 1
