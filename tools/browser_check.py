"""Run the real UI against synthetic data only. No credentials or external origin needed."""

import argparse
from contextlib import redirect_stdout
from io import StringIO
from tempfile import TemporaryDirectory
from pathlib import Path
import sys
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.export_ui import export  # noqa: E402
from cpa_deck import __version__  # noqa: E402
from cpa_deck.demo import demo  # noqa: E402
from cpa_deck.native import scope  # noqa: E402
from tests.support import (  # noqa: E402
    BILLING_LINK,
    HOST,
    MEMBER,
    ORIGIN,
    OWNER,
    local_server,
    site,
)


def fits(page):
    failures = page.evaluate("""() => {
      const errors = [];
      const doc = document.documentElement;
      if (doc.scrollWidth > doc.clientWidth + 1) errors.push('page');
      for (const item of document.querySelectorAll('button, summary, input, select, h1, h2, h3, .member-person, .pool-health')) {
        const box = item.getBoundingClientRect();
        if (box.width && (box.left < -1 || box.right > doc.clientWidth + 1)) {
          errors.push(item.id || item.className || item.tagName);
        }
      }
      return errors;
    }""")
    assert not failures, (page.viewport_size, failures)


def check_controls(page):
    assert page.evaluate("""() => {
        const refresh = document.getElementById('refreshBtn');
        const lang = document.querySelector('[data-deck-language]');
        const a = lang.getBoundingClientRect(), b = refresh.getBoundingClientRect();
        const svg = refresh.querySelector('svg').getBoundingClientRect();
        return a.width >= 40 && a.height >= 40 && Math.abs(a.height-b.height) < 1 &&
               Math.abs(a.y-b.y) < 1 && Math.abs(2*svg.x+svg.width-2*b.x-b.width) < 1 &&
               Math.abs(2*svg.y+svg.height-2*b.y-b.height) < 1;
    }"""), page.viewport_size


def watch(page, errors):
    page.set_default_timeout(6000)
    page.on("pageerror", lambda exc: errors.append(str(exc)[:120]))
    page.on(
        "response",
        lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None,
    )
    page.on("console", lambda msg: errors.append(msg.type) if msg.type == "error" else None)
    page.on("dialog", lambda dialog: dialog.accept())


def screenshot(page, name, save):
    if not save:
        return
    width = page.viewport_size["width"]
    if width in (1440, 390):
        path = ROOT / "docs" / "images" / (name + ("-mobile" if width == 390 else "") + ".png")
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path), animations="disabled")


def inspect_navigation(page, width):
    """Only gestures animate. Keep unaffected pool cards in place on a refresh."""
    groups = page.locator(".stack-row:visible .quota-plan")
    expect(groups).to_have_count(2)
    expect(groups.first).to_contain_text("8 个账号")
    expect(groups.last.locator(".quota-bar-row")).to_have_count(1)
    if width <= 860:
        toggle = page.locator("#navToggle")
        toggle.click()
        expect(page.locator('[data-workspace-view="pools"]')).to_be_focused()
        page.keyboard.press("Escape")
        expect(toggle).to_be_focused()
        expect(toggle).to_have_attribute("aria-expanded", "false")
    first = page.locator(".pool-tile").first
    first.press("ArrowRight")
    expect(page.locator(".pool-tile").nth(1)).to_have_attribute("aria-pressed", "true")
    page.keyboard.press("Home")
    expect(first).to_have_attribute("aria-pressed", "true")
    assert page.evaluate("""() => {
      const stacks = lastPayload.cliproxyStacks;
      const before = [...els.stackList.children];
      const changed = stacks.map((s,i) => i === 1 ? {...s,ok:false,statusText:'测试更新'} : s);
      renderStacks(changed);
      const after = [...els.stackList.children];
      renderStacks(stacks);
      workspaceUpdate();
      return before[0] === after[0] && before[1] !== after[1] && before[2] === after[2] &&
        after[1].querySelector('.stack-status.bad')?.textContent === '测试更新' &&
        !els.stackList.children[1].querySelector('.stack-status.bad') &&
        !document.getAnimations().some(a=>a.playState==='running');
    }""")
    if width in (390, 1440):
        page.emulate_media(reduced_motion="no-preference")
        page.wait_for_function("() => viewMotion.matches")
        assert page.evaluate("""() => {
          const tiles = [...document.querySelectorAll('.pool-tile')];
          for(let n=1;n<=12;n++) tiles[n%tiles.length].click();
          return tiles[0].getAttribute('aria-pressed') === 'true' &&
            els.stackList.getAnimations({subtree:true}).filter(a => !a.transitionProperty).length === 1;
        }""")
        page.emulate_media(reduced_motion="reduce")
        page.wait_for_function("() => !document.getAnimations().some(a=>a.playState==='running')")
    fits(page)


def inspect_large_directory(page):
    assert page.evaluate("""() => {
      const dir = memberKeyDirectory.values().next().value;
      for(let n=1;n<=180;n++){
        const id='member-'+n.toString(16).padStart(32,'0');
        dir.members.push({memberId:id,alias:'test'+n,fullname:'Example',version:1});
        dir.keys.push({...dir.keys[0],memberId:id,id:n.toString(16).padStart(18,'0')});
      }
      renderMembers(false);
      return document.querySelectorAll('.member-person').length>=180 &&
        document.querySelectorAll('[data-member-key]').length<20;
    }""")
    row = page.locator(".member-person").filter(has_text="TEST180").first
    row.locator("summary").click()
    expect(row.locator("[data-member-key]")).to_have_count(1)
    page.locator("#peerSearch").fill("test180")
    expect(page.locator(".member-person")).to_have_count(1)
    expect(row.locator("[data-member-key]")).to_be_visible()
    fits(page)


def check_price_summary(health, page, *, english):
    summary = health.locator(".billing-refresh")
    expect(summary).to_contain_text("Updated" if english else "已更新")
    expect(health.locator(".billing-refresh.warn, .billing-refresh.bad")).to_have_count(0)
    expect(health.locator("details summary")).to_have_text(
        "View details" if english else "查看运行明细"
    )
    pending = "unpriced" if english else "待定价"
    expect(health.locator(".signal-details")).to_contain_text(pending)
    assert pending not in health.inner_text()
    assert page.evaluate("""() => {
        const price = {ok:true, catalogOk:true, pending:['Example'], protected:true};
        function signal(values) {
          const root = document.createElement('div');
          root.innerHTML = renderHealth({id:'sample', billingRefresh:{...price,...values}});
          return root.querySelector('.billing-refresh.bad strong')?.textContent;
        }
        return !signal({}) && !signal({pending:[],protected:false})
          && !!signal({protected:false}) && !!signal({catalogOk:false})
          && !!signal({currencyError:true}) && !!signal({ok:false,pending:[]});
    }""")


def inspect_demo(browser, save):
    errors = []
    with local_server(demo, factory=True) as address:
        for width in (1440, 390, 320, 375, 768, 860, 900, 1024, 1280):
            page = browser.new_page(
                viewport={"width": width, "height": 1000 if width > 768 else 844},
                timezone_id="UTC",
                reduced_motion="reduce",
                locale="zh-CN",
                service_workers="block",
            )
            watch(page, errors)
            page.route(
                "**/*",
                lambda route: route.continue_()
                if route.request.url.startswith(address + "/")
                else route.abort(),
            )
            page.goto(address + "/ops/")
            health = page.locator(".pool-health:visible").first
            check_price_summary(health, page, english=False)
            bars = page.locator(".quota-bars:visible").first
            expect(bars).to_contain_text("Plus · 5 小时")
            expect(bars).to_contain_text("Pro 200 · 7 天")
            expect(bars).not_to_contain_text("Pro 200 · 5 小时")
            assert page.evaluate("""() => {
              const five={label:'5小时',key:'rate_limit.primary_window',windowSeconds:18000};
              const week={label:'周额度',key:'rate_limit.secondary_window',windowSeconds:604800};
              const html=renderQuotaAccounts({id:'demo'}, {accounts:[
                {plan:'pro-200',cached:true,primary:five,secondary:week}]});
              return html.includes('周额度') && !html.includes('5小时') &&
                showQuotaWindow(five,{plan:'plus'}) && !showQuotaWindow(five,{planLabel:'Pro 500'}) &&
                showQuotaWindow({...five,key:'example-feature'}, {plan:'pro'});
            }""")
            fits(page)
            screenshot(page, "console", save)
            inspect_navigation(page, width)
            disclosure = health.locator("details")
            expect(disclosure).not_to_have_attribute("open", "")
            disclosure.locator("summary").click()
            expect(health.get_by_text("Example Render", exact=False).first).to_be_visible()
            fits(page)
            page.goto(address + "/ops/#usage")
            picker = page.locator("select[data-usage-model]:visible").first
            if width in (1440, 390):
                usage = page.locator(".usage-column-list:visible").first
                usage.wait_for()
                usage.evaluate(
                    """e => {for(let n=0;n<25;n++) e.append(e.firstElementChild.cloneNode(true))}"""
                )
                sizes = []
                for h in (740, 1200):
                    page.set_viewport_size(dict(width=width, height=h))
                    fits(page)
                    sizes.append(
                        usage.evaluate(
                            """e=>[e.clientHeight,e.scrollHeight,e.clientHeight/e.firstElementChild.getBoundingClientRect().height]"""
                        )
                    )
                if width == 1440:
                    assert sizes[1][0] > sizes[0][0] and sizes[1][2] >= 6 and sizes[0][2] >= 4, (
                        sizes
                    )
                else:
                    assert all(total == height for height, total, _ in sizes), sizes
                page.set_viewport_size(dict(width=width, height=1000 if width > 768 else 844))
            picker.select_option(index=1)
            picker.focus()
            page.evaluate("""() => {
              const picker=document.activeElement;
              const scope=picker.closest('[data-usage-scope]');
              const stack=lastPayload.cliproxyStacks.find(s=>String(s.id)===scope.dataset.usageScope);
              const saved=picker.value;
              for(const available of [true,false,true]) {
                const temp=document.createElement('template');
                temp.innerHTML=renderKeyUsage({...stack,keyUsage:{...stack.keyUsage,modelsAvailable:available}});
                patchUsageScope(scope,temp.content.firstElementChild,true);
                if(document.activeElement!==picker || picker.value!==saved ||
                  scope.querySelector('.usage-model-note').hidden!==available) throw Error('filter changed');
              }
            }""")
            page.locator('[data-usage-period="usage72h"]:visible').first.click()
            fits(page)
            for path, ready in [
                ("members", ".member-person"),
                ("registry", "#registry-list article"),
                ("admins", "#admin-list article"),
            ]:
                page.goto(address + "/ops/#" + path)
                page.locator(ready + ":visible").first.wait_for()
                fits(page)
                if path == "members" and width == 1440:
                    page.locator(".member-person summary").first.click()
                    expect(page.locator(".member-key-budget:visible").first).to_contain_text(
                        "并发上限"
                    )
                    fits(page)
                    screenshot(page, "members", save)
                    inspect_large_directory(page)
            page.goto(address + "/ops/#maintenance")
            expect(page.locator(".maintenance-row")).to_have_count(5)
            expect(page.locator(".maintenance-summary")).to_contain_text("全部启用池")
            fits(page)
            if width == 1440:
                page.locator('[data-target="keeper-all"] .maintenance-toggle').click()
                fits(page)
            screenshot(page, "maintenance", save)
            page.locator('[data-target="billing-all"] [data-maintenance="upgrade"]').click()
            expect(page.locator("#maintenance-impact")).to_contain_text("不会执行操作")
            page.locator("#maintenance-confirm").click()
            expect(page.locator("#maintenance-dialog")).to_be_hidden()
            page.goto(address + "/demo/")
            page.locator(".weekly-group h3").first.wait_for()
            assert (
                page.locator(".weekly-group h3").first.evaluate(
                    "e=>parseFloat(getComputedStyle(e).fontSize)"
                )
                >= 20
            )
            expect(page.locator("#usageContent")).to_contain_text("10,821")
            fits(page)
            check_controls(page)
            screenshot(page, "usage", save)
            page.locator('[data-usage-period="usage24h"]').press("ArrowRight")
            expect(page.locator("#usageContent")).to_contain_text("30,318")
            page.select_option("#usageModel", index=1)
            expect(page.locator("#usageContent")).not_to_contain_text("30,318")
            fits(page)
            page.close()
            assert not errors, errors
            print("Layout and filters OK", width, flush=True)


def english_ui(page):
    expect(page.locator("html")).to_have_attribute("lang", "en-US")
    expect(page.locator("[data-deck-language]")).to_have_text("中文")
    # Synthetic fixtures only. Real names, model IDs and operator notes stay verbatim.
    issues = page.evaluate(r"""() => {
      const labels = [document.title];
      const ignore = 'script,style,[data-deck-language]';
      const tree = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      for (let n=tree.nextNode(); n; n=tree.nextNode()) {
        if (!n.parentElement.closest(ignore)) labels.push(n.data);
      }
      for (const item of document.querySelectorAll('[aria-label],[title],[placeholder],[alt],[aria-description]')) {
        if (item.closest(ignore)) continue;
        for (const key of ['aria-label','title','placeholder','alt','aria-description']) {
          labels.push(item.getAttribute(key));
        }
      }
      return labels.filter(s => s && /[\u3400-\u9fff]|\[s\]|\{\d+\}/.test(s)).map(s=>s.slice(0,50));
    }""")
    assert not issues, issues[:4]
    fits(page)


def inspect_language(browser, save):
    errors = []
    with local_server(demo, factory=True) as address:
        for width in (320, 390, 1440):
            page = browser.new_page(
                viewport={"width": width, "height": 1000 if width > 768 else 844},
                timezone_id="UTC",
                locale="en-US",
                service_workers="block",
            )
            watch(page, errors)
            requests = []

            def local_only(route):
                req = route.request
                if req.method != "GET" or not req.url.startswith(address + "/"):
                    errors.append("unexpected request")
                    route.abort()
                    return
                requests.append(urlsplit(req.url).path)
                route.continue_()

            page.route("**/*", local_only)
            toggle = page.locator("[data-deck-language]")
            page.goto(address + "/ops/")
            expect(page.locator("html")).to_have_attribute("lang", "zh-CN")
            expect(toggle).to_have_accessible_name("Switch to English")
            toggle.press("Enter")
            health = page.locator(".pool-health:visible").first
            expect(page.locator("html")).to_have_attribute("lang", "en-US")
            check_price_summary(health, page, english=True)
            expect(page.locator(".quota-bars:visible").first).to_contain_text("Plus · 5 hours")
            expect(page.locator(".quota-bars:visible").first).to_contain_text("Pro 200 · 7 days")
            expect(page.locator(".quota-bars:visible").first).not_to_contain_text(
                "Pro 200 · 5 hours"
            )
            english_ui(page)
            if width == 1440:
                screenshot(page, "console-en", save)
            health.locator("details summary").click()
            expect(health).to_contain_text("Example Render")
            english_ui(page)
            assert page.evaluate("""() => {
              const custom = {name:'用量', note:'已开启', fullname:'模型', alias:'暂停', role:'未确认',
                              summary:'已配置 · 允许管理 Key', label:'未记录模型', model:'未记录模型'};
              const original = JSON.stringify(custom);
              const data = deckLocale.payload({members:[custom],models:[{model:'模型',label:'模型'}],
                items:[{keyId:'',label:'刷新'}], plans:[{label:'其他'}],
                windows:[{label:'5 小时',windowSeconds:18000}],
                jobs:[{summary:'诊断已排队'}]});
              return JSON.stringify(custom)===original && data.models[0].label==='模型' &&
                data.items[0].label==='刷新' && data.windows[0].label==='5 hours' &&
                !/[\\u3400-\\u9fff]/.test(data.jobs[0].summary + data.plans[0].label) &&
                deckT('{0} 个账号',1)==='1 account' && deckT('{0} 个账号',2)==='2 accounts';
            }""")
            page.goto(address + "/ops/#usage")
            picker = page.locator("select[data-usage-model]:visible").first
            if width in (1440, 390):
                usage = page.locator(".usage-column-list:visible").first
                usage.wait_for()
                usage.evaluate(
                    """e => {for(let n=0;n<25;n++) e.append(e.firstElementChild.cloneNode(true))}"""
                )
                sizes = []
                for h in (740, 1200):
                    page.set_viewport_size(dict(width=width, height=h))
                    fits(page)
                    sizes.append(
                        usage.evaluate(
                            """e=>[e.clientHeight,e.scrollHeight,e.clientHeight/e.firstElementChild.getBoundingClientRect().height]"""
                        )
                    )
                if width == 1440:
                    assert sizes[1][0] > sizes[0][0] and sizes[1][2] >= 6 and sizes[0][2] >= 4, (
                        sizes
                    )
                else:
                    assert all(total == height for height, total, _ in sizes), sizes
                page.set_viewport_size(dict(width=width, height=1000 if width > 768 else 844))
            picker.select_option(index=1)
            selected = picker.input_value()
            period = page.locator('[data-usage-period="usage72h"]:visible').first
            period.click()
            english_ui(page)
            for lang in ("zh-CN", "en-US"):
                toggle.click()
                expect(page.locator("html")).to_have_attribute("lang", lang)
                expect(picker).to_have_value(selected)
                expect(period).to_have_attribute("aria-pressed", "true")
                assert page.url.endswith("#usage")
            page.click("#refreshBtn")
            expect(picker).to_have_value(selected)
            english_ui(page)
            for view, selector in [
                ("members", ".member-person"),
                ("registry", "#registry-list article"),
                ("admins", "#admin-list article"),
            ]:
                page.goto(address + "/ops/#" + view)
                page.locator(selector + ":visible").first.wait_for()
                if view == "members":
                    page.locator(".member-person summary").first.click()
                    page.locator(".member-key-budget:visible").first.wait_for()
                english_ui(page)
            page.goto(address + "/ops/pools/?lang=en")
            pool = page.locator("#authorizedPools a").first
            expect(pool).to_have_attribute("href", "/ops/pools/demo/?lang=en")
            english_ui(page)
            pool.click()
            expect(health).to_be_visible()
            expect(page.locator("#opsAdministratorsLink")).to_be_hidden()
            english_ui(page)
            page.goto(address + "/ops/?lang=en#maintenance")
            expect(page.locator(".maintenance-row")).to_have_count(5)
            english_ui(page)
            if width == 1440:
                page.locator('[data-target="keeper-all"] .maintenance-toggle').click()
                english_ui(page)
                fits(page)
                screenshot(page, "maintenance-en", save)
            page.locator("#maintenance-clock-edit").click()
            page.select_option('[name="cpa-minute"]', "40")
            page.locator("#maintenance-confirm").click()
            expect(page.locator("#maintenance-impact")).to_contain_text("preview")
            english_ui(page)
            page.locator("#maintenance-confirm").click()
            page.goto(address + "/demo/?lang=en")
            content = page.locator("#usageContent")
            expect(content).to_contain_text("10,821")
            english_ui(page)
            check_controls(page)
            if width == 390:
                screenshot(page, "usage-en", save)
            period.click()
            expect(content).to_contain_text("30,318")
            page.select_option("#usageModel", index=1)
            expect(content).not_to_contain_text("30,318")
            rows = page.locator(".usage-user-row")
            assert rows.count() > 0
            ranks = rows.evaluate_all("rows => rows.map(row=>row.dataset.usageUser)")
            model = page.locator("#usageModel").input_value()
            before = len(requests)
            toggle.click()
            expect(page.locator("html")).to_have_attribute("lang", "zh-CN")
            expect(content).to_contain_text("使用者用量")
            toggle.click()
            assert len(requests) == before
            expect(period).to_have_attribute("aria-pressed", "true")
            expect(page.locator("#usageModel")).to_have_value(model)
            assert ranks == rows.evaluate_all("rows => rows.map(row=>row.dataset.usageUser)")
            with page.expect_response(lambda r: "/ops-public-api/" in r.url):
                page.click("#refreshBtn")
            expect(page.locator("#refreshBtn")).to_be_enabled()
            expect(page.locator("#usageModel")).to_have_value(model)
            english_ui(page)
            page.goto(address + "/demo/?lang=zh")
            expect(content).to_contain_text("使用者用量")
            page.goto(address + "/demo/?lang=unknown")
            expect(page.locator("html")).to_have_attribute("lang", "zh-CN")
            page.close()
            assert not errors, errors
            print("Bilingual dashboards, permissions and rankings OK", width, flush=True)


def inspect_managed_language(browser):
    """Exercise the actual static export with a synthetic managed profile."""
    errors = []
    with local_server(demo, factory=True) as address, TemporaryDirectory() as target:
        with redirect_stdout(StringIO()):
            export(target, "https://usage.example.com", "Etc/UTC", "UTC", "Example Group")
        names = {"demo": "Spruce", "ocean": "Ocean", "ridge": "Ridge"}
        mode = "global"
        guard_calls = []
        codex_steps = []
        pool_edits = []
        deck_updates, schedule_edits, maintenance_reads = [], [], []
        prefix, patch = __version__.rsplit(".", 1)
        candidate = f"{prefix}.{int(patch) + 1}"
        stale_offer = False

        def respond(route):
            url = route.request.url
            path = urlsplit(url).path
            if url.startswith(address + "/") and path == "/ops-api/pools":
                assert mode == "global"
                rows = [
                    dict(
                        name=name,
                        slug=slug,
                        code=slug,
                        summary="",
                        enabled=True,
                        baseUrl=f"https://api.example.com/api/{slug}/v1",
                        publicUrl=f"https://usage.example.com/{slug}/",
                    )
                    for slug, name in names.items()
                ]
                if route.request.method == "GET":
                    return route.fulfill(
                        json=dict(ok=True, pools=rows, editable=True, version="version")
                    )
                req = route.request.post_data_json
                pool_edits.append(req)
                assert req["slug"] == "demo" and req["action"] == "edit" and req["code"] == "brook"
                if req["phase"] == "preview":
                    return route.fulfill(
                        json=dict(
                            ok=True,
                            version="version",
                            ticket="sample",
                            expires=4102444800,
                            pool=dict(
                                slug="demo",
                                code="brook",
                                summary="Project",
                                name="Brook team",
                                baseUrl="https://api.example.com/api/brook/v1",
                                publicUrl="https://usage.example.com/brook/",
                            ),
                            retire="demo",
                        )
                    )
                assert req["ticket"] == "sample" and req["retire"] == "demo"
                return route.fulfill(
                    json=dict(ok=True, job=dict(status="queued", slug="demo", action="edit"))
                )
            if url.startswith(address + "/") and path == "/ops-pool-api/demo/codex/connect":
                req = route.request.post_data_json
                assert req["pool"] == "8001"
                phase = req["phase"]
                codex_steps.append(phase)
                if phase == "start":
                    return route.fulfill(
                        json=dict(
                            ok=True,
                            loginStatus="ready",
                            loginSession="f" * 32,
                            loginUrl="https://auth.openai.com/oauth/authorize?state=synthetic",
                        )
                    )
                assert req["session"] == "f" * 32 and set(req) <= {
                    "pool",
                    "phase",
                    "session",
                    "redirect",
                }
                if phase == "callback":
                    assert req["redirect"].startswith("http://localhost:1455/")
                return route.fulfill(
                    json=dict(
                        ok=True,
                        loginStatus={
                            "callback": "pending",
                            "status": "connected",
                            "cancel": "cancelled",
                        }[phase],
                    )
                )
            if url.startswith(address + "/") and path == "/ops-pool-api/demo/quota/guard":
                guard_calls.append(route.request.post_data_json)
                return route.fulfill(json=dict(ok=True, resumed=1, unconfirmed=0))
            if url.startswith(address + "/") and path == "/ops-api/maintenance":
                if mode != "global":
                    errors.append("scoped maintenance access")
                    return route.abort()
                item = dict(
                    component="cpa",
                    scope="all",
                    current="1.0",
                    candidate="1.1",
                    actions=["check", "upgrade", "backup"],
                    automatic=True,
                    snapshots=True,
                    daily=dict(
                        at="03:30:00",
                        timezone="Etc/UTC",
                        updates=False,
                        backups=True,
                        expected="preview",
                        revoke="pause",
                        updated=1735689600,
                        reason="unavailable",
                        status="failed",
                        backupSucceeded=True,
                    ),
                    healthy=True,
                    expected="test",
                )
                deck = dict(
                    component="deck",
                    scope="all",
                    current=__version__,
                    candidate=candidate,
                    actions=["schedule", "check", "upgrade", "enable_daily", "enable_check"],
                    healthy=True,
                    daily=dict(at="05:00:00", timezone="Etc/UTC", updates=False),
                    expected="deck-test",
                )
                items = [deck, item]
                for component, clock in (("keeper", "04:00:05"), ("billing", "04:30:00")):
                    items.append(
                        dict(
                            component=component,
                            scope="all",
                            current="2.0.0",
                            candidate="",
                            actions=["check", "backup"],
                            automatic=component == "keeper",
                            snapshots=True,
                            daily=dict(
                                at=clock,
                                timezone="Etc/UTC",
                                updates=component == "keeper",
                                backups=True,
                                expected="test",
                                revoke="pause",
                            ),
                            members=[
                                dict(
                                    scope=slug,
                                    current="2.0.0",
                                    healthy=True,
                                    backupAt=1735689600,
                                    rollbackReason="incompatible" if slug == "ocean" else "",
                                )
                                for slug in ("demo", "ocean", "ridge")
                            ],
                            backupAt=1735689600,
                            healthy=True,
                            expected="test",
                        )
                    )
                if deck_updates:
                    deck.update(
                        current=deck["candidate"],
                        candidate="",
                        actions=["schedule", "check", "enable_daily", "disable_daily"],
                    )
                    deck["daily"]["checkOnly"] = True
                if stale_offer:
                    deck["reason"] = "clock_window"
                    deck["candidate"] = ""
                    deck["actions"] = [a for a in deck["actions"] if a != "upgrade"]
                times = {entry["component"]: entry["daily"]["at"] for entry in items}
                times["prices"] = "04:55:00"
                schedule = dict(
                    timezone="Etc/UTC",
                    window="",
                    deckActive=bool(deck_updates),
                    reserve=dict(cpa=15, keeper=20, billing=15, prices=5, deck=15),
                    times=times,
                    suggested={k: t[:5] for k, t in times.items()},
                    nextAt={k: 1735689600 for k in times},
                )
                if schedule_edits:
                    plan = schedule_edits[-1]["timing"]
                    schedule.update(
                        timezone=plan["timezone"],
                        window=plan.get("window", ""),
                        times={
                            k: v + ":00" if len(v) == 5 else v for k, v in plan["times"].items()
                        },
                    )
                    for entry in items:
                        entry["daily"].update(
                            at=schedule["times"][entry["component"]], timezone=plan["timezone"]
                        )
                items.append(
                    dict(
                        component="prices",
                        scope="all",
                        actions=["refresh", "disable_prices"],
                        bound=True,
                        automatic=True,
                        at=schedule["times"]["prices"],
                        timezone=schedule["timezone"],
                        nextAt=1735689600,
                        expected="example",
                        last=dict(status="skipped", reason="busy", updated=1735776000)
                        if stale_offer
                        else dict(status="succeeded", updated=1735689600),
                        pools=[
                            dict(
                                scope=key,
                                ok=True,
                                covered=7,
                                available=8,
                                pending=1,
                                checkedAt=1735689600,
                                refreshedAt=1735689600,
                            )
                            for key in ("demo", "ocean", "ridge")
                        ],
                    )
                )
                if route.request.method == "GET":
                    maintenance_reads.append(path)
                if route.request.method == "POST":
                    request = route.request.post_data_json
                    assert request["scope"] == "all"
                    item = next(row for row in items if row["component"] == request["component"])
                    if request["action"] == "schedule":
                        assert request["timing"] == dict(
                            timezone="Europe/Paris",
                            times={**times, "cpa": "03:40", "prices": "04:50"},
                            window="02:00-06:00",
                        )
                        if request["phase"] == "apply":
                            assert request["ticket"] == "test"
                            schedule_edits.append(request)
                            return route.fulfill(json=dict(ok=True, changed=True))
                    if (
                        request["action"] == "upgrade"
                        and request["component"] == "deck"
                        and request["phase"] == "apply"
                    ):
                        assert request["ticket"] == "test"
                        deck_updates.append(request)
                        return route.fulfill(
                            json=dict(
                                ok=True,
                                job=dict(
                                    id="sample",
                                    component="deck",
                                    scope="all",
                                    status="running",
                                    action="upgrade",
                                ),
                            )
                        )
                result = dict(
                    ok=True,
                    items=items,
                    pools=["demo", "ocean", "ridge"],
                    item=item,
                    ticket="test",
                    schedule=schedule,
                )
                if deck_updates:
                    result.update(
                        deckJob=dict(
                            id="sample",
                            component="deck",
                            scope="all",
                            action="upgrade",
                            status="succeeded",
                            updated=1735689600,
                        )
                    )
                if stale_offer:
                    result["deckJob"] = dict(
                        id="changed",
                        component="deck",
                        scope="all",
                        action="upgrade",
                        status="failed",
                        reason="changed",
                        updated=1735689600,
                    )
                return route.fulfill(json=result)
            if url.startswith(address + "/") and path == "/ops-pool-api/demo/quota/reset":
                payload = route.request.post_data_json
                assert payload["ref"] == "a" * 64
                if payload["phase"] == "preview":
                    return route.fulfill(
                        json=dict(
                            ok=True,
                            resetStatus="preview",
                            resetTicket="test",
                            resetAvailable=2,
                            resetChoices=[
                                dict(ticket="test", expires=4102444800),
                                dict(ticket="second", expires=4133980800),
                            ],
                        )
                    )
                assert payload["ticket"] == "second"
                return route.fulfill(json=dict(ok=True, resetStatus="reset"))
            if not url.startswith(address + "/") or route.request.method != "GET":
                errors.append("unexpected managed request")
                return route.abort()
            path = urlsplit(url).path
            if path.startswith("/ops/"):
                file = path.rsplit("/", 1)[-1] or "index.html"
                return route.fulfill(path=Path(target, "internal", file))
            if path.startswith("/ops-"):
                reply = route.fetch()
                data = reply.json()
                if path == "/ops-access":
                    data["capabilities"] = dict(
                        managed=True,
                        publicPools=["demo"],
                        features=dict(
                            host=True,
                            native=True,
                            native_write=True,
                            keys=True,
                            billing=True,
                            diagnostics=True,
                            quota_guard=True,
                            maintenance=True,
                            banked_reset=True,
                            quota_refresh=True,
                            lifecycle=True,
                            administrators=True,
                        ),
                    )
                    if mode != "global":
                        data["pools"] = [
                            dict(p, bankedReset=True) for p in data["pools"] if p["slug"] == "demo"
                        ]
                        data.update(role="pool-admin", canManagePools=False)
                        data["capabilities"]["features"].update(
                            maintenance=False, administrators=False, lifecycle=False
                        )
                    if mode == "standalone":
                        data["capabilities"] = {"standalone": True}
                for pool in data.get("pools", []):
                    pool["name"] = names[pool["slug"]]
                if path.endswith("/status"):
                    for stack in data["cliproxyStacks"]:
                        stack["name"] = names[stack["publicSlug"]]
                        stack["quotaGuard"] = dict(version="sample", enabled=True, paused=1)
                        quota = stack["quotaSummary"]
                        quota["refresh"] = dict(enabled=True, refreshing=False)
                        quota["accounts"] = [
                            dict(
                                label="Account A",
                                resetCredits=2,
                                resetRef="a" * 64,
                                planLabel="Pro 200",
                                plan="pro-200",
                                cached=True,
                                autoPaused=True,
                                primary=dict(label="5 小时", windowSeconds=18000, remainingPct=0),
                                secondary=dict(label="7 天", windowSeconds=604800, remainingPct=52),
                            )
                        ]
                        if mode == "global":
                            if stack["publicSlug"] == "demo":
                                stack["identitySummary"] = dict(codexEnabled=0)
                                quota.update(
                                    codexAccounts=2,
                                    cachedAccounts=2,
                                    capacity=dict(
                                        available=True,
                                        totalAccounts=2,
                                        readyAccounts=0,
                                        limitedAccounts=2,
                                    ),
                                )
                                for window in quota["windows"]:
                                    window.update(
                                        accountCount=1, sampleCount=1, remainingPct=0, usedPct=100
                                    )
                                for plan in quota["plans"]:
                                    plan.update(count=1)
                            stack["checks"] = [
                                dict(key=key, label=key, ok=True, detail="Ready")
                                for key in (
                                    "unit",
                                    "tcp",
                                    "api",
                                    "api-guard",
                                    "websocket",
                                    "management-page",
                                    "management-guard",
                                    "keeper",
                                    "usage-page",
                                    "relay-unit",
                                    "relay-port",
                                )
                            ]
                            quota["accounts"][0]["refreshedAt"] = 1735689600
                            quota["accounts"].append(
                                dict(
                                    quota["accounts"][0],
                                    label="example-user-with-a-long-name@example.com",
                                    plan="plus",
                                    planLabel="Plus",
                                    resetRef="b" * 64,
                                    autoPaused=False,
                                )
                            )
                        if mode == "standalone":
                            quota["sourceAvailable"] = False
                            quota["accounts"][0]["nativeOnly"] = True
                            quota["accounts"][0]["autoPaused"] = False
                        stack["modelCompatibility"] = dict(model="Example Lite", advertised=True)
                    data["host"] = dict(hostname="host.example.com", uptimeSeconds=3602)
                    data["system"] = {"cpu": {"cores": 2, "usedPct": 13}}
                    data["alerts"] = [
                        dict(
                            title="Spruce：近期上游错误事件",
                            detail="15 分钟内记录 3 条（含重试，非最终用户失败数）。",
                        )
                    ]
                    if mode == "global":
                        data["alerts"] += [
                            dict(kind="host-note", severity="warn", title="系统更新等待维护重启"),
                            *[
                                dict(
                                    kind="maintenance",
                                    severity="bad",
                                    title="Billing",
                                    detail="Update failed",
                                )
                            ]
                            * 2,
                        ]
                    data["operations"]["jobs"] = [
                        dict(
                            pool="8001",
                            kind="diagnostic",
                            id="sample",
                            status="interrupted",
                            summary="诊断无法继续：TimeoutError",
                            steps=[
                                dict(
                                    label="流式 Responses · low",
                                    status="failed",
                                    detail="检查失败：TimeoutError",
                                )
                            ],
                        )
                    ]
                return route.fulfill(response=reply, json=data)
            return route.abort()

        page = browser.new_page(viewport={"width": 360, "height": 820}, service_workers="block")
        watch(page, errors)
        page.route("**/*", respond)
        page.goto(address + "/ops/?lang=en")
        expect(page.locator("#nativeBilling .nav-icon")).to_have_count(1)
        expect(page.locator(".pool-tile[data-condition=warn]").first).to_contain_text("Codex · 0/2")
        expect(page.locator(".pool-tile[data-condition=warn]").first).to_contain_text(
            "Codex quota limited"
        )
        expect(page.locator("#nativeBilling")).to_have_attribute(
            "href", "/pool-native/demo/management.html#/plugin-pages/cpa-key-billing/0"
        )
        expect(page.locator("#publicConsole")).to_have_attribute(
            "href", "https://usage.example.com/demo/?lang=en"
        )
        expect(page.locator(".guard-notice:visible").first).to_contain_text("resume automatically")
        page.locator(".pool-settings-btn:visible").first.click()
        expect(page.locator(".quota-guard:visible").first).to_contain_text("resume automatically")
        expect(page.locator('[data-setting-link="maintenance"]')).to_be_visible()
        english_ui(page)
        page.keyboard.press("Escape")
        add = page.locator("[data-codex-pool]:visible").first
        add.click()
        form = page.locator(".codex-connect")
        expect(form.locator("a")).to_have_attribute("rel", "noopener noreferrer")
        english_ui(page)
        form.locator("input").fill(
            "http://localhost:1455/auth/callback?code=example&state=synthetic"
        )
        form.locator('button[type="submit"]').click()
        expect(form).to_contain_text("account", ignore_case=True)
        expect(form.locator("input")).to_have_count(0)
        assert codex_steps == ["start", "callback", "status"]
        page.keyboard.press("Escape")
        service = page.locator(".service-details:visible").first
        service.locator(":scope > summary").click()
        expect(service.locator(".service-part")).to_have_count(3)
        service.locator(".service-part").last.locator("summary").click()
        expect(service.locator(".relay-help")).to_be_visible()
        for width in (320, 390, 1280):
            page.set_viewport_size(dict(width=width, height=830))
            fits(page)
            check_controls(page)
        service.locator(":scope > summary").click()
        details = page.locator(".quota-account-details:visible").first
        details.locator("summary").click()
        expect(details).to_contain_text("7 days")
        check_controls(page)
        accounts = details.locator(".quota-account-row")
        expect(accounts.first).not_to_contain_text("5 hours")
        expect(accounts.nth(1)).to_contain_text("5 hours")
        for width in (320, 390, 820, 1440):
            page.set_viewport_size(dict(width=width, height=840))
            fits(page)
            check_controls(page)
            assert accounts.first.evaluate("""e=>{
                const button=e.querySelector('button').getBoundingClientRect();
                const row=e.getBoundingClientRect(), user=e.querySelector('strong').getBoundingClientRect();
                return button.width<180 && button.right<=row.right+1 &&
                    (innerWidth<1200 || (user.top<button.bottom && user.right<button.left));
            }""")
        page.set_viewport_size(dict(width=360, height=820))
        accounts.first.locator(".account-reset").click()
        expect(page.locator("#reset-apply")).to_be_visible()
        english_ui(page)
        page.locator("#reset-choice").select_option("1")
        page.locator("#reset-apply").click()
        expect(page.locator(".guard-result")).to_contain_text("One banked reset was used")
        page.keyboard.press("Escape")
        page.goto(address + "/ops/?lang=en#maintenance")
        expect(page.locator("#maintenance-view")).to_be_visible()
        expect(page.locator(".maintenance-group")).to_have_count(5)
        expect(page.locator(".maintenance-row")).to_have_count(5)
        expect(page.locator(".maintenance-clock")).to_have_text(
            [
                "Daily at 03:30 UTC",
                "Daily at 04:00:05 UTC",
                "Daily at 04:30 UTC",
                "Daily at 04:55 UTC",
            ]
        )
        expect(page.locator(".maintenance-more:visible")).to_have_count(0)
        expect(
            page.locator('[data-target="billing-all"] [data-maintenance="enable_daily"]')
        ).to_have_count(0)
        keeper = page.locator('[data-target="keeper-all"]')
        keeper.locator(".maintenance-toggle").click()
        expect(keeper.locator(".maintenance-members li")).to_have_count(3)
        expect(keeper.locator(".maintenance-members li").nth(1)).to_contain_text("Rollback blocked")
        expect(keeper.locator(".maintenance-issue")).to_have_count(0)
        expect(keeper.locator('[data-maintenance="backup"]')).to_be_enabled()
        expect(keeper.locator('[data-maintenance="rollback"]')).to_be_disabled()
        keeper.locator('[data-maintenance="disable_daily"]').click()
        expect(page.locator("#maintenance-target")).to_contain_text("Spruce, Ocean, Ridge")
        page.keyboard.press("Escape")
        keeper.locator(".maintenance-toggle").click()
        price = page.locator('[data-target="prices-all"]')
        expect(price.locator(".maintenance-issue")).to_have_count(0)
        price.locator(".maintenance-toggle").click()
        expect(price.locator(".maintenance-members li")).to_have_count(3)
        expect(price.locator(".maintenance-more")).to_contain_text("7 / 8")
        expect(price.locator(".maintenance-more")).to_contain_text("Unpriced and blocked: 1")
        english_ui(page)
        fits(page)
        price.locator('[data-maintenance="refresh"]').click()
        expect(page.locator("#maintenance-impact")).to_contain_text(
            "Custom prices and past charges stay unchanged"
        )
        page.locator("#maintenance-cancel").click()
        price.locator(".maintenance-toggle").click()
        page.locator("#maintenance-clock-edit").click()
        expect(page.locator('[name="timezone"]')).to_have_value("UTC")
        expect(page.locator('[name="timezone"] option[value="Etc/UTC"]')).to_have_count(0)
        expect(page.locator('[name="cpa-minute"] option')).to_have_count(12)
        expect(page.locator('[data-component="keeper"] .clock-keep')).to_contain_text("04:00:05")
        expect(page.locator("#maintenance-confirm")).to_be_disabled()
        page.locator('[name="limit-hours"]').check()
        expect(page.locator("#maintenance-confirm")).to_be_disabled()
        expect(page.locator(".clock-hint")).to_contain_text("Billing reference prices")
        page.select_option('[name="prices-minute"]', "50")
        expect(page.locator("#maintenance-confirm")).to_be_enabled()
        page.select_option('[name="end-hour"]', "06")
        page.select_option('[name="cpa-minute"]', "40")
        page.select_option('[name="timezone"]', "Europe/Paris")
        fits(page)
        english_ui(page)
        page.locator("#maintenance-confirm").click()
        expect(page.locator("#maintenance-title")).to_have_text("Review schedule")
        expect(page.locator("#maintenance-target")).to_contain_text("03:30 → 03:40")
        expect(page.locator("#maintenance-target")).to_contain_text("Unrestricted → 02:00-06:00")
        expect(page.locator("#maintenance-target")).to_contain_text("04:55 → 04:50")
        page.locator("#maintenance-confirm").click()
        expect(page.locator("#maintenance-dialog")).to_be_hidden()
        page.locator("#maintenance-clock-edit").wait_for()
        assert len(schedule_edits) == 1
        deck = page.locator('[data-target="deck-all"]')
        stale_offer = True
        page.locator("#refreshBtn").click()
        expect(page.locator("#maintenance-status")).to_contain_text("Check for updates again")
        expect(deck.locator('[data-maintenance="upgrade"]')).to_have_count(0)
        expect(deck.locator('[data-maintenance="check"]')).to_be_enabled()
        expect(deck.locator(".maintenance-issue")).to_have_count(0)
        expect(deck.locator(".maintenance-plan")).to_contain_text("Manual")
        expect(deck.locator(".maintenance-more")).not_to_contain_text("Next run")
        expect(price.locator(".maintenance-version")).to_have_text("Skipped")
        expect(price.locator(".maintenance-issue")).to_have_count(0)
        price.locator(".maintenance-toggle").click()
        expect(price.locator(".maintenance-more")).to_contain_text("held the lock")
        expect(price.locator(".maintenance-more")).to_contain_text("Last verified catalog")
        fits(page)
        price.locator(".maintenance-toggle").click()
        stale_offer = False
        page.locator("#refreshBtn").click()
        deck.locator('[data-maintenance="upgrade"]').click()
        expect(page.locator("#maintenance-target")).to_contain_text(candidate)
        page.clock.install()
        page.locator("#maintenance-confirm").click()
        expect(page.locator("#maintenance-list")).to_have_attribute("aria-busy", "true")
        page.evaluate("""() => {
            Object.defineProperty(document, "hidden", {configurable: true, value:true});
            document.dispatchEvent(new Event("visibilitychange"));
        }""")
        reads = len(maintenance_reads)
        page.clock.fast_forward(60_000)
        assert len(maintenance_reads) == reads
        page.evaluate("""() => {
            delete document.hidden;
            document.dispatchEvent(new Event("visibilitychange"));
        }""")
        expect(page.locator("#maintenance-status")).to_contain_text("Completed", timeout=10000)
        assert len(deck_updates) == 1 and len(maintenance_reads) == reads + 1
        expect(deck).to_contain_text("v" + candidate)
        expect(deck.locator('[data-maintenance="upgrade"]')).to_have_count(0)
        deck.locator(".maintenance-toggle").click()
        manual = deck.get_by_role("button", name="Switch to manual · CPA Deck")
        expect(manual).to_have_text("Switch to manual")
        manual.click()
        expect(page.locator("#maintenance-title")).to_have_text("Switch to manual · CPA Deck")
        page.locator("#maintenance-cancel").click()
        deck.locator(".maintenance-toggle").click()
        panel = page.locator('[data-target="cpa-all"]')
        expect(panel.locator(".maintenance-clock")).to_contain_text("03:40 Europe/Paris")
        panel.locator(".maintenance-toggle").click()
        expect(panel.locator('[data-maintenance="rollback"]')).to_be_disabled()
        expect(
            page.get_by_text("Update check failed. Separate backup completed.", exact=False).first
        ).to_be_visible()
        panel.locator('[data-maintenance="enable_daily"]').click()
        expect(page.locator("#maintenance-dialog")).to_contain_text("Check daily")
        page.locator("#maintenance-cancel").click()
        expect(panel.locator('[data-maintenance="disable_backup"]')).to_be_visible()
        panel.locator('[data-maintenance="upgrade"]').click()
        expect(page.locator("#maintenance-dialog")).to_contain_text("1.1")
        english_ui(page)
        page.locator("#maintenance-cancel").click()
        english_ui(page)
        for width in (320, 390, 820, 1280, 1440):
            page.set_viewport_size(dict(width=width, height=840))
            fits(page)
        page.set_viewport_size(dict(width=360, height=820))
        page.goto(address + "/ops/?lang=en#host")
        expect(page.locator("#hostView")).to_be_visible()
        expect(page.locator("#alertList > .alert-row.bad")).to_have_count(1)
        expect(page.locator("#alertList .host-notes")).to_be_visible()
        expect(page.locator("#alertList .host-notes .alert-row")).to_be_hidden()
        page.locator("#alertList .host-notes summary").click()
        expect(page.locator("#alertList .host-notes .alert-row")).to_be_visible()
        english_ui(page)
        page.goto(address + "/ops/?lang=en#registry")
        page.locator("#registry-list article").first.wait_for()
        page.locator("#registry-add").click()
        expect(page.locator("#registry-dialog")).to_be_visible()
        english_ui(page)
        page.locator("#registry-cancel").click()
        page.locator('[data-edit-pool="demo"]').click()
        page.locator("#registry-fields [name=displayName]").fill("Brook team")
        page.locator("#registry-fields [name=summary]").fill("Project")
        page.locator("#registry-fields [name=slug]").fill("brook")
        page.locator("#registry-confirm").click()
        expect(page.locator("#registry-details")).to_contain_text("/api/demo/v1")
        expect(page.locator("#registry-details")).to_contain_text("/api/brook/v1")
        english_ui(page)
        fits(page)
        page.locator("#registry-confirm").click()
        assert len(pool_edits) == 1
        page.locator("#registry-retire input").check()
        page.locator("#registry-confirm").click()
        expect(page.locator("#registry-dialog")).to_be_hidden()
        assert len(pool_edits) == 2
        mode = "scoped"
        page.goto(address + "/ops/pools/demo/?lang=en")
        expect(page.locator("#maintenance-link")).to_be_hidden()
        page.locator("[data-codex-pool]:visible").first.click()
        with page.expect_response("**/codex/connect"):
            page.locator(".codex-connect form button[type=button]").click()
        assert codex_steps[-2:] == ["start", "cancel"]
        page.locator(".pool-settings-btn:visible").first.click()
        expect(
            page.locator('[data-setting-link="maintenance"],[data-setting-link="registry"]')
        ).to_have_count(0)
        switch = page.locator(".guard-switch:visible").first
        switch.click()
        form = page.locator("#quotaGuardForm")
        form.locator("[name=resume]").check()
        english_ui(page)
        form.locator("[type=submit]").click()
        expect(form).to_be_hidden()
        assert guard_calls == [dict(action="disable-resume", expectedVersion="sample", pool="8001")]
        mode = "standalone"
        page.goto(address + "/ops/pools/demo/?lang=en&fresh=1")
        scoped = page.locator(".quota-account-details:visible").first
        scoped.locator("summary").click()
        expect(page.locator(".guard-switch")).to_have_count(0)
        expect(page.locator("[data-codex-pool]")).to_have_count(0)
        expect(page.locator("#maintenance-link")).to_be_hidden()
        scoped.locator(".native-only .account-reset").click()
        expect(page.locator("#reset-choice")).to_be_visible()
        english_ui(page)
        page.locator("#reset-cancel").click()
        page.close()
        assert not errors, errors
        print("Managed export, profile, pool tools and quota protection OK", flush=True)


def authenticated(browser, server, actor, width, errors):
    page = browser.new_page(
        viewport={"width": width, "height": 900},
        reduced_motion="reduce",
        service_workers="block",
        locale="zh-CN",
    )
    watch(page, errors)
    assertion = server.issuer.assertion(actor)

    def route_request(route):
        req = route.request
        url = urlsplit(req.url)
        if url.scheme != "https" or url.netloc != HOST:
            errors.append("unexpected external request")
            route.abort()
            return
        headers = {
            k: v
            for k, v in req.headers.items()
            if k in ("content-type", "origin", "x-deck-request", "sec-fetch-site")
        }
        headers.update({"host": HOST, "cf-access-jwt-assertion": assertion})
        target = url.path + ("?" + url.query if url.query else "")
        response = server.client.request(
            req.method, target, headers=headers, content=req.post_data_buffer
        )
        send = {
            k: v
            for k, v in response.headers.items()
            if k not in ("content-length", "transfer-encoding", "connection")
        }
        route.fulfill(status=response.status_code, headers=send, body=response.content)

    page.route("**/*", route_request)
    return page


def exercise(browser, english=False):
    suffix = "?lang=en" if english else ""
    saved = "saved and verified" if english else "已保存并核对"

    def check_form(page):
        if english:
            english_ui(page)
        else:
            fits(page)

    errors = []
    with site(codex_login=True) as server:
        page = authenticated(browser, server, OWNER, 1440, errors)
        page.goto(ORIGIN + "/ops/" + suffix)
        link = page.locator("#nativeBilling")
        expect(page.locator("[data-codex-pool]")).to_be_visible()
        expect(link).to_have_attribute("href", BILLING_LINK)
        expect(link).to_have_attribute("rel", "noopener noreferrer")
        page.select_option("#workspacePool", "ocean")
        expect(link).to_be_hidden()
        expect(page.locator("[data-codex-pool]:visible")).to_have_count(0)
        expect(link).not_to_have_attribute("href", BILLING_LINK)
        expect(page.locator("#nativeKeeper")).to_have_attribute(
            "href", "https://metrics.example.com/"
        )
        page.select_option("#workspacePool", "spruce")
        page.goto(ORIGIN + "/ops/#registry")
        disable, enable = ("Disable", "Enable") if english else ("停用", "恢复")
        for action, after in ((disable, enable), (enable, disable)):
            page.get_by_role("button", name=action + " Ocean").click()
            expect(page.locator("#registry-preview")).to_be_visible()
            check_form(page)
            page.click("#registry-confirm")
            expect(page.get_by_role("button", name=after + " Ocean")).to_be_visible()
            assert server.state.enabled(server.b) == (action == enable)
        page.goto(ORIGIN + "/ops/#admins")
        page.click("#add-admin")
        for name, value in (("alias", "team"), ("fullname", "Example User"), ("email", MEMBER)):
            page.fill(f'#admin-form [name="{name}"]', value)
        page.check(f'#pool-list [value="{server.a.number}"]')
        check_form(page)
        page.click("#save-admin")
        expect(page.locator("#admin-list")).to_contain_text(MEMBER)
        page.close()
        print("Admin grant and links OK", flush=True)
        page = authenticated(browser, server, MEMBER, 390, errors)
        page.goto(ORIGIN + "/ops/pools/spruce/" + suffix + "#members")
        expect(page.locator('#workspaceNav a[href="#members"] .nav-icon')).to_have_attribute(
            "aria-hidden", "true"
        )
        expect(page.locator("#nativeBilling .nav-icon")).to_have_count(1)
        expect(page.locator("#maintenance-view")).to_have_count(0)
        expect(page.locator("#maintenance-link")).to_be_hidden()
        expect(page.locator("[data-global-view]:not([hidden])")).to_have_count(0)
        expect(page.locator("#nativeBilling")).to_have_attribute("href", BILLING_LINK)
        expect(page.locator("#opsAdministratorsLink")).to_be_hidden()
        expect(page.locator("body")).not_to_contain_text("Ocean")
        page.click("#createCpaKey")
        page.select_option("#keyCreateForm [name=memberChoice]", "new")
        page.fill("#keyCreateForm [name=alias]", "Orchid")
        page.fill("#keyCreateForm [name=fullname]", "Synthetic Member")
        check_form(page)
        page.click("#keyCreateForm [type=submit]")
        page.locator(".credential-result").wait_for()
        if english:
            page.evaluate("document.querySelector('[data-deck-language]').click()")
            expect(page.locator(".credential-result")).to_be_visible()
            assert page.url.endswith("?lang=en#members")
        assert len(server.cpa.keys) == 2
        key = server.cpa.keys[-1]
        assert (
            key in page.locator(".credential-result").inner_text()
            or key in page.locator(".credential-result").inner_html()
        )
        page.click("#modalClose")
        assert key not in page.content()
        assert key not in page.evaluate("JSON.stringify([localStorage,sessionStorage])")
        print("Key creation and one-time display OK", flush=True)
        member = page.locator(".member-person").filter(has_text="Orchid")
        member.wait_for()
        if member.get_attribute("open") is None:
            member.locator("summary").click()
        member.locator("[data-member-key-budget]").click()
        page.locator('[data-limit-view="concurrency"]').click()
        page.fill("#keyConcurrencyForm [name=concurrency]", "3")
        check_form(page)
        page.click("#keyConcurrencyForm [type=submit]")
        expect(page.locator("#budgetFeedback")).to_contain_text(saved)
        page.locator('[data-limit-view="budget"]').click()
        page.check("#keyBudgetForm [name=enabled]")
        page.fill("#keyBudgetForm [name=amount]", "10")
        page.select_option("#keyBudgetForm [name=period]", "daily")
        check_form(page)
        page.click("#keyBudgetForm [type=submit]")
        expect(page.locator("#budgetFeedback")).to_contain_text(saved)
        assert server.cpa.active[scope(key)]["concurrency_limit"] == 3
        assert server.cpa.active[scope(key)]["plan_id"] in server.cpa.plans
        page.click("#modalClose")
        member.locator("[data-member-key-delete]").click()
        expect(page.locator("#modalTitle")).to_contain_text("deleted" if english else "已删除")
        assert key not in server.cpa.keys and len(server.other.keys) == 1
        page.close()
        print("Scoped concurrency, budget and revocation OK", flush=True)
        assert not errors, errors


def inspect_first_run(browser, screenshots=False):
    from cpa_deck.managed.guide import Guide
    from tests.test_setup import config

    class Preview(Guide):
        def actor(self, token):
            return "owner"

        def run(self, actor, token):
            self.state = "done"

    with TemporaryDirectory() as temp:
        for lang, width, mode in (
            ("zh", 1280, "new"),
            ("en", 360, "existing"),
            ("zh", 320, "existing"),
            ("zh", 1280, "existing"),
            ("en", 320, "existing"),
            ("en", 1280, "new"),
            ("en", 320, "new"),
            ("zh", 390, "new"),
        ):
            app = Preview(config(Path(temp)), OWNER, ())
            page = browser.new_page(viewport={"width": width, "height": 816})
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))

            def render(route):
                if urlsplit(route.request.url).path != "/ops/setup/":
                    return route.abort()
                if route.request.method == "POST":
                    assert app.start("owner", "synthetic", route.request.post_data_buffer)
                    if app.worker:
                        app.worker.join(1)
                return route.fulfill(
                    content_type="text/html; charset=utf-8", body=app.render(lang == "en", "owner")
                )

            page.route("**/*", render)
            page.goto("https://deck.example.com/ops/setup/?lang=" + lang)
            fits(page)
            if screenshots and (width, lang) in ((1280, "zh"), (360, "en")):
                page.screenshot(
                    path=ROOT
                    / "docs/images"
                    / ("setup.png" if width == 1280 else "setup-mobile.png")
                )
            page.locator('button[value="' + mode + '"]').click()
            page.locator('[name="slug"]').fill("spruce")
            expect(page.locator('[name="deck_mode"]')).to_have_value("off")
            page.select_option('[name="deck_mode"]', value="check")
            page.locator('[name="deck_time"]').fill("06:15")
            if mode == "new":
                page.locator('[name="api"]').fill("api.example.com")
                expect(page.locator("input:checked")).to_have_count(0)
                page.locator('[name="writes"]').check()
                page.locator('[name="native_write"]').check()
                page.select_option('[name="timezone"]', label="Europe/Paris")
                page.locator('[name="maintenance"]').check()
                page.locator('[name="billing_backups"]').check()
                page.locator('[name="keeper_updates"]').check()
                page.locator('[name="cpa"]').fill("02:40")
                expect(page.locator('input[type="time"][step="300"]')).to_have_count(5)
                page.locator('[name="prices"]').check()
                page.locator('[name="price_time"]').fill("04:45")
            else:
                expect(page.locator(".addon label")).to_have_text(["Key Billing", "Usage Keeper"])
                expect(page.locator(".addon small").first).to_contain_text("24/72")
                expect(page.locator('.addon a[rel="noopener noreferrer"]')).to_have_count(2)
                expect(page.locator("input:checked")).to_have_count(2)
                for key in ("keeper", "billing"):
                    if (key == "keeper" and width == 320) or (key == "billing" and lang == "en"):
                        page.locator(f'[name="{key}"]').uncheck()
                checked = set(
                    page.locator("input:checked").evaluate_all("(els) => els.map(el => el.name)")
                )
                expect(page.locator('input[type="password"]')).to_have_count(0)
            fits(page)
            page.locator('button[value="review"]').click()
            expect(page.locator("h1")).to_have_text(
                "Review and install" if lang == "en" else "核对后安装"
            )
            fits(page)
            if mode == "new":
                expect(page.locator("body")).to_contain_text("Europe/Paris")
                assert app.price_time == "04:45:00"
                assert app.times["cpa"] == "02:40:00" and set(app.schedule) == {"keeper", "billing"}
            else:
                assert app.connections == checked
            page.locator('button[value="back"]').click()
            expect(page.locator('[name="slug"]')).to_have_value("spruce")
            if mode == "existing":
                assert (
                    set(
                        page.locator("input:checked").evaluate_all(
                            "(els) => els.map(el => el.name)"
                        )
                    )
                    == checked
                )
            if mode == "new":
                expect(page.locator('[name="keeper_updates"]')).to_be_checked()
                expect(page.locator('[name="cpa"]')).to_have_value("02:40")
            page.locator('button[value="review"]').click()
            expect(page.locator('[name="confirm"]')).not_to_be_checked()
            page.locator('[name="confirm"]').check()
            page.locator('button[value="install"]').click()
            expect(page.locator("h1")).to_have_text(
                "Installation complete" if lang == "en" else "安装完成"
            )
            expect(page.locator("body")).to_contain_text("18743" if mode == "new" else "8740")
            if mode == "new":
                expect(page.locator("ol li")).to_have_count(3)
                expect(page.locator("ol li").first).to_contain_text("Codex")
            fits(page)
            assert (
                not errors
                and app.plan[0] == mode
                and app.deck_mode == "check"
                and app.deck_time == "06:15"
            )
            page.close()
    print("First-run guide in both languages and both modes OK", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", action="store_true")
    parser.add_argument("--channel")
    parser.add_argument("--only", choices=("demo", "writes", "language"))
    args = parser.parse_args()
    with sync_playwright() as app:
        browser = app.chromium.launch(
            channel=args.channel,
            args=["--disable-gpu", "--renderer-process-limit=2", "--disable-background-networking"],
        )
        try:
            if args.only in (None, "demo"):
                inspect_demo(browser, args.screenshots)
            if args.only in (None, "writes"):
                exercise(browser)
            if args.only in (None, "language"):
                inspect_language(browser, args.screenshots)
                inspect_managed_language(browser)
                inspect_first_run(browser, args.screenshots)
                exercise(browser, english=True)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
