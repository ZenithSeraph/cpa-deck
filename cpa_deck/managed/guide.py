"""Authenticated setup for either an existing local CPA or a new managed stack."""

from dataclasses import replace
from functools import cache
from html import escape
from zoneinfo import available_timezones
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

from .. import __version__, schedules, update_setup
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
details{margin:12px 0}summary{cursor:pointer;color:#d8ddde;padding:6px 0}
fieldset{min-width:0;border:0;padding:0;margin:26px 0}legend{font-size:19px;font-weight:650;padding:0}
small{display:block;line-height:1.5;font-size:14px;color:#b3b5b6;margin-top:4px}
fieldset label{margin:0;padding:12px 0;align-items:flex-start;cursor:pointer}
input[type=checkbox]{width:18px;height:18px;margin:4px 0 0}label span{color:inherit}
.permissions,.schedules{margin-top:10px}.permissions label,.clock-row{border-top:1px solid #323435}
.maintenance-opt:has(input:not(:checked)) + .schedules{display:none}
.schedules>small{margin:12px 0}
.deck-plan:has(option[value=off]:checked,option[value=manual]:checked) .optional-clock{display:none}
.addons{margin:22px 0;padding:18px;border:1px solid #353839;border-radius:12px}
.addons h2{font-size:17px;margin:0 0 6px}.addons p{margin:6px 0 0;font-size:15px}
.addons .addon{display:grid;grid-template-columns:1fr auto;align-items:center;gap:4px 12px;
border-top:1px solid #303436;margin-top:12px;padding-top:12px}
.addon label{margin:0;align-items:center;font-weight:640;cursor:pointer;min-height:36px}
.addon input[type=checkbox]{margin:0}.addon a,.upstream a{font-size:14px;text-underline-offset:3px}
.addon small{grid-column:1/-1;margin:0 0 0 28px}.upstream{display:flex;gap:8px 16px;flex-wrap:wrap}
.addons:has(:checked)>.needs-reads{display:block}.needs-reads{display:none;padding-top:12px}
.clock-row{display:grid;grid-template-columns:minmax(108px,1fr) auto auto minmax(118px,auto);align-items:center;gap:8px 16px;padding:14px 0}
.clock-row label,.clock-row .field{margin:0;padding:0;font-size:15px;gap:7px}
.clock-row .field{color:#c1c5c5;font-size:14px}
.clock-row input[type=time]{min-width:0;max-width:100%;color-scheme:dark;font-size:16px;padding:6px}
.field select{display:block;width:100%;margin-top:6px;padding:10px 12px;color:#fff;background:#151a1d;border:1px solid #495354;border-radius:8px;font:inherit}
li span{overflow-wrap:anywhere;text-align:right}.back{font-size:15px}input[type=checkbox]{flex-shrink:0}
@media(max-width:660px){
  .clock-row{grid-template-columns:1fr 1fr;gap:12px 8px}.clock-row .field{grid-area:1/2}
  .clock-row input[type=time]{padding-inline:2px}.clock-row label{font-size:14px}
  li{flex-wrap:wrap;gap:3px 10px}li span{text-align:left}
}
"""
)
STATES = {
    "check": ("检查主机与端口", "Checking the host and ports"),
    "terminal": ("请回到服务器终端", "Return to the server terminal"),
    "addons": ("在终端确认已有插件", "Confirm existing add-ons in the terminal"),
    "connections": ("在终端连接已选组件", "Connect the selected add-ons in the terminal"),
    "deck": ("安装 CPA Deck", "Installing CPA Deck"),
    "download": ("下载并校验组件", "Downloading and verifying components"),
    "install": ("创建首池与本机服务", "Creating the first pool and local services"),
    "verify": ("核对服务与账本", "Checking services and ledger"),
    "portal": ("启动管理入口", "Starting the admin portal"),
    "done": ("安装完成", "Installation complete"),
    "failed": ("安装已停止", "Installation stopped"),
}


COMPONENTS = {"cpa": "CLIProxyAPI", "keeper": "Usage Keeper", "billing": "Billing"}
UPSTREAM = {
    "CLIProxyAPI": "router-for-me/CLIProxyAPI",
    "Key Billing": "haowang02/cpa-plugin-key-billing",
    "Usage Keeper": "Willxup/cpa-usage-keeper",
    "CPAMC": "router-for-me/Cli-Proxy-API-Management-Center",
}


def project(name, label=None):
    return f'<a href="https://github.com/{UPSTREAM[name]}" target="_blank" rel="noopener noreferrer" aria-label="{name} · GitHub">{label or name} ↗</a>'


@cache
def timezones():
    return tuple(
        sorted(
            name
            for name in {schedules.canonical_zone(z) for z in available_timezones()}
            if re.fullmatch(r"[A-Za-z0-9_+.-]+(?:/[A-Za-z0-9_+.-]+)+", name)
            and not name.startswith(("posix/", "right/"))
        )
    )


def default_zone():
    # Prefer the host's named zone. Always show it before requesting confirmation.
    if sys.platform == "linux":
        try:
            name = (
                Path("/etc/localtime")
                .resolve(strict=True)
                .relative_to("/usr/share/zoneinfo")
                .as_posix()
            )
            zone = schedules.canonical_zone(name)
            if zone in timezones():
                return zone
        except (OSError, ValueError):
            pass
    return "Etc/UTC"


class Guide(setup.Setup):
    max_body = 1536

    def __init__(self, cfg, owner, bundle):
        super().__init__(cfg, None)
        self.owner = owner
        self.bundle = bundle
        self.state = "choose"
        self.plan = None
        self.inputs = {}
        self.timezone = default_zone()
        self.options = frozenset()
        self.schedule = {}
        self.times = dict(settings.DEFAULT_MAINTENANCE_TIMES)
        self.price_time = ""
        self.codex_login = False
        self.invalid = False
        self.deck_mode = "off"
        self.deck_time = update_setup.DEFAULT_TIME
        self.connections = frozenset()

    def checked(self, name):
        return "checked" if name in self.inputs else ""

    def render(self, english, actor):
        def t(zh, en):
            return en if english else zh

        modes = {
            "off": t("关闭", "Off"),
            "manual": t("仅手动", "Manual only"),
            "check": t("每天检查，有新版再决定", "Check daily and ask before installing"),
            "upgrade": t("每天检查并自动安装", "Check and install daily"),
        }
        connections = " · ".join(
            label
            for key, label in (
                (
                    "billing",
                    "Key Billing"
                    if "ledger" in self.connections or self.state != "done"
                    else t("Key Billing（仅预算与并发）", "Key Billing (limits only)"),
                ),
                ("keeper", "Usage Keeper"),
            )
            if key in self.connections
        )
        permissions = {
            "writes": (
                t("成员、Key 与预算", "Members, keys and budgets"),
                t(
                    "允许管理本池的密钥、并发和限额，同步 Billing。",
                    "Manage pool keys, concurrency and limits. Sync with Billing.",
                ),
            ),
            "native_write": (
                t("添加 Codex 账号与原生管理", "Add Codex accounts and manage providers"),
                t(
                    "可在 Deck 通过 OAuth 添加 Codex 账号，也允许在官方面板中修改账号。需同时开启成员、Key 与预算。",
                    "Add Codex accounts through OAuth in Deck and edit accounts in native panels. Also enable members, keys and budgets.",
                ),
            ),
            "administrators": (
                t("管理员分配", "Admin access"),
                t("允许总管理员分配管理权限。", "Allow global admins to assign roles."),
            ),
            "quota_refresh": (
                t("自动刷新额度", "Automatic quota refresh"),
                t(
                    "定期通过 Keeper 更新账号额度。",
                    "Periodically refresh account quotas through Keeper.",
                ),
            ),
            "quota_guard": (
                t("账号自动启停", "Auto-pause & resume"),
                t(
                    "Codex 账号额度用尽时暂停，恢复后启用。需自动刷新额度。",
                    "Pause Codex accounts when quota runs out and resume when it recovers. Requires automatic quota refresh.",
                ),
            ),
            "banked_reset": (
                t("按账号重置额度", "Banked Reset"),
                t(
                    "允许本池管理员确认后消耗一次可用重置。",
                    "Pool admins can spend a reset credit after confirmation.",
                ),
            ),
            "host": (
                t("主机状态", "Host status"),
                t(
                    "仅总管理员可查看资源指标和告警。",
                    "Only global admins can see host metrics and alerts.",
                ),
            ),
        }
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
            <small>{t("保留配置、账号和服务。本机 CPA v8 默认只读，插件可选。", "Keep your services, accounts and settings. Local CPA v8 is read-only by default. Plugins optional.")}</small></button>
            <button class="route" name="go" value="new"><strong>{t("新主机，从零安装", "Start on a new host")}</strong>
            <small>{t("安装 Deck、CPA、Billing、Keeper 和官方管理页面。", "Install Deck, CPA, Billing, Keeper and the native management UI.")}</small></button></form>"""
        elif state in ("new", "existing"):
            fresh = state == "new"
            title = (
                t("创建第一个池", "Create the first pool")
                if fresh
                else t("连接本机 CPA", "Connect local CPA")
            )
            zones = "".join(
                f"<option {'selected' if zone == self.timezone else ''}>"
                f"{'UTC' if zone == 'Etc/UTC' else escape(zone)}</option>"
                for zone in timezones()
            )
            zone_field = f'<label class="field">{t("任务时区", "Schedule time zone")}<select name="timezone">{zones}</select></label>'
            if fresh:
                note = t(
                    "需要 Linux x86-64、systemd、Docker Compose、socat 和 Nginx。仅准备本机入口，不修改 DNS 或申请证书。",
                    "Requires Linux x86-64, systemd, Docker Compose, socat and Nginx. Local endpoints only. No DNS or certificate changes.",
                )
                choices = "".join(
                    f'<label><input type="checkbox" name="{name}" value="yes" {self.checked(name)}><span>{title}<small>{description}</small></span></label>'
                    for name, (title, description) in permissions.items()
                )
                clocks = ""
                for key, name in COMPONENTS.items():
                    clocks += f"""<div class="clock-row"><strong>{name}</strong>
                    <label><input type="checkbox" name="{key}_backups" value="yes" {self.checked(key + "_backups")}>{t("每日备份", "Daily backup")}</label>
                    <label><input type="checkbox" name="{key}_updates" value="yes" {self.checked(key + "_updates")}>{t("自动升级", "Auto-update")}</label>
                    <label class="field">{t("时间", "Time")}<input type="time" step="300" name="{key}" value="{self.times[key][:5]}" required></label></div>"""
                sources = "".join(project(name) for name in UPSTREAM)
                extra = f"""<div class="upstream">{sources}</div><small>{t("登录使用 Cloudflare Access。每个池自动生成独立的 CPA 和 Keeper 强凭据，无需另设密码。", "Sign in with Cloudflare Access. Each pool gets separate, randomly generated CPA and Keeper credentials. No extra password to set.")}</small><label class="field">{t("预留的 API 域名", "Planned API hostname")}<input name="api" required maxlength="253" placeholder="api.example.com" autocapitalize="none" spellcheck="false" value="{escape(self.inputs.get("api", ""))}"></label>
                {zone_field}
                <fieldset><legend>{t("可选权限", "Optional permissions")}</legend>
                <small>{t("默认仅查看。要在 Deck 添加 Codex 账号并发放 Key，请同时选择下方前两项。", "View only by default. To add Codex accounts and issue keys in Deck, select both of the first two permissions.")}</small>
                <div class="permissions">{choices}</div></fieldset>
                <fieldset><legend>{t("组件维护", "Component maintenance")}</legend>
                <label class="maintenance-opt"><input type="checkbox" name="maintenance" value="yes" {self.checked("maintenance")}><span>{t("允许总管理员维护组件", "Allow global admins to maintain components")}<small>{t("允许手动维护和调整排程。各项自动任务需分别勾选。", "Allow manual maintenance and schedule editing. Choose automated tasks separately.")}</small></span></label>
                <div class="schedules"><small>{t("按当地时间选择 5 分钟整点。升级会从项目官方渠道检查稳定版，验证恢复点后逐项切换。服务可能短暂中断。", "Use five-minute intervals in local time. Updates check official stable releases and verify recovery points before switching. Service may briefly pause.")}</small>
                {clocks}
                <div class="clock-row"><label><input type="checkbox" name="prices" value="yes" {self.checked("prices")}><span>{t("每日刷新 Billing 参考价", "Refresh Billing reference prices daily")}<small>{t("不改自定义价格或历史账本。", "Leaves custom prices and past charges unchanged.")}</small></span></label>
                <label class="field">{t("时间", "Time")}<input type="time" step="300" name="price_time" value="{escape(self.inputs.get("price_time", "04:50"))}"></label></div>
                <small>{t("每项操作覆盖全部启用池。新增号池后需要重新确认自动任务。", "Each action covers all active pools. Reconfirm schedules after adding a pool.")}</small></div></fieldset>"""
            else:
                note = t(
                    "保留现有 CPA。确认后在服务器终端输入本机端口和管理密钥。默认只读。",
                    "Keep your existing CPA. After review, enter its local port and management key in the terminal for read-only access by default.",
                )
                addons = "".join(
                    f'<div class="addon"><label><input type="checkbox" name="{key}" value="yes" {self.checked(key)}>{name}</label>{project(name, "GitHub")}<small>{description}</small></div>'
                    for key, name, description in (
                        (
                            "billing",
                            "Key Billing",
                            t(
                                "查看预算、并发上限和近 24/72 小时的用量与费用。",
                                "See budgets, concurrency limits, usage and costs for the last 24/72 hours.",
                            ),
                        ),
                        (
                            "keeper",
                            "Usage Keeper",
                            t(
                                "从缓存查看账号和套餐的剩余额度。",
                                "See cached quota by account and plan.",
                            ),
                        ),
                    )
                )
                extra = f"""<div class="upstream"><strong>CLIProxyAPI</strong><span>{t("必需 · 本机 v8", "Required · local v8")}</span>{project("CLIProxyAPI", "GitHub")}</div>
                <aside class="addons" aria-labelledby="addon-title">
                <h2 id="addon-title">{t("接入已有插件（可选）", "Connect existing add-ons (optional)")}</h2>
                <p>{t("取消未安装的项目。两个都不选也能查看 CPA 的 Key，不会安装或更改插件。", "Uncheck anything you don't have. CPA keys work without add-ons. Nothing here installs or changes them.")}</p>
                {addons}
                <small class="needs-reads">{t("所选组件需数据库只读权限。路径、端口和密码只在终端输入，允许跳过。", "Selected add-ons need database read access. Enter paths, ports and passwords in the terminal, or skip them.")}</small>
                </aside><label><input type="checkbox" name="codex_login" value="yes" {self.checked("codex_login")}><span>{t("允许添加 Codex 账号", "Allow adding Codex accounts")}<small>{t("本池管理员可通过 CPA 登录并保存账号。不开放其他写入。", "Administrators of this pool may link Codex accounts through CPA. Other writes stay off.")}</small></span></label>"""
            options = "".join(
                f'<option value="{key}" {"selected" if key == self.deck_mode else ""}>{label}</option>'
                for key, label in modes.items()
            )
            extra += f"""<fieldset class="deck-plan"><legend>{t("Deck 自身更新", "Deck updates")}</legend>
            <label class="field">{t("更新方式", "Update mode")}<select name="deck_mode">{options}</select></label>
            <small>{t("仅总管理员。启用后，独立的系统服务可从官方 GitHub 获取稳定版。安装会短暂重启 Deck。", "Global admins only. A separate system service can fetch stable releases from the official GitHub project. Installing briefly restarts Deck.")}</small>
            <div class="optional-clock">{"" if fresh else zone_field}
            <label class="field">{t("每日时间 · 5 分钟一档", "Daily time · 5-minute steps")}<input type="time" step="300" name="deck_time" value="{escape(self.deck_time)}" required></label></div></fieldset>"""
            error = ""
            if self.invalid == "slug":
                error = t(
                    "请填写有效且未被保留的池代号，例如 spruce。",
                    "Enter a valid, non-reserved pool ID, such as spruce.",
                )
            if self.invalid == "host":
                error = t(
                    "请填写不同于管理域的 API 域名，例如 api.example.com。",
                    "Enter an API hostname different from the admin domain, such as api.example.com.",
                )
            if self.invalid == "zone":
                error = t("请从列表中选择时区。", "Choose a time zone from the list.")
            if self.invalid == "requires":
                error = t(
                    "原生写入需要成员、Key 与预算功能。账号自动启停需要自动刷新额度。",
                    "Native writes require member, key and budget management. Auto-pause and resume requires automatic quota refresh.",
                )
            if self.invalid == "times":
                error = t(
                    "请按 5 分钟一档，分别选择不同的有效时间。",
                    "Choose distinct times in five-minute steps.",
                )
            # A CSS-hidden time input still participates in browser validation.
            # Review validates only active settings on the server. The separate
            # installation form still requires explicit browser confirmation.
            body = f"""<p>{note}</p><strong role="alert">{error}</strong>{form}
            <label class="field">{t("池代号 · 2–20 位小写字母和数字，以字母开头", "Pool ID · 2–20 lowercase letters and digits, starting with a letter")}<input name="slug" required pattern="[a-z][a-z0-9]{{1,19}}" maxlength="20" autocomplete="off" placeholder="spruce" autocapitalize="none" value="{escape(self.inputs.get("slug", ""))}"></label>
            {extra}<button name="go" value="review" formnovalidate>{t("查看安装内容", "Review installation")}</button></form>{back}"""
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
                rows += [("CPA v8", t("必需 · 复用现有服务", "Required · reuse existing service"))]
                rows.append(
                    (t("已有插件", "Existing add-ons"), connections or t("仅 CPA", "CPA only"))
                )
            if fresh:
                rows.append((t("站点时区", "Site time zone"), self.timezone))
                enabled = [
                    title
                    for name, (title, _) in permissions.items()
                    if (writes if name == "writes" else name in self.options)
                ]
                rows.append(
                    (
                        t("可选权限", "Optional permissions"),
                        " · ".join(enabled) or t("未开启", "Off"),
                    )
                )
                if "maintenance" in self.options:
                    rows.append(
                        (
                            t("组件维护", "Component maintenance"),
                            t("仅总管理员", "Global admins only"),
                        )
                    )
                    for key, component_label in COMPONENTS.items():
                        flags = self.schedule.get(key, {})
                        labels = []
                        if flags.get("backups"):
                            labels.append(t("每日备份", "Daily backup"))
                        if flags.get("updates"):
                            labels.append(t("自动升级", "Auto-update"))
                        rows.append(
                            (
                                component_label,
                                " · ".join([self.times[key][:5], *labels])
                                if labels
                                else t("仅手动", "Manual only"),
                            )
                        )
                else:
                    rows.append((t("组件维护", "Component maintenance"), t("未开启", "Off")))
                if self.price_time:
                    rows.append(
                        (
                            t("每日刷新 Billing 参考价", "Refresh Billing reference prices daily"),
                            self.price_time[:5],
                        )
                    )
            deck = modes[self.deck_mode]
            if self.deck_mode in ("check", "upgrade"):
                deck += " · " + self.deck_time + " " + self.timezone
            rows.append((t("Deck 自身更新", "Deck updates"), deck))
            rows += [
                (t("管理入口", "Admin endpoint"), "127.0.0.1:" + ("18743" if fresh else "8740")),
                (
                    t("访问权限", "Permissions"),
                    t("管理读写", "Management writes")
                    if writes or self.options - {"host", "quota_refresh"}
                    else t("仅添加 Codex 账号", "Add Codex accounts only")
                    if not fresh and self.codex_login
                    else t("只读", "Read only"),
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
                        "已应用所选权限和维护计划。公网 API 与证书需另行配置。",
                        "Your permissions and schedules are configured. Set up the public API and TLS separately.",
                    )
                    if fresh and (self.plan[3] or self.options)
                    else t(
                        "已按只读模式安装。写入、维护、公网 API 与证书需单独启用。",
                        "Read-only setup. Enable writes, maintenance, public API and TLS separately.",
                    )
                    if fresh
                    else t(
                        "已只读接入现有 CPA。按需在池配置中连接 Billing 及其账本查看用量与费用，连接 Keeper 查看账号额度。",
                        "Your existing CPA is connected in read-only mode. To see usage and costs, connect Billing and its ledger in the pool settings. For account quotas, connect Keeper.",
                    )
                )
                if not fresh and connections:
                    next_step = t(
                        "已保存以下只读连接。进入号池概览核对实际读取状态。",
                        "Saved the following read-only connections. Check their live status in Pool overview.",
                    )
                if not fresh and self.codex_login:
                    next_step = t(
                        "进入「号池概览」点击「添加 Codex 账号」，按提示完成授权。其余功能仍为只读。",
                        "Choose Add Codex account in Pool overview to authorize an account. Everything else remains read-only.",
                    )
                body = f"""<p>{t("将管理域的 Tunnel 源站切换到", "Point the admin Tunnel at")} <strong>{dest}</strong></p>
                <p>{t("保留 Access 保护，打开", "Keep Access enabled and open")} <strong>/ops/</strong></p><p>{next_step}</p>"""
                if fresh:
                    if "native_write" in self.options:
                        account = t(
                            "在「号池概览」点「添加第一个 Codex 账号」，在 OpenAI 完成授权，再粘贴浏览器地址栏里的完整回调地址。",
                            "In Pool overview, choose Add the first Codex account. Sign in with OpenAI, then paste the full callback URL from the address bar.",
                        )
                    else:
                        account = t(
                            "空池还不能处理模型请求。请在 CPA 添加上游账号，或先在托管配置开启密钥、预算和原生管理写入，再到「号池概览」添加 Codex 账号。",
                            "An empty pool cannot serve model requests. Add an account in CPA, or enable key, budget and native management writes in the managed settings to add Codex in Pool overview.",
                        )
                    keys = (
                        t(
                            "进入「成员与密钥」，为成员发放 Key，按需设置预算与并发。",
                            "Open Members & keys to issue a key and optionally set a budget and concurrency limit.",
                        )
                        if self.plan[3]
                        else t(
                            "发放 Key 和设置限额前，请先启用成员、Key 与预算权限。",
                            "Enable members, keys and budgets before issuing keys or setting limits.",
                        )
                    )
                    usage = t(
                        "有请求后，到「用量统计」查看记录。",
                        "After the first request, check Usage for activity.",
                    )
                    body += f"<ol><li>{account}</li><li>{keys}</li><li>{usage}</li></ol>"
                if not fresh and connections:
                    body += f"<p><strong>{connections}</strong></p>"
            elif state == "failed":
                body = f"""<p>{t("停止阶段", "Stopped during")} · {t(*STATES[self.failed_at])}</p>
                <p>{t("请检查终端提示、权限、端口、服务和已创建的文件。保留当前数据，不要反复认证或重新安装。", "Check the terminal, permissions, ports, services and files created so far. Preserve data and avoid repeated sign-in or installation attempts.")}</p>"""
                if self.failed_at == "addons":
                    body += f"<p>{t('尚未安装 Deck。请核对插件与端口，也可以重新打开引导取消勾选。', 'Deck has not been installed. Check add-ons and ports or restart setup with those options unchecked.')}</p>"
            else:
                refresh = '<meta http-equiv="refresh" content="4">'
                hint = (
                    t(
                        "终端会询问数据库路径。使用当前池的只读文件。如需跳过，请在路径提示处输入 SKIP。",
                        "Enter the read-only database path for this pool in the terminal. Enter SKIP at a path prompt to skip that connection.",
                    )
                    if state == "connections"
                    else t(
                        "按终端提示核对插件。未安装时可输入 SKIP 跳过，不会自动安装。",
                        "Follow the terminal prompts. Enter SKIP for an unavailable add-on. Nothing will be installed for it.",
                    )
                    if state == "addons"
                    else t(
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
        {refresh}<link rel="icon" href="{setup.FAVICON}"><title>{title} · CPA Deck</title><style>{STYLE}</style></head><body><main><header><span class="wordmark">{setup.MARK}CPA Deck</span>
        <a href="{other}">{t("English", "中文")}</a></header><p class="muted">{t("初始引导", "Getting started")} · {step} / 4</p>
        <h1 role="status">{title}</h1>{body}</main></body></html>""".encode()

    def conflict(self, english):
        title = "This form is out of date" if english else "此表单已失效"
        hint = (
            "Review the current step before continuing."
            if english
            else "请重新核对当前步骤后继续。"
        )
        link = "Return to setup" if english else "返回引导"
        path = setup.ROUTE + ("?lang=en" if english else "")
        return f"""<!doctype html><html lang="{"en" if english else "zh-Hans"}"><head>
        <meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
        <title>{title}</title><style>{STYLE}</style></head>
        <body><main><h1>{title}</h1><p>{hint}</p><a href="{path}">{link}</a></main></body></html>""".encode()

    def start(self, actor, token, body):
        if self.worker or time.monotonic() >= self.deadline:
            return False
        try:
            pairs = parse_qsl(
                body.decode("ascii"), max_num_fields=26, strict_parsing=True, keep_blank_values=True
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
        if go == "back" and not fields and self.state in ("confirm", "existing", "new"):
            if self.state == "confirm":
                # Restore only the form. A revised plan needs a new review and confirmation.
                self.state = self.plan[0]
                self.inputs["slug"] = self.plan[1]
            else:
                self.state = "choose"
                self.inputs = {}
                self.times = dict(settings.DEFAULT_MAINTENANCE_TIMES)
                self.deck_mode = "off"
                self.deck_time = update_setup.DEFAULT_TIME
            self.plan = None
            self.connections = frozenset()
            self.options = frozenset()
            self.schedule = {}
        elif self.state == "choose" and go in ("new", "existing") and not fields:
            self.state = go
            if go == "existing":
                self.inputs = {"billing": "yes", "keeper": "yes"}
        elif self.state in ("new", "existing") and go == "review":
            times = dict(settings.DEFAULT_MAINTENANCE_TIMES)
            mode = fields.pop("deck_mode", "off")
            if mode not in ("off", "manual", "check", "upgrade"):
                return False
            self.codex_login = False
            if self.state == "existing" and "codex_login" in fields:
                if fields.pop("codex_login") != "yes":
                    return False
                self.codex_login = True
            if self.state == "existing" and (
                fields.keys() - {"slug", "billing", "keeper", "deck_time", "timezone"}
                or "slug" not in fields
                or any(fields[k] != "yes" for k in fields.keys() & {"billing", "keeper"})
            ):
                return False
            self.options = frozenset()
            self.schedule = {}
            self.price_time = ""
            self.deck_mode = mode
            clock = fields.pop("deck_time", update_setup.DEFAULT_TIME)
            self.deck_time = update_setup.DEFAULT_TIME
            if mode in ("check", "upgrade"):
                if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][05]", clock):
                    self.invalid = "times"
                else:
                    self.deck_time = clock
            proposed_zone = schedules.canonical_zone(fields.pop("timezone", self.timezone))
            if proposed_zone not in timezones():
                self.invalid = "zone"
            else:
                self.timezone = proposed_zone
            if self.state == "new":
                options = first_install.OPTIONS | {"writes"}
                choices = {
                    key + "_" + feature for key in COMPONENTS for feature in ("backups", "updates")
                }
                if (
                    not {"slug", "api"}
                    <= fields.keys()
                    <= {"slug", "api", "timezone", "prices", "price_time"}
                    | times.keys()
                    | choices
                    | options
                ):
                    return False
                if any(
                    fields[k] != "yes" for k in fields.keys() & (options | choices | {"prices"})
                ):
                    return False
                if times.keys() & fields.keys() and not times.keys() <= fields.keys():
                    return False
                self.inputs = fields.copy()
                self.options = frozenset(fields.keys() & first_install.OPTIONS)
                if ("native_write" in fields and "writes" not in fields) or (
                    "quota_guard" in fields and "quota_refresh" not in fields
                ):
                    self.invalid = "requires"
                if "maintenance" in fields:
                    for key in times:
                        value = fields.get(key, times[key])
                        times[key] = value + ":00" if len(value) == 5 else value
                        selected = {f: key + "_" + f in fields for f in ("backups", "updates")}
                        if any(selected.values()):
                            self.schedule[key] = selected
                    try:
                        settings.validate_times(times)
                        require(
                            all(
                                x.endswith((":00")) and int(x[3:5]) % 5 == 0 for x in times.values()
                            ),
                            "times",
                        )
                        if "prices" in fields:
                            stamp = fields.get("price_time", "")
                            require(
                                re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][05]", stamp)
                                and stamp + ":00" not in times.values(),
                                "times",
                            )
                            self.price_time = stamp + ":00"
                        if mode in ("check", "upgrade"):
                            require(
                                self.deck_time + ":00" not in (*times.values(), self.price_time),
                                "times",
                            )
                    except settings.ValidationError:
                        self.invalid = "times"
                        # Keep valid entries visible while the user resolves a conflict.
                        for k, v in times.items():
                            if re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][05]:00", v):
                                self.times[k] = v
                    else:
                        self.times = times
                else:
                    self.times = times
                    for key in choices | {"prices", "price_time"}:
                        self.inputs.pop(key, None)
            else:
                self.inputs = fields.copy()
                self.connections = frozenset(fields.keys() - {"slug"})
                if self.codex_login:
                    self.inputs["codex_login"] = "yes"
            slug, api = fields["slug"], fields.get("api", "").strip().lower()
            if not re.fullmatch("[a-z][a-z0-9]{1,19}", slug) or slug in settings.RESERVED_SLUGS:
                self.invalid = "slug"
            elif self.state == "new" and (
                not re.fullmatch(HOST, api) or len(api) > 253 or api == self.cfg.site.portal_host
            ):
                self.invalid = "host"
            elif not self.invalid:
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
