/* Keep an existing CPA/Billing UI under the authenticated pool's URL prefix. */
(() => {
  'use strict';

  const pool = /^\/pool-native\/([a-z][a-z0-9-]{0,35})\//.exec(window.location.pathname)?.[1];
  if (!pool) throw new Error('Native CPA management is missing its pool scope');

  let english = false;
  try { english = localStorage.getItem('cpa-deck-language') === 'en'; } catch { /* Optional. */ }
  const prefix = `/pool-native/${pool}`;
  const nativePath = /^\/v[08]\/(?:management(?:\/|$)|resource\/plugins\/cpa-key-billing(?:\/|$))/;

  function scopedUrl(input) {
    const target = new URL(input, document.baseURI);
    if (target.origin === location.origin && target.pathname === '/v1/models') {
      target.pathname = '/ops-pool-api/' + pool + '/models';
      return target.href;
    }
    if (nativePath.test(target.pathname)) {
      if (target.origin !== window.location.origin) {
        throw new Error('Native CPA management requests must use this authenticated portal');
      }
      target.pathname = prefix + target.pathname;
      return target.href;
    }
    return input;
  }

  const billing = location.pathname === prefix + '/v0/resource/plugins/cpa-key-billing/ui';
  // The native Billing plugin accepts the portal session inside CPAMC.
  if (billing && window.parent === window && !location.search && (!location.hash || location.hash === '#admin/keys')) {
    location.replace(prefix + '/management.html#/plugin-pages/cpa-key-billing/0');
    return;
  }

  // Older CPAMC builds omit If-Match on provider edits. Pin the first
  // strong ETag on this page until a successful write or page reload.
  // Background reads must not rebase an unsaved form onto newer data.
  const config = location.origin + prefix + '/v8/management/config';
  let revision, generation = 0;
  function track(method, target) {
    const url = new URL(target, document.baseURI).href;
    const read = method.toUpperCase() === 'GET' && url === config;
    const write = /^(PUT|PATCH|DELETE)$/i.test(method) &&
      (url === config || url === config + '.yaml' || url.startsWith(config + '/'));
    if (!read && !write) return;
    const start = generation;
    return {
      condition: write && url.startsWith(config + '/api-keys/') && revision,
      complete(status, etag) {
        if (start !== generation || status < 200 || status >= 300) return;
        if (write) {
          generation++;
          revision = undefined;
        } else if (!revision && /^"[0-9a-f]{64}"$/.test(etag)) {
          revision = etag;
        }
      },
    };
  }
  const originalOpen = XMLHttpRequest.prototype.open;
  const originalHeader = XMLHttpRequest.prototype.setRequestHeader;
  const originalSend = XMLHttpRequest.prototype.send;
  const pending = new WeakMap();
  XMLHttpRequest.prototype.open = function (method, url, ...args) {
    const target = scopedUrl(url);
    const result = originalOpen.call(this, method, target, ...args);
    const request = track(method, target);
    pending.set(this, request);
    if (request) this.addEventListener('load', () => {
      if (pending.get(this) === request) request.complete(this.status, this.getResponseHeader('ETag'));
    }, {once:true});
    return result;
  };
  XMLHttpRequest.prototype.setRequestHeader = function (name, value) {
    const request = pending.get(this);
    if (request && name.toLowerCase() === 'if-match') request.condition = undefined;
    return originalHeader.call(this, name, value);
  };
  XMLHttpRequest.prototype.send = function (...args) {
    const condition = pending.get(this)?.condition;
    if (condition) originalHeader.call(this, 'If-Match', condition);
    return originalSend.apply(this, args);
  };

  const originalFetch = window.fetch;
  window.fetch = function (input, init) {
    if (input instanceof Request) {
      const url = scopedUrl(input.url);
      if (url !== input.url) {
        // Forward the original Fetch options, including a body when present.
        const options = {
          method: input.method,
          headers: input.headers,
          body: input.body,
          mode: input.mode,
          credentials: input.credentials,
          cache: input.cache,
          redirect: input.redirect,
          referrer: input.referrer,
          referrerPolicy: input.referrerPolicy,
          integrity: input.integrity,
          keepalive: input.keepalive,
          signal: input.signal,
          ...init,
        };
        if (options.body instanceof ReadableStream) options.duplex = 'half';
        init = options;
        input = url;
      }
    } else {
      input = scopedUrl(input);
    }
    const url = input instanceof Request ? input.url : String(input);
    const method = init?.method || input.method || 'GET';
    const request = track(method, url);
    if (request?.condition) {
      const headers = new Headers(init?.headers || input.headers);
      if (!headers.has('If-Match')) headers.set('If-Match', request.condition);
      init = {...init, headers};
    }
    const response = originalFetch.call(this, input, init);
    if (request) return response.then(value => {
      request.complete(value.status, value.headers.get('ETag'));
      return value;
    });
    return response;
  };

  // The original native pages used distinct port origins. Preserve their
  // storage separation when several pools share one HTTPS origin.
  for (const property of ['localStorage', 'sessionStorage']) {
    const namespace = `cpa-native:${pool}:`;
    try {
      const storage = window[property];
      const keys = () => Array.from({ length: storage.length }, (_, index) => storage.key(index))
        .filter(key => key?.startsWith(namespace));
      const scoped = {
        getItem: key => billing && property === 'localStorage' && key === 'cli-proxy-auth'
          ? JSON.stringify({state: {managementKey: 'ops-portal-session'}})
          : storage.getItem(namespace + key),
        setItem: (key, value) => storage.setItem(namespace + key, value),
        removeItem: key => storage.removeItem(namespace + key),
        key: index => keys()[index]?.slice(namespace.length) ?? null,
        clear: () => keys().forEach(key => storage.removeItem(key)),
      };
      const isolated = new Proxy(scoped, {
        get(target, key) {
          if (key === 'length') return keys().length;
          return Reflect.has(target, key) || typeof key !== 'string'
            ? Reflect.get(target, key)
            : target.getItem(key) ?? undefined;
        },
        set(target, key, value) {
          if (typeof key !== 'string' || Reflect.has(target, key) || key === 'length') return false;
          target.setItem(key, value);
          return true;
        },
        deleteProperty(target, key) {
          if (typeof key !== 'string' || Reflect.has(target, key)) return false;
          target.removeItem(key);
          return true;
        },
      });
      Object.defineProperty(window, property, { configurable: true, value: isolated });
    } catch (error) {
      // Block loading the legacy app if its pool-specific storage cannot be
      // isolated. Modern supported browsers expose configurable properties.
      document.open();
      document.write(english
        ? '<p lang="en">Cannot isolate this pool’s management session. Sign in using another browser.</p>'
        : '<p lang="zh-CN">无法隔离此池的管理会话，请使用其他浏览器登录。</p>');
      document.close();
      throw error;
    }
  }
  // Let the original form initialise its own store. Only a non-secret marker
  // reaches the native UI. A failed attempt never loops or overwrites user input.
  if (location.pathname === prefix + '/management.html') {
    const observer = new MutationObserver(start);
    function start() {
      const field = document.querySelector('input[name="cpa-management-key"]');
      if (!field?.form || field.readOnly || field.disabled || field.value) return;
      observer.disconnect();
      const form = field.form;
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(field, 'ops-portal-session');
      field.dispatchEvent(new Event('input', {bubbles: true}));
      requestAnimationFrame(() => {
        if (form.isConnected && field.value === 'ops-portal-session') form.requestSubmit();
      });
    }
    observer.observe(document.documentElement, {subtree:true, childList:true, attributes:true, attributeFilter:['readonly','disabled']});
    setTimeout(() => observer.disconnect(), 20000);
    start();
  }
})();
