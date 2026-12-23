"""What a first-time user runs into: files that do not load, results without a name, and advice that does not help."""
import io
import json
import os
from pathlib import Path
import platform
import re
import struct
import subprocess
import sys
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]
from llm_quantcheck import card, cli, doctor, endpoint, outcome, quick, reasons, sweep  # noqa: E402
from pack_server import all_but, good, known_tasks  # noqa: E402
import test_compare_fp16 as llama  # noqa: E402
from test_quick import KEY, QuickCase  # noqa: E402
import test_signs  # noqa: E402

FIRST = r"^%s: %s\. Run started \d{4}-\d\d-\d\dT[\d:]+Z with QuantCheck \S+\. This line is not part of the checked block\.$"
POINTER = b"version https://git-lfs.github.com/spec/v1\noid sha256:" + b"a" * 64 + b"\nsize 986048768\n"
VERSION = "version: 0.0.0 (build 0, commit fake)"
PRIVATE = "private-folder-name"


def real(name):
    """The answers of a real run with version 2 of the pack, as a model for the stand-in server."""
    rows = test_signs.real("v2/" + name)
    return lambda task, answer: (rows[task["id"]]["answer"], rows[task["id"]]["finish_reason"])


class ReasonTests(unittest.TestCase):
    def test_every_code_of_the_text_screen_has_a_meaning(self):
        source = (ROOT / "harness/text_screen.py").read_text(encoding="utf-8")
        found = set(re.findall(r'(?:Invalid|require|refuse)\([^\n]*?"([a-z0-9_]+)"\)?$', source, flags=re.M))
        self.assertGreater(len(found), 20)
        self.assertLessEqual({code for code in found if "_" in code} - {"max_tokens"}, set(reasons.CODES))
        for code in reasons.CODES:
            self.assertIn(code, source)
            text = reasons.explain(code)
            self.assertEqual(reasons.code_in(text), code)
            self.assertRegex(text, r"^[a-z].+\. [A-Z].+\. Code of the text screen: \w+\.$")
        self.assertEqual(reasons.code_in(reasons.explain("new_code")), "new_code")

    def test_every_rule_has_a_meaning(self):
        self.assertEqual(set(reasons.RULES), set(doctor.load(ROOT, "text_checks").FAILURE_CODES))

    def test_the_guide_has_the_codes_and_what_they_mean(self):
        guide = (ROOT / "docs/quick-reference.md").read_text(encoding="utf-8")
        rows = re.findall(r"(?m)^\| `(\w+)` \| ", guide.split("## If there is no result")[1].split("\n## ")[0])
        self.assertLessEqual({"check_inputs_or_output", "server_failure", "missing_chat_template"}, set(rows))
        self.assertLessEqual(set(rows), set(reasons.CODES))


@unittest.skipIf(os.name == "nt", "the stand-in for llama-server is a script with a #! line")
class FileTests(QuickCase):
    def setUp(self):
        super().setUp()
        os.makedirs(PRIVATE)
        self.program(llama.FAKE_SERVER)
        answers = {name: {task["prompt"]: list(maker(task, answer)) for task, answer in known_tasks().values()}
                   for name, maker in (("f16.gguf", good), ("q2.gguf", all_but("small-sum")))}
        Path("bin/map.json").write_text(json.dumps({"template": llama.TEMPLATE, "answers": answers}), encoding="utf-8")
        for name, kind in (("f16.gguf", 1), ("q2.gguf", 10)):
            llama.write_gguf(PRIVATE + "/" + name, llama.model_kv(kind), llama.model_tensors(kind))
        self.good = Path(PRIVATE, "f16.gguf").read_bytes()

    def program(self, text):
        os.makedirs("bin", exist_ok=True)
        # The stand-in takes no --version, so that one is answered here.
        head = "import sys\nif sys.argv[1:] == ['--version']:\n    sys.exit(print(%r, file=sys.stderr))\n" % (VERSION + "\nbuilt with test")
        Path("bin/llama-server").write_text("#!%s\n%s%s" % (sys.executable, head, text), encoding="utf-8")
        os.chmod("bin/llama-server", 0o755)

    def ask(self, name, *more, command="quick"):
        path = PRIVATE + "/" + name
        first = ("--gguf", path) if command == "quick" else ("--target", "one=" + path)
        return self.call(*first, "--llama-bin", "bin", "--junit", "r.xml", "--json", "r.json", *more, command=command)

    def put(self, name, data):
        Path(PRIVATE, name).write_bytes(data)

    def check(self, name, words, code=2, reason_code=None):
        """quick gives the same reason on the screen and in both result files, and no folder name."""
        for path in ("r.xml", "r.json"):
            if os.path.exists(path):
                os.unlink(path)
        got, out, err = self.ask(name)
        self.assertEqual((got, out), (code, ""), err)
        self.assertNotIn("quantcheck text --help", err)
        target = json.loads(Path("r.json").read_text(encoding="utf-8"))["targets"][0]
        self.assertEqual(target["reason_code"], reason_code)
        saved = Path("r.xml").read_text(encoding="utf-8")
        for text in (err, target["reason"], ET.fromstring(saved).find(".//error").get("message")):
            self.assertIn(words, text)
        if reason_code:
            self.assertIn('name="quantcheck.reason_code" value="%s"' % reason_code, saved)
        self.assertNotIn(PRIVATE, err + saved + json.dumps(target))
        return err

    def test_files_that_cannot_be_a_model(self):
        self.put("empty.gguf", b"")
        self.put("lfs.gguf", POINTER)
        self.put("text.gguf", b"<html>Not found</html>")
        self.put("cut.gguf", self.good[:200])
        self.put("four.gguf", b"GGUF")
        self.put("old.gguf", b"GGUF" + struct.pack("<I", 1) + self.good[8:])
        os.mkdir(PRIVATE + "/folder.gguf")
        os.symlink("nowhere", PRIVATE + "/link.gguf")
        for name, words in (
                ("none.gguf", "the GGUF file is not found: none.gguf"), ("empty.gguf", "empty.gguf is empty (0 bytes)"),
                ("lfs.gguf", "lfs.gguf is a Git LFS pointer"), ("lfs.gguf", "git lfs pull"),
                ("text.gguf", "does not start with the bytes GGUF"), ("cut.gguf", "ends inside its own header (200 bytes)"),
                ("four.gguf", "ends inside its own header (4 bytes)"),
                ("old.gguf", "GGUF version number 1. This does not show that the file is damaged"),
                ("folder.gguf", "folder.gguf is a folder"), ("link.gguf", "link.gguf is a link to a file that does not exist")):
            with self.subTest(name):
                self.check(name, words)

    def test_other_versions_of_the_format_are_not_called_broken(self):
        for order, number in (("<", 9), (">", 3)):
            self.put("f16.gguf", b"GGUF" + struct.pack(order + "I", number) + self.good[8:])
            said = reasons.file_problem(ROOT, PRIVATE + "/f16.gguf")
            self.assertTrue(said is None or "This does not show that the file is damaged" in said, said)
            self.assertIsNone(re.search("broken|not complete|Download", said or ""))
            self.assertIsNone(reasons.missing_bytes(ROOT, PRIVATE + "/f16.gguf"))

    def test_a_failed_load_of_an_unknown_version_is_not_called_incomplete(self):
        self.program("sys.exit(1)\n")
        self.put("f16.gguf", b"GGUF" + struct.pack("<I", 4) + self.good[8:])
        err = self.check("f16.gguf", "Start llama-server -m FILE by hand and read its last lines", 3, "server_failure")
        self.assertIsNone(re.search("not complete|Download", err))
        self.assertIsNotNone(reasons.missing_bytes(ROOT, PRIVATE + "/q2.gguf"))  # version 3, also without its weights

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can read every file")
    def test_a_file_that_may_not_be_read(self):
        self.put("shut.gguf", self.good)
        os.chmod(PRIVATE + "/shut.gguf", 0)
        self.check("shut.gguf", "shut.gguf cannot be read (Permission denied)")

    def test_a_large_file_with_holes_is_read_quickly(self):
        self.put("holes.gguf", self.good)
        os.truncate(PRIVATE + "/holes.gguf", 1 << 36)
        self.assertIsNone(reasons.file_problem(ROOT, PRIVATE + "/holes.gguf"))
        self.assertIsNone(reasons.missing_bytes(ROOT, PRIVATE + "/holes.gguf"))

    def test_a_program_that_ends_while_it_loads(self):
        self.program("sys.exit(1)\n")
        err = self.check("f16.gguf", "f16.gguf has %d bytes, and the tensors that its header lists need at least" % len(self.good),
                         3, "server_failure")
        self.assertIn("starting llama-server with f16.gguf and asking 22 tasks. Nothing more is printed until all are done", err)
        self.put("whole.gguf", self.good + bytes(1 << 16))
        err = self.check("whole.gguf", "Start llama-server -m FILE by hand and read its last lines", 3, "server_failure")
        self.assertNotIn("not complete", err)
        self.assertNotIn("broken", err)

    def test_a_file_without_a_chat_template(self):
        llama.write_gguf(PRIVATE + "/base.gguf", llama.model_kv(1, template=None), llama.model_tensors(1))
        err = self.check("base.gguf", "no chat template, which can be normal for a base model", 2, "missing_chat_template")
        self.assertIn("use --base-url", err)

    def test_the_same_reasons_in_a_sweep(self):
        self.put("lfs.gguf", POINTER)
        llama.write_gguf(PRIVATE + "/base.gguf", llama.model_kv(1, template=None), llama.model_tensors(1))
        targets = [x for name in ("f16", "lfs", "base") for x in ("--target", "%s=%s/%s.gguf" % (name, PRIVATE, name))]
        run = (*targets, "--llama-bin", "bin", "--out-dir", "o", "--junit", "r.xml", "--json", "r.json")
        code, out, err = self.call(*run, command="sweep")
        self.assertEqual(code, 4, err)
        for text in (out, Path("o/table.md").read_text(encoding="utf-8"), Path("r.xml").read_text(encoding="utf-8")):
            self.assertIn("lfs.gguf is a Git LFS pointer", text)
            self.assertIn("which can be normal for a base model", text)
            self.assertNotIn(PRIVATE, text)
        self.assertIn("Correct the target as the reason above says, and give it another LABEL= or a new --out-dir", out)
        self.assertIn("The same command again does not help for base.", out)
        self.assertIn("For lfs, first remove the cause that the reason above names. Then the same command goes on.", out)
        self.assertNotIn("Run the same command again to go on", out)
        self.assertEqual(self.call("--check", "o", command="sweep")[0], 0)
        self.put("lfs.gguf", self.good)  # the advice for this target is true
        code, out, err = self.call(*run, command="sweep")
        self.assertEqual(code, 4)
        self.assertIn("f16: skipped", err)
        self.assertRegex(out, r"(?m)^\| lfs \| lfs\.gguf .* 0 of 22")
        self.assertIn("No full result for: base.", out)

    def test_a_program_that_fails_in_a_sweep(self):
        self.program("sys.exit(1)\n")
        code, out, _ = self.ask("f16.gguf", "--out-dir", "o", command="sweep")
        self.assertEqual(code, 4)
        self.assertIn("So the file is not complete.", out)
        self.assertIn("For one, first remove the cause", out)
        self.assertNotIn("Run the same command again", out)

    def test_the_run_file_and_the_first_line(self):
        code, out, err = self.ask("f16.gguf", "--out-dir", "o")
        self.assertEqual(code, 0, err)
        self.assertRegex(out.splitlines()[0], FIRST % ("Model file", r"f16\.gguf"))
        run = json.loads(Path("o/run.json").read_text(encoding="utf-8"))
        self.assertEqual(run["requested"]["model_file"], "f16.gguf")
        self.assertEqual(run["record_sha256"], card.sha256(Path("o/record.private.json").read_bytes()))
        self.assertEqual(run["environment"], {
            "python": platform.python_version(), "system": platform.system(), "release": platform.release(),
            "machine": platform.machine(), "llama_server": {"version_reported": VERSION, "note": "said by the program, not verified"}})
        data = json.loads(Path("r.json").read_text(encoding="utf-8"))
        self.assertEqual((data["started_utc"], data["finished_utc"]), (run["started_utc"], run["finished_utc"]))
        self.assertLessEqual(run["started_utc"], run["finished_utc"])
        for path in [*Path("o").iterdir(), Path("r.json"), Path("r.xml")]:
            self.assertNotIn(PRIVATE, path.read_text(encoding="utf-8"))
        self.assertNotIn(PRIVATE, out + err)

    def test_a_version_line_that_is_left_out(self):
        for body, why in (("raise SystemExit(3)", "exit code 3"), ("pass", "printed nothing"), ("print('/home/me/llama 1')", "a folder"),
                          ("print(__import__('platform').node() + ' 1')", "name of this machine"),
                          ("import time; time.sleep(9)", "no answer within")):
            Path("bin/llama-server").write_text("#!%s\n%s\n" % (sys.executable, body), encoding="utf-8")
            with self.subTest(why), mock.patch.object(outcome, "VERSION_WAIT", 1 if "sleep" in body else 10):
                found = outcome.llama_version(str(Path("bin/llama-server").resolve()))
                self.assertIsNone(found["version_reported"])
                self.assertIn(why, found["left_out"])
        self.assertIn("not found", outcome.llama_version(None)["left_out"])

    def test_the_facts_of_a_sweep(self):
        self.assertEqual(self.ask("f16.gguf", "--out-dir", "o", command="sweep")[0], 0)
        index = json.loads(Path("o/index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["environment"]["llama_server"]["version_reported"], VERSION)
        self.assertEqual(index["environment"], index["runs"][0]["environment"])
        self.assertRegex(Path("o/cards/one.md").read_text(encoding="ascii").splitlines()[0], FIRST % ("Model file", r"f16\.gguf"))
        self.assertNotIn(platform.node() or "no name", json.dumps(index))


class OldFolderTests(QuickCase):
    def test_a_sweep_from_before_these_facts_is_still_equal(self):
        server = self.serve({"m": all_but("small-sum")})
        run = ("--target", "a=%s m" % server.url, "--min-passed", 1, "--out-dir", "o")
        self.assertEqual(self.call(*run, command="sweep")[0], 0)
        path = Path("o/index.json")
        index = json.loads(path.read_text(encoding="utf-8"))
        for part in (index, *index["runs"]):
            del part["environment"]
        for name, old in (("cards/a.md", Path("o/cards/a.md").read_text().split("\n\n", 1)[1]),
                          ("table.md", re.sub(r"Failed tasks:\n\n(- .*\n)+\n", "", Path("o/table.md").read_text()))):
            Path("o", name).write_bytes(old.encode())
            index["files"][name] = card.sha256(old.encode())
        path.write_text(json.dumps(index, indent=2) + "\n", encoding="ascii")
        code, out, err = self.call("--check", "o", command="sweep")
        self.assertEqual((code, out[:6]), (0, "equal:"), out + err)
        self.assertEqual(self.call(*run, command="sweep")[0], 0)  # and it can go on
        self.assertEqual(self.call("--check", "o", command="sweep")[0], 0)
        self.assertIn("- a failed: small-sum.", Path("o/table.md").read_text())

    def test_a_changed_first_line_is_named_by_the_sweep_and_not_by_the_card(self):
        server = self.serve({"m": good})
        self.assertEqual(self.call("--target", "a=%s m" % server.url, "--out-dir", "o", command="sweep")[0], 0)
        path = Path("o/cards/a.md")
        path.write_text(path.read_text().replace("Model asked for: m.", "Model asked for: other."))
        check = ("--check", path, "--tasks", "builtin:smoke", "o/records/a.private.json")
        self.assertEqual(self.call(*check, command="card")[0], 0)
        self.assertIn("text outside the card", self.call("--check", "o", command="sweep")[1])
        path.write_text(path.read_text().replace("22 of 22 tasks passed", "21 of 22 tasks passed"))
        self.assertEqual(self.call(*check, command="card")[0], 1)


class ArgumentTests(QuickCase):
    def test_an_argument_without_an_option(self):
        for value, words in (("some/%s/x.gguf" % PRIVATE, "x.gguf has no option in front of it. To check a model file, write --gguf FILE"),
                             ("hf:o/r/x.gguf", "hf:o/r/x.gguf has no option in front of it. To check a model file, write --gguf FILE"),
                             ("llama3", "llama3 has no option in front of it. Write --model NAME for a model on a server, or --gguf FILE")):
            code, out, err = self.call(value)
            self.assertEqual((code, out), (2, ""))
            self.assertIn(words, err)
            self.assertNotIn(PRIVATE, err)
        for key in (KEY, "sk-abc", "hf_abcdef", "A1b2" * 8):  # call() looks for KEY
            self.assertIn("can be a key", self.call(key)[2])
        self.assertIn("unknown arguments --nope", self.call("--nope")[2])

    def test_the_rules_of_a_task_file(self):
        server = self.serve({"m": good})
        Path("bad.jsonl").write_text('{"id":"route","prompt":"x","check":{"exact":"B"}}\n', encoding="utf-8")
        err = self.call("--base-url", server.url, "--model", "m", "--tasks", "bad.jsonl")[2]
        self.assertIn("unexpected task fields. Allowed fields: id, prompt, system, tag, checks.", err)
        self.assertIn("examples/text/CONTRACT.md", err)

    def test_the_rule_names_are_explained(self):
        server = self.serve({"m": all_but("small-sum")})
        ask = ("--base-url", server.url, "--model", "m")
        out = self.call(*ask)[1]
        self.assertIn("\n\nTo see the prompts and the answers, add --show-answers and a new --out-dir. contains: a needed text is missing.", out)
        self.assertNotIn("To see the prompts", self.call(*ask, "--show-answers", "--out-dir", "b")[1])
        server.models["m"] = good
        self.assertNotIn("To see the prompts", self.call(*ask, "--out-dir", "c")[1])


class StoppedRunTests(QuickCase):
    def setUp(self):
        super().setUp()
        self.count = 0
        self.server = self.serve({"m": self.sixth})

    def sixth(self, task, answer):
        self.count += 1
        return ("x", "content_filter") if self.count == 6 else (answer, "stop")

    def ask(self, *more, folder="o"):
        return self.call("--base-url", self.server.url, "--model", "m", "--junit", "r.xml", "--json", "r.json",
                         *(("--out-dir", folder) if folder else ()), *more)

    def test_the_same_command_goes_on_and_replaces_its_own_files(self):
        code, _, err = self.ask()
        self.assertEqual(code, 2)
        for text in (err, Path("r.xml").read_text(encoding="utf-8"), Path("r.json").read_text(encoding="utf-8")):
            self.assertIn("The same command goes on from the saved answers, but the same reply can come back.", text)
        self.assertTrue(Path("o/result_files.json").is_file())
        code, out, err = self.ask()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.count, 23)  # five answers were kept
        self.assertEqual(json.loads(Path("r.json").read_text(encoding="utf-8"))["exit_code"], 0)
        self.assertEqual(sorted(os.listdir("o")), ["answers.jsonl", "answers.jsonl.run.json", "card.md", "record.private.json"])
        self.assertIn("the target already exists", self.ask()[2])

    def test_a_file_that_the_run_did_not_write_stays(self):
        self.ask()
        Path("r.xml").write_text("mine", encoding="utf-8")
        for folder in ("o", "other", None):
            self.assertIn("--junit: the target already exists", self.ask(folder=folder)[2])
            self.assertEqual(Path("r.xml").read_text(encoding="utf-8"), "mine")
        self.assertEqual(self.count, 6)

    def test_a_result_file_of_another_folder_stays(self):
        self.ask()
        before = Path("r.json").read_bytes()
        self.assertEqual(self.ask(folder="other")[0], 2)
        self.assertEqual(Path("r.json").read_bytes(), before)

    def test_the_advice_without_a_folder_is_a_command_that_works(self):
        err = self.ask(folder=None)[2]
        folder = re.search(r"The same command with --out-dir (\S+) goes on from the saved answers", err).group(1)
        self.assertNotIn("Run the same command again", err + Path("r.xml").read_text(encoding="utf-8"))
        self.assertIn("--out-dir " + folder, Path("r.xml").read_text(encoding="utf-8"))
        self.assertEqual(self.ask(folder=folder)[0], 0)

    def test_no_advice_to_go_on_where_it_cannot_help(self):
        self.server.models["m"] = lambda task, answer: ({"content": None}, "length")
        err = self.ask()[2]
        self.assertNotIn("Run the same command", err)

    def test_a_damaged_list_of_files_replaces_nothing(self):
        self.ask()
        Path("o/result_files.json").write_text('{"schema": "x"}', encoding="utf-8")
        self.assertIn("was not written by this version of quantcheck", self.ask()[2])


class RefusedTests(QuickCase):
    """A server that answers five tasks and then something else. The advice must fit the reason, in every place."""
    REPEAT = "Run the same command again"
    # Status, body, words of quick or None, words in the last line of a sweep.
    CASES = ((400, None, "Remove this cause first. Then the same command goes on from the saved answers.", "For a, first remove"),
             (401, None, "Remove this cause first. Then the same command goes on from the saved answers.", "For a, first remove"),
             (404, None, None, "does not help for a. Correct the target"),
             (400, {"error": "seed is not allowed"}, None, "does not help for a. Follow the reason above, with a new --out-dir."))

    def after_five(self, status, body):
        server = self.serve({"m": good})
        answer, count = server.answer, []

        def refuse(request, sent):
            if sent is not None:
                count.append(1)
            return request.reply(status, body) if sent is not None and len(count) > 5 else answer(request, sent)
        server.answer = refuse
        return server

    def quick(self, server, folder, *more):
        name = folder or "none"
        code, out, err = self.call("--base-url", server.url, "--model", "m", "--junit", name + ".xml", "--json", name + ".json",
                                   *(("--out-dir", folder) if folder else ()), *more)
        self.assertEqual((code, out), (2, ""), err)
        error = ET.parse(name + ".xml").getroot().find(".//error").get("message")
        self.assertEqual(json.loads(Path(name + ".json").read_text(encoding="utf-8"))["targets"][0]["reason"], error)
        self.assertIn("5 of 22 answers are saved in the .partial file.", error)
        return err, error

    def test_quick(self):
        for number, (status, body, words, _) in enumerate(self.CASES):
            with self.subTest(status=status, body=body):
                for text in self.quick(self.after_five(status, body), "q%d" % number):
                    self.assertIn("HTTP %d" % status, text)
                    self.assertNotIn(self.REPEAT, text)
                    self.assertEqual(text.count("same command"), 1 if words else 0, text)
                    self.assertIn(words or "", text)

    def test_quick_goes_on_once_the_cause_is_gone(self):
        server = self.after_five(400, None)
        folder = re.search(r"Then the same command with --out-dir (\S+) goes on", self.quick(server, None)[1]).group(1)
        fixed = self.serve({"m": good})
        server.answer = fixed.answer
        code, _, err = self.call("--base-url", server.url, "--model", "m", "--junit", "none.xml", "--json", "none.json",
                                 "--out-dir", folder)
        self.assertEqual((code, len(fixed.bodies)), (0, 17), err)

    def test_sweep(self):
        for number, (status, body, _, words) in enumerate(self.CASES):
            with self.subTest(status=status, body=body):
                name = "s%d" % number
                code, out, err = self.call("--target", "a=%s m" % self.after_five(status, body).url, "--out-dir", name,
                                           "--junit", name + ".xml", command="sweep")
                self.assertEqual(code, 4, err)
                self.assertIn("5 of 22 answers are saved in the .partial file.", out)
                self.assertIn(words, out.splitlines()[-1])
                for text in (out, err, Path(name + ".xml").read_text(encoding="utf-8"),
                             Path(name, "table.md").read_text(encoding="utf-8")):
                    self.assertNotIn(self.REPEAT, text)

    def test_a_repeat_is_named_where_it_alone_can_help(self):
        server = self.after_five(500, None)
        for text in self.quick(server, "q"):
            self.assertEqual(text.count(self.REPEAT + " to continue."), 1, text)
        out = self.call("--target", "a=%s m" % self.after_five(500, None).url, "--out-dir", "s", command="sweep")[1]
        self.assertIn(self.REPEAT + " to go on.", out.splitlines()[-1])

    def test_a_full_disk_is_a_cause(self):
        append, count = endpoint.Run.append, []

        def full(run, line):
            count.append(1)
            if len(count) % 6 == 0:
                raise OSError(28, "No space left on device")
            append(run, line)
        with mock.patch.object(endpoint.Run, "append", full):
            for text in self.quick(self.serve({"m": good}), "q"):
                self.assertIn("(No space left on device)", text)
                self.assertIn("Remove this cause first.", text)
                self.assertNotIn(self.REPEAT, text)
            out = self.call("--target", "a=%s m" % self.serve({"m": good}).url, "--out-dir", "s", command="sweep")[1]
        self.assertIn("For a, first remove the cause", out.splitlines()[-1])

    def test_endpoint_itself_says_what_it_said(self):
        Path("t.jsonl").write_bytes((ROOT / "src/llm_quantcheck/task_packs/smoke.jsonl").read_bytes())
        for number, status in enumerate((400, 401, 404)):
            code, _, err = self.call("--tasks", "t.jsonl", "--url", self.after_five(status, None).url, "--model", "m",
                                     "--save-answers", "a%d.jsonl" % number, command="endpoint")
            self.assertEqual(code, 2)
            self.assertIn("5 of 22 answers are saved in the .partial file. Run the same command again to continue.\n", err)


class ClosingTests(QuickCase):
    """Each reason for "no full result" in a sweep and what the last line says about it."""

    def last(self, *targets, more=(), folder="o"):
        run = [x for target in targets for x in ("--target", target)]
        code, out, err = self.call(*run, "--out-dir", folder, *more, command="sweep")
        self.assertEqual(code, 4, err)
        return out, out.splitlines()[-1]

    def test_a_model_that_is_not_listed(self):
        server = self.serve({"m:a": good, "m:b": good})
        out, last = self.last("one=%s nope" % server.url)
        self.assertIn("the server does not list this model. It reports: m:a, m:b", out)
        self.assertIn("The same command again does not help for one. Correct the target", last)
        self.assertNotIn("Run the same command again", last)

    def test_reasons_that_the_same_command_can_help(self):
        server = self.serve({"m": lambda task, answer: ("x", "content_filter")})
        self.assertIn("Run the same command again to go on.", self.last("one=%s m" % server.url)[1])
        self.assertIn("Run the same command again to go on.", self.last("one=http://127.0.0.1:9/v1 m", folder="p")[1])

    def test_a_refused_key_and_a_refused_request(self):
        locked = self.serve({"m": good}, key="another key of 20 chars")
        out, last = self.last("one=%s m" % locked.url)
        self.assertIn("For one, first remove the cause", last)
        self.assertIn("write key-env=NAME at the end of the target", out)
        self.assertNotIn("--key-env", out)
        refuses = self.serve({"m": None})
        self.assertIn("For one, first remove the cause", self.last("one=%s m" % refuses.url, folder="p")[1])

    def test_a_target_that_waits_for_its_baseline(self):
        server = self.serve({"m": good})
        out, last = self.last("base=%s nope" % server.url, "one=%s m" % server.url, more=("--baseline", "base"))
        self.assertIn("does not help for base. Correct the target", last)
        self.assertIn("one can be compared once the baseline has a result.", last)
        self.assertNotIn("Run the same command again", last)


class LimitTests(QuickCase):
    def setUp(self):
        super().setUp()
        self.server = self.serve({"q4": real("gguf-1.5b-q4_k_m"), "q3": real("gguf-1.5b-q3_k_m"),
                                  "q2": real("gguf-1.5b-q2_k"),
                                  "two": all_but("small-sum", "copy-code")})
        self.run_all = [x for name in ("q4", "q3", "q2", "two") for x in ("--target", "%s=%s %s" % (name, self.server.url, name))]
        self.run_all += ["--baseline", "q4", "--out-dir", "o"]

    def results(self, *more, code):
        got, out, err = self.call(*self.run_all, *more, command="sweep")
        self.assertEqual(got, code, err)
        rows = [json.loads(line) for line in Path("o/table.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(self.call("--check", "o", command="sweep")[0], 0)
        return out, {row["label"]: (row["newly_failed"], row["result"]) for row in rows}

    def test_the_allowed_number(self):
        out, found = self.results("--json", "r.json", code=1)
        self.assertEqual(found, {"q4": (None, "measured"), "q3": (1, "flagged"), "q2": (1, "flagged"), "two": (2, "flagged")})
        self.assertIn("- q3 failed: last-word. Newly failed: last-word.\n- q2 failed: birds-left. Newly failed: birds-left.\n", out)
        self.assertIn("Newly failed: last-word.", Path("o/table.md").read_text(encoding="utf-8"))
        plain = Path("o/table.jsonl").read_bytes()
        self.assertEqual(json.loads(Path("r.json").read_text())["limits"]["max_newly_failed"], 0)
        self.results("--max-newly-failed", 0, code=1)
        self.assertEqual(Path("o/table.jsonl").read_bytes(), plain)
        out, found = self.results("--max-newly-failed", 1, code=1)
        self.assertEqual((found["q3"], found["q2"], found["two"]), ((1, "within_limits"), (1, "within_limits"), (2, "flagged")))
        self.assertIn("at most 1 task may fail that passed in the baseline q4", out)
        self.assertEqual(self.results("--max-newly-failed", 2, code=0)[1]["two"], (2, "within_limits"))

    def test_a_changed_limit_in_the_index_is_named(self):
        self.results("--max-newly-failed", 1, code=1)
        path = Path("o/index.json")
        before = json.loads(path.read_text(encoding="utf-8"))
        for value in (0, 22, True, "1"):
            before["options"]["max_newly_failed"] = value
            path.write_text(json.dumps(before), encoding="utf-8")
            code, out, _ = self.call("--check", "o", command="sweep")
            self.assertEqual((code, "max_newly_failed" in out), (1, True), out)

    def test_quick(self):
        ask = ("--base-url", self.server.url, "--model")
        self.assertEqual(self.call(*ask, "q4", "--out-dir", "a")[0], 0)
        with_base = ("--baseline", "a/record.private.json")
        self.assertEqual(self.call(*ask, "q3", *with_base, "--out-dir", "b")[0], 1)
        code, out, err = self.call(*ask, "q3", *with_base, "--max-newly-failed", 1, "--out-dir", "c", "--json", "r.json")
        self.assertEqual(code, 0, err)
        self.assertIn("at most 1 task may fail that passed in the baseline", out)
        self.assertEqual(json.loads(Path("r.json").read_text())["limits"]["max_newly_failed"], 1)
        line = next(x for x in out.splitlines() if x.startswith("Check the card: ")).split(": ", 1)[1]
        self.assertEqual(self.call(*line.split()[2:], command="card")[0], 0)
        self.assertEqual(self.call(*ask, "two", *with_base, "--max-newly-failed", 1, "--out-dir", "d")[0], 1)
        self.assertIn("needs --baseline", self.call(*ask, "q3", "--max-newly-failed", 1)[2])
        self.assertIn("must be from 0 to 21", self.call(*ask, "q3", *with_base, "--max-newly-failed", 22)[2])
        self.assertIn("--max-newly-failed needs a whole number", self.call(*ask, "q3", "--max-newly-failed", "-1")[2])

    def test_an_own_task_has_a_number(self):
        prompts = [json.loads(line) for line in Path(outcome.packs.path("smoke")).read_text(encoding="utf-8").splitlines()]
        prompts = [dict(task, id="private-%d" % n) for n, task in enumerate(prompts)]
        Path("own.jsonl").write_text("".join(json.dumps(task) + "\n" for task in prompts), encoding="utf-8")
        out = self.call("--target", "a=%s q3" % self.server.url, "--tasks", "own.jsonl", "--out-dir", "p", command="sweep")[1]
        self.assertRegex(out, r"- a failed: task_\d{3}\.")
        self.assertNotIn("private-", out)


class DoctorTests(QuickCase):
    def test_a_running_server_is_named(self):
        with mock.patch.dict(os.environ, {"OLLAMA_HOST": "example.com"}), \
                mock.patch.object(doctor, "check_evalplus", return_value={"imports": False, "version": None, "commands": False, "detail": "ModuleNotFoundError"}):
            before = {row["name"]: row for row in doctor.report(ROOT, False, "nothing")["commands"]}
            self.assertFalse(before["quick"]["ready"] or before["sweep"]["ready"])
            server = self.serve({"m": good})
            self.ports(server)
            data = doctor.report(ROOT, False, "nothing")
        rows = {row["name"]: row for row in data["commands"]}
        self.assertTrue(rows["quick"]["ready"] and rows["sweep"]["ready"])
        text = doctor.render(data)
        self.assertIn(server.url, text)
        self.assertIn("quantcheck quick --list", text)
        self.assertEqual({path for _, path, _ in server.server.seen}, {"/v1/models"})

    def test_every_sub_command_is_in_the_groups(self):
        usage = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, %r); from llm_quantcheck.cli import main; "
                                "sys.exit(main(['--help']))" % str(ROOT / "src")], stdout=subprocess.PIPE, check=True).stdout.decode()
        names = {name for _, group in cli.GROUPS for name in group}
        for page in ("docs/pypi.md", "docs/cli.md"):
            for name in re.findall(r"`quantcheck ([a-z][a-z-]*)", (ROOT / page).read_text(encoding="utf-8")):
                if name != "verify-run":
                    self.assertIn(name, {n.split()[0] for n in names}, page)
        self.assertLessEqual(set(cli.COMMANDS) | set(cli.SUMMARIES), names)
        self.assertTrue(all(name in usage for name in names))

    def test_the_demo_names_quick(self):
        for args, stream in ((["demo"], "stdout"), (["demo", "text"], "stderr")):
            with mock.patch.object(sys, "stdout", new=io.StringIO()) as out, mock.patch.object(sys, "stderr", new=io.StringIO()) as err:
                self.assertEqual(cli.main(args), 0)
            self.assertIn("quantcheck quick --list", {"stdout": out, "stderr": err}[stream].getvalue().splitlines()[-1])


class GuideTests(unittest.TestCase):
    def read(self, name):
        return (ROOT / name).read_text(encoding="utf-8")

    def test_the_identifiers_of_the_citation(self):
        page, source, readme = self.read("docs/pypi.md"), self.read("CITATION.cff"), self.read("README.md")
        for text in ("10.5281/zenodo.24211655", "2609.05881", "10.48550/arXiv.2609.05881"):
            for place in (page, source, readme):
                self.assertIn(text, place)
        self.assertIn("(pypi.md#cite)", self.read("docs/sweep-reference.md"))

    def test_the_licence_of_the_packs(self):
        listed = self.read("LICENSE-DATA")
        self.assertNotIn("task_packs", listed)
        for name in ("docs/packs-reference.md", "docs/pypi.md"):
            self.assertIn("not in the list of `LICENSE-DATA`", self.read(name))

    def test_the_ci_guide(self):
        page = self.read("docs/ci.md")
        self.assertIn("**Neither example was run on its system.** We took the keys from the documentation of [GitLab]", page)
        options = {o for m in (sweep, quick) for a in m.build_parser()._actions for o in a.option_strings}
        self.assertLessEqual(set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", page)), options)
        removed = re.search(r"rm -rf (.+)", page).group(1).split()
        self.assertLessEqual(set(re.findall(r"--(?:out-dir|junit|json) (\S+)", page)), set(removed))
        for name in ("docs/action.md", "docs/cli-reference.md"):
            self.assertIn("(ci.md)", self.read(name))

    def test_every_link_between_the_guides_has_a_target(self):
        def anchors(name):
            heads = re.findall(r"(?m)^#+ (.+)$", re.sub(r"(?s)```.*?```", "", self.read(name)))
            return {re.sub(r"[^\w\- ]", "", head.lower()).replace(" ", "-") for head in heads}
        for path in sorted((ROOT / "docs").glob("*.md")):
            for name, anchor in re.findall(r"\]\(([a-z-]+\.md)?#([\w-]+)\)", path.read_text(encoding="utf-8")):
                self.assertIn(anchor, anchors("docs/" + (name or path.name)), path.name)

    def test_no_dashes_and_no_carriage_returns(self):
        for path in [*(ROOT / "docs").glob("*.md"), *(ROOT / "src/llm_quantcheck").glob("*.py"), Path(__file__)]:
            text = path.read_bytes().decode("utf-8")
            self.assertNotRegex(text, "[%s%s\r]" % (chr(0x2013), chr(0x2014)), path)


if __name__ == "__main__":
    unittest.main()
