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

    def test_retained_chat_choice_must_match_selected_answer(self):
        msg = dict(role="assistant", content="NORTH")
        choice = dict(message=msg, index=0, finish_reason="stop")
        self.check_import(0, object="chat.completion", choices=[choice])
        self.check_import(0, choices=[choice])
        self.check_import(1, choices=[dict(choice, finish_reason="length")], finish_reason="length")
        for bad in (dict(msg, content="NORTH\n"), dict(msg, role="user"), dict(msg, status="failed"),
                    dict(msg, refusal="refused"), dict(msg, tool_calls=[{}]), dict(msg, truncated=True)):
            with self.subTest(message=bad):
                self.check_import(2, choices=[dict(choice, message=bad)])
        for wrong in (None, [], [choice, choice], [3], [dict(choice, message=None)],
                      [dict(choice, finish_reason="length")], [dict(choice, index=False)]):
            with self.subTest(choices=wrong):
                self.check_import(2, object="chat.completion", choices=wrong)
        self.check_import(2, choices=[{"delta": msg}])

    def test_native_finish_must_agree_before_reducing_a_reply(self):
        msg = dict(role="assistant", content="NORTH")
        choice = dict(message=msg, finish_reason="stop", native_finish_reason="length")
        self.check_import(2, choices=[choice])
        self.check_import(2, choices=[dict(choice, native_finish_reason="stop",
                                           message=dict(msg, native_finish_reason="max_tokens"))])
        self.check_import(2, native_finish_reason="length", choices=[dict(choice, native_finish_reason="stop")])
        for bad in ("MAX_TOKENS", " length ", "max_output_tokens", "content_filter", "error",
                    "tool_calls", "unknown", "", 0, {"code": "length"}):
            with self.subTest(reason=bad):
                self.check_import(2, native_finish_reason=bad)
        self.check_import(2, finish_reason="length", native_finish_reason="stop")
        self.check_import(1, finish_reason="max_tokens", native_finish_reason="length")
        self.check_import(1, finish_reason="length", native_finish_reason="MAX_OUTPUT_TOKENS")

    def test_native_stop_enum_and_literal_stops_are_distinct(self):
        for end in (None, "STOP", "end_turn", "stop_sequence", "eos", "eos_token"):
            with self.subTest(reason=end):
                self.check_import(0, native_finish_reason=end)
        self.check_import(0, stop_reason=32001)
        self.check_import(0, stop_reason="max_tokens", native_finish_reason="stop_sequence")
        self.check_import(0, metadata={"native_finish_reason": "length"})
        self.check_import(0, choices=[{"label": "A", "native_finish_reason": "length"}])

    def test_flat_export_with_task_options_still_imports(self):
        self.check_import(0, object="chat.completion")
        self.check_import(0, choices=["NORTH", "SOUTH"])
        self.check_import(0, choices=[dict(label="A", message="NORTH"), dict(label="B", message="SOUTH")])
        self.check_import(0, choices=[{"message": {"label": "NORTH"}}, {"message": {"label": "SOUTH"}}])

    def test_complete_responses_with_optional_metadata(self):
        self.check_import(0)
        self.check_import(0, status="completed", incomplete_details=None, error=None)
        self.check_import(0, usage=dict(USAGE, prompt_tokens_details={"cached_tokens": 0},
                                        completion_tokens_details={"reasoning_tokens": 1}))

    def test_length_stop_still_counts_as_a_failed_answer(self):
        self.check_import(1, finish_reason="length")


if __name__ == "__main__":
    unittest.main()
