"""브라우저 화면의 실행 기록(tools/vibe_record_web.py)과 그것을 맵에 맞추는 부분(tracker/run_trace.py)의 시험.

크롬이 있으면 임시 폴더의 작은 화면을 창 없이 열어 진짜로 기록하고, 횟수를 답과 비교합니다.
실행: python -m unittest discover -s tests
"""

import functools
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracker import code_flow, flow_js, run_trace

TOOL = Path(__file__).resolve().parent.parent / "tracker" / "tools" / "vibe_record_web.py"
spec = importlib.util.spec_from_file_location("vibe_record_web", TOOL)
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)


def ran(name, *ranges):
    return {"functionName": name, "ranges": [{"startOffset": a, "endOffset": b, "count": n} for a, b, n in ranges]}


class RecorderPartsTest(unittest.TestCase):
    def script(self, source, source_map=None, **event):
        found = web.Script({"url": "http://localhost/a/b.js?t=1", "sourceMapURL": "", **event})
        found.source = source
        if source_map:
            found.map_url = "data:application/json;base64," + web.base64.b64encode(json.dumps(source_map).encode()).decode()
        return found

    def test_the_innermost_count_decides_what_ran(self):
        whole, inner = ran("", (0, 100, 1)), ran("f", (10, 50, 2), (20, 30, 0))
        self.assertEqual(web.ran_parts([whole, inner, ran("g", (60, 70, 0))]), [(0, 20), (30, 60), (70, 100)])
        self.assertEqual(web.rest([(2, 4), (6, 8)], 10), [(0, 2), (4, 6), (8, 10)])

    def test_lines_and_calls_without_a_source_map(self):
        source = "function a() {\n  if (x) {\n    b();\n  }\n}\n\na(); a();\n"
        found = self.script(source, startLine=10, startColumn=4)       # HTML 안의 <script>
        end = source.index("}\n\n") + 1
        skipped = (source.index("{\n    b"), source.index("  }\n") + 3)
        found.add([ran("", (0, len(source), 1)), ran("a", (0, end, 2), (*skipped, 0))])
        found.add([ran("a", (0, end, 3), (*skipped, 0))])
        self.assertEqual(list(found.functions()), [("http://localhost/a/b.js", "a", 11, 4, 15, True, 5)])
        self.assertEqual(found.lines(), {"http://localhost/a/b.js": {11: True, 12: True, 13: False, 14: False, 15: True, 17: True}})

    def test_source_map_leads_back_to_the_original_line(self):
        # 받은 코드 한 줄에 원본의 3줄과 5줄이 들어 있습니다. 이모지는 브라우저가 두 칸으로 셉니다.
        found = self.script("'😀';function save(){go()}", {"version": 3, "sources": ["../src/App.tsx"], "names": [], "mappings": "AAAA,KAEA,gBAEE,KAAA", "sourcesContent": ["'😀'\n\nfunction save() {\n\n  go() }\n"]})
        found.add([ran("", (0, 26, 1)), ran("save", (5, 26, 1))])
        [(path, name, line, _, end, _, count)] = found.functions()
        self.assertEqual((path, name, line, end, count), ("http://localhost/src/App.tsx", "save", 3, 5, 1))

    def test_a_missing_source_map_is_not_fatal(self):
        found = self.script("function a(){}", sourceMapURL="https://elsewhere.example/a.map")
        found.add([ran("a", (0, 14, 1))])
        with mock.patch.object(web, "say") as say:       # 다른 서버에서는 받지 않습니다.
            self.assertEqual([f[1] for f in found.functions()], ["a"])
        self.assertIn("소스맵을 읽지 못했습니다", say.call_args[0][0])

    def test_addresses_do_not_keep_secrets(self):
        self.assertEqual(web.place_of("https://me:pw@host:81/a/b.js?token=1#x"), "https://host:81/a/b.js")

    def test_code_from_outside_is_left_out(self):
        for url in ("http://x/node_modules/react/index.js", "http://x/@vite/client", "chrome-extension://a/b.js", "extensions::utils", "chrome-error://chromewebdata/", "vibe-record:leave"):
            self.assertTrue(web.OUTSIDE.search(url), url)
        self.assertFalse(web.OUTSIDE.search("http://x/src/App.tsx"))


class WebRecordingTest(unittest.TestCase):
    def setUp(self):
        if flow_js.missing():
            self.skipTest("tree-sitter 가 없습니다 (Python 3.10 이상에서 pip install -r requirements.txt)")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def read(self, files):
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)
        self.flow = code_flow.build_flow(self.repo)

    def recording(self, path, functions, skipped=(), **more):
        rows = [("<module>", 1, 1, 1), *functions]
        return {"format": "vibe-tracker-run", "version": 1, "language": "javascript", "command": "http://localhost/", "commit": "", "browser": "Chrome 1",
                "started_at": "", "seconds": 1, "ended": True, "uncaught": [], "skipped": {path: [list(s) for s in skipped]},
                "functions": [{"path": path, "name": name, "line": line, "column": 0, "end": end, **more} for name, line, end, _ in rows],
                "stats": [{"f": n, "calls": row[3]} for n, row in enumerate(rows)]}

    def calls(self, found):
        return {fid.split("::")[1]: run["calls"] for fid, run in found["runs"].items() if not fid.endswith("::")}

    APP = {
        "web/src/App.tsx": """
            import { useCallback } from 'react';
            export function App() {
              const save = useCallback(() => {
                send();
              }, []);
              if (never) {
                send();
              }
              return <a onClick={save} onBlur={() => blur()} />;
            }
            function send() {}
            class Box {
              constructor() { send(); }
              open() { send(); }
            }
            new Box().open();
            App();
        """,
    }
    RAW = "http://localhost:5173/src/App.tsx"

    def test_functions_are_matched_by_line_and_name(self):
        self.read(self.APP)
        found = run_trace.read_recording(self.recording(self.RAW, [
            ("App", 2, 10, 2), ("", 3, 5, 4), ("onBlur", 9, 9, 7), ("send", 11, 11, 5), ("Box", 13, 13, 1), ("open", 14, 14, 1)], [(6, 8)]), self.flow)
        self.assertEqual(self.calls(found), {"App": 2, "App.save": 4, "send": 5, "Box.constructor": 1, "Box": 1, "Box.open": 1})
        self.assertEqual((found["extra"], found["active"], found["language"]), ([], [], "javascript"))
        edges = {k.split("::")[1]: {c.split("::")[1]: n for c, n in v.items()} for k, v in found["edges"].items()}
        self.assertEqual(edges["App"], {"App.save": 4}, "실행되지 않은 줄의 send() 로는 지나가지 않음")
        self.assertEqual(edges["App.save"], {"send": 5})
        self.assertEqual(edges[""], {"Box": 1, "Box.open": 1, "App": 2})

    def test_changed_code_is_matched_by_name_and_lines_are_not_trusted(self):
        self.read(self.APP)
        found = run_trace.read_recording(self.recording(self.RAW, [("App", 40, 51, 1), ("send", 60, 60, 2)], [(1, 90)]), self.flow)
        self.assertEqual(self.calls(found), {"App": 1, "send": 2})
        self.assertIn("web/src/App.tsx::send", found["edges"]["web/src/App.tsx::App"])

    def test_minified_code_is_matched_by_the_lines_inside(self):
        self.read(self.APP)
        found = run_trace.read_recording(self.recording(self.RAW, [("", 2, 9, 1), ("", 4, 4, 3), ("", 9, 9, 8), ("open", 12, 12, 6)], rough=True), self.flow)
        self.assertEqual(self.calls(found), {"App": 1, "App.save": 3, "Box.open": 6})

    def test_page_at_the_root_is_recognized_by_its_functions(self):
        self.read({"static/a.html": "<script>\nfunction one() {}\nfunction two() {}\none(); two();\n</script>\n",
                   "static/b.html": "<script>\n\nfunction one() {}\none();\n</script>\n"})
        found = run_trace.read_recording(self.recording("http://localhost:8000/", [("one", 2, 2, 1), ("two", 3, 3, 2)]), self.flow)
        self.assertEqual({fid: run["calls"] for fid, run in found["runs"].items()}, {"static/a.html::": 1, "static/a.html::one": 1, "static/a.html::two": 2})

    def test_code_outside_the_repository_is_ignored(self):
        self.read(self.APP)
        found = run_trace.read_recording(self.recording("https://cdn.example.com/lib.js", [("send", 1, 2, 3)]), self.flow)
        self.assertEqual((found["runs"], found["extra"]), ({}, []))

    def test_broken_recordings_are_refused(self):
        self.read(self.APP)
        for change in ({"functions": [1]}, {"skipped": []}, {"stats": [{"f": 0}]}, {"browser": None, "seconds": "x"}):
            with self.assertRaises(run_trace.BadRecording, msg=change):
                run_trace.read_recording({**self.recording(self.RAW, []), **change}, self.flow)

    @unittest.skipUnless(web.find_browser(), "크롬이 없습니다")
    def test_records_a_real_page(self):
        self.read({
            "web/first.html": """
                <meta charset="utf-8"><title>첫 화면</title>
                <script src="/tool.js?v=1"></script>
                <script>
                  const word = '😀'; function start() { helper(); debugger; }
                  start(); start();
                  if (word === 'x') {
                    never();
                  }
                  function never() {}
                  setTimeout(() => { helper(); location.href = '/second.html?token=SECRET'; }, 100);
                </script>
            """,
            "web/second.html": """
                <meta charset="utf-8">
                <script src="/tool.js?v=1"></script>
                <script>
                  const again = async () => { await null; helper(); };
                  again();
                  setTimeout(() => { fail(); }, 50);
                  setTimeout(() => { helper(); document.title = 'done'; }, 100);
                  function fail() {
                    throw new TypeError('안 됨');
                  }
                </script>
            """,
            "web/tool.js": "function helper() {\n  return 1;\n}\n",
        })

        class Quiet(SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(self.repo / "web")))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        out = self.tmp / "run.json"
        process = subprocess.Popen([sys.executable, "-B", str(TOOL), "--browser-option=--headless=new", "-o", str(out),
                                    f"http://127.0.0.1:{server.server_port}/first.html?token=SECRET"], stderr=subprocess.PIPE, text=True, cwd=self.tmp)
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.terminate)
        line = process.stderr.readline()
        if "기록을 시작합니다" not in line:
            self.skipTest(f"이 환경에서는 브라우저가 뜨지 않습니다: {line}{process.stderr.read()}")
        web.time.sleep(2.5)
        process.terminate()       # Ctrl+C 와 같은 길로 끝납니다.
        self.assertEqual(process.wait(20), 0)
        text = out.read_text(encoding="utf-8")
        self.assertNotIn("SECRET", text)
        found = run_trace.read_recording(json.loads(text), self.flow)
        self.assertEqual({fid: run["calls"] for fid, run in found["runs"].items() if not fid.endswith("::")}, {
            "web/first.html::start": 2, "web/second.html::again": 1, "web/second.html::fail": 1, "web/tool.js::helper": 5})
        self.assertEqual(set(found["edges"]["web/first.html::"]), {"web/first.html::start", "web/tool.js::helper"})
        [error] = found["errors"]
        self.assertEqual((error["type"], error["message"], error["frames"][-1]["id"]), ("TypeError", "안 됨", "web/second.html::fail"))
        self.assertTrue(re.match(r"\S+ \d+$", found["browser"]), found["browser"])


if __name__ == "__main__":
    unittest.main()
