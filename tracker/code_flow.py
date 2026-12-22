"""파이썬 코드를 읽어 실행 흐름(진입점 → 부르는 순서대로 이어지는 단계)을 만듭니다 — 워크플로 맵용.

코드를 실행하거나 import 하지 않고 ast 로 읽기만 하며, AI 도 쓰지 않습니다. 단계는 저장소 안에 정의된 함수 · 클래스를
부르는 곳이고, 이름은 docstring(없으면 정의 바로 위 주석)의 첫 문장입니다.

`self.camera.start()` 가 어느 함수인지 알려면 self.camera 에 무엇이 들어가는지 알아야 합니다. 대입 · 인자 · 반환값을 따라
'이 자리에 올 수 있는 것'(Token)을 모으는 일을 더 늘지 않을 때까지 되풀이합니다. 실행해야 알 수 있는 호출(설정에 적힌
이름으로 찾는 함수 등)은 찾지 못하므로 지도에 빠질 수 있습니다.
"""

from __future__ import annotations

import ast
import re
import sys
import threading
import warnings
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple

from .git_analyzer import git_output

# (종류, 대상) — inst: 그 클래스의 객체, class: 클래스 자체, func: 함수, mod: 모듈
Token = Tuple[str, str]
Tokens = FrozenSet[Token]
NONE: Tokens = frozenset()

MAX_FILE_BYTES = 600_000
MAX_TOKENS = 8     # 한 자리에 올 수 있는 것이 이보다 많으면 두루 쓰는 자리라 뜻이 없어, 더 모으지 않습니다.
MAX_PASSES = 8
SMALL_LINES = 8    # 더 부르는 것이 없고 이보다 짧으면 '작은 함수'
SHARED_CALLERS = 10  # 더 부르는 것이 없고 이만큼 여러 곳에서 부르면 로그 · 변환 같은 공용 함수

SKIPPED_FOLDERS = {"node_modules", "vendor", "thirdparty", "third_party", "dist", "build", "site-packages", "migrations"}
TEST_PATH = re.compile(r"(^|/)(tests?|testing)/|(^|/)test_[^/]*$|_test\.py$|(^|/)conftest\.py$")
SETUP_FILES = {"setup.py", "noxfile.py"}
HTTP_METHODS = {"get", "post", "put", "delete", "patch", "route", "websocket", "api_route"}
# 넘긴 함수를 다른 스레드 · 작업에서 돌리는 호출
BACKGROUND_CALL = re.compile(r"thread|process|spawn|submit|create_task|ensure_future|add_task|run_in_executor|timer", re.I)
STANDARD_MODULES = getattr(sys, "stdlib_module_names", frozenset())   # Python 3.10 부터 있음
MAIN_NAME = re.compile(r"^_*(async_)?main_*$")
FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass
class Func:
    id: str
    name: str
    path: str
    node: Any
    module: "Module"
    cls: Optional["Class"] = None
    parent: Optional["Func"] = None
    inner: Dict[str, str] = field(default_factory=dict)      # 안에 정의한 함수 이름 → id
    params: Dict[str, Tokens] = field(default_factory=dict)
    local: Dict[str, Tokens] = field(default_factory=dict)
    imports: Dict[str, Tuple[str, str]] = field(default_factory=dict)   # 함수 안에서 한 import
    returns: Tokens = NONE
    is_property: bool = False
    is_static: bool = False


@dataclass
class Class:
    id: str
    name: str
    path: str
    node: ast.ClassDef
    module: "Module"
    methods: Dict[str, str] = field(default_factory=dict)
    attrs: Dict[str, Tokens] = field(default_factory=dict)
    bases: List[str] = field(default_factory=list)
    children: List[str] = field(default_factory=list)


@dataclass
class Module:
    path: str
    tree: ast.Module
    lines: List[str]
    body: Optional[Func] = None   # 모듈 바로 아래의 코드 (import 하거나 실행할 때 도는 부분)
    defs: Dict[str, Token] = field(default_factory=dict)


# ── 파일 고르기 ──────────────────────────────────────────────────────────────

def list_python_files(repo_dir: Path) -> List[str]:
    """git 이 추적하는 파이썬 파일. 시험 · 남의 코드 폴더와 저장소 밖을 가리키는 링크는 뺍니다."""
    root = repo_dir.resolve()
    found = []
    for path in git_output(repo_dir, "ls-files", "-z", "--", "*.py").split("\0"):
        if not path or TEST_PATH.search(path) or SKIPPED_FOLDERS.intersection(path.split("/")[:-1]):
            continue
        full = repo_dir / path
        if full.is_file() and not full.is_symlink() and full.resolve().is_relative_to(root) and full.stat().st_size <= MAX_FILE_BYTES:
            found.append(path)
    return found


# ── 분석 ─────────────────────────────────────────────────────────────────────

class CodeIndex:
    def __init__(self, repo_dir: Path, files: List[str]):
        self.files = set(files)
        self.modules: Dict[str, Module] = {}
        self.funcs: Dict[str, Func] = {}
        self.classes: Dict[str, Class] = {}
        self.failed: List[str] = []
        self.imported: Set[str] = set()   # 다른 파일이 import 하는 파일
        self.changed = False
        self._module_cache: Dict[Tuple[str, str], str] = {}
        self._class_of: Dict[int, Class] = {}   # id(ast 노드) → 클래스

        for path in files:
            text = (repo_dir / path).read_text(encoding="utf-8-sig", errors="replace")
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")   # 분석하는 코드의 문법 경고를 서버 로그에 남기지 않게
                    tree = ast.parse(text)
            except (SyntaxError, ValueError, RecursionError):
                self.failed.append(path)
                continue
            self.modules[path] = Module(path, tree, text.splitlines())
        for module in self.modules.values():
            self._collect(module)
        for cls in self.classes.values():
            for base in cls.node.bases:
                for kind, target in self.tokens(base, cls.module.body):
                    if kind == "class" and target != cls.id and target not in cls.bases:
                        cls.bases.append(target)
                        self.classes[target].children.append(cls.id)
        for _ in range(MAX_PASSES):
            self.changed = False
            for func in self.funcs.values():
                self._flow(func)
            if not self.changed:
                break

    # 정의 모으기

    def _collect(self, module: Module) -> None:
        module.body = Func(f"{module.path}::", "", module.path, module.tree, module)
        self.funcs[module.body.id] = module.body
        self._collect_defs(module, module.tree, "", None, module.body)

    def _collect_defs(self, module: Module, parent: Any, prefix: str, cls: Optional[Class], func: Func) -> None:
        for node in own_nodes(parent):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                self._collect_import(module, func, node)
            elif isinstance(node, FUNCTION_NODES):
                new = Func(self._new_id(module, prefix + node.name), node.name, module.path, node, module, cls,
                           None if func is module.body else func)
                decorators = {d.attr if isinstance(d, ast.Attribute) else getattr(d, "id", "") for d in node.decorator_list}
                new.is_property = bool(decorators & {"property", "cached_property"})
                new.is_static = "staticmethod" in decorators
                self.funcs[new.id] = new
                if cls:
                    if "setter" not in decorators:
                        cls.methods[node.name] = new.id
                elif func is module.body:
                    module.defs[node.name] = ("func", new.id)
                else:
                    func.inner[node.name] = new.id
                self._collect_defs(module, node, f"{prefix}{node.name}.", None, new)
            elif isinstance(node, ast.ClassDef):
                new_cls = Class(self._new_id(module, prefix + node.name), node.name, module.path, node, module)
                self.classes[new_cls.id] = self._class_of[id(node)] = new_cls
                if func is module.body and cls is None:
                    module.defs[node.name] = ("class", new_cls.id)
                self._collect_defs(module, node, f"{prefix}{node.name}.", new_cls, func)

    def _new_id(self, module: Module, name: str) -> str:
        """같은 이름을 두 번 정의하면(if/else 로 나눈 정의 등) 뒤의 것에 번호를 붙입니다."""
        base = new = f"{module.path}::{name}"
        n = 2
        while new in self.funcs or new in self.classes:
            new, n = f"{base}#{n}", n + 1
        return new

    def _collect_import(self, module: Module, func: Func, node: Any) -> None:
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:
                    func.imports[a.asname] = (self.find_module(module.path, a.name), "")
                else:
                    # `import a.b` 는 이름 a 만 만듭니다. 뒤는 속성을 따라가며 찾습니다.
                    func.imports[a.name.split(".")[0]] = (self.find_module(module.path, a.name.split(".")[0]) or f"?{a.name.split('.')[0]}", "")
                self.imported.add(self.find_module(module.path, a.name))
            return
        source = self.find_module(module.path, node.module or "", node.level)
        for a in node.names:
            child = self.find_module(module.path, f"{node.module or ''}.{a.name}".strip("."), node.level)
            self.imported.update((source, child))
            if a.name == "*":
                func.imports[f"*{source}"] = (source, "*")
            else:
                func.imports[a.asname or a.name] = (source or child, a.name if source else "")
                if child and not (source and a.name in self.modules.get(source, module).defs):
                    func.imports[a.asname or a.name] = (child, "")

    def find_module(self, importer: str, dotted: str, level: int = 0) -> str:
        """import 한 이름 → 저장소의 파일. 저장소에 없으면(표준 · 외부 패키지) 빈 글."""
        key = (importer.rpartition("/")[0], f"{level}:{dotted}")
        if key not in self._module_cache:
            self._module_cache[key] = self._find_module(key[0], dotted, level)
        return self._module_cache[key]

    def _find_module(self, folder: str, dotted: str, level: int) -> str:
        parts = folder.split("/") if folder else []
        if level:
            roots = [parts[:len(parts) - level + 1]] if level - 1 <= len(parts) else []
        else:
            # 저장소 맨 위와, 이 파일의 위 폴더 중 패키지가 아닌 곳(스크립트 폴더 · src · backend 등)에서 찾습니다.
            roots = [parts[:n] for n in range(len(parts), 0, -1) if "/".join(parts[:n] + ["__init__.py"]) not in self.files]
            if dotted.split(".")[0] in STANDARD_MODULES:
                roots = []   # 옆에 logging.py 가 있어도 `import logging` 은 표준 모듈입니다.
            roots.append([])
        if not dotted and not level:
            return ""
        for root in roots:
            base = "/".join(root + [p for p in dotted.split(".") if p])
            for path in (f"{base}.py", f"{base}/__init__.py" if base else "__init__.py"):
                if path in self.files:
                    return path
        return ""

    # 이름 · 식이 가리키는 것

    def lookup_export(self, path: str, name: str, seen: Optional[Set[str]] = None) -> Tokens:
        """모듈의 이름 하나. 다시 내보낸 이름(__init__.py 의 import)은 원래 정의까지 따라갑니다."""
        module = self.modules.get(path)
        seen = seen if seen is not None else set()
        if not module or path in seen:
            return NONE
        seen.add(path)
        if name in module.defs:
            return frozenset([module.defs[name]])
        if name in module.body.local:
            return module.body.local[name]
        if name in module.body.imports:
            return self._follow_import(module.body.imports[name], seen)
        for source, attr in module.body.imports.values():
            if attr == "*":
                found = self.lookup_export(source, name, seen)
                if found:
                    return found
        if path.endswith("__init__.py"):
            base = path[:-len("__init__.py")] + name
            for child in (f"{base}.py", f"{base}/__init__.py"):
                if child in self.modules:
                    return frozenset([("mod", child)])
        return NONE

    def _follow_import(self, target: Tuple[str, str], seen: Optional[Set[str]] = None) -> Tokens:
        path, attr = target
        if not path or path.startswith("?"):
            return NONE
        return self.lookup_export(path, attr, seen) if attr else frozenset([("mod", path)])

    def name_tokens(self, name: str, func: Func) -> Tokens:
        if name in ("self", "cls"):
            owner = func
            while owner.parent and not owner.cls:
                owner = owner.parent
            if owner.cls and not owner.is_static:
                return frozenset([("inst" if name == "self" else "class", owner.cls.id)])
        scope: Optional[Func] = func
        while scope and scope is not func.module.body:
            if name in scope.inner:
                return frozenset([("func", scope.inner[name])])
            if name in scope.local or name in scope.params:
                return scope.local.get(name, NONE) | scope.params.get(name, NONE)
            if name in scope.imports:
                return self._follow_import(scope.imports[name])
            scope = scope.parent
        return self.lookup_export(func.path, name)

    def mro(self, class_id: str) -> List[str]:
        order, queue = [], [class_id]
        while queue:
            cid = queue.pop(0)
            if cid not in order:
                order.append(cid)
                queue += self.classes[cid].bases
        return order

    def find_methods(self, class_id: str, name: str) -> List[str]:
        """클래스의 메서드. 몸통이 빈 메서드(추상 · 훅)이거나 없으면 물려받은 클래스들이 정의한 것을 돌려줍니다."""
        own = next((self.classes[c].methods[name] for c in self.mro(class_id) if name in self.classes[c].methods), "")
        if own and not is_stub(self.funcs[own].node):
            return [own]
        below, queue = [], list(self.classes[class_id].children)
        while queue:
            child = self.classes[queue.pop(0)]
            queue += child.children
            if name in child.methods and child.methods[name] not in below:
                below.append(child.methods[name])
        return below or ([own] if own else [])

    def attr_tokens(self, owners: Tokens, name: str) -> Tokens:
        found: Set[Token] = set()
        for kind, target in owners:
            if kind == "mod":
                found |= self.lookup_export(target, name)
            elif kind in ("inst", "class"):
                for method in self.find_methods(target, name):
                    func = self.funcs[method]
                    found |= func.returns if func.is_property and kind == "inst" else {("func", method)}
                for cid in self.mro(target) + self.classes[target].children:
                    found |= self.classes[cid].attrs.get(name, NONE)
        return cap(found)

    def tokens(self, node: Any, func: Func) -> Tokens:
        """식의 값이 될 수 있는 것. 목록 · 묶음 · 사전은 안에 든 것을 모두 합칩니다."""
        if isinstance(node, ast.Name):
            return self.name_tokens(node.id, func)
        if isinstance(node, ast.Attribute):
            return self.attr_tokens(self.tokens(node.value, func), node.attr)
        if isinstance(node, ast.Call):
            return self.call_result(node, func)
        if isinstance(node, (ast.Await, ast.Starred, ast.Subscript, ast.NamedExpr, ast.YieldFrom)):
            return self.tokens(node.value, func)
        parts: List[Any] = []
        if isinstance(node, ast.IfExp):
            parts = [node.body, node.orelse]
        elif isinstance(node, ast.BoolOp):
            parts = node.values
        elif isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            parts = node.elts
        elif isinstance(node, ast.Dict):
            parts = node.values
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            parts = [node.elt]
        elif isinstance(node, ast.DictComp):
            parts = [node.value]
        return cap({t for p in parts[:60] for t in self.tokens(p, func)}) if parts else NONE

    def called(self, node: ast.Call, func: Func) -> Tokens:
        """부르는 대상. super().x() 는 부모 클래스에서, getattr(a, 'x') 는 a.x 로 찾습니다."""
        f = node.func
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Call) and getattr(f.value.func, "id", "") == "super":
            owner = next(iter(self.name_tokens("self", func)), None)
            for cid in self.mro(owner[1])[1:] if owner else []:
                if f.attr in self.classes[cid].methods:
                    return frozenset([("func", self.classes[cid].methods[f.attr])])
            return NONE
        return self.tokens(f, func)

    def call_result(self, node: ast.Call, func: Func) -> Tokens:
        name = getattr(node.func, "id", "")
        if name == "getattr" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
            return self.attr_tokens(self.tokens(node.args[0], func), node.args[1].value)
        if name in ("list", "tuple", "reversed", "sorted", "iter", "next", "enumerate", "zip") and node.args:
            return cap({t for a in node.args for t in self.tokens(a, func)})
        found: Set[Token] = set()
        for kind, target in self.called(node, func):
            if kind == "class":
                found.add(("inst", target))
            elif kind == "func":
                found |= self.funcs[target].returns
        return cap(found)

    # 값이 흘러가는 길 (한 번 훑기)

    def _add(self, store: Dict[str, Tokens], name: str, new: Iterable[Token]) -> None:
        old = store.get(name, NONE)
        merged = cap(old | set(new))
        if merged != old:
            store[name] = merged
            self.changed = True

    def _assign(self, target: Any, value: Tokens, func: Func) -> None:
        if not value:
            return
        if isinstance(target, ast.Name):
            self._add(func.local, target.id, value)
        elif isinstance(target, ast.Attribute):
            for kind, owner in self.tokens(target.value, func):
                if kind in ("inst", "class"):
                    self._add(self.classes[owner].attrs, target.attr, value)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for t in target.elts:
                self._assign(t, value, func)
        elif isinstance(target, (ast.Subscript, ast.Starred)):
            self._assign(target.value, value, func)

    def _flow(self, func: Func) -> None:
        for node in own_nodes(func.node):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, (ast.Tuple, ast.List)) and isinstance(node.value, (ast.Tuple, ast.List)) \
                            and len(target.elts) == len(node.value.elts):
                        for t, v in zip(target.elts, node.value.elts):
                            self._assign(t, self.tokens(v, func), func)
                    else:
                        self._assign(target, self.tokens(node.value, func), func)
            elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value:
                self._assign(node.target, self.tokens(node.value, func), func)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                self._assign(node.target, self.tokens(node.iter, func), func)
            elif isinstance(node, ast.withitem) and node.optional_vars:
                self._assign(node.optional_vars, self.tokens(node.context_expr, func), func)
            elif isinstance(node, (ast.Return, ast.Yield)) and node.value:
                merged = cap(func.returns | self.tokens(node.value, func))
                if merged != func.returns:
                    func.returns = merged
                    self.changed = True
            elif isinstance(node, ast.Call):
                self._pass_arguments(node, func)
            elif isinstance(node, ast.ClassDef):
                cls = self._class_of[id(node)]
                for item in node.body:
                    if isinstance(item, ast.Assign):
                        for t in item.targets:
                            if isinstance(t, ast.Name):
                                self._add(cls.attrs, t.id, self.tokens(item.value, func))
        if isinstance(func.node, FUNCTION_NODES):
            args = func.node.args
            for a in args.posonlyargs + args.args + args.kwonlyargs:
                if a.annotation is not None:
                    note = a.annotation
                    if isinstance(note, ast.Constant) and isinstance(note.value, str) and note.value.isidentifier():
                        note = ast.Name(id=note.value)
                    self._add(func.params, a.arg, {("inst", t) for k, t in self.tokens(note, func) if k == "class"})

    def _pass_arguments(self, node: ast.Call, func: Func) -> None:
        values = [(a, self._objects(a, func)) for a in node.args]
        keywords = [(k.arg, self._objects(k.value, func)) for k in node.keywords if k.arg]
        if not any(v for _, v in values) and not any(v for _, v in keywords):
            return
        for kind, target in self.called(node, func):
            if kind == "class":
                init = next((self.classes[c].methods["__init__"] for c in self.mro(target) if "__init__" in self.classes[c].methods), "")
                if not init:
                    continue
                callee, bound = self.funcs[init], True
            elif kind == "func":
                callee = self.funcs[target]
                bound = bool(callee.cls) and not callee.is_static
            else:
                continue
            args = callee.node.args
            names = [a.arg for a in args.posonlyargs + args.args][1 if bound else 0:]
            for name, (arg, value) in zip(names, values):
                if isinstance(arg, ast.Starred):
                    break
                self._add(callee.params, name, value)
            known = set(names) | {a.arg for a in args.kwonlyargs}
            for name, value in keywords:
                if name in known:
                    self._add(callee.params, name, value)

    def _objects(self, node: Any, func: Func) -> Set[Token]:
        # 인자로 넘긴 함수는 넘긴 자리의 단계로 보여 주고, 받은 쪽으로는 퍼뜨리지 않습니다 (공용 함수에서 모든 콜백이 섞입니다).
        return {t for t in self.tokens(node, func) if t[0] in ("inst", "class")}


def cap(tokens: Iterable[Token]) -> Tokens:
    found = sorted(set(tokens))
    return frozenset(found[:MAX_TOKENS])


def own_nodes(parent: Any) -> Iterable[Any]:
    """이 함수(모듈 · 클래스)에 속한 노드. 안에 정의한 함수 · 클래스는 그 자체만 주고 속으로 들어가지 않습니다."""
    stack = list(reversed(list(ast.iter_child_nodes(parent))))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (*FUNCTION_NODES, ast.ClassDef)):
            stack.extend(reversed(list(ast.iter_child_nodes(node))))


def is_stub(node: Any) -> bool:
    """docstring · pass · ... · raise NotImplementedError 뿐인 함수"""
    for item in node.body:
        if isinstance(item, ast.Pass) or (isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant)):
            continue
        if isinstance(item, ast.Raise) and "NotImplementedError" in ast.dump(item):
            continue
        return False
    return True


# ── 단계 ─────────────────────────────────────────────────────────────────────

class StepReader:
    """함수 하나를 위에서 아래로 읽어, 저장소 안의 함수를 부르는 곳을 순서대로 모읍니다."""

    def __init__(self, index: CodeIndex, func: Func):
        self.index = index
        self.func = func
        self.steps: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()

    def read(self) -> List[Dict[str, Any]]:
        try:
            for item in self.func.node.body:
                self.visit(item, {})
        except RecursionError:   # 자동으로 만든 아주 깊은 식. 여기까지 읽은 것만 씁니다.
            pass
        return list(self.steps.values())

    def text(self, node: Any) -> str:
        """조건식의 원문 (한 줄로 줄임)."""
        lines = self.func.module.lines[node.lineno - 1:node.end_lineno]
        if not lines:
            return ""
        raw = [line.encode("utf-8") for line in lines]
        raw[-1] = raw[-1][:node.end_col_offset]
        raw[0] = raw[0][node.col_offset:]
        text = " ".join(b" ".join(raw).decode("utf-8", "replace").split())
        return text if len(text) <= 90 else text[:89] + "…"

    def visit(self, node: Any, ctx: Dict[str, Any]) -> None:
        if isinstance(node, (*FUNCTION_NODES, ast.ClassDef, ast.Import, ast.ImportFrom)):
            return
        if isinstance(node, (ast.If, ast.IfExp)):
            self.visit(node.test, ctx)
            test = self.text(node.test)
            if isinstance(node.test, ast.Compare) and "__main__" in test:
                test = ""
            # 조건이 겹치면 가장 안쪽 것만 남깁니다 (elif 는 else 안의 if 입니다).
            outer = {k: v for k, v in ctx.items() if k not in ("when", "unless")} if test else ctx
            self.visit_all(node.body, {**outer, "when": test} if test else outer)
            self.visit_all(node.orelse, {**outer, "unless": test} if test else outer)
        elif isinstance(node, (ast.While, ast.For, ast.AsyncFor)):
            loop = {**ctx, "loop": True}
            if isinstance(node, ast.While):
                self.visit(node.test, loop)
            else:
                self.visit(node.iter, ctx)
            self.visit_all(node.body, loop)
            self.visit_all(node.orelse, ctx)
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            for i, gen in enumerate(node.generators):
                self.visit(gen.iter, ctx if i == 0 else {**ctx, "loop": True})
                self.visit_all(gen.ifs, {**ctx, "loop": True})
            self.visit_all([node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt], {**ctx, "loop": True})
        elif isinstance(node, ast.Try) or type(node).__name__ == "TryStar":
            self.visit_all(node.body, ctx)
            for handler in node.handlers:
                self.visit_all(handler.body, {**ctx, "phase": "error"})
            self.visit_all(node.orelse, ctx)
            self.visit_all(node.finalbody, {**ctx, "phase": "finally"})
        elif isinstance(node, ast.Call):
            # 인자를 먼저 계산하고 부릅니다.
            self.visit(node.func, ctx)
            self.visit_all(node.args, ctx)
            self.visit_all([k.value for k in node.keywords], ctx)
            self.add_call(node, ctx)
        else:
            self.visit_all(ast.iter_child_nodes(node), ctx)

    def visit_all(self, nodes: Any, ctx: Dict[str, Any]) -> None:
        for node in nodes if not isinstance(nodes, ast.AST) else [nodes]:
            self.visit(node, ctx)

    def add_call(self, node: ast.Call, ctx: Dict[str, Any]) -> None:
        targets = [t for k, t in sorted(self.index.called(node, self.func)) if k in ("func", "class")]
        # 한 번에 하나만 실행되는 후보들 (설정에 따라 클래스가 달라지는 경우)
        alt = len(targets) if len(targets) > 1 else 0
        for target in targets:
            self.add(target, node, {**ctx, **({"alt": alt} if alt else {})})
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        how = "background" if BACKGROUND_CALL.search(name) else "callback"
        for value in [*node.args, *(k.value for k in node.keywords)]:
            if isinstance(value, (ast.Name, ast.Attribute)):
                for kind, target in sorted(self.index.tokens(value, self.func)):
                    if kind == "func":
                        self.add(target, node, {**ctx, "how": how})

    def add(self, target: str, node: ast.Call, info: Dict[str, Any]) -> None:
        if target == self.func.id:
            return
        old = self.steps.get(target)
        if old is None:
            self.steps[target] = {"to": target, "line": node.lineno, **info}
            return
        sometimes = ("when", "unless", "phase")
        if any(k in old for k in sometimes) and not any(k in info for k in sometimes):
            # 어떤 때만 부르다가 뒤에서 늘 부르면(옵션이 있을 때 먼저 끝내는 코드 등) 늘 부르는 자리가 본래 순서입니다.
            self.steps.move_to_end(target)
            old["line"] = node.lineno
        # 여러 번 부르면 한 단계로 묶고, 모든 호출에 해당하는 표시만 남깁니다.
        old["times"] = old.get("times", 1) + 1
        old["loop"] = old.get("loop", False) or info.get("loop", False)
        for key in (*sometimes, "how"):
            if key in old and old[key] != info.get(key):
                del old[key]
        if not old["loop"]:
            del old["loop"]


# ── 이름과 설명 ──────────────────────────────────────────────────────────────

def read_doc(node: Any, lines: List[str]) -> str:
    doc = ast.get_docstring(node) or ""
    if not doc and not isinstance(node, ast.Module):
        # 정의(데코레이터 포함) 바로 위에 붙은 주석
        n = first_line(node) - 2
        above: List[str] = []
        while 0 <= n < len(lines) and re.match(r"\s*#(?!!)", lines[n]):
            above.insert(0, lines[n].strip().lstrip("#").strip())
            n -= 1
        # '--- 결과 발행 ---' 같은 구분선은 이 함수의 설명이 아닙니다.
        doc = "\n".join(line for line in above if re.search(r"\w", line) and not re.match(r"[-─=*#]{2,}", line))
    return doc.strip()[:1200]


def doc_title(doc: str) -> str:
    """설명의 첫 문장. 지도 상자에 들어가게 뒤의 부연(— · : 다음)은 뗍니다."""
    first = " ".join(doc.split("\n\n")[0].split())
    first = re.split(r"(?<=[^\d.])\.(?:\s|$)|[。!?]\s|\s[—–]\s|\s--?\s", first)[0]
    if first.count("(") > first.count(")"):   # 괄호 안에서 문장을 끊었음
        first = first[:first.rindex("(")]
    # 괄호 안의 부연을 뗍니다. '(a, b)를 돌려줌' 처럼 문장의 일부인 괄호는 둡니다.
    first = re.sub(r"(?<=[\w'\"`])(?<![의을를])\s*\([^()]*\)(?=\s|$|[.,])", "", first).strip(" .:`*#=─")
    return first if len(first) <= 80 else first[:79] + "…"


# ── 진입점 ───────────────────────────────────────────────────────────────────

def route_label(node: Any) -> str:
    """@router.get("/api/x") → 'GET /api/x', @app.command() → '명령 이름'. 해당하지 않으면 빈 글."""
    for d in node.decorator_list:
        call = d if isinstance(d, ast.Call) else None
        target = call.func if call else d
        if not isinstance(target, ast.Attribute):
            continue
        path = call.args[0].value if call and call.args and isinstance(call.args[0], ast.Constant) else None
        if target.attr in HTTP_METHODS and isinstance(path, str) and path.startswith("/"):
            method = target.attr.upper()
            if target.attr in ("route", "api_route"):
                methods = next((k.value for k in call.keywords if k.arg == "methods"), None)
                names = [e.value for e in getattr(methods, "elts", []) if isinstance(e, ast.Constant)]
                method = "·".join(map(str, names)) or "GET"
            return f"{method} {path}"
        if target.attr == "command":
            return f"명령 {path if isinstance(path, str) else node.name.replace('_', '-')}"
    return ""


def has_main_guard(tree: ast.Module) -> bool:
    return any(isinstance(n, ast.If) and "__main__" in ast.dump(n.test) and "__name__" in ast.dump(n.test) for n in tree.body)


def read_console_scripts(repo_dir: Path) -> List[Tuple[str, str, str]]:
    """pyproject.toml 의 [project.scripts] → (명령, 모듈, 함수)"""
    path = repo_dir / "pyproject.toml"
    if path.is_symlink() or not path.is_file():
        return []
    block = re.search(r"^\[(?:project|tool\.poetry)\.scripts\]\s*\n(.*?)(?=^\[|\Z)", path.read_text(encoding="utf-8", errors="replace"), re.M | re.S)
    found = re.findall(r"^\s*[\"']?([\w.-]+)[\"']?\s*=\s*[\"']([\w.]+):(\w+)", block.group(1), re.M) if block else []
    return [(name, module, func) for name, module, func in found]


def build_flow(repo_dir: Path, files: Optional[List[str]] = None) -> Dict[str, Any]:
    """{entries: [진입점], nodes: {id: 함수}} — 진입점에서 닿는 함수만 담습니다."""
    index = CodeIndex(repo_dir, list_python_files(repo_dir) if files is None else files)
    steps = {fid: StepReader(index, f).read() for fid, f in index.funcs.items()}
    callers: Dict[str, Set[str]] = defaultdict(set)
    for fid, items in steps.items():
        for s in items:
            callers[s["to"]].add(fid)

    def init_of(target: str) -> str:
        """클래스를 만들 때 도는 __init__. 저장소에 없으면(dataclass 등) 빈 글."""
        return next((index.classes[c].methods["__init__"] for c in index.mro(target) if "__init__" in index.classes[c].methods), "")

    def steps_of(target: str) -> List[Dict[str, Any]]:
        return steps[target] if target in index.funcs else steps.get(init_of(target), [])

    def describe(target: str) -> Dict[str, Any]:
        item = index.funcs.get(target) or index.classes[target]
        doc = read_doc(item.node, item.module.lines)
        if not doc and target in index.classes and "__init__" in item.methods:
            doc = read_doc(index.funcs[item.methods["__init__"]].node, item.module.lines)
        own_steps = steps_of(target)
        lines = item.node.end_lineno - item.node.lineno + 1
        is_class = target in index.classes
        return {
            "name": target.split("::", 1)[1].split("#")[0], "title": doc_title(doc), "doc": doc, "path": item.path,
            "line": item.node.lineno, "end": item.node.end_lineno, "kind": "class" if is_class else "func",
            # 흐름을 읽는 데 방해가 되는 작은 함수. 화면에서 켜고 끕니다.
            "small": not own_steps and (lines <= SMALL_LINES or len(callers[target]) >= SHARED_CALLERS),
            "steps": own_steps,
            **({"init": init_of(target)} if is_class else {}),
        }

    def splice_main(items: List[Dict[str, Any]], seen: Tuple[str, ...] = ()) -> List[Dict[str, Any]]:
        """진입점 바로 아래의 main() 은 껍데기라, 그 자리에 main 이 하는 일을 펼칩니다."""
        out: List[Dict[str, Any]] = []
        for s in items:
            func = index.funcs.get(s["to"])
            if func and MAIN_NAME.match(func.name) and s["to"] not in seen:
                out += splice_main(steps[s["to"]], (*seen, s["to"]))
            else:
                out.append(s)
        first: Dict[str, Dict[str, Any]] = {}
        for s in out:
            first.setdefault(s["to"], s)
        return list(first.values())

    entries: List[Dict[str, Any]] = []

    def add_entry(kind: str, name: str, path: str, doc: str, items: List[Dict[str, Any]], line: int = 1, source: str = "") -> None:
        """source: 이 단계들을 부르는 코드(모듈 본문 · 함수)의 id. HTTP 경로처럼 밖에서 부르면 빈 글."""
        if items:
            entries.append({"key": f"{kind}:{name}", "kind": kind, "name": name, "path": path, "line": line, "source": source,
                            "title": doc_title(doc), "doc": doc, "steps": items})

    for path, module in index.modules.items():
        own = steps[module.body.id]
        runs = has_main_guard(module.tree)
        if not runs and path not in index.imported and Path(path).name not in SETUP_FILES | {"__init__.py"}:
            # __main__ 확인 없이 바로 도는 스크립트. 값을 정하는 호출(X = f())만 있는 파일은 스크립트로 보지 않습니다.
            runs = any(isinstance(n, (ast.Expr, ast.With, ast.For, ast.While)) and any(isinstance(c, ast.Call) for c in own_nodes(n))
                       or isinstance(n, ast.Expr) and isinstance(n.value, ast.Call) for n in module.tree.body)
        if runs:
            guard = next((n.lineno for n in module.tree.body if isinstance(n, ast.If) and has_main_guard(ast.Module([n], []))), 1)
            add_entry("script", path, path, read_doc(module.tree, module.lines), splice_main(own), guard, module.body.id)
        routes = []
        for f in index.funcs.values():
            label = route_label(f.node) if f.module is module and isinstance(f.node, FUNCTION_NODES) else ""
            if label:
                routes.append({"to": f.id, "line": f.node.lineno, "label": label})
        for kind, wanted in (("http", False), ("command", True)):
            add_entry(kind, path, path, read_doc(module.tree, module.lines),
                      [r for r in routes if r["label"].startswith("명령 ") is wanted])
    for name, dotted, func_name in read_console_scripts(repo_dir):
        path = index.find_module("", dotted)
        for kind, target in index.lookup_export(path, func_name) if path else NONE:
            if kind == "func":
                func = index.funcs[target]
                add_entry("command", name, func.path, read_doc(func.node, func.module.lines), steps[target], func.node.lineno, target)

    # scripts/viewer.py 가 viewer/app.py 의 main 을 부르기만 하면 둘은 같은 흐름이라, 부르는 쪽만 남깁니다.
    targets = [[s["to"] for s in e["steps"]] for e in entries]
    entries = [e for i, e in enumerate(entries) if not (e["path"] in index.imported and any(
        i != j and t == targets[i] and entries[j]["path"] not in index.imported for j, t in enumerate(targets)))]

    nodes: Dict[str, Any] = {}
    for entry in entries:
        seen: Set[str] = set()
        queue = [s["to"] for s in entry["steps"]]
        while queue:
            target = queue.pop()
            if target in seen:
                continue
            seen.add(target)
            if target not in nodes:
                nodes[target] = describe(target)
            queue += [s["to"] for s in nodes[target]["steps"]]
        entry["reach"] = len(seen)
    entries.sort(key=lambda e: -e["reach"])
    return {"entries": entries, "nodes": nodes, "file_count": len(index.modules), "failed_files": index.failed,
            "functions": list_functions(index)}


def list_functions(index: CodeIndex) -> Dict[str, List[Tuple[int, int, str]]]:
    """{파일: [(첫 줄, 끝 줄, 함수 id)]} — 실행 기록과 오류 로그의 줄을 함수와 맞출 때 씁니다. 첫 줄은 데코레이터부터입니다."""
    found: Dict[str, List[Tuple[int, int, str]]] = {path: [] for path in index.modules}
    for func in index.funcs.values():
        if isinstance(func.node, FUNCTION_NODES):
            found[func.path].append((first_line(func.node), func.node.end_lineno, func.id))
    return found


def first_line(node: Any) -> int:
    return min([node.lineno, *(d.lineno for d in node.decorator_list)])


# ── 다시 쓰기 ────────────────────────────────────────────────────────────────

_cache: Dict[int, Tuple[Any, Dict[str, Any]]] = {}
_locks: Dict[int, threading.Lock] = defaultdict(threading.Lock)


def get_flow(repo_id: int, repo_dir: Path) -> Dict[str, Any]:
    """파일이 그대로면 앞에서 분석한 것을 씁니다. 로컬 폴더는 커밋하지 않고 고칠 수도 있어 HEAD 대신 파일의 수정 시각을 봅니다."""
    with _locks[repo_id]:
        files = list_python_files(repo_dir)
        stamps = [(p, s.st_mtime_ns, s.st_size) for p in files for s in [(repo_dir / p).stat()]]
        project = repo_dir / "pyproject.toml"
        key = (str(repo_dir), stamps, project.stat().st_mtime_ns if project.is_file() else 0)
        cached = _cache.get(repo_id)
        if cached is None or cached[0] != key:
            cached = _cache[repo_id] = (key, build_flow(repo_dir, files))
        return cached[1]


def forget_flow(repo_id: int) -> None:
    _cache.pop(repo_id, None)
