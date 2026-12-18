"""이슈 기록 도구 — 진행 중인 이슈를 이슈 폴더에 파일로 두고, 해결되면 커밋 메시지로 옮긴다.

이슈 하나 = 파일 하나 (<이슈 폴더>/ISS-001.md). 파일 머리말(--- ... ---)에 상태 · 기능을 적고,
본문에 증상 · 원인 · 해결 · 확인을 적는다. 해결되면 `close` 가 파일을 지우고 그 내용으로 커밋 메시지 초안을 만든다 —
해결된 이슈는 git 기록(`git log --grep "^Issue: ISS-001$"`)에만 남는다.
목차와 기능 문서의 '이슈' 칸은 이 도구가 만든다 — 손으로 고치지 않는다.

  python tools/docs/issues.py features        # --feature 에 쓸 수 있는 이름 목록
  python tools/docs/issues.py new "로그인 후 화면이 멈춤" --feature "<분야> / <기능>" --severity 경미 --ai
      # 어느 브랜치에서든: git fetch → 모든 원격 브랜치 · 닫는 커밋 · GitHub 의 번호 중 최대 + 1 →
      # 파일을 만들고 토큰이 있으면 GitHub 이슈도 바로 만든다 (set 도 바로 맞춤)
  python tools/docs/issues.py set ISS-005 원인 조사 --note "세션 만료 처리 의심"
  python tools/docs/issues.py close ISS-005 --note "재현 10회 중 10회 정상"   # 파일 삭제 + 커밋 메시지 초안
  git commit -F .git/ISSUE_MSG                 # 고친 코드와 함께 커밋
  python tools/docs/issues.py index           # 이슈 목차 · 기능 문서 이슈 칸 다시 만들기
  python tools/docs/issues.py index --check   # 바뀔 게 있거나 기록이 비면 1 로 끝남 (커밋 전 · CI)
  python tools/docs/issues.py github --dry-run   # GitHub Issues 로 옮길 내용 미리 보기 (실제로는 push 때 Actions 가 돌림)

기능 이름은 '<분야> / <기능>' — <기능 문서 폴더>/<분야 파일>.md 의 '# 분야' 제목과 '## 기능' 제목 그대로다.
저장소마다 바꾸는 값은 아래 '설정' 블록에만 있다. Python 3.8+ 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

# ================================================================ 설정 — 저장소마다 여기만 바꾼다
ISSUES_REL = "docs/issues"          # 이슈 폴더 (저장소 루트 기준)
FEATURES_REL = "docs/features"      # 기능 문서 폴더
ID_PREFIX = "ISS"                   # 이슈 번호 접두어 → ISS-001
SYNC_BRANCH = "{{BRANCH}}"                # 개발 브랜치 — GitHub Issues 를 이 브랜치의 이슈 파일에 맞춘다 (워크플로의 branches 와 같게)
REPO_TAG = "{{REPO}}"              # GitHub 본문 표식 <!-- 저장소이름-issue: ISS-001 --> 의 이름 (저장소 이름 권장, 한 번 정하면 바꾸지 않음)
RULES_FILE = "AGENTS.md"            # 작업 규칙 파일 (저장소 루트 기준)
STATUSES = ["발생", "원인 조사", "해결 중", "보류"]  # 해결 완료 = close 로 파일을 지움
ICON = {"발생": "🔴", "원인 조사": "🟠", "해결 중": "🔵", "보류": "⏸"}
SEVERITIES = ["현장 중단", "성능 저하", "경미"]
# ================================================================


def _find_root() -> Path:
    """저장소 루트 — 도구가 어느 폴더에 있든 git 으로 찾는다 (git 이 아니면 지금 폴더)."""
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=Path(__file__).resolve().parent,
                             capture_output=True, text=True, check=True).stdout.strip()
        return Path(out)
    except (OSError, subprocess.CalledProcessError):
        return Path.cwd()


ROOT = _find_root()
ISSUES_DIR = ROOT / ISSUES_REL
FEATURES_DIR = ROOT / FEATURES_REL
INDEX = ISSUES_DIR / "README.md"
try:
    TOOL_CMD = "python " + Path(__file__).resolve().relative_to(ROOT).as_posix()
except ValueError:
    TOOL_CMD = "python " + Path(__file__).name

LAST_ID_FILE = ".last-id"  # 지운 이슈 번호를 다시 쓰지 않도록 마지막 번호를 기억
SECTIONS = ["증상", "원인", "해결", "확인", "남은 일", "경과"]
_P = re.escape(ID_PREFIX)
ID_RE = re.compile(rf"^{_P}-(\d{{3,}})$")


def _rel(path: Path) -> str:
    """루트 기준 상대 경로 (posix) — 출력 · GitHub 링크용."""
    try:
        return Path(path).relative_to(ROOT).as_posix()
    except ValueError:
        return Path(path).as_posix()


def _link(src_dir: Path, target: Path) -> str:
    """src_dir 안의 문서에서 target 으로 가는 상대 링크 (posix)."""
    return Path(os.path.relpath(target, src_dir)).as_posix()


# ---------------------------------------------------------------- 머리말 읽기 · 쓰기
def parse_front_matter(text: str) -> tuple[dict, str]:
    """'---' 로 감싼 머리말을 dict 로. 값은 문자열, '[a, b]' 또는 '  - a' 줄은 리스트."""
    if not text.startswith("---\n"):
        raise ValueError("머리말(---)이 없습니다")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise ValueError("머리말 끝(---)이 없습니다")
    meta: dict = {}
    key = None
    for raw in text[4:end].split("\n"):
        line = raw.rstrip()
        if not line.strip():
            continue
        m = re.match(r"^\s+-\s*(.*)$", line)
        if m and key is not None:
            if not isinstance(meta.get(key), list):
                meta[key] = []
            meta[key].append(m.group(1).strip())
            continue
        k, _, v = line.partition(":")
        key = k.strip()
        v = v.strip()
        if v.startswith("[") and v.endswith("]"):
            meta[key] = [x.strip() for x in v[1:-1].split(",") if x.strip()]
        else:
            meta[key] = v
    return meta, text[end + 5:]


def _fmt_list(values: list[str]) -> str:
    return "[" + ", ".join(values) + "]"


def render_front_matter(meta: dict) -> str:
    out = ["---"]
    for k in ["id", "title", "status", "severity", "features", "branches", "commits", "ai", "owner", "opened"]:
        v = meta.get(k, "")
        if k == "features":
            out.append("features:")
            out += [f"  - {f}" for f in (v or [])]
        elif isinstance(v, list):
            out.append(f"{k}: {_fmt_list(v)}")
        else:
            out.append(f"{k}: {v}".rstrip())
    out.append("---")
    return "\n".join(out) + "\n"


def as_list(v) -> list[str]:
    if isinstance(v, list):
        return [x for x in v if x]
    return [x.strip() for x in str(v or "").split(",") if x.strip()]


@dataclass
class Issue:
    path: Path
    meta: dict
    body: str

    @property
    def id(self) -> str:
        return self.meta.get("id", "")

    @property
    def status(self) -> str:
        return self.meta.get("status", "")

    @property
    def features(self) -> list[str]:
        return as_list(self.meta.get("features"))

    def section(self, name: str) -> str:
        m = re.search(rf"^## {re.escape(name)}\s*\n(.*?)(?=^## |\Z)", self.body, re.S | re.M)
        return m.group(1).strip() if m else ""


def load_issues() -> list[Issue]:
    issues = []
    for p in sorted(ISSUES_DIR.glob(f"{ID_PREFIX}-*.md")):
        meta, body = parse_front_matter(p.read_text(encoding="utf-8"))
        issues.append(Issue(p, meta, body))
    return issues


def save_issue(issue: Issue) -> None:
    issue.path.write_text(render_front_matter(issue.meta) + issue.body, encoding="utf-8")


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
    issues: list = field(default_factory=list)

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


def issue_summary(issues: list[Issue]) -> str:
    """기능 하나의 이슈 칸 — 가장 급한 상태가 앞."""
    if not issues:
        return "-"
    parts = []
    for st in STATUSES:
        n = sum(1 for i in issues if i.status == st)
        if n:
            parts.append(f"{ICON[st]} {st} {n}")
    return " · ".join(parts)


def _cell(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ").strip() or "-"


def render_feature_file(path: Path, feats: list[Feature]) -> str:
    """기능 문서의 요약표와 기능별 '- **이슈**:' 줄을 이슈 기록에 맞춰 다시 쓴다."""
    text = path.read_text(encoding="utf-8")
    by_name = {f.name: f for f in feats}
    lines = text.split("\n")
    out: list[str] = []
    current: Feature | None = None
    rows = []  # 요약표용 (feature, 분류, 사용 여부, 기본값)
    meta_now: dict = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"^## (.+)$", line)
        if m:
            if current:
                rows.append((current, dict(meta_now)))
            current = by_name.get(m.group(1).strip())
            meta_now = {}
        if current:
            mm = re.match(r"^- \*\*(분류|사용 여부|기본값)\*\*: (.*)$", line)
            if mm:
                meta_now[mm.group(1)] = mm.group(2)
            if line.startswith("- **이슈**:"):
                i += 1
                continue  # 아래에서 다시 씀
            if line.startswith("- **기본값**:"):
                out.append(line)
                links = ", ".join(
                    f"[{iss.id}]({_link(FEATURES_DIR, iss.path)}) {ICON.get(iss.status, '')} {iss.status}"
                    for iss in sorted(current.issues, key=lambda x: x.id)
                )
                out.append(f"- **이슈**: {links}" if links else "- **이슈**: 없음")
                i += 1
                continue
        out.append(line)
        i += 1
    if current:
        rows.append((current, dict(meta_now)))

    # 요약표 다시 쓰기 ('| 기능 |' 로 시작하는 첫 표)
    text = "\n".join(out)
    table = ["| 기능 | 이슈 | 분류 | 사용 여부 | 기본값 |", "|---|---|---|---|---|"]
    for feat, meta in rows:
        table.append(
            f"| [{_cell(feat.name)}](#{feat.anchor}) | {issue_summary(feat.issues)} | "
            f"{_cell(meta.get('분류', ''))} | {_cell(meta.get('사용 여부', ''))} | {_cell(meta.get('기본값', ''))} |"
        )
    text = re.sub(r"^\| 기능 \|.*?(?=\n\n)", "\n".join(table), text, count=1, flags=re.S | re.M)
    return text


def render_features_readme(feats: dict[str, Feature]) -> str:
    path = FEATURES_DIR / "README.md"
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8")
    by_file: dict[str, list[Feature]] = {}
    for f in feats.values():
        by_file.setdefault(f.file.name, []).append(f)

    def repl(m: re.Match) -> str:
        rows = ["| 분야 | 다루는 기능 | 기능 수 | 이슈 |", "|---|---|---|---|"]
        for line in m.group(0).split("\n")[2:]:
            cells = [c.strip() for c in line.strip("|").split("|")]
            fm = re.search(r"\]\(([\w\-]+\.md)\)", cells[0])
            fs = by_file.get(fm.group(1), []) if fm else []
            all_issues = [i for f in fs for i in f.issues]
            uniq = list({i.id: i for i in all_issues}.values())
            rows.append(f"| {cells[0]} | {cells[1]} | {len(fs)} | {issue_summary(uniq)} |")
        return "\n".join(rows)

    return re.sub(r"^\| 분야 \|.*?(?=\n\n)", repl, text, count=1, flags=re.S | re.M)


# ---------------------------------------------------------------- 이슈 목차
def index_head() -> str:
    """이슈 목차 머리말 — 경로 · 명령은 설정에서 만든다."""
    p, cmd = ID_PREFIX, TOOL_CMD
    rules = _link(ISSUES_DIR, ROOT / RULES_FILE)
    features = _link(ISSUES_DIR, FEATURES_DIR / "README.md")
    return f"""# 진행 중인 이슈

개발 · 운영에서 생겨 **아직 해결되지 않은** 이슈를 기능별로 둡니다. 어느 기능에서 · 무엇이 · 왜 생겼고 ·
지금 어디까지 왔는지 적습니다. 해결된 이슈는 파일을 지우고 git 커밋 메시지에만 남깁니다.
사람이 고치든 AI로 고치든 같은 방법으로 기록합니다 (규칙: 저장소 루트 [{RULES_FILE}]({rules})).

> 이 파일과 [기능 문서]({features})의 '이슈' 칸은 `{cmd} index`가 만듭니다. 손으로 고치지 마세요.

## 기록하는 법

1. 이슈가 생기면 바로 파일을 만듭니다 — `{cmd} new "제목" --feature "<분야> / <기능>"` (상태 `발생`)
2. **증상**에 본 그대로(환경 · 입력 · 로그 한 줄 · 재현 방법)를 적습니다.
3. 원인을 찾는 중이면 `원인 조사`, 고치는 중이면 `해결 중` — `{cmd} set {p}-번호 해결 중 --note "..."`
4. 고치고 확인(테스트 · 재현 · 현장)까지 끝나면 **원인 · 해결 · 확인**을 채우고 `{cmd} close {p}-번호`
   → 이슈 파일이 지워지고 `.git/ISSUE_MSG`에 커밋 메시지 초안(증상 · 원인 · 해결 · 확인 + `Issue: {p}-번호`)이 생깁니다.
5. 고친 코드와 함께 `git commit -F .git/ISSUE_MSG` (제목 줄은 다듬어도 됨). 확인을 못 했으면 닫지 않고 `해결 중`으로 둡니다.

상태: 🔴 발생 → 🟠 원인 조사 → 🔵 해결 중 → (해결되면 close) · ⏸ 보류

## GitHub Issues

`new` 가 파일과 함께 GitHub 이슈(`[{p}-번호] 제목`, 라벨 `{GH_LABEL}` · 상태 · 심각도 · 분야)를 바로 만들고, `set` 이 맞춥니다 —
어느 브랜치에서든. 번호는 모든 원격 브랜치 · 닫는 커밋 · GitHub 이슈에서 이미 쓴 번호 중 가장 큰 값 + 1 입니다.
토큰(`GITHUB_TOKEN` 또는 `gh auth login`)이 없으면 파일만 만들고, {SYNC_BRANCH} 에 머지될 때 GitHub Actions(`.github/workflows/issues-github.yml`)가 올립니다.
{SYNC_BRANCH} 에 들어온 뒤로는 Actions 가 {SYNC_BRANCH} 파일에 맞추고, 닫는 커밋이 {SYNC_BRANCH} 에 들어오면 그 메시지를 댓글로 달고 닫습니다.
**원본은 이 폴더의 파일**이라 GitHub 에서 고친 본문은 덮어씁니다 — 의견 · 사진은 댓글로 남기세요.
push 는 작업 중인 브랜치로만 합니다 (이슈를 올리려고 {SYNC_BRANCH} 로 push 하지 않음). 미리 보기: `{cmd} github --dry-run`

## 해결된 이슈 찾기

```bash
git log --grep "^Issue: {p}-[0-9]"      # 해결된 이슈 전체
git log --grep "^Issue: {p}-002$"       # 한 이슈의 커밋 (메시지에 증상 · 원인 · 해결 · 확인)
git log --all -- {_rel(ISSUES_DIR)}/{p}-002.md # 이슈 파일이 거쳐 간 기록 (지우기 전 내용 포함)
```
"""


def render_index(issues: list[Issue], feats: dict[str, Feature]) -> str:
    def feat_links(iss: Issue) -> str:
        out = []
        for key in iss.features:
            f = feats.get(key)
            out.append(f"[{f.name}]({_link(ISSUES_DIR, f.file)}#{f.anchor})" if f else _cell(key))
        return ", ".join(out) or "-"

    counts = " · ".join(f"{ICON[s]} {s} {sum(1 for i in issues if i.status == s)}" for s in STATUSES)
    order = {s: n for n, s in enumerate(STATUSES)}
    active = sorted(issues, key=lambda i: (order.get(i.status, 9), i.id))
    lines = [index_head(), "## 현황", "", counts, ""]
    if active:
        lines += ["| ID | 상태 | 심각도 | 기능 | 이슈 | 발생일 | 남은 일 |", "|---|---|---|---|---|---|---|"]
        for i in active:
            todo = i.section("남은 일").split("\n")[0].lstrip("- ").strip()
            lines.append(
                f"| [{i.id}]({i.path.name}) | {ICON.get(i.status, '')} {i.status} | {_cell(i.meta.get('severity', ''))} | "
                f"{feat_links(i)} | {_cell(i.meta.get('title', ''))} | {_cell(i.meta.get('opened', ''))} | {_cell(todo)} |"
            )
    else:
        lines.append("진행 중인 이슈 없음")
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------- 검사
def validate(issues: list[Issue], feats: dict[str, Feature]) -> list[str]:
    errors = []
    ids = set()
    for i in issues:
        where = _rel(i.path)
        if not ID_RE.match(i.id) or i.path.stem != i.id:
            errors.append(f"{where}: id '{i.id}' 가 파일 이름과 다르거나 {ID_PREFIX}-001 형식이 아님")
        if i.id in ids:
            errors.append(f"{where}: id 중복 {i.id}")
        ids.add(i.id)
        if not i.meta.get("title"):
            errors.append(f"{where}: title 이 비어 있음")
        if i.status not in STATUSES:
            hint = " (해결됐으면 close 로 닫음)" if i.status == "해결 완료" else ""
            errors.append(f"{where}: status '{i.status}' — {', '.join(STATUSES)} 중 하나{hint}")
        sev = i.meta.get("severity", "")
        if sev and sev not in SEVERITIES:
            errors.append(f"{where}: severity '{sev}' — {', '.join(SEVERITIES)} 중 하나")
        if not i.features:
            errors.append(f"{where}: features 가 비어 있음 (어느 기능의 이슈인지)")
        for key in i.features:
            if key not in feats:
                errors.append(f"{where}: 모르는 기능 '{key}' — `{TOOL_CMD} features` 로 이름 확인")
        if not i.section("증상"):
            errors.append(f"{where}: '## 증상' 이 비어 있음")
    return errors


def build() -> tuple[dict[Path, str], list[str]]:
    issues = load_issues()
    feats = load_features()
    errors = validate(issues, feats)
    for i in issues:
        for key in i.features:
            if key in feats:
                feats[key].issues.append(i)
    outputs: dict[Path, str] = {INDEX: render_index(issues, feats)}
    by_file: dict[Path, list[Feature]] = {}
    for f in feats.values():
        by_file.setdefault(f.file, []).append(f)
    for path, fs in by_file.items():
        outputs[path] = render_feature_file(path, fs)
    if (FEATURES_DIR / "README.md").exists():
        outputs[FEATURES_DIR / "README.md"] = render_features_readme(feats)
    return outputs, errors


# ---------------------------------------------------------------- 명령
def cmd_index(args) -> int:
    if not args.check:
        ISSUES_DIR.mkdir(parents=True, exist_ok=True)
    outputs, errors = build()
    for e in errors:
        print(f"[오류] {e}", file=sys.stderr)
    changed = [p for p, t in outputs.items() if not p.exists() or p.read_text(encoding="utf-8") != t]
    if args.check:
        for p in changed:
            print(f"[다시 만들어야 함] {_rel(p)} — {TOOL_CMD} index", file=sys.stderr)
        return 1 if (errors or changed) else 0
    for p in changed:
        p.write_text(outputs[p], encoding="utf-8")
        print(f"갱신: {_rel(p)}")
    if not changed:
        print("바뀐 것 없음")
    return 1 if errors else 0


def today() -> str:
    return _dt.date.today().isoformat()


ISS_FILE_RE = re.compile(rf"^{_P}-(\d{{3,}})\.md$")
GH_TITLE_RE = re.compile(rf"^\[{_P}-(\d{{3,}})\]")


def local_numbers() -> set[int]:
    """이 브랜치(작업 폴더)의 이슈 파일 · .last-id."""
    nums = {int(m.group(1)) for p in ISSUES_DIR.glob(f"{ID_PREFIX}-*.md") if (m := ISS_FILE_RE.match(p.name))}
    last = ISSUES_DIR / LAST_ID_FILE
    if last.exists() and last.read_text().strip().isdigit():
        nums.add(int(last.read_text().strip()))
    return nums


def remote_numbers() -> set[int]:
    """받아 둔 모든 원격 브랜치의 이슈 폴더 파일 이름과 .last-id."""
    nums: set[int] = set()
    try:
        refs = _git("for-each-ref", "--format=%(refname)", "refs/remotes").split()
    except (OSError, subprocess.CalledProcessError):
        return nums
    for ref in refs:
        if ref.endswith("/HEAD"):
            continue
        try:
            names = _git("ls-tree", "--name-only", f"{ref}:{_rel(ISSUES_DIR)}").split("\n")
        except subprocess.CalledProcessError:
            continue   # 이슈 폴더가 없는 브랜치
        nums |= {int(m.group(1)) for n in names if (m := ISS_FILE_RE.match(n.strip()))}
        try:
            last = _git("show", f"{ref}:{_rel(ISSUES_DIR)}/{LAST_ID_FILE}").strip()
            if last.isdigit():
                nums.add(int(last))
        except subprocess.CalledProcessError:
            pass
    return nums


def closed_numbers() -> set[int]:
    """닫는 커밋(Issue: ISS-번호) — 해결된 이슈는 파일이 지워져 커밋에만 남는다. 받아 둔 모든 브랜치에서."""
    try:
        text = _git("log", "--all", "--grep", f"^Issue: {ID_PREFIX}-[0-9]", "--format=%B")
    except (OSError, subprocess.CalledProcessError):
        return set()
    return {int(iid.rsplit("-", 1)[1]) for iid in ISSUE_TRAILER_RE.findall(text)}


def github_numbers(api) -> set[int]:
    """GitHub 이슈 제목의 [ISS-번호] · 본문 표식 — 열린 것 · 닫힌 것 모두."""
    nums: set[int] = set()
    for gi in api.list_all_issues():
        for m in (GH_TITLE_RE.match(gi.get("title") or ""), GH_MARK_RE.search(gi.get("body") or "")):
            if m:
                nums.add(int(m.group(1).rsplit("-", 1)[-1]))
    return nums


def next_number(api=None, log=print) -> int:
    """다음 이슈 번호 — 이 브랜치 · 모든 원격 브랜치 · 닫는 커밋 · GitHub 이슈의 번호 중 가장 큰 값 + 1.

    다른 브랜치에서 만든 이슈도 번호를 차지하므로 모두 본다. 닫아서 지운 번호도 다시 쓰지 않는다.
    """
    sources = {"이 브랜치": local_numbers(), "원격 브랜치": remote_numbers(), "닫는 커밋": closed_numbers()}
    if api is not None:
        try:
            sources["GitHub"] = github_numbers(api)
        except Exception as e:   # 번호는 나머지로 정한다 — GitHub 에 못 닿아도 기록은 남긴다
            log(f"[경고] GitHub 이슈 번호를 못 읽음 ({e}) — 저장소 기록만으로 번호를 정합니다")
    else:
        log("[경고] 토큰이 없어(GITHUB_TOKEN · gh auth login) GitHub 이슈 번호는 못 봄 — 저장소 기록만으로 번호를 정합니다")
    n = max((max(v) for v in sources.values() if v), default=0) + 1
    log("번호 확인: " + ", ".join(f"{k} {f'{ID_PREFIX}-{max(v):03d}' if v else '-'}" for k, v in sources.items())
        + f" → {ID_PREFIX}-{n:03d}")
    (ISSUES_DIR / LAST_ID_FILE).write_text(f"{n}\n")
    return n


def git_fetch(log=print) -> None:
    """번호를 세기 전에 원격 브랜치를 받는다 (지운 브랜치 기록도 남겨 둠 — --prune 안 함)."""
    try:
        subprocess.run(["git", "fetch", "--quiet", "origin"], cwd=ROOT, capture_output=True, text=True,
                       check=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        log(f"[경고] git fetch 실패 ({type(e).__name__}) — 마지막으로 받아 둔 원격 브랜치로 번호를 셉니다")


def current_branch() -> str:
    """지금 브랜치 — 첫 커밋 전에도 (symbolic-ref), 분리된 HEAD 면 rev-parse, 둘 다 안 되면 개발 브랜치."""
    for args in (("symbolic-ref", "--short", "HEAD"), ("rev-parse", "--abbrev-ref", "HEAD")):
        try:
            return _git(*args).strip()
        except (OSError, subprocess.CalledProcessError):
            continue
    return SYNC_BRANCH


def on_sync_branch_remote(iid: str) -> bool:
    """origin/<개발 브랜치> 에 이 이슈 파일이 있나 — 있으면 GitHub 이슈는 그 브랜치 파일이 기준."""
    try:
        _git("cat-file", "-e", f"origin/{SYNC_BRANCH}:{_rel(ISSUES_DIR)}/{iid}.md")
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


def gh_cli_token() -> str:
    """gh 로 로그인해 두었으면 그 토큰 (`gh auth token`), 아니면 빈 문자열."""
    try:
        return subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True,
                              timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def github_api_from_env():
    """GITHUB_TOKEN · GH_TOKEN 환경 변수, 없으면 `gh auth login` 해 둔 토큰 — 다 없으면 None."""
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or gh_cli_token()
    if not token:
        return None
    try:
        return GitHubAPI(github_repo(), token)
    except (SystemExit, OSError, subprocess.CalledProcessError):
        return None


def publish_now(issue: "Issue", api, log=print) -> None:
    """new · set 직후 GitHub 이슈를 바로 만들거나 맞춘다 — 실패해도 이슈 파일은 그대로 (경고만)."""
    if api is None:
        log(f"[GitHub] 토큰이 없어(GITHUB_TOKEN · gh auth login) GitHub 에는 안 올림 — {SYNC_BRANCH} 에 머지되면 Actions 가 올립니다")
        return
    branch = current_branch()
    if branch != SYNC_BRANCH and on_sync_branch_remote(issue.id):
        log(f"[GitHub] {issue.id} 는 {SYNC_BRANCH} 에 이미 있는 이슈 — GitHub 는 {SYNC_BRANCH} 파일이 기준이라 "
            f"이 브랜치({branch})에서는 안 올립니다 ({SYNC_BRANCH} 에 머지되면 맞춰짐)")
        return
    try:
        github_publish(api, issue, api.repo, branch, log=log)
    except Exception as e:
        log(f"[경고] GitHub 이슈를 못 올림 ({e}) — 이슈 파일은 만들었습니다. {SYNC_BRANCH} 에 머지되면 Actions 가 올립니다")


def cmd_new(args) -> int:
    feats = load_features()
    for key in args.feature:
        if key not in feats:
            print(f"모르는 기능 '{key}' — {TOOL_CMD} features 로 이름 확인", file=sys.stderr)
            return 1
    if args.severity and args.severity not in SEVERITIES:
        print(f"severity 는 {', '.join(SEVERITIES)} 중 하나", file=sys.stderr)
        return 1
    api = None if args.no_github else github_api_from_env()
    if not args.no_fetch:
        git_fetch()
    iid = f"{ID_PREFIX}-{next_number(api):03d}"
    meta = {
        "id": iid, "title": args.title, "status": "발생", "severity": args.severity or "",
        "features": args.feature, "branches": [args.branch] if args.branch else [], "commits": [],
        "ai": "true" if args.ai else "false", "owner": args.owner or "", "opened": today(),
    }
    body = "\n" + "\n\n".join(f"## {s}\n" for s in SECTIONS[:-1]) + f"\n## 경과\n\n- {today()} 발생 기록\n"
    if args.symptom:
        body = body.replace("## 증상\n", f"## 증상\n\n{args.symptom}\n", 1)
    path = ISSUES_DIR / f"{iid}.md"
    ISSUES_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(render_front_matter(meta) + body, encoding="utf-8")
    print(_rel(path))
    rc = cmd_index(argparse.Namespace(check=False)) if not args.no_index else 0
    if not args.no_github:
        publish_now(Issue(path, meta, body), api)
    return rc


def cmd_set(args) -> int:
    status = " ".join(args.status)
    if status == "해결 완료":
        print(f"해결되면 {TOOL_CMD} close {args.id} 로 닫습니다", file=sys.stderr)
        return 1
    if status not in STATUSES:
        print(f"상태는 {', '.join(STATUSES)} 중 하나", file=sys.stderr)
        return 1
    path = ISSUES_DIR / f"{args.id}.md"
    if not path.exists():
        print(f"{_rel(path)} 가 없습니다", file=sys.stderr)
        return 1
    meta, body = parse_front_matter(path.read_text(encoding="utf-8"))
    issue = Issue(path, meta, body)
    meta["status"] = status
    if args.commit:
        meta["commits"] = as_list(meta.get("commits")) + [c for c in args.commit if c not in as_list(meta.get("commits"))]
    if args.branch:
        meta["branches"] = as_list(meta.get("branches")) + [b for b in args.branch if b not in as_list(meta.get("branches"))]
    note = f"- {today()} {status}" + (f" — {args.note}" if args.note else "")
    if re.search(r"^## 경과\s*$", body, re.M):
        body = body.rstrip() + "\n" + note + "\n"
    else:
        body = body.rstrip() + f"\n\n## 경과\n\n{note}\n"
    issue.body = body
    save_issue(issue)
    print(f"{args.id}: {status}")
    rc = cmd_index(argparse.Namespace(check=False))
    if not args.no_github:
        publish_now(issue, github_api_from_env())
    return rc


def commit_message(issue: Issue, note: str | None) -> str:
    """닫는 커밋의 메시지 초안 — 이슈 내용이 여기로 옮겨져 git 에 남는다."""
    feats = ", ".join(issue.features)
    parts = [f"fix: {issue.meta.get('title', '')}", "", f"기능: {feats}"]
    if as_list(issue.meta.get("commits")):
        parts.append(f"앞선 커밋: {', '.join(as_list(issue.meta.get('commits')))}")
    for sec in ["증상", "원인", "해결", "확인"]:
        parts += ["", f"[{sec}]", issue.section(sec)]
    trail = [s for s in issue.section("경과").split("\n") if s.strip()]
    if note:
        trail.append(f"- {today()} 해결 완료 — {note}")
    if trail:
        parts += ["", "[경과]", *trail]
    parts += ["", f"Issue: {issue.id}"]
    return "\n".join(parts).rstrip() + "\n"


def issue_msg_path() -> Path:
    """커밋 메시지 초안 자리 — git 디렉터리 안(worktree 면 .git 이 파일이라 git 에게 물음), 저장소가 아니면 이슈 폴더."""
    try:
        out = subprocess.run(["git", "rev-parse", "--git-path", "ISSUE_MSG"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout.strip()
        return (ROOT / out).resolve()
    except (OSError, subprocess.CalledProcessError):
        return ISSUES_DIR / "ISSUE_MSG"


def cmd_close(args) -> int:
    path = ISSUES_DIR / f"{args.id}.md"
    if not path.exists():
        print(f"{_rel(path)} 가 없습니다", file=sys.stderr)
        return 1
    meta, body = parse_front_matter(path.read_text(encoding="utf-8"))
    issue = Issue(path, meta, body)
    missing = [s for s in ["증상", "원인", "해결", "확인"] if not issue.section(s)]
    if missing:
        print(f"{args.id}: {' · '.join('## ' + s for s in missing)} 을 채운 뒤 닫습니다 (커밋 메시지로 옮겨질 내용)",
              file=sys.stderr)
        return 1
    msg = commit_message(issue, args.note)
    msg_path = issue_msg_path()
    msg_path.write_text(msg, encoding="utf-8")
    path.unlink()
    rel = os.path.relpath(msg_path, ROOT)
    print(f"{args.id}: 닫음 — 파일 삭제, 커밋 메시지 초안 {rel}")
    print(f"고친 코드와 함께 커밋: git add <고친 파일> docs/ && git commit -F {rel}")
    return cmd_index(argparse.Namespace(check=False))


# ---------------------------------------------------------------- GitHub Issues 로 옮기기
# 저장소의 이슈 파일이 원본이고 GitHub Issues 는 그 사본이다 — push 때 .github/workflows/issues-github.yml 이 돌린다.
# 열린 이슈 파일 → GitHub 이슈를 만들거나 본문 · 제목 · 라벨을 맞춘다 (GitHub 에서 고친 본문은 덮어씀, 댓글은 그대로).
# 파일이 지워지고 'Issue: ISS-번호' 커밋이 있으면 → 그 커밋 메시지를 댓글로 달고 닫는다.
# GitHub 이슈와는 본문 첫 줄의 표식(<!-- <REPO_TAG>-issue: ISS-006 -->)으로 짝을 짓는다 — 번호를 파일에 적지 않는다.
GH_LABEL = "이슈 기록"
GH_MARK = "<!-- " + REPO_TAG + "-issue: {} -->"
GH_MARK_RE = re.compile(rf"<!-- {re.escape(REPO_TAG)}-issue: ({_P}-\d{{3,}}) -->")
GH_DONE = "해결"
GH_LABEL_COLORS = {"이슈 기록": "5319e7", "상태": "fbca04", "심각도": "d93f0b", "분야": "0e8a16"}
ISSUE_TRAILER_RE = re.compile(rf"^Issue: ({_P}-\d{{3,}})\s*$", re.M)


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

    def list_all_issues(self) -> list:
        """라벨과 상관없이 모든 이슈 (열린 것 · 닫힌 것) — 번호 확인용."""
        return [i for i in self._paged("/issues?state=all") if "pull_request" not in i]

    def list_labels(self) -> list[str]:
        return [label["name"] for label in self._paged("/labels")]

    def create_label(self, name: str, color: str) -> None:
        self._call("POST", "/labels", {"name": name, "color": color})

    def create_issue(self, title: str, body: str, labels: list[str]) -> dict:
        return self._call("POST", "/issues", {"title": title, "body": body, "labels": labels})

    def update_issue(self, number: int, **fields) -> None:
        self._call("PATCH", f"/issues/{number}", fields)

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
    try:
        text = _git("log", "--grep", f"^Issue: {ID_PREFIX}-[0-9]", "--format=%H%x00%B%x1e")
    except (OSError, subprocess.CalledProcessError):
        return out   # 첫 커밋 전 — 닫는 커밋이 없다
    for rec in text.split("\x1e"):
        if "\x00" not in rec:
            continue
        sha, msg = rec.strip("\n").split("\x00", 1)
        for iid in ISSUE_TRAILER_RE.findall(msg):
            out.setdefault(iid, (sha, msg.strip()))   # git log 는 최근 커밋이 먼저
    return out


def _abs_links(text: str, repo: str, ref: str) -> str:
    """이슈 파일 안의 상대 링크(기능 문서 등)를 GitHub 주소로 — 이슈 본문에서는 상대 링크가 깨진다."""
    import posixpath

    def repl(m: re.Match) -> str:
        target = posixpath.normpath(posixpath.join(_rel(ISSUES_DIR), m.group(1)))
        return f"](https://github.com/{repo}/blob/{ref}/{target})"
    return re.sub(r"\]\((?!https?://|#|mailto:)([^)\s]+)\)", repl, text)


def github_title(iid: str, title: str) -> str:
    return f"[{iid}] {title}"


def github_body(issue: Issue, repo: str, ref: str) -> str:
    m = issue.meta
    link = f"https://github.com/{repo}/blob/{ref}/{_rel(issue.path)}"
    commits = ", ".join(as_list(m.get("commits"))) or "-"
    rows = [
        "| 상태 | 심각도 | 기능 | 발생일 | 앞선 커밋 | AI |", "|---|---|---|---|---|---|",
        f"| {ICON.get(issue.status, '')} {issue.status} | {_cell(m.get('severity', ''))} | {_cell(', '.join(issue.features))} | "
        f"{_cell(m.get('opened', ''))} | {commits} | {'예' if m.get('ai') == 'true' else '아니오'} |",
    ]
    head = [
        GH_MARK.format(issue.id),
        f"> 저장소의 [{_rel(issue.path)}]({link}) ({ref}) 를 옮긴 것입니다. **내용은 그 파일을 고치세요** —",
        f"> 이 본문은 push 때마다 파일 내용으로 덮어씁니다. 댓글은 그대로 남습니다. 규칙: {RULES_FILE}",
        "",
        *rows,
        "",
    ]
    return ("\n".join(head) + "\n" + _abs_links(issue.body.strip(), repo, ref)).rstrip() + "\n"


def github_labels(issue: Issue) -> list[str]:
    labels = [GH_LABEL, f"상태: {issue.status}"]
    if issue.meta.get("severity"):
        labels.append(f"심각도: {issue.meta['severity']}")
    labels += [f"분야: {key.split(' / ')[0].strip()}" for key in issue.features]
    return list(dict.fromkeys(labels))


def _closed_labels(labels: list[str], msg: str = "") -> list[str]:
    keep = [name for name in labels if not name.startswith("상태: ")]
    m = re.search(r"^기능: (.+)$", msg, re.M)
    if m and not any(name.startswith("분야: ") for name in keep):
        keep += [f"분야: {key.split(' / ')[0].strip()}" for key in m.group(1).split(", ")]
    return list(dict.fromkeys([GH_LABEL, *keep, f"상태: {GH_DONE}"]))


def _close_comment(sha: str, msg: str) -> str:
    return f"해결 — 커밋 {sha}\n\n```text\n{msg}\n```\n"


def _norm(text: str | None) -> str:
    return (text or "").replace("\r\n", "\n").strip()


def _issue_changes(gi: dict, title: str, body: str, labels: list[str]) -> dict:
    """GitHub 이슈를 파일 내용(제목 · 본문 · 라벨 · 열림)에 맞추려면 바꿀 것."""
    changed = {}
    if gi.get("title") != title:
        changed["title"] = title
    if _norm(gi.get("body")) != _norm(body):
        changed["body"] = body
    if sorted(label["name"] for label in gi.get("labels", [])) != sorted(labels):
        changed["labels"] = labels
    if gi.get("state") != "open":
        changed["state"] = "open"
    return changed


def _ensure_labels(api, names) -> None:
    have = set(api.list_labels())
    for name in sorted(set(names) - have):
        api.create_label(name, GH_LABEL_COLORS.get(name.split(":")[0].strip(), "c5def5"))


def github_publish(api, issue: Issue, repo: str, ref: str, log=print) -> None:
    """이슈 하나를 GitHub 에 바로 — 없으면 만들고, 있으면(본문 표식으로 찾음) 맞춘다."""
    title, body, labels = github_title(issue.id, issue.meta.get("title", "")), github_body(issue, repo, ref), github_labels(issue)
    gi = next((g for g in api.list_issues() if (m := GH_MARK_RE.search(g.get("body") or "")) and m.group(1) == issue.id), None)
    _ensure_labels(api, labels)
    if gi is None:
        made = api.create_issue(title, body, labels)
        log(f"[GitHub] {issue.id} 이슈 만듦 #{made.get('number')} {made.get('html_url', '')}".rstrip())
        return
    changed = _issue_changes(gi, title, body, labels)
    if changed:
        api.update_issue(gi["number"], **changed)
        log(f"[GitHub] {issue.id} #{gi['number']} 맞춤 ({', '.join(changed)})")
    else:
        log(f"[GitHub] {issue.id} #{gi['number']} 바뀐 것 없음")


def github_sync(api, repo: str, ref: str, dry_run: bool = False, log=print) -> int:
    """이슈 파일 · 닫는 커밋 → GitHub Issues. api 는 GitHubAPI 와 같은 메서드를 가진 것 (dry_run 이면 None 도 됨)."""
    issues = load_issues()
    errors = validate(issues, load_features())
    if errors:
        for e in errors:
            log(f"[오류] {e}")
        log("이슈 기록에 오류가 있어 GitHub 에 옮기지 않습니다 — {TOOL_CMD} index")
        return 1
    remote: dict[str, dict] = {}
    for gi in (api.list_issues() if api is not None else []):
        m = GH_MARK_RE.search(gi.get("body") or "")
        if m:
            remote.setdefault(m.group(1), gi)
    closing = closing_commits()

    actions = []   # (설명, 함수)
    needed: set[str] = set()
    local = {i.id for i in issues}
    for issue in issues:
        title, body, labels = github_title(issue.id, issue.meta.get("title", "")), github_body(issue, repo, ref), github_labels(issue)
        needed |= set(labels)
        gi = remote.get(issue.id)
        if gi is None:
            actions.append((f"만듦 {issue.id}", lambda t=title, b=body, lb=labels: api.create_issue(t, b, lb)))
            continue
        changed = _issue_changes(gi, title, body, labels)
        if changed:
            actions.append((f"맞춤 {issue.id} #{gi['number']} ({', '.join(changed)})",
                            lambda n=gi["number"], c=changed: api.update_issue(n, **c)))
    for iid, gi in sorted(remote.items()):
        if iid in local or gi.get("state") != "open":
            continue
        if iid not in closing:
            log(f"[그대로] {iid} #{gi['number']} — 이슈 파일도 닫는 커밋(Issue: {iid})도 이 브랜치에 없음 "
                "(다른 브랜치에서 만든 이슈면 머지될 때 맞춰짐)")
            continue
        sha, msg = closing[iid]
        labels = _closed_labels([label["name"] for label in gi.get("labels", [])], msg)
        needed |= set(labels)

        def close(n=gi["number"], s=sha, mm=msg, lb=labels):
            api.comment(n, _close_comment(s, mm))
            api.update_issue(n, state="closed", state_reason="completed", labels=lb)
        actions.append((f"닫음 {iid} #{gi['number']} ← {sha[:7]}", close))
    for iid, (sha, msg) in sorted(closing.items()):
        if iid in local or iid in remote:
            continue
        labels = _closed_labels([], msg)
        needed |= set(labels)
        title = github_title(iid, msg.split("\n", 1)[0])
        body = GH_MARK.format(iid) + "\n> 이슈 파일 없이 닫는 커밋만 남은 이슈를 옮긴 것입니다.\n\n" + _close_comment(sha, msg)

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
    repo = args.repo or github_repo()
    ref = args.ref or os.environ.get("GITHUB_REF_NAME") or current_branch()
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or gh_cli_token()
    if not token and not args.dry_run:
        print("GITHUB_TOKEN(또는 GH_TOKEN)이 없습니다 — 보통은 push 때 GitHub Actions 가 돌립니다. "
              "미리 보려면 --dry-run", file=sys.stderr)
        return 1
    api = GitHubAPI(repo, token) if token else None
    if api is None:
        print("(토큰 없음 — GitHub 에 아무 이슈도 없다고 보고 미리 봅니다)")
    if args.dry_run and api is not None:
        try:
            api.list_issues()
        except Exception as e:   # 미리 보기는 GitHub 에 못 닿아도 할 일을 보여 준다
            print(f"[경고] GitHub {repo} 를 못 읽음 ({e}) — 아무 이슈도 없다고 보고 미리 봅니다")
            api = None
    return github_sync(api, repo, ref, dry_run=args.dry_run)


def cmd_features(_args) -> int:
    for key in load_features():
        print(key)
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    n = sub.add_parser("new", help="새 이슈 파일 만들기 (상태 발생)")
    n.add_argument("title")
    n.add_argument("--feature", action="append", required=True, help="'<분야> / <기능>' (여러 번 가능)")
    n.add_argument("--severity", help=" / ".join(SEVERITIES))
    n.add_argument("--symptom", help="증상 한 줄 (나중에 파일에서 더 적음)")
    n.add_argument("--branch")
    n.add_argument("--owner")
    n.add_argument("--ai", action="store_true", help="AI로 조사 · 수정함")
    n.add_argument("--no-index", action="store_true")
    n.add_argument("--no-fetch", action="store_true", help="번호를 세기 전에 git fetch 하지 않음")
    n.add_argument("--no-github", action="store_true", help="GitHub 이슈를 바로 만들지 않음 (개발 브랜치 머지 때 Actions 가 올림)")
    n.set_defaults(func=cmd_new)

    s = sub.add_parser("set", help="상태 바꾸기 (경과에 한 줄 추가)")
    s.add_argument("id")
    s.add_argument("status", nargs="+", help=" / ".join(STATUSES))
    s.add_argument("--note")
    s.add_argument("--commit", action="append")
    s.add_argument("--branch", action="append")
    s.add_argument("--no-github", action="store_true", help="GitHub 이슈를 바로 맞추지 않음")
    s.set_defaults(func=cmd_set)

    c = sub.add_parser("close", help="해결 — 파일을 지우고 커밋 메시지 초안을 만듦")
    c.add_argument("id")
    c.add_argument("--note", help="확인 결과 한 줄")
    c.set_defaults(func=cmd_close)

    x = sub.add_parser("index", help="목차 · 기능 문서 이슈 칸 다시 만들기")
    x.add_argument("--check", action="store_true", help="바뀔 게 있거나 기록이 비면 1")
    x.set_defaults(func=cmd_index)

    f = sub.add_parser("features", help="기능 이름 목록")
    f.set_defaults(func=cmd_features)

    g = sub.add_parser("github", help="이슈 파일 · 닫는 커밋을 GitHub Issues 로 옮기기 (보통 GitHub Actions 가 돌림)")
    g.add_argument("--dry-run", action="store_true", help="GitHub 를 바꾸지 않고 할 일만 출력")
    g.add_argument("--repo", help="owner/name (기본: GITHUB_REPOSITORY 또는 origin)")
    g.add_argument("--ref", help="본문 링크의 브랜치 (기본: GITHUB_REF_NAME 또는 현재 브랜치)")
    g.set_defaults(func=cmd_github)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
