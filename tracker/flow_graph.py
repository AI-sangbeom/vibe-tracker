"""실행 흐름을 만드는 데 언어와 상관없이 쓰는 부분: 함수 · 클래스 표, 값이 흘러가는 표시, 단계 묶기, 진입점에서 닿는 함수 모으기.

언어마다 다른 부분(코드 읽기)은 flow_python.py · flow_js.py 에 있습니다. 새 언어를 더하려면 CodeIndex 를 물려받아 함수와
클래스를 채우고, 함수마다 StepList 를 만든 뒤 FlowBuilder 에 진입점을 넣습니다. 그다음 code_flow.py 의 READERS 에 더합니다.
"""

from __future__ import annotations

import re
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple

# (종류, 대상) — inst: 그 클래스의 객체, class: 클래스 자체, func: 함수, mod: 모듈
Token = Tuple[str, str]
Tokens = FrozenSet[Token]
NONE: Tokens = frozenset()

MAX_TOKENS = 8     # 한 자리에 올 수 있는 것이 이보다 많으면 두루 쓰는 자리라 뜻이 없어, 더 모으지 않습니다.
MAX_PASSES = 8
SMALL_LINES = 8    # 더 부르는 것이 없고 이보다 짧으면 '작은 함수'
SHARED_CALLERS = 10  # 더 부르는 것이 없고 이만큼 여러 곳에서 부르면 로그 · 변환 같은 공용 함수
MAX_CONDITION = 90   # 상자에 적는 조건식의 길이

MAIN_NAME = re.compile(r"^_*(async_)?main_*$")


@dataclass
class Func:
    id: str
    name: str
    path: str
    node: Any
    module: "Module"
    cls: Optional["Class"] = None
    parent: Optional["Func"] = None
    line: int = 1       # 정의한 줄
    end: int = 1
    first: int = 0      # 데코레이터까지 넣은 첫 줄. 0 이면 모듈 본문이라 줄 번호표에 넣지 않습니다.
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
    node: Any
    module: "Module"
    line: int = 1
    end: int = 1
    methods: Dict[str, str] = field(default_factory=dict)
    attrs: Dict[str, Tokens] = field(default_factory=dict)
    bases: List[str] = field(default_factory=list)
    children: List[str] = field(default_factory=list)


@dataclass
class Module:
    path: str
    tree: Any
    lines: List[str]
    body: Optional[Func] = None   # 모듈 바로 아래의 코드 (import 하거나 실행할 때 도는 부분)
    defs: Dict[str, Token] = field(default_factory=dict)


def cap(tokens: Iterable[Token]) -> Tokens:
    found = sorted(set(tokens))
    return frozenset(found[:MAX_TOKENS])


class CodeIndex:
    """저장소에서 한 언어로 쓴 파일들의 함수와 클래스."""

    init_name = "__init__"    # 객체를 만들 때 도는 메서드

    def __init__(self, files: List[str]):
        self.files = set(files)
        self.modules: Dict[str, Module] = {}
        self.funcs: Dict[str, Func] = {}
        self.classes: Dict[str, Class] = {}
        self.failed: List[str] = []
        self.imported: Set[str] = set()   # 다른 파일이 import 하는 파일
        self.changed = False

    # 언어마다 정하는 것

    def lookup_export(self, path: str, name: str, seen: Optional[Set[str]] = None) -> Tokens:
        """그 파일이 내보내는 이름 하나가 가리키는 것."""
        raise NotImplementedError

    def is_stub(self, func: Func) -> bool:
        """몸통이 빈 함수 (추상 메서드 · 훅)"""
        raise NotImplementedError

    def read_doc(self, item: Any) -> str:
        """함수 · 클래스 · 모듈의 설명. 없으면 빈 글."""
        raise NotImplementedError

    def flow(self, func: Func) -> None:
        """함수를 한 번 훑어, 변수 · 인자 · 반환값에 들어가는 것을 _add 로 적습니다."""
        raise NotImplementedError

    # 함께 쓰는 것

    def settle(self) -> None:
        """값이 들어갈 자리가 더 늘지 않을 때까지 되풀이해 훑습니다."""
        for _ in range(MAX_PASSES):
            self.changed = False
            for func in self.funcs.values():
                self.flow(func)
            if not self.changed:
                break

    def new_id(self, module: Module, name: str) -> str:
        """같은 이름을 두 번 정의하면(if/else 로 나눈 정의 등) 뒤의 것에 번호를 붙입니다."""
        base = new = f"{module.path}::{name}"
        n = 2
        while new in self.funcs or new in self.classes:
            new, n = f"{base}#{n}", n + 1
        return new

    def add_base(self, cls: Class, base: str) -> None:
        if base != cls.id and base not in cls.bases:
            cls.bases.append(base)
            self.classes[base].children.append(cls.id)

    def init_of(self, class_id: str) -> str:
        """클래스를 만들 때 도는 메서드. 저장소에 없으면(dataclass 등) 빈 글."""
        return next((self.classes[c].methods[self.init_name] for c in self.mro(class_id) if self.init_name in self.classes[c].methods), "")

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
        if own and not self.is_stub(self.funcs[own]):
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

    def _add(self, store: Dict[str, Tokens], name: str, new: Iterable[Token]) -> None:
        old = store.get(name, NONE)
        merged = cap(old | set(new))
        if merged != old:
            store[name] = merged
            self.changed = True


# ── 단계 ─────────────────────────────────────────────────────────────────────

class StepList:
    """함수 하나가 부르는 저장소 안의 함수들. 코드를 위에서 아래로 읽으며 add 합니다."""

    def __init__(self, func: Func):
        self.func = func
        self.steps: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()

    def add(self, target: str, line: int, info: Dict[str, Any]) -> None:
        if target == self.func.id:
            return
        old = self.steps.get(target)
        if old is None:
            self.steps[target] = {"to": target, "line": line, **info}
            return
        sometimes = ("when", "unless", "phase")
        if any(k in old for k in sometimes) and not any(k in info for k in sometimes):
            # 어떤 때만 부르다가 뒤에서 늘 부르면(옵션이 있을 때 먼저 끝내는 코드 등) 늘 부르는 자리가 본래 순서입니다.
            self.steps.move_to_end(target)
            old["line"] = line
        # 여러 번 부르면 한 단계로 묶고, 모든 호출에 해당하는 표시만 남깁니다.
        old["times"] = old.get("times", 1) + 1
        old["loop"] = old.get("loop", False) or info.get("loop", False)
        for key in (*sometimes, "how"):
            if key in old and old[key] != info.get(key):
                del old[key]
        if not old["loop"]:
            del old["loop"]


def shorten(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_CONDITION else text[:MAX_CONDITION - 1] + "…"


def doc_title(doc: str) -> str:
    """설명의 첫 문장. 지도 상자에 들어가게 뒤의 부연(— · : 다음)은 뗍니다."""
    first = " ".join(doc.split("\n\n")[0].split())
    first = re.split(r"(?<=[^\d.])\.(?:\s|$)|[。!?]\s|\s[—–]\s|\s--?\s", first)[0]
    if first.count("(") > first.count(")"):   # 괄호 안에서 문장을 끊었음
        first = first[:first.rindex("(")]
    # 괄호 안의 부연을 뗍니다. '(a, b)를 돌려줌' 처럼 문장의 일부인 괄호는 둡니다.
    first = re.sub(r"(?<=[\w'\"`])(?<![의을를])\s*\([^()]*\)(?=\s|$|[.,])", "", first).strip(" .:`*#=─")
    return first if len(first) <= 80 else first[:79] + "…"


# ── HTTP 요청과 경로 맞추기 ──────────────────────────────────────────────────

class RouteTable:
    """진입점의 이름표('GET /api/repos/{id}')로, 화면이 보낸 요청을 받을 함수를 찾습니다."""

    # {id} · {path:path} · <int:id> · :id · [id] · [...slug] · *
    PARAM = re.compile(r"^(?:\{.*\}|<.*>|:.*|\[.*\]|\*.*)$")

    def __init__(self, steps: Iterable[Dict[str, Any]]):
        self.routes: List[Tuple[Set[str], List[str], str]] = []
        for step in steps:
            methods, _, path = step.get("label", "").partition(" ")
            if path.startswith("/"):
                self.routes.append((set(methods.split("·")), self.split(path), step["to"]))

    @staticmethod
    def split(path: str) -> List[str]:
        return [p for p in path.split("/") if p]

    def score(self, route: List[str], asked: List[str]) -> int:
        """맞으면 글자까지 같은 칸의 수 + 1, 아니면 0. 요청에서 값이 끼는 칸은 '{}' 가 들어 있습니다."""
        if len(route) != len(asked) and not (route and len(asked) >= len(route) and re.search(r":path|\.\.\.|\*", route[-1])):
            return 0
        same = 0
        for want, got in zip(route, asked):
            if want == got:
                same += 1
            elif not self.PARAM.match(want):
                return 0
        return same + 1 if same else 0

    def find(self, method: str, path: str) -> List[str]:
        """method 가 빈 글이면 방식을 모르는 것입니다."""
        found = self._find(method, self.split(path))
        # `/diff${query}` 처럼 끝에 붙은 값은 ?a=1 같은 것일 수 있습니다.
        return found or (self._find(method, self.split(path[:-2])) if re.search(r"[^/]\{\}$", path) else [])

    def _find(self, method: str, asked: List[str]) -> List[str]:
        for tail in range(len(asked)):       # 라우터의 이름표에는 앞에 붙는 공통 경로(prefix)가 없을 수 있습니다.
            scored = [(self.score(route, asked[tail:]), methods, to) for methods, route, to in self.routes]
            best = max((s for s, _, _ in scored), default=0)
            hits = [(methods, to) for s, methods, to in scored if s == best and s]
            if hits:
                exact = [to for methods, to in hits if not method or methods & {method, "ALL"}]
                found = list(dict.fromkeys(exact or [to for _, to in hits]))
                return found if exact or len(found) == 1 else []
        return []


# ── 진입점에서 닿는 함수 모으기 ──────────────────────────────────────────────

class FlowBuilder:
    """steps: {함수 id: 단계 목록}. add_entry 로 진입점을 넣고 finish 로 결과를 받습니다.
    others: 먼저 읽은 다른 언어의 함수들. 화면의 요청이 서버의 함수로 이어질 때 씁니다."""

    def __init__(self, index: CodeIndex, steps: Dict[str, List[Dict[str, Any]]], others: Optional[Dict[str, Any]] = None,
                 outside: Optional[Dict[str, List[Dict[str, Any]]]] = None):
        self.index = index
        self.steps = steps
        self.others = others or {}
        self.outside = outside or {}     # 클래스 id → 만든 뒤에 외부 패키지가 부르는 메서드 (스레드의 run 등)
        self.entries: List[Dict[str, Any]] = []
        self.callers: Dict[str, Set[str]] = defaultdict(set)
        for fid, items in steps.items():
            for s in items:
                self.callers[s["to"]].add(fid)
        for cid, items in self.outside.items():
            for s in items:
                self.callers[s["to"]].add(cid)

    def add_entry(self, kind: str, name: str, path: str, doc: str, items: List[Dict[str, Any]], line: int = 1, source: str = "") -> None:
        """source: 이 단계들을 부르는 코드(모듈 본문 · 함수)의 id. HTTP 경로처럼 밖에서 부르면 빈 글."""
        if items:
            self.entries.append({"key": f"{kind}:{name}", "kind": kind, "name": name, "path": path, "line": line, "source": source,
                                 "title": doc_title(doc), "doc": doc, "steps": items})

    def splice_main(self, items: List[Dict[str, Any]], seen: Tuple[str, ...] = ()) -> List[Dict[str, Any]]:
        """진입점 바로 아래의 main() 은 껍데기라, 그 자리에 main 이 하는 일을 펼칩니다."""
        out: List[Dict[str, Any]] = []
        for s in items:
            func = self.index.funcs.get(s["to"])
            if func and MAIN_NAME.match(func.name) and s["to"] not in seen:
                out += self.splice_main(self.steps[s["to"]], (*seen, s["to"]))
            else:
                out.append(s)
        first: Dict[str, Dict[str, Any]] = {}
        for s in out:
            first.setdefault(s["to"], s)
        return list(first.values())

    def describe(self, target: str) -> Dict[str, Any]:
        index = self.index
        if target in self.others:
            return self.others[target]
        is_class = target in index.classes
        item = index.classes[target] if is_class else index.funcs[target]
        init = index.init_of(target) if is_class else ""
        doc = index.read_doc(item)
        if not doc and is_class and index.init_name in item.methods:
            doc = index.read_doc(index.funcs[item.methods[index.init_name]])
        own_steps = [*self.steps.get(init, []), *self.outside.get(target, [])] if is_class else self.steps[target]
        return {
            "name": target.split("::", 1)[1].split("#")[0], "title": doc_title(doc), "doc": doc, "path": item.path,
            "line": item.line, "end": item.end, "kind": "class" if is_class else "func",
            # 흐름을 읽는 데 방해가 되는 작은 함수. 화면에서 켜고 끕니다.
            "small": not own_steps and (item.end - item.line + 1 <= SMALL_LINES or len(self.callers[target]) >= SHARED_CALLERS),
            "steps": own_steps,
            **({"init": init} if is_class else {}),
        }

    def finish(self) -> Dict[str, Any]:
        """{entries: [진입점], nodes: {id: 함수}} — 진입점에서 닿는 함수만 담습니다."""
        # scripts/viewer.py 가 viewer/app.py 의 main 을 부르기만 하면 둘은 같은 흐름이라, 부르는 쪽만 남깁니다.
        imported = self.index.imported
        targets = [[s["to"] for s in e["steps"]] for e in self.entries]
        entries = [e for i, e in enumerate(self.entries) if not (e["path"] in imported and any(
            i != j and t == targets[i] and self.entries[j]["path"] not in imported for j, t in enumerate(targets)))]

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
                    nodes[target] = self.describe(target)
                queue += [s["to"] for s in nodes[target]["steps"]]
            entry["reach"] = len(seen)
        entries.sort(key=lambda e: -e["reach"])
        return {"entries": entries, "nodes": nodes, "file_count": len(self.index.modules), "failed_files": self.index.failed,
                "functions": self.list_functions(), "loose": self.list_loose(nodes)}

    def list_loose(self, nodes: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
        """{파일: [{name, line, end}]} — 어느 진입점에서도 이어지지 않은 함수와 클래스. 클래스가 통째로 빠졌으면 클래스만 적습니다."""
        found: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        lost = {c.id for c in self.index.classes.values() if c.id not in nodes and not any(m in nodes for m in c.methods.values())}
        for item in [*self.index.classes.values(), *self.index.funcs.values()]:
            if isinstance(item, Class):
                if item.id not in lost or not item.methods:   # 메서드가 없는 클래스는 값의 모양만 정합니다.
                    continue
            elif (not item.first or item.id in nodes or item.parent or item.is_property or self.index.is_stub(item) or MAIN_NAME.match(item.name)
                  or re.fullmatch(r"__\w+__|constructor|[gs]et .*", item.name) or item.cls and item.cls.id in lost):
                continue
            found[item.path].append({"name": item.id.split("::", 1)[1].split("#")[0], "line": item.line, "end": item.end})
        return {path: sorted(items, key=lambda i: i["line"]) for path, items in sorted(found.items())}

    def list_functions(self) -> Dict[str, List[Tuple[int, int, str]]]:
        """{파일: [(첫 줄, 끝 줄, 함수 id)]} — 실행 기록과 오류 로그의 줄을 함수와 맞출 때 씁니다. 첫 줄은 데코레이터부터입니다."""
        found: Dict[str, List[Tuple[int, int, str]]] = {path: [] for path in self.index.modules}
        for func in self.index.funcs.values():
            if func.first:
                found[func.path].append((func.first, func.end, func.id))
        return found
