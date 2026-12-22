/* 기능 맵 · 워크플로 맵의 '파일 직접 열기 · VS Code로 열기 · GitHub에서 열기'.
   place 는 { path, name, line, end, code }. name 은 함수 이름이나 문서의 제목이고, code 는 오류 로그에 적힌 그 줄의 코드입니다. */
function createFileOpener() {
  let repo = null;
  let folder = { available: false, path: '', suggestion: '', fixed: false };   // VS Code 로 열 내 작업 폴더

  async function load(loaded) {
    repo = loaded;
    const found = await api(`/api/repos/${loaded.id}/work-folder`).catch(() => null);
    if (repo === loaded && found) folder = found;
  }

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
    if (!folder.path) {
      const dialog = openAppDialog(t`VS Code로 열기`, folderHtml(true));
      bindFolder(dialog, place);
      return;
    }
    const { path, name = '', line = 1, code = '' } = place;
    const found = await api(`/api/repos/${repo.id}/editor-link?${new URLSearchParams({ path, name, line, code })}`);
    if (!found.found) showToast(code ? t`작업 폴더의 코드가 로그와 달라, 같은 함수의 첫 줄을 엽니다.` : t`작업 폴더의 파일에서 '${name}'을 찾지 못해 파일만 엽니다. 브랜치가 다르지 않은지 확인해 주세요.`, 'warn');
    location.href = found.url;
  }

  // 작업 폴더를 정하는 칸. opening 이면 저장한 뒤 바로 엽니다.
  function folderHtml(opening = false) {
    if (!folder.available) return `<p>${t`VS Code로 열기는 이 앱이 켜진 PC의 브라우저에서만 됩니다.`}</p>`;
    if (folder.fixed) return `<p>${t`내 폴더를 연결한 저장소라 그 폴더를 그대로 엽니다.`}</p><p><code>${esc(folder.path)}</code></p>`;
    return `<p>${t`'VS Code로 열기'를 누르면 이 폴더의 파일이 열립니다. 앱이 받아 둔 복사본이 아니라 실제로 작업하는 폴더를 적어 주세요. 한 번만 정하면 되고, 폴더의 내용은 바꾸지 않습니다.`}</p>
      <label>${t`내 작업 폴더`}<input data-folder value="${esc(folder.path || folder.suggestion)}" placeholder="${t`~/workspace/내저장소`}" spellcheck="false" /></label>
      ${!folder.path && folder.suggestion ? `<p>${t`이 앱 옆에서 같은 저장소를 찾아 미리 적어 두었습니다. 맞으면 저장을 누르세요.`}</p>` : ''}
      <div class="confirm-buttons"><button type="button" class="main" data-save-folder>${opening ? t`저장하고 열기` : t`저장`}</button></div>`;
  }

  function bindFolder(dialog, thenOpen = null) {
    const button = dialog.querySelector('[data-save-folder]');
    if (!button) return;
    onClick(button, async () => {
      folder = await api(`/api/repos/${repo.id}/work-folder`, { method: 'PUT', body: { path: dialog.querySelector('[data-folder]').value } });
      dialog.close();
      if (folder.other_repo) showToast(t`저장했지만, 이 폴더의 GitHub 주소가 지금 저장소와 다릅니다. 맞는 폴더인지 확인해 주세요.`, 'warn');
      else showToast(folder.path ? t`작업 폴더를 저장했습니다.` : t`작업 폴더를 지웠습니다.`, 'ok');
      if (thenOpen && folder.path) await openInEditor(thenOpen);
    });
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
  return { load, fileHtml, editorButton, cardAttrs, folderHtml, bindFolder };
}
