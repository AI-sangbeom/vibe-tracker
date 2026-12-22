"""실행 흐름 분석(tracker/code_flow.py) 시험. 임시 폴더에 작은 저장소를 만들어 읽습니다.

실행: python -m unittest discover -s tests
"""

import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracker import code_flow


class CodeFlowTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.addCleanup(code_flow._cache.clear)

    def write(self, **files):
        for name, text in files.items():
            path = self.repo / (name.replace("__", "/").replace("INIT", "__init__") + ".py")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text), encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)

    def flow(self, **files):
        self.write(**files)
        return code_flow.build_flow(self.repo)

    def names(self, flow, steps):
        return [flow["nodes"][s["to"]]["name"] for s in steps]

    def node(self, flow, name):
        return next(n for n in flow["nodes"].values() if n["name"] == name)

    def step(self, flow, steps, name):
        return next(s for s in steps if flow["nodes"][s["to"]]["name"] == name)

    def test_steps_follow_the_order_of_the_code_and_main_is_unfolded(self):
        flow = self.flow(
            run='''
                """실행 도구. 자세한 설명."""
                from app.load import read as read_input
                from app import save

                def main():
                    data = read_input()
                    save.write(data)

                if __name__ == "__main__":
                    main()
            ''',
            app__load='''
                def read():
                    """입력을 읽음 (csv) — 부연"""
                    return parse()

                # 줄마다 나눔
                def parse(): ...
            ''',
            app__save="def write(data): print(data)",
        )
        self.assertEqual([(e["name"], e["title"]) for e in flow["entries"]], [("run.py", "실행 도구")])
        self.assertEqual(self.names(flow, flow["entries"][0]["steps"]), ["read", "write"])
        self.assertEqual(self.node(flow, "read")["title"], "입력을 읽음")
        self.assertEqual(self.names(flow, self.node(flow, "read")["steps"]), ["parse"])
        self.assertEqual(self.node(flow, "parse")["title"], "줄마다 나눔")

    def test_methods_are_found_through_attributes_arguments_and_returns(self):
        flow = self.flow(run='''
            class Camera:
                def start(self): self.warm()
                def warm(self): pass

            class Base:
                def estimate(self): raise NotImplementedError
            class One(Base):
                def estimate(self): return 1
            class Many(Base):
                def estimate(self): return 2

            def make_camera():
                return Camera()

            class Manager:
                def __init__(self, camera, many):
                    self.camera = camera
                    self.module = Many() if many else One()
                def loop(self):
                    self.camera.start()
                    self.module.estimate()

            if __name__ == "__main__":
                Manager(make_camera(), True).loop()
        ''')
        loop = self.node(flow, "Manager.loop")["steps"]
        self.assertEqual(self.names(flow, loop), ["Camera.start", "Many.estimate", "One.estimate"])
        self.assertEqual([s.get("alt") for s in loop], [None, 2, 2])
        self.assertEqual(self.names(flow, self.node(flow, "Camera.start")["steps"]), ["Camera.warm"])

    def test_when_a_step_runs(self):
        flow = self.flow(run='''
            import threading
            def a(): pass
            def b(): pass
            def c(): pass
            def d(): pass
            def e(): pass
            def f(): pass
            def g(on_done): pass

            def work(n):
                threading.Thread(target=a).start()
                while True:
                    b()
                if n > 1:
                    c()
                else:
                    d()
                try:
                    g(f)
                except ValueError:
                    e()

            if __name__ == "__main__":
                work(3)
        ''')
        steps = self.node(flow, "work")["steps"]
        self.assertEqual(self.step(flow, steps, "a")["how"], "background")
        self.assertTrue(self.step(flow, steps, "b")["loop"])
        self.assertEqual(self.step(flow, steps, "c")["when"], "n > 1")
        self.assertEqual(self.step(flow, steps, "d")["unless"], "n > 1")
        self.assertEqual(self.step(flow, steps, "e")["phase"], "error")
        self.assertEqual(self.step(flow, steps, "f")["how"], "callback")

    def test_step_that_always_runs_keeps_its_place_after_an_early_exit(self):
        flow = self.flow(run='''
            def main(check=False):
                if check:
                    return work()
                prepare()
                work()
            def prepare(): pass
            def work(): pass
            if __name__ == "__main__":
                main()
        ''')
        steps = flow["entries"][0]["steps"]
        self.assertEqual(self.names(flow, steps), ["prepare", "work"])
        self.assertNotIn("when", steps[1])

    def test_http_routes_are_an_entry(self):
        flow = self.flow(server='''
            from fastapi import FastAPI
            app = FastAPI()

            @app.get("/items")
            def list_items(): return load()

            @app.post("/items")
            def add_item(): return 1

            def load(): return []
        ''')
        entry = flow["entries"][0]
        self.assertEqual((entry["kind"], [s["label"] for s in entry["steps"]]), ("http", ["GET /items", "POST /items"]))

    def test_same_name_as_a_standard_module_is_not_mixed_up(self):
        files = {
            "run": "from pkg.work import go\ngo()\n",
            "pkg__logging": "def info(text): pass\n",
            "pkg__work": "import logging\ndef go():\n    logging.info('x')\n",
        }
        self.assertEqual(self.node(self.flow(**files), "go")["steps"], [])
        self.assertEqual(self.node(self.flow(**files, pkg__INIT=""), "go")["steps"], [])

    def test_recursion_broken_files_and_tests_do_not_stop_the_analysis(self):
        flow = self.flow(
            run="def a(n): return b(n)\ndef b(n): return a(n - 1)\nif __name__ == '__main__':\n    a(3)\n",
            broken="def (:\n",
            tests__test_run="if __name__ == '__main__':\n    print(1)\n",
        )
        self.assertEqual(flow["failed_files"], ["broken.py"])
        self.assertEqual([e["name"] for e in flow["entries"]], ["run.py"])
        self.assertEqual(self.names(flow, self.node(flow, "b")["steps"]), ["a"])

    def test_link_to_a_file_outside_the_repository_is_not_read(self):
        outside = self.repo.parent / "outside.py"
        outside.write_text("def secret(): pass\nsecret()\n")
        (self.repo / "link.py").symlink_to(outside)
        flow = self.flow(run="def a(): pass\na()\n")
        self.assertEqual([e["name"] for e in flow["entries"]], ["run.py"])

    def test_result_is_reused_until_a_file_changes(self):
        self.write(run="def a(): pass\na()\n")
        first = code_flow.get_flow(1, self.repo)
        self.assertIs(code_flow.get_flow(1, self.repo), first)
        self.write(run="def a(): pass\ndef bb(): pass\na()\nbb()\n")
        self.assertEqual(len(code_flow.get_flow(1, self.repo)["entries"][0]["steps"]), 2)


if __name__ == "__main__":
    unittest.main()
