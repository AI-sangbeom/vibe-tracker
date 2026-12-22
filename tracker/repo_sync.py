"""저장소 동기화, 다시 분석, 주기 실행."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException

from . import code_flow, config
from .database import find_repo, get_db, now_text, require_repo
from .git_analyzer import analyze_repository, forget_history, git_output
from .github_issues import fetch_issue_records, revision_of
from .security import build_git_env, mask_secrets, remove_managed_clone, split_url_credentials

logger = logging.getLogger("uvicorn.error")

ERROR_LIMIT = 600

# 같은 저장소를 두 곳에서 동시에 동기화하거나, 동기화 중에 폴더를 지우지 않게 합니다.
_sync_locks: Dict[int, threading.Lock] = defaultdict(threading.Lock)
# 분석해서 저장하는 동안 다른 분석이 끼어들면 방금 적은 메모가 옛 결과로 덮일 수 있어 따로 막습니다.
_snapshot_locks: Dict[int, threading.Lock] = defaultdict(threading.Lock)
# 지금 무엇을 하는 중인지 (화면의 '동기화 중' 안내)
_stages: Dict[int, str] = {}


def get_sync_stage(repo_id: int) -> str:
    return _stages.get(repo_id, "")


def run_git(env: Dict[str, str], *args: str, timeout: int, fallback: str) -> str:
    """git 을 돌리고, 실패하면 토큰을 가린 이유로 예외를 냅니다."""
    try:
        res = subprocess.run(
            ["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{fallback} ({timeout}초 안에 끝나지 않았습니다)") from None
    if res.returncode != 0:
        raise RuntimeError(mask_secrets(res.stderr.strip()) or fallback)
    return res.stdout


def validate_branch(branch: str) -> str:
    """git 옵션으로 읽히거나 이름으로 쓸 수 없는 브랜치를 거릅니다. 빈 값은 기본 브랜치."""
    branch = (branch or "").strip()
    if branch and (branch.startswith("-") or ".." in branch or re.search(r"[\s~^:?*\[\\\x00-\x1f\x7f]", branch)):
        raise ValueError("브랜치 이름으로 쓸 수 없는 글자가 있습니다.")
    return branch


def get_current_git_branch(local_dir: Path) -> str:
    name = git_output(local_dir, "rev-parse", "--abbrev-ref", "HEAD").strip()
    return "" if name == "HEAD" else name


def list_branches(local_dir: Path, is_local_source: bool) -> List[str]:
    """고를 수 있는 브랜치. 최근에 커밋한 것부터입니다 (클론은 마지막 동기화 때 받은 원격 브랜치)."""
    base = "refs/heads/" if is_local_source else "refs/remotes/origin/"
    refs = git_output(local_dir, "for-each-ref", "--sort=-committerdate", "--format=%(refname)", base).splitlines()
    return [name for name in (r.strip().removeprefix(base) for r in refs) if name and name != "HEAD"]


def store_snapshot(repo_id: int, local_dir: Path, github: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """분석해서 저장합니다. github 를 주지 않으면 앞서 읽어 둔 GitHub 이슈를 씁니다 (네트워크를 쓰지 않음)."""
    with _snapshot_locks[repo_id]:
        if github is None:
            row = find_repo(repo_id, "snapshot_json")
            github = json.loads((row["snapshot_json"] if row else "") or "{}").get("github_issues")
        snapshot = analyze_repository(repo_id, local_dir, github)
        with get_db() as conn:
            conn.execute(
                "UPDATE repositories SET snapshot_json = ? WHERE id = ?",
                (json.dumps(snapshot, ensure_ascii=False), repo_id),
            )
    return snapshot


def refresh_snapshot_only(repo_id: int) -> Dict[str, Any]:
    return store_snapshot(repo_id, Path(require_repo(repo_id, "local_path")["local_path"]))


def update_local_source(local_dir: Path, branch: str) -> None:
    if not (local_dir / ".git").exists():
        raise RuntimeError(f"로컬 Git 저장소를 찾을 수 없습니다: {local_dir}")
    if branch and get_current_git_branch(local_dir) != branch:
        run_git(build_git_env(""), "-C", str(local_dir), "checkout", branch,
                timeout=30, fallback=f"로컬 브랜치 '{branch}' 전환 실패")


def update_clone(local_dir: Path, git_url: str, token: str, branch: str) -> None:
    """클론을 원격의 최신 상태로 맞춥니다. 토큰은 환경 변수로만 넘기고 .git/config 에 남기지 않습니다."""
    clean_url, url_token = split_url_credentials(git_url)
    env = build_git_env(clean_url, token or url_token)
    if not (local_dir / ".git").exists():
        local_dir.parent.mkdir(parents=True, exist_ok=True)
        target = ["-b", branch] if branch else ["--no-single-branch"]
        run_git(env, "clone", *target, "--", clean_url, str(local_dir), timeout=120, fallback="Git clone 실패")
        return

    repo = ["-C", str(local_dir)]
    # 예전 버전이 주소에 넣어 둔 토큰도 여기서 지워집니다.
    run_git(env, *repo, "remote", "set-url", "origin", clean_url, timeout=30, fallback="원격 주소 설정 실패")
    run_git(env, *repo, "fetch", "--all", "--prune", timeout=60, fallback="Git fetch 실패")
    if branch:
        run_git(env, *repo, "checkout", "-B", branch, f"origin/{branch}",
                timeout=30, fallback=f"원격 브랜치 'origin/{branch}'를 찾을 수 없습니다.")
        run_git(env, *repo, "reset", "--hard", f"origin/{branch}", timeout=60, fallback="Git reset 실패")
    else:
        git_output(local_dir, "reset", "--hard", "origin/HEAD")


def sync_single_repo(repo_id: int, force: bool = False) -> None:
    with _sync_locks[repo_id]:
        with get_db() as conn:
            conn.execute("UPDATE repositories SET status = 'syncing', error_message = '' WHERE id = ?", (repo_id,))
        row = find_repo(repo_id)
        if not row:
            return
        try:
            _sync(row, force)
        except Exception as exc:
            with get_db() as conn:
                conn.execute(
                    "UPDATE repositories SET status = 'error', error_message = ? WHERE id = ?",
                    (mask_secrets(exc, row["github_token"] or "")[:ERROR_LIMIT], repo_id),
                )
        finally:
            _stages.pop(repo_id, None)


def read_github(row: Any, saved: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    """(GitHub 이슈, 읽지 못한 이유). 읽지 못해도 동기화는 이슈 문서와 전에 읽은 것(saved)으로 계속합니다."""
    try:
        return {"records": fetch_issue_records(row), "stale": False}, ""
    except HTTPException as exc:
        return {"records": saved.get("records") or {}, "stale": True}, str(exc.detail)


def _sync(row: Any, force: bool) -> None:
    repo_id = row["id"]
    local_dir = Path(row["local_path"])
    branch = validate_branch(row["branch"])

    _stages[repo_id] = "원격 저장소에서 새 커밋을 받는 중"
    if row["is_local_source"]:
        update_local_source(local_dir, branch)
    else:
        update_clone(local_dir, row["git_url"], row["github_token"] or "", branch)

    new_hash = git_output(local_dir, "rev-parse", "--short", "HEAD").strip()
    if not new_hash:
        raise RuntimeError("커밋이 없는 저장소입니다.")

    snapshot = json.loads(row["snapshot_json"] or "{}")
    stale = snapshot.get("version") != config.SNAPSHOT_VERSION
    _stages[repo_id] = "GitHub 이슈를 읽는 중"
    saved = snapshot.get("github_issues") or {}
    github, issues_error = read_github(row, saved)
    if force or stale or github != saved or row["is_local_source"] or new_hash != row["last_commit_hash"]:
        _stages[repo_id] = "커밋과 이슈 문서를 분석하는 중"
        store_snapshot(repo_id, local_dir, github)
    with get_db() as conn:
        conn.execute(
            # 동기화하는 동안 사용자가 브랜치를 바꿨으면 그 값을 옛 브랜치로 되돌리지 않습니다.
            """
            UPDATE repositories
            SET branch = CASE WHEN branch = '' THEN ? ELSE branch END,
                status = 'ready', last_commit_hash = ?, last_synced_at = ?, issues_revision = ?, issues_error = ?
            WHERE id = ?
            """,
            (branch or get_current_git_branch(local_dir), new_hash, now_text(),
             revision_of(github["records"]), mask_secrets(issues_error)[:ERROR_LIMIT], repo_id),
        )


def clean_up_deleted_repo(repo_id: int, local_path: str, is_local_source: bool) -> None:
    """DB 에서 지운 저장소의 클론 폴더를 정리합니다. 돌고 있는 동기화가 있으면 끝난 뒤에 지웁니다."""
    with _sync_locks[repo_id]:
        forget_history(Path(local_path))
        code_flow.forget_flow(repo_id)
        shutil.rmtree(config.generated_docs_dir(repo_id), ignore_errors=True)
        if remove_managed_clone(local_path, is_local_source):
            logger.info("저장소 %s 의 클론 폴더를 지웠습니다.", repo_id)


def refresh_stale_snapshots() -> None:
    """분석 코드가 바뀐 뒤 처음 켤 때, 받아 둔 저장소를 (네트워크 없이) 다시 분석합니다."""
    with get_db() as conn:
        rows = conn.execute("SELECT id, local_path, snapshot_json FROM repositories").fetchall()
    for r in rows:
        snap = json.loads(r["snapshot_json"] or "{}")
        if snap and snap.get("version") != config.SNAPSHOT_VERSION and (Path(r["local_path"]) / ".git").exists():
            try:
                refresh_snapshot_only(r["id"])
            except Exception as exc:  # 한 저장소의 문제로 나머지 저장소의 주기 동기화까지 멈추지 않게
                logger.warning("저장소 %s 를 다시 분석하지 못했습니다: %s", r["id"], mask_secrets(exc))


def release_interrupted_syncs() -> List[int]:
    """동기화 도중 서버가 꺼져 'syncing' 으로 남은 저장소를 풀고 그 id 를 돌려줍니다.

    서버가 막 켜진 때에만 부릅니다 — 이때는 돌고 있는 동기화가 없으므로 남은 'syncing' 은 모두 끊긴 것입니다.
    """
    with get_db() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM repositories WHERE status = 'syncing'").fetchall()]
        conn.execute("UPDATE repositories SET status = 'pending' WHERE status = 'syncing'")
    return ids


async def auto_sync_loop(interrupted: List[int]) -> None:
    await asyncio.to_thread(refresh_stale_snapshots)
    for repo_id in interrupted:
        await asyncio.to_thread(sync_single_repo, repo_id, False)
    while True:
        await asyncio.sleep(config.SYNC_INTERVAL_SECONDS)
        with get_db() as conn:
            rows = conn.execute("SELECT id FROM repositories WHERE status != 'syncing'").fetchall()
        for r in rows:
            await asyncio.to_thread(sync_single_repo, r["id"], False)
