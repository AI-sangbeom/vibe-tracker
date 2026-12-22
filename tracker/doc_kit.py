"""naviEYE 와 같은 문서 묶음: 기능 문서(docs/features), 이슈 안내(docs/issues.md), 작업 규칙(AGENTS.md), 이슈 도구.
이슈 자체는 GitHub Issues 에 적습니다.

kit/ 의 틀에 저장소 이름 · 브랜치를 넣어 만듭니다. 요약표는 묶음에 들어가는 tools/docs/issues.py 로 채우므로,
저장소에서 `python tools/docs/issues.py index` 를 돌려도 그대로입니다.
"""

from __future__ import annotations

import importlib.util
import io
import os
import re
import shutil
import sys
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

KIT_DIR = Path(__file__).resolve().parent / "kit"
TOOL_PATH = "tools/docs/issues.py"
FEATURES_PATH = "docs/features"
# 저장소에 이미 있으면 건드리지 않고 뒤에 이어 붙일 파일 → 이미 들어 있다고 볼 글
APPENDED = {"AGENTS.md": "docs/issues", "CLAUDE.md": "@AGENTS.md"}

_tool_lock = threading.Lock()


# ── 기능 문서 ────────────────────────────────────────────────────────────────

def bullets(lines: List[str]) -> str:
    return "\n".join(f"- {line}" for line in lines)


def doc_link(path: str) -> str:
    return f"[{path.split('/')[-1]}]({os.path.relpath(path, FEATURES_PATH)})"


def render_feature(feat: Dict[str, Any]) -> str:
    parts = [f"## {feat['name']}"]
    if feat["summary"]:
        parts.append(f"> {feat['summary']}")
    parts.append("\n".join([
        f"- **분류**: {feat['kind'] or '-'}",
        f"- **사용 여부**: {feat['usage'] or '사용 중'}",
        f"- **기본값**: {feat['default'] or '-'}",
    ]))
    for title, key in (("개요", "overview"), ("동작", "behavior"), ("설정", "settings"), ("확인", "checks"), ("알아 둘 점", "notes")):
        if feat[key]:
            parts.append(f"### {title}\n\n{bullets(feat[key])}")
    related = []
    if feat["files"]:
        related.append(", ".join(f"`{p}`" for p in feat["files"]))
    if feat["docs"]:
        related.append(", ".join(map(doc_link, feat["docs"])))
    if related:
        parts.append(f"### 관련 코드 · 문서\n\n{bullets(related)}")
    return "\n\n".join(parts)


def render_category(cat: Dict[str, Any], branch: str) -> str:
    intro = (cat["topics"] or ", ".join(f["name"] for f in cat["features"])).rstrip(". ")
    head = f"""# {cat['name']}

{intro}. 기능마다 무엇을 하는지, 기본값, 설정 키, 확인 방법, 관련 코드를 정리했습니다 ({branch} 기준).

[← 기능 문서 목차](README.md)

| 기능 | 분류 | 사용 여부 | 기본값 |
|---|---|---|---|"""
    return "\n\n".join([head, *map(render_feature, cat["features"])]) + "\n"


def render_features_readme(repo: str, branch: str, categories: List[Dict[str, Any]], has_readme: bool) -> str:
    usage = "\n사용법은 저장소 [README](../../README.md)를 보세요." if has_readme else ""
    rows = "".join(
        f"\n| [{c['name']}]({c['slug']}.md) | {(c['topics'] or ', '.join(f['name'] for f in c['features'])).replace('|', '/')} | 0 |"
        for c in categories
    )
    return f"""# 기능 문서

{repo}({branch})의 기능을 분야별로 정리한 문서입니다. 기능마다 하는 일, 기본값, 설정 키, 확인 방법, 관련 코드를 적었습니다.{usage}

| 분야 | 다루는 기능 | 기능 수 |
|---|---|---|{rows}

## 읽는 법

- **이슈**: 이 문서에는 적지 않습니다 — [이슈 기록](../issues.md)을 보세요
- **사용 여부**: 기본 실행에서 쓰이는지, 켜려면 무엇이 필요한지
- **기본값**: 저장소 설정 파일 · 코드의 기본값
- 동작 · 기본값 · 설정 키가 바뀌면 해당 절을 같이 고칩니다. 새 기능은 분야 파일에 `## 기능 이름` 절을 추가합니다.
- 각 기능의 **관련 코드 · 문서**에 적힌 경로는 저장소 루트 기준입니다.
- 이 표의 '기능 수' 칸은 `python {TOOL_PATH} index`가 채웁니다. 새 분야 파일을 만들면 이 표에 한 줄 추가합니다.
"""


# ── 묶음 만들기 ──────────────────────────────────────────────────────────────

def kit_names(name: str, branch: str) -> Tuple[str, str]:
    """틀에 넣을 저장소 이름과 브랜치"""
    repo = re.sub(r"[^\w.-]", "-", name.split("/")[-1]) or "repo"
    return repo, branch if re.fullmatch(r"[\w./-]+", branch or "") else "main"


def fill_names(text: str, repo: str, branch: str) -> str:
    return text.replace("{{REPO}}", repo).replace("{{BRANCH}}", branch)


def fill_template(name: str, repo: str, branch: str) -> str:
    return fill_names((KIT_DIR / name).read_text(encoding="utf-8"), repo, branch)


def run_index(root: Path) -> None:
    """묶음의 도구로 요약표를 채웁니다. 도구가 git 으로 찾은 폴더가 아니라 root 만 고치게 경로를 바꿔 줍니다."""
    spec = importlib.util.spec_from_file_location("vibe_kit_issues", root / TOOL_PATH)
    tool = importlib.util.module_from_spec(spec)
    with _tool_lock:
        sys.modules[spec.name] = tool   # dataclass 가 모듈을 이름으로 찾습니다.
        try:
            spec.loader.exec_module(tool)
            tool.ROOT = root
            tool.ISSUES_DIR = root / "docs" / "issues"
            tool.FEATURES_DIR = root / FEATURES_PATH
            outputs, errors = tool.build()
        finally:
            sys.modules.pop(spec.name, None)
    if errors:
        raise ValueError(f"문서 형식 오류: {errors[0]}")
    for path, text in outputs.items():
        path.write_text(text, encoding="utf-8")


def build_kit(root: Path, name: str, branch: str, categories: List[Dict[str, Any]], has_readme: bool) -> None:
    """root(빈 폴더)에 묶음을 만듭니다. categories 가 비면 기능 문서는 목차만 있습니다."""
    repo, branch = kit_names(name, branch)
    files = {
        f"{FEATURES_PATH}/README.md": render_features_readme(repo, branch, categories, has_readme),
        "docs/issues.md": fill_template("issues.md", repo, branch),
        TOOL_PATH: fill_template("issues.py", repo, branch),
        ".github/workflows/issues-github.yml": fill_template("issues-github.yml", repo, branch),
        "AGENTS.md": fill_template("AGENTS.md", repo, branch),
        "CLAUDE.md": "@AGENTS.md\n",
        **{f"{FEATURES_PATH}/{c['slug']}.md": render_category(c, branch) for c in categories},
    }
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    run_index(root)


def save_kit(target: Path, **kit: Any) -> None:
    """새 폴더에 모두 만든 뒤 바꿔치기해, 도중에 실패해도 전에 만든 초안이 남게 합니다."""
    draft = target.with_name(f"{target.name}.new")
    shutil.rmtree(draft, ignore_errors=True)
    draft.mkdir(parents=True)
    build_kit(draft, **kit)
    shutil.rmtree(target, ignore_errors=True)
    draft.rename(target)


def zip_kit(root: Path, repo_dir: Path) -> bytes:
    """저장소 맨 위에서 풀 압축 파일. 저장소에 이미 있는 파일은 덮어쓰지 않게 빼고, 작업 규칙은 원래 글 뒤에 이어 붙입니다."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
            name = path.relative_to(root).as_posix()
            text = path.read_text(encoding="utf-8")
            existing = repo_dir / name
            if existing.is_symlink() or existing.exists():
                if name not in APPENDED or existing.is_symlink() or not existing.is_file():
                    continue
                try:
                    original = existing.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue
                if APPENDED[name] in original:
                    continue
                text = f"{original.rstrip()}\n\n{text}"
            archive.writestr(name, text)
    return buffer.getvalue()


def zip_starter(name: str, branch: str, repo_dir: Path) -> bytes:
    """기능 문서를 직접 쓸 때 쓰는 기본 파일."""
    with tempfile.TemporaryDirectory() as tmp:
        build_kit(Path(tmp), name, branch, [], (repo_dir / "README.md").is_file())
        return zip_kit(Path(tmp), repo_dir)
