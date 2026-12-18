'use strict';
const UI_REVISION = '2.0.0-portal';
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
    throw new Error(`页面版本 ${UI_REVISION} 与服务器 ${serverRevision} 不一致，请强制刷新。`);
  }
  current.searchParams.set('_ops_ui', serverRevision);
  window.location.replace(current.href);
  throw new Error('CPA Deck 页面已更新，正在重新载入。');
}

const els = {
  title: document.getElementById('pageTitle'),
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
const publicPageTitle = document.title;
const publicSlug = /^\/([a-z][a-z0-9-]{0,35})\/(?:index\.html)?$/.exec(location.pathname)?.[1];
let lastPayload = null;
let loadPromise = null;
let selectedPeriod = 'usage24h';
let selectedModel = '';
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

function fmtNumber(value) {
  return isNumber(value) ? Number(value).toLocaleString('zh-CN') : '—';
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

const publicTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: document.querySelector('meta[name="deck-zone"]')?.content || undefined, hourCycle:'h23', year:'numeric', month:'numeric', day:'numeric',
  hour:'2-digit', minute:'2-digit', second:'2-digit',
});

function billingCoverageText(coverage, hours) {
  if (!coverage || typeof coverage !== 'object'
      || coverage[hours === 72 ? 'fullWindow72h' : 'fullWindow24h'] !== false) return '';
  const value = coverage.startedAt;
  const stamp = value && new Date(typeof value === 'number' ? value * 1000 : value);
  const started = stamp && Number.isFinite(stamp.getTime())
    ? publicTime.format(stamp) : null;
  return started ? `记录自 ${started}，此前历史未补记。` : '历史记录尚未覆盖完整窗口。';
}

const usageMoneyFormatter = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 });
const usagePercentFormatter = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 1 });

function fmtUsageMoney(usage) {
  const { amount } = usageMoney(usage);
  if (amount === null) return '—';
  if (amount > 0 && amount < 0.0001) return '<$0.0001';
  return `$${usageMoneyFormatter.format(amount)}`;
}

function moneyMarkup(usage, total = false) {
  const money = usageMoney(usage);
  const partial = money.recorded
    ? '<small class="money-partial" title="账本有缺价或质量异常记录；显示 Billing 已记录金额，不重新计价">记账异常</small>'
    : '<small class="money-partial" title="部分请求缺少逐请求计价明细；金额只包含可可靠计价的部分">部分估算</small>';
  const excluded = money.recorded
    ? '<small class="money-excluded" title="部分账本记录不可读取或无有效金额">异常记录未计入</small>'
    : '<small class="money-excluded" title="图片输入缺少文本和图片 Token 拆分，因此未计入金额">图片未计入</small>';
  return `<${total ? 'strong data-total-usd' : 'span data-usage-amount'} data-money-state="${money.state}" data-amount-usd="${money.amount === null ? '' : money.amount}">${escapeHtml(fmtUsageMoney(usage))}</${total ? 'strong' : 'span'}>${money.state === 'partial' ? partial : ''}${money.excluded ? excluded : ''}`;
}

function fmtTime(value) {
  if (!value) return '—';
  const date = new Date(typeof value === 'number' ? value * 1000 : value);
  return Number.isFinite(date.getTime()) ? publicTime.format(date) : '—';
}

function modelEntries(stack) {
  return Array.isArray(stack.modelUsage) ? stack.modelUsage : [];
}

function renderWeeklyQuota(stack) {
  const quota = stack.weeklyQuota || {};
  const groups = Array.isArray(quota.groups) ? quota.groups.filter(item => item && typeof item === 'object') : [];
  if (!sectionChanged('weekly', [quota.available, groups.map(item => [
    item.plan, item.planLabel, item.window, item.remainingPct, item.sampleCount, item.accountCount,
  ])])) return;
  if (!groups.length) {
    updateMarkup(els.weeklyContent, '<p class="weekly-empty" data-weekly-empty>暂无可展示的周额度。</p>');
    return;
  }
  const planCounts = new Map();
  groups.forEach(item => planCounts.set(item.plan, (planCounts.get(item.plan) || 0) + 1));
  updateMarkup(els.weeklyContent, `<div class="weekly-groups">${groups.map(item => {
    const known = quota.available === true && typeof item.remainingPct === 'number'
      && Number.isFinite(item.remainingPct) && item.remainingPct >= 0 && item.remainingPct <= 100;
    const remaining = known ? item.remainingPct : null;
    const label = item.planLabel || '类型未知';
    const repeatedPlan = planCounts.get(item.plan) > 1;
    const windowLabel = repeatedPlan ? ({ primary: '主窗口', secondary: '次窗口' }[item.window] || '') : '';
    const sampleKnown = Number.isInteger(item.sampleCount) && item.sampleCount >= 0;
    const countKnown = Number.isInteger(item.accountCount) && item.accountCount >= 0;
    const coverage = sampleKnown && countKnown && item.sampleCount === item.accountCount
      ? `${fmtNumber(item.accountCount)} 个账号`
      : sampleKnown && countKnown ? `样本覆盖 ${fmtNumber(item.sampleCount)} / ${fmtNumber(item.accountCount)} 个账号`
        : countKnown ? `${fmtNumber(item.accountCount)} 个账号 · 样本待确认` : '样本覆盖待确认';
    return `<article class="weekly-group${known && remaining <= 10 ? ' low' : known && remaining <= 25 ? ' caution' : ''}${known ? '' : ' unknown'}" data-weekly-plan="${escapeHtml(item.plan || 'unknown')}" data-weekly-window="${escapeHtml(item.window || 'unknown')}">
      <div class="weekly-group-heading"><h3>${escapeHtml(label)}${windowLabel ? `<span> · ${windowLabel}</span>` : ''}</h3><strong data-weekly-remaining>${known ? `${usagePercentFormatter.format(remaining)}%` : '周剩余未知'}</strong></div>
      <div class="weekly-track" aria-hidden="true">${known ? `<progress max="100" value="${remaining}"></progress>` : ''}</div>
      <p class="weekly-coverage">${escapeHtml(coverage)}</p>
    </article>`;
  }).join('')}</div>`);
}

function syncModelOptions(stack) {
  const entries = modelEntries(stack);
  const hasUsage = stack.usageSummary?.available === true;
  const unavailable = !hasUsage || stack.usageSummary.modelsAvailable === false;
  els.modelNotice.hidden = !hasUsage || !unavailable;
  els.modelNotice.textContent = els.modelNotice.hidden ? '' : '暂时无法按模型筛选，仍可查看全部模型用量。';
  // Keep the original native select AND its options connected while the
  // picker is active. Removing/re-focusing it can reopen the picker on phones.
  if (document.activeElement === els.model) {
    modelOptionsDeferred = true;
    return;
  }
  modelOptionsDeferred = false;
  if (unavailable || !entries.some(item => JSON.stringify(item.model) === selectedModel)) selectedModel = '';
  if (!sectionChanged('models', [unavailable, selectedModel,
    entries.map(item => [item.model, item.label])])) return;
  const markup = `<option value="">全部模型</option>${entries.map(item => {
    const value = JSON.stringify(item.model);
    return `<option value="${escapeHtml(value)}">${escapeHtml(item.label || item.model || '未记录模型')}</option>`;
  }).join('')}`;
  updateMarkup(els.model, markup);
  els.model.disabled = unavailable || !entries.length;
  els.model.value = selectedModel;
  els.model.title = entries.find(item => JSON.stringify(item.model) === selectedModel)?.label || '全部模型';
}

function renderUsage(stack) {
  const model = selectedModel && modelEntries(stack).find(item => JSON.stringify(item.model) === selectedModel);
  const source = model || stack;
  const summary = model || stack.usageSummary || {};
  const total = summary[selectedPeriod];
  const windowItems = selectedPeriod === 'usage72h' ? source.keyUsage72h : source.keyUsage24h;
  const sourceItems = Array.isArray(windowItems) ? windowItems : source.keyUsage || [];
  if (!sectionChanged('usage', [selectedPeriod, selectedModel, Boolean(selectedModel && !model),
    summary.available, total, sourceItems, model?.label, model?.model,
    model?.billingCoverage || stack.billingCoverage])) return;
  if (summary.available !== true || !total || total.available === false
      || !isNumber(total.requests)) {
    updateMarkup(els.content, '<p class="empty">用量暂不可用，请稍后刷新。</p>');
    return;
  }
  if (selectedModel && !model) {
    updateMarkup(els.content, '<p class="empty">所选模型不在本次统计中，请选择其它模型。</p>');
    return;
  }
  const items = sourceItems.slice().sort((a, b) => {
    const first = a[selectedPeriod] || {};
    const second = b[selectedPeriod] || {};
    return (usageMoney(second).amount ?? -1) - (usageMoney(first).amount ?? -1)
      || Number(second.requests || 0) - Number(first.requests || 0)
      || String(a.label || '').localeCompare(String(b.label || ''), 'zh-CN');
  });
  const label = selectedPeriod === 'usage72h' ? '近 72 小时' : '近 24 小时';
  const modelLabel = model?.label || model?.model || '全部模型';
  const totalMoney = usageMoney(total);
  const amountLabel = totalMoney.recorded ? '记账金额' : '参考金额';
  const coverage = totalMoney.recorded
    ? billingCoverageText(model?.billingCoverage || stack.billingCoverage, selectedPeriod === 'usage72h' ? 72 : 24) : '';
  const rows = items.map(item => {
    const usage = item[selectedPeriod] || {};
    const known = usage.available !== false;
    const money = usageMoney(usage);
    const share = money.amount !== null && totalMoney.amount !== null
      && totalMoney.amount > 0 && money.amount <= totalMoney.amount
      ? (money.amount / totalMoney.amount) * 100 : null;
    const partial = money.state === 'partial' || totalMoney.state === 'partial';
    const shareText = share === null ? '—' : share > 0 && share < 0.1 ? '&lt;0.1%'
      : `${usagePercentFormatter.format(share)}%`;
    const state = share === null ? (money.complete && totalMoney.complete && money.amount === 0 && totalMoney.amount === 0 ? 'zero' : 'unknown')
      : partial ? 'partial' : 'known';
    const shareDescription = share === null ? (state === 'zero' ? `当前窗口${amountLabel}为零，暂无占比` : `${amountLabel}不完整或未知，暂无占比`)
      : `占本窗口${totalMoney.recorded ? '已记账金额' : '已计价参考金额'} ${share > 0 && share < 0.1 ? '不足 0.1%' : shareText}`;
    return `<tr class="usage-user-row" data-usage-user="${escapeHtml(item.label || '未命名')}">
      <th scope="row"><span class="user-label" title="${escapeHtml(item.label || '未命名')}">${escapeHtml(item.label || '未命名')}</span>${item.active === false || item.deleted ? '<span class="history-key">历史</span>' : ''}</th>
      <td>${known ? fmtNumber(usage.requests) : '—'}</td>
      <td>${moneyMarkup(usage)}</td>
      <td><div class="usage-meter-line">
        <div class="usage-meter" data-usage-bar="${escapeHtml(item.label || '未命名')}" data-share-pct="${share === null ? '' : share}" data-state="${state}" role="img" aria-label="${escapeHtml(item.label || '未命名')}：${escapeHtml(shareDescription)}">${share === null ? '' : `<progress data-usage-fill max="100" value="${share}"></progress>`}</div>
        <span class="usage-share" data-usage-share aria-label="${escapeHtml(shareDescription)}">${shareText}</span>
      </div></td>
    </tr>`;
  }).join('');
  updateMarkup(els.content, `<div class="usage-overview" data-window="${selectedPeriod}">
      <article><span>请求</span><strong data-total-requests>${fmtNumber(total.requests)}</strong></article>
      <article><span>${amountLabel} · USD</span>${moneyMarkup(total, true)}</article>
    </div>
    <p class="money-note" ${totalMoney.recorded && totalMoney.state === 'complete' && !totalMoney.excluded && !coverage ? 'hidden' : ''}>${totalMoney.recorded ? '' : '按当前模型价格估算，非实际扣费。'}${totalMoney.state === 'partial' ? totalMoney.recorded ? '账本有缺价或质量异常记录，未重新计价。' : '部分请求缺少逐请求明细，金额仅含可可靠计价部分。' : totalMoney.state === 'unknown' ? totalMoney.recorded ? '记账金额暂未确认。' : '当前价格或用量细分不足，参考金额暂未确认。' : ''}${totalMoney.excluded ? ` ${totalMoney.excluded} 个${totalMoney.recorded ? '异常记录' : '图片请求'}未计入金额。` : ''}${coverage ? ` <span data-billing-coverage>${escapeHtml(coverage)}</span>` : ''}</p>
    <div class="usage-table-head"><h2>使用者用量</h2><span title="${escapeHtml(label)} · ${escapeHtml(modelLabel)}">${totalMoney.recorded ? '记账' : '已计价'}金额占比</span></div>
    ${total.requests === 0 ? `<p class="empty">${escapeHtml(label)}没有请求记录。</p>`
      : !rows ? '<p class="empty">当前没有可展示的使用者用量。</p>'
      : `<div class="usage-table-wrap"><table class="usage-table"><thead><tr><th scope="col">使用者</th><th scope="col">请求</th><th scope="col">${amountLabel}（USD）</th><th scope="col">金额占比</th></tr></thead><tbody>${rows}</tbody></table></div>`}`);
}

function renderStatus() {
  const stack = lastPayload?.stacks?.[0];
  if (!stack) return;
  renderWeeklyQuota(stack);
  syncModelOptions(stack);
  renderUsage(stack);
}

function loadStatus(interactive = true) {
  if (loadPromise) return loadPromise;
  loadPromise = readStatus(interactive).finally(() => { loadPromise = null; });
  return loadPromise;
}

function setPublicReadState(state) {
  if (els.updateStatus) els.updateStatus.dataset.state = state;
  if (!els.syncState) return;
  const label = {current:'已同步', loading:'同步中', delayed:'数据延迟'}[state] || '同步失败';
  if (els.syncState.textContent !== label) els.syncState.textContent = label;
  els.syncState.title = state === 'stale' ? '保留上次成功读取的数据' :
    state === 'failed' ? '尚无成功读取的数据' : '';
}

function clearUnavailablePool() {
  lastPayload = null;
  modelOptionsDeferred = false;
  selectedModel = '';
  sectionInputs.clear();
  document.title = publicPageTitle;
  els.title.textContent = '用量';
  els.updatedAt.textContent = '';
  els.weekly.hidden = els.controls.hidden = els.modelNotice.hidden = true;
  updateMarkup(els.model, '<option value="">全部模型</option>');
  els.model.title = '全部模型';
  els.model.setAttribute('aria-label', '用量模型');
  updateMarkup(els.content, '');
  updateMarkup(els.weeklyContent, '');
  setPublicReadState('failed');
  els.error.textContent = '该号池的公开页暂不可用，请核对地址或稍后刷新。';
  els.error.hidden = false;
}

async function readStatus(interactive) {
  if (!publicSlug) return;
  if (interactive || !lastPayload) setPublicReadState('loading');
  els.refresh.disabled = true;
  els.refreshLabel.textContent = '同步中…';
  els.refresh.setAttribute('aria-busy', 'true');
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 20000);
  try {
    const response = await fetch(`/ops-public-api/${publicSlug}/status?compact=1&t=${Date.now()}`,
      { cache: 'no-store', signal: controller.signal });
    if (response.status === 404 || response.status === 410) return clearUnavailablePool();
    if (!response.ok) throw new Error('HTTP ' + response.status);
    const data = await response.json();
    requireCurrentUi(data);
    const stack = data.stacks?.[0];
    if (data.ok !== true || data.public !== true || !Array.isArray(data.stacks) || data.stacks.length !== 1 ||
        stack?.publicSlug !== publicSlug || stack.publicPath !== `/${publicSlug}/` ||
        typeof stack.name !== 'string' || !stack.name.trim()) {
      throw new Error('Pool scope mismatch');
    }
    if (!Number.isSafeInteger(data.generatedAt) || data.generatedAt <= 0 ||
        data.generatedAt < (lastPayload?.generatedAt || 0)) throw new Error('Invalid snapshot time');
    // Compare server times so an incorrect device clock cannot mark a fresh snapshot stale.
    const delayed = Date.parse(response.headers.get('Date')) - data.generatedAt * 1000 > 2 * POLL_MS;
    if (lastPayload?.stacks[0].name !== stack.name) {
      document.title = `${publicPageTitle} · ${stack.name}`;
      els.title.textContent = stack.name;
      if (data.demo) els.title.textContent += ' · 演示';
      els.model.setAttribute('aria-label', `${stack.name} 用量模型`);
    }
    lastPayload = data;
    els.weekly.hidden = !stack.weeklyQuota?.groups?.length;
    els.controls.hidden = false;
    els.error.hidden = !delayed;
    if (delayed) els.error.textContent = '数据更新延迟，当前显示的是较早的统计结果。';
    els.updatedAt.textContent = `数据时间 ${fmtTime(data.generatedAt)}`;
    setPublicReadState(delayed ? 'delayed' : 'current');
    renderStatus();
  } catch (error) {
    setPublicReadState(lastPayload ? 'stale' : 'failed');
    els.error.textContent = lastPayload ? '同步失败，保留上次数据。可点击刷新重试。' : '暂时无法读取用量，请点击刷新重试。';
    els.error.hidden = false;
    if (!lastPayload) {
      updateMarkup(els.content, '<p class="empty">尚未读取到用量。</p>');
      updateMarkup(els.weeklyContent, '<p class="weekly-empty">尚未读取到周剩余。</p>');
    }
  } finally {
    clearTimeout(timeout);
    lastReadFinishedAt = Date.now();
    els.refresh.disabled = false;
    els.refreshLabel.textContent = '刷新';
    els.refresh.setAttribute('aria-busy', 'false');
  }
}

// Filter feedback is limited to user gestures, never a background refresh.
const filterMotion = matchMedia('(prefers-reduced-motion: no-preference)');
let filterAnimation;
filterMotion.addEventListener('change', () => filterAnimation?.cancel());
function renderFilterChange() {
  if (!lastPayload) return;
  filterAnimation?.cancel();
  renderUsage(lastPayload.stacks[0]);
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
  renderFilterChange();
});
els.model.addEventListener('change', () => {
  selectedModel = els.model.value;
  els.model.title = els.model.selectedOptions[0]?.textContent || '全部模型';
  renderFilterChange();
});
els.model.addEventListener('focusout', () => {
  if (!modelOptionsDeferred) return;
  requestAnimationFrame(() => {
    if (modelOptionsDeferred && document.activeElement !== els.model) renderStatus();
  });
});
if (publicSlug) {
  els.weekly.hidden = false;
  els.panel.hidden = false;
  els.footer.hidden = false;
  let pollTimer;
  const pollIfDue = () => {
    if (!document.hidden && Date.now() - lastReadFinishedAt >= POLL_MS / 2) loadStatus(false);
  };
  function updatePolling() {
    clearInterval(pollTimer);
    if (document.hidden) return;
    pollIfDue();
    pollTimer = setInterval(pollIfDue, POLL_MS);
  }
  document.addEventListener('visibilitychange', updatePolling);
  updatePolling();
} else {
  els.refresh.hidden = true;
}
