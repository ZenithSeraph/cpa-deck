"""Run the real UI against synthetic data only. No credentials or external origin needed."""

import argparse
from contextlib import closing, redirect_stdout
from io import StringIO
import os
import re
import sqlite3
import time
from tempfile import TemporaryDirectory
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.export_ui import export  # noqa: E402
from cpa_deck import __version__  # noqa: E402
from cpa_deck.demo import demo  # noqa: E402
from cpa_deck.native import key_id, scope  # noqa: E402
from tests.support import (  # noqa: E402
    BILLING_LINK,
    HOST,
    MEMBER,
    ORIGIN,
    OWNER,
    edit_snapshot,
    local_server,
    rid,
    site,
)


def maintenance_tab(page, name):
    tab = page.locator(f'[data-maintenance-tab="{name}"]')
    tab.click()
    expect(tab).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#maintenance-list")).to_have_attribute("data-view", name)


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


def check_button_row(page, selector):
    """Compare actual control edges, including buttons with icons or wrapping labels."""
    rows = page.locator(selector + ":visible").evaluate_all("""nodes => nodes.map(row =>
      [...row.querySelectorAll(':scope > button, :scope > a.btn')].filter(b => b.offsetWidth)
        .map(b => {
          const r = b.getBoundingClientRect();
          const icon = b.querySelector('svg')?.getBoundingClientRect();
          return [r.top, r.bottom, b.scrollWidth - b.clientWidth,
            icon?.height ? Math.abs(icon.top + icon.height / 2 - r.top - r.height / 2) : 0];
        }))""")
    assert rows, (page.viewport_size, selector)
    minimum = 32 if selector == ".usage-periods" else 40
    for row in rows:
        for top, bottom, overflow, offset in row:
            assert (
                abs(top - row[0][0]) <= 1
                and abs(bottom - row[0][1]) <= 1
                and bottom - top >= minimum
                and overflow <= 1
                and offset <= 1
            ), (page.viewport_size, selector, row)


def check_usage_controls(page):
    check_button_row(page, ".usage-periods")
    sizes = page.locator(".usage-periods:visible, .usage-model-filter select:visible").evaluate_all(
        "els => els.map(el => el.getBoundingClientRect().height)"
    )
    assert len(sizes) >= 2 and max(sizes) - min(sizes) <= 1, (page.viewport_size, sizes)


def check_directory_edges(page):
    rows = page.locator(".admin-list:visible .admin-row:visible")
    assert rows.evaluate_all("""rows => rows.length > 0 && rows.every(row => {
      const frame = row.parentElement.getBoundingClientRect();
      const box = row.getBoundingClientRect();
      return box.left >= frame.left + 12 && box.right <= frame.right - 12 &&
        row.scrollWidth <= row.clientWidth + 1;
    })"""), page.viewport_size
    if page.locator(".admin-help").is_visible() and page.locator(".admin-filter").is_visible():
        assert page.evaluate("""() => {
          const top = document.querySelector('.admin-filter').getBoundingClientRect().top;
          return top >= document.querySelector('.admin-help').getBoundingClientRect().bottom + 10;
        }""")


def check_maintenance_controls(page):
    check_button_row(page, ".maintenance-main > .admin-actions")
    if page.viewport_size["width"] >= 1200:
        heights = page.locator(".maintenance-main .btn:visible").evaluate_all(
            "buttons => buttons.map(b => b.getBoundingClientRect().height)"
        )
        assert len(heights) >= 4 and max(heights) - min(heights) <= 1, heights


def check_token_columns(page):
    """The third column is a value, not a full-width share meter, without money."""
    original = page.viewport_size
    page.evaluate("""() => {
        const usage24h = {available:true, requests:24, totalTokens:12000};
        renderUsage({usageSummary:{available:true, usage24h}, keyUsage24h:[{label:'Oak',usage24h}]});
    }""")
    table = page.locator(".usage-table.no-share")
    expect(table.locator("thead th").last).to_have_text("Tokens")
    for width in (320, 680, 720, 721, 1280):
        page.set_viewport_size(dict(width=width, height=800))
        fits(page)
        assert table.evaluate("""el => {
          const [headers, values] = [...el.rows].map(row =>
            [...row.cells].map(c => c.getBoundingClientRect()));
          return headers.length === 3 && values.length === 3 && headers.every((r,i) =>
            r.width > 24 && Math.abs(r.right-values[i].right) <= 1 &&
            Math.abs(r.left-values[i].left) <= 1);
        }"""), width
    page.set_viewport_size(original)
    page.evaluate("renderUsage(lastPayload.stacks[0])")


def layout_sample(page, name):
    """Opt-in viewport samples from synthetic views, separate from the documentation."""
    width = page.viewport_size["width"]
    if not os.getenv("DECK_LAYOUT_REVIEW"):
        return
    if name != "permissions-focus" and width not in (360, 390, 1280, 1366, 1440):
        return
    lang = page.locator("html").get_attribute("lang")
    assert lang in ("zh-CN", "en-US", "zh-Hans", "en")
    directory = Path(os.environ["DECK_LAYOUT_REVIEW"])
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}-{lang}-{width}.png"
    page.screenshot(path=path, animations="disabled")


def check_heading(page):
    """Compare text starts, not the edge of the logo or the padded heading box."""
    assert page.evaluate("""() => {
      const brand = document.querySelector('.pool-choice-brand, .page-heading .eyebrow');
      const left = node => {
        const r = document.createRange();
        r.selectNodeContents(node);
        return r.getBoundingClientRect().left;
      };
      const title = left(document.querySelector('h1'));
      const sync = document.querySelector('#publicSyncState');
      return Math.abs(left(brand.lastChild) - title) <= 1 &&
        (!sync || Math.abs(left(sync) - title) <= 1);
    }"""), page.viewport_size


def accept_dialog(dialog):
    dialog.accept()


def watch(page, errors):
    page.set_default_timeout(6000)
    page.on("pageerror", lambda exc: errors.append(str(exc)[:120]))
    page.on(
        "response",
        lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None,
    )
    page.on("console", lambda msg: errors.append(msg.type) if msg.type == "error" else None)
    page.on("dialog", accept_dialog)


def screenshot(page, name, save):
    if not save:
        return
    width = page.viewport_size["width"]
    if width in (1440, 390):
        path = ROOT / "docs" / "images" / (name + ("-mobile" if width == 390 else "") + ".png")
        path.parent.mkdir(parents=True, exist_ok=True)
        page.evaluate("window.scrollTo({top:0, behavior:'instant'})")
        # Capture the final controls and complete rows, even on a phone.
        page.screenshot(path=str(path), animations="disabled", full_page=True)


def check_theme(page):
    picker = page.locator("[data-deck-theme]")
    root = page.locator("html")
    menu = page.locator("#appearanceMenu")

    def select(scheme):
        picker.click()
        expect(menu).to_be_visible()
        expect(menu.locator('[role="menuitemradio"]')).to_have_count(3)
        assert menu.evaluate("""node => {
            const rect = node.getBoundingClientRect();
            return rect.left >= 0 && rect.right <= innerWidth && node.scrollWidth <= node.clientWidth + 1;
        }""")
        option = menu.locator(f'[value="{scheme}"]')
        option.click()
        expect(option).to_have_attribute("aria-checked", "true")
        expect(menu).to_be_hidden()
        expect(picker).to_be_focused()

    page.emulate_media(color_scheme="dark")
    select("system")
    expect(root).to_have_attribute("data-theme", "dark")
    page.emulate_media(color_scheme="light")
    expect(root).to_have_attribute("data-theme", "light")
    picker.press("Enter")
    expect(menu.locator('[value="system"]')).to_be_focused()
    page.keyboard.press("End")
    expect(menu.locator('[value="dark"]')).to_be_focused()
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(picker).to_be_focused()
    expect(root).to_have_attribute("data-theme", "light")
    select("dark")
    expect(root).to_have_attribute("data-theme", "dark")
    page.emulate_media(color_scheme="dark")
    select("light")
    expect(root).to_have_attribute("data-theme", "light")
    select("system")
    expect(root).to_have_attribute("data-theme", "dark")


def inspect_navigation(page, width):
    """One pool switch. A refresh retains the other pools and never starts motion."""
    groups = page.locator(".stack-row:visible .quota-bars .weekly-group")
    expect(groups).to_have_count(1)
    expect(groups.first).to_contain_text("12 / 12")
    expect(groups.first.locator("progress")).to_have_count(1)
    if width in (390, 1440):
        check_theme(page)
    if width <= 860:
        toggle = page.locator("#navToggle")
        toggle.click()
        expect(page.locator('[data-workspace-view="pools"]')).to_be_focused()
        page.keyboard.press("Escape")
        expect(toggle).to_be_focused()
        expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(page.locator("#overviewGrid, .pool-tile, .pool-tools")).to_have_count(0)
    selection = page.locator("#workspacePool")
    expect(selection).to_have_count(1)
    before = selection.input_value()
    expect(page.locator(".stack-row:visible .stack-title h3")).to_have_text(
        selection.locator("option:checked").text_content()
    )
    assert page.evaluate("""() => {
      const stacks = lastPayload.cliproxyStacks;
      const before = [...els.stackList.children];
      const changed = stacks.map((s,i) => i === 1 ? {...s,poolStatus:'abnormal'} : s);
      renderStacks(changed);
      const after = [...els.stackList.children];
      renderStacks(stacks);
      workspaceUpdate();
      return before[0] === after[0] && before[1] !== after[1] && before[2] === after[2] &&
        after[1].querySelector('.stack-status.bad')?.textContent === deckT('服务异常') &&
        !els.stackList.children[1].querySelector('.stack-status.bad') &&
        !document.getAnimations().some(a=>a.playState==='running');
    }""")
    expect(selection).to_have_value(before)
    if width in (390, 1440):
        page.emulate_media(reduced_motion="no-preference")
        page.wait_for_function("() => viewMotion.matches")
        assert page.evaluate("""() => {
          const slugs = lastPayload.cliproxyStacks.map(s => s.publicSlug);
          const first = poolSlugById[workspacePool];
          for(let n=1;n<=12;n++) workspaceNavigate('pools',slugs[n%slugs.length]);
          workspaceNavigate('pools',first);
          return poolSlugById[workspacePool] === first &&
            els.stackList.getAnimations({subtree:true}).filter(a => !a.transitionProperty).length <= 1;
        }""")
        page.emulate_media(reduced_motion="reduce")
        page.wait_for_function("() => !document.getAnimations().some(a=>a.playState==='running')")
    fits(page)


def check_pool_rows(page):
    issues = page.evaluate("""() => {
      const box = el => el.getBoundingClientRect();
      const visible = selector => [...document.querySelectorAll(selector)].filter(el => box(el).width);
      const errors = [];
      for (const panel of visible('[data-pool-content="pools"]')) {
        const heading = panel.previousElementSibling;
        if (heading && parseFloat(getComputedStyle(heading).borderBottomWidth) &&
            parseFloat(getComputedStyle(panel).borderTopWidth)) errors.push('double divider');
        const quota = panel.querySelector('.quota-summary-head strong');
        const health = panel.querySelector('.pool-health > h3');
        if (innerWidth >= 1200 && quota && health) {
          const center = node => box(node).top + box(node).height / 2;
          if (Math.abs(center(quota) - center(health)) > 1)
            errors.push(['column headings',center(quota),center(health)]);
        }
      }
      const rows = visible('summary.pool-fold');
      for (const selector of ['.quota-source', '.quota-account-details', '.pool-health > details']) {
        if (!rows.some(row => row.parentElement.matches(selector))) errors.push(selector);
      }
      for (const row of rows) {
        const name = row.querySelector('.fold-content > span');
        const icon = row.querySelector(':scope > [data-icon=chevron-down]');
        const r = box(row), i = box(icon), style = getComputedStyle(name);
        if (r.height < 47 || row.scrollWidth > row.clientWidth + 1 ||
            style.fontSize !== '16px' || style.fontWeight !== '500' ||
            Math.abs(box(name).left - r.left) > 1 || Math.abs(i.right - r.right) > 1 ||
            Math.abs(i.top + i.height / 2 - r.top - r.height / 2) > 1 ||
            box(row.querySelector('.fold-content')).right > i.left - 8) {
          errors.push([row.parentElement.className, style.fontSize, style.fontWeight,
                       r.height, i.right - r.right]);
        }
      }
      const metrics = visible('.pool-health .signal');
      if (!metrics.length) errors.push('no metrics');
      for (const metric of metrics) {
        const name = metric.querySelector('.signal-name'), value = metric.querySelector('strong');
        if ([name, value].some(el => getComputedStyle(el).fontSize !== '16px') ||
            Math.abs(box(value).right - box(metric).right) > 1 ||
            Math.abs(box(name).left - box(metric).left) > 1 ||
            box(name).right > box(value).left - 8) errors.push(metric.className);
      }
      return errors;
    }""")
    assert not issues, (page.viewport_size, issues)


def check_service_alignment(service):
    assert service.evaluate("""panel => {
      const box = el => el.getBoundingClientRect();
      const rows = [...panel.querySelectorAll('.service-part')];
      const edges = [], actions = [];
      for (const row of rows) {
        const header = row.querySelector('summary');
        const button = row.querySelector('button.btn');
        const count = box(header.querySelector('.service-count'));
        const stacked = getComputedStyle(header).display === 'grid';
        if (box(header).height < 48 || header.scrollWidth > header.clientWidth + 1) return false;
        edges.push(stacked ? count.left : count.right);
        if (button) {
          const action = box(button);
          actions.push(action.right);
          if (box(header).right > action.left || action.height < 39) return false;
        }
      }
      const aligned = values => !values.length || Math.max(...values)-Math.min(...values) < 1;
      return rows.length === 4 && aligned(edges) && aligned(actions);
    }""")


def check_deferred_views(page):
    """Count rendering work on an already loaded synthetic snapshot, without a network read."""
    result = page.evaluate("""() => {
      const view = workspaceView, stacks = lastPayload.cliproxyStacks;
      const original = {renderStacks,renderPoolOperations,renderResources};
      const calls = {overview:0,checks:0,host:0};
      const cycles = 10, time = callback => {
        const start = performance.now();
        for (let n=0;n<cycles;n++) callback();
        return Math.round((performance.now()-start)*10)/10;
      };
      try {
        // Same renderers and data. Timing is diagnostic, only work counts are a gate.
        const eagerMs = time(()=>{ renderStacks(stacks); renderPoolOperations(stacks); });
        renderStacks = (...args)=>{ calls.overview++; original.renderStacks(...args); };
        renderPoolOperations = (...args)=>{ calls.checks++; original.renderPoolOperations(...args); };
        renderResources = (...args)=>{ calls.host++; original.renderResources(...args); };
        const deferredMs = time(()=>{
          stacksDirty = checksDirty = hostDirty = true;
          for (const tab of ['guide','members','display','upstream']) {
            workspaceView = tab;
            renderCurrentSnapshot();
          }
        });
        const hidden = {...calls};
        workspaceView = 'pools';
        renderCurrentSnapshot();
        renderCurrentSnapshot();
        return {cycles, pools:stacks.length, eagerMs, deferredMs, hidden, shown:calls};
      } finally {
        workspaceView = view;
        renderStacks = original.renderStacks;
        renderPoolOperations = original.renderPoolOperations;
        renderResources = original.renderResources;
        workspaceUpdate();
      }
    }""")
    print("Deferred view rendering", result, flush=True)
    assert result["hidden"] == dict(overview=0, checks=0, host=0)
    assert result["shown"] == dict(overview=1, checks=1, host=0)


def inspect_account_filters(page):
    details = page.locator(".quota-account-details:visible").first
    rows = details.locator(".quota-account-row")
    expect(page.locator(".quota-account-row")).to_have_count(0)
    source = page.locator(".quota-source:visible").first
    expect(source.locator(".quota-facts")).to_be_hidden()
    source.locator("summary").click()
    expect(source.locator(".quota-facts")).to_be_visible()
    assert source.evaluate("""el => {
      const facts = el.querySelector('.quota-facts');
      const fields = [...facts.children].map(item => item.getBoundingClientRect());
      return fields.length > 0 && fields.every((r,i) => !i || r.top >= fields[i-1].bottom - 1)
        && facts.scrollWidth <= facts.clientWidth + 1;
    }""")
    source.locator("summary").click()
    assert details.evaluate("""el => {
      const quota = el.parentElement.querySelector('.quota-summary').getBoundingClientRect();
      const health = el.parentElement.querySelector('.pool-health').getBoundingClientRect();
      const accounts = el.getBoundingClientRect();
      return innerWidth >= 1200
        ? health.left >= quota.right && accounts.top >= health.bottom - 1 &&
          accounts.width > quota.width
        : accounts.top >= quota.bottom - 1 && health.top >= accounts.bottom - 1;
    }""")
    details.locator("summary").click()
    expect(rows).to_have_count(12)
    assert rows.evaluate_all("""rows => rows.every(row =>
      row.scrollWidth <= row.clientWidth + 1 && row.querySelector('.quota-account-main strong')
    )""")
    expect(details.locator(".quota-account-credit")).to_have_count(0)
    query = details.locator("input[type=search]")
    picker = details.locator("[data-quota-state]")
    query.fill("pLuS")
    expect(rows).to_have_count(8)
    picker.select_option("limited")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("Demo 08")
    expect(details.locator("output")).to_have_text("1 / 12")
    query.fill("Demo 10")
    expect(rows).to_have_count(0)
    expect(details.locator(".quota-account-list")).to_contain_text("没有匹配的账号")
    query.fill("demo")
    fits(page)
    check_controls(page)
    page.evaluate("""async () => {
      const q = document.activeElement;
      q.setSelectionRange(1, 2);
      const current = poolById(workspacePool);
      current.name += ' changed';
      await load(true);
      if (document.activeElement !== q || q.selectionStart!==1 || q.selectionEnd!==2)
        throw Error('lost account search focus');
      const samples = poolById(workspacePool).quotaSummary.accounts;
      samples[0].capacityStatus='stale';
      samples[1].capacityStatus='unknown';
      samples[1].primary=null;
      samples[1].secondary=null;
      samples[1].cached=false;
      workspaceUpdate();
    }""")
    expect(rows).to_have_count(1)
    picker.select_option("stale")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("Demo 01")
    picker.select_option("unknown")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("额度未知")
    page.evaluate("""() => workspaceNavigate('pools',lastPayload.cliproxyStacks[1].id,false)""")
    expect(page.locator(".quota-account-row")).to_have_count(0)
    expect(query).to_have_value("")
    expect(picker).to_have_value("")
    page.evaluate("""() => workspaceNavigate('pools',lastPayload.cliproxyStacks[0].id,false)""")
    expect(query).to_have_value("demo")
    expect(picker).to_have_value("unknown")
    expect(rows).to_have_count(1)
    page.evaluate("workspaceNavigate('guide', null, false)")
    expect(page.locator(".quota-account-row")).to_have_count(0)
    page.evaluate("workspaceNavigate('pools', null, false)")
    expect(query).to_have_value("demo")
    expect(picker).to_have_value("unknown")
    expect(rows).to_have_count(1)
    details.locator("summary").click()
    expect(rows).to_have_count(0)


def inspect_large_directory(page):
    """Paging must not restrict search or redirect a focused control to another member."""
    # Insert into a settled, visible directory regardless of the pools' response order.
    slug = page.wait_for_function("""() => {
        const scope = memberScope();
        if (!scope || directoryScope !== scope.context) return false;
        const slug = selectedMemberPool() || scope.pools[0].publicSlug;
        const stack = scope.pools.find(item => item.publicSlug === slug);
        const dir = memberKeyDirectory.get(slug);
        if (!stack || directoryReads.has(slug) || !dir?.keys.length || dir.stale || dir.error ||
            dir.pool !== String(stack.id)) return false;
        for(let n=1;n<=180;n++){
          const id='member-'+n.toString(16).padStart(32,'0');
          dir.members.push({memberId:id,alias:'test'+String(n).padStart(3,'0'),fullname:'Example',version:1});
          dir.keys.push({...dir.keys[0],memberId:id,id:n.toString(16).padStart(18,'0'),maskedKey:'demo…'+n});
        }
        renderMembers(false);
        return slug;
    }""").json_value()
    expect(page.locator(".member-person")).to_have_count(40)
    assert page.locator("[data-member-key]").count() < 20
    picker = page.locator("#memberRange")
    expect(picker).to_be_visible()
    check_member_toolbar(page, 0)
    assert picker.locator("option").count() >= 5
    page.locator('#peerMembers [data-page-step="1"]').click()
    expect(picker).to_be_focused()
    expect(page.locator(".member-person")).to_have_count(40)
    picker.select_option(index=4)
    row = page.locator(".member-person").filter(has_text="TEST180").first
    row.locator("summary").click()
    expect(row.locator("[data-member-key]")).to_have_count(1)
    page.evaluate(
        """slug => {
      const dir = memberKeyDirectory.get(slug);
      dir.members[dir.members.length - 2].fullname = 'Updated';
      renderMembers(false);
    }""",
        slug,
    )
    expect(row.locator("summary")).to_be_focused()
    expect(row.locator("[data-member-key]")).to_be_visible()
    page.locator("#peerSearch").fill("１８０  example")
    expect(page.locator(".member-person")).to_have_count(1)
    expect(picker).to_be_hidden()
    expect(row.locator("[data-member-key]")).to_be_visible()
    page.locator("#peerSearch").fill("test180")
    expect(page.locator(".member-person")).to_have_count(1)
    fits(page)


def inspect_status_order(page):
    """A delayed status must not reopen a completed operation."""
    page.evaluate("""async () => {
      await loadPromise;
      await operationsPromise;
      await directoryPromise;
      const realFetch = fetchWithTimeout;
      const stamp = Math.max(0,operationsPayload?.updatedAt || 0)+1;
      const snapshot = status => ({ok:true,updatedAt:stamp,events:[],jobs:[
        {id:'example',pool:lastPayload.cliproxyStacks[0].id,kind:'diagnostic',status}
      ]});
      let release;
      try {
        fetchWithTimeout = async (url,...args) => {
          if (url.endsWith('/operations')) return {ok:true,data:snapshot('succeeded')};
          if (!url.includes('/status?')) return realFetch(url,...args);
          const data = {...lastPayload,operations:snapshot('running')};
          await new Promise(resolve => {release = resolve;});
          return {ok:true,data};
        };
        const early = load(true);
        await loadOperations();
        release();
        await early;
        if (operationsPayload.jobs[0]?.status !== 'succeeded' ||
            !els.syncStatus.hidden) throw Error('late status applied');
        renderOperations(snapshot('queued'),++operationsRead);
        if (operationsPayload.jobs[0]?.status !== 'succeeded') throw Error('reopened job');
        fetchWithTimeout = async () => ({ok:false,status:503});
        await load(true);
        if (els.syncStatus.hidden || !els.syncStatus.classList.contains('bad') ||
            !document.getElementById('peerStatus').hidden || refreshSource() !== 'status')
          throw Error('members hid status failure');
      } finally {
        fetchWithTimeout = realFetch;
      }
      els.refreshBtn.click();
      await loadPromise;
      if (!els.syncStatus.hidden || refreshSource() !== 'members' ||
          document.getElementById('peerStatus').hidden) throw Error('status retry failed');
    }""")


def inspect_directory_order(page):
    """Delay one pool, then let a newer status overtake one or both directory reads."""
    page.evaluate("""async () => {
      await directoryPromise;
      const realFetch = fetchWithTimeout;
      const check = (value, label) => { if (!value) throw Error(label); };
      const [a,b] = lastPayload.cliproxyStacks;
      lastPayload.cliproxyStacks = [a,b];
      const choose = slug => { workspaceSelectPool(slug); refreshPoolLinks(); };
      const create = document.getElementById('createCpaKey');
      const memberId = 'member-'+'a'.repeat(32);
      const profile = version => ({memberId, alias:'Reader'+version, fullname:'Example',
        version, canEditMember:true});
      const key = version => ({...profile(version), memberVersion:version, id:'c'.repeat(18)});
      // The same member has a different active key in each pool.
      const siblingKey = () => ({...key(1), id:'d'.repeat(18)});
      const requests = [];
      let unblock, slow, version=1, held=false, removed=false;
      const views = [];
      fetchWithTimeout = async url => {
        const params = new URL(url, location.href).searchParams;
        const pool = params.get('pool');
        requests.push(pool);
        const value = pool === a.id ? version : 1;
        views.push(params.get('view'));
        if (params.get('view') === 'members') return {ok:true,data:{ok:true,pool,members:[profile(version)]}};
        // Old managed servers returned a site-wide profile list for every pool.
        const data = {ok:true, pool, members:removed ? [] : [profile(value)],
          keys:removed ? [] : [pool===a.id ? key(value) : siblingKey()],
          memberRevision:'v'+value, writePending:pool===a.id && held, configVersion:'d'.repeat(64),
          templateVersion:'a'.repeat(64)};
        if (slow === pool) {
          slow = null;
          await new Promise(resolve => {unblock=resolve;});
        }
        return {ok:true,data};
      };
      try {
        deckOptions = {managed:true, features:{keys:true,members:true}};
        clearKeyDirectory();
        Object.assign(a, {keyDirectory:[key(1)],apiKeysAvailable:true,apiKeyCount:1});
        Object.assign(b, {keyDirectory:[siblingKey()],apiKeysAvailable:true,apiKeyCount:1});
        slow=b.id;
        choose(b.publicSlug);
        const initial=loadKeyDirectory();
        check(requests.join()===b.id, 'member view reached a second pool');
        version=2;
        a.keyDirectory=[key(2)];
        choose(a.publicSlug);
        const ready = loadKeyDirectory();
        await Promise.race([ready,new Promise((_,reject)=>setTimeout(()=>reject(Error('waited for sibling')),1500))]);
        renderMembers(false);
        check(!create.disabled && !els.refreshBtn.disabled, 'old pool blocked selected pool');
        check(requests.join()===[b.id,a.id].join(), 'duplicate request while switching');
        const one = refreshSelectedDirectory();
        check(els.refreshBtn.disabled, 'current read needs a guard');
        await one;
        renderMembers(false);
        check(!els.refreshBtn.disabled && requests.pop()===a.id, 'selected pool refresh did not finish');
        unblock();
        await initial;
        check(!memberKeyDirectory.has(b.publicSlug) && memberInventory().size===1,
          'a late response from the old pool was admitted');
        check(memberInventory().get(memberGroupId(a.publicSlug,memberId)).alias==='Reader2', 'older profile won');
        lastPayload.cliproxyStacks.reverse();
        check(memberInventory().get(memberGroupId(a.publicSlug,memberId)).alias==='Reader2', 'profile follows pool order');
        a.apiKeysAvailable=false;
        statusRevision++;
        await loadKeyDirectory(false,true);
        renderMembers(false);
        check(create.disabled && !memberInventory().get(memberGroupId(a.publicSlug,memberId)).canEditMember,
          'offline directory still writable');
        a.apiKeysAvailable=true;
        a.keyDirectory=[key(++version)];
        statusRevision++;
        await loadKeyDirectory(false,true);
        check(requests.join() === [b.id,a.id,a.id].join(), 'unrelated read');
        b.unavailable=true;
        statusRevision++;
        await loadKeyDirectory(false,true);
        check(memberInventory().get(memberGroupId(a.publicSlug,memberId)).editPool===a.publicSlug, 'stale sibling blocks edit');
        b.unavailable=false;
        check(views.every(view => view === 'directory'), 'inventory needs only local members');
        a.writePending=b.writePending=false;
        await loadKeyDirectory(true);
        requests.length=0;
        check(!memberInventory(b.publicSlug).size, 'pool filter built unrelated profiles');
        const cached = memberKeyDirectory.get(a.publicSlug);
        const policy = {amount:'12.34',period:'weekly',concurrency:3};
        const reply = {ok:true,pool:a.id,templateVersion:cached.templateVersion,template:policy};
        check(validTemplateReply(a.id,reply), 'valid template reply rejected');
        for (const bad of [{pool:b.id},{templateVersion:[cached.templateVersion]},
                           {success:false},{error:'failed'},{ok:1}]) {
          check(!validTemplateReply(a.id,{...reply,...bad}), 'ambiguous template receipt accepted');
        }
        rememberIssueTemplate(a.id,cached.templateVersion,'b'.repeat(64));
        check(cached.templateVersion==='b'.repeat(64) &&
          !memberKeyDirectory.has(b.publicSlug) && !requests.length,
          'template save should advance only its own directory');
        for (const token of ['c'.repeat(64),undefined]) {
          a.retainedRevision=token;
          statusRevision++;
          await loadKeyDirectory(false,true);
          statusRevision++;
          await loadKeyDirectory(false,true);
          check(requests.join()===a.id, 'idle membership change should refresh one pool once');
          requests.length=0;
        }
        a.writePending=held=true;
        statusRevision++;
        await loadKeyDirectory(false,true);
        check(create.disabled && availableKeyPools().length===0 && limitDirectoryIssue(a.id), 'managed write hold leaked across pools');
        for (let tick=0;tick<3;tick++) {
          statusRevision++;
          await loadKeyDirectory(false,true);
        }
        check(requests.join()===a.id,'managed hold caused polling');
        a.writePending=held=false;
        statusRevision++;
        await loadKeyDirectory(false,true);
        check(!create.disabled && requests.join()===[a.id,a.id].join(),'managed hold did not clear');
        removed=true;
        Object.assign(a,{keyDirectory:[],apiKeyCount:0});
        statusRevision++;
        await loadKeyDirectory(true,false,a.id);
        check(!memberInventory().has(memberGroupId(a.publicSlug,memberId)), 'another pool revived a removed member');
        removed=false;
        Object.assign(a,{keyDirectory:[key(version)],apiKeyCount:1});

        deckOptions={standalone:true};
        // Count directory reads only. Limit requests have their own recovery checks.
        deckPool(a.id).billing=deckPool(b.id).billing=false;
        deckPool(a.id).writable=true;
        Object.assign(a,{memberRevision:'v'+version,writePending:false});
        Object.assign(b,{memberRevision:'v1',writePending:false});
        const list=document.getElementById('peerMembers');
        const search=document.getElementById('peerSearch');
        const row = () => list.querySelector('details.member-person > summary');
        const current = (stack, expected) => {
          const rows=list.querySelectorAll('[data-member-row]');
          const keys=list.querySelectorAll('[data-member-key]');
          return rows.length===1 && rows[0].dataset.memberRow===memberGroupId(stack.publicSlug,memberId) &&
            keys.length===1 && keys[0].dataset.memberKeyScope===stack.publicSlug &&
            keys[0].dataset.memberKey===expected.id && row()?.innerText.includes(expected.alias.toUpperCase());
        };
        choose(b.publicSlug);
        await loadKeyDirectory();
        check(memberInventory().size===1 && current(b,siblingKey()) &&
          !memberKeyDirectory.has(a.publicSlug),'same ID was joined across pools');
        search.value='Ｒｅａｄｅｒ１';
        renderMembers(false);
        check(row() && !memberInventory(a.publicSlug).size, 'filter exposed another pool');
        choose(a.publicSlug);
        await loadKeyDirectory();
        check(!search.value && current(a,key(version)) &&
          !list.innerText.includes('READER1'), 'search or selection persisted across pools');
        row().click();
        await new Promise(resolve=>setTimeout(resolve,30));
        const actions = [...list.querySelectorAll('[data-member-pool]')];
        check(actions.length && actions.every(btn=>btn.dataset.memberPool===String(a.id)),
          'crossed action scope');
        row().click();
        await new Promise(resolve=>setTimeout(resolve,30));
        const other={...profile(1),memberId:'member-'+'b'.repeat(26)+'a'.repeat(6)};
        const select=document.createElement('select');
        select.innerHTML=memberChoiceOptions([profile(1),other]);
        check(select.options[2].text!==select.options[3].text, 'member choice suffix collision');
        for (const bad of [profile(2), {...profile(2),alias:null}, {...profile(2),memberId:[memberId]}]) {
          let blocked=false;
          try { currentMembers([profile(1),bad]); } catch { blocked=true; }
          check(blocked,'ambiguous member choice');
        }
        const keys=currentMemberKeys([key(1),{...key(1),id:'e'.repeat(12)+'c'.repeat(6)}]);
        check(keys[0].maskedKey!==keys[1].maskedKey, 'identical key hints');
        requests.length=0;
        slow=a.id;
        const before=loadKeyDirectory(true,false,a.id);
        a.writePending=held=true;
        statusRevision++;
        refreshMemberUsage();
        unblock();
        await before;
        await directoryPromise;
        check(requests.join()===[a.id,a.id].join(), 'missed or repeated reconciliation');
        check(create.disabled && memberKeyDirectory.get(a.publicSlug).writePending, 'lost pending');
        a.writePending=held=false;
        statusRevision++;
        await loadKeyDirectory(false,true);
        check(!create.disabled, 'write hold not cleared');
        requests.length=0;
        openModal('Example', '', '<input value="local draft">');
        a.writePending=held=true;
        statusRevision++;
        refreshMemberUsage();
        check(!requests.length && els.modalBody.querySelector('input').value==='local draft', 'changed draft');
        closeModal();
        await directoryPromise;
        check(create.disabled && memberKeyDirectory.get(a.publicSlug).writePending, 'missed update during edit');
        check(requests.join()===a.id, 'unrelated read after closing editor');
        requests.length=0;
        openModal('Example', '', '');
        closeModal();
        await directoryPromise;
        check(!requests.length, 'extra read on unchanged close');
      } finally {
        fetchWithTimeout=realFetch;
      }
    }""")


def check_price_summary(health, page, *, english):
    summary = health.locator(".billing-refresh")
    expect(summary).to_contain_text("Verified" if english else "已校验")
    expect(health.locator(".billing-refresh.warn, .billing-refresh.bad")).to_have_count(0)
    expect(health.locator(":scope > details > summary")).to_contain_text(
        "View details" if english else "查看运行明细"
    )
    expect(health.locator(":scope > details > summary")).to_contain_text(
        "1 incident in 24h" if english else "近 24 小时 1 起异常"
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
          && !!signal({stale:true,refreshedAt:1})
          && !signal({attempt:'waiting',ok:false,pending:[],catalogOk:null})
          && !signal({attempt:'skipped',refreshedAt:999})
          && !!signal({attempt:'unchecked',refreshedAt:999})
          && !!signal({protected:false}) && !!signal({catalogOk:false})
          && !!signal({currencyError:true}) && !!signal({ok:false,pending:[]});
    }""")


def check_service_history(health, page, *, english):
    history = health.locator(".service-history")
    expect(history).to_contain_text("503 × 6")
    expect(history).to_contain_text("429 × 1")
    expect(history).to_contain_text("90 s" if english else "90 秒")
    expect(history).to_contain_text("consecutive 2xx" if english else "连续收到 3 次 2xx")
    assert page.evaluate("""() => {
        const item = {status:'waiting',failures:6,requests:8,codes:{'502':6,'other':2},
          start:100,end:120,waitAt:105,retrySeconds:100};
        const render = (updates) => serviceEvidence({cases:[item],available:true,through:300,...updates}).note;
        const pending = (coverage, updates={}) => serviceEvidence({coverage,available:false,...updates});
        const backfill = pending('backfill', {processedAt:240});
        const chasing = pending('catchup', {through:300,lagMinutes:4,lastSample:180});
        const repeated = {...item,repeated:true,status:'recovered',streakAt:213,recoveredAt:423,historical:true};
        const history = render({cases:[repeated,item]});
        const due = {...item,repeated:true,streakAt:230,verifyFrom:420};
        const refresh = {lastTrigger:'quota-header',lastFinishedAt:1200,lastSuccessAt:1200,startedAt:1810};
        return quotaCheckLabel(refresh).includes(deckT("额度响应头触发"))
          && quotaCheckLabel(refresh).includes(fmtShortTs(1200))
          && quotaCheckLabel({...refresh,refreshing:true}).includes(fmtShortTs(1810))
          && !quotaCheckLabel({...refresh,lastTrigger:'private'}).includes('private')
          && quotaCheckLabel({...refresh,lastError:'issue'}).includes(deckT("未完成"))
          && render({cases:[due]}).includes(deckT("最早可在 {0} 确认恢复，届时仍需成功请求。",fmtIncident(420)))
          && render({cases:[due],through:420}).includes(deckT("已到核验时间，仍需后续成功请求确认恢复。"))
          && !pending('failed',{cases:[due]}).note.includes(fmtIncident(420))
          && render({}).includes(deckT("等待期已过，恢复仍待验证。"))
          && render({limited:true}).includes(deckT("仅保留最近 24 起"))
          && render({cases:[{...item, status:'active', repeated:true, streakAt:230}]}).includes(deckT("反复异常"))
          && backfill.note.includes(deckT("已处理到约 {0}",fmtShortTs(240)))
          && chasing.summary === deckT("正在追赶最新记录")
          && chasing.note.includes(deckT("落后约 {0} 分钟",fmtNumber(4)))
          && chasing.note.includes(deckT("已核对至 {0}",fmtShortTs(300)))
          && !chasing.note.includes(deckT("暂无可核实的近期样本"))
          && pending('stale').summary === deckT("记录未更新")
          && pending('failed').summary === deckT("记录读取失败")
          && pending('empty').summary === deckT("未见模型请求样本")
          && pending('pending').summary === deckT("等待读取记录")
          && history.includes(deckT("{0} 已连续收到 3 次 2xx",fmtIncident(213)))
          && history.includes(deckT("{0} 满足稳定条件",fmtIncident(423)))
          && history.includes(deckT("历史补录，未补发告警"))
          && history.includes(deckT("更早的 {0} 起异常",fmtNumber(1)))
          && !pending('failed',{cases:[repeated]}).note.includes(fmtIncident(423))
          && render({shortened:true}).includes(deckT("优先读取近期记录，较早时段有缺口"))
          && !render({}).includes('other')
          && !render({available:false}).includes(deckT("已恢复"))
          && render({catchingUp:true,available:false}).includes(deckT("正在补齐记录"))
          && render({partial:true}).includes(deckT("记录覆盖不完整"));
    }""")
    # One upstream retry can overlap a request incident. Keep both samples
    # separate, including at the exact incident boundaries.
    assert page.evaluate("""() => {
        const history = {available:true,coverage:'current',cases:[
          {status:'active',start:101,end:123,failures:3,requests:5,codes:{'503':3,'200':2}}
        ]};
        const text = (at, extra={}, events=history) => {
          const node = document.createElement('div');
          node.innerHTML = renderHealth({id:'sample',serviceHistory:events,recentHealth:{
            available:true,windowMinutes:15,errorEvents:1,lastError:{at},...extra
          }});
          return node.textContent;
        };
        const overlap = deckT("与 {0} 的请求异常同期。上游记录可能含重试，两处数量不能相加，时间重合也不能确定原因。",fmtIncident(101,123));
        const stamp = deckT("最近一条上游记录 {0}",fmtIncident(104));
        const partial = deckT("样本内最近一条时间已核实的上游记录 {0}",fmtIncident(104));
        return [101,104,123].every(at=>text(at).includes(overlap))
          && [100,124,null,'104'].every(at=>!text(at).includes(overlap))
          && text(104).includes(stamp)
          && text(104).includes(deckT("5xx {0} / {1} 次请求",3,5))
          && !text(104,{}, {...history,available:false}).includes(overlap)
          && !text(104,{}, {...history,coverage:'stale'}).includes(overlap)
          && !text(104,{available:false}).includes(stamp)
          && !text(104,{errorEvents:0,truncated:true}).includes(deckT("近期未记录上游错误"))
          && text(104,{timeUnverified:true}).includes(partial)
          && text(104,{truncated:true}).includes(partial)
          && !text(null,{truncated:true}).includes(partial)
          && text(104,{timeUnverified:true}).includes("≥ 1")
          && text(104,{timeUnverified:true}).includes(deckT("· 部分时间待核实"))
          && !text(104,{errorEvents:0,timeUnverified:true}).includes(deckT("近期未记录上游错误"))
          && text(104,{truncated:true}).includes("≥ 1");
    }""")
    criteria = history.locator("details[data-detail-id^=criteria-]")
    expect(criteria.locator("p")).not_to_be_visible()
    criteria.locator("summary").focus()
    page.keyboard.press("Enter")
    expect(criteria.locator("p")).to_be_visible()
    fits(page)
    page.keyboard.press("Space")
    expect(criteria.locator("p")).not_to_be_visible()


def check_stream_timing(page, hours, *, english):
    control = page.locator("[data-latency]:visible").first
    with page.expect_request("**/latency?*") as log:
        control.click()
    query = parse_qs(urlsplit(log.value.url).query)
    assert query == dict(pool=[page.evaluate("workspacePool")], hours=[str(hours)])
    panel = page.locator("[data-stream-timing]")
    expect(panel).to_contain_text("P95")
    expect(panel).to_contain_text("First token" if english else "首字")
    assert panel.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    expect(panel.locator("tbody tr")).to_have_count(2)
    if english:
        english_ui(page)
    fits(page)
    page.keyboard.press("Escape")
    expect(panel).to_have_count(0)
    expect(control).to_be_focused()


def check_usage_recovery(picker):
    """Partial or changing reports must never substitute all-model totals for a selection."""
    picker.evaluate("""el => {
      el.blur();
      const scope = el.closest('[data-usage-scope]');
      const stack = scope ? lastPayload.cliproxyStacks.find(s => String(s.id) === scope.dataset.usageScope)
                          : lastPayload.stacks[0];
      const original = scope ? stack.keyUsage : stack.usageSummary;
      const models = scope ? original.modelUsage : stack.modelUsage;
      const saved = el.value;
      const label = el.selectedOptions[0].textContent;
      const totals = () => scope ? scope.querySelector('[data-window="usage72h"]:not([hidden]) .usage-amount')
                                 : document.querySelector('[data-window="usage72h"] [data-total-requests]');
      const note = scope ? scope.querySelector('.usage-model-note') : document.querySelector('#modelNotice');
      const refresh = (summary, entries) => {
        if (scope) {
          stack.keyUsage = {...summary, modelUsage:entries};
          if (document.activeElement === el) {
            const temp = document.createElement('template');
            temp.innerHTML = renderKeyUsage(stack);
            patchUsageScope(scope, temp.content.firstElementChild, true);
          } else replaceUsageScope(scope, stack, true);
        } else {
          stack.usageSummary = summary;
          stack.modelUsage = entries;
          renderStatus();
        }
      };
      if (!saved || !totals()) throw Error('missing model or 72h totals');
      const expected = totals().textContent;
      const others = models.filter(item => JSON.stringify(item.model) !== saved);
      const timing = scope?.querySelector('[data-latency]');
      for (const focused of [true, false]) {
        if (focused) el.focus();
        else el.blur();
        for (const entries of [others, []]) {
          refresh(original, entries);
          if (el.value !== saved || el.disabled || note.hidden || totals() || timing?.disabled === false ||
              (focused && document.activeElement !== el)) throw Error('missing model broadened selection');
          refresh(original, models);
          if (el.value !== saved || totals()?.textContent !== expected || !note.hidden || timing?.disabled ||
              [...el.options].filter(entry => entry.value === saved).length !== 1)
            throw Error('changed model after recovery');
        }
      }
      const partial = {...original, modelsAvailable:false};
      for (const [summary, entries] of [[partial,models], [{available:false},[]], [partial,[]]]) {
        refresh(summary, entries);
        if (el.value !== saved || el.selectedOptions[0].textContent !== label || totals() ||
            (summary === partial && (el.disabled || note.hidden))) throw Error('wrong model on partial refresh');
      }
      refresh(original, models);
      if (el.value !== saved || !totals() || !note.hidden) throw Error('model not restored');
      const key = scope ? 'items72h' : 'keyUsage72h';
      const active = models.find(item => JSON.stringify(item.model)===saved);
      const expanded = {...active, [key]:Array.from({length:85}, (_,i) => ({
        memberId:'member-'+i, active:true, label:(i < 45 ? 'Team ' : 'Demo ') + i, usage72h:{...active.usage72h,requests:1}
      }))};
      const big = [expanded,...others];
      const control = name => (scope || document).querySelector(
        (scope ? '[data-window="usage72h"] ' : '#usageContent ') + '[data-rank-'+name+']');
      refresh(original,big);
      const input = control('search');
      input.value = 'team';
      input.dispatchEvent(new Event('input'));
      control('range').selectedIndex = 1;
      control('range').dispatchEvent(new Event('change'));
      for (const unavailable of [others, []]) {
        refresh(original,unavailable);
        refresh(partial,[]);
        if (totals() || control('search') || control('rows')) throw Error('old model rows retained');
        refresh(original,big);
        if (control('search')?.value!=='team' || control('range').selectedIndex!==1 ||
            control('rows').children.length!==5) throw Error('lost search on model recovery');
      }
      refresh(partial,[]);
      refresh(original,[{...expanded,[key]:expanded[key].slice(0,12)},...others]);
      if (control('search')?.value!=='team' || control('rows').children.length!==12)
        throw Error('ranking page did not clamp');
      refresh(partial, []);
      const message = note.textContent;
      el.value = '';
      el.dispatchEvent(new Event('change', {bubbles:true}));
      if (!totals() || note.textContent === message) throw Error('cannot return to all models');
      refresh(original, models);
      if (el.value !== '' || !totals() || !note.hidden || control('search')?.value)
        throw Error('explicit choice lost');
    }""")


def check_long_rankings(picker):
    """Use local labels only, page after sorting, and keep full-window shares."""
    picker.evaluate("""(el) => {
      const admin = !!el.closest('[data-usage-scope]');
      const stack = admin ? poolById(workspacePool) : lastPayload.stacks[0];
      const data = admin ? stack.keyUsage : stack;
      const summary = admin ? data : data.usageSummary;
      const field = admin ? 'items72h' : 'keyUsage72h';
      const original = data[field], totals = summary.usage72h;
      const dayField = admin ? 'items24h' : 'keyUsage24h';
      const dayItems = data[dayField], dayTotals = summary.usage24h;
      const root = () => document.querySelector(admin ?
        '[data-usage-scope] [data-window="usage72h"]:not([hidden])' : '#usageContent');
      const get = selector => root().querySelector(selector);
      const rows = () => [...root().querySelectorAll('[data-usage-user]')];
      const paint = () => {
        if (admin) { renderStacks(lastPayload.cliproxyStacks); applyUsagePeriods(); workspaceRender(lastPayload); }
        else renderStatus();
      };
      const put = (input, value) => {
        input.value = value;
        input.dispatchEvent(new Event('input', {bubbles:true}));
      };
      const check = (ok, message) => { if (!ok) throw Error('rankings ' + message); };
      const money = amountUsd => ({amountUsd,available:true,complete:true,basis:'billing-recorded-cost',currency:'USD'});
      const row = i => ({label:'Example '+String(i+1).padStart(3,'0'), keyId:'not-a-label-'+i,
        memberId:'member-'+i, active:true,
        usage72h:{requests:100-i,successRate:100,money:money(81-i)}});
      const active = () => get('[data-rank-search]');
      const markup = () => get('[data-total-usd]').dataset.amountUsd;
      try {
        data[field] = Array.from({length:40}, (_,i) => row(i));
        summary.usage72h = {...totals,requests:4860,money:money(3321)};
        paint();
        check(!active() && rows().length===40,'small window');
        data[field] = Array.from({length:81}, (_,i) => row(80-i));
        paint();
        const before = markup();
        const ordered = rows().map(node=>node.dataset.usageUser);
        check(ordered.length===40 && ordered[0]==='Example 001','first page');
        get('[data-rank-step="1"]').click();
        get('[data-rank-step="-1"]').click();
        check(rows()[0].dataset.usageUser === 'Example 001', 'previous page');
        get('[data-rank-step="1"]').click();
        ordered.push(...rows().map(node=>node.dataset.usageUser));
        const range = get('[data-rank-range]');
        range.selectedIndex = 2;
        range.dispatchEvent(new Event('change',{bubbles:true}));
        ordered.push(...rows().map(node=>node.dataset.usageUser));
        check(ordered.length===81 && ordered.every((name,i)=>name===row(i).label),'order');
        const share = get('[data-usage-bar]').getAttribute('data-share-pct');
        range.focus();
        data[dayField] = [{memberId:'member-80', active:true, label:'Example 081', usage24h:{requests:2, money:money(1)}}];
        summary.usage24h = {...dayTotals, requests:2, money:money(1)};
        summary.usage72h.requests++;
        paint();
        check(document.activeElement===get('[data-rank-range]') &&
          get('[data-rank-range]').selectedIndex===2, 'focus on range after refresh');
        active().focus();
        put(active(), '０８１ example');
        check(rows().length===1 && rows()[0].dataset.usageUser==='Example 081' &&
          get('[data-usage-bar]').getAttribute('data-share-pct')===share && markup()===before,'share');
        const period = id => [...document.querySelectorAll('[data-usage-period]')].find(button =>
          button.offsetWidth && button.dataset.usagePeriod===id).click();
        period('usage24h');
        const day = document.querySelector(admin ? '[data-usage-scope] [data-window="usage24h"]:not([hidden])' : '#usageContent');
        check(day.querySelector('[data-rank-search]')?.value==='０８１ example' &&
          day.querySelector('[data-usage-user]')?.dataset.usageUser==='Example 081', 'compare same label');
        period('usage72h');
        check(active()?.value==='０８１ example' && rows().length===1, 'return to previous window');
        active().focus();
        data[field][0].usage72h.requests = 8345;
        summary.usage72h.requests += 8326;
        paint();
        check(document.activeElement===active() && active().value==='０８１ example' && rows().length===1 &&
          rows()[0].textContent.includes(fmtNumber(8345)),'fresh figures while typing');
        put(active(), 'not-a-label-0');
        check(!rows().length && get('[data-rank-table]').hidden,'private identifiers');
        put(active(), '');
        data[field][0].usage72h.money = {...money(null), available:false, complete:false};
        paint();
        get('[data-rank-step="1"]').click();
        get('[data-rank-step="1"]').click();
        const bar = () => get('[data-usage-bar]');
        check(rows()[0].dataset.usageUser==='Example 081' && bar().dataset.state==='unknown' &&
          !get('[data-usage-fill]') && bar().getAttribute('aria-label'), 'unknown amount on last page');
        put(active(), '081');
        for (const item of data[field]) item.usage72h.money = money(0);
        summary.usage72h.money = money(0);
        paint();
        check(bar().dataset.state==='zero' && !get('[data-usage-fill]') &&
          bar().getAttribute('aria-label'), 'zero total');
        data[field][0].usage72h.money = money(1);
        summary.usage72h.money = {...money(2), complete:false};
        paint();
        check(bar().dataset.state==='partial' && bar().dataset.sharePct==='50', 'partial total');
        summary.usage72h.money = money(3321);
        data[field] = data[field].slice(0,40);
        paint();
        check(active()?.value==='081' && rows().length===1,'live window shrinking');
        put(active(), '');
        check(rows().length===40 && markup()===before,'clearing');
      } finally {
        if (original===undefined) delete data[field];
        else data[field] = original;
        summary.usage72h = totals;
        if (dayItems===undefined) delete data[dayField];
        else data[dayField] = dayItems;
        summary.usage24h = dayTotals;
        active()?.blur();
        paint();
      }
    }""")


def check_member_toolbar(page, count):
    controls = page.locator(".member-actions button:visible")
    expect(controls).to_have_count(count)
    toolbar = page.locator(".member-toolbar")
    expect(toolbar).to_be_visible()
    assert toolbar.evaluate("""el => {
      const visible = selector => [...el.querySelectorAll(selector)].filter(x => x.offsetWidth);
      const buttons = visible('.member-actions button');
      const fields = visible('.member-filters input, .member-filters select');
      const aligned = (a,b) => Math.abs(a-b) <= 1;
      return el.scrollWidth <= el.clientWidth + 1 && fields.length > 0 &&
        fields.every(f => aligned(f.offsetHeight, fields[0].offsetHeight)) &&
        buttons.every(b => {
          const icon = b.querySelector('.control-icon');
          const label = b.querySelector('.control-label');
          const center = node => node.getBoundingClientRect().top + node.offsetHeight / 2;
          return b.scrollWidth <= b.clientWidth + 1 && label &&
            label.scrollWidth <= label.clientWidth + 1 &&
            b.offsetHeight >= fields[0].offsetHeight &&
            aligned(b.offsetHeight, buttons[0].offsetHeight) &&
            aligned(b.offsetWidth, buttons[0].offsetWidth) &&
            aligned(b.offsetTop, buttons[0].offsetTop) &&
            (!icon || !icon.getClientRects().length ||
              aligned(icon.getBoundingClientRect().top + icon.getBoundingClientRect().height/2,
                      center(label)));
        });
    }""")


def check_reset_notice(page, *, english=False):
    """Only synthetic site announcements. No navigation to the external source."""
    notice = page.locator("#codexResetNotice")
    expect(notice).to_be_hidden()
    original_zone = page.evaluate("deckResetNotice.zone()")
    page.evaluate("""() => {
        deckResetNotice.update({by:1893456000, validFor:60}, performance.now());
    }""")
    try:
        expect(notice).to_be_visible()
        expect(notice).to_contain_text("Extra Codex reset" if english else "Codex 额外重置预告")
        expect(notice.locator("time")).to_contain_text("Expected by" if english else "预计")
        expect(notice.locator(":scope > *")).to_have_count(2)
        expect(notice.locator("a")).to_have_count(0)
        expect(notice.locator("time")).to_have_attribute("datetime", "2030-01-01T00:00:00.000Z")
        expect(notice).not_to_contain_text("TiboSay")
        fits(page)
        offsets = page.evaluate("""() => {
          const notice = document.querySelector('#codexResetNotice');
          const sample = (zone, month) => {
            deckResetNotice.setZone(zone);
            if (month !== undefined) {
              const by = Date.UTC(2030, month, 31, 12) / 1000;
              deckResetNotice.update({by, validFor:60}, performance.now());
            } else deckResetNotice.render();
            const time = notice.querySelector('time');
            return [time.dateTime, time.textContent];
          };
          return [sample('Asia/Shanghai',11), sample('America/New_York'),
                  sample('America/New_York',6)];
        }""")
        assert offsets[0][0] == offsets[1][0] == "2030-12-31T12:00:00.000Z"
        if not english:
            assert offsets[0][1] == "预计 12 月 31 日 20:00 GMT+8 前"
        for (_, label), hour, offset in zip(
            offsets, ["20:00", "07:00", "08:00"], ["GMT+8", "GMT-5", "GMT-4"], strict=True
        ):
            assert hour in label and offset in label.replace("−", "-"), label
        fits(page)
        page.evaluate("deckResetNotice.update({by:1893456000, validFor:1}, performance.now())")
        expect(notice).to_be_hidden(timeout=2500)
    finally:
        page.evaluate("deckResetNotice.clear()")
        page.evaluate("zone => deckResetNotice.setZone(zone)", original_zone)
    expect(notice).to_be_hidden()


def check_public_scope(page):
    """A temporary read failure and a withdrawn public view have different lifetimes."""
    page.evaluate("""async () => {
      await loadPromise;
      const snapshot = lastPayload;
      const stack = snapshot.stacks[0];
      const original = window.fetch;
      async function read(status, body) {
        window.fetch = async () => new Response(JSON.stringify(body), {status});
        await loadStatus();
      }
      try {
        const usage = requests => ({available:true,requests,money:{
          available:true, amountUsd:requests, complete:true, currency:'USD',basis:'billing-recorded-cost'
        }});
        const fixture = (requests, full=true) => ({...stack,
          usageSummary:{available:true,usage72h:usage(requests),usage24h:usage(1)},
          billingCoverage:{fullWindow72h:full,fullWindow24h:true},
          keyUsage:[{label:'Day only',usage24h:usage(1)}],
          keyUsage24h:[{label:'Day only',usage24h:usage(1)}],keyUsage72h:[]
        });
        const text = () => els.content.querySelector('.empty')?.textContent;
        const numbered = Array.from({length:44}, (_,i) => ({label:'#'+(i+1), usage72h:usage(1)}));
        const sample = {...fixture(44),keyUsage72h:numbered};
        renderUsage(sample);
        const rows = [...els.content.querySelectorAll('[data-usage-user]')];
        if (rows.length!==40 || rows[1].dataset.usageUser!=='#2' || !els.content.querySelector('.rank-note'))
          throw Error('ambiguous numbered list');
        const search = () => els.content.querySelector('[data-rank-search]');
        const choose = period => document.querySelector('[data-usage-period="usage'+period+'h"]').click();
        const find = query => {
          const input = search();
          input.value = query;
          input.dispatchEvent(new Event('input'));
        };
        lastPayload = {...snapshot,stacks:[sample]};
        try {
          for (const query of ['#44','44','＃４４','# 44','#4 4','１　２']) {
            find(query);
            choose(24);
            if (search() || els.content.querySelector('[data-usage-user]')?.dataset.usageUser!=='Day only')
              throw Error('carried a number search');
            choose(72);
          }
          sample.keyUsage24h = numbered.map((row,i) => ({label:'Team '+(i+1),usage24h:usage(1)}));
          sample.usageSummary.usage24h = usage(44);
          choose(24);
          find('12');
          choose(72);
          if (search().value) throw Error('carried a numeric name into an anonymous list');
          choose(24);
          find('Team 12');
          choose(72);
          if (search().value!=='Team 12') throw Error('lost name search');
          find('');
        } finally { lastPayload = snapshot; }
        for (const list of [undefined, null, []]) {
          renderUsage({...fixture(3),keyUsage72h:list});
          if (text() !== deckT('本时段有请求，暂不展示使用者明细。') ||
              els.content.querySelector('[data-usage-user],.rank-tools,.rank-note') ||
              els.content.textContent.includes('Day only')) throw Error('improper ranking fallback');
        }
        renderUsage(fixture(0,false));
        if (text()!==deckT('已有记录中没有请求，记录未覆盖完整时段。')) throw Error('missed partial history');
        renderUsage(fixture(0));
        if (text()!==deckT('{0}没有请求记录。',deckT('近 72 小时'))) throw Error('missed empty period');
        for (const history of [undefined, {}, {fullWindow72h:null}, {fullWindow72h:'true'}]) {
          renderUsage({...fixture(0),billingCoverage:history});
          if (text()!==deckT('当前可见记录中没有匹配的请求。')) throw Error('assumed full coverage');
        }
        renderUsage(fixture(false));
        if (els.content.querySelector('[data-total-requests]')) throw Error('invalid count shown as zero');
        renderStatus();
        const {weeklyQuota, ...redacted} = stack;
        const exact = {available:true, remainingPct:52, partial:false};
        await read(200,{...snapshot, stacks:[{...stack,poolStatus:'online',weeklyQuota:exact}]});
        if (els.statusRow.hidden || els.status.textContent !== deckT('服务在线') ||
            els.weekly.hidden || !els.weeklyContent.querySelector('[data-weekly-remaining]'))
          throw Error('missing status or weekly detail');
        for (const poolStatus of ['online','limited','empty','estimated','abnormal','unknown']) {
          await read(200,{...snapshot, stacks:[{...redacted,poolStatus}]});
          if (els.statusRow.hidden || els.status.textContent !== deckPoolStatus(poolStatus).label ||
              !els.weekly.hidden || els.weeklyContent.textContent) throw Error('redacted quota');
        }
        await read(200,{...snapshot, stacks:[{...stack,poolStatus:'online',weeklyQuota:exact}]});
        await read(503, {});
        if (els.status.textContent !== deckT('状态未知') || !els.weekly.hidden ||
            els.weeklyContent.textContent) throw Error('stale publication');
        if (els.updateStatus.dataset.state !== 'stale' || !lastPayload || !els.updatedAt.textContent ||
            !els.content.querySelector('[data-usage-user]')) throw Error('lost the last dated snapshot');
        for (const [code, body] of [[401,{}], [403,{}], [404,{}], [410,{}],
          [200,{...snapshot, public:false}], [200,{...snapshot, stacks:[stack,stack]}],
          [200,{...snapshot, stacks:[{...stack, publicSlug:'other'}]}],
          [200,{...snapshot, stacks:[{...stack, publicPath:'/other/'}]}]]) {
          await read(code,body);
          if (lastPayload || selectedModel || els.content.textContent || els.weeklyContent.textContent ||
              !els.statusRow.hidden || els.status.textContent ||
              !els.controls.hidden || !els.weekly.hidden || els.updatedAt.textContent ||
              els.model.options.length !== 1) throw Error('retained a withdrawn public view');
          await read(200,snapshot);
          if (!lastPayload || !els.content.querySelector('[data-usage-user]') ||
              els.controls.hidden || els.error.hidden === false) throw Error('public recovery');
        }
      } finally { window.fetch = original; }
    }""")


def inspect_deferred_rankings(page):
    """A pool switch reuses its own snapshot and frees the previous table."""
    page.evaluate("""() => {
      const [a, b] = lastPayload.cliproxyStacks;
      const original = a.keyUsage;
      const count = () => document.querySelectorAll('[data-usage-scope]').length;
      if (count()) throw Error('rankings rendered on the overview');
      const empty = {available:true,requests:0,successRate:null,totalTokens:0,
        money:{amountUsd:0,available:true,complete:true,basis:'billing-recorded-cost',currency:'USD'}};
      const modelIdle = {usage24h:empty, usage72h:empty};
      const entry = original.modelUsage[0];
      const extra = Array.from({length:32}, (_,i) => ({
        ...original.items[0], active:true, keyId:'idle'+i, label:'Sample idle '+i
      }));
      const missing = {...extra[0],keyId:'old',active:false,label:'Other history'};
      const used = extra.map((r,i)=>({...r, memberId:'sample'+i, label:'Member '+i,
        keyId:'memberkey'+i, usage24h:{...empty,requests:1},usage72h:{...empty,requests:1}}));
      const modelRows = [...entry.items,...used];
      a.keyUsage = {...original, modelIdle, items:[...original.items,...used,...extra,missing],
        modelUsage:[{...entry,byMember:true,totalItems:modelRows.length+extra.length,items:modelRows}]};
      const before = JSON.stringify(a.keyUsage);
      workspaceNavigate('usage',a.id,false);
      const panel = () => document.querySelector('[data-usage-scope]');
      const picker = () => panel().querySelector('[data-usage-model]');
      picker().selectedIndex = 1;
      picker().dispatchEvent(new Event('change',{bubbles:true}));
      panel().querySelector('[data-usage-period="usage72h"]').click();
      const list = () => panel().querySelector('[data-window="usage72h"] .usage-column-list');
      const choice = picker().value;
      if (!choice || count()!==1 || list().children.length!==modelRows.length ||
          panel().textContent.includes(missing.label) || panel().textContent.includes('Sample idle') ||
          !list().querySelector('[data-usage-user="Member 0"] .usage-requests').textContent.trim().startsWith('1 '))
        throw Error('incorrect per-member expansion');
      const member = list().querySelector('[data-usage-user="Member 0"]');
      const details = member.querySelector('.usage-keys');
      const summary = details.querySelector('summary');
      const values = member.querySelector('.usage-row-values');
      if (!summary.getAttribute('aria-label')?.includes('Member 0') ||
          !summary.querySelector('svg') ||
          details.open || values.children.length !== 3) throw Error('missing key disclosure');
      summary.click();
      const item = details.querySelector('li');
      if (!details.open || !item.offsetHeight || item.children.length !== 3 ||
          [member,values,item].some(node=>node.scrollWidth>node.clientWidth+1))
        throw Error('key breakdown does not fit');
      const control = summary.getBoundingClientRect(), figures = values.getBoundingClientRect();
      if (control.top < figures.bottom-1 && control.bottom > figures.top+1 &&
          control.left < figures.right-1 && control.right > figures.left+1)
        throw Error('key count overlaps usage values');
      summary.click();
      panel().querySelector('.usage-explainer').open = true;
      list().scrollTop = 83;
      const scroll = list().scrollTop;
      if (innerWidth >= 1024 && scroll !== 83) throw Error('desktop list did not scroll');
      workspaceNavigate('usage',b.id,false);
      if (count()!==1 || panel().dataset.usageScope!==String(b.id) || picker().value ||
          panel().textContent.includes('Sample idle')) throw Error('stale pool rows');
      workspaceNavigate('usage',a.id,false);
      if (picker().value!==choice || list().closest('[data-window]').hidden ||
          list().scrollTop!==scroll || !panel().querySelector('details').open ||
          JSON.stringify(a.keyUsage)!==before) throw Error('ranking state was lost '+JSON.stringify([
            innerWidth, picker().value===choice, list().closest('[data-window]').hidden, scroll,
            list().scrollTop,panel().querySelector('details').open,JSON.stringify(a.keyUsage)===before]));
      workspaceNavigate('pools',a.id,false);
      if (count()) throw Error('old ranking not released');
      a.keyUsage = original;
    }""")


def inspect_demo_roles(page, address, lang):
    """Only the local demo offers links between roles. Keep the same pool."""
    page.goto(f"{address}/admin/?lang={lang}#guide")
    guide = page.locator("#guideView")
    preview = guide.locator(".guide-preview > a")
    chooser = page.locator("#workspacePool")
    expect(chooser.locator("option")).to_have_count(3)
    open_workspace_menu(page)
    chooser.select_option("ocean")
    expect(preview.first).to_have_attribute("href", f"/pools/ocean/?lang={lang}#members")
    expect(preview.last).to_have_attribute("href", f"/ocean/?lang={lang}")
    expect(guide.locator("[data-copy]")).to_have_count(0)
    fits(page)
    if lang == "en":
        english_ui(page)
    preview.first.click()
    page.locator(".member-person:visible").first.wait_for()
    expect(chooser).to_be_disabled()
    expect(chooser.locator("option")).to_have_count(1)
    expect(chooser).to_have_value("ocean")
    expect(page.locator("#maintenance-link")).to_be_hidden()
    expect(page.locator("#opsAdministratorsLink")).to_be_hidden()
    page.evaluate("location.hash = 'guide'")
    expect(preview.first).to_have_attribute("href", f"/admin/?lang={lang}#pool-ocean")
    expect(preview.last).to_have_attribute("href", f"/ocean/?lang={lang}")
    fits(page)
    if lang == "en":
        english_ui(page)
    # A remembered selection in the global view must not override this link.
    page.evaluate("localStorage.setItem('opsPool', '8001')")
    preview.first.click()
    expect(chooser.locator("option")).to_have_count(3)
    expect(chooser).to_have_value("ocean")
    expect(chooser).to_be_enabled()


def inspect_resume(page, address):
    """Simulate a background tab returning just before the old polling tick."""
    page.clock.install(time="2026-01-01T00:00:00Z")
    page.clock.pause_at("2026-01-01T00:00:15Z")
    page.goto(address + "/admin/")
    page.locator(".pool-health:visible").first.wait_for()
    page.evaluate("""async () => {
      await loadPromise;
      const send = window.fetch;
      const gate = new Promise(resolve => { window.releaseAccess = resolve; });
      window.statusReads = 0;
      window.fetch = async (url, options) => {
        if (url === '/ops-access') await gate;
        if (String(url).includes('/status?')) ++window.statusReads;
        return send(url, options);
      };
      Object.defineProperty(document, 'hidden', {configurable:true, value:true});
      document.dispatchEvent(new Event('visibilitychange'));
    }""")
    page.clock.run_for(44_900)
    assert page.evaluate("statusReads") == 0
    page.evaluate("""() => {
      delete document.hidden;
      document.dispatchEvent(new Event('visibilitychange'));
    }""")
    page.clock.run_for(200)
    assert page.evaluate("statusReads") == 0
    page.evaluate("""async () => {
      releaseAccess();
      await accessCheck.promise;
      await loadPromise;
    }""")
    assert page.evaluate("statusReads") == 1
    page.clock.run_for(15_000)
    page.evaluate("() => loadPromise")
    assert page.evaluate("statusReads") == 2

    # Opening a background tab must not preload a grant that might expire
    # before the page is visible. The chooser should recover with one click.
    page.add_init_script("""{
      Object.defineProperty(document, 'hidden', {configurable: true, value: true});
      window.accessReads = 0;
      const send = window.fetch;
      window.fetch = (url, options) => {
        if (url === '/ops-access' && ++window.accessReads === 1 && location.pathname === '/pools/') {
          return new Promise((_, reject) => options.signal.addEventListener('abort', () => {
            reject(new Error('private network diagnostic'));
          }));
        }
        return send(url, options);
      };
    }""")
    for path in ("/admin/", "/pools/"):
        page.goto(address + path + "?lang=en")
        page.clock.run_for(60_000)
        assert page.evaluate("accessReads") == 0
        page.evaluate("""() => {
          delete document.hidden;
          document.dispatchEvent(new Event('visibilitychange'));
        }""")
        if path == "/admin/":
            page.locator(".pool-health:visible").first.wait_for()
            assert page.evaluate("accessReads") == 1
        else:
            page.clock.run_for(8_100)
            notice = page.locator("#accessStatus")
            expect(notice).not_to_contain_text("private network diagnostic")
            expect(page.locator("#authorizedPools a")).to_have_count(0)
            expect(page.locator("#globalLink")).to_be_hidden()
            retry = notice.get_by_role("button", name="Retry")
            retry.click()
            expect(page.locator("#authorizedPools a").first).to_be_visible()
            expect(retry).to_have_count(0)
            assert page.evaluate("accessReads") == 2
            assert page.evaluate("""async () => {
              const original = window.fetch;
              let reads = 0;
              try {
                window.fetch = async () => { reads++; return {type:'opaqueredirect'}; };
                await loadAccess();
                return reads === 1 && !!document.querySelector('#accessStatus a') &&
                  !document.querySelector('#authorizedPools a');
              } finally { window.fetch = original; }
            }""")


def inspect_mixed_pages(browser, address):
    """A mismatched set of page files must not start the status loop or a write."""
    for missing in ("markup", "workspace", "members", "upstream", "modal"):
        page = browser.new_page(service_workers="block")
        calls, errors = [], []
        watch(page, errors)
        page.on("request", lambda r: calls.append((r.method, urlsplit(r.url).path)))
        page.add_init_script(
            """window.addEventListener('DOMContentLoaded', () => {
              const part = location.hash.slice(1);
              if (part === 'markup') document.getElementById('workspaceBack')?.remove();
              if (part === 'workspace') delete window.workspaceRender.pages;
              if (part === 'members') delete window.refreshMemberUsage.pages;
              if (part === 'upstream') document.getElementById('upstreamView')?.remove();
              if (part === 'modal') window.workspaceRender.pages = true;
            }, {capture:true, once:true})"""
        )
        page.goto(address + "/admin/?lang=en#" + missing, wait_until="commit")
        expect(page.locator('body > a[href="/"]')).to_be_visible()
        page.wait_for_function("location.search.includes('_ops_ui=shell')")
        expect(page.locator('body > a[href="/"]')).to_be_visible()
        assert calls.count(("GET", "/admin/")) == 2, calls
        assert all(verb == "GET" and not path.endswith("/status") for verb, path in calls)
        assert not errors, errors
        page.close()


def inspect_demo(browser, save):
    errors = []
    with local_server(demo, factory=True) as address:
        inspect_mixed_pages(browser, address)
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
            page.goto(address + "/admin/")
            health = page.locator(".pool-health:visible").first
            check_price_summary(health, page, english=False)
            check_pool_rows(page)
            if width in (390, 1440):
                check_deferred_views(page)
            if width in (320, 1440):
                check_reset_notice(page)
            expect(page.locator("#opsLoginHelp")).to_have_attribute("hidden", "")
            bars = page.locator(".quota-bars:visible").first
            expect(bars).to_contain_text("预计剩余")
            expect(bars.locator("[data-weekly-remaining]")).to_have_count(1)
            expect(bars).not_to_contain_text("Pro 200")
            assert page.evaluate("""() => {
              const five={label:'5小时',key:'rate_limit.primary_window',windowSeconds:18000};
              const week={label:'周额度',key:'rate_limit.secondary_window',windowSeconds:604800};
              const html=quotaAccountRows({id:'demo'}, [
                {plan:'pro-200',cached:true,primary:five,secondary:week}]);
              return html.includes('周额度') && !html.includes('5小时') &&
                showQuotaWindow(five,{plan:'plus'}) && !showQuotaWindow(five,{planLabel:'Pro 500'}) &&
                showQuotaWindow({...five,key:'example-feature'}, {plan:'pro'});
            }""")
            fits(page)
            layout_sample(page, "overview")
            screenshot(page, "console", save)
            if width in (320, 390, 1440):
                inspect_account_filters(page)
            inspect_navigation(page, width)
            disclosure = health.locator(":scope > details")
            expect(disclosure).not_to_have_attribute("open", "")
            disclosure.locator(":scope > summary").click()
            check_service_history(health, page, english=False)
            expect(health.get_by_text("Example Render", exact=False).first).to_be_visible()
            fits(page)
            if width in (1440, 390):
                inspect_deferred_rankings(page)
            page.goto(address + "/admin/#usage")
            picker = page.locator("select[data-usage-model]:visible").first
            if width in (1440, 390):
                usage = page.locator(".usage-column-list:visible").first
                usage.wait_for()
                check_usage_controls(page)
                layout_sample(page, "statistics")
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
            if width in (320, 390, 1440):
                check_stream_timing(page, 72, english=False)
            if width == 390:
                check_usage_recovery(picker)
                check_long_rankings(picker)
            fits(page)
            for path, ready in [
                ("members", ".member-person"),
                ("registry", "#registry-list article"),
                ("admins", "#admin-list article"),
            ]:
                page.goto(address + "/admin/#" + path)
                page.locator(ready + ":visible").first.wait_for()
                fits(page)
                if path != "members":
                    check_directory_edges(page)
                layout_sample(page, path)
                if path == "members":
                    summary = page.locator(".member-person summary").first
                    summary.click()
                    expect(page.locator(".member-key-budget")).to_have_count(0)
                    expect(page.locator(".member-key-usage:visible").first).to_contain_text("请求")
                    fits(page)
                    check_key_columns(page)
                    layout_sample(page, "details")
                    if width <= 900:
                        page.keyboard.press("Escape")
                        expect(page.locator(".member-person[open]")).to_have_count(0)
                        expect(summary).to_be_focused()
                        summary.click()
                        close_member_inspector(page)
                        expect(summary).to_be_focused()
                    if width != 1440:
                        continue
                    screenshot(page, "members", save)
                    inspect_status_order(page)
                    inspect_large_directory(page)
                    inspect_directory_order(page)
                    # The order tests replaced this tab's pools and access mode.
                    page.reload()
                    page.locator(".member-person:visible").first.wait_for()
            page.goto(address + "/admin/#maintenance")
            expect(page.locator(".maintenance-row")).to_have_count(5)
            check_button_row(page, ".maintenance-choices")
            check_maintenance_controls(page)
            layout_sample(page, "updates")
            maintenance_tab(page, "schedule")
            expect(page.locator(".maintenance-summary")).to_contain_text("全部启用池")
            layout_sample(page, "schedule")
            fits(page)
            if width == 1440:
                page.locator('[data-target="keeper-all"] .maintenance-toggle').click()
                fits(page)
            screenshot(page, "maintenance", save)
            deck_switch = page.locator('[data-deck-policy="install"]')
            expect(page.locator('[data-deck-policy="check"]')).to_be_checked()
            expect(deck_switch).not_to_be_checked()
            deck_switch.click()
            expect(page.locator("#maintenance-impact")).to_contain_text("不会执行操作")
            page.locator("#maintenance-confirm").click()
            expect(deck_switch).not_to_be_checked()
            maintenance_tab(page, "backup")
            expect(page.locator(".maintenance-row")).to_have_count(4)
            check_maintenance_controls(page)
            layout_sample(page, "backup")
            fits(page)
            maintenance_tab(page, "updates")
            page.locator('[data-target="billing-all"] [data-maintenance="upgrade"]').click()
            expect(page.locator("#maintenance-impact")).to_contain_text("不会执行操作")
            page.locator("#maintenance-confirm").click()
            expect(page.locator("#maintenance-dialog")).to_be_hidden()
            page.goto(address + "/demo/")
            page.locator(".weekly-group h3").first.wait_for()
            if width in (390, 1440):
                check_theme(page)
            if width in (320, 1440):
                check_reset_notice(page)
            assert (
                page.locator(".weekly-group h3").first.evaluate(
                    "e=>parseFloat(getComputedStyle(e).fontSize)"
                )
                >= 20
            )
            expect(page.locator("#usageContent")).to_contain_text("10,821")
            fits(page)
            check_controls(page)
            check_heading(page)
            check_usage_controls(page)
            layout_sample(page, "public")
            screenshot(page, "usage", save)
            if width == 390:
                check_token_columns(page)
            page.locator('[data-usage-period="usage24h"]').press("ArrowRight")
            expect(page.locator("#usageContent")).to_contain_text("30,318")
            page.select_option("#usageModel", index=1)
            expect(page.locator("#usageContent")).not_to_contain_text("30,318")
            if width == 390:
                check_usage_recovery(page.locator("#usageModel"))
                check_long_rankings(page.locator("#usageModel"))
                check_public_scope(page)
                expect(page.locator("#usageContent")).to_contain_text("30,318")
            fits(page)
            if width in (320, 390, 1440):
                inspect_demo_roles(page, address, "zh" if width == 390 else "en")
            if width == 1440:
                # An old tab may first open the lazy admin module after an upgrade.
                # Require a reload there, while keeping the pool overview usable.
                page.mouse.move(0, 0)
                page.goto(address + "/admin/?lang=en#pools")
                expect(page.locator(".pool-health:visible")).to_have_count(1)
                page.evaluate("document.querySelector('#admin-search').remove()")
                page.evaluate("workspaceNavigate('admins')")
                expect(page.locator("#page-message")).to_contain_text("Reload this page")
                expect(page.locator("#admin-list article")).to_have_count(0)
                page.evaluate("workspaceNavigate('pools')")
                expect(page.locator(".pool-health:visible")).to_have_count(1)
                inspect_resume(page, address)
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
            page.goto(address + "/admin/")
            expect(page.locator("html")).to_have_attribute("lang", "zh-CN")
            expect(toggle).to_have_accessible_name("Switch to English")
            toggle.press("Enter")
            health = page.locator(".pool-health:visible").first
            expect(page.locator("html")).to_have_attribute("lang", "en-US")
            check_price_summary(health, page, english=True)
            check_pool_rows(page)
            if width == 390:
                check_reset_notice(page, english=True)
            bars = page.locator(".quota-bars:visible").first
            expect(bars.locator("[data-weekly-remaining]")).to_have_count(1)
            expect(bars).to_contain_text("12 / 12")
            expect(bars).not_to_contain_text("Pro 200")
            english_ui(page)
            layout_sample(page, "overview")
            if width == 1440:
                screenshot(page, "console-en", save)
            health.locator(":scope > details > summary").click()
            check_service_history(health, page, english=True)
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
            page.goto(address + "/admin/#usage")
            picker = page.locator("select[data-usage-model]:visible").first
            if width in (1440, 390):
                usage = page.locator(".usage-column-list:visible").first
                usage.wait_for()
                check_usage_controls(page)
                layout_sample(page, "statistics")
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
            if width in (320, 390, 1440):
                check_stream_timing(page, 24, english=True)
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
                page.goto(address + "/admin/#" + view)
                page.locator(selector + ":visible").first.wait_for()
                if view != "members":
                    check_directory_edges(page)
                layout_sample(page, view)
                if view == "members":
                    page.locator(".member-person summary").first.click()
                    page.locator(".member-key-usage:visible").first.wait_for()
                    expect(page.locator(".member-key-budget")).to_have_count(0)
                    check_key_columns(page)
                    layout_sample(page, "details")
                english_ui(page)
            page.goto(address + "/pools/?lang=en")
            pool = page.locator("#authorizedPools a").first
            expect(pool).to_have_attribute("href", "/pools/demo/?lang=en")
            check_heading(page)
            english_ui(page)
            layout_sample(page, "chooser")
            pool.click()
            expect(health).to_be_visible()
            expect(page.locator("#opsAdministratorsLink")).to_be_hidden()
            english_ui(page)
            page.goto(address + "/admin/?lang=en#maintenance")
            expect(page.locator(".maintenance-row")).to_have_count(5)
            check_button_row(page, ".maintenance-choices")
            check_maintenance_controls(page)
            layout_sample(page, "updates")
            english_ui(page)
            maintenance_tab(page, "schedule")
            layout_sample(page, "schedule")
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
            if width == 390:
                check_reset_notice(page, english=True)
            english_ui(page)
            check_controls(page)
            check_heading(page)
            check_usage_controls(page)
            layout_sample(page, "public")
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

        # Simulate a browser whose time-zone data predates the site's zone.
        page = browser.new_page(timezone_id="America/New_York", service_workers="block")
        watch(page, errors)

        def missing_zone(route):
            if not route.request.url.startswith(address + "/"):
                return route.abort()
            if route.request.resource_type != "document":
                return route.continue_()
            response = route.fetch()
            html = response.text().replace(
                'name="deck-zone" content=""', 'name="deck-zone" content="Example/Unavailable"'
            )
            route.fulfill(response=response, body=html)

        page.route("**/*", missing_zone)
        page.goto(address + "/demo/?lang=en")
        expect(page.locator("#statusFooter")).to_be_visible()
        expect(page.locator("[data-timezone-footer]")).to_contain_text("UTC")
        page.goto(address + "/admin/?lang=en#pools")
        page.locator(".pool-health:visible").first.wait_for()
        assert page.evaluate("deckResetNotice.zone()") == "Example/Unavailable"
        assert "UTC" in page.evaluate("fmtShortTs(1800000000)")
        # Maintenance can supply a confirmed zone, superseding the HTML fallback.
        page.evaluate("workspaceNavigate('maintenance',null,false)")
        expect(page.locator('[data-target="keeper-all"]')).to_be_visible()
        assert page.evaluate("deckResetNotice.zone()") == "Etc/UTC"
        page.close()
        assert not errors, errors


def inspect_quick_start(page, address, save, scoped):
    """Use the same exported files for the owner and a single delegated pool."""
    for language in ("zh", "en"):
        path = "/pools/demo/" if scoped else "/admin/"
        page.set_viewport_size(dict(width=1440, height=900))
        page.goto(f"{address}{path}?lang={language}#guide")
        guide = page.locator("#guideView")
        expect(guide.locator(".guide-address code")).to_have_text(
            "https://api.example.com/api/demo/v1"
        )
        expect(guide.locator(".guide-preview")).to_have_count(0)
        expect(guide.locator('a[href="#admins"]')).to_have_count(0 if scoped else 1)
        expect(guide.locator('a[href="#maintenance"]')).to_have_count(0 if scoped else 1)
        if scoped:
            expect(page.locator("#opsAdministratorsLink")).to_be_hidden()
            expect(page.locator("#maintenance-link")).to_be_hidden()
        expect(guide).to_contain_text("Account → Account")
        expect(guide).not_to_contain_text("/ops/")
        name = "ACCESS_EN.md" if language == "en" else "ACCESS.md"
        expect(guide.locator("a[target=_blank]")).to_have_attribute(
            "href", re.compile(r"/docs/" + re.escape(name) + "$")
        )
        if language == "en":
            english_ui(page)
        layout_sample(page, "pool-guide" if scoped else "quick-start")
        screenshot(
            page,
            ("pool-guide" if scoped else "quick-start") + ("-en" if language == "en" else ""),
            save,
        )
        # Copy to an in-memory test sink, never the operating system clipboard.
        page.evaluate(
            "Object.defineProperty(navigator, 'clipboard', {value: {writeText: t => window.handoff = t}})"
        )
        button = guide.locator("[data-copy]")
        button.click()
        expect(button).to_have_class(re.compile("copied"))
        lines = page.evaluate("window.handoff").splitlines()
        assert len(lines) == 3 and lines[1] == "Base URL  https://api.example.com/api/demo/v1"
        assert not any(
            s in "".join(lines) for s in ("@", "127.0.", "usage.", "/ops/", "token=", "sk-")
        )
        # An unchanged status refresh must preserve the expanded step and keyboard focus.
        step = guide.locator("details").filter(has=page.locator('a[href="#members"]'))
        step.locator("summary").press("Enter")
        page.evaluate("window.workspaceUpdate()")
        expect(step.locator("summary")).to_be_focused()
        expect(step.locator("a")).to_be_visible()
        for width in (320, 390, 860, 861, 1100):
            page.set_viewport_size(dict(width=width, height=520))
            fits(page)
            layout_sample(page, "pool-guide" if scoped else "quick-start")
        if not scoped:
            page.select_option("#workspacePool", "ridge")
            expect(button).to_have_count(0)
            expect(guide).not_to_contain_text("example.com/api/")
            page.select_option("#workspacePool", "ocean")
            expect(button).to_have_attribute("data-copy", re.compile("/api/ocean/v1"))
            expect(guide).not_to_contain_text("/api/demo/v1")
            assert page.evaluate("""() => {
              const stack = poolById(workspacePool);
              const address = stack.apiExternalUrl;
              if (issuedKeyAddress(stack, address) !== address) return false;
              let refused = false;
              try { issuedKeyAddress(stack, address.replace('/ocean/', '/demo/')); }
              catch { refused = true; }
              return refused && ['https://usage.example.com', location.origin, 'https://localhost',
                'https://192.0.2.1', 'https://example.internal'].every(host => {
                  const url = host + '/api/ocean/v1';
                  const local = {...stack, apiExternalUrl:url};
                  return !clientAddress(deckPool(workspacePool), local) &&
                    (!host.endsWith('.internal') || !issuedKeyAddress(local, url));
                });
            }""")
            step.locator("summary").click()
            step.locator("a").click()
            expect(page.locator("#workspacePool")).to_have_value("ocean")
            expect(page.locator("#navPool")).to_have_text("Ocean")
            page.select_option("#workspacePool", "demo")
        else:
            page.evaluate("clearManagementView('Session closed')")
            expect(page.locator("#navPool")).to_be_empty()
            expect(guide.locator("[data-copy]")).to_have_count(0)
            expect(page.locator("#officialTools a[href]")).to_have_count(0)
            expect(guide).to_be_empty()


def inspect_pool_headings(page, address, names):
    original = names.copy()
    page.set_viewport_size(dict(width=390, height=844))
    page.goto(address + "/admin/?lang=en#members")
    label = page.locator("#navPool")
    choice = page.locator("#workspacePool")
    expect(page.locator("#peerPoolFilter")).to_have_count(0)
    page.evaluate("workspaceNavigate('members','demo')")
    expect(label).to_have_text("Spruce")
    page.locator("#peerSearch").fill("no-such-member")
    expect(page.locator(".member-person:visible")).to_have_count(0)
    expect(page.locator(".quick-pool > #workspacePool")).to_be_enabled()
    expect(page.locator("#navToggle")).to_have_attribute("aria-expanded", "false")
    choice.select_option("ocean")
    expect(label).to_have_text("Ocean")
    expect(page.locator("#peerSearch")).to_have_value("")
    expect(page.locator("#nativeConsole")).to_have_attribute(
        "href", "/pool-native/ocean/management.html"
    )
    # A refreshed pool list can remove the selected pool, then add new choices.
    names.pop("ocean")
    names.pop("ridge")
    refresh = "async () => { await verifyManagementAccess(); await load(true); }"
    page.evaluate(refresh)
    expect(page.locator(".member-pool")).to_be_hidden()
    expect(choice).to_have_value("demo")
    expect(label).to_have_text("Spruce")
    expect(page.locator(".member-person").first).to_be_visible()
    names.update(original)
    page.evaluate(refresh)
    expect(choice).to_have_value("demo")
    expect(label).to_have_text("Spruce")
    page.locator("#createCpaKey").click()
    expect(page.locator("#keyCreatePool")).to_have_count(0)
    expect(page.locator("#modalSubtitle")).to_have_text("Spruce")
    expect(page.locator("#keyCreateForm")).to_be_visible()
    page.keyboard.press("Escape")

    # Probe the text baseline on both sides of the mobile navigation breakpoint.
    page.evaluate("workspaceNavigate('pools', 'demo')")
    for width in (390, 860, 861, 1440):
        page.set_viewport_size(dict(width=width, height=720 if width < 1440 else 900))
        host = ".quick-pool" if width <= 860 else ".pool-switch"
        expect(page.locator(f"{host} > #workspacePool")).to_be_visible()
        expect(page.locator("#workspacePool")).to_have_count(1)
        assert page.evaluate("""() => {
          function baseline(selector) {
            const marker = document.createElement('i');
            marker.style.cssText = 'display:inline-block;width:0;height:0;vertical-align:baseline';
            document.querySelector(selector).append(marker);
            const result = marker.getBoundingClientRect().bottom;
            marker.remove();
            return result;
          }
          const mobile = innerWidth <= 860;
          const other = baseline(mobile ? '#navPool' : '#overviewTitle');
          return Math.abs(baseline('.brand strong') - other) <= (mobile ? 1 : 3);
        }"""), width
    prefix = "NorthwestComputationalResearchDivision"
    names.update(demo=prefix + "A", ocean=prefix + "B", ridge="Aster Long Name Research Group")
    page.evaluate(refresh)
    expect(choice.locator("option")).to_have_count(3)
    heading = page.locator(".stack-row:visible .stack-title h3")
    for width in (320, 541, 861, 1024):
        page.set_viewport_size(dict(width=width, height=720))
        expect(page.locator("#overviewGrid, .pool-tile")).to_have_count(0)
        expect(heading).to_have_text(prefix + "A")
        fits(page)
    page.set_viewport_size(dict(width=320, height=720))
    for slug, suffix in (("ocean", "B"), ("demo", "A")):
        expect(page.locator(".quick-pool > #workspacePool")).to_be_enabled()
        choice.select_option(slug)
        expect(page.locator("#navToggle")).to_have_attribute("aria-expanded", "false")
        expect(choice).to_have_value(slug)
        expect(heading).to_have_text(prefix + suffix)
        expect(label).to_have_text(prefix + suffix)
        assert label.evaluate("""element => {
          const end = element.querySelector('.pool-abbrev')?.lastChild;
          if (!end || end.nodeType !== Node.TEXT_NODE) return false;
          const r = document.createRange();
          r.selectNodeContents(end);
          const box = r.getBoundingClientRect();
          return box.width > 0 && box.right <= element.getBoundingClientRect().right + 1;
        }""")
    for slug, suffix in (("ocean", "B"), ("demo", "A")):
        page.evaluate("slug => workspaceNavigate('members',slug)", slug)
        page.locator("#createCpaKey").click()
        expect(page.locator("#keyCreatePool")).to_have_count(0)
        expect(page.locator("#modalSubtitle")).to_have_text(prefix + suffix)
        expect(page.locator("#keyCreateForm")).to_be_visible()
        fits(page)
        page.keyboard.press("Escape")
    names.update(original)


def check_admin_nav_spacing(page):
    """Keep the guide aligned with adjacent links in both sidebar densities."""
    nav = page.locator("#workspaceNav")
    guide = nav.locator('[data-workspace-view="guide"]')
    original = page.viewport_size
    for width, height in ((1280, 960), (1024, 768)):
        page.set_viewport_size(dict(width=width, height=height))
        expect(nav.locator(".nav-section")).to_be_visible()
        expect(guide).to_be_visible()
        assert nav.evaluate("""nav => {
          const gap = parseFloat(getComputedStyle(nav).rowGap);
          const aligned = selector => {
            const rows = [...nav.querySelectorAll(selector)]
              .filter(item => item.getClientRects().length).map(item => item.getBoundingClientRect());
            return rows.length >= 2 && rows.slice(1).every((row, i) =>
              Math.abs(row.left - rows[i].left) < 1 && Math.abs(row.top - rows[i].bottom - gap) < 1);
          };
          const views = [...nav.querySelectorAll('[data-workspace-view]')].map(a => a.hash);
          return aligned(':scope > :is(a,button):not([data-global-view],#workspaceBack)') &&
            aligned(':scope > a[data-global-view]') && new Set(views).size === views.length &&
            nav.querySelectorAll('a#upstreamShortcut[href="#upstream"]:not([aria-haspopup])').length === 1;
        }""")
        check_menu_controls(page)
    page.set_viewport_size(original)
    open_workspace_menu(page)
    expect(guide).to_be_visible()
    expect(guide).to_have_css("margin-top", "0px")
    check_menu_controls(page)
    page.keyboard.press("Escape")
    expect(nav).to_be_hidden()


def check_menu_controls(page):
    assert page.locator("#workspaceLinks").evaluate("""links => {
      const theme = document.querySelector('.top-actions .theme-choice');
      const field = theme.querySelector('button[data-deck-theme]');
      const tools = [...theme.parentElement.children].map(el => el.getBoundingClientRect());
      const linksShown = [...links.querySelectorAll('.workspace-account a:not([hidden])')];
      return !links.contains(theme) && field.offsetWidth > 0 &&
        theme.querySelectorAll('[role="menuitemradio"]').length === 3 &&
        tools.length === 3 && tools.every(r => Math.abs(r.height - tools[0].height) < 1 &&
          Math.abs(r.top - tools[0].top) < 1) &&
        tools.slice(innerWidth >= 1120 ? 1 : 0).every(r => Math.abs(r.width - tools[1].width) < 1) &&
        tools[0].right <= tools[1].left && tools[1].right <= tools[2].left &&
        linksShown.length > 0 && linksShown.every(a => a.clientHeight === linksShown[0].clientHeight) &&
        theme.scrollWidth <= theme.clientWidth + 1 &&
        links.scrollWidth <= links.clientWidth + 1;
    }"""), page.viewport_size


def check_model_rows(page):
    """Compare the visible ranking, including its order, tooltip and bar width."""
    from copy import deepcopy
    from cpa_deck import ledger
    from cpa_deck.managed.rankings import compact_status_rankings

    rows = []
    for i, cost in enumerate(
        (
            ledger.known(0),
            ledger.known(0.25),
            ledger.unknown(2),
            ledger.known(0.5, 1),
            ledger.known(1, excluded=1),
        )
    ):
        window = dict(available=True, requests=i + 2, successRate=50, money=cost)
        rows.append(
            dict(
                keyId=str(i),
                label="Same" if i < 3 else "Other",
                active=i != 2,
                usage24h=window,
                usage72h=dict(window, requests=i + 3),
            )
        )
    group = dict(items=rows, items72h=list(reversed(rows)), totalItems=len(rows))
    usage = dict(modelUsage=[deepcopy(group)])
    compact_status_rankings(dict(cliproxyStacks=[dict(keyUsage=usage)]), summary=True)
    brief = usage["modelUsage"][0]
    assert brief["items"][0]["usage24h"]["recordedUsd"] == 0
    page.evaluate(
        """([full,brief,total]) => {
      const html = model => usageRows(model).map((rows,i) => renderUsageWindowColumn(
        rows, i ? 'usage72h' : 'usage24h', 'Sample', {money:total,requests:100},'',true));
      if (JSON.stringify(html(full)) !== JSON.stringify(html(brief)))
        throw Error('model ranking changed');
    }""",
        [group, brief, ledger.known(2, 1)],
    )


def check_diagnostic_confirmation(page, requests, *, english):
    """Use only the intercepted owner route. Reading past results never starts a check."""
    marker = "older check" if english else "旧版检查"
    earlier, current = page.evaluate("""() => [false, true].map(strict => {
        const stack = lastPayload.cliproxyStacks[0];
        const modelCompatibility = {...stack.modelCompatibility, historyScopeVerified:true,
          historyAvailable:true, lastCheckedAt:1, diagnosticContract:strict ? {validateOutputs:true} : {}};
        return renderCompatibility({...stack, modelCompatibility});
    })""")
    assert marker in earlier and marker not in current
    count = len(requests)
    notices = []

    def cancel(dialog):
        notices.append(dialog.message)
        dialog.dismiss()

    page.remove_listener("dialog", accept_dialog)
    page.once("dialog", cancel)
    page.evaluate("() => triggerDiagnostic(String(lastPayload.cliproxyStacks[0].id))")
    page.on("dialog", accept_dialog)
    assert len(notices) == 1 and "Example Lite" in notices[0]
    assert ("Charges may apply" if english else "可能计费") in notices[0]
    assert len(requests) == count
    if not english:
        # A late acknowledgement must not take the operator back to the pool page.
        result = page.evaluate("""async() => {
          const pool = String(lastPayload.cliproxyStacks[0].id);
          const attempts = [triggerDiagnostic(pool),triggerDiagnostic(pool)];
          window.workspaceNavigate('guide');
          await Promise.all(attempts);
          return [workspaceView, pendingDiagnostics.size, diagnosticRequestIds.size];
        }""")
        assert result == ["guide", 0, 0]
        assert len(requests) == count + 1 and set(requests[-1]) == {"pool", "requestId"}


def check_service_action(page):
    """Intercept a single service action locally and discard ambiguous or late reports."""
    assert page.evaluate("""async () => {
      const original = {fetch, confirm, alert, loadOperations, options:deckOptions, actions:actionMap};
      const messages = [], key = 'fixture_restart';
      let submitted = 0, reads = 0, response, accepted = false;
      try {
        const features = {...deckOptions.features, actions:true};
        deckOptions = {...deckOptions, features};
        actionMap = new Map([[key,{key, title:'Demo'}]]);
        const entry = actionButton(key, 'Demo');
        if (!entry.includes('data-action')) return false;
        window.alert = message => messages.push(message);
        window.confirm = () => accepted;
        loadOperations = () => { reads++; };
        window.fetch = async (url, init) => {
          if (init?.method !== 'POST' || url !== apiBase+'/action' || JSON.parse(init.body).action !== key)
            return original.fetch(url, init);
          submitted++;
          return response();
        };
        await triggerAction(key);
        accepted = true;
        features.actions = false;
        await triggerAction(key);
        features.actions = true;
        if (submitted || reads) return false;
        let late;
        response = () => new Promise(resolve => { late = resolve; });
        const incomplete = triggerAction(key);
        managementAccessEpoch++;
        pendingActions.clear();
        late(Response.json({ok:true,started:true}));
        await incomplete;
        if (reads || messages.length) return false;
        response = () => Response.json({ok:false,error:'action already running'}, {status:409});
        await triggerAction(key);
        response = () => Response.json({ok:false,error:'fixture private'}, {status:400});
        await triggerAction(key);
        response = () => Response.json({ok:true});
        await triggerAction(key);
        response = () => { throw new Error('fixture private'); };
        await triggerAction(key);
        if (messages.length !== 4 || new Set(messages).size !== 3 ||
            messages.join(' ').includes('fixture private') || reads !== 3) return false;
        let finish;
        response = () => new Promise(resolve => { finish = resolve; });
        const pending = triggerAction(key);
        await triggerAction(key);
        if (!pendingActions.has(key) || submitted !== 6) return false;
        finish(Response.json({ok:true,started:true}));
        await pending;
        return reads === 4 && !pendingActions.has(key);
      } finally {
        window.fetch = original.fetch;
        window.confirm = original.confirm;
        window.alert = original.alert;
        loadOperations = original.loadOperations;
        deckOptions = original.options;
        actionMap = original.actions;
      }
    }""")


def open_workspace_menu(page):
    toggle = page.locator("#navToggle")
    if toggle.is_visible() and toggle.get_attribute("aria-expanded") != "true":
        toggle.click()
        expect(toggle).to_have_attribute("aria-expanded", "true")


def switch_upstream(page, section):
    directory = page.locator(".pool-tool .tool-directory")
    expect(directory).to_be_attached()
    tab = page.locator(f".tool-tabs [data-pool-tool={section}]")
    expect(tab).to_have_count(1)
    switching = tab.get_attribute("aria-pressed") != "true"
    if switching:
        tab.click()
    expect(tab).to_have_attribute("aria-pressed", "true")
    expect(page.locator(".tool-tabs [aria-pressed=true]")).to_have_count(1)
    expect(directory).to_be_attached()
    if switching:
        expect(tab).to_be_focused()


def open_upstream(page, section):
    shortcut = page.locator("#upstreamShortcut")
    expect(page.locator("#upstreamShortcut:not([hidden])")).to_have_count(1)
    expect(shortcut).to_have_attribute("href", "#upstream")
    if not page.locator("#upstreamView").is_visible():
        open_workspace_menu(page)
        expect(shortcut).to_be_visible()
        expect(page.locator("[data-codex-pool]")).to_have_count(0)
        shortcut.click()
    legacy = page.locator(".pool-tools, [data-pool-tool=manage], [data-pool-tool=add]")
    expect(legacy).to_have_count(0)
    expect(shortcut).to_have_attribute("aria-current", "page")
    expect(page.locator("#upstreamView")).to_be_visible()
    expect(page.locator("#modalBackdrop")).to_be_hidden()
    expect(page.locator("#navToggle")).to_have_attribute("aria-expanded", "false")
    switch_upstream(page, section)


def leave_upstream(page):
    open_workspace_menu(page)
    page.locator('a[data-workspace-view="pools"]').click()
    expect(page.locator("#upstreamView")).to_be_empty()
    expect(page.locator("#upstreamView")).to_be_hidden()
    expect(page.locator("#poolsView")).to_be_visible()


def upstream_login(page):
    open_upstream(page, "accounts")
    button = page.locator("[data-codex-pool]")
    expect(button).to_be_visible()
    expect(button).to_have_attribute("data-codex-pool", page.evaluate("workspacePool"))
    return button


def inspect_managed_language(browser, save=False):
    """Exercise the actual static export with a synthetic managed profile."""
    from cpa_deck.issuance import template

    errors = []
    with local_server(demo, factory=True) as address, TemporaryDirectory() as target:
        with redirect_stdout(StringIO()):
            export(target, "https://usage.example.com", "Etc/UTC", "UTC", "Example Group")
        names = {"demo": "Spruce", "ocean": "Ocean", "ridge": "Ridge"}
        mode = "global"
        guard_calls = []
        codex_steps = []
        pool_edits, pool_apply = [], []
        pool_receipt = dict(id="a" * 24, slug="demo", status="succeeded", action="edit")
        deck_updates, schedule_edits, maintenance_reads = [], [], []
        checks, confirmed, policies, delayed = [], False, [], []
        prefix, patch = __version__.rsplit(".", 1)
        candidate = f"{prefix}.{int(patch) + 1}"
        stale_offer = False
        automatic_issue = ""
        complete_window = False
        diagnostic_requests = []

        def respond(route):
            url = route.request.url
            path = urlsplit(url).path
            if url == address + "/ops-api/diagnostics":
                assert mode == "global" and route.request.method == "POST"
                diagnostic_requests.append(route.request.post_data_json)
                job = dict(
                    id="demo-check",
                    pool=diagnostic_requests[-1]["pool"],
                    kind="diagnostic",
                    status="queued",
                )
                return route.fulfill(status=202, json={"ok": True, "job": job})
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
                        json=dict(
                            ok=True, pools=rows, editable=True, version="version", job=pool_receipt
                        )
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
                pool_apply.append(route)
                return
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
                    latest=dict(
                        version="1.0", created=1735689600, verifiedAt=1735689610, reused=True
                    ),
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
                        updatePause=dict(reason="rollback", at=1735686000),
                        startedAt=1735689588,
                        outcome=dict(check="failed", upgrade="skipped", backup="succeeded"),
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
                if complete_window:
                    item["restoreOptions"] = [
                        dict(
                            version="0.9",
                            created=1735689600,
                            verifiedAt=1735689610,
                            compatibility="unverified",
                            actions=["verify"],
                        ),
                        dict(
                            version="0.8",
                            created=1735603200,
                            verifiedAt=1735603210,
                            checkedAt=1735689630,
                            compatibility="passed",
                            actions=["verify", "rollback"],
                        ),
                    ]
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
                                    verifiedAt=1735689610,
                                    reused=slug == "ocean",
                                    backupVersion="2.0.0",
                                    updatePause=dict(reason="switch", at=1735686000)
                                    if component == "billing" and slug == "ocean"
                                    else None,
                                    rollbackVersion=("1.9" if slug == "demo" else "1.8")
                                    if component == "billing"
                                    else "",
                                    rollbackReason="incompatible"
                                    if component == "keeper" and slug == "ocean"
                                    else "",
                                    rollbackDetail="schema"
                                    if component == "keeper" and slug == "ridge"
                                    else "",
                                    rollbackCheckedAt=1735689630
                                    if component == "keeper" and slug == "ridge"
                                    else 0,
                                )
                                for slug in ("demo", "ocean", "ridge")
                            ],
                            backupAt=1735689600,
                            healthy=True,
                            expected="test",
                        )
                    )
                if complete_window:
                    # Only one pool offers historical targets. Keep the other
                    # adapters' diagnostics without enabling a partial rollback.
                    items[2]["restoreOptions"] = []
                    items[2]["members"][0]["restoreOptions"] = [
                        dict(
                            version="1.9",
                            created=1735603200,
                            verifiedAt=1735603210,
                            compatibility="unverified",
                            actions=["verify"],
                        )
                    ]
                if deck_updates:
                    deck.update(
                        current=deck["candidate"],
                        candidate="",
                        actions=["schedule", "check", "enable_daily", "disable_daily"],
                    )
                    deck["daily"].update(
                        checkOnly=True,
                        status="available",
                        runVersion=__version__,
                        startedAt=1735689597,
                        updated=1735689600,
                    )
                if automatic_issue:
                    paused = automatic_issue == "review"
                    deck["actions"] = [] if paused else ["disable_daily"]
                    deck.update(healthy=not paused, reason="review" if paused else "")
                    deck["daily"].update(
                        updates=not paused,
                        status="interrupted" if paused else "skipped",
                        startedAt=1735775992 if paused else 0,
                        reason=automatic_issue,
                        updated=1735776000,
                        lastSuccess={"at": 1735689600, "result": "unchanged"},
                    )
                if stale_offer:
                    deck["reason"] = "clock_window"
                    deck["candidate"] = ""
                    deck["actions"] = ["check", "schedule"]
                    deck["daily"]["blockers"] = ["clock_window", "window_unsupported"]
                times = {entry["component"]: entry["daily"]["at"] for entry in items}
                times["prices"] = "04:55:00"
                schedule = dict(
                    timezone="Etc/UTC",
                    window="",
                    deckActive=bool(deck_updates or automatic_issue == "busy"),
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
                        else dict(
                            status="succeeded",
                            updated=1735689600,
                            startedAt=1735689597,
                            scheduled=True,
                        ),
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
                    if request == {"read": "records"}:
                        return route.fulfill(
                            json=dict(
                                ok=True,
                                records=[
                                    dict(
                                        component="keeper",
                                        scope="ocean",
                                        scheduled=True,
                                        created=1735689600,
                                        updated=1735689610,
                                        status="succeeded",
                                        action="backup",
                                    )
                                ],
                            )
                        )
                    assert request["scope"] == "all"
                    item = next(row for row in items if row["component"] == request["component"])
                    if request["action"] == "verify":
                        assert request["phase"] == "preview"
                        assert request["component"] == "cpa" and request["restoreVersion"] == "0.9"
                        item = dict(item, pointVersion="0.9")
                    if request["action"] == "check" and request["component"] == "keeper":
                        checks.append(request["phase"])
                        if request["phase"] == "apply":
                            # Lost response. The first read still contains a previous success.
                            return route.fulfill(status=200, body="{")
                    if (
                        request["action"] == "disable_daily"
                        and request["component"] == "keeper"
                        and request["phase"] == "apply"
                    ):
                        policies.append(route)
                        return  # Finish after leaving and returning to the view.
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
                    recordsAvailable=True,
                    pools=["demo", "ocean", "ridge"],
                    item=item,
                    ticket="test",
                    schedule=schedule,
                )
                if (
                    route.request.method == "POST"
                    and request["component"] == "keeper"
                    and request["action"] == "check"
                ):
                    result["jobId"] = "b" * 32
                if checks and not schedule_edits:
                    result["job"] = dict(
                        id=("b" if confirmed else "a") * 32,
                        component="keeper",
                        scope="all",
                        action="check",
                        status="succeeded",
                        updated=1735689600,
                    )
                if schedule_edits:
                    result["dailySummary"] = dict(
                        date="2025-01-01",
                        total=4,
                        completed=3,
                        failed=1,
                        skipped=0,
                    )
                    if stale_offer:
                        result["dailySummary"].update(
                            completed=2, skipped=1, lastFinishedAt=1735706846
                        )
                    if complete_window:
                        result["dailySummary"].update(
                            completed=4,
                            failed=0,
                            finishedAt=1735706846,
                            remaining=754,
                            unchanged=True,
                            unchangedComponents=["cpa", "keeper"],
                            deckResult="available",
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
                if len(policies) == 3 and route.request.method == "GET" and not delayed:
                    delayed.append((route, result))
                    return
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
            if path.endswith("/upstream") and url.startswith(address + "/ops-pool-api/"):
                assert route.request.post_data_json["action"] == "accounts"
                return route.fulfill(json=dict(ok=True, result=dict(accounts=[], skipped=0)))
            if path.startswith("/ops-pool-api/demo/workspace/") and not path.endswith(
                ("/upstream.js", "/upstream.css")
            ):
                name = path.split("/")[-1] or "index.html"
                assert name in {p.name for p in Path(target, "internal").iterdir()}
                return route.fulfill(path=Path(target, "internal", name))
            if path.startswith("/ops-pool-api/") and path.endswith(
                ("/workspace/upstream.js", "/workspace/upstream.css")
            ):
                from cpa_deck.assets import asset_bytes

                return route.fulfill(
                    body=asset_bytes("internal", path.rsplit("/", 1)[1]),
                    content_type="text/javascript" if path.endswith(".js") else "text/css",
                )
            if not url.startswith(address + "/") or route.request.method != "GET":
                errors.append("unexpected managed request")
                return route.abort()
            path = urlsplit(url).path
            if path.startswith(("/admin/", "/pools/")):
                file = path.rsplit("/", 1)[-1] or "index.html"
                return route.fulfill(path=Path(target, "internal", file))
            if path.startswith("/ops-"):
                # Check managed queries before mapping them to the standalone demo.
                parts = urlsplit(url)
                query = parse_qs(parts.query, keep_blank_values=True)
                sample = query.copy()
                if path.endswith("/keys/template"):
                    pool = query["pool"][0]
                    return route.fulfill(json=dict(ok=True, pool=pool, **template(pool, {})))
                if path.endswith("/status"):
                    assert query["compact"] == ["2"]
                    assert sample.pop("modelRows", None) == (
                        None if mode == "standalone" else ["summary"]
                    )
                if path.endswith("/keys"):
                    view = sample.pop("view", None)
                    if mode == "standalone":
                        assert view is None
                    else:
                        inventory = ["directory"] if mode == "global" else None
                        assert view in (inventory, ["members"])
                reply = route.fetch(
                    url=parts._replace(query=urlencode(sample, doseq=True)).geturl()
                )
                assert reply.ok, (path, reply.status, sorted(query))
                data = reply.json()
                if path == "/ops-access":
                    data["pools"] = [pool for pool in data["pools"] if pool["slug"] in names]
                    data["capabilities"] = dict(
                        managed=True,
                        accountSecurity=True,
                        publicPools=["demo"],
                        deckWorkspace=True,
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
                        data.update(
                            role="pool-admin",
                            canManagePools=False,
                            permissions=[
                                "oauth",
                                "reset",
                                "guard",
                                "guardDisable",
                                "resumePaused",
                                "accountEnable",
                                "accountStatus",
                                "members",
                                "limits",
                            ],
                        )
                        data["capabilities"]["features"].update(
                            maintenance=False, administrators=False, lifecycle=False
                        )
                        if mode == "directory-only":
                            data.pop("poolPermissions", None)
                            data["permissions"] = ["models"]
                    if mode == "standalone":
                        data["capabilities"] = {"standalone": True}
                for pool in data.get("pools", []):
                    pool["name"] = names[pool["slug"]]
                if path.endswith(("/keys", "/keys/limits")):
                    # Directory and limits must refer to the same pool configuration.
                    assert data["pool"] == query["pool"][0]
                    data["configVersion"] = f"{int(data['pool']):064x}"
                if path.endswith("/keys"):
                    data["templateVersion"] = template(data["pool"], {})["templateVersion"]
                    # A managed portal leaves operator-provided names verbatim.
                    for person in [*data["keys"], *data["members"]]:
                        person["fullname"] = "Example " + person["alias"]
                    if view == ["members"]:
                        del data["keys"]
                    elif view == ["directory"]:
                        linked = {key.get("memberId") for key in data["keys"]}
                        data["members"] = [p for p in data["members"] if p["memberId"] in linked]
                        data["view"] = "directory"
                if path.endswith("/keys/limits"):
                    for row in data["keys"]:
                        row.update(
                            state="syncing",
                            version="b" * 64,
                            policy=dict(enabled=None),
                            usage={},
                            concurrencyLimit=None,
                        )
                    # One unrelated balance is unreadable. The plugin still
                    # serves verified rows for the other members of this pool.
                    data.update(
                        ok=False,
                        available=False,
                        currency="USD",
                        pluginHealth={"available": True, "usdBudgets": True},
                    )
                    data["keys"].append(dict(keyId="f" * 18, state="unavailable", version=None))
                if path.endswith("/status"):
                    if mode != "standalone":
                        from cpa_deck.managed.rankings import compact_status_rankings

                        compact_status_rankings(data, summary=True)
                        if query.get("noticePool") == ["8001"]:
                            data["publicSettings"] = dict(
                                pool="8001",
                                published=True,
                                version="a" * 32,
                                options={"status": True},
                            )
                    data["cliproxyStacks"] = [
                        pool for pool in data["cliproxyStacks"] if pool["publicSlug"] in names
                    ]
                    for stack in data["cliproxyStacks"]:
                        stack["name"] = names[stack["publicSlug"]]
                        stack["apiExternalUrl"] = (
                            f"https://api.example.com/api/{stack['publicSlug']}/v1"
                        )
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
                                stack["poolStatus"] = "limited"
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
                            elif stack["publicSlug"] == "ocean":
                                stack["quotaGuard"]["enabled"] = False
                            else:
                                # A stale endpoint for another pool is never copied.
                                stack["apiExternalUrl"] = "https://api.example.com/api/ocean/v1"
                                stack.update(emptyPool=True, quotaGuard=None, poolStatus="empty")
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
                            paused = quota["accounts"][0]
                            paused["secondary"] = dict(paused["secondary"], cachedOnly=True)
                            if stack.get("emptyPool"):
                                quota.update(
                                    accounts=[], windows=[], plans=[], capacity={}, codexAccounts=0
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
        page.goto(address + "/admin/?lang=zh")

        def open_accounts():
            open_upstream(page, "protection")
            expect(page.locator("#upstreamView .account-protection")).to_be_visible()

        expect(page.locator(".quota-heading [data-quota-guard]")).to_have_count(0)
        check_model_rows(page)
        check_admin_nav_spacing(page)
        open_accounts()
        toggle = page.locator("#upstreamView .account-protection").get_by_role("switch")
        expect(toggle).to_have_text("账号自动启停")
        expect(toggle).to_have_attribute("title", re.compile("Codex.*额度.*恢复"))
        expect(toggle).to_have_attribute("aria-describedby", "guard-description")
        expect(page.locator("#guard-description")).to_contain_text("Codex")
        layout_sample(page, "protection")
        page.set_viewport_size(dict(width=320, height=820))
        fits(page)
        assert toggle.evaluate("""button => {
          const root=button.closest('.account-protection').getBoundingClientRect();
          const row = button.getBoundingClientRect();
          return row.left >= root.left-1 && row.right <= root.right+1;
        }""")
        toggle.click()
        expect(page.locator("#modalTitle")).to_have_text("关闭账号自动启停")
        expect(page.locator("#quotaGuardForm")).to_contain_text("手动停用的账号保持停用")
        expect(page.locator("#quotaGuardForm [name=resume]")).not_to_be_checked()
        page.keyboard.press("Escape")
        expect(toggle).to_be_focused()
        leave_upstream(page)
        check_diagnostic_confirmation(page, diagnostic_requests, english=False)
        page.set_viewport_size(dict(width=360, height=820))
        page.goto(address + "/admin/?lang=en")
        expect(page.locator("#nativeBilling .nav-icon")).to_have_count(1)
        check_model_rows(page)
        check_admin_nav_spacing(page)
        expect(page.locator(".stack-row:visible .quota-capacity.warn")).to_contain_text(
            "Estimated availability · 0 of 2 accounts"
        )
        check_diagnostic_confirmation(page, diagnostic_requests, english=True)
        expect(page.locator(".stack-row:visible .stack-status.warn")).to_have_text(
            "Codex quota limited"
        )
        expect(page.locator("#nativeBilling")).to_have_attribute(
            "href", "/pool-native/demo/management.html#/plugin-pages/cpa-key-billing/0"
        )
        expect(page.locator("#publicConsole")).to_have_attribute(
            "href", "https://usage.example.com/demo/?lang=en"
        )
        expect(page.locator(".guard-notice:visible")).to_have_count(0)
        expect(page.locator("[data-pool-settings],[data-setting-link]")).to_have_count(0)
        endpoint = page.locator(".pool-endpoint:visible").first
        address_text = "https://api.example.com/api/demo/v1"
        expect(endpoint.locator("code")).to_have_text(address_text)
        copy_url = endpoint.get_by_role("button", name="Copy base URL")
        expect(copy_url).to_have_attribute("data-copy", address_text)
        page.evaluate(
            "Object.defineProperty(navigator, 'clipboard', {value: {writeText: text => window.copied = text}})"
        )
        copy_url.dblclick()
        assert page.evaluate("window.copied") == address_text
        open_accounts()
        expect(page.locator(".guard-notice:visible").first).to_contain_text("Auto-resume")
        switch = page.locator("#upstreamView .account-protection").get_by_role("switch")
        expect(switch).to_have_text("Auto-pause & resume")
        expect(switch).to_be_checked()
        switch.click()
        expect(page.locator("#quotaGuardForm")).to_be_visible()
        english_ui(page)
        page.keyboard.press("Escape")
        assert guard_calls == []
        leave_upstream(page)
        expect(copy_url).to_be_visible()
        open_accounts()
        switch.click()
        page.evaluate("poolById(workspacePool).quotaGuard.version = 'newer'")
        page.locator("#quotaGuardForm [type=submit]").click()
        expect(page.locator(".guard-result")).to_contain_text(
            "Auto-pause settings or account status changed"
        )
        assert guard_calls == []
        page.keyboard.press("Escape")
        page.evaluate("poolById(workspacePool).quotaGuard.version = 'sample'")
        open_accounts()
        for width in (320, 768, 1000, 1280, 360):
            page.set_viewport_size(dict(width=width, height=820))
            fits(page)
            expect(copy_url).to_have_count(0)
            expect(switch).to_be_visible()
            check_button_row(page, ".tool-tabs")
            layout_sample(page, "guard")
        switch.click()
        page.evaluate("workspaceNavigate('pools', 'ocean')")
        expect(page.locator("#quotaGuardForm")).to_have_count(0)
        expect(endpoint.locator("code")).to_have_text("https://api.example.com/api/ocean/v1")
        open_accounts()
        expect(switch).not_to_be_checked()
        page.locator("[data-guard-resume]:visible").click()
        expect(page.locator("#quotaGuardForm [name=resume]")).to_have_count(0)
        expect(page.locator("#quotaGuardForm [type=submit]")).to_be_visible()
        page.keyboard.press("Escape")
        page.evaluate("workspaceNavigate('pools', 'ridge')")
        expect(endpoint).to_have_count(0)
        open_accounts()
        expect(switch).to_have_count(0)
        expect(page.locator(".guard-notice:visible")).to_contain_text("unavailable")
        upstream_login(page)
        fits(page)
        page.evaluate("workspaceNavigate('pools', 'demo')")
        open_accounts()
        expect(switch).to_be_checked()
        assert guard_calls == []
        upstream_login(page).click()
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
        leave_upstream(page)
        service = page.locator(".service-details:visible").first
        service.locator(":scope > summary").click()
        parts = service.locator(".service-part")
        groups = [
            ("CPA", ["unit", "tcp", "api"]),
            (
                "Management and connection checks",
                ["api-guard", "websocket", "management-page", "management-guard"],
            ),
            ("Usage Keeper", ["keeper", "usage-page"]),
            ("Keeper → CPA", ["relay-unit", "relay-port"]),
        ]
        expect(parts).to_have_count(len(groups))
        for index, (title, labels) in enumerate(groups):
            part = parts.nth(index)
            expect(part.locator("summary > span:first-of-type")).to_have_text(title)
            expect(part.locator(".map-checks strong")).to_have_text(labels)
        parts.last.locator("summary").click()
        expect(service.locator(".relay-help")).to_be_visible()
        for width in (320, 390, 1280):
            page.set_viewport_size(dict(width=width, height=830))
            fits(page)
            check_controls(page)
            check_service_alignment(service)
            layout_sample(page, "service-checks")
        service.locator(":scope > summary").click()
        details = page.locator(".quota-account-details:visible").first
        details.locator("summary").click()
        expect(details).to_contain_text("7 days")
        check_controls(page)
        accounts = details.locator(".quota-account-row")
        expect(accounts.first).not_to_contain_text("5 hours")
        expect(accounts.first).to_contain_text("Cached reading")
        expect(accounts.first).to_contain_text("Unverified")
        # Older payloads can contain reset-only rows even when the site disables resets.
        assert page.evaluate("""() => {
          const stack = poolById(workspacePool);
          const saved = deckOptions;
          try {
            deckOptions = {...saved,features:{...saved.features,banked_reset:false}};
            const cached = {label:'cached',resetCredits:4,cached:true};
            const only = {label:'reset-only',nativeOnly:true};
            return !quotaAccountRows(stack,[cached]).includes('quota-account-credit') &&
              !renderQuotaAccounts(stack,{accounts:[only]});
          } finally { deckOptions=saved; }
        }""")
        expect(accounts.nth(1)).to_contain_text("5 hours")
        expect(accounts.nth(1)).not_to_contain_text("Cached reading")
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
        expect(page.locator(".reset-confirm")).to_contain_text("does not directly enable")
        english_ui(page)
        page.locator("#reset-choice").select_option("1")
        page.locator("#reset-apply").click()
        expect(page.locator(".guard-result")).to_contain_text("One banked reset was used")
        expect(page.locator(".guard-result")).to_contain_text("does not directly enable")
        page.keyboard.press("Escape")
        page.goto(address + "/admin/?lang=en#maintenance")
        expect(page.locator("#maintenance-view")).to_be_visible()
        expect(page.locator(".maintenance-group")).to_have_count(5)
        expect(page.locator(".maintenance-row")).to_have_count(5)
        expect(page.locator(".maintenance-switch")).to_have_count(0)
        maintenance_tab(page, "schedule")
        clocks = page.locator(".maintenance-clock")
        expect(clocks).to_have_text(["03:30", "04:00:05", "04:30", "04:55"])
        expect(clocks.first).to_have_attribute("aria-label", "Daily at 03:30 UTC")
        deck = page.locator('[data-target="deck-all"]')
        deck_switch = deck.locator('[data-deck-policy="check"]')
        install = deck.locator('[data-deck-policy="install"]')
        expect(deck_switch).to_be_visible()
        expect(deck_switch).not_to_be_checked()
        expect(install).not_to_be_checked()
        expect(install).to_be_disabled()
        automatic_issue = "busy"
        page.locator("#refreshBtn").click()
        expect(deck).to_contain_text("Automatic installation is still enabled")
        expect(deck_switch).to_be_checked()
        expect(install).to_be_checked()
        expect(install).to_be_disabled()
        deck.locator(".maintenance-toggle").click()
        expect(deck.locator(".maintenance-info")).to_contain_text(
            "Previous successful scheduled run"
        )
        automatic_issue = "review"
        page.locator("#refreshBtn").click()
        expect(deck).to_contain_text("Deck auto-update paused")
        expect(deck.locator(".maintenance-info")).to_contain_text("Interrupted")
        expect(deck.locator(".maintenance-info")).to_contain_text("Started at")
        expect(deck.locator(".maintenance-info")).not_to_contain_text("8s")
        expect(deck).not_to_contain_text("Automatic installation is still enabled")
        expect(deck_switch).to_have_count(0)
        expect(install).to_have_count(0)
        expect(deck.locator(".maintenance-info")).to_contain_text(
            "Previous successful scheduled run"
        )
        deck.locator(".maintenance-toggle").click()
        automatic_issue = ""
        page.locator("#refreshBtn").click()
        expect(deck).not_to_contain_text("Previous successful scheduled run")
        deck_switch.click()
        expect(page.locator("#maintenance-impact")).to_contain_text("05:00 UTC")
        page.locator("#maintenance-cancel").click()
        expect(deck_switch).not_to_be_checked()
        expect(install).to_be_disabled()
        assert not deck_updates
        expect(page.locator(".maintenance-more:visible")).to_have_count(0)
        expect(
            page.locator('[data-target="billing-all"] [data-maintenance="enable_daily"]')
        ).to_have_count(0)
        keeper = page.locator('[data-target="keeper-all"]')
        maintenance_tab(page, "backup")
        expect(page.locator('[data-target="prices-all"]')).to_have_count(0)
        expect(deck.locator('[data-maintenance="rollback"]')).to_have_count(0)
        expect(deck.locator(".maintenance-toggle")).to_have_text("Guide")
        deck.locator(".maintenance-toggle").click()
        expect(deck.locator(".maintenance-more")).to_contain_text("docs/UPGRADE_EN.md")
        expect(deck.locator(".maintenance-more")).to_contain_text("budget cycles")
        deck.locator(".maintenance-toggle").click()
        keeper.locator(".maintenance-toggle").click()
        expect(keeper.locator(".maintenance-members li")).to_have_count(3)
        expect(keeper.locator(".maintenance-members li").nth(1)).to_contain_text("Rollback blocked")
        expect(keeper.locator(".maintenance-members li").first).to_contain_text(
            "No direct rollback"
        )
        expect(keeper.locator(".maintenance-members li").nth(1)).not_to_contain_text("schema")
        expect(keeper.locator(".maintenance-members li").last).to_contain_text("Database schema")
        expect(keeper.locator(".maintenance-members li").last).to_contain_text("Rollback check")
        expect(keeper.locator(".maintenance-members li").nth(1)).to_contain_text(
            "Reverified and reused"
        )
        expect(keeper.locator(".maintenance-issue")).to_have_count(0)
        expect(keeper.locator('[data-maintenance="backup"]')).to_be_enabled()
        expect(keeper.locator('[data-maintenance="rollback"]')).to_be_disabled()
        billing = page.locator('[data-target="billing-all"]')
        billing.locator(".maintenance-toggle").click()
        expect(billing.locator(".maintenance-info")).to_contain_text("No common rollback version")
        expect(billing.locator(".maintenance-members li").first).to_contain_text("v1.9")
        expect(billing.locator(".maintenance-members li").last).to_contain_text("v1.8")
        stopped = billing.locator(".maintenance-members li").filter(has_text="Auto-update paused")
        expect(stopped).to_have_count(1)
        expect(stopped).to_contain_text("Ocean")
        expect(stopped).to_contain_text("Upgrade not fully confirmed")
        expect(billing.locator('[data-maintenance="rollback"]')).to_be_disabled()
        maintenance_tab(page, "schedule")
        billing.locator(".maintenance-toggle").click()
        expect(billing.locator(".maintenance-info")).to_contain_text("Next backup")
        keeper.locator('[data-maintenance="disable_daily"]').click()
        expect(page.locator("#maintenance-target")).to_contain_text("Spruce, Ocean, Ridge")
        page.keyboard.press("Escape")
        maintenance_tab(page, "updates")
        keeper.locator('[data-maintenance="check"]').click()
        with page.expect_response(
            lambda res: res.request.method == "GET"
            and urlsplit(res.url).path == "/ops-api/maintenance"
        ):
            page.locator("#maintenance-confirm").click()
        note = page.locator("#maintenance-status")
        expect(note).to_contain_text("Result unconfirmed")
        expect(note).not_to_contain_text("Completed")
        expect(note).not_to_contain_text("test")
        page.evaluate("workspaceNavigate('guide',null,false)")
        page.evaluate("workspaceNavigate('maintenance',null,false)")
        expect(keeper).to_be_visible()
        expect(note).to_contain_text("Result unconfirmed")
        expect(note).not_to_contain_text("Completed")
        # No new confirmation can displace the outstanding receipt. Inspecting
        # details and reading the dashboard remain available after navigation.
        expect(keeper.locator('[data-maintenance="check"]')).to_be_disabled()
        maintenance_tab(page, "schedule")
        expect(page.locator("#maintenance-clock-edit")).to_be_disabled()
        maintenance_tab(page, "backup")
        keeper.locator(".maintenance-toggle").click()
        expect(keeper.locator('[data-maintenance="backup"]')).to_be_disabled()
        expect(note.get_by_role("button")).to_be_enabled()
        confirmed = True
        page.locator("#refreshBtn").click()
        expect(note).to_contain_text("Completed")
        expect(note.get_by_role("button")).to_have_count(0)
        expect(keeper.locator('[data-maintenance="backup"]')).to_be_enabled()
        maintenance_tab(page, "updates")
        expect(keeper.locator('[data-maintenance="check"]')).to_be_enabled()
        assert checks == ["preview", "apply"]

        def change_policy():
            maintenance_tab(page, "schedule")
            keeper.locator('[data-maintenance="disable_daily"]').click()
            page.locator("#maintenance-confirm").click()

        change_policy()
        expect(note).to_contain_text("Submitting")
        page.evaluate("workspaceNavigate('guide',null,false)")
        page.evaluate("workspaceNavigate('maintenance',null,false)")
        expect(keeper.locator('[data-maintenance="check"]')).to_be_disabled()
        expect(note.get_by_role("button")).to_have_count(0)
        policies[0].fulfill(json=dict(ok=True))
        expect(note).to_contain_text("Check the current settings")
        expect(note).not_to_contain_text("Completed")
        note.get_by_role("button").click()
        expect(keeper.locator('[data-maintenance="check"]')).to_be_enabled()
        assert len(policies) == 1
        change_policy()
        expect(note).to_contain_text("Submitting")
        page.evaluate("workspaceNavigate('guide',null,false)")
        page.evaluate("workspaceNavigate('maintenance',null,false)")
        expect(keeper.locator('[data-maintenance="check"]')).to_be_disabled()
        policies[1].fulfill(status=409, json=dict(ok=False, error="changed"))
        expect(note).to_contain_text("State changed")
        expect(note).not_to_contain_text("Completed")
        assert errors.count("error") <= 1
        assert [e for e in errors if e != "error"] == [(409, "/ops-api/maintenance")]
        errors.clear()

        change_policy()
        expect(note).to_contain_text("Submitting")
        page.evaluate("workspaceNavigate('guide',null,false)")
        with page.expect_request(
            lambda req: req.method == "GET" and urlsplit(req.url).path == "/ops-api/maintenance"
        ):
            page.evaluate("workspaceNavigate('maintenance',null,false)")
        with page.expect_response(
            lambda res: res.request.method == "POST"
            and urlsplit(res.url).path == "/ops-api/maintenance"
        ):
            policies[2].fulfill(json=dict(ok=True, changed=True))
        assert len(delayed) == 1
        reads = len(maintenance_reads)
        delayed[0][0].fulfill(json=delayed[0][1])
        expect(note).to_contain_text("Saved")
        expect(note).not_to_contain_text("Completed")
        assert len(policies) == 3 and len(maintenance_reads) == reads + 1
        # A request timeout is ambiguous even when the proxy returned a 4xx.
        change_policy()
        expect(note).to_contain_text("Submitting")
        policies[3].fulfill(status=408, json=dict(ok=False))
        expect(note).to_contain_text("Result unconfirmed")
        maintenance_tab(page, "updates")
        expect(keeper.locator('[data-maintenance="check"]')).to_be_disabled()
        page.locator("#refreshBtn").click()
        expect(note).to_contain_text("Check the current settings")
        expect(note.get_by_role("button")).to_be_enabled()
        note.get_by_role("button").click()
        expect(keeper.locator('[data-maintenance="check"]')).to_be_enabled()
        assert len(policies) == 4
        assert [e for e in errors if e != "error"] == [(408, "/ops-api/maintenance")]
        errors.clear()
        price = page.locator('[data-target="prices-all"]')
        expect(price.locator(".maintenance-issue")).to_have_count(0)
        price.locator(".maintenance-toggle").click()
        expect(price.locator(".maintenance-members li")).to_have_count(3)
        expect(price.locator(".maintenance-more")).to_contain_text("7 / 8")
        expect(price.locator(".maintenance-info")).to_contain_text("Last scheduled run")
        expect(price.locator(".maintenance-info")).to_contain_text("3s")
        expect(price.locator(".maintenance-more")).to_contain_text("Unpriced and blocked: 1")
        english_ui(page)
        fits(page)
        price.locator('[data-maintenance="refresh"]').click()
        expect(page.locator("#maintenance-impact")).to_contain_text(
            "Custom prices and past charges stay unchanged"
        )
        page.locator("#maintenance-cancel").click()
        price.locator(".maintenance-toggle").click()
        maintenance_tab(page, "schedule")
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
        expect(page.locator(".maintenance-progress")).to_contain_text("Completed 3/4")
        expect(page.locator(".maintenance-progress")).to_contain_text("1 failed")
        stale_offer = True
        page.locator("#refreshBtn").click()
        expect(page.locator("#maintenance-status")).to_contain_text("Check for updates again")
        expect(page.locator(".maintenance-progress")).to_contain_text("1 skipped")
        expect(page.locator(".maintenance-progress")).to_contain_text("Last task ended at")
        expect(page.locator(".maintenance-progress")).not_to_contain_text("early")
        maintenance_tab(page, "updates")
        expect(deck.locator('[data-maintenance="upgrade"]')).to_have_count(0)
        expect(deck.locator('[data-maintenance="check"]')).to_be_enabled()
        maintenance_tab(page, "schedule")
        expect(deck.locator(".maintenance-issue")).to_have_count(0)
        expect(deck.locator(".maintenance-plan")).to_contain_text("Manual")
        expect(deck_switch).not_to_be_checked()
        expect(install).to_be_disabled()
        expect(deck.locator(".maintenance-more")).not_to_contain_text("Next run")
        expect(deck_switch).to_be_disabled()
        deck.locator(".maintenance-adjust").click()
        expect(page.locator('[name="deck-hour"]')).to_be_focused()
        page.locator("#maintenance-cancel").click()
        assert len(schedule_edits) == 1
        deck.locator(".maintenance-toggle").click()
        expect(deck.locator(".maintenance-more")).to_contain_text("installer")
        deck.locator(".maintenance-toggle").click()
        expect(price.locator(".maintenance-version")).to_have_text("Skipped")
        expect(price.locator(".maintenance-issue")).to_have_count(0)
        price.locator(".maintenance-toggle").click()
        expect(price.locator(".maintenance-more")).to_contain_text("held the lock")
        expect(price.locator(".maintenance-more")).to_contain_text("Last verified catalog")
        fits(page)
        price.locator(".maintenance-toggle").click()
        maintenance_tab(page, "updates")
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
        expect(deck).to_contain_text("Task started on v" + __version__)
        # The schedule is now in Paris. These entries used to stay at the static site clock.
        prices = page.locator('[data-target="prices-all"]')
        expect(prices.locator(".maintenance-time")).to_contain_text("01:00")
        expect(prices.locator(".maintenance-info")).to_contain_text("01:00")
        maintenance_tab(page, "schedule")
        expect(deck_switch).to_be_checked()
        expect(install).not_to_be_checked()
        expect(install).to_be_enabled()
        deck_switch.click()
        expect(page.locator("#maintenance-title")).to_have_text("Switch to manual · CPA Deck")
        page.locator("#maintenance-cancel").click()
        panel = page.locator('[data-target="cpa-all"]')
        expect(panel.locator(".maintenance-clock")).to_have_attribute(
            "aria-label", "Daily at 03:40 Europe/Paris"
        )
        panel.locator(".maintenance-toggle").click()
        expect(panel.locator(".maintenance-info")).to_contain_text("12s")
        expect(panel.locator(".maintenance-info")).to_contain_text("Rollback requested")
        expect(panel.locator(".maintenance-info")).to_contain_text("Next backup")
        expect(
            page.get_by_text("Update check failed. Separate backup completed.", exact=False).first
        ).to_be_visible()
        panel.locator('[data-maintenance="enable_daily"]').click()
        expect(page.locator("#maintenance-dialog")).to_contain_text("Check daily")
        page.locator("#maintenance-cancel").click()
        expect(panel.locator('[data-maintenance="disable_backup"]')).to_be_visible()
        maintenance_tab(page, "backup")
        panel.locator(".maintenance-toggle").click()
        expect(panel.locator('[data-maintenance="rollback"]')).to_be_disabled()
        expect(panel.locator(".maintenance-info")).to_contain_text("Reverified and reused")
        expect(panel.locator(".maintenance-info")).to_contain_text("No direct rollback")
        maintenance_tab(page, "updates")
        panel.locator('[data-maintenance="upgrade"]').click()
        expect(page.locator("#maintenance-dialog")).to_contain_text("1.1")
        english_ui(page)
        page.locator("#maintenance-cancel").click()
        english_ui(page)
        maintenance_tab(page, "schedule")
        complete_window = True
        page.locator("#refreshBtn").click()
        progress = page.locator(".maintenance-progress")
        expect(progress).to_contain_text("Completed 4/4")
        expect(progress).to_contain_text("12m 34s early")
        expect(progress).to_contain_text("No updates for CLIProxyAPI / Usage Keeper")
        expect(progress).to_contain_text("Deck Update available")
        maintenance_tab(page, "backup")
        panel.locator(".maintenance-toggle").click()
        expect(panel.locator('[data-maintenance="rollback"]')).to_be_disabled()
        panel.locator('[data-maintenance="verify"]').click()
        expect(page.locator("#maintenance-target")).to_contain_text("0.9")
        expect(page.locator("#maintenance-impact")).to_contain_text("in isolation")
        page.locator("#maintenance-cancel").click()
        panel.locator(".restore-picker select").select_option("0.8")
        expect(panel.locator(".restore-facts")).to_contain_text("Compatibility verified")
        expect(panel.locator('[data-maintenance="rollback"]')).to_be_enabled()
        keeper.locator(".maintenance-toggle").click()
        expect(keeper.locator(".maintenance-info")).to_contain_text("No common rollback version")
        members = keeper.locator(".maintenance-members li")
        expect(members.first).to_contain_text("Latest restore point · v1.9")
        expect(members.nth(1)).to_contain_text("Rollback blocked")
        expect(members.last).to_contain_text("Database schema")
        expect(keeper.locator(".restore-picker")).to_contain_text("No previous release")
        expect(keeper.locator(".restore-picker :is(select,button)")).to_have_count(0)
        page.locator("#maintenance-history").click()
        drawer = page.locator("#maintenance-records")
        expect(drawer).to_be_visible()
        drawer.get_by_label("Component", exact=True).select_option("keeper")
        expect(drawer.locator("li")).to_have_count(1)
        expect(drawer.locator("li")).to_contain_text("Ocean")
        english_ui(page)
        fits(page)
        page.keyboard.press("Escape")
        for width in (320, 390, 480, 600, 820, 1180, 1280, 1440):
            page.set_viewport_size(dict(width=width, height=840))
            maintenance_tab(page, "backup")
            fits(page)
            maintenance_tab(page, "schedule")
            fits(page)
            assert page.locator(".maintenance-mode").evaluate_all("""modes => {
              const switches = modes.flatMap(mode => [...mode.querySelectorAll('[role=switch]')]);
              const rect = node => node.getBoundingClientRect();
              return switches.length >= 5 && switches.every(button => {
                const dot = rect(button.querySelector('i'));
                return Math.abs(rect(button).right - dot.right) < 1 &&
                  Math.abs(dot.height - rect(switches[0].querySelector('i')).height) < 1 &&
                  button.scrollWidth <= button.clientWidth + 1;
              });
            }"""), width
            if page.locator("#maintenance-list").evaluate("el=>el.clientWidth") > 690:
                for selector in (".maintenance-mode", ".maintenance-when"):
                    starts = page.locator(".maintenance-main " + selector).evaluate_all(
                        "els=>els.map(el=>el.getBoundingClientRect().left)"
                    )
                    assert len(starts) == 5 and max(starts) - min(starts) < 1, (width, selector)
            maintenance_tab(page, "updates")
            fits(page)
            buttons = panel.locator(".maintenance-main > .admin-actions .btn")
            tops = buttons.evaluate_all("els=>els.map(el=>el.getBoundingClientRect().top)")
            assert len(tops) == 3 and max(tops) - min(tops) < 1, (width, tops)
            if page.locator("#maintenance-list").evaluate("el=>el.clientWidth") > 690:
                for selector in (
                    ".maintenance-name",
                    '[data-maintenance="check"]',
                    ".maintenance-toggle",
                ):
                    starts = page.locator(".maintenance-main " + selector).evaluate_all(
                        "els=>els.map(el=>el.getBoundingClientRect().left)"
                    )
                    expected = 4 if "check" in selector else 5
                    assert len(starts) == expected and max(starts) - min(starts) < 1, (
                        width,
                        selector,
                        starts,
                    )
        page.set_viewport_size(dict(width=360, height=820))
        page.goto(address + "/admin/?lang=en#members")
        page.locator(".member-person summary").first.click()
        expect(page.locator(".member-key-budget:visible").first).to_contain_text(
            "Waiting for Billing sync"
        )
        check_key_columns(page)
        assert page.evaluate("""() => {
          const limit = document.querySelector('details[open] [data-key-limit-pool]');
          const pool = limit.dataset.keyLimitPool;
          const unknown = budgetRecord(pool, 'f'.repeat(18));
          return unknown?.state === 'unavailable' && !canEditLimit(pool, unknown);
        }""")
        page.locator("[data-member-key-budget]:visible").first.click()
        expect(page.locator("#keyBudgetForm [name=enabled]")).to_be_enabled()
        expect(page.locator("#budgetPanel")).not_to_contain_text("No limit")
        page.locator('[data-limit-view="concurrency"]').click()
        expect(page.locator("#concurrencyPanel")).to_contain_text("Wait for Billing to sync")
        expect(page.locator("#keyConcurrencyForm")).to_have_count(0)
        english_ui(page)
        page.keyboard.press("Escape")
        expect(page.locator("#modalBackdrop")).to_be_hidden()
        expect(page.locator(".member-person[open]")).to_have_count(1)
        close_member_inspector(page)
        page.goto(address + "/admin/?lang=en#host")
        expect(page.locator("#hostView")).to_be_visible()
        expect(page.locator("#alertList > .alert-row.bad")).to_have_count(1)
        expect(page.locator("#alertList .host-notes")).to_be_visible()
        expect(page.locator("#alertList .host-notes .alert-row")).to_be_hidden()
        for width in (360, 1280):
            page.set_viewport_size(dict(width=width, height=820))
            fits(page)
            layout_sample(page, "host")
        page.set_viewport_size(dict(width=360, height=820))
        page.locator("#alertList .host-notes summary").click()
        expect(page.locator("#alertList .host-notes .alert-row")).to_be_visible()
        check_service_action(page)
        english_ui(page)
        page.goto(address + "/admin/?lang=en#registry")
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
        with page.expect_request(
            lambda req: req.method == "POST" and urlsplit(req.url).path == "/ops-api/pools"
        ):
            page.locator("#registry-confirm").click()
        expect(page.locator("#registry-confirm")).to_be_disabled()
        page.evaluate("workspaceNavigate('guide',null,false)")
        page.evaluate("workspaceNavigate('registry',null,false)")
        status = page.locator("#registry-status")
        expect(status).to_contain_text("Submitting task")
        expect(page.locator('[data-edit-pool="demo"]')).to_be_disabled()
        expect(page.locator("#registry-add")).to_be_disabled()
        assert len(pool_apply) == 1
        pool_apply[0].fulfill(
            json=dict(ok=True, job=dict(pool_receipt, id="b" * 24, status="queued"))
        )
        expect(page.locator("#registry-dialog")).to_be_hidden()
        # A different edit of the same pool must not confirm this submission.
        expect(status).to_contain_text("Result unknown")
        expect(status).not_to_contain_text("Completed")
        page.evaluate("workspaceNavigate('guide',null,false)")
        page.evaluate("workspaceNavigate('registry',null,false)")
        expect(status).to_contain_text("Result unknown")
        pool_receipt.update(id="b" * 24, slug="ridge")
        page.locator("#refreshBtn").click()
        expect(status).to_contain_text("Result unknown")
        pool_receipt.update(slug="demo")
        page.locator("#refreshBtn").click()
        expect(status).to_contain_text("Completed")
        assert len(pool_edits) == 2
        mode = "scoped"
        page.goto(address + "/pools/demo/?lang=en")
        expect(page.locator("#maintenance-link")).to_be_hidden()
        upstream_login(page).click()
        with page.expect_response("**/codex/connect"):
            page.locator(".codex-connect form button[type=button]").click()
        assert codex_steps[-2:] == ["start", "cancel"]
        leave_upstream(page)
        expect(page.locator(".pool-endpoint:visible code")).to_have_text(address_text)
        open_accounts()
        switch = page.locator(".guard-switch:visible").first
        switch.click()
        form = page.locator("#quotaGuardForm")
        form.locator("[name=resume]").check()
        english_ui(page)
        form.locator("[type=submit]").click()
        expect(form).to_be_hidden()
        assert guard_calls == [dict(action="disable-resume", expectedVersion="sample", pool="8001")]
        mode = "directory-only"
        page.goto(address + "/pools/demo/?lang=en")
        open_upstream(page, "accounts")
        expect(page.locator("[data-codex-pool]")).to_have_count(0)
        leave_upstream(page)
        assert codex_steps[-2:] == ["start", "cancel"]
        mode = "standalone"
        page.goto(address + "/pools/demo/?lang=en&fresh=1")
        scoped = page.locator(".quota-account-details:visible").first
        scoped.locator("summary").click()
        expect(page.locator(".guard-switch")).to_have_count(0)
        expect(page.locator("#upstreamShortcut[hidden]")).to_have_count(1)
        expect(page.locator("[data-codex-pool]")).to_have_count(0)
        expect(page.locator("#maintenance-link")).to_be_hidden()
        scoped.locator(".native-only .account-reset").click()
        expect(page.locator("#reset-choice")).to_be_visible()
        expect(page.locator(".reset-confirm")).not_to_contain_text("does not directly enable")
        english_ui(page)
        page.locator("#reset-cancel").click()
        mode = "global"
        inspect_quick_start(page, address, save, False)
        mode = "scoped"
        inspect_quick_start(page, address, save, True)
        mode = "global"
        inspect_pool_headings(page, address, names)
        page.close()
        assert not errors, errors
        print("Managed export, profile, pool tools and account auto-pause/resume OK", flush=True)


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


def connect_codex(page, server, english, errors, *, issue):
    """Use Deck's callback form and native client, with a local CPA peer only."""
    from tests.test_codex_login import CALLBACK, REDIRECT, STATE
    from tests.test_journeys import authorize_account

    server.cpa.oauth = authorize_account
    upstream_login(page).click()
    form = page.locator(".codex-connect")
    expect(form.locator("a")).to_have_attribute("rel", "noopener noreferrer")
    field = form.locator("input")
    submit = form.locator('button[type="submit"]')
    assert not errors, errors
    field.fill(CALLBACK + "&extra=" + "a" * 8192)
    submit.click()
    expect(form.get_by_role("alert")).to_contain_text("too long" if english else "地址过长")
    expect(field).to_have_value("")
    assert not errors, errors
    for url, label in (
        (REDIRECT + "?code=example", ("缺少 code", "Missing code")),
        (CALLBACK.replace(STATE, "other"), ("另一次登录", "different sign-in")),
        (CALLBACK + "&code=again", ("参数重复", "Duplicate callback")),
        (CALLBACK + "&error_description=private text", ("授权未完成", "Authorization did not")),
        (CALLBACK.replace("1455", "1555"), ("本机地址", "local URL")),
        (CALLBACK.replace("example", "%ZZ"), ("格式有误", "Invalid callback")),
    ):
        field.fill(url)
        submit.click()
        expect(form.get_by_role("alert")).to_contain_text(label[int(english)])
        expect(field).to_have_value("")
        expect(field).to_be_focused()
        expect(submit).to_be_enabled()
        expect(form).not_to_contain_text("private text")
        fits(page)
    assert [e for e in errors if e != "error"] == [(400, "/ops-pool-api/spruce/codex/connect")] * 6
    errors.clear()
    assert [verb for verb, path in server.cpa.trace if "/oauth/" in path] == ["GET"]
    pasted = CALLBACK.replace("offline_access", "openid profile email offline_access")
    if english:
        pasted = pasted.removeprefix("http://").replace("&", "&amp;") + "#"
    field.fill(pasted)
    submit.click()
    expect(form).to_contain_text("Account linked" if english else "账号已添加")
    expect(form.locator("input")).to_have_count(0)
    assert STATE not in page.content() + page.evaluate(
        "JSON.stringify([localStorage,sessionStorage])"
    )
    assert [verb for verb, path in server.cpa.trace if "/oauth/" in path] == ["GET", "POST", "GET"]
    next_step = form.get_by_role("button", name="Issue a key" if english else "去发 Key")
    if issue:
        next_step.click()
        expect(page.locator("#createCpaKey")).to_be_enabled()
    else:
        expect(next_step).to_have_count(0)
        page.keyboard.press("Escape")


def inspect_sign_in_recovery(browser):
    """No secrets or external calls. Lose the form and race it against an explicit cancel."""
    from tests.test_codex_login import CALLBACK, STATE
    from tests.test_journeys import authorize_account

    path = "/ops-pool-api/spruce/codex/connect"
    for late in (False, True):
        errors, forms = [], []
        with site(codex_login=True) as server:
            server.grant()
            server.cpa.oauth = authorize_account
            tab = authenticated(browser, server, MEMBER, 320, errors)

            def intercept(route):
                payload = route.request.post_data_json
                if payload["phase"] == "callback":
                    forms.append(payload)
                    route.fulfill(status=200, content_type="application/json", body="{")
                    return
                if late and payload["phase"] == "cancel":
                    assert server.data(path, MEMBER, forms[0])["loginStatus"] == "pending"
                route.fallback()

            tab.route("**" + path, intercept)
            tab.goto(ORIGIN + "/pools/spruce/?lang=en")
            upstream_login(tab).click()
            form = tab.locator(".codex-connect")
            form.locator("input").fill(CALLBACK)
            form.locator("[type=submit]").click()
            expect(form).to_contain_text("has not received the callback")
            form.get_by_role("button", name="Check sign-in status").click()
            expect(form).to_contain_text("has not received the callback")
            assert STATE not in tab.content() + tab.evaluate("JSON.stringify(sessionStorage)")
            fits(tab)
            form.get_by_role("button", name="Cancel this sign-in").click()
            if late:
                expect(form).to_contain_text("Account linked")
                assert [e for e in errors if e != "error"] == [(409, path)]
                expected = ["GET", "POST", "GET"]
            else:
                expect(form).to_contain_text("Sign-in cancelled")
                form.get_by_role("button", name="Sign in again").click()
                expect(form.locator("input")).to_have_value("")
                assert not errors, errors
                expected = ["GET", "DELETE", "GET"]
            assert len(forms) == 1
            assert [verb for verb, url in server.cpa.trace if "/oauth/" in url] == expected
            tab.close()
    print("Interrupted sign-in, explicit cancellation and late delivery OK", flush=True)


def inspect_member_directory(browser):
    errors = []
    with site() as server:
        # A failed read in one pool must not disable an unrelated pool.
        failed = set()
        reads = []

        def directory(route):
            pool = parse_qs(urlsplit(route.request.url).query)["pool"][0]
            reads.append(pool)
            if pool in failed:
                route.fulfill(json={"ok": False})
            else:
                route.fallback()

        page = authenticated(browser, server, OWNER, 1280, errors)
        page.route("**/ops-api/keys?*", directory)
        page.goto(ORIGIN + "/admin/?lang=en#members")
        status = page.locator("#peerStatus")
        workspace = page.locator("#workspacePool")
        selected = workspace
        expect(page.locator("#peerPoolFilter")).to_have_count(0)
        create = page.locator("#createCpaKey")
        retry = page.locator("[data-member-directory-refresh]")
        expect(status).to_have_text("1 member · 1 key")
        expect(selected).to_have_value("spruce")
        expect(page.locator("#navPool")).to_have_text("Spruce")
        assert reads == [server.a.number], reads
        selected.select_option("ocean")
        expect(workspace).to_have_value("ocean")
        expect(page.locator("#nativeKeeper")).to_have_attribute(
            "href", "https://metrics.example.com/"
        )
        expect(page.locator("#nativeBilling")).to_be_hidden()
        expect(create).to_be_hidden()
        workspace.select_option("spruce")
        expect(selected).to_have_value("spruce")
        expect(page.locator("#nativeBilling")).to_have_attribute("href", BILLING_LINK)
        failed.add(str(server.b.number))
        expect(status).to_have_text("1 member · 1 key")
        expect(create).to_be_enabled()
        assert reads == [server.a.number, server.b.number, server.a.number], reads
        reads.clear()
        # Only a visible pool needs fresh data. Another pool may be offline.
        page.click("#refreshBtn")
        expect(create).to_be_enabled()
        expect(status).to_have_text("1 member · 1 key")
        expect(retry).to_have_count(0)
        assert reads == [server.a.number], reads
        reads.clear()
        selected.select_option("ocean")
        expect(retry).to_be_visible()
        assert reads == [server.b.number], reads
        expect(page.locator("#navPool")).to_have_text("Ocean")
        expect(status).to_have_text("Could not load members")
        failed.clear()
        reads.clear()
        retry.click()
        expect(status).to_have_text("1 member · 1 key")
        expect(retry).to_have_count(0)
        assert reads == [server.b.number], reads
        selected.select_option("spruce")
        check_member_toolbar(page, 3)
        page.click("#createCpaKey")
        form = page.locator("#keyCreateForm")
        # The only key has no member. It can be linked, never offered as
        # an existing member for issuing a second key.
        expect(form.locator("select[name=memberChoice]")).to_have_count(0)
        expect(form.locator("[name=memberChoice]")).to_have_value("new")
        expect(form.locator("[name=alias]")).to_be_visible()
        form.locator("[name=alias]").fill("   ")
        form.locator("[name=fullname]").fill("Sample User")
        form.locator("[type=submit]").click()
        expect(form.locator("[name=alias]")).to_be_focused()
        form.locator("[name=alias]").fill("Cedar")
        previous = server.directory()["configVersion"]
        server.cpa.keys.append("sample-from-native-panel")
        page.evaluate("loadKeyDirectory(true)")
        assert previous != server.directory()["configVersion"]
        expect(form.locator("[name=alias]")).to_have_value("Cedar")
        expect(form.locator("[name=fullname]")).to_have_value("Sample User")
        expect(form.locator("[type=submit]")).to_be_enabled()
        attempts = []

        def record_attempt(route):
            body = route.request.post_data_json
            attempts.append(body["configVersion"])
            result = server.request("/ops-api/keys/create", body=body)
            assert result.status_code == 409 and result.json()["code"] == "changed"
            route.fulfill(json=result.json())

        page.route("**/ops-api/keys/create", record_attempt, times=1)
        form.locator("[type=submit]").click()
        expect(page.locator("#modalBody .operation-wait")).to_be_visible()
        expect(page.locator("#modalClose")).to_be_enabled()
        assert attempts == [previous]
        assert len(server.cpa.keys) == 2
        page.click("#modalClose")
        expect(create).to_be_enabled()
        reads.clear()
        server.cpa.keys.append("another-native-panel-key")
        page.evaluate("""async () => {
            lastPayload.cliproxyStacks.find(s=>s.publicSlug==='spruce').apiKeyCount=3;
            window.refreshMemberUsage();
            await directoryPromise;
            window.refreshMemberUsage();
        }""")
        expect(status).to_have_text("3 members · 3 keys")
        assert reads == [server.a.number]
        server.cpa.omit_etag = True
        page.click("#refreshBtn")
        expect(retry).to_be_visible()
        expect(create).to_be_disabled()
        expect(page.locator("[data-member-key-delete]")).to_have_count(0)
        expect(status).to_have_text("3 members · 3 keys")
        server.cpa.omit_etag = False
        retry.click()
        expect(create).to_be_enabled()
        expect(retry).to_have_count(0)
        # A real write followed by failed Billing sync must hold only this pool.
        server.cpa.reject_sync = True
        create.click()
        expect(form.locator("[name=memberChoice]")).to_be_hidden()
        form.locator("[name=alias]").fill("Azalea")
        form.locator("[name=fullname]").fill("Example Name")
        form.locator("[type=submit]").click()
        pending = page.locator("#modalBody")
        expect(pending).to_contain_text("Changes are on hold")
        assert errors in (
            [(409, "/ops-api/keys/create"), "error"],
            [(409, "/ops-api/keys/create")],
        ), errors
        errors.clear()
        original = server.state.pending(server.a.id)
        assert original and len(server.cpa.keys) == 4
        pending.locator("[data-key-resume]").click()
        expect(pending).to_contain_text("Changes are on hold")
        expect(pending.locator("[data-key-resume]")).to_have_count(0)
        page.click("#modalClose")
        expect(create).to_be_disabled()
        expect(retry).to_be_visible()
        selected.select_option("ocean")
        expect(retry).to_have_count(0)
        selected.select_option("spruce")
        retry.click()
        expect(status).to_have_text("4 members · 4 keys")
        expect(create).to_be_disabled()
        expect(page.locator("[data-member-key-delete]")).to_have_count(0)
        first = page.locator(".member-person").first
        first.locator("summary").click()
        first.locator("[data-member-key-budget]").first.click()
        expect(page.locator("#budgetPanel")).to_contain_text("Changes are on hold")
        page.click('[data-limit-view="concurrency"]')
        expect(page.locator("#concurrencyPanel")).to_contain_text("Changes are on hold")
        page.click("#modalClose")
        page.click('[data-workspace-view="pools"]:visible')
        page.click(".operation-history:has(#operationEvents) > summary")
        history = page.locator(f'[data-check-operation="{original}"]')
        expect(history).to_be_visible()
        server.cpa.reject_sync = False
        server.cpa.sync(server.cpa.keys)
        server.state.resolve(original)
        reads.clear()
        history.click()
        expect(pending).to_contain_text("reviewed")
        page.click("#modalClose")
        page.click('[data-workspace-view="members"]:visible')
        expect(page.locator("#pendingKeyList [data-key-resume]")).to_have_count(0)
        expect(create).to_be_enabled()
        expect(retry).to_have_count(0)
        assert reads == [server.a.number]
        assert len(server.cpa.keys) == 4
        english_ui(page)
        page.close()
    assert not errors, errors
    print("Pool selection, partial failure, recovery and stale form protection OK", flush=True)


def inspect_limit_confirmation(browser):
    errors = []
    with site() as server:
        server.grant()
        link_demo_member(server)
        key = server.directory()["keys"][0]
        page = authenticated(browser, server, MEMBER, 390, errors)
        page.goto(ORIGIN + "/pools/spruce/?lang=en#members")
        page.click(".member-person summary")
        page.click("[data-member-key-budget]")
        page.click('[data-limit-view="concurrency"]')
        field = page.locator("#keyConcurrencyForm [name=concurrency]")
        field.fill("4")
        server.data(
            "/ops-api/members/update",
            body=dict(
                pool=server.a.number,
                requestId=rid(),
                memberId=key["memberId"],
                expectedVersion=key["version"],
                expectedProfile=edit_snapshot(key),
                alias="Holly",
                fullname="Renamed Member",
            ),
        )
        server.cpa.trace.clear()
        submit = page.locator("#keyConcurrencyForm [type=submit]")
        submit.click()
        panel = page.locator("#concurrencyPanel")
        expect(panel).to_contain_text("Members or keys changed")
        assert errors in (
            [(409, "/ops-pool-api/spruce/keys/limits"), "error"],
            [(409, "/ops-pool-api/spruce/keys/limits")],
        ), errors
        errors.clear()
        assert not any(method != "GET" for method, _ in server.cpa.trace)
        panel.locator("[data-budget-reload]").click()
        expect(page.locator("#modalSubtitle")).to_contain_text("HOLLY")
        expect(field).not_to_have_value("4")
        field.fill("4")
        submit.click()
        expect(page.locator("#modalClose")).to_be_enabled()
        expect(field).to_have_value("4")
        assert server.cpa.active[scope(server.cpa.keys[0])]["concurrency_limit"] == 4
        assert sum(method != "GET" for method, _ in server.cpa.trace) == 1
        page.close()
    assert not errors, errors
    print("Changed member, scoped limit reload and one confirmed write OK", flush=True)


def inspect_pending_access(browser):
    """Use a real browser and synthetic managed pending rows. Never resend a write."""
    with site() as server:
        server.grant()
        errors, posts, checks = [], [], []
        tab = authenticated(browser, server, MEMBER, 360, errors)
        tab.on(
            "request",
            lambda req: (
                posts.append(req.url)
                if req.method == "POST"
                else checks.append(req.url)
                if req.url.endswith("/ops-access")
                else None
            ),
        )
        tab.goto(ORIGIN + "/pools/spruce/?lang=en#members")
        tab.click(".member-person summary")
        expect(tab.locator("[data-key-limit-cell]")).to_contain_text("Unlimited concurrency")
        tab.evaluate("async () => { await load(); await load(); }")
        assert len(checks) == 1
        tab.evaluate(
            """() => {
              deckOptions = {managed:true,features:{billing:true,keys:true}};
              const pool = scopedPoolId;
              const key = memberKeyDirectory.get(scopedPoolSlug).keys[0];
              const meta = budgetRecord(pool, key.id);
              meta.label = 'CURRENT';
              key.alias = 'previous';
              operationGrants = ['concurrency'];
              const add = {kind:'create',requestId:newRequestId(),startedAt:100,
                payload:{pool,identity:'hidden-draft',note:''}};
              const remove = {kind:'delete',requestId:newRequestId(),startedAt:100,
                payload:{pool,keyId:key.id}};
              const change = {kind:'limits',requestId:newRequestId(),startedAt:100,
                payload:{pool,keyId:key.id,policy:{concurrency:4},expectedVersion:meta.version}};
              savePending(pendingKeyStorage,[add,remove]);
              savePending(pendingBudgetStorage,[change]);
              restorePendingManagementOperations();
              renderPendingKeyOperations();
              renderBudgetEditor(pool,key.id);
            }"""
        )
        pending = tab.locator("#pendingKeyList")
        expect(tab.locator("#modalSubtitle")).to_contain_text("CURRENT")
        expect(tab.locator("#modalSubtitle")).not_to_contain_text("PREVIOUS")
        tab.click("#modalClose")
        tab.evaluate("""async () => {
          operationGrants = [];
          const kid = budgetOperations[0].payload.keyId;
          renderBudgetEditor(scopedPoolId,kid);
          await openBudgetEditor(scopedPoolId,kid);
          renderPendingKeyOperations();
        }""")
        expect(tab.locator(".budget-editor")).to_have_count(0)
        expect(pending).to_contain_text("Ask the owner")
        expect(pending).not_to_contain_text("HIDDEN-DRAFT")
        expect(pending.locator(".pending-key-row")).to_have_count(3)
        expect(tab.locator("[data-budget-resume], [data-key-resume]")).to_have_count(0)
        assert tab.evaluate(
            """async () => {
              for (const item of keyOperations) await runKeyOperation(item);
              await runBudgetOperation(budgetOperations[0]);
              return [keyOperations.length, budgetOperations.length];
            }"""
        ) == [2, 1]
        for rights, keys, limits in (
            (["issue"], 1, 0),
            (["revoke"], 1, 0),
            (["limits"], 0, 0),
            (["concurrency"], 0, 1),
            (["issue", "revoke", "concurrency"], 2, 1),
        ):
            tab.evaluate("g => { operationGrants = g; renderPendingKeyOperations(); }", rights)
            expect(pending.locator("[data-key-resume]")).to_have_count(keys)
            expect(pending.locator("[data-budget-resume]")).to_have_count(limits)
            fits(tab)
        tab.evaluate("() => { deckOptions.features = {}; renderPendingKeyOperations(); }")
        expect(pending.locator("button")).to_have_count(0)
        tab.close()
        assert not posts and not errors, (posts, errors)
    print("Pending writes stay scoped and managed budgets show the current member OK", flush=True)


def inspect_lost_replies(browser):
    errors = []
    with site() as server:
        server.grant()
        page = authenticated(browser, server, MEMBER, 390, errors)
        page.add_init_script("Object.defineProperty(crypto, 'randomUUID', {value:undefined})")
        attempts = []

        def lose_reply(route):
            # Finish the real local mutation but truncate its response.
            path = urlsplit(route.request.url).path
            attempts.append(path.rsplit("/", 1)[1])
            if len(attempts) <= 2:
                server.data(path, MEMBER, route.request.post_data_json)
            route.fulfill(status=200, content_type="application/json", body="private-fragment")

        page.route("**/keys/create", lose_reply)
        page.route("**/keys/limits", lose_reply)
        page.goto(ORIGIN + "/pools/spruce/?lang=en#members")

        def receipt_fields(name):
            return page.evaluate(
                """name => {
              const key = (name === 'create' ? pendingKeyStorage : pendingBudgetStorage) + ':' + sessionActor;
              return JSON.parse(sessionStorage.getItem(key)).map(row => [row.action, Object.keys(row).sort()]);
            }""",
                name,
            )

        def issue(alias):
            page.click("#createCpaKey")
            expect(page.locator("#keyCreateForm [name=memberChoice]")).to_be_hidden()
            page.fill("#keyCreateForm [name=alias]", alias)
            page.fill("#keyCreateForm [name=fullname]", "Sample Member")
            page.click("#keyCreateForm [type=submit]")
            expect(page.locator("#modalClose")).to_be_enabled()
            expect(page.locator("#modalBody")).to_contain_text("Could not read the full response")
            assert "private-fragment" not in page.content()
            page.click("#modalClose")

        issue("Cedar")
        assert len(server.cpa.keys) == 2
        key = server.cpa.keys[-1]
        assert receipt_fields("create") == [
            ["create", ["action", "pool", "requestId", "startedAt"]]
        ]
        page.reload()
        page.click("[data-key-resume]")
        body = page.locator("#modalBody")
        expect(body).to_contain_text("receipt excludes the secret")
        expect(body).to_contain_text(key_id(key)[:6])
        assert key not in page.content()
        assert key not in page.evaluate("JSON.stringify([sessionStorage,localStorage])")
        page.click("#modalClose")
        expect(page.locator("[data-key-resume]")).to_have_count(0)
        member = page.locator(".member-person").filter(has_text="Cedar")
        member.locator("summary").click()
        member.locator("[data-member-key-budget]").click()
        page.click('[data-limit-view="concurrency"]')
        page.fill("#keyConcurrencyForm [name=concurrency]", "4")
        page.click("#keyConcurrencyForm [type=submit]")
        expect(page.locator("#modalBody [data-budget-resume]")).to_be_enabled()
        assert receipt_fields("limits") == [
            ["concurrency", ["action", "keyId", "pool", "requestId", "startedAt"]]
        ]
        page.reload()
        member.locator("summary").click()
        member.locator("[data-member-key-budget]").click()
        expect(page.locator("#concurrencyPanel")).to_be_visible()
        expect(page.locator("#keyConcurrencyForm [type=submit]")).to_be_disabled()
        page.click("#modalBody [data-budget-resume]")
        expect(body).to_contain_text("operation completed")
        assert server.cpa.active[scope(key)]["concurrency_limit"] == 4
        page.click("#modalClose")
        expect(page.locator("[data-budget-resume]")).to_have_count(0)
        close_member_inspector(page)
        issue("Iris")  # Never reached the service. A lookup must not deliver it.
        # Upgrade with a pending command in the previous actor-scoped format.
        page.evaluate("""() => {
          const key = pendingKeyStorage + ':' + sessionActor;
          const [receipt] = JSON.parse(sessionStorage.getItem(key));
          const draft = {kind:'create',requestId:receipt.requestId,startedAt:receipt.startedAt,
            payload:{pool:receipt.pool,memberMode:'new',alias:'Iris',fullname:'Sample Member'}};
          sessionStorage.setItem(key, JSON.stringify([draft]));
        }""")
        page.reload()
        page.click("[data-key-resume]")
        expect(body).to_contain_text("No matching record")
        page.click("[data-dismiss-receipt]")
        expect(page.locator("[data-key-resume]")).to_have_count(0)
        assert attempts == ["create", "limits", "create"]
        assert len(server.cpa.keys) == 2
        page.close()
        # A fresh browser has no saved request and cannot reuse the old session.
        page = authenticated(browser, server, MEMBER, 390, errors)
        page.goto(ORIGIN + "/pools/spruce/?lang=en#pools")
        page.click(".operation-history:has(#operationEvents) > summary")
        events = page.locator("#operationEvents")
        expect(events.locator("[data-check-operation]")).to_have_count(2)
        events.locator("article").filter(has_text="New key").locator(
            "[data-check-operation]"
        ).click()
        expect(page.locator("#modalBody")).to_contain_text("receipt excludes the secret")
        expect(page.locator("#modalBody")).to_contain_text(key_id(key)[:6])
        assert key not in page.content() and key not in page.evaluate(
            "JSON.stringify(sessionStorage)"
        )
        page.click("#modalClose")
        events.locator("article").filter(has_text="Update concurrency").locator(
            "[data-check-operation]"
        ).click()
        expect(page.locator("#modalBody")).to_contain_text("operation completed")
        assert len(server.cpa.keys) == 2
        page.close()
    assert not errors, errors
    print("Lost replies, fresh session history and no replay OK", flush=True)


def inspect_native_revisions(browser):
    """Carry the panel's observed config version across XHR and fetch writes."""
    page = browser.new_page(service_workers="block")
    config = "/pool-native/spruce/v8/management/config"
    provider = config + "/api-keys/openai-compatibility"
    first, second, explicit = ['"' + value * 64 + '"' for value in "abc"]
    tags, writes = iter((first, second, second)), []

    def serve(route):
        request = route.request
        path = urlsplit(request.url).path
        assert request.url.startswith(ORIGIN + "/")
        if path.endswith("/management.html"):
            route.fulfill(content_type="text/html", body="<!doctype html><title>Fixture</title>")
        elif request.method == "GET":
            assert path == config
            route.fulfill(headers={"ETag": next(tags)}, json={})
        else:
            tag = request.headers.get("if-match")
            writes.append((path, tag))
            route.fulfill(status=200 if tag == explicit else 412, json={})

    page.route("**/*", serve)
    page.goto(ORIGIN + "/pool-native/spruce/management.html")
    page.evaluate("""() => {
      for (const store of [localStorage, sessionStorage]) {
        store.setItem('cpa-native:ocean:example', 'other');
        store.setItem('example', 'outside');
      }
    }""")
    page.add_script_tag(path=ROOT / "cpa_deck/web/internal/portal-native-scope.js")
    assert page.evaluate("""() => [localStorage, sessionStorage].every(store => {
      if (store.length || store.getItem('example') !== null) return false;
      store.example = 'first';
      if (store.key(0) !== 'example' || store.getItem('example') !== 'first') return false;
      delete store.example;
      if (store.example !== undefined || store.length) return false;
      store.setItem('example','second');
      store.setItem('other','third');
      if (store.example !== 'second' || store.length !== 2) return false;
      store.clear();
      return !store.length && store.key(0) === null;
    })""")
    page.evaluate("""async () => {
      const root='/v8/management/config', scoped='/pool-native/spruce'+root;
      const group='/api-keys/openai-compatibility';
      function xhr(method,url,tag) {
        return new Promise((resolve, reject) => {
          const req = new XMLHttpRequest();
          req.open(method,url);
          if (tag) req.setRequestHeader('If-Match',tag);
          req.onload=()=>resolve(req.status);
          req.onerror=reject;
          req.send();
        });
      }
      await xhr('GET',new URL(scoped, location.origin));
      await fetch(root);
      await fetch(scoped+group,{method:'PUT'});
      await xhr('DELETE',new URL(scoped+group,location.origin));
      await fetch(scoped.replace('/spruce/','/ocean/')+group,{method:'PUT'});
      await xhr('PUT',root+group,'"'+ 'c'.repeat(64) +'"');
      await fetch(new Request(location.origin+root));
      await xhr('PUT',scoped+group);
    }""")
    assert writes == [
        (provider, first),
        (provider, first),
        (provider.replace("/spruce/", "/ocean/"), None),
        (provider, explicit),
        (provider, second),
    ]
    page.goto(ORIGIN + "/pool-native/ocean/management.html")
    assert page.evaluate("""() => [localStorage, sessionStorage].every(store =>
      store.length === 2 && store.example === 'outside' &&
      store.getItem('cpa-native:ocean:example') === 'other')""")
    page.close()
    print(
        "Official panel version, stale reads, explicit headers and pool boundaries OK", flush=True
    )


def check_security_link(page, english=False):
    """Capture the new tab on the local test transport, before any Access navigation."""
    link = page.locator(".portal-login-help")
    toggle = page.locator("#navToggle")
    if toggle.is_visible():
        toggle.click()
    expect(link).to_be_visible()
    expect(link).to_contain_text("Sign-in security" if english else "登录安全")
    expect(link).to_have_attribute("title", re.compile("Account → Account"))
    expect(link).to_have_attribute("target", "_blank")
    expect(link).to_have_attribute("rel", "noopener noreferrer")
    base = urlsplit(page.url)
    modern = base.path.startswith(("/pools/", "/admin/"))
    path = "/account/" if modern else "/ops-api/account-security"
    expect(link).to_have_attribute("href", path)
    url = base._replace(path=path, query="", fragment="").geturl()
    visits = []

    def stub(route):
        visits.append((route.request.url, route.request.headers.get("referer")))
        route.fulfill(status=200, body="<title>Account</title>", content_type="text/html")

    page.context.route("**" + path + "*", stub)
    try:
        with page.expect_popup() as pending:
            link.click()
        tab = pending.value
        tab.wait_for_load_state()
        assert tab.url == url and tab.evaluate("window.opener === null")
        assert visits == [(url, None)]
        tab.close()
    finally:
        page.context.unroute("**" + path + "*", stub)
    if toggle.is_visible() and toggle.get_attribute("aria-expanded") == "true":
        page.keyboard.press("Escape")


def inspect_personal_permissions(browser, save=False):
    """Pool-local grants on two already open pages and in the owner's editor."""
    from cpa_deck.permissions import ACTIONS, BASIC, DAILY, NO_DAILY, POOL_DEFAULTS, PRESETS
    from tests.test_issuance import LIMITS, change

    errors = []
    with site(codex_login=True) as server:
        change(server, LIMITS)
        server.grant([server.a.number], permissions=["issue"])
        server.data(
            "/ops-api/admins",
            body={
                "action": "Set",
                "email": MEMBER,
                "global": False,
                "pools": [server.a.number, server.b.number],
                "version": server.data("/ops-api/admins")["version"],
            },
        )
        standard = set(ACTIONS) - set(NO_DAILY)
        second_grants = list(server.state.access(MEMBER, server.b.id)[2])
        assert set(second_grants) == set(DAILY + BASIC)
        owner = authenticated(browser, server, OWNER, 390, errors)
        owner.goto(ORIGIN + "/admin/?lang=en#admins")
        owner.locator("#admin-list article").first.wait_for()
        expect(owner.locator("#admin-migration")).to_have_count(0)
        check_security_link(owner, english=True)
        editor = owner.locator("#admin-dialog")
        row = owner.locator("#admin-list article").filter(has_text=MEMBER)
        tabs = []
        for slug in ("spruce", "ocean"):
            tab = authenticated(browser, server, MEMBER, 390, errors)
            tab.goto(ORIGIN + f"/pools/{slug}/?lang=en#members")
            expect(tab.locator("#admin-dialog")).to_be_hidden()
            tabs.append(tab)
        first = tabs[0]
        first.click("#createCpaKey")
        expect(first.locator("#keyCreateForm")).to_be_visible()
        for grants in ([], ["issue"]):
            row.locator("button").first.click()
            expect(editor.locator("#permission-picker")).to_be_visible()
            expect(editor.locator("#pool-list input:checked")).to_have_count(2)
            tally = editor.locator("#permission-tally")
            delta = editor.locator("#permission-delta")
            expect(tally.locator("strong")).to_have_text(MEMBER)
            expect(delta).to_be_hidden()
            scope = editor.locator("#permission-pool")
            expect(scope).to_have_value(server.a.number)
            assigned = editor.locator("#pool-list input").last
            assigned.uncheck()
            expect(tally).to_contain_text("1 pool")
            expect(scope).to_be_hidden()
            expect(scope).to_have_value(server.a.number)
            expect(delta.locator("div")).to_be_visible()
            expect(delta).to_contain_text("Removed pools")
            assigned.check()
            expect(delta).to_be_hidden()
            expect(scope).to_be_visible()
            expect(scope).to_have_value(server.b.number)
            expect(editor.locator("[data-grant=resetCheck]")).to_be_checked()
            scope.select_option(server.a.number)
            expect(editor.locator("[data-grant=resetCheck]")).not_to_be_checked()
            expect(editor.locator("#permission-options [role=switch]")).to_have_count(0)
            expect(editor.locator("[data-plan=custom]")).to_have_count(0)
            actions = editor.locator("[data-grant]")
            expect(actions).to_have_count(len(standard))
            expect(editor.locator("#permission-picker")).not_to_contain_text("Keeper")
            issue = editor.locator("[data-grant=issue]")
            help_button = editor.locator("[aria-controls=grant-help-issue]")
            help_button.press("Enter")
            expect(editor.locator("#grant-help-issue")).to_contain_text("template")
            help_button.press("Escape")
            expect(editor.locator("#grant-help-issue")).to_be_hidden()
            if not grants:
                issue.press("Space")
            if grants:
                query = editor.locator("input[type=search]")
                query.fill("issue key")
                expect(actions).to_have_count(1)
                query.press("Enter")
                expect(tally).to_contain_text("0 optional")
                expect(issue).to_be_focused()
                issue.press("Space")
                # No matches are visible when the form is submitted.
                query.fill("no-such-action")
                query.press("Enter")
                expect(actions).to_have_count(0)
                expect(editor).to_be_visible()
            expect(tally).to_contain_text(f"2 pools · {len(grants)} optional")
            expect(delta).to_contain_text("Added actions" if grants else "Revoked actions")
            expect(delta).to_contain_text("Issue client keys")
            expect(delta).not_to_contain_text("Removed pools")
            fits(owner)
            english_ui(owner)
            owner.click("#save-admin")
            expect(editor).to_be_hidden()
            effective = [*grants, *POOL_DEFAULTS]
            assert server.state.access(MEMBER, server.a.id)[2] == effective
            assert server.state.access(MEMBER, server.b.id)[2] == second_grants
            for tab in tabs:
                if tab is first:
                    with tab.expect_navigation(wait_until="domcontentloaded"):
                        tab.evaluate("void load(false)")
                else:
                    # A grant change in another pool should leave this page intact.
                    assert tab.evaluate("() => verifyManagementAccess()")
                tab.wait_for_function(
                    "expected => JSON.stringify(operationGrants) === JSON.stringify(expected)",
                    arg=effective if tab is first else second_grants,
                )
                expect(tab.locator("#keyCreateForm")).to_be_hidden()
                expect(tab.locator("[data-member-key-delete]")).to_have_count(0)
                if tab is first:
                    expect(tab.locator("[data-member-edit]")).to_have_count(0)
                expect(tab.locator("[data-codex-pool]")).to_have_count(0)
                expect(tab.locator("#upstreamShortcut:not([hidden])")).to_have_count(
                    int(tab is first)
                )
                # The second connection remains site-level read-only.
                if grants and tab is first:
                    expect(tab.locator("#createCpaKey")).to_be_enabled()
                    expect(tab.locator("#createCpaKey")).to_be_visible()
                else:
                    expect(tab.locator("#createCpaKey")).to_be_hidden()
                tab.evaluate("workspaceNavigate('guide')")
                guide = tab.locator("#guideView")
                expect(guide).to_contain_text("Account → Account")
                if tab is first and grants:
                    expect(guide).to_contain_text("Issue a personal key")
                else:
                    expect(guide).not_to_contain_text("Issue a personal key")
                tab.evaluate("workspaceNavigate('members')")
                fits(tab)
        for page in (*tabs, owner):
            page.close()

        # Exercise the same editor with the managed operation set. No site writes.
        current = server.data("/ops-api/admins")
        member = next(row for row in current["accounts"] if row["email"] == MEMBER)
        member["suspendedPools"] = ["brook"]
        active_id = server.a.number
        member["poolPolicies"]["brook"] = dict(profile="legacy", permissions=list(POOL_DEFAULTS))

        def fixture(profile, permissions):
            member["poolPolicies"][active_id] = dict(profile=profile, permissions=list(permissions))

        def posted(index=0):
            assert "permissions" not in writes[index] and "profile" not in writes[index]
            return writes[index]["poolPolicies"][active_id]

        for english in (False, True):
            writes = []
            fixture("legacy", ["issue", *POOL_DEFAULTS])

            def reply(route):
                if route.request.method == "POST":
                    writes.append(route.request.post_data_json)
                    route.fulfill(json={"ok": True})
                    return
                assert route.request.method == "GET"
                route.fulfill(json=current)

            page = authenticated(browser, server, OWNER, 1200, errors)
            page.route("**/ops-api/admins", reply)
            page.goto(ORIGIN + "/admin/" + ("?lang=en" if english else "") + "#admins")
            page.click("#add-admin")
            for name, value in (
                ("alias", "team"),
                ("fullname", "Example User"),
                ("email", "team@example.com"),
            ):
                page.fill(f'#admin-form [name="{name}"]', value)
            page.check(f'#pool-list [value="{server.a.number}"]')
            tally = page.locator("#permission-tally")
            editor = page.locator("#admin-dialog")
            query = editor.locator("input[type=search]")
            actions = editor.locator("[data-grant]")
            expect(editor.locator("#permission-presets button")).to_have_count(3)
            expect(editor.locator("[data-plan=read]")).to_have_count(0)
            advanced = editor.locator("[data-plan=advanced]")
            lead = editor.locator("[data-plan=lead]")
            daily = editor.locator("[data-plan=daily]")
            guard = editor.locator("[data-grant=guard]")
            explain = editor.locator("[aria-controls=grant-help-guard]")
            expect(tally.locator("strong")).to_have_text("team@example.com")
            # The last field can complete the form, but must not grant access by Enter.
            editor.locator("[name=fullname]").press("Enter")
            expect(editor).to_be_visible()
            assert not writes
            expect(tally).to_contain_text(
                "1 pool · 2 optional" if english else "1 个池 · 当前池 2 项"
            )
            expect(editor.locator("#permission-delta")).to_be_hidden()
            expect(editor.locator("[role=switch]")).to_have_count(0)
            expect(actions).to_have_count(len(standard))
            for key in NO_DAILY:
                expect(editor.locator(f"[data-grant={key}]")).to_have_count(0)
            expect(daily).to_have_attribute("aria-pressed", "true")
            page.set_viewport_size({"width": 1366, "height": 768})
            fits(page)
            assert editor.evaluate("el=>el.scrollHeight<=el.clientHeight+1")
            fields = editor.locator("#admin-fields")
            assert fields.evaluate("el=>el.scrollHeight<=el.clientHeight+1")
            check_button_row(page, "#permission-presets")
            layout_sample(page, "permissions")
            expect(editor.locator("#permission-options")).to_contain_text(
                "member edits" if english else "成员编辑"
            )
            previous = {
                "models",
                "oauth",
                "providerAdd",
                "accountEdit",
                "accountStatus",
                "issue",
                "members",
                "refresh",
            }
            expected = set(DAILY)
            issued = "Issue client keys" if english else "发放下游 Key"
            warning = "billable tests" if english else "可能收费的测试"
            note = editor.locator("#permission-note")
            expect(editor.locator("#permission-picker")).to_contain_text(issued)
            for key in POOL_DEFAULTS:
                expect(editor.locator(f"[data-grant={key}]")).to_have_count(0)
            expect(note).to_contain_text(warning)
            expect(editor.locator("#permission-picker .permission-group")).to_have_count(6)
            expect(editor.locator("#permission-restore")).to_be_hidden()
            if save:
                page.set_viewport_size({"width": 1200, "height": 1250})
                fields.evaluate("node => { document.activeElement.blur(); node.scrollTop = 0; }")
                name = "pool-admin-en.png" if english else "pool-admin.png"
                page.locator("#admin-dialog").screenshot(
                    path=ROOT / "docs/images" / name, animations="disabled"
                )

            def grants():
                return set(
                    actions.evaluate_all("xs => xs.filter(x=>x.checked).map(x=>x.dataset.grant)")
                )

            for width in (320, 390):
                page.set_viewport_size(dict(width=width, height=630))
                check_button_row(page, "#permission-presets")
                layout_sample(page, "permissions")
                actions.first.focus()
                expect(actions.first).to_be_in_viewport()
                assert actions.first.evaluate("""button => button.getBoundingClientRect().bottom <=
                  document.querySelector('#admin-form > .admin-actions').getBoundingClientRect().top + 1""")
                needed, room = query.evaluate("""el=>{
                  const text=document.createElement("canvas").getContext("2d");
                  const style=getComputedStyle(el);
                  text.font=style.font;
                  return [text.measureText(el.placeholder).width + parseFloat(style.paddingLeft) +
                    parseFloat(style.paddingRight), el.clientWidth];
                }""")
                assert needed <= room + 1, (english, width, needed, room)
                # Click the far edge of the label. Only the separate help button opens help.
                line = editor.locator("label:has([data-grant=issue])")
                info = editor.locator("[aria-controls=grant-help-issue]")
                help_panel = editor.locator("#grant-help-issue")
                w, h = line.evaluate("label => [label.clientWidth, label.clientHeight]")
                assert h >= 44 and w >= 140
                line.click(position={"x": w - 6, "y": h // 2})
                assert grants() == expected - {"issue"}
                expect(help_panel).to_be_hidden()
                line.locator("span").click()
                assert grants() == expected
                info.click()
                expect(help_panel).to_be_visible()
                assert grants() == expected and not writes
                info.click()
                expect(help_panel).to_be_hidden()
            page.set_viewport_size({"width": 1366, "height": 768})
            expect(query).to_be_visible()
            expect(actions).to_have_count(len(standard))
            assert set(actions.evaluate_all("nodes=>nodes.map(el=>el.dataset.grant)")) == standard
            assert grants() == expected
            granted = editor.locator("#permission-picker select")
            expect(granted.locator("option").first).to_contain_text(str(len(standard)))
            expect(granted.locator("option").nth(1)).to_contain_text(str(len(expected)))
            granted.select_option("yes")
            expect(actions).to_have_count(len(expected))
            assert grants() == expected
            query.fill("guard")
            expect(actions).to_have_count(0)
            granted.select_option("no")
            expect(actions).to_have_count(2)
            query.press("Enter")
            expect(guard).to_be_focused()
            guard.press("Space")
            expect(actions).to_have_count(1)
            granted.select_option("yes")
            expect(granted.locator("option").nth(1)).to_contain_text(str(len(expected) + 1))
            query.press("Enter")
            editor.locator("label:has([data-grant=guard]) span").click()
            expect(actions).to_have_count(0)
            expect(granted).to_be_focused()
            expect(query).to_have_value("guard")
            query.press("Escape")
            expect(query).to_have_value("")
            expect(granted).to_have_value("yes")
            expect(actions).to_have_count(len(expected))
            query.press("Escape")
            expect(granted).to_have_value("")
            assert grants() == expected
            assert not writes
            # Check every individual action in both directions, using the keyboard.
            descriptions = {
                "issue": ("template", "发放模板"),
                "providerReplace": ("old value hidden", "原 Key 保持隐藏"),
                "providerReveal": ("outside this site", "站外"),
                "providerDelete": ("last key", "最后一把"),
                "accountEdit": ("notes", "备注"),
                "accountStatus": ("stop using", "停止使用"),
                "guard": ("Pause accounts", "自动暂停"),
                "reset": ("reset credit", "重置机会"),
                "keyView": ("existing client key", "完整 Key"),
                "limits": ("finite budgets", "有限预算"),
                "diagnosticRun": ("three", "三次"),
            }
            lead.click()
            expected = set(ACTIONS)
            for key in ACTIONS:
                item = editor.locator(f"[data-grant={key}]")
                info = editor.locator(f"[aria-controls=grant-help-{key}]")
                help_text = editor.locator(f"#grant-help-{key}")
                info.press("Enter")
                expect(item).to_have_attribute("aria-describedby", f"grant-help-{key}")
                expect(help_text).to_be_visible()
                if key in descriptions:
                    expect(help_text).to_contain_text(descriptions[key][0 if english else 1])
                assert grants() == expected
                item.press("Space")
                assert grants() == expected ^ {key}
                editor.locator(f"label:has([data-grant={key}]) span").click()
                assert grants() == expected
                if english:
                    english_ui(page)
                item.press("Escape")
                expect(help_text).to_be_hidden()
                expect(item).to_be_focused()

            # A search can locate an exception, but pressing Enter cannot grant or save it.
            daily.click()
            expected = set(DAILY)
            query.fill("CrEDit")
            query.press("Enter")
            expect(guard).to_be_focused()
            explain.click()
            expect(editor.locator("#grant-help-guard")).to_contain_text(
                "Pause accounts" if english else "自动暂停"
            )
            expect(tally).to_contain_text("2 optional" if english else "当前池 2 项")
            guard.click()
            expect(tally).to_contain_text("3 optional" if english else "当前池 3 项")
            expect(note).not_to_contain_text(
                "turning off credit protection" if english else "关闭 Credit 保护"
            )
            guard.press("Escape")
            expect(editor.locator("[data-grant=guard]")).to_be_focused()
            expect(query).to_have_value("CrEDit")
            editor.locator("[data-grant=guard]").press("Escape")
            expect(query).to_be_focused()
            expect(query).to_have_value("")
            assert grants() == expected | {"guard"}
            query.press("ArrowDown")
            expect(actions.first).to_be_focused()
            actions.first.press("ArrowDown")
            expect(actions.nth(1)).to_be_focused()
            actions.nth(1).press("ArrowUp")
            expect(actions.first).to_be_focused()
            advanced.click()
            expect(note).to_contain_text(warning)
            expect(query).to_have_value("")
            restore = editor.locator("#permission-restore")
            expect(restore).to_be_visible()
            expect(tally).to_contain_text("19 optional" if english else "当前池 19 项")
            expect(editor.locator("[data-grant=resumePaused]")).to_have_count(0)
            for key in ("deleteMember", "limits", "template"):
                expect(editor.locator(f"[data-grant={key}]")).to_be_checked()
            assert grants() == set(PRESETS["advanced"])
            daily.click()
            expect(restore).to_be_hidden()
            assert grants() == expected
            advanced.click()
            lead.click()
            restore.click()
            expect(daily).to_be_focused()
            assert grants() == expected
            lead.click()
            expect(restore).to_be_visible()
            assert grants() == set(ACTIONS)
            for key in ("importAccounts", "viewLogs", "billing", "resetLimits"):
                expect(editor.locator(f"[data-grant={key}]")).to_have_count(0)

            def toggle(key):
                editor.locator(f"[data-grant={key}]").press("Space")

            for key in actions.evaluate_all("buttons => buttons.map(button=>button.dataset.grant)"):
                toggle(key)
            assert grants() == set()
            expect(tally).to_contain_text("0 optional" if english else "当前池 0 项")
            expect(note).to_contain_text(warning)
            for key in actions.evaluate_all("buttons => buttons.map(button=>button.dataset.grant)"):
                toggle(key)
            assert grants() == set(ACTIONS)
            for risk in (
                ("revealing existing client keys", "查看已发 Key 明文"),
                ("billable tests", "可能收费的测试"),
                ("deleting accounts", "删除账号"),
            ):
                expect(note).to_contain_text(risk[0 if english else 1])
            for width in (320, 390, 520, 1100):
                page.set_viewport_size({"width": width, "height": 740})
                # Let the native resize event and the corresponding layout finish.
                page.evaluate("() => new Promise(r => requestAnimationFrame(() => r(true)))")
                layout_sample(page, "permissions-focus")
                fits(page)
                expect(page.locator("#save-admin")).to_be_in_viewport()
                expect(actions.last).to_be_focused()
                expect(actions.last).to_be_in_viewport()
                assert actions.last.evaluate("""button => button.getBoundingClientRect().bottom <=
                  document.querySelector('#admin-form > .admin-actions').getBoundingClientRect().top + 1""")
                assert fields.evaluate("""el => {
                  const footer = document.querySelector('#admin-form > .admin-actions');
                  return el.getBoundingClientRect().bottom <= footer.getBoundingClientRect().top + 1
                    && el.scrollWidth <= el.clientWidth + 1;
                }"""), width
                assert editor.evaluate("el=>el.scrollWidth <= el.clientWidth + 1")
            editor.locator("[data-grant=accountEdit]").click()
            expect(editor.locator("#permission-list")).to_contain_text(
                "Customized" if english else "已自定义"
            )
            assert grants() == set(ACTIONS) - {"accountEdit"}
            daily.click()
            expect(note).to_contain_text(warning)
            expect(restore).to_be_hidden()
            assert grants() == expected
            assert not {"deleteAccounts", "guard", "diagnostics", "resetLimits"} & grants()
            assert grants() == {"issue", "resetCheck"}
            daily.click()
            page.click("#save-admin")
            expect(editor).to_be_hidden()
            assert len(writes) == 1 and set(posted()["permissions"]) == expected
            writes.clear()
            row = page.locator("#admin-list article").filter(has_text=MEMBER)
            search = page.locator("#admin-search")
            search.fill("credit")
            expect(page.locator("#admin-list article:visible")).to_have_count(0)
            search.fill("issue key" if english else "发 key")
            expect(page.locator("#admin-list article:visible")).to_have_count(1)
            expect(row).to_contain_text(
                "Granted · Issue client keys" if english else "已授权 · 发放下游 Key"
            )
            # Combine the pool or admin with a single action, including full-width input.
            search.fill("Ｓｐｒｕｃｅ　issue keys" if english else "Ｓｐｒｕｃｅ　发 Ｋｅｙ")
            expect(row).to_be_visible()
            search.fill(MEMBER.upper() + " credit")
            expect(row).to_be_hidden()
            search.fill(MEMBER.upper() + (" issue" if english else " 发放"))
            expect(row).to_be_visible()
            search.fill("brook")
            expect(row).to_be_visible()
            search.fill(MEMBER.upper())
            expect(row).to_be_visible()
            with page.expect_response("**/ops-api/admins"):
                page.click("#refreshBtn")
            expect(row).to_be_visible()
            expect(search).to_have_value(MEMBER.upper())
            search.press("Escape")
            expect(search).to_have_value("")
            row.locator("button").first.click()
            expect(tally).to_contain_text("2 pools" if english else "已选 2 个池")
            for pool in page.locator("#pool-list input").all():
                pool.uncheck()
            page.set_viewport_size({"width": 320, "height": 640})
            expect(tally).to_contain_text("Select a pool" if english else "请选择要授权的号池")
            expect(page.locator("#permission-note")).to_contain_text(
                "Revoke access" if english else "撤销权限"
            )
            expect(page.locator("#pool-list")).to_contain_text("BROOK")
            expect(page.locator("#save-admin")).to_be_in_viewport()
            fits(page)
            page.click("#close-editor")
            page.click("#add-admin")
            expect(tally).not_to_contain_text(MEMBER)
            expect(actions).to_have_count(0)
            page.check(f'#pool-list [value="{server.a.number}"]')
            expect(note).to_contain_text(warning)
            expect(page.locator("#permission-delta")).to_be_hidden()
            expect(page.locator("#pool-list")).not_to_contain_text("BROOK")
            expect(daily).to_have_attribute("aria-pressed", "true")
            expect(query).to_have_value("")
            expect(actions).to_have_count(len(standard))
            assert not writes
            page.click("#close-editor")

            # Treat the expanded legacy actions as a stored selection, never as a moving preset.
            for extra in (set(), {"guard"}):
                stored = previous | extra
                fixture("legacy", sorted(stored))
                page.reload()
                expect(row).to_contain_text("Legacy grants" if english else "旧版授权")
                row.locator("button").first.click()
                expect(editor.locator("[data-plan][aria-pressed=true]")).to_have_count(0)
                expect(query).to_be_visible()
                if not extra:
                    expect(editor.locator("#permission-list")).to_contain_text("8")
                expect(note).not_to_contain_text(warning)
                editor.locator('[name="fullname"]').fill("Renamed")
                page.uncheck(f'#pool-list [value="{server.b.number}"]')
                page.click("#save-admin")
                expect(editor).to_be_hidden()
                assert len(writes) == 1 and set(posted()["permissions"]) == stored - set(BASIC)
                assert posted()["profile"] == "legacy"
                assert writes[0]["pools"] == [server.a.number]
                row.locator("button").first.click()
                daily.click()
                delta = editor.locator("#permission-delta")
                expect(delta).to_contain_text("Test an entered key" if english else "测试手填 Key")
                expect(delta.locator("summary")).to_contain_text(
                    "3 added" if english else "新增 3 项"
                )
                if extra:
                    expect(delta.locator("summary")).to_contain_text(
                        "3 revoked" if english else "收回 3 项"
                    )
                expect(note).to_contain_text(warning)
                restore.click()
                expect(restore).to_be_hidden()
                assert grants() == stored - set(BASIC)
                expect(delta).to_be_hidden()
                daily.click()
                page.click("#save-admin")
                expect(editor).to_be_hidden()
                assert len(writes) == 2 and set(posted(1)["permissions"]) == expected
                writes.clear()

            fixture("daily", sorted(expected | set(BASIC)))
            page.reload()
            expect(row).to_contain_text("Daily admin" if english else "日常管理员")
            row.locator("button").first.click()
            expect(daily).to_have_attribute("aria-pressed", "true")
            expect(note).to_be_hidden()
            toggle("issue")
            assert grants() == expected - {"issue"}
            expect(note).to_be_hidden()
            expect(editor.locator("#permission-delta")).to_contain_text(issued)
            page.click("#save-admin")
            expect(editor).to_be_hidden()
            assert len(writes) == 1 and set(posted()["permissions"]) == expected - {"issue"}
            writes.clear()

            # Check both 0.13's ten actions and an explicit individual limit exclusion.
            additions = {"deleteMember", "template"}
            for missing in (additions, additions | {"limits"}):
                old = set(PRESETS["advanced"]) - missing
                fixture("advanced", sorted(old | set(BASIC)))
                page.reload()
                row.locator("button").first.click()
                assert grants() == old
                expect(restore).to_be_hidden()
                advanced.click()
                assert grants() == set(PRESETS["advanced"])
                delta = editor.locator("#permission-delta")
                expect(delta.locator("div")).to_be_visible()
                count = len(missing)
                expect(delta.locator("summary")).to_contain_text(
                    f"{count} added" if english else f"新增 {count} 项"
                )
                restore.click()
                assert grants() == old
                expect(delta).to_be_hidden()
                page.click("#close-editor")
                assert not writes

            # Restoring the original selection also preserves paused assignments.
            fixture("lead", [*ACTIONS, *BASIC])
            page.reload()
            search.fill("DeepSeek Key")
            expect(row).to_be_visible()
            expect(row).to_contain_text("provider keys" if english else "供应商 Key")
            search.fill("DeepSeek credit")
            expect(row).to_be_hidden()
            search.clear()
            row.locator("button").first.click()
            expect(lead).to_have_attribute("aria-pressed", "true")
            expect(query).to_have_value("")
            expect(actions).to_have_count(len(ACTIONS))
            expect(tally).to_contain_text(str(len(ACTIONS)))
            expect(restore).to_be_hidden()
            assert grants() == set(ACTIONS)
            query.fill("ＤｅｅｐＳｅｅｋ")
            expect(actions).to_have_count(4)
            matches = actions.evaluate_all("nodes=>nodes.map(el=>el.dataset.grant)")
            assert set(matches) == {key for key in ACTIONS if key.startswith("provider")}
            query.press("Tab")
            expect(editor.locator("#permission-delta")).to_be_hidden()
            expect(query).to_be_visible()
            expect(query).to_have_value("ＤｅｅｐＳｅｅｋ")
            expect(actions).to_have_count(4)
            query.fill("DeepSeek Key")
            expect(editor.locator("[data-grant=providerReplace]")).to_be_visible()
            query.fill("providerReplace")
            editor.locator("[aria-controls=grant-help-providerReplace]").click()
            expect(editor.locator("#grant-help-providerReplace")).to_contain_text(
                "old value hidden" if english else "原 Key 保持隐藏"
            )
            expect(tally).to_contain_text(str(len(ACTIONS)))
            daily.click()
            expect(editor.locator("#permission-delta summary")).to_contain_text(
                "35 revoked" if english else "收回 35 项"
            )
            expect(query).to_have_value("")
            assert grants() == expected
            editor.locator("#permission-restore").click()
            expect(lead).to_be_focused()
            assert grants() == set(ACTIONS)
            query.fill("OAuth")
            expect(actions).to_have_count(0)
            page.click("#save-admin")
            expect(editor).to_be_hidden()
            assert len(writes) == 1 and posted()["permissions"] == list(ACTIONS)
            assert set(map(str, member["pools"])) == set(writes[0]["pools"])
            assert writes[0]["version"] == current["version"]
            # A missing or newer action cannot be silently dropped on save.
            fixture("lead", ["issue", "futureAction"])
            page.reload()
            row.locator("button").first.click()
            expect(editor.locator("#permission-presets button")).to_have_count(0)
            page.click("#save-admin")
            expect(editor).to_be_visible()
            expect(editor.locator("#form-message")).not_to_be_empty()
            assert len(writes) == 1
            page.close()
            inspect_batch(browser, server, english, errors)
    assert not errors, errors
    print(
        "Personal and batch permissions, both scopes, live revocation and keyboard OK", flush=True
    )


def inspect_new_admin(browser, *, managed):
    """Invite through the owner UI. Start from the launcher target in a fresh browser."""
    from cpa_deck.permissions import BASIC, DAILY
    from tests.pool_portal import portal, roster, signed_page
    from tests.test_issuance import LIMITS, change

    def invite(owner, root):
        owner.goto(root + "/admin/#admins")
        owner.click("#add-admin")
        editor = owner.locator("#admin-dialog")
        for field, value in (("email", MEMBER), ("alias", "NewAdmin"), ("fullname", "New Admin")):
            editor.locator(f"[name={field}]").fill(value)
        editor.locator("#pool-list label").filter(has_text="Spruce").first.check()
        expect(editor.locator("[data-plan=daily]")).to_have_attribute("aria-pressed", "true")
        editor.locator("#save-admin").click()
        expect(editor).to_be_hidden()
        expect(owner.locator("#admin-list article").filter(has_text=MEMBER)).to_have_count(1)

    def visit(page, owner, root, landing, cpa):
        assert landing == "/pools/spruce/"
        # Keep the signed fixture local even on redirect hops.
        page.goto(root + landing)
        page.wait_for_url(root + landing)
        page.wait_for_function("() => typeof lastPayload !== 'undefined' && !!lastPayload")
        assert set(page.evaluate("operationGrants")) == set(BASIC) | set(DAILY)
        expect(page.locator("#workspacePool")).to_be_disabled()
        expect(page.locator("#workspacePool option")).to_have_count(1)
        expect(page.locator("[data-global-view]:visible, #officialTools:visible")).to_have_count(0)
        expect(page.locator("#workspaceBack")).not_to_have_attribute("href", re.compile("."))
        check_security_link(page)
        for view in ("guide", "usage", "members"):
            toggle = page.locator("#navToggle")
            if toggle.is_visible():
                toggle.click()
            page.locator(f'[data-workspace-view="{view}"]:visible').click()
            section = (
                '[data-pool-content="usage"]'
                if view == "usage"
                else f'[data-workspace-section="{view}"]'
            )
            expect(page.locator(section + ":visible").first).to_be_visible()
            fits(page)
        expect(page.locator("#issueTemplate")).to_be_hidden()
        count = len(cpa.keys)
        page.click("#createCpaKey")
        form = page.locator("#keyCreateForm")
        choice = form.locator("[name=memberChoice]")
        choice.wait_for(state="attached")
        if choice.is_visible():
            choice.select_option("new")
        expect(choice).to_have_value("new")
        form.locator("[name=alias]").fill("Fern")
        form.locator("[name=fullname]").fill("Fern Example")
        expect(form.locator("[name=issueAmount]")).to_have_count(0)
        form.locator("[type=submit]").click()
        page.locator(".credential-result").wait_for()
        assert len(cpa.keys) == count + 1
        page.click("#modalClose")
        row = page.locator("#peerMembers details").filter(has_text="Fern Example").first
        row.wait_for()
        if row.get_attribute("open") is None:
            row.locator("summary").first.click()
        expect(
            row.locator(
                "[data-member-key-reveal],[data-member-key-delete],[data-member-key-rotate],[data-key-limit-cell]"
            )
        ).to_have_count(0)
        assert cpa.keys[-1] not in page.content()
        assert not errors, errors
        if managed:
            owner.once("dialog", accept_dialog)
        with owner.expect_response(
            lambda r: r.url.endswith("/ops-api/admins") and r.request.method == "POST"
        ) as removed:
            owner.locator("#admin-list article").filter(has_text=MEMBER).locator(
                "button"
            ).last.click()
        assert removed.value.ok
        assert page.evaluate("verifyManagementAccess()") is False
        expect(page.locator("#opsAccessState")).to_be_visible()
        expect(page.locator("#peerMembers")).to_be_empty()
        expect(page.locator(".portal-login-help")).to_be_hidden()
        assert len(cpa.keys) == count + 1
        page.close()

    errors = []
    if managed:
        with (
            portal(browser, "owner", issuance=True) as (owner, _, test, api, calls, errors),
            roster(test) as writes,
        ):
            headers = test.headers("member")
            root = "https://" + headers["Host"]
            assert test.request("/portal-home", headers)[0] in (401, 403)
            actor = test.headers("owner")
            status, before = test.request("/ops-api/keys/template?pool=8317", actor)
            assert status == 200
            status, saved = test.request(
                "/ops-api/keys/template",
                actor,
                "POST",
                dict(
                    pool="8317",
                    requestId="prepare-invite",
                    templateVersion=before["templateVersion"],
                    template=LIMITS,
                ),
            )
            assert status == 200 and saved["template"] == LIMITS
            invite(owner, root)
            assert writes == [1]
            code, redirect = test.request("/portal-home", headers)
            assert code == 302
            page = signed_page(browser, test, "member", calls, errors)
            page.set_viewport_size({"width": 390, "height": 840})
            visit(page, owner, root, redirect["Location"], api.cpa)
            assert writes == [1, 1] and not api.probes
            failures = [(path, code) for _, path, code in calls if code >= 400]
            assert failures == [("/ops-access", 403)], failures
            assert test.request("/portal-home", headers)[0] in (401, 403)
    else:
        with site() as server:
            assert server.request("/", MEMBER).status_code == 403
            change(server, LIMITS)
            owner = authenticated(browser, server, OWNER, 1100, errors)
            invite(owner, ORIGIN)
            redirect = server.request("/", MEMBER, follow_redirects=False)
            assert redirect.status_code == 303
            page = authenticated(browser, server, MEMBER, 1100, errors)
            visit(page, owner, ORIGIN, redirect.headers["location"], server.cpa)
            owner.close()
            assert server.request("/", MEMBER).status_code == 403
            assert errors.count((403, "/ops-access")) == 1 and errors.count("error") <= 1, errors
            errors = [entry for entry in errors if entry not in ((403, "/ops-access"), "error")]
    assert not errors, errors


def check_upstream_return(page, test, api):
    """A cached return still opens the directory. A peer rename keeps the active editor."""
    page.wait_for_function("() => !!lastPayload?.snapshotId && !!workspacePool")
    assert page.evaluate("""async () => {
        await loadPromise;
        const previous = lastPayload;
        Object.defineProperty(document, 'hidden', {configurable:true, value:true});
        try {
          workspaceNavigate('upstream', 'spruce');
          if (activeUpstream) return false;
        } finally { delete document.hidden; }
        await refreshVisibleView({type:'visibilitychange'});
        return lastPayload === previous && activeUpstream?.slug === 'spruce';
    }""")
    panel = page.locator("#upstreamView")
    panel.locator("[data-tool-action=account-edit]").first.click()
    note = panel.locator("[name=note]")
    note.fill("Example update")
    code, access = test.request("/ops-access", test.headers("owner"))
    assert code == 200
    peer = next(pool for pool in access["pools"] if pool["slug"] == "ocean")
    peer["name"] = "Example Coast"
    page.route("**/ops-access", lambda route: route.fulfill(json=access), times=1)
    assert page.evaluate("verifyManagementAccess()")
    assert page.evaluate("poolDefinitions.ocean.name === 'Example Coast'")
    expect(note).to_have_value("Example update")
    panel.locator("[data-tool-action=edit-review]").click()
    # Hold only the result of the real fixture write. Access now returns the
    # original name for the other pool while the first pool is still saving.
    page.evaluate("""() => {
        const request = requestPoolTool;
        window.requestPoolTool = async (...args) => {
          const reply = await request(...args);
          if (args[2] === 'accountEdit') {
            window.requestPoolTool = request;
            await new Promise(resolve => window.releaseEdit = resolve);
          }
          return reply;
        };
    }""")
    start = len(api.native)
    panel.locator("[data-tool-action=confirm]").click()
    page.wait_for_function("() => !!window.releaseEdit && modalMutationPending")
    assert page.evaluate("verifyManagementAccess()")
    assert page.evaluate("poolDefinitions.ocean.name !== 'Example Coast'")
    page.evaluate("window.releaseEdit()")
    expect(panel.locator(".tool-result")).to_be_visible()
    assert [method for method, _ in api.native[start:] if method != "GET"] == ["PATCH"]
    assert sum(row["note"] == "Example update" for row in api.files) == 1
    page.evaluate("() => loadPromise")
    expect(panel.locator(".tool-result")).to_be_visible()
    expect(panel.locator(".tool-result [role=status]")).to_have_text("Changes saved and verified.")


def inspect_pool_entry(browser):
    """Use the chooser, delegate navigation and owner form with a synthetic Access identity."""
    from copy import deepcopy

    from cpa_deck.managed.portal_admin_roster import with_policies
    from cpa_deck.permissions import BASIC, DAILY, POOL_DEFAULTS
    from tests.pool_portal import portal, roster

    with portal(browser) as (page, _, test, api, calls, errors):
        test.restrict("single", "models")
        # Follow the internal redirect explicitly. Browser route mocks may otherwise
        # send a redirect hop outside the test transport.
        headers = test.headers()
        code, reply = test.request("/portal-entry?lang=en", headers)
        assert code == 302 and reply["Location"] == "/ops/pools/?lang=en#enter"
        page.goto("https://" + headers["Host"] + reply["Location"])
        page.wait_for_url("**/spruce/workspace/**")
        page.wait_for_function("() => typeof lastPayload !== 'undefined' && !!lastPayload")
        assert urlsplit(page.url).path == "/ops-pool-api/spruce/workspace/", calls
        check_security_link(page, english=True)
        assert page.evaluate("document.documentElement.lang.startsWith('en')")
        expect(page.locator("#workspacePool")).to_be_disabled()
        assert not any("upstream" in path for _, path, _ in calls)
        assert not errors and not api.probes, errors
    with portal(browser, "multi") as (page, path, test, api, calls, errors):
        address = "multi@example.com"
        test.accounts[address] = with_policies(
            test.accounts[address],
            {
                "ocean": dict(profile="legacy", actions=["issue"]),
                "spruce": dict(profile="legacy", actions=["models"]),
            },
        )
        page.goto(path.split("/ops-pool-api/")[0] + "/pools/")
        links = page.locator("#authorizedPools a")
        expect(links).to_have_count(2)
        check_security_link(page)
        expect(page.locator("#globalLink")).to_be_hidden()
        page.locator("a[href='/pools/ocean/']").click()
        page.wait_for_url("**/pools/ocean/")
        page.wait_for_function("() => typeof lastPayload !== 'undefined' && !!lastPayload")
        assert page.evaluate("scopedPoolSlug === 'ocean' && scopedPoolId === workspacePool")
        assert set(page.evaluate("operationGrants")) == {"issue", *POOL_DEFAULTS}
        pools = page.locator("#workspacePool")
        expect(pools).to_be_enabled()
        expect(pools).to_have_value("ocean")
        page.evaluate("workspaceNavigate('guide')")
        expect(page.locator("#guideView")).to_contain_text("发放个人 Key")
        with page.expect_navigation(wait_until="domcontentloaded"):
            pools.select_option("spruce")
        page.wait_for_function("() => typeof lastPayload !== 'undefined' && !!lastPayload")
        assert page.evaluate("scopedPoolSlug === 'spruce' && scopedPoolId === workspacePool")
        assert set(page.evaluate("operationGrants")) == {"models", *POOL_DEFAULTS}
        assert urlsplit(page.url).path == "/pools/spruce/"
        assert urlsplit(page.url).fragment == "guide"
        expect(pools).to_have_value("spruce")
        expect(page.locator("#guideView")).to_be_visible()
        expect(page.locator("#guideView")).not_to_contain_text("发放个人 Key")
        upstream_login(page)
        expect(page.locator("#navPool")).to_have_text(
            pools.locator("option:checked").text_content()
        )
        expect(page.locator(".pool-tool")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator(".pool-tool")).to_be_visible()
        leave_upstream(page)
        expect(page.locator("#workspaceBack")).to_be_hidden()
        expect(page.locator("#overviewTitle")).to_be_focused()
        for name in ("nativeKeeper", "nativeConsole", "nativeBilling"):
            expect(page.locator("#" + name)).to_be_hidden()
        assert all(status == 200 for _, _, status in calls), calls
        assert not errors and not api.probes, errors
    with portal(browser, "owner") as (page, path, test, api, calls, errors):
        root = path.split("/ops-pool-api/")[0]
        page.goto(root + "/pools/?lang=en")
        expect(page.locator("#globalLink")).to_have_attribute("href", "/admin/?lang=en")
        page.locator("#authorizedPools a").first.click()
        page.wait_for_function("() => typeof lastPayload !== 'undefined' && !!lastPayload")
        expect(page.locator("#workspaceBack")).to_have_attribute("href", "/admin/?lang=en")
        expect(page.locator("[data-global-view]:visible")).to_have_count(0)
        page.locator("#workspaceBack").click()
        page.wait_for_url("**/admin/?lang=en*")
        expect(page.locator("#opsAdministratorsLink")).to_be_visible()
        expect(page.locator("#workspaceBack")).to_be_hidden()
        check_upstream_return(page, test, api)
        assert not errors and not api.probes and all(code == 200 for _, _, code in calls), calls
    with (
        portal(browser, "owner") as (page, path, test, api, calls, errors),
        roster(test) as writes,
    ):
        test.restrict("single", "issue")
        test.restrict("multi", "keyView")
        page.goto(path.split("/ops-pool-api/")[0] + "/admin/?lang=en#admins")
        editor = page.locator("#admin-dialog")
        page.locator("#batch-admins").click()
        people = editor.locator(".batch-people input")
        expect(people).to_have_count(3)
        expect(editor.locator(".batch-people input[data-pool=spruce]")).to_have_count(2)
        editor.locator(".batch-search button").click()
        save = editor.locator("#save-admin")
        save.click()
        editor.locator("[data-batch=replace]").click()
        editor.locator("[data-batch=daily]").click()
        save.click()
        expect(editor.locator(".batch-review article")).to_have_count(3)
        assert writes == []
        save.click()
        expect(editor).to_be_hidden()
        assert writes == [1], calls
        for name in ("single", "multi"):
            code, access = test.request("/ops-access", test.headers(name))
            assert code == 200 and set(access["permissions"]) == set(DAILY) | set(BASIC)
            assert len(access["pools"]) == (1 if name == "single" else 2)
        # Older active entries may omit enabled. Verify the untouched entry and its access.
        untouched = deepcopy(test.accounts["multi@example.com"])
        row = page.locator("#admin-list article").filter(has_text="single@example.com")
        other = page.locator("#admin-list article").filter(has_text="multi@example.com")
        expect(row).to_be_visible()
        expect(other).to_be_visible()
        expect(page.locator("#admin-list .admin-delete")).to_have_count(0)
        page.once("dialog", lambda dialog: dialog.accept())
        row.locator(".admin-actions button").last.click()
        delete = row.locator(".admin-delete")
        expect(delete).to_be_visible()
        assert writes == [1, 1] and not test.accounts["single@example.com"]["enabled"]
        page.once("dialog", lambda dialog: dialog.dismiss())
        delete.click()
        assert writes == [1, 1]
        page.once("dialog", lambda dialog: dialog.accept())
        delete.click()
        expect(page.locator('#page-message[data-error="false"]')).to_contain_text(
            "Removed from Deck."
        )
        expect(other).to_be_visible()
        expect(row).to_have_count(0)
        assert writes == [1, 1, 1] and "single@example.com" not in test.accounts
        assert test.accounts["multi@example.com"] == untouched
        assert test.request("/ops-access", test.headers("single"))[0] == 403
        code, access = test.request("/ops-access", test.headers("multi"))
        assert code == 200 and access["ok"] is True and access["role"] == "pool-admin"
        assert access["sessionActor"] == untouched["memberId"]
        assert set(access["permissions"]) == set(DAILY) | set(BASIC)
        assert len(access["pools"]) == 2
        assert {pool["slug"] for pool in access["pools"]} == {"spruce", "ocean"}
        assert writes == [1, 1, 1]
        page.evaluate("workspaceNavigate('pools')")
        for name in ("nativeKeeper", "nativeConsole", "nativeBilling"):
            assert page.locator("#" + name).get_attribute("href")
        open_upstream(page, "providers")
        expect(page.locator("[data-tool-action=provider-add]")).to_be_visible()
        assert not errors and not api.probes, errors
    print("Managed entry, pool selection, owner batch and readback OK", flush=True)


def close_member_inspector(page):
    page.locator(".member-person[open] [data-close-member]").click()
    expect(page.locator(".member-person[open]")).to_have_count(0)


def check_key_columns(page):
    # The inspector lays out one field per line. Optional controls must keep
    # the same label and order as their accessible table headings.
    table = page.locator(".member-key-rows:visible").first
    expect(table).to_be_visible()
    assert table.evaluate("""table => {
      const member = table.closest('.member-person[open]');
      if (!member || document.querySelectorAll('.member-person[open]').length !== 1) return false;
      const box = member.getBoundingClientRect(), summary = member.querySelector('summary');
      const detail = member.querySelector('.member-inventory').getBoundingClientRect();
      if (matchMedia('(max-width: 900px)').matches) {
        if (Math.abs(box.left) > 1 || Math.abs(box.top) > 1 || box.width < innerWidth - 1 ||
            box.height < innerHeight - 1 || getComputedStyle(document.body).overflowY !== 'hidden' ||
            !member.contains(document.elementFromPoint(innerWidth / 2, innerHeight / 2))) return false;
      } else if (summary.getBoundingClientRect().right > detail.left + 1) return false;
      const labels = [...table.querySelectorAll('[role=columnheader]')].map(el => el.textContent);
      const rows = [...table.querySelectorAll('.member-key-row')];
      if (rows.length === 1 &&
          summary.querySelector('.member-mask > span').textContent !==
          rows[0].querySelector('.member-key-value code').textContent) return false;
      return labels.length > 0 && rows.length > 0 && rows.every(row => {
        const cells = [...row.querySelectorAll(':scope > [role=cell]')];
        const first = cells[0].getBoundingClientRect();
        return cells.length === labels.length && cells.every((cell, i) => {
          const rect = cell.getBoundingClientRect();
          const content = getComputedStyle(cell,'::before').content;
          return cell.dataset.fieldLabel === labels[i] && rect.width > 0 &&
            (content.includes(labels[i]) || content === 'attr(data-field-label)') &&
            Math.abs(rect.left - first.left) < 1 && Math.abs(rect.width - first.width) < 1 &&
            (!i || rect.top >= cells[i-1].getBoundingClientRect().bottom - 1) &&
            cell.scrollWidth <= cell.clientWidth + 1;
        });
      });
    }""")


def inspect_pool_rights(browser):
    """A personal grant must reveal its own controls, not a neighboring action."""
    from dataclasses import replace
    from tests import test_managed as fixture
    from tests.pool_portal import portal
    from cpa_deck.permissions import DELEGATED, LEGACY_DAILY, POOL_DEFAULTS, expand

    with portal(browser) as (page, path, test, api, calls, errors):
        overview = {
            "refresh": "[data-quota-refresh]",
            "reset": "[data-reset-account]",
        }
        members = {
            "members": "[data-member-edit]",
            "issue": "#createCpaKey",
            "revoke": "[data-member-key-delete]",
            "keyView": "[data-member-key-reveal]",
            "limits": "[data-member-key-budget]",
        }
        provider_grants = {"providers", "models", "test", "testSaved"}
        account_grants = {"accounts", "models", "testSaved", "deleteAccounts"}
        tool_grants = provider_grants | account_grants | {"guard", "oauth"}
        assert set(DELEGATED) == overview.keys() | members.keys() | tool_grants

        def verify(selectors, selected):
            visible = {
                key for key, css in selectors.items() if page.locator(css + ":visible").count()
            }
            assert visible == selected & selectors.keys(), (selected, visible)

        reads = []

        def account_reads(route):
            action = route.request.post_data_json["action"]
            assert action in ("accounts", "providers")
            reads.append(action)
            route.fallback()

        page.route("**/upstream", account_reads)
        for grants in ((), LEGACY_DAILY, DELEGATED, *([key] for key in DELEGATED)):
            # Finish the previous page before changing the test identity. A
            # pending limits read can otherwise cause its own access reload.
            page.goto("about:blank")
            reads.clear()
            selected = set(grants) | set(POOL_DEFAULTS)
            test.restrict("single", *grants)
            page.goto(path)
            page.wait_for_function("() => !!lastPayload && !!workspacePool")
            assert set(page.evaluate("operationGrants")) == set(expand(selected))
            page.locator("[data-quota-pool] summary").first.click()
            if "reset" in selected:
                expect(page.locator("[data-reset-account]").first).to_be_visible()
            verify(overview, selected)
            expect(page.locator("[data-quota-guard]")).to_have_count(0)
            upstream_login(page)
            assert reads == (["accounts"] if selected & account_grants else []), selected
            switch_upstream(page, "protection" if "guard" in selected else "providers")
            expect(page.locator("[data-codex-pool]")).to_have_count(0)
            expect(page.locator(".tool-tabs [data-pool-tool=providers]")).to_have_count(1)
            expect(page.locator(".tool-tabs [data-pool-tool=accounts]")).to_have_count(1)
            expect(page.locator(".tool-tabs [data-pool-tool=protection]")).to_have_count(
                int("guard" in selected)
            )
            if "guard" in selected:
                expect(page.locator(".account-protection .guard-state")).to_be_visible()
                expect(page.locator("#upstreamView [data-quota-guard]")).to_have_count(0)
            page.evaluate("workspaceNavigate('members')")
            expect(page.locator("#upstreamView")).to_be_empty()
            page.locator("details.member-person summary").first.click()
            verify(members, selected)
            # The single existing key precludes reissuing to this member.
            expect(page.locator("[data-member-key-create]")).to_have_count(0)
            check_key_columns(page)
            assert not page.locator(
                "#nativeConsole[href], #nativeKeeper[href], #nativeBilling[href]"
            ).count()
        assert not errors, errors
        unexpected = [
            (m, p, s)
            for m, p, s in calls
            if s != 200 or not (m == "GET" or (m == "POST" and p.endswith("/upstream")))
        ]
        assert not unexpected, unexpected
        assert not api.saved and not api.probes
    # Exercise that live grant change separately, during a real limits GET.
    with portal(browser) as (page, path, test, api, calls, errors):
        test.restrict("single", "members", "limits")
        pending = []

        def hold_limits(route):
            pending.append(route)
            page.evaluate("window.limitsHeld = true")

        page.route("**/keys/limits?*", hold_limits, times=1)
        page.goto(path + "#members")
        expect(page.locator("[data-member-edit]")).to_be_visible()
        page.wait_for_function(
            "() => window.limitsHeld && keyLimitsRequests.has(String(workspacePool))"
        )
        expect(page.locator("[data-member-overview-id]")).to_have_count(1)
        assert len(pending) == 1
        test.restrict("single")
        with page.expect_navigation(wait_until="domcontentloaded"):
            pending.pop().fallback()
        page.wait_for_function(
            "() => !!lastPayload && workspaceView === 'members' && operationGrants?.length === 3"
        )
        assert set(page.evaluate("operationGrants")) == set(POOL_DEFAULTS)
        expect(page.locator("[data-member-edit], [data-member-key-budget]")).to_have_count(0)
        expect(page.locator("[data-member-overview-id]")).to_have_count(0)
        assert not errors and not api.saved and not api.probes
        rejected = [
            (method, p, status) for method, p, status in calls if status != 200 or method != "GET"
        ]
        assert rejected == [("GET", "/ops-pool-api/spruce/keys/limits", 403)], rejected
    # The managed server projects history separately from the paid action.
    with portal(browser) as (page, path, test, api, calls, errors):
        server = fixture.server
        scoped = server.build_pool_status_payload.side_effect

        def with_model(*args, **kwargs):
            data = scoped(*args, **kwargs)
            data["cliproxyStacks"][0]["modelCompatibility"] = dict(model="example-lite")
            return data

        with (
            patch.object(server, "F", replace(server.F, diagnostics=True)),
            patch.object(server, "build_pool_status_payload", side_effect=with_model),
        ):
            for name in ("daily", "advanced", "lead"):
                page.goto("about:blank")
                test.preset("single", name)
                page.goto(path)
                page.wait_for_function("() => !!lastPayload && !!workspacePool")
                shown = name != "daily"
                projected = page.evaluate("'modelCompatibility' in lastPayload.cliproxyStacks[0]")
                assert projected == shown
                expect(page.locator(".model-compatibility")).to_have_count(int(shown))
                expect(page.locator("[data-diagnostic]")).to_have_count(int(name == "lead"))
                if name == "advanced":
                    expect(page.locator(".model-compatibility")).not_to_contain_text(
                        "点击「检查接口」"
                    )
        assert not errors and not api.saved and not api.probes
        assert all(method == "GET" and status == 200 for method, _, status in calls)
    # A title or public code change invalidates an open secret in this pool.
    # A change in a second assigned pool must not discard the current draft.
    from cpa_deck.managed import peer_policy

    for field in ("name", "code"):
        with portal(browser, "multi") as (page, path, test, api, calls, errors):
            test.restrict("multi", "keyView")
            page.goto(path)
            page.wait_for_function("() => !!lastPayload && !!workspacePool")
            page.evaluate("workspaceNavigate('members')")
            page.locator("details.member-person summary").first.click()
            page.locator("[data-member-key-reveal]").click()
            secret = page.locator("[name=displaySecret]")
            expect(secret).to_have_value(api.client)
            before = len(calls)
            with patch.dict(peer_policy.POOLS["ocean"], {field: "other"}):
                assert page.evaluate("() => verifyManagementAccess()")
                expect(secret).to_have_value(api.client)
                with patch.dict(peer_policy.POOLS["spruce"], {field: "updated"}):
                    with page.expect_navigation(wait_until="domcontentloaded"):
                        page.evaluate("void verifyManagementAccess()")
                    expect(secret).to_have_count(0)
            assert not errors and all(m == "GET" for m, _, _ in calls[before:])
    print("Personal grants, overview and member actions, no implicit writes OK", flush=True)


def inspect_pool_return(browser):
    """Exercise background reads and quota actions with a local, synthetic inventory."""
    from tests.pool_portal import portal

    with portal(browser) as (page, path, test, api, calls, errors):
        test.restrict("single", "reset")
        page.goto(path)
        page.wait_for_function("() => !!lastPayload && !!workspacePool")
        page.evaluate("""async () => {
          await loadPromise;
          clearInterval(workspacePoll);
          const original = fetchWithTimeout;
          const base = structuredClone(lastPayload);
          const reads = [], phases = [];
          let accounts = [1,2,3], hidden = false, pause = false, release, offline = false;
          const frame = () => new Promise(r => requestAnimationFrame(r));
          const change = value => {
            hidden = value;
            document.dispatchEvent(new Event('visibilitychange'));
          };
          Object.defineProperty(document,'hidden',{configurable:true,get:()=>hidden});
          window.fetchWithTimeout = async (url,options) => {
            if (url.endsWith('/quota/reset')) {
              const request = JSON.parse(options.body);
              if (request.ref !== String(2).padStart(64,'0')) throw Error('wrong reset request');
              phases.push(request.phase);
              return {ok:true,data:{resetStatus:'preview',resetAvailable:1,resetTicket:'example'}};
            }
            if (!url.includes('/status?')) throw Error('unexpected request');
            reads.push(url.includes('refresh=1') ? 'force' : 'read');
            if (pause) {
              pause = false;
              await new Promise(r => release=r);
            }
            if (offline) throw Error('offline');
            const data = structuredClone(base);
            const quota = data.cliproxyStacks[0].quotaSummary;
            quota.accounts = accounts.map(id => ({
              ...quota.accounts[0],label:'Example '+id,resetRef:String(id).padStart(64,'0')
            }));
            quota.codexAccounts = accounts.length;
            return {ok:true,data};
          };
          const target = id => document.querySelector('[data-reset-account="' + String(id).padStart(64,'0') + '"]');
          const update = async () => { await load(true); await frame(); };
          try {
            // An identical warning can return after a quiet period or a failed read.
            const warning = {target:scopedPoolId,title:'Example recurring alert',severity:'bad'};
            const alerted = () => els.alertList.textContent.includes(warning.title);
            base.alerts = [warning];
            await update();
            if (!alerted()) throw Error('missing initial warning');
            base.alerts = [];
            await update();
            if (alerted() || !scopedAlertPanel.hidden) throw Error('stale alert');
            base.alerts = [warning];
            await update();
            if (!alerted() || scopedAlertPanel.hidden) throw Error('lost recurring warning');
            offline = true;
            await update();
            if (!els.syncStatus.classList.contains('bad')) throw Error('failed read');
            offline = false;
            await update();
            if (!alerted() || els.syncStatus.classList.contains('bad')) throw Error('alert after reconnect');
            document.querySelector('.quota-account-details summary').click();
            await frame();
            target(2).focus();
            accounts = [2,1,3];
            await update();
            if (document.activeElement !== target(2)) throw Error('wrong account after reordering');
            accounts = [1,3];
            await update();
            if (target(2) || document.activeElement !== document.querySelector('.quota-account-details summary'))
              throw Error('focus followed another account after removal');
            accounts = [2,1,3];
            await update();
            target(2).focus();
            target(2).click();
            await frame();
            if (!document.getElementById('reset-apply')) throw Error('no preview');
            workspaceNavigate('usage',null,false);
            if (document.getElementById('reset-apply')) throw Error('reset followed navigation');
            workspaceNavigate('pools',null,false);
            target(2).focus();
            target(2).click();
            await frame();
            accounts = [1,3];
            await update();
            document.getElementById('reset-apply').click();
            await frame();
            closeModal();
            if (phases.join() !== 'preview,preview' || !document.activeElement.matches('summary'))
              throw Error('missing reset target');
            accounts = Array.from({length:125}, (_,i)=>i+1);
            await update();
            const list = () => document.querySelectorAll('.quota-account-row');
            const turn = step => document.querySelector('[data-page-step="' + step + '"]');
            const query = document.querySelector('.quota-account-filters input');
            const range = document.querySelector('[data-quota-range]');
            const input = el => el.dispatchEvent(new Event('input',{bubbles:true}));
            if (list().length !== 40 || target(41) || range.hidden || range.options.length !== 4)
              throw Error('first quota page');
            turn(1).click();
            if (list().length !== 40 || !target(41) || target(40) ||
                document.activeElement !== range || range.selectedIndex !== 1)
              throw Error('next quota page');
            await update();
            const traffic = reads.length;
            if (!target(41) || !range.isConnected || range.selectedIndex !== 1)
              throw Error('quota page lost on refresh');
            range.selectedIndex = 3;
            input(range);
            if (list().length !== 5 || !target(125) || turn(1)) throw Error('last quota page');
            turn(-1).click();
            if (!target(81) || list().length !== 40) throw Error('previous quota page');
            query.value = '125  EXAMPLE';
            input(query);
            if (list().length !== 1 || !target(125) || !range.hidden || turn(-1))
              throw Error('search outside first page');
            query.value = '';
            input(query);
            if (list().length !== 40 || !turn(1) || reads.length !== traffic || !target(1))
              throw Error('quota filter changed scope or caused a read');
            range.selectedIndex = 3;
            input(range);
            accounts.length = 53;
            await update();
            if (list().length !== 13 || !target(53) || range.selectedIndex !== 1)
              throw Error('quota page not clamped');
            for (const mode of ['hidden','delayed','coalesced']) {
              reads.length = 0;
              pause = true;
              const before = load();
              if (mode === 'hidden') { load(true); load(true); }
              change(true);
              if (mode === 'hidden') {
                release();
                await before;
                if (reads.join() !== 'read') throw Error('background refresh');
              }
              change(false);
              await accessCheck.promise;
              await frame();
              if (mode === 'coalesced') { load(true); load(true); }
              if (mode !== 'hidden') release();
              await before;
              await loadPromise;
              clearInterval(workspacePoll);
              const expected = mode === 'delayed' ? 'read,read' : 'read,force';
              if (reads.join() !== expected) throw Error(mode + ' reads: ' + reads.join());
            }
          } finally {
            delete document.hidden;
            window.fetchWithTimeout = original;
          }
        }""")
        assert not errors and not api.saved and not api.probes
        assert all(method == "GET" and status == 200 for method, _, status in calls)


def inspect_managed_logins(browser):
    """Use the real Deck portal with synthetic CPA offers. Never follow an external URL."""
    from unittest.mock import Mock, patch
    from tests import test_managed as fixture
    from tests.pool_portal import portal
    from tests.test_codex_login import STATE, DEVICE_PAGES, BROWSER_PAGES, login_offer

    server = fixture.server
    for english, width in ((False, 1100), (True, 360)):
        call = Mock()
        with (
            portal(browser, english=english) as (page, url, test, api, calls, errors),
            patch.object(server, "CODEX_LOGINS", server.codex_login.Logins()),
            patch.object(server, "pool_cpa_call", return_value=call),
        ):
            page.set_viewport_size({"width": width, "height": 780})
            test.restrict("single")
            page.goto(url)
            expect(page.locator("#upstreamShortcut:not([hidden])")).to_have_count(1)
            expect(page.locator("[data-pool-tool=accounts]")).to_have_count(0)
            panel = page.locator(".codex-connect")

            client_hint = "client ID, secret and version" if english else "客户端 ID、密钥和版本"

            def select_service(provider):
                before = call.call_count
                start = upstream_login(page)
                expect(page.locator(".pool-tool .tool-directory")).to_be_empty()
                assert not any("upstream" in path for _, path, _ in calls)
                start.click()
                expect(panel.locator("option")).to_have_count(10)
                picker = panel.locator("select")
                picker.select_option("google-ultra")
                expect(panel.locator("p")).to_contain_text(client_hint)
                picker.select_option(provider)
                if provider != "google-ultra":
                    expect(panel.locator("p")).not_to_contain_text(client_hint)
                assert call.call_count == before

            # A rejected start does not identify the cause. Show the setup
            # requirement without forwarding any details from the provider.
            select_service("google-ultra")
            call.return_value = dict(status="error", error="internal-only-detail")
            panel.locator("[type=submit]").click()
            expect(panel).to_contain_text("could not start" if english else "暂时无法发起授权")
            expect(panel).to_contain_text(client_hint)
            expect(panel).not_to_contain_text("internal-only-detail")
            expect(panel.locator("a,code,input")).to_have_count(0)
            call.assert_called_once()
            page.locator("#modalClose").click()
            opener = page.locator("#upstreamView [data-codex-pool]")
            expect(opener).to_be_focused()

            def choose(provider):
                before = call.call_count
                select_service(provider)
                offer = login_offer(provider, port=8317)
                call.return_value = offer
                panel.locator("[type=submit]").click()
                link = panel.locator("a")
                expect(link).to_have_attribute("href", offer["url"])
                expect(link).to_have_attribute("referrerpolicy", "no-referrer")
                expect(link).to_have_attribute("rel", "noopener noreferrer")
                assert call.call_count == before + 1
                assert panel.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
                if english:
                    english_ui(page)

            for provider in [*BROWSER_PAGES, *DEVICE_PAGES]:
                choose(provider)
                before = call.call_count
                if provider in BROWSER_PAGES:
                    destination = BROWSER_PAGES[provider][1].replace(":8400/", ":8317/")
                    expect(panel.locator("input")).to_have_attribute(
                        "placeholder", destination + "?…"
                    )
                    panel.locator("input").fill(destination + "?code=sample&state=" + STATE)
                    call.return_value = dict(status="ok")
                    panel.locator("[type=submit]").click()
                    expect(panel.locator("input")).to_have_count(0)
                else:
                    expect(panel.locator("input")).to_have_count(0)
                    expect(panel.locator("code")).to_have_text("SAMPLE-1")
                    call.return_value = dict(status="wait")
                    check = panel.locator(".device-actions button").last
                    check.click()
                    expect(panel.locator("[role=status]")).to_contain_text("CPA")
                    expect(panel.locator("code")).to_have_text("SAMPLE-1")
                    call.return_value = dict(status="ok")
                    check.click()
                expect(panel).to_contain_text(
                    ("unconfirmed" if english else "尚未确认")
                    if provider == "codex"
                    else ("completion" if english else "已返回完成")
                )
                if provider in BROWSER_PAGES:
                    # The field disappears before the status GET is dispatched.
                    # Only the resulting message confirms the full exchange.
                    sent = call.call_args_list[before:]
                    assert [c.args[1] for c in sent] == ["POST", "GET"]
                    assert sent[0].args[2] == dict(provider=provider, state=STATE, code="sample")
                expect(panel.locator("code,a,input")).to_have_count(0)
                assert not any(
                    token in page.evaluate("JSON.stringify([localStorage,sessionStorage])")
                    for token in (STATE, "SAMPLE-1")
                )
                page.locator("#modalClose").click()
            choose("xai")
            call.return_value = dict(status="ok", cancelled=True)
            panel.locator(".device-actions button").first.click()
            expect(panel).to_contain_text("cancel" if english else "取消")
            page.locator("#modalClose").click()
            assert sum(c.args[1] == "DELETE" for c in call.call_args_list) == 1
            assert sum(c.args[1] == "POST" for c in call.call_args_list) == len(BROWSER_PAGES)
            # A full reload loses the browser's response. Reopening the same
            # provider may only check or cancel. It must never redisplay an offer.
            for provider in ("meta", "google-ultra"):
                choose(provider)
                before = call.call_count
                page.reload()
                select_service(provider)
                panel.locator("[type=submit]").click()
                expect(panel).to_contain_text("already started" if english else "已有同一服务")
                expect(panel.locator("code,a,input")).to_have_count(0)
                assert call.call_count == before
                if provider == "meta":
                    call.return_value = dict(status="error", error="unknown or expired state")
                    panel.locator("button").last.click()
                    expect(panel).to_contain_text("unconfirmed" if english else "未确认登录结果")
                else:
                    call.return_value = dict(status="ok", cancelled=True)
                    panel.locator("button").first.click()
                    expect(panel).to_contain_text("cancel" if english else "取消")
                    assert call.call_args.args[1] == "DELETE"
                assert call.call_count == before + 1
                page.locator("#modalClose").click()
            choose("kimi")
            test.accounts["single@example.com"]["enabled"] = False
            assert not page.evaluate("verifyManagementAccess()")
            expect(panel).to_have_count(0)
            expect(page.locator("[data-codex-pool], .tool-tabs")).to_have_count(0)
            expect(page.locator("#upstreamShortcut")).to_be_hidden()
            assert not any("upstream" in path for _, path, _ in calls)
            assert not errors, errors


def inspect_pool_tools(browser):
    """The existing HTTP gateway supplies proofs. No external provider or user traffic."""
    from cpa_deck.managed.deck_providers import TYPES
    from tests.pool_portal import portal
    from cpa_deck.permissions import LEGACY_DAILY, POOL_DEFAULTS, expand

    editable = (*LEGACY_DAILY, "accountEnable")

    with portal(browser) as (page, path, test, api, calls, errors):
        modal = page.locator(".pool-tool")

        def control(name):
            return modal.locator(f"[data-tool-action={name}]")

        def expand_action(button):
            row = button.locator("xpath=ancestor::details[1]")
            if row.get_attribute("open") is None:
                row.locator("summary").click()
            expect(button).to_be_visible()

        def choose(name):
            button = control(name).first
            if name in ("provider-reveal", "provider-models", "provider-append", "provider-edit"):
                expand_action(button)
            button.click()

        def grant(*actions, live=False):
            if live:
                # The unprivileged view has no per-key limit requests or cached amounts.
                assert page.evaluate("!keyLimitsByPool.size && !keyLimitsRequests.size")
                test.restrict("single", *actions)
                with page.expect_navigation(wait_until="domcontentloaded"):
                    page.evaluate("void verifyManagementAccess()")
            else:
                # Unload the previous case before changing the mock identity.
                page.goto("about:blank")
                test.restrict("single", *actions)
                page.goto(url)
            page.wait_for_function("() => !!lastPayload && !!workspacePool")
            assert set(page.evaluate("operationGrants")) == set(expand(actions)) | set(
                POOL_DEFAULTS
            )
            if live:
                page.evaluate("workspaceNavigate('pools')")
            for selector in ("#nativeConsole", "#nativeBilling", "#nativeKeeper"):
                expect(page.locator(selector)).to_be_hidden()
                assert not page.locator(selector).get_attribute("href")

        def opened(name):
            expect(control(name).first).to_be_visible()
            assert not errors, errors
            fits(page)
            assert modal.evaluate("el=>el.scrollWidth <= el.clientWidth+1")

        def opened_result():
            expect(modal.locator(".tool-result")).to_be_visible()
            opened("back")
            expect(page.locator("#modalBackdrop")).to_be_hidden()

        def close():
            leave_upstream(page)
            expect(modal).to_have_count(0)

        for english in (False, True):
            url = path + ("?lang=en" if english else "")
            page.set_viewport_size(dict(width=390, height=812))
            grant()
            upstream_login(page)
            expect(page.locator(".pool-tool .tool-directory")).to_be_empty()
            switch_upstream(page, "providers")
            expect(page.locator(".tool-tabs [data-pool-tool=accounts]")).to_have_count(1)
            expect(page.locator("[data-codex-pool]")).to_have_count(0)
            opened("provider-add")
            expect(control("provider-append").first).to_have_count(1)
            for name in ("edit", "test", "models", "delete", "reveal"):
                expect(control("provider-" + name)).to_have_count(0)
            close()
            page.evaluate("workspaceNavigate('guide')")
            guide = page.locator("#guideView")
            expect(guide).to_contain_text("Provider keys" if english else "供应商 Key")
            page.evaluate("workspaceNavigate('members')")
            page.locator("details.member-person summary").first.click()
            expect(page.locator("[data-member-key]")).to_have_count(1)
            for selector in ("create", "delete", "budget", "reveal"):
                expect(page.locator(f"[data-member-key-{selector}]")).to_have_count(0)
            before = len(calls)
            grant(*editable, live=True)
            expect(page.locator("#upstreamShortcut:not([hidden])")).to_have_count(1)
            assert not any("upstream" in item[1] for item in calls[before:])
            count = len(api.probes)
            open_upstream(page, "providers")
            opened("provider-add")
            assert api.provider not in modal.inner_text()
            summary = modal.locator(".provider-record > summary").first
            expect(summary).to_be_visible()
            expect(modal.locator(".provider-record[open]")).to_have_count(0)
            expect(control("provider-reveal").first).to_be_hidden()
            reads = len(api.native)
            control("provider-add").press("Tab")
            expect(summary).to_be_focused()
            page.keyboard.press("Shift+Tab")
            expect(control("provider-add")).to_be_focused()
            page.keyboard.press("Tab")
            expect(summary).to_be_focused()
            page.keyboard.press("Enter")
            expect(control("provider-reveal").first).to_be_visible()
            summary.press("Space")
            expect(control("provider-reveal").first).to_be_hidden()
            assert len(api.native) == reads and len(api.probes) == count
            if english:
                english_ui(page)
            for width in (320, 375, 1080):
                page.set_viewport_size(dict(width=width, height=728))
                expand_action(control("provider-reveal").first)
                opened("provider-reveal")
            choose("provider-reveal")
            expect(modal.locator("[name=displaySecret]")).to_have_count(0)
            choose("confirm")
            expect(modal.locator("[name=displaySecret]")).to_have_value(api.provider)
            page.evaluate("window.dispatchEvent(new Event('pagehide'))")
            expect(modal.locator("[name=displaySecret]")).to_have_count(0)
            expect(modal.locator(".tool-result")).to_be_visible()
            assert api.provider not in page.content()
            close()
            open_upstream(page, "providers")
            choose("provider-add")
            key = modal.locator("[name=apiKey]")
            kind = modal.locator("[name=type]")
            model = modal.locator("[name=model]")
            expect(key).to_have_attribute("type", "password")
            assert kind.locator("option").evaluate_all("els=>els.map(o=>o.value)") == list(TYPES)
            key.fill("sample-temporary")
            kind.select_option("gemini")
            expect(key).to_have_value("")
            expect(modal.locator("[name=name]")).to_be_hidden()
            kind.select_option("deepseek")
            expect(modal.locator(".provider-editor h2")).to_have_text(
                "Add provider" if english else "添加供应商"
            )
            expect(modal.locator(".provider-endpoint")).to_contain_text("api.deepseek.com")
            group = modal.locator("[name=name]")
            expect(group).to_have_value("DeepSeek")
            trial = modal.locator(".provider-test > summary")
            expect(model).to_be_hidden()
            for width in (320, 375, 1080):
                page.set_viewport_size(dict(width=width, height=728))
                opened("provider-review")
                a, b = kind.bounding_box(), group.bounding_box()
                if width < 561:
                    assert b["y"] >= a["y"] + a["height"]
                else:
                    assert abs(a["y"] - b["y"]) < 2 and b["x"] >= a["x"] + a["width"]
                trial.click()
                opened("try-model")
                trial.click()
                expect(model).to_be_hidden()
            assert len(api.probes) == count
            key.fill("sample-form")
            trial.click()
            model.fill("sample-form")
            choose("try-model")
            expect(control("confirm")).to_have_count(0)
            expect(key).to_have_value("sample-form")
            assert len(api.probes) == count
            choose("fetch-models")
            expect(control("select-downstream")).to_have_attribute("aria-pressed", "true")
            catalog_field = modal.locator("[name=models]")
            expect(catalog_field).to_be_hidden()
            expect(catalog_field).to_have_value("")
            choose("choose-model")
            expect(catalog_field).to_have_value(api.model)
            expect(model).to_have_value("sample-form")
            expect(control("choose-model").first).to_have_attribute("aria-pressed", "true")
            choose("choose-model")
            expect(catalog_field).to_have_value("")
            choose("select-test")
            choose("choose-model")
            expect(model).to_have_value(api.model)
            expect(catalog_field).to_have_value("")
            choose("select-downstream")
            choose("choose-model")
            expect(catalog_field).to_have_value(api.model)
            choose("try-model")
            opened("confirm")
            assert len(api.probes) == count + 1
            choose("cancel")
            expect(key).to_have_value("sample-form")
            choose("try-model")
            choose("confirm")
            opened_result()
            expect(modal).to_contain_text(api.model)
            assert len(api.probes) == count + 2 and api.probes[-1][0] == "POST"
            assert api.generated not in modal.inner_text()
            choose("resume-fill")
            expect(key).to_have_value("sample-form")
            expect(model).to_have_value(api.model)
            expect(modal.locator("[name=models]")).to_have_value(api.model)
            assert len(api.probes) == count + 2
            key.fill("demo-from-form")
            expect(model).to_have_value("")
            expect(control("choose-model")).to_have_count(0)
            expect(catalog_field).to_have_value(api.model)
            modal.locator(".provider-manual > summary").click()
            modal.locator("[name=models]").fill(api.model)
            choose("provider-review")
            opened("confirm")
            assert "demo-from-form" not in modal.inner_text()
            expect(modal.locator(".tool-review code")).to_have_text(api.model)
            choose("confirm")
            opened_result()
            choose("back")
            expect(control("provider-edit")).to_have_count(2)
            expand_action(control("provider-delete").last)
            control("provider-delete").last.click()
            opened("confirm")
            choose("confirm")
            opened_result()
            assert len(api.groups[api.family]) == 2
            close()
            open_upstream(page, "providers")
            choose("provider-models")
            choose("choose-model")
            choose("saved-test")
            choose("confirm")
            opened_result()
            assert len(api.probes) == count + 4
            close()

            open_upstream(page, "accounts")
            opened("account-models")
            expect(control("account-delete")).to_have_count(0)
            choose("account-models")
            expect(modal).to_contain_text(api.model)
            choose("back")
            choose("account-edit")
            modal.locator("[name=note]").fill("Example edit" if english else "Example note")
            choose("edit-review")
            choose("confirm")
            opened_result()
            choose("back")
            choose("account-status")
            choose("confirm")
            opened_result()
            assert api.files[0]["disabled"]
            choose("back")
            choose("account-status")
            choose("confirm")
            opened_result()
            assert not api.files[0]["disabled"]
            choose("back")
            saved = len(api.saved)
            choose("account-test")
            opened("confirm")
            assert len(api.saved) == saved
            choose("confirm")
            opened_result()
            assert len(api.saved) == saved + 1
            assert api.saved[-1] == api.files[0]["auth_index"]
            close()
            page.evaluate("workspaceNavigate('members')")
            page.locator("details.member-person summary").first.click()
            page.wait_for_function("""() => {
              const pool = String(workspacePool);
              return keyLimitsByPool.get(pool)?.data?.pool === pool &&
                !keyLimitsRequests.has(pool) && !accessCheck;
            }""")
            page.locator("[data-member-key-reveal]").click()
            expect(modal.locator("[name=displaySecret]")).to_have_value(api.client)
            assert page.evaluate(
                """values => [localStorage,sessionStorage].every(
            store=>values.every(value=>!JSON.stringify(store).includes(value)))""",
                [api.client, api.provider, "demo-from-form", "sample-form"],
            )
            test.restrict("single")
            with page.expect_navigation(wait_until="domcontentloaded"):
                page.evaluate("void verifyManagementAccess()")
            page.wait_for_function("() => !!lastPayload && operationGrants?.length===3")
            assert set(page.evaluate("operationGrants")) == set(POOL_DEFAULTS)
            expect(page.locator("[name=displaySecret], [data-member-key-reveal]")).to_have_count(0)
            assert not errors, errors
        # Each optional grant still has its own usable control and no neighboring write.
        for right, expected in (
            (
                "providers",
                {
                    "provider-add",
                    "provider-edit",
                    "provider-append",
                    "provider-reveal",
                    "provider-delete",
                },
            ),
            ("models", {"account-models", "provider-add", "provider-models"}),
            ("test", set()),
            ("testSaved", {"account-test", "provider-test"}),
            ("accounts", {"account-status", "account-edit"}),
            ("deleteAccounts", {"account-delete"}),
        ):
            grant(right)
            visible = set()
            for source in ("accounts", "providers"):
                if source == "accounts" and right not in (
                    "models",
                    "testSaved",
                    "accounts",
                    "deleteAccounts",
                ):
                    continue
                open_upstream(page, source)
                modal.locator("[data-tool-action]").first.wait_for(state="attached")
                rows = modal.locator(".provider-record > summary")
                if rows.count():
                    rows.first.click()
                modal.locator("[data-tool-action]:visible").first.wait_for()
                visible.update(
                    modal.locator("[data-tool-action]").evaluate_all(
                        "xs=>xs.map(el=>el.dataset.toolAction)"
                    )
                )
                if right != "providers":
                    assert not modal.locator("[name=displaySecret]").count()
                if right == "test" and source == "providers":
                    choose("provider-add")
                    expect(control("try-model")).to_have_count(1)
                    expect(control("fetch-models")).to_have_count(0)
                close()
            assert visible == expected | {"provider-add", "provider-append"}, (right, visible)
        original_groups = api.groups
        original_account = test.accounts["single@example.com"]
        api.official_groups()

        def profile(name, locale):
            page.goto("about:blank")
            test.accounts["single@example.com"] = original_account
            test.preset("single", name)
            page.goto(url)
            page.wait_for_function("() => !!lastPayload && !!workspacePool")
            expect(page.locator("html")).to_have_attribute("lang", locale)

        api.groups["vertex"] = [{"keys": [{"api-key": "fixture-vertex"}]}]
        for lang, locale in (("zh", "zh-CN"), ("en", "en-US")):
            # The preceding checks leave English selected in this browser.
            url = f"{path}?lang={lang}"
            profile("daily", locale)
            open_upstream(page, "providers")
            expect(page.locator(".tool-tabs [data-pool-tool=routeView]")).to_have_count(0)
            opened("provider-add")
            expect(control("provider-models")).to_have_count(4)
            expect(control("provider-test")).to_have_count(4)
            expect(control("provider-append")).to_have_count(5)
            for action in ("provider-edit", "provider-delete", "provider-reveal"):
                expect(control(action)).to_have_count(0)
            headings = modal.locator(".provider-record > summary")
            expect(headings.filter(has_text="Codex (Responses)").first).to_contain_text("DeepSeek")
            expect(modal).to_contain_text("GLM")
            expect(modal).to_contain_text("Kimi")
            expect(modal).not_to_contain_text("fixture-")
            expect(modal.locator(".provider-actions:visible")).to_have_count(0)
            control("provider-add").press("Tab")
            expect(headings.first).to_be_focused()
            page.keyboard.press("Enter")
            actions = modal.locator(".provider-record[open] .provider-actions button")
            expect(actions.first).to_be_visible()
            actions.last.press("Tab")
            expect(headings.nth(1)).to_be_focused()
            page.keyboard.press("Space")
            expect(modal.locator(".provider-record[open]")).to_have_count(1)
            expect(modal.locator(".provider-actions").nth(1)).to_be_visible()
            if lang == "en":
                english_ui(page)
            for width in (320, 390, 760, 1280):
                page.set_viewport_size(dict(width=width, height=780))
                opened("provider-add")
                check_button_row(page, ".tool-tabs")
                layout_sample(page, "providers")
            choose("provider-add")
            types = modal.locator("[name=type]")
            expect(types.locator("option[value=vertex]")).to_have_count(0)
            types.select_option("glm")
            expect(modal).to_contain_text("open.bigmodel.cn")
            modal.locator("[name=apiKey]").fill("fixture-not-submitted")
            types.select_option("deepseekCodex")
            expect(modal.locator("[name=apiKey]")).to_have_value("")
            expect(modal).to_contain_text("api.deepseek.com")
            modal.locator("[name=apiKey]").fill("fixture-not-submitted")
            choose("provider-review")
            expect(control("confirm")).to_have_count(0)
            expect(modal.locator("[name=models]")).to_be_visible()
            close()
            profile("lead", locale)
            open_upstream(page, "routeView")
            strategy = modal.locator("select[name=strategy]")
            expect(strategy).to_have_value("round-robin")
            session = control("affinity")
            details = modal.locator("#session-options")
            ttl = details.locator("[name=ttl]")
            start = len(api.native)
            expect(session).not_to_be_checked()
            expect(details).to_be_hidden()
            session.press("Space")
            expect(details).to_be_visible()
            expect(page.locator("#refreshBtn")).to_be_disabled()
            expect(ttl).to_have_value("1h")
            ttl.fill("0s")
            choose("session-review")
            expect(control("confirm")).to_have_count(0)
            expect(ttl).to_be_focused()
            choose("session-reset")
            expect(session).not_to_be_checked()
            expect(details).to_be_hidden()
            expect(page.locator("#refreshBtn")).to_be_enabled()
            session.click()
            expect(ttl).to_have_value("1h")
            ttl.fill("30m")
            details.locator("[name=subagents]").select_option("false")
            expect(details.locator("[name=subagents] option:checked")).to_have_text(
                "Off" if lang == "en" else "已关闭"
            )
            details.locator("[name=rebind]").select_option("quota")
            for width in (390, 1280):
                page.set_viewport_size(dict(width=width, height=780))
                fits(page)
                session.scroll_into_view_if_needed()
                layout_sample(page, "session")
            choose("session-review")
            expect(modal.locator(".tool-review")).to_contain_text("30m")
            choose("cancel")
            expect(ttl).to_have_value("30m")
            expect(session).to_be_checked()
            assert not api.routing["session-affinity"] and len(api.native) == start
            choose("session-review")
            choose("confirm")
            opened_result()
            assert [m for m, _ in api.native[start:] if m != "GET"] == ["PATCH"]
            assert api.routing["session-affinity"] and api.routing["session-affinity-ttl"] == "30m"
            assert api.routing["session-affinity-subagents"] is False
            assert api.routing["session-affinity-rebind-on"] == "quota"
            choose("back")
            expect(session).to_be_checked()
            expect(ttl).to_have_value("30m")
            session.click()
            expect(details).to_be_hidden()
            choose("session-review")
            choose("confirm")
            opened_result()
            assert not api.routing["session-affinity"]
            assert api.routing["session-affinity-ttl"] == "30m"
            api.routing.update(
                {
                    "session-affinity-ttl": "1h",
                    "session-affinity-subagents": True,
                    "session-affinity-rebind-on": "any",
                }
            )
            choose("back")
            expect(session).not_to_be_checked()
            records = modal.locator(".route-list .tool-record")
            expect(records).to_have_count(7)
            expect(control("route-priority")).to_have_count(0)
            expect(modal.locator("[name=priority], [name=weight]")).to_have_count(0)
            expect(control("route-sort")).to_have_count(0)
            expect(modal).not_to_contain_text("Priority" if lang == "en" else "优先级")
            for width in (320, 768, 1280):
                page.set_viewport_size(dict(width=width, height=780))
                opened("mode-review")
            if lang == "en":
                english_ui(page)
            weights = modal.locator("[name=new-weight]")
            strategy.select_option("weighted-round-robin")
            expect(weights).to_have_count(7)
            expect(weights.first).to_have_value("")
            weights.first.fill("3")
            choose("mode-review")
            expect(control("confirm")).to_have_count(0)
            strategy.select_option("round-robin")
            expect(weights).to_have_count(0)
            strategy.select_option("weighted-round-robin")
            expect(weights.first).to_have_value("")
            page.set_viewport_size(dict(width=320, height=780))
            opened("mode-review")
            for field in weights.all():
                field.fill("1")
            if lang == "en":
                english_ui(page)
            choose("mode-review")
            opened("confirm")
            choose("cancel")
            assert api.routing["strategy"] == "round-robin"
            weights.first.fill("2")
            choose("mode-review")
            step = modal.locator(".tool-review > strong")
            for index in (1, 2, 3):
                expected = f"Item {index} of 3" if lang == "en" else f"第 {index} / 3 项"
                expect(step).to_have_text(expected)
                expect(modal).not_to_contain_text("Priority" if lang == "en" else "优先级")
                assert api.routing["strategy"] == "round-robin"
                tiers = [0, 1] if index == 3 else [1, 1]
                assert [file["priority"] for file in api.files] == tiers
                choose("confirm")
            expect(step).to_contain_text("→")
            assert api.files[0]["weight"] == 2
            assert [file["priority"] for file in api.files] == [0, 0]
            assert api.routing["strategy"] == "round-robin"
            choose("cancel")
            expect(strategy).to_have_value("round-robin")
            expect(weights).to_have_count(0)
            strategy.select_option("weighted-round-robin")
            expect(weights.first).to_have_value("")
            for i, field in enumerate(weights.all()):
                field.fill("1" if i else "2")
            choose("mode-review")
            expect(step).to_contain_text("→")
            choose("confirm")
            opened_result()
            choose("back")
            current = records.locator("[name=weight]")
            expect(current).to_have_count(7)
            expect(current.first).to_have_value("2")
            expect(control("route-review").first).to_be_hidden()
            current.first.fill("7")
            expect(current.nth(1)).to_be_disabled()
            expect(strategy).to_be_disabled()
            opened("route-review")
            choose("weight-reset")
            expect(current.first).to_have_value("2")
            expect(current.nth(1)).to_be_enabled()
            strategy.select_option("round-robin")
            expect(current).to_have_count(0)
            choose("mode-review")
            choose("confirm")
            opened_result()
            choose("back")
            expect(strategy).to_have_value("round-robin")
            assert api.files[0]["weight"] == 2
            # Sorting is available before applying fill-first. Saving the mode
            # must never implicitly authorize a write to an upstream.
            strategy.select_option("fill-first")
            opened("route-down")
            rows = modal.locator(".route-order li")
            choose("route-down")
            expect(rows.nth(1)).to_have_attribute("data-order-index", "0")
            choose("mode-review")
            opened("confirm")
            choose("cancel")
            assert api.routing["strategy"] == "round-robin"
            expect(rows.nth(1)).to_have_attribute("data-order-index", "0")
            choose("mode-review")
            choose("confirm")
            expect(modal.locator(".tool-review")).to_contain_text(
                "Fill first is active." if lang == "en" else "已切换为优先填满"
            )
            assert api.routing["strategy"] == "fill-first"
            assert [item["priority"] for item in api.files] == [0, 0]
            choose("cancel")
            expect(strategy).to_have_value("fill-first")
            close()
            del api.files[0]["weight"]
            open_upstream(page, "routeView")
            expect(strategy).to_have_value("fill-first")
            expect(control("route-sort")).to_have_count(0)
            for width in (1280, 768, 390, 320):
                page.set_viewport_size(dict(width=width, height=780))
                opened("route-down")
                layout_sample(page, "order")
                assert rows.evaluate_all("""els => els.every(el => {
                    const [up,down] = [...el.querySelectorAll('button')].map(b => b.getBoundingClientRect());
                    const same = a => Math.abs(up[a] - down[a]) <= 1;
                    return same('width') && same('height') && (same('top') || same('left')) &&
                      up.width >= 44 && up.height >= 44 && (down.top >= up.bottom || down.left >= up.right);
                })"""), (lang, width)
                assert rows.first.evaluate("row=>row.scrollWidth <= row.clientWidth+1")
            expect(control("order-review")).to_be_disabled()
            expect(rows.first).to_have_attribute("data-order-index", "0")
            choose("route-down")
            expect(rows.nth(1)).to_have_attribute("data-order-index", "0")
            expect(control("order-review")).to_be_enabled()
            if lang == "en":
                english_ui(page)
            choose("order-review")
            opened("confirm")
            choose("cancel")
            expect(rows.nth(1)).to_have_attribute("data-order-index", "0")
            rows.first.evaluate("row => row.scrollIntoView({block:'center'})")
            grip = rows.nth(1).locator(".route-grip")
            grip.drag_to(rows.first.locator(".route-grip"), target_position={"x": 8, "y": 4})
            expect(rows.first).to_have_attribute("data-order-index", "0")
            expect(control("order-review")).to_be_disabled()
            assert [item["priority"] for item in api.files] == [0, 0]
            close()
            # A fully sortable pool still needs model search and paging,
            # even before the operator mounts a large order editor.
            files, groups = api.files, api.groups
            api.groups = {api.family: groups[api.family]}
            api.files = [
                dict(
                    files[0],
                    name=f"route-{i}.json",
                    id=f"route-{i}.json",
                    auth_index=f"{i:016x}",
                )
                for i in range(101)
            ]
            open_upstream(page, "routeView")
            opened("route-sort")
            expect(rows).to_have_count(0)
            expect(records).to_have_count(40)
            choose("more-routes")
            expect(records).to_have_count(80)
            query = modal.locator("[name=route-filter]")
            query.fill("route-100.json")
            expect(records).to_have_count(1)
            query.fill(api.model)
            expect(records).to_have_count(len(api.groups[api.family]))
            expect(records.first).to_contain_text("Example North")
            choose("route-sort")
            expect(rows).to_have_count(101 + len(api.groups[api.family]))
            expect(query).to_have_count(0)
            expect(control("order-review")).to_be_disabled()
            choose("route-browse")
            expect(query).to_have_value(api.model)
            expect(rows).to_have_count(0)
            close()
            api.files, api.groups = files, groups
            for file in api.files:
                file["priority"] = 1
            api.routing["strategy"] = "round-robin"
            page.set_viewport_size(dict(width=1280, height=780))
            open_upstream(page, "providers")
            expand_action(control("provider-edit").first)
            opened("provider-edit")
            expect(control("provider-edit")).to_have_count(5)
            expect(control("provider-delete")).to_have_count(5)
            expect(control("provider-reveal")).to_have_count(5)
            expand_action(control("provider-edit").last)
            control("provider-edit").last.click()
            opened("provider-review")
            expect(control("fetch-models")).to_have_count(0)
            expect(control("try-model")).to_have_count(0)
            close()
        page.goto("about:blank")
        test.accounts["single@example.com"] = original_account
        api.groups = original_groups
        # Adding a key shows a masked suffix, but never grants access to the secret.
        original = api.groups[api.family][0]
        api.groups[api.family].append(dict(original, keys=[{"api-key": "example-same-title"}]))
        grant("testSaved")
        before_probes = len(api.probes)
        open_upstream(page, "providers")
        expect(control("provider-test")).to_have_count(2)
        expect(modal).to_contain_text("••••")
        expect(modal).not_to_contain_text("example-same-title")
        expect(control("provider-reveal")).to_have_count(0)
        expand_action(control("provider-test").nth(1))
        control("provider-test").nth(1).click()
        modal.locator("[name=model]").fill(api.model)
        choose("saved-test")
        opened("confirm")
        expect(modal).to_contain_text("Group 2" if english else "第 2 组")
        assert len(api.probes) == before_probes
        close()
        api.groups[api.family].pop()
        grant(*editable)
        # A short ID can appear after a full page of longer variants.
        before_probes = len(api.probes)
        api.model_ids = [f"{api.model}-{i}" for i in range(160)] + [api.model]
        open_upstream(page, "providers")
        choose("provider-add")
        kind.select_option("deepseek")
        key.fill("sample-correctable")
        choose("fetch-models")
        choices = control("choose-model")
        expect(choices).to_have_count(80)
        choose("more-models")
        expect(choices.nth(80)).to_be_focused()
        choose("more-models")
        expect(choices).to_have_text(api.model_ids)
        pattern = modal.locator("[name=filterModels]")
        pattern.fill("does-not-exist")
        expect(choices).to_have_count(0)
        pattern.fill(api.model.upper())
        expect(choices.first).to_have_text(api.model)
        expect(model).to_be_hidden()
        choose("select-test")
        choose("choose-model")
        expect(model).to_have_value(api.model)
        expect(model).to_be_visible()
        expect(modal.locator("[name=models]")).to_have_value("")
        assert len(api.probes) == before_probes + 1
        # A definite refusal can return to the form. The confirmation ticket
        # is spent. A server failure must not be presented as a safe retry.
        failures = len(calls)
        for i, status in enumerate((401, 429, 503)):
            api.rejection = status
            choose("try-model")
            opened("confirm")
            assert len(api.probes) == before_probes + 1 + i
            choose("confirm")
            opened_result()
            assert len(api.probes) == before_probes + 2 + i
            assert api.private not in modal.inner_text()
            expect(control("confirm")).to_have_count(0)
            if status < 500:
                choose("resume-fill")
                expect(key).to_have_value("sample-correctable")
                expect(model).to_have_value(api.model)
                expect(control("confirm")).to_have_count(0)
            else:
                expect(control("resume-fill")).to_have_count(0)
        assert [code for _, _, code in calls[failures:] if code != 200] == [502] * 3
        assert page.evaluate("""() => [localStorage,sessionStorage].every(
            storage=>!JSON.stringify(storage).includes('sample-correctable'))""")
        close()
        api.rejection = None
        api.model_ids = [api.model, "example-2"]
        # Equal counts can hide a replacement. Review the two lists without
        # disclosing the saved key or losing the draft on cancellation.
        requests = len(api.probes)
        open_upstream(page, "providers")
        choose("provider-edit")
        expect(modal.locator("[name=apiKey]")).to_be_focused()
        catalog_field = modal.locator("[name=models]")
        catalog_field.fill("sample-replacement")
        choose("provider-review")
        expect(modal.locator(".tool-review code")).to_have_text(["sample-replacement", api.model])
        expect(modal).not_to_contain_text(api.provider)
        choose("cancel")
        expect(control("provider-review")).to_be_focused()
        expect(catalog_field).to_have_value("sample-replacement")
        assert len(api.probes) == requests
        close()
        # Large inventories share model data and filter locally. Editing one
        # credential must keep every other key and the complete model list.
        page.set_viewport_size({"width": 360, "height": 790})
        group = api.groups[api.family][0]
        group["keys"] = [{"api-key": f"example-provider-{n:04}"} for n in range(44)]
        group["models"] = [{"name": f"example-model-{n}"} for n in range(300)]
        expected_keys = [dict(row) for row in group["keys"]]
        catalog = list(group["models"])
        open_upstream(page, "providers")
        opened("more")
        list_filter = modal.locator("[name=filter]")
        expect(control("provider-edit")).to_have_count(40)
        requests = len(api.native)
        choose("more")
        expect(control("provider-edit")).to_have_count(44)
        expect(control("provider-append")).to_have_count(1)
        first_new = modal.locator(".provider-record > summary").nth(40)
        expect(first_new).to_be_focused()
        expect(first_new).to_be_in_viewport()
        last = control("provider-edit").nth(42)
        expand_action(last)
        last.click()
        choose("back")
        expect(last).to_be_focused()
        expect(last).to_be_in_viewport()
        # Replacing the configuration must not focus a new key at the old index.
        last.click()
        api.generation += 1
        choose("back")
        expect(list_filter).to_be_focused()
        assert len(api.native) == requests + 2
        requests = len(api.native)
        list_filter.fill("0042")
        expect(control("provider-edit")).to_have_count(1)
        choose("provider-edit")
        expect(modal.locator("[name=models]")).to_have_value("\n".join(m["name"] for m in catalog))
        assert modal.locator("[name=models]").evaluate("el=>el.readOnly")
        assert len(api.native) == requests
        modal.locator("[name=apiKey]").fill("sample-updated-0042")
        choose("provider-review")
        choose("confirm")
        opened_result()
        expected_keys[42] = {"api-key": "sample-updated-0042"}
        updated_group = api.groups[api.family][0]
        assert updated_group["keys"] == expected_keys and updated_group["models"] == catalog
        choose("back")
        expect(list_filter).to_have_value("0042")
        expect(control("provider-edit")).to_have_count(1)
        # A filter can hide the group's first credential. Append still has
        # one entry point, bound to the visible credential's versioned ref.
        expect(control("provider-append")).to_have_count(1)
        probes = len(api.probes)
        choose("provider-append")
        extra = "example-added-from-filter"
        modal.locator("[name=apiKey]").fill(extra)
        choose("provider-review")
        expect(modal.locator(".tool-review")).to_contain_text("0042")
        expect(modal).not_to_contain_text(extra)
        choose("confirm")
        opened_result()
        updated_group = api.groups[api.family][0]
        assert updated_group["keys"] == [*expected_keys, {"api-key": extra}]
        assert updated_group["models"] == catalog and len(api.probes) == probes
        close()
        api.files.extend(
            dict(
                api.files[0],
                name=f"demo-{i}.json",
                id=f"demo-{i}.json",
                auth_index=f"{i:016x}",
                note=f"Team {i}",
            )
            for i in range(88)
        )
        open_upstream(page, "accounts")
        list_filter.fill("demo-4.json team")
        expect(control("account-edit")).to_have_count(1)
        choose("account-edit")
        expect(modal.locator("[name=note]")).to_have_value("Team 4")
        choose("back")
        expect(list_filter).to_have_value("demo-4.json team")
        expect(control("account-edit")).to_be_focused()
        list_filter.fill("demo-4.json  CoDeX   team")
        expect(control("account-edit")).to_have_count(1)
        list_filter.fill("")
        selected = modal.locator(".tool-record").filter(has_text="demo-4.json")
        edit = selected.locator("[data-tool-action=account-edit]")
        edit.click()
        api.files.reverse()
        choose("back")
        expect(edit).to_be_focused()
        expect(edit).to_be_in_viewport()
        expect(control("account-edit")).to_have_count(40)
        choose("more")
        choose("more")
        expect(selected).to_have_count(1)
        expect(control("account-edit")).to_have_count(len(api.files))
        assert sorted(modal.locator(".tool-record strong").all_text_contents()) == sorted(
            f["name"] for f in api.files
        )
        selected.locator("[data-tool-action=account-status]").click()
        choose("cancel")
        expect(selected.locator("[data-tool-action=account-status]")).to_be_focused()
        close()
        # The final page is read-only. After Show more disappears, Shift+Tab
        # still returns to the previous actionable provider.
        page.goto("about:blank")
        test.accounts["single@example.com"] = original_account
        test.restrict("single")
        api.groups = {api.family: [dict(updated_group, keys=expected_keys[:41])]}
        page.goto(url)
        page.wait_for_function("() => !!lastPayload && !!workspacePool")
        open_upstream(page, "providers")
        opened("more")
        requests = len(api.native)
        choose("more")
        rows = modal.locator(".provider-record")
        expect(rows).to_have_count(41)
        expect(rows.last).to_be_focused()
        expect(rows.last.locator("summary, button")).to_have_count(0)
        expect(control("more")).to_have_count(0)
        page.keyboard.press("Shift+Tab")
        expect(rows.first.locator("summary")).to_be_focused()
        expect(page.locator("#modalBackdrop")).to_be_hidden()
        assert len(api.native) == requests
        close()
        assert [(m, p, s) for m, p, s in calls if s != 200] == [
            ("POST", "/ops-pool-api/spruce/upstream", 502)
        ] * 3
        assert not errors, errors
    print(
        "Managed Deck workspace, account edits, provider forms, confirmations and revocation OK",
        flush=True,
    )


def inspect_batch(browser, server, english, errors):
    from cpa_deck.permissions import ALL, BASIC, DAILY, POOL_DEFAULTS

    assert not errors, errors
    state = server.data("/ops-api/admins")
    first = next(row for row in state["accounts"] if row["email"] == MEMBER)
    first.update(
        permissions=["guard", "models", *POOL_DEFAULTS],
        pools=[server.a.number],
        suspendedPools=["brook"],
    )
    second = dict(
        first,
        email="sky@example.com",
        fullname="Sky",
        permissions=["reset", "testSaved", *POOL_DEFAULTS],
        suspendedPools=[],
        pools=first["pools"][:1],
    )
    paused = dict(
        first,
        email="sun@example.com",
        fullname="Sun Test" if english else "测试组",
        permissions=list(POOL_DEFAULTS),
        pools=[],
    )
    revoked = dict(
        paused, email="dawn@example.com", enabled=False, permissions=[], suspendedPools=[]
    )
    pending = dict(revoked, email="moon@example.com", needsReview=True)
    for account in (first, second, paused, revoked, pending):
        account["profile"] = "legacy"
        account["poolPolicies"] = {
            pid: dict(
                profile="legacy",
                permissions=list(POOL_DEFAULTS) if pid == "brook" else account["permissions"],
            )
            for pid in [*account["pools"], *account["suspendedPools"]]
        }
    state["accounts"].extend([second, paused, revoked, pending])
    writes = []

    def reply(route):
        if route.request.method == "GET":
            return route.fulfill(json=state)
        command = route.request.post_data_json
        writes.append(command)
        if len(writes) != 2:
            return route.fulfill(status=409, json={"ok": False})
        for account in state["accounts"]:
            if account["email"] in command["emails"]:
                assert command["profile"] == "daily"
                assert command["remove"] == command["add"] == []
                assert command["poolTargets"][account["email"]] == [server.a.number]
                account["poolPolicies"][server.a.number] = dict(
                    profile="daily", permissions=[*DAILY, *BASIC]
                )
                account.update(profile="daily", permissions=[*DAILY, *BASIC])
        # The committed write lost its response. Read the roster, never retry.
        return route.fulfill(status=503, json={"ok": False})

    page = authenticated(browser, server, OWNER, 1200, errors)
    page.route("**/ops-api/admins", reply)
    page.goto(ORIGIN + "/admin/" + ("?lang=en" if english else "") + "#admins")
    editor = page.locator("#admin-dialog")
    batch = page.locator("#batch-admins")
    directory = page.locator("#admin-search")
    by_grant = page.locator(".admin-filter .granted-filter")
    expect(by_grant.locator("option")).to_have_count(len(ALL) + 1)
    by_grant.select_option("test")
    expect(page.locator("#admin-list article:visible")).to_have_count(0)
    by_grant.select_option("guard")
    directory.fill("ＢＲＯＯＫ　guard")
    expect(page.locator("#admin-list article:visible")).to_have_count(0)
    query = "ＳＰＲＵＣＥ　guard"
    directory.fill(query)
    expect(page.locator("#admin-list article:visible")).to_have_count(1)
    batch.click()
    people = editor.locator(".batch-people input")
    match = editor.locator(".batch-search input")
    all_visible = editor.locator(".batch-search button")
    granted = editor.locator(".batch-search .granted-filter")
    expect(granted).to_have_value("guard")
    save = editor.locator("#save-admin")
    daily = editor.locator("[data-batch=daily]")
    custom = editor.locator("[data-batch=custom]")
    replace = editor.locator("[data-batch=replace]")
    review = editor.locator(".batch-review")
    expect(people).to_have_count(2)
    expect(editor.locator(".batch-people input[data-pool=brook]")).to_have_count(0)
    expect(save).to_be_disabled()
    expect(match).to_have_value(query)
    shown = editor.locator(".batch-people label:visible")
    expect(shown).to_have_count(1)
    expect(shown).to_contain_text(MEMBER)
    expect(shown.locator(".grant-match")).to_contain_text("credit" if english else "Credit")
    expect(editor.locator(".batch-people input:checked")).to_have_count(0)
    # A model list is in the same group as testing. A person's name can
    # contain "test" too. Neither constitutes a testing permission.
    granted.select_option("")
    match.fill("test" if english else "测试")
    expect(shown).to_have_count(1)
    expect(editor.locator(".batch-people label:visible", has_text=MEMBER)).to_have_count(0)
    granted.select_option("test")
    expect(shown).to_have_count(0)
    expect(all_visible).to_be_disabled()
    granted.select_option("testSaved")
    expect(all_visible).to_contain_text("1")
    expect(granted.locator("option:checked")).to_contain_text("Filter" if english else "筛选")
    expect(shown).to_have_count(1)
    expect(shown).to_contain_text(second["email"])
    all_visible.click()
    expect(people.nth(1)).to_be_checked()
    expect(editor.locator(".batch-people input:checked")).to_have_count(1)
    all_visible.click()
    granted.select_option("")
    match.fill("guard models")
    expect(shown).to_have_count(0)
    expect(all_visible).to_be_disabled()
    empty = editor.locator('[role="status"]').filter(
        has_text="No matching" if english else "没有匹配"
    )
    expect(empty).to_be_visible()
    match.fill("ＳＫＹ reset")
    expect(shown).to_have_count(1)
    expect(shown).to_contain_text(second["email"])
    match.fill(second["email"])
    all_visible.click()
    match.fill(first["email"])
    expect(editor.locator("#permission-tally")).to_contain_text(
        "1 outside the filter" if english else "含筛选外 1 份"
    )
    selected = editor.locator("[data-batch-selected]")
    selected.click()
    expect(match).to_be_hidden()
    expect(shown).to_have_count(1)
    expect(shown).to_contain_text(second["email"])
    expect(shown.locator(".grant-match")).to_contain_text("Outside" if english else "不在当前筛选")
    selected.click()
    expect(match).to_have_value(first["email"])
    expect(match).to_be_focused()
    all_visible.click()
    selected.click()
    expect(shown).to_have_count(2)
    people.first.uncheck()
    expect(shown).to_have_count(1)
    expect(people.nth(1)).to_be_focused()
    people.nth(1).press("Space")
    expect(match).to_be_focused()
    expect(selected).to_be_hidden()
    expect(save).to_be_disabled()
    assert not writes
    match.press("Escape")
    all_visible.click()
    expect(editor.locator(".batch-people input:checked")).to_have_count(2)
    expect(people.last).to_be_checked()
    expect(all_visible).to_contain_text("2")
    all_visible.click()
    expect(editor.locator(".batch-people input:checked")).to_have_count(0)
    all_visible.click()
    expect(custom).to_be_hidden()
    save.click()
    expect(match).to_be_hidden()
    expect(custom).to_have_attribute("aria-pressed", "true")
    guard_count = editor.locator("#batch-access-guard")
    expect(guard_count).to_contain_text("1/2")
    for key in ("resumePaused", "routeView", "lastUpstream"):
        expect(editor.locator(f"[data-permission={key}] input[value=add]")).to_be_disabled()
    for key in POOL_DEFAULTS:
        expect(editor.locator(f"[data-permission={key}]")).to_have_count(0)
    expect(editor.locator("#batch-access-issue")).to_contain_text("0/2")
    editor.locator(".batch-heading button:visible").click()
    expect(editor.locator(".batch-people input:checked")).to_have_count(2)
    save.click()
    replace.click()
    expect(save).to_be_disabled()
    daily.click()
    expect(editor.locator(".batch-choices")).to_be_hidden()
    for width in (320, 390, 1200):
        page.set_viewport_size(dict(width=width, height=668))
        fits(page)
        assert editor.evaluate("el=>el.scrollWidth <= el.clientWidth + 1")
    # One rapid gesture must not both reach review and apply the grants.
    save.dblclick()
    expect(review.locator("article")).to_have_count(2)
    save.dispatch_event("click", {"detail": 2, "cancelable": True})
    assert not writes
    expect(review.locator("article").first).not_to_contain_text("BROOK")
    expect(review.locator("article").first).to_contain_text(
        "credit protection" if english else "Credit 保护"
    )
    expect(review.locator("article").last).not_to_contain_text("BROOK")
    expect(review).to_contain_text("billable tests" if english else "可能收费的测试")
    expect(review.locator("article:last-of-type .batch-plan")).to_contain_text("→")
    expect(review.locator("details")).to_have_count(2)
    removed = "Revoked actions · " if english else "收回操作 · "
    for i, (lost, added_model) in enumerate(
        [
            (
                "Enable credit protection" if english else "开启 Credit 保护",
                "Test saved credentials" if english else "测试已保存凭据",
            ),
            (
                "Reset account quota" if english else "手动重置账号额度",
                "Fetch model list" if english else "获取模型列表",
            ),
        ]
    ):
        article = review.locator("article").nth(i)
        expect(article.locator("summary")).to_contain_text("5 added" if english else "新增 5 项")
        article.locator("summary").click()
        lines = article.locator("p:not(.batch-plan)")
        expect(lines).to_have_count(2)
        expect(lines.first).to_have_text(removed + lost)
        expect(lines.last).to_contain_text(added_model)
        assert lines.last.inner_text().count(", " if english else "、") == 4
    assert not writes
    review.locator("button").click()
    editor.locator("[data-batch=advanced]").click()
    save.click()
    expect(review.locator("details")).to_have_count(2)
    expect(review.locator("details").first.locator("p")).not_to_be_visible()
    review.locator("details").first.locator("summary").click()
    expect(review.locator("details").first.locator("p")).to_be_visible()
    assert not writes
    review.locator("button").click()
    custom.click()
    expect(save).to_be_disabled()
    allow_issue = editor.locator('[data-permission=issue] input[value="add"]')
    remove_guard = editor.locator('[data-permission=guard] input[value="remove"]')
    allow_issue.check()
    remove_guard.check()
    group = editor.locator(".batch-filter")
    choices = editor.locator(".batch-choice:visible [data-permission]")

    def check_choices(*expected):
        expect(choices).to_have_count(len(expected))
        keys = choices.evaluate_all("nodes => nodes.map(node => node.dataset.permission)")
        assert sorted(keys) == sorted(expected)

    group.select_option("picked")
    check_choices("issue", "guard")
    group.select_option(label="Upstream settings" if english else "上游设置")
    check_choices("accountEdit", "accountStatus", "accountEnable", "deleteAccounts", "fast")
    fast = editor.locator("[data-permission=fast]")
    expect(fast).to_have_accessible_name("Manage Fast" if english else "管理 Fast")
    keep = fast.locator('input[value=""]')
    expect(keep).to_be_checked()
    fast.locator('input[value="add"]').check()
    group.select_option("picked")
    check_choices("issue", "guard", "fast")
    keep.check()
    check_choices("issue", "guard")
    group.select_option("")
    replace.click()
    daily.click()
    custom.click()
    for width in (320, 640):
        page.set_viewport_size(dict(width=width, height=670))
        fits(page)
        expect(allow_issue).to_be_checked()
        expect(remove_guard).to_be_checked()
    save.click()
    expect(review.locator("article").last).not_to_contain_text("Credit")
    if english:
        english_ui(page)
    save.click()
    expect(editor).to_be_hidden()
    expect(page.locator("#page-message")).to_contain_text("Not saved" if english else "未保存")
    assert writes == [
        dict(
            action="Batch",
            profile="adjust",
            emails=[MEMBER, second["email"]],
            poolTargets={MEMBER: [server.a.number], second["email"]: [server.a.number]},
            add=["issue"],
            remove=["guard"],
            version=state["version"],
        )
    ]
    batch.click()
    expect(editor.locator(".batch-people input:checked")).to_have_count(0)
    all_visible.click()
    save.click()
    replace.click()
    daily.click()
    save.click()
    save.click()
    expect(editor).to_be_hidden()
    expect(page.locator("#page-message")).to_contain_text(
        "match your preview" if english else "与预览一致"
    )
    assert len(writes) == 2 and writes[1]["profile"] == "daily"
    assert set(first["permissions"]) == set(second["permissions"]) == set(DAILY) | set(BASIC)
    assert first["poolPolicies"]["brook"]["permissions"] == list(POOL_DEFAULTS)
    assert paused["permissions"] == list(POOL_DEFAULTS) and paused["pools"] == []
    assert not revoked["enabled"] and not pending["enabled"]
    assert revoked["permissions"] == pending["permissions"] == []
    batch.click()
    all_visible.click()
    save.click()
    replace.click()
    daily.click()
    save.click()
    expect(save).to_be_disabled()
    page.click("#close-editor")
    page.click("#add-admin")
    expect(editor.locator("[name=fullname]")).to_be_visible()
    page.check(f'#pool-list [value="{server.a.number}"]')
    expect(editor.locator("[data-plan=daily]")).to_have_attribute("aria-pressed", "true")
    assert len(writes) == 2
    page.close()
    assert [err for err in errors if err != "error"] == [
        (409, "/ops-api/admins"),
        (503, "/ops-api/admins"),
    ]
    assert errors.count("error") <= 2, errors
    errors.clear()


def inspect_roster_recovery(browser):
    """An interrupted save can have committed. Read it back without another POST."""
    errors = []
    with site() as server:
        server.grant([server.a.number, server.b.number], permissions=["issue"])
        registry = server.data("/ops-api/pools")
        server.data(
            "/ops-api/pools",
            body=dict(phase="apply", action="disable", slug="ocean", version=registry["version"]),
        )
        page = authenticated(browser, server, OWNER, 360, errors)
        writes = []

        def lost_reply(route):
            if route.request.method == "GET":
                route.fallback()
                return
            body = route.request.post_data_json
            writes.append(body)
            if len(writes) == 1:
                server.data("/ops-api/admins", OWNER, body)
                route.fulfill(status=200, content_type="application/json", body="truncated")
            elif len(writes) == 3:
                server.data("/ops-api/admins", OWNER, body)
                route.fulfill(status=200, json={})
            else:
                route.fulfill(status=502, json={"ok": False})

        page.route("**/ops-api/admins", lost_reply)
        page.goto(ORIGIN + "/admin/?lang=en#admins")
        row = page.locator("#admin-list article").filter(has_text=MEMBER)
        tally = page.locator("#permission-tally")
        expect(row).to_contain_text(server.b.name + " (disabled)")
        row.locator("button").first.click()
        expect(tally).to_contain_text("1 pool · 1 optional")
        page.uncheck(f'#pool-list [value="{server.a.number}"]')
        expect(tally).to_contain_text("Select a pool")
        expect(page.locator("#permission-note")).to_contain_text("Revoke access")
        expect(page.locator("#permission-picker")).to_be_hidden()
        expect(page.locator(f'#pool-list [value="{server.b.number}"]')).to_have_count(0)
        page.click("#save-admin")
        message = page.locator("#page-message")
        expect(message).to_contain_text("matches your selection")
        expect(page.locator("#admin-dialog")).to_be_hidden()
        expect(row).to_contain_text("Pool lead")
        assert len(writes) == 1 and not writes[0]["pools"] and not writes[0]["poolPolicies"]
        retained = server.state.roster()["poolPolicies"][MEMBER][server.b.id]
        assert retained["profile"] == "lead" and "issue" in retained["actions"]
        row.locator("button").first.click()
        page.check(f'#pool-list [value="{server.a.number}"]')
        expect(tally).to_contain_text("1 pool · 2 optional")
        page.locator("[data-plan=daily]").click()
        page.click("#save-admin")
        expect(page.locator("#admin-dialog")).to_be_hidden()
        expect(message).to_contain_text("differs from your selection")
        expect(row).to_contain_text("Pool lead")
        assert len(writes) == 2 and writes[0]["version"] != writes[1]["version"]
        assert server.state.roster()["admins"][MEMBER] == ["ocean"]
        row.locator("button").first.click()
        page.check(f'#pool-list [value="{server.a.number}"]')
        page.locator("[data-plan=daily]").click()
        page.click("#save-admin")
        expect(page.locator("#admin-dialog")).to_be_hidden()
        expect(message).to_contain_text("matches your selection")
        expect(row).to_contain_text("Daily admin")
        assert len(writes) == 3 and set(server.state.roster()["admins"][MEMBER]) == {
            "spruce",
            "ocean",
        }
        assert server.state.roster()["poolPolicies"][MEMBER][server.b.id] == retained
        fits(page)
        page.close()
    assert errors in ([(502, "/ops-api/admins")], [(502, "/ops-api/admins"), "error"]), errors
    print("Standalone disabled assignments and interrupted admin saves OK", flush=True)


def select_workspace_pool(page, slug):
    choice = page.locator("#workspacePool")
    expect(choice).to_be_enabled()
    if not choice.is_visible():
        page.locator("#navToggle").click()
    choice.select_option(slug)
    expect(choice).to_have_value(slug)
    expect(page.locator("#navToggle")).to_have_attribute("aria-expanded", "false")


def inspect_edit_conflicts(browser):
    """Two actual tabs, one synthetic owner and independently versioned forms."""
    errors = []
    with site() as server:
        server.grant()
        link_demo_member(server)
        first, second = [authenticated(browser, server, OWNER, w, errors) for w in (390, 1100)]
        for page in (first, second):
            page.goto(ORIGIN + "/admin/?lang=en#admins")
            row = page.locator("#admin-list article").filter(has_text=MEMBER)
            row.locator("button").first.click()
        first.check(f'#pool-list [value="{server.b.number}"]')
        changes = first.locator("#permission-delta")
        expect(changes.locator("div")).to_be_visible()
        expect(changes).to_contain_text("Add pool")
        expect(changes).to_contain_text("Daily admin")
        expect(changes).to_contain_text(server.b.name)
        expect(changes).not_to_contain_text("Removed pools")
        first.click("#save-admin")
        expect(first.locator("#admin-dialog")).not_to_be_visible()
        second.fill('#admin-form [name="fullname"]', "Old form")
        second.click("#save-admin")
        expect(second.locator("#page-message")).to_contain_text(
            "Not saved. Review the current admins"
        )
        assert server.state.role(MEMBER) == (False, {"spruce", "ocean"})
        for page in (first, second):
            page.goto(ORIGIN + "/admin/?lang=en#members")
            select_workspace_pool(page, "spruce")
            page.click("[data-member-edit]")
            expect(page.locator("#httpsMemberForm")).to_be_visible()
        other_reads = []
        first.on(
            "request",
            lambda req: other_reads.append(req.url)
            if "/keys?pool=" + server.b.number in req.url
            else None,
        )
        form = first.locator("#httpsMemberForm")
        form.locator("[name=alias]").fill("Straße")
        form.locator("[name=fullname]").fill("Hidden\u200bmarker")
        form.locator("[type=submit]").click()
        expect(form.locator("[name=fullname]")).to_be_focused()
        form.locator("[name=fullname]").fill("Edited")
        form.locator("[type=submit]").click()
        expect(first.locator("#modalBody")).to_contain_text("Member details updated")
        first.click("#modalClose")
        stale = second.locator("#httpsMemberForm")
        stale.locator("[name=fullname]").fill("Outdated")
        stale.locator("[type=submit]").click()
        expect(stale.locator("[role=status]")).to_contain_text("profile has changed")
        second.click("#modalClose")
        expect(second.locator(".member-person-note")).to_have_text("Edited")
        first.click("[data-member-edit]")
        expect(form.locator("[name=alias]")).to_have_value("Straße")
        # Lose the response after a real commit. A changed body must never
        # be sent under the existing ID; resubmitting the same form is safe.
        writes = []

        def lose_one(route):
            request = route.request
            writes.append(request.post_data_json)
            if len(writes) == 1:
                server.data(urlsplit(request.url).path, OWNER, request.post_data_json)
                route.fulfill(status=200, content_type="application/json", body="truncated")
            else:
                route.fallback()

        first.route("**/members/update", lose_one)
        previous = server.directory()["members"][0]["version"]
        for value, count in (("Updated", 1), ("Different", 1), ("Updated", 2)):
            form.locator("[name=fullname]").fill(value)
            form.locator("[type=submit]").click()
            first.wait_for_function("() => !modalMutationPending")
            assert len(writes) == count
        expect(first.locator("#modalBody")).to_contain_text("Member details updated")
        expect(first.locator(".member-person-note")).to_have_text("Updated")
        current = server.directory()["members"][0]
        assert writes[0] == writes[1]
        assert current["alias"] == "Straße" and current["version"] == previous + 1
        assert not other_reads
        first.close()
        second.close()
    assert [e for e in errors if e != "error"] == [
        (409, "/ops-api/admins"),
        (409, "/ops-api/members/update"),
    ], errors
    print("Conflicting administrator and member edits across two tabs OK", flush=True)


def toggle_budget_member(page, opened):
    # A summary can already have populated the detail before the browser
    # dispatches toggle. Finish that user action before aging the cache.
    page.locator(".member-person summary").click()
    page.wait_for_function(
        """opened => {
          const row = document.querySelector('#peerMembers .member-person');
          return row && row.open === opened &&
            expandedMembers.has(row.dataset.memberRow) === opened && !directoryPromise &&
            !directoryReads.size && !keyLimitsRequests.size;
        }""",
        arg=opened,
    )


def inspect_budget_recovery(browser):
    for writable in (True, False):
        with site(keys_write=writable, billing_write=writable) as server:
            server.grant()
            errors, requests, directories = [], [], []
            page = authenticated(browser, server, MEMBER, 390, errors)

            def observe(request):
                path = urlsplit(request.url).path
                if path.endswith("/keys/limits"):
                    requests.append(request.method)
                elif path.endswith("/keys"):
                    directories.append(request.method)

            page.on("request", observe)
            page.goto(ORIGIN + "/pools/spruce/?lang=en#members")
            overview = page.locator(".member-person summary .member-concurrency > span")
            expect(overview).to_have_text("Unlimited concurrency")
            assert requests == ["GET"], (writable, "summary", requests, directories)
            toggle_budget_member(page, True)
            cell = page.locator("[data-key-limit-cell]")
            expect(cell).to_be_visible()
            expect(cell).to_contain_text("Unlimited concurrency")
            assert requests == ["GET"], (writable, "open", requests, directories)

            def expire():
                page.evaluate(
                    "() => { keyLimitsByPool.get(String(workspacePool)).readAt -= 61000; }"
                )

            def verify_limit():
                panel = page.locator("#concurrencyPanel")
                expect(panel).to_be_visible()
                expect(panel.locator("[name=concurrency]")).to_have_value("8")

            # Passive status ticks should not poll Billing. Explicitly opening
            # an editor must not reuse an expired value from a different panel.
            server.cpa.active[scope(server.cpa.keys[0])]["concurrency_limit"] = 8
            expire()
            for force in (False, True):
                page.evaluate("force => load(force)", force)
                page.wait_for_function(
                    "() => !directoryPromise && !directoryReads.size && !keyLimitsRequests.size"
                )
                assert requests == ["GET"], (writable, "status", force, requests, directories)
                assert directories == ["GET"], (writable, "directory", force, directories)
                expect(cell).to_contain_text("Unlimited concurrency")
            if not writable:
                # The read-only directory still reports limits. It has no editor.
                expect(page.locator("[data-member-key-budget]")).to_have_count(0)
                for ready, expected in (
                    (True, "Concurrency cap 8"),
                    (False, "Limits unconfirmed"),
                    (True, "Concurrency cap 8"),
                ):
                    toggle_budget_member(page, False)
                    server.cpa.billing_available = ready
                    page.evaluate("keyLimitsByPool.delete(String(workspacePool))")
                    toggle_budget_member(page, True)
                    expect(cell).to_contain_text(expected)
                assert requests == ["GET"] * 4, requests
                assert [e for e in errors if e != "error"] == [
                    (503, "/ops-pool-api/spruce/keys/limits")
                ]
                page.close()
                continue
            page.click("[data-member-key-budget]")
            page.click('[data-limit-view="concurrency"]')
            verify_limit()
            assert requests == ["GET"] * 2, requests
            page.click("#modalClose")
            toggle_budget_member(page, False)
            server.cpa.billing_available = False
            expire()
            toggle_budget_member(page, True)
            assert requests == ["GET"] * 3, requests
            page.click("[data-member-key-budget]")
            expect(page.locator("#budgetPanel")).to_contain_text("Billing is unavailable")
            page.click('[data-limit-view="concurrency"]')
            expect(page.locator("#concurrencyPanel")).to_contain_text("Billing is unavailable")
            expect(page.locator("#keyConcurrencyForm")).to_have_count(0)
            expect(page.locator("#keyBudgetForm [name=enabled]")).to_be_disabled()
            fits(page)
            server.cpa.billing_available = True
            page.click("#concurrencyPanel [data-budget-reload]")
            verify_limit()
            assert requests == ["GET"] * 4, requests
            assert [e for e in errors if e != "error"] == [
                (503, "/ops-pool-api/spruce/keys/limits")
            ], errors
            page.close()
    print("Limits refresh on demand and recover without a reload in both access modes", flush=True)


def inspect_limits_on_return(browser):
    """Refresh visible limits on intent, even when only the summary is open."""
    for writable in (True, False):
        with site(keys_write=writable, billing_write=writable) as server:
            if writable:
                link_demo_member(server)
            server.grant()
            errors, calls = [], []
            page = authenticated(browser, server, MEMBER, 390, errors)
            page.on(
                "request", lambda r: calls.append(r.method) if "/keys/limits" in r.url else None
            )
            page.goto(ORIGIN + "/pools/spruce/?lang=en#members")
            summary = page.locator(".member-person summary")
            overview = summary.locator(".member-concurrency > span")
            expect(overview).to_have_text("Unlimited concurrency")
            assert calls == ["GET"]
            toggle_budget_member(page, True)
            cell = page.locator("[data-key-limit-cell]")
            expect(cell).to_contain_text("Unlimited concurrency")
            if not writable:
                expect(page.locator("[data-member-key-link]")).to_be_visible()
            check_key_columns(page)

            def resume(age, concurrency, wait=True):
                server.cpa.active[scope(server.cpa.keys[0])]["concurrency_limit"] = concurrency
                page.evaluate(
                    """async ([age,wait]) => {
                  await loadPromise;
                  Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});
                  await refreshVisibleView({type:'visibilitychange'});
                  for (const item of keyLimitsByPool.values()) item.readAt = Date.now() - age;
                  delete document.hidden;
                  await refreshVisibleView({type:'visibilitychange'});
                  await directoryPromise;
                  if (wait) await Promise.all([...keyLimitsRequests.values()].map(r=>r.promise));
                }""",
                    [age, wait],
                )

            resume(30000, 8)
            assert calls == ["GET"]
            resume(61000, 8)
            expect(cell).to_contain_text("Concurrency cap 8")
            resume(900000, 3)
            expect(cell).to_contain_text("Concurrency cap 3")
            expect(overview).to_have_text("3")
            assert calls == ["GET"] * 3
            if writable:
                page.click("[data-member-key-budget]")
                page.click('[data-limit-view="concurrency"]')
                field = page.locator("#concurrencyPanel [name=concurrency]")
                field.fill("7")
                resume(900000, 12)
                expect(field).to_have_value("7")
                assert calls == ["GET"] * 3
                page.click("#modalClose")
                expect(cell).to_contain_text("Concurrency cap 12")
                assert calls == ["GET"] * 4

            def fail_next_status():
                page.evaluate("""() => {
              const get = window.fetchWithTimeout;
              window.fetchWithTimeout = async (url,...rest) => {
                if (!url.includes('/status?')) return get(url,...rest);
                window.fetchWithTimeout = get;
                return {ok:false,status:503};
              };
            }""")

            # A failed status on return must not consume the single refresh.
            fail_next_status()
            count = len(calls)
            resume(900000, 5)
            assert len(calls) == count
            expect(page.locator("#syncStatus")).to_have_class(re.compile(r"\bbad\b"))
            page.evaluate("() => load()")
            expect(cell).to_contain_text("Concurrency cap 5")
            assert len(calls) == count + 1
            if writable:
                # Whether the editor opens before or after the failed status,
                # closing it must not consume the pending read or change its draft.
                def edit_member():
                    page.click("[data-member-edit]")
                    page.locator("#httpsMemberForm [name=alias]").fill("Unsaved")

                for already_open, limit in ((True, 10), (False, 11)):
                    count = len(calls)
                    if already_open:
                        edit_member()
                    fail_next_status()
                    resume(900000, limit)
                    if not already_open:
                        edit_member()
                    expect(page.locator("#httpsMemberForm [name=alias]")).to_have_value("Unsaved")
                    page.click("#modalClose")
                    expect(page.locator("#syncStatus")).to_have_class(re.compile(r"\bbad\b"))
                    assert len(calls) == count
                    page.evaluate("""async () => {
                      await load();
                      await Promise.all([...keyLimitsRequests.values()].map(r=>r.promise));
                      await load();
                    }""")
                    expect(cell).to_contain_text(f"Concurrency cap {limit}")
                    assert len(calls) == count + 1
            # The previous GET may still be running at the visibility check.
            # A late failure warrants one read, never an automatic retry loop.
            for late in (False, True):
                page.evaluate(
                    """async late => {
                  await loadPromise;
                  const get = window.fetchWithTimeout;
                  window.fetchWithTimeout = async (url,...rest) => {
                    if (!url.includes('/keys/limits?')) return get(url,...rest);
                    window.fetchWithTimeout = get;
                    if (late) await new Promise(r => window.releaseLimits = r);
                    return {ok:false,status:503};
                  };
                  const read = loadKeyLimits(workspacePool);
                  if (!late) await read;
                }""",
                    late,
                )
                count = len(calls)
                resume(2000, 6 if late else 4, wait=not late)
                if late:
                    assert len(calls) == count
                    page.evaluate("""async () => {
                      releaseLimits();
                      await Promise.all([...keyLimitsRequests.values()].map(r=>r.promise));
                      await load();
                    }""")
                expect(cell).to_contain_text(f"Concurrency cap {6 if late else 4}")
                page.evaluate("async () => { await load(); await load(true); }")
                assert len(calls) == count + 1
            # A failure of the new intent itself is not an invitation to poll.
            page.evaluate("""() => {
              const get = window.fetchWithTimeout;
              window.failedLimitReads = 0;
              window.fetchWithTimeout = async (url,...rest) => {
                if (!url.includes('/keys/limits?')) return get(url,...rest);
                failedLimitReads++;
                return {ok:false,status:503};
              };
            }""")
            resume(61000, 9)
            page.evaluate("async () => { await load(); await load(true); await load(); }")
            assert page.evaluate("failedLimitReads") == 1
            count = len(calls)
            close_member_inspector(page)
            expect(overview).to_have_text("—")
            resume(61000, 9)
            page.evaluate("async () => { await load(); await load(true); }")
            assert page.evaluate("failedLimitReads") == 2
            assert len(calls) == count and not errors, (calls, errors)
            page.close()
    print("Expired visible limits refreshed after revalidation without changing drafts", flush=True)


def inspect_directory_recovery(browser):
    errors, reads = [], []
    with site() as server, patch("cpa_deck.service.time", wraps=time) as clock:
        server.grant()
        clock.monotonic.return_value = time.monotonic()
        page = authenticated(browser, server, MEMBER, 390, errors)
        page.on("request", lambda r: reads.append(r.method) if "/keys?" in r.url else None)
        server.cpa.fail = 503
        page.goto(ORIGIN + "/pools/spruce/?lang=en#members")
        create = page.locator("#createCpaKey")
        expect(page.locator("#peerStatus")).to_have_text("Could not load members")

        def tick(enabled, count):
            clock.monotonic.return_value += 30
            page.evaluate("() => load(true)")
            page.wait_for_function("() => !directoryPromise && !keyLimitsRequests.size")
            assert create.is_enabled() == enabled
            assert reads == ["GET"] * count, reads

        tick(False, 1)
        server.cpa.fail = 0
        tick(True, 2)
        server.cpa.fail = 503
        tick(False, 2)
        expect(page.locator(".member-person")).to_have_count(1)
        expect(page.locator("[data-member-edit], [data-member-key-create]")).to_have_count(0)
        expect(page.locator("[data-member-key-budget]")).to_be_disabled()
        tick(False, 2)
        server.cpa.fail = 0
        tick(True, 3)
        for missing, count in ((True, 4), (True, 4), (False, 5), (False, 5)):
            server.cpa.omit_etag = missing
            tick(not missing, count)
        # A single unversioned response, between two identical status reads.
        server.cpa.omit_etag = True
        page.evaluate("() => loadKeyDirectory(true)")
        expect(create).to_be_disabled()
        server.cpa.omit_etag = False
        tick(True, 7)
        tick(True, 7)

        # The owner's write went unconfirmed without changing the directory.
        # The other operator already has both forms open.
        other = authenticated(browser, server, MEMBER, 900, errors)
        other.goto(ORIGIN + "/pools/spruce/?lang=en#members")
        other.click(".member-person summary")
        other.click("[data-member-key-budget]")
        other.click('[data-limit-view="concurrency"]')
        other.fill("#keyConcurrencyForm [name=concurrency]", "5")
        create.click()
        expect(page.locator("#keyCreateForm [name=memberChoice]")).to_be_hidden()
        page.fill("#keyCreateForm [name=alias]", "Oak")
        page.fill("#keyCreateForm [name=fullname]", "Sample Member")
        assert reads == ["GET"] * 8  # Opening the form rereads the member list.
        server.cpa.forget = True
        cmd = server.create("Elm")
        assert server.request("/ops-api/keys/create", body=cmd).json()["code"] == "pending"
        for tab, form in ((page, "#keyCreateForm"), (other, "#keyConcurrencyForm")):
            tab.click(form + " [type=submit]")
            expect(tab.locator("#modalBody")).to_contain_text("This request was not applied")
            expect(tab.locator("[data-key-resume], [data-budget-resume]")).to_have_count(0)
            assert cmd["requestId"] not in tab.content()
            tab.click("#modalClose")
            expect(tab.locator("#createCpaKey")).to_be_disabled()
        tick(False, 8)
        server.state.resolve(cmd["requestId"])
        server.cpa.forget = False
        tick(True, 9)
        tick(True, 9)
        other.close()
        page.close()
    assert [e for e in errors if e != "error"] == [
        (503, "/ops-pool-api/spruce/keys"),
        (409, "/ops-pool-api/spruce/keys/create"),
        (409, "/ops-pool-api/spruce/keys/limits"),
    ], errors
    print(
        "Offline and unversioned directories recover, blocked submissions leave no local receipt",
        flush=True,
    )


def link_demo_member(server, index=0):
    row = server.directory()["keys"][index]
    person = dict(server.create(f"Member{index}"), fullname=f"Person {index}", keyId=row["id"])
    server.data("/ops-api/members/link", body=person)


def inspect_existing(browser):
    from contextlib import closing
    import sqlite3
    from tests.test_journeys import connected

    errors = []
    # An admin can choose a pool as soon as Access returns the permitted
    # options, even while the first usage/status snapshot is still loading.
    with site() as server:
        page = authenticated(browser, server, OWNER, 390, errors)
        delayed = []
        other = "**/ops-api/keys?pool=" + server.b.number
        slow = []
        page.route(other, lambda route: slow.append(route))
        page.route("**/ops-api/status?*", lambda route: delayed.append(route), times=1)
        with page.expect_request("**/ops-api/status?*"):
            page.goto(ORIGIN + "/admin/?lang=en#members")
        select_workspace_pool(page, "ocean")
        select_workspace_pool(page, "spruce")
        assert len(delayed) == 1 and not slow
        expect(page.locator(".member-person")).to_have_count(0)
        expect(page.locator("#createCpaKey")).to_be_disabled()
        delayed.pop().fallback()
        expect(page.locator("#peerStatus")).to_have_text("1 member · 1 key")
        expect(page.locator("#workspacePool")).to_have_value("spruce")
        expect(page.locator("#createCpaKey")).to_be_enabled()
        page.click(".member-person summary")
        expect(page.locator("[data-member-key-create]")).to_have_count(0)
        expect(page.locator("[data-member-key-link]")).to_be_visible()
        close_member_inspector(page)
        page.click("#createCpaKey")
        page.fill("#keyCreateForm [name=alias]", "Garden")
        page.fill("#keyCreateForm [name=fullname]", "Demo User")
        page.click("#keyCreateForm [type=submit]")
        expect(page.locator("#modalBody .setup-result")).to_be_visible()
        page.click("#modalClose")
        expect(page.locator("#peerStatus")).to_have_text("2 members · 2 keys")
        notes = page.locator(".member-person-note")
        expect(notes.filter(has_text="Unnamed")).to_have_count(1)
        expect(notes.filter(has_text="Demo User")).to_have_count(1)
        assert len(server.cpa.keys) == 2 and len(server.other.keys) == 1
        # Switching is explicit. Do not read or mix the other pool's directory.
        assert not slow
        with page.expect_request(other):
            select_workspace_pool(page, "ocean")
        expect(page.locator(".member-person-note").filter(has_text="Demo User")).to_have_count(0)
        assert len(slow) == 1
        slow.pop().fallback()
        expect(page.locator("#refreshBtn")).to_be_enabled()
        expect(page.locator("#workspacePool")).to_have_value("ocean")
        expect(page.locator("#peerStatus")).to_have_text("1 member · 1 key")
        expect(page.locator("#workspacePool option[value='']")).to_have_count(0)
        english_ui(page)
        page.close()
    with connected(empty=True, codex=True) as server:
        server.grant()
        page = authenticated(browser, server, MEMBER, 320, errors)
        url = ORIGIN + "/pools/spruce/?lang=en"
        page.goto(url)
        connect_codex(page, server, True, errors, issue=False)
        page.goto(url + "#members")
        expect(page.locator(".member-empty")).to_contain_text("read-only")
        expect(page.locator("#createCpaKey")).to_be_hidden()
        page.fill("#peerSearch", "missing")
        expect(page.locator(".member-empty")).to_contain_text("No matching")
        page.fill("#peerSearch", "")
        expect(page.locator(".member-empty")).to_contain_text("No keys yet")
        english_ui(page)
        page.goto(url + "#usage")
        expect(page.locator(".usage-not-connected")).to_contain_text("ledger not connected")
        english_ui(page)
        page.close()
    # A new pool has no member to choose yet. The very first key must be
    # issuable even with no Billing, and must not offer a doomed revoke.
    with site(billing=False, billing_write=False, links={}) as server:
        server.cpa.keys.clear()
        server.cpa.sync([])
        server.grant()
        page = authenticated(browser, server, MEMBER, 320, errors)
        page.goto(url + "#members")
        expect(page.locator(".member-empty")).to_contain_text("first key")
        # Move to the second field as soon as the form appears, before the
        # dialog's deferred initial focus runs. It must not steal input back.
        page.evaluate("""() => {
          const body = document.getElementById('modalBody');
          const observer = new MutationObserver(() => {
            const field = body.querySelector('#keyCreateForm [name=fullname]');
            if (!field) return;
            observer.disconnect();
            field.focus();
          });
          observer.observe(body, {childList: true});
        }""")
        page.click("#createCpaKey")
        form = page.locator("#keyCreateForm")
        expect(form).to_be_visible()
        page.evaluate("() => new Promise(resolve => requestAnimationFrame(resolve))")
        expect(form.locator("[name=fullname]")).to_be_focused()
        expect(form.locator("[name=memberChoice]")).to_be_hidden()
        form.locator("[name=alias]").fill("Garden")
        form.locator("[name=fullname]").fill("Sample User")
        expect(form.locator("[name=alias]")).to_have_value("Garden")
        expect(form.locator("[name=fullname]")).to_have_value("Sample User")
        english_ui(page)
        form.locator("[type=submit]").click()
        expect(page.locator(".credential-result")).to_be_visible()
        assert len(server.cpa.keys) == 1
        page.click("#modalClose")
        page.locator(".member-person summary").click()
        expect(page.locator("[data-member-key-delete]")).to_be_disabled()
        expect(page.locator("[data-member-key-budget]")).to_have_count(0)
        expect(page.locator("[data-member-key-create]")).to_have_count(0)
        english_ui(page)
        page.close()
    with connected("billing", "keeper", codex=True, prefix="/team/usage") as server:
        server.grant()
        page = authenticated(browser, server, MEMBER, 390, errors)
        page.goto(url)
        expect(page.locator(".deck-usage")).to_contain_text("1 request · 10 tokens")
        expect(page.locator(".quota-summary")).to_contain_text("50%")
        english_ui(page)
        page.goto(url + "#usage")
        page.select_option("[data-usage-model]:visible", "example-lite")
        expect(page.locator("[data-total-usd]:visible")).to_contain_text("$1.25")
        expect(page.locator("[data-usage-user]:visible")).to_have_count(0)
        page.click('[data-usage-period="usage72h"]:visible')
        expect(page.locator("[data-total-usd]:visible")).to_contain_text("$2.50")
        expect(page.locator("[data-usage-user]:visible")).to_have_count(0)
        page.goto(url + "#members")
        expect(page.locator(".member-recent")).to_contain_text("$1.25")
        page.click(".member-person summary")
        amounts = page.locator(".member-key-usage")
        expect(amounts.last).to_contain_text("$2.50")
        with closing(sqlite3.connect(server.a.ledger)) as db:
            db.execute("UPDATE request_events SET at=at-?", (100 * 3600 * 10**9,))
            db.commit()
        # Advance the cache, but give both responses the same wall-clock
        # second. Neither an empty ranking nor a missing roster is stale usage.
        with patch("cpa_deck.service.time", wraps=time) as clock:
            clock.time.return_value = page.evaluate("lastPayload.generatedAt")
            clock.monotonic.return_value = time.monotonic() + 30
            page.evaluate("() => load(true)")
            expect(amounts).to_have_text(["0 requests · Billed $0.00"] * 2)
            server.cpa.fail = 503
            clock.monotonic.return_value += 30
            page.evaluate("() => load(true)")
            expect(amounts).to_have_text(["Usage unconfirmed"] * 2)
            server.cpa.fail = 0
            server.cpa.keys[:] = [rid()]
            server.cpa.sync(server.cpa.keys)
            clock.monotonic.return_value += 30
            page.evaluate("() => load(true)")
            new_id = key_id(server.cpa.keys[0])
            expect(page.locator("[data-member-key]")).to_have_attribute("data-member-key", new_id)
            expect(page.locator("[data-member-key-budget]")).to_have_count(0)
            page.locator(".member-person summary").click()
            expect(amounts).to_have_text(["0 requests · Billed $0.00"] * 2)
        english_ui(page)
        page.close()
    with connected("billing", "keeper", codex=True) as server:
        for path in (server.a.ledger, server.a.keeper_db):
            path.rename(path.with_suffix(".held"))
        server.grant()
        page = authenticated(browser, server, MEMBER, 320, errors)
        page.goto(url)
        upstream_login(page)
        leave_upstream(page)
        expect(page.locator(".quota-summary")).to_contain_text("temporarily unavailable")
        expect(page.locator("body")).to_contain_text("Billing ledger is temporarily unavailable")
        page.goto(url + "#usage")
        expect(page.locator(".key-usage-head")).to_contain_text("Member charges")
        expect(page.locator(".usage-empty-message")).to_contain_text("Total unavailable")
        english_ui(page)
        page.close()
    assert not errors, errors
    print("Existing CPA, read-only access, optional add-ons and offline sources OK", flush=True)


def inspect_renewal(page, protected):
    # Expired Access must not leave a profile or a one-time key visible.
    expired = []

    def expire(route):
        expired.append(True)
        route.fulfill(status=302, headers={"Location": "/sign-in"})

    page.route("**/ops-access", expire)
    assert not page.evaluate("verifyManagementAccess()")
    login = page.locator("#opsSessionRenewal")
    expect(login).to_be_visible()
    expect(login.locator("a")).to_be_focused()
    expect(protected).to_be_hidden()
    page.keyboard.press("Escape")
    expect(login).to_be_visible()
    expect(protected).to_be_hidden()
    fits(page)
    page.evaluate("refreshVisibleView()")
    assert len(expired) == 1
    page.unroute("**/ops-access", expire)
    login.get_by_role("button").click()
    expect(login).to_have_count(0)
    expect(protected).to_be_visible()


def choose_aligned(form):
    """Read the selected civil time independently of the JS that encodes the request."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    mode = form.locator("[name=cycleMode]")
    date = form.locator("[name=cycleDate]")
    clock = form.locator("[name=cycleTime]")
    expect(date).to_be_hidden()
    mode.select_option("unified")
    expect(date).to_be_visible()
    expect(clock).to_be_visible()
    zone = form.locator(".cycle-fields").get_attribute("data-zone")
    civil = datetime.fromisoformat(date.input_value() + "T" + clock.input_value())
    anchor = int(civil.replace(tzinfo=ZoneInfo(zone)).timestamp())
    assert time.time() < anchor <= time.time() + 86400
    assert form.evaluate("""root => {
        const fields = [...root.querySelectorAll('.cycle-fields input,.cycle-fields select')];
        const boxes = fields.map(el => el.getBoundingClientRect());
        return boxes.length === 3 && boxes.every((r,i) =>
            r.height >= 44 && r.width >= 110 &&
            boxes.slice(0,i).every(a => a.right <= r.left || a.left >= r.right ||
              a.bottom <= r.top || a.top >= r.bottom));
    }""")
    return anchor


def exercise(browser, english=False, save=False):
    from tests.test_issuance import change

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
        page.goto(ORIGIN + "/admin/" + suffix)
        link = page.locator("#nativeBilling")
        start = upstream_login(page)
        expect(page.locator(".tool-tabs [data-pool-tool]")).to_have_count(1)
        start.focus()
        expect(start).to_be_focused()
        inspect_renewal(page, start)
        leave_upstream(page)
        expect(page.locator("#overviewTitle")).to_be_focused()
        expect(link).to_have_attribute("href", BILLING_LINK)
        expect(link).to_have_attribute("rel", "noopener noreferrer")
        page.select_option("#workspacePool", "ocean")
        expect(link).to_be_hidden()
        expect(page.locator("#upstreamShortcut[hidden]")).to_have_count(1)
        expect(page.locator("[data-codex-pool]")).to_have_count(0)
        expect(link).not_to_have_attribute("href", BILLING_LINK)
        expect(page.locator("#nativeKeeper")).to_have_attribute(
            "href", "https://metrics.example.com/"
        )
        page.select_option("#workspacePool", "spruce")
        page.goto(ORIGIN + "/admin/#registry")
        # A cold site-management view has a pool directory but no status yet.
        page.reload()
        expect(page.locator("#registry-list")).to_be_visible()
        assert page.evaluate("lastPayload === null")
        upstream_login(page)
        expect(page.locator("#upstreamView")).to_be_visible()
        assert page.evaluate("!!poolById(workspacePool)")
        page.goto(ORIGIN + "/admin/#registry")
        disable, enable = ("Disable", "Enable") if english else ("停用", "恢复")
        for action, after in ((disable, enable), (enable, disable)):
            page.get_by_role("button", name=action + " Ocean").click()
            expect(page.locator("#registry-preview")).to_be_visible()
            check_form(page)
            page.click("#registry-confirm")
            expect(page.get_by_role("button", name=after + " Ocean")).to_be_visible()
            assert server.state.enabled(server.b) == (action == enable)
        page.goto(ORIGIN + "/admin/#admins")
        page.click("#add-admin")
        expect(page.locator("#admin-form [name=role]")).to_have_count(0)
        for name, value in (("alias", "team"), ("fullname", "Example User"), ("email", MEMBER)):
            page.fill(f'#admin-form [name="{name}"]', value)
        page.check(f'#pool-list [value="{server.a.number}"]')
        inspect_renewal(page, page.locator("#admin-dialog"))
        expect(page.locator("#admin-form [name=email]")).to_have_value(MEMBER)
        check_form(page)
        page.click("#save-admin")
        expect(page.locator("#admin-list")).to_contain_text(MEMBER)
        page.click("#add-admin")
        for name, value in (("alias", "other"), ("fullname", "Other"), ("email", MEMBER.upper())):
            page.fill(f'#admin-form [name="{name}"]', value)
        page.check(f'#pool-list [value="{server.b.number}"]')
        page.click("#save-admin")
        expect(page.locator("#form-message")).to_contain_text(
            "already listed" if english else "已在管理员名单"
        )
        expect(page.locator("#admin-form [name=email]")).to_be_focused()
        assert server.state.role(MEMBER) == (False, {"spruce"})
        from cpa_deck.permissions import ACTIONS, BASIC, DAILY, NO_DAILY

        assert set(server.state.access(MEMBER)[2]) == {*DAILY, *BASIC}
        check_form(page)
        page.click("#close-editor")
        admin = page.locator("#admin-list article").filter(has_text=MEMBER)
        admin.locator("button").first.click()
        expect(page.locator("[data-plan=daily]")).to_have_attribute("aria-pressed", "true")
        expect(page.locator("[data-plan=read]")).to_have_count(0)
        expect(page.locator("#permission-picker")).to_be_visible()
        expect(page.locator("[data-grant]")).to_have_count(len(ACTIONS) - len(NO_DAILY))
        for grant in ("providerAdd", "oauth", "refresh"):
            expect(page.locator(f"[data-grant={grant}]")).to_have_count(0)
        expect(page.locator("[data-grant=issue]")).to_be_checked()
        page.click("#save-admin")
        expect(page.locator("#admin-dialog")).to_be_hidden()
        assert set(server.state.access(MEMBER)[2]) == {*DAILY, *BASIC}
        page.close()
        print("Admin grant and links OK", flush=True)
        change(server, dict(amount="8.00", period="daily", concurrency=2))
        page = authenticated(browser, server, MEMBER, 390, errors)
        page.goto(ORIGIN + "/pools/spruce/" + suffix)
        connect_codex(page, server, english, errors, issue=True)
        expect(page.locator('#workspaceNav a[href="#members"] .nav-icon')).to_have_attribute(
            "aria-hidden", "true"
        )
        expect(page.locator("#nativeBilling .nav-icon")).to_have_count(1)
        expect(page.locator("#maintenance-view")).to_have_count(0)
        expect(page.locator("#maintenance-link")).to_be_hidden()
        expect(page.locator("[data-global-view]:not([hidden])")).to_have_count(0)
        for native in ("#nativeBilling", "#nativeKeeper", "#nativeConsole"):
            expect(page.locator(native)).to_be_hidden()
            assert not page.locator(native).evaluate_all(
                "xs => xs.some(el=>el.hasAttribute('href'))"
            )
        expect(page.locator("#opsAdministratorsLink")).to_be_hidden()
        expect(page.locator("body")).not_to_contain_text("Ocean")
        page.click("#createCpaKey")
        expect(page.locator("#keyCreateForm [name=memberChoice]")).to_be_hidden()
        expect(page.locator("#keyCreateForm [name=issueAmount]")).to_have_count(0)
        page.fill("#keyCreateForm [name=alias]", "Orchid")
        page.fill("#keyCreateForm [name=fullname]", "Synthetic Member")
        check_form(page)
        page.click("#keyCreateForm [type=submit]")
        page.locator(".credential-result").wait_for()
        inspect_renewal(page, page.locator(".credential-result"))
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

        def open_concurrency():
            member.wait_for()
            if member.get_attribute("open") is None:
                member.locator("summary").click()
            member.locator("[data-member-key-budget]").click()
            page.locator('[data-limit-view="concurrency"]').click()

        # Without a ledger there is no usage column, even for a daily administrator.
        member.wait_for()
        if member.get_attribute("open") is None:
            member.locator("summary").click()
        expect(member.locator("[data-key-limit-cell],[data-member-key-rotate]")).to_have_count(0)
        expect(member.locator("[data-member-overview-id]")).to_have_count(0)
        expect(member.locator(".member-recent, .member-key-usage")).to_have_count(0)
        expect(member.locator("[data-member-key-budget],[data-member-key-delete]")).to_have_count(0)
        expect(page.locator("#keyConcurrencyForm")).to_have_count(0)
        owner = authenticated(browser, server, OWNER, 1100, errors)
        owner.goto(ORIGIN + "/admin/?lang=en#admins")
        row = owner.locator("#admin-list article").filter(has_text=MEMBER)
        row.locator("button").first.click()
        expect(owner.locator("#permission-picker")).to_be_visible()
        more = ("limits", "concurrency", "budgetCycle", "unlimitedBudget", "revoke")
        for right in more:
            item = owner.locator(f"[data-grant={right}]")
            expect(item).not_to_be_checked()
            item.click()
            expect(item).to_be_checked()
        owner.click("#save-admin")
        expect(owner.locator("#admin-dialog")).to_be_hidden()
        assert set(server.state.access(MEMBER)[2]) == {*DAILY, *more, *BASIC}
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.evaluate("void verifyManagementAccess()")
        open_concurrency()
        page.fill("#keyConcurrencyForm [name=concurrency]", "3")
        assert page.locator(".concurrency-field input").evaluate("el => el.offsetHeight >= 44")
        check_form(page)
        page.click("#keyConcurrencyForm [type=submit]")
        expect(page.locator("#budgetFeedback")).to_contain_text(saved)
        page.locator('[data-limit-view="budget"]').click()
        budget = page.locator("#keyBudgetForm")
        expect(page.locator("#budgetPanel .budget-summary")).to_be_visible()
        expect(budget.locator("[name=amount]")).to_have_value("8.00")
        expect(budget.locator("[name=enabled]")).to_be_checked()
        page.fill("#keyBudgetForm [name=amount]", "10")
        page.select_option("#keyBudgetForm [name=period]", "daily")
        anchor = choose_aligned(budget)
        for width in (320, 390, 1024):
            page.set_viewport_size({"width": width, "height": 800})
            budget.evaluate("""form => {
              for (const label of form.querySelectorAll('.budget-fields label:not([hidden])')) {
                const title = label.querySelector('span').getBoundingClientRect();
                const input = label.control.getBoundingClientRect();
                if (input.top - title.bottom < 5 || input.height < 44 || input.width < 110 ||
                    label.scrollWidth > label.clientWidth + 1) throw Error('budget field layout');
              }
              if (form.querySelector('[type="submit"]').offsetHeight < 44) throw Error('save target');
            }""")
            fits(page)
        page.set_viewport_size({"width": 390, "height": 900})
        if not english:
            budget.locator("[name=cycleMode]").select_option("independent")
            expect(budget.locator("[name=cycleDate]")).to_be_hidden()
        check_form(page)
        page.click("#keyBudgetForm [type=submit]")
        expect(page.locator("#budgetFeedback")).to_contain_text(saved)
        assert server.cpa.active[scope(key)]["concurrency_limit"] == 3
        assert server.cpa.active[scope(key)]["plan_id"] in server.cpa.plans
        expect(page.locator("#budgetPanel .budget-summary")).to_be_visible()
        # Declining the change preserves both the current period and the saved amount.
        page.evaluate("""() => {
            window.savedConfirm = window.confirm;
            window.confirm = message => { window.budgetQuestion = message; return false; };
        }""")
        original = dict(server.cpa.submitted_window)
        if english:
            expect(budget.locator("[name=cycleMode]")).to_have_value("unified")
            assert original["cycle_anchor_at"] == time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime(anchor)
            )
        else:
            assert "cycle_anchor_at" not in original
        for amount, period, hint in (
            ("20", "daily", "about $18.00" if english else "剩余约 $18.00"),
            ("1", "daily", "no room" if english else "不足以继续使用"),
            ("20", "weekly", "original cycle" if english else "保留原周期"),
        ):
            page.evaluate("window.budgetQuestion = null")
            budget.locator("[name=amount]").fill(amount)
            budget.locator("[name=period]").select_option(period)
            budget.locator("[type=submit]").click()
            question = page.evaluate("window.budgetQuestion")
            assert question and hint in question, question
            assert server.cpa.submitted_window == original
        page.evaluate("() => { window.confirm = window.savedConfirm; }")
        budget.locator("[name=enabled]").uncheck()
        expect(budget.locator("[name=amount]")).to_be_hidden()
        expect(budget.locator("[type=submit]")).to_have_text(
            "Remove USD budget" if english else "取消美元预算"
        )
        if not english:
            budget.locator("[type=submit]").click()
            expect(page.locator("#budgetFeedback")).to_contain_text(saved)
            expect(budget.locator("[type=submit]")).to_be_hidden()
            assert not server.cpa.active[scope(key)].get("plan_id")
            assert server.cpa.active[scope(key)]["concurrency_limit"] == 3
        page.click("#modalClose")
        if english:
            dim = server.cpa.active[scope(key)]["windows"][0]["dimensions"][0]
            for used, remaining, label in ((9.99999, 0.00001, "< $0.01"), (10, 0, "$0.00")):
                dim.update(used=used, remaining=remaining)
                page.reload()
                member.locator("summary").click()
                member.locator("[data-member-key-budget]").click()
                expect(page.locator(".budget-summary strong").last).to_have_text(label)
                english_ui(page)
                page.click("#modalClose")
        masked = member.locator(".member-key-value code").inner_text()
        confirmations = []
        page.once("dialog", lambda dialog: confirmations.append(dialog.message))
        member.locator("[data-member-key-delete]").click()
        assert len(confirmations) == 1
        assert all(label in confirmations[0] for label in ("Spruce", "ORCHID", masked))
        assert key not in confirmations[0]
        expect(page.locator("#modalTitle")).to_contain_text("deleted" if english else "已删除")
        assert key not in server.cpa.keys and len(server.other.keys) == 1

        # Revoke in a separate owner session while the assigned operator has the pool open.
        assert not errors, errors
        if english:
            page.click("#modalClose")
            page.click("#navToggle")
            expect(page.locator("#navToggle")).to_have_attribute("aria-expanded", "true")
        # Buffer an authorized read before revocation. Exercise both late headers
        # and a late JSON body. Neither may substitute for a read on tab return.
        page.evaluate(
            """async delayBody => {
              await verifyManagementAccess();
              const original = window.fetch;
              let ready, release;
              const buffered = new Promise(resolve => { ready = resolve; });
              const held = new Promise(resolve => { release = resolve; });
              const pause = () => { ready(); return held; };
              window.fetch = async (...args) => {
                if (args[0] !== '/ops-access') return original(...args);
                window.fetch = original;
                const response = await original(...args);
                const data = await response.json();
                response.json = async () => { if (delayBody) await pause(); return data; };
                if (!delayBody) await pause();
                return response;
              };
              const previous = verifyManagementAccess();
              window.returnToTab = () => {
                document.dispatchEvent(new Event('visibilitychange'));
                release();
                return previous;
              };
              await buffered;
            }""",
            english,
        )
        row.locator("button").last.click()
        expect(row).to_have_count(0)
        owner.close()
        assert page.evaluate("returnToTab()") is False
        expect(page.locator("#opsAccessState")).to_be_visible()
        expect(page.locator("#modalBody")).to_be_empty()
        expect(page.locator("#peerMembers")).to_be_empty()
        expect(page.locator("#officialTools a[href]")).to_have_count(0)
        expect(page.locator("#guideView")).to_be_empty()
        expect(page.locator("#workspaceNav")).to_be_hidden()
        expect(page.locator("#navToggle")).to_be_hidden()
        expect(page.locator(".workspace-rail.is-open")).to_have_count(0)
        page.close()
        print("Scoped concurrency, budget and revocation OK", flush=True)
        assert errors in ([(403, "/ops-access")], [(403, "/ops-access"), "error"]), errors


def inspect_pool_profiles(browser):
    from tests.pool_tools import PoolTools
    from tests.test_issuance import edit

    errors = []
    with (
        TemporaryDirectory() as temp,
        closing(sqlite3.connect(Path(temp) / "keeper.db")) as db,
        site(
            upstream=True,
            codex_login=True,
            keeper_db=Path(temp) / "keeper.db",
            keeper_secret="test",
            keeper_port=8320,
            keeper_refresh=True,
            quota_guard=True,
        ) as server,
        patch("cpa_deck.metrics.exchange") as exchange,
        PoolTools().standalone(server.a) as api,
    ):
        db.execute(
            "CREATE TABLE usage_identities(identity,type,auth_type_name,disabled,is_deleted,file_name,account_id)"
        )
        db.commit()
        server.grant(permissions=[])
        for level, width in (("daily", 375), ("advanced", 320), ("lead", 1280), ("owner", 390)):
            owner = level == "owner"
            if not owner:
                edit(server, level, "Set")
            page = authenticated(browser, server, OWNER if owner else MEMBER, width, errors)
            page.goto(ORIGIN + ("/admin/" if owner else "/pools/spruce/"))
            open_upstream(page, "providers")
            modal = page.locator(".pool-tool")

            def action(name):
                return modal.locator(f"[data-tool-action={name}]")

            expect(action("provider-add")).to_be_visible()
            expect(action("provider-models")).to_be_hidden()
            modal.locator(".provider-record > summary").first.click()
            expect(action("provider-models")).to_be_visible()
            expect(action("provider-test")).to_be_visible()
            expect(action("provider-delete")).to_have_count(int(level in ("lead", "owner")))
            expect(action("provider-reveal")).to_have_count(int(level in ("lead", "owner")))
            expect(action("provider-edit")).to_have_count(int(level != "daily"))
            assert api.provider not in page.content() and "custom-example" not in page.content()
            if owner:
                link = page.locator(".tool-native a")
                expect(link).to_have_attribute(
                    "href", "https://panel.example.com/management.html#/ai-providers"
                )
                expect(link).to_have_attribute("rel", "noopener noreferrer")
            else:
                expect(page.locator(".tool-native a")).to_have_count(0)
            fits(page)
            if level != "daily":
                action("provider-edit").click()
                expect(modal.locator("[name=apiKey]")).to_have_value("")
                assert modal.locator("textarea").evaluate("node=>node.readOnly") == (
                    level == "advanced"
                )
                fits(page)
            leave_upstream(page)
            switch = page.locator("[data-quota-guard]")
            expect(switch).to_have_count(0)
            if level == "daily":
                open_upstream(page, "accounts")
                expect(page.locator(".tool-tabs [data-pool-tool=protection]")).to_have_count(0)
                expect(page.locator(".tool-tabs [data-pool-tool=routeView]")).to_have_count(0)
                expect(switch).to_have_count(0)
            else:
                if level == "lead":
                    open_upstream(page, "accounts")
                    page.evaluate("""() => {
                      const real = requestPoolTool;
                      requestPoolTool = (...args) => {
                        if (args[2] !== 'fast') return real(...args);
                        requestPoolTool = real;
                        return new Promise(resolve => {
                          window.finishFast = () => resolve(real(...args));
                        });
                      };
                    }""")
                    page.locator(".tool-tabs [data-pool-tool=protection]").click()
                    page.wait_for_function("() => !!window.finishFast")
                    expect(page.locator(".pool-tool")).to_have_attribute("aria-busy", "true")
                    expect(page.locator(".account-protection")).to_be_hidden()
                    expect(switch).to_be_hidden()
                    page.evaluate("finishFast()")
                    expect(page.locator(".account-protection")).to_be_visible()
                    expect(page.locator(".fast-switch")).to_be_visible()
                else:
                    open_upstream(page, "protection")
                before = level == "lead"
                expect(switch).to_have_attribute("aria-checked", str(before).lower())
                if not owner:
                    switch.click()
                    form = page.locator("#quotaGuardForm")
                    fits(page)
                    with page.expect_response("**/ops-pool-api/spruce/quota/guard") as saved:
                        form.locator("[type=submit]").click()
                    assert saved.value.status == 200
                    expect(form).to_be_hidden()
                    page.wait_for_function(
                        "enabled => poolById(workspacePool).quotaGuard?.enabled === enabled",
                        arg=not before,
                    )
                    open_upstream(page, "protection")
                    if level == "advanced":
                        expect(switch).to_have_count(0)
                        expect(page.locator(".guard-state").first).to_contain_text("已开启")
                    else:
                        expect(switch).to_have_attribute("aria-checked", "false")
            expect(page.locator("#overviewTitle")).to_have_text("上游管理")
            fast = page.locator(".fast-switch")
            if level in ("lead", "owner"):
                before_fast = level == "owner"
                expect(fast).to_have_attribute("aria-checked", str(before_fast).lower())
                expect(fast).to_have_accessible_name("允许 Fast")
                fits(page)
                fast.click()
                expect(modal).to_contain_text("2.5 倍")
                expect(switch).to_be_hidden()
                fits(page)
                action("cancel").click()
                expect(fast).to_have_attribute("aria-checked", str(before_fast).lower())
                fast.click()
                action("confirm").click()
                expect(modal).to_contain_text("已保存并核对本池的 Fast 设置")
                action("back").click()
                expect(fast).to_have_attribute("aria-checked", str(not before_fast).lower())
                assert api.billing_settings["codex_fast_mode_billing"] is True
            else:
                expect(page.locator("[data-fast-slot]")).to_have_count(0)
            if level != "daily":
                switch_upstream(page, "accounts")
            expect(page.locator("[data-codex-pool]")).to_be_visible()
            expect(action("account-models")).to_have_count(2)
            expect(action("account-test")).to_have_count(2)
            expect(action("account-edit")).to_have_count(0 if level == "daily" else 2)
            expect(action("account-status")).to_have_count(0 if level == "daily" else 2)
            expect(action("account-delete")).to_have_count(2 if level in ("lead", "owner") else 0)
            fits(page)
            leave_upstream(page)
            if owner:
                del api.groups[api.family][0]
                open_upstream(page, "providers")
                expect(page.locator(".tool-native a")).to_be_visible()
                expect(modal).to_contain_text("1 个供应商组")
                expect(modal).not_to_contain_text("暂无可显示")
                expect(modal).not_to_contain_text("仅由总管理员")
                assert "other.example.com" not in modal.inner_html()
                fits(page)
            page.close()
        assert not api.probes and not api.saved
        exchange.assert_not_called()
    assert not errors, errors
    print("Standalone upstream controls, masks, native fallback and three profiles OK", flush=True)


def inspect_notice_and_controls(browser):
    from tests.test_issuance import edit

    errors = []
    with (
        patch("cpa_deck.reset_notice._read", return_value=int(time.time()) + 3600),
        site(
            tibosay=True,
            legacy_public=True,
            public_slug="one",
            public_name="One",
            public_quota=True,
        ) as server,
    ):
        path = "/ops-api/status?compact=2&noticePool="
        server.grant(permissions=[])
        page = authenticated(browser, server, MEMBER, 320, errors)
        for lang in ("zh", "en"):
            page.goto(ORIGIN + f"/pools/spruce/?lang={lang}#pools")
            opener = page.locator("#poolDisplayButton")
            expect(opener).to_have_attribute("href", "#display")
            expect(page.locator("#poolWeeklyToggle")).to_be_enabled()
            for width in (320, 390, 421, 861, 1121, 1280):
                page.set_viewport_size(dict(width=width, height=740))
                assert page.evaluate("""() => {
                  const bar = document.querySelector('.topbar');
                  const notice = document.getElementById('codexResetNotice');
                  deckResetNotice.clear();
                  const before = bar.getBoundingClientRect().bottom;
                  const by = Math.floor(Date.now()/1000) + 3600;
                  deckResetNotice.update({by, validFor:60}, performance.now());
                  const rect = notice.getBoundingClientRect();
                  const steady = Math.abs(before - bar.getBoundingClientRect().bottom) <= 1;
                  deckResetNotice.clear();
                  return steady && rect.width > 0 && rect.right <= bar.getBoundingClientRect().right + 1;
                }"""), (lang, width)
                fits(page)
            page.set_viewport_size(dict(width=320, height=740))
            open_workspace_menu(page)
            expect(opener).to_be_visible()
            assert opener.evaluate("el => el.getBoundingClientRect().width >= 44")
            opener.click()
            expect(page.locator("#navToggle")).to_have_attribute("aria-expanded", "false")
            expect(page.locator("#poolDisplay")).to_be_visible()
            expect(page.locator("#poolDisplayPreview li").first).to_be_visible()
            intro = page.locator("#poolDisplay .display-intro")
            expect(intro.locator("#poolDisplayName")).to_have_text("Spruce")
            expect(intro.locator("#poolDisplayState")).to_have_text(
                "Open to everyone" if lang == "en" else "已开放匿名访问"
            )
            visit = intro.locator("#poolDisplayVisit")
            expect(visit).to_be_visible()
            public_url = page.locator("#publicConsole").get_attribute("href")
            assert public_url and urlsplit(public_url).path == "/one/"
            expect(visit).to_have_attribute("href", public_url)
            expect(visit).to_have_attribute("rel", "noopener noreferrer")
            expect(intro.locator("#poolNoticeStatus[role=status]")).to_have_count(1)
            expect(page.locator("[data-public-field=status]")).to_be_visible()
            for key in ("page", "amount", "remaining", "concurrency"):
                expect(page.locator(f"[data-public-field={key}]")).to_have_count(0)
            for width in (320, 390, 421, 861, 1121, 1280):
                page.set_viewport_size(dict(width=width, height=740))
                fits(page)
                layout_sample(page, "display")
                assert page.locator("#poolDisplay").evaluate("""el => {
                  const selector = 'button:not([hidden]), li, .display-intro, a';
                  const items = [...el.querySelectorAll(selector)];
                  const box = id => el.querySelector('#poolDisplay' + id).getBoundingClientRect();
                  const title = box('Name'), visit = box('Visit'), state = box('State');
                  const rows = [...el.querySelectorAll('.notice-switch')].filter(row => row.clientWidth);
                  const aligned = rows.length > 0 && rows.every(row => {
                    const text = row.querySelector('strong'), track = row.querySelector('i');
                    const label = text.getBoundingClientRect(), control = track.getBoundingClientRect();
                    const line = parseFloat(getComputedStyle(text).lineHeight);
                    const bounds = row.getBoundingClientRect();
                    return getComputedStyle(text).fontSize === '16px' && bounds.height >= 47 &&
                      Math.abs(label.top + line / 2 - control.top - control.height / 2) <= 1 &&
                      Math.abs(control.right - bounds.right) <= 1 && label.right <= control.left - 10 &&
                      Math.abs(bounds.left - rows[0].getBoundingClientRect().left) <= 1 &&
                      Math.abs(control.right - rows[0].getBoundingClientRect().right) <= 1;
                  });
                  const repeated = el.querySelector('[data-public-field]:not([data-public-field=money]) small');
                  return title.right <= visit.left + 1 &&
                    aligned && !repeated &&
                    Math.max(title.bottom, visit.bottom) <= state.top + 1 &&
                    items.every(item => item.scrollWidth <= item.clientWidth + 1);
                }"""), (lang, width)
            page.set_viewport_size(dict(width=320, height=740))
        weekly = page.locator("#poolWeeklyToggle")
        expect(weekly).to_have_attribute("aria-checked", "true")
        weekly.click()
        expect(weekly).to_have_attribute("aria-checked", "false")
        assert not server.data(path + server.a.number)["weeklyVisibility"]["enabled"]
        switch = page.locator("#poolNoticeToggle")
        expect(switch).to_have_attribute("aria-checked", "true")
        expect(switch).to_be_enabled()
        switch.press("Space")
        expect(switch).to_have_attribute("aria-checked", "false")
        expect(switch).to_be_focused()
        expect(page.locator("#codexResetNotice")).to_be_hidden()
        assert not server.data(path + server.a.number)["tibosay"]["enabled"]
        assert server.data(path + server.b.number)["tibosay"]["enabled"]
        expect(weekly).to_have_attribute("aria-checked", "false")
        page.evaluate("workspaceNavigate('members')")
        expect(page.locator("#poolDisplay")).to_be_hidden()
        check_member_toolbar(page, 0)
        page.close()
        link_demo_member(server)
        edit(server, "advanced", "Set", permissions=["template", "limits"])
        page = authenticated(browser, server, MEMBER, 360, errors)
        page.goto(ORIGIN + "/pools/spruce/?lang=en#members")
        expect(page.locator("#issueTemplate")).to_be_visible()
        check_member_toolbar(page, 1)
        page.close()
        edit(server, "advanced", "Set", permissions=["template", "limits", "issue"])
        for lang in ("zh", "en"):
            page = authenticated(browser, server, MEMBER, 320, errors)
            page.goto(ORIGIN + f"/pools/spruce/?lang={lang}#members")
            expect(page.locator("#createCpaKey")).to_be_enabled()
            expect(page.locator("#issueTemplate")).to_be_visible()
            expect(page.locator("#batchLimits")).to_be_hidden()
            for width in (320, 360, 390, 425, 520, 768, 1280):
                page.set_viewport_size(dict(width=width, height=740))
                check_member_toolbar(page, 2)
                fits(page)
            page.close()
        for lang in ("zh", "en"):
            page = authenticated(browser, server, OWNER, 1280, errors)
            page.goto(ORIGIN + f"/admin/?lang={lang}#members")
            page.locator("#workspacePool").select_option("spruce")
            for width in (320, 360, 390, 520, 768, 1280):
                page.set_viewport_size(dict(width=width, height=780))
                check_member_toolbar(page, 3)
                fits(page)
            page.set_viewport_size(dict(width=320 if lang == "zh" else 390, height=740))
            expect(page.locator("#createCpaKey")).to_be_enabled()
            page.click("#batchLimits")
            batch = page.locator(".limit-batch")
            expect(batch.locator("[type=checkbox]")).to_have_count(1)
            fits(page)
            batch.locator("[data-select]").click()
            batch.locator("[data-next]").click()
            expect(batch.locator("[data-next]")).to_be_disabled()
            fits(page)
            batch.locator("[name=parallel]").select_option("set")
            batch.locator("[name=count]").fill("0")
            batch.locator("[data-next]").click()
            expect(batch.locator("[role=alert]")).to_be_visible()
            batch.locator("[name=count]").fill("4")
            batch.locator("[name=budget]").select_option("set")
            batch.locator("[name=amount]").fill("22.50")
            batch.locator("[data-next]").click()
            expect(batch.locator("[role=alert]")).to_be_visible()
            batch.locator("[name=period]").select_option("weekly")
            anchor = choose_aligned(batch)
            fits(page)
            batch.locator("[data-next]").click()
            expect(batch).to_contain_text("$22.50")
            fits(page)
            batch.locator("[data-back]").click()
            expect(batch.locator("[name=count]")).to_have_value("4")
            expect(batch.locator("[name=cycleMode]")).to_have_value("unified")
            batch.locator("[data-next]").click()
            if lang == "en":
                batch.locator("[data-next]").click()
                expect(batch).to_contain_text("2 of 2 changes verified")
                records = server.data("/ops-api/keys/limits?pool=" + server.a.number)["keys"]
                assert records[0]["concurrencyLimit"] == 4
                assert records[0]["policy"] == dict(
                    enabled=True, amount="22.50", period="weekly", cycleAnchor=anchor
                )
            else:
                page.click("#modalClose")
                assert not server.cpa.plans
            page.close()
    inspect_interrupted_batch(browser, errors)
    assert not errors, errors


def inspect_interrupted_batch(browser, errors):
    """A double click, a stop and an uncertain receipt never start the next write."""
    with site() as server:
        server.cpa.keys.append("another-native-panel-key")
        server.cpa.sync(server.cpa.keys)
        link_demo_member(server)
        link_demo_member(server, 1)
        path = "/ops-api/keys/limits"
        read = path + "?pool=" + server.a.number
        for mode, count in (("stop", 2), ("uncertain", 3)):
            page = authenticated(browser, server, OWNER, 360, errors)
            writes = []

            def save(route):
                command = route.request.post_data_json
                writes.append(command)
                response = server.data(path, OWNER, command)
                route.fulfill(status=200 if mode == "stop" else 202, json=response)

            page.route("**/ops-api/keys/limits", save)
            page.goto(ORIGIN + "/admin/?lang=zh#members")
            select_workspace_pool(page, "spruce")
            expect(page.locator("#createCpaKey")).to_be_enabled()
            page.click("#batchLimits")
            batch = page.locator(".limit-batch")
            expect(batch.locator("[type=checkbox]")).to_have_count(2)
            batch.locator("[data-select]").click()
            batch.locator("[data-next]").click()
            batch.locator("[name=parallel]").select_option("set")
            batch.locator("[name=count]").fill(str(count))
            batch.locator("[data-next]").click()
            expect(batch).to_contain_text("变更 2 把")
            batch.locator("[data-next]").evaluate(
                """(button, stop) => {
                  button.click();
                  button.click();
                  if (stop) document.querySelector('.limit-batch [data-stop]').click();
                }""",
                mode == "stop",
            )
            expect(batch).to_contain_text("未提交")
            assert len(writes) == 1
            rows = server.data(read)["keys"]
            assert sum(row["concurrencyLimit"] == count for row in rows) == 1
            if mode == "stop":
                expect(batch).to_contain_text("已确认 1 / 2 项")
            else:
                expect(batch).to_contain_text(writes[0]["requestId"])
                page.reload()
                expect(page.locator("#pendingKeyList")).to_contain_text(writes[0]["requestId"])
                assert len(writes) == 1
            fits(page)
            page.close()


def inspect_issuance(browser):
    """Use actual handlers, the simulated native API and a single pool assignment."""
    from cpa_deck.permissions import PRESETS
    from tests.test_issuance import change, edit

    errors = []
    with site() as server:
        server.grant(permissions=[])

        def open_profile(name, width=390, english=False, **options):
            edit(server, name, "Set", **options)
            page = authenticated(browser, server, MEMBER, width, errors)
            page.goto(ORIGIN + "/pools/spruce/" + ("?lang=en" if english else "") + "#members")
            expect(page.locator("#createCpaKey")).to_be_visible()
            fits(page)
            return page

        def named(page):
            row = page.locator(".member-person").filter(has_text=re.compile("lily", re.I))
            row.wait_for()
            if row.get_attribute("open") is None:
                row.locator("summary").click()
            return row

        page = open_profile("lead", 320)
        check_member_toolbar(page, 3)
        page.click("#issueTemplate")
        form = page.locator("#issueTemplateForm")
        form.locator("[name=issueAmount]").fill("12.34")
        form.locator("[name=issuePeriod]").select_option("weekly")
        form.locator("[name=issueSlots]").fill("3")
        choose_aligned(form)
        fits(page)
        # Another administrator saves before this tab confirms. Re-reading
        # must use the new version without repeating the rejected submission.
        change(server, dict(amount="8.00", period="daily", concurrency=2))
        form.locator("[type=submit]").click()
        expect(page.locator("[data-read-template]")).to_be_visible()
        assert [e for e in errors if e != "error"] == [
            (409, "/ops-pool-api/spruce/keys/template")
        ], errors
        errors.clear()
        page.click("[data-read-template]")
        expect(form.locator("[name=issueSlots]")).to_have_value("2")
        expect(form.locator("[name=issuePeriod]")).to_have_value("daily")
        expect(form.locator("[name=cycleMode]")).to_have_value("independent")
        expect(form.locator("[name=cycleDate]")).to_be_hidden()
        form.locator("[name=issueAmount]").fill("12.34")
        form.locator("[name=issuePeriod]").select_option("weekly")
        form.locator("[name=issueSlots]").fill("3")
        form.locator("[type=submit]").click()
        expect(page.locator("#modalBody")).to_contain_text("模板已保存")
        page.click("#modalClose")
        page.wait_for_function(
            "version => memberKeyDirectory.get('spruce')?.templateVersion === version",
            arg=server.directory()["templateVersion"],
        )
        # Imported keys need a named member before CPA Deck can rotate them.
        expect(page.locator(".member-person")).to_have_count(1)
        expect(page.locator("[data-member-key-rotate]")).to_have_count(0)
        expect(page.locator("[data-member-edit]")).to_have_count(0)
        page.locator(".member-person summary").click()
        expect(page.locator(".member-inspector")).to_contain_text("尚未绑定本池成员")
        page.locator("[data-member-key-link]").click()
        profile_form = page.locator("#linkMemberForm")
        expect(profile_form).to_contain_text("其他号池的档案不会合并")
        expect(profile_form.locator("[name=fullname]")).to_have_value("")
        profile_form.locator("[name=alias]").fill("Maple")
        profile_form.locator("[name=fullname]").fill("Example Import")
        profile_form.locator("[type=submit]").click()
        expect(page.locator("#modalBody")).to_contain_text("已绑定本池成员")
        page.click("#modalClose")
        imported = page.locator(".member-person").filter(has_text="Example Import")
        imported.wait_for()
        if imported.get_attribute("open") is None:
            imported.locator("summary").click()
        expect(imported.locator("[data-member-key-create]")).to_have_count(0)
        imported.locator("[data-member-key-rotate]").click()
        rotation = page.locator("#rotateKeyForm")
        original = server.cpa.keys[0]
        expect(rotation.locator("[name=issueAmount],[name=issueSlots]")).to_have_count(0)
        rotation.locator("[type=submit]").click()
        page.locator(".credential-result").wait_for()
        page.click("#modalClose")
        assert len(server.cpa.keys) == 1 and not server.cpa.plans
        assert server.cpa.keys[0] != original and original not in page.content()
        assert server.directory()["members"][0]["alias"] == "Maple"
        page.close()

        page = open_profile("daily")
        check_member_toolbar(page, 1)
        expect(page.locator("#issueTemplate")).to_be_hidden()
        page.click("#createCpaKey")
        form = page.locator("#keyCreateForm")
        expect(form.locator("[name=memberChoice]")).to_be_hidden()
        form.locator("[name=alias]").fill("Lily")
        form.locator("[name=fullname]").fill("Lily Example")
        expect(form.locator("[name=issueAmount]")).to_have_count(0)
        expect(form).not_to_contain_text("12.34")
        form.locator("[type=submit]").click()
        page.locator(".credential-result").wait_for()
        initial = server.cpa.keys[-1]
        assert server.cpa.active[scope(initial)]["concurrency_limit"] == 3
        assert server.cpa.submitted_window["period_seconds"] == 604800
        member = server.directory()["keys"][-1]["memberId"]
        page.click("#modalClose")
        row = named(page)
        expect(
            row.locator(
                "[data-member-key-rotate],[data-member-key-budget],[data-member-key-reveal],[data-member-key-delete]"
            )
        ).to_have_count(0)
        assert initial not in page.content()
        page.close()

        # A custom grant can open a rotation without reading the actual policy.
        page = open_profile("daily", permissions=["issue", "revoke"])
        row = named(page)
        requests = []
        page.on("request", lambda req: requests.append(urlsplit(req.url)))
        change(server, dict(amount="9.87", period="monthly", concurrency=5))
        row.locator("[data-member-key-rotate]").click()
        form = page.locator("#rotateKeyForm")
        expect(form).to_be_visible()
        expect(
            form.locator("[name=issueAmount],[name=issuePeriod],[name=issueSlots]")
        ).to_have_count(0)
        expect(form).not_to_contain_text("9.87")
        assert any(
            u.path.endswith("/keys") and parse_qs(u.query).get("view") == ["members"]
            for u in requests
        )
        assert not any(u.path.endswith(("/keys/template", "/keys/limits")) for u in requests)
        page.click("#modalClose")
        page.close()
        assert server.cpa.keys[-1] == initial
        change(server, dict(amount="12.34", period="weekly", concurrency=3))

        old = [k for k in PRESETS["advanced"] if k not in {"deleteMember", "template"}]
        page = open_profile("advanced", 375, True, permissions=old)
        expect(page.locator("#issueTemplate")).to_be_hidden()
        page.close()
        page = open_profile("advanced", 375, True)
        expect(page.locator("#issueTemplate")).to_be_visible()
        row = named(page)
        expect(row.locator("[data-member-key-reveal]")).to_have_count(0)
        row.locator("[data-member-key-rotate]").click()
        form = page.locator("#rotateKeyForm")
        expect(form).to_be_visible()
        expect(form.locator("[name=issueAmount],[name=issueSlots],[data-unlimit]")).to_have_count(0)
        english_ui(page)
        # An active budget and concurrency limit cannot follow a new scope.
        with page.expect_response("**/keys/rotate") as pending:
            form.locator("[type=submit]").click()
        assert pending.value.status == 409 and pending.value.json()["code"] == "continuity"
        expect(page.locator("#modalBody .operation-wait")).to_be_visible()
        assert [e for e in errors if e != "error"] == [(409, "/ops-pool-api/spruce/keys/rotate")]
        errors.clear()
        assert server.cpa.keys[-1] == initial and len(server.cpa.keys) == 2
        assert server.cpa.active[scope(initial)]["plan_id"] in server.cpa.plans
        assert server.cpa.active[scope(initial)]["concurrency_limit"] == 3
        assert server.directory()["keys"][-1]["memberId"] == member
        page.click("#modalClose")
        assert initial not in page.content()
        next_row = named(page)
        expect(next_row.locator("[data-member-key]")).to_have_attribute(
            "data-member-key", key_id(initial)
        )
        next_row.locator("[data-member-key-delete]").click()
        expect(page.locator("#modalTitle")).to_contain_text("deleted")
        page.click("#modalClose")
        expect(row).to_have_count(0)
        page.locator("[data-show-inactive]").click()
        inactive = named(page)
        expect(inactive.locator("[data-member-remove]")).to_be_visible()
        inactive.locator("[data-member-key-create]").click()
        expect(page.locator("#keyCreateForm [name=memberChoice]")).to_have_value(member)
        expect(page.locator("#keyCreateForm [data-reissue]")).to_be_visible()
        expect(page.locator("#keyCreateForm [name=issueAmount]")).to_be_hidden()
        page.close()

        page = open_profile("advanced", 375, True, permissions=old)
        page.fill("#peerSearch", "lily")
        expect(named(page).locator("[data-member-remove]")).to_have_count(0)
        page.close()
        page = open_profile("lead", 1280)
        page.fill("#peerSearch", "lily")
        named(page).locator("[data-member-remove]").click()
        expect(page.locator("#modalBody")).to_contain_text("Lily Example")
        page.click("#removeInactiveMember")
        expect(page.locator("#modalBody")).to_contain_text("已移除")
        assert member not in [row["memberId"] for row in server.directory()["members"]]
        assert len(server.cpa.keys) == 1
        page.close()
    assert not errors, errors
    from cpa_deck.metrics import Keeper

    summary = dict(sourceAvailable=True, cacheChecked=True, codexAccounts=2, cachedAccounts=0)
    with (
        patch.object(Keeper, "get", return_value=summary),
        patch.object(Keeper, "enqueue") as enqueue,
        site(keeper_refresh=True, keeper_db=Path(__file__).parent / "unused") as server,
    ):
        edit(server)
        page = authenticated(browser, server, MEMBER, 375, errors)
        page.goto(ORIGIN + "/pools/spruce/")
        button = page.locator("[data-quota-refresh]")
        expect(button).to_be_enabled()
        enqueue.assert_not_called()
        for index, (ack, message) in enumerate(
            [(2, "Keeper 已接收请求"), (1, "部分刷新任务尚未确认")], 1
        ):
            enqueue.return_value = dict(requested=2, acknowledged=ack)
            page.evaluate("""() => {
                const button = document.querySelector('[data-quota-refresh]');
                button.click();
                button.click();
            }""")
            expect(page.locator(".refresh-notice")).to_contain_text(message)
            expect(button).to_be_enabled()
            assert enqueue.call_count == index
        fits(page)
        page.close()
    assert not errors, errors
    print("Issue policy, scope, one-time key, rotation, retirement and removal OK", flush=True)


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
            layout_sample(page, "setup")
            if screenshots and (width == 1280 and mode == "new" or (width, lang) == (360, "en")):
                name = "setup-mobile" if width == 360 else "setup-en" if lang == "en" else "setup"
                page.screenshot(path=ROOT / "docs/images" / (name + ".png"))
            page.locator('button[value="' + mode + '"]').click()
            if width == 320 and lang == "en":
                # A discarded invalid time must not invisibly block review.
                page.select_option('[name="deck_mode"]', value="check")
                page.locator('[name="deck_time"]').fill("")
                page.select_option('[name="deck_mode"]', value="off")
                if mode == "new":
                    page.check('[name="maintenance"]')
                    page.check('[name="keeper_updates"]')
                    page.fill('[name="cpa"]', "02:01")
                    page.fill('[name="keeper"]', "")
                    page.uncheck('[name="maintenance"]')
                page.click('button[value="review"]')
                expect(page.locator("[role=alert]")).to_contain_text("pool ID")
                page.fill('[name="slug"]', "garden")
                if mode == "new":
                    page.click('button[value="review"]')
                    expect(page.locator("[role=alert]")).to_contain_text("API hostname")
                    page.fill('[name="api"]', "api.example.com")
                page.select_option('[name="deck_mode"]', value="check")
                page.fill('[name="deck_time"]', "01:02")
                if mode == "new":
                    page.check('[name="maintenance"]')
                    page.fill('[name="cpa"]', "02:15")
                    page.fill('[name="keeper"]', "02:15")
                    page.fill('[name="billing"]', "")
                for _ in range(2):
                    page.click('button[value="review"]')
                    expect(page.locator("[role=alert]")).to_contain_text("five-minute")
                    expect(page.locator('[name="deck_time"]')).to_have_value("01:02")
                    expect(page.locator('input[aria-invalid="true"]')).to_have_count(
                        4 if mode == "new" else 1
                    )
                    if mode == "new":
                        expect(page.locator("#cpa-error")).to_contain_text("already in use")
                        expect(page.locator('[name="billing"]')).to_have_value("")
                    assert not app.plan
                    fits(page)
                if mode == "new":
                    page.uncheck('[name="maintenance"]')
                page.select_option('[name="deck_mode"]', value="off")
                page.click('button[value="review"]')
                expect(page.locator("h1")).to_have_text("Review and install")
                assert not app.schedule and not app.price_time and app.deck_mode == "off"
                page.click('button[value="back"]')
            page.locator('[name="slug"]').fill("spruce")
            expect(page.locator('[name="deck_mode"]')).to_have_value("off")
            zone = page.locator('[name="timezone"]')
            expect(zone).to_be_visible()
            zone.select_option(label="Europe/Paris")
            page.select_option('[name="deck_mode"]', value="check")
            page.locator('[name="deck_time"]').fill("06:15")
            if mode == "new":
                page.locator('[name="api"]').fill("api.example.com")
                expect(page.locator('[name="quota_guard"]').locator("..")).to_contain_text(
                    "Auto-pause & resume" if lang == "en" else "账号自动启停"
                )
                expect(page.locator("input:checked")).to_have_count(0)
                page.locator('[name="writes"]').check()
                expect(page.locator('[name="native_write"]').locator("..")).to_contain_text(
                    "Add accounts and edit panel settings"
                    if lang == "en"
                    else "添加账号与修改官方面板配置"
                )
                page.locator('[name="native_write"]').check()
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
            notice = page.locator('[name="tibosay"]')
            expect(notice).not_to_be_checked()
            expect(notice.locator("..")).to_contain_text(
                "Allow TiboSay lookups" if lang == "en" else "允许查询 TiboSay"
            )
            notice.check()
            fits(page)
            page.locator('button[value="review"]').click()
            expect(page.locator("h1")).to_have_text(
                "Review and install" if lang == "en" else "核对后安装"
            )
            assert app.tibosay and app.timezone == "Europe/Paris"
            expect(page.locator("body")).to_contain_text("Europe/Paris")
            expect(page.locator("li").filter(has_text="TiboSay")).to_contain_text(
                "shown by default per pool" if lang == "en" else "各池默认显示"
            )
            fits(page)
            if mode == "new":
                assert app.price_time == "04:45:00"
                assert app.times["cpa"] == "02:40:00" and set(app.schedule) == {"keeper", "billing"}
            else:
                assert app.connections == checked
            page.locator('button[value="back"]').click()
            expect(page.locator('[name="slug"]')).to_have_value("spruce")
            expect(notice).to_be_checked()
            expect(zone).to_have_value("Europe/Paris")
            notice.uncheck()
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
            assert not app.tibosay
            expect(page.locator('[name="confirm"]')).not_to_be_checked()
            page.locator('[name="confirm"]').check()
            page.locator('button[value="install"]').click()
            expect(page.locator("h1")).to_have_text(
                "Installation complete" if lang == "en" else "安装完成"
            )
            expect(page.locator("body")).to_contain_text("18743" if mode == "new" else "8740")
            expect(page.locator("body")).to_contain_text(
                "Daily check only · 06:15" if lang == "en" else "每天只检查 · 06:15"
            )
            if mode == "new":
                expect(page.locator("ol li")).to_have_count(3)
                first = page.locator("ol li").first
                expect(first).to_contain_text(
                    "Add upstream account" if lang == "en" else "添加上游账号"
                )
                expect(first).to_contain_text("device code" if lang == "en" else "设备码")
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
    parser.add_argument("--only", choices=("demo", "writes", "language", "existing", "delegated"))
    args = parser.parse_args()
    with sync_playwright() as app:
        browser = app.chromium.launch(
            channel=args.channel,
            args=["--disable-gpu", "--renderer-process-limit=2", "--disable-background-networking"],
        )
        failures = []

        def run(check, *params, **options):
            # During layout review, finish the other independent synthetic journeys.
            # Keep every failure and fail the job even if later checks succeed.
            try:
                check(browser, *params, **options)
            except Exception as exc:
                if args.only or args.screenshots or not os.getenv("DECK_LAYOUT_REVIEW"):
                    raise
                exc.add_note(check.__name__)
                failures.append(exc)
                for context in browser.contexts:
                    context.close()

        try:
            if args.only in (None, "demo"):
                run(inspect_demo, args.screenshots)
            if args.only in (None, "writes"):
                run(exercise, save=args.screenshots)
                run(inspect_notice_and_controls)
                run(inspect_issuance)
                run(inspect_pool_profiles)
                run(inspect_new_admin, managed=False)
            if args.only in (None, "existing"):
                run(inspect_member_directory)
                run(inspect_sign_in_recovery)
                run(inspect_edit_conflicts)
                run(inspect_roster_recovery)
                run(inspect_native_revisions)
                run(inspect_personal_permissions, args.screenshots)
                run(inspect_limit_confirmation)
                run(inspect_budget_recovery)
                run(inspect_limits_on_return)
                run(inspect_directory_recovery)
                run(inspect_pending_access)
                run(inspect_lost_replies)
                run(inspect_existing)
            if args.only in (None, "language"):
                run(inspect_language, args.screenshots)
                run(inspect_managed_language, args.screenshots)
                run(inspect_first_run, args.screenshots)
                run(exercise, english=True, save=args.screenshots)
            if args.only in (None, "delegated"):
                from tests.pool_portal import managed_site

                with managed_site():
                    run(inspect_pool_entry)
                    run(inspect_new_admin, managed=True)
                    run(inspect_pool_rights)
                    run(inspect_pool_return)
                    run(inspect_managed_logins)
                    run(inspect_pool_tools)
            if failures:
                raise ExceptionGroup("Browser checks failed", failures)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
