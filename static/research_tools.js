const researchTools = (() => {
  const inputs = $('experiment').elements;
  const failed = row => row.failed ?? /\bexit=-?[1-9]\d*\b/.test(row.conditions || '');
  const words = text => new Set(text.toLowerCase().match(/[\p{L}\p{N}_-]+/gu) || []);
  const content = row => [row.title, row.question, row.hypothesis, row.conditions, row.dataset, row.results, row.notes];

  function related(source, records) {
    const tokens = words(content(source).join(' '));
    return records.filter(r => r !== source && (!r.kind || r.kind === 'experiment')).map(r => {
      const other = words(content(r).join(' '));
      const common = [...tokens].filter(word => other.has(word)).length;
      return [r, common / (tokens.size + other.size - common || 1)];
    }).filter(([, score]) => score > 0).sort((a,b) => b[1] - a[1]).slice(0, 5).map(([row]) => row);
  }

  function matches(row, query, failures) {
    if (failures && !failed(row)) return false;
    const text = [...content(row), row.reference, row.revision, row.author, row.summary, row.environment, row.mindmap && researchMap.outline(row.mindmap),
      `EXP-${row.id}`].join(' ').toLowerCase();
    return query.toLowerCase().trim().split(/\s+/).every(term => text.includes(term));
  }

  function url(value) {
    const raw = value.trim();
    if (!raw) return '';
    if (/^10\.\d{4,9}\/\S+$/i.test(raw)) return 'https://doi.org/' + raw;
    const id = raw.match(/^(?:arxiv:\s*)?(\d{4}\.\d{4,5}(?:v\d+)?|[a-z.-]+\/\d{7}(?:v\d+)?)$/i);
    if (id) return 'https://arxiv.org/abs/' + id[1];
    try {
      const link = new URL(raw);
      if (/^https?:$/.test(link.protocol) && !link.username && !link.password) return link.href;
    } catch { /* reported below */ }
    throw new Error(t`웹 주소, DOI 또는 arXiv 번호를 확인하세요.`);
  }

  function dateOf(row) {
    const value = row.created;
    const ko = value.match(/^(\d{4})\. (\d+)\. (\d+)\./);
    return ko ? new Date(+ko[1], +ko[2]-1, +ko[3]) : new Date(value);
  }

  async function report(repoId, records, days) {
    const start = new Date();
    start.setHours(0,0,0,0);
    start.setDate(start.getDate() - days + 1);
    const now = new Date();
    const title = (days === 1 ? t`일간 연구 보고서` : t`주간 연구 보고서`) + ' · ' + now.toLocaleDateString();
    const lines = ['# ' + title, '', '## ' + t`연구 기록`];
    const recent = records.filter(r => r.kind !== 'report' && dateOf(r) >= start && dateOf(r) <= now);
    for (const r of recent) {
      const prefix = !r.kind || r.kind === 'experiment' ? `EXP-${r.id} ` : '';
      lines.push('', '### ' + prefix + r.title + (failed(r) ? ' · ' + t`실패한 실험` : ''));
      lines.push(...[r.created, r.question, r.hypothesis, r.reference, r.revision, r.dataset,
        r.conditions, r.results, r.notes, r.summary, r.mindmap && researchMap.outline(r.mindmap), (r.evidence || []).map(id => 'EXP-' + id).join(', ')].filter(Boolean));
    }
    if (!recent.length) lines.push(t`기간 내 연구 기록이 없습니다.`);
    lines.push('', '## Git');
    try {
      const history = await api(`/api/repos/${repoId}/research/commits`);
      const commits = history.commits.filter(([stamp]) => stamp*1000 >= start && stamp*1000 <= now);
      for (const [,hash,subject] of commits) lines.push(`- ${hash} ${subject}`);
      if (!commits.length) lines.push(t`표시할 커밋이 없습니다.`);
      if (history.truncated) lines.push(t`최근 커밋 500건까지만 확인했습니다.`);
    } catch { lines.push(t`커밋을 읽지 못했습니다.`); }
    const text = lines.join('\n');
    return { title, summary: text.length > 32000 ? text.slice(0,31900) + '\n' + t`분량 제한으로 일부 기록을 생략했습니다.` : text };
  }

  function download(name, text, type = 'text/markdown') {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([text], { type }));
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  let version = 0;
  function setup(repoId, mode) {
    const ticket = ++version;
    const active = () => ticket === version && $('editor').open;
    $('pdfTools').hidden = mode !== 'paper';
    $('aiTools').hidden = !['paper', 'report'].includes(mode);
    $('restore').hidden = true;
    $('draftStatus').textContent = '';
    const body = inputs.summary;
    const request = async (button, work) => {
      button.disabled = true;
      $('draftStatus').textContent = t`처리 중…`;
      const before = body.value;
      try {
        const result = await work();
        if (!active()) return;
        if (body.value !== before) throw new Error(t`수정한 내용이 있어 결과를 적용하지 않았습니다.`);
        if (!result.text) throw new Error(t`AI 키를 설정한 뒤 다시 시도하세요.`);
        if (result.title && !inputs.title.value) inputs.title.value = result.title;
        if (result.reference && !inputs.reference.value) inputs.reference.value = result.reference;
        body.value = result.text;
        $('restore').hidden = !before;
        $('restore').onclick = () => {
          body.value = before;
          $('restore').hidden = true;
          $('draftStatus').textContent = '';
        };
        $('draftStatus').textContent = result.provider ? result.provider + ' · ' + t`저장 전에 AI 초안을 검토하세요.` : t`제목과 식별자를 확인하세요.`;
      } catch (error) {
        if (active()) $('draftStatus').textContent = error.message;
      } finally { button.disabled = false; }
    };
    $('extractPdf').onclick = () => request($('extractPdf'), async () => {
      const file = $('pdfFile').files[0];
      if (!file || file.size > 12*1024*1024) throw new Error(t`12MB 이하의 PDF를 선택하세요.`);
      const res = await fetch(`/api/repos/${repoId}/research/pdf`, { method:'POST', body:file });
      if (!res.ok) throw new Error(res.status === 503 ? t`서버에 pypdf를 설치하세요.` : t`PDF에서 텍스트를 읽지 못했습니다. 본문을 붙여 넣으세요.`);
      return res.json();
    });
    $('draft').onclick = () => request($('draft'), async () => {
      if (!body.value.trim()) throw new Error(t`요약할 내용을 입력하세요.`);
      return api(`/api/repos/${repoId}/research/draft`, { method:'POST', body:{ mode, text:body.value, lang } });
    });
    $('download').onclick = () => download(mode + '.md', body.value);
  }
  return { failed, matches, related, url, report, setup, download, dateOf };
})();
