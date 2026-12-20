"""CI consumer checks with inert files and simulated child output."""
from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("ci_review", ROOT / "examples/ci/review.py")
review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review)
PIN = "a" * 64
CODE = dict(schema_version=1, score_source="recorded_per_task", model_sha256=PIN,
            manifest_sha256="b" * 64, served_template_sha256="c" * 64,
            ollama_version="synthetic", recorded_at_utc="2026-12-01T00:00:00Z",
            n_tasks=15, threshold=9, n_pass=9, decision="screen_passed",
            authenticated=False, rescored=False)
VALID = json.dumps(CODE).encode()


class DecisionConsumer(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.attempt = self.work / "PRIVATE attempt"

    def invoke(self, content, expected, rc=0, stderr=b"", mode="code"):
        proc = subprocess.CompletedProcess([], rc, content, stderr)
        with patch.dict(os.environ, QC_MODEL_SHA256=PIN, QC_STATEMENT_SHA256=PIN, QC_MIN_PASSED="1"), \
                patch.object(review, "snapshot_code"), patch.object(review.subprocess, "run", return_value=proc), \
                redirect_stdout(io.StringIO()) as out:
            code = review.main([mode, "PRIVATE input", str(self.attempt)])
        self.assertEqual(code, expected)
        verdict = {0: "pass", 2: "inconclusive", 3: "hold"}[expected]
        self.assertEqual(json.loads(out.getvalue()), {"decision": verdict})

    def test_only_the_selected_screen_reaches_the_verifier(self):
        source = self.work / "PRIVATE screen"
        source.mkdir()
        names = ("statement.json", "run_record.json", "scored.json", "generations.jsonl")
        for name in names:
            (source / name).write_bytes(b"PRIVATE")
        expected = hashlib.sha256(b"PRIVATE").hexdigest()

        def verify(*args):
            snapshot = Path(args[-1])
            self.assertNotEqual(snapshot, source)
            (source / "statement.json").write_bytes(b"older pass")
            self.assertEqual({p.name: p.read_bytes() for p in snapshot.iterdir()},
                             {name: b"PRIVATE" for name in names})
            return subprocess.CompletedProcess([], 0, VALID, b"")

        with patch.dict(os.environ, QC_MODEL_SHA256=PIN, QC_STATEMENT_SHA256=expected), \
                patch.object(review, "invoke", side_effect=verify) as child:
            self.assertEqual(review.run("code", str(source), self.attempt), 0)
            self.assertFalse(Path(child.call_args.args[-1]).exists())
            with self.assertRaises(ValueError):
                review.run("code", str(source), self.work / "next")
            child.assert_called_once()
            self.assertFalse(list((self.work / "next").iterdir()))

    def test_oversized_or_linked_evidence_is_rejected(self):
        source = self.work / "screen"
        source.mkdir()
        statement = source / "statement.json"
        statement.write_bytes(b"statement")
        record = source / "run_record.json"
        pin = hashlib.sha256(statement.read_bytes()).hexdigest()
        with patch.object(review, "SCREEN_FILE_LIMIT", 10):
            record.write_bytes(b"x" * 11)
            with self.assertRaises(ValueError):
                review.snapshot_code(source, self.work, pin)
            record.unlink()
            record.symlink_to(statement)
            with self.assertRaises(ValueError):
                review.snapshot_code(source, self.work, pin)

    def test_code_needs_an_independent_statement_digest(self):
        with patch.dict(os.environ, {"QC_MODEL_SHA256": PIN}, clear=True), \
                patch.object(review, "invoke", side_effect=AssertionError("unexpected verification")), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(review.main(["code", "PRIVATE input", str(self.attempt)]), 2)
            self.assertEqual(json.loads(out.getvalue()), {"decision": "inconclusive"})

    def test_help_noise_duplicate_or_empty_never_decide(self):
        for mode in ("code", "text"):
            for output in (b"", b"usage: PRIVATE", b"{}", b"null", b"\xff", VALID + VALID,
                           b'{"n_pass":0,' + VALID[1:], VALID[:-1] + b',"x":NaN}'):
                with self.subTest(mode=mode, size=len(output)):
                    self.invoke(output, 2, mode=mode)
                    self.assertFalse(list(self.attempt.iterdir()))
                    self.attempt.rmdir()

    def test_inconsistent_success_cannot_pass(self):
        for change in (dict(n_tasks=True), dict(n_pass=8), dict(n_pass=15.0), dict(threshold=1),
                       dict(model_sha256="d"*64), dict(decision="review_required"), dict(authenticated=True)):
            self.invoke(json.dumps(dict(CODE, **change)).encode(), 2)
            self.attempt.rmdir()
        self.invoke(VALID, 2, rc=3)
        self.attempt.rmdir()
        self.invoke(VALID, 2, stderr=b"PRIVATE child error")

    def test_attempt_is_exclusive(self):
        self.invoke(VALID, 0)
        result = self.attempt / "complete/decision.json"
        self.invoke(b"", 2)
        self.assertEqual(result.read_bytes(), VALID)
        self.attempt = self.work / "next"
        self.invoke(json.dumps(dict(CODE, n_pass=8, decision="review_required")).encode(), 3, rc=3)

    def test_failed_write_has_no_completed_result(self):
        with patch.object(Path, "write_bytes", side_effect=OSError("PRIVATE")):
            self.invoke(VALID, 2)
        self.assertFalse(list(self.attempt.iterdir()))

    def test_reject_missing_or_inconsistent_xml(self):
        record = dict(stage="candidate", junit_written=True, result=dict(
            schema="quantcheck.text.v1", source="imported", status="within_limits",
            answers_digest_checked=True, reported_model_checked=True, fail_on_regression=True,
            tasks=1, minimum_passed=1, passed=1, failed=0, baseline_passed=1, newly_failed=0,
            recovered=0, failed_both=0, gates_failed=[]))
        self.invoke(json.dumps(record).encode(), 2, mode="text")
        xml = self.work / "candidate.xml"
        xml.write_text('<testsuite name="quantcheck.text" tests="2" failures="0" skipped="0">'
                       '<testcase><failure/></testcase><testcase/></testsuite>')
        with patch.dict(os.environ, QC_MIN_PASSED="1"), self.assertRaises(ValueError):
            review.verify_text(record, 0, xml)
