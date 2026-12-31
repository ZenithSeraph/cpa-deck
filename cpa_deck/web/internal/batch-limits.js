// The member directory and limits share the current pool only. No raw keys are collected.
(() => {
  const maximum = 50;
  const button = document.createElement('button');
  button.id = 'batchLimits';
  button.type = 'button';
  button.className = 'btn btn-ghost';
  button.hidden = true;
  updateControl(button, 'list-checks', deckT("批量限制"));
  templateButton.before(button);

  function targets(scope) {
    const selected = selectedMemberPool();
    if (!scope || directoryScope !== scope.context || deckOptions.batchLimits !== true ||
        deckOptions.demo || !deckAllows('batchLimits') || !hasLimitGrant() || !deckFeature('billing')) return [];
    return scope.pools.filter(stack => selected && selected === stack.publicSlug &&
      (!deckOptions.standalone || deckPool(stack.id)?.limits === true));
  }

  function blocked(stack) {
    const pool = String(stack.id), data = memberKeyDirectory.get(stack.publicSlug);
    if (data?.writePending || budgetOperations.some(item => item.payload.pool === pool) ||
        keyOperations.some(item => item.payload.pool === pool)) return deckT("请先核对待处理的操作。");
    if (!data || data.pool !== pool || data.stale || data.error || !keyWritesReady(data) ||
        directoryReads.has(stack.publicSlug)) return deckT("请先刷新成员列表。");
    return data.keys.length ? '' : deckT("暂无 Key");
  }

  window.updateBatchLimits = scope => {
    const pools = targets(scope);
    button.hidden = !pools.length;
    button.disabled = !pools.length;
  };
  button.addEventListener('click', () => {
    const scope = memberScope(), pools = targets(scope);
    if (modalMutationPending || !pools.length) return;
    if (pools.length === 1) void begin(scope, pools[0]);
  });

  const back = (label = deckT("上一步")) => `<button type="button" class="btn btn-ghost" data-back>${label}</button>`;
  const actions = (info, left, right) => `<div class="limit-footer"><span role="status">${info}</span>${left}${right}</div>`;
  const next = label => `<button type="button" data-next class="btn btn-primary">${label}</button>`;
  const option = (id,label) => `<option value="${id}">${escapeHtml(label)}</option>`;
  const identity = key => `<strong>${escapeHtml(key.alias || key.fullname || key.label || deckT("未命名"))}</strong>
    <code>${escapeHtml(key.maskedKey)}</code>`;
  const parallel = n => validConcurrency(n) ? n ? String(n) : deckT("不限") : '—';
  const budget = policy => policy?.enabled
    ? `${usd(policy.amount)} / ${budgetPeriodLabels[policy.period]} · ${deckBudgetCycle.summary(policy)}` : deckT("预算不限");
  const summary = row => ['active','exhausted','unlimited'].includes(row?.state)
    ? budget(row.policy) : budgetStateLabels[row?.state] || deckT("暂不可读");
  const visibleSummary = row => [deckAllows('limits') && summary(row),
    deckAllows('concurrency') && deckT("并发 {0}", parallel(row.concurrencyLimit))].filter(Boolean).join(' · ');

  async function begin(scope, stack) {
    const pool = String(stack.id), slug = stack.publicSlug;
    const same = () => !managementAccessBlocked && scope.context === memberScope()?.context &&
      directoryScope === scope.context && poolDefinitions[slug]?.id === pool && workspaceView === 'members';
    if (!same() || modalMutationPending) return;
    const ticket = ++keyRequestId;
    const active = () => ticket === keyRequestId && same();
    const show = (label, html) => {
      if (!active()) return;
      openModal(label, stack.name, `<div class="limit-batch">${html}</div>`, pool);
      return els.modalBody.querySelector('.limit-batch');
    };
    const stop = reason => {
      const body = show(deckT("批量限制"), `<p role="alert">${escapeHtml(reason)}</p>${back(deckT("返回列表"))}`);
      if (body) body.querySelector('[data-back]').onclick = closeModal;
    };
    const issue = blocked(stack);
    if (issue) return stop(issue);
    show(deckT("批量限制"), `<p role="status">${deckT("正在读取使用限制…")}</p>`);
    const data = await loadKeyLimits(pool);
    if (!active()) return;
    const directory = memberKeyDirectory.get(slug);
    const records = keyLimitsByPool.get(pool)?.records;
    const fresh = () => active() && memberKeyDirectory.get(slug) === directory && !directory.stale &&
      !directory.writePending && !directoryReads.has(slug) && canWriteLimits(pool) &&
      data.configVersion === directory.configVersion && keyLimitsByPool.get(pool)?.data === data;
    if (!data || !directory || !validKeyVersion(data.batchVersion) || !fresh() ||
        data.pluginHealth?.available !== true || blocked(stack) || records?.size !== directory.keys.length ||
        directory.keys.some(key => !records.has(key.id))) {
      return stop(deckT("无法核对当前 Key 和限制，请刷新成员列表后重试。"));
    }
    const counts = new Map();
    for (const key of directory.keys) counts.set(key.memberId,(counts.get(key.memberId) || 0)+1);
    const items = directory.keys.filter(key => key.memberId && !key.unlinked && counts.get(key.memberId) === 1).map(key => ({
      key, row:records.get(key.id),
      search:[key.alias,key.fullname,key.label,key.maskedKey].join(' ').normalize('NFKC').toLocaleLowerCase(),
    }));
    const selected = new Set();
    let query = '', draft = {budget:'keep',period:'keep',amount:'',parallel:'keep',count:'',
      cycleMode:'keep',cycleDate:'',cycleTime:''};

    function choose() {
      const body = show(deckT("1 · 选择成员"), `
        ${items.length < directory.keys.length ? `<p>${deckT("未绑定成员或存在多把 Key 的记录已跳过，请在成员列表中逐一处理。")}</p>` : ''}
        <input type="search" aria-label="${deckT("查找 Key")}" placeholder="${deckT("姓名、简称或 Key 尾号")}" autocomplete="off">
        <div class="limit-tools">
          <button type="button" class="btn btn-ghost btn-sm" data-select>${deckT("全选筛选结果")}</button>
          <button type="button" class="btn btn-ghost btn-sm" data-clear>${deckT("清空选择")}</button>
        </div>
        <div class="limit-rows"></div>
        ${actions('',back(deckT("取消")),next(deckT("设置限制")))}`);
      const find = selector => body.querySelector(selector);
      const list = find('.limit-rows');
      const status = find('[role=status]');
      const search = find('input');
      search.value = query;
      let matches, rendered;
      function sync() {
        const hidden = selected.size - matches.filter(entry => selected.has(entry)).length;
        status.textContent = deckT("已选 {0} / {1} 把", selected.size, maximum) +
          (hidden ? deckT("，其中 {0} 把在筛选外", hidden) : '');
        find('[data-next]').disabled = !selected.size;
        find('[data-clear]').disabled = !selected.size;
        find('[data-select]').disabled = !matches.length || matches.length + hidden > maximum;
        find('[data-select]').textContent = matches.length + hidden > maximum
          ? deckT("超过 {0} 把，请缩小范围", maximum) : deckT("全选筛选结果（{0}）", matches.length);
        for (const input of list.querySelectorAll('input')) {
          const checked = selected.has(matches[Number(input.value)]);
          input.checked = checked;
          input.disabled = !checked && selected.size >= maximum;
        }
      }
      function more(focus = false) {
        const first = rendered;
        rendered = Math.min(matches.length, first + 50);
        list.querySelector('button')?.remove();
        list.insertAdjacentHTML('beforeend', matches.slice(first, rendered).map(({key,row}, i) => `
          <label><input type="checkbox" value="${i+first}">
            <span>${identity(key)}<small>${escapeHtml(visibleSummary(row))}</small></span>
          </label>`).join(''));
        if (matches.length > rendered) {
          list.insertAdjacentHTML('beforeend', `<button type="button" class="btn btn-ghost">${deckT("显示更多")}</button>`);
          list.querySelector('button').onclick = () => more(true);
        }
        sync();
        if (focus) (list.querySelector(`input[value="${first}"]:enabled`) || find('[data-next]')).focus();
      }
      function filter() {
        query = search.value;
        const needle = query.trim().normalize('NFKC').toLocaleLowerCase();
        matches = items.filter(entry => !needle || entry.search.includes(needle));
        rendered = 0;
        list.scrollTop = 0;
        list.textContent = matches.length ? '' : deckT("没有匹配的 Key");
        more();
      }
      list.onchange = event => {
        const input = event.target, entry = matches[Number(input.value)];
        if (!input.checked) selected.delete(entry);
        else if (entry && selected.size < maximum) selected.add(entry);
        sync();
      };
      find('[data-select]').onclick = () => { for (const entry of matches) selected.add(entry); sync(); };
      find('[data-clear]').onclick = () => { selected.clear(); sync(); };
      search.oninput = filter;
      find('[data-back]').onclick = closeModal;
      find('[data-next]').onclick = () => { if (selected.size && selected.size <= maximum) configure(); };
      filter();
    }

    function configure() {
      const modes = right => option('keep',deckT("保持不变"))+option('set',deckT("设为"))+
        (deckAllows(right) ? option('clear',deckT("解除限制")) : '');
      const budgets = deckAllows('limits') && data.pluginHealth.usdBudgets === true;
      const cycles = deckAllows('budgetCycle');
      const body = show(deckT("2 · 设置限制"), `
        <p>${deckT("以下设置分别应用于每把 Key。")}</p>
        <div class="limit-edit">
          ${deckAllows('limits') ? `<label>${deckT("每把 Key 的预算")}<select name="budget" ${budgets ? '' : 'disabled'}>${modes('unlimitedBudget')}${cycles ? option('cycle',deckT("只改周期，保留金额")) : ''}</select></label>
          ${budgets ? '' : `<small>${deckT("美元预算需要 Billing 1.4.13 或更高版本。")}</small>`}
          <label hidden>${deckT("金额（USD）")}<input name="amount" inputmode="decimal" placeholder="0.01 – 1,000,000" autocomplete="off"></label>
          <label hidden>${cycles ? deckT("预算周期") : deckT("首次预算周期（已有周期保持不变）")}<select name="period">${option('keep',deckT("保留各自周期"))}
            ${Object.entries(budgetPeriodLabels).map(([id,label]) => option(id,label)).join('')}</select></label>
          ${deckBudgetCycle.fields({},{batch:true})}` : ''}
          ${deckAllows('concurrency') ? `<label>${deckT("每把 Key 的并发上限")}<select name="parallel">${modes('unlimitedConcurrency')}</select></label>
          <label hidden>${deckT("并发请求数")}<input name="count" inputmode="numeric" placeholder="1 – 10,000" autocomplete="off"></label>` : ''}
        </div>
        <p role="alert"></p>
        ${actions(deckT("已选 {0} 把", selected.size),back(),next(deckT("核对变更")))}`);
      const controls = {};
      for (const field of body.querySelectorAll('[name]')) {
        controls[field.name] = field;
        field.value = draft[field.name];
      }
      const alert = body.querySelector('[role=alert]');
      const preview = body.querySelector('[data-next]');
      function sync() {
        if (!budgets && controls.budget) controls.budget.value = 'keep';
        const timed = ['set','cycle'].includes(controls.budget?.value);
        if (controls.period) deckBudgetCycle.sync(body,timed,controls.period.value);
        draft = {budget:'keep',parallel:'keep',cycleMode:'keep',...Object.fromEntries(Object.entries(controls).map(([k,v]) => [k,v.value]))};
        if (controls.amount) controls.amount.parentElement.hidden = draft.budget !== 'set';
        if (controls.period) controls.period.parentElement.hidden = !timed || (!cycles && [...selected].every(item=>item.row.policy?.enabled));
        if (controls.count) controls.count.parentElement.hidden = draft.parallel !== 'set';
        preview.disabled = draft.budget === 'keep' && draft.parallel === 'keep';
        alert.textContent = '';
      }
      body.oninput = body.onchange = sync;
      sync();
      body.querySelector('[data-back]').onclick = choose;
      preview.onclick = () => {
        sync();
        if (preview.disabled) return;
        if (draft.budget === 'set') {
          const value = draft.amount.trim();
          if (!/^\d{1,7}(?:\.\d{1,2})?$/.test(value) || Number(value) <= 0 || Number(value) > 1000000) {
            alert.textContent = deckT("请输入大于 0、最多 1,000,000 的美元金额，小数最多两位。");
            return controls.amount.focus();
          }
          draft.amount = Number(value).toFixed(2);
        }
        if (draft.parallel === 'set' && (!/^[1-9]\d{0,4}$/.test(draft.count.trim()) || Number(draft.count) > 10000)) {
          alert.textContent = deckT("并发上限请输入 1 到 10000 的整数。");
          return controls.count.focus();
        }
        if (['set','cycle'].includes(draft.budget) && draft.cycleMode === 'unified') {
          const cycle = deckBudgetCycle.read(body,draft.period);
          if (!cycle) return;
          draft.cycleAnchor = cycle.cycleAnchor;
          draft.zone = pageTime.timeZone;
        }
        const plan = [...selected].map(entry => planKey(entry,draft));
        const firstError = plan.find(row => row.problem);
        if (firstError) {
          alert.textContent = firstError.problem;
          return (controls.cycleMode || controls.period)?.focus();
        }
        if (plan.some(row => row.missingPeriod)) {
          alert.textContent = deckT("有 Key 尚未设置预算，请选择周期或返回调整选择。");
          return controls.period.focus();
        }
        if (draft.cycleAnchor && new Set(plan.map(row=>row.alignedPeriod).filter(Boolean)).size > 1) {
          alert.textContent = deckT("所选预算的周期长度不同。请选择同一周期以持续同步重置。");
          return controls.period.focus();
        }
        confirmPlan(plan);
      };
    }

    function confirmPlan(plan) {
      const changes = plan.filter(row => row.steps.length);
      const text = deckT("变更 {0} 把，跳过 {1} 把", changes.length, plan.length - changes.length);
      const resets = changes.filter(item => item.reset).length;
      const body = show(deckT("3 · 核对变更"), `
        <p>${deckT("逐项保存，遇到问题即停止，已保存的设置保留。")}</p>
        ${resets ? `<p class="limit-warning">${deckT("其中 {0} 把将清零本期已用金额，历史账单保留。",resets)}</p>` : ''}
        <div class="limit-rows">${plan.map(item => `<div>
          ${identity(item.key)}
          ${item.steps.map(step=>`<div>${escapeHtml(step.text)}</div>`).join('')}
          ${item.note ? `<small${item.warn ? ' class="limit-warning"' : ''}>${escapeHtml(item.note)}</small>` : ''}
        </div>`).join('')}</div>
        ${actions(text,back(),next(deckT("确认保存")))}`);
      body.querySelector('[data-back]').onclick = configure;
      const save = body.querySelector('[data-next]');
      save.disabled = !changes.length;
      save.onclick = () => {
        if (save.disabled || !save.isConnected || modalMutationPending || !changes.length) return;
        if (!fresh() || blocked(stack)) return stop(deckT("列表已变，请刷新后重新核对。"));
        if (changes.some(item => expired(item))) return stop(deckT("重置时间或时区已变化，请重新核对。"));
        save.disabled = true;
        void run(plan);
      };
    }

    async function run(plan) {
      let stopped = false, refresh = false, review = false;
      const count = plan.reduce((n,row)=>n+row.steps.length,0);
      const body = show(deckT("正在保存限制"), `
        <progress max="${count}" value="0"></progress>
        ${actions('', '', `<button class="btn btn-ghost" data-stop type="button">${deckT("停止后续操作")}</button>`)}`);
      const halt = body.querySelector('[data-stop]');
      halt.onclick = () => {
        stopped = true;
        halt.disabled = true;
        halt.textContent = deckT("正在等候当前结果…");
      };
      halt.focus();
      let completed = 0;
      modalMutationPending = els.modalClose.disabled = true;
      const pause = () => { if (document.hidden) stopped = true; };
      document.addEventListener('visibilitychange', pause);
      try {
        review = await execute(plan, pool, data.batchVersion, () => {
          if (stopped || !fresh() || blocked(stack) || renewalPending || statusPaused()) return false;
          body.querySelector('[role=status]').textContent = deckT("已确认 {0} / {1} 项", completed, count);
          return true;
        }, step => {
          if (step.policy.enabled !== undefined) refresh = true;
          body.querySelector('progress').value = ++completed;
        });
      } finally {
        document.removeEventListener('visibilitychange', pause);
        els.modalClose.disabled = modalMutationPending = false;
        if (active()) {
          const title = !review && completed === count ? deckT("已保存限制") : deckT("已停止，未继续提交");
          const result = show(title, `
            <div class="limit-rows">${plan.map(item=>`<div>
              ${identity(item.key)}
              ${item.steps.map(step => `<small>${escapeHtml(step.text)} · ${escapeHtml(step.status || deckT("未提交"))}</small>`).join('')}
              ${item.steps.length ? '' : `<small>${escapeHtml(item.note)}</small>`}
            </div>`).join('')}</div>
            ${actions(deckT("已确认 {0} / {1} 项", completed,count),'',next(deckT("完成")))}`);
          result.querySelector('[data-next]').onclick = closeModal;
          renderPendingKeyOperations();
          keyLimitsRequests.delete(pool);
          if (renewalPending || statusPaused()) {
            keyLimitsByPool.delete(pool);
            deferredLimitChecks.add(pool);
          } else {
            void loadKeyLimits(pool);
            if (refresh) void load(true);
          }
        }
      }
    }
    choose();
  }

  function planKey({key,row}, draft) {
    const item = {key,version:row.version,steps:[],note:''};
    const previous = row.policy;
    const hasBudget = ['active','exhausted'].includes(row.state);
    const known = hasBudget && previous?.enabled === true && Object.hasOwn(budgetPeriodLabels,previous.period) &&
      typeof previous.amount === 'string' && Number(previous.amount)>0 &&
      typeof row.usage?.used === 'string' && Number(row.usage.used)>=0;
    if (!validKeyVersion(row.version) || (draft.parallel !== 'keep' && !validConcurrency(row.concurrencyLimit)) || row.state === 'syncing') {
      item.note = deckT("跳过 · 请先核对 Billing 同步状态");
      return item;
    }
    if (draft.budget !== 'keep' && !known && !(row.state === 'unlimited' && previous?.enabled === false)) {
      item.note = row.state === 'unmanaged' ? deckT("跳过 · 预算由外部管理") : deckT("跳过 · 预算暂不可核对");
      return item;
    }
    if (draft.budget === 'cycle' && !hasBudget) {
      item.note = deckT("跳过 · 尚未设置预算");
      return item;
    }
    if (draft.parallel !== 'keep') {
      const value = draft.parallel === 'clear' ? 0 : Number(draft.count);
      if (value !== row.concurrencyLimit) item.steps.push({
        policy:{concurrency:value},
        text:deckT("并发 {0} → {1}",parallel(row.concurrencyLimit),parallel(value)),
      });
    }
    if (draft.budget !== 'keep') {
      const enabled = draft.budget === 'set' || draft.budget === 'cycle';
      const retainPeriod = draft.period === 'keep' || (hasBudget && !deckAllows('budgetCycle'));
      const period = enabled ? (retainPeriod ? previous.period : draft.period) : null;
      if (enabled && !Object.hasOwn(budgetPeriodLabels,period)) return {...item,missingPeriod:true};
      const amount = draft.budget === 'cycle' ? previous.amount : draft.amount;
      const policy = {enabled,amount:enabled ? amount : null,period};
      if (enabled && draft.cycleMode === 'unified') {
        if (!deckBudgetCycle.valid(draft.cycleAnchor) ||
            draft.cycleAnchor > Date.now()/1000+deckBudgetCycle.seconds[period]) {
          return {...item,problem:deckT("下次重置必须晚于现在，且在一个预算周期内。")};
        }
        policy.cycleAnchor = draft.cycleAnchor;
        item.alignedPeriod = period;
        item.zone = draft.zone;
      } else if (enabled && previous.cycleAnchor) {
        if (draft.cycleMode === 'independent') policy.cycleAnchor = null;
        else if (period === previous.period) policy.cycleAnchor = previous.cycleAnchor;
        else return {...item,problem:deckT("已有统一周期的 Key 将更换周期长度，请明确选择重置方式。")};
      }
      const same = enabled && hasBudget && deckBudgetCycle.same(policy,previous);
      if (enabled !== hasBudget || (enabled && (!same || Number(amount) !== Number(previous.amount)))) {
        item.steps.push({policy,text:deckT("预算 {0} → {1}", budget(previous),budget(policy))});
        if (!enabled) item.note = deckT("解除预算后再启用将开启新周期。");
        else if (!hasBudget) item.note = policy.cycleAnchor ? deckT("首期从设置生效到下次重置。")
          : deckT("每把 Key 从首次请求获准时起算，到期一次性恢复全部额度。");
        else if (!same) {
          item.reset = item.warn = true;
          item.note = deckT("变更周期，本期用量不结转。");
        } else {
          item.warn = Number(row.usage.used) >= Number(amount);
          item.note = item.warn ? deckT("本期已用 {0}，调额后可能立即用尽。", usd(row.usage.used))
            : deckT("保留当前周期，预览时已用 {0}。",usd(row.usage.used));
        }
      }
    }
    if (!item.steps.length) item.note = deckT("跳过 · 当前值相同");
    return item;
  }

  function expired(item) {
    return item.alignedPeriod && (item.zone !== pageTime.timeZone ||
      item.steps.some(step => step.policy.cycleAnchor <= Date.now()/1000));
  }

  async function execute(plan, pool, batchVersion, ready, progress) {
    // A request id belongs to one native change. Keep an uncertain receipt,
    // never replay a write or replace a reviewed version with a fresh one.
    for (const item of plan) {
      const {key,version,steps} = item;
      let expectedVersion = version;
      for (const step of steps) {
        if (!ready(step)) return;
        if (expired(item)) {
          step.status = deckT("重置时间或时区已变化，请重新核对。");
          return;
        }
        if (!validKeyVersion(expectedVersion)) {
          step.status = deckT("未提交，限制已变化，请重新核对。");
          return;
        }
        const op = newPendingOperation('limits', {pool,keyId:key.id,policy:step.policy,expectedVersion,batchVersion});
        if (!maySubmitOperation(op)) return;
        op.receiptOnly = true;
        budgetOperations.push(op);
        saveBudgetOperations();
        const unknown = () => { step.status = deckT("待核对 · {0}", op.requestId); };
        let result;
        try {
          result = await fetchWithTimeout(`${apiBase}/keys/limits`, {
            method:'POST', headers:{'Content-Type':'application/json'},
            body:JSON.stringify({...op.payload, requestId:op.requestId}),
          },45000);
        } catch {
          unknown();
          return;
        }
        const data = result.data || {};
        const matched = data.requestId === op.requestId && data.keyId === key.id && data.pool === pool;
        if (matched && result.ok && result.status === 200 && data.ok === true &&
            data.operationStatus === 'succeeded' && data.replayed === false &&
            data.error === undefined && data.code === undefined && data.unconfirmed === undefined) {
          forgetBudgetOperation(op.requestId);
          progress(step);
          if (step.policy.concurrency !== undefined &&
              (!validKeyVersion(data.nextVersion) || data.nextVersion === expectedVersion)) {
            step.status = deckT("并发已确认，其他设置需核对");
            return true;
          }
          expectedVersion = data.nextVersion;
          step.status = deckT("已确认");
          continue;
        }
        if (data.operationStatus === 'reconcile_required' || data.code === 'pool-held') window.holdKeyDirectory?.(pool);
        if (matched && !result.ok && result.status === 409 && data.ok === false &&
            data.operationStatus === 'conflict' && data.unconfirmed === undefined &&
            (data.code === undefined || data.code === 'changed' || data.code === 'external-plan' || data.code === 'billing-cycle') &&
            data.replayed === undefined && data.nextVersion === undefined &&
            typeof data.error === 'string' && data.error) {
          forgetBudgetOperation(op.requestId);
          step.status = deckT("冲突，请刷新后核对");
        } else unknown();
        return;
      }
    }
  }
})();
