"""Run the real UI against synthetic data only. No credentials or external origin needed."""

import argparse
from pathlib import Path
import sys
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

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
      const changed = stacks.map((s,i) => i === 1 ? {...s,statusText:'测试更新'} : s);
      renderStacks(changed);
      const after = [...els.stackList.children];
      renderStacks(stacks);
      workspaceUpdate();
      return before[0] === after[0] && before[1] !== after[1] && before[2] === after[2] &&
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
            expect(health).to_contain_text("待定价")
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
            screenshot(page, "usage", save)
            page.locator('[data-usage-period="usage24h"]').press("ArrowRight")
            expect(page.locator("#usageContent")).to_contain_text("30,318")
            page.select_option("#usageModel", index=1)
            expect(page.locator("#usageContent")).not_to_contain_text("30,318")
            fits(page)
            page.close()
            assert not errors, errors
            print("Layout and filters OK", width, flush=True)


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


def exercise(browser):
    errors = []
    with site() as server:
        page = authenticated(browser, server, OWNER, 1440, errors)
        page.goto(ORIGIN + "/ops/")
        link = page.locator("#nativeBilling")
        expect(link).to_have_attribute("href", BILLING_LINK)
        expect(link).to_have_attribute("rel", "noopener noreferrer")
        page.select_option("#workspacePool", "ocean")
        expect(link).to_be_hidden()
        expect(link).not_to_have_attribute("href", BILLING_LINK)
        expect(page.locator("#nativeKeeper")).to_have_attribute(
            "href", "https://metrics.example.com/"
        )
        page.select_option("#workspacePool", "spruce")
        page.goto(ORIGIN + "/ops/#registry")
        for action, after in (("停用", "恢复"), ("恢复", "停用")):
            page.get_by_role("button", name=action + " Ocean").click()
            expect(page.locator("#registry-preview")).to_be_visible()
            page.click("#registry-confirm")
            expect(page.get_by_role("button", name=after + " Ocean")).to_be_visible()
            assert server.state.enabled(server.b) == (action == "恢复")
        page.goto(ORIGIN + "/ops/#admins")
        page.click("#add-admin")
        for name, value in (("alias", "team"), ("fullname", "Example User"), ("email", MEMBER)):
            page.fill(f'#admin-form [name="{name}"]', value)
        page.check(f'#pool-list [value="{server.a.number}"]')
        page.click("#save-admin")
        expect(page.locator("#admin-list")).to_contain_text(MEMBER)
        page.close()
        print("Admin grant and links OK", flush=True)
        page = authenticated(browser, server, MEMBER, 390, errors)
        page.goto(ORIGIN + "/ops/pools/spruce/#members")
        expect(page.locator("#nativeBilling")).to_have_attribute("href", BILLING_LINK)
        expect(page.locator("#opsAdministratorsLink")).to_be_hidden()
        expect(page.locator("body")).not_to_contain_text("Ocean")
        page.click("#createCpaKey")
        page.select_option("#keyCreateForm [name=memberChoice]", "new")
        page.fill("#keyCreateForm [name=alias]", "Orchid")
        page.fill("#keyCreateForm [name=fullname]", "Synthetic Member")
        fits(page)
        page.click("#keyCreateForm [type=submit]")
        page.locator(".credential-result").wait_for()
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
        fits(page)
        page.click("#keyConcurrencyForm [type=submit]")
        expect(page.locator("#budgetFeedback")).to_contain_text("已保存并核对")
        page.locator('[data-limit-view="budget"]').click()
        page.check("#keyBudgetForm [name=enabled]")
        page.fill("#keyBudgetForm [name=amount]", "10")
        page.select_option("#keyBudgetForm [name=period]", "daily")
        fits(page)
        page.click("#keyBudgetForm [type=submit]")
        expect(page.locator("#budgetFeedback")).to_contain_text("已保存并核对")
        assert server.cpa.active[scope(key)]["concurrency_limit"] == 3
        assert server.cpa.active[scope(key)]["plan_id"] in server.cpa.plans
        page.click("#modalClose")
        member.locator("[data-member-key-delete]").click()
        expect(page.locator("#modalTitle")).to_contain_text("已删除")
        assert key not in server.cpa.keys and len(server.other.keys) == 1
        page.close()
        print("Scoped concurrency, budget and revocation OK", flush=True)
        assert not errors, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", action="store_true")
    parser.add_argument("--channel")
    parser.add_argument("--only", choices=("demo", "writes"))
    args = parser.parse_args()
    with sync_playwright() as app:
        browser = app.chromium.launch(channel=args.channel)
        try:
            if args.only != "writes":
                inspect_demo(browser, args.screenshots)
            if args.only != "demo":
                exercise(browser)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
