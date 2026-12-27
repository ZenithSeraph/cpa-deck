// Sorting and filtering precede pagination. The range holds only offsets,
// so it can also be used by member and upstream account directories.
const directoryPageSize = 40;
function directoryRange(range, count, requested = range.selectedIndex) {
  const pages = Math.ceil(count / directoryPageSize);
  const page = Math.max(0, Math.min(requested, pages - 1));
  range.hidden = pages < 2;
  if (range.dataset.size !== String(count)) {
    range.dataset.size = String(count);
    const options = [];
    for (let i = 0; pages > 1 && i < count; i += directoryPageSize) {
      const last = Math.min(i + directoryPageSize, count);
      options.push(new Option(`${fmtNumber(i+1)}–${fmtNumber(last)}`));
    }
    range.replaceChildren(...options);
  }
  if (pages > 1 && range.selectedIndex !== page) range.selectedIndex = page;
  const start = page * directoryPageSize;
  return {pages, page, start, end:Math.min(count, start + directoryPageSize)};
}

// Both views receive an already scoped, complete window. Only rank the labels
// the caller displays. Filtering must never change the totals or denominators.
const usageRanking = (() => {
  const painted = new WeakMap();
  const restoreRange = new WeakSet();

  function sorted(items, key, name) {
    return items.map(item => {
      const usage = item[key] || {};
      return {item, name:name(item), amount:usageMoney(usage).amount ?? -1, requests:Number(usage.requests || 0)};
    }).sort((a,b) => b.amount - a.amount || b.requests - a.requests || labelOrder.compare(a.name,b.name));
  }

  function controls() {
    return `<div class="rank-tools">
      <input type="search" data-rank-search maxlength="80" autocomplete="off" spellcheck="false" aria-label="${deckT("筛选使用者")}" placeholder="${deckT("筛选使用者")}">
      <output aria-live="polite"></output>
      <select data-rank-range aria-label="${deckT("显示的名次")}"></select>
      <small hidden>${deckT("筛选只影响名单，合计和占比仍按完整时段计算。")}</small>
    </div>`;
  }

  function navigation() {
    return `<div class="rank-pages">
      <button type="button" data-rank-step="-1">${deckT("上一页")}</button>
      <span></span>
      <button type="button" data-rank-step="1">${deckT("下一页")}</button>
    </div>`;
  }

  // Carry only the two controls across a refresh of the same window.
  // Never serialize searches into stored preferences, URLs or HTML.
  function capture(root) {
    const tools = root?.querySelector('.rank-tools');
    if (!tools) return null;
    const input = tools.querySelector('input');
    const caret = input === document.activeElement ? [input.selectionStart, input.selectionEnd] : null;
    return {query:input.value, page:tools.dataset.page, caret,
      rangeFocus:tools.querySelector('select') === document.activeElement};
  }

  // Keep only a filter and an offset across a missing model. Its rows,
  // totals and keyboard focus must disappear with the unavailable report.
  function suspended(state) {
    return state && (state.query || Number(state.page)) ? {query:state.query, page:state.page} : null;
  }

  function retain(state, root) {
    if (!state) return;
    const table = root.querySelector('[data-rank-table]');
    if (!table) return;
    // A live window can shrink past the cut-off while someone is typing.
    if (!root.querySelector('.rank-tools') && (state.query || state.caret || state.rangeFocus)) {
      table.insertAdjacentHTML('beforebegin', controls());
      table.insertAdjacentHTML('afterend', navigation());
    }
    const tools = root.querySelector('.rank-tools');
    if (!tools) return;
    const input = tools.querySelector('input');
    if (input.value !== state.query) input.value = state.query;
    tools.dataset.page = state.page || '0';
    if (state.rangeFocus) restoreRange.add(tools);
    if (state.caret && document.activeElement !== input) {
      input.focus({preventScroll:true});
      input.setSelectionRange(...state.caret);
    }
  }

  function mount(root, items, key, name, render) {
    const tools = root.querySelector('.rank-tools');
    if (!tools) return;
    const input = tools.querySelector('input');
    const range = tools.querySelector('select');
    const output = tools.querySelector('output');
    const rows = root.querySelector('[data-rank-rows]');
    const pages = root.querySelector('.rank-pages');
    const [prev,next] = pages.querySelectorAll('button');
    const normalize = value => String(value).normalize('NFKC').toLocaleLowerCase(deckLocale.tag);
    const entries = sorted(items, key, name);
    for (const entry of entries) entry.search = normalize(entry.name);
    let matched;
    function show(requested, jump = false, resetScroll = true) {
      const count = matched.length;
      const {pages:total, page, start, end} = directoryRange(range, count, requested);
      tools.dataset.page = String(page);
      prev.disabled = page === 0;
      next.disabled = page + 1 >= total;
      pages.hidden = total < 2;
      const position = pages.querySelector('span');
      const label = deckT("第 {0} / {1} 页", fmtNumber(page + 1), fmtNumber(total));
      if (position.textContent !== label) position.textContent = label;
      const markup = matched.slice(start, end).map(entry => render(entry.item)).join('');
      if (painted.get(rows) !== markup) {
        rows.innerHTML = markup;
        painted.set(rows, markup);
      }
      rows.closest('[data-rank-table]').hidden = count === 0;
      if (resetScroll) rows.scrollTop = 0;
      if (jump) {
        range.focus({preventScroll:true});
        tools.scrollIntoView({block:'start'});
      }
    }
    function filter(page, resetScroll) {
      const terms = normalize(input.value).trim().split(/\s+/).filter(Boolean);
      matched = terms.length ? entries.filter(entry => terms.every(term => entry.search.includes(term))) : entries;
      const count = matched.length;
      const label = !count ? deckT("没有匹配的使用者。")
        : terms.length ? deckT("{0} / {1} 条", fmtNumber(count), fmtNumber(items.length))
        : deckT("共 {0} 条", fmtNumber(items.length));
      if (output.textContent !== label) output.textContent = label;
      tools.querySelector('small').hidden = !terms.length;
      show(page, false, resetScroll);
    }
    input.oninput = () => filter(0);
    range.onchange = () => show(range.selectedIndex);
    prev.onclick = () => show(range.selectedIndex - 1, true);
    next.onclick = () => show(range.selectedIndex + 1, true);
    filter(Number(tools.dataset.page || 0), false);
    if (restoreRange.delete(tools)) (range.hidden ? input : range).focus({preventScroll:true});
  }
  return {sorted, controls, navigation, capture, suspended, retain, mount};
})();
