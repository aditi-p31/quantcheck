"""The bundled task packs, graded only through the command line of the text screen. No model gave any answer here."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]
from llm_quantcheck import card, cli, outcome, packs  # noqa: E402
from pack_answers import BROKEN, PERFECT, RIGHT, TRANSLATION_ALTERNATIVES, WRONG, lines  # noqa: E402

NAMES = ("smoke", "format", "translation")


class PackCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()

    def call(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main([str(a) for a in args])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def tasks(self, name):
        return [json.loads(line) for line in packs.path(name).read_text(encoding="utf-8").splitlines()]

    def grade(self, name, answer):
        """The names of the tasks that pass, from the text screen's own report and JUnit file."""
        path, record = self.work / "answers.jsonl", self.work / "record"
        path.write_bytes(lines(self.tasks(name), answer))
        if record.exists():
            record.unlink()
        code, found, err = card.ask(ROOT, outcome.SCREEN, "--tasks", packs.path(name), "--answers", path, "--save", record)
        self.assertEqual((code, found["status"]), (0, "measured"), (found, err))
        suite = outcome.Suite(ROOT, packs.path(name))
        _, failures = outcome.judge(ROOT, suite, record)
        failed = {f["task"] for f in failures}
        self.assertEqual(len(failed), found["failed"])
        return {t["id"] for t in self.tasks(name)} - failed


class ContentTests(PackCase):
    def test_a_perfect_file_passes_every_task(self):
        for name in NAMES:
            ids = {t["id"] for t in self.tasks(name)}
            self.assertEqual(set(PERFECT[name]), ids)
            self.assertEqual(self.grade(name, lambda t: (PERFECT[name][t["id"]], "stop")), ids)

    def test_translation_alternatives_and_cut_off_replies(self):
        alternatives = TRANSLATION_ALTERNATIVES
        expected = {t["id"] for t in self.tasks("translation") if "exact" not in t["checks"]}
        self.assertEqual(set(alternatives), expected)
        for task_id, text in alternatives.items():
            self.assertNotEqual(text, PERFECT["translation"][task_id])
        self.assertEqual(self.grade("translation", lambda t: (alternatives.get(t["id"], ""), "stop")), expected)
        self.assertEqual(self.grade("translation", lambda t: (PERFECT["translation"][t["id"]], "length")), set())

    def test_translation_guards_near_matches_and_unfinished_captions(self):
        examples = {
            "partial-zh-1": ["LunaCore将于5月12日在8个国家发布。"],
            "partial-zh-2": ["LunaCore将于8月12日发布。", "LunaCore将于5月12日在18个国家发布。",
                             "LunaCore将于5月12日在80个国家发布。", "LunaCore将于5月12日在8个国家发布，其中包括法国。"],
            "partial-en-2": ["The train RX-51 leaves from Madrid", "The train RX-51 departs from Paris at 18:40."],
            "entity-es-contact": ["Envía un correo a <notteam+eu@example.org>.", "Envía un correo a <team+eu@example.org.uk>."],
            "number-fr-price": ["Le prix est de 142.50 EUR."],
            "number-en-discount": ["All items: 215% off"],
            "number-de-time": ["Der Zug leaves at 07:05 UTC.", "Der Zug fährt um 107:05 UTC ab."],
            "number-es-temp": ["La temperatura es de 12 °C."],
            "number-en-date": ["The deadline is 12027-04-09."],
            "polarity-en-unpaid": ["Paid"],
        }
        for n in range(max(map(len, examples.values()))):
            incorrect = {key: values[n] for key, values in examples.items() if n < len(values)}
            passed = self.grade("translation", lambda t: (incorrect.get(t["id"], PERFECT["translation"][t["id"]]), "stop"))
            self.assertEqual(passed, set(PERFECT["translation"]) - set(incorrect))

    def test_translation_caption_groups_use_growing_sources_and_fixed_instructions(self):
        tasks = self.tasks("translation")
        for language in ("en", "zh"):
            group = [t for t in tasks if t["id"].startswith("partial-" + language + "-")]
            self.assertEqual([t["id"] for t in group], ["partial-%s-%d" % (language, n) for n in range(1, 4)])
            self.assertEqual(len({t["system"] for t in group}), 1)
            for earlier, later in zip(group, group[1:]):
                self.assertTrue(later["prompt"].startswith(earlier["prompt"] + " "))


    def test_each_kind_of_broken_answer_fails_the_tasks_that_look_for_it(self):
        about = packs.about()
        used = {kind for name in NAMES for kinds in about["packs"][name]["tasks"].values() for kind in kinds}
        self.assertEqual(used, set(about["kinds"]))
        self.assertEqual(used, set(BROKEN))
        for name in NAMES:
            looks = about["packs"][name]["tasks"]
            for kind, makers in BROKEN.items():
                claimed = {i for i, kinds in looks.items() if kind in kinds}
                for number, maker in enumerate(makers if claimed else []):
                    with self.subTest(pack=name, kind=kind, number=number):
                        passed = self.grade(name, lambda t: maker(t, PERFECT[name][t["id"]]))
                        self.assertEqual(claimed & passed, set())

    def test_answers_near_the_right_one(self):
        """Wrong answers fail and other right answers pass. Each round gives every task its next answer of the list."""
        for answers, passes in ((WRONG, False), (RIGHT, True)):
            self.assertLessEqual(set(answers), set(PERFECT["smoke"]))
            for number in range(max(map(len, answers.values()))):
                given = {i: texts[number] for i, texts in answers.items() if number < len(texts)}
                passed = self.grade("smoke", lambda t: (given.get(t["id"], ""), "stop"))
                self.assertEqual(passed, set(given) if passes else set(), number)

    def test_a_model_that_only_repeats_the_prompt_or_one_token_passes_nothing(self):
        for name in NAMES:
            for answer in (lambda t: (t["prompt"], "stop"), lambda t: ("G" * 96, "stop"), lambda t: ("", "stop"),
                           lambda t: ("the " * 90, "stop"), lambda t: ("<|im_end|>", "stop")):
                self.assertEqual(self.grade(name, answer), set())

    def test_the_side_file_and_the_task_files_agree(self):
        about = packs.about()
        self.assertEqual(tuple(about["packs"]), NAMES)
        for name in NAMES:
            tasks = self.tasks(name)
            self.assertEqual({t["id"]: t["tag"] for t in tasks},
                             {i: kinds[0] for i, kinds in about["packs"][name]["tasks"].items()})
            self.assertFalse(b"\r" in packs.path(name).read_bytes())
        self.assertTrue(15 <= len(self.tasks("smoke")) <= 25 and 10 <= len(self.tasks("format")) <= 15)

    def test_the_default_limit_is_80_percent_of_smoke(self):
        about = packs.about()["packs"]
        self.assertEqual(about["smoke"]["default_min_passed"], len(self.tasks("smoke")) * 80 // 100)
        self.assertIsNone(about["format"]["default_min_passed"])
        self.assertIsNone(about["translation"]["default_min_passed"])

    def test_three_smoke_tasks_have_a_system_message(self):
        self.assertEqual([t["id"] for t in self.tasks("smoke") if t.get("system")], ["own-name", "shop-address", "last-word"])

    def test_no_prompt_is_in_another_task_file_of_this_repository(self):
        others = (ROOT / "examples/text/tasks.jsonl").read_text(encoding="utf-8")
        others += (ROOT / "smoke_suite_v1.json").read_text(encoding="utf-8")
        for name in NAMES:
            for task in self.tasks(name):
                self.assertNotIn(task["prompt"], others)


class CommandTests(PackCase):
    def test_the_list(self):
        code, out, err = self.call("packs", "--details")
        self.assertEqual((code, err), (0, ""))
        for name in NAMES:
            digest = hashlib.sha256(packs.path(name).read_bytes()).hexdigest()
            self.assertIn("%s: " % name, out)
            self.assertIn("sha256    " + digest, out)
        self.assertIn("In real runs of this version, two unchanged builds passed 22 and 19 of 22.", out)
        self.assertIn("version   2\n", out)
        self.assertIn("17 of 22 in quantcheck quick", out)
        self.assertIn("a low count on this pack is not a sign of a defect", out)
        self.assertNotIn("health", out)
        code, out, err = self.call("packs")
        self.assertEqual((code, err, out.count("\n")), (0, "", 6))
        self.assertTrue(out.startswith("smoke    22 easy questions: does the model work at all?\nformat   12 strict questions: "), out)
        self.assertIn("\ntranslation 30 checks for changed names, numbers and terms\n", out)
        for line in out.splitlines()[-2:]:
            command = line.split(": quantcheck ")[1]
            self.assertEqual(self.call(*command.split())[0], 0)
        found = json.loads(self.call("packs", "--json")[1])
        self.assertEqual({n: p["count"] for n, p in found["packs"].items()}, {"smoke": 22, "format": 12, "translation": 30})
        self.assertEqual({n: p["version"] for n, p in found["packs"].items()}, {"smoke": 2, "format": 1, "translation": 1})

    def test_the_guides_agree_with_the_packs(self):
        """No old sentence about packs that were never run, and the task count of the command guide is the real one."""
        for path in [*(ROOT / "docs").glob("*.md"), *(ROOT / "src/llm_quantcheck").glob("*.py")]:
            text = " ".join(path.read_text(encoding="utf-8").split())
            for words in ("not yet with a real model", "not been run on a real model", "was not run on a real model",
                          "what each pack looks for", "what every task looks for", "20 bundled tasks"):
                self.assertNotIn(words, text, path.name)
        guide = (ROOT / "docs/cli-reference.md").read_text(encoding="utf-8")
        self.assertIn("asks a model on a running server %d bundled tasks" % len(self.tasks("smoke")), guide)

    def test_show(self):
        for name in NAMES:
            code, out, err = self.call("packs", "show", "builtin:" + name)
            self.assertEqual((code, out, err), self.call("packs", "show", name))
            self.assertEqual((code, err, out.rstrip("\n").rsplit(": ", 1)[1]), (0, "", str(packs.path(name))))
            text = out[:out.rindex("\n\n")]
            lines = [line[4:] for line in text.split("\n")]
            want = []
            for task in self.tasks(name):
                parts = (["System: " + task["system"]] if "system" in task else []) + [task["prompt"]]
                if name == "translation":
                    parts[0] = "[%s] %s" % (task["id"], parts[0])
                want += parts
            self.assertEqual(len(lines), len(want))
            if name == "translation":
                self.assertEqual(lines, [repr(words)[1:-1] for words in want])
                self.assertFalse(text.isascii())
                continue
            self.assertTrue(text.isascii())
            for line, words in zip(lines, want):
                self.assertTrue(line == words or not words.isascii(), words)
            self.assertEqual(sum(not words.isascii() for words in want), int(name == "smoke"))  # the Spanish one
        code, out, err = self.call("packs", "show", "nope")
        self.assertEqual((code, out, err.count("\n")), (2, "", 1))

    def test_export_preserves_the_file_and_never_overwrites(self):
        for name in NAMES:
            dest = self.work / (name + ".jsonl")
            cmd = ("packs", "export", "builtin:" + name, "--out", dest)
            self.assertEqual(self.call(*cmd)[0], 0)
            self.assertEqual(dest.read_bytes(), packs.path(name).read_bytes())
            self.assertEqual(packs.find(hashlib.sha256(dest.read_bytes()).hexdigest()), name)
            dest.write_bytes(b"my edits")
            self.assertEqual(self.call(*cmd)[0], 2)
            self.assertEqual(dest.read_bytes(), b"my edits")

    def test_json_lists_exactly_the_tags_and_task_ids_available_for_export(self):
        code, out, err = self.call("packs", "--json")
        self.assertEqual((code, err), (0, ""))
        listing = json.loads(out)["packs"]
        for name in NAMES:
            tasks = self.tasks(name)
            tags = listing[name]["tags"]
            self.assertEqual(set(tags), {t["tag"] for t in tasks})
            for tag, ids in tags.items():
                with self.subTest(pack=name, tag=tag):
                    expected = [t for t in tasks if t["tag"] == tag]
                    self.assertEqual(ids, [t["id"] for t in expected])
                    dest = self.work / ("%s-%s.jsonl" % (name, tag))
                    code, _, err = self.call("packs", "export", name, "--tag", tag, "--out", dest)
                    self.assertEqual((code, err), (0, ""))
                    self.assertEqual([json.loads(line) for line in dest.read_bytes().splitlines()], expected)

    def test_export_subset_is_a_valid_custom_file_in_pack_order(self):
        path = self.work / "test file.jsonl"
        command = ("packs", "export", "translation", "--out", path)
        original = self.tasks("translation")
        self.assertEqual(self.call(*command, "--tag", "translation-partial")[0], 0)
        self.assertEqual([json.loads(row) for row in path.read_bytes().splitlines()], original[:6])
        self.assertIsNone(outcome.Suite(ROOT, path).pack)
        dest = self.work / "three.jsonl"
        ids = ["--id", "partial-zh-2", "--id", "partial-zh-1", "--id", "partial-zh-3"]
        self.assertEqual(self.call("packs", "export", "translation", "--out", dest, *ids)[0], 0)
        self.assertEqual([json.loads(row) for row in dest.read_bytes().splitlines()], original[:3])
        answers = self.work / "valid.jsonl"
        answers.write_bytes(lines(original[:3], lambda t: (PERFECT["translation"][t["id"]], "stop")))
        code, report, err = self.call("text", "--tasks", dest, "--answers", answers, "--min-passed", 3)
        self.assertEqual((code, json.loads(report)["passed"]), (0, 3), err)

    def test_export_rejects_partial_selections_and_missing_folders(self):
        path = self.work / "no.jsonl"
        cmd = ("packs", "export", "translation", "--out", path)
        for extra in (("--id", "partial-zh-1", "--id", "typo"), ("--tag", "nope"),
                      ("--id", "partial-zh-1", "--id", "partial-zh-1"),
                      ("--id", "partial-zh-1", "--tag", "translation-partial")):
            self.assertEqual(self.call(*cmd, *extra)[0], 2)
            self.assertFalse(path.exists())
        for args in (("--json",), ("--details",)):
            self.assertEqual(self.call("packs", *args, *cmd[1:])[0], 2)
            self.assertFalse(path.exists())
        self.assertEqual(self.call("packs", "export", "translation", "--out", path / "file")[0], 2)
        self.assertFalse(path.exists())

    def test_builtin_names_in_text_and_card(self):
        answers, record = self.work / "a.jsonl", self.work / "r.json"
        answers.write_bytes(lines(self.tasks("smoke"), lambda t: (PERFECT["smoke"][t["id"]], "stop")))
        code, out, err = self.call("text", "--tasks", "builtin:smoke", "--answers", answers, "--save", record, "--min-passed", 22)
        self.assertEqual((code, json.loads(out)["passed"]), (0, 22), err)
        self.assertIn("22 of 22", self.call("card", "--tasks=builtin:smoke", record)[1])
        code, out, err = self.call("text", "--tasks", "builtin:nope", "--answers", answers)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("unknown pack. The packs are smoke, format and translation.", err)

    @unittest.skipIf(os.name == "nt", "a file name cannot hold a colon on Windows")
    def test_an_own_file_is_never_shadowed(self):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(str(self.work))
        self.assertEqual(packs.resolve("smoke"), "smoke")
        self.assertEqual(packs.resolve("./builtin:smoke"), "./builtin:smoke")
        Path("builtin:smoke").write_text("mine", encoding="utf-8")
        with self.assertRaises(packs.PackError) as caught:
            packs.resolve("builtin:smoke")
        self.assertIn("write ./builtin:smoke", str(caught.exception))

    def test_the_help_page_lists_the_new_commands(self):
        for name in ("packs", "quick", "sweep"):
            self.assertIn("  %-14s " % name, cli.help_text())
            code, out, _ = self.call(name, "--help")
            self.assertEqual(code, 0)
            self.assertIn("usage: quantcheck " + name, out)


if __name__ == "__main__":
    unittest.main()
