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
.route,.back{line-height:1.4}.route small{line-height:1.55}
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
.addon input[type=checkbox]{margin:0}.addon a,.upstream a{display:inline-flex;align-items:center;min-height:36px;font-size:14px;text-underline-offset:3px}
.addon small{grid-column:1/-1;margin:0 0 0 28px}.upstream{display:flex;gap:0 16px;flex-wrap:wrap}
.addons:has(:checked)>.needs-reads{display:block}.needs-reads{display:none;padding-top:12px}
.clock-row{display:grid;grid-template-columns:minmax(108px,1fr) auto auto minmax(118px,auto);align-items:center;gap:8px 16px;padding:14px 0}
.clock-row label,.clock-row .field{margin:0;padding:0;font-size:15px;gap:7px}
.clock-row .field{color:#c1c5c5;font-size:14px}
.clock-row input[type=time]{min-width:0;max-width:100%;color-scheme:dark;font-size:16px;padding:6px}
.field select,.field input{color-scheme:dark;min-width:0}
.field input[aria-invalid]{border-color:#ffb8a0}
.field small.time-error{display:block;color:#ffb8a0;font-size:14px;max-width:16ch}
.field small{margin-top:6px}.deck-plan .field{margin:12px 0}
.prep{border-block:1px solid #323c3c;margin-top:24px}
.prep summary{min-height:44px;padding:10px 0;font-weight:600}
.prep p,.prep a{font-size:15px;overflow-wrap:anywhere}
.prep a,.open-guide{display:inline-block;min-height:44px;padding-block:10px;text-underline-offset:4px}
.destination{margin:20px 0;padding:16px;background:#161e20;border:1px solid #34403f;border-radius:12px}
.destination strong{display:block;color:#fff;user-select:all;font-size:17px}
.destination p{margin:0 0 6px}.destination a{overflow-wrap:anywhere}
.next{padding-left:1.35em;margin:12px 0}
.next li{display:list-item;padding:10px 0;min-height:0;line-height:1.55}
.next li::marker{color:#97d9c8;font-weight:650}
[role=alert]:not(:empty){display:block;margin:16px 0;color:#ffcf91}
@media(max-width:480px){
  main{margin:22px auto;padding:0 16px}h1{margin-top:18px}
  .route,.addons{padding:15px}.route strong{font-size:18px}
  .route small,.field small,.prep p{font-size:14px}
  .field{margin:16px 0}fieldset{margin:22px 0}
}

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


def instructions(english):
    page = "ACCESS_EN" if english else "ACCESS"
    title = "Illustrated walkthrough" if english else "打开图文教程"
    href = f"https://github.com/ZenithSeraph/cpa-deck/blob/v{__version__}/docs/{page}.md"
    return f'<a href="{href}" target="_blank" rel="noopener noreferrer">{title} ↗</a>'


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
        self.tibosay = False
        self.invalid = False
        self.clock_errors = {}
        self.port_unavailable = False
        self.deck_mode = "off"
        self.deck_time = update_setup.DEFAULT_TIME
        self.connections = frozenset()
        self.draft = None

    def render(self, english, actor):
        def t(zh, en):
            return en if english else zh

        modes = {
            "off": t("关闭", "Off"),
            "manual": t("仅手动", "Manual only"),
            "check": t("每天只检查", "Daily check only"),
            "upgrade": t("每天检查并安装", "Daily auto-update"),
        }
        deck = modes[self.deck_mode]
        if self.deck_mode in ("check", "upgrade"):
            deck += " · " + self.deck_time + " " + self.timezone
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
                t("添加账号与修改官方面板配置", "Add accounts and edit panel settings"),
                t(
                    "允许在 Deck 授权添加上游账号。总管理员还可修改 CPA、Keeper 和 Billing 配置。需同时开启「成员、Key 与预算」。",
                    "Allow upstream sign-in in Deck. The owner can also change CPA, Keeper and Billing settings. Also enable Members, keys and budgets.",
                ),
            ),
            "administrators": (
                t("管理员分配", "Admin access"),
                t("仅总管理员可指派池管理员。", "Let the owner assign pool admins."),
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
                    "主机指标仅总管理员可见。读取 CPA 日志，向各池管理员展示本池异常汇总。",
                    "Host metrics are owner-only. Deck reads CPA logs for pool admins to see incident summaries for their own pools.",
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
            body = f"""<p>{t("终端指定的邮箱是唯一总管理员。已有 Deck 请走升级流程。", "The email entered in the terminal is the only global admin. Already have Deck? Use the upgrade guide.")}</p>
            {form}<button class="route" name="go" value="existing"><strong>{t("已有 CPA，只接入 Deck", "Connect an existing CPA")}</strong>
            <small>{t("保留配置、账号和服务。本机 CPA v8 默认只读，插件可选。", "Keep your services, accounts and settings. Local CPA v8 is read-only by default. Plugins optional.")}</small></button>
            <button class="route" name="go" value="new"><strong>{t("新主机，从零安装", "Start on a new host")}</strong>
            <small>{t("安装 Deck、CPA、Billing、Keeper 和官方管理页面。", "Install Deck, CPA, Billing, Keeper and the native management UI.")}</small></button></form>
            <details class="prep"><summary>{t("域名与 Cloudflare Access 怎么接？", "Domains and Cloudflare Access")}</summary>
            <p>{t("Deck 推荐让团队门户（App Launcher）和管理应用共用一个邮箱组。先只加总管理员，保护整个管理域。团队短名和应用 AUD 在终端填写。", "Deck recommends one email group for the App Launcher and the admin app. Start with the owner only and protect the entire admin hostname. Enter the team name and application AUD in the terminal.")}</p>
            <p>{t("已有通行密钥可直接登录。用邮箱时，先用邮箱验证码进入团队门户，在 Account → Account 登记验证器，再用邮箱验证码和动态码登录 Deck。", "Sign in with an existing passkey. For email sign-in, enter the team portal with an email PIN, enroll an authenticator under Account → Account, then sign in to Deck with your PIN and authenticator code.")}</p>
            <p>{t("向导临时使用本机 18742 端口。安装后按完成页切换 Tunnel。模型 API 用独立域名，公开页可选且默认关闭。", "This wizard uses local port 18742. Change the Tunnel destination after installation. Use a separate API hostname. The optional public page starts off.")}</p>
            {instructions(english)}</details>"""
        elif state in ("new", "existing"):
            fresh = state == "new"
            draft = self.draft or {}
            inputs = self.inputs if self.draft is None else draft
            zone_name = draft.get("timezone", self.timezone)

            def checked(name):
                return "checked" if name in inputs else ""

            def clock_input(name, default):
                value = inputs.get(name, default)
                if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
                    value = ""
                attrs = " required" if name != "price_time" else ""
                help_text = ""
                if self.draft is None and name in self.clock_errors:
                    attrs += f' aria-invalid="true" aria-describedby="{name}-error"'
                    reason = (
                        t("与其他任务重复", "Time already in use")
                        if self.clock_errors[name] == "duplicate"
                        else t("请按 5 分钟一档填写", "Use a 5-minute step")
                    )
                    help_text = f'<small class="time-error" id="{name}-error">{reason}</small>'
                return (
                    f'<input type="time" min="00:00" step="300" name="{name}" '
                    f'value="{escape(value)}"{attrs}>{help_text}'
                )

            title = (
                t("创建第一个池", "Create the first pool")
                if fresh
                else t("连接本机 CPA", "Connect local CPA")
            )
            zones = "".join(
                f"<option {'selected' if zone == zone_name else ''}>"
                f"{'UTC' if zone == 'Etc/UTC' else escape(zone)}</option>"
                for zone in timezones()
            )
            zone_field = f'<label class="field">{t("Deck 时区", "Deck time zone")}<select name="timezone">{zones}</select></label>'
            if fresh:
                note = t(
                    "需要 Linux x86-64、systemd、Docker Compose、socat 和 Nginx。仅准备本机入口，不修改 DNS 或申请证书。",
                    "Requires Linux x86-64, systemd, Docker Compose, socat and Nginx. Local endpoints only. No DNS or certificate changes.",
                )
                choices = "".join(
                    f'<label><input type="checkbox" name="{name}" value="yes" {checked(name)}><span>{title}<small>{description}</small></span></label>'
                    for name, (title, description) in permissions.items()
                )
                clocks = ""
                for key, name in COMPONENTS.items():
                    clocks += f"""<div class="clock-row"><strong>{name}</strong>
                    <label><input type="checkbox" name="{key}_backups" value="yes" {checked(key + "_backups")}>{t("每日备份", "Daily backup")}</label>
                    <label><input type="checkbox" name="{key}_updates" value="yes" {checked(key + "_updates")}>{t("自动升级", "Auto-update")}</label>
                    <label class="field">{t("时间", "Time")}{clock_input(key, self.times[key][:5])}</label></div>"""
                sources = "".join(project(name) for name in UPSTREAM)
                extra = f"""<div class="upstream">{sources}</div><small>{t("登录使用 Cloudflare Access。每个池自动生成独立的 CPA 和 Keeper 强凭据，无需另设密码。", "Sign in with Cloudflare Access. Each pool gets separate, randomly generated CPA and Keeper credentials. No extra password to set.")}</small><label class="field">{t("模型 API 域名", "Model API hostname")}<input name="api" required maxlength="253" placeholder="api.example.com" autocapitalize="none" spellcheck="false" value="{escape(inputs.get("api", ""))}"><small>{t("只填域名，须与管理域分开。模型请求经网关进入对应号池。", "Enter a hostname only. Use a different domain from the admin portal. Your gateway routes model traffic to the pool.")}</small></label>
                <fieldset><legend>{t("可选权限", "Optional permissions")}</legend>
                <small>{t("默认仅查看。要在 Deck 添加 Codex 账号并发放 Key，请同时选择下方前两项。", "View only by default. To add Codex accounts and issue keys in Deck, select both of the first two permissions.")}</small>
                <div class="permissions">{choices}</div></fieldset>
                <fieldset><legend>{t("组件维护", "Component maintenance")}</legend>
                <label class="maintenance-opt"><input type="checkbox" name="maintenance" value="yes" {checked("maintenance")}><span>{t("允许总管理员维护组件", "Allow the owner to maintain components")}<small>{t("允许手动维护和调整排程。各项自动任务需分别勾选。", "Allow manual maintenance and schedule editing. Choose automated tasks separately.")}</small></span></label>
                <div class="schedules"><small>{t("按当地时间选择 5 分钟整点。升级会从项目官方渠道检查稳定版，验证恢复点后逐项切换。服务可能短暂中断。", "Use five-minute intervals in local time. Updates check official stable releases and verify recovery points before switching. Service may briefly pause.")}</small>
                {clocks}
                <div class="clock-row"><label><input type="checkbox" name="prices" value="yes" {checked("prices")}><span>{t("每日刷新 Billing 参考价", "Refresh Billing reference prices daily")}<small>{t("不改自定义价格或历史账本。", "Leaves custom prices and past charges unchanged.")}</small></span></label>
                <label class="field">{t("时间", "Time")}{clock_input("price_time", "04:50")}</label></div>
                <small>{t("每项操作覆盖全部启用池。新增号池后需要重新确认自动任务。", "Each action covers all active pools. Reconfirm schedules after adding a pool.")}</small></div></fieldset>"""
            else:
                note = t(
                    "保留现有 CPA。确认后在服务器终端输入本机端口和管理密钥。默认只读。",
                    "Keep your existing CPA. After review, enter its local port and management key in the terminal for read-only access by default.",
                )
                addons = "".join(
                    f'<div class="addon"><label><input type="checkbox" name="{key}" value="yes" {checked(key)}>{name}</label>{project(name, "GitHub")}<small>{description}</small></div>'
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
                </aside><label><input type="checkbox" name="codex_login" value="yes" {checked("codex_login")}><span>{t("允许添加 Codex 账号", "Allow adding Codex accounts")}<small>{t("本池管理员可通过 CPA 登录并保存账号。不开放其他写入。", "Administrators of this pool may link Codex accounts through CPA. Other writes stay off.")}</small></span></label>"""
            options = "".join(
                f'<option value="{key}" {"selected" if key == draft.get("deck_mode", self.deck_mode) else ""}>{label}</option>'
                for key, label in modes.items()
            )
            extra += f"""{zone_field}
            <small>{t("管理端、公开页和自动维护共用此时区。", "The dashboard, public pages and maintenance share this time zone.")}</small>
            <fieldset><legend>{t("Codex 额外重置预告", "Extra Codex reset notices")}</legend>
            <label><input type="checkbox" name="tibosay" value="yes" {checked("tibosay")}><span>{t("允许查询 TiboSay", "Allow TiboSay lookups")}
            <small>{t("各池共用查询，最多每 10 分钟一次。TiboSay 会看到服务器出口 IP，不会收到账号或 Key。", "Pools share one lookup at most every 10 minutes. TiboSay sees the server’s outgoing IP address but receives no accounts or keys.")}</small>
            <small>{t("开启后默认在管理端和已启用的公开页显示。管理员可按池关闭。", "Show notices by default in the dashboard and on existing public pages. Admins can turn them off per pool.")}</small></span></label></fieldset>
            <fieldset class="deck-plan"><legend>{t("Deck 自身更新", "Deck updates")}</legend>
            <label class="field">{t("更新方式", "Update mode")}<select name="deck_mode">{options}</select></label>
            <small>{t("仅总管理员可用。只检查时由你决定何时安装。自动更新从 GitHub 获取稳定版，安装会短暂重启 Deck。", "Owner only. Daily checks leave installation to you. Auto-update installs stable releases from GitHub and briefly restarts Deck.")}</small>
            <div class="optional-clock">
            <label class="field">{t("每日时间 · 5 分钟一档", "Daily time · 5-minute steps")}{clock_input("deck_time", self.deck_time)}</label></div></fieldset>"""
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
                    "添加账号和修改面板配置需同时开启「成员、Key 与预算」。账号自动启停需要自动刷新额度。",
                    "To add accounts or edit panel settings, enable Members, keys and budgets. Auto-pause and resume requires automatic quota refresh.",
                )
            if self.invalid == "times":
                error = t(
                    "请按 5 分钟一档，分别选择不同的有效时间。",
                    "Choose distinct times in five-minute steps.",
                )
            if self.draft is not None:
                error = t(
                    "上次填写超过两分钟。已恢复可识别的选项，请重新核对后继续。",
                    "The previous form expired. Review the restored fields before continuing.",
                )
            # A CSS-hidden time input still participates in browser validation.
            # Review validates only active settings on the server. The separate
            # installation form still requires explicit browser confirmation.
            body = f"""<p>{note}</p><strong role="alert">{error}</strong>{form}
            <label class="field">{t("池代号 · 2–20 位小写字母和数字，以字母开头", "Pool ID · 2–20 lowercase letters and digits, starting with a letter")}<input name="slug" required pattern="[a-z][a-z0-9]{{1,19}}" maxlength="20" autocomplete="off" placeholder="spruce" autocapitalize="none" value="{escape(inputs.get("slug", ""))}"></label>
            {extra}<small>{t("表单两分钟内有效。下一步只核对，不会安装。", "The form is valid for two minutes. You can review everything before installation.")}</small>
            <button name="go" value="review" formnovalidate>{t("查看安装内容", "Review installation")}</button></form>{back}"""
        elif state == "confirm":
            mode, slug, api, writes = self.plan
            fresh = mode == "new"
            title = t("核对后安装", "Review and install")
            rows = [
                (t("管理域", "Admin domain"), self.cfg.site.portal_host),
                (t("池代号", "Pool ID"), slug),
                ("CPA Deck", __version__),
                (t("Deck 时区", "Deck time zone"), self.timezone),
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
                            t("仅总管理员", "Owner only"),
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
            notices = t("允许查询 · 各池默认显示", "Allowed · shown by default per pool")
            rows.append(("TiboSay", notices if self.tibosay else t("关闭", "Off")))
            rows.append((t("Deck 自身更新", "Deck updates"), deck))
            rows += [
                (t("管理入口", "Admin endpoint"), "127.0.0.1:" + ("18743" if fresh else "8740")),
                (
                    t("CPA 与插件权限", "CPA and plugin access"),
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
            body = f"""<ul>{details}</ul><small>{t("请在两分钟内确认。超时后需重新打开本页并核对。", "Confirm within two minutes. If the page expires, reopen it and review your choices.")}</small>{form}<label><input type="checkbox" name="confirm" value="yes" required>{confirm}</label>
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
                        "CPA 与插件为只读。写入、组件维护、公网 API 与证书需单独启用。",
                        "CPA and plugins are read-only. Enable writes, maintenance, public API and TLS separately.",
                    )
                    if fresh
                    else t(
                        "客户端仍用原地址。连接 Billing 账本可查看用量，连接 Keeper 可查看账号额度。发放 Key 需另开写入权限。",
                        "Clients keep their existing URL. Connect a Billing ledger for usage and Keeper for account quotas. Issuing keys requires separate write access.",
                    )
                )
                if not fresh and connections:
                    next_step = t(
                        "已保存以下只读连接。进入号池概览核对实际读取状态。",
                        "Saved the following read-only connections. Check their live status in Pool overview.",
                    )
                if not fresh and self.codex_login:
                    next_step = t(
                        "进入「号池概览」点击「添加 Codex 账号」。CPA 与插件的其余操作仍为只读。",
                        "Choose Add Codex account in Pool overview. Other CPA and plugin operations remain read-only.",
                    )
                if self.tibosay:
                    next_step += t(
                        " 各池管理员可在「号池概览」开关本池的 TiboSay 预告。",
                        " Each pool admin can toggle TiboSay notices in Pool overview.",
                    )
                path = "/?lang=" + ("en" if english else "zh") + "#guide"
                body = f"""<div class="destination">
                <p>{t("将管理域的 Tunnel 源站切换到", "Point the admin Tunnel at")}</p><strong>{dest}</strong>
                <small>{t("保留整个管理域的 Access 保护与原 Host。隐私窗口应先要求登录。", "Keep Access on the entire admin hostname and preserve the Host header. A private window should require sign-in.")}</small>
                <a class="open-guide" href="{path}" target="_blank" rel="noopener noreferrer">{t("切换后打开使用指南", "Open the guide after switching")} ↗</a>
                </div><p>{next_step}</p>
                <p><strong>{t("Deck 自身更新", "Deck updates")}</strong> · {escape(deck)}</p>"""
                if fresh:
                    if "native_write" in self.options:
                        account = t(
                            "在「号池概览」点「添加上游账号」，选择服务并按提示完成浏览器回调或设备码授权。",
                            "In Pool overview, choose Add upstream account. Select a service and follow the callback or device code instructions.",
                        )
                    else:
                        account = t(
                            "空池还不能处理模型请求。请在 CPA 添加上游账号，或先启用「成员、Key 与预算」和「添加账号与修改官方面板配置」，再到「号池概览」添加上游账号。",
                            "An empty pool cannot serve model requests. Add an account in CPA, or enable “Members, keys and budgets” and “Add accounts and edit panel settings” first, then add an upstream account in Pool overview.",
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
                    body += (
                        f'<ol class="next"><li>{account}</li><li>{keys}</li><li>{usage}</li></ol>'
                    )
                if not fresh and connections:
                    body += f"<p><strong>{connections}</strong></p>"
                body += f'<details class="prep"><summary>{t("接下来怎么用？", "What comes next?")}</summary>'
                body += f"<p>{t('在管理内页分配号池和核对权限。把已验证的 API 地址、可用模型名和单独发放的 Key 交给使用者。公开页按池设置，可包含成员用量或限额。分享前请核对展示范围。', 'Assign pools and review permissions in the private console. Give each user a verified API address, an available model ID and their own key. Each pool chooses what to publish. Check for individual usage and limits before sharing.')}</p>{instructions(english)}</details>"
            elif state == "failed":
                body = (
                    f"""<p>{t("停止阶段", "Stopped during")} · {t(*STATES[self.failed_at])}</p>"""
                )
                issue = self.storage_message(english)
                if self.port_unavailable:
                    body += f"""<p role="alert">{t("回环或 Docker 网桥端口无法绑定。尚未写入安装文件，请检查端口和网络后重试。", "A loopback or Docker bridge port could not be bound. No installation files were written. Check ports and networking before retrying.")}</p>"""
                elif issue:
                    body += f'<p role="alert">{escape(issue)}</p>'
                    if self.failed_at == "check":
                        body += f"<p>{t('尚未写入安装文件。请核对目标分区和临时目录，再重新打开引导。', 'No installation files were written. Check destination and temporary storage before restarting setup.')}</p>"
                    else:
                        body += f"<p>{t('请核对目标分区、临时目录及已创建的文件。保留原数据，确认安装进度后再继续。', 'Check destination and temporary storage. Preserve existing files and verify how far setup got before continuing.')}</p>"
                else:
                    body += f"""<p>{t("请检查终端提示、权限、端口、服务和已创建的文件。保留当前数据，不要反复认证或重新安装。", "Check the terminal, permissions, ports, services and files created so far. Preserve data and avoid repeated sign-in or installation attempts.")}</p>"""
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

    def remember_form(self, fields):
        """Retain display inputs only. A draft cannot create a plan or grant permissions."""
        daily = {f"{key}_{suffix}" for key in COMPONENTS for suffix in ("backups", "updates")}
        new = self.state == "new"
        checks = (
            first_install.OPTIONS | daily | {"writes", "prices"}
            if new
            else {"billing", "keeper", "codex_login"}
        )
        checks = checks | {"tibosay"}
        clocks = {"deck_time"}
        if new:
            clocks.update(COMPONENTS)
            clocks.add("price_time")
        allowed = clocks | checks | {"slug", "timezone", "deck_mode"}
        if new:
            allowed.add("api")
        if not fields.keys() <= allowed or "slug" not in fields or new and "api" not in fields:
            return
        if any(fields[k] != "yes" for k in fields.keys() & checks):
            return
        draft = {key: "yes" for key in fields.keys() & checks}
        if re.fullmatch("[a-z][a-z0-9]{1,19}", fields["slug"]):
            draft["slug"] = fields["slug"]
        host = fields.get("api", "").strip().lower()
        if new and len(host) <= 253 and re.fullmatch(HOST, host):
            draft["api"] = host
        zone = schedules.canonical_zone(fields.get("timezone", self.timezone))
        if zone in timezones():
            draft["timezone"] = zone
        if fields.get("deck_mode") in ("off", "manual", "check", "upgrade"):
            draft["deck_mode"] = fields["deck_mode"]
        for key in fields.keys() & clocks:
            value = fields[key]
            draft[key] = value if re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value) else ""
        # A second tab must not overwrite these choices, even in the same second.
        self.key = secrets.token_bytes(32)
        self.draft = draft

    def start(self, actor, token, body):
        if self.worker or time.monotonic() >= self.deadline:
            return False
        try:
            pairs = parse_qsl(
                body.decode("ascii"), max_num_fields=27, strict_parsing=True, keep_blank_values=True
            )
            fields = dict(pairs)
            stamp = fields["ticket"].split(".")[0]
            if len(pairs) != len(fields) or not re.fullmatch("[0-9]{10}", stamp):
                return False
            age = time.time() - int(stamp)
            if (
                not 0 <= age <= 900
                or not hmac.compare_digest(fields.pop("ticket"), self.ticket(actor, int(stamp)))
                or self.actor(token) != actor
            ):
                return False
            go = fields.pop("go")
            if age > 120:
                if go == "review" and self.state in ("new", "existing"):
                    self.remember_form(fields)
                return False
        except (KeyError, TypeError, ValueError):
            return False
        self.invalid = False
        self.clock_errors = {}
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
            self.tibosay = False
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
            if "tibosay" in fields and fields["tibosay"] != "yes":
                return False
            self.tibosay = fields.pop("tibosay", None) == "yes"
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
            clock = fields.pop("deck_time", "")
            self.deck_time = update_setup.DEFAULT_TIME
            clocks = {"deck_time": clock} if mode in ("check", "upgrade") else {}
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
                        clocks[key] = value.removesuffix(":00") if len(value) == 8 else value
                        selected = {f: key + "_" + f in fields for f in ("backups", "updates")}
                        if any(selected.values()):
                            self.schedule[key] = selected
                    if "prices" in fields:
                        clocks["price_time"] = fields.get("price_time", "")
                else:
                    self.times = times
                    for key in choices | times.keys() | {"prices", "price_time"}:
                        self.inputs.pop(key, None)
            else:
                self.inputs = fields.copy()
                self.connections = frozenset(fields.keys() - {"slug"})
                if self.codex_login:
                    self.inputs["codex_login"] = "yes"
            if self.tibosay:
                self.inputs["tibosay"] = "yes"
            # Validate only enabled clocks. An invalid review must not turn a
            # blank or off-grid value into an accepted default on the next click.
            self.inputs.update(clocks)
            for name, value in clocks.items():
                if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][05]", value):
                    self.clock_errors[name] = "step"
                elif list(clocks.values()).count(value) > 1:
                    self.clock_errors[name] = "duplicate"
            if self.clock_errors:
                self.invalid = "times"
            else:
                self.deck_time = clocks.get("deck_time", update_setup.DEFAULT_TIME)
                if "price_time" in clocks:
                    self.price_time = clocks["price_time"] + ":00"
                if "maintenance" in fields:
                    self.times = {key: clocks[key] + ":00" for key in times}
                    settings.validate_times(self.times)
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
        self.draft = None
        self.key = secrets.token_bytes(32)
        return True

    def run(self, actor, token):
        try:
            first_install.install(self, lambda: self.actor(token) == actor, self.progress)
        except Exception as exc:
            self.port_unavailable = isinstance(exc, first_install.PortUnavailable)
            self.stopped(exc)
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
    print(
        "One owner per site · 每个站点仅一位总管理员\n"
        "1. Use one email group for App Launcher and Deck. Sign in with a passkey or email PIN and TOTP.\n"
        "   团队门户和 Deck 共用一个邮箱组。用通行密钥，或邮箱验证码加验证器动态码登录。\n"
        "   Protect the entire admin hostname with Cloudflare Access. Allow your login email only.\n"
        "   用 Cloudflare Access 保护整个管理域，先只允许自己的登录邮箱。\n"
        "2. Route the admin Tunnel to http://127.0.0.1:18742 for setup. Preserve the Host header.\n"
        "   向导使用这个临时回环地址。保留管理域 Host，安装后再按提示切换。\n"
        "3. Use the team prefix before .cloudflareaccess.com and the application's 64-digit hex AUD.\n"
        "   只填团队短名和应用 AUD。不要粘贴令牌或密码。\n"
        "Walkthrough · 图文教程   docs/ACCESS_EN.md  ·  docs/ACCESS.md",
        flush=True,
    )
    host = input("Access-protected admin hostname / 管理域名: ").strip().lower()
    team = input("Cloudflare Access team / 团队短名: ").strip().lower()
    aud = input("Application Audience / 应用 AUD: ").strip()
    owner = email(input("Owner email / 总管理员邮箱: "))
    require(
        re.fullmatch(HOST, host)
        and len(host) <= 253
        and re.fullmatch(LABEL, team)
        and re.fullmatch("[a-f0-9]{64}", aud)
        and len(set(aud)) >= 8,
        "invalid Access settings",
    )
    roster = Path.cwd() / "owner.json"
    owner_id = "member-" + secrets.token_hex(16)
    first_install.put(
        roster,
        json.dumps(
            dict(
                ownerMemberId=owner_id,
                accounts={
                    owner: dict(
                        memberId=owner_id,
                        globalAdmin=True,
                        enabled=True,
                        identity="owner",
                        poolRoles={},
                    )
                },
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
