(() => {
  const fields = {
    title: t`실험 제목`, question: t`연구 질문`, hypothesis: t`가설`, reference: 'URL · DOI · arXiv', conditions: t`실험 조건`,
    dataset: t`데이터셋 및 버전`, environment: t`실행 환경 및 패키지`,
    results: t`결과 및 측정값`, notes: t`해석 및 다음 실험`, revision: t`코드 버전`, author: t`기록자`
  };
  const form = $('experiment');
  const inputs = form.elements;
  let kind, evidence, sharing, editing, records = [];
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
    for (const id of ['newNote', 'importRun']) $(id).disabled = !repo;
    $('notes').replaceChildren();
    $('tree').replaceChildren();
    $('maps').replaceChildren();
    $('library').replaceChildren();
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
      if (request === generation) $('runs').textContent = err.message;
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
    return `<a href="#exp-${esc(run.id)}"${researchTools.failed(run) ? ` class="bad" title="${t`실패한 실험`}"` : ''}><b>EXP-${esc(run.id)}</b>${esc(run.title)}</a>`;
  }

  function quietBar(row) {
    const bar = document.createElement('div');
    bar.className = 'quiet';
    if (!team) bar.append(shareButton(row));
    controls(bar, row);
    return bar;
  }

  function source(id) {
    return `<a href="#exp-${esc(id)}">EXP-${esc(id)}</a>`;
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
    for (const id of ['comparison', 'notes', 'tree', 'maps', 'library', 'runs']) $(id).replaceChildren();
    selected.clear();
    $('matches').textContent = query || failedOnly ? t`검색 결과 (${visible.length}개)` : '';
    renderMap(visible.filter(row => row.question || isRun(row)));
    renderNotes(visible.filter(r => r.kind === 'note'));
    renderDrawings(visible.filter(r => r.kind === 'mindmap'));
    const documents = visible.filter(r => ['paper', 'report'].includes(r.kind));
    $('libraryCount').textContent = documents.length;
    for (const row of documents) {
      const item = document.createElement('details');
      item.id = 'doc-' + row.id;
      item.innerHTML = `<summary><span class="pill ${row.kind === 'paper' ? 'pill-info' : 'pill-ai'}">${row.kind === 'paper' ? t`논문` : t`연구 보고서`}</span>${esc(row.title)}</summary>
        <p><small>${[esc(row.question), byline(row)].filter(Boolean).join(' · ')}</small></p>${reference(row)}
        <p class="value">${esc(row.summary)}</p><p class="value">${esc(row.notes)}</p>`;
      const download = document.createElement('button');
      download.textContent = t`Markdown 다운로드`;
      download.onclick = () => researchTools.download(row.kind + '-' + row.id + '.md',
        ['# ' + row.title, row.reference, row.summary, row.notes].filter(Boolean).join('\n\n'));
      const bar = quietBar(row);
      bar.prepend(download);
      item.append(bar);
      $('library').append(item);
    }
    render(visible.filter(isRun));
  }

  $('find').oninput = filter;
  $('failedOnly').onchange = filter;

  function renderNotes(notes) {
    $('notesCount').textContent = notes.length;
    for (const row of notes) {
      const card = document.createElement('article');
      card.className = 'run note';
      card.innerHTML = `<div><h3>${esc(row.title)}</h3><small>${byline(row)}</small></div>${row.notes ? `<p class="value">${esc(row.notes)}</p>` : ''}`;
      card.append(quietBar(row));
      $('notes').append(card);
    }
  }

  function renderDrawings(maps) {
    $('mapsCount').textContent = maps.length;
    for (const row of maps) {
      const card = document.createElement('article');
      card.className = 'map-card';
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
      saveLabel: target ? t`변경 저장` : shared ? t`팀에 공유` : t`개인 저장`,
      save: async drawn => {
        try {
          await persist(target, { kind:'mindmap', ...drawn }, shared);
        } catch (err) {
          throw err.name === 'QuotaExceededError' ? new Error(t`이 브라우저의 저장 공간이 부족합니다. 그림을 줄이거나 다른 개인 기록을 지워 주세요.`) : err;
        }
        done?.();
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
      const topic = document.createElement('section');
      topic.className = 'topic';
      topic.innerHTML = `<div class="topic-head"><h3><span class="badge${question ? '' : ' none'}">${question ? 'Q' : '–'}</span><span>${esc(question || t`미분류 실험`)}</span></h3><div class="tools">
        ${question ? `<button class="plan">+ ${t`가설`}</button><button class="finish">${t`결론 기록`}</button>` : ''}
        <button class="add">${t`+ 실험 기록`}</button></div></div>`;
      topic.querySelector('.add').onclick = () => edit('experiment', { question });
      if (question) {
        topic.querySelector('.plan').onclick = () => edit('question', { question });
        topic.querySelector('.finish').onclick = () => edit('conclusion', { question });
      }
      for (const [hypothesis, items] of group(rows, 'hypothesis')) {
        const branch = document.createElement('div');
        branch.className = 'branch';
        const links = [...new Set(items.map(reference).filter(Boolean))];
        const runs = items.filter(isRun), documents = items.filter(r => ['paper', 'report'].includes(r.kind));
        branch.innerHTML = `${hypothesis || question ? `<div class="branch-head">${hypothesis ? `<span class="tag">${t`가설`}</span>` : ''}<strong>${esc(hypothesis || t`가설 미지정`)}</strong>
          ${hypothesis ? `<div class="quiet"><button class="add">${t`+ 실험 기록`}</button></div>` : ''}</div>` : ''}
          ${runs.length || documents.length || links.length ? `<div class="links">${runs.map(runLink).join('')}${documents.map(r =>
            `<a href="#doc-${esc(r.id)}" data-doc="${esc(r.id)}"><b>${r.kind === 'paper' ? t`논문` : t`연구 보고서`}</b>${esc(r.title)}</a>`).join('')}${links.join('')}</div>` : ''}`;
        for (const a of branch.querySelectorAll('[data-doc]')) a.onclick = () => { $('doc-' + a.dataset.doc).open = true; };
        for (const row of items.filter(r => ['question', 'conclusion'].includes(r.kind))) {
          const entry = document.createElement('div');
          const found = row.kind === 'conclusion';
          entry.className = found ? 'entry finding' : 'entry';
          entry.innerHTML = found
            ? `<div><b>${t`연구 결론`} · ${esc(row.title)}</b> ${(row.evidence || []).map(source).join(' ')}<p class="value">${esc(row.notes)}</p><small>${byline(row)}</small></div>`
            : `<div>${row.notes ? `<p class="value">${esc(row.notes)}</p>` : ''}<small>${t`연구 질문`} #${esc(row.id)} · ${byline(row)}</small></div>`;
          entry.append(quietBar(row));
          branch.append(entry);
        }
        if (hypothesis) branch.querySelector('.add').onclick = () => edit('experiment', { question, hypothesis });
        topic.append(branch);
      }
      $('tree').append(topic);
    }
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

  function render(runs) {
    $('runsCount').textContent = runs.length;
    // 아무 기록도 없을 때만 안내를 보입니다. 다른 기록이 있으면 빈 실험 칸은 제목까지 감춥니다.
    $('runsTitle').hidden = !records.length;
    const empty = !records.length ? t`새 노트를 추가하여 기록을 남겨보세요.` : $('matches').textContent ? t`조건에 맞는 실험이 없습니다.` : '';
    if (!runs.length && empty) $('runs').innerHTML = `<div class="empty">${empty}</div>`;
    for (const run of runs) {
      const card = document.createElement('article');
      card.className = 'run';
      card.id = `exp-${run.id}`;
      const results = run.results || '', measured = measurements(results);
      // 위 칸에 이미 나온 측정값 줄은 빼고 보여 줍니다. 적은 그대로는 '실험 상세'에 있습니다.
      const rest = results.split('\n').filter(line => {
        const match = line.trim().match(METRIC_LINE);
        return !match || !measured.has(match[1] + match[3]) || !Number.isFinite(Number(match[2]));
      }).join('\n').trim();
      const details = ['conditions', ...(measured.size ? ['results'] : []), 'notes', 'revision', 'dataset', 'environment', 'author'];
      card.innerHTML = `<div class="run-top"><b>EXP-${esc(run.id)}</b><small>${when(run)}</small>
        ${researchTools.failed(run) ? `<span class="pill pill-hot">${t`실패한 실험`}</span>` : ''}
        <label class="chip pick"><input type="checkbox"> ${t`비교`}</label></div>
        <div><h3>${esc(run.title)}</h3>${run.question || run.hypothesis ? `<div class="about" title="${esc([run.question, run.hypothesis].filter(Boolean).join(' · '))}">${esc([run.question, run.hypothesis].filter(Boolean).join(' · '))}</div>` : ''}</div>
        ${metrics(results)}
        ${rest ? `<p class="value result">${esc(rest)}</p>` : ''}${reference(run)}
        <details><summary>${t`실험 상세`}</summary><dl>${details.map(k =>
          `<dt>${fields[k]}</dt><dd class="value">${esc(run[k] || '—')}</dd>`).join('')}</dl></details>`;
      const actions = document.createElement('div');
      actions.className = 'quiet';
      const similar = document.createElement('button');
      similar.textContent = t`유사 실험`;
      const links = document.createElement('div');
      links.className = 'similar';
      similar.onclick = () => {
        const related = researchTools.related(run, runs);
        links.innerHTML = related.map(r => `<p>${source(r.id)} · ${esc(r.title)}</p>`).join('') || t`공통 단어가 있는 실험이 없습니다.`;
      };
      actions.append(similar);
      if (!team) actions.append(shareButton(run));
      const exportRun = document.createElement('button');
      exportRun.textContent = 'JSON';
      exportRun.title = t`실험 JSON 다운로드`;
      exportRun.setAttribute('aria-label', exportRun.title);
      exportRun.onclick = () => researchTools.download('EXP-' + run.id + '.json',
        JSON.stringify({ ...run, format:'vibe-run-v1' }, null, 2), 'application/json');
      actions.append(exportRun);
      controls(actions, run);
      card.append(links, actions);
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
    $('save').textContent = editing ? t`변경 저장` : team || copy ? t`팀에 공유` : t`개인 저장`;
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
      await load(team || sharing);
    } catch (err) {
      showToast(err.message, 'error');
    } finally {
      $('save').disabled = false;
    }
  };
  sidebar.load();
})();
