/* 이슈 맵 · 기능 맵 · 워크플로 맵이 함께 쓰는 함수: 확대 · 축소, 화면 옮기기, 상자의 우클릭 목록, 저장소 고르기 */

const SVG_NS = 'http://www.w3.org/2000/svg';
const MAP_COLORS = Array.from({ length: 10 }, (_, i) => `var(--hue-${i + 1})`);   // 가지마다 다른 색 (common.css, 테마마다 다름)

/* 확대 · 축소, 화면 옮기기와 '전체 보기'. getSize() 는 확대 전 내용 크기 { w, h } 를 돌려줍니다.
   fill 이면 내용이 작아도 화면을 다 채웁니다 (노드를 빈 곳으로 끌 수 있게).
   Ctrl + 휠은 마우스 자리를 중심으로 확대 · 축소하고, 오른쪽 버튼으로 끌면 화면이 움직입니다.
   끌지 않고 상자를 오른쪽 버튼으로 누르면 pickBox(상자) 로 그 상자를 고른 뒤, 오른쪽 상세의 내용을 목록으로 띄웁니다. */
function createStageView({ getSize, pickBox, fill = false, maxFit = 1 }) {
  const wrap = document.querySelector('.canvas-wrap');
  const EDGE = 80;             // 끝까지 옮겨도 화면에 남는 지도의 폭
  let fitted = 1;              // '전체 보기'로 정한 배율
  let moved = false;           // '전체 보기' 뒤에 사람이 화면을 옮겼는지
  let slack = { x: 0, y: 0 };  // 지도 둘레의 여백. 지도가 화면보다 작아도 옮길 수 있게 둡니다.
  const view = {
    zoom: 1,
    apply() {
      const size = getSize();
      const w = fill ? Math.max(wrap.clientWidth / view.zoom, size.w) : size.w;
      const h = fill ? Math.max(wrap.clientHeight / view.zoom, size.h) : size.h;
      const before = slack;
      slack = size.w ? { x: Math.max(0, wrap.clientWidth - EDGE), y: Math.max(0, wrap.clientHeight - EDGE) } : { x: 0, y: 0 };
      $('mapStage').style.width = `${w}px`;
      $('mapStage').style.height = `${h}px`;
      $('mapStage').style.transform = `scale(${view.zoom})`;
      $('mapSizer').style.padding = `${slack.y}px ${slack.x}px`;
      $('mapSizer').style.width = `${Math.floor(w * view.zoom) + slack.x * 2}px`;
      $('mapSizer').style.height = `${Math.floor(h * view.zoom) + slack.y * 2}px`;
      if (slack.x !== before.x) wrap.scrollLeft += slack.x - before.x;
      if (slack.y !== before.y) wrap.scrollTop += slack.y - before.y;
    },
    // 배율을 바꿉니다. at(화면 좌표)에 있던 곳이 그 자리에 남습니다. 주지 않으면 화면 가운데입니다.
    set(value, at) {
      const area = wrap.getBoundingClientRect();
      const { x, y } = at || { x: area.left + wrap.clientWidth / 2, y: area.top + wrap.clientHeight / 2 };
      const old = $('mapStage').getBoundingClientRect();
      const ratio = view.zoom;
      view.zoom = Math.max(0.2, Math.min(2, value));
      view.apply();
      const now = $('mapStage').getBoundingClientRect();
      wrap.scrollLeft += now.left + (x - old.left) * view.zoom / ratio - x;
      wrap.scrollTop += now.top + (y - old.top) * view.zoom / ratio - y;
    },
    fit() {
      const size = getSize();
      if (size.w) {
        const tab = document.body.classList.contains('inspector-closed') ? 32 : 0;   // 오른쪽 끝의 여는 단추가 상자를 가리지 않게
        view.zoom = Math.max(0.4, Math.min(maxFit, (wrap.clientWidth - tab) / size.w, wrap.clientHeight / size.h));
        view.apply();
        const middle = (length, area) => fill ? 0 : (length * view.zoom - area) / 2;
        wrap.scrollLeft = slack.x + middle(size.w, wrap.clientWidth);
        wrap.scrollTop = slack.y + middle(size.h, wrap.clientHeight);
      }
      fitted = view.zoom;
      moved = false;
    },
    // 지도 자리의 폭이 바뀐 뒤 다시 맞춥니다. 사람이 직접 확대 · 축소하거나 옮긴 화면은 그대로 둡니다.
    refit() {
      if (view.zoom === fitted && !moved) view.fit();
      else view.apply();
    }
  };

  wrap.addEventListener('wheel', (e) => {
    moved = true;
    if (!e.ctrlKey && !e.metaKey) return;   // 그냥 휠은 위아래로 움직입니다.
    e.preventDefault();   // 브라우저의 페이지 확대를 막습니다.
    const step = Math.max(-50, Math.min(50, e.deltaY * (e.deltaMode ? 33 : 1)));
    view.set(view.zoom * Math.exp(-step * 0.0025), { x: e.clientX, y: e.clientY });
  }, { passive: false });

  const boxAt = (e) => e.target.closest('.n, .node');
  const openMenu = (box, e) => {
    pickBox(box);
    openBoxMenu(e.clientX, e.clientY);
  };

  let pan = null;
  wrap.addEventListener('pointerdown', (e) => {
    if (e.button !== 2) return;
    pan = { x: e.clientX, y: e.clientY, left: wrap.scrollLeft, top: wrap.scrollTop, box: boxAt(e), moved: false };
    wrap.setPointerCapture(e.pointerId);
  });
  wrap.addEventListener('pointermove', (e) => {
    if (!pan || !pan.moved && Math.hypot(e.clientX - pan.x, e.clientY - pan.y) < 5) return;   // 누르다 조금 흔들린 것은 끌기가 아닙니다.
    pan.moved = moved = true;
    wrap.classList.add('panning');
    wrap.scrollLeft = pan.left - (e.clientX - pan.x);
    wrap.scrollTop = pan.top - (e.clientY - pan.y);
  });
  const stopPan = () => {
    pan = null;
    wrap.classList.remove('panning');
  };
  wrap.addEventListener('pointerup', (e) => {
    const box = pan && !pan.moved && pan.box;
    stopPan();
    if (box) openMenu(box, e);
  });
  wrap.addEventListener('lostpointercapture', stopPan);
  wrap.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    if (e.button !== 2 && boxAt(e)) openMenu(boxAt(e), e);   // 키보드의 메뉴 키, 화면을 길게 누르기
  });

  $('zoomOutBtn').addEventListener('click', () => view.set(view.zoom - 0.1));
  $('zoomInBtn').addEventListener('click', () => view.set(view.zoom + 0.1));
  $('zoomFitBtn').addEventListener('click', view.fit);
  window.addEventListener('resize', view.apply);
  return view;
}

/* draw() 로 다시 그려도 find() 의 상자가 화면의 같은 자리에 있게 합니다. 다시 그린 상자를 돌려줍니다. */
function drawAround(find, draw) {
  const wrap = document.querySelector('.canvas-wrap');
  const before = find()?.getBoundingClientRect();
  draw();
  const box = find();
  if (before && box) {
    const after = box.getBoundingClientRect();
    wrap.scrollLeft += after.left - before.left;
    wrap.scrollTop += after.top - before.top;
  }
  return box;
}

/* 오른쪽 상세에서 누를 수 있는 것들을 제목(.sec-title)별로 모아, 그 자리에 짧은 목록으로 띄웁니다. 고르면 오른쪽에서 누른 것과 같습니다.
   제목이 없는 곳은 data-menu-title 로 이름을 붙이고, 목록에 넣지 않을 것은 data-no-menu 로 표시합니다. */
const MENU_ROWS = 5;   // 한 제목 아래 처음에 보여 주는 수
function openBoxMenu(x, y) {
  const inspector = $('inspector');
  const textOf = (el) => {
    const copy = (el.matches('.link-card') ? el.firstElementChild : el).cloneNode(true);
    copy.querySelectorAll('button, .muted, .pill, .cnt, .tag, [aria-hidden]').forEach(part => part.remove());
    return copy.textContent.replace(/\s+/g, ' ').trim();
  };
  const groups = [];
  const add = (title, own = null) => groups[groups.push({ title, own, items: [] }) - 1];
  inspector.querySelectorAll('.sec-title, a[href], button, .link-card').forEach(el => {
    if (el.matches('.sec-title')) return add(textOf(el));
    if (el.closest('[data-no-menu]') || el.parentElement.closest('a, button, .link-card, .sec-title')) return;
    const own = el.closest('[data-menu-title]');
    const last = groups[groups.length - 1];
    const group = last && last.own === own ? last : add(own ? own.dataset.menuTitle : '', own);
    group.items.push(el);
  });
  const isGithub = (el) => el.matches('.code-link');
  groups.filter(g => g.own).forEach(g => g.items.sort((a, b) => isGithub(a) - isGithub(b)));   // GitHub 은 맨 아래에

  const menu = document.createElement('div');
  menu.className = 'box-menu';
  menu.tabIndex = -1;
  menu.setAttribute('role', 'menu');
  const put = (tag, cls, text, to = menu) => {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    return to.appendChild(el);
  };
  const titles = inspector.querySelectorAll('h2');
  menu.setAttribute('aria-label', put('div', 'box-menu-hd', titles.length ? textOf(titles[titles.length - 1]) : '').textContent);
  const shown = groups.filter(g => g.items.length);
  shown.forEach(({ title, own, items }) => {
    const part = put('div', 'box-menu-part', '');
    if (title) put('div', 'box-menu-title', title, part);
    items.forEach((from, i) => {
      const isLink = from.tagName === 'A';
      const row = put(isLink ? 'a' : 'button', 'box-menu-row', '', part);
      row.setAttribute('role', 'menuitem');
      const text = own && isGithub(from) ? t`GitHub에서 열기` : textOf(from);
      put('span', 'text', from.dataset.ways ? text.split('/').pop() : text, row);   // 긴 경로는 파일 이름이 잘리므로 이름만
      row.title = text;
      if (from.target === '_blank') put('span', 'where', own ? '↗' : 'GitHub ↗', row);
      row.hidden = i >= MENU_ROWS && items.length > MENU_ROWS + 1;
      if (isLink) Object.assign(row, { href: from.href, target: from.target, rel: from.rel });
      else row.type = 'button';
      row.addEventListener('click', () => {
        close();
        // 목록에서 골랐을 때 다르게 움직일 것은 'menu-pick' 을 받아 preventDefault() 합니다.
        if (!isLink && from.dispatchEvent(new CustomEvent('menu-pick', { cancelable: true }))) from.click();
      });
      if (!from.dataset.ways) return;
      // 파일을 가리키는 줄: 이동하지 않고 바로 여는 작은 버튼을 끝에 붙입니다 (file_open.js).
      const line = put('div', 'box-menu-line', '', part);
      line.hidden = row.hidden;
      row.hidden = false;
      line.append(row);
      from.dataset.ways.split(' ').forEach(way => {
        const [label, hint] = { view: [t`열기`, t`파일 직접 열기`], editor: ['VS Code', t`VS Code로 열기`] }[way];
        const small = put('button', 'box-menu-way', label, line);
        small.type = 'button';
        small.title = hint;
        small.setAttribute('aria-label', `${text} ${hint}`);
        small.addEventListener('click', () => {
          close();
          from.dispatchEvent(new CustomEvent('open-file', { bubbles: true, detail: way }));
        });
      });
    });
    const rest = [...part.children].filter(row => row.hidden);
    if (!rest.length) return;
    const more = put('button', 'box-menu-row more', t`${rest.length}개 더 보기`, part);
    more.type = 'button';
    more.addEventListener('click', () => {
      rest.forEach(row => { row.hidden = false; });
      more.remove();
      (rest[0].querySelector('.box-menu-row') || rest[0]).focus();
      place();
    });
  });
  if (!shown.length) put('div', 'box-menu-title', t`이어지는 항목이 없습니다.`);

  const place = () => {
    menu.style.left = `${Math.max(8, Math.min(x + 2, innerWidth - menu.offsetWidth - 8))}px`;
    menu.style.top = `${Math.max(8, Math.min(y + 2, innerHeight - menu.offsetHeight - 8))}px`;
  };
  const onPress = (e) => { if (!menu.contains(e.target)) close(); };
  const onKey = (e) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopImmediatePropagation();   // 목록만 닫고, 맵의 선택은 그대로 둡니다.
      close();
      return;
    }
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const rows = [...menu.querySelectorAll('.box-menu-row')].filter(row => !row.closest('[hidden]'));
    const at = rows.indexOf(document.activeElement);
    rows[at < 0 ? (step > 0 ? 0 : rows.length - 1) : (at + step + rows.length) % rows.length]?.focus();
  };
  const watch = new MutationObserver(() => close());   // 오른쪽 내용이 바뀌면 이 목록은 옛것입니다.
  function close() {
    watch.disconnect();
    menu.remove();
    window.removeEventListener('pointerdown', onPress, true);
    window.removeEventListener('wheel', onPress, true);
    window.removeEventListener('keydown', onKey, true);
    window.removeEventListener('resize', close);
  }
  menu.addEventListener('contextmenu', (e) => e.preventDefault());
  document.body.appendChild(menu);
  place();
  menu.focus({ preventScroll: true });
  watch.observe(inspector, { childList: true });
  window.addEventListener('pointerdown', onPress, true);
  window.addEventListener('wheel', onPress, true);
  window.addEventListener('keydown', onKey, true);
  window.addEventListener('resize', close);
}

/* 한 파일의 이슈와 최근 커밋. 함수가 아니라 파일 단위로 기록된 것입니다. */
const fileRecord = (repo, path) => ((repo.data || {}).files || []).find(f => f.path === path) || { issue_ids: [], recent_commits: [] };
function fileHistoryHtml(repo, path) {
  const issues = (repo.data || {}).issues || {};
  const file = fileRecord(repo, path);
  const ids = [...file.issue_ids].sort((a, b) => isClosedIssue(issues[a]) - isClosedIssue(issues[b]) || a.localeCompare(b));
  return `
    <div class="sec-title">${t`이 파일의 이슈 (${ids.length}건)`}</div>
    <div>${ids.map(id => {
      const iss = issues[id] || { title: '', status: '' };
      return `<a class="card" href="/workspace?repo_id=${repo.id}&issue_id=${encodeURIComponent(id)}">${kindTag(iss)}<b>[${esc(id)}]</b> ${esc(iss.title)} ${statusPill(iss)}</a>`;
    }).join('') || `<div class="box muted">${t`이 파일에 연결된 이슈가 없습니다.`}</div>`}</div>
    <div class="sec-title">${t`이 파일을 고친 최근 커밋`}</div>
    <div>${file.recent_commits.map(c => `<div class="box" style="margin-bottom:8px;"><code>${esc(c.hash)}</code> <span class="muted">${esc(c.date)}</span><div>${esc(c.message)}</div></div>`).join('')
      || `<div class="box muted">${t`최근 커밋에서 고친 기록이 없습니다.`}</div>`}</div>`;
}

// 주소의 ?repo_id= → 마지막으로 본 저장소 → 이슈와 기능이 가장 많이 기록된 저장소 순으로 고릅니다.
function pickRepo(repos) {
  const byId = (id) => repos.find(r => r.id === Number(id));
  const recorded = ({ summary: s = {} }) => (s.total_issues || 0) + (s.tracked_features || 0);
  return byId(new URLSearchParams(location.search).get('repo_id')) || byId(readStore(LAST_REPO_KEY))
    || repos.reduce((best, r) => recorded(r) > recorded(best) ? r : best);
}

/* 오른쪽 상세 칸을 열고 닫고 너비를 바꿉니다. 세 맵이 같은 상태를 씁니다.
   show(열기): 꼭 보여 줄 것이 있을 때 부릅니다. 사람이 고른 상태는 바꾸지 않습니다. */
function createInspectorPanel() {
  const key = 'vibe_tracker_inspector_open';
  const edge = document.createElement('div');
  edge.className = 'inspector-edge';
  edge.innerHTML = `${SPLIT_HANDLE}<button id="inspectorToggleBtn" type="button" aria-controls="inspector"></button>`;
  $('inspector').before(edge);
  const button = $('inspectorToggleBtn');

  function show(open) {
    document.body.classList.toggle('inspector-closed', !open);
    button.textContent = open ? '›' : '‹';
    button.title = open ? t`오른쪽 칸 닫기` : t`오른쪽 칸 열기`;
    button.setAttribute('aria-label', button.title);
    button.setAttribute('aria-expanded', open);
  }
  button.addEventListener('click', () => {
    const open = document.body.classList.contains('inspector-closed');
    document.body.classList.add('sidebar-animate');
    show(open);
    writeStore(key, open);
  });
  bindSplitHandle(document.body, { key: 'vibe_tracker_inspector_width', prop: '--inspector-width', panelOf: () => $('inspector'), side: 'right' });
  const restore = () => show(readStore(key, true));
  restore();
  window.addEventListener('pageshow', (e) => { if (e.persisted) restore(); });
  return { show };
}

/* 이슈 맵 · 기능 맵이 똑같이 쓰는 틀: 왼쪽 사이드바, 지금 저장소와 화면 탭, 동기화가 끝나면 다시 그리기.
   load(id) 는 그 저장소를 읽어 그리는 함수입니다. 읽은 저장소를 page.watchSync(repo) 에 넘기면 동기화를 지켜보고,
   그릴 것이 없으면 page.showEmpty(repo, 안내) 를 부릅니다. page.open(id) 는 그 저장소를 다시 읽어 그립니다.
   page.showPanel() 은 닫아 둔 오른쪽 상세 칸을 이번만 엽니다. */
function createMapPage({ view, load }) {
  let currentId = null;
  let syncWatch = null;
  let repoList = [];
  const panel = createInspectorPanel();

  function paintRepoLabel() {
    const repo = repoList.find(r => r.id === currentId);
    const branch = repo && (repo.branch || t`기본`);
    $('repoLabel').innerHTML = repo ? `<b>${esc(repo.name)}</b><span class="pill pill-info">${esc(branch)}</span>` : '';
    $('repoLabel').title = repo ? `${repo.name} (${branch})` : '';
  }

  async function open(id) {
    currentId = id;
    syncWatch = null;
    paintRepoLabel();
    sidebar.markCurrent();
    linkPagesTo(id);
    history.replaceState(null, '', `?repo_id=${id}`);
    writeStore(LAST_REPO_KEY, id);
    try {
      await load(id);
    } catch (err) {
      if (currentId !== id) return;
      $('inspector').innerHTML = `<div class="box">${esc(err.message)}</div>`;
      panel.show(true);
      showToast(err.message, 'error');
    }
  }

  const sidebar = createSidebar({
    getCurrentId: () => currentId,
    onList: (repos) => { repoList = repos; paintRepoLabel(); },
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
          const changed = contentKey(state) !== contentKey(repo);
          if (changed || stage) await reopen(repo.id);
          else await sidebar.load();
          if (state.status === 'error') showToast(`${t`동기화하지 못했습니다.`} ${state.error_message}`, 'error');
          else if (changed) showToast(t`'${state.branch}' 브랜치의 새 내용으로 지도를 바꿨습니다.`, 'ok');
          return;
        }
        if (stage) stage.textContent = state.stage || t`기다리는 중`;
      } catch (err) {
        if (stage) stage.textContent = err.message;
      }
      setTimeout(tick, 1500);
    };
    setTimeout(tick, 1000);
  }

  function showEmpty(repo, noneHtml) {
    const reason = isSyncing(repo)
      ? `<div class="box" role="status">${t`동기화 중`} · <span id="syncStage">${t`기다리는 중`}</span></div>
         <div class="muted">${t`처음 받는 저장소는 1~2분 걸릴 수 있습니다. 끝나면 자동으로 나타납니다.`}</div>`
      : repo.status === 'error'
        ? `<div class="box" style="color:var(--danger-text);">${t`동기화 오류:`} ${esc(repo.error_message)}</div>
           <div class="muted">${t`브랜치와 Token 은 왼쪽 사이드바에서 고칠 수 있습니다.`}</div>`
        : noneHtml;
    $('inspector').innerHTML = `<h2 style="font-size:1rem; color:var(--accent);">${esc(repo.name)}</h2>${reason}`;
    panel.show(true);
  }

  async function start() {
    slidePageTabs();
    new ResizeObserver(view.refit).observe(document.querySelector('.canvas-wrap'));   // 사이드바가 움직이는 동안 지도도 함께 맞춤
    const repos = await sidebar.load();
    if (repos && repos.length) {
      await open(pickRepo(repos).id);
      return;
    }
    if (repos) sidebar.show(true);
    panel.show(true);
    $('inspector').innerHTML = `<div class="box">${repos
      ? t`등록된 저장소가 없습니다. 왼쪽에서 저장소를 연결하면 지도가 나타납니다.`
      : t`저장소 목록을 불러오지 못했습니다. 서버가 켜져 있는지 확인해 주세요.`}</div>`;
  }

  return { start, open: reopen, watchSync, showEmpty, showPanel: () => panel.show(true) };
}
