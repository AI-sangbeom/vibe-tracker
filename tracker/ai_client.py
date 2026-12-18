"""AI(Gemini · OpenAI · Claude) 호출. 키와 응답 본문은 오류 메시지에 넣지 않습니다."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, List, Tuple

from .database import get_ai_config

# 모델은 1년쯤이면 종료됩니다. 'HTTP 404, 모델을 찾을 수 없습니다' 가 나오면 환경 변수로 새 이름을 주거나 여기를 고칩니다.
#   https://ai.google.dev/gemini-api/docs/deprecations · https://developers.openai.com/api/docs/deprecations
#   https://platform.claude.com/docs/en/about-claude/model-deprecations
GEMINI_MODEL = os.getenv("VIBE_GEMINI_MODEL", "").strip() or "gemini-3.8-flash"
OPENAI_MODEL = os.getenv("VIBE_OPENAI_MODEL", "").strip() or "gpt-6-luna"
CLAUDE_MODEL = os.getenv("VIBE_CLAUDE_MODEL", "").strip() or "claude-opus-5-5"
# 설정이 '자동'이면 키가 있는 것을 이 순서로 부릅니다.
PROVIDER_NAMES = {"gemini": "Gemini", "openai": "OpenAI", "claude": "Claude"}

HTTP_HINTS = {
    400: "키나 요청을 확인해 주세요", 401: "키를 확인해 주세요", 403: "키를 확인해 주세요",
    404: "모델을 찾을 수 없습니다", 429: "사용 한도를 넘었습니다",
}


class AiError(Exception):
    """AI 호출 실패. 메시지를 화면에 그대로 보여 줄 수 있습니다."""


def http_error(code: int) -> AiError:
    return AiError(f"HTTP {code}" + (f", {HTTP_HINTS[code]}" if code in HTTP_HINTS else ""))


def post_json(url: str, body: Dict[str, Any], headers: Dict[str, str], timeout: int) -> Dict[str, Any]:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise http_error(exc.code) from None
    except TimeoutError:
        raise AiError("응답 시간이 지났습니다") from None
    except (OSError, ValueError) as exc:
        if isinstance(getattr(exc, "reason", None), TimeoutError):
            raise AiError("응답 시간이 지났습니다") from None
        raise AiError("연결하지 못했습니다") from None


def call_gemini(prompt: str, api_key: str, system: str, as_json: bool, timeout: int) -> str:
    # 키는 주소(?key=)가 아니라 헤더로 보냅니다 — 주소는 프록시 기록이나 오류 메시지에 남기 쉽습니다.
    body: Dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
    }
    if as_json:
        body["generationConfig"] = {"responseMimeType": "application/json"}
    data = post_json(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
        body, {"x-goog-api-key": api_key}, timeout,
    )
    parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()


def call_openai(prompt: str, api_key: str, system: str, as_json: bool, timeout: int) -> str:
    body: Dict[str, Any] = {
        "model": OPENAI_MODEL,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
    }
    if as_json:
        body["response_format"] = {"type": "json_object"}
    data = post_json(
        "https://api.openai.com/v1/chat/completions", body, {"Authorization": f"Bearer {api_key}"}, timeout,
    )
    return (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()


def call_claude(prompt: str, api_key: str, system: str, as_json: bool, timeout: int) -> str:
    # as_json 은 쓰지 않습니다. Claude 의 JSON 모드는 스키마가 있어야 하고, 프롬프트가 이미 JSON 만 달라고 합니다.
    try:
        import anthropic  # 이 패키지가 없어도 다른 AI 와 나머지 기능은 돌아가게 여기서 부릅니다.
    except ImportError:
        raise AiError("anthropic 패키지가 없습니다. Python 3.10 이상에서 pip install -r requirements.txt 를 실행해 주세요") from None
    try:
        with anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=1) as client:
            # 안전 분류기가 요청을 거절하면 Anthropic 이 권하는 다른 Claude 모델로 서버에서 다시 답하게 합니다 (fallbacks).
            with client.beta.messages.stream(
                model=CLAUDE_MODEL, max_tokens=64000, system=system, messages=[{"role": "user", "content": prompt}],
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            ) as stream:
                message = stream.get_final_message()
    except anthropic.APITimeoutError:
        raise AiError("응답 시간이 지났습니다") from None
    except anthropic.APIStatusError as exc:
        # 답을 받는 도중에 난 오류는 상태 코드가 200 입니다.
        raise (http_error(exc.status_code) if exc.status_code >= 400 else AiError("답을 받는 중 끊겼습니다")) from None
    except (anthropic.AnthropicError, ValueError):
        raise AiError("연결하지 못했습니다") from None
    if message.stop_reason == "refusal":
        raise AiError("안전 정책에 따라 답하지 않았습니다")
    if message.stop_reason == "max_tokens":
        raise AiError("답이 너무 길어 중간에 잘렸습니다")
    return "".join(block.text for block in message.content if block.type == "text").strip()


def usable_providers() -> List[Tuple[str, str]]:
    """키가 있는 AI 를 부를 순서대로: [(이름, 키)]"""
    cfg = get_ai_config()
    order = [cfg["provider"]] if cfg["provider"] in PROVIDER_NAMES else list(PROVIDER_NAMES)
    return [(p, cfg[f"{p}_api_key"]) for p in order if cfg[f"{p}_api_key"]]


def ask_ai(prompt: str, system: str, as_json: bool = False, timeout: int = 60) -> Tuple[str, str]:
    """키가 있는 AI 에 차례로 묻고 (이름, 답)을 돌려줍니다. 키가 없으면 ("", ""), 모두 실패하면 AiError."""
    calls = {"gemini": call_gemini, "openai": call_openai, "claude": call_claude}
    failures: List[str] = []
    for provider, api_key in usable_providers():
        try:
            text = calls[provider](prompt, api_key, system, as_json, timeout)
        except AiError as exc:
            failures.append(f"{PROVIDER_NAMES[provider]} 호출 실패({exc})")
            continue
        if text:
            return provider, text
        failures.append(f"{PROVIDER_NAMES[provider]} 응답이 비어 있음")
    if failures:
        raise AiError(" · ".join(failures))
    return "", ""
