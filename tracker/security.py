"""비밀번호 확인, 토큰 가리기, git 인증, 클론 폴더 지우기."""

from __future__ import annotations

import base64
import logging
import os
import re
import secrets
import shutil
import sqlite3
from pathlib import Path
from typing import Any, Dict, Set, Tuple
from urllib.parse import quote, urlsplit, urlunsplit

from fastapi import Request, Response

from . import config
from .database import get_db

logger = logging.getLogger("uvicorn.error")

# ── 토큰 가리기 ──────────────────────────────────────────────────────────────

SECRET_PATTERNS = [
    (re.compile(r"(?<=://)[^/\s@'\"]+@"), "***@"),                                       # https://토큰@github.com
    (re.compile(r"\b(?:gh[pousr]_|github_pat_)\w{10,}"), "***"),                         # GitHub
    (re.compile(r"\bsk-[\w-]{10,}"), "***"),                                             # OpenAI · Claude
    (re.compile(r"\bAIza[\w-]{10,}"), "***"),                                            # Google
    (re.compile(r"\b(Bearer|Basic)\s+[\w.~+/-]{8,}=*", re.I), r"\1 ***"),
    (re.compile(r"([?&](?:key|token|access_token|api_key)=)[^&\s'\"]+", re.I), r"\1***"),
]


def known_secrets() -> Set[str]:
    """저장해 둔 토큰 · 키. 모양이 특별하지 않은 토큰도 값으로 찾아 가리려고 씁니다."""
    values = {config.ENV_GITHUB_TOKEN, config.ENV_GEMINI_API_KEY, config.ENV_OPENAI_API_KEY, config.ENV_CLAUDE_API_KEY}
    try:
        with get_db() as conn:
            values.update(r[0] or "" for r in conn.execute("SELECT github_token FROM repositories"))
            for row in conn.execute("SELECT gemini_api_key, openai_api_key, claude_api_key FROM app_settings"):
                values.update(v or "" for v in row)
    except sqlite3.Error:
        pass  # 표를 만들기 전이면 환경 변수와 모양만으로 가립니다.
    return {v.strip() for v in values if len(v.strip()) >= 6}


def mask_secrets(text: Any, *extra: str) -> str:
    """화면 · 로그 · DB 에 남길 글에서 토큰과 키를 *** 로 바꿉니다. 글을 자르기 전에 불러야 합니다."""
    masked = str(text or "")
    for value in sorted(known_secrets() | {e.strip() for e in extra if e and e.strip()}, key=len, reverse=True):
        basic = base64.b64encode(f"x-access-token:{value}".encode()).decode()
        for form in (value, quote(value, safe=""), basic):
            masked = masked.replace(form, "***")
    for pattern, repl in SECRET_PATTERNS:
        masked = pattern.sub(repl, masked)
    return masked


class SecretMaskingFilter(logging.Filter):
    """서버 로그(접속 기록 · 예외 내용)에서 토큰과 키를 가립니다."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = mask_secrets(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(mask_secrets(a) if isinstance(a, str) else a for a in record.args)
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = mask_secrets(record.exc_text)
        return True


def install_log_masking() -> None:
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        for handler in logging.getLogger(name).handlers:
            if not any(isinstance(f, SecretMaskingFilter) for f in handler.filters):
                handler.addFilter(SecretMaskingFilter())


# ── git 인증 ─────────────────────────────────────────────────────────────────

def split_url_credentials(git_url: str) -> Tuple[str, str]:
    """`https://토큰@github.com/…` → (토큰 없는 주소, 토큰). GitHub 이 아닌 곳은 주소를 그대로 둡니다."""
    parts = urlsplit(git_url)
    if parts.scheme != "https" or parts.hostname != "github.com" or "@" not in parts.netloc:
        return git_url, ""
    userinfo = parts.netloc.rpartition("@")[0]
    user, _, password = userinfo.partition(":")
    return urlunsplit(parts._replace(netloc="github.com")), password or user


def build_git_env(git_url: str, token: str = "") -> Dict[str, str]:
    """git 에 넘길 환경 변수. 토큰은 헤더로만 보냅니다.

    주소에 넣으면 클론의 .git/config, 프로세스 목록(ps), 오류 메시지에 남습니다.
    """
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    token = (token or config.ENV_GITHUB_TOKEN or "").strip()
    if token and git_url.startswith("https://github.com/"):
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env.update({
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        })
    return env


# ── 클론 폴더 지우기 ─────────────────────────────────────────────────────────

def is_managed_clone(local_path: str, is_local_source: bool) -> bool:
    """이 앱이 REPOS_DIR 바로 아래에 받아 둔 클론인지. 아니면 절대 지우지 않습니다."""
    if is_local_source or not local_path:
        return False
    path = Path(local_path)
    if path.is_symlink():
        return False
    return path.resolve().parent == config.REPOS_DIR.resolve()


def remove_managed_clone(local_path: str, is_local_source: bool) -> bool:
    if not is_managed_clone(local_path, is_local_source):
        return False
    with get_db() as conn:
        paths = [r[0] for r in conn.execute("SELECT local_path FROM repositories")]
    target = Path(local_path).resolve()
    if any(Path(p).resolve() == target for p in paths):
        return False  # 같은 폴더를 쓰는 다른 저장소가 있습니다.
    if not target.is_dir():
        return False
    try:
        shutil.rmtree(target)
    except OSError as exc:
        logger.warning("클론 폴더를 지우지 못했습니다: %s", mask_secrets(exc))
        return False
    return True


# ── 다른 PC 에서 접속할 때의 비밀번호 ────────────────────────────────────────

def get_access_password() -> str:
    """다른 PC 에서 접속할 때 묻는 비밀번호. --pw 가 환경 변수보다 먼저이고, 둘 다 없으면 빈 글(묻지 않음)입니다."""
    return config.CHOSEN_PASSWORD or os.getenv("VIBE_TRACKER_PASSWORD", "").strip()


def is_this_pc(request: Request) -> bool:
    return bool(request.client) and request.client.host in ("127.0.0.1", "::1")


def is_own_page(request: Request) -> bool:
    """이 PC 에서 이 앱의 화면이 보낸 요청인지. 같은 브라우저에 열린 다른 사이트가 몰래 보낸 것을 거릅니다."""
    if not is_this_pc(request) or request.url.hostname not in ("localhost", "127.0.0.1", "::1"):
        return False
    origin = request.headers.get("origin")
    return origin is None or origin == f"{request.url.scheme}://{request.url.netloc}"


async def require_password_from_other_pcs(request: Request, call_next):
    """비밀번호를 정해 두었으면, 이 PC 가 아닌 곳에서 올 때 묻습니다."""
    password = get_access_password()
    if not password or is_this_pc(request):
        return await call_next(request)
    scheme, _, encoded = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "basic":
        try:
            given = base64.b64decode(encoded).partition(b":")[2]
        except ValueError:
            given = b""
        if secrets.compare_digest(given, password.encode("utf-8")):
            return await call_next(request)
    return Response(
        "비밀번호가 필요합니다. / Password required.",
        status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="Vibe Tracker", charset="UTF-8"'},
        media_type="text/plain; charset=utf-8",
    )
