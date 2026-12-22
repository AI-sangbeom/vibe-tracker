"""워크플로 맵의 디버깅(tracker/run_trace.py · work_folder.py · tools/vibe_record.py) 시험. 임시 폴더의 작은 저장소만 씁니다.

실행: python -m unittest discover -s tests
"""

import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracker import code_flow, run_trace, work_folder

RECORDER = Path(__file__).resolve().parent.parent / "tracker" / "tools" / "vibe_record.py"

FILES = {
    "run.py": '''
        """실행"""
        import sys, threading, time
        from app.camera import Camera
        from app import work

        def main():
            cam = Camera()
            for _ in range(3):
                work.step(cam.read())
            thread = threading.Thread(target=work.watch, name="watcher")
            thread.start()
            thread.join()
            if "crash" in sys.argv:
                work.fail({})
            if "wait" in sys.argv:
                print("ready", flush=True)
                work.wait()

        if __name__ == "__main__":
            main()
    ''',
    "app/__init__.py": "",
    "app/camera.py": '''
        class Camera:
            def __init__(self):
                self.n = 0

            def read(self):
                self.n += 1
                return self.n
    ''',
    "app/work.py": '''
        import functools
        import time

        def logged(f):
            @functools.wraps(f)
            def wrapper(*args):
                return f(*args)
            return wrapper

        @logged
        def step(x):
            for value in numbers(x):
                try:
                    risky(value)
                except ValueError:
                    pass

        def numbers(n):
            for i in range(n):
                yield i

        def risky(value):
            if value == 1:
                raise ValueError("one")

        def watch():
            tick()

        def tick():
            return None

        def fail(data):
            return lookup(data)

        def lookup(data):
            return data["key"]

        def wait():
            while True:
                time.sleep(0.02)

        def never():
            tick()
    ''',
}


class RunTraceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.tmp = Path(tmp.name)
        cls.repo = cls.tmp / "repo"
        for name, text in FILES.items():
            path = cls.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(cls.repo)], check=True)
        subprocess.run(["git", "-C", str(cls.repo), "add", "-A"], check=True)
        cls.flow = code_flow.build_flow(cls.repo)

    def line(self, path, text):
        lines = (self.repo / path).read_text(encoding="utf-8").splitlines()
        return next(i for i, line in enumerate(lines, 1) if text in line)

    def record(self, *args, stop=None):
        out = self.tmp / f"{'_'.join(args) or 'run'}.json"
        proc = subprocess.Popen([sys.executable, str(RECORDER), "-o", str(out), "run.py", *args], cwd=self.repo,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if stop:
            self.assertEqual(proc.stdout.readline().strip(), "ready")
            time.sleep(0.1)
            proc.send_signal(stop)
        _, err = proc.communicate(timeout=30)
        return proc.returncode, err, json.loads(out.read_text(encoding="utf-8"))

    # 오류 로그

    def test_log_from_a_device_is_matched_by_function_even_if_lines_moved(self):
        log = f'''
[INFO] started
Oct 21 16:42:01 jetson run[77]: Traceback (most recent call last):
Oct 21 16:42:01 jetson run[77]:   File "/home/nvidia/naviEYE/run.py", line 20, in <module>
Oct 21 16:42:01 jetson run[77]:     main()
Oct 21 16:42:01 jetson run[77]:     ~~~~^^
Oct 21 16:42:01 jetson run[77]:   File "/usr/lib/python3.10/threading.py", line 953, in run
Oct 21 16:42:01 jetson run[77]:     self._target()
Oct 21 16:42:01 jetson run[77]:   File "/home/nvidia/naviEYE/app/work.py", line 999, in lookup
Oct 21 16:42:01 jetson run[77]:     return data["key"]
Oct 21 16:42:01 jetson run[77]: KeyError: 'key'
Oct 21 16:42:02 jetson run[77]: next line
'''
        [error] = run_trace.read_log(log, self.flow)
        self.assertEqual((error["type"], error["message"], error["count"]), ("KeyError", "'key'", 1))
        self.assertEqual([f["path"] for f in error["frames"]], ["run.py", "", "app/work.py"])
        self.assertEqual(error["frames"][2]["nodes"], ["app/work.py::lookup"])
        self.assertEqual(error["frames"][2]["code"], 'return data["key"]')

    def test_same_errors_are_counted_and_the_latest_comes_first(self):
        one = 'Traceback (most recent call last):\n  File "app/work.py", line 5, in step\n    x\nValueError: %s\n'
        chained = one % "a" + "\nDuring handling of the above exception, another exception occurred:\n\n" + one.replace("ValueError", "TypeError") % "b"
        errors = run_trace.read_log(one % "a" + "noise\n" + one % "b" + chained, self.flow)
        self.assertEqual([(e["type"], e["count"]) for e in errors], [("TypeError", 1), ("ValueError", 3)])
        self.assertEqual(run_trace.read_log("no error here", self.flow), [])

    def test_outside_code_is_not_mistaken_for_the_repository(self):
        functions = self.flow["functions"]
        for raw, expected in {
            "/usr/lib/python3.10/run.py": "",
            "/x/site-packages/run.py": "",
            "/x/lib/python3.10/site-packages/app/work.py": "app/work.py",
            r"C:\code\repo\app\work.py": "app/work.py",
            "./work.py": "app/work.py",
            "/other/work.py": "",
            "<string>": "",
        }.items():
            self.assertEqual(run_trace.match_path(raw, functions), expected, raw)

    # 실행 기록

    def test_recording_shows_which_steps_ran_and_from_where(self):
        code, _, data = self.record()
        self.assertEqual(code, 0)
        found = run_trace.read_recording(data, self.flow)
        runs, edges = found["runs"], found["edges"]
        self.assertTrue(found["ended"])
        self.assertEqual(runs["app/camera.py::Camera.read"]["calls"], 3)
        self.assertEqual(runs["app/camera.py::Camera"]["calls"], 1, "__init__ 은 클래스 단계로")
        self.assertEqual(runs["app/work.py::risky"]["errors"], 2)
        self.assertEqual(runs["app/work.py::numbers"]["calls"], 3, "제너레이터는 이어서 돌 때 다시 세지 않음")
        self.assertEqual(edges["run.py::"]["app/work.py::step"], 3, "main 과 데코레이터를 건너뛰어 이어짐")
        self.assertEqual(edges["app/work.py::watch"], {"app/work.py::tick": 1})
        self.assertNotIn("app/work.py::lookup", runs)
        self.assertTrue([e for e in found["extra"] if e["name"].endswith("wrapper")], "맵에 없는 함수는 따로 알려 줌")

    def test_file_run_by_another_tool_counts_as_the_program(self):
        """python vibe_record.py -m streamlit run app.py 처럼 다른 도구가 파일을 대신 실행하는 경우"""
        tool, out = self.tmp / "tool", self.tmp / "tool.json"
        tool.mkdir(exist_ok=True)
        (tool / "runner.py").write_text("import runpy, sys\npath = sys.argv[2]\nsys.argv = [path]\nrunpy.run_path(path, run_name='__main__')\n")
        done = subprocess.run([sys.executable, "-B", str(RECORDER), "-o", str(out), "-m", "runner", "run", "run.py"], cwd=self.repo,
                              capture_output=True, text=True, timeout=30, env={**os.environ, "PYTHONPATH": str(tool)})
        self.assertEqual(done.returncode, 0, done.stderr)
        found = run_trace.read_recording(json.loads(out.read_text(encoding="utf-8")), self.flow)
        self.assertEqual(found["runs"]["run.py::"]["calls"], 1)
        self.assertEqual(found["edges"]["run.py::"]["app/work.py::step"], 3)

    def test_recording_keeps_the_error_that_ended_the_program(self):
        code, err, data = self.record("crash")
        self.assertEqual(code, 1)
        self.assertIn("KeyError: 'key'", err)
        self.assertNotIn("vibe_record.py\"", err, "기록 도구의 줄은 오류에 나오지 않음")
        [error] = run_trace.read_recording(data, self.flow)["errors"]
        self.assertEqual([f["func"] for f in error["frames"]], ["<module>", "main", "fail", "lookup"])

    @unittest.skipIf(sys.platform == "win32", "신호")
    def test_recording_is_saved_when_the_program_is_stopped(self):
        code, _, data = self.record("wait", stop=signal.SIGTERM)
        self.assertEqual(code, -signal.SIGTERM)
        [active] = run_trace.read_recording(data, self.flow)["active"]
        self.assertEqual([f["func"] for f in active["frames"]], ["<module>", "main", "wait"])

    def test_recording_does_not_keep_options_or_values(self):
        _, _, data = self.record("--token=abc123secret")
        self.assertNotIn("abc123secret", json.dumps(data))

    def test_broken_recordings_are_refused(self):
        for data in ({}, {"format": "vibe-tracker-run"}, {"format": "vibe-tracker-run", "functions": [1], "stats": []}):
            with self.assertRaises(run_trace.BadRecording):
                run_trace.read_recording(data, self.flow)

    # 작업 폴더

    def test_definition_is_found_in_the_work_folder_even_if_lines_moved(self):
        text = "# 새 줄\n" * 5 + (self.repo / "app/camera.py").read_text(encoding="utf-8")
        self.assertEqual(work_folder.find_line(text, "Camera.read", 5), (10, True))
        self.assertEqual(work_folder.find_line(text, "Camera.read", 6, "self.n += 1"), (11, True))
        self.assertEqual(work_folder.find_line(text, "Camera.gone", 6), (6, False))
        run = (self.repo / "run.py").read_text(encoding="utf-8")
        self.assertEqual(work_folder.find_line(run, "", 1), (self.line("run.py", "__main__"), True))

    def test_links_stay_inside_the_work_folder(self):
        (self.tmp / "outside.py").write_text("x = 1\n")
        for path in ("../outside.py", "/etc/passwd", "app/none.py", "app"):
            with self.assertRaises(FileNotFoundError):
                work_folder.locate(self.repo, path, "", 1)
        link = work_folder.locate(self.repo, "app/work.py", "lookup", 1)
        self.assertEqual(link["url"], f"vscode://file{self.repo.resolve()}/app/work.py:{self.line('app/work.py', 'def lookup')}")

    def test_work_folder_must_be_a_git_repository(self):
        self.assertEqual(work_folder.check_folder(str(self.repo)), self.repo.resolve())
        for raw in ("repo", str(self.tmp / "none"), str(self.repo / "app")):
            with self.assertRaises(ValueError):
                work_folder.check_folder(raw)
        config = self.repo / ".git" / "config"
        config.write_text(config.read_text() + '[remote "origin"]\n\turl = https://token@github.com/Owner/Name.git\n')
        self.assertTrue(work_folder.same_repository(self.repo, "owner/name"))
        self.assertFalse(work_folder.same_repository(self.repo, "owner/other"))


if __name__ == "__main__":
    unittest.main()
