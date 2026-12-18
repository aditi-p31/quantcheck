"""Offline tests use a copy of the real archived screen. Never execute its solutions."""
import contextlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "harness"))
import intoto

EXAMPLE = ROOT / "examples" / "intoto" / "qwen2.5-coder-3b-instruct-q2_K"


class VerifyRun(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "screen"
        shutil.copytree(EXAMPLE, self.path)

    def cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()), \
                patch("urllib.request.urlopen", side_effect=AssertionError("no network")), \
                patch("subprocess.run", side_effect=AssertionError("no execution")):
            code = intoto.main(["verify-run", str(self.path), *args])
        return code, json.loads(out.getvalue() or "{}")

    def change(self, name, update):
        path = self.path / name
        data = intoto.load_json(path)
        update(data)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_real_run_and_gate(self):
        rc, result = self.cli()
        self.assertEqual((rc, result["decision"], result["n_pass"], result["n_tasks"]),
                         (0, "review_required", 0, 15))
        self.assertFalse(result["authenticated"] or result["rescored"])
        self.assertEqual(self.cli("--fail-on-flag", "--model-sha256", result["model_sha256"]), (3, result))

    def test_wrong_model(self):
        self.assertEqual(self.cli("--model-sha256", "a" * 64), (1, {}))

    def test_wrong_claim_even_when_schema_valid(self):
        self.change("statement.json", lambda data: data["predicate"]["claims"][0].update(passed=True))
        self.assertEqual(intoto.check_statement(intoto.load_json(self.path / "statement.json")), [])
        self.assertEqual(self.cli("--fail-on-flag"), (1, {}))

    def test_transcript_bytes_matter(self):
        with (self.path / "generations.jsonl").open("a") as f:
            f.write("\n")
        self.assertEqual(self.cli(), (1, {}))

    def test_edited_origin(self):
        self.change("run_record.json", lambda data: data["runtime"].update(backend="changed"))
        self.assertEqual(self.cli(), (1, {}))

    def test_missing_file(self):
        (self.path / "scored.json").rename(self.path / "missing")
        self.assertEqual(self.cli(), (1, {}))

    def test_symlink(self):
        scores = self.path / "scored.json"
        scores.rename(self.path / "elsewhere")
        scores.symlink_to(self.path / "elsewhere")
        self.assertEqual(self.cli(), (1, {}))

    def test_invalid_totals_and_values_even_with_updated_hash(self):
        for update in (lambda d: d.update(passed=0), lambda d: d.update(n_pass=1),
                       lambda d: d.update(threshold=1), lambda d: d.pop("n_pass"),
                       lambda d: d.update(scorer_self_test="failed"),
                       lambda d: d["per_task"].popitem(),
                       lambda d: d["per_task"].update({"HumanEval/2": 0})):
            with self.subTest(change=update):
                shutil.copyfile(EXAMPLE / "scored.json", self.path / "scored.json")
                self.change("scored.json", update)
                sha = intoto.sha256_file(self.path / "scored.json")
                self.change("statement.json", lambda d: d["predicate"]["evidence"][-1]["digest"].update(sha256=sha))
                self.assertEqual(self.cli(), (1, {}))

    def test_duplicate_or_malformed_json(self):
        for bad in ('{"a":1,"a":1}', '[]', '{"x":', 'null', '{}'):
            with self.subTest(bad=bad):
                (self.path / "statement.json").write_text(bad)
                self.assertEqual(self.cli(), (1, {}))


if __name__ == "__main__":
    unittest.main()
