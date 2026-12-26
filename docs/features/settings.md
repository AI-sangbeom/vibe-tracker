# 앱 실행과 설정

서버 실행, 접속 범위, 데이터 보관, AI 설정, 언어와 테마, 앱 업데이트. 기능마다 무엇을 하는지, 기본값, 설정 키, 확인 방법, 관련 코드를 정리했습니다 (main 기준).

[← 기능 문서 목차](README.md)

| 기능 | 분류 | 사용 여부 | 기본값 |
|---|---|---|---|
| [서버 실행과 관리](#서버-실행과-관리) | 명령줄 도구 | 사용 중 | 직접 실행 명령은 python vibe_tracker_app.py |
| [접속 범위와 비밀번호](#접속-범위와-비밀번호) | 실행 설정 | 사용 중 | 127.0.0.1의 8000번 포트, 비밀번호 없음 |
| [데이터 저장 위치](#데이터-저장-위치) | 환경 설정 | 사용 중 | 앱 폴더 아래 .vibe_tracker_data |
| [AI 제공자와 키 설정](#ai-제공자와-키-설정) | 설정 | 외부 AI 사용 시 설정 | 자동 선택, Gemini → OpenAI → Claude 순서 |
| [화면 언어와 테마](#화면-언어와-테마) | 화면 설정 | 사용 중 | 한국어, linear 테마 |
| [앱 업데이트](#앱-업데이트) | 화면 | 설치는 서버 PC에서 Git과 재시작 가능한 서버가 있을 때 사용 | 새 버전이 있으면 알림, 설치는 사용자 확인 후 실행 |

## 서버 실행과 관리

> 서버를 시작하고 명령줄에서 재시작, 종료, 로그 확인

- **분류**: 명령줄 도구
- **사용 여부**: 사용 중
- **기본값**: 직접 실행 명령은 python vibe_tracker_app.py

### 개요

- Python으로 서버를 직접 실행할 수 있습니다. Linux와 macOS에서는 `python install.py`로 필요한 패키지를 설치하고 zsh 또는 bash에 `vibetracker` 명령을 등록할 수 있습니다.

### 동작

- `vibetracker`는 서버를 백그라운드에서 시작하고 브라우저를 엽니다. `vibetracker restart`는 새 옵션을 주지 않으면 이전 실행 옵션을 사용합니다.
- `vibetracker stop`으로 종료하고 `vibetracker log`로 로그를 확인합니다.

### 관련 코드 · 문서

- `vibe_tracker_app.py`, `install.py`, `vibetracker.sh`, `requirements.txt`

## 접속 범위와 비밀번호

> 현재 PC에서만 사용할지 같은 네트워크의 다른 PC에도 열지 선택

- **분류**: 실행 설정
- **사용 여부**: 사용 중
- **기본값**: 127.0.0.1의 8000번 포트, 비밀번호 없음

### 개요

- 포트 옵션 없이 시작하면 현재 PC에서만 접속할 수 있습니다. `--port`를 지정하면 다른 PC에서도 접근할 수 있도록 모든 인터페이스에서 요청을 받습니다.

### 설정

- `--local`을 함께 지정하면 포트를 바꿔도 현재 PC에서만 열립니다.
- `--pw`는 서버 실행 중 다른 PC의 요청에 사용할 비밀번호를 설정합니다.

### 알아 둘 점

- `--port`만 지정하면 다른 PC에서도 비밀번호 없이 접속할 수 있습니다.

### 관련 코드 · 문서

- `vibe_tracker_app.py`, `tracker/security.py`, `tracker/config.py`

## 데이터 저장 위치

> 저장소 목록, 분석 결과, 메모와 복제본을 보관할 폴더 지정

- **분류**: 환경 설정
- **사용 여부**: 사용 중
- **기본값**: 앱 폴더 아래 .vibe_tracker_data

### 개요

- 데이터 폴더 안의 `tracker.db`에 저장소 정보와 이슈 메모를 보관합니다. 관리 복제본은 `repos`에, 생성한 문서 초안은 `generated_docs`에 둡니다.

### 설정

- `VIBE_TRACKER_DATA_DIR`로 앱 데이터 폴더를 지정합니다.

### 알아 둘 점

- 데이터베이스에 저장소 토큰과 AI 키가 포함될 수 있으므로 공유할 때 데이터 폴더를 제외합니다.

### 관련 코드 · 문서

- `tracker/config.py`, `tracker/database.py`, `tracker/security.py`, `.gitignore`

## AI 제공자와 키 설정

> 브리핑과 기능 문서 생성에 사용할 AI 서비스 선택

- **분류**: 설정
- **사용 여부**: 외부 AI 사용 시 설정
- **기본값**: 자동 선택, Gemini → OpenAI → Claude 순서

### 개요

- 자동 모드는 키가 있는 제공자를 순서대로 시도합니다. 한 제공자를 지정하면 해당 제공자의 키만 사용합니다.

### 설정

- 저장한 키가 없으면 `GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`를 각각 확인합니다.
- `VIBE_GEMINI_MODEL`로 Gemini 모델을 지정합니다. 기본값은 `gemini-3.8-flash`입니다.
- `VIBE_OPENAI_MODEL`로 OpenAI 모델을 지정합니다. 기본값은 `gpt-6-luna`입니다.
- `VIBE_CLAUDE_MODEL`로 Claude 모델을 지정합니다. 기본값은 `claude-opus-5-5`입니다.

### 동작

- 설정에서 비워 둔 입력란은 기존 키를 유지합니다. 저장된 키 비우기를 누르면 앱에 저장한 키를 지웁니다.

### 관련 코드 · 문서

- `static/app_dialogs.js`, `tracker/ai_client.py`, `tracker/config.py`, `tracker/database.py`, `tracker/routes.py`

## 화면 언어와 테마

> 브라우저별로 한국어 또는 영어와 화면 색상 선택

- **분류**: 화면 설정
- **사용 여부**: 사용 중
- **기본값**: 한국어, linear 테마

### 개요

- 화면 언어와 테마는 브라우저의 로컬 저장소에 기억합니다. 저장한 값이 없거나 지원하지 않는 값이면 기본 설정을 사용합니다.

### 설정

- `vibe_tracker_lang`은 `ko`, `en`을 지원합니다. `vibe_tracker_style`은 `linear`, `github`, `sentry`, `light` 중 하나입니다.

### 확인

- `tests/test_i18n.py`에서 영어 번역 누락과 표시 값의 일치 여부를 검사합니다.

### 관련 코드 · 문서

- `static/theme.js`, `static/common.css`, `static/i18n.js`, `static/lang_en.js`, `static/topbar.js`

## 앱 업데이트

> 새 릴리즈 알림을 확인하고 현재 PC에서 업데이트 설치

- **분류**: 화면
- **사용 여부**: 설치는 서버 PC에서 Git과 재시작 가능한 서버가 있을 때 사용
- **기본값**: 새 버전이 있으면 알림, 설치는 사용자 확인 후 실행

### 개요

- GitHub의 최신 릴리즈 태그와 앱 버전을 비교합니다. 새 버전이 있으면 릴리즈 노트를 확인할 수 있습니다.

### 동작

- 같은 날 성공한 조회 결과를 재사용합니다. 설치를 요청하면 화면에서 확인한 버전이 최신 버전인지 다시 확인합니다.
- 새 버전 준비와 실행 검사를 마친 뒤 앱을 갱신하고 서버를 다시 시작합니다.

### 확인

- `tests/test_tracker.py`의 `UpdateCheckTest`와 `AppUpdateTest`에서 버전 비교와 설치 조건을 확인할 수 있습니다.

### 관련 코드 · 문서

- `tracker/update_check.py`, `tracker/app_update.py`, `tracker/config.py`, `tracker/routes.py`, `static/app_dialogs.js`, `static/topbar.js`
