/* 이슈 맵 · 기능 맵이 함께 쓰는 함수: 확대 · 축소, 저장소 고르기 */

const SVG_NS = 'http://www.w3.org/2000/svg';

/* 확대 · 축소와 '전체 보기'. getSize() 는 확대 전 내용 크기 { w, h } 를 돌려줍니다.
   fill 이면 내용이 작아도 화면을 다 채웁니다 (노드를 빈 곳으로 끌 수 있게). */
function createStageView({ getSize, fill = false, maxFit = 1 }) {
  const wrap = document.querySelector('.canvas-wrap');
  let fitted = 1;   // '전체 보기'로 정한 배율
  const view = {
    zoom: 1,
    apply() {
      const size = getSize();
      const w = fill ? Math.max(wrap.clientWidth / view.zoom, size.w) : size.w;
      const h = fill ? Math.max(wrap.clientHeight / view.zoom, size.h) : size.h;
      $('mapStage').style.width = `${w}px`;
      $('mapStage').style.height = `${h}px`;
      $('mapStage').style.transform = `scale(${view.zoom})`;
      $('mapSizer').style.width = `${Math.floor(w * view.zoom)}px`;
      $('mapSizer').style.height = `${Math.floor(h * view.zoom)}px`;
    },
    set(value) {
      view.zoom = Math.max(0.4, Math.min(1.6, value));
      view.apply();
    },
    fit() {
      const size = getSize();
      if (size.w) view.set(Math.min(maxFit, wrap.offsetWidth / size.w, wrap.offsetHeight / size.h));
      fitted = view.zoom;
    },
    // 지도 자리의 폭이 바뀐 뒤 다시 맞춥니다. 사람이 직접 확대 · 축소한 배율은 그대로 둡니다.
    refit() {
      if (view.zoom === fitted) view.fit();
      else view.apply();
    }
  };
  $('zoomOutBtn').addEventListener('click', () => view.set(view.zoom - 0.1));
  $('zoomInBtn').addEventListener('click', () => view.set(view.zoom + 0.1));
  $('zoomFitBtn').addEventListener('click', view.fit);
  window.addEventListener('resize', view.apply);
  return view;
}

// 주소의 ?repo_id= → 마지막으로 본 저장소 → 이슈와 기능이 가장 많이 기록된 저장소 순으로 고릅니다.
function pickRepo(repos) {
  const byId = (id) => repos.find(r => r.id === Number(id));
  const recorded = ({ summary: s = {} }) => (s.total_issues || 0) + (s.tracked_features || 0);
  return byId(new URLSearchParams(location.search).get('repo_id')) || byId(readStore(LAST_REPO_KEY))
    || repos.reduce((best, r) => recorded(r) > recorded(best) ? r : best);
}

/* 이슈 맵 · 기능 맵이 똑같이 쓰는 틀: 왼쪽 사이드바, 위쪽 저장소 선택과 맵 탭, 동기화가 끝나면 다시 그리기.
   load(id) 는 그 저장소를 읽어 그리는 함수입니다. 읽은 저장소를 page.watchSync(repo) 에 넘기면 동기화를 지켜보고,
   그릴 것이 없으면 page.showEmpty(repo, 안내) 를 부릅니다. page.open(id) 는 그 저장소를 다시 읽어 그립니다. */
function createMapPage({ view, load }) {
  let currentId = null;
  let syncWatch = null;

  function fillSelect(repos) {
    $('repoSelect').innerHTML = repos.map(r =>
      `<option value="${r.id}" ${r.id === currentId ? 'selected' : ''}>${esc(r.name)} (${esc(r.branch || '기본')})</option>`).join('');
  }

  async function open(id) {
    currentId = id;
    syncWatch = null;
    $('repoSelect').value = id;
    sidebar.markCurrent();
    const query = `?repo_id=${id}`;
    document.querySelectorAll('a[data-repo-link]').forEach(a => { a.href = a.dataset.repoLink + query; });
    history.replaceState(null, '', query);
    writeStore(LAST_REPO_KEY, id);
    try {
      await load(id);
    } catch (err) {
      if (currentId !== id) return;
      $('inspector').innerHTML = `<div class="box">${esc(err.message)}</div>`;
      showToast(err.message, 'error');
    }
  }

  const sidebar = createSidebar({
    storeKey: 'vibe_tracker_map_sidebar_open',
    getCurrentId: () => currentId,
    onList: fillSelect,
    onPick: async (id) => {
      await reopen(id);
    }
  });

  async function reopen(id) {
    await open(id);
    await sidebar.load();   // 지도를 읽는 사이 동기화가 끝났을 수 있어, 목록은 나중에 읽습니다.
  }

  // 동기화가 끝나기를 기다렸다가, 내용이 달라졌으면 지도를 다시 그립니다.
  function watchSync(repo) {
    if (!isSyncing(repo)) return;
    const watch = syncWatch = {};
    const tick = async () => {
      if (syncWatch !== watch) return;   // 그사이 다른 저장소를 골랐거나 다시 그렸음
      const stage = $('syncStage');      // 아직 그릴 것이 없을 때만 있습니다 (showEmpty).
      try {
        const state = await api(`/api/repos/${repo.id}/status`);
        if (syncWatch !== watch) return;
        if (!isSyncing(state)) {
          const changed = state.last_commit_hash !== repo.last_commit_hash;
          if (changed || stage) await reopen(repo.id);
          else await sidebar.load();
          if (state.status === 'error') showToast(`동기화하지 못했습니다. ${state.error_message}`, 'error');
          else if (changed) showToast(`'${state.branch}' 브랜치의 새 내용으로 지도를 바꿨습니다.`, 'ok');
          return;
        }
        if (stage) stage.textContent = state.stage || '기다리는 중';
      } catch (err) {
        if (stage) stage.textContent = err.message;
      }
      setTimeout(tick, 1500);
    };
    setTimeout(tick, 1000);
  }

  function showEmpty(repo, noneHtml) {
    const reason = isSyncing(repo)
      ? `<div class="box" role="status">동기화 중 · <span id="syncStage">기다리는 중</span></div>
         <div class="muted">처음 받는 저장소는 1~2분 걸릴 수 있습니다. 끝나면 자동으로 나타납니다.</div>`
      : repo.status === 'error'
        ? `<div class="box" style="color:#fda4af;">동기화 오류: ${esc(repo.error_message)}</div>
           <div class="muted">브랜치는 왼쪽에서, Token 은 '작업 상세' 화면에서 고칠 수 있습니다.</div>`
        : noneHtml;
    $('inspector').innerHTML = `<h2 style="font-size:1rem; color:var(--accent);">${esc(repo.name)}</h2>${reason}`;
  }

  // 맵 탭은 다른 페이지로 가는 링크라, 떠난 탭의 자리를 적어 두었다가 새 페이지에서 거기부터 움직입니다.
  function slideMapTabs() {
    const tabs = document.querySelector('.map-tabs');
    const key = 'vibe_tracker_map_tab_from';
    const from = readStore(key);
    writeStore(key, null);
    if (from !== null) slidePositions.mapTab = from;
    slideChoice(tabs, 'mapTab');
    tabs.addEventListener('click', (e) => {
      if (e.target.closest('a[data-repo-link]') && !e.ctrlKey && !e.metaKey && !e.shiftKey) writeStore(key, slidePositions.mapTab);
    });
  }

  async function start() {
    slideMapTabs();
    $('repoSelect').addEventListener('change', (e) => open(Number(e.target.value)));
    new ResizeObserver(view.refit).observe(document.querySelector('.canvas-wrap'));   // 사이드바가 움직이는 동안 지도도 함께 맞춤
    const repos = await sidebar.load();
    if (repos && repos.length) {
      await open(pickRepo(repos).id);
      return;
    }
    if (repos) sidebar.show(true);
    $('inspector').innerHTML = `<div class="box">${repos
      ? '등록된 저장소가 없습니다. 왼쪽에서 저장소를 연결하면 지도가 나타납니다.'
      : '저장소 목록을 불러오지 못했습니다. 서버가 켜져 있는지 확인해 주세요.'}</div>`;
  }

  return { start, open: reopen, watchSync, showEmpty };
}
