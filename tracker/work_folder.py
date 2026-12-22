"""맵의 단계와 문서를 내 작업 폴더에서 찾아 VS Code 로 여는 주소를 만듭니다. 파일을 읽기만 합니다."""

from __future__ import annotations

import ast
import re
import warnings
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from . import config, flow_js
from .flow_python import FUNCTION_NODES, has_main_guard


def same_repository(folder: Path, github_name: str) -> bool:
    """폴더의 git 원격이 이 GitHub 저장소인지"""
    try:
        text = (folder / ".git" / "config").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    names = re.findall(r"^\s*url\s*=\s*\S*github\.com[:/]([^\s/]+/[^\s/]+?)(?:\.git)?/?\s*$", text, re.M)
    return github_name.lower() in (n.lower() for n in names)


def suggest_folder(github_name: str) -> str:
    """이 앱이 있는 폴더 옆에서 같은 저장소를 받아 둔 폴더를 찾습니다. 없으면 빈 글."""
    if not github_name:
        return ""
    try:
        folders = sorted(p for p in config.APP_DIR.parent.iterdir() if (p / ".git").is_dir())
    except OSError:
        return ""
    return next((str(p) for p in folders if same_repository(p, github_name)), "")


def check_folder(raw: str) -> Path:
    """사람이 적은 폴더. 쓸 수 없으면 이유를 적은 ValueError."""
    folder = Path(raw.strip()).expanduser()
    if not folder.is_absolute():
        raise ValueError("폴더의 전체 경로를 적어 주세요. 예: ~/workspace/내저장소")
    if not folder.is_dir():
        raise ValueError(f"폴더를 찾지 못했습니다: {folder}")
    if not (folder / ".git").exists():
        raise ValueError(f"git 저장소의 맨 위 폴더가 아닙니다: {folder}")
    return folder.resolve()


def find_definition(tree: ast.Module, name: str, line: int) -> Optional[Any]:
    """'Camera.read' 같은 이름의 정의. 같은 이름이 여럿이면 원래 줄에 가까운 것."""
    found: List[Any] = []

    def walk(parent: Any, prefix: str) -> None:
        for node in ast.iter_child_nodes(parent):
            if isinstance(node, (*FUNCTION_NODES, ast.ClassDef)):
                if prefix + node.name == name:
                    found.append(node)
                walk(node, f"{prefix}{node.name}.")
            else:
                walk(node, prefix)

    walk(tree, "")
    return min(found, key=lambda n: abs(n.lineno - line)) if found else None


def find_line(text: str, name: str, line: int, code: str = "") -> Tuple[int, bool]:
    """(열 줄, 찾았는지). name 이 빈 글이면 파일의 실행 시작점. code 는 오류 로그에 적힌 그 줄의 코드입니다."""
    lines = text.splitlines()
    fallback = max(1, min(line, len(lines) or 1))
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return fallback, False
    first, last, start = 1, len(lines), fallback
    if name:
        node = find_definition(tree, name, line)
        if node is None:
            return fallback, False
        first, last, start = node.lineno, node.end_lineno, node.lineno
    elif not code:
        start = next((n.lineno for n in tree.body if isinstance(n, ast.If) and has_main_guard(ast.Module([n], []))), fallback)
    return pin(lines, first, last, start, line, code)


def find_js_line(folder: Path, path: str, name: str, line: int, code: str = "") -> Tuple[int, bool]:
    """자바스크립트 · 타입스크립트의 find_line."""
    lines = (folder / path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    fallback = max(1, min(line, len(lines) or 1))
    if not name:
        return pin(lines, 1, len(lines), fallback, line, code)
    try:
        found = [d for d in flow_js.list_definitions(folder, path) if d[0] == name] if not flow_js.missing() else []
    except OSError:
        found = []
    if not found:
        return fallback, False
    _, first, last = min(found, key=lambda d: abs(d[1] - line))
    return pin(lines, first, last, first, line, code)


def pin(lines: List[str], first: int, last: int, start: int, line: int, code: str) -> Tuple[int, bool]:
    """first ~ last 줄에서 code 와 같은 줄. code 가 없으면 start."""
    if code:
        same = [n for n in range(first, last + 1) if lines[n - 1].strip() == code.strip()]
        if same:
            return min(same, key=lambda n: abs(n - line)), True
        return start, False
    return start, True


def find_heading(text: str, name: str) -> int:
    """마크다운에서 제목이 name 인 줄. 없으면 0."""
    fenced = False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced and re.fullmatch(rf"#{{1,6}}\s+{re.escape(name)}\s*#*\s*", line):
            return number
    return 0


def locate(folder: Path, path: str, name: str, line: int, code: str = "") -> Dict[str, Any]:
    """그 함수나 문서의 제목을 VS Code 로 여는 주소. 작업 폴더에 파일이 없으면 FileNotFoundError."""
    root = folder.resolve()
    full = (root / path).resolve()
    if not full.is_relative_to(root) or not full.is_file():
        raise FileNotFoundError(path)
    at, found = max(1, line), True
    if full.suffix == ".py":
        at, found = find_line(full.read_text(encoding="utf-8-sig", errors="replace"), name, line, code)
    elif full.suffix in (*flow_js.EXTENSIONS, ".html"):
        at, found = find_js_line(root, full.relative_to(root).as_posix(), name, line, code)
    elif full.suffix == ".md" and name:
        heading = find_heading(full.read_text(encoding="utf-8-sig", errors="replace"), name)
        at, found = heading or at, bool(heading)
    return {"url": f"vscode://file{quote(full.as_posix())}:{at}", "line": at, "found": found}
