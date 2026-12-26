/* Navigation follows the pool list returned by the verified Access session. */
const workspaceNames = {pools:deckT("号池概览"),usage:deckT("用量统计"),members:deckT("成员与密钥"),guide:deckT("使用指南"),host:deckT("服务器状态"),registry:deckT("号池管理"),admins:deckT("管理员权限"),maintenance:deckT("更新与维护")};
const legacyViews = {overview:'pools',history:'pools',operations:'pools'};
let workspaceView = 'pools';
let workspacePool = scopedPoolId || readPreference('opsPool', '');
const poolSelect = document.getElementById('workspacePool');
const operationsView = document.getElementById('operationsView');
const hostView = document.getElementById('hostView');
const poolsView = document.getElementById('poolsView');
const menuToggle = document.getElementById('navToggle');
const rail = document.querySelector('.workspace-rail');
const alertPanel = els.alertList.closest('.panel');
const adminLink = document.getElementById('opsAdministratorsLink');
const adminView = document.getElementById('adminView');
const registryLink = document.getElementById('opsRegistryLink');
const registryView = document.getElementById('registryView');
let adminBundle;
function prepareAdmins() {
  if (scopedAdmin || !httpsAccess || managementAccessBlocked) return;
  if (!adminBundle) {
    if (!document.getElementById('adminStyle')) {
      const style = document.createElement('link');
      style.id = 'adminStyle';
      style.rel = 'stylesheet';
      style.href = '/ops/admins.css?v=0.3.0';
      document.head.append(style);
    }
    adminBundle = import('/ops/admins.js?v=0.3.0').catch(() => {
      adminBundle = null;
    });
  }
  return adminBundle;
}
if (scopedAdmin) {
  adminView.remove();
  registryView.remove();
  document.getElementById('maintenance-view').remove();
  document.querySelectorAll('[data-global-view]').forEach(node => { node.hidden = true; });
} else {
  for (const link of [adminLink, registryLink, document.getElementById('maintenance-link')]) {
    link.addEventListener('pointerenter', prepareAdmins);
    link.addEventListener('focus', prepareAdmins);
  }
  hostView.append(els.hostDetails.closest('.panel'), alertPanel);
  document.querySelector('[data-workspace-view="host"]').hidden = false;
}
document.querySelector('.side-column').remove();
let pendingSection = null;
function workspaceMatchesOperation(row) {
  const pool = String(row.pool || '');
  if (workspaceView === 'host') return !pool || !poolSlugById[pool] && !poolDefinitions[pool];
  return pool === workspacePool || pool === poolSlugById[workspacePool];
}
function workspaceSelectPool(pool) {
  const stacks = (lastPayload?.cliproxyStacks && !window.isAdminView() ? lastPayload.cliproxyStacks : null) || (httpsAccess
    ? Object.entries(poolDefinitions).map(([publicSlug, pool]) => ({publicSlug, id:pool.id})) : []);
  const previous = workspacePool;
  const selected = stacks.find(item => String(item.id) === String(pool) || item.publicSlug === pool);
  workspacePool = scopedPoolId || String(selected?.id || stacks[0]?.id || pool || '');
  if (scopedAdmin || !stacks.length) return;
  if (previous !== workspacePool) savePreference('opsPool', workspacePool);
}
function refreshPoolLabel() {
  // The member list can span pools while shortcuts still target the workspace pool.
  let name = '';
  if (!managementAccessBlocked && !window.isAdminView() && workspaceView !== 'host') {
    name = workspaceView === 'members' && !scopedAdmin
      ? document.getElementById('peerPoolFilter').selectedOptions[0]?.label || ''
      : poolDefinitions[scopedPoolSlug || poolSlugById[workspacePool]]?.name || '';
  }
  setMarkup(document.getElementById('navPool'), compactPoolName(name));
}
function refreshPoolLinks() {
  const slug = poolSlugById[workspacePool];
  const currentPool = !managementAccessBlocked && slug && poolDefinitions[slug];
  if (currentPool) {
    poolSelect.value = slug;
    const filter = document.getElementById('peerPoolFilter');
    if (filter.dataset.lastPool !== slug) {
      const selected = !scopedAdmin && !filter.dataset.lastPool && !filter.value ? '' : slug;
      filter.dataset.lastPool = slug;
      if (filter.value !== selected) {
        filter.value = selected;
        if (workspaceView === 'members') filter.dispatchEvent(new Event('change'));
      }
    }
  }
  refreshPoolLabel();
  const valid = Boolean(currentPool && httpsAccess);
  const tools = document.getElementById('officialTools');
  if (!valid) {
    tools.hidden = true;
    delete poolSelect.dataset.linkedPool;
    tools.querySelectorAll('a').forEach(link => link.removeAttribute('href'));
    return;
  }
  if (poolSelect.dataset.linkedPool === slug && poolSelect.value === slug) return;
  tools.hidden = false;
  poolSelect.dataset.linkedPool = slug;
  if (deckOptions.standalone) {
    const links = poolDefinitions[slug].links;
    const targets = {nativeConsole:'CPAMC', nativeKeeper:'Keeper', nativeBilling:'Billing', publicConsole:'Public'};
    let count = 0;
    for (const [id,name] of Object.entries(targets)) {
      const node = document.getElementById(id);
      node.removeAttribute('href');
      node.hidden = true;
      if (!links[name]) continue;
      const url = new URL(links[name],location.origin);
      if (url.username || url.password || url.search ||
          (url.protocol !== 'https:' && !(deckOptions.demo && name === 'Public' && url.origin === location.origin))) continue;
      node.href = name === 'Public' ? deckLocale.link(url.href) : url.href;
      node.hidden = false;
      count++;
    }
    document.getElementById('officialTools').hidden = !count;
  } else {
    const native = deckFeature('native');
    const panel = `/pool-native/${slug}/management.html`;
    const origin = document.querySelector('meta[name="deck-public"]')?.content;
    const showPublic = origin && (!deckOptions.managed || deckOptions.publicPools?.includes(slug));
    const paths = {
      nativeConsole: native && panel,
      nativeKeeper: native && `/ops-pool-api/${slug}/keeper-native/`,
      nativeBilling: native && deckOptions.managed && panel + '#/plugin-pages/cpa-key-billing/0',
      publicConsole: showPublic && origin + '/' + (poolDefinitions[slug].code || slug) + '/',
    };
    for (const [id, path] of Object.entries(paths)) {
      const link = document.getElementById(id);
      link.hidden = !path;
      if (path) link.href = id === 'publicConsole' ? deckLocale.link(path) : path;
      else link.removeAttribute('href');
    }
    tools.hidden = !Object.values(paths).some(Boolean);
  }
  document.querySelector('#officialTools small').textContent = poolDefinitions[slug].name + ` ${deckT("· 快捷入口")}`;
}

// Only offer a handoff for this session's current, explicitly configured client URL.
// A configured URL does not prove that DNS, TLS or the gateway is ready.
function clientAddress(pool, stack) {
  if (!pool || !stack || stack.id !== pool.id || deckOptions.demo ||
      stack.unavailable || els.syncStatus.classList.contains('bad')) return '';
  return httpsApiBaseUrl(poolSlugById[pool.id], stack.apiExternalUrl);
}

function demoGuideLinks(slug, report, manual) {
  const path = scopedAdmin ? `/ops/#pool-${slug}` : `/ops/pools/${slug}/#members`;
  const label = scopedAdmin ? deckT("预览总管理员视图") : deckT("预览池管理员视图");
  return `<aside class="guide-handoff guide-preview"><h2>${deckT("对照演示视图")}</h2>
    <p>${deckT("演示使用虚构数据，只能查看。正式站点的视图由登录身份和授权决定。")}</p>
    <a href="${escapeHtml(deckLocale.link(path))}">${label} →</a>
    ${report ? `<a href="${escapeHtml(report)}">${deckT("公开用量页")} →</a>` : ''}
    <p class="guide-privacy">${manual}</p></aside>`;
}

function renderGuide() {
  const view = document.getElementById('guideView');
  const pool = deckPool(workspacePool);
  if (managementAccessBlocked || !httpsAccess || !pool) {
    setMarkup(view, '');
    return;
  }
  const stack = poolById(pool.id);
  const solo = deckOptions.standalone, demo = deckOptions.demo;
  const issue = mayIssueKey(pool.id);
  const limitsEnabled = solo ? pool.limits : deckFeature('billing');
  const ledger = !solo || pool.ledger;
  const report = document.getElementById('publicConsole');
  const external = !report.hidden && report.getAttribute('href');
  const steps = [];
  const jump = key => `<a href="#${key}">${escapeHtml(workspaceNames[key])} <span aria-hidden="true">→</span></a>`;
  const revision = /^\d+\.\d+\.\d+$/.test(deckOptions.version) ? 'v' + deckOptions.version : 'main';
  const manual = `<a href="https://github.com/ZenithSeraph/cpa-deck/blob/${revision}/docs/ACCESS${deckLocale.english ? '_EN' : ''}.md" target="_blank" rel="noopener noreferrer">${deckT("打开域名与 Access 图文教程")} ↗</a>`;
  const step = (title, paragraphs, link = '') => {
    const index = steps.length + 1;
    steps.push(`<details${index === 1 ? ' open' : ''}>
      <summary><span aria-hidden="true">${String(index).padStart(2, '0')}</span>${title}</summary>
      <div>${paragraphs.map(text => `<p>${text}</p>`).join('')}${link}</div></details>`);
  };
  if (demo) {
    step(deckT("找出受限账号"), [
      deckT("在「账号额度详情」选择「受限」，查看哪个额度窗口已用完，以及预计恢复时间。")
    ], jump('pools'));
    step(deckT("核对成员与密钥"), [scopedAdmin
      ? deckT("这个示例只分配了当前池。展开成员查看每把 Key 的预算和并发上限。")
      : deckT("查看当前池的成员与限制。总管理员还能切换号池、分配管理权限和安排全站维护。")
    ], jump('members'));
  } else if (scopedAdmin) {
    step(deckT("核对当前池"), [deckT("用获授权的邮箱打开 /ops/pools/，在列表中选择号池。找不到目标池时，先请总管理员核对邮箱、池权限和启用状态。")], jump('pools'));
  } else {
    step(deckT("设置管理入口"), [
      deckT("安装时指定的邮箱是唯一总管理员，入口为 /ops/。Access 验证身份，Deck 决定权限。"),
      deckT("在隐私窗口确认管理域要求登录。为模型 API 单独配置网关和证书，公开用量页使用第三个域名。")
    ], manual);
  }
  if (!demo) {
    const upstream = [];
    if (mayAddCodex(pool)) upstream.push(deckT("已有可用上游可跳过。空池在概览添加 Codex 账号，完成登录后把完整回调地址粘回原窗口。不要转发回调地址。"));
    if (deckOptions.managed && deckFeature('native') && deckFeature('native_write')) {
      const panel = [];
      if (deckAllows('providers')) panel.push(deckT("管理供应商 Key"));
      if (deckAllows('models')) panel.push(deckT("获取模型列表"));
      if (deckAllows('test')) panel.push(deckT("测试手填 Key（可能收费）"));
      if (panel.length) upstream.push(deckT("快捷入口 → CPA 官方管理。你已获授权的操作为{0}。", panel.join(deckT("、"))));
      if (!deckAllows('providers')) upstream.push(deckT("添加或修改供应商 Key 需要「管理供应商 Key」权限。"));
      if (!deckAllows('oauth')) upstream.push(deckT("添加 Codex 账号需要「添加 OAuth 账号」权限。"));
    } else if (!solo && deckOptions.managed) {
      upstream.push(deckT("本站未开启官方面板写入。需要添加账号或供应商 Key 时，请联系总管理员。"));
    } else if (!upstream.length) {
      upstream.push(solo && pool.codexLogin ? deckT("添加 Codex 账号需要「添加 OAuth 账号」权限。")
        : deckT("已有可用上游可跳过。需接入新账号时，请联系管理员。"));
    }
    step(deckT("接入上游账号"), upstream, jump('pools'));
    if (!scopedAdmin) {
      const assign = deckFeature('administrators');
      step(deckT("邀请池管理员"), assign ? [
        deckT("在「管理员权限」分配号池，选择「只读」或「日常管理」。需要单独调整时选「自定义」。这套权限对该管理员的所有池生效。将邮箱加入 Access 允许名单。"),
        deckT("请对方访问 /ops/pools/，验证只能进入授权池。撤权时移除 Deck 权限，再撤回 Access 授权和会话。")
      ] : [deckT("本机未开启管理员分配。需要邀请时，请先在托管配置开启此功能。")], assign ? jump('admins') : '');
    }
    step(issue ? deckT("发放个人 Key") : deckT("成员与密钥"), [
      issue ? deckT("确认池名后新建 CPA Key，为每位使用者选择或创建成员。新 Key 只显示一次，立即保存并单独发送。")
        : !keyIssuingEnabled(pool.id) ? deckT("当前池未开启 Key 写入。已有 Key 可继续使用。")
          : deckT("新建 Key 需要「发放下游 Key」权限。已有 Key 可继续使用。"),
      !limitsEnabled ? deckT("当前池未开启 Billing 限额写入。")
        : deckAllows('limits') ? deckT("在 Key 的使用限制里设置预算和并发。若 Billing 尚未同步，请先核对再交付。")
          : deckT("修改使用限制需要「设置预算与并发上限」权限。")
    ], jump('members'));
  }
  step(deckT("核对用量与公开范围"), [
    ledger ? deckT("首笔请求后，在内页按成员、Key 或模型核对用量和费用。仅查看模型列表不会产生推理用量。")
      : deckT("本池未连接 Billing 账本，无法在 Deck 查看请求量和费用。"),
    external ? deckT("公开页链接可在快捷入口找到。请用隐私窗口核对展示范围，留意小样本和公开别名。")
      : deckT("当前池没有公开页入口。需要时由总管理员单独配置，使用者无需登录 Deck。")
  ], ledger ? jump('usage') : '');
  if (!scopedAdmin && !demo && canMaintain) {
    step(deckT("安排维护"), [deckOptions.deckUpdates
      ? deckT("先核对站点时区和执行时间。每日检查不会安装，自动安装会短暂重启 Deck。")
      : deckT("在「更新与维护」查看当前版本。要从网页更新 Deck，请先在主机上配置更新器。")
    ], jump('maintenance'));
  }

  const address = clientAddress(pool, stack);
  const instructions = address && [
    deckT("兼容 OpenAI 的客户端"), `Base URL  ${address}`,
    deckT("模型请使用本池可用的模型 ID。API Key 会单独发送，无需登录 Deck。")
  ].join('\n');
  const handoff = instructions ? `<p>${deckT("选择兼容 OpenAI 的客户端，填入下方地址。模型填本池提供的确切名称，API Key 单独发送。")}</p>
    <div class="guide-address"><span>Base URL</span><code dir="ltr">${escapeHtml(address)}</code></div>
    <div class="guide-copy"><button class="btn btn-sm" type="button" data-copy="${escapeHtml(instructions)}">${controlContent('copy', deckT("复制接入说明"))}</button>
    <small>${deckT("不含 Key")}</small></div>` :
    `<p>${deckT("当前没有可供交付的地址。确认本池的外部 HTTPS 地址后再发给使用者。")}</p>
    ${solo && !scopedAdmin ? `<p>${deckT("已有 CPA 沿用原地址。若要在这里显示，请在池配置中填写 api_url。")}</p>` : ''}`;
  const role = scopedAdmin ? deckT("池管理员") : deckT("总管理员");
  const side = demo ? demoGuideLinks(poolSlugById[workspacePool], external, manual) :
    `<aside class="guide-handoff"><h2>${deckT("交给使用者")}</h2>${handoff}
      <p class="guide-privacy">${deckT("先验证外部地址。只给客户端 Key，不发送管理密钥、登录信息或回调地址。")}</p></aside>`;
  setMarkup(view, `<div class="guide-intro"><h2>${escapeHtml(pool.name)}</h2><span>${role}</span></div>
    <div class="guide-layout"><div class="guide-steps">${steps.join('')}</div>${side}</div>`);
}

const refreshing = new Set();
function setRefreshBusy(source, busy) {
  if (busy) refreshing.add(source);
  else refreshing.delete(source);
  updateRefreshButton();
}
function refreshSource() {
  if (window.isAdminView()) return 'admins';
  return workspaceView === 'members' && lastPayload && els.syncStatus.hidden ? 'members' : 'status';
}
function updateRefreshButton() {
  const busy = refreshing.has(refreshSource());
  els.refreshBtn.disabled = busy;
  els.refreshBtn.setAttribute('aria-busy', String(busy));
}
els.refreshBtn.addEventListener('click', () => {
  const source = refreshSource();
  if (source === 'members') return void refreshSelectedDirectory();
  if (source === 'admins') return void loadAdmins();
  void load(true);
});
async function loadAdmins() {
  const view = workspaceView;
  setRefreshBusy('admins', true);
  try {
    const module = await prepareAdmins();
    if (workspaceView !== view || managementAccessBlocked || !httpsAccess || scopedAdmin) return;
    if (module?.matchingPage) await module.activate();
    else {
      const status = document.getElementById(view === 'registry' ? 'registry-status' : view === 'maintenance' ? 'maintenance-status' : 'page-message');
      status.dataset.error = 'true';
      status.textContent = deckT("管理界面未能加载。请重新加载页面后再操作。");
    }
  } finally {
    setRefreshBusy('admins', false);
  }
}
function workspaceApplyView() {
  const business = workspaceView === 'pools' || workspaceView === 'usage';
  const host = workspaceView === 'host' && !scopedAdmin;
  for (const node of document.querySelectorAll('[data-workspace-section]')) {
    node.hidden = node === poolsView ? !business : node.dataset.workspaceSection !== workspaceView;
  }
  const showCount = workspaceView === 'members' && lastPayload && !els.syncStatus.classList.contains('bad');
  els.syncStatus.hidden = window.isAdminView() || Boolean(showCount) ||
    (workspaceView === 'guide' && !els.syncStatus.classList.contains('bad') && lastPayload !== null);
  document.getElementById('peerStatus').hidden = !showCount;
  const label = deckT("刷新{0}", workspaceNames[workspaceView]);
  els.refreshBtn.title = label;
  els.refreshBtn.setAttribute('aria-label',label);
  updateRefreshButton();
  const historyTarget = host ? hostView : operationsView;
  if (els.operationsPanel.parentElement !== historyTarget) historyTarget.append(els.operationsPanel);
  operationsView.hidden = workspaceView !== 'pools';
  els.operationsPanel.hidden = !host && operationsView.hidden;
  els.overviewGrid.hidden = scopedAdmin || workspaceView !== 'pools';
  for (const link of document.querySelectorAll('[data-workspace-view]')) {
    if (link.dataset.workspaceView === workspaceView) link.setAttribute('aria-current','page');
    else link.removeAttribute('aria-current');
  }
  const tabTitle = `CPA Deck · ${workspaceNames[workspaceView]}${scopedAdmin ? ' · ' + scopedPoolName : ''}`;
  if (document.title !== tabTitle) document.title = tabTitle;
  const title = document.getElementById('overviewTitle');
  if (title.textContent !== workspaceNames[workspaceView]) title.textContent = workspaceNames[workspaceView];
  for (const node of els.stackList.querySelectorAll('.stack-row')) node.hidden = node.id !== `pool-${workspacePool}`;
  for (const node of els.stackList.querySelectorAll('[data-pool-content]')) node.hidden = node.dataset.poolContent !== workspaceView;
  for (const details of els.stackList.querySelectorAll('[data-quota-pool][open]')) updateQuotaAccounts(details);
  if (workspaceView === 'usage') showUsagePanel(workspacePool);
  for (const node of document.querySelectorAll('[data-operations-pool]')) node.hidden = node.dataset.operationsPool !== workspacePool;
  for (const node of document.querySelectorAll('[data-workspace-pool]')) node.setAttribute('aria-pressed', String(node.dataset.workspacePool === workspacePool));
  refreshPoolLinks();
  if (workspaceView === 'guide') renderGuide();
  if (pendingSection && workspaceView === 'pools' && lastPayload) {
    const target = pendingSection === 'history' ? els.operationsPanel : operationsView;
    pendingSection = null;
    target.scrollIntoView({block:'start'});
  }
}
function setMenu(open) {
  rail.classList.toggle('is-open', open);
  menuToggle.setAttribute('aria-expanded', String(open));
  if (open) rail.querySelector('[aria-current="page"]')?.focus();
  menuToggle.textContent = open ? deckT("收起") : deckT("菜单");
}
window.isAdminView = (view = workspaceView) => view === 'admins' || view === 'registry' || view === 'maintenance';
window.workspaceUpdate = workspaceApplyView;
window.workspaceNavigate = function (view, pool, updateHash = true) {
  if (modalMutationPending || managementAccessBlocked) return;
  const section = view === "history" || view === "operations" ? view : null;
  if (Object.hasOwn(legacyViews, view)) view = legacyViews[view];
  if ((!deckHost() && view === 'host') || !Object.hasOwn(workspaceNames, view) || (scopedAdmin && (view === 'host' || window.isAdminView(view))) ||
      (view === 'maintenance' && !canMaintain) || (view === 'registry' && !canManagePools)) view = 'pools';
  const previousView = workspaceView, previousPool = workspacePool;
  if (pool) workspaceSelectPool(pool);
  if (previousView === 'usage' && (view !== 'usage' || previousPool !== workspacePool)) {
    if (els.modalBody.querySelector('[data-stream-timing]')) closeModal();
    releaseUsagePanel(previousPool);
  }
  if (codexFlow && (view !== 'pools' || codexFlow.pool !== workspacePool)) closeModal();
  if (document.getElementById('quotaGuardForm') && (view !== previousView || previousPool !== workspacePool)) closeModal();
  pendingSection = section;
  if (window.isAdminView() && workspaceView !== view) {
    window.clearAdminView?.();
    if (!window.isAdminView(view) && (!lastPayload || Date.now() - lastPayload.generatedAt * 1000 > 15000)) void load();
  }
  workspaceView = view;
  workspaceApplyView();
  if (window.isAdminView() && httpsAccess) {
    void loadAdmins();
  } else if (operationsPayload && (view === 'pools' || view === 'host')) {
    renderOperations(operationsPayload);
  }
  if (updateHash) history.replaceState(null, '', '#' + view);
  if (view === 'members' && lastPayload) window.activateMembers?.();
  const fromMenu = rail.classList.contains('is-open') && rail.contains(document.activeElement);
  setMenu(false);
  if (fromMenu) document.getElementById('overviewTitle').focus({preventScroll:true});
  if (!section) {
    window.scrollTo({top:0,behavior:'auto'});
    if (previousView !== view || previousPool !== workspacePool) {
      const active = previousView === view && (view === 'pools' || view === 'usage')
        ? els.stackList.querySelector('.stack-row:not([hidden]) [data-pool-content]:not([hidden])')
        : document.querySelector('[data-workspace-section]:not([hidden])');
      revealView(active);
    }
  }
};
window.workspaceRender = function () {
  const entries = Object.entries(poolDefinitions);
  const signature = JSON.stringify(entries);
  if (signature !== poolSelect.dataset.signature) {
    poolSelect.dataset.signature = signature;
    delete poolSelect.dataset.linkedPool;
    poolSelect.replaceChildren(...entries.map(([slug,p]) => new Option(p.name,slug)));
    poolSelect.disabled = entries.length < 2;
  }
  workspaceApplyView();
  if (location.hash === '#keeper' && poolSlugById[workspacePool]) {
    if (document.getElementById('nativeKeeper').hasAttribute('href')) location.replace(document.getElementById('nativeKeeper').href);
    return;
  }
  if (workspaceView === 'members' && !memberKeyDirectory.size && !directoryPromise) window.activateMembers?.();
  else window.refreshMemberUsage?.();
};
poolSelect.addEventListener('change', () => {
  const slug = poolSelect.value;
  if (!Object.hasOwn(poolDefinitions,slug) || modalMutationPending) return refreshPoolLinks();
  if (scopedAdmin && slug !== scopedPoolSlug) {
    location.assign(deckLocale.link(`/ops/pools/${slug}/#${workspaceView}`));
    return;
  }
  window.workspaceNavigate(workspaceView === 'host' || window.isAdminView() ? 'pools' : workspaceView, slug);
});
function workspaceFromHash() {
  const hash = location.hash.slice(1);
  if (hash === 'keeper' && lastPayload && poolSlugById[workspacePool]) { if (document.getElementById('nativeKeeper').hasAttribute('href')) location.replace(document.getElementById('nativeKeeper').href); return; }
  if (hash.startsWith('pool-')) window.workspaceNavigate('pools',hash.slice(5),false);
  else window.workspaceNavigate(hash,null,false);
}
document.addEventListener('click', event => {
  const tile = event.target.closest('[data-workspace-pool]');
  const link = event.target.closest('.shell a[href^="#"]');
  if (tile) {
    event.preventDefault();
    window.workspaceNavigate(tile.dataset.workspaceTarget || 'pools', tile.dataset.workspacePool);
  } else if (link && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
    const hash = link.hash.slice(1);
    if (!Object.hasOwn(workspaceNames,hash) && !Object.hasOwn(legacyViews,hash) && !hash.startsWith('pool-')) return;
    event.preventDefault();
    if (hash === 'members' && link.closest('#guideView') && !scopedAdmin) {
      document.getElementById('peerPoolFilter').value = poolSlugById[workspacePool] || '';
    }
    if (hash.startsWith('pool-')) window.workspaceNavigate('pools',hash.slice(5));
    else window.workspaceNavigate(hash);
  }
});
menuToggle.addEventListener('click', () => setMenu(!rail.classList.contains('is-open')));
rail.addEventListener('click', event => {
  if (event.target === rail || event.target.closest('a[target="_blank"]')) setMenu(false);
});
document.addEventListener('focusin', event => {
  if (rail.classList.contains('is-open') && !rail.contains(event.target)) setMenu(false);
});
rail.addEventListener('keydown', event => {
  if (event.key === 'Escape' && rail.classList.contains('is-open')) {
    setMenu(false);
    menuToggle.focus();
  }
});
matchMedia('(max-width: 860px)').addEventListener('change', () => setMenu(false));
window.addEventListener('hashchange',workspaceFromHash);
workspaceFromHash();
if (lastPayload) window.workspaceRender();
