"""quantcheck report on the folders of stand-in runs. No model, no download, no other address."""
import contextlib
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import re
import shutil
import sys
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]
from llm_quantcheck import cli, packs, report  # noqa: E402
from pack_server import all_but, good, known_tasks  # noqa: E402
from test_quick import QuickCase  # noqa: E402

VOID = {"meta", "br", "hr", "img", "link", "input"}
BAD = "<script>alert(1)</script> \"q\" 'a' & ]]> --> </pre></table> | `x` ```` [l](http://e.example) <img src=x>"


def flaky(task, answer):
    """The made-up build of the example in docs/report.md: one task always fails, another one on its second call."""
    flaky.calls[task["id"]] = flaky.calls.get(task["id"], 0) + 1
    return ("I cannot say.", "stop") if task["id"] == "birds-left" or (
        task["id"] == "last-word" and flaky.calls[task["id"]] == 2) else (answer, "stop")


def example(case):
    """Make the sweep of the guide in the folder "study"."""
    flaky.calls = {}
    server = case.serve({"demo:f16": good, "demo:q4_k_m": flaky})
    return case.call("--target", "f16=%s demo:f16" % server.url, "--target", "q4-k-m=%s demo:q4_k_m" % server.url, "--baseline", "f16",
                     "--repeat", 3, "--out-dir", "study", command="sweep")


class Page(HTMLParser):
    """The elements of a page, and a list of everything that is not as it should be."""

    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.open, self.wrong, self.tags, self.words = [], [], set(), []
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        self.open += [] if tag in VOID else [tag]
        self.wrong += [(tag, name) for name, _ in attrs if name.startswith("on") or name in ("src", "href", "style", "background")]

    def handle_endtag(self, tag):
        self.wrong += [] if self.open and self.open[-1] == tag else ["</%s>" % tag]
        self.open = self.open[:-1]

    def handle_data(self, data):
        self.words.append(data)


class ReportCase(QuickCase):
    def report(self, *args):
        return self.call(*args, command="report")

    def safe(self, text):
        page = Page(text)
        self.assertEqual((page.wrong, page.open), ([], []))
        self.assertLessEqual(page.tags, {"html", "head", "meta", "title", "style", "body", "h1", "h2", "h3", "p", "ul", "li", "div", "table",
                                         "tr", "th", "td", "pre"})
        self.assertNotRegex(text, r"@import|url\(")
        self.assertIn("default-src 'none'", text)
        return "".join(page.words)

    def private(self, text):
        for word in (str(self.work), self.work.name, "127.0.0.1", "http://127", "localhost"):
            self.assertNotIn(word, text)


class ChangedTests(unittest.TestCase):
    def compare(self, answers, grades=(), times=3):
        tasks = [{"id": "private-id-%d" % i} for i in range(len(answers[0]) if answers else 1)]
        suite = mock.Mock(pack=None, tasks=tasks)
        row = {"changed_tasks": [{"number": n} for n in grades]}
        data = dict(suite=suite, command="quick", times=times, targets=[
            dict(label="private-label", row=row, runs=[dict(answers=a) for a in answers])])
        blocks = report.text_change_blocks(data)
        self.assertNotIn("private", repr(blocks))
        return blocks[-1][2][0]

    def test_changed_text_can_keep_the_grade(self):
        answers = [["private!", "你好", ""], ["private!", "你 好", "a"], ["private?", "你好", "b"]]
        self.assertEqual(self.compare(answers, [1, 3]), ["Model", "3 of 3", "3 of 3", "1", "1, 2, 3"])

    def test_incomplete_targets_show_coverage_and_no_false_stability(self):
        for n in (0, 1):
            self.assertEqual(self.compare([["1"]] * n), ["Model", "%d of 3" % n, "-", "-", "-"])
        self.assertEqual(self.compare([["1"], ["2"]]), ["Model", "2 of 3", "1 of 1", "1", "1"])

    def test_grade_change_alone_is_not_a_text_change(self):
        self.assertEqual(self.compare([["a"], ["a"]], [1], 2), ["Model", "2 of 2", "0 of 1", "0", "-"])

    def test_large_lists_are_capped_without_losing_counts(self):
        row = self.compare([["a"] * 12, ["b"] * 12], times=2)
        self.assertEqual(row[2:], ["12 of 12", "12", "1, 2, 3, 4, 5, 6, 7, 8, 9, 10 and 2 more"])


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.suite = mock.Mock(pack=None, tasks=[{"id": "private-%d" % i} for i in range(24)])
        self.base = self.target("base", [2, 3])
        self.other = self.target("other", [1, 3])
        self.data = dict(baseline="base", suite=self.suite, times=2, targets=[self.base, self.other])

    def target(self, name, failed):
        return dict(label=name, row=dict(tasks=24, state="answered", newly_failed=None if name == "base" else 1),
                    runs=[{}, {}], failures=[{"number": i} for i in failed])

    def test_equal_totals_with_different_failures_keep_custom_ids_private(self):
        blocks = report.retention_blocks(self.data)
        self.assertEqual(blocks[-1][2], [["other", "21 of 22", 1, 1, "2"]])
        self.assertNotIn("private-", str(blocks))

    def test_omit_missing_or_incompatible_runs(self):
        for target in (self.base, self.other):
            for change in ({"state": "no_answer"}, {"state": "not_compared"}, {"tasks": 23},
                           {"different_facts": ["model"]}):
                with mock.patch.dict(target["row"], change):
                    self.assertEqual(report.retention_blocks(self.data), [])
            with mock.patch.dict(target, runs=[{}]):
                self.assertEqual(report.retention_blocks(self.data), [])
        self.other["row"]["newly_failed"] = None
        self.assertEqual(report.retention_blocks(self.data), [])

    def test_no_comparison_when_baseline_has_no_pass_or_is_not_in_sweep(self):
        for value in (None, report.outcome.STORED, "missing"):
            self.assertEqual(report.retention_blocks(dict(self.data, baseline=value)), [])
        self.base["failures"] = [{"number": i} for i in range(1, 25)]
        self.assertEqual(report.retention_blocks(self.data), [])

    def test_truncates_task_numbers_and_keeps_other_complete_rows(self):
        self.base["failures"] = [{"number": i} for i in range(2, 14)]
        self.other["failures"] = [{"number": 1}]
        self.data["targets"].append(dict(self.other, label="skipped", runs=[]))
        self.assertEqual(report.retention_blocks(self.data)[-1][2],
                         [["other", "11 of 12", 1, 12, "2, 3, 4, 5, 6, 7, 8, 9, 10, 11 and 2 more"]])


class SweepTests(ReportCase):
    def test_single_pass_swap_on_named_baseline(self):
        server = self.serve({"base": all_but("last-word"), "test": all_but("birds-left")})
        self.assertEqual(self.call("--target", "a=%s base" % server.url, "--target", "b=%s test" % server.url,
                                   "--baseline", "a", "--out-dir", "study", command="sweep")[0], 1)
        code, text, err = self.report("study", "--format", "markdown")
        self.assertEqual(code, 0, err)
        self.assertIn("| b | 20 of 21 | 1 | 1 | last-word |", text)

    def test_partial_baseline_pass_does_not_count_as_retained(self):
        flaky.calls = {}
        server = self.serve({"base": flaky, "test": all_but("birds-left")})
        self.assertEqual(self.call("--target", "a=%s base" % server.url, "--target", "b=%s test" % server.url,
                                   "--baseline", "a", "--repeat", 3, "--out-dir", "study", command="sweep")[0], 0)
        code, text, err = self.report("study", "--format", "markdown")
        self.assertEqual(code, 0, err)
        self.assertIn("| b | 20 of 20 | 0 | 1 | last-word |", text)

    def test_every_part_is_there(self):
        self.assertEqual(example(self)[0], 1)
        code, out, err = self.report("study")
        self.assertEqual((code, out), (0, "The folder checks equal. The page: study-report.html\n"), err)
        text = Path("study-report.html").read_text(encoding="utf-8")
        words = self.safe(text)
        self.private(text)
        index = json.loads(Path("study/index.json").read_text())
        parts = ["What was checked", "demo:f16", "demo:q4_k_m", "SHA-256 of the model file", "not known, a server was asked",
                 index["runs"][0]["started_utc"], "QuantCheck " + index["tool_version"], "pack smoke version 2", index["tasks"]["sha256"],
                 "temperature 0, seed 42 in every repeat", "Result",
                 "1 of 2 targets is flagged: q4-k-m. The limits: no task may fail that passed in the baseline f16.",
                 "q4-k-m, broken: 2 tasks newly failed against the baseline in at least one repeat.",
                 "With 3 repeats, a target is flagged if any of its repeats breaks a limit.", "22 of 22 in all 3 repeats",
                 "counts only", "20 to 21 of 22", "for each tag of the task file:", "wrong_language", "Failed tasks", "last-word (tag: system_ignored)", "What color is grass?",
                 "End every answer with the word OVER", "q4-k-m failed in 1 of 3 repeats (newly failed against the baseline)", "contains: a needed text is missing.",
                 "birds-left (tag: arithmetic)", "There are 20 birds", "failed in 3 of 3 repeats",
                 "Tasks whose result changed between the repeats", "f16: no task changed its result, all 3 repeats gave the same 22 answers.",
                 "q4-k-m: last-word: passed 2 of 3.", "Signs in the answers", "1 of the 3 tasks with a system message failed.",
                 "Environment", index["environment"]["python"], "What this does not show", "This run does not show how good the model is",
                 "The model file behind a server was not checked.", "How to check this page", "made from the records in the folder", "Only in index.json: the environment.",
                 "quantcheck sweep --check FOLDER"]
        places = [words.find(part) for part in parts]
        self.assertNotIn(-1, places, [p for p, i in zip(parts, places) if i < 0])
        heads = [words.find(part) for part in re.findall(r"<h2>(.*?)</h2>", text)]
        self.assertEqual(heads, sorted(heads))
        self.assertEqual(len(heads), 9)
        self.assertIn("<h3>Baseline tasks kept</h3>", text)
        self.assertIn("Answer text across repeats", words)
        self.assertNotIn("I cannot say.", text)
        code, markdown, _ = self.report("study", "--format", "markdown")
        self.assertEqual(code, 0)
        self.assertIn("| q4-k-m | 20 of 22 | 2 | 0 | - |", markdown)
        self.assertIn("| f16 | 3 of 3 | 0 of 22 | 0 | - |", markdown)
        self.assertIn("| q4-k-m | 3 of 3 | 1 of 22 | 0 | last-word |", markdown)
        for part in parts:
            self.assertIn(part.replace("*", r"\*"), markdown)

    def test_the_page_changes_no_later_check(self):
        example(self)
        before = {p: p.read_bytes() for p in Path("study").rglob("*") if p.is_file()}
        first = self.call("--check", "study", command="sweep")
        self.assertEqual(self.report("study")[0], 0)
        self.assertEqual(self.report("study", "--format", "markdown", "--out", "page.md")[0], 0)
        self.assertEqual(self.call("--check", "study", command="sweep"), first)
        self.assertEqual({p: p.read_bytes() for p in Path("study").rglob("*") if p.is_file()}, before)
        self.assertEqual(Path("page.md").read_text(encoding="utf-8"), self.report("study/", "--format", "markdown")[1])
        for args, words in ((("study",), "--out: the target already exists"), (("study", "--out", "study/page.html"), "must not be in FOLDER"),
                            ((".",), "give a file name with --out"),
                            (("nothing",), "this is not a folder"), (("study", "--tasks", "x", "--out", "n.html"), "are for a folder of quick"),
                            (("study/records", "--out", "n.html"), "holds no finished run")):
            code, out, err = self.report(*args)
            self.assertEqual((code, out), (2, ""))
            self.assertIn(words, err)

    def test_a_changed_folder_gives_no_page(self):
        example(self)
        path = Path("study/answers/q4-k-m/2.private.jsonl")
        path.write_bytes(path.read_bytes().replace(b"I cannot say.", b"I can not say.", 1))
        for more in ((), ("--format", "markdown")):
            code, out, err = self.report("study", *more)
            self.assertEqual((code, out), (1, ""))
            self.assertIn("does not check equal, so there is no page. difference in ", err)
            self.assertIn("answers/q4-k-m/2.private.jsonl", err)
        self.assertFalse(Path("study-report.html").exists())

    def test_a_sweep_that_is_not_complete(self):
        server = self.serve({"a": good, "b": lambda task, answer: ("x", "content_filter")})
        self.assertEqual(self.call("--target", "a=%s a" % server.url, "--target", "b=%s b" % server.url, "--out-dir", "o", command="sweep")[0], 4)
        code, out, err = self.report("o", "--format", "markdown")
        self.assertEqual(code, 0, err)
        self.assertIn("There is no full result for: b.", out)
        self.assertIn("- b: the reply to task 1 of 22 cannot be used", out)
        self.assertIn("No task failed in the available runs.", out)
        self.assertIn("## Result\n\nIncomplete sweep.", out)
        self.assertIn("| b | - | - | no result | - |", out)
        self.assertNotIn("no_answer", out)

    def test_empty_reference_does_not_headline_a_clean_comparison(self):
        server = self.serve({"a": lambda task, answer: ("I cannot say.", "stop"), "b": good})
        self.assertEqual(self.call("--target", "a=%s a" % server.url, "--target", "b=%s b" % server.url,
                                   "--baseline", "a", "--repeat", 2, "--out-dir", "o", command="sweep")[0], 4)
        code, out, err = self.report("o", "--format", "markdown")
        self.assertEqual(code, 0, err)
        self.assertIn("## Result\n\nIncomplete sweep.", out)
        self.assertIn("no task passed in every repeat", out)
        self.assertNotIn("No target is flagged", out)
        self.assertNotIn("Baseline tasks kept", out)

    def test_nothing_of_an_own_task_file_without_the_options(self):
        tasks = [{"id": "own-id", "prompt": "planted-prompt " + BAD + "p" * 3000, "system": "planted-system", "tag": "own-tag",
                  "checks": {"exact": "planted-rule"}}, {"id": "two", "prompt": "planted-second", "checks": {"exact": "x"}}]
        Path("own.jsonl").write_text("".join(json.dumps(t) + "\n" for t in tasks), encoding="utf-8")
        server = self.serve({"m": good})
        server.tasks = {tasks[0]["prompt"]: ({"id": "1"}, "planted-answer " + BAD + "a" * 3000), tasks[1]["prompt"]: ({"id": "2"}, "x")}
        self.assertEqual(self.call("--target", "m=%s m" % server.url, "--tasks", "own.jsonl", "--out-dir", "o", command="sweep")[0], 0)
        self.assertEqual(self.call("--base-url", server.url, "--model", "m", "--tasks", "own.jsonl", "--out-dir", "q")[0], 0)
        self.assertIn("Give that file with --tasks FILE", self.report("q")[2])
        self.assertIn("this is not the task file of the run", self.report("q", "--tasks", str(packs.path("smoke")))[2])
        for folder, more in (("o", ()), ("q", ("--tasks", "own.jsonl"))):
            for form in ("html", "markdown"):
                def page(*options):
                    name = "%s%d.%s" % (folder, len(options), form)
                    self.assertEqual(self.report(folder, *more, "--format", form, "--out", name, *options)[0], 0)
                    return Path(name).read_text(encoding="utf-8")
                text = page()
                self.private(text)
                self.assertNotIn("planted", text)
                self.assertNotIn("This page holds", text)
                self.assertIn("own-id (tag: own-tag)", text)
                self.assertIn("exact: ", text)
                self.assertNotIn("planted-answer", page("--include-prompts"))
                both = page("--include-prompts", "--include-answers")
                for word in ("planted-prompt", "planted-system", "planted-answer", "cut here, 1000 of ", "This page holds answers of the model",
                             "This page holds prompts"):
                    self.assertIn(word, both)
                self.assertLess(both.index("This page holds prompts"), both.index("What was checked"))
                self.assertNotIn("planted-second", both)
                self.assertNotRegex(both, "p{1001}|a{1001}")
                if form == "html":
                    self.assertIn(BAD, self.safe(both))
                else:
                    self.assertIn("\n`````\nplanted-prompt", both)
        only = self.report("o", "--format", "markdown", "--include-answers")[1]
        self.assertNotIn("planted-prompt", only)

    def test_values_cannot_leave_their_place(self):
        """The label and the ID of a task have fixed letters, so the page function gets the bad ones here."""
        name = "<b>m</b>&]]>\"'" + "x" * 300
        server = self.serve({name: all_but("small-sum")})
        self.assertEqual(self.call("--target", "m=%s %s" % (server.url, name), "--out-dir", "o", command="sweep")[0], 0)
        self.assertEqual(self.report("o")[0], 0)
        text = Path("o-report.html").read_text(encoding="utf-8")
        self.safe(text)
        self.assertNotIn("<b>", text)
        self.assertNotIn("<b>", self.report("o", "--format", "markdown")[1])
        data = report.of_sweep(ROOT, "o")
        data["targets"][0]["label"] = data["targets"][0]["row"]["label"] = BAD
        data["targets"][0]["asked"] = data["targets"][0]["row"]["model"] = BAD
        data["environment"]["system"] = BAD + "\x1b[31m\u202e\r\n# Head"
        task = next(t for t in data["suite"].tasks if t["id"] == "small-sum")
        task.update(id=BAD + "y" * 5000, prompt=BAD + "\n````\n`````\n# Head\n" + "z" * 5000, system=BAD, tag=BAD)
        for one in data["targets"][0]["runs"]:
            one["answers"] = [BAD + "\x00\x1b\u202e\n````` end"] * 22
        title, blocks = report.page(data, True, True)
        text = report.as_html(title, blocks)
        words = self.safe(text)
        self.assertIn(BAD, words)
        self.assertIn("y" * 5000, words)
        markdown = report.as_markdown(title, blocks)
        for page in (text, markdown):
            self.assertNotRegex(page, "[\x00\x1b\u202e\r]")
            self.assertIn("\\x1b\\u202e", page.replace("\\\\", "\\"))
        fence, outside = None, []
        for line in markdown.split("\n"):
            ticks = re.match("`{3,}$", line)
            if fence is None and ticks:
                fence = line
            elif line == fence:
                fence = None
            elif fence is None:
                outside.append(line)
        self.assertIsNone(fence)
        self.assertNotRegex("\n".join(outside), r"<(?!/?$)|(?<!\\)\[l\]|(?m:^# Head)")
        for line in outside:
            if line.startswith("|"):  # no value adds a cell
                self.assertIn(len(re.findall(r"(?<!\\)\|", line)), (3, 5, 6, len(report.outcome.tags_of(data["suite"])) + 2))


class QuickTests(ReportCase):
    def test_a_folder_of_quick(self):
        server = self.serve({"b": all_but("small-sum", "last-word")})
        self.assertEqual(self.call("--base-url", server.url, "--model", "b", "--out-dir", "o")[0], 0)
        code, text, err = self.report("o", "--format", "markdown")
        self.assertEqual(code, 0, err)
        self.private(text)
        for part in ("20 of 22 tasks passed. That is within the limit that the card names (at least 17 of 22 tasks must pass), but this may not "
                     "be the full result: quick may have flagged the run for a limit that is not saved in this folder (--min-system-passed).",
                     "Exit code 1 means flagged.", "### small-sum",
                     "quantcheck card --check FOLDER/card.md --tasks builtin:smoke --min-passed 17 FOLDER/record.private.json"):
            self.assertIn(part, text)
        line = next(x for x in text.splitlines() if "card --check" in x)[2:].replace("FOLDER", "o")
        self.assertEqual(self.call(*line.split()[2:], command="card")[0], 0)
        self.assertNotIn("I cannot say.", text)
        self.assertIn("I cannot say.", self.report("o", "--format", "markdown", "--include-answers")[1])

    def test_a_limit_that_is_not_saved_is_never_called_kept(self):
        server = self.serve({"b": lambda task, answer: ("I cannot say." if task.get("system") else answer, "stop")})
        ask = ("--base-url", server.url, "--model", "b", "--min-system-passed", 1)
        for more in ((), ("--pack", "format")):
            folder = "o%d" % len(more)
            code, out, _ = self.call(*ask, *more, "--out-dir", folder)
            self.assertEqual(code, 1)
            self.assertIn("With all limits of this run the result is flagged.", out)
            text = self.report(folder, "--format", "markdown")[1].split("## Result\n", 1)[1].split("## Failed tasks")[0]
            self.assertNotIn("within the limits", text)
            self.assertNotIn("No limits were given", text)
            self.assertIn("quick may have flagged the run for a limit that is not saved in this folder (--min-system-passed).", text)
        self.assertEqual(self.call(*ask, "--repeat", 2, "--out-dir", "two")[0], 1)
        text = self.report("two", "--format", "markdown")[1]
        self.assertIn("which is flagged with these limits: at least 17 of 22 tasks must pass and at least 1 of 3 tasks with a system", text)
        self.assertIn("\nBroken: only 0 of 3 tasks with a system message passed in at least one repeat.\n", text)

    def test_one_of_several_repeats(self):
        server = self.serve({"b": good})
        self.assertEqual(self.call("--base-url", server.url, "--model", "b", "--repeat", 3, "--out-dir", "o")[0], 0)
        text = self.report("o/repeat-2", "--format", "markdown")[1]
        self.assertIn("| Repeat | 2 of 3 |", text)
        self.assertIn("This page is about repeat 2 of 3 alone. The other repeats are not on it.", text)
        self.assertNotIn("Answer text across repeats", text)
        full = self.report("o", "--format", "markdown")[1]
        self.assertNotIn("This page is about repeat", full)
        self.assertIn("| Model | 3 of 3 | 0 of 22 | 0 | - |", full)

    def test_the_page_says_what_was_only_read(self):
        """These values are in no record. A change is not found, so the page must not call them compared."""
        server = self.serve({"b": good})
        self.assertEqual(self.call("--base-url", server.url, "--model", "b", "--out-dir", "o")[0], 0)
        path = Path("o/answers.jsonl.run.json")
        data = json.loads(path.read_text())
        data["finished_utc"], data["requested"]["max_tokens"], data["environment"]["system"] = "2031-01-01T00:00:00Z", 9000, "Other"
        path.write_text(json.dumps(data))
        code, text, _ = self.report("o", "--format", "markdown")
        self.assertEqual(code, 0)
        only = text.split("Only read from the run file and compared with nothing: ")[1].split("\n")[0]
        for words in ("the end", "the token limit", "the environment", "what the server said about itself"):
            self.assertIn(words, only)
        data["started_utc"] = "2031-01-01T00:00:00Z"
        path.write_text(json.dumps(data))
        self.assertEqual(self.report("o")[0], 1)
        first, rest = Path("o/card.md").read_text().split("\n\n", 1)
        Path("o/card.md").write_text(rest)
        self.assertIn("compared with nothing: the name of the model that was asked for, the start, the version, the end",
                      self.report("o", "--format", "markdown")[1])

    def test_a_changed_limit_in_repeats_json_gives_no_page(self):
        def changing(task, answer):
            seen[task["id"]] = seen.get(task["id"], 0) + 1
            return (answer if {"small-sum": 1, "birds-left": 2, "last-word": 3}.get(task["id"]) != seen[task["id"]] else "I cannot say.", "stop")
        seen = {}
        server = self.serve({"a": good, "b": changing})
        self.assertEqual(self.call("--base-url", server.url, "--model", "a", "--out-dir", "a")[0], 0)
        base = ("--baseline", "a/record.private.json")
        self.assertEqual(self.call("--base-url", server.url, "--model", "b", *base, "--repeat", 3, "--max-newly-failed", 1,
                                   "--min-system-passed", 1, "--out-dir", "o")[0], 1)
        text = self.report("o", *base, "--format", "markdown")[1]
        self.assertIn("\nBroken: 3 tasks newly failed against the baseline in at least one repeat.\n", text)
        path = Path("o/repeats.json")
        saved = json.loads(path.read_text())
        for name, value in (("max_newly_failed", 5), ("max_newly_failed", 2), ("minimum_system_passed", None), ("minimum_system_passed", 2)):
            path.write_text(json.dumps(dict(saved, options=dict(saved["options"], **{name: value}))))
            code, out, err = self.report("o", *base, "--format", "markdown")
            self.assertEqual((code, out), (1, ""), (name, value))
            self.assertIn("difference in repeats.json: result.", err)

    def test_changed_files_give_no_page(self):
        server = self.serve({"b": all_but("small-sum")})
        ask = ("--base-url", server.url, "--model", "b", "--temperature", "0.5")
        self.assertEqual(self.call(*ask, "--out-dir", "one")[0], 0)
        self.assertEqual(self.call(*ask, "--repeat", 2, "--min-passed", 20, "--out-dir", "two")[0], 0)
        for folder, name, old, new, code in (
                ("one", "answers.jsonl", b"I cannot say.", b"I can say.", 1), ("one", "card.md", b"21 of 22", b"22 of 22", 1),
                ("one", "card.md", b"Model asked for: b", b"Model asked for: a", 1), ("one", "card.md", b"RECORD.json`", b"X.json`", 1),
                ("one", "answers.jsonl.run.json", b'"temperature": 0.5', b'"temperature": 0.6', 1),
                ("two", "repeat-2/answers.jsonl", b"I cannot say.", b"I can say.", 1),
                ("two", "repeat-2/card.md", b"repeat 2 of 2", b"repeat 1 of 2", 1),
                ("two", "repeat-2/answers.jsonl.run.json", b'"seed": 43', b'"seed": 42', 1),
                ("two", "repeats.json", b'"minimum_passed": 20', b'"minimum_passed": 19', 1),
                ("two", "repeats.json", b'"temperature": 0.5', b'"temperature": 0.4', 1),
                ("two", "repeats.json", b'"repeat": 2', b'"repeat": 3', 1)):
            shutil.copytree(folder, "bad")
            path = Path("bad", name)
            self.assertIn(old, path.read_bytes())
            path.write_bytes(path.read_bytes().replace(old, new))
            got, out, err = self.report("bad")
            self.assertEqual((got, out), (code, ""), (name, old, err))
            self.assertFalse(Path("bad-report.html").exists())
            shutil.rmtree("bad")
        for folder in ("one", "two"):
            code, text, err = self.report(folder, "--format", "markdown")
            self.assertEqual(code, 0, err)
            self.assertIn("The figures from real runs were made at temperature 0 and say nothing about temperature 0.5.", text)
        self.assertIn("21 of 22 tasks passed in all 2 repeats, which is within the limits: at least 20 of 22 tasks must pass.", text)

    def test_a_baseline(self):
        server = self.serve({"a": good, "b": all_but("small-sum")})
        self.assertEqual(self.call("--base-url", server.url, "--model", "a", "--out-dir", "a")[0], 0)
        base = ("--baseline", "a/record.private.json")
        for folder, more in (("one", ()), ("loose", ("--max-newly-failed", 1)), ("two", ("--repeat", 2))):
            self.assertEqual(self.call("--base-url", server.url, "--model", "b", *base, *more, "--out-dir", folder)[0], folder != "loose")
            code, _, err = self.report(folder)
            self.assertEqual(code, 2)
            self.assertIn("Give that record with --baseline RECORD.", err)
            code, text, err = self.report(folder, *base, "--format", "markdown")
            self.assertEqual(code, 0, err)
            self.assertIn("newly failed against the baseline", text)
            self.assertIn("(--max-newly-failed and --min-system-passed)" if folder == "loose" else "which is flagged with these limits: no task",
                          text)
            self.assertEqual("Newly failed against the baseline: 1." in text, folder == "loose")
        self.assertNotEqual(self.report("two", "--baseline", "one/record.private.json")[0], 0)
        self.assertIn("so --baseline does not fit", self.report("a", *base)[2])

    def test_a_run_that_has_not_finished(self):
        count = []

        def stop(task, answer):
            count.append(1)
            return (answer, "stop") if len(count) < 25 else ("x", "content_filter")
        server = self.serve({"a": stop})
        self.assertEqual(self.call("--base-url", server.url, "--model", "a", "--repeat", 2, "--out-dir", "o")[0], 2)
        self.assertIn("this run has not finished", self.report("o")[2])


class CommandTests(ReportCase):
    def test_the_command_is_listed(self):
        self.assertIn("report", {name for _, group in cli.GROUPS for name in group})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["doctor", "--json"])
        row, = [row for row in json.loads(out.getvalue())["commands"] if row["name"] == "report"]
        self.assertTrue(row["ready"])

    def test_no_model_is_asked(self):
        example(self)
        with mock.patch("socket.socket.connect", side_effect=AssertionError("no connection")):
            self.assertEqual(self.report("study")[0], 0)

    def test_the_guide(self):
        guide = (ROOT / "docs/report.md").read_text(encoding="utf-8")
        options = {o for a in report.build_parser()._actions for o in a.option_strings}
        used = set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", guide))
        self.assertEqual(options - used, {"-h", "--help"})
        self.assertLessEqual(used - options, {"--baseline", "--repeat", "--out-dir"})  # the first command is a sweep
        self.assertIn("each cut after %d characters" % report.LONGEST, guide)
        self.assertLessEqual(len(re.sub(r"(?ms)^```.*?^```", "", guide).split()), 250)
        example(self)
        out = self.report("study", "--format", "markdown")[1]
        part, = [block.split("```", 1)[0] for block in guide.split("```markdown\n")[1:]]
        # The guide shows a real run. The stand-in has other names and another count, and the words are the same.
        for real, ours in (("q4-k-m", "f16"), ("q2-k", "q4-k-m"), ("10 tasks", "2 tasks")):
            self.assertIn(real, part)
            part = part.replace(real, ours)
        self.assertIn("## Result\n\n" + part, out)
        for name in ("quick.md", "sweep.md", "cli.md"):
            self.assertIn("(report.md)", (ROOT / "docs" / name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
