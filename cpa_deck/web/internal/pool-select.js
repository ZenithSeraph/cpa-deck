'use strict';
let accessRead;
async function loadAccess() {
  if (document.hidden) return;
  const status = document.getElementById('accessStatus');
  const list = document.getElementById('authorizedPools');
  clearAccess();
  const request = accessRead = new AbortController();
  const timer = setTimeout(() => request.abort(), 8000);
  let denied = false;
  status.classList.remove('bad');
  status.textContent = deckT("正在读取权限…");
  try {
    const response = await fetch('/ops-access', {
      cache: 'no-store', credentials: 'same-origin', redirect: 'manual',
      signal: request.signal,
    });
    if (accessRead !== request) return;
    if (response.type === 'opaqueredirect') {
      try {
        if (!sessionStorage.getItem('cpa-ops-access-redirect')) {
          sessionStorage.setItem('cpa-ops-access-redirect', '1');
          location.reload();
          return;
        }
      } catch { /* Allow manual navigation without storage. */ }
      const login = document.createElement('a');
      login.href = deckLocale.link('/');
      login.textContent = deckT("重新登录");
      status.replaceChildren(login);
      return;
    }
    denied = response.status === 401 || response.status === 403;
    if (!response.ok) throw new Error();
    const data = deckLocale.payload(await response.json().catch(() => null));
    if (accessRead !== request) return;
    if (data?.ok !== true || !['full-admin', 'pool-admin'].includes(data.role) || !Array.isArray(data.pools)) throw new Error();
    const pools = [];
    const seen = new Set();
    for (const pool of data.pools) {
      if (typeof pool?.slug !== 'string' || !/^[a-z][a-z0-9-]{0,47}$/.test(pool.slug) ||
          typeof pool.name !== 'string' || !pool.name.trim() || pool.name.length > 120 ||
          pool.role !== 'admin' || seen.has(pool.slug)) throw new Error();
      seen.add(pool.slug);
      const path = deckPages.pool(pool.slug, data.capabilities, data.role === 'full-admin');
      if (!path) throw new Error();
      pools.push({name:pool.name, path});
    }
    try { sessionStorage.removeItem('cpa-ops-access-redirect'); } catch { /* Storage is optional. */ }
    for (const pool of pools) {
      const heading = document.createElement('h2'); heading.textContent = pool.name;
      const link = document.createElement('a'); link.className = 'pool-choice-link';
      link.href = deckLocale.link(pool.path);
      if (data.role === 'pool-admin' && pools.length === 1 && location.hash === '#enter') {
        location.replace(link.href);
        return;
      }
      const action = document.createElement('span'); action.textContent = deckT("进入工作区 →");
      link.append(heading, action); list.append(link);
    }
    if (data.role === 'full-admin') {
      const admin = document.getElementById('globalLink');
      admin.href = deckLocale.link(deckPages.admin);
      admin.hidden = false;
    }
    if (pools.length && data.accessMode === 'https' && !data.capabilities?.demo && data.capabilities?.accountSecurity === true) {
      const security = document.querySelector('.portal-login-help');
      security.href = deckPages.account;
      security.hidden = false;
    }
    status.textContent = pools.length ? '' : deckT("没有可管理的号池。");
  } catch {
    if (accessRead !== request) return;
    clearAccess();
    const retry = document.createElement('button');
    retry.className = 'btn btn-ghost';
    retry.type = 'button';
    retry.textContent = deckT("重试");
    retry.onclick = loadAccess;
    status.textContent = denied ? deckT("当前没有可用的管理权限。") : deckT("暂时无法读取权限。");
    const home = document.createElement('a');
    home.href = deckLocale.link('/');
    home.textContent = deckT("返回管理入口");
    status.append(' ', retry, ' ', home);
    status.classList.add('bad');
  } finally {
    clearTimeout(timer);
  }
}
function clearAccess() {
  accessRead?.abort();
  accessRead = null;
  for (const link of document.querySelectorAll('.portal-login-help, #globalLink')) {
    link.hidden = true;
    link.removeAttribute('href');
  }
  document.getElementById('authorizedPools').replaceChildren();
}
window.addEventListener('pagehide', clearAccess);
window.addEventListener('pageshow', event => { if (event.persisted && !accessRead) void loadAccess(); });
document.addEventListener('visibilitychange', () => {
  if (document.hidden) clearAccess();
  else void loadAccess();
});
void loadAccess();
