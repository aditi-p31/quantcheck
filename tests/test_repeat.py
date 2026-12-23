"""--repeat, --seed and --temperature against stand-in servers on this machine. No model, no download, no other address."""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import shutil
import sys
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]
import test_compare_fp16 as llama  # noqa: E402
from llm_quantcheck import card, doctor, endpoint, outcome, quick, repeats, sweep  # noqa: E402
from pack_server import all_but, good, known_tasks  # noqa: E402
from test_quick import SYSTEM, QuickCase  # noqa: E402


class Changing:
    """A made-up model that fails a task on some of its calls. "when" has the calls of each task that fail, from 1."""

    def __init__(self, **when):
        self.when, self.calls = {name.replace("_", "-"): calls for name, calls in when.items()}, {}

    def __call__(self, task, answer):
        call = self.calls[task["id"]] = self.calls.get(task["id"], 0) + 1
        return ("I cannot say.", "stop") if call in self.when.get(task["id"], ()) else (answer, "stop")


class Stopping:
    """Sends a reply that cannot be used on one call, and good answers before and after it."""

    def __init__(self, call):
        self.count, self.call = 0, call

    def __call__(self, task, answer):
        self.count += 1
        return ("x", "content_filter") if self.count == self.call else (answer, "stop")


class RepeatCase(QuickCase):
    def targets(self, server, *names):
        return [x for name in names for x in ("--target", "%s=%s %s" % (name, server.url, name))]

    def sweep(self, *args):
        return self.call(*args, command="sweep")

    def rows(self, folder="o"):
        with open(Path(folder, "table.csv"), encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))

    def table(self, folder="o"):
        return Path(folder, "table.md").read_text(encoding="utf-8")

    def index(self, folder="o"):
        return json.loads(Path(folder, "index.json").read_text(encoding="utf-8"))

    def edit(self, folder, name, change):
        """Change a JSON file of a sweep. Its SHA-256 in the index is made again, so that only the content differs."""
        path, index = Path(folder, name), Path(folder, "index.json")
        old, data = card.sha256(path.read_bytes()), json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        if path != index:
            index.write_text(index.read_text(encoding="utf-8").replace(old, card.sha256(path.read_bytes())), encoding="utf-8")


class SweepTests(RepeatCase):
    def test_a_task_that_changes(self):
        server = self.serve({"a": good, "b": Changing(last_word=(2,))})
        code, out, err = self.sweep(*self.targets(server, "a", "b"), "--baseline", "a", "--repeat", 3, "--out-dir", "o",
                                    "--junit", "r.xml", "--json", "r.json")
        self.assertEqual((code, server.chats()), (1, 132), err)
        table = self.table()
        self.assertTrue(table.startswith("### QuantCheck sweep: 2 targets, 22 tasks, 3 repeats\n"))
        for words in ("With 3 repeats, a target is flagged if any of its repeats breaks a limit. A task counts as passed in the "
                      "baseline only if it passed in every repeat of the baseline, and as newly failed for a target if it failed in "
                      "at least one repeat of that target.\n", "temperature 0, seed 42 in every repeat",
                      "| a (baseline) | a | a | 22 of 22 in all 3 repeats | 3 | - | measured (not compared) |",
                      "| b | b | b | 21 to 22 of 22 | 3 | 1 | flagged |",
                      "- b failed: last-word (1 of 3 repeats). Newly failed: last-word.\n",
                      "\nTasks whose result changed between the repeats of a target:\n\n"
                      "- a: no task changed its result, all 3 repeats gave the same 22 answers.\n- b: last-word: passed 2 of 3.\n"):
            self.assertIn(words, table)
            self.assertIn(words, out)
        self.assertIn("\nOne page about this sweep: quantcheck report o\nExit 1: Flagged with the limits of this sweep: b. "
                      "The baseline a itself was not compared.\n", out)
        rows = self.rows()
        self.assertEqual(tuple(rows[0]), sweep.COLUMNS + sweep.REPEAT_COLUMNS)
        self.assertEqual([(r["label"], r["repeat"], r["passed"], r["newly_failed"], r["result"], r["target_result"]) for r in rows[3:]],
                         [("b", "1", "22", "0", "within_limits", "flagged"), ("b", "2", "21", "1", "flagged", "flagged"),
                          ("b", "3", "22", "0", "within_limits", "flagged")])
        self.assertEqual([json.loads(line)["repeat"] for line in Path("o/table.jsonl").read_text().splitlines()], [1, 2, 3] * 2)
        part = ET.parse("r.xml").getroot()[1]
        self.assertEqual((part.get("tests"), part.get("failures")), ("22", "1"))
        self.assertEqual(part.find(".//failure").get("message"), "contains (newly failed), failed in 1 of 3 repeats")
        data = json.loads(Path("r.json").read_text(encoding="utf-8"))
        target = data["targets"][1]
        self.assertEqual((data["repeat"], len(data["targets"]), data["asked_with"]),
                         (3, 2, {"temperature": 0, "seed": 42, "seeds": [42] * 3}))
        self.assertEqual(([run["passed"] for run in target["repeats"]], target["passed"], target["passed_highest"]), ([22, 21, 22], 21, 22))
        self.assertEqual(target["changed_tasks"], [{"number": 16, "task": "last-word", "passed": 2, "of": 3}])
        self.assertEqual([t["identical_answers"] for t in data["targets"]], [True, False])
        self.assertEqual(Path("o/cards/b/2.md").read_text().split(".")[0], "Model asked for: b, repeat 2 of 3")
        self.assertEqual((self.index()["options"]["repeat"], [t["repeat"] for t in self.index()["targets"]]), (3, [1, 2, 3] * 2))
        code, out, err = self.sweep("--check", "o")
        self.assertEqual(code, 0, out + err)
        self.assertIn("6 cards were made again from 6 records", out)
        self.assertIn("Repeats of 2 targets with an answer: 6 of 6. Comparisons made: 3 of 3.", out)

    def test_the_check_names_what_was_changed(self):
        server = self.serve({"b": Changing(last_word=(2,))})
        self.assertEqual(self.sweep(*self.targets(server, "b"), "--repeat", 2, "--out-dir", "good")[0], 0)

        def swap(name, old, new):
            path = Path("bad", name)
            self.assertIn(old, path.read_bytes())
            path.write_bytes(path.read_bytes().replace(old, new, 1))

        def index(change):
            self.edit("bad", "index.json", change)
        for edit, words in (
                (lambda: swap("answers/b/2.private.jsonl", b"Tuesday", b"tuesday"), "SHA-256 of answers/b/2.private.jsonl"),
                (lambda: swap("table.md", b"passed 1 of 2", b"passed 2 of 2"), "table.md, line"),
                (lambda: swap("table.md", b"21 to 22 of 22", b"22 to 22 of 22"), "expected is '21 to 22 of 22'"),
                (lambda: swap("table.csv", b",22,21,", b",22,22,"), "table.csv, row b, repeat 2, column passed"),
                (lambda: swap("table.jsonl", b'"passed": 21', b'"passed": 22'), "table.jsonl, row b, repeat 2: passed"),
                (lambda: swap("cards/b/2.md", b"21 of 22", b"22 of 22"), "cards/b/2.md: Measured"),
                (lambda: swap("cards/b/2.md", b"repeat 2 of 2", b"repeat 1 of 2"), "cards/b/2.md: the text outside"),
                (lambda: index(lambda d: d["options"].update(repeat=3)), "not every target has its repeats from 1 to 3"),
                (lambda: index(lambda d: d["options"].update(repeat=1)), "repeat: the index has 1, expected is a number from 2 to 20"),
                (lambda: index(lambda d: d["options"].pop("repeat")), "repeat is missing, but table.csv has a column for it"),
                (lambda: index(lambda d: d["targets"].reverse()), "not every target has its repeats"),
                (lambda: index(lambda d: d["targets"].pop()), "not every target has its repeats"),
                (lambda: index(lambda d: d["targets"][1].pop("repeat")), "targets[1]: the key 'repeat' is missing")):
            shutil.copytree("good", "bad")
            edit()
            code, out, err = self.sweep("--check", "bad")
            self.assertEqual(code, 1, (words, err))
            self.assertIn(words, out)
            shutil.rmtree("bad")

    def test_a_task_that_changes_on_the_baseline_flags_nobody(self):
        server = self.serve({"a": Changing(last_word=(2,)), "b": all_but("last-word"), "c": Changing(small_sum=(1,))})
        code, out, err = self.sweep(*self.targets(server, "a", "b", "c"), "--baseline", "a", "--repeat", 2, "--out-dir", "o")
        self.assertEqual(code, 1, err)
        self.assertEqual([(r["label"], r["newly_failed"], r["target_newly_failed"], r["target_result"]) for r in self.rows()], [
            ("a", "", "", "measured"), ("a", "", "", "measured"), ("b", "0", "0", "within_limits"), ("b", "0", "0", "within_limits"),
            ("c", "1", "1", "flagged"), ("c", "0", "1", "flagged")])
        self.assertIn("- b failed: last-word (2 of 2 repeats). Newly failed: none.\n", out)
        self.assertEqual(self.sweep("--check", "o")[0], 0)

    def test_newly_failed_tasks_are_counted_over_all_repeats(self):
        """Each repeat fails one other task, so only all of them together break a limit of one."""
        server = self.serve({"a": good, "b": Changing(small_sum=(1,), copy_code=(2,))})
        run = (*self.targets(server, "a", "b"), "--baseline", "a", "--repeat", 2, "--out-dir", "o")
        code, _, err = self.sweep(*run, "--max-newly-failed", 1, "--junit", "r.xml")
        self.assertEqual(code, 1, err)
        self.assertEqual([(r["newly_failed"], r["result"], r["target_newly_failed"], r["target_result"]) for r in self.rows()[2:]],
                         [("1", "within_limits", "2", "flagged")] * 2)
        self.assertEqual([p.get("failures") for p in ET.parse("r.xml").getroot()], ["0", "2"])
        self.assertEqual(self.sweep("--check", "o")[0], 0)
        self.assertEqual(self.sweep(*run, "--max-newly-failed", 2)[0], 0)
        self.assertEqual(server.chats(), 88)

    def test_limits_that_one_repeat_breaks(self):
        server = self.serve({"b": Changing(**{name.replace("-", "_"): (2,) for name in SYSTEM}, small_sum=(1,))})
        run = (*self.targets(server, "b"), "--repeat", 2, "--out-dir", "o", "--junit", "r.xml", "--json", "r.json")
        code, out, _ = self.sweep(*run)
        self.assertEqual(code, 0)
        self.assertIn("every task with a system message failed for b in at least one repeat.", out)
        self.assertEqual(self.sweep(*run, "--min-passed", 20)[0], 1)
        found = {case.get("name"): list(case)[0].tag for case in ET.parse("r.xml").getroot().iter("testcase") if len(case)}
        # The first repeat has 21 of 22. Its failed task is no reason for the result, those of the second one are.
        self.assertEqual(found, {"small-sum": "skipped", **dict.fromkeys(SYSTEM, "failure")})
        self.assertEqual(self.sweep(*run, "--min-system-passed", 1)[0], 1)
        target = json.loads(Path("r.json").read_text(encoding="utf-8"))["targets"][0]
        self.assertEqual((target["system_passed"], target["gates_failed"]), (0, ["below_minimum_system"]))
        self.assertEqual([run["system_passed"] for run in target["repeats"]], [3, 0])
        self.assertEqual(self.sweep("--check", "o")[0], 0)

    def test_the_same_result_with_other_answers(self):
        count = []

        def words(task, answer):
            count.append(1)
            return ("I cannot say." if len(count) < 23 else "No idea.", "stop") if task["id"] == "small-sum" else (answer, "stop")
        server = self.serve({"b": words})
        out = self.sweep(*self.targets(server, "b"), "--repeat", 2, "--out-dir", "o")[1]
        self.assertIn("- b: no task changed its result in 2 repeats. Not all answers were the same.\n", out)

    def test_a_stop_in_the_middle_of_repeat_2(self):
        server = self.serve({"a": good, "b": Stopping(28)})
        run = (*self.targets(server, "a", "b"), "--repeat", 3, "--out-dir", "o", "--junit", "r.xml", "--json", "r.json")
        code, out, err = self.sweep(*run)
        self.assertEqual((code, server.chats()), (4, 66 + 28), err)
        self.assertIn("| b | b | - | 22 of 22 in 1 of 3 repeats | 3 | - | no_answer |", out)
        self.assertIn("- b: 1 of 3 repeats has a result, so nothing can be compared.", out)
        self.assertIn("\nb, repeat 3: not asked, because repeat 2 has no result\n", out)
        self.assertTrue(out.endswith("No full result for: b. Run the same command again to go on. The same reply can come back. No limits "
                                     "were given, so there are counts and no result.\n"), out[-300:])
        self.assertIn("repeat 2: ", ET.parse("r.xml").getroot().find(".//error").get("message"))
        self.assertEqual(self.sweep("--check", "o")[0], 0)
        code, out, err = self.sweep(*run)
        self.assertEqual((code, server.chats()), (0, 94 + 17 + 22), err)
        self.assertIn("4 of 6, b, repeat 1 of 3: skipped", err)
        self.assertIn("5 of 6, b, repeat 2 of 3: start", err)
        self.assertFalse(Path("o/unfinished").exists())
        self.assertEqual(self.sweep("--check", "o")[0], 0)

    def test_an_interrupted_sweep_goes_on(self):
        server = self.serve({"a": good})
        run = (*self.targets(server, "a"), "--repeat", 3, "--out-dir", "o")
        ask, count = endpoint.main, []

        def stop(*args):
            count.append(1)
            return ask(*args) if len(count) == 1 else 130
        with mock.patch.object(endpoint, "main", stop):
            self.assertEqual(self.sweep(*run)[0], 130)
        self.assertIn("has not finished", self.sweep("--check", "o")[2])
        self.assertEqual((self.sweep(*run)[0], server.chats()), (0, 66))

    def test_a_baseline_without_one_of_its_repeats(self):
        server = self.serve({"a": Stopping(23), "b": good})
        run = (*self.targets(server, "a", "b"), "--baseline", "a", "--repeat", 2, "--out-dir", "o")
        code, out, _ = self.sweep(*run)
        self.assertEqual(code, 4)
        self.assertIn("b, repeat 1: the baseline a has no result in every repeat\n", out)
        self.assertIn("No full result for: a, b. Run the same command again to go on. The same reply can come back for a.", out)
        self.assertEqual(self.sweep("--check", "o")[0], 0)
        self.assertEqual(self.sweep(*run)[0], 0)

    def test_a_baseline_without_a_task_that_always_passed(self):
        names = [task["id"].replace("-", "_") for task, _ in known_tasks().values()]
        first = {name: (1 + number % 2,) for number, name in enumerate(names)}
        server = self.serve({"a": Changing(**first), "b": good})
        code, out, _ = self.sweep(*self.targets(server, "a", "b"), "--baseline", "a", "--repeat", 2, "--out-dir", "o")
        self.assertEqual(code, 4)
        self.assertIn("no task passed in every repeat of the baseline a, so there is nothing to compare with", out)
        self.assertIn("The same command again does not help for b. Use another --baseline.", out)
        self.assertEqual(self.sweep("--check", "o")[0], 0)

    def test_a_stored_baseline(self):
        server = self.serve({"a": all_but("last-word"), "b": Changing(small_sum=(2,), last_word=(1, 2))})
        self.assertEqual(self.call("--base-url", server.url, "--model", "a", "--out-dir", "q")[0], 0)
        code, out, err = self.sweep(*self.targets(server, "b"), "--baseline", "q/record.private.json", "--repeat", 2, "--out-dir", "o")
        self.assertEqual(code, 1, err)
        self.assertIn("if it passed in the stored baseline and failed in at least one repeat of that target.", out)
        self.assertEqual([r["target_newly_failed"] for r in self.rows()], ["1", "1"])
        self.assertEqual(self.sweep("--check", "o")[0], 0)

    def test_repeats_of_a_server_that_was_replaced(self):
        def server(version):
            return {"/api/version": {"version": version}, "/api/tags": {"models": [{"name": "a", "digest": "ab" * 32}]}}
        found = self.serve({"a": Stopping(23)}, pages=server("0.0.1"))
        run = (*self.targets(found, "a"), "--repeat", 2, "--out-dir", "o")
        self.assertEqual(self.sweep(*run)[0], 4)
        found.pages = server("0.0.2")
        code, out, err = self.sweep(*run)
        self.assertEqual(code, 0, err)
        self.assertIn("The repeats differ in server_software, so they did not all ask the same thing.", out)

    def test_another_number_needs_a_new_folder(self):
        server = self.serve({"a": good})
        run = (*self.targets(server, "a"), "--out-dir", "o")
        self.assertEqual(self.sweep(*run)[0], 0)
        self.assertIn("holds a sweep with another --repeat. Give a new folder.", self.sweep(*run, "--repeat", 2)[2])
        code, out, err = self.sweep("--check", "o")
        self.assertEqual(code, 0, out + err)

    def test_own_tasks_keep_their_names(self):
        prompt = next(task["prompt"] for task, _ in known_tasks().values() if task["id"] == "small-sum")
        Path("own.jsonl").write_text(json.dumps({"id": "private-name", "prompt": prompt, "checks": {"exact": "13"}}) + "\n")
        server = self.serve({"b": Changing(small_sum=(1,))})
        out = self.sweep(*self.targets(server, "b"), "--tasks", "own.jsonl", "--repeat", 2, "--out-dir", "o", "--json", "r.json")[1]
        self.assertIn("- b: task_001: passed 1 of 2.", out)
        self.assertNotIn("private-name", out + Path("r.json").read_text() + self.table())

    def test_answers_only_if_asked_for(self):
        server = self.serve({"b": Changing(small_sum=(2,))})
        run = (*self.targets(server, "b"), "--repeat", 2, "--out-dir", "o", "--json", "r.json", "--junit", "r.xml")
        self.assertEqual(self.sweep(*run)[0], 0)
        self.assertNotIn("I cannot say.", Path("r.json").read_text() + Path("r.xml").read_text())
        self.assertEqual(self.sweep(*run, "--include-answers")[0], 0)
        found = json.loads(Path("r.json").read_text())["targets"][0]["failures"][0]
        self.assertEqual(found["answers"], [{"repeat": 2, "answer": "I cannot say."}])
        self.assertIn("answer of repeat 2: I cannot say.", Path("r.xml").read_text())


class ShortTests(RepeatCase):
    """What a user sees without --details."""
    details = False

    def narrow(self, out):
        for line in out.splitlines()[1:]:
            if not line.startswith(("One page about ", "All answers: ", "  quantcheck ")):
                self.assertLessEqual(len(line), 80, line)
        for words in ("| ---", "SHA-256", "within_limits", "contains"):
            self.assertNotIn(words, out)

    def test_sweep(self):
        server = self.serve({"a": good, "b": Changing(last_word=(2,))})
        run = (*self.targets(server, "a", "b"), "--baseline", "a", "--repeat", 3, "--out-dir", "o")
        code, out, err = self.sweep(*run)
        self.assertEqual(code, 1, err)
        self.narrow(out)
        self.assertIn("quantcheck sweep: 5 of 6, repeat 2 of 3, asking b 22 questions ...\n", err)
        self.assertTrue(out.startswith("2 models, 22 easy tasks each, 3 repeats.\nLimit: no task may fail that passed in the baseline a. "), out)
        flat = " ".join(out.split())
        for words in ("Asked with: temperature 0, seed 42 in every repeat.", "A model is flagged if any of its repeats breaks the limit.",
                      "Only tasks that passed in every repeat of the baseline count.", "a 22 of 22 in all 3 repeats - baseline",
                      "b 21 to 22 of 22 1 FLAGGED", "Changed between the repeats: a: no task changed its result, all 3 repeats gave the same 22 "
                      "answers. b: last-word: passed 2 of 3.", "One page about this sweep: quantcheck report o 1 of 2 models flagged."):
            self.assertIn(words, flat)
        self.assertIn("b, repeat 2 of 3 has its answers from an earlier start\n", self.sweep(*run)[2])
        self.assertEqual(server.chats(), 132)
        self.assertEqual(self.sweep("--check", "o")[1].splitlines()[0], "OK, the table and 6 cards fit the saved answers.")

    def test_quick(self):
        server = self.serve({"b": Changing(last_word=(2, 5))})
        ask = ("--base-url", server.url, "--model", "b", "--repeat", 3)
        code, out, err = self.call(*ask, "--out-dir", "o")
        self.assertEqual(code, 0, err)
        self.narrow(out)
        self.assertIn("quantcheck quick: repeat 2 of 3, asking b 22 questions ...\n", err)
        self.assertTrue(out.startswith("b: 21 to 22 of 22 easy tasks passed in 3 repeats. OK, at least 17 must pass.\n"), out)
        for words in ("\nAsked with: temperature 0, seed 42 in every repeat.\n", "1 of 3 repeats  wrong answer\n",
                      "\nWith 3 repeats, the run is flagged if any of them breaks a limit.\n",
                      "\nChanged between the repeats: last-word: passed 2 of 3.\n", "\nOne page about this run: quantcheck report o\n"):
            self.assertIn(words, out)
        self.assertNotIn("I cannot say.", out)
        code, out, _ = self.call(*ask, "--out-dir", "p", "--min-passed", 22, "--show-answers")
        self.assertEqual(code, 1)
        self.assertIn("FLAGGED, at least 22 must pass.\n", out)
        self.assertIn("      answer of repeat 2: 'I cannot say.'\n", out)

    def test_own_tasks_keep_their_names(self):
        prompt = next(task["prompt"] for task, _ in known_tasks().values() if task["id"] == "small-sum")
        Path("own.jsonl").write_text(json.dumps({"id": "private-name", "prompt": prompt, "checks": {"exact": "13"}}) + "\n")
        server = self.serve({"b": Changing(small_sum=(1, 3))})
        out = self.call("--base-url", server.url, "--model", "b", "--tasks", "own.jsonl", "--repeat", 2, "--out-dir", "q")[1]
        out += self.sweep(*self.targets(server, "b"), "--tasks", "own.jsonl", "--repeat", 2, "--out-dir", "o")[1]
        self.assertIn("  task_001  1 of 2 repeats  wrong answer\n", out)
        self.assertEqual(out.count("task_001: passed 1 of 2."), 2)
        for words in ("private-name", prompt):
            self.assertNotIn(words, out)

    def test_a_temperature(self):
        server = self.serve({"a": good})
        out = self.call("--base-url", server.url, "--model", "a", "--temperature", "0.7", "--seed", 5, "--out-dir", "q")[1]
        self.assertIn("No limit was given, so there is no result.", out)
        self.assertIn(" --seed 5 --temperature 0.7 --model OTHER-MODEL --baseline q/record.private.json\n", out)
        out += self.sweep(*self.targets(server, "a"), "--temperature", "0.7", "--out-dir", "o")[1]
        # The suggested command includes the test server's random port (e.g. 41767).
        # Only the address may contain 17, the limit for runs at temperature 0.
        self.assertNotIn("17", out.replace(server.url, ""))
        for words in ("Asked with: temperature 0.7, seed 5. The figures from real runs were made at temperature 0 and say nothing about "
                      "temperature 0.7.", "Asked with: temperature 0.7, seed 42. The figures from real runs"):
            self.assertIn(words, " ".join(out.split()))


class CopiedTests(RepeatCase):
    def test_a_repeat_that_is_a_copy_of_the_baseline(self):
        """A cache in front of the server gives one build the answers of another one, with the same reply ids."""
        server = self.serve({"a": good, "b": good})
        with mock.patch.object(outcome, "replayed", lambda answers, record, old: outcome.COPIED if "/b/2" in str(record) else None):
            code, out, _ = self.sweep(*self.targets(server, "a", "b"), "--baseline", "a", "--repeat", 2, "--out-dir", "o")
        self.assertEqual(code, 4)
        self.assertIn("b, repeat 2: " + outcome.COPIED, out)


class SettingTests(RepeatCase):
    def test_the_guides(self):
        short, long = ((ROOT / "docs" / name).read_text(encoding="utf-8") for name in ("sweep.md", "sweep-reference.md"))
        for page in (short, (ROOT / "docs/quick.md").read_text(encoding="utf-8")):
            self.assertIn("--repeat 3\n", page)
        for column in sweep.REPEAT_COLUMNS:
            self.assertIn("`%s`" % column, long)

    def test_a_command_without_these_options(self):
        self.assertFalse(repeats.given(argparse.Namespace()))  # tools
        self.assertEqual(outcome.new_settings(argparse.Namespace()), {})
        for name, value in (("repeat", 2), ("seed", 0), ("temperature", 0.0)):
            options = dict({"repeat": 1, "seed": None, "temperature": None}, **{name: value})
            self.assertTrue(repeats.given(argparse.Namespace(**options)), name)

    def test_the_constants_are_those_of_the_text_screen(self):
        defaults = doctor.load(ROOT, "text_screen").DEFAULTS
        self.assertEqual((defaults["temperature"], defaults["seed"]), (0, repeats.SEED))
        self.assertEqual(card.STANDARD, {"temperature": 0, "seed": repeats.SEED})

    def test_a_default_run_asks_and_saves_what_it_always_did(self):
        server = self.serve({"a": good})
        for more in ((), ("--repeat", 1)):
            folder = "o%d" % len(more)
            code, out, _ = self.sweep(*self.targets(server, "a"), "--out-dir", folder, "--json", folder + ".json", *more)
            self.assertEqual(code, 0)
            self.assertNotIn("quantcheck report", out)
            self.assertIn(", a fixed seed, ", out)
            self.assertEqual(set(self.index(folder)["options"]), sweep.OPTION_KEYS)
            self.assertEqual(tuple(self.rows(folder)[0]), sweep.COLUMNS)
            self.assertLessEqual({"repeat", "asked_with"} & set(json.loads(Path(folder + ".json").read_text())), set())
        self.assertEqual({(type(b["temperature"]), b["temperature"], b["seed"]) for b in server.bodies}, {(int, 0, 42)})
        self.assertNotIn("quantcheck report", self.call("--base-url", server.url, "--model", "a", "--out-dir", "q")[1])

    def test_a_sweep_with_a_seed_and_a_temperature(self):
        server = self.serve({"a": good})
        run = (*self.targets(server, "a"), "--seed", 7, "--temperature", "0.70", "--repeat", 3, "--out-dir", "o")
        code, out, err = self.sweep(*run)
        self.assertEqual(code, 0, err)
        self.assertEqual([(b["temperature"], b["seed"]) for b in server.bodies[::22]], [(0.7, 7), (0.7, 8), (0.7, 9)])
        self.assertIn("temperature 0.7, seeds 7 to 9, another one for each repeat, at most", out)
        self.assertIn("The figures from real runs were made at temperature 0 and say nothing about temperature 0.7.\n", out)
        self.assertEqual({k: self.index()["options"][k] for k in ("seed", "seed_number", "temperature")},
                         {"seed": True, "seed_number": 7, "temperature": 0.7})
        requested = json.loads(Path("o/answers/a/2.private.jsonl.run.json").read_text())["requested"]
        self.assertEqual((requested["temperature"], requested["seed"]), (0.7, 8))
        self.assertIn("| Decode settings asked for | temperature 0.7, seed 8. The standard run has temperature 0, seed 42 |",
                      Path("o/cards/a/2.md").read_text())
        self.assertEqual(self.sweep("--check", "o")[0], 0)
        for name, change, words in (
                ("answers/a/2.private.jsonl.run.json", lambda d: d["requested"].update(temperature=0.8),
                 "target of a, repeat 2: requested.temperature in answers/a/2.private.jsonl.run.json: the file has 0.8, expected is 0.7"),
                ("answers/a/2.private.jsonl.run.json", lambda d: d["requested"].update(seed=7), "the file has 7, expected is 8"),
                ("index.json", lambda d: d["options"].update(temperature=0), "requested.temperature"),
                ("index.json", lambda d: d["options"].update(seed_number=8), "requested.seed"),
                ("index.json", lambda d: d["options"].pop("seed_number"), "requested.seed"),
                ("index.json", lambda d: d["options"].update(temperature="0.7"), "temperature: the index has '0.7'"),
                ("index.json", lambda d: d["options"].update(seed_number=-1), "seed_number: the index has -1")):
            shutil.copytree("o", "bad")
            self.edit("bad", name, change)
            code, out, err = self.sweep("--check", "bad")
            self.assertEqual(code, 1, err)
            self.assertIn(words, out)
            shutil.rmtree("bad")
        for more, words in ((("--seed", 8), "--seed"), (("--temperature", 1), "--temperature")):
            again = [x for x in run if x not in ("--seed", 7, "--temperature", "0.70")]
            other = ("--seed", 7) if more[0] == "--temperature" else ("--temperature", "0.7")
            self.assertIn("holds a sweep with another %s. Give a new folder." % words, self.sweep(*again, *more, *other)[2])

    def test_the_seed_at_temperature_0_is_the_same_in_every_repeat(self):
        server = self.serve({"a": good})
        out = self.sweep(*self.targets(server, "a"), "--seed", 0, "--repeat", 2, "--out-dir", "o")[1]
        self.assertEqual({b["seed"] for b in server.bodies}, {0})
        self.assertIn("temperature 0, seed 0 in every repeat", out)
        self.assertEqual(self.sweep("--check", "o")[0], 0)

    def test_no_seed(self):
        server = self.serve({"a": good})
        out = self.sweep(*self.targets(server, "a"), "--no-seed", "--temperature", 1, "--repeat", 2, "--out-dir", "o")[1]
        self.assertEqual({("seed" in b, b["temperature"]) for b in server.bodies}, {(False, 1)})
        self.assertIn("temperature 1, no seed in every repeat", out)
        self.assertEqual(self.sweep("--check", "o")[0], 0)
        self.assertIn("temperature 1, no seed.", Path("o/cards/a/1.md").read_text())

    def test_values_that_are_refused(self):
        for command, need in (("quick", ("--model", "m")), ("sweep", ("--target", "http://127.0.0.1:9/v1 m", "--out-dir", "o")),
                              ("endpoint", ("--tasks", "t", "--url", "http://127.0.0.1:9", "--model", "m", "--save-answers", "a"))):
            for option, value, words in (
                    ("--seed", "-1", "a whole number from 0 to 2147483647"), ("--seed", "2147483648", "2147483647"),
                    ("--seed", "1.5", "a whole number"), ("--temperature", "2.01", "a number from 0 to 2 with at most two decimals"),
                    ("--temperature", "0.123", "two decimals"), ("--temperature", "-1", "two decimals"), ("--temperature", "nan", "from 0")):
                code, out, err = self.call(*need, option, value, command=command)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("quantcheck %s: %s needs " % (command, option), err)
                self.assertIn(words, err)
            self.assertIn("not allowed with argument", self.call(*need, "--seed", 1, "--no-seed", command=command)[2])
            if command != "endpoint":
                for value in ("0", "21", "-3", "x", "2.0"):
                    code, _, err = self.call(*need, "--repeat", value, command=command)
                    self.assertEqual(code, 2)
                    self.assertIn("--repeat needs a whole number from 1 to 20.", err)
        self.assertEqual(outcome.repeat_count("20"), 20)
        self.assertEqual((endpoint.temperature("2"), endpoint.temperature("1.00"), endpoint.seed_number("2147483647")), (2, 1, 2147483647))

    def test_the_last_seed_must_fit(self):
        server = self.serve({"a": good})
        run = ("--base-url", server.url, "--model", "a", "--seed", 2147483647, "--repeat", 2)
        self.assertIn("--seed is too large for 2 repeats", self.call(*run, "--temperature", "0.5")[2])
        self.assertEqual(server.server.seen, [])
        self.assertEqual(self.call(*run, "--out-dir", "o")[0], 0)

    def test_the_endpoint_command(self):
        server = self.serve({"a": good})
        shutil.copy(str(ROOT / "src/llm_quantcheck/task_packs/smoke.jsonl"), "t.jsonl")
        ask = ("--tasks", "t.jsonl", "--url", server.url, "--model", "a")
        code, _, err = self.call(*ask, "--save-answers", "a.jsonl", "--save", "r.json", "--seed", 5, "--temperature", 1.5, command="endpoint")
        self.assertEqual(code, 0, err)
        self.assertEqual((server.bodies[0]["seed"], server.bodies[0]["temperature"]), (5, 1.5))
        requested = json.loads(Path("a.jsonl.run.json").read_text())["requested"]
        self.assertEqual((requested["seed"], requested["temperature"]), (5, 1.5))
        self.assertIn("temperature 1.5, seed 5.", self.call("--tasks", "t.jsonl", "r.json", command="card")[1])

    def test_a_stopped_run_needs_the_same_values(self):
        server = self.serve({"a": Stopping(6)})
        run = ("--base-url", server.url, "--model", "a", "--out-dir", "o")
        self.assertEqual(self.call(*run, "--temperature", "0.5")[0], 2)
        self.assertIn("answers for another --temperature", self.call(*run)[2])
        self.assertIn("answers for another seed setting", self.call(*run, "--temperature", "0.5", "--seed", 1)[2])
        self.assertEqual(self.call(*run, "--temperature", "0.5")[0], 0)

    def test_a_server_that_refuses_the_temperature(self):
        server = self.serve({"a": good})
        server.answer = lambda request, body, answer=server.answer: request.reply(400, {"error": "temperature must be 1"}) \
            if body and body["temperature"] != 1 else answer(request, body)
        run = ("--base-url", server.url, "--model", "a", "--out-dir", "o")
        self.assertIn(" Another temperature: --temperature.", self.call(*run, "--temperature", "0.5")[2])
        self.assertNotIn("Another temperature", self.call(*run)[2])
        self.assertEqual(self.call(*run, "--temperature", 1)[0], 0)


class QuickTests(RepeatCase):
    def test_repeats(self):
        server = self.serve({"b": Changing(last_word=(2,))})
        ask = ("--base-url", server.url, "--model", "b", "--repeat", 3)
        code, out, err = self.call(*ask, "--out-dir", "o", "--junit", "r.xml", "--json", "r.json")
        self.assertEqual(code, 0, err)
        for i, line in enumerate(out.splitlines()[:3], 1):
            self.assertRegex(line, r"^Model asked for: b, repeat %d of 3\. Run started \S+ with QuantCheck \S+\. This line is not" % i)
            self.assertEqual(Path("o/repeat-%d/card.md" % i).read_text().splitlines()[0], line)
        for words in ("Measured: 21 to 22 of 22 tasks passed in 3 repeats (pack smoke version 2).\n",
                      "Asked with: temperature 0, seed 42 in every repeat.\n",
                      "  last-word   failed in 1 of 3 repeats, failed rules: contains\n",
                      "Tasks whose result changed between the repeats: last-word: passed 2 of 3.\n",
                      "at least 17 of 22 tasks must pass (the default of this pack", "the result is within_limits.",
                      "With 3 repeats, the run is flagged if any of them breaks a limit.\n",
                      "One page about this run: quantcheck report o\n"):
            self.assertIn(words, out)
        line = next(x for x in out.splitlines() if x.startswith("Check the card of repeat 1: ")).split(": ", 1)[1]
        self.assertEqual(self.call(*line.split()[2:], command="card")[0], 0)
        self.assertEqual(sorted(os.listdir("o")), ["repeat-1", "repeat-2", "repeat-3", "repeats.json"])
        target = json.loads(Path("r.json").read_text())["targets"][0]
        self.assertEqual([run["passed"] for run in target["repeats"]], [22, 21, 22])
        self.assertEqual(ET.parse("r.xml").getroot().find(".//skipped").get("message"),
                         "failed outside the limits of this run: contains, failed in 1 of 3 repeats")
        for again in (ask, ask[:-2]):
            self.assertIn("already holds a run", self.call(*again, "--out-dir", "o")[2])

    def test_the_same_answers_every_time(self):
        server = self.serve({"a": good})
        out = self.call("--base-url", server.url, "--model", "a", "--repeat", 2, "--out-dir", "o")[1]
        self.assertIn("Measured: 22 of 22 tasks passed in all 2 repeats", out)
        self.assertIn("between the repeats: no task changed its result, all 2 repeats gave the same 22 answers.\n", out)
        self.assertIn("  In every repeat:\n", out)

    def test_one_repeat_below_the_limit(self):
        server = self.serve({"b": Changing(last_word=(2,))})
        ask = ("--base-url", server.url, "--model", "b", "--repeat", 2)
        code, out, _ = self.call(*ask, "--min-passed", 22, "--out-dir", "o", "--show-answers")
        self.assertEqual(code, 1)
        self.assertIn("the result is flagged.", out)
        self.assertIn("      answer of repeat 2: 'I cannot say.'\n", out)

    def test_a_baseline(self):
        server = self.serve({"a": good, "b": Changing(small_sum=(1,), copy_code=(2,))})
        self.assertEqual(self.call("--base-url", server.url, "--model", "a", "--out-dir", "a")[0], 0)
        ask = ("--base-url", server.url, "--model", "b", "--repeat", 2, "--baseline", "a/record.private.json")
        code, out, err = self.call(*ask, "--max-newly-failed", 1, "--out-dir", "o")
        self.assertEqual(code, 1, err)
        self.assertIn("Newly failed against the baseline in at least one repeat: 2.\n", out)
        self.assertIn("if it passed in the stored baseline and failed in at least one repeat", out)
        self.assertIn("quantcheck report o --baseline a/record.private.json\n", out)

    def test_a_stop_in_the_middle_of_repeat_2(self):
        server = self.serve({"b": Stopping(28)})
        ask = ("--base-url", server.url, "--model", "b", "--repeat", 3, "--junit", "r.xml", "--json", "r.json")
        code, out, err = self.call(*ask)
        self.assertEqual((code, out, server.chats()), (2, "", 28), err)
        self.assertIn("repeat 2 of 3 has no result, so no later one was asked.", err)
        folder = re.search(r"The same command with --out-dir (\S+) goes on at repeat 2\.", err).group(1)
        target = json.loads(Path("r.json").read_text())["targets"][0]
        self.assertEqual((target["state"], [run["state"] for run in target["repeats"]]), ("no_answer", ["answered", "no_answer", "no_answer"]))
        self.assertIn("another number of repeats", self.call(*ask[:4], "--repeat", 2, "--out-dir", folder)[2])
        self.assertIn("another value of max_tokens", self.call(*ask, "--out-dir", folder, "--max-tokens", 90)[2])
        code, out, err = self.call(*ask, "--out-dir", folder)
        self.assertEqual((code, server.chats()), (0, 28 + 17 + 22), err)
        self.assertIn("repeat 1 of 3: skipped", err)
        self.assertIn("22 of 22 tasks passed in all 3 repeats", out)
        self.assertEqual(json.loads(Path("r.json").read_text())["exit_code"], 0)

    def test_a_first_repeat_that_cannot_start_leaves_no_folder(self):
        server = self.serve({"a": good})
        code, _, err = self.call("--base-url", server.url, "--repeat", 2, "--out-dir", "o")
        self.assertEqual(code, 2)
        self.assertIn("the server reports one model. To use it, add --model a", err)
        self.assertFalse(Path("o").exists())

    def test_a_server_that_is_found(self):
        self.ports(self.serve({"a": good}))
        self.assertEqual(self.call("--model", "a", "--repeat", 2, "--out-dir", "o")[0], 0)

    def test_a_temperature_has_no_default_limit(self):
        server = self.serve({"b": all_but(*[task["id"] for task, _ in list(known_tasks().values())[:12]])})
        ask = ("--base-url", server.url, "--model", "b")
        self.assertEqual(self.call(*ask, "--out-dir", "zero", "--temperature", 0)[0], 1)
        for more in ((), ("--repeat", 2)):
            folder = "o%d" % len(more)
            code, out, err = self.call(*ask, "--temperature", "0.7", "--out-dir", folder, *more)
            self.assertEqual(code, 0, err)
            self.assertIn("Limits: none given, so there are counts and no result.", out)
            self.assertIn("The figures from real runs were made at temperature 0 and say nothing about temperature 0.7, so quick has no "
                          "default limit for it.\n", out)
            for line in outcome.packs.about()["packs"]["smoke"]["evidence"]:
                self.assertNotIn(line, out)
        self.assertEqual([b["seed"] for b in server.bodies[::22]], [42, 42, 42, 43])
        self.assertEqual(self.call(*ask, "--temperature", "0.7", "--min-passed", 21, "--out-dir", "p")[0], 1)

    def test_only_the_default_limit_is_called_a_default(self):
        server = self.serve({"a": good})
        ask = ("--base-url", server.url, "--model", "a", "--repeat", 2, "--min-system-passed", 1)
        self.assertIn("Limits: at least 17 of 22 tasks must pass (the default of this pack, change it with --min-passed) and at least 1 of 3 "
                      "tasks with a system message must pass (--min-system-passed, a limit of quick and sweep, not of the text screen). With "
                      "these limits the result is within_limits.\n", self.call(*ask, "--out-dir", "o")[1])
        self.assertIn("not of the text screen) (from the options). With", self.call(*ask, "--min-passed", 3, "--out-dir", "p")[1])

    def test_a_refused_first_request_leaves_no_folder(self):
        server = self.serve({"a": good})
        answer = server.answer
        server.answer = lambda request, body: request.reply(400, {"error": "seed is not allowed"}) if body and "seed" in body else \
            answer(request, body)
        ask = ("--base-url", server.url, "--model", "a", "--repeat", 2, "--out-dir")
        os.mkdir("there")
        for folder in ("o", "there"):
            code, _, err = self.call(*ask, folder)
            self.assertEqual(code, 2)
            self.assertIn("Without a seed: --no-seed.", err)
            self.assertTrue(err.endswith("repeat 1 of 2 has no result, so no later one was asked.\n"), err)
            self.assertEqual(os.listdir(folder) if folder == "there" else Path(folder).exists(), [] if folder == "there" else False)
            self.assertEqual(self.call(*ask, folder, "--no-seed")[0], 0)

    def test_a_record_without_its_run_file(self):
        server = self.serve({"a": good})
        self.assertEqual(self.call("--base-url", server.url, "--model", "a", "--temperature", "0.7", "--out-dir", "o")[0], 0)
        os.mkdir("copy")
        shutil.copy("o/record.private.json", "copy")
        self.assertEqual(self.call("--tasks", "builtin:smoke", "o/record.private.json", "--format", "json", command="card")[0], 0)
        Path("card.json").write_text(self.call("--tasks", "builtin:smoke", "o/record.private.json", "--format", "json", command="card")[1])
        plain = self.call("--tasks", "builtin:smoke", "copy/record.private.json", command="card")[1]
        self.assertNotIn(card.ASKED, plain)
        for block in ("o/card.md", "card.json"):
            check = ("--check", block, "--tasks", "builtin:smoke", "copy/record.private.json")
            code, out, _ = self.call(*check, *(() if block == "card.json" else ()), command="card")
            self.assertEqual((code, out), (1, "difference in %s\n" % card.NO_RUN_FILE))
            shutil.copy("o/answers.jsonl.run.json", "copy")
            self.assertEqual(self.call(*check, command="card")[0], 0)
            os.unlink("copy/answers.jsonl.run.json")

    def test_endpoint_says_if_a_card_cannot_name_the_settings(self):
        server = self.serve({"a": good})
        os.mkdir("recs")
        ask = ("--url", server.url, "--model", "a", "--tasks", "builtin:smoke")
        words = "names them only if 'n%d.jsonl.run.json' is in the folder of the record"
        for i, (folder, more, said) in enumerate((("recs/", ("--temperature", 1.5, "--seed", 9), True), ("", ("--temperature", 1.5), False),
                                                  ("recs/", ("--seed", 42, "--temperature", 0), False), ("recs/", (), False))):
            code, _, err = self.call(*ask, *more, "--save-answers", "n%d.jsonl" % i, "--save", folder + "r%d.json" % i, command="endpoint")
            self.assertEqual((code, words % i in err), (0, said), err)
        shutil.copy("n0.jsonl.run.json", "recs")  # the advice is true
        self.assertIn("temperature 1.5, seed 9", self.call("--tasks", "builtin:smoke", "recs/r0.json", command="card")[1])

    def test_the_card_names_the_settings_and_the_check_compares_them(self):
        server = self.serve({"a": good})
        ask = ("--base-url", server.url, "--model", "a")
        row = "| Decode settings asked for | temperature 0.7, seed 42. The standard run has temperature 0, seed 42 |"
        self.assertEqual(self.call(*ask, "--temperature", "0.7", "--out-dir", "o")[0], 0)
        text = Path("o/card.md").read_text()
        self.assertIn(row, text.split(card.BEGIN)[1])
        check = ("--check", "o/card.md", "--tasks", "builtin:smoke", "o/record.private.json")
        self.assertEqual(self.call(*check, command="card")[0], 0)
        path = Path("o/answers.jsonl.run.json")
        saved = path.read_text()
        path.write_text(saved.replace('"temperature": 0.7', '"temperature": 0'))
        code, out, _ = self.call(*check, command="card")
        self.assertEqual(code, 1)
        self.assertIn("Decode settings asked for", out)
        path.write_text(saved.replace('"seed": 42', '"seed": 43'))
        self.assertIn("the block has 'temperature 0.7, seed 42.", self.call(*check, command="card")[1])
        path.write_text(saved.replace('"seed": 42', '"seed": "x"'))
        self.assertEqual(self.call(*check, command="card")[0], 2)
        path.write_text(saved)
        Path("o/card.md").write_text(text.replace(row + "\n", ""))
        self.assertEqual(self.call(*check, command="card")[0], 1)
        for more in ((), ("--no-seed",), ("--seed", 42), ("--temperature", 0)):
            folder = "d" + "".join(map(str, more))
            self.assertEqual(self.call(*ask, "--out-dir", folder, *more)[0], 0)
            self.assertNotIn("Decode settings", Path(folder, "card.md").read_text())

    def test_advice_for_an_option_that_must_change(self):
        server, count, wait = self.serve({"a": good}), [], []
        answer = server.answer

        def refuse(request, body):
            count.append(1) if body else None
            return request.reply(400, {"error": "seed is not allowed"}) if body and "seed" in body and len(count) > 5 else answer(request, body)
        server.answer = refuse
        ask = ("--base-url", server.url, "--model", "a")
        for more in ((), ("--repeat", 2), ("--temperature", 0, "--max-tokens", 90)):
            del count[:]
            folder = "o%d" % len(more)
            err = self.call(*ask, *more, "--out-dir", folder, "--json", folder + ".json")[2]
            self.assertIn("Without a seed: --no-seed.", err)
            if not more:  # it says what it always said
                self.assertNotIn(quick.OLD_OPTIONS, err)
                continue
            self.assertEqual(err.count(quick.OLD_OPTIONS), 1, err)
            self.assertIn(quick.OLD_OPTIONS, json.loads(Path(folder + ".json").read_text())["targets"][0]["reason"])
            # The advice is true: the old folder is refused, a new one works.
            self.assertEqual(self.call(*ask, *more, "--no-seed", "--out-dir", folder)[0], 2)
            self.assertEqual(self.call(*ask, *more, "--no-seed", "--out-dir", folder + "new")[0], 0)
        self.assertEqual(wait, [])
        server = self.serve({"a": lambda task, answer: ({"content": None}, "length") if task["id"] == "copy-list" else (answer, "stop")})
        err = self.call("--base-url", server.url, "--model", "a", "--out-dir", "n")[2]
        self.assertEqual((err.count("new --out-dir"), err.count(quick.OLD_OPTIONS)), (1, 0), err)


class ClosingTests(RepeatCase):
    def test_a_reply_that_can_come_back(self):
        server = self.serve({"a": lambda task, answer: ("x", "content_filter"), "b": good})
        more = ("--repeat", 2)
        out = self.sweep(*self.targets(server, "a", "b"), "--out-dir", "o", *more)[1]
        self.assertIn("Run the same command again to go on. The same reply can come back. ", out.splitlines()[-1])
        out = self.sweep(*self.targets(server, "a"), "--target", "gone=http://127.0.0.1:9/v1 m", "--out-dir", "p", *more)[1]
        self.assertIn("Run the same command again to go on. The same reply can come back for a. ", out.splitlines()[-1])
        for args in (("--target", "gone=http://127.0.0.1:9/v1 m", "--out-dir", "q", *more), (*self.targets(server, "a"), "--out-dir", "r")):
            self.assertNotIn("The same reply", self.sweep(*args)[1])


@unittest.skipIf(os.name == "nt", "the stand-in for llama-server is a script with a #! line")
class FileTests(RepeatCase):
    def setUp(self):
        super().setUp()
        os.mkdir("bin")
        Path("bin/llama-server").write_text(llama.FAKE_SERVER, encoding="utf-8")
        os.chmod("bin/llama-server", 0o755)
        answers = {name: {task["prompt"]: list(maker(task, answer)) for task, answer in known_tasks().values()}
                   for name, maker in (("f16.gguf", good), ("q2.gguf", all_but("small-sum")))}
        Path("bin/map.json").write_text(json.dumps({"template": llama.TEMPLATE, "answers": answers}), encoding="utf-8")
        for name, kind in (("f16.gguf", 1), ("q2.gguf", 10)):
            llama.write_gguf(name, llama.model_kv(kind), llama.model_tensors(kind))

    def test_repeats_of_a_file(self):
        code, out, err = self.sweep("--target", "f16.gguf", "--target", "q2.gguf", "--baseline", "f16", "--llama-bin", "bin", "--repeat", 2,
                                    "--out-dir", "o")
        self.assertEqual(code, 1, err)
        self.assertIn("| q2 | q2.gguf | q2.gguf | 21 of 22 in all 2 repeats | 2 | 1 | flagged |", out)
        self.assertEqual(self.sweep("--check", "o")[0], 0)
        code, out, err = self.call("--gguf", "q2.gguf", "--llama-bin", "bin", "--repeat", 2, "--out-dir", "q")
        self.assertEqual(code, 0, err)
        self.assertIn("Model file: q2.gguf, repeat 2 of 2.", out)
        self.assertNotIn("The model file behind it was not checked", out)
        for folder in "oq":
            code, out, err = self.call(folder, "--format", "markdown", command="report")
            self.assertEqual(code, 0, err)
            self.assertIn(card.sha256(Path("q2.gguf").read_bytes()), out)
            self.assertNotIn(str(self.work), out)

    def test_the_settings_of_a_file_stay_fixed(self):
        for more in (("--seed", 42), ("--temperature", 0), ("--temperature", "0.7", "--repeat", 2)):
            with mock.patch.object(outcome, "needs_llama", side_effect=AssertionError("too late")), \
                    mock.patch.object(outcome, "file_record", side_effect=AssertionError("too late")):
                for command, need, words in (
                        ("quick", ("--gguf", "f16.gguf"), "start llama-server -m FILE yourself and use --base-url and --model."),
                        ("sweep", ("--target", "f16.gguf"), "start llama-server -m FILE yourself and give its address and model name as "
                                                            "the target.")):
                    code, out, err = self.call(*need, "--llama-bin", "bin", "--out-dir", "o", *more, command=command)
                    self.assertEqual((code, out), (2, ""))
                    self.assertIn("The decode settings of a GGUF file belong to the text screen and stay fixed", err)
                    self.assertIn(words, err)
                    self.assertFalse(Path("o").exists())


if __name__ == "__main__":
    unittest.main()
