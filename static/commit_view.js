/* 커밋 한 건을 읽기 좋게 그립니다. `git show --stat --patch` 글을 메시지 · 바뀐 파일 · Diff 로 나눕니다. */

const FILE_STATE_LABELS = { added: t`새 파일`, removed: t`삭제`, renamed: t`이름 변경`, binary: t`이미지 등` };

// ── 나누기 ──

/* git show 글 → { hash, author, date, isMerge, title, body, coAuthors, files, total, truncated }. 커밋 글이 아니면 null. */
function parseCommitText(text) {
  if (!text.startsWith('commit ')) return null;
  const lines = text.split('\n');
  const commit = { hash: lines[0].slice(7).trim(), author: '', date: '', isMerge: false, coAuthors: [] };
  let i = 1;
  for (; i < lines.length && lines[i]; i++) {
    const [, key, value] = lines[i].match(/^(\w+):\s*(.*)$/) || [];
    if (key === 'Author') commit.author = value;
    else if (key === 'Date') commit.date = value;
    else if (key === 'Merge') commit.isMerge = true;
  }

  // 메시지는 네 칸 들여쓴 줄들입니다.
  const message = [];
  for (i++; i < lines.length && (!lines[i] || lines[i].startsWith('    ')); i++) message.push(lines[i].slice(4));
  while (message.length && !message[message.length - 1].trim()) message.pop();
  commit.title = message.shift() || t`(메시지 없음)`;
  commit.body = message.filter(line => {
    const co = line.match(/^Co-Authored-By:\s*([^<]+)/i);
    if (co) commit.coAuthors.push(co[1].trim());
    return !co;
  });

  const diffStart = lines.findIndex((line, n) => n >= i && /^diff --/.test(line));
  const rest = lines.slice(i, diffStart < 0 ? undefined : diffStart);
  commit.total = (rest.find(line => /^ \d+ files? changed/.test(line)) || '').trim();
  commit.truncated = /\n\.\.\. \(출력 길이 제한/.test(text.slice(-60));
  commit.files = diffStart < 0 ? [] : parseDiffFiles(lines.slice(diffStart));
  addStatOnlyFiles(commit, rest);
  return commit;
}

function parseDiffFiles(lines) {
  const files = [];
  let file = null;
  lines.forEach(line => {
    const head = line.match(/^diff --(?:git a\/.* b\/(.*)|(?:cc|combined) (.*))$/);
    if (head) {
      file = { path: head[1] || head[2], state: '', patch: [] };
      files.push(file);
    } else if (!file) {
      return;
    } else if (file.patch.length || line.startsWith('@@')) {
      file.patch.push(line);
    } else if (/^new file/.test(line)) file.state = 'added';
    else if (/^deleted file/.test(line)) file.state = 'removed';
    else if (/^rename from /.test(line)) file.state = 'renamed';
    else if (/^Binary files /.test(line)) file.state = 'binary';
  });
  files.forEach(f => {
    while (f.patch.length && !f.patch[f.patch.length - 1]) f.patch.pop();
    Object.assign(f, countPatch(f.patch));
  });
  return files;
}

// 파일 목록(--stat)에는 있는데 Diff 가 없는 파일: 머지로 들어왔거나, 너무 길어 뒤가 잘린 경우입니다.
function addStatOnlyFiles(commit, statLines) {
  statLines.forEach(line => {
    const m = line.match(/^ (.+?)\s+\|\s+(\d+|Bin)/);
    if (!m) return;
    const path = m[1].replace(/\{(.*) => (.*)\}/, '$2').replace(/^.* => /, '').replace('//', '/');
    const tail = path.replace(/^\.\.\./, '');   // 긴 경로는 앞을 ... 로 줄여 줍니다.
    if (!commit.files.some(f => f.path.endsWith(tail))) commit.files.push({ path, state: '', patch: [], changed: Number(m[2]) || 0 });
  });
}

// 머지 Diff 는 줄 앞 부호가 부모 수만큼 붙습니다 (@@@ 이면 두 칸).
const signWidth = (patch) => Math.max(1, (patch[0] || '').match(/^@*/)[0].length - 1);

function countPatch(patch) {
  const width = signWidth(patch);
  let added = 0, deleted = 0;
  patch.forEach(line => {
    const sign = line.slice(0, width);
    if (line.startsWith('@@') || line.startsWith('\\')) return;
    if (sign.includes('+')) added++;
    else if (sign.includes('-')) deleted++;
  });
  return { added, deleted };
}

// ── 그리기 ──

/* Diff 줄들 → 줄 번호가 붙은 HTML */
function diffLinesHtml(patch) {
  const width = signWidth(patch);
  let oldNo = 0, newNo = 0;
  return patch.map(line => {
    if (line.startsWith('@@')) {
      const at = line.match(/^@+ -(\d+).* \+(\d+)(?:,\d+)? @+ ?(.*)$/);
      if (at) [oldNo, newNo] = [Number(at[1]), Number(at[2])];
      return `<div class="dl hunk"><span>${at ? `${t`${newNo}번째 줄부터`}${at[3] ? ` · ${esc(at[3].replace(/\uFFFD+$/, ''))}` : ''}` : esc(line)}</span></div>`;
    }
    if (line.startsWith('\\')) return '';   // '\ No newline at end of file'
    const sign = line.slice(0, width);
    const kind = sign.includes('+') ? 'add' : sign.includes('-') ? 'del' : '';
    // 머지 Diff 는 부모마다 원래 줄 번호가 달라 새 번호만 적습니다.
    const before = kind === 'add' || width > 1 ? '' : oldNo;
    const after = kind === 'del' ? '' : newNo;
    if (kind !== 'add') oldNo++;
    if (kind !== 'del') newNo++;
    return `<div class="dl ${kind}"><i>${before}</i><i>${after}</i><b>${kind === 'add' ? '+' : kind === 'del' ? '−' : ''}</b><span>${esc(line.slice(width)) || ' '}</span></div>`;
  }).join('');
}

// 글 한 줄 안의 `코드` · [글](주소) · **굵게** · ISS-번호. knownIssues 에 있는 이슈만 누를 수 있고, 파일 경로 속 번호는 그대로 둡니다.
function inlineHtml(text, knownIssues) {
  const token = (part) => {
    if (part[0] === '`') return `<code>${part.slice(1, -1)}</code>`;
    const [, label, url] = part.match(/^!?\[([^\]]+)\]\((.+)\)$/);
    return `<a class="code-link" href="${url}" target="_blank" rel="noopener">${label}</a>`;
  };
  return esc(text).split(/(`[^`]+`|!?\[[^\]]+\]\(https?:\/\/[^\s)]+\))/).map((part, i) => i % 2
    ? token(part)
    : part.replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
      .replace(/(?<![\w/.-])ISS-\d+\b(?!\.\w)/g, id => knownIssues[id] ? `<button type="button" class="cm-issue" data-issue="${id}" title="${esc(knownIssues[id].title)}">${id}</button>` : id)
  ).join('');
}

/* 커밋 메시지 · 이슈 본문 → 문단 · 목록 · 표 · 소제목. 보기 좋으라고 넣은 줄바꿈은 이어 붙입니다. */
function messageHtml(lines, knownIssues) {
  const out = [];
  let para = [], list = [], code = null, table = [];
  const inline = (text) => inlineHtml(text, knownIssues);
  // '장비: …' 처럼 짧은 이름표로 시작하는 줄은 이름표를 굵게 합니다.
  const labelled = (text) => {
    const label = text.match(/^([가-힣A-Za-z][^:`.]{0,22}):\s+(.*)$/);
    return label ? `<b>${inline(label[1])}:</b> ${inline(label[2])}` : inline(text);
  };
  const flush = () => {
    if (para.length) {
      let text = '';
      para.forEach((line, i) => {
        const html = labelled(line);
        const label = html.startsWith('<b>');
        // 앞줄이 길면 폭에 맞춰 끊은 줄로 보고 잇고, 짧으면 쓴 사람이 나눈 줄로 봅니다.
        text += (i ? (para[i - 1].length >= 45 && !label ? ' ' : '<br>') : '') + html;
      });
      out.push(`<p>${text}</p>`);
    }
    if (list.length) out.push(`<ul>${list.map(item => `<li class="${item.depth ? `sub sub${item.depth}` : ''}${item.no ? ' num' : ''}"${item.no ? ` value="${item.no}"` : ''}>${labelled(item.text)}</li>`).join('')}</ul>`);
    para = [];
    list = [];
  };
  const pushCode = (line) => { (code = code || []).push(line); };
  const flushCode = () => {
    if (code) out.push(`<pre>${esc(code.join('\n').trimEnd())}</pre>`);
    code = null;
  };
  // 둘째 줄이 |---|---| 이면 표, 아니면 쓴 그대로 보여 줍니다.
  const flushTable = () => {
    if (!table.length) return;
    const rows = table.map(row => row.trim().slice(1, -1).split(/(?<!\\)\|/).map(cell => cell.trim().replace(/\\\|/g, '|')));
    if (rows.length > 1 && rows[1].every(cell => /^:?-+:?$/.test(cell))) {
      const cells = (row, tag) => `<tr>${row.map(cell => `<${tag}>${inline(cell)}</${tag}>`).join('')}</tr>`;
      out.push(`<div class="cm-table"><table><thead>${cells(rows[0], 'th')}</thead><tbody>${rows.slice(2).map(row => cells(row, 'td')).join('')}</tbody></table></div>`);
    } else {
      out.push(`<pre>${esc(table.join('\n'))}</pre>`);
    }
    table = [];
  };

  let fenced = false;
  lines.forEach(line => {
    if (/^\s*```/.test(line)) {
      flush();
      flushTable();
      flushCode();
      fenced = !fenced;
      return;
    }
    if (!fenced && /^\s*\|.*\|\s*$/.test(line)) {
      flush();
      flushCode();
      table.push(line);
      return;
    }
    flushTable();
    if (fenced || (!list.length && !para.length && /^ {4}\S/.test(line)) || (code && line.startsWith('    '))) {
      flush();
      pushCode(line);
      return;
    }
    flushCode();
    const bullet = line.match(/^(\s*)(?:[-*•]|(\d+)[.)])\s+(.*)$/);
    const heading = line.match(/^#{1,6}\s+(.*)$/) || line.match(/^\[([^\]]{1,20})\]$/);
    if (!line.trim()) {
      flush();
    } else if (heading) {
      flush();
      out.push(`<h4>${inline(heading[1])}</h4>`);
    } else if (bullet) {
      // 목록 바로 앞의 짧은 한 줄은 소제목입니다: '확인 (PC)'
      if (para.length === 1 && para[0].length <= 60 && !/[.다]$/.test(para[0])) {
        out.push(`<h4>${inline(para[0].replace(/:$/, ''))}</h4>`);
        para = [];
      }
      if (para.length) flush();
      list.push({ depth: Math.min(3, Math.floor(bullet[1].length / 2)), no: bullet[2], text: bullet[3] });
    } else if (list.length && /^\s/.test(line)) {
      list[list.length - 1].text += ` ${line.trim()}`;
    } else {
      if (list.length) flush();
      para.push(line.trim());
    }
  });
  flush();
  flushTable();
  flushCode();
  return out.join('');
}

/* '경과' 절의 `- 날짜 상태 — 내용` 목록 → 날짜순 표시. 다른 글이 섞여 있으면 null (보통 글로 그림). */
function timelineHtml(lines, knownIssues) {
  const items = [];
  for (const line of lines) {
    const item = line.match(/^[-*]\s+(\d{4}-\d{2}-\d{2})\s+(.*)$/);
    if (item) items.push({ date: item[1], text: item[2] });
    else if (items.length && /^\s+\S/.test(line)) items[items.length - 1].text += ` ${line.trim()}`;
    else if (line.trim()) return null;
  }
  if (!items.length) return null;
  return `<ol class="ib-timeline">${items.map(({ date, text }) => {
    const step = text.match(/^(발생 기록|기능 추가 등록|발생|원인 조사|해결 중|확인 필요|해결 완료|해결|보류)(?:\s+—\s+(.*))?$/);
    return `<li><time>${date}</time><div>${step ? `<b>${tMsg(step[1])}</b>${step[2] ? ` ${inlineHtml(step[2], knownIssues)}` : ''}` : inlineHtml(text, knownIssues)}</div></li>`;
  }).join('')}</ol>`;
}

const SECTION_TONES = { 증상: 'hot', 원인: 'warn', 해결: 'info', 배경: 'warn', '만들 내용': 'hot', 구현: 'info', 확인: 'ok' };

/* 이슈 본문을 `## 절` 마다 나눠 그립니다. 비어 있는 절은 맨 아래 한 줄로 모읍니다. */
function issueBodyHtml(body, knownIssues) {
  const sections = [{ title: '', lines: [] }];
  let fenced = false;
  body.split('\n').forEach(line => {
    if (/^\s*```/.test(line)) fenced = !fenced;
    const heading = !fenced && line.match(/^##\s+(.*)$/);
    if (heading) sections.push({ title: heading[1], lines: [] });
    else sections[sections.length - 1].lines.push(line);
  });
  const blank = [];
  const html = sections.map(({ title, lines }) => {
    const text = lines.join('\n').trim();
    if (!text || text === '(아직 작성되지 않음)') {
      if (title) blank.push(title);
      return '';
    }
    const timeline = title === '경과' && timelineHtml(lines, knownIssues);
    return `<section${SECTION_TONES[title] ? ` class="tone-${SECTION_TONES[title]}"` : ''}>${title ? `<h3>${inlineHtml(tMsg(title), knownIssues)}</h3>` : ''}<div class="cm-body">${timeline || messageHtml(lines, knownIssues)}</div></section>`;
  }).join('');
  return html + (blank.length ? `<div class="ib-blank">${t`아직 적지 않은 절:`} ${blank.map(title => esc(tMsg(title))).join(' · ')}</div>` : '');
}

function commitDate(raw) {
  const m = raw.match(/^\w+ (\w+ \d+) ([\d:]+) (\d+) ([+-]\d+)$/);   // Thu Dec 17 15:00:50 2026 +0900
  const date = m ? new Date(`${m[1]} ${m[3]} ${m[2]} GMT${m[4]}`) : null;
  return date && !Number.isNaN(date.getTime()) ? date.toLocaleString('sv-SE').slice(0, 16) : raw;
}

const countsHtml = ({ added, deleted }) =>
  `<span class="cf-nums">${added ? `<span class="num-add">+${added}</span> ` : ''}${deleted ? `<span class="num-del">−${deleted}</span>` : ''}</span>`;

function pathHtml(path) {
  const cut = path.lastIndexOf('/') + 1;
  return `<span class="cf-path"><span>${esc(path.slice(0, cut))}</span>${esc(path.slice(cut))}</span>`;
}

/* box 에 커밋을 그립니다. text 는 서버가 준 git show 글(또는 오류 문장)입니다.
   showTitle: 제목 줄을 그릴지 · issues: 이슈 목록(번호 → 이슈) · onIssue(id): 메시지 속 이슈 번호를 누를 때 */
function renderCommitView(box, text, { showTitle = true, issues = {}, onIssue = () => {} } = {}) {
  box.classList.add('commit-view');
  const commit = parseCommitText(text);
  if (!commit) {
    box.innerHTML = `<section class="repo-meta">${esc(text)}</section>`;
    return;
  }
  const kind = commit.title.match(/^([a-z]+(?:\([^)]*\))?!?):\s+(.+)$/);
  const body = messageHtml(commit.body, issues);
  const files = commit.files;
  const count = (word) => Number((commit.total.match(new RegExp(`(\\d+) ${word}`)) || [])[1] || 0);

  box.innerHTML = `
    <section>
      ${showTitle ? `<div class="cm-title">${kind ? `<span class="cm-kind">${esc(kind[1])}</span>` : ''}${inlineHtml(kind ? kind[2] : commit.title, issues)}</div>` : ''}
      <div class="cm-meta">
        <span title="${esc(commit.author)}">${esc(commit.author.replace(/\s*<.*$/, ''))}</span>
        <span>${esc(commitDate(commit.date))}</span>
        ${commit.isMerge ? `<span>${t`브랜치를 합친 커밋`}</span>` : ''}
        ${commit.coAuthors.length ? `<span>${t`함께 작성:`} ${esc([...new Set(commit.coAuthors)].join(', '))}</span>` : ''}
        <button type="button" data-copy-hash title="${t`커밋 해시 복사`}">${t`${esc(commit.hash.slice(0, 7))} 복사`}</button>
      </div>
      ${body ? `<div class="cm-body">${body}</div>` : ''}
    </section>
    <section>
      <div class="cf-head">
        <span>${t`바뀐 파일 ${files.length}개`} ${countsHtml({ added: count('insertion'), deleted: count('deletion') })}</span>
        ${files.filter(f => f.patch.length).length > 1 ? '<button type="button" class="sec sm" data-toggle-all></button>' : ''}
      </div>
      ${files.map((f, i) => f.patch.length ? `
        <details class="cf-file" data-file="${i}">
          <summary>${pathHtml(f.path)}${FILE_STATE_LABELS[f.state] ? `<span class="cf-note">${FILE_STATE_LABELS[f.state]}</span>` : ''}${countsHtml(f)}</summary>
          <div class="diff-lines"></div>
        </details>` : `
        <div class="cf-file"><div class="cf-row">${pathHtml(f.path)}<span class="cf-note">${FILE_STATE_LABELS[f.state] || (commit.truncated ? t`길어서 생략` : commit.isMerge ? `${t`합친 브랜치에서 온 변경`}${f.changed ? ` ${t`${f.changed}줄`}` : ''}` : t`내용 변경 없음`)}</span></div></div>`).join('')}
      ${commit.truncated ? `<div class="repo-meta" style="margin-top:8px;">${t`변경이 많아 앞부분만 보여 줍니다.`}</div>` : ''}
    </section>`;

  // Diff 는 펼칠 때 그립니다 (파일이 많은 커밋에서 느려지지 않게).
  const details = [...box.querySelectorAll('details')];
  const toggle = box.querySelector('[data-toggle-all]');
  const refreshToggle = () => { if (toggle) toggle.textContent = details.every(d => d.open) ? t`모두 접기` : t`모두 펼치기`; };
  details.forEach(d => {
    d.addEventListener('toggle', () => {
      const lines = d.querySelector('.diff-lines');
      if (d.open && !lines.firstChild) lines.innerHTML = diffLinesHtml(files[Number(d.dataset.file)].patch);
      refreshToggle();
    });
    d.open = files.length === 1;
  });
  refreshToggle();
  if (toggle) {
    toggle.addEventListener('click', () => {
      const open = !details.every(d => d.open);
      details.forEach(d => { d.open = open; });
    });
  }
  box.querySelector('[data-copy-hash]').addEventListener('click', () => copyText(commit.hash));
  box.querySelectorAll('[data-issue]').forEach(b => b.addEventListener('click', () => onIssue(b.dataset.issue)));
}

/* 이슈에 이을 커밋 (새 이슈 기록 · 이해 정리 · GitHub 이슈 수정). box 에는 이어진 커밋만 보이고, '커밋 선택'을 누르면 고르는 팝업이 뜹니다.
   linked 는 이미 이어진 커밋, isPicked(커밋)이 참이면 여기서 풀 수 있고 나머지는 커밋 메시지 등으로 저절로 이어진 것입니다.
   돌려주는 함수를 부르면 지금 골라 둔 해시 목록이 나옵니다. */
const sameHash = (a, b) => a.startsWith(b) || b.startsWith(a);
const commitText = (c, note = '') => `<span><code>${esc(c.hash.slice(0, 10))}</code> ${esc(c.message || t`이 저장소에서 찾지 못한 커밋`)}
  <small>${[c.date, c.author, note].filter(Boolean).map(esc).join(' · ')}</small></span>`;

function mountCommitPicker(box, repoId, linked = [], isPicked = () => false) {
  let picked = linked.filter(isPicked);
  const fixed = linked.filter(c => !isPicked(c));
  box.classList.add('commit-picker');
  function paint() {
    box.innerHTML = `
      <div class="pick-head"><span>${t`연결된 커밋`} <b>${fixed.length + picked.length}</b></span><button type="button" class="sec sm" data-open>${t`커밋 선택`}</button></div>
      ${picked.map(c => `<div class="pick-row">${commitText(c)}<button type="button" class="pick-off" data-off="${esc(c.hash)}" aria-label="${t`${esc(c.hash)} 연결 풀기`}" title="${t`연결 풀기`}">×</button></div>`).join('')}
      ${fixed.map(c => `<div class="pick-row fixed">${commitText(c, t`자동으로 연결됨`)}</div>`).join('')}`;
    box.querySelector('[data-open]').addEventListener('click', () => openCommitList(repoId, picked, fixed, (chosen) => { picked = chosen; paint(); }));
    box.querySelectorAll('[data-off]').forEach(b => b.addEventListener('click', () => {
      picked = picked.filter(c => c.hash !== b.dataset.off);
      paint();
      box.querySelector('[data-open]').focus();
    }));
  }
  paint();
  return () => picked.map(c => c.hash);
}

// 커밋 목록 팝업. '연결하기'를 눌러야 onDone(고른 커밋들)을 부르고, 그냥 닫으면 바뀌지 않습니다.
function openCommitList(repoId, picked, fixed, onDone) {
  let chosen = [...picked], rows = [], asked = 0, typing;
  const dialog = openAppDialog(t`연결할 커밋 선택`, `
    <input type="search" data-query placeholder="${t`커밋 메시지나 해시로 검색 (모든 브랜치)`}" aria-label="${t`커밋 검색`}" />
    <div class="pick-list" data-rows><div class="repo-meta">${t`커밋을 불러오는 중...`}</div></div>
    <div class="confirm-buttons"><button type="button" class="main" data-done></button></div>`, true);
  dialog.classList.add('commit-list');
  const find = (name) => dialog.querySelector(`[data-${name}]`);
  const isChosen = (c) => chosen.some(x => sameHash(x.hash, c.hash));
  const paintButton = () => { find('done').textContent = t`${chosen.length}개 연결하기`; };

  async function search() {
    const turn = ++asked;
    try {
      const found = await api(`/api/repos/${repoId}/commits?q=${encodeURIComponent(find('query').value.trim())}`);
      if (turn !== asked) return;   // 그사이 검색어를 더 적었음
      rows = found;
      find('rows').innerHTML = rows.map((c, i) => {
        const auto = fixed.some(x => sameHash(x.hash, c.hash));
        return `<label class="pick-row${auto ? ' fixed' : ''}"><input type="checkbox" data-row="${i}" ${auto || isChosen(c) ? 'checked' : ''} ${auto ? 'disabled' : ''} />${commitText(c, auto ? t`자동으로 연결됨` : '')}</label>`;
      }).join('') || `<div class="repo-meta">${t`찾은 커밋이 없습니다.`}</div>`;
      find('rows').scrollTop = 0;
    } catch (err) {
      if (turn === asked) find('rows').innerHTML = `<div class="repo-meta">${esc(err.message)}</div>`;
    }
  }
  find('query').addEventListener('input', () => { clearTimeout(typing); typing = setTimeout(search, 250); });
  find('rows').addEventListener('change', (e) => {
    const c = rows[Number(e.target.dataset.row)];
    chosen = e.target.checked ? [...chosen, c] : chosen.filter(x => !sameHash(x.hash, c.hash));
    paintButton();
  });
  find('done').addEventListener('click', () => { onDone(chosen); dialog.close(); });
  paintButton();
  find('query').focus();
  search();
}
