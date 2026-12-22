/* 고른 테마. 화면을 그리기 전에 정해야 다른 테마가 잠깐 비치지 않으므로, 각 HTML 의 <body> 바로 다음에서 읽습니다.
   색은 common.css 의 body[data-style="…"] 에 있습니다. */
const STYLES = ['linear', 'github', 'sentry', 'light'];
const STYLE_STORAGE_KEY = 'vibe_tracker_style';

function currentStyle() {
  let saved = '';
  try { saved = localStorage.getItem(STYLE_STORAGE_KEY); } catch (_) { /* 저장이 막힌 브라우저 */ }
  return STYLES.includes(saved) ? saved : 'linear';
}
document.body.dataset.style = currentStyle();
