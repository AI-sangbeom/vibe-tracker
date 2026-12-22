"""오류 로그(파이썬의 Traceback · 자바스크립트의 스택)와 실행 기록을 읽어 워크플로 맵의 단계와 맞춥니다.

실행 기록은 tools/vibe_record.py(파이썬) · tools/vibe_record_web.py(브라우저)가 만든 파일입니다. 로그 · 기록은 읽어서 돌려주기만 하고 저장하지 않습니다.
장비의 코드가 이 앱이 받아 둔 코드와 조금 달라도 맞도록, 줄 번호보다 함수 이름을 먼저 봅니다.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Dict, Iterator, List, Set, Tuple
from urllib.parse import unquote

from .flow_graph import MAIN_NAME

Flow = Dict[str, Any]

MAX_ERRORS = 50
HEADER = "Traceback (most recent call last)"
COLOR = re.compile(r"\x1b\[[0-9;]*m")
FRAME = re.compile(r'File "([^"]+)", line (\d+)(?:, in (.+?))?\s*$')
STANDARD_LIB = re.compile(r"/(lib|lib64|Lib)/python\d[\d.]*/(?!(site|dist)-packages/)|^<")
PACKAGES = re.compile(r"/(?:site|dist)-packages/")

# 자바스크립트 — Node · Chrome: '    at async Camera.read (/app/src/camera.js:12:5)', Firefox · Safari: 'read@http://localhost/app.js:12:5'
JS_FRAME = re.compile(r"(?:^|\s)at (?:(?P<name>\S.*?) \()?(?P<file>[^()\s][^\s]*?|(?<=\().+?):(?P<line>\d+):\d+\)?(?: \{)?\s*$"
                      r"|(?:^|\s)(?P<name2>[^\s@]*)@(?P<file2>\S+?):(?P<line2>\d+):\d+\s*$")
JS_NATIVE = re.compile(r"(?:^|\s)at .+ \((?:<anonymous>|native|index \d+)\)\s*$|\.\.\. \d+ lines matching")
JS_ERROR = re.compile(r"(?:Uncaught |Unhandled \w+ )?(?:\(in promise\) ?)?\b(?P<type>[A-Z][\w$]*(?:Error|Exception|Rejection)|Error)\b(?: \[\w+\])?(?::\s*(?P<text>.*))?$")
# 개발 서버(Vite 등)가 바꿔서 보낸 파일
CONVERTED = re.compile(r"^(?:https?|webpack[\w-]*):.*\.(?:tsx?|jsx|mts)(?:\?|$)")
JS_PLACE = re.compile(r"[\\/]|^node:|\.(?:[cm]?[jt]sx?|html?)(?:\?.*)?$")
JS_OUTSIDE = re.compile(r"^node:|/node_modules/|/\.vite/|^<|^internal/|^(?:chrome|moz)-extension:")


class BadRecording(ValueError):
    """기록 파일의 모양이 맞지 않습니다."""


# ── 파일 · 함수 맞추기 ───────────────────────────────────────────────────────

def match_path(raw: str, functions: Dict[str, Any]) -> str:
    """로그에 적힌 경로(장비의 절대 경로 등) → 저장소의 파일. 외부 코드면 빈 글."""
    path = raw.replace("\\", "/")
    if STANDARD_LIB.search(path):
        return ""
    parts = [p for p in path.split("/") if p not in ("", ".")]
    installed = bool(PACKAGES.search(path))
    for start in range(len(parts)):      # 가장 길게 맞는 것
        candidate = "/".join(parts[start:])
        if candidate in functions and not (installed and "/" not in candidate):
            return candidate
    if not path.startswith("/") and ":" not in path:     # 폴더 안에서 실행해 앞이 잘린 경로
        tail = "/" + "/".join(parts)
        found = [p for p in functions if p.endswith(tail)]
        if len(found) == 1:
            return found[0]
    return ""


def last_name(function_id: str) -> str:
    return function_id.split("::", 1)[1].split("#")[0].rsplit(".", 1)[-1]


def match_function(path: str, name: str, line: int, functions: Dict[str, List[Tuple[int, int, str]]]) -> str:
    """그 파일의 함수 id. name 은 'read' 도 'Camera.read' 도 됩니다. 모듈 본문이면 '파일::'."""
    if name == "<module>":
        return f"{path}::"
    rows = functions.get(path, [])
    inside = [r for r in rows if r[0] <= line <= r[1]]
    if name.startswith("<"):      # 람다 · 컴프리헨션은 감싼 함수로 봅니다.
        return max(inside, key=lambda r: r[0])[2] if inside else f"{path}::"
    full = [r for r in rows if r[2].split("::", 1)[1].split("#")[0] == name]
    same = full or [r for r in rows if last_name(r[2]) == name.rsplit(".", 1)[-1]]
    if not same:
        return ""
    return min(same, key=lambda r: (not r[0] <= line <= r[1], abs(r[0] - line)))[2]


def map_ids(function_id: str, flow: Flow, classes: Dict[str, List[str]]) -> List[str]:
    """맵에서 이 함수를 나타내는 단계들. __init__ 은 클래스 단계로 나옵니다."""
    own = [function_id] if function_id in flow["nodes"] else []
    return own + classes.get(function_id, [])


def classes_by_init(flow: Flow) -> Dict[str, List[str]]:
    found: Dict[str, List[str]] = defaultdict(list)
    for node_id, node in flow["nodes"].items():
        if node.get("init"):
            found[node["init"]].append(node_id)
    return found


# ── 오류 로그 ────────────────────────────────────────────────────────────────

def match_js_path(raw: str, functions: Dict[str, Any]) -> str:
    """브라우저 · 묶는 도구의 주소도 저장소의 파일로 바꿉니다: http://localhost:5173/src/App.tsx?t=1 · webpack-internal:///./src/App.tsx"""
    if JS_OUTSIDE.search(raw):
        return ""
    path = unquote(re.sub(r"[?#].*$", "", raw))
    web = re.match(r"https?://[^/]+/(?:@fs(?=/))?", path)
    if path.startswith("webpack"):          # webpack://앱이름/./src/App.tsx
        path = re.sub(r"^webpack[\w-]*:/+", "", path).rpartition("./")[2]
    else:
        path = path[web.end():] if web else re.sub(r"^file://", "", path)
    if not path:
        return ""
    for name in (path, *([f"{path.rstrip('/')}.html", f"{path.rstrip('/')}/index.html"] if web and "." not in path.rsplit("/", 1)[-1] else [])):
        found = match_path(name, functions)
        if found:
            return found
    return ""


def match_js_function(path: str, name: str, line: int, functions: Dict[str, List[Tuple[int, int, str]]]) -> str:
    """'async Camera.read' · 'new Camera' · 'Object.save [as onSave]' → 함수 id. 이름이 없거나 맞지 않으면 그 줄을 감싼 함수."""
    name = re.sub(r" \[as .*\]$", "", re.sub(r"^(?:async\*?|global code|eval) ?", "", name))
    name = f"{name[4:]}.constructor" if name.startswith("new ") else name
    if name and "<" not in name:
        found = match_function(path, re.sub(r"^(?:Object|Function|Module|exports|module\.exports)\.", "", name), line, functions)
        if found:
            return found
    return match_function(path, "<anonymous>", line, functions)


def split_js_errors(text: str) -> List[Dict[str, Any]]:
    """[{type, message, frames, at}]. 자바스크립트는 터진 곳을 맨 위에 적으므로, 파이썬처럼 터진 곳이 마지막에 오게 뒤집습니다."""
    lines = [COLOR.sub("", line) for line in text.splitlines()]
    found: List[Dict[str, Any]] = []
    i = after = 0        # after: 앞의 오류가 끝난 줄
    while i < len(lines):
        if not JS_FRAME.search(lines[i]) or FRAME.search(lines[i]):
            i += 1
            continue
        start, frames = i, []
        while i < len(lines) and (JS_FRAME.search(lines[i]) or JS_NATIVE.search(lines[i])):
            m = JS_FRAME.search(lines[i])
            if m and JS_PLACE.search(m["file"] or m["file2"]):       # 'started at 2026-01-01T12:30:45' 같은 글은 뺍니다.
                frames.append({"file": m["file"] or m["file2"], "line": int(m["line"] or m["line2"]), "func": m["name"] or m["name2"] or "", "code": ""})
            i += 1
        if not frames:
            continue
        kind = message = ""
        for n in range(start - 1, max(after, start - 20) - 1, -1):       # 오류 글이 여러 줄이면 이름이 적힌 줄까지 올라갑니다.
            named = JS_ERROR.search(lines[n])
            if named:
                kind, message = named["type"], named["text"] or ""
                break
        if not kind and start > after:        # 이름을 바꾼 오류 (NotFound: …) 나 이름 없는 글
            own = re.search(r"(?:^|\s)([A-Z][\w$]*): (.*)$", lines[start - 1])
            kind, message = (own[1], own[2]) if own else ("Error" if len(frames) > 1 else "", lines[start - 1].strip())
        if len(frames) > 1 or kind:
            found.append({"type": kind or "Error", "message": message, "frames": frames[::-1], "at": start})
        after = i
    return found


def split_tracebacks(text: str) -> List[Dict[str, Any]]:
    """[{type, message, frames: [{file, line, func, code}], at: 로그의 줄}]. 줄마다 시각 · 서비스 이름이 붙은 로그(journalctl 등)도 읽습니다."""
    lines = [COLOR.sub("", line) for line in text.splitlines()]
    found: List[Dict[str, Any]] = []
    i = 0
    while i < len(lines):
        at = lines[i].find(HEADER)
        if at < 0:
            i += 1
            continue
        cut, begin = at, i      # 로그 앞머리의 길이, 시작한 줄
        frames: List[Dict[str, Any]] = []
        message = ""
        i += 1
        while i < len(lines):
            line = lines[i]
            frame = FRAME.search(line)
            body = line[cut:] if len(line) > cut else line.strip()
            if frame:
                frames.append({"file": frame[1], "line": int(frame[2]), "func": (frame[3] or "<module>").strip(), "code": ""})
            elif HEADER in line:
                break       # 오류 줄 없이 끊긴 로그
            elif body[:1].isspace() or not body.strip():
                if body.strip() and frames and not frames[-1]["code"] and not re.fullmatch(r"[\s~^]+", body):
                    frames[-1]["code"] = body.strip()
            else:
                message = body.strip()
                i += 1
                break
            i += 1
        if frames or message:
            kind, _, detail = message.partition(":")
            found.append({"type": kind.strip(), "message": detail.strip(), "frames": frames, "at": begin})
    return found


def read_log(text: str, flow: Flow) -> List[Dict[str, Any]]:
    """로그의 오류들. 최근 것부터이며, 같은 오류는 하나로 묶어 횟수를 셉니다."""
    functions, classes = flow["functions"], classes_by_init(flow)
    grouped: Dict[Any, Dict[str, Any]] = {}
    python = split_tracebacks(text)
    script = split_js_errors(text)
    for item in script:
        item["script"] = True
    for item in sorted(python + script, key=lambda e: -e["at"]):
        key = (item["type"], tuple((f["file"], f["line"], f["func"]) for f in item["frames"]))
        if key in grouped:
            grouped[key]["count"] += 1
            continue
        if len(grouped) >= MAX_ERRORS:
            continue
        for frame in item["frames"]:
            to_path, to_function = (match_js_path, match_js_function) if item.get("script") else (match_path, match_function)
            frame["path"] = to_path(frame["file"], functions)
            frame["id"] = to_function(frame["path"], frame["func"], frame["line"], functions) if frame["path"] else ""
            if item.get("script") and frame["id"] and CONVERTED.search(frame["file"]) and last_name(frame["id"]) not in frame["func"]:
                frame["id"] = ""      # 줄 번호로 짐작한 것인데, 브라우저가 받은 코드는 원본과 줄이 다릅니다.
            if item.get("script"):
                # 파일 맨 위의 코드와 이름 없는 함수는 파이썬과 같은 이름으로 적어, 화면이 똑같이 다루게 합니다.
                frame["func"] = "<module>" if frame["id"].endswith("::") else frame["func"] or "<anonymous>"
            frame["nodes"] = map_ids(frame["id"], flow, classes)
        grouped[key] = {"type": item["type"] or "오류", "message": item["message"][:1000], "count": 1, "frames": item["frames"]}
    return list(grouped.values())


# ── 실행 기록 ────────────────────────────────────────────────────────────────

def read_recording(data: Dict[str, Any], flow: Flow) -> Dict[str, Any]:
    if not isinstance(data, dict) or data.get("format") != "vibe-tracker-run":
        raise BadRecording("기록 도구가 만든 파일이 아닙니다.")
    try:
        return map_web_recording(data, flow) if data.get("language") == "javascript" else map_recording(data, flow)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        raise BadRecording("기록 파일이 손상되어 읽지 못했습니다.") from exc


def find_missing_steps(ids: List[str], direct: Dict[int, Dict[int, int]], flow: Flow) -> Dict[str, Any]:
    """기록에는 있는데 코드를 읽어서는 찾지 못한 단계 (설정에 적힌 이름으로 찾아 부르는 함수 등).

    {steps: {부른 것: [단계]}, nodes: {id: 맵에 새로 나올 함수}}. 단계는 처음 실행된 순서입니다. 데코레이터가 끼운 함수는 건너뛰어
    그것이 감싼 함수에 잇고, import 할 때 도는 함수는 부른 쪽이 하는 일이 아니라서 잇지 않습니다."""
    nodes, rest = flow["nodes"], flow.get("unlisted") or {}
    found: Dict[str, Any] = {"steps": {}, "nodes": {}}
    if not rest:
        return found
    classes, owner = classes_by_init(flow), rest["init_owner"]
    numbers: Dict[str, List[int]] = defaultdict(list)
    for n, fid in enumerate(ids):
        if fid:
            numbers[fid].append(n)

    known: Dict[str, Set[str]] = defaultdict(set)      # 이미 이어져 있는 단계
    for entry in flow["entries"]:
        if entry["source"]:
            known[entry["source"]].update(s["to"] for s in entry["steps"])
    starts = set(known)
    for node_id, node in nodes.items():
        known[node_id].update(s["to"] for s in node["steps"])

    def called(n: int, is_start: bool, own: Set[str], seen: Set[int], wrapped: bool = False) -> Iterator[str]:
        for b in sorted(direct.get(n, {})):
            fid = ids[b]
            if b in seen or not fid:
                continue
            if fid in rest["wrappers"]:
                yield from called(b, is_start, own, seen | {b}, True)
            elif wrapped and fid not in rest["decorated"]:
                continue        # 감싸는 함수가 따로 하는 일 (시간 재기 등)
            elif is_start and MAIN_NAME.match(last_name(fid)) and fid not in own:      # 진입점은 main 을 펼쳐 둡니다.
                yield from called(b, is_start, own, seen | {b})
            else:
                yield fid

    def target_of(fid: str) -> str:
        shown = map_ids(fid, flow, classes)
        own = owner.get(fid, fid)
        if own in shown or len(shown) != 1:
            return own if own in shown or own in rest["nodes"] else ""
        return shown[0]

    queue = list(known)
    for parent in queue:        # 새로 이은 함수도 뒤에 붙어 차례로 살펴봅니다.
        node = nodes.get(parent) or found["nodes"].get(parent)
        source = node.get("init") or parent if node else parent
        for n in numbers.get(source, ()):
            for fid in called(n, parent in starts, known[parent], {n}):
                target = target_of(fid)
                same = {fid, target, *map_ids(fid, flow, classes)}
                if not target or parent in same or fid == source or same & known[parent] or same & rest["at_import"]:
                    continue
                known[parent].add(target)
                found["steps"].setdefault(parent, []).append({"to": target, "found": True})
                new = [target]
                while new:      # 그 함수에서 이어지는 단계는 코드를 읽어 이미 알고 있습니다.
                    at = new.pop()
                    if at in nodes or at in found["nodes"] or at not in rest["nodes"]:
                        continue
                    found["nodes"][at] = rest["nodes"][at]
                    steps = [s["to"] for s in rest["nodes"][at]["steps"]]
                    known[at].update(steps)
                    queue.append(at)
                    new += steps
    return found


def map_recording(data: Dict[str, Any], flow: Flow) -> Dict[str, Any]:
    """{runs: {함수 id: 횟수 · 시간 · 오류}, edges: {부른 것: {불린 것: 횟수}}, found: 기록에서 찾아 맵에 이을 단계, extra: 그래도 맵에 없는 함수, ...}"""
    functions = flow["functions"]
    ids: List[str] = []
    for f in data["functions"]:
        path = str(f["path"])
        name = str(f["name"])
        ids.append(match_function(path, name, int(f["line"]), functions) if path in functions else "")
    direct: Dict[int, Dict[int, int]] = defaultdict(dict)
    for a, b, count in data["edges"]:
        direct[int(a)][int(b)] = int(count)
    found = find_missing_steps(ids, direct, flow)
    flow = {**flow, "nodes": {**flow["nodes"], **found["nodes"]}}
    classes = classes_by_init(flow)

    runs: Dict[str, Dict[str, Any]] = {}
    extra: List[Dict[str, Any]] = []
    for s in data["stats"]:
        n = int(s["f"])
        source = data["functions"][n]
        error = s.get("error")
        run = {
            "calls": int(s["calls"]), "seconds": float(s["seconds"]), "longest": float(s["longest"]), "errors": int(s["errors"]),
            "error": {"type": str(error[0]), "message": str(error[1]), "line": int(error[2])} if error else None,
        }
        targets = map_ids(ids[n], flow, classes)
        if ids[n]:
            runs[ids[n]] = run
        for target in targets:
            runs[target] = run
        if not targets and source["name"] != "<module>" and not MAIN_NAME.match(str(source["name"]).rsplit(".", 1)[-1]):
            # 파이썬 3.10 까지의 기록에는 클래스 이름이 빠져 있어, 코드에서 찾은 이름을 씁니다.
            extra.append({"name": ids[n].split("::", 1)[1].split("#")[0] if ids[n] else str(source["name"]), "path": str(source["path"]), "line": int(source["line"]), **run})

    # 맵에 나오지 않는 함수(감싸는 데코레이터 등)와 펼쳐 둔 main 은 건너뛰고, 그것이 부른 것을 부른 쪽에 잇습니다.
    through = {n for n, fid in enumerate(ids) if not map_ids(fid, flow, classes) or MAIN_NAME.match(last_name(fid))}

    def children(n: int, seen: Set[int]) -> Dict[int, int]:
        out: Dict[int, int] = defaultdict(int)
        for b, count in direct.get(n, {}).items():
            out[b] += count
            if b in through and b not in seen:
                for c, inner in children(b, seen | {b}).items():
                    out[c] += inner
        return out

    edges: Dict[str, Dict[str, int]] = {}
    for a in list(direct):
        for parent in {ids[a], *map_ids(ids[a], flow, classes)} - {""}:
            row = edges.setdefault(parent, {})
            for b, count in children(a, {a}).items():
                for child in map_ids(ids[b], flow, classes):
                    row[child] = row.get(child, 0) + count

    def place(n: int) -> Dict[str, Any]:
        f = data["functions"][n]
        return {"path": str(f["path"]), "func": str(f["name"]), "line": int(f["line"]), "code": "", "file": str(f["path"]),
                "id": ids[n], "nodes": map_ids(ids[n], flow, classes)}

    extra.sort(key=lambda e: -e["seconds"])
    return {
        "language": "python", "command": str(data["command"]), "commit": str(data.get("commit") or ""), "python": str(data["python"]),
        "started_at": str(data["started_at"]), "seconds": float(data["seconds"]), "ended": bool(data["ended"]),
        "runs": runs, "edges": edges, "found": found, "extra": extra[:200], "extra_count": len(extra),
        "active": [{"thread": str(a["thread"]), "frames": [place(int(n)) for n in a["stack"]]} for a in data["active"]],
        "errors": read_log("\n".join(str(u) for u in data["uncaught"]), flow),
    }


# ── 브라우저의 실행 기록 ─────────────────────────────────────────────────────

def match_web_paths(data: Dict[str, Any], functions: Dict[str, List[Tuple[int, int, str]]]) -> Dict[str, str]:
    """{기록의 주소: 저장소의 파일}. 저장소에 없는 것은 뺍니다."""
    found: Dict[str, str] = {}
    unknown: Dict[str, Set[Tuple[int, int]]] = defaultdict(set)
    for f in data["functions"]:
        raw = str(f["path"])
        if raw not in found:
            path = match_js_path(raw, functions)
            if path:
                found[raw] = path
            elif f["name"] != "<module>" and not JS_OUTSIDE.search(raw):
                unknown[raw].add((int(f["line"]), int(f["end"])))
    # '/' 처럼 주소만으로는 어느 HTML 인지 모르는 화면은, 함수들이 같은 줄에 있는 HTML 로 봅니다.
    pages = {path: {(first, end) for first, end, _ in rows} for path, rows in functions.items() if path.endswith(".html")}
    for raw, places in unknown.items():
        same = {path: len(places & rows) for path, rows in pages.items()}
        best = max(same.values(), default=0)
        likely = [path for path, n in same.items() if n == best]
        if best * 2 > len(places) and len(likely) == 1:
            found[raw] = likely[0]
    return found


def match_web_functions(ran: List[Dict[str, Any]], path: str, functions: Dict[str, List[Tuple[int, int, str]]]) -> Tuple[List[str], bool]:
    """한 파일에서 실행된 함수들 → (함수 id 들, 줄이 맵의 코드와 맞는지). 원본의 줄을 알고 있어 줄과 이름이 모두 맞는 것을 먼저 봅니다."""
    rows = functions.get(path, [])
    ids = ["" for _ in ran]
    exact = [[r for r in rows if r[1] == f["end"] and r[0] <= f["line"] <= r[0] + 3] for f in ran]

    def same_name(row: Tuple[int, int, str], name: str) -> bool:
        own = row[2].split("::", 1)[1].split("#")[0].split(".")
        return name in (own[-1], own[-2] if own[-1] == "constructor" and len(own) > 1 else own[-1])

    for i, f in enumerate(ran):
        named = [r for r in exact[i] if same_name(r, f["name"].rsplit(".", 1)[-1])]
        if named:
            ids[i] = max(named, key=lambda r: r[0])[2]
    # save = useCallback(() => …) 의 함수는 브라우저에서 이름이 없습니다. 같은 줄의 함수들 중에는 바깥 것이 먼저 나옵니다.
    taken = set(ids)
    for i, f in enumerate(ran):
        free = [r for r in exact[i] if r[2] not in taken]
        if not ids[i] and free:
            ids[i] = max(free, key=lambda r: r[0])[2]
            taken.add(ids[i])
    # 압축한 배포판은 함수가 시작하고 끝나는 줄을 정확히 몰라, 그 줄들을 감싼 가장 안쪽 함수로 봅니다. 바깥 함수가 먼저 나와 제자리를 가져갑니다.
    for i, f in enumerate(ran):
        around = [r for r in rows if r[0] <= f["line"] and f["end"] <= r[1]] if f["rough"] and not ids[i] else []
        inner = max(around, key=lambda r: r[0])[2] if around else ""
        if inner and inner not in taken:
            ids[i] = inner
            taken.add(inner)
    placed = sum(1 for fid in ids if fid)
    for i, f in enumerate(ran):       # 그 뒤로 코드가 바뀌어 줄이 다르면 이름만으로
        if not ids[i] and f["name"]:
            fid = match_function(path, f["name"], f["line"], functions)
            ids[i] = "" if fid in taken else fid
    known = sum(1 for fid in ids if fid)
    return ids, placed >= known * 0.9


def map_web_recording(data: Dict[str, Any], flow: Flow) -> Dict[str, Any]:
    """map_recording 과 같은 모양이고 found 는 비어 있습니다. 브라우저는 누가 불렀는지와 시간을 알려 주지 않아, 부른 쪽이 실행됐고 부르는 줄도
    실행됐으면(실행되지 않은 줄 목록에 없으면) 그 길로 지나간 것으로 봅니다. 횟수는 길마다가 아니라 함수의 전체 횟수입니다."""
    functions, classes, nodes = flow["functions"], classes_by_init(flow), flow["nodes"]
    paths = match_web_paths(data, functions)
    calls: Dict[int, int] = {int(s["f"]): int(s["calls"]) for s in data["stats"]}
    files: Dict[str, List[Tuple[Dict[str, Any], int]]] = defaultdict(list)
    runs: Dict[str, Dict[str, Any]] = {}

    def count(fid: str, n: int) -> None:
        run = runs.setdefault(fid, {"calls": 0, "seconds": 0.0, "longest": 0.0, "errors": 0, "error": None})
        run["calls"] += n

    for n, f in enumerate(data["functions"]):
        path = paths.get(str(f["path"]), "")
        if not path:
            continue
        if f["name"] == "<module>":
            count(f"{path}::", calls[n])
        else:
            files[path].append(({"name": str(f["name"]), "line": int(f["line"]), "column": int(f["column"]), "end": int(f["end"]), "rough": bool(f.get("rough"))}, calls[n]))

    outside: Dict[str, int] = {}     # 맵에 없는 함수 id → 줄
    in_place: Set[str] = set()       # 줄까지 맞는 파일
    for path, items in files.items():
        items.sort(key=lambda item: (item[0]["line"], item[0]["column"], -item[0]["end"]))
        ids, same = match_web_functions([f for f, _ in items], path, functions)
        if same:
            in_place.add(path)
        for (f, n), fid in zip(items, ids):
            if fid:
                count(fid, n)
            if fid and not map_ids(fid, flow, classes) and fid not in outside:       # 코드를 읽을 때 찾지 않은 것(onClick={() => …} 등)은 감싼 함수의 일부입니다.
                outside[fid] = f["line"]
    extra = [{"name": fid.split("::", 1)[1].split("#")[0], "path": fid.split("::", 1)[0], "line": line, **runs[fid]} for fid, line in outside.items()]
    for fid in list(runs):
        for target in map_ids(fid, flow, classes):
            runs[target] = runs[fid]

    skipped: Dict[str, Set[int]] = {}
    for raw, parts in data["skipped"].items():
        path = paths.get(str(raw), "")
        if path in in_place:
            lines = {line for a, b in parts for line in range(int(a), min(int(b), int(a) + 100_000) + 1)}
            skipped[path] = skipped[path] & lines if path in skipped else lines       # 주소가 달라도 같은 파일이면 한 번이라도 실행된 줄은 뺍니다.

    edges: Dict[str, Dict[str, int]] = {}

    def link(parent: str, path: str, steps: List[Dict[str, Any]]) -> None:
        if parent in runs:
            edges[parent] = {s["to"]: runs[s["to"]]["calls"] for s in steps if s["to"] in runs
                             and (s.get("times", 1) > 1 or s["line"] not in skipped.get(path, ()))}
    for fid, node in nodes.items():
        link(fid, node["path"], node["steps"])
    for entry in flow["entries"]:
        if entry["source"]:
            link(entry["source"], entry["path"], entry["steps"])

    extra.sort(key=lambda e: -e["calls"])
    return {
        "language": "javascript", "command": str(data["command"]), "commit": str(data.get("commit") or ""), "browser": str(data["browser"]),
        "started_at": str(data["started_at"]), "seconds": float(data["seconds"]), "ended": bool(data["ended"]),
        "runs": runs, "edges": edges, "found": {"steps": {}, "nodes": {}}, "extra": extra[:200], "extra_count": len(extra), "active": [],
        "errors": read_log("\n".join(str(u) for u in data["uncaught"]), flow),
    }
