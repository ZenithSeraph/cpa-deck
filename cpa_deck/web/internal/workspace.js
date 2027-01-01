/* Navigation follows the pool list returned by the verified Access session. */
const workspaceNames = {pools:deckT("号池概览"),usage:deckT("用量统计"),upstream:deckT("上游管理"),display:deckT("公开页设置"),members:deckT("成员与密钥"),guide:deckT("使用指南"),host:deckT("服务器状态"),registry:deckT("号池管理"),admins:deckT("管理员权限"),maintenance:deckT("更新与维护")};
const legacyViews = {overview:'pools',history:'pools',operations:'pools'};
let workspaceView = 'pools';
let workspacePool = scopedPoolId || readPreference('opsPool', '');
const poolSelect = document.getElementById('workspacePool');
const poolPicker = poolSelect.parentElement;
const quickPool = document.querySelector('.quick-pool');
const mobileRail = matchMedia('(max-width: 860px)');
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
    const style = document.createElement('link');
    style.id = 'adminStyle';
    style.rel = 'stylesheet';
    style.href = deckPages.admin + 'admins.css?v=0.3.0';
    const ready = new Promise((resolve, reject) => {
      style.onload = resolve;
      style.onerror = reject;
    });
    document.head.append(style);
    adminBundle = Promise.all([import(deckPages.admin + 'admins.js?v=0.3.0'), ready])
      .then(([module]) => module)
      .catch(() => { style.remove(); adminBundle = null; });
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
  let name = '';
  if (!managementAccessBlocked && !window.isAdminView() && workspaceView !== 'host') {
    name = poolDefinitions[scopedPoolSlug || poolSlugById[workspacePool]]?.name || '';
  }
  setMarkup(document.getElementById('navPool'), compactPoolName(name));
  // Reparent the original native picker. Selection, access checks and the
  // actual option list stay identical across orientation changes.
  const quick = mobileRail.matches && !scopedAdmin && !deckOptions.demo && !!name && !poolSelect.disabled;
  const parent = quick ? quickPool : poolPicker;
  if (poolSelect.parentElement !== parent) parent.append(poolSelect);
  poolPicker.hidden = quick;
}
function setPoolLink(node, target, visible=true) {
  if (!node) return;
  if (!target) {
    node.removeAttribute('href');
  } else if (node.getAttribute('href') !== target) node.setAttribute('href',target);
  const hidden = !target || !visible;
  if (node.hidden !== hidden) node.hidden = hidden;
}
function refreshPoolLinks() {
  const slug = poolSlugById[workspacePool];
  const currentPool = !managementAccessBlocked && slug && poolDefinitions[slug];
  if (currentPool) {
    if (poolSelect.value !== slug) poolSelect.value = slug;
    if (poolSelect.dataset.lastPool !== slug) {
      poolSelect.dataset.lastPool = slug;
      window.changeMemberPool?.();
    }
  }
  refreshPoolLabel();
  const valid = Boolean(currentPool && httpsAccess);
  const tools = document.getElementById('officialTools');
  const external = document.getElementById('publicConsole');
  const visit = document.getElementById('poolDisplayVisit');
  const settings = document.getElementById('poolDisplayButton');
  if (settings) settings.hidden = !valid || !poolNotices.available(workspacePool);
  const upstream = document.getElementById('upstreamShortcut');
  if (upstream) upstream.hidden = !valid ||
    !upstreamTabs.some(([name]) => mayOpenPoolTool(workspacePool, name));
  if (!valid) {
    setPoolLink(visit,null);
    tools.hidden = external.hidden = true;
    tools.open = false;
    external.removeAttribute('href');
    delete poolSelect.dataset.linkedPool;
    tools.querySelectorAll('a').forEach(link => link.removeAttribute('href'));
    return;
  }
  if (poolSelect.dataset.linkedPool !== slug) {
    tools.open = false;
    poolSelect.dataset.linkedPool = slug;
  }
  const published = deckOptions.demo || !deckOptions.publicPools?.includes(slug) ||
    (typeof poolNotices !== 'undefined' && poolNotices.published(workspacePool));
  const paths = {};
  if (deckOptions.standalone) {
    const links = poolDefinitions[slug].links;
    const targets = {nativeConsole:'CPAMC', nativeKeeper:'Keeper', nativeBilling:'Billing', publicConsole:'Public'};
    for (const [id,name] of Object.entries(targets)) {
      paths[id] = null;
      if (!links[name] || (name === 'Public' ? !published : !isPortalOwner)) continue;
      let url;
      try { url = new URL(links[name],location.origin); } catch { continue; }
      if (url.username || url.password || url.search ||
          (url.protocol !== 'https:' && !(deckOptions.demo && name === 'Public' && url.origin === location.origin))) continue;
      paths[id] = url.href;
    }
  } else {
    const native = isPortalOwner && deckFeature('native');
    const panel = `/pool-native/${slug}/management.html`;
    const origin = document.querySelector('meta[name="deck-public"]')?.content;
    const showPublic = published && origin && (!deckOptions.managed || deckOptions.publicPools?.includes(slug));
    Object.assign(paths,{
      nativeConsole: native && panel,
      nativeKeeper: native && `/ops-pool-api/${slug}/keeper-native/`,
      nativeBilling: native && deckOptions.managed && panel + '#/plugin-pages/cpa-key-billing/0',
      publicConsole: showPublic && origin + '/' + (poolDefinitions[slug].code || slug) + '/',
    });
  }
  for (const [id, path] of Object.entries(paths)) {
    if (id !== 'publicConsole') setPoolLink(document.getElementById(id),path);
  }
  const url = paths.publicConsole && deckLocale.link(paths.publicConsole);
  const inSettings = visit && settings && !settings.hidden;
  setPoolLink(visit,inSettings && url);
  setPoolLink(external,url,!inSettings);
  tools.hidden = !tools.querySelector('a[href]');
  if (tools.hidden) tools.open = false;
}

// Only offer a handoff for this session's current, explicitly configured client URL.
// A configured URL does not prove that DNS, TLS or the gateway is ready.
function clientAddress(pool, stack) {
  if (!pool || !stack || stack.id !== pool.id || deckOptions.demo ||
      stack.unavailable || els.syncStatus.classList.contains('bad')) return '';
  return httpsApiBaseUrl(poolSlugById[pool.id], stack.apiExternalUrl);
}

function demoGuideLinks(slug, report, manual) {
  const path = scopedAdmin ? deckPages.admin + '#pool-' + slug : deckPages.chooser + slug + '/#members';
  const label = scopedAdmin ? deckT("预览总管理员视图") : deckT("预览池管理员视图");
  return `<aside class="guide-handoff guide-preview"><h2>${deckT("对照演示视图")}</h2>
    <p>${deckT("演示使用虚构数据，只能查看。正式站点的视图由登录身份和授权决定。")}</p>
    <a href="${escapeHtml(deckLocale.link(path))}">${label} →</a>
    ${report ? `<a href="${escapeHtml(report)}">${deckT("查看公开页")} →</a>` : ''}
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
  const external = report.getAttribute('href');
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
    step(deckT("核对当前池"), [isPortalOwner
      ? deckT("这里是单池工作区。选择「返回全站管理」，或从门户重新进入 CPA Deck。")
      : deckT("从门户点 CPA Deck。只有一个可用池时自动进入，多个池时选择目标池。找不到时，请总管理员核对登录邮箱、分池和启用状态。")
    ], jump('pools'));
  } else {
    step(deckT("设置管理入口"), [
      deckT("只收藏管理域首页 /。总管理员进入全站管理，池管理员按授权进入号池工作区或选择号池。"),
      deckT("在隐私窗口确认管理域要求登录。为模型 API 单独配置网关和证书，公开页使用第三个域名。")
    ], manual);
  }
  if (!demo) {
    const upstream = [];
    if (mayAddCodex(pool)) upstream.push(loginChoices(pool).length > 1
      ? deckT("在「上游管理」选择「添加上游账号」。按提示粘贴本次回调，或在服务商页面确认设备码。不要分享链接或设备码。")
      : deckT("在「上游管理」添加 Codex 账号，完成后把完整回调地址粘回原窗口。不要转发回调地址。"));
    const providers = mayOpenPoolTool(pool.id, 'providers');
    const accounts = mayOpenPoolTool(pool.id, 'accounts') && canListAccounts(pool.id);
    if (providers || accounts) {
      if (providers && deckAllows('providerAdd')) {
        upstream.push(deckAllows('models')
          ? deckT("在「供应商 Key」新建一组，填入 Key，获取模型并选择下游可用模型。")
          : deckT("在「供应商 Key」新建一组，填入 Key 和下游可用模型。"));
        upstream.push(deckT("想沿用接口和组默认模型？展开该组第一条可用记录，点「同组加 Key」。原 Key 会保留。"));
      }
      if (accounts && deckAllows('accountEdit')) upstream.push(deckT("在「上游管理」的账号页编辑备注。"));
      if (accounts && deckAllows('accountStatus')) upstream.push(deckT("停用账号会停止向它分配新请求。"));
      if (accounts && deckAllows('accountEnable')) upstream.push(deckT("启用账号后，CPA 会按当前策略分配请求。"));
      if (accounts && deckAllows('deleteAccounts')) upstream.push(deckT("删除上游账号会移除本池的登录凭据。"));
      if (providers && accounts && deckAllows('models')) upstream.push(deckT("从「供应商 Key」获取模型，或在「上游账号」查看 CPA 登记的模型。"));
      if (providers && deckAllows('providerModels')) upstream.push(deckT("编辑供应商的可用模型时，请先核对变更会影响的下游请求。"));
      if (deckAllows('test') || deckAllows('testSaved')) upstream.push(deckT("短测会实际调用选定的模型，可能收费。"));
    }
    if (mayOpenPoolTool(pool.id, 'routeView')) upstream.push(deckT("在「请求调度」查看本池 CPA 的分配方式、优先级和会话保持设置。"));
    if (showQuotaGuard(pool)) upstream.push(deckT("在「保护与转发」查看 Codex 额度保护。手动停用的账号不会自动恢复。"));
    if (canSetFast(pool.id)) upstream.push(deckT("在「保护与转发」切换「允许 Fast」。确认前查看计费说明。"));
    if (upstream.length) step(deckT("接入上游账号"), upstream);
    if (!scopedAdmin) {
      const assign = deckFeature('administrators');
      step(deckT("邀请池管理员"), assign ? [
        deckT("在「管理员权限」填入邮箱并分配号池，逐池选择角色和操作权限。点「?」看说明，保存前核对每个号池的变化。"),
        deckT("按 Deck 推荐配置，在 Cloudflare 的共用管理员组添加同一邮箱，再发送团队门户地址。请对方登录 CPA Deck，核对可见号池。"),
        deckT("只改权限，在 Deck 保存即可。移除管理员时先在 Deck 撤权。如果对方不再需要通过共用组登录，再请 Cloudflare 管理员移除邮箱。")
      ] : [deckT("本机未开启管理员分配。需要邀请时，请先在托管配置开启此功能。")], assign ? jump('admins') : '');
    }
    const keyHelp = [];
    if (issue) keyHelp.push(deckT("确认池名后新建 CPA Key，为每位使用者选择或创建成员。请妥善保存密钥并单独发送。"));
    if (typeof canSetTemplate === 'function' && canSetTemplate(pool.id)) keyHelp.push(deckT("「发放模板」只影响本池以后新发的 Key，初始不限预算和并发。"));
    if (issue && deckAllows('revoke')) keyHelp.push(deckT("轮换会替换旧 Key。无法确认原有限制能延续时，Deck 会停止轮换。"));
    if (limitsEnabled && deckAllows('limits')) keyHelp.push(deckT("在 Key 的使用限制里设置预算和重置周期。"));
    if (limitsEnabled && deckAllows('concurrency')) keyHelp.push(deckT("在 Key 的使用限制里调整并发上限。"));
    if (keyHelp.length) step(issue ? deckT("发放个人 Key") : deckT("成员与密钥"), keyHelp, jump('members'));
  }
  const usageHelp = [
    ledger ? deckT("首笔请求后，在内页按成员、Key 或模型核对用量和费用。仅查看模型列表不会产生推理用量。")
      : deckT("本池未连接 Billing 账本，无法在 Deck 查看请求量和费用。"),
    external ? deckT("分享前请在隐私窗口打开本池公开页，核对用量、简称和限额等公开内容。")
      : deckT("当前池没有可用的公开页入口。请检查本池显示设置及站点许可。")
  ];
  if (!demo && deckOptions.weeklyPools?.includes(poolSlugById[pool.id])) usageHelp.push(
    deckT("在侧栏打开「公开页设置」，分别选择是否公开号池状态、预计周额度、套餐类型和账号数。"));
  if (deckOptions.tibosay === true && !demo) usageHelp.push(
    deckT("在「公开页设置」切换「Codex 额外重置预告」，本池管理端和已开放的公开页会同步更新。预告时间仅供参考。"));
  step(deckT("核对用量与公开范围"), usageHelp, ledger ? jump('usage') : '');
  if (!scopedAdmin && !demo && canMaintain) {
    step(deckT("安排维护"), [deckOptions.deckUpdates
      ? deckT("先核对站点时区和执行时间。每日检查不会安装，自动安装会短暂重启 Deck。")
      : deckT("在「更新与维护」查看当前版本。要从网页更新 Deck，请先在主机上配置更新器。")
    ], jump('maintenance'));
  }

  if (!demo && deckOptions.accountSecurity === true) {
    step(deckT("登录安全"), [
      deckT("从菜单打开「登录安全」，在团队门户右上角选择 Account → Account。MFA Devices 管理验证器，Passkeys 管理通行密钥。"),
      deckT("按 Deck 推荐配置，已有通行密钥可直接登录。用邮箱登录时，先在团队门户登记验证器，再用邮箱验证码和验证器动态码进入 Deck。"),
      deckT("选择门户中的 CPA Deck 返回管理页。请只收藏管理域首页 /。若登录安全页提示无权访问，从首页重新登录。")
    ], scopedAdmin ? manual : '');
  }

  const address = clientAddress(pool, stack);
  const instructions = address && [
    deckT("兼容 OpenAI 的客户端"), `Base URL  ${address}`,
    deckT("模型请使用本池可用的模型 ID。API Key 会单独发送，无需登录 Deck。")
  ].join('\n');
  const handoff = instructions ? `<p>${deckT("在兼容 OpenAI 的客户端填写以下地址和本池模型 ID。API Key 单独发送。")}</p>
    <div class="guide-address"><span>Base URL</span><code dir="ltr">${escapeHtml(address)}</code></div>
    <div class="guide-copy"><button class="btn btn-sm" type="button" data-copy="${escapeHtml(instructions)}">${controlContent('copy', deckT("复制接入说明"))}</button>
    <small>${deckT("不含 Key")}</small></div>` :
    `<p>${deckT("当前没有可供交付的地址。确认本池的外部 HTTPS 地址后再发给使用者。")}</p>
    ${solo && !scopedAdmin ? `<p>${deckT("已有 CPA 沿用原地址。若要在这里显示，请在池配置中填写 api_url。")}</p>` : ''}`;
  const role = isPortalOwner && !(demo && scopedAdmin) ? deckT("总管理员") : deckT("池管理员");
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
  if (workspaceView === 'upstream' && activeUpstream) return 'upstream';
  return workspaceView === 'members' && lastPayload && els.syncStatus.hidden ? 'members' : 'status';
}
function updateRefreshButton() {
  const source = refreshSource();
  const busy = refreshing.has(source) || (source === 'upstream' &&
    (!!upstreamView.querySelector('.pool-tool[aria-busy]') || modalMutationPending));
  els.refreshBtn.disabled = busy || (source === 'upstream' && upstreamView.hasAttribute('data-editing'));
  els.refreshBtn.setAttribute('aria-busy', String(busy));
}
els.refreshBtn.addEventListener('click', () => {
  const source = refreshSource();
  if (source === 'upstream') return refreshUpstream();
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
  if (workspaceView === 'upstream' && httpsAccess && !managementAccessBlocked &&
      workspacePool && !upstreamTabs.some(([tool]) => mayOpenPoolTool(workspacePool,tool))) {
    workspaceView = 'pools';
    history.replaceState(null,'','#pools');
  }
  const business = workspaceView === 'pools' || workspaceView === 'usage';
  const host = workspaceView === 'host' && !scopedAdmin;
  for (const node of document.querySelectorAll('[data-workspace-section]')) {
    node.hidden = node === poolsView ? !business : node.dataset.workspaceSection !== workspaceView;
  }
  const showCount = workspaceView === 'members' && lastPayload && !els.syncStatus.classList.contains('bad');
  els.syncStatus.hidden = window.isAdminView() || Boolean(showCount) ||
    (['guide','upstream'].includes(workspaceView) && !els.syncStatus.classList.contains('bad') && lastPayload !== null);
  document.getElementById('peerStatus').hidden = !showCount;
  const label = deckT("刷新{0}", workspaceNames[workspaceView]);
  els.refreshBtn.title = label;
  els.refreshBtn.setAttribute('aria-label',label);
  updateRefreshButton();
  const historyTarget = host ? hostView : operationsView;
  if (els.operationsPanel.parentElement !== historyTarget) historyTarget.append(els.operationsPanel);
  operationsView.hidden = workspaceView !== 'pools';
  els.operationsPanel.hidden = !host && operationsView.hidden;
  for (const link of document.querySelectorAll('[data-workspace-view]')) {
    if (link.dataset.workspaceView === workspaceView) link.setAttribute('aria-current','page');
    else link.removeAttribute('aria-current');
  }
  const tabTitle = `CPA Deck · ${workspaceNames[workspaceView]} · ${scopedAdmin ? scopedPoolName : deckT("全站管理")}`;
  if (document.title !== tabTitle) document.title = tabTitle;
  const title = document.getElementById('overviewTitle');
  if (title.textContent !== workspaceNames[workspaceView]) title.textContent = workspaceNames[workspaceView];
  const restore = renderCurrentSnapshot();
  if (business) {
    for (const node of els.stackList.querySelectorAll('.stack-row')) node.hidden = node.id !== `pool-${workspacePool}`;
    for (const node of els.stackList.querySelectorAll('[data-pool-content]')) node.hidden = node.dataset.poolContent !== workspaceView;
    if (workspaceView === 'usage') showUsagePanel(workspacePool);
    else {
      for (const node of operationsView.querySelectorAll('[data-operations-pool]')) node.hidden = node.dataset.operationsPool !== workspacePool;
    }
  }
  // Inactive disclosures keep their filters, never their rendered account rows.
  for (const details of els.stackList.querySelectorAll('[data-quota-pool][open]')) updateQuotaAccounts(details);
  // A refresh can replace only the rows, or the whole card. Resolve the
  // original account by its pool and reference after both are in place.
  if (restore && document.activeElement === document.body) restore()?.focus({preventScroll:true});
  refreshPoolLinks();
  syncUpstreamView();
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
  if (view === 'display' && httpsAccess && !poolNotices.available(workspacePool)) view = 'pools';
  if (view === 'upstream' && httpsAccess && !upstreamTabs.some(([tool]) => mayOpenPoolTool(workspacePool,tool))) view = 'pools';
  if (previousView === 'usage' && (view !== 'usage' || previousPool !== workspacePool)) {
    if (els.modalBody.querySelector('[data-stream-timing]')) closeModal();
    releaseUsagePanel(previousPool);
  }
  if (codexFlow && (view !== 'upstream' || codexFlow.pool !== workspacePool)) closeModal();
  if ((view !== previousView || previousPool !== workspacePool) &&
      ((previousView === 'upstream' && els.modalBackdrop.classList.contains('open')) ||
       els.modalBody.querySelector('.pool-tool, #quotaGuardForm, .reset-confirm, .reset-notice'))) closeModal();
  pendingSection = section;
  const leavingAdmin = window.isAdminView() && !window.isAdminView(view);
  if (window.isAdminView() && workspaceView !== view) {
    window.clearAdminView?.();
  }
  workspaceView = view;
  if (typeof poolNotices !== 'undefined' &&
      (previousPool !== workspacePool || ['pools','usage','display'].includes(previousView) !== ['pools','usage','display'].includes(view))) {
    poolNotices.navigate();
  }
  if (leavingAdmin && (!lastPayload || Date.now() - lastPayload.generatedAt * 1000 > 15000)) void load();
  workspaceApplyView();
  if (window.isAdminView() && httpsAccess) {
    void loadAdmins();
  } else if (operationsPayload && (view === 'pools' || view === 'host')) {
    renderOperationHistory(operationsPayload);
  }
  if (updateHash) history.replaceState(null, '', '#' + view);
  if (view === 'members' && lastPayload) window.activateMembers?.(previousView !== view);
  const fromMenu = rail.classList.contains('is-open') && rail.contains(document.activeElement);
  const fromLink = document.activeElement?.matches('[data-workspace-view]');
  setMenu(false);
  if (fromMenu || fromLink) document.getElementById('overviewTitle').focus({preventScroll:true});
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
function openKeeperBookmark() {
  if (location.hash !== '#keeper' || !lastPayload || managementAccessBlocked) return false;
  const link = document.getElementById('nativeKeeper');
  const slug = poolSlugById[workspacePool];
  if (scopedAdmin && isPortalOwner && slug && slug === scopedPoolSlug &&
      poolSelect.dataset.linkedPool === slug && !link.hidden && link.hasAttribute('href')) {
    location.replace(link.href);
    return true;
  }
  // Do not let an old fragment open a different pool after a later selection.
  history.replaceState(null, '', '#pools');
  return false;
}
let renderedDirectory = -1;
window.workspaceRender = function () {
  if (renderedDirectory !== poolDirectoryRevision) {
    const entries = Object.entries(poolDefinitions);
    renderedDirectory = poolDirectoryRevision;
    delete poolSelect.dataset.linkedPool;
    poolSelect.replaceChildren(...entries.map(([slug,p]) => new Option(p.name,slug)));
    poolSelect.disabled = entries.length < 2;
  }
  workspaceApplyView();
  if (openKeeperBookmark()) return;
  if (workspaceView === 'members' && !memberKeyDirectory.size && !directoryPromise) window.activateMembers?.();
  else window.refreshMemberUsage?.();
};
window.workspaceRender.pages = 'upstream';
poolSelect.addEventListener('change', () => {
  const slug = poolSelect.value;
  if (!Object.hasOwn(poolDefinitions,slug) || modalMutationPending) return refreshPoolLinks();
  if (scopedAdmin && slug !== scopedPoolSlug) {
    const page = poolPage(slug);
    if (!page) return refreshPoolLinks();
    location.assign(deckLocale.link(page + '#' + workspaceView));
    return;
  }
  window.workspaceNavigate(workspaceView === 'host' || window.isAdminView() ? 'pools' : workspaceView, slug);
});
function workspaceFromHash() {
  if (openKeeperBookmark()) return;
  const hash = location.hash.slice(1);
  if (hash.startsWith('pool-')) window.workspaceNavigate('pools',hash.slice(5),false);
  else window.workspaceNavigate(hash,null,false);
}
document.addEventListener('click', event => {
  const link = event.target.closest('.shell a[href^="#"]');
  if (link && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
    const hash = link.hash.slice(1);
    if (!Object.hasOwn(workspaceNames,hash) && !Object.hasOwn(legacyViews,hash) && !hash.startsWith('pool-')) return;
    event.preventDefault();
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
mobileRail.addEventListener('change', () => {
  setMenu(false);
  if (!managementAccessBlocked) refreshPoolLabel();
});
window.addEventListener('hashchange',workspaceFromHash);
if (typeof deckPages !== 'undefined' && typeof renderCurrentSnapshot === 'function' && quickPool) {
  workspaceFromHash();
  if (lastPayload) window.workspaceRender();
}
