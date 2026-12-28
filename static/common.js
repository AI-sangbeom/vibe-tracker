/* 모든 화면이 함께 쓰는 함수. 각 HTML 의 스크립트보다 먼저 읽습니다. */

translatePage();   // HTML 에 적힌 글. 이슈 제목 같은 내용이 들어가기 전에 바꿉니다 (i18n.js).

const DONE_STATUSES = ['closed', 'done', '완료', 'resolved', '취소'];  // tracker/config.py 의 DONE_STATUSES 와 같게
const LAST_REPO_KEY = 'vibe_tracker_last_repo';   // 마지막으로 본 저장소. 주소에 저장소가 없으면 이것을 엽니다.

const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
const isClosedIssue = (iss) => DONE_STATUSES.includes((iss || {}).status);
const isSyncing = (repo) => ['syncing', 'pending'].includes(repo.status);
const statusLabel = (iss) => iss.status === 'undocumented' ? t`문서 미작성` : tMsg(iss.status);
const KIND_NAMES = { bug: t`버그`, feature: t`기능 추가` };
const kindTag = (iss) => { const kind = iss.kind === 'feature' ? 'feature' : 'bug'; return `<span class="kind-tag" data-kind="${kind}" title="${KIND_NAMES[kind]}">${kind === 'feature' ? 'FEA' : 'BUG'}</span>`; };
const statusPill = (iss) => `<span class="pill pill-status" data-status="${esc(iss.status)}">${esc(statusLabel(iss))}</span>`;   // 색은 common.css

// 브라우저에 저장한 값. 저장이 막힌 브라우저에서도 화면은 그대로 쓸 수 있습니다.
function readStore(key, fallback = null) {
  try {
    const raw = localStorage.getItem(key);
    return raw === null ? fallback : JSON.parse(raw);
  } catch (_) {
    return fallback;
  }
}
function writeStore(key, value) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
  } catch (_) { /* 저장하지 못해도 이번 화면에서는 그대로 동작합니다. */ }
}

const SPLIT_HANDLE = `<div class="split-handle" role="separator" aria-orientation="vertical" tabindex="0" aria-label="${t`좌우 너비 조절`}" title="${t`끌어서 좌우 너비 조절 · 두 번 누르면 처음 너비로`}"></div>`;

/* root 안의 손잡이(SPLIT_HANDLE)를 끌어 칸의 너비를 바꾸고, 이 브라우저에 남깁니다. 손잡이를 다시 그려도 됩니다.
   key: 저장할 이름 · prop: root 에 적을 CSS 변수 · panelOf(손잡이): 너비가 바뀔 칸 · side: 그 칸이 손잡이의 어느 쪽인지 */
function bindSplitHandle(root, { key, prop, panelOf, side = 'left' }) {
  const sign = side === 'left' ? 1 : -1;
  const setWidth = (width) => width ? root.style.setProperty(prop, `${width}px`) : root.style.removeProperty(prop);
  const restore = () => setWidth(Number(readStore(key)) || null);
  // 화면에 실제로 놓인 너비(너무 좁거나 넓으면 CSS 가 막은 값)를 남깁니다.
  const save = (handle) => {
    const width = Math.round(panelOf(handle).getBoundingClientRect().width);
    setWidth(width);
    writeStore(key, width);
  };
  const on = (type, run) => root.addEventListener(type, (e) => {
    const handle = e.target.closest('.split-handle');
    if (handle) run(e, handle);
  });
  let start = null;   // 잡았을 때의 자리와 너비
  on('pointerdown', (e, handle) => {
    if (e.button !== 0) return;
    start = { x: e.clientX, width: panelOf(handle).getBoundingClientRect().width };
    handle.setPointerCapture(e.pointerId);
  });
  on('pointermove', (e, handle) => {
    if (!handle.hasPointerCapture(e.pointerId)) return;
    handle.classList.add('dragging');
    setWidth(Math.max(1, start.width + sign * (e.clientX - start.x)));
  });
  on('lostpointercapture', (e, handle) => {
    if (!handle.classList.contains('dragging')) return;
    handle.classList.remove('dragging');
    save(handle);
  });
  on('dblclick', () => { setWidth(null); writeStore(key, null); });
  on('keydown', (e, handle) => {
    const step = { ArrowLeft: -20, ArrowRight: 20 }[e.key];
    if (!step) return;
    e.preventDefault();
    setWidth(panelOf(handle).getBoundingClientRect().width + sign * step);
    save(handle);
  });
  restore();
  window.addEventListener('pageshow', (e) => { if (e.persisted) restore(); });
}

// 지금 보는 브랜치의 파일을 GitHub 에서 여는 주소. GitHub 저장소가 아니면 빈 글
function codeUrl(repo, path, line = 0) {
  // 서버를 다시 켜기 전이면 github_name 이 없어 등록한 주소에서 찾습니다.
  const name = repo.github_name ?? (String(repo.git_url).match(/^https:\/\/github\.com\/([^/]+\/[^/]+?)(?:\.git)?\/?$/) || [])[1];
  if (!name) return '';
  const encode = (text) => text.split('/').map(encodeURIComponent).join('/');
  return `https://github.com/${encode(name)}/blob/${encode(repo.branch || 'HEAD')}/${encode(path)}${line ? `#L${line}` : ''}`;
}

/* GitHub 에서 파일을 여는 링크. 새 탭으로 열립니다. GitHub 저장소가 아니면 글자만 돌려줍니다.
   line 을 주면 그 줄에서 열립니다. */
function codeLinkHtml(repo, path, line = 0) {
  const url = codeUrl(repo, path, line);
  if (!url) return esc(path);
  // 화살표만 다음 줄로 떨어지지 않게 파일 이름과 묶습니다.
  const cut = path.lastIndexOf('/') + 1;
  return `<a class="code-link" href="${esc(url)}" target="_blank" rel="noopener" title="${t`GitHub에서 열기`}">${esc(path.slice(0, cut))}<span class="file">${esc(path.slice(cut))}<span aria-hidden="true"> ↗</span></span></a>`;
}

// 이슈의 GitHub 링크. 동기화하는 브랜치와 다른 브랜치의 이슈면 그 이름도 적습니다.
function githubIssueHtml(repo, iss) {
  if (!iss.github_url) return '';
  const other = iss.github_branch && !isClosedIssue(iss) && iss.github_branch !== repo.branch ? ` ${t`(${esc(iss.github_branch)} 브랜치)`}` : '';
  return `<a class="code-link" href="${esc(iss.github_url)}" target="_blank" rel="noopener" title="${t`GitHub에서 열기`}">GitHub #${esc(iss.github_number)}<span aria-hidden="true"> ↗</span></a>${other}`;
}

// 저장소의 내용이 바뀌었는지 보는 값. GitHub 이슈는 새 커밋이 없어도 바뀝니다.
const contentKey = (repo) => `${repo.last_commit_hash}:${repo.issues_revision || ''}`;

/* 서버에 묻고 JSON 을 돌려줍니다. 실패하면 화면에 그대로 보여 줄 수 있는 문장으로 예외를 냅니다.
   api('/api/repos')  ·  api('/api/repos/1/branch', { method: 'PUT', body: { branch: 'main' } }) */
async function api(path, { method = 'GET', body } = {}) {
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body)
    });
  } catch (_) {
    throw new Error(t`서버에 연결하지 못했습니다. 서버가 켜져 있는지 확인해 주세요.`);
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = data && data.detail;
    const err = new Error(typeof detail === 'string' && detail ? tMsg(detail) : t`요청을 처리하지 못했습니다 (${res.status}).`);
    err.status = res.status;
    throw err;
  }
  return translateReply(data);
}

// 화면을 막지 않는 알림. type: info · ok · warn · error (오류는 더 오래 보입니다)
function showToast(message, type = 'info') {
  let box = document.querySelector('.toasts');
  if (!box) {
    box = document.createElement('div');
    box.className = 'toasts';
    box.popover = 'manual';   // 팝업(dialog)이 떠 있어도 그 위에 보이게
    document.body.appendChild(box);
  }
  const toast = document.createElement('div');
  toast.className = `toast ${type}`;
  toast.setAttribute('role', type === 'error' ? 'alert' : 'status');
  const text = document.createElement('span');
  text.textContent = message;
  const close = document.createElement('button');
  close.type = 'button';
  close.setAttribute('aria-label', t`알림 닫기`);
  close.textContent = '×';
  close.addEventListener('click', () => toast.remove());
  toast.append(text, close);
  box.appendChild(toast);
  while (box.children.length > 4) box.firstElementChild.remove();
  if (box.showPopover) {
    if (box.matches(':popover-open')) box.hidePopover();
    box.showPopover();   // 나중에 띄운 것이 위에 오므로 알림마다 다시 띄웁니다.
  }

  let timer;
  const start = () => { timer = setTimeout(() => toast.remove(), type === 'error' || type === 'warn' ? 8000 : 3500); };
  toast.addEventListener('mouseenter', () => clearTimeout(timer));
  toast.addEventListener('mouseleave', start);
  start();
}

// 누르면 실행하고, 끝날 때까지 다시 눌리지 않게 막고, 실패하면 알려 줍니다.
function onClick(button, action) {
  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      await action();
    } catch (err) {
      showToast(err.message, 'error');
    } finally {
      button.disabled = false;
    }
  });
}

async function copyText(text) {
  let copied = false;
  try {
    await navigator.clipboard.writeText(text);
    copied = true;
  } catch (_) {
    // 다른 PC 에서 http://IP 로 열면 navigator.clipboard 가 없어, 예전 방법으로 복사합니다.
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.cssText = 'position:fixed; opacity:0;';
    (document.querySelector('dialog[open]') || document.body).appendChild(ta);   // 팝업이 떠 있으면 바깥은 선택되지 않습니다.
    ta.select();
    copied = document.execCommand('copy');
    ta.remove();
  }
  showToast(copied ? t`클립보드에 복사했습니다.` : t`복사하지 못했습니다. 내용을 직접 선택해 복사해 주세요.`, copied ? 'ok' : 'error');
}

/* 나란히 놓인 버튼 중 하나를 고르는 칸에 움직이는 강조 상자를 깝니다. 고른 버튼의 .active 만 바꾸면 상자가 따라갑니다.
   누를 때마다 칸을 통째로 다시 그리는 화면도 있어, 직전 자리를 name 으로 기억했다가 거기서부터 움직입니다. */
const slidePositions = {};
function slideChoice(bar, name) {
  const buttons = [...bar.querySelectorAll(':scope > button, :scope > a')];
  const box = document.createElement('span');
  box.className = 'slide-box';
  bar.classList.add('slide-group');
  bar.prepend(box);

  const activeIndex = () => buttons.findIndex(b => b.classList.contains('active'));
  const place = (index, animate) => {
    const b = buttons[index];
    if (!b) return;
    slidePositions[name] = index;
    box.classList.toggle('moving', animate);
    box.style.transform = `translate(${b.offsetLeft}px, ${b.offsetTop}px)`;
    box.style.width = `${b.offsetWidth}px`;
    box.style.height = `${b.offsetHeight}px`;
  };

  const before = slidePositions[name];
  const now = activeIndex();
  if (before !== undefined && before !== now) {
    place(before, false);
    box.getBoundingClientRect();   // 직전 자리를 먼저 그려야 거기서부터 움직입니다.
    place(now, true);
  } else {
    place(now, false);
  }
  box.addEventListener('transitionend', () => box.classList.remove('moving'));
  new MutationObserver(() => {
    if (activeIndex() !== slidePositions[name]) place(activeIndex(), true);
  }).observe(bar, { subtree: true, attributeFilter: ['class'] });
  // 창이나 사이드바 때문에 폭이 바뀌면 바로 따라가고, 움직이는 중이면 새 자리로 이어서 갑니다.
  new ResizeObserver(() => place(activeIndex(), box.classList.contains('moving'))).observe(bar);
}

/* 되돌릴 수 없는 일을 하기 전에 묻습니다. 확인을 누르면 true, 취소 · Esc 면 false 를 돌려줍니다. bodyHtml 은 esc() 를 거친 HTML. */
function confirmDanger({ title, bodyHtml, confirmText, look = 'danger' }) {
  return new Promise(resolve => {
    const dialog = document.createElement('dialog');
    dialog.className = 'confirm-dialog';
    dialog.innerHTML = `
      <form method="dialog">
        <h2>${esc(title)}</h2>
        <div class="confirm-body">${bodyHtml}</div>
        <div class="confirm-buttons">
          <button value="" autofocus>${t`취소`}</button>
          <button value="ok" class="${look}">${esc(confirmText)}</button>
        </div>
      </form>`;
    dialog.addEventListener('close', () => {
      dialog.remove();
      resolve(dialog.returnValue === 'ok');
    });
    document.body.appendChild(dialog);
    dialog.showModal();
  });
}
