"""문서 묶음(kit/)이 새로워졌을 때, 이미 묶음을 쓰는 작업 폴더에 새 부분만 넣습니다.

작업 규칙(AGENTS.md)은 저장소마다 고쳐 쓰므로 덮어쓰지 않습니다. 그 파일이 나온 예전 틀을 이 앱의 git 기록에서 찾아,
예전 틀 → 새 틀에서 바뀐 곳만 옮깁니다. 사람이 고친 곳과 겹치면 넣지 않고 알려 줍니다. 커밋은 하지 않습니다.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import tempfile
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import config
from .doc_kit import KIT_DIR, TOOL_PATH, fill_names, kit_names
from .git_analyzer import git_output

# 작업 폴더의 파일 → kit/ 의 틀
FILES = {
    "AGENTS.md": "AGENTS.md",
    "docs/issues.md": "issues.md",
    TOOL_PATH: "issues.py",
    ".github/workflows/issues-github.yml": "issues-github.yml",
}
SAME_FILE = 0.5   # 예전 틀의 줄이 이만큼도 남아 있지 않으면 이 앱이 넣은 파일로 보지 않습니다.

Lines = List[str]


class Outdated(Exception):
    """보여 준 뒤에 파일이 바뀌었습니다."""


@lru_cache(maxsize=None)
def template_versions(name: str) -> Tuple[str, ...]:
    """틀의 지금 내용과 예전 내용들, 최신부터. git 으로 받은 앱이 아니면 지금 내용뿐입니다."""
    texts = [(KIT_DIR / name).read_text(encoding="utf-8")]
    if (config.APP_DIR / ".git").exists():
        path = (KIT_DIR / name).relative_to(config.APP_DIR).as_posix()
        for commit in git_output(config.APP_DIR, "log", "--format=%H", "--", path).split():
            texts.append(git_output(config.APP_DIR, "show", f"{commit}:{path}"))
    return tuple(dict.fromkeys(t for t in texts if t))


def matched_lines(old: Lines, new: Lines) -> Dict[int, int]:
    """old 의 줄 번호 → new 에서 그대로인 줄 번호"""
    blocks = difflib.SequenceMatcher(None, old, new, autojunk=False).get_matching_blocks()
    return {b.a + k: b.b + k for b in blocks for k in range(b.size)}


def find_base(mine: Lines, versions: List[Lines]) -> Optional[Tuple[Lines, Dict[int, int]]]:
    """이 파일이 나온 틀: 남은 줄이 많고 없어진 줄이 적은 것. 같으면 최신."""
    found = [(base, matched_lines(base, mine)) for base in versions]
    base, kept = max(found, key=lambda f: 2 * len(f[1]) - len(f[0]))
    return (base, kept) if len(kept) >= SAME_FILE * len(base) else None


def contains(lines: Lines, part: Lines) -> bool:
    if len("".join(part).strip()) < 15:   # "```" 같은 흔한 줄은 있어도 같은 내용이라 볼 수 없음
        return False
    return any(lines[i:i + len(part)] == part for i in range(len(lines) - len(part) + 1))


def merge(mine: Lines, base: Lines, kept: Dict[int, int], new: Lines) -> Tuple[Lines, Lines]:
    """(base → new 의 바뀐 곳을 넣은 mine, 사람이 고친 곳과 겹쳐 넣지 못한 것의 Diff)"""
    edits: List[Tuple[int, int, Lines]] = []
    left: Lines = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, base, new, autojunk=False).get_opcodes():
        added = new[j1:j2]
        if tag == "equal" or contains(mine, added):   # 이미 넣은 것
            continue
        at = [kept.get(i) for i in range(i1, i2)]
        if at and at[0] is not None and at == list(range(at[0], at[0] + len(at))):
            edits.append((at[0], at[-1] + 1, added))
        elif not at and i1 - 1 in kept:
            edits.append((kept[i1 - 1] + 1, kept[i1 - 1] + 1, added))
        elif not at and i1 in kept:
            edits.append((kept[i1], kept[i1], added))
        elif at and not added and not any(a is not None for a in at):   # 틀에서 뺀 것을 이미 지움
            continue
        else:
            left += [f"-{line}" for line in base[i1:i2]] + [f"+{line}" for line in added]
    merged = list(mine)
    for start, end, added in sorted(edits, key=lambda e: e[:2], reverse=True):
        merged[start:end] = added
    return merged, left


def read_text(path: Path) -> Optional[str]:
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def plan(folder: Path, name: str, branch: str) -> Dict[str, Dict[str, Any]]:
    """바꿀 파일마다 {text: 새 내용, diff, left: 넣지 못한 것, token}. 이 묶음을 쓰지 않는 폴더면 빈 사전."""
    root = folder.resolve()
    if not (root / TOOL_PATH).is_file():
        return {}
    names = kit_names(name, branch)
    rules = read_text(root / "AGENTS.md") or ""
    found: Dict[str, Dict[str, Any]] = {}
    for path, template in FILES.items():
        full = root / path
        if full.resolve() != full:   # 링크로 걸어 둔 파일은 다른 곳의 파일을 고치게 되므로 뺍니다.
            continue
        versions = [fill_names(text, *names).split("\n") for text in template_versions(template)]
        raw = read_text(full)
        if raw is None:
            if full.exists() or path not in rules:   # 규칙에서 가리키는데 없는 파일만 새로 만듭니다.
                continue
            mine, merged, left = [], versions[0], []
        else:
            mine = raw.replace("\r\n", "\n").split("\n")
            origin = find_base(mine, versions)
            if origin is None:
                continue
            merged, left = merge(mine, *origin, versions[0])
        if merged == mine and not left:
            continue
        text = "\n".join(merged)
        if raw and "\r\n" in raw:
            text = text.replace("\n", "\r\n")
        found[path] = {
            "text": text, "new": raw is None, "changed": merged != mine, "left": left,
            "diff": [line for line in difflib.unified_diff(mine, merged, lineterm="", n=2)][2:],
            "token": hashlib.sha1(f"{raw}\0{text}".encode("utf-8")).hexdigest(),
        }
    return found


def replace_file(path: Path, text: str) -> None:
    """쓰다가 멈춰도 반쯤 적힌 파일이 남지 않게, 옆에 다 쓴 뒤 바꿉니다. 실행 권한은 그대로 둡니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    handle, draft = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(text.encode("utf-8"))
        os.chmod(draft, mode)
        os.replace(draft, path)
    except BaseException:
        os.unlink(draft)
        raise


def apply(repo_id: int, folder: Path, name: str, branch: str, tokens: Dict[str, str]) -> Tuple[List[str], str]:
    """보여 준 그대로(tokens: 경로 → token)일 때만 씁니다. (쓴 파일, 고치기 전 파일을 둔 폴더)를 돌려줍니다."""
    files = plan(folder, name, branch)
    if not tokens or any(path not in files or files[path]["token"] != token for path, token in tokens.items()):
        raise Outdated
    root = folder.resolve()
    wanted = [path for path in tokens if files[path]["changed"]]
    backup = config.BASE_DATA_DIR / "kit_backup" / str(int(repo_id)) / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    old = [path for path in wanted if not files[path]["new"]]
    for path in old:
        (backup / path).parent.mkdir(parents=True, exist_ok=True)
        (backup / path).write_bytes((root / path).read_bytes())
    for path in wanted:
        replace_file(root / path, files[path]["text"])
    return wanted, str(backup) if old else ""
