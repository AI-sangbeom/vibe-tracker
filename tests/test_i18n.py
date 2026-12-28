"""화면의 한국어 글마다 영어가 있는지, 값 자리({0})가 맞는지 검사합니다. 빠진 글은 static/lang_en.js 에 더합니다."""

import ast
import html.parser
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
KOREAN = re.compile(r"[가-힣]")
TAG = re.compile(r"</?(?:b|br|code)\b")
# 화면에 그대로 보이지 않는 글: 데이터와 비교하는 값, 색을 고르는 열쇠, 두 언어로 함께 적은 글
NOT_SHOWN = {
    "완료", "취소", "(아직 작성되지 않음)", "경과", "사용 중", "제거", "한국어", "출력 길이 제한", "길어서 이하 생략",
    "앞선 커밋: ", "만들 내용",   # GitHub 이슈 본문에 적는 형식
}


def dictionaries():
    text = (STATIC / "lang_en.js").read_text(encoding="utf-8")
    return [json.loads(re.search(rf"^const {name} = (\{{.*?^\}});", text, re.S | re.M).group(1)) for name in ("EN", "EN_SERVER")]


def unescape(text):
    return re.sub(r"\\(.)", lambda m: {"n": "\n"}.get(m.group(1), m.group(1)), text)


def scan_js(source):
    """(t`…` 의 열쇠들, t 없이 적힌 한국어 조각들). 주석과 정규식은 뺍니다."""
    keys, bare = [], []

    def template(pos, tagged):
        """여는 ` 다음부터 읽어 닫는 ` 다음 자리를 돌려줍니다."""
        key, count, piece = "", 0, ""
        while source[pos] != "`":
            if source[pos] == "\\":
                piece += source[pos:pos + 2]
                pos += 2
            elif source.startswith("${", pos):
                key += piece + f"{{{count}}}"
                bare.append("" if tagged else piece)
                piece, count = "", count + 1
                pos = code(pos + 2, nested=True)
            else:
                piece += source[pos]
                pos += 1
        if tagged:
            keys.append(unescape(key + piece))
        else:
            bare.append(piece)
        return pos + 1

    def code(pos, nested=False):
        depth, before = 0, ""
        while pos < len(source):
            ch = source[pos]
            if source.startswith("//", pos):
                pos = source.find("\n", pos) % (len(source) + 1)
            elif source.startswith("/*", pos):
                pos = source.index("*/", pos) + 2
            elif ch == "`":
                pos = template(pos + 1, bool(re.search(r"(?:^|[^\w$.])t$", source[max(0, pos - 2):pos])))
                before = "x"
            elif ch in "'\"":
                text = re.compile(rf"{ch}((?:\\.|[^{ch}\\])*){ch}").match(source, pos)
                bare.append(text.group(1))
                pos, before = text.end(), "x"
            elif ch == "/" and (before in "=(,:[!&|?{};>" or not before):
                pos = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\\\n])+/\w*").match(source, pos).end()
                before = "x"
            else:
                if nested and ch == "}" and depth == 0:
                    return pos + 1
                depth += (ch == "{") - (ch == "}")
                before = before if ch.isspace() else ch
                pos += 1
        return pos

    code(0)
    return keys, [text for text in bare if KOREAN.search(text)]


class PageTexts(html.parser.HTMLParser):
    """HTML 에 적힌 글과 title · placeholder · aria-label"""

    def __init__(self, source):
        super().__init__()
        self.texts, self.scripts, self.tag = [], [], ""
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        self.tag = tag
        self.texts += [value for name, value in attrs if name in ("title", "placeholder", "aria-label") and value]

    def handle_endtag(self, tag):
        self.tag = ""

    def handle_data(self, data):
        if self.tag == "script":
            self.scripts.append(data)
        elif self.tag != "style":
            self.texts.append(data.strip())


def server_messages():
    """tracker/*.py 가 화면에 보내는 글. f"…{값}…" 은 '…{0}…' 로 바꿉니다."""

    def as_key(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            count = iter(range(10))
            return "".join(v.value if isinstance(v, ast.Constant) else f"{{{next(count)}}}" for v in node.values)
        return ""

    found = []
    for path in sorted((ROOT / "tracker").glob("*.py")):
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            values = []
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                if name in ("RuntimeError", "ValueError", "AiError", "BadRecording", "UpdateRefused"):
                    values = node.args
                elif name == "append" and getattr(getattr(node.func, "value", None), "id", "") in ("reasons", "failures"):
                    values = node.args
                values = values + [k.value for k in node.keywords if k.arg in ("detail", "fallback", "error")]
            elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript):
                if ast.get_source_segment(source, node.targets[0]) in ('_stages[repo_id]', 'job["stage"]'):
                    values = [node.value]
            for value in values:
                parts = [value.body, value.orelse] if isinstance(value, ast.IfExp) else value.values if isinstance(value, ast.BoolOp) else [value]
                found += [(path.name, as_key(part)) for part in parts if KOREAN.search(as_key(part))]
    return found


class EnglishScreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.en, cls.en_server = dictionaries()
        cls.used, cls.bare = {}, []
        for path in sorted(STATIC.glob("*.js")) + sorted(STATIC.glob("*.html")):
            if path.name == "lang_en.js":
                continue
            source = path.read_text(encoding="utf-8")
            scripts = [source]
            if path.suffix == ".html":
                page = PageTexts(source)
                scripts = page.scripts
                cls.used.update({text: path.name for text in page.texts if KOREAN.search(text)})
            for script in scripts:
                keys, bare = scan_js(script)
                cls.used.update({key: path.name for key in keys})
                cls.bare += [(path.name, text) for text in bare]

    def test_every_text_has_english(self):
        missing = {key: name for key, name in self.used.items() if key not in self.en}
        self.assertEqual(missing, {}, "static/lang_en.js 의 EN 에 없는 글")
        self.assertEqual(sorted(set(self.en) - set(self.used)), [], "이제 쓰지 않는 글")

    def test_korean_goes_through_t(self):
        self.assertEqual([item for item in self.bare if item[1] not in NOT_SHOWN], [], "t`…` 로 감싸지 않은 글")

    def test_server_messages_have_english(self):
        missing = [item for item in server_messages() if item[1] not in self.en_server and item[1] not in NOT_SHOWN]
        self.assertEqual(missing, [], "static/lang_en.js 의 EN_SERVER 에 없는 글")

    def test_english_keeps_the_values(self):
        for key, text in {**self.en, **self.en_server}.items():
            with self.subTest(key=key):
                self.assertEqual(set(re.findall(r"\{(\d)\}", key)), set(re.findall(r"\{(\d)\}", text)))
                self.assertEqual(sorted(TAG.findall(key)), sorted(TAG.findall(text)))


if __name__ == "__main__":
    unittest.main()
