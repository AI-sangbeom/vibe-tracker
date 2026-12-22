/* 왼쪽 사이드바: 지금 보는 저장소와 브랜치 · 작업 폴더 · 저장소 연결 · 추적 중인 저장소와 삭제 · AI 키와 가이드 · 열고 닫기. 모든 화면이 함께 씁니다.
   static/app_dialogs.js 를 먼저 불러와야 합니다. 페이지에 <aside id="sidebar"> 와 ☰ 버튼(#sidebarToggleBtn)이 있어야 합니다.

   getCurrentId()  지금 보고 있는 저장소
   onPick(id)      저장소를 눌렀거나, 새로 등록했거나, 브랜치를 바꿨을 때
   onList(repos)   저장소 목록을 새로 읽었을 때 */
const SIDEBAR_OPEN_KEY = 'vibe_tracker_sidebar_open';   // 열고 닫은 상태. 모든 화면이 함께 씁니다.

function createSidebar({ getCurrentId, onPick, onList = () => {} }) {
  $('sidebar').innerHTML = `<div class="sidebar-in">
    <div class="brand">
      <h1>Vibe Coding Control</h1>
      <p>${t`이슈 마인드 맵 · 이해 서명 · 통계`}</p>
    </div>
    <div id="currentRepo" class="repo-form" hidden></div>
    <div class="repo-form">
      <b>${t`저장소 연결`}</b>
      <input id="gitUrlInput" placeholder="${t`https://github.com/... 또는 /경로`}" />
      <input id="branchInput" placeholder="${t`브랜치 (선택)`}" />
      <input id="githubTokenInput" type="password" placeholder="${t`GitHub Token (비공개 저장소용, 선택)`}" />
      <button id="addRepoBtn" type="button">${t`저장 및 추적 시작`}</button>
      <div id="repoFormMsg" role="status"></div>
    </div>
    <div class="list-head"><span>${t`추적 중인 저장소`}</span><span id="reloadReposLink">${t`갱신`}</span></div>
    <div id="repoList"></div>
    <div class="sidebar-foot">
      <button id="openAiSettingsBtn" type="button">${t`AI 키 설정`}</button>
      <button id="openGuideBtn" type="button">${t`사용 가이드`}</button>
    </div></div>`;

  let repos = [];
  let shownRepo = '';   // '지금 보는 저장소' 칸에 그려 둔 내용. 그대로면 다시 그리지 않아, 고르던 브랜치가 남습니다.

  function badge(r) {
    if (r.status === 'error') return ['pill-hot', t`오류`];
    if (isSyncing(r)) return ['pill-info', t`동기화 중`];
    if (r.is_local_source) return ['pill-ok', 'LOCAL'];
    return r.has_token ? ['pill-ok', 'TOKEN'] : ['pill-info', r.status];
  }

  function paint() {
    $('repoList').innerHTML = repos.map(r => {
      const [cls, text] = badge(r);
      return `
        <div class="repo-item${r.id === getCurrentId() ? ' active' : ''}" data-id="${r.id}">
          <div class="repo-item-hd"><span>${esc(r.name)}</span><span class="pill ${cls}">${esc(text)}</span></div>
          <div class="repo-item-ft">
            <div class="repo-meta">${t`브랜치: <b>${esc(r.branch || t`기본`)}</b> · 이슈 ${(r.summary || {}).total_issues ?? 0}건`}</div>
            <button class="repo-delete" type="button" aria-label="${t`${esc(r.name)} 삭제`}">${t`삭제`}</button>
          </div>
        </div>`;
    }).join('') || `<div class="repo-meta">${t`등록된 저장소가 없습니다.`}</div>`;
    paintCurrent(repos.find(r => r.id === getCurrentId()));
  }

  function paintCurrent(repo) {
    const box = $('currentRepo');
    box.hidden = !repo;
    const key = repo ? JSON.stringify([repo.id, repo.branch, repo.status, repo.last_commit_hash, repo.last_synced_at, repo.error_message, repo.issues_error]) : '';
    if (key === shownRepo) return;
    shownRepo = key;
    if (!repo) return;
    const busy = isSyncing(repo);
    box.innerHTML = `
      <div class="repo-item-hd"><span>${esc(repo.name)}</span><span class="pill pill-info">HEAD ${esc(repo.last_commit_hash || '-')}</span></div>
      <div class="repo-meta">${busy ? `<span class="sync-dot"></span>${t`동기화 중`}` : `${t`마지막 동기화`} ${esc(repo.last_synced_at || '-')}`}</div>
      ${repo.status === 'error' ? `<div class="repo-error">${t`동기화 오류:`} ${esc(repo.error_message)}</div>` : ''}
      ${repo.issues_error ? `<div class="repo-error">${t`GitHub 이슈를 읽지 못해 마지막으로 읽은 내용으로 표시합니다 (읽은 적이 없으면 이 브랜치의 이슈 문서).`} ${esc(repo.issues_error)}</div>` : ''}
      <div class="branch-row">
        <span id="branchField"><input id="branchChoice" aria-label="${t`브랜치`}" value="${esc(repo.branch)}" placeholder="${t`브랜치 이름`}" /></span>
        <button id="switchBranchBtn" type="button">${t`바꾸기`}</button>
      </div>
      ${repo.is_local_source ? `<div class="repo-meta">${t`내 폴더를 연결한 저장소라, 바꾸면 그 폴더의 브랜치도 실제로 바뀝니다.`}</div>` : ''}
      <div id="workFolder" class="folder-row" hidden></div>
      <div id="kitUpdate" class="folder-row" hidden></div>`;

    const button = $('switchBranchBtn');
    const choice = () => $('branchChoice').value.trim();
    const update = () => { button.disabled = busy || !choice() || (choice() === repo.branch && repo.status !== 'error'); };
    $('branchField').addEventListener('input', update);
    update();
    button.addEventListener('click', async () => {
      const branch = choice();
      button.disabled = true;
      try {
        await api(`/api/repos/${repo.id}/branch`, { method: 'PUT', body: { branch } });
        showToast(t`'${branch}' 브랜치로 바꾸는 중입니다. 동기화가 끝나면 화면이 바뀝니다.`);
        await onPick(repo.id);
      } catch (err) {
        showToast(err.message, 'error');
        update();
      }
    });

    // 브랜치 목록을 읽으면 고르는 칸으로 바꿉니다. 읽지 못하면 이름을 직접 적는 칸을 그대로 둡니다.
    api(`/api/repos/${repo.id}/branches`).then(({ branches }) => {
      if (shownRepo !== key || !branches.length) return;
      const names = !repo.branch || branches.includes(repo.branch) ? branches : [repo.branch, ...branches];
      $('branchField').innerHTML = `<select id="branchChoice" aria-label="${t`브랜치`}">${names.map(n =>
        `<option ${n === repo.branch ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select>`;
      update();
    }).catch(() => {});
    api(`/api/repos/${repo.id}/work-folder`).then(folder => { if (shownRepo === key) paintFolder(repo.id, folder); }).catch(() => {});
    loadKitUpdate(repo.id);
  }

  // 이 앱이 만든 작업 규칙 · 도구에 새 내용이 있을 때만 나옵니다 (앱을 업데이트한 뒤).
  async function loadKitUpdate(repoId) {
    const found = await api(`/api/repos/${repoId}/kit-update`).catch(() => ({ files: [] }));
    if (repoId !== getCurrentId()) return;
    const box = $('kitUpdate');
    box.hidden = !found.files.some(f => f.changed);
    if (box.hidden) return;
    box.innerHTML = `
      <div class="folder-text"><div class="repo-meta">${t`작업 규칙`}</div><div class="folder-path">${t`새 내용이 있음`}</div></div>
      <button type="button" title="${t`바뀔 내용을 먼저 보여 줍니다`}">${t`적용`}</button>`;
    box.querySelector('button').addEventListener('click', () => openKitUpdate(repoId, () => loadKitUpdate(repoId)));
  }

  // 내 작업 폴더. 다른 PC 에서 보는 중이거나, 내 폴더를 그대로 등록한 저장소면 정할 것이 없어 나오지 않습니다.
  function paintFolder(repoId, folder) {
    const box = $('workFolder');
    box.hidden = !folder.available || folder.fixed;
    if (box.hidden) return;
    box.innerHTML = `
      <div class="folder-text"><div class="repo-meta">${t`작업 폴더`}</div><div class="folder-path">${folder.path ? esc(folder.path) : t`연결 안 됨`}</div></div>
      <button type="button" title="${t`'VS Code로 열기'가 열 폴더를 정합니다`}">${folder.path ? t`바꾸기` : t`연결`}</button>`;
    box.querySelector('button').addEventListener('click', () => openWorkFolder(repoId, folder));
  }
  window.addEventListener('work-folder', ({ detail }) => { if (detail.repoId === getCurrentId()) { paintFolder(detail.repoId, detail.folder); loadKitUpdate(detail.repoId); } });

  // 목록을 다시 읽어 그리고 돌려줍니다. 읽지 못하면 이유를 보여 주고 null 을 돌려줍니다.
  async function load() {
    try {
      repos = await api('/api/repos');
    } catch (err) {
      $('repoList').innerHTML = `<div class="repo-meta">${esc(err.message)}</div>`;
      return null;
    }
    paint();
    onList(repos);
    return repos;
  }

  function show(open) {
    document.body.classList.toggle('sidebar-closed', !open);
    const label = open ? t`왼쪽 사이드바 닫기` : t`왼쪽 사이드바 열기`;
    $('sidebarToggleBtn').title = label;
    $('sidebarToggleBtn').setAttribute('aria-label', label);
    $('sidebarToggleBtn').setAttribute('aria-expanded', open);
  }

  function setMsg(text, isError = false) {
    $('repoFormMsg').textContent = text;
    $('repoFormMsg').classList.toggle('error', isError);
  }

  async function addRepo() {
    const fields = ['gitUrlInput', 'branchInput', 'githubTokenInput'].map($);
    const [git_url, branch, github_token] = fields.map(f => f.value.trim());
    if (!git_url) return setMsg(t`Git 주소 또는 폴더 경로를 입력하세요.`, true);
    setMsg(t`등록 중...`);
    try {
      const data = await api('/api/repos', { method: 'POST', body: { git_url, branch, github_token } });
      fields.forEach(f => { f.value = ''; });
      setMsg(`${t`등록됨:`} ${data.name}`);
      await onPick(data.id);
    } catch (err) {
      setMsg(err.message, true);
    }
  }

  async function deleteRepo(repo) {
    const ok = await confirmDanger({
      title: t`'${repo.name}' 저장소를 삭제할까요?`,
      bodyHtml: `
        ${t`이 앱에서 지워지며 되돌릴 수 없습니다. 다른 PC에서 보는 화면에서도 사라집니다.`}
        <ul>
          <li>${t`이 앱에 저장한 이해 정리와 이해완료 서명`}</li>
          <li>${t`직접 잇거나 끊은 이슈 연결`}</li>
          ${repo.has_token ? `<li>${t`저장한 GitHub Token`}</li>` : ''}
        </ul>
        <div class="keep">${repo.is_local_source ? t`연결한 내 PC 폴더와 그 안의 파일은 지우지 않습니다.` : t`GitHub 에 있는 저장소는 지우지 않습니다.`}</div>`,
      confirmText: t`삭제`
    });
    if (!ok) return;
    try {
      await api(`/api/repos/${repo.id}`, { method: 'DELETE' });
    } catch (err) {
      showToast(err.message, 'error');
      return;
    }
    if (repo.id === getCurrentId()) {
      // 보던 저장소를 지웠으면 남은 저장소로 화면을 새로 엽니다.
      const next = repos.find(r => r.id !== repo.id);
      location.href = location.pathname + (next ? `?repo_id=${next.id}` : '');
      return;
    }
    showToast(t`'${repo.name}' 저장소를 삭제했습니다.`, 'ok');
    await load();
  }

  setupAiSettings($('openAiSettingsBtn'));
  $('openGuideBtn').addEventListener('click', openGuide);
  onClick($('addRepoBtn'), addRepo);
  $('reloadReposLink').addEventListener('click', load);
  $('repoList').addEventListener('click', (e) => {
    const item = e.target.closest('.repo-item');
    if (!item) return;
    const id = Number(item.dataset.id);
    if (e.target.closest('.repo-delete')) deleteRepo(repos.find(r => r.id === id));
    else onPick(id);
  });
  $('sidebarToggleBtn').addEventListener('click', () => {
    const open = document.body.classList.contains('sidebar-closed');
    document.body.classList.add('sidebar-animate');
    show(open);
    writeStore(SIDEBAR_OPEN_KEY, open);
  });
  const restore = () => show(readStore(SIDEBAR_OPEN_KEY, true));
  restore();
  window.addEventListener('pageshow', (e) => { if (e.persisted) restore(); });   // '뒤로'로 돌아오면 화면이 떠날 때 모습 그대로 나옵니다.
  return { load, show, markCurrent: paint };
}
