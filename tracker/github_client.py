"""GitHub API 조회와 이슈·PR 쓰기."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Tuple

from fastapi import HTTPException

from . import config
from .database import require_repo
from .git_analyzer import find_refs, git_output

GITHUB_URL_PATTERN = re.compile(
    r"^(?:https://(?:[^@/]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+)/([\w.-]+?)(?:\.git)?/?$"
)
PATCH_LIMIT = 30000


def find_github_name(row: Any) -> str:
    """저장소의 owner/name. 로컬 폴더로 등록한 저장소는 origin 주소로 찾고, GitHub 저장소가 아니면 빈 글."""
    url = row["git_url"]
    if row["is_local_source"]:
        url = git_output(Path(row["local_path"]), "remote", "get-url", "origin").strip()
    m = GITHUB_URL_PATTERN.match(url)
    return f"{m.group(1)}/{m.group(2)}" if m else ""


def get_github_target(repo_id: int) -> Tuple[str, str]:
    """저장소 → (owner/name, 토큰)."""
    row = require_repo(repo_id)
    name = find_github_name(row)
    if not name:
        raise HTTPException(status_code=400, detail="GitHub 저장소만 PR을 볼 수 있습니다.")
    return name, (row["github_token"] or config.ENV_GITHUB_TOKEN or "").strip()


def github_get(path: str, token: str, max_pages: int = 1, permission: str = "Pull requests") -> Any:
    return github_request(path, token, max_pages, permission)


def github_request(path: str, token: str, max_pages: int, permission: str, payload=None, method: str = "POST") -> Any:
    """payload가 있으면 method(POST · PATCH)로 보내고, 없으면 GET. 목록은 max_pages까지 100개씩 받습니다."""
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "vibe-tracker",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    items: List[Any] = []
    for page in range(1, max_pages + 1):
        url = f"https://api.github.com{path}"
        if max_pages > 1:
            url += f"{'&' if '?' in path else '?'}per_page=100&page={page}"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers, method=method if body is not None else "GET"), timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if body is not None:
                raise HTTPException(502, detail=f"GitHub에 올리지 못했습니다 ({exc.code}). 토큰의 Issues 또는 Pull requests 쓰기 권한과 대화 잠금 여부를 확인해 주세요.") from None
            if exc.code == 410 and max_pages > 1:   # Issues 를 꺼 둔 저장소
                return items
            if exc.code in (401, 403, 404):
                detail = f"GitHub에서 읽지 못했습니다 ({exc.code}). '브랜치·Token 설정'에서 토큰과 {permission} 읽기 권한을 확인해 주세요."
            else:
                detail = f"GitHub 응답 오류 ({exc.code})"
            raise HTTPException(status_code=502, detail=detail) from None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            raise HTTPException(status_code=502, detail="GitHub에 연결하지 못했습니다. 네트워크를 확인해 주세요.") from None
        if max_pages == 1:
            return data
        items.extend(data)
        if len(data) < 100:
            break
    return items


def summarize_pull(pr: Dict[str, Any]) -> Dict[str, Any]:
    if pr.get("merged_at"):
        state = "merged"
    elif pr["state"] == "closed":
        state = "closed"
    else:
        state = "draft" if pr.get("draft") else "open"
    text = f"{pr['title']}\n{pr.get('body') or ''}\n{pr['head']['ref']}"
    return {
        "number": pr["number"],
        "title": pr["title"],
        "state": state,
        "author": (pr.get("user") or {}).get("login", ""),
        "head": pr["head"]["ref"],
        "base": pr["base"]["ref"],
        "created_at": pr["created_at"],
        "updated_at": pr["updated_at"],
        "merged_at": pr.get("merged_at") or "",
        "closed_at": pr.get("closed_at") or "",
        "url": pr["html_url"],
        "issues": find_refs(text, ""),
    }


def list_raw_pulls(name: str, token: str) -> List[Dict[str, Any]]:
    return github_get(f"/repos/{name}/pulls?state=all&sort=created&direction=desc", token, max_pages=3)


def fetch_pulls(repo_id: int) -> List[Dict[str, Any]]:
    return [summarize_pull(p) for p in list_raw_pulls(*get_github_target(repo_id))]


def fetch_pull_detail(repo_id: int, number: int) -> Dict[str, Any]:
    name, token = get_github_target(repo_id)
    base = f"/repos/{name}/pulls/{number}"
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [
            pool.submit(github_get, base, token),
            pool.submit(github_get, f"{base}/commits", token, 3),
            pool.submit(github_get, f"{base}/files", token, 3),
            pool.submit(github_get, f"{base}/reviews", token, 3),
        ]
        pr, commits, files, reviews = [j.result() for j in jobs]

    # 사람마다 마지막 승인 · 변경 요청만 남깁니다 (의견만 단 리뷰는 그 결정을 바꾸지 않음).
    review_state: Dict[str, str] = {}
    for r in reviews:
        user = (r.get("user") or {}).get("login", "")
        if r["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED") or user not in review_state:
            review_state[user] = r["state"]

    result = summarize_pull(pr)
    # 다른 브랜치를 합친 머지 커밋은 이 PR 과 상관없는 이슈 번호를 끌고 오므로 뺍니다.
    messages = "\n".join(c["commit"]["message"] for c in commits if len(c["parents"]) < 2)
    result.update({
        "body": pr.get("body") or "",
        "issues": sorted(set(result["issues"]) | set(find_refs(messages, ""))),
        "additions": pr.get("additions", 0),
        "deletions": pr.get("deletions", 0),
        "file_count": pr.get("changed_files", len(files)),
        "commit_count": pr.get("commits", len(commits)),
        "comment_count": pr.get("comments", 0) + pr.get("review_comments", 0),
        "conversation_count": pr.get("comments", 0),
        "mergeable": pr.get("mergeable"),
        "reviews": [{"user": u, "state": s} for u, s in review_state.items()],
        "commits": [
            {
                "hash": c["sha"][:7],
                "date": c["commit"]["committer"]["date"],
                "author": c["commit"]["author"]["name"],
                "message": c["commit"]["message"].splitlines()[0] if c["commit"]["message"] else "",
            }
            for c in reversed(commits)
        ],
        "files": [
            {
                "path": f["filename"],
                "status": f["status"],
                "additions": f["additions"],
                "deletions": f["deletions"],
                "patch": (f.get("patch") or "")[:PATCH_LIMIT],
                "truncated": len(f.get("patch") or "") > PATCH_LIMIT,
            }
            for f in files
        ],
    })
    return result
