"""Authenticated setup for either an existing local CPA or a new managed stack."""

from dataclasses import replace
from html import escape
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sys
from threading import Thread
import time
from urllib.parse import parse_qsl

from .. import __version__
from ..config import email, HOST, LABEL
from . import first_install, seed, settings, setup
from .settings import require

STYLE = (
    setup.STYLE
    + """
main{max-width:670px}h1{margin-top:26px}form{margin:0}header{font-size:15px}
.muted{font-size:15px;color:#9ea9ab}.route,.back{background:transparent;color:#e8eeeb}
.route{display:block;padding:20px;text-align:left;border:1px solid #41494c;margin:16px 0}
.route:hover,.back:hover{background:#1c2425}.route strong,.route small{display:block}
.route strong{font-size:20px}.route small{font-weight:400;color:#bdc7c8;font-size:15px;margin-top:7px}
.field{display:block;margin:22px 0}.field input{box-sizing:border-box;display:block;width:100%;
background:#151a1d;color:#fff;font:inherit;border:1px solid #495354;border-radius:8px;
padding:10px 12px;margin-top:6px}button{margin-top:10px}li{padding:9px 0}
li span{overflow-wrap:anywhere;text-align:right}.back{font-size:15px}input[type=checkbox]{flex-shrink:0}
"""
)
STATES = {
    "check": ("检查主机与端口", "Checking the host and ports"),
    "terminal": ("请回到服务器终端", "Return to the server terminal"),
    "deck": ("安装 CPA Deck", "Installing CPA Deck"),
    "download": ("下载并校验组件", "Downloading and verifying components"),
    "install": ("创建首池与本机服务", "Creating the first pool and local services"),
    "verify": ("核对服务与账本", "Checking services and ledger"),
    "portal": ("启动管理入口", "Starting the admin portal"),
    "done": ("安装完成", "Installation complete"),
    "failed": ("安装已停止", "Installation stopped"),
}


class Guide(setup.Setup):
    max_body = 768

    def __init__(self, cfg, owner, bundle):
        super().__init__(cfg, None)
        self.owner = owner
        self.bundle = bundle
        self.state = "choose"
        self.plan = None
        self.invalid = False

    def render(self, english, actor):
        def t(zh, en):
            return en if english else zh

        lang = t("zh-Hans", "en")
        path = setup.ROUTE + t("", "?lang=en")
        other = setup.ROUTE + t("?lang=en", "?lang=zh")
        state = self.state
        ticket = self.ticket(actor, int(time.time()))
        form = f'<form method="post" action="{path}"><input type="hidden" name="ticket" value="{ticket}">'
        back = f'{form}<button class="back" name="go" value="back">{t("返回选择", "Back to options")}</button></form>'
        refresh = ""
        step = {"choose": 1, "existing": 2, "new": 2, "confirm": 3}.get(state, 4)
        if state == "choose":
            title = t("你已经在使用 CPA 吗？", "Do you already use CPA?")
            body = f"""<p>{t("选择这台主机的情况。已有 Deck 请使用升级流程。", "Choose what is on this host. If Deck is installed, use the upgrade guide.")}</p>
            {form}<button class="route" name="go" value="existing"><strong>{t("已有 CPA，只接入 Deck", "Connect an existing CPA")}</strong>
            <small>{t("保留配置、账号和服务。只读接入本机 CPA v8，插件可选。", "Keep your services, accounts and settings. Read-only access to local CPA v8. Plugins optional.")}</small></button>
            <button class="route" name="go" value="new"><strong>{t("新主机，从零安装", "Start on a new host")}</strong>
            <small>{t("安装 Deck、CPA、Billing、Keeper 和官方管理页面。", "Install Deck, CPA, Billing, Keeper and the native management UI.")}</small></button></form>"""
        elif state in ("new", "existing"):
            fresh = state == "new"
            title = (
                t("创建第一个池", "Create the first pool")
                if fresh
                else t("连接本机 CPA", "Connect local CPA")
            )
            if fresh:
                note = t(
                    "需要 Linux x86-64、systemd、Docker Compose、socat 和 Nginx。仅准备本机入口，不修改 DNS 或申请证书。",
                    "Requires Linux x86-64, systemd, Docker Compose, socat and Nginx. Local endpoints only. No DNS or certificate changes.",
                )
                extra = f"""<label class="field">{t("预留的 API 域名", "Planned API hostname")}<input name="api" required maxlength="253" placeholder="api.example.com" autocapitalize="none" spellcheck="false"></label>
                <label><input type="checkbox" name="writes" value="yes">{t("启用账号、成员、Key、预算、管理员及组件维护，安装每日定时器。每个目标的备份和升级默认关闭。", "Enable account, member, key, budget, admin and component management. Install the daily timer. Backups and updates stay off until enabled for a target.")}</label>"""
            else:
                note = t(
                    "确认安装后，请在服务器终端输入本机端口和已核实的管理密钥。只验证一次，不会安装或改动 CPA、Billing 或 Keeper。",
                    "After confirmation, enter the local port and verified management key in the server terminal. One read-only check. CPA, Billing and Keeper stay untouched.",
                )
                extra = ""
            error = ""
            if self.invalid:
                error = (
                    t(
                        "请避开系统保留的池代号，并使用与管理域不同的 API 域名。",
                        "Use a non-reserved pool ID and a separate API hostname.",
                    )
                    if fresh
                    else t(
                        "池代号无效或被系统保留，请换一个，例如 spruce。",
                        "Invalid or reserved pool ID. Try a different ID, such as spruce.",
                    )
                )
            body = f"""<p>{note}</p><strong role="alert">{error}</strong>{form}
            <label class="field">{t("池代号 · 2–20 位小写字母和数字，以字母开头", "Pool ID · 2–20 lowercase letters and digits, starting with a letter")}<input name="slug" required pattern="[a-z][a-z0-9]{{1,19}}" maxlength="20" autocomplete="off" placeholder="spruce" autocapitalize="none"></label>
            {extra}<button name="go" value="review">{t("查看安装内容", "Review installation")}</button></form>{back}"""
        elif state == "confirm":
            mode, slug, api, writes = self.plan
            fresh = mode == "new"
            title = t("核对后安装", "Review and install")
            rows = [
                (t("管理域", "Admin domain"), self.cfg.site.portal_host),
                (t("池代号", "Pool ID"), slug),
                ("CPA Deck", __version__),
            ]
            if fresh:
                rows += [
                    ("API", api),
                    ("CLIProxyAPI", seed.CPA.version),
                    ("Billing", seed.BILLING.version),
                    ("Usage Keeper", seed.KEEPER_VERSION),
                    ("CPAMC", seed.PANEL.version),
                    (t("池端口", "Pool ports"), "8400 · 8410 · 8870 · 18400"),
                ]
            else:
                rows += [("CPA v8", t("复用现有服务", "Reuse existing service"))]
            if writes:
                rows += [
                    (
                        t("每日维护", "Daily maintenance"),
                        t("将安装，默认关闭", "Will install, off by default"),
                    )
                ]
            rows += [
                (t("管理入口", "Admin endpoint"), "127.0.0.1:" + ("18743" if fresh else "8740")),
                (
                    t("访问权限", "Permissions"),
                    t("管理读写", "Management writes") if writes else t("只读", "Read only"),
                ),
            ]
            details = "".join(f"<li>{k}<span>{escape(v)}</span></li>" for k, v in rows)
            confirm = (
                t(
                    "安装上述组件，开启本机服务和开机启动。",
                    "Install these components and enable their local services at boot.",
                )
                if fresh
                else t(
                    "仅安装 Deck 并设为开机启动。现有 CPA 不变。",
                    "Install only Deck and enable it at boot. Leave CPA unchanged.",
                )
            )
            body = f"""<ul>{details}</ul>{form}<label><input type="checkbox" name="confirm" value="yes" required>{confirm}</label>
            <button name="go" value="install">{t("确认并安装", "Confirm installation")}</button></form>{back}"""
        else:
            title = t(*STATES[state])
            if state == "done":
                fresh = self.plan[0] == "new"
                dest = "http://127.0.0.1:" + ("18743" if fresh else "8740")
                next_step = (
                    t(
                        "先进入号池，在 CPA 导入账号。在组件维护中按目标开启日备和升级。公网 API 与证书请单独配置。",
                        "Import accounts in CPA, then opt targets into backups or updates in Maintenance. Configure public API and TLS separately.",
                    )
                    if fresh and self.plan[3]
                    else t(
                        "已按只读模式安装。写入、维护、公网 API 与证书需单独启用。",
                        "Read-only setup. Enable writes, maintenance, public API and TLS separately.",
                    )
                    if fresh
                    else t(
                        "查看原有 Key。预算需要另接 Billing，历史用量需要 Keeper。",
                        "Review existing keys. Connect Billing for budgets and Keeper for usage history.",
                    )
                )
                body = f"""<p>{t("将管理域的 Tunnel 源站切换到", "Point the admin Tunnel at")} <strong>{dest}</strong></p>
                <p>{t("保留 Access 保护，打开", "Keep Access enabled and open")} <strong>/ops/</strong></p><p>{next_step}</p>"""
            elif state == "failed":
                body = f"""<p>{t("停止阶段", "Stopped during")} · {t(*STATES[self.failed_at])}</p>
                <p>{t("请检查终端提示、权限、端口、服务和已创建的文件。保留当前数据，不要反复认证或重新安装。", "Check the terminal, permissions, ports, services and files created so far. Preserve data and avoid repeated sign-in or installation attempts.")}</p>"""
            else:
                refresh = '<meta http-equiv="refresh" content="4">'
                hint = (
                    t(
                        "在终端输入端口和管理密钥，密钥不会发送到浏览器。",
                        "Enter the port and key in the terminal. The key stays off the browser.",
                    )
                    if state == "terminal"
                    else t(
                        "保持终端运行。此页面将自动刷新。",
                        "Keep the terminal open. This page refreshes automatically.",
                    )
                )
                body = f"<p>{hint}</p>"
        return f"""<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
        {refresh}<title>{title} · CPA Deck</title><style>{STYLE}</style></head><body><main><header>CPA Deck
        <a href="{other}">{t("English", "中文")}</a></header><p class="muted">{t("初始引导", "Getting started")} · {step} / 4</p>
        <h1 role="status">{title}</h1>{body}</main></body></html>""".encode()

    def start(self, actor, token, body):
        if self.worker or time.monotonic() >= self.deadline:
            return False
        try:
            pairs = parse_qsl(
                body.decode("ascii"), max_num_fields=5, strict_parsing=True, keep_blank_values=True
            )
            fields = dict(pairs)
            stamp = fields["ticket"].split(".")[0]
            if len(pairs) != len(fields) or not re.fullmatch("[0-9]{10}", stamp):
                return False
            if (
                not 0 <= time.time() - int(stamp) <= 120
                or not hmac.compare_digest(fields.pop("ticket"), self.ticket(actor, int(stamp)))
                or self.actor(token) != actor
            ):
                return False
            go = fields.pop("go")
        except (KeyError, TypeError, ValueError):
            return False
        self.invalid = False
        if go == "back" and not fields:
            self.state, self.plan = "choose", None
        elif self.state == "choose" and go in ("new", "existing") and not fields:
            self.state = go
        elif self.state in ("new", "existing") and go == "review":
            if set(fields) not in (
                ({"slug", "api"}, {"slug", "api", "writes"}) if self.state == "new" else ({"slug"},)
            ):
                return False
            slug, api = fields["slug"], fields.get("api", "").strip().lower()
            if fields.get("writes", "yes") != "yes":
                return False
            if (
                not re.fullmatch("[a-z][a-z0-9]{1,19}", slug)
                or slug in settings.RESERVED_SLUGS
                or (
                    self.state == "new"
                    and (
                        not re.fullmatch(HOST, api)
                        or len(api) > 253
                        or api == self.cfg.site.portal_host
                    )
                )
            ):
                self.invalid = True
            else:
                self.plan = (self.state, slug, api, "writes" in fields)
                self.state = "confirm"
        elif self.state == "confirm" and go == "install" and fields == {"confirm": "yes"}:
            self.state = "check"
            self.worker = Thread(target=self.run, args=(actor, token), daemon=False)
            self.worker.start()
        else:
            return False
        self.key = secrets.token_bytes(32)
        return True

    def run(self, actor, token):
        try:
            first_install.install(self, lambda: self.actor(token) == actor, self.progress)
        except Exception as exc:
            self.failed_at = self.state
            self.state = "failed"
            print("Install stopped:", self.failed_at, type(exc).__name__, flush=True)
        else:
            self.state = "done"
            print("Deck ready. Complete the Tunnel switch in the guide.", flush=True)
        finally:
            self.deadline = time.monotonic() + 300


def main():
    require(
        sys.platform == "linux" and os.geteuid() == 0 and sys.stdin.isatty() and len(sys.argv) == 4,
        "Linux terminal required",
    )
    os.umask(0o077)
    src, wheel, house = map(Path, sys.argv[1:])
    for directory in (src, house, Path.cwd()):
        settings.trusted(directory, directory=True)
    settings.trusted(Path.cwd(), directory=True, private=True)
    settings.trusted(wheel)
    require(wheel.name == f"cpa_deck-{__version__}-py3-none-any.whl", "wrong release")
    host = input("Access-protected admin hostname / 管理域名: ").strip().lower()
    team = input("Cloudflare Access team / 团队短名: ").strip().lower()
    aud = input("Application Audience / 应用 AUD: ").strip()
    owner = email(input("First administrator email / 总管理员邮箱: "))
    require(
        re.fullmatch(HOST, host)
        and len(host) <= 253
        and re.fullmatch(LABEL, team)
        and re.fullmatch("[a-f0-9]{64}", aud)
        and len(set(aud)) >= 8,
        "invalid Access settings",
    )
    roster = Path.cwd() / "owner.json"
    first_install.put(
        roster,
        json.dumps(
            dict(
                accounts={
                    owner: dict(
                        memberId="member-" + secrets.token_hex(16),
                        globalAdmin=True,
                        enabled=True,
                        identity="owner",
                        poolRoles={},
                    )
                }
            )
        ),
    )
    site = settings.Site(
        portal_host=host, api_host="", issuer=f"https://{team}.cloudflareaccess.com", audience=aud
    )
    cfg = settings.Config(
        site,
        replace(settings.Paths(), roster=str(roster)),
        settings.Features(),
        settings.Public(),
        settings.Gateway(),
        str(roster),
    )
    app = Guide(cfg, owner, (src, wheel, house))
    with setup.LocalServer(("127.0.0.1", 18742), setup.Handler) as server:
        server.app, server.timeout = app, 1
        print(
            f"Open https://{host}/ops/setup/ within 15 minutes. Keep this terminal open.",
            flush=True,
        )
        while time.monotonic() < app.deadline or (app.worker and app.worker.is_alive()):
            server.handle_request()
    return 0 if app.state == "done" else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        sys.exit("Setup failed: " + type(error).__name__)
