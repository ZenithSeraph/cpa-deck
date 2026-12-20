'use strict';
let accessRead;
async function loadAccess() {
  const status = document.getElementById('accessStatus');
  const list = document.getElementById('authorizedPools');
  accessRead?.abort();
  const request = accessRead = new AbortController();
  list.replaceChildren();
  document.getElementById('globalLink').hidden = true;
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
      login.href = location.href;
      login.textContent = deckT("重新登录");
      status.replaceChildren(login);
      return;
    }
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = deckLocale.payload(await response.json().catch(() => null));
    if (accessRead !== request) return;
    if (!data) throw new Error(deckT("权限未确认"));
    if (data.ok !== true || !['full-admin', 'pool-admin'].includes(data.role) || !Array.isArray(data.pools)) throw new Error(deckT("权限未确认"));
    document.querySelector('.portal-login-help').hidden = !!data.capabilities?.standalone;
    const pools = [];
    const seen = new Set();
    for (const pool of data.pools) {
      if (typeof pool?.slug !== 'string' || !/^[a-z][a-z0-9-]{0,47}$/.test(pool.slug) ||
          typeof pool.name !== 'string' || !pool.name.trim() || pool.name.length > 120 ||
          pool.role !== 'admin' || seen.has(pool.slug)) throw new Error(deckT("权限未确认"));
      seen.add(pool.slug);
      pools.push(pool);
    }
    try { sessionStorage.removeItem('cpa-ops-access-redirect'); } catch { /* Storage is optional. */ }
    for (const pool of pools) {
      const heading = document.createElement('h2'); heading.textContent = pool.name;
      const link = document.createElement('a'); link.className = 'pool-choice-link';
      link.href = deckLocale.link(`/ops/pools/${pool.slug}/`);
      const action = document.createElement('span'); action.textContent = deckT("进入管理 →");
      link.append(heading, action); list.append(link);
    }
    document.getElementById('globalLink').href = deckLocale.link('/ops/');
    document.getElementById('globalLink').hidden = data.role !== 'full-admin';
    status.classList.remove('bad');
    status.textContent = pools.length ? '' : deckT("没有可管理的号池。");
  } catch (error) {
    if (accessRead !== request) return;
    list.replaceChildren();
    document.getElementById('globalLink').hidden = true;
    status.textContent = deckT("无法读取权限：{0}", error.message);
    status.classList.add('bad');
  }
}
function clearAccess() {
  accessRead?.abort();
  accessRead = null;
  document.getElementById('authorizedPools').replaceChildren();
  document.getElementById('globalLink').hidden = true;
}
window.addEventListener('pagehide', clearAccess);
window.addEventListener('pageshow', event => { if (event.persisted && !accessRead) void loadAccess(); });
document.addEventListener('visibilitychange', () => {
  if (document.hidden) clearAccess();
  else void loadAccess();
});
void loadAccess();
