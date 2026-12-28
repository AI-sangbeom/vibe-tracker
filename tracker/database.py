"""SQLite 연결, 표 만들기, 저장소 · AI 설정 읽기."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, Iterator, Optional

from fastapi import HTTPException

from . import config


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    """`with get_db() as conn:` — 끝나면 저장하고, 예외가 나면 되돌리고, 연결은 늘 닫습니다."""
    conn = sqlite3.connect(config.DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def init_db() -> None:
    config.REPOS_DIR.mkdir(parents=True, exist_ok=True)
    # 토큰 · API 키가 들어 있으므로 이 계정만 읽을 수 있게 합니다.
    config.DB_PATH.touch(mode=0o600, exist_ok=True)
    config.DB_PATH.chmod(0o600)
    with get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS repositories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                git_url TEXT NOT NULL UNIQUE,
                branch TEXT DEFAULT '',
                github_token TEXT DEFAULT '',
                local_path TEXT NOT NULL,
                is_local_source INTEGER DEFAULT 0,
                status TEXT DEFAULT 'pending',
                last_commit_hash TEXT DEFAULT '',
                last_synced_at TEXT DEFAULT '',
                error_message TEXT DEFAULT '',
                snapshot_json TEXT DEFAULT '{}'
            )
            """
        )
        conn.execute("""
            CREATE TABLE IF NOT EXISTS experiments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                repo_id INTEGER NOT NULL,
                created TEXT NOT NULL,
                record TEXT NOT NULL
            )
        """)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(repositories)").fetchall()}
        if "is_local_source" not in cols:
            conn.execute("ALTER TABLE repositories ADD COLUMN is_local_source INTEGER DEFAULT 0")
        if "github_token" not in cols:
            conn.execute("ALTER TABLE repositories ADD COLUMN github_token TEXT DEFAULT ''")
        # GitHub 이슈는 HEAD 가 그대로여도 바뀝니다. 화면이 새로 읽을 때를 아는 값과, 읽지 못한 이유.
        # work_dir: 사람이 고치는 내 작업 폴더 (워크플로 맵에서 VS Code 로 열 때)
        for name in ("issues_revision", "issues_error", "work_dir"):
            if name not in cols:
                conn.execute(f"ALTER TABLE repositories ADD COLUMN {name} TEXT DEFAULT ''")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS issue_notes (
                repo_id INTEGER NOT NULL,
                issue_id TEXT NOT NULL,
                title TEXT DEFAULT '',
                status TEXT DEFAULT '',
                feature TEXT DEFAULT '',
                why_summary TEXT DEFAULT '',
                how_summary TEXT DEFAULT '',
                tradeoff_summary TEXT DEFAULT '',
                target_files_json TEXT DEFAULT '[]',
                verified INTEGER DEFAULT 0,
                verified_at TEXT DEFAULT '',
                updated_at TEXT DEFAULT '',
                PRIMARY KEY (repo_id, issue_id)
            )
            """
        )

        # '새 이슈 기록'에 적은 칸들 (issue_docs.RECORD_SECTIONS). 이해 정리만 적은 줄은 비어 있습니다.
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(issue_notes)").fetchall()}
        if "sections_json" not in cols:
            conn.execute("ALTER TABLE issue_notes ADD COLUMN sections_json TEXT DEFAULT ''")
        # 화면에서 직접 골라 이은 커밋의 해시 목록
        if "commits_json" not in cols:
            conn.execute("ALTER TABLE issue_notes ADD COLUMN commits_json TEXT DEFAULT ''")
        # 앱에서 적은 이슈의 종류: bug · feature. 빈 글이면 모름
        if "kind" not in cols:
            conn.execute("ALTER TABLE issue_notes ADD COLUMN kind TEXT DEFAULT ''")

        # 마인드 맵에서 사람이 정한 연결. kind: manual = 직접 연결, hidden = 자동 연결을 끊음
        # (issue_a < issue_b 로 정렬해 한 쌍에 한 줄만 둡니다)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS issue_links (
                repo_id INTEGER NOT NULL,
                issue_a TEXT NOT NULL,
                issue_b TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'manual',
                note TEXT DEFAULT '',
                updated_at TEXT DEFAULT '',
                PRIMARY KEY (repo_id, issue_a, issue_b)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS issue_stars (
                repo_id INTEGER NOT NULL,
                issue_id TEXT NOT NULL,
                PRIMARY KEY (repo_id, issue_id)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                ai_provider TEXT DEFAULT 'auto',
                gemini_api_key TEXT DEFAULT '',
                openai_api_key TEXT DEFAULT '',
                claude_api_key TEXT DEFAULT '',
                updated_at TEXT DEFAULT ''
            )
            """
        )
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(app_settings)").fetchall()}
        if "claude_api_key" not in cols:
            conn.execute("ALTER TABLE app_settings ADD COLUMN claude_api_key TEXT DEFAULT ''")
        conn.execute(
            """
            INSERT OR IGNORE INTO app_settings (id, ai_provider, gemini_api_key, openai_api_key, updated_at)
            VALUES (1, 'auto', '', '', '')
            """
        )


def find_repo(repo_id: int, columns: str = "*") -> Optional[sqlite3.Row]:
    with get_db() as conn:
        return conn.execute(f"SELECT {columns} FROM repositories WHERE id = ?", (repo_id,)).fetchone()


def require_repo(repo_id: int, columns: str = "*") -> sqlite3.Row:
    row = find_repo(repo_id, columns)
    if not row:
        raise HTTPException(status_code=404, detail="저장소를 찾을 수 없습니다.")
    return row


def get_ai_config() -> Dict[str, Any]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM app_settings WHERE id = 1").fetchone()
    db_provider = (row["ai_provider"] if row and row["ai_provider"] else "auto").strip()
    db_gemini = (row["gemini_api_key"] if row else "").strip()
    db_openai = (row["openai_api_key"] if row else "").strip()
    db_claude = (row["claude_api_key"] if row else "").strip()
    return {
        "provider": db_provider,
        "gemini_api_key": db_gemini or config.ENV_GEMINI_API_KEY,
        "openai_api_key": db_openai or config.ENV_OPENAI_API_KEY,
        "claude_api_key": db_claude or config.ENV_CLAUDE_API_KEY,
        "has_db_gemini": bool(db_gemini),
        "has_db_openai": bool(db_openai),
        "has_db_claude": bool(db_claude),
    }
