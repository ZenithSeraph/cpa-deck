// Run before the initial Access handler, even if one of the scripts is old.
// No network check, extra asset, stored token or replay of a pending operation.
if (!window.deckShellCheck) {
  window.deckShellCheck = true;
  document.addEventListener('DOMContentLoaded', event => {
    if (typeof deckPages !== 'undefined' && document.getElementById('workspaceBack') &&
        window.workspaceRender?.pages && window.refreshMemberUsage?.pages) return;
    event.stopImmediatePropagation();
    const home = document.createElement('a');
    home.href = '/';
    home.textContent = document.documentElement.lang === 'en'
      ? 'The page files do not match. Return to CPA Deck.'
      : '页面文件版本不一致。返回管理入口';
    document.body.replaceChildren(home);
    const url = new URL(location.href);
    if (url.searchParams.has('_ops_ui')) return;
    url.searchParams.set('_ops_ui', 'shell');
    location.replace(url.href);
  }, {capture:true, once:true});
}
