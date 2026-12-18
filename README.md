# Vibe Tracker

저장소의 **이슈 · 커밋 · 기능 · PR**을 한 화면에서 보는 웹 앱입니다.

Git 저장소를 등록하면 앱이 주기적으로 받아 와 분석하고, 다음을 보여 줍니다.				

- 저장소의 기능 문서(`docs/features/`)를 기능 맵으로
- 이슈 기록(`docs/issues/ISS-번호.md`)과, 이슈를 닫은 커밋(`Issue: ISS-번호` 줄)을 이슈 연결 맵으로
- 각 이슈에 연결된 GitHub PR

이슈 하나를 골라 커밋 diff와 PR을 볼 수 있고, AI 브리핑도 받을 수 있습니다.

## 화면

| 주소           | 화면                                            |
| -------------- | ----------------------------------------------- |
| `/`          | 기능 마인드 맵 (메인)                           |
| `/mindmap`   | 이슈 연결 마인드 맵                             |
| `/workspace` | 작업 상세: 이슈 · 커밋 diff · PR · AI 브리핑 |

## 설치와 실행

Python 3.8 이상과 `git`이 필요합니다.

```bash
pip install -r requirements.txt

python vibe_tracker_app.py               # 같은 네트워크의 다른 PC에서도 접속 (비밀번호 필요)
python vibe_tracker_app.py --local       # 이 PC에서만 접속
python vibe_tracker_app.py --port 9000   # 포트 바꾸기 (기본 8000)
```

실행하면 터미널에 접속 주소가 나옵니다. 다른 PC에서 접속할 때 쓰는 비밀번호도 함께 나옵니다.

> `uvicorn --reload`로 띄우지 마세요. 동기화가 새 커밋을 받는 순간 서버가 다시 시작되어 동기화가 끊깁니다.
> `.py`를 고쳤으면 직접 다시 실행합니다. `static/`만 고쳤으면 브라우저를 새로고침하면 됩니다.

## 사용법

1. 화면에서 저장소를 등록합니다. 둘 중 하나를 넣습니다.
   - Git 주소 (`https://…` 또는 `git@…`): 앱이 데이터 폴더에 클론합니다.
   - 로컬 폴더 경로 (`.git`이 있는 폴더): 클론하지 않고 그 폴더를 그대로 읽습니다.
2. 비공개 저장소나 PR을 보려면 저장소별 **브랜치 · Token 설정**에 GitHub 토큰을 넣습니다.
   토큰에 Contents · Pull requests 읽기 권한이 있어야 합니다.
3. 저장소는 5분마다 자동으로 동기화됩니다. 화면에서 바로 동기화할 수도 있습니다.
4. 기능 문서가 없는 저장소는 두 가지 방법이 있습니다.
   - AI로 기능 문서 초안을 만듭니다. 초안은 데이터 폴더에 저장되고 저장소에는 쓰지 않습니다.
   - **문서 묶음**을 내려받아 저장소에 넣습니다. 묶음에는 `docs/features/`, `docs/issues/`, `AGENTS.md`, 이슈 도구 `tools/docs/issues.py`, GitHub Actions workflow가 들어 있습니다.
     묶음을 넣은 뒤의 작업 규칙은 묶음 안의 `AGENTS.md`에 있습니다.

## 설정 (환경 변수)

모두 선택입니다.

| 변수                                           | 설명                                                                                                                      |
| ---------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `VIBE_TRACKER_PASSWORD`                      | 다른 PC에서 접속할 때 쓰는 비밀번호. 없으면 데이터 폴더의 `access_password.txt`를 읽고, 그 파일도 없으면 새로 만듭니다. |
| `VIBE_TRACKER_DATA_DIR`                      | 데이터 폴더 위치 (기본 `.vibe_tracker_data/`)                                                                           |
| `GITHUB_TOKEN`                               | 저장소에 토큰이 없을 때 쓰는 GitHub 토큰                                                                                  |
| `GEMINI_API_KEY` · `OPENAI_API_KEY`       | AI 브리핑 · 기능 문서 초안에 쓰는 키. 화면의 AI 설정에서도 넣을 수 있습니다.                                             |
| `VIBE_GEMINI_MODEL` · `VIBE_OPENAI_MODEL` | 쓸 모델 이름 (기본값은 `tracker/ai_client.py`에 있음)                                                                   |

## 보안

- 이 PC(`127.0.0.1`)가 아닌 곳에서 오는 요청에는 비밀번호를 묻습니다 (HTTP Basic, 사용자 이름은 아무거나).
- 토큰과 API 키는 서버 로그 · 오류 메시지 · 화면에 `***`로 가려서 나갑니다.
- 데이터 폴더(`.vibe_tracker_data/`)에는 DB(저장한 토큰 포함) · 비밀번호 · 클론한 저장소가 있습니다. 그래서 `.gitignore`로 커밋에서 뺐습니다. **이 폴더는 공유하지 마세요.**

## 구조

```
vibe_tracker_app.py   앱을 만들고 켜는 일만 함
tracker/              서버 코드 (모듈 목록은 tracker/__init__.py)
  routes.py           HTTP 경로 (화면 · /api)
  repo_sync.py        동기화 · 주기 실행
  git_analyzer.py     저장소 분석, 이슈 연결
  github_client.py    GitHub PR 읽기 (보기 전용)
  ai_client.py        Gemini · OpenAI 호출
  doc_kit.py, kit/    저장소에 넣는 문서 묶음의 틀
  security.py         비밀번호, 토큰 가리기
static/               화면 (HTML · JS · CSS)
tests/                시험
```

## 시험

```bash
python -m unittest discover -s tests
```

## 라이선스

MIT License. Copyright (c) 2026 Sangbeom Lee. 전문은 [LICENSE](LICENSE)에 있습니다.
