'use strict';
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

const els = {
  title: document.getElementById('pageTitle'),
  statusRow: document.getElementById('poolStatusRow'),
  composition: document.getElementById('poolComposition'),
  status: document.getElementById('poolStatus'),
  weekly: document.getElementById('weeklyQuota'),
  weeklyContent: document.getElementById('weeklyContent'),
  panel: document.getElementById('usagePanel'),
  controls: document.querySelector('.usage-controls'),
  content: document.getElementById('usageContent'),
  model: document.getElementById('usageModel'),
  modelNotice: document.getElementById('modelNotice'),
  error: document.getElementById('loadError'),
  updatedAt: document.getElementById('updatedAt'),
  syncState: document.getElementById('publicSyncState'),
  updateStatus: document.querySelector('.update-status'),
  refresh: document.getElementById('refreshBtn'),
  refreshLabel: document.getElementById('refreshLabel') || document.getElementById('refreshBtn'),
  footer: document.getElementById('statusFooter'),
};
let publicPageTitle = document.title;
const publicSlug = /^\/([a-z][a-z0-9-]{0,35})\/(?:index\.html)?$/.exec(location.pathname)?.[1];
let lastPayload = null;
let loadPromise = null;
let selectedPeriod = 'usage24h';
let selectedModel = '';
let pendingRank = null;
let modelOptionsDeferred = false;
const POLL_MS = 30000;
let lastReadFinishedAt = 0;
const renderedMarkup = new WeakMap();
const sectionInputs = new Map();

function sectionChanged(section, input) {
  const signature = JSON.stringify(input);
  if (sectionInputs.get(section) === signature) return false;
  sectionInputs.set(section, signature);
  return true;
}

function updateMarkup(element, markup) {
  if (renderedMarkup.get(element) === markup) return;
  element.innerHTML = markup;
  renderedMarkup.set(element, markup);
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, value => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[value]));
}

function isNumber(value) {
  return value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value)) && Number(value) >= 0;
}

let countFormat = new Intl.NumberFormat(deckLocale.tag);
let labelOrder = new Intl.Collator(deckLocale.tag, {numeric:true});

function fmtNumber(value) {
  return isNumber(value) ? countFormat.format(Number(value)) : '—';
}

function usageMoney(usage) {
  const money = usage?.money;
  const value = money?.amountUsd;
  const recorded = money?.basis === 'billing-recorded-cost';
  const known = usage?.available !== false && money?.available === true && money.currency === 'USD'
    && (recorded || money.basis === 'current-reference-estimate')
    && ['number', 'string'].includes(typeof value) && isNumber(value);
  const excluded = Number.isInteger(money?.excludedRequests) && money.excludedRequests > 0
    ? money.excludedRequests : 0;
  return { amount: known ? Number(value) : null, complete: known && money.complete === true,
    recorded, excluded, state: known ? money.complete === true ? 'complete' : 'partial' : 'unknown' };
}

function makePublicTime() {
  const zone = deckResetNotice.zone();
  const fmt = deckLocale.dateTime({
    timeZone:zone, hourCycle:'h23', year:'numeric', month:'numeric', day:'numeric',
    hour:'2-digit', minute:'2-digit', second:'2-digit',
  });
  const footer = document.querySelector('[data-timezone-footer]');
  if (footer) {
    const display = fmt.resolvedOptions().timeZoneName || zone === 'Etc/UTC' ? 'UTC' : zone;
    footer.textContent = deckT('每 30 秒自动更新 · {0}', display);
  }
  return fmt;
}

let publicTime = makePublicTime();

function billingCoverageText(coverage, hours) {
  if (!coverage || typeof coverage !== 'object'
      || coverage[hours === 72 ? 'fullWindow72h' : 'fullWindow24h'] !== false) return '';
  const value = coverage.startedAt;
  const stamp = value && new Date(typeof value === 'number' ? value * 1000 : value);
  const started = stamp && Number.isFinite(stamp.getTime())
    ? publicTime.format(stamp) : null;
  return started ? deckT("记录自 {0}，此前历史未补记。", started) : deckT("历史记录尚未覆盖完整窗口。");
}

const usageMoneyFormatter = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 });
let usagePercentFormatter = new Intl.NumberFormat(deckLocale.tag, { maximumFractionDigits: 1 });

function fmtUsageMoney(usage) {
  const { amount } = usageMoney(usage);
  if (amount === null) return '—';
  if (amount > 0 && amount < 0.0001) return '<$0.0001';
  return `$${usageMoneyFormatter.format(amount)}`;
}

function moneyMarkup(usage, total = false) {
  const money = usageMoney(usage);
  const partial = money.recorded
    ? `<small class="money-partial" title="${deckT("账本有缺价或质量异常记录；显示 Billing 已记录金额，不重新计价")}">${deckT("记账异常")}</small>`
    : `<small class="money-partial" title="${deckT("部分请求缺少逐请求计价明细；金额只包含可可靠计价的部分")}">${deckT("部分估算")}</small>`;
  const excluded = money.recorded
    ? `<small class="money-excluded" title="${deckT("部分账本记录不可读取或无有效金额")}">${deckT("异常记录未计入")}</small>`
    : `<small class="money-excluded" title="${deckT("图片输入缺少文本和图片 Token 拆分，因此未计入金额")}">${deckT("图片未计入")}</small>`;
  return `<${total ? 'strong data-total-usd' : 'span data-usage-amount'} data-money-state="${money.state}" data-amount-usd="${money.amount === null ? '' : money.amount}">${escapeHtml(fmtUsageMoney(usage))}</${total ? 'strong' : 'span'}>${money.state === 'partial' ? partial : ''}${money.excluded ? excluded : ''}`;
}

function fmtTime(value) {
  if (!value) return '—';
  const date = new Date(typeof value === 'number' ? value * 1000 : value);
  return Number.isFinite(date.getTime()) ? publicTime.format(date) : '—';
}

function modelEntries(stack) {
  const items = stack.modelUsage;
  return Array.isArray(items) ? items.filter(item => item && (item.model === null || typeof item.model === 'string')) : [];
}

function renderPoolStatus(stack) {
  if (!els.status || !els.statusRow) return;
  const shown = typeof stack?.poolStatus === 'string';
  const {condition, label} = deckPoolStatus(stack?.poolStatus);
  els.statusRow.hidden = !shown;
  if (els.status.dataset.condition !== condition) els.status.dataset.condition = condition;
  if (els.status.textContent !== label || !shown) els.status.textContent = shown ? label : '';
}

function renderWeeklyQuota(stack) {
  const quota = stack.weeklyQuota;
  if (els.composition) {
    const entries = [];
    if (Number.isSafeInteger(stack.accountCount)) entries.push(deckT("{0} 个账号",fmtNumber(stack.accountCount)));
    for (const item of stack.plans || []) {
      const name = deckPlanName(item.plan);
      entries.push(Number.isSafeInteger(item.count) ? `${name} × ${fmtNumber(item.count)}` : name);
    }
    const line = entries.join('  ·  ');
    if (els.composition.textContent !== line) els.composition.textContent = line;
    els.composition.hidden = !line;
  }
  els.weekly.hidden = !quota;
  if (!sectionChanged('weekly', quota || null)) return;
  updateMarkup(els.weeklyContent, quota ? deckWeeklyBar(quota) : '');
}

function syncModelOptions(stack) {
  const shown = Array.isArray(stack.modelUsage);
  const aggregate = !!stack.usageSummary || Array.isArray(stack.keyUsage24h) || Array.isArray(stack.keyUsage);
  const unavailable = stack.usageSummary?.modelsAvailable === false;
  const entries = unavailable ? [] : modelEntries(stack);
  const filter = els.model.closest('label');
  if (filter) filter.hidden = !shown;
  if (!shown) {
    selectedModel = '';
    pendingRank = null;
    modelOptionsDeferred = false;
    els.modelNotice.hidden = true;
    els.modelNotice.textContent = '';
    sectionInputs.delete('models');
    updateMarkup(els.model, '');
    els.model.title = '';
    return;
  }
  if (!aggregate && !selectedModel && entries.length) selectedModel = JSON.stringify(entries[0].model);
  const waiting = !!selectedModel && !entries.some(item => JSON.stringify(item.model) === selectedModel);
  els.modelNotice.hidden = !unavailable && !waiting;
  els.modelNotice.textContent = els.modelNotice.hidden ? '' : !aggregate ? deckT("当前模型暂无可用记录。")
    : !unavailable ? deckT("本次统计没有所选模型。可等待下次同步，或选择「全部模型」。")
    : waiting ? deckT("模型明细暂不可用，可切换到「全部模型」。")
    : deckT("暂时无法按模型筛选，仍可查看全部模型用量。");
  // Do not replace an open native picker on a background update.
  if (document.activeElement === els.model && aggregate === !!els.model.querySelector('option[value=""]')) {
    modelOptionsDeferred = true;
    return;
  }
  modelOptionsDeferred = false;
  if (!sectionChanged('models', [aggregate, unavailable, selectedModel,
    entries.map(item => [item.model, item.label])])) return;
  const retained = waiting ? `<option value="${escapeHtml(selectedModel)}">${escapeHtml(els.model.selectedOptions[0]?.textContent || deckT("未记录模型"))}</option>` : '';
  const all = aggregate ? `<option value="">${deckT("全部模型")}</option>` : '';
  const markup = all + retained + entries.map(item => {
    const value = JSON.stringify(item.model);
    return `<option value="${escapeHtml(value)}">${escapeHtml(item.model == null ? deckT("未记录模型") : item.label || item.model)}</option>`;
  }).join('');
  updateMarkup(els.model, markup);
  els.model.disabled = !entries.length && !waiting;
  els.model.value = selectedModel;
  els.model.title = els.model.selectedOptions[0]?.textContent || '';
}

function memberFigures(limits) {
  if (!limits) return '';
  const values = [];
  const cycle = {daily:deckT("24 小时"),weekly:deckT("7 天"),monthly:deckT("30 天")};
  if (limits.amount && cycle[limits.period]) values.push(deckT("预算 {0} / {1}",`$${limits.amount}`,cycle[limits.period]));
  if (limits.remaining != null) values.push(deckT("剩余 {0}",`$${limits.remaining}`));
  if (Number.isSafeInteger(limits.concurrency)) values.push(deckT("并发上限 {0}",fmtNumber(limits.concurrency)));
  return values.length ? `<span class="member-figures">${escapeHtml(values.join(' · '))}</span>` : '';
}

function renderUsage(stack, change = '') {
  const ready = stack.usageSummary?.modelsAvailable !== false;
  const model = selectedModel && ready && modelEntries(stack).find(item => JSON.stringify(item.model) === selectedModel);
  if (selectedModel && !model) {
    if (!change) pendingRank ||= usageRanking.suspended(usageRanking.capture(els.content));
    sectionInputs.delete('usage');
    updateMarkup(els.content, '');
    return;
  }
  const source = model || stack;
  const summary = model || stack.usageSummary;
  const total = summary?.[selectedPeriod];
  const field = selectedPeriod === 'usage72h' ? 'keyUsage72h' : 'keyUsage24h';
  const windowItems = source[field] === undefined ? source.keyUsage : source[field];
  const ranking = Object.hasOwn(source,field) || Array.isArray(source.keyUsage);
  const sourceItems = Array.isArray(windowItems) ? windowItems.filter(item => {
    const usage = item?.[selectedPeriod];
    return usage && usage.available !== false && Number.isSafeInteger(usage.requests) && usage.requests > 0;
  }) : [];
  const history = model?.billingCoverage || stack.billingCoverage;
  if (!sectionChanged('usage', [selectedPeriod, selectedModel, ready, ranking, summary?.available, total,
    sourceItems, model?.label, model?.model, history, deckResetNotice.zone()])) return;
  const ok = summary?.available === true && total && total.available !== false && Number.isSafeInteger(total.requests) && total.requests >= 0;
  const hasAmount = ok ? !!total.money : sourceItems.some(item => !!item[selectedPeriod].money);
  const shareColumn = hasAmount && ok;
  const paged = sourceItems.length > directoryPageSize;
  const name = item => item.label || deckT("未命名");
  const label = selectedPeriod === 'usage72h' ? deckT("近 72 小时") : deckT("近 24 小时");
  const modelLabel = model?.model === null ? deckT("未记录模型") : model?.label || model?.model || deckT("全部模型");
  const totalMoney = usageMoney(total);
  const recorded = (total || !sourceItems.length ? totalMoney : usageMoney(sourceItems[0][selectedPeriod])).recorded;
  const amountLabel = recorded ? deckT("记账金额") : deckT("参考金额");
  const hours = selectedPeriod === 'usage72h' ? 72 : 24;
  const coverage = recorded ? billingCoverageText(history, hours) : '';
  const numbered = sourceItems.some(item => /^#\d+$/.test(item.label));
  let overview = '';
  if (summary && !ok) overview = `<p class="empty">${deckT("用量暂不可用，请稍后刷新。")}</p>`;
  if (ok) {
    const note = [];
    if (hasAmount) {
      if (!recorded) note.push(deckT("按当前模型价格估算，非实际扣费。"));
      if (totalMoney.state === 'partial') note.push(recorded ? deckT("账本有缺价或质量异常记录，未重新计价。") : deckT("部分请求缺少逐请求明细，金额仅含可可靠计价部分。"));
      if (totalMoney.state === 'unknown') note.push(recorded ? deckT("记账金额暂未确认。") : deckT("当前价格或用量细分不足，参考金额暂未确认。"));
      if (totalMoney.excluded) note.push(deckT("{0} 个{1}未计入金额。",totalMoney.excluded,recorded ? deckT("异常记录") : deckT("图片请求")));
    }
    if (coverage) note.push(`<span data-billing-coverage>${escapeHtml(coverage)}</span>`);
    overview = `<div class="usage-overview" data-window="${selectedPeriod}">
      <article><span>${deckT("请求")}</span><strong data-total-requests>${fmtNumber(total.requests)}</strong></article>
      ${hasAmount ? `<article><span>${amountLabel} · USD</span>${moneyMarkup(total, true)}</article>` : `<article><span>Tokens</span><strong>${fmtNumber(total.totalTokens)}</strong></article>`}
    </div><p class="money-note" ${note.length ? '' : 'hidden'}>${note.join(' ')}</p>`;
  }
  if (!ranking) {
    pendingRank = null;
    updateMarkup(els.content, overview || `<p class="empty">${deckT("当前模型暂无可用记录。")}</p>`);
    return;
  }
  let empty = '';
  if (!sourceItems.length) {
    const full = recorded && history?.[hours === 72 ? 'fullWindow72h' : 'fullWindow24h'] === true;
    empty = ok && total.requests > 0 ? deckT("本时段有请求，暂不展示使用者明细。")
      : coverage ? deckT("已有记录中没有请求，记录未覆盖完整时段。")
      : full ? deckT("{0}没有请求记录。", escapeHtml(label)) : deckT("当前可见记录中没有匹配的请求。");
  }
  const shareCell = (item, usage) => {
    const money = usageMoney(usage);
    const share = money.amount !== null && totalMoney.amount > 0 && money.amount <= totalMoney.amount
      ? (money.amount / totalMoney.amount) * 100 : null;
    const partial = money.state === 'partial' || totalMoney.state === 'partial';
    const shareText = share === null ? '—' : share > 0 && share < 0.1 ? '&lt;0.1%' : `${usagePercentFormatter.format(share)}%`;
    const state = share === null ? (money.complete && totalMoney.complete && money.amount === 0 && totalMoney.amount === 0 ? 'zero' : 'unknown')
      : partial ? 'partial' : 'known';
    const description = share === null ? (state === 'zero' ? deckT("当前窗口{0}为零，暂无占比", amountLabel) : deckT("{0}不完整或未知，暂无占比", amountLabel))
      : deckT("占本窗口{0} {1}", recorded ? deckT("已记账金额") : deckT("已计价参考金额"), share > 0 && share < 0.1 ? deckT("不足 0.1%") : shareText);
    return `<td><div class="usage-meter-line">
      <div class="usage-meter" data-usage-bar="${escapeHtml(name(item))}" data-share-pct="${share === null ? '' : share}" data-state="${state}" role="img" aria-label="${escapeHtml(name(item))}${deckT("：")}${escapeHtml(description)}">${share === null ? '' : `<progress data-usage-fill max="100" value="${share}"></progress>`}</div>
      <span class="usage-share" data-usage-share aria-label="${escapeHtml(description)}">${shareText}</span>
    </div></td>`;
  };
  const row = item => {
    const usage = item[selectedPeriod];
    const history = item.history === 'some' ? deckT("含历史") : item.history === 'only' || item.active === false || item.deleted ? deckT("历史") : '';
    return `<tr class="usage-user-row" data-usage-user="${escapeHtml(name(item))}">
      <th scope="row"><span class="user-label" title="${escapeHtml(name(item))}">${escapeHtml(name(item))}</span>${history ? `<span class="history-key">${history}</span>` : ''}${memberFigures(item.limits)}</th>
      <td>${fmtNumber(usage.requests)}</td>
      <td>${hasAmount ? moneyMarkup(usage) : fmtNumber(usage.totalTokens)}</td>
      ${shareColumn ? shareCell(item, usage) : ''}
    </tr>`;
  };
  const rows = paged ? '' : usageRanking.sorted(sourceItems, selectedPeriod, name).map(entry => row(entry.item)).join('');
  const previous = usageRanking.capture(els.content) || pendingRank;
  pendingRank = null;
  if (change && previous) {
    previous.page = '0';
    const numberQuery = /^[#\d\s]+$/.test(previous.query.normalize('NFKC'));
    if (change === 'model' || (numberQuery && (numbered || els.content.querySelector('.rank-note')))) previous.query = '';
  }
  updateMarkup(els.content, `${overview}
    <div class="usage-table-head"><h2>${deckT("使用者用量")}</h2>${shareColumn && !empty ? `<span title="${escapeHtml(label)} · ${escapeHtml(modelLabel)}">${deckT("{0}金额占比", recorded ? deckT("记账") : deckT("已计价"))}</span>` : ''}</div>
    ${numbered ? `<p class="rank-note">${deckT("编号只在当前榜单内有效，刷新或换时段后可能代表其他人。")}</p>` : ''}
    ${empty ? `<p class="empty">${empty}</p>`
      : `${paged ? usageRanking.controls() : ''}<div class="usage-table-wrap" data-rank-table><table class="usage-table${shareColumn ? '' : ' no-share'}"><thead><tr><th scope="col">${deckT("使用者")}</th><th scope="col">${deckT("请求")}</th><th scope="col">${hasAmount ? deckT("{0}（USD）", amountLabel) : 'Tokens'}</th>${shareColumn ? `<th scope="col">${deckT("金额占比")}</th>` : ''}</tr></thead><tbody data-rank-rows>${rows}</tbody></table></div>${paged ? usageRanking.navigation() : ''}`}`);
  usageRanking.retain(previous, els.content);
  usageRanking.mount(els.content, sourceItems, selectedPeriod, name, row);
}

function renderStatus() {
  const stack = lastPayload?.stacks?.[0];
  if (!stack) return;
  renderPoolStatus(stack);
  renderWeeklyQuota(stack);
  els.panel.hidden = els.controls.hidden = !stack.usageSummary && !stack.modelUsage && !stack.keyUsage24h && !stack.keyUsage;
  syncModelOptions(stack);
  if (!els.panel.hidden) renderUsage(stack);
  else {
    sectionInputs.delete('usage');
    updateMarkup(els.content, '');
  }
}

function loadStatus(interactive = true) {
  if (loadPromise) return loadPromise;
  loadPromise = readStatus(interactive).finally(() => { loadPromise = null; });
  return loadPromise;
}

function setPublicReadState(state) {
  if (els.updateStatus) els.updateStatus.dataset.state = state;
  if (!els.syncState) return;
  const label = {current:deckT("已同步"), loading:deckT("同步中"), delayed:deckT("数据延迟")}[state] || deckT("同步失败");
  if (els.syncState.textContent !== label) els.syncState.textContent = label;
  els.syncState.title = state === 'stale' ? deckT("保留上次成功读取的数据") :
    state === 'failed' ? deckT("尚无成功读取的数据") : '';
}

function clearUnavailablePool() {
  lastPayload = null;
  deckResetNotice.clear();
  pendingRank = null;
  modelOptionsDeferred = false;
  selectedModel = '';
  sectionInputs.clear();
  document.title = publicPageTitle;
  els.title.textContent = '';
  els.panel.hidden = true;
  if (els.composition) { els.composition.hidden = true; els.composition.textContent = ''; }
  els.updatedAt.textContent = '';
  if (els.statusRow) els.statusRow.hidden = true;
  if (els.status) els.status.textContent = '';
  els.weekly.hidden = els.controls.hidden = els.modelNotice.hidden = true;
  updateMarkup(els.model, `<option value="">${deckT("全部模型")}</option>`);
  els.model.title = deckT("全部模型");
  els.model.setAttribute('aria-label', deckT("用量模型"));
  updateMarkup(els.content, '');
  updateMarkup(els.weeklyContent, '');
  setPublicReadState('failed');
  els.error.textContent = deckT("该号池的公开页暂不可用，请核对地址或稍后刷新。");
  els.error.hidden = false;
}

function showPoolTitle(stack, demo) {
  const name = demo ? deckLocale.message(stack.name) : stack.name;
  document.title = `${name} · CPA Deck`;
  els.title.textContent = name + (demo ? ` ${deckT("· 演示")}` : '');
  els.model.setAttribute('aria-label', deckT("{0} 用量模型", name));
}

// Reformat the current snapshot without another public request or changing filters.
deckLocale.onChange(() => {
  sectionInputs.clear();
  countFormat = new Intl.NumberFormat(deckLocale.tag);
  labelOrder = new Intl.Collator(deckLocale.tag, {numeric:true});
  publicPageTitle = document.title;
  publicTime = makePublicTime();
  deckResetNotice.render();
  usagePercentFormatter = new Intl.NumberFormat(deckLocale.tag, { maximumFractionDigits: 1 });
  const state = els.updateStatus?.dataset.state || 'loading';
  setPublicReadState(state);
  els.refreshLabel.textContent = els.refresh.disabled ? deckT("同步中…") : deckT("刷新");
  if (lastPayload) {
    showPoolTitle(lastPayload.stacks[0], lastPayload.demo);
    els.updatedAt.textContent = deckT("数据时间 {0}", fmtTime(lastPayload.generatedAt));
    if (!els.error.hidden) els.error.textContent = state === 'stale'
      ? deckT("同步失败，保留上次数据。可点击刷新重试。")
      : deckT("数据更新延迟，当前显示的是较早的统计结果。");
    renderStatus();
  } else if (state === 'failed') {
    if (els.controls.hidden) return clearUnavailablePool();
    els.error.textContent = deckT("暂时无法读取数据，请点击刷新重试。");
    updateMarkup(els.content, `<p class="empty">${deckT("尚未读取到用量。")}</p>`);
    updateMarkup(els.weeklyContent, `<p class="weekly-empty">${deckT("尚未读取到周剩余。")}</p>`);
  }
});

async function readStatus(interactive) {
  if (!publicSlug) return;
  if (interactive || !lastPayload) setPublicReadState('loading');
  els.refresh.disabled = true;
  els.refreshLabel.textContent = deckT("同步中…");
  els.refresh.setAttribute('aria-busy', 'true');
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 20000);
  const noticeStart = performance.now();
  try {
    const response = await fetch(`/ops-public-api/${publicSlug}/status?compact=1&t=${Date.now()}`,
      { cache: 'no-store', redirect:'manual', signal: controller.signal });
    // Network failures can retain a dated snapshot. An access denial or a
    // changed public scope must forget the previous pool, including filters.
    if (response.type === 'opaqueredirect' || [401,403,404,410].includes(response.status)) {
      return clearUnavailablePool();
    }
    if (!response.ok) throw new Error('HTTP ' + response.status);
    const data = await response.json();
    const stack = data?.stacks?.[0];
    if (data?.public !== true || !Array.isArray(data.stacks) || data.stacks.length !== 1 ||
        stack?.publicSlug !== publicSlug || stack.publicPath !== `/${publicSlug}/`) {
      return clearUnavailablePool();
    }
    requireCurrentUi(data);
    if (data.ok !== true || typeof stack.name !== 'string' || !stack.name.trim()) throw new Error('Invalid snapshot');
    if (!Number.isSafeInteger(data.generatedAt) || data.generatedAt <= 0 ||
        data.generatedAt < (lastPayload?.generatedAt || 0)) throw new Error('Invalid snapshot time');
    // Compare server times so an incorrect device clock cannot mark a fresh snapshot stale.
    const delayed = Date.parse(response.headers.get('Date')) - data.generatedAt * 1000 > 2 * POLL_MS;
    if (lastPayload?.stacks[0].name !== stack.name || lastPayload?.demo !== data.demo) {
      showPoolTitle(stack, data.demo);
    }
    if (data.displayTimeZone && deckResetNotice.setZone(data.displayTimeZone)) publicTime = makePublicTime();
    if (delayed && stack.poolStatus) stack.poolStatus = 'unknown';
    lastPayload = data;
    deckResetNotice.update(delayed ? null : data.codexReset, noticeStart);
    els.controls.hidden = false;
    els.error.hidden = !delayed;
    if (delayed) els.error.textContent = deckT("数据更新延迟，当前显示的是较早的统计结果。");
    els.updatedAt.textContent = deckT("数据时间 {0}", fmtTime(data.generatedAt));
    setPublicReadState(delayed ? 'delayed' : 'current');
    renderStatus();
  } catch (error) {
    deckResetNotice.clear();
    // A dated usage report can remain, but publication of quota may have been withdrawn.
    if (lastPayload) {
      const {weeklyQuota, plans, accountCount, ...stack} = lastPayload.stacks[0];
      if (stack.poolStatus) stack.poolStatus = 'unknown';
      for (const source of [stack, ...(stack.modelUsage || [])]) {
        for (const key of ['keyUsage', 'keyUsage24h', 'keyUsage72h']) {
          if (source[key]) source[key] = source[key].map(({limits, ...item}) => item);
        }
      }
      lastPayload = {...lastPayload, stacks:[stack]};
      renderStatus();
    }
    setPublicReadState(lastPayload ? 'stale' : 'failed');
    els.error.textContent = lastPayload ? deckT("同步失败，保留上次数据。可点击刷新重试。") : deckT("暂时无法读取数据，请点击刷新重试。");
    els.error.hidden = false;
    if (!lastPayload) {
      updateMarkup(els.content, `<p class="empty">${deckT("尚未读取到用量。")}</p>`);
      updateMarkup(els.weeklyContent, `<p class="weekly-empty">${deckT("尚未读取到周剩余。")}</p>`);
    }
  } finally {
    clearTimeout(timeout);
    lastReadFinishedAt = Date.now();
    els.refresh.disabled = false;
    els.refreshLabel.textContent = deckT("刷新");
    els.refresh.setAttribute('aria-busy', 'false');
  }
}

// Filter feedback is limited to user gestures, never a background refresh.
const filterMotion = matchMedia('(prefers-reduced-motion: no-preference)');
let filterAnimation;
filterMotion.addEventListener('change', () => filterAnimation?.cancel());
function renderFilterChange(change) {
  pendingRank = null;
  if (!lastPayload) return;
  filterAnimation?.cancel();
  renderUsage(lastPayload.stacks[0], change);
  if (filterMotion.matches && !document.hidden) {
    filterAnimation = els.content.animate([{ opacity:.78, transform:'translateY(3px)' }, { opacity:1, transform:'none' }],
      {duration:150, easing:'cubic-bezier(.2,.7,.3,1)'});
  }
}

document.querySelector('.usage-periods').addEventListener('keydown', event => {
  if (event.ctrlKey || event.altKey || event.metaKey || event.shiftKey) return;
  if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
  const buttons = event.currentTarget.querySelectorAll('[data-usage-period]');
  const index = event.key === 'Home' ? 0 : event.key === 'End' ? 1 : Number(event.target === buttons[0]);
  event.preventDefault();
  buttons[index].focus({preventScroll:true});
  buttons[index].click();
});

els.refresh.addEventListener('click', () => loadStatus());
document.addEventListener('click', event => {
  const button = event.target.closest('[data-usage-period]');
  if (!button || selectedPeriod === button.dataset.usagePeriod) return;
  selectedPeriod = button.dataset.usagePeriod;
  document.querySelectorAll('[data-usage-period]').forEach(item => {
    item.setAttribute('aria-pressed', String(item.dataset.usagePeriod === selectedPeriod));
  });
  renderFilterChange('period');
});
els.model.addEventListener('change', () => {
  selectedModel = els.model.value;
  els.model.title = els.model.selectedOptions[0]?.textContent || deckT("全部模型");
  if (lastPayload) syncModelOptions(lastPayload.stacks[0]);
  renderFilterChange('model');
});
els.model.addEventListener('focusout', () => {
  if (!modelOptionsDeferred) return;
  requestAnimationFrame(() => {
    if (modelOptionsDeferred && document.activeElement !== els.model) renderStatus();
  });
});
if (publicSlug) {
  els.panel.hidden = false;
  els.footer.hidden = false;
  let pollTimer;
  const pollIfDue = () => {
    const elapsed = Date.now() - lastReadFinishedAt;
    if (!document.hidden && (elapsed < 0 || elapsed >= POLL_MS / 2)) loadStatus(false);
  };
  function updatePolling() {
    clearInterval(pollTimer);
    if (document.hidden) return;
    deckResetNotice.render();
    pollIfDue();
    pollTimer = setInterval(pollIfDue, POLL_MS);
  }
  document.addEventListener('visibilitychange', updatePolling);
  updatePolling();
} else {
  els.refresh.hidden = true;
}
