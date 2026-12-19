/* HTTPS member and Key controls share the existing Ops modal and request flow. */
const expandedMembers = new Set();
const memberCollator = new Intl.Collator(deckLocale.tag);
let searchFrame;
const memberKeyDirectory = new Map();
let directoryScope = '';
let directorySequence = 0;
let directoryPromise = null;
let directoryError = '';

function memberDisplayName(member) {
  return String(member?.alias || member?.identity || '').trim().toLocaleUpperCase();
}

function clearSensitiveMemberData() {
  if (managementAccessBlocked) {
    lastMarkup.delete(document.getElementById('peerMembers'));
    clearKeyDirectory();
  }
}

function memberScope() {
  if (!httpsAccess || managementAccessBlocked || !lastPayload ||
      lastPayload.role !== (scopedAdmin ? 'pool-admin' : 'full-admin')) return null;
  const pools = (lastPayload.cliproxyStacks || []).filter(stack =>
    poolDefinitions[stack.publicSlug]?.id === String(stack.id) &&
    (!scopedAdmin || stack.publicSlug === scopedPoolSlug));
  if (!pools.length || (scopedAdmin && (pools.length !== 1 || lastPayload.scope?.pool !== scopedPoolId))) return null;
  return {pools, context: `${managementAccessEpoch}:${apiBase}:${lastPayload.role}:${pools.map(stack => stack.id).sort().join(',')}`};
}

function availableKeyPools() {
  const scope = memberScope();
  if (!scope || directoryScope !== scope.context) return [];
  return scope.pools.filter(stack => {
    const data = memberKeyDirectory.get(stack.publicSlug);
    return data && !data.error && data.pool === String(stack.id) && deckFeature('keys') && (!deckOptions.standalone || deckPool(stack.id)?.writable);
  });
}

function selectedMemberPool() {
  return scopedAdmin ? scopedPoolSlug : document.getElementById('peerPoolFilter').value;
}

function updateCreateKeyControl() {
  const slug = selectedMemberPool();
  const button = document.getElementById('createCpaKey');
  const canCreate = !deckOptions.standalone || (slug ? poolDefinitions[slug]?.writable :
    Object.values(poolDefinitions).some(pool => pool.writable));
  button.hidden = !deckFeature('keys') || !!deckOptions.demo || !canCreate;
  button.disabled = button.hidden || Boolean(directoryPromise) ||
    !availableKeyPools().some(stack => !slug || stack.publicSlug === slug);
}

function clearKeyDirectory() {
  cancelAnimationFrame(searchFrame);
  directorySequence += 1;
  memberKeyDirectory.clear();
  directoryScope = '';
  directoryPromise = null;
  directoryError = '';
  setRefreshBusy('members',false);
  expandedMembers.clear();
  updateCreateKeyControl();
}

function safeMember(value) {
  if (!/^member-[a-f0-9]{32}$/.test(value?.memberId || '') ||
      typeof value.alias !== 'string' || typeof value.fullname !== 'string') return null;
  return {memberId:value.memberId, alias:value.alias, fullname:value.fullname, generatedName:value.generatedName === true,
    version:Number.isInteger(value.version) ? value.version : null, canEditMember:value.canEditMember === true};
}

function safeMemberKey(value) {
  if (!/^[a-f0-9]{18}$/.test(value?.id || '')) return null;
  return {id:value.id, memberId:/^member-[a-f0-9]{32}$/.test(value.memberId || '') ? value.memberId : '',
    alias:typeof value.alias === 'string' ? value.alias : '',
    fullname:typeof value.fullname === 'string' ? value.fullname : '',
    label:typeof value.label === 'string' ? value.label : '',
    maskedKey:typeof value.maskedKey === 'string' ? value.maskedKey : '—',
    usage24h:value.usage24h, usage72h:value.usage72h};
}

async function loadKeyDirectory(force = false) {
  const scope = memberScope();
  if (!scope) { clearKeyDirectory(); return; }
  if (directoryScope !== scope.context) {
    clearKeyDirectory();
    directoryScope = scope.context;
  }
  if (!force && directoryPromise) return directoryPromise;
  if (!force && scope.pools.every(stack => memberKeyDirectory.has(stack.publicSlug) && !memberKeyDirectory.get(stack.publicSlug).error)) return;
  const sequence = ++directorySequence;
  const refreshedAt = force ? lastPayload.generatedAt : null;
  directoryError = '';
  const promise = (async () => {
    const values = await Promise.all(scope.pools.map(async stack => {
      try {
        const response = await fetchWithTimeout(`${apiBase}/keys?pool=${encodeURIComponent(stack.id)}`, {cache:'no-store'}, 10000);
        const data = response.data;
        if (!response.ok || data?.ok !== true || !Array.isArray(data.keys) || !Array.isArray(data.members) ||
            (data.pool !== undefined && String(data.pool) !== String(stack.id))) throw new Error(deckT("Key 数据暂不可读取"));
        return {slug:stack.publicSlug, pool:String(stack.id), refreshedAt,
          keys:data.keys.map(safeMemberKey).filter(Boolean), members:data.members.map(safeMember).filter(Boolean), error:''};
      } catch {
        return {slug:stack.publicSlug, pool:String(stack.id), keys:[], members:[], error:deckT("Key 数据暂不可读取")};
      }
    }));
    if (sequence !== directorySequence || scope.context !== memberScope()?.context) return;
    for (const value of values) {
      memberKeyDirectory.set(value.slug, value);
      if (force) keyLimitsByPool.delete(value.pool);
    }
    directoryError = values.filter(value => value.error).map(value => poolDefinitions[value.slug].name).join(deckT("、"));
  })();
  directoryPromise = promise;
  setRefreshBusy('members',true);
  updateCreateKeyControl();
  try { await promise; } finally {
    if (sequence === directorySequence) {
      directoryPromise = null;
      setRefreshBusy('members',false);
      renderMembers();
    }
  }
}

window.activateMembers = function () {
  if (!memberScope()) return;
  void loadKeyDirectory();
  renderPendingKeyOperations();
  renderMembers(false);
};

window.refreshMemberUsage = function () {
  const panel = document.querySelector('[data-workspace-section="members"]');
  if (panel && !panel.hidden) renderMembers(false);
};

window.invalidateKeyDirectory = function () {
  if (memberScope()) void loadKeyDirectory(true);
};

window.returnToMembers = function () {
  closeModal();
  document.querySelector('[data-workspace-view="members"]')?.click();
  void loadKeyDirectory(true);
};

function memberInventory() {
  const groups = new Map();
  const obtain = (identifier, fields) => {
    if (!groups.has(identifier)) groups.set(identifier, {memberId:fields.memberId || '', alias:fields.alias || fields.identity || '',
      fullname:fields.fullname || '', canEditMember:false, selectable:false, keys:[]});
    return groups.get(identifier);
  };
  const stacks = memberScope()?.pools || [];
  for (const [slug, data] of memberKeyDirectory) {
    if (scopedAdmin && slug !== scopedPoolSlug) continue;
    const stack = stacks.find(value =>
      value.publicSlug === slug && String(value.id) === String(data.pool));
    // A manual directory refresh already contains both windows. Wait for a newer status.
    const usage = data.refreshedAt === lastPayload.generatedAt ? null : stack?.keyUsage;
    const usageUnavailable = usage?.available === false || usage?.ok === false;
    const currentUsage = new Map((Array.isArray(usage?.items) ? usage.items : []).map(row =>
      [row.keyId || row.id,row]));
    for (const member of data.members) Object.assign(obtain(member.memberId, member), member, {selectable:true});
    for (const key of data.keys) {
      const identifier = key.memberId || `legacy-key-${slug}-${key.id}`;
      const current = currentUsage.get(key.id);
      const windows = usageUnavailable
        ? {usage24h:{hours:24,available:false,requests:null},usage72h:{hours:72,available:false,requests:null}}
        : current ? {usage24h:usageWindow(current,'usage24h',24),usage72h:usageWindow(current,'usage72h',72)} : {};
      obtain(identifier, key).keys.push({...key,...windows,slug,pool:data.pool});
    }
  }
  return groups;
}

function memberKeyRows(member, keys) {
  const slugs = [...new Set(keys.map(key => key.slug))];
  return slugs.map(slug => {
    const pool = poolDefinitions[slug];
    const values = keys.filter(key => key.slug === slug);
    const usage = !deckOptions.standalone || pool.ledger !== false;
    const limits = !deckOptions.standalone || pool.billing !== false;
    const writable = deckFeature('keys') && (!deckOptions.standalone || pool.writable);
    const actions = limits || writable;
    const columns = ['API Key', ...(usage ? [deckT("近 24h 用量"), deckT("近 72h 用量")] : []),
      ...(limits ? [deckT("使用限制")] : []), ...(actions ? [deckT("操作")] : [])];
    const create = writable && member.selectable ? `<button class="icon-btn" type="button" data-member-key-create="${escapeHtml(member.memberId)}"
      data-member-pool="${pool.id}" title="${deckT("新建 {0} CPA Key", escapeHtml(pool.name))}" aria-label="${deckT("新建 {0} CPA Key", escapeHtml(pool.name))}">${controlIcon('plus')}</button>` : '';
    return `<div class="member-key-pool" data-member-key-pool="${slug}">
      <div class="member-key-pool-head"><strong>${escapeHtml(pool.name)}</strong><span>${deckT("{0} 把 Key", values.length)}</span>${create}</div>
      <div class="member-key-rows${usage ? '' : ' no-usage'}${limits ? '' : ' no-limits'}${actions ? '' : ' no-actions'}" role="table" aria-label="${escapeHtml(pool.name)} CPA Key">
      <div class="member-key-column-head" role="row">${columns.map(title=>`<span role="columnheader">${title}</span>`).join('')}</div>
      ${values.map(key => `<div class="member-key-row" role="row" data-member-key="${escapeHtml(key.id)}" data-member-key-scope="${slug}">
        <div class="member-key-value" role="cell" data-field-label="API Key"><code>${escapeHtml(key.maskedKey)}</code></div>
        ${usage ? `<div class="member-key-usage usage-24h" role="cell" data-field-label="${deckT("近 24h 用量")}">${escapeHtml(usageWindowText(usageWindow(key, 'usage24h', 24)))}</div>
        <div class="member-key-usage usage-72h" role="cell" data-field-label="${deckT("近 72h 用量")}">${escapeHtml(usageWindowText(usageWindow(key, 'usage72h', 72)))}</div>` : ''}
        ${limits ? `<div class="member-key-budget" role="cell" data-field-label="${deckT("使用限制")}" data-key-limit-pool="${pool.id}" data-key-limit-cell="${escapeHtml(key.id)}">${renderKeyLimitCell(pool.id,key.id)}</div>` : ''}
        ${actions ? `<div class="member-key-actions" role="cell" data-field-label="${deckT("操作")}">
          ${limits ? `<button class="icon-btn" type="button" data-member-key-budget="${escapeHtml(key.id)}" data-member-pool="${pool.id}"
            title="${deckT("使用限制")}" aria-label="${deckT("使用限制")}">${controlIcon('sliders-horizontal')}</button>` : ''}
          ${writable ? `<button class="icon-btn" type="button" data-member-key-delete="${escapeHtml(key.id)}" data-member-pool="${pool.id}"
            title="${deckT("删除 CPA Key")}" aria-label="${deckT("删除 CPA Key")}">${controlIcon('trash-2')}</button>` : ''}
        </div>` : ''}</div>`).join('')}</div></div>`;
  }).join('');
}

function loadVisibleBudgets(root) {
  for (const cell of root.querySelectorAll('details[open] [data-key-limit-pool]')) {
    const pool = cell.dataset.keyLimitPool;
    if (deckOptions.standalone && deckPool(pool)?.billing === false) continue;
    if (!keyLimitsByPool.has(pool)) void loadKeyLimits(pool);
  }
}

function renderMembers(updateWorkspace = true) {
  updateCreateKeyControl();
  const target = document.getElementById('peerMembers');
  if (!target || !memberScope()) return;
  target.querySelectorAll('details.member-person').forEach(member => {
    if (member.open) expandedMembers.add(member.dataset.memberRow);
    else expandedMembers.delete(member.dataset.memberRow);
  });
  const search = (document.getElementById('peerSearch')?.value || '').trim().toLocaleLowerCase();
  const pool = selectedMemberPool();
  const inventory = memberInventory();
  const shown = [...inventory.entries()].map(([identifier, member]) => {
    const keys = member.keys.filter(key => !pool || key.slug === pool);
    const text = [member.alias,memberFullname(member),...keys.flatMap(key=>[key.maskedKey,poolDefinitions[key.slug].name])]
      .join(' ').toLocaleLowerCase();
    const hasMembership = !pool && member.selectable;
    return {identifier, member, keys, visible:(!search || text.includes(search)) &&
      (hasMembership || keys.length > 0)};
  }).filter(row => row.visible).sort((a,b) => memberCollator.compare(a.member.alias,b.member.alias));
  const duplicates = new Map();
  inventory.forEach(member => {
    const label = `${member.alias}\0${member.fullname}`;
    duplicates.set(label,(duplicates.get(label)||0)+1);
  });
  const deferDetails = shown.length > 40 || shown.some(row => row.keys.length > 40);
  const markup = shown.map(({identifier,member,keys}) => {
    const lazy = deferDetails && !expandedMembers.has(identifier);
    const editable = deckFeature('members') && member.memberId && member.canEditMember === true;
    const duplicate = duplicates.get(`${member.alias}\0${member.fullname}`) > 1;
    return `<details class="member-person" data-member-row="${escapeHtml(identifier)}"${expandedMembers.has(identifier) ? ' open' : ''}>
      <summary class="member-person-head">
        <span class="member-toggle-icon" aria-hidden="true">${controlIcon('chevron-down')}</span>
        <div class="member-person-identity"><strong>${escapeHtml(memberDisplayName(member))}${duplicate ? `<small class="member-disambiguator">${escapeHtml(identifier.slice(-6))}</small>` : ''}</strong>
          ${member.fullname ? `<span class="member-person-note">${escapeHtml(memberFullname(member))}</span>` : ''}
        </div>
        <span class="member-head-actions">
        ${editable ? `<button class="icon-btn" type="button" data-member-edit="${escapeHtml(member.memberId)}"
          title="${deckT("修改成员资料")}" aria-label="${deckT("修改成员资料")}">${controlIcon('pencil')}</button>` : ''}
        </span>
      </summary>
      <div class="member-inventory">
        <section class="member-cpa-section member-access-panel" aria-label="CPA Key"${lazy ? ' data-load-keys' : ''}>
          ${lazy ? '' : memberKeyRows(member,keys) || `<p class="member-section-empty">${deckT("当前范围没有 CPA Key")}</p>`}
        </section>
      </div>
    </details>`;
  }).join('');
  const warning = directoryError ? `<p class="form-feedback warn" role="status">${deckT("{0} 的 Key 暂不可读取", escapeHtml(directoryError))}<button class="icon-btn" data-member-directory-refresh type="button" title="${deckT("重试读取 Key")}" aria-label="${deckT("重试读取 Key")}">${controlIcon('refresh-cw')}</button></p>` : '';
  const contents = warning + (markup || `<p class="operations-empty member-empty" role="status">${directoryPromise ? deckT("正在读取成员与 Key…") : deckT("没有符合条件的成员或 Key。")}</p>`);
  setMarkup(target, contents);
  if (expandedMembers.size) loadVisibleBudgets(target);
  const status = deckT("{0} 位成员 · {1} 把 Key", shown.length, shown.reduce((count,row)=>count+row.keys.length,0));
  if (document.getElementById('peerStatus').textContent !== status) document.getElementById('peerStatus').textContent = status;
  if (updateWorkspace !== false) window.workspaceUpdate?.();
}

async function openHttpsMember(member) {
  const scope = memberScope();
  if (!scope || modalMutationPending || !member?.memberId) return;
  const pool = scope.pools.find(item =>
    memberKeyDirectory.get(item.publicSlug)?.members.some(candidate => candidate.memberId === member.memberId)) ||
    scope.pools.find(item => String(item.id) === currentKeyPool);
  if (!pool) return;
  const poolId = String(pool.id);
  const request = ++keyRequestId;
  try {
    const response = await fetchWithTimeout(`${apiBase}/keys?pool=${encodeURIComponent(poolId)}`,
      {cache:'no-store'}, 10000);
    if (request !== keyRequestId || modalMutationPending || scope.context !== memberScope()?.context) return;
    if (!response.ok || response.data?.ok !== true || !Array.isArray(response.data.members) ||
        (response.data.pool !== undefined && String(response.data.pool) !== poolId)) throw new Error(deckT("成员读取失败"));
    const current = safeMember(response.data.members.find(item => item.memberId === member.memberId));
    if (!current?.canEditMember || !Number.isInteger(current.version)) throw new Error(deckT("成员授权已变化"));
    openModal(deckT("修改成员资料"), current.alias.toLocaleUpperCase(),
      `<form id="httpsMemberForm" class="member-edit-form" data-pool="${escapeHtml(poolId)}"
        data-member="${escapeHtml(current.memberId)}" data-version="${current.version}">
        <label><span>${aliasLabel()}</span><input name="alias" class="fullname-alias-input" value="${escapeHtml(current.alias.toLocaleUpperCase())}" maxlength="48" required autocomplete="off"></label>
        <label><span>${deckT("姓名（仅管理端）")}</span><input name="fullname" value="${escapeHtml(current.generatedName ? '' : current.fullname)}" placeholder="${deckT("未命名")}" maxlength="${deckOptions.standalone ? 48 : 160}"${current.generatedName ? '' : ' required'} autocomplete="off"></label>
        <button class="btn btn-primary" type="submit">${controlContent('save', deckT("保存成员资料"))}</button>
        <p class="form-feedback" data-https-member-feedback role="status"></p>
      </form>`);
    if (current.generatedName) document.getElementById('httpsMemberForm').defaultFullname = current.fullname;
  } catch {
    if (request !== keyRequestId || modalMutationPending || managementAccessBlocked) return;
    openModal(deckT("成员资料暂不可编辑"), '', `<p class="form-feedback warn">${deckT("成员资料或权限已变化，请刷新后再试。")}</p>`);
  }
}

async function updateHttpsMember(form) {
  const scope = memberScope();
  if (!scope || modalMutationPending ||
      !scope.pools.some(pool => String(pool.id) === form.dataset.pool)) return;
  const feedback = form.querySelector('[data-https-member-feedback]');
  const payload = {
    pool:form.dataset.pool,
    memberId:form.dataset.member,
    alias:form.elements.alias.value.trim().toLocaleLowerCase(),
    fullname:form.elements.fullname.value.trim() || form.defaultFullname,
    expectedVersion:Number(form.dataset.version),
  };
  if (!payload.alias || !payload.fullname || !Number.isInteger(payload.expectedVersion)) return;
  const body = JSON.stringify(payload);
  if (form.dataset.submitted && form.dataset.submitted !== body) {
    feedback.textContent = deckT("请先核对上一次保存结果，再重新打开成员资料。");
    return;
  }
  form.dataset.submitted = body;
  form.dataset.requestId ||= newRequestId();
  modalMutationPending = true;
  els.modalClose.disabled = true;
  const controls = [...form.querySelectorAll('input,button')];
  controls.forEach(control => { control.disabled = true; });
  feedback.textContent = deckT("正在保存…");
  try {
    const response = await fetchWithTimeout(`${apiBase}/members/update`, {
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({...payload, requestId:form.dataset.requestId}),
    }, 15000);
    if (!response.ok || response.data?.ok !== true) throw new Error(
      response.data?.error || deckT("保存未完成，请重新核对成员资料。"));
    openModal(deckT("成员资料已保存"), '', `<p class="form-feedback ok">${deckT("已更新成员资料。")}</p>`);
    void loadKeyDirectory(true);
  } catch (error) {
    feedback.textContent = error.message || deckT("保存结果待确认，可以继续核对同一次请求。");
  } finally {
    controls.forEach(control => { control.disabled = false; });
    modalMutationPending = false;
    els.modalClose.disabled = false;
  }
}

function openMemberKeyCreate(slug, memberId = '') {
  if (modalMutationPending || directoryPromise) return;
  const pools = availableKeyPools();
  if (!slug && !scopedAdmin && pools.length) {
    currentKeyPool = null;
    renderKeyManager(null);
    return;
  }
  const stack = pools.find(item => item.publicSlug === slug);
  if (stack) void openKeyManager(stack.id, {memberId});
}

document.getElementById('createCpaKey').addEventListener('click', () => openMemberKeyCreate(selectedMemberPool()));
document.getElementById('peerSearch')?.addEventListener('input', () => {
  cancelAnimationFrame(searchFrame);
  searchFrame = requestAnimationFrame(() => {
    if (workspaceView === 'members' && !managementAccessBlocked) renderMembers(false);
  });
});
document.getElementById('peerPoolFilter')?.addEventListener('change', () => {
  renderPendingKeyOperations();
  renderMembers(false);
});
updateControl(document.getElementById('createCpaKey'),'key-round',deckT("新建 CPA Key"));

document.addEventListener('click', event => {
  if (event.target.closest('[data-member-directory-refresh]')) {
    event.preventDefault();
    void loadKeyDirectory(true);
    return;
  }
  const keyAction = event.target.closest('[data-member-key-create],[data-member-key-budget],[data-member-key-delete]');
  if (keyAction) {
    event.preventDefault();
    if (modalMutationPending || !memberScope()) return;
    const slug = poolSlugById[keyAction.dataset.memberPool];
    const pool = poolDefinitions[slug];
    if (!pool || (scopedAdmin && slug !== scopedPoolSlug)) return;
    if (keyAction.hasAttribute('data-member-key-create')) {
      const member = memberInventory().get(keyAction.dataset.memberKeyCreate);
      if (member?.selectable) void openMemberKeyCreate(slug,member.memberId);
      return;
    }
    const keyId = keyAction.dataset.memberKeyBudget || keyAction.dataset.memberKeyDelete;
    if (!memberKeyDirectory.get(slug)?.keys.some(key => key.id === keyId)) return;
    currentKeyPool = pool.id;
    if (keyAction.hasAttribute('data-member-key-budget')) void openBudgetEditor(pool.id,keyId);
    else void deleteKey(keyId);
    return;
  }
  const editMember = event.target.closest('[data-member-edit]');
  if (editMember) {
    event.preventDefault();
    const member = memberInventory().get(editMember.dataset.memberEdit);
    if (member?.memberId && member.canEditMember === true) void openHttpsMember(member);
  }
});
document.addEventListener('toggle', event => {
  const member = event.target;
  if (!member.matches?.('#peerMembers details.member-person')) return;
  if (member.open) {
    expandedMembers.add(member.dataset.memberRow);
    const section = member.querySelector('[data-load-keys]');
    if (section && memberScope()?.context === directoryScope) {
      const row = memberInventory().get(member.dataset.memberRow);
      if (!row) return;
      const slug = selectedMemberPool();
      const keys = row.keys.filter(key => !slug || key.slug === slug);
      setMarkup(section, memberKeyRows(row,keys) || `<p class="member-section-empty">${deckT("当前范围没有 CPA Key")}</p>`);
      section.removeAttribute('data-load-keys');
    }
    loadVisibleBudgets(member);
  } else expandedMembers.delete(member.dataset.memberRow);
}, true);
document.addEventListener('submit', event => {
  if (event.target.id !== 'httpsMemberForm') return;
  event.preventDefault();
  void updateHttpsMember(event.target);
});
