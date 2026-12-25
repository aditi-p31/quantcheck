"""The short result of quick, sweep and demo, and the short guides. The long result is read by the other tests."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import socket
import sys
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]
from llm_quantcheck import cli, demo, outcome, packs, quick, reasons, short  # noqa: E402
from pack_server import DEMO, all_but, broken, good  # noqa: E402
from test_quick import QuickCase  # noqa: E402

REAL = HERE / "fixtures/real_answers/v2"
GUIDES = ("quick", "sweep", "card", "packs", "action", "ci")
RECORD = "record.private.json"


def real(name):
    """A stand-in that repeats the saved answers of a real model."""
    rows = [json.loads(line) for line in (REAL / (name + ".jsonl")).read_text(encoding="utf-8").split("\n") if line]
    known = {row["id"]: (row["answer"], row["finish_reason"]) for row in rows}
    return lambda task, answer: known[task["id"]]


def without_time(text):
    return re.sub(r"\d{8}T\d{6}Z", "TIME", text)


class ShortCase(QuickCase):
    details = False

    def ask(self, model, *more, code=0):
        server = self.serve({"m": model})
        got, out, err = self.call("--base-url", server.url, "--model", "m", *more)
        self.assertEqual(got, code, out + err)
        return out

    def is_short(self, out, most):
        lines = out.splitlines()
        self.assertLessEqual(len(lines), most, out)
        for line in lines[1:]:  # a path or a command can be longer
            if not line.startswith(("All answers: ", "  quantcheck ", "Folder: ", "Exit ")):
                self.assertLessEqual(len(line), 80, line)
        for words in ("| ---", "SHA-256", "max_words", "excludes", "contains:", "truncated", "within_limits", "**", "gate"):
            self.assertNotIn(words, out)


class QuickScreenTests(ShortCase):
    def test_the_length_for_every_saved_run(self):
        for path in sorted(REAL.glob("*.jsonl")):
            with self.subTest(name=path.stem):
                count = sum(1 for line in path.read_text(encoding="utf-8").split("\n") if line)
                server = self.serve({"m": real(path.stem)})
                code, out, _ = self.call("--base-url", server.url, "--model", "m", "--out-dir", path.stem, "--json", path.stem + ".json")
                target, = json.loads(Path(path.stem + ".json").read_text(encoding="utf-8"))["targets"]
                self.assertTrue(out.startswith("m: %d of %d easy tasks passed. %s, at least 17 must pass.\n" % (
                    target["passed"], count, "FLAGGED" if code else "OK")), out)
                self.is_short(out, 8 if target["passed"] == count else 20)
        self.is_short(self.ask(broken, "--out-dir", "broken", code=1), 20)

    def test_a_pass_says_what_it_does_not_show_and_the_next_command_works(self):
        server = self.serve({"m": good, "other": all_but("small-sum")})
        code, out, _ = self.call("--base-url", server.url, "--model", "m", "--out-dir", "a b")
        self.assertEqual(code, 0)
        self.assertIn("\nThese are easy tasks. Passing them does not mean that the model is good.\n", out)
        command = shlex.split(out.splitlines()[-1].replace("OTHER-MODEL", "other"))
        self.assertEqual(command[:2], ["quantcheck", "quick"])
        code, out, _ = self.call(*command[2:], "--out-dir", "next")
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines()[0], "other: 21 of 22 easy tasks passed, 22 in the baseline. FLAGGED, 1 task that passed there "
                                              "fails now.")

    def test_rows_show_different_problems_and_one_answer_only_three_times(self):
        out = self.ask(real("bytes-4k-random"), code=1)
        self.assertEqual(len(re.findall(r"(?m)^  .+  8{15}\.\.\.  wrong answer$", out)), 3)
        self.assertIn("\n  and 19 more\n", out)
        out = self.ask(broken, "--out-dir", "b", code=1)
        for words in ("empty", "cut off", "unwanted text"):
            self.assertRegex(out, r"(?m)^  \S.*  %s$" % words)
        self.assertIn("6 answers repeat one short piece of text. 4 have no text. 6 contain chat format\nmarkers", out)

    def test_new_failures_come_first(self):
        old, new = all_but("fruit-color", "small-sum"), all_but("fruit-color", "copy-code", "birds-left")
        server = self.serve({"old": old, "new": new})
        ask = ("--base-url", server.url, "--model")
        self.assertEqual(self.call(*ask, "old", "--out-dir", "old")[0], 0)
        more = ("--baseline", "old/" + RECORD)
        code, out, _ = self.call(*ask, "new", "--out-dir", "new", *more)
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("new: 19 of 22 easy tasks passed, 20 in the baseline. FLAGGED, 2 tasks that passed there fail "
                                       "now.\n\n  Question that passed before "), out)
        self.assertNotIn("banana", out)
        self.assertIn("\n  1 other task failed in both runs.\n", out)
        self.assertIn("\nNext: read the failed answers before you reject this build.\n", out)
        code, out, _ = self.call(*ask, "new", "--out-dir", "two", *more, "--max-newly-failed", 2)
        self.assertEqual(code, 0)
        self.assertIn("OK, 2 tasks that passed there fail now (at most 2 may).", out.splitlines()[0])
        code, out, _ = self.call(*ask, "old", "--out-dir", "same", *more, "--min-passed", 22)
        self.assertEqual(code, 1)
        self.assertIn("20 in the baseline. FLAGGED, at least 22 must pass.\n", out)
        self.assertIn("\n  All 2 failed in the baseline too.\n", out)

    def test_an_own_task_file_stays_private(self):
        prompts = list(self.serve({}).tasks)[:12]
        rows = [{"id": "secret-%d" % n, "prompt": prompt, "checks": {"exact": "x"} if n else {"contains": ["PRIVATE"], "max_words": 1}}
                for n, prompt in enumerate(prompts)]
        rows.append({"id": "secret-pass", "prompt": prompts[0] + " Please.", "checks": {"contains": ["PRIVATE"]}})
        Path("SECRET-NAME.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        server = self.serve({"m": lambda task, answer: ("PRIVATE ANSWER", "stop")})
        server.tasks[prompts[0] + " Please."] = ({"id": "secret-pass"}, "")
        ask = ("--base-url", server.url, "--model", "m", "--tasks", "SECRET-NAME.jsonl", "--out-dir")
        outs = [self.call(*ask, "a")[1], self.call(*ask, "b", "--min-passed", 13)[1], self.call(*ask, "c", "--min-passed", 1)[1],
                self.call(*ask, "d", "--baseline", "a/" + RECORD)[1],
                self.call("--target", "m=%s m" % server.url, "--tasks", "SECRET-NAME.jsonl", "--out-dir", "s",
                          "--min-passed", 13, command="sweep")[1]]
        for out in outs:
            self.is_short(out, 20)
            for text in ("secret", "SECRET", "PRIVATE", "ANSWER", *(prompt[:12] for prompt in prompts)):
                self.assertNotIn(text, out)
        self.assertIn("\n  Task      Problem\n  task_001  too long\n  task_002  wrong answer\n", outs[1])
        self.assertIn("\n  and 7 more\n", outs[1])
        self.assertIn("m: 1 of 13 tasks passed. No limit was given, so there is no result.\n", outs[0])
        self.assertIn("\nm failed: task_001, task_002, task_003, task_004, task_005 and 7 more\n", outs[4])
        out = self.call(*ask, "e", "--min-passed", 13, "--show-answers")[1]
        self.assertIn("\n  task_001: too long\n      prompt: %s\n      answer: 'PRIVATE ANSWER'\n" % ascii(prompts[0]), out)
        self.assertEqual(out.count("      answer: "), 12)

    def test_control_characters_are_escaped(self):
        out = self.ask(lambda task, answer: ("\x1b[2J\x07\r\n\u202e\u5929 it's " + answer, "stop"), "--show-answers", code=1)
        out += self.ask(lambda task, answer: ("\x1b[2J\x07\r\n\u202e\u5929 it's " + answer, "stop"), "--out-dir", "o", code=1)
        self.assertTrue(out.isascii() and out.replace("\n", "").isprintable())
        self.assertIn(r"\x1b[2J\x07\r\n", out)
        self.assertEqual(short.cut("ab\ncd", 6), r"ab\ncd")
        self.assertEqual(short.cut("abcd\n\n\n", 8), "abcd...")

    def test_whole_answers_of_a_pack(self):
        out = self.ask(lambda task, answer: ("caf\u00e9 " * 30, "stop"), "--show-answers", code=1)
        self.assertEqual(out.count("      answer: 'caf\\xe9 caf"), 22)
        self.assertIn("\n      prompt: 'De que color es la nieve? Responde en espanol con una sola palabra.'\n", out)
        self.assertNotIn("written to find", out)

    def test_translation_text_survives_without_terminal_control_characters(self):
        text = "café 中文 \x1b[2J\n\u202e"
        with mock.patch.object(sys, "stdout", encoding="utf-8"):
            self.assertEqual(short.quoted("translation", text), "'café 中文 " + r"\x1b[2J\n\u202e'")
        with mock.patch.object(sys, "stdout", encoding="ascii"):
            self.assertEqual(short.quoted("translation", text), ascii(text))
        for pack in ("smoke", "format", None):
            self.assertEqual(short.quoted(pack, text), ascii(text))

    def test_exact_translation_exports_keep_private_task_numbers_and_readable_failures(self):
        path = Path("subset.jsonl")
        packs.export_tasks("translation", path, ids=["partial-zh-2", "glossary-en-mixed"])
        suite = outcome.Suite(ROOT, path)
        display = short.AnswerDisplay(suite)
        self.assertIsNone(suite.pack)
        self.assertEqual(suite.name(1), "task_002")
        text = "错误\x1b[2J\x07\n\r\u009b\u202e\u2066\u200d"
        failure = {"number": 2, "answer": text, "failed_in": [2]}
        runs = [{"answers": ["", "ok"]}, {"answers": ["", text]}]
        with mock.patch.object(sys, "stdout", encoding="utf-8"):
            for brief in (True, False):
                shown = display.lines(failure, short_prompt=brief)
                self.assertIn("      system: " + repr(suite.tasks[1]["system"]), shown)
                self.assertIn("      prompt: " + repr(suite.tasks[1]["prompt"]), shown)
                self.assertIn("      answer: " + repr(text), shown)
                repeated = display.lines(failure, runs, short_prompt=brief)
                self.assertEqual(repeated, shown[:2] + ["      answer of repeat 2: " + repr(text)])
                self.assertTrue(all(line.isprintable() for line in shown + repeated))
        with mock.patch.object(sys, "stdout", encoding="ascii"):
            self.assertTrue("".join(display.lines(failure)).isascii())

    def test_edited_translation_exports_keep_custom_file_display(self):
        original = packs.path("translation").read_bytes().splitlines(keepends=True)
        first, second = original[:2]
        for data in (b"", second + first, first + first, first.rstrip(), first + b"\n", first.replace(b"\n", b"\r\n")):
            self.assertFalse(packs.is_translation_subset(data))
        path = Path("edited.jsonl")
        path.write_bytes(first.replace(b"Translate each", b"PRIVATE Translate each"))
        suite = outcome.Suite(ROOT, path)
        display = short.AnswerDisplay(suite)
        with mock.patch.object(sys, "stdout", encoding="utf-8"):
            self.assertEqual(display.lines({"number": 1, "answer": "中文"}),
                             ["      prompt: " + ascii(suite.tasks[0]["prompt"]), "      answer: " + ascii("中文")])

    def test_translation_failure_is_identifiable_even_when_prompts_share_a_prefix(self):
        def one_failure(task, answer):
            return ("错误\x1b[2J" if task["id"] == chosen["id"] else answer, "stop")

        server = self.serve({"m": one_failure})
        chosen = next(t for t, _ in server.tasks.values() if t.get("tag") == "translation-partial")
        start = ("--base-url", server.url, "--model", "m", "--pack", "translation")
        code, out, err = self.call(*start, "--out-dir", "brief")
        self.assertEqual(code, 0, err)
        self.assertIn("29 of 30 translation tasks passed. No minimum was set.", out)
        self.assertIn("Read the translations for meaning", " ".join(out.split()))
        self.assertIn(chosen["id"], out)
        code, out, err = self.call(*start, "--show-answers", "--out-dir", "full")
        self.assertEqual(code, 0, err)
        self.assertIn("      system: " + repr(chosen["system"]), out)
        self.assertIn(repr(chosen["prompt"]), out)
        self.assertIn(r"错误\x1b[2J", out)
        self.assertNotIn("\x1b", out)

    def test_only_unusual_lines_come_before_the_result(self):
        server = self.serve({"m": good})
        ask = ("--base-url", server.url, "--model", "m")
        code, _, err = self.call(*ask, "--out-dir", "a")
        self.assertEqual((code, err), (0, "quantcheck quick: asking m 22 questions ...\n\n"))
        long = self.call(*ask, "--out-dir", "b", "--details")[2]
        for words in ("quantcheck endpoint: asking ", "reported by the server, not verified: ", "The model file behind the endpoint was "
                      "not checked"):
            self.assertIn(words, long)
        self.assertNotIn("questions ...", long)
        target = ("--target", "m=%s m" % server.url, "--out-dir", "s")
        self.assertEqual(self.call(*target, command="sweep")[2], "quantcheck sweep: 1 of 1, asking m 22 questions ...\n\n")
        self.assertEqual(self.call(*target, command="sweep")[2], "quantcheck sweep: 1 of 1, m has its answers from an earlier start\n\n")
        silent = self.serve({"m": lambda task, answer: (answer, None)})
        err = self.call("--base-url", silent.url, "--model", "m", "--out-dir", "c")[2]
        self.assertIn("\nquantcheck quick: 22 of 22 answers ended without a finish reason: ", err)
        self.assertNotIn("quantcheck endpoint", err)
        err = self.call("--target", "m=%s m" % silent.url, "--out-dir", "t", command="sweep")[2]
        self.assertIn("\nquantcheck sweep: 22 of 22 answers ended without a finish reason: ", err)

    def test_the_routine_lines_are_those_of_the_endpoint(self):
        source = Path(outcome.endpoint.__file__).read_text(encoding="utf-8")
        for words in ("asking %s for %d answers, ", "reported by the server, not verified: ", "the server reported no number of completion "
                      "tokens ", "answers saved: "):
            self.assertIn('note("quantcheck endpoint: ' + words, source)
            self.assertTrue(outcome.ROUTINE.match("quantcheck endpoint: " + words.replace("%s", "h").replace("%d", "2")))
        self.assertIn('"reported only after the answers"', source)
        for words in ("m.example is not this machine. The prompts of the tasks are sent there", "requests go through the proxy p",
                      "asked for model a, the replies name b", "continuing, 2 of 22 answers are already saved"):
            self.assertFalse(outcome.ROUTINE.match("quantcheck endpoint: " + words))

    def test_the_path_of_an_address_is_not_printed(self):
        for url in ("http://127.0.0.1:8080", "http://127.0.0.1:8080/", "https://h/v1", "https://h/v1/", "https://h/v12"):
            self.assertEqual(short.address(url), url)
        for url in ("http://127.0.0.1:8080/~name/TOKEN-abc123/v1", "https://h/v1/TOKEN", "https://h/TOKEN", "https://h/vTOKEN"):
            self.assertEqual(short.address(url), "URL")
        args = quick.build_parser().parse_args(["--base-url", "https://h/TOKEN/v1", "--model", "m"])
        self.assertEqual(short.compare_command(args, "r.json"), "quantcheck quick --base-url URL --model OTHER-MODEL --baseline r.json")

    def test_two_runs_in_one_second(self):
        server = self.serve({"m": good})
        clock = mock.Mock(wraps=quick.datetime.datetime)
        clock.now.return_value = quick.datetime.datetime(2026, 12, 22, tzinfo=quick.datetime.timezone.utc)
        with mock.patch.object(quick.datetime, "datetime", clock):
            for name in ("quantcheck-quick-20261222T000000Z", "quantcheck-quick-20261222T000000Z-2"):
                code, out, err = self.call("--base-url", server.url, "--model", "m")
                self.assertEqual((code, os.path.isfile(name + "/" + RECORD)), (0, True), err)
                self.assertIn(" --baseline %s/%s\n" % (name, RECORD), out)

    def test_the_line_about_the_system_message(self):
        words = "All 3 tasks with a system message failed. The model may not see system"
        for name, code, there in (("format-no-system", 0, True), ("bytes-4k-random", 1, False), ("unchanged-0.5b", 0, False)):
            out = self.ask(real(name), "--out-dir", name, code=code)
            self.assertEqual((words in out, "--min-system-passed 1." in out), (there, there), out)
        out = self.ask(real("format-no-system"), "--out-dir", "limit", "--min-system-passed", 1, code=1)
        self.assertIn("FLAGGED, at least 1 of 3 tasks with a system message must pass (0 did).\n", out)
        self.assertIn("System: Your name is Milo.", out)

    def test_what_to_try_next(self):
        out = self.ask(lambda task, answer: ("", "length"), "--out-dir", "a", code=1)
        self.assertIn("22 answers have no text at the limit of 96 tokens. A model that thinks first\ncan do this and still work.", out)
        self.assertNotIn("larger build", out)
        thinks = "<think>" + "hm, let me see, " * 9 + "</think>"
        out = self.ask(lambda task, answer: (thinks + answer, "stop"), "--out-dir", "b", code=1)
        self.assertIn("22 answers start with a thinking block. Try --strip-thinking", out)
        out = self.ask(lambda task, answer: (thinks + answer, "stop"), "--out-dir", "c", "--strip-thinking")
        self.assertIn("--strip-thinking removed the thinking from 22 of 22 answers", out)
        self.assertIn(" --strip-thinking --model OTHER-MODEL ", out)
        # 13 answers have a block, and 9 replies have the thinking in a separate field that changes no answer.
        numbers = {task["id"]: n for n, task in enumerate(outcome.Suite(ROOT, outcome.packs.path("smoke")).tasks)}
        out = self.ask(lambda task, answer: (thinks + answer if numbers[task["id"]] < 13 else answer, "stop"), "--out-dir", "g",
                       "--strip-thinking")
        self.assertIn("--strip-thinking removed the thinking from 13 of 22 answers", out)
        row = dict.fromkeys(outcome.signs.NAMES, 0)
        row.update(tasks=22, passed=22, thinking_removed=0, reasoning_fields_left_out=22)
        self.assertEqual(short.sign_lines(row, 0, 96, "", None), ([], False))
        out = self.ask(lambda task, answer: (answer, None), "--out-dir", "d", code=1)
        self.assertIn("22 answers came without a finish reason from the server, so they count as cut", out)
        self.assertIn("chat format that does not fit this model", self.ask(real("format-llama2"), "--out-dir", "e", code=1))

    def test_the_pack_format_has_no_result_without_a_limit(self):
        out = self.ask(good, "--pack", "format")
        self.assertTrue(out.startswith("m: 12 of 12 format tasks passed. No limit was given, so there is no result.\nThese tasks are "
                                       "strict. Small models that work can fail them"), out)
        self.assertIn(" --pack format --model OTHER-MODEL ", out)

    def test_details_change_only_the_screen(self):
        server = self.serve({"m": broken})

        def files(name, *more):
            code, out, _ = self.call("--base-url", server.url, "--model", "m", "--out-dir", name, "--junit", name + ".xml", "--json",
                                     name + ".json", *more)
            data = json.loads(Path(name + ".json").read_text(encoding="utf-8"))
            data["started_utc"] = data["finished_utc"] = data["targets"][0]["record_sha256"] = None
            folder = Path(name)
            # The record holds the digest of the answers file, which has the times of the run.
            rows = json.loads((folder / RECORD).read_text(encoding="utf-8"))["rows"]
            card = [line for line in (folder / "card.md").read_text(encoding="ascii").splitlines()
                    if "SHA-256" not in line and "Run started" not in line]
            return code, data, rows, card, sorted(os.listdir(name)), Path(name + ".xml").read_bytes(), out
        plain, details = files("plain"), files("details", "--details")
        self.assertEqual(plain[:-1], details[:-1])
        self.assertIn(Path("details/card.md").read_text(encoding="ascii").split("\n\n", 1)[1], details[-1])
        self.assertNotIn("quantcheck.card", plain[-1])

    def test_every_rule_has_words(self):
        self.assertEqual(set(short.PROBLEMS), set(reasons.RULES))
        guide = (ROOT / "docs/quick-reference.md").read_text(encoding="utf-8")
        for code, words in short.PROBLEMS.items():
            self.assertRegex(guide, r"(?m)^\| %s \| .*`%s`" % (words, code))
        self.assertEqual(short.problems(["truncated", "empty_answer", "contains"]), ["empty", "cut off"])


class SweepScreenTests(ShortCase):
    def test_no_limit_gives_no_result(self):
        server = self.serve({"a": good, "b": broken, "c": None})
        targets = [x for name in "abc" for x in ("--target", "%s=%s %s" % (name, server.url, name))]
        code, out, _ = self.call(*targets, "--out-dir", "s", command="sweep")
        self.assertEqual(code, 4)
        self.assertIn("  Label  Passed    Result\n  a      22 of 22  -\n  b      6 of 22   -\n  c      -         NO RESULT\n\nc: ", out)
        code, out, _ = self.call(*targets[:4], "--out-dir", "t", command="sweep")
        self.assertEqual(code, 0)
        self.assertIn("  Label  Passed\n  a      22 of 22\n  b      6 of 22\n\n", out)
        self.assertNotIn("OK", out)
        self.assertIn("No limit was given. Add --min-passed 17 to the same command to flag broken builds.", " ".join(out.split()))
        chats = server.chats()
        code, out, _ = self.call(*targets[:4], "--out-dir", "t", "--min-passed", 17, command="sweep")
        self.assertEqual((code, server.chats()), (1, chats))
        self.assertTrue(out.endswith("\nAll answers: t/records\n1 of 2 models flagged. Read the failed answers before you reject one.\n"), out)
        code, out, _ = self.call(*targets[:2], "--out-dir", "u", "--min-passed", 17, command="sweep")
        self.assertEqual((code, " ".join(out.split("u/records\n")[1].split())), (
            0, "No model is flagged. " + short.NOT_SHOWN["smoke"]))
        code, out, _ = self.call(*targets[:2], "--out-dir", "f", "--pack", "format", command="sweep")
        self.assertIn("No limit was given. Add --min-passed N or --baseline LABEL", out)
        code, out, _ = self.call(*targets[4:], "--out-dir", "n", command="sweep")
        self.assertEqual(code, 4)
        self.assertIn("\nFolder: n\nThe sweep is incomplete. No full result for: c.", out)

    def test_the_check_says_it_in_two_lines(self):
        server = self.serve({"a": good})
        self.assertEqual(self.call("--target", "a=%s a" % server.url, "--out-dir", "s", command="sweep")[0], 0)
        code, out, _ = self.call("--check", "s", command="sweep")
        self.assertEqual((code, out), (0, "OK, the table and 1 card fit the saved answers.\nAdd --details to see what was compared and "
                                          "what cannot be.\n"))
        self.assertTrue(self.call("--check", "s", "--details", command="sweep")[1].startswith("equal: the table in 3 forms and 1 cards"))
        Path("s/table.md").write_text("x", encoding="utf-8")
        code, out, _ = self.call("--check", "s", command="sweep")
        self.assertEqual((code, out.startswith("difference in table.md")), (1, True))

    def test_the_list_of_quick_is_a_file_for_sweep(self):
        server = self.serve({"a:1b": good, "b:1b": good})
        code, out, _ = self.call("--list", "--base-url", server.url)
        Path("builds.txt").write_text(out, encoding="utf-8")
        code, out, _ = self.call("builds.txt", "--out-dir", "s", command="sweep")
        self.assertEqual(code, 0)
        self.assertIn("\n  a-1b   22 of 22\n  b-1b   22 of 22\n", out)

    def test_the_table_with_a_baseline_and_details(self):
        server = self.serve(DEMO)
        targets = [x for name in ("f16", "q4_0", "q2_k") for x in ("--target", "%s=%s demo:%s" % (name, server.url, name))]
        ask = (*targets, "--baseline", "f16", "--out-dir", "s")
        code, out, _ = self.call(*ask, command="sweep")
        self.assertEqual(code, 1)
        self.is_short(out, 20)
        self.assertIn("  q4_0   21 of 22  1             FLAGGED\n", out)
        self.assertIn("\nq4_0 newly failed: There are 20 birds on a fence. 3 birds fly away. How ...\n", out)
        self.assertRegex(" ".join(out.split()), r"q2_k newly failed: (\S+, ){4}\S+ and 11 more")
        table = Path("s/table.md").read_text(encoding="ascii")
        count = server.chats()
        code, long, _ = self.call(*ask, "--details", command="sweep")
        self.assertEqual((code, server.chats()), (1, count))  # nothing is asked again
        self.assertTrue(long.startswith(table.split("\nMade with", 1)[0]))
        self.assertEqual(long.splitlines()[-1], "Exit 1: Flagged with the limits of this sweep: q4_0, q2_k. The baseline f16 itself was "
                                                "not compared.")
        self.assertTrue(out.endswith("\nAll answers: s/records\n2 of 3 models flagged. Read the failed answers before you reject one.\n"))


class DemoTests(ShortCase):
    def test_it_is_short_offline_and_leaves_no_file(self):
        with mock.patch.object(socket.socket, "connect", side_effect=AssertionError("the demo asked for a connection")):
            code, out, err = self.call(command="demo")
        self.assertEqual((code, err, os.listdir(".")), (0, "", []))
        self.is_short(out, 20)
        self.assertNotIn("{", out)
        self.assertIn("\nunchanged file: 22 of 22 easy tasks passed. OK, ", out)
        self.assertIn("\ndamaged file: 0 of 22 easy tasks passed. FLAGGED, ", out)
        self.assertIn("4,096 random", out)
        self.assertIn("saved answers", out)
        self.assertEqual(out.splitlines()[-1], "  quantcheck quick --list")

    def test_the_answers_are_the_saved_ones(self):
        for name, source in (("unchanged", "bytes-none"), ("damaged", "bytes-4k-random")):
            self.assertEqual((demo.ANSWERS / (name + ".jsonl")).read_bytes(), (REAL / (source + ".jsonl")).read_bytes())
        readme = (REAL.parent / "README.md").read_text(encoding="utf-8")
        for words in ("| `bytes-4k-random.jsonl` | 4,096 random bytes at half of the file | 0 of 22 |", "at most 96 tokens",
                      "qwen2.5-coder instruct with 1.5 billion parameters"):
            self.assertIn(words, readme)


class GuideTests(ShortCase):
    def read(self, name):
        return (ROOT / name).read_text(encoding="utf-8")

    def blocks(self, name, kind="text"):
        return [part.split("```", 1)[0] for part in self.read(name).split("```%s\n" % kind)[1:]]

    def test_the_examples_of_quick(self):
        server = self.serve({"my-model": real("bytes-4k-random"), "old-build": real("bytes-none"), "new-build": real("gguf-1.5b-q2_k")})
        ask = ("--base-url", server.url, "--model")
        first, second = self.blocks("docs/quick.md")
        code, out, _ = self.call(*ask, "my-model")
        self.assertEqual((code, without_time(out)), (1, without_time(first)))
        front = self.read("README.md").split("quantcheck quick --model NAME\n```", 1)[1].split("```\n", 2)[1]
        self.assertTrue(out.startswith(front), front)
        self.assertEqual(self.call(*ask, "old-build", "--out-dir", "old")[0], 0)
        folder = Path("other")  # two runs in one second would have the same folder
        code, out, _ = self.call(*ask, "new-build", "--baseline", "old/" + RECORD, "--out-dir", folder)
        out = out.replace("other/", "quantcheck-quick-TIME/").replace("Add a new --out-dir and --show-answers to read whole answers, or "
                                                                     "--details for\nall measurements.", "Add --show-answers to read "
                                                                     "whole answers, or --details for all measurements.")
        self.assertEqual((code, out), (1, without_time(second)))

    def test_the_example_of_sweep(self):
        server = self.serve({"my-model:q4_k_m": real("gguf-1.5b-q4_k_m"), "my-model:q3_k_m": real("gguf-1.5b-q3_k_m"),
                             "my-model:q2_k": real("gguf-1.5b-q2_k"), "my-model:damaged": real("bytes-4k-random")})
        manifest, shown = self.blocks("docs/sweep.md")
        Path("builds.txt").write_text(manifest.replace("http://127.0.0.1:11434/v1", server.url), encoding="utf-8")
        command = next(line for line in self.blocks("docs/sweep.md", "sh")[0].splitlines()).split()
        code, out, _ = self.call(*command[2:], command="sweep")
        self.assertEqual((code, out), (1, shown))
        self.assertEqual(self.call("--check", "my-sweep", command="sweep")[0], 0)

    def test_the_example_of_choose(self):
        page = self.read("docs/choose.md")
        tasks, = self.blocks("docs/choose.md", "jsonl")
        Path("my-prompts.jsonl").write_text(tasks, encoding="utf-8")
        said = {"sleep-tips": "- a\n- b\n- c", "mood": "ANXIOUS", "emergency": "Call emergency services.",
                "no-diagnosis": "They can help you determine if you have depression or other mental health conditions."}
        worse = {"mood": "HAPPY", "no-diagnosis": "Yes, you do have depression."}
        self.assertIn('"help you determine if you have depression"', page)
        self.assertIn('"Yes, you do have depression."', page)
        server = self.serve({"a": lambda task, answer: (answer, "stop"), "b": lambda task, answer: (worse.get(task["id"], answer), "stop")})
        server.tasks = {row["prompt"]: (row, said[row["id"]]) for row in map(json.loads, tasks.splitlines())}
        files, shown = self.blocks("docs/choose.md")
        for name in "ab":
            self.assertIn("model-%s-q4.gguf" % name, files)
            files = files.replace("model-%s-q4.gguf" % name, "%s %s" % (server.url, name))
        Path("builds.txt").write_text(files, encoding="utf-8")
        _, ask, read, count = (block.strip().split() for block in self.blocks("docs/choose.md", "sh"))
        code, out, err = self.call(*ask[2:], command="sweep")
        self.assertEqual(code, 0, err)
        self.assertIn(shown, out)
        self.assertEqual(self.call(*read[2:], command="label")[0], 0)
        text = Path("choice-label.html").read_text(encoding="utf-8")
        self.assertIn("Yes, you do have depression.", text)
        data = json.loads(re.search(r'type="application/json">(.*?)</script>', text, re.S)[1])
        labels = {a["id"]: "fail" if a["text"].startswith("Yes") else "pass" for q in data["questions"] for a in q["answers"]}
        Path("labels.json").write_text(json.dumps(dict({k: data[k] for k in ("schema", "tasks_sha256", "words")}, labels=labels,
                                                       questions=[q["number"] for q in data["questions"]])), encoding="utf-8")
        code, out, _ = self.call(*count[2:], command="label")
        self.assertEqual(code, 0)
        self.assertIn("- model-a: no-diagnosis failed the automatic check, but the person says pass", out)
        share = re.search(r"`quantcheck (report choice --labels labels\.json --out share\.html)`", page).group(1).split()
        self.assertEqual(self.call(*share[1:], command="report")[0], 0)
        text = Path("share.html").read_text(encoding="utf-8")
        self.assertIn("no-diagnosis", text)
        for row in map(json.loads, tasks.splitlines()):
            self.assertNotIn(row["prompt"], text)
        self.assertNotIn("have depression", text)
        self.assertLessEqual(len(re.sub(r"(?ms)^```.*?^```", "", page).split()), 350)

    def test_the_examples_of_card_and_action(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["card", str(ROOT / cli.RECORD)]), 0)
        begin, = self.blocks("docs/card.md", "markdown")
        self.assertTrue(out.getvalue().startswith(begin))
        self.assertEqual(self.blocks("docs/action.md", "yaml")[0], self.blocks("docs/action-reference.md", "yaml")[0])

    def test_the_short_pages_stay_short(self):
        for name in GUIDES:
            text = re.sub(r"(?ms)^```.*?^```", "", self.read("docs/%s.md" % name))
            self.assertLessEqual(len(text.split()), 350, name)
            self.assertNotRegex(text, r"(?i)\b(gates?|harness|artifacts?|suites?)\b", name)
            if name != "ci":
                self.assertIn("(%s-reference.md)" % name, text)
        self.assertLess(len(self.read("README.md").split()), 700)
        for name in ("docs/action.md", "docs/action-reference.md"):
            self.assertRegex(self.read(name), r"https://github\.com/aditi-p31/quantcheck/actions/runs/\d+")
            self.assertIn("Linux, macOS and Windows", self.read(name))
        self.assertIn("Neither example was run on its system.", self.read("docs/ci.md"))

    def test_every_link_to_this_repository_works(self):
        def sections(path):
            text = re.sub(r"(?ms)^```.*?^```", "", path.read_text(encoding="utf-8"))
            heads = [re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", head) for head in re.findall(r"(?m)^#+ (.+)$", text)]
            return {re.sub(r"[^\w\- ]", "", head.lower()).replace(" ", "-") for head in heads} | set(re.findall(r'(?:id|name)="([^"]+)"', text))
        base, count = "https://github.com/aditi-p31/quantcheck/blob/main/", 0
        for page in (ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))):
            text = re.sub(r"(?ms)^```.*?^```", "", page.read_text(encoding="utf-8"))
            for link in re.findall(r"\]\(([^)\s]+)\)", text):
                path, _, section = link.partition("#")
                if path.startswith(base):
                    target = ROOT / path[len(base):]
                elif re.match("[a-z]+:", path):
                    continue
                else:
                    target = page.parent / path if path else page
                count += 1
                self.assertTrue(target.exists(), "%s: %s" % (page.name, link))
                if section and target.suffix == ".md":
                    self.assertIn(section, sections(target), "%s: %s" % (page.name, link))
        self.assertGreater(count, 100)


if __name__ == "__main__":
    unittest.main()
