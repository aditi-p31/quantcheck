"""Offline handoff from the original checker to a different private workspace."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples/ci"))
import review  # noqa: E402


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class SavedDecision(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.attempt = self.work / "PRIVATE review"
        self.complete = self.attempt / "complete"
        self.inputs = ROOT / "examples/text/ci"

    def command(self, args, controls, rc, key):
        env = dict(controls, HOME=str(self.work), TMPDIR=str(self.work), PATH=os.defpath)
        p = subprocess.run([sys.executable, "-ISB", ROOT / "examples/ci/review.py", *args],
                           env=env, cwd=self.work, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, rc)
        self.assertFalse(p.stderr)
        self.assertEqual(json.loads(p.stdout), {key: ("pass", "hold", "inconclusive", "hold")[rc]})

    def text(self, name, rc):
        candidate = self.inputs / name
        reference = self.inputs / "reference.jsonl"
        tasks = self.inputs / "tasks.jsonl"
        controls = dict(QC_TASKS_SHA256=digest(tasks), QC_REFERENCE_SHA256=digest(reference),
                        QC_CANDIDATE_SHA256=digest(candidate), QC_MIN_PASSED="2")
        worker = self.work / "PRIVATE worker"
        self.command(["text", candidate, worker], dict(controls, QC_TASKS=str(tasks), QC_REFERENCE=str(reference),
                     QC_REFERENCE_MODEL="router-v1", QC_CANDIDATE_MODEL="router-v2"), rc, "decision")
        receipt = worker / "complete/receipt.json"
        controls["QC_RECEIPT_SHA256"] = digest(receipt)
        self.assertNotIn("PRIVATE", receipt.read_text())
        self.assertNotIn("router-v", receipt.read_text())
        worker.rename(self.attempt)
        return controls

    def test_saved_hold_uses_only_the_protected_controls_and_completed_files(self):
        controls = self.text("regression.jsonl", 1)
        saved = ["confirm", "text", self.attempt]
        before = {p: digest(p) for p in self.complete.iterdir()}
        self.command(saved, controls, 1, "saved_decision")
        self.command(saved, dict(controls, QC_MIN_PASSED="1"), 2, "saved_decision")
        self.command(saved, dict(controls, QC_RECEIPT_SHA256="a" * 64), 2, "saved_decision")
        self.assertEqual(before, {p: digest(p) for p in self.complete.iterdir()})
        if os.name == "posix":
            for p in before:
                self.assertEqual(p.stat().st_mode & 0o077, 0)

    def test_missing_or_changed_record_cannot_confirm_a_pass(self):
        controls = self.text("fixed.jsonl", 0)
        saved = ["confirm", "text", self.attempt]
        self.command(saved, controls, 0, "saved_decision")
        for name in ("decision.json", "candidate.xml", "receipt.json"):
            path = self.complete / name
            data = path.read_bytes()
            path.write_bytes(data + b" ")
            self.command(saved, controls, 2, "saved_decision")
            path.write_bytes(data)
        controls.pop("QC_RECEIPT_SHA256")
        self.command(saved, controls, 2, "saved_decision")

    def test_code_input_identity_is_required_even_when_summaries_match(self):
        self.complete.mkdir(parents=True)
        controls = dict(QC_MODEL_SHA256="a" * 64, QC_STATEMENT_SHA256="b" * 64)
        verdict = dict(schema_version=1, score_source="recorded_per_task", model_sha256=controls["QC_MODEL_SHA256"],
                       manifest_sha256="d" * 64, served_template_sha256="e" * 64,
                       recorded_at_utc="2026-12-19T02:45:01Z", ollama_version="synthetic",
                       n_tasks=15, n_pass=8, threshold=9, decision="review_required",
                       authenticated=False, rescored=False)
        review.verify_code(verdict, 3, controls["QC_MODEL_SHA256"])
        (self.complete / "decision.json").write_text(json.dumps(verdict))
        with patch.dict(os.environ, controls):
            record = review.receipt("code", self.complete, 3)
        path = self.complete / "receipt.json"
        path.write_text(json.dumps(record))
        controls["QC_RECEIPT_SHA256"] = digest(path)
        saved = ["confirm", "code", self.attempt]
        self.command(saved, controls, 3, "saved_decision")
        self.command(saved, dict(controls, QC_STATEMENT_SHA256="c" * 64), 2, "saved_decision")
        shutil.copyfile(path, self.complete / "candidate.xml")
        self.command(saved, controls, 2, "saved_decision")
