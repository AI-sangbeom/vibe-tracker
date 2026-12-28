"""GitHub의 이슈·PR 댓글과 이슈 내용 고치기. 코드는 올리지 않습니다."""

import difflib
import hashlib
import json
import re

from fastapi import HTTPException

from .github_client import github_get, github_request
from .github_issues import ISSUE_LABEL, MARK_PATTERN, MAX_PAGES, TITLE_PATTERN, parse_issue, read_kind
from .issue_docs import RECORD_SECTIONS, record_body, sections_of

STATUS_LABEL = "상태: "
STATUSES = ["발생", "원인 조사", "해결 중", "확인 필요", "보류"]   # 닫기는 커밋의 Issue: 줄이 합니다 (AGENTS.md)
KIND_LABELS = {"stop": "심각도: 현장 중단", "slow": "심각도: 성능 저하", "minor": "심각도: 경미", "feature": "기능 추가"}


def require_token(token: str):
    if not token:
        raise HTTPException(400, detail="Token 설정에서 GitHub 토큰을 등록해 주세요.")


def comments(name: str, token: str, number: int, page: int = 1, body=None):
    # GitHub의 PR 일반 대화도 Issues API를 사용합니다.
    path = f"/repos/{name}/issues/{number}/comments"
    if body is None:
        rows = github_get(f"{path}?per_page=50&page={page}", token, permission="Issues / Pull requests")
    else:
        require_token(token)
        if not body.strip() or len(body) > 65536:
            raise HTTPException(400, detail="댓글을 1~65,536자로 입력해 주세요.")
        rows = [github_request(path, token, 1, "Issues / Pull requests", {"body": body})]
    return [{"id": c["id"], "author": (c.get("user") or {}).get("login", ""),
             "created_at": c["created_at"], "body": c.get("body") or ""} for c in rows]


def issue_version(raw: dict) -> str:
    """고치는 사이에 다른 사람이 바꿨는지 알아보는 값. 댓글만 달려도 바뀌는 updated_at 은 쓰지 않습니다."""
    labels = sorted(label["name"] for label in raw.get("labels") or [])
    text = json.dumps([raw["title"], raw.get("body") or "", raw["state"], labels], ensure_ascii=False)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def read_issue(name: str, token: str, number: int):
    """(GitHub 의 답, 화면에서 고칠 내용). 이 앱이 다루는 이슈 기록만 엽니다."""
    raw = github_get(f"/repos/{name}/issues/{number}", token, permission="Issues")
    parsed = parse_issue(raw)
    if not parsed:
        raise HTTPException(404, detail="GitHub에서 이 이슈 기록을 찾지 못했습니다. 새로고침해 주세요.")
    status = next((label["name"][len(STATUS_LABEL):] for label in raw.get("labels") or [] if label["name"].startswith(STATUS_LABEL)), "")
    # 버그 형식으로 이미 적은 기능 이슈에 빈 절을 더 만들지 않습니다.
    old_form = re.search(r"^## (?:증상|원인|해결)\s*$", raw.get("body") or "", re.M)
    sections = RECORD_SECTIONS if old_form else sections_of(read_kind(raw))
    return raw, {"name": name, "issue_id": parsed[0], "title": TITLE_PATTERN.sub("", raw["title"]).strip(),
                 "body": (raw.get("body") or "").replace("\r\n", "\n"), "status": status, "statuses": STATUSES, "sections": sections,
                 "closed": raw["state"] == "closed", "version": issue_version(raw)}


def edit_issue(name: str, token: str, number: int, edited: dict, confirmed: bool):
    """바뀐 내용을 돌려주고, confirmed 이면 GitHub 이슈에 올립니다. 이슈의 제목 · 본문 · 상태 라벨만 바꿉니다."""
    require_token(token)
    raw, now = read_issue(name, token, number)
    if edited["name"] != name or edited["version"] != now["version"]:
        raise HTTPException(409, detail="그사이 GitHub의 이슈가 바뀌었습니다. 적은 내용을 복사해 두고 창을 다시 열어 주세요.")
    title, body, status = " ".join(edited["title"].split()), edited["body"].replace("\r\n", "\n"), edited["status"]
    if not title or len(title) > 200 or len(body) > 65536:
        raise HTTPException(400, detail="제목은 1~200자, 본문은 65,536자까지 적을 수 있습니다.")
    payload = {}
    if title != now["title"]:
        prefix = TITLE_PATTERN.match(raw["title"])
        payload["title"] = (prefix.group(0) if prefix else "") + title
    if body != now["body"]:
        payload["body"] = body
    if status != now["status"]:
        if status not in STATUSES or now["closed"]:
            raise HTTPException(400, detail="이 상태로는 바꿀 수 없습니다.")
        payload["labels"] = [label["name"] for label in raw["labels"] if not label["name"].startswith(STATUS_LABEL)] + [STATUS_LABEL + status]
    # 첫 줄 표식이나 번호를 지우면 앱과 GitHub Actions 가 이슈를 알아보지 못합니다.
    parsed = parse_issue({**raw, "title": payload.get("title", raw["title"]), "body": body})
    if not parsed or parsed[0] != now["issue_id"]:
        raise HTTPException(400, detail="본문 첫 줄의 이슈 번호 표식은 지우거나 바꿀 수 없습니다.")
    changes = {
        "title": [now["title"], title] if "title" in payload else None,
        "status": [now["status"], status] if "labels" in payload else None,
        "diff": list(difflib.unified_diff(now["body"].split("\n"), body.split("\n"), lineterm=""))[2:],
    }
    if confirmed and payload:
        github_request(f"/repos/{name}/issues/{number}", token, 1, "Issues", payload, method="PATCH")
    return {"changed": bool(payload), "changes": changes}


def pick_issue_id(name: str, token: str, wanted: str, known: set) -> str:
    """새 이슈의 번호. 닫힌 이슈와 앱에만 있는 기록(known)의 번호도 다시 쓰지 않습니다."""
    used = {int(m.group(1)) for m in (re.fullmatch(r"ISS-(\d+)", iid, re.I) for iid in known) if m}
    for raw in github_get(f"/repos/{name}/issues?state=all", token, MAX_PAGES, permission="Issues"):
        for m in (TITLE_PATTERN.match(raw.get("title") or ""), MARK_PATTERN.search(raw.get("body") or "")):
            if m:
                used.add(int(m.group(1)[4:]))
    if not wanted.strip():
        return f"ISS-{max(used, default=0) + 1:03d}"
    m = re.fullmatch(r"(?:ISS-)?(\d{1,6})", wanted.strip(), re.I)
    if not m:
        raise HTTPException(400, detail="GitHub에 등록할 이슈 ID는 ISS-001처럼 적어 주세요.")
    issue_id = f"ISS-{int(m.group(1)):03d}"
    if int(m.group(1)) in used:
        raise HTTPException(409, detail=f"이미 있는 이슈 번호입니다: {issue_id}")
    return issue_id


def create_issue(name: str, token: str, new: dict, sections: dict, commits: list, known: set):
    """등록할 내용을 돌려주고, confirmed 이면 GitHub 이슈를 만듭니다. 본문 형식과 라벨은 AGENTS.md 1절을 따릅니다."""
    require_token(token)
    if new["name"] != name:
        raise HTTPException(409, detail="GitHub 저장소가 변경되었습니다. 새로고침해 주세요.")
    title, feature = " ".join(new["title"].split()), " ".join(new["feature"].split())
    if new["kind"] not in KIND_LABELS:
        raise HTTPException(400, detail="이슈의 종류를 골라 주세요.")
    # 확인 창에 보여 준 번호를 그대로 받아, 그사이 쓰였으면(두 번 눌렀을 때도) 만들지 않습니다.
    issue_id = pick_issue_id(name, token, new["issue_id"], known)
    content = record_body(sections)
    body = f"<!-- vibe-tracker-issue: {issue_id} -->\n" + (f"기능: {feature}\n" if feature else "")
    body += (f"앞선 커밋: {', '.join(commits)}\n" if commits else "") + f"\n{content}\n"   # github_issues.py 가 이 줄로 커밋을 잇습니다
    if not title or len(title) > 200 or len(body) > 65536:
        raise HTTPException(400, detail="제목은 1~200자, 본문은 65,536자까지 적을 수 있습니다.")
    labels = [ISSUE_LABEL, STATUS_LABEL + STATUSES[0], KIND_LABELS[new["kind"]]]
    if feature:
        labels.append("분야: " + feature.split(" / ")[0])
    result = {"issue_id": issue_id, "title": title, "feature": feature, "content": content, "labels": labels, "commits": commits}
    if not new["confirmed"]:
        return {**result, "author": github_get("/user", token, permission="Issues").get("login", "")}
    made = github_request(f"/repos/{name}/issues", token, 1, "Issues", {"title": f"[{issue_id}] {title}", "body": body, "labels": labels})
    # 저장소에 쓰기 권한이 없는 계정이면 GitHub 가 라벨을 말없이 뺍니다. 라벨이 없으면 앱이 이슈를 읽지 못합니다.
    return {**result, "number": made["number"], "labeled": ISSUE_LABEL in [label["name"] for label in made.get("labels") or []]}
