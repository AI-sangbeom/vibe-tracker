/* GitHub 마크다운을 HTML 로 바꿉니다: renderMarkdown(글) → HTML 문자열. common.js 의 esc 를 씁니다.
   제목 · 문단 · 굵게 · 기울임 · 취소선 · 코드 · 링크 · 그림 · 목록 · 할 일 · 인용(알림) · 표 · 가로줄을 읽습니다.
   팀 노트는 누구나 쓰므로 적힌 HTML 태그는 그대로 글자로 보이고(<br> 만 줄바꿈), 링크는 http(s) · mailto 만 겁니다.
   GitHub 댓글처럼 줄바꿈 한 번도 줄을 바꿉니다. */
const renderMarkdown = (() => {
  const MAX_DEPTH = 12;   // 끝없이 겹친 인용 · 목록은 글자로 둡니다
  const FENCE = /^ {0,3}(`{3,}|~{3,})\s*([^`]*)$/;
  const HEADING = /^ {0,3}(#{1,6})(?:[ \t]+(.*))?$/;
  const RULE = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/;
  const ITEM = /^( {0,3})([-*+]|\d{1,3}[.)])(?:( +)(.*)|$)/;   // 네 자리부터는 '2026. 12. 29' 같은 날짜로 봅니다
  const QUOTE = /^ {0,3}> ?/;
  const DIVIDER = /^ {0,3}\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$/;
  const ALERTS = { NOTE: t`참고`, TIP: t`도움말`, IMPORTANT: t`중요`, WARNING: t`주의`, CAUTION: t`경고` };
  const URL_PART = String.raw`\(\s*(<[^<>\n]*>|[^\s()]*(?:\([^\s()]*\)[^\s()]*)*)(?:\s+(?:"[^"]*"|'[^']*'))?\s*\)`;
  const WORD = String.raw`[\p{L}\p{N}_]`;
  // 앞에 적힌 것부터 맞춰 봅니다.
  const INLINE = new RegExp([
    String.raw`\\(?<escaped>[!-\/:-@\[-\x60\{-~])`,
    String.raw`(?<ticks>\x60+)(?<code>[^\x60](?:[\s\S]*?[^\x60])?)\k<ticks>(?!\x60)`,
    String.raw`!\[(?<alt>[^\[\]]{0,1000})\]` + URL_PART.replace('(<', '(?<src><'),
    String.raw`\[(?<label>(?:[^\[\]]|\[[^\[\]]{0,1000}\]){1,1000})\]` + URL_PART.replace('(<', '(?<href><'),
    String.raw`<(?<angle>(?:https?:\/\/|mailto:)[^\s<>]+)>`,
    String.raw`(?<bare>https?:\/\/[^\s<]+)`,
    String.raw`\*\*(?=[^\s*])(?<bold>[\s\S]{0,4000}?[^\s\\])\*\*(?!\*(?!\*))`,
    String.raw`(?<!${WORD})__(?=\S)(?<bold2>[\s\S]{0,4000}?[^\s\\])__(?!${WORD})`,
    String.raw`\*\*\*(?=\S)(?<both>[\s\S]{0,4000}?[^\s\\])\*\*\*`,
    String.raw`\*(?=[^\s*])(?<em>(?:[^*]|\*\*[^*]{1,1000}\*\*){0,4000}?[^\s\\*])\*(?!\*)`,
    String.raw`(?<!${WORD})_(?=[^\s_])(?<em2>[\s\S]{0,4000}?[^\s\\])_(?!${WORD})`,
    String.raw`~~(?=[^\s~])(?<del>[\s\S]{0,4000}?[^\s\\])~~`,
    String.raw`(?<br>\\?\n|<br\s{0,9}\/?>\n?)`
  ].join('|'), 'gu');

  const safeUrl = (url) => /^(?:https?:\/\/|mailto:)/i.test(url) ? url : '';
  const link = (url, html) => `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${html}</a>`;
  const bareUrl = (raw) => raw.replace(/^<|>$/g, '');

  function inline(text, depth = 0, inLink = false) {
    if (depth > MAX_DEPTH) return esc(text);
    const inner = (s, linked = inLink) => inline(s, depth + 1, linked);
    let html = '', at = 0;
    for (;;) {
      INLINE.lastIndex = at;   // 안쪽 글을 읽으면서 바뀌므로 매번 다시 맞춥니다
      const m = INLINE.exec(text);
      if (!m) return html + esc(text.slice(at));
      const g = m.groups;
      let used = m[0], out;
      if (g.escaped) out = esc(g.escaped);
      else if (g.code) out = `<code>${esc(g.code.replace(/\n/g, ' ').replace(/^ (.*\S.*) $/, '$1'))}</code>`;
      else if (g.src !== undefined) {
        const url = bareUrl(g.src);
        out = /^https?:\/\//i.test(url) ? `<img src="${esc(url)}" alt="${esc(g.alt)}" loading="lazy" referrerpolicy="no-referrer">` : esc(g.alt || used);
      } else if (g.label !== undefined) {
        const url = safeUrl(bareUrl(g.href)), label = inner(g.label, true);
        out = url && !inLink ? link(url, label) : label;
      } else if (g.angle) out = inLink ? esc(g.angle) : link(g.angle, esc(g.angle.replace(/^mailto:/, '')));
      else if (g.bare) {
        // 문장 끝의 마침표나 짝 없는 괄호는 주소가 아닙니다.
        let url = g.bare, extra = url.split(')').length - url.split('(').length;
        for (let end = url.length; end > 0; end--) {
          const last = url[end - 1];
          if (last === ')' && extra > 0) extra--;
          else if (!'?!.,:;\'"*_~'.includes(last)) { url = url.slice(0, end); break; }
        }
        used = url;
        out = inLink ? esc(url) : link(url, esc(url));
      }
      else if (g.bold || g.bold2) out = `<strong>${inner(g.bold || g.bold2)}</strong>`;
      else if (g.both) out = `<strong><em>${inner(g.both)}</em></strong>`;
      else if (g.em || g.em2) out = `<em>${inner(g.em || g.em2)}</em>`;
      else if (g.del) out = `<del>${inner(g.del)}</del>`;
      else out = '<br>';
      html += esc(text.slice(at, m.index)) + out;
      at = m.index + used.length;
    }
  }

  const cells = (row) => row.trim().replace(/^\|/, '').replace(/(?<!\\)\|$/, '').split(/(?<!\\)\|/).map(c => c.trim().replace(/\\\|/g, '|'));
  const isTable = (lines, i) => lines[i].includes('|') && i + 1 < lines.length && DIVIDER.test(lines[i + 1])
    && cells(lines[i]).length === cells(lines[i + 1]).length;

  // 문단을 끊고 새로 시작하는 줄
  function startsBlock(lines, i) {
    const line = lines[i], item = line.match(ITEM);
    return FENCE.test(line) || HEADING.test(line) || RULE.test(line) || QUOTE.test(line) || isTable(lines, i)
      || !!(item && item[4] && (!/\d/.test(item[2]) || parseInt(item[2], 10) === 1));
  }

  function blocks(lines, depth = 0, tight = false) {
    if (depth > MAX_DEPTH) return `<p>${lines.map(esc).join('<br>')}</p>`;
    let html = '', i = 0, m;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i++; continue; }
      if ((m = line.match(FENCE))) {
        const mark = m[1], body = [];
        const close = new RegExp(`^ {0,3}${mark[0]}{${mark.length},}[ \\t]*$`);
        for (i++; i < lines.length && !close.test(lines[i]); i++) body.push(lines[i]);
        i++;
        html += `<pre><code>${esc(body.join('\n'))}</code></pre>`;
      } else if (/^ {4}/.test(line)) {
        const body = [];
        for (; i < lines.length && (/^ {4}/.test(lines[i]) || !lines[i].trim()); i++) body.push(lines[i].slice(4));
        html += `<pre><code>${esc(body.join('\n').trimEnd())}</code></pre>`;
      } else if ((m = line.match(HEADING))) {
        const n = m[1].length;
        html += `<h${n}>${inline((m[2] || '').trim().replace(/(?:^|[ \t]+)#+$/, ''))}</h${n}>`;
        i++;
      } else if (RULE.test(line)) {
        html += '<hr>';
        i++;
      } else if (QUOTE.test(line)) {
        const body = [];
        for (; i < lines.length && (QUOTE.test(lines[i]) || (lines[i].trim() && body[body.length - 1].trim() && !startsBlock(lines, i))); i++) body.push(lines[i].replace(QUOTE, ''));
        const alert = body[0].trim().match(/^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]$/i);
        const kind = alert && alert[1].toUpperCase();
        html += alert ? `<blockquote class="alert ${kind.toLowerCase()}"><p><strong>${ALERTS[kind]}</strong></p>${blocks(body.slice(1), depth + 1)}</blockquote>`
          : `<blockquote>${blocks(body, depth + 1)}</blockquote>`;
      } else if (ITEM.test(line)) {
        [i, m] = list(lines, i, depth);
        html += m;
      } else if (isTable(lines, i)) {
        const align = cells(lines[i + 1]).map(c => c.endsWith(':') ? (c.startsWith(':') ? 'center' : 'right') : '');
        const row = (tag, line_) => { const got = cells(line_); return `<tr>${align.map((a, k) => `<${tag}${a ? ` style="text-align:${a}"` : ''}>${inline(got[k] || '')}</${tag}>`).join('')}</tr>`; };
        html += `<div class="md-table"><table><thead>${row('th', line)}</thead><tbody>`;
        for (i += 2; i < lines.length && lines[i].trim() && !startsBlock(lines, i); i++) html += row('td', lines[i]);
        html += '</tbody></table></div>';
      } else {
        const body = [line.trim()];
        let level = 0;
        for (i++; i < lines.length && lines[i].trim(); i++) {
          const under = lines[i].match(/^ {0,3}(=+|-+)[ \t]*$/);
          if (under) { level = under[1][0] === '=' ? 1 : 2; i++; break; }
          if (startsBlock(lines, i)) break;
          body.push(lines[i].trim());
        }
        const text = inline(body.join('\n'));
        html += level ? `<h${level}>${text}</h${level}>` : tight ? text : `<p>${text}</p>`;
      }
    }
    return html;
  }

  // 목록 하나를 읽어 [다음 줄 번호, HTML] 을 돌려줍니다.
  function list(lines, i, depth) {
    const first = lines[i].match(ITEM), kind = first[2].slice(-1), items = [];
    let loose = false;
    while (i < lines.length) {
      const m = lines[i].match(ITEM);
      if (!m || m[2].slice(-1) !== kind || RULE.test(lines[i])) break;
      const gap = m[3] && m[3].length <= 4 ? m[3].length : 1;
      const indent = m[1].length + m[2].length + gap;
      const body = [lines[i].slice(indent)];
      for (i++; i < lines.length; i++) {
        const line = lines[i], blank = !line.trim();
        if (blank || line.search(/\S/) >= indent) body.push(blank ? '' : line.slice(indent));
        else if (body[body.length - 1] && !ITEM.test(line) && !startsBlock(lines, i)) body.push(line.trimStart());
        else break;
      }
      let end = body.length;
      while (end > 1 && !body[end - 1]) end--;
      if (end < body.length && i < lines.length && ITEM.test(lines[i]) && lines[i].match(ITEM)[2].slice(-1) === kind) loose = true;
      const own = body.slice(0, end);
      if (own.some((line, k) => !line && k && own[k + 1] && !/^\s/.test(own[k + 1]) && !ITEM.test(own[k + 1]))) loose = true;
      items.push(own);
    }
    const tag = /\d/.test(first[2]) ? 'ol' : 'ul', start = parseInt(first[2], 10);
    const html = items.map(body => {
      const task = body[0].match(/^\[([ xX])\][ \t]+(?=\S)/);
      if (task) body[0] = body[0].slice(task[0].length);
      const box = task ? `<input type="checkbox" disabled${task[1] === ' ' ? '' : ' checked'}> ` : '';
      return `<li${task ? ' class="task"' : ''}>${box}${blocks(body, depth + 1, !loose)}</li>`;
    }).join('');
    return [i, `<${tag}${tag === 'ol' && start !== 1 ? ` start="${start}"` : ''}>${html}</${tag}>`];
  }

  return (text) => blocks(String(text || '').replace(/\r\n?/g, '\n').split('\n').map(line => line.replace(/^[ \t]+/, s => s.replace(/\t/g, '    '))));
})();
