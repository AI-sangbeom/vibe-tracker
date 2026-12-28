/* 모든 화면이 함께 쓰는 맨 위 줄: 사이드바 여닫기 · 화면 탭 · 새 버전 알림 · 언어 · 테마 변경.
   <header id="topbar" data-page="/workflow"></header> 바로 다음에서 읽습니다 (늦게 그리면 화면이 밀려 보입니다). theme.js 와 i18n.js 가 먼저 있어야 합니다. */

const PAGES = [['/workflow', t`워크플로 맵`], ['/featuremap', t`기능 맵`], ['/mindmap', t`이슈 맵`], ['/workspace', t`작업 상세`], ['/research', t`연구 노트`]];
// [이름, 표시할 글, 바탕색, 강조색]
const STYLE_CHOICES = [
  ['linear', t`Linear 톤`, '#141722', '#818cf8'], ['github', t`GitHub 톤`, '#161b22', '#58a6ff'],
  ['sentry', t`Sentry 톤`, '#19152b', '#ec4899'], ['light', t`밝은 톤`, '#ffffff', '#2563eb']
];

(function drawTopbar() {
  const bar = document.getElementById('topbar');
  bar.innerHTML = `
    <button id="sidebarToggleBtn" type="button" aria-controls="sidebar">☰</button>
    <nav class="page-tabs" aria-label="${t`화면`}">${PAGES.map(([path, name]) => path === bar.dataset.page
      ? `<a class="active" href="${path}" data-repo-link="${path}" aria-current="page">${name}</a>`
      : `<a href="${path}" data-repo-link="${path}">${name}</a>`).join('')}</nav>
    <a id="updateLink" target="_blank" rel="noopener" hidden></a>
    <div class="lang-tabs" role="group" aria-label="Language">${LANGS.map(([code, name]) =>
      `<button type="button" lang="${code}" class="${code === lang ? 'active' : ''}" aria-pressed="${code === lang}">${name}</button>`).join('')}</div>
    <div class="theme-menu">
      <button id="themeBtn" type="button" aria-haspopup="menu" aria-expanded="false" aria-controls="themeList">${t`테마 변경`} <span aria-hidden="true">▾</span></button>
      <div id="themeList" role="menu" aria-label="${t`테마`}" hidden>${STYLE_CHOICES.map(([style, name, base, accent]) =>
        `<button class="style-btn" data-style-choice="${style}" role="menuitemradio" type="button"><i style="background:${base}; color:${accent};"></i>${name}</button>`).join('')}</div>
    </div>`;

  // 새 릴리즈가 있으면 가운데에 알립니다. 누르면 업데이트 창이 열리고, 여기서 업데이트할 수 없으면 릴리즈 노트가 열립니다.
  const checkUpdate = () => fetch('/api/update').then(res => res.ok ? res.json() : {}).then(({ current, latest, url, can_install }) => {
    const link = bar.querySelector('#updateLink');
    if (!latest) {
      if (current) link.hidden = true;   // 그사이 업데이트했습니다.
      return;
    }
    link.href = url;
    link.textContent = t`업데이트 ${latest}`;
    link.title = can_install ? t`새 버전이 나왔습니다 (지금 ${current}). 누르면 바뀐 점을 보고 업데이트할 수 있습니다.`
      : t`새 버전이 나왔습니다 (지금 ${current}). 누르면 바뀐 점과 업데이트 방법이 열립니다.`;
    link.onclick = (e) => {
      if (!can_install || e.ctrlKey || e.metaKey || e.shiftKey) return;   // 새 탭으로 열면 릴리즈 노트
      e.preventDefault();
      openUpdateDialog({ current, latest, url });   // app_dialogs.js
    };
    link.hidden = false;
  }).catch(() => { /* 확인하지 못하면 알리지 않습니다. */ });
  checkUpdate();
  // 띄워 둔 화면도 서버를 다시 켰거나 날짜가 바뀌었으면 알 수 있게, 화면으로 돌아올 때와 1분마다 봅니다.
  // GitHub 에 묻는 횟수는 서버가 정하므로(update_check.py) 자주 물어도 늘지 않습니다.
  window.addEventListener('focus', checkUpdate);
  setInterval(() => { if (!document.hidden) checkUpdate(); }, 60000);

  bar.querySelector('.lang-tabs').addEventListener('click', (e) => {
    const btn = e.target.closest('button');
    if (btn && btn.lang !== lang) switchLang(btn.lang);
  });

  const menu = bar.querySelector('.theme-menu');
  const opener = bar.querySelector('#themeBtn');
  const list = bar.querySelector('#themeList');
  const choices = [...list.children];

  function applyStyle(style) {
    document.body.dataset.style = style;
    try { localStorage.setItem(STYLE_STORAGE_KEY, style); } catch (_) { /* 저장이 막힌 브라우저에서는 이번 화면에만 적용 */ }
    choices.forEach(btn => {
      btn.classList.toggle('active', btn.dataset.styleChoice === style);
      btn.setAttribute('aria-checked', btn.dataset.styleChoice === style);
    });
  }
  function show(open) {
    list.hidden = !open;
    opener.setAttribute('aria-expanded', open);
  }

  applyStyle(currentStyle());
  opener.addEventListener('click', () => {
    show(list.hidden);
    if (!list.hidden) list.querySelector('.active').focus();
  });
  list.addEventListener('click', (e) => {
    const btn = e.target.closest('.style-btn');
    if (!btn) return;
    applyStyle(btn.dataset.styleChoice);
    show(false);
    opener.focus();
  });
  document.addEventListener('pointerdown', (e) => { if (!menu.contains(e.target)) show(false); });
  menu.addEventListener('keydown', (e) => {
    const at = choices.indexOf(document.activeElement);
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (e.key === 'Escape' && !list.hidden) {
      e.stopPropagation();   // 메뉴만 닫고, 맵의 선택은 그대로 둡니다.
      show(false);
      opener.focus();
    } else if (step && at >= 0) {
      e.preventDefault();
      choices[(at + step + choices.length) % choices.length].focus();
    }
  });
})();

/* 탭과 링크가 지금 보는 저장소를 열게 합니다. */
function linkPagesTo(repoId) {
  document.querySelectorAll('a[data-repo-link]').forEach(a => { a.href = a.dataset.repoLink + (repoId ? `?repo_id=${repoId}` : ''); });
}

/* 탭은 다른 페이지로 가는 링크라, 떠난 탭의 자리를 적어 두었다가 새 페이지에서 거기부터 미끄러지게 합니다. common.js 다음에 부릅니다. */
function slidePageTabs() {
  const tabs = document.querySelector('.page-tabs');
  const key = 'vibe_tracker_page_tab_from';
  const from = readStore(key);
  writeStore(key, null);
  if (from !== null) slidePositions.pageTab = from;
  slideChoice(tabs, 'pageTab');
  tabs.addEventListener('click', (e) => {
    if (e.target.closest('a') && !e.ctrlKey && !e.metaKey && !e.shiftKey) writeStore(key, slidePositions.pageTab);
  });
}
