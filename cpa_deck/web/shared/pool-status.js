'use strict';
// Both pages use the same coarse server signal. Never infer service health from
// one weekly average, a management page or the availability of a usage report.
function deckPoolStatus(value) {
  switch (value) {
    case 'online': return {condition:'ok', label:deckT("服务在线")};
    case 'abnormal': return {condition:'bad', label:deckT("服务异常")};
    case 'limited': return {condition:'warn', label:deckT("Codex 额度受限")};
    case 'empty': return {condition:'neutral', label:deckT("暂无上游")};
    case 'estimated': return {condition:'ok', label:deckT("Codex 预计可用")};
    default: return {condition:'neutral', label:deckT("状态未知")};
  }
}

function deckPlanName(code) {
  return ({
    free:'Free', go:'Go', plus:'Plus', pro:'Pro', 'pro-100':'Pro 100', 'pro-200':'Pro 200',
    'pro-500':'Pro 500', business:'Business', 'business-standard':'Business Standard',
    'business-premium':'Business Premium', team:'Team', enterprise:'Enterprise', edu:'Edu',
  })[code] || deckT("类型未知");
}

// Both views receive the same estimate. Public responses may omit all counts.
function deckWeeklyBar(report) {
  const value = report?.remainingPct;
  if (report?.available !== true || !Number.isFinite(value) || value < 0 || value > 100) {
    return `<p class="weekly-empty">${deckT("暂无可估算的周额度")}</p>`;
  }
  const tone = value <= 10 ? ' low' : value <= 25 ? ' caution' : '';
  const coverage = Number.isInteger(report.sampleCount) && Number.isInteger(report.accountCount)
    ? deckT("覆盖 {0} / {1} 个账号", fmtNumber(report.sampleCount), fmtNumber(report.accountCount))
    : report.partial ? deckT("仅覆盖部分账号") : '';
  const label = deckT("预计剩余");
  return `<article class="weekly-group${tone}">
    <div class="weekly-group-heading"><h3>${label}</h3><strong data-weekly-remaining>${fmtNumber(value)}%</strong></div>
    <div class="weekly-track"><progress max="100" value="${value}" aria-label="${label}"></progress></div>
    ${coverage ? `<p class="weekly-coverage">${coverage}</p>` : ''}
  </article>`;
}
