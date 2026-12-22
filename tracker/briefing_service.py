"""AI 브리핑 만들기 · 나누기."""

from __future__ import annotations

import re
from typing import Any, Dict

from .ai_client import AiError, ask_ai

# lang 이 en 일 때 질문 끝에 덧붙입니다. [WHY] 같은 표시는 같으므로 나누는 방법은 그대로입니다.
IN_ENGLISH = "\n\n중요: 위의 언어 지시 대신, 브리핑을 쉬운 영어로 작성하세요. [WHY] 같은 표시 옆에 제목을 되풀이하지 마세요."

TUTOR = "당신은 바이브 코딩 개발자가 코드 변경의 원인과 트레이드오프를 쉽게 이해하도록 돕는 기술 튜터입니다."

# 브리핑의 [표시] → 응답 키. 이해 정리 화면의 칸 이름과 같습니다.
SECTION_KEYS = {"WHY": "why_summary", "HOW": "how_summary", "TRADEOFF": "tradeoff_summary", "QUIZ": "quiz_question"}
# 모델이 표시 옆에 되풀이해 적는 제목 (프롬프트에서 준 이름)
SECTION_LABELS = {
    "WHY": r"근본\s*원인",
    "HOW": r"해결\s*과정",
    "TRADEOFF": r"트레이드\s*오프(?:\s*(?:및|/|&)\s*주의\s*사항)?",
    "QUIZ": r"(?:개발자가\s*)?(?:직접\s*)?확인(?:해\s*답해야\s*할)?\s*질문(?:\s*1개)?",
}
MARKER_PATTERN = re.compile(
    r"^[ \t]*(?:[#>*_-]+[ \t]*|\d+[.)][ \t]*)*\[\s*(WHY|HOW|TRADE[-_ ]?OFF|QUIZ)\s*\][*_]*[ \t]*", re.I | re.M
)


def parse_briefing(text: str) -> Dict[str, str]:
    """`[WHY] … [HOW] … [TRADEOFF] … [QUIZ] …` 로 온 글을 칸별로 나눕니다. 없는 칸은 빈 글로 둡니다.

    모델마다 `**[WHY]**`, `### [WHY] 근본 원인:` 처럼 꾸미는 방법이 달라, 꾸밈과 되풀이한 제목은 뺍니다.
    """
    result = {key: "" for key in SECTION_KEYS.values()}
    marks = list(MARKER_PATTERN.finditer(text or ""))
    for i, m in enumerate(marks):
        name = re.sub(r"[-_ ]", "", m.group(1).upper())
        content = text[m.end(): marks[i + 1].start() if i + 1 < len(marks) else len(text)]
        # 제목만 되풀이한 것(뒤에 콜론이나 줄바꿈이 옴)만 빼고, 문장의 첫 단어는 남깁니다.
        content = re.sub(rf"\A\s*[*_]*{SECTION_LABELS[name]}[*_]*(?:[ \t]*:[*_]*|[ \t]*(?=\n))", "", content)
        content = re.sub(r"\A[\s:]+|\n\s*(?:-{3,}|\*{3,})\s*\Z", "", content).strip()
        key = SECTION_KEYS[name]
        if content and not result[key]:
            result[key] = content
    return result


def build_prompt(subject: str, commit_hash: str, diff_text: str, why: str, how: str) -> str:
    return (
        "다음 코드 변경과 이슈 맥락을 바탕으로, 코드를 직접 짜지 않은 개발자가 "
        "시스템 흐름과 리스크를 이해할 수 있도록 한국어로 브리핑을 작성하세요.\n"
        "반드시 아래 4개 항목을 구분해서 답하세요:\n"
        "[WHY] 근본 원인\n[HOW] 해결 과정\n[TRADEOFF] 트레이드오프 및 주의사항\n[QUIZ] 개발자가 직접 확인해 답해야 할 질문 1개\n\n"
        f"제목/이슈: {subject}\n"
        f"기존 원인 메모: {why}\n"
        f"기존 해결 메모: {how}\n"
        f"커밋({commit_hash}) Diff:\n{diff_text or '(Diff 없음)'}"
    )


def build_fallback_briefing(title: str, diff_text: str, why_existing: str, how_existing: str, lang: str = "ko") -> Dict[str, str]:
    """AI 키가 없을 때 Diff 의 줄 수만 보고 만드는 초안."""
    lines = diff_text.splitlines()
    added_lines = [l[1:].strip() for l in lines if l.startswith("+") and not l.startswith("+++") and l[1:].strip()]
    removed_lines = [l[1:].strip() for l in lines if l.startswith("-") and not l.startswith("---") and l[1:].strip()]
    changed_files = [l[6:].strip() for l in lines if l.startswith("+++ b/")]
    if lang == "en":
        return {
            "why_summary": why_existing.strip() or (
                f"'{title}' probably needed a change because the conditions or state handling in the old code "
                f"(lines removed: {len(removed_lines)}) no longer matched the current flow. "
                f"Check in the diff how {', '.join(changed_files[:3]) or 'the code'} is really called."
            ),
            "how_summary": how_existing.strip() or (
                f"Lines added: {len(added_lines)}, lines changed or removed: {len(removed_lines)}. "
                f"First added line: {added_lines[0][:100] if added_lines else '(none)'}"
            ),
            "tradeoff_summary": (
                "Check that the changed branches and state values do not conflict with existing callers or edge cases, "
                "and keep the same assumptions in the next change."
            ),
            "quiz_question": (
                f"After this change ({changed_files[0] if changed_files else title}), does the existing feature still work "
                f"as intended, with no unexpected side effects on other screens or APIs?"
            ),
        }
    return {
        "why_summary": why_existing.strip() or (
            f"'{title}' 맥락에서 기존 로직({len(removed_lines)}줄 제거)의 조건·상태 처리가 현재 흐름과 맞지 않아 변경이 필요했을 가능성이 큽니다. "
            f"대상 파일({', '.join(changed_files[:3]) or '코드'})의 실제 호출 순서를 Diff에서 확인해 보세요."
        ),
        "how_summary": how_existing.strip() or (
            f"총 {len(added_lines)}줄이 추가되고 {len(removed_lines)}줄이 수정/삭제되었습니다. "
            f"핵심 추가 라인 예시: {added_lines[0][:100] if added_lines else '(추가 라인 없음)'}"
        ),
        "tradeoff_summary": (
            "변경된 분기나 상태 값이 기존 호출부/예외 케이스와 충돌하지 않는지 확인하고, "
            "다음 수정 시 같은 전제 조건을 깨뜨리지 않도록 주의해야 합니다."
        ),
        "quiz_question": (
            f"이번 변경({changed_files[0] if changed_files else title})으로 기존 기능이 의도대로 동작하면서 "
            f"다른 화면이나 API에 예상치 못한 부작용(Side-effect)은 없나요?"
        ),
    }


def create_briefing(subject: str, commit_hash: str, diff_text: str, why: str, how: str, lang: str = "ko") -> Dict[str, Any]:
    """설정된 AI 로 브리핑을 만들고, 키가 없거나 호출에 실패하면 로컬 초안을 돌려줍니다."""
    notice = ""
    try:
        provider, text = ask_ai(build_prompt(subject, commit_hash, diff_text, why, how) + (IN_ENGLISH if lang == "en" else ""), TUTOR)
    except AiError as exc:
        provider, text, notice = "", "", str(exc)
    if text:
        return {
            "mode": f"llm:{provider}", "commit_hash": commit_hash, "raw_briefing": text, "notice": "",
            **parse_briefing(text),
        }

    draft = build_fallback_briefing(subject or ("Code change" if lang == "en" else "코드 변경"), diff_text, why, how, lang)
    return {
        "mode": "local_draft",
        "commit_hash": commit_hash,
        "raw_briefing": "\n\n".join(f"[{name}] {draft[key]}" for name, key in SECTION_KEYS.items()),
        "notice": notice,
        **draft,
    }
