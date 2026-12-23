"""Run the shell step of action.yml on this machine with the bundled example data. See run_action_locally.py."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "src"))
from llm_quantcheck import packs  # noqa: E402
from pack_answers import PERFECT  # noqa: E402
import run_action_locally as local  # noqa: E402

JOB = ROOT / "examples/text/ci"
RECORD = ROOT / "examples/intoto/qwen2.5-coder-3b-instruct-q2_K"
WORKFLOW = ROOT / ".github/workflows/test-action.yml"


# These stand in for a script of the repository. The first runs the real one and only adds a note.
NOTE = ("import os, runpy, sys\n"
        "print('note: /Users/alice\\nsecond line', file=sys.stderr, flush=True)\n"
        "runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'real.py'), run_name='__main__')\n")
FIXED = "import sys\nprint(%r)\nprint('note', file=sys.stderr)\nsys.exit(%d)\n"


@unittest.skipUnless(local.find_bash(), "bash is needed. On Windows, the one of Git")
class ActionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="quantcheck test ")  # a space, as in many Windows paths
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()
        self.baseline = self.save("reference.jsonl", "baseline.json")

    def save(self, answers, name):
        target = self.work / name
        subprocess.run([sys.executable, "-ISB", str(ROOT / "harness/text_screen.py"), "--tasks", str(JOB / "tasks.jsonl"),
                        "--answers", str(JOB / answers), "--save", str(target)], check=True, capture_output=True)
        return target

    def text(self, file, **more):
        given = dict(check="text", tasks=JOB / "tasks.jsonl", answers=JOB / file, baseline=self.baseline, min_passed=2)
        return local.run_action(self.work, **dict(given, **more))

    def checkout_with(self, script, source):
        """A copy of what the action uses, with a stand-in for one script. The real one is beside it as real.py."""
        root = Path(tempfile.mkdtemp(dir=self.work)) / "checkout"
        for name in ("src", "harness", ".github/action"):
            shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(ROOT / "smoke_suite_v1.json", root)
        (root / "harness" / script).replace(root / "harness" / "real.py")
        (root / "harness" / script).write_bytes(source.encode())
        return root

    def assertInvalid(self, result, words):
        code, outputs, summary, log = result
        self.assertEqual((code, outputs, summary), (2, {"decision": "inconclusive", "exit-code": "2"}, ""))
        self.assertIn(words, log)
        self.assertNotIn(str(self.work), log)

    def test_passing_case(self):
        code, outputs, summary, log = self.text("fixed.jsonl")
        path = outputs.pop("card")
        self.assertEqual((code, outputs), (0, {"decision": "within_limits", "tasks": "3", "passed": "3",
                                               "newly-failed": "0", "exit-code": "0"}))
        self.assertIn("\n**Measured: 3 of 3 tasks passed.**\n", summary)
        self.assertIn("the result is within_limits. The saved record holds no limits.", summary)
        self.assertEqual(Path(path).read_bytes().decode(), summary)
        self.assertNotIn("\\", path)
        self.assertEqual(log.splitlines(), [
            "::notice title=QuantCheck::expect-model is empty or not set, so answers of another model would also be "
            "accepted.",
            "::notice title=QuantCheck::expect-answers-sha256 is empty or not set, so an older answers file would also "
            "be accepted.",
            "QuantCheck: within_limits, 3 of 3 tasks"])
        # The private record is gone. The same answers give the same record again, so the card can be checked.
        self.assertEqual([p.name for p in Path(path).parent.iterdir()], ["card.md"])
        again = hashlib.sha256(self.save("fixed.jsonl", "again.json").read_bytes()).hexdigest()
        self.assertIn(again, summary)

    def test_flagged_case_fails_only_if_asked(self):
        for stop, expected in (("true", 1), ("false", 0)):
            code, outputs, summary, _ = self.text("regression.jsonl", fail_on_flag=stop)
            self.assertEqual((code, outputs["decision"], outputs["exit-code"], outputs["newly-failed"]),
                             (expected, "flagged", "1", "1"))
            self.assertIn("**Measured: 2 of 3 tasks passed.** Newly failed against the baseline: 1.\n", summary)
            self.assertIn("the result is flagged, failed gates: new_failure.", summary)

    def test_a_bundled_pack_by_its_name(self):
        path = packs.path("smoke")
        tasks = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]
        rows = [{"id": t["id"], "prompt": t["prompt"], **({"system": t["system"]} if "system" in t else {}),
                 "answer": PERFECT["smoke"][t["id"]], "finish_reason": "stop"} for t in tasks]
        answers = self.work / "pack.jsonl"
        answers.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        code, outputs, _, log = self.text(answers, tasks="builtin:smoke", baseline="", min_passed=17)
        self.assertEqual((code, outputs["pack"], outputs["pack-version"], outputs["passed"]), (0, "smoke", "2", "22"), log)
        self.assertInvalid(self.text(answers, tasks="builtin:nope", baseline="", min_passed=17), "unknown pack")

    def test_minimum_without_a_baseline(self):
        for minimum, code, decision in ((2, 0, "within_limits"), (3, 1, "flagged")):
            found = self.text("regression.jsonl", baseline="", min_passed=minimum)
            self.assertEqual((found[0], found[1]["decision"], found[1]["newly-failed"]), (code, decision, ""))

    def test_an_empty_input_that_turns_a_rule_off_is_named_in_the_log(self):
        """A workflow expression without a value gives an empty input, which looks the same as a missing one."""
        given = {"baseline": self.baseline, "min_passed": 2, "expect_model": "router-v2",
                 "expect_answers_sha256": hashlib.sha256((JOB / "fixed.jsonl").read_bytes()).hexdigest()}
        self.assertNotIn("::notice", self.text("fixed.jsonl", **given)[3])
        for name, words in (("baseline", "newly failed tasks are not looked for."),
                            ("min_passed", "there is no lower limit for the number of passed tasks."),
                            ("expect_model", "answers of another model would also be accepted."),
                            ("expect_answers_sha256", "an older answers file would also be accepted.")):
            code, _, _, log = self.text("fixed.jsonl", **dict(given, **{name: ""}))
            self.assertEqual((code, log.count("::notice")), (0, 1), name)
            self.assertIn("%s is empty or not set, so %s" % (name.replace("_", "-"), words), log)
        # The answers with a new failure: without the baseline the step passes, and the log says why that is less.
        code, outputs, _, log = self.text("regression.jsonl", baseline="")
        self.assertEqual((code, outputs["decision"], outputs["newly-failed"]), (0, "within_limits", ""))
        self.assertIn("baseline is empty or not set, so newly failed tasks are not looked for.", log)
        # An empty value for an input with a default is not the default.
        self.assertInvalid(self.text("fixed.jsonl", fail_on_flag=""), "must be true or false")

    def test_text_on_standard_error_does_not_change_a_valid_decision(self):
        said = "The check wrote 2 lines to standard error. That text is not shown here"
        root = self.checkout_with("text_screen.py", NOTE)
        for file, expected in (("fixed.jsonl", (0, "within_limits", "0")), ("regression.jsonl", (1, "flagged", "1"))):
            code, outputs, summary, log = self.text(file, checkout=root)
            self.assertEqual((code, outputs["decision"], outputs["exit-code"]), expected, log)
            self.assertEqual(summary, self.text(file)[2])
            self.assertIn(said, log)
            self.assertNotIn("alice", log + summary)
        self.assertInvalid(self.text("fixed.jsonl", checkout=root, min_passed=4), "invalid_minimum")
        code, outputs, _, log = local.run_action(self.work, checkout=self.checkout_with("intoto.py", NOTE), check="code",
                                                 record=RECORD)
        self.assertEqual((code, outputs["decision"], said in log, "alice" in log), (3, "review_required", True, False))

    def test_a_refused_record_does_not_play_down_standard_error(self):
        """verify writes the reason for a refusal there, so the log must not say that the text does not matter."""
        record = self.work / "record"
        shutil.copytree(RECORD, record)
        with open(record / "generations.jsonl", "ab") as stream:
            stream.write(b"\n")
        result = local.run_action(self.work, check="code", record=record)
        self.assertInvalid(result, "Run quantcheck verify on it to see why. There is no decision.")
        self.assertIn("The check wrote 1 line to standard error. That text is not shown here, because", result[3])
        self.assertNotIn("does not change", result[3])

    def test_output_that_is_no_result_is_inconclusive(self):
        """Each stand-in also writes to standard error, which must not matter in this direction either."""
        good = {"tasks": 3, "passed": 3, "failed": 0, "newly_failed": 0}
        for script, more in (("text_screen.py", dict(check="text", tasks=JOB / "tasks.jsonl", answers=JOB / "fixed.jsonl",
                                                     min_passed=2)), ("intoto.py", dict(check="code", record=RECORD))):
            key, passing, flagged, stop = (("status", "within_limits", "flagged", 1) if more["check"] == "text" else
                                           ("decision", "screen_passed", "review_required", 3))
            fits = json.dumps(dict(good, **{key: passing}))
            for output, status in (("", 0), ("usage: text_screen.py [-h]", 0), ("[]", 0), ("{}", 0), (fits, stop),
                                   (json.dumps(dict(good, **{key: flagged})), 0), (fits + "\nmore", 0), (fits, 2),
                                   (json.dumps(dict(good, **{key: "measured"})), 0),
                                   (fits, 0)):  # the last one fits its exit code, but nothing was checked or saved
                with self.subTest(script=script, output=output, status=status):
                    root = self.checkout_with(script, FIXED % (output, status))
                    self.assertInvalid(local.run_action(self.work, checkout=root, fail_on_flag="false", **more),
                                       "There is no decision.")

    def test_code_record(self):
        for stop, expected in (("true", 3), ("false", 0)):
            code, outputs, summary, _ = local.run_action(self.work, check="code", record=RECORD, fail_on_flag=stop)
            self.assertEqual((code, outputs["decision"], outputs["passed"], outputs["tasks"], outputs["exit-code"]),
                             (expected, "review_required", "0", "15", "3"))
            self.assertIn("**Result: review_required.**", summary)

    def test_code_record_of_the_expected_model_and_run(self):
        pins = {"model_sha256": json.loads((RECORD / "run_record.json").read_text(encoding="utf-8"))["model_sha256"],
                "expect_statement_sha256": hashlib.sha256((RECORD / "statement.json").read_bytes()).hexdigest()}
        code, outputs, _, log = local.run_action(self.work, check="code", record=RECORD, **pins)
        self.assertEqual((code, outputs["decision"], "::notice" in log), (3, "review_required", False))
        for left_out in pins:
            given = {k: v for k, v in pins.items() if k != left_out}
            _, _, _, log = local.run_action(self.work, check="code", record=RECORD, **given)
            self.assertEqual(log.count("::notice"), 1)
            self.assertIn(left_out.replace("_", "-") + " is empty or not set", log)

    def test_relative_paths_start_at_the_workspace(self):
        code, _, _, _ = local.run_action(self.work, cwd=JOB, check="text", tasks="tasks.jsonl", answers="fixed.jsonl",
                                         min_passed=3)
        self.assertEqual(code, 0)

    def test_inputs_without_a_decision_never_pass(self):
        # fail-on-flag: false must not hide a broken run.
        for more, words in (
                ({"baseline": "", "min_passed": ""}, "needs min-passed, baseline or both"),
                ({"min_passed": "0"}, "min-passed must be"), ({"min_passed": "two"}, "min-passed must be"),
                ({"min_passed": "9" * 5000}, "min-passed must be"),
                ({"min_passed": "4"}, "invalid_minimum"), ({"answers": ""}, "needs the inputs tasks and answers"),
                ({"answers": "--help"}, "no valid decision"), ({"tasks": self.work}, "no valid decision"),
                ({"tasks": ROOT / "examples/text/tasks.jsonl"}, "different_suite_or_grader"),
                ({"baseline": JOB / "tasks.jsonl"}, "no valid decision"),
                ({"expect_model": "router-v9"}, "unexpected_reported_model"),
                ({"expect_answers_sha256": "0" * 64}, "unexpected_answers_sha256"),
                ({"check": "nope"}, "must be text or code"), ({"fail_on_flag": "no"}, "must be true or false"),
                ({"record": RECORD}, "does not belong to check: text")):
            with self.subTest(more=more):
                self.assertInvalid(self.text("fixed.jsonl", **dict({"fail_on_flag": "false"}, **more)), words)
        for more, words in (({}, "needs the input record"), ({"record": self.work}, "was not accepted"),
                            ({"record": "--help"}, "must be a folder"),
                            ({"record": RECORD, "model_sha256": "0" * 64}, "was not accepted"),
                            ({"record": RECORD, "expect_statement_sha256": "0" * 64}, "not have the expected SHA-256"),
                            ({"record": RECORD, "expect_statement_sha256": "x"}, "64 lowercase hex digits"),
                            ({"record": RECORD, "min_passed": "1"}, "does not belong to check: code")):
            with self.subTest(more=more):
                self.assertInvalid(local.run_action(self.work, check="code", fail_on_flag="false", **more), words)

    def test_an_unexpected_error_is_never_exit_1(self):
        """Exit 1 means flagged. A stand-in error inside the program must end as a run without a decision."""
        code = ("import runpy, sys; sys.argv = ['run.py']; from unittest import mock; sys.path.insert(0, %r)\n"
                "from llm_quantcheck import card\n"
                "card.make = mock.Mock(side_effect=TypeError('/Users/alice'))\n"
                "runpy.run_path(%r, run_name='__main__')" % (str(ROOT / "src"), str(ROOT / ".github/action/run.py")))
        output = self.work / "output"
        env = dict(os.environ, QUANTCHECK_CHECK="code", QUANTCHECK_RECORD=str(RECORD), QUANTCHECK_FAIL_ON_FLAG="false",
                   RUNNER_TEMP=str(self.work), GITHUB_STEP_SUMMARY=str(self.work / "summary"))
        for target in (str(output), str(self.work / "none" / "output")):
            proc = subprocess.run([sys.executable, "-B", "-c", code], env=dict(env, GITHUB_OUTPUT=target),
                                  stdin=subprocess.DEVNULL, capture_output=True)
            self.assertEqual((proc.returncode, proc.stderr, b"alice" in proc.stdout), (2, b"", False))
            self.assertIn(b"an input cannot be used. There is no decision.", proc.stdout)
        self.assertEqual(output.read_text(encoding="utf-8"), "decision=inconclusive\nexit-code=2\n")

    def test_expected_model_name_that_looks_like_a_path(self):
        """On Windows, the bash of Git rewrites such a value for other programs unless it is told not to."""
        rows = [json.loads(line) for line in (JOB / "fixed.jsonl").read_text(encoding="utf-8").splitlines()]
        answers = self.work / "answers.jsonl"
        answers.write_bytes("".join(json.dumps(dict(r, model="/models/x.gguf")) + "\n" for r in rows).encode("utf-8"))
        code, outputs, _, _ = self.text(answers, expect_model="/models/x.gguf")
        self.assertEqual((code, outputs["decision"]), (0, "within_limits"))
        self.assertIn("export MSYS2_ENV_CONV_EXCL=QUANTCHECK_EXPECT_MODEL\n", local.read_action()[2])

    def test_expected_model_and_digest(self):
        digest = hashlib.sha256((JOB / "fixed.jsonl").read_bytes()).hexdigest()
        self.assertEqual(self.text("fixed.jsonl", expect_model="router-v2", expect_answers_sha256=digest)[0], 0)

    def test_inputs_are_never_run_by_the_shell(self):
        mark = self.work / "mark"
        for text in ("$(touch '%s')" % mark, "`touch '%s'`" % mark, "x\"; touch '%s'; \"" % mark, "x\ndecision=pass"):
            for name in ("tasks", "answers", "baseline", "min_passed", "expect_model", "fail_on_flag", "check"):
                code, outputs, _, _ = self.text("fixed.jsonl", **{name: text})
                self.assertEqual((code, outputs["decision"], mark.exists()), (2, "inconclusive", False), (name, text))

    @unittest.skipIf(os.name == "nt", "uses POSIX stand-in programs")
    def test_missing_or_old_python(self):
        programs = self.work / "bin"
        programs.mkdir()
        self.assertInvalid(self.text("fixed.jsonl", path=str(programs)), "Python 3.9 or newer is needed")
        for name in ("python", "python3"):  # an old Python answers the version question with exit 1
            (programs / name).write_bytes(b"#!/bin/sh\nexit 1\n")
            (programs / name).chmod(0o755)
        self.assertInvalid(self.text("fixed.jsonl", path=str(programs)), "Python 3.9 or newer is needed")
        (programs / "python3").unlink()
        (programs / "python3").symlink_to(sys.executable)
        self.assertEqual(self.text("fixed.jsonl", path=str(programs))[0], 0)


class FileTests(unittest.TestCase):
    def test_every_input_reaches_the_script_and_nothing_else_does(self):
        defaults, variables, script = local.read_action()
        self.assertEqual(set(variables.values()), set(defaults))
        self.assertEqual(set(variables), {"QUANTCHECK_" + n.upper().replace("-", "_") for n in defaults})
        self.assertNotIn("${{", script)

    def test_no_expression_in_a_script_and_every_action_is_pinned(self):
        for path in (ROOT / "action.yml", WORKFLOW):
            text = path.read_text(encoding="utf-8")
            for indent, body in re.findall(r"(?m)^( *)(?:- )?run: (.*(?:\n(?:\1 .*|$))*)", text):
                self.assertNotIn("${{", body)
            for used in re.findall(r"uses: (.*)", text):
                self.assertRegex(used, r"^(\./|[\w-]+/[\w-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+)$")
            self.assertNotIn("secrets", text)

    def test_the_same_pins_as_the_older_workflow(self):
        older = (ROOT / ".github/workflows/check-quantcheck.yml").read_text(encoding="utf-8")
        for used in re.findall(r"uses: (actions/.*)", WORKFLOW.read_text(encoding="utf-8")):
            self.assertIn(used, older)

    def test_files_are_valid_yaml(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is not installed")
        defaults, variables, script = local.read_action()
        action = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
        step, = action["runs"]["steps"]
        self.assertEqual({k: v.get("default", "") for k, v in action["inputs"].items()}, defaults)
        self.assertEqual(step["env"], {k: "${{ inputs.%s }}" % v for k, v in variables.items()})
        self.assertEqual((step["run"], step["shell"]), (script, "bash"))
        jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
        self.assertEqual(jobs["action"]["strategy"]["matrix"]["os"], ["ubuntu-24.04", "macos-15-intel", "windows-latest"])
        for used in jobs["action"]["steps"]:
            if used.get("uses") == "./":
                self.assertLessEqual(set(used["with"]), set(defaults))

    def test_guide_lists_every_input_and_output(self):
        guide = (ROOT / "docs/action-reference.md").read_text(encoding="utf-8")
        text = (ROOT / "action.yml").read_text(encoding="utf-8")
        outputs = re.findall(r"(?m)^  ([\w-]+):$", text.split("\noutputs:\n", 1)[1].split("\nruns:", 1)[0])
        self.assertEqual(len(outputs), 8)
        for name in [*local.read_action()[0], *outputs]:
            self.assertIn("| `%s` |" % name, guide)
        optional = runpy.run_path(str(ROOT / ".github/action/run.py"), run_name="read")["OPTIONAL"]
        for name, words in [*optional["text"].items(), *optional["code"].items()]:
            self.assertIn("| `%s` | %s |" % (name, words.rstrip(".")), guide)

    def test_no_dashes_in_text(self):
        for path in (ROOT / "action.yml", WORKFLOW, ROOT / ".github/action/run.py", Path(local.__file__), Path(__file__),
                     HERE / "test_card.py"):
            self.assertNotRegex(path.read_text(encoding="utf-8"), "[%s%s]" % (chr(0x2013), chr(0x2014)), path)


if __name__ == "__main__":
    unittest.main()
