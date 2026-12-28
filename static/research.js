(() => {
  const fields = {
    title: t`실험 제목`, question: t`연구 질문`, hypothesis: t`가설`, reference: 'URL · DOI · arXiv', conditions: t`실험 조건`,
    dataset: t`데이터셋 및 버전`, environment: t`실행 환경 및 패키지`,
    results: t`결과 및 측정값`, notes: t`해석 및 다음 실험`, revision: t`코드 버전`, author: t`기록자`
  };
  const form = $('experiment');
  const inputs = form.elements;
  let kind, evidence, sharing, editing, records = [], shownRuns = [];
  const picked = new Set();   // 여러 개 선택에서 고른 카드: 'r번호' 는 기록, 'q질문' 은 연구 질문
  let choosing = false, view = 'all', room = 0;   // 보고 있는 종류와, 그 종류에서 펼친 카드 수
  const selected = new Set();
  let repo, team = false, generation = 0;
  const endpoint = () => `/api/repos/${repo.id}/experiments`;
  const key = () => `vibe_experiments_${repo.id}`;
  const sidebar = createSidebar({
    getCurrentId: () => repo?.id,
    onPick: async id => {
      const repos = await sidebar.load();
      if (repos) select(repos.find(r => r.id === id));
    },
    onList: repos => {
      if (!repos.some(r => r.id === repo?.id)) select(repos.length ? pickRepo(repos) : null);
    }
  });

  function select(next) {
    if (next?.id !== repo?.id) view = 'all';
    repo = next;
    linkPagesTo(repo?.id);
    if (repo) {
      history.replaceState(null, '', `?repo_id=${repo.id}`);
      writeStore(LAST_REPO_KEY, repo.id);
    }
    sidebar.markCurrent();
    load(false);
  }

  async function load(shared) {
    const request = ++generation;
    team = shared;
    $('personal').setAttribute('aria-pressed', !team);
    $('team').setAttribute('aria-pressed', team);
    $('comparison').replaceChildren();
    $('runs').replaceChildren();
    $('none').replaceChildren();
    for (const el of document.querySelectorAll('.part, #views, #more, #choose')) el.hidden = true;
    choose(false);
    for (const id of ['newNote', 'importRun']) $(id).disabled = !repo;
    $('notes').replaceChildren();
    $('tree').replaceChildren();
    $('maps').replaceChildren();
    $('papers').replaceChildren();
    $('reports').replaceChildren();
    $('tools').hidden = !repo;
    $('find').value = '';
    $('failedOnly').checked = false;
    $('matches').textContent = '';
    selected.clear();
    records = [];
    $('scope').textContent = !repo ? t`저장소를 먼저 연결하세요.` : team
      ? t`이 서버에 접속하는 누구나 기록을 읽고 추가, 수정, 삭제할 수 있습니다. 저장소 등록을 해제하면 팀 기록도 삭제됩니다.`
      : t`이 브라우저에만 저장됩니다. 사이트 데이터를 지우면 기록도 사라집니다.`;
    if (!repo) return;
    try {
      const rows = team ? await api(endpoint()) : JSON.parse(localStorage.getItem(key()) || '[]');
      if (request === generation) {
        records = rows;
        filter();
      }
    } catch (err) {
      if (request === generation) $('none').textContent = err.message;
    }
  }

  function isRun(row) {
    return !row.kind || row.kind === 'experiment';
  }

  function group(rows, field) {
    const groups = new Map();
    for (const row of rows) {
      const value = row[field] || '';
      if (!groups.has(value)) groups.set(value, []);
      groups.get(value).push(row);
    }
    return groups;
  }

  function reference(row) {
    if (!/^https?:\/\//i.test(row.reference || '')) return '';
    return `<a href="${esc(row.reference)}" rel="noopener noreferrer" target="_blank">${esc(row.reference)}</a>`;
  }

  // 오늘 · 올해는 짧게, 읽을 수 없는 날짜는 적힌 그대로
  function when(row) {
    const date = researchTools.dateOf(row);
    if (isNaN(date)) return esc(row.created);
    const year = date.getFullYear() === new Date().getFullYear() ? {} : { year:'numeric' };
    return `<time title="${esc(date.toLocaleString())}">${esc(date.toLocaleString(lang, { ...year, month:'short', day:'numeric', hour:'2-digit', minute:'2-digit', hour12:false }))}</time>`;
  }
  const byline = row => [esc(row.author), when(row)].filter(Boolean).join(' · ');

  function runLink(run) {
    return `<a href="#exp-${esc(run.id)}" data-open="${esc(run.id)}"${researchTools.failed(run) ? ` class="bad" title="${t`실패한 실험`}"` : ''}><b>EXP-${esc(run.id)}</b>${esc(run.title)}</a>`;
  }

  function quietBar(row) {
    const bar = document.createElement('div');
    bar.className = 'quiet';
    if (!team) bar.append(shareButton(row));
    controls(bar, row);
    return bar;
  }

  function source(id) {
    return `<a href="#exp-${esc(id)}" data-open="${esc(id)}">EXP-${esc(id)}</a>`;
  }

  function shareButton(row) {
    const button = document.createElement('button');
    button.textContent = t`팀에 복사`;
    button.onclick = () => edit(row.kind || 'experiment', row, true);
    return button;
  }

  const conflict = () => t`기록이 변경되거나 삭제됐습니다. 새로고침 후 다시 확인하세요.`;

  function writePersonal(target, record) {
    const storage = key();
    const rows = JSON.parse(localStorage.getItem(storage) || '[]');
    const index = target ? rows.findIndex(row => row.id === target.id) : -1;
    if (target && (index < 0 || (rows[index].version || 1) !== (target.version || 1))) {
      throw new Error(conflict());
    }
    if (record?.evidence?.some(id => !rows.some(r => isRun(r) && r.id === id && r.question === record.question))) {
      throw new Error(conflict());
    }
    if (!target || !record) {
      const last = rows.reduce((n, r) => Math.max(n, r.id), Number(localStorage.getItem(storage + '_last') || 0));
      localStorage.setItem(storage + '_last', String(record ? last + 1 : last));
      if (record) rows.unshift({ ...record, id:last + 1, created:new Date().toISOString() });
      else rows.splice(index, 1);
    } else {
      rows[index] = { ...record, id:target.id, created:target.created, version:(target.version || 1) + 1 };
    }
    if (target && isRun(target) && (!record || target.question !== record.question)) {
      for (const row of rows) {
        if (!row.evidence?.includes(target.id)) continue;
        row.evidence = row.evidence.filter(id => id !== target.id);
        row.version = (row.version || 1) + 1;
      }
    }
    localStorage.setItem(storage, JSON.stringify(rows));
  }

  async function persist(target, record, shared) {
    if (!shared) return writePersonal(target, record);
    if (!target) return api(endpoint(), { method:'POST', body:record });
    try {
      return await api(`${endpoint()}/${target.id}?version=${target.version || 1}`,
        { method:record ? 'PUT' : 'DELETE', body:record });
    } catch (err) {
      if ([404, 409].includes(err.status)) throw new Error(conflict());
      throw err;
    }
  }

  function controls(parent, row) {
    const change = document.createElement('button');
    change.textContent = t`수정`;
    change.onclick = () => edit(row.kind || 'experiment', row, false, row);
    const remove = document.createElement('button');
    remove.textContent = t`삭제`;
    remove.className = 'removeRecord';
    remove.onclick = async () => {
      const scope = team ? t`팀 공유` : t`개인`;
      const detail = isRun(row) ? t`결론에 연결된 이 실험의 근거 링크도 제거됩니다.` :
        t`다른 기록은 유지됩니다.`;
      const ok = await confirmDanger({
        title: t`기록을 삭제할까요?`,
        bodyHtml: `<p>${scope} #${row.id} · ${esc(row.title)}</p><p>${detail} ${t`삭제 후에는 복구할 수 없습니다.`}</p>`,
        confirmText: t`삭제`
      });
      if (!ok) return;
      try {
        await persist(row, undefined, team);
        await load(team);
      } catch (err) { showToast(err.message, 'error'); }
    };
    parent.append(change, remove);
  }

  function filter() {
    const query = $('find').value;
    const failedOnly = $('failedOnly').checked;
    const visible = records.filter(row => researchTools.matches(row, query, failedOnly));
    for (const id of ['comparison', 'notes', 'tree', 'maps', 'papers', 'reports', 'runs']) $(id).replaceChildren();
    selected.clear();
    $('matches').textContent = query || failedOnly ? t`검색 결과 (${visible.length}개)` : '';
    renderMap(visible.filter(row => row.question || isRun(row)));
    renderNotes(visible.filter(r => r.kind === 'note'));
    renderDrawings(visible.filter(r => r.kind === 'mindmap'));
    for (const [id, kind] of [['papers', 'paper'], ['reports', 'report']]) {
      const documents = visible.filter(r => r.kind === kind);
      $(id + 'Count').textContent = documents.length;
      for (const row of documents) {
        const card = recordCard(row, '', `<small>${byline(row)}</small>${row.question ? `<div class="about">${esc(row.question)}</div>` : ''}`);
        card.id = 'doc-' + row.id;
        $(id).append(card);
      }
    }
    render(visible.filter(isRun));
    room = 0;
    // 검색에서 빠진 것을 모르고 지우지 않게, 보이지 않게 된 카드는 선택에서 뺍니다.
    const keys = new Set([...document.querySelectorAll('.book [data-key]')].map(card => card.dataset.key));
    for (const key of picked) if (!keys.has(key)) picked.delete(key);
    arrange();
  }

  // 기록이 쌓여도 화면이 길어지지 않게, '전체'에서는 종류마다 최근 것만 보이고 나머지는 종류를 골라 봅니다.
  const PARTS = [['notes', t`노트`, r => r.kind === 'note'], ['tree', t`연구 질문`, r => !!r.question], ['maps', t`마인드 맵`, r => r.kind === 'mindmap'],
    ['papers', t`논문`, r => r.kind === 'paper'], ['reports', t`연구 보고서`, r => r.kind === 'report'], ['runs', t`실험`, isRun]];
  const PAGE = 30;

  // 한 줄에 놓이는 카드 수에 맞춥니다: 좁으면 세 장, 두 칸이면 두 줄, 넓으면 한 줄
  function brief() {
    const columns = Math.max(1, Math.floor(($('views').parentElement.clientWidth + 14) / 324));
    return columns === 1 ? 3 : columns === 2 ? 4 : columns;
  }

  function arrange() {
    const kinds = PARTS.filter(([, , has]) => records.some(has));
    if (!kinds.some(([id]) => id === view)) view = 'all';
    const all = view === 'all', limit = all ? brief() : room ||= PAGE;
    $('views').hidden = kinds.length < 2;
    $('views').innerHTML = [['all', t`전체`], ...kinds].map(([id, name]) =>
      `<button type="button" data-view="${id}" aria-pressed="${id === view}">${name}${id === 'all' ? '' : ` <small>${$(id + 'Count').textContent}</small>`}</button>`).join('');
    $('more').hidden = true;
    let shown = 0;
    for (const [id, name] of PARTS) {
      const part = $(id), title = document.querySelector(`[data-part=${id}]`), cards = [...part.children];
      part.hidden = title.hidden = !cards.length || !(all || id === view);
      if (!part.hidden) shown += cards.length;
      cards.forEach((card, i) => { card.hidden = i >= limit; });
      title.querySelector('.all')?.remove();
      if (part.hidden || cards.length <= limit) continue;
      if (all) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'all';
        button.textContent = t`모두 보기`;
        button.setAttribute('aria-label', name + ' · ' + t`모두 보기`);
        button.onclick = () => show(id);
        title.append(button);
      } else {
        $('more').hidden = false;
        $('more').textContent = t`더 보기 (${limit} / ${cards.length})`;
      }
    }
    $('comparison').hidden = !all && view !== 'runs';
    const none = !records.length ? t`새 노트를 추가하여 기록을 남겨보세요.` : !shown ? t`조건에 맞는 기록이 없습니다.` : '';
    $('none').innerHTML = none && `<div class="empty">${none}</div>`;
    $('choose').hidden = choosing || !records.length;
    markPicked();
  }

  function show(next) {
    view = next;
    room = 0;
    arrange();
    const top = $('views').getBoundingClientRect().top;
    if (top < 0) $('views').scrollIntoView();
    $('views').querySelector('[aria-pressed=true]').focus({ preventScroll: true });
  }

  // 저장한 기록이 지금 보는 종류에 없으면 그 종류로 옮깁니다.
  function showSaved(record) {
    const fits = PARTS.filter(([, , has]) => has(record)).map(([id]) => id);
    if (view !== 'all' && !fits.includes(view)) view = fits.pop() || 'all';
  }

  $('views').onclick = e => { const button = e.target.closest('button'); if (button) show(button.dataset.view); };
  $('more').onclick = () => { room += PAGE; arrange(); };

  // ── 여러 개 선택 ──
  const book = $('views').closest('.book');
  // 지금 고른 종류의 카드. 접혀 있는 것도 들어갑니다.
  const pickable = () => PARTS.filter(([id]) => view === 'all' || view === id).flatMap(([id]) => [...$(id).querySelectorAll(':scope > [data-key]')]);

  function choose(on) {
    choosing = on;
    picked.clear();
    markPicked();
    $('choose').hidden = on || !records.length;
  }

  function markPicked() {
    book.classList.toggle('choosing', choosing);
    $('bulk').hidden = !choosing;
    for (const card of book.querySelectorAll('[data-key]')) {
      const on = choosing && picked.has(card.dataset.key), button = card.querySelector('.open, .shot');
      card.classList.toggle('picked', on);
      if (choosing) button.setAttribute('aria-pressed', on);
      else button.removeAttribute('aria-pressed');
    }
    if (!choosing) return;
    $('pickedCount').textContent = t`${picked.size}개 선택`;
    const cards = pickable();
    $('pickAll').textContent = cards.length && cards.every(card => picked.has(card.dataset.key)) ? t`모두 해제` : t`모두 선택 (${cards.length}개)`;
    $('shareMany').hidden = team;
    $('shareMany').disabled = $('deleteMany').disabled = !picked.size;
  }

  book.addEventListener('click', e => {
    const card = choosing && e.target.closest('[data-key], .topic');
    if (!card) return;
    e.preventDefault();
    e.stopPropagation();
    const { key } = card.dataset;
    if (!key) return;   // 미분류 실험은 '실험'에서 하나씩 고릅니다
    if (!picked.delete(key)) picked.add(key);
    markPicked();
  }, true);
  $('choose').onclick = () => { choose(true); $('pickAll').focus({ preventScroll: true }); };
  $('chooseEnd').onclick = () => choose(false);
  $('pickAll').onclick = () => {
    const keys = pickable().map(card => card.dataset.key), all = keys.every(key => picked.has(key));
    for (const key of keys) all ? picked.delete(key) : picked.add(key);
    markPicked();
  };

  const kindName = row => ({ note:t`노트`, question:t`연구 질문`, conclusion:t`연구 결론`, paper:t`논문`, report:t`연구 보고서`, mindmap:t`마인드 맵` })[row.kind] || t`실험`;

  // 고른 것을 기록으로 풉니다. 질문은 그 질문의 가설 · 배경 · 결론을, 가설은 그 가설을 적은 기록을 뜻합니다.
  // 실험 · 논문 · 보고서는 직접 골랐을 때만 들어가고, 지울 때 나머지는 rest 대로 질문이나 가설만 비웁니다.
  function gather(keys, question, hypotheses = []) {
    const rows = new Set(), names = [], rest = new Map();
    const questions = keys.filter(key => key[0] === 'q').map(key => key.slice(1));
    for (const q of questions) {
      names.push(t`연구 질문` + ' · ' + q);
      for (const r of records) if (r.question === q && ['question', 'conclusion'].includes(r.kind)) rows.add(r);
    }
    for (const h of hypotheses) {
      names.push(t`가설` + ' · ' + h);
      for (const r of records) if (r.kind === 'question' && r.question === question && r.hypothesis === h) rows.add(r);
    }
    for (const key of keys) {
      const row = key[0] === 'r' && records.find(r => 'r' + r.id === key);
      if (row) { rows.add(row); names.push(kindName(row) + ' · ' + row.title); }
    }
    for (const r of records) {
      if (rows.has(r)) continue;
      if (r.question && questions.includes(r.question)) rest.set(r, { question:'' });
      else if (r.question === question && hypotheses.includes(r.hypothesis)) rest.set(r, { hypothesis:'' });
    }
    return { rows:[...rows], names, rest, questions, hypotheses, question };
  }

  const nameList = names => `<ul class="chosen">${names.slice(0, 8).map(n => `<li>${esc(n)}</li>`).join('')}${names.length > 8 ? `<li>${t`그 밖에 ${names.length - 8}개`}</li>` : ''}</ul>`;

  // 하나가 실패해도 나머지는 이어서 하고, 끝에 몇 개가 안 됐는지 알립니다.
  async function runAll(jobs, shared, done) {
    const request = generation;
    let failed = 0, reason = '';
    book.inert = true;
    try {
      for (const job of jobs) {
        try { await job(); } catch (err) { failed++; reason = err.message; }
      }
    } finally { book.inert = false; }
    if (failed) showToast(t`${failed}개를 처리하지 못했습니다: ${reason}`, 'error');
    else showToast(done, 'ok');
    if (generation !== request) return;   // 그사이 다른 저장소로 옮겼습니다
    closePopups();
    await load(shared);
  }

  async function deleteMany(plan) {
    const runs = plan.rows.filter(isRun), others = plan.rows.filter(r => !isRun(r));
    const moved = [...plan.rest.keys()];
    const ok = await confirmDanger({
      title: t`고른 ${plan.names.length}개를 삭제할까요?`,
      bodyHtml: `<p>${team ? t`팀 공유` : t`개인`}</p>${nameList(plan.names)}
        ${plan.questions.length ? `<p>${t`연구 질문에 적은 가설, 배경, 결론도 함께 삭제됩니다.`}</p>` : ''}
        ${moved.length ? `<p>${plan.questions.length ? t`연결된 실험, 논문, 보고서 ${moved.length}개는 지우지 않고 질문만 비웁니다.` : t`이 가설을 쓰는 다른 기록 ${moved.length}개는 지우지 않고 '가설 미지정'으로 옮깁니다.`}</p>` : ''}
        ${runs.length ? `<p>${t`결론에 연결된 이 실험의 근거 링크도 제거됩니다.`}</p>` : ''}<p>${t`삭제 후에는 복구할 수 없습니다.`}</p>`,
      confirmText: t`삭제`
    });
    if (!ok) return;
    // 실험을 지우거나 질문을 바꾸면 남은 결론의 버전이 올라가므로, 실험은 맨 나중에 다룹니다.
    const change = ([row, blank]) => () => persist(row, { ...row, ...blank }, team);
    const edits = [...plan.rest];
    await runAll([...others.map(row => () => persist(row, undefined, team)), ...edits.filter(([r]) => !isRun(r)).map(change),
      ...edits.filter(([r]) => isRun(r)).map(change), ...runs.map(row => () => persist(row, undefined, team))], team, t`${plan.names.length}개를 삭제했습니다.`);
  }

  async function shareMany(plan) {
    const rows = [...plan.rows];
    // 실험에만 적힌 가설은 가설 기록을 만들어 보냅니다.
    for (const h of plan.hypotheses) {
      if (!rows.some(r => r.hypothesis === h)) rows.push({ kind:'question', title:plan.question.slice(0, 160), question:plan.question, hypothesis:h });
    }
    for (const q of plan.questions) {
      if (!rows.some(r => r.question === q)) rows.push({ kind:'question', title:q.slice(0, 160), question:q });
    }
    const left = plan.questions.length || plan.hypotheses.length ? [...plan.rest.keys()].length : 0;
    const ok = await confirmDanger({
      title: t`고른 ${plan.names.length}개를 팀에 복사할까요?`, look: 'main',
      bodyHtml: `${nameList(plan.names)}${left ? `<p>${t`연결된 실험, 논문, 보고서 ${left}개는 함께 복사되지 않습니다. 필요하면 따로 골라 주세요.`}</p>` : ''}
        <p>${t`서버 접속자 모두가 볼 수 있습니다. 개인 원본은 그대로 남습니다. 민감한 내용이 없는지 먼저 확인하세요.`}</p>`,
      confirmText: t`팀에 복사`
    });
    if (!ok) return;
    // 실험을 먼저 보내, 함께 고른 결론의 근거를 새 번호로 잇습니다. 오래된 것부터 보내 순서를 지킵니다.
    const ids = new Map(), url = endpoint();
    const send = row => async () => {
      const { id, created, version, ...body } = row;
      if (body.evidence) body.evidence = body.evidence.filter(n => ids.has(n)).map(n => ids.get(n));
      const made = await api(url, { method:'POST', body });
      if (isRun(row)) ids.set(id, made.id);
    };
    const old = rows.reverse();
    await runAll([...old.filter(isRun), ...old.filter(r => !isRun(r))].map(send), false, t`${plan.names.length}개를 팀에 복사했습니다.`);
  }

  $('deleteMany').onclick = () => deleteMany(gather([...picked]));
  $('shareMany').onclick = () => shareMany(gather([...picked]));

  let wide = 0;
  new ResizeObserver(() => { if (records.length && view === 'all' && wide !== brief()) { wide = brief(); arrange(); } }).observe($('views').parentElement);

  $('find').oninput = filter;
  $('failedOnly').onchange = filter;

  const docPill = row => `<span class="pill ${row.kind === 'paper' ? 'pill-info' : 'pill-ai'}">${row.kind === 'paper' ? t`논문` : t`연구 보고서`}</span>`;

  // 카드에는 알아볼 만큼만 적고, 내용은 카드를 눌러 팝업에서 봅니다. onOpen 이 없으면 그 기록을 엽니다.
  function openCard(top, title, body, bar, onOpen) {
    const card = document.createElement('article');
    card.className = 'run';
    card.innerHTML = `${top ? `<div class="run-top">${top}</div>` : ''}<div><h3><button type="button" class="open" aria-haspopup="dialog">${esc(title)}</button></h3>${body}</div>`;
    card.querySelector('.open').onclick = onOpen;
    card.append(bar);
    return card;
  }
  function recordCard(row, top, body) {
    const card = openCard(top, row.title, body, quietBar(row), () => openRecord(row));
    card.dataset.key = 'r' + row.id;
    return card;
  }

  function renderNotes(notes) {
    $('notesCount').textContent = notes.length;
    for (const row of notes) $('notes').append(recordCard(row, '', `<small>${byline(row)}</small>`));
  }

  const notePreview = text => (text || '').trim() ? renderMarkdown(text) : `<p class="muted">${t`적은 내용이 없습니다.`}</p>`;

  // 팝업 하나. 안의 버튼을 누르면 열린 팝업을 모두 닫고 그 일을 합니다 (data-stay 는 그대로 둡니다).
  // 팝업 안의 EXP · 논문 링크는 위에 겹쳐 열어, 닫으면 보던 곳으로 돌아옵니다.
  function popup(title, html) {
    const dialog = openAppDialog(title, html, true);
    dialog.classList.add('record');
    dialog.addEventListener('click', e => {
      const button = e.target.closest('button');
      if (button && !button.closest('[data-close], [data-stay]')) closePopups();
    }, true);
    return dialog.querySelector('.app-dialog-in');
  }
  const closePopups = () => document.querySelectorAll('dialog.record').forEach(d => d.close());

  document.addEventListener('click', e => {
    const id = e.target.closest('a[data-open]')?.dataset.open;
    const row = id && records.find(r => String(r.id) === id);
    if (!row) return;
    e.preventDefault();
    openRecord(row);
  });

  function stayButton(text, onclick) {
    const button = document.createElement('button');
    button.textContent = text;
    button.dataset.stay = '';
    button.onclick = onclick;
    return button;
  }

  const markdownBox = text => (text || '').trim() ? `<div class="md">${renderMarkdown(text)}</div>` : '';

  function openRecord(row) {
    if (isRun(row)) return openRun(row);
    const document_ = ['paper', 'report'].includes(row.kind);
    const box = popup(row.title, `<div class="run-top">${document_ ? docPill(row) : ''}<small>${byline(row)}</small></div>
      ${document_ && row.question ? `<p class="about">${esc([row.question, row.hypothesis].filter(Boolean).join(' · '))}</p>` : ''}${reference(row)}
      ${document_ ? markdownBox(row.summary) + (row.notes ? `<h4>${t`해석 및 다음 실험`}</h4>${markdownBox(row.notes)}` : '') : `<div class="md">${notePreview(row.notes)}</div>`}`);
    const bar = quietBar(row);
    if (document_) bar.prepend(stayButton(t`Markdown 다운로드`, () => researchTools.download(row.kind + '-' + row.id + '.md',
      ['# ' + row.title, row.reference, row.summary, row.notes].filter(Boolean).join('\n\n'))));
    box.append(bar);
  }

  function openRun(run) {
    const texts = ['conditions', 'results', 'revision', 'dataset', 'environment'].filter(k => run[k]);
    const box = popup(run.title, `<div class="run-top"><b>EXP-${esc(run.id)}</b>${failedPill(run)}<small>${byline(run)}</small></div>
      ${about(run)}${metrics(run.results || '')}${reference(run)}
      ${run.notes ? `<h4>${fields.notes}</h4>${markdownBox(run.notes)}` : ''}
      ${texts.length ? `<dl>${texts.map(k => `<dt>${fields[k]}</dt><dd class="value">${esc(run[k])}</dd>`).join('')}</dl>` : ''}<div class="similar"></div>`);
    const similar = stayButton(t`유사 실험`, () => {
      box.querySelector('.similar').innerHTML = researchTools.related(run, shownRuns).map(r => `<p>${source(r.id)} · ${esc(r.title)}</p>`).join('') || t`공통 단어가 있는 실험이 없습니다.`;
    });
    const json = stayButton('JSON', () => researchTools.download('EXP-' + run.id + '.json',
      JSON.stringify({ ...run, format:'vibe-run-v1' }, null, 2), 'application/json'));
    json.title = t`실험 JSON 다운로드`;
    json.setAttribute('aria-label', json.title);
    const bar = quietBar(run);
    bar.prepend(similar, json);
    box.append(bar);
  }

  function renderDrawings(maps) {
    $('mapsCount').textContent = maps.length;
    for (const row of maps) {
      const card = document.createElement('article');
      card.className = 'map-card';
      card.dataset.key = 'r' + row.id;
      card.innerHTML = `<button class="shot" aria-label="${t`마인드 맵 열기`}: ${esc(row.title)}">${researchMap.thumbnail(row.mindmap)}</button>
        <div class="info"><h4>${esc(row.title)}</h4><small>${t`칸 ${researchMap.count(row.mindmap)}개`} · ${byline(row)}</small></div>`;
      card.querySelector('.shot').onclick = () => edit('mindmap', row, false, row);
      card.querySelector('.info').append(quietBar(row));
      $('maps').append(card);
    }
  }

  function drawMap(data, copy, target, done) {
    const shared = team || copy;
    researchMap.open({
      heading: t`마인드 맵`, title: data.title, author: data.author, mindmap: data.mindmap,
      notice: copy ? t`이 기록만 서버에 복사합니다. 서버 접속자 모두가 볼 수 있습니다. 개인 원본은 유지되며 근거 링크는 복사되지 않습니다. 민감한 내용을 지우세요.` : $('scope').textContent,
      saveLabel: target ? t`변경 저장` : copy ? t`팀에 공유` : team ? t`팀 저장` : t`저장`,
      save: async drawn => {
        try {
          await persist(target, { kind:'mindmap', ...drawn }, shared);
        } catch (err) {
          throw err.name === 'QuotaExceededError' ? new Error(t`이 브라우저의 저장 공간이 부족합니다. 그림을 줄이거나 다른 개인 기록을 지워 주세요.`) : err;
        }
        done?.();
        showSaved({ kind:'mindmap' });
        await load(shared);
      }
    });
  }

  function renderMap(rowsToShow) {
    const groups = group(rowsToShow, 'question');
    $('treeCount').textContent = [...groups.keys()].filter(Boolean).length;
    $('questions').replaceChildren();
    for (const question of group(records, 'question').keys()) {
      if (question) $('questions').append(new Option(question));
    }
    for (const [question, rows] of groups) {
      const count = test => rows.filter(test).length;
      const found = rows.filter(r => r.kind === 'conclusion');
      const hypotheses = [...group(rows, 'hypothesis').keys()].filter(Boolean).length;
      const papers = count(r => r.kind === 'paper'), reports = count(r => r.kind === 'report'), runs = count(isRun);
      const facts = [hypotheses && t`가설 ${hypotheses}개`, runs && t`실험 ${runs}개`, papers && t`논문 ${papers}개`, reports && t`보고서 ${reports}개`, found.length && t`결론 ${found.length}개`].filter(Boolean);
      const card = openCard(`<span class="badge${question ? '' : ' none'}">${question ? 'Q' : '–'}</span><small>${facts.join(' · ')}</small>`,
        question || t`미분류 실험`, found.length ? `<p class="found">${t`연구 결론`} · ${esc(found[0].title)}</p>` : '', topicBar(question), () => openTopic(question, rows));
      card.classList.add('topic');
      if (question) card.dataset.key = 'q' + question;
      $('tree').append(card);
    }
  }

  function topicBar(question) {
    const bar = document.createElement('div');
    bar.className = 'quiet';
    bar.innerHTML = `${question ? `<button class="plan">+ ${t`가설`}</button>` : ''}<button class="add">${t`+ 실험 기록`}</button>${question ? `<button class="finish">${t`결론 기록`}</button>` : ''}`;
    bar.querySelector('.add').onclick = () => edit('experiment', { question });
    if (question) {
      bar.querySelector('.plan').onclick = () => edit('question', { question });
      bar.querySelector('.finish').onclick = () => edit('conclusion', { question });
    }
    return bar;
  }

  // 질문 하나의 가설, 실험, 논문, 결론을 모아 봅니다.
  function openTopic(question, rows) {
    const box = popup(question || t`미분류 실험`, '');
    for (const [hypothesis, items] of group(rows, 'hypothesis')) {
      const branch = document.createElement('div');
      branch.className = 'branch';
      const links = [...new Set(items.map(reference).filter(Boolean))];
      const runs = items.filter(isRun), documents = items.filter(r => ['paper', 'report'].includes(r.kind));
      branch.innerHTML = `${hypothesis || question ? `<div class="branch-head">${hypothesis && question ? `<input type="checkbox" class="hypo" aria-label="${t`가설 선택`}: ${esc(hypothesis)}">` : ''}${hypothesis ? `<span class="tag">${t`가설`}</span>` : ''}<strong>${esc(hypothesis || t`가설 미지정`)}</strong>
        ${hypothesis ? `<div class="quiet"><button class="add">${t`+ 실험 기록`}</button></div>` : ''}</div>` : ''}
        ${runs.length || documents.length || links.length ? `<div class="links">${runs.map(runLink).join('')}${documents.map(r =>
          `<a href="#doc-${esc(r.id)}" data-open="${esc(r.id)}"><b>${r.kind === 'paper' ? t`논문` : t`연구 보고서`}</b>${esc(r.title)}</a>`).join('')}${links.join('')}</div>` : ''}`;
      for (const row of items.filter(r => ['question', 'conclusion'].includes(r.kind))) {
        const entry = document.createElement('div');
        const found = row.kind === 'conclusion';
        entry.className = found ? 'entry finding' : 'entry';
        entry.innerHTML = found
          ? `<div><b>${t`연구 결론`} · ${esc(row.title)}</b> ${(row.evidence || []).map(source).join(' ')}${markdownBox(row.notes)}<small>${byline(row)}</small></div>`
          : `<div>${markdownBox(row.notes)}<small>${t`연구 질문`} #${esc(row.id)} · ${byline(row)}</small></div>`;
        entry.append(quietBar(row));
        branch.append(entry);
      }
      if (hypothesis) branch.querySelector('.add').onclick = () => edit('experiment', { question, hypothesis });
      if (hypothesis && question) branch.querySelector('.hypo').value = hypothesis;
      box.append(branch);
    }
    if (question) box.append(hypothesisBar(box, question));
    box.append(topicBar(question));
  }

  // 질문 팝업에서 체크한 가설을 한 번에 지우거나 팀에 복사합니다.
  function hypothesisBar(box, question) {
    const checks = [...box.querySelectorAll('.hypo')], bar = document.createElement('div'), label = document.createElement('b');
    const chosen = () => checks.filter(c => c.checked).map(c => c.value);
    const all = stayButton('', () => { const on = chosen().length < checks.length; for (const c of checks) c.checked = on; paint(); });
    const share = stayButton(t`팀에 복사`, () => shareMany(gather([], question, chosen())));
    const remove = stayButton(t`삭제`, () => deleteMany(gather([], question, chosen())));
    remove.className = 'danger';
    share.hidden = team;
    bar.className = 'hypo-bar';
    bar.append(label, all, share, remove);
    function paint() {
      const count = chosen().length;
      bar.hidden = !count;
      label.textContent = t`가설 ${count}개 선택`;
      all.textContent = count === checks.length ? t`모두 해제` : t`모두 선택 (${checks.length}개)`;
    }
    for (const c of checks) c.onchange = paint;
    paint();
    return bar;
  }

  function measurements(text) {
    const series = new Map();
    for (const line of text.split('\n')) {
      const match = line.trim().match(METRIC_LINE);
      if (!match || !Number.isFinite(Number(match[2]))) continue;
      const name = match[1] + match[3];
      if (!series.has(name)) series.set(name, []);
      series.get(name).push(Number(match[2]));
    }
    return series;
  }

  const METRIC_LINE = /^([\w./-]+)\s*[:=]\s*([-+.\deE]+)(%?)$/;

  // 측정값은 마지막 값을 크게, 여러 번 적었으면 변화도 그립니다.
  function metrics(text) {
    const tiles = [...measurements(text)].map(([name, values]) => {
      const last = values[values.length - 1];
      if (values.length < 2) return `<div class="metric"><small>${esc(name)}</small><b>${last}</b></div>`;
      const lo = Math.min(...values), hi = Math.max(...values);
      const points = values.map((v, i) => [300 * i / (values.length - 1), hi === lo ? 40 : 75 - 70 * (v - lo) / (hi - lo)]);
      const line = points.join(' ');
      return `<div class="metric wide"><small>${esc(name)} · ${values[0]} → ${last}</small><b>${last}</b>
        <svg viewBox="0 0 300 80" preserveAspectRatio="none" role="img" aria-label="${esc(name)}"><polygon fill="currentColor" opacity="0.12" points="0,80 ${line} 300,80"/><polyline fill="none" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke" points="${line}"/></svg></div>`;
    }).join('');
    return tiles && `<div class="metrics">${tiles}</div>`;
  }

  const failedPill = run => researchTools.failed(run) ? `<span class="pill pill-hot">${t`실패한 실험`}</span>` : '';
  const about = run => run.question || run.hypothesis ? `<p class="about">${esc([run.question, run.hypothesis].filter(Boolean).join(' · '))}</p>` : '';

  function render(runs) {
    shownRuns = runs;
    $('runsCount').textContent = runs.length;
    for (const run of runs) {
      const card = recordCard(run, `<b>EXP-${esc(run.id)}</b><small>${when(run)}</small>${failedPill(run)}
        <label class="chip pick"><input type="checkbox"> ${t`비교`}</label>`, about(run) + metrics(run.results || ''));
      card.id = `exp-${run.id}`;
      card.querySelector('input').onchange = e => {
        if (e.target.checked) selected.add(run);
        else selected.delete(run);
        compare([...selected]);
      };
      $('runs').append(card);
    }
  }

  function numericRows(runs) {
    const columns = runs.map(run => {
      const values = new Map();
      for (const match of (run.conditions || '').matchAll(/(?:^|\s)--([\w.-]+)(?:=|\s+)([-+.\deE]+)(?=\s|$)/g)) {
        if (Number.isFinite(Number(match[2]))) values.set('--' + match[1], match[2]);
      }
      for (const [name, series] of measurements(run.results || '')) {
        values.set(t`최종값` + ' · ' + name, series[series.length - 1]);
      }
      return values;
    });
    const names = new Set(columns.flatMap(col => [...col.keys()]));
    return [...names].map(name => `<tr><th>${esc(name)}</th>${columns.map(col =>
      `<td class="${col.get(name) !== columns[0].get(name) ? 'changed' : ''}">${esc(col.get(name) ?? '—')}</td>`
    ).join('')}</tr>`).join('');
  }

  function compare(runs) {
    if (runs.length < 2) {
      $('comparison').textContent = runs.length ? t`비교할 실험을 하나 더 선택하세요.` : '';
      return;
    }
    $('comparison').innerHTML =
      `<table><thead><tr><th>${t`실험 비교`}</th>${runs.map(r => `<th>EXP-${esc(r.id)}</th>`).join('')}</tr></thead>
      <tbody>${numericRows(runs)}${Object.entries(fields).map(([k, label]) =>
        `<tr><th>${label}</th>${runs.map(r =>
          `<td class="${(r[k] || '') !== (runs[0][k] || '') ? 'changed' : ''}"><div class="value">${esc(r[k] || '—')}</div></td>`).join('')}</tr>`
      ).join('')}</tbody></table>`;
    if (runs[0].question && runs.every(r => r.question === runs[0].question)) {
      const button = document.createElement('button');
      button.textContent = t`결론 기록`;
      button.onclick = () => edit('conclusion', { question: runs[0].question });
      $('comparison').prepend(button);
    }
  }

  $('team').onclick = () => load(true);
  $('personal').onclick = () => load(false);
  inputs.question.oninput = () => {
    const related = records.filter(row => row.question === inputs.question.value);
    const names = [...group(related, 'hypothesis').keys()].filter(Boolean);
    $('hypotheses').replaceChildren(...names.map(name => new Option(name)));
  };

  // 자유 양식의 본문은 적기와 미리보기를 오갑니다.
  function showPreview(on) {
    for (const [id, pressed] of [['mdWrite', !on], ['mdPreview', on]]) $(id).setAttribute('aria-pressed', pressed);
    $('mdView').hidden = !on;
    inputs.notes.closest('label').hidden = on;
    if (on) $('mdView').innerHTML = notePreview(inputs.notes.value);
  }
  $('mdWrite').onclick = () => { showPreview(false); inputs.notes.focus(); };
  $('mdPreview').onclick = () => showPreview(true);

  // 새 노트 창에서 양식을 바꿉니다. 적던 것은 남겨, 돌아오면 그대로 있습니다.
  let draft = {};
  function useTemplate(type) {
    const typed = Object.fromEntries(new FormData(form));
    if (typed.revision === (repo.last_commit_hash || '')) delete typed.revision;
    if (type === 'mindmap') {
      // 마인드 맵 창은 위에 겹쳐 엽니다. 그리지 않고 닫으면 적던 노트로 돌아옵니다.
      const { title, author, revision, ...rest } = typed;
      const empty = !Object.values(rest).some(v => v.trim());
      return drawMap({ title:title || '', author }, false, null, () => { if (empty) $('editor').close(); });
    }
    draft = { ...draft, ...typed, failed:kind === 'experiment' ? inputs.failed.checked : draft.failed };
    if (type === 'question') draft.question ||= draft.title;   // 질문 양식에는 제목 칸이 없습니다
    else if (kind === 'question' && draft.question === draft.title) draft.question = '';
    if (type === 'note') draft.title ||= (draft.question || '').slice(0, 160);
    edit(type, draft, false, null, true);
  }
  for (const button of $('templates').querySelectorAll('button')) button.onclick = () => { if (button.dataset.kind !== kind) useTemplate(button.dataset.kind); };

  function edit(type, data = {}, copy = false, target = null, templates = false) {
    if (type === 'mindmap') return drawMap(data, copy, target);
    editing = target;
    kind = type;
    sharing = copy;
    form.reset();
    researchTools.setup(repo.id, type);
    const run = type === 'experiment', note = type === 'note';
    const conclusion = type === 'conclusion';
    const documentMode = ['paper','report'].includes(type);
    $('templates').hidden = !templates;
    for (const button of $('templates').querySelectorAll('.segment button')) button.setAttribute('aria-pressed', button.dataset.kind === type);
    form.classList.toggle('free', note);
    $('heading').textContent = templates ? t`새 노트 추가` : {note:t`노트`, experiment:t`실험 기록`, question:t`연구 질문`, conclusion:t`결론 기록`, paper:t`논문`, report:t`연구 보고서`}[type];
    $('titleLabel').textContent = note ? t`제목` : documentMode ? t`문서 제목` : conclusion ? t`연구 결론` : fields.title;
    $('notesLabel').textContent = note ? t`본문` : type === 'question' ? t`연구 배경 및 계획` : fields.notes;
    inputs.failed.checked = researchTools.failed(data);
    inputs.failed.closest('label').hidden = !run;
    inputs.summary.value = data.summary || '';
    inputs.summary.disabled = !documentMode;
    inputs.summary.closest('label').hidden = !documentMode;
    for (const name of Object.keys(fields)) {
      const input = inputs[name];
      input.disabled = (!run && ['conditions','results','revision','dataset','environment'].includes(name)) ||
        (note && ['question','hypothesis','reference'].includes(name)) || (name === 'title' && type === 'question');
      input.closest('label').hidden = input.disabled;
      input.value = data[name] ?? '';
    }
    $('mdTabs').hidden = !note;
    showPreview(false);
    inputs.question.required = conclusion || type === 'question';
    inputs.question.readOnly = conclusion && !copy && !editing;
    inputs.question.oninput();
    evidence = conclusion && !copy ? [...selected].filter(r => r.question === data.question).map(r => r.id) : [];
    $('evidence').textContent = conclusion && !copy ? t`근거 실험` + ' · ' + (evidence.map(id => 'EXP-' + id).join(', ') || t`비교에서 같은 질문의 실험을 선택하면 연결됩니다.`) : '';
    inputs.question.onchange = null;
    if (editing && conclusion) {
      evidence = [...(editing.evidence || [])];
      const choices = () => {
        $('evidence').textContent = t`근거 실험`;
        for (const row of records.filter(r => isRun(r) && r.question === inputs.question.value.trim())) {
          const label = document.createElement('label');
          label.className = 'check';
          const check = document.createElement('input');
          check.type = 'checkbox';
          check.value = row.id;
          check.checked = evidence.includes(row.id);
          check.onchange = () => {
            evidence = check.checked ? [...evidence, row.id] : evidence.filter(id => id !== row.id);
          };
          label.append(check, `EXP-${row.id} · ${row.title}`);
          $('evidence').append(label);
        }
      };
      inputs.question.onchange = choices;
      choices();
    }
    $('notice').textContent = copy ? t`이 기록만 서버에 복사합니다. 서버 접속자 모두가 볼 수 있습니다. 개인 원본은 유지되며 근거 링크는 복사되지 않습니다. 민감한 내용을 지우세요.` : $('scope').textContent;
    if (editing) {
      $('heading').textContent += ' #' + editing.id + ' · ' + t`수정`;
      $('notice').textContent += ' ' + t`이 기록만 수정합니다. 질문을 바꾸면 이전 질문과의 근거 연결은 해제됩니다.`;
    } else if (run && !copy && data.format) {
      $('notice').textContent += ' ' + t`공유 전에 명령과 로그에서 민감한 내용을 지우세요.`;
    } else if (run && !copy) {
      inputs.revision.value = data.revision || repo.last_commit_hash || '';
      $('notice').textContent += ' ' + t`코드 버전은 마지막 동기화 기준입니다. 실제 실험에 사용한 버전을 확인하세요.`;
    }
    $('save').textContent = editing ? t`변경 저장` : copy ? t`팀에 공유` : team ? t`팀 저장` : t`저장`;
    if (!$('editor').open) $('editor').showModal();
    $('editor').scrollTop = 0;
  }

  $('newNote').onclick = () => { draft = {}; edit('note', {}, false, null, true); inputs.title.focus(); };
  $('report').onclick = async () => {
    const request = generation;
    $('report').disabled = true;
    try {
      const report = await researchTools.report(repo.id, records, Number($('period').value));
      if (generation === request && !$('editor').open) edit('report', report);
    } finally {
      $('report').disabled = false;
    }
  };
  $('importRun').onclick = () => $('runFile').click();
  $('runFile').onchange = async e => {
    const file = e.target.files[0];
    if (!file) return;
    const request = generation;
    e.target.value = '';
    try {
      if (file.size > 256 * 1024) throw new Error();
      const data = JSON.parse(await file.text());
      if (data.format !== 'vibe-run-v1' || !data.title || Object.keys(fields).some(name =>
        name in data && (typeof data[name] !== 'string' || data[name].length > inputs[name].maxLength))) throw new Error();
      if (generation === request) edit('experiment', data);
    } catch {
      showToast(t`vibe_run.py가 만든 JSON 파일을 선택하세요.`, 'error');
    }
  };
  $('cancel').onclick = () => $('editor').close();
  form.onsubmit = async e => {
    e.preventDefault();
    const record = Object.fromEntries(new FormData(form));
    record.kind = kind;
    record.failed = kind === 'experiment' && inputs.failed.checked;
    record.question = (record.question || '').trim();
    record.hypothesis = (record.hypothesis || '').trim();
    if (kind === 'question') record.title = record.question.slice(0, 160);
    if (kind === 'conclusion') record.evidence = evidence.filter(id =>
      records.some(r => r.id === id && r.question === record.question));
    $('save').disabled = true;
    try {
      record.reference = researchTools.url(record.reference || '');
      if (record.reference.length > 1000) throw new Error(t`웹 주소, DOI 또는 arXiv 번호를 확인하세요.`);
      await persist(editing, record, team || sharing);
      $('editor').close();
      showSaved(record);
      await load(team || sharing);
    } catch (err) {
      showToast(err.message, 'error');
    } finally {
      $('save').disabled = false;
    }
  };
  sidebar.load();
})();
