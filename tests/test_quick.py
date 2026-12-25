"""quantcheck quick against stand-in servers on this machine. No model, no download, no other address."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]
import test_signs  # noqa: E402
from llm_quantcheck import card, cli, doctor, endpoint, quick, outcome, signs  # noqa: E402
from pack_answers import PERFECT  # noqa: E402
from pack_server import DEMO, PackServer, all_but, broken, good  # noqa: E402

KEY = "planted-key-value-0123456789"


class QuickCase(unittest.TestCase):
    details = True  # quick and sweep are called with --details, the long result. tests/test_short.py reads the short one

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="quantcheck test ")
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(str(self.work))
        env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
        env.update(NO_PROXY="*", QC_TEST_KEY=KEY)
        # The machine of the tester can have real servers, so the tests replace the list of ports.
        for patch in (mock.patch.dict(os.environ, env, clear=True), mock.patch.object(endpoint, "PAUSE", 0),
                      mock.patch.object(quick, "PORTS", ())):
            patch.start()
            self.addCleanup(patch.stop)

    def serve(self, models, **more):
        server = PackServer(models, **more)
        self.addCleanup(server.close)
        return server

    def ports(self, *servers):
        patch = mock.patch.object(quick, "PORTS", tuple((s if isinstance(s, int) else s.port, "stand-in") for s in servers))
        patch.start()
        self.addCleanup(patch.stop)

    def call(self, *args, command="quick"):
        out, err = io.StringIO(), io.StringIO()
        if self.details and command in ("quick", "sweep") and "--help" not in args:
            args = (*args, "--details")
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main([command, *map(str, args)])
            except SystemExit as stop:
                code = stop.code
        self.assertNotIn("Traceback", err.getvalue())
        self.assertNotIn(KEY, out.getvalue() + err.getvalue())
        return code, out.getvalue(), err.getvalue()

    def no_key_in_files(self):
        for path in self.work.rglob("*"):
            if path.is_file():
                self.assertNotIn(KEY.encode(), path.read_bytes(), path.name)


class RunTests(QuickCase):
    def test_a_passing_model(self):
        server = self.serve({"tiny": good})
        code, out, err = self.call("--base-url", server.url, "--model", "tiny", "--out-dir", "out")
        self.assertEqual(code, 0, err)
        self.assertTrue(out.split("\n", 1)[1].startswith("Measured: 22 of 22 tasks passed (pack smoke version 2).\n"))
        self.assertIn("at least 17 of 22 tasks must pass (the default of this pack", out)
        self.assertIn("With these limits the result is within_limits.", out)
        self.assertNotIn("Failed tasks", out)
        for words in ("quantcheck compare --help", "quantcheck screen --help", "quantcheck sweep --help",
                      "This run does not show how good the model is", "The model file behind it was not checked."):
            self.assertIn(words, out)
        first, text = Path("out/card.md").read_text(encoding="ascii").split("\n\n", 1)
        self.assertEqual(first, out.splitlines()[0])
        self.assertIn(text, out)
        line = next(x for x in out.splitlines() if x.startswith("Check the card: ")).split(": ", 1)[1]
        self.assertEqual(self.call(*line.split()[2:], command="card")[0], 0)
        self.assertEqual(sorted(os.listdir("out")), ["answers.jsonl", "answers.jsonl.run.json", "card.md", "record.private.json"])

    def test_a_broken_model(self):
        server = self.serve({"tiny": broken})
        code, out, err = self.call("--base-url", server.url, "--model", "tiny", "--out-dir", "out")
        self.assertEqual(code, 1, err)
        self.assertRegex(out.splitlines()[1], r"^Measured: \d+ of 22 tasks passed \(pack smoke version 2\)\.$")
        self.assertRegex(out, r"  fruit-color +failed rules: excludes\n")
        self.assertNotIn("written to find", out)
        self.assertNotIn("empty_answer, garbled_text", out)
        before_limits = out.split("Limits:")[0]
        self.assertNotIn("prompt:", out)
        for word in ("flagged", "within_limits", "**"):
            self.assertNotIn(word, before_limits)
        for bold in out.split("**")[1::2]:
            self.assertTrue(bold.startswith("Measured:"), bold)

    def test_limits(self):
        server = self.serve({"tiny": all_but("small-sum")})
        ask = ("--base-url", server.url, "--model", "tiny")
        self.assertEqual(self.call(*ask, "--out-dir", "a")[0], 0)
        self.assertEqual(self.call(*ask, "--out-dir", "a2", "--min-passed", 22)[0], 1)
        code, out, _ = self.call(*ask, "--out-dir", "b", "--min-passed", 21)
        self.assertEqual(code, 0)
        self.assertIn("at least 21 of 22 tasks must pass (from the options)", out)
        code, out, _ = self.call(*ask, "--out-dir", "e", "--show-answers")
        self.assertIn("      prompt: 'What is 6 plus 7? Reply with the number in digits only.'\n      answer: 'I cannot say.'\n"
                      "      this task was written to find, whatever its answer was: arithmetic\n", out)
        code, out, _ = self.call(*ask, "--out-dir", "c", "--pack", "format")
        self.assertEqual(code, 0)
        self.assertIn("Limits: none given", out)
        for wrong in ("0", "23", "x"):
            count = server.chats()
            code, out, err = self.call(*ask, "--out-dir", "d", "--min-passed", wrong)
            self.assertEqual((code, out, err.count("\n")), (2, "", 1), err)
            self.assertEqual(server.chats(), count)
            self.assertFalse(Path("d").exists())

    def test_a_baseline_record(self):
        server = self.serve({"old": all_but("small-sum"), "new": all_but("copy-code"), "same": all_but("small-sum")})
        ask = ("--base-url", server.url, "--model")
        self.assertEqual(self.call(*ask, "old", "--out-dir", "old", "--min-passed", 1)[0], 0)
        base = ("--baseline", "old/record.private.json")
        code, out, err = self.call(*ask, "new", "--out-dir", "new", *base, "--json", "new.json", "--junit", "new.xml")
        self.assertEqual(code, 1, err)
        self.assertIn("Newly failed against the baseline: 1. Recovered: 1.", out)
        self.assertIn("Limits: no task may fail that passed in the baseline record (from the options)", out)
        line = next(x for x in out.splitlines() if x.startswith("Check the card: ")).split(": ", 1)[1]
        self.assertEqual(self.call(*line.split()[2:], command="card")[0], 0)
        self.assertEqual(json.loads(Path("new.json").read_text(encoding="utf-8"))["targets"][0]["newly_failed"], 1)
        self.assertEqual(ET.parse("new.xml").getroot()[0].get("failures"), "1")
        self.assertEqual(self.call(*ask, "same", "--out-dir", "same", *base)[0], 0)
        count = server.chats()
        code, _, err = self.call(*ask, "new", "--out-dir", "x", "--pack", "format", *base)
        self.assertEqual((code, server.chats()), (2, count))
        self.assertIn("different_suite_or_grader", err)
        self.assertIn("this record is about another task file, another version of the pack or another grader", err)
        self.assertIn("Ask the old build again", err)
        self.assertIn("quick: --baseline: file not found.", self.call(*ask, "new", "--out-dir", "x", "--baseline", "none.json")[2])
        with mock.patch.object(outcome, "needs_llama", return_value=None):
            self.assertIn("cannot be compared", self.call("--gguf", "a.gguf", "--out-dir", "x", *base)[2])
        server.models["mute"] = lambda task, answer: ("", "stop")
        self.call(*ask, "mute", "--out-dir", "mute")
        self.assertIn("no task passed", self.call(*ask, "new", "--out-dir", "x", "--baseline", "mute/record.private.json")[2])
        self.assertFalse(Path("x").exists())

    def test_own_task_file(self):
        server = self.serve({"tiny": good})
        prompt = next(iter(server.tasks))
        Path("smoke").write_text(json.dumps({"id": "private-name", "prompt": prompt, "checks": {"exact": "x"}}) + "\n",
                                 encoding="utf-8")
        code, out, _ = self.call("--base-url", server.url, "--model", "tiny", "--tasks", "smoke", "--out-dir", "out",
                                 "--min-passed", 1, "--junit", "r.xml", "--json", "r.json")
        self.assertEqual(code, 1)
        self.assertTrue(out.split("\n", 1)[1].startswith("Measured: 0 of 1 tasks passed (own task file)."))
        for name in ("r.xml", "r.json"):
            self.assertIn("task_001", Path(name).read_text(encoding="utf-8"))
            self.assertNotIn("private-name", Path(name).read_text(encoding="utf-8"))

    def test_a_server_that_does_not_answer(self):
        server = self.serve({"tiny": None})
        code, out, err = self.call("--base-url", server.url, "--model", "tiny", "--out-dir", "out", "--junit", "r.xml",
                                   "--json", "r.json")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no result", err)
        self.assertFalse(Path("out").exists())
        case, = ET.parse("r.xml").getroot().iter("testcase")
        self.assertEqual(case[0].tag, "error")
        found = json.loads(Path("r.json").read_text(encoding="utf-8"))
        self.assertEqual((found["exit_code"], found["targets"][0]["state"]), (2, "no_answer"))

    def test_the_folders_of_a_model_file_stay_out_of_the_result_files(self):
        server = self.serve({"tiny": good})
        answer = server.answer

        def named(request, body):
            send = request.reply
            request.reply = lambda code, data=None: send(code, dict(data, model="/home/ana/m%d.gguf" % (server.chats() > 3)) if body else data)
            return answer(request, body)
        server.answer = named
        self.assertEqual(self.call("--base-url", server.url, "--model", "tiny", "--out-dir", "out", "--json", "r.json", "--junit", "r.xml")[0], 2)
        self.assertEqual(self.call("--target", "tiny=%s tiny" % server.url, "--out-dir", "s", "--json", "s.json", command="sweep")[0], 0)
        server.server.seen.clear()
        self.assertEqual(self.call("--target", "tiny=%s tiny" % server.url, "--out-dir", "t", "--json", "t.json", command="sweep")[0], 4)
        for name in ("r.json", "r.xml", "t.json", "t/table.md", "t/table.csv", "t/index.json"):
            text = Path(name).read_text(encoding="utf-8")
            self.assertIn("m1.gguf", text, name)
            self.assertNotIn("ana", text, name)

    def test_a_model_that_only_reasons_gets_a_hint(self):
        server = self.serve({"r:think": lambda task, answer: ("", "length"), "mute": lambda task, answer: ("", "stop")})
        code, out, _ = self.call("--base-url", server.url, "--model", "r:think", "--out-dir", "out")
        self.assertEqual(code, 1)
        self.assertIn("\nNote: 22 of the failed tasks hit the limit of 96 tokens and gave no text. A model that reasons first can "
                      "do this and still work. Try a larger --max-tokens with a new --out-dir.\n", out)
        self.assertNotIn("Note:", self.call("--base-url", server.url, "--model", "mute", "--out-dir", "mute")[1])

    def test_the_evidence_behind_the_default_limit_is_printed(self):
        server = self.serve({"tiny": all_but("small-sum")})
        ask = ("--base-url", server.url, "--model", "tiny", "--out-dir")
        words = "Two builds of one family are too few to call this limit settled."
        self.assertIn(words, self.call(*ask, "a")[1])
        self.assertNotIn(words, self.call(*ask, "b", "--min-passed", 20)[1])
        self.assertIn("a low count on this pack is not a sign of a defect", self.call(*ask, "c", "--pack", "format")[1])

    def test_a_reason_is_printed_once_and_with_our_options(self):
        server = self.serve({"null": lambda task, answer: (None, "length")})
        for more, reason in ((("--base-url", "http://127.0.0.1:9/v1", "--model", "m"), "cannot reach the host in --base-url"),
                             (("--base-url", server.url, "--model", "null"),
                              "Start again with a larger --max-tokens and a new --out-dir")):
            code, out, err = self.call(*more, "--junit", "r.xml")
            self.assertEqual((code, out), (2, ""))
            self.assertEqual(err.count(reason), 1, err)
            self.assertIn("quantcheck quick: no result.\n", err)
            self.assertNotIn("--url", err)
            self.assertNotIn("--save-answers", err)
            self.assertIn(reason, Path("r.xml").read_text(encoding="utf-8"))
            os.unlink("r.xml")

    def test_an_unlisted_model_gives_result_files(self):
        server = self.serve({"tiny": good})
        code, out, err = self.call("--base-url", server.url, "--model", "nope", "--junit", "r.xml", "--json", "r.json")
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err.count("does not list the model of --model"), 1)
        self.assertEqual(sorted(os.listdir(".")), ["r.json", "r.xml"])
        case, = ET.parse("r.xml").getroot().iter("testcase")
        self.assertIn("does not list the model", case[0].get("message"))
        self.assertEqual(json.loads(Path("r.json").read_text(encoding="utf-8"))["exit_code"], 2)
        self.assertEqual(server.chats(), 0)

    def test_a_stopped_run_goes_on(self):
        server = self.serve({"tiny": good})
        calls = []

        def stops(task, answer):
            calls.append(task["id"])
            return ("x", "content_filter") if len(calls) == 6 else (answer, "stop")
        server.models["tiny"] = stops
        ask = ("--base-url", server.url, "--model", "tiny", "--out-dir", "out")
        code, _, err = self.call(*ask)
        self.assertEqual(code, 2)
        self.assertIn("The same command goes on from the saved answers, but the same reply can come back.", err)
        calls.clear()
        code, _, err = self.call(*ask[:-1], "two", "--json", "r.json")
        self.assertIn("The same command goes on from the saved answers, but the same reply can come back.", err)
        calls[:] = "123456"
        code, out, _ = self.call(*ask)
        self.assertEqual((code, len(calls)), (0, 23), out)
        code, out, err = self.call(*ask)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("already holds a run", err)


def thinks(start, end):
    return lambda task, answer: (start + "What is asked here? " * 9 + end + "\n\n" + answer, "stop")


class SignTests(QuickCase):
    """Stand-ins that repeat the real answers in fixtures/real_answers. Tasks without one get a right answer."""

    def quick(self, name, *more):
        server = self.serve({"m": test_signs.maker(name)})
        code, out, err = self.call("--base-url", server.url, "--model", "m", "--out-dir", name, "--json", name + ".json",
                                   "--junit", name + ".xml", *more)
        self.assertIn(code, (0, 1), err)
        shown = out.split("What the answers show, read by quick and not by the grader:\n")[1].split("\n\n")[0].splitlines()
        return code, out, shown, json.loads(Path(name + ".json").read_text(encoding="utf-8"))["targets"][0]

    def test_an_unchanged_build_with_two_wrong_answers(self):
        code, out, shown, target = self.quick("unchanged-0.5b")
        self.assertEqual(code, 0)
        self.assertTrue(out.split("\n", 1)[1].startswith("Measured: 20 of 22 tasks passed"))
        self.assertEqual(shown, [
            "  None of these signs: empty, at the token limit, without a finish reason, identical, repeating, chat format markers, "
            "thinking block, failed task with a system message. The 2 failed tasks have answers of at most 1 word that their rules do not accept."])
        self.assertIn("  fruit-color   failed rules: contains\n  pick-fruit    failed rules: contains, excludes\n\n", out)
        for word in ("empty_answer", "garbled", "repetition"):
            self.assertNotIn(word, out)
        self.assertEqual([target[n] for n in signs.NAMES], [0] * 8 + [3])
        text = Path("unchanged-0.5b.xml").read_text(encoding="utf-8")
        self.assertNotIn("looks for", text)
        self.assertIn("this task was written to find, whatever its answer was: empty_answer", text)

    def test_defects(self):
        for name, words in (
                ("bytes-8m-random", ["17 of 22 answers: at the token limit (96)", "17 of 22 answers: identical to each other",
                                     "17 of 22 answers: filled for the most part by one short piece of text"]),
                ("format-no-answer-line", ["9 of 22 answers: empty or only white space"]),
                ("format-llama2", ["15 of 22 answers: with a marker of a chat format"]),
                ("format-no-system", ["1 of the 3 tasks with a system message failed"])):
            with self.subTest(name=name):
                code, _, shown, _ = self.quick(name)
                self.assertEqual(code, 0 if name == "format-no-system" else 1)
                for word in words:
                    self.assertEqual(sum(word in line for line in shown), 1, shown)

    def test_a_missing_finish_reason_is_not_the_token_limit(self):
        server = self.serve({"m": lambda task, answer: (answer, None),
                             "quiet": lambda task, answer: ({"content": "", "reasoning": "hm"}, None)})
        ask = ("--base-url", server.url, "--model")
        out = self.call(*ask, "m", "--out-dir", "a", "--json", "a.json")[1]
        self.assertIn("  22 of 22 answers: ended by the server without a finish reason. ", out)
        self.assertNotIn("at the token limit", out)
        target, = json.loads(Path("a.json").read_text(encoding="utf-8"))["targets"]
        self.assertEqual((target["answers_at_token_limit"], target["answers_without_finish_reason"]), (0, 22))
        self.assertNotIn("hit the limit", self.call(*ask, "quiet", "--out-dir", "b")[1])

    def test_no_sign_changes_an_exit_code(self):
        """The answers of a defect with a limit of 1, and a server that repeats markers inside right answers."""
        prompt = next(iter(self.serve({}).tasks))
        for text in ("<|im_end|>", "<think>x</think>x", "8" * 96):
            Path("own.jsonl").write_text(json.dumps({"id": "a", "prompt": prompt, "checks": {"contains": [text]}}) + "\n",
                                         encoding="utf-8")
            server = self.serve({"m": lambda task, answer: (text, "stop")})
            code, out, _ = self.call("--base-url", server.url, "--model", "m", "--tasks", "own.jsonl", "--min-passed", 1,
                                     "--out-dir", "o%d" % len(text))
            self.assertEqual(code, 0)
            self.assertIn("  1 of 1 answers: ", out)
        self.assertEqual(self.quick("bytes-8m-random", "--min-passed", 1)[0], 0)


SYSTEM = ("own-name", "shop-address", "last-word")


class SystemLimitTests(QuickCase):
    """--min-system-passed, a limit of quick and sweep and not of the text screen."""

    def ask(self, server, model, folder, *more):
        code, out, err = self.call("--base-url", server.url, "--model", model, "--out-dir", folder, "--json", folder + ".json",
                                   "--junit", folder + ".xml", *more)
        return code, out, json.loads(Path(folder + ".json").read_text(encoding="utf-8")), ET.parse(folder + ".xml").getroot()[0]

    def test_met_and_not_met(self):
        server = self.serve({"none": all_but(*SYSTEM), "one": all_but(*SYSTEM[:2]), "other": all_but("small-sum", *SYSTEM[:2])})
        for number, (model, limit, code, passed) in enumerate((("none", 1, 1, 0), ("one", 1, 0, 1), ("other", 2, 1, 1))):
            with self.subTest(model=model, limit=limit):
                got, out, data, suite = self.ask(server, model, "o%d" % number, "--min-system-passed", limit)
                result = "flagged" if code else "within_limits"
                self.assertEqual((got, data["exit_code"], data["limits"]["minimum_system_passed"]), (code, code, limit))
                self.assertIn("With these limits the result is within_limits.\nLimit of quick: at least %d of 3 tasks with a system "
                              "message must pass (--min-system-passed, a limit of quick and sweep, not of the text screen). %d of 3 "
                              "passed. With all limits of this run the result is %s. The record and the card do not say this.\n"
                              % (limit, passed, result), out)
                self.assertNotIn("To make this fail", out)
                target, = data["targets"]
                self.assertEqual((target["minimum_system_passed"], target["system_passed"], target["result"], target["gates_failed"]),
                                 (limit, passed, result, ["below_minimum_system"] if code else []))
                self.assertEqual({p.get("name"): p.get("value") for p in suite[0]}, {
                    "quantcheck.minimum_system_passed": str(limit), "quantcheck.system_passed": str(passed),
                    "quantcheck.system_tasks": "3"})
                failed = {case.get("name"): case[0] for case in suite.iter("testcase") if case[0:] and case[0].tag == "failure"}
                self.assertEqual(set(failed), set(SYSTEM[:3 - passed]) if code else set())
                for entry in failed.values():
                    self.assertIn("counts for --min-system-passed, a limit of quick and sweep, not of the text screen", entry.get("message"))
                self.assertEqual(suite.get("failures"), str(len(failed)))
        # Without another limit the text screen has none, and the limit of quick still holds.
        code, out, data, _ = self.ask(server, "none", "b", "--min-system-passed", 1, "--baseline", "o0/record.private.json")
        self.assertEqual((code, data["targets"][0]["newly_failed"]), (1, 0))

    def test_off_by_default_with_a_hint(self):
        server = self.serve({"none": all_but(*SYSTEM), "one": all_but(*SYSTEM[:2])})
        hint = "  To make this fail the run, give --min-system-passed 1, a limit of quick and sweep, not of the text screen.\n"
        for model, shown in (("none", True), ("one", False)):
            code, out, data, suite = self.ask(server, model, model)
            self.assertEqual((code, hint in out, "Limit of quick" in out), (0, shown, False))
            self.assertEqual(set(data["limits"]), {"minimum_passed", "baseline", "fail_on_regression"})
            self.assertFalse({"minimum_system_passed", "system_passed"} & set(data["targets"][0]))
            self.assertEqual(list(suite.iter("property")), [])

    def test_the_hint_comes_only_if_no_task_with_a_system_message_passed(self):
        models = {"p%d" % passed: all_but(*SYSTEM[passed:]) for passed in range(4)}
        server = self.serve(models)
        words = "give %s--min-system-passed 1, a limit of quick and sweep, not of the text screen."
        for passed, model in enumerate(models):
            code, out, _, _ = self.ask(server, model, model)
            self.assertEqual((code, words % "" in out), (0, passed == 0), out)
            self.assertEqual("  %d of the 3 tasks with a system message failed\n" % (3 - passed) in out, passed < 3)
        targets = [x for model in models for x in ("--target", "%s=%s %s" % (model, server.url, model))]
        code, out, _ = self.call(*targets, "--min-passed", 17, "--out-dir", "s", command="sweep")
        self.assertEqual(code, 0)
        self.assertIn("\nNote: every task with a system message failed for p0. To make this fail the sweep, "
                      + words % "the same command with ", out)
        code, out, _ = self.call(*targets[2:], "--min-passed", 17, "--out-dir", "t", command="sweep")
        self.assertEqual((code, "Note: every task" in out), (0, False))

    def test_a_value_that_does_not_fit(self):
        server = self.serve({"m": good})
        prompt = next(iter(server.tasks))
        Path("own.jsonl").write_text(json.dumps({"id": "a", "prompt": prompt, "checks": {"contains": ["ellow"]}}) + "\n",
                                     encoding="utf-8")
        for command, start in (("quick", ("--base-url", server.url, "--model", "m")), ("sweep", ("--target", "a=%s m" % server.url))):
            for more, words in ((("--tasks", "own.jsonl", "--min-system-passed", 1), "no task of this task file has a system message."),
                                (("--min-system-passed", 4), "must be from 1 to 3, the number of tasks with a system message."),
                                (("--min-system-passed", 0), "--min-system-passed")):
                code, out, err = self.call(*start, "--out-dir", "o", *more, command=command)
                self.assertEqual((code, out, err.count("\n")), (2, "", 1), err)
                self.assertIn(words, err)
        self.assertEqual((server.server.seen, os.listdir(".")), ([], ["own.jsonl"]))

    def test_a_server_without_an_answer(self):
        code, _, data, suite = self.ask(self.serve({"m": None}), "m", "o", "--min-system-passed", 1)
        self.assertEqual((code, data["targets"][0]["system_passed"], data["targets"][0]["state"]), (2, None, "no_answer"))
        self.assertEqual([p.get("name") for p in suite.iter("property")], ["quantcheck.minimum_system_passed"])

    def test_the_real_answers(self):
        """The 17 tasks with an unchanged prompt. One of them, own-name, has a system message."""
        Path("tasks.jsonl").write_bytes(test_signs.tasks_with_real_answers())
        names = ("unchanged-1.5b", "unchanged-0.5b", "format-no-system")
        server = self.serve({name: test_signs.maker(name) for name in names})
        for name, passed in zip(names, (17, 15, 16)):
            dropped = name == "format-no-system"
            limits = ("--tasks", "tasks.jsonl", "--min-passed", 13)  # 80 percent, rounded down
            code, out, _, _ = self.ask(server, name, name + "-off", *limits)
            self.assertTrue(out.split("\n", 1)[1].startswith("Measured: %d of 17 tasks passed" % passed))
            self.assertEqual((code, "give --min-system-passed 1" in out), (0, dropped))
            code, _, data, _ = self.ask(server, name, name + "-on", *limits, "--min-system-passed", 1)
            self.assertEqual((code, data["targets"][0]["gates_failed"]), (1, ["below_minimum_system"]) if dropped else (0, []))


class ThinkingTests(QuickCase):
    """Stand-ins only. No real model that reasons first was run."""

    def test_each_form(self):
        self.assertEqual(len(signs.THINKING), 6)
        forms = [(name, start, end) for name, start, end in signs.THINKING] + [("</think> without a start", "", "</think>")]
        for number, (name, start, end) in enumerate(forms):
            with self.subTest(form=name):
                server = self.serve({"m": thinks(start, end)})
                ask = ("--base-url", server.url, "--model", "m", "--out-dir")
                code, out, err = self.call(*ask, "off%d" % number)
                self.assertEqual(code, 1, err)
                self.assertIn("22 of 22 answers: with a thinking block at the start, or a </think> without its start. "
                              "Try --strip-thinking and a larger --max-tokens", out)
                self.assertNotIn("removed", out + err + Path("off%d/answers.jsonl" % number).read_text(encoding="utf-8"))
                code, out, err = self.call(*ask, "on%d" % number, "--strip-thinking", "--json", "r%d.json" % number)
                self.assertEqual(code, 0, out)
                self.assertTrue(out.split("\n", 1)[1].startswith("Measured: 22 of 22"))
                words = "a thinking block was removed from 22 of 22 answers before they were saved"
                self.assertIn(words, out)
                self.assertIn(words, err)
                target, = json.loads(Path("r%d.json" % number).read_text(encoding="utf-8"))["targets"]
                self.assertEqual((target["thinking_removed"], target["answers_with_thinking"]), (22, 0))
                rows = [json.loads(x) for x in Path("on%d/answers.jsonl" % number).read_text(encoding="utf-8").split("\n") if x]
                self.assertEqual({row["collected"]["thinking_removed"]["form"] for row in rows}, {name})
                record = json.loads(Path("on%d/answers.jsonl.run.json" % number).read_text(encoding="utf-8"))
                self.assertEqual(record["thinking_removed"], {
                    "answers_changed": 22, "blocks_without_a_start": 0 if start else 22, "answers_left_empty": 0,
                    "reasoning_fields_left_out": 0})
                self.assertEqual("without its start was taken as the block in 22)" in out, not start)
                self.assertIs(record["requested"]["strip_thinking"], True)

    def test_a_separate_field(self):
        for field in signs.REASONING_FIELDS:
            server = self.serve({"m": lambda task, answer: ({"content": answer, field: "PRIVATE THOUGHT"}, "stop")})
            for name, options, kept in (("off", (), True), ("on", ("--strip-thinking",), False)):
                folder = name + field
                code, out, err = self.call("--base-url", server.url, "--model", "m", "--out-dir", folder, *options)
                self.assertEqual(code, 0, err)
                self.assertEqual("PRIVATE THOUGHT" in Path(folder, "answers.jsonl").read_text(encoding="utf-8"), kept)
                self.assertEqual("removed from 0 of 22 answers before they were saved. A separate reasoning field was left out of 22"
                                 in out, not kept)

    def test_text_before_a_lone_end_is_removed_and_counted(self):
        server = self.serve({"m": lambda task, answer: (answer + "</think>" if task["id"] == "copy-code" else answer, "stop")})
        code, out, err = self.call("--base-url", server.url, "--model", "m", "--out-dir", "o", "--strip-thinking")
        words = ("removed from 1 of 22 answers before they were saved (all text before a </think> without its start was taken as "
                 "the block in 1, 1 are empty after it).")
        self.assertEqual(code, 0)
        self.assertIn(words, out)
        self.assertIn(words, err)
        self.assertIn("  copy-code   failed rules: ", out)

    def test_a_block_without_an_end_stays(self):
        server = self.serve({"m": lambda task, answer: ("<think>hm " + answer, "length")})
        code, out, _ = self.call("--base-url", server.url, "--model", "m", "--out-dir", "o", "--strip-thinking")
        self.assertEqual(code, 1)
        self.assertIn("removed from 0 of 22 answers", out)
        self.assertIn("It has no end or is a second one, so it was left there. Try a larger --max-tokens", out)

    def test_a_stopped_run_needs_the_same_setting(self):
        calls = []

        def stops(task, answer):
            calls.append(1)
            return ("x", "content_filter") if len(calls) == 6 else ("<think>a</think>" + answer, "stop")
        server = self.serve({"m": stops})
        ask = ("--base-url", server.url, "--model", "m", "--out-dir", "o")
        self.assertEqual(self.call(*ask, "--strip-thinking")[0], 2)
        for more in ((), ("--strip-thinking", "--max-tokens-field", "max_completion_tokens")):
            code, _, err = self.call(*ask, *more)
            self.assertEqual(code, 2)
            self.assertIn("the .partial file holds answers for another --", err)
        code, out, _ = self.call(*ask, "--strip-thinking")
        self.assertEqual((code, len(calls)), (0, 23))
        self.assertIn("removed from 22 of 22", out)

    def test_not_for_a_file(self):
        code, _, err = self.call("--gguf", "a.gguf", "--strip-thinking")
        self.assertEqual(code, 2)
        self.assertIn("do not fit --gguf", err)


class OtherServerTests(QuickCase):
    def test_the_name_of_the_token_limit(self):
        server = self.serve({"m": good}, token_field="max_completion_tokens")
        ask = ("--base-url", server.url, "--model", "m", "--out-dir")
        code, _, err = self.call(*ask, "a")
        self.assertEqual(code, 2)
        self.assertIn("asks for max_completion_tokens: --max-tokens-field max_completion_tokens.", err)
        code, _, err = self.call(*ask, "a", "--max-tokens-field", "max_completion_tokens", "--max-tokens", 50)
        self.assertEqual(code, 0, err)
        self.assertEqual({(b.get("max_tokens"), b.get("max_completion_tokens")) for b in server.bodies[1:]}, {(None, 50)})
        settings = json.loads(Path("a/answers.jsonl.run.json").read_text(encoding="utf-8"))["requested"]
        self.assertEqual((settings["max_tokens"], settings["max_tokens_field"]), (50, "max_completion_tokens"))
        code, _, err = self.call(*ask, "b", "--max-tokens-field", KEY)
        self.assertEqual((code, err.count("\n")), (2, 1))
        self.assertIn("--max-tokens-field has a value that it does not take", err)
        server.models["null"] = lambda task, answer: (None, "length")
        self.assertIn("the limit of 96 tokens", self.call("--base-url", server.url, "--model", "null", "--max-tokens-field",
                                                          "max_completion_tokens")[2])

    def test_the_header_of_the_key(self):
        server = self.serve({"m": good}, key=KEY, key_header="api-key")
        ask = ("--base-url", server.url, "--model", "m", "--key-env", "QC_TEST_KEY")
        self.assertEqual(self.call(*ask)[0], 2)
        code, _, err = self.call(*ask, "--junit", "r.xml", "--json", "r.json", "--key-header", "api-key", "--out-dir", "o", "--include-answers", "--show-answers")
        self.assertEqual(code, 0, err)
        self.assertEqual({key for _, _, key in server.server.seen[-20:]}, {None})  # no Authorization header next to it
        self.no_key_in_files()
        for more, words in ((("--key-header", KEY), "the key is part of another option"),
                            (("--key-header", "Host"), "--key-header takes the name of a header"),
                            (("--key-header", "a b\n"), "--key-header takes the name of a header")):
            count = len(server.server.seen)
            code, _, err = self.call(*ask, *more)
            self.assertEqual((code, len(server.server.seen)), (2, count))
            self.assertIn(words, err)
        code, _, err = self.call("--base-url", server.url, "--model", "m", "--key-header", "api-key")
        self.assertIn("--key-header needs a key from --key-env", err)

    def test_the_key_in_a_wrong_option_is_not_printed(self):
        """call() looks for the key in the output."""
        server = self.serve({"m": good}, key=KEY)
        for command, start in (("quick", ("--base-url", server.url, "--model", "m", "--key-env", "QC_TEST_KEY")),
                               ("sweep", ("--target", "a=%s m key-env=QC_TEST_KEY" % server.url, "--out-dir", "o"))):
            for option in ("--pack", "--tasks", "--baseline", "--min-passed", "--max-tokens", "--timeout", "--key-header"):
                self.assertEqual(self.call(*start, option, KEY, command=command)[0], 2, option)
            self.assertIn("unknown pack. The packs are smoke, format and translation.", self.call(*start, "--pack", KEY, command=command)[2])
        self.assertEqual(self.call("show", KEY, command="packs")[0], 2)
        self.assertEqual((server.server.seen, os.listdir(".")), ([], []))

    def test_the_key_as_the_model_name_is_refused_before_a_request_or_a_file(self):
        server = self.serve({"m": good}, key=KEY)
        code, out, err = self.call("--base-url", server.url, "--model", KEY, "--key-env", "QC_TEST_KEY", "--junit", "r.xml",
                                   "--json", "r.json")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("the key is part of another option", err)
        self.assertEqual((server.server.seen, os.listdir(".")), ([], []))


class ServerTests(QuickCase):
    def test_discovery_with_one_server(self):
        server = self.serve({"tiny": good})
        self.ports(server)
        code, out, err = self.call("--model", "tiny", "--out-dir", "out")
        self.assertEqual(code, 0, err)
        self.assertIn("found a server at " + server.url, err)
        self.assertEqual(server.server.seen[0], ("GET", "/v1/models", None))

    def test_discovery_with_none_or_several(self):
        code, out, err = self.call("--model", "tiny")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--base-url", err)
        one, two = self.serve({"a": good}), self.serve({"b": good})
        self.ports(one, two)
        code, out, err = self.call("--model", "a")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("2 servers found. Choose one with --base-url", err)
        self.assertEqual(one.chats() + two.chats(), 0)
        self.assertEqual(os.listdir("."), [])

    def test_other_programs_on_a_port_are_not_servers(self):
        locked = self.serve({"a": good}, key=KEY)
        odd = self.serve({})
        odd.answer = lambda request, body: request.reply(200, [1])
        self.ports(locked, odd)
        code, _, err = self.call("--model", "a")
        self.assertEqual(code, 2)
        self.assertIn("HTTP 401, it asks for a key", err)
        self.assertIn("no model server found", err)

    def test_discovery_contacts_only_the_loopback_address(self):
        import socket
        places, connect = [], socket.create_connection

        def watched(address, *args, **more):
            places.append(address)
            return connect(address, *args, **more)
        server = self.serve({"a": good})
        with mock.patch.object(socket, "create_connection", watched):
            self.ports(server, 9, 11)
            with mock.patch.dict(os.environ, HTTP_PROXY="http://192.0.2.1:3128", NO_PROXY=""):
                self.call("--list")
        self.assertEqual(sorted(places), sorted(("127.0.0.1", port) for port in (server.port, 9, 11)))

    def test_list_and_missing_model(self):
        server = self.serve({"a:1b": good})
        self.assertEqual(self.call("--list", "--base-url", server.url)[:2], (0, server.url + "\ta:1b\n"))
        self.ports(server)
        self.assertEqual(self.call("--list")[:2], (0, server.url + "\ta:1b\n"))
        code, out, err = self.call()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("reports one model. To use it, add --model a:1b", err)
        server.models["b"] = good
        self.assertIn("The server reports: a:1b, b.", self.call()[2])
        code, _, err = self.call("--model", "c")
        self.assertEqual(code, 2)
        self.assertIn("does not list the model", err)
        self.assertEqual(server.chats(), 0)

    def test_a_key_is_sent_only_to_a_named_address_and_never_shown(self):
        server = self.serve({"tiny": good}, key=KEY)
        code, _, err = self.call("--model", "tiny", "--key-env", "QC_TEST_KEY")
        self.assertEqual(code, 2)
        self.assertIn("--key-env needs --base-url", err)
        self.assertEqual(server.server.seen, [])
        ask = ("--base-url", server.url, "--model", "tiny", "--key-env")
        code, _, err = self.call(*ask, "QC_TEST_KEY", "--out-dir", "out", "--junit", "r.xml", "--json", "r.json",
                                 "--include-answers")
        self.assertEqual(code, 0, err)
        self.assertTrue(all(key == "Bearer " + KEY for _, _, key in server.server.seen))
        self.no_key_in_files()
        # Pasting the key itself in place of the name must not show it.
        self.assertEqual(self.call(*ask, KEY, "--out-dir", "b")[0], 2)
        self.assertEqual(self.call("--base-url", server.url, KEY)[0], 2)
        self.assertEqual(self.call("--base-url", server.url, "--api-key=" + KEY)[0], 2)
        self.no_key_in_files()

    def test_a_server_that_repeats_the_key_is_refused(self):
        server = self.serve({KEY: good})
        for more in (["--list"], ["--model", "tiny"]):
            self.assertEqual(self.call("--base-url", server.url, "--key-env", "QC_TEST_KEY", *more)[0], 2)

    def test_plain_http_to_another_machine_is_refused_before_any_request(self):
        with mock.patch.object(endpoint.Server, "send", side_effect=AssertionError("sent")):
            for more in (["--list"], ["--model", "tiny"]):
                code, _, err = self.call("--base-url", "http://192.0.2.7:8080/v1", "--key-env", "QC_TEST_KEY", *more)
                self.assertEqual(code, 2)
                self.assertIn("--base-url uses http to another machine", err)


class FileTests(QuickCase):
    def test_a_missing_llama_server_gives_one_line(self):
        with mock.patch.dict(os.environ, LLAMA_CPP_BIN=str(self.work)):
            code, out, err = self.call("--gguf", "model.gguf")
        self.assertEqual((code, out, err.count("\n")), (2, "", 1))
        self.assertIn("llama-server not found", err)
        self.assertEqual(self.call("--gguf", "a.gguf", "--model", "b")[0], 2)

    def test_a_file_goes_through_the_text_command(self):
        """The model run is replaced. Only the options that reach the text screen are looked at."""
        seen = []

        def text(args):
            seen.extend(args)
            print(json.dumps({"status": "incomplete", "reason": "server_failure"}))
            return 3
        with mock.patch.object(outcome, "needs_llama", return_value=None), mock.patch.object(outcome.cli, "main", text):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = quick.main(["--gguf", "hf:a/b/c.gguf", "--llama-bin", "bin", "--out-dir", "out"], ROOT, False)
        self.assertEqual((code, out.getvalue()), (3, ""))
        self.assertEqual(seen[0], "text")
        self.assertLessEqual({"--model=hf:a/b/c.gguf", "--max-tokens=96", "--llama-bin=bin"}, set(seen))
        options = {x for a in seen[1:] for x in [a.partition("=")[0]]}
        proc = card.subprocess.run([sys.executable, "-ISB", str(ROOT / outcome.SCREEN), "--help"], capture_output=True)
        for option in options:
            self.assertIn(option, proc.stdout.decode())
        self.assertFalse(Path("out").exists())


class ResultFileTests(QuickCase):
    def test_junit_and_json(self):
        server = self.serve({"tiny": all_but("small-sum", "copy-code")})
        prompts = [task["prompt"] for task, _ in server.tasks.values()]
        for name, more in (("a", ["--min-passed", "21"]), ("b", ["--min-passed", "21", "--include-answers"]), ("c", ["--min-passed", "20"])):
            code, _, err = self.call("--base-url", server.url, "--model", "tiny", "--out-dir", name, "--junit", name + ".xml",
                                     "--json", name + ".json", *more)
            self.assertEqual(code, 0 if name == "c" else 1, err)
            top = ET.parse(name + ".xml").getroot()
            suite, = top
            self.assertEqual((suite.get("name"), suite.get("tests"), len(suite)), ("tiny", "22", 22))
            tag = "skipped" if name == "c" else "failure"
            found = {case.get("name"): case[0] for case in suite if len(case)}
            self.assertEqual(set(found), {"small-sum", "copy-code"})
            self.assertTrue(all(entry.tag == tag for entry in found.values()))
            self.assertEqual(suite.get("failures"), "0" if name == "c" else "2")
            data = json.loads(Path(name + ".json").read_text(encoding="utf-8"))
            self.assertEqual((data["schema"], data["pack"], data["exit_code"]), ("quantcheck.summary.v1", "smoke", code))
            target, = data["targets"]
            self.assertEqual((target["passed"], [f["task"] for f in target["failures"]]), (20, ["small-sum", "copy-code"]))
            self.assertIn("contains", target["failures"][0]["codes"])
            both = Path(name + ".xml").read_text(encoding="utf-8") + Path(name + ".json").read_text(encoding="utf-8")
            if name == "b":
                self.assertIn("I cannot say.", both)
            else:
                for text in [*prompts, "I cannot say.", *(a for a in PERFECT["smoke"].values() if len(a) > 8)]:
                    self.assertNotIn(text, both)
        code, _, err = self.call("--base-url", server.url, "--model", "tiny", "--junit", "a.xml")
        self.assertEqual(code, 2)
        self.assertIn("--junit: the target already exists", err)

    def test_control_characters_give_valid_xml(self):
        server = self.serve({"tiny": lambda task, answer: ("\x00\x1b\x0c\ufffe]]>&<", "stop")})
        self.assertEqual(self.call("--base-url", server.url, "--model", "tiny", "--out-dir", "o", "--junit", "r.xml",
                                   "--include-answers")[0], 1)
        self.assertEqual(ET.parse("r.xml").getroot()[0].get("failures"), "22")


class GuideTests(QuickCase):
    def test_the_example_output_is_what_the_stand_in_gives(self):
        server = self.serve(DEMO)
        guide = (ROOT / "docs/quick-reference.md").read_text(encoding="utf-8")
        blocks = [block.split("```", 1)[0] for block in guide.split("```text\n")[1:]]
        code, out, _ = self.call("--base-url", server.url, "--model", "demo:q2_k", "--out-dir", "second")
        time = re.compile(r"(?<=started )[0-9TZ:-]+|(?<=with QuantCheck )[0-9][0-9a-z.]*[0-9]")  # and the version
        self.assertEqual((code, time.sub("", out)), (1, time.sub("", blocks[0])))
        code, out, _ = self.call("--base-url", server.url, "--model", "demo:q8_0", "--out-dir", "first")
        self.assertEqual(code, 0)
        self.assertTrue(time.sub("", out).startswith(time.sub("", blocks[1])))

    def test_the_options_in_the_guide_are_real(self):
        guide = (ROOT / "docs/quick-reference.md").read_text(encoding="utf-8")
        options = {o for a in quick.build_parser()._actions for o in a.option_strings}
        used = set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", guide))
        # --check, --tasks and --fail-on-regression are also options of quantcheck card, which the output names.
        # --version is an option of llama-server and --merge one of llama-gguf-split.
        self.assertLessEqual(used - {"--check", "--fail-on-regression", "--help", "--save", "--merge", "--version"}, options)
        self.assertLessEqual(options - used - {"-h", "--tasks", "--pack", "--timeout", "--no-seed"}, set())


class PortTests(unittest.TestCase):
    def test_the_guide_names_every_port(self):
        guide = (ROOT / "docs/quick-reference.md").read_text(encoding="utf-8")
        for port, _ in quick.PORTS:
            self.assertIn("| %d |" % port, guide)

    def test_the_lookup_of_the_doctor_is_used(self):
        with mock.patch.object(doctor.load(ROOT, "compare_fp16"), "find_binary", return_value="x"):
            self.assertIsNone(outcome.needs_llama(ROOT, None))


if __name__ == "__main__":
    unittest.main()
