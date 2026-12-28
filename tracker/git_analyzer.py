"""저장소 하나를 읽어 분석 결과(snapshot)를 만들고, 이슈끼리 연결합니다.

git 은 이슈 · 커밋마다 부르지 않고 GitHistory 가 몇 번에 모아 읽습니다. HEAD 가 그대로면(이해 정리 저장,
이해완료 서명 등) 앞에서 읽은 것을 다시 쓰고, HEAD 가 바뀌었으면 새 커밋의 변경량만 셉니다.
"""

from __future__ import annotations

import itertools
import json
import re
import subprocess
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .config import (
    COMMIT_HASH_PATTERN, DONE_STATUSES, ISSUE_ID_PATTERN, ISSUE_TRAILER_PATTERN, LOG_LIMIT, SNAPSHOT_VERSION,
    generated_docs_dir,
)
from .database import get_db
from .issue_docs import (
    EMPTY_TEXT,
    display_body, parse_frontmatter_and_body, read_summaries, record_body, split_features,
)

Issues = Dict[str, Dict[str, Any]]
# GitHub 이 메일 대신 쓰는 주소: 123+아이디@users.noreply.github.com
NOREPLY_PATTERN = re.compile(r"(?:\d+\+)?([^@+]+)@users\.noreply\.github\.com")


# ── git 읽기 ─────────────────────────────────────────────────────────────────

def git_bytes(repo_dir: Path, *args: str, stdin: Optional[str] = None) -> bytes:
    res = subprocess.run(
        ["git", "-C", str(repo_dir), "-c", "core.quotepath=false", *args],
        capture_output=True, input=stdin.encode("utf-8") if stdin is not None else None,
    )
    return res.stdout if res.returncode == 0 else b""


def git_output(repo_dir: Path, *args: str, stdin: Optional[str] = None) -> str:
    return git_bytes(repo_dir, *args, stdin=stdin).decode("utf-8", errors="replace").replace("\r\n", "\n")


Stats = List[Tuple[str, int, int]]  # (경로, 추가, 삭제)


@dataclass
class Commit:
    sha: str
    hash: str
    date: str
    author: str
    subject: str
    message: str
    stats: Stats = field(default_factory=list)  # 머지 커밋은 비어 있음


def parse_numstat(text: str) -> Stats:
    stats = []
    for line in text.splitlines():
        cols = line.split("\t")
        if len(cols) == 3:
            added, deleted = (int(n) if n.isdigit() else 0 for n in cols[:2])
            stats.append((cols[2].strip(), added, deleted))
    return stats


class GitHistory:
    """한 HEAD 의 커밋 기록. 부르는 쪽이 필요한 것을 모아 한 번에 달라고 하고, 받은 것은 다시 씁니다."""

    def __init__(self, repo_dir: Path, head: str, previous: Optional["GitHistory"] = None):
        self.repo_dir = repo_dir
        self.head = head
        # 커밋의 변경량 · 파일 목록 · 옛 문서 내용은 바뀌지 않으므로 앞 HEAD 에서 읽은 것을 이어 씁니다.
        known = {c.sha: c.stats for c in previous.commits} if previous else {}
        self._files: Dict[str, List[str]] = dict(previous._files) if previous else {}   # 커밋 해시 → 바뀐 파일
        self._blobs: Dict[str, str] = dict(previous._blobs) if previous else {}         # `커밋:경로` → 내용
        self.commits = self._load_log(known)
        self.order = {c.hash: i for i, c in enumerate(self.commits)}
        self.messages = {c.hash: c.message for c in self.commits}
        self._extra: Dict[str, Optional[Commit]] = {}   # 문서에 적힌 해시 → 커밋 (없으면 None)
        self._deleted_docs: Optional[Dict[str, Tuple[str, str]]] = None
        self._lineage: Dict[str, List[str]] = {}       # 경로 → 지금 내용까지 이어지는 커밋 (HEAD 마다 다름)

    def _load_log(self, known: Dict[str, Stats]) -> List[Commit]:
        """최근 커밋. 변경량(--numstat)을 세는 데 시간이 거의 다 들어서, known 에 없는 커밋만 셉니다."""
        raw = git_output(
            self.repo_dir, "log", "-n", str(LOG_LIMIT), *([] if known else ["--numstat"]), "--date=short",
            "--format=%x1e%H%x1f%h%x1f%ad%x1f%an%x1f%s%x1f%B%x1f",
        )
        commits = []
        for chunk in raw.split("\x1e")[1:]:
            parts = chunk.split("\x1f")
            if len(parts) < 7:
                continue
            stats = known.get(parts[0], []) if known else parse_numstat(parts[-1])
            commits.append(Commit(*parts[:5], "\x1f".join(parts[5:-1]), stats))

        fresh = {c.sha: c for c in commits if c.sha not in known} if known else {}
        if fresh:
            raw = git_output(
                self.repo_dir, "log", "--no-walk", "--stdin", "--numstat", "--format=%x1e%H",
                stdin="\n".join(fresh) + "\n",
            )
            for chunk in raw.split("\x1e")[1:]:
                sha, _, body = chunk.partition("\n")
                fresh[sha].stats = parse_numstat(body)
        return commits

    def find_commits(self, hashes: Iterable[str]) -> Dict[str, Commit]:
        """문서에 적힌 해시 → 커밋. 최근 기록에 없는 것만 모아 git 에 한 번 묻고, 저장소에 없는 해시는 뺍니다."""
        wanted = list(dict.fromkeys(hashes))
        for h in wanted:
            if h not in self._extra:
                found = [c for c in self.commits if c.hash.startswith(h) or h.startswith(c.hash)]
                if len(found) == 1:
                    self._extra[h] = found[0]
        unknown = [h for h in wanted if h not in self._extra]
        if unknown:
            checked = git_output(self.repo_dir, "cat-file", "--batch-check", stdin="\n".join(unknown) + "\n").splitlines()
            full = {h: line.split()[0] for h, line in zip(unknown, checked) if re.match(r"^[0-9a-f]{40,64} commit ", line)}
            info = {}
            if full:
                raw = git_output(
                    self.repo_dir, "show", "-s", "--date=short", "--format=%x1e%H%x1f%h%x1f%ad%x1f%an%x1f%s",
                    *dict.fromkeys(full.values()),
                )
                for chunk in raw.split("\x1e")[1:]:
                    sha, short, date, author, subject = chunk.rstrip("\n").split("\x1f", 4)
                    info[sha] = Commit(sha, short, date, author, subject, "")
            for h in unknown:
                self._extra[h] = info.get(full.get(h, ""))
        return {h: self._extra[h] for h in wanted if self._extra[h]}

    def changed_files(self, hashes: Iterable[str]) -> Dict[str, List[str]]:
        """커밋마다 바뀐 파일. 머지 커밋은 첫 부모와 비교합니다."""
        wanted = list(dict.fromkeys(hashes))
        missing = [h for h in wanted if h not in self._files]
        if missing:
            raw = git_output(
                self.repo_dir, "show", "-m", "--first-parent", "--name-only", "--format=%x1e%h", *missing
            )
            for h in missing:
                self._files[h] = []
            for chunk in raw.split("\x1e")[1:]:
                short, _, names = chunk.partition("\n")
                self._files[short] = [f for f in names.split("\n") if f]
        return {h: self._files[h] for h in wanted}

    def deleted_issue_docs(self) -> Dict[str, Tuple[str, str]]:
        """지워진 이슈 문서: ISS-번호 → (지운 커밋, 경로). 여러 번 지워졌으면 가장 최근 것."""
        if self._deleted_docs is None:
            self._deleted_docs = {}
            c_hash = ""
            for line in git_output(
                self.repo_dir, "log", "--diff-filter=D", "--name-only", "--format=@@@%h", "--", "docs/issues/"
            ).splitlines():
                if line.startswith("@@@"):
                    c_hash = line[3:]
                    continue
                m = ISSUE_ID_PATTERN.search(Path(line).stem) if line.endswith(".md") else None
                if m:
                    self._deleted_docs.setdefault(m.group(1).upper(), (c_hash, line))
        return self._deleted_docs

    def issue_doc_authors(self) -> Dict[str, Tuple[str, str]]:
        """ISS-번호 → 이슈 문서를 처음 만든 사람 (이름, 메일). 지금 브랜치에 없으면 다른 브랜치에서 찾습니다."""
        found: Dict[str, Tuple[str, str]] = {}
        for where in ("HEAD", "--all"):
            who = ("", "")
            by_path: Dict[str, Tuple[str, str]] = {}
            here: Dict[str, Tuple[str, str]] = {}
            for line in git_output(
                self.repo_dir, "log", where, "--reverse", "--diff-filter=AR", "-M", "--name-status",
                "--format=@@@%aN%x1f%aE", "--", "docs/issues/"
            ).splitlines():
                if line.startswith("@@@"):
                    name, _, email = line[3:].partition("\x1f")
                    who = (name, email)
                    continue
                paths = line.split("\t")[1:]
                m = ISSUE_ID_PATTERN.search(Path(paths[-1]).stem) if paths and paths[-1].endswith(".md") else None
                if m:   # 번호를 바꾼 문서는 옛 이름으로 처음 만든 사람을 따릅니다.
                    by_path[paths[-1]] = by_path.get(paths[0], who)
                    here.setdefault(m.group(1).upper(), by_path[paths[-1]])
            found = {**here, **found}
        return found

    def doc_lineage(self, path: str) -> List[str]:
        """path 를 고친 커밋 중 지금 내용(또는 지운 것)까지 이어지는 것 — git log 의 기본 단순화로,
        머지에서 한쪽 내용을 버렸으면 버린 쪽 브랜치의 커밋은 빠집니다."""
        if path not in self._lineage:
            self._lineage[path] = git_output(self.repo_dir, "log", "--format=%h", "--", path).split()
        return self._lineage[path]

    def read_blobs(self, specs: Iterable[str]) -> Dict[str, str]:
        """`커밋:경로` 여러 개의 내용을 한 번에 읽습니다. 없으면 빈 글."""
        wanted = list(dict.fromkeys(specs))
        missing = [s for s in wanted if s not in self._blobs]
        if missing:
            out = git_bytes(self.repo_dir, "cat-file", "--batch", stdin="\n".join(missing) + "\n")
            pos = 0
            for spec in missing:
                end = out.find(b"\n", pos)
                header = out[pos:end].split() if end >= 0 else []
                pos = end + 1 if end >= 0 else len(out)
                content = b""
                if len(header) == 3 and header[1] == b"blob":
                    size = int(header[2])
                    content = out[pos:pos + size]
                    pos += size + 1
                self._blobs[spec] = content.decode("utf-8", errors="replace").replace("\r\n", "\n")
        return {s: self._blobs[s] for s in wanted}


_history_cache: Dict[str, GitHistory] = {}
_history_lock = threading.Lock()


def load_history(repo_dir: Path) -> GitHistory:
    """HEAD 가 그대로면 앞에서 읽은 기록을 돌려줍니다 (저장소마다 마지막 것 하나만 보관)."""
    head = git_output(repo_dir, "rev-parse", "HEAD").strip()
    key = str(repo_dir)
    with _history_lock:
        cached = _history_cache.get(key)
    if cached and head and cached.head == head:
        return cached
    history = GitHistory(repo_dir, head, cached)
    with _history_lock:
        _history_cache[key] = history
    return history


def forget_history(repo_dir: Path) -> None:
    with _history_lock:
        _history_cache.pop(str(repo_dir), None)


# ── 이슈 ─────────────────────────────────────────────────────────────────────

def new_issue(issue_id: str, **values: Any) -> Dict[str, Any]:
    return {
        "issue_id": issue_id,
        "title": issue_id,
        "status": "open",
        "kind": "bug",   # bug · feature(기능 추가)
        "feature": "unassigned",
        "features": [],
        "related_commits": [],
        "linked_commits": [],   # 앱에서 직접 골라 이은 커밋
        "refs": [],
        "doc_path": "",
        "why_summary": "",
        "how_summary": "",
        "tradeoff_summary": "",
        "body": "",
        "sections": {},   # 앱에서 '새 이슈 기록'으로 적은 이슈의 칸들
        "mentioned_files": [],
        "verified": False,
        "verified_at": "",
        "commits": [],
        "connections": [],
        "github_number": 0,
        "github_url": "",
        "github_branch": "",
        "author": "",   # 등록한 사람. 알 수 없으면 빈 글
        **values,
    }


def kind_of(meta: Dict[str, str], subject: str = "") -> str:
    """이슈 문서의 `kind:` 나 커밋 제목의 `feat:` 로 본 종류."""
    return "feature" if meta.get("kind", "").lower() == "feature" or re.match(r"feat(?:\([^)]*\))?!?:", subject, re.I) else "bug"


def find_refs(text: str, own_id: str) -> List[str]:
    return sorted({m.upper() for m in ISSUE_ID_PATTERN.findall(text)} - {own_id})


def doc_title(meta: Dict[str, str], body: str) -> str:
    """이슈 문서의 제목 (frontmatter `title:`, 없으면 첫 `#` 줄). 앞의 `[ISS-번호]` 는 뺍니다."""
    h1 = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
    title = meta.get("title") or (h1.group(1).strip() if h1 else "")
    return re.sub(r"^\[ISS-\d+\]\s*", "", title, flags=re.I).strip()


def search_commits(repo_dir: Path, query: str, limit: int = 50) -> List[Dict[str, str]]:
    """이슈에 이을 커밋 고르기. 검색어가 없으면 지금 브랜치의 최근 커밋, 있으면 모든 브랜치에서 메시지나 해시로 찾습니다."""
    show = ["log", f"-{limit}", "--date=short", "--format=%h%x1f%ad%x1f%an%x1f%s"]
    texts = []
    if re.fullmatch(r"[0-9a-fA-F]{4,40}", query):
        texts.append(git_output(repo_dir, *show[:1], "-1", *show[2:], query, "--"))
    options = ["--branches", "--remotes", "--fixed-strings", "--regexp-ignore-case", f"--grep={query}"] if query else ["HEAD"]
    texts.append(git_output(repo_dir, *show, *options, "--"))
    rows = [line.split("\x1f", 3) for text in texts for line in text.splitlines() if line.count("\x1f") >= 3]
    return [dict(zip(("hash", "date", "author", "message"), row)) for row in {row[0]: row for row in rows}.values()][:limit]


def find_code_mentions(text: str) -> List[str]:
    """글에서 `경로/파일.확장자` 로 적은 이름 (실제로 있는 파일인지는 보지 않음)."""
    return sorted(set(re.findall(r"`([a-zA-Z0-9_./-]+\.[a-zA-Z0-9]+)`", text)))


def existing_code_files(repo_dir: Path, names: Iterable[str]) -> List[str]:
    return [n for n in names if (repo_dir / n).exists() and not n.startswith("docs/issues")]


def closing_text_to_sections(text: str) -> str:
    """닫는 커밋 메시지의 `[원인]` 같은 줄을 문서와 같은 방법으로 읽도록 제목 줄로 바꿉니다."""
    return re.sub(r"^\[(증상|원인|해결|배경|만들 내용|구현|확인|남은 일|경과)\]\s*$", r"## \1", text, flags=re.M)


def closing_message_body(msg: str) -> str:
    """닫는 커밋 메시지에서 제목 줄과 도구가 붙인 줄(기능 · 앞선 커밋 · Issue · 공동 작성자)을 뺀 본문."""
    text = "\n".join(msg.splitlines()[1:])
    text = re.sub(r"^(?:기능|앞선 커밋|Issue|Co-Authored-By|Signed-off-by):.*$", "", text, flags=re.M | re.I)
    return display_body(closing_text_to_sections(text))


def load_issue_docs(repo_dir: Path) -> Issues:
    """docs/issues/*.md → 진행 중인 이슈."""
    issues: Issues = {}
    issues_dir = repo_dir / "docs" / "issues"
    if not issues_dir.exists():
        return issues
    for md_file in sorted(issues_dir.rglob("*.md")):
        if md_file.name.lower() == "readme.md":
            continue
        text = md_file.read_text(encoding="utf-8", errors="replace")
        meta, body = parse_frontmatter_and_body(text)

        iss_id = meta.get("id", "").upper()
        if not iss_id:
            m = ISSUE_ID_PATTERN.search(md_file.stem) or ISSUE_ID_PATTERN.search(text)
            iss_id = m.group(1).upper() if m else md_file.stem.upper()

        title = doc_title(meta, body) or md_file.stem

        status = meta.get("status", "")
        if not status:
            st = re.search(r"(?:상태|status)\s*[:|]\s*`?([a-zA-Z가-힣_-]+)`?", body, re.I)
            status = st.group(1).lower() if st else "open"

        feature = meta.get("feature") or meta.get("features") or ""
        if not feature:
            ft = re.search(r"(?:기능|feature)\s*[:|]\s*`?([a-zA-Z0-9가-힣_./-]+)`?", body, re.I)
            feature = ft.group(1) if ft else "unassigned"
        features = split_features(feature)

        issues[iss_id] = new_issue(
            iss_id,
            title=title,
            status=status,
            feature=", ".join(features) or "unassigned",
            features=features,
            related_commits=COMMIT_HASH_PATTERN.findall(meta.get("commits", "")),
            refs=find_refs(text, iss_id),
            doc_path=md_file.relative_to(repo_dir).as_posix(),
            kind=kind_of(meta),
            **read_summaries(body, kind_of(meta)),
            body=display_body(body),
            mentioned_files=existing_code_files(repo_dir, find_code_mentions(body)),
            verified=meta.get("human_verified", "").lower() in ("true", "yes", "1"),
        )
    return issues


def find_renumbered_mentions(history: GitHistory, issues: Issues) -> Dict[str, Dict[str, str]]:
    """커밋에 적힌 ISS-번호가 그 커밋 때는 다른 이슈였던 경우: 커밋 해시 → {적힌 번호: 지금 번호}.

    다른 브랜치에서 같은 번호를 먼저 쓰고 머지하며 번호를 바꾸면(예: ISS-007 → ISS-010)
    이미 있는 커밋 메시지에는 옛 번호가 남습니다. 커밋이 고친 docs/issues/ISS-N.md 의 제목이 ISS-N 문서가
    지금까지 거쳐 온 제목(doc_lineage) 어디에도 없고 다른 이슈 하나가 그 제목이면 그 이슈로 옮깁니다.
    그런 이슈가 없으면(머지에서 버려진 제목 수정 등) 적힌 번호를 그대로 둡니다.
    """
    candidates: List[Tuple[str, str, str]] = []   # (커밋, 적힌 번호, 문서 경로)
    for c in history.commits:
        named = {m.upper() for m in ISSUE_ID_PATTERN.findall(c.subject) + ISSUE_TRAILER_PATTERN.findall(c.message)}
        for path, _, _ in c.stats:
            if not path.startswith("docs/issues/") or not path.endswith(".md") or "=>" in path:
                continue
            m = ISSUE_ID_PATTERN.search(Path(path).stem)
            if m and m.group(1).upper() in named:
                candidates.append((c.hash, m.group(1).upper(), path))
    if not candidates:
        return {}

    def title_of(text: str) -> str:
        return doc_title(*parse_frontmatter_and_body(text)) if text else ""

    # 문서를 지운 커밋(닫는 커밋)은 지우기 전 내용을 봅니다.
    now = history.read_blobs(f"{h}:{p}" for h, _, p in candidates)
    before = history.read_blobs(f"{h}^:{p}" for h, _, p in candidates if not now[f"{h}:{p}"])
    owner_of: Dict[str, List[str]] = defaultdict(list)
    for iid, rec in issues.items():
        owner_of[rec["title"]].append(iid)

    moved: Dict[str, Dict[str, str]] = {}
    for h, iid, path in candidates:
        then = title_of(now[f"{h}:{path}"] or before.get(f"{h}^:{path}", ""))
        if not then or then == (issues.get(iid) or {}).get("title") or len(owner_of.get(then, [])) != 1:
            continue
        lineage = history.doc_lineage(path)
        if then in {title_of(t) for t in history.read_blobs(f"{x}:{path}" for x in lineage).values()}:
            continue  # 같은 이슈의 옛 제목
        moved.setdefault(h, {})[iid] = owner_of[then][0]
    return moved


def remap_ids(ids: Iterable[str], moved: Dict[str, str]) -> List[str]:
    """find_renumbered_mentions 의 한 커밋 몫으로 번호를 바꿉니다."""
    return sorted({moved.get(i, i) for i in ids})


def recover_closed_issues(history: GitHistory, issues: Issues) -> None:
    """해결되어 파일이 지워진 이슈를 git 기록(지우기 전 문서 + `Issue: ISS-번호` 가 있는 닫는 커밋)에서 되살립니다."""
    closing: Dict[str, str] = {}
    for c_hash, msg in history.messages.items():  # 최신 커밋부터
        for m in ISSUE_TRAILER_PATTERN.findall(msg):
            closing.setdefault(m.upper(), c_hash)

    deleted = history.deleted_issue_docs()
    targets = sorted((set(closing) | set(deleted)) - set(issues))
    spec_of = {iid: f"{deleted[iid][0]}^:{deleted[iid][1]}" for iid in targets if iid in deleted}
    docs = history.read_blobs(spec_of.values())

    for iid in targets:
        msg = history.messages.get(closing.get(iid, ""), "")
        meta, doc_body = parse_frontmatter_and_body(docs[spec_of[iid]]) if iid in spec_of else ({}, "")

        subject = msg.splitlines()[0] if msg else iid
        subject = re.sub(r"^\w+(\([^)]*\))?!?:\s*|\s*\([^()]*ISS-\d+[^()]*\)\s*$", "", subject)
        feat_line = re.search(r"^기능:\s*(.+)$", msg, re.M)
        features = split_features(meta.get("features") or meta.get("feature") or "")
        if not features and feat_line:
            features = split_features(feat_line.group(1).replace(", ", "\n"))
        prior = " ".join(re.findall(r"^앞선 커밋:(.*)$", msg, re.M)) + " " + meta.get("commits", "")

        # 닫는 커밋에 절이 있으면 그쪽이 마지막 내용입니다 (지우기 전 문서에는 확인 결과가 없을 수 있음).
        closing_body, final_doc = closing_message_body(msg), display_body(doc_body)
        full_body = closing_body if re.search(r"^## ", closing_body, re.M) else final_doc or closing_body

        kind = kind_of(meta, msg)
        written, before = read_summaries(closing_body, kind), read_summaries(doc_body, kind)

        issues[iid] = new_issue(
            iid,
            title=meta.get("title") or subject,
            status="완료" if iid in closing else "취소",
            feature=", ".join(features) or "unassigned",
            features=features,
            doc_path=f"(git 기록 {closing.get(iid) or deleted[iid][0]})",
            kind=kind,
            **{key: written[key] or before[key] for key in written},
            body=full_body,
            related_commits=COMMIT_HASH_PATTERN.findall(prior),
            refs=find_refs(f"{doc_body}\n{msg}", iid),
        )


def merge_github_issues(issues: Issues, github: Dict[str, Any], repo_dir: Path) -> None:
    """GitHub 에서 읽은 이슈 기록(github_issues.py)을 문서 · git 기록에서 읽은 이슈와 합칩니다.

    GitHub 가 원본입니다. 같은 이슈가 양쪽에 있으면 제목 · 상태 · 내용 모두 GitHub 를 따르고, 이번에 읽지 못했으면
    마지막으로 읽은 것을 씁니다. 다만 파일이나 닫는 커밋을 옮겨 적은 본문(copied)으로 닫힌 이슈는 닫을 때 적은
    내용이 git 기록에만 있어, 내용은 git 기록에서 가져옵니다.
    """
    for iid, gh in (github.get("records") or {}).items():
        cur = issues.get(iid)
        link = {"github_number": gh["number"], "github_url": gh["url"], "github_branch": gh["branch"]}
        from_git = bool(cur) and cur["doc_path"].startswith("(git 기록")
        if from_git and gh["closed"] and gh.get("copied", True):
            cur.update(link, title=gh["title"], status=gh["status"])
            if gh.get("kind") == "feature":
                cur["kind"] = "feature"
            continue
        old = cur or new_issue(iid)
        features = gh["features"] or old["features"]
        issues[iid] = new_issue(
            iid,
            title=gh["title"],
            status=gh["status"],
            kind=gh.get("kind") or old["kind"],
            feature=", ".join(features) or "unassigned",
            features=features,
            related_commits=list(dict.fromkeys(gh["related_commits"] + old["related_commits"])),
            refs=sorted(set(gh["refs"]) | set(old["refs"])),
            doc_path=old["doc_path"] if old["doc_path"].endswith(".md") else f"(GitHub #{gh['number']})",
            body=gh.get("body") or old["body"],
            mentioned_files=sorted(set(existing_code_files(repo_dir, gh["mentions"])) | set(old["mentioned_files"])),
            verified=old["verified"],
            **{key: gh[key] or old[key] for key in ("why_summary", "how_summary", "tradeoff_summary")},
            **link,
        )


def fill_issue_authors(history: GitHistory, issues: Issues, records: Dict[str, Any]) -> None:
    """이슈를 등록한 사람을 채웁니다.

    GitHub 에 직접 올린 이슈는 올린 사람입니다. 이슈 파일을 옮겨 적었거나 자동화(GitHub Actions)가 올린 이슈는
    올린 사람과 등록한 사람이 다를 수 있어, 이슈 파일을 처음 만든 커밋의 작성자를 씁니다.
    파일도 없이 닫는 커밋만 남은 이슈는 그 커밋의 작성자입니다.
    """
    docs = history.issue_doc_authors()
    direct = {iid: gh["author"] for iid, gh in records.items() if gh.get("author") and not gh.get("copied", True)}
    # git 의 이름 · 메일 → GitHub 아이디. 양쪽을 다 아는 이슈에서 알아내, 같은 사람이 두 이름으로 나뉘지 않게 합니다.
    logins: Dict[str, Counter] = defaultdict(Counter)
    for iid in set(direct) & set(docs):
        for key in docs[iid]:
            logins[key][direct[iid]] += 1

    def login_of(name: str, email: str = "") -> str:
        known = logins.get(email) or logins.get(name)
        noreply = NOREPLY_PATTERN.fullmatch(email)
        return known.most_common(1)[0][0] if known else noreply.group(1) if noreply else name

    closed_by: Dict[str, str] = {}
    for commit in history.commits:   # 최신 커밋부터
        for iid in ISSUE_TRAILER_PATTERN.findall(commit.message):
            closed_by.setdefault(iid.upper(), commit.author)

    for iid, rec in issues.items():
        if iid in direct:
            rec["author"] = direct[iid]
        elif iid in docs:
            rec["author"] = login_of(*docs[iid])
        else:
            rec["author"] = (records.get(iid) or {}).get("author") or login_of(closed_by.get(iid, ""))


def merge_issue_notes(issues: Issues, notes: Iterable[Any]) -> None:
    """웹에서 적은 이해 정리(issue_notes)를 문서에서 읽은 이슈에 얹습니다."""
    for n in notes:
        iid = n["issue_id"].upper()
        extra_files = json.loads(n["target_files_json"] or "[]")
        sections = json.loads(n["sections_json"] or "{}")
        if iid not in issues:
            issues[iid] = new_issue(
                iid,
                title=n["title"] or iid,
                status=n["status"] or "open",
                kind=n["kind"] or "bug",
                feature=n["feature"] or "unassigned",
                features=split_features(n["feature"]),
                doc_path="(웹 트래커 등록)",
                sections=sections,
                body=record_body(sections) if sections else "",
                why_summary=n["why_summary"] or "",
                how_summary=n["how_summary"] or "",
                tradeoff_summary=n["tradeoff_summary"] or "",
                mentioned_files=extra_files,
                verified=bool(n["verified"]),
                verified_at=n["verified_at"] or "",
            )
        else:
            rec = issues[iid]
            # 웹 편집 화면은 상태 · 기능을 늘 open · unassigned 로 보내므로, 문서에 값이 있으면 문서를 따릅니다.
            if n["status"] and rec["status"] == "undocumented":
                rec["status"] = n["status"]
                rec["kind"] = n["kind"] or rec["kind"]
            if not rec["features"] and split_features(n["feature"]):
                rec["feature"] = n["feature"]
                rec["features"] = split_features(n["feature"])
            if n["title"] and not rec["github_number"]:   # GitHub 이슈의 제목은 GitHub 를 따름
                rec["title"] = n["title"]
            for key in ("why_summary", "how_summary", "tradeoff_summary"):
                if n[key]:
                    rec[key] = n[key]
            if extra_files:
                rec["mentioned_files"] = sorted(set(rec["mentioned_files"]) | set(extra_files))
            rec["verified"] = bool(n["verified"]) or rec["verified"]
            rec["verified_at"] = n["verified_at"] or rec["verified_at"]
        issues[iid]["linked_commits"] = json.loads(n["commits_json"] or "[]")
        memo = " ".join(n[key] or "" for key in ("title", "why_summary", "how_summary", "tradeoff_summary"))
        memo += "\n" + "\n".join(sections.values())
        issues[iid]["refs"] = sorted(set(issues[iid]["refs"]) | set(find_refs(memo, iid)))


def complete_issue_commits(history: GitHistory, issues: Issues) -> None:
    """이슈마다 연결된 커밋을 채웁니다 (최신 먼저).

    제목에 ISS-번호가 있는 커밋에, 이슈 문서의 `commits:` 와 닫는 커밋의 `앞선 커밋:` 에 적힌 커밋을 더합니다 —
    실제로 코드를 고친 커밋은 제목에 번호가 없는 경우가 많습니다. 저장소에 없는 해시는 건너뜁니다.
    앱에서 골라 이은 커밋(linked_commits)에는 manual 을 달아, 화면에서 연결을 풀 수 있게 합니다.
    """
    related = history.find_commits(h for rec in issues.values() for h in rec["related_commits"] + rec["linked_commits"])
    for rec in issues.values():
        found_by_text = set(rec["related_commits"])
        for h in dict.fromkeys(rec["related_commits"] + rec["linked_commits"]):
            if h not in related or any(c["hash"].startswith(h) or h.startswith(c["hash"]) for c in rec["commits"]):
                continue
            c = related[h]
            rec["commits"].append({"hash": c.hash, "date": c.date, "message": c.subject, "manual": h not in found_by_text})

    files_of = history.changed_files(c["hash"] for rec in issues.values() for c in rec["commits"])
    for iid, rec in issues.items():
        for c in rec["commits"]:
            files = files_of[c["hash"]]
            c["file_count"] = len(files)
            c["code_file_count"] = sum(1 for f in files if is_code_file(f))
        rec["commits"].sort(key=lambda c: history.order.get(c["hash"], len(history.order)))
        # 고친 커밋과 닫은 커밋에 모두 `Issue:` 가 있을 수 있어, 가장 최근 것만 닫은 커밋으로 봅니다.
        closing = next((c for c in rec["commits"] if iid in [
            m.upper() for m in ISSUE_TRAILER_PATTERN.findall(history.messages.get(c["hash"], ""))
        ]), None)
        for c in rec["commits"]:
            c["closes"] = c is closing


def is_code_file(path: str) -> bool:
    return not path.startswith("docs/") and not path.endswith(".md")


def collect_issue_files(issues: Issues, commit_files: Dict[str, set]) -> Dict[str, set]:
    """이슈마다 문서에 적힌 파일과 연결된 커밋이 고친 코드 파일."""
    issue_files: Dict[str, set] = {}
    for iid, rec in issues.items():
        fset = set(rec.get("mentioned_files") or [])
        hashes = [c["hash"] for c in rec.get("commits") or []] + list(rec.get("related_commits") or [])
        for h in hashes:
            # 문서에 적힌 해시는 git 이 줄여 준 해시와 길이가 다를 수 있습니다.
            for full, paths in commit_files.items():
                if full.startswith(h) or h.startswith(full):
                    fset |= paths
        issue_files[iid] = {f for f in fset if is_code_file(f)}
    return issue_files


def compute_issue_connections(issues: Issues, commit_files: Dict[str, set]) -> None:
    """이슈 문서 · 커밋에서 찾은 근거로 이슈끼리 자동 연결합니다. 연결은 늘 양쪽 이슈에 똑같이 남습니다.

    - 참조: 이슈 문서나 닫는 커밋 메시지에 상대 ISS-번호가 있음
    - 동일 기능: `분야 / 기능` 이 같음
    - 공유 파일: 같은 코드를 고침. 여러 이슈가 함께 고치는 파일은 연관성이 낮으므로 파일마다
      1 / (고친 이슈 수 - 1) 점을 주고, 합이 1 점 이상일 때만 연결합니다 (문서 파일은 보지 않음).
    """
    issue_files = collect_issue_files(issues, commit_files)
    touched_by = Counter(f for fset in issue_files.values() for f in fset)
    links: Dict[str, List[Dict[str, Any]]] = {iid: [] for iid in issues}

    for a, b in itertools.combinations(sorted(issues), 2):
        reasons: List[str] = []
        if b in issues[a].get("refs", []) or a in issues[b].get("refs", []):
            reasons.append("문서/메모 내 교차 참조")
        for ft in issues[a].get("features", []):
            if ft in issues[b].get("features", []):
                reasons.append(f"동일 기능({ft})")
        shared, strong = shared_files_between(issue_files[a], issue_files[b], touched_by)
        if strong:
            reasons.append(f"공유 파일({summarize_names(shared)})")
        if reasons:
            for src, dst in ((a, b), (b, a)):
                links[src].append({"target_id": dst, "reasons": list(reasons), "shared_files": shared})

    for iid, rec in issues.items():
        rec["connections"] = sorted(links[iid], key=lambda x: -len(x["reasons"]))


def shared_files_between(a: Iterable[str], b: Iterable[str], used_by: Counter) -> Tuple[List[str], bool]:
    """함께 쓰는 파일(드문 것 먼저)과, 연결로 볼 만큼 드문 파일인지(점수 합 1 이상)."""
    shared = sorted(set(a) & set(b), key=lambda f: (used_by[f], f))
    return shared, sum(1 / (used_by[f] - 1) for f in shared) >= 1


def summarize_names(names: List[str]) -> str:
    return ", ".join(names[:3]) + (f" 외 {len(names) - 3}개" if len(names) > 3 else "")


def apply_issue_links(repo_id: int, issues: Issues) -> None:
    """자동 연결 위에 사람이 정한 연결(issue_links)을 얹습니다. 다시 동기화해도 사람이 정한 것이 남습니다."""
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM issue_links WHERE repo_id = ?", (repo_id,)).fetchall()

    for rec in issues.values():
        for c in rec.get("connections") or []:
            c.update(manual=False, note="")

    for r in rows:
        a, b = r["issue_a"], r["issue_b"]
        if a not in issues or b not in issues:
            continue
        for src, dst in ((a, b), (b, a)):
            conns = issues[src].setdefault("connections", [])
            found = next((c for c in conns if c["target_id"] == dst), None)
            if r["kind"] == "hidden":
                if found:
                    conns.remove(found)
                continue
            if not found:
                found = {"target_id": dst, "reasons": [], "shared_files": []}
                conns.append(found)
            found.update(manual=True, note=r["note"])
            found["reasons"].insert(0, f"직접 연결({r['note']})" if r["note"] else "직접 연결")


# ── 기능 문서 ────────────────────────────────────────────────────────────────

def apply_issue_stars(repo_id: int, issues: Issues) -> None:
    """사람이 별표한 이슈를 표시합니다. 분석 결과와 따로 두어 다시 동기화해도 남습니다."""
    with get_db() as conn:
        starred = {r["issue_id"] for r in conn.execute("SELECT issue_id FROM issue_stars WHERE repo_id = ?", (repo_id,))}
    for iid, rec in issues.items():
        rec["starred"] = iid in starred


def load_feature_docs(repo_dir: Path, docs_dir: Path, issues: Issues) -> List[Dict[str, Any]]:
    """docs_dir 의 기능 문서(저장소의 docs/features/<분야>.md 의 '# 분야' · '## 기능')를 읽어 기능 목록을 만듭니다 — 기능 마인드 맵용.

    이슈 문서의 features 와 같은 이름(`분야 / 기능`)을 key 로 씁니다. 기능끼리의 연결(related)은
    같은 이슈를 함께 갖거나 '관련 코드' 가 겹치는 경우이고, 겹치는 파일은 이슈 연결과 같은 방법으로 셉니다
    (여러 기능이 함께 쓰는 파일일수록 점수가 낮고, 합이 1 점 이상일 때만 연결).
    """
    feats: List[Dict[str, Any]] = []
    for path in sorted(docs_dir.glob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        category, current, section, in_code = "", None, "", False
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("```"):
                in_code = not in_code
            if in_code:
                continue
            heading = re.match(r"^(#{1,6}) (.+)$", line)
            if heading:
                level, title = len(heading.group(1)), heading.group(2).strip()
                if level == 1 and not category:
                    category = title
                elif level == 2 and category:
                    current = {
                        "key": f"{category} / {title}", "category": category, "name": title,
                        "doc_path": f"docs/features/{path.name}", "summary": "", "kind": "", "usage": "",
                        "default": "", "files": [], "issues": [], "related": [],
                    }
                    feats.append(current)
                section = title if level > 2 else ""
                continue
            if current is None:
                continue
            meta = re.match(r"^- \*\*(분류|사용 여부|기본값)\*\*: (.*)$", line)
            if meta and not section:
                current[{"분류": "kind", "사용 여부": "usage", "기본값": "default"}[meta.group(1)]] = meta.group(2).strip()
            elif line.startswith("> ") and not section:
                current["summary"] = f"{current['summary']} {line[2:].strip()}".strip()
            elif section.startswith("관련 코드"):
                for cand in re.findall(r"`([\w./-]+\.\w+)`", line):
                    if cand not in current["files"] and not cand.startswith("docs/") and (repo_dir / cand).is_file():
                        current["files"].append(cand)

    for f in feats:
        f["issues"] = sorted(iid for iid, rec in issues.items() if f["key"] in rec.get("features", []))

    used_by = Counter(p for f in feats for p in f["files"])
    for a, b in itertools.combinations(feats, 2):
        reasons = []
        shared_issues = [i for i in a["issues"] if i in b["issues"]]
        if shared_issues:
            reasons.append(f"같은 이슈({', '.join(shared_issues)})")
        shared, strong = shared_files_between(a["files"], b["files"], used_by)
        if strong:
            reasons.append(f"같은 코드({summarize_names(shared)})")
        if reasons:
            a["related"].append({"key": b["key"], "reasons": reasons})
            b["related"].append({"key": a["key"], "reasons": reasons})
    return feats


# ── 파일 통계 ────────────────────────────────────────────────────────────────

def is_doc(path: str) -> bool:
    """문서(README · .md)는 코드를 고칠 때마다 함께 고쳐 순위 위쪽을 차지하므로, 파일별 이슈와 수정 통계에서 뺍니다."""
    name = Path(path).name.lower()
    return name.endswith(".md") or name.split(".")[0] == "readme"


def build_period_file_rankings(events: List[Dict[str, Any]], days: Optional[int]) -> List[Dict[str, Any]]:
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d") if days is not None else ""
    agg: Dict[str, Dict[str, Any]] = {}
    for ev in events:
        if ev["date"] < cutoff or is_doc(ev["path"]):
            continue
        rec = agg.setdefault(ev["path"], {
            "path": ev["path"], "commits": 0, "added": 0, "deleted": 0, "churn": 0,
            "last_modified": ev["date"], "history": [],
        })
        rec["commits"] += 1
        rec["added"] += ev["added"]
        rec["deleted"] += ev["deleted"]
        rec["churn"] += ev["added"] + ev["deleted"]
        rec["last_modified"] = max(rec["last_modified"], ev["date"])
        if len(rec["history"]) < 20:
            rec["history"].append({k: v for k, v in ev.items() if k != "path"})
    return sorted(agg.values(), key=lambda x: (x["commits"], x["churn"]), reverse=True)[:12]


def new_file_stat(path: str, last_modified: str) -> Dict[str, Any]:
    return {
        "path": path, "issue_ids": set(), "commit_count": 0, "lines_added": 0, "lines_deleted": 0,
        "last_modified": last_modified, "recent_commits": [],
    }


def rank_files(file_stats: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    files = []
    for fs in file_stats.values():
        if is_doc(fs["path"]):
            continue
        issue_ids = sorted(fs["issue_ids"])
        churn = fs["lines_added"] + fs["lines_deleted"]
        files.append({
            **fs,
            "issue_ids": issue_ids,
            "issue_count": len(issue_ids),
            "churn": churn,
            "fragility_score": (len(issue_ids) * 10) + (fs["commit_count"] * 2) + min(churn // 50, 20),
        })
    files.sort(key=lambda x: (x["issue_count"], x["fragility_score"]), reverse=True)
    return files


# ── 분석 ─────────────────────────────────────────────────────────────────────

def has_real_text(val: str) -> bool:
    return bool(val and EMPTY_TEXT not in val)


def analyze_repository(repo_id: int, repo_dir: Path, github: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """github: GitHub 에서 읽은 이슈 {"records": …, "stale": …}. 다시 분석할 때 쓰도록 결과에 그대로 담습니다."""
    github = github or {}
    history = load_history(repo_dir)
    issues = load_issue_docs(repo_dir)
    recover_closed_issues(history, issues)
    merge_github_issues(issues, github, repo_dir)
    fill_issue_authors(history, issues, github.get("records") or {})
    renumbered = find_renumbered_mentions(history, issues)

    file_stats: Dict[str, Dict[str, Any]] = {}
    co_changes: Counter = Counter()
    recent_commits: List[Dict[str, Any]] = []
    events: List[Dict[str, Any]] = []
    commit_files: Dict[str, set] = defaultdict(set)

    for idx, commit in enumerate(history.commits):
        closed_here = ISSUE_TRAILER_PATTERN.findall(commit.message)
        matched = remap_ids(
            {m.upper() for m in ISSUE_ID_PATTERN.findall(commit.subject) + closed_here}, renumbered.get(commit.hash, {})
        )
        if idx < 30:
            recent_commits.append({
                "hash": commit.hash, "date": commit.date, "author": commit.author,
                "message": commit.subject, "issues": matched,
            })

        touched: set = set()
        for path, added, deleted in commit.stats:
            if path.startswith("docs/issues/") or path.endswith(".png"):
                continue
            commit_files[commit.hash].add(path)
            events.append({
                "path": path, "date": commit.date, "hash": commit.hash, "author": commit.author,
                "message": commit.subject, "added": added, "deleted": deleted, "issues": matched,
            })
            fs = file_stats.setdefault(path, new_file_stat(path, commit.date))
            fs["commit_count"] += 1
            fs["lines_added"] += added
            fs["lines_deleted"] += deleted
            fs["last_modified"] = max(fs["last_modified"], commit.date)
            if len(fs["recent_commits"]) < 5:
                fs["recent_commits"].append({"hash": commit.hash, "date": commit.date, "message": commit.subject})
            if matched:
                fs["issue_ids"].update(matched)
                if not is_doc(path):
                    touched.add(path)

        for iid in matched:
            if iid not in issues:
                issues[iid] = new_issue(iid, title=f"(문서 미작성) {commit.subject[:55]}", status="undocumented", kind=kind_of({}, commit.subject))
            issues[iid]["commits"].append({"hash": commit.hash, "date": commit.date, "message": commit.subject})
        if 2 <= len(touched) <= 15:
            co_changes.update(itertools.combinations(sorted(touched), 2))

    with get_db() as conn:
        notes = conn.execute("SELECT * FROM issue_notes WHERE repo_id = ?", (repo_id,)).fetchall()
    merge_issue_notes(issues, notes)

    for iid, rec in issues.items():
        for path in rec["mentioned_files"]:
            file_stats.setdefault(path, new_file_stat(path, "-"))["issue_ids"].add(iid)

    files = rank_files(file_stats)
    complete_issue_commits(history, issues)
    compute_issue_connections(issues, commit_files)

    # 저장소에 기능 문서가 없으면 AI 로 만든 초안을 씁니다. 저장소에 문서가 생기면 언제나 그쪽이 먼저입니다.
    docs_dir = repo_dir / "docs" / "features"
    feature_docs = load_feature_docs(repo_dir, docs_dir, issues)
    generated_dir = generated_docs_dir(repo_id) / "docs" / "features"
    use_generated = not feature_docs and generated_dir.is_dir()
    if use_generated:
        docs_dir = generated_dir
        feature_docs = load_feature_docs(repo_dir, docs_dir, issues)
    features = [p.stem for p in sorted(docs_dir.rglob("*.md")) if p.name.lower() != "readme.md"]

    open_issues = sum(1 for i in issues.values() if i["status"] not in DONE_STATUSES)
    verified_issues = sum(1 for i in issues.values() if i.get("verified"))
    return {
        "version": SNAPSHOT_VERSION,
        "summary": {
            "total_issues": len(issues),
            "open_issues": open_issues,
            "closed_issues": len(issues) - open_issues,
            "explained_issues": sum(1 for i in issues.values() if has_real_text(i["why_summary"])),
            "verified_issues": verified_issues,
            "unverified_issues": len(issues) - verified_issues,
            "hotspot_files": sum(1 for f in files if f["issue_count"] >= 2),
            "tracked_features": len(features),
        },
        "features": features,
        "feature_docs": feature_docs,
        "feature_docs_generated": use_generated,
        "issues": issues,
        "files": files[:200],
        "couplings": [{"file_a": a, "file_b": b, "count": c} for (a, b), c in co_changes.most_common(10)],
        "period_stats": {
            "7d": build_period_file_rankings(events, 7),
            "14d": build_period_file_rankings(events, 14),
            "30d": build_period_file_rankings(events, 30),
            "all": build_period_file_rankings(events, None),
        },
        "recent_commits": recent_commits,
        "renumbered": renumbered,
        "github_issues": github,
    }
