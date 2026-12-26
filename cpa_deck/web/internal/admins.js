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
let editorVersion;
let saving = false;

function permissionGroups(managed) {
  return [
    [deckT("供应商 Key"), {
      providers: [deckT("管理供应商 Key"), deckT("查看、添加、修改或删除本池的供应商密钥。")],
      models: [deckT("获取模型列表"), deckT("用填写的供应商 Key 查询可选模型，不生成内容。")],
      test: [deckT("测试手填 Key"), deckT("用表单里填写的供应商 Key 发一次短请求，可能收费。")],
    }],
    [deckT("上游账号"), {
      oauth: [deckT("添加 OAuth 账号"), managed ? deckT("通过供应商登录接入新账号。指定已有账号重新授权还需「编辑和启停账号」。") : deckT("通过供应商登录授权，接入新账号。")],
      accounts: [deckT("编辑和启停账号"), deckT("编辑、刷新登录凭据或手动启停账号。恢复自动暂停的账号还需「设置账号自动启停」。")],
      testSaved: [deckT("测试已保存凭据"), deckT("在 Billing 使用本池已有凭据发起测试，可能收费。")],
      importAccounts: [deckT("导入账号凭据"), deckT("上传凭据文件可能替换原账号，还需「编辑和启停账号」。")],
      exportAccounts: [deckT("导出账号凭据"), deckT("下载完整账号文件，可能包含可用于登录的令牌。")],
      deleteAccounts: [deckT("删除已接入账号"), deckT("从当前池移除账号。仍受自动暂停保护的账号不能直接删除。")],
    }],
    [deckT("账号额度"), {
      refresh: [deckT("刷新账号额度"), deckT("查询并更新额度或余额。已有自动启停规则仍会生效，不消耗重置次数。")],
      autoRefresh: [deckT("设置额度自动刷新"), deckT("修改 Keeper 定期查询额度的设置，账号自动启停策略不变。")],
      guard: [deckT("设置账号自动启停"), deckT("控制 Codex 额度用尽时自动暂停、额度恢复后自动启用。关闭后可能消耗 Credit。")],
      reset: [deckT("手动重置账号额度"), managed ? deckT("使用账号的重置机会恢复额度。成功后可按已有策略刷新。") : deckT("为单个账号重置额度，可能消耗一次重置机会。")],
      deleteQuotaHistory: [deckT("删除额度历史"), deckT("在 Keeper 删除指定账号的额度周期记录，不重置当前额度。")],
    }],
    [deckT("成员与密钥"), {
      members: [deckT("编辑成员资料"), managed ? deckT("修改成员简称、姓名和 Key 备注，保留使用统计。") : deckT("修改成员的简称和姓名。")],
      issue: [deckT("发放下游 Key"), deckT("为新成员或已有成员创建调用模型的 Key，发放时显示一次。")],
      revoke: [deckT("撤销下游 Key"), deckT("停止指定 Key 的使用，保留历史用量。")],
      keyView: [deckT("查看下游 Key 明文"), deckT("查看已发放的完整 Key。整组替换还需发放和撤销权限。")],
      limits: [deckT("设置预算与并发上限"), deckT("设置或取消下游 Key 的预算和并发上限。")],
      resetLimits: [deckT("重置预算用量"), deckT("重置下游 Key 或预算计划本期已用金额，不补充上游额度。")],
    }],
    [deckT("计费与用量"), {
      subscriptions: [deckT("管理订阅计费"), deckT("在 Keeper 设置、续订、撤回或删除成员的订阅计费规则。")],
      billing: [deckT("设置价格与计费路由"), deckT("编辑模型价格、同步参考价、调整计费路由。历史费用单独重算。")],
      recalculate: [deckT("重算历史费用"), deckT("在 Keeper 重新计算历史费用，可能改变以前的统计金额。")],
      resetStats: [deckT("重置成员统计"), deckT("在 Keeper 重置指定成员的统计，保留成员资料和 Key。")],
      deleteEvents: [deckT("删除计费记录"), deckT("清理 Billing 计费事件，可能影响历史用量和费用统计。")],
      ranking: [deckT("发布用量排行"), deckT("在 Keeper 登记、同步或撤下排行，可能向站外发送排行数据。")],
    }],
    [deckT("运行与日志"), {
      settings: [deckT("修改 CPA 请求设置"), deckT("调整请求路由、流式响应、模型别名和日志设置。不能修改主机或网关。")],
      clearCooldown: [deckT("清除请求冷却"), deckT("让 CPA 重新尝试已冷却的请求，不补充上游额度。")],
      diagnostics: [deckT("运行模型诊断"), deckT("用池内已有下游 Key 测试生成、流式响应和工具调用，会占用该 Key 的预算。")],
      sessions: [deckT("管理 Keeper 会话"), deckT("查看、修改或结束 Keeper 登录会话，不能管理 Deck 的管理员。")],
      viewLogs: [deckT("查看运行日志"), deckT("查看 Billing 插件日志。CPA 原始日志可能含密钥，还需「管理供应商 Key」和「查看下游 Key 明文」。")],
      deleteLogs: [deckT("删除运行日志"), deckT("清理 CPA 请求日志或 Billing 插件日志，保留计费事件。")],
    }],
  ];
}

const commonGrants = ['models','oauth','accounts','issue','members','refresh'];
const permissionOptions = document.getElementById('permission-options');
const permissionList = document.getElementById('permission-list');

function describeGrants(selected, options) {
  if (!selected.length) return deckT("只读");
  if (selected.length === options.length) return deckT("全部操作");
  return options.every(key => selected.includes(key) === commonGrants.includes(key))
    ? deckT("常用") : deckT("自定义 · {0} 项", selected.length);
}

const tally = document.getElementById('permission-tally');
const delta = document.getElementById('permission-delta');
const poolList = document.getElementById('pool-list');
const retainedPools = account => account?.enabled ? account.suspendedPools || [] : [];

function clearPermissions() {
  permissionList.onchange = poolList.onchange = field.email.oninput = null;
  permissionList.replaceChildren();
  document.getElementById('permission-presets').replaceChildren();
  document.getElementById('permission-note').textContent = '';
  tally.hidden = delta.hidden = true;
  const person = tally.querySelector('strong');
  person.textContent = person.title = '';
  tally.querySelector('span').textContent = '';
  delta.open = false;
  delta.querySelector('summary').textContent = '';
  delta.querySelector('div').replaceChildren();
}

function editPermissions(account) {
  const options = state.permissionOptions;
  permissionOptions.hidden = Boolean(account?.owner) || !Array.isArray(options);
  clearPermissions();
  if (permissionOptions.hidden) return;
  const selected = !account ? commonGrants : account.enabled ? account.permissions : [];
  const groups = [];
  for (const [title, entries] of permissionGroups(options.includes('settings'))) {
    const group = document.createElement('details');
    const summary = document.createElement('summary');
    const enabled = label('', 'span', 'permission-summary');
    summary.append(label(title, 'strong'), enabled);
    group.append(summary);
    const actions = [];
    for (const [key, [text, description]] of Object.entries(entries)) {
      if (!options.includes(key)) continue;
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.name = 'permission';
      box.value = key;
      box.checked = selected.includes(key);
      box.setAttribute('role', 'switch');
      const item = label('', 'label');
      const name = label(text);
      name.id = 'action-' + key;
      const note = label(description, 'small', 'permission-detail');
      note.id = 'explain-' + key;
      box.setAttribute('aria-labelledby', name.id);
      box.setAttribute('aria-describedby', note.id);
      item.append(name, note, box);
      group.append(item);
      actions.push({box, text});
    }
    if (actions.length) {
      permissionList.append(group);
      groups.push({enabled, actions});
    }
  }
  const presets = document.getElementById('permission-presets');
  tally.hidden = false;
  const person = tally.querySelector('strong');
  function showPerson() {
    person.textContent = person.title = field.email.value.trim();
  }
  field.email.oninput = showPerson;
  showPerson();
  const pools = [...poolList.querySelectorAll('input')];
  const retained = retainedPools(account).length;
  const actions = groups.flatMap(group => group.actions);
  const inputs = actions.map(action => action.box);
  function refresh() {
    const chosen = inputs.filter(item => item.checked).map(item => item.value);
    for (const {enabled, actions} of groups) {
      const titles = actions.filter(item => item.box.checked).map(item => item.text);
      const all = titles.length === actions.length && actions.length > 1;
      const list = titles.join(deckT("、"));
      enabled.textContent = all ? deckT("全部操作") : titles.length > 2
        ? deckT("已选 {0} 项", titles.length) : list || deckT("无额外操作");
      enabled.title = list;
      enabled.classList.toggle('inactive', !titles.length);
    }
    const active = pools.filter(box => box.checked).length;
    tally.querySelector('span').textContent = retained
      ? deckT("启用 {0} · 停用保留 {1} · 操作 {2}", active, retained, chosen.length)
      : deckT("{0} 个池 · {1} 项操作", active, chosen.length);
    if (account?.enabled) {
      const lines = [];
      for (const add of [true, false]) {
        const scope = pools.filter(box => box.checked === add && box.checked !== box.defaultChecked);
        const changed = actions.filter(({box}) => box.checked === add && selected.includes(box.value) !== add);
        if (scope.length) {
          const names = scope.map(box => box.parentElement.textContent).join(deckT("、"));
          lines.push(add ? deckT("新增号池（应用同一组权限） · {0}", names) : deckT("移除号池 · {0}", names));
        }
        if (changed.length) {
          const names = changed.map(item => item.text).join(deckT("、"));
          lines.push(add ? deckT("新增操作 · {0}", names) : deckT("收回操作 · {0}", names));
        }
      }
      delta.hidden = !lines.length;
      delta.querySelector('summary').textContent = deckT("核对权限变更");
      delta.querySelector('div').replaceChildren(...lines.map(text => label(text, 'p')));
    }
    const risks = [];
    if (chosen.includes('providers')) risks.push(deckT("查看供应商 Key"));
    if (chosen.includes('keyView')) risks.push(deckT("查看已发 Key 明文"));
    if (chosen.includes('exportAccounts')) risks.push(deckT("导出登录凭据"));
    if (chosen.some(key => ['test','testSaved','diagnostics'].includes(key))) risks.push(deckT("可能收费的测试"));
    if (chosen.includes('guard')) risks.push(deckT("关闭自动启停"));
    if (chosen.includes('reset')) risks.push(deckT("消耗重置次数"));
    if (chosen.includes('ranking')) risks.push(deckT("对外发布排行"));
    if (chosen.includes('deleteAccounts')) risks.push(deckT("删除账号"));
    if (chosen.some(key => ['deleteEvents','deleteQuotaHistory','deleteLogs'].includes(key))) risks.push(deckT("删除历史记录"));
    if (chosen.some(key => ['resetLimits','resetStats','recalculate'].includes(key))) risks.push(deckT("重置或重算数据"));
    const notes = risks.length ? [deckT("涉及{0}。", risks.join(deckT("、")))] : [];
    if (!active && retained) notes.push(deckT("停用池恢复后仍会应用本次权限。如需完全撤权，请在管理员名单选择「撤销权限」。"));
    if (chosen.includes('importAccounts') && !chosen.includes('accounts')) notes.push(deckT("导入凭据还需开启「编辑和启停账号」。"));
    if (chosen.includes('viewLogs') && (!chosen.includes('providers') || !chosen.includes('keyView'))) notes.push(deckT("只可查看 Billing 日志。查看 CPA 原始日志还需两类密钥权限。"));
    const note = document.getElementById('permission-note');
    note.textContent = notes.join(' ');
    note.hidden = !notes.length;
    for (const btn of presets.children) {
      btn.setAttribute('aria-pressed', String(inputs.every(box => box.checked === btn.grants.includes(box.value))));
    }
  }
  presets.replaceChildren(...[[deckT("只读"), []], [deckT("常用"), commonGrants], [deckT("全部"), options]].map(([text, grants]) => {
    const btn = button(text, () => {
      if (saving) return;
      for (const box of inputs) box.checked = grants.includes(box.value);
      refresh();
    });
    btn.grants = grants;
    return btn;
  }));
  permissionList.onchange = poolList.onchange = refresh;
  refresh();
}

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
  const editable = deckFeature('administrators') && !deckOptions.demo;
  if (!editable && !deckOptions.demo) {
    document.getElementById('admin-intro').textContent = deckT("管理员名单只读。请在托管配置中开启管理员分配。");
  }
  const poolNames = new Map(state.pools.map(pool => [pool.id, pool.name]));
  list.replaceChildren(...state.accounts.map(account => {
    const row = label('', 'article', 'admin-row');
    const person = label('', 'div');
    const name = deckOptions.standalone && account.owner && !deckOptions.demo
      ? deckT("总管理员") : account.fullname;
    person.append(label(name, 'strong'), label(account.email, 'small'));
    const access = account.owner ? deckT("总管理员 · 所有者") : [
        ...account.pools.map(pool => poolNames.get(pool) || pool),
        ...(account.suspendedPools || []).map(slug => slug.toUpperCase() + deckT("（已停用）"))
      ].join(deckT("、"));
    const scope = label(account.needsReview ? deckT("权限记录冲突，已停用。请重新授权。") :
      account.enabled ? access : deckT("已撤销"), 'div', 'admin-access');
    if (account.enabled && !account.owner && state.permissionOptions && account.permissions) {
      scope.append(label(describeGrants(account.permissions, state.permissionOptions), 'small'));
    }
    const actions = label('', 'div', 'admin-actions');
    if (editable && (!account.owner || state.canEditOwner)) {
      actions.append(button(account.owner ? deckT("编辑资料") : account.enabled ? deckT("编辑池管理员") : deckT("重新授权"),
        () => openEditor(account)));
    }
    if (editable && account.enabled && !account.owner) actions.append(button(deckT("撤销权限"), () => revoke(account)));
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
    message(pageMessage, state.accounts.length ? '' : deckT("暂无管理员记录。"));
    return true;
  } catch (error) {
    message(pageMessage, error.message, true);
    return false;
  }
}

function openEditor(account = null) {
  if (saving || !state) return;
  current = account;
  editorVersion = state.version;
  form.reset();
  document.querySelector('#editor-title').textContent = account?.owner
    ? deckT("编辑资料") : account ? deckT("编辑池管理员") : deckT("新增池管理员");
  if (deckOptions.standalone) field.fullname.maxLength = 48;
  field.alias.value = account?.alias || '';
  field.fullname.value = account?.fullname || '';
  field.email.readOnly = Boolean(account);
  field.email.value = account?.email || '';
  document.querySelector('#pool-options').hidden = Boolean(account?.owner);
  poolList.replaceChildren(...state.pools.map(pool => {
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.name = 'pool';
    checkbox.value = pool.id;
    checkbox.defaultChecked = Boolean(account?.enabled && account.pools.includes(pool.id));
    const option = label('', 'label');
    option.append(checkbox, document.createTextNode(pool.name));
    return option;
  }));
  const retained = retainedPools(account);
  if (retained.length) {
    const paused = retained.map(slug => slug.toUpperCase()).join(deckT("、"));
    poolList.append(label(deckT("{0} 已停用。恢复后应用本次保存的权限。", paused), 'small'));
  }
  editPermissions(account);
  message(formMessage);
  editor.showModal();
  editor.scrollTop = 0;
  (account ? field.fullname : field.email).focus();
}

async function apply(data, status, notice, version = state.version) {
  if (saving) return;
  saving = true;
  save.disabled = true;
  closeEditor.disabled = true;
  const fields = [...form.querySelectorAll('input:enabled,select:enabled,#permission-presets button:enabled')];
  fields.forEach(input => { input.disabled = true; });
  try {
    await request({ ...data, version });
    if (editor.open) editor.close();
    if (await load()) message(pageMessage, notice);
  } catch (error) {
    if (error.status === 409) {
      if (editor.open) editor.close();
      state = current = editorVersion = null;
      list.replaceChildren();
      add.disabled = true;
      if (await load()) message(pageMessage, deckT("未保存。请核对最新的管理员名单和号池状态后重试。"), true);
    } else {
      message(status, error.message, true);
    }
  } finally {
    saving = false;
    fields.forEach(input => { input.disabled = false; });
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
form.addEventListener('submit', event => {
  event.preventDefault();
  if (saving || !editor.open || !state) return;
  const email = current?.email || field.email.value.trim();
  if (!current && state.accounts.some(account => account.email.toLowerCase() === email.toLowerCase())) {
    message(formMessage, deckT("该邮箱已在管理员名单中，请从名单编辑权限。"), true);
    field.email.focus();
    return;
  }
  const global = current?.owner === true;
  const pools = global ? [] : Array.from(form.querySelectorAll('input[name="pool"]:checked'), option => option.value);
  if (!global && !pools.length && !retainedPools(current).length) {
    message(formMessage, deckT("请选择至少一个号池。"), true);
    return;
  }
  const data = { action: current ? 'Set' : 'Add', email, global, pools };
  if (!global && !permissionOptions.hidden) {
    if (permissionList.querySelectorAll('input').length !== state.permissionOptions.length) {
      message(formMessage, deckT("权限选项已更新，请刷新页面后重试。"), true);
      return;
    }
    data.permissions = Array.from(permissionList.querySelectorAll('input:checked'), box => box.value);
  }
  for (const name of ['alias', 'fullname']) {
    const value = field[name].value.trim();
    if (value !== current?.[name]) data[name] = value;
  }
  const existing = current?.enabled;
  apply(data, formMessage, existing ? deckT("管理员资料与权限已保存。") : deckT("CPA Deck 权限已保存。请确认 Cloudflare 的「{0}」允许该邮箱登录。", deckLocale.accessRule), editorVersion);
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
const actions = { edit: deckT("编辑"), create: deckT("创建"), disable: deckT("停用"), enable: deckT("恢复") };
const registryAllowed = () => workspaceView === 'registry' && canManagePools && !managementAccessBlocked;
const jobRunning = job => ['queued', 'running'].includes(job?.status);
// Only one administration view is active. Timers watch receipts, never submit work.
let pollTimer, pendingPoll;
function stopPolling() {
  clearTimeout(pollTimer);
  pendingPoll = null;
}
function pollWhenVisible(callback, delay) {
  stopPolling();
  pendingPoll = callback;
  if (!document.hidden) {
    pollTimer = setTimeout(() => {
      if (!document.hidden && pendingPoll === callback) {
        pendingPoll = null;
        callback();
      }
    }, delay);
  }
}
document.addEventListener('visibilitychange', async () => {
  if (document.hidden) {
    clearTimeout(pollTimer);
    return;
  }
  const next = pendingPoll;
  if (next && await verifyManagementAccess() && next === pendingPoll && !document.hidden) {
    stopPolling();
    next();
  }
});
let registryState, draft;
let registryEpoch = 0;
let submitting = false;

function clearRegistry() {
  registryEpoch++;
  stopPolling();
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
    if (pool.code && pool.code.toLowerCase() !== pool.name.toLowerCase()) title.append(label(pool.code,'span','pool-code'));
    if (pool.summary) title.append(label(pool.summary, 'small'));
    const status = label(pool.enabled ? deckT("已启用") : deckT("已停用"), 'div', 'admin-access');
    const controls = label('', 'div', 'admin-actions');
    if (registryState.editable === true && !deckOptions.standalone) {
      const edit = button(actions.edit, () => openPool('edit',pool.slug));
      edit.disabled = pending || !!deckOptions.demo;
      edit.setAttribute('aria-label',actions.edit+' '+pool.name);
      edit.dataset.editPool = pool.slug;
      controls.append(edit);
    }
    const action = pool.enabled ? 'disable' : 'enable';
    const control = button(actions[action], () => openPool(action, pool.slug));
    control.setAttribute('aria-label', actions[action] + ' ' + pool.name);
    control.disabled = !!deckOptions.demo || pending || (pool.enabled && active.length === 1);
    if (!pending && control.disabled) control.title = deckOptions.demo ? deckT("离线演示 · 只读") : deckT("至少保留一个启用的号池");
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
  stopPolling();
  const epoch = ++registryEpoch;
  try {
    const latest = await request(null, registryEndpoint);
    if (epoch !== registryEpoch || !registryAllowed()) return;
    registryState = latest;
    const active = drawRegistry();
    if (jobRunning(latest.job)) {
      pollWhenVisible(refreshRegistry, 2000);
    } else if (active.length !== Object.keys(poolDefinitions).length || active.some(pool =>
          !poolDefinitions[pool.slug] || (latest.editable &&
          (poolDefinitions[pool.slug].name !== pool.name || (poolDefinitions[pool.slug].code || pool.slug) !== pool.code)))) {
      await verifyManagementAccess();
    }
  } catch (error) {
    if (epoch !== registryEpoch || !registryAllowed()) return;
    if (jobRunning(registryState?.job) && retry < 5 && (!error.status || error.status >= 500)) {
      message(registryStatus, deckT("正在重新连接管理服务…"));
      pollWhenVisible(() => refreshRegistry(retry + 1), 2500);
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
  const editing = action === 'edit';
  const fields = registryForm.elements;
  registryFields.hidden = registryFields.disabled = action !== 'create' && !editing;
  registry('name').hidden = fields.displayName.disabled = !editing;
  fields.displayName.required = editing;
  registry('retire').hidden = fields.acknowledge.disabled = true;
  fields.acknowledge.required = false;
  if (editing) {
    const pool = registryState.pools.find(item => item.slug === slug);
    if (!pool || !registryState.editable || deckOptions.standalone) return;
    fields.displayName.value = pool.name;
    fields.slug.value = pool.code;
    fields.summary.value = pool.summary || '';
  }
  registry('preview').hidden = true;
  registry('title').textContent = action === 'create' ? deckT("新建号池") : editing ? deckT("编辑号池")
    : actions[action] + ' ' + (registryState.pools.find(item => item.slug === slug)?.name || slug.toUpperCase());
  registryConfirm.textContent = deckT("预览");
  registryCancel.disabled = registryConfirm.disabled = false;
  message(registry('feedback'));
  registryDialog.showModal();
  if (editing) fields.displayName.focus();
  else if (action === 'create') fields.slug.focus();
  else void submitPool();
}

async function submitPool() {
  if (!registryAllowed() || submitting || !draft || !registryDialog.open) return;
  const epoch = registryEpoch;
  const preview = registry('preview').hidden;
  const { action } = draft;
  const editing = action === 'edit';
  const before = registryState.pools.find(item => item.slug === draft.slug);
  if (preview && (action === 'create' || editing)) {
    if (editing) {
      draft.code = registryForm.elements.slug.value;
      draft.displayName = registryForm.elements.displayName.value.trim();
    } else draft.slug = registryForm.elements.slug.value;
    draft.summary = registryForm.elements.summary.value.trim();
  }
  if (!preview && editing && draft.retire && !registryForm.elements.acknowledge.checked) return;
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
      if (editing) {
        const retiring = before.code === draft.code ? '' : before.code;
        if (!reply.ticket || !reply.expires || reply.retire !== retiring ||
            pool.name !== draft.displayName || pool.code !== draft.code || pool.summary !== draft.summary)
          throw Object.assign(new Error(deckT("号池状态已变化，请核对后重试。")),{status:409});
        Object.assign(draft,{ticket:reply.ticket,expires:reply.expires,retire:retiring});
        registry('retire').hidden = registryForm.elements.acknowledge.disabled = !retiring;
        registryForm.elements.acknowledge.required = !!retiring;
      }
      registryFields.hidden = true;
      registry('preview').hidden = false;
      registry('impact').textContent = reply.message;
      const details = registry('details');
      details.replaceChildren();
      const publicUrl = deckOptions.standalone || Object.hasOwn(pool, 'publicUrl') ? pool.publicUrl :
        (document.querySelector('meta[name="deck-public"]')?.content || '') + '/' + pool.slug + '/';
      const rows = [[deckT("显示名称"),pool.name],[deckT("说明"),pool.summary]];
      if (draft.retire) {
        registry('impact').textContent = deckT("先通知使用者修改 Base URL。保存后旧地址立即停用，不转发。原有 Key 和数据不变。");
        rows.push([deckT("原地址"),before.baseUrl],[deckT("新地址"),pool.baseUrl]);
        if (before.publicUrl) rows.push([deckT("原公开页"),before.publicUrl]);
      } else if (pool.baseUrl) rows.push(["Base URL",pool.baseUrl]);
      rows.push([deckT("公开页"),publicUrl]);
      for (const [key, value] of rows) {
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
    if (error.status === 409 || !preview || (action !== 'create' && !editing)) {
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
  state = current = editorVersion = null;
  list.replaceChildren();
  poolList.replaceChildren();
  clearPermissions();
  message(formMessage);
  add.disabled = true;
};

// This module is loaded only on global administration pages.
const maint = id => document.getElementById('maintenance-' + id);
const verbs = {refresh:deckT("刷新参考价"),check:deckT("检查"), backup:deckT("备份"), upgrade:deckT("升级"), rollback:deckT("回退")};
const schedules = {
  enable_prices:deckT("开启每日刷新"),disable_prices:deckT("暂停每日刷新"),
  enable_manual:deckT("开启手动更新"), enable_check:deckT("每日只检查"), schedule:deckT("调整时间"),
  enable_daily:deckT("启用自动升级"), disable_daily:deckT("暂停自动升级"),
  enable_backup:deckT("启用每日备份"), disable_backup:deckT("暂停每日备份")
};
const components = {deck:'CPA Deck', cpa:'CLIProxyAPI', keeper:'Usage Keeper', billing:'Billing', prices:deckT("Billing 参考价")};
const actionName = (component,action) => component === 'deck' && action === 'disable_daily'
  ? deckT("改为手动") : verbs[action] || schedules[action];
const reasons = {
  window:deckT("维护时间不足，已跳过未开始的操作。"), window_unsupported:deckT("请先接入支持维护窗口的安装器。"),
  price_failed:deckT("参考价未通过校验。"), protection:deckT("未定价保护未通过校验。"), currency:deckT("价格币种异常。"), timeout:deckT("操作超时，请核对结果。"),
  incomplete:deckT("部分号池未接入，请核对后再操作。"), versions:deckT("未找到全部号池都能使用的版本。"),
  restored:deckT("更新未通过验证，已恢复上一版。"),
  schedule_unavailable:deckT("无法读取定时器，请核对本机服务。"),
  timer_mismatch:deckT("定时器与更新设置不一致，请重新选择更新方式。"),
  clock_window:deckT("开启 Deck 自动任务前，请在维护时段内为它留足时间。"),
  clock_conflict:deckT("开启 Deck 自动任务前，请先给它选择一个与其他组件错开的时间。"),
  disabled:deckT("Deck 自身更新已关闭。"),
  unbound:deckT("尚未连接本机更新服务。"),
  capacity:deckT("没有足够的安全回收空间。"), protected:deckT("检测到受保护的文件，请核对恢复点。"),
  review:deckT("需要人工核对，自动任务已暂停。"), forbidden:deckT("授权已失效。"),
  busy:deckT("有任务正在运行，请稍后刷新。"), changed:deckT("状态已变化，请刷新后重新确认。"),
  no_backup:deckT("没有已验证的回退点。"), incompatible:deckT("当前数据与目标版本不兼容。"),
  candidate_incompatible:deckT("候选版本不兼容，已阻止升级。"),
  new_data:deckT("有新增数据，已阻止回退。"), unhealthy:deckT("健康检查未通过。"),
  unavailable:deckT("暂时无法读取维护状态。"), failed:deckT("操作未完成，请核对服务状态。")
};
const phases = {skipped:deckT("已跳过"),available:deckT("发现新版"), unchanged:deckT("无需更新"), updated:deckT("已升级"), backed_up:deckT("已备份"), queued:deckT("已排队"), running:deckT("执行中"), succeeded:deckT("已完成"), failed:deckT("失败"), interrupted:deckT("已中断")};
const maintApi = '/ops-api/maintenance';
const visibleMaintenance = () => canMaintain && workspaceView === 'maintenance' && !managementAccessBlocked;
let maintenanceEpoch = 0, maintenanceBusy = false;
function clearMaintenance() {
  maintenanceEpoch++;
  watchingJob=null;
  reconnects=0;
  stopPolling();
  maintenanceBusy = false;
  maint('dialog').close();
  resetEditor();
  maint('confirm').onclick = null;
  maint('list').replaceChildren();
  for (const key of ['target','title','impact','status']) maint(key).textContent = '';
}
function targetTitle(item) {
  const pool = item.scope !== 'all' && (poolDefinitions[item.scope]?.name || item.scope);
  return [components[item.component], pool].filter(Boolean).join(' · ');
}
const displayZone = zone => zone === 'Etc/UTC' ? 'UTC' : zone;
const shortClock = stamp => stamp?.length === 8 && stamp.endsWith(':00') ? stamp.slice(0,5) : stamp;
const versionLabel = version => version ? 'v' + version.replace(/^v/,'') : '—';
const poolName = scope => poolDefinitions[scope]?.name || scope;
function scheduleTime(daily) {
  return daily?.at ? deckT("每日 {0}", [shortClock(daily.at),displayZone(daily.timezone)].filter(Boolean).join(' ')) : '';
}
function nextTime(clock,id) {
  if (!clock?.nextAt?.[id]) return '';
  try {
    return new Intl.DateTimeFormat(deckLocale.tag, {month:'short',day:'numeric',hour:'2-digit',
      minute:'2-digit',second:clock.nextAt[id]%60 ? '2-digit' : undefined,hourCycle:'h23',timeZone:clock.timezone}).format(clock.nextAt[id]*1000);
  } catch { return ''; }
}
function duration(seconds) {
  return seconds < 60 ? deckT("{0}秒",seconds) : deckT("{0}分{1}秒", Math.floor(seconds/60), seconds%60);
}
function runTime(receipt, zone) {
  const {startedAt:start,updated:end,status} = receipt || {};
  if (!end) return '';
  if (!zone) return fmtShortTs(end);
  try {
    const fmt = new Intl.DateTimeFormat(deckLocale.tag,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23',timeZone:zone});
    if (!start || end<start || ['running','interrupted'].includes(status)) return fmt.format(end*1000);
    const elapsed = end===start ? deckT("不到 1 秒") : duration(end-start);
    return fmt.formatRange(start*1000,end*1000)+' · '+elapsed;
  } catch { return fmtShortTs(end); }
}
function roundText(summary, clock) {
  if (!summary || !clock?.timezone) return '';
  const parts = [summary.date,deckT("已完成 {0}/{1}",summary.completed,summary.total)];
  if (summary.failed) parts.push(deckT("失败 {0} 项",summary.failed));
  if (summary.skipped) parts.push(deckT("跳过 {0} 项",summary.skipped));
  if (summary.unconfirmed) {
    const missing=summary.missing?.map(id=>components[id]).filter(Boolean);
    parts.push(missing?.length===1 && summary.unconfirmed===1
      ? deckT("{0} 定时记录待核对",missing[0]) : deckT("缺少定时记录 {0} 项",summary.unconfirmed));
  }
  if (summary.finishedAt || summary.lastFinishedAt) {
    const end = new Intl.DateTimeFormat(deckLocale.tag,{hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23',timeZone:clock.timezone});
    if (!summary.finishedAt) {
      parts.push(deckT("最近一项于 {0} 结束",end.format(summary.lastFinishedAt*1000)));
      return parts.join(' · ');
    }
    parts.push(deckT("{0} 完成",end.format(summary.finishedAt*1000)));
    const gap = summary.remaining;
    if (gap>0) parts.push(deckT("提前 {0}",duration(gap)));
    if (gap<0) parts.push(deckT("超出时段 {0}",duration(-gap)));
    if (summary.unchanged) parts.push(deckT("组件无新版"));
  }
  return parts.join(' · ');
}
// Keep the current state visible. Only a confirmed preview may change it.
function automaticControl(item) {
  const {daily,component:id} = item;
  const price = id==='prices', deck = id==='deck';
  const enabled = price ? item.automatic : daily?.updates;
  const title = price ? deckT("自动刷新") : deckT("自动更新");
  const action = (enabled ? 'disable_' : 'enable_') + (price ? 'prices' : 'daily');
  const target = deck || price ? item : {...item,expected:enabled ? daily?.revoke : daily?.expected};
  const supported = deck || price ? item.actions.includes(action) :
    !!daily && !daily.updatesMixed && (enabled || (item.automatic && item.healthy && item.actions.includes('check')));
  const control = button(title, () => previewMaintenance(target,action));
  control.className = 'maintenance-switch';
  control.setAttribute('role','switch');
  control.setAttribute('aria-label',title+' · '+targetTitle(item));
  control.setAttribute('aria-checked',String(!!enabled));
  control.disabled = !supported || (!deckOptions.demo && !target.expected);
  if (!control.disabled) control.dataset.maintenance = action;
  control.prepend(label('','i'));
  return control;
}
function showSchedule(item, clock) {
  const {component:id} = item;
  const price = id==='prices', deck = id==='deck';
  const daily = price ? item : item.daily;
  const block = label('', 'div','maintenance-plan');
  const mode = label('','div','maintenance-mode');
  const when = label('','div','maintenance-when');
  const mixed = daily?.updatesMixed || daily?.backupsMixed;
  const active = price ? item.automatic : daily?.backups || daily?.updates || daily?.checkOnly || mixed;
  const time = clock?.times?.[id] || daily?.at;
  const zone = clock?.times?.[id] ? clock.timezone : daily?.timezone;
  const blockers = daily?.blockers || [item.reason];
  const needsTime = deck && blockers.some(x=>['clock_conflict','clock_window','window'].includes(x));
  if (price && item.external) mode.append(label(deckT("由服务器管理")));
  else if (!deck && !price && daily?.updatesMixed) mode.append(label(deckT("部分号池已开启")));
  else mode.append(automaticControl(item));
  if (time && active) {
    const full = scheduleTime({at:time,timezone:zone});
    const at = label(clock?.timezone===zone ? shortClock(time) : full,'span','maintenance-clock');
    at.setAttribute('aria-label',full);
    const next = nextTime(clock,id);
    at.title = next ? full+' · '+deckT("下次执行 {0}",next) : full;
    when.append(at);
  }
  if (deck) {
    const unavailable = ['review','timer_mismatch','schedule_unavailable','unavailable'].includes(item.reason);
    if (!active) when.append(label(['unbound','disabled'].includes(item.reason) ? deckT("未开启") :
      unavailable ? deckT("待核对") : deckT("仅手动")));
    if (daily?.checkOnly) when.append(label(deckT("每日只检查")));
    if (needsTime && clock && item.actions.includes('schedule')) {
      const adjust = button(deckT("先调整时间"),()=>editClock(item,clock,true));
      adjust.className='maintenance-adjust';
      when.append(adjust);
    } else if (blockers.includes('window_unsupported')) when.append(label(deckT("安装器需更新")));
    else if (item.actions.includes('enable_manual')) when.append(taskButton(item,'enable_manual'));
  } else if (price) {
    if (!active) when.append(label(item.external ? deckT("外部调度") : item.bound && !item.reason ? deckT("仅手动") : deckT("待核对")));
  } else {
    if (!active) when.append(label(deckT("仅手动")));
    else if (daily?.backupsMixed) when.append(label(deckT("部分池每日备份")));
    else if (daily?.backups) when.append(label(deckT("每日备份")));
  }
  block.append(mode,when);
  return block;
}
function taskButton(item,action) {
  const title = actionName(item.component,action);
  const control = button(action==='refresh' ? deckT("刷新") : title, () => previewMaintenance(item, action));
  control.dataset.maintenance = action;
  control.disabled = !item.actions.includes(action);
  control.setAttribute('aria-label', title + ' · ' + targetTitle(item));
  if (action === 'upgrade' && !control.disabled) control.classList.add('btn-primary');
  return control;
}
function showPolicy(item) {
  const box = label('', 'div','admin-actions maintenance-schedule');
  const daily = item.daily;
  if (!daily) return box;
  if (item.component === 'deck') {
    for (const mode of ['enable_check','disable_daily']) {
      if (mode==='disable_daily' && daily.updates) continue;
      if (!item.actions.includes(mode)) continue;
      box.append(taskButton(item,mode));
    }
  } else {
    for (const [supported,field,type] of [[item.automatic,'updates','daily'],[item.snapshots,'backups','backup']]) {
      const enabled = daily[field], mixed = daily[field+'Mixed'];
      if (type==='daily' && !mixed) continue;
      for (const prefix of (mixed ? ['enable_','disable_'] : [enabled ? 'disable_' : 'enable_'])) {
        const pause = prefix === 'disable_';
        if (!supported && !pause) continue;
        const action = prefix + type;
        const target = {...item, expected:pause ? daily.revoke : daily.expected};
        const change = button(schedules[action], () => previewMaintenance(target, action));
        change.dataset.maintenance = action;
        change.disabled = !pause && (!item.healthy || !item.actions.includes(type === 'daily' ? 'check' : 'backup'));
        box.append(change);
      }
    }
  }
  if (box.childElementCount) box.prepend(label(deckT("自动任务"),'strong'));
  return box;
}
function scheduledReason(reason, status) {
  if (status==='skipped' && reason==='day_changed') return deckT("已跨过当地午夜，保留下次计划。");
  if (status==='skipped' && reason==='manual') return deckT("当天已手动发起，未重复刷新。");
  return reason==='busy' && status==='skipped' ? deckT("其他维护任务占用，本次已跳过。") : reasons[reason];
}
function renderPriceRow(item,main,more,name,detail,controls,clock) {
  const pools=item.pools || [], stamp=item.last?.updated || Math.max(0,...pools.map(p=>p.checkedAt||0));
  const problem=item.reason || item.last?.reason;
  const failed=pools.filter(p=>p.checkedAt && !p.ok);
  const stale=pools.some(p=>p.stale);
  const expired=pools.some(p=>p.stale && p.refreshedAt) ? deckT("目录已过期") : deckT("暂无有效目录");
  const success=pools.length && pools.every(p=>p.ok);
  const skipped=item.last?.status==='skipped';
  const text=item.last?.status==='running' ? phases.running :
    failed.length ? deckT("未通过 {0} 个池",failed.length) : stale ? expired :
    skipped && !item.reason ? phases.skipped : problem ? deckT("待核对") : success ? deckT("已校验") :
    item.automatic ? deckT("等待首次刷新") : deckT("暂无记录");
  const bad=failed.length || stale || (problem && !['busy','window','day_changed'].includes(problem));
  name.append(label(text,'span',bad ? 'maintenance-issue' : 'maintenance-version'));
  const plan = showSchedule(item,clock);
  if (stamp) detail.append(label(skipped ? deckT("最近调度") : deckT("最近检查"),'span'),label(fmtShortTs(stamp),'span'));
  if (item.actions.includes('refresh')) controls.prepend(taskButton(item,'refresh'));
  main.append(name,plan,detail,controls);
  const details=label('','div','maintenance-info');
  const next=item.automatic && nextTime({timezone:item.timezone,nextAt:{prices:item.nextAt}},'prices');
  const source = item.last?.scheduled===true ? deckT("最近定时任务") : item.last?.scheduled===false ? deckT("手动刷新") : '';
  const status=[source,phases[item.last?.status],scheduledReason(problem,item.last?.status),runTime(item.last,item.timezone),next&&deckT("下次执行 {0}",next+' '+displayZone(item.timezone))].filter(Boolean);
  if (item.external) status.push(deckT("外部调度，不受 Deck 维护时段约束。"));
  if (item.bound && item.last?.id && item.last.scheduled==null) status.push(deckT("旧版记录未标明执行来源。"));
  if (item.last?.completed!=null && item.last.completed<pools.length) status.push(deckT("已回读 {0}/{1} 个池",item.last.completed,pools.length));
  if (status.length) details.append(label(status.join(' · '),'p'));
  if (item.lastScheduled) {
    const prior = item.lastScheduled;
    details.append(label([deckT("最近定时任务"),phases[prior.status],scheduledReason(prior.reason,prior.status),runTime(prior,item.timezone)].filter(Boolean).join(' · '),'p'));
  }
  details.append(label(deckT("校验时的模型价格覆盖"),'strong'));
  const members=label('','ul','maintenance-members');
  for (const pool of pools) {
    const line=label('','li');
    const value=pool.covered==null ? '—' : pool.covered+' / '+pool.available;
    const last=pool.refreshedAt ? deckT("最近有效目录 {0}",fmtShortTs(pool.refreshedAt)) : deckT("暂无有效目录");
    const check=pool.sampledAt ? deckT("本池校验 {0}",fmtShortTs(pool.sampledAt)) :
      pool.checkedAt ? deckT("回执时间 {0}",fmtShortTs(pool.checkedAt)) : '';
    const missing=pool.attempt==='unchecked' && deckT("本次未确认");
    line.append(label(poolName(pool.scope),'strong'),label(value),label([check,last,missing,pool.pending && deckT("待定价 {0} 个 · 已拦截",pool.pending)].filter(Boolean).join(' · ')));
    const issue=reasons[pool.reason] || (pool.checkedAt && !pool.ok ? reasons.price_failed : pool.stale && (pool.refreshedAt ? deckT("目录已过期") : deckT("暂无有效目录")));
    if (issue) line.append(label(issue,'span','maintenance-issue'));
    members.append(line);
  }
  details.append(members,label(deckT("暂停上游可能缩小目录。价格校验不测试实际调用，恢复后按原计划核对。"),'p'));
  more.append(details);
  if (!item.automatic && item.actions.includes('disable_prices')) {
    more.append(taskButton(item,'disable_prices'));
  }
}
function scheduledSteps(outcome) {
  if (!outcome) return '';
  const states = {...phases,protected:deckT("升级前已备份"),review:deckT("待核对")};
  return ['check','upgrade','backup'].filter(key=>states[outcome[key]])
    .map(key=>outcome[key]==='protected' ? states.protected : verbs[key]+' · '+states[outcome[key]]).join('　');
}
function maintenanceRow(item,opened,clock) {
  const id = item.component, key = id + '-' + item.scope;
  const row = label('', 'article','maintenance-row maintenance-group');
  row.dataset.target = key;
  const main = label('', 'div','maintenance-main');
  const name = label('', 'div','maintenance-name');
  const title = label(targetTitle(item),'h2');
  title.id = 'maintenance-heading-' + key;
  row.setAttribute('aria-labelledby',title.id);
  const upgrade = item.actions.includes('upgrade');
  const text = item.mixed ? deckT("版本不一致") : versionLabel(item.current);
  const version = label(text,'span','maintenance-version');
  if (upgrade) version.append(label(' → ' + versionLabel(item.candidate),'span','maintenance-update'));
  name.append(title);
  if (id!=='prices') name.append(version);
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
  const controls = label('', 'div', 'admin-actions');
  if (upgrade) controls.append(taskButton(item,'upgrade'));
  if (item.actions.includes('check')) controls.append(taskButton(item,'check'));
  controls.append(toggle);
  const latest = item.latest?.created || item.backupAt, daily = item.daily;
  const detail = label('', 'div','maintenance-time');
  if (id==='prices') {
    renderPriceRow(item,main,more,name,detail,controls,clock);
    row.append(main,more);
    return row;
  }
  if (id === 'deck') {
    if (item.checked) detail.append(label(deckT("上次检查"),'span'),label(fmtShortTs(item.checked),'span'));
  } else {
    if (latest) detail.append(label(deckT("最近备份"),'span'), label(fmtShortTs(latest),'span'));
  }
  const plan = showSchedule(item,clock);
  main.append(name,plan,detail,controls);
  row.append(main);
  const failed = ['failed','interrupted'].includes(daily?.status);
  const checkFailed = daily?.outcome?.check==='failed' || item.members?.some(p=>p.outcome?.check==='failed');
  const state = failed && daily.backupSucceeded
    ? checkFailed ? deckT("升级检查失败，独立备份已完成") : deckT("独立备份已完成")
    : phases[daily?.status];
  const setupHint = id==='deck' && ['clock_conflict','clock_window','window_unsupported'].includes(item.reason);
  const dailyReason = scheduledReason(daily?.reason,daily?.status);
  const warnings = [daily?.backupStale && deckT("每日备份已逾期"), dailyReason, failed && state, !setupHint && reasons[item.reason], !item.healthy && !item.reason && deckT("异常")];
  const issue = [...new Set(warnings.filter(Boolean))].join(' · ');
  if (issue && item.reason !== 'disabled') {
    const muted = ['unbound','versions','incomplete','schedule_unavailable','window'].includes(item.reason) || (daily?.status==='skipped' && !daily.backupStale && item.healthy && !item.reason);
    row.append(label(issue,'p',muted ? 'maintenance-note' : 'maintenance-issue'));
  }
  const details = label('', 'div','maintenance-info');
  const facts = [];
  const blockedRollback = deckT("旧版与当前数据不兼容，不能直接回退。");
  if (id === 'deck') {
    const blockers = daily?.blockers || (setupHint ? [item.reason] : []);
    facts.push(...blockers.filter(reason=>reason!=='window').map(reason=>reasons[reason]));
    if (item.checked) facts.push(deckT("上次检查") + ' ' + fmtTs(item.checked));
    facts.push(item.reason === 'unbound' ? deckT("请在服务器上启用 Deck 更新服务，才能在这里检查和安装新版。") + ' ' + deckT("参阅发行包中的更新服务指南。") + ' ' + (deckLocale.tag.startsWith('en') ? 'docs/UPDATES_EN.md' : 'docs/UPDATES.md')
      : deckT("只更新 Deck 程序和界面。安装时管理页会短暂断开，账号和账本保留。"));
  } else {
    if (item.latest) facts.push(deckT("最新备份 · {0} · {1}",item.latest.version,fmtTs(item.latest.created)),
      item.latest.reused && deckT("已复核并复用"));
    else if (latest) facts.push(deckT("最近备份")+' '+fmtTs(latest));
    else if (!latest && !item.members?.length) facts.push(deckT("暂无备份记录"));
    if (item.actions.includes('rollback')) facts.push(deckT("回退版本 · {0}",item.pointVersion));
    else if (!item.reason && !item.members?.length) facts.push(item.rollbackReason ? blockedRollback : deckT("暂无回退点"));
  }
  if (facts.length) details.append(label(facts.filter(Boolean).join(' · '),'p'));
  if (daily?.status) details.append(label([deckT("最近定时任务"), state, dailyReason, runTime(daily,daily.timezone)].filter(Boolean).join(' · '),'p'));
  const steps = scheduledSteps(daily?.outcome);
  if (steps) details.append(label(steps,'p'));
  const next = nextTime(clock,id);
  if (next && (daily?.updates || daily?.backups || daily?.checkOnly)) {
    details.append(label(deckT("下次执行 {0}",next+' '+displayZone(clock.timezone)),'p'));
  }
  if (item.members?.length) {
    const members = label('','ul','maintenance-members');
    for (const pool of item.members) {
      const status = scheduledReason(pool.dailyReason,pool.dailyStatus || daily?.status) || reasons[pool.reason] || (!pool.healthy && deckT("异常"));
      const member = label('','li');
      const backup = pool.backupAt ? deckT("最近备份") + ' ' + fmtShortTs(pool.backupAt) : deckT("暂无备份记录");
      member.append(label(poolName(pool.scope),'strong'),label(versionLabel(pool.current)),
        label(pool.rollbackReason ? backup+' · '+blockedRollback : backup));
      if (pool.verifiedAt) member.append(label([pool.reused ? deckT("已复核并复用") : deckT("新建并验证"),fmtShortTs(pool.verifiedAt)].join(' · '),'span','maintenance-outcome'));
      const steps = scheduledSteps(pool.outcome);
      if (steps) member.append(label(steps,'span','maintenance-outcome'));
      const problem = [pool.backupStale && deckT("每日备份已逾期"),status].filter(Boolean).join(' · ');
      if (problem) member.append(label(problem, 'span', 'maintenance-issue'));
      members.append(member);
    }
    details.append(members);
  }
  const manual = label('', 'div','admin-actions');
  if (id !== 'deck') {
    const rollback=taskButton(item,'rollback');
    manual.append(taskButton(item,'backup'),rollback);
    if (rollback.disabled && !item.reason && item.members?.length && !item.members.some(pool=>pool.rollbackReason)) manual.append(label(deckT("暂无回退点")));
  }
  const policy = showPolicy(item);
  more.append(details);
  if (manual.childElementCount) more.append(manual);
  if (policy.childElementCount) more.append(policy);
  row.append(more);
  return row;
}
function resetEditor() {
  maint('editor').replaceChildren();
  maint('editor').hidden = true;
  maint('confirm').disabled = false;
  maint('dialog').classList.remove('editing-time');
}
function timeSelect(display,values,value) {
  const field = document.createElement('select');
  field.setAttribute('aria-label',display);
  for (const option of values) field.add(new Option(option, option));
  field.value = value;
  return field;
}
function editClock(item,clock,focusDeck=false) {
  const dialog=maint('dialog'), editor=maint('editor'), confirm=maint('confirm');
  resetEditor();
  dialog.classList.add('editing-time');
  maint('title').textContent=deckT("自动任务时间");
  maint('target').textContent=deckT("按当地时间每日运行。修改时间不会开启任务。");
  maint('impact').textContent='';
  editor.hidden=false;
  const timezone=label(deckT("时区"),'label','clock-zone');
  const zones = new Set([displayZone(clock.timezone),'UTC',displayZone(Intl.DateTimeFormat().resolvedOptions().timeZone)]);
  try { Intl.supportedValuesOf('timeZone').forEach(zone=>zones.add(displayZone(zone))); } catch {}
  const zone=timeSelect(deckT("时区"),[...zones].filter(Boolean).sort(),displayZone(clock.timezone));
  zone.name='timezone';
  timezone.append(zone);
  editor.append(timezone);
  const choices = {};
  const values=(count,step)=>Array.from({length:count},(_,i)=>String(i*step).padStart(2,'0'));
  for (const id of ['cpa','keeper','billing','prices','deck']) {
    const stamp=clock.times[id];
    if (!stamp) continue;
    const standard=stamp.endsWith(':00') && Number(stamp.slice(3,5))%5===0;
    const [h,m]=(standard ? stamp : clock.suggested[id]).split(':');
    const line=label('','div','clock-row');
    line.dataset.component=id;
    const name=label(id==='deck' && clock.deckActive===false ? components[id]+' · '+deckT("未开启") : components[id],'strong');
    const fields=label('','div','clock-fields');
    const hour=timeSelect(components[id]+' · '+deckT("小时"),values(24,1),h);
    const minute=timeSelect(components[id]+' · '+deckT("分钟"),values(12,5),m);
    hour.name=id+'-hour';
    minute.name=id+'-minute';
    fields.append(hour,label(':'),minute);
    line.append(name,fields);
    if (!standard) {
      const keep = button(shortClock(stamp)+' · '+deckT("修改"),()=>{
        keep.hidden=true;
        fields.hidden=false;
        hour.focus();
        changed();
      });
      keep.classList.add('clock-keep');
      fields.hidden=true;
      line.append(keep);
    }
    choices[id]=()=>fields.hidden || (hour.value+':'+minute.value+':00')===stamp ? stamp : hour.value+':'+minute.value;
    editor.append(line);
  }
  let windowValue;
  if (typeof clock.window==='string') {
    const scope = label('','div','clock-window');
    const header=label('','label','clock-limit');
    const enabled=document.createElement('input');
    enabled.type='checkbox';
    enabled.name='limit-hours';
    enabled.checked=!!clock.window;
    header.append(enabled,label(deckT("限定维护时段"),'strong'));
    const fields=label('','div','clock-period');
    const inputs=(clock.window || '02:00-05:00').split('-').map((stamp,i)=>{
      const title=i ? deckT("结束") : deckT("开始");
      const [h,m]=stamp.split(':');
      const block=label('','div','clock-fields');
      const hour=timeSelect(title+' · '+deckT("小时"),values(24,1),h);
      const minute=timeSelect(title+' · '+deckT("分钟"),values(12,5),m);
      hour.name=i ? 'end-hour' : 'start-hour';
      minute.name=i ? 'end-minute' : 'start-minute';
      block.append(label(title),hour,label(':'),minute);
      fields.append(block);
      return ()=>hour.value+':'+minute.value;
    });
    scope.append(header,fields);
    editor.append(scope);
    windowValue=()=>{
      fields.hidden=!enabled.checked;
      return enabled.checked ? inputs.map(get=>get()).join('-') : '';
    };
  }
  const hint = label('','p','clock-hint');
  editor.append(hint);
  const timing=()=>({...(windowValue ? {window:windowValue()} : {}),timezone:zone.value==='UTC' ? 'Etc/UTC' : zone.value,
    times:Object.fromEntries(Object.entries(choices).map(([k,get])=>[k,get()]))});
  function changed() {
    const draft=timing();
    const ticks=Object.entries(draft.times).filter(([key])=>key!=='deck' || clock.deckActive!==false).map(([,v])=>{
      const [h,m,s=0]=v.split(':').map(Number);
      return h*3600+m*60+s;
    }).sort((a,b)=>a-b);
    const closest=Math.min(...ticks.map((v,i)=>(ticks[i+1] ?? ticks[0]+86400)-v));
    const dirty=draft.window!==clock.window || draft.timezone!==clock.timezone || Object.keys(choices).some(k=>draft.times[k]!==clock.times[k]);
    let warning='';
    if (draft.window) {
      const seconds=v=>{const [h,m,s=0]=v.split(':').map(Number);return h*3600+m*60+s;};
      const [start,end]=draft.window.split('-').map(seconds);
      const length=(end-start+86400)%86400;
      if (!length) warning=deckT("开始和结束时间不能相同。");
      for (const [id,minutes] of Object.entries(clock.reserve||{})) {
        if (!draft.times[id] || (id==='deck' && !clock.deckActive)) continue;
        if ((seconds(draft.times[id])-start+86400)%86400+minutes*60>=length) {
          warning=warning||deckT("{0} 需在时段内预留超过 {1} 分钟。",components[id],minutes);
        }
      }
    }
    confirm.disabled=!dirty || closest===0 || !!warning;
    hint.textContent=warning || (closest===0 ? deckT("请选择不同的执行时间。") : closest<1200
      ? deckT("相邻任务间隔较短。备份或升级较慢时，建议多留一些时间。")
      : draft.window ? deckT("时间不足时跳过，已开始的切换会完成。") : deckT("每 5 分钟一档。已有时间保持原值，除非你主动修改。"));
  }
  editor.onchange=changed;
  changed();
  confirm.textContent=deckT("核对修改");
  confirm.onclick=async()=>{
    if (confirm.disabled || maintenanceBusy) return;
    const draft=timing();
    dialog.close();
    await previewMaintenance(item,'schedule',draft);
  };
  maint('cancel').onclick=()=>dialog.close();
  dialog.showModal();
  const deckRow=editor.querySelector('[data-component="deck"]');
  const field=focusDeck && deckRow?.querySelector('.clock-keep:not([hidden]),.clock-fields:not([hidden]) select');
  (field || zone).focus();
}

function maintenanceHeader(items,clock,pools,summary) {
  const bar=label('','div','maintenance-bar');
  const deck=items.find(item=>item.component==='deck');
  const info=label('','div','maintenance-summary');
  info.append(label(deckT("自动任务"),'h2'));
  const scopes=pools.length>0 && deckT("全部启用池（{0}）", fmtNumber(pools.length));
  const zone=clock?.timezone || items.find(item=>item.daily?.timezone)?.daily.timezone;
  const description=[scopes,displayZone(zone),clock?.window,!clock && deckT("时间由服务器管理")].filter(Boolean).join(' · ');
  const lines=label('','div');
  lines.append(label(description));
  const progress=roundText(summary,clock);
  if (progress) lines.append(label(progress,'div','maintenance-progress'));
  info.append(lines);
  bar.append(info);
  if (clock && deck?.actions.includes('schedule')) {
    const edit=button(schedules.schedule,()=>editClock(deck,clock));
    edit.id='maintenance-clock-edit';
    bar.append(edit);
  }
  return bar;
}
function jobNote(job) {
  if (!job) return '';
  const verb=actionName(job.component,job.action);
  const parts = [targetTitle(job), verb, phases[job.result] || phases[job.status]];
  if (job.total) {
    parts.push(deckT("已完成 {0}/{1}",fmtNumber((job.completed?.length||0)+(job.skipped?.length||0)),fmtNumber(job.total)));
    if (job.skipped?.length) parts.push(deckT("已是目标版本 {0}",job.skipped.map(poolName).join(', ')));
    if (job.atPool) parts.push(poolName(job.atPool));
    if (job.status==='failed' && job.completed?.length) parts.push(deckT("已处理 {0}",job.completed.map(poolName).join(', ')));
    if (job.updatesPaused) parts.push(deckT("已暂停本组件的自动升级，请核对各池版本。"));
  }
  if (job.updated) parts.push(fmtShortTs(job.updated));
  parts.push(job.component==='deck' && job.action==='upgrade' && job.reason==='changed'
    ? deckT("更新条件已变化，请重新检查版本。") : reasons[job.reason]);
  return parts.filter(Boolean).join(' · ');
}
let watchingJob=null, reconnects=0;
function drawMaintenance({items,job,deckJob,pools=[],schedule,componentError,dailySummary}) {
  const status = maint('status'), list = maint('list');
  const jobs=[job,deckJob].filter(Boolean).sort((a,b)=>b.updated-a.updated);
  const running=jobs.find(jobRunning);
  const shown=running || jobs.find(entry=>entry.id===watchingJob) || jobs[0];
  const note = [componentError && deckT("无法读取组件状态，请检查维护适配器。"), shown ? jobNote(shown) : items.length ? '' : deckT("尚未接入任何组件。")].filter(Boolean).join(' · ');
  message(status, note, componentError || ['failed','interrupted'].includes(shown?.status));
  status.hidden = !note;
  if (running) {
    watchingJob=running.id;
    list.querySelectorAll('button').forEach(node=>node.disabled=true);
    list.setAttribute('aria-busy','true');
    pollWhenVisible(refreshMaintenance, 3500);
    return;
  }
  watchingJob=null;
  list.removeAttribute('aria-busy');
  const opened = new Set([...list.querySelectorAll('.maintenance-toggle[aria-expanded="true"]')].map(toggle => toggle.closest('.maintenance-row').dataset.target));
  const focused = document.activeElement;
  const key=focused.closest('.maintenance-row')?.dataset.target;
  const action=focused.dataset.maintenance;
  const rows=[];
  for (const id of Object.keys(components)) {
    for (const item of items.filter(row=>row.component===id)) rows.push(maintenanceRow(item,opened,schedule));
  }
  const hasPlan = schedule || items.some(item=>item.component!=='deck');
  list.replaceChildren(...(hasPlan ? [maintenanceHeader(items,schedule,pools,dailySummary)] : []),...rows);
  if (key) {
    const row=rows.find(r=>r.dataset.target===key);
    const next=action && [...(row?.querySelectorAll('button') || [])].find(b=>b.dataset.maintenance===action && !b.disabled);
    (next || row?.querySelector('.maintenance-toggle'))?.focus({preventScroll:true});
  }
}
function maintenanceError(error) {
  maint('status').hidden = false;
  message(maint('status'), reasons[error.message] || reasons.unavailable, true);
}
async function refreshMaintenance() {
  if (!visibleMaintenance() || maintenanceBusy || maint('dialog').open) return;
  stopPolling();
  const epoch = maintenanceEpoch;
  maintenanceBusy = true;
  try {
    const unbound = !deckOptions.demo && !deckOptions.deckUpdates && !deckOptions.features?.maintenance;
    const payload = unbound ? {items:[{component:'deck',scope:'all',current:deckOptions.version,reason:'unbound',actions:[]}]}
      : await request(null,maintApi);
    if (maintenanceEpoch===epoch && visibleMaintenance()) {
      reconnects=0;
      drawMaintenance(payload);
    }
  } catch (error) {
    if (maintenanceEpoch!==epoch) return;
    if (watchingJob && (!error.status || error.status>=500) && reconnects++<7) {
      message(maint('status'),deckT("正在重新连接，稍后查看任务结果…"));
      pollWhenVisible(refreshMaintenance, Math.min(2000*reconnects,10000));
    } else {
      maint('list').replaceChildren();
      maintenanceError(error);
    }
  } finally { if (maintenanceEpoch === epoch) maintenanceBusy = false; }
}
function impactText(action,item) {
  const self=item.component==='deck';
  if (action==='refresh') return deckT("本次只刷新参考价，保留自定义价格和历史账本。");
  if (action==='enable_prices') return deckT("每天 {0} 刷新全部启用池的参考价。",shortClock(item.at)+' '+displayZone(item.timezone));
  if (action==='schedule') return deckT("只改下方列出的时间。已关闭的任务保持关闭。");
  if (action==='enable_manual') return deckT("允许总管理员手动检查和安装 Deck 稳定版。不启用自动更新。");
  if (action==='enable_check') return deckT("每天检查 Deck 稳定版。发现新版本后等待你确认安装。");
  if (action==='enable_daily') return self ? deckT("每天检查 Deck 稳定版，有更高的兼容版本时备份并安装。仅重启 Deck。")
    : deckT("每日检查，有更高的兼容版本时先验证恢复点，再切换程序。");
  if (action==='enable_backup') return deckT("每日验证组件备份。状态相同且未过期时复用恢复点。");
  if (action.startsWith('disable_')) return deckT("暂停后不再执行此定时操作，保留已有数据。");
  if (action==='check') return self ? deckT("从官方 GitHub 检查 Deck 稳定版，不安装。") : deckT("检查当前组件状态。");
  if (action==='backup') return deckT("创建并验证此组件的专用备份。");
  if (self) return deckT("核验安装包并备份后只重启 Deck。页面会自动重新连接。");
  return deckT("切换程序可能短暂中断服务。保留当前数据，兼容性检查失败时停止。");
}
async function previewMaintenance({component, scope, expected},action,timing) {
  if (!visibleMaintenance() || maintenanceBusy) return;
  const epoch=maintenanceEpoch;
  const valid=()=>epoch===maintenanceEpoch && visibleMaintenance();
  const data={component,scope,expected,action,...(timing ? {timing} : {})};
  maintenanceBusy=true;
  try {
    let preview;
    if (deckOptions.demo) {
      preview=await request(null,maintApi);
      preview.item=preview.items.find(row=>row.component===component);
    } else preview=await request({...data,phase:'preview'},maintApi);
    const {item,pools=[],ticket,schedule}=preview;
    if (!valid()) return;
    const dialog=maint('dialog'), confirm=maint('confirm');
    resetEditor();
    const title=actionName(component,action);
    maint('title').textContent=timing ? deckT("核对自动任务时间") : title+' · '+targetTitle(item);
    const version=action==='upgrade' ? item.candidate : action==='rollback' ? item.pointVersion : '';
    const names=component==='deck' ? '' : scope==='all' ? pools.map(poolName).join(', ') : poolName(scope);
    const target=maint('target');
    target.textContent=[item.mixed ? deckT("版本不一致") : item.current,version && ('→ '+version),names].filter(Boolean).join(' · ');
    if (timing) {
      target.textContent=schedule.timezone===timing.timezone ? displayZone(timing.timezone)
        : displayZone(schedule.timezone)+' → '+displayZone(timing.timezone);
      if (schedule.window!==timing.window) {
        target.append(label(deckT("维护时段")+' · '+(schedule.window||deckT("未限制"))+' → '+(timing.window||deckT("未限制")),'span','clock-change'));
      }
      for (const [id,value] of Object.entries(timing.times)) {
        const before=schedule.times[id];
        if (before!==value || schedule.timezone!==timing.timezone) {
          target.append(label(components[id]+' · '+shortClock(before)+(before!==value ? ' → '+shortClock(value) : ''),'span','clock-change'));
        }
      }
    }
    const impact=maint('impact');
    impact.textContent=impactText(action,item);
    if (action.startsWith('enable_') && action!=='enable_manual' && item.daily?.at) impact.textContent+=' '+scheduleTime(item.daily);
    if (action==='rollback' && item.daily?.updates) impact.textContent+=' '+deckT("回退将暂停此目标的自动升级。");
    if (item.members?.length>1 && ['upgrade','rollback','enable_daily'].includes(action)) {
      impact.textContent+=' '+deckT("逐池校验和切换。某池失败后停止，保留已完成的结果。");
    }
    if (deckOptions.demo) {
      impact.textContent+=' '+deckT("离线演示仅供预览，不会执行操作。");
      confirm.textContent=deckT("结束预览");
      confirm.onclick=maint('cancel').onclick=()=>dialog.close();
      dialog.showModal();
      return;
    }
    confirm.textContent=timing ? deckT("保存时间") : deckT("确认{0}",title);
    confirm.onclick=async()=>{
      if (!valid() || maintenanceBusy) return;
      maintenanceBusy=true;
      confirm.disabled=true;
      dialog.close();
      maint('status').hidden=false;
      message(maint('status'),deckT("正在提交…"));
      try {
        const result=await request({...data,phase:'apply',ticket},maintApi);
        if (!valid()) return;
        if (jobRunning(result.job)) drawMaintenance({items:[],job:result.job});
        else {
          watchingJob=result.job?.id || null;
          maintenanceBusy=false;
          await refreshMaintenance();
        }
      } catch (error) {
        if (valid()) {
          maintenanceError(error);
          if (!error.status || error.status>=500) {
            watchingJob='pending';
            pollWhenVisible(refreshMaintenance, 2000);
          }
        }
      } finally { if (valid()) maintenanceBusy=false; }
    };
    maint('cancel').onclick=()=>dialog.close();
    dialog.showModal();
  } catch (error) { if (valid()) maintenanceError(error); }
  finally { if (valid()) maintenanceBusy=false; }
}
