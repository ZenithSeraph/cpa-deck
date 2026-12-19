const endpoint = '/ops-api/admins';
const list = document.querySelector('#admin-list');
const editor = document.querySelector('#admin-dialog');
const form = document.querySelector('#admin-form');
const field = form.elements;
const add = document.querySelector('#add-admin');
const save = document.querySelector('#save-admin');
const closeEditor = document.querySelector('#close-editor');
const pageMessage = document.querySelector('#page-message');
const formMessage = document.querySelector('#form-message');
let state;
let current;
let saving = false;


function message(target, text = '', error = false) {
  target.dataset.error = String(error);
  target.textContent = text;
}

async function request(data, url = endpoint) {
  const options = { credentials: 'same-origin', cache: 'no-store', redirect: 'manual' };
  if (data) {
    options.method = 'POST';
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(data);
  }
  const response = await fetchWithTimeout(url, options, url === registryEndpoint ? 18000 : 12000);
  if (response.status === 0 || response.status === 401) {
    throw new Error(deckT("会话已失效，请重新打开管理门户登录。"));
  }
  const reply = response.data || {};
  if (!response.ok || reply.ok !== true) {
    const error = new Error(reply.error || (response.status === 409 ? deckT("号池状态已变化，请核对后重试。") : deckT("管理服务暂不可用，请重试。")));
    error.status = response.status;
    throw error;
  }
  return reply;
}

function label(text, tag = 'span', className = '') {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function button(text, callback) {
  const element = label(text, 'button', 'btn');
  element.type = 'button';
  element.addEventListener('click', callback);
  return element;
}

function drawRoster() {
  const poolNames = new Map(state.pools.map(pool => [pool.id, pool.name]));
  list.replaceChildren(...state.accounts.map(account => {
    const row = label('', 'article', 'admin-row');
    const person = label('', 'div');
    const name = deckOptions.standalone && account.owner && !deckOptions.demo
      ? deckT("总管理员") : account.fullname;
    person.append(label(name, 'strong'), label(account.email, 'small'));
    const access = account.owner ? deckT("所有者 · 全局") : account.global
      ? deckT("全局管理员") : [
        ...account.pools.map(pool => poolNames.get(pool) || pool),
        ...(account.suspendedPools || []).map(slug => slug.toUpperCase() + deckT("（已停用）"))
      ].join(deckT("、"));
    const scope = label(account.enabled ? access : deckT("已撤销"), 'div', 'admin-access');
    const actions = label('', 'div', 'admin-actions');
    if (deckFeature('administrators') && !deckOptions.demo && (!account.owner || state.canEditOwner)) {
      actions.append(button(account.owner ? deckT("编辑资料") : account.enabled ? deckT("编辑管理员") : deckT("重新授权"),
        () => openEditor(account)));
    }
    if (!deckOptions.demo && account.enabled && !account.owner) actions.append(button(deckT("撤销权限"), () => revoke(account)));
    row.append(person, scope, actions);
    return row;
  }));
}

async function load() {
  try {
    const latest = await request();
    if (managementAccessBlocked || workspaceView !== 'admins') return false;
    state = latest;
    drawRoster();
    add.hidden = !deckFeature('administrators') || !!deckOptions.demo;
    add.disabled = add.hidden;
    if (deckOptions.standalone) field.role.querySelector('option[value="global"]').disabled = true;
    message(pageMessage, state.accounts.length ? '' : deckT("暂无管理员记录。"));
    return true;
  } catch (error) {
    message(pageMessage, error.message, true);
    return false;
  }
}

function syncFields() {
  document.querySelector('#pool-options').hidden = field.role.value === 'global';
}

function openEditor(account = null) {
  if (saving) return;
  current = account;
  form.reset();
  document.querySelector('#editor-title').textContent = account ? deckT("编辑管理员") : deckT("新增管理员");
  if (deckOptions.standalone) field.fullname.maxLength = 48;
  field.alias.value = account?.alias || '';
  field.fullname.value = account?.fullname || '';
  field.email.readOnly = Boolean(account);
  field.email.value = account?.email || '';
  field.role.value = account?.global ? 'global' : 'pool';
  field.role.disabled = Boolean(account?.owner);
  document.querySelector('#pool-list').replaceChildren(...state.pools.map(pool => {
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.name = 'pool';
    checkbox.value = pool.id;
    checkbox.checked = Boolean(account?.pools.includes(pool.id));
    const option = label('', 'label');
    option.append(checkbox, document.createTextNode(pool.name));
    return option;
  }));
  if (account?.enabled && account.suspendedPools?.length) {
    const paused = account.suspendedPools.map(slug => slug.toUpperCase()).join(deckT("、"));
    document.getElementById('pool-list').append(label(paused + ` ${deckT("已停用。恢复时将继续保留此人的权限。")}`, 'small'));
  }
  syncFields();
  message(formMessage);
  editor.showModal();
  (account ? field.fullname : field.email).focus();
}

async function apply(data, status, notice) {
  if (saving) return;
  saving = true;
  save.disabled = true;
  closeEditor.disabled = true;
  try {
    await request({ ...data, version: state.version });
    if (editor.open) editor.close();
    if (await load()) message(pageMessage, notice);
  } catch (error) {
    if (error.status === 409) {
      if (editor.open) editor.close();
      if (await load()) message(pageMessage, deckT("管理员权限已更新。请查看最新名单后重新操作。"), true);
    } else {
      message(status, error.message, true);
    }
  } finally {
    saving = false;
    save.disabled = false;
    closeEditor.disabled = false;
  }
}

function revoke(account) {
  if (saving || !window.confirm(deckT("撤销 {0} 的管理权限？现有管理会话也会失权。", account.email))) return;
  apply({ action: 'Remove', email: account.email }, pageMessage, deckT("CPA Deck 权限已撤销。请同步检查 Cloudflare 的「{0}」并撤销该用户的会话。", deckLocale.accessRule));
}

add.addEventListener('click', () => openEditor());
closeEditor.addEventListener('click', () => editor.close());
editor.addEventListener('cancel', event => { if (saving) event.preventDefault(); });
field.role.addEventListener('change', syncFields);
form.addEventListener('submit', event => {
  event.preventDefault();
  if (saving) return;
  const global = field.role.value === 'global';
  const pools = global ? [] : Array.from(form.querySelectorAll('input[name="pool"]:checked'), option => option.value);
  if (!global && !pools.length && !(current?.enabled && current.suspendedPools?.length)) {
    message(formMessage, deckT("请选择至少一个号池。"), true);
    return;
  }
  if (global && !current?.global && !window.confirm(deckT("授予此邮箱全部号池和全局维护权限？"))) return;
  const data = { action: 'Set', email: field.email.value.trim(), global, pools };
  for (const name of ['alias', 'fullname']) {
    const value = field[name].value.trim();
    if (value !== current?.[name]) data[name] = value;
  }
  const existing = current?.enabled;
  apply(data, formMessage, existing ? deckT("管理员资料与权限已保存。") : deckT("CPA Deck 权限已保存。请确认 Cloudflare 的「{0}」允许该邮箱登录。", deckLocale.accessRule));
});


const registryEndpoint = '/ops-api/pools';
const registry = id => document.getElementById('registry-' + id);
const registryDialog = registry('dialog');
const registryForm = registry('form');
const registryFields = registry('fields');
const registryStatus = registry('status');
const registryList = registry('list');
const registryAdd = registry('add');
const registryConfirm = registry('confirm');
const registryCancel = registry('cancel');
const actions = { create: deckT("创建"), disable: deckT("停用"), enable: deckT("恢复") };
const registryAllowed = () => workspaceView === 'registry' && canManagePools && !managementAccessBlocked;
const jobRunning = job => ['queued', 'running'].includes(job?.status);
let registryState, draft, pollTimer;
let registryEpoch = 0;
let submitting = false;

function clearRegistry() {
  registryEpoch++;
  clearTimeout(pollTimer);
  registryDialog.close();
  registryForm.reset();
  message(registry('feedback'));
  registryList.replaceChildren();
  registry('details').replaceChildren();
  registry('count').textContent = registry('impact').textContent = '';
  registryAdd.disabled = true;
  registryState = draft = null;
  submitting = false;
  message(registryStatus, deckT("正在读取号池…"));
}

function drawRegistry() {
  const { pools, job } = registryState;
  const active = pools.filter(pool => pool.enabled);
  const pending = jobRunning(job);
  registry('count').textContent = deckT("{0} 个启用 · {1} 个停用", active.length, pools.length - active.length);
  registryAdd.hidden = !!deckOptions.standalone;
  registryAdd.disabled = pending || !!deckOptions.standalone;
  if (deckOptions.standalone) document.querySelector('.registry-note').textContent =
    deckT("新号池由服务配置登记。停用仅关闭 Deck 访问与展示，CPA 继续运行。恢复时原授权生效。");
  registryList.replaceChildren(...pools.map(pool => {
    const row = label('', 'article', 'admin-row');
    const title = label('', 'div');
    title.append(label(pool.name, 'strong'));
    if (pool.summary) title.append(label(pool.summary, 'small'));
    const status = label(pool.enabled ? deckT("已启用") : deckT("已停用"), 'div', 'admin-access');
    const controls = label('', 'div', 'admin-actions');
    const action = pool.enabled ? 'disable' : 'enable';
    const control = button(actions[action], () => openPool(action, pool.slug));
    control.setAttribute('aria-label', actions[action] + ' ' + pool.name);
    control.disabled = !!deckOptions.demo || pending || (pool.enabled && active.length === 1);
    if (!pending && control.disabled) control.title = deckT("至少保留一个启用的号池");
    controls.append(control);
    row.append(title, status, controls);
    return row;
  }));
  const progress = { queued: deckT("等待执行"), running: deckT("正在执行"), succeeded: deckT("已完成"), failed: deckT("失败") };
  message(registryStatus, job ? [job.slug.toUpperCase(), actions[job.action], progress[job.status], job.message].filter(Boolean).join(' · ') : '', job?.status === 'failed');
  return active;
}

async function refreshRegistry(retry = 0) {
  if (!registryAllowed() || registryDialog.open) return;
  clearTimeout(pollTimer);
  const epoch = ++registryEpoch;
  try {
    const latest = await request(null, registryEndpoint);
    if (epoch !== registryEpoch || !registryAllowed()) return;
    registryState = latest;
    const active = drawRegistry();
    if (jobRunning(latest.job)) {
      pollTimer = setTimeout(refreshRegistry, 2000);
    } else if (active.length !== Object.keys(poolDefinitions).length || active.some(pool => !poolDefinitions[pool.slug])) {
      await verifyManagementAccess();
    }
  } catch (error) {
    if (epoch !== registryEpoch || !registryAllowed()) return;
    if (jobRunning(registryState?.job) && retry < 5 && (!error.status || error.status >= 500)) {
      message(registryStatus, deckT("正在重新连接管理服务…"));
      pollTimer = setTimeout(() => refreshRegistry(retry + 1), 2500);
      return;
    }
    clearRegistry();
    message(registryStatus, deckT("无法读取号池，请刷新后再试。"), true);
  }
}

function openPool(action, slug = '') {
  if (!registryAllowed() || !registryState || jobRunning(registryState.job) || registryDialog.open) return;
  registryEpoch++;
  draft = { action, slug, version: registryState.version };
  registryForm.reset();
  registryFields.hidden = registryFields.disabled = action !== 'create';
  registry('preview').hidden = true;
  registry('title').textContent = action === 'create' ? deckT("新建号池") : actions[action] + ' ' + slug.toUpperCase();
  registryConfirm.textContent = deckT("预览");
  registryCancel.disabled = registryConfirm.disabled = false;
  message(registry('feedback'));
  registryDialog.showModal();
  if (action === 'create') registryForm.elements.slug.focus();
  else void submitPool();
}

async function submitPool() {
  if (!registryAllowed() || submitting || !draft || !registryDialog.open) return;
  const epoch = registryEpoch;
  const preview = registry('preview').hidden;
  const { action } = draft;
  if (preview && action === 'create') {
    draft.slug = registryForm.elements.slug.value;
    draft.summary = registryForm.elements.summary.value.trim();
  }
  submitting = true;
  registryFields.disabled = registryConfirm.disabled = registryCancel.disabled = true;
  const feedback = registry('feedback');
  message(feedback, preview ? deckT("正在核对变更…") : deckT("正在提交任务…"));
  try {
    const reply = await request({ ...draft, phase: preview ? 'preview' : 'apply' }, registryEndpoint);
    if (epoch !== registryEpoch || !registryAllowed()) return;
    if (preview) {
      const { pool } = reply;
      if (reply.version !== draft.version || pool.slug !== draft.slug) throw Object.assign(new Error(deckT("号池状态已变化，请核对后重试。")), {status:409});
      registryFields.hidden = true;
      registry('preview').hidden = false;
      registry('impact').textContent = reply.message;
      const details = registry('details');
      details.replaceChildren();
      for (const [key, value] of [[deckT("号池"), pool.name], [deckT("说明"), pool.summary], [deckT("公开页"), deckOptions.standalone ? pool.publicUrl : (document.querySelector('meta[name="deck-public"]')?.content || '') + '/' + pool.slug + '/']]) {
        if (value) details.append(label(key, 'dt'), label(value, 'dd'));
      }
      registryConfirm.textContent = deckT("确认{0}", actions[action]);
      message(feedback);
    } else {
      submitting = false;
      registryDialog.close();
      registryState.job = reply.job;
      drawRegistry();
      void refreshRegistry();
    }
  } catch (error) {
    if (epoch !== registryEpoch || !registryAllowed()) return;
    if (error.status === 409 || !preview || action !== 'create') {
      submitting = false;
      registryDialog.close();
      const text = error.status && error.status < 500 ? error.message : deckT("无法确认结果，请先查看任务状态。");
      const updated = refreshRegistry();
      const refreshEpoch = registryEpoch;
      await updated;
      if (refreshEpoch === registryEpoch && registryAllowed() && registryState && !jobRunning(registryState.job)) message(registryStatus, text, true);
    } else {
      message(feedback, error.status && error.status < 500 ? error.message : deckT("无法核对变更，请稍后重试。"), true);
    }
  } finally {
    if (epoch === registryEpoch) {
      registryConfirm.disabled = registryCancel.disabled = false;
      registryFields.disabled = registryFields.hidden;
      submitting = false;
      if (registryDialog.open && registryFields.hidden) registryCancel.focus();
    }
  }
}

registryAdd.addEventListener('click', () => openPool('create'));
registryCancel.addEventListener('click', () => registryDialog.close());
registryDialog.addEventListener('cancel', event => { if (submitting) event.preventDefault(); });
registryForm.addEventListener('submit', event => {
  event.preventDefault();
  void submitPool();
});

let reading;
export function activate() {
  if (workspaceView === 'maintenance') return refreshMaintenance();
  if (workspaceView === 'registry') return refreshRegistry();
  if (reading || saving || editor.open) return reading;
  add.disabled = true;
  list.replaceChildren();
  message(pageMessage, deckT("正在读取管理员名单…"));
  reading = load().finally(() => { reading = null; });
  return reading;
}

window.clearAdminView = () => {
  clearMaintenance();
  clearRegistry();
  editor.close();
  form.reset();
  message(pageMessage, deckT("正在读取管理员名单…"));
  state = current = null;
  list.replaceChildren();
  document.querySelector('#pool-list').replaceChildren();
  add.disabled = true;
};

// This module is loaded only on global administration pages.
const maint = id => document.getElementById('maintenance-' + id);
const verbs = {check:deckT("检查"), backup:deckT("备份"), upgrade:deckT("升级"), rollback:deckT("回退")};
const schedules = {
  enable_daily:deckT("启用自动升级"), disable_daily:deckT("暂停自动升级"),
  enable_backup:deckT("启用每日备份"), disable_backup:deckT("暂停每日备份")
};
const components = {cpa:'CLIProxyAPI', keeper:'Usage Keeper', billing:'Billing'};
const reasons = {
  capacity:deckT("没有足够的安全回收空间。"), protected:deckT("检测到受保护的文件，请核对恢复点。"),
  review:deckT("需要人工核对，自动任务已暂停。"), forbidden:deckT("授权已失效。"),
  busy:deckT("有任务正在运行，请稍后刷新。"), changed:deckT("状态已变化，请刷新后重新确认。"),
  no_backup:deckT("没有已验证的回退点。"), incompatible:deckT("当前数据与目标版本不兼容。"),
  candidate_incompatible:deckT("候选版本不兼容，已阻止升级。"),
  new_data:deckT("有新增数据，已阻止回退。"), unhealthy:deckT("健康检查未通过。"),
  unavailable:deckT("暂时无法读取维护状态。"), failed:deckT("操作未完成，请核对服务状态。")
};
const phases = {unchanged:deckT("无需更新"), updated:deckT("已升级"), backed_up:deckT("已备份"), queued:deckT("已排队"), running:deckT("执行中"), succeeded:deckT("已完成"), failed:deckT("失败"), interrupted:deckT("已中断")};
const maintApi = '/ops-api/maintenance';
const visibleMaintenance = () => canMaintain && workspaceView === 'maintenance' && !managementAccessBlocked;
let maintenanceEpoch = 0, maintenanceBusy = false, maintenanceTimer;
function clearMaintenance() {
  maintenanceEpoch++;
  clearTimeout(maintenanceTimer);
  maintenanceBusy = false;
  maint('dialog').close();
  maint('confirm').onclick = null;
  maint('list').replaceChildren();
  for (const key of ['target','title','impact','status']) maint(key).textContent = '';
}
function targetScope(item) {
  return item.component === 'cpa' ? deckT("全部启用池") : poolDefinitions[item.scope]?.name || item.scope;
}
function targetTitle(item) {
  return components[item.component] + ' · ' + targetScope(item);
}
function scheduleTime(daily) {
  if (!daily?.at) return '';
  const zone = daily.timezone === 'Etc/UTC' ? 'UTC' : daily.timezone;
  const clock = daily.at.endsWith(':00') ? daily.at.slice(0,5) : daily.at;
  return deckT("每日 {0}", [clock,zone].filter(Boolean).join(' '));
}
function maintenanceRow(item, opened) {
  const key = item.component + '-' + item.scope;
  const row = label('', 'article','maintenance-row');
  row.dataset.target = key;
  const main = label('', 'div', 'maintenance-main');
  const name = label('', 'div','maintenance-name');
  const version = item.current ? 'v' + item.current.replace(/^v/,'') : '—';
  name.append(label(targetScope(item),'strong'), label(version, 'span','maintenance-version'));
  const upgrade = item.actions.includes('upgrade');
  if (upgrade) name.append(label('→ ' + item.candidate, 'span', 'maintenance-update'));
  const latest = item.latest?.created || item.backupAt;
  const daily = item.daily;
  const policy = [daily?.backups && deckT("每日备份"), daily?.updates && deckT("自动升级")].filter(Boolean);
  const plan = label(policy.join(' · ') || (daily ? deckT("手动") : ''),'span','maintenance-plan');
  const time = label(latest ? deckT("最近备份") + ' ' + fmtShortTs(latest) : '', 'span','maintenance-time');
  if (latest) time.title = fmtTs(latest);
  const controls = label('', 'div', 'admin-actions');
  const more = label('', 'div','maintenance-more');
  more.id = 'maintenance-' + key;
  const toggle = button(deckT("管理"), () => expand(more.hidden));
  toggle.setAttribute('aria-controls', more.id);
  toggle.classList.add('maintenance-toggle');
  function expand(show) {
    more.hidden = !show;
    toggle.setAttribute('aria-expanded',String(show));
    toggle.textContent = show ? deckT("收起") : deckT("管理");
    toggle.setAttribute('aria-label', toggle.textContent + ' · ' + targetTitle(item));
  }
  expand(opened.has(key));
  function manual(action) {
    const b = button(verbs[action], () => previewMaintenance(item, action));
    b.disabled = !item.actions.includes(action);
    b.dataset.maintenance = action;
    b.setAttribute('aria-label',verbs[action] + ' · ' + targetTitle(item));
    if (action === 'upgrade' && !b.disabled) b.classList.add('btn-primary');
    return b;
  }
  controls.append(manual('check'),toggle);
  main.append(name,time,plan,controls);
  row.append(main);
  const failed = ['failed','interrupted'].includes(daily?.status);
  const state = failed && daily.backupSucceeded ? deckT("升级检查失败，独立备份已完成") : phases[daily?.status];
  const warnings = [failed && state, reasons[daily?.reason], reasons[item.reason], !item.healthy && !item.reason && deckT("异常")];
  const issue = [...new Set(warnings.filter(Boolean))].join(' · ');
  if (issue) row.append(label(issue,'p','maintenance-issue'));
  const manualActions = label('', 'div','admin-actions');
  manualActions.append(manual('backup'),manual('upgrade'),manual('rollback'));
  const details = label('', 'div','maintenance-info');
  const facts = [];
  if (item.latest) facts.push(deckT("最新备份 · {0} · {1}",item.latest.version,fmtTs(item.latest.created)),
    item.latest.reused && deckT("已复核并复用"));
  else if (latest) facts.push(deckT("备份 {0} · {1}",item.pointVersion,fmtTs(latest)));
  else facts.push(deckT("暂无备份记录"));
  if (item.actions.includes('rollback')) facts.push(deckT("回退版本 · {0}",item.pointVersion));
  else if (!item.reason) facts.push(deckT("暂无回退点"));
  if (!upgrade && !item.reason) facts.push(deckT("暂无候选版本"));
  details.append(label(facts.filter(Boolean).join(' · '),'p'));
  if (daily?.status) details.append(label([deckT("最近定时任务"), state, fmtTs(daily.updated)].filter(Boolean).join(' · '),'p'));
  more.append(details,manualActions);
  if (daily) {
    const scheduled = label('', 'div','admin-actions maintenance-schedule');
    for (const [supported, enabled, type] of [[item.automatic,daily.updates,'daily'],[item.snapshots,daily.backups,'backup']]) {
      if (!supported && !enabled) continue;
      const action = (enabled ? 'disable_' : 'enable_') + type;
      const target = {...item, expected:enabled ? daily.revoke : daily.expected};
      const b = button(schedules[action], () => previewMaintenance(target, action));
      b.dataset.maintenance = action;
      b.disabled = !enabled && (!item.healthy || !item.actions.includes(type === 'daily' ? 'check' : 'backup'));
      scheduled.append(b);
    }
    if (scheduled.childElementCount) {
      scheduled.prepend(label(deckT("维护计划"),'strong'));
      more.append(scheduled);
    }
  }
  row.append(more);
  return row;
}
function drawMaintenance({items,job}) {
  const status = maint('status'), list = maint('list');
  const note = job ? [targetTitle(job), verbs[job.action], phases[job.status], fmtTs(job.updated), reasons[job.reason]].filter(Boolean).join(' · ')
    : items.length ? '' : deckT("尚未接入任何组件。");
  message(status, note, ['failed','interrupted'].includes(job?.status));
  status.hidden = !note;
  if (jobRunning(job)) {
    list.replaceChildren();
    maintenanceTimer = setTimeout(refreshMaintenance, 3500);
    return;
  }
  const opened = new Set([...list.querySelectorAll('.maintenance-row:has([aria-expanded="true"])')].map(row => row.dataset.target));
  const groups = [];
  for (const [id,title] of Object.entries(components)) {
    const targets = items.filter(item => item.component === id);
    if (!targets.length) continue;
    const group = label('', 'section','maintenance-group');
    const heading = label('', 'div','maintenance-heading');
    const name = label(title,'h2');
    name.id = 'maintenance-heading-' + id;
    group.setAttribute('aria-labelledby',name.id);
    heading.append(name);
    const clock = scheduleTime(targets.find(item => item.daily?.at)?.daily);
    if (clock) heading.append(label(clock,'span','maintenance-clock'));
    group.append(heading,...targets.map(item => maintenanceRow(item,opened)));
    groups.push(group);
  }
  list.replaceChildren(...groups);
}
function maintenanceError(error) {
  maint('status').hidden = false;
  message(maint('status'), reasons[error.message] || reasons.unavailable, true);
}
async function refreshMaintenance() {
  if (!visibleMaintenance() || maintenanceBusy || maint('dialog').open) return;
  clearTimeout(maintenanceTimer);
  const epoch = maintenanceEpoch;
  maintenanceBusy = true;
  try {
    const payload = await request(null, maintApi);
    if (maintenanceEpoch === epoch && visibleMaintenance()) drawMaintenance(payload);
  } catch (error) {
    if (maintenanceEpoch === epoch) {
      maint('list').replaceChildren();
      maintenanceError(error);
    }
  } finally { if (maintenanceEpoch === epoch) maintenanceBusy = false; }
}
async function previewMaintenance({component, scope, expected},action) {
  if (!visibleMaintenance() || maintenanceBusy) return;
  const epoch = maintenanceEpoch;
  const valid = () => epoch === maintenanceEpoch && visibleMaintenance();
  const data = {component, scope, expected, action};
  maintenanceBusy = true;
  try {
    const {item, pools, ticket} = await request({...data,phase:'preview'},maintApi);
    if (!valid()) return;
    const dialog = maint('dialog'), confirm = maint('confirm');
    const title = verbs[action] || schedules[action];
    maint('title').textContent = title + ' · ' + targetTitle(item);
    const version = action === 'upgrade' ? item.candidate : action === 'rollback' ? item.pointVersion : '';
    const names = component === 'cpa' ? pools.map(s => poolDefinitions[s]?.name || s).join(', ') : scope;
    maint('target').textContent = [item.current, version && ('→ ' + version), names].filter(Boolean).join(' · ');
    maint('impact').textContent = action === 'enable_daily' ? deckT("每日检查，有更高的兼容版本时先验证恢复点，再切换程序。") :
      action === 'enable_backup' ? deckT("每日验证组件备份。状态相同且未过期时复用恢复点。") :
      action.startsWith('disable_') ? deckT("暂停后不再执行此定时操作，保留已有数据。") :
      action === 'check' ? deckT("检查当前组件状态。") :
      action === 'backup' ? deckT("创建并验证此组件的专用备份。") :
      deckT("切换程序可能短暂中断服务。保留当前数据，兼容性检查失败时停止。");
    if (action.startsWith('enable_') && item.daily?.at) maint('impact').textContent += ' ' + scheduleTime(item.daily);
    if (action === 'rollback' && item.daily?.updates) maint('impact').textContent += ' ' + deckT("回退将暂停此目标的自动升级。");
    confirm.textContent = deckT("确认{0}",title);
    confirm.onclick = async () => {
      if (!valid() || maintenanceBusy) return;
      maintenanceBusy = true;
      dialog.close();
      maint('list').replaceChildren();
      maint('status').hidden = false;
      message(maint('status'),deckT("正在提交…"));
      try {
        const result = await request({...data,phase:'apply',ticket},maintApi);
        if (valid() && result.changed) {
          maintenanceBusy = false;
          return await refreshMaintenance();
        }
        if (valid()) drawMaintenance({items:[],job:result.job});
      } catch (error) {
        if (valid()) maintenanceError(error);
      } finally { if (valid()) maintenanceBusy = false; }
    };
    maint('cancel').onclick = () => dialog.close();
    dialog.showModal();
  } catch (error) { if (valid()) maintenanceError(error); }
  finally { if (valid()) maintenanceBusy = false; }
}
