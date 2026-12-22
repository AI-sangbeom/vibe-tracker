#!/usr/bin/env python3
"""프로그램을 실행하면서 저장소의 어느 함수를 지나갔는지 기록합니다 — Vibe Tracker 의 워크플로 맵용.

    python vibe_record.py scripts/run.py --옵션 ...      평소 명령에서 python 뒤에 이 파일만 끼웁니다
    python vibe_record.py -m 패키지.모듈 ...
    python vibe_record.py -m streamlit run scripts/app.py       streamlit run scripts/app.py 대신
    python vibe_record.py -o 기록.json --root 저장소 scripts/run.py ...

끝나면(Ctrl+C 로 멈춰도) 지금 폴더에 vibe_run_*.json 이 생깁니다. 그 파일을 워크플로 맵의 '디버깅'에 올리세요.
10초마다 중간 저장하므로 갑자기 꺼져도 그때까지의 기록이 남습니다.

남기는 것: 저장소 함수별 실행 횟수 · 걸린 시간 · 오류, 누가 누구를 불렀는지, 끝날 때 있던 자리, 처리되지 않은 오류의 Traceback.
남기지 않는 것: 인자와 변수의 값, 명령에 붙인 옵션. 오류 메시지는 남으므로 거기 든 값은 들어갈 수 있습니다.
함수를 부를 때마다 기록하므로 프로그램이 느려집니다 (파이썬 3.12 부터는 훨씬 덜함). 따로 띄운 자식 프로세스는 기록하지 않습니다.

이 파일 하나만 있으면 되고 다른 패키지는 필요 없습니다. 파이썬 3.8 이상.
"""

import argparse
import atexit
import importlib.util
import json
import os
import runpy
import signal
import subprocess
import sys
import threading
import time
import traceback
import types

SAVE_EVERY = 10.0
SKIPPED_FOLDERS = {"node_modules", "vendor", "thirdparty", "third_party", "site-packages", "dist-packages", ".venv", "venv"}
OPTIMIZED = 0x1
GENERATOR = 0x20 | 0x80 | 0x200        # 제너레이터 · 코루틴 · 비동기 제너레이터
FLOW_ERRORS = ("StopIteration", "StopAsyncIteration", "GeneratorExit", "SystemExit", "KeyboardInterrupt")   # 오류가 아니라 흐름을 정하는 예외
THIS_FILE = os.path.realpath(__file__)
clock = time.perf_counter

# 함수별 기록의 자리
CALLS, DEPTH, SECONDS, LONGEST, ERRORS, LAST_ERROR = range(6)


class ThreadLog:
    """스레드 하나의 기록. 그 스레드만 쓰므로 잠그지 않습니다."""

    def __init__(self):
        self.thread = threading.current_thread()
        self.stack = []     # [(함수 번호, 들어온 시각)]
        self.stats = {}     # 함수 번호 → [횟수, 겹친 깊이, 시간, 가장 긴 한 번, 오류 수, 마지막 오류]
        self.edges = {}     # (부른 함수, 불린 함수) → 횟수


class Recorder:
    def __init__(self, root, script, out, command, others=()):
        self.root = os.path.realpath(root)
        self.scripts = {os.path.realpath(path) for path in (script, *others)}
        self.out = os.path.abspath(out)
        self.command = command
        self.pid = os.getpid()
        self.functions = []    # [(저장소 안 경로, 이름, 줄)]
        self.known = {}        # id(code) → 함수 번호, 저장소 밖이면 -1. code 는 비교가 느려 id 를 씁니다.
        self.kept = []         # id 가 다시 쓰이지 않게 code 를 붙잡아 둡니다.
        self.files = {}
        self.logs = []
        self.uncaught = []
        self.local = threading.local()
        self.lock = threading.RLock()    # 저장하는 도중 신호가 와서 다시 저장해도 멈추지 않게
        self.commit = git_head(self.root)
        self.started_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.started = clock()

    # 어느 함수인지

    def repo_path(self, filename):
        """코드 파일 → 저장소 안 경로. 저장소의 코드가 아니면 빈 글."""
        if filename not in self.files:
            self.files[filename] = self._repo_path(filename)
        return self.files[filename]

    def _repo_path(self, filename):
        if filename.startswith("<"):
            return ""
        full = os.path.realpath(filename)
        if full == THIS_FILE:
            return ""
        parts = full.replace("\\", "/").split("/")
        for folder in ("site-packages", "dist-packages"):
            if folder in parts:    # 저장소를 설치해서 쓰는 경우. 같은 파일이 저장소에도 있으면 그 파일로 봅니다.
                rel = "/".join(parts[parts.index(folder) + 1:])
                return rel if "/" in rel and os.path.isfile(os.path.join(self.root, rel)) else ""
        if not full.startswith(self.root.rstrip(os.sep) + os.sep):
            return ""
        rel = os.path.relpath(full, self.root).replace("\\", "/")
        return "" if SKIPPED_FOLDERS.intersection(rel.split("/")[:-1]) else rel

    def number(self, code):
        found = self.known.get(id(code))
        return self._register(code) if found is None else found

    def _register(self, code):
        path = self.repo_path(code.co_filename)
        name = code.co_name
        if name.startswith("<"):   # 컴프리헨션 · 람다는 감싼 함수의 일부로 봅니다. 모듈 본문은 실행한 파일만 셉니다.
            keep = name == "<module>" and path and os.path.realpath(code.co_filename) in self.scripts
        else:
            keep = bool(path) and bool(code.co_flags & OPTIMIZED)    # 클래스 본문에는 이 표시가 없습니다.
        with self.lock:
            if id(code) not in self.known:
                self.kept.append(code)
                if keep:
                    self.functions.append((path, getattr(code, "co_qualname", name).replace(".<locals>", ""), code.co_firstlineno))
                self.known[id(code)] = len(self.functions) - 1 if keep else -1
            return self.known[id(code)]

    # 드나들 때

    def log(self):
        try:
            return self.local.log
        except AttributeError:
            log = self.local.log = ThreadLog()
            with self.lock:
                self.logs.append(log)
            return log

    def enter(self, n, new_call):
        log = self.log()
        stat = log.stats.get(n)
        if stat is None:
            stat = log.stats[n] = [0, 0, 0.0, 0.0, 0, None]
        stack = log.stack
        if new_call:
            stat[CALLS] += 1
            if stack:
                edge = (stack[-1][0], n)
                log.edges[edge] = log.edges.get(edge, 0) + 1
        stat[DEPTH] += 1
        stack.append((n, clock()))

    def leave(self, n, error=None):
        now = clock()
        log = self.log()
        stack = log.stack
        if not any(item[0] == n for item in reversed(stack)):
            return   # 기록을 시작하기 전에 들어간 함수
        while stack:
            at, since = stack.pop()
            stat = log.stats[at]
            stat[DEPTH] -= 1
            spent = now - since
            if not stat[DEPTH]:     # 자기를 다시 부른 함수의 시간을 두 번 더하지 않게
                stat[SECONDS] += spent
            if spent > stat[LONGEST]:
                stat[LONGEST] = spent
            if at == n:
                if error:
                    stat[ERRORS] += 1
                    stat[LAST_ERROR] = error
                return

    # 켜기

    def start(self):
        if sys.version_info >= (3, 12):
            self._start_monitoring()
        else:
            self._start_profile()

    def _start_monitoring(self):
        """저장소 밖의 코드는 한 번 보고 꺼서(DISABLE), 거의 느려지지 않습니다."""
        mon = sys.monitoring
        tool = next(i for i in (2, 3, 4, 1, 0, 5) if mon.get_tool(i) is None)
        mon.use_tool_id(tool, "vibe_record")
        number, enter, leave, known, off = self.number, self.enter, self.leave, self.known, mon.DISABLE

        def on_start(code, offset):
            n = number(code)
            if n < 0:
                return off
            enter(n, True)

        def on_resume(code, offset):
            n = number(code)
            if n < 0:
                return off
            enter(n, False)

        def on_leave(code, offset, value):
            n = number(code)
            if n < 0:
                return off
            leave(n)

        def on_throw(code, offset, exc):      # 이 둘은 끌 수 없는 이벤트입니다.
            n = known.get(id(code), -1)
            if n >= 0:
                enter(n, False)

        def on_unwind(code, offset, exc):
            n = known.get(id(code), -1)
            if n >= 0:
                kind = type(exc).__name__
                tb = exc.__traceback__
                leave(n, None if kind in FLOW_ERRORS else (kind, short(exc), tb.tb_lineno if tb else 0))

        ev = mon.events
        for event, callback in ((ev.PY_START, on_start), (ev.PY_RESUME, on_resume), (ev.PY_RETURN, on_leave),
                                (ev.PY_YIELD, on_leave), (ev.PY_THROW, on_throw), (ev.PY_UNWIND, on_unwind)):
            mon.register_callback(tool, event, callback)
        mon.set_events(tool, ev.PY_START | ev.PY_RESUME | ev.PY_RETURN | ev.PY_YIELD | ev.PY_THROW | ev.PY_UNWIND)

    def _start_profile(self):
        import opcode
        normal = {opcode.opmap[name] for name in ("RETURN_VALUE", "YIELD_VALUE", "YIELD_FROM", "SEND") if name in opcode.opmap}
        resume = opcode.opmap.get("RESUME")    # 3.11: 함수에 들어설 때와 이어서 돌 때의 명령. 뒤따르는 값이 0 이면 처음입니다.
        known, register, enter, leave = self.known, self._register, self.enter, self.leave
        bytecode = {}

        def op_at(code, at):
            data = bytecode.get(id(code))
            if data is None:    # 3.11 에서는 읽을 때마다 새로 만들어 느립니다.
                data = bytecode[id(code)] = code.co_code
            return data[at] if 0 <= at < len(data) else -1

        def is_first(code, at):
            """제너레이터가 처음 도는 것인지, 멈췄다가 이어서 도는 것인지"""
            return at < 0 or (op_at(code, at) == resume and op_at(code, at + 1) == 0)

        def profile(frame, event, arg):
            if event == "call":
                code = frame.f_code
                n = known.get(id(code))
                if n is None:
                    n = register(code)
                if n >= 0:
                    enter(n, not code.co_flags & GENERATOR or is_first(code, frame.f_lasti))
            elif event == "return":
                code = frame.f_code
                n = known.get(id(code), -1)
                if n >= 0:
                    # 값 없이 끝났고 마지막 명령이 return · yield 가 아니면 오류로 빠져나간 것입니다. 종류는 알 수 없습니다.
                    failed = arg is None and op_at(code, frame.f_lasti) not in normal
                    leave(n, ("", "", frame.f_lineno) if failed else None)

        threading.setprofile(profile)
        sys.setprofile(profile)

    # 저장

    def save(self, ended=False):
        if os.getpid() != self.pid:
            return    # fork 한 자식 프로세스
        with self.lock:
            data = self._collect(ended)
            part = "%s.part" % self.out
            with open(part, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(part, self.out)

    def _collect(self, ended):
        now = clock()
        total, edges, active = {}, {}, []
        for log in list(self.logs):
            stack = list(log.stack)
            for n, stat in list(log.stats.items()):
                to = total.setdefault(n, [0, 0, 0.0, 0.0, 0, None])
                to[CALLS] += stat[CALLS]
                to[SECONDS] += stat[SECONDS]
                to[LONGEST] = max(to[LONGEST], stat[LONGEST])
                to[ERRORS] += stat[ERRORS]
                to[LAST_ERROR] = stat[LAST_ERROR] or to[LAST_ERROR]
            seen = set()
            for n, since in stack:    # 아직 끝나지 않은 함수
                if n in total and n not in seen:
                    seen.add(n)
                    total[n][SECONDS] += now - since
                    total[n][LONGEST] = max(total[n][LONGEST], now - since)
            for edge, count in list(log.edges.items()):
                edges[edge] = edges.get(edge, 0) + count
            if stack:
                active.append({"thread": log.thread.name, "stack": [n for n, _ in stack]})
        self._merge_finished_threads()
        return {
            "format": "vibe-tracker-run", "version": 1, "command": self.command, "commit": self.commit,
            "python": "%d.%d" % sys.version_info[:2], "started_at": self.started_at, "seconds": round(now - self.started, 3), "ended": ended,
            "functions": [{"path": p, "name": name, "line": line} for p, name, line in list(self.functions)],
            "stats": [{"f": n, "calls": s[CALLS], "seconds": round(s[SECONDS], 6), "longest": round(s[LONGEST], 6), "errors": s[ERRORS],
                       "error": list(s[LAST_ERROR]) if s[LAST_ERROR] else None} for n, s in sorted(total.items())],
            "edges": [[a, b, count] for (a, b), count in sorted(edges.items())],
            "active": active, "uncaught": self.uncaught[-20:],
        }

    def _merge_finished_threads(self):
        """요청마다 스레드를 만드는 프로그램에서 기록이 끝없이 쌓이지 않게, 끝난 스레드들을 하나로 합칩니다."""
        finished = [log for log in self.logs if not log.thread.is_alive()]
        if len(finished) < 2:
            return
        first = finished[0]
        for log in finished[1:]:
            for n, stat in log.stats.items():
                to = first.stats.setdefault(n, [0, 0, 0.0, 0.0, 0, None])
                to[CALLS] += stat[CALLS]
                to[SECONDS] += stat[SECONDS]
                to[LONGEST] = max(to[LONGEST], stat[LONGEST])
                to[ERRORS] += stat[ERRORS]
                to[LAST_ERROR] = stat[LAST_ERROR] or to[LAST_ERROR]
            for edge, count in log.edges.items():
                first.edges[edge] = first.edges.get(edge, 0) + count
            self.logs.remove(log)
        first.stack = []

    def save_safely(self, ended=False):
        try:
            self.save(ended)
            return True
        except Exception as exc:    # 기록 때문에 프로그램이 멈추면 안 됩니다.
            print("[vibe-record] 저장하지 못했습니다: %s" % exc, file=sys.stderr)
            return False

    def finish(self):
        if os.getpid() == self.pid and self.save_safely(ended=True):
            print("[vibe-record] 저장했습니다: %s" % self.out, file=sys.stderr, flush=True)


def short(exc):
    try:
        return str(exc)[:300]
    except Exception:
        return ""


def git_head(root):
    try:
        done = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
        return done.stdout.decode().strip()
    except Exception:
        return ""


def find_root(script):
    """실행하는 파일이 든 git 저장소. 없으면 지금 폴더."""
    folder = os.path.dirname(os.path.realpath(script))
    while True:
        if os.path.exists(os.path.join(folder, ".git")):
            return folder
        up = os.path.dirname(folder)
        if up == folder:
            return os.getcwd()
        folder = up


def install_exits(recorder):
    """어떻게 끝나도 저장되게 합니다: 정상 종료 · 오류 · Ctrl+C 는 atexit, 나머지는 아래에서."""
    atexit.register(recorder.finish)     # 데몬이 아닌 스레드가 모두 끝난 뒤에 불립니다.

    leave_now = os._exit

    def save_and_leave(status):          # atexit 을 건너뛰고 바로 끝내는 프로그램
        recorder.finish()
        leave_now(status)
    os._exit = save_and_leave

    def on_terminate(number, frame):     # 프로그램이 자기 처리를 등록하면 그것이 이 자리를 대신합니다.
        recorder.finish()
        signal.signal(number, signal.SIG_DFL)
        os.kill(os.getpid(), number)
    if signal.getsignal(signal.SIGTERM) == signal.SIG_DFL:
        signal.signal(signal.SIGTERM, on_terminate)

    def keep_saving():
        while True:
            time.sleep(SAVE_EVERY)
            recorder.save_safely()
    threading.Thread(target=keep_saving, name="vibe-record", daemon=True).start()

    show = threading.excepthook

    def on_thread_error(args):
        if args.exc_type is not SystemExit:
            recorder.uncaught.append("".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
        show(args)
    threading.excepthook = on_thread_error


def run(target, is_module, script, recorder):
    try:
        if is_module:
            recorder.start()
            runpy.run_module(target, run_name="__main__", alter_sys=True)
        else:
            with open(script, "rb") as f:
                code = compile(f.read(), script, "exec")
            main = types.ModuleType("__main__")
            main.__file__ = script
            main.__builtins__ = __builtins__
            sys.modules["__main__"] = main
            recorder.start()
            exec(code, main.__dict__)
        recorder.save_safely()    # 다른 스레드가 남아 있으면 프로그램은 아직 끝나지 않습니다.
    except SystemExit:
        raise
    except BaseException as exc:
        tb = exc.__traceback__
        while tb and (tb.tb_frame.f_code.co_filename.startswith("<frozen") or os.path.realpath(tb.tb_frame.f_code.co_filename) in (THIS_FILE, os.path.realpath(runpy.__file__))):
            tb = tb.tb_next    # 이 도구의 줄은 오류 내용에서 뺍니다.
        if not isinstance(exc, KeyboardInterrupt):
            recorder.uncaught.append("".join(traceback.format_exception(type(exc), exc, tb)))
        sys.excepthook(type(exc), exc.with_traceback(tb), tb)
        recorder.save_safely()
        sys.exit(130 if isinstance(exc, KeyboardInterrupt) else 1)


def main():
    parser = argparse.ArgumentParser(prog="vibe_record.py", description="프로그램이 지나간 함수를 기록합니다 (Vibe Tracker 워크플로 맵용)")
    parser.add_argument("-o", "--out", help="기록 파일 (기본: 지금 폴더의 vibe_run_*.json)")
    parser.add_argument("--root", help="저장소 폴더 (기본: 실행하는 파일이 든 git 저장소)")
    parser.add_argument("-m", dest="module", action="store_true", help="파일 대신 모듈을 실행")
    parser.add_argument("target", help="실행할 파일 또는 모듈")
    parser.add_argument("args", nargs=argparse.REMAINDER, help="프로그램에 그대로 넘길 옵션")
    options = parser.parse_args()

    if options.module:
        sys.path[0] = os.getcwd()
        spec = importlib.util.find_spec(options.target)
        if spec and spec.submodule_search_locations:
            spec = importlib.util.find_spec(options.target + ".__main__")
        if not spec or not spec.origin:
            parser.error("모듈을 찾지 못했습니다: %s" % options.target)
        script = spec.origin
    else:
        script = os.path.abspath(options.target)
        if not os.path.isfile(script):
            parser.error("파일을 찾지 못했습니다: %s" % options.target)
        sys.path[0] = os.path.dirname(os.path.realpath(script))
    sys.argv = [script if options.module else options.target] + options.args

    name = os.path.splitext(os.path.basename(script if not options.module else options.target.replace(".", "_")))[0]
    out = options.out or "vibe_run_%s_%s.json" % (name, time.strftime("%Y%m%d-%H%M%S"))
    # 다른 도구가 대신 실행해 주는 파일 (-m streamlit run scripts/app.py). 이것의 모듈 본문도 실행한 파일로 셉니다.
    others = [a for a in options.args if a.endswith(".py") and os.path.isfile(a)] if options.module else []
    recorder = Recorder(options.root or find_root(script), script, out, ("-m " if options.module else "") + options.target, others)
    recorder.save()     # 저장할 수 없는 폴더라면 프로그램을 시작하기 전에 알 수 있게
    install_exits(recorder)
    print("[vibe-record] 기록을 시작합니다. 저장소: %s" % recorder.root, file=sys.stderr, flush=True)
    run(options.target, options.module, script, recorder)


if __name__ == "__main__":
    main()
