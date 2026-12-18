"""AI(Gemini · OpenAI) 호출. 키와 응답 본문은 오류 메시지에 넣지 않습니다."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, List, Tuple

from .database import get_ai_config

# 모델은 1년쯤이면 종료됩니다. 'HTTP 404, 모델을 찾을 수 없습니다' 가 나오면 환경 변수로 새 이름을 주거나 여기를 고칩니다.
#   https://ai.google.dev/gemini-api/docs/deprecations · https://developers.openai.com/api/docs/deprecations
GEMINI_MODEL = os.getenv("VIBE_GEMINI_MODEL", "").strip() or "gemini-3.8-flash"
OPENAI_MODEL = os.getenv("VIBE_OPENAI_MODEL", "").strip() or "gpt-6-luna"
PROVIDER_NAMES = {"gemini": "Gemini", "openai": "OpenAI"}

HTTP_HINTS = {
    400: "키나 요청을 확인해 주세요", 401: "키를 확인해 주세요", 403: "키를 확인해 주세요",
    404: "모델을 찾을 수 없습니다", 429: "사용 한도를 넘었습니다",
}


class AiError(Exception):
    """AI 호출 실패. 메시지를 화면에 그대로 보여 줄 수 있습니다."""


def post_json(url: str, body: Dict[str, Any], headers: Dict[str, str], timeout: int) -> Dict[str, Any]:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise AiError(f"HTTP {exc.code}" + (f", {HTTP_HINTS[exc.code]}" if exc.code in HTTP_HINTS else "")) from None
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


def usable_providers() -> List[Tuple[str, str]]:
    """키가 있는 AI 를 부를 순서대로: [(이름, 키)]"""
    cfg = get_ai_config()
    order = [cfg["provider"]] if cfg["provider"] in PROVIDER_NAMES else list(PROVIDER_NAMES)
    return [(p, cfg[f"{p}_api_key"]) for p in order if cfg[f"{p}_api_key"]]


def ask_ai(prompt: str, system: str, as_json: bool = False, timeout: int = 60) -> Tuple[str, str]:
    """키가 있는 AI 에 차례로 묻고 (이름, 답)을 돌려줍니다. 키가 없으면 ("", ""), 모두 실패하면 AiError."""
    calls = {"gemini": call_gemini, "openai": call_openai}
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
