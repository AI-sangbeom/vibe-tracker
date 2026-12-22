"""이 앱을 새 릴리즈로 업데이트하고 서버를 다시 켭니다. 새 릴리즈가 있는지는 update_check.py 가 봅니다.

앱 폴더는 맨 마지막에 바꿉니다. 받기 · 패키지 설치 · 새 버전 켜 보기 가운데 하나라도 안 되면 지금 버전을 그대로 씁니다.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Any, List

from . import config
from .repo_sync import run_git
from .security import build_git_env, mask_secrets

RELEASE_URL = f"https://github.com/{config.APP_REPO}.git"
# 받은 릴리즈를 잠시 두는 곳. FETCH_HEAD 는 편집기가 뒤에서 fetch 하면 바뀝니다.
FETCHED_REF = "refs/vibe-tracker/update"
TRY_NEW_VERSION = "import vibe_tracker_app; from tracker import config; print(config.APP_VERSION)"


def read_requirements() -> str:
    try:
        return (config.APP_DIR / "requirements.txt").read_text(encoding="utf-8")
    except OSError:
        return ""


# 서버를 켤 때의 목록. 이 뒤에 직접 git pull 을 했더라도, 바뀐 패키지를 알 수 있습니다.
_requirements_at_start = read_requirements()
_lock = threading.Lock()

server: Any = None   # 실행 중인 uvicorn 서버. vibe_tracker_app.py 가 넣습니다. 없으면 다시 켤 수 없습니다.
restart_wanted = False


class UpdateRefused(Exception):
    """업데이트하지 않은 이유. 화면에 그대로 보입니다."""


def can_install() -> bool:
    """git clone 으로 받아 `python vibe_tracker_app.py` 로 켠 앱인지. ZIP 으로 받은 폴더는 다른 저장소 안에 있을 수도 있어 .git 을 직접 봅니다."""
    return server is not None and (config.APP_DIR / ".git").exists() and bool(shutil.which("git"))


def app_git(*args: str, fallback: str, timeout: int = 60) -> str:
    return run_git(build_git_env(""), "-c", "core.quotepath=false", "-C", str(config.APP_DIR), *args,
                   timeout=timeout, fallback=fallback).strip()


def has_ancestor(old: str, new: str) -> bool:
    return subprocess.run(["git", "-C", str(config.APP_DIR), "merge-base", "--is-ancestor", old, new], capture_output=True).returncode == 0


def last_line(text: str) -> str:
    lines = [line.strip() for line in mask_secrets(text).splitlines() if line.strip()]
    return lines[-1][:300] if lines else "-"


def run_python(args: List[str], folder: str, timeout: int) -> str:
    """이 앱을 켠 파이썬으로 돌립니다. 실패하면 마지막 줄을 이유로 예외를 냅니다."""
    try:
        done = subprocess.run([sys.executable, *args], cwd=folder, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{timeout}초 안에 끝나지 않았습니다") from None
    if done.returncode != 0:
        raise RuntimeError(last_line(done.stderr or done.stdout))
    return done.stdout


def fetch_release(tag: str) -> str:
    """릴리즈를 받아 켤 커밋을 돌려줍니다. 앱 폴더의 파일은 바꾸지 않습니다."""
    changed = app_git("status", "--porcelain", "--untracked-files=no", fallback="앱 폴더의 상태를 읽지 못했습니다")
    if changed:
        names = [line.split(maxsplit=1)[-1] for line in changed.splitlines()]
        listed = ", ".join(names[:3]) + (" …" if len(names) > 3 else "")
        raise UpdateRefused(f"앱 폴더에 직접 고친 파일이 있어 업데이트하지 않았습니다: {listed}")
    shallow = app_git("rev-parse", "--is-shallow-repository", fallback="앱 폴더의 상태를 읽지 못했습니다") == "true"
    try:
        app_git("fetch", "--no-tags", *(["--unshallow"] if shallow else []), RELEASE_URL, f"+refs/tags/{tag}:{FETCHED_REF}",
                timeout=180, fallback="git fetch 실패")
    except RuntimeError as exc:
        raise UpdateRefused(f"새 버전을 받지 못했습니다: {exc}") from None
    release = app_git("rev-parse", f"{FETCHED_REF}^{{commit}}", fallback="git rev-parse 실패")
    if has_ancestor(release, "HEAD"):   # 직접 git pull 을 하고 다시 켜지 않은 경우
        return app_git("rev-parse", "HEAD", fallback="git rev-parse 실패")
    if not has_ancestor("HEAD", release):
        raise UpdateRefused("앱 폴더에 릴리즈에 없는 커밋이 있어 업데이트하지 않았습니다. 터미널에서 git 으로 직접 합쳐 주세요.")
    return release


def prepare(commit: str) -> None:
    """임시 폴더에 풀어, 필요한 패키지를 설치하고 새 버전이 이 PC 에서 켜지는지 봅니다."""
    with tempfile.TemporaryDirectory() as tmp:
        packed, folder = Path(tmp) / "app.zip", Path(tmp) / "app"
        app_git("archive", "--format=zip", "-o", str(packed), commit, fallback="git archive 실패")
        with zipfile.ZipFile(packed) as z:
            z.extractall(folder)
        wanted = folder / "requirements.txt"
        if wanted.is_file() and wanted.read_text(encoding="utf-8") != _requirements_at_start:
            try:
                run_python(["-m", "pip", "install", "--disable-pip-version-check", "-r", str(wanted)], str(folder), timeout=600)
            except RuntimeError as exc:
                raise UpdateRefused(f"필요한 패키지를 설치하지 못해 업데이트하지 않았습니다: {exc}") from None
        try:
            run_python(["-c", TRY_NEW_VERSION], str(folder), timeout=60)
        except RuntimeError as exc:
            raise UpdateRefused(f"새 버전이 이 PC에서 켜지지 않아 업데이트하지 않았습니다: {exc}") from None


def install(tag: str) -> None:
    """앱 폴더를 새 릴리즈로 바꿉니다. 내 커밋이나 고친 파일을 덮어쓰지 않도록 앞으로 감기만 합니다."""
    if not _lock.acquire(blocking=False):
        raise UpdateRefused("이미 업데이트하는 중입니다.")
    try:
        commit = fetch_release(tag)
        prepare(commit)
        app_git("merge", "--ff-only", commit, fallback="git merge 실패")
    except RuntimeError as exc:
        raise UpdateRefused(f"업데이트하지 못했습니다: {exc}") from None
    finally:
        _lock.release()


# ── 다시 켜기 ────────────────────────────────────────────────────────────────

def request_restart() -> None:
    """서버를 끝냅니다. 하던 요청과 동기화가 끝난 뒤 vibe_tracker_app.py 가 restart() 를 부릅니다."""
    global restart_wanted
    restart_wanted = True
    server.should_exit = True


def restart() -> None:
    """처음 켤 때와 같은 명령(--port · --pw 등)으로 다시 켭니다. 돌아오지 않습니다."""
    command = [sys.executable, *getattr(sys, "orig_argv", [sys.executable, *sys.argv])[1:]]
    sys.stdout.flush()
    sys.stderr.flush()
    if os.name == "nt":   # Windows 의 execv 는 터미널을 먼저 돌려줘 Ctrl+C 가 듣지 않습니다.
        sys.exit(subprocess.call(command))
    os.execv(sys.executable, command)
