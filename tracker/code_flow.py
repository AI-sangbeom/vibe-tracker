"""저장소의 코드를 읽어 실행 흐름(진입점 → 부르는 순서대로 이어지는 단계)을 만듭니다 — 워크플로 맵용.

읽을 파일을 골라 언어마다의 읽개에 맡기고 결과를 하나로 합칩니다. 코드를 실행하지 않고 읽기만 하며, AI 도 쓰지 않습니다.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

from . import flow_js, flow_python
from .git_analyzer import git_output

# 화면에 적는 언어 이름 → 읽는 모듈: PATTERNS(git 경로 무늬) · TEST_PATH(뺄 시험 파일) · SETTINGS(파일을 찾는 데 쓰는 설정 파일)
# · missing()(모자란 패키지) · build(저장소, 파일들, 앞의 언어까지 합친 흐름)
# 화면의 요청을 서버의 함수에 잇도록, 서버에 주로 쓰는 언어를 앞에 둡니다.
READERS = {"Python": flow_python, "JavaScript · TypeScript": flow_js}

MAX_FILE_BYTES = 600_000
SKIPPED_FOLDERS = {"node_modules", "vendor", "thirdparty", "third_party", "dist", "build", "site-packages", "migrations"}


def list_files(repo_dir: Path, reader: Any) -> List[str]:
    """git 이 추적하는 그 언어의 파일. 시험 · 남의 코드 폴더와 저장소 밖을 가리키는 링크는 뺍니다."""
    root = repo_dir.resolve()
    found = []
    for path in git_output(repo_dir, "ls-files", "-z", "--", *reader.PATTERNS).split("\0"):
        if not path or reader.TEST_PATH.search(path) or SKIPPED_FOLDERS.intersection(path.split("/")[:-1]):
            continue
        full = repo_dir / path
        if full.is_file() and not full.is_symlink() and full.resolve().is_relative_to(root) and full.stat().st_size <= MAX_FILE_BYTES:
            found.append(path)
    return found


def build_flow(repo_dir: Path) -> Dict[str, Any]:
    """{entries, nodes, functions, failed_files, languages: {언어: 읽은 파일 수}, missing: {언어: 읽는 데 모자란 패키지},
    loose: {파일: 어느 진입점에서도 이어지지 않은 함수},
    unlisted: 맵에 없는 파이썬 함수들 (flow_python.list_unlisted)}"""
    return merge(repo_dir, {name: list_files(repo_dir, reader) for name, reader in READERS.items()})


def merge(repo_dir: Path, files: Dict[str, List[str]]) -> Dict[str, Any]:
    flow: Dict[str, Any] = {"entries": [], "nodes": {}, "functions": {}, "failed_files": [], "languages": {}, "missing": {}, "loose": {}}
    for name, paths in files.items():
        if not paths:
            continue
        package = READERS[name].missing()
        if package:
            flow["missing"][name] = package
            continue
        part = READERS[name].build(repo_dir, paths, flow)
        if part["file_count"]:
            flow["languages"][name] = part["file_count"]
        flow["entries"] += part["entries"]
        flow["failed_files"] += part["failed_files"]
        flow["nodes"].update(part["nodes"])          # id 가 파일 경로로 시작해 언어끼리 겹치지 않습니다.
        flow["functions"].update(part["functions"])
        flow["loose"].update(part["loose"])
        if "unlisted" in part:
            flow["unlisted"] = part["unlisted"]
    flow["entries"].sort(key=lambda e: -e["reach"])
    return flow


# ── 다시 쓰기 ────────────────────────────────────────────────────────────────

_cache: Dict[int, Tuple[Any, Dict[str, Any]]] = {}
_locks: Dict[int, threading.Lock] = defaultdict(threading.Lock)


def get_flow(repo_id: int, repo_dir: Path) -> Dict[str, Any]:
    """파일이 그대로면 앞에서 분석한 것을 씁니다. 로컬 폴더는 커밋하지 않고 고칠 수도 있어 HEAD 대신 파일의 수정 시각을 봅니다."""
    with _locks[repo_id]:
        files = {name: list_files(repo_dir, reader) for name, reader in READERS.items()}
        settings = git_output(repo_dir, "ls-files", "-z", "--", *(p for r in READERS.values() for p in r.SETTINGS)).split("\0")
        watched = [p for paths in [*files.values(), settings] for p in paths if p and (repo_dir / p).is_file()]
        stamps = [(p, s.st_mtime_ns, s.st_size) for p in watched for s in [(repo_dir / p).stat()]]
        key = (str(repo_dir), stamps)
        cached = _cache.get(repo_id)
        if cached is None or cached[0] != key:
            cached = _cache[repo_id] = (key, merge(repo_dir, files))
        return cached[1]


def forget_flow(repo_id: int) -> None:
    _cache.pop(repo_id, None)
