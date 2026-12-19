"""A correct-looking answer must still represent a completed service response."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET


SCREEN = Path(__file__).resolve().parents[1] / "harness" / "text_screen.py"
USAGE = {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10}


class ImportEvidenceTests(unittest.TestCase):
    def check_import(self, code, **fields):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            task = {"id": "route", "prompt": "Answer NORTH only"}
            row = dict(task, answer="NORTH", finish_reason="stop", model="router")
            row.update(fields)
            (root / "tasks").write_text(json.dumps(dict(task, checks={"exact": "NORTH"})) + "\n")
            (root / "answers").write_text(json.dumps(row) + "\n")
            p = subprocess.run([sys.executable, "-ISB", SCREEN, "--tasks", "tasks",
                                "--answers", "answers", "--expect-model", "router",
                                "--min-passed", "1", "--save", "record", "--junit", "result.xml"],
                               cwd=root, capture_output=True, text=True, timeout=15)
            self.assertEqual(p.stderr, "")
            self.assertEqual(p.returncode, code, p.stdout)
            report = json.loads(p.stdout)
            self.assertEqual(report["status"], ("within_limits", "flagged", "invalid")[code])
            saved, junit = root / "record", root / "result.xml"
            if code == 2:
                self.assertFalse(saved.exists())
                self.assertFalse(junit.exists())
            else:
                self.assertTrue(saved.is_file())
                self.assertEqual(ET.parse(junit).getroot().get("failures"), str(code))

    def test_unfinished_response_cannot_pass(self):
        for status in ("failed", "incomplete", "cancelled"):
            with self.subTest(status=status):
                self.check_import(2, status=status)
        with self.subTest(field="incomplete_details"):
            self.check_import(2, incomplete_details={"reason": "max_output_tokens"})
        with self.subTest(field="delta"):
            self.check_import(2, object="chat.completion.chunk", delta={"content": "NORTH"})

    def test_detail_counts_cannot_exceed_totals(self):
        with self.subTest(field="reasoning_tokens"):
            self.check_import(2, usage=dict(USAGE, completion_tokens_details={"reasoning_tokens": 3}))
        with self.subTest(field="cached_tokens"):
            self.check_import(2, usage=dict(USAGE, prompt_tokens_details={"cached_tokens": 9}))

    def test_complete_responses_with_optional_metadata(self):
        self.check_import(0)
        self.check_import(0, status="completed", incomplete_details=None, error=None)
        self.check_import(0, usage=dict(USAGE, prompt_tokens_details={"cached_tokens": 0},
                                        completion_tokens_details={"reasoning_tokens": 1}))

    def test_length_stop_still_counts_as_a_failed_answer(self):
        self.check_import(1, finish_reason="length")


if __name__ == "__main__":
    unittest.main()
