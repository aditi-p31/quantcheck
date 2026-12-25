"""Exercise the public translation workflow with a local stand-in, without a model or downloads."""
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "src")]
from llm_quantcheck import flicker, packs, report  # noqa: E402
from pack_answers import PERFECT  # noqa: E402
from pack_server import good  # noqa: E402
from test_label import LabelCase  # noqa: E402
from test_repeat import Stopping  # noqa: E402

PARTIAL = "partial-zh-2"
ADDITION = "LunaCore将于5月12日在美国等8个国家发布。"


def adds_a_country(task, answer):
    """Only the middle caption names a country the source never gave."""
    return (ADDITION if task["id"] == PARTIAL else answer, "stop")


class RevisionTests(unittest.TestCase):
    def test_selected_sequences_can_have_different_lengths_and_interleave(self):
        suite = type("Custom", (), {"tasks": [{}] * 6})()
        run = dict(answers=["🛤", "a", "🛤 4", "🛤 5", "excl", "ab"], failures=[])
        partial = dict(answers=["abc", "", None, "def", "x", "abc"],
                       failures=[dict(number=3, codes=["truncated"])])
        data = dict(suite=suite, times=2, command="sweep",
                    targets=[dict(label="a", runs=[run, partial]), dict(label="b", runs=[])])
        table = report.caption_blocks(data, ["1,3,4", "2,6"])[2]
        self.assertEqual(table[2], [["a", "1, 3, 4", "2 of 4", "1", "1"],
                                    ["a", "2, 6", "1 of 2", "0", "0"],
                                    ["b", "1, 3, 4", "0 of 4", "-", "-"],
                                    ["b", "2, 6", "0 of 2", "-", "-"]])

    def test_reject_broken_or_repeated_positions(self):
        suite = type("Custom", (), {"tasks": [{}] * 5})()
        for group in ("", "1", "2,2", "3,1", "0,1", "1,6", "1,٢", "01,2", "1,+2", "1,a", "1,,2",
                      "1, 2", "1,2,", "1," + "9" * 5000):
            with self.subTest(group=group[:20]), self.assertRaises(report.Stop):
                report.caption_groups(suite, [group])
        with self.assertRaises(report.Stop):
            report.caption_groups(suite, ["1,3", "2,3,4"])

    def test_caption_names_and_answers_on_an_ascii_terminal(self):
        with mock.patch.object(sys, "stdout", encoding="ascii"):
            self.assertEqual(flicker.display_name("旅"), r"\u65c5")
            self.assertEqual(flicker.visible("旅。"), r'"\u65c5\u3002"')
            self.assertEqual(flicker.visible("a\x1bb"), '"a?b"')
        with mock.patch.object(sys, "stdout", encoding="utf-8"):
            self.assertEqual(flicker.display_name("旅"), "旅")
            self.assertEqual(flicker.visible("旅。"), '"旅。"')

    def test_count_only_replaced_suffixes_in_each_run(self):
        runs = [dict(answers=[" 你", "你好", "你 好 "], failures=[]),
                dict(answers=["CA", "CA1", "CA"], failures=[])]
        self.assertEqual(report.caption_counts(report.caption_runs(runs), [0, 1, 2]), (4, 2, 2))
        runs[1]["answers"] = ["RX-51", "rx-51", "rx-51"]
        self.assertEqual(report.caption_counts(report.caption_runs(runs), [0, 1, 2]), (4, 2, 6))

    def test_revisions_ignore_trailing_punctuation_but_keep_internal_edits(self):
        for before, after, lost in ((" El río. ", "El río subió", 0), ("河水。", "河水上涨", 0),
                                    ("Wait…", "Wait!", 0), ("A, B!", "A B?", 3), ("店名。", "店内", 1)):
            with self.subTest(before=before):
                self.assertEqual(report.caption_counts([([before, after], set())], [0, 1]),
                                 (1, int(bool(lost)), lost))

    def test_skips_both_sides_of_an_incomplete_middle_reply(self):
        for reason in ("invalid_answer", "empty_answer", "invalid_finish", "truncated"):
            run = dict(answers=["abc", None, "def"], failures=[dict(number=2, codes=[reason])])
            self.assertEqual(report.caption_counts(report.caption_runs([run]), [0, 1, 2]), (0, 0, 0))
        run = dict(answers=["abc", "abc", "def"], failures=[dict(number=2, codes=["contains"])])
        self.assertEqual(report.caption_counts(report.caption_runs([run]), [0, 1, 2]), (2, 1, 3))


class LiteralTests(unittest.TestCase):
    def test_extended_numbers_and_repeated_placeholders(self):
        for token, changed in [("RX-51", "RX-510"), ("12", "112"), ("12", "120"), ("8", "１８8"),
                               ("07:05", "07:050"), ("INV-69", "INV-69٣"), ("2027-04-09", "2027-04-091")]:
            task = dict(prompt="Keep " + token, checks={"contains": [token]})
            self.assertEqual(report.literal_risks(task, changed), (True, False, False))
            for normal in (token, token + ".", "abc" + token + "日", changed + " and " + token):
                self.assertEqual(report.literal_risks(task, normal), (False, False, False), normal)
        for name in ("{n}", "{name}", "{_slot2}"):
            task = dict(prompt="Use " + name, checks={"contains": [name]})
            self.assertEqual(report.literal_risks(task, name + " " + name), (False, True, False))
            self.assertEqual(report.literal_risks(task, name), (False, False, False))

    def test_no_warning_for_a_missing_or_ambiguous_source_literal(self):
        for prompt, term, text in [("Convert 9 to text", "12", "120"), ("8 plus 8", "8", "88"),
                                   ("18", "8", "18"), ("{a} and {a}", "{a}", "{a}{a}"),
                                   ("x", "x", "xx"), ("Line 7", " 7", " 7")]:
            self.assertEqual(report.literal_risks(dict(prompt=prompt, checks={"contains": [term]}), text),
                             (False, False, False), (prompt, term, text))

    def test_all_matching_positions_including_overlaps(self):
        for term in ("1.1", "１.１", "١.١"):
            d = term[0]
            task = dict(prompt=term, checks={"contains": [term]})
            self.assertFalse(any(report.literal_risks(task, d + term + "." + d)))
            self.assertTrue(report.literal_risks(task, d + term + "." + d + d)[0])
            task["prompt"] = term + "." + d
            self.assertFalse(any(report.literal_risks(task, d + term)))

    def test_extra_braces_can_change_a_placeholder(self):
        task = dict(prompt="{name} {count}", checks={"contains": ["{name}", "{count}"]})
        for answer in ("{{name}} {count}", "{name}} {count}", "{name} {{count}"):
            self.assertEqual(report.literal_risks(task, answer), (False, True, False))
        for answer in ("{name}{count}", "{x} {name} {count} {}", "{count} {name}"):
            self.assertFalse(any(report.literal_risks(task, answer)))
        task["prompt"] = "Already {{name}} {count}"
        self.assertFalse(any(report.literal_risks(task, "{{name}} {count}")))

    def test_repeated_terms_need_distinct_source_spans(self):
        for prompt, terms, review in [
                ("東京駅 and 新大阪", ["東京駅", "新大阪"], True),
                ("Hello world", ["world", "Hello"], True),
                ("Token", ["Token", "Token"], False),
                ("Token", ["Token", "oke"], False),
                ("Hello", ["Hel", "llo"], False),
                ("An apple", ["An", "apple"], False),
                ("One One Two", ["One", "Two"], False)]:
            task = dict(prompt=prompt, checks={"contains": terms})
            self.assertEqual(report.literal_risks(task, prompt + " " + prompt), (False, False, review))
            self.assertFalse(any(report.literal_risks(task, prompt)))

    def test_reports_only_passes_and_lists_at_most_ten_numbers(self):
        task = dict(id="private_id", prompt="Use {who} and RX-51", checks={"contains": ["{who}", "RX-51"]})
        suite = type("Custom", (), {"pack": None, "tasks": [task] * 13})()
        run = dict(answers=["{who}{who} RX-510"] * 13, failures=[{"number": 1}])
        data = dict(command="sweep", suite=suite, targets=[dict(label="A", runs=[run, run]), dict(label="B", runs=[])])
        result = report.literal_blocks(data)
        self.assertEqual(result[-1][2], [["A", "24", "24", "0", "2, 3, 4, 5, 6, 7, 8, 9, 10, 11 and 2 more"]])
        for text in ("private_id", "{who}", "RX-51"):
            self.assertNotIn(text, str(result))
        run["failures"] = [{"number": i} for i in range(1, 14)]
        self.assertEqual(report.literal_blocks(data), [])



class CustomCaptionTests(LabelCase):
    def setUp(self):
        super().setUp()
        self.tasks = [dict(id=name, prompt="Private " + str(i), checks={"contains": ["ok"]})
                      for i, name in enumerate(("a,b", "--abc", "🌍", "a b", "旅"))]
        self.file = "caption.jsonl"
        Path(self.file).write_text("".join(json.dumps(t) + "\n" for t in self.tasks), encoding="utf-8")
        self.local = self.serve({"custom": good})
        answers = ["ok", "ok train", "ok trip", "ok 42", "ok 420"]
        self.local.tasks.update({t["prompt"]: (t, a) for t, a in zip(self.tasks, answers)})

    def test_custom_repeated_quick_and_sweep_do_not_expose_text(self):
        for command, args, later in (
                ("quick", ["--base-url", self.local.url, "--model", "custom"], ["--tasks", self.file]),
                ("sweep", ["--target", "a=%s custom" % self.local.url], [])):
            code, out, err = self.call(*args, "--tasks", self.file, "--out-dir", command, "--repeat", 2,
                                       "--min-passed", 5, command=command)
            self.assertEqual(code, 0, err + out)
            code, md, err = self.call(command, *later, "--format", "markdown", command="report")
            self.assertEqual(code, 0, err)
            self.assertNotIn("Caption revisions", md)
            selected = [command, *later, "--caption-sequence", "1,2,3", "--caption-sequence", "4,5"]
            code, page, err = self.call(*selected, "--format", "markdown", command="report")
            self.assertEqual(code, 0, err)
            self.assertIn("| 1, 2, 3 | 4 of 4 | 2 | 6 |", page)
            self.assertIn("| 4, 5 | 2 of 2 | 0 | 0 |", page)
            self.assertEqual(self.call(*selected, command="report")[0], 0)
            html = Path(command + "-report.html").read_text(encoding="utf-8")
            self.assertIn("1, 2, 3", html)
            command_text = "quantcheck report FOLDER" + (" --tasks TASKS.jsonl" if later else "")
            command_text += " --caption-sequence 1,2,3 --caption-sequence 4,5"
            self.assertIn(command_text + " --format markdown", page)
            self.assertIn(command_text, html)
            self.assertEqual(html.count("quantcheck report FOLDER"), 1)
            self.assertNotIn("--caption-sequence", md)
            for secret in (self.file, "Private 0", "ok trip", "--abc", "a,b", "🌍"):
                self.assertNotIn(secret, html + page)
            self.assertEqual(self.call(command, *later, "--format", "markdown", command="report")[1], md)
        self.assertEqual(self.local.chats(), 20)

    def test_replay_options_preserve_order_and_baseline(self):
        data = dict(command="quick", suite=type("Suite", (), {"pack": None})(), baseline="stored",
                    check=["check", "report"])
        self.assertEqual(report.report_steps(data, ["4,5", "1,3"], True, True, 0, True),
                         ["check", "quantcheck report FOLDER --tasks TASKS.jsonl --baseline BASELINE.json"
                          " --caption-sequence 4,5 --caption-sequence 1,3 --include-prompts"
                          " --include-answers --format markdown"])
        self.assertEqual(data["check"], ["check", "report"])
        data.update(command="sweep", check=["check"])
        self.assertEqual(report.report_steps(data, ["2,3"], False, False, 2, False),
                         ["check", "quantcheck report FOLDER --caption-sequence 2,3"
                          " --labels LABELS1.json --labels LABELS2.json"])

    def test_option_error_writes_no_report(self):
        args = ["--base-url", self.local.url, "--model", "custom", "--tasks", self.file, "--out-dir", "trial"]
        code, out, err = self.call(*args)
        self.assertEqual(code, 0, out + err)
        code, out, err = self.call("trial", "--tasks", self.file, "--caption-sequence", "1,secret", command="report")
        self.assertEqual(code, 2, out + err)
        self.assertIn("--caption-sequence", err)
        self.assertNotIn("secret", err + out)
        self.assertFalse(Path("trial-report.html").exists())


class TranslationTests(LabelCase):
    details = False

    def setUp(self):
        super().setUp()
        lines = packs.path("translation").read_text(encoding="utf-8").splitlines()
        self.tasks = [json.loads(line) for line in lines]
        self.server = self.serve({"reference": good, "candidate": adds_a_country})

    def test_flicker_and_report_on_the_same_caption_answers(self):
        for command, args, later in (
                ("quick", ["--base-url", self.server.url, "--model", "reference"], ["--tasks", "builtin:translation"]),
                ("sweep", ["--target", "a=%s reference" % self.server.url], [])):
            code, out, err = self.call(*args, "--pack", "translation", "--out-dir", command, command=command)
            self.assertEqual(code, 0, out + err)
            code, out, err = self.call(command, *later, "--max-rewritten", "3", command="flicker")
            self.assertEqual(code, 0, out + err)
            self.assertRegex(out, r"partial-zh-1 +2 of 2")
            self.assertRegex(out, r"partial-en-1 +1 of 2")
            self.assertEqual(self.call(command, *later, "--max-rewritten", "2", command="flicker")[0], 1)
            code, md, err = self.call(command, *later, "--format", "markdown", command="report")
            self.assertEqual(code, 0, err)
            # Two replaced Chinese suffixes of two characters each, ignoring final full stops.
            self.assertIn("| English to Chinese | 2 of 2 | 2 | 4 |", md)
            self.assertIn("| Spanish to English | 2 of 2 | 1 | 12 |", md)
        self.assertEqual(self.server.chats(), 60)

    def test_the_same_mistake_twice_and_an_explicit_limit_on_replay(self):
        code, out, err = self.call("--base-url", self.server.url, "--model", "candidate", "--pack", "translation",
                                   "--repeat", 2, "--show-answers", "--out-dir", "preview", "--json", "summary.json")
        self.assertEqual(code, 0, out + err)
        self.assertIn(ADDITION, out)
        summary = json.loads(Path("summary.json").read_text(encoding="utf-8"))
        self.assertEqual((summary["pack"], summary["pack_version"]), ("translation", 1))
        self.assertEqual(summary["tasks_sha256"], packs.sha256("translation"))
        self.assertIsNone(summary["limits"]["minimum_passed"])
        target, = summary["targets"]
        self.assertEqual((target["passed"], target["tasks"], target["identical_answers"]), (29, 30, True))
        failure, = target["failures"]
        self.assertEqual((failure["task"], failure["failed_in"], failure["codes"]), (PARTIAL, [1, 2], ["excludes"]))
        # Each partial is translated independently. No earlier turn or answer key goes to the model.
        messages = [[{"role": "system", "content": t["system"]}] if t.get("system") else [] for t in self.tasks]
        for turns, task in zip(messages, self.tasks):
            turns.append({"role": "user", "content": task["prompt"]})
        self.assertEqual([body["messages"] for body in self.server.bodies], messages * 2)
        self.assertEqual(self.call("preview", command="report")[0], 0)
        page = Path("preview-report.html").read_text(encoding="utf-8")
        self.assertIn("Caption revisions", page)
        self.assertIn("4 of 4", page)
        self.assertNotIn(ADDITION, page)
        for limit, status in ((29, 0), (30, 1)):
            code, out, err = self.call("--tasks", "builtin:translation", "--replay", "preview/repeat-1/record.private.json",
                                       "--min-passed", limit, command="text")
            self.assertEqual((code, json.loads(out)["passed"]), (status, 29), err)
        self.assertEqual(self.server.chats(), 60)

    def test_sweep_flags_one_new_addition_and_supports_blind_review(self):
        code, out, err = self.call("--target", "old=%s reference" % self.server.url,
                                   "--target", "new=%s candidate" % self.server.url, "--baseline", "old",
                                   "--pack", "translation", "--out-dir", "study", "--json", "comparison.json", command="sweep")
        self.assertEqual(code, 1, out + err)
        baseline, candidate = json.loads(Path("comparison.json").read_text(encoding="utf-8"))["targets"]
        self.assertEqual((baseline["passed"], candidate["newly_failed"], candidate["result"]), (30, 1, "flagged"))
        self.assertEqual(Path("study/tasks.jsonl").read_bytes(), packs.path("translation").read_bytes())
        self.assertEqual(self.call("--check", "study", command="sweep")[0], 0)
        self.assertEqual(self.call("study", command="report")[0], 0)
        report = Path("study-report.html").read_text(encoding="utf-8")
        self.assertIn("pack translation version 1", report)
        self.assertIn("Caption revisions", report)
        self.assertIn("2 of 2", report)
        self.assertIn(PARTIAL, report)
        self.assertNotIn(ADDITION, report)
        code, out, err = self.label("study", "--tag", "translation-partial", "--words", "faithful,added,uncertain")
        self.assertEqual(code, 0, out + err)
        shown = {q["id"]: q for q in self.shown()["questions"]}
        self.assertEqual(set(shown), {t["id"] for t in self.tasks if t["tag"] == "translation-partial"})
        answers = shown[PARTIAL]["answers"]
        self.assertEqual({a["text"] for a in answers}, {PERFECT["translation"][PARTIAL], ADDITION})
        page = Path("study-label.html").read_text(encoding="utf-8")
        self.assertNotIn(self.server.url, page)
        self.assertNotIn("candidate", page)
        self.assertEqual(self.server.chats(), 60)

    def test_sweep_created_before_the_translation_pack(self):
        Path("old.jsonl").write_bytes(packs.path("translation").read_bytes())
        args = ("--target", "new=%s candidate" % self.server.url, "--tasks", "old.jsonl", "--out-dir", "study")
        with mock.patch.object(packs, "find", return_value=None):
            code, out, err = self.call(*args, command="sweep")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(self.label("study")[0], 0)
        index = Path("study/index.json")
        first = json.loads(index.read_text())["tasks"]
        self.assertIsNone(first["pack"])
        page = Path("study-label.html")
        original = page.read_bytes()
        page.unlink()
        code, out, err = self.call("--check", "study", command="sweep")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.label("study")[0], 0)
        self.assertEqual(page.read_bytes(), original)
        self.assertEqual(self.call("study", command="report")[0], 0)
        html = Path("study-report.html").read_text(encoding="utf-8")
        self.assertIn("own task file", html)
        self.assertNotIn("LunaCore", html)
        self.assertEqual(self.call(*args, command="sweep")[0], 0)
        self.assertEqual(self.server.chats(), 30)
        self.assertEqual(json.loads(index.read_text())["tasks"], first)
        self.assertEqual(self.call("--check", "study", command="sweep")[0], 0)
        old = json.loads(index.read_text())
        for name, value in (("pack_version", 1), ("count", 31), ("sha256", "f" * 64), ("pack", "smoke")):
            index.write_text(json.dumps(dict(old, tasks={**first, name: value})))
            self.assertNotEqual(self.call("--check", "study", command="sweep")[0], 0, name)

    def test_resume_custom_repeats_after_installing_the_pack(self):
        Path("old.jsonl").write_bytes(packs.path("translation").read_bytes())
        server = self.serve({"slow": Stopping(32)})
        args = ("--model", "slow", "--base-url", server.url, "--tasks", "old.jsonl", "--repeat", 2, "--out-dir", "o")
        with mock.patch.object(packs, "find", return_value=None):
            code, out, err = self.call(*args)
            self.assertEqual((code, server.chats()), (2, 32), out + err)
        index = Path("o/repeats.json")
        first = json.loads(index.read_text())["tasks"]
        self.assertIsNone(first["pack"])
        code, out, err = self.call(*args)
        self.assertEqual((code, server.chats()), (0, 61), out + err)
        self.assertEqual(json.loads(index.read_text())["tasks"], first)
        self.assertIn("repeat 1 of 2: skipped", err)
        self.assertIn("--tasks FILE", self.call("o", command="report")[2])
        self.assertIn("this is not the task file", self.call("o", "--tasks", "builtin:smoke", command="report")[2])
        code, out, err = self.call("o", "--tasks", "old.jsonl", command="report")
        self.assertEqual(code, 0, out + err)
        html = Path("o-report.html").read_text(encoding="utf-8")
        self.assertIn("own task file", html)
        self.assertNotIn("LunaCore", html)
        damaged = json.loads(index.read_text())
        del damaged["tasks"]["pack_version"]
        index.write_text(json.dumps(damaged))
        self.assertNotEqual(self.call("o", "--tasks", "old.jsonl", "--out", "bad.html", command="report")[0], 0)
        self.assertFalse(Path("bad.html").exists())


    def test_passing_substrings_can_still_need_review(self):
        def misleading(task, answer):
            return answer.replace("RX-51", "RX-510").replace("{name}", "{name}{name}"), "stop"
        server = self.serve({"candidate": misleading})
        for command, args in (("quick", ["--model", "candidate", "--base-url", server.url]),
                              ("sweep", ["--target", "build=%s candidate" % server.url])):
            code, text, err = self.call(*args, "--pack", "translation", "--repeat", 2, "--min-passed", 30,
                                        "--out-dir", command, command=command)
            self.assertEqual(code, 0, text + err)
            code, md, err = self.call(command, "--format", "markdown", command="report")
            self.assertEqual(code, 0, err)
            self.assertIn("Passing answers to review", md)
            self.assertIn("| 6 | 2 | 0 | partial-en-1, partial-en-2, partial-en-3, format-de-slots |", md)
            self.assertNotIn("RX-510", md)
            self.assertNotIn("{name}{name}", md)
            self.assertIn("No task failed.", md)
            self.assertEqual(self.call(command, command="report")[0], 0)
            self.assertIn("Passing answers to review", Path(command + "-report.html").read_text(encoding="utf-8"))
        self.assertEqual(server.chats(), 120)


    def test_revision_table_requires_a_complete_unedited_group(self):
        raw = packs.path("translation").read_bytes().splitlines(keepends=True)
        group = b"".join(raw[:3])
        for name, payload in (("complete", group), ("missing", raw[0] + raw[2]),
                              ("changed", group.replace(b"partial-zh-2", b"private-id"))):
            tasks = name + ".jsonl"
            Path(tasks).write_bytes(payload)
            code, out, err = self.call("--base-url", self.server.url, "--model", "candidate",
                                       "--tasks", tasks, "--out-dir", name)
            self.assertEqual(code, 0, out + err)
            code, out, err = self.call(name, "--tasks", tasks, "--format", "markdown",
                                       "--out", name + ".md", command="report")
            self.assertEqual(code, 0, out + err)
            page = Path(name + ".md").read_text(encoding="utf-8")
            self.assertEqual("Caption revisions" in page, name == "complete")
            self.assertNotIn("Spanish to English", page)
            # Existing reports identify failed custom tasks by ID and tag.
            # An edited identifier must not silently pick up bundled caption analysis.
            self.assertEqual("private-id" in page, name == "changed")
            self.assertNotIn(ADDITION, page)
            self.assertNotIn("LunaCore", page)


if __name__ == "__main__":
    unittest.main()
