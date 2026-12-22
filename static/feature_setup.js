/* 기능 문서가 없는 저장소에서 문서를 만드는 흐름: 안내 → 선택 팝업(자동 생성 · 메뉴얼 가이드) → 만드는 중 → 지도 */

// naviEYE 의 docs/features 문서와 같은 형식 (자동 생성은 tracker/doc_kit.py 가 같은 모양으로 만듭니다).
const FEATURE_DOC_EXAMPLE = t`# 로그인 · 계정

이메일 로그인, 비밀번호 찾기. 기능마다 무엇을 하는지, 기본값, 설정 키, 확인 방법, 관련 코드를 정리했습니다 (main 기준).

[← 기능 문서 목차](README.md)

| 기능 | 분류 | 사용 여부 | 기본값 |
|---|---|---|---|

## 이메일 로그인

> 이메일과 비밀번호로 로그인하고, 다음에 열 때도 로그인 상태를 유지

- **분류**: 화면
- **사용 여부**: 사용 중
- **기본값**: 7일 동안 유지 (session.days: 7)

### 개요

- 로그인하면 세션 쿠키를 만들고, 기간이 지나면 다시 로그인하게 함

### 동작

- 비밀번호를 5번 틀리면 1분 동안 막음

### 설정

- \`session.days\`: 7 — 로그인 상태를 유지하는 날 수

### 확인

- \`tests/test_login.py\`

### 관련 코드 · 문서

- \`app/auth/login.py\`, \`static/login.js\`
`;

const FEATURE_DOC_REQUEST = `${t`이 저장소의 기능 문서를 docs/features/ 에 만들어 줘. 형식은 아래 예시와 똑같이 맞춰 줘 (도구가 읽는 형식이야).

1. 분야마다 파일 하나: docs/features/<영어 소문자 이름>.md, 분야는 2~8개. '#' 은 분야, '##' 는 쓰는 사람이 구분하는 기능 하나.
2. 코드와 설정 파일을 직접 읽고 확인한 것만 적어. 모르는 값은 짐작하지 말고 '-' 로 둬.
3. 기능마다 '> 한 줄 요약', 분류 · 사용 여부 · 기본값 세 줄, '### 개요', '### 관련 코드 · 문서' 는 꼭 넣고,
   '### 동작' · '### 설정' · '### 확인' · '### 알아 둘 점' 은 적을 것이 있을 때만 넣어.
4. '관련 코드 · 문서' 에는 실제로 있는 파일만, 저장소 맨 위 기준 경로를 백틱 안에 적어.
5. docs/features/README.md 의 '| 분야 | 다루는 기능 | 기능 수 |' 표에 분야마다 한 줄: | [분야](파일.md) | 다루는 기능 | 0 |
6. 요약표 줄 · 기능 수는 손으로 채우지 말고, 다 쓴 뒤 \`python tools/docs/issues.py index\` 를 돌려 채워.
   \`python tools/docs/issues.py index --check\` 가 오류 없이 끝나면 완료야.

예시 (docs/features/account.md):

\`\`\`markdown`}
${FEATURE_DOC_EXAMPLE}\`\`\`
`;

/* card: 지도 자리에 띄울 상자. onStart() 는 만들기를 시작할 때 지도를 비우고, open(id) 는 그 저장소를 다시 읽어 그립니다. */
function createFeatureSetup({ card, onStart, open }) {
  let shownId = null;   // 상자나 팝업이 다루는 저장소
  let watch = null;     // 만드는 중인 저장소를 지켜보는 동안에만 있습니다.

  function hide() {
    shownId = null;
    watch = null;
    card.hidden = true;
    card.innerHTML = '';
  }

  function showStart(target, error = '') {
    shownId = target.id;
    watch = null;
    card.hidden = false;
    card.innerHTML = `
      <h2>${error ? t`기능 문서를 만들지 못했습니다` : t`아직 기능 문서가 없습니다`}</h2>
      <p>${error
        ? `<span class="setup-error" role="alert">${esc(error)}</span>`
        : t`이 저장소의 기능 문서를 만들면 기능 맵이 그려지고, 이슈를 기능별로 모아 볼 수 있습니다.`}</p>
      <button class="primary" type="button">${error ? t`다시 만들기` : t`생성하기`}</button>`;
    card.querySelector('button').addEventListener('click', () => openChoice(target));
  }

  function showProgress(target, status) {
    shownId = target.id;
    const branches = [[44, 24], [44, 75], [44, 126], [256, 24], [256, 75], [256, 126]];
    card.hidden = false;
    card.innerHTML = `
      <svg class="growing" viewBox="0 0 300 150" aria-hidden="true">
        ${branches.map(([x, y], i) => `
          <path pathLength="1" style="animation-delay:${i * 0.12}s" d="M 150 75 C ${(150 + x) / 2} 75, ${(150 + x) / 2} ${y}, ${x} ${y}" />
          <rect x="${x - 34}" y="${y - 11}" width="68" height="22" rx="6" style="animation-delay:${i * 0.12}s" />`).join('')}
        <rect class="core" x="112" y="59" width="76" height="32" rx="16" />
      </svg>
      <h2>${t`자동 생성 중`}</h2>
      <p><span id="setupStage" role="status"></span> · <span id="setupSeconds"></span></p>
      <div class="setup-bar"></div>
      <p>${t`저장소 크기에 따라 몇 분 걸릴 수 있습니다. 다른 화면으로 가도 계속 만들고, 다시 오면 이어서 보입니다.`}</p>`;
    updateProgress(status);
    follow(target);
  }

  function updateProgress(status) {
    const stage = card.querySelector('#setupStage');
    if (stage.textContent !== status.stage) stage.textContent = status.stage;   // 같은 말을 화면 낭독기가 되풀이하지 않게
    card.querySelector('#setupSeconds').textContent = t`${status.seconds}초`;
  }

  function follow(target) {
    const mine = watch = {};
    const tick = async () => {
      if (watch !== mine) return;
      try {
        const status = await api(`/api/repos/${target.id}/feature-docs`);
        if (watch !== mine) return;
        if (status.state === 'running') {
          updateProgress(status);
        } else {
          watch = null;
          await open(target.id);
          if (status.state === 'error') showToast(status.error, 'error');
          else if (status.generated) showToast(t`기능 문서를 만들어 지도를 그렸습니다.`, 'ok');
          return;
        }
      } catch (err) {
        if (watch !== mine) return;
        if (err.status === 404) {   // 만드는 사이 저장소를 지웠음
          hide();
          return showToast(t`저장소가 삭제되어 기능 문서 만들기를 멈췄습니다.`, 'warn');
        }
        card.querySelector('#setupStage').textContent = err.message;
      }
      setTimeout(tick, 1000);
    };
    setTimeout(tick, 800);
  }

  async function generate(target) {
    const status = await api(`/api/repos/${target.id}/feature-docs?lang=${lang}`, { method: 'POST' });
    if (shownId !== target.id) return;   // 그사이 다른 저장소를 골랐음 — 서버에서는 계속 만듭니다.
    onStart();
    showProgress(target, status);
  }

  // ── 팝업: 한 상자 안에서 선택 → 키 입력 · 가이드로 내용만 바꿉니다 ──

  function openChoice(target) {
    shownId = target.id;
    const dialog = document.createElement('dialog');
    dialog.className = 'confirm-dialog setup-dialog';
    dialog.setAttribute('aria-labelledby', 'setupTitle');
    dialog.innerHTML = `
      <div class="setup-head"><h2 id="setupTitle"></h2><button type="button" data-close aria-label="${t`닫기`}">✕</button></div>
      <div class="setup-body"></div>`;
    dialog.querySelector('[data-close]').addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', () => dialog.remove());
    document.body.appendChild(dialog);

    const body = dialog.querySelector('.setup-body');
    const show = (title, html, wide = false) => {
      dialog.querySelector('#setupTitle').textContent = title;
      dialog.classList.toggle('wide', wide);
      body.innerHTML = html;
      dialog.scrollTop = 0;
    };
    const start = async () => {
      await generate(target);
      dialog.close();
    };

    async function showChoice() {
      show(t`기능 문서 만들기`, `<p>${t`확인하는 중...`}</p>`);
      let aiName = '';
      try {
        aiName = (await api(`/api/repos/${target.id}/feature-docs`)).ai_name;
      } catch (err) {
        // 화면만 새것이고 서버는 예전 코드면 이 주소가 없습니다.
        showToast(err.status === 404 ? t`서버를 다시 실행하면 자동 생성을 쓸 수 있습니다.` : err.message, 'warn');
      }
      show(t`기능 문서 만들기`, `
        <div class="setup-choices">
          <button type="button" data-auto>
            <b>${t`자동 생성`}</b>
            <span>${t`AI가 코드를 살펴보고 naviEYE와 같은 형식의 기능 문서를 써서 지도를 그립니다.`}</span>
            <span class="tag${aiName ? '' : ' off'}">${aiName ? t`${esc(aiName)} 사용` : t`AI 키가 필요합니다`}</span>
          </button>
          <button type="button" data-guide>
            <b>${t`메뉴얼 가이드 보기`}</b>
            <span>${t`문서를 직접 쓰거나, 쓰고 있는 AI 코딩 도구에 맡기는 방법을 안내합니다.`}</span>
            <span class="tag">${t`AI 키 없이 가능`}</span>
          </button>
        </div>
        <p class="muted">${t`자동 생성을 누르면 README, 파일 이름, 문서 제목, 설정 파일, 코드의 선언 줄(함수 · 클래스 · 상수)을 ${esc(aiName || t`고른 AI`)}에 보냅니다. 함수 안의 코드, .env 같은 비밀 파일, 키 · 비밀번호가 적힌 줄은 보내지 않습니다.`}${target.hasDraft ? ` ${t`지금 있는 초안은 새로 만든 것으로 바뀝니다.`}` : ''}</p>
        ${aiName ? `<div class="setup-foot"><button type="button" data-key>${t`AI 키 바꾸기`}</button></div>` : ''}`);
      const auto = body.querySelector('[data-auto]');
      if (aiName) {
        onClick(auto, start);
        body.querySelector('[data-key]').addEventListener('click', () => showKey(t`AI 키 바꾸기`));
      } else {
        auto.addEventListener('click', () => showKey(t`자동 생성에는 AI 키가 필요합니다`));
      }
      body.querySelector('[data-guide]').addEventListener('click', showGuide);
      auto.focus();
    }

    function showKey(title) {
      show(title, `
        <p>${t`Gemini, OpenAI, Claude 중 하나의 API 키를 넣으면 바로 만들기 시작합니다. 키는 이 서버에만 저장되고, AI 브리핑에도 함께 쓰입니다.`}</p>
        <form class="setup-key">
          <select aria-label="${t`AI 종류`}"><option value="gemini">Gemini</option><option value="openai">OpenAI</option><option value="claude">Claude</option></select>
          <input type="password" autocomplete="off" placeholder="${t`API 키 붙여넣기`}" aria-label="${t`API 키`}" />
        </form>
        <p class="muted">${t`키 발급:`} <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener" style="color:var(--accent);">Google AI Studio</a> · <a href="https://platform.openai.com/api-keys" target="_blank" rel="noopener" style="color:var(--accent);">OpenAI</a> · <a href="https://platform.claude.com/keys/api-keys" target="_blank" rel="noopener" style="color:var(--accent);">Claude Console</a></p>
        <div class="setup-foot">
          <button type="button" data-guide>${t`키 없이 메뉴얼 가이드 보기`}</button>
          <button type="button" class="primary" data-save>${t`저장하고 자동 생성`}</button>
        </div>`);
      const input = body.querySelector('input');
      const save = body.querySelector('[data-save]');
      onClick(save, async () => {
        const key = input.value.trim();
        if (!key) {
          input.focus();
          return showToast(t`API 키를 입력해 주세요.`, 'warn');
        }
        const provider = body.querySelector('select').value;
        await api('/api/settings/ai', { method: 'PUT', body: { ai_provider: provider, [`${provider}_api_key`]: key } });
        document.dispatchEvent(new Event('ai-settings-changed'));
        await start();
      });
      body.querySelector('form').addEventListener('submit', (e) => { e.preventDefault(); save.click(); });
      body.querySelector('[data-guide]').addEventListener('click', showGuide);
      input.focus();
    }

    function showGuide() {
      show(t`기능 문서 직접 만들기`, `
        <p>${t`naviEYE와 같은 형식으로 기능 문서(<code>docs/features</code>)와 이슈 기록 규칙을 갖춥니다. 이슈는 GitHub Issues에 적습니다.`}</p>
        <ol>
          <li>${t`<b>기본 파일을 받아</b> 저장소 맨 위에서 압축을 풉니다. 작업 규칙(<code>AGENTS.md</code>), 이슈 안내(<code>docs/issues.md</code>), 표를 채우는 도구(<code>tools/docs/issues.py</code>), 닫는 커밋으로 GitHub 이슈를 닫는 Actions가 들어 있고, 저장소에 이미 있는 파일은 그대로 둡니다 (작업 규칙은 원래 글 뒤에 이어 붙임).`}
            <div><a class="btn" href="/api/repos/${target.id}/feature-docs/starter">${t`기본 파일 받기`}</a></div></li>
          <li>${t`<b>AI 코딩 도구에 맡깁니다.</b> Claude Code, Cursor 같은 도구를 이 저장소에서 열고 아래 요청문을 붙여 넣으세요.`}
            <pre>${esc(FEATURE_DOC_REQUEST)}</pre><button type="button" data-copy="request">${t`요청문 복사`}</button>
            <details><summary>${t`직접 쓰려면`}</summary>${t`<code>docs/features/account.md</code>처럼 분야마다 파일을 만들고 아래 형식으로 적은 뒤, <code>README.md</code> 표에 한 줄을 더하고 <code>python tools/docs/issues.py index</code>를 돌립니다.`}
            <pre>${esc(FEATURE_DOC_EXAMPLE)}</pre><button type="button" data-copy="example">${t`예시 복사`}</button></details></li>
          <li>${t`<b>커밋하고 push</b>합니다.`} ${target.is_local_source ? t`이 저장소는 로컬 폴더라 push 하지 않아도 됩니다.` : t`지금 보는 <code>${esc(target.branch || t`기본`)}</code> 브랜치에 올려야 합니다.`}</li>
          <li>${t`<b>GitHub 라벨을 만듭니다.</b> 처음 한 번, <code>AGENTS.md</code> 1절의 '라벨 만들기' 명령을 돌립니다. 라벨이 없으면 이슈를 만들 수 없습니다.`}</li>
          <li>${t`<b>지도 확인</b> — 5분 안에 자동으로 반영됩니다. 바로 보려면 아래 '지금 불러오기'를 누르세요.`}</li>
        </ol>
        <p class="muted">${t`버그는 GitHub Issues에 기록합니다 (형식과 명령은 <code>AGENTS.md</code> 1절). 그 이슈가 이슈 맵과 기능 맵에 나타납니다.`}</p>
        <div class="setup-foot"><button type="button" data-back>${t`뒤로`}</button><button type="button" class="primary" data-sync>${t`지금 불러오기`}</button></div>`, true);
      const texts = { request: FEATURE_DOC_REQUEST, example: FEATURE_DOC_EXAMPLE };
      body.querySelectorAll('[data-copy]').forEach(b => onClick(b, () => copyText(texts[b.dataset.copy])));
      body.querySelector('[data-back]').addEventListener('click', showChoice);
      onClick(body.querySelector('[data-sync]'), async () => {
        await api(`/api/repos/${target.id}/sync`, { method: 'POST' });
        dialog.close();
        await open(target.id);
      });
    }

    dialog.showModal();
    showChoice();
  }

  return { hide, showStart, showProgress, openChoice };
}
