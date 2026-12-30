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
