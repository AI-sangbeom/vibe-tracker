"""작업 폴더의 작업 규칙(AGENTS.md)과 도구에 새 틀의 바뀐 곳만 넣습니다."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import HTTPException, Request

from tracker import config, database, kit_update, routes

OLD = "# {{REPO}} 규칙\n\n1. 만든다\n   - 번호는 ISS-001\n   - 본문 형식을 지킨다\n2. 닫는다 ({{BRANCH}})\n   - 직접 닫지 않는다\n3. 옛 규칙은 이것이다\n끝\n"
NEW = OLD.replace("   - 번호는", "   - 등록자는 로그인한 계정이다\n   - 번호는").replace("3. 옛 규칙은 이것이다", "3. 새 규칙은 저것이다")


class KitUpdateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.folder, data = self.tmp / "work", self.tmp / "data"
        self.write("tools/docs/issues.py", "도구\n")
        for patch in (
            mock.patch.multiple(config, BASE_DATA_DIR=data, REPOS_DIR=data / "repos", DB_PATH=data / "tracker.db"),
            mock.patch.object(kit_update, "template_versions", lambda name: {
                "AGENTS.md": (NEW, OLD), "issues.md": ("# 이슈\n",)}.get(name, ("도구\n",))),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        database.init_db()
        with database.get_db() as conn:
            self.repo_id = conn.execute(
                "INSERT INTO repositories (name, git_url, branch, local_path, work_dir) VALUES ('o/r', 'u', 'dev', 'x', ?)",
                (str(self.folder),)).lastrowid

    def write(self, path, text):
        full = self.folder / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(text.encode("utf-8"))
        return full

    def fill(self, text):
        return text.replace("{{REPO}}", "r").replace("{{BRANCH}}", "dev")

    def request(self, host="127.0.0.1", origin="http://localhost:8000"):
        return Request({"type": "http", "client": (host, 1), "scheme": "http", "server": ("localhost", 8000), "path": "/",
                        "query_string": b"", "headers": [(b"host", b"localhost:8000"), (b"origin", origin.encode())]})

    def apply(self, *paths, **kw):
        shown = {f["path"]: f for f in routes.get_kit_update(self.repo_id, self.request())["files"]}
        return routes.apply_kit_update(self.repo_id, routes.KitUpdateRequest(files={p: shown[p]["token"] for p in paths or shown}), self.request(**kw))

    def plan(self):
        return kit_update.plan(self.folder, "o/r", "dev")

    def test_keeps_what_the_person_changed(self):
        mine = "# 회사 규칙\n\n" + self.fill(OLD).replace("ISS-001", "ISS-028").replace("끝\n", "끝\n\n## 우리만의 절\n")
        rules = self.write("AGENTS.md", mine)
        os.chmod(rules, 0o755)
        done = self.apply()
        want = mine.replace("   - 번호는", "   - 등록자는 로그인한 계정이다\n   - 번호는").replace("3. 옛 규칙은 이것이다", "3. 새 규칙은 저것이다")
        self.assertEqual(rules.read_text(), want)
        self.assertEqual(rules.stat().st_mode & 0o777, 0o755)
        self.assertEqual((done["written"], (Path(done["backup"]) / "AGENTS.md").read_text()), (["AGENTS.md"], mine))
        self.assertEqual(self.plan(), {}, "한 번 넣으면 끝")

    def test_reports_what_overlaps(self):
        mine = self.fill(OLD).replace("3. 옛 규칙은 이것이다", "3. 우리가 고친 규칙이다")
        rules = self.write("AGENTS.md", mine)
        found = self.plan()["AGENTS.md"]
        self.assertEqual(found["left"], ["-3. 옛 규칙은 이것이다", "+3. 새 규칙은 저것이다"])
        self.apply()
        self.assertIn("등록자는", rules.read_text())
        self.assertIn("우리가 고친 규칙", rules.read_text())
        self.assertEqual(self.plan(), {}, "넣은 뒤에는 겹친 부분을 다시 묻지 않음")

    def test_line_endings_and_a_missing_file(self):
        rules = self.write("AGENTS.md", (self.fill(OLD) + "[이슈](docs/issues.md)\n").replace("\n", "\r\n"))
        self.assertEqual({p: f["new"] for p, f in self.plan().items()}, {"AGENTS.md": False, "docs/issues.md": True})
        self.apply("AGENTS.md")
        self.assertFalse((self.folder / "docs/issues.md").exists(), "고르지 않은 파일은 두기")
        self.assertEqual(rules.read_bytes().count(b"\n"), rules.read_bytes().count(b"\r\n"))
        self.apply("docs/issues.md")
        self.assertEqual((self.folder / "docs/issues.md").read_text(), "# 이슈\n")

    def test_leaves_other_folders_and_files_alone(self):
        rules = self.write("AGENTS.md", "# 이 앱과 상관없는 규칙\n\n- 하나\n")
        self.assertEqual(self.plan(), {})
        rules.unlink()
        rules.symlink_to(self.write("../shared.md", self.fill(OLD)))
        self.assertEqual(self.plan(), {}, "링크로 걸어 둔 파일")
        rules.unlink()
        self.write("AGENTS.md", self.fill(OLD))
        self.assertEqual(list(self.plan()), ["AGENTS.md"])
        (self.folder / "tools/docs/issues.py").unlink()
        self.assertEqual(self.plan(), {}, "묶음을 쓰지 않는 폴더")

    def test_refuses_when_the_file_changed_or_the_request_is_not_ours(self):
        rules = self.write("AGENTS.md", self.fill(OLD))
        shown = routes.get_kit_update(self.repo_id, self.request())["files"][0]
        rules.write_text(self.fill(OLD) + "방금 더 씀\n")
        req = routes.KitUpdateRequest(files={"AGENTS.md": shown["token"]})
        for request, status in ((self.request(), 409), (self.request(host="192.0.2.9"), 403), (self.request(origin="http://evil.example"), 403)):
            with self.assertRaises(HTTPException) as ctx:
                routes.apply_kit_update(self.repo_id, req, request)
            self.assertEqual(ctx.exception.status_code, status)
        with self.assertRaises(HTTPException):
            routes.apply_kit_update(self.repo_id, routes.KitUpdateRequest(files={"../x": "t"}), self.request())
        self.assertEqual(rules.read_text(), self.fill(OLD) + "방금 더 씀\n")
        self.assertEqual(routes.get_kit_update(self.repo_id, self.request(host="192.0.2.9")), {"folder": "", "files": []})


class TemplateHistoryTest(unittest.TestCase):
    def test_reads_the_current_templates(self):
        for template in kit_update.FILES.values():
            versions = kit_update.template_versions(template)
            self.assertEqual(versions[0], (kit_update.KIT_DIR / template).read_text(encoding="utf-8"))
            self.assertEqual(len(versions), len(set(versions)))


if __name__ == "__main__":
    unittest.main()
