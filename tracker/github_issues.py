"""GitHub Issues 에 올라간 이슈 기록 읽기 (보기 전용).

이슈 도구(tools/docs/issues.py)는 어느 브랜치에서 만든 이슈든 GitHub 에 `[ISS-번호] 제목` 으로 올립니다.
동기화하는 브랜치의 docs/issues/ 에는 없는 이슈까지 보이도록 GitHub 의 이슈를 먼저 씁니다
(합치는 규칙은 git_analyzer.merge_github_issues).
번호가 없는 일반 GitHub 이슈는 읽지 않습니다 — 앱이 이슈를 ISS-번호로 구분합니다.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from . import config
from .config import COMMIT_HASH_PATTERN, DONE_STATUSES
from .git_analyzer import closing_message_body, closing_text_to_sections, find_code_mentions, find_refs
from .github_client import find_github_name, github_get
from .issue_docs import display_body, read_summaries, split_features

ISSUE_LABEL = "이슈 기록"   # tracker/kit/issues.py 의 GH_LABEL 과 같게
MAX_PAGES = 10

MARK_PATTERN = re.compile(r"<!--\s*\S+-issue:\s*(ISS-\d+)\s*-->", re.I)
TITLE_PATTERN = re.compile(r"^\[(ISS-\d+)\]\s*", re.I)
# 파일 없이 닫는 커밋만 남은 이슈는 도구가 커밋 메시지를 코드 칸에 넣어 올립니다.
CLOSING_PATTERN = re.compile(r"^(`{3,})text\n(.*)\n\1\s*$", re.S | re.M)
# 표 없이 GitHub 에 바로 적은 이슈는 본문 첫 줄에 기능을 적습니다. 화면에는 이슈 제목 아래에 따로 나옵니다.
# 앱에서 고른 커밋은 그 아래 '앞선 커밋:' 줄에 있고, 화면에는 연결된 커밋으로 나옵니다.
FEATURE_LINE = re.compile(r"\A(?:기능:.*\n*)?(?:앞선 커밋:.*(?:\n+|\Z))?")
# 이슈 파일을 GitHub 로 옮기며 경과에 남긴 줄: "… 앞선 커밋 abc1234, def5678 …"
PRIOR_PATTERN = re.compile(r"앞선 커밋:?\s*(`?[0-9a-f]{7,40}`?(?:\s*,\s*`?[0-9a-f]{7,40}`?)*)")
BRANCH_PATTERN = re.compile(r"/blob/([^)\s]+?)/docs/issues/")

Records = Dict[str, Dict[str, Any]]


def read_info_table(body: str) -> Tuple[Dict[str, str], str]:
    """본문 맨 위의 표(상태 · 심각도 · 기능 …) → (칸 이름: 값, 표 아래 글). 표가 없으면 ({}, 본문)."""
    lines = body.splitlines()
    for i, line in enumerate(lines[:-2]):
        if line.startswith("## "):
            break
        if line.startswith("| 상태 |"):
            head, row = ([c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", x)[1:-1]] for x in (line, lines[i + 2]))
            return {k: "" if v == "-" else v for k, v in zip(head, row)}, "\n".join(lines[i + 3:])
    return {}, body


def read_status(raw: Dict[str, Any], table: Dict[str, str]) -> str:
    if raw["state"] == "closed":   # 닫힌 뒤에는 라벨이 옛 상태로 남아 있을 수 있음
        return "완료" if raw.get("state_reason") in (None, "completed") else "취소"
    labels = [label["name"] for label in raw.get("labels") or []]
    status = next((name.split(":", 1)[1].strip() for name in labels if name.startswith("상태:")), "")
    status = status or re.sub(r"^\W+", "", table.get("상태", ""))
    return "open" if not status or status in DONE_STATUSES + ("해결",) else status   # 다시 연 이슈


def read_kind(raw: Dict[str, Any]) -> str:
    """새 기능이면 feature, 아니면 bug. enhancement 는 GitHub 가 저장소마다 만들어 두는 라벨입니다."""
    labels = {label["name"] for label in raw.get("labels") or []}
    return "feature" if labels & {"기능 추가", "enhancement"} else "bug"


def parse_issue(raw: Dict[str, Any]) -> Optional[Tuple[str, Dict[str, Any]]]:
    """GitHub 이슈 하나 → (ISS-번호, 기록). 이슈 도구가 만든 것이 아니면 None."""
    title, body = raw.get("title") or "", (raw.get("body") or "").replace("\r\n", "\n")
    m = MARK_PATTERN.search(body) or TITLE_PATTERN.match(title)
    if not m or "pull_request" in raw:
        return None
    iid = m.group(1).upper()
    table, text = read_info_table(body)
    closing = None if table else CLOSING_PATTERN.search(text)
    text = closing_text_to_sections(closing.group(2) if closing else text)
    features = table.get("기능") or next(iter(re.findall(r"^기능:\s*(.+)$", text, re.M)), "")
    branch = BRANCH_PATTERN.search(body)
    user = raw.get("user") or {}
    return iid, {
        "author": "" if user.get("type") == "Bot" else user.get("login") or "",   # 자동화가 올린 것은 누가 등록했는지 모름
        "number": raw["number"],
        "url": raw.get("html_url") or "",
        "branch": branch.group(1) if branch else "",
        "closed": raw["state"] == "closed",
        "copied": bool(table or closing),   # 이슈 파일이나 닫는 커밋을 옮겨 적은 본문
        "title": TITLE_PATTERN.sub("", title).strip() or iid,
        "status": read_status(raw, table),
        "features": split_features(features.replace(", ", "\n")),
        "related_commits": COMMIT_HASH_PATTERN.findall(" ".join([table.get("앞선 커밋", ""), *PRIOR_PATTERN.findall(body)])),
        "refs": find_refs(f"{title}\n{body}", iid),
        "kind": read_kind(raw),
        **read_summaries(text, read_kind(raw)),
        "body": closing_message_body(text) if closing else FEATURE_LINE.sub("", display_body(text)),
        "mentions": find_code_mentions(text),
    }


def fetch_issue_records(row: Any) -> Records:
    """저장소의 GitHub 이슈 기록. GitHub 저장소가 아니면 빈 사전, 읽지 못하면 HTTPException."""
    name = find_github_name(row)
    if not name:
        return {}
    token = (row["github_token"] or config.ENV_GITHUB_TOKEN or "").strip()
    raws: List[Dict[str, Any]] = github_get(
        f"/repos/{name}/issues?state=all&labels={quote(ISSUE_LABEL)}", token, MAX_PAGES, permission="Issues")
    records: Records = {}
    for iid, rec in filter(None, map(parse_issue, raws)):   # 최신 이슈부터
        if iid not in records or (records[iid]["closed"] and not rec["closed"]):
            records[iid] = rec
    return records


def revision_of(records: Records) -> str:
    """화면이 GitHub 이슈가 바뀌었는지 알아보는 값."""
    if not records:
        return ""
    return hashlib.sha1(json.dumps(records, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]
