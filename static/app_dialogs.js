/* 사이드바의 'Token 설정' · '작업 폴더 연결' · '작업 규칙 업데이트' · 'AI 키 설정' · '사용 가이드' 팝업 (sidebar.js 가 부름), 위 줄의 업데이트 팝업 (topbar.js 가 부름). 모든 화면이 함께 씁니다. */

const AI_NAMES = { gemini: 'Gemini', openai: 'OpenAI', claude: 'Claude' };   // 자동 선택일 때 서버가 부르는 순서
const AI_KEY_HINTS = { gemini: 'AIza...', openai: 'sk-...', claude: 'sk-ant-...' };

function openAppDialog(title, bodyHtml, wide = false) {
  const dialog = document.createElement('dialog');
  dialog.className = `confirm-dialog app-dialog${wide ? ' wide' : ''}`;
  dialog.setAttribute('aria-labelledby', 'appDialogTitle');
  dialog.innerHTML = `
    <div class="app-dialog-in">
      <div class="app-dialog-hd"><h2 id="appDialogTitle">${esc(title)}</h2><div class="confirm-buttons"><button type="button" data-close>${t`닫기`}</button></div></div>
      ${bodyHtml}
    </div>`;
  dialog.querySelector('[data-close]').addEventListener('click', () => dialog.close());
  // 창의 스크롤 막대를 눌러도 target 은 창이므로, 누른 자리가 정말 창 바깥인지 봅니다.
  dialog.addEventListener('pointerdown', (e) => {
    const box = dialog.getBoundingClientRect();
    if (e.target === dialog && (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom)) dialog.close();
  });
  dialog.addEventListener('close', () => dialog.remove());
  document.body.appendChild(dialog);
  dialog.showModal();
  return dialog;
}

/* button 에 지금 쓰이는 AI 이름을 적고, 누르면 설정 팝업을 엽니다. */
function setupAiSettings(button) {
  async function load() {
    const settings = await api('/api/settings/ai');
    paint(settings);
    return settings;
  }

  // 실제로 쓰일 AI 만 적습니다. 고른 AI 의 키가 없으면 다른 키가 있어도 쓰이지 않습니다.
  function paint(settings) {
    const chosen = settings.ai_provider;
    const active = (AI_NAMES[chosen] ? [chosen] : Object.keys(AI_NAMES)).find(p => settings[`has_${p}_key`]);
    button.textContent = active ? `${t`AI 키 설정`} · ${AI_NAMES[active]}` : t`AI 키 설정`;
  }

  onClick(button, async () => {
    const settings = await load();
    const dialog = openAppDialog(t`AI 키 설정`, `
      <p>${t`키를 넣으면 AI가 커밋을 읽고 원인·주의할 점·확인 질문을 정리합니다. 키가 없으면 바뀐 줄 수만 보고 만든 간단한 초안이 나옵니다.`}</p>
      <label>${t`우선 사용할 AI`}
        <select data-provider>
          <option value="auto">${t`자동 (${Object.values(AI_NAMES).join(' → ')} 순서로, 키가 있는 것)`}</option>
          ${Object.entries(AI_NAMES).map(([p, name]) => `<option value="${p}">${name}</option>`).join('')}
        </select>
      </label>
      ${Object.entries(AI_NAMES).map(([p, name]) => `
        <label>${t`${name} API 키`} ${settings[`has_${p}_key`] ? t`(등록됨)` : t`(미등록)`}
          <input data-key="${p}" type="password" autocomplete="off" placeholder="${t`${AI_KEY_HINTS[p]} (비워 두면 지금 값 유지)`}" />
        </label>`).join('')}
      <div class="confirm-buttons">
        <button type="button" data-clear>${t`저장된 키 비우기`}</button>
        <button type="button" class="main" data-save>${t`저장`}</button>
      </div>`);
    const provider = dialog.querySelector('[data-provider]');
    provider.value = settings.ai_provider || 'auto';

    const save = async (clearKeys) => {
      const body = { ai_provider: provider.value };
      dialog.querySelectorAll('[data-key]').forEach(input => {   // 비워 둔 칸은 보내지 않아 저장된 키가 그대로 남습니다.
        const key = clearKeys ? '' : input.value.trim();
        if (key || clearKeys) body[`${input.dataset.key}_api_key`] = key;
      });
      paint(await api('/api/settings/ai', { method: 'PUT', body }));
      dialog.close();
      showToast(clearKeys ? t`저장된 API 키를 비웠습니다.` : t`AI 설정을 저장했습니다.`, 'ok');
    };
    onClick(dialog.querySelector('[data-save]'), () => save(false));
    onClick(dialog.querySelector('[data-clear]'), () => save(true));
  });

  const refresh = () => load().catch(() => { /* 저장소 목록을 읽을 때 같은 오류를 알려 줍니다. */ });
  document.addEventListener('ai-settings-changed', refresh);   // 기능 문서 자동 생성 창에서 키를 저장했을 때
  refresh();
}

/* 새 버전을 받고 서버가 다시 켜지면 화면을 새로고침합니다. 창을 닫아도 업데이트는 이어집니다. */
function openUpdateDialog({ current, latest, url }) {
  const dialog = openAppDialog(t`업데이트 ${latest}`, `
    <p>${t`지금 ${esc(current)} 을 쓰고 있습니다. 업데이트하면 새 버전과 필요한 패키지를 받고 서버를 다시 켭니다. 그동안 잠시 접속이 끊깁니다. 등록한 저장소와 설정은 그대로입니다.`}</p>
    <div class="update-notes" hidden></div>
    <a href="${esc(url)}" target="_blank" rel="noopener">${t`릴리즈 노트 보기`}</a>
    <div class="update-state" role="status" hidden></div>
    <div class="confirm-buttons"><button type="button" class="main" data-install>${t`지금 업데이트`}</button></div>`);
  const state = dialog.querySelector('.update-state');
  const button = dialog.querySelector('[data-install]');
  const say = (text, failed = false) => {
    state.hidden = false;
    state.classList.toggle('failed', failed);
    state.textContent = text;
    if (failed && !dialog.isConnected) showToast(text, 'error');
  };

  if (lang === 'ko') api('/api/update/notes').then(({ notes }) => {   // 태그의 글은 한국어뿐입니다.
    const box = dialog.querySelector('.update-notes');
    box.textContent = notes;
    box.hidden = !notes;
  }).catch(() => { /* 릴리즈 노트 링크가 있습니다. */ });

  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      say(t`새 버전을 받아 설치하는 중입니다…`);
      await api('/api/update', { method: 'POST', body: { version: latest } });
      say(t`서버를 다시 켜는 중입니다. 끝나면 화면이 저절로 새로고침됩니다…`);
      await waitForNewVersion(current);
      location.reload();
    } catch (err) {
      say(err.message, true);
      button.disabled = false;
    }
  });
}

/* 하던 동기화가 있으면 그것이 끝난 뒤에 다시 켜지므로 넉넉히 기다립니다. */
async function waitForNewVersion(before) {
  const until = Date.now() + 180000;
  while (Date.now() < until) {
    await new Promise(resolve => setTimeout(resolve, 1000));
    try {
      const res = await fetch('/api/update', { signal: AbortSignal.timeout(25000) });
      if (res.ok && (await res.json()).current !== before) return;
    } catch (_) { /* 아직 꺼져 있습니다. */ }
  }
  throw new Error(t`새 버전은 받았지만 서버가 아직 다시 켜지지 않았습니다. 앱을 켠 터미널을 확인해 주세요.`);
}

function openGuide() {
  openAppDialog(t`사용 가이드`, `
    <div class="guide-item">${t`<b>1. 이슈 &amp; 연결된 커밋:</b> 이슈를 고르면 그 이슈와 연결된 커밋이 나오고, 커밋을 누르면 아래에 Diff가 표시됩니다. 연결된 이슈 칩을 누르면 연관 이슈로 바로 이동합니다. 원인·해결·주의사항 메모와 이해완료 서명은 '이해 정리' 버튼을 누르면 뜨는 팝업에서 적습니다.`}</div>
    <div class="guide-item">${t`<b>2. 파일별 이슈:</b> 파일을 고르면 그 파일에서 있었던 이슈의 원인·해결과 최근 커밋을 모아 봅니다. AI에게 그 파일을 맡기기 전에 붙여 넣을 안전 지시서도 복사할 수 있습니다.`}</div>
    <div class="guide-item">${t`<b>3. 커밋 Diff &amp; AI 브리핑:</b> 최근 커밋의 실제 코드 변경 내역(Diff)과 AI 브리핑·확인 질문을 넓은 화면에서 확인합니다.`}</div>
    <div class="guide-item">${t`<b>4. 기간별 수정 통계 &amp; 마인드 맵:</b> 기간별 수정 횟수 막대 그래프와 변경 이력을 확인하고, 상단 <b>[이슈 맵]</b>에서 이슈 간 연결 지점을, <b>[기능 맵]</b>에서 분야별 기능과 걸려 있는 이슈를 살펴보세요.`}</div>
    <div class="guide-item">${t`<b>5. Pull Request:</b> GitHub에 올라온 PR을 열림·머지됨·닫힘으로 나눠 봅니다. PR을 고르면 설명, 관련 이슈, 커밋, 바뀐 파일의 Diff가 나옵니다. 댓글을 읽고 작성할 수 있습니다. 승인·머지는 GitHub에서 합니다.`}</div>
    <div class="guide-item">${t`<b>6. 워크플로 맵:</b> 코드가 실행되는 순서를 진입점부터 따라갑니다. 상자를 누르면 다음 단계가 펼쳐지고, 가운데 저장소 상자를 누르면 표시의 뜻과 지도에 이어지지 않은 함수가 나옵니다. <b>[디버깅]</b>에 오류 로그를 붙여 넣으면 오류가 난 자리를 표시합니다.`}</div>
    <div class="guide-item">${t`<b>7. 연구 노트:</b> <b>[+ 새 노트 추가]</b>에서 자유롭게 적거나 연구 질문, 논문, 실험 기록 양식을 고릅니다. <b>[마인드 맵 그리기]</b>에서는 도형과 화살표, 그림으로 구조도를 그립니다. 개인 기록은 이 브라우저에만 남고, 팀 공유 기록은 서버에 접속하는 누구나 봅니다.`}</div>`, true);
}

// ── Token 설정: 지금 보는 저장소의 GitHub 토큰. 저장하면 동기화를 시작하고 onSaved(id) 를 부릅니다 ──
async function openRepoSettings(repoId, onSaved) {
  const repo = await api(`/api/repos/${repoId}`).catch(err => { showToast(err.message, 'error'); });
  if (!repo) return;
  const dialog = openAppDialog(t`${repo.name} — Token 설정`, `
    <div class="repo-meta">${t`현재 HEAD: <b>${esc(repo.last_commit_hash || '-')}</b> · 마지막 동기화:`} ${esc(repo.last_synced_at || '-')}</div>
    ${repo.is_local_source && !repo.github_name ? `<p>${t`GitHub에 연결된 저장소가 아니라서 Token이 필요 없습니다.`}</p>` : `
      <label>${t`GitHub Token (현재: ${repo.has_token ? t`저장됨` : t`미설정`})`}<input data-token-input type="password" placeholder="${t`새 Personal Access Token 입력`}" /></label>
      <div class="repo-meta">${t`이슈 수정에는 Issues, 댓글에는 Issues 또는 Pull requests 쓰기 권한이 필요합니다.`}</div>
      <div class="confirm-buttons"><button type="button" class="main" data-save-token>${t`Token 저장 &amp; 동기화`}</button></div>`}`);

  const tokenButton = dialog.querySelector('[data-save-token]');
  if (tokenButton) onClick(tokenButton, async () => {
    await api(`/api/repos/${repoId}/token`, { method: 'PUT', body: { github_token: dialog.querySelector('[data-token-input]').value.trim() } });
    dialog.close();
    showToast(t`Token을 저장하고 동기화를 시작했습니다.`, 'ok');
    await onSaved(repoId);
  });
}

// ── 작업 폴더 연결: 'VS Code로 열기'가 열 내 폴더 ──
// folder 는 /api/repos/{id}/work-folder 의 답. 바뀌면 'work-folder' 이벤트로 화면의 다른 부분(사이드바 · file_open.js)에 알립니다.
// thenOpen 이 있으면 'VS Code로 열기'를 누른 것이라, 저장한 뒤 이어서 부릅니다.
function openWorkFolder(repoId, folder, thenOpen = null) {
  const dialog = openAppDialog(t`작업 폴더 연결`, `
    <p>${t`'VS Code로 열기'를 누르면 이 폴더의 파일이 열립니다. 앱이 받아 둔 복사본이 아니라 실제로 작업하는 폴더를 적어 주세요. 한 번만 정하면 되고, 폴더의 내용은 바꾸지 않습니다.`}</p>
    <label>${t`내 작업 폴더`}<input data-folder value="${esc(folder.path || folder.suggestion)}" placeholder="${t`~/workspace/내저장소`}" spellcheck="false" /></label>
    ${!folder.path && folder.suggestion ? `<p>${t`이 앱 옆에서 같은 저장소를 찾아 미리 적어 두었습니다. 맞으면 저장을 누르세요.`}</p>` : ''}
    ${folder.path ? `<p>${t`연결을 끊으려면 칸을 비우고 저장하세요.`}</p>` : ''}
    <div class="confirm-buttons"><button type="button" class="main" data-save-folder>${thenOpen ? t`저장하고 열기` : t`저장`}</button></div>`);
  onClick(dialog.querySelector('[data-save-folder]'), async () => {
    const saved = await api(`/api/repos/${repoId}/work-folder`, { method: 'PUT', body: { path: dialog.querySelector('[data-folder]').value } });
    dialog.close();
    window.dispatchEvent(new CustomEvent('work-folder', { detail: { repoId, folder: saved } }));
    if (saved.other_repo) showToast(t`저장했지만, 이 폴더의 GitHub 주소가 지금 저장소와 다릅니다. 맞는 폴더인지 확인해 주세요.`, 'warn');
    else showToast(saved.path ? t`작업 폴더를 연결했습니다.` : t`작업 폴더의 연결을 끊었습니다.`, 'ok');
    if (thenOpen && saved.path) await thenOpen();
  });
}

// ── 작업 규칙 업데이트: 이 앱이 만든 문서 묶음의 새 부분을 작업 폴더에 넣습니다 (tracker/kit_update.py) ──
async function openKitUpdate(repoId, onDone) {
  const { folder, files } = await api(`/api/repos/${repoId}/kit-update`).catch(err => { showToast(err.message, 'error'); return { files: [] }; });
  if (!files.length) return onDone();
  const diffHtml = (lines) => `<div class="kit-diff">${lines.map(line =>
    `<div class="${{ '+': 'add', '-': 'del', '@': 'at' }[line[0]] || ''}">${line[0] === '@' ? '⋯' : esc(line) || ' '}</div>`).join('')}</div>`;
  const dialog = openAppDialog(t`작업 규칙 업데이트`, `
    <p>${t`이 앱이 만들어 준 작업 규칙과 도구에 새 내용이 있습니다. 새 부분만 넣고 직접 고친 내용은 그대로 둡니다. 커밋은 하지 않으니, 확인한 뒤 직접 커밋해 주세요.`}</p>
    <div class="repo-meta">${esc(folder)}</div>
    ${files.map(f => `
      <div class="kit-file">
        ${f.changed ? `<label><input type="checkbox" data-kit-file="${esc(f.path)}" checked /> <b>${esc(f.path)}</b>${f.new ? ` · ${t`새 파일`}` : ''}</label>${diffHtml(f.diff)}` : `<b>${esc(f.path)}</b>`}
        ${f.left.length ? `<p class="kit-left">${t`직접 고친 곳과 겹쳐 넣지 못한 부분입니다. 필요하면 직접 옮겨 주세요.`}</p>${diffHtml(f.left)}` : ''}
      </div>`).join('')}
    <div class="confirm-buttons"><button type="button" class="main" data-apply-kit>${t`작업 폴더에 적용`}</button></div>`, true);
  const button = dialog.querySelector('[data-apply-kit]');
  const picked = () => [...dialog.querySelectorAll('[data-kit-file]:checked')].map(box => files.find(f => f.path === box.dataset.kitFile));
  dialog.addEventListener('change', () => { button.disabled = !picked().length; });
  onClick(button, async () => {
    const { written } = await api(`/api/repos/${repoId}/kit-update`, {
      method: 'POST', body: { files: Object.fromEntries(picked().map(f => [f.path, f.token])) }
    });
    dialog.close();
    showToast(t`작업 폴더의 파일 ${written.length}개에 넣었습니다. 확인한 뒤 커밋해 주세요.`, 'ok');
    onDone();
  });
}
