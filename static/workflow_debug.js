/* 워크플로 맵의 '디버깅': 오류 로그 붙여넣기 · 실행 기록 보기.
   로그와 기록은 서버에 저장하지 않고 이 탭(sessionStorage)에만 두어, 새로고침해도 남고 탭을 닫으면 사라집니다.

   map 은 맵 화면이 주는 것입니다.
     files                   파일을 여는 버튼들 (file_open.js)
     flow() · repo()         지금 그린 흐름과 저장소
     route(frames)           [{nodes, func, path}] 를 맵에서 따라간 상자 key 들
     reveal(keys)            그 상자들까지 펼치고 마지막 것을 화면 가운데에
     openPassed(passed)      passed(상자) 가 참인 길만 펼치고 전체를 화면에 맞춤
     showFound(found)        실행 기록에서 찾은 단계를 흐름에 더함. null 이면 뺌
     goToStep(from, to, passed)   from 이 부르는 단계 to 로 이동. passed 가 참인 길을 먼저
     changed()               표시가 달라졌으니 맵과 오른쪽을 다시 그리라는 뜻
     fileHistory(path)       그 파일의 기능 · 이슈 · 커밋 HTML */
function createWorkflowDebug(map) {
  const LOG_LIMIT = 5_000_000;       // 로그 파일은 끝의 이만큼만 읽습니다 (글자)
  let repoId = null;
  let run = null;            // 맵과 맞춘 실행 기록
  let errors = null;         // 맵과 맞춘 오류들. 로그를 넣지 않았으면 null
  let picked = 0;            // 펼쳐 보는 오류
  let routeKeys = [];        // 그 오류가 지나온 상자들. 마지막이 터진 곳
  const storeKey = () => `vibe_tracker_debug_${repoId}`;

  // ── 불러오기 · 지우기 ──
  function keep(value) {
    try {
      if (value) sessionStorage.setItem(storeKey(), JSON.stringify(value));
      else sessionStorage.removeItem(storeKey());
    } catch (_) { /* 기록이 너무 크면 새로고침할 때 다시 올려야 합니다. */ }
  }

  async function apply(source) {
    if (source.kind === 'run') {
      const found = await api(`/api/repos/${repoId}/workflow/recording`, { method: 'POST', body: source.data });
      run = found;
      errors = found.errors.length ? found.errors : null;
    } else {
      const found = await api(`/api/repos/${repoId}/workflow/error-log`, { method: 'POST', body: { text: source.text } });
      run = null;
      errors = found.errors;
    }
    map.showFound(run && run.found);
    picked = 0;
    routeKeys = errors && errors.length ? map.route(errors[0].frames) : [];
  }

  // 저장소를 열거나 동기화로 흐름이 바뀌었을 때. 보던 로그 · 기록을 새 흐름에 다시 맞춥니다.
  async function load(id) {
    repoId = id;
    run = errors = null;
    routeKeys = [];
    map.showFound(null);
    let source = null;
    try { source = JSON.parse(sessionStorage.getItem(storeKey())); } catch (_) { /* 저장이 막힌 브라우저 */ }
    if (source) await apply(source).catch(() => keep(null));
  }

  function clear() {
    run = errors = null;
    routeKeys = [];
    keep(null);
    map.showFound(null);
    map.changed();
  }

  // ── 상자에 붙는 표시 ──
  const time = (s) => s < 0.001 ? `${(s * 1000).toFixed(2)}ms` : s < 1 ? `${(s * 1000).toFixed(s < 0.1 ? 1 : 0)}ms` : s < 120 ? t`${s.toFixed(1)}초` : t`${Math.round(s / 60)}분`;
  const times = (n) => t`${n.toLocaleString()}회`;

  // 이 상자의 길로 실제로 지나갔는지. 같은 함수를 다른 곳에서만 불렀으면 elsewhere 입니다.
  function passedAt(item) {
    const { runs, edges } = run;
    const { entry, ids } = item;
    let passed = entry.source ? Boolean(runs[entry.source]) : entry.steps.some(s => runs[s.to]);
    let parent = entry.source;
    let calls = 0;
    let steps = entry.steps;
    let unknown = false;
    for (const id of ids) {
      const node = map.flow().nodes[id];
      const total = runs[id];
      unknown = passed && !total && node.kind === 'class' && !node.init;   // __init__ 이 저장소에 없는 클래스는 만들어도 기록되지 않습니다.
      const direct = parent ? edges[parent]?.[id] : total?.calls;
      // 다른 스레드에서 돌리거나 넘겨 둔 함수는 부른 쪽이 기록에 나오지 않습니다.
      calls = !passed ? 0 : direct || (!isWeb() && steps.find(s => s.to === id)?.how && total ? total.calls : 0);
      passed = calls > 0;
      parent = id;
      steps = node.steps;
    }
    const total = runs[ids[ids.length - 1]];
    return { passed, calls, total, unknown, elsewhere: !passed && Boolean(total) };
  }

  // 기록 하나에는 파이썬 프로그램이나 브라우저 화면 중 하나만 들어 있습니다. 다른 쪽의 단계는 지나갔는지 알 수 없습니다.
  const isWeb = () => run.language === 'javascript';
  const isPython = (path) => path.endsWith('.py');
  const recorded = (path) => isPython(path) !== isWeb();

  function boxMark(item) {
    const at = routeKeys.indexOf(item.key);
    let cls = at < 0 ? '' : at === routeKeys.length - 1 ? ' broke' : ' hit';
    let tag = at >= 0 && at === routeKeys.length - 1 ? `<span class="tag fail">${t`여기서 오류`}</span>` : '';
    let bar = '';
    if (run) {
      const { passed, calls, total, unknown } = passedAt(item);
      if (!passed && !unknown && recorded((item.node || item.entry).path)) cls += ' idle';
      if (item.node && passed) {
        tag += `<span class="tag ran">${times(calls)}</span>${total?.errors ? `<span class="tag fail">${t`오류`} ${total.errors}</span>` : ''}`;
        const share = total ? Math.min(100, total.seconds / Math.max(run.seconds, 0.001) * 100) : 0;
        if (share >= 1) bar = `<i class="share" style="width:${share.toFixed(1)}%"></i>`;
      }
    }
    return { cls, tag, bar };
  }

  // ── 오른쪽 상세 ──
  const frameTitle = (f) => {
    const node = map.flow().nodes[f.nodes[0]];
    return node ? node.title || node.name : f.func === '<module>' ? f.path : f.func;
  };
  const frameName = (f) => f.id ? f.id.split('::')[1].split('#')[0] : f.func.startsWith('<') ? '' : f.func;

  function framesHtml(frames, name, isError) {
    const rows = [];
    let outside = [];
    const flush = () => {
      if (outside.length) rows.push(`<div class="muted">${t`외부 코드 ${outside.length}단계`} · ${esc([...new Set(outside.map(f => f.file.split(/[\\/]/).pop()))].slice(0, 3).join(', '))}</div>`);
      outside = [];
    };
    const last = frames.findLastIndex(f => f.path);
    frames.forEach((f, i) => {
      if (!f.path) return outside.push(f);
      flush();
      const onMap = f.nodes.length || f.func === '<module>';
      rows.push(`<div class="frame${i === last && isError ? ' last' : ''}">
        <button type="button" class="card" data-frame="${name}:${i}" ${onMap ? '' : `disabled title="${t`맵에 없는 함수입니다`}"`}><b>${esc(frameTitle(f))}</b>
          <div class="muted">${esc(f.func)} · ${esc(f.path)}:${f.line}</div>${f.code ? `<code>${esc(f.code)}</code>` : ''}</button>
        ${map.files.editorButton({ path: f.path, name: frameName(f), line: f.line, code: f.code }, 'VS Code')}</div>`);
    });
    flush();
    return rows.join('');
  }

  function errorsHtml() {
    if (!errors) return '';
    if (!errors.length) {
      return `<div class="box">${t`붙여 넣은 글에서 오류를 찾지 못했습니다. 파이썬은 <code>Traceback (most recent call last):</code> 줄부터 오류 이름이 적힌 마지막 줄까지, 자바스크립트는 <code>TypeError: …</code> 같은 오류 이름부터 <code>at …</code> 줄들까지 함께 넣어 주세요.`}</div>`;
    }
    const at = errors[picked];
    const own = at.frames.filter(f => f.path);
    const inside = own.length && at.frames[at.frames.length - 1].path;
    return `
      <div class="sec-title">${t`오류 (${errors.length}가지, 최근 것부터)`}</div>
      <div>${errors.map((e, i) => `
        <button type="button" class="card error${i === picked ? ' picked' : ''}" data-error="${i}" aria-pressed="${i === picked}"><b>${esc(e.type)}</b> ${e.count > 1 ? `<span class="tag fail">${t`${e.count}번`}</span>` : ''}<div class="muted">${esc(e.message || t`메시지 없음`)}</div></button>`).join('')}</div>
      <div class="sec-title">${t`지나온 단계`}</div>
      <div class="frames">${framesHtml(at.frames, 'error', true)}</div>
      ${!own.length ? `<div class="box muted">${t`이 오류가 지나온 곳에 이 저장소의 코드가 없습니다.`}</div>`
        : `${inside ? '' : `<div class="muted">${t`오류는 외부 코드 안에서 났습니다. 표시한 곳이 이 저장소에서 마지막으로 지나간 단계입니다.`}</div>`}${map.fileHistory(own[own.length - 1].path)}`}`;
  }

  function runHtml() {
    const { nodes } = map.flow();
    const known = Object.entries(nodes).filter(([, n]) => recorded(n.path));
    const ran = known.filter(([id]) => run.runs[id]);
    const web = isWeb();
    const weight = web ? 'calls' : 'seconds';
    const top = [...ran].sort((a, b) => run.runs[b[0]][weight] - run.runs[a[0]][weight]).slice(0, 8);
    const head = map.repo().last_commit_hash || '';
    const other = run.commit && head && !run.commit.startsWith(head);
    return `
      <div class="box"><b>${t`실행 기록`}</b> · <code>${esc(run.command)}</code>
        <div class="muted" style="margin-top:4px;">${web ? t`${esc(run.started_at)} · ${time(run.seconds)} 동안 · ${esc(run.browser)}<br>맵의 화면 쪽 함수 ${known.length}개 가운데 ${ran.length}개가 실행됐습니다. 흐린 상자는 실행되지 않은 단계입니다. 상자의 횟수는 그 함수가 실행된 전체 횟수입니다.`
          : t`${esc(run.started_at)} · ${time(run.seconds)} 동안 · 파이썬 ${esc(run.python)}<br>맵의 파이썬 함수 ${known.length}개 가운데 ${ran.length}개를 지나갔습니다. 흐린 상자는 지나가지 않은 단계이고, 상자 아래 막대는 전체 시간에서 차지한 몫입니다.`}</div></div>
      ${other ? `<div class="box" style="color:var(--warn-text);">${t`기록한 코드(${esc(run.commit.slice(0, 7))})와 맵의 코드(${esc(head)})가 다른 커밋입니다. 이름이 바뀐 함수는 맞지 않을 수 있습니다.`}</div>` : ''}
      ${run.ended ? '' : `<div class="box" style="color:var(--warn-text);">${t`프로그램이 끝나기 전에 저장된 기록입니다. 마지막 몇 초가 빠졌을 수 있습니다.`}</div>`}
      ${errorsHtml()}
      ${run.active.length ? `<div class="sec-title">${t`저장할 때 있던 자리`}</div>
        <div>${run.active.map((a, i) => `<details class="box"><summary>${esc(a.thread)} · <b>${esc(frameTitle(a.frames[a.frames.length - 1]))}</b></summary><div class="frames">${framesHtml(a.frames, `active${i}`, false)}</div></details>`).join('')}</div>` : ''}
      <div class="sec-title">${web ? t`많이 실행된 단계` : t`오래 걸린 단계`}</div>
      <div>${top.map(([id, n]) => `<button type="button" class="card" data-find="${esc(id)}"><b>${esc(n.title || n.name)}</b> <span class="tag ran">${web ? times(run.runs[id].calls) : time(run.runs[id].seconds)}</span><div class="muted">${esc(n.name)}${web ? '' : ` · ${times(run.runs[id].calls)}`}</div></button>`).join('')
        || `<div class="box muted">${web ? t`맵의 단계를 지나간 기록이 없습니다. 이 저장소의 화면을 연 것인지, 배포용으로 묶은 화면이면 소스맵이 있는지 확인해 주세요.` : t`맵의 단계를 지나간 기록이 없습니다. 실행한 파일이 이 저장소의 것인지 확인해 주세요.`}</div>`}</div>
      ${foundHtml()}
      ${run.extra_count ? `<div class="sec-title">${t`맵에 없지만 실행된 함수 (${run.extra_count}개)`}</div>
        <div class="muted">${web ? t`실행할 때 이름으로 찾아 부르거나 다른 함수 안에서 잠깐 쓰는 함수입니다. 코드만 읽어서는 찾지 못했습니다.` : t`데코레이터가 만든 함수, 파일을 읽어 들일 때 도는 함수, 누가 불렀는지 기록에 없는 함수(다른 스레드에서 시작한 것 등)라 맵에 잇지 않았습니다.`}</div>
        <div class="frames">${run.extra.slice(0, 15).map(e => `<div class="frame"><div class="card"><b>${esc(e.name)}</b> <span class="tag ran">${times(e.calls)}</span><div class="muted">${esc(e.path)}:${e.line}${web ? '' : ` · ${time(e.seconds)}`}</div></div>${map.files.editorButton({ path: e.path, name: e.name, line: e.line }, 'VS Code')}</div>`).join('')}</div>` : ''}`;
  }

  // 코드만 읽어서는 못 찾아, 기록을 보고 맵에 이은 단계들
  const foundSteps = () => Object.entries(run.found.steps).flatMap(([from, steps]) => steps.map(s => [from, s.to]));
  function foundHtml() {
    const { nodes, entries } = map.flow();
    const list = foundSteps();
    if (!list.length) return '';
    const title = (id) => nodes[id] ? nodes[id].title || nodes[id].name : (e => e.title || e.name)(entries.find(e => e.source === id));
    return `<div class="sec-title">${t`실행 기록에서 찾아 이은 단계 (${list.length}개)`}</div>
      <div class="muted">${t`코드에는 이름이 바로 적혀 있지 않아 지도에 빠져 있던 단계입니다. 표시를 지우면 함께 사라집니다.`}</div>
      <div>${list.slice(0, 30).map(([from, to], i) => `<button type="button" class="card" data-found="${i}"><b>${esc(title(to))}</b> <span class="tag ran">${times(run.edges[from]?.[to] || 0)}</span><div class="muted">${esc(nodes[to].name)} · ${t`부른 곳: ${esc(title(from))}`}</div></button>`).join('')}</div>
      ${list.length > 30 ? `<div class="muted">${t`외 ${list.length - 30}개`}</div>` : ''}`;
  }

  // 가운데 저장소를 골랐을 때 맨 위에 나오는 것
  function panelHtml() {
    if (!run && !errors) return '';
    return `<div style="display:flex; justify-content:space-between; align-items:center;"><h2 style="font-size:1rem; color:var(--accent);">${t`디버깅`}</h2><button type="button" data-clear>${t`표시 지우기`}</button></div>${run ? runHtml() : errorsHtml()}`;
  }

  // 상자를 골랐을 때 그 단계의 기록
  function itemHtml(item) {
    const back = run || errors ? `<button type="button" data-goto="">${t`← 디버깅 결과로`}</button>` : '';
    if (!run || !item.node) return back;
    const { passed, calls, total, unknown, elsewhere } = passedAt(item);
    if (!recorded(item.node.path)) return `${back}<div class="box muted">${isWeb() ? t`브라우저 화면의 기록입니다. 서버에서 도는 이 단계는 들어 있지 않습니다.` : t`파이썬 프로그램의 기록입니다. 자바스크립트인 이 단계는 들어 있지 않습니다.`}</div>`;
    if (isWeb()) {
      const own = unknown ? t`이 클래스는 만들 때 도는 코드가 저장소에 없어 기록되지 않습니다.`
        : passed ? t`이 함수는 모두 <b>${times(calls)}</b> 실행됐습니다.`
          : elsewhere ? t`이 길로는 지나가지 않았고, 다른 곳에서만 불렀습니다.` : t`이번에 화면을 쓰는 동안 실행되지 않았습니다.`;
      return `${back}<div class="box"><b>${t`실행 기록`}</b><div>${own}</div></div>`;
    }
    const text = unknown ? t`이 클래스는 만들 때 도는 코드가 저장소에 없어 기록되지 않습니다.`
      : passed ? t`이 길로 <b>${times(calls)}</b> 지나갔습니다.`
        : elsewhere ? t`이 길로는 지나가지 않았고, 다른 곳에서만 불렀습니다.` : t`이번 실행에서 지나가지 않았습니다.`;
    const e = total && total.error;
    return `${back}<div class="box"><b>${t`실행 기록`}</b><div>${text}</div>${total ? `
      <div class="muted" style="margin-top:4px;">${t`모두 ${times(total.calls)} · 합계 ${time(total.seconds)} · 평균 ${time(total.seconds / Math.max(1, total.calls))} · 가장 긴 한 번`} ${time(total.longest)}</div>
      ${total.errors ? `<div style="margin-top:4px; color:var(--danger-text);">${t`오류로 빠져나감`} ${times(total.errors)}${e && e.type ? ` · ${t`마지막:`} ${esc(e.type)} ${esc(e.message)}` : ''}${e && e.line ? ` ${t`(${e.line}줄)`}` : ''}</div>` : ''}` : ''}</div>`;
  }

  function onInspectorClick(e) {
    const el = e.target.closest('[data-error], [data-frame], [data-found], [data-clear]');
    if (!el) return false;
    const { error, frame, found } = el.dataset;
    if (found) map.goToStep(...foundSteps()[Number(found)], (item) => passedAt(item).passed);
    else if (error !== undefined) pickError(Number(error));
    else if (frame) {
      const [name, i] = frame.split(':');
      const frames = name === 'error' ? errors[picked].frames : run.active[Number(name.slice(6))].frames;
      const keys = map.route(frames.slice(0, Number(i) + 1));
      if (keys.length) map.reveal(keys, true);
    } else clear();
    return true;
  }

  function pickError(i) {
    picked = i;
    routeKeys = map.route(errors[i].frames);
    map.changed();
    if (routeKeys.length) map.reveal(routeKeys);
  }

  // ── 팝업 ──
  const WEB_COMMAND = 'python vibe_record_web.py http://localhost:5173';
  function commandText() {
    const { entries } = map.flow();
    const entry = entries.find(x => x.kind === 'script' && isPython(x.path)) || { path: t`실행할파일.py` };
    return `python vibe_record.py ${entry.path}`;
  }

  function openDialog(tab = 'log') {
    const dialog = openAppDialog(t`디버깅`, `
      <div class="debug-tabs">
        <button type="button" data-tab="log">${t`오류 로그`}</button>
        <button type="button" data-tab="run">${t`실행 기록`}</button>
      </div>
      <div data-pane="log">
        <p>${t`오류가 난 로그를 붙여 넣으면 지나온 단계와 터진 곳을 맵에 표시합니다. 장비에서 가져온 로그도 됩니다. 로그는 저장하지 않습니다.`}</p>
        <textarea rows="11" aria-label="${t`오류 로그`}" spellcheck="false" placeholder="Traceback (most recent call last):&#10;  File &quot;...&quot;, line 12, in ...&#10;...&#10;&#10;TypeError: ...&#10;    at ... (app.js:12:5)&#10;..."></textarea>
        <div class="confirm-buttons"><button type="button" data-file="log">${t`로그 파일 고르기`}</button><button type="button" class="main" data-show>${t`맵에 표시`}</button></div>
      </div>
      <div data-pane="run">
        <div class="debug-tabs sub">
          <button type="button" data-kind="python">${t`파이썬 프로그램`}</button>
          <button type="button" data-kind="web">${t`브라우저 화면`}</button>
        </div>
        <div data-guide="web">
          <p>${t`새로 뜬 브라우저 창에서 화면을 쓰면, 그동안 실행된 자바스크립트 · 타입스크립트 함수와 횟수 · 오류가 맵에 표시됩니다.`}</p>
          <ol>
            <li>${t`기록 도구를 받습니다. 파일 하나뿐이고, 크롬 · 엣지 · 크로미엄 · 브레이브 중 하나가 있으면 됩니다.`} <a href="/api/tools/vibe_record_web.py" download>${t`vibe_record_web.py 받기`}</a></li>
            <li>${t`화면을 켠 뒤, 아래 주소를 그 화면의 주소로 바꿔 실행합니다.`}
              <div class="command"><code>${WEB_COMMAND}</code><button type="button" data-copy="web">${t`복사`}</button></div></li>
            <li>${t`새로 뜬 창에서 기록할 동작을 합니다. 창을 닫거나 Ctrl+C로 멈추면 <code>vibe_run_….json</code>이 생깁니다. 그 파일을 아래에서 고릅니다.`}</li>
          </ol>
          <div class="box">${t`평소 쓰는 브라우저와 따로 뜨는 빈 창이라 로그인은 새로 해야 합니다. 걸린 시간은 기록하지 않습니다.`}<br>${t`Streamlit처럼 파이썬으로 만드는 화면은 하는 일이 파이썬 코드에 있으니 <b>파이썬 프로그램</b>으로 기록하세요.`}</div>
        </div>
        <div data-guide="python">
        <p>${t`파이썬 프로그램을 기록 도구와 함께 실행하면, 실제로 지나간 단계와 횟수 · 걸린 시간 · 오류가 맵에 표시됩니다. 코드만 읽어서는 찾지 못한 함수도 맵에 이어 그립니다.`}</p>
        <ol>
          <li>${t`기록 도구를 받아 저장소 폴더에 둡니다. 파일 하나뿐이고 설치할 것은 없습니다.`} <a href="/api/tools/vibe_record.py" download>${t`vibe_record.py 받기`}</a></li>
          <li>${t`평소 실행하던 명령에서 <code>python</code> 뒤에 <code>vibe_record.py</code>만 끼워 실행합니다.`}
            <div class="command"><code>${esc(commandText())}</code><button type="button" data-copy="python">${t`복사`}</button></div>
            <div class="muted" style="margin-top:6px;">${t`<code>streamlit run 파일.py</code>로 켜는 화면은 <code>python vibe_record.py -m streamlit run 파일.py</code>로 실행합니다.`}</div></li>
          <li>${t`끝나거나 Ctrl+C로 멈추면 <code>vibe_run_….json</code>이 생깁니다. 그 파일을 아래에서 고릅니다.`}</li>
        </ol>
        <div class="box" style="color:var(--warn-text);">${t`기록하는 동안 프로그램이 느려집니다. 파이썬 3.11까지는 수십 배 느려질 수도 있으니, 로봇이 실제로 움직이는 중에는 쓰지 말고 녹화 재생처럼 안전한 상황에서 쓰세요.`}</div>
        </div>
        <div class="confirm-buttons"><button type="button" class="main" data-file="run">${t`기록 파일 고르기`}</button></div>
      </div>
      <input type="file" hidden />`, true);
    const q = (s) => dialog.querySelector(s);
    const showTab = (name) => {
      dialog.querySelectorAll('[data-tab]').forEach(b => { b.classList.toggle('active', b.dataset.tab === name); b.setAttribute('aria-pressed', b.dataset.tab === name); });
      dialog.querySelectorAll('[data-pane]').forEach(p => { p.hidden = p.dataset.pane !== name; });
    };
    showTab(tab);
    slideChoice(q('.debug-tabs'), 'debugTab');
    q('.debug-tabs').addEventListener('click', (e) => { const b = e.target.closest('[data-tab]'); if (b) showTab(b.dataset.tab); });

    const show = async (source) => {
      await apply(source);
      keep(source);
      dialog.close();
      map.changed(true);
      if (run) map.openPassed(item => passedAt(item).passed);
      if (routeKeys.length) map.reveal(routeKeys);
    };
    onClick(q('[data-show]'), async () => {
      const text = q('textarea').value;
      if (!text.trim()) {
        q('textarea').focus();
        return showToast(t`오류 로그를 붙여 넣어 주세요.`, 'warn');
      }
      await show({ kind: 'log', text });
    });
    dialog.querySelectorAll('[data-copy]').forEach(b => b.addEventListener('click', () => copyText(b.dataset.copy === 'web' ? WEB_COMMAND : commandText())));

    const showKind = (kind) => {
      dialog.querySelectorAll('[data-kind]').forEach(b => { b.classList.toggle('active', b.dataset.kind === kind); b.setAttribute('aria-pressed', b.dataset.kind === kind); });
      dialog.querySelectorAll('[data-guide]').forEach(p => { p.hidden = p.dataset.guide !== kind; });
    };
    const { entries } = map.flow();
    showKind(run ? (isWeb() ? 'web' : 'python') : !entries.length || entries.some(x => isPython(x.path)) ? 'python' : 'web');
    dialog.querySelectorAll('[data-kind]').forEach(b => b.addEventListener('click', () => showKind(b.dataset.kind)));

    const picker = q('input[type="file"]');
    let wanted = 'log';
    dialog.querySelectorAll('[data-file]').forEach(b => b.addEventListener('click', () => {
      wanted = b.dataset.file;
      picker.accept = wanted === 'run' ? '.json' : '';
      picker.value = '';
      picker.click();
    }));
    picker.addEventListener('change', async () => {
      const file = picker.files[0];
      if (!file) return;
      try {
        if (wanted === 'log') await show({ kind: 'log', text: await file.slice(Math.max(0, file.size - LOG_LIMIT)).text() });
        else {
          let data;
          try { data = JSON.parse(await file.text()); } catch (_) { throw new Error(t`기록 파일이 아닙니다. vibe_run_ 으로 시작하는 .json 파일을 골라 주세요.`); }
          await show({ kind: 'run', data });
        }
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  return {
    load, boxMark, panelHtml, itemHtml, openDialog, onInspectorClick,
    isOn: () => Boolean(run || errors),
    reset: () => { repoId = null; run = errors = null; routeKeys = []; },
  };
}
