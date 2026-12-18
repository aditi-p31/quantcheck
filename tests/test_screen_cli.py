"""Exercise both CLI entry points and the real generation/scoring adapters with inert data."""
from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_intoto import FakeOllama, SUITE, intoto, screen_intoto
import audit
import score_runs


class ScreenCLI(unittest.TestCase):
    def test_flagged_screen_and_interrupted_attempt(self):
        fake = FakeOllama()
        self.addCleanup(fake.close)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        complete, interrupted = root / "complete", root / "interrupted"
        chats = []

        class Handler(fake.srv.RequestHandlerClass):
            def do_POST(self):
                if self.path != "/api/chat":
                    return super().do_POST()
                chats.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self._send({"done": len(chats) != len(SUITE) + 2, "message": {"content": "candidate"}})

        fake.srv.RequestHandlerClass = Handler
        tasks = {tid: {"prompt": tid + " ", "canonical_solution": "reference"} for tid in SUITE}
        modules = {"evalplus": SimpleNamespace(__version__="0.3.1"),
                   "evalplus.data": SimpleNamespace(get_human_eval_plus=lambda: tasks),
                   "evalplus.data.humaneval": SimpleNamespace(HUMANEVAL_PLUS_VERSION="fake")}

        def eval_command(args, **kwargs):
            samples = Path(args[args.index("--samples") + 1])
            if Path(args[0]).name == "evalplus.sanitize":
                samples.with_name("samples-sanitized.jsonl").write_bytes(samples.read_bytes())
                return
            self.assertEqual(Path(args[0]).name, "evalplus.evaluate")
            results = {}
            for i, row in enumerate(map(json.loads, samples.read_text().splitlines())):
                tid = row["task_id"]
                self.assertIn(row["solution"], (tid + " reference", "candidate"))
                passed = row["solution"] != "candidate" or i < 8
                results[tid] = [{"base_status": "pass", "plus_status": "pass" if passed else "fail"}]
            samples.with_name("samples-sanitized_eval_results.json").write_text(json.dumps({"eval": results}))

        (root / "evalplus.evaluate").touch()
        (root / "evalplus.sanitize").touch()
        args = ["--tag", fake.tag, "--host", fake.host, "--models-dir", fake.store,
                "--evaluator-id", "https://example.org/test", "--fail-on-flag", "--out-dir"]
        with ExitStack() as stack:
            use = stack.enter_context
            use(redirect_stdout(io.StringIO()))
            use(patch.dict(os.environ, {"no_proxy": "127.0.0.1"}))
            use(patch.dict(sys.modules, modules))
            use(patch.object(sys, "executable", str(root / "python")))
            use(patch.object(screen_intoto.shutil, "which", return_value="fake-ollama"))
            use(patch.multiple(audit, OLLAMA=None, OLLAMA_BIN="fake-ollama", RESULTS=None,
                               TASKS=None, create=True))
            shell = use(patch.object(audit, "sh"))
            commands = SimpleNamespace(run=eval_command, CalledProcessError=subprocess.CalledProcessError)
            use(patch.object(score_runs, "subprocess", commands))
            self.assertEqual(screen_intoto.main(args + [str(complete)]), 3)
            with self.assertRaisesRegex(SystemExit, "generation failed"):
                screen_intoto.main(args + [str(interrupted)])
            with self.assertRaisesRegex(SystemExit, "new --out-dir"):
                screen_intoto.main(args + [str(interrupted)])
            self.assertEqual([c.args for c in shell.call_args_list], [("fake-ollama", "stop", fake.tag)] * 2)

        self.assertEqual([r["model"] for r in chats], [fake.tag] * (len(SUITE) + 2))
        self.assertTrue(Path(fake.manifest_path).is_file())
        self.assertTrue((interrupted / "run_record.json").is_file())
        self.assertIn("incomplete", intoto.load_json(interrupted / "audit_record.json")["error"])
        for name in ("generations.jsonl", "scored.json", "statement.json"):
            self.assertFalse((interrupted / name).exists())

        with patch("urllib.request.urlopen", side_effect=AssertionError("offline")), \
                patch("subprocess.run", side_effect=AssertionError("no execution")), \
                redirect_stdout(io.StringIO()) as out:
            code = intoto.main(["verify-run", str(complete), "--model-sha256", fake.model, "--fail-on-flag"])
        result = json.loads(out.getvalue())
        self.assertEqual((code, result["decision"], result["n_pass"], result["n_tasks"]),
                         (3, "review_required", 8, 15))


if __name__ == "__main__":
    unittest.main()
