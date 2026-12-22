"""자바스크립트 · 타입스크립트의 실행 흐름(tracker/flow_js.py)과 오류 로그 시험. 임시 폴더에 작은 저장소를 만들어 읽습니다.

실행: python -m unittest discover -s tests
"""

import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracker import code_flow, flow_js, js_tree, run_trace, work_folder


class JsTestCase(unittest.TestCase):
    def setUp(self):
        if flow_js.missing():
            self.skipTest("tree-sitter 가 없습니다 (Python 3.10 이상에서 pip install -r requirements.txt)")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def read(self, files):
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text), encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)
        self.flow = code_flow.build_flow(self.repo)
        return self.flow

    def entry(self, name):
        return next(e for e in self.flow["entries"] if e["name"] == name)

    def steps(self, items):
        return [self.flow["nodes"][s["to"]]["name"] for s in items]

    def node(self, name):
        return next(n for n in self.flow["nodes"].values() if n["name"] == name)

    def step(self, items, name):
        """그 단계에 붙은 표시"""
        found = next(s for s in items if self.flow["nodes"][s["to"]]["name"] == name)
        return {k: v for k, v in found.items() if k not in ("to", "line")}


class JsFlowTest(JsTestCase):
    def test_follows_imports_classes_and_order(self):
        self.read({
            "main.ts": """
                // 실행 도구. 자세한 설명
                import { Camera } from './lib/camera.js';
                import save, { log as note } from '@/save';

                async function main() {
                  const camera = new Camera('a');
                  const shots = await camera.read();
                  note();
                  save(shots);
                }
                main();
            """,
            "lib/camera.ts": """
                class Base { close() { release(); } }
                /** 카메라 한 대 */
                export class Camera extends Base {
                  private driver = new Driver();
                  constructor(name: string) { super(); connect(name); }
                  /**
                   * 한 장 읽음. 느림
                   * @returns 사진
                   */
                  read() { this.close(); return this.driver.grab(); }
                }
                class Driver { grab() { return decode(); } }
                function decode() {}
                function connect(name: string) {}
                function release() {}
            """,
            "save.ts": "export const log = () => {};\nexport default function (x) { write(x); }\nconst write = (x) => {};\n",
            "tsconfig.json": '{\n  // 별명\n  "compilerOptions": { "baseUrl": ".", "paths": { "@/*": ["./*"], }, },\n}',
        })
        entry = self.entry("main.ts")
        self.assertEqual(entry["title"], "실행 도구")
        self.assertEqual(self.steps(entry["steps"]), ["Camera", "Camera.read", "log", "save"])
        self.assertEqual((self.node("Camera")["title"], self.node("Camera.read")["title"]), ("카메라 한 대", "한 장 읽음"))
        self.assertEqual(self.steps(self.node("Camera")["steps"]), ["connect"])
        self.assertEqual(self.steps(self.node("Camera.read")["steps"]), ["Base.close", "Driver.grab"])
        self.assertEqual(self.steps(self.node("save")["steps"]), ["write"])
        self.assertEqual(self.flow["languages"], {"JavaScript · TypeScript": 3})

    def test_marks_when_a_step_runs(self):
        self.read({"run.js": """
            const a = () => {}, b = () => {}, c = () => {}, d = () => {}, e = () => {}, f = () => {}, g = () => {}, h = () => {}, k = () => {}, m = () => {};
            if (process.argv.length > 2) a(); else b();
            for (const x of [1]) c();
            [1, 2].forEach(x => d(x));
            setTimeout(() => e(), 10);
            button.addEventListener('click', f);
            button.onclick = m;
            try { g(); } catch (err) { h(); }
            ready && k();
        """})
        items = self.entry("run.js")["steps"]
        marks = {name: self.step(items, name) for name in "abcdefghkm"}
        self.assertEqual(marks, {
            "a": {"when": "process.argv.length > 2"}, "b": {"unless": "process.argv.length > 2"}, "c": {"loop": True}, "d": {"loop": True},
            "e": {"how": "background"}, "f": {"how": "callback"}, "g": {}, "h": {"phase": "error"}, "k": {"when": "ready"}, "m": {"how": "callback"},
        })

    def test_components_hooks_and_handlers(self):
        self.read({
            "src/main.tsx": "import { createRoot } from 'react-dom/client';\nimport App from './App';\ncreateRoot(root).render(<App />);\n",
            "src/App.tsx": """
                import { useStore } from './store';
                import { memo, useCallback } from 'react';
                const Row = memo(function Row({ item }) { return <li>{format(item)}</li>; });
                const format = (x) => String(x);
                export default function App() {
                  const { save } = useStore();
                  const add = useStore((s) => s.add);
                  const onSave = useCallback(async () => { await save(); }, [save]);
                  add();
                  return <ul onClick={onSave}>{items.map((i) => <Row item={i} />)}{open ? <Dialog.Root /> : null}</ul>;
                }
            """,
            "src/store.ts": """
                import { create } from 'zustand';
                export const useStore = create((set) => ({ add: () => { bump(); }, save() { send(); } }));
                function bump() {}
                function send() {}
            """,
        })
        self.assertEqual(self.steps(self.entry("src/main.tsx")["steps"]), ["App"])
        app = self.node("App")["steps"]
        self.assertEqual(self.steps(app), ["add", "App.onSave", "Row"])
        self.assertEqual((self.step(app, "App.onSave"), self.step(app, "Row")), ({"how": "callback"}, {"loop": True}))
        self.assertEqual(self.steps(self.node("App.onSave")["steps"]), ["save"])
        self.assertEqual(self.steps(self.node("save")["steps"]), ["send"])

    def test_commonjs_prototypes_and_returned_objects(self):
        self.read({
            "index.js": """
                const { open } = require('./lib');
                const Old = require('./old');
                const tool = open();
                tool.start();
                new Old().run();
                new Older().walk();
                function Older() { this.legs = tool; }
                Older.prototype = { walk() { this.legs.start(); } };
            """,
            "lib/index.js": "function open() { const stop = () => {}; return { start() { stop(); }, stop }; }\nmodule.exports = { open };\n",
            "old.js": "function Old() { this.engine = make(); }\nOld.prototype.run = function () { this.engine.go(); };\nfunction make() { return { go() { return 1; } }; }\nmodule.exports = Old;\n",
        })
        self.assertEqual(self.steps(self.entry("index.js")["steps"]), ["open", "open.start", "Old", "Old.run", "Older", "Older.walk"])
        self.assertEqual(self.steps(self.node("open.start")["steps"]), ["open.stop"])
        self.assertEqual(self.steps(self.node("Old.run")["steps"]), ["make.go"])

    def test_plain_scripts_share_names_only_within_a_page(self):
        self.read({
            "a.html": "<title>첫 화면</title>\n<script src=\"/static/common.js?v=1\"></script>\n<script>\n  helper();\n  draw();\n  function draw() {}\n</script>\n",
            "b.html": "<script type=\"text/template\">helper()</script>\n<script src=\"other.js\"></script>\n<script>helper();</script>\n",
            "static/common.js": "function helper() { draw(); }\n",
            "other.js": "function helper() {}\n",
        })
        page = self.entry("a.html")
        self.assertEqual(page["title"], "첫 화면")
        self.assertEqual([s["to"] for s in page["steps"]], ["static/common.js::helper", "a.html::draw"])
        self.assertEqual(self.flow["nodes"]["a.html::draw"]["line"], 6)
        self.assertEqual([s["to"] for s in self.flow["nodes"]["static/common.js::helper"]["steps"]], ["a.html::draw"])
        self.assertEqual([s["to"] for s in self.entry("b.html")["steps"]], ["other.js::helper"])

    def test_server_routes(self):
        self.read({
            "server.js": """
                const express = require('express');
                const axios = require('axios');
                const app = express();
                const list = (req, res) => {};
                app.get('/items', list);
                app.post('/items', check, async (req, res) => { await store(req); });
                axios.get('/elsewhere', list);
                function check() {}
                async function store() {}
            """,
            "cats.controller.ts": "@Controller('cats')\nexport class Cats {\n  @Get(':id')\n  find(@Param('id') id: string) { return pick(id); }\n}\nfunction pick(id) {}\n",
            "app/(shop)/cart/[id]/route.ts": "export async function DELETE() { return drop(); }\nfunction drop() {}\n",
        })
        labels = {s["label"]: self.steps(self.flow["nodes"][s["to"]]["steps"]) for e in self.flow["entries"] if e["kind"] == "http" for s in e["steps"]}
        self.assertEqual(labels, {"GET /items": [], "POST /items": ["store"], "GET /cats/:id": ["pick"], "DELETE /cart/[id]": ["drop"]})

    def test_commands_and_files_that_do_not_start_anything(self):
        self.read({
            "package.json": '{"name": "@me/tool", "bin": {"tool": "./cli.js"}, "scripts": {"start": "node --env-file=.env src/server.js"}}',
            "cli.js": "#!/usr/bin/env node\nimport { go } from './src/server.js';\ngo();\ndone();\nfunction done() {}\n",
            "src/server.js": "export function go() {}\ngo();\n",
            "vite.config.js": "setup();\nfunction setup() {}\n",
            "a.test.js": "go();\nfunction go() {}\n",
            "big.js": f"go();function go(){{}}//{'x' * 6000}\n",
            "node_modules/x/index.js": "go();\nfunction go() {}\n",
        })
        self.assertEqual({(e["kind"], e["name"]) for e in self.flow["entries"]}, {("command", "tool"), ("script", "src/server.js")})

    def test_broken_code_is_read_as_far_as_possible(self):
        self.read({"run.js": "start();\nfunction start() { next(); }\nfunction next() {}\nconst x = {{{ ;\n"})
        self.assertEqual(self.steps(self.entry("run.js")["steps"]), ["start"])


class MixedLanguagesTest(JsTestCase):
    FILES = {
        "server.py": """
            router = APIRouter(prefix="/api")

            @router.get("/items/{item_id}")
            def get_item(item_id): return load(item_id)

            @router.post("/items")
            def add_item(): ...

            @router.get("/items/latest")
            def latest(): ...

            def load(item_id): ...
        """,
        "web/app.js": """
            const send = (url, options) => fetch(url, options);
            show(3);
            function show(id) {
              fetch(`/api/items/${id}?full=1`);
              send('/api/items', { method: 'POST' });
              send(BASE + '/api/items/latest');
              fetch('/api/nothing');
              fetch('https://example.com/other');
            }
        """,
    }

    def test_requests_lead_to_the_server_code(self):
        self.read(self.FILES)
        self.assertEqual(self.flow["languages"], {"Python": 1, "JavaScript · TypeScript": 1})
        show = self.flow["nodes"]["web/app.js::show"]["steps"]
        self.assertEqual([s["to"] for s in show if s.get("how") == "request"], ["server.py::get_item", "server.py::add_item", "server.py::latest"])
        self.assertEqual(self.steps(self.node("get_item")["steps"]), ["load"])
        self.assertEqual(self.entry("web/app.js")["reach"], 6)       # 화면에서 시작해 서버의 load 까지

    def test_python_still_works_without_the_parser(self):
        with mock.patch.object(js_tree, "tree_sitter", None):
            self.read(self.FILES)
        self.assertEqual(self.flow["languages"], {"Python": 1})
        self.assertEqual(self.flow["missing"], {"JavaScript · TypeScript": "tree-sitter tree-sitter-typescript"})
        self.assertEqual(self.steps(self.entry("server.py")["steps"]), ["get_item", "add_item", "latest"])


class JsErrorLogTest(JsTestCase):
    def setUp(self):
        super().setUp()
        self.read({
            "main.js": "import job, { store } from './src/store.js';\n\nstore.load(1);\njob();\n",
            "src/store.js": """
                import { Camera } from './camera.js';
                export const store = {
                  async load(id) { return new Camera(id).read(); },
                };
                export default () => { store.load(2); };
            """,
            "src/camera.js": """
                export class Camera {
                  constructor(id) { if (!id) throw new RangeError('x'); }
                  read() { return [1].map((x) => this.convert(x)); }
                  convert(x) { return x.a.b; }
                }
            """,
            "web/src/App.tsx": "export function App() {\n  const save = () => {};\n  return <a onClick={() => save()} />;\n}\n",
        })

    def frames(self, error):
        return [(f["func"], f["id"]) for f in error["frames"] if f["path"]]

    # Node 25 가 실제로 낸 모양입니다.
    NODE = """
        2026-12-22 12:00:01 INFO started at 2026-12-22T12:00:01
        TypeError: Cannot read properties of undefined (reading 'b')
        둘째 줄
            at Camera.convert (file:///srv/app/src/camera.js:5:27)
            at file:///srv/app/src/camera.js:4:37
            at Array.map (<anonymous>)
            at Camera.read (file:///srv/app/src/camera.js:4:23)
            at async Object.load (file:///srv/app/src/store.js:4:27)
            at file:///srv/app/main.js:3:7
            at process.processTimers (node:internal/timers:541:7) {
          [cause]: RangeError [ERR_X]: x
              at new Camera (/srv/app/src/camera.js:3:36)
              at run (/srv/app/node_modules/lib/src/camera.js:3:36)
        }
    """

    def test_reads_node_errors(self):
        cause, error = run_trace.read_log(textwrap.dedent(self.NODE), self.flow)
        self.assertEqual((error["type"], error["message"]), ("TypeError", "Cannot read properties of undefined (reading 'b')"))
        self.assertEqual(self.frames(error), [
            ("<module>", "main.js::"), ("async Object.load", "src/store.js::store.load"), ("Camera.read", "src/camera.js::Camera.read"),
            ("<anonymous>", "src/camera.js::Camera.read"), ("Camera.convert", "src/camera.js::Camera.convert")])
        self.assertEqual(error["frames"][-1]["nodes"], ["src/camera.js::Camera.convert"])
        self.assertEqual((cause["type"], self.frames(cause)), ("RangeError", [("new Camera", "src/camera.js::Camera.constructor")]))
        self.assertIn("src/camera.js::Camera", cause["frames"][-1]["nodes"])

    def test_reads_browser_errors(self):
        for log in ("Uncaught (in promise) TypeError: x is null\n    at save (http://localhost:5173/src/App.tsx?t=17:40:9)\n    at onClick (http://localhost:5173/src/App.tsx:2:1)",
                    "TypeError: x is null\nsave@http://localhost:5173/src/App.tsx:40:9\nonClick@http://localhost:5173/src/App.tsx:2:1",
                    "TypeError: x is null\n    at save (webpack-internal:///./src/App.tsx:40:9)\n    at onClick (webpack://web/./src/App.tsx:2:1)"):
            with self.subTest(log):
                [error] = run_trace.read_log(log, self.flow)
                self.assertEqual((error["type"], error["message"]), ("TypeError", "x is null"))
                # 이름으로 찾지 못한 onClick 은, 줄 번호가 원본과 다를 수 있어 짐작하지 않습니다.
                self.assertEqual(self.frames(error), [("onClick", ""), ("save", "web/src/App.tsx::App.save")])

    def test_python_and_javascript_in_one_log(self):
        python = 'Traceback (most recent call last):\n  File "/srv/run.py", line 3, in main\n    go()\nKeyError: 1\n'
        script = "TypeError: y\n    at Camera.read (/srv/app/src/camera.js:4:2)\n"
        self.assertEqual([e["type"] for e in run_trace.read_log(python + script + script, self.flow)], ["TypeError", "KeyError"])
        self.assertEqual([e["count"] for e in run_trace.read_log(python + script + script, self.flow)], [2, 1])

    def test_ordinary_text_is_not_an_error(self):
        self.assertEqual(run_trace.read_log("started at 2026-12-22T12:00:01\nready at 10.0.0.1:80:1\nmail a@b.c:1:2\n", self.flow), [])

    def test_opens_the_function_in_my_folder(self):
        for name, line in (("Camera", 2), ("Camera.convert", 5), ("Camera.gone", 1)):
            found = work_folder.locate(self.repo, "src/camera.js", name, 1)
            self.assertEqual((found["line"], found["found"]), (line, name != "Camera.gone"), name)
        self.assertEqual(work_folder.locate(self.repo, "web/src/App.tsx", "App.save", 1)["line"], 2)


if __name__ == "__main__":
    unittest.main()
