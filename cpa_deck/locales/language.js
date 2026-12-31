'use strict';

// Prepended to the three entry points by assets.py. No external script or translation API.
const deckLocale = (() => {
  const phrases = /* ENGLISH */ {};
  const storageKey = 'cpa-deck-language';
  const allowed = value => value === 'en' || value === 'zh';
  const params = new URL(location.href).searchParams;
  const requested = params.get('lang');
  let stored;
  try { stored = localStorage.getItem(storageKey); } catch { /* Storage is optional. */ }
  let language = allowed(requested) ? requested : allowed(stored) ? stored : 'zh';
  function remember() {
    try { localStorage.setItem(storageKey, language); } catch { /* Keep the URL fallback. */ }
  }
  if (allowed(requested)) remember();

  const has = key => Object.hasOwn(phrases, key);
  const text = withLabels(null);
  function withLabels(labels) {
    return (key, ...values) => {
      const source = labels && Object.hasOwn(labels, key) ? labels : phrases;
      const template = language === 'en' && Object.hasOwn(source, key) ? source[key] : key;
      return format(template, values);
    };
  }
  function format(template, values) {
    if (language === 'en' && template.includes('[s]')) {
      template = template.replace(/\{(\d+)\} ([\w -]+?)\[s\]/g,
        (token, index, word) => '{' + index + '} ' + word + (Number(values[index]) === 1 ? '' : 's'));
    }
    return template.replace(/\{(\d+)\}/g, (token, index) =>
      Number(index) < values.length ? String(values[index]) : token);
  }

  // Match known message templates without compiling patterns from server data.
  const patterns = Object.keys(phrases).filter(key => key.includes('{0}') && /[\u3400-\u9fff]/.test(key))
    .sort((a,b) => b.length - a.length).map(key => [key, key.split(/\{\d+\}/)]);
  function formatMessage(value, depth = 0) {
    if (language !== 'en' || typeof value !== 'string' || !/[\u3400-\u9fff]/.test(value)) return value;
    const key = value.trim();
    if (has(key)) return phrases[key];
    if (depth > 2 || key.length > 2048) return value;
    for (const [template, parts] of patterns) {
      if (!key.startsWith(parts[0]) || !key.endsWith(parts.at(-1))) continue;
      const args = [];
      let offset = parts[0].length;
      for (let i = 1; i < parts.length; i++) {
        const part = parts[i];
        const end = i === parts.length - 1 ? key.length - part.length : key.indexOf(part, offset);
        if (end <= offset) break;
        args.push(key.slice(offset, end));
        offset = end + part.length;
      }
      if (args.length === parts.length - 1) {
        return text(template, ...args.map(arg => formatMessage(arg, depth+1)));
      }
    }
    if (key.includes(' · ')) return key.split(' · ').map(part => formatMessage(part, depth+1)).join(' · ');
    if (key.includes('；')) return key.split('；').map(part => formatMessage(part, depth+1)).join('. ');
    return value;
  }

  // Only localize system display fields. Do not translate identifiers, access decisions,
  // user-supplied aliases, notes, model names, credentials or data sent back to a server.
  const messages = new Set([
    'title', 'detail', 'error', 'message', 'statusText', 'reason', 'hint', 'description',
    'suggestion', 'confirm', 'lastError', 'aggregationNote', 'moneySourceLabel',
    'freshness', 'planLabel', 'reasoningSource', 'access', 'advice', 'statusLabel',
    'coverageNote', 'help', 'actionLabel', 'warning', 'explanation', 'notice', 'keyOperationsHelp',
  ]);
  const systemLabels = new Set([
    'categories', 'lastError', 'freshness', 'primary', 'secondary', 'windows', 'plans',
    'checks', 'steps', 'interfaces', 'extraWindows', 'additionalWindows',
  ]);
  function payload(data, demo = false) {
    if (language !== 'en' || !data) return data;
    demo = demo || data.demo === true || data.capabilities?.demo === true;
    function visit(record, level, parent) {
      if (!record || typeof record !== 'object' || level > 12) return;
      if (Array.isArray(record)) {
        for (const item of record) visit(item, level + 1, parent);
        return;
      }
      for (const field of Object.keys(record)) {
        const value = record[field];
        if (typeof value === 'object') {
          if (!['links','capabilities','policy','config','headers'].includes(field)) visit(value, level + 1, field);
          continue;
        }
        if (typeof value !== 'string' || !/[\u3400-\u9fff]/.test(value)) continue;
        if (demo && ['name','fullname','scope','poolName','displayName'].includes(field)) {
          record[field] = formatMessage(value).replace(/^示例成员\s*(\d+)$/, 'Sample member $1');
        } else if (messages.has(field)
          || (field === 'label' && (systemLabels.has(parent) || 'windowSeconds' in record ||
            (record.model === null && value === '未记录模型')))
          || (field === 'note' && ['recentHealth', 'capacity'].includes(parent))
          || (field === 'summary' && (parent === 'jobs' || parent === 'detail' ||
            ('publicUrl' in record && value.startsWith('已配置 · ')) ||
            ('checks' in record && !record.publicSlug && !record.slug)))
          || (field === 'name' && 'checks' in record && !record.publicSlug && !record.slug)) {
          record[field] = formatMessage(value);
        }
      }
    }
    visit(data, 0, '');
    return data;
  }

  // Capture static markup once, before any account or model data has been rendered.
  const staticLabels = [];
  const languageControl = document.querySelector('[data-deck-language]');
  const themeControl = document.querySelector('[data-deck-theme]');
  if (themeControl) {
    const key = 'cpa-deck-theme';
    const preferred = window.matchMedia?.('(prefers-color-scheme: dark)');
    function select(value) {
      const choice = ['light','dark'].includes(value) ? value : 'system';
      themeControl.value = choice;
      document.documentElement.dataset.theme = choice === 'system'
        ? (preferred?.matches ? 'dark' : 'light') : choice;
      themeControl.closest('label').dataset.choice = choice;
      themeControl.title = text('外观') + ' · ' + text(themeControl.selectedOptions[0].dataset.label);
    }
    for (const option of themeControl.options) option.dataset.label = option.textContent;
    let initial;
    try { initial = localStorage.getItem(key); } catch { /* Use the system setting. */ }
    select(initial);
    themeControl.addEventListener('change', () => {
      select(themeControl.value);
      try { localStorage.setItem(key, themeControl.value); } catch { /* Current tab only. */ }
    });
    preferred?.addEventListener?.('change', () => {
      if (themeControl.value === 'system') select('system');
    });
    window.addEventListener('storage', event => {
      if (event.key === key || event.key === null) select(event.newValue);
    });
    staticLabels.push(() => select(themeControl.value));
  }
  const tree = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = tree.nextNode(); node; node = tree.nextNode()) {
    const key = node.data.trim();
    if (!key || !has(key) || node.parentElement.closest('script,style,[data-deck-language],[data-custom-label]')) continue;
    const source = node.data;
    staticLabels.push(() => {
      if (node.isConnected) node.data = source.replace(key, () => text(key));
    });
  }
  for (const node of document.querySelectorAll('[aria-label],[title],[placeholder],[alt],[aria-description]')) {
    for (const attr of ['aria-label','title','placeholder','alt','aria-description']) {
      const key = node.getAttribute(attr);
      if (key && has(key)) staticLabels.push(() => node.setAttribute(attr, text(key)));
    }
  }
  const baseTitle = document.title;
  const tag = () => language === 'en' ? 'en-US' : 'zh-CN';
  function renderStatic() {
    document.documentElement.lang = tag();
    document.title = text(baseTitle);
    for (const update of staticLabels) update();
    if (languageControl) {
      const en = language === 'en';
      languageControl.textContent = en ? '中文' : 'EN';
      languageControl.lang = en ? 'zh-CN' : 'en';
      languageControl.title = en ? '切换到简体中文' : 'Switch to English';
      languageControl.setAttribute('aria-label', languageControl.title);
    }
  }
  renderStatic();

  let updateView, beforeReload;
  languageControl?.addEventListener('click', () => {
    if (document.querySelector('dialog[open], #modalBackdrop.open')) return;
    language = language === 'en' ? 'zh' : 'en';
    remember();
    const next = new URL(location.href);
    next.searchParams.set('lang', language);
    if (updateView) {
      history.replaceState(history.state, '', next.href);
      renderStatic();
      updateView();
    } else {
      // Admin navigation verifies Access again and never replays an operation.
      const state = beforeReload?.();
      if (state) {
        try {
          history.replaceState(state, '', next.href);
          location.reload();
          return;
        } catch { /* A fresh navigation also works with restricted history. */ }
      }
      location.replace(next.href);
    }
  });
  return Object.freeze({
    text, withLabels, payload, message:formatMessage,
    dateTime(options) {
      try { return new Intl.DateTimeFormat(tag(), options); }
      catch (error) {
        if (!(error instanceof RangeError) || !options.timeZone) throw error;
        // Browser zone data can lag behind the server. Label every fallback.
        return new Intl.DateTimeFormat(tag(), {...options, timeZone:'UTC', timeZoneName:'short'});
      }
    },
    get english() { return language === 'en'; },
    get tag() { return tag(); },
    get accessRule() { return document.querySelector('[data-access-rule]')?.textContent || text('本应用的 Access 规则'); },
    onChange(callback) { updateView = callback; },
    beforeReload(callback) { beforeReload = callback; },
    link(path) {
      if (!path || (language === 'zh' && !allowed(requested))) return path;
      const url = new URL(path, location.href);
      url.searchParams.set('lang', language);
      return url.origin === location.origin ? url.pathname + url.search + url.hash : url.href;
    },
  });
})();

function deckT(key, ...args) {
  return deckLocale.text(key, ...args);
}
