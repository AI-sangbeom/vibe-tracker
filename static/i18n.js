/* 화면 언어. 한국어 글을 그대로 열쇠로 쓰고, 영어는 lang_en.js 에서 찾습니다. 화면을 그리는 스크립트보다 먼저 읽습니다.
   - 코드에 적은 글: t`이슈 ${n}건` → 'Issues: 3'  (값은 순서대로 {0} {1} … 이고, {0:s} 는 값이 1 이 아닐 때만 s 가 붙습니다)
   - 서버가 보낸 글: tMsg(글) · 답을 통째로 바꿀 때는 translateReply (api() 가 부릅니다)
   - HTML 에 적은 글: translatePage()
   글을 고치거나 더하면 lang_en.js 도 같이 고칩니다. 빠뜨리면 tests/test_i18n.py 가 알려 줍니다. */

const LANG_STORAGE_KEY = 'vibe_tracker_lang';
const LANGS = [['ko', '한국어'], ['en', 'English']];

const lang = (() => {
  let saved = '';
  try { saved = localStorage.getItem(LANG_STORAGE_KEY); } catch (_) { /* 저장이 막힌 브라우저 */ }
  return LANGS.some(([code]) => code === saved) ? saved : 'ko';
})();
document.documentElement.lang = lang;

function switchLang(code) {
  try { localStorage.setItem(LANG_STORAGE_KEY, code); } catch (_) { return; }
  location.reload();
}

const fillText = (text, values) => text.replace(/\{(\d)(?::(\w+))?\}/g, (_, i, plural) =>
  plural ? (String(values[i]) === '1' ? '' : plural) : values[i]);

function t(strings, ...values) {
  const text = lang === 'en' && EN[strings.reduce((key, part, i) => `${key}{${i - 1}}${part}`)];
  return text ? fillText(text, values) : strings.reduce((out, part, i) => out + values[i - 1] + part);
}

// '이슈를 찾을 수 없습니다: {0}' → /^이슈를 찾을 수 없습니다: (.+)$/
const serverPatterns = lang === 'ko' ? [] : Object.entries(EN_SERVER).filter(([key]) => key.includes('{0}')).map(([key, text]) =>
  [new RegExp(`^${key.replace(/[.*+?^$()|[\]\\]/g, '\\$&').replace(/\{\d\}/g, '([\\s\\S]+?)')}$`), text]);

/* 서버가 보낸 글. 아는 글이 아니면(이슈 제목, git 이 낸 오류 등) 그대로 돌려줍니다. */
function tMsg(text) {
  if (lang === 'ko' || typeof text !== 'string' || !/[가-힣]/.test(text)) return text;
  if (Object.hasOwn(EN_SERVER, text)) return EN_SERVER[text];
  const parts = text.split(' · ');   // AI 마다의 실패처럼 이어 붙인 글
  if (parts.length > 1 && parts.every(part => tMsg(part) !== part)) return parts.map(tMsg).join(' · ');
  for (const [pattern, english] of serverPatterns) {
    const found = text.match(pattern);
    if (found) return fillText(english, found.slice(1).map(tMsg));
  }
  return text;
}

// 서버의 답에서 앱이 쓴 글만 바꿉니다. 나머지 칸은 저장소의 내용이라 건드리지 않습니다.
const APP_TEXT_KEYS = ['reasons', 'stage', 'notice', 'error_message', 'issues_error', 'error', 'label', 'type'];
const APP_TEXT_PREFIX = /^\((문서 미작성|git 기록|웹 트래커 등록)/;   // 제목 · 문서 자리에 앱이 대신 적은 글
function translateReply(data) {
  if (lang === 'ko' || !data || typeof data !== 'object') return data;
  Object.entries(data).forEach(([key, value]) => {
    if (typeof value === 'string') {
      if (APP_TEXT_KEYS.includes(key) || ((key === 'title' || key === 'doc_path') && APP_TEXT_PREFIX.test(value))) data[key] = tMsg(value);
    } else if (key === 'reasons') {
      data[key] = value.map(tMsg);
    } else {
      translateReply(value);
    }
  });
  return data;
}

function translatePage() {
  if (lang === 'ko') return;
  document.title = EN[document.title] || document.title;
  const texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (texts.nextNode()) {
    const node = texts.currentNode;
    const text = node.data.trim();
    if (EN[text] && !node.parentElement.closest('script, style')) node.data = node.data.replace(text, () => EN[text]);
  }
  document.querySelectorAll('[title], [placeholder], [aria-label]').forEach(el => {
    ['title', 'placeholder', 'aria-label'].forEach(name => {
      const text = EN[el.getAttribute(name)];
      if (text) el.setAttribute(name, text);
    });
  });
}
