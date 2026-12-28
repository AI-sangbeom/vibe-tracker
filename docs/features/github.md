# GitHub 연동

GitHub 이슈 수집, PR 검토, 댓글, 이슈 등록과 수정, 이슈 종료. 기능마다 무엇을 하는지, 기본값, 설정 키, 확인 방법, 관련 코드를 정리했습니다 (main 기준).

[← 기능 문서 목차](README.md)

| 기능 | 분류 | 사용 여부 | 기본값 |
|---|---|---|---|
| [GitHub 이슈 가져오기](#github-이슈-가져오기) | 연동 | GitHub 저장소에서 사용 | 이슈 기록 라벨, 페이지당 100건씩 최대 10페이지 |
| [Pull Request 상세 보기](#pull-request-상세-보기) | 화면 | GitHub 저장소에서 사용 | 열린 PR부터 표시, 목록 최대 300건 |
| [PR과 이슈 연결](#pr과-이슈-연결) | 분석 | GitHub 저장소에서 사용 | 열린 PR에만 공통 파일 근거 적용 |
| [이슈와 PR 댓글](#이슈와-pr-댓글) | 화면 | 조회는 GitHub 연결 시, 작성은 서버 PC의 localhost에서 토큰 필요 | 한 번에 50건씩 조회 |
| [GitHub 이슈 등록](#github-이슈-등록) | 화면 | 서버 PC의 localhost에서 토큰 필요 | 등록할 내용 확인 후 만들기, 상태는 발생 |
| [GitHub 이슈 수정](#github-이슈-수정) | 화면 | 서버 PC의 localhost에서 토큰 필요 | 변경 내용 확인 후 올리기 |
| [커밋으로 GitHub 이슈 종료](#커밋으로-github-이슈-종료) | 자동화 | 이 저장소의 GitHub Actions에서 실행 | main 브랜치 Push 또는 수동 실행 |

## GitHub 이슈 가져오기

> GitHub 이슈를 저장소의 이슈 번호에 맞춰 작업 상세에 표시

- **분류**: 연동
- **사용 여부**: GitHub 저장소에서 사용
- **기본값**: 이슈 기록 라벨, 페이지당 100건씩 최대 10페이지

### 개요

- 열림과 닫힘 상태를 모두 조회합니다. 제목이 `[ISS-번호]`로 시작하거나 본문에 이슈 번호 표식이 있는 항목을 읽고 PR은 제외합니다.

### 설정

- 저장소에 등록한 토큰을 먼저 사용합니다. 등록한 토큰이 없으면 `GITHUB_TOKEN`을 사용합니다.

### 알아 둘 점

- 앱의 `ISS-번호`와 GitHub가 부여한 이슈 번호는 다를 수 있습니다.

### 관련 코드 · 문서

- `tracker/github_issues.py`, `tracker/github_client.py`, `tracker/git_analyzer.py`, `tracker/repo_sync.py`

## Pull Request 상세 보기

> PR의 설명, 리뷰 상태, 커밋, 파일별 변경 내용 확인

- **분류**: 화면
- **사용 여부**: GitHub 저장소에서 사용
- **기본값**: 열린 PR부터 표시, 목록 최대 300건

### 개요

- Pull Request 탭에서 열림, 머지됨, 닫힘, 전체 중 하나를 고르고 PR을 선택합니다.

### 동작

- 작성자, 소스 브랜치와 대상 브랜치, 변경 줄 수를 표시합니다. 리뷰어별로 승인이나 변경 요청 상태를 모아 보여 줍니다.
- 처음에는 PR에서 바뀐 파일을 모두 보여 줍니다. 커밋을 누르면 그 커밋의 변경만 보이고, 같은 커밋을 다시 누르거나 `전체 변경 보기`를 누르면 모두 보기로 돌아갑니다.

### 알아 둘 점

- GitHub에서 받은 파일별 패치는 최대 30,000자까지 표시합니다. 승인과 머지는 GitHub에서 진행합니다.

### 관련 코드 · 문서

- `static/index.html`, `tracker/github_client.py`, `tracker/routes.py`

## PR과 이슈 연결

> PR에서 언급하거나 함께 수정한 이슈를 지도에서 찾기

- **분류**: 분석
- **사용 여부**: GitHub 저장소에서 사용
- **기본값**: 열린 PR에만 공통 파일 근거 적용

### 개요

- PR 제목, 본문, 브랜치 이름과 커밋 메시지에서 이슈 번호를 찾습니다. 이슈와 연결된 커밋이 PR에 들어 있는지도 확인합니다.

### 동작

- 열린 PR은 이전 이슈에서 수정한 코드와 겹치는 파일도 연결 근거로 삼습니다.

### 확인

- 이슈 연결 마인드 맵에서 PR을 선택하고 연결된 이슈와 근거를 확인합니다.

### 관련 코드 · 문서

- `tracker/pull_links.py`, `tracker/github_client.py`, `static/mindmap.html`

## 이슈와 PR 댓글

> GitHub 이슈와 PR의 일반 대화를 읽고 새 댓글 게시

- **분류**: 화면
- **사용 여부**: 조회는 GitHub 연결 시, 작성은 서버 PC의 localhost에서 토큰 필요
- **기본값**: 한 번에 50건씩 조회

### 개요

- 이슈 상세의 GitHub 댓글 탭이나 PR 설명 아래 댓글 영역을 엽니다. 댓글을 등록하면 작성자와 작성 시각, 본문이 표시됩니다.

### 설정

- 브랜치·Token 설정의 토큰 또는 `GITHUB_TOKEN`에 Issues 또는 Pull requests 쓰기 권한이 필요합니다.

### 알아 둘 점

- 코드 줄에 단 리뷰 댓글은 일반 대화에 포함하지 않습니다. 공백뿐인 댓글은 등록할 수 없습니다.

### 확인

- `tests/test_tracker.py`의 `GitHubActionTest`에서 댓글 요청 형식과 권한 검사를 확인할 수 있습니다.

### 관련 코드 · 문서

- `static/github_actions.js`, `static/index.html`, `tracker/github_actions.py`, `tracker/github_client.py`, `tracker/routes.py`

## GitHub 이슈 등록

> 새 이슈 기록에 적은 내용을 GitHub Issues에 새 이슈로 만들기

- **분류**: 화면
- **사용 여부**: 서버 PC의 localhost에서 토큰 필요
- **기본값**: 등록할 내용 확인 후 만들기, 상태는 발생

### 개요

- 새 이슈 기록에서 제목과 종류를 정하고 GitHub에 등록을 누르면 번호, 라벨, 등록하는 계정과 본문이 나옵니다. 확인 창에서 한 번 더 눌러야 만들어집니다.

### 동작

- 번호를 비우면 GitHub의 모든 이슈와 앱에 있는 이슈를 보고 다음 번호를 정합니다. 확인하는 사이 그 번호가 쓰였으면 만들지 않습니다.
- 본문은 이슈 번호 표식, 기능, 증상부터 경과까지의 절로 만듭니다. 라벨은 `이슈 기록`, `상태: 발생`, 심각도 또는 `기능 추가`, `분야: …`를 답니다.
- 등록한 뒤 저장소를 동기화해 화면에 반영합니다.

### 설정

- 브랜치·Token 설정의 토큰 또는 `GITHUB_TOKEN`에 Issues 쓰기 권한이 필요합니다. 이슈의 등록자는 토큰을 만든 계정입니다.

### 알아 둘 점

- 저장소에 쓰기 권한이 없는 계정으로 만들면 GitHub가 라벨을 뺍니다. 라벨이 없는 이슈는 앱이 읽지 않으므로 화면에서 알려 줍니다.

### 확인

- `tests/test_tracker.py`의 `test_new_issue_is_created_after_review`는 번호, 본문, 라벨과 거절 조건을 검사합니다.

### 관련 코드 · 문서

- `static/github_actions.js`, `static/index.html`, `tracker/github_actions.py`, `tracker/routes.py`

## GitHub 이슈 수정

> 이슈의 제목, 상태, 본문을 앱에서 고쳐 GitHub Issues에 올리기

- **분류**: 화면
- **사용 여부**: 서버 PC의 localhost에서 토큰 필요
- **기본값**: 변경 내용 확인 후 올리기

### 개요

- 이슈 상세의 GitHub 이슈 수정에서 제목, 상태와 증상부터 경과까지의 칸을 고치고 변경 내용 확인을 누르면 바뀐 곳이 나옵니다. GitHub에 올리기를 눌러야 전송됩니다. 코드와 커밋을 올리는 기능은 없습니다.

### 동작

- 본문의 `## 절`마다 칸을 나눕니다. 규칙에 없는 절도 따로 칸이 나오고, 비어 있던 절은 적었을 때만 본문에 넣습니다. 고치지 않은 절은 원문 그대로 둡니다.
- 바뀐 제목, 본문, `상태: …` 라벨만 보냅니다. 상태는 발생, 원인 조사, 해결 중, 확인 필요, 보류 중에서 고릅니다. 이슈 닫기는 커밋의 `Issue: ISS-번호` 줄이 합니다.
- 고치는 사이 GitHub의 이슈가 바뀌었거나 본문의 이슈 번호 표식이 달라지면 올리지 않습니다.
- 올린 뒤 저장소를 동기화해 화면에 반영합니다.

### 설정

- 브랜치·Token 설정의 토큰 또는 `GITHUB_TOKEN`에 Issues 쓰기 권한이 필요합니다. Contents 쓰기 권한은 필요하지 않습니다.

### 확인

- `tests/test_tracker.py`의 `test_issue_edit_sends_only_the_issue`는 보내는 내용과 거절 조건을, `test_code_cannot_be_pushed`는 코드 전송 경로가 없는지 검사합니다.

### 관련 코드 · 문서

- `static/github_actions.js`, `static/index.html`, `tracker/github_actions.py`, `tracker/github_client.py`, `tracker/routes.py`

## 커밋으로 GitHub 이슈 종료

> main에 반영된 커밋의 이슈 번호를 찾아 댓글을 달고 이슈 닫기

- **분류**: 자동화
- **사용 여부**: 이 저장소의 GitHub Actions에서 실행
- **기본값**: main 브랜치 Push 또는 수동 실행

### 개요

- 워크플로가 전체 Git 기록을 받아 `Issue: ISS-번호` 형식의 줄을 찾고 해당 이슈에 커밋 정보를 남깁니다.

### 설정

- 워크플로에는 저장소 내용 읽기와 이슈 쓰기 권한이 지정되어 있습니다.

### 알아 둘 점

- 해당 번호의 이슈가 없으면 도구가 커밋 메시지로 이슈를 만들 수 있습니다.

### 관련 코드 · 문서

- `.github/workflows/issues-github.yml`, `tools/docs/issues.py`, `AGENTS.md`
