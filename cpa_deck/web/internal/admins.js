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
const directorySearch = document.getElementById('admin-search');
const matchCount = document.getElementById('admin-matches');
let directoryGrant;
let rosterEpoch = 0;
let state;
let current;
let editorVersion;
let saving = false;

function permissionGroups() {
  return [
    [deckT("供应商 Key"), {
      providerReplace: [deckT("更换供应商 Key"), deckT("输入新 Key 替换原值，原 Key 保持隐藏。")],
      providerReveal: [deckT("查看供应商 Key 明文"), deckT("可以复制上游密钥，可能在站外产生费用。")],
      providerDelete: [deckT("删除供应商 Key"), deckT("删除最后一把 Key 时同时移除该供应商组。")],
      providerModels: [deckT("修改供应商模型"), deckT("修改此供应商的下游可用模型。共享或特殊配置由总管理员在 CPA 中处理。")],
    }],
    [deckT("上游设置"), {
      accountEdit: [deckT("修改账号备注"), deckT("只允许修改备注，调度在下方单独授权。")],
      accountStatus: [deckT("停用上游账号"), deckT("手动停止使用本池上游账号。")],
      accountEnable: [deckT("重新启用账号"), deckT("恢复手动停用的账号，不解除自动保护。")],
      deleteAccounts: [deckT("删除已接入账号"), deckT("从当前池移除账号。仍受自动暂停保护的账号不能直接删除。")],
      fast: [deckT("管理 Fast"), deckT("允许或过滤本池所有用户的服务档位选择。不会改变 Billing 计费设置。")],
    }],
    [deckT("账号额度"), {
      resetCheck: [deckT("查询重置次数"), deckT("查询可用次数，不消耗重置机会。")],
      reset: [deckT("手动重置账号额度"), deckT("为单个账号重置额度，可能消耗一次重置机会。")],
      guard: [deckT("开启 Credit 保护"), deckT("额度用尽时自动暂停，确认恢复后自动启用。")],
      guardDisable: [deckT("关闭 Credit 保护"), deckT("关闭自动保护后可能消耗 Credit。")],
      resumePaused: [deckT("立即恢复自动暂停的账号"), deckT("仅号池负责人可获此权限。无需立即恢复时，等待额度恢复。")],
    }],
    [deckT("上游调度"), {
      routeView: [deckT("查看调度配置"), deckT("查看本池 CPA 的调度策略和原生可用选项。")],
      routeMode: [deckT("更改调度策略"), deckT("选择 CPA 支持的账号分配方式。")],
      routePriority: [deckT("调整优先级"), deckT("调整上游优先级，数值越大通常越优先。")],
      routeWeight: [deckT("调整分配权重"), deckT("按权重分配时，调整同级上游的相对正权重。")],
      routeAffinity: [deckT("设置会话亲和"), deckT("按 CPA 原生规则尽量让同一会话使用同一账号。")],
      routeExclude: [deckT("排除或恢复上游"), deckT("允许用权重或分配方式排除上游或恢复分配。")],
      lastUpstream: [deckT("中断最后一个上游"), deckT("允许停用、删除或排除最后一个可用上游，还需相应的操作权限。")],
    }],
    [deckT("成员与密钥"), {
      issue: [deckT("发放下游 Key"), deckT("按本池发放模板创建 Key，发放时显示一次。")],
      revoke: [deckT("撤销下游 Key"), deckT("停止指定 Key 的使用，保留历史用量。同时有发放权限时可轮换 Key。")],
      keyView: [deckT("查看下游 Key 明文"), deckT("可复制用户已在用的完整 Key。拿到它就可以使用该用户的预算。")],
      deleteMember: [deckT("移除无 Key 成员"), deckT("从本池移除没有有效 Key 的成员。保留其他池的身份和历史用量。")],
      linkMember: [deckT("关联未归属 Key"), deckT("把原生 Key 关联到本池新成员或没有 Key 的成员。")],
    }],
    [deckT("预算与并发"), {
      limits: [deckT("管理预算金额"), deckT("查看和设置有限预算，并决定本池公开页是否显示预算。")],
      concurrency: [deckT("管理并发上限"), deckT("查看和设置有限并发，并决定本池公开页是否显示并发。")],
      batchLimits: [deckT("批量调整限制"), deckT("批量操作仍需相应的预算或并发权限。")],
      budgetCycle: [deckT("更改预算周期"), deckT("调整周期或统一起点可能重置当期已用额度。")],
      unlimitedBudget: [deckT("解除预算限制"), deckT("同时有预算权限时可取消预算上限。")],
      unlimitedConcurrency: [deckT("解除并发限制"), deckT("同时有并发权限时可取消并发上限。")],
      template: [deckT("设置发放模板"), deckT("设置本池以后发放的 Key 默认限制，不会改变已有 Key。")],
    }],
    [deckT("号池设置与检查"), {
      publicPage: [deckT("启停公开页"), deckT("控制匿名访问本池页面，仍受站点配置限制。")],
      poolEdit: [deckT("编辑号池信息"), deckT("修改托管号池的名称和简介。")],
      diagnostics: [deckT("查看检查结果"), deckT("查看本池脱敏后的接口检查结果。")],
      diagnosticRun: [deckT("执行接口检查"), deckT("还需查看检查结果权限。最多发起三次模型请求，可能计费。")],
    }],
    [deckT("基础功能"), {
      providerAdd: [deckT("新增供应商 Key"), deckT("新增供应商时选择初始模型，或向已有组添加一把 Key。")],
      oauth: [deckT("添加上游账号"), deckT("通过 OAuth 添加账号。按服务选择浏览器回调或设备码，无需上传凭据文件。")],
      refresh: [deckT("刷新账号额度"), deckT("查询并更新账号额度。已有自动启停规则仍会生效，不消耗重置次数。")],
      models: [deckT("获取模型列表"), deckT("查看所选上游账号或供应商 Key 的模型列表，不生成内容。")],
      test: [deckT("测试手填 Key"), deckT("用表单里填写的供应商 Key 发一次短请求，可能收费。")],
      testSaved: [deckT("测试已保存凭据"), deckT("用选定的上游账号或已保存的供应商 Key 发一次测试请求，可能收费。")],
      members: [deckT("编辑成员资料"), deckT("修改成员的简称和姓名。")],
    }],
  ];
}

const profileNames = {
  daily:deckT("日常管理员"), advanced:deckT("高级管理员"), lead:deckT("号池负责人")
};

const permissionOptions = document.getElementById('permission-options');
const permissionList = document.getElementById('permission-list');

const presets = document.getElementById('permission-presets');
const picker = document.getElementById('permission-picker');
const tally = document.getElementById('permission-tally');
const delta = document.getElementById('permission-delta');
const poolList = document.getElementById('pool-list');
const retainedPools = account => account?.enabled ? account.suspendedPools || [] : [];
const sameGrants = (a, b) => a.length === b.length && a.every(key => b.includes(key));
const sameAdministrator = (original, current) => deckOptions.standalone ||
  (typeof original.memberId === 'string' && original.memberId.length > 0 && original.memberId === current?.memberId);
let readGrants;

function describeGrants(selected, profile) {
  if (Object.hasOwn(profileNames, profile)) {
    const title = profileNames[profile];
    const exact = sameGrants(selected, [...state.profiles[profile], ...state.basicPermissions]);
    return exact ? title : deckT("{0} · 已调整",title);
  }
  if (selected.length) return deckT("旧版授权 · {0} 项", selected.length);
  return deckOptions.tibosay ? deckT("旧版 · 0 项业务操作") : deckT("旧版只读");
}

function validPermissions(keys, options) {
  return Array.isArray(keys) && new Set(keys).size === keys.length && keys.every(k => options.includes(k));
}

function supportsProfiles(snapshot) {
  const options = snapshot.permissionOptions;
  const basic = snapshot.basicPermissions;
  const groups = permissionGroups();
  const known = groups.slice(0,-1).flatMap(([,fields]) => Object.keys(fields));
  const shared = Object.keys(groups.at(-1)[1]);
  return snapshot.scopedPermissions === true &&
    validPermissions(snapshot.excludedDailyPermissions, options || []) &&
    validPermissions(snapshot.leadOnlyPermissions, options || []) &&
    validPermissions(options, known) && options.length === known.length &&
    validPermissions(basic, shared) && basic.length === shared.length &&
    Object.keys(profileNames).every(id => validPermissions(snapshot.profiles?.[id], options) &&
      snapshot.profiles[id].length) && sameGrants(snapshot.profiles.lead, options);
}

function grantAvailable(profile, key) {
  if (profile === 'lead') return true;
  return !(profile === 'advanced' ? state.leadOnlyPermissions : state.excludedDailyPermissions).includes(key);
}

function samePolicies(expected, actual) {
  return actual && sameGrants(Object.keys(expected), Object.keys(actual)) &&
    Object.entries(expected).every(([id, row]) => actual[id]?.profile === row.profile &&
      sameGrants(actual[id].permissions, row.permissions));
}

function implied(profile, before, selection) {
  const basics = state.basicPermissions.filter(k => profile !== 'legacy' || before.includes(k));
  return [...selection, ...basics];
}

function clearPermissions() {
  readGrants = poolList.onchange = field.email.oninput = picker.onkeydown = null;
  permissionOptions.querySelector('.permission-pool')?.remove();
  permissionList.replaceChildren();
  picker.replaceChildren();
  presets.replaceChildren();
  document.getElementById('permission-note').textContent = '';
  picker.hidden = tally.hidden = delta.hidden = true;
  const person = tally.querySelector('strong');
  person.textContent = person.title = '';
  tally.querySelector('span').textContent = '';
  delta.open = false;
  delta.querySelector('summary').textContent = '';
  delta.querySelector('div').replaceChildren();
}

const fold = text => text.normalize('NFKC').toLowerCase();
const normalize = text => fold(text).replace(/[\s_-]+/g, '');
const matchesAction = (terms, words) => words.every(word => terms.some(value => value.includes(word)));
function catalogue() {
  const aliases = {
    providerAdd: deckT("上游 Key 加 Key 供应商密钥 API Key"), guard: deckT("账号自动启停 额度保护"),
    fast: deckT("加速 快速模式 优先级 service_tier priority"),
    issue: deckT("发 Key 发放 Key 下游密钥"), revoke: deckT("撤销 Key 收回 Key"),
    keyView: deckT("查看 Key 复制 Key"), oauth: deckT("添加账号 授权登录 Codex"),
    accountStatus: deckT("停用账号"), testSaved: deckT("测试上游账号 已存 Key"),
    test: deckT("测试 Key"), models: deckT("拉取模型"),
    refresh: deckT("刷新额度 余额"), reset: deckT("重置额度"), deleteAccounts: deckT("删除账号 移除账号"),
  };

  const providerNames = 'DeepSeek OpenAI Moonshot Kimi xAI Claude Anthropic Gemini';
  return permissionGroups().flatMap(([group, entries]) =>
    Object.entries(entries).map(([key, [text, description]]) => ({
      group, key, text, description,
      terms: [text, key, aliases[key] || '',
        key === 'oauth' ? 'OAuth Claude Kimi Kimi.ai xAI Antigravity Devin Google AI Ultra GitHub Copilot Meta' :
          key.startsWith('provider') || ['models','test','testSaved'].includes(key) ? providerNames : ''
      ].map(normalize)
    })));
}

// One checkbox per action. Reading its inline help never changes the draft.
function actionPicker(actions, allowed, change) {
  const query = document.createElement('input');
  query.type = 'search';
  query.autocomplete = 'off';
  query.maxLength = 96;
  query.placeholder = deckT("查找操作");
  query.setAttribute('aria-label', query.placeholder);
  const filter = document.createElement('select');
  filter.setAttribute('aria-label', deckT("按授权状态筛选"));
  const counts = [deckT("全部操作"), deckT("已允许"), deckT("未允许")];
  filter.append(...['','yes','no'].map(value => new Option('', value)));
  function updateCounts() {
    const n = actions.filter(action => allowed.get(action.key)).length;
    [actions.length, n, actions.length - n].forEach((count, i) => {
      filter.options[i].text = counts[i] + ' (' + count + ')';
    });
  }
  updateCounts();
  const tools = label('', 'div', 'permission-tools');
  tools.append(query, filter);
  const results = label('', 'div', 'permission-results');
  let visible = [];
  const items = actions.map(({key, group, text, description, terms}) => {
    const item = label('', 'div', 'permission-choice');
    const line = label('', 'label');
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.dataset.grant = key;
    box.setAttribute('aria-label', text);
    const help = label(description, 'p', 'permission-help');
    help.id = 'grant-help-' + key;
    help.hidden = true;
    box.setAttribute('aria-describedby', help.id);
    const info = button('', () => {
      help.hidden = !help.hidden;
      info.setAttribute('aria-expanded', String(!help.hidden));
      if (!help.hidden) item.scrollIntoView({block:'nearest'});
    });
    info.append(label('?'));
    info.setAttribute('aria-label', deckT("说明 · {0}", text));
    info.setAttribute('aria-controls', help.id);
    info.setAttribute('aria-expanded', 'false');
    box.checked = allowed.get(key);
    box.onchange = () => {
      if (!saving && box.checked !== allowed.get(key)) change(key);
      box.checked = allowed.get(key);
      updateCounts();
      if (!filter.value || box.checked === (filter.value === 'yes')) return;
      // A changed row leaves its filter. Keep the next match in reach.
      const index = visible.findIndex(row => row.key === key);
      const offset = results.scrollTop;
      search();
      results.scrollTop = offset;
      (visible[Math.min(index, visible.length - 1)]?.box || filter).focus();
    };
    line.append(box, label(text));
    item.append(line, info, help);
    return {item, key, group, box, info, terms:[...terms, normalize(group)]};
  });
  function search() {
    const words = query.value.trim().split(/\s+/).map(normalize);
    visible = items.filter(({key, terms}) =>
      (!filter.value || allowed.get(key) === (filter.value === 'yes')) &&
      matchesAction(terms, words));
    const rows = [];
    let lastGroup;
    for (const {item, group} of visible) {
      if (visible.length > 4 && group !== lastGroup) rows.push(label(group, 'strong', 'permission-group'));
      lastGroup = group;
      rows.push(item);
    }
    results.replaceChildren(...rows);
    if (!visible.length) results.append(label(deckT("没有匹配的操作，请调整筛选条件。"), 'p', 'permission-help'));
    results.scrollTop = 0;
  }
  query.oninput = filter.onchange = search;
  picker.onkeydown = event => {
    if (event.isComposing) return;
    const {key, target} = event;
    const row = target.closest('.permission-choice');
    if (key === 'Escape' && row && !row.querySelector('p').hidden) {
      event.preventDefault();
      row.querySelector('button').click();
    } else if (key === 'Escape' && (query.value || filter.value)) {
      event.preventDefault();
      if (query.value) query.value = '';
      else filter.value = '';
      search();
      query.focus();
    } else if (target === query && (key === 'Enter' || key === 'ArrowDown')) {
      // Search only moves focus. It never changes permissions.
      event.preventDefault();
      visible[0]?.box.focus();
    } else if (row && (key === 'ArrowDown' || key === 'ArrowUp')) {
      event.preventDefault();
      const i = visible.findIndex(entry => entry.item === row);
      const next = visible[i + (key === 'ArrowDown' ? 1 : -1)];
      (next ? (target.tagName === 'BUTTON' ? next.info : next.box) : query).focus();
    }
  };
  picker.replaceChildren(tools, results);
  search();
}

function permissionWarnings(available, chosen, batch = false) {
  const risks = [];
  if (chosen.includes('keyView')) risks.push(deckT("查看已发 Key 明文"));
  if (chosen.some(key => ['test','testSaved','diagnosticRun'].includes(key))) risks.push(deckT("发起可能收费的测试"));
  if (chosen.includes('guardDisable')) risks.push(deckT("关闭 Credit 保护"));
  if (chosen.includes('unlimitedBudget')) risks.push(deckT("解除预算限制"));
  if (chosen.includes('unlimitedConcurrency')) risks.push(deckT("解除并发限制"));
  if (chosen.includes('budgetCycle')) risks.push(deckT("更改预算周期"));
  if (chosen.includes('reset')) risks.push(deckT("使用额度重置次数"));
  if (chosen.includes('deleteAccounts')) risks.push(deckT("删除账号"));
  const notes = [];
  if (risks.length) {
    const actions = risks.join(deckT("、"));
    notes.push(batch ? deckT("本批次新增权限涉及{0}，请逐人核对。", actions) : deckT("保存后，此人可{0}。", actions));
  }
  if (chosen.includes('providerReveal')) notes.unshift(available.find(a => a.key === 'providerReveal').description);
  if (chosen.includes('template')) notes.push(deckT("发放模板影响以后发出的 Key。"));
  return notes;
}

function editPermissions(account) {
  clearPermissions();
  permissionOptions.hidden = Boolean(account?.owner);
  if (permissionOptions.hidden) return;
  const options = state.permissionOptions;
  const actions = catalogue();
  const basicInfo = permissionOptions.querySelector('.permission-head + .permission-help');
  basicInfo.textContent = '';
  const editing = Boolean(account && eligibleAdmin(account));
  const saved = editing ? account.poolPolicies : {};
  if (!supportsProfiles(state) || !saved || (editing &&
    !sameGrants(Object.keys(saved), [...account.pools, ...retainedPools(account)])) ||
    Object.values(saved).some(row => !validPermissions(row?.permissions, actions.map(a => a.key)) ||
      (!Object.hasOwn(profileNames, row.profile) && row.profile !== 'legacy'))) {
    permissionList.hidden = false;
    permissionList.textContent = deckT("权限选项已更新，请刷新页面后重试。");
    return;
  }
  const available = actions.filter(({key}) => options.includes(key));
  const pools = [...poolList.querySelectorAll('input')];
  const selectedPools = () => pools.filter(box => box.checked);
  const scope = document.createElement('select');
  scope.id = 'permission-pool';
  const scopeLabel = label(deckT("正在设置的号池"), 'label', 'permission-pool');
  scopeLabel.append(scope);
  permissionOptions.prepend(scopeLabel);
  const drafts = new Map();
  const defaults = id => ({
    profile:saved[id]?.profile || 'daily',
    permissions:saved[id]?.permissions.filter(key => options.includes(key)) || state.profiles.daily
  });
  const draftFor = id => drafts.get(id) || defaults(id);
  const allowed = new Map();
  let plan, before, original, originalPlan;
  const grants = () => options.filter(key => allowed.get(key));
  readGrants = () => ({poolPolicies:Object.fromEntries(
    selectedPools().map(({value}) => [value, draftFor(value)])
  )});
  const suspended = retainedPools(account).length;
  const person = tally.querySelector('strong');
  tally.hidden = false;
  function showPerson() {
    person.textContent = person.title = field.email.value.trim();
  }
  field.email.oninput = showPerson;
  showPerson();

  const marker = label('', 'span');
  const restore = button(deckT("还原权限"), () => {
    choose(originalPlan, original);
    (presets.querySelector('[aria-pressed=true]') || picker.querySelector('input')).focus();
  });
  restore.id = 'permission-restore';
  permissionList.append(marker, restore);
  permissionList.hidden = false;
  picker.hidden = false;

  function choose(next, values) {
    if (saving) return;
    plan = next;
    for (const key of options) allowed.set(key, values.includes(key));
    for (const btn of presets.children) btn.setAttribute('aria-pressed', String(btn.dataset.plan === plan));
    if (plan === 'legacy') {
      const names = actions.filter(a => state.basicPermissions.includes(a.key) && before.includes(a.key));
      basicInfo.textContent = deckT("原有基础功能 · {0}。选择角色会启用全部基础功能。", names.map(a => a.text).join(deckT("、")) || deckT("无基础功能"));
    } else {
      basicInfo.textContent = deckT("基础功能含用量与统计金额、成员编辑、模型列表、短测、新增供应商 Key、添加上游账号和刷新额度。各池独立授权。");
    }
    actionPicker(available.filter(({key}) => grantAvailable(plan, key)), allowed, key => {
      allowed.set(key, !allowed.get(key));
      refresh();
    });
    refresh();
  }

  function refresh() {
    const selected = grants();
    const active = selectedPools().length;
    if (active) {
      drafts.set(scope.value, {profile:plan, permissions:selected});
      const custom = plan !== 'legacy' && !sameGrants(selected, state.profiles[plan]);
      marker.textContent = plan === 'legacy' ? describeGrants(implied(plan,before,selected),plan)
        : custom ? deckT("已自定义") : '';
      restore.hidden = plan === originalPlan && sameGrants(original, selected);
    }
    tally.querySelector('span').textContent = active
      ? deckT("已选 {0} 个池 · 当前池 {1} 项可调权限", active, selected.length)
      : deckT("请选择要授权的号池。");
    const lines = [];
    const added = new Set();
    let plus = 0, minus = 0;
    for (const box of pools) {
      const id = box.value;
      const name = box.parentElement.textContent;
      const previous = saved[id];
      if (!box.checked) {
        if (previous) lines.push(deckT("移除号池 · {0}", name));
        continue;
      }
      const row = draftFor(id);
      const prior = previous?.permissions || [];
      const after = implied(row.profile, prior, row.permissions);
      const gain = actions.filter(({key}) => after.includes(key) && !prior.includes(key));
      const loss = actions.filter(({key}) => prior.includes(key) && !after.includes(key));
      gain.forEach(item => added.add(item.key));
      if (!previous) {
        if (account?.enabled || active > 1) lines.push(deckT("新增号池 · {0}", name) + ' · ' +
          describeGrants(after,row.profile));
        continue;
      }
      plus += gain.length;
      minus += loss.length;
      if (gain.length) lines.push(name + ' · ' + deckT("新增操作 · {0}", gain.map(a=>a.text).join(deckT("、"))));
      if (loss.length) lines.push(name + ' · ' + deckT("收回操作 · {0}", loss.map(a=>a.text).join(deckT("、"))));
      if (previous.profile !== row.profile) lines.push(name + ' · ' +
        deckT("角色 · {0} → {1}", describeGrants(prior, previous.profile), describeGrants(after, row.profile)));
    }
    if (delta.hidden) delta.open = true;
    delta.hidden = !lines.length;
    delta.querySelector('summary').textContent = [deckT("核对权限变更"),
      plus && deckT("新增 {0} 项", plus), minus && deckT("收回 {0} 项", minus)].filter(Boolean).join(' · ');
    delta.querySelector('div').replaceChildren(...lines.map(text => label(text, 'p')));
    const notes = permissionWarnings(actions, [...added]);
    if (account?.needsReview) notes.unshift(deckT("此人的旧授权存在冲突。保存将替换旧记录，请重新核对号池。"));
    if (!active && suspended) notes.push(deckT("停用池的权限保持不变。如需完全撤权，请在管理员名单选择「撤销权限」。"));
    const note = document.getElementById('permission-note');
    note.textContent = notes.join(' ');
    note.hidden = !notes.length;
  }
  presets.replaceChildren(...Object.entries(profileNames).map(([id, title]) => {
    const btn = button(title, () => {
      if (id !== plan || !sameGrants(grants(), state.profiles[id])) choose(id, state.profiles[id]);
    });
    btn.dataset.plan = id;
    return btn;
  }));
  function changePool(focus) {
    const checked = selectedPools();
    const preferred = checked.find(box => box.value === focus) || checked[0];
    scope.replaceChildren(...checked.map(box => new Option(box.parentElement.textContent, box.value)));
    // A single checked pool already identifies the target. Keep its value
    // in the draft without showing a second, non-interactive pool picker.
    scopeLabel.hidden = scope.disabled = checked.length < 2;
    picker.hidden = permissionList.hidden = presets.hidden = basicInfo.hidden = !preferred;
    if (!preferred) {
      picker.replaceChildren();
      refresh();
      return;
    }
    scope.value = preferred.value;
    const initial = defaults(scope.value);
    before = saved[scope.value]?.permissions || [];
    originalPlan = initial.profile;
    original = initial.permissions;
    const row = draftFor(scope.value);
    choose(row.profile, row.permissions);
  }
  poolList.onchange = event => changePool(event.target.checked ? event.target.value : scope.value);
  scope.onchange = () => changePool(scope.value);
  changePool();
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
    // A proxy timeout or incomplete acknowledgement can follow a commit.
    // Treat it like a lost reply, never like an explicit rejection.
    if (response.ok || response.status === 408) throw new Error(deckT("未能读取完整响应，请核对结果。"));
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


// This picker only narrows the roster. Its value never enters a grant draft.
function grantedFilter(actions, current, selectingPeople = false) {
  const select = document.createElement('select');
  select.className = 'granted-filter';
  select.setAttribute('aria-label', deckT("按已有权限筛选"));
  select.append(new Option(selectingPeople ? deckT("按已有权限筛选") : deckT("不限已有权限"), ''));
  let group;
  for (const action of actions) {
    if (group?.label !== action.group) {
      group = document.createElement('optgroup');
      group.label = action.group;
      select.append(group);
    }
    const text = selectingPeople ? deckT("筛选 · {0}", action.text) : deckT("已授权 · {0}", action.text);
    group.append(new Option(text, action.key, false, current === action.key));
  }
  select.hidden = select.options.length < 2;
  return select;
}

// Never infer an exact grant from a name, pool or permission group.
function filterAdmins(rows, query, required) {
  const parts = query ? query.split(/\s+/).map(word => [word, normalize(word)]) : [];
  let total = 0;
  for (const item of rows) {
    const {row, match} = item;
    // After matching the person and pool, any remaining words must describe
    // one granted action. Never join fragments of two unrelated permissions.
    const hits = [];
    for (const {fields, grants, pool} of item.scopes || [item]) {
      const words = parts.filter(([word]) => !fields.some(field => field.includes(word))).map(([,term]) => term);
      const found = words.length && words.every(Boolean) ? grants.filter(action => matchesAction(action.terms, words)) : [];
      const exact = required && grants.find(action => action.key === required);
      if ((required && !exact) || (words.length && !found.length)) continue;
      if (exact && !found.includes(exact)) found.unshift(exact);
      hits.push(found.length
        ? (pool ? pool + ' · ' : '') + deckT("已授权 · {0}", found.map(action => action.text).join(deckT("、")))
        : deckT("匹配人员或号池信息"));
    }
    row.hidden = !hits.length;
    match.hidden = row.hidden || (!query && !required);
    match.textContent = match.hidden ? '' : [...new Set(hits)].join(' · ');
    if (!row.hidden) total++;
  }
  return total;
}

function eligibleAdmin(account) {
  return account.enabled && !account.owner && !account.needsReview && !account.global &&
    (account.pools.length || retainedPools(account).length);
}

function adminFields(account, name, scope) {
  return [name, account.alias, account.email, scope].filter(Boolean).map(fold);
}

// A batch never assigns pools, reactivates an account or copies another person's rights.
const batchButton = button(deckT("批量授权"), openBatch);
batchButton.id = 'batch-admins';
batchButton.hidden = true;
add.before(batchButton);
const batchArea = label('', 'section', 'batch-editor');
batchArea.hidden = true;
formMessage.before(batchArea);
const saveLabel = save.textContent;
let batchStep;

// A short dialog may leave a confirmation exactly beneath the preview button.
// The second click of a mouse double-click or touch double-tap is not consent.
function requireSeparateClick(button) {
  button.addEventListener('click', event => {
    if (event.detail > 1) event.preventDefault();
  });
  button.addEventListener('keydown', event => {
    if (event.repeat && (event.key === 'Enter' || event.key === ' ')) event.preventDefault();
  });
}

function closeBatch() {
  if (!batchStep) return;
  batchStep = null;
  batchArea.replaceChildren();
  batchArea.hidden = true;
  form.classList.remove('batch-mode');
  save.textContent = saveLabel;
  save.disabled = false;
}

function openBatch() {
  if (saving || !state?.batchPermissions || batchButton.hidden || editor.open) return;
  const snapshot = state;
  const version = snapshot.version;
  const options = snapshot.permissionOptions;
  const available = catalogue();
  const validSelection = keys => validPermissions(keys, available.map(a=>a.key));
  if (!supportsProfiles(snapshot)) {
    message(pageMessage, deckT("权限选项已更新，请刷新页面后重试。"), true);
    return;
  }
  clearPermissions();
  form.reset();
  form.classList.add('batch-mode');
  document.getElementById('editor-title').textContent = deckT("批量授权");
  const people = label('', 'div', 'batch-people');
  const query = document.createElement('input');
  query.type = 'search';
  query.placeholder = directorySearch.placeholder;
  query.setAttribute('aria-label', directorySearch.getAttribute('aria-label') || query.placeholder);
  query.maxLength = 254;
  query.value = directorySearch.value;
  query.autocomplete = 'off';
  query.onkeydown = event => {
    if (event.isComposing) return;
    if (event.key === 'Enter') event.preventDefault();
    if (event.key === 'Escape' && query.value) {
      event.preventDefault();
      query.value = '';
      filterPeople();
    }
  };
  const poolNames = new Map(snapshot.pools.map(pool => [pool.id, poolLabel(pool)]));
  const byKey = new Map(available.map(action => [action.key, action]));
  const recipients = snapshot.accounts.filter(eligibleAdmin).flatMap(original =>
    original.pools.filter(id => validSelection(original.poolPolicies?.[id]?.permissions))
      .map(id => ({original, id}))
  ).map(({original, id}) => {
    const account = {...original, ...original.poolPolicies[id]};
    const names = poolNames.get(id) || id;
    const title = [account.fullname, account.email].filter(Boolean).join(' · ');
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.value = account.email;
    box.dataset.pool = id;
    box.onchange = () => {
      if (!selectedOnly) return update();
      // In the selected list an unchecked row disappears. Keep the keyboard
      // on another selected person, or on the filter when the list empties.
      const checked = recipients.filter(item => item.box.checked);
      if (!checked.length) return showSelected.click();
      row.hidden = true;
      update();
      const next = checked.find(item => row.compareDocumentPosition(item.row) & Node.DOCUMENT_POSITION_FOLLOWING);
      (next || checked[checked.length - 1]).box.focus();
    };
    const row = label('', 'label');
    const info = label(title);
    const scope = names + ' · ' + describeGrants(account.permissions, account.profile);
    const match = label('', 'small', 'grant-match');
    info.append(label(scope, 'small'), match);
    row.append(box, info);
    people.append(row);
    const fields = adminFields(account, account.fullname, scope);
    const grants = account.permissions.map(key => byKey.get(key));
    return {account, id, title, names, box, row, fields, grants, match};
  });
  if (!recipients.length) {
    form.classList.remove('batch-mode');
    message(pageMessage, deckT("没有可批量修改的管理员，请先核对名单。"), true);
    return;
  }
  const actions = label('', 'div', 'batch-choices');
  const groupFilter = document.createElement('select');
  groupFilter.className = 'batch-filter';
  groupFilter.setAttribute('aria-label', deckT("筛选操作"));
  groupFilter.append(new Option(deckT("全部操作"), ''), new Option(deckT("已调整"), 'picked'));
  const headings = new Map();
  const picks = available.filter(item => options.includes(item.key)).map(({key, group, text, description}) => {
    if (!headings.has(group)) {
      groupFilter.append(new Option(group, group));
      const heading = label(group, 'strong', 'permission-group');
      headings.set(group, heading);
      actions.append(heading);
    }
    const row = label('', 'div', 'batch-choice');
    const choices = label('', 'div', 'batch-options');
    choices.dataset.permission = key;
    choices.setAttribute('role', 'group');
    choices.setAttribute('aria-label', text);
    const access = label('', 'small', 'batch-access');
    access.id = 'batch-access-' + key;
    choices.setAttribute('aria-describedby', access.id);
    const item = {key, text, row, group, access, value:''};
    for (const [value, name] of [['', deckT("不变")], ['add', deckT("允许")], ['remove', deckT("收回")]]) {
      const option = label('', 'label');
      const radio = document.createElement('input');
      radio.type = 'radio';
      radio.name = 'batch-' + key;
      radio.value = value;
      radio.checked = !value;
      radio.onchange = () => {
        if (saving || !radio.checked) return;
        item.value = value;
        if (groupFilter.value === 'picked' && !value) {
          filterChoices();
          groupFilter.focus();
        }
        update();
      };
      option.append(radio, label(name));
      choices.append(option);
    }
    const name = label(text);
    name.title = description;
    name.append(access);
    row.append(name, choices);
    actions.append(row);
    return item;
  });
  const noChanges = label(deckT("还没有调整操作。选择一个工作分组开始。"), 'p', 'permission-help');
  actions.append(noChanges);
  function filterChoices() {
    const scope = groupFilter.value;
    for (const heading of headings.values()) heading.hidden = Boolean(scope);
    for (const item of picks) {
      item.row.hidden = scope === 'picked' ? !item.value : Boolean(scope && item.group !== scope);
    }
    noChanges.hidden = scope !== 'picked' || picks.some(item => item.value);
    actions.scrollTop = 0;
  }
  groupFilter.onchange = filterChoices;
  let mode = 'custom', role = '';
  const how = label('', 'p', 'permission-help');
  const methods = label('', 'div', 'batch-methods');
  const roles = label('', 'div', 'batch-roles');
  const detail = label('', 'p', 'permission-help');
  for (const [id, text] of [['custom', deckT("按项调整")], ['replace', deckT("替换整套权限")]]) {
    const btn = button(text, () => {
      if (saving) return;
      mode = id;
      update();
    });
    btn.dataset.batch = id;
    methods.append(btn);
  }
  for (const [id, name] of Object.entries(profileNames)) {
    const btn = button(name, () => {
      if (saving || mode !== 'replace') return;
      role = id;
      update();
    });
    btn.dataset.batch = id;
    roles.append(btn);
  }
  function changes() {
    if (mode === 'replace' && !role) return [];
    return picks.map(({key, value}) => ({
      key, mode: mode === 'custom' ? value : (snapshot.profiles[role].includes(key) ? 'add' : 'remove')
    })).filter(item => item.mode);
  }
  const active = new Set(snapshot.pools.filter(pool => pool.enabled !== false).map(pool => pool.id));
  const visibleActive = () => recipients.filter(item => !item.row.hidden && active.has(item.id));
  const chooseAll = button('', () => {
    const visible = visibleActive();
    const select = visible.some(item => !item.box.checked);
    for (const {box} of visible) box.checked = select;
    update();
  });
  const search = label('', 'div', 'batch-search');
  const granted = grantedFilter(available, directoryGrant?.value, true);
  search.append(query, granted, chooseAll);
  const empty = label(deckT("没有匹配的管理员。"), 'p', 'permission-help');
  empty.setAttribute('role', 'status');
  const heading = label('', 'div', 'batch-heading');
  const headingText = label('', 'strong');
  let selectedOnly = false;
  const showSelected = button('', () => {
    selectedOnly = !selectedOnly;
    filterPeople();
    if (!selectedOnly) query.focus();
  });
  showSelected.dataset.batchSelected = '';
  heading.append(headingText, showSelected);
  const rosterView = label('', 'div', 'batch-fields');
  rosterView.append(heading, search, empty, people);
  const permissionsView = label('', 'div', 'batch-fields');
  const review = label('', 'div', 'batch-review');
  const step = (index, title) => label(index + ' / 3　' + title, 'strong');
  const selectAgain = button(deckT("重选人员"), choosePeople);
  const second = label('', 'div', 'batch-heading');
  second.append(step(2, deckT("设置权限")), selectAgain);
  permissionsView.append(second, methods, how, roles, detail, groupFilter, actions);
  const back = button(deckT("返回修改"), choosePermissions);

  function choosePeople() {
    if (saving) return;
    batchStep = choosePermissions;
    rosterView.hidden = false;
    permissionsView.hidden = review.hidden = true;
    update();
    editor.scrollTop = 0;
    (selectedOnly ? showSelected : search.hidden ? recipients[0].box : query).focus();
  }
  function choosePermissions() {
    if (saving) return;
    const selected = recipients.filter(item => item.box.checked);
    if (!selected.length) return;
    for (const item of picks) {
      const {key, access} = item;
      const n = selected.filter(item => item.account.permissions.includes(key)).length;
      const denied = selected.some(({account}) => !grantAvailable(account.profile, key));
      const allow = item.row.querySelector('input[value=add]');
      allow.disabled = denied;
      if (denied && item.value === 'add') {
        item.value = '';
        item.row.querySelector('input[value=""]').checked = true;
      }
      access.textContent = denied ? deckT("所选角色中有不可授予此项的角色。") :
        deckT("已授权 {0}/{1} 项", n, selected.length);
    }
    filterChoices();
    batchStep = preview;
    permissionsView.hidden = false;
    rosterView.hidden = review.hidden = true;
    review.replaceChildren();
    update();
    editor.scrollTop = 0;
    methods.querySelector('[aria-pressed=true]').focus();
  }
  function filterPeople() {
    search.hidden = selectedOnly || (recipients.length === 1 && !query.value && !granted.value);
    if (selectedOnly) {
      for (const {row, box, match} of recipients) {
        if (row.hidden && box.checked) {
          match.hidden = false;
          match.textContent = deckT("不在当前筛选结果中");
        }
        row.hidden = !box.checked;
      }
      empty.hidden = true;
    } else {
      empty.hidden = !!filterAdmins(recipients, fold(query.value).trim(), granted.value);
    }
    people.hidden = !empty.hidden;
    people.scrollTop = 0;
    update();
  }
  function update() {
    const selected = recipients.filter(item => item.box.checked);
    const hidden = selected.filter(item => item.row.hidden).length;
    const n = selected.length;
    const summary = tally.querySelector('span');
    const peopleCount = new Set(selected.map(item => item.account.email)).size;
    const selection = deckT("已选 {0} 人 · {1} 份授权", peopleCount, n);
    tally.querySelector('strong').textContent = selection;
    message(formMessage);
    if (!rosterView.hidden) {
      headingText.textContent = selectedOnly ? selection : '1 / 3　' + deckT("选择管理员和号池");
      showSelected.hidden = !n || recipients.length < 2;
      showSelected.textContent = selectedOnly ? deckT("返回筛选") : deckT("查看已选（{0}）", n);
      const visible = visibleActive();
      chooseAll.disabled = !visible.length;
      const all = visible.length && visible.every(item => item.box.checked);
      chooseAll.textContent = all ? deckT("取消全选（{0}）", visible.length) : deckT("全选在用（{0}）", visible.length);
      chooseAll.title = all ? deckT("取消选择可见的在用管理员") : deckT("选择可见的在用管理员");
      summary.textContent = hidden ? deckT("含筛选外 {0} 份", hidden) : '';
      save.disabled = !n;
      save.textContent = deckT("下一步");
      return;
    }
    const custom = mode === 'custom';
    const count = changes().length;
    actions.hidden = groupFilter.hidden = !custom;
    roles.hidden = custom;
    detail.hidden = custom || !role;
    if (custom) groupFilter.options[1].text = deckT("已调整") + ' (' + count + ')';
    for (const b of methods.children) b.setAttribute('aria-pressed', String(b.dataset.batch === mode));
    for (const b of roles.children) b.setAttribute('aria-pressed', String(b.dataset.batch === role));
    how.textContent = deckT("每行仅影响所选管理员在该池的授权。") + ' ' + (custom
      ? deckT("只改指定项。「不变」保留每个人原来的设置。")
      : deckT("选择角色后，将覆盖已选人员的单项调整。"));
    if (!detail.hidden) {
      const names = available.filter(a => snapshot.profiles[role].includes(a.key)).map(a => a.text);
      detail.textContent = deckT("包含基础功能和以下权限") + ' · ' + names.join(deckT("、"));
    }
    summary.textContent = custom ? deckT("调整 {0} 项操作", count) : profileNames[role] || deckT("请选择角色");
    save.disabled = !n || !count;
    save.textContent = deckT("核对变更");
  }
  function preview() {
    const selected = recipients.filter(item => item.box.checked);
    const chosen = changes();
    if (!selected.length || !chosen.length) return;
    const poolTargets = Object.create(null);
    for (const {account,id} of selected) (poolTargets[account.email] ??= []).push(id);
    const body = {action: 'Batch', emails:Object.keys(poolTargets), poolTargets, add: [], remove: []};
    body.profile = mode === 'custom' ? 'adjust' : role;
    if (mode === 'custom') for (const item of chosen) body[item.mode].push(item.key);
    const updated = account => {
      const profile = mode === 'custom' ? account.profile : role;
      const selected = mode === 'custom'
        ? options.filter(k => body.add.includes(k) || (!body.remove.includes(k) && account.permissions.includes(k)))
        : snapshot.profiles[role];
      return {profile, permissions:implied(profile, account.permissions, selected)};
    };
    if (new TextEncoder().encode(JSON.stringify({...body, version})).length > 16384) {
      message(formMessage, deckT("本次选择过多，请分批保存。"), true);
      return;
    }
    let count = 0;
    const added = new Set();
    const warnings = label('', 'div', 'batch-warnings');
    const reviewHeading = label('', 'div', 'batch-heading');
    reviewHeading.append(step(3, deckT("核对变更")), back);
    review.replaceChildren(reviewHeading,
      label(deckT("只修改下列授权，其他池和停用池保持不变。"), 'p', 'permission-help'), warnings);
    const expectedPolicies = new Map();
    for (const {title, names, account, id} of selected) {
      const row = label('', 'article');
      row.append(label(title, 'strong'), label(names, 'small'));
      const after = updated(account);
      if (!expectedPolicies.has(account.email)) expectedPolicies.set(account.email, {...account.poolPolicies});
      expectedPolicies.get(account.email)[id] = after;
      const delta = available
        .filter(({key}) => account.permissions.includes(key) !== after.permissions.includes(key))
        .map(({key, text}) => ({key,text,mode:after.permissions.includes(key) ? 'add' : 'remove'}));
      for (const {key, mode} of delta) if (mode === 'add') added.add(key);
      if (delta.length || account.profile !== after.profile) {
        count++;
        row.append(label(describeGrants(account.permissions, account.profile) + ' → ' +
          describeGrants(after.permissions, after.profile), 'p', 'batch-plan'));
      } else row.append(label(deckT("权限相同，跳过。"), 'p'));
      for (const mode of ['remove', 'add']) {
        const items = delta.filter(item => item.mode === mode);
        if (!items.length) continue;
        const text = items.map(item => item.text).join(deckT("、"));
        if (mode === 'add' && items.length > 4) {
          const details = label('', 'details');
          details.append(label(deckT("新增 {0} 项", items.length), 'summary'), label(text, 'p'));
          row.append(details);
        } else row.append(label(mode === 'add' ? deckT("新增操作 · {0}", text) : deckT("收回操作 · {0}", text), 'p'));
      }
      review.append(row);
    }
    for (const warning of permissionWarnings(available, [...added], true)) {
      warnings.append(label(warning, 'p'));
    }
    warnings.hidden = !warnings.childElementCount;
    permissionsView.hidden = true;
    review.hidden = false;
    save.textContent = deckT("确认保存（{0} 份）", count);
    save.disabled = !count;
    tally.querySelector('span').textContent = deckT("变更 {0} 份 · 跳过 {1} 份", count, selected.length - count);
    batchStep = () => {
      if (!count || state !== snapshot || managementAccessBlocked) return;
      apply(body, formMessage, deckT("已更新 {0} 份号池授权。", count), version, latest =>
        selected.every(({account}) => {
          const now = latest.accounts.find(item => item.email === account.email);
          return now?.enabled && !now.owner && !now.global && !now.needsReview &&
            sameAdministrator(account, now) && samePolicies(expectedPolicies.get(account.email), now.poolPolicies) &&
            sameGrants(now.pools, account.pools) && sameGrants(retainedPools(now), retainedPools(account));
        }));
    };
    editor.scrollTop = 0;
    review.focus({preventScroll: true});
  }
  batchStep = choosePermissions;
  permissionsView.hidden = true;
  filterChoices();
  query.oninput = granted.onchange = filterPeople;
  review.hidden = true;
  review.tabIndex = -1;
  batchArea.replaceChildren(rosterView, permissionsView, review);
  batchArea.hidden = false;
  tally.hidden = false;
  filterPeople();
  editor.showModal();
  window.addEventListener('resize', keepFocusVisible);
  choosePeople();
}

function poolLabel(pool) {
  const paused = pool.enabled === false ? deckT("（已停用）") : '';
  const duplicate = state.pools.some(other => other.id !== pool.id && other.name === pool.name);
  return pool.name + (duplicate ? ' · ' + (pool.slug || pool.id) : '') + paused;
}

function drawRoster(required) {
  const editable = deckFeature('administrators') && !deckOptions.demo;
  const intro = document.getElementById('admin-intro');
  if (!editable && !deckOptions.demo) {
    intro.textContent = deckT("管理员名单只读。请在托管配置中开启管理员分配。");
  }
  const prior = document.getElementById('admin-migration');
  if (!deckOptions.demo && state.scopedPermissions && state.accounts.some(row => eligibleAdmin(row) && row.pools.length)) {
    if (!prior) {
      const note = label(deckT("从旧版升级到 0.15 时，原在任池管理员统一转为日常管理员。请逐池复核权限，升级后保存的授权不受影响。"), 'p');
      note.id = 'admin-migration';
      intro.closest('header').after(note);
    }
  } else {
    prior?.remove();
  }
  const poolNames = new Map(state.pools.map(pool => [pool.id, poolLabel(pool)]));
  const actionsByKey = new Map(catalogue().map(action => [action.key, action]));
  directoryGrant?.remove();
  directoryGrant = grantedFilter(actionsByKey.values(), required);
  directorySearch.after(directoryGrant);
  batchButton.hidden = !editable || state.batchPermissions !== true || !supportsProfiles(state) ||
    !state.accounts.some(row => eligibleAdmin(row) && row.pools.length);
  const rows = state.accounts.map(account => {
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
      account.enabled ? (access || deckT("未分配管理池")) : deckT("已撤销"), 'div', 'admin-access');
    if (eligibleAdmin(account) && account.poolPolicies) {
      scope.replaceChildren();
      for (const id of [...account.pools, ...retainedPools(account)]) {
        const policy = account.poolPolicies[id];
        const name = poolNames.get(id) || id.toUpperCase() + deckT("（已停用）");
        scope.append(label(name, 'span'), label(policy ? describeGrants(policy.permissions, policy.profile) :
          deckT("权限选项已更新，请刷新页面后重试。"), 'small'));
      }
    } else if (access && account.enabled && !account.owner && Array.isArray(account.permissions)) {
      scope.append(label(describeGrants(account.permissions, account.profile), 'small'));
    }
    const actions = label('', 'div', 'admin-actions');
    if (editable && (account.owner ? state.canEditOwner : supportsProfiles(state))) {
      actions.append(button(account.owner ? deckT("编辑资料") : account.enabled ? deckT("编辑池管理员") : deckT("重新授权"),
        () => openEditor(account)));
    }
    if (editable && account.enabled && !account.owner) actions.append(button(deckT("撤销权限"), () => revoke(account)));
    if (editable && canDeleteRevoked(account)) {
      const remove = button(deckT("删除"), () => deleteRevoked(account));
      remove.classList.add('admin-delete');
      remove.setAttribute('aria-label', deckT("删除管理员 {0}", account.email));
      actions.append(remove);
    }
    const scopes = eligibleAdmin(account) ? [...account.pools, ...retainedPools(account)].map(id => {
      const policy = account.poolPolicies?.[id];
      const pool = poolNames.get(id) || id.toUpperCase() + deckT("（已停用）");
      return {
        pool,
        fields:adminFields(account,name,pool + ' ' + (policy ? describeGrants(policy.permissions,policy.profile) : '')),
        grants:account.pools.includes(id) ? (policy?.permissions || []).map(k=>actionsByKey.get(k)).filter(Boolean) : []
      };
    }) : [{fields:adminFields(account, name, scope.textContent), grants:[]}];
    const match = label('', 'small');
    match.hidden = true;
    scope.append(match);
    row.append(person, scope, actions);
    return {row, scopes, match};
  });
  list.replaceChildren(...rows.map(({row}) => row));
  directorySearch.parentElement.hidden = !state.accounts.some(account => !account.owner);
  if (directorySearch.parentElement.hidden) directorySearch.value = '';
  directorySearch.oninput = directoryGrant.onchange = () => {
    const query = fold(directorySearch.value).trim();
    const total = filterAdmins(rows, query, directoryGrant.value);
    list.hidden = !total;
    matchCount.textContent = !query && !directoryGrant.value ? '' : total ? deckT("匹配 {0} 人", total) : deckT("没有匹配的管理员。");
  };
  directorySearch.oninput();
}

function resetRoster() {
  batchButton.hidden = true;
  document.getElementById('admin-migration')?.remove();
  state = current = editorVersion = null;
  list.replaceChildren();
  directoryGrant?.remove();
  directoryGrant = null;
  directorySearch.oninput = null;
  directorySearch.parentElement.hidden = add.disabled = true;
  matchCount.textContent = directorySearch.value = '';
}

async function load(filter = '', required = '') {
  const epoch = rosterEpoch;
  try {
    const latest = await request();
    if (epoch !== rosterEpoch || managementAccessBlocked || workspaceView !== 'admins') return false;
    state = latest;
    directorySearch.value = filter;
    drawRoster(required);
    add.hidden = !deckFeature('administrators') || !!deckOptions.demo || !supportsProfiles(state);
    add.disabled = add.hidden;
    message(pageMessage, !supportsProfiles(state) && !deckOptions.demo
      ? deckT("权限选项已更新，请刷新页面后重试。") : state.accounts.length ? '' : deckT("暂无管理员记录。"));
    return true;
  } catch (error) {
    if (epoch !== rosterEpoch || managementAccessBlocked) return false;
    resetRoster();
    message(pageMessage, error.message, true);
    return false;
  }
}

function openEditor(account = null) {
  if (saving || !state) return;
  closeBatch();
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
  poolList.replaceChildren(...state.pools.filter(pool => pool.enabled !== false).map(pool => {
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.name = 'pool';
    checkbox.value = pool.id;
    checkbox.defaultChecked = Boolean(account?.enabled && account.pools.includes(pool.id));
    const option = label('', 'label');
    option.append(checkbox, document.createTextNode(poolLabel(pool)));
    return option;
  }));
  const retained = retainedPools(account);
  if (retained.length) {
    const paused = retained.map(slug => slug.toUpperCase()).join(deckT("、"));
    poolList.append(label(deckT("{0} 已停用。保留原有授权。", paused), 'small'));
  }
  editPermissions(account);
  message(formMessage);
  editor.showModal();
  window.addEventListener('resize', keepFocusVisible);
  editor.scrollTop = 0;
  (account ? field.fullname : field.email).focus();
}

async function apply(data, status, notice, version = state.version, verify = null) {
  if (saving) return;
  saving = true;
  const epoch = rosterEpoch;
  save.disabled = true;
  closeEditor.disabled = true;
  const fields = [...form.querySelectorAll('input:enabled,select:enabled,#permission-options button:enabled,.batch-editor button:enabled')];
  fields.forEach(input => { input.disabled = true; });
  try {
    let success = false, uncertain = false;
    try {
      const result = await request({ ...data, version });
      if (result.signInReview) notice += ' ' + deckT("已撤回进行中的登录权限。请核对本池账号，CPA 可能已完成授权。");
      success = true;
    } catch (error) {
      if (epoch !== rosterEpoch || managementAccessBlocked) return;
      if (error.status === 409) notice = deckT("未保存。请核对最新的管理员名单和号池状态后重试。");
      else if (!error.status || error.status >= 500) {
        uncertain = true;
        notice = deckT("无法确认是否保存。请先核对名单和权限，避免重复提交。");
      } else {
        message(status, error.message, true);
        return;
      }
    }
    if (epoch !== rosterEpoch || managementAccessBlocked) return;
    if (editor.open) editor.close();
    resetRoster();
    const loaded = await load();
    if (epoch === rosterEpoch && !managementAccessBlocked) {
      if (loaded && verify && (success || uncertain)) {
        const matches = verify(state);
        if (matches && uncertain) notice = data.action === 'Batch'
          ? deckT("已读回最新权限，与预览一致。") : deckT("未收到完整回执。当前名单与本次选择一致，无需重发。");
        if (!matches) notice = deckT("读回结果与本次选择不一致，请核对名单，勿重复提交。");
        success = matches;
      }
      message(pageMessage, loaded ? notice : notice + ' ' + pageMessage.textContent, !success || !loaded);
    }
  } finally {
    saving = false;
    fields.forEach(input => { input.disabled = false; });
    save.disabled = false;
    closeEditor.disabled = false;
    if (epoch !== rosterEpoch && workspaceView === 'admins' && !managementAccessBlocked) void activate();
  }
}

function canDeleteRevoked(account) {
  return !deckOptions.standalone && state?.canDeleteRevoked === true && !account.owner && !account.global &&
    account.enabled === false && !account.needsReview;
}

function deleteRevoked(account) {
  if (saving || managementAccessBlocked || !canDeleteRevoked(account) ||
      !state.accounts.includes(account)) return;
  const {version} = state;
  if (!window.confirm(deckT("从 Deck 名单删除 {0}？以后需要重新添加。不会删除成员、Key、用量记录或 Cloudflare 授权。", account.email))) return;
  apply({action:'Delete', email:account.email}, pageMessage,
    deckT("已从 Deck 名单删除。Cloudflare 登录权限需单独管理。"),
    version, latest => !latest.accounts.some(item => item.email === account.email));
}

function revoke(account) {
  if (saving || !window.confirm(deckT("撤销 {0} 的管理权限？现有管理会话也会失权。", account.email))) return;
  apply({ action: 'Remove', email: account.email }, pageMessage,
    deckT("已撤销 Deck 权限。如对方不再需要通过「{0}」登录，请联系 Cloudflare 管理员移除邮箱。", deckLocale.accessRule),
    state.version, latest => {
      const now = latest.accounts.find(item => item.email === account.email);
      return deckOptions.standalone ? !now : now?.enabled === false && !now.needsReview &&
        !now.owner && !now.global && sameAdministrator(account, now);
    });
}

add.addEventListener('click', () => openEditor());
closeEditor.addEventListener('click', () => editor.close());
function keepFocusVisible() {
  const target = document.activeElement;
  if (editor.open && editor.contains(target)) target.scrollIntoView({block: 'nearest'});
}

editor.addEventListener('close', () => {
  if (editor.open) return;
  window.removeEventListener('resize', keepFocusVisible);
  closeBatch();
  current = editorVersion = null;
  form.reset();
  poolList.replaceChildren();
  clearPermissions();
});
editor.addEventListener('cancel', event => { if (saving) event.preventDefault(); });
// Older bundles still listen for submit. This editor requires a click or
// keyboard activation of Save, never an Enter press in a profile field.
save.type = 'button';
requireSeparateClick(save);
form.addEventListener('submit', event => event.preventDefault());
save.addEventListener('click', event => {
  if (event.defaultPrevented || saving || !editor.open || !state || managementAccessBlocked) return;
  if (batchStep) return batchStep();
  if (!form.reportValidity()) return;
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
  if (!global) {
    if (!readGrants) {
      message(formMessage, deckT("权限选项已更新，请刷新页面后重试。"), true);
      return;
    }
    Object.assign(data, readGrants());
  }
  for (const name of ['alias', 'fullname']) {
    const value = field[name].value.trim();
    if (value !== current?.[name]) data[name] = value;
  }
  const existing = current?.enabled;
  const retained = retainedPools(current);
  const expected = Object.create(null);
  if (!global) {
    for (const id of retained) expected[id] = current.poolPolicies[id];
    for (const id of pools) {
      const {profile, permissions} = data.poolPolicies[id];
      const prior = current?.poolPolicies?.[id]?.permissions || [];
      expected[id] = {profile, permissions:implied(profile, prior, permissions)};
    }
    if (new TextEncoder().encode(JSON.stringify({...data, version:editorVersion})).length > 16384) {
      message(formMessage, deckT("本次选择过多，请分批保存。"), true);
      return;
    }
  }
  const previousId = current?.memberId;
  const expectedAlias = data.alias == null ? current?.alias : deckOptions.standalone ? data.alias : data.alias.toLowerCase();
  const expectedName = data.fullname ?? current?.fullname;
  const notice = existing ? deckT("管理员资料与权限已保存。")
    : deckT("已保存。请 Cloudflare 管理员把同一邮箱加入「{0}」，再把团队门户地址发给对方。", deckLocale.accessRule);
  apply(data, formMessage, notice, editorVersion, latest => {
    const now = latest.accounts.find(item => item.email === email.toLowerCase());
    return now?.enabled && !now.needsReview && Boolean(now.owner) === global &&
      (!previousId || previousId === now.memberId) && expectedAlias === now.alias && expectedName === now.fullname &&
      (global || (samePolicies(expected, now.poolPolicies) && sameGrants(now.pools, pools) &&
        sameGrants(retainedPools(now), retained)));
  });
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
let registryState, draft, poolSubmission;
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
  if (managementAccessBlocked || !canManagePools || scopedAdmin) poolSubmission = null;
  submitting = false;
  message(registryStatus, deckT("正在读取号池…"));
}

function drawRegistry() {
  const { pools, job } = registryState;
  const active = pools.filter(pool => pool.enabled);
  const pending = jobRunning(job) || !!poolSubmission?.sending;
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
  const expected = poolSubmission;
  const matches = expected?.id && expected.id === job?.id &&
    expected.action === job.action && expected.slug === job.slug && Object.hasOwn(progress, job.status);
  if (expected && !matches) {
    const note = expected.sending ? deckT("正在提交任务…") :
      expected.notice || deckT("无法确认结果，请先查看任务状态。");
    message(registryStatus, [expected.slug.toUpperCase(), actions[expected.action], note].join(' · '),
      !expected.sending && !expected.saved);
    if (expected.notice) poolSubmission = null;
  } else {
    message(registryStatus, job ? [job.slug.toUpperCase(), actions[job.action], progress[job.status], job.message].filter(Boolean).join(' · ') : '', job?.status === 'failed');
    if (!pending) poolSubmission = null;
  }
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
  if (!registryAllowed() || !registryState || poolSubmission?.sending || jobRunning(registryState.job) || registryDialog.open) return;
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

async function applyPool(change) {
  // A registry read exposes just the last job. Keep the submitted identity
  // across internal navigation, never the preview ticket or the form fields.
  const expected = { slug: change.slug, action: change.action, sending: true };
  poolSubmission = expected;
  drawRegistry();
  try {
    const { job } = await request({ ...change, phase: 'apply' }, registryEndpoint);
    if (job?.slug === expected.slug && job.action === expected.action) {
      if (deckOptions.standalone && job.status === 'succeeded') {
        expected.saved = true;
        expected.notice = deckT("已保存");
      } else if (typeof job.id === 'string' && job.id &&
          ['queued','running','failed','succeeded'].includes(job.status)) {
        expected.id = job.id;
        if (poolSubmission === expected && registryState) registryState.job = job;
      }
    }
  } catch (error) {
    if (error.status && error.status < 500) expected.notice = error.message;
  }
  if (poolSubmission !== expected) return;
  expected.sending = false;
  if (!registryAllowed()) return;
  submitting = false;
  registryDialog.close();
  void refreshRegistry();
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
  if (!preview) return applyPool(draft);
  try {
    const reply = await request({ ...draft, phase: 'preview' }, registryEndpoint);
    if (epoch !== registryEpoch || !registryAllowed()) return;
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
  } catch (error) {
    if (epoch !== registryEpoch || !registryAllowed()) return;
    if (error.status === 409 || (action !== 'create' && !editing)) {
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
requireSeparateClick(registryConfirm);
registryDialog.addEventListener('cancel', event => { if (submitting) event.preventDefault(); });
registryForm.addEventListener('submit', event => {
  event.preventDefault();
  void submitPool();
});

let reading;
// This module may load for the first time after a site upgrade or rollback.
export const matchingPage = Boolean(directorySearch && picker && deckLocale.dateTime);
export function activate() {
  if (!matchingPage) {
    const status = workspaceView === 'maintenance' ? maint('status') :
      workspaceView === 'registry' ? registryStatus : pageMessage;
    message(status, deckT("界面版本不一致。请重新加载页面，核对后再操作。"), true);
    return;
  }
  if (workspaceView === 'maintenance') return refreshMaintenance();
  if (workspaceView === 'registry') return refreshRegistry();
  if (reading || saving || editor.open) return reading;
  // Only retain the filter on an ordinary refresh in the same access scope.
  const filter = directorySearch.value;
  const required = directoryGrant?.value;
  resetRoster();
  message(pageMessage, deckT("正在读取管理员名单…"));
  const pending = load(filter, required);
  reading = pending;
  return pending.finally(() => { if (reading === pending) reading = null; });
}

window.clearAdminView = () => {
  if (!matchingPage) return;
  clearMaintenance();
  clearRegistry();
  closeBatch();
  editor.close();
  form.reset();
  message(pageMessage, deckT("正在读取管理员名单…"));
  rosterEpoch++;
  reading = null;
  resetRoster();
  poolList.replaceChildren();
  clearPermissions();
  message(formMessage);
};

// This module is loaded only on global administration pages.
const maint = id => document.getElementById('maintenance-' + id);
const verbs = {refresh:deckT("刷新参考价"),check:deckT("检查"), backup:deckT("备份"), upgrade:deckT("升级"), rollback:deckT("回退"),verify:deckT("验证能否回退")};
const maintenanceViews = {updates:deckT("组件更新"),schedule:deckT("自动任务"),backup:deckT("备份与回退")};
let maintenanceView = 'updates';
const selectedReleases = new Map();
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
  review:deckT("需人工核对本次结果。"), forbidden:deckT("授权已失效。"),
  busy:deckT("有任务正在运行，请稍后刷新。"), changed:deckT("状态已变化，请刷新后重新确认。"),
  no_backup:deckT("没有已验证的回退点。"), incompatible:deckT("未通过兼容性检查。"),
  candidate_incompatible:deckT("候选版本不兼容，已阻止升级。"),
  new_data:deckT("有新增数据，已阻止回退。"), unhealthy:deckT("健康检查未通过。"),
  unavailable:deckT("暂时无法读取维护状态。"), failed:deckT("操作未完成，请核对服务状态。")
};
const phases = {skipped:deckT("已跳过"),available:deckT("发现新版"), unchanged:deckT("无需更新"), updated:deckT("已升级"), backed_up:deckT("已备份"), queued:deckT("已排队"), running:deckT("执行中"), succeeded:deckT("已完成"), failed:deckT("失败"), interrupted:deckT("已中断")};
const rollbackReasons = {
  no_target:deckT("未登记回退目标"),
  identity:deckT("回退所需的程序身份不匹配"),
  version:deckT("无法确认目标是更早版本"),
  scope:deckT("回退点的号池范围已变"),
  materials:deckT("回退材料不完整"),
  image:deckT("回退镜像不匹配"),
  configuration:deckT("配置已变，回退前需复验"),
  credentials:deckT("账号或凭据已变，回退前需复验"),
  schema:deckT("数据库结构签名不一致，回退前需复验"),
  read_write:deckT("旧版读写验证失败"),
  unverified:deckT("尚未确认旧版兼容性"),
  expired:deckT("回退验证已过期"),
  unknown:deckT("无法确认回退条件"),
  incompatible:deckT("回退未通过兼容性检查")
};
function rollbackHint(code) {
  if (!code) return deckT("未提供可回退版本或具体原因。");
  return Object.hasOwn(rollbackReasons,code) ? rollbackReasons[code] : rollbackReasons.unknown;
}
function restoreState(point) {
  return point.compatibility==='passed' ? deckT("兼容性已验证") :
    point.compatibility==='mixed' ? deckT("各池验证结果不同") : rollbackHint(point.compatibility);
}
function describeRollback(item,zone) {
  const available = item.actions.includes('rollback');
  const cause = row=>row.rollbackDetail || row.rollbackReason;
  const hasPoolDetails = item.members?.some(pool=>pool.rollbackVersion || pool.restoreOptions?.length || cause(pool));
  const target = value=>deckT("回退版本 · {0}",versionLabel(value));
  const check = row=>row.rollbackCheckedAt && deckT("回退验证 {0}",fmtTs(row.rollbackCheckedAt,'—',zone));
  const hint = row=>{
    const code = cause(row);
    if (code === 'no_target' && row.reason === 'no_backup') return '';
    if (row.rollbackReason==='incompatible' && !row.rollbackDetail)
      return deckT("回退受限，旧接口未说明具体原因。");
    return code || (!row.restoreOptions && !row.reason && row.healthy) ? rollbackHint(code) : '';
  };
  const summary = [];
  if (available) summary.push(target(item.pointVersion));
  else if (item.healthy && item.reason !== 'incomplete' &&
    item.members?.some(pool=>pool.rollbackVersion || pool.restoreOptions?.length))
    summary.push(deckT("各池没有共同的回退版本。"));
  else if (!hasPoolDetails) summary.push(hint(item));
  summary.push(check(item));
  return {
    summary:summary.filter(Boolean),
    member(pool) {
      if (available && pool.healthy && pool.current === item.pointVersion)
        return [deckT("已是目标版本，本池跳过")];
      const newest=pool.restoreOptions?.[0];
      if (newest) return [
        deckT("最近恢复点 · {0}",versionLabel(newest.version)),restoreState(newest),
        cause(pool) && hint(pool),check(pool)
      ].filter(Boolean);
      const note = !available && hasPoolDetails && (pool.rollbackVersion ? target(pool.rollbackVersion) : hint(pool));
      return [note,check(pool)].filter(Boolean);
    }
  };
}
const maintApi = '/ops-api/maintenance';
const visibleMaintenance = () => canMaintain && workspaceView === 'maintenance' && !managementAccessBlocked;
let maintenanceEpoch = 0, maintenanceBusy = false;
function clearMaintenance() {
  maintenanceEpoch++;
  // Navigation cancels UI work, not the owner's pending receipt.
  if (managementAccessBlocked || !canMaintain || scopedAdmin) watchingJob=null;
  reconnects=0;
  stopPolling();
  maintenanceBusy = false;
  maint('dialog').close();
  maint('records').close();
  maint('records').replaceChildren();
  maint('nav').replaceChildren();
  maintenanceView='updates';
  selectedReleases.clear();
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
    return deckLocale.dateTime({month:'short',day:'numeric',hour:'2-digit',
      minute:'2-digit',second:clock.nextAt[id]%60 ? '2-digit' : undefined,hourCycle:'h23',timeZone:clock.timezone}).format(clock.nextAt[id]*1000);
  } catch { return ''; }
}
function duration(seconds) {
  return seconds < 60 ? deckT("{0}秒",seconds) : deckT("{0}分{1}秒", Math.floor(seconds/60), seconds%60);
}
function runTime(receipt, zone) {
  const {startedAt:start,updated:end,status} = receipt || {};
  if (status === 'running' || status === 'interrupted')
    return start ? deckT("开始于 {0}",fmtTs(start,'—',zone)) : '';
  if (!end) return '';
  if (!zone) return fmtShortTs(end);
  try {
    const fmt = deckLocale.dateTime({month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23',timeZone:zone});
    if (!start || end<start) return fmt.format(end*1000);
    const elapsed = end===start ? deckT("不到 1 秒") : duration(end-start);
    return fmt.formatRange(start*1000,end*1000)+' · '+elapsed;
  } catch { return fmtShortTs(end, zone); }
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
    const end = deckLocale.dateTime({hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23',timeZone:clock.timezone});
    if (!summary.finishedAt) {
      parts.push(deckT("最近一项于 {0} 结束",end.format(summary.lastFinishedAt*1000)));
      return parts.join(' · ');
    }
    parts.push(deckT("{0} 完成",end.format(summary.finishedAt*1000)));
    const gap = summary.remaining;
    if (gap>0) parts.push(deckT("提前 {0}",duration(gap)));
    if (gap<0) parts.push(deckT("超出时段 {0}",duration(-gap)));
    const checked = summary.unchangedComponents?.map(id=>components[id]).filter(Boolean);
    if (summary.unchanged && checked?.length) parts.push(deckT("{0} 无新版",checked.join(' / ')));
    if (phases[summary.deckResult]) parts.push('Deck ' + phases[summary.deckResult]);
  }
  return parts.join(' · ');
}
// Keep the current state visible. Only a confirmed preview may change it.
function deckMode(item) {
  const select=label('','select','deck-schedule-mode');
  select.setAttribute('aria-label',deckT("自动操作")+' · CPA Deck');
  const uncertain=['review','timer_mismatch','schedule_unavailable','unavailable'].includes(item.reason);
  const disabled=['unbound','disabled'].includes(item.reason);
  const mode=uncertain || disabled ? '' : item.daily?.checkOnly ? 'enable_check' :
    item.daily?.updates ? 'enable_daily' : 'disable_daily';
  if (!mode) {
    const unknown=new Option(disabled ? deckT("未开启") : deckT("待核对"),'');
    unknown.disabled=true;
    select.append(unknown);
  }
  let editable=false;
  for (const [action,title] of [['disable_daily',deckT("仅手动")],['enable_check',deckT("每日只检查")],['enable_daily',deckT("自动更新")]]) {
    const option=new Option(title,action);
    option.disabled=mode!==action && !item.actions.includes(action);
    editable ||= mode!==action && !option.disabled;
    select.append(option);
  }
  select.value=mode;
  select.disabled=!editable || (!deckOptions.demo && !item.expected);
  select.onchange=()=>{
    const action=select.value;
    select.value=mode;
    if (action!==mode && item.actions.includes(action)) void previewMaintenance(item,action);
  };
  return select;
}
function automaticControl(item) {
  const {daily,component:id} = item;
  const price = id==='prices';
  const enabled = price ? item.automatic : daily?.updates;
  const title = price ? deckT("自动刷新") : deckT("自动更新");
  const action = (enabled ? 'disable_' : 'enable_') + (price ? 'prices' : 'daily');
  const target = price ? item : {...item,expected:enabled ? daily?.revoke : daily?.expected};
  const supported = price ? item.actions.includes(action) :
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
  if (deck) mode.append(deckMode(item));
  else if (price && item.external) mode.append(label(deckT("由服务器管理")));
  else if (!price && daily?.updatesMixed) mode.append(label(deckT("部分号池已开启")));
  else mode.append(automaticControl(item));
  if (!price && !deck && daily?.backupsMixed!==true && (item.snapshots || daily?.backups)) {
    const enabled=!!daily?.backups;
    const action=enabled ? 'disable_backup' : 'enable_backup';
    const target={...item,expected:enabled ? daily?.revoke : daily?.expected};
    const control=button(deckT("每日备份"),()=>previewMaintenance(target,action));
    control.className='maintenance-switch';
    control.setAttribute('role','switch');
    control.setAttribute('aria-checked',String(enabled));
    control.setAttribute('aria-label',deckT("每日备份")+' · '+targetTitle(item));
    control.disabled=(!deckOptions.demo && !target.expected) || (!enabled && (!item.healthy || !item.actions.includes('backup')));
    control.dataset.maintenance=action;
    control.prepend(label('','i'));
    mode.append(control);
  }
  if (time && active) {
    const full = scheduleTime({at:time,timezone:zone});
    const at = label(clock?.timezone===zone ? shortClock(time) : full,'span','maintenance-clock');
    at.setAttribute('aria-label',full);
    const next = nextTime(clock,id);
    at.title = next ? full+' · '+deckT("下次执行 {0}",next) : full;
    when.append(at);
  }
  if (deck) {
    if (needsTime && clock && item.actions.includes('schedule')) {
      const adjust = button(deckT("先调整时间"),()=>editClock(item,clock,true));
      adjust.className='maintenance-adjust';
      when.append(adjust);
    } else if (blockers.includes('window_unsupported')) when.append(label(deckT("安装器需更新")));
    else if (item.actions.includes('enable_manual')) when.append(taskButton(item,'enable_manual'));
    else if (!active) when.append(label('—'));
  } else if (price) {
    if (!active) when.append(label(item.external ? deckT("外部调度") : item.bound && !item.reason ? deckT("仅手动") : deckT("待核对")));
  } else {
    if (!active) when.append(label(deckT("仅手动")));
    else if (daily?.backupsMixed) when.append(label(deckT("部分池每日备份")));
  }
  block.append(mode,when);
  return block;
}
function taskButton(item,action) {
  const title = actionName(item.component,action);
  const control = button(title, () => previewMaintenance(item, action));
  control.dataset.maintenance = action;
  control.disabled = !item.actions.includes(action);
  control.setAttribute('aria-label', title + ' · ' + targetTitle(item));
  if (action === 'upgrade' && !control.disabled) control.classList.add('btn-primary');
  return control;
}
function showPolicy(item) {
  const box = label('', 'div','admin-actions maintenance-schedule');
  const daily = item.daily;
  if (!daily || item.component==='deck') return box;
  for (const [supported,field,type] of [[item.automatic,'updates','daily'],[item.snapshots,'backups','backup']]) {
    if (!daily[field+'Mixed']) continue;
    for (const prefix of ['enable_','disable_']) {
      const pause = prefix === 'disable_';
      if (!supported && !pause) continue;
      const action = prefix + type;
      const target = {...item, expected:pause ? daily.revoke : daily.expected};
      const change = button(schedules[action], () => previewMaintenance(target, action));
      change.dataset.maintenance = action;
      change.disabled = (!deckOptions.demo && !target.expected) ||
        (!pause && (!item.healthy || !item.actions.includes(type === 'daily' ? 'check' : 'backup')));
      box.append(change);
    }
  }
  return box;
}
function scheduledReason(reason, status) {
  if (status==='failed' && reason==='window') return deckT("维护时段变化或剩余时间不足，请核对当前版本。");
  if (status==='skipped' && reason==='day_changed') return deckT("已跨过当地午夜，保留下次计划。");
  if (status==='skipped' && reason==='manual') return deckT("当天已手动发起，未重复刷新。");
  return reason==='busy' && status==='skipped' ? deckT("其他维护任务占用，本次已跳过。") : reasons[reason];
}
const pauseReasons = {
  rollback:deckT("已发起回退"), interrupted:deckT("维护中断"),
  switch:deckT("升级结果未全部确认"), grant:deckT("需重新核对升级授权或号池范围")
};
function pauseNote(pause, zone) {
  if (!pause || !Object.hasOwn(pauseReasons,pause.reason)) return '';
  return [deckT("自动升级已暂停"),pauseReasons[pause.reason],fmtTs(pause.at,'—',zone)].join(' · ');
}
function renderPriceRow(item,main,more,name,detail,controls,clock) {
  const zone = item.timezone || clock?.timezone;
  const pools = item.pools || [];
  const stamp = Math.max(item.last?.updated || 0, ...pools.map(p => p.checkedAt || 0));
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
  const scheduling=maintenanceView==='schedule';
  if (stamp) detail.append(label(skipped && item.last.updated === stamp ? deckT("最近调度") : deckT("最近检查"),'span'),label(fmtShortTs(stamp,zone),'span'));
  if (!scheduling && item.actions.includes('refresh')) controls.prepend(taskButton(item,'refresh'));
  main.append(name,...(scheduling ? [showSchedule(item,clock)] : []),detail,controls);
  const details=label('','div','maintenance-info');
  const next=item.automatic && nextTime({timezone:zone,nextAt:{prices:item.nextAt}},'prices');
  const source = item.last?.scheduled===true ? deckT("最近定时任务") : item.last?.scheduled===false ? deckT("手动刷新") : '';
  const status=[source,phases[item.last?.status],scheduledReason(problem,item.last?.status),runTime(item.last,zone)].filter(Boolean);
  if (item.external) status.push(deckT("外部调度，不受 Deck 维护时段约束。"));
  if (item.bound && item.last?.id && item.last.scheduled==null) status.push(deckT("旧版记录未标明执行来源。"));
  if (item.last?.completed!=null && item.last.completed<pools.length) status.push(deckT("已回读 {0}/{1} 个池",item.last.completed,pools.length));
  const timing = label('','div','price-timing');
  if (status.length) timing.append(label(status.join(' · '),'p'));
  if (scheduling && next) timing.append(label(deckT("下次执行 {0}",next+' '+displayZone(zone)),'p'));
  if (timing.childElementCount) details.append(timing);
  if (item.lastScheduled) {
    const prior = item.lastScheduled;
    details.append(label([deckT("最近定时任务"),phases[prior.status],scheduledReason(prior.reason,prior.status),runTime(prior,zone)].filter(Boolean).join(' · '),'p'));
  }
  const coverage = label('','div','price-caption');
  coverage.append(label(deckT("校验时的模型价格覆盖"),'strong'));
  const sample = pools[0]?.sampledAt;
  const sameMinute = (a,b) => a > 0 && b > 0 && Math.floor(a/60) === Math.floor(b/60);
  const uniform = sample && pools.every(p => p.ok && sameMinute(p.sampledAt,sample) && sameMinute(p.refreshedAt,sample));
  if (uniform) coverage.append(label(deckT("各池校验与目录更新 {0}",fmtShortTs(sample,zone))));
  details.append(coverage);
  const members=label('','ul','maintenance-members price-members');
  for (const pool of pools) {
    const line=label('','li');
    const value=pool.covered==null ? '—' : pool.covered+' / '+pool.available;
    const last=pool.refreshedAt ? deckT("最近有效目录 {0}",fmtShortTs(pool.refreshedAt,zone)) : deckT("暂无有效目录");
    const check=pool.sampledAt ? deckT("本池校验 {0}",fmtShortTs(pool.sampledAt,zone)) :
      pool.checkedAt ? deckT("回执时间 {0}",fmtShortTs(pool.checkedAt,zone)) : '';
    const missing=pool.attempt==='unchecked' && deckT("本次未确认");
    const info = label('','div','price-verification');
    const pending = pool.pending && deckT("待定价 {0} 个 · 已拦截",pool.pending);
    if (missing || pending) info.append(label([missing,pending].filter(Boolean).join(' · ')));
    if (!uniform) {
      const dates = pool.ok && sameMinute(pool.sampledAt,pool.refreshedAt)
        ? deckT("校验与目录更新 {0}",fmtShortTs(pool.sampledAt,zone))
        : [check,last].filter(Boolean).join(' · ');
      info.append(label(dates));
    }
    line.append(label(poolName(pool.scope),'strong'),label(value),info);
    const issue=reasons[pool.reason] || (pool.checkedAt && !pool.ok ? reasons.price_failed : pool.stale && (pool.refreshedAt ? deckT("目录已过期") : deckT("暂无有效目录")));
    if (issue) line.append(label(issue,'span','maintenance-issue'));
    members.append(line);
  }
  details.append(members,label(deckT("暂停上游可能缩小目录。价格校验不测试实际调用，恢复后按原计划核对。"),'p'));
  more.append(details);
  if (scheduling && !item.automatic && item.actions.includes('disable_prices')) {
    more.append(taskButton(item,'disable_prices'));
  }
}
function restorePicker(item,zone) {
  const block=label('','div','restore-picker');
  if (!item.restoreOptions.length) {
    block.append(label(deckT("没有适用于当前范围的历史恢复点。")));
    return block;
  }
  const caption=label(deckT("目标版本"),'label');
  const select=label('','select');
  select.setAttribute('aria-label',deckT("目标版本")+' · '+targetTitle(item));
  const saved=selectedReleases.get(item.component);
  for (const point of item.restoreOptions) {
    const choice=label(versionLabel(point.version)+' · '+fmtShortTs(point.created,zone),'option');
    choice.value=point.version;
    choice.selected=saved===point.version;
    select.append(choice);
  }
  caption.append(select);
  const facts=label('','div','restore-facts');
  const actions=label('','div','admin-actions');
  function change() {
    const chosen=item.restoreOptions.find(point=>point.version===select.value);
    if (!chosen) return;
    selectedReleases.set(item.component,chosen.version);
    facts.replaceChildren(label([
      deckT("材料已核验 {0}",fmtTs(chosen.verifiedAt,'—',zone)),
      restoreState(chosen),
      chosen.checkedAt && deckT("回退验证 {0}",fmtTs(chosen.checkedAt,'—',zone)),
      !chosen.actions.includes('rollback') && deckT("当前不允许回退")
    ].filter(Boolean).join(' · '),'p'));
    for (const pool of item.members || []) {
      const point=pool.restoreOptions?.find(entry=>entry.version===chosen.version);
      const note=point ? restoreState(point) : pool.healthy && pool.current===chosen.version ?
        deckT("已是目标版本，本池跳过") : rollbackReasons.unknown;
      facts.append(label(poolName(pool.scope)+' · '+note,'p'));
    }
    const target={...item,restoreVersion:chosen.version,actions:chosen.actions};
    actions.replaceChildren(taskButton(target,'verify'),taskButton(target,'rollback'));
    if (!chosen.actions.includes('verify')) facts.append(label(deckT("适配器未提供此版本的手动验证。"),'p'));
    if (watchingJob) for (const node of actions.children) node.disabled=true;
  }
  select.onchange=change;
  change();
  block.append(caption,facts,actions);
  return block;
}
function scheduledSteps(outcome) {
  if (!outcome) return '';
  const states = {...phases,protected:deckT("升级前已备份"),review:deckT("待核对")};
  return ['check','upgrade','backup'].filter(key=>states[outcome[key]])
    .map(key=>outcome[key]==='protected' ? states.protected : verbs[key]+' · '+states[outcome[key]]).join('　');
}
function maintenanceRow(item,opened,clock) {
  const id = item.component, key = id + '-' + item.scope;
  const backupView=maintenanceView==='backup', scheduling=maintenanceView==='schedule';
  const row = label('', 'article','maintenance-row maintenance-group');
  row.dataset.target = key;
  const main = label('', 'div','maintenance-main');
  const name = label('', 'div','maintenance-name');
  const title = label(targetTitle(item),'h2');
  title.id = 'maintenance-heading-' + key;
  row.setAttribute('aria-labelledby',title.id);
  const upgrade = maintenanceView==='updates' && item.actions.includes('upgrade');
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
  if (maintenanceView==='updates' && item.actions.includes('check')) controls.append(taskButton(item,'check'));
  if (backupView && id!=='deck') controls.append(taskButton(item,'backup'));
  controls.append(toggle);
  const latest = item.latest?.created || item.backupAt, daily = item.daily;
  const zone = daily?.timezone || clock?.timezone;
  const detail = label('', 'div','maintenance-time');
  if (id==='prices') {
    renderPriceRow(item,main,more,name,detail,controls,clock);
    row.append(main,more);
    return row;
  }
  if (backupView && id==='deck') {
    main.append(name,label(deckT("仅支持服务器端恢复"),'span','maintenance-time'),controls);
    more.append(label(deckT("请按升级指南恢复 Deck 程序，先核对公开范围、授权和配置。保留当前名单和账本。"),'p'),
      label(deckLocale.tag.startsWith('en') ? 'docs/UPGRADE_EN.md' : 'docs/UPGRADE.md','code'));
    row.append(main,more);
    return row;
  }
  if (backupView) {
    if (latest) {
      const staggered = item.members?.some(pool=>pool.backupAt > latest);
      detail.append(label(staggered ? deckT("各池备份 · 最早") : deckT("最近备份")),label(fmtShortTs(latest,zone)));
    } else detail.append(label(deckT("暂无备份记录")));
    const ready=item.restoreOptions?.some(point=>point.actions.includes('rollback')) || item.actions.includes('rollback');
    detail.append(label(ready ? deckT("有可回退版本") : deckT("当前不允许回退")));
  } else if (scheduling) {
    if (daily?.updated) detail.append(label(phases[daily.status] || deckT("最近记录")),label(fmtShortTs(daily.updated,zone)));
  } else if (id === 'deck') {
    if (item.checked) detail.append(label(deckT("上次检查"),'span'),label(fmtShortTs(item.checked,zone),'span'));
  } else {
    const outcome=daily?.outcome?.check;
    detail.append(label(upgrade ? phases.available : phases[outcome] || (item.healthy && !item.reason ? deckT("运行正常") : deckT("待核对"))));
    if (item.candidate && !upgrade) detail.append(label(deckT("候选版本 {0}",versionLabel(item.candidate))));
  }
  main.append(name,...(scheduling ? [showSchedule(item,clock)] : []),detail,controls);
  row.append(main);
  if (scheduling) {
    const policy=showPolicy(item);
    if (policy.childElementCount) row.append(policy);
  }
  const failed = ['failed','interrupted'].includes(daily?.status);
  const checkFailed = daily?.outcome?.check==='failed' || item.members?.some(p=>p.outcome?.check==='failed');
  const state = failed && daily.backupSucceeded
    ? checkFailed ? deckT("升级检查失败，独立备份已完成") : deckT("独立备份已完成")
    : phases[daily?.status];
  const setupHint = id==='deck' && ['clock_conflict','clock_window','window_unsupported'].includes(item.reason);
  const dailyReason = scheduledReason(daily?.reason,daily?.status);
  const problem = id==='deck' && item.reason==='review' ? deckT("Deck 自动更新已暂停，需人工核对。") : reasons[item.reason];
  const warnings = [daily?.backupStale && deckT("每日备份已逾期"), dailyReason, failed && state, !setupHint && problem, !item.healthy && !item.reason && deckT("异常")];
  if (id==='deck' && (failed || daily?.status==='skipped')) {
    if (!dailyReason) warnings.push(state);
    if (item.healthy && !item.reason && !daily.blockers?.length && daily.updates && !daily.checkOnly)
      warnings.push(deckT("自动安装仍开启，下次仍需通过检查。"));
  }
  const pause = pauseNote(daily?.updatePause,zone);
  if (pause) warnings.push(deckT("自动升级已暂停"));
  else if (item.members?.some(pool=>pool.updatePause)) warnings.push(deckT("有号池的自动升级已暂停，请展开核对。"));
  const issue = [...new Set(warnings.filter(Boolean).map(text=>text.replace(/[.。]$/,'')))].join(' · ');
  if (issue && item.reason !== 'disabled') {
    const muted = ['unbound','versions','incomplete','schedule_unavailable','window'].includes(item.reason) || (daily?.status==='skipped' && !daily.backupStale && item.healthy && !item.reason);
    row.append(label(issue,'p',muted ? 'maintenance-note' : 'maintenance-issue'));
  }
  const details = label('', 'div','maintenance-info');
  const facts = [];
  if (pause) facts.push(pause);
  const rollback = backupView && !item.restoreOptions?.length ? describeRollback(item,zone) : null;
  if (id === 'deck') {
    const blockers = daily?.blockers || (setupHint ? [item.reason] : []);
    facts.push(...blockers.filter(reason=>reason!=='window').map(reason=>reasons[reason]));
    if (item.checked) facts.push(deckT("上次检查") + ' ' + fmtTs(item.checked,'—',zone));
    const prior = daily?.lastSuccess;
    if (prior?.at && phases[prior.result])
      facts.push(deckT("上一次成功的定时任务 {0} · {1}",fmtTs(prior.at,'—',zone),phases[prior.result]));
    facts.push(item.reason === 'unbound' ? deckT("请在服务器上启用 Deck 更新服务，才能在这里检查和安装新版。") + ' ' + deckT("参阅发行包中的更新服务指南。") + ' ' + (deckLocale.tag.startsWith('en') ? 'docs/UPDATES_EN.md' : 'docs/UPDATES.md')
      : deckT("只更新 Deck 程序和界面。安装时管理页会短暂断开，账号和账本保留。"));
  } else if (backupView) {
    if (item.latest) {
      const backup = item.latest;
      facts.push(deckT("最新备份 · {0} · {1}",versionLabel(backup.version),fmtTs(backup.created,'—',zone)));
      if (backup.verifiedAt) facts.push((backup.reused ? deckT("已复核并复用") : deckT("新建并验证"))+' '+fmtTs(backup.verifiedAt,'—',zone));
    } else if (!item.members?.length) facts.push(latest ? deckT("最近备份")+' '+fmtTs(latest,'—',zone) : deckT("暂无备份记录"));
    if (rollback) facts.push(...rollback.summary);
  }
  if (facts.length) details.append(label(facts.filter(Boolean).join(' · '),'p'));
  if (!backupView && daily?.status) details.append(label([deckT("最近定时任务"), daily.runVersion && deckT("任务启动版本 {0}",versionLabel(daily.runVersion)), state, dailyReason, runTime(daily,zone)].filter(Boolean).join(' · '),'p'));
  const steps = scheduledSteps(daily?.outcome);
  if (!backupView && steps) details.append(label(steps,'p'));
  const next = nextTime(clock,id);
  if (scheduling && next && (daily?.updates || daily?.backups || daily?.checkOnly)) {
    const time = next+' '+displayZone(clock.timezone);
    details.append(label(daily.backups && !daily.updates ? deckT("下次计划备份 {0}",time) : deckT("下次执行 {0}",time),'p'));
  }
  if (item.members?.length) {
    const members = label('','ul','maintenance-members');
    for (const pool of item.members) {
      const status = scheduledReason(pool.dailyReason,pool.dailyStatus || daily?.status) || reasons[pool.reason] || (!pool.healthy && deckT("异常"));
      const member = label('','li');
      const version = pool.backupVersion && pool.backupVersion !== pool.current && versionLabel(pool.backupVersion);
      const backup = pool.backupAt
        ? [[deckT("最近备份"),version].filter(Boolean).join(' '),fmtShortTs(pool.backupAt,zone)]
        : [deckT("暂无备份记录")];
      const sameMinute = pool.verifiedAt && Math.floor(pool.backupAt/60) === Math.floor(pool.verifiedAt/60);
      if (sameMinute) backup.push(pool.reused ? deckT("已复核并复用") : deckT("已校验"));
      if (rollback) backup.push(...rollback.member(pool));
      const steps = scheduledSteps(pool.outcome);
      const info=backupView ? backup.join(' · ') : steps || phases[pool.dailyStatus] || (pool.healthy ? deckT("运行正常") : deckT("待核对"));
      member.append(label(poolName(pool.scope),'strong'),label(versionLabel(pool.current)),label(info));
      if (backupView && pool.verifiedAt && !sameMinute) member.append(label([pool.reused ? deckT("已复核并复用") : deckT("新建并验证"),fmtShortTs(pool.verifiedAt,zone)].join(' · '),'span','maintenance-outcome'));
      const problem = [pool.backupStale && deckT("每日备份已逾期"),status,pauseNote(pool.updatePause,zone)].filter(Boolean).join(' · ');
      if (problem) member.append(label(problem, 'span', 'maintenance-issue'));
      members.append(member);
    }
    details.append(members);
  }
  if (!details.childElementCount) details.append(label(item.healthy ? deckT("运行正常") : deckT("待核对")));
  more.append(details);
  if (backupView) {
    if (item.restoreOptions) more.append(restorePicker(item,zone));
    else {
      const manual=label('','div','admin-actions');
      manual.append(taskButton(item,'rollback'));
      if (!item.actions.includes('rollback')) manual.append(label(deckT("适配器未提供可选择的历史恢复点。")));
      more.append(manual);
    }
  }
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
  maint('target').textContent=deckT("页面和自动任务共用 Deck 时区。修改时区会改变任务的实际执行时刻，已关闭的任务保持关闭。");
  maint('impact').textContent='';
  editor.hidden=false;
  const timezone=label(deckT("Deck 时区"),'label','clock-zone');
  const zones = new Set([displayZone(clock.timezone),'UTC',displayZone(Intl.DateTimeFormat().resolvedOptions().timeZone)]);
  try { Intl.supportedValuesOf('timeZone').forEach(zone=>zones.add(displayZone(zone))); } catch {}
  const zone=timeSelect(deckT("Deck 时区"),[...zones].filter(Boolean).sort(),displayZone(clock.timezone));
  zone.name='timezone';
  timezone.append(zone);
  editor.append(timezone);
  const choices = {};
  const values=(count,step)=>Array.from({length:count},(_,i)=>String(i*step).padStart(2,'0'));
  // Sort once on open. Keep focus and row positions stable while editing.
  const tasks = ['deck','cpa','keeper','billing','prices'].filter(id => clock.times[id]);
  const offset = (value) => {
    const [h,m,s=0] = value.split(':').map(Number);
    return h*3600+m*60+s;
  };
  const origin = offset(clock.window?.split('-')[0] || '00:00');
  const order = id => (offset(clock.times[id])-origin+86400)%86400;
  tasks.sort((a,b) => order(a)-order(b));
  const timePair = (id,title,stamp) => {
    const [h,m] = stamp.split(':');
    const pair = label('','div','clock-fields');
    const hour = timeSelect(title+' · '+deckT("小时"),values(24,1),h);
    const minute = timeSelect(title+' · '+deckT("分钟"),values(12,5),m);
    hour.name = id+'-hour';
    minute.name = id+'-minute';
    pair.append(hour,label(':'),minute);
    return {pair,hour,value:()=>hour.value+':'+minute.value};
  };
  for (const id of tasks) {
    const stamp=clock.times[id];
    const standard=stamp.endsWith(':00') && Number(stamp.slice(3,5))%5===0;
    const {pair:fields,hour,value} = timePair(id, components[id], standard ? stamp : clock.suggested[id]);
    const line=label('','div','clock-row');
    line.dataset.component=id;
    const name=label(id==='deck' && clock.deckActive===false ? components[id]+' · '+deckT("未开启") : components[id],'strong');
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
    choices[id] = () => fields.hidden || value()+':00' === stamp ? stamp : value();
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
      const block=label('','div','clock-bound');
      const {pair,value} = timePair(i ? 'end' : 'start', title, stamp);
      block.append(label(title),pair);
      fields.append(block);
      return value;
    });
    scope.append(header,fields);
    editor.append(scope);
    windowValue=()=>{
      fields.hidden=!enabled.checked;
      return enabled.checked ? inputs.map(get=>get()).join('-') : '';
    };
  }
  const hint = label('','p','clock-hint');
  hint.setAttribute('role','status');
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
    hint.classList.toggle('clock-error', !!warning || closest===0);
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
  const title = maint('title');
  title.tabIndex = -1;
  (field || title).focus();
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
function jobNote(job,zone) {
  if (!job) return '';
  const verb=actionName(job.component,job.action);
  const parts = [targetTitle(job), verb, job.restoreVersion && versionLabel(job.restoreVersion), phases[job.result] || phases[job.status]];
  if (job.total) {
    parts.push(deckT("已完成 {0}/{1}",fmtNumber((job.completed?.length||0)+(job.skipped?.length||0)),fmtNumber(job.total)));
    if (job.skipped?.length) parts.push(deckT("已是目标版本 {0}",job.skipped.map(poolName).join(', ')));
    if (job.atPool) parts.push(poolName(job.atPool));
    if (job.status==='failed' && job.completed?.length) parts.push(deckT("已处理 {0}",job.completed.map(poolName).join(', ')));
    if (job.updatesPaused) parts.push(deckT("已暂停本组件的自动升级，请核对各池版本。"));
  }
  if (job.updated) parts.push(fmtShortTs(job.updated,zone));
  parts.push(job.component==='deck' && job.action==='upgrade' && job.reason==='changed'
    ? deckT("更新条件已变化，请重新检查版本。") : scheduledReason(job.reason,job.status));
  return parts.filter(Boolean).join(' · ');
}
async function openRecords({recordsAvailable,items,job,deckJob,pools=[],schedule}) {
  const drawer=maint('records');
  if (drawer.open || !visibleMaintenance() || maintenanceBusy) return;
  const epoch=maintenanceEpoch;
  const title=label(deckT("任务记录"),'h2');
  title.id='maintenance-records-title';
  const close=button(deckT("关闭"),()=>drawer.close());
  const heading=label('','header');
  heading.append(title,close);
  const filters=label('','div','record-filters');
  const results=label('','ol');
  const notice=label(deckT("正在读取…"),'p');
  notice.setAttribute('role','status');
  drawer.replaceChildren(heading,filters,notice,results);
  drawer.showModal();
  const zone=schedule?.timezone;
  const valid=()=>drawer.open && drawer.contains(title) && maintenanceEpoch===epoch && visibleMaintenance();
  let records=[];
  let full=false;
  if (recordsAvailable && !deckOptions.demo) {
    try {
      const response=await request({read:'records'},maintApi);
      if (!valid()) return;
      if (!Array.isArray(response.records)) throw new Error();
      records=response.records;
      full=true;
    } catch {
      if (!valid()) return;
    }
  }
  const current=[deckJob,...(full ? [] : [job])].filter(Boolean).map(row=>({...row}));
  // The Deck updater keeps its own latest receipt, outside the component journal.
  for (const item of items) {
    if (full && item.component!=='deck') continue;
    const run=item.component==='prices' ? item.last : item.daily;
    if (!run?.status || !run.updated) continue;
    // The current policy says nothing about which action a previous run took.
    // Legacy price receipts can also lack an execution source.
    const prices=item.component==='prices';
    const scheduled=prices ? run.scheduled : true;
    const same=run.startedAt && current.find(row=>row.component===item.component &&
      row.scope===item.scope && row.created===run.startedAt && row.updated===run.updated &&
      (row.result || row.status)===run.status && (row.scheduled==null || row.scheduled===scheduled) &&
      (prices ? row.action==='refresh' : ['check','backup','upgrade'].includes(row.action)));
    if (same) {
      same.scheduled=scheduled;
      continue;
    }
    current.push({component:item.component,scope:item.scope,action:prices ? 'refresh' : undefined,scheduled,
      created:run.startedAt,updated:run.updated,status:run.status,reason:run.reason});
  }
  for (const row of current) {
    if (!records.some(other=>other.component===row.component && other.scope===row.scope &&
      other.action===row.action && other.updated===row.updated)) records.push(row);
  }
  records.sort((a,b)=>b.updated-a.updated);
  notice.textContent=full ? deckT("最近 50 条组件任务及 Deck 最近记录。") :
    deckT("仅显示当前可读取的最近记录。");
  function filter(title,options) {
    const box=label(title,'label');
    const select=label('','select');
    select.setAttribute('aria-label',title);
    select.append(new Option(deckT("全部"),''));
    for (const [value,text] of options) select.append(new Option(text,value));
    select.onchange=render;
    box.append(select);
    filters.append(box);
    return select;
  }
  const component=filter(deckT("组件"),Object.entries(components));
  const pool=filter(deckT("号池"),pools.map(slug=>[slug,poolName(slug)]));
  const status=filter(deckT("结果"),Object.entries(phases).filter(([name])=>records.some(r=>r.status===name)));
  const days=filter(deckT("时间"),[['1',deckT("近 24 小时")],['7',deckT("近 7 天")],['30',deckT("近 30 天")]]);
  const sources={manual:deckT("手动"),scheduled:deckT("定时")};
  const source=filter(deckT("来源"),Object.entries(sources));
  function render() {
    results.replaceChildren();
    const since=days.value ? Date.now()/1000-86400*Number(days.value) : 0;
    for (const row of records) {
      const origin=row.scheduled===true ? 'scheduled' : row.scheduled===false ? 'manual' : '';
      if ((component.value && row.component!==component.value) ||
        (pool.value && row.scope!==pool.value && row.scope!=='all') ||
        (status.value && row.status!==status.value) || (source.value && origin!==source.value) ||
        (since && !(row.updated>=since))) continue;
      const line=label('','li');
      const time=runTime({...row,startedAt:row.created},zone);
      const details=[sources[origin],row.scope==='all' && deckT("全局"),time].filter(Boolean);
      line.append(label(jobNote({...row,updated:null},zone),'strong'),label(details.join(' · ')));
      results.append(line);
    }
    if (!results.childElementCount) results.append(label(deckT("暂无记录"),'li'));
  }
  render();
}
let watchingJob=null, reconnects=0;
function matchesJob(expected, job) {
  return expected?.id && job?.id===expected.id && job.component===expected.component &&
    job.scope===expected.scope && job.action===expected.action && job.restoreVersion===expected.restoreVersion &&
    Object.hasOwn(phases,job.status);
}
function pendingJobNote() {
  return [targetTitle(watchingJob),actionName(watchingJob.component,watchingJob.action),
    watchingJob.sending ? deckT("正在提交…")
      : watchingJob.id ? deckT("结果待核实，请点页内「刷新」核对。勿重载页面或重复提交。")
        : deckT("结果待核实，请核对当前设置，勿重复提交。")].join(' · ');
}
function holdMaintenanceActions() {
  maint('list').querySelectorAll('button:not(.maintenance-toggle),select').forEach(node=>node.disabled=true);
}
function drawMaintenance(payload) {
  const {items,job,deckJob,pools=[],schedule,componentError,dailySummary}=payload;
  if (schedule?.timezone && typeof applyDeckZone === 'function') applyDeckZone(schedule.timezone);
  const status = maint('status'), list = maint('list');
  const jobs=[job,deckJob].filter(Boolean).sort((a,b)=>b.updated-a.updated);
  const running=jobs.find(jobRunning);
  // Never attribute an earlier job's receipt to a submission whose reply was lost.
  const decision=watchingJob?.notice;
  const match=!decision && jobs.find(entry=>matchesJob(watchingJob,entry));
  const unresolved=watchingJob && !decision && !match;
  const shown=match || running || (!watchingJob && jobs[0]);
  const note = [componentError && deckT("无法读取组件状态，请检查维护适配器。"),
    decision && targetTitle(watchingJob), decision && actionName(watchingJob.component,watchingJob.action), decision,
    unresolved && pendingJobNote(), shown && jobNote(shown,schedule?.timezone),
    !shown && !unresolved && !items.length && deckT("尚未接入任何组件。")].filter(Boolean).join(' · ');
  message(status, note, !!(componentError || unresolved || watchingJob?.rejected || ['failed','interrupted'].includes(shown?.status)));
  status.hidden = !note;
  if (running) {
    if (!unresolved) watchingJob=running;
    maint('nav').querySelectorAll('button').forEach(node=>node.disabled=true);
    list.querySelectorAll('button,select').forEach(node=>node.disabled=true);
    list.setAttribute('aria-busy','true');
    pollWhenVisible(refreshMaintenance, 3500);
    return;
  }
  if (match || decision) watchingJob=null;
  list.removeAttribute('aria-busy');
  const opened = new Set([...list.querySelectorAll('.maintenance-toggle[aria-expanded="true"]')].map(toggle => toggle.closest('.maintenance-row').dataset.target));
  const focused = document.activeElement;
  const key=focused.closest('.maintenance-row')?.dataset.target;
  const action=focused.dataset.maintenance;
  const nav=maint('nav');
  const choices=label('','div','maintenance-choices');
  for (const [view,title] of Object.entries(maintenanceViews)) {
    const tab=button(title,()=>{
      if (maintenanceBusy || !visibleMaintenance() || maintenanceView===view || list.hasAttribute('aria-busy')) return;
      maintenanceView=view;
      display(new Set());
    });
    tab.dataset.maintenanceTab=view;
    tab.setAttribute('aria-controls','maintenance-list');
    choices.append(tab);
  }
  const history=button(deckT("任务记录"),()=>openRecords(payload));
  history.id='maintenance-history';
  history.setAttribute('aria-haspopup','dialog');
  nav.replaceChildren(choices,history);
  function display(expanded) {
    for (const tab of choices.children)
      tab.setAttribute('aria-pressed',String(maintenanceView===tab.dataset.maintenanceTab));
    const rows=[];
    for (const id of Object.keys(components)) {
      if (id==='prices' && maintenanceView==='backup') continue;
      for (const item of items.filter(row=>row.component===id)) rows.push(maintenanceRow(item,expanded,schedule));
    }
    const scheduling=maintenanceView==='schedule';
    const heading=label('','div','maintenance-columns');
    heading.setAttribute('aria-hidden','true');
    const columns=scheduling ? [deckT("自动操作"),deckT("计划时间"),deckT("最近记录")] :
      [maintenanceView==='backup' ? deckT("备份与回退") : deckT("状态")];
    for (const text of [deckT("组件"),...columns,deckT("操作")]) heading.append(label(text));
    list.dataset.view=maintenanceView;
    const intro=scheduling ? [maintenanceHeader(items,schedule,pools,dailySummary)] : [];
    list.replaceChildren(...intro,...(rows.length ? [heading,...rows] : []));
    if (watchingJob) holdMaintenanceActions();
    return rows;
  }
  const rows=display(opened);
  if (unresolved) {
    // The dashboard only carries the latest receipt. Keep reads and details
    // available, but never let another submission replace an unknown result.
    holdMaintenanceActions();
    const pending=watchingJob;
    if (!pending.sending && !componentError) status.append(' ',button(deckT("已核对，移除本机提示"),()=>{
      if (!visibleMaintenance() || maintenanceBusy || watchingJob!==pending) return;
      watchingJob=null;
      status.replaceChildren();
      void refreshMaintenance();
    }));
  }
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
  // Returning to the view can start a read before the previous submission
  // settles. In that case read once more, without replaying the write.
  const sending=watchingJob?.sending && watchingJob;
  const superseded=()=>sending && !sending.sending;
  maintenanceBusy = true;
  try {
    const unbound = !deckOptions.demo && !deckOptions.deckUpdates && !deckOptions.features?.maintenance;
    const payload = unbound ? {items:[{component:'deck',scope:'all',current:deckOptions.version,reason:'unbound',actions:[]}]}
      : await request(null,maintApi);
    if (maintenanceEpoch===epoch && visibleMaintenance() && !superseded()) {
      reconnects=0;
      drawMaintenance(payload);
    }
  } catch (error) {
    if (maintenanceEpoch!==epoch || superseded()) return;
    if (watchingJob && (!error.status || error.status>=500) && reconnects++<7) {
      message(maint('status'),deckT("正在重新连接，稍后查看任务结果…"));
      pollWhenVisible(refreshMaintenance, Math.min(2000*reconnects,10000));
    } else {
      maint('nav').replaceChildren();
      maint('list').replaceChildren();
      maintenanceError(error);
    }
  } finally {
    if (maintenanceEpoch===epoch) {
      maintenanceBusy=false;
      if (superseded()) void refreshMaintenance();
    }
  }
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
  if (action==='verify') return deckT("仅在隔离环境验证旧程序能否使用当前数据。不会切换版本或恢复旧数据。");
  if (self) return deckT("核验安装包并备份后只重启 Deck。页面会自动重新连接。");
  return deckT("切换程序可能短暂中断服务。保留当前数据，兼容性检查失败时停止。");
}
async function previewMaintenance({component, scope, expected,restoreVersion},action,timing) {
  if (!visibleMaintenance() || maintenanceBusy || watchingJob) return;
  const epoch=maintenanceEpoch;
  const valid=()=>epoch===maintenanceEpoch && visibleMaintenance();
  const data={component,scope,expected,action,...(timing ? {timing} : {})};
  if (restoreVersion) data.restoreVersion=restoreVersion;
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
    const version=action==='upgrade' ? item.candidate : ['rollback','verify'].includes(action) ? item.pointVersion : '';
    if (restoreVersion && (version!==restoreVersion || item.component!==component || item.scope!==scope))
      throw new Error('changed');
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
      confirm.onclick=null;
      dialog.close();
      maint('status').hidden=false;
      message(maint('status'),deckT("正在提交…"));
      const submitted={component,scope,action,restoreVersion,id:preview.jobId,sending:true};
      watchingJob=submitted;
      try {
        const result=await request({...data,phase:'apply',ticket},maintApi);
        submitted.sending=false;
        if (watchingJob!==submitted) return;
        // Policy toggles complete synchronously. Older previews omit jobId.
        const changed=!submitted.id && result.changed===true && !result.job;
        if (!submitted.id && result.job?.id) submitted.id=result.job.id;
        if (!changed && !matchesJob(submitted,result.job)) throw new Error();
        if (changed) submitted.notice=deckT("已保存");
        if (valid() && jobRunning(result.job)) drawMaintenance({items:[],job:result.job});
        else {
          if (valid()) maintenanceBusy=false;
          await refreshMaintenance();
        }
      } catch (error) {
        submitted.sending=false;
        if (watchingJob!==submitted) return;
        const rejected=error.status>=400 && error.status<500;
        if (rejected) {
          submitted.notice=reasons[error.message] || reasons.unavailable;
          submitted.rejected=true;
        }
        if (!valid()) return void refreshMaintenance();
        if (rejected) {
          watchingJob=null;
          maintenanceError(error);
        } else {
          holdMaintenanceActions();
          message(maint('status'),pendingJobNote(),true);
          pollWhenVisible(refreshMaintenance, 2000);
        }
      } finally { if (valid()) maintenanceBusy=false; }
    };
    maint('cancel').onclick=()=>dialog.close();
    dialog.showModal();
  } catch (error) { if (valid()) maintenanceError(error); }
  finally { if (valid()) maintenanceBusy=false; }
}
