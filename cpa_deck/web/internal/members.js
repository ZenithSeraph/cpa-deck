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
let partialRender = 0;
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
  const pools = (lastPayload.cliproxyStacks || []).filter(stack =>
    poolDefinitions[stack.publicSlug]?.id === String(stack.id) &&
    (!scopedAdmin || stack.publicSlug === scopedPoolSlug));
  if (!pools.length || (scopedAdmin && (pools.length !== 1 || lastPayload.scope?.pool !== scopedPoolId))) return null;
  return {pools, context: `${managementAccessEpoch}:${apiBase}:${lastPayload.role}:${pools.map(stack => stack.id).sort().join(',')}`};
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
  return scopedAdmin ? scopedPoolSlug : document.getElementById('peerPoolFilter').value;
}

function updateCreateKeyControl(scope) {
  const slug = selectedMemberPool();
  const button = document.getElementById('createCpaKey');
  const canCreate = !deckOptions.standalone || (slug ? poolDefinitions[slug]?.writable :
    Object.values(poolDefinitions).some(pool => pool.writable));
  const templates = typeof canSetTemplate === 'function' ? Object.values(poolDefinitions).filter(p =>
    (!slug || poolSlugById[p.id] === slug) && canSetTemplate(p.id)) : [];
  templateButton.hidden = templates.length !== 1;
  templateButton.dataset.pool = templateButton.hidden ? '' : templates[0].id;
  templateButton.disabled = templateButton.hidden ||
    memberKeyDirectory.get(poolSlugById[templates[0].id])?.writePending === true;
  button.hidden = !deckAllows('issue') || !deckFeature('keys') || !!deckOptions.demo || !canCreate;
  button.disabled = button.hidden || !availableKeyPools(scope).some(stack => !slug || stack.publicSlug === slug);
  if (typeof window !== 'undefined') window.updateBatchLimits?.(scope);
}

function clearKeyDirectory() {
  cancelAnimationFrame(searchFrame);
  directoryReads.clear();
  clearTimeout(partialRender);
  partialRender = 0;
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
    linkRequired:value.linkRequired === true,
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
    generatedName:value.generatedName === true,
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
    if (onlyPool && String(stack.id) !== onlyPool) {
      // Another pool can already show this profile or have an older read in
      // flight. Equal names alone never link two profiles.
      if (!editedMember || (!directoryReads.has(stack.publicSlug) &&
          !data?.members.some(member => member.memberId === editedMember))) return false;
    }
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
      // Coalesce fast replies but don't wait for a slow sibling pool.
      if (directoryReads.size && !partialRender) partialRender = setTimeout(() => {
        partialRender = 0;
        if (workspaceView === 'members' && scope.context === memberScope()?.context) renderMembers(false);
      }, 80);
    });
    directoryReads.set(stack.publicSlug, request);
  }
  const promise = Promise.all(directoryReads.values()).finally(() => {
    if (directoryPromise === promise) {
      clearTimeout(partialRender);
      partialRender = 0;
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

// Returning to expanded rows is a fresh read intent. Ordinary status ticks
// still leave an existing limits snapshot alone. A directory read replaces
// its own cache when it finishes, and editors keep their original version.
function resumeMemberLimits(reason = 'open') {
  if (typeof statusPaused !== 'function' || (reason === 'deferred' && !deferredLimitChecks.size)) return;
  if (statusPaused() || workspaceView !== 'members' || memberScope()?.context !== directoryScope) return;
  const waiting = new Set(deferredLimitChecks);
  deferredLimitChecks.clear();
  if (expandedMembers.size) loadVisibleBudgets(document.getElementById('peerMembers'), reason, waiting);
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
      obtain(identifier, key, slug).keys.push({id:key.id, maskedKey:key.maskedKey, slug, pool:data.pool,
        usage24h:current?.usage24h, usage72h:current?.usage72h});
    }
  }
  return groups;
}

// Only the directory folds equal names. Each action still addresses the original
// pool profile, even when two independent profiles have the same name or ID.
function memberRows(pool, scope = memberScope()) {
  const rows = new Map(), byName = new Map();
  for (const [identifier, member] of memberInventory(pool,scope)) {
    if (!member.keys.length && !(member.inactiveSince && member.selectable)) continue;
    const name = !pool && member.selectable && !member.generatedName &&
      member.fullname.normalize('NFKC').trim().replace(/\s+/gu,' ').toLowerCase();
    const part = {identifier, member};
    // Keep ambiguous legacy records in one pool individually addressable.
    if (!name) rows.set(identifier,[part]);
    else {
      if (!byName.has(name)) byName.set(name,[]);
      byName.get(name).push(part);
    }
  }
  for (const parts of byName.values()) {
    if (parts.length === 1 || new Set(parts.map(p=>p.member.sourcePool)).size !== parts.length) {
      for (const part of parts) rows.set(part.identifier,[part]);
    } else {
      rows.set(parts.map(p=>p.identifier).sort().join('|'),parts);
    }
  }
  return rows;
}

function memberEditButton({identifier,member}) {
  if (!deckAllows('members') || !deckFeature('members') || !member.memberId || !member.canEditMember) return '';
  return `<button class="icon-btn" type="button" data-member-edit="${escapeHtml(identifier)}"
    title="${deckT("修改成员资料")}" aria-label="${deckT("修改成员资料")}">${controlIcon('pencil')}</button>`;
}

function memberHeading(parts) {
  const first = parts[0].member;
  const commonAlias = parts.every(({member})=>memberDisplayName(member) === memberDisplayName(first));
  // Equal IDs in separate standalone directories do not imply a shared edit.
  const shared = parts.length === 1 || (deckOptions.managed && parts.every(({member})=>
    member.memberId === first.memberId && member.version === first.version && member.alias === first.alias));
  return {commonAlias,shared};
}

function memberDetails(parts, {commonAlias,shared} = memberHeading(parts)) {
  return parts.map(part => {
    const {identifier,member} = part;
    const alias = commonAlias ? '' : `<span class="member-pool-alias">${escapeHtml(memberDisplayName(member))}</span>`;
    const edit = shared ? '' : memberEditButton(part);
    return member.keys.length ? memberKeyRows(member,alias,edit) : inactiveActions(identifier,member,alias,edit);
  }).join('');
}

function inactiveActions(identifier, member, alias, edit) {
  const slug = member.sourcePool, pool = poolDefinitions[slug];
  if (!pool || !member.inactiveSince) return '';
  const data = memberKeyDirectory.get(slug);
  const ready = data && !directoryReads.has(slug) && !data.error && !data.stale && !data.writePending &&
    (!deckOptions.standalone || keyWritesReady(data));
  return `<div class="inactive-member">
    <span>${escapeHtml(pool.name)} · ${deckT("自 {0} 起无有效 Key，满 30 天后自动移除。", fmtShortTs(member.inactiveSince))}</span>${alias}${edit}
    ${ready && !member.linkRequired && mayIssueKey(pool.id) ? `<button class="btn btn-sm" data-member-key-create="${escapeHtml(member.memberId)}" data-member-pool="${pool.id}">${deckT("重新发放")}</button>` : ''}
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

function memberKeyRows(member, alias, edit) {
  const slug = member.sourcePool, values = member.keys;
  const pool = poolDefinitions[slug];
  const usage = !deckOptions.standalone || pool.ledger !== false;
  const limits = deckAllows('limits') && (deckOptions.standalone ? pool.billing : deckFeature('billing'));
  const directory = memberKeyDirectory.get(slug);
  const stale = directory?.stale || directoryReads.has(slug);
  const writable = !stale && !directory?.writePending && deckFeature('keys') &&
    (!deckOptions.standalone || (pool.writable && keyWritesReady(directory)));
  const lastKey = directory?.keys.length === 1;
  const deleteLabel = lastKey ? deckT("不能删除该池最后一个 API key；请先创建替代 Key。") : deckT("删除 CPA Key");
  const remove = writable && deckAllows('revoke');
  const rotate = remove && mayIssueKey(pool.id) && member.selectable && !member.generatedName &&
    keyWritesReady(directory) && validKeyVersion(directory.templateVersion);
  const editLimits = limits && (!deckOptions.standalone || pool.limits);
  const actions = editLimits || remove;
  const reveal = !stale && !directory?.writePending && mayOpenPoolTool(pool.id, 'key');
  const columns = ['API Key', ...(usage ? [deckT("近 24h 用量"), deckT("近 72h 用量")] : []),
    ...(limits ? [deckT("使用限制")] : []), ...(actions ? [deckT("操作")] : [])];
  const create = writable && deckAllows('issue') && member.selectable && !member.linkRequired ? `<button class="icon-btn" type="button" data-member-key-create="${escapeHtml(member.memberId)}"
    data-member-pool="${pool.id}" title="${deckT("新建 {0} CPA Key", escapeHtml(pool.name))}" aria-label="${deckT("新建 {0} CPA Key", escapeHtml(pool.name))}">${controlIcon('plus')}</button>` : '';
  return `<div class="member-key-pool" data-member-key-pool="${slug}">
    <div class="member-key-pool-head"><strong>${escapeHtml(pool.name)}</strong>${alias}<span>${deckT("{0} 把 Key", values.length)}</span>${edit}${create}</div>
    <div class="member-key-rows${usage ? '' : ' no-usage'}${limits ? '' : ' no-limits'}${actions ? '' : ' no-actions'}" role="table" aria-label="${escapeHtml(pool.name)} CPA Key">
    <div class="member-key-column-head" role="row">${columns.map(title=>`<span role="columnheader">${title}</span>`).join('')}</div>
    ${values.map(key => `<div class="member-key-row" role="row" data-member-key="${escapeHtml(key.id)}" data-member-key-scope="${slug}">
      <div class="member-key-value" role="cell" data-field-label="API Key"><code>${escapeHtml(key.maskedKey)}</code>${reveal ?
        `<button class="key-reveal" type="button" data-member-key-reveal="${escapeHtml(key.id)}" data-member-pool="${pool.id}">${deckT("查看完整 Key")}</button>` : ''}</div>
      ${usage ? `<div class="member-key-usage usage-24h" role="cell" data-field-label="${deckT("近 24h 用量")}">${escapeHtml(usageWindowText(usageWindow(key, 'usage24h', 24)))}</div>
      <div class="member-key-usage usage-72h" role="cell" data-field-label="${deckT("近 72h 用量")}">${escapeHtml(usageWindowText(usageWindow(key, 'usage72h', 72)))}</div>` : ''}
      ${limits ? `<div class="member-key-budget" role="cell" data-field-label="${deckT("使用限制")}" data-key-limit-pool="${pool.id}" data-key-limit-cell="${escapeHtml(key.id)}">${renderKeyLimitCell(pool.id,key.id)}</div>` : ''}
      ${actions ? `<div class="member-key-actions" role="cell" data-field-label="${deckT("操作")}">
        ${editLimits ? `<button class="icon-btn" type="button" data-member-key-budget="${escapeHtml(key.id)}" data-member-pool="${pool.id}"
          ${stale ? 'disabled' : ''} title="${deckT("使用限制")}" aria-label="${deckT("使用限制")}">${controlIcon('sliders-horizontal')}</button>` : ''}
        ${rotate ? `<button class="icon-btn" type="button" data-member-key-rotate="${escapeHtml(key.id)}" data-member-pool="${pool.id}"
          title="${deckT("轮换 Key")}" aria-label="${deckT("轮换 Key")}">${controlIcon('refresh-cw')}</button>` : ''}
        ${remove ? `<button class="icon-btn" type="button" data-member-key-delete="${escapeHtml(key.id)}" data-member-pool="${pool.id}"
          ${lastKey ? 'disabled' : ''} title="${deleteLabel}" aria-label="${deleteLabel}">${controlIcon('trash-2')}</button>` : ''}
      </div>` : ''}</div>`).join('')}</div></div>`;
}

function loadVisibleBudgets(root, reason = 'render', waiting = null) {
  if (workspaceView !== 'members' || document.hidden || managementAccessBlocked || !root.isConnected) return;
  const editing = els.modalBackdrop.classList.contains('open');
  if (editing && !waiting) return;
  const seen = new Set();
  for (const cell of root.querySelectorAll('details[open] [data-key-limit-pool]')) {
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
    const {commonAlias,shared} = memberHeading(parts);
    const label = commonAlias ? memberDisplayName(member) : memberFullname(member);
    shown.push({identifier,parts,member,count,hint,label,commonAlias,shared});
  }
  shown.sort((a,b) => labelOrder.compare(a.label,b.label));
  const deferDetails = !memberRange || Math.max(shown.length,keyCount) > directoryPageSize;
  const page = memberRange ? directoryPage(shown,memberRange) : {items:shown,controls:''};
  const markup = page.items.map(({identifier,parts,member,count,hint,label,commonAlias,shared}) => {
    const open = expandedMembers.has(identifier);
    const lazy = !open && (parts.length > 1 || (count && deferDetails));
    const edit = shared && parts.find(p=>p.member.canEditMember);
    const note = commonAlias && member.fullname ? memberFullname(member) : '';
    const info = parts.length > 1 ? deckT("{0} 个号池 · {1} 把 Key",parts.length,count) : hint;
    return `<details class="member-person" data-member-row="${escapeHtml(identifier)}"${open ? ' open' : ''}>
      <summary class="member-person-head">
        <span class="member-toggle-icon" aria-hidden="true">${controlIcon('chevron-down')}</span>
        <div class="member-person-identity"><strong>${escapeHtml(label)}${count ? '' : `<small class="history-key">${deckT("无有效 Key")}</small>`}${info ? ` <small class="member-disambiguator">${escapeHtml(info)}</small>` : ''}</strong>
          ${note ? `<span class="member-person-note">${escapeHtml(note)}</span>` : ''}
        </div>
        <span class="member-head-actions">${edit ? memberEditButton(edit) : ''}</span>
      </summary>
      <div class="member-inventory">
        <section class="member-cpa-section member-access-panel" aria-label="CPA Key"${lazy ? ' data-load-keys' : ''}>
          ${lazy ? '' : memberDetails(parts,{commonAlias,shared})}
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
  setMarkup(target, contents + page.controls);
  if (restore && document.activeElement === document.body) restore()?.focus({preventScroll:true});
  if (expandedMembers.size) loadVisibleBudgets(target);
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
  if (!slug && pools.length === 1 && memberScope()?.pools.length === 1) slug = pools[0].publicSlug;
  if (!slug && !scopedAdmin && pools.length) {
    keyRequestId += 1;
    currentKeyPool = null;
    renderKeyManager(null);
    return;
  }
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
document.getElementById('peerPoolFilter')?.addEventListener('change', () => {
  const slug = selectedMemberPool();
  // Access can populate the selector before the first status arrives.
  const available = !lastPayload ? httpsAccess && !managementAccessBlocked && Object.hasOwn(poolDefinitions, slug)
    : memberScope()?.pools.some(stack => stack.publicSlug === slug);
  if (!scopedAdmin && slug && available && poolDefinitions[slug]?.id !== workspacePool) {
    workspaceSelectPool(slug);
    window.workspaceUpdate?.();
  } else if (workspaceView === 'members') {
    refreshPoolLabel();
  }
  renderPendingKeyOperations();
  renderMembers(false);
});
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
  const keyAction = event.target.closest('[data-member-key-create],[data-member-key-budget],[data-member-key-delete],[data-member-key-rotate],[data-member-key-reveal]');
  if (keyAction) {
    event.preventDefault();
    if (modalMutationPending || !memberScope()) return;
    const slug = poolSlugById[keyAction.dataset.memberPool];
    const pool = poolDefinitions[slug];
    if (!pool || (scopedAdmin && slug !== scopedPoolSlug)) return;
    const directory = memberKeyDirectory.get(slug);
    if (directory?.writePending && !keyAction.hasAttribute('data-member-key-budget')) return;
    if (keyAction.hasAttribute('data-member-key-create')) {
      const member = memberInventory(slug).get(memberGroupId(slug,keyAction.dataset.memberKeyCreate));
      if (member?.selectable) void openMemberKeyCreate(slug,member.memberId);
      return;
    }
    const keyId = keyAction.dataset.memberKeyBudget || keyAction.dataset.memberKeyDelete || keyAction.dataset.memberKeyRotate || keyAction.dataset.memberKeyReveal;
    const key = directory?.keys.find(value => value.id === keyId);
    if (!key || directory.pool !== String(pool.id) || directory.stale || directoryReads.has(slug)) return;
    if (keyAction.hasAttribute('data-member-key-reveal')) {
      void openPoolTool(pool.id, 'key', key);
      return;
    }
    currentKeyPool = pool.id;
    if (keyAction.hasAttribute('data-member-key-budget')) void openBudgetEditor(pool.id,keyId);
    else if (keyAction.hasAttribute('data-member-key-rotate')) void rotateKey(key,directory);
    else void deleteKey(key, directory);
    return;
  }
  const editMember = event.target.closest('[data-member-edit]');
  if (editMember) {
    event.preventDefault();
    const member = memberInventory().get(editMember.dataset.memberEdit);
    if (deckAllows('members') && member?.memberId && member.canEditMember === true) void openHttpsMember(member);
  }
});
document.addEventListener('toggle', event => {
  const member = event.target;
  if (!member.matches?.('#peerMembers details.member-person')) return;
  if (member.open) {
    const opened = !expandedMembers.has(member.dataset.memberRow);
    expandedMembers.add(member.dataset.memberRow);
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
