/*
 * Icons: Lucide v1.8.0, ISC License.
 * Copyright (c) 2026 Lucide Icons and Contributors
 *
 * Permission to use, copy, modify, and/or distribute this software for any
 * purpose with or without fee is hereby granted, provided that the above
 * copyright notice and this permission notice appear in all copies.
 *
 * THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
 * WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
 * MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
 * ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
 * WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
 * ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
 * OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.
 *
 * Feather-derived icons: MIT License, Copyright (c) 2013-present Cole Bemis.
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */
const UI_REVISION = '3.0.0-portal';
function requireCurrentUi(data) {
  const serverRevision = data?.uiRevision;
  if (typeof serverRevision !== 'string') return;
  const current = new URL(window.location.href);
  if (serverRevision === UI_REVISION) {
    if (current.searchParams.has('_ops_ui')) {
      current.searchParams.delete('_ops_ui');
      window.history.replaceState(null, '', current.href);
    }
    return;
  }
  if (current.searchParams.get('_ops_ui') === serverRevision) {
    throw new Error(deckT("页面版本 {0} 与服务器 {1} 不一致，请强制刷新。", UI_REVISION, serverRevision));
  }
  current.searchParams.set('_ops_ui', serverRevision);
  window.location.replace(current.href);
  throw new Error(deckT("CPA Deck 页面已更新，正在重新载入。"));
}

const controlIcons = {
  pencil: [['path', { d: 'M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z' }], ['path', { d: 'm15 5 4 4' }]],
  'arrow-up-right': [['path', { d: 'M7 7h10v10' }], ['path', { d: 'M7 17 17 7' }]],
  'refresh-cw': [['path', { d: 'M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8' }], ['path', { d: 'M21 3v5h-5' }], ['path', { d: 'M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16' }], ['path', { d: 'M8 16H3v5' }]],
  'key-round': [['path', { d: 'M2.586 17.414A2 2 0 0 0 2 18.828V21a1 1 0 0 0 1 1h3a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h1a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h.172a2 2 0 0 0 1.414-.586l.814-.814a6.5 6.5 0 1 0-4-4z' }], ['circle', { cx: '16.5', cy: '7.5', r: '.5', fill: 'currentColor' }]],
  'sliders-horizontal': [['path', { d: 'M3 6h5m4 0h9M3 12h10m4 0h4M3 18h4m4 0h10' }], ['circle', { cx: '10', cy: '6', r: '2' }], ['circle', { cx: '15', cy: '12', r: '2' }], ['circle', { cx: '9', cy: '18', r: '2' }]],
  'trash-2': [['path', { d: 'M10 11v6' }], ['path', { d: 'M14 11v6' }], ['path', { d: 'M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6' }], ['path', { d: 'M3 6h18' }], ['path', { d: 'M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2' }]],
  save: [['path', { d: 'M15.2 3a2 2 0 0 1 1.4.6l3.8 3.8a2 2 0 0 1 .6 1.4V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z' }], ['path', { d: 'M17 21v-7a1 1 0 0 0-1-1H8a1 1 0 0 0-1 1v7' }], ['path', { d: 'M7 3v4a1 1 0 0 0 1 1h7' }]],
  copy: [['rect', { width: '14', height: '14', x: '8', y: '8', rx: '2', ry: '2' }], ['path', { d: 'M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2' }]],
  check: [['path', { d: 'M20 6 9 17l-5-5' }]],
  'arrow-left': [['path', { d: 'm12 19-7-7 7-7' }], ['path', { d: 'M19 12H5' }]],
  activity: [['path', { d: 'M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2' }]],
  'chevron-down': [['path', { d: 'm6 9 6 6 6-6' }]],
  'chevron-right': [['path', { d: 'm9 18 6-6-6-6' }]],
  'arrow-down': [['path', { d: 'M12 5v14' }], ['path', { d: 'm19 12-7 7-7-7' }]],
  plus: [['path', { d: 'M5 12h14' }], ['path', { d: 'M12 5v14' }]],
  'list-checks': [['path', { d: 'M13 5h8' }], ['path', { d: 'M13 12h8' }], ['path', { d: 'M13 19h8' }], ['path', { d: 'm3 17 2 2 4-4' }], ['path', { d: 'm3 7 2 2 4-4' }]],
  'lock-keyhole': [['circle', { cx: '12', cy: '16', r: '1' }], ['rect', { x: '3', y: '10', width: '18', height: '12', rx: '2' }], ['path', { d: 'M7 10V7a5 5 0 0 1 10 0v3' }]],
};

function controlIcon(name) {
  const nodes = controlIcons[name];
  if (!nodes) return '';
  return `<svg class="control-icon" data-icon="${name}" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${nodes.map(([tag, attrs]) => `<${tag} ${Object.entries(attrs).map(([key, value]) => `${key}="${value}"`).join(' ')}/>`).join('')}</svg>`;
}

function controlContent(name, label, trailing = false) {
  const text = `<span class="control-label">${escapeHtml(label)}</span>`;
  return trailing ? text + controlIcon(name) : controlIcon(name) + text;
}

const lastMarkup = new WeakMap();
function setMarkup(node, markup) {
  if (lastMarkup.get(node) === markup) return;
  node.innerHTML = markup;
  lastMarkup.set(node, markup);
}

function updateControl(button, name, label, busy = false) {
  if (button.getAttribute('aria-busy') === String(busy) && button.textContent.trim() === label &&
      button.querySelector('svg')?.dataset.icon === name) return;
  button.innerHTML = controlContent(name, label);
  button.setAttribute('aria-busy', String(busy));
}

const poolDefinitions = Object.create(null);
let poolDirectoryRevision = 0;
const poolSlugById = Object.create(null);
const poolNameTails = new Map();
let canManagePools = false;
let canMaintain = false;
let deckOptions = {};
let isPortalOwner = false;
let operationGrants = null;
let accessRevision = null;
const providerActions = ['providerAdd','providerReplace','providerReveal','providerDelete','providerModels'];
function deckAllows(name) {
  if (managementAccessBlocked || deckOptions.demo) return false;
  if (isPortalOwner) return true;
  if (!Array.isArray(operationGrants)) return false;
  return operationGrants.includes(name) ||
    (providerActions.includes(name) && operationGrants.includes('providers')) ||
    (['accountEdit','accountStatus'].includes(name) && operationGrants.includes('accounts'));
}
// Missing capabilities identify an older portal. Managed features are explicitly granted.
const deckFeature = name => !deckOptions.managed || deckOptions.features?.[name] === true;
const deckHost = () => !deckOptions.standalone && deckFeature('host');
const aliasLabel = pool => (deckOptions.standalone ? deckPool(pool)?.publicAliases : deckOptions.publicAliases)
  ? deckT("简称（公开）") : deckT("简称（仅管理端）");
const deckPool = id => poolDefinitions[poolSlugById[String(id)]];
function scopedGrants(data) {
  if (data.role === 'pool-admin' && data.poolPermissions !== undefined && scopedAdmin)
    return data.poolPermissions?.[scopedPoolSlug] ?? null;
  return data.permissions ?? null;
}
function deckAccess(data) {
  if (data.displayTimeZone) applyDeckZone(data.displayTimeZone);
  deckOptions = data.capabilities || {};
  if (!deckOptions.tibosay && !deckOptions.weeklyPools?.length && !deckOptions.publicPools?.length) poolNotices.clear();
  isPortalOwner = data.role === 'full-admin';
  operationGrants = scopedGrants(data);
  accessRevision = data.accessRevision || null;
  document.getElementById('workspaceScope').textContent = isPortalOwner ? deckT("总管理员") : deckT("池管理员");
  document.querySelector('.nav-section').hidden = scopedAdmin || !isPortalOwner;
  canMaintain = !scopedAdmin && data.role === 'full-admin' && data.accessMode === 'https'
    && (!!deckOptions.version || deckOptions.deckUpdates === true || (deckOptions.managed === true && deckOptions.features?.maintenance === true));
  document.getElementById('maintenance-link').hidden = !canMaintain;
  document.querySelector('[data-workspace-view="host"]').hidden = scopedAdmin || !deckHost();
  if (!deckHost() && workspaceView === 'host') window.workspaceNavigate('pools');
  if (!deckOptions.standalone) return;
  if (deckOptions.demo) document.getElementById('workspaceScope').textContent =
    scopedAdmin ? deckT("池管演示 · 只读") : deckT("离线演示 · 只读");
  document.querySelector('.brand span').textContent = deckOptions.demo ? deckT("离线演示 · 只读") : deckT("管理控制台");
  if (deckOptions.demo) {
    document.querySelector('.portal-logout').hidden = true;
    document.querySelector('.brand').classList.add('demo-brand');
  }
}
const scopedMatch = /^\/(?:ops\/)?pools\/([a-z][a-z0-9-]{0,47})\/(?:index\.html)?$/.exec(location.pathname);
const workspaceMatch = /^\/ops-pool-api\/([a-z][a-z0-9]{1,19})\/workspace\/$/.exec(location.pathname);
const scopedPoolSlug = (scopedMatch || workspaceMatch)?.[1] || '';
function poolPage(slug, capabilities = deckOptions, full = isPortalOwner) {
  return deckPages.pool(slug, capabilities, full);
}
const scopedAdmin = Boolean(scopedPoolSlug);
let scopedPoolId = '';
let scopedPoolName = scopedPoolSlug.toUpperCase();
let httpsAccess = false;
const apiBase = scopedAdmin ? `/ops-pool-api/${scopedPoolSlug}` : '/ops-api';
const els = {
  refreshBtn: document.getElementById('refreshBtn'),
  syncStatus: document.getElementById('syncStatus'),
  topHost: document.getElementById('topHost'),
  topIp: document.getElementById('topIp'),
  topRoute: document.getElementById('topRoute'),
  topUptime: document.getElementById('topUptime'),
  updatedAt: document.getElementById('updatedAt'),
  stackList: document.getElementById('stackList'),
  alertList: document.getElementById('alertList'),
  cpuText: document.getElementById('cpuText'),
  cpuBar: document.getElementById('cpuBar'),
  cpuMsg: document.getElementById('cpuMsg'),
  memText: document.getElementById('memText'),
  memBar: document.getElementById('memBar'),
  memMsg: document.getElementById('memMsg'),
  diskText: document.getElementById('diskText'),
  diskBar: document.getElementById('diskBar'),
  diskMsg: document.getElementById('diskMsg'),
  inodeText: document.getElementById('inodeText'),
  inodeBar: document.getElementById('inodeBar'),
  inodeMsg: document.getElementById('inodeMsg'),
  swapText: document.getElementById('swapText'),
  swapBar: document.getElementById('swapBar'),
  swapMsg: document.getElementById('swapMsg'),
  loadText: document.getElementById('loadText'),
  loadBar: document.getElementById('loadBar'),
  loadMsg: document.getElementById('loadMsg'),
  serviceText: document.getElementById('serviceText'),
  serviceBar: document.getElementById('serviceBar'),
  serviceMsg: document.getElementById('serviceMsg'),
  riskText: document.getElementById('riskText'),
  riskBar: document.getElementById('riskBar'),
  riskMsg: document.getElementById('riskMsg'),
  hostDetails: document.getElementById('hostDetails'),
  hostDetailStatus: document.getElementById('hostDetailStatus'),
  modalBackdrop: document.getElementById('modalBackdrop'),
  modalClose: document.getElementById('modalClose'),
  modalTitle: document.getElementById('modalTitle'),
  modalSubtitle: document.getElementById('modalSubtitle'),
  modalBody: document.getElementById('modalBody'),
  operationJobs: document.getElementById('operationJobs'),
  diagnosticHistory: document.getElementById('diagnosticHistory'),
  diagnosticHistoryCount: document.getElementById('diagnosticHistoryCount'),
  operationHistoryJobs: document.getElementById('operationHistoryJobs'),
  operationEvents: document.getElementById('operationEvents'),
  operationEventCount: document.getElementById('operationEventCount'),
  operationsStatus: document.getElementById('operationsStatus'),
  pendingKeyList: document.getElementById('pendingKeyList'),
  operationsPanel: document.getElementById('operationsPanel'),
};

let lastPayload = null;
let statusRevision = 0;
let actionMap = new Map();
let currentKeyPool = null;
let loadPromise = null;
let queuedStatus = null;
let keyRequestId = 0;
let modalReturnFocus = null;
let modalPoolSlug = '';
let modalStatusRevision = 0;
let modalMutationPending = false;
let currentBudgetKey = null;
const keyLimitsByPool = new Map();
const keyLimitsRequests = new Map();
const pendingBudgetStorage = scopedAdmin ? `cliproxy-${scopedPoolSlug}-pending-budgets-v1` : 'cliproxy-pending-budgets-v1';
let budgetOperations = [];
const pendingActions = new Set();
const pendingQuotaRefresh = new Set();
const usagePeriods = new Map();
const usageModels = new Map();
const usagePositions = new Map();
const pendingUsageRows = new WeakMap();

// Match display preferences against the next verified snapshot. No identifiers, form
// values or model names travel in the URL or browser storage. This is not an auth check.
function filterHint(value) {
  let hint = 0;
  for (let i = 0; i < value.length; i++) hint = Math.imul(31, hint) + value.charCodeAt(i) | 0;
  return hint;
}
let languageFilters = history.state?.deckFilters;
if (languageFilters) history.replaceState(null, '', location.href);
deckLocale.beforeReload(() => {
  if (managementAccessBlocked || location.hash !== '#usage' || !lastPayload) return null;
  const scope = [...document.querySelectorAll('[data-usage-scope]')].find(item => item.getClientRects().length);
  const id = scope?.dataset.usageScope;
  if (!id) return null;
  const selected = usageModels.get(id)?.value;
  return {deckFilters: {pool: filterHint(id), longPeriod: usagePeriods.get(id) === 'usage72h',
    model: selected ? filterHint(selected) : null}};
});
function restoreLanguageFilters(stacks) {
  if (!languageFilters) return;
  const { pool, longPeriod, model } = languageFilters;
  languageFilters = null;
  const stack = stacks.find(item => filterHint(String(item.id)) === pool);
  if (!stack || location.hash !== '#usage') return;
  if (longPeriod) usagePeriods.set(String(stack.id), 'usage72h');
  if (Number.isInteger(model) && stack.keyUsage?.modelsAvailable !== false) {
    const matches = modelUsageEntries(stack).filter(item => filterHint(JSON.stringify(item.model)) === model);
    if (matches.length === 1) {
      const item = matches[0];
      usageModels.set(String(stack.id), {value:JSON.stringify(item.model), label:usageModelLabel(item)});
    }
  }
}
let deferredUsageScopeId = null;
let operationsPayload = null;
let operationsRead = 0;
let operationsApplied = 0;
let operationsTimer = null;
let operationsPromise = null;
let successfulKeyRequest = null;
const pendingDiagnostics = new Set();
const diagnosticRequestIds = new Map();
let managementAccessEpoch = 0;
let managementAccessBlocked = false;
let accessCheck = null;
const managementRequests = new Set();
let sessionActor = null;
let renewalPending = false;
let renewalNotice;
const pendingKeyStorage = scopedAdmin ? `cliproxy-${scopedPoolSlug}-pending-key-operations-v1` : 'cliproxy-pending-key-operations-v1';
let keyOperations = [];
let legacyPending = [];
function readPending(key) {
  try {
    const items = JSON.parse(sessionStorage.getItem(key) || '[]');
    return Array.isArray(items) ? items : [];
  } catch { return []; }
}

function restorePendingManagementOperations() {
  if (!sessionActor) return;
  const allowed = item => item && typeof item.requestId === 'string' && poolSlugById[item.payload?.pool]
    && (!scopedAdmin || String(item.payload.pool) === scopedPoolId);
  const oldReceipt = item => ({
    kind:item.kind, requestId:item.requestId, startedAt:item.startedAt, action:receiptAction(item),
    payload:{pool:String(item.payload.pool),keyId:item.kind === 'create' ? undefined : String(item.payload.keyId)},
    receiptOnly:true,
  });
  const keys = name => readPending(name).filter(item => allowed(item) && ['create','delete'].includes(item.kind))
    .map(oldReceipt);
  const budgets = name => readPending(name).filter(item => allowed(item) && item.payload.keyId
    && typeof item.payload.expectedVersion === 'string' && (validConcurrency(item.payload.policy?.concurrency)
      || typeof item.payload.policy?.enabled === 'boolean'))
    .map(item => oldReceipt({...item, kind:'limits'}));
  const restore = (storage, legacy, actions) => {
    const name = `${storage}:${sessionActor}`;
    const items = legacy(name);
    // A receipt cannot be replayed. Accept earlier, actor-scoped
    // drafts as well so an update does not strand an interrupted operation.
    for (const row of readPending(name)) {
      if (!actions.includes(row?.action) || row.payload || typeof row.pool !== 'string' ||
          !/^(?:[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$/.test(row.requestId) ||
          (row.action !== 'create' && !/^[a-f0-9]{18}$/.test(row.keyId))) continue;
      const kind = {create:'create',revoke:'delete',rotate:'rotate'}[row.action] || 'limits';
      const item = {kind,receiptOnly:true,requestId:row.requestId,startedAt:row.startedAt,action:row.action,
        payload:{pool:row.pool,keyId:row.keyId}};
      if (allowed(item)) items.push(item);
    }
    return items;
  };
  keyOperations = restore(pendingKeyStorage, keys, ['create','rotate','revoke']);
  budgetOperations = restore(pendingBudgetStorage, budgets, ['budget','concurrency']);
  // Older tabs did not record the actor. Do not expose their payloads or offer one-click replay.
  legacyPending = [...keys(pendingKeyStorage), ...budgets(pendingBudgetStorage)];
}

function savePending(key, items) {
  if (sessionActor) try {
    // Both modes read the existing receipt. Never store a form, name or limit.
    const stored = items.map(item => ({
      requestId:item.requestId, startedAt:item.startedAt, action:receiptAction(item),
      pool:item.payload.pool, keyId:item.kind === 'create' ? undefined : item.payload.keyId,
    }));
    sessionStorage.setItem(`${key}:${sessionActor}`, JSON.stringify(stored));
  } catch { /* Retain in-memory request IDs if browser storage is unavailable. */ }
  renderPendingKeyOperations();
}

function newPendingOperation(kind, payload) {
  return {kind,payload,requestId:newRequestId(),startedAt:Math.floor(Date.now()/1000)};
}

const scopedAlertPanel = els.alertList.closest('.panel');
if (scopedAdmin) {
  document.body.classList.add('scoped-admin');
  document.querySelector('.brand span').textContent = scopedPoolName;
  document.querySelector('.overview-heading .eyebrow').textContent = deckT("{0} 管理", scopedPoolName);
  document.getElementById('overviewTitle').textContent = scopedPoolName;
  document.querySelector('.side-column').hidden = true;
  document.querySelector('.primary-column').prepend(scopedAlertPanel);
  scopedAlertPanel.hidden = true;
  scopedAlertPanel.querySelector('h2').textContent = deckT("数据同步提醒");
  els.operationsPanel.hidden = true;
  const poolPanel = els.stackList.closest('.panel');
  poolPanel.querySelector('h2').textContent = deckT("本池服务与用量");
  poolPanel.querySelector('.panel-header p').textContent = deckT("CPA、Keeper、账号额度与 Key 使用限制");
}

function scopedOperations(data) {
  if (!scopedAdmin || !data) return data;
  return { ...data, jobs: (data.jobs || []).filter(item => String(item.pool) === scopedPoolId),
    events: (data.events || []).filter(item => String(item.pool) === scopedPoolId),
    keyOperations: (data.keyOperations || []).filter(item => String(item.pool) === scopedPoolId) };
}

function newRequestId() {
  if (globalThis.crypto?.randomUUID) return crypto.randomUUID();
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
}

function managementAccessError() {
  return Object.assign(new Error(deckT("管理权限已更新，请重新确认。")), {name: 'ManagementAccessChanged'});
}

function managementRequestUrl(value) {
  try {
    const url = new URL(value, window.location.href);
    return url.origin === window.location.origin &&
      /^\/(?:ops-api|ops-pool-api\/[a-z][a-z0-9-]{0,47})\//.test(url.pathname);
  } catch { return false; }
}

function freshAccessScope(data) {
  if (data?.ok !== true || !['full-admin', 'pool-admin'].includes(data.role) || !Array.isArray(data.pools)) return null;
  if (data.permissions !== undefined && (!Array.isArray(data.permissions) ||
      data.permissions.some(item => typeof item !== 'string'))) return null;
  const publicHttps = data.accessMode === 'https';
  if (httpsAccess && !publicHttps) return null;
  const entries = Object.create(null);
  const ids = new Set();
  for (const pool of data.pools) {
    // A demo URL previews one delegated pool. Live admins keep every grant.
    if (data.capabilities?.demo === true && scopedAdmin && pool?.slug !== scopedPoolSlug) continue;
    if (typeof pool?.slug !== 'string' || !/^[a-z][a-z0-9-]{0,47}$/.test(pool.slug) ||
        typeof pool.id !== 'string' || !/^\d{1,5}$/.test(pool.id) ||
        typeof pool.name !== 'string' || !pool.name.trim() || pool.name.length > 120 ||
        pool.role !== 'admin' || entries[pool.slug] || ids.has(pool.id)) return null;
    ids.add(pool.id);
    entries[pool.slug] = {id:pool.id, name:pool.name};
    if (data.capabilities?.managed && pool.code !== undefined) {
      if (typeof pool.code !== 'string' || !/^[a-z][a-z0-9]{1,19}$/.test(pool.code)) return null;
      entries[pool.slug].code = pool.code;
    }
    if (data.capabilities?.standalone) Object.assign(entries[pool.slug], {
      links:pool.links || {}, upstream:pool.upstream === true, publicAliases:pool.publicAliases === true,
      keeperRefresh:pool.keeperRefresh === true, quotaGuard:pool.quotaGuard === true,
      codexLogin:pool.codexLogin === true, bankedReset:pool.bankedReset === true, writable:pool.writable === true,
      billing:pool.billing !== false, limits:pool.limits === true, ledger:pool.ledger !== false, keeper:pool.keeper !== false
    });
  }
  const slugs = Object.keys(entries);
  if (!slugs.length) return null;
  const full = data.role === 'full-admin';
  const byPool = data.poolPermissions;
  if (!full && byPool !== undefined && (!byPool || typeof byPool !== 'object' ||
      Array.isArray(byPool) || Object.keys(byPool).length !== slugs.length ||
      slugs.some(slug => !Array.isArray(byPool[slug]) ||
        byPool[slug].some(item => typeof item !== 'string')))) return null;
  const firstPage = poolPage(slugs[0], data.capabilities, full);
  if (!firstPage) return null;
  const target = full ? deckPages.admin : slugs.length === 1 ? firstPage : deckPages.chooser;
  return {
    current: scopedAdmin ? Boolean(entries[scopedPoolSlug]) &&
      (full || location.pathname === poolPage(scopedPoolSlug, data.capabilities, false)
        || (data.capabilities?.standalone === true && !!scopedMatch)) : full,
    route: deckLocale.link(target),
    entries,
    publicHttps,
  };
}

// Compute the shortest distinguishing suffix once per verified pool list.
function indexPoolNames(pools) {
  poolNameTails.clear();
  const groups = new Map();
  for (const {name} of pools) {
    if (name.length < 8) continue;
    const prefix = name.slice(0, 5);
    if (!groups.has(prefix)) groups.set(prefix, []);
    groups.get(prefix).push(name);
  }
  for (const names of groups.values()) {
    if (names.length < 2) continue;
    // Even if the endings match, show the full target when issuing a key.
    for (const name of names) poolNameTails.set(name, '');
    for (const length of [1, 2, 3]) {
      const ends = names.map(name => [...name].slice(-length).join(''));
      if (new Set(ends).size !== names.length || ends.some(end => /^\p{M}/u.test(end))) continue;
      names.forEach((name, i) => poolNameTails.set(name, ends[i]));
      break;
    }
  }
}

function compactPoolName(name) {
  const tail = poolNameTails.get(name);
  if (!tail) return escapeHtml(name);
  return `<bdi class="pool-abbrev"><bdi>${escapeHtml(name.slice(0,-tail.length))}</bdi>${escapeHtml(tail)}</bdi>`;
}

function applyPortalAccess({entries, publicHttps}, allowRegistry) {
  const alreadyVerified = httpsAccess;
  httpsAccess = publicHttps;
  const previousAccess = canManagePools;
  canManagePools = httpsAccess && !scopedAdmin && allowRegistry === true;
  registryLink.hidden = !canManagePools;
  if (previousAccess && !canManagePools && workspaceView === 'registry') window.workspaceNavigate('pools');
  const security = document.getElementById('opsLoginHelp');
  security.hidden = !httpsAccess || !!deckOptions.demo || deckOptions.accountSecurity !== true;
  if (security.hidden) security.removeAttribute('href');
  else security.href = deckPages.account;
  const back = document.getElementById('workspaceBack');
  if (back) {
    back.hidden = !scopedAdmin || !httpsAccess || !!deckOptions.demo || !isPortalOwner;
    if (back.hidden) back.removeAttribute('href');
    else back.href = deckLocale.link(deckPages.admin);
  }
  if (alreadyVerified && JSON.stringify(poolDefinitions) === JSON.stringify(entries)) return;
  document.getElementById('opsAdministratorsLink').hidden = scopedAdmin || !httpsAccess;
  if (alreadyVerified) {
    // verifyManagementAccess has already rejected a different actor, grant or
    // active upstream pool. A change to another pool must not detach a pending
    // save or its editor while we rebuild the all-pool snapshot.
    lastPayload = operationsPayload = null;
    poolNotices.clear();
    usagePositions.clear();
    usagePeriods.clear();
    usageModels.clear();
    deferredUsageScopeId = null;
    for (const view of [els.stackList, document.getElementById('workspacePoolSummary'), els.alertList, els.operationJobs,
        els.operationHistoryJobs, els.operationEvents, els.operationEventCount, els.operationsStatus]) {
      lastMarkup.delete(view);
      view.replaceChildren();
    }
    setMarkup(document.getElementById('guideView'), '');
    clearKeyDirectory();
    keyLimitsRequests.clear();
    keyLimitsByPool.clear();
    const members = document.getElementById('peerMembers');
    lastMarkup.delete(members);
    members.replaceChildren();
  }
  for (const slug of Object.keys(poolDefinitions)) delete poolDefinitions[slug];
  for (const id of Object.keys(poolSlugById)) delete poolSlugById[id];
  Object.assign(poolDefinitions, entries);
  poolDirectoryRevision += 1;
  for (const [slug, pool] of Object.entries(entries)) poolSlugById[pool.id] = slug;
  indexPoolNames(Object.values(entries));
  if (alreadyVerified) refreshPoolLabel();
  if (!scopedAdmin) {
    if (!alreadyVerified && canMaintain && location.hash === '#maintenance') window.workspaceNavigate('maintenance');
    if (!alreadyVerified && canManagePools && location.hash === '#registry') window.workspaceNavigate('registry');
    // Let the owner choose a pool while the first status read is pending.
    // The member directory still requires a matching status snapshot.
    if (window.isAdminView() || workspaceView === 'members') {
      workspaceSelectPool(workspacePool);
      window.workspaceRender();
      if (!alreadyVerified && workspaceView === 'admins' && httpsAccess) void loadAdmins();
    }
    return;
  }
  scopedPoolId = entries[scopedPoolSlug].id;
  scopedPoolName = entries[scopedPoolSlug].name;
  document.querySelector('.brand span').textContent = scopedPoolName;
  document.querySelector('.overview-heading .eyebrow').textContent = deckT("{0} 管理", scopedPoolName);
  document.getElementById('overviewTitle').textContent = scopedPoolName;
}

function clearManagementView(message) {
  if (!managementAccessBlocked) {
    managementAccessBlocked = true;
    isPortalOwner = false;
    operationGrants = [];
    accessRevision = null;
    endCodexLogin(false);
    canManagePools = canMaintain = false;
    managementAccessEpoch += 1;
    clearUpstreamView();
    window.clearAdminView?.();
    managementRequests.forEach(controller => controller.abort());
    lastPayload = null;
    poolNotices.clear();
    operationsPayload = null;
    actionMap.clear();
    keyLimitsByPool.clear();
    keyLimitsRequests.clear();
    languageFilters = null;
    usagePeriods.clear();
    usageModels.clear();
    usagePositions.clear();
    pendingActions.clear();
    pendingQuotaRefresh.clear();
    pendingDiagnostics.clear();
    diagnosticRequestIds.clear();
    keyOperations = [];
    budgetOperations = [];
    legacyPending = [];
    currentKeyPool = null;
    currentBudgetKey = null;
    successfulKeyRequest = null;
    keyRequestId += 1;
    if (typeof clearSensitiveMemberData === 'function') {
      clearSensitiveMemberData();
    }
    modalMutationPending = false;
    modalReturnFocus = null;
    els.modalBackdrop.classList.remove('open');
    els.modalBackdrop.setAttribute('aria-hidden', 'true');
    els.modalClose.disabled = false;
    els.modalTitle.textContent = '';
    els.modalSubtitle.textContent = '';
    document.body.classList.remove('modal-open');
    document.querySelector('.shell').inert = false;
    for (const id of ['stackList', 'alertList',
      'operationJobs', 'operationHistoryJobs', 'operationEvents', 'pendingKeyList',
      'peerMembers', 'workspacePoolSummary', 'guideView', 'modalBody']) {
      const node = document.getElementById(id);
      lastMarkup.delete(node);
      node?.replaceChildren();
    }
    els.hostDetails.closest('.panel').querySelectorAll('strong,.resource-msg').forEach(node => { node.textContent = '—'; });
    document.querySelectorAll('.meter > i').forEach(node => { node.style.width = '0'; });
    document.querySelectorAll('[data-workspace-section]').forEach(node => { node.hidden = true; });
    if (typeof setMenu === 'function') setMenu(false);
    document.getElementById('navToggle').hidden = true;
    document.getElementById('workspaceNav').hidden = true;
    for (const node of document.querySelectorAll('#opsLoginHelp, #workspaceBack')) {
      node.hidden = true;
      node.removeAttribute('href');
    }
    document.getElementById('peerStatus').textContent = '';
    document.getElementById('peerSearch').value = '';
    stopViewAnimation();
    deckOptions = {};
    for (const slug of Object.keys(poolDefinitions)) delete poolDefinitions[slug];
    for (const id of Object.keys(poolSlugById)) delete poolSlugById[id];
    poolNameTails.clear();
    for (const id of ['workspacePool','navPool']) {
      const node = document.getElementById(id);
      lastMarkup.delete(node);
      node?.replaceChildren();
      if (node) {
        delete node.dataset.signature;
        delete node.dataset.linkedPool;
        delete node.dataset.lastPool;
      }
    }
    document.querySelectorAll('#officialTools a, #publicConsole, #poolDisplayVisit').forEach(link => link.removeAttribute('href'));
    document.getElementById('officialTools').open = false;
    document.querySelector('.brand span').textContent = '';
    document.title = 'CPA Deck';
    document.getElementById('workspaceScope').textContent = deckT("权限未确认");
    document.getElementById('overviewTitle').textContent = deckT("管理权限已更新");
    window.workspaceRender = window.workspaceUpdate = window.workspaceNavigate = () => {};
    clearTimeout(operationsTimer);
    queuedStatus = null;
  }
  let state = document.getElementById('opsAccessState');
  if (!state) {
    state = document.createElement('section');
    state.id = 'opsAccessState';
    state.className = 'workspace-view';
    const text = document.createElement('p');
    text.setAttribute('role', 'status');
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'btn btn-ghost';
    retry.innerHTML = controlContent('refresh-cw', deckT("重新确认权限"));
    retry.addEventListener('click', () => void verifyManagementAccess());
    const home = document.createElement('a');
    home.href = deckLocale.link('/');
    home.className = 'btn btn-ghost';
    home.textContent = deckT("返回管理入口");
    const logout = document.querySelector('.portal-logout');
    logout.className = 'btn btn-ghost';
    state.append(text, retry, home, logout);
    document.querySelector('.topbar').after(state);
  }
  state.querySelector('p').textContent = message;
  els.syncStatus.textContent = deckT("旧管理数据已清除");
  els.syncStatus.className = 'sync-status bad';
}

function finishSessionRenewal() {
  renewalPending = false;
  renewalNotice?.close();
  renewalNotice?.remove();
  renewalNotice = null;
}

function renewAccessSession() {
  renewalPending = true;
  document.body.classList.add('access-pending');
  const editor = document.querySelector('dialog[open]:not(#opsSessionRenewal), #modalBackdrop.open [role="dialog"]');
  // Access can require another passkey. Never turn a background read into
  // navigation, even if there is no unsaved form or storage is unavailable.
  if (!renewalNotice) {
    renewalNotice = document.createElement('dialog');
    renewalNotice.id = 'opsSessionRenewal';
    renewalNotice.setAttribute('aria-labelledby', 'renewalMessage');
    renewalNotice.addEventListener('cancel', event => event.preventDefault());
    const message = document.createElement('p');
    const login = document.createElement('a');
    login.className = 'btn btn-ghost';
    login.target = '_blank';
    login.rel = 'noopener noreferrer';
    login.textContent = deckT("在新标签页续签");
    message.id = 'renewalMessage';
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'btn btn-ghost';
    retry.textContent = deckT("重新确认权限");
    retry.addEventListener('click', async () => {
      if (!renewalPending || accessCheck || document.hidden) return;
      retry.disabled = true;
      try { await refreshVisibleView({type:'renewal'}); }
      finally { retry.disabled = false; }
    });
    const actions = document.createElement('div');
    actions.append(login, retry);
    renewalNotice.append(message, actions);
  }
  renewalNotice.firstElementChild.textContent = editor
    ? deckT("登录需要续签。请在新标签页完成后返回，当前表单会保留。")
    : deckT("登录需要续签。请完成登录后返回此页。");
  renewalNotice.querySelector('a').href = deckLocale.link('/');
  if (!renewalNotice.open) {
    document.body.append(renewalNotice);
    renewalNotice.showModal();
  }
}

function verifyManagementAccess() {
  if (accessCheck) return accessCheck.promise;
  const controller = new AbortController();
  const check = accessCheck = {controller};
  check.promise = (async () => {
    const timer = setTimeout(() => controller.abort(), 8000);
    try {
      const request = window.opsInitialAccess;
      delete window.opsInitialAccess;
      const response = await (request || fetch('/ops-access', {
        cache: 'no-store', redirect: 'manual', signal: controller.signal,
      }));
      if (accessCheck !== check) return false;
      if (!response) throw new Error('Access unavailable');
      if (response.type === 'opaqueredirect') {
        renewAccessSession();
        return false;
      }
      const data = deckLocale.payload(await response.json().catch(() => null));
      if (accessCheck !== check) return false;
      const scope = response.ok ? freshAccessScope(data) : null;
      if (!scope) {
        const denied = [401, 403, 404].includes(response.status);
        if (renewalPending && !denied) return false;
        finishSessionRenewal();
        clearManagementView(denied
          ? deckT("当前没有可用的管理权限。") : deckT("暂时无法确认最新管理权限，请稍后重试。"));
        return false;
      }
      const actor = typeof data.sessionActor === 'string' ? data.sessionActor : null;
      const actorChanged = sessionActor !== null && actor !== sessionActor;
      const optionsChanged = httpsAccess && (JSON.stringify(deckOptions) !== JSON.stringify(data.capabilities || {}) ||
        JSON.stringify(operationGrants) !== JSON.stringify(scopedGrants(data)));
      // A dialog can still hold a credential or a confirmation for the old
      // directory. Only a form that spans pools depends on the whole list.
      const dialogChanged = els.modalBackdrop.classList.contains('open') &&
        (modalPoolSlug
          ? JSON.stringify(poolDefinitions[modalPoolSlug]) !== JSON.stringify(scope.entries[modalPoolSlug])
          : JSON.stringify(poolDefinitions) !== JSON.stringify(scope.entries));
      const upstreamChanged = activeUpstream &&
        JSON.stringify(poolDefinitions[activeUpstream.slug]) !== JSON.stringify(scope.entries[activeUpstream.slug]);
      const renewedGrantChanged = renewalPending && workspaceStarted && (
        !actor || !sessionActor || JSON.stringify(poolDefinitions) !== JSON.stringify(scope.entries));
      finishSessionRenewal();
      if (!scope.current || managementAccessBlocked || actorChanged || optionsChanged || dialogChanged || upstreamChanged || renewedGrantChanged) {
        const target = scope.current && !managementAccessBlocked ? window.location.href : scope.route;
        clearManagementView(deckT("权限范围已变更，正在进入当前获准的管理页。"));
        // Replacing a URL with its own fragment can leave the cleared view in place.
        if (target === window.location.href) window.location.reload();
        else window.location.replace(target);
        return false;
      }
      sessionActor = actor;
      deckAccess(data);
      applyPortalAccess(scope, data.canManagePools);
      return true;
    } catch {
      if (accessCheck === check && !renewalPending) clearManagementView(deckT("暂时无法确认最新管理权限，请稍后重试。"));
      return false;
    } finally { clearTimeout(timer); }
  })().finally(() => {
    if (accessCheck !== check) return;
    accessCheck = null;
    document.body.classList.toggle('access-pending', document.hidden || renewalPending);
  });
  return check.promise;
}

function saveKeyOperations() {
  savePending(pendingKeyStorage, keyOperations);
}

function forgetKeyOperation(requestId) {
  keyOperations = keyOperations.filter(item => item.requestId !== requestId);
  saveKeyOperations();
}

function readPreference(key, fallback = null) {
  try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; }
}

function savePreference(key, value) {
  try { localStorage.setItem(key, value); } catch { /* Storage can be unavailable in private browsers. */ }
}

function usageTabs(stackId) {
  const selected = usagePeriods.get(String(stackId)) || 'usage24h';
  return `<div class="usage-periods" role="group" aria-label="${deckT("用量时间范围")}">${[['usage24h', deckT("近 24 小时")], ['usage72h', deckT("近 72 小时")]].map(([key, label]) => `<button type="button" data-usage-period="${key}" aria-pressed="${selected === key}">${label}</button>`).join('')}</div>`;
}

const viewMotion = matchMedia('(prefers-reduced-motion: no-preference)');
let viewAnimation;
function stopViewAnimation() {
  viewAnimation?.cancel();
  viewAnimation = null;
}
viewMotion.addEventListener('change', stopViewAnimation);
function revealView(node) {
  stopViewAnimation();
  if (!node?.animate || !viewMotion.matches || document.hidden) return;
  viewAnimation = node.animate([{opacity:.78, transform:'translateY(3px)'}, {opacity:1, transform:'none'}],
    {duration:155, easing:'cubic-bezier(.2,.7,.3,1)'});
  viewAnimation.onfinish = () => { viewAnimation = null; };
}

// Native buttons remain the input mechanism for touch and keyboard navigation.
document.addEventListener('keydown', event => {
  if (renewalPending) return;
  if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
  const current = event.target.closest('[data-usage-period]');
  if (!current || !['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
  const selector = '[data-usage-period]';
  const buttons = [...current.parentElement.querySelectorAll(selector)].filter(item => !item.disabled && !item.hidden);
  const at = buttons.indexOf(current);
  if (at < 0 || buttons.length < 2) return;
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length-1
    : (at + (event.key === 'ArrowRight' ? 1 : -1) + buttons.length) % buttons.length;
  event.preventDefault();
  buttons[next].focus({preventScroll:true});
  buttons[next].click();
});

function applyUsagePeriods(root = document) {
  const scopes = root.matches?.('[data-usage-scope]') ? [root] : root.querySelectorAll('[data-usage-scope]');
  scopes.forEach(scope => {
    const selected = usagePeriods.get(scope.dataset.usageScope) || 'usage24h';
    scope.querySelectorAll('[data-window]').forEach(panel => {
      panel.hidden = panel.dataset.window !== selected;
      if (panel.hidden || !panel.querySelector('.rank-tools')) return;
      const stack = poolById(scope.dataset.usageScope);
      if (!stack) return;
      const {model, waiting} = modelFilterState(stack);
      if (waiting) return;
      const usage = model || stack.keyUsage;
      const day = selected === 'usage24h';
      const prepared = pendingUsageRows.get(stack);
      pendingUsageRows.delete(stack);
      const windows = prepared && prepared.usage === usage ? prepared.windows : usageRows(usage, model && stack.keyUsage);
      const items = windows[day ? 0 : 1];
      usageRanking.mount(panel, items, selected, usageName,
        usageRowRenderer(selected, usageMoney(usage[selected]), day ? '' : 'is-72h'));
    });
    scope.querySelectorAll('[data-usage-period]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.usagePeriod === selected)));
  });
}

function modelUsageEntries(stack) {
  const items = stack.keyUsage?.modelUsage;
  return Array.isArray(items) ? items.filter(item => item && (item.model === null || typeof item.model === 'string')) : [];
}

function usageModelLabel(item) {
  return item.model === null ? deckT("未记录模型") : item.label || item.model || deckT("未记录模型");
}

function modelFilterState(stack) {
  const id = String(stack.id);
  const usage = stack.keyUsage;
  const available = (usage?.available === true || usage?.ok === true) && usage.available !== false && usage.ok !== false;
  const unavailable = !available || usage.modelsAvailable === false;
  const entries = unavailable ? [] : modelUsageEntries(stack);
  const choice = usageModels.get(id);
  const selected = choice?.value || '';
  const model = selected ? entries.find(item => JSON.stringify(item.model) === selected) : null;
  // Reports change as requests leave the window. Only the user may switch
  // from a single model to totals, including while a native picker is open.
  const waiting = !!selected && !model;
  const label = waiting ? choice.label : model ? usageModelLabel(model) : deckT("全部模型");
  return {available, unavailable, entries, selected, model, waiting, label};
}

function usageModelFilter(stack, {available, unavailable, entries, selected, waiting, label}) {
  const note = !available ? '' : waiting && !unavailable
    ? deckT("本次统计没有所选模型。可等待下次同步，或选择「全部模型」。")
    : waiting ? deckT("模型明细暂不可用，可切换到「全部模型」。")
    : unavailable ? deckT("暂时无法按模型筛选，仍可查看全部模型用量。") : '';
  return `<div class="usage-model-toolbar">
    <label class="usage-model-filter"><span>${deckT("模型")}</span><select data-usage-model aria-label="${deckT("{0} 用量模型", escapeHtml(stack.name || stack.id))}" title="${escapeHtml(label)}"${!available || (!entries.length && !waiting) ? ' disabled' : ''}>
      <option value=""${selected === '' ? ' selected' : ''}>${deckT("全部模型")}</option>
      ${waiting ? `<option selected value="${escapeHtml(selected)}">${escapeHtml(label)}</option>` : ''}
      ${entries.map(item => `<option value="${escapeHtml(JSON.stringify(item.model))}"${JSON.stringify(item.model) === selected ? ' selected' : ''}>${escapeHtml(usageModelLabel(item))}</option>`).join('')}
    </select></label>
    <button type="button" class="btn btn-ghost btn-sm" data-latency${!available || waiting ? ' disabled' : ''}>${deckT("流式耗时")}</button>
    <p class="usage-model-note"${note ? '' : ' hidden'}>${note}</p>
  </div>`;
}

function replaceUsageScope(scope, stack, refreshOptions = false) {
  lastMarkup.delete(scope.closest('article'));
  // Keep the native picker connected while its change event is completing.
  // Recreating and focusing a select can reopen the picker on mobile browsers.
  const scroll = refreshOptions
    ? [...scope.querySelectorAll('.usage-column-list')].map(list => list.scrollTop) : null;
  const template = document.createElement('template');
  template.innerHTML = renderKeyUsage(stack);
  patchUsageScope(scope, template.content.firstElementChild, false, refreshOptions);
  if (scroll) scope.querySelectorAll('.usage-column-list').forEach((list, index) => {
    list.scrollTop = scroll[index] || 0;
  });
}

function patchUsageScope(scope, next, preserveControl = false, refreshOptions = false) {
  const select = scope.querySelector('[data-usage-model]');
  const nextSelect = next.querySelector('[data-usage-model]');
  if (select && nextSelect) {
    const nextValue = nextSelect.value;
    if (refreshOptions && select.innerHTML !== nextSelect.innerHTML) select.replaceChildren(...nextSelect.options);
    if (!preserveControl && select.value !== nextValue) select.value = nextValue;
    select.title = nextSelect.title;
    if (!preserveControl) select.disabled = nextSelect.disabled;
  }
  scope.className = next.className;
  const timing = scope.querySelector('[data-latency]');
  if (timing) timing.disabled = next.querySelector('[data-latency]')?.disabled !== false;
  const note = scope.querySelector('.usage-model-note');
  const nextNote = next.querySelector('.usage-model-note');
  if (note && nextNote) {
    note.textContent = nextNote.textContent;
    note.hidden = nextNote.hidden;
  }
  const rankings = (preserveControl || refreshOptions) && captureRankings(scope);
  const keep = '.key-usage-head, .usage-model-toolbar';
  [...scope.children].filter(child => !child.matches(keep)).forEach(child => child.remove());
  if (preserveControl && select && nextSelect && select.value !== nextSelect.value) {
    // A mobile picker may report its new value before dispatching change.
    if (timing) timing.disabled = true;
    select.title = select.selectedOptions[0]?.textContent || '';
  } else scope.append(...[...next.children].filter(child => !child.matches(keep)));
  if (rankings) restoreRankings(rankings, scope);
  applyUsagePeriods(scope);
}

function captureRankings(root) {
  const scope = root.matches('[data-usage-scope]') ? root : root.querySelector('[data-usage-scope]');
  if (!scope) return null;
  const id = scope.dataset.usageScope;
  const period = usagePeriods.get(id) || 'usage24h';
  const choice = usageModels.get(id);
  const panel = scope.querySelector(`[data-window="${period}"]`);
  const state = panel ? usageRanking.capture(panel) : choice?.pendingRank;
  return state && {period, choice, state};
}

function restoreRankings(rankings, root) {
  if (!rankings) return;
  const {period, choice, state} = rankings;
  const panel = root.querySelector(`[data-window="${period}"]`);
  // The selection object is discarded on a model or access change.
  if (choice) choice.pendingRank = panel ? null : usageRanking.suspended(state);
  if (panel) usageRanking.retain(state, panel);
}

function renderStackMarkup(container, rows) {
  if (!rows.length) {
    setMarkup(container, `<div class="empty">${deckT("号池数据尚未读取。")}</div>`);
    return;
  }
  lastMarkup.delete(container);
  const existing = new Map([...container.children].map(card => [card.id,card]));
  const wanted = new Set(rows.map(row => row.id));
  for (const [id,card] of existing) if (!wanted.has(id)) card.remove();
  const focused = document.activeElement;
  const picker = focused?.matches('[data-usage-model]') && container.contains(focused) ? focused : null;
  if (!picker) deferredUsageScopeId = null;
  const template = document.createElement('template');
  let anchor = container.firstElementChild;
  for (const {id,markup} of rows) {
    let card = existing.get(id);
    if (!card || lastMarkup.get(card) !== markup) {
      template.innerHTML = markup;
      const fresh = template.content.firstElementChild;
      // Keep searches on their own pool card, never in browser storage.
      const filters = card?.querySelector('.quota-account-filters');
      const replacement = filters && fresh.querySelector('.quota-account-filters');
      if (replacement && filters.dataset.slug === replacement.dataset.slug &&
          filters.children.length === replacement.children.length) replacement.replaceWith(filters);
      const nextScope = picker && card?.contains(picker) && fresh.querySelector('[data-usage-scope]');
      if (nextScope) {
        // Refresh figures without closing a mobile picker or detaching its option list.
        const scope = picker.closest('[data-usage-scope]');
        deferredUsageScopeId = scope.dataset.usageScope;
        patchUsageScope(scope,nextScope,true);
        card.className = fresh.className;
        for (const part of ['.stack-heading','[data-pool-content="pools"]']) {
          card.querySelector(part).replaceWith(fresh.querySelector(part));
        }
        lastMarkup.delete(card);
      } else {
        if (card) {
          const rankings = captureRankings(card);
          if (anchor === card) anchor = fresh;
          card.replaceWith(fresh);
          restoreRankings(rankings, fresh);
        }
        card = fresh;
        lastMarkup.set(card,markup);
      }
    }
    // Never move an active picker even if the registry order changes.
    if (card !== anchor) {
      if (picker && card.contains(picker)) {
        while (anchor && anchor !== card) {
          const next = anchor.nextElementSibling;
          container.append(anchor);
          anchor = next;
        }
      } else container.insertBefore(card,anchor);
    }
    anchor = card.nextElementSibling;
  }
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[c]));
}

function timestampDate(value) {
  if (!value) return null;
  const numeric = typeof value === 'number' || /^\d+(?:\.\d+)?$/.test(String(value));
  const date = new Date(numeric ? Number(value) * 1000 : value);
  return Number.isFinite(date.getTime()) ? date : null;
}

const opsTimeOptions = { timeZone: deckResetNotice.zone(), hourCycle: 'h23' };

function timeFormats(timeZone) {
  const base = {timeZone,hourCycle:'h23',hour:'2-digit',minute:'2-digit'};
  return {
    timeZone,
    full: deckLocale.dateTime({...base, year:'numeric',month:'numeric',day:'numeric',second:'2-digit'}),
    short: deckLocale.dateTime({...base, month:'2-digit',day:'2-digit'}),
  };
}
let pageTime = timeFormats(opsTimeOptions.timeZone);
let extraTime;
function timeAt(zone) {
  if (!zone || zone === pageTime.timeZone) return pageTime;
  if (extraTime?.timeZone !== zone) {
    try { extraTime = timeFormats(zone); } catch { return null; }
  }
  return extraTime;
}
function fmtTs(ts, fallback = '--', zone) {
  const date = timestampDate(ts);
  return date && timeAt(zone)?.full.format(date) || fallback;
}

function fmtShortTs(ts, zone) {
  const date = timestampDate(ts);
  return date && timeAt(zone)?.short.format(date) || '--';
}

function fmtAge(sec) {
  if (sec === null || sec === undefined) return '--';
  const value = Math.max(0, Number(sec || 0));
  if (value < 60) return deckT("{0} 秒前", Math.round(value));
  if (value < 3600) return deckT("{0} 分钟前", Math.round(value / 60));
  return deckT("{0} 小时前", (value / 3600).toFixed(value < 7200 ? 1 : 0));
}

function fmtUptime(sec) {
  sec = Number(sec || 0);
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (d > 0) return `${d}d ${h}h ${m}m`;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m`;
}

const countFormat = new Intl.NumberFormat(deckLocale.tag);
const labelOrder = new Intl.Collator(deckLocale.tag);

function fmtNumber(value) {
  if (value === null || value === undefined || value === '') return '--';
  return countFormat.format(Number(value));
}

function fmtResourceBytes(value) {
  if (value == null || !Number.isFinite(Number(value)) || Number(value) < 0) return '--';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let amount = Number(value);
  let unit = 0;
  while (amount >= 1024 && unit < units.length - 1) { amount /= 1024; unit += 1; }
  return `${amount.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
}

function usageWindow(item, key, hours) {
  return item?.[key] || { hours, requests: null, totalTokens: null, successRate: null };
}

function usageMoney(usage) {
  if (usage?.available !== false && !usage?.money && Number.isFinite(usage?.recordedUsd) && usage.recordedUsd >= 0) {
    return { amount:usage.recordedUsd, complete:true, recorded:true, excluded:0, state:'complete' };
  }
  const money = usage?.money;
  const value = money?.amountUsd;
  const recorded = money?.basis === 'billing-recorded-cost';
  const known = usage?.available !== false && money?.available === true && money.currency === 'USD'
    && (recorded || money.basis === 'current-reference-estimate') && ['number', 'string'].includes(typeof value)
    && value !== '' && Number.isFinite(Number(value)) && Number(value) >= 0;
  const excluded = Number.isInteger(money?.excludedRequests) && money.excludedRequests > 0
    ? money.excludedRequests : 0;
  return { amount: known ? Number(value) : null, complete: known && money.complete === true,
    recorded, excluded, state: known ? money.complete === true ? 'complete' : 'partial' : 'unknown' };
}

function usageMoneyLabel(money) {
  return money.recorded ? deckT("记账金额") : deckT("参考金额");
}

function billingCoverageText(coverage, hours = null) {
  if (!coverage || typeof coverage !== 'object') return '';
  const incomplete = hours === 24 ? coverage.fullWindow24h === false
    : hours === 72 ? coverage.fullWindow72h === false
      : coverage.fullWindow24h === false || coverage.fullWindow72h === false;
  if (!incomplete) return '';
  const started = fmtTs(coverage.startedAt, '');
  return started ? deckT("记录自 {0}，此前历史未补记。", started) : deckT("历史记录尚未覆盖完整窗口。");
}

const usageMoneyFormatter = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 });

function fmtUsageMoney(usage) {
  const { amount } = usageMoney(usage);
  if (amount === null) return '—';
  if (amount > 0 && amount < 0.0001) return '<$0.0001';
  return `$${usageMoneyFormatter.format(amount)}`;
}

function usageMoneyMarkup(money, amountText) {
  const partial = money.recorded
    ? `<small class="usage-money-partial" title="${deckT("账本有缺价或质量异常记录；显示 Billing 已记录金额，不重新计价")}">${deckT("记账异常")}</small>`
    : `<small class="usage-money-partial" title="${deckT("部分请求缺少逐请求计价明细；金额只包含可可靠计价的部分")}">${deckT("部分估算")}</small>`;
  const excluded = money.recorded
    ? `<small class="usage-money-excluded" title="${deckT("部分账本记录不可读取或无有效金额")}">${deckT("异常记录未计入")}</small>`
    : `<small class="usage-money-excluded" title="${deckT("图片输入缺少文本和图片 Token 拆分，因此未计入金额")}">${deckT("图片未计入")}</small>`;
  return `<span data-usage-amount data-money-state="${money.state}" data-amount-usd="${money.amount === null ? '' : money.amount}">${escapeHtml(amountText)}</span>${money.state === 'partial' ? partial : ''}${money.excluded ? excluded : ''}`;
}

function usageWindowText(usage) {
  if (usage?.available === false || usage?.requests == null) return deckT("用量尚未确认");
  const money = usageMoney(usage);
  return deckT("{0} 请求 · {1} {2}{3}{4}", fmtNumber(usage.requests), fmtUsageMoney(usage), usageMoneyLabel(money), money.state === 'partial' ? money.recorded ? deckT("（记账异常）") : deckT("（部分估算）") : '', money.excluded ? deckT("（{0} 个{1}未计入）", money.excluded, money.recorded ? deckT("异常记录") : deckT("图片请求")) : '');
}

function usageRateText(usage) {
  return usage.successRate == null ? '--' : `${usage.successRate}%`;
}

function usageName(item) {
  return item.label || item.displayKey || '--';
}

function usageHistory(item) {
  if (item.history === 'some') return `<small class="history-key">${deckT("含历史")}</small>`;
  return item.active === false || item.deleted || item.history === 'only'
    ? `<small class="history-key">${deckT("历史")}</small>` : '';
}

function usageBreakdown(item, field) {
  if (!item.keys?.length) return '';
  const count = deckT("{0} 把 Key", fmtNumber(item.keys.length));
  const rows = item.keys.map(row => `<li>
    <span>${escapeHtml(row.maskedKey || '••••')}${usageHistory(row)}</span>
    <span>${deckT("{0} 次请求", fmtNumber(row[field].requests))}</span>
    <span>${usageMoneyMarkup(usageMoney(row[field]), fmtUsageMoney(row[field]))}</span>
  </li>`).join('');
  return `<details class="usage-keys" data-detail-id="keys-${field}-${escapeHtml(item.memberId)}">
    <summary aria-label="${escapeHtml(usageName(item))}${deckT("：")}${count}">${count}${controlIcon('chevron-down')}</summary><ul>${rows}</ul></details>`;
}

function usageRowRenderer(key, totalMoney, trackClass) {
  return item => {
    const usage = usageWindow(item, key, key === 'usage24h' ? 24 : 72);
    const money = usageMoney(usage);
    const width = money.amount !== null && totalMoney.amount !== null
      && totalMoney.amount > 0 && money.amount <= totalMoney.amount
      ? money.amount / totalMoney.amount * 100 : null;
    const partial = money.state === 'partial' || totalMoney.state === 'partial';
    const barState = width === null
      ? (money.complete && totalMoney.complete && money.amount === 0 && totalMoney.amount === 0 ? 'zero' : 'unknown')
      : partial ? 'partial' : 'known';
    const requestsText = fmtNumber(usage.requests);
    const amountText = fmtUsageMoney(usage);
    const wideValues = requestsText.length > 7 || amountText.length > 12;
    const name = usageName(item);
    const shareDescription = barState === 'zero' ? deckT("当前窗口{0}为零，暂无占比", usageMoneyLabel(totalMoney))
      : width === null ? deckT("{0}占比暂未确认", usageMoneyLabel(totalMoney))
      : deckT("占本窗口{0} {1}", totalMoney.recorded ? deckT("已记账金额") : deckT("已计价参考金额"), width > 0 && width < 0.1 ? deckT("不足 0.1%") : fmtPercent(width));
    return `<div class="usage-column-row${wideValues ? ' is-wide' : ''}" data-usage-user="${escapeHtml(name)}">
      <div class="usage-column-meta">
        <strong title="${escapeHtml(name)}">${escapeHtml(name)}${usageHistory(item)}</strong>
        <span class="usage-row-values"><span class="usage-requests">${requestsText} <small>${usage.requests === 1 ? deckT("次请求") : deckT("请求")}</small></span><span class="usage-amount">${usageMoneyMarkup(money, amountText)} <small>USD</small></span><span class="usage-rate">${escapeHtml(usageRateText(usage))} <small>${deckT("成功")}</small></span></span>
      </div>
      <div class="usage-bar-track ${trackClass}${barState === 'unknown' ? ' usage-money-unknown' : ''}" data-usage-bar="${escapeHtml(name)}" data-share-pct="${width === null ? '' : width}" data-state="${barState}" role="img" aria-label="${escapeHtml(name)}${deckT("：")}${escapeHtml(shareDescription)}">${width === null ? '' : `<i data-usage-fill style="width:${width}%"></i>`}</div>
      ${usageBreakdown(item,key)}
    </div>`;
  };
}

function renderUsageWindowColumn(items, key, label, totalUsage, trackClass = '', modelSelected = false) {
  const totalMoney = usageMoney(totalUsage);
  const paged = items.length > directoryPageSize;
  const row = usageRowRenderer(key, totalMoney, trackClass);
  const rows = totalUsage?.requests === 0 || paged ? '' :
    usageRanking.sorted(items, key, usageName).map(entry => row(entry.item)).join('');
  return `<section class="usage-window-column" data-window="${key}">
    <div class="usage-window-column-head">
      <strong class="sr-only">${escapeHtml(label)}</strong>
      <span data-total-usd data-money-state="${totalMoney.state}" data-amount-usd="${totalMoney.amount === null ? '' : totalMoney.amount}">${escapeHtml(usageWindowText(totalUsage || {}))}</span>
    </div>
    ${totalUsage?.requests === 0 || !items.length ? `<p class="usage-empty-message">${totalUsage?.requests === 0 ? deckT("{0}{1}没有请求记录。", modelSelected ? deckT("该模型在") : '', escapeHtml(label)) : deckT("有请求记录，暂无可确认归属的成员。")}</p>` : `${paged ? usageRanking.controls() : ''}<div class="usage-column-list" data-rank-rows data-rank-table tabindex="0" role="region" aria-label="${deckT("{0} 成员用量", escapeHtml(label))}">${rows}</div>${paged ? usageRanking.navigation() : ''}`}
  </section>`;
}

function fmtPercent(value) {
  if (value === null || value === undefined || value === '') return '--';
  const num = Number(value);
  if (!Number.isFinite(num)) return '--';
  return `${num.toFixed(num % 1 === 0 ? 0 : 1)}%`;
}

function pct(el, value) {
  if (!el) return;
  el.style.width = `${Math.max(0, Math.min(100, Number(value || 0)))}%`;
  el.className = value == null ? 'neutral' : Number(value) >= 90 ? 'bad' : Number(value) >= 75 ? 'warn' : 'neutral';
}

function canRunServiceActions() {
  return isPortalOwner && !scopedAdmin && !managementAccessBlocked &&
    !deckOptions.standalone && !deckOptions.demo && deckFeature('actions');
}

function actionHelp(action) {
  if (!action) return '';
  return `${action.title}\n${action.confirm || deckT("执行前会二次确认。")}`;
}

function actionButton(actionKey, label, small = false) {
  const action = actionMap.get(actionKey);
  if (!action) return '';
  const help = actionHelp(action);
  return `<button class="btn btn-ghost ${small ? 'btn-sm' : ''}" data-action="${escapeHtml(action.key)}" title="${escapeHtml(help)}" aria-label="${escapeHtml(help)}" ${pendingActions.has(action.key) ? 'disabled aria-busy="true"' : ''}>
    ${controlContent('refresh-cw', label || action.title)}
  </button>`;
}

function poolDisclosure(label, detailHtml = '') {
  return `<summary class="pool-fold"><span class="fold-content"><span>${escapeHtml(label)}</span>${
    detailHtml ? `<span class="fold-status">${detailHtml}</span>` : ''
  }</span>${controlIcon('chevron-down')}</summary>`;
}

function serviceCount(checks, brief = false) {
  if (!checks.length) return '';
  const passed = fmtNumber(checks.filter(c => c.ok === true).length);
  const total = fmtNumber(checks.length);
  const state = checks.some(c => c.ok === false) ? 'bad' : checks.some(c => c.ok !== true) ? 'warn' : '';
  const caption = deckT("{0}/{1} 通过", passed, total);
  return `<span class="service-count ${state}" aria-label="${escapeHtml(caption)}">${brief ? passed + '/' + total : caption}</span>`;
}

function serviceCheckList(checks) {
  if (!checks.length) return '';
  return `<ul class="map-checks">${checks.map(check => {
    const tone = check.ok === true ? 'ok' : check.ok === false ? 'bad' : 'neutral';
    const state = check.ok === true ? deckT("通过") : check.ok === false ? deckT("未通过") : deckT("待确认");
    return `<li><span class="map-check-state ${tone}" aria-label="${escapeHtml(state)}" role="img">${check.ok === true ? '✓' : check.ok === false ? '×' : '?'}</span>
      <div><strong>${escapeHtml(check.label || deckT("本池检查"))}</strong>${check.detail ? `<p>${escapeHtml(check.detail)}</p>` : ''}</div></li>`;
  }).join('')}</ul>`;
}

function servicePanel(stack) {
  if (scopedAdmin) return '';
  const checks = stack.checks || [];
  const actions = (stack.actions || []).filter(key => actionMap.has(key));
  if (!checks.length && !actions.length) return '';
  const groups = [
    ['cliproxy', 'CPA', ['unit','tcp','api']],
    ['support', deckT("管理与连接检查"), ['api-guard','websocket','management-page','management-guard']],
    ['usage', 'Usage Keeper', ['keeper','usage-page']],
    ['relay', 'Keeper → CPA', ['relay-unit','relay-port']],
  ];
  const rendered = new Set(), buttons = new Set();
  const id = escapeHtml(stack.id);
  const body = groups.map(([type, name, keys]) => {
    const rows = checks.filter(check => keys.includes(check.key));
    if (!rows.length) return '';
    rows.forEach(check => rendered.add(check));
    const action = actions.find(key => key.startsWith(type + '_') && key.endsWith('_restart'));
    if (action) buttons.add(action);
    const help = type === 'relay' ? `<p class="relay-help">${deckT("本机中继只连接 Keeper 和本池 CPA，模型请求不经过这里。")}</p>` : '';
    const issue = rows.some(c => c.ok !== true);
    return `<div class="service-part">
      <details data-detail-id="part-${type}-${id}" ${issue ? 'data-issue' : ''}>
        <summary>${controlIcon('chevron-down')}<span>${name}</span>${serviceCount(rows, true)}</summary>
        ${help}${serviceCheckList(rows)}
      </details>
      ${action ? actionButton(action, type === 'relay' ? deckT("重启中继") : deckT("重启"), true) : ''}
    </div>`;
  }).join('');
  const remaining = actions.filter(key => !buttons.has(key)).map(key => actionButton(key, actionMap.get(key).title, true)).join('');
  const slug = stack.publicSlug || poolSlugById[String(stack.id)] || '';
  return `<details class="service-details" data-detail-id="service-${id}">
      ${poolDisclosure(actions.length ? deckT("服务检查与操作") : deckT("服务检查"), serviceCount(checks))}
      ${slug && slug.toLowerCase() !== String(stack.name).toLowerCase() ? `<div class="stack-meta">${escapeHtml(stack.name)} · ${escapeHtml(slug)}</div>` : ''}
      ${body}${serviceCheckList(checks.filter(check => !rendered.has(check)))}
      ${remaining ? `<div class="stack-actions">${remaining}</div>` : ''}
    </details>`;
}

function quotaWindowText(window, account) {
  if (!window) return `<span class="quota-account-muted">${account.cached ? deckT("未提供该窗口") : deckT("额度未知")}</span>`;
  const remaining = window.remainingPct == null ? '--' : fmtPercent(window.remainingPct);
  const previous = window.cachedOnly || ['stale','unknown'].includes(account.capacityStatus) ||
    (account.status && account.status !== 'completed');
  if (previous) return `<strong>${deckT("缓存读数 {0}", escapeHtml(remaining))}</strong><span>${deckT("待核实")}</span>`;
  const reset = window.resetAt ? fmtShortTs(window.resetAt) : '--';
  return `<strong>${deckT("剩余 {0}", escapeHtml(remaining))}</strong><span>${deckT("预计重置 {0}", escapeHtml(reset))}</span>`;
}

function keyIssuingEnabled(pool) {
  return !deckOptions.demo && (deckOptions.standalone ? deckPool(pool)?.writable === true : deckFeature('keys'));
}

function mayIssueKey(pool) {
  return deckAllows('issue') && keyIssuingEnabled(pool);
}

function upstreamEnabled(pool) {
  return deckFeature('native') && deckFeature('native_write') &&
    (!deckOptions.standalone || deckPool(pool)?.upstream === true);
}

function canSetFast(pool) {
  return deckOptions.fastControl === true && deckAllows('fast') && upstreamEnabled(pool);
}

function canListAccounts(pool) {
  return upstreamEnabled(pool) &&
    (['accountEdit','accountStatus','accountEnable','models','deleteAccounts'].some(grant => deckAllows(grant)) ||
      (deckFeature('billing') && deckAllows('testSaved') && (!deckOptions.standalone || deckPool(pool)?.billing)));
}

function mayOpenPoolTool(pool, tool) {
  const slug = poolSlugById[pool];
  if (!httpsAccess || managementAccessBlocked || !(deckOptions.deckWorkspace || deckOptions.standalone) ||
      !slug || (scopedAdmin && slug !== scopedPoolSlug)) return false;
  if (tool === 'key') return deckFeature('keys') && deckAllows('keyView') &&
    (!deckOptions.standalone || deckPool(pool)?.writable);
  if (tool === 'accounts') return canListAccounts(pool) || mayAddCodex(deckPool(pool));
  if (tool === 'protection') return canSetFast(pool) || showQuotaGuard(deckPool(pool));
  if (tool === 'routeView') return upstreamEnabled(pool) && deckAllows('routeView');
  return tool === 'providers' && upstreamEnabled(pool) &&
    deckOptions.providerForms?.length > 0 &&
    [...providerActions,'models','test','testSaved'].some(grant => deckAllows(grant));
}

const upstreamTabs = [
  ['accounts',deckT("上游账号"),deckT("账号")], ['providers',deckT("供应商 Key"),deckT("供应商")],
  ['routeView',deckT("请求调度"),deckT("调度")], ['protection',deckT("保护与转发"),deckT("保护")]
];

function mayReadPoolDirectory(pool, tool) {
  if (tool === 'accounts') return canListAccounts(pool);
  if (tool === 'providers') return ['models','testSaved',...providerActions].some(grant => deckAllows(grant));
  return tool === 'routeView';
}

function requestPoolTool(slug, pool, action, data) {
  const reveal = action === 'reveal';
  const path = '/ops-pool-api/' + slug + (reveal ? '/keys/reveal' : '/upstream');
  const payload = reveal ? {pool,...data} : {pool,action,...data};
  return fetchWithTimeout(path, {
    method:'POST',headers:{'Content-Type':'application/json'},cache:'no-store',body:JSON.stringify(payload),
  }, 20000);
}

const upstreamView = document.getElementById('upstreamView');
let poolToolBundle, activeUpstream = null;

function clearUpstreamView() {
  activeUpstream = null;
  if (upstreamView?.firstChild) {
    upstreamView.removeAttribute('data-editing');
    upstreamView.replaceChildren();
  }
}

// Keep the selected tab and in-progress edits across status ticks. Never
// carry a directory, a confirmation or a revealed credential to another scope.
function syncUpstreamView() {
  if (workspaceView !== 'upstream' || managementAccessBlocked) return clearUpstreamView();
  if (activeUpstream) {
    const {pool,slug,tool,credit} = activeUpstream;
    if (pool === workspacePool && poolSlugById[pool] === slug && mayOpenPoolTool(pool,tool)) {
      credit?.();
      return;
    }
    clearUpstreamView();
  }
  if (!poolById(workspacePool) || !httpsAccess || statusPaused()) {
    upstreamView.textContent = els.syncStatus.classList.contains('bad')
      ? deckT("暂时无法载入操作，请刷新页面。") : deckT("正在读取…");
    return;
  }
  void openPoolTool(workspacePool,'manage');
}

function refreshUpstream() {
  if (!activeUpstream) return void load(true);
  if (modalMutationPending || upstreamView.querySelector('.pool-tool[aria-busy]') ||
      upstreamView.hasAttribute('data-editing')) return;
  const {pool,tool} = activeUpstream;
  if (tool === 'protection') void load(true);
  void openPoolTool(pool,tool);
}

async function openPoolTool(pool, tool, key) {
  pool = String(pool);
  if (modalMutationPending || document.hidden || managementAccessBlocked || !httpsAccess) return;
  const inline = tool !== 'key';
  if (inline && (workspaceView !== 'upstream' || pool !== workspacePool)) return;
  const tabs = upstreamTabs.filter(([name]) => mayOpenPoolTool(pool, name));
  if (tool === 'manage') tool = tabs[0]?.[0];
  if (!mayOpenPoolTool(pool, tool)) return;
  const slug = poolSlugById[pool];
  const epoch = managementAccessEpoch;
  const source = workspaceView;
  const current = () => !managementAccessBlocked && epoch === managementAccessEpoch &&
    workspaceView === source && (tool === 'key' || pool === workspacePool) &&
    poolSlugById[pool] === slug && mayOpenPoolTool(pool, tool);
  const stack = poolById(pool);
  if (!current() || (inline ? !stack : source !== 'members')) return;
  const guard = tool === 'protection' && showQuotaGuard(stack);
  const fast = tool === 'protection' && canSetFast(pool);
  const protection = guard || fast ? `<div class="account-protection" hidden>
    ${guard ? '<section data-credit-slot></section>' : ''}
    ${fast ? '<section data-fast-slot class="guard-state"></section>' : ''}</div>` : '';
  const title = tool === 'key' ? deckT("查看完整 Key") : deckT("上游管理");
  const navigation = tool === 'key' ? '' : `<div class="tool-tabs" role="group" aria-label="${escapeHtml(title)}">` +
    tabs.map(([name,label,short]) => `<button type="button" class="btn btn-sm btn-ghost" data-pool-tool="${name}"
      data-tool-pool="${escapeHtml(pool)}" aria-label="${escapeHtml(label)}" aria-pressed="${name === tool}"><span>${escapeHtml(label)}</span><span>${escapeHtml(short)}</span></button>`).join('') + '</div>';
  const accountAction = tool === 'accounts' ? codexButton(stack) : '';
  const content = `${navigation}${protection}${accountAction}<div class="pool-tool" aria-busy="true"><p role="status">${deckT("正在读取…")}</p></div>`;
  const host = inline ? upstreamView : els.modalBody;
  if (inline) {
    const switching = host.contains(document.activeElement);
    activeUpstream = {pool,slug,tool};
    host.removeAttribute('data-editing');
    host.innerHTML = content;
    if (switching) host.querySelector('[aria-pressed="true"]')?.focus({preventScroll:true});
    updateRefreshButton();
  } else openModal(title,poolDefinitions[slug].name,content,pool);
  const root = host.querySelector('.pool-tool');
  const active = () => root.isConnected && current();
  const showProtection = () => {
    if (!active()) return;
    const panel = host.querySelector('.account-protection');
    const credit = panel?.querySelector('[data-credit-slot]');
    if (credit) {
      activeUpstream.credit = () => {
        const latest = poolById(pool);
        credit.hidden = !latest || !showQuotaGuard(latest);
        setMarkup(credit,credit.hidden ? '' : renderQuotaGuard(latest) + guardNotice(latest));
      };
      activeUpstream.credit();
    }
    if (panel) panel.hidden = false;
  };
  // Sign-in by itself grants no directory access. This view needs neither a read nor a bundle.
  if (tool === 'accounts' && !canListAccounts(pool)) {
    root.removeAttribute('aria-busy');
    root.innerHTML = '<div class="tool-directory"></div>';
    updateRefreshButton();
    return;
  }
  try {
    // The pool prefix is already authorized by the existing gateway. No additional export paths.
    if (!poolToolBundle) {
      const base = deckOptions.standalone ? './upstream' : `/ops-pool-api/${slug}/workspace/upstream`;
      const version = encodeURIComponent(deckOptions.version);
      const styles = document.createElement('link');
      styles.rel = 'stylesheet';
      styles.href = base + '.css?v=' + version;
      const ready = new Promise((resolve, reject) => {
        styles.onload = resolve;
        styles.onerror = reject;
      });
      document.head.append(styles);
      poolToolBundle = Promise.all([import(base + '.js?v=' + version), ready])
        .then(([module]) => module)
        .catch(error => { poolToolBundle = null; styles.remove(); throw error; });
    }
    // Only the selected, authorized directory can overlap the first asset load.
    // Never speculate on a reveal, a probe or a mutation.
    const firstRead = mayReadPoolDirectory(pool,tool)
      ? requestPoolTool(slug,pool,tool,{}).catch(()=>null) : null;
    const module = await poolToolBundle;
    if (inline && !module.workspacePage) throw new Error('Reload the updated console');
    if (active()) module.show({root, active, slug, pool, tool, key, firstRead, showProtection,
      fastSlot:fast && host.querySelector('[data-fast-slot]')});
  } catch {
    if (active()) {
      if (fast) host.querySelector('[data-fast-slot]')?.remove();
      root.removeAttribute('aria-busy');
      root.textContent = deckT("暂时无法载入操作，请刷新页面。");
      if (inline) updateRefreshButton();
    }
  }
}

document.addEventListener('click', event => {
  const button = event.target.closest('[data-pool-tool]');
  if (button?.isConnected && button.getAttribute('aria-pressed') !== 'true')
    void openPoolTool(button.dataset.toolPool, button.dataset.poolTool);
});

// Pools that have not enabled multi-provider sign-in only offer Codex.
const loginSites = {
  codex: ['Codex','auth.openai.com'], claude: ['Claude','claude.ai'],
  antigravity: ['Antigravity','accounts.google.com'], 'google-ultra': ['Google AI Ultra','accounts.google.com'],
  devin: ['Devin','app.devin.ai'], kimi: ['Kimi','www.kimi.com','kimi.com','auth.kimi.com'],
  'kimi-ai': ['Kimi.ai','www.kimi.ai','kimi.ai','auth.kimi.ai'], xai: ['xAI','accounts.x.ai','auth.x.ai'],
  copilot: ['GitHub Copilot','github.com'], meta: ['Meta','auth.meta.com']
};
const deviceLogin = provider => ['kimi','kimi-ai','xai','copilot','meta'].includes(provider);
function loginChoices(stack) {
  const options = (deckOptions.managed || deckPool(stack?.id)?.upstream) && deckOptions.loginProviders;
  return Array.isArray(options) ? Object.keys(loginSites).filter(key => options.includes(key)) : ['codex'];
}

function signInHint(provider, message) {
  if (provider !== 'google-ultra') return message;
  return message + ' ' + deckT("Google AI Ultra 需要总管理员在本池 CPA 配置客户端 ID、密钥和版本。请勿将这些信息粘贴到 Deck。");
}

function chooseLogin(stack, choices) {
  const epoch = managementAccessEpoch;
  const groups = [false,true].map(device => {
    const label = device ? deckT("设备码") : deckT("浏览器回调");
    const items = choices.filter(key => deviceLogin(key) === device);
    return items.length ? `<optgroup label="${escapeHtml(label)}">${items.map(key =>
      `<option value="${key}">${loginSites[key][0]}</option>`).join('')}</optgroup>` : '';
  });
  openModal(deckT("添加上游账号"), stack.name, `<div class="codex-connect"><form autocomplete="off">
    <label>${deckT("选择登录服务")}<select>${groups.join('')}</select></label>
    <p aria-live="polite"></p><div><button class="btn btn-primary" type="submit">${deckT("继续")}</button></div>
    </form></div>`);
  const form = els.modalBody.querySelector('form');
  const select = form.querySelector('select');
  select.onchange = () => {
    const instructions = deviceLogin(select.value)
      ? deckT("下一步将申请设备码。只在所选服务的授权页核对或输入设备码。")
      : deckT("登录后，将浏览器跳转到的完整本机地址粘回此处。");
    form.querySelector('p').textContent = signInHint(select.value, instructions);
  };
  select.onchange();
  form.onsubmit = event => {
    event.preventDefault();
    if (form.isConnected && epoch === managementAccessEpoch && choices.includes(select.value)) {
      void addCodex(stack.id, select.value);
    }
  };
}

function mayAddCodex(stack) {
  const slug = poolSlugById[stack?.id];
  const enabled=deckOptions.standalone ? deckPool(stack?.id)?.codexLogin===true :
    deckOptions.managed && deckFeature('native') && deckFeature('native_write');
  return httpsAccess && deckAllows('oauth') && enabled && loginChoices(stack).length > 0 && !!slug && (!scopedAdmin || slug === scopedPoolSlug);
}

function codexButton(stack) {
  if (!mayAddCodex(stack)) return '';
  const label = loginChoices(stack).length > 1 ? deckT("添加上游账号") : deckT("添加 Codex 账号");
  return `<button type="button" class="btn btn-ghost btn-sm" data-codex-pool="${escapeHtml(stack.id)}">${controlContent('plus',label)}</button>`;
}

let codexFlow = null;
function endCodexLogin(cancel = true) {
  const flow = codexFlow;
  codexFlow = null;
  if (!flow) return;
  clearTimeout(flow.timer);
  flow.url = flow.code = '';
  const input = flow.root.querySelector('input');
  if (input) input.value = '';
  flow.root.replaceChildren();
  if (cancel && flow.session && !flow.existing && !flow.submitted) void flow.send('cancel').catch(() => {});
}

async function addCodex(pool, provider) {
  const stack = poolById(pool);
  const slug = poolSlugById[pool];
  if (managementAccessBlocked || modalMutationPending || codexFlow || pool !== workspacePool ||
      workspaceView !== 'upstream' || !mayAddCodex(stack)) return;
  const choices = loginChoices(stack);
  const multi = choices.length > 1;
  if (multi && !provider) return chooseLogin(stack, choices);
  provider ||= choices[0];
  if (!choices.includes(provider)) return;
  const device = deviceLogin(provider);
  openModal(multi ? deckT("添加上游账号") + ' · ' + loginSites[provider][0] : deckT("添加 Codex 账号"), stack.name, '<div class="codex-connect" aria-live="polite"></div>');
  const root = els.modalBody.firstElementChild;
  const flow = {root, pool, submitted:false, send:async (phase, redirect) => {
    const body = {pool,phase};
    if (phase !== 'start') body.session = flow.session;
    else if (multi) body.provider = provider;
    if (redirect !== undefined) body.redirect = redirect;
    const result = await fetchWithTimeout(`/ops-pool-api/${slug}/codex/connect`, {
      method:'POST', headers:{'Content-Type':'application/json'}, cache:'no-store', body:JSON.stringify(body)
    }, device && phase === 'start' ? 50000 : 12000);
    if (!result.ok || result.data?.ok !== true) {
      const error = new Error(result.data?.loginStatus || 'unavailable');
      error.issue = result.data?.callbackIssue;
      throw error;
    }
    return result.data;
  }};
  codexFlow = flow;
  const active = () => codexFlow === flow && root.isConnected && pool === workspacePool
    && poolSlugById[pool] === slug && !managementAccessBlocked && mayAddCodex(poolById(pool));
  const unknown = device ? deckT("未确认登录结果。请先核对本池账号，勿重复授权。")
    : deckT("尚未确认结果，请核对本池账号。不要重复提交回调地址。");
  const expired = deckT("此链接已过期或不属于本次登录。");
  const waiting = deckT("正在等待 CPA 确认…");
  function message(text) {
    const line = document.createElement('p');
    line.textContent = text;
    root.replaceChildren(line);
  }
  function maintenanceHint() {
    if (!flow.maintenance) return;
    const note = document.createElement('p');
    note.textContent = deckT("自动维护可能中断登录。若未确认完成，请先核对本池账号，勿重复授权。");
    root.append(note);
  }
  function next(label, callback, parent = root, focus = true) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-primary';
    button.textContent = label;
    button.onclick = callback;
    parent.append(button);
    if (focus) button.focus();
  }
  function showPendingLogin(note) {
    if (!active()) return;
    if (flow.existing && !flow.cancelling) {
      message(note || deckT("你在本池已有同一服务的登录申请。可核对或取消，原链接和设备码不会再次显示。"));
      next(deckT("取消本次登录"), cancelUnsent);
      next(deckT("核对登录状态"), () => status());
      return;
    }
    if (flow.submitted || Date.now() >= flow.deadline) {
      if (active()) message(unknown);
      return;
    }
    root.innerHTML = `<p>${deckT("只在 {0} 官方授权页使用此设备码。核对账号后再批准，请勿转发。",loginSites[provider][0])}</p>
      <code class="device-code" dir="ltr"></code>
      <a class="btn btn-primary" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">${deckT("打开 {0} 授权页",loginSites[provider][0])} ↗</a>
      <p role="status"></p><div class="device-actions"></div>`;
    maintenanceHint();
    root.querySelector('code').textContent = flow.code;
    root.querySelector('a').href = flow.url;
    root.querySelector('[role=status]').textContent = note || deckT("授权后请立即返回核对。设备码最多还可使用 {0} 分钟。", Math.ceil((flow.deadline-Date.now())/60000));
    const actions = root.querySelector('.device-actions');
    next(deckT("取消本次登录"), cancelUnsent, actions, false);
    next(deckT("核对登录状态"), () => status(), actions, false);
    root.querySelector('a').focus();
  }
  async function cancelUnsent() {
    if (!active() || flow.cancelling) return;
    flow.submitted = flow.cancelling = true;
    clearTimeout(flow.timer);
    flow.url = flow.code = '';
    message(waiting);
    try {
      const reply = await flow.send('cancel');
      if (!active()) return;
      if (reply.loginStatus !== 'cancelled') throw new Error('unknown');
      message(deckT("本次登录已取消。"));
      next(deckT("重新登录"), () => {
        if (!active()) return;
        endCodexLogin(false);
        void addCodex(pool);
      });
    } catch (err) {
      if (!active()) return;
      // A delayed callback may have won the race. Only check its status.
      if (err.message === 'pending' || err.message === 'unknown') return status();
      message(unknown);
      if (err.message !== 'expired') next(deckT("核对登录状态"), () => status());
    }
  }
  async function status(tries = 0) {
    if (!active()) return;
    message(waiting);
    try {
      const reply = await flow.send('status');
      if (!active()) return;
      if (reply.loginStatus === 'awaiting_callback') {
        message(deckT("Deck 尚未收到回调。可再次核对，或取消本次登录后重新开始。"));
        next(deckT("取消本次登录"), cancelUnsent);
        next(deckT("核对登录状态"), () => status());
        return;
      }
      if (reply.loginStatus === 'pending') {
        if (device && !flow.submitted) return showPendingLogin(deckT("CPA 仍在等待授权。完成后请立即核对状态。"));
        if (tries < 12) flow.timer = setTimeout(() => status(tries+1),Math.min(4000,900+tries*400));
        else next(deckT("核对登录状态"),() => status());
        return;
      }
      clearTimeout(flow.timer);
      flow.submitted = true;
      flow.url = flow.code = '';
      if (reply.loginStatus === 'connected') {
        const canIssue = mayIssueKey(pool);
        message(canIssue ? deckT("账号已添加。可在「成员与密钥」发放 Key。") : deckT("账号已添加。"));
        if (canIssue) next(deckT("去发 Key"), () => { closeModal(); window.workspaceNavigate('members',pool); });
      } else if (reply.loginStatus === 'complete') {
        message(deckT("CPA 已返回完成，请核对本池账号是否可用。"));
      } else message(reply.loginStatus === 'failed' ? deckT("授权未完成，请先核对本池账号。") : unknown);
      if (['connected','complete'].includes(reply.loginStatus) && activeUpstream?.tool === 'accounts')
        void openPoolTool(pool,'accounts');
      void load(true);
    } catch (err) {
      if (!active()) return;
      if (device && !flow.submitted && err.message !== 'expired') return showPendingLogin(unknown);
      message(unknown);
      if (err.message !== 'expired') next(deckT("核对登录状态"), () => status());
    }
  }
  message(deckT("正在为当前号池申请授权链接…"));
  try {
    const reply = await flow.send('start');
    if (!/^[a-f0-9]{32}$/.test(reply.loginSession) || (multi && reply.loginProvider !== provider)) throw new Error('unavailable');
    if (multi && ['existing','checking'].includes(reply.loginStatus)) {
      if (!active()) return;
      flow.session = reply.loginSession;
      flow.existing = true;
      if (reply.loginStatus === 'checking') {
        flow.submitted = true;
        return status();
      }
      return showPendingLogin();
    }
    const url = new URL(reply.loginUrl);
    if (reply.loginStatus !== 'ready' || url.protocol !== 'https:' || url.username || url.password
        || url.hash || !loginSites[provider].slice(1).includes(url.host)
        || (provider === 'codex' && (url.pathname !== '/oauth/authorize' || !url.search))) throw new Error('unavailable');
    flow.session = reply.loginSession;
    if (!active()) { void flow.send('cancel').catch(() => {}); return; }
    flow.maintenance = reply.loginMaintenance === true;
    const seconds = multi ? reply.loginExpiresIn : 300;
    if (!Number.isInteger(seconds) || seconds <= 0 || seconds > 1800) throw new Error('unavailable');
    if (device) {
      if (!/^[a-zA-Z0-9_-]{3,64}$/.test(reply.loginUserCode || '')) throw new Error('unavailable');
      flow.url = url.href;
      flow.code = reply.loginUserCode;
      flow.deadline = Date.now() + seconds*1000;
      flow.timer = setTimeout(() => {
        flow.url = flow.code = '';
        if (active() && !flow.submitted) message(unknown);
      }, seconds*1000);
      showPendingLogin();
      return;
    }
    const open = provider === 'codex' ? deckT("打开 OpenAI 授权页") : deckT("打开 {0} 授权页",loginSites[provider][0]);
    root.innerHTML = `<a class="btn btn-primary" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">${open} ↗</a>
      <p>${deckT("在新窗口登录。跳转后即使本机页面打不开，也请复制地址栏中的完整回调地址，粘贴到下方。")}</p>
      <form autocomplete="off">
        <label>${deckT("回调地址")}<input type="text" required autocomplete="off" spellcheck="false" autocapitalize="none" autocorrect="off" maxlength="8193" placeholder="http://localhost:1455/auth/callback?…"></label>
        <p>${deckT("仅提交本次登录的回调地址，请勿分享。有效期约 {0} 分钟。", Math.ceil(seconds/60))}</p>
        <p role="alert"></p>
        <div><button class="btn" type="button">${deckT("取消")}</button><button class="btn btn-primary" type="submit">${deckT("确认添加")}</button></div>
      </form>`;
    maintenanceHint();
    const link = root.querySelector('a');
    link.href = reply.loginUrl;
    link.focus();
    const input = root.querySelector('input');
    const redirect = url.searchParams.get('redirect_uri');
    if (redirect) input.placeholder = redirect + '?…';
    const submit = root.querySelector('[type=submit]');
    const alert = root.querySelector('[role=alert]');
    function correct(issue) {
      switch (issue) {
        case 'destination': alert.textContent = deckT("请复制登录后跳转的本机地址，开头应与输入框示例一致。"); break;
        case 'incomplete': alert.textContent = deckT("缺少 code 或 state，请复制地址栏中包含全部参数的链接。"); break;
        case 'duplicate': alert.textContent = deckT("回调参数重复，请只粘贴一个链接。"); break;
        case 'mismatch': alert.textContent = deckT("这条链接来自另一次登录。请粘贴从本窗口发起的登录结果。"); break;
        case 'denied': alert.textContent = deckT("授权未完成，请取消后重新登录。"); break;
        case 'tooLong': alert.textContent = deckT("回调地址过长，请检查是否多粘贴了内容。"); break;
        default: alert.textContent = deckT("回调地址格式有误，请从浏览器地址栏重新复制，不要改动参数。");
      }
      flow.submitted = input.disabled = submit.disabled = false;
      input.focus();
    }
    root.querySelector('[type=button]').onclick = closeModal;
    flow.timer = setTimeout(() => { if (active() && !flow.submitted) message(expired); },seconds*1000);
    root.querySelector('form').onsubmit = async event => {
      event.preventDefault();
      if (!active() || flow.submitted) return;
      const raw = input.value;
      input.value = '';
      // The extra character makes a truncated paste detectable before sending.
      if (raw.length > 8192) return correct('tooLong');
      if (!raw.trim()) return correct('incomplete');
      flow.submitted = input.disabled = submit.disabled = true;
      alert.textContent = waiting;
      try {
        await flow.send('callback',raw.trim());
      } catch (err) {
        if (!active()) return;
        if (err.message === 'invalid') return correct(err.issue);
        if (err.message === 'expired') { message(expired); return; }
      }
      clearTimeout(flow.timer);
      if (active()) void status();
    };
  } catch (err) {
    if (active()) message(err.message === 'busy'
      ? deckT("当前池已有登录正在进行，请完成它或等链接过期后再试。")
      : signInHint(provider, deckT("暂时无法发起授权，请核对权限和本池 CPA 状态。")));
  }
}

document.addEventListener('click', event => {
  const button = event.target.closest('[data-codex-pool]');
  if (button) void addCodex(button.dataset.codexPool);
});

function mayReset(stack) {
  return httpsAccess && (deckAllows('resetCheck') || deckAllows('reset')) && (deckOptions.standalone ? deckPool(stack?.id)?.bankedReset === true :
    deckOptions.managed === true && deckOptions.features?.banked_reset === true);
}

function resetControl(stack, account) {
  if (!mayReset(stack) ||
      !/^[a-f0-9]{64}$/.test(account.resetRef || '')) return '';
  const action = deckAllows('reset') && account.resetCredits > 0 ? deckT("使用重置") : deckT("查询重置");
  return `<button type="button" class="btn account-reset" data-reset-account="${account.resetRef}" data-reset-pool="${escapeHtml(stack.id)}" aria-label="${escapeHtml(deckT("{0} · {1}", action, account.label))}">${action}</button>`;
}

const resetResults = {
  empty: deckT("此账号目前没有可用的 Banked Reset。"),
  changed: deckT("账号或重置次数已变化，请刷新后重新确认。"),
  recorded: deckT("这次重置已提交。请先核对使用记录，切勿重复提交。"),
  reset: deckT("已使用一次 Banked Reset。额度更新可能稍有延迟。"),
  recovery: deckT("已使用一次重置，但本地恢复失败。请检查账号状态，勿再次重置。"),
  ineligible: deckT("当前额度不符合重置条件，请稍后核对。"),
  unknown: deckT("结果尚未确认。请先查看 Codex 重置记录，切勿重复提交。"),
  unavailable: deckT("无法核对该账号的可用重置次数，请刷新后再试。"),
};

async function openAccountReset(button) {
  if (managementAccessBlocked || modalMutationPending || !httpsAccess) return;
  const stack = poolById(button.dataset.resetPool);
  const ref = button.dataset.resetAccount;
  const account = stack?.quotaSummary?.accounts?.find(row => row.resetRef === ref);
  const slug = poolSlugById[stack?.id];
  if (!account || !slug || !mayReset(stack) || (scopedAdmin && slug !== scopedPoolSlug)) return;
  const endpoint = `/ops-pool-api/${encodeURIComponent(slug)}/quota/reset`;
  const title = deckT("账号重置 · Banked Reset");
  const pauseNote = account.autoPaused
    ? deckT("此账号已自动暂停。重置不会直接启用账号，请等待额度核验或联系管理员。") : '';
  const identity = [stack.name, account.label, account.planLabel].filter(Boolean).join(' · ');
  const epoch = managementAccessEpoch;
  const send = body => fetchWithTimeout(endpoint, {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({ref, ...body})
  }, 55000);
  const notice = text => openModal(title, identity, `<p class="modal-note guard-result reset-notice" role="status">${escapeHtml(text)}</p>`);
  const active = () => epoch === managementAccessEpoch && !managementAccessBlocked &&
    workspaceView === 'pools' && workspacePool === String(stack.id) && poolSlugById[stack.id] === slug && mayReset(stack);
  if (!active()) return;
  notice(deckT("正在核对这个账号的可用次数…"));
  const pending = els.modalBody.firstElementChild;
  const consume = deckAllows('reset');
  let preview;
  try { preview = await send({phase:consume ? 'preview' : 'check'}); } catch {}
  if (!active() || !pending.isConnected) return;
  const info = preview?.data || {};
  if (!consume || !deckAllows('reset')) {
    notice(preview?.ok && info.resetStatus === 'checked' && Number.isInteger(info.resetAvailable)
      ? deckT("可用 {0} 次",fmtNumber(info.resetAvailable)) : resetResults[info.resetStatus] || resetResults.unavailable);
    return;
  }
  if (!preview?.ok || info.resetStatus !== 'preview' || !info.resetTicket) {
    notice(resetResults[info.resetStatus] || resetResults.unavailable);
    return;
  }
  const choices = info.resetChoices?.length ? info.resetChoices : [{ticket:info.resetTicket}];
  const expiry = info.resetExpires ? deckT("最早到期 {0}", fmtTs(info.resetExpires)) : deckT("未提供到期时间");
  openModal(title, identity, `<div class="reset-confirm">
    <p>${deckT("可用 {0} 次",fmtNumber(info.resetAvailable))}${choices.length > 1 ? '' : ' · ' + escapeHtml(expiry)}</p>
    ${choices.length > 1 ? `<label>${deckT("选择要使用的一次重置")}<select id="reset-choice"></select></label>` : ''}
    <p>${deckT("仅为上述账号使用一次重置。成功后无法撤销。")}</p>
    ${pauseNote ? `<p>${escapeHtml(pauseNote)}</p>` : ''}
    <div><button class="btn" type="button" id="reset-cancel">${deckT("取消")}</button>
    <button class="btn btn-primary" type="button" id="reset-apply">${deckT("确认使用一次")}</button></div>
  </div>`);
  const choice = document.getElementById('reset-choice');
  if (choice) choices.forEach((item, i) => {
    choice.add(new Option(deckT("第 {0} 次 · 到期 {1}", i+1, fmtTs(item.expires)), String(i)));
  });
  const cancel = document.getElementById('reset-cancel');
  const apply = document.getElementById('reset-apply');
  cancel.onclick = closeModal;
  apply.onclick = async () => {
    if (!active() || !deckAllows('reset') || document.hidden || !apply.isConnected || modalMutationPending || apply.disabled) return;
    if (!poolById(stack.id)?.quotaSummary?.accounts?.some(row => row.resetRef === ref))
      return notice(resetResults.changed);
    apply.disabled = cancel.disabled = modalMutationPending = els.modalClose.disabled = true;
    apply.textContent = deckT("正在提交…");
    let reply;
    const selected = choices[choice ? choice.selectedIndex : 0];
    if (choice) choice.disabled = true;
    try { reply = await send({phase:'apply', ticket:selected.ticket}); } catch {}
    finally { modalMutationPending = els.modalClose.disabled = false; }
    if (!active()) return;
    const result = reply?.data?.resetStatus;
    const reminder = pauseNote && ['reset','recovery'].includes(result) ? ' ' + pauseNote : '';
    notice((resetResults[result] || resetResults.unknown) + reminder);
    void load(true);
  };
}
document.addEventListener('click', event => {
  const button = event.target.closest('[data-reset-account]');
  if (button && button.isConnected) void openAccountReset(button);
});

function resetCreditText(account) {
  if (!account.cached) return `<strong>${deckT("无缓存")}</strong>`;
  if (account.resetCredits == null) return `<strong>${deckT("未提供")}</strong>`;
  const credits = Number(account.resetCredits || 0);
  return `<strong>${deckT("剩余 {0} 次", fmtNumber(credits))}</strong>`;
}

// The shared Pro and Business Premium allowance is weekly. Keep independent feature caps.
function showQuotaWindow(item, account = {}) {
  if (!item) return false;
  const key = String(item.key || '').toLowerCase();
  if (key && !['rate_limit.primary_window', 'rate_limit.secondary_window', '5h', 'weekly'].includes(key)) return true;
  const plan = String(account.plan || item.plan || account.planLabel || item.planLabel || '').trim().toLowerCase().replace(/[ _]+/g, '-');
  const weeklyOnly = /^(?:pro(?:$|-|（)|business-premium$)/.test(plan);
  const seconds = Number(item.windowSeconds || item.window?.seconds);
  const short = seconds ? seconds === 18000 : /^(?:5h|5小时|5hours?)$/i.test(String(item.label || key).replace(/\s/g, ''));
  return !(weeklyOnly && short);
}

function visibleQuotaAccounts(stack, quota) {
  const rows = quota?.accounts || [];
  return mayReset(stack) ? rows : rows.filter(row => !row.nativeOnly);
}

function renderQuotaAccounts(stack, quota, accounts = visibleQuotaAccounts(stack, quota), availability = '') {
  const notice = mayReset(stack) && quota.resetUnavailable
    ? `<p class="quota-status-line">${deckT("暂时无法读取 CPA 账号。")}</p>` : '';
  if (!accounts.length) return notice;
  const filters = accounts.length < 5 ? '' : `<div class="quota-account-filters" data-slug="${escapeHtml(stack.publicSlug)}">
    <input type="search" autocomplete="off" spellcheck="false" maxlength="120"
      placeholder="${deckT("搜索账号或套餐")}" aria-label="${deckT("搜索账号或套餐")}">
    ${accounts.some(a => a.capacityStatus || a.autoPaused) ? `<select data-quota-state aria-label="${deckT("额度状态")}">
      <option value="">${deckT("全部状态")}</option>
      <option value="ready">${deckT("预计可用")}</option>
      <option value="limited">${deckT("受限")}</option>
      <option value="stale">${deckT("缓存已过期")}</option>
      <option value="unknown">${deckT("未知")}</option>
    </select>` : ''}
    <select data-quota-range hidden aria-label="${deckT("显示账号范围")}"></select>
    <output aria-live="polite"></output>
  </div>`;
  const summary = availability || escapeHtml(deckT("{0} 个账号", fmtNumber(accounts.length)));
  return `<details class="quota-account-details" data-quota-pool="${escapeHtml(stack.id)}" data-detail-id="quota-${escapeHtml(stack.id)}">
    ${poolDisclosure(deckT("账号额度详情"), summary)}
    ${notice}${filters}<div class="quota-account-list"></div>
  </details>`;
}

function quotaAccountState(account) {
  // Use the same capacity decision as the server. A missing sample is not zero.
  if (account.autoPaused) return 'limited';
  return ['limited', 'ready', 'stale'].includes(account.capacityStatus) ? account.capacityStatus : 'unknown';
}

function quotaAccountRows(stack, accounts) {
  const showCredits = mayReset(stack);
  return accounts.map(account => {
    const note = account.autoPaused ? deckT("额度耗尽，已自动暂停") :
      account.capacityStatus === 'stale' ? deckT("缓存已过期") :
      account.capacityStatus === 'limited' ? deckT("受限") :
      account.capacityStatus === 'unknown' ? deckT("额度未知") : '';
    const plan = account.planLabel || (account.nativeOnly ? '' : account.plan || deckT("类型未知"));
    const cached = account.refreshedAt ? deckT("缓存于 {0}", fmtShortTs(account.refreshedAt))
      : account.cached ? deckT("缓存时间未知") : deckT("无缓存");
    const main = `<div class="quota-account-main">
      <strong>${escapeHtml(account.label || deckT("Codex 账号"))}</strong>
      ${plan ? `<span>${escapeHtml(plan)}</span>` : ''}
      ${note ? `<span class="quota-exception">${escapeHtml(note)}</span>` : ''}
      ${account.nativeOnly ? '' : `<span class="quota-account-cache">${escapeHtml(cached)}</span>`}
    </div>`;
    if (account.nativeOnly) return `<div class="quota-account-row native-only">${main}${resetControl(stack,account)}</div>`;
    const visible = [account.primary, account.secondary].filter(item => showQuotaWindow(item, account));
    return `<div class="quota-account-row">
      ${main}
      <div class="quota-account-windows">${(visible.length ? visible : [null]).map(item => `<div class="quota-account-window">
        <span>${escapeHtml(item?.label || deckT("额度窗口"))}</span>
        ${quotaWindowText(item, account)}
      </div>`).join('')}</div>
      ${showCredits ? `<div class="quota-account-credit">
        ${resetControl(stack, account) || `<span>${deckT("主动重置")}</span>${resetCreditText(account)}`}
      </div>` : ''}
    </div>`;
  }).join('');
}

// Both directories search their entire source, but lay out just the chosen
// range. Keep only numeric choices beside the filters, never the records.
function directoryPage(rows, range) {
  if (!range) return {items:rows,controls:''};
  const {pages, page, start, end} = directoryRange(range, rows.length);
  if (pages < 2) return {items:rows,controls:''};
  const step = (by,text) => `<button type="button" class="btn btn-ghost btn-sm" data-page-step="${by}">${text}</button>`;
  const controls = `<div class="directory-controls">
    ${page ? step(-1,deckT("上一页")) : ''}
    <span>${fmtNumber(page+1)} / ${fmtNumber(pages)}</span>
    ${end < rows.length ? step(1,deckT("下一页")) : ''}
  </div>`;
  return {items:rows.slice(start,end),controls};
}

function turnDirectoryPage(range,button) {
  if (!button.isConnected || !range || range.hidden) return;
  const next = range.selectedIndex + Number(button.dataset.pageStep);
  if (next < 0 || next >= range.options.length) return;
  range.selectedIndex = next;
  range.dispatchEvent(new Event('input',{bubbles:true}));
  range.focus({preventScroll:true});
  range.closest('.quota-account-filters,.member-toolbar').scrollIntoView({block:'start',behavior:'instant'});
}

function updateQuotaAccounts(details) {
  const list = details.querySelector('.quota-account-list');
  const id = details.dataset.quotaPool;
  if (!details.open || workspaceView !== 'pools' || id !== workspacePool || managementAccessBlocked) {
    if (list.hasChildNodes()) setMarkup(list, '');
    return;
  }
  const stack = poolById(id);
  const accounts = visibleQuotaAccounts(stack, stack?.quotaSummary);
  const filters = details.querySelector('.quota-account-filters');
  const words = filters?.querySelector('input').value.toLowerCase().match(/\S+/gu);
  const state = filters?.querySelector('[data-quota-state]')?.value;
  const rows = !state && !words ? accounts : accounts.filter(account => {
    if (state && quotaAccountState(account) !== state) return false;
    if (!words) return true;
    const text = [account.label, account.planLabel, account.plan].join(' ').toLowerCase();
    return words.every(word=>text.includes(word));
  });
  if (filters) {
    const output = filters.querySelector('output');
    const count = `${fmtNumber(rows.length)} / ${fmtNumber(accounts.length)}`;
    if (output.textContent !== count) output.textContent = count;
  }
  const page = directoryPage(rows,filters?.querySelector('[data-quota-range]'));
  setMarkup(list, rows.length ? quotaAccountRows(stack,page.items) + page.controls
    : `<p class="quota-status-line">${deckT("没有匹配的账号。")}</p>`);
}

els.stackList.addEventListener('toggle', event => {
  if (event.target.matches('[data-quota-pool]')) updateQuotaAccounts(event.target);
}, true);
els.stackList.addEventListener('input', event => {
  const filters = event.target.closest('.quota-account-filters');
  if (!filters) return;
  if (!event.target.matches('[data-quota-range]')) filters.querySelector('[data-quota-range]').selectedIndex = 0;
  updateQuotaAccounts(filters.closest('[data-quota-pool]'));
});
els.stackList.addEventListener('click', event => {
  const button = event.target.closest('[data-page-step]');
  if (!button?.isConnected) return;
  const details = button.closest('[data-quota-pool]');
  const range = details.querySelector('[data-quota-range]');
  turnDirectoryPage(range,button);
});

function showQuotaGuard(stack) {
  const slug = poolSlugById[stack?.id];
  const available = deckOptions.standalone ? deckPool(stack?.id)?.quotaGuard === true
    : deckOptions.managed && deckFeature('quota_guard');
  return available && (deckAllows('guard') || deckAllows('guardDisable')) && slug && (!scopedAdmin || slug === scopedPoolSlug);
}

function canSetQuotaGuard(stack, resume=false) {
  const allowed = resume ? deckAllows('guardDisable') && deckAllows('accountEnable') && deckAllows('resumePaused') :
    deckAllows(stack?.quotaGuard?.enabled ? 'guardDisable' : 'guard');
  return showQuotaGuard(stack) && allowed && httpsAccess && typeof stack.quotaGuard?.enabled === 'boolean' &&
    Boolean(stack.quotaGuard.version) && stack.quotaSummary?.refresh?.enabled !== false;
}

function guardHint(enabled) {
  return enabled ? deckT("Codex 账号通用额度用尽时暂停，确认恢复后自动启用。")
    : deckT("关闭时，Codex 账号额度用尽后仍可请求，可能消耗 credit。");
}

function renderQuotaGuard(stack) {
  if (!showQuotaGuard(stack)) return '';
  const guard = stack.quotaGuard;
  const stopped = stack.quotaSummary?.refresh?.enabled === false;
  const label = deckT("账号自动启停");
  if (!canSetQuotaGuard(stack)) {
    const state = stopped ? deckT("已暂停") : typeof guard?.enabled !== 'boolean' ? deckT("未确认")
      : guard.enabled ? deckT("已开启") : deckT("已关闭");
    return `<span class="guard-state">${label} · ${state}</span>`;
  }
  return `<button type="button" class="guard-switch" role="switch" aria-checked="${guard.enabled}"
    aria-label="${escapeHtml(deckT("{0} 账号自动启停", stack.name))}" title="${escapeHtml(guardHint(guard.enabled))}"
    aria-describedby="guard-description"
    data-quota-guard="${escapeHtml(stack.id)}">${label}<i aria-hidden="true"></i></button>`;
}

function guardNotice(stack) {
  if (!showQuotaGuard(stack)) return '';
  const guard = stack.quotaGuard;
  const paused = guard?.paused ?? stack.quotaSummary?.pausedAccounts ?? 0;
  const stopped = stack.quotaSummary?.refresh?.enabled === false;
  const text = stopped ? deckT("自动刷新已关闭，请核对账号状态。")
    : typeof guard?.enabled !== 'boolean' ? deckT("暂时无法读取自动启停设置。")
    : guard.failed ? deckT("自动暂停或恢复未完成，请核对账号状态。")
    : paused ? deckT("已暂停 {0} 个 Codex 账号，额度恢复后自动启用。", fmtNumber(paused))
    : '';
  if (!text) return `<p id="guard-description" class="tool-hint">${guardHint(guard.enabled)}</p>`;
  const resume = canSetQuotaGuard(stack, true) && !guard.enabled && guard.paused > 0;
  return `<div class="guard-notice"><span id="guard-description">${text}</span>${resume ? `<button class="btn btn-ghost btn-sm" type="button"
    data-guard-resume data-quota-guard="${escapeHtml(stack.id)}">${deckT("立即恢复已暂停账号")}</button>` : ''}</div>`;
}

function poolEndpoint(stack) {
  const slug = poolSlugById[stack.id];
  if (!httpsAccess || !slug || (scopedAdmin && slug !== scopedPoolSlug)) return '';
  const url = httpsApiBaseUrl(slug, stack.apiExternalUrl);
  if (!url) return '';
  const address = escapeHtml(url);
  const label = deckT("复制 Base URL");
  return `<div class="pool-endpoint"><code dir="ltr" title="${address}">${address}</code>
    <button type="button" class="copy-chip" data-copy="${address}" title="${label}" aria-label="${label}">${controlIcon('copy')}</button></div>`;
}

function openQuotaGuard(button) {
  const pool = button.dataset.quotaGuard;
  const stack = poolById(pool);
  const resumeOnly = button.hasAttribute('data-guard-resume');
  if (workspaceView !== 'upstream' || pool !== workspacePool || !canSetQuotaGuard(stack, resumeOnly) || modalMutationPending || managementAccessBlocked) return;
  const { enabled, paused, version } = stack.quotaGuard;
  if (resumeOnly && (enabled || !(paused > 0))) return;
  const enable = !enabled && !resumeOnly;
  const title = resumeOnly ? deckT("立即恢复已暂停账号") : enable ? deckT("开启账号自动启停") : deckT("关闭账号自动启停");
  const note = enable ? deckT("本池 Codex 账号通用额度用尽时自动暂停，确认额度恢复后再启用。检查有延迟，在途请求仍可能消耗 credit。")
    : resumeOnly ? deckT("将立即恢复本池自动暂停的 {0} 个账号。额度用尽后继续请求可能消耗 credit。", fmtNumber(paused))
    : deckT("关闭后，Codex 账号通用额度用尽时仍可继续请求，可能消耗 credit。");
  const choice = enabled && paused && canSetQuotaGuard(stack, true) ? `<label><input type="checkbox" name="resume"><span>${deckT("立即恢复本池自动暂停的 {0} 个账号", fmtNumber(paused))}<small>${deckT("不勾选时，等待额度恢复后自动启用。")}</small></span></label>` : '';
  openModal(title, stack.name, `<form id="quotaGuardForm">
    <p>${note}</p>${choice}
    <small>${deckT("只影响本池。手动停用的账号保持停用。")}</small>
    <div class="guard-actions"><button type="button" class="btn btn-ghost">${deckT("取消")}</button>
      <button type="submit" class="btn btn-primary">${resumeOnly ? deckT("确认恢复") : enable ? deckT("确认开启") : deckT("确认关闭")}</button></div>
  </form>`);
  const form = els.modalBody.querySelector('#quotaGuardForm');
  form.querySelector('[type="button"]').onclick = closeModal;
  form.onsubmit = async event => {
    event.preventDefault();
    if (modalMutationPending || !form.isConnected || managementAccessBlocked) return;
    const current = poolById(pool);
    if (workspaceView !== 'upstream' || workspacePool !== pool || !canSetQuotaGuard(current, resumeOnly) ||
        current.publicSlug !== stack.publicSlug || current.name !== stack.name ||
        current.quotaGuard.version !== version || current.quotaGuard.enabled !== enabled || current.quotaGuard.paused !== paused) {
      openModal(deckT("请核对自动启停设置"), stack.name, `<p class="modal-note guard-result" role="alert">${deckT("自动启停设置或账号状态已变化，请刷新后重新确认。")}</p>`);
      return;
    }
    const action = enable ? 'enable' : (resumeOnly || form.elements.resume?.checked) ? 'disable-resume' : 'disable-wait';
    if (action === 'disable-resume' && !canSetQuotaGuard(current, true)) return;
    modalMutationPending = els.modalClose.disabled = true;
    for (const item of form.elements) item.disabled = true;
    form.querySelector('[type="submit"]').textContent = deckT("保存中…");
    let message = '';
    try {
      const base = `/ops-pool-api/${poolSlugById[pool]}`;
      const res = await fetchWithTimeout(`${base}/quota/guard`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pool, action, expectedVersion: version }),
      }, 30000);
      if (!res.ok || !res.data?.ok) message = res.data?.error || deckT("未确认设置结果，请刷新后核对。");
      else if (res.data.unconfirmed) message = deckT("自动启停已关闭。已恢复 {0} 个账号，另有 {1} 个未确认，请核对账号状态。", fmtNumber(res.data.resumed), fmtNumber(res.data.unconfirmed));
    } catch {
      message = deckT("未收到保存结果，请刷新后核对。系统不会重复提交。");
    } finally {
      modalMutationPending = els.modalClose.disabled = false;
    }
    if (!form.isConnected || managementAccessBlocked) return;
    if (message) {
      openModal(deckT("请核对自动启停设置"), stack.name, `<p class="modal-note guard-result" role="alert">${escapeHtml(message)}</p>`);
    } else {
      closeModal();
    }
    await reloadAfterMutation();
  };
}

function quotaCheckLabel(refresh) {
  const reason = refresh.lastTrigger;
  const source = reason === 'auto' ? deckT("自动调度")
    : reason === 'quota-header' ? deckT("额度响应头触发")
    : reason === 'manual' ? deckT("手动操作")
    : reason === 'scheduler' ? deckT("调度检查") : deckT("触发方式未知");
  // Starting a new check does not replace the prior completion timestamp.
  const stamp = refresh.refreshing ? refresh.startedAt : refresh.lastFinishedAt;
  if (!Number.isInteger(stamp) || stamp <= 0) return deckT("未确认");
  const outcome = refresh.refreshing ? deckT("进行中") : refresh.lastError ? deckT("未完成")
    : refresh.lastSuccessAt === stamp ? deckT("已完成") : deckT("结果未知");
  return [fmtShortTs(stamp),source,outcome].join(' · ');
}

function renderQuotaSummary(stack) {
  if (deckOptions.standalone && (!stack.quotaSummary?.sourceAvailable || stack.quotaSummary.cacheChecked === false)) {
    const keeper = deckPool(stack.id)?.keeper === true;
    const reset = mayReset(stack);
    if (!keeper && !reset) return '';
    const info = stack.quotaSummary || {};
    const unavailable = info.authBlocked ? deckT("Keeper 拒绝认证，已暂停连接。请核对配置后重启 Deck。") : deckT("暂时无法读取 Usage Keeper 额度缓存。");
    const notice = !keeper ? '' : info.cacheChecked === false
      ? `<p class="quota-status-line">${deckT("暂无可查询账号，未验证缓存连接。")}</p>`
      : `<p class="quota-status-line data-unavailable">${unavailable}</p>`;
    const accounts = reset ? renderQuotaAccounts(stack, info) ||
      (info.cacheChecked === false ? '' : `<p class="quota-status-line">${deckT("暂无可用的 Codex OAuth 账号。")}</p>`) : '';
    return `<div class="quota-summary"><div class="quota-summary-head"><strong>${keeper ? deckT("Codex OAuth 额度") : 'Codex OAuth'}</strong></div>
      ${notice}</div>${accounts}`;
  }
  if (deckOptions.standalone && deckPool(stack.id)?.keeper === false) return '';
  if (stack.emptyPool && !stack.quotaSummary?.accounts?.length) {
    const guide = mayAddCodex(stack) ? deckT("请在「上游管理」的账号页添加上游，授权后核对状态和额度。")
      : mayOpenPoolTool(stack.id, 'providers') && deckAllows('providerAdd')
        ? deckT("请从「上游管理」接入供应商 Key。")
        : deckT("本池暂未配置可用上游。");
    return `<div class="quota-summary empty-quota"><div class="quota-summary-head"><div class="quota-title-block">
      <div class="quota-heading"><strong>${deckT("暂无上游账号")}</strong></div>
      <span>${stack.userNetworkReady === false ? deckT("用户网络待接入") : deckT("空池待配置")}</span></div>
      </div><p>${guide}</p></div>`;
  }
  const quota = stack.quotaSummary || {};
  const windows = (quota.windows || []).filter(item => showQuotaWindow(item));
  const refresh = quota.refresh || {};
  const freshness = quota.freshness || {};
  const title = windows.length ? deckT("Codex 周额度") : deckT("Codex OAuth 额度");
  const plans = (quota.plans || []).map(item => `${item.label || item.plan || deckT("未知套餐")} × ${fmtNumber(item.count)}`);
  const freshnessLabel = freshness.label || (refresh.refreshing ? deckT("刷新中") : deckT("状态未知"));
  const refreshing = refresh.refreshing || pendingQuotaRefresh.has(String(stack.id));
  const coverage = Number.isInteger(quota.cachedAccounts) && Number.isInteger(quota.codexAccounts)
    ? `${fmtNumber(quota.cachedAccounts)} / ${fmtNumber(quota.codexAccounts)}` : deckT("未确认");
  const incomplete = quota.sourceAvailable === false || freshness.ok === false ||
    (quota.codexAccounts > 0 && quota.cachedAccounts < quota.codexAccounts);
  const cacheStatus = quota.sourceAvailable === false ? deckT("来源不可读") : freshnessLabel;
  const stamp = incomplete ? cacheStatus : refreshing ? deckT("刷新中")
    : freshness.updatedAt && freshness.ageSec != null ? deckT("最早缓存 {0}", fmtAge(freshness.ageSec)) : cacheStatus;
  const lastResult = refresh.lastError === 'quota-guard-failed' ? deckT("自动暂停或恢复未完成，请核对账号状态。")
    : refresh.lastError && !freshness.ok ? deckT("刷新失败：{0}", refresh.lastError)
    : refresh.lastError && !refreshing ? deckT("上次额度检查未完成") : '';
  const facts = [[deckT("缓存覆盖"), [coverage, cacheStatus]]];
  if (freshness.updatedAt) facts.push([deckT("缓存最早更新"), [fmtShortTs(freshness.updatedAt)]]);
  if (deckOptions.managed && deckFeature('quota_refresh')) {
    facts.push([deckT("最近额度检查"), [quotaCheckLabel(refresh)]]);
    if (refresh.nextRefreshAt) facts.push([deckT("下次调度"), [fmtShortTs(refresh.nextRefreshAt)]]);
  }
  if (plans.length) facts.push([deckT("套餐"), plans]);
  const quotaTitle = deckOptions.standalone ? deckT("由本池 Usage Keeper 查询启用中的 Codex 账号。提交后请核对缓存更新时间。") : [
    deckT("仅统计 Codex OAuth 账号额度；API Key 供应商不计入此处。数据来自 Usage Keeper quota cache。"),
    deckT("自动刷新间隔：{0} 分钟。下次调度时间由 CPA Deck 根据刷新任务状态计算。", Math.round((refresh.intervalSec || 900) / 60)),
    deckT("缓存更新时间来自 Usage Keeper 中各账号 quota cache 的最早更新时间，所以它和“调度预计”不是同一个时间口径。"),
    deckT("刷新范围包括启用和因额度耗尽自动暂停的 Codex 账号，手动停用的账号除外。"),
  ].join('\n');
  const canRefresh = quotaRefreshable(quota) && !refreshing;
  const disabled = canRefresh ? '' : 'disabled';
  const buttonText = refreshing ? deckT("刷新中") : deckT("刷新额度");
  const capacity = quota.capacity || {};
  let availability = '';
  const issues = [];
  if (capacity.available) {
    const text = deckT("预计可用 {0} / {1} 个账号", fmtNumber(capacity.readyAccounts), fmtNumber(capacity.totalAccounts));
    availability = `<span class="quota-capacity ${!capacity.readyAccounts || incomplete ? 'warn' : 'ok'}">${escapeHtml(text)}</span>`;
    for (const [label, count] of [[deckT("受限"), capacity.limitedAccounts],
      [deckT("过期"), capacity.staleAccounts], [deckT("未知"), capacity.unknownAccounts]]) {
      if (count > 0) issues.push(`${label} ${fmtNumber(count)}`);
    }
    if (capacity.nextResetAt) facts.unshift([deckT("受限窗口最早自然重置"), [fmtShortTs(capacity.nextResetAt)]]);
  }
  const accounts = visibleQuotaAccounts(stack, quota);
  // Native reset-only entries can make this list different from the sampled accounts.
  const sameScope = accounts.length > 0 && accounts.length === capacity.totalAccounts &&
    !accounts.some(account => account.nativeOnly);
  const accountDetails = renderQuotaAccounts(stack, quota, accounts, sameScope ? availability : '');
  const header = `<div class="quota-summary-head">
    <div class="quota-title-block">
      <div class="quota-heading"><strong>${title}</strong></div>
    </div>
    <div class="quota-tools"><button ${!mayRefreshQuota(stack.id) ? "hidden" : ""} class="btn btn-ghost btn-sm quota-refresh-btn" type="button" data-quota-refresh="${escapeHtml(stack.id)}" ${disabled} aria-busy="${refreshing}" title="${escapeHtml(quotaTitle)}">${controlContent('refresh-cw', buttonText)}</button></div>
  </div>`;
  const scope = quota.weeklyEstimate?.available
    ? deckT("周额度按套餐折算，仅统计 Codex OAuth 账号。") : deckT("各套餐内的 Codex OAuth 账号，不含 API Key 供应商");
  const source = `<details class="deck-notes quota-source" data-detail-id="source-${escapeHtml(stack.id)}">
    ${poolDisclosure(deckT("额度数据"), incomplete ? `<span class="quota-exception">${escapeHtml(stamp)}</span>` : escapeHtml(stamp))}
    <dl class="quota-facts">${facts.map(([label,value]) =>
    `<div><dt>${escapeHtml(label)}</dt><dd>${value.map(v => `<span>${escapeHtml(v)}</span>`).join('')}</dd></div>`).join('')}</dl>
    <p>${scope}</p></details>`;
  const content = windows.length
    ? `<div class="quota-bars">${deckWeeklyBar(quota.weeklyEstimate)}</div>`
    : `<p>${quota.sourceAvailable === false ? deckT("账号来源暂不可读，不能据此判断为空池。") : quota.codexAccounts > 0 ? deckT("暂无 Codex 额度缓存，可刷新后查看。") : deckT("添加账号后，同步即可查看额度。")}</p>`;
  return `<div class="quota-summary ${windows.length ? 'has-plans' : 'empty-quota'}">
    ${header}
    ${content}
    ${issues.length ? `<p class="quota-status-line warn">${escapeHtml(issues.join(' · '))}</p>` : ''}
    ${lastResult ? `<p class="quota-status-line warn">${escapeHtml(lastResult)}</p>` : ''}
    ${sameScope ? '' : availability}
    ${source}
  </div>${accountDetails}`;
}

// Use only links from this pool's snapshot. Each window accounts for the
// keys with requests in that window, even when a member has multiple keys.
function memberUsageRows(rows, field, directory) {
  const groups = new Map();
  for (const item of rows) {
    const usage = item[field];
    if (!usage || usage.available === false || !(usage.requests > 0)) continue;
    const source = directory?.get(item.keyId) || item;
    const id = source.memberId;
    if (!id || (source.active !== true && source.active !== false)) continue;
    let group = groups.get(id);
    if (!group) {
      group = {memberId:id, label:usageName(source), keys:[], active:false, past:false};
      groups.set(id, group);
    }
    if (source.active) {
      group.active = true;
      group.label = usageName(source);
    } else group.past = true;
    group.keys.push({maskedKey:source.maskedKey, active:source.active, [field]:usage});
  }
  for (const group of groups.values()) {
    if (group.active && group.past) group.history = 'some';
    if (group.keys.length === 1) {
      group[field] = group.keys[0][field];
      continue;
    }
    let requests = 0, successes = 0, micros = 0, excluded = 0;
    let rates = true, complete = true, known = false, mixed = false;
    const recorded = usageMoney(group.keys[0][field]).recorded;
    for (const item of group.keys) {
      const value = item[field];
      const m = usageMoney(value);
      if (m.recorded !== recorded) mixed = true;
      if (m.amount !== null) {
        known = true;
        micros += Math.round(m.amount * 1e6);
      }
      excluded += m.excluded;
      complete &&= m.complete;
      requests += value.requests;
      if (Number.isInteger(value.successes)) successes += value.successes;
      else if (Number.isInteger(value.failures)) successes += value.requests - value.failures;
      else rates = false;
    }
    group[field] = {requests, successRate:rates ? Math.round(successes * 1000 / requests) / 10 : null,
      money:{available:known && !mixed && Number.isSafeInteger(micros), currency:'USD',
        basis:recorded ? 'billing-recorded-cost' : 'current-reference-estimate',
        amountUsd:micros / 1e6, complete, excludedRequests:excluded}};
  }
  return [...groups.values()];
}

// Only materialize missing active keys for the model actually on screen.
// A zero template is sent only with a complete, in-scope key directory.
function usageRows(usage, directory) {
  const items = usage.items || [];
  const day = usage.items24h || items;
  const threeDays = usage.items72h || items;
  if (usage.byMember) {
    const source = directory ? new Map() : null;
    if (source) for (const item of directory.items || []) source.set(item.keyId,item);
    return [memberUsageRows(day, 'usage24h', source), memberUsageRows(threeDays, 'usage72h', source)];
  }
  if (!directory?.modelIdle || items.length === usage.totalItems) return [day, threeDays];
  const present = new Set(items.map(row => row.keyId));
  const idle = directory.items
    .filter(row => row.active === true && !present.has(row.keyId))
    .map(row => ({ ...row, ...directory.modelIdle }));
  return [day.concat(idle), threeDays.concat(idle)];
}

// Keep only scroll positions and the disclosure state when leaving the ranking.
// Switching pools can rebuild it from the current snapshot without another fetch.
function releaseUsagePanel(id) {
  const choice = usageModels.get(String(id));
  if (choice) choice.pendingRank = null;
  const card = document.getElementById('pool-' + id);
  const panel = card?.querySelector('[data-pool-content="usage"]');
  if (!panel?.firstElementChild) return;
  usagePositions.set(id, {
    scroll: [...panel.querySelectorAll('.usage-column-list')].map(list => list.scrollTop),
    open: !!panel.querySelector('.usage-explainer[open]')
  });
  deferredUsageScopeId = null;
  panel.replaceChildren();
  lastMarkup.delete(card);
}

function showUsagePanel(id) {
  const card = document.getElementById('pool-' + id);
  const panel = card?.querySelector('[data-pool-content="usage"]');
  if (!panel || panel.firstElementChild) return;
  const stack = poolById(id);
  if (!stack || stack.unavailable) return;
  lastMarkup.delete(card);
  panel.innerHTML = renderKeyUsage(stack);
  applyUsagePeriods(panel);
  const saved = usagePositions.get(id);
  if (saved?.open) panel.querySelector('details')?.setAttribute('open', '');
  if (saved) panel.querySelectorAll('.usage-column-list').forEach((list, i) => { list.scrollTop = saved.scroll[i] || 0; });
}

function renderKeyUsage(stack) {
  if (deckOptions.standalone && deckPool(stack.id)?.ledger === false) {
    return `<div class="usage-not-connected"><strong>${deckT("尚未接入 Billing 账本")}</strong>
      <p>${deckT("接入后可查看近 24 和 72 小时的请求、费用和模型用量。")}</p></div>`;
  }
  const filter = modelFilterState(stack);
  const modelUsage = filter.model;
  const usage = modelUsage || stack.keyUsage || {};
  const recorded = (deckOptions.standalone && deckPool(stack.id)?.ledger) ||
    usageMoney(usage.usage24h).recorded || usageMoney(usage.usage72h).recorded
    || stack.keyUsage?.moneySource === 'billing-recorded-cost';
  const moneySource = stack.keyUsage?.moneySourceLabel
    ? deckT("金额明细：{0}。", stack.keyUsage.moneySourceLabel) : '';
  const head = `<div class="key-usage-head"><strong>${recorded ? deckT("成员记账金额") : deckT("成员参考金额")}</strong>${usageTabs(stack.id)}</div>${usageModelFilter(stack,filter)}`;
  if (filter.waiting && filter.available) {
    return `<div class="key-usage empty-usage" id="key-usage-${encodeURIComponent(stack.id)}" data-usage-scope="${escapeHtml(stack.id)}">${head}</div>`;
  }
  if (usage.available === false || usage.ok === false || (usage.available !== true && usage.ok !== true)) {
    return `<div class="key-usage empty-usage" id="key-usage-${encodeURIComponent(stack.id)}" data-usage-scope="${escapeHtml(stack.id)}">${head}<p class="usage-empty-message data-unavailable">${deckT("{0} · 暂不显示合计", escapeHtml(usage.error || deckT("用量尚未确认，请等待下次同步。")))}</p></div>`;
  }
  const windows = usageRows(usage, modelUsage && stack.keyUsage);
  const [items24h, items72h] = windows;
  // The visible page mounts just after rendering. Hand it the same grouped
  // rows once, without retaining previous snapshots or other model filters.
  if (usage.byMember && (items24h.length > directoryPageSize || items72h.length > directoryPageSize)) {
    pendingUsageRows.set(stack, {usage, windows});
    queueMicrotask(() => pendingUsageRows.delete(stack));
  }
  const coverage = recorded ? billingCoverageText(usage.billingCoverage || stack.keyUsage?.billingCoverage) : '';
  return `<div class="key-usage" id="key-usage-${encodeURIComponent(stack.id)}" data-usage-scope="${escapeHtml(stack.id)}">
    ${head}
    <details class="deck-notes usage-explainer" data-detail-id="money-${escapeHtml(stack.id)}">
      <summary>${deckT("计费与统计说明{0}", controlIcon('chevron-down'))}</summary>
      <p class="usage-money-note">${deckT("按本池成员汇总，展开可查看各把 Key。未归属用量只计入合计。")}</p>
      <p class="usage-money-note">${recorded ? deckT("USD · Billing 已记账金额；预算使用同一账本，按各 Key 的预算周期统计。") : deckT("USD · 按当前模型价格估算，非实际扣费；{0}部分估算表示部分请求缺少逐请求明细，金额仅含可可靠计价部分，预算按插件周期另行记账。", escapeHtml(moneySource))}</p></details>${coverage ? ` <span data-billing-coverage>${escapeHtml(coverage)}</span>` : ''}
    <div class="usage-window-columns">
      ${renderUsageWindowColumn(items24h, 'usage24h', deckT("近 24h"), usage.usage24h, '', !!modelUsage)}
      ${renderUsageWindowColumn(items72h, 'usage72h', deckT("近 72h"), usage.usage72h, 'is-72h', !!modelUsage)}
    </div>
  </div>`;
}

function streamTimingMarkup(report, selection) {
  if (!report?.available) {
    return report?.reason === 'busy' ? deckT("统计繁忙，请稍后重试。") :
      report?.reason === 'schema' ? deckT("当前 Billing 账本不支持耗时统计。") : deckT("耗时数据暂不可用。");
  }
  const row = selection ? report.models.find(item => item.model === (selection.model ?? '')) : report.total;
  const cap = report.limited ? deckT("仅统计最近 {0} 条记录，最早一条在 {1}。", fmtNumber(report.total.requests), fmtTs(report.earliest)) : '';
  const stamp = deckT("按 Billing 入账时间，截至 {0}", fmtTs(report.end));
  const coverage = `<p>${stamp}</p>${cap ? `<p class="data-unavailable">${cap}</p>` : ''}`;
  if (!row?.requests) return `<strong>${deckT("样本内没有匹配的记录")}</strong>${coverage}`;
  const metric = (label, group) => `<tr><th scope="row">${label}</th>
    <td>${fmtNumber(group.n)} / ${fmtNumber(row.streams)}</td>
    <td>${group.n ? fmtNumber(group.p50) : '—'}</td><td>${group.n ? fmtNumber(group.p95) : '—'}</td></tr>`;
  const missing = row.streams - row.first.n - row.zero;
  const excluded = [row.zero && deckT("首字为零 {0}", fmtNumber(row.zero)),
    missing && deckT("首字缺失或无效 {0}", fmtNumber(missing)),
    row.duration.n < row.streams && deckT("完成耗时缺失或无效 {0}", fmtNumber(row.streams - row.duration.n))
  ].filter(Boolean);
  return `<strong>${deckT("成功流式请求 {0} / {1}", fmtNumber(row.streams), fmtNumber(row.requests))}</strong>
    <p>${deckT("成功非流式 {0} · 失败 {1} · 未知 {2}", fmtNumber(row.nonStream), fmtNumber(row.failed), fmtNumber(row.unknown))}</p>
    ${row.streams ? `<table><thead><tr><th scope="col">${deckT("耗时 (ms)")}</th>
      <th scope="col">${deckT("有效样本")}</th><th scope="col">P50</th><th scope="col">P95</th></tr></thead>
      <tbody>${metric(deckT("首字"), row.first)}${metric(deckT("完成"), row.duration)}</tbody></table>
      <p>${deckT("仅统计服务端正值。按从小到大排列，P50 和 P95 取第 50% 和 95% 位，序号向上取整。")}</p>
      ${excluded.length ? `<p>${deckT("已排除 · {0}", excluded.join(' · '))}</p>` : ''}`
      : `<p>${deckT("没有成功的流式请求")}</p>`}
    ${coverage}`;
}

async function showStreamTiming(button) {
  const pool = button.closest('[data-usage-scope]')?.dataset.usageScope;
  const stack = poolById(pool);
  if (!stack || pool !== workspacePool || workspaceView !== 'usage') return;
  const filter = modelFilterState(stack);
  if (filter.waiting || !filter.available) return;
  const epoch = managementAccessEpoch;
  const hours = usagePeriods.get(pool) === 'usage72h' ? 72 : 24;
  const period = hours === 72 ? deckT("近 72 小时") : deckT("近 24 小时");
  openModal(deckT("流式耗时"), [stack.name, filter.label, period].join(' · '),
    `<div data-stream-timing role="status">${deckT("正在读取耗时…")}</div>`);
  const panel = els.modalBody.querySelector('[data-stream-timing]');
  if (!panel) return;
  let markup;
  try {
    const {ok, data} = await fetchWithTimeout(`${apiBase}/latency?pool=${encodeURIComponent(pool)}&hours=${hours}`, {cache:'no-store'});
    if (ok && data?.ok && String(data.pool) === pool && (!data.latency?.available || data.latency.hours === hours)) {
      markup = streamTimingMarkup(data.latency, filter.model);
    }
  } catch { /* Never display a raw error from the source. */ }
  if (panel.isConnected && epoch === managementAccessEpoch && !managementAccessBlocked &&
      workspaceView === 'usage' && pool === workspacePool) {
    panel.innerHTML = markup || deckT("耗时数据暂不可用。");
  }
}

// A status update can reorder cards or remove an account. Never transfer
// keyboard focus to whichever action happens to occupy the old position.
function rememberFocus(previous) {
  const cardId = previous?.closest('.stack-row')?.id;
  const detailId = previous?.closest('[data-detail-id]')?.dataset.detailId;
  const memberId = previous?.closest('[data-member-row]')?.dataset.memberRow;
  return () => {
    if (previous?.isConnected) return previous;
    let root;
    if (memberId && workspaceView === 'members') {
      root = [...document.querySelectorAll('#peerMembers [data-member-row]')].find(
        node => node.dataset.memberRow === memberId);
      if (!root) return document.getElementById('peerSearch');
    } else {
      if (!cardId || previous.matches('[data-usage-model]')) return null;
      const card = document.getElementById(cardId);
      if (!card || card.hidden || !els.stackList.contains(card)) return null;
      root = detailId ? [...card.querySelectorAll('[data-detail-id]')].find(
        node => node.dataset.detailId === detailId) : card;
      if (!root) return null;
    }
    const fields = Object.keys(previous.dataset);
    if (fields.length) {
      const matches = [...root.querySelectorAll(previous.localName)].filter(node =>
        fields.length === Object.keys(node.dataset).length &&
        fields.every(key => node.dataset[key] === previous.dataset[key]));
      if (matches.length === 1) return matches[0];
    }
    return memberId || detailId ? root.querySelector(':scope > summary') : null;
  };
}

// Skip closed disclosure contents but keep each heading in the Tab order.
// A model catalog can have hundreds of buttons. Only inspect as far as the edge.
function modalTabStop(root, fromEnd = false) {
  const nodes = root.querySelectorAll('button,input,select,textarea,a[href],details > summary,[tabindex="0"]');
  for (let i = fromEnd ? nodes.length - 1 : 0; nodes[i]; i += fromEnd ? -1 : 1) {
    const node = nodes[i];
    if (node.matches(':disabled,[tabindex="-1"]') || node.closest('[hidden],[inert]')) continue;
    const parent = node.matches('summary') ? node.parentElement.parentElement : node;
    if (parent?.closest('details:not([open])')) continue;
    if (node.getClientRects().length && getComputedStyle(node).visibility === 'visible') return node;
  }
}

function containModalTab(event) {
  const root = els.modalBackdrop;
  const edge = modalTabStop(root, !event.shiftKey);
  const active = document.activeElement;
  // “Show more” can focus a read-only record *after* the last Tab stop.
  if (edge && root.contains(active) && active !== edge) {
    const beyond = event.shiftKey ? Node.DOCUMENT_POSITION_PRECEDING : Node.DOCUMENT_POSITION_FOLLOWING;
    if (!(edge.compareDocumentPosition(active) & beyond)) return;
  }
  event.preventDefault();
  (edge ? modalTabStop(root, event.shiftKey) : root.querySelector('[role="dialog"]')).focus();
}

function openModal(title, subtitle, html, pool) {
  if (managementAccessBlocked) return;
  endCodexLogin();
  if (typeof clearSensitiveMemberData === 'function') clearSensitiveMemberData();
  if (!els.modalBackdrop.classList.contains('open')) {
    modalReturnFocus = rememberFocus(document.activeElement);
    modalStatusRevision = statusRevision;
  }
  const target = pool ?? (['pools', 'usage', 'upstream'].includes(workspaceView) ? workspacePool : currentKeyPool);
  els.modalTitle.textContent = title || deckT("Key 管理");
  els.modalSubtitle.textContent = subtitle || '';
  els.modalBody.innerHTML = html || '';
  modalPoolSlug = scopedPoolSlug || (!els.modalBody.querySelector('#keyCreatePool') && poolSlugById[target]) || '';
  els.modalBody.scrollTop = 0;
  els.modalBackdrop.classList.add('open');
  els.modalBackdrop.setAttribute('aria-hidden', 'false');
  document.querySelector('.shell').inert = true;
  document.body.classList.add('modal-open');
  requestAnimationFrame(() => {
    // Do not move the cursor back after the user has chosen a field.
    if (!els.modalBackdrop.classList.contains('open') || els.modalBody.contains(document.activeElement)) return;
    const field = modalTabStop(els.modalBody);
    (field || (els.modalClose.disabled ? els.modalBackdrop.querySelector('[role="dialog"]') : els.modalClose)).focus({preventScroll:true});
  });
}

function closeModal() {
  if (modalMutationPending) return;
  endCodexLogin();
  if (typeof clearSensitiveMemberData === 'function') clearSensitiveMemberData();
  if (successfulKeyRequest) { forgetKeyOperation(successfulKeyRequest); successfulKeyRequest = null; }
  keyRequestId += 1;
  els.modalBackdrop.classList.remove('open');
  els.modalBackdrop.setAttribute('aria-hidden', 'true');
  els.modalBody.innerHTML = '';
  currentKeyPool = null;
  currentBudgetKey = null;
  document.querySelector('.shell').inert = false;
  document.body.classList.remove('modal-open');
  // The member list defers directory reconciliation while an editor owns the form.
  if (workspaceView === 'members' && !managementAccessBlocked) {
    if (modalStatusRevision !== statusRevision) window.refreshMemberUsage?.();
    window.resumeMemberLimits?.();
  }
  const target = modalReturnFocus?.();
  modalReturnFocus = null;
  (target || els.refreshBtn).focus();
}

function poolById(poolId) {
  return (lastPayload?.cliproxyStacks || []).find(stack => stack.id === String(poolId));
}

function memberFullname(member) {
  return member?.generatedName === true ? deckT("未命名") : member?.fullname || '';
}

function memberDisplayName(member) {
  return String(member?.alias || member?.identity || '').trim().toLocaleUpperCase();
}

// Add the shortest distinguishing hint only when visible labels collide.
function duplicateHints(rows, label, hint) {
  const groups = new Map(), result = new Map();
  for (const row of rows) {
    const name = label(row);
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(row);
  }
  for (const group of groups.values()) {
    if (group.length < 2) continue;
    if (group[0].sourcePool && new Set(group.map(row=>row.sourcePool)).size === group.length) {
      for (const row of group) result.set(row,row.sourcePool);
      continue;
    }
    for (let length = 6; length <= 32; length += 2) {
      const tags = group.map(row => hint(row, length));
      if (length < 32 && new Set(tags).size < group.length) continue;
      group.forEach((row, i) => result.set(row, tags[i]));
      break;
    }
  }
  return result;
}

function memberHints(rows) {
  return duplicateHints(rows, row => `${memberDisplayName(row)}\0${memberFullname(row)}`,
    (row, n) => [row.sourcePool, (row.memberId || row.keyId || '').slice(-n)].filter(Boolean).join(' · '));
}

function memberChoiceOptions(members, selected = '') {
  const hints = memberHints(members || []);
  return `<option value="">${deckT("请选择成员")}</option><option value="new"` + (selected === 'new' ? ' selected' : '') + `>${deckT("新建成员")}</option>` +
    (members || []).map(member => {
      const label = [memberDisplayName(member), memberFullname(member), hints.get(member)].filter(Boolean).join(' · ');
      return `<option value="${escapeHtml(member.memberId)}"${member.memberId === selected ? ' selected' : ''}>${escapeHtml(label)}</option>`;
    }).join('');
}

function bindMemberSelection(form, members) {
  form.memberChoices = members || [];
  const choice = form.elements.memberChoice;
  const update = () => {
    const creating = choice.value === 'new';
    form.classList.toggle('select-existing', !creating);
    for (const input of [form.elements.alias,form.elements.fullname]) {
      input.disabled = !creating;
      input.closest('label').hidden = !creating;
    }
    const prior = choice.value && choice.value !== 'new';
    const override = form.querySelector('.issue-override');
    if (override) override.hidden = !!prior;
    const note = form.querySelector('[data-reissue]');
    if (note) note.hidden = !prior;
    form.querySelector('button[type=submit]').disabled = !choice.value;
  };
  choice.addEventListener('change', update);
  update();
}

function validMemberFields(form) {
  for (const field of [form.elements.alias,form.elements.fullname]) {
    if (field.readOnly) continue;
    const value = field.value.trim();
    if (!value && field === form.elements.fullname && form.defaultFullname) continue;
    let warning = '';
    if (!value) warning = deckT("请填写有效内容，不能只输入空格。");
    else if (deckOptions.standalone && /(?! )[\p{C}\p{Z}]/u.test(value))
      warning = deckT("含有不可见字符，请删除或改用普通空格。");
    else if (deckOptions.managed && field === form.elements.fullname && /^full\s*name\s*:/i.test(value))
      warning = deckT("请直接填写姓名，去掉 Full name 前缀。");
    if (!warning) continue;
    field.setCustomValidity(warning);
    field.reportValidity();
    field.setCustomValidity('');
    return false;
  }
  return true;
}

function memberFormSelection(form) {
  const choice = form.elements.memberChoice.value;
  if (choice !== 'new') {
    const selected = form.memberChoices?.find(item => item.memberId === choice);
    if (!selected) return null;
    return {memberMode:'existing', memberId:choice, alias:selected.alias, fullname:selected.fullname};
  }
  if (!validMemberFields(form)) return null;
  const alias = form.elements.alias.value.trim();
  return {memberMode:'new', alias, fullname:form.elements.fullname.value.trim()};
}


function canSetTemplate(pool) {
  return keyIssuingEnabled(pool) && deckAllows('template') && hasLimitGrant() && deckFeature('billing') &&
    (!deckOptions.standalone || deckPool(pool)?.limits === true);
}

function mayOverrideIssue(pool) {
  return mayIssueKey(pool) && hasLimitGrant() && deckFeature('billing') &&
    (!deckOptions.standalone || deckPool(pool)?.limits === true);
}

function issuanceSummary(policy) {
  const parts = [];
  if (deckAllows('limits')) parts.push(policy.amount
    ? `${usd(policy.amount)} / ${budgetPeriodLabels[policy.period]} · ${deckBudgetCycle.summary(policy)}` : deckT("预算不限"));
  if (deckAllows('concurrency')) parts.push(policy.concurrency ? deckT("并发 {0}", policy.concurrency) : deckT("并发不限"));
  return parts.join(' · ');
}

function validKeyVersion(version) {
  return typeof version === 'string' && /^[a-f0-9]{64}$/.test(version);
}

function validTemplateReply(pool, data) {
  return data?.ok === true && data.pool === String(pool) && !data.error &&
    (data.success === undefined || data.success === true) && validKeyVersion(data.templateVersion) &&
    data.template && typeof data.template === 'object' && !Array.isArray(data.template) &&
    Object.keys(data.template).every(field=>field === 'concurrency' ? deckAllows('concurrency') :
      ['amount','period','cycleAnchor'].includes(field) && deckAllows('limits'));
}

async function readIssueTemplate(pool, expected) {
  const {status, data} = await fetchWithTimeout(`${apiBase}/keys/template?pool=${encodeURIComponent(pool)}`, {cache:'no-store'},8000);
  const rule = data?.template;
  if (status !== 200 || !validTemplateReply(pool,data) ||
      (expected && expected !== data.templateVersion) ||
      (deckAllows('concurrency') ? !validConcurrency(rule?.concurrency) : 'concurrency' in rule) ||
      (deckAllows('limits') !== ('amount' in rule && 'period' in rule)) ||
      ('cycleAnchor' in rule && (!rule.amount || !deckBudgetCycle.valid(rule.cycleAnchor))) ||
      (deckAllows('limits') && !(rule.amount === null && rule.period === null || (typeof rule.amount === 'string' && /^\d{1,7}\.\d{2}$/.test(rule.amount)
        && Number(rule.amount) > 0 && Number(rule.amount) <= 1000000 &&
        typeof rule.period === 'string' && Object.hasOwn(budgetPeriodLabels,rule.period))))) {
    throw new Error(deckT("发放模板已变化或暂不可读，请重新打开。"));
  }
  return data;
}

function issuanceFields(policy) {
  const amount = deckAllows('limits'), parallel = deckAllows('concurrency');
  const unlimited = amount && parallel && deckAllows('unlimitedBudget') && deckAllows('unlimitedConcurrency');
  return `<div class="issue-limits">
    ${amount ? `<label><span>${deckT("预算（USD）")}</span><input name="issueAmount" type="text" inputmode="decimal" maxlength="10" autocomplete="off" value="${escapeHtml(policy.amount || '')}" placeholder="${deckAllows('unlimitedBudget') ? deckT("不限") : deckT("例如 10.00")}"></label>
    <label><span>${deckT("预算周期")}</span><select name="issuePeriod">
      ${Object.entries(budgetPeriodLabels).map(([period,label]) => `<option value="${period}"${policy.period === period ? ' selected' : ''}>${label}</option>`).join('')}
    </select></label>` : ''}
    ${parallel ? `<label><span>${deckT("并发上限")}</span><input name="issueSlots" type="text" inputmode="numeric" maxlength="5" autocomplete="off" value="${policy.concurrency || ''}" placeholder="${deckAllows('unlimitedConcurrency') ? deckT("不限") : '1–10000'}"></label>` : ''}
    ${amount ? deckBudgetCycle.fields(policy) : ''}
    ${unlimited ? `<small>${deckT("留空表示不限。")}</small>
    <button type="button" class="btn btn-ghost btn-sm" data-unlimit>${deckT("全部不限")}</button>` : ''}
  </div>`;
}

function bindIssueFields(form, policy) {
  const {issueAmount,issueSlots,issuePeriod} = form.elements;
  form.template = policy;
  const update = () => {
    if (issueAmount) {
      issuePeriod.disabled = !issueAmount.value.trim() || (policy.cycleAnchor && !deckAllows('budgetCycle'));
      deckBudgetCycle.sync(form,!!issueAmount.value.trim(),issuePeriod.value);
    }
    for (const field of [issueAmount,issueSlots]) field?.setCustomValidity('');
    const summary = form.querySelector('[data-issue-summary]');
    if (summary) {
      const current = readIssueFields(form,false);
      summary.textContent = current ? issuanceSummary(current) : deckT("请检查输入");
    }
  };
  const unlimit = form.querySelector('[data-unlimit]');
  if (unlimit) unlimit.onclick = () => {
    issueAmount.value = issueSlots.value = '';
    update();
  };
  form.querySelector('.issue-limits').addEventListener('input',update);
  update();
}

function readIssueFields(form, report = true) {
  const {issueAmount,issueSlots,issuePeriod} = form.elements;
  const amount = issueAmount?.value.trim(), slots = issueSlots?.value.trim();
  if (report && form.querySelector('.issue-override')) form.querySelector('.issue-override').open = true;
  if (issueAmount && ((!amount && !deckAllows('unlimitedBudget')) ||
      (amount && (!/^(?:0|[1-9]\d{0,6})(?:\.\d{1,2})?$/.test(amount) || !(Number(amount)>0 && Number(amount)<=1000000))))) {
    if (report) {
      issueAmount.setCustomValidity(deckT("请输入 0.01 至 1000000 的金额，最多两位小数。"));
      issueAmount.reportValidity();
    }
    return null;
  }
  if (issueSlots && ((!Number(slots) && !deckAllows('unlimitedConcurrency')) ||
      (slots && (!/^\d+$/.test(slots) || !validConcurrency(Number(slots)))))) {
    if (report) {
      issueSlots.setCustomValidity(deckAllows('unlimitedConcurrency') ? deckT("请输入 0 至 10000 的整数，0 表示不限。") : deckT("请输入 1 至 10000 的整数。"));
      issueSlots.reportValidity();
    }
    return null;
  }
  const cycle = amount ? deckBudgetCycle.read(form,issuePeriod.value,report) : {};
  if (!cycle) return null;
  const result = {};
  if (issueAmount) {
    result.amount = amount ? Number(amount).toFixed(2) : null;
    result.period = amount ? issuePeriod.value : null;
    if (cycle.cycleAnchor) result.cycleAnchor = cycle.cycleAnchor;
    else if (form.template?.cycleAnchor) result.cycleAnchor = null;
  }
  if (issueSlots) result.concurrency = Number(slots);
  return result;
}

function sameIssuePolicy(left, right) {
  return left.amount === right.amount && left.concurrency === right.concurrency && deckBudgetCycle.same(left,right);
}

async function editIssueTemplate(pool) {
  if (modalMutationPending || managementAccessBlocked || !canSetTemplate(pool) ||
      memberKeyDirectory.get(poolSlugById[pool])?.writePending) return;
  const title = deckT("发放模板"), target = poolById(pool);
  if (!target || selectedMemberPool() !== target.publicSlug) return;
  const read = ++keyRequestId, epoch = managementAccessEpoch;
  const current = () => !managementAccessBlocked && epoch === managementAccessEpoch &&
    read === keyRequestId && selectedMemberPool() === target.publicSlug &&
    els.modalBackdrop.classList.contains('open') && canSetTemplate(pool);
  openModal(title,target.name,`<p>${deckT("加载中…")}</p>`);
  try {
    const data = await readIssueTemplate(pool);
    if (!current()) return;
    openModal(title,target.name,`<form class="key-form issue-template" id="issueTemplateForm">
      <p>${deckT("模板只用于本池首次发放。设置有限预算和并发后，日常管理员可按模板发放。")}</p>
      ${issuanceFields(data.template)}
      <button type="submit" class="btn btn-primary">${deckT("保存模板")}</button>
    </form>`);
    const form = document.getElementById('issueTemplateForm');
    bindIssueFields(form,data.template);
    form.onsubmit = async event => {
      event.preventDefault();
      if (!current() || modalMutationPending) return;
      const template = readIssueFields(form);
      if (!template) return;
      if (sameIssuePolicy(data.template,template)) { closeModal(); return; }
      if (!window.confirm(deckT("更新 {0} 的发放模板？\n{1} → {2}",target.name,issuanceSummary(data.template),issuanceSummary(template)))) return;
      modalMutationPending = els.modalClose.disabled = true;
      for (const field of form.elements) field.disabled = true;
      let savedVersion = '', rejected = false, unsupported = false;
      try {
        const res = await fetchWithTimeout(`${apiBase}/keys/template`,{method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify({pool:String(pool),requestId:newRequestId(),templateVersion:data.templateVersion,template})},12000);
        const saved = res.data;
        if (res.status === 200 && validTemplateReply(pool,saved) && saved.templateVersion !== data.templateVersion &&
            sameIssuePolicy(template,saved.template)) savedVersion = saved.templateVersion;
        rejected = [400,403,409].includes(res.status);
        unsupported = res.status === 409 && saved?.code === 'billing-cycle';
      } catch { /* Read the current policy before a new edit. */ }
      finally { modalMutationPending = els.modalClose.disabled = false; }
      if (!current()) return;
      if (savedVersion) {
        window.rememberIssueTemplate?.(pool,data.templateVersion,savedVersion);
        openModal(title,target.name,`<p>${deckT("模板已保存，现有 Key 未更改。")}</p>`);
      } else {
        const feedback = unsupported ? deckT("美元预算需要 Billing 1.4.13 或更高版本。")
          : rejected ? deckT("模板未保存，请重新读取。") : deckT("保存结果待核实，请先查看当前模板，勿重复提交。");
        openModal(title,target.name,`<p>${escapeHtml(feedback)}</p>
          <button class="btn btn-ghost" data-read-template>${deckT("重新读取")}</button>`);
        els.modalBody.querySelector('[data-read-template]').onclick = () => void editIssueTemplate(pool);
      }
    };
  } catch (err) {
    if (current()) openModal(title,target.name,`<p class="form-feedback warn">${escapeHtml(err.message)}</p>`);
  }
}

function memberChoiceFields(stack, members, selected) {
  return `${members.length ? `<label class="member-choice"><span>${deckT("成员")}</span><select name="memberChoice" required>${memberChoiceOptions(members,selected)}</select></label>`
    : '<input type="hidden" name="memberChoice" value="new">'}
    <label><span>${aliasLabel(stack.id)}</span><input name="alias" class="fullname-alias-input" autocomplete="off" maxlength="48" required /></label>
    <label><span>${deckT("姓名（仅管理端）")}</span><input name="fullname" autocomplete="off" maxlength="${deckOptions.standalone ? 48 : 160}" required /></label>`;
}

function mayRestoreMemberLink(pool) {
  return mayIssueKey(pool) && deckAllows('revoke') && deckFeature('billing') &&
    (!deckOptions.standalone || deckPool(pool)?.billing === true);
}

function renderKeyManager(stack, members, selection, data, rule) {
  currentBudgetKey = null;
  const allowNew = data.canIssueFromTemplate === true || (rule && deckAllows('limits') && deckAllows('concurrency')) ||
    (deckAllows('unlimitedBudget') && deckAllows('unlimitedConcurrency') && deckAllows('limits') && deckAllows('concurrency'));
  if (!allowNew && !members.length) {
    openModal(deckT("新建 CPA Key"),stack.name,`<p>${deckT("请先让有权管理员保存可用于发放的模板。")}</p>`);
    return;
  }
  const fields = `<form class="key-form" id="keyCreateForm">
      ${memberChoiceFields(stack,members,selection.memberId)}
      ${members.length ? `<small data-reissue hidden>${deckT("重新发放会沿用原限制。无法确认用量和并发连续时将停止。")}</small>` : ''}
      ${allowNew && rule ? `<details class="issue-override" ${data.canIssueFromTemplate ? '' : 'open'}><summary>${deckT("本次限制")} <span data-issue-summary></span></summary>
        ${issuanceFields(rule)}</details>` : allowNew ? `<small class="issue-default">${deckT("按本池发放设置生成，每把 Key 独立计算。")}</small>` : ''}
      <button class="btn btn-primary" type="submit">${controlContent('plus',deckT("生成 CPA Key"))}</button>
    </form>`;
  openModal(deckT("新建 CPA Key"),stack.name,`<div class="key-manager">${fields}</div>`);
  const form = document.getElementById('keyCreateForm');
  form.issuePool = String(stack.id);
  form.configVersion = data.configVersion;
  form.templateVersion = data.templateVersion;
  if (!allowNew) form.querySelector('option[value="new"]').remove();
  if (allowNew && rule) bindIssueFields(form,rule);
  bindMemberSelection(form,members);
}

async function openMemberLink(key, directory) {
  const pool = directory.pool, stack = poolById(pool);
  if (!stack || deckOptions.demo || !key.unlinked || !key.canLinkMember || modalMutationPending ||
      !deckFeature('members') || !deckAllows('linkMember') || !keyWritesReady(directory)) return;
  const read = ++keyRequestId, context = memberScope()?.context;
  const current = () => read === keyRequestId && context && context === memberScope()?.context &&
    els.modalBackdrop.classList.contains('open') && deckAllows('linkMember');
  const title = deckT("绑定成员");
  openModal(title,stack.name,`<p>${deckT("加载中…")}</p>`);
  try {
    const data = await readIssueDirectory(pool,current,true);
    if (!current()) return;
    if (!data || data.configVersion !== directory.configVersion) throw new Error(deckT("成员或 Key 列表已变化，请重新读取并核对。"));
    openModal(title,stack.name,`<form class="key-form" id="linkMemberForm">
      <p>${deckT("将 {0} 绑定到本池成员，保留原 Key 和账单。",escapeHtml(key.maskedKey))}</p>
      <p>${deckT("同名成员请添加区分标识，其他号池的档案不会合并。")}</p>
      ${memberChoiceFields(stack,data.members,'new')}
      <button class="btn btn-primary" type="submit">${deckT("绑定成员")}</button>
    </form>`);
    const form = document.getElementById('linkMemberForm');
    bindMemberSelection(form,data.members);
    form.onsubmit = async event => {
      event.preventDefault();
      if (!current() || modalMutationPending) return;
      const member = memberFormSelection(form);
      if (!member || (member.memberMode === 'existing' && !mayRestoreMemberLink(pool))) return;
      const requestId = newRequestId();
      if (!requestId) return;
      modalMutationPending = els.modalClose.disabled = true;
      let message = deckT("绑定结果待核实。请刷新列表，勿重复提交。");
      try {
        const response = await fetchWithTimeout(`${apiBase}/members/link`, {method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({pool,requestId,keyId:key.id,configVersion:directory.configVersion,...member})},12000);
        const saved = response.data;
        if (response.status === 200 && saved?.ok === true && saved.pool === pool && saved.requestId === requestId &&
            validMemberId(saved.memberId) && (!member.memberId || saved.memberId === member.memberId)) message = deckT("已绑定本池成员。");
        else if ([400,403,409].includes(response.status)) {
          if (saved?.code === 'alias-in-use') message = deckT("姓名或公开简称已占用，请加上区分标识或选择已有成员。");
          else if (saved?.code === 'member-key') message = deckT("该成员在本池已有 Key，请先核对现有分配。");
          else if (saved?.code === 'continuity') message = deckT("无法确认换发后保留已用额度及并发限制，本次未写入。需要停用时可单独撤销。");
          else message = deckT("成员资料或权限已变化，请刷新后再试。");
        }
      } catch {} finally { modalMutationPending = els.modalClose.disabled = false; }
      if (!current()) return;
      openModal(title,stack.name,`<p>${escapeHtml(message)}</p>`);
      window.invalidateKeyDirectory(pool);
    };
  } catch (error) {
    if (current()) openModal(title,stack.name,`<p>${escapeHtml(error.message)}</p>`);
  }
}

const budgetPeriodLabels = { daily: deckT("24 小时"), weekly: deckT("7 天"), monthly: deckT("30 天") };
const budgetStateLabels = { unlimited: deckT("未设预算"), active: deckT("预算生效"), exhausted: deckT("预算已用尽"), unavailable: deckT("暂不可读"), unmanaged: deckT("由其他方式管理"), syncing: deckT("待同步至 Billing") };

const budgetFormat = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function usd(value) {
  if (typeof value !== 'string' || !/^-?\d+(?:\.\d+)?$/.test(value)) return '—';
  // Test the decimal string before binary conversion can round it to zero or a cent.
  if (/^0+\.00\d*[1-9]/.test(value)) return '< $0.01';
  const amount = Number(value);
  if (!Number.isFinite(amount)) return '—';
  return `$${budgetFormat.format(amount || 0)}`;
}

function budgetRecord(pool, keyId) {
  const cached = keyLimitsByPool.get(String(pool));
  const version = memberKeyDirectory.get(poolSlugById[pool])?.configVersion;
  if (version && cached?.data && 'configVersion' in cached.data && cached.data.configVersion !== version) return;
  return cached?.records?.get(keyId);
}

// Recheck on intent, not on every status tick. An open editor retains
// its original policy version until the operator reloads it.
function limitsExpired(pool) {
  const cached = keyLimitsByPool.get(String(pool));
  if (!cached || cached.loading) return true;
  const age = Date.now() - cached.readAt;
  return !(age >= 0 && age < 60000);
}

function keyWritesReady(data) {
  return data?.writePending !== true && validKeyVersion(data?.configVersion);
}

function limitDirectoryIssue(pool) {
  const directory = memberKeyDirectory.get(poolSlugById[pool]);
  const limits = keyLimitsByPool.get(String(pool))?.data;
  if (directory?.writePending || limits?.writePending) {
    return deckT("写入结果待核实，已暂停本池变更，请联系总管理员。");
  }
  if (deckOptions.standalone && !deckPool(pool)?.limits) return '';
  if (!keyWritesReady(directory)) return deckT("无法核对 Key 列表版本，请刷新后再操作。");
  if (limits && 'configVersion' in limits && limits.configVersion !== directory.configVersion) {
    return deckT("成员或 Key 列表已变化，请重新读取并核对。");
  }
  return '';
}

function hasLimitGrant() {
  return deckAllows('limits') || deckAllows('concurrency');
}

function canWriteLimits(pool) {
  return hasLimitGrant() && deckFeature('billing') &&
    (!deckOptions.standalone || deckPool(pool)?.limits === true) && !limitDirectoryIssue(pool);
}

function validConcurrency(value) {
  return Number.isInteger(value) && value >= 0 && value <= 10000;
}

function canEditLimit(pool, record, concurrency = false) {
  return canWriteLimits(pool)
    && deckAllows(concurrency ? 'concurrency' : 'limits')
    && keyLimitsByPool.get(String(pool))?.data?.pluginHealth?.available === true
    && (concurrency || keyLimitsByPool.get(String(pool)).data.pluginHealth.usdBudgets === true)
    && /^[a-f0-9]{64}$/i.test(record?.version || '')
    && (concurrency ? validConcurrency(record.concurrencyLimit)
      : ['unlimited', 'active', 'exhausted'].includes(record.state) ||
        (deckOptions.managed && record.state === 'syncing'));
}

function renderKeyLimitCell(pool, keyId) {
  if (deckOptions.standalone && deckPool(pool)?.billing === false) return `<span>${deckT("未接入 Billing")}</span>`;
  if (memberKeyDirectory.get(poolSlugById[pool])?.stale) return `<span class="data-unavailable">${deckT("限制尚未确认")}</span>`;
  const record = budgetRecord(pool, keyId);
  if (!record) return `<span class="data-unavailable">${keyLimitsByPool.get(pool)?.loading ? deckT("正在读取…") : deckT("限制尚未确认")}</span>`;
  const limit = record.concurrencyLimit;
  const concurrency = validConcurrency(limit) ? (limit ? `${deckT("并发上限")} ` + limit : deckT("并发不限")) : deckT("并发未确认");
  const budget = record.policy?.enabled === true
    ? `${usd(record.policy.amount)} / ${escapeHtml(budgetPeriodLabels[record.policy.period] || deckT("周期未确认"))}`
    : budgetStateLabels[record.state] || deckT("预算未确认");
  const amount = `<strong class="budget-state ${record.state === 'exhausted' ? 'warn' : ''}">${budget}</strong>${
    record.policy?.enabled === true ? `<em>${record.state === 'exhausted' ? deckT("预算已用尽") : `${deckT("剩余")} ` + escapeHtml(usd(record.usage?.remaining))}</em>` : ''
  }`;
  return (deckAllows('limits') ? amount : '') + (deckAllows('concurrency') ? `<span>${concurrency}</span>` : '');
}

function updateKeyLimitsView(pool) {
  if (managementAccessBlocked || !poolById(pool)) return;
  window.updateMemberSummaries?.(pool);
  document.querySelectorAll('[data-key-limit-pool][data-key-limit-cell]').forEach(cell => {
    if (cell.dataset.keyLimitPool === String(pool)) cell.innerHTML = renderKeyLimitCell(pool,cell.dataset.keyLimitCell);
  });
}

function acceptKeyLimits(pool, data) {
  if (managementAccessBlocked || !poolById(pool) || (scopedAdmin && String(pool) !== scopedPoolId)) return;
  if (String(data?.pool) !== String(pool) || !Array.isArray(data.keys)) throw new Error(deckT("使用限制返回范围未通过核对。"));
  if (data.pluginHealth?.available === false) throw new Error(deckT("Billing 暂不可用，请确认插件已启用并就绪后重试。"));
  // The managed API marks the whole report incomplete if a single balance
  // cannot be verified. Only consume individual rows from a healthy plugin.
  const partial = deckOptions.managed && data.pluginHealth?.available === true &&
    data.available === false && data.currency === 'USD' && (!deckAllows('limits') || data.keys.some(row => row?.state === 'unavailable'));
  if (data.ok === false && !partial) throw new Error(deckT("使用限制读取失败"));
  const records = new Map();
  for (const row of data.keys) {
    if (!/^[a-f0-9]{18}$/.test(row?.keyId) || records.has(row.keyId)) {
      throw new Error(deckT("使用限制返回范围未通过核对。"));
    }
    records.set(row.keyId, row);
  }
  keyLimitsRequests.delete(String(pool));
  keyLimitsByPool.set(String(pool),{data,records,readAt:Date.now(),loading:false,error:''});
  if (data.writePending) window.holdKeyDirectory?.(pool);
  updateKeyLimitsView(pool);
}

function loadKeyLimits(pool) {
  pool = String(pool);
  if (!hasLimitGrant() || !poolById(pool) || (scopedAdmin && pool !== scopedPoolId)) return Promise.resolve(null);
  if (keyLimitsRequests.has(pool)) return keyLimitsRequests.get(pool).promise;
  const request = {};
  keyLimitsRequests.set(pool, request);
  keyLimitsByPool.set(pool, { data:null, loading:true, error:'' });
  updateKeyLimitsView(pool);
  request.promise = (async () => {
    try {
      const res = await fetchWithTimeout(`${apiBase}/keys/limits?pool=${encodeURIComponent(pool)}&t=${Date.now()}`, { cache: 'no-store' }, 10000);
      if (keyLimitsRequests.get(pool) !== request) return null;
      if (!res.ok) throw new Error(res.data?.error || `HTTP ${res.status}`);
      acceptKeyLimits(pool, res.data);
      return res.data;
    } catch (err) {
      if (keyLimitsRequests.get(pool) === request && !managementAccessBlocked) {
        keyLimitsByPool.set(pool, { data:null, readAt:Date.now(), loading:false, error:err.message || deckT("使用限制读取失败") });
        updateKeyLimitsView(pool);
      }
      return null;
    } finally {
      if (keyLimitsRequests.get(pool) === request) keyLimitsRequests.delete(pool);
    }
  })();
  return request.promise;
}

function budgetCycleTime(value) {
  return value ? fmtTs(value, deckT("时间待确认")) : '—';
}

function budgetFeedback(message, tone = '') {
  const node = document.getElementById('budgetFeedback');
  if (!node) return;
  node.className = `form-feedback ${tone}`;
  node.textContent = message;
}

function budgetCycleSummary(record, editable) {
  if (record?.state === 'syncing' && editable) return deckT("首次启用预算时会先同步 Key。");
  if (typeof record?.policy?.enabled !== 'boolean' || ['unmanaged', 'unavailable'].includes(record.state)) return deckT("预算周期未确认");
  if (!record.policy.enabled) return deckT("当前未启用预算周期");
  const {periodStart, periodEnd} = record.usage || {};
  if (record.policy.cycleAnchor) return deckBudgetCycle.summary(record.policy);
  if (!periodStart && !periodEnd) return deckT("周期尚未开始 · 首次请求获准后计时");
  return deckT("周期起止：{0} → {1}", budgetCycleTime(periodStart), budgetCycleTime(periodEnd));
}

function budgetNotice(record, editable) {
  if (!record) return deckT("未能读取这个 Key 的预算，请重新读取。");
  if (record.state === 'unmanaged') return deckT("此 Key 的预算由其他方式管理，请联系完整管理员核对。");
  if (editable) return '';
  if (record.state === 'syncing') return deckT("请等待 Billing 同步后重试。");
  return deckT("当前预算服务不可用，确认恢复后才能修改。");
}

function renderBudgetEditor(pool, keyId, message = '', tone = '', concurrency = false) {
  const stack = poolById(pool);
  if (!stack || !hasLimitGrant() || (scopedAdmin && String(pool) !== scopedPoolId)) return;
  currentKeyPool = String(pool);
  currentBudgetKey = keyId;
  const record = budgetRecord(pool, keyId);
  const policy = record?.policy || {};
  const editable = canEditLimit(pool, record);
  const canSetConcurrency = canEditLimit(pool, record, true);
  const readOnly = !canWriteLimits(pool);
  const issue = limitDirectoryIssue(pool) || keyLimitsByPool.get(String(pool))?.error;
  const pending = budgetOperations.find(item => item.payload.pool === String(pool) && item.payload.keyId === keyId);
  if (pending) concurrency = receiptAction(pending) === 'concurrency';
  const showBudget = deckAllows('limits'), showParallel = deckAllows('concurrency');
  concurrency = showParallel && (!showBudget || concurrency);
  const lockBudget = !deckAllows('unlimitedBudget');
  const budgetEnabled = policy.enabled === true || lockBudget;
  const state = budgetStateLabels[record?.state] || deckT("预算尚未确认");
  const cycle = budgetCycleSummary(record, editable);
  const health = keyLimitsByPool.get(String(pool))?.data?.pluginHealth;
  const unavailable = issue || (readOnly && record && record.state !== 'unavailable'
    ? deckT("当前仅可查看，未启用写入。")
    : health?.available && !health.usdBudgets
      ? deckT("美元预算需要 Billing 1.4.13 或更高版本。") : budgetNotice(record, editable));
  const concurrencyNotice = issue || (readOnly
    ? (validConcurrency(record?.concurrencyLimit) ? deckT("并发限制只读 · {0}", record.concurrencyLimit || deckT("不限")) : deckT("未配置并发管理"))
    : deckT("暂时读不到这把 Key 的并发限制，请等待 Billing 同步后重新读取。"));
  const key = memberKeyDirectory.get(poolSlugById[pool])?.keys.find(item => item.id === keyId);
  // A managed limits response binds the label and the version to the same member.
  const name = (deckOptions.managed && record?.label) || (!issue && key && memberDisplayName(key)) || record?.label || deckT("所选 Key");
  const mask = record?.maskedKey || key?.maskedKey;
  openModal(deckT("{0} · 使用限制", stack.name), mask ? `${name} · ${mask}` : name,
    `<div class="budget-editor">
      <div class="limit-toolbar">
        ${workspaceView === 'members' ? '' : `<button class="btn btn-ghost btn-sm" data-budget-back="${escapeHtml(pool)}" type="button">${controlContent('arrow-left', deckT("返回成员与密钥"))}</button>`}
        <div class="usage-periods" role="group" aria-label="${deckT("使用限制类型")}">
          ${showBudget ? `<button type="button" data-limit-view="budget" aria-pressed="${!concurrency}" aria-controls="budgetPanel">${deckT("美元预算")}</button>` : ''}
          ${showParallel ? `<button type="button" data-limit-view="concurrency" aria-pressed="${concurrency}" aria-controls="concurrencyPanel">${deckT("并发限制")}</button>` : ''}
        </div>
      </div>
      ${showBudget ? `<div id="budgetPanel" class="limit-panel" ${concurrency ? 'hidden' : ''}>
      <div class="budget-status-line" ${editable && record?.state === 'unlimited' ? 'hidden' : ''}>
        <strong class="budget-state ${record?.state === 'exhausted' ? 'warn' : ''}">${escapeHtml(state)}</strong>
        ${policy.enabled ? `<span>${deckT("USD · 插件本周期记账")}</span>` : ''}
      </div>
      <div class="budget-summary" aria-label="${deckT("当前预算")}" ${policy.enabled ? '' : 'hidden'}>
        <div><span>${deckT("周期预算")}</span><strong>${usd(policy.amount)}</strong></div>
        <div><span>${deckT("本周期已用")}</span><strong>${escapeHtml(usd(record?.usage?.used))}</strong></div>
        <div><span>${deckT("本周期剩余")}</span><strong>${escapeHtml(usd(record?.usage?.remaining))}</strong></div>
      </div>
      ${policy.enabled || (editable && record?.state === 'syncing') ? `<p class="budget-cycle">${escapeHtml(cycle)}</p>` : ''}
      ${unavailable ? `<div class="budget-unavailable"><p class="data-unavailable">${escapeHtml(unavailable)}</p><button class="btn btn-ghost btn-sm" data-budget-reload="${escapeHtml(keyId)}" type="button">${controlContent('refresh-cw', deckT("重新读取"))}</button></div>` : ''}
      <form id="keyBudgetForm" class="budget-form" novalidate ${editable ? '' : 'hidden'}>
        <fieldset ${!editable || pending ? 'disabled' : ''}>
          <label class="budget-enable" ${lockBudget ? 'hidden' : ''}><input name="enabled" type="checkbox" ${budgetEnabled ? 'checked' : ''} ${lockBudget ? 'disabled' : ''}/><span>${deckT("启用美元预算")}</span></label>
          <div class="budget-fields" ${budgetEnabled ? '' : 'hidden'}>
            <label><span>${deckT("金额（USD）")}</span><input name="amount" type="text" inputmode="decimal" autocomplete="off" maxlength="10" placeholder="${deckT("例如 10.00")}" value="${escapeHtml(policy.amount || '')}" /></label>
            <label><span>${deckT("预算周期")}</span><select name="period" ${policy.enabled && !deckAllows('budgetCycle') ? 'disabled' : ''}>${Object.entries(budgetPeriodLabels).map(([value, label]) => `<option value="${value}" ${policy.period === value ? 'selected' : ''}>${label}</option>`).join('')}</select></label>
            ${deckBudgetCycle.fields(policy)}
          </div>
          <p class="modal-note budget-rule" hidden></p>
          <button class="btn btn-primary" type="submit" ${budgetEnabled ? '' : 'hidden'}>${controlContent('save', deckT("保存预算"))}</button>
        </fieldset>
      </form>
      </div>` : ''}
      ${showParallel ? `<div id="concurrencyPanel" class="limit-panel" ${concurrency ? '' : 'hidden'}>
        ${canSetConcurrency ? `<form id="keyConcurrencyForm" class="budget-form" novalidate>
          <fieldset ${pending ? 'disabled' : ''}>
            <label class="concurrency-field"><span>${deckT("最大并发请求数")}</span>
              <input name="concurrency" type="text" inputmode="numeric" autocomplete="off" aria-describedby="concurrencyHelp" value="${record.concurrencyLimit}" />
            </label>
            <p id="concurrencyHelp" class="modal-note budget-rule">${deckAllows('unlimitedConcurrency') ? deckT("填 0 表示不限。所有设备共用上限，超出时仅新请求返回 429。") : deckT("请输入 1 至 10000 的整数。")}</p>
            <button class="btn btn-primary" type="submit">${controlContent('save', deckT("保存并发限制"))}</button>
          </fieldset>
        </form>` : `<div class="budget-unavailable"><p class="data-unavailable">${escapeHtml(concurrencyNotice)}</p>
          <button class="btn btn-ghost btn-sm" data-budget-reload="${escapeHtml(keyId)}" type="button">${controlContent('refresh-cw', deckT("重新读取"))}</button></div>`}
      </div>` : ''}
      <p id="budgetFeedback" class="form-feedback ${escapeHtml(tone)}" role="status" aria-live="polite">${escapeHtml(message)}</p>
      ${pending ? `<div class="budget-pending"><code>${escapeHtml(pending.requestId)}</code>${pendingControl(pending, true)}</div>` : ''}
    </div>`);
  for (const form of els.modalBody.querySelectorAll('.budget-form')) form.policyVersion = record?.version;
  const budget = document.getElementById('keyBudgetForm');
  const update = event => {
    const {enabled,period} = budget.elements;
    deckBudgetCycle.sync(budget,enabled.checked,period.value);
    const rule = budget.querySelector('.budget-rule');
    rule.hidden = !enabled.checked || !policy.enabled;
    if (!rule.hidden) {
      const choice = deckBudgetCycle.read(budget,period.value,false);
      const reset = choice && !deckBudgetCycle.same(policy,{period:period.value,...choice});
      rule.classList.toggle('cycle-warning',!!reset);
      rule.textContent = reset ? deckT("保存后会清零本期已用金额，历史账单保留。")
        : deckT("只改金额会保留本期已用金额。");
    }
    if (event) budgetFeedback('');
  };
  if (budget) {
    update();
    budget.addEventListener('input',update);
  }
  const tabs = els.modalBody.querySelectorAll('[data-limit-view]');
  for (const tab of tabs) tab.onclick = () => {
    if (modalMutationPending || tab.getAttribute('aria-pressed') === 'true') return;
    for (const item of tabs) {
      item.setAttribute('aria-pressed', String(item === tab));
      document.getElementById(item.getAttribute('aria-controls')).hidden = item !== tab;
    }
    budgetFeedback('');
  };
}

async function openBudgetEditor(pool, keyId, refresh = false) {
  if (!hasLimitGrant() || modalMutationPending || !poolById(pool) || (scopedAdmin && String(pool) !== scopedPoolId)) return;
  const concurrency = refresh && !!els.modalBody.querySelector('[data-limit-view="concurrency"][aria-pressed="true"]');
  currentKeyPool = String(pool);
  currentBudgetKey = keyId;
  const token = ++keyRequestId;
  if (refresh || limitsExpired(pool)) {
    openModal(deckT("{0} · 使用限制", poolById(pool).name), '', `<div class="loading-state" role="status">${deckT("加载中…")}</div>`);
    if (refresh && limitDirectoryIssue(pool)) {
      await window.refreshLimitDirectory?.(pool);
      if (token !== keyRequestId || !els.modalBackdrop.classList.contains('open')) return;
    }
    await loadKeyLimits(pool);
    if (token !== keyRequestId || !els.modalBackdrop.classList.contains('open')) return;
  }
  renderBudgetEditor(pool, keyId, '', '', concurrency);
}

function saveBudgetOperations() {
  savePending(pendingBudgetStorage, budgetOperations);
}

function forgetBudgetOperation(requestId) {
  budgetOperations = budgetOperations.filter(item => item.requestId !== requestId);
  saveBudgetOperations();
}

async function submitBudget(form) {
  if (modalMutationPending || !currentKeyPool || !currentBudgetKey) return;
  const record = budgetRecord(currentKeyPool, currentBudgetKey);
  const concurrency = form.id === 'keyConcurrencyForm';
  if (!canEditLimit(currentKeyPool, record, concurrency) || form.policyVersion !== record.version) {
    budgetFeedback(deckT("使用限制尚未确认，请刷新后再修改。"), 'bad');
    return;
  }
  if (concurrency) {
    const input = form.elements.concurrency;
    const value = input.value.trim();
    if (!/^\d{1,5}$/.test(value) || !validConcurrency(Number(value)) || (!Number(value) && !deckAllows('unlimitedConcurrency'))) {
      budgetFeedback(deckAllows('unlimitedConcurrency') ? deckT("请输入 0 到 10000 之间的整数，0 表示不限。") : deckT("请输入 1 至 10000 的整数。"), 'bad');
      input.focus();
      return;
    }
    const limit = Number(value);
    if (limit === record.concurrencyLimit) { budgetFeedback(deckT("并发限制没有变化。")); return; }
    const question = limit ? deckT("将这把 Key 的最大并发请求数设为 {0}？", limit) : deckT("取消这把 Key 的并发限制？");
    return submitLimitChange(record, {concurrency:limit}, question + `
${deckT("美元预算和已用金额保持不变。")}`);
  }
  const enabled = form.elements.enabled.checked;
  let amount = null;
  let period = null;
  if (enabled) {
    const value = form.elements.amount.value.trim();
    if (!/^\d{1,7}(?:\.\d{1,2})?$/.test(value) || Number(value) <= 0 || Number(value) > 1000000) {
      budgetFeedback(deckT("请输入大于 0、最多 1,000,000 的美元金额，小数最多两位。"), 'bad');
      form.elements.amount.focus();
      return;
    }
    amount = Number(value).toFixed(2);
    period = form.elements.period.value;
    if (!budgetPeriodLabels[period]) { budgetFeedback(deckT("请选择有效周期。"), 'bad'); return; }
  }
  const cycle = enabled ? deckBudgetCycle.read(form,period) : {};
  if (!cycle) return;
  const previous = record.policy;
  const policy = {enabled,amount,period,...cycle};
  if (enabled && previous?.cycleAnchor && !cycle.cycleAnchor) policy.cycleAnchor = null;
  const same = previous?.enabled === enabled && deckBudgetCycle.same(previous,policy);
  if ((!enabled && record.state === 'syncing') || (same && previous.amount === amount)) {
    budgetFeedback(deckT("预算设置没有变化。"));
    return;
  }
  let warning = !enabled && previous?.enabled === true
    ? deckT("确认解除这个 Key 的预算限制？\n重新启用时从新周期开始，不结转本期已用金额。历史账单保留。")
    : enabled && (previous?.enabled === false || record.state === 'syncing')
      ? deckT("确认启用 {0} / {1} 的预算？\n{2}\n历史用量不转入新周期。",usd(amount),budgetPeriodLabels[period],deckBudgetCycle.summary(policy))
      : enabled && !same
        ? deckT("确认将预算改为 {0} / {1}？\n{2}\n这会清零本期已用金额。历史账单保留。只想追加预算请保留原周期和重置时间。",usd(amount),budgetPeriodLabels[period],deckBudgetCycle.summary(policy))
        : deckT("确认修改本周期预算？{0} → {1}\n本周期已用金额会保留。", usd(previous?.amount), usd(amount));
  const used = record.usage?.used;
  if (enabled && same && usd(used) !== '—') {
    const remaining = Math.max(0, Number(amount) - Number(used));
    warning += '\n' + (remaining > 0
      ? deckT("按上次读取的已用金额 {0} 估算，调整后剩余约 {1}。", usd(used), usd(remaining.toFixed(9)))
      : deckT("上次读取时已用 {0}，新预算不足以继续使用。", usd(used)));
  }
  return submitLimitChange(record, policy, warning);
}

async function submitLimitChange(record, policy, warning) {
  if (!window.confirm(warning)) return;
  if (policy.cycleAnchor && !deckBudgetCycle.same(record.policy,policy) &&
      policy.cycleAnchor <= Date.now()/1000) {
    budgetFeedback(deckT("重置时间已失效，请重新选择。"),'bad');
    return;
  }
  const existing = budgetOperations.find(item => item.payload.pool === currentKeyPool && item.payload.keyId === currentBudgetKey);
  if (existing) { renderBudgetEditor(currentKeyPool, currentBudgetKey, deckT("请先核对上一笔使用限制变更。"), 'warn'); return; }
  const operation = newPendingOperation('limits', {
    pool: currentKeyPool, keyId: currentBudgetKey, policy, expectedVersion: record.version,
  });
  if (!operation) return;
  budgetOperations.push(operation);
  saveBudgetOperations();
  await runBudgetOperation(operation);
}

async function runBudgetOperation(operation) {
  if (modalMutationPending || operation?.receiptOnly || !maySubmitOperation(operation)) return;
  operation.receiptOnly = true;
  const epoch = managementAccessEpoch;
  const { pool, keyId, policy } = operation.payload;
  const concurrency = validConcurrency(policy.concurrency);
  const label = concurrency ? deckT("并发限制") : deckT("预算");
  modalMutationPending = true;
  els.modalClose.disabled = true;
  renderBudgetEditor(pool, keyId, deckT("正在保存并核对{0}…", label), '', concurrency);
  els.modalBody.querySelectorAll('button, fieldset').forEach(node => { node.disabled = true; });
  saveBudgetOperations();
  let message = '';
  let tone = '';
  try {
    const res = await fetchWithTimeout(`${apiBase}/keys/limits`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...operation.payload, requestId: operation.requestId }),
    }, 45000);
    if (epoch !== managementAccessEpoch || managementAccessBlocked) return;
    const data = res.data || {};
    if (res.ok && data.ok === true && data.operationStatus === 'succeeded') {
      forgetBudgetOperation(operation.requestId);
      keyLimitsRequests.delete(pool);
      if (Array.isArray(data.keys) && String(data.pool) === pool) acceptKeyLimits(pool, data);
      else await loadKeyLimits(pool);
      message = data.replayed ? deckT("已核对上次提交。请以当前{0}为准。", label) : deckT("{0}已保存并核对。", label);
      tone = 'ok';
      if (!concurrency) void load(true);
    } else {
      if (data.operationStatus === 'reconcile_required' || data.code === 'pool-held') window.holdKeyDirectory?.(pool);
      if (['failed', 'conflict'].includes(data.operationStatus) || [400, 422].includes(res.status)) {
        forgetBudgetOperation(operation.requestId);
        keyLimitsRequests.delete(pool);
        if (data.code !== 'pool-held') await loadKeyLimits(pool);
      }
      const retained = budgetOperations.some(item => item.requestId === operation.requestId);
      message = `${data.error || `HTTP ${res.status}`}${deckT("。")}${retained ? deckT("请求编号已保留，请继续核对这次变更。") : data.operationStatus === 'conflict' ? deckT("已重新读取最新状态，请核对后再保存。") : deckT("这次变更未完成，请核对后再试。")}`;
      if (data.code === 'pool-held') message = data.error;
      tone = retained ? 'warn' : 'bad';
    }
  } catch (err) {
    message = deckT("{0}。请求编号已保留，请继续核对这次变更。", err.message || deckT("连接中断"));
    tone = 'warn';
  } finally {
    modalMutationPending = false;
    els.modalClose.disabled = false;
    if (epoch === managementAccessEpoch && !managementAccessBlocked) {
      renderBudgetEditor(pool, keyId, message, tone, concurrency);
      renderPendingKeyOperations();
    }
  }
}

function poolApiEndpoint(pool, value) {
  if (!poolDefinitions[pool] || typeof value !== 'string') return null;
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.href !== value || url.href !== url.origin + url.pathname) return null;
    const valid = deckOptions.standalone
      ? /^(?:\/[a-zA-Z0-9_~-]+)*\/v1$/.test(url.pathname)
      : url.pathname === `/api/${poolDefinitions[pool].code || pool}/v1`;
    return valid ? url : null;
  } catch { return null; }
}

function httpsApiBaseUrl(pool, value) {
  const url = poolApiEndpoint(pool, value);
  if (!url) return '';
  try {
    const host = url.hostname;
    if (!host.includes('.') || !/[a-z]/.test(host.split('.').pop()) ||
        /\.(?:localhost|local|internal|lan|home|invalid)$/i.test(host) || host === location.hostname) return '';
    const reserved = [document.querySelector('meta[name="deck-public"]')?.content,
      ...Object.values(poolDefinitions[pool].links || {})];
    return reserved.some(link => link && new URL(link, location.origin).hostname === host) ? '' : url.href;
  } catch { return ''; }
}

function issuedKeyAddress(stack, value) {
  // An internal gateway can match the receipt without being safe to share.
  const pool = stack?.publicSlug;
  const matched = value === stack?.apiExternalUrl && poolApiEndpoint(pool, value);
  if (httpsAccess && !deckOptions.standalone && !matched) {
    throw new Error(deckT("服务器未返回已确认的 HTTPS Base URL，请沿用原编号核对结果。"));
  }
  return matched ? httpsApiBaseUrl(pool, value) : '';
}

function renderSetupResult(result) {
  openModal(
    deckT("已生成 {0} 的 Key", String(result.alias || result.identity || deckT("用户")).toLocaleUpperCase()),
    deckT("{0} · 请立即复制保存，关闭后面板只显示脱敏值。", result.poolName || ''),
    `<div class="setup-result credential-result">
      ${result.fullname ? `<div class="secret-box"><span>${deckT("姓名（仅管理端）")}</span><strong>${escapeHtml(result.fullname)}</strong></div>` : ''}
      <div class="secret-box">
        <span>API Key</span>
        <code>${escapeHtml(result.apiKey)}</code>
        <button class="btn btn-primary btn-sm" data-copy="${escapeHtml(result.apiKey)}" type="button">${controlContent('copy', deckT("复制 Key"))}</button>
      </div>
      ${result.baseUrl ? `<div class="secret-box">
        <span>Base URL</span><code>${escapeHtml(result.baseUrl)}</code>
        <button class="btn btn-ghost btn-sm" data-copy="${escapeHtml(result.baseUrl)}" type="button">${controlContent('copy', deckT("复制 Base URL"))}</button>
      </div>` : ''}
    </div>`
  );
}

async function readIssueDirectory(poolId, current, linking = false) {
  const url = `${apiBase}/keys?pool=${encodeURIComponent(poolId)}&view=members`;
  const {status, data} = await fetchWithTimeout(url,{cache:'no-store'},8000);
  if (!current()) return null;
  if (status !== 200 || data?.ok !== true || !Array.isArray(data.members) ||
      (!deckOptions.managed && !Array.isArray(data.keys)) ||
      (!linking && !validKeyVersion(data.templateVersion)) ||
      data.pool !== String(poolId)) throw new Error(deckT("成员数据暂不可读取"));
  if (data.writePending) {
    window.holdKeyDirectory?.(poolId);
    throw new Error(deckT("写入结果待核实，已暂停本池变更，请联系总管理员。"));
  }
  if (!keyWritesReady(data)) throw new Error(deckT("无法核对 Key 列表版本，请刷新后再操作。"));
  // The selector and the write must resolve an ID to the same profile.
  data.members = [...currentMembers(data.members).values()].filter(member => member.inactiveSince &&
    !member.linkRequired && !member.generatedName && !member.unlinked &&
    (linking ? mayRestoreMemberLink(poolId) : deckAllows('revoke')));
  return data;
}

async function openKeyManager(poolId, selection = {}) {
  if (!deckAllows('issue')) return;
  const stack = poolById(poolId);
  if (modalMutationPending || managementAccessBlocked || !stack || selectedMemberPool() !== stack.publicSlug) return;
  currentKeyPool = String(stack.id);
  const requestId = ++keyRequestId;
  const epoch = managementAccessEpoch;
  const current = () => requestId === keyRequestId && epoch === managementAccessEpoch && !managementAccessBlocked &&
    currentKeyPool === String(stack.id) && selectedMemberPool() === stack.publicSlug &&
    els.modalBackdrop.classList.contains('open') && mayIssueKey(poolId);
  openModal(deckT("新建 CPA Key"),stack.name,`<div class="loading-state">${deckT("正在读取成员…")}</div>`);
  try {
    const data = await readIssueDirectory(stack.id,current);
    if (!data || !current()) return;
    if (selection.memberId && !data.members.some(member => member.memberId === selection.memberId)) {
      throw new Error(deckT("成员授权已变化，请刷新后重试"));
    }
    const rule = mayOverrideIssue(poolId) ? (await readIssueTemplate(poolId,data.templateVersion)).template : null;
    if (!current()) return;
    renderKeyManager(stack,data.members,selection,data,rule);
  } catch (error) {
    if (!current()) return;
    openModal(deckT("新建 CPA Key"),stack.name,
      `<p class="form-feedback warn">${escapeHtml(error.message || deckT("成员读取失败"))}</p>`);
  }
}

function beginKeyOperation(kind, payload, configVersion) {
  if (deckOptions.standalone || kind === 'rotate' || (kind === 'create' && configVersion)) {
    // Only the version read with the displayed form or row may authorize its mutation.
    if (!keyWritesReady({configVersion})) {
      window.alert(deckT("无法核对 Key 列表版本，请刷新后再操作。"));
      return null;
    }
    payload.configVersion = configVersion;
  }
  const existing = keyOperations.find(item => item.payload.pool === payload.pool &&
    (item.kind === 'create' || kind === 'create' || item.payload.keyId === payload.keyId));
  if (existing) {
    void checkKeyReceipt(existing);
    return null;
  }
  const operation = newPendingOperation(kind, payload);
  if (!operation) return null;
  keyOperations.push(operation);
  saveKeyOperations();
  return operation;
}

async function createKey(form) {
  if (!currentKeyPool || form.issuePool !== String(currentKeyPool) || selectedMemberPool() !== poolSlugById[currentKeyPool] ||
      !mayIssueKey(currentKeyPool) || modalMutationPending) return;
  const member = memberFormSelection(form);
  if (!member) return;
  const payload = {pool:String(currentKeyPool), ...member,templateVersion:form.templateVersion};
  if (member.memberMode === 'existing' && !deckAllows('revoke')) return;
  if (form.template && member.memberMode === 'new') {
    const policy = readIssueFields(form);
    if (!policy || !mayOverrideIssue(currentKeyPool)) return;
    if (!sameIssuePolicy(policy,form.template)) {
      if (!window.confirm(deckT("仅为本次发放使用以下限制？\n{0} → {1}", issuanceSummary(form.template),issuanceSummary(policy)))) return;
      payload.override = policy;
    }
  }
  const operation = beginKeyOperation('create',payload,form.configVersion);
  await runKeyOperation(operation);
}

async function rotateKey(key, directory) {
  const pool = directory.pool, stack = poolById(pool);
  if (!stack || !mayIssueKey(pool) || !deckAllows('revoke') || modalMutationPending || !key.memberId ||
      key.generatedName || key.unlinked || !keyWritesReady(directory) || !validKeyVersion(directory.templateVersion)) return;
  const read = ++keyRequestId, epoch = managementAccessEpoch;
  const title = deckT("轮换 Key");
  const current = () => !managementAccessBlocked && epoch === managementAccessEpoch && selectedMemberPool() === stack.publicSlug &&
    read === keyRequestId && els.modalBackdrop.classList.contains('open') && mayIssueKey(pool) && deckAllows('revoke');
  openModal(title,stack.name,`<p>${deckT("加载中…")}</p>`);
  try {
    const policy = await readIssueDirectory(pool,current);
    if (!current()) return;
    if (!policy || !validKeyVersion(policy.templateVersion) || policy.pool !== String(pool) || policy.configVersion !== directory.configVersion) {
      throw new Error(deckT("成员或 Key 列表已变化，请重新读取并核对。"));
    }
    openModal(title,stack.name,`<form id="rotateKeyForm" class="key-form issue-template">
      <strong>${escapeHtml(memberDisplayName(key))} · ${escapeHtml(key.maskedKey)}</strong>
      <p>${deckT("新旧 Key 一次替换，已建立的长连接可能继续。无法确认用量和并发连续时将停止，原 Key 保持有效。")}</p>
      <button type="submit" class="btn btn-primary">${deckT("确认轮换")}</button>
    </form>`);
    document.getElementById('rotateKeyForm').onsubmit = event => {
      event.preventDefault();
      if (!current() || modalMutationPending) return;
      const payload = {pool,keyId:key.id,templateVersion:policy.templateVersion};
      void runKeyOperation(beginKeyOperation('rotate',payload,directory.configVersion));
    };
  } catch (err) {
    if (current()) openModal(title,stack.name,`<p class="form-feedback warn">${escapeHtml(err.message)}</p>`);
  }
}

async function deleteKey(key, directory) {
  if (directory.writePending || !deckAllows('revoke') || !keyIssuingEnabled(directory.pool)) return;
  const stack = poolById(directory.pool);
  if (!stack || modalMutationPending || directory.keys.length <= 1) return;
  const alias = memberDisplayName(key) || deckT("未命名");
  if (!window.confirm(deckT("确认删除 {0} 中 {1} 的 Key {2}？\n\n后续新请求将被拒绝，已建立的长连接可能继续。", stack.name, alias, key.maskedKey))) return;
  await runKeyOperation(beginKeyOperation('delete', { pool: directory.pool, keyId:key.id }, directory.configVersion));
}

function maySubmitOperation(operation) {
  const pool = operation?.payload?.pool;
  if (managementAccessBlocked || !pool || !poolById(pool) || (scopedAdmin && String(pool) !== scopedPoolId)) return false;
  if (operation.kind === 'limits') return canWriteLimits(pool) &&
    deckAllows(receiptAction(operation) === 'concurrency' ? 'concurrency' : 'limits');
  if (operation.kind === 'create') return mayIssueKey(pool);
  if (operation.kind === 'rotate') return mayIssueKey(pool) && deckAllows('revoke');
  return operation.kind === 'delete' && deckAllows('revoke') && keyIssuingEnabled(pool);
}

async function runKeyOperation(operation) {
  if (modalMutationPending || operation?.receiptOnly || !maySubmitOperation(operation)) return;
  operation.receiptOnly = true;
  const epoch = managementAccessEpoch;
  currentKeyPool = operation.payload.pool;
  modalMutationPending = true;
  els.modalClose.disabled = true;
  const creating = ['create','rotate'].includes(operation.kind);
  openModal(operation.kind === 'rotate' ? deckT("轮换 Key") : creating ? deckT("正在生成 Key") : deckT("正在删除 Key"), deckT("正在同步并核对运行配置，请稍候…"), `<div class="operation-wait"><strong>${escapeHtml(creating ? String(operation.payload.alias || operation.payload.identity || deckT("正在生成 Key")).toLocaleUpperCase() : deckT("删除所选 Key"))}</strong><p>${deckT("请求编号")} <code>${escapeHtml(operation.requestId)}</code></p></div>`);
  saveKeyOperations();
  try {
    const res = await fetchWithTimeout(`${apiBase}/keys/${operation.kind}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...operation.payload, requestId: operation.requestId }),
    }, 45000);
    if (epoch !== managementAccessEpoch || managementAccessBlocked) return;
    const data = res.data || {};
    if (['running', 'reconcile_required'].includes(data.operationStatus)) {
      if (data.operationStatus === 'reconcile_required') window.holdKeyDirectory?.(operation.payload.pool);
      throw new Error(data.operationStatus === 'running' ? deckT("服务器仍在处理，请稍后沿用原编号继续核对。") : deckOptions.standalone ? deckT("写入结果待核实，已暂停本池变更，请联系总管理员。") : deckT("服务器需要核对运行配置，原请求编号已保留。"));
    }
    if (!res.ok || !data.ok) {
      if (['failed', 'conflict'].includes(data.operationStatus)) forgetKeyOperation(operation.requestId);
      if (data.code === 'pool-held') window.holdKeyDirectory?.(operation.payload.pool);
      if (data.code === 'changed' || data.operationStatus === 'conflict') window.invalidateKeyDirectory?.(currentKeyPool);
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    if (creating) {
      if (!data.apiKey) throw new Error(deckT("服务器返回成功但未提供 Key，请沿用原编号核对结果。"));
      data.baseUrl = issuedKeyAddress(poolById(operation.payload.pool), data.baseUrl);
      successfulKeyRequest = operation.requestId;
      renderSetupResult(data);
    } else {
      forgetKeyOperation(operation.requestId);
      openModal(deckT("已删除 CPA Key"),'',`<p class="form-feedback ok">${deckT("已核对删除结果。")}</p>`);
    }
    window.invalidateKeyDirectory?.(operation.payload.pool);
    void load(true);
    void loadOperations();
  } catch (err) {
    if (epoch !== managementAccessEpoch || managementAccessBlocked) return;
    const retained = keyOperations.some(item => item.requestId === operation.requestId);
    const check = retained
      ? `<button class="btn btn-ghost" type="button" data-key-resume="${escapeHtml(operation.requestId)}">${controlContent('list-checks', deckT("核对操作记录"))}</button>` : '';
    openModal(retained ? deckT("Key 变更结果待确认") : deckT("Key 变更未完成"), retained && !check ? deckT("请求编号已保留，可关闭弹窗后在成员与密钥继续核对。") : poolById(operation.payload.pool)?.name,
      `<div class="operation-wait"><p>${escapeHtml(err.message || deckT("连接中断"))}</p><p>${deckT("请求编号")} <code>${escapeHtml(operation.requestId)}</code></p>${check}</div>`);
  } finally {
    modalMutationPending = false;
    els.modalClose.disabled = false;
    renderPendingKeyOperations();
  }
}

function receiptAction(operation) {
  if (operation.action) return operation.action;
  if (operation.kind === 'limits') return validConcurrency(operation.payload.policy?.concurrency) ? 'concurrency' : 'budget';
  return {create:'create', rotate:'rotate', delete:'revoke'}[operation.kind];
}

// Only this actor's current tab can retire a local prompt. A fresh browser
// can still check the journal without importing another session's draft.
function matchingReceipt(receipt) {
  const list = ['budget','concurrency'].includes(receipt.action) ? budgetOperations : keyOperations;
  return list.find(item => item.payload.pool === receipt.pool && receiptAction(item) === receipt.action &&
    item.requestId.replaceAll('-', '') === receipt.requestId &&
    (['create','rotate'].includes(receipt.action) || item.payload.keyId === receipt.keyId));
}

// An exact receipt lookup cannot resend a mutation or return a secret.
async function checkKeyReceipt(operation, history = null) {
  if ((!operation && !history) || modalMutationPending || managementAccessBlocked) return;
  const {requestId, payload} = operation || {requestId:history.receipt, payload:{pool:history.pool}};
  const pool = poolById(payload.pool);
  if (!pool || (scopedAdmin && String(pool.id) !== scopedPoolId)) return;
  const action = history ? history.kind : receiptAction(operation);
  if (!['create','rotate','revoke','budget','concurrency'].includes(action)) return;
  const forget = ['budget','concurrency'].includes(action) ? forgetBudgetOperation : forgetKeyOperation;
  const token = ++keyRequestId;
  const title = deckT("核对操作记录");
  openModal(title, pool.name, `<div class="loading-state">${deckT("加载中…")}</div>`);
  let result = null;
  try {
    const {ok, data} = await fetchWithTimeout(`${apiBase}/operations`, {
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({requestId,pool:payload.pool,action}),
    }, 10000);
    if (ok && data?.ok === true && data.pool === payload.pool && data.action === action &&
        data.requestId === requestId && (data.operationStatus === 'unknown' ||
        (/^[a-f0-9]{18}$/.test(data.keyId) && (history || ['create','rotate'].includes(action) || data.keyId === payload.keyId)))) result = data;
  } catch { /* Keep the receipt for a later check. */ }
  if (token !== keyRequestId || managementAccessBlocked) return;
  const status = result?.operationStatus;
  const complete = ['succeeded','reviewed','conflict','failed'].includes(status);
  let message = deckT("暂时无法核对，请稍后再试。原请求编号已保留。");
  if (status === 'succeeded') {
    const short = result.keyId.slice(0,6);
    const similar = memberKeyDirectory.get(poolSlugById[payload.pool])?.keys.some(
      key => key.id !== result.keyId && key.id.startsWith(short));
    message = ['create','rotate'].includes(action)
      ? deckT("已生成 Key •••• {0}。回执不含密钥。如未保存，请由有权限的管理员查看或轮换。",  similar ? short + ' · ' + result.keyId.slice(-6) : short)
      : deckT("操作记录显示已完成，请以当前列表为准。");
  } else if (status === 'reviewed') message = deckT("该操作已人工核实，请以当前列表为准。");
  else if (status === 'failed') message = deckT("操作记录显示失败，请核对当前列表。");
  else if (status === 'conflict') message = deckT("配置已变化，本次没有写入。请核对最新列表。");
  else if (status === 'reconcile_required') message = deckT("写入结果待核实，已暂停本池变更，请联系总管理员。");
  else if (status === 'unknown') message = deckT("未找到匹配的记录。请先核对当前列表和操作记录，避免重复提交。");
  if (status === 'reconcile_required') window.holdKeyDirectory?.(payload.pool);
  if (complete) {
    const local = operation || matchingReceipt(result);
    if (local) forget(local.requestId);
    // Never release a hold from history alone. A newer pending request may exist.
    if (local || memberKeyDirectory.get(poolSlugById[payload.pool])?.writePending) {
      window.invalidateKeyDirectory?.(payload.pool);
    }
    if (local || history?.status !== status) void loadOperations();
  }
  openModal(title, pool.name, `<div class="operation-wait"><p>${escapeHtml(message)}</p>
    <p>${deckT("请求编号")} <code>${escapeHtml(requestId)}</code></p>
    ${status === 'unknown' && !history ? `<button type="button" class="btn btn-ghost" data-dismiss-receipt>${deckT("已核对，移除本机提示")}</button>` : ''}</div>`);
  els.modalBody.querySelector('[data-dismiss-receipt]')?.addEventListener('click', () => {
    if (!window.confirm(deckT("仅移除此浏览器中的提示？服务器上的操作不会被取消或重试。"))) return;
    forget(requestId);
    closeModal();
  });
}

function renderHost(data) {
  const host = data.host || {};
  const network = ((data.system || {}).network) || {};

  els.topHost.textContent = host.hostname || '--';
  els.topIp.textContent = host.ip || '--';
  els.topRoute.textContent = network.egressInterface && network.egressSource
    ? `${network.egressInterface} · ${network.egressSource}`
    : '--';
  els.topUptime.textContent = fmtUptime(host.uptimeSeconds);
  els.updatedAt.textContent = fmtTs(data.generatedAt);
}

function operationStatus(status) {
  const labels = { queued: deckT("排队中"), pending: deckT("待执行"), reconcile_required: deckT("待核实"), reviewed: deckT("已核实"), conflict: deckT("有冲突"), running: deckT("执行中"), succeeded: deckT("已完成"), passed: deckT("通过"), ok: deckT("通过"), failed: deckT("失败"), interrupted: deckT("已中断"), resolved: deckT("已恢复"), active: deckT("告警中"), warning: deckT("需关注"), skipped: deckT("未实测"), unknown: deckT("未确认") };
  const tone = ['succeeded', 'passed', 'ok', 'resolved'].includes(status) ? 'ok' : ['failed', 'interrupted', 'active'].includes(status) ? 'bad' : ['queued', 'pending', 'running', 'warning', 'reconcile_required', 'conflict'].includes(status) ? 'warn' : 'neutral';
  return { label: labels[status] || deckT("已记录"), tone };
}

function operationDetail(detail) {
  if (typeof detail === 'string') return detail;
  if (!detail || typeof detail !== 'object') return '';
  return [detail.summary, detail.message, detail.error, detail.note].filter(item => typeof item === 'string').join(' · ');
}

function pendingControl(item, dialog = false) {
  if (deckOptions.managed && !maySubmitOperation(item)) {
    return `<p>${deckT("当前权限不允许继续提交。请将请求编号交给总管理员核对。")}</p>`;
  }
  const kind = item.kind === 'limits' ? 'budget' : 'key';
  const hint = dialog ? `<p>${deckT("这次变更的结果待确认，请沿用原请求继续核对。")}</p>` : '';
  return `${hint}<button class="btn ${dialog ? 'btn-primary' : 'btn-ghost btn-sm'}" type="button" data-${kind}-resume="${escapeHtml(item.requestId)}" ${modalMutationPending ? 'disabled' : ''}>${controlContent('list-checks', deckT("继续核对"))}</button>`;
}

function pendingRow(item) {
  const name = escapeHtml(poolById(item.payload.pool)?.name || item.payload.pool);
  const alias = maySubmitOperation(item) && (item.payload.alias || item.payload.identity);
  const action = {
    create: alias ? deckT("生成 {0} 的 Key", escapeHtml(String(alias).toLocaleUpperCase())) : deckT("创建 Key"),
    revoke: deckT("删除 Key"),
    rotate: deckT("轮换 Key"),
    budget: deckT("美元预算"),
    concurrency: deckT("并发限制"),
  }[receiptAction(item)];
  return `<div class="pending-key-row"><div><strong>${deckT("{0} · {1} · 结果待确认", name, action)}</strong><span>${escapeHtml(item.requestId)} · ${fmtShortTs(item.startedAt)}</span></div>${pendingControl(item)}</div>`;
}

function renderPendingKeyOperations() {
  if (!els.pendingKeyList) return;
  const selected = selectedMemberPool();
  const matches = pool => {
    const slug = poolSlugById[pool] || pool;
    return Boolean(poolDefinitions[slug]) && slug === selected;
  };
  const remote = operationsPayload?.keyOperations || [];
  const oldRows = legacyPending.filter(item => matches(item.payload.pool)).map(item => {
    const result = remote.find(row => row.requestId === item.requestId);
    const state = {succeeded:deckT("已完成"),failed:deckT("未完成"),conflict:deckT("有冲突"),running:deckT("执行中")}[result?.status] || deckT("待核对");
    const action = {create:deckT("创建 Key"),delete:deckT("删除 Key"),limits:deckT("修改使用限制")}[item.kind];
    return `<div class="pending-key-row"><div><strong>${deckT("{0} · 旧版{1} · {2}", escapeHtml(poolById(item.payload.pool)?.name || item.payload.pool), action, state)}</strong><span>${escapeHtml(item.requestId)} · ${fmtShortTs(item.startedAt)}</span><p>${deckT("未记录原管理员，请将编号交给总管理员核对，勿重复提交。")}</p></div></div>`;
  }).join('');
  const localRows = keyOperations.filter(item => matches(item.payload.pool) && item.requestId !== successfulKeyRequest).map(pendingRow).join('');
  const budgetRows = budgetOperations.filter(item => matches(item.payload.pool)).map(pendingRow).join('');
  const localIds = new Set([...keyOperations,...budgetOperations,...legacyPending].map(item => item.requestId));
  const remoteRows = remote.filter(item => matches(item.pool) && !['succeeded', 'failed', 'conflict'].includes(item.status)
    && !localIds.has(item.requestId)).map(item => `<div class="pending-key-row"><div><strong>${deckT("{0} · Key 变更{1}", escapeHtml(poolById(item.pool)?.name || item.pool), item.status === 'running' ? deckT("执行中") : deckT("待核对"))}</strong><span>${[item.requestId && escapeHtml(item.requestId), fmtShortTs(item.startedAt)].filter(Boolean).join(" · ")}</span><p>${escapeHtml(operationsPayload.keyOperationsHelp || deckT("请从提交该操作的浏览器继续核对；保留原请求编号。"))}</p></div></div>`).join('');
  const warning = operationsPayload?.keyOperationsAvailable === false
    ? `<p class="data-unavailable operations-empty">${deckT("Key 操作记录暂不可读，无法确认是否有待处理变更。")}</p>` : '';
  setMarkup(els.pendingKeyList, localRows + budgetRows + oldRows + remoteRows + warning);
}

function scheduleOperations(delay) {
  clearTimeout(operationsTimer);
  operationsTimer = null;
  if (delay && !document.hidden) operationsTimer = setTimeout(() => {
    operationsTimer = null;
    void loadOperations();
  }, delay);
}

function renderOperations(data, read = 0) {
  data = scopedOperations(data);
  // Status and progress are separate requests. The server timestamps both
  // in seconds, so an older response can arrive after a newer one in a tie.
  if (read && read < operationsApplied && operationsPayload &&
      !(data?.updatedAt > operationsPayload.updatedAt)) return false;
  if (!data) {
    els.operationsStatus.textContent = deckT("记录暂不可用");
    return;
  }
  if (data.ok === false) {
    els.operationsStatus.textContent = data.error || deckT("操作记录暂不可读");
    if (!operationsPayload) setMarkup(els.operationJobs, `<p class="operations-empty data-unavailable">${deckT("暂时无法确认任务及历史记录，请等待下次同步。")}</p>`);
    operationsPayload = { ...(operationsPayload || {}), ...Object.fromEntries(['keyOperations', 'keyOperationsAvailable', 'keyOperationsUnresolved', 'keyOperationsHelp'].filter(key => key in data).map(key => [key, data[key]])) };
    renderPendingKeyOperations();
    return;
  }
  if (operationsPayload?.updatedAt && data.updatedAt && data.updatedAt < operationsPayload.updatedAt) return false;
  if (read) operationsApplied = Math.max(operationsApplied, read);
  if (operationsPayload?.updatedAt && data.updatedAt === operationsPayload.updatedAt &&
      data.jobs?.some(job => ['queued','running'].includes(job.status))) {
    // A later status request may reuse a slightly older snapshot. Keep a
    // known terminal state only for the same job in the same visible pool.
    data = {...data, jobs:data.jobs.map(job => {
      if (!job.id || !['queued','running'].includes(job.status)) return job;
      return operationsPayload.jobs?.find(old => old.id === job.id && old.pool === job.pool &&
        ['succeeded','failed','interrupted'].includes(old.status)) || job;
    })};
  }
  operationsPayload = data;
  renderPendingKeyOperations();
  scheduleOperations(data.jobs?.some(job => ['queued','running'].includes(job.status)) ? 3000 : 0);
  if (workspaceView !== 'pools' && workspaceView !== 'host') return true;
  renderOperationHistory(data);
  return true;
}

function renderOperationHistory(data) {
  const jobs = (data.jobs || []).filter(workspaceMatchesOperation)
    .filter(job => !['diagnostic', 'diagnostics'].includes(job.kind) || deckAllows('diagnostics'));
  // Completed checks live in history; their completion events would duplicate the same result.
  const events = (data.events || []).filter(workspaceMatchesOperation).filter(event => !['diagnostic', 'diagnostics'].includes(event.kind));
  const running = jobs.filter(job => ['queued', 'running'].includes(job.status));
  const history = jobs.filter(job => !['queued', 'running'].includes(job.status)).sort((a, b) => Number(b.createdAt || 0) - Number(a.createdAt || 0)).slice(0, 8);
  els.operationsStatus.textContent = running.length ? deckT("{0} 项执行中", running.length) : !events.length && !history.length ? deckT("暂无记录") : '';
  const opened = new Set([...document.querySelectorAll('#operationsPanel details[open][data-job-id]')].map(item => item.dataset.jobId));
  const renderJob = (job, historical = false) => {
    const state = operationStatus(job.status);
    const steps = job.steps || [];
    const completed = steps.filter(step => !['pending', 'queued', 'running'].includes(step.status)).length;
    const diagnostic = ['diagnostic', 'diagnostics'].includes(job.kind);
    const label = diagnostic ? (job.status === 'succeeded' ? deckT("通过") : job.status === 'failed' ? deckT("未通过") : state.label) : state.label;
    const contract = job.diagnosticContract;
    const recordedScope = contract && (contract.version ?? contract.contractVersion) === 1
      && String(contract.pool) === String(job.pool) && contract.scope === 'server-pool-loopback'
      && contract.clientEndToEnd === false && typeof contract.model === 'string';
    const earlierCheck = recordedScope && contract.validateOutputs !== true;
    const diagnosticContext = diagnostic
      ? `<small>${recordedScope ? deckT("{0} · 服务器本池接口", escapeHtml(contract.model)) : deckT("历史记录未标注模型或检查范围")}${earlierCheck ? deckT("（旧版检查，未核对回复和工具参数）") : ''}</small>` : '';
    return `<details class="operation-job ${state.tone}" data-job-id="${escapeHtml(job.id)}" ${opened.has(String(job.id)) || !historical ? 'open' : ''}><summary><span class="status-dot ${state.tone}"></span><span class="operation-job-title"><strong>${escapeHtml(poolById(job.pool)?.name || job.pool || (scopedAdmin ? scopedPoolName : deckT("服务器")))} · ${escapeHtml(diagnostic ? deckT("接口检查") : job.title || deckT("服务操作"))}</strong><small>${historical ? deckT("检查时间") : deckT("开始时间")} ${fmtShortTs(historical ? job.updatedAt || job.createdAt : job.createdAt)}</small>${diagnosticContext}</span><span class="operation-state ${state.tone}">${historical ? deckT("当时") : ''}${label}${!historical && steps.length ? ` · ${completed}/${steps.length}` : ''}</span>${controlIcon('chevron-down')}</summary><ol class="operation-steps">${steps.map(step => { const stepState = operationStatus(step.status); return `<li><span class="operation-state ${stepState.tone}">${stepState.label}</span><div><strong>${escapeHtml(step.label || deckT("检查"))}</strong>${step.detail ? `<p>${escapeHtml(operationDetail(step.detail))}</p>` : ''}</div></li>`; }).join('') || `<li class="operations-empty">${escapeHtml(job.summary || (scopedAdmin ? deckT("暂未提供分步记录。") : deckT("服务器尚未提供分步记录。")))}</li>`}</ol><p class="operation-id">${deckT("任务 {0}", escapeHtml(job.id))}</p></details>`;
  };
  setMarkup(els.operationJobs, running.map(job => renderJob(job)).join(''));
  els.diagnosticHistory.hidden = history.length === 0;
  els.diagnosticHistoryCount.textContent = deckT("最近 {0} 次", history.length);
  setMarkup(els.operationHistoryJobs, history.map(job => renderJob(job, true)).join(''));
  els.operationEvents.closest("details").hidden = !events.length;
  els.operationEventCount.textContent = events.length ? deckT("最近 {0} 条", events.length) : deckT("暂无记录");
  setMarkup(els.operationEvents, events.map(event => {
    const state = operationStatus(event.status);
    const detail = operationDetail(event.detail);
    const receipt = deckOptions.standalone && /^[a-f0-9]{32}$/.test(event.receipt || '')
      ? `<button type="button" class="operation-receipt" data-check-operation="${event.receipt}">${deckT("核对操作记录")}</button>` : '';
    return `<article class="operation-event"><span class="status-dot ${state.tone}"></span><div><strong>${escapeHtml(event.title || event.kind || deckT("运行记录"))}</strong>${detail ? `<p>${escapeHtml(detail)}</p>` : ''}<span>${escapeHtml(poolById(event.pool)?.name || event.pool || (scopedAdmin ? scopedPoolName : deckT("服务器")))} · ${state.label}${receipt}</span></div><time>${fmtShortTs(event.createdAt)}</time></article>`;
  }).join('') || `<p class="operations-empty">${deckT("暂无告警或维护记录。")}</p>`);
  if (workspaceView === 'pools') document.querySelectorAll('[data-diagnostic]').forEach(button => {
    const busy = running.some(job => String(job.pool) === button.dataset.diagnostic) || pendingDiagnostics.has(button.dataset.diagnostic);
    button.disabled = busy;
    updateControl(button, 'activity', busy ? deckT("检查中") : deckT("检查接口"), busy);
  });
}

function loadOperations() {
  if (managementAccessBlocked || statusPaused()) return Promise.resolve(null);
  if (operationsPromise) return operationsPromise;
  const read = ++operationsRead;
  operationsPromise = (async () => {
    try {
      const res = await fetchWithTimeout(`${apiBase}/operations`, { cache: 'no-store' }, 10000);
      if (!res.ok || !res.data.ok) throw new Error(`HTTP ${res.status}`);
      const hadRunning = (operationsPayload?.jobs || []).some(job => ['queued', 'running'].includes(job.status));
      if (renderOperations(res.data, read) && hadRunning &&
          !operationsPayload.jobs?.some(job => ['queued', 'running'].includes(job.status))) void load(true);
    } catch (error) {
      if (managementAccessBlocked || error?.name === 'ManagementAccessChanged' || read < operationsApplied) return;
      els.operationsStatus.textContent = deckT("进度暂未同步 · 稍后重试");
      if (operationsPayload?.jobs?.some(job => ['queued', 'running'].includes(job.status)) || pendingDiagnostics.size) scheduleOperations(5000);
    }
  })().finally(() => { operationsPromise = null; });
  return operationsPromise;
}

function renderCompatibility(stack) {
  if (stack.emptyPool && stack.ok && !stack.quotaSummary?.accounts?.length) return '';
  const card = { ...(stack.modelCompatibility || {}) };
  const checks = card.historyAvailable !== false && card.historyScopeVerified === true ? card.checks || [] : [];
  const running = pendingDiagnostics.has(String(stack.id)) || (operationsPayload?.jobs || []).some(job => String(job.pool) === String(stack.id) && ['queued', 'running'].includes(job.status));
  const advertised = card.advertised === true ? deckT("模型目录已收录") : card.advertised === false ? deckT("模型目录未收录") : deckT("目录状态待确认");
  const historyLabel = card.historyAvailable === false ? deckT("实测记录暂不可读")
    : card.historyScopeVerified === true && card.lastCheckedAt ? deckT("上次检查 {0}", fmtShortTs(card.lastCheckedAt))
      : deckT("当前模型尚未实测");
  const historyNote = card.diagnosticContract?.validateOutputs === true
    ? deckT("（检查当时的结果）") : deckT("（旧版检查，未核对回复和工具参数）");
  const diagnosticButton = deckAllows('diagnosticRun') && card.model ? `<button class="btn btn-ghost btn-sm" type="button" data-diagnostic="${escapeHtml(stack.id)}" ${running ? 'disabled aria-busy="true"' : ''} title="${deckT("手动检查本池服务器接口的模型目录、普通请求、流式输出与工具调用")}">${controlContent('activity', running ? deckT("检查中") : deckT("检查接口"))}</button>` : '';
  const noHistory = card.historyAvailable === false ? deckT("实测历史暂不可用，请稍后同步确认。")
    : card.legacyHistoryAvailable ? deckT("旧检查保留在历史记录中，尚不能对应到当前模型和范围。")
      : diagnosticButton ? deckT("点击「检查接口」后显示本池服务器的检查结果。") : deckT("当前模型尚未实测");
  return `<div class="model-compatibility">
    <div class="compatibility-head"><div><span class="eyebrow">${deckT("接口检查")}</span><h4>${escapeHtml(card.model || deckT("未指定模型"))}</h4></div>${diagnosticButton}</div>
    <p class="compatibility-source">${advertised} · ${historyLabel}${card.historyScopeVerified === true && card.lastCheckedAt ? historyNote : ''}</p>
    ${checks.length ? `<div class="compatibility-checks">${checks.map(check => {
      const state = operationStatus(check.status);
      return `<span class="compatibility-check ${state.tone}" title="${escapeHtml(operationDetail(check.detail))}"><i class="status-dot ${state.tone}"></i>${escapeHtml(check.label)} <b>${state.label}</b></span>`;
    }).join('')}</div>` : ''}
    <details class="deck-notes" data-detail-id="checks-${escapeHtml(stack.id)}">
      ${poolDisclosure(deckT("最多 3 次检查，会消耗本池用量"))}
      ${checks.length ? '' : `<p class="compatibility-empty">${noHistory}</p>`}
      <p>${deckT("先确认目录收录，再用上方模型做低推理强度检查。缺少该模型时跳过，不切换到高价模型。")}</p>
      <p>${deckT("检查仅覆盖本池服务器接口。查看历史记录不会调用模型。")}</p>
    </details>
  </div>`;
}

async function triggerDiagnostic(pool) {
  if (managementAccessBlocked || deckOptions.standalone || !deckFeature('diagnostics') ||
      !deckAllows('diagnostics') || !deckAllows('diagnosticRun')) return;
  const epoch = managementAccessEpoch;
  const stack = poolById(pool);
  const model = stack?.modelCompatibility?.model;
  if (!stack || !model || pendingDiagnostics.has(pool)) return;
  if (!window.confirm(deckT("检查 {0} 的 {1}？将用本池配置的第一把 Key，最多发起 3 次生成请求，可能计费。", stack.name, model))) return;
  pendingDiagnostics.add(pool);
  if (!diagnosticRequestIds.has(pool)) diagnosticRequestIds.set(pool, newRequestId());
  document.querySelectorAll('[data-diagnostic]').forEach(button => { if (button.dataset.diagnostic === pool) { button.disabled = true; updateControl(button, 'activity', deckT("提交中"), true); } });
  try {
    const res = await fetchWithTimeout(`${apiBase}/diagnostics`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pool, requestId: diagnosticRequestIds.get(pool) }) }, 12000);
    if (managementAccessBlocked || epoch !== managementAccessEpoch) return;
    if (!res.ok || res.data?.ok !== true) throw new Error(res.data?.error || `HTTP ${res.status}`);
    const job = res.data.job;
    if (typeof job?.id !== 'string' || !job.id.trim() || job.kind !== 'diagnostic' || job.pool !== pool ||
        !['queued','running','succeeded','failed','interrupted'].includes(job.status)) {
      throw new Error(deckT("未能读取完整响应，请核对结果。"));
    }
    diagnosticRequestIds.delete(pool);
    const jobs = operationsPayload?.jobs || [];
    renderOperations({ ...(operationsPayload || {}), jobs: [job, ...jobs.filter(item => item.id !== job.id)] });
    if (workspaceView === 'pools' && workspacePool === pool && !document.hidden &&
        !els.modalBackdrop.classList.contains('open')) window.workspaceNavigate?.('history');
    await loadOperations();
  } catch (err) {
    if (managementAccessBlocked || epoch !== managementAccessEpoch || err?.name === 'ManagementAccessChanged') return;
    els.operationsStatus.textContent = deckT("诊断提交待确认：{0}", err.message);
    void loadOperations();
  } finally {
    if (!managementAccessBlocked && epoch === managementAccessEpoch) {
      pendingDiagnostics.delete(pool);
      document.querySelectorAll('[data-diagnostic]').forEach(button => {
        if (button.dataset.diagnostic !== pool) return;
        const running = (operationsPayload?.jobs || []).some(job => String(job.pool) === pool && ['queued', 'running'].includes(job.status));
        button.disabled = running;
        updateControl(button, 'activity', running ? deckT("检查中") : deckT("检查接口"), running);
      });
    }
  }
}

function priceHealth(price) {
  const models = Array.isArray(price.pending) ? price.pending : [];
  const unprotected = models.length > 0 && price.protected !== true;
  const failure = price.catalogOk === false || price.currencyError || unprotected ||
    (price.ok === false && (price.checkedAt || !price.attempt || price.attempt === 'failed'));
  const attempt = {
    skipped: deckT("本次已跳过"), running: deckT("刷新中"), interrupted: deckT("刷新中断"),
    unchecked: deckT("本次未确认"), unknown: deckT("暂无可靠记录"), waiting: deckT("等待首次刷新")
  }[price.attempt];
  const expired = price.refreshedAt ? deckT("目录已过期") : deckT("暂无有效目录");
  const issue = price.catalogOk === false ? deckT("目录刷新失败") : price.currencyError ? deckT("币种异常") :
    unprotected ? deckT("保护状态待核对") : deckT("价格校验失败");
  const status = failure ? issue : price.stale ? expired : attempt ||
    (price.ok && price.refreshedAt ? deckT("已校验") : deckT("暂无可靠记录"));
  const source = {scheduled: deckT("定时刷新"), manual: deckT("手动刷新"), external: deckT("外部调度")}[price.source];
  const last = price.refreshedAt ? deckT("最近有效目录 {0}", fmtShortTs(price.refreshedAt)) : '';
  const check = price.sampledAt ? deckT("本池校验 {0}", fmtShortTs(price.sampledAt)) :
    price.checkedAt ? deckT("回执时间 {0}", fmtShortTs(price.checkedAt)) : '';
  const info = [price.attemptAt || price.checkedAt ? source || deckT("来源未知") : '',
    attempt && attempt !== status ? attempt : '', check, last, price.stale && status !== expired ? expired : ''].filter(Boolean);
  const coverage = Number.isInteger(price.covered) && Number.isInteger(price.available)
    ? deckT("校验时的模型价格覆盖 {0} / {1}", fmtNumber(price.covered), fmtNumber(price.available)) : '';
  const limit = price.protected ? deckT("已限制调用") : deckT("保护状态待核对");
  const pending = models.length ? deckT("待定价 {0} 个", fmtNumber(models.length)) + ' · ' + limit : '';
  return {status, bad: failure || price.stale || ['unchecked','interrupted'].includes(price.attempt),
    stamp: fmtShortTs(attempt && price.attemptAt || price.checkedAt || price.refreshedAt),
    note: `<div><b>${deckT("Billing 价格")} · ${escapeHtml(status)}</b>
      ${info.length ? '<p>' + escapeHtml(info.join(' · ')) + '</p>' : ''}
      ${coverage ? '<p>' + escapeHtml(coverage) + '</p>' : ''}
      ${pending ? '<p>' + escapeHtml(pending) + '</p><ul>' + models.map(name => '<li>' + escapeHtml(name) + '</li>').join('') + '</ul>' : ''}
      <p>${deckT("仅核对当时的模型目录和价格。实际调用还受上游、路由和额度限制。")}</p></div>`};
}

const incidentFormatter = () => deckLocale.dateTime({
  ...opsTimeOptions, month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', second:'2-digit',
});
let incidentTime = incidentFormatter();
function applyDeckZone(zone) {
  if (!deckResetNotice.setZone(zone)) return;
  opsTimeOptions.timeZone = deckResetNotice.zone();
  pageTime = timeFormats(opsTimeOptions.timeZone);
  incidentTime = incidentFormatter();
  deckResetNotice.render();
}

function fmtIncident(start, end) {
  const first = timestampDate(start), last = timestampDate(end);
  if (!first) return '—';
  if (!last || last <= first) return incidentTime.format(first);
  return incidentTime.formatRange ? incidentTime.formatRange(first, last)
    : incidentTime.format(first) + ' – ' + incidentTime.format(last);
}

function serviceEvidence(history, pool = '') {
  const cases = history.cases || [];
  const stage = history.coverage || (history.catchingUp ? 'backfill' : history.available ? 'current' : '');
  const ready = history.available && stage === 'current';
  const pending = ready ? '' : ({
    backfill: deckT("正在补齐记录"), catchup: deckT("正在追赶最新记录"),
    failed: deckT("记录读取失败"), stale: deckT("记录未更新"),
    pending: deckT("等待读取记录"), empty: deckT("未见模型请求样本")
  }[stage] || deckT("暂无可核实的近期样本"));
  const gap = history.shortened ? deckT("优先读取近期记录，较早时段有缺口")
    : history.hasGap || (history.partial && !history.limited && !cases.some(item => item.crossesWindow))
      ? deckT("记录覆盖不完整") : '';
  const details = [pending,
    history.processedAt && deckT("已处理到约 {0}", fmtShortTs(history.processedAt)),
    history.through && deckT("已核对至 {0}", fmtShortTs(history.through)),
    history.lagMinutes && deckT("落后约 {0} 分钟", fmtNumber(history.lagMinutes)),
    history.lastSample && deckT("最近请求 {0}", fmtShortTs(history.lastSample)),
    gap, history.limited && deckT("仅保留最近 24 起")].filter(Boolean);
  const signals = cases.map(item => {
    const status = (ready && item.repeated && item.status === 'active' && deckT("反复异常")) || (ready && {
      active: deckT("请求异常"), waiting: deckT("待验证恢复"), recovered: deckT("已恢复")
    }[item.status]) || deckT("状态待核实");
    const codes = Object.entries(item.codes || {}).filter(([code]) => /^[2-5][0-9]{2}$/.test(code))
      .map(([code,n]) => `<li>${code} × ${fmtNumber(n)}</li>`).join('');
    const observed = [];
    if (ready && item.status !== 'unknown') {
      const recovered = item.status === 'recovered' && item.recoveredAt;
      const streak = item.streakAt || recovered;
      if (streak) observed.push(deckT("{0} 已连续收到 3 次 2xx", fmtIncident(streak)));
      if (item.repeated && recovered) observed.push(deckT("{0} 满足稳定条件", fmtIncident(recovered)));
      if (item.repeated && !recovered && Number.isInteger(item.verifyFrom) && item.verifyFrom > item.end) {
        observed.push(history.through >= item.verifyFrom
          ? deckT("已到核验时间，仍需后续成功请求确认恢复。")
          : deckT("最早可在 {0} 确认恢复，届时仍需成功请求。", fmtIncident(item.verifyFrom)));
      }
    }
    const hint = item.retrySeconds && item.waitAt
      ? deckT("{0} 同期上游建议等待 {1} 秒，仅供对照。", fmtIncident(item.waitAt), fmtNumber(item.retrySeconds)) : '';
    const elapsed = hint && ready && item.status === 'waiting' &&
      history.through >= item.waitAt + item.retrySeconds ? deckT("等待期已过，恢复仍待验证。") : '';
    return `<div class="service-case">
      <b>${status} · ${deckT("5xx {0} / {1} 次请求", fmtNumber(item.failures), fmtNumber(item.requests))}</b>
      <p>${deckT("首末异常 {0}", fmtIncident(item.start, item.end))}${item.crossesWindow ? ' · ' + deckT("含窗口前记录") : ''}${item.historical ? ' · ' + deckT("历史补录，未补发告警") : ''}</p>
      <ul>${codes}</ul>
      ${observed.length ? `<p>${observed.join(' · ')}</p>` : ''}
      ${hint ? `<p>${hint}${elapsed ? ' ' + elapsed : ''}</p>` : ''}
    </div>`;
  });
  const latest = cases[0];
  const summary = pending || (latest?.status === 'active' ? (latest.repeated ? deckT("反复异常") : deckT("请求异常"))
    : latest?.status === 'waiting' ? deckT("待验证恢复")
    : gap || history.limited ? deckT("记录覆盖不完整")
    : latest ? deckT("近 24 小时 {0} 起异常", fmtNumber(cases.length)) : '');
  const older = cases.length > 1 ? `<details class="deck-notes" data-detail-id="history-${escapeHtml(pool)}">
    <summary>${deckT("更早的 {0} 起异常", fmtNumber(cases.length - 1))}${controlIcon('chevron-down')}</summary>
    ${signals.slice(1).join('')}</details>` : '';
  const note = `<div class="service-history"><b>${deckT("CPA 请求异常 · 近 24 小时")}</b>
    ${details.length ? `<p>${details.join(' · ')}</p>` : ''}
    ${signals[0] || (ready ? `<p>${deckT("现有样本未见集中异常")}</p>` : '')}${older}
    ${latest ? `<details class="deck-notes" data-detail-id="criteria-${escapeHtml(pool)}">
      <summary>${deckT("异常与恢复判定")}${controlIcon('chevron-down')}</summary>
      <p>${deckT("仅看 CPA 记录的模型请求。5 分钟内 3 次 5xx 记为一起，按首末异常之间的请求统计，连续 3 次 2xx 才确认恢复。")}${cases.some(item => item.repeated) ? ' ' + deckT("短期复发会合并，需在末次异常 5 分钟后仍观察到连续成功。") : ''}</p>
    </details>` : ''}</div>`;
  return {summary, note};
}

function renderHealth(stack) {
  const gateway = stack.httpHealth;
  const upstream = stack.recentHealth;
  const price = stack.billingRefresh;
  const evidence = stack.serviceHistory && serviceEvidence(stack.serviceHistory, stack.id);
  if (!gateway && !upstream && !price && !evidence) return '';
  const cards = [], notes = [];
  function metric(group, label, value, caption, tone = '') {
    cards.push(`<div class="signal ${group} ${tone}">
      <span class="signal-name"><span>${escapeHtml(label)}</span>${caption ? `<span class="signal-context">${escapeHtml(caption)}</span>` : ''}</span>
      <strong>${escapeHtml(value)}</strong></div>`);
  }
  if (gateway) {
    const count = Number(gateway.sampleSize || 0);
    const client = Number(gateway.clientErrors || 0);
    const server = Number(gateway.serverErrors || 0);
    const interrupted = gateway.cancelled ? deckT("（含 499 中断 {0}）", fmtNumber(gateway.cancelled)) : '';
    const sampled = gateway.available && count > 0;
    metric('http-health', deckT("网关 HTTP 失败率"), sampled ? fmtPercent(100 * (client + server) / count) : '—',
      sampled ? deckT("近 {0} 次请求", fmtNumber(count))
        : gateway.available ? deckT("暂无请求样本") : deckT("暂时无法读取"), sampled && server ? 'bad' : '');
    notes.push(`<div><b>${deckT("网关请求")}</b><p>${deckT("{0}\n      按最近最多 100 次 API POST 的最终状态统计，无法识别返回 200 后的流式中断。", sampled ? '4xx ' + fmtNumber(client) + interrupted + ' · 5xx ' + fmtNumber(server) + deckT('。') : '')}</p></div>`);
  }
  if (upstream) {
    const count = Number(upstream.errorEvents || 0);
    const minutes = fmtNumber(upstream.windowMinutes || 15);
    const reasons = (upstream.categories || []).filter(item => item.count > 0)
      .map(item => `${item.label} ${fmtNumber(item.count)}`).join(' · ');
    const caveat = upstream.timeUnverified ? deckT("· 部分时间待核实")
      : upstream.truncated ? deckT("· 采样已达上限") : '';
    const sampled = upstream.available && (!caveat || count > 0);
    const value = sampled ? (caveat ? '≥ ' : '') + fmtNumber(count) : '—';
    const windowText = upstream.available || caveat
      ? [deckT("近"),minutes,deckT("分钟"),caveat].filter(Boolean).join(' ') : deckT("暂时无法读取");
    metric('upstream-health', deckT("上游错误事件"), value, windowText, count && sampled ? 'warn' : '');
    const at = upstream.lastError?.at;
    const stamp = sampled && count && Number.isSafeInteger(at) && at > 0 ? fmtIncident(at) : '';
    const time = !stamp ? '' : caveat
      ? deckT("样本内最近一条时间已核实的上游记录 {0}",stamp)
      : deckT("最近一条上游记录 {0}",stamp);
    const history = stack.serviceHistory;
    const match = time && history?.available && (!history.coverage || history.coverage === 'current') &&
      history.cases?.find(item=>item.start <= at && at <= item.end);
    const note = match
      ? deckT("与 {0} 的请求异常同期。上游记录可能含重试，两处数量不能相加，时间重合也不能确定原因。",fmtIncident(match.start,match.end))
      : upstream.note || deckT("事件可能包含重试，不能据此推算最终失败率。");
    const detail = sampled ? reasons || (!count && deckT("近期未记录上游错误")) : deckT("暂无数据");
    notes.push(`<div><b>${deckT("上游事件")}</b><p>${escapeHtml([time,detail].filter(Boolean).join(' · '))}</p>
      <p>${escapeHtml(note)}</p></div>`);
  }
  if (price) {
    const health = priceHealth(price);
    metric('billing-refresh', deckT("Billing 价格"), health.status, health.stamp, health.bad ? 'bad' : '');
    notes.push(health.note);
  }
  if (evidence) notes.unshift(evidence.note);
  return `<section class="pool-health" aria-label="${deckT("运行概况")}">
    <h3>${deckT("运行概况")}</h3>
    ${cards.length ? `<div class="signal-grid">${cards.join('')}</div>` : ''}
    <details data-detail-id="health-${escapeHtml(stack.id)}" class="deck-notes">
      ${poolDisclosure(deckT("查看运行明细"), escapeHtml(evidence?.summary || ''))}
      <div class="signal-details">${notes.join('')}</div>
    </details>
  </section>`;
}

function renderPoolOperations(stacks) {
  const target = document.getElementById('workspacePoolSummary');
  if (!target) return;
  const markup = stacks.map(stack => {
    if (stack.unavailable) return '';
    return `<article class="operation-stack-row" id="operations-pool-${encodeURIComponent(stack.id)}" data-operations-pool="${escapeHtml(stack.id)}">
      <div class="operation-stack-main">
        ${deckOptions.standalone || !deckFeature('diagnostics') || !deckAllows('diagnostics') ? "" : renderCompatibility(stack)}
        ${servicePanel(stack)}
      </div>
    </article>`;
  }).join('') || `<div class="empty">${deckT("服务数据尚未读取。")}</div>`;
  if (lastMarkup.get(target) === markup) return;
  const opened = new Set([...target.querySelectorAll('details[open][data-detail-id]')].map(node => node.dataset.detailId));
  const issues = new Set([...target.querySelectorAll('details[data-issue]')].map(node => node.dataset.detailId));
  const focused = document.activeElement;
  const actionKey = focused?.dataset.action;
  const section = focused?.closest('details')?.dataset.detailId;
  const focusIndex = target.contains(focused) ? [...target.querySelectorAll('button,a,summary,select')].indexOf(focused) : -1;
  setMarkup(target, markup);
  target.querySelectorAll('details[data-detail-id]').forEach(node => {
    const id = node.dataset.detailId;
    node.open = opened.has(id) || (node.hasAttribute('data-issue') && !issues.has(id));
  });
  if (focusIndex >= 0 && !focused.isConnected) {
    const next = actionKey ? [...target.querySelectorAll('[data-action]')].find(n => n.dataset.action === actionKey)
      : section && focused.matches('summary') ? [...target.querySelectorAll('summary')].find(n => n.parentElement.dataset.detailId === section)
      : target.querySelectorAll('button,a,summary,select')[focusIndex];
    next?.focus({preventScroll:true});
  }
}

function renderDeckUsage(stack) {
  const u = stack.keyUsage;
  const pool = deckPool(stack.id);
  if (pool?.ledger === false) {
    const keys = Number.isInteger(stack.apiKeyCount) ? deckT("{0} 把 Key", fmtNumber(stack.apiKeyCount)) : deckT("Key 数量未知");
    const scope = pool.writable ? deckT("可管理 Key") : deckT("Key 只读");
    const sources = ['CPA v8', pool.billing && 'Billing', pool.keeper && 'Usage Keeper'].filter(Boolean);
    return `<div class="deck-connection"><div><strong>${keys}</strong><span>${scope}</span></div>
      <span>${sources.join(' · ')}</span></div>`;
  }
  if (!u?.available) return `<p class="quota-status-line data-unavailable">${deckT("暂时无法读取 Billing 账本。")}</p>`;
  return '<div class="deck-usage">' + [u.usage24h, u.usage72h].map((v,i) =>
    `<div><span>${deckT("近 {0} 小时 · 记账金额", i ? 72 : 24)}</span><b>` +
    escapeHtml(fmtUsageMoney(v)) + (v.money?.complete === false ? ' *' : '') +
    '</b><small>' + deckT("{0} 次请求 · {1} Token",fmtNumber(v.requests),fmtNumber(v.totalTokens)) +
    '</small></div>').join('') + '</div>' +
    (u.usage72h?.money?.complete === false ? `<small>${deckT("* 存在缺价或异常记录")}</small>` : '');
}
function canEditPoolProfile() {
  return httpsAccess && deckOptions.managed === true && deckOptions.poolEdit === true && deckAllows('poolEdit');
}

async function editPoolProfile(pool) {
  const slug = poolSlugById[pool];
  const epoch = managementAccessEpoch;
  const active = () => slug && epoch === managementAccessEpoch && canEditPoolProfile() &&
    workspaceView === 'pools' && workspacePool === pool && poolSlugById[pool] === slug;
  if (!active() || modalMutationPending || document.hidden) return;
  const show = html => openModal(deckT("编辑本池资料"), deckPool(pool).name, html, pool);
  const note = text => show(`<p class="modal-note" role="status">${escapeHtml(text)}</p>`);
  const unknown = deckT("无法确认号池任务状态，请刷新查看进度");
  async function request(fields) {
    const {ok, status, data} = await fetchWithTimeout(`/ops-pool-api/${slug}/profile`, {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pool, ...fields})
    }, 18000);
    if (!ok || status !== (fields.phase === 'apply' ? 202 : 200) ||
        data?.ok !== true || data.result?.pool !== pool) return null;
    return data.result;
  }
  note(deckT("正在读取…"));
  const pending = els.modalBody.firstElementChild;
  const initial = await request({phase:'read'}).catch(() => null);
  if (!pending.isConnected || !active()) return;
  if (!initial?.version) return note(unknown);
  show(`<form class="key-form pool-profile" autocomplete="off">
    <label><span>${deckT("显示名称")}</span><input name="displayName" required maxlength="40"></label>
    <label><span>${deckT("说明（选填）")}</span><input name="summary" maxlength="100"></label>
    <p class="modal-note">${deckT("本次只修改名称和简介，接入地址不变。名称会用于已开放的公开页。")}</p>
    <p class="form-feedback" role="status"></p>
    <button class="btn btn-primary" type="submit">${deckT("预览")}</button>
  </form>`);
  const form = els.modalBody.firstElementChild;
  const submit = form.querySelector('button');
  const feedback = form.querySelector('[role=status]');
  const {displayName, summary} = form.elements;
  displayName.value = initial.displayName;
  summary.value = initial.summary;
  let preview;
  form.oninput = () => {
    preview = null;
    feedback.textContent = '';
    submit.textContent = deckT("预览");
    submit.disabled = displayName.value.trim() === initial.displayName && summary.value.trim() === initial.summary;
  };
  form.oninput();
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled || modalMutationPending || document.hidden || !active() || !form.isConnected) return;
    const values = {displayName:displayName.value.trim(), summary:summary.value.trim(), version:initial.version};
    const apply = preview && Object.entries(values).every(([key,value]) => preview[key] === value);
    if (apply) modalMutationPending = els.modalClose.disabled = true;
    submit.disabled = displayName.readOnly = summary.readOnly = true;
    feedback.textContent = apply ? deckT("正在提交…") : deckT("正在读取…");
    let result;
    try {
      result = await request(apply
        ? {...values, phase:'apply', ticket:preview.ticket, expires:preview.expires}
        : {...values, phase:'preview'});
    } catch {} finally {
      if (apply) modalMutationPending = els.modalClose.disabled = false;
    }
    if (!form.isConnected || !active()) return;
    if (!apply) {
      submit.disabled = displayName.readOnly = summary.readOnly = false;
      if (!result?.ticket || !Object.entries(values).every(([key,value]) => result[key] === value)) {
        feedback.textContent = deckT("未通过预览。请核对名称和简介，或重新打开并读取最新资料。");
        return;
      }
      preview = result;
      displayName.value = result.displayName;
      summary.value = result.summary;
      feedback.textContent = deckT("已核对本池资料。修改任一字段会重新预览。");
      submit.textContent = deckT("确认保存");
      submit.focus();
      return;
    }
    if (!result?.jobId) return note(unknown);
    feedback.textContent = deckT("操作已提交，正在读取执行结果");
    for (const delay of [600,1200,2400,4000]) {
      await new Promise(done => setTimeout(done, delay));
      if (!form.isConnected || !active()) return;
      if (document.hidden) break;
      const row = await request({phase:'read', jobId:result.jobId}).catch(() => null);
      if (!form.isConnected || !active()) return;
      if (row?.jobId !== result.jobId || row.status === 'failed') break;
      if (row.status === 'succeeded' && row.displayName === values.displayName && row.summary === values.summary) {
        note(deckT("号池已更新，内外页目录已同步"));
        void verifyManagementAccess().then(ok => { if (ok && active()) void load(true); });
        return;
      }
    }
    note(unknown);
  };
}

document.addEventListener('click', event => {
  const trigger = event.target.closest('[data-edit-profile]');
  if (trigger?.isConnected) void editPoolProfile(trigger.dataset.editProfile);
});

function renderStacks(stacks) {
  const render = stack => {
    const {condition, label} = deckPoolStatus(stack.poolStatus);
    if (stack.unavailable) return `<article class="stack-row" id="pool-${encodeURIComponent(stack.id)}">
      <div class="stack-main"><div class="stack-heading"><h3>${escapeHtml(stack.name)}</h3>
        <div class="stack-status neutral">${escapeHtml(label)}</div></div>
        <p class="empty">${deckT("暂时无法读取本池信息，将在下次同步时重试。")}</p></div></article>`;
    return `<article class="stack-row ${condition === 'bad' ? 'is-bad' : ''}" id="pool-${encodeURIComponent(stack.id)}">
      <div class="stack-main">
        <div class="stack-heading"><div class="stack-title"><span class="status-dot ${condition}"></span>
          <h3>${escapeHtml(stack.name)}</h3>
          ${canEditPoolProfile() ? `<button type="button" class="copy-chip" data-edit-profile="${escapeHtml(stack.id)}"
            title="${deckT("编辑本池资料")}" aria-label="${deckT("编辑本池资料")}">${controlIcon('pencil')}</button>` : ''}</div>
          ${poolEndpoint(stack)}
          <div class="stack-status ${condition}">${escapeHtml(label)}</div></div>
        <div data-pool-content="pools">
          ${renderQuotaSummary(stack)}
          ${renderHealth(stack)}
          ${deckOptions.standalone ? renderDeckUsage(stack) : ''}
        </div>
        <div data-pool-content="usage">${workspaceView === 'usage' && String(stack.id) === workspacePool ? renderKeyUsage(stack) : ''}</div>
      </div>
    </article>`;
  };
  renderStackMarkup(els.stackList, stacks.map(stack => ({id:'pool-' + encodeURIComponent(stack.id), markup:render(stack)})));
}

function renderAlerts(alerts) {
  if (scopedAdmin) {
    alerts = (alerts || []).filter(item => String(item.target) === scopedPoolId || item.scope === scopedPoolName);
    scopedAlertPanel.hidden = !alerts.length;
  }
  if (!alerts.length) {
    setMarkup(els.alertList, `<div class="quiet-state">
      <strong>${deckT("暂无告警")}</strong>
    </div>`);
    return;
  }

  const rows = new Map();
  for (const alert of alerts) {
    rows.set(JSON.stringify([alert.target,alert.severity,alert.title,alert.detail]),alert);
  }
  const notices = [], failures = [], warnings = [];
  for (const alert of rows.values()) {
    if (alert.severity === 'bad') failures.push(alert);
    else if (alert.kind === 'host-note') notices.push(alert);
    else warnings.push(alert);
  }
  const render = alert => {
    const tone = alert.severity === 'bad' ? 'bad' : 'warn';
    return `<div class="alert-row ${tone}">
      <span aria-hidden="true" class="status-dot ${tone}"></span>
      <div><strong>${escapeHtml(alert.title)}</strong>${alert.detail ? `<p>${escapeHtml(alert.detail)}</p>` : ''}</div>
    </div>`;
  };
  const opened = els.alertList.querySelector('.host-notes')?.open;
  const noticesHtml = notices.length ? `<details class="host-notes deck-notes" ${opened ? 'open' : ''}><summary>
    ${deckT("主机提醒 · {0} 项",fmtNumber(notices.length))}${controlIcon('chevron-down')}</summary>${notices.map(render).join('')}</details>` : '';
  setMarkup(els.alertList, failures.map(render).join('') + warnings.map(render).join('') + noticesHtml);
}

function renderResources(data) {
  const system = data.system || {};
  const cpu = system.cpu || {};
  const mem = system.memory || {};
  const disk = system.disk || {};
  const inodes = system.inodes || {};
  const swap = system.swap || {};
  const services = system.services || {};
  const risks = system.risks || {};
  const tcp = system.tcp || {};
  const load1 = ((data.host || {}).loadavg || [0])[0] || 0;

  els.cpuText.textContent = cpu.usedPct != null ? `${cpu.usedPct}%` : '--';
  pct(els.cpuBar, cpu.usedPct);
  els.cpuMsg.textContent = cpu.cores ? deckT("CPU {0} 核 · 1m load {1}", cpu.cores, load1) : `1m load ${load1}`;

  const memoryAvailable = mem.available ?? (mem.total != null && mem.used != null ? Math.max(0, mem.total - mem.used) : null);
  els.memText.textContent = fmtResourceBytes(memoryAvailable);
  pct(els.memBar, mem.usedPct);
  els.memMsg.textContent = mem.totalText ? deckT("总计 {0} · 已用 {1}", mem.totalText, fmtPercent(mem.usedPct)) : '--';

  els.diskText.textContent = disk.usedPct != null ? `${disk.usedPct}%` : '--';
  pct(els.diskBar, disk.usedPct);
  const diskAvailable = disk.available ?? disk.free;
  els.diskMsg.textContent = disk.totalText ? (diskAvailable != null ? deckT("可用 {0} / 共 {1}", fmtResourceBytes(diskAvailable), disk.totalText) : deckT("已用 {0} / 共 {1}", disk.usedText || '--', disk.totalText)) : '--';

  els.inodeText.textContent = inodes.usedPct != null ? `${inodes.usedPct}%` : '--';
  pct(els.inodeBar, inodes.usedPct);
  els.inodeMsg.textContent = inodes.free != null ? deckT("{0} 个索引可用", fmtNumber(inodes.free)) : '--';

  els.swapText.textContent = swap.usedPct != null ? `${swap.usedPct}%` : '--';
  pct(els.swapBar, swap.usedPct);
  els.swapMsg.textContent = swap.usedText && swap.totalText ? `${swap.usedText} / ${swap.totalText}` : deckT("未启用或无使用");

  els.loadText.textContent = cpu.loadPerCore != null ? String(cpu.loadPerCore) : String(load1);
  pct(els.loadBar, cpu.load1Pct);
  els.loadMsg.textContent = cpu.cores ? deckT("1m load {0} ÷ {1} 核；≈1 表示满载", load1, cpu.cores) : deckT("1m load；≈1 表示单核满载");

  els.serviceText.textContent = tcp.total != null ? fmtNumber(tcp.total) : '--';
  pct(els.serviceBar, tcp.pressurePct || 0);
  els.serviceMsg.textContent = tcp.total != null
    ? deckT("已建立 {0} · 监听 {1} · TIME_WAIT {2}", fmtNumber(tcp.established || 0), fmtNumber(tcp.listen || 0), fmtNumber(tcp.timeWait || 0))
    : '--';

  const warningCount = risks.warningCount ?? 0;
  els.riskText.textContent = `${warningCount}`;
  pct(els.riskBar, Math.min(100, warningCount / 120 * 100));
  els.riskMsg.textContent = deckT("{0} 分钟 warning · UFW {1}", risks.windowMinutes || 15, risks.ufwBlocked || 0);
  const detailIssue = Number(inodes.usedPct || 0) >= 85 || Number(swap.usedPct || 0) >= 75
    || Number(cpu.load1Pct || 0) >= 90 || Number(tcp.pressurePct || 0) >= 85;
  els.hostDetails.dataset.hasIssue = String(detailIssue);
  els.hostDetailStatus.hidden = !detailIssue;
  els.hostDetailStatus.textContent = detailIssue ? deckT("有指标需关注") : '';
  els.hostDetailStatus.classList.toggle('warn', detailIssue);
}

async function fetchWithTimeout(url, opts = {}, timeoutMs = 6000) {
  const managed = managementRequestUrl(url);
  if (managed && managementAccessBlocked) throw managementAccessError();
  if (managed && renewalPending) {
    throw new Error(deckT("请先完成登录续签，再重试。"));
  }
  const epoch = managementAccessEpoch;
  const ctrl = new AbortController();
  if (managed) managementRequests.add(ctrl);
  const timer = setTimeout(() => ctrl.abort(new Error(deckT("操作超时，请核对结果。"))), timeoutMs);
  try {
    if (deckOptions.standalone && opts.method === 'POST') {
      opts.headers = {...opts.headers, 'X-Deck-Request':'1'};
    }
    const response = await fetch(url, { ...opts, ...(managed ? {redirect: 'manual'} : {}), signal: ctrl.signal });
    if (managed && response.type === 'opaqueredirect') {
      if (!renewalPending) await verifyManagementAccess();
      throw new Error(deckT("请确认登录状态后重试。"));
    }
    const data = await response.json().catch(() => {
      // Browser parse errors can include a fragment of a private response.
      if (response.ok) throw new Error(deckT("未能读取完整响应，请核对结果。"));
      return {ok:false, error:`HTTP ${response.status}`};
    });
    if (managed && !renewalPending && [401, 403, 404].includes(response.status)) await verifyManagementAccess();
    // An unchanged status or a freshly reloaded directory can be the first
    // response after a personal grant changes. Keep the common path local.
    if (managed && epoch === managementAccessEpoch && accessRevision && data?.accessRevision &&
        accessRevision !== data.accessRevision && !managementAccessBlocked) {
      if (!await verifyManagementAccess() || accessRevision !== data.accessRevision) throw managementAccessError();
    }
    if (managed && (epoch !== managementAccessEpoch || managementAccessBlocked)) throw managementAccessError();
    return { ok: response.ok, status: response.status, data: deckLocale.payload(data, deckOptions.demo) };
  } finally {
    clearTimeout(timer);
    managementRequests.delete(ctrl);
  }
}

function statusPaused() {
  return document.hidden || renewalPending || (accessCheck && document.body.classList.contains('access-pending'));
}

// Display choices and stale-write protection belong to one authorized pool.
const poolNotices = (() => {
  const open = document.getElementById('poolDisplayButton');
  const panel = document.getElementById('poolDisplay');
  const bar = document.querySelector('.topbar');
  const preview = document.getElementById('poolDisplayPreview');
  const state = document.getElementById('poolDisplayState');
  const name = document.getElementById('poolDisplayName');
  const feedback = document.getElementById('poolNoticeStatus');
  const weekly = option('Weekly', 'weeklyVisibility', 'weekly');
  const notice = option('Notice', 'tibosay', 'notice');
  const options = [weekly, notice];
  const pageLinks = new Set();
  const limits = ['amount','remaining','concurrency'];
  const fields = [
    ['Page', deckT("访问与状态"), [
      ['page', deckT("允许匿名访问")],
      ['status', deckT("号池状态")],
    ]],
    ['Details', deckT("账号概况"), [
      ['counts', deckT("账号数量")],
      ['plans', deckT("套餐类型")],
    ]],
    ['Usage', deckT("用量与排行"), [
      ['summary', deckT("用量汇总")], ['models', deckT("按模型统计")],
      ['ranking', deckT("用量排行榜")],
      ['aliases', deckT("显示成员简称")],
      ['money', deckT("统计金额")],
    ]],
    ['Limit', deckT("排行榜中的成员限额"), [
      ['amount', deckT("预算上限与周期")], ['remaining', deckT("剩余预算")],
      ['concurrency', deckT("并发上限")],
    ]],
  ];
  const compact = [];
  let controlFields = '';
  function buildControls(allowed) {
    const signature = Object.keys(allowed).filter(k => typeof allowed[k] === 'boolean').sort().join(',');
    if (signature === controlFields) return;
    controlFields = signature;
    compact.length = 0;
    for (const [group, title, rows] of fields) {
      const section = document.getElementById('pool' + group + 'Group');
      if (!section) continue;
      section.replaceChildren();
      section.hidden = true;
      if (!rows.some(([key]) => typeof allowed[key] === 'boolean')) continue;
      const heading = document.createElement('h3');
      heading.textContent = title;
      section.append(heading);
      for (const [key, label] of rows) {
        if (typeof allowed[key] !== 'boolean') continue;
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'notice-switch';
        button.dataset.publicField = key;
        button.setAttribute('role','switch');
        button.disabled = button.hidden = true;
        const text = document.createElement('span');
        const caption = document.createElement('strong');
        caption.textContent = label;
        text.append(caption);
        const hint = key === 'money' ? document.createElement('small') : null;
        if (hint) text.append(hint);
        const track = document.createElement('i');
        track.setAttribute('aria-hidden','true');
        button.append(text, track);
        section.append(button);
        const item = {section, key, label, button, hint, route:'display', current:null, uncertain:false};
        button.addEventListener('click', () => toggle(item));
        compact.push(item);
      }
    }
  }
  function settings() { return options.concat(compact); }
  function visibleSetting(item) {
    return item.key !== 'page' && item.current?.enabled === true;
  }
  function hasPage(pool) { return deckOptions.publicPools?.includes(poolSlugById[pool]); }
  function hidePageSettings() {
    for (const item of compact) {
      item.section.hidden = item.button.hidden = item.button.disabled = true;
      item.current = null;
      item.button.removeAttribute('aria-checked');
    }
  }
  function reflectPage(row, pool) {
    const valid = row?.pool === pool && typeof row.published === 'boolean' &&
      typeof row.version === 'string' && /^[0-9a-f]{32}$/.test(row.version) &&
      typeof row.options?.status === 'boolean' && (!Object.hasOwn(row.options,'page') || row.options.page === row.published);
    const wasPublished = pageLinks.has(pool);
    if (valid && row.published) pageLinks.add(pool);
    else pageLinks.delete(pool);
    if (wasPublished !== pageLinks.has(pool)) refreshPoolLinks();
    if (!valid) { hidePageSettings(); return false; }
    buildControls(row.options);
    const ranking = row.options.ranking === true;
    const anyUsage = ranking || row.options.summary === true || row.options.models === true;
    for (const item of compact) {
      const {button,key,hint} = item;
      const enabled = row.options[key];
      const allowed = typeof enabled === 'boolean' && (key !== 'aliases' || ranking) &&
        (!limits.includes(key) || (row.published && ranking));
      const locked = key === 'money' && !anyUsage;
      item.current = allowed && !locked ? {pool, enabled, version:row.version} : null;
      button.hidden = !allowed;
      button.disabled = !item.current;
      if (hint) {
        hint.textContent = locked ? deckT("先开启一项用量展示。")
          : ranking ? deckT("隐藏金额时按请求次数排名。") : '';
        button.toggleAttribute('data-locked', locked);
      }
      button.removeAttribute('aria-disabled');
      if (allowed) button.setAttribute('aria-checked',String(enabled));
      else button.removeAttribute('aria-checked');
    }
    for (const section of new Set(compact.map(item => item.section))) {
      section.hidden = !section.querySelector('button:not([hidden])');
    }
    return true;
  }
  function confirmChange(item) {
    const {key, label} = item;
    const {enabled} = item.current;
    if (key === 'page' && !enabled) {
      const selected = compact.filter(visibleSetting).map(o => o.label);
      if (weekly.current?.enabled) selected.push(deckT("公开精确周额度"));
      if (notice.current?.enabled) selected.push(deckT("Codex 额外重置预告"));
      const summary = selected.length ? selected.join(' · ') : deckT("尚未选择公开内容");
      return window.confirm(deckT("允许任何人访问 {0} 的公开页？\n{1}\n也可以先取消，调整下方选项后再开放。", name.textContent, summary));
    }
    if ((key === 'page' || key === 'ranking') && enabled) {
      return window.confirm(deckT("关闭“{0}”并取消本池所有成员限额的公开显示？重新开放时需要单独设置限额展示。", label));
    }
    if (key === 'ranking' && !enabled && pageLinks.has(shownPool)) {
      return window.confirm(deckT("重新开放排行榜？访客将能查看成员用量，成员简称沿用上次设置。"));
    }
    if (!enabled && (limits.includes(key) || key === 'aliases')) {
      const warning = deckT("在 {0} 的公开排行榜上显示“{1}”？任何访客均可查看。", name.textContent, label);
      return window.confirm(['amount','remaining'].includes(key)
        ? warning + '\n' + deckT("同时公开预算上限和余额可推算本期已用金额。") : warning);
    }
    return true;
  }
  let saving = false, serial = 0, checkedAccess = false, shownPool = '';

  function option(id, field, route) {
    const host = document.getElementById('pool' + id + 'Setting');
    const button = document.getElementById('pool' + id + 'Toggle');
    const item = {host, button, field, route, current:null, uncertain:false};
    button?.addEventListener('click', () => toggle(item));
    return item;
  }
  function offered(item, pool) {
    if (!pool || !item.button) return false;
    if (item.key) return hasPage(pool) && !item.button.hidden;
    if (!item.host) return false;
    if (item === notice) return deckOptions.tibosay === true;
    return Array.isArray(deckOptions.weeklyPools) && deckOptions.weeklyPools.includes(poolSlugById[pool]);
  }
  function available(pool) {
    return !!(pool && open && panel && feedback && name && !deckOptions.demo && httpsAccess &&
      !managementAccessBlocked && (hasPage(pool) || options.some(item => offered(item, pool))));
  }
  function target() {
    if (!['pools','usage','display'].includes(workspaceView)) return '';
    const pool = scopedAdmin ? scopedPoolId :
      (deckPool(workspacePool) || poolDefinitions[workspacePool] || Object.values(poolDefinitions)[0])?.id;
    return available(pool) ? pool : '';
  }
  function renderPreview(unavailable) {
    if (!preview || !state) return;
    const published = pageLinks.has(shownPool);
    const labels = settings().filter(visibleSetting)
      .map(item => item.label || (item === weekly ? deckT("公开精确周额度") : deckT("Codex 额外重置预告")));
    state.textContent = unavailable ? ''
      : !hasPage(shownPool) ? deckT("站点未为本池提供公开页。")
      : published ? deckT("已开放匿名访问")
      : deckT("未开放，可先调整展示内容。");
    const entries = unavailable ? [] : labels.length ? labels : [deckT("尚未选择公开内容")];
    const html = entries.map(label => `<li>${escapeHtml(label)}</li>`).join('');
    if (preview.innerHTML !== html) preview.innerHTML = html;
  }
  function clear() {
    serial++;
    saving = false;
    shownPool = '';
    bar?.removeAttribute('data-notices');
    if (open) open.hidden = !available(workspacePool);
    if (preview) preview.replaceChildren();
    if (state) state.textContent = '';
    if (name) name.textContent = '';
    hidePageSettings();
    for (const item of compact) item.uncertain = false;
    if (managementAccessBlocked) pageLinks.clear();
    if (feedback) feedback.textContent = '';
    for (const item of options) {
      item.current = null;
      item.uncertain = false;
      if (item.host) item.host.hidden = true;
      if (item.button) {
        item.button.disabled = true;
        item.button.removeAttribute('aria-disabled');
        item.button.removeAttribute('aria-checked');
      }
    }
    deckResetNotice.clear();
  }
  function prepare() {
    const pool = target();
    if (pool === shownPool) return pool;
    clear();
    if (!pool) return '';
    shownPool = pool;
    name.textContent = deckPool(pool)?.name || '';
    for (const item of options) if (item.host) item.host.hidden = !offered(item, pool);
    bar?.toggleAttribute('data-notices', offered(notice, pool));
    feedback.textContent = deckT("正在读取状态…");
    open.hidden = false;
    return pool;
  }
  function reread() {
    if (loadPromise) queuedStatus ||= 'notice';
    else void load();
  }
  function navigate() {
    clear();
    if (prepare() && (lastPayload || loadPromise)) reread();
    else if (queuedStatus === 'notice') queuedStatus = null;
  }
  function begin() {
    return {pool:prepare(), serial, started:performance.now(), saving};
  }
  function active(read) {
    return read.serial === serial && !saving && !read.saving;
  }
  function failed(read) {
    if (!active(read) || !read.pool) return;
    if (read.pool !== target()) return navigate();
    receive({}, read);
  }
  async function checkAccess(read) {
    // An older standalone server can reject noticePool before reporting its UI revision.
    if (checkedAccess || !read.pool || !active(read) || read.pool !== target()) return;
    checkedAccess = true;
    await verifyManagementAccess();
  }
  function receive(data, read) {
    if (!active(read)) return;
    if (read.pool !== target()) return navigate();
    if (!read.pool) return;
    let unavailable = hasPage(read.pool) && !reflectPage(data.publicSettings, read.pool);
    for (const item of options) {
      if (!offered(item, read.pool)) continue;
      const row = data[item.field];
      const valid = row?.pool === read.pool && typeof row.enabled === 'boolean' &&
        typeof row.version === 'string' && /^[a-f0-9]{32}$/.test(row.version);
      item.current = valid ? {pool:read.pool, enabled:row.enabled, version:row.version} : null;
      item.button.disabled = !valid;
      item.button.removeAttribute('aria-disabled');
      if (valid) item.button.setAttribute('aria-checked', String(row.enabled));
      else {
        item.button.removeAttribute('aria-checked');
        unavailable = true;
      }
    }
    if (!unavailable) checkedAccess = false;
    name.textContent = deckPool(read.pool)?.name || '';
    renderPreview(unavailable);
    const uncertain = settings().find(item => item.uncertain);
    if (unavailable) {
      feedback.textContent = uncertain ? deckT("上次保存结果未知，部分设置无法读取。请刷新后核对。")
        : deckT("暂时无法读取部分设置，请刷新后重试。");
    } else {
      feedback.textContent = uncertain ? (uncertain.current
        ? deckT("上次提交结果未知，当前显示最新设置。") : deckT("未确认设置结果，请刷新后核对。"))
        : deckT("更改自动保存。");
    }
    deckResetNotice.update(notice.current?.enabled ? data.codexReset : null, read.started);
  }
  async function toggle(item) {
    if (workspaceView !== 'display' || panel.hidden || !item.current || saving || item.current.pool !== target() ||
        !offered(item, shownPool) || renewalPending || statusPaused()) return;
    const {pool, enabled, version} = item.current;
    const slug = poolSlugById[pool];
    if (!slug || (scopedAdmin && slug !== scopedPoolSlug)) return;
    if (!confirmChange(item) || item.current?.version !== version || pool !== target() || statusPaused()) return;
    const guard = ++serial;
    saving = true;
    // Disabling a focused switch moves keyboard focus out of its row. Keep
    // the active control in the tab order until the authoritative reread.
    for (const option of settings()) {
      if (!option.button) continue;
      if (option === item) option.button.setAttribute('aria-disabled', 'true');
      else option.button.disabled = true;
    }
    item.uncertain = false;
    feedback.textContent = deckT("保存中…");
    let result = 'unknown';
    try {
      const res = await fetchWithTimeout('/ops-pool-api/' + slug + '/quota/' + item.route, {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify(item.key ? {pool, version, changes:{[item.key]:!enabled}}
          : {pool, enabled:!enabled, version}),
      });
      if (res.status === 200 && res.data?.ok === true) result = 'saved';
      else if (res.status === 409) result = 'conflict';
    } catch {
      // Check the same pool with a GET. Never replay an uncertain write.
    }
    if (guard !== serial) return;
    if (pool !== target()) return navigate();
    serial++;
    saving = false;
    for (const other of settings()) other.current = null;
    if (item === notice && (result !== 'saved' || enabled)) deckResetNotice.clear();
    item.uncertain = result === 'unknown';
    feedback.textContent = item.uncertain ? deckT("未确认设置结果，请刷新后核对。")
      : result === 'conflict' ? deckT("设置已变化，正在重新读取…") : deckT("正在读取状态…");
    reread();
  }
  return {available, begin, receive, clear, navigate, failed, checkAccess, published:pool => pageLinks.has(pool)};
})();

function load(force = false) {
  if (force) queuedStatus = 'force';
  if (loadPromise || statusPaused()) return loadPromise || Promise.resolve();
  const refresh = queuedStatus === 'force';
  queuedStatus = null;
  loadPromise = readStatus(refresh).finally(() => {
    loadPromise = null;
    if (queuedStatus && !managementAccessBlocked) return load();
  });
  return loadPromise;
}

// A shared status read can replace the snapshot while its page is hidden.
// Coalesce those changes until that page is visible, without retaining a
// previous operator's snapshot or making another request on navigation.
let stacksDirty = false, checksDirty = false, hostDirty = false;
function renderCurrentSnapshot() {
  if (!lastPayload || managementAccessBlocked) return;
  if (workspaceView === 'host' && !scopedAdmin && deckHost() && hostDirty) {
    renderHost(lastPayload);
    renderResources(lastPayload);
    hostDirty = false;
  }
  if (workspaceView !== 'pools' && workspaceView !== 'usage') return;
  const stacks = lastPayload.cliproxyStacks || [];
  if (workspaceView === 'pools' && checksDirty) {
    renderPoolOperations(stacks);
    checksDirty = false;
  }
  if (!stacksDirty) return;
  const list = els.stackList;
  const openDetails = new Set([...list.querySelectorAll('details[open][data-detail-id]')].map(item => item.dataset.detailId));
  const focused = document.activeElement;
  const restore = list.contains(focused) ? rememberFocus(focused) : null;
  const scroll = workspaceView === 'usage' ? [...list.querySelectorAll('.usage-column-list')].map(item => item.scrollTop) : [];
  renderStacks(stacks);
  if (workspaceView === 'usage') {
    applyUsagePeriods(list);
    const saved = usagePositions.get(workspacePool);
    const positions = scroll.length ? scroll : saved?.scroll;
    if (positions) list.querySelectorAll('.usage-column-list').forEach((item, i) => { item.scrollTop = positions[i] || 0; });
    if (!scroll.length && saved?.open) list.querySelector('.usage-explainer')?.setAttribute('open','');
  }
  list.querySelectorAll('details[data-detail-id]').forEach(item => { item.open = openDetails.has(item.dataset.detailId); });
  stacksDirty = false;
  return restore;
}

async function readStatus(force = false) {
  if (managementAccessBlocked) { await verifyManagementAccess(); return; }
  if (renewalPending) return;
  const timeoutMs = force ? 45000 : 20000;
  const read = ++operationsRead;
  const notice = poolNotices.begin();
  try {
    setRefreshBusy('status', true);
    if (force || !lastPayload) {
      els.syncStatus.textContent = lastPayload ? deckT("正在同步 · 上次 {0}", fmtShortTs(lastPayload.generatedAt)) : deckT("正在读取服务状态…");
      els.syncStatus.className = 'sync-status';
    }
    const since = !force && !els.syncStatus.classList.contains('bad') && lastPayload?.snapshotId;
    const ranking = deckOptions.managed ? '&modelRows=summary' : '';
    const selected = notice.pool ? '&noticePool=' + encodeURIComponent(notice.pool) : '';
    const url = `${apiBase}/status?compact=2` + ranking + selected + (force ? `&refresh=1&t=${Date.now()}` : since ? `&since=${encodeURIComponent(since)}` : '');
    const res = await fetchWithTimeout(url, { cache: 'no-store' }, timeoutMs);
    if (res.status === 400 && notice.pool) await poolNotices.checkAccess(notice);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    let data = res.data;
    let zoneOnly = false;
    requireCurrentUi(data);
    if (data.unchanged && since && data.snapshotId === since && data.snapshotId === lastPayload?.snapshotId && data.role === lastPayload.role
        && (!scopedAdmin || (data.scope?.pool === scopedPoolId && data.scope.name === scopedPoolName))) {
      if (data.displayTimeZone && data.displayTimeZone !== lastPayload.displayTimeZone) {
        // Reformat the last authorized snapshot. Ephemeral fields only come from this response.
        const {operations,codexReset,tibosay,weeklyVisibility,publicSettings,...snapshot} = lastPayload;
        data = {...snapshot, ...data, unchanged:false};
        zoneOnly = true;
      } else {
        poolNotices.receive(data, notice);
        // A first snapshot can finish in a hidden tab. On verified return the
        // snapshot may be unchanged even though the directory never opened.
        if (workspaceView === 'upstream' && !activeUpstream) syncUpstreamView();
        window.resumeMemberLimits?.('deferred');
        if (data.operations) renderOperations(data.operations, read);
        else if (!operationsTimer && (pendingDiagnostics.size ||
          operationsPayload?.jobs?.some(job => ['queued', 'running'].includes(job.status)))) void loadOperations();
        return;
      }
    }
    if (data.unchanged || (!scopedAdmin && data.role !== 'full-admin') || (scopedAdmin && (data.role !== 'pool-admin' || data.scope?.pool !== scopedPoolId ||
      !Array.isArray(data.cliproxyStacks) || data.cliproxyStacks.length !== 1 ||
      String(data.cliproxyStacks[0].id) !== scopedPoolId || data.cliproxyStacks[0].name !== scopedPoolName))) {
      await verifyManagementAccess();
      if (managementAccessBlocked) return;
      throw new Error(deckT("号池管理范围未确认，请重新同步。"));
    }
    if ((canManagePools || (httpsAccess && deckOptions.managed)) && Array.isArray(data.cliproxyStacks)) {
      const samePools = () => data.cliproxyStacks.length === (scopedAdmin ? 1 : Object.keys(poolDefinitions).length) &&
        data.cliproxyStacks.every(pool => {
          const expected = poolDefinitions[pool.publicSlug];
          return expected?.id === String(pool.id) && (!scopedAdmin || pool.publicSlug === scopedPoolSlug)
            && (!deckOptions.managed || pool.unavailable || ((!pool.name || pool.name === expected.name)
              && (!pool.publicPath || pool.publicPath === `/${expected.code || pool.publicSlug}/`)));
        });
      if (!samePools()) {
        if (!await verifyManagementAccess()) return;
        if (!samePools()) throw new Error(deckT("号池列表正在更新，请稍后刷新。"));
      }
    }
    if (data.displayTimeZone) applyDeckZone(data.displayTimeZone);
    lastPayload = data;
    stacksDirty = checksDirty = hostDirty = true;
    if (!zoneOnly) statusRevision++;
    restoreLanguageFilters(data.cliproxyStacks || []);
    workspaceSelectPool(workspacePool);
    poolNotices.receive(data, notice);
    actionMap = new Map((canRunServiceActions() ? data.actions || [] : []).map(action => [action.key, action]));
    renderOperations(data.operations || operationsPayload, data.operations ? read : 0);
    if (!zoneOnly && !data.operations) void loadOperations();
    renderAlerts(data.alerts || []);
    els.syncStatus.className = 'sync-status';
    els.syncStatus.textContent = deckT("已同步 · {0}", fmtShortTs(data.generatedAt));
    window.workspaceRender?.(data);
    window.resumeMemberLimits?.('deferred');
  } catch (err) {
    if (managementAccessBlocked || renewalPending || err?.name === 'ManagementAccessChanged') return;
    poolNotices.failed(notice);
    const isAbort = err?.name === 'AbortError' || /timeout|aborted/i.test(String(err?.message || ''));
    const detail = isAbort
      ? deckT("状态读取超过 {0} 秒，已停止本次请求；面板会保留上一轮数据。", Math.round(timeoutMs / 1000))
      : (err.message || deckT("未知错误"));
    const stale = lastPayload ? `<p>${deckT("当前仍显示上一轮成功读取的数据。")}</p>` : '';
    setMarkup(els.alertList, `<div class="alert-row bad"><span class="status-dot bad"></span><div><strong>${deckT("状态加载失败")}</strong><p>${escapeHtml(detail)}</p>${stale}</div></div>`);
    if (scopedAdmin) {
      scopedAlertPanel.hidden = false;
    }
    els.syncStatus.textContent = lastPayload ? deckT("同步失败 · 当前为 {0} 的数据", fmtShortTs(lastPayload.generatedAt)) : deckT("连接失败 · 请点击右上角刷新");
    els.syncStatus.className = 'sync-status bad';
    if (['guide','members','upstream'].includes(workspaceView)) window.workspaceUpdate?.();
    if (!lastPayload) {
      const message = scopedAdmin ? deckT("号池数据尚未读取，请点击右上角刷新。") : deckT("暂时无法获取服务状态，不能据此判断服务器是否异常。");
      setMarkup(els.stackList, `<div class="empty">${escapeHtml(message)}</div>`);
      setMarkup(document.getElementById('peerMembers'), `<p class="operations-empty" role="alert">${deckT("成员加载失败，请点击右上角刷新。")}</p>`);
    }
  } finally {
    setRefreshBusy('status', false);
  }
}

async function triggerAction(actionKey) {
  const action = actionMap.get(actionKey);
  if (!canRunServiceActions() || !action || pendingActions.has(actionKey)) return;
  const epoch = managementAccessEpoch;
  const current = () => epoch === managementAccessEpoch && canRunServiceActions();
  const message = deckT("{0}\n\n{1}\n\n确认执行？", action.title, action.confirm || deckT("该动作会改变远端服务状态。"));
  if (!window.confirm(message)) return;
  pendingActions.add(actionKey);
  const actionButtons = [...document.querySelectorAll('[data-action]')].filter(button => button.dataset.action === actionKey);
  actionButtons.forEach(button => { button.disabled = true; button.setAttribute('aria-busy', 'true'); });
  try {
    const res = await fetchWithTimeout(`${apiBase}/action`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: actionKey }),
    });
    const data = res.data;
    if (!current()) return;
    if (res.status === 409 && data?.error === 'action already running') {
      window.alert(deckT("已有操作正在进行，本次未重复启动。"));
      void loadOperations();
      return;
    }
    if ([400, 401, 403, 404].includes(res.status)) {
      window.alert(deckT("操作未获准，请刷新页面后核对。"));
      return;
    }
    if (!res.ok || data?.ok !== true || data.started !== true) throw new Error();
    els.operationsStatus.textContent = deckT("操作已提交，正在读取执行结果");
    void loadOperations();
    setTimeout(() => { if (current()) void load(); }, 1200);
  } catch {
    if (!current()) return;
    window.alert(deckT("结果待核实，请先查看服务状态及操作记录，勿重复提交。"));
    void loadOperations();
  } finally {
    if (!current()) return;
    pendingActions.delete(actionKey);
    document.querySelectorAll('[data-action]').forEach(button => {
      if (button.dataset.action === actionKey) { button.disabled = false; button.removeAttribute('aria-busy'); }
    });
  }
}

async function reloadAfterMutation() {
  // A read started before the change may still be returning the previous snapshot.
  if (loadPromise) await loadPromise;
  if (!managementAccessBlocked) await load();
}

function mayRefreshQuota(pool) {
  return !deckOptions.demo && deckAllows('refresh') && (deckOptions.standalone
    ? deckPool(pool)?.keeperRefresh === true : deckFeature('quota_refresh'));
}

function quotaRefreshable(quota) {
  return deckFeature('quota_refresh') && quota.refresh?.enabled !== false && quota.sourceAvailable !== false && Number(quota.codexAccounts) > 0;
}

async function triggerQuotaRefresh(pool, button) {
  const slug = poolSlugById[pool], epoch = managementAccessEpoch;
  if (!slug || !poolById(pool) || !mayRefreshQuota(pool) || managementAccessBlocked ||
      (scopedAdmin && slug !== scopedPoolSlug) || pendingQuotaRefresh.has(String(pool))) return;
  const current = () => epoch === managementAccessEpoch && !managementAccessBlocked &&
    poolSlugById[pool] === slug && mayRefreshQuota(pool);
  const base = deckOptions.standalone ? `/ops-pool-api/${slug}` : apiBase;
  pendingQuotaRefresh.add(String(pool));
  if (button) {
    button.disabled = true;
    updateControl(button, 'refresh-cw', deckT("刷新中"), true);
  }
  let note = '';
  try {
    const res = await fetchWithTimeout(`${base}/quota/refresh`, {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pool}),
    }, 15000);
    const state = res.data?.refreshStatus;
    if (res.ok && res.data?.ok) {
      if (deckOptions.standalone) {
        note = state === 'queued' ? deckT("Keeper 已接收请求，请稍后核对缓存更新时间。")
          : deckT("部分刷新任务尚未确认，请稍后核对缓存，勿重复提交。");
      }
    } else if (state === 'busy') note = deckT("本池正在同步，本次未发起刷新。");
    else if (state === 'empty') note = deckT("当前没有可刷新的账号。");
    else if ([400,403,404].includes(res.status)) note = deckT("本次刷新未获准，请重新读取。");
    else throw new Error();
  } catch {
    note = deckT("刷新请求结果待核实，请先查看缓存更新时间，勿重复提交。");
  } finally {
    if (!current()) return;
    pendingQuotaRefresh.delete(String(pool));
    await reloadAfterMutation();
    if (!current()) return;
    if (note && workspaceView === 'pools' && String(workspacePool) === String(pool)) {
      const panel = document.getElementById('pool-' + pool)?.querySelector('.quota-summary');
      if (panel) {
        const message = document.createElement('p');
        message.className = 'quota-status-line refresh-notice';
        message.role = 'status';
        message.textContent = note;
        panel.querySelector('.refresh-notice')?.remove();
        panel.querySelector('.quota-summary-head')?.after(message);
      }
    }
    const quota = poolById(pool)?.quotaSummary || {};
    if (quota.refresh?.refreshing) setTimeout(() => {
      if (!document.hidden && !managementAccessBlocked && poolById(pool)?.quotaSummary?.refresh?.refreshing) void load();
    }, 6000);
    document.querySelectorAll('[data-quota-refresh]').forEach(current => {
      if (current.dataset.quotaRefresh !== String(pool)) return;
      current.disabled = !!quota.refresh?.refreshing || !quotaRefreshable(quota);
      updateControl(current, 'refresh-cw', quota.refresh?.refreshing ? deckT("刷新中") : deckT("刷新额度"), !!quota.refresh?.refreshing);
    });
  }
}

async function copyText(value, button) {
  if (!value) return;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(value);
    } else {
      const textarea = document.createElement('textarea');
      textarea.value = value;
      textarea.style.position = 'fixed';
      textarea.style.opacity = '0';
      document.body.appendChild(textarea);
      textarea.select();
      const copied = document.execCommand('copy');
      textarea.remove();
      if (!copied) throw new Error(deckT("浏览器未允许复制，请手动选择文本复制。"));
      button?.focus();
    }
    if (button && !button.classList.contains('copied')) {
      const old = button.innerHTML;
      const oldLabel = button.getAttribute('aria-label');
      const oldMinWidth = button.style.minWidth;
      const iconOnly = button.classList.contains('copy-chip');
      button.style.minWidth = `${button.getBoundingClientRect().width}px`;
      button.innerHTML = iconOnly ? controlIcon('check') : controlContent('check', deckT("已复制"));
      button.setAttribute('aria-label', deckT("已复制"));
      button.classList.add('copied');
      setTimeout(() => {
        button.innerHTML = old;
        button.style.minWidth = oldMinWidth;
        if (oldLabel !== null) button.setAttribute('aria-label', oldLabel);
        else button.removeAttribute('aria-label');
        button.classList.remove('copied');
      }, 1400);
    }
  } catch (err) {
    window.alert(deckT("复制失败：{0}", err.message));
  }
}

document.addEventListener('click', event => {
  const check = event.target.closest('[data-check-operation]');
  if (check && deckOptions.standalone) {
    const history = operationsPayload?.events?.find(item => item.receipt === check.dataset.checkOperation && workspaceMatchesOperation(item));
    if (history) void checkKeyReceipt(null, history);
    return;
  }
  const budgetResume = event.target.closest('[data-budget-resume]');
  if (budgetResume) {
    event.preventDefault();
    const operation = budgetOperations.find(item => item.requestId === budgetResume.dataset.budgetResume);
    void checkKeyReceipt(operation);
    return;
  }
  const budgetBack = event.target.closest('[data-budget-back]');
  if (budgetBack) { event.preventDefault(); if (window.returnToMembers) window.returnToMembers(); else void openKeyManager(budgetBack.dataset.budgetBack); return; }
  const budgetReload = event.target.closest('[data-budget-reload]');
  if (budgetReload) { event.preventDefault(); void openBudgetEditor(currentKeyPool, budgetReload.dataset.budgetReload, true); return; }
  const diagnosticButton = event.target.closest('[data-diagnostic]');
  if (diagnosticButton) { event.preventDefault(); void triggerDiagnostic(diagnosticButton.dataset.diagnostic); return; }
  const resumeButton = event.target.closest('[data-key-resume]');
  if (resumeButton) {
    event.preventDefault();
    const operation = keyOperations.find(item => item.requestId === resumeButton.dataset.keyResume);
    void checkKeyReceipt(operation);
    return;
  }
  const latency = event.target.closest('[data-latency]');
  if (latency) { void showStreamTiming(latency); return; }
  const periodButton = event.target.closest('[data-usage-period]');
  if (periodButton) {
    if (periodButton.getAttribute('aria-pressed') === 'true') return;
    const scope = periodButton.closest('[data-usage-scope]');
    const period = periodButton.dataset.usagePeriod;
    const choice = usageModels.get(scope.dataset.usageScope);
    if (choice) choice.pendingRank = null;
    const query = scope.querySelector('[data-window]:not([hidden]) [data-rank-search]')?.value || '';
    const panel = scope.querySelector(`[data-window="${period}"]`);
    if (panel) usageRanking.retain({query}, panel);
    usagePeriods.set(scope.dataset.usageScope, period);
    applyUsagePeriods(scope);
    revealView(scope.querySelector('[data-window]:not([hidden])'));
    return;
  }
  const guardButton = event.target.closest('[data-quota-guard]');
  if (guardButton) { openQuotaGuard(guardButton); return; }
  const quotaRefreshBtn = event.target.closest('[data-quota-refresh]');
  if (quotaRefreshBtn) {
    event.preventDefault();
    triggerQuotaRefresh(quotaRefreshBtn.getAttribute('data-quota-refresh'), quotaRefreshBtn);
    return;
  }
  const copyBtn = event.target.closest('[data-copy]');
  if (copyBtn) {
    event.preventDefault();
    copyText(copyBtn.getAttribute('data-copy'), copyBtn);
    return;
  }
  const btn = event.target.closest('[data-action]');
  if (!btn) return;
  triggerAction(btn.getAttribute('data-action'));
});

document.addEventListener('change', event => {
  if (event.target.matches('#keyBudgetForm [name="enabled"]')) {
    const box = event.target;
    box.form.querySelector('.budget-fields').hidden = !box.checked;
    const submit = box.form.querySelector('[type=submit]');
    submit.hidden = !box.checked && !box.defaultChecked;
    submit.innerHTML = controlContent('save', box.checked ? deckT("保存预算") : deckT("取消美元预算"));
    budgetFeedback('');
    return;
  }
  const select = event.target.closest('[data-usage-model]');
  if (!select) return;
  const scope = select.closest('[data-usage-scope]');
  const stack = (lastPayload?.cliproxyStacks || []).find(item => String(item.id) === scope.dataset.usageScope);
  if (!stack) return;
  if (select.value) usageModels.set(scope.dataset.usageScope,
    {value:select.value, label:select.selectedOptions[0].textContent});
  else usageModels.delete(scope.dataset.usageScope);
  replaceUsageScope(scope, stack);
  revealView(scope.querySelector('[data-window]:not([hidden])'));
});

document.addEventListener('input', event => {
  if (event.target.closest('#keyBudgetForm, #keyConcurrencyForm') && !modalMutationPending) budgetFeedback('');
});

document.addEventListener('focusout', event => {
  if (!event.target.matches('[data-usage-model]') || !deferredUsageScopeId) return;
  requestAnimationFrame(() => {
    if (!deferredUsageScopeId || document.activeElement?.matches('[data-usage-model]')) return;
    const id = deferredUsageScopeId;
    deferredUsageScopeId = null;
    const scope = [...els.stackList.querySelectorAll('[data-usage-scope]')]
      .find(item => item.dataset.usageScope === id);
    const stack = (lastPayload?.cliproxyStacks || []).find(item => String(item.id) === id);
    if (scope && stack) replaceUsageScope(scope, stack, true);
  });
});

document.addEventListener('submit', event => {
  if (event.target.matches('#keyBudgetForm, #keyConcurrencyForm')) { event.preventDefault(); void submitBudget(event.target); return; }
  const form = event.target.closest('#keyCreateForm');
  if (!form) return;
  event.preventDefault();
  createKey(form);
});

els.modalClose.addEventListener('click', closeModal);
els.modalBackdrop.addEventListener('click', event => {
  if (event.target === els.modalBackdrop) closeModal();
});

document.addEventListener('keydown', event => {
  if (renewalPending) return;
  if (els.modalBackdrop.classList.contains('open')) {
    if (event.key === 'Escape') closeModal();
    if (event.key === 'Tab') containModalTab(event);
    return;
  }
  if (event.target.isContentEditable || event.target.closest('input, textarea, select, [contenteditable="true"]')) return;
  if (event.key.toLowerCase() === 'r' && !event.metaKey && !event.ctrlKey && !event.altKey && !event.repeat) {
    event.preventDefault();
    if (!event.target.closest('dialog')) els.refreshBtn.click();
  }
});

let workspaceStarted = false;
let workspacePoll = null;
async function refreshVisibleView(event) {
  const returning = event?.type === 'visibilitychange';
  const retry = event?.type === 'renewal';
  if (renewalPending && !returning && !retry) return;
  if (!document.hidden) deckResetNotice.render();
  if (returning) {
    // Stop the old tick too. It could request status during the access check.
    clearInterval(workspacePoll);
    workspacePoll = null;
    document.body.classList.add('access-pending');
    accessCheck?.controller.abort();
    accessCheck = null;
  }
  if (document.hidden) {
    scheduleOperations(0);
    stopViewAnimation();
    return;
  }
  if (!workspaceStarted || window.isAdminView() || returning || retry) {
    const verified = await verifyManagementAccess();
    if (document.hidden || accessCheck) return;
    if (verified && !workspaceStarted) {
      workspaceStarted = true;
      restorePendingManagementOperations();
    }
    if (workspaceStarted && workspacePoll === null) workspacePoll = setInterval(refreshVisibleView, 15000);
    if (!verified || window.isAdminView()) return;
  }
  // An earlier request may still be in flight. Read once under the verified
  // access on return without upgrading a normal read or dropping a manual one.
  if (returning && loadPromise) queuedStatus ||= 'resume';
  const reading = load();
  if (returning) {
    await reading;
    window.resumeMemberLimits?.('return');
  }
}
// A history restore must start a fresh session before showing a prior operator's data.
window.addEventListener('pagehide', event => {
  if (event.persisted) document.body.hidden = true;
});
window.addEventListener('pageshow', event => {
  if (event.persisted) location.reload();
});
document.addEventListener('click', event => {
  if (managementAccessBlocked && !event.target.closest('#opsAccessState, #opsSessionRenewal')) {
    event.preventDefault();
    event.stopImmediatePropagation();
  }
}, true);

document.addEventListener('DOMContentLoaded', () => {
  document.addEventListener('visibilitychange', refreshVisibleView, true);
  void refreshVisibleView();
});
