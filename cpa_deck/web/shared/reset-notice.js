// A site-wide deadline. It never changes account windows or triggers a quota read.
const deckResetNotice = (() => {
  let deadline = 0, validUntil = 0, timer, rendered = '';
  let siteZone = '';
  function zone() {
    return siteZone || document.querySelector('meta[name="deck-zone"]')?.content || 'Etc/UTC';
  }
  function setZone(value) {
    if (typeof value !== 'string' || !/^[A-Za-z0-9_+./-]{1,64}$/.test(value) || value === siteZone) return false;
    siteZone = value;
    return true;
  }
  function clear() {
    if (!deadline) return;
    clearTimeout(timer);
    deadline = validUntil = 0;
    rendered = '';
    const host = document.getElementById('codexResetNotice');
    if (host) {
      host.hidden = true;
      host.replaceChildren();
    }
  }
  function render() {
    if (!deadline) return;
    const host = document.getElementById('codexResetNotice');
    if (!host || Date.now() >= validUntil) return clear();
    const signature = deadline + '/' + deckLocale.tag + '/' + zone();
    if (rendered === signature) return;
    const fmt = deckLocale.dateTime({
      timeZone:zone(), month:deckLocale.english ? 'short' : 'numeric', day:'numeric',
      hour:'2-digit', minute:'2-digit', hourCycle:'h23', timeZoneName:'shortOffset',
    });
    const label = document.createElement('span');
    label.textContent = deckT("Codex 额外重置预告");
    const when = document.createElement('time');
    const date = new Date(deadline * 1000);
    when.dateTime = date.toISOString();
    let display;
    if (!deckLocale.english && fmt.formatToParts) {
      const parts = Object.fromEntries(fmt.formatToParts(date).map(p => [p.type,p.value]));
      display = `${parts.month} 月 ${parts.day} 日 ${parts.hour}:${parts.minute} ${parts.timeZoneName}`;
    } else display = fmt.format(date);
    when.textContent = deckT("预计 {0} 前", display);
    host.replaceChildren(label, when);
    host.hidden = false;
    rendered = signature;
  }
  function update(value, started) {
    if (!Number.isSafeInteger(value?.by) || value.by < 1 || value.by > 253402300799 ||
        !Number.isSafeInteger(value.validFor) || value.validFor < 1 || value.validFor > 660) {
      return clear();
    }
    // The server gives a lifetime so a device with a skewed clock can display it.
    // Count time spent awaiting this status against the lifetime as well.
    const remaining = value.validFor * 1000 - Math.max(0, performance.now() - started);
    if (!(remaining > 0)) return clear();
    deadline = value.by;
    validUntil = Date.now() + remaining;
    clearTimeout(timer);
    timer = setTimeout(clear, remaining);
    render();
  }
  return {update, render, clear, zone, setZone};
})();
