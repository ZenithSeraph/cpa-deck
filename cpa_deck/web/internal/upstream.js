// Loaded only when an authorized user opens a pool tool. Each dialog owns its
// requests and form fields. No secrets or confirmation tickets in page storage.
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (name === 'class') node.className = value;
    else if (name === 'click') node.addEventListener(name,value);
    else if (name === 'value') node.value = value;
    else node.setAttribute(name,value);
  }
  node.append(...children.filter(child => child != null));
  return node;
}
const line = (...nodes) => el('div', {class:'tool-line'}, ...nodes);
const hint = text => el('p', {class:'tool-hint'}, text);
const label = (title, field) => el('label', {}, title, field);
const input = (name, extra={}) => el('input',{name, autocomplete:'off', spellcheck:'false', ...extra});
const control = (name, title, click, style='') =>
  el('button', {type:'button',class:'btn btn-sm ' + (style || 'btn-ghost'), 'data-tool-action':name, click}, title);

function modelList(items, choose, preview=false, mark=null) {
  const output = el('div', {class:'tool-models'});
  const query = input('filterModels', {type:'search', placeholder:deckT("筛选模型"), 'aria-label':deckT("筛选模型")});
  const choices = el('div', {class:'tool-options'});
  const summary = el('small', {'aria-live':'polite'});
  const lower = items.map(id=>id.toLowerCase());
  function draw() {
    const raw = query.value.trim();
    const value = raw.toLowerCase();
    const found = value ? items.filter((_,i)=>lower[i].includes(value)) : items;
    // A short exact ID may come after hundreds of longer variants.
    if (value) {
      let exact = found.indexOf(raw);
      if (exact < 0) exact = found.findIndex(id=>id.toLowerCase() === value);
      if (exact > 0) found.unshift(...found.splice(exact,1));
    }
    choices.replaceChildren();
    let shown = 0;
    const more = control('more-models',deckT("显示更多"),()=>append(true));
    function append(focus=false) {
      more.remove();
      const batch = found.slice(shown,shown+80).map(name => {
        if (!choose) return el('code',{},name);
        const button = control('choose-model',name,()=>choose(name,button));
        return button;
      });
      if (mark) mark(batch);
      choices.append(...batch);
      shown += batch.length;
      if (shown < found.length) choices.append(more);
      summary.textContent = value ? deckT("匹配 {0} 个模型，已显示 {1} 个",found.length,shown)
        : deckT("{0} / {1} 个模型",shown,items.length);
      if (focus && batch.length) {
        if (!choose) batch[0].tabIndex = -1;
        batch[0].focus();
      }
    }
    append();
    choices.scrollTop = 0;
  }
  if (items.length > 8) output.append(query);
  if (!preview || items.length > 8) output.append(summary);
  output.append(choices);
  query.oninput = draw;
  draw();
  return output;
}

const reasons = {
  invalid: deckT("请检查名称、Key 格式和模型列表。"),
  changed: deckT("资料已变更或确认已过期。请重新打开并核对。"),
  denied: deckT("操作未获授权，或当前凭据、目标不允许此操作。"),
  key: deckT("此供应商 Key 已在本池配置。"),
  name: deckT("此名称已被使用。"),
  model: deckT("没有可确认的测试模型。请先核对本池模型配置。"),
  pending: deckT("本池有待核对的 Key 操作，请先核实。"),
  protected: deckT("该账号正受自动暂停保护。"),
  shared: deckT("涉及共用模型或自定义配置，请由总管理员处理。"),
  refused: deckT("供应商未接受请求。请核对密钥和所选模型。"),
  noCatalog: deckT("该接口未提供模型目录。"),
  catalogDenied: deckT("供应商拒绝读取目录。请核对接口和 Key 权限。"),
  throttled: deckT("供应商限制了请求，请核对额度或速率限制。"),
  busy: deckT("本池正在处理其他请求，请稍后再试。"),
  unconfirmed: deckT("结果待核对。请先核实当前状态，不要重复提交。"),
  unavailable: deckT("暂时无法读取，请核对权限和服务状态。"),
};

export function show({root, active, slug, pool, tool, key, fastSlot}) {
  const feedback = el('p', {role:'status', class:'tool-feedback'});
  const body = el('div', {class:'tool-content'});
  const originalTitle = els.modalTitle?.textContent;
  root.replaceChildren(body, feedback);
  let busy = false;
  let sequence = 0;
  function focusRecord(target) {
    const row = target.closest('.tool-record');
    const visible = row && row.offsetHeight <= els.modalBody.clientHeight ? row : target;
    visible.scrollIntoView({block:'center',behavior:'instant'});
    target.focus({preventScroll:true});
  }
  function render(node, target=null) {
    if (!active()) return;
    sequence++;
    feedback.textContent = '';
    if (tool === 'providers' && els.modalTitle)
      els.modalTitle.textContent = node.dataset?.providerTitle || originalTitle;
    body.replaceChildren(node);
    if (target && (node.contains(target) || (fastSlot && fastSlot.contains(target)))) return focusRecord(target);
    els.modalBody.scrollTop = 0;
    const field = node.querySelector(':is(input,textarea,select,button,summary.provider-heading):not(:disabled,[readonly],[hidden] *)');
    (field || els.modalClose).focus({preventScroll:true});
  }
  // Destructive actions and tests always review the exact selection. The
  // browser never substitutes a fresh ref, a new ticket or another pool.
  function review(title, detail, action, accept, danger=false) {
    if (!active() || busy) return;
    const previous = body.firstElementChild;
    const trigger = document.activeElement;
    const row = el('div',{class:'tool-review'},
      el('strong',{},title), typeof detail === 'string' ? hint(detail) : detail,
      line(control('cancel',deckT("取消"),()=>{
        if (!busy) render(previous,trigger);
      }), control('confirm',action,()=>{ if (!busy && row.isConnected) accept(); },danger?'tool-danger':'btn-primary')));
    render(row);
  }
  function request(action, data) {
    const reveal = action === 'reveal';
    const path = '/ops-pool-api/' + slug + (reveal ? '/keys/reveal' : '/upstream');
    const payload = reveal ? {pool,...data} : {pool,action,...data};
    return fetchWithTimeout(path,{
      method:'POST',headers:{'Content-Type':'application/json'},cache:'no-store',body:JSON.stringify(payload),
    }, 20000);
  }
  async function send(action, data, complete, write=false, draft=null, current=null) {
    if (busy || !active()) return;
    const turn = sequence;
    const trigger = document.activeElement;
    busy = true;
    body.inert = true;
    if (fastSlot) fastSlot.inert = true;
    feedback.textContent = deckT("正在处理…");
    if (write) modalMutationPending = els.modalClose.disabled = true;
    let answer, error, correctable;
    try {
      const response = await request(action,data);
      const result = response.data?.result;
      if (!response.ok || !response.data?.ok || !result) {
        correctable = ['invalid','key','name'].includes(result?.reason) ||
          (action === 'test' && ['refused','throttled'].includes(result?.reason));
        error = reasons[result?.reason] || (response.status === 403 ? reasons.denied :
          write ? reasons.unconfirmed : reasons.unavailable);
        // Access may change after CPA saved the setting but before readback.
        if (action === 'fastSet' && response.status === 403)
          error = deckT("无法核实保存结果。请让有权限的管理员查看本池 Fast 设置，不要重复提交。");
      } else answer = result;
    } catch {
      error = write ? reasons.unconfirmed : reasons.unavailable;
    } finally {
      busy = false;
      body.inert = false;
      if (fastSlot) fastSlot.inert = false;
      if (write && root.isConnected) modalMutationPending = els.modalClose.disabled = false;
    }
    if (!active() || sequence !== turn || (current && !current())) return;
    feedback.textContent = '';
    if (!write && body.contains(trigger) && document.activeElement === document.body)
      trigger.focus({preventScroll:true});
    if (error) {
      if (write) return outcome(error, correctable ? draft : null);
      feedback.textContent = error;
      return;
    }
    complete(answer);
  }
  const back = (go=inventory) => control('back',deckT("返回列表"),go);
  function outcome(text, draft=null) {
    // Only the still-open dialog can return to a draft. Do not keep the
    // previous confirmation or its one-use ticket when returning to the form.
    const resume = draft && control('resume-fill',deckT("返回填写"),()=>{
      render(draft);
      feedback.textContent = text;
    },'btn-primary');
    render(el('div',{class:'tool-form'}, el('p',{role:'status'},text),
      line(tool !== 'key' && canList() ? back() : null, control('close',deckT("关闭"),closeModal),resume)));
  }
  function change(action, data, description, detail, danger=false) {
    const draft = danger ? null : body.firstElementChild;
    review(description,detail,danger?deckT("确认删除"):deckT("确认保存"),()=>{
      void send(action, data, result=>{
        if (result.changed !== true) return outcome(reasons.unconfirmed);
        outcome(deckT("已保存并核对当前状态。"));
        void load(true);
      },true,draft);
    },danger);
  }
  function test(action, args, who, current=null) {
    const draft = action === 'test' ? body.firstElementChild : null;
    void send(action,args,preview=>{
      if (!preview.model || !preview.ticket) return outcome(reasons.unavailable);
      review(who + ' · ' + preview.model,deckT("将使用该凭据向所示模型发送一次简短请求，可能计费。不会自动重试。"),
        deckT("确认测试"),()=>{
          void send(action,{...args,ticket:preview.ticket},r=>{
            if (r.tested !== true || r.model !== preview.model) return outcome(reasons.unconfirmed);
            outcome(deckT("{0} 的测试请求已成功。",r.model),draft);
          },true,draft);
        });
    },false,null,current);
  }
  function displaySecret(result, title='') {
    if (document.hidden || typeof result.secret !== 'string' || !result.secret) return outcome(reasons.unavailable);
    const code = input('displaySecret', {readonly:'',value:result.secret, 'aria-label':deckT("完整 Key")});
    const copy = control('copy',deckT("复制"),async ()=>{
      if (!active() || !code.isConnected) return;
      try {
        await navigator.clipboard.writeText(code.value);
        copy.textContent = deckT("已复制");
      } catch { code.select(); feedback.textContent = deckT("请手动复制。"); }
    });
    const conceal = () => {
      code.value = '';
      if (active() && code.isConnected) closeModal();
    };
    render(el('div',{class:'tool-form'},title ? el('strong',{},title) : null,hint(deckT("请妥善保管。离开此页或 30 秒后自动隐藏。")),
      code,line(copy,control('conceal',deckT("隐藏"),conceal))));
    const timer = setTimeout(conceal,30000);
    const observe = new MutationObserver(()=>{
      if (code.isConnected) return;
      code.value = '';
      document.removeEventListener('visibilitychange',hide);
      window.removeEventListener('pagehide',conceal);
      clearTimeout(timer);
      observe.disconnect();
    });
    const hide = () => { if (document.hidden) conceal(); };
    document.addEventListener('visibilitychange',hide);
    window.addEventListener('pagehide',conceal);
    observe.observe(els.modalBody,{childList:true,subtree:true});
  }
  const canList = () => tool === 'accounts' ||
    ['models','testSaved',...providerActions].some(deckAllows);
  // Read the policy only for an authorized open directory. No periodic reads
  // and no shared cache between operators or pools.
  let fastRead = 0;
  async function showFast() {
    const turn = ++fastRead;
    const current = () => turn === fastRead && active() && fastSlot.isConnected && canSetFast(pool);
    if (!current()) return;
    fastSlot.textContent = deckT("正在读取 Fast 设置…");
    let state;
    try {
      const reply = await request('fast',{});
      if (reply.ok && reply.data?.ok === true) state = reply.data.result;
    } catch {}
    if (!current()) return;
    if (state?.capacity === true) {
      fastSlot.textContent = deckT("Fast · 配置接近容量上限，无法安全切换");
      return;
    }
    if (state?.custom === true) {
      fastSlot.textContent = isPortalOwner ? deckT("Fast · 自定义规则，请在 CPA 核对")
        : deckT("Fast · 自定义规则，请联系总管理员");
      return;
    }
    if (typeof state?.enabled !== 'boolean' || typeof state.version !== 'string' || !/^[a-f0-9]{64}$/.test(state.version)) {
      fastSlot.textContent = deckT("Fast · 状态未确认");
      return;
    }
    const enabled = !state.enabled;
    const button = el('button',{type:'button',class:'fast-switch',role:'switch',
      'aria-checked':String(state.enabled),click:()=>{
        if (!current() || busy || document.hidden || !button.isConnected ||
            !body.firstElementChild?.classList.contains('tool-directory')) return;
        const detail = enabled
          ? deckT("本池所有用户都可以请求 Fast。是否加速由模型和上游决定。")
          : deckT("CPA 将移除本池所有请求的 service_tier，包括 Fast 和其他档位。");
        const rate = state.billing === true
          ? deckT("本池已配置 Fast 加价。按 Billing 1.5.6 规则，Codex OAuth 以 priority 档发出时按 2.5 倍记账，过滤后按普通费率。")
          : state.billing === false ? deckT("Billing 未启用 Fast 加价，按普通费率记账。")
          : deckT("未能确认本池的 Fast 计费方式，请先核对 Billing。");
        review(enabled ? deckT("允许 Fast") : deckT("关闭 Fast"),
          el('div',{class:'tool-form'},detail,hint(rate),hint(deckT("仅调整 CPA 转发，不修改 Billing 设置或历史账单。"))),
          enabled ? deckT("确认开启") : deckT("确认关闭"),()=>{
            if (!current() || document.hidden || modalMutationPending) return;
            void send('fastSet',{version:state.version,enabled},result=>{
              outcome(result.changed === true && result.enabled === enabled
                ? deckT("已保存并核对本池的 Fast 设置。") : reasons.unconfirmed);
            },true);
          });
      }},deckT("允许 Fast"),el('i',{'aria-hidden':'true'}));
    fastSlot.replaceChildren(button);
  }
  function detail(title, subtitle, controls) {
    return el('div',{class:'tool-record'},el('div',{}, el('strong',{},title),hint(subtitle)),
      controls.length ? line(...controls) : null);
  }
  function modelsForAccount(row) {
    void send('accountModels',{ref:row.ref},result=>render(el('div',{class:'tool-form'},
      el('strong',{}, row.name),
      hint(deckT("这是 CPA 为此账号登记的模型，未发送推理请求。")),
      modelList(result.models), line(back()))));
  }
  function accountEditor(row) {
    const note = input('note',{value:row.note, maxlength:256});
    const priority = input('priority',{value:row.priority,type:'number',min:-9999,max:9999,required:''});
    render(el('div',{class:'tool-form'}, el('strong',{},row.name),
      label(deckT("备注"),note),label(deckT("优先级"),priority),
      line(back(),control('edit-review',deckT("核对修改"),()=>{
        if (!priority.reportValidity()) return;
        const values = {note:note.value.trim(),priority:priority.valueAsNumber,ref:row.ref};
        if (values.note === row.note && values.priority === row.priority) {
          feedback.textContent = deckT("没有更改。");
          return;
        }
        change('accountEdit',values,row.name,deckT("优先级 {0} → {1}，备注将更新为「{2}」。",
          row.priority, values.priority, values.note || deckT("空")));
      },'btn-primary'))));
  }
  const accountState = item => item.protected ? deckT("已自动暂停") : item.disabled ? deckT("已停用") : deckT("已启用");
  function accountRow(item) {
    const controls = [];
    const {ref,disabled,name} = item;
    const state = accountState(item);
    if (deckAllows('models')) controls.push(control('account-models',deckT("模型"),()=>modelsForAccount(item)));
    if (deckAllows('testSaved') && deckFeature('billing') && (!deckOptions.standalone || deckPool(pool)?.billing) && !disabled && !item.protected)
      controls.push(control('account-test',deckT("测试"),()=>test('accountTest',{ref},name)));
    if (deckAllows('accountEdit') && !item.protected && typeof item.priority === 'number')
      controls.push(control('account-edit',deckT("编辑"),()=>accountEditor(item)));
    if (deckAllows('accountStatus')) {
      if (!item.protected || (deckAllows('guard') && deckFeature('quota_guard') && disabled)) {
        const verb = disabled ? deckT("启用") : deckT("停用");
        controls.push(control('account-status',verb,()=>change('accountStatus',{ref,disabled:!disabled},
          verb + ' · ' + name,item.protected ? deckT("此操作将覆盖本账号的自动暂停，恢复接收请求。")
            : disabled ? deckT("此账号将重新参与本池请求分配。") : deckT("本池将停止向这个账号分配请求。"))));
      }
    }
    if (deckAllows('deleteAccounts') && !item.protected)
      controls.push(control('account-delete',deckT("删除"),()=>change('accountDelete',{ref},name,
        deckT("将移除本池此账号的登录凭据。恢复使用需重新登录。"),true)));
    return detail(name,[item.provider,state,item.note].filter(Boolean).join(' · '),controls);
  }

  function modelInput() {
    return input('model',{placeholder:deckT("模型 ID"),'aria-label':deckT("模型 ID"),maxlength:160,required:''});
  }
  const mayEditModels = item => deckAllows('providerModels') && item.count === 1 &&
    !item.modelsLocked && item.models?.length <= 256;
  function channel(type) {
    if (type.id === 'deepseek') return 'DeepSeek · Chat Completions';
    if (type.id === 'deepseekCodex') return 'DeepSeek · Codex (Responses)';
    if (type.id === 'glm') return deckT("GLM · 智谱通用");
    if (type.id === 'glmCoding') return deckT("GLM · 智谱 Coding");
    if (type.id === 'moonshot') return deckT("Kimi · Moonshot 国际");
    if (type.id === 'moonshotCN') return deckT("Kimi · Moonshot 国内");
    if (type.id === 'kimiCodeGlobal') return deckT("Kimi Code 国际");
    return type.name;
  }
  function catalogGap(configured, returned) {
    const available = new Set(returned);
    const absent = configured.filter(id=>!available.has(id));
    return absent.length ? el('details',{class:'provider-retained'},
      el('summary',{},deckT("本次目录未列出 {0} 个已配置模型",absent.length)),
      hint(deckT("目录可能不完整。原配置保留。")),modelList(absent,null,true)) : null;
  }
  function providerEditor(rows, item=null, append=false) {
    const creating = !item;
    const canEnterKey = creating || append || deckAllows('providerReplace');
    const edit = creating || append ? deckAllows('providerAdd') : canEnterKey || mayEditModels(item);
    const model = modelInput();
    const models = el('textarea',{id:'providerForwardModels',name:'models',rows:3,autocomplete:'off',
      spellcheck:'false',autocapitalize:'none',maxlength:41216});
    const types = deckOptions.providerForms.filter(t=>creating ? !t.existingOnly : t.id === item.type);
    if (!types.length) return render(hint(reasons.changed));
    const select = el('select',{name:'type'},...types.map(t=>el('option',{value:t.id},channel(t))));
    const key = input('apiKey',{type:'password',autocomplete:'new-password',maxlength:1024,autocapitalize:'none'});
    const title = input('name',{maxlength:80});
    const heading = label(deckT("组名"),title);
    const info = el('small',{class:'provider-endpoint',dir:'ltr'});
    const picker = el('div',{class:'provider-picker'});
    const selectedCount = el('small',{'aria-live':'polite'});
    const reminder = el('small',{class:'provider-reminder',role:'status'});
    const manual = el('details',{class:'provider-manual'},el('summary',{},deckT("手动填写")),models);
    models.setAttribute('aria-label',deckT("下游可用模型"));
    const choices = () => models.value.split(/[\s,，]+/u).filter(Boolean);
    const current = () => types.find(t=>t.id === select.value);
    if (item) {
      select.value = item.type;
      select.disabled = true;
      models.value = item.models.join('\n');
      models.readOnly = !mayEditModels(item);
    }
    const forwarding = edit && !append && !models.readOnly;
    const canProbe = canEnterKey && !current().existingOnly;
    const canFetch = canProbe && deckAllows('models');
    const canTest = canProbe && deckAllows('test');
    const testOptions = canTest && edit ? el('details',{class:'provider-test'}) : null;
    let testingOnly = !forwarding;
    let revision = 0;
    function countSelection(total = new Set(choices()).size) {
      selectedCount.textContent = !total && !models.required ? deckT("CPA 默认") : deckT("已选 {0} 个",total);
    }
    function updateType() {
      const type = current();
      revision++;
      testingOnly = !forwarding;
      info.textContent = type.base;
      heading.hidden = !creating || !edit || !type.group;
      if (creating) title.value = type.group ? type.name : '';
      title.required = !heading.hidden;
      models.required = forwarding && (type.group || type.requiresModels || type.id === 'deepseekCodex');
      models.placeholder = models.required ? deckT("至少填写一个模型 ID，换行或逗号分隔")
        : deckT("留空沿用 CPA 默认列表");
      manual.open = !canFetch || !creating;
      reminder.textContent = '';
      countSelection();
      if (testOptions) testOptions.open = false;
      picker.replaceChildren();
    }
    updateType();
    select.onchange = () => {
      // Never take a key or selected model along to a different host.
      key.value = models.value = model.value = feedback.textContent = '';
      updateType();
      key.focus();
    };
    key.oninput = () => {
      revision++;
      model.value = feedback.textContent = '';
      picker.replaceChildren();
      reminder.textContent = forwarding && choices().length ? deckT("已保留选择，请用新 Key 核对。") : '';
    };
    function syncSelection(selected, buttons) {
      feedback.textContent = '';
      if (!models.value.trim()) reminder.textContent = '';
      countSelection(selected.size);
      markChoices(buttons, selected);
    }
    models.oninput = () => syncSelection(new Set(choices()));
    title.oninput = model.oninput = () => { feedback.textContent = ''; };
    const required = () => {
      if (key.value.trim()) return true;
      key.focus();
      feedback.textContent = deckT("请先填写供应商 Key。");
      return false;
    };
    function labelsSafe(labels) {
      const secret = key.value.trim();
      if (!secret || !labels.some(value=>value === secret || (secret.length >= 8 && value?.includes(secret)))) return true;
      feedback.textContent = deckT("请仅在 Key 输入框填写密钥。");
      return false;
    }
    function markChoices(buttons = picker.querySelectorAll('[data-tool-action="choose-model"]'), selected) {
      if (!testingOnly) selected ??= new Set(choices());
      for (const button of buttons) {
        if (testingOnly) {
          if (button.hasAttribute('aria-pressed')) button.removeAttribute('aria-pressed');
        } else {
          const next = String(selected.has(button.textContent));
          if (button.getAttribute('aria-pressed') !== next) button.setAttribute('aria-pressed',next);
        }
      }
    }
    function selectModel(name, button) {
      if (testingOnly) {
        model.value = name;
        if (testOptions) testOptions.open = true;
        model.focus();
        feedback.textContent = deckT("仅填入测试框，未更改下游模型。");
        return;
      }
      const selected = new Set(choices());
      if (!selected.delete(name)) {
        if (selected.size >= 256) {
          feedback.textContent = deckT("最多选择 256 个模型。");
          return;
        }
        selected.add(name);
      }
      models.value = [...selected].join('\n');
      // The catalog contains unique IDs. A click only changes one visible row.
      syncSelection(selected,[button]);
    }
    // The same catalog can target two different fields. Never select a
    // downstream model when the operator only meant to try it out.
    function presentCatalog(items) {
      picker.replaceChildren();
      if (!items.length) {
        picker.append(hint(deckT("供应商未返回模型。")));
        return;
      }
      if (forwarding && canTest) {
        const down = control('select-downstream',deckT("供下游使用"),()=>mode(false));
        const probe = control('select-test',deckT("仅填入测试框"),()=>mode(true));
        function mode(testing) {
          testingOnly = testing;
          down.setAttribute('aria-pressed',String(!testing));
          probe.setAttribute('aria-pressed',String(testing));
          feedback.textContent = '';
          markChoices();
        }
        mode(testingOnly);
        picker.append(el('div',{class:'provider-destination'},down,probe));
      }
      const choose = canTest || forwarding ? selectModel : null;
      picker.append(modelList(items,choose,false,forwarding ? markChoices : null));
      if (reminder.textContent) {
        const returned = new Set(items);
        if (choices().every(id=>returned.has(id))) reminder.textContent = '';
      }
      if (item?.models?.length && !append) {
        const gap = catalogGap(item.models,items);
        if (gap) picker.append(gap);
      }
    }
    model.placeholder = deckT("要测试的模型 ID");
    model.setAttribute('aria-label',deckT("测试模型"));
    const fetchModels = canFetch ? control('fetch-models',deckT("获取模型"),()=>{
      if (!required()) return;
      const turn = revision;
      const type = select.value, token = key.value.trim();
      picker.replaceChildren();
      void send('models',{type,key:token},result=>{
        if (!Array.isArray(result.models)) {
          feedback.textContent = reasons.unavailable;
          return;
        }
        presentCatalog(result.models);
      },false,null,()=>revision === turn && type === select.value && token === key.value.trim());
    }) : null;
    const trial = canTest ? el('div',{class:'tool-line provider-trial'},model,control('try-model',deckT("测试"),()=>{
      if (!required() || !model.reportValidity() || !labelsSafe([model.value.trim()])) return;
      const turn = revision;
      const args = {type:select.value,key:key.value.trim(),model:model.value.trim()};
      test('test',args,channel(current()),()=>revision === turn && args.type === select.value &&
        args.key === key.value.trim() && args.model === model.value.trim());
    })) : null;
    if (testOptions) testOptions.append(
      el('summary',{},deckT("测试手填 Key"),el('small',{},deckT("按需测试，可能计费"))),trial);
    function save() {
      if ((creating || append) && !required()) return;
      const secret = canEnterKey ? key.value.trim() : '';
      const action = append ? 'providerAppend' : creating ? 'providerAdd' : 'providerEdit';
      const values = creating ? {type:current().id,name:title.value.trim(),version:rows.version} : {ref:item.ref};
      if (creating && current().group && !values.name) {
        feedback.textContent = deckT("请填写组名。");
        title.focus();
        return;
      }
      if (!append) {
        values.models = models.readOnly ? item.models : choices();
        if (!labelsSafe([values.name,...values.models])) return;
        const unchanged = !creating && JSON.stringify(values.models) === JSON.stringify(item.models);
        if (!unchanged && ((models.required && !values.models.length) || new Set(values.models).size !== values.models.length ||
            values.models.length > 256)) {
          feedback.textContent = !values.models.length ? deckT("请选择或填写模型。")
            : deckT("请核对必填项和重复项，最多填写 256 个模型。");
          manual.open = true;
          models.focus();
          return;
        }
        if (unchanged) {
          if (!secret) {
            feedback.textContent = deckT("没有更改。");
            return;
          }
          values.models = null;
        }
      }
      values.key = secret;
      const changeText = append ? deckT("在组内新增一把 Key，沿用组默认模型。")
        : creating ? deckT("新增一把供应商 Key。")
        : secret ? deckT("更换选中的供应商 Key。") : deckT("保留原 Key，更新模型。");
      const summary = el('div',{class:'tool-form'},hint(changeText));
      if (current().id === 'deepseekCodex') {
        const specified = append && item.ownModels
          ? item.groupHasModels ?? rows.modelGroups?.[item.modelGroup]?.length
          : (values.models ?? item?.models)?.length;
        if (!specified) summary.append(hint(deckT("未指定模型，可能沿用 Codex 默认列表。请先核对。")));
      }
      if (reminder.textContent) summary.append(hint(reminder.textContent));
      if (!append) {
        if (values.models === null) summary.append(hint(deckT("保留现有模型。")));
        else {
          const before = new Set(item?.models);
          const after = new Set(values.models);
          const added = values.models.filter(id=>!before.has(id));
          const removed = (item?.models || []).filter(id=>!after.has(id));
          const list = (title,ids) => summary.append(el('div',{class:'tool-models'},
            el('strong',{},title), modelList(ids,null,true)));
          if (!after.size) summary.append(hint(deckT("此组将沿用 CPA 默认列表。")));
          else summary.append(el('strong',{},deckT("此组将提供 {0} 个模型",after.size)));
          if (added.length) list(deckT("新增模型 {0} 个",added.length),added);
          if (removed.length) list(deckT("移除模型 {0} 个",removed.length),removed);
          if (after.size && !added.length && !removed.length)
            list(deckT("调整后的模型顺序"),values.models);
        }
      }
      summary.append(hint(deckT("保存会影响本池请求分配。")));
      const subject = item ? rowTitle(item) : values.name;
      const route = channel(current());
      change(action,values,[subject && subject !== route ? subject : '',route,current().base].filter(Boolean).join(' · '),summary);
    }
    const editorTitle = creating ? edit ? deckT("添加供应商") : deckT("手填 Key")
      : append ? deckT("同组加 Key") : !canEnterKey ? deckT("修改模型")
      : models.readOnly ? deckT("更换 Key") : deckT("编辑供应商");
    const caption = creating || append ? deckT("上游 Key")
      : models.readOnly ? deckT("新 Key") : deckT("新 Key（留空保留原值）");
    const keyField = canEnterKey ? label(el('span',{class:'provider-caption'},caption,info),key) : null;
    const fields = creating ? el('div',{class:'provider-source'},label(deckT("供应商"),select),heading)
      : el('div',{class:'provider-identity'},el('strong',{},rowTitle(item)),
        channel(current()) !== item.name ? el('small',{},channel(current())) : null, canEnterKey ? null : info);
    const routing = forwarding ? el('div',{class:'provider-models'},
      el('div',{class:'provider-caption'},el('strong',{},deckT("下游可用模型")),selectedCount,fetchModels),
      reminder, picker, manual) : null;
    const retained = item && !append && models.readOnly && item.models.length ? el('details',{class:'provider-retained'},
      el('summary',{},deckT("当前模型（只读）")),models) : null;
    if (retained) models.setAttribute('aria-label',deckT("当前模型（只读）"));
    render(el('div',{class:'tool-form provider-editor','data-provider-title':editorTitle},
      fields, append ? hint(deckT("保留原 Key，新 Key 沿用组默认模型。")) : null,
      keyField, routing, retained,
      !forwarding && fetchModels ? el('div',{class:'provider-picker'},fetchModels,picker) : null,
      testOptions || trial,
      el('div',{class:'tool-line provider-footer'},canList() ? back() : null,
        edit ? control('provider-review',deckT("保存"),save,'btn-primary') : null)));
  }

  const providerName = item => item.name + (item.groupNumber ? ' · ' + deckT("第 {0} 组",item.groupNumber) : '') +
    (item.count > 1 ? ' · #' + item.position : '');
  const rowTitle = item => providerName(item) + (item.suffix ? ' · ••••' + item.suffix : '');
  function savedEditor(item, fetch) {
    const model = modelInput();
    const picker = el('div');
    const testButton = deckAllows('testSaved') ? control('saved-test',deckT("测试已保存凭据"),()=>{
      if (model.reportValidity()) test('savedTest',{ref:item.ref,model:model.value.trim()},rowTitle(item));
    },'btn-primary') : null;
    const select = testButton ? name => { model.value = name; model.focus(); } : null;
    render(el('div',{class:'tool-form'},el('strong',{},rowTitle(item)),
      testButton ? label(deckT("测试模型"),model) : null,
      line(back(),testButton),picker));
    if (fetch) void send('savedModels',{ref:item.ref},result=>{
      picker.replaceChildren(result.models.length ? modelList(result.models,select) : hint(deckT("供应商未返回模型。")));
      if (item.models?.length) {
        const gap = catalogGap(item.models,result.models);
        if (gap) picker.append(gap);
      }
    });
    else if (item.models?.length) picker.append(modelList(item.models,select));
  }
  function providerRow(item, rows, visibleGroups) {
    const actions = [];
    const info = deckOptions.providerForms.find(t=>t.id === item.type);
    const canProbe = !item.disabled && info && !info.existingOnly;
    if (canProbe && deckAllows('models'))
      actions.push(control('provider-models',deckT("获取模型"),()=>savedEditor(item,true)));
    if (canProbe && deckAllows('testSaved'))
      actions.push(control('provider-test',deckT("测试"),()=>savedEditor(item,false)));
    const replace = deckAllows('providerReplace'), route = mayEditModels(item);
    if (replace || route) actions.push(control('provider-edit',replace && route ? deckT("编辑") :
      replace ? deckT("更换 Key") : deckT("修改模型"),()=>providerEditor(rows,item)));
    // Keep one entry per visible group even when filtering out the first row.
    const group = item.modelGroup;
    if (deckAllows('providerAdd') && (Number.isInteger(group) ? !visibleGroups.has(group) : item.position === 1)) {
      visibleGroups.add(group);
      actions.push(control('provider-append',deckT("同组加 Key"),()=>providerEditor(rows,item,true)));
    }
    if (deckAllows('providerReveal'))
      actions.push(control('provider-reveal',deckT("查看完整 Key"),()=>void send('providerReveal',{ref:item.ref},result=>displaySecret(result,rowTitle(item)))));
    if (deckAllows('providerDelete'))
      actions.push(control('provider-delete',deckT("删除"),()=>change('providerDelete',{ref:item.ref},rowTitle(item),
        item.count === 1 ? deckT("将删除本组最后一把 Key 及其供应商组。")
          : deckT("只删除选中的 Key。同组其他 Key 将保留。"),true)));
    const source = info ? channel(info) : '';
    const [brand,...channelName] = source.split(' · ');
    const routeLabel = brand.toLowerCase() === item.name.toLowerCase() ? channelName.join(' · ') : source;
    const description = [routeLabel,item.disabled ? deckT("已停用") : null,
      item.ownModels ? deckT("单独配置模型") : null].filter(Boolean).join(' · ');
    const configured = item.models?.length ? deckT("已配置 {0} 个模型",item.models.length)
      : item.type === 'deepseekCodex' && item.models ? deckT("未指定模型，请核对") : '';
    const blocked = info?.existingOnly && (deckAllows('models') || deckAllows('testSaved'))
      ? hint(deckT("此类型暂不支持直接取模型或测试")) : null;
    const header = el(actions.length ? 'summary' : 'div',{class:'provider-heading'},
      el('span',{class:'provider-name'},el('strong',{},providerName(item)),
        item.suffix ? el('code',{dir:'ltr'},'•••• ' + item.suffix) : null),
      description ? el('small',{class:'provider-route'},description) : null,
      configured ? el('small',{class:'provider-count'},configured) : null);
    if (!actions.length) return el('div',{class:'tool-record provider-record'},header,blocked);
    // Native disclosure is keyboard accessible. Expanding a row never
    // fetches a catalog, tests a credential or requests its plaintext.
    return el('details',{class:'tool-record provider-record',name:'provider-keys'},
      header,blocked,el('div',{class:'provider-actions'},...actions));
  }

  function nativeNotice(result, providers) {
    if (!isPortalOwner) return hint(providers
      ? deckT("部分供应商由总管理员在 CPA 官方面板管理。")
      : deckT("部分账号信息不完整，暂不可操作。"));
    if (!providers) return hint(deckT("{0} 个账号信息不完整，请在 CPA 中核对。",result.skipped));
    const {groups = 0, individual = 0, groupKeys = 0, unknown = 0, ...other} = result.nativeOnly || {};
    const destination = document.getElementById('nativeConsole');
    const url = destination && !destination.hidden && destination.hasAttribute('href') &&
      poolSelect.dataset.linkedPool === slug ? new URL(destination.href) : null;
    if (url) url.hash = '/ai-providers';
    const parts = [];
    if (groups) parts.push(deckT("{0} 个供应商组",groups));
    if (groupKeys && !unknown) parts.push(deckT("含 {0} 把 Key",groupKeys));
    if (individual) parts.push(deckT("单独 {0} 把 Key",individual));
    const reasons = [other.target && deckT("自定义地址或其他供应商"),
      other.transport && deckT("独立代理或请求头"),other.advanced && deckT("高级设置"),
      (other.format || other.entries || individual) && deckT("凭据或模型格式需核对")].filter(Boolean);
    return el('div',{class:'tool-native'},
      el('div',{},el('strong',{},deckT("在 CPA 官方面板管理")),hint(parts.join(' · ')),
        reasons.length ? hint(reasons.join(' · ')) : null),
      url ? el('a',{class:'btn btn-ghost btn-sm',target:'_blank',rel:'noopener noreferrer',href:url.href},
        deckT("打开供应商配置 ↗")) : hint(deckT("请在本池 CPA 官方面板中打开供应商页面。")));
  }

  // Keep the filter only in this dialog. Reopening the list still reads
  // current grants and credentials, including after an edit or a deletion.
  const pageSize = 40;
  let filterText = '', expanded = pageSize, origin = null;
  function inventory() {
    const providers = tool === 'providers';
    if (fastSlot && !busy) {
      void showFast();
      if (!canListAccounts(pool)) {
        render(el('div',{class:'tool-directory'}));
        return;
      }
      if (!body.firstElementChild) body.append(el('div',{class:'tool-directory'}));
    }
    if (!canList()) return providerEditor({});
    void send(tool,{},result=>{
      const rows = result[tool];
      if (providers && result.modelGroups) {
        for (const row of rows) {
          if (Number.isInteger(row.modelGroup) && !row.ownModels) row.models = result.modelGroups[row.modelGroup];
        }
      }
      const add = providers && (deckAllows('providerAdd') || deckAllows('models') || deckAllows('test'))
        ? control('provider-add',deckAllows('providerAdd') ? deckT("添加供应商") : deckT("手填 Key"),
          ()=>providerEditor(result),'btn-primary') : null;
      const filterLabel = providers ? deckT("筛选名称或供应商")
        : deckAllows('accountEdit') ? deckT("筛选名称、备注或状态") : deckT("筛选名称或状态");
      const filter = input('filter',{type:'search',value:filterText,placeholder:filterLabel,'aria-label':filterLabel});
      const items = el('div',{class:'tool-results'});
      const count = el('small',{role:'status'});
      const searchable = rows.length > 5 || !!filterText;
      const names = providers && new Map(deckOptions.providerForms?.map(t=>[t.id,[t.name,channel(t),t.id].join(' ')]));
      const searchText = row => (providers ? [rowTitle(row),names.get(row.type) || row.type] :
        [row.name,row.provider,row.note,accountState(row)]).join(' ').toLowerCase();
      // Keep text only for the current authorized response. Rows and controls
      // are never reused across reads, even when a display name is identical.
      let index;
      function draw() {
        filterText = filter.value;
        const words = filterText.toLowerCase().match(/\S+/gu);
        if (words) index ??= rows.map(searchText);
        let found = words ? rows.filter((_,i)=>words.every(word=>index[i].includes(word))) : rows;
        const anchor = origin;
        origin = null;
        // A reordered account can now be pages away. Bring that exact record
        // into this page without rendering the intervening pages or a duplicate.
        if (anchor && found.length > expanded) {
          const at = found.findIndex(row=>row.ref === anchor.ref);
          if (at >= expanded) found = [found[at],...found.slice(0,at),...found.slice(at+1)];
        }
        items.replaceChildren();
        const visibleGroups = new Set();
        let target = null;
        let shown = 0;
        const more = control('more',deckT("显示更多"),()=>appendRows(true));
        function appendRows(focus=false) {
          more.remove();
          if (focus) expanded += pageSize;
          const next = found.slice(shown,expanded).map(row=>{
            const node = providers ? providerRow(row,result,visibleGroups) : accountRow(row);
            node.addEventListener('click',event=>{
              const action = event.target.closest('button')?.dataset.toolAction;
              if (action) origin = {ref:row.ref,action};
            },true);
            if (anchor && row.ref === anchor.ref) {
              target = node.querySelector(`[data-tool-action="${anchor.action}"]`);
              if (providers && target) node.open = true;
            }
            return node;
          });
          items.append(...next);
          shown += next.length;
          count.textContent = providers && !searchable ? deckT("{0} 把 Key",shown)
            : deckT("已显示 {0} / {1} 项",shown,found.length);
          if (shown < found.length) items.append(more);
          if (focus && next.length) {
            next[0].tabIndex = -1;
            focusRecord(next[0].querySelector(providers ? 'summary' : 'button') || next[0]);
          }
        }
        appendRows();
        if (!found.length && (words || !result.skipped)) items.append(hint(words ? deckT("没有符合条件的记录。") : deckT("暂无可显示的记录。")));
        return target;
      }
      filter.oninput = () => {
        expanded = pageSize;
        origin = null;
        draw();
      };
      const target = draw();
      const tools = providers ? el('div',{class:'provider-toolbar'},
        searchable ? filter : (rows.length && add ? count : null),add) : line(searchable ? filter : null);
      render(el('div',{class:'tool-form tool-directory' + (providers ? ' provider-directory' : '')},
        tools,searchable ? count : null,
        result.skipped ? nativeNotice(result, providers) : null,items),target);
    });
  }
  if (tool === 'key') {
    els.modalSubtitle.textContent = [poolDefinitions[slug].name,key.alias,key.maskedKey].filter(Boolean).join(' · ');
    void send('reveal',{keyId:key.id,memberId:key.memberId || null,memberVersion:key.memberVersion ?? null},displaySecret);
  } else inventory();
}
