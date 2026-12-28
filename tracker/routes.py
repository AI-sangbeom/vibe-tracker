"""HTTP 경로. 화면(HTML · static)과 /api 를 정의하고, 실제 일은 다른 모듈에 맡깁니다."""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import app_update, code_flow, config, doc_kit, feature_doc_generator, kit_update, run_trace, work_folder
from .ai_client import PROVIDER_NAMES, usable_providers
from .briefing_service import create_briefing
from . import research
from .database import get_ai_config, get_db, now_text, require_repo
from .git_analyzer import apply_issue_links, apply_issue_stars, existing_code_files, find_code_mentions, git_bytes, git_output, search_commits
from . import github_actions
from .github_client import fetch_pull_detail, fetch_pulls, find_github_name, get_github_target
from .issue_docs import save_issue_document, sections_of
from .pull_links import build_pull_links
from .repo_sync import clean_up_deleted_repo, get_sync_stage, list_branches, refresh_snapshot_only, sync_single_repo, validate_branch
from .security import is_own_page, is_this_pc, mask_secrets, split_url_credentials
from .update_check import find_update, read_notes

router = APIRouter()
router.get("/api/repos/{repo_id}/research/commits")(research.recent_history)
router.post("/api/repos/{repo_id}/research/draft")(research.draft)
router.post("/api/repos/{repo_id}/research/pdf")(research.paper_pdf)


# ── 화면 ─────────────────────────────────────────────────────────────────────

class FreshStaticFiles(StaticFiles):
    """static/ 의 파일을 고치면 서버를 다시 켜지 않고 새로고침만 해도 보이도록, 브라우저가 매번 확인하게 합니다."""

    async def get_response(self, path: str, scope: Any):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def serve_page(name: str) -> HTMLResponse:
    html = (config.STATIC_DIR / name).read_text(encoding="utf-8")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@router.get("/research", response_class=HTMLResponse)
def research_page():
    return serve_page("research.html")


class Experiment(BaseModel):
    kind: Literal["experiment", "question", "conclusion", "paper", "report", "mindmap", "note"] = "experiment"
    title: str = Field(min_length=1, max_length=160, pattern=r"\S")
    question: str = Field("", max_length=2000)
    hypothesis: str = Field("", max_length=500)
    reference: str = Field("", max_length=1000)
    evidence: List[int] = Field(default_factory=list, max_length=100)
    conditions: str = Field("", max_length=4000)
    results: str = Field("", max_length=4000)
    notes: str = Field("", max_length=32000)
    revision: str = Field("", max_length=128)
    author: str = Field("", max_length=100)
    dataset: str = Field("", max_length=1000)
    environment: str = Field("", max_length=32000)
    failed: bool = False
    summary: str = Field("", max_length=32000)
    mindmap: str = Field("", max_length=2_000_000)   # 마인드 맵의 칸 · 연결선 · 그림(JSON). 모양은 static/research_map.js


@router.get("/api/repos/{repo_id}/experiments")
def list_experiments(repo_id: int):
    require_repo(repo_id, "id")
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM experiments WHERE repo_id = ? ORDER BY id DESC", (repo_id,))
        return [dict(json.loads(r["record"]), id=r["id"], created=r["created"]) for r in rows]


@router.post("/api/repos/{repo_id}/experiments", status_code=201)
def add_experiment(repo_id: int, experiment: Experiment):
    return save_experiment(repo_id, experiment)


@router.put("/api/repos/{repo_id}/experiments/{record_id}")
def edit_experiment(repo_id: int, record_id: int, experiment: Experiment, version: int):
    return save_experiment(repo_id, experiment, record_id, version)


@router.delete("/api/repos/{repo_id}/experiments/{record_id}")
def delete_experiment(repo_id: int, record_id: int, version: int):
    return save_experiment(repo_id, None, record_id, version)


def save_experiment(repo_id: int, experiment: Optional[Experiment], record_id=None, version=None):
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        require_repo(repo_id, "id")
        if record_id is not None:
            row = conn.execute("SELECT record FROM experiments WHERE repo_id = ? AND id = ?",
                               (repo_id, record_id)).fetchone()
            if row is None:
                raise HTTPException(404, "Record not found.")
            old = json.loads(row["record"])
            if old.get("version", 1) != version:
                raise HTTPException(409, "Record changed.")
            kind = old.get("kind", "experiment")
            if experiment and kind != experiment.kind:
                raise HTTPException(422, "Record type cannot change.")
            if kind == "experiment" and (not experiment or old.get("question") != experiment.question):
                # References are scoped to one question. Keep the conclusion itself.
                rows = conn.execute("SELECT id, record FROM experiments WHERE repo_id = ?", (repo_id,))
                for source in rows.fetchall():
                    item = json.loads(source["record"])
                    if record_id in item.get("evidence", []):
                        item["evidence"] = [n for n in item["evidence"] if n != record_id]
                        item["version"] = item.get("version", 1) + 1
                        conn.execute("UPDATE experiments SET record = ? WHERE id = ?",
                                     (json.dumps(item, ensure_ascii=False), source["id"]))
            if experiment is None:
                conn.execute("DELETE FROM experiments WHERE repo_id = ? AND id = ?", (repo_id, record_id))
                return {"id": record_id}
        if experiment.kind in ("question", "conclusion") and not experiment.question.strip():
            raise HTTPException(422, "A research question is required.")
        if experiment.kind == "mindmap":
            try:
                nodes = json.loads(experiment.mindmap)["nodes"]
            except (ValueError, TypeError, KeyError, RecursionError):
                nodes = None
            if not isinstance(nodes, list) or not nodes:
                raise HTTPException(422, "The mind map is empty or broken.")
        if experiment.evidence:
            ids = set(experiment.evidence)
            placeholders = ",".join("?" for _ in ids)
            rows = conn.execute(
                f"SELECT record FROM experiments WHERE repo_id = ? AND id IN ({placeholders})",
                (repo_id, *ids),
            )
            sources = [json.loads(row["record"]) for row in rows]
            if experiment.kind != "conclusion" or len(sources) != len(ids) or any(
                r.get("kind", "experiment") != "experiment" or r.get("question") != experiment.question
                for r in sources
            ):
                raise HTTPException(422, "Choose experiments from the same research question.")
        if record_id is not None:
            data = dict(experiment.model_dump(), version=version + 1)
            conn.execute("UPDATE experiments SET record = ? WHERE repo_id = ? AND id = ?",
                         (json.dumps(data, ensure_ascii=False), repo_id, record_id))
            return {"id": record_id, "version": version + 1}
        row = conn.execute("INSERT INTO experiments(repo_id, created, record) VALUES (?, ?, ?)",
                           (repo_id, now_text(), experiment.model_dump_json()))
        return {"id": row.lastrowid}


@router.get("/", response_class=HTMLResponse)
def serve_main_ui(request: Request):
    """첫 화면은 워크플로 맵입니다. 작업 상세나 기능 맵이 '/' 에 있을 때 저장해 둔 이슈 · PR · 기능 주소는 그쪽으로 보냅니다."""
    if "issue_id" in request.query_params or "pull" in request.query_params:
        return RedirectResponse(f"/workspace?{request.url.query}")
    page = "/featuremap" if "feature" in request.query_params else "/workflow"
    return RedirectResponse(page + (f"?{request.url.query}" if request.url.query else ""))


@router.get("/workspace", response_class=HTMLResponse)
def serve_workspace_ui():
    return serve_page("index.html")


@router.get("/mindmap", response_class=HTMLResponse)
def serve_mindmap_ui():
    return serve_page("mindmap.html")


@router.get("/featuremap", response_class=HTMLResponse)
def serve_featuremap_ui():
    return serve_page("featuremap.html")


@router.get("/workflow", response_class=HTMLResponse)
def serve_workflow_ui():
    return serve_page("workflow.html")


# ── 요청 본문 ────────────────────────────────────────────────────────────────

class RepoCreateRequest(BaseModel):
    git_url: str
    branch: Optional[str] = ""
    github_token: Optional[str] = ""


class RepoTokenUpdateRequest(BaseModel):
    github_token: str


class RepoBranchUpdateRequest(BaseModel):
    branch: str


class WorkFolderRequest(BaseModel):
    path: str


class KitUpdateRequest(BaseModel):
    files: Dict[str, str]   # 경로 → 화면에 보여 준 내용의 token


class ErrorLogRequest(BaseModel):
    text: str


class AppUpdateRequest(BaseModel):
    version: str


class AiSettingsUpdateRequest(BaseModel):
    ai_provider: str = "auto"
    gemini_api_key: Optional[str] = None
    openai_api_key: Optional[str] = None
    claude_api_key: Optional[str] = None


class IssueUpsertRequest(BaseModel):
    issue_id: Optional[str] = ""
    title: str
    status: str = "open"
    feature: str = "unassigned"
    why_summary: str = ""
    how_summary: str = ""
    tradeoff_summary: str = ""
    target_files: List[str] = []
    verified: bool = False
    write_to_repo_docs: bool = True
    sections: Dict[str, str] = {}   # '새 이슈 기록'의 칸들 (issue_docs.RECORD_SECTIONS). 있으면 원인 · 해결은 여기서 가져옵니다.
    create: bool = False
    kind: Literal["", "bug", "feature"] = ""   # 빈 글이면 전에 정한 종류를 그대로 둡니다.
    commits: Optional[List[str]] = None   # 직접 골라 이은 커밋. None 이면 전에 이은 것을 그대로 둡니다.


class IssueLinkRequest(BaseModel):
    source_id: str
    target_id: str
    note: str = ""


class AiBriefingRequest(BaseModel):
    issue_id: Optional[str] = ""
    commit_hash: Optional[str] = ""
    title: str = ""
    why_summary: str = ""
    how_summary: str = ""
    lang: str = "ko"   # 화면 언어. en 이면 브리핑도 영어로 씁니다.


# ── 이 앱의 업데이트 ─────────────────────────────────────────────────────────

@router.get("/api/update")
def get_update(request: Request):
    """can_install 이 false 면 화면은 릴리즈 노트만 엽니다."""
    return {**find_update(), "can_install": is_own_page(request) and app_update.can_install()}


@router.get("/api/update/notes")
def get_update_notes():
    tag = find_update()["latest"]
    return {"notes": read_notes(tag) if tag else ""}


@router.post("/api/update")
def install_update(req: AppUpdateRequest, request: Request, bg: BackgroundTasks):
    """화면에서 확인한 버전으로 바꾸고, 답을 보낸 뒤 서버를 다시 켭니다."""
    if not is_own_page(request):
        raise HTTPException(status_code=403, detail="업데이트는 이 앱이 켜진 PC의 브라우저에서만 할 수 있습니다.")
    if not app_update.can_install():
        raise HTTPException(status_code=409, detail="여기서는 업데이트할 수 없습니다. 릴리즈 노트에 적힌 방법으로 업데이트해 주세요.")
    if req.version != find_update()["latest"]:
        raise HTTPException(status_code=409, detail="그 버전은 지금 받을 수 있는 새 버전이 아닙니다. 화면을 새로고침해 주세요.")
    try:
        app_update.install(req.version)
    except app_update.UpdateRefused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    bg.add_task(app_update.request_restart)
    return {"restarting": True}


# ── AI 설정 ──────────────────────────────────────────────────────────────────

@router.get("/api/settings/ai")
def get_ai_settings_status():
    """키가 있는지만 알려 주고, 키 값은 내보내지 않습니다."""
    cfg = get_ai_config()
    return {
        "ai_provider": cfg["provider"],
        "has_gemini_key": bool(cfg["gemini_api_key"]),
        "has_openai_key": bool(cfg["openai_api_key"]),
        "has_claude_key": bool(cfg["claude_api_key"]),
        "has_db_gemini": cfg["has_db_gemini"],
        "has_db_openai": cfg["has_db_openai"],
        "has_db_claude": cfg["has_db_claude"],
    }


@router.put("/api/settings/ai")
def update_ai_settings(req: AiSettingsUpdateRequest):
    provider = req.ai_provider if req.ai_provider in PROVIDER_NAMES else "auto"
    with get_db() as conn:
        # None 은 '그대로 두기', 빈 글은 '지우기'
        conn.execute(
            """
            UPDATE app_settings
            SET ai_provider = ?, gemini_api_key = COALESCE(?, gemini_api_key),
                openai_api_key = COALESCE(?, openai_api_key),
                claude_api_key = COALESCE(?, claude_api_key), updated_at = ?
            WHERE id = 1
            """,
            (
                provider,
                None if req.gemini_api_key is None else req.gemini_api_key.strip(),
                None if req.openai_api_key is None else req.openai_api_key.strip(),
                None if req.claude_api_key is None else req.claude_api_key.strip(),
                now_text(),
            ),
        )
    return get_ai_settings_status()


# ── 저장소 ───────────────────────────────────────────────────────────────────

REPO_COLUMNS = (
    "id, name, git_url, branch, github_token, is_local_source, status, last_commit_hash, last_synced_at, error_message, "
    "issues_revision, issues_error"
)


def describe_repo(row: sqlite3.Row) -> Dict[str, Any]:
    """화면에 줄 저장소 정보. 토큰은 있는지만 알려 줍니다."""
    return {
        "id": row["id"],
        "name": mask_secrets(row["name"]),
        "git_url": mask_secrets(row["git_url"]),
        "branch": row["branch"],
        "has_token": bool((row["github_token"] or "").strip()),
        "is_local_source": bool(row["is_local_source"]),
        "status": row["status"],
        "last_commit_hash": row["last_commit_hash"],
        "last_synced_at": row["last_synced_at"],
        "error_message": mask_secrets(row["error_message"]),
        "issues_revision": row["issues_revision"] or "",
        "issues_error": row["issues_error"] or "",
    }


def checked_branch(branch: Optional[str]) -> str:
    try:
        return validate_branch(branch or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def parse_repo_name(git_url: str) -> str:
    path = re.sub(r"^\w+://[^/]*/|^git@[^:]+:", "", git_url).strip("/")
    return re.sub(r"\.git$", "", path) or f"repo_{int(datetime.now().timestamp())}"


@router.get("/api/repos")
def list_repos():
    with get_db() as conn:
        rows = conn.execute(
            f"SELECT {REPO_COLUMNS}, json_extract(snapshot_json, '$.summary') AS summary FROM repositories ORDER BY id DESC"
        ).fetchall()
    return [{**describe_repo(r), "summary": json.loads(r["summary"] or "{}")} for r in rows]


@router.post("/api/repos")
def register_repo(req: RepoCreateRequest, bg: BackgroundTasks):
    raw_url = req.git_url.strip()
    local_dir = Path(raw_url).expanduser()
    is_local = bool(raw_url) and (local_dir / ".git").exists()
    if not (raw_url.startswith(("https://", "git@")) or is_local):
        raise HTTPException(status_code=400, detail="유효한 Git URL(https://, git@) 또는 .git이 있는 로컬 폴더 경로를 입력하세요.")
    branch = checked_branch(req.branch)
    token = (req.github_token or "").strip()

    if is_local:
        git_url = local_path = str(local_dir.resolve())
        name = local_dir.resolve().name
    else:
        # 주소에 토큰을 붙여 넣었으면 떼어서 토큰 칸에 저장합니다.
        git_url, url_token = split_url_credentials(raw_url)
        token = token or url_token
        name = parse_repo_name(git_url)
        safe_folder = re.sub(r"[^a-zA-Z0-9_.-]", "_", name).lstrip(".-") or "repo"
        local_path = str(config.REPOS_DIR / f"{safe_folder}_{int(datetime.now().timestamp())}")

    try:
        with get_db() as conn:
            repo_id = conn.execute(
                "INSERT INTO repositories (name, git_url, branch, github_token, local_path, is_local_source, status) VALUES (?, ?, ?, ?, ?, ?, 'syncing')",
                (name, git_url, branch, token, local_path, int(is_local)),
            ).lastrowid
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="이미 등록된 저장소입니다.")

    bg.add_task(sync_single_repo, repo_id, True)
    return {"id": repo_id, "name": name, "status": "syncing"}


@router.get("/api/repos/{repo_id}/branches")
def get_repo_branches(repo_id: int):
    row = require_repo(repo_id, "local_path, is_local_source")
    return {"branches": list_branches(Path(row["local_path"]), bool(row["is_local_source"]))}


@router.put("/api/repos/{repo_id}/branch")
def update_repo_branch(repo_id: int, req: RepoBranchUpdateRequest, bg: BackgroundTasks):
    require_repo(repo_id, "id")
    new_branch = checked_branch(req.branch)
    with get_db() as conn:
        conn.execute(
            "UPDATE repositories SET branch = ?, status = 'syncing', error_message = '' WHERE id = ?",
            (new_branch, repo_id),
        )
    bg.add_task(sync_single_repo, repo_id, True)
    return {"status": "branch_updated_and_syncing", "branch": new_branch}


@router.put("/api/repos/{repo_id}/token")
def update_repo_token(repo_id: int, req: RepoTokenUpdateRequest, bg: BackgroundTasks):
    require_repo(repo_id, "id")
    with get_db() as conn:
        conn.execute(
            "UPDATE repositories SET github_token = ?, status = 'syncing', error_message = '' WHERE id = ?",
            (req.github_token.strip(), repo_id),
        )
    bg.add_task(sync_single_repo, repo_id, True)
    return {"status": "token_updated_and_syncing"}


@router.get("/api/repos/{repo_id}")
def get_repo_detail(repo_id: int):
    row = require_repo(repo_id)
    snapshot = json.loads(row["snapshot_json"] or "{}")
    snapshot.pop("github_issues", None)   # 다시 분석할 때만 쓰는 원자료
    for issue in snapshot.get("issues", {}).values():
        issue.pop("body", None)   # 본문은 이슈를 열 때 하나씩 읽습니다 (get_issue_body)
    apply_issue_links(repo_id, snapshot.get("issues", {}))
    apply_issue_stars(repo_id, snapshot.get("issues", {}))
    return {**describe_repo(row), "github_name": find_github_name(row), "data": snapshot,
            "github_authenticated": bool((row["github_token"] or config.ENV_GITHUB_TOKEN or "").strip())}


@router.get("/api/repos/{repo_id}/status")
def get_repo_status(repo_id: int):
    """동기화가 끝났는지 자주 물어볼 때 쓰는 가벼운 응답 (분석 결과를 싣지 않음)."""
    return {**describe_repo(require_repo(repo_id, REPO_COLUMNS)), "stage": get_sync_stage(repo_id)}


@router.post("/api/repos/{repo_id}/sync")
def trigger_manual_sync(repo_id: int, bg: BackgroundTasks):
    require_repo(repo_id, "id")
    with get_db() as conn:
        conn.execute("UPDATE repositories SET status = 'syncing', error_message = '' WHERE id = ?", (repo_id,))
    bg.add_task(sync_single_repo, repo_id, True)
    return {"status": "sync_triggered"}


@router.delete("/api/repos/{repo_id}")
def delete_repo(repo_id: int, bg: BackgroundTasks):
    with get_db() as conn:
        row = conn.execute("SELECT local_path, is_local_source FROM repositories WHERE id = ?", (repo_id,)).fetchone()
        conn.execute("DELETE FROM issue_notes WHERE repo_id = ?", (repo_id,))
        conn.execute("DELETE FROM issue_links WHERE repo_id = ?", (repo_id,))
        conn.execute("DELETE FROM experiments WHERE repo_id = ?", (repo_id,))
        conn.execute("DELETE FROM issue_stars WHERE repo_id = ?", (repo_id,))
        conn.execute("DELETE FROM repositories WHERE id = ?", (repo_id,))
    if row:
        # 앱이 받아 둔 클론만 지웁니다. 로컬 폴더로 연결한 저장소의 원본은 건드리지 않습니다.
        bg.add_task(clean_up_deleted_repo, repo_id, row["local_path"], bool(row["is_local_source"]))
    return {"status": "deleted"}


# ── 커밋 · PR ────────────────────────────────────────────────────────────────

HASH_PATTERN = re.compile(r"[0-9a-fA-F]{4,40}")
DIFF_LIMIT = 60000


def git_show(local_path: str, commit_hash: str, *options: str, file_path: Optional[str] = None) -> str:
    # 한글 파일 이름을 \\354 같은 숫자로 바꾸지 않고, 긴 경로도 줄이지 않습니다.
    cmd = ["git", "-c", "core.quotePath=false", "-C", local_path, "show",
           "--stat=300,240", "--stat-graph-width=20", "--patch", *options, commit_hash]
    if file_path:
        cmd += ["--", file_path]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="Diff가 너무 커서 불러오지 못했습니다.") from None
    if res.returncode != 0:
        raise HTTPException(status_code=404, detail=mask_secrets(res.stderr.strip()) or "Diff 조회 실패")
    return res.stdout


@router.get("/api/repos/{repo_id}/commits")
def list_commits(repo_id: int, q: str = Query("", max_length=200)):
    return search_commits(Path(require_repo(repo_id, "local_path")["local_path"]), q.strip())


@router.get("/api/repos/{repo_id}/commits/{commit_hash}/diff")
def get_commit_diff(repo_id: int, commit_hash: str, file_path: Optional[str] = None):
    if not HASH_PATTERN.fullmatch(commit_hash):
        raise HTTPException(status_code=400, detail="유효하지 않은 커밋 해시입니다.")
    diff_text = git_show(require_repo(repo_id, "local_path")["local_path"], commit_hash, "-U4", file_path=file_path)
    if len(diff_text) > DIFF_LIMIT:
        diff_text = diff_text[:DIFF_LIMIT] + "\n\n... (출력 길이 제한으로 이하 생략됨)"
    return {"commit": commit_hash, "diff": diff_text}


class CommentRequest(BaseModel):
    body: str
    name: str


class IssueEditRequest(BaseModel):
    name: str
    version: str
    title: str
    body: str
    status: str
    confirmed: bool = False


class IssueCreateRequest(BaseModel):
    name: str
    issue_id: str = ""
    title: str
    kind: str
    feature: str = ""
    sections: Dict[str, str]
    commits: List[str] = []
    confirmed: bool = False


def require_github_action(request: Request):
    if not is_own_page(request):
        raise HTTPException(403, detail="GitHub 쓰기는 앱이 실행 중인 PC에서 localhost로 접속해 주세요.")


@router.get("/api/repos/{repo_id}/github/{number}/comments")
def list_comments(repo_id: int, number: int, page: int = Query(1, ge=1)):
    return github_actions.comments(*get_github_target(repo_id), number, page)


@router.post("/api/repos/{repo_id}/github/{number}/comments")
def add_comment(repo_id: int, number: int, req: CommentRequest, request: Request):
    require_github_action(request)
    name, token = get_github_target(repo_id)
    if req.name != name:
        raise HTTPException(409, detail="GitHub 저장소가 변경되었습니다. 새로고침해 주세요.")
    return github_actions.comments(name, token, number, body=req.body)[0]


@router.get("/api/repos/{repo_id}/github/{number}/issue")
def get_github_issue(repo_id: int, number: int, request: Request):
    require_github_action(request)
    return github_actions.read_issue(*get_github_target(repo_id), number)[1]


@router.post("/api/repos/{repo_id}/github/{number}/issue")
def edit_github_issue(repo_id: int, number: int, req: IssueEditRequest, request: Request):
    require_github_action(request)
    return github_actions.edit_issue(*get_github_target(repo_id), number, req.model_dump(), req.confirmed)


@router.post("/api/repos/{repo_id}/github/issues")
def create_github_issue(repo_id: int, req: IssueCreateRequest, request: Request):
    require_github_action(request)
    known = json.loads(require_repo(repo_id)["snapshot_json"] or "{}").get("issues", {})
    return github_actions.create_issue(*get_github_target(repo_id), req.model_dump(), clean_sections(req.sections, True, req.kind), clean_commits(req.commits), set(known))


@router.get("/api/repos/{repo_id}/pulls")
def list_pulls(repo_id: int):
    return fetch_pulls(repo_id)


@router.get("/api/repos/{repo_id}/pull-links")
def list_pull_links(repo_id: int):
    """PR 목록에 이슈와의 연결을 붙여 돌려줍니다 — 이슈 맵이 주기적으로 묻습니다."""
    return build_pull_links(repo_id)


@router.get("/api/repos/{repo_id}/pulls/{number}")
def get_pull_detail(repo_id: int, number: int):
    return fetch_pull_detail(repo_id, number)


# ── AI 브리핑 ────────────────────────────────────────────────────────────────

@router.post("/api/repos/{repo_id}/ai-briefing")
def generate_ai_briefing(repo_id: int, req: AiBriefingRequest):
    repo = require_repo(repo_id)
    snap = json.loads(repo["snapshot_json"] or "{}")

    target_hash = (req.commit_hash or "").strip()
    if not target_hash and req.issue_id:
        commits = snap.get("issues", {}).get(req.issue_id.upper(), {}).get("commits") or []
        # 문서만 바꾼 커밋보다 코드를 고친 커밋이 원인 · 해결을 잘 보여 줍니다.
        best = next((c for c in commits if c.get("code_file_count")), commits[0] if commits else {})
        target_hash = best.get("hash", "")
    if not target_hash and snap.get("recent_commits"):
        target_hash = snap["recent_commits"][0].get("hash", "")

    diff_text = ""
    if HASH_PATTERN.fullmatch(target_hash):
        try:
            diff_text = git_show(repo["local_path"], target_hash, "-U3")[:12000]
        except HTTPException:
            pass  # Diff 를 못 읽어도 제목과 메모만으로 브리핑합니다.
    return create_briefing(req.title or req.issue_id or target_hash, target_hash, diff_text, req.why_summary, req.how_summary, req.lang)


# ── 기능 문서 초안 ───────────────────────────────────────────────────────────

@router.get("/api/repos/{repo_id}/feature-docs")
def get_feature_docs_status(repo_id: int):
    require_repo(repo_id, "id")
    return feature_doc_generator.get_job_status(repo_id)


@router.post("/api/repos/{repo_id}/feature-docs")
def generate_feature_docs(repo_id: int, bg: BackgroundTasks, lang: str = "ko"):
    """AI 로 기능 문서 초안을 만들기 시작합니다. 이미 만드는 중이면 그 상태를 그대로 돌려줍니다."""
    repo = require_repo(repo_id)
    snap = json.loads(repo["snapshot_json"] or "{}")
    if not snap or not (Path(repo["local_path"]) / ".git").exists():
        raise HTTPException(status_code=409, detail="저장소를 다 받은 뒤에 만들 수 있습니다. 동기화가 끝나면 다시 눌러 주세요.")
    if snap.get("feature_docs") and not snap.get("feature_docs_generated"):
        raise HTTPException(status_code=409, detail="이 저장소에는 이미 기능 문서가 있습니다.")
    if not usable_providers():
        raise HTTPException(status_code=400, detail="자동 생성에는 AI 키가 필요합니다.")
    if feature_doc_generator.claim_job(repo_id):
        bg.add_task(feature_doc_generator.run_job, repo_id, lang)
    return feature_doc_generator.get_job_status(repo_id)


def zip_response(data: bytes, filename: str) -> Response:
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/api/repos/{repo_id}/feature-docs/download")
def download_feature_docs(repo_id: int):
    """AI 초안과 이슈 기록 틀. 저장소 맨 위에서 풀면 됩니다."""
    repo = require_repo(repo_id)
    root = config.generated_docs_dir(repo_id)
    if not root.is_dir():
        raise HTTPException(status_code=404, detail="만들어 둔 기능 문서가 없습니다.")
    return zip_response(doc_kit.zip_kit(root, Path(repo["local_path"])), "feature-docs.zip")


@router.get("/api/repos/{repo_id}/feature-docs/starter")
def download_starter_docs(repo_id: int):
    """기능 문서를 직접 쓸 때 쓰는 기본 파일 (기능 문서 목차 · 이슈 기록 틀)."""
    repo = require_repo(repo_id)
    return zip_response(doc_kit.zip_starter(repo["name"], repo["branch"], Path(repo["local_path"])), "docs-starter.zip")


# ── 워크플로 ─────────────────────────────────────────────────────────────────

def load_flow(repo_id: int) -> Dict[str, Any]:
    repo_dir = Path(require_repo(repo_id, "local_path")["local_path"])
    if not (repo_dir / ".git").exists():
        raise HTTPException(status_code=409, detail="저장소를 다 받은 뒤에 볼 수 있습니다. 동기화가 끝나면 다시 열어 주세요.")
    try:
        return code_flow.get_flow(repo_id, repo_dir)
    except OSError:   # 읽는 사이 동기화가 파일을 바꿨음
        raise HTTPException(status_code=409, detail="동기화로 파일이 바뀌는 중입니다. 잠시 뒤 다시 열어 주세요.") from None


@router.get("/api/repos/{repo_id}/workflow")
def get_workflow(repo_id: int):
    """코드를 읽어 만든 실행 흐름. 코드가 바뀐 뒤 처음 부를 때는 큰 저장소에서 몇 초 걸립니다."""
    return {key: value for key, value in load_flow(repo_id).items() if key not in ("functions", "unlisted")}   # 로그 · 기록을 맞출 때 서버에서만 씁니다.


@router.post("/api/repos/{repo_id}/workflow/error-log")
def read_error_log(repo_id: int, req: ErrorLogRequest):
    """붙여 넣은 로그의 Traceback 을 워크플로 맵의 단계와 맞춥니다. 로그는 저장하지 않습니다."""
    return {"errors": run_trace.read_log(req.text, load_flow(repo_id))}


@router.post("/api/repos/{repo_id}/workflow/recording")
def read_recording(repo_id: int, recording: Dict[str, Any]):
    """기록 도구(tracker/tools)의 기록을 워크플로 맵의 단계와 맞춥니다. 기록은 저장하지 않습니다."""
    try:
        return run_trace.read_recording(recording, load_flow(repo_id))
    except run_trace.BadRecording as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


def send_tool(name: str) -> FileResponse:
    return FileResponse(Path(__file__).parent / "tools" / name, media_type="text/x-python", filename=name)


@router.get("/api/tools/vibe_record.py")
def download_recorder():
    return send_tool("vibe_record.py")


@router.get("/api/tools/vibe_record_web.py")
def download_web_recorder():
    return send_tool("vibe_record_web.py")


# 작업 폴더는 이 PC 에 있고 VS Code 도 이 PC 의 것이 열려야 하므로, 다른 PC 의 브라우저에는 주지 않습니다.

def get_work_dir(row: sqlite3.Row) -> str:
    """연결한 작업 폴더. 그 뒤로 옮기거나 지워 없어졌으면 연결하지 않은 것과 같습니다."""
    if row["is_local_source"]:
        return row["local_path"]
    path = row["work_dir"] or ""
    return path if path and Path(path).is_dir() else ""


def require_this_pc(request: Request) -> None:
    if not is_this_pc(request):
        raise HTTPException(status_code=403, detail="VS Code 로 열기는 이 앱이 켜진 PC 의 브라우저에서만 됩니다.")


@router.get("/api/repos/{repo_id}/work-folder")
def get_work_folder(repo_id: int, request: Request):
    row = require_repo(repo_id)
    if not is_this_pc(request):
        return {"available": False, "path": "", "suggestion": "", "fixed": False}
    path = get_work_dir(row)
    return {
        "available": True, "path": path, "fixed": bool(row["is_local_source"]),
        "suggestion": "" if path else work_folder.suggest_folder(find_github_name(row)),
    }


@router.put("/api/repos/{repo_id}/work-folder")
def set_work_folder(repo_id: int, req: WorkFolderRequest, request: Request):
    """VS Code 로 열 폴더. 빈 글이면 지웁니다. 폴더의 내용은 바꾸지 않습니다."""
    require_this_pc(request)
    row = require_repo(repo_id)
    if row["is_local_source"]:
        raise HTTPException(status_code=409, detail="내 폴더를 연결한 저장소라 그 폴더를 그대로 씁니다.")
    try:
        path = str(work_folder.check_folder(req.path)) if req.path.strip() else ""
    except (ValueError, OSError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    with get_db() as conn:
        conn.execute("UPDATE repositories SET work_dir = ? WHERE id = ?", (path, repo_id))
    name = find_github_name(row)
    return {**get_work_folder(repo_id, request), "other_repo": bool(path and name and not work_folder.same_repository(Path(path), name))}


@router.get("/api/repos/{repo_id}/editor-link")
def get_editor_link(repo_id: int, request: Request, path: str, name: str = "", line: int = 1, code: str = ""):
    """맵의 단계를 작업 폴더에서 찾아 VS Code 로 여는 주소를 줍니다."""
    require_this_pc(request)
    folder = get_work_dir(require_repo(repo_id))
    if not folder:
        raise HTTPException(status_code=409, detail="먼저 내 작업 폴더를 정해 주세요.")
    try:
        return work_folder.locate(Path(folder), path, name, line, code)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"작업 폴더에 {path} 파일이 없습니다. 브랜치가 다르지 않은지 확인해 주세요.") from None


# ── 작업 규칙 업데이트: 이 앱이 만든 문서 묶음의 새 부분을 작업 폴더에 넣기 ──

@router.get("/api/repos/{repo_id}/kit-update")
def get_kit_update(repo_id: int, request: Request):
    """작업 폴더에 넣을 새 내용. 넣을 것이 없거나, 폴더를 연결하지 않았거나, 다른 PC 에서 보는 중이면 빈 목록."""
    row = require_repo(repo_id)
    folder = get_work_dir(row) if is_this_pc(request) else ""
    files = kit_update.plan(Path(folder), row["name"], row["branch"]) if folder else {}
    return {"folder": folder, "files": [
        {"path": path, **{key: f[key] for key in ("new", "changed", "diff", "left", "token")}} for path, f in files.items()
    ]}


@router.post("/api/repos/{repo_id}/kit-update")
def apply_kit_update(repo_id: int, req: KitUpdateRequest, request: Request):
    if not is_own_page(request):
        raise HTTPException(status_code=403, detail="작업 폴더의 파일은 이 앱이 켜진 PC의 브라우저에서만 고칠 수 있습니다.")
    row = require_repo(repo_id)
    folder = get_work_dir(row)
    if not folder:
        raise HTTPException(status_code=409, detail="먼저 내 작업 폴더를 정해 주세요.")
    try:
        written, backup = kit_update.apply(repo_id, Path(folder), row["name"], row["branch"], req.files)
    except kit_update.Outdated:
        raise HTTPException(status_code=409, detail="그사이 작업 폴더의 파일이 바뀌었습니다. 창을 닫고 다시 열어 주세요.") from None
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"작업 폴더에 쓰지 못했습니다: {exc.strerror}") from None
    return {"written": written, "backup": backup}


FILE_LIMIT = 2_000_000


@router.get("/api/repos/{repo_id}/file")
def read_file(repo_id: int, path: str, name: str = ""):
    """커밋된 파일의 내용. 폴더가 아니라 git 에서 읽어, 커밋하지 않은 파일(.env 등)이나 저장소 밖의 파일은 나오지 않습니다."""
    repo_dir = Path(require_repo(repo_id, "local_path")["local_path"])
    target = f"HEAD:{path}"
    if "\0" in path or git_output(repo_dir, "cat-file", "-t", target).strip() != "blob":
        raise HTTPException(status_code=404, detail=f"이 브랜치에 {path} 파일이 없습니다.")
    if int(git_output(repo_dir, "cat-file", "-s", target)) > FILE_LIMIT:
        raise HTTPException(status_code=413, detail="파일이 너무 커서 여기서는 열 수 없습니다. VS Code 나 GitHub 에서 열어 주세요.")
    raw = git_bytes(repo_dir, "cat-file", "blob", target)
    if b"\0" in raw:
        raise HTTPException(status_code=415, detail="글로 된 파일이 아니라 여기서는 열 수 없습니다. VS Code 나 GitHub 에서 열어 주세요.")
    text = raw.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
    line = work_folder.find_heading(text, name) if name and path.endswith(".md") else 0
    return {"text": text, "commit": git_output(repo_dir, "rev-parse", "--short", "HEAD").strip(), "line": line}


# ── 이해 정리 ────────────────────────────────────────────────────────────────

def resolve_issue_id(raw: str, existing: Dict[str, Any]) -> str:
    """비어 있으면 다음 번호를 붙입니다. 이슈 번호는 파일 이름이 되므로 경로로 읽힐 글자는 받지 않습니다."""
    issue_id = raw.strip().upper()
    if not issue_id:
        nums = [int(m.group(1)) for m in (re.match(r"^ISS-(\d+)$", k, re.I) for k in existing) if m]
        return f"ISS-{max(nums, default=0) + 1:03d}"
    if issue_id not in existing and not issue_id.startswith("ISS-"):
        issue_id = f"ISS-{issue_id}"
    if not re.fullmatch(r"[\w가-힣][\w가-힣.-]{0,79}", issue_id):
        raise HTTPException(status_code=400, detail="이슈 ID에는 글자, 숫자, -, _, . 만 쓸 수 있습니다.")
    return issue_id


def clean_sections(raw: Dict[str, str], is_new: bool, kind: str) -> Dict[str, str]:
    """'새 이슈 기록'의 칸들. 새 이슈인데 경과가 비었으면 오늘 날짜로 첫 줄을 적습니다."""
    sections = {key: raw.get(key, "").replace("\r\n", "\n").strip() for key in sections_of(kind)}
    if is_new and not sections["log"]:
        sections["log"] = f"- {now_text()[:10]} {'기능 추가 등록' if kind == 'feature' else '발생 기록'}"
    return sections


def clean_commits(raw: List[str]) -> List[str]:
    commits = list(dict.fromkeys(h.strip().lower() for h in raw))
    if len(commits) > 100 or not all(re.fullmatch(r"[0-9a-f]{7,40}", h) for h in commits):
        raise HTTPException(status_code=400, detail="유효하지 않은 커밋 해시입니다.")
    return commits


def find_issue_doc(repo_dir: Path, issue_id: str, existing: Dict[str, Any]) -> Optional[Path]:
    """이해 정리를 적을 이슈 문서. 이 브랜치에 파일이 없는 이슈(git 기록 · GitHub 에만 있음)는 파일을 만들지 않도록 None."""
    doc_path = (existing.get(issue_id) or {}).get("doc_path", "")
    if doc_path.startswith(("(git 기록", "(GitHub")):
        return None
    issues_dir = (repo_dir / "docs" / "issues").resolve()
    if doc_path.endswith(".md"):
        target = (repo_dir / doc_path).resolve()
        if target.is_file() and target.is_relative_to(issues_dir):
            return target
    return issues_dir / f"{issue_id}.md"


@router.post("/api/repos/{repo_id}/issues")
def upsert_issue_note(repo_id: int, req: IssueUpsertRequest):
    repo = require_repo(repo_id)
    existing: Dict[str, Any] = json.loads(repo["snapshot_json"] or "{}").get("issues", {})
    issue_id = resolve_issue_id(req.issue_id or "", existing)
    if req.create and issue_id in existing:
        raise HTTPException(status_code=409, detail=f"이미 있는 이슈 번호입니다: {issue_id}")
    now = now_text()
    kind = req.kind or existing.get(issue_id, {}).get("kind", "")
    sections = clean_sections(req.sections, req.create, kind) if req.sections else {}
    if sections:
        why, how = ("background", "build") if kind == "feature" else ("cause", "fix")
        req.why_summary, req.how_summary = sections[why], sections[how]
        # 관련 파일 칸 대신, 글에 `경로/파일.py` 로 적은 파일을 이슈와 잇습니다.
        req.target_files = existing_code_files(Path(repo["local_path"]), find_code_mentions("\n".join(sections.values())))
    commits = None if req.commits is None else json.dumps(clean_commits(req.commits))
    note = {
        "issue_id": issue_id,
        "title": " ".join(req.title.split()),
        "status": " ".join(req.status.split()),
        "kind": kind,
        "feature": req.feature.strip() or "unassigned",
        "why_summary": req.why_summary.strip(),
        "how_summary": req.how_summary.strip(),
        "tradeoff_summary": req.tradeoff_summary.strip(),
        "target_files": [f.strip() for f in req.target_files if f.strip()],
        "verified": req.verified,
        "updated_at": now,
        "sections": sections,
    }

    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO issue_notes (
                repo_id, issue_id, title, status, feature,
                why_summary, how_summary, tradeoff_summary,
                target_files_json, verified, verified_at, updated_at, sections_json, commits_json, kind
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(repo_id, issue_id) DO UPDATE SET
                title = excluded.title,
                status = excluded.status,
                feature = excluded.feature,
                why_summary = excluded.why_summary,
                how_summary = excluded.how_summary,
                tradeoff_summary = excluded.tradeoff_summary,
                target_files_json = excluded.target_files_json,
                verified = excluded.verified,
                verified_at = CASE WHEN excluded.verified = 1 THEN excluded.verified_at ELSE '' END,
                updated_at = excluded.updated_at,
                sections_json = excluded.sections_json,
                commits_json = COALESCE(excluded.commits_json, issue_notes.commits_json),
                kind = COALESCE(NULLIF(excluded.kind, ''), issue_notes.kind)
            """,
            (
                repo_id, issue_id, note["title"], note["status"], note["feature"],
                note["why_summary"], note["how_summary"], note["tradeoff_summary"],
                json.dumps(note["target_files"], ensure_ascii=False),
                int(req.verified), now if req.verified else "", now,
                json.dumps(sections, ensure_ascii=False) if sections else "", commits, req.kind,
            ),
        )

    wrote_md_path, skipped = "", []
    if req.write_to_repo_docs and repo["is_local_source"]:
        doc = find_issue_doc(Path(repo["local_path"]), issue_id, existing)
        # GitHub 저장소의 이슈는 GitHub 에서 관리하므로 파일을 새로 만들지 않고, 이미 있는 문서만 고칩니다.
        if doc and (doc.is_file() or not find_github_name(repo)):
            try:
                skipped = save_issue_document(doc, note)
                wrote_md_path = str(doc)
            except (OSError, UnicodeDecodeError) as exc:
                refresh_snapshot_only(repo_id)
                raise HTTPException(status_code=500, detail=f"앱에는 저장했지만 문서 파일에 쓰지 못했습니다: {mask_secrets(exc)}")

    updated_snap = refresh_snapshot_only(repo_id)
    return {
        "issue_id": issue_id,
        "wrote_markdown": wrote_md_path,
        "skipped_sections": skipped,
        "summary": updated_snap.get("summary", {}),
    }


@router.get("/api/repos/{repo_id}/issues/{issue_id}/body")
def get_issue_body(repo_id: int, issue_id: str):
    """이슈 본문 전체 (증상 · 원인 · 해결 · 확인 …)."""
    issues = json.loads(require_repo(repo_id, "snapshot_json")["snapshot_json"] or "{}").get("issues", {})
    issue = issues.get(issue_id.strip().upper())
    if issue is None:
        raise HTTPException(status_code=404, detail="이슈를 찾을 수 없습니다.")
    return {"issue_id": issue["issue_id"], "body": issue.get("body", "")}


@router.post("/api/repos/{repo_id}/issues/{issue_id}/verify")
def toggle_verify_issue(repo_id: int, issue_id: str, verified: bool = True):
    require_repo(repo_id, "id")
    iid = issue_id.upper()
    now = now_text()
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO issue_notes (repo_id, issue_id, verified, verified_at, updated_at) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(repo_id, issue_id) DO UPDATE SET
                verified = excluded.verified, verified_at = excluded.verified_at, updated_at = excluded.updated_at
            """,
            (repo_id, iid, int(verified), now if verified else "", now),
        )
    refresh_snapshot_only(repo_id)
    return {"issue_id": iid, "verified": verified}


@router.put("/api/repos/{repo_id}/issues/{issue_id}/star")
def star_issue(repo_id: int, issue_id: str):
    issues = json.loads(require_repo(repo_id, "snapshot_json")["snapshot_json"] or "{}").get("issues", {})
    iid = issue_id.strip().upper()
    if iid not in issues:
        raise HTTPException(status_code=404, detail="이슈를 찾을 수 없습니다.")
    with get_db() as conn:
        conn.execute("INSERT OR IGNORE INTO issue_stars (repo_id, issue_id) VALUES (?, ?)", (repo_id, iid))
    return {"issue_id": iid, "starred": True}


@router.delete("/api/repos/{repo_id}/issues/{issue_id}/star")
def unstar_issue(repo_id: int, issue_id: str):
    require_repo(repo_id, "id")
    iid = issue_id.strip().upper()
    with get_db() as conn:
        conn.execute("DELETE FROM issue_stars WHERE repo_id = ? AND issue_id = ?", (repo_id, iid))
    return {"issue_id": iid, "starred": False}


# ── 이슈 연결 ────────────────────────────────────────────────────────────────

def load_link_pair(repo_id: int, source_id: str, target_id: str) -> Tuple[str, str, Dict[str, Any]]:
    """두 이슈를 확인하고 (정렬한 쌍, 자동 연결만 담긴 이슈 목록)을 돌려줍니다."""
    issues = json.loads(require_repo(repo_id, "snapshot_json")["snapshot_json"] or "{}").get("issues", {})
    a, b = sorted((source_id.strip().upper(), target_id.strip().upper()))
    if a == b:
        raise HTTPException(status_code=400, detail="같은 이슈끼리는 연결할 수 없습니다.")
    for iid in (a, b):
        if iid not in issues:
            raise HTTPException(status_code=404, detail=f"이슈를 찾을 수 없습니다: {iid}")
    return a, b, issues


def save_issue_link(repo_id: int, a: str, b: str, kind: str, note: str = "") -> None:
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO issue_links (repo_id, issue_a, issue_b, kind, note, updated_at) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(repo_id, issue_a, issue_b) DO UPDATE SET
                kind = excluded.kind, note = excluded.note, updated_at = excluded.updated_at
            """,
            (repo_id, a, b, kind, note, now_text()),
        )


@router.put("/api/repos/{repo_id}/links")
def connect_issues(repo_id: int, req: IssueLinkRequest):
    a, b, _ = load_link_pair(repo_id, req.source_id, req.target_id)
    save_issue_link(repo_id, a, b, "manual", req.note.strip())
    return {"source_id": a, "target_id": b, "connected": True}


@router.delete("/api/repos/{repo_id}/links/{source_id}/{target_id}")
def disconnect_issues(repo_id: int, source_id: str, target_id: str):
    a, b, issues = load_link_pair(repo_id, source_id, target_id)
    if any(c["target_id"] == b for c in issues[a].get("connections") or []):
        save_issue_link(repo_id, a, b, "hidden")  # 자동 연결은 다시 계산되므로 '끊음'을 기록해 둡니다.
    else:
        with get_db() as conn:
            conn.execute("DELETE FROM issue_links WHERE repo_id = ? AND issue_a = ? AND issue_b = ?", (repo_id, a, b))
    return {"source_id": a, "target_id": b, "connected": False}
