// Bundled with both admin entry points. The page actually served by the
// gateway determines its URL layout, independently of the backend version.
const deckPages = (() => {
  const current = /^\/(?:admin|pools)\//.test(location.pathname);
  const admin = current ? '/admin/' : '/ops/';
  const chooser = current ? '/pools/' : '/ops/pools/';
  const account = current ? '/account/' : '/ops-api/account-security';
  function pool(slug, capabilities, owner) {
    if (typeof slug !== 'string' || !/^[a-z][a-z0-9-]{0,47}$/.test(slug)) return '';
    if (capabilities?.standalone === true && capabilities.managed === true) return '';
    if (owner || capabilities?.standalone === true) return chooser + slug + '/';
    if (capabilities?.deckWorkspace !== true) return '';
    return current ? chooser + slug + '/' : '/ops-pool-api/' + slug + '/workspace/';
  }
  return {admin, chooser, account, pool};
})();
