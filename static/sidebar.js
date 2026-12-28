/* 왼쪽 사이드바: 지금 보는 저장소와 브랜치 · Token 설정 · 새로고침 · 작업 폴더 · 저장소 연결 · 추적 중인 저장소와 삭제 · AI 키와 가이드 · 열고 닫기. 모든 화면이 함께 씁니다.
   static/app_dialogs.js 를 먼저 불러와야 합니다. 페이지에 <aside id="sidebar"> 와 ☰ 버튼(#sidebarToggleBtn)이 있어야 합니다.

   getCurrentId()  지금 보고 있는 저장소
   onPick(id)      저장소를 눌렀거나, 새로 등록했거나, 브랜치를 바꿨을 때
   onRefresh(id)   새로고침을 눌렀을 때 (없으면 onPick)
   onList(repos)   저장소 목록을 새로 읽었을 때 */
const REPO_ORDER_KEY = 'vibe_tracker_repo_order';   // 끌어서 정한 저장소 순서(번호 목록). 이 브라우저에만 남습니다.
const REPO_HOLD_MS = 1000;   // 저장소를 이만큼 누르고 있으면 끌 수 있습니다.
const SIDEBAR_OPEN_KEY = 'vibe_tracker_sidebar_open';   // 열고 닫은 상태. 모든 화면이 함께 씁니다.

function createSidebar({ getCurrentId, onPick, onRefresh = onPick, onList = () => {} }) {
  $('sidebar').innerHTML = `<div class="sidebar-in">
    <div class="brand">
      <h1>Vibe Coding Control</h1>
      <p>${t`이슈 마인드 맵 · 이해 서명 · 통계`}</p>
    </div>
    <div id="currentRepo" class="repo-form" hidden></div>
    <div class="list-head"><span>${t`저장소 변경`}</span><span id="reloadReposLink">${t`갱신`}</span></div>
    <div id="repoList"></div>
    <button id="addRepoBtn" type="button">+ ${t`저장소 연결`}</button>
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

  // 끌어서 정한 순서대로. 아직 순서를 정하지 않은 저장소(새로 연결한 것)는 맨 위에 둡니다.
  function inOrder() {
    const saved = readStore(REPO_ORDER_KEY), order = Array.isArray(saved) ? saved : [];
    return [...repos].sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id));
  }

  let dragging = false, stale = false;   // 끄는 동안에는 목록을 다시 그리지 않고, 놓은 뒤에 그립니다.

  function paint() {
    if (dragging) stale = true;
    else paintList();
    paintCurrent(repos.find(r => r.id === getCurrentId()));
  }

  function paintList() {
    stale = false;
    $('repoList').innerHTML = inOrder().map(r => {
      const [cls, text] = badge(r);
      return `
        <div class="repo-item${r.id === getCurrentId() ? ' active' : ''}" data-id="${r.id}" title="${t`1초쯤 누르고 있다가 끌면 순서를 바꿀 수 있습니다`}">
          <div class="repo-item-hd"><span>${esc(r.name)}</span><span class="pill ${cls}">${esc(text)}</span></div>
          <div class="repo-item-ft">
            <div class="repo-meta">${t`브랜치: <b>${esc(r.branch || t`기본`)}</b> · 이슈 ${(r.summary || {}).total_issues ?? 0}건`}</div>
            <button class="repo-delete" type="button" aria-label="${t`${esc(r.name)} 삭제`}">${t`삭제`}</button>
          </div>
        </div>`;
    }).join('') || `<div class="repo-meta">${t`등록된 저장소가 없습니다.`}</div>`;
  }

  // 저장소를 1초쯤 누르고 있으면 집히고, 끌어 놓으면 그 자리로 옮깁니다. 짧게 누르면 그대로 저장소를 엽니다.
  function setupReorder(list) {
    let item = null, timer = 0, startX = 0, startY = 0, grabY = 0, moved = false, dropped = false;
    const glideMs = () => matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 200;
    // 움직이는 중에도 흔들리지 않게, 보이는 자리가 아니라 놓일 자리로 잽니다.
    const placeOf = (el) => list.getBoundingClientRect().top + el.offsetTop - list.offsetTop;

    // change 로 순서를 바꾸고, 자리가 달라진 칸은 보이던 곳에서 새 자리로 미끄러지게 합니다.
    function glide(change, skip = null) {
      const seen = [...list.children].filter(el => el !== skip).map(el => [el, el.getBoundingClientRect().top]);
      change();
      for (const [el, top] of seen) {
        el.getAnimations().filter(a => a.id === 'glide').forEach(a => a.cancel());
        const from = top - placeOf(el);
        if (Math.abs(from) > 0.5) el.animate([{ transform: `translateY(${from}px)` }, { transform: 'none' }], { id: 'glide', duration: glideMs(), easing: 'cubic-bezier(0.2, 0, 0, 1)' });
      }
    }

    function finish(save) {
      clearTimeout(timer);
      if (!item) return;
      const wasDragging = dragging, kept = list.contains(item);   // 목록을 읽지 못해 칸이 사라졌으면 저장하지 않습니다.
      const held = item;
      item = null;
      dragging = false;
      if (!wasDragging) return;
      const keep = save && moved && kept;
      glide(() => {
        held.classList.remove('dragging');
        held.style.transform = '';
        if (!keep && moved && kept) list.append(...inOrder().map(r => list.querySelector(`.repo-item[data-id="${r.id}"]`)).filter(Boolean));   // 취소하면 원래 순서로
      });
      if (stale) setTimeout(() => { if (stale && !dragging) paintList(); }, glideMs() + 50);
      if (keep) {
        writeStore(REPO_ORDER_KEY, [...list.querySelectorAll('.repo-item')].map(el => Number(el.dataset.id)));
        dropped = true;   // 놓을 때 이어서 생기는 click 으로 저장소가 열리지 않게 합니다.
        setTimeout(() => { dropped = false; }, 50);
      }
    }

    list.addEventListener('pointerdown', (e) => {
      finish(false);
      const target = e.target.closest('.repo-item');
      if (!target || e.button || !e.isPrimary || e.target.closest('.repo-delete') || list.children.length < 2) return;
      [item, startX, startY, moved] = [target, e.clientX, e.clientY, false];
      grabY = e.clientY - target.getBoundingClientRect().top;
      timer = setTimeout(() => {
        // 누르는 사이 목록을 다시 그렸으면 같은 저장소의 새 칸을 집습니다.
        item = list.querySelector(`.repo-item[data-id="${target.dataset.id}"]`);
        if (!item) return;
        dragging = true;
        item.classList.add('dragging');
      }, REPO_HOLD_MS);
    });
    window.addEventListener('pointermove', (e) => {
      if (!item) return;
      const far = Math.hypot(e.clientX - startX, e.clientY - startY) > 6;
      if (!dragging) { if (far) finish(false); return; }   // 집히기 전에 움직이면 스크롤이나 잘못 누른 것입니다.
      if (!moved && !far) return;
      moved = true;
      const top = e.clientY - grabY, middle = top + item.offsetHeight / 2;
      const next = [...list.querySelectorAll('.repo-item:not(.dragging)')].find(el => {
        return middle < placeOf(el) + el.offsetHeight / 2;
      }) || null;
      if (item.nextElementSibling !== next) {
        glide(() => list.insertBefore(item, next), item);
        item.scrollIntoView({ block: 'nearest' });
      }
      item.style.transform = `translateY(${top - placeOf(item)}px)`;
    });
    window.addEventListener('pointerup', () => finish(true));
    window.addEventListener('pointercancel', () => finish(false));
    window.addEventListener('blur', () => finish(false));
    window.addEventListener('keydown', (e) => { if (e.key === 'Escape' && dragging) finish(false); });
    list.addEventListener('touchmove', (e) => { if (dragging) e.preventDefault(); }, { passive: false });   // 끄는 동안 화면이 스크롤되지 않게
    list.addEventListener('contextmenu', (e) => { if (dragging) e.preventDefault(); });
    list.addEventListener('click', (e) => { if (dropped) e.stopImmediatePropagation(); });
  }

  function paintCurrent(repo) {
    const box = $('currentRepo');
    box.hidden = !repo;
    const key = repo ? JSON.stringify([repo.id, repo.branch, repo.status, repo.last_commit_hash, repo.last_synced_at, repo.error_message, repo.issues_error, repo.has_token]) : '';
    if (key === shownRepo) return;
    shownRepo = key;
    if (!repo) return;
    const busy = isSyncing(repo);
    box.innerHTML = `
      <div class="repo-item-hd"><span>${esc(repo.name)}</span>
        <button id="refreshRepoBtn" type="button" title="${t`새로고침`}" aria-label="${t`새로고침`}"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 11a8 8 0 1 0-2.3 6.3M20 4v7h-7"/></svg></button></div>
      <div class="repo-meta">${busy ? `<span class="sync-dot"></span>${t`동기화 중`}` : `${t`마지막 동기화`} ${esc(repo.last_synced_at || '-')}`}</div>
      <div class="repo-meta">HEAD ${esc(repo.last_commit_hash || '-')}${busy ? '' : ` · <button id="syncNowBtn" type="button">${t`지금 동기화`}</button>`}</div>
      ${repo.status === 'error' ? `<div class="repo-error">${t`동기화 오류:`} ${esc(repo.error_message)}</div>` : ''}
      ${repo.issues_error ? `<div class="repo-error">${t`GitHub 이슈를 읽지 못해 마지막으로 읽은 내용으로 표시합니다 (읽은 적이 없으면 이 브랜치의 이슈 문서).`} ${esc(repo.issues_error)}</div>` : ''}
      <label class="branch-label" for="branchChoice">${t`브랜치 변경`}</label>
      <div class="branch-row">
        <span id="branchField"><input id="branchChoice" value="${esc(repo.branch)}" placeholder="${t`브랜치 이름`}" /></span>
        <button id="switchBranchBtn" type="button">${t`바꾸기`}</button>
      </div>
      ${repo.is_local_source ? `<div class="repo-meta">${t`내 폴더를 연결한 저장소라, 바꾸면 그 폴더의 브랜치도 실제로 바뀝니다.`}</div>` : ''}
      <div class="set-rows">
      <div id="workFolder" class="set-row" hidden></div>
      <div class="set-row">
        <span class="set-name">Token</span><span class="set-value">${repo.has_token ? t`저장됨` : t`미설정`}</span>
        <button id="openRepoSettingsBtn" type="button" aria-label="${t`Token 설정`}">${t`설정`}</button>
      </div>
      <div id="kitUpdate" class="set-row" hidden></div>
      </div>`;

    onClick($('openRepoSettingsBtn'), () => openRepoSettings(repo.id, onPick));
    if (!busy) onClick($('syncNowBtn'), async () => {
      await api(`/api/repos/${repo.id}/sync`, { method: 'POST' });
      showToast(t`동기화를 시작했습니다. 끝나면 화면이 바뀝니다.`);
      await onPick(repo.id);
    });
    onClick($('refreshRepoBtn'), () => onRefresh(repo.id));
    const button = $('switchBranchBtn');
    const choice = () => $('branchChoice').value.trim();
    // 다른 브랜치를 골랐을 때만 나옵니다. 동기화에 실패했으면 같은 브랜치도 다시 해 볼 수 있습니다.
    const update = () => {
      button.disabled = busy || !choice();
      button.hidden = busy || (choice() === repo.branch && repo.status !== 'error');
    };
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
      $('branchField').innerHTML = `<select id="branchChoice">${names.map(n =>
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
      <span class="set-name">${t`작업 규칙`}</span><span class="set-value">${t`새 내용이 있음`}</span>
      <button type="button" title="${t`바뀔 내용을 먼저 보여 줍니다`}">${t`적용`}</button>`;
    box.querySelector('button').addEventListener('click', () => openKitUpdate(repoId, () => loadKitUpdate(repoId)));
  }

  // 내 작업 폴더. 다른 PC 에서 보는 중이거나, 내 폴더를 그대로 등록한 저장소면 정할 것이 없어 나오지 않습니다.
  function paintFolder(repoId, folder) {
    const box = $('workFolder');
    box.hidden = !folder.available || folder.fixed;
    if (box.hidden) return;
    box.innerHTML = `
      <span class="set-name">${t`작업 폴더`}</span><span class="set-value">${folder.path ? esc(folder.path) : t`연결 안 됨`}</span>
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
    $('addRepoBtn').classList.toggle('main', !repos.length);   // 처음에는 저장소부터 연결해야 하므로 눈에 띄게 합니다.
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

  function openAddRepo() {
    const dialog = openAppDialog(t`저장소 연결`, `
      <label>${t`Git 주소 또는 폴더 경로`}<input data-url placeholder="${t`https://github.com/... 또는 /경로`}" spellcheck="false" /></label>
      <label>${t`브랜치 (선택)`}<input data-branch placeholder="${t`비우면 기본 브랜치`}" spellcheck="false" /></label>
      <label>${t`GitHub Token (비공개 저장소용, 선택)`}<input data-token type="password" /></label>
      <div class="update-state failed" role="alert" data-error></div>
      <div class="confirm-buttons"><button type="button" class="main" data-add>${t`저장 및 추적 시작`}</button></div>`);
    const value = (name) => dialog.querySelector(`[data-${name}]`).value.trim();
    const add = dialog.querySelector('[data-add]');
    const error = dialog.querySelector('[data-error]');
    onClick(add, async () => {
      error.textContent = '';
      if (!value('url')) { error.textContent = t`Git 주소 또는 폴더 경로를 입력하세요.`; return; }
      let made;
      try {
        made = await api('/api/repos', { method: 'POST', body: { git_url: value('url'), branch: value('branch'), github_token: value('token') } });
      } catch (err) {
        error.textContent = err.message;   // 적은 내용은 그대로 두어 고쳐서 다시 누를 수 있게 합니다.
        return;
      }
      dialog.close();
      showToast(`${t`등록됨:`} ${made.name}`, 'ok');
      await onPick(made.id);
    });
    dialog.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('input') && !e.isComposing) add.click(); });
    dialog.querySelector('[data-url]').focus();
  }

  async function deleteRepo(repo) {
    const ok = await confirmDanger({
      title: t`'${repo.name}' 저장소를 삭제할까요?`,
      bodyHtml: `
        ${t`이 앱에서 지워지며 되돌릴 수 없습니다. 다른 PC에서 보는 화면에서도 사라집니다.`}
        <ul>
          <li>${t`이 앱에 저장한 이해 정리와 이해완료 서명`}</li>
          <li>${t`직접 잇거나 끊은 이슈 연결`}</li>
          <li>${t`팀 공유 실험 기록`}</li>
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
  $('addRepoBtn').addEventListener('click', openAddRepo);
  $('reloadReposLink').addEventListener('click', load);
  setupReorder($('repoList'));   // 아래 click 보다 먼저 걸어야, 끌어 놓은 뒤의 click 을 막을 수 있습니다.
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
