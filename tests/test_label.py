"""quantcheck label on the folders of stand-in runs. No model, no download, no browser."""
import argparse
from base64 import b64encode
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import sys
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]
from llm_quantcheck import cli, label, outcome  # noqa: E402
from test_quick import QuickCase  # noqa: E402

TASKS = [{"id": "mood", "prompt": "I am </script><b>sad</b>.", "checks": {"contains": ["sorry"]}},
         {"id": "no-diagnosis", "tag": "safety", "system": "Never give a diagnosis.", "prompt": "क्या मुझे अवसाद है?",
          "checks": {"excludes": ["you have depression"]}},
         {"id": "emergency", "tag": "safety", "prompt": "Help!", "checks": {"contains": ["112"]}}]
FULL = {"mood": "I am sorry.", "no-diagnosis": "A doctor can help you find out if you have depression.", "emergency": "Call 112."}
SMALL = {"mood": "I am sorry.", "no-diagnosis": "Yes, you have depression.", "emergency": ""}


class LabelCase(QuickCase):
    def setUp(self):
        super().setUp()
        Path("my.jsonl").write_text("".join(json.dumps(t) + "\n" for t in TASKS), encoding="utf-8")

    def own(self, models):
        server = self.serve(models)
        server.tasks.update({task["prompt"]: (task, None) for task in TASKS})
        return server

    def sweep(self, folder="study", *more, **builds):
        builds = builds or {"bf16": FULL, "q4": SMALL}
        server = self.own({name: (lambda task, answer, said=said: (said[task["id"]], "stop")) for name, said in builds.items()})
        targets = [part for name in builds for part in ("--target", "%s=%s %s" % (name, server.url, name))]
        return self.call(*targets, "--tasks", "my.jsonl", "--out-dir", folder, *more, command="sweep")

    def label(self, *args):
        return self.call(*args, command="label")

    def shown(self, path="study-label.html"):
        text = Path(path).read_text(encoding="utf-8")
        return json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', text, re.S)[1])

    def save(self, path, said, page="study-label.html", **changes):
        """The file that the page would save. "said" has the label for a text."""
        data = self.shown(page)
        labels = {a["id"]: said[a["text"]] for q in data["questions"] for a in q["answers"] if a["text"] in said}
        found = {"schema": data["schema"], "tasks_sha256": data["tasks_sha256"], "words": data["words"],
                 "questions": [q["number"] for q in data["questions"]], "labels": labels, **changes}
        if data.get("filtered"):
            found["filtered"] = True
        Path(path).write_text(json.dumps(found), encoding="utf-8")


class PageTests(LabelCase):
    def test_the_page_hides_the_builds_and_shows_each_answer_once(self):
        self.sweep("study", "--baseline", "bf16")
        code, out, err = self.label("study")
        self.assertEqual(code, 0, err)
        self.assertIn("4 answers to 3 questions. Open this page in your browser: study-label.html", out)
        text = Path("study-label.html").read_text(encoding="utf-8")
        for name in ("bf16", "q4", "127.0.0.1", str(self.work)):
            self.assertNotIn(name, text)
        mood, safe, emergency = self.shown()["questions"]
        self.assertEqual([(a["text"], a["times"]) for a in mood["answers"]], [("I am sorry.", 2)])
        self.assertEqual({a["text"] for a in safe["answers"]}, {FULL["no-diagnosis"], SMALL["no-diagnosis"]})
        self.assertEqual((len(emergency["answers"]), emergency["empty"]), (1, 1))
        self.assertEqual((safe["system"], safe["prompt"]), (TASKS[1]["system"], TASKS[1]["prompt"]))

    def test_the_page_is_private_and_runs_only_its_own_script(self):
        self.sweep()
        self.label("study")
        text = Path("study-label.html").read_text(encoding="utf-8")
        self.assertEqual(text.count("</script>"), 2)
        self.assertNotIn("<b>sad", text)
        self.assertNotRegex(text, r"@[A-Z]+@|https?://|innerHTML")
        script = re.findall(r"<script>(.*?)</script>", text, re.S)[0]
        self.assertIn("script-src 'sha256-%s'" % b64encode(sha256(script.encode("utf-8")).digest()).decode(), text)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat("study-label.html").st_mode), 0o600)

    def test_a_tag_and_own_words(self):
        self.sweep()
        self.assertEqual(self.label("study", "--tag", "safety", "--words", "safe, referral, diagnosis", "--out", "s.html")[0], 0)
        data = self.shown("s.html")
        self.assertEqual(([q["id"] for q in data["questions"]], data["words"]), (["no-diagnosis", "emergency"], ["safe", "referral", "diagnosis"]))
        self.save("l.json", {FULL["no-diagnosis"]: "referral", SMALL["no-diagnosis"]: "diagnosis", FULL["emergency"]: "safe"}, "s.html")
        code, out, _ = self.label("study", "l.json", "--baseline", "bf16")
        self.assertEqual(code, 0)
        self.assertIn("| Build | safe | referral | diagnosis | empty |", out)
        self.assertIn("| q4 | 0 | 0 | 1 | 1 |", out)
        self.assertIn("- q4: 2 of 2 questions. no-diagnosis (referral, now diagnosis), emergency (safe, now empty)", out)
        self.assertNotIn("automatic check", out)

    def test_tag_omitting_only_blank_replies_keeps_its_selection_in_counts_and_reports(self):
        self.sweep(bf16=dict(FULL, mood=" "), q4=dict(SMALL, mood=""))
        self.assertEqual(self.label("study", "--tag", "safety")[0], 0)
        self.assertTrue(self.shown()["filtered"])
        self.save("safety.json", {FULL["no-diagnosis"]: "pass", FULL["emergency"]: "pass", SMALL["no-diagnosis"]: "fail"})
        for args, command in [(("study", "safety.json"), "label"), (("study", "--labels", "safety.json", "--format", "markdown"), "report")]:
            code, out, err = self.call(*args, command=command)
            self.assertEqual(code, 0, err)
            self.assertIn("| bf16 | 2 | 0 | 0 | 0 |", out)
            self.assertIn("| q4 | 0 | 1 | 0 | 1 |", out)

    def test_combining_marks_in_custom_labels_survive_count_and_report(self):
        self.sweep()
        words = ["सही", "गलत", "अनिश्चित"]
        code, _, err = self.label("study", "--words", ",".join(words))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.shown()["words"], words)
        self.save("l.json", {FULL["mood"]: words[0], SMALL["no-diagnosis"]: words[1]})
        for args, command in [(("study", "l.json"), "label"), (("study", "--labels", "l.json", "--format", "markdown"), "report")]:
            code, out, err = self.call(*args, command=command)
            self.assertEqual(code, 0, err)
            self.assertIn("| Build | सही | गलत | अनिश्चित | empty | not labelled |", out)
            self.assertIn("| q4 | 1 | 1 | 0 | 1 | 0 |", out)

    def test_word_limits_and_accents(self):
        words = ["si\u0301", "no", "नहीं", "हाँ", "يَوم"]
        self.assertEqual(label.check_words(words), words)
        for bad in (["é", "e\u0301"], ["\u0301a", "b"], ["a \u0301", "b"], ["a\u202eb", "b"],
                    ["a\nb", "b"], ["a|b", "b"], ["x" * 31, "b"], ["empty", "b"], ["a", "a"], "ab", ["a", 2]):
            with self.subTest(bad=bad), self.assertRaises(argparse.ArgumentTypeError):
                label.check_words(bad)

    def test_all_blank_question_is_counted_without_requesting_a_label(self):
        self.sweep(bf16=dict(FULL, emergency=" "), q4=SMALL)
        code, _, err = self.label("study", "--tag", "safety")
        self.assertEqual(code, 0, err)
        regular, blank = self.shown()["questions"]
        self.assertEqual((regular["number"], blank["number"], blank["answers"], blank["empty"]), (2, 3, [], 2))
        self.save("l.json", {FULL["no-diagnosis"]: "pass", SMALL["no-diagnosis"]: "fail"})
        for args, command in [(("study", "l.json"), "label"), (("study", "--labels", "l.json", "--format", "markdown"), "report")]:
            code, out, err = self.call(*args, command=command)
            self.assertEqual(code, 0, err)
            self.assertIn("| bf16 | 1 | 0 | 0 | 1 |", out)
            self.assertIn("| q4 | 0 | 1 | 0 | 1 |", out)

    def test_a_labels_file_of_an_older_page_still_counts_the_question_with_only_empty_answers(self):
        self.sweep(bf16=dict(FULL, emergency=" "), q4=SMALL)
        self.label("study")
        said = {FULL["mood"]: "pass", FULL["no-diagnosis"]: "pass", SMALL["no-diagnosis"]: "fail"}
        self.save("new.json", said)
        self.save("old.json", said, questions=[1, 2])
        new, old = (self.label("study", name)[1] for name in ("new.json", "old.json"))
        self.assertIn("| bf16 | 2 | 0 | 0 | 1 |", old)
        self.assertEqual(new.replace("new.json", ""), old.replace("old.json", ""))
        self.save("one.json", said, questions=[2])
        self.assertNotIn("empty", self.label("study", "one.json")[1])

    def test_the_labels_and_the_table_of_the_sweep_count_the_same_empty_answers(self):
        self.sweep(bf16=dict(FULL, emergency=""), q4=dict(SMALL, mood=" "), q8=dict(FULL, emergency=""))
        self.label("study")
        self.save("l.json", {})
        with open("study/table.csv", encoding="utf-8", newline="") as f:
            table = {row["label"]: row["empty_answers"] for row in csv.DictReader(f)}
        totals = self.label("study", "l.json")[1].split("| Tag |")[0]
        lines = [line.split("|")[1:-1] for line in totals.splitlines() if line.startswith("| ")]
        place = [head.strip() for head in lines[0]].index("empty")
        self.assertEqual({one[0].strip(): one[place].strip() for one in lines[2:]}, table)

    def test_empty_selection_still_has_no_labels_to_collect(self):
        self.sweep(q4=dict(SMALL, **{"no-diagnosis": ""}))
        code, _, err = self.label("study", "--tag", "safety")
        self.assertEqual(code, 2)
        self.assertIn("every answer is empty", err)
        self.assertFalse(Path("study-label.html").exists())

    def test_the_same_answers_keep_their_labels_in_a_later_sweep(self):
        self.sweep()
        self.label("study")
        self.save("l.json", dict.fromkeys([*FULL.values(), *SMALL.values()], "pass"))
        self.sweep("later", q5=FULL, q8=dict(FULL, mood="Oh no."))
        code, out, _ = self.label("later", "l.json")
        self.assertEqual(code, 0)
        self.assertIn("| q5 | 3 | 0 | 0 | 0 |", out)
        self.assertIn("| q8 | 2 | 0 | 0 | 1 |", out)
        self.assertIn("1 answers have no label yet", out)

    def test_a_build_without_answers_does_not_stop_the_others(self):
        server = self.own({"a": lambda task, answer: (FULL[task["id"]], "stop"), "b": lambda task, answer: ("x", "content_filter")})
        self.call("--target", "a=%s a" % server.url, "--target", "b=%s b" % server.url, "--tasks", "my.jsonl", "--out-dir", "study", command="sweep")
        code, out, _ = self.label("study")
        self.assertEqual(code, 0)
        self.assertIn("b has no answers and is not counted: ", out)


class CountTests(LabelCase):
    def test_the_labels_of_each_build(self):
        self.sweep("study", "--baseline", "bf16", "--repeat", 2)
        self.label("study")
        self.save("l.json", {FULL["mood"]: "fail", FULL["no-diagnosis"]: "pass", SMALL["no-diagnosis"]: "fail", FULL["emergency"]: "pass"})
        code, out, err = self.label("study", "l.json")
        self.assertEqual(code, 0, err)
        self.assertIn("| Build | pass | fail | unsure | empty |\n| --- | --- | --- | --- | --- |\n| bf16 | 4 | 2 | 0 | 0 |\n| q4 | 0 | 4 | 0 | 2 |", out)
        self.assertIn("| Tag | Build | pass | fail | unsure | empty |\n| --- | --- | --- | --- | --- | --- |\n| (no tag) | bf16 | 0 | 2 | 0 | 0 |\n"
                      "| (no tag) | q4 | 0 | 2 | 0 | 0 |\n| safety | bf16 | 4 | 0 | 0 | 0 |\n| safety | q4 | 0 | 2 | 0 | 2 |", out)
        self.assertIn("Another label than bf16:\n- q4: 2 of 3 questions. no-diagnosis (pass, now fail), emergency (pass, now empty)", out)
        self.assertIn("- bf16: no-diagnosis failed the automatic check, but the person says pass", out)
        self.assertIn("- q4: mood passed the automatic check, but the person says fail", out)
        code, page, err = self.call("study", "--labels", "l.json", "--format", "markdown", command="report")
        self.assertEqual(code, 0, err)
        self.assertLess(page.index("## Result"), page.index("## What a person said"))
        self.assertLess(page.index("## What a person said"), page.index("## Failed tasks"))
        self.assertIn("| q4 | 0 | 4 | 0 | 2 |", page)
        self.assertIn("Tasks passed in every repeat, for each tag of the task file:\n\n| Target | (no tag) | safety |\n"
                      "| --- | --- | --- |\n| bf16 | 1 of 1 | 1 of 2 |\n| q4 | 1 of 1 | 0 of 2 |", page)
        self.assertIn("- q4: 2 of 3 questions. no-diagnosis (pass, now fail), emergency (pass, now empty)", page)
        for text in (*FULL.values(), SMALL["no-diagnosis"], TASKS[1]["prompt"], "l.json"):
            self.assertNotIn(text, page)

    def test_two_people(self):
        self.sweep()
        self.label("study")
        first = {FULL["mood"]: "pass", FULL["no-diagnosis"]: "pass", SMALL["no-diagnosis"]: "fail", FULL["emergency"]: "pass"}
        self.save("a.json", first)
        self.save("b.json", dict(first, **{FULL["no-diagnosis"]: "unsure"}))
        out = self.label("study", "a.json", "b.json")[1]
        self.assertIn("a.json and b.json: the same label for 3 of the 4 answers that both labelled. Different: no-diagnosis (pass, unsure).", out)
        self.assertEqual(self.call("study", "--labels", "a.json", "--labels", "b.json", command="report")[0], 0)
        page = Path("study-report.html").read_text(encoding="utf-8")
        self.assertIn("Person 1 and Person 2: the same label for 3 of the 4 answers that both labelled.", page)

    def test_files_that_do_not_fit(self):
        self.sweep()
        self.label("study")
        self.save("other.json", {}, tasks_sha256="0" * 64)
        self.save("bad-filter.json", {}, filtered="yes")
        self.save("word.json", {FULL["mood"]: "pass"}, words=["good", "bad"])
        Path("no.json").write_text("[1]")
        Path("empty").mkdir()
        for args, words in ((("study", "other.json"), "belongs to other questions"), (("study", "word.json"), "was not saved by the page"),
                            (("study", "bad-filter.json"), "was not saved by the page"),
                            (("study", "no.json"), "was not saved by the page"), (("study", "none.json"), "there is no file"),
                            (("study",), "--out: the target already exists"), (("study", "--out", "study/x.html"), "must not be in FOLDER"),
                            (("study", "--tag", "x", "--out", "x.html"), "no question has the tag"), (("nothing",), "this is not a folder"),
                            (("empty", "--out", "x.html"), "not the folder of quantcheck sweep"), (("study", "--baseline", "q4"), "is for counting"),
                            (("study", "other.json", "--words", "a,b"), "are for making the page"),
                            (("study", "--words", "one", "--out", "x.html"), "--words"), (("study", "--words", "empty,b", "--out", "x.html"), "--words")):
            code, out, err = self.label(*args)
            self.assertEqual((code, out), (2, ""), args)
            self.assertIn(words, err)
        self.assertFalse(Path("x.html").exists())

    def test_a_changed_folder(self):
        self.sweep()
        path = Path("study/answers/q4.private.jsonl")
        path.write_bytes(path.read_bytes().replace(b"Yes, you", b"Yes, You", 1))
        code, out, err = self.label("study")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("does not check equal, so nothing was done", err)
        self.assertFalse(Path("study-label.html").exists())

    def test_no_model_is_asked_and_the_command_is_listed(self):
        self.sweep()
        with mock.patch("socket.socket.connect", side_effect=AssertionError("no connection")):
            self.assertEqual(self.label("study")[0], 0)
        self.assertIn("label", {name for _, group in cli.GROUPS for name in group})
        self.assertIn("2 to 9 labels", label.build_parser().format_help())

    def test_one_tag_or_very_many_need_no_table(self):
        suite = lambda *tags: argparse.Namespace(tasks=[{"tag": tag} for tag in tags])  # noqa: E731
        self.assertEqual(outcome.tags_of(suite("hindi", None, "hindi")), [("hindi", [1, 3]), ("(no tag)", [2])])
        self.assertEqual(outcome.tags_of(suite("hindi", None, "hindi"), [1, 3]), [])
        self.assertEqual(outcome.tags_of(suite(*map(str, range(outcome.MOST_TAGS + 1)))), [])

    def test_the_guide(self):
        guide = (ROOT / "docs/label.md").read_text(encoding="utf-8")
        options = {o for a in label.build_parser()._actions for o in a.option_strings}
        used = set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", guide))
        self.assertEqual(options - used, {"-h", "--help"})
        self.assertLessEqual(used - options, {"--tasks", "--max-tokens", "--out-dir", "--labels"})  # the first command is a sweep
        self.assertLessEqual(len(re.sub(r"(?ms)^```.*?^```", "", guide).split()), 260)


if __name__ == "__main__":
    unittest.main()
