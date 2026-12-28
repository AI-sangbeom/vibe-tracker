import json
from io import BytesIO
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import BackgroundTasks, HTTPException
from pydantic import ValidationError

from tracker import config, database, research, routes


class ResearchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        paths = patch.multiple(config, DB_PATH=root / "test.db", REPOS_DIR=root / "repos")
        paths.start()
        self.addCleanup(paths.stop)
        database.init_db()
        with database.get_db() as conn:
            for name in ("a", "b"):
                conn.execute("INSERT INTO repositories(name,git_url,local_path) VALUES (?,?,?)", (name,) * 3)

    def test_shared_records(self):
        for title in ("baseline", "후속 실험"):
            routes.add_experiment(1, routes.Experiment(title=title, revision="abc123", results="82%"))
        database.init_db()
        rows = routes.list_experiments(1)
        self.assertEqual([r["title"] for r in rows], ["후속 실험", "baseline"])
        self.assertEqual(rows[0]["revision"], "abc123")
        self.assertEqual(routes.list_experiments(2), [])
        routes.delete_repo(1, BackgroundTasks())
        with database.get_db() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM experiments").fetchone()[0], 0)

    def test_missing_repo(self):
        with self.assertRaises(HTTPException) as error:
            routes.add_experiment(3, routes.Experiment(title="test"))
        self.assertEqual(error.exception.status_code, 404)

    def test_question_and_evidence(self):
        routes.add_experiment(1, routes.Experiment(kind="question", title="Q", question="Q", hypothesis="H"))
        run = routes.add_experiment(1, routes.Experiment(title="test", question="Q", hypothesis="H"))
        conclusion = routes.Experiment(kind="conclusion", title="result", question="Q", evidence=[run["id"]])
        routes.add_experiment(1, conclusion)
        self.assertEqual(routes.list_experiments(1)[0]["evidence"], [run["id"]])
        for repo, question in [(2, "Q"), (1, "other")]:
            with self.assertRaises(HTTPException) as error:
                routes.add_experiment(repo, conclusion.model_copy(update={"question": question}))
            self.assertEqual(error.exception.status_code, 422)

    def test_edit_and_delete_all_types(self):
        for kind in ("experiment", "question", "conclusion", "paper", "report", "note"):
            record = routes.Experiment(kind=kind, title="old", question="Q")
            rid = routes.add_experiment(1, record)["id"]
            created = routes.list_experiments(1)[0]["created"]
            with self.assertRaises(HTTPException) as error:
                routes.delete_experiment(2, rid, 1)
            self.assertEqual(error.exception.status_code, 404)
            record.title = "new"
            routes.edit_experiment(1, rid, record, 1)
            row = routes.list_experiments(1)[0]
            self.assertEqual((row["id"], row["created"], row["title"]), (rid, created, "new"))
            with self.assertRaises(HTTPException) as error:
                routes.edit_experiment(1, rid, record, 1)
            self.assertEqual(error.exception.status_code, 409)
            with self.assertRaises(HTTPException) as error:
                routes.delete_experiment(1, rid, 1)
            self.assertEqual(error.exception.status_code, 409)
            routes.delete_experiment(1, rid, row["version"])
            self.assertEqual(routes.list_experiments(1), [])

    def test_mind_map(self):
        text = json.dumps({"nodes": [{"id": 1, "text": "주제", "x": 0, "y": 0, "color": 1}], "links": []}, ensure_ascii=False)
        record = routes.Experiment(kind="mindmap", title="맵", mindmap=text)
        rid = routes.add_experiment(1, record)["id"]
        self.assertEqual(routes.list_experiments(1)[0]["mindmap"], text)
        for broken in ("", "{", "[]", "null", "{}", '{"nodes": []}', '{"nodes": 3}'):
            for save in (lambda r: routes.add_experiment(1, r), lambda r: routes.edit_experiment(1, rid, r, 1)):
                with self.assertRaises(HTTPException) as error:
                    save(record.model_copy(update={"mindmap": broken}))
                self.assertEqual(error.exception.status_code, 422)
        with self.assertRaises(ValidationError):
            routes.Experiment(kind="mindmap", title="맵", mindmap="x" * 2_000_001)
        routes.edit_experiment(1, rid, record.model_copy(update={"title": "새 이름"}), 1)
        self.assertEqual([(r["title"], r["version"], r["mindmap"]) for r in routes.list_experiments(1)], [("새 이름", 2, text)])
        routes.delete_experiment(1, rid, 2)
        self.assertEqual(routes.list_experiments(1), [])

    def test_evidence_cleanup(self):
        run = routes.Experiment(title="run", question="Q")
        ids = [routes.add_experiment(1, run)["id"] for _ in range(2)]
        conclusion = routes.Experiment(kind="conclusion", title="summary", question="Q", evidence=ids)
        routes.add_experiment(1, conclusion)
        routes.delete_experiment(1, ids[0], 1)
        self.assertEqual(routes.list_experiments(1)[0]["evidence"], ids[1:])
        run.question = "another"
        routes.edit_experiment(1, ids[1], run, 1)
        row = routes.list_experiments(1)[0]
        self.assertEqual((row["title"], row["evidence"], row["version"]), ("summary", [], 3))

    def test_record_command(self):
        script = Path(__file__).resolve().parents[1] / "static" / "vibe_run.py"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.org",
                            "commit", "--allow-empty", "-qm", "init"], cwd=root, check=True)
            sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            for code in (0, 7):
                target = root / str(code)
                child = "print('loss=0.9'); print('loss=1e-2'); print('token=hidden'); exit(%d)" % code
                data_file = root / "sample.txt"
                data_file.write_bytes(b"abc")
                result = subprocess.run([sys.executable, str(script), "--out", str(target),
                                         "--dataset", "sample v1", "--data-file", str(data_file), "--",
                                         sys.executable, "-c", child, "--api-key", "private-value", "--lr", "0.1"],
                                        cwd=root, capture_output=True, text=True)
                self.assertEqual(result.returncode, code, result.stderr)
                data = next(target.glob("*.json")).read_text(encoding="utf-8")
                self.assertNotIn("private-value", data)
                self.assertNotIn("hidden", data)
                record = json.loads(data)
                self.assertEqual(record["results"], "loss=0.9\nloss=1e-2")
                self.assertIn("exit=%d" % code, record["conditions"])
                self.assertIn("--lr 0.1", record["conditions"])
                self.assertTrue(record["revision"].startswith(sha))
                self.assertEqual(record["failed"], code != 0)
                self.assertIn("sample v1 sample.txt SHA256=ba7816bf", record["dataset"])
                self.assertIn("Tracker Python", record["environment"])
                self.assertIn("NVIDIA GPU:", record["environment"])
                self.assertIn("pydantic==", record["environment"].lower())

    def test_ai_draft_and_missing_key(self):
        with patch("tracker.research.ask_ai", return_value=("", "")) as ai:
            result = research.draft(1, research.DraftRequest(mode="report", text="baseline"))
            self.assertFalse(result["text"])
            self.assertIn("report", ai.call_args.args[1])
            ai.return_value = ("demo", "paper summary")
            result = research.draft(1, research.DraftRequest(mode="paper", text="sk-abcdefghijkl", lang="en"))
            self.assertEqual(result["text"], "paper summary")
            self.assertNotIn("abcdefghijkl", ai.call_args.args[0])
            self.assertIn("English", ai.call_args.args[1])

    def test_paper_extract(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
        writer = PdfWriter()
        page = writer.add_blank_page(width=600, height=800)
        writer.add_metadata({"/Title": "Research example"})
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 20 400 Td (Abstract: DOI 10.1234/abc) Tj ET")
        page.replace_contents(stream)
        pdf = BytesIO()
        writer.write(pdf)
        extracted = research.extract_paper(pdf.getvalue())
        self.assertEqual(extracted["reference"], "10.1234/abc")
        self.assertEqual(extracted["title"], "Research example")
        self.assertIn("Abstract", extracted["text"])

    def test_documents_and_reproducibility(self):
        for kind in ("paper", "report"):
            routes.add_experiment(1, routes.Experiment(kind=kind, title=kind, summary="summary"))
        routes.add_experiment(1, routes.Experiment(title="test", dataset="v3", failed=True, environment="lib==1"))
        run, report, paper = routes.list_experiments(1)
        self.assertEqual((run["failed"], run["dataset"], run["environment"]), (True, "v3", "lib==1"))
        self.assertEqual((report["summary"], paper["kind"]), ("summary", "paper"))

    def test_invalid_title(self):
        for title in ("", "   ", "x" * 161):
            with self.assertRaises(ValidationError):
                routes.Experiment(title=title)
