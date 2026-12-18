"""No downloads, Ollama, model execution or installed EvalPlus required."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "rerun-2026-10" / "scripts"
sys.path[:0] = [str(ROOT / "harness"), str(SCRIPTS)]
import audit
import score_runs
import rescore_census


class FakeServer:
    def __init__(self):
        self.manifest = "1" * 64
        self.commands = []
        self.chats = 0
        self.template = "template"
        self.fail_after = 0
        self.swap = False

    def shell(self, binary, command, tag, timeout):
        self.commands.append(command)
        if command == "pull":
            self.manifest = "2" * 64
        elif command == "rm":
            self.manifest = None
        return subprocess.CompletedProcess([], 0)

    def api(self, path, payload=None):
        if path == "/api/tags":
            return {"models": [{"name": "demo:latest", "digest": self.manifest}] if self.manifest else []}
        if path == "/api/show":
            return {"template": self.template}
        if path == "/api/version":
            return {"version": "fake"}
        if path != "/api/chat":
            raise AssertionError(path)
        self.chats += 1
        if self.swap:
            self.manifest = "3" * 64
        return {"done": self.chats != self.fail_after, "message": {"content": "example"}}


class AuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.inventory = self.out / "inventory.json"
        self.inventory.write_text(json.dumps({"artifacts": [{"tag": "demo"}]}))
        self.log = self.out / "audit_results.jsonl"
        self.suite = ["t1", "t2"]
        self.tasks = {tid: {"prompt": tid, "canonical_solution": "reference"} for tid in self.suite}
        self.server = FakeServer()
        fake = types.ModuleType("evalplus")
        fake.__version__ = "0.3.1"
        data = types.ModuleType("evalplus.data")
        data.get_human_eval_plus = lambda: self.tasks
        ctx = contextlib.ExitStack()
        self.addCleanup(ctx.close)
        ctx.enter_context(patch.dict(sys.modules, {"evalplus": fake, "evalplus.data": data}))
        ctx.enter_context(patch.multiple(audit, SUITE=self.suite, api=self.server.api,
                                         sh=self.server.shell, RESULTS=str(self.out),
                                         TASKS=self.tasks, create=True))
        ctx.enter_context(contextlib.redirect_stdout(io.StringIO()))
        ctx.enter_context(contextlib.redirect_stderr(io.StringIO()))

    def run_cli(self, *args):
        return audit.main(["--inventory", str(self.inventory), "--results-dir", str(self.out), *args])

    def latest(self):
        return score_runs.read_rows(self.log)[-1]

    def test_no_pull_or_remove_installed_even_with_cleanup(self):
        self.assertEqual(self.run_cli("--remove-model"), 0)
        self.assertEqual(self.server.commands, ["stop"])
        self.assertEqual(self.run_cli("--keep-model"), 0)
        self.assertEqual(self.server.commands, ["stop"])
        self.assertEqual(len(score_runs.read_rows(self.log)), 1)

    def test_pull_missing_then_reuse(self):
        self.server.manifest = None
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual(self.server.commands, ["pull", "stop"])

    def test_explicit_cleanup_after_success(self):
        self.server.manifest = None
        self.assertEqual(self.run_cli("--remove-model"), 0)
        self.assertEqual(self.server.commands, ["pull", "stop", "rm"])

    def test_failure_is_retryable_without_remove(self):
        self.server.manifest = None
        self.server.fail_after = 2
        self.assertEqual(self.run_cli("--remove-model"), 1)
        self.assertIn("error", self.latest())
        self.assertNotIn("transcript", self.latest())
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual(self.server.commands, ["pull", "stop", "stop"])
        self.assertEqual(self.server.chats, 4)

    def test_change_mid_run_prevents_cleanup_and_reuse(self):
        self.server.manifest = None
        self.server.swap = True
        self.assertEqual(self.run_cli("--remove-model"), 1)
        self.assertNotIn("rm", self.server.commands)
        self.assertIn("changed", self.latest()["error"])
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual(self.server.chats, 4)

    def test_cache_binds_build_template_prompt_and_transcript(self):
        self.log.write_text('{"tag":"demo","transcript":"old.jsonl"}\n')
        self.assertEqual(self.run_cli(), 0)
        initial = self.latest()
        self.assertEqual(self.run_cli("--refresh", "--remove-model"), 0)
        self.server.template = "updated"
        self.assertEqual(self.run_cli(), 0)
        self.tasks["t1"]["prompt"] = "new prompt"
        self.assertEqual(self.run_cli(), 0)
        path = self.out / "transcripts" / self.latest()["transcript"]
        path.write_text('{"task_id":"t1","solution":"different"}\n')
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual(self.server.chats, 10)
        self.assertNotIn("rm", self.server.commands)
        self.assertTrue((self.out / "transcripts" / initial["transcript"]).exists())
        self.assertNotEqual(path.name, self.latest()["transcript"])

    def test_log_without_terminal_newline(self):
        self.log.write_text('{"tag":"demo","error":"interrupted"}')
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual(len(score_runs.read_rows(self.log)), 2)

    def test_census_protected(self):
        with self.assertRaises(SystemExit):
            self.run_cli("--results-dir", str(ROOT / "results"))
        self.assertFalse(self.server.commands)

    @staticmethod
    def fake_score(path, tasks, ids, *args):
        return {tid: path.name == "reference.jsonl" or tid != "t2" for tid in ids}

    def test_limit_caps_pulls_on_cache_hits(self):
        self.server.manifest = None
        self.assertEqual(self.run_cli("--remove-model"), 0)
        self.inventory.write_text(json.dumps({"artifacts": [{"tag": "demo"}, {"tag": "second"}]}))
        self.assertEqual(self.run_cli("--remove-model", "--limit", "1"), 0)
        self.assertEqual(self.server.commands, ["pull", "stop", "rm", "pull", "rm"])

    def test_installed_alias_retained(self):
        self.inventory.write_text(json.dumps({"artifacts": [{"tag": "registry.ollama.ai/library/DEMO"}]}))
        self.assertEqual(self.run_cli("--remove-model"), 0)
        self.assertEqual(self.server.commands, ["stop"])

    def test_reference_failure_blocks_scoring(self):
        self.assertEqual(self.run_cli(), 0)
        out = self.out / "scores.jsonl"
        with patch.object(score_runs, "score", return_value={"t1": False, "t2": False}) as mock:
            self.assertEqual(rescore_census.main([str(self.out), str(out)]), 1)
            self.assertEqual(mock.call_count, 1)
            self.assertFalse(out.exists())

    def test_tampered_scores_rescored_and_duplicates_rejected(self):
        self.assertEqual(self.run_cli(), 0)
        out = self.out / "scores.jsonl"
        args = [str(self.out), str(out)]
        with patch.object(score_runs, "score", side_effect=self.fake_score) as fake:
            self.assertEqual(rescore_census.main(args), 0)
            original = score_runs.read_rows(out)[0]
            for diff in ({"tag": "wrong"}, {"transcript": "wrong.jsonl"},
                         {"transcript_sha256": "0" * 64}, {"per_task": {"t1": False, "t2": True}}):
                out.write_text(json.dumps(dict(original, **diff)) + "\n")
                self.assertEqual(rescore_census.main(args), 0)
                self.assertEqual(score_runs.read_rows(out), [original])
            self.assertEqual(fake.call_count, 10)
            out.write_text(out.read_text() * 2)
            with self.assertRaisesRegex(ValueError, "duplicate score key"):
                rescore_census.main(args)

    def test_legacy_conditions_kept_distinct(self):
        self.tasks = {f"HumanEval/{i}": {"prompt": "", "canonical_solution": "reference"} for i in range(164)}
        with patch.object(score_runs, "score", side_effect=self.fake_score):
            for dirname, count, size, rc in (("results-native", 2, 164, 0),
                                            ("results-sensitivity", 10, 49, 0),
                                            ("results-metalrep", 4, 15, 1)):
                out = self.out / (dirname + ".jsonl")
                self.assertEqual(rescore_census.main([str(ROOT / dirname), str(out)]), rc)
                rows = score_runs.read_rows(out)
                self.assertEqual(len(rows), count)
                self.assertEqual({r["n"] for r in rows}, {size})
                self.assertEqual(len({(r["tag"], r.get("condition"), r.get("source_file"))
                                      for r in rows}), count)

    def test_census_score_resume_and_replacement(self):
        self.assertEqual(self.run_cli(), 0)
        out = self.out / "scores.jsonl"
        with patch.object(score_runs, "score", side_effect=self.fake_score) as fake:
            for _ in range(2):
                self.assertEqual(rescore_census.main([str(self.out), str(out)]), 0)
            self.assertEqual(fake.call_count, 2)
            self.assertEqual(self.run_cli("--refresh"), 0)
            self.assertEqual(rescore_census.main([str(self.out), str(out)]), 0)
            self.assertEqual(fake.call_count, 4)
            self.assertEqual(len(score_runs.read_rows(out)), 1)
            (self.out / "transcripts" / self.latest()["transcript"]).write_text("")
            self.assertEqual(rescore_census.main([str(self.out), str(out)]), 1)
            self.assertEqual(score_runs.read_rows(out), [])
            self.assertEqual(fake.call_count, 4)

    def test_legacy_score_file_preserved(self):
        self.assertEqual(self.run_cli(), 0)
        out = self.out / "old.jsonl"
        content = '{"tag":"demo","n_pass":null}\n'
        out.write_text(content)
        with self.assertRaisesRegex(ValueError, "legacy"):
            rescore_census.main([str(self.out), str(out)])
        self.assertEqual(out.read_text(), content)

    def test_legacy_census_transcript_names_and_task_ids(self):
        rows = score_runs.read_rows(ROOT / "results" / "audit_results.jsonl")
        suite = json.loads((ROOT / "smoke_suite_v1.json").read_text())["suite_tasks"]
        completed = [r for r in rows if r.get("transcript") and not r.get("error")]
        self.assertEqual(len(completed), 334)
        for record in completed:
            path, ids, _ = score_runs.transcript_job(ROOT / "results", record, suite)
            self.assertEqual([row["task_id"] for row in score_runs.read_rows(path)], ids)


class ScorerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.transcript = Path(tmp.name) / "fake.jsonl"
        self.transcript.write_text('{"task_id":"t","solution":"generated text"}\n')
        self.result = {"t": [{"base_status": "pass", "plus_status": "pass"}]}

    def command(self, cmd, **kwargs):
        self.assertTrue(kwargs["check"])
        path = Path(cmd[cmd.index("--samples") + 1])
        if cmd[0].endswith(".sanitize"):
            path.with_name("samples-sanitized.jsonl").write_bytes(path.read_bytes())
        else:
            self.assertIn("--parallel", cmd)
            path.with_name("samples-sanitized_eval_results.json").write_text(json.dumps({"eval": self.result}))

    def test_incomplete_eval_never_becomes_a_score(self):
        with patch("subprocess.run", side_effect=self.command), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(score_runs.score(self.transcript, {"t": {}}), {"t": True})
            for entries in ([], [{}], [{"base_status": "pass"}], self.result["t"] * 2):
                self.result["t"] = entries
                self.assertIsNone(score_runs.score(self.transcript, {"t": {}}))
            self.result["t"] = [{"base_status": "timeout", "plus_status": "fail"}]
            self.assertEqual(score_runs.score(self.transcript, {"t": {}}), {"t": False})

    def test_duplicates_and_partial_input_rejected(self):
        with patch("subprocess.run") as run:
            self.assertIsNone(score_runs.score(self.transcript, {"t": {}, "u": {}}, ["t", "u"]))
            self.transcript.write_text(self.transcript.read_text() * 2)
            self.assertIsNone(score_runs.score(self.transcript, {"t": {}}))
            run.assert_not_called()

    def test_duplicate_json_fields_rejected(self):
        self.transcript.write_text('{"tag":"old","tag":"new"}\n')
        with self.assertRaisesRegex(ValueError, "duplicate JSON field"):
            score_runs.read_rows(self.transcript)

    def test_sanitizer_error_never_runs_raw_fallback(self):
        with patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "fake")) as run:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertIsNone(score_runs.score(self.transcript, {"t": {}}))
            self.assertEqual(run.call_count, 1)

    def test_serial_and_spawn_with_fake_scorer(self):
        # A fresh interpreter imports this module in every spawned worker.
        driver = self.transcript.with_suffix(".py")
        driver.write_text(textwrap.dedent(f"""
            import sys
            sys.path.insert(0, {str(SCRIPTS)!r})
            import score_runs
            def fake(path, tasks, ids, fingerprint):
                return {{'t': tasks['t'] == 42}}
            score_runs.score = fake
            if __name__ == '__main__':
                for workers in (1, 2):
                    jobs = [('unused', ['t'], '')] * 2
                    assert list(score_runs.score_jobs(jobs, {{'t': 42}}, workers)) == [{{'t': True}}] * 2
        """))
        subprocess.run([sys.executable, "-B", str(driver)], check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
