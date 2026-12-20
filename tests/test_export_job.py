"""Exercise the documented CI job using its synthetic exports."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

JOB = Path(__file__).resolve().parents[1] / "examples/text/ci"


def fixture_digest(name):
    return hashlib.sha256((JOB / name).read_bytes()).hexdigest()


class ExportJob(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.xml = self.work / "gate report.xml"
        self.env = dict(os.environ, QC_TASKS=str(JOB / "tasks.jsonl"),
                        QC_TASKS_SHA256=fixture_digest("tasks.jsonl"),
                        QC_REFERENCE=str(JOB / "reference.jsonl"),
                        QC_REFERENCE_MODEL="router-v1", QC_CANDIDATE_MODEL="router-v2",
                        QC_REFERENCE_SHA256=fixture_digest("reference.jsonl"),
                        QC_CANDIDATE_SHA256=fixture_digest("fixed.jsonl"),
                        QC_MIN_PASSED="2", TMPDIR=folder.name)

    def invoke(self, export, code, **settings):
        proc = subprocess.run([sys.executable, "-ISB", JOB / "check.py", JOB / export, self.xml],
                              cwd=self.work, env=dict(self.env, **settings), capture_output=True,
                              text=True, timeout=15)
        self.assertEqual(proc.returncode, code, proc.stdout)
        self.assertEqual(proc.stderr, "")
        public = proc.stdout + (self.xml.read_text() if self.xml.exists() else "")
        for marker in ("refund", "BILLING", "SHIPPING", "router-v", "PRIVATE", str(self.work),
                       self.env.get("QC_TASKS_SHA256", "missing_hash"),
                       *(fixture_digest(f) for f in ("fixed.jsonl", "reference.jsonl", "regression.jsonl"))):
            self.assertNotIn(marker, public)
        self.assertEqual(list(self.work.iterdir()), [self.xml] if self.xml.exists() else [])
        result = json.loads(proc.stdout)
        self.assertIs(result["junit_written"], result.get("stage") == "candidate" and code in (0, 1))
        return result

    def test_improvement_and_reused_report(self):
        self.assertEqual(self.invoke("fixed.jsonl", 0)["result"]["passed"], 3)
        saved = self.xml.read_bytes()
        self.assertEqual(self.invoke("regression.jsonl", 2)["result"]["reason"], "new_outputs_required")
        self.assertEqual(self.xml.read_bytes(), saved)

    def test_no_report_for_failed_reference_or_unknown_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = [json.loads(line) for line in (JOB / "reference.jsonl").read_text().splitlines()]
            ref = Path(tmp) / "reference.jsonl"
            ref.write_text("".join(json.dumps(dict(row, answer="PRIVATE")) + "\n" for row in rows))
            result = self.invoke("fixed.jsonl", 1, QC_REFERENCE=str(ref),
                                 QC_REFERENCE_SHA256=hashlib.sha256(ref.read_bytes()).hexdigest())
            self.assertEqual(result["stage"], "reference")
            self.assertFalse(self.xml.exists())
            candidate = Path(tmp) / "unknown.jsonl"
            for row in rows:
                del row["model"]
            candidate.write_text("".join(json.dumps(row) + "\n" for row in rows))
            result = self.invoke(candidate, 2, QC_CANDIDATE_SHA256=hashlib.sha256(candidate.read_bytes()).hexdigest())
            self.assertEqual(result["result"]["reason"], "unexpected_reported_model")
            self.assertFalse(self.xml.exists())

    def test_real_exit_and_task_order(self):
        result = self.invoke("regression.jsonl", 1, QC_CANDIDATE_SHA256=fixture_digest("regression.jsonl"))
        self.assertEqual(result["stage"], "candidate")
        report = result["result"]
        self.assertTrue(report["answers_digest_checked"])
        self.assertEqual((report["passed"], report["baseline_passed"], report["recovered"]), (2, 2, 1))
        self.assertEqual(report["gates_failed"], ["new_failure"])
        failed = [case.get("name") for case in ET.parse(self.xml).getroot() if case.find("failure") is not None]
        self.assertEqual(failed, ["task_002"])

    def test_stale_rule_with_exact_prompts(self):
        suite = (JOB / "tasks.jsonl").read_bytes()
        rule = b'"exact":"BILLING"'
        self.assertIn(rule, suite)
        with tempfile.TemporaryDirectory() as tmp:
            tasks = Path(tmp) / "tasks.jsonl"
            for stale in (b'"max_words":1', b'"exact":"SHIPPING"'):
                tasks.write_bytes(suite.replace(rule, stale))
                result = self.invoke("regression.jsonl", 2, QC_TASKS=str(tasks),
                                     QC_CANDIDATE_SHA256=fixture_digest("regression.jsonl"))
                self.assertEqual(result["stage"], "tasks")
                self.assertEqual(result["result"]["reason"], "unexpected_tasks_sha256")
                self.assertFalse(self.xml.exists())

    def test_task_file_and_pin_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tasks.jsonl"
            self.assertEqual(self.invoke("fixed.jsonl", 2, QC_TASKS=str(path))["result"]["reason"],
                             "invalid_tasks_file")
            with path.open("wb") as stream:
                stream.truncate(8 * 1024 * 1024 + 1)
            self.assertEqual(self.invoke("fixed.jsonl", 2, QC_TASKS=str(path))["result"]["reason"],
                             "tasks_too_large")
        self.assertEqual(self.invoke("fixed.jsonl", 2, QC_TASKS_SHA256="bad")["reason"], "job_settings")
        del self.env["QC_TASKS_SHA256"]
        self.assertEqual(self.invoke("fixed.jsonl", 2)["reason"], "job_settings")
        self.assertFalse(self.xml.exists())

    def test_stale_file_with_expected_model(self):
        # An older all-passing export still reports the candidate model.
        result = self.invoke("fixed.jsonl", 2, QC_CANDIDATE_SHA256=fixture_digest("regression.jsonl"))
        self.assertEqual(result["stage"], "candidate")
        self.assertEqual(result["result"]["reason"], "unexpected_answers_sha256")
        self.assertFalse(self.xml.exists())
        # Even a line ending change invalidates the approved reference.
        with tempfile.TemporaryDirectory() as tmp:
            stale = Path(tmp) / "reference.jsonl"
            stale.write_bytes((JOB / "reference.jsonl").read_bytes().replace(b"\n", b"\r\n"))
            result = self.invoke("fixed.jsonl", 2, QC_REFERENCE=str(stale))
        self.assertEqual(result["stage"], "reference")
        self.assertEqual(result["result"]["reason"], "unexpected_answers_sha256")
        self.assertFalse(self.xml.exists())

    def test_missing_or_invalid_pins(self):
        for value in ("", "x" * 64, self.env["QC_REFERENCE_SHA256"]):
            self.assertEqual(self.invoke("fixed.jsonl", 2, QC_CANDIDATE_SHA256=value)["reason"], "job_settings")
        del self.env["QC_REFERENCE_SHA256"]
        self.assertEqual(self.invoke("fixed.jsonl", 2)["reason"], "job_settings")
        self.assertFalse(self.xml.exists())

    def test_selection_and_configuration(self):
        for name, stage in (("QC_REFERENCE_MODEL", "reference"), ("QC_CANDIDATE_MODEL", "candidate")):
            result = self.invoke("fixed.jsonl", 2, **{name: "other"})
            self.assertEqual(result["stage"], stage)
            self.assertEqual(result["result"]["reason"], "unexpected_reported_model")
        for settings in (dict(QC_MIN_PASSED="0"), dict(QC_CANDIDATE_MODEL="router-v1")):
            self.assertEqual(self.invoke("fixed.jsonl", 2, **settings)["reason"], "job_settings")
        self.assertFalse(self.xml.exists())
