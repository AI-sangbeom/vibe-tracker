"""GitHub PR 과 이슈를 잇습니다 — 이슈 맵의 PR 표시용.

근거(가장 강한 것이 kind):
- mention: PR 제목 · 설명 · 브랜치 이름이나 PR 안의 커밋 메시지에 ISS-번호가 있음
- commit:  이슈에 연결된 커밋이 PR 에 들어 있음
- files:   (열린 PR 만) 이슈를 고칠 때 건드린 코드를 PR 이 다시 고침 — 이슈 번호를 적지 않은 PR 이
           어떤 이슈에 영향을 줄 수 있는지 보려는 것이라, 머지된 PR 에는 붙이지 않음

머지된 PR 의 커밋은 받아 둔 클론에서 읽고, 열린 PR 은 아직 클론에 없을 수 있어 GitHub 에 묻습니다.
"""

from __future__ import annotations

import json
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .database import require_repo
from .git_analyzer import collect_issue_files, find_refs, git_output, is_code_file, load_history, remap_ids, summarize_names
from .github_client import get_github_target, github_get, list_raw_pulls, summarize_pull

CACHE_SECONDS = 60     # 여러 화면이 켜져 있어도 GitHub 에는 1분에 한 번만 묻습니다.
BODY_LIMIT = 1500

PullCommits = List[Tuple[str, str]]  # (해시, 메시지). 머지 커밋은 뺌

_github_cache: Dict[int, Tuple[float, str, List[Dict[str, Any]]]] = {}  # 저장소 → (읽은 때, owner/name, PR)
_open_detail_cache: Dict[Tuple[str, int, str], Tuple[PullCommits, List[str]]] = {}  # (저장소, 번호, head) → 커밋 · 파일
_merged_commit_cache: Dict[Tuple[str, str], PullCommits] = {}  # (클론, 머지 커밋) → 커밋


def load_open_detail(name: str, token: str, raw: Dict[str, Any]) -> Dict[str, Any]:
    """열린 PR 하나의 충돌 여부 · 커밋 · 파일. 커밋과 파일은 새 커밋이 올라왔을 때만 다시 읽습니다."""
    base = f"/repos/{name}/pulls/{raw['number']}"
    detail = github_get(base, token)
    key = (name, raw["number"], detail["head"]["sha"])
    if key not in _open_detail_cache:
        commits = github_get(f"{base}/commits", token, 3)
        files = github_get(f"{base}/files", token, 3)
        for old in [k for k in _open_detail_cache if k[:2] == key[:2]]:
            _open_detail_cache.pop(old, None)
        _open_detail_cache[key] = (
            [(c["sha"], c["commit"]["message"]) for c in commits if len(c["parents"]) < 2],
            [f["filename"] for f in files],
        )
    commits, files = _open_detail_cache[key]
    return {"mergeable": detail.get("mergeable"), "pull_commits": commits, "pull_files": files}


def load_github_pulls(repo_id: int) -> List[Dict[str, Any]]:
    """GitHub 에서 읽은 PR. 열린 PR 에는 load_open_detail 의 내용을 더합니다."""
    name, token = get_github_target(repo_id)
    cached = _github_cache.get(repo_id)
    if cached and cached[1] == name and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[2]
    pulls = list_raw_pulls(name, token)
    opened = [p for p in pulls if p["state"] == "open"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for raw, detail in zip(opened, pool.map(lambda p: load_open_detail(name, token, p), opened)):
            raw.update(detail)
    _github_cache[repo_id] = (time.monotonic(), name, pulls)
    return pulls


def merged_commits(repo_dir: Path, merge_sha: str) -> PullCommits:
    """머지된 PR 이 가져온 커밋 (머지 커밋의 첫 부모 이후). 클론에 아직 없으면 빈 목록."""
    key = (str(repo_dir), merge_sha)
    if key not in _merged_commit_cache:
        raw = git_output(repo_dir, "log", "--no-merges", "--format=%x1e%H%x1f%B", f"{merge_sha}^1..{merge_sha}")
        commits = [tuple(chunk.split("\x1f", 1)) for chunk in raw.split("\x1e")[1:]]
        if not commits:
            return []  # 다음 동기화에서 받을 수 있으므로 기억하지 않습니다.
        _merged_commit_cache[key] = commits
    return _merged_commit_cache[key]


def link_pull(
    mentioned: List[str], commits: PullCommits, files: List[str],
    issues: Dict[str, Dict[str, Any]], issue_files: Dict[str, set], touched_by: Counter,
    renumbered: Optional[Dict[str, Dict[str, str]]] = None,
) -> List[Dict[str, Any]]:
    """PR 하나와 이어지는 이슈 목록. mentioned 는 PR 글에 적힌 이슈.
    renumbered 는 snapshot 의 것 — 커밋 메시지에 남은 옛 번호를 지금 번호로 바꿉니다."""
    in_commits = set()
    for sha, message in commits:
        moved = next((v for h, v in (renumbered or {}).items() if sha.startswith(h)), {})
        in_commits.update(remap_ids(find_refs(message, ""), moved))
    pull_code = {f for f in files if is_code_file(f)}
    links = []
    for iid in sorted(issues):
        kinds, reasons = [], []
        if iid in mentioned:
            kinds.append("mention")
            reasons.append("PR 글에서 언급")
        if iid in in_commits:
            kinds.append("mention")
            reasons.append("커밋 메시지에서 언급")
        included = [
            c["hash"] for c in issues[iid].get("commits") or [] if any(sha.startswith(c["hash"]) for sha, _ in commits)
        ]
        if included:
            kinds.append("commit")
            reasons.append(f"이슈의 커밋 포함({summarize_names(included)})")
        # 여러 이슈가 함께 고친 파일은 관련이 약하므로 1 / (고친 이슈 수) 점만 주고, 합이 1 점 이상일 때 잇습니다.
        shared = sorted(pull_code & issue_files.get(iid, set()), key=lambda f: (touched_by[f], f))
        if sum(1 / touched_by[f] for f in shared) >= 1:
            kinds.append("files")
            reasons.append(f"같은 코드를 고침({summarize_names(shared)})")
        if kinds:
            links.append({"issue_id": iid, "kind": kinds[0], "reasons": reasons})
    return links


def build_pull_links(repo_id: int) -> List[Dict[str, Any]]:
    row = require_repo(repo_id)
    pulls = load_github_pulls(repo_id)
    snapshot = json.loads(row["snapshot_json"] or "{}")
    issues = snapshot.get("issues", {})
    repo_dir = Path(row["local_path"])

    issue_files: Dict[str, set] = {}
    if any("pull_files" in p for p in pulls):
        commit_files: Dict[str, set] = defaultdict(set)
        for c in load_history(repo_dir).commits:
            commit_files[c.hash].update(path for path, _, _ in c.stats)
        issue_files = collect_issue_files(issues, commit_files)
    touched_by = Counter(f for files in issue_files.values() for f in files)

    result = []
    for raw in pulls:
        info = summarize_pull(raw)
        if "pull_commits" in raw:
            commits = raw["pull_commits"]
        elif raw.get("merged_at") and raw.get("merge_commit_sha"):
            commits = merged_commits(repo_dir, raw["merge_commit_sha"])
        else:
            commits = []
        info.update({
            "body": (raw.get("body") or "").strip()[:BODY_LIMIT],
            "commit_count": len(commits),
            "file_count": len(raw.get("pull_files", [])),
            "mergeable": raw.get("mergeable"),
            "links": link_pull(
                info["issues"], commits, raw.get("pull_files", []), issues, issue_files, touched_by,
                snapshot.get("renumbered"),
            ),
            # 이 브랜치에는 아직 없는 이슈 (PR 이 새로 만든 이슈 문서 등)
            "unknown_issues": sorted(
                (set(info["issues"]) | set(find_refs("\n".join(m for _, m in commits), ""))) - set(issues)
            ),
        })
        result.append(info)
    return result
