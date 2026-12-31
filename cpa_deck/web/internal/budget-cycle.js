// Billing uses a UTC instant and fixed elapsed seconds. A datetime typed here
// belongs to the Deck time zone, even if the operator's browser is elsewhere.
const deckBudgetCycle = (() => {
  const seconds = {daily:86400, weekly:604800, monthly:2592000};
  const now = () => Math.floor(Date.now()/1000);
  const valid = value => Number.isSafeInteger(value) && value > 0 && value < 253402300800;
  const upcoming = (anchor, period, at=now()) => {
    const length = seconds[period];
    return anchor + (Math.floor((at-anchor)/length)+1)*length;
  };
  const same = (left, right) => {
    if (left.period !== right.period) return false;
    const a = left.cycleAnchor, b = right.cycleAnchor;
    if (a == null || b == null) return a == null && b == null;
    return valid(a) && valid(b) && (a-b)%seconds[left.period] === 0;
  };
  let cachedZone, clock;
  function local(stamp, zone) {
    if (!clock || cachedZone !== zone) {
      clock = new Intl.DateTimeFormat('en-US-u-ca-gregory-nu-latn', {
        timeZone:zone, hourCycle:'h23', year:'numeric', month:'2-digit', day:'2-digit',
        hour:'2-digit', minute:'2-digit', second:'2-digit',
      });
      cachedZone = zone;
    }
    const p = Object.fromEntries(clock.formatToParts(stamp*1000).map(part => [part.type,part.value]));
    return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}:${p.second}`;
  }
  function instant(wall, zone) {
    const civil = Date.parse(wall+'Z')/1000;
    if (!valid(civil)) return null;
    // Check the offsets on both sides of a potential clock change. Neither
    // missing nor ambiguous local times should silently pick a different hour.
    const matches = new Set();
    for (const sample of [civil-86400,civil,civil+86400]) {
      const offset = Date.parse(local(sample,zone)+'Z')/1000-sample;
      const candidate = civil-offset;
      if (local(candidate,zone) === wall) matches.add(candidate);
    }
    return matches.size === 1 ? matches.values().next().value : null;
  }
  function suggestion(period, zone) {
    const at = now(), wall = local(at,zone);
    const midnight = Date.parse(wall.slice(0,10)+'T00:00:00Z')/1000;
    const tomorrow = new Date((midnight+86400)*1000).toISOString().slice(0,10)+'T00:00:00';
    const candidate = instant(tomorrow,zone);
    if (candidate > at+300 && candidate <= at+(seconds[period] || 86400)) return tomorrow;
    return local(Math.ceil((at+3600)/3600)*3600,zone);
  }
  function summary(policy) {
    if (!valid(policy.cycleAnchor)) return deckT("独立周期");
    const date = local(upcoming(policy.cycleAnchor,policy.period),pageTime.timeZone);
    return deckT("统一重置 · {0} {1}",date.replace('T',' ').replace(/:00$/,''),pageTime.timeZone);
  }
  function fields(policy={}, {batch=false}={}) {
    const anchor = policy.cycleAnchor, zone = pageTime.timeZone;
    if (!deckAllows('budgetCycle')) {
      if (batch || !valid(anchor)) return '';
      return `<small data-keep-cycle="${anchor}">${escapeHtml(summary(policy))}</small>`;
    }
    const initial = valid(anchor) ? local(upcoming(anchor,policy.period),zone) : '';
    return `<div class="cycle-fields" data-zone="${escapeHtml(zone)}" data-original="${initial}"
        data-period="${escapeHtml(policy.period || '')}" data-anchor="${valid(anchor) ? anchor : ''}">
      <label><span>${deckT("重置方式")}</span><select name="cycleMode">
        ${batch ? `<option value="keep">${deckT("保留各自方式")}</option>` : ''}
        <option value="independent">${deckT("独立周期")}</option>
        <option value="unified" ${initial ? 'selected' : ''}>${deckT("统一周期")}</option>
      </select></label>
      <label hidden><span>${deckT("下次重置日期")}</span><input type="date" name="cycleDate" autocomplete="off" value="${initial.slice(0,10)}"></label>
      <label hidden><span>${deckT("重置时间")}</span><input type="time" step="1" name="cycleTime" autocomplete="off" value="${initial.slice(11)}"></label>
      <small class="cycle-note"></small>
    </div>`;
  }
  function controls(root) {
    const box = root.querySelector('.cycle-fields');
    const field = name => box.querySelector(`[name="${name}"]`);
    return {box, mode:field('cycleMode'),date:field('cycleDate'),time:field('cycleTime')};
  }
  function sync(root, enabled, period) {
    if (!root.querySelector('.cycle-fields')) return;
    const {box,mode,date,time} = controls(root);
    const unified = enabled && mode.value === 'unified';
    box.hidden = mode.disabled = !enabled;
    for (const field of [date,time]) {
      field.parentElement.hidden = field.disabled = !unified;
      field.setCustomValidity('');
    }
    if (!enabled) return;
    if (unified && !box.dataset.initialized) {
      box.dataset.initialized = '1';
      if (!date.value && !time.value) {
        const initial = suggestion(period,box.dataset.zone);
        date.value = initial.slice(0,10);
        time.value = initial.slice(11);
      }
    }
    const note = box.querySelector('.cycle-note');
    const hint = unified
      ? deckT("按 {0} 选择一个周期内的时间。首期可能较短，之后按固定时长重置。",box.dataset.zone)
      : mode.value === 'keep'
        ? deckT("已有预算沿用原方式，新预算从首次请求获准时起算。")
        : deckT("每把 Key 从首次请求获准时起算，到期一次性恢复全部额度。");
    const requirement = root.classList.contains('key-form');
    const text = hint + (requirement ? ' '+deckT("美元预算需要 Billing 1.4.13 或更高版本。") : '');
    if (note.textContent !== text) note.textContent = text;
  }
  function read(root, period, report=true) {
    if (!root.querySelector('.cycle-fields')) {
      const original = Number(root.querySelector('[data-keep-cycle]')?.dataset.keepCycle);
      return valid(original) ? {cycleAnchor:original} : {};
    }
    const {box,mode,date,time} = controls(root);
    const fail = (field, message) => {
      if (report) {
        const details = root.querySelector('.issue-override');
        if (details) details.open = true;
        field.setCustomValidity(message);
        field.reportValidity();
      }
      return null;
    };
    if (mode.value !== 'unified') return {};
    const {zone,original,anchor} = box.dataset;
    if (zone !== pageTime.timeZone) return fail(date,deckT("站点时区已变化，请重新打开设置。"));
    const wall = date.value+'T'+time.value+(time.value.length === 5 ? ':00' : '');
    if (original && original === wall && period === box.dataset.period) return {cycleAnchor:Number(anchor)};
    const stamp = instant(wall,zone);
    if (!stamp) return fail(date,deckT("请选择有效且不处于夏令时跳过或重复时段的时间。"));
    if (stamp <= now() || stamp > now()+(seconds[period] || seconds.monthly)) {
      return fail(time,deckT("下次重置必须晚于现在，且在一个预算周期内。"));
    }
    return {cycleAnchor:stamp};
  }
  return {valid,same,seconds,summary,fields,sync,read};
})();
