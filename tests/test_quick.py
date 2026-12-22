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
from llm_quantcheck import card, cli, doctor, endpoint, quick, outcome  # noqa: E402
from pack_answers import PERFECT  # noqa: E402
from pack_server import DEMO, PackServer, all_but, broken, good  # noqa: E402

KEY = "planted-key-value-0123456789"


class QuickCase(unittest.TestCase):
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
        self.assertTrue(out.startswith("Measured: 20 of 20 tasks passed (pack smoke).\n"))
        self.assertIn("at least 20 of 20 tasks must pass (the default of this pack", out)
        self.assertIn("With these limits the result is within_limits.", out)
        self.assertNotIn("Failed tasks", out)
        for words in ("quantcheck compare --help", "quantcheck screen --help", "quantcheck sweep --help",
                      "This run does not show how good the model is", "The model file behind it was not checked."):
            self.assertIn(words, out)
        text = Path("out/card.md").read_text(encoding="ascii")
        self.assertIn(text, out)
        line = next(x for x in out.splitlines() if x.startswith("Check the card: ")).split(": ", 1)[1]
        self.assertEqual(self.call(*line.split()[2:], command="card")[0], 0)
        self.assertEqual(sorted(os.listdir("out")), ["answers.jsonl", "answers.jsonl.run.json", "card.md", "record.private.json"])

    def test_a_broken_model(self):
        server = self.serve({"tiny": broken})
        code, out, err = self.call("--base-url", server.url, "--model", "tiny", "--out-dir", "out")
        self.assertEqual(code, 1, err)
        self.assertRegex(out.splitlines()[0], r"^Measured: \d+ of 20 tasks passed \(pack smoke\)\.$")
        self.assertRegex(out, r"  fruit-color +failed rules: .*looks for: empty_answer, garbled_text, repetition")
        before_limits = out.split("Limits:")[0]
        self.assertNotIn("prompt:", out)
        for word in ("flagged", "within_limits", "**"):
            self.assertNotIn(word, before_limits)
        for bold in out.split("**")[1::2]:
            self.assertTrue(bold.startswith("Measured:"), bold)

    def test_limits(self):
        server = self.serve({"tiny": all_but("small-sum")})
        ask = ("--base-url", server.url, "--model", "tiny")
        self.assertEqual(self.call(*ask, "--out-dir", "a")[0], 1)
        code, out, _ = self.call(*ask, "--out-dir", "b", "--min-passed", 19)
        self.assertEqual(code, 0)
        self.assertIn("at least 19 of 20 tasks must pass (from the options)", out)
        code, out, _ = self.call(*ask, "--out-dir", "e", "--show-answers")
        self.assertIn("      prompt: 'What is 6 plus 7? Reply with the number only.'\n      answer: 'I cannot say.'\n", out)
        code, out, _ = self.call(*ask, "--out-dir", "c", "--pack", "format")
        self.assertEqual(code, 0)
        self.assertIn("Limits: none given", out)
        for wrong in ("0", "21", "x"):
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
        self.assertEqual(self.call(*ask, "new", "--out-dir", "x", "--baseline", "none.json")[0], 2)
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
        self.assertTrue(out.startswith("Measured: 0 of 1 tasks passed (own task file)."))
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

    def test_a_model_that_only_reasons_gets_a_hint(self):
        server = self.serve({"r:think": lambda task, answer: ("", "length"), "mute": lambda task, answer: ("", "stop")})
        code, out, _ = self.call("--base-url", server.url, "--model", "r:think", "--out-dir", "out")
        self.assertEqual(code, 1)
        self.assertIn("\nNote: 20 of the failed tasks hit the limit of 96 tokens and gave no text. A model that reasons first can "
                      "do this and still work. Try a larger --max-tokens with a new --out-dir.\n", out)
        self.assertNotIn("Note:", self.call("--base-url", server.url, "--model", "mute", "--out-dir", "mute")[1])

    def test_the_default_limit_is_called_untried(self):
        server = self.serve({"tiny": all_but("small-sum")})
        ask = ("--base-url", server.url, "--model", "tiny", "--out-dir")
        words = "This default is a guess. The expectation that a healthy small model passes the smoke pack is not yet tested"
        self.assertIn(words, self.call(*ask, "a")[1])
        self.assertNotIn(words, self.call(*ask, "b", "--min-passed", 20)[1])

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
        self.assertIn("Add --out-dir out to go on", err)
        calls.clear()
        code, _, err = self.call(*ask[:-1], "two", "--json", "r.json")
        self.assertIn("Add --out-dir two and give new names for the result files to go on", err)
        calls[:] = "123456"
        code, out, _ = self.call(*ask)
        self.assertEqual((code, len(calls)), (0, 21), out)
        code, out, err = self.call(*ask)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("already holds a run", err)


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
        for name, more in (("a", []), ("b", ["--include-answers"]), ("c", ["--min-passed", "18"])):
            code, _, err = self.call("--base-url", server.url, "--model", "tiny", "--out-dir", name, "--junit", name + ".xml",
                                     "--json", name + ".json", *more)
            self.assertEqual(code, 0 if name == "c" else 1, err)
            top = ET.parse(name + ".xml").getroot()
            suite, = top
            self.assertEqual((suite.get("name"), suite.get("tests"), len(suite)), ("tiny", "20", 20))
            tag = "skipped" if name == "c" else "failure"
            found = {case.get("name"): case[0] for case in suite if len(case)}
            self.assertEqual(set(found), {"small-sum", "copy-code"})
            self.assertTrue(all(entry.tag == tag for entry in found.values()))
            self.assertEqual(suite.get("failures"), "0" if name == "c" else "2")
            data = json.loads(Path(name + ".json").read_text(encoding="utf-8"))
            self.assertEqual((data["schema"], data["pack"], data["exit_code"]), ("quantcheck.summary.v1", "smoke", code))
            target, = data["targets"]
            self.assertEqual((target["passed"], [f["task"] for f in target["failures"]]), (18, ["small-sum", "copy-code"]))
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
        self.assertEqual(ET.parse("r.xml").getroot()[0].get("failures"), "20")


class GuideTests(QuickCase):
    def test_the_example_output_is_what_the_stand_in_gives(self):
        server = self.serve(DEMO)
        guide = (ROOT / "docs/quick.md").read_text(encoding="utf-8")
        blocks = [block.split("```", 1)[0] for block in guide.split("```text\n")[1:]]
        code, out, _ = self.call("--base-url", server.url, "--model", "demo:q2_k", "--out-dir", "second")
        self.assertEqual((code, out), (1, blocks[0]))
        code, out, _ = self.call("--base-url", server.url, "--model", "demo:q8_0", "--out-dir", "first")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith(blocks[1]))

    def test_the_options_in_the_guide_are_real(self):
        guide = (ROOT / "docs/quick.md").read_text(encoding="utf-8")
        options = {o for a in quick.build_parser()._actions for o in a.option_strings}
        used = set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", guide))
        # --check, --tasks and --fail-on-regression are also options of quantcheck card, which the output names.
        self.assertLessEqual(used - {"--check", "--fail-on-regression", "--help", "--save"}, options)
        self.assertLessEqual(options - used - {"-h", "--tasks", "--pack", "--timeout", "--no-seed"}, set())


class PortTests(unittest.TestCase):
    def test_the_guide_names_every_port(self):
        guide = (ROOT / "docs/quick.md").read_text(encoding="utf-8")
        for port, _ in quick.PORTS:
            self.assertIn("| %d |" % port, guide)

    def test_the_lookup_of_the_doctor_is_used(self):
        with mock.patch.object(doctor.load(ROOT, "compare_fp16"), "find_binary", return_value="x"):
            self.assertIsNone(outcome.needs_llama(ROOT, None))


if __name__ == "__main__":
    unittest.main()
