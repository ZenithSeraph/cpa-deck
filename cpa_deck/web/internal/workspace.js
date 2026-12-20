/* Navigation follows the pool list returned by the verified Access session. */
const workspaceNames = {pools:deckT("号池概览"),usage:deckT("用量统计"),members:deckT("成员与密钥"),host:deckT("服务器状态"),registry:deckT("号池管理"),admins:deckT("管理员权限"),maintenance:deckT("更新与维护")};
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
      const status = document.getElementById(workspaceView === 'registry' ? 'registry-status' : workspaceView === 'maintenance' ? 'maintenance-status' : 'page-message');
      status.dataset.error = 'true';
      status.textContent = deckT("管理页面加载失败，请重试。");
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
function refreshPoolLinks() {
  const slug = poolSlugById[workspacePool];
  const currentPool = !managementAccessBlocked && slug && poolDefinitions[slug];
  const name = currentPool ? currentPool.name : '';
  const currentLabel = document.getElementById('navPool');
  if (currentLabel.textContent !== name) currentLabel.textContent = name;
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
const refreshing = new Set();
function setRefreshBusy(source, busy) {
  if (busy) refreshing.add(source);
  else refreshing.delete(source);
  updateRefreshButton();
}
function refreshSource() {
  if (window.isAdminView()) return 'admins';
  return workspaceView === 'members' && lastPayload ? 'members' : 'status';
}
function updateRefreshButton() {
  const busy = refreshing.has(refreshSource());
  els.refreshBtn.disabled = busy;
  els.refreshBtn.setAttribute('aria-busy', String(busy));
}
els.refreshBtn.addEventListener('click', () => {
  const source = refreshSource();
  if (source === 'members') return void loadKeyDirectory(true);
  if (source === 'admins') return void loadAdmins();
  void load(true);
});
async function loadAdmins() {
  const view = workspaceView;
  setRefreshBusy('admins', true);
  try {
    const module = await prepareAdmins();
    if (workspaceView === view && !managementAccessBlocked) await module?.activate();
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
  els.syncStatus.hidden = window.isAdminView() || workspaceView === 'members';
  document.getElementById('peerStatus').hidden = workspaceView !== 'members';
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
  for (const node of document.querySelectorAll('[data-operations-pool]')) node.hidden = node.dataset.operationsPool !== workspacePool;
  for (const node of document.querySelectorAll('[data-workspace-pool]')) node.setAttribute('aria-pressed', String(node.dataset.workspacePool === workspacePool));
  refreshPoolLinks();
  if (pendingSection && workspaceView === 'pools' && lastPayload) {
    const target = pendingSection === 'history' ? els.operationsPanel : operationsView;
    pendingSection = null;
    target.scrollIntoView({block:'start'});
  }
}
function setMenu(open) {
  rail.classList.toggle('is-open', open);
  menuToggle.setAttribute('aria-expanded', String(open));
  if (open) rail.querySelector('[aria-current="page"]')?.focus({preventScroll:true});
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
  if (codexFlow && (view !== 'pools' || codexFlow.pool !== workspacePool)) closeModal();
  if (document.querySelector('#modalBody [data-settings-for]') && (view !== previousView || previousPool !== workspacePool)) closeModal();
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
