/* 기능 맵 · 워크플로 맵의 '파일 직접 열기 · VS Code로 열기 · GitHub에서 열기'.
   place 는 { path, name, line, end, code }. name 은 함수 이름이나 문서의 제목이고, code 는 오류 로그에 적힌 그 줄의 코드입니다. */
function createFileOpener() {
  let repo = null;
  let folder = { available: false, path: '', suggestion: '' };   // VS Code 로 열 내 작업 폴더. 사이드바에서 연결합니다 (app_dialogs.js).

  async function load(loaded) {
    repo = loaded;
    const found = await api(`/api/repos/${loaded.id}/work-folder`).catch(() => null);
    if (repo === loaded && found) folder = found;
  }
  window.addEventListener('work-folder', ({ detail }) => { if (repo && repo.id === detail.repoId) folder = detail.folder; });

  // ── 버튼 ──
  const data = (place) => esc(JSON.stringify(place));
  const editorButton = (place, label = t`VS Code로 열기`) => folder.available
    ? `<button type="button" class="open-code" data-open="${data(place)}">${label}</button>` : '';

  // 파일 경로와 여는 방법들. 우클릭 목록에는 경로를 제목으로 한 묶음으로 나옵니다. note 는 경로 옆에 적을 HTML 입니다.
  const fileHtml = (place, note = '') => `
    <div data-menu-title="${esc(place.path)}">
      <div class="muted">${codeLinkHtml(repo, place.path, place.line || 0)}${note}</div>
      <div class="file-ways"><button type="button" class="open-code" data-view="${data(place)}">${t`파일 직접 열기`}</button>${editorButton(place)}</div>
    </div>`;

  // 우클릭 목록의 줄 끝에 붙는 작은 버튼으로도 열 수 있게, 파일을 가리키는 카드에 답니다.
  const cardAttrs = (place) => `data-file="${data(place)}" data-ways="${folder.available ? 'view editor' : 'view'}"`;

  // el 안의 버튼과, 우클릭 목록이 보내는 'open-file' 을 받습니다.
  const failed = (err) => showToast(err.message, 'error');
  function listen(el) {
    el.addEventListener('click', (e) => {
      const button = e.target.closest('[data-open], [data-view]');
      if (!button) return;
      const { open, view } = button.dataset;
      (open ? openInEditor(JSON.parse(open)) : openHere(JSON.parse(view))).catch(failed);
    });
    el.addEventListener('open-file', (e) => {
      const place = JSON.parse(e.target.dataset.file);
      (e.detail === 'editor' ? openInEditor(place) : openHere(place)).catch(failed);
    });
  }

  // ── VS Code 로 열기 ──
  async function openInEditor(place) {
    // 화면을 연 뒤에 연결이 바뀌거나 폴더가 없어졌을 수 있어 다시 확인합니다. 연결되어 있지 않으면 연결하는 창을 띄우고, 저장하면 이어서 엽니다.
    folder = await api(`/api/repos/${repo.id}/work-folder`);
    if (!folder.path) return openWorkFolder(repo.id, folder, () => openInEditor(place));
    const { path, name = '', line = 1, code = '' } = place;
    const found = await api(`/api/repos/${repo.id}/editor-link?${new URLSearchParams({ path, name, line, code })}`);
    if (!found.found) showToast(code ? t`작업 폴더의 코드가 로그와 달라, 같은 함수의 첫 줄을 엽니다.` : t`작업 폴더의 파일에서 '${name}'을 찾지 못해 파일만 엽니다. 브랜치가 다르지 않은지 확인해 주세요.`, 'warn');
    location.href = found.url;
  }

  // ── 파일 직접 열기: 이 화면의 팝업에서 내용을 봅니다 ──
  const LINE = 19;   // 한 줄 높이 (px, map.css 의 .file-view 와 같음)
  async function openHere(place) {
    const { path, name = '', line = 0 } = place;
    const file = await api(`/api/repos/${repo.id}/file?${new URLSearchParams({ path, name })}`);
    const lines = file.text.replace(/\n$/, '').split('\n');
    const at = Math.min(file.line || line, lines.length);
    const end = file.line ? at : Math.min(Math.max(place.end || at, at), lines.length);
    const github = codeUrl(repo, path, at);
    const dialog = openAppDialog(path, `
      <div class="file-bar"><span class="muted">${t`${esc(repo.branch || '')} 브랜치의 ${esc(file.commit)} 커밋 · ${lines.length.toLocaleString()}줄`}</span>
        ${editorButton({ ...place, line: at || 1 })}${github ? `<a class="btn" href="${esc(github)}" target="_blank" rel="noopener">${t`GitHub에서 열기 ↗`}</a>` : ''}</div>
      <div class="file-view" tabindex="0"><pre class="nums" aria-hidden="true">${lines.map((_, i) => i + 1).join('\n')}</pre><pre class="src">${at ? `<i style="top:${(at - 1) * LINE}px; height:${(end - at + 1) * LINE}px;"></i>` : ''}<code>${esc(lines.join('\n'))}</code></pre></div>`, true);
    dialog.classList.add('file-dialog');
    listen(dialog);
    const box = dialog.querySelector('.file-view');
    box.scrollTop = Math.max(0, (at - 4) * LINE);
    box.focus({ preventScroll: true });
  }

  listen($('inspector'));
  return { load, fileHtml, editorButton, cardAttrs };
}
