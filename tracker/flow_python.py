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
import warnings
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from .flow_graph import NONE, Class, CodeIndex, FlowBuilder, Func, Module, StepList, Token, Tokens, cap, shorten

PATTERNS = ("*.py",)
SETTINGS = ("pyproject.toml",)
TEST_PATH = re.compile(r"(^|/)(tests?|testing)/|(^|/)test_[^/]*$|_test\.py$|(^|/)conftest\.py$")
SETUP_FILES = {"setup.py", "noxfile.py"}
HTTP_METHODS = {"get", "post", "put", "delete", "patch", "route", "websocket", "api_route"}
# 넘긴 함수를 다른 스레드 · 작업에서 돌리는 호출
BACKGROUND_CALL = re.compile(r"thread|process|spawn|submit|create_task|ensure_future|add_task|run_in_executor|timer", re.I)
STANDARD_MODULES = getattr(sys, "stdlib_module_names", frozenset())   # Python 3.10 부터 있음
FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)


def missing() -> str:
    return ""   # 파이썬에 들어 있는 ast 로 읽습니다.


# ── 분석 ─────────────────────────────────────────────────────────────────────

class PythonIndex(CodeIndex):
    def __init__(self, repo_dir: Path, files: List[str]):
        super().__init__(files)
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
                    if kind == "class":
                        self.add_base(cls, target)
        self.settle()

    def is_stub(self, func: Func) -> bool:
        """docstring · pass · ... · raise NotImplementedError 뿐인 함수"""
        for item in func.node.body:
            if isinstance(item, ast.Pass) or (isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant)):
                continue
            if isinstance(item, ast.Raise) and "NotImplementedError" in ast.dump(item):
                continue
            return False
        return True

    def read_doc(self, item: Any) -> str:
        if isinstance(item, Module):
            return read_doc(item.tree, item.lines)
        return read_doc(item.node, item.module.lines)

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
                new = Func(self.new_id(module, prefix + node.name), node.name, module.path, node, module, cls,
                           None if func is module.body else func, node.lineno, node.end_lineno, first_line(node))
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
                new_cls = Class(self.new_id(module, prefix + node.name), node.name, module.path, node, module, node.lineno, node.end_lineno)
                self.classes[new_cls.id] = self._class_of[id(node)] = new_cls
                if func is module.body and cls is None:
                    module.defs[node.name] = ("class", new_cls.id)
                self._collect_defs(module, node, f"{prefix}{node.name}.", new_cls, func)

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

    def flow(self, func: Func) -> None:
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
                init = self.init_of(target)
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


def own_nodes(parent: Any) -> Iterable[Any]:
    """이 함수(모듈 · 클래스)에 속한 노드. 안에 정의한 함수 · 클래스는 그 자체만 주고 속으로 들어가지 않습니다."""
    stack = list(reversed(list(ast.iter_child_nodes(parent))))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (*FUNCTION_NODES, ast.ClassDef)):
            stack.extend(reversed(list(ast.iter_child_nodes(node))))


# ── 단계 ─────────────────────────────────────────────────────────────────────

class StepReader(StepList):
    """함수 하나를 위에서 아래로 읽어, 저장소 안의 함수를 부르는 곳을 순서대로 모읍니다."""

    def __init__(self, index: PythonIndex, func: Func):
        super().__init__(func)
        self.index = index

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
        return shorten(b" ".join(raw).decode("utf-8", "replace"))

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
            self.add(target, node.lineno, {**ctx, **({"alt": alt} if alt else {})})
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        how = "background" if BACKGROUND_CALL.search(name) else "callback"
        for value in [*node.args, *(k.value for k in node.keywords)]:
            if isinstance(value, (ast.Name, ast.Attribute)):
                for kind, target in sorted(self.index.tokens(value, self.func)):
                    if kind == "func":
                        self.add(target, node.lineno, {**ctx, "how": how})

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


def first_line(node: Any) -> int:
    return min([node.lineno, *(d.lineno for d in node.decorator_list)])


def build(repo_dir: Path, files: List[str], so_far: Dict[str, Any]) -> Dict[str, Any]:
    index = PythonIndex(repo_dir, files)
    steps = {fid: StepReader(index, f).read() for fid, f in index.funcs.items()}
    flow = FlowBuilder(index, steps)
    for path, module in index.modules.items():
        runs = has_main_guard(module.tree)
        if not runs and path not in index.imported and Path(path).name not in SETUP_FILES | {"__init__.py"}:
            # __main__ 확인 없이 바로 도는 스크립트. 값을 정하는 호출(X = f())만 있는 파일은 스크립트로 보지 않습니다.
            runs = any(isinstance(n, (ast.Expr, ast.With, ast.For, ast.While)) and any(isinstance(c, ast.Call) for c in own_nodes(n))
                       or isinstance(n, ast.Expr) and isinstance(n.value, ast.Call) for n in module.tree.body)
        if runs:
            guard = next((n.lineno for n in module.tree.body if isinstance(n, ast.If) and has_main_guard(ast.Module([n], []))), 1)
            flow.add_entry("script", path, path, index.read_doc(module), flow.splice_main(steps[module.body.id]), guard, module.body.id)
        routes = []
        for f in index.funcs.values():
            label = route_label(f.node) if f.module is module and isinstance(f.node, FUNCTION_NODES) else ""
            if label:
                routes.append({"to": f.id, "line": f.node.lineno, "label": label})
        for kind, wanted in (("http", False), ("command", True)):
            flow.add_entry(kind, path, path, index.read_doc(module), [r for r in routes if r["label"].startswith("명령 ") is wanted])
    for name, dotted, func_name in read_console_scripts(repo_dir):
        path = index.find_module("", dotted)
        for kind, target in index.lookup_export(path, func_name) if path else NONE:
            if kind == "func":
                func = index.funcs[target]
                flow.add_entry("command", name, func.path, index.read_doc(func), steps[target], func.line, target)
    result = flow.finish()
    return {**result, "unlisted": list_unlisted(index, flow, result["nodes"])}


def list_unlisted(index: PythonIndex, flow: FlowBuilder, nodes: Dict[str, Any]) -> Dict[str, Any]:
    """진입점에서 이어지지 않아 맵에 없는 함수 · 클래스와, 실행 기록에서 찾은 함수를 맵에 이을 때 가려낼 것들 (run_trace.py).

    nodes: 맵에 없는 것의 설명 · init_owner: {__init__ 의 id: 그 클래스} · decorated: 저장소의 데코레이터가 붙은 함수
    · wrappers: 데코레이터가 만든, 함수를 감싸는 함수 · at_import: 데코레이터처럼 파일을 import 할 때 도는 것"""
    init_owner = {c.methods[index.init_name]: c.id for c in index.classes.values() if index.init_name in c.methods}
    decorated: Set[str] = set()
    decorators: Set[str] = set()
    for func in index.funcs.values():
        for d in getattr(func.node, "decorator_list", []):
            used = {target for kind, target in index.tokens(d.func if isinstance(d, ast.Call) else d, func.parent or func.module.body) if kind in ("func", "class")}
            decorators |= used
            if used:
                decorated.add(func.id)
    wrappers = {fid for fid in index.funcs if fid not in decorators and any(fid.startswith(f"{d}.") for d in decorators)}
    started = {e["source"] for e in flow.entries}
    at_import = decorators | {s["to"] for m in index.modules.values() if m.body.id not in started for s in flow.steps[m.body.id]}

    rest: Dict[str, Any] = {}
    for item in [*index.classes.values(), *index.funcs.values()]:
        if item.id in nodes or item.id in init_owner or item.id.endswith("::"):
            continue
        node = rest[item.id] = flow.describe(item.id)
        # 이름으로 찾아 부르는 함수는 짧은 것이 많습니다. 기록에서 찾은 것이 숨지 않게, 파이썬이 알아서 부르는 것만 작은 함수로 둡니다.
        node["small"] = node["small"] and (getattr(item, "is_property", False) or bool(re.fullmatch(r"__\w+__", item.name)))
    return {"nodes": rest, "init_owner": init_owner, "decorated": decorated, "wrappers": wrappers, "at_import": at_import}
