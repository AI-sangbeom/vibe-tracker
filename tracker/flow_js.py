"""자바스크립트 · 타입스크립트(JSX · HTML 안의 <script> 포함)를 읽어 실행 흐름을 만듭니다 — 워크플로 맵용.

파이썬과 다른 점
- 이름 없는 함수(콜백 · 화살표 함수)는 따로 단계로 만들지 않고, 그 안에서 하는 일을 감싼 함수의 일로 봅니다.
- 객체 { load() {…}, save } 도 메서드를 가진 것으로 다룹니다. 이런 객체는 Class 로 담되 단계로는 나오지 않습니다.
- <Panel /> 은 Panel 을 부르는 것으로 봅니다.
- fetch('/api/x') 처럼 주소를 넘기는 호출은, 이 저장소에 그 경로를 받는 함수가 있으면(파이썬 서버 등) 거기로 잇습니다.
- import · export 가 없는 옛 방식 스크립트는, 같은 HTML 이 함께 읽는 스크립트의 함수를 이름으로 찾습니다.
"""

from __future__ import annotations

import json
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from . import js_tree
from .flow_graph import NONE, Class, CodeIndex, FlowBuilder, Func, Module, RouteTable, StepList, Token, Tokens, cap, shorten
from .js_tree import CLASSES, FUNCTIONS, Node, comment_above, file_comment, is_function, key_name, string_value, unwrap

EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
PATTERNS = tuple(f"*{e}" for e in EXTENSIONS) + ("*.html",)
SETTINGS = ("*package.json", "*tsconfig*.json", "*jsconfig.json")
TEST_PATH = re.compile(r"(^|/)(tests?|testing|__tests__|__mocks__|e2e|cypress|coverage)/|[.-](test|spec|stories|min|bundle|chunk)\.[a-z]+$|\.d\.[cm]?ts$")
# 도구가 읽는 설정 파일. 실행을 시작하는 곳이 아닙니다.
SETUP_FILE = re.compile(r"(^|/)(\.[^/]*|[^/]*\.(config|setup)|gulpfile|gruntfile|karma\.conf|setup-?tests?)\.[a-z]+$", re.I)
MAX_LINE = 5000      # 이보다 긴 줄이 있으면 한 줄로 줄인 파일로 보고 읽지 않습니다.

HTTP_METHODS = {"get", "post", "put", "delete", "patch", "all", "options", "head"}
HTTP_CLIENT = re.compile(r"^(axios|https?|client|request|\$http|\$|fetch|ky|got|superagent|supertest)$", re.I)
NEXT_ROUTE = re.compile(r"^(?:.*/)?app/(?:(.*)/)?route\.[jt]sx?$")
NEXT_PAGE = re.compile(r"^(?:.*/)?app/(?:(.*)/)?page\.[jt]sx?$|^(?:(?:.*/)?src/)?pages/(.*)\.[jt]sx?$")
ROUTE_DECORATORS = {"Get", "Post", "Put", "Delete", "Patch", "All", "Options", "Head"}   # NestJS

# const f = useCallback(() => …) 처럼 받은 함수를 그대로, 또는 감싸서 돌려주는 것. 안의 함수가 곧 f 입니다.
WRAPS_FUNCTION = re.compile(r"^(use(Stable|Latest|Event)?Callback|use(Effect)?Event|memo|forwardRef|observer|debounce|throttle|once|memoize|cache|action"
                            r"|(wrap|with|catch)[A-Z]\w*|\w*[hH]andler|\w*Thunk|define\w+)$")
EACH_ITEM = {"map", "forEach", "filter", "find", "findIndex", "findLast", "some", "every", "flatMap", "sort", "reduce", "reduceRight", "each"}
RUNS_NOW = {"useMemo", "useState", "useReducer", "then", "Promise", "startTransition", "batch", "lazy", "create", "computed", "replace"}
BACKGROUND = {"setTimeout", "setInterval", "setImmediate", "requestAnimationFrame", "requestIdleCallback", "queueMicrotask", "nextTick", "Worker", "fork", "spawn"}
PASSES_VALUE = {"useRef", "useState", "ref", "shallowRef", "reactive", "resolve", "freeze", "assign", "memo", "observer", "forwardRef", "bind", "of", "from"}
SCOPED = {"export_statement", "lexical_declaration", "variable_declaration", "expression_statement", "pair", "public_field_definition", "decorator"}


@dataclass
class JsModule(Module):
    exports: Dict[str, Tuple[str, Any]] = field(default_factory=dict)    # 이름 → ("local", 이름) · ("node", 식) · ("from", (파일, 이름))
    stars: List[str] = field(default_factory=list)                       # export * from
    is_script: bool = True      # import · export 가 없는 옛 방식 스크립트. 맨 위의 이름을 다른 스크립트와 함께 씁니다.


def missing() -> str:
    return "" if js_tree.tree_sitter else "tree-sitter tree-sitter-typescript"


# ── 파일 찾기 ────────────────────────────────────────────────────────────────

def read_json(path: Path) -> Dict[str, Any]:
    """package.json · tsconfig.json. 주석과 끝의 쉼표를 넘깁니다."""
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        text = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda m: m[1] or "", text, flags=re.S)
        data = json.loads(re.sub(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])', lambda m: m[1] or "", text))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class FileFinder:
    """import 에 적은 이름 → 저장소의 파일. 외부 패키지면 빈 글."""

    def __init__(self, repo_dir: Path, files: Set[str]):
        self.repo_dir = repo_dir
        self.files = files
        self._cache: Dict[Tuple[str, str], str] = {}
        self._settings: Dict[str, List[Tuple[str, List[str]]]] = {}
        folders = {""} | {"/".join(parts[:n]) for f in files for parts in [f.split("/")[:-1]] for n in range(1, len(parts) + 1)}
        self.packages: Dict[str, Dict[str, Any]] = {}      # 폴더 → package.json
        for folder in sorted(folders):
            full = repo_dir / folder / "package.json"
            if full.is_file() and not full.is_symlink():
                self.packages[folder] = read_json(full)
        self.by_name = {str(p["name"]): folder for folder, p in self.packages.items() if p.get("name")}

    def exact(self, base: str) -> str:
        base = posixpath.normpath(base) if base else ""
        if base.startswith("..") or base == ".":
            base = "" if base == "." else base
        if base in self.files:
            return base
        stem = re.sub(r"\.[cm]?jsx?$", "", base)     # 타입스크립트는 './x.js' 라고 적고 x.ts 를 읽습니다.
        for candidate in ([base + e for e in EXTENSIONS] + ([stem + e for e in EXTENSIONS] if stem != base else [])
                          + [f"{base}/index{e}".lstrip("/") for e in EXTENSIONS]):
            if candidate in self.files:
                return candidate
        return ""

    def aliases(self, folder: str) -> List[Tuple[str, List[str]]]:
        """이 폴더에 적용되는 tsconfig 의 paths: [(무늬, [바꿀 경로])]"""
        if folder not in self._settings:
            found: List[Tuple[str, List[str]]] = []
            for name in ("tsconfig.json", "tsconfig.app.json", "tsconfig.base.json", "jsconfig.json"):
                options = read_json(self.repo_dir / folder / name).get("compilerOptions")
                if isinstance(options, dict) and (options.get("paths") or options.get("baseUrl")):
                    base = posixpath.join(folder, str(options.get("baseUrl") or "."))
                    paths = options.get("paths") if isinstance(options.get("paths"), dict) else {}
                    found = [(k, [posixpath.join(base, str(v)) for v in vs]) for k, vs in paths.items() if isinstance(vs, list)]
                    if options.get("baseUrl"):
                        found.append(("*", [posixpath.join(base, "*")]))
                    break
            self._settings[folder] = found or (self.aliases(folder.rpartition("/")[0]) if folder else [])
        return self._settings[folder]

    def find(self, importer: str, name: str) -> str:
        key = (importer.rpartition("/")[0], name)
        if key not in self._cache:
            self._cache[key] = self._find(key[0], re.sub(r"[?#].*$", "", name))
        return self._cache[key]

    def _find(self, folder: str, name: str) -> str:
        if not name:
            return ""
        if name.startswith("."):
            return self.exact(posixpath.join(folder, name))
        for pattern, targets in self.aliases(folder):
            head, star, tail = pattern.partition("*")
            if name == pattern or (star and name.startswith(head) and name.endswith(tail)):
                middle = name[len(head):len(name) - len(tail)] if star else ""
                for target in targets:
                    found = self.exact(target.replace("*", middle))
                    if found:
                        return found
        package = folder
        while package and package not in self.packages:
            package = package.rpartition("/")[0]
        if name.startswith(("@/", "~/", "/")):      # 묶는 도구(Vite 등)의 설정에만 적는 흔한 별명
            rest = name.split("/", 1)[1]
            return self.exact(posixpath.join(package, "src", rest)) or self.exact(posixpath.join(package, rest))
        for size in (2, 1):       # 한 저장소에 함께 있는 다른 패키지: '@회사/공용' · '@회사/공용/log'
            own = "/".join(name.split("/")[:size])
            if own in self.by_name:
                root, rest = self.by_name[own], "/".join(name.split("/")[size:])
                main = str(self.packages[root].get("main") or "") if not rest else ""
                for candidate in ([main] if main else []) + [f"src/{rest or 'index'}", rest or "index"]:
                    found = self.exact(posixpath.join(root, candidate))
                    if found:
                        return found
        return ""


# ── 분석 ─────────────────────────────────────────────────────────────────────

class JsIndex(CodeIndex):
    init_name = "constructor"

    def __init__(self, repo_dir: Path, files: List[str]):
        super().__init__(files)
        self.finder = FileFinder(repo_dir, self.files)
        self.func_of: Dict[int, Func] = {}        # id(노드) → 이름을 붙인 함수. 여기 없는 함수는 감싼 함수의 일부입니다.
        self.class_of: Dict[int, Class] = {}      # id(노드) → 클래스 · 객체
        self.work: Dict[str, List[Tuple[Node, bool]]] = {}   # 함수 id → 값이 흘러가는 노드들 (이름 없는 함수의 안인지)
        self.first_of: Dict[int, int] = {}        # id(노드) → 그것을 담은 문장의 첫 줄 (그 위의 주석이 설명입니다)
        self.pages: Dict[str, Set[str]] = {}      # HTML → 함께 읽는 스크립트들
        self.prototypes: Dict[str, str] = {}      # 옛 방식 클래스: 함수 id → 클래스 id
        self.this_of: Dict[str, str] = {}         # 객체에 붙인 함수(X.prototype.read = function …): 함수 id → 그 안의 this 가 가리키는 클래스 id

        for path in files:
            text = (repo_dir / path).read_text(encoding="utf-8-sig", errors="replace")
            if path.endswith(".html"):
                self.pages[path] = {path} | set(self._scripts_of(path, text))
            lines = text.splitlines()
            if not path.endswith(".html") and any(len(line) > MAX_LINE for line in lines):
                continue
            try:
                tree = js_tree.parse(path, text)
            except (RecursionError, ValueError):
                self.failed.append(path)
                continue
            if tree.kids:
                self.modules[path] = JsModule(path, tree, lines)
        for module in self.modules.values():
            module.body = Func(f"{path_id(module)}", "", module.path, module.tree, module)
            self.funcs[module.body.id] = module.body
            self.work[module.body.id] = []
            try:
                self._collect(module, module.tree, "", module.body, False, 0)
            except RecursionError:
                self.failed.append(module.path)
        self._find_neighbours()
        for cls in list(self.classes.values()):
            for clause in [c for h in cls.node.of("class_heritage") for c in h.kids] if cls.node.type in CLASSES else []:
                for base in clause.kids:
                    for kind, target in self.tokens(base, cls.module.body):
                        if kind == "class":
                            self.add_base(cls, target)
        self.settle()

    def is_stub(self, func: Func) -> bool:
        body = func.node.get("body")
        return body is None or body.type == "statement_block" and (not body.kids or (
            len(body.kids) == 1 and body.kids[0].type == "throw_statement" and re.search(r"not.?implemented|abstract|override", body.text, re.I) is not None))

    def read_doc(self, item: Any) -> str:
        if isinstance(item, Module):
            return file_comment(item.path, item.lines)
        return comment_above(item.module.lines, self.first_of.get(id(item.node), item.line))

    # 정의 모으기

    def _scripts_of(self, page: str, html: str) -> Iterator[str]:
        for src in re.findall(r"<script\b[^>]*\bsrc\s*=\s*[\"'](.+?)[\"'][^>]*>", html, re.I):
            inner = re.search(r"filename\s*=\s*['\"]([^'\"]+)|static\s+['\"]([^'\"]+)", src)    # Flask · Django 의 {{ … }}
            name = re.sub(r"[?#].*$", "", (inner[1] or inner[2]) if inner else src).lstrip("/")
            near = posixpath.normpath(posixpath.join(posixpath.dirname(page), name))
            ends = [f for f in self.files if f == name or f.endswith(f"/{name}")]
            if near in self.files:
                yield near
            elif len(ends) == 1 or name in ends:
                yield name if name in ends else ends[0]

    def _find_neighbours(self) -> None:
        """옛 방식 스크립트마다, 이름을 함께 쓰는 다른 스크립트들."""
        self.neighbours: Dict[str, List[str]] = {}
        scripts = {p for p, m in self.modules.items() if m.is_script}
        paged = {s for group in self.pages.values() for s in group}
        for path in scripts:
            near = {s for group in self.pages.values() if path in group for s in group}
            if path not in paged:      # 어느 HTML 이 읽는지 모르면 같은 폴더의 것을 봅니다.
                near = {s for s in scripts if posixpath.dirname(s) == posixpath.dirname(path) and s not in paged}
            self.neighbours[path] = sorted((near & scripts) - {path})

    def _new_func(self, module: Module, node: Node, name: str, prefix: str, cls: Optional[Class], func: Func, first: int) -> Func:
        new = Func(self.new_id(module, prefix + name), name, module.path, node, module, cls, None if func is module.body else func,
                   node.line, node.end, first or node.line)
        new.is_property = "get" in node.words
        new.is_static = "static" in node.words
        self.funcs[new.id] = self.func_of[id(node)] = new
        self.first_of[id(node)] = first or node.line
        self.work[new.id] = []
        body = node.get("body")
        for part in (node.get("parameters"), node.get("parameter"), body):
            if part is not None:
                self._collect(module, part, f"{prefix}{name}.", new, False, 0)
        return new

    def _new_class(self, module: Module, node: Node, name: str, prefix: str, func: Func, first: int) -> Class:
        cls = Class(self.new_id(module, (prefix + name) or "{}"), name, module.path, node, module, node.line, node.end)
        self.classes[cls.id] = self.class_of[id(node)] = cls
        self.first_of[id(node)] = first or node.line
        return cls

    def _define(self, module: Module, func: Func, name: str, token: Token, inline: bool) -> None:
        if token[0] == "func" and (func is not module.body or inline):
            func.inner[name] = token[1]
        elif func is module.body and not inline:
            module.defs[name] = token
        else:
            func.local[name] = frozenset([token])

    def _collect(self, module: JsModule, node: Node, prefix: str, func: Func, inline: bool, first: int) -> None:
        """node 아래의 정의를 모읍니다. inline: 이름 없는 함수의 안. first: 이 노드를 담은 문장의 첫 줄."""
        kind = node.type
        first = first if kind in SCOPED or kind in FUNCTIONS or kind in CLASSES or kind in ("variable_declarator", "call_expression", "arguments", "object") else 0
        if kind in ("lexical_declaration", "variable_declaration", "export_statement", "expression_statement", "return_statement", "public_field_definition"):
            first = first or node.line
        name_node = node.get("name")

        if kind in ("function_declaration", "generator_function_declaration"):
            name = name_node.text if name_node else file_stem(module.path)
            new = self._new_func(module, node, name, prefix, None, func, first)
            return self._define(module, func, name, ("func", new.id), inline)
        if kind in CLASSES:
            return self._collect_class(module, node, prefix, func, inline, first)
        if kind == "import_statement":
            return self._collect_import(module, node)
        if kind == "export_statement":
            self._collect_export(module, node)
        elif kind == "variable_declarator":
            value = unwrap(node.get("value"))
            target = named_function(value)
            if target is not None and name_node.type == "identifier":
                new = self._new_func(module, target, name_node.text, prefix, None, func, first)
                self._define(module, func, name_node.text, ("func", new.id), inline)
                if target is value:
                    return
            elif value is not None and value.type == "object" and name_node.type == "identifier":
                self._collect_object(module, value, name_node.text, prefix, func, inline, first)
                self.work[func.id].append((node, inline))
                return
        elif kind == "assignment_expression":
            if self._collect_assignment(module, node, prefix, func, inline, first):
                return
        elif kind == "object":
            return self._collect_object(module, node, "", prefix, func, inline, first)
        elif kind == "call_expression":
            route = self._route_of(node)
            handler = unwrap_handler(call_args(node)[-1]) if route else None
            if route and is_function(handler) and id(handler) not in self.func_of:
                self._new_func(module, handler, route, prefix, None, func, node.line)
        elif kind == "meta_property":
            module.is_script = False
        elif is_function(node):
            if id(node) in self.func_of:
                return
            inline = True

        if kind in WORK:
            self.work[func.id].append((node, inline))
        if kind == "call_expression" and node.get("function").text == "require":
            module.is_script = False
            self.imported.add(self.finder.find(module.path, string_value((call_args(node) or [None])[0])))
        for child in node.kids:
            if id(child) not in self.func_of:
                self._collect(module, child, prefix, func, inline, first)

    def _collect_class(self, module: JsModule, node: Node, prefix: str, func: Func, inline: bool, first: int, name: str = "") -> None:
        name = name or (node.get("name").text if node.get("name") else file_stem(module.path))
        cls = self._new_class(module, node, name, prefix, func, first)
        if node.type != "class":
            self._define(module, func, name, ("class", cls.id), inline)
        body = node.get("body")
        above = 0       # 데코레이터는 메서드 앞에 따로 놓입니다.
        for item in body.kids if body else []:
            if item.type == "decorator":
                above = above or item.line
                continue
            value = unwrap(item.get("value"))
            target = item if item.type == "method_definition" else named_function(value)
            key = key_name(item.get("name"))
            if target is not None and key:
                new = self._new_func(module, target, key, f"{prefix}{name}.", cls, func, above or item.line)
                new.is_static = "static" in item.words
                if "set" not in item.words:
                    cls.methods[key] = new.id
            elif value is not None and value.type == "object":
                self._collect_object(module, value, key, f"{prefix}{name}.", func, inline, item.line)
            above = 0

    def _collect_object(self, module: JsModule, node: Node, name: str, prefix: str, func: Func, inline: bool, first: int) -> None:
        cls = self._new_class(module, node, name, prefix, func, first)
        inner = f"{prefix}{name}." if name else prefix
        for item in node.kids:
            value = unwrap(item.get("value"))
            target = item if item.type == "method_definition" else named_function(value) if item.type == "pair" else None
            key = key_name(item.get("name") if item.type == "method_definition" else item.get("key"))
            if target is not None and key:
                new = self._new_func(module, target, key, inner, cls, func, item.line)
                cls.methods[key] = new.id
            elif item.type == "pair" and value is not None and value.type == "object":
                self._collect_object(module, value, key, inner, func, inline, item.line)
            else:
                self._collect(module, item, prefix, func, inline, item.line)
        self.work[func.id].append((node, inline))

    def _collect_assignment(self, module: JsModule, node: Node, prefix: str, func: Func, inline: bool, first: int) -> bool:
        """exports.x = …, X.prototype.y = function … 처럼 값에 이름을 붙이는 대입. 안까지 다 모았으면 True."""
        left, value = unwrap(node.get("left")), unwrap(node.get("right"))
        place = left.text
        name = key_name(left.get("property")) if left.type == "member_expression" else place if left.type == "identifier" else ""
        exported = re.fullmatch(r"(?:module\.)?exports(?:\.([\w$]+))?", place)
        if exported:
            module.is_script = False
            module.exports[exported[1] or "default"] = ("node", node.get("right"))
            name = exported[1] or (value.get("name").text if value is not None and value.get("name") else file_stem(module.path))
        target = named_function(value)
        owner = re.fullmatch(r"([\w$.]+)\.prototype(?:\.([\w$]+))?", place)
        if target is not None and name and id(target) not in self.func_of:
            shown = f"{owner[1].rpartition('.')[2]}." if owner and owner[2] else f"{left.get('object').text}." if left.type == "member_expression" and left.get("object").type == "identifier" and not exported else ""
            new = self._new_func(module, target, name, prefix + shown, None, func, first)
            if exported and exported[1] is None or left.type == "identifier" or place.startswith(("window.", "globalThis.")):
                self._define(module, func, name, ("func", new.id), inline and not place.startswith("window."))
        elif value is not None and value.type == "object":
            if name == "prototype":      # Camera.prototype = { read() {…} } 의 메서드는 Camera.read
                name = left.get("object").text.rpartition(".")[2]
            self._collect_object(module, value, "" if exported and not exported[1] else name, prefix, func, inline, first)
        elif value is not None and value.type in CLASSES:
            self._collect_class(module, value, prefix, func, inline, first, name if not value.get("name") else "")
        else:
            return False
        self.work[func.id].append((node, inline))
        return True

    def _collect_import(self, module: JsModule, node: Node) -> None:
        module.is_script = False
        path = self.finder.find(module.path, string_value(node.get("source")))
        if "type" not in node.words:
            self.imported.add(path)
        imports = module.body.imports
        for item in [k for clause in node.of("import_clause") for k in clause.kids]:
            if item.type == "identifier":
                imports[item.text] = (path, "default")
            elif item.type == "namespace_import":
                imports[item.kids[0].text] = (path, "")
            else:
                for spec in item.of("import_specifier"):
                    imports[(spec.get("alias") or spec.get("name")).text] = (path, spec.get("name").text)

    def _collect_export(self, module: JsModule, node: Node) -> None:
        module.is_script = False
        source = string_value(node.get("source"))
        path = self.finder.find(module.path, source) if source else ""
        if source:
            self.imported.add(path)
        for clause in node.kids:
            if clause.type == "export_clause":
                for spec in clause.kids:
                    name = spec.get("name").text
                    module.exports[(spec.get("alias") or spec.get("name")).text] = ("from", (path, name)) if source else ("local", name)
            elif clause.type == "namespace_export":
                module.exports[clause.kids[0].text] = ("from", (path, ""))
        if source and not node.of("export_clause", "namespace_export"):
            module.stars.append(path)
        if "default" in node.words or "=" in node.words:
            value = node.get("declaration") or node.get("value") or (node.kids[-1] if node.kids else None)
            target = named_function(unwrap(value))
            if target is not None and target.type not in ("function_declaration", "generator_function_declaration"):
                name = target.get("name").text if target.get("name") else file_stem(module.path)
                self._new_func(module, target, name, "", None, module.body, node.line)
            if value is not None and value.type in ("function_declaration", "class_declaration", "generator_function_declaration", "abstract_class_declaration") and value.get("name"):
                module.exports["default"] = ("local", value.get("name").text)
            elif value is not None:
                module.exports["default"] = ("node", value)

    def _route_of(self, node: Node) -> str:
        """app.get('/x', …, handler) → 'GET /x'. 부르는 쪽 도구(axios.get 등)와 다른 호출은 빈 글."""
        callee = node.get("function")
        args = call_args(node)
        if callee.type != "member_expression" or callee.get("property").text not in HTTP_METHODS or not args:
            return ""
        owner = unwrap(callee.get("object"))
        path = string_value(args[0])
        if owner.type == "call_expression" and owner.get("function").type == "member_expression" and owner.get("function").get("property").text == "route":
            path = string_value((call_args(owner) or [None])[0])      # router.route('/x').get(handler)
        elif len(args) < 2 or HTTP_CLIENT.match(owner.text.rpartition(".")[2]):
            return ""
        last = unwrap_handler(args[-1])
        if not path.startswith(("/", "*")) or last is None or last.type not in FUNCTIONS | {"identifier", "member_expression"}:
            return ""
        return f"{callee.get('property').text.upper()} {path}"

    # 이름 · 식이 가리키는 것

    def lookup_export(self, path: str, name: str, seen: Optional[Set[str]] = None) -> Tokens:
        module = self.modules.get(path)
        seen = seen if seen is not None else set()
        if not module or (path, name) in seen:
            return NONE
        seen.add((path, name))   # type: ignore[arg-type]
        if name in module.exports:
            kind, value = module.exports[name]
            if kind == "node":
                return self.tokens(value, module.body)
            if kind == "from":
                return self._follow((value[0], value[1]), seen)
            return self.module_name(module, value, seen)
        if name == "default":
            return frozenset([("mod", path)])       # CommonJS 를 import x from 으로 읽음
        if name in module.defs or name in module.body.local:
            return self.module_name(module, name, seen)
        for star in module.stars:
            found = self.lookup_export(star, name, seen)
            if found:
                return found
        if "default" in module.exports:             # module.exports = { 이름 }
            owners = self.lookup_export(path, "default", seen)
            return self.attr_tokens(frozenset(o for o in owners if o != ("mod", path)), name)
        return NONE

    def _follow(self, target: Tuple[str, str], seen: Optional[Set[str]] = None) -> Tokens:
        path, name = target
        if not path:
            return NONE
        return self.lookup_export(path, name, seen) if name else frozenset([("mod", path)])

    def module_name(self, module: Any, name: str, seen: Optional[Set[str]] = None) -> Tokens:
        body = module.body
        if name in module.defs:
            return frozenset([module.defs[name]])
        if name in body.inner:
            return frozenset([("func", body.inner[name])])
        if name in body.local:
            return body.local[name]
        if name in body.imports:
            return self._follow(body.imports[name], seen)
        if module.is_script and hasattr(self, "neighbours"):
            others = [self.modules[p] for p in self.neighbours.get(module.path, [])]
            return cap(t for m in others for t in ([m.defs[name]] if name in m.defs else m.body.local.get(name, NONE)))
        return NONE

    def this_tokens(self, func: Func) -> Tokens:
        owner: Optional[Func] = func
        while owner:
            if owner.cls:
                return frozenset([("class" if owner.is_static else "inst", owner.cls.id)])
            if owner.node.type != "arrow_function":
                break
            owner = owner.parent
        if owner and owner.first and (owner.id in self.prototypes or owner.name[:1].isupper()):
            return frozenset([("inst", self.prototype(owner.id))])
        return frozenset([("inst", self.this_of[owner.id])]) if owner and owner.id in self.this_of else NONE

    def prototype(self, func_id: str) -> str:
        """옛 방식 클래스(function Camera() {} · Camera.prototype.read = …)의 메서드를 담을 자리."""
        if func_id not in self.prototypes:
            func = self.funcs[func_id]
            cls = Class(f"{func_id}.prototype", func.name, func.path, func.node, func.module, func.line, func.end)
            self.classes[cls.id] = cls
            self.prototypes[func_id] = cls.id
        return self.prototypes[func_id]

    def name_tokens(self, name: str, func: Func) -> Tokens:
        scope: Optional[Func] = func
        while scope and scope is not func.module.body:
            if name in scope.inner:
                return frozenset([("func", scope.inner[name])])
            if name in scope.local or name in scope.params:
                return scope.local.get(name, NONE) | scope.params.get(name, NONE)
            scope = scope.parent
        return self.module_name(func.module, name)

    def tokens(self, node: Any, func: Func) -> Tokens:
        node = unwrap(node)
        if node is None:
            return NONE
        kind = node.type
        if kind in ("identifier", "shorthand_property_identifier", "type_identifier", "jsx_identifier"):
            return self.name_tokens(node.text, func)
        if kind == "this":
            return self.this_tokens(func)
        if kind == "member_expression" or kind == "nested_identifier":
            name = key_name(node.get("property"))
            owner = node.get("object")
            if name == "prototype":
                return frozenset(("inst", self.prototype(t)) if k == "func" else ("inst", t) for k, t in self.tokens(owner, func) if k in ("func", "class"))
            owners = self.tokens(owner, func)
            if owner.type == "identifier" and owner.text in ("window", "globalThis", "self") and not owners:
                return self.module_name(func.module, name)
            return self.attr_tokens(owners, name) or (owners if name in ("current", "value", "default") else NONE)
        if kind in FUNCTIONS or kind in CLASSES or kind == "object":
            if id(node) in self.func_of:
                return frozenset([("func", self.func_of[id(node)].id)])
            cls = self.class_of.get(id(node))
            if cls is None or (kind == "object" and not cls.methods and not cls.attrs):
                return NONE
            return frozenset([("inst" if kind == "object" else "class", cls.id)])
        if kind == "call_expression":
            return self.call_result(node, func)
        if kind == "new_expression":
            return self.new_result(node, func)
        if kind == "subscript_expression":
            return self.tokens(node.get("object"), func)
        parts: List[Any] = []
        if kind == "ternary_expression":
            parts = [node.get("consequence"), node.get("alternative")]
        elif kind == "binary_expression" and node.words and node.words[0] in ("||", "&&", "??"):
            parts = [node.get("left"), node.get("right")]
        elif kind in ("array", "spread_element", "sequence_expression", "yield_expression"):
            parts = node.kids
        elif kind in ("assignment_expression", "augmented_assignment_expression"):
            parts = [node.get("right")]
        return cap(t for p in parts[:60] for t in self.tokens(p, func)) if parts else NONE

    def called(self, node: Node, func: Func) -> Tokens:
        """부르는 대상. super.x() 는 부모 클래스에서 찾습니다."""
        callee = unwrap(node.get("function") or node.get("constructor") or node.get("name"))
        if callee is None:
            return NONE
        is_super = callee.type == "super"
        if is_super or callee.type == "member_expression" and callee.get("object").type == "super":
            name = self.init_name if is_super else key_name(callee.get("property"))
            for _, owner in self.this_tokens(func):
                for cid in self.mro(owner)[1:]:
                    if name in self.classes[cid].methods:
                        return frozenset([("func", self.classes[cid].methods[name])])
            return NONE
        if callee.type == "member_expression" and callee.get("property").text in ("call", "apply"):     # f.call(this, …)
            found = frozenset(t for t in self.tokens(callee.get("object"), func) if t[0] == "func")
            if found:
                return found
        found: Set[Token] = set()
        for kind, target in self.tokens(callee, func):
            # require('./x')() 는 그 파일이 내보낸 것 하나를 부릅니다.
            found |= self.lookup_export(target, "default") - {("mod", target)} if kind == "mod" else {(kind, target)}
        return cap(found)

    def new_result(self, node: Node, func: Func) -> Tokens:
        found: Set[Token] = set()
        for kind, target in self.called(node, func):
            if kind == "class":
                found.add(("inst", target))
            elif kind == "func":
                found.add(("inst", self.prototype(target)))
        return cap(found) if found else self.inline_result(node, func)

    def call_result(self, node: Node, func: Func) -> Tokens:
        name = callee_name(node)
        args = call_args(node)
        if name == "require" or node.get("function").type == "import":
            path = self.finder.find(func.path, string_value(args[0])) if args else ""
            return frozenset([("mod", path)]) if path else NONE
        found: Set[Token] = set()
        known = False
        for kind, target in self.called(node, func):
            if kind == "func":
                known = True
                found |= self.funcs[target].returns
            elif kind == "inst":           # 고르는 함수를 받는 저장소: useStore(s => s.save)
                known = True
                found |= self.inline_result(node, func) if args and is_function(unwrap(args[0])) else {(kind, target)}
        if known:
            return cap(found)
        if name in PASSES_VALUE or WRAPS_FUNCTION.match(name):
            callee = node.get("function")
            found |= self.tokens(callee.get("object"), func) if name == "bind" and callee.get("object") else {t for a in args for t in self.tokens(a, func)}
        elif node.get("function").type == "member_expression" and name in EACH_ITEM - {"map", "flatMap", "reduce", "some", "every", "findIndex"} | {"slice", "at", "pop", "shift", "concat", "values"}:
            found |= self.tokens(node.get("function").get("object"), func)        # 목록에서 고른 것도 같은 것입니다.
        return cap(found | self.inline_result(node, func))

    def inline_result(self, node: Node, func: Func) -> Tokens:
        """저장소에 없는 함수에 넘긴 이름 없는 함수가 돌려주는 것. useMemo(() => new Api()) · create(() => ({ save })) · list.map(x => x.item)"""
        found: Set[Token] = set()
        for arg in call_args(node)[:1]:
            arg = unwrap(arg)
            if is_function(arg) and id(arg) not in self.func_of:
                body = arg.get("body")
                values = own_returns(body) if body.type == "statement_block" else [body]
                found |= {t for v in values for t in self.tokens(v, func)}
        return cap(found)

    # 값이 흘러가는 길 (한 번 훑기)

    def _assign(self, target: Any, value: Tokens, func: Func, store: Optional[Dict[str, Tokens]] = None) -> None:
        """대입 · 인자 · 풀어 받기({a, b: c} = …). store 를 주지 않으면 함수의 변수에 넣습니다."""
        store = func.local if store is None else store
        target = unwrap(target)
        if target is None:
            return
        kind = target.type
        if kind in ("identifier", "shorthand_property_identifier_pattern"):
            if value:
                # 콜백 안에서 바깥 변수에 넣는 경우
                scope: Optional[Func] = func
                while store is func.local and scope and target.text not in scope.local and target.text not in scope.params:
                    scope = scope.parent
                self._add(scope.local if store is func.local and scope else store, target.text, value)
        elif kind == "member_expression":
            for owner_kind, owner in self.tokens(target.get("object"), func) if value else ():
                if owner_kind in ("inst", "class"):
                    self._add(self.classes[owner].attrs, key_name(target.get("property")), value)
                    for value_kind, fid in value:
                        if value_kind == "func" and self.funcs[fid].cls is None and fid not in self.this_of:
                            self.this_of[fid] = owner
                            self.changed = True
                elif owner_kind == "func" and key_name(target.get("property")) == "prototype":      # X.prototype = { read() {…} }
                    for value_kind, base in value:
                        if value_kind == "inst":
                            self.add_base(self.classes[self.prototype(owner)], base)
        elif kind == "object_pattern":
            for item in target.kids:
                if item.type == "shorthand_property_identifier_pattern":
                    self._assign(item, self.attr_tokens(value, item.text), func, store)
                elif item.type == "pair_pattern":
                    self._assign(item.get("value"), self.attr_tokens(value, key_name(item.get("key"))), func, store)
                elif item.type == "object_assignment_pattern":
                    self._assign(item.get("left"), self.attr_tokens(value, item.get("left").text) | self.tokens(item.get("right"), func), func, store)
                else:
                    self._assign(item, value, func, store)
        elif kind in ("array_pattern", "rest_pattern"):
            for item in target.kids:
                self._assign(item, value, func, store)
        elif kind in ("assignment_pattern", "required_parameter", "optional_parameter"):
            inner = target.get("left") or target.get("pattern")
            default = target.get("right") or target.get("value")
            typed = self.type_tokens(target.get("type"), func)
            self._assign(inner, cap(value | (self.tokens(default, func) if default else NONE) | typed), func, store)

    def type_tokens(self, note: Any, func: Func) -> Tokens:
        """타입 표시에 적힌 이 저장소의 클래스 · 인터페이스. Promise<Camera> 나 Camera[] 도 봅니다."""
        if note is None or note.type == "function_type":
            return NONE
        if note.type in ("type_identifier", "nested_type_identifier"):
            return frozenset(("inst", t) for k, t in self.name_tokens(note.text, func) if k == "class")
        return cap(t for k in note.kids for t in self.type_tokens(k, func))

    def flow(self, func: Func) -> None:
        params = parameters(func.node) if func.first else []
        for item in params:
            self._assign(item, NONE, func, func.params)       # 타입 표시와 기본값
        if func.cls and func.name == self.init_name:
            for item in params:
                if item.of("accessibility_modifier") or "readonly" in item.words:      # constructor(private api: Api)
                    name = item.get("pattern").text
                    self._add(func.cls.attrs, name, func.params.get(name, NONE))
        body = func.node.get("body") if func.first else None
        if body is not None and body.type != "statement_block":
            self._return(func, self.tokens(body, func))
        for node, inline in self.work[func.id]:
            kind = node.type
            if kind == "variable_declarator":
                value = node.get("value")
                typed = self.type_tokens(node.get("type"), func)
                if value is not None or typed:
                    self._assign(node.get("name"), self.tokens(value, func) | typed, func)
            elif kind in ("assignment_expression", "augmented_assignment_expression"):
                self._assign(node.get("left"), self.tokens(node.get("right"), func), func)
            elif kind == "return_statement":
                if not inline and node.kids:
                    self._return(func, self.tokens(node.kids[0], func))
            elif kind == "for_in_statement":
                self._assign(node.get("left"), self.tokens(node.get("right"), func), func)
            elif kind == "object":
                self._fill_object(node, func)
            elif kind in ("class_declaration", "class", "abstract_class_declaration"):
                pass
            else:
                self._pass_arguments(node, func)
        if func.cls is None or func.cls.methods.get(func.name) != func.id or next(iter(func.cls.methods.values())) != func.id:
            return
        body = func.cls.node.get("body")       # 클래스마다 한 번: 필드 (api = new Api() · api: Api)
        for item in body.of("public_field_definition") if body is not None else []:
            if named_function(unwrap(item.get("value"))) is None:
                self._add(func.cls.attrs, key_name(item.get("name")), self.tokens(item.get("value"), func) | self.type_tokens(item.get("type"), func))

    def _return(self, func: Func, value: Tokens) -> None:
        merged = cap(func.returns | value)
        if merged != func.returns:
            func.returns = merged
            self.changed = True

    def _fill_object(self, node: Node, func: Func) -> None:
        attrs = self.class_of[id(node)].attrs
        for item in node.kids:
            if item.type == "shorthand_property_identifier":
                self._add(attrs, item.text, self.tokens(item, func))
            elif item.type == "pair" and key_name(item.get("key")):
                if id(unwrap(item.get("value"))) not in self.func_of:
                    self._add(attrs, key_name(item.get("key")), self.tokens(item.get("value"), func))
            elif item.type == "spread_element":
                for kind, target in self.tokens(item, func):
                    if kind == "inst" and target != self.class_of[id(node)].id:
                        self.add_base(self.class_of[id(node)], target)

    def _pass_arguments(self, node: Node, func: Func) -> None:
        args = call_args(node)
        values = [self._objects(a, func) for a in args]
        name = callee_name(node)
        callee = node.get("function")
        for arg in args:        # 목록의 하나하나 · 기다린 값을 받는 이름 없는 함수
            inline = unwrap(arg)
            if is_function(inline) and id(inline) not in self.func_of and callee is not None and callee.type == "member_expression" and name in EACH_ITEM | {"then"}:
                given = self.tokens(callee.get("object"), func)
                for item in parameters(inline)[1 if name.startswith("reduce") else 0:][:1]:
                    self._assign(item, given, func)
        known = self.called(node, func)
        for kind, target in known:
            if kind == "inst" and args and is_function(unwrap(args[0])):
                for item in parameters(unwrap(args[0]))[:1]:
                    self._assign(item, frozenset([(kind, target)]), func)
            init = self.init_of(target) if kind == "class" else target if kind == "func" else ""
            if init and any(values):
                other = self.funcs[init]
                for item, arg, value in zip(parameters(other.node), args, values):
                    if arg.type == "spread_element":
                        break
                    if value:
                        self._assign(item, value, other, other.params)

    def _objects(self, node: Any, func: Func) -> Tokens:
        # 인자로 넘긴 함수는 넘긴 자리의 단계로 보여 주고, 받은 쪽으로는 퍼뜨리지 않습니다 (공용 함수에서 모든 콜백이 섞입니다).
        return frozenset(t for t in self.tokens(node, func) if t[0] != "func")


WORK = {"variable_declarator", "assignment_expression", "augmented_assignment_expression", "return_statement", "for_in_statement", "call_expression", "new_expression"}


def path_id(module: Module) -> str:
    return f"{module.path}::"


def file_stem(path: str) -> str:
    """이름 없이 내보낸 함수(export default () => …)에 붙일 이름."""
    stem = posixpath.basename(path).split(".")[0]
    folder = posixpath.basename(posixpath.dirname(path))
    return folder if stem == "index" and folder else stem


def callee_name(node: Node) -> str:
    callee = unwrap(node.get("function") or node.get("constructor"))
    if callee is None:
        return ""
    return key_name(callee.get("property")) if callee.type == "member_expression" else callee.text if callee.type == "identifier" else ""


def call_args(node: Node) -> List[Node]:
    args = node.get("arguments")
    return args.kids if args is not None and args.type == "arguments" else []


def parameters(node: Node) -> List[Node]:
    one = node.get("parameter")        # x => …
    if one is not None:
        return [one]
    found = node.get("parameters")
    # 타입스크립트의 첫 인자 this 는 타입 표시일 뿐입니다.
    return [p for p in found.kids if p.type != "decorator" and not (p.get("pattern") and p.get("pattern").type == "this")] if found is not None else []


def url_path(node: Any) -> str:
    """주소로 보이는 글의 경로. 값이 끼는 자리는 {} 로 둡니다: `${BASE}/users/${id}?x=1` → '/users/{}'. 주소가 아니면 빈 글."""

    def read(part: Any) -> str:
        part = unwrap(part)
        if part is None:
            return "{}"
        if part.type == "string":
            return part.text[1:-1]
        if part.type == "template_string":
            out, at = "", part.start + 1
            for hole in part.of("template_substitution"):
                out += part.source[at:hole.start].decode("utf-8", "replace") + "{}"
                at = hole.stop
            return out + part.source[at:part.stop - 1].decode("utf-8", "replace")
        if part.type == "binary_expression" and part.words[:1] == ["+"]:
            return read(part.get("left")) + read(part.get("right"))
        return "{}"

    if unwrap(node).type not in ("string", "template_string", "binary_expression"):
        return ""
    path = re.sub(r"^(?:https?://[^/{}]+|\{\})(?=/)", "", read(node))
    return re.split(r"[?#]", path)[0] if re.match(r"/[\w{.-]", path) else ""


def named_function(value: Any) -> Any:
    """이름을 붙일 함수. 함수 자체이거나, useCallback(() => …) 처럼 함수를 감싸 돌려주는 호출의 안쪽 함수."""
    value = unwrap(value)
    if is_function(value):
        return value
    if value is not None and value.type == "call_expression" and WRAPS_FUNCTION.match(callee_name(value)):
        return next((f for a in call_args(value)[-2:] for f in [named_function(a)] if f is not None), None)
    return None


def unwrap_handler(node: Any) -> Any:
    """asyncHandler(fn) · ctrl.list.bind(ctrl) → fn · ctrl.list"""
    node = unwrap(node)
    if node is not None and node.type == "call_expression":
        if callee_name(node) == "bind":
            return node.get("function").get("object")
        return next((unwrap(a) for a in call_args(node) if unwrap(a).type in FUNCTIONS | {"identifier", "member_expression"}), node)
    return node


def own_returns(block: Node) -> List[Node]:
    found, stack = [], list(block.kids)
    while stack:
        node = stack.pop()
        if node.type == "return_statement":
            found += node.kids[:1]
        elif node.type not in FUNCTIONS and node.type not in CLASSES:
            stack += node.kids
    return found


def list_definitions(folder: Path, path: str) -> List[Tuple[str, int, int]]:
    """파일 하나의 함수와 클래스: [(이름, 첫 줄, 끝 줄)]. 이름은 맵의 단계 이름과 같습니다."""
    index = JsIndex(folder, [path])
    shown = [f for f in index.funcs.values() if f.first] + [c for c in index.classes.values() if c.node.type in CLASSES]
    return [(item.id.split("::", 1)[1].split("#")[0], item.line, item.end) for item in shown]


# ── 단계 ─────────────────────────────────────────────────────────────────────

class StepReader(StepList):
    """함수 하나를 위에서 아래로 읽어, 저장소 안의 함수를 부르는 곳을 순서대로 모읍니다."""

    def __init__(self, index: JsIndex, func: Func, routes: RouteTable):
        super().__init__(func)
        self.index = index
        self.routes = routes

    def read(self) -> List[Dict[str, Any]]:
        node = self.func.node
        try:
            self.visit_all([*parameters(node), node.get("body")] if self.func.first else node.kids, {})
        except RecursionError:   # 자동으로 만든 아주 깊은 식. 여기까지 읽은 것만 씁니다.
            pass
        return list(self.steps.values())

    def visit_all(self, nodes: Any, ctx: Dict[str, Any]) -> None:
        for node in nodes:
            self.visit(node, ctx)

    def branch(self, test: str, yes: Any, no: Any, ctx: Dict[str, Any]) -> None:
        # 조건이 겹치면 가장 안쪽 것만 남깁니다.
        outer = {k: v for k, v in ctx.items() if k not in ("when", "unless")}
        self.visit(yes, {**outer, "when": test})
        self.visit(no, {**outer, "unless": test})

    def visit(self, node: Any, ctx: Dict[str, Any]) -> None:
        if node is None or id(node) in self.index.func_of or node.type in CLASSES or node.type in ("import_statement", "decorator"):
            return
        kind = node.type
        if kind in ("if_statement", "ternary_expression"):
            test = node.get("condition")
            self.visit(test, ctx)
            self.branch(shorten(unwrap(test).text), node.get("consequence"), node.get("alternative"), ctx)
        elif kind == "binary_expression" and node.words and node.words[0] in ("&&", "||", "??"):
            self.visit(node.get("left"), ctx)
            test = shorten(node.get("left").text)
            self.branch(test, *((node.get("right"), None) if node.words[0] == "&&" else (None, node.get("right"))), ctx)
        elif kind == "for_in_statement":
            self.visit(node.get("right"), ctx)
            self.visit(node.get("body"), {**ctx, "loop": True})
        elif kind in ("for_statement", "while_statement", "do_statement"):
            self.visit(node.get("initializer"), ctx)
            self.visit_all([node.get("condition"), node.get("body"), node.get("increment")], {**ctx, "loop": True})
        elif kind == "switch_statement":
            self.visit(node.get("value"), ctx)
            value = unwrap(node.get("value")).text
            outer = {k: v for k, v in ctx.items() if k not in ("when", "unless")}
            for case in node.get("body").kids:
                label = case.get("value")
                test = shorten(f"{value} === {label.text}" if label else f"{value} → default")
                self.visit_all([k for k in case.kids if k is not label], {**outer, "when": test})
        elif kind == "try_statement":
            self.visit(node.get("body"), ctx)
            self.visit(node.get("handler"), {**ctx, "phase": "error"})
            self.visit(node.get("finalizer"), {**ctx, "phase": "finally"})
        elif kind == "variable_declarator" and unwrap(node.get("value")) is not None and unwrap(node.get("value")).type == "call_expression" \
                and id(named_function(node.get("value"))) in self.index.func_of:
            # save = useCallback(() => …) 은 함수에 이름을 붙인 것이라, 부르거나 넘기는 자리에서만 단계로 봅니다.
            named = named_function(node.get("value"))
            self.visit_all([a for a in call_args(unwrap(node.get("value"))) if unwrap(a) is not named and unwrap(a).type != "call_expression"], ctx)
        elif kind in ("call_expression", "new_expression"):
            self.visit_call(node, ctx)
        elif kind in ("jsx_element", "jsx_self_closing_element"):
            tag = node.get("open_tag") or node
            if tag.get("name") is not None and tag.get("name").text[:1].isupper():
                self.add_targets(self.index.called(tag, self.func), tag.line, ctx)
            for item in tag.of("jsx_attribute", "jsx_expression"):
                for value in item.kids:
                    self.hand_over(value, ctx, "callback")
            self.visit_all([k for k in node.kids if k is not tag and k.type != "jsx_closing_element"] if tag is not node else [], ctx)
        elif kind == "assignment_expression":
            # button.onclick = save 는 save 를 넘겨 둔 것입니다. 자기 것(this.x · exports.x)에 넣으면 이름을 붙인 것뿐입니다.
            left = unwrap(node.get("left"))
            place = left.text
            if left.type == "member_expression" and not re.match(r"(this|self|window|globalThis|(module\.)?exports)\b|.*\.prototype\b", place) and left.get("property").text.startswith("on"):
                self.hand_over(node.get("right"), ctx, "callback")
            else:
                self.visit(node.get("left"), ctx)
                self.visit(node.get("right"), {**ctx, "how": "callback"} if is_function(unwrap(node.get("right"))) else ctx)
        elif kind in FUNCTIONS:      # 다른 자리의 이름 없는 함수. 언제 불릴지 모릅니다.
            self.visit_inline(node, {**ctx, "how": "callback"})
        else:
            self.visit_all(node.kids, ctx)

    def visit_inline(self, node: Node, ctx: Dict[str, Any]) -> None:
        self.visit_all([*parameters(node), node.get("body")], ctx)

    def visit_call(self, node: Node, ctx: Dict[str, Any]) -> None:
        callee = unwrap(node.get("function") or node.get("constructor"))
        name = callee_name(node)
        if is_function(callee):      # (async () => { … })()
            self.visit_all(call_args(node), ctx)
            return self.visit_inline(callee, ctx)
        self.visit(callee.get("object") if callee is not None and callee.type == "member_expression" else callee, ctx)
        if node.type == "call_expression" and self.index._route_of(node):
            return      # HTTP 요청이 올 때 도는 함수라 따로 진입점으로 보여 줍니다.
        inner, how = dict(ctx), "callback"
        if name in EACH_ITEM:
            inner, how = {**ctx, "loop": True}, ""
        elif name in BACKGROUND:
            how = "background"
        elif name == "catch":
            inner, how = {**ctx, "phase": "error"}, ""
        elif name == "finally":
            inner, how = {**ctx, "phase": "finally"}, ""
        elif name in RUNS_NOW or WRAPS_FUNCTION.match(name) and callee.type == "identifier" and not name.startswith("use"):
            how = ""
        handed: List[Node] = []
        for arg in call_args(node):
            value = unwrap(arg)
            if is_function(value) and id(value) not in self.index.func_of:
                self.visit_inline(value, {**inner, **({"how": how} if how else {})})
            elif value is not None and (value.type in ("identifier", "member_expression") or id(value) in self.index.func_of or value.type == "object"):
                handed.append(value)
            else:
                self.visit(arg, ctx)
        self.add_targets([t for t in self.index.called(node, self.func)], node.line, ctx)
        for value in handed:
            self.hand_over(value, inner, how)
        self.add_request(node, name, ctx)

    def add_request(self, node: Node, name: str, ctx: Dict[str, Any]) -> None:
        args = call_args(node)
        path = url_path(args[0]) if args else ""
        if not path:
            return
        # 옵션을 변수로 넘기면(api(url, options)) 방식을 알 수 없습니다.
        method = name.upper() if name in HTTP_METHODS else "GET" if all(a.type == "object" for a in args[1:]) else ""
        for option in [o for a in args[1:] if a.type == "object" for o in a.kids]:
            key = option.text if option.type == "shorthand_property_identifier" else key_name(option.get("key"))
            if key == "method":
                method = string_value(unwrap(option.get("value"))).upper()     # 실행해야 아는 값이면 빈 글
        targets = self.routes.find(method, path)
        for target in targets:
            self.add(target, node.line, {**ctx, "how": "request", **({"alt": len(targets)} if len(targets) > 1 else {})})

    def hand_over(self, value: Any, ctx: Dict[str, Any], how: str) -> None:
        """함수를 넘기는 자리: 이름으로 넘긴 함수, 이름 없는 함수, 함수를 담은 객체."""
        value = unwrap(value)
        if value is None:
            return
        info = {**ctx, **({"how": how} if how else {})}
        if is_function(value) and id(value) not in self.index.func_of:
            self.visit_inline(value, info)
        elif value.type == "object":
            for item in value.kids:
                inner = item if item.type in ("method_definition", "shorthand_property_identifier") else item.get("value")
                self.hand_over(inner, ctx, how)
        elif value.type in ("identifier", "shorthand_property_identifier", "member_expression") or is_function(value):
            for kind, target in sorted(self.index.tokens(value, self.func)):
                if kind == "func":
                    self.add(target, value.line, info)
        else:
            self.visit(value, ctx)

    def add_targets(self, tokens: Any, line: int, ctx: Dict[str, Any]) -> None:
        targets = [t for k, t in sorted(tokens) if k in ("func", "class")]
        # 한 번에 하나만 실행되는 후보들 (설정에 따라 클래스가 달라지는 경우)
        alt = {"alt": len(targets)} if len(targets) > 1 else {}
        for target in targets:
            self.add(target, line, {**ctx, **alt})


# ── 진입점 ───────────────────────────────────────────────────────────────────

def next_path(folder: str) -> str:
    """app/(shop)/cart/[id] → /cart/[id]"""
    return "/" + "/".join(p for p in (folder or "").split("/") if p and not re.fullmatch(r"\(.*\)|@.*", p))


def list_routes(index: JsIndex, module: Any) -> List[Dict[str, Any]]:
    routes: List[Dict[str, Any]] = []

    def add(tokens: Tokens, line: int, label: str) -> None:
        for kind, target in sorted(tokens):
            if kind in ("func", "class") and all(r["to"] != target or r["label"] != label for r in routes):
                routes.append({"to": target, "line": line, "label": label})

    for func in [f for f in index.funcs.values() if f.module is module]:
        for node, _ in index.work[func.id]:
            label = index._route_of(node) if node.type == "call_expression" else ""
            if label:
                add(index.tokens(unwrap_handler(call_args(node)[-1]), func), node.line, label)
    route = NEXT_ROUTE.match(module.path)
    if route:
        for method in HTTP_METHODS:
            add(index.lookup_export(module.path, method.upper()) if method.upper() in module.defs else NONE, 1, f"{method.upper()} {next_path(route[1])}")
    for cls in [c for c in index.classes.values() if c.module is module and c.node.type in CLASSES]:
        decorators = {d[0]: d[1] for n in [cls.node, *[e for e in module.tree.of("export_statement") if cls.node in e.kids]] for d in map(read_decorator, n.of("decorator"))}
        if "Controller" not in decorators or cls.node.get("body") is None:
            continue
        waiting: List[Tuple[str, str]] = []
        for item in cls.node.get("body").kids:
            if item.type == "decorator":
                waiting.append(read_decorator(item))
                continue
            for name, path in waiting:
                if name in ROUTE_DECORATORS and id(item) in index.func_of:
                    full = "/" + "/".join(p.strip("/") for p in (decorators["Controller"], path) if p.strip("/"))
                    add(frozenset([("func", index.func_of[id(item)].id)]), item.line, f"{name.upper()} {full}")
            waiting = []
    return routes


def read_decorator(node: Node) -> Tuple[str, str]:
    """@Get(':id') → ('Get', ':id')"""
    inner = node.kids[0] if node.kids else node
    if inner.type != "call_expression":
        return inner.text, ""
    return callee_name(inner), string_value((call_args(inner) or [None])[0])


def list_started_files(index: JsIndex) -> Tuple[Dict[str, List[str]], Set[str]]:
    """package.json 에서 ({파일: [명령 이름]}, {node 로 바로 실행하는 파일})"""
    commands: Dict[str, List[str]] = {}
    started: Set[str] = set()
    for folder, package in index.finder.packages.items():
        bins = package.get("bin")
        for name, path in ({str(package.get("name", "")).split("/")[-1]: bins} if isinstance(bins, str) else bins if isinstance(bins, dict) else {}).items():
            found = index.finder.exact(posixpath.join(folder, str(path)))
            if found:
                commands.setdefault(found, []).append(str(name))
        scripts = package.get("scripts") if isinstance(package.get("scripts"), dict) else {}
        for line in map(str, scripts.values()):
            for path in re.findall(r"\b(?:node|nodemon|tsx|ts-node|bun|deno run|electron)(?:\s+(?:watch|run|--?[\w-]+(?:[= ](?=[^\s-]+\s+[^\s-])[^\s]+)?))*\s+([\w./-]+)", line):
                found = index.finder.exact(posixpath.join(folder, path))
                if found:
                    started.add(found)
    return commands, started


def calls_something(module: Any) -> bool:
    """맨 위에서 바로 무언가를 부르는 파일. 값을 정하는 호출(X = f())만 있으면 아닙니다."""
    for node in module.tree.kids:
        if node.type in ("expression_statement", "if_statement", "for_statement", "for_in_statement", "while_statement", "try_statement"):
            stack = [node]
            while stack:
                item = stack.pop()
                if item.type == "assignment_expression":
                    continue
                if item.type in ("call_expression", "new_expression"):
                    return True
                stack += [k for k in item.kids if k.type not in FUNCTIONS and k.type not in CLASSES]
    return False


def build(repo_dir: Path, files: List[str], so_far: Dict[str, Any]) -> Dict[str, Any]:
    index = JsIndex(repo_dir, files)
    routes = {path: list_routes(index, module) for path, module in index.modules.items()}
    table = RouteTable([s for e in so_far["entries"] if e["kind"] == "http" for s in e["steps"]] + [s for steps in routes.values() for s in steps])
    steps = {fid: StepReader(index, f, table).read() for fid, f in index.funcs.items()}
    flow = FlowBuilder(index, steps, so_far["nodes"])
    commands, started = list_started_files(index)
    uses_next = any("next" in {**(p.get("dependencies") or {}), **(p.get("devDependencies") or {})} for p in index.finder.packages.values()
                    if isinstance(p.get("dependencies") or {}, dict) and isinstance(p.get("devDependencies") or {}, dict))
    for path, module in index.modules.items():
        body, doc = module.body.id, index.read_doc(module)
        top = flow.splice_main(steps[body])
        for name in commands.get(path, []):
            flow.add_entry("command", name, path, doc, top, 1, body)
        direct = path in started or (module.lines and re.match(r"#!.*\b(node|bun|deno|tsx)\b", module.lines[0])) or "require.main" in module.tree.text
        if path not in commands and (direct or path not in index.imported and not SETUP_FILE.search(path) and calls_something(module)):
            flow.add_entry("script", path, path, doc, top, 1, body)
        shown = routes[path]
        page = NEXT_PAGE.match(path) if uses_next and path not in index.imported else None
        if page:
            place = next_path(page[1] or "") if page[2] is None else "/" + re.sub(r"(^|/)index$", "", page[2])
            if not re.search(r"(^|/)_(app|document|error)$", page[2] or ""):
                shown = shown + [{"to": t, "line": 1, "label": place} for k, t in sorted(index.lookup_export(path, "default")) if k in ("func", "class")]
        flow.add_entry("http", path, path, doc, shown)
    return flow.finish()
