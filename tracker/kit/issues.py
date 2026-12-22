"""문서 도구 — 기능 문서의 요약표를 만들고, 닫는 커밋으로 GitHub 이슈를 닫는다.

이슈는 GitHub Issues 에서 관리한다 (docs/issues.md, 규칙은 AGENTS.md §1). 저장소에 이슈 파일을 두지 않는다.

  python tools/docs/issues.py features          # 이슈에 적을 기능 이름 목록
  python tools/docs/issues.py index             # docs/features/*.md 요약표 다시 만들기
  python tools/docs/issues.py index --check     # 바뀔 게 있거나 이슈 파일이 남아 있으면 1 로 끝남 (커밋 전)
  python tools/docs/issues.py github --dry-run  # 닫을 이슈 미리 보기 (실제로는 {{BRANCH}} push 때 Actions 가 돌림)

기능 이름은 '<분야> / <기능>' — docs/features/<분야 파일>.md 의 '# 분야' 제목과 '## 기능' 제목 그대로다.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ISSUES_DIR = ROOT / "docs" / "issues"   # 이제 없는 폴더 — 옛 브랜치를 머지하며 되살아나면 알린다
FEATURES_DIR = ROOT / "docs" / "features"


# ---------------------------------------------------------------- 기능 문서
def gh_slug(text: str, seen: dict) -> str:
    """GitHub 제목 앵커와 같은 규칙 (같은 제목이 또 나오면 -1, -2 …)."""
    s = "".join(ch for ch in text.strip().lower() if ch in " -_" or unicodedata.category(ch)[0] in "LN")
    s = s.replace(" ", "-")
    n = seen.get(s, 0)
    seen[s] = n + 1
    return s if n == 0 else f"{s}-{n}"


@dataclass
class Feature:
    category: str
    name: str
    file: Path
    anchor: str

    @property
    def key(self) -> str:
        return f"{self.category} / {self.name}"


def load_features() -> dict[str, Feature]:
    feats: dict[str, Feature] = {}
    for f in sorted(FEATURES_DIR.glob("*.md")):
        if f.name == "README.md":
            continue
        category = None
        seen: dict = {}
        in_code = False
        for line in f.read_text(encoding="utf-8").split("\n"):
            if line.startswith("```"):
                in_code = not in_code
            if in_code:
                continue
            m = re.match(r"^(#{1,6}) (.+)$", line)
            if not m:
                continue
            anchor = gh_slug(m.group(2), seen)
            if m.group(1) == "#" and category is None:
                category = m.group(2).strip()
            elif m.group(1) == "##" and category:
                feat = Feature(category, m.group(2).strip(), f, anchor)
                feats[feat.key] = feat
    return feats


def _cell(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ").strip() or "-"


def render_feature_file(path: Path, feats: list[Feature]) -> str:
    """기능 문서의 요약표를 각 절의 분류 · 사용 여부 · 기본값 줄로 다시 쓴다."""
    text = path.read_text(encoding="utf-8")
    by_name = {f.name: f for f in feats}
    current: Feature | None = None
    rows = []  # 요약표용 (feature, {분류, 사용 여부, 기본값})
    for line in text.split("\n"):
        m = re.match(r"^## (.+)$", line)
        if m:
            current = by_name.get(m.group(1).strip())
            if current:
                rows.append((current, {}))
        mm = re.match(r"^- \*\*(분류|사용 여부|기본값)\*\*: (.*)$", line)
        if current and mm:
            rows[-1][1][mm.group(1)] = mm.group(2)

    # 요약표 다시 쓰기 ('| 기능 |' 로 시작하는 첫 표)
    table = ["| 기능 | 분류 | 사용 여부 | 기본값 |", "|---|---|---|---|"]
    for feat, meta in rows:
        table.append(
            f"| [{_cell(feat.name)}](#{feat.anchor}) | "
            f"{_cell(meta.get('분류', ''))} | {_cell(meta.get('사용 여부', ''))} | {_cell(meta.get('기본값', ''))} |"
        )
    text = re.sub(r"^\| 기능 \|.*?(?=\n\n)", "\n".join(table), text, count=1, flags=re.S | re.M)
    return text


def render_features_readme(feats: dict[str, Feature]) -> str:
    path = FEATURES_DIR / "README.md"
    text = path.read_text(encoding="utf-8")
    by_file: dict[str, list[Feature]] = {}
    for f in feats.values():
        by_file.setdefault(f.file.name, []).append(f)

    def repl(m: re.Match) -> str:
        rows = ["| 분야 | 다루는 기능 | 기능 수 |", "|---|---|---|"]
        for line in m.group(0).split("\n")[2:]:
            cells = [c.strip() for c in line.strip("|").split("|")]
            fm = re.search(r"\]\(([\w\-]+\.md)\)", cells[0])
            fs = by_file.get(fm.group(1), []) if fm else []
            rows.append(f"| {cells[0]} | {cells[1]} | {len(fs)} |")
        return "\n".join(rows)

    return re.sub(r"^\| 분야 \|.*?(?=\n\n)", repl, text, count=1, flags=re.S | re.M)


# ---------------------------------------------------------------- 검사
def build() -> tuple[dict[Path, str], list[str]]:
    feats = load_features()
    errors = [f"{p.relative_to(ROOT)}: 이슈 파일은 쓰지 않습니다 — 내용이 GitHub 이슈에 있는지 보고 지우세요 (AGENTS.md §1)"
              for p in sorted(ISSUES_DIR.glob("ISS-*.md"))]
    outputs: dict[Path, str] = {}
    by_file: dict[Path, list[Feature]] = {}
    for f in feats.values():
        by_file.setdefault(f.file, []).append(f)
    for path, fs in by_file.items():
        outputs[path] = render_feature_file(path, fs)
    outputs[FEATURES_DIR / "README.md"] = render_features_readme(feats)
    return outputs, errors


# ---------------------------------------------------------------- 명령
def cmd_index(args) -> int:
    outputs, errors = build()
    for e in errors:
        print(f"[오류] {e}", file=sys.stderr)
    changed = [p for p, t in outputs.items() if not p.exists() or p.read_text(encoding="utf-8") != t]
    if args.check:
        for p in changed:
            print(f"[다시 만들어야 함] {p.relative_to(ROOT)} — python tools/docs/issues.py index", file=sys.stderr)
        return 1 if (errors or changed) else 0
    for p in changed:
        p.write_text(outputs[p], encoding="utf-8")
        print(f"갱신: {p.relative_to(ROOT)}")
    if not changed:
        print("바뀐 것 없음")
    return 1 if errors else 0


# ---------------------------------------------------------------- GitHub 이슈 닫기
# 이슈는 GitHub 가 원본이다 — 본문 · 제목은 건드리지 않는다. {{BRANCH}} 에 'Issue: ISS-번호' 커밋이 들어오면 그 커밋 메시지를
# 댓글로 달고 닫는다 (.github/workflows/issues-github.yml). 커밋만 있고 이슈가 없으면 닫힌 이슈로 만들어 둔다.
# 이슈 번호는 본문 첫 줄의 표식(<!-- {{REPO}}-issue: ISS-006 -->)이나 제목의 [ISS-006] 에서 읽는다.
GH_LABEL = "이슈 기록"
GH_MARK = "<!-- {{REPO}}-issue: {} -->"
GH_MARK_RE = re.compile(r"<!-- {{REPO}}-issue: (ISS-\d{3,}) -->")
GH_TITLE_RE = re.compile(r"^\[(ISS-\d{3,})\]")
GH_DONE = "해결"
GH_LABEL_COLORS = {"이슈 기록": "5319e7", "상태": "fbca04", "심각도": "d93f0b", "분야": "0e8a16",
                   "기능 추가": "a2eeef"}
ISSUE_TRAILER_RE = re.compile(r"^Issue: (ISS-\d{3,})\s*$", re.M)


class GitHubAPI:
    """GitHub REST API 의 필요한 부분만 (표준 라이브러리 urllib — 어디서나 그대로 돈다)."""

    def __init__(self, repo: str, token: str):
        self.repo, self.token = repo, token

    def _call(self, method: str, path: str, data=None):
        import json
        import urllib.request
        url = path if path.startswith("https://") else f"https://api.github.com/repos/{self.repo}{path}"
        req = urllib.request.Request(url, method=method, data=None if data is None else json.dumps(data).encode())
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode()
        return json.loads(text) if text else None

    def _paged(self, path: str) -> list:
        out, page = [], 1
        sep = "&" if "?" in path else "?"
        while True:
            items = self._call("GET", f"{path}{sep}per_page=100&page={page}")
            out += items
            if len(items) < 100:
                return out
            page += 1

    def list_issues(self) -> list:
        from urllib.parse import quote
        items = self._paged(f"/issues?state=all&labels={quote(GH_LABEL)}")
        return [i for i in items if "pull_request" not in i]

    def list_labels(self) -> list[str]:
        return [label["name"] for label in self._paged("/labels")]

    def create_label(self, name: str, color: str) -> None:
        self._call("POST", "/labels", {"name": name, "color": color})

    def create_issue(self, title: str, body: str, labels: list[str]) -> dict:
        return self._call("POST", "/issues", {"title": title, "body": body, "labels": labels})

    def update_issue(self, number: int, **fields) -> None:
        self._call("PATCH", f"/issues/{number}", fields)

    def list_comments(self, number: int) -> list:
        return self._paged(f"/issues/{number}/comments")

    def comment(self, number: int, body: str) -> None:
        self._call("POST", f"/issues/{number}/comments", {"body": body})


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def github_repo() -> str:
    """owner/name — CI 는 GITHUB_REPOSITORY, 로컬은 origin 주소에서 (주소 안의 계정 · 토큰은 버림)."""
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"]
    url = _git("remote", "get-url", "origin").strip()
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url)
    if not m:
        raise SystemExit("GitHub 저장소를 모릅니다 — --repo owner/name")
    return m.group(1)


def closing_commits() -> dict[str, tuple[str, str]]:
    """이슈 번호 → (커밋 해시, 메시지) — 현재 HEAD 기록에서 'Issue: ISS-번호' 줄이 있는 가장 최근 커밋."""
    out: dict[str, tuple[str, str]] = {}
    for rec in _git("log", "--grep", "^Issue: ISS-[0-9]", "--format=%H%x00%B%x1e").split("\x1e"):
        if "\x00" not in rec:
            continue
        sha, msg = rec.strip("\n").split("\x00", 1)
        for iid in ISSUE_TRAILER_RE.findall(msg):
            out.setdefault(iid, (sha, msg.strip()))   # git log 는 최근 커밋이 먼저
    return out


def issue_id(gi: dict) -> str:
    m = GH_MARK_RE.search(gi.get("body") or "") or GH_TITLE_RE.match(gi.get("title") or "")
    return m.group(1) if m else ""


def _closed_labels(labels: list[str], msg: str = "") -> list[str]:
    keep = [name for name in labels if not name.startswith("상태: ")]
    m = re.search(r"^기능: (.+)$", msg, re.M)
    if m and not any(name.startswith("분야: ") for name in keep):
        keep += [f"분야: {key.split(' / ')[0].strip()}" for key in m.group(1).split(", ")]
    return list(dict.fromkeys([GH_LABEL, *keep, f"상태: {GH_DONE}"]))


def _close_comment(sha: str, msg: str) -> str:
    return f"해결 — 커밋 {sha}\n\n```text\n{msg}\n```\n"


def _ensure_labels(api, names) -> None:
    have = set(api.list_labels())
    for name in sorted(set(names) - have):
        api.create_label(name, GH_LABEL_COLORS.get(name.split(":")[0].strip(), "c5def5"))


def github_sync(api, dry_run: bool = False, log=print) -> int:
    """닫는 커밋 → GitHub 이슈 닫기. api 는 GitHubAPI 와 같은 메서드를 가진 것."""
    remote: dict[str, dict] = {}
    for gi in api.list_issues():
        iid = issue_id(gi)
        if iid and (iid not in remote or gi.get("state") == "open"):
            remote[iid] = gi
    closing = closing_commits()

    actions = []   # (설명, 함수)
    needed: set[str] = set()
    for iid, gi in sorted(remote.items()):
        if iid not in closing or gi.get("state") != "open":
            continue
        sha, msg = closing[iid]
        if any(sha in (c.get("body") or "") for c in api.list_comments(gi["number"])):
            log(f"[그대로] {iid} #{gi['number']} — {sha[:7]} 로 닫은 뒤 다시 연 이슈")
            continue
        labels = _closed_labels([label["name"] for label in gi.get("labels", [])], msg)
        needed |= set(labels)

        def close(n=gi["number"], s=sha, mm=msg, lb=labels):
            api.comment(n, _close_comment(s, mm))
            api.update_issue(n, state="closed", state_reason="completed", labels=lb)
        actions.append((f"닫음 {iid} #{gi['number']} ← {sha[:7]}", close))
    for iid, (sha, msg) in sorted(closing.items()):
        if iid in remote:
            continue
        labels = _closed_labels([], msg)
        needed |= set(labels)
        title = f"[{iid}] " + msg.split("\n", 1)[0]
        body = GH_MARK.format(iid) + "\n> GitHub 이슈 없이 닫는 커밋만 남은 이슈를 옮긴 것입니다.\n\n" + _close_comment(sha, msg)

        def backfill(t=title, b=body, lb=labels):
            made = api.create_issue(t, b, lb)
            api.update_issue(made["number"], state="closed", state_reason="completed")
        actions.append((f"닫힌 채로 만듦 {iid} ← {sha[:7]}", backfill))

    if not actions:
        log("GitHub Issues: 바뀐 것 없음")
        return 0
    if not dry_run:
        _ensure_labels(api, needed)
    for desc, fn in actions:
        log(("[미리보기] " if dry_run else "") + desc)
        if not dry_run:
            fn()
    return 0


def cmd_github(args) -> int:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        print("GITHUB_TOKEN(또는 GH_TOKEN)이 없습니다 — 보통은 {{BRANCH}} push 때 GitHub Actions 가 돌립니다", file=sys.stderr)
        return 1
    repo = args.repo or github_repo()
    return github_sync(GitHubAPI(repo, token), dry_run=args.dry_run)


def cmd_features(_args) -> int:
    for key in load_features():
        print(key)
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    x = sub.add_parser("index", help="기능 문서 요약표 다시 만들기")
    x.add_argument("--check", action="store_true", help="바뀔 게 있거나 이슈 파일이 남아 있으면 1")
    x.set_defaults(func=cmd_index)

    f = sub.add_parser("features", help="기능 이름 목록")
    f.set_defaults(func=cmd_features)

    g = sub.add_parser("github", help="닫는 커밋으로 GitHub 이슈 닫기 (보통 GitHub Actions 가 돌림)")
    g.add_argument("--dry-run", action="store_true", help="GitHub 를 바꾸지 않고 할 일만 출력")
    g.add_argument("--repo", help="owner/name (기본: GITHUB_REPOSITORY 또는 origin)")
    g.set_defaults(func=cmd_github)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
