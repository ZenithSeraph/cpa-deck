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

function modelList(items, choose) {
  const output = el('div', {class:'tool-models'});
  const query = input('filterModels', {type:'search', placeholder:deckT("筛选模型"), 'aria-label':deckT("筛选模型")});
  const choices = el('div', {class:'tool-options'});
  const summary = el('small', {'aria-live':'polite'});
  function draw() {
    const value = query.value.trim().toLowerCase();
    const found = items.filter(name => name.toLowerCase().includes(value));
    summary.textContent = deckT("{0} / {1} 个模型", found.length, items.length);
    choices.replaceChildren(...found.slice(0,80).map(name =>
      choose ? control('choose-model',name,()=>choose(name)) : el('code',{},name)));
    if (found.length > 80) choices.append(hint(deckT("仅列出前 80 项，请输入模型名筛选。")));
  }
  if (items.length > 8) output.append(query);
  output.append(summary, choices);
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
  busy: deckT("本池正在处理其他请求，请稍后再试。"),
  unconfirmed: deckT("结果待核对。请先核实当前状态，不要重复提交。"),
  unavailable: deckT("暂时无法读取，请核对权限和服务状态。"),
};

export function show({root, active, slug, pool, tool, key}) {
  const feedback = el('p', {role:'status', class:'tool-feedback'});
  const body = el('div', {class:'tool-content'});
  root.replaceChildren(body, feedback);
  let busy = false;
  let sequence = 0;
  function render(...nodes) {
    if (!active()) return;
    sequence++;
    feedback.textContent = '';
    body.replaceChildren(...nodes.filter(Boolean));
    els.modalBody.scrollTop = 0;
    (body.querySelector('input:not([readonly]),select,textarea,button') || els.modalClose).focus({preventScroll:true});
  }
  // Destructive actions and tests always review the exact selection. The
  // browser never substitutes a fresh ref, a new ticket or another pool.
  function review(title, detail, action, accept, danger=false) {
    if (!active() || busy) return;
    const previous = body.firstElementChild;
    const row = el('div',{class:'tool-review'},
      el('strong',{},title), hint(detail),
      line(control('cancel',deckT("取消"),()=>{
        if (!busy) render(previous);
      }), control('confirm',action,()=>{ if (!busy && row.isConnected) accept(); },danger?'tool-danger':'btn-primary')));
    render(row);
  }
  async function send(action, data, complete, write=false, draft=null) {
    if (busy || !active()) return;
    const turn = sequence;
    busy = true;
    body.inert = true;
    feedback.textContent = deckT("正在处理…");
    if (write) modalMutationPending = els.modalClose.disabled = true;
    let answer, error, correctable;
    try {
      const reveal = action === 'reveal';
      const path = '/ops-pool-api/' + slug + (reveal ? '/keys/reveal' : '/upstream');
      const payload = reveal ? {pool,...data} : {pool,action,...data};
      const response = await fetchWithTimeout(path,{
        method:'POST',headers:{'Content-Type':'application/json'},cache:'no-store',body:JSON.stringify(payload),
      }, 20000);
      const result = response.data?.result;
      if (!response.ok || !response.data?.ok || !result) {
        correctable = ['invalid','key','name'].includes(result?.reason);
        error = reasons[result?.reason] || (response.status === 403 ? reasons.denied :
          write ? reasons.unconfirmed : reasons.unavailable);
      } else answer = result;
    } catch {
      error = write ? reasons.unconfirmed : reasons.unavailable;
    } finally {
      busy = false;
      body.inert = false;
      if (write && root.isConnected) modalMutationPending = els.modalClose.disabled = false;
    }
    if (!active() || sequence !== turn) return;
    feedback.textContent = '';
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
  function test(action, args, who) {
    const draft = action === 'test' ? body.firstElementChild : null;
    void send(action,args,preview=>{
      if (!preview.model || !preview.ticket) return outcome(reasons.unavailable);
      review(who + ' · ' + preview.model,deckT("将使用该凭据向所示模型发送一次简短请求，可能计费。不会自动重试。"),
        deckT("确认测试"),()=>{
          void send(action,{...args,ticket:preview.ticket},r=>{
            if (r.tested !== true || r.model !== preview.model) return outcome(reasons.unconfirmed);
            outcome(deckT("{0} 的测试请求已成功。",r.model),draft);
          },true);
        });
    });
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
    ['models','testSaved','providers'].some(deckAllows);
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
    if (deckAllows('testSaved') && deckFeature('billing') && !disabled && !item.protected)
      controls.push(control('account-test',deckT("测试"),()=>test('accountTest',{ref},name)));
    if (deckAllows('accounts')) {
      if (!item.protected && typeof item.priority === 'number')
        controls.push(control('account-edit',deckT("编辑"),()=>accountEditor(item)));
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
  function providerEditor(rows, item=null, append=false) {
    const creating = !item;
    const edit = deckAllows('providers');
    const model = modelInput();
    const models = el('textarea',{name:'models',rows:3,autocomplete:'off',spellcheck:'false',maxlength:41216,
      placeholder:deckT("每行一个模型 ID，或用逗号分隔。")});
    const types = deckOptions.providerForms;
    const select = el('select',{name:'type'},...types.map(t=>el('option',{value:t.id},t.name)));
    const key = input('apiKey',{type:'password',autocomplete:'new-password',maxlength:1024,autocapitalize:'none'});
    const title = input('name',{maxlength:80});
    const heading = label(deckT("组名"),title);
    const info = hint('');
    const modelHint = hint('');
    const picker = el('div');
    const choices = () => models.value.split(/[\s,，]+/u).filter(Boolean);
    const current = () => types.find(t=>t.id === select.value);
    if (item) {
      select.value = item.type;
      select.disabled = true;
      models.value = item.models.join('\n');
      models.readOnly = item.count > 1 || item.models.length > 256;
    }
    function updateType() {
      const type = current();
      info.textContent = type.base;
      heading.hidden = !creating || !edit || !type.group;
      if (creating) title.value = type.group ? type.name : '';
      modelHint.textContent = item?.count > 1 ? deckT("同组多把 Key 共用模型列表。这里只更换当前 Key。")
        : models.readOnly ? deckT("模型超过 256 个。这里只更换 Key，保留现有模型。")
        : type.group ? deckT("至少添加一个模型。") : deckT("留空使用供应商默认模型。");
      picker.replaceChildren();
    }
    updateType();
    select.onchange = () => {
      // Never take a key or selected model along to a different host.
      key.value = models.value = model.value = feedback.textContent = '';
      updateType();
      key.focus();
    };
    key.oninput = () => { picker.replaceChildren(); feedback.textContent = ''; };
    model.oninput = () => { feedback.textContent = ''; };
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
    function selectModel(name) {
      model.value = name;
      if (edit && !append && !models.readOnly) {
        const selected = new Set(choices());
        selected.add(name);
        models.value = [...selected].join('\n');
      }
      feedback.textContent = deckT("已选 {0}", name);
    }
    const canSelect = deckAllows('test') || (edit && !append && !models.readOnly);
    model.placeholder = deckT("要测试的模型 ID");
    const probe = line(
      deckAllows('models') ? control('fetch-models',deckT("获取模型"),()=>{
        if (!required()) return;
        void send('models',{type:select.value,key:key.value.trim()},result=>{
          picker.replaceChildren(modelList(result.models,canSelect ? selectModel : null));
        });
      }) : null,
      deckAllows('test') ? model : null,
      deckAllows('test') ? control('try-model',deckT("测试手填 Key"),()=>{
        if (required() && model.reportValidity() && labelsSafe([model.value.trim()]))
          test('test',{type:select.value,key:key.value.trim(),model:model.value.trim()},current().name);
      }) : null
    );
    function save() {
      if ((creating || append) && !required()) return;
      const secret = key.value.trim();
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
        if (!unchanged && ((current().group && !values.models.length) || new Set(values.models).size !== values.models.length ||
            values.models.length > 256)) {
          feedback.textContent = deckT("请核对必填项和重复项，最多填写 256 个模型。");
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
      const changeText = append ? deckT("在组内新增一把 Key，共用现有模型。")
        : creating ? deckT("新增一把供应商 Key。")
        : secret ? deckT("更换选中的供应商 Key。") : deckT("保留原 Key，更新模型。");
      const countText = append ? '' : values.models === null ? deckT("保留现有模型。")
        : deckT("指定模型 {0} 个。",values.models.length);
      change(action,values,(item ? rowTitle(item) : values.name || current().name) + ' · ' + current().base,
        changeText + ' ' + countText + ' ' + deckT("保存会影响本池请求分配。"));
    }
    render(el('div',{class:'tool-form'},
      item ? el('strong',{},rowTitle(item)) : null,
      label(deckT("供应商"),select),info, heading,
      label(creating || append ? deckT("供应商 Key") : deckT("新 Key（留空保留原值）"),key),
      probe?.childElementCount ? probe : null, picker,
      edit && !append ? label(deckT("转发模型"),models) : null,
      edit && !append ? modelHint : null,
      line(canList() ? back() : null,edit ? control('provider-review',deckT("核对修改"),save,'btn-primary') : null)));
  }

  const rowTitle = item => item.name + (item.groupNumber ? ' · ' + deckT("第 {0} 组",item.groupNumber) : '') +
    (item.count > 1 ? ' · #' + item.position : '') +
    (item.suffix ? ' · ••••' + item.suffix : '');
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
    if (fetch) void send('savedModels',{ref:item.ref},result=>picker.replaceChildren(modelList(result.models,select)));
    else if (item.models?.length) picker.append(modelList(item.models,select));
  }
  function providerRow(item, rows) {
    const actions = [];
    if (!item.disabled && deckAllows('models'))
      actions.push(control('provider-models',deckT("获取模型"),()=>savedEditor(item,true)));
    if (!item.disabled && deckAllows('testSaved'))
      actions.push(control('provider-test',deckT("测试"),()=>savedEditor(item,false)));
    if (deckAllows('providers')) {
      actions.push(control('provider-reveal',deckT("查看完整 Key"),()=>void send('providerReveal',{ref:item.ref},result=>displaySecret(result,rowTitle(item)))));
      actions.push(control('provider-edit',deckT("编辑"),()=>providerEditor(rows,item)));
      if (item.position === 1)
        actions.push(control('provider-append',deckT("同组加 Key"),()=>providerEditor(rows,item,true)));
      actions.push(control('provider-delete',deckT("删除"),()=>change('providerDelete',{ref:item.ref},rowTitle(item),
        item.count === 1 ? deckT("将删除本组最后一把 Key 及其供应商组。")
          : deckT("只删除选中的 Key。同组其他 Key 将保留。"),true)));
    }
    const info = deckOptions.providerForms.find(t=>t.id === item.type);
    return detail(rowTitle(item),[info.name,item.disabled ? deckT("已停用") : null,
      item.models?.length ? deckT("{0} 个模型",item.models.length) : null].filter(Boolean).join(' · '),actions);
  }

  // Keep the filter only in this dialog. Reopening the list still reads
  // current grants and credentials, including after an edit or a deletion.
  let filterText = '';
  function inventory() {
    const providers = tool === 'providers';
    if (!canList()) return providerEditor({});
    void send(tool,{},result=>{
      const rows = result[tool];
      if (providers && result.modelGroups) {
        for (const row of rows) {
          if (Number.isInteger(row.modelGroup)) row.models = result.modelGroups[row.modelGroup];
        }
      }
      const add = providers && (deckAllows('providers') || deckAllows('models') || deckAllows('test'))
        ? control('provider-add',deckAllows('providers') ? deckT("添加供应商") : deckT("手填 Key"),
          ()=>providerEditor(result),'btn-primary') : null;
      const filterLabel = providers ? deckT("筛选名称或供应商")
        : deckAllows('accounts') ? deckT("筛选名称、备注或状态") : deckT("筛选名称或状态");
      const filter = input('filter',{type:'search',value:filterText,placeholder:filterLabel,'aria-label':filterLabel});
      const items = el('div',{class:'tool-results'});
      const count = el('small',{role:'status'});
      const searchable = rows.length > 5 || !!filterText;
      const names = new Map(deckOptions.providerForms?.map(t=>[t.id,t.name]));
      const searchText = row => providers ? [rowTitle(row),names.get(row.type),row.type] :
        [row.name,row.provider,row.note,accountState(row)];
      function draw() {
        filterText = filter.value;
        const query = filterText.trim().toLowerCase();
        const found = query ? rows.filter(row=>searchText(row).join(' ').toLowerCase().includes(query)) : rows;
        items.replaceChildren();
        let shown = 0;
        const more = control('more',deckT("显示更多"),()=>appendRows(true));
        function appendRows(focus=false) {
          more.remove();
          const next = found.slice(shown,shown+40).map(row=>providers ? providerRow(row,result) : accountRow(row));
          items.append(...next);
          shown += next.length;
          count.textContent = deckT("已显示 {0} / {1} 项",shown,found.length);
          if (shown < found.length) items.append(more);
          if (focus) next[0]?.querySelector('button')?.focus({preventScroll:true});
        }
        appendRows();
        if (!found.length) items.append(hint(query ? deckT("没有符合条件的记录。") : deckT("暂无可显示的记录。")));
      }
      filter.oninput = draw;
      draw();
      render(el('div',{class:'tool-form'},line(searchable ? filter : null,add),searchable ? count : null,
        result.skipped ? hint(deckT("{0} 项自定义或未能确认的配置仅由总管理员处理。",result.skipped)) : null,items));
    });
  }
  if (tool === 'key') {
    els.modalSubtitle.textContent = [poolDefinitions[slug].name,key.alias,key.maskedKey].filter(Boolean).join(' · ');
    void send('reveal',{keyId:key.id,memberId:key.memberId || null,memberVersion:key.memberVersion ?? null},displaySecret);
  } else inventory();
}
