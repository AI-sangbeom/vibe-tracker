// 이슈와 PR의 일반 대화는 같은 GitHub API를 씁니다.
function mountComments(box, repo, number, posted = () => {}) {
  if (box.childElementCount) return;
  const path = `/api/repos/${repo.id}/github/${number}/comments`;
  box.innerHTML = `
    <div data-thread aria-live="polite"></div>
    <button type="button" class="sec sm" data-more>${t`댓글 더 보기`}</button>
    <div data-posted aria-live="polite"></div>
    ${repo.github_authenticated ? `
      <textarea rows="4" maxlength="65536" style="width:100%;margin:12px 0 6px" placeholder="${t`GitHub에 공개할 댓글을 입력하세요.`}"></textarea>
      <button type="button" class="main" data-send disabled>${t`댓글 등록`}</button>
    ` : `<button type="button" class="sec" data-token>${t`댓글 작성용 Token 설정`}</button>`}`;
  const thread = box.querySelector('[data-thread]');
  const more = box.querySelector('[data-more]');
  const seen = new Set();
  let page = 1;
  function append(c, destination = thread) {
    if (seen.has(c.id)) return;
    if (!seen.size) thread.textContent = '';
    seen.add(c.id);
    destination.insertAdjacentHTML('beforeend', `<article class="box">
      <div class="repo-meta"><b>${esc(c.author)}</b> · ${esc(fmtTime(c.created_at))}</div>
      <div style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(c.body)}</div></article>`);
  }
  onClick(more, async () => {
    const rows = await api(`${path}?page=${page}`);
    rows.forEach(c => append(c));
    if (!seen.size) thread.textContent = t`아직 댓글이 없습니다.`;
    page++;
    more.hidden = rows.length < 50;
  });
  more.click();
  const input = box.querySelector('textarea');
  if (!input) {
    box.querySelector('[data-token]').addEventListener('click', openRepoSettingsModal);
    return;
  }
  const send = box.querySelector('[data-send]');
  input.oninput = () => { send.disabled = !input.value.trim(); };
  send.addEventListener('click', async () => {
    send.disabled = input.disabled = true;
    try {
      const comment = await api(path, { method: 'POST', body: { name: repo.github_name, body: input.value } });
      append(comment, box.querySelector('[data-posted]'));
      input.value = '';
      posted();
      showToast(t`GitHub에 댓글을 등록했습니다.`, 'ok');
    } catch (err) {
      showToast(err.message, 'error');
    } finally {
      input.disabled = false;
      input.oninput();
    }
  });
}

/* 이슈 본문을 `## 절` 마다 나눕니다. standard 는 서버의 RECORD_SECTIONS · FEATURE_SECTIONS (key → 절 이름).
   → { fields: [{ title, key, value }], compose(values) }. 고치지 않은 절은 원문 그대로 이어 붙여, 안 고친 곳이 바뀌지 않습니다. */
function splitIssueBody(body, standard) {
  const mark = (body.match(/^<!--.*?-->[ \t]*\n?/) || [''])[0];   // 이슈 번호 표식은 화면에 내지 않고 그대로 둡니다.
  const parts = [{ title: '', key: '', raw: '' }];
  let fenced = false;
  body.slice(mark.length).split(/(?<=\n)/).forEach(line => {
    if (/^\s*```/.test(line)) fenced = !fenced;
    const heading = !fenced && line.match(/^##\s+(.*?)\s*$/);
    if (heading) parts.push({ title: heading[1], key: '', head: line, raw: '' });
    else parts[parts.length - 1].raw += line;
  });

  // 없는 절은 빈 칸으로 제자리에 끼웁니다. '근본 원인'처럼 이름이 비슷한 절이 있으면 새로 만들지 않습니다.
  const order = Object.keys(standard);
  order.forEach((key, i) => {
    const same = parts.find(p => p.title === standard[key]);
    if (same) same.key = key;
    else if (!parts.some(p => p.title.includes(standard[key]))) {
      const next = parts.findIndex(p => order.slice(i + 1).some(k => p.title.includes(standard[k])));
      parts.splice(next < 0 ? parts.length : next, 0, { title: standard[key], key, added: true, raw: '' });
    }
  });
  parts.forEach(p => { p.value = p.raw.replace(/^\s*\n/, '').trimEnd(); });

  const compose = (values) => {
    let out = mark;
    parts.forEach((p, i) => {
      const value = values[i].replace(/^\s*\n/, '').trimEnd();
      const changed = value !== p.value;
      if (p.added && !changed) return;
      if (p.title && changed && out && !out.endsWith('\n\n')) out = `${out.trimEnd()}\n\n`;
      else if (p.title && out && !out.endsWith('\n')) out += '\n\n';   // 마지막 절 뒤에 새 절을 붙일 때
      if (p.title) out += p.added || !p.head.endsWith('\n') ? `## ${p.title}\n` : p.head;
      out += changed ? `${p.title ? '\n' : ''}${value}${value ? '\n\n' : ''}` : p.raw;
    });
    const same = parts.every((p, i) => values[i].replace(/^\s*\n/, '').trimEnd() === p.value);
    return same ? body : `${out.trimEnd()}\n`;
  };
  return { fields: parts, compose };
}

// GitHub 이슈의 제목 · 상태 · 본문을 고칩니다. 바뀐 곳을 확인한 뒤에 올리며, 코드는 올리지 않습니다.
// linked 는 지금 이슈에 이어진 커밋. 여기서 고른 커밋은 본문의 '앞선 커밋:' 줄에 적혀, 이 저장소를 보는 모두에게 이어져 보입니다.
const PICKED_LINE = /^앞선 커밋:[ \t]*(`?[0-9a-f]{7,40}`?(?:[ \t]*,[ \t]*`?[0-9a-f]{7,40}`?)*)[ \t]*(?:\n|$)/m;
async function openIssueEdit(repo, number, linked, done) {
  if (!repo.github_authenticated) return openRepoSettingsModal();
  const path = `/api/repos/${repo.id}/github/${number}/issue`;
  const issue = await api(path);
  const statuses = issue.statuses.includes(issue.status) ? issue.statuses : [issue.status, ...issue.statuses];
  const { fields, compose } = splitIssueBody(issue.body, issue.sections);
  const top = fields[0].value;   // 첫 '## 절' 앞의 글. '앞선 커밋:' 줄은 글 칸 대신 커밋 고르는 칸으로 보여 줍니다.
  const written = ((top.match(PICKED_LINE) || ['', ''])[1].match(/[0-9a-f]{7,40}/g) || []);
  const topText = top.replace(PICKED_LINE, '').trimEnd();
  const isWritten = (c) => written.some(h => h.startsWith(c.hash) || c.hash.startsWith(h));
  const missing = written.filter(h => !linked.some(c => h.startsWith(c.hash) || c.hash.startsWith(h))).map(hash => ({ hash }));
  const hintOf = (key) => (Object.values(RECORD_FIELDS).flat().find(f => f.key === key) || { hint: '' }).hint;
  const dialog = openAppDialog(t`[${issue.issue_id}] GitHub 이슈 수정`, `
    <p>${t`이슈 내용만 GitHub Issues에 올립니다. 코드와 커밋은 올라가지 않습니다.`}</p>
    <div data-step="edit" style="display:grid;gap:12px">
      <label>${t`제목`}<input data-title maxlength="200" /></label>
      ${issue.closed ? '' : `<label>${t`상태`}<select data-status>${statuses.map(s => `<option value="${esc(s)}">${esc(s ? tMsg(s) : '-')}</option>`).join('')}</select></label>`}
      ${fields.map(f => `<label>${f.title ? esc(tMsg(f.title)) : t`기능 · 앞부분`}<textarea data-section rows="${f.title ? 3 : 2}" placeholder="${esc(hintOf(f.key))}" spellcheck="false"></textarea></label>`).join('')}
      <div data-commits style="margin:0"></div>
      <div class="confirm-buttons"><button type="button" class="main" data-review>${t`변경 내용 확인`}</button></div>
    </div>
    <div data-step="review" style="display:grid;gap:12px" hidden>
      <div data-changes></div>
      <div class="confirm-buttons">
        <button type="button" data-back>${t`다시 수정`}</button>
        <button type="button" class="main" data-send>${t`GitHub에 올리기`}</button>
      </div>
    </div>`, true);
  const find = (name) => dialog.querySelector(`[data-${name}]`);
  const title = find('title'), status = find('status'), areas = [...dialog.querySelectorAll('[data-section]')];
  // 앱에서만 이은 커밋(manual)은 GitHub 이슈에 없으므로, 여기서 골라 남길 수 있게 이어진 것으로 치지 않습니다.
  const pickedCommits = mountCommitPicker(find('commits'), repo.id, [...linked.filter(c => !c.manual), ...missing], isWritten);
  const before = pickedCommits().join();
  const topValue = () => {
    const text = areas[0].value.trimEnd(), hashes = pickedCommits();
    if (text === topText && hashes.join() === before) return top;   // 고치지 않았으면 원문 그대로
    const line = hashes.length ? `앞선 커밋: ${hashes.join(', ')}` : '';
    return [text, line].filter(Boolean).join(/\|\s*$/.test(text) ? '\n\n' : '\n');   // 표 바로 아래에 붙으면 표의 한 줄이 됩니다.
  };
  const bodyText = () => compose(areas.map((area, i) => i ? area.value : topValue()));
  title.value = issue.title;
  areas.forEach((area, i) => { area.value = i ? fields[i].value : topText; fitTextarea(area); });
  if (status) status.value = issue.status;
  const edited = () => ({ name: issue.name, version: issue.version, title: title.value, body: bodyText(), status: status ? status.value : issue.status });
  const show = (step) => dialog.querySelectorAll('[data-step]').forEach(el => { el.style.display = el.dataset.step === step ? 'grid' : 'none'; });
  show('edit');

  // 고친 글이 있으면 바깥을 누르거나 Esc 를 눌러도 닫지 않습니다. 버리려면 '닫기'를 누릅니다.
  const dirty = () => title.value !== issue.title || bodyText() !== issue.body || (status && status.value !== issue.status);
  dialog.addEventListener('pointerdown', (e) => { if (e.target === dialog && dirty()) e.stopImmediatePropagation(); }, true);
  dialog.addEventListener('keydown', (e) => { if (e.key === 'Escape' && dirty()) e.preventDefault(); });

  let checked = null;   // 확인 화면에 보여 준 그대로 올립니다.
  onClick(find('review'), async () => {
    const draft = edited();
    const { changed, changes } = await api(path, { method: 'POST', body: draft });
    if (!changed) return showToast(t`바뀐 내용이 없습니다.`, 'warn');
    checked = draft;
    const moved = (label, pair) => pair ? `<div><b>${label}</b><div class="kit-diff"><div class="del">${esc(pair[0]) || '-'}</div><div class="add">${esc(pair[1])}</div></div></div>` : '';
    find('changes').innerHTML = moved(t`제목`, changes.title) + moved(t`상태`, changes.status && changes.status.map(s => tMsg(s)))
      + (changes.diff.length ? `<div><b>${t`본문`}</b><div class="kit-diff" style="max-height:50vh">${changes.diff.map(line =>
        `<div class="${{ '+': 'add', '-': 'del', '@': 'at' }[line[0]] || ''}">${line[0] === '@' ? '⋯' : esc(line) || ' '}</div>`).join('')}</div></div>` : '');
    show('review');
  });
  find('back').addEventListener('click', () => show('edit'));
  onClick(find('send'), async () => {
    await api(path, { method: 'POST', body: { ...checked, confirmed: true } });
    dialog.close();
    showToast(t`GitHub 이슈를 수정했습니다.`, 'ok');
    await done();
  });
}

// '새 이슈 기록'에 적은 내용을 확인한 뒤 GitHub 이슈로 만듭니다. draft 는 서버의 IssueCreateRequest.
async function openIssueRegister(repo, draft, done) {
  const path = `/api/repos/${repo.id}/github/issues`;
  const preview = await api(path, { method: 'POST', body: draft });
  const dialog = openAppDialog(t`GitHub에 새 이슈 등록`, `
    <div><b>[${esc(preview.issue_id)}] ${esc(preview.title)}</b>
      <div class="repo-meta">${esc(repo.github_name)} · ${t`등록하는 계정: ${esc(preview.author)}`}${preview.feature ? ` · ${t`기능: ${esc(preview.feature)}`}` : ''}</div></div>
    <div style="display:flex;flex-wrap:wrap;gap:6px">${preview.labels.map(name => `<span class="pill">${esc(name)}</span>`).join('')}</div>
    <div class="issue-body" style="margin-top:0">${issueBodyHtml(preview.content, {})}</div>
    ${preview.commits.length ? `<div>${t`연결할 커밋`}: ${preview.commits.map(h => `<code>${esc(h)}</code>`).join(', ')}</div>` : ''}
    <p>${t`이 저장소를 볼 수 있는 모든 사람에게 보입니다. 코드와 커밋은 올라가지 않습니다.`}</p>
    <div class="confirm-buttons"><button type="button" class="main" data-send>${t`GitHub에 등록`}</button></div>`, true);
  onClick(dialog.querySelector('[data-send]'), async () => {
    const made = await api(path, { method: 'POST', body: { ...draft, issue_id: preview.issue_id, confirmed: true } });
    dialog.close();
    if (made.labeled) showToast(t`${made.issue_id} 이슈를 GitHub #${made.number} 으로 등록했습니다.`, 'ok');
    else showToast(t`GitHub #${made.number} 으로 등록했지만 라벨이 붙지 않아 앱에 나오지 않습니다. GitHub에서 '이슈 기록' 라벨을 달아 주세요.`, 'warn');
    await done(made);
  });
}
