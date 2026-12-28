"""이슈 문서(docs/issues/ISS-번호.md)의 frontmatter 와 절을 읽고 씁니다."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

FRONTMATTER_PATTERN = re.compile(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|\Z)", re.S | re.M)
SECTION_LIMIT = 1200
BODY_LIMIT = 60000
EMPTY_TEXT = "(아직 작성되지 않음)"

WHY_KEYWORDS = ["근본 원인", "발생 원인", "why", "root cause", "원인"]
HOW_KEYWORDS = ["해결 방법", "해결 과정", "how", "resolution", "해결"]
TRADEOFF_KEYWORDS = ["트레이드오프", "주의사항", "trade-off", "영향도"]
FILES_KEYWORDS = ["관련 파일", "target files"]

# (메모의 키, 문서에서 찾을 제목, 없을 때 새로 만드는 제목)
NOTE_SECTIONS = [
    ("why_summary", WHY_KEYWORDS, "근본 원인 (Why / Root Cause)"),
    ("how_summary", HOW_KEYWORDS, "해결 과정 (How / Resolution)"),
    ("tradeoff_summary", TRADEOFF_KEYWORDS, "트레이드오프 및 주의사항 (Trade-off & Side Effect)"),
]

# '새 이슈 기록'의 칸 → 본문의 절. GitHub 이슈의 본문 형식(AGENTS.md)과 같은 순서입니다.
RECORD_SECTIONS = {"symptom": "증상", "cause": "원인", "fix": "해결", "check": "확인", "todo": "남은 일", "log": "경과"}
FEATURE_SECTIONS = {"background": "배경", "plan": "만들 내용", "build": "구현", "check": "확인", "todo": "남은 일", "log": "경과"}


def sections_of(kind: str) -> Dict[str, str]:
    return FEATURE_SECTIONS if kind == "feature" else RECORD_SECTIONS


def note_sections(kind: str) -> List[Tuple[str, List[str], str]]:
    """이해 정리의 칸 → 문서의 절. 기능 추가는 원인 · 해결 대신 배경 · 구현을 봅니다 (예전에 원인 · 해결로 적은 것도 읽음)."""
    if kind != "feature":
        return NOTE_SECTIONS
    return [("why_summary", ["배경", *WHY_KEYWORDS], "배경 (Why)"), ("how_summary", ["구현", *HOW_KEYWORDS], "구현 (How)"), NOTE_SECTIONS[2]]


def read_summaries(body: str, kind: str) -> Dict[str, str]:
    return {key: extract_section(body, keywords) for key, keywords, _ in note_sections(kind)}


# ── 읽기 ─────────────────────────────────────────────────────────────────────

def unquote_scalar(raw: str) -> str:
    """frontmatter 값의 따옴표를 벗깁니다 (quote_scalar 의 반대)."""
    val = raw.strip()
    if re.fullmatch(r'"(?:[^"\\]|\\.)*"', val):
        return re.sub(r'\\(["\\])', r"\1", val[1:-1])
    if re.fullmatch(r"'(?:[^']|'')*'", val):
        return val[1:-1].replace("''", "'")
    return val.strip("\"'") if val[:1] in ("\"", "'") else val


def parse_frontmatter_and_body(text: str) -> Tuple[Dict[str, str], str]:
    """frontmatter 를 읽습니다. 여러 줄 목록(`key:` 아래 `  - 값`)은 줄바꿈으로 이어 붙인 문자열로 돌려줍니다."""
    m = FRONTMATTER_PATTERN.match(text)
    if not m:
        return {}, text
    meta: Dict[str, str] = {}
    key = ""
    for line in m.group(1).splitlines():
        item = re.match(r"^\s*-\s+(.+)$", line)
        if item and key:
            val = unquote_scalar(item.group(1))
            meta[key] = f"{meta[key]}\n{val}" if meta[key] else val
        elif ":" in line:
            k, v = line.split(":", 1)
            key = k.strip().lower()
            meta[key] = unquote_scalar(v)
    return meta, text[m.end():]


def split_features(raw: str) -> List[str]:
    """frontmatter 의 feature(s) 값 → 기능 이름 목록. 여러 줄 목록과 `[a, b]` 를 모두 받습니다."""
    raw = (raw or "").strip()
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1].replace(",", "\n")
    names = [unquote_scalar(x) for x in raw.splitlines()]
    return [n for n in dict.fromkeys(names) if n and n.lower() != "unassigned"]


def display_body(text: str) -> str:
    """화면에 그대로 보여 줄 이슈 본문. 머리말과 겹치는 `# 제목` 과 HTML 주석은 뺍니다."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S).strip()
    text = re.sub(r"\A# .*\n?", "", text).strip()
    return text[:BODY_LIMIT] + ("\n\n(길어서 이하 생략)" if len(text) > BODY_LIMIT else "")


def find_section(body: str, keywords: List[str]) -> Optional[Tuple[int, int, int]]:
    """제목에 keywords 가 있는 첫 절의 (제목 줄, 내용 시작 줄, 내용 끝 줄) 번호."""
    start, level = -1, 0
    lines = body.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#{2,4})\s+(.+)$", line.strip())
        if not m:
            continue
        if start < 0:
            if any(kw.lower() in m.group(2).lower() for kw in keywords):
                start, level = i, len(m.group(1))
        elif len(m.group(1)) <= level:
            return start, start + 1, i
    return (start, start + 1, len(lines)) if start >= 0 else None


def extract_section(body: str, keywords: List[str]) -> str:
    lines = body.splitlines()
    capturing, current_level = False, 0
    captured: List[str] = []
    for line in lines:
        m = re.match(r"^(#{2,4})\s+(.+)$", line.strip())
        if m:
            lvl, title = len(m.group(1)), m.group(2).lower()
            if any(kw.lower() in title for kw in keywords):
                capturing, current_level = True, lvl
                continue
            elif capturing and lvl <= current_level:
                break
        elif capturing:
            captured.append(re.sub(r"^\\(?=[ \t]*#{1,6}\s)", "", line))
    res = "\n".join(captured).strip()
    return res[:SECTION_LIMIT] + ("..." if len(res) > SECTION_LIMIT else "")


# ── 쓰기 ─────────────────────────────────────────────────────────────────────

def one_line(value: Any) -> str:
    """줄바꿈 · 제어 문자를 없애 한 줄로 만듭니다."""
    return re.sub(r"[\s\x00-\x1f\x7f\x85  ]+", " ", str(value or "")).strip()


def quote_scalar(value: Any) -> str:
    return '"' + one_line(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def plain_or_quoted(value: Any) -> str:
    """`open` 처럼 안전한 값은 그대로, 나머지는 따옴표로 감쌉니다."""
    text = one_line(value)
    safe = re.fullmatch(r"[A-Za-z가-힣][\w가-힣./ -]*", text) and text.lower() not in ("true", "false", "yes", "no", "null", "on", "off")
    return text if safe else quote_scalar(text)


def feature_lines(value: Any) -> str:
    names = split_features(str(value or ""))
    if len(names) > 1:
        return "features:\n" + "\n".join(f"  - {plain_or_quoted(n)}" for n in names)
    return f"feature: {plain_or_quoted(names[0]) if names else 'unassigned'}"


def section_text(value: Any) -> str:
    """절 안에 넣을 글. 글 속의 `## 제목` 이 새 절로 읽히지 않게 앞에 \\ 를 붙입니다."""
    return re.sub(r"^(?=[ \t]*#{1,6}\s)", r"\\", str(value or "").strip(), flags=re.M)


def file_list_text(files: List[str]) -> str:
    names = [one_line(f).replace("`", "") for f in files]
    return "\n".join(f"- `{n}`" for n in names if n) or "- (연결된 파일 없음)"


def record_body(sections: Dict[str, str]) -> str:
    """'새 이슈 기록'에 적은 칸들 → 본문. 비운 절은 제목만 남깁니다."""
    return "\n\n".join(f"## {title}\n\n{section_text(sections.get(key))}".rstrip() for key, title in sections_of("feature" if "background" in sections else "bug").items())


def render_issue_markdown(note: Dict[str, Any]) -> str:
    """새 이슈 문서. 제목 · 상태 · 기능에 따옴표나 줄바꿈이 있어도 frontmatter 가 깨지지 않습니다."""
    if note.get("sections"):
        content = record_body(note["sections"])
    else:
        content = f"## 관련 파일 (Target Files)\n{file_list_text(note.get('target_files') or [])}\n\n" + "\n\n".join(
            f"## {heading}\n{section_text(note.get(key)) or EMPTY_TEXT}" for key, _, heading in note_sections(note.get('kind', ''))
        )
    kind_line = "kind: feature\n" if note.get("kind") == "feature" else ""
    return f"""---
id: {plain_or_quoted(note['issue_id'])}
{kind_line}title: {quote_scalar(note['title'])}
status: {plain_or_quoted(note.get('status') or 'open')}
{feature_lines(note.get('feature'))}
human_verified: {"true" if note.get('verified') else "false"}
updated_at: {quote_scalar(note.get('updated_at'))}
---

# [{one_line(note['issue_id'])}] {one_line(note['title'])}

{content}
"""


def set_frontmatter(text: str, values: Dict[str, str]) -> str:
    """frontmatter 의 한 줄짜리 값만 바꾸거나 더합니다. 나머지 줄은 그대로 둡니다. values 는 따옴표까지 된 값."""
    m = FRONTMATTER_PATTERN.match(text)
    lines = m.group(1).splitlines() if m else []
    for key, val in values.items():
        idx = next((i for i, l in enumerate(lines) if re.match(rf"^{re.escape(key)}\s*:", l, re.I)), None)
        if idx is None:
            lines.append(f"{key}: {val}")
        else:
            lines[idx] = f"{key}: {val}"
    body = text[m.end():] if m else f"\n{text}"
    return "---\n" + "\n".join(lines) + "\n---\n" + body


def update_issue_markdown(text: str, note: Dict[str, Any]) -> Tuple[str, List[str]]:
    """이미 있는 이슈 문서에 바뀐 것만 반영합니다 → (새 내용, 문서에 넣지 못한 절의 키).

    증상 · 경과처럼 화면에서 다루지 않는 절과 frontmatter 값은 건드리지 않습니다. 화면에는 절이 1200자까지만
    보이므로, 그보다 긴 절은 잘린 글로 덮어쓰지 않도록 문서에 넣지 않고 앱의 메모로만 남깁니다.
    """
    meta, body = parse_frontmatter_and_body(text)
    skipped: List[str] = []

    lines = body.splitlines()
    for key, keywords, heading in note_sections(meta.get("kind", "").lower()):
        new = str(note.get(key) or "").strip()
        current_body = "\n".join(lines)
        old = extract_section(current_body, keywords)
        if not new or new == old or new == EMPTY_TEXT:
            continue
        if len(old) > SECTION_LIMIT:
            skipped.append(key)
            continue
        found = find_section(current_body, keywords)
        if found:
            _, begin, end = found
            lines[begin:end] = section_text(new).splitlines() + [""]
        else:
            lines += ["", f"## {heading}", *section_text(new).splitlines()]

    files = [one_line(f).replace("`", "") for f in note.get("target_files") or []]
    missing = [f for f in files if f and f"`{f}`" not in body]
    if missing:
        found = find_section("\n".join(lines), FILES_KEYWORDS)
        if found:
            _, begin, end = found
            kept = [l for l in lines[begin:end] if l.strip() and "(연결된 파일 없음)" not in l]
            lines[begin:end] = kept + [f"- `{f}`" for f in missing] + [""]
        else:
            lines += ["", "## 관련 파일 (Target Files)", *[f"- `{f}`" for f in missing]]

    values: Dict[str, str] = {}
    title = one_line(note.get("title"))
    h1 = next((i for i, l in enumerate(lines) if re.match(r"^#\s+", l)), None)
    old_title = meta.get("title") or (re.sub(r"^#\s+(\[ISS-\d+\]\s*)?", "", lines[h1], flags=re.I) if h1 is not None else "")
    if title and title != one_line(old_title):
        values["title"] = quote_scalar(title)
        if h1 is not None and one_line(old_title) and one_line(old_title) in lines[h1]:
            lines[h1] = lines[h1].replace(one_line(old_title), title)
    if bool(note.get("verified")) != (meta.get("human_verified", "").lower() in ("true", "yes", "1")):
        values["human_verified"] = "true" if note.get("verified") else "false"

    new_body = "\n".join(lines) + ("\n" if body.endswith("\n") or not body else "")
    if new_body.rstrip() == body.rstrip() and not values:
        return text, skipped
    if "updated_at" in meta:
        values["updated_at"] = quote_scalar(note.get("updated_at"))
    if not meta and values:
        values = {"id": plain_or_quoted(note["issue_id"]), **values}
    head = text[: len(text) - len(body)]
    return (set_frontmatter(head + new_body, values) if values else head + new_body), skipped


def write_text_atomic(path: Path, text: str) -> None:
    """쓰다가 멈춰도 원래 파일이 남도록, 옆에 다 쓴 뒤 바꿉니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save_issue_document(path: Path, note: Dict[str, Any]) -> List[str]:
    """이슈 문서를 새로 만들거나, 있으면 바뀐 것만 고칩니다 → 문서에 넣지 못한 절의 키."""
    if not path.exists():
        write_text_atomic(path, render_issue_markdown(note))
        return []
    raw = path.read_bytes().decode("utf-8")  # utf-8 이 아니면 글자를 망가뜨리지 않도록 여기서 멈춥니다.
    crlf = "\r\n" in raw
    text = raw.replace("\r\n", "\n")
    updated, skipped = update_issue_markdown(text, note)
    if updated != text:
        write_text_atomic(path, updated.replace("\n", "\r\n") if crlf else updated)
    return skipped
