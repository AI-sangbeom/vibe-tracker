"""JavaScript · TypeScript 파일을 구문 나무로 바꿉니다 (tree-sitter). HTML 은 안에 적힌 <script> 만 읽습니다."""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List

try:
    import tree_sitter
    import tree_sitter_typescript
except ImportError:      # 파이썬 3.9 이하이거나 아직 설치하지 않음. 파이썬 코드의 맵은 그대로 됩니다.
    tree_sitter = None

FUNCTIONS = {"function_declaration", "generator_function_declaration", "function_expression", "generator_function", "arrow_function", "method_definition"}
CLASSES = {"class_declaration", "abstract_class_declaration", "class", "interface_declaration"}
# 흐름과 상관없는 부분. 읽지 않고 버립니다.
DROPPED = {"comment", "type_arguments", "type_parameters", "type_alias_declaration", "interface_body", "ambient_declaration", "import_attribute"}
WRAPPERS = {"parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression", "type_assertion", "await_expression",
            "jsx_expression", "expression_statement", "else_clause", "instantiation_expression"}
SCRIPT_TAG = re.compile(r"(<script\b([^>]*)>)(.*?)</script\s*>", re.S | re.I)
SCRIPT_TYPE = re.compile(r"""\btype\s*=\s*["']?([^"'\s>]+)""", re.I)


class Node:
    """tree-sitter 의 노드를 옮겨 담은 것. 여러 번 훑어도 빠르고, 필요 없는 가지는 없습니다."""

    __slots__ = ("type", "kids", "fields", "words", "line", "end", "start", "stop", "source")

    def __init__(self, raw: Any, source: bytes):
        self.type: str = raw.type
        self.kids: List["Node"] = []
        self.fields: Dict[str, "Node"] = {}
        self.words: List[str] = []       # 이름 없는 낱말: static · get · default · && 등
        self.line: int = raw.start_point[0] + 1
        self.end: int = raw.end_point[0] + 1
        self.start: int = raw.start_byte
        self.stop: int = raw.end_byte
        self.source = source

    @property
    def text(self) -> str:
        return self.source[self.start:self.stop].decode("utf-8", "replace")

    def get(self, name: str) -> Any:
        return self.fields.get(name)

    def of(self, *types: str) -> List["Node"]:
        return [k for k in self.kids if k.type in types]


def convert(raw: Any, source: bytes) -> Node:
    node = Node(raw, source)
    for i, child in enumerate(raw.children):
        if not child.is_named:
            node.words.append(child.type)
        elif child.type not in DROPPED:
            new = convert(child, source)
            node.kids.append(new)
            field = raw.field_name_for_child(i)
            if field:
                node.fields.setdefault(field, new)
    return node


def read_scripts(html: str) -> str:
    """HTML 에서 <script> 안의 코드만 남깁니다. 나머지는 빈칸으로 바꿔 줄 번호가 그대로입니다."""
    out, at = [], 0
    for tag in SCRIPT_TAG.finditer(html):
        kind = SCRIPT_TYPE.search(tag[2])
        if re.search(r"\bsrc\s*=", tag[2]) or (kind and not re.search(r"^module$|javascript|babel|jsx|typescript", kind[1], re.I)):
            continue
        out += [re.sub(r"[^\n]", " ", html[at:tag.start(3)]), tag[3]]
        at = tag.end(3)
    return "".join(out)


def parse(path: str, text: str) -> Node:
    """구문 오류가 있는 곳은 건너뛰고 읽을 수 있는 만큼 읽습니다."""
    if path.endswith((".html", ".htm")):
        text = read_scripts(text)
    # .tsx 문법은 자바스크립트와 JSX 도 읽습니다. .ts 는 <타입>값 이 JSX 와 헷갈려 따로 읽습니다.
    plain = path.endswith((".ts", ".mts", ".cts"))
    language = tree_sitter_typescript.language_typescript() if plain else tree_sitter_typescript.language_tsx()
    source = text.encode("utf-8")
    return convert(tree_sitter.Parser(tree_sitter.Language(language)).parse(source).root_node, source)


def unwrap(node: Any) -> Any:
    """괄호 · 타입 표시 · await 를 벗깁니다."""
    while node is not None and node.type in WRAPPERS and node.kids:
        node = node.kids[0]
    return node


def is_function(node: Any) -> bool:
    return node is not None and node.type in FUNCTIONS


def string_value(node: Any) -> str:
    """따옴표로 적은 글의 값. 값이 끼어 있거나 글이 아니면 빈 글."""
    if node is None or node.type not in ("string", "template_string") or node.of("template_substitution"):
        return ""
    return node.text[1:-1]


def key_name(node: Any) -> str:
    """객체의 열쇠 · 메서드 이름. 실행해야 아는 이름([x])이면 빈 글."""
    if node is None or node.type == "computed_property_name":
        return ""
    return string_value(node) or node.text.lstrip("#")


# ── 설명 (주석) ──────────────────────────────────────────────────────────────

NOT_A_DOC = re.compile(r"eslint|prettier|@ts-|tslint|istanbul|jshint|@license|copyright|SPDX|webpack[A-Z]|biome-|oxlint|#region|^\s*module (dependencies|exports|variables)", re.I)


def clean_comment(raw: Iterable[str]) -> str:
    """주석 기호를 떼고, @param 같은 꼬리표 앞까지만 남깁니다."""
    lines = []
    for line in raw:
        line = re.sub(r"^\s*(?:/\*+|\*+/|\*(?!\*)|//+)?\s?|\s*\*+/\s*$", "", line).rstrip()
        tag = re.match(r"\s*@(\w+)\s*(.*)", line)
        if tag and tag[1] in ("description", "summary", "desc", "brief", "file", "fileoverview"):
            line = tag[2]
        elif tag:
            break
        # '--- 결과 발행 ---' 같은 구분선은 설명이 아닙니다.
        if NOT_A_DOC.search(line) or re.match(r"\s*[-─=*#/]{2,}", line):
            continue
        lines.append(line)
    return "\n".join(lines).strip()[:1200]


def comment_above(lines: List[str], first: int) -> str:
    """정의(first 줄) 바로 위에 붙은 주석."""
    n = first - 2
    if n < 0 or n >= len(lines):
        return ""
    if re.match(r"\s*//", lines[n]):
        start = n
        while start > 0 and re.match(r"\s*//", lines[start - 1]):
            start -= 1
        return clean_comment(lines[start:n + 1])
    if lines[n].rstrip().endswith("*/"):
        start = n
        while start > 0 and "/*" not in lines[start]:
            start -= 1
        return clean_comment(lines[start:n + 1]) if re.match(r"\s*(?:\{\s*)?/\*", lines[start]) else ""   # 코드 뒤에 붙은 주석은 뺍니다.
    return ""


def file_comment(path: str, lines: List[str]) -> str:
    """파일 맨 위의 설명. HTML 은 제목입니다. 첫 함수에 바로 붙은 주석은 그 함수의 것이라 뺍니다."""
    if path.endswith((".html", ".htm")):
        title = re.search(r"<title[^>]*>(.*?)</title>", "\n".join(lines[:80]), re.S | re.I)
        return " ".join(title[1].split()) if title else ""
    n = 0
    while n < len(lines) and (not lines[n].strip() or re.match(r"#!|\s*['\"]use \w+['\"]", lines[n])):
        n += 1
    start = n
    if n < len(lines) and re.match(r"\s*//", lines[n]):
        while n < len(lines) and re.match(r"\s*//", lines[n]):
            n += 1
    elif n < len(lines) and re.match(r"\s*/\*", lines[n]):
        while n < len(lines) and "*/" not in lines[n]:
            n += 1
        n += 1
    if n == start or (n < len(lines) and re.match(r"\s*(export|function|class|async|const|let|var|abstract|@)\b", lines[n])):
        return ""
    return clean_comment(lines[start:n])
