// Run before the initial Access handler, even if one of the scripts is old.
// No network check, extra asset, stored token or replay of a pending operation.
// An older page can install its own guard before loading the new scripts.
// It cannot tell a modal-only workspace from the dedicated upstream view.
if (!window.deckWorkspaceCheck) {
  window.deckWorkspaceCheck = true;
  window.deckShellCheck = true;
  document.addEventListener('DOMContentLoaded', event => {
    if (typeof deckPages !== 'undefined' && document.getElementById('workspaceBack') &&
        document.getElementById('upstreamView') && typeof renderCurrentSnapshot === 'function' &&
        window.workspaceRender?.pages === 'upstream' && window.refreshMemberUsage?.pages) return;
    event.stopImmediatePropagation();
    const home = document.createElement('a');
    home.href = '/';
    home.textContent = document.documentElement.lang.startsWith('en')
      ? 'The page files do not match. Return to CPA Deck.'
      : '页面文件版本不一致。返回管理入口';
    document.body.replaceChildren(home);
    const url = new URL(location.href);
    if (url.searchParams.has('_ops_ui')) return;
    url.searchParams.set('_ops_ui', 'shell');
    location.replace(url.href);
  }, {capture:true, once:true});
}
