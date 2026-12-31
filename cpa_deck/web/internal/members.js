/* HTTPS member and Key controls share the existing Ops modal and request flow. */
const expandedMembers = new Set();
let showInactive = false;
const deferredLimitChecks = new Set();
// Cached HTML and the main script can come from the previous release.
// In that case show the full searchable list and load keys on expansion.
const memberRange = typeof directoryPage === 'function' ? document.getElementById('memberRange') : null;
let searchFrame;
const memberKeyDirectory = new Map();
let directoryScope = '';
const directoryReads = new Map();
let directoryPromise = null;

function clearSensitiveMemberData() {
  if (managementAccessBlocked) {
    lastMarkup.delete(document.getElementById('peerMembers'));
    clearKeyDirectory();
  }
}

function memberScope() {
  if (!httpsAccess || managementAccessBlocked || !lastPayload ||
      lastPayload.role !== (scopedAdmin ? 'pool-admin' : 'full-admin')) return null;
  const slug = selectedMemberPool();
  if (!slug) return null;
  const pools = (lastPayload.cliproxyStacks || []).filter(stack =>
    poolDefinitions[stack.publicSlug]?.id === String(stack.id) &&
    stack.publicSlug === slug);
  if (pools.length !== 1 || (scopedAdmin && lastPayload.scope?.pool !== scopedPoolId)) return null;
  return {pools, context: `${managementAccessEpoch}:${apiBase}:${lastPayload.role}:${slug}:${pools[0].id}`};
}

function availableKeyPools(scope = memberScope()) {
  if (!scope || directoryScope !== scope.context) return [];
  return scope.pools.filter(stack => {
    const data = memberKeyDirectory.get(stack.publicSlug);
    return data && !directoryReads.has(stack.publicSlug) && !data.error && !data.stale && data.pool === String(stack.id) && mayIssueKey(stack.id) &&
      !data.writePending && (!deckOptions.standalone || keyWritesReady(data));
  });
}

function selectedMemberPool() {
  return scopedAdmin ? scopedPoolSlug : poolSlugById[workspacePool] || '';
}

function updateCreateKeyControl(scope) {
  const slug = selectedMemberPool();
  const button = document.getElementById('createCpaKey');
  const pool = poolDefinitions[slug];
  const canCreate = pool && (!deckOptions.standalone || pool.writable);
  templateButton.hidden = !pool || typeof canSetTemplate !== 'function' || !canSetTemplate(pool.id);
  templateButton.dataset.pool = templateButton.hidden ? '' : pool.id;
  templateButton.disabled = templateButton.hidden || memberKeyDirectory.get(slug)?.writePending === true;
  button.hidden = !deckAllows('issue') || !deckFeature('keys') || !!deckOptions.demo || !canCreate;
  button.disabled = button.hidden || !availableKeyPools(scope).some(stack => stack.publicSlug === slug);
  if (typeof window !== 'undefined') window.updateBatchLimits?.(scope);
}

function clearKeyDirectory() {
  cancelAnimationFrame(searchFrame);
  directoryReads.clear();
  for (const {pool} of memberKeyDirectory.values()) {
    keyLimitsRequests.delete(pool);
    keyLimitsByPool.delete(pool);
  }
  memberKeyDirectory.clear();
  directoryScope = '';
  directoryPromise = null;
  setRefreshBusy('members',false);
  expandedMembers.clear();
  showInactive = false;
  deferredLimitChecks.clear();
  if (memberRange) {
    directoryPage([],memberRange);
    delete memberRange.dataset.pool;
  }
  updateCreateKeyControl();
}

const validMemberId = id => typeof id === 'string' && /^member-[a-f0-9]{32}$/.test(id);
function safeMember(value) {
  if (!validMemberId(value?.memberId) || typeof value.alias !== 'string' || typeof value.fullname !== 'string' ||
      !Number.isSafeInteger(value.version) || value.version < 1 ||
      (value.linkRequired !== undefined && typeof value.linkRequired !== 'boolean') ||
      (value.generatedName !== undefined && typeof value.generatedName !== 'boolean')) return null;
  return {memberId:value.memberId, alias:value.alias, fullname:value.fullname, generatedName:value.generatedName === true,
    linkRequired:value.linkRequired === true, unlinked:value.unlinked === true,
    inactiveSince:Number.isSafeInteger(value.inactiveSince) && value.inactiveSince > 0 ? value.inactiveSince : null,
    version:value.version, canEditMember:value.canEditMember === true};
}

function currentMembers(values) {
  // Never take a name from one row and an edit grant from another.
  const members = new Map();
  for (const value of values) {
    const member = safeMember(value);
    if (!member || members.has(member.memberId)) throw new Error(deckT("成员资料或权限已变化，请刷新后再试。"));
    members.set(member.memberId,member);
  }
  return members;
}

function safeMemberKey(value) {
  if (typeof value?.id !== 'string' || !/^[a-f0-9]{18}$/.test(value.id) ||
      (value.memberId != null && value.memberId !== '' && !validMemberId(value.memberId)) ||
      (value.generatedName !== undefined && typeof value.generatedName !== 'boolean')) return null;
  return {id:value.id, memberId:value.memberId || '',
    memberVersion:Number.isInteger(value.memberVersion) ? value.memberVersion : null,
    generatedName:value.generatedName === true, unlinked:value.unlinked === true || !value.memberId,
    canLinkMember:value.canLinkMember === true,
    alias:typeof value.alias === 'string' ? value.alias : '',
    fullname:typeof value.fullname === 'string' ? value.fullname : '',
    label:typeof value.label === 'string' ? value.label : '',
    maskedKey:typeof value.maskedKey === 'string' ? value.maskedKey : '—',
    usage24h:value.usage24h, usage72h:value.usage72h};
}

function currentMemberKeys(values) {
  const keys = values.map(safeMemberKey);
  if (keys.some(key => !key) || new Set(keys.map(key => key.id)).size !== keys.length) {
    throw new Error(deckT("Key 数据暂不可读取"));
  }
  const hints = duplicateHints(keys, key => key.maskedKey, (key, n) => key.id.slice(-n));
  for (const [key, hint] of hints) key.maskedKey += ' · ' + hint;
  return keys;
}

function memberRevision(source, rows) {
  if (deckOptions.standalone) return source.memberRevision || '';
  // Managed status already carries these fields, in usage order. Changing
  // traffic alone must not invalidate the member or limits cache.
  if (source.apiKeysAvailable === false || !Array.isArray(rows)) return '';
  const identities = rows.map(k => [k.id,k.memberId,k.memberVersion,k.alias,k.fullname]);
  identities.sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0);
  return JSON.stringify(identities);
}

async function readDirectoryEntry(stack, observed) {
  const slug = stack.publicSlug, pool = String(stack.id);
  const revision = statusRevision;
  const signals = {retained:stack.retainedRevision,pending:stack.writePending};
  try {
    const local = deckOptions.managed && !scopedAdmin;
    const url = `${apiBase}/keys?pool=${encodeURIComponent(pool)}${local ? '&view=directory' : ''}`;
    const response = await fetchWithTimeout(url, {cache:'no-store'}, 10000);
    const data = response.data;
    if (!response.ok || data?.ok !== true || !Array.isArray(data.keys) || !Array.isArray(data.members) ||
        (data.pool !== undefined && String(data.pool) !== pool)) throw new Error(deckT("Key 数据暂不可读取"));
    const keys = currentMemberKeys(data.keys);
    let members = data.members;
    if (local && data.view !== 'directory') {
      // Older managed hosts return the whole site, including other pools' profiles.
      const linked = new Set(keys.map(key => key.memberId));
      members = members.filter(member => linked.has(member?.memberId));
    }
    const profiles = currentMembers(members);
    for (const key of keys) {
      const profile = profiles.get(key.memberId);
      if (profile && profile.generatedName !== key.generatedName) throw new Error(deckT("成员读取失败"));
    }
    return {slug,pool,revision,observed,...signals,membersVersion:memberRevision(data,data.keys),
      configVersion:data.configVersion,templateVersion:data.templateVersion,writePending:data.writePending === true,
      observedCount:stack.apiKeyCount,keys,members:[...profiles.values()],error:''};
  } catch {
    return {slug,pool,revision,observed,...signals,keys:[],members:[],error:deckT("Key 数据暂不可读取")};
  }
}

function directoryBlocked(stack, data) {
  if (!data || data.error || data.stale) return false;
  if (data.writePending) return true;
  const pool = deckOptions.standalone && deckPool(stack.id);
  return (pool?.writable || pool?.limits) && !keyWritesReady(data);
}

async function loadKeyDirectory(force = false, passive = false, onlyPool = '', retry = false, editedMember = '') {
  const scope = memberScope();
  if (!scope) { clearKeyDirectory(); return; }
  if (directoryScope !== scope.context) {
    clearKeyDirectory();
    directoryScope = scope.context;
  }
  // Use the existing status tick to notice native-panel changes. Never poll
  // each pool's key endpoint, including when its last read failed.
  const rechecks = new Set(), observations = new Map();
  const targets = scope.pools.filter(stack => {
    const data = memberKeyDirectory.get(stack.publicSlug);
    if (onlyPool && String(stack.id) !== onlyPool) return false;
    if (retry && (!data || directoryReads.has(stack.publicSlug) ||
        !(data.error || data.stale || directoryBlocked(stack,data)))) return false;
    if (force) return true;
    if (data && data.revision !== statusRevision && (stack.apiKeysAvailable === false || stack.unavailable)) {
      // Preserve the last known membership, but do not act on an offline
      // directory. A successful status read triggers one targeted recovery.
      data.stale = true;
      return false;
    }
    if (directoryReads.has(stack.publicSlug)) return false;
    if (!data) return true;
    const observed = memberRevision(stack,stack.keyDirectory);
    observations.set(stack,observed);
    if (data.stale && observed) return true;
    if (data.revision !== statusRevision) {
      if (data.retained !== stack.retainedRevision) return true;
      // React once per hold transition. A status snapshot can be older
      // than the directory, so it may trigger a read but never clear a hold.
      if (typeof stack.writePending === 'boolean') {
        if (data.writePending !== stack.writePending &&
            (data.pending !== stack.writePending || (data.writePending && !data.rechecked))) {
          rechecks.add(stack.publicSlug);
          return true;
        }
        data.pending = stack.writePending;
      }
    }
    if (data.error) return !passive || Boolean(observed && data.observed !== observed);
    if (observed && data.observed !== observed) {
      if (data.membersVersion !== observed) return true;
      data.observed = observed;
      data.rechecked = false;
    }
    if (deckOptions.standalone && observed && data.membersVersion && data.membersVersion !== observed &&
        data.revision !== statusRevision && (!passive || !data.rechecked)) {
      // The keys endpoint may briefly lose its ETag between two identical
      // status reads. Reconcile this discrepancy once, not on every tick.
      rechecks.add(stack.publicSlug);
      return true;
    }
    if (!Number.isInteger(stack.apiKeyCount) || data.observedCount === stack.apiKeyCount) return false;
    if (data.keys.length !== stack.apiKeyCount) return true;
    data.observedCount = stack.apiKeyCount;
    return false;
  });
  if (!targets.length) return onlyPool ? directoryReads.get(poolSlugById[onlyPool]) : directoryPromise;
  for (const stack of targets) {
    const observed = observations.get(stack) ?? memberRevision(stack,stack.keyDirectory);
    const request = readDirectoryEntry(stack, observed).then(value => {
      if (directoryReads.get(value.slug) !== request) return;
      directoryReads.delete(value.slug);
      if (scope.context !== memberScope()?.context) return;
      if (memberKeyDirectory.has(value.slug)) {
        keyLimitsRequests.delete(value.pool);
        keyLimitsByPool.delete(value.pool);
      }
      value.rechecked = rechecks.has(value.slug);
      memberKeyDirectory.set(value.slug, value);
      // A status response can overtake this read. Reconcile just this pool
      // against the newest revision before making its controls available.
      if (value.revision !== statusRevision) void loadKeyDirectory(false, true, value.pool);
    });
    directoryReads.set(stack.publicSlug, request);
  }
  const promise = Promise.all(directoryReads.values()).finally(() => {
    if (directoryPromise === promise) {
      directoryPromise = null;
      renderMembers();
    }
  });
  directoryPromise = promise;
  updateDirectoryControls(scope);
  return onlyPool && !editedMember ? directoryReads.get(poolSlugById[onlyPool]) : promise;
}

function updateDirectoryControls(scope) {
  const slug = selectedMemberPool();
  setRefreshBusy('members', slug ? directoryReads.has(slug) : directoryReads.size > 0);
  updateCreateKeyControl(scope);
}

function refreshSelectedDirectory(retry = false) {
  const selected = selectedMemberPool();
  if (selected && !poolDefinitions[selected]?.id) return;
  return loadKeyDirectory(true, false, selected ? poolDefinitions[selected].id : '', retry);
}

window.activateMembers = function (entering = false) {
  if (!memberScope()) return;
  // A link in another pool can change a delegate's edit grant while the
  // local names and key versions stay the same. Recheck on entry only.
  // Supersede any read from a previous visit. Repeated activations on the
  // same page still share a pending request.
  const recheck = deckOptions.standalone && scopedAdmin && !isPortalOwner &&
    deckAllows('members') && (entering || (memberKeyDirectory.has(scopedPoolSlug) && !directoryReads.has(scopedPoolSlug)));
  void loadKeyDirectory(Boolean(recheck));
  renderPendingKeyOperations();
  renderMembers(false);
  resumeMemberLimits();
};

// Returning to a visible summary or detail is a fresh read intent. Status ticks
// still leave an existing limits snapshot alone. A directory read replaces
// its own cache when it finishes, and editors keep their original version.
function resumeMemberLimits(reason = 'open') {
  if (typeof statusPaused !== 'function' || (reason === 'deferred' && !deferredLimitChecks.size)) return;
  if (statusPaused() || workspaceView !== 'members' || memberScope()?.context !== directoryScope) return;
  const waiting = new Set(deferredLimitChecks);
  deferredLimitChecks.clear();
  loadVisibleBudgets(document.getElementById('peerMembers'), reason, waiting);
}

window.refreshMemberUsage = function () {
  const panel = document.querySelector('[data-workspace-section="members"]');
  if (!panel || panel.hidden) return;
  if (!modalMutationPending && !els.modalBackdrop.classList.contains('open')) void loadKeyDirectory(false, true);
  renderMembers(false);
};
window.refreshMemberUsage.pages = true;

window.invalidateKeyDirectory = function (pool, editedMember = '') {
  if (memberScope()) void loadKeyDirectory(true, false, deckOptions.standalone ? pool : '', false, editedMember);
};

window.refreshLimitDirectory = function (pool) {
  const slug = poolSlugById[pool];
  if (!directoryReads.has(slug)) void loadKeyDirectory(true, false, String(pool));
  return directoryReads.get(slug);
};

window.rememberIssueTemplate = function (pool, previous, version) {
  const slug = poolSlugById[pool];
  if (directoryScope !== memberScope()?.context) return;
  const data = memberKeyDirectory.get(slug);
  // An older directory read could otherwise overwrite the new template.
  if (directoryReads.has(slug) || (data && data.templateVersion !== previous && data.templateVersion !== version)) {
    void loadKeyDirectory(true, false, String(pool));
  } else if (data?.pool === String(pool) && data.templateVersion === previous) {
    data.templateVersion = version;
  }
};

window.holdKeyDirectory = function (pool) {
  const data = memberKeyDirectory.get(poolSlugById[pool]);
  if (data && !data.error && !data.writePending) {
    directoryReads.delete(poolSlugById[pool]);
    data.writePending = true;
    data.pending = true;
    if (memberScope()) renderMembers(false);
    void loadOperations();
  }
};

window.returnToMembers = function () {
  closeModal();
  document.querySelector('[data-workspace-view="members"]')?.click();
  void loadKeyDirectory(true);
};

function memberGroupId(slug, id) {
  // A shared profile has independent keys and retention in each pool.
  return `${slug}:${id}`;
}

function memberInventory(pool = '', scope = memberScope()) {
  const groups = new Map();
  const selected = selectedMemberPool();
  const obtain = (identifier, fields, slug) => {
    if (!groups.has(identifier)) groups.set(identifier, {memberId:fields.memberId || '', alias:fields.alias || fields.identity || '',
      sourcePool:slug, keyId:fields.id,
      fullname:fields.fullname || '', canEditMember:false, selectable:false, keys:[]});
    return groups.get(identifier);
  };
  // Respect pool order even when responses arrive in a different order.
  for (const stack of scope?.pools || []) {
    const slug = stack.publicSlug;
    if (pool && slug !== pool) continue;
    const data = memberKeyDirectory.get(slug);
    if (!data || String(stack.id) !== data.pool) continue;
    // Two accepted status reads can share a timestamp. Keep a fresh manual
    // directory until a new read arrives, then use only that read's windows.
    const fresh = data.revision === statusRevision;
    const usage = stack.keyUsage;
    const usable = !fresh && (!selected || selected === slug) && !stack.unavailable && stack.apiKeysAvailable !== false &&
      usage?.keysAvailable !== false && usage?.available !== false && usage?.ok !== false;
    let currentUsage;
    if (usable && Array.isArray(usage?.items)) {
      currentUsage = new Map();
      for (const row of usage.items) currentUsage.set(row.keyId || row.id,row);
    }
    const idle = usable && stack.memberRevision && stack.memberRevision === data.membersVersion
      ? usage?.idleKey : null;
    const editable = (!selected || selected === slug) && !data.error && !data.stale && !directoryReads.has(slug);
    for (const member of data.members) {
      const group = obtain(memberGroupId(slug,member.memberId), member, slug);
      const canEditMember = editable && member.canEditMember;
      Object.assign(group, member, {selectable:true,canEditMember,editPool:canEditMember ? slug : undefined});
    }
    for (const key of data.keys) {
      const identifier = key.memberId ? memberGroupId(slug,key.memberId) : `legacy-key-${slug}-${key.id}`;
      const current = fresh ? key : currentUsage?.get(key.id) || idle;
      obtain(identifier, key, slug).keys.push({id:key.id, maskedKey:key.maskedKey, unlinked:key.unlinked, slug, pool:data.pool,
        canLinkMember:key.canLinkMember, usage24h:current?.usage24h, usage72h:current?.usage72h});
    }
  }
  return groups;
}

// Scope every row to the selected directory, including unassigned native keys.
function memberRows(pool, scope = memberScope()) {
  const rows = new Map();
  for (const [identifier, member] of memberInventory(pool,scope)) {
    if (!member.keys.length && !(member.inactiveSince && member.selectable)) continue;
    rows.set(identifier,[{identifier,member}]);
  }
  return rows;
}

function memberEditButton({identifier,member}) {
  if (!deckAllows('members') || !deckFeature('members') || !member.memberId || !member.canEditMember) return '';
  return `<button class="icon-btn" type="button" data-member-edit="${escapeHtml(identifier)}"
    title="${deckT("修改成员资料")}" aria-label="${deckT("修改成员资料")}">${controlIcon('pencil')}</button>`;
}

function memberDetails([{identifier,member}]) {
  return member.keys.length ? memberKeyRows(member) : inactiveActions(identifier,member);
}

function inactiveActions(identifier, member) {
  const slug = member.sourcePool, pool = poolDefinitions[slug];
  if (!pool || !member.inactiveSince) return '';
  const data = memberKeyDirectory.get(slug);
  const ready = data && !directoryReads.has(slug) && !data.error && !data.stale && !data.writePending &&
    (!deckOptions.standalone || keyWritesReady(data));
  return `<div class="inactive-member">
    <span>${escapeHtml(pool.name)} · ${deckT("自 {0} 起无有效 Key，满 30 天后自动移除。", fmtShortTs(member.inactiveSince))}</span>
    ${ready && !member.linkRequired && !member.generatedName && !member.unlinked && mayIssueKey(pool.id) && deckAllows('revoke') ? `<button class="btn btn-sm" data-member-key-create="${escapeHtml(member.memberId)}" data-member-pool="${pool.id}">${deckT("重新发放")}</button>` : ''}
    ${ready && deckFeature('members') && deckAllows('deleteMember') ? `<button class="btn btn-sm" data-member-remove="${escapeHtml(identifier)}">${deckT("移除成员")}</button>` : ''}
    </div>`;
}

function confirmMemberRemoval(identifier) {
  const member = memberInventory().get(identifier);
  if (!member?.inactiveSince || member.keys.length || modalMutationPending || !deckAllows('deleteMember')) return;
  const pool = poolDefinitions[member.sourcePool], context = memberScope()?.context;
  if (!context || !pool || context !== directoryScope || memberKeyDirectory.get(member.sourcePool)?.writePending) return;
  openModal(deckT("移除成员"), pool.name, `<p>${escapeHtml(memberDisplayName(member))} · ${escapeHtml(memberFullname(member))}</p>
    <p>${deckT("仅移除本池的成员关系。其他号池和账本不变，时段内的历史用量仍按原公开设置展示。")}</p>
    <button class="btn btn-primary" id="removeInactiveMember">${deckT("确认移除")}</button><p role="status" class="form-feedback"></p>`);
  const confirm = document.getElementById('removeInactiveMember');
  confirm.onclick = async () => {
    if (modalMutationPending || !confirm.isConnected || !deckAllows('deleteMember') || context !== memberScope()?.context) return;
    confirm.disabled = modalMutationPending = els.modalClose.disabled = true;
    let message = deckT("移除结果待核对。请刷新成员列表，勿重复提交。");
    try {
      const response = await fetchWithTimeout(`${apiBase}/members/delete`, {method:'POST',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify({
          pool:String(pool.id), memberId:member.memberId, expectedVersion:member.version,
          inactiveSince:member.inactiveSince, requestId:newRequestId()})},12000);
      if (response.ok && response.data?.ok === true) message = deckT("已移除本池成员。");
      else if ([400,403,409].includes(response.status)) message = deckT("成员资料或权限已变化，请刷新后再试。");
    } catch {} finally {
      modalMutationPending = els.modalClose.disabled = false;
      if (context === memberScope()?.context && confirm.isConnected) {
        confirm.nextElementSibling.textContent = message;
        window.invalidateKeyDirectory(pool.id);
      }
    }
  };
}

function memberKeyRows(member) {
  const slug = member.sourcePool, values = member.keys;
  const pool = poolDefinitions[slug];
  const usage = !deckOptions.standalone || pool.ledger !== false;
  const limits = (deckAllows('limits') || deckAllows('concurrency')) && (deckOptions.standalone ? pool.billing : deckFeature('billing'));
  const directory = memberKeyDirectory.get(slug);
  const stale = directory?.stale || directoryReads.has(slug);
  const writable = !stale && !directory?.writePending && deckFeature('keys') &&
    (!deckOptions.standalone || (pool.writable && keyWritesReady(directory)));
  const lastKey = directory?.keys.length === 1;
  const deleteLabel = lastKey ? deckT("不能删除该池最后一个 API key；请先创建替代 Key。") : deckT("删除 CPA Key");
  const remove = writable && deckAllows('revoke');
  const rotate = values.length === 1 && remove && mayIssueKey(pool.id) && member.selectable && !member.generatedName &&
    keyWritesReady(directory) && validKeyVersion(directory.templateVersion);
  const reviewLinks = !stale && !deckOptions.demo && deckFeature('members') && deckAllows('linkMember') && keyWritesReady(directory);
  const link = reviewLinks && values.some(key=>key.unlinked && key.canLinkMember);
  const editLimits = limits && (!deckOptions.standalone || pool.limits);
  const actions = editLimits || remove || link;
  const reveal = !stale && !directory?.writePending && mayOpenPoolTool(pool.id, 'key');
  const columns = ['API Key', ...(usage ? [deckT("近 24h 用量"), deckT("近 72h 用量")] : []),
    ...(limits ? [deckT("使用限制")] : []), ...(actions ? [deckT("操作")] : [])];
  return `<div class="member-key-pool" data-member-key-pool="${slug}">
    <div class="member-key-pool-head"><strong>${escapeHtml(pool.name)}</strong><span>${deckT("{0} 把 Key", values.length)}</span></div>
    ${values.length > 1 ? `<p class="form-feedback warn">${deckT("此成员已有多把 Key。请逐一核对后保留一把，系统不会自动撤销。")}</p>` : ''}
    ${link ? `<p class="form-feedback">${deckT("此 Key 尚未绑定本池成员，可新建成员并保留原 Key 和账单。")}</p>` : ''}
    ${reviewLinks && values.some(key=>key.unlinked && !key.canLinkMember) ? `<p class="form-feedback warn">${deckT("此 Key 的原有关联需要核对，请联系总管理员。")}</p>` : ''}
    <div class="member-key-rows${usage ? '' : ' no-usage'}${limits ? '' : ' no-limits'}${actions ? '' : ' no-actions'}" role="table" aria-label="${escapeHtml(pool.name)} CPA Key">
    <div class="member-key-column-head" role="row">${columns.map(title=>`<span role="columnheader">${title}</span>`).join('')}</div>
    ${values.map(key => `<div class="member-key-row" role="row" data-member-key="${escapeHtml(key.id)}" data-member-key-scope="${slug}">
      <div class="member-key-value" role="cell" data-field-label="API Key"><code>${escapeHtml(key.maskedKey)}</code>${reveal ?
        `<button class="key-reveal" type="button" data-member-key-reveal="${escapeHtml(key.id)}" data-member-pool="${pool.id}">${deckT("查看完整 Key")}</button>` : ''}</div>
      ${usage ? `<div class="member-key-usage usage-24h" role="cell" data-field-label="${deckT("近 24h 用量")}">${escapeHtml(usageWindowText(usageWindow(key, 'usage24h', 24)))}</div>
      <div class="member-key-usage usage-72h" role="cell" data-field-label="${deckT("近 72h 用量")}">${escapeHtml(usageWindowText(usageWindow(key, 'usage72h', 72)))}</div>` : ''}
      ${limits ? `<div class="member-key-budget" role="cell" data-field-label="${deckT("使用限制")}" data-key-limit-pool="${pool.id}" data-key-limit-cell="${escapeHtml(key.id)}">${renderKeyLimitCell(pool.id,key.id)}</div>` : ''}
      ${actions ? `<div class="member-key-actions" role="cell" data-field-label="${deckT("操作")}"><div class="member-key-controls">
        ${link && key.unlinked && key.canLinkMember ? `<button class="btn btn-sm" type="button" data-member-key-link="${escapeHtml(key.id)}" data-member-pool="${pool.id}">${deckT("绑定成员")}</button>` : ''}
        ${editLimits ? `<button class="icon-btn" type="button" data-member-key-budget="${escapeHtml(key.id)}" data-member-pool="${pool.id}"
          ${stale ? 'disabled' : ''} title="${deckT("使用限制")}" aria-label="${deckT("使用限制")}">${controlIcon('sliders-horizontal')}</button>` : ''}
        ${rotate ? `<button class="icon-btn" type="button" data-member-key-rotate="${escapeHtml(key.id)}" data-member-pool="${pool.id}"
          title="${deckT("轮换 Key")}" aria-label="${deckT("轮换 Key")}">${controlIcon('refresh-cw')}</button>` : ''}
        ${remove ? `<button class="icon-btn" type="button" data-member-key-delete="${escapeHtml(key.id)}" data-member-pool="${pool.id}"
          ${lastKey ? 'disabled' : ''} title="${deleteLabel}" aria-label="${deleteLabel}">${controlIcon('trash-2')}</button>` : ''}
      </div></div>` : ''}</div>`).join('')}</div></div>`;
}

function loadVisibleBudgets(root, reason = 'render', waiting = null) {
  if (workspaceView !== 'members' || statusPaused() || managementAccessBlocked || !root.isConnected) return;
  const editing = els.modalBackdrop.classList.contains('open');
  if (editing && !waiting) return;
  const seen = new Set();
  for (const cell of root.querySelectorAll('details[open] [data-key-limit-pool], [data-member-overview-id]')) {
    const pool = cell.dataset.keyLimitPool;
    if (seen.has(pool)) continue;
    seen.add(pool);
    if (memberKeyDirectory.get(poolSlugById[pool])?.stale || directoryReads.has(poolSlugById[pool])) continue;
    if (deckOptions.standalone && deckPool(pool)?.billing === false) continue;
    const cached = keyLimitsByPool.get(pool);
    const returning = reason === 'return' || waiting?.has(pool);
    const expired = (returning || reason === 'open') && limitsExpired(pool);
    if (cached && !expired && !(returning && cached.error)) continue;
    // An editor and a failed status may overlap. Keep a single pending read
    // until both clear. Starting a new GET consumes it, even on failure.
    if (waiting && (editing || els.syncStatus.classList.contains('bad') || (returning && keyLimitsRequests.has(pool)))) {
      deferredLimitChecks.add(pool);
      continue;
    }
    void loadKeyLimits(pool);
  }
}

function memberLimitSummary(pool, keyId, field) {
  const row = !memberKeyDirectory.get(poolSlugById[pool])?.stale && budgetRecord(pool,keyId);
  if (!row) return '—';
  if (field === 'concurrency') {
    const value = row.concurrencyLimit;
    return validConcurrency(value) ? (value ? fmtNumber(value) : deckT("并发不限")) : '—';
  }
  if (row.policy?.enabled === true) return `${usd(row.policy.amount)} / ${budgetPeriodLabels[row.policy.period] || '—'}`;
  return budgetStateLabels[row.state] || '—';
}

function memberSummary(member, count, fields) {
  const key = count === 1 ? member.keys[0] : null;
  const cell = (type, title, content, data = '') =>
    `<span class="member-stat member-${type}"${data}><small>${escapeHtml(title)}</small><span>${escapeHtml(content)}</span></span>`;
  const mask = key?.maskedKey || (count ? deckT("{0} 把 Key",count) : '—');
  let html = cell('mask','Key',mask);
  if (fields.usage) {
    const usage = key?.usage24h;
    const label = usage?.available === false || usage?.requests == null ? '—'
      : deckT("{0} 请求",fmtNumber(usage.requests)) + ' · ' + fmtUsageMoney(usage);
    html += cell('recent',deckT("近 24h 用量"),label);
  }
  for (const [field, title] of [['limits',deckT("预算上限")],['concurrency',deckT("并发上限")]]) {
    if (!fields[field]) continue;
    const value = key ? memberLimitSummary(key.pool,key.id,field) : '—';
    const attrs = key ? ` data-key-limit-pool="${escapeHtml(key.pool)}" data-member-overview-id="${escapeHtml(key.id)}" data-limit-type="${field}"` : '';
    html += cell(field,title,value,attrs);
  }
  return html;
}

window.updateMemberSummaries = function (pool) {
  for (const cell of document.querySelectorAll('#peerMembers [data-member-overview-id]')) {
    if (cell.dataset.keyLimitPool !== String(pool)) continue;
    const text = memberLimitSummary(pool,cell.dataset.memberOverviewId,cell.dataset.limitType);
    if (cell.lastElementChild.textContent !== text) cell.lastElementChild.textContent = text;
  }
};

function renderMembers(updateWorkspace = true) {
  const scope = memberScope();
  updateDirectoryControls(scope);
  const target = document.getElementById('peerMembers');
  if (!target || !scope) return;
  target.querySelectorAll('details.member-person').forEach(member => {
    if (member.open) expandedMembers.add(member.dataset.memberRow);
    else expandedMembers.delete(member.dataset.memberRow);
  });
  const search = (document.getElementById('peerSearch')?.value || '').normalize('NFKC').trim().toLocaleLowerCase();
  const words = search.split(/\s+/u);
  const pool = selectedMemberPool();
  if (memberRange && memberRange.dataset.pool !== pool) {
    memberRange.dataset.pool = pool;
    memberRange.selectedIndex = 0;
  }
  const visiblePools = pool ? scope.pools.filter(stack => stack.publicSlug === pool) : scope.pools;
  const failed = visiblePools.filter(stack => {
    const data = memberKeyDirectory.get(stack.publicSlug);
    return data?.error || data?.stale;
  });
  const blocked = visiblePools.filter(stack => directoryBlocked(stack,memberKeyDirectory.get(stack.publicSlug)));
  const held = blocked.filter(stack => memberKeyDirectory.get(stack.publicSlug).writePending);
  const unversioned = blocked.filter(stack => !memberKeyDirectory.get(stack.publicSlug).writePending);
  const names = pools => escapeHtml(pools.map(stack => stack.name).join(deckT("、")));
  const directoryError = [
    failed.length ? deckT("{0} 的 Key 暂不可读取", names(failed)) : '',
    held.length ? deckT("{0} 有待核实操作，Key 和限制暂时只读。请联系总管理员。", names(held)) : '',
    unversioned.length ? deckT("{0} 未提供 Key 列表版本，暂时只读。", names(unversioned)) : '',
  ].filter(Boolean).join(' ');
  const rows = memberRows(pool,scope);
  const hints = memberHints(Array.from(rows.values(),parts=>parts[0].member));
  const shown = [];
  let inactive = 0, keyCount = 0;
  for (const [identifier, parts] of rows) {
    const member = parts[0].member;
    const count = parts.reduce((total,part)=>total+part.member.keys.length,0);
    if (!count) {
      inactive++;
      if (!search && !showInactive) continue;
    }
    const hint = hints.get(member);
    if (search && !parts.some(({member:m})=>{
      const text = [m.alias,memberFullname(m),hint,poolDefinitions[m.sourcePool]?.name,
        ...m.keys.map(key=>key.maskedKey)].filter(Boolean).join(' ').normalize('NFKC').toLocaleLowerCase();
      return words.every(word=>text.includes(word));
    })) continue;
    keyCount += count;
    const label = memberDisplayName(member) || deckT("未绑定成员");
    shown.push({identifier,parts,member,count,hint,label});
  }
  shown.sort((a,b) => labelOrder.compare(a.label,b.label));
  const deferDetails = !memberRange || Math.max(shown.length,keyCount) > directoryPageSize;
  const page = memberRange ? directoryPage(shown,memberRange) : {items:shown,controls:''};
  const definition = poolDefinitions[pool];
  const billing = deckOptions.standalone ? definition?.billing : deckFeature('billing');
  const fields = {
    usage: !deckOptions.standalone || definition?.ledger !== false,
    limits: billing && deckAllows('limits'),
    concurrency: billing && deckAllows('concurrency'),
  };
  const columns = 1 + Object.values(fields).filter(Boolean).length;
  target.dataset.columns = String(columns);
  for (const id of expandedMembers) {
    if (!page.items.some(item => item.identifier === id)) expandedMembers.delete(id);
  }
  const markup = page.items.map(({identifier,parts,member,count,hint,label}) => {
    const open = expandedMembers.has(identifier);
    const lazy = !open && count && deferDetails;
    const edit = parts[0];
    const note = member.fullname ? memberFullname(member) : '';
    const info = member.keys.some(key=>key.unlinked) && label !== deckT("未绑定成员") ? deckT("未绑定成员") : hint;
    return `<details class="member-person" name="member-inspector" data-member-row="${escapeHtml(identifier)}"${open ? ' open' : ''}>
      <summary class="member-person-head">
        <span class="member-toggle-icon" aria-hidden="true">${controlIcon('chevron-down')}</span>
        <div class="member-person-identity"><strong>${escapeHtml(label)}${count ? '' : `<small class="history-key">${deckT("无有效 Key")}</small>`}${info ? ` <small class="member-disambiguator">${escapeHtml(info)}</small>` : ''}</strong>
          ${note ? `<span class="member-person-note">${escapeHtml(note)}</span>` : ''}
        </div>
        ${memberSummary(member,count,fields)}
        <span class="member-head-actions">${edit ? memberEditButton(edit) : ''}</span>
      </summary>
      <div class="member-inventory">
        <section class="member-inspector" aria-label="${escapeHtml(label)}">
          <header><strong>${escapeHtml(label)}</strong><button class="btn btn-sm" type="button" data-close-member>${deckT("关闭")}</button></header>
          <div class="member-cpa-section member-access-panel"${lazy ? ' data-load-keys' : ''}>
            ${lazy ? '' : memberDetails(parts)}
          </div>
        </section>
      </div>
    </details>`;
  }).join('');
  const retry = deckT("重试读取 Key");
  const retrying = [...failed,...blocked].every(stack => directoryReads.has(stack.publicSlug));
  const warning = directoryError ? `<p class="member-read-warning" role="status">
    <span>${directoryError}</span>
    <button class="icon-btn" data-member-directory-refresh type="button" title="${retry}" aria-label="${retry}"${retrying ? ' disabled' : ''}>${controlIcon('refresh-cw')}</button>
  </p>` : '';
  const create = document.getElementById('createCpaKey');
  const loading = visiblePools.some(stack => directoryReads.has(stack.publicSlug));
  const empty = loading ? deckT("正在读取成员与 Key…")
    : directoryError ? ''
    : search ? deckT("没有符合条件的成员或 Key。")
    : !create.disabled ? deckT("暂无 Key。点击「新建 CPA Key」发放第一把。")
    : deckOptions.standalone && !deckOptions.demo ? deckT("暂无 Key。当前仅可读取，请在 CPA 中创建。")
    : deckT("当前范围没有 CPA Key");
  const toggle = inactive && !search ? `<button type="button" class="member-retained btn btn-ghost btn-sm" data-show-inactive aria-pressed="${showInactive}">
    ${showInactive ? deckT("收起无有效 Key 的成员") : deckT("显示无有效 Key 的成员（{0}）",fmtNumber(inactive))}</button>` : '';
  const contents = warning + toggle + (markup || (!toggle && empty ? `<p class="operations-empty member-empty" role="status">${empty}</p>` : ''));
  const focused = document.activeElement;
  const restore = target.contains(focused) ? window.rememberFocus?.(focused) : null;
  const opened = expandedMembers.size && target.querySelector('.member-person[open]');
  const scroll = opened && [opened.scrollTop, opened.querySelector('.member-inspector')?.scrollTop];
  setMarkup(target, contents + page.controls);
  if (opened && !opened.isConnected) {
    const next = target.querySelector('.member-person[open]');
    if (next && next.dataset.memberRow === opened.dataset.memberRow) {
      next.scrollTop = scroll[0];
      next.querySelector('.member-inspector').scrollTop = scroll[1] || 0;
    }
  }
  if (restore && document.activeElement === document.body) restore()?.focus({preventScroll:true});
  if (expandedMembers.size || fields.limits || fields.concurrency) loadVisibleBudgets(target);
  const status = loading ? deckT("加载中…")
    : failed.length && failed.length === visiblePools.length ? deckT("成员读取失败")
    : deckT("{0} 位成员 · {1} 把 Key", shown.length, keyCount);
  if (document.getElementById('peerStatus').textContent !== status) document.getElementById('peerStatus').textContent = status;
  if (updateWorkspace !== false) window.workspaceUpdate?.();
}

async function openHttpsMember(member) {
  const scope = memberScope();
  if (!scope || modalMutationPending || !member?.memberId) return;
  const selected = selectedMemberPool();
  const pool = scope.pools.find(item => item.publicSlug === member.editPool && (!selected || item.publicSlug === selected));
  if (!pool) return;
  const poolId = String(pool.id);
  const request = ++keyRequestId;
  const currentView = () => request === keyRequestId && !modalMutationPending &&
    workspaceView === 'members' && selected === selectedMemberPool() && scope.context === memberScope()?.context;
  try {
    const response = await fetchWithTimeout(`${apiBase}/keys?pool=${encodeURIComponent(poolId)}${deckOptions.managed ? '&view=members' : ''}`,
      {cache:'no-store'}, 10000);
    if (!currentView()) return;
    if (!response.ok || response.data?.ok !== true || !Array.isArray(response.data.members) ||
        (response.data.pool !== undefined && String(response.data.pool) !== poolId)) throw new Error(deckT("成员读取失败"));
    const current = currentMembers(response.data.members).get(member.memberId);
    if (!current?.canEditMember || !Number.isInteger(current.version) || current.version < member.version ||
        memberKeyDirectory.get(pool.publicSlug)?.stale) throw new Error(deckT("成员授权已变化"));
    const alias = isPortalOwner && deckOptions.standalone ? deckT("简称（按各池设置公开）") : aliasLabel(poolId);
    const notice = current.linkRequired ? deckT("请填写原姓名和简称。简称不区分大小写，保留原写法。核对后只恢复本池关联。")
      : deckT("修改会同步到此成员关联的所有号池，含停用池。");
    const scopeNote = isPortalOwner ? `<small class="issue-default">${notice}</small>` : '';
    openModal(deckT("修改成员资料"), pool.name + ' · ' + current.alias.toLocaleUpperCase(),
      `<form id="httpsMemberForm" class="member-edit-form" data-pool="${escapeHtml(poolId)}"
        data-member="${escapeHtml(current.memberId)}" data-version="${current.version}">
        ${scopeNote}
        <label><span>${alias}</span><input name="alias" class="fullname-alias-input" value="${escapeHtml(current.linkRequired ? '' : current.alias)}" maxlength="48" required autocomplete="off"></label>
        <label><span>${deckT("姓名（仅管理端）")}</span><input name="fullname" value="${escapeHtml(current.generatedName ? '' : current.fullname)}" placeholder="${deckT("未命名")}" maxlength="${deckOptions.standalone ? 48 : 160}"${current.generatedName && !current.linkRequired ? '' : ' required'} autocomplete="off"></label>
        <button class="btn btn-primary" type="submit">${controlContent('save', deckT("保存成员资料"))}</button>
        <p class="form-feedback" data-https-member-feedback role="status"></p>
      </form>`);
    const form = document.getElementById('httpsMemberForm');
    if (current.generatedName && !current.linkRequired) form.defaultFullname = current.fullname;
    if (deckOptions.standalone) {
      const {alias,fullname,inactiveSince,generatedName,linkRequired} = current;
      form.expectedProfile = {alias,fullname,inactiveSince,generatedName,linkRequired};
    }
  } catch {
    if (!currentView()) return;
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
    alias:form.elements.alias.value.trim(),
    fullname:form.elements.fullname.value.trim() || form.defaultFullname,
    expectedVersion:Number(form.dataset.version),
  };
  if (deckOptions.standalone) {
    if (!form.expectedProfile) {
      feedback.textContent = deckT("成员资料已有更新，请重新打开后再编辑。");
      return;
    }
    payload.expectedProfile = form.expectedProfile;
  }
  if (!validMemberFields(form) || !payload.alias || !payload.fullname || !Number.isInteger(payload.expectedVersion)) return;
  const body = JSON.stringify(payload);
  const retry = Boolean(form.dataset.submitted);
  if (retry && form.dataset.submitted !== body) {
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
    if (!response.ok || response.data?.ok !== true) {
      if (!retry && (response.data?.code === 'alias-in-use' ||
          (response.status === 400 && response.data?.ok === false))) {
        delete form.dataset.submitted;
        delete form.dataset.requestId;
      }
      if (response.status === 409 && response.data?.code !== 'alias-in-use') {
        window.invalidateKeyDirectory(payload.pool, payload.memberId);
        throw new Error(deckT("成员资料已有更新，请重新打开后再编辑。"));
      }
      throw new Error(response.data?.error || deckT("保存未完成，请重新核对成员资料。"));
    }
    openModal(deckT("成员资料已保存"), '', `<p class="form-feedback ok">${deckT("已更新成员资料。")}</p>`);
    window.invalidateKeyDirectory(payload.pool, payload.expectedProfile?.linkRequired ? '' : payload.memberId);
  } catch (error) {
    feedback.textContent = error.message || deckT("保存结果待确认，可以继续核对同一次请求。");
  } finally {
    controls.forEach(control => { control.disabled = false; });
    modalMutationPending = false;
    els.modalClose.disabled = false;
  }
}

function openMemberKeyCreate(slug, memberId = '') {
  if (modalMutationPending || directoryReads.has(slug)) return;
  const pools = availableKeyPools();
  if (!slug || slug !== selectedMemberPool()) return;
  const stack = pools.find(item => item.publicSlug === slug);
  if (stack) void openKeyManager(stack.id, {memberId});
}

const templateButton = document.createElement('button');
templateButton.type = 'button';
templateButton.id = 'issueTemplate';
templateButton.className = 'btn btn-ghost';
templateButton.hidden = true;
document.getElementById('createCpaKey').before(templateButton);
updateControl(templateButton,'sliders-horizontal',deckT("发放模板"));
templateButton.addEventListener('click', () => void editIssueTemplate(templateButton.dataset.pool));
document.getElementById('createCpaKey').addEventListener('click', () => openMemberKeyCreate(selectedMemberPool()));
memberRange?.addEventListener('input', () => renderMembers(false));
document.getElementById('peerSearch')?.addEventListener('input', () => {
  if (memberRange) memberRange.selectedIndex = 0;
  cancelAnimationFrame(searchFrame);
  searchFrame = requestAnimationFrame(() => {
    if (workspaceView === 'members' && !managementAccessBlocked) renderMembers(false);
  });
});
window.changeMemberPool = () => {
  if (!directoryScope || directoryScope === memberScope()?.context) return;
  clearKeyDirectory();
  const field = document.getElementById('peerSearch');
  if (field) field.value = '';
  setMarkup(document.getElementById('peerMembers'),'');
  if (workspaceView === 'members') void loadKeyDirectory();
  renderPendingKeyOperations();
  renderMembers(false);
};
updateControl(document.getElementById('createCpaKey'),'key-round',deckT("新建 CPA Key"));

document.addEventListener('click', event => {
  if (event.target.closest('#peerMembers [data-show-inactive]')) {
    showInactive = !showInactive;
    renderMembers(false);
    return;
  }
  const removeMember = event.target.closest('#peerMembers [data-member-remove]');
  if (removeMember) return confirmMemberRemoval(removeMember.dataset.memberRemove);
  const step = event.target.closest('#peerMembers [data-page-step]');
  if (step) return turnDirectoryPage(memberRange,step);
  if (event.target.closest('[data-member-directory-refresh]')) {
    event.preventDefault();
    void refreshSelectedDirectory(true);
    return;
  }
  const keyAction = event.target.closest('[data-member-key-create],[data-member-key-link],[data-member-key-budget],[data-member-key-delete],[data-member-key-rotate],[data-member-key-reveal]');
  if (keyAction) {
    event.preventDefault();
    if (modalMutationPending || !memberScope()) return;
    const slug = poolSlugById[keyAction.dataset.memberPool];
    const pool = poolDefinitions[slug];
    if (!pool || slug !== selectedMemberPool()) return;
    const directory = memberKeyDirectory.get(slug);
    if (directory?.writePending && !keyAction.hasAttribute('data-member-key-budget')) return;
    if (keyAction.hasAttribute('data-member-key-create')) {
      const member = memberInventory(slug).get(memberGroupId(slug,keyAction.dataset.memberKeyCreate));
      if (member?.selectable) void openMemberKeyCreate(slug,member.memberId);
      return;
    }
    const keyId = keyAction.dataset.memberKeyBudget || keyAction.dataset.memberKeyDelete || keyAction.dataset.memberKeyRotate || keyAction.dataset.memberKeyReveal || keyAction.dataset.memberKeyLink;
    const key = directory?.keys.find(value => value.id === keyId);
    if (!key || directory.pool !== String(pool.id) || directory.stale || directoryReads.has(slug)) return;
    if (keyAction.hasAttribute('data-member-key-reveal')) {
      void openPoolTool(pool.id, 'key', key);
      return;
    }
    currentKeyPool = pool.id;
    if (keyAction.hasAttribute('data-member-key-link')) return void openMemberLink(key,directory);
    if (keyAction.hasAttribute('data-member-key-budget')) void openBudgetEditor(pool.id,keyId);
    else if (keyAction.hasAttribute('data-member-key-rotate')) void rotateKey(key,directory);
    else void deleteKey(key, directory);
    return;
  }
  const close = event.target.closest('[data-close-member]');
  if (close) {
    closeMemberDetails(close.closest('details'));
    return;
  }
  const editMember = event.target.closest('[data-member-edit]');
  if (editMember) {
    event.preventDefault();
    const member = memberInventory().get(editMember.dataset.memberEdit);
    if (deckAllows('members') && member?.memberId && member.canEditMember === true) void openHttpsMember(member);
  }
});
function closeMemberDetails(member) {
  expandedMembers.delete(member.dataset.memberRow);
  member.open = false;
  const summary = member.querySelector('summary');
  summary.focus({preventScroll:true});
  summary.scrollIntoView({block:'nearest'});
}
// Handle the inspector before the modal's Escape handler removes its backdrop.
// Closing a form must not also dismiss the underlying member.
document.addEventListener('keydown', event => {
  if (workspaceView !== 'members' || event.defaultPrevented || event.isComposing || renewalPending ||
      els.modalBackdrop.classList.contains('open') || document.querySelector('dialog[open]')) return;
  const member = document.querySelector('#peerMembers .member-person[open]');
  if (!member) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    closeMemberDetails(member);
  } else if (event.key === 'Tab' && window.matchMedia('(max-width: 900px)').matches) {
    const nodes = Array.from(member.querySelectorAll('summary,button:enabled,a[href]')).filter(el => el.getClientRects().length);
    const first = nodes[0], last = nodes.at(-1);
    if (first && (!member.contains(document.activeElement) || document.activeElement === (event.shiftKey ? first : last))) {
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
    }
  }
}, true);
document.addEventListener('toggle', event => {
  const member = event.target;
  if (!member.isConnected || !member.matches?.('#peerMembers details.member-person')) return;
  if (member.open) {
    const opened = !expandedMembers.has(member.dataset.memberRow);
    for (const other of document.querySelectorAll('#peerMembers .member-person[open]')) {
      if (other !== member) other.open = false;
    }
    expandedMembers.clear();
    expandedMembers.add(member.dataset.memberRow);
    if (opened && window.matchMedia('(max-width: 900px)').matches &&
        !member.contains(document.activeElement) && !els.modalBackdrop.classList.contains('open')) {
      member.querySelector('summary').focus({preventScroll:true});
    }
    const section = member.querySelector('[data-load-keys]');
    if (section && memberScope()?.context === directoryScope) {
      const parts = memberRows(selectedMemberPool()).get(member.dataset.memberRow);
      if (!parts) return;
      setMarkup(section, memberDetails(parts));
      section.removeAttribute('data-load-keys');
      // A lazy expansion changes the cached parent even if the summary is unchanged.
      lastMarkup.delete(document.getElementById('peerMembers'));
    }
    loadVisibleBudgets(member, opened ? 'open' : 'render');
  } else expandedMembers.delete(member.dataset.memberRow);
}, true);
document.addEventListener('submit', event => {
  if (event.target.id !== 'httpsMemberForm') return;
  event.preventDefault();
  void updateHttpsMember(event.target);
});
