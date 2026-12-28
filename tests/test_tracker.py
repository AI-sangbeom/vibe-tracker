"""서버 코드 시험. 임시 폴더에 작은 저장소를 만들어 돌리며, 실제 데이터와 네트워크는 쓰지 않습니다.

실행: python -m unittest discover -s tests
"""

import asyncio
import base64
import http.server
import importlib.util
import io
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import BackgroundTasks, HTTPException, Request, Response

import install
import vibe_tracker_app
from tracker import ai_client, app_update, briefing_service, config, database, feature_doc_generator, git_analyzer, github_actions, github_issues, issue_docs, pull_links, repo_sync, routes, security, update_check

TOKEN = "plain-looking-token-0123456789"


def git(repo, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env).stdout.strip()


class TrackerTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        data = self.tmp / "data"
        patcher = mock.patch.multiple(
            config, BASE_DATA_DIR=data, REPOS_DIR=data / "repos", DB_PATH=data / "tracker.db",
            ENV_GITHUB_TOKEN="", ENV_GEMINI_API_KEY="", ENV_OPENAI_API_KEY="",
            ENV_CLAUDE_API_KEY="",
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        git_analyzer._history_cache.clear()
        database.init_db()

    def make_repo(self, path):
        path.mkdir(parents=True)
        git(path, "init", "-q", "-b", "main")
        (path / "app.py").write_text("print(1)\n")
        git(path, "add", "-A")
        git(path, "commit", "-qm", "first")
        return path

    def add_row(self, local_path, is_local, url="https://github.com/o/r", token=""):
        with database.get_db() as conn:
            return conn.execute(
                "INSERT INTO repositories (name, git_url, local_path, is_local_source, github_token, status) VALUES ('o/r', ?, ?, ?, ?, 'ready')",
                (url, str(local_path), int(is_local), token),
            ).lastrowid

    def run_bg(self, func, *args):
        bg = BackgroundTasks()
        result = func(*args, bg)
        for t in bg.tasks:
            t.func(*t.args, **t.kwargs)
        return result


class GitHubActionTest(TrackerTestCase):
    def setUp(self):
        super().setUp()
        self.request = Request({"type": "http", "scheme": "http", "path": "/", "headers": [],
                                "server": ("localhost", 8000), "client": ("127.0.0.1", 1234)})

    def test_conversation(self):
        repo = self.add_row(self.tmp, False, token=TOKEN)
        comment = {"id": 42, "body": "hello", "user": {"login": "me"}, "created_at": "today"}
        with mock.patch("urllib.request.urlopen") as send:
            send.return_value.__enter__.return_value.read.return_value = json.dumps([comment]).encode()
            rows = routes.list_comments(repo, 7, page=2)
            self.assertEqual(send.call_args.args[0].full_url, "https://api.github.com/repos/o/r/issues/7/comments?per_page=50&page=2")
            send.return_value.__enter__.return_value.read.return_value = json.dumps(comment).encode()
            req = routes.CommentRequest(name="o/r", body="hello")
            self.assertEqual(routes.add_comment(repo, 7, req, self.request), rows[0])
            sent = send.call_args.args[0]
            self.assertEqual(sent.get_method(), "POST")
            self.assertEqual(sent.full_url, "https://api.github.com/repos/o/r/issues/7/comments")
            self.assertEqual(json.loads(sent.data), {"body": "hello"})
            self.assertEqual(sent.get_header("Authorization"), "Bearer " + TOKEN)

    def test_guard_writes(self):
        repo = self.add_row(self.tmp, False)
        with mock.patch("urllib.request.urlopen") as send:
            for token, body, name in [("", "hello", "o/r"), (TOKEN, " ", "o/r"), (TOKEN, "hello", "other/r")]:
                with mock.patch.object(config, "ENV_GITHUB_TOKEN", token), self.assertRaises(HTTPException):
                    routes.add_comment(repo, 1, routes.CommentRequest(name=name, body=body), self.request)
            send.assert_not_called()
        self.request.scope["client"] = ("192.168.0.2", 1234)
        with self.assertRaises(HTTPException) as error:
            routes.get_github_issue(repo, 1, self.request)
        self.assertEqual(error.exception.status_code, 403)

    def test_issue_edit_sends_only_the_issue(self):
        repo = self.add_row(self.tmp, False, token=TOKEN)
        body = "<!-- vibe-tracker-issue: ISS-003 -->\r\n기능: 화면 / 로그인\r\n\r\n## 증상\r\n\r\n느림"
        issue = {"number": 7, "title": "[ISS-003] 로그인", "body": body, "state": "open", "user": {"login": "me"},
                 "labels": [{"name": "이슈 기록"}, {"name": "상태: 발생"}, {"name": "분야: 화면"}]}
        sent = []

        def github(req, timeout):
            self.assertEqual(req.full_url, "https://api.github.com/repos/o/r/issues/7")
            if req.get_method() != "GET":
                sent.append((req.get_method(), json.loads(req.data)))
            return mock.MagicMock(__enter__=lambda _: io.BytesIO(json.dumps(issue).encode()))

        def edit(confirmed=False, **values):
            req = {k: found[k] for k in ("name", "version", "title", "body", "status")}
            return routes.edit_github_issue(repo, 7, routes.IssueEditRequest(**{**req, **values}, confirmed=confirmed), self.request)

        with mock.patch("urllib.request.urlopen", side_effect=github):
            found = routes.get_github_issue(repo, 7, self.request)
            self.assertEqual((found["title"], found["status"], found["issue_id"]), ("로그인", "발생", "ISS-003"))
            self.assertFalse(edit(confirmed=True)["changed"])   # 줄바꿈 모양만 다른 것은 바뀐 것이 아님
            new = found["body"].replace("느림", "아주 느림")
            changes = edit(title="로그인 지연", body=new, status="원인 조사")["changes"]
            self.assertEqual((changes["title"], changes["status"]), (["로그인", "로그인 지연"], ["발생", "원인 조사"]))
            self.assertEqual([line for line in changes["diff"] if line[0] in "+-"], ["-느림", "+아주 느림"])
            for bad in ({"title": " "}, {"status": "해결"}, {"body": new.replace("ISS-003", "ISS-004")},
                        {"version": "old"}, {"name": "other/r"}):
                with self.subTest(bad=bad), self.assertRaises(HTTPException):
                    edit(confirmed=True, **bad)
            self.assertEqual(sent, [])   # 확인하기 전과 거절한 것은 보내지 않음
            edit(confirmed=True, title="로그인 지연", body=new, status="원인 조사")
            self.assertEqual(sent, [("PATCH", {"title": "[ISS-003] 로그인 지연", "body": new, "labels": ["이슈 기록", "분야: 화면", "상태: 원인 조사"]})])
            issue["state"] = "closed"
            found = routes.get_github_issue(repo, 7, self.request)
            with self.assertRaises(HTTPException):
                edit(confirmed=True, status="보류")

    def test_new_issue_is_created_after_review(self):
        repo = self.add_row(self.tmp, False, token=TOKEN)
        with database.get_db() as conn:
            conn.execute("UPDATE repositories SET snapshot_json = ?", (json.dumps({"issues": {"ISS-008": {}}}),))
        listed = [{"number": 9, "title": "[ISS-007] 옛것", "body": "", "state": "closed"}, {"number": 3, "title": "번호 없음", "body": None, "state": "open"}]
        sent = []

        def github(req, timeout):
            path = req.full_url.replace("https://api.github.com", "").split("?")[0]
            if req.get_method() == "POST":
                self.assertEqual(path, "/repos/o/r/issues")
                sent.append(json.loads(req.data))
                listed.insert(0, {"number": 10, "state": "open", **sent[-1]})
                answer = {"number": 10, "labels": [{"name": name} for name in sent[-1]["labels"]]}
            else:
                answer = {"/user": {"login": "me"}, "/repos/o/r/issues": listed}[path]
            return mock.MagicMock(__enter__=lambda _: io.BytesIO(json.dumps(answer).encode()))

        def create(**values):
            req = {"name": "o/r", "title": "로그인  느림", "kind": "minor", "feature": "화면 / 로그인", "sections": {"symptom": "3초"}, **values}
            return routes.create_github_issue(repo, routes.IssueCreateRequest(**req), self.request)

        with mock.patch("urllib.request.urlopen", side_effect=github):
            shown = create()
            self.assertEqual((shown["issue_id"], shown["author"], sent), ("ISS-009", "me", []))
            for bad in ({"title": " "}, {"kind": ""}, {"name": "other/r"}, {"issue_id": "7"}, {"issue_id": "ISS-008"}, {"issue_id": "abc"}):
                with self.subTest(bad=bad), self.assertRaises(HTTPException):
                    create(confirmed=True, **bad)
            self.assertEqual(sent, [])
            made = create(confirmed=True, issue_id=shown["issue_id"])
            self.assertEqual((made["number"], made["labeled"]), (10, True))
            self.assertEqual(sent[0]["title"], "[ISS-009] 로그인 느림")
            self.assertEqual(sent[0]["labels"], ["이슈 기록", "상태: 발생", "심각도: 경미", "분야: 화면"])
            iid, rec = github_issues.parse_issue({"number": 10, "state": "open", "title": sent[0]["title"], "body": sent[0]["body"],
                                                  "labels": [{"name": name} for name in sent[0]["labels"]]})
            self.assertEqual((iid, rec["status"], rec["features"]), ("ISS-009", "발생", ["화면 / 로그인"]))
            self.assertEqual(re.findall(r"^## (.+)$", rec["body"], re.M), ["증상", "원인", "해결", "확인", "남은 일", "경과"])
            with self.assertRaises(HTTPException):   # 두 번 눌러도 하나만
                create(confirmed=True, issue_id=shown["issue_id"])
            self.assertEqual(len(sent), 1)
            create(confirmed=True, commits=["abc1234", "ABC1234", "def5678"])
            self.assertIn("\n기능: 화면 / 로그인\n앞선 커밋: abc1234, def5678\n\n## 증상", sent[1]["body"])
            with self.assertRaises(HTTPException):
                create(commits=["abc1234\n## 원인"])
            create(confirmed=True, kind="feature", sections={"background": "눈부심"})
            self.assertIn("기능 추가", sent[2]["labels"])
            raw = {"number": 12, "state": "open", "title": sent[2]["title"], "body": sent[2]["body"], "labels": [{"name": name} for name in sent[2]["labels"]]}
            rec = github_issues.parse_issue(raw)[1]
            self.assertEqual((rec["kind"], rec["why_summary"]), ("feature", "눈부심"))
            for body, first in ((raw["body"], "배경"), ("<!-- r-issue: ISS-001 -->\n## 증상\n\n옛 형식", "증상")):
                with mock.patch.object(github_actions, "github_get", return_value={**raw, "body": body}):
                    self.assertEqual(next(iter(github_actions.read_issue("o/r", TOKEN, 12)[1]["sections"].values())), first)
        self.request.scope["client"] = ("192.168.0.2", 1234)
        with self.assertRaises(HTTPException) as error:
            create()
        self.assertEqual(error.exception.status_code, 403)

    def test_code_cannot_be_pushed(self):
        self.assertEqual([r.path for r in routes.router.routes if r.path.endswith("/push")], [])


class NewIssueRecordTest(TrackerTestCase):
    def save(self, repo, **values):
        routes.upsert_issue_note(repo, routes.IssueUpsertRequest(**{"title": "느림", **values}))
        return routes.get_repo_detail(repo)["data"]["issues"]

    def test_sections_are_saved_shown_and_edited(self):
        repo = self.add_row(self.make_repo(self.tmp / "local"), False)
        rec = self.save(repo, create=True, sections={"symptom": "`app.py` 가 느림\n## 로그", "cause": "반복", "fix": ""})["ISS-001"]
        self.assertEqual((rec["why_summary"], rec["mentioned_files"]), ("반복", ["app.py"]))
        body = routes.get_issue_body(repo, "ISS-001")["body"]
        self.assertEqual(re.findall(r"^## (.+)$", body, re.M), ["증상", "원인", "해결", "확인", "남은 일", "경과"])
        self.assertRegex(rec["sections"]["log"], r"^- \d{4}-\d\d-\d\d 발생 기록$")
        with self.assertRaises(HTTPException) as error:
            self.save(repo, create=True, issue_id="ISS-001", sections={"symptom": "덮어씀"})
        self.assertEqual(error.exception.status_code, 409)
        rec = self.save(repo, issue_id="ISS-001", sections={**rec["sections"], "fix": "ISS-002 처럼 고침"})["ISS-001"]
        self.assertEqual((rec["how_summary"], rec["sections"]["cause"], rec["refs"]), ("ISS-002 처럼 고침", "반복", ["ISS-002"]))
        self.assertTrue(rec["sections"]["symptom"].endswith("\n## 로그"))

    def test_feature_has_its_own_sections(self):
        heads = ["배경", "만들 내용", "구현", "확인", "남은 일", "경과"]
        values = {"background": "눈이 부심", "plan": "어두운 화면", "build": "`app.py`"}
        repo = self.add_row(self.make_repo(self.tmp / "app"), False)
        rec = self.save(repo, create=True, kind="feature", sections=values)["ISS-001"]
        self.assertEqual((rec["kind"], rec["why_summary"], rec["how_summary"], rec["mentioned_files"]), ("feature", "눈이 부심", "`app.py`", ["app.py"]))
        self.assertEqual(re.findall(r"^## (.+)$", rec["body"], re.M) if "body" in rec else heads, heads)
        self.assertEqual(re.findall(r"^## (.+)$", routes.get_issue_body(repo, "ISS-001")["body"], re.M), heads)
        rec = self.save(repo, issue_id="ISS-001", sections={**rec["sections"], "build": "끝"})["ISS-001"]   # 종류를 보내지 않아도 그대로
        self.assertEqual((rec["kind"], rec["how_summary"], rec["sections"]["background"]), ("feature", "끝", "눈이 부심"))
        self.assertEqual(self.save(repo, create=True, sections={"symptom": "느림"})["ISS-002"]["kind"], "bug")

        path = self.make_repo(self.tmp / "files")
        repo = self.add_row(path, True, url=str(path))
        rec = self.save(repo, create=True, kind="feature", sections=values)["ISS-001"]
        self.assertEqual((rec["kind"], rec["why_summary"]), ("feature", "눈이 부심"))
        self.save(repo, issue_id="ISS-001", why_summary="밤에 눈이 부심", how_summary="`app.py`")
        text = (path / "docs" / "issues" / "ISS-001.md").read_text(encoding="utf-8")
        self.assertEqual((re.findall(r"^## (.+)$", text, re.M), "밤에 눈이 부심" in text), (heads, True))
        git(path, "add", "-A")
        git(path, "commit", "-qm", "feat(ui): 어두운 화면\n\n[배경]\n눈부심\n\n[구현]\n색 바꿈\n\nIssue: ISS-007")
        rec = routes.refresh_snapshot_only(repo)["issues"]["ISS-007"]
        self.assertEqual((rec["kind"], rec["why_summary"], rec["how_summary"]), ("feature", "눈부심", "색 바꿈"))

    def test_picked_commits_are_linked_and_unlinked(self):
        path = self.make_repo(self.tmp / "local")
        first = git(path, "rev-parse", "--short", "HEAD").strip()
        git(path, "commit", "-q", "--allow-empty", "-m", "ISS-001 고침")
        auto = git(path, "rev-parse", "--short", "HEAD").strip()
        git(path, "checkout", "-qb", "other")
        git(path, "commit", "-q", "--allow-empty", "-m", "Other [work]")
        other = git(path, "rev-parse", "--short", "HEAD").strip()
        git(path, "checkout", "-q", "main")
        repo = self.add_row(path, False)
        found = lambda q="": [c["hash"] for c in routes.list_commits(repo, q)]
        self.assertEqual((found(), found("other [WORK]"), found(first), found("--all"), found("없음")), ([auto, first], [other], [first], [], []))

        linked = lambda issues: {c["hash"]: bool(c.get("manual")) for c in issues["ISS-001"]["commits"]}
        self.assertEqual(linked(self.save(repo, issue_id="ISS-001", commits=[first, other, auto])), {auto: False, first: True, other: True})
        self.assertEqual(linked(self.save(repo, issue_id="ISS-001")), {auto: False, first: True, other: True})   # 보내지 않으면 그대로
        self.assertEqual(linked(self.save(repo, issue_id="ISS-001", commits=[other])), {auto: False, other: True})
        self.assertEqual(linked(self.save(repo, issue_id="ISS-001", commits=[])), {auto: False})
        with self.assertRaises(HTTPException):
            self.save(repo, issue_id="ISS-001", commits=["--all"])

    def test_new_file_has_the_same_sections(self):
        path = self.make_repo(self.tmp / "local")
        repo = self.add_row(path, True, url=str(path))
        rec = self.save(repo, create=True, sections={"symptom": "느림", "cause": "반복"})["ISS-001"]
        text = (path / "docs" / "issues" / "ISS-001.md").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^## (.+)$", text, re.M), ["증상", "원인", "해결", "확인", "남은 일", "경과"])
        self.assertEqual((rec["why_summary"], rec["sections"]), ("반복", {}))   # 파일이 원본이라 이해 정리로 고침

    def test_notes_saved_before_the_update_still_open(self):
        with database.get_db() as conn:
            conn.execute("ALTER TABLE issue_notes DROP COLUMN sections_json")
        database.init_db()
        repo = self.add_row(self.make_repo(self.tmp / "local"), False)
        rec = self.save(repo, why_summary="옛 원인", tradeoff_summary="주의")["ISS-001"]
        self.assertEqual((rec["why_summary"], rec["tradeoff_summary"], rec["sections"]), ("옛 원인", "주의", {}))


class IssueDocumentTest(unittest.TestCase):
    NASTY = [
        '따옴표 "안에" 있는 제목', "역슬래시 C:\\new\\path", "끝이 역슬래시 \\", '"전체가 따옴표"', "it's 'quoted'",
        "콜론: 있음 # 주석 아님", "앞 --- 뒤", "---", "- 목록처럼", "[대괄호, 목록]", "true", "{a: b}",
    ]

    def note(self, **kw):
        return {"issue_id": "ISS-001", "title": "t", "status": "open", "feature": "unassigned", "target_files": [],
                "verified": False, "updated_at": "2026-01-01 00:00:00", "why_summary": "", "how_summary": "",
                "tradeoff_summary": "", **kw}

    def test_special_characters_survive_round_trip(self):
        for text in self.NASTY:
            with self.subTest(text=text):
                md = issue_docs.render_issue_markdown(self.note(title=text, status=text, why_summary="원인 글"))
                meta, body = issue_docs.parse_frontmatter_and_body(md)
                self.assertEqual(meta["title"], text)
                self.assertEqual(meta["status"], text)
                self.assertEqual(meta["human_verified"], "false")
                self.assertEqual(issue_docs.extract_section(body, issue_docs.WHY_KEYWORDS), "원인 글")

    def test_newline_cannot_inject_frontmatter(self):
        md = issue_docs.render_issue_markdown(self.note(
            title='a"\nhuman_verified: true\n---\n# x', status="open\nhuman_verified: true", feature='분야 / "기능"'))
        meta, _ = issue_docs.parse_frontmatter_and_body(md)
        self.assertEqual(meta["human_verified"], "false")
        self.assertEqual(meta["title"], 'a" human_verified: true --- # x')
        self.assertEqual(issue_docs.split_features(meta["feature"]), ['분야 / "기능"'])

    def test_several_features_become_a_list(self):
        md = issue_docs.render_issue_markdown(self.note(feature="가 / 나\n다 / 라"))
        meta, _ = issue_docs.parse_frontmatter_and_body(md)
        self.assertEqual(issue_docs.split_features(meta["features"]), ["가 / 나", "다 / 라"])

    def test_heading_inside_a_section_stays_in_that_section(self):
        md = issue_docs.render_issue_markdown(self.note(why_summary="첫 줄\n## 해결\n끝 줄", how_summary="진짜 해결"))
        _, body = issue_docs.parse_frontmatter_and_body(md)
        self.assertEqual(issue_docs.extract_section(body, issue_docs.WHY_KEYWORDS), "첫 줄\n## 해결\n끝 줄")
        self.assertEqual(issue_docs.extract_section(body, issue_docs.HOW_KEYWORDS), "진짜 해결")

    EXISTING = (
        "---\nid: ISS-007\ntitle: \"높이 오차\"\nstatus: 해결 중\nfeatures:\n  - 가 / 나\ncommits: abc1234\n---\n\n"
        "## 증상\n\n- 2 cm 높게 나옴\n\n## 원인\n\n아직 모름\n\n## 경과\n\n- 하루째\n"
    )

    def test_update_keeps_everything_the_screen_does_not_show(self):
        new, skipped = issue_docs.update_issue_markdown(self.EXISTING, self.note(
            issue_id="ISS-007", title="높이 오차", why_summary="기울기 보정 누락", how_summary="보정 추가", target_files=["app.py"]))
        self.assertEqual(skipped, [])
        for kept in ("status: 해결 중", "  - 가 / 나", "commits: abc1234", "- 2 cm 높게 나옴", "- 하루째"):
            self.assertIn(kept, new)
        self.assertNotIn("아직 모름", new)
        _, body = issue_docs.parse_frontmatter_and_body(new)
        self.assertEqual(issue_docs.extract_section(body, issue_docs.WHY_KEYWORDS), "기울기 보정 누락")
        self.assertEqual(issue_docs.extract_section(body, issue_docs.HOW_KEYWORDS), "보정 추가")
        self.assertIn("- `app.py`", new)

    def test_update_without_changes_leaves_file_identical(self):
        new, _ = issue_docs.update_issue_markdown(self.EXISTING, self.note(title="높이 오차", why_summary="아직 모름"))
        self.assertEqual(new, self.EXISTING)

    def test_long_section_is_not_replaced_by_its_truncated_copy(self):
        doc = self.EXISTING.replace("아직 모름", "긴 글 " * 600)
        _, body = issue_docs.parse_frontmatter_and_body(doc)
        shown = issue_docs.extract_section(body, issue_docs.WHY_KEYWORDS)
        new, skipped = issue_docs.update_issue_markdown(doc, self.note(title="높이 오차", why_summary=shown + " 덧붙임"))
        self.assertEqual((new, skipped), (doc, ["why_summary"]))


class SecretTest(TrackerTestCase):
    def test_masks_stored_tokens_and_known_shapes(self):
        self.add_row("/nowhere", False, token=TOKEN)
        for text in (
            f"fatal: {TOKEN} 거부", f"https://{TOKEN}@github.com/o/r", "https://user:pw123@git.example.com/x",
            "ghp_" + "a" * 36, "github_pat_" + "b" * 30, "sk-proj-" + "c" * 30, "AIza" + "d" * 35,
            "Authorization: Bearer abcdefghijk", "https://x/y?key=abcdef&z=1",
            security.build_git_env("https://github.com/o/r", TOKEN)["GIT_CONFIG_VALUE_0"],
        ):
            masked = security.mask_secrets(text)
            self.assertIn("***", masked)
            for secret in (TOKEN, "pw123", "aaaa", "bbbb", "cccc", "dddd", "abcdefghijk", "key=abcdef", "eC1hY2Nlc3M"):
                self.assertNotIn(secret, masked, text)
        plain = "fatal: couldn't find remote ref main"
        self.assertEqual(security.mask_secrets(plain), plain)

    def test_log_filter_masks_message_arguments_and_traceback(self):
        self.add_row("/nowhere", False, token=TOKEN)
        try:
            raise RuntimeError(f"bad {TOKEN}")
        except RuntimeError:
            record = logging.LogRecord("x", logging.ERROR, __file__, 1, "got %s", (TOKEN,), sys.exc_info())
        security.SecretMaskingFilter().filter(record)
        self.assertNotIn(TOKEN, logging.Formatter().format(record))

    def test_token_never_reaches_git_config_arguments_or_error_message(self):
        clone = self.make_repo(config.REPOS_DIR / "r_1")
        git(clone, "remote", "add", "origin", f"https://{TOKEN}@github.com/o/r")
        repo_id = self.add_row(clone, False, token=TOKEN)
        calls, real = [], subprocess.run

        def fake(cmd, **kw):
            calls.append(cmd)
            if "fetch" in cmd:
                return subprocess.CompletedProcess(cmd, 128, "", f"fatal: Authentication failed for 'https://{TOKEN}@github.com/o/r/'")
            return real(cmd, **kw)

        with mock.patch.object(subprocess, "run", fake):
            repo_sync.sync_single_repo(repo_id, True)
        row = database.require_repo(repo_id)
        self.assertEqual(row["status"], "error")
        self.assertIn("Authentication failed", row["error_message"])
        self.assertNotIn(TOKEN, row["error_message"])
        self.assertNotIn(TOKEN, str(calls))
        self.assertNotIn(TOKEN, (clone / ".git" / "config").read_text())

    def test_token_pasted_into_url_is_moved_to_token_column(self):
        req = routes.RepoCreateRequest(git_url=f"https://{TOKEN}@github.com/o/r.git")
        repo_id = routes.register_repo(req, BackgroundTasks())["id"]
        row = database.require_repo(repo_id)
        self.assertEqual((row["git_url"], row["github_token"], row["name"]), ("https://github.com/o/r.git", TOKEN, "o/r"))
        self.assertNotIn(TOKEN, str(routes.get_repo_detail(repo_id)) + str(routes.list_repos()))

    def test_database_is_readable_only_by_owner(self):
        self.assertEqual(config.DB_PATH.stat().st_mode & 0o777, 0o600)


class AccessPasswordTest(unittest.TestCase):
    def visit(self, host, given=None):
        headers = [(b"authorization", b"Basic " + base64.b64encode(f"any:{given}".encode()))] if given is not None else []
        request = Request({"type": "http", "method": "GET", "path": "/", "headers": headers, "query_string": b"", "client": (host, 1)})

        async def page(_):
            return Response("ok")
        return asyncio.run(security.require_password_from_other_pcs(request, page)).status_code

    def test_asks_other_pcs_only_when_a_password_is_set(self):
        for from_command, from_env, password in (("", "", ""), ("", "env pw", "env pw"), ("명령:pw", "env pw", "명령:pw")):
            with self.subTest(password), mock.patch.object(config, "CHOSEN_PASSWORD", from_command), \
                    mock.patch.dict(os.environ, {"VIBE_TRACKER_PASSWORD": from_env}):
                self.assertEqual(security.get_access_password(), password)
                self.assertEqual(self.visit("127.0.0.1"), 200)
                self.assertEqual(self.visit("192.168.0.7"), 401 if password else 200)
                self.assertEqual(self.visit("192.168.0.7", "wrong"), 401 if password else 200)
                self.assertEqual(self.visit("192.168.0.7", password), 200)

    def test_opens_to_other_pcs_only_with_a_port(self):
        for argv, port, local in (([], 8000, True), (["--local"], 8000, True), (["--pw", "x"], 8000, True),
                                  (["--port", "9000"], 9000, False), (["--port", "8000"], 8000, False), (["--port", "9000", "--local"], 9000, True)):
            with self.subTest(argv):
                args = vibe_tracker_app.read_arguments(argv)
                self.assertEqual((args.port, args.local), (port, local))

    def test_command_line_password(self):
        self.assertIsNone(vibe_tracker_app.read_arguments([]).pw)
        self.assertEqual(vibe_tracker_app.read_arguments(["--pw", " 우리팀 1 "]).pw, "우리팀 1")
        with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):   # 빈 변수를 넘겨 비밀번호 없이 열리지 않게
            vibe_tracker_app.read_arguments(["--pw", ""])


class DeleteRepositoryTest(TrackerTestCase):
    def test_managed_clone_is_removed(self):
        clone, other = self.make_repo(config.REPOS_DIR / "r_1"), self.make_repo(config.REPOS_DIR / "r_2")
        repo_id = self.add_row(clone, False)
        self.run_bg(routes.delete_repo, repo_id)
        self.assertFalse(clone.exists())
        self.assertTrue(other.exists())
        with self.assertRaises(HTTPException):
            routes.get_repo_detail(repo_id)

    def test_originals_and_unexpected_paths_are_never_removed(self):
        original = self.make_repo(self.tmp / "my project")
        inside = self.make_repo(config.REPOS_DIR / "local_inside")      # REPOS_DIR 안이라도 로컬 원본이면 그대로
        link = config.REPOS_DIR / "link"
        link.symlink_to(original)
        cases = [
            (original, True), (inside, True), (original, False), (link, False), (config.REPOS_DIR, False),
            (config.BASE_DATA_DIR, False), (config.REPOS_DIR / ".." / ".." / "my project", False), ("", False),
        ]
        for i, (path, is_local) in enumerate(cases):
            with self.subTest(path=str(path), is_local=is_local):
                self.run_bg(routes.delete_repo, self.add_row(path, is_local, url=f"u{i}"))
                for p in (original / "app.py", inside / "app.py", config.DB_PATH):
                    self.assertTrue(p.exists())

    def test_folder_shared_with_another_row_is_kept(self):
        clone = self.make_repo(config.REPOS_DIR / "r_1")
        first = self.add_row(clone, False, url="a")
        self.add_row(clone, False, url="b")
        self.run_bg(routes.delete_repo, first)
        self.assertTrue(clone.exists())


class LocalRepositoryTest(TrackerTestCase):
    def test_saving_does_not_rewrite_document_or_revive_closed_issue(self):
        repo = self.make_repo(self.tmp / "src")
        docs = repo / "docs" / "issues"
        docs.mkdir(parents=True)
        (docs / "ISS-001-long-name.md").write_text(IssueDocumentTest.EXISTING.replace("ISS-007", "ISS-001"))
        (docs / "ISS-002.md").write_text("---\nid: ISS-002\ntitle: 닫힌 것\n---\n\n## 원인\n\n옛 원인\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "docs")
        git(repo, "rm", "-q", "docs/issues/ISS-002.md")
        git(repo, "commit", "-qm", "fix: 고침\n\nIssue: ISS-002")
        repo_id = self.add_row(repo, True, url=str(repo))
        repo_sync.sync_single_repo(repo_id, True)

        issues = routes.get_repo_detail(repo_id)["data"]["issues"]
        self.assertEqual(issues["ISS-002"]["why_summary"], "옛 원인")
        self.assertEqual(issues["ISS-002"]["status"], "완료")

        for iid in ("ISS-001", "ISS-002"):
            routes.upsert_issue_note(repo_id, routes.IssueUpsertRequest(issue_id=iid, title="새 \"제목\"", why_summary="새 원인", verified=True))
        self.assertEqual([p.name for p in docs.iterdir()], ["ISS-001-long-name.md"])
        self.assertIn("- 하루째", (docs / "ISS-001-long-name.md").read_text())
        issues = routes.get_repo_detail(repo_id)["data"]["issues"]
        self.assertEqual(issues["ISS-002"]["status"], "완료")
        self.assertEqual(issues["ISS-001"]["status"], "해결 중")
        self.assertEqual(issues["ISS-001"]["title"], '새 "제목"')

    def test_issue_id_cannot_escape_the_issue_folder(self):
        repo = self.make_repo(self.tmp / "src")
        repo_id = self.add_row(repo, True, url=str(repo))
        for bad in ("../../evil", "ISS-../../../evil", "a/b", "a\\b", "-x/.."):
            with self.subTest(bad=bad), self.assertRaises(HTTPException) as ctx:
                routes.upsert_issue_note(repo_id, routes.IssueUpsertRequest(issue_id=bad, title="x"))
            self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(routes.upsert_issue_note(repo_id, routes.IssueUpsertRequest(title="x"))["issue_id"], "ISS-001")

    def test_branch_list_of_original_folder_and_clone(self):
        origin = self.make_repo(self.tmp / "origin")
        git(origin, "branch", "feat/login")
        clone = self.tmp / "clone"
        git(self.tmp, "clone", "-q", str(origin), str(clone))
        for path, is_local in ((origin, True), (clone, False)):
            repo_id = self.add_row(path, is_local, url=str(path))
            self.assertEqual(sorted(routes.get_repo_branches(repo_id)["branches"]), ["feat/login", "main"])
        missing = self.add_row(self.tmp / "not-cloned-yet", False)
        self.assertEqual(routes.get_repo_branches(missing)["branches"], [])

    def test_branch_name_cannot_be_a_git_option(self):
        for bad in ("--upload-pack=x", "-f", "a b", "a..b"):
            with self.assertRaises(ValueError):
                repo_sync.validate_branch(bad)
        self.assertEqual(repo_sync.validate_branch(" feat/로그인-1 "), "feat/로그인-1")

    def test_statistics_leave_out_markdown(self):
        repo = self.make_repo(self.tmp / "src")
        for n in range(2):
            for name in ("one.py", "two.py", "guide.md", "NOTES.MD"):
                (repo / name).write_text(f"{n}\n")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", f"ISS-001 고침 {n}")
        snap = git_analyzer.analyze_repository(self.add_row(repo, True, url=str(repo)), repo)
        for period, rows in snap["period_stats"].items():
            paths = [r["path"] for r in rows]
            self.assertIn("one.py", paths, period)
            self.assertFalse([x for x in paths if x.lower().endswith(".md")], period)
        self.assertEqual(snap["couplings"], [{"file_a": "one.py", "file_b": "two.py", "count": 2}])
        self.assertEqual({"one.py", "two.py"} - {f["path"] for f in snap["files"]}, set())
        self.assertFalse([f["path"] for f in snap["files"] if f["path"].lower().endswith(".md")])

    def test_new_head_reuses_old_stats_and_equals_full_analysis(self):
        repo = self.make_repo(self.tmp / "src")
        repo_id = self.add_row(repo, True, url=str(repo))
        git_analyzer.analyze_repository(repo_id, repo)
        (repo / "app.py").write_text("print(2)\nprint(3)\n")
        git(repo, "commit", "-qam", "ISS-003 고침")
        incremental = git_analyzer.analyze_repository(repo_id, repo)
        git_analyzer._history_cache.clear()
        self.assertEqual(incremental, git_analyzer.analyze_repository(repo_id, repo))
        stats = incremental["files"][0]
        self.assertEqual((stats["path"], stats["commit_count"], stats["lines_added"]), ("app.py", 2, 3))


class RenumberedIssueTest(TrackerTestCase):
    """다른 브랜치에서 같은 번호를 먼저 쓰고 머지하며 번호를 바꾼 경우 (예: ISS-007 → ISS-010)."""

    def write(self, repo, iid, title):
        (repo / "docs" / "issues" / f"{iid}.md").write_text(f"---\nid: {iid}\ntitle: {title}\n---\n\n## 증상\n\n- {title}\n")

    def test_commit_with_old_number_moves_to_the_renumbered_issue(self):
        repo = self.make_repo(self.tmp / "src")
        (repo / "docs" / "issues").mkdir(parents=True)
        self.write(repo, "ISS-001", "로그인 옛 제목")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "docs: ISS-001 로그인")
        self.write(repo, "ISS-001", "로그인")
        git(repo, "commit", "-qam", "docs: ISS-001 제목 다듬기")
        git(repo, "checkout", "-qb", "multi", "HEAD~1")
        self.write(repo, "ISS-001", "검색")
        git(repo, "commit", "-qam", "docs: ISS-001 검색 기록")
        multi_commit = git(repo, "rev-parse", "--short", "HEAD")
        # 머지하며 multi 의 이슈를 ISS-002 로 옮기고 ISS-001 은 main 것을 씁니다.
        git(repo, "merge", "-q", "--no-commit", "-X", "theirs", "main")
        self.write(repo, "ISS-002", "검색")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "Merge main into multi — 이슈 번호 main 기준(ISS-002)")
        git(repo, "checkout", "-q", "main")
        git(repo, "merge", "-q", "--no-ff", "-m", "Merge multi", "multi")

        repo_id = self.add_row(repo, True, url=str(repo))
        snap = git_analyzer.analyze_repository(repo_id, repo)
        commits = {iid: [c["message"] for c in snap["issues"][iid]["commits"]] for iid in ("ISS-001", "ISS-002")}
        self.assertEqual(commits["ISS-001"], ["docs: ISS-001 제목 다듬기", "docs: ISS-001 로그인"])  # 옛 제목 커밋은 그대로
        self.assertIn("docs: ISS-001 검색 기록", commits["ISS-002"])
        self.assertEqual(snap["renumbered"], {multi_commit: {"ISS-001": "ISS-002"}})

        full = git(repo, "rev-parse", multi_commit)
        links = pull_links.link_pull([], [(full, "docs: ISS-001 검색 기록")], [], snap["issues"], {}, Counter(), snap["renumbered"])
        self.assertEqual([l["issue_id"] for l in links], ["ISS-002"])


class BriefingTest(TrackerTestCase):
    def test_splits_sections_in_the_styles_models_use(self):
        for text in (
            "[WHY] 조건 누락\n[HOW] 조건 추가\n두 번째 줄\n[TRADEOFF] 느려짐\n[QUIZ] 왜?",
            "**[WHY] 근본 원인**\n조건 누락\n\n**[HOW] 해결 과정**: 조건 추가\n두 번째 줄\n\n### [TRADE-OFF] 트레이드오프 및 주의사항\n느려짐\n\n4. [QUIZ] 왜?\n",
            "안녕하세요.\n\n### [WHY] 근본 원인:\n조건 누락\n---\n### [HOW]\n조건 추가\n두 번째 줄\n\n[tradeoff]: 느려짐\n\n[QUIZ] 확인 질문: 왜?",
        ):
            with self.subTest(text=text[:20]):
                self.assertEqual(briefing_service.parse_briefing(text), {
                    "why_summary": "조건 누락", "how_summary": "조건 추가\n두 번째 줄", "tradeoff_summary": "느려짐", "quiz_question": "왜?"})

    def test_sentence_starting_with_the_label_is_kept(self):
        self.assertEqual(briefing_service.parse_briefing("[WHY] 근본 원인은 순서입니다")["why_summary"], "근본 원인은 순서입니다")
        self.assertEqual(set(briefing_service.parse_briefing("표시 없는 글").values()), {""})

    def test_failed_call_falls_back_with_a_reason_but_without_the_key(self):
        with mock.patch.object(config, "ENV_GEMINI_API_KEY", TOKEN), \
                mock.patch.object(ai_client, "call_gemini", side_effect=ai_client.AiError("HTTP 400")):
            result = briefing_service.create_briefing("제목", "abc1234", "+++ b/app.py\n+x\n", "", "")
        self.assertEqual(result["mode"], "local_draft")
        self.assertIn("HTTP 400", result["notice"])
        self.assertTrue(result["why_summary"] and result["quiz_question"])
        self.assertNotIn(TOKEN, str(result))

    def test_english_screen_gets_an_english_briefing(self):
        draft = briefing_service.create_briefing("Title", "abc1234", "+++ b/app.py\n+x\n", "", "", "en")
        self.assertNotRegex(str(draft), r"[가-힣]")
        with mock.patch.object(config, "ENV_GEMINI_API_KEY", TOKEN), \
                mock.patch.object(ai_client, "call_gemini", return_value="[WHY] a\n[HOW] b\n[TRADEOFF] c\n[QUIZ] d") as call:
            briefing_service.create_briefing("Title", "abc1234", "+x\n", "", "", "en")
            self.assertIn("영어로 작성", call.call_args[0][0])
            briefing_service.create_briefing("제목", "abc1234", "+x\n", "", "")
            self.assertNotIn("영어로 작성", call.call_args[0][0])


class AiClientTest(TrackerTestCase):
    def test_http_error_message_has_a_hint_and_no_key(self):
        def fail(req, timeout):
            raise urllib.error.HTTPError(req.full_url, 404, TOKEN, {}, io.BytesIO(TOKEN.encode()))

        with mock.patch.object(config, "ENV_GEMINI_API_KEY", TOKEN), mock.patch("urllib.request.urlopen", side_effect=fail):
            with self.assertRaises(ai_client.AiError) as ctx:
                ai_client.ask_ai("q", "s")
        self.assertEqual(str(ctx.exception), "Gemini 호출 실패(HTTP 404, 모델을 찾을 수 없습니다)")

    def test_next_provider_answers_when_the_first_fails(self):
        with mock.patch.multiple(config, ENV_GEMINI_API_KEY="a" * 8, ENV_OPENAI_API_KEY="b" * 8), \
                mock.patch.object(ai_client, "call_gemini", side_effect=ai_client.AiError("x")), \
                mock.patch.object(ai_client, "call_openai", return_value="답"):
            self.assertEqual(ai_client.ask_ai("q", "s"), ("openai", "답"))

    def test_claude_key_is_saved_used_and_masked_but_never_returned(self):
        status = routes.update_ai_settings(routes.AiSettingsUpdateRequest(ai_provider="claude", claude_api_key=f" {TOKEN} "))
        self.assertEqual((status["ai_provider"], status["has_claude_key"], status["has_db_claude"]), ("claude", True, True))
        self.assertNotIn(TOKEN, str(status))
        self.assertEqual(ai_client.usable_providers(), [("claude", TOKEN)])
        self.assertNotIn(TOKEN, security.mask_secrets(f"오류 {TOKEN}"))
        routes.update_ai_settings(routes.AiSettingsUpdateRequest(ai_provider="auto"))  # 보내지 않은 키는 그대로
        with mock.patch.object(ai_client, "call_claude", return_value="답"):
            self.assertEqual(ai_client.ask_ai("q", "s"), ("claude", "답"))

    def test_database_made_before_claude_keeps_its_keys(self):
        with database.get_db() as conn:
            conn.execute("UPDATE app_settings SET openai_api_key = 'old-openai-key'")
            conn.execute("ALTER TABLE app_settings DROP COLUMN claude_api_key")
        database.init_db()
        cfg = database.get_ai_config()
        self.assertEqual((cfg["openai_api_key"], cfg["claude_api_key"]), ("old-openai-key", ""))

    def test_missing_anthropic_package_is_explained(self):
        with mock.patch.dict(sys.modules, {"anthropic": None}), self.assertRaises(ai_client.AiError) as ctx:
            ai_client.call_claude("q", TOKEN, "s", False, 5)
        self.assertIn("pip install", str(ctx.exception))


@unittest.skipUnless(importlib.util.find_spec("anthropic"), "anthropic 패키지가 없음")
class ClaudeCallTest(unittest.TestCase):
    """진짜 SDK 로 이 PC 의 가짜 서버를 부릅니다."""

    def ask(self, stop_reason="end_turn", status=200, error=False):
        seen = {}
        events = [
            {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": [],
                                                  "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
            {"type": "content_block_stop", "index": 0},
            {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "답"}},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None}, "usage": {"output_tokens": 2}},
            {"type": "message_stop"},
        ]
        if error:
            events[4:] = [{"type": "error", "error": {"type": "overloaded_error", "message": TOKEN}}]

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                seen.update(json.loads(self.rfile.read(int(self.headers["Content-Length"]))), headers=str(self.headers))
                self.send_response(status)
                self.send_header("Content-Type", "text/event-stream" if status == 200 else "application/json")
                self.end_headers()
                if status == 200:
                    self.wfile.write("".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode())
                else:
                    self.wfile.write(json.dumps({"type": "error", "error": {"type": "x", "message": TOKEN}}).encode())

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        try:
            with mock.patch.dict(os.environ, {"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}", "NO_PROXY": "127.0.0.1"}):
                return ai_client.call_claude("질문", TOKEN, "역할", False, 5), seen
        finally:
            server.shutdown()
            server.server_close()

    def test_answer_is_the_text_without_thinking(self):
        answer, seen = self.ask()
        self.assertEqual(answer, "답")
        self.assertEqual((seen["model"], seen["system"]), (ai_client.CLAUDE_MODEL, "역할"))
        self.assertIn(TOKEN, seen["headers"])
        self.assertEqual(seen["messages"], [{"role": "user", "content": "질문"}])

    def test_failures_have_a_reason_and_no_key(self):
        for kwargs, reason in (
            ({"status": 401}, "HTTP 401, 키를 확인해 주세요"), ({"status": 404}, "HTTP 404, 모델을 찾을 수 없습니다"),
            ({"stop_reason": "refusal"}, "안전 정책에 따라 답하지 않았습니다"), ({"stop_reason": "max_tokens"}, "답이 너무 길어 중간에 잘렸습니다"),
            ({"error": True}, "답을 받는 중 끊겼습니다"),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ai_client.AiError) as ctx:
                self.ask(**kwargs)
            self.assertEqual(str(ctx.exception), reason)


class FeatureDocGeneratorTest(TrackerTestCase):
    ANSWER = json.dumps({"categories": [
        {"name": "화면 / 로그인", "slug": "../Login Page", "topics": "로그인", "features": [
            {"name": "이메일\n로그인", "summary": "## 로그인합니다", "kind": "화면 | 폼", "default": "-5", "overview": ["- 한다", 3],
             "settings": ["`a.b`: 1"], "files": ["./app.py", "없는파일.py", "../밖.py", 7], "docs": ["README.md", "none.md"]},
            {"name": ""}, "엉뚱한 값"]},
        {"name": "설정", "features": [{"name": "환경", "usage": "필요할 때 사용", "files": "app.py"}]},
        {"name": "빈 분야", "features": None}, 5]}, ensure_ascii=False)

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(config, "ENV_GEMINI_API_KEY", TOKEN)
        patcher.start()
        self.addCleanup(patcher.stop)
        feature_doc_generator._jobs.clear()
        self.repo = self.make_repo(self.tmp / "src")
        self.repo_id = self.add_row(self.repo, True, url=str(self.repo))
        repo_sync.sync_single_repo(self.repo_id, True)

    def generate(self, answer):
        side = {"side_effect": answer} if isinstance(answer, Exception) else {"return_value": answer}
        with mock.patch.object(ai_client, "call_gemini", **side) as call:
            self.run_bg(routes.generate_feature_docs, self.repo_id)
        return call

    def snapshot(self):
        return json.loads(database.find_repo(self.repo_id)["snapshot_json"])

    def test_english_screen_asks_for_english_docs(self):
        with mock.patch.object(ai_client, "call_gemini", return_value=self.ANSWER) as call:
            for lang in ("en", "ko"):
                feature_doc_generator.claim_job(self.repo_id)
                feature_doc_generator.run_job(self.repo_id, lang)
        english, korean = [c[0][0] for c in call.call_args_list]
        self.assertEqual(english, korean + feature_doc_generator.IN_ENGLISH)

    def test_draft_draws_the_map_without_touching_the_repository(self):
        self.generate(f"```json\n{self.ANSWER}\n```")
        snap = self.snapshot()
        self.assertTrue(snap["feature_docs_generated"])
        self.assertEqual([f["key"] for f in snap["feature_docs"]], ["설정 / 환경", "화면 · 로그인 / 이메일 로그인"])
        first = snap["feature_docs"][1]
        self.assertEqual((first["summary"], first["files"], first["usage"]), ("로그인합니다", ["app.py"], "사용 중"))
        self.assertEqual(snap["summary"]["tracked_features"], 2)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(feature_doc_generator.get_job_status(self.repo_id)["state"], "idle")
        self.assertEqual((first["doc_path"], first["default"]), ("docs/features/login-page.md", "-5"))
        self.assertEqual([i for i in snap["issues"]], [])

    def unzip(self, response, target):
        zipfile.ZipFile(io.BytesIO(response.body)).extractall(target)
        return sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file() and ".git/" not in p.as_posix())

    def run_tool(self, *args):
        return subprocess.run([sys.executable, "tools/docs/issues.py", *args], cwd=self.repo, capture_output=True, text=True)

    def test_draft_unpacks_into_the_navieye_layout(self):
        """받은 묶음을 풀면 이슈 도구가 고칠 것이 없고, 도구로 만든 이슈가 앱에서 기능에 연결된다."""
        (self.repo / "README.md").write_text("# 앱\n")
        (self.repo / "AGENTS.md").write_text("# 원래 규칙\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "readme")
        self.generate(self.ANSWER)
        names = self.unzip(routes.download_feature_docs(self.repo_id), self.repo)
        for name in ("docs/features/README.md", "docs/features/login-page.md", "docs/features/area-2.md", "docs/issues.md",
                     "tools/docs/issues.py", ".github/workflows/issues-github.yml", "CLAUDE.md"):
            self.assertIn(name, names)
        rules = (self.repo / "AGENTS.md").read_text()
        self.assertTrue(rules.startswith("# 원래 규칙\n") and "docs/issues.md" in rules)
        self.assertNotIn("{{", rules + (self.repo / ".github/workflows/issues-github.yml").read_text().replace("${{", ""))
        doc = (self.repo / "docs/features/login-page.md").read_text()
        for text in ("[← 기능 문서 목차](README.md)", "| [이메일 로그인](#이메일-로그인) | 화면 \\| 폼 | 사용 중 | -5 |",
                     "- **기본값**: -5\n\n### 개요\n\n- 한다\n\n### 설정", "### 관련 코드 · 문서\n\n- `app.py`\n- [README.md](../../README.md)"):
            self.assertIn(text, doc)
        self.assertIn("| [설정](area-2.md) | 환경 | 1 |", (self.repo / "docs/features/README.md").read_text())
        check = self.run_tool("index", "--check")
        self.assertEqual((check.returncode, check.stderr), (0, ""))
        # 작업 규칙의 본문 형식대로 GitHub 에 적은 이슈
        form = re.search(r"```markdown\n(.*?)```", rules, re.S).group(1).replace("   ", "")
        form = form.replace("ISS-번호", "ISS-001").replace("<분야> / <기능>", "설정 / 환경")
        iid, rec = github_issues.parse_issue({"number": 1, "title": "[ISS-001] 안 됨", "state": "open", "labels": [{"name": "상태: 발생"}], "body": form})
        self.assertEqual((iid, rec["status"], rec["features"]), ("ISS-001", "발생", ["설정 / 환경"]))
        self.assertFalse(rec["copied"])
        snap = git_analyzer.analyze_repository(self.repo_id, self.repo, {"records": {iid: rec}})
        self.assertFalse(snap["feature_docs_generated"])
        self.assertEqual({f["name"]: f["issues"] for f in snap["feature_docs"]}, {"이메일 로그인": [], "환경": ["ISS-001"]})

    def test_starter_has_the_kit_without_features_and_keeps_existing_files(self):
        (self.repo / "CLAUDE.md").write_text("@AGENTS.md\n내 글\n")
        (self.repo / "docs/issues").mkdir(parents=True)
        (self.repo / "docs/issues/README.md").write_text("내 목차\n")
        names = zipfile.ZipFile(io.BytesIO(routes.download_starter_docs(self.repo_id).body)).namelist()
        self.assertEqual(names, [".github/workflows/issues-github.yml", "AGENTS.md", "docs/features/README.md", "docs/issues.md", "tools/docs/issues.py"])

    def test_example_in_the_guide_is_valid(self):
        text = (config.STATIC_DIR / "feature_setup.js").read_text(encoding="utf-8")
        example = text.split("const FEATURE_DOC_EXAMPLE = t`", 1)[1].split("`;\n", 1)[0].replace("\\`", "`")
        self.unzip(routes.download_starter_docs(self.repo_id), self.repo)
        (self.repo / "docs/features/account.md").write_text(example)
        readme = self.repo / "docs/features/README.md"
        readme.write_text(readme.read_text().replace("|---|---|---|\n", "|---|---|---|\n| [로그인 · 계정](account.md) | 로그인 | 0 |\n", 1))
        self.assertEqual(self.run_tool("index").returncode, 0)
        self.assertIn("| [이메일 로그인](#이메일-로그인) | 화면 |", (self.repo / "docs/features/account.md").read_text())
        self.assertEqual(self.run_tool("index", "--check").returncode, 0)
        made = repo_sync.refresh_snapshot_only(self.repo_id)["feature_docs"]
        self.assertEqual([(f["key"], f["usage"]) for f in made], [("로그인 · 계정 / 이메일 로그인", "사용 중")])
        # 영어 화면의 예시도 같은 형식으로 읽혀야 합니다.
        english = json.loads(re.search(r"^const EN = (\{.*?^\});", (config.STATIC_DIR / "lang_en.js").read_text(encoding="utf-8"), re.S | re.M).group(1))
        (self.repo / "docs/features/account.md").write_text(english[example])
        self.assertEqual(self.run_tool("index").returncode, 0)
        made = repo_sync.refresh_snapshot_only(self.repo_id)["feature_docs"]
        self.assertEqual([(f["key"], f["usage"]) for f in made], [("Login and accounts / Email login", "사용 중")])

    def test_documents_in_the_repository_come_first(self):
        self.generate(self.ANSWER)
        docs = self.repo / "docs" / "features"
        docs.mkdir(parents=True)
        (docs / "a.md").write_text("# 진짜\n\n## 기능\n")
        repo_sync.refresh_snapshot_only(self.repo_id)
        self.assertFalse(self.snapshot()["feature_docs_generated"])
        self.assertEqual([f["key"] for f in self.snapshot()["feature_docs"]], ["진짜 / 기능"])
        with self.assertRaises(HTTPException) as ctx:
            routes.generate_feature_docs(self.repo_id, BackgroundTasks())
        self.assertEqual(ctx.exception.status_code, 409)

    def test_failure_is_reported_and_keeps_the_previous_draft(self):
        self.generate(self.ANSWER)
        for answer, text in ((ai_client.AiError("HTTP 429"), "HTTP 429"), ("모르겠습니다", "찾지 못했습니다"), ("{}", "찾지 못했습니다"),
                             (RuntimeError(TOKEN), "서버 로그")):
            with self.subTest(text=text):
                logging.disable(logging.CRITICAL)
                self.addCleanup(logging.disable, logging.NOTSET)
                self.generate(answer)
                status = feature_doc_generator.get_job_status(self.repo_id)
                self.assertEqual(status["state"], "error")
                self.assertIn(text, status["error"])
                self.assertNotIn(TOKEN, str(status))
                self.assertEqual(len(self.snapshot()["feature_docs"]), 2)

    def test_second_click_does_not_start_again(self):
        first, second = BackgroundTasks(), BackgroundTasks()
        routes.generate_feature_docs(self.repo_id, first)
        self.assertEqual(routes.generate_feature_docs(self.repo_id, second)["state"], "running")
        self.assertEqual((len(first.tasks), len(second.tasks)), (1, 0))

    def test_needs_a_key(self):
        with mock.patch.object(config, "ENV_GEMINI_API_KEY", ""):
            self.assertEqual(routes.get_feature_docs_status(self.repo_id)["ai_name"], "")
            with self.assertRaises(HTTPException) as ctx:
                routes.generate_feature_docs(self.repo_id, BackgroundTasks())
        self.assertEqual(ctx.exception.status_code, 400)

    def test_secrets_and_outside_files_are_not_sent(self):
        outside = self.tmp / "outside.py"
        outside.write_text("def outside_function():\n")
        (self.repo / "link.py").symlink_to(outside)
        (self.repo / ".env").write_text("X=1\n")
        (self.repo / "my_secrets.py").write_text("def hidden():\n")
        (self.repo / "README.md").write_text(f"키는 {TOKEN}\n")
        (self.repo / "app.py").write_text("def visible():\n    password = 'body-text'\n")
        (self.repo / "app.yaml").write_text("keypoint: 3\napi_key: plain-yaml-value\ndbPassword: plain-camel\n")
        (self.repo / "const.py").write_text("MAX_RETRY = 5\nAPI_TOKEN = 'plain-const'\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "files")
        prompt = self.generate(self.ANSWER).call_args[0][0]
        for text in ("def visible():", "keypoint: 3", "MAX_RETRY = 5"):
            self.assertIn(text, prompt)
        for text in (TOKEN, "plain-yaml-value", "plain-camel", "plain-const", "outside_function", "body-text", "my_secrets", ".env"):
            self.assertNotIn(text, prompt)

    def test_deleting_the_repository_removes_the_draft(self):
        self.generate(self.ANSWER)
        self.assertTrue(config.generated_docs_dir(self.repo_id).is_dir())
        self.run_bg(routes.delete_repo, self.repo_id)
        self.assertFalse(config.generated_docs_dir(self.repo_id).exists())
        self.assertTrue((self.repo / "app.py").exists())


class PageTest(unittest.TestCase):
    def open(self, query=""):
        return routes.serve_main_ui(Request({"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": query.encode()}))

    def test_main_page_is_the_workflow_map(self):
        for query, page in (("", "/workflow"), ("repo_id=1", "/workflow?repo_id=1"), ("repo_id=1&feature=A%20/%20B", "/featuremap?repo_id=1&feature=A%20/%20B")):
            self.assertEqual(self.open(query).headers["location"], page)
        self.assertNotEqual(routes.serve_workspace_ui().body, routes.serve_featuremap_ui().body)

    def test_old_issue_and_pull_addresses_go_to_the_workspace(self):
        for query in ("repo_id=1&issue_id=ISS-007", "repo_id=1&pull=76"):
            self.assertEqual(self.open(query).headers["location"], f"/workspace?{query}")


class UpdateCheckTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.multiple(update_check, _latest_tag="", _read_on=None, _ask_after=0.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def check(self, answer, current="v1.9.0"):
        with mock.patch.object(config, "APP_VERSION", current), mock.patch.object(update_check, "github_get", side_effect=answer) as ask:
            return update_check.find_update(), update_check.find_update(), ask

    def test_tells_only_about_newer_releases(self):
        for tag, newer in (("v1.10.0", True), ("v2.0.0", True), ("v1.9.0", False), ("v1.8.9", False), ("nightly", False)):
            with self.subTest(tag), mock.patch.object(update_check, "_read_on", None):
                found, _, _ = self.check([{"tag_name": tag}])
                self.assertEqual(found["latest"], tag if newer else "")
                self.assertEqual(found["url"], f"https://github.com/{config.APP_REPO}/releases/tag/{tag}" if newer else "")

    def test_asks_github_once_and_without_a_token(self):
        first, second, ask = self.check([{"tag_name": "v1.10.0"}])
        self.assertEqual(first, second)
        ask.assert_called_once_with(f"/repos/{config.APP_REPO}/releases/latest", "")

    def test_asks_again_only_when_the_date_changes(self):
        with mock.patch.object(update_check, "date") as day:
            day.today.return_value = date(2026, 1, 1)
            self.check([{"tag_name": "v1.9.0"}])
            found, _, ask = self.check([{"tag_name": "v1.10.0"}])
            self.assertEqual(found["latest"], "")
            ask.assert_not_called()
            day.today.return_value = date(2026, 1, 2)
            found, _, ask = self.check([{"tag_name": "v1.10.0"}])
            self.assertEqual(found["latest"], "v1.10.0")
            ask.assert_called_once()

    def test_says_nothing_when_github_cannot_be_read(self):
        found, _, ask = self.check(HTTPException(status_code=502, detail="x"))
        self.assertEqual(found["latest"], "")
        ask.assert_called_once()

    def test_tells_the_terminal_when_the_app_starts(self):
        for answer, text in (([{"tag_name": "v1.10.0"}], "v1.10.0 is available (you have v1.9.0)"), ([{"tag_name": "v1.9.0"}], "up to date (v1.9.0)"),
                             (HTTPException(status_code=502, detail="x"), "could not reach GitHub")):
            with self.subTest(text), mock.patch.multiple(update_check, _latest_tag="", _read_on=None, _ask_after=0.0), \
                    mock.patch.object(config, "APP_VERSION", "v1.9.0"), mock.patch.object(update_check, "github_get", side_effect=answer), \
                    mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                update_check.announce()
                self.assertEqual(out.getvalue(), f"Update check: {text}\n")

    def test_version_is_not_older_than_the_newest_tag(self):
        """릴리즈하면서 APP_VERSION 을 올리지 않으면, 최신 버전을 쓰는 사람에게도 계속 업데이트 알림이 뜹니다."""
        found = subprocess.run(["git", "-C", str(config.APP_DIR), "tag", "--list", "v*"], capture_output=True, text=True)
        newest = max([update_check.version_numbers(tag) for tag in found.stdout.split()], default=())
        self.assertGreaterEqual(update_check.version_numbers(config.APP_VERSION), newest)


class AppUpdateTest(unittest.TestCase):
    """릴리즈가 있는 저장소와 그것을 clone 한 앱 폴더를 만들어, 실제 git 으로 업데이트해 봅니다."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.origin, self.app = Path(tmp.name) / "origin", Path(tmp.name) / "app"
        (self.origin / "tracker").mkdir(parents=True)
        git(self.origin, "init", "-q", "-b", "main")
        self.release("v1.0.0")
        git(self.origin, "clone", "-q", str(self.origin), str(self.app))
        self.old = git(self.app, "rev-parse", "HEAD")
        for patcher in (mock.patch.object(config, "APP_DIR", self.app),
                        mock.patch.multiple(app_update, RELEASE_URL=self.origin.as_uri(), server=mock.Mock(should_exit=False),
                                            restart_wanted=False, _requirements_at_start="")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def release(self, tag, app="", requirements=""):
        (self.origin / "vibe_tracker_app.py").write_text(app)
        (self.origin / "requirements.txt").write_text(requirements)
        (self.origin / "tracker" / "config.py").write_text(f"APP_VERSION = '{tag}'\n")
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "-qm", tag)
        git(self.origin, "tag", "-a", tag, "-m", tag)
        return git(self.origin, "rev-parse", "HEAD")

    def head(self):
        return git(self.app, "rev-parse", "HEAD")

    def assert_refused(self, reason):
        with self.assertRaises(app_update.UpdateRefused) as ctx:
            app_update.install("v1.1.0")
        self.assertIn(reason, str(ctx.exception))

    def test_moves_to_the_release_and_not_past_it(self):
        new = self.release("v1.1.0")
        self.release("v1.2.0")
        app_update.install("v1.1.0")
        self.assertEqual(self.head(), new)
        self.assertEqual(git(self.app, "branch", "--show-current"), "main")
        self.assertEqual(git(self.app, "status", "--porcelain"), "")

    def test_works_on_a_shallow_checkout_of_a_tag(self):
        self.release("v1.0.1")
        shallow = self.app.with_name("shallow")
        git(self.origin, "clone", "-q", "--depth", "1", "--branch", "v1.0.1", self.origin.as_uri(), str(shallow))
        new = self.release("v1.1.0")
        with mock.patch.object(config, "APP_DIR", shallow):
            app_update.install("v1.1.0")
        self.assertEqual(git(shallow, "rev-parse", "HEAD"), new)

    def test_after_a_manual_pull_it_only_needs_the_restart(self):
        self.release("v1.1.0")
        later = self.release("v1.1.1")
        git(self.app, "pull", "-q")
        app_update.install("v1.1.0")
        self.assertEqual(self.head(), later)

    def test_keeps_edited_files(self):
        self.release("v1.1.0")
        (self.app / "vibe_tracker_app.py").write_text("# 내가 고침\n")
        self.assert_refused("vibe_tracker_app.py")
        self.assertEqual((self.app / "vibe_tracker_app.py").read_text(), "# 내가 고침\n")
        self.assertEqual(self.head(), self.old)

    def test_keeps_my_own_commits(self):
        self.release("v1.1.0")
        git(self.app, "commit", "-q", "--allow-empty", "-m", "mine")
        mine = self.head()
        self.assert_refused("릴리즈에 없는 커밋")
        self.assertEqual(self.head(), mine)

    def test_a_version_that_does_not_start_is_not_installed(self):
        self.release("v1.1.0", app="import no_such_module_here\n")
        self.assert_refused("no_such_module_here")
        self.assertEqual(self.head(), self.old)

    def test_installs_packages_only_when_the_list_changed(self):
        self.release("v1.1.0", requirements="some-package\n")
        real, calls = app_update.run_python, []

        def run(args, folder, timeout):
            calls.append(args[:3])
            if "pip" in args:
                raise RuntimeError("설치 실패")
            return real(args, folder, timeout)

        with mock.patch.object(app_update, "run_python", side_effect=run):
            self.assert_refused("설치 실패")
            self.assertEqual(self.head(), self.old)
            with mock.patch.object(app_update, "_requirements_at_start", "some-package\n"):
                app_update.install("v1.1.0")
        self.assertEqual([args for args in calls if "pip" in args], [["-m", "pip", "install"]])

    def test_a_missing_release_leaves_everything(self):
        self.assert_refused("새 버전을 받지 못했습니다")
        self.assertEqual(self.head(), self.old)

    def test_a_folder_without_git_cannot_be_updated(self):
        self.assertTrue(app_update.can_install())
        inside = self.app / "unzipped"   # 다른 저장소 안에 푼 ZIP
        inside.mkdir()
        with mock.patch.object(config, "APP_DIR", inside):
            self.assertFalse(app_update.can_install())
        with mock.patch.object(app_update, "server", None):
            self.assertFalse(app_update.can_install())

    def ask(self, client="127.0.0.1", host="localhost:8000", origin=None, version="v1.1.0"):
        headers = [(b"host", host.encode())] + ([(b"origin", origin.encode())] if origin else [])
        request = Request({"type": "http", "method": "POST", "path": "/api/update", "query_string": b"", "scheme": "http",
                           "headers": headers, "client": (client, 5000), "server": ("127.0.0.1", 8000)})
        bg = BackgroundTasks()
        with mock.patch.object(routes, "find_update", return_value={"latest": "v1.1.0"}):
            try:
                routes.install_update(routes.AppUpdateRequest(version=version), request, bg)
            except HTTPException as exc:
                return exc.status_code
        for task in bg.tasks:
            task.func()
        return 200

    def test_only_this_apps_own_page_can_start_it(self):
        self.release("v1.1.0")
        for refused in ({"client": "192.168.0.5"}, {"origin": "https://evil.example"}, {"origin": "null"},
                        {"host": "evil.example:8000", "origin": "http://evil.example:8000"}):
            with self.subTest(refused):
                self.assertEqual(self.ask(**refused), 403)
        self.assertEqual(self.ask(version="v9.0.0"), 409)
        self.assertEqual(self.head(), self.old)
        self.assertFalse(app_update.server.should_exit)
        self.assertEqual(self.ask(origin="http://localhost:8000"), 200)
        self.assertNotEqual(self.head(), self.old)
        self.assertTrue(app_update.server.should_exit and app_update.restart_wanted)

    def test_restart_uses_the_same_command(self):
        with mock.patch.object(sys, "orig_argv", ["python", "-B", "vibe_tracker_app.py", "--port", "9000", "--pw", "a b"], create=True), \
                mock.patch.object(app_update.os, "name", "posix"), mock.patch.object(app_update.os, "execv") as run:
            app_update.restart()
        run.assert_called_once_with(sys.executable, [sys.executable, "-B", "vibe_tracker_app.py", "--port", "9000", "--pw", "a b"])


class InstallTest(unittest.TestCase):
    """vibetracker 명령을 셸 설정 파일에 등록합니다. 진짜 홈 폴더는 건드리지 않습니다."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def test_finds_the_files_the_shells_read(self):
        zsh, bash, mac = (self.home / name for name in (".zshrc", ".bashrc", ".bash_profile"))
        with mock.patch.object(sys, "platform", "linux"):
            self.assertEqual(install.find_rc_files(self.home, "/bin/fish"), [])
            self.assertEqual(install.find_rc_files(self.home, "/usr/bin/zsh"), [zsh])
            bash.write_text("")
            self.assertEqual(install.find_rc_files(self.home, "/usr/bin/zsh"), [zsh, bash])
            self.assertEqual(install.find_rc_files(self.home, "/bin/bash", str(self.home / "z")), [bash])
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertEqual(install.find_rc_files(self.home, "/bin/bash"), [mac])

    def test_keeps_the_other_lines_and_registers_once(self):
        real, rc = self.home / "dotfiles", self.home / ".zshrc"
        real.write_bytes(b"alias a='b'\nbroken \xff byte")   # 끝에 줄바꿈이 없고, 링크로 걸어 둔 파일
        rc.symlink_to(real)
        self.assertTrue(install.register(rc))
        self.assertFalse(install.register(rc))
        with mock.patch.object(sys, "executable", "/new/python"):
            self.assertTrue(install.register(rc))
        real.write_bytes(real.read_bytes() + b"after=1\n")
        self.assertTrue(install.register(rc))
        text = real.read_bytes()
        self.assertTrue(rc.is_symlink())
        self.assertTrue(text.startswith(b"alias a='b'\nbroken \xff byte\n\n" + install.BEGIN.encode()))
        self.assertTrue(text.endswith(install.END.encode() + b"\nafter=1\n"))
        self.assertEqual(text.count(b"alias vibetracker="), 1)
        self.assertNotIn(b"/new/python", text)

    @unittest.skipIf(os.name == "nt", "sh 가 없습니다")
    def test_the_command_survives_spaces_and_quotes(self):
        app = self.home / "it's my app"
        app.mkdir()
        (app / "vibetracker.sh").write_text('echo "$VIBE_TRACKER_PYTHON|$1"\n')
        with mock.patch.object(install, "APP_DIR", app), mock.patch.object(sys, "executable", "/a b/python"):
            block = install.make_block()
        done = subprocess.run(["sh", "-c", block + "eval 'vibetracker stop'"], capture_output=True, text=True)
        self.assertEqual(done.stdout, "/a b/python|stop\n", done.stderr)

    @unittest.skipIf(os.name == "nt", "sh 가 없습니다")
    def test_options_do_not_start_the_installation(self):
        done = subprocess.run([sys.executable, "-B", install.__file__, "--help"], capture_output=True, text=True, env={**os.environ, "HOME": str(self.home)})
        self.assertIn("python install.py", done.stderr)
        self.assertEqual(list(self.home.iterdir()), [])

    @unittest.skipIf(os.name == "nt", "sh 가 없습니다")
    def test_restart_keeps_the_options(self):
        python, data, starts = self.home / "python", self.home / "data", self.home / "starts"
        # 앱 대신, 받은 옵션을 적고 켜져 있는 척하는 프로그램
        python.write_text(f"""#!/bin/sh
shift
for a in "$@"; do printf '[%s]' "$a"; done >> '{starts}'
echo >> '{starts}'
[ "$1" = --bad ] && exit 1
echo 'This PC:    http://localhost:9000'
[ "$1" = --local ] && echo 'Update check: v9.9.9 is available (you have v1.0.0)' || echo 'Update check: up to date (v1.0.0)'
echo 'Uvicorn running'
trap 'exit 0' TERM
while :; do sleep 0.1; done
""")
        python.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        env.update(VIBE_TRACKER_PYTHON=str(python), VIBE_TRACKER_DATA_DIR=str(data), SSH_CONNECTION="x")

        def command(*args):
            done = subprocess.run(["sh", str(Path(install.__file__).parent / "vibetracker.sh"), *args], capture_output=True, text=True, env=env, timeout=30)
            return done.returncode, done.stdout + done.stderr
        self.addCleanup(command, "stop")

        def pid():
            return (data / "server.pid").read_text()
        command("--port", "9000", "--pw", "a b*'c")
        first = pid()
        code, told = command("restart")
        self.assertEqual(code, 0)
        self.assertNotIn("pdate", told, "새 버전이 없으면 말하지 않음")
        second = pid()
        self.assertNotEqual(first, second)
        self.assertEqual((data / "server.options").stat().st_mode & 0o077, 0, "비밀번호가 있어 나만 읽음")
        self.assertEqual(command("restart", "--bad")[0], 1, "켜지 못하면 알려 줌")
        command("restart")                                     # 꺼져 있어도 켭니다.
        (data / "server.options").unlink()
        command("restart")                                     # 옵션을 적어 두지 않던 버전으로 켠 것
        told = command("restart", "--local")[1]
        self.assertIn("✔ Vibe Tracker has restarted\n⬆ Update available: v9.9.9 (you have v1.0.0)\n", told)
        self.assertNotIn("Update check", told)
        self.assertIn("Update available: v9.9.9", command()[1], "이미 켜져 있을 때도")
        self.assertIn("✔ Vibe Tracker is already running", command()[1])
        self.assertIn("■ Vibe Tracker has stopped", command("stop")[1])
        self.assertIn("■ Vibe Tracker is not running", command("stop")[1])
        started = command()[1]
        self.assertIn("✔ Vibe Tracker is running", started)
        self.assertNotIn("\033", started, "터미널이 아니면 색을 넣지 않음")
        kept = "[--port][9000][--pw][a b*'c]"
        self.assertEqual(starts.read_text().splitlines(), [kept, kept, "[--bad]", kept, "[--port][9000][--pw][a][b*'c]", "[--local]", ""])

    def test_does_not_register_when_the_packages_failed(self):
        with mock.patch.object(install.subprocess, "call", return_value=1), mock.patch.object(install, "register") as register:
            with self.assertRaises(SystemExit):
                install.main()
        register.assert_not_called()


class GithubNameTest(TrackerTestCase):
    def test_repository_detail_tells_where_the_code_is_on_github(self):
        repo = self.make_repo(self.tmp / "src")
        local = self.add_row(repo, True, url=str(repo))
        self.assertEqual(routes.get_repo_detail(local)["github_name"], "")
        git(repo, "remote", "add", "origin", f"https://x:{TOKEN}@github.com/o/local.git")
        detail = routes.get_repo_detail(local)
        self.assertEqual(detail["github_name"], "o/local")
        self.assertNotIn(TOKEN, str(detail))
        self.assertEqual(routes.get_repo_detail(self.add_row(repo, False))["github_name"], "o/r")


class GithubIssueTest(TrackerTestCase):
    """GitHub Issues 의 이슈 기록을 문서 · git 기록과 합칩니다."""

    def setUp(self):
        super().setUp()
        self.repo = self.make_repo(self.tmp / "src")
        docs = self.repo / "docs" / "issues"
        docs.mkdir(parents=True)
        for n in (1, 2, 4):
            (docs / f"ISS-00{n}.md").write_text(
                f"---\nid: ISS-00{n}\ntitle: 문서 {n}\nstatus: 발생\nhuman_verified: true\n---\n\n## 원인\n\n문서 원인 {n}\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "docs")
        git(self.repo, "rm", "-q", "docs/issues/ISS-002.md")
        git(self.repo, "commit", "-qm", "fix: 고침\n\nIssue: ISS-002")
        self.repo_id = self.add_row(self.repo, False)
        patcher = mock.patch.object(repo_sync, "update_clone")
        patcher.start()
        self.addCleanup(patcher.stop)

    def raw(self, n, status="원인 조사", state="open", reason=None, branch="multi", body="## 원인\n\nGitHub 원인", **kw):
        iid = f"ISS-{n:03d}"
        return {
            "number": n + 50, "title": f"[{iid}] GitHub 제목 {n}", "state": state, "state_reason": reason,
            "html_url": f"https://github.com/o/r/issues/{n + 50}",
            "labels": [{"name": "이슈 기록"}, {"name": f"상태: {status}"}],
            "body": f"<!-- r-issue: {iid} -->\n> [docs/issues/{iid}.md](https://github.com/o/r/blob/{branch}/docs/issues/{iid}.md)\n\n"
                    "| 상태 | 심각도 | 기능 | 발생일 | 앞선 커밋 | AI |\n|---|---|---|---|---|---|\n"
                    f"| 🟠 {status} | 경미 | 가 / 나, 다 \\| 라 | 2026-01-01 | abc1234 | 예 |\n\n{body}\n", **kw}

    def sync(self, raws=None, error=None):
        with mock.patch.object(github_issues, "github_get", return_value=raws, side_effect=error) as get:
            repo_sync.sync_single_repo(self.repo_id)
        detail = routes.get_repo_detail(self.repo_id)
        self.assertEqual(detail["status"], "ready", detail["error_message"])
        return detail, detail["data"]["issues"], get

    def test_issue_from_another_branch_is_shown(self):
        _, issues, get = self.sync([self.raw(3, body="## 원인\n\nGitHub 원인 `app.py` `none.py`\n\n관련: ISS-001")])
        rec = issues["ISS-003"]
        self.assertEqual((rec["title"], rec["status"], rec["features"]), ("GitHub 제목 3", "원인 조사", ["가 / 나", "다 | 라"]))
        self.assertEqual((rec["github_number"], rec["github_branch"], rec["doc_path"]), (53, "multi", "(GitHub #53)"))
        self.assertEqual((rec["mentioned_files"], rec["refs"], rec["related_commits"]), (["app.py"], ["ISS-001"], ["abc1234"]))
        self.assertIn("GitHub 원인", rec["why_summary"])
        self.assertEqual(issues["ISS-001"]["title"], "문서 1")   # GitHub 에 없는 이슈는 문서로
        self.assertIn("state=all", get.call_args[0][0])
        self.assertIsNone(routes.find_issue_doc(self.repo, "ISS-003", issues))

    def test_who_opened_each_issue(self):
        def add(n, name, email):
            (self.repo / "docs" / "issues" / f"ISS-{n:03d}.md").write_text(f"---\nid: ISS-{n:03d}\ntitle: {n} 번\n---\n\n본문 {n}\n")
            git(self.repo, "add", "-A")
            git(self.repo, "commit", "-qm", "docs", f"--author={name} <{email}>")
        add(6, "lee", "lee@example.com")
        add(7, "lee", "lee@example.com")
        add(8, "park", "12+park-gh@users.noreply.github.com")
        git(self.repo, "mv", "docs/issues/ISS-008.md", "docs/issues/ISS-009.md")
        git(self.repo, "commit", "-qm", "docs: 번호를 바꿈")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "fix: 바로 고침\n\nIssue: ISS-014", "--author=lee <lee@example.com>")
        git(self.repo, "checkout", "-qb", "other")
        add(10, "lee", "lee@example.com")
        git(self.repo, "checkout", "-q", "main")
        person, bot = {"login": "lee-gh", "type": "User"}, {"login": "github-actions[bot]", "type": "Bot"}
        _, issues, _ = self.sync([
            {**self.raw(6, user=person), "body": "<!-- r-issue: ISS-006 -->\n## 원인\n\n바로 적음"}, self.raw(7, user=bot), self.raw(10, user=bot),
            self.raw(9, user=person),      # 다른 사람의 이슈 파일을 옮겨 올림
            self.raw(11, user=person), self.raw(12, user=bot), self.raw(13),
            self.raw(14, user=bot, state="closed", reason="completed"),   # 닫는 커밋만 있어 자동화가 만든 이슈
        ])
        self.assertEqual({n: issues[f"ISS-{n:03d}"]["author"] for n in (6, 7, 9, 10, 11, 12, 13, 14)},
                         {6: "lee-gh", 7: "lee-gh", 9: "park-gh", 10: "lee-gh", 11: "lee-gh", 12: "", 13: "", 14: "lee-gh"})

    def test_stars_stay_after_a_sync(self):
        self.sync([])
        self.assertEqual(routes.star_issue(self.repo_id, "iss-001"), {"issue_id": "ISS-001", "starred": True})
        routes.star_issue(self.repo_id, "ISS-001")
        routes.star_issue(self.repo_id, "ISS-002")
        routes.unstar_issue(self.repo_id, "ISS-002")
        with self.assertRaises(HTTPException) as ctx:
            routes.star_issue(self.repo_id, "ISS-999")
        self.assertEqual(ctx.exception.status_code, 404)
        _, issues, _ = self.sync([self.raw(1)])
        self.assertEqual({i for i, rec in issues.items() if rec["starred"]}, {"ISS-001"})
        self.run_bg(routes.delete_repo, self.repo_id)
        with database.get_db() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM issue_stars").fetchone()[0], 0)

    def test_issue_written_on_github_without_a_file(self):
        """표 없이 첫 줄에 기능만 적은 본문 — 웹에서 고치면 줄바꿈이 CRLF 로 바뀝니다."""
        text = "<!-- r-issue: ISS-005 -->\n기능: 가 / 나, 다 / 라\n\n## 증상\n\n- 멈춤\n- 관련: ISS-001 — 같은 코드\n\n## 원인\n\n서보\n"
        for body in (text, text.replace("\n", "\r\n")):
            raw = {**self.raw(5, status="확인 필요"), "body": body}
            _, issues, _ = self.sync([raw])
            rec = issues["ISS-005"]
            self.assertEqual((rec["status"], rec["features"], rec["refs"]), ("확인 필요", ["가 / 나", "다 / 라"], ["ISS-001"]))
            shown = routes.get_issue_body(self.repo_id, "ISS-005")["body"].replace("\r\n", "\n")
            self.assertTrue(shown.startswith("## 증상\n\n- 멈춤"), repr(shown[:60]))

    def test_github_wins_over_the_file(self):
        _, issues, _ = self.sync([self.raw(1), self.raw(4, state="closed", reason="not_planned")])
        one = issues["ISS-001"]
        self.assertEqual((one["title"], one["status"], one["why_summary"]), ("GitHub 제목 1", "원인 조사", "GitHub 원인"))
        self.assertEqual((one["doc_path"], one["verified"]), ("docs/issues/ISS-001.md", True))
        self.assertEqual(issues["ISS-004"]["status"], "취소")

    def test_github_wins_over_the_closing_commit(self):
        """ISS-002 는 이 브랜치에 닫는 커밋이 있습니다."""
        seen = lambda raw: (lambda r: (r["title"], r["status"], r["why_summary"], r["github_number"]))(self.sync([raw])[1]["ISS-002"])
        # 파일을 옮겨 적은 본문으로 닫힌 이슈 — 닫을 때 적은 내용은 git 기록에만 있음
        self.assertEqual(seen(self.raw(2, state="closed", reason="completed")), ("GitHub 제목 2", "완료", "문서 원인 2", 52))
        # GitHub 에 바로 적은 이슈는 내용도 GitHub
        plain = {**self.raw(2, state="closed", reason="completed"), "body": "<!-- r-issue: ISS-002 -->\n기능: 가 / 나\n\n## 원인\n\n바로 적음"}
        self.assertEqual(seen(plain), ("GitHub 제목 2", "완료", "바로 적음", 52))
        # 다시 연 이슈
        self.assertEqual(seen(self.raw(2)), ("GitHub 제목 2", "원인 조사", "GitHub 원인", 52))

    def test_earlier_commits_in_the_trail_are_linked(self):
        head = git(self.repo, "rev-parse", "HEAD~1").strip()[:7]
        raw = {**self.raw(5), "body": f"기능: 가 / 나\n\n## 경과\n\n- 2026-01-02 옮김 — 발생일 2026-01-01 · 앞선 커밋 {head} · 브랜치 x"}
        self.assertEqual([c["hash"][:7] for c in self.sync([raw])[1]["ISS-005"]["commits"]], [head])

    def test_commits_picked_for_a_github_issue_are_linked(self):
        head = git(self.repo, "rev-parse", "HEAD~1").strip()[:7]
        table = "| 상태 | 앞선 커밋 |\n|---|---|\n| 발생 | - |\n"
        for top in ("기능: 가 / 나\n", "", table + "\n"):
            with self.subTest(top=top):
                rec = self.sync([{**self.raw(5), "body": f"{top}앞선 커밋: {head}\n\n## 증상\n\n느림"}])[1]["ISS-005"]
                self.assertEqual([(c["hash"][:7], c["manual"]) for c in rec["commits"]], [(head, False)])
                self.assertEqual(routes.get_issue_body(self.repo_id, "ISS-005")["body"].strip(), "## 증상\n\n느림")

    def test_note_title_does_not_replace_the_github_title(self):
        self.sync([self.raw(3)])
        routes.upsert_issue_note(self.repo_id, routes.IssueUpsertRequest(issue_id="ISS-003", title="내 제목", why_summary="내 이해"))
        rec = routes.get_repo_detail(self.repo_id)["data"]["issues"]["ISS-003"]
        self.assertEqual((rec["title"], rec["why_summary"]), ("GitHub 제목 3", "내 이해"))

    def test_new_note_makes_no_file_in_a_github_repository(self):
        for url, made in (("https://github.com/o/local.git", False), (str(self.repo), True)):
            with self.subTest(url=url):
                git(self.repo, "remote", "add" if not made else "set-url", "origin", url)
                repo_id = self.add_row(self.repo, True, url=str(self.repo) + ("/" if made else ""))
                with mock.patch.object(github_issues, "github_get", return_value=[]):
                    repo_sync.sync_single_repo(repo_id, True)
                routes.upsert_issue_note(repo_id, routes.IssueUpsertRequest(issue_id="ISS-090", title="새 이슈"))
                self.assertEqual((self.repo / "docs/issues/ISS-090.md").exists(), made)

    def test_change_on_github_is_picked_up_without_a_new_commit(self):
        first, _, _ = self.sync([self.raw(1)])
        same, _, _ = self.sync([self.raw(1)])
        self.assertEqual(same["issues_revision"], first["issues_revision"])
        with mock.patch.object(repo_sync, "store_snapshot") as store:
            self.sync([self.raw(1)])
            store.assert_not_called()
        changed, issues, _ = self.sync([self.raw(1, status="확인 필요")])
        self.assertNotEqual(changed["issues_revision"], first["issues_revision"])
        self.assertEqual(issues["ISS-001"]["status"], "확인 필요")

    def test_saving_a_note_keeps_github_issues_without_asking_again(self):
        self.sync([self.raw(3)])
        with mock.patch.object(github_issues, "github_get", side_effect=AssertionError("네트워크를 쓰면 안 됨")):
            routes.toggle_verify_issue(self.repo_id, "ISS-003", True)
        detail = routes.get_repo_detail(self.repo_id)
        self.assertTrue(detail["data"]["issues"]["ISS-003"]["verified"])
        self.assertNotIn("github_issues", detail["data"])

    def test_unreadable_github_keeps_what_was_last_read_with_a_reason(self):
        self.sync([self.raw(1), self.raw(3)])
        detail, issues, _ = self.sync(error=HTTPException(status_code=502, detail="권한 없음"))
        self.assertEqual(detail["issues_error"], "권한 없음")
        self.assertEqual([issues[i]["title"] for i in ("ISS-001", "ISS-003")], ["GitHub 제목 1", "GitHub 제목 3"])
        self.assertEqual(self.sync([self.raw(1)])[0]["issues_error"], "")

    def test_body_is_read_one_issue_at_a_time(self):
        _, issues, _ = self.sync([self.raw(3, body="## 증상\n\n- 멈춤\n\n## 원인\n\n서보")])
        self.assertNotIn("body", issues["ISS-003"])
        body = lambda iid: routes.get_issue_body(self.repo_id, iid)["body"]
        self.assertEqual(body("iss-003"), "## 증상\n\n- 멈춤\n\n## 원인\n\n서보")   # 머리 표와 표식은 뺌
        self.assertEqual(body("ISS-001"), "## 원인\n\n문서 원인 1")
        self.assertEqual(body("ISS-002"), "## 원인\n\n문서 원인 2")                    # 닫는 커밋에 절이 없으면 지우기 전 문서
        with self.assertRaises(HTTPException):
            body("ISS-999")

    def test_closing_message_becomes_the_body(self):
        msg = ("fix: 고침 (ISS-009 닫음)\n\n기능: 가 / 나\n앞선 커밋: abc1234\n\n[증상]\n- 멈춤\n\n[확인]\n10회 통과\n\n"
               "Issue: ISS-009\n\nCo-Authored-By: A <a@b>\n")
        self.assertEqual(git_analyzer.closing_message_body(msg), "## 증상\n- 멈춤\n\n## 확인\n10회 통과")

    def test_only_issue_records_are_read(self):
        plain = {"number": 9, "title": "일반 이슈", "body": None, "state": "open", "labels": []}
        self.assertIsNone(github_issues.parse_issue(plain))
        self.assertIsNone(github_issues.parse_issue(self.raw(5, pull_request={})))
        closed = {"number": 8, "title": "[ISS-008] fix: 닫힘", "state": "closed", "state_reason": "completed",
                  "labels": [], "body": "```text\nfix: 닫힘\n\n기능: 가 / 나\n\n[원인]\n서보\n\n[해결]\n고침\n```"}
        iid, rec = github_issues.parse_issue(closed)
        self.assertEqual((iid, rec["status"], rec["features"], rec["why_summary"]), ("ISS-008", "완료", ["가 / 나"], "서보"))
        self.assertEqual(rec["body"], "## 원인\n서보\n\n## 해결\n고침")


class PullLinkTest(TrackerTestCase):
    def setUp(self):
        super().setUp()
        for cache in (pull_links._github_cache, pull_links._open_detail_cache, pull_links._merged_commit_cache):
            cache.clear()
        self.repo = self.make_repo(self.tmp / "src")
        docs = self.repo / "docs" / "issues"
        docs.mkdir(parents=True)
        for n in (1, 2, 3):
            (docs / f"ISS-00{n}.md").write_text(f"---\nid: ISS-00{n}\ntitle: t{n}\n---\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "docs")
        git(self.repo, "checkout", "-qb", "feat")
        (self.repo / "one.py").write_text("1\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "ISS-001 고침")
        git(self.repo, "checkout", "-q", "main")
        git(self.repo, "merge", "-q", "--no-ff", "-m", "Merge ISS-003", "feat")
        self.repo_id = self.add_row(self.repo, True, url=str(self.repo))
        repo_sync.sync_single_repo(self.repo_id, True)

    def pull(self, number, **kw):
        return {"number": number, "title": "제목", "body": "", "state": "closed", "merged_at": None, "closed_at": None,
                "created_at": "", "updated_at": "", "html_url": "", "user": {"login": "u"}, "head": {"ref": "feat", "sha": "h1"},
                "base": {"ref": "main"}, "merge_commit_sha": None, **kw}

    def build(self, pulls, get=None):
        with mock.patch.object(pull_links, "get_github_target", return_value=("o/r", "")), \
                mock.patch.object(pull_links, "list_raw_pulls", return_value=pulls), \
                mock.patch.object(pull_links, "github_get", side_effect=get):
            return {p["number"]: p for p in pull_links.build_pull_links(self.repo_id)}

    def test_merged_pull_links_by_text_and_commits_but_not_by_merge_message(self):
        sha = git(self.repo, "rev-parse", "HEAD")
        result = self.build([self.pull(1, merged_at="x", merge_commit_sha=sha, body="ISS-002, ISS-099")])
        links = {l["issue_id"]: l for l in result[1]["links"]}
        self.assertEqual(sorted(links), ["ISS-001", "ISS-002"])
        self.assertIn("이슈의 커밋 포함", links["ISS-001"]["reasons"][1])
        self.assertEqual(result[1]["unknown_issues"], ["ISS-099"])

    def test_open_pull_links_by_shared_code_and_rereads_only_new_commits(self):
        calls = []

        def get(path, token, max_pages=1):
            calls.append(path)
            if path.endswith("/commits"):
                return [{"sha": "f" * 40, "commit": {"message": "정리"}, "parents": [1]}]
            if path.endswith("/files"):
                return [{"filename": "one.py"}]
            return {"head": {"sha": "h1"}, "mergeable": False}

        result = self.build([self.pull(2, state="open")], get)[2]
        self.assertEqual([(l["issue_id"], l["kind"]) for l in result["links"]], [("ISS-001", "files")])
        self.assertIs(result["mergeable"], False)
        pull_links._github_cache.clear()
        self.build([self.pull(2, state="open")], get)
        self.assertEqual(len([c for c in calls if c.endswith("/files")]), 1)



class WorkFolderTest(TrackerTestCase):
    """워크플로 맵의 'VS Code 로 열기'"""

    def request_from(self, host):
        return Request({"type": "http", "client": (host, 1), "headers": []})

    def add_repo(self, clone, **extra):
        row = {"name": "o/r", "git_url": "https://github.com/o/r", "local_path": str(clone), "is_local_source": 0, **extra}
        with database.get_db() as conn:
            return conn.execute(f"INSERT INTO repositories ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values())).lastrowid

    def test_saved_folder_is_opened_instead_of_the_clone(self):
        repo_id = self.add_repo(self.make_repo(self.tmp / "clone"))
        mine = self.make_repo(self.tmp / "mine")
        here = self.request_from("127.0.0.1")
        with self.assertRaises(HTTPException) as ctx:
            routes.get_editor_link(repo_id, here, "app.py")
        self.assertEqual(ctx.exception.status_code, 409)
        saved = routes.set_work_folder(repo_id, routes.WorkFolderRequest(path=str(mine)), here)
        self.assertEqual((saved["path"], saved["other_repo"]), (str(mine.resolve()), True))
        self.assertIn(str(mine.resolve()), routes.get_editor_link(repo_id, here, "app.py")["url"])
        self.assertEqual(routes.set_work_folder(repo_id, routes.WorkFolderRequest(path=""), here)["path"], "")

    def test_folder_that_is_gone_counts_as_not_connected(self):
        mine = self.make_repo(self.tmp / "mine")
        repo_id = self.add_repo(self.make_repo(self.tmp / "clone"), work_dir=str(mine))
        here = self.request_from("127.0.0.1")
        self.assertEqual(routes.get_work_folder(repo_id, here)["path"], str(mine))
        mine.rename(self.tmp / "moved")
        self.assertEqual(routes.get_work_folder(repo_id, here)["path"], "")
        with self.assertRaises(HTTPException) as ctx:
            routes.get_editor_link(repo_id, here, "app.py")
        self.assertEqual(ctx.exception.status_code, 409)

    def test_folder_next_to_the_app_is_suggested(self):
        mine = self.make_repo(self.tmp / "work" / "r")
        git(mine, "remote", "add", "origin", "https://github.com/o/r.git")
        repo_id = self.add_repo(self.tmp / "clone")
        with mock.patch.object(config, "APP_DIR", self.tmp / "work" / "app"):
            self.assertEqual(routes.get_work_folder(repo_id, self.request_from("::1"))["suggestion"], str(mine))

    def test_committed_file_is_shown_at_the_heading(self):
        repo = self.make_repo(self.tmp / "clone")
        (repo / "docs").mkdir(exist_ok=True)
        (repo / "docs" / "a.md").write_text("# 분야\n```\n## 추적 (z)\n```\n## 추적 (z)\n본문\n", encoding="utf-8")
        (repo / "bin.dat").write_bytes(b"\0\1")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "docs")
        (repo / ".env").write_text("KEY=secret")
        (self.tmp / "outside.txt").write_text("secret")
        repo_id = self.add_repo(repo)
        shown = routes.read_file(repo_id, "docs/a.md", "추적 (z)")
        self.assertEqual((shown["line"], shown["text"].splitlines()[4]), (5, "## 추적 (z)"))
        for path, status in ((".env", 404), ("../outside.txt", 404), (str(self.tmp / "outside.txt"), 404), ("docs", 404), ("", 404), ("bin.dat", 415)):
            with self.subTest(path), self.assertRaises(HTTPException) as ctx:
                routes.read_file(repo_id, path)
            self.assertEqual(ctx.exception.status_code, status)
        self.assertTrue(routes.work_folder.locate(repo, "docs/a.md", "추적 (z)", 1)["url"].endswith("a.md:5"))
        self.assertEqual(routes.work_folder.locate(repo, "docs/a.md", "없는 제목", 1)["found"], False)

    def test_other_pcs_cannot_see_or_change_the_folder(self):
        repo_id = self.add_repo(self.make_repo(self.tmp / "clone"), work_dir="/home/me/secret")
        away = self.request_from("192.168.0.9")
        self.assertEqual(routes.get_work_folder(repo_id, away), {"available": False, "path": "", "suggestion": "", "fixed": False})
        for call in (lambda: routes.set_work_folder(repo_id, routes.WorkFolderRequest(path="/"), away),
                     lambda: routes.get_editor_link(repo_id, away, "app.py")):
            with self.assertRaises(HTTPException) as ctx:
                call()
            self.assertEqual(ctx.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
