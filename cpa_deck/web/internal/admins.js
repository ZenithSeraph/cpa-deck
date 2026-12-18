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
  if (workspaceView === 'registry') return refreshRegistry();
  if (reading || saving || editor.open) return reading;
  add.disabled = true;
  list.replaceChildren();
  message(pageMessage, deckT("正在读取管理员名单…"));
  reading = load().finally(() => { reading = null; });
  return reading;
}

window.clearAdminView = () => {
  clearRegistry();
  editor.close();
  form.reset();
  message(pageMessage, deckT("正在读取管理员名单…"));
  state = current = null;
  list.replaceChildren();
  document.querySelector('#pool-list').replaceChildren();
  add.disabled = true;
};
