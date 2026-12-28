"""경로 · 상수 · 환경 변수."""

from __future__ import annotations

import os
import re
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = APP_DIR / "static"

# 릴리즈할 때 태그와 같게 올립니다. 최신 릴리즈가 이보다 새로우면 화면 위쪽에 알립니다 (update_check.py).
APP_VERSION = "v1.12.0"
APP_REPO = "AI-sangbeom/vibe-tracker"

BASE_DATA_DIR = Path(os.getenv("VIBE_TRACKER_DATA_DIR", "") or APP_DIR / ".vibe_tracker_data")
REPOS_DIR = BASE_DATA_DIR / "repos"
DB_PATH = BASE_DATA_DIR / "tracker.db"
CHOSEN_PASSWORD = ""   # 실행할 때 --pw 로 정한 비밀번호. 파일에 남기지 않습니다.


def generated_docs_dir(repo_id: int) -> Path:
    """저장소에 기능 문서가 없을 때 AI 로 만든 초안을 두는 곳. 안의 구조는 저장소와 같습니다 (docs/features/ …).
    저장소 폴더 밖이라 동기화해도 지워지지 않습니다."""
    return BASE_DATA_DIR / "generated_docs" / str(int(repo_id))


SYNC_INTERVAL_SECONDS = 300
# 분석 결과(snapshot)의 구조나 계산 방법을 바꾸면 올립니다. 값이 다르면 HEAD 가 그대로여도 다시 분석합니다.
SNAPSHOT_VERSION = 15
# 분석할 때 읽는 최근 커밋 수
LOG_LIMIT = 400

DONE_STATUSES = ("closed", "done", "완료", "resolved", "취소")  # static/common.js 의 DONE_STATUSES 와 같게
ISSUE_ID_PATTERN = re.compile(r"\b(ISS-\d+)\b", re.IGNORECASE)
ISSUE_TRAILER_PATTERN = re.compile(r"^Issue:\s*(ISS-\d+)\s*$", re.IGNORECASE | re.MULTILINE)
COMMIT_HASH_PATTERN = re.compile(r"\b[0-9a-f]{7,40}\b")

ENV_GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
ENV_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
ENV_OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
ENV_CLAUDE_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
