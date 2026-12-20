"""Check the local chat capture adapter end to end, without a service."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
JOB = ROOT / "examples/text/ci"
ADAPTER = JOB.parent / "from_chat.py"


def capture(task, answer, finish="stop"):
    messages = [{"role": "user", "content": task["prompt"]}]
    if task.get("system"):
        messages.insert(0, {"role": "system", "content": task["system"]})
    return {"task_id": task["id"], "request": {"messages": messages, "temperature": 0},
            "response": {"object": "chat.completion", "id": "PRIVATE-" + task["id"],
                         "model": "router-v2", "usage": {"completion_tokens": 2},
                         "choices": [{"index": 0, "finish_reason": finish,
                                      "message": {"role": "assistant", "content": answer}}]}}


def save(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ChatCapture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.tasks = self.work / "tasks"
        self.captures = self.work / "paired"
        self.output = self.work / "PRIVATE answers"
        self.task = {"id": "refund", "prompt": "PRIVATE route", "system": "PRIVATE context",
                     "checks": {"raw_one_of": ["BILLING"]}}
        save(self.tasks, [self.task])

    def invoke(self, code, *args, env=None):
        p = subprocess.run([sys.executable, "-ISB", *args], cwd=self.work, env=env,
                           capture_output=True, text=True, timeout=15)
        self.assertEqual(p.returncode, code, p.stdout)
        self.assertEqual(p.stderr, "")
        for private in ("PRIVATE", "router-v2", "BILLING", "refund", str(self.work)):
            self.assertNotIn(private, p.stdout)
        return json.loads(p.stdout)

    def convert(self, code, rows=None):
        if rows is not None:
            save(self.captures, rows)
        return self.invoke(code, ADAPTER, self.tasks, self.captures, self.output)

    def test_reordered_export_runs_real_release_job(self):
        tasks = JOB / "tasks.jsonl"
        self.tasks = tasks
        by_id = {t["id"]: t for t in map(json.loads, tasks.read_text().splitlines())}
        rows = [capture(by_id[a["id"]], a["answer"])
                for a in map(json.loads, (JOB / "regression.jsonl").read_text().splitlines())]
        self.assertEqual(self.convert(0, rows), {"status": "converted", "tasks": 3})
        reference = JOB / "reference.jsonl"
        env = dict(os.environ, QC_TASKS=str(tasks), QC_TASKS_SHA256=digest(tasks),
                   QC_REFERENCE=str(reference), QC_REFERENCE_SHA256=digest(reference),
                   QC_REFERENCE_MODEL="router-v1", QC_CANDIDATE_MODEL="router-v2",
                   QC_CANDIDATE_SHA256=digest(self.output), QC_MIN_PASSED="2")
        report = self.invoke(1, JOB / "check.py", self.output, "result.xml", env=env)
        self.assertTrue(report["junit_written"])
        self.assertEqual(report["result"]["newly_failed"], 1)
        self.assertEqual(report["result"]["recovered"], 1)

    def test_preserves_exact_text_finish_and_evidence(self):
        for answer, finish in [("BILLING\n", "stop"), ("BILLING", "length"), ("e\u0301\r\n", "stop")]:
            with self.subTest(answer=answer, finish=finish):
                pair = capture(self.task, answer, finish)
                self.convert(0, [pair])
                row = json.loads(self.output.read_bytes())
                self.assertEqual(row["id"], self.task["id"])
                self.assertEqual(row["response_id"], pair["response"]["id"])
                self.assertEqual(row["system"], self.task["system"])
                self.assertEqual(row["answer"], answer)
                for key in ("choices", "usage", "model"):
                    self.assertEqual(row[key], pair["response"][key])
                self.assertEqual(self.output.stat().st_mode & 0o077, 0)
                result = self.invoke(1, ROOT / "harness/text_screen.py", "--tasks", self.tasks,
                                     "--answers", self.output, "--min-passed", "1")
                self.assertEqual(result["failure_counts"], {"truncated" if finish == "length" else "raw_one_of": 1})
                self.output.unlink()

    def test_rejects_mismatched_or_incomplete_captures(self):
        for location, patch in [
                ("request", {"stream": True}), ("request", {"n": True}),
                ("request", {"messages": [{"role": "user", "content": self.task["prompt"]}]}),
                ("user", {"content": "different"}), ("user", {"role": "assistant"}),
                ("response", {"choices": []}), ("response", {"id": None}),
                ("response", {"model": None}), ("response", {"answer": "BILLING"}),
                ("response", {"status": "incomplete"}), ("response", {"usage": {"completion_tokens": 0}}),
                ("choice", {"native_finish_reason": "max_tokens"}), ("choice", {"stop_reason": 0}),
                ("choice", {"finish_reason": None}), ("message", {"refusal": "PRIVATE"}),
                ("message", {"role": "user"}), ("message", {"content": []})]:
            with self.subTest(location=location, patch=patch):
                pair = capture(self.task, "BILLING")
                choice = pair["response"]["choices"][0]
                {**pair, "choice": choice, "message": choice["message"],
                 "user": pair["request"]["messages"][-1]}[location].update(patch)
                self.convert(2, [pair])
                self.assertFalse(self.output.exists())

    def test_rejects_request_extensions_and_malformed_objects(self):
        for field in ("tools", "tool_choice", "functions", "function_call", "response_format"):
            with self.subTest(field=field):
                pair = capture(self.task, "BILLING")
                pair["request"][field] = {"type": "PRIVATE"}
                self.assertEqual(self.convert(2, [pair])["reason"], "unsupported_request_field")
                self.assertFalse(self.output.exists())
        valid = capture(self.task, "BILLING")
        for malformed in (None, [], "PRIVATE", 1):
            for pair in (malformed, dict(valid, request=malformed), dict(valid, response=malformed),
                         dict(valid, request={"messages": [malformed]}),
                         dict(valid, response=dict(valid["response"], choices=[malformed]))):
                with self.subTest(pair=pair):
                    self.convert(2, [pair])
                    self.assertFalse(self.output.exists())

    def test_replayed_id_bad_late_row_and_existing_output(self):
        pair = capture(self.task, "BILLING")
        other = dict(self.task, id="other")
        save(self.tasks, [self.task, other])
        result = self.convert(2, [pair, dict(pair, task_id="other")])
        self.assertEqual(result["reason"], "duplicate_response_id")
        save(self.captures, [pair])
        with self.captures.open("a") as f:
            f.write('{"task_id":"PRIVATE","task_id":"other"}\n')
        self.assertEqual(self.convert(2)["reason"], "duplicate_key")
        self.assertEqual(set(self.work.iterdir()), {self.tasks, self.captures})
        self.output.write_bytes(b"original")
        self.assertEqual(self.convert(2, [pair, capture(other, "BILLING")])["reason"], "new_output_required")
        self.assertEqual(self.output.read_bytes(), b"original")


if __name__ == "__main__":
    unittest.main()
