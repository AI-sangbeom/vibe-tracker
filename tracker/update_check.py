"""새 릴리즈가 나왔는지 확인합니다. 받아서 설치하는 일은 app_update.py 가 합니다."""

from __future__ import annotations

import re
import threading
import time
from datetime import date
from typing import Dict, Optional, Tuple

from fastapi import HTTPException

from . import config
from .github_client import github_get

# GitHub 에는 앱을 켰을 때 한 번, 그 뒤로는 날짜가 바뀌면 한 번만 묻습니다. 읽지 못했으면 이만큼(초) 지나 다시 묻습니다.
RETRY_SECONDS = 600

_lock = threading.Lock()
_latest_tag = ""
_notes: Dict[str, str] = {}   # 태그 → 바뀐 점
_read_on: Optional[date] = None   # 마지막으로 읽은 날
_ask_after = 0.0


def version_numbers(tag: str) -> Tuple[int, ...]:
    """'v1.2.0' → (1, 2, 0). 그런 모양이 아니면 빈 값이라 어떤 버전보다도 낮습니다."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", tag)
    return tuple(int(n) for n in m.groups()) if m else ()


def read_latest_tag() -> str:
    global _latest_tag, _read_on, _ask_after
    with _lock:
        today = date.today()
        if _read_on != today and time.monotonic() >= _ask_after:
            try:
                # 공개 저장소라 토큰 없이 읽습니다. 초안과 시험판(pre-release)은 나오지 않습니다.
                _latest_tag = str(github_get(f"/repos/{config.APP_REPO}/releases/latest", "")["tag_name"])
                _read_on = today
            except (HTTPException, KeyError, TypeError):   # 인터넷이 안 되는 곳에서도 앱은 그대로 씁니다.
                _ask_after = time.monotonic() + RETRY_SECONDS
        return _latest_tag


def announce() -> None:
    """앱을 켰을 때 결과를 터미널(기록)에 한 줄로 적습니다. vibetracker.sh 가 'Update check:' 로 찾아 읽습니다."""
    found = find_update()
    if found["latest"]:
        text = f"{found['latest']} is available (you have {found['current']})"
    else:
        text = f"up to date ({found['current']})" if _read_on else "could not reach GitHub"
    print(f"Update check: {text}", flush=True)


def read_notes(tag: str) -> str:
    """릴리즈 태그에 적은 바뀐 점 (한국어). 업데이트 창을 열 때만 읽습니다."""
    if tag not in _notes:
        try:
            found = github_get(f"/repos/{config.APP_REPO}/git/ref/tags/{tag}", "")["object"]
            if found["type"] != "tag":   # 글이 없는 태그
                return ""
            _notes[tag] = str(github_get(f"/repos/{config.APP_REPO}/git/tags/{found['sha']}", "")["message"]).strip()
        except (HTTPException, KeyError, TypeError):   # 바뀐 점을 못 읽어도 업데이트는 할 수 있습니다.
            return ""
    return _notes[tag]


def find_update() -> Dict[str, str]:
    """지금 버전과, 더 새로운 릴리즈가 있으면 그 이름과 주소 (없으면 빈 글)."""
    tag = read_latest_tag()
    newer = version_numbers(tag) > version_numbers(config.APP_VERSION)
    return {
        "current": config.APP_VERSION,
        "latest": tag if newer else "",
        "url": f"https://github.com/{config.APP_REPO}/releases/tag/{tag}" if newer else "",
    }
