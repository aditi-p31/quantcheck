"""quantcheck flicker on the folders of stand-in runs. No model and no download."""
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]
from llm_quantcheck import flicker, outcome  # noqa: E402
from test_quick import QuickCase  # noqa: E402

SYSTEM = "Translate into Spanish."
TASKS = [{"id": name, "tag": tag, "system": SYSTEM, "prompt": prompt, "checks": {"excludes": ["#"]}} for name, tag, prompt in (
    ("a1", "river", "The river"), ("a2", "river", "The river rose"), ("a3", "river", "The river rose fast."),
    ("b1", "door", "Close the"), ("b2", "door", "Close the door."), ("c1", "alone", "Good night."))]
STEADY = {"a1": "El río", "a2": "El río subió.", "a3": "El río subió rápido.", "b1": "Cierra la", "b2": "Cierra la puerta.", "c1": "Buenas noches."}
JUMPY = {**STEADY, "a2": "Un río creció", "b2": "Cierre la puerta."}


class FlickerCase(QuickCase):
    def setUp(self):
        super().setUp()
        Path("my.jsonl").write_text("".join(json.dumps(t) + "\n" for t in TASKS), encoding="utf-8")

    def ask(self, folder="run", command="quick", more=(), **models):
        server = self.serve({name: (lambda task, answer, said=said: (said[task["id"]], "stop")) for name, said in models.items()})
        server.tasks.update({task["prompt"]: (task, None) for task in TASKS})
        if command == "sweep":
            places = [part for name in models for part in ("--target", "%s=%s %s" % (name, server.url, name))]
        else:
            places = ["--base-url", server.url, "--model", next(iter(models))]
        code, _, err = self.call(*places, "--tasks", "my.jsonl", "--out-dir", folder, *more, command=command)
        self.assertEqual(code, 0, err)

    def flicker(self, *args):
        return self.call(*args, "--tasks", "my.jsonl", command="flicker")

    def test_steady_text_is_never_taken_back(self):
        self.ask(good=STEADY)
        code, out, err = self.flicker("run", "--max-rewritten", "0")
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, r"all +0 of 3 +0%")
        self.assertNotIn("alone", out)

    def test_a_rewrite_is_counted_from_the_first_letter_that_differs(self):
        self.ask(bad=JUMPY)
        code, out, _ = self.flicker("run", "--show-answers")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"river +2 of 2 +100%")
        self.assertRegex(out, r"door +1 of 1 +44%")  # "a la" of "Cierra la"
        self.assertRegex(out, r"all +3 of 3 +82%")
        self.assertIn('* a2  "Un río creció"', out)
        self.assertIn('  a1  "El río"', out)

    def test_the_limit_ends_with_exit_1(self):
        self.ask(bad=JUMPY)
        self.assertEqual(self.flicker("run", "--max-rewritten", "3")[0], 0)
        code, out, _ = self.flicker("run", "--max-rewritten", "2")
        self.assertEqual(code, 1)
        self.assertIn("FLAGGED, at most 2 may rewrite shown text.", out)

    def test_a_model_that_says_nothing_does_not_pass(self):
        self.ask(silent=dict.fromkeys(STEADY, ""))
        code, out, _ = self.flicker("run")
        self.assertEqual(code, 0)
        self.assertIn("5 of 5 answers are empty.", out)
        code, out, _ = self.flicker("run", "--max-rewritten", "3")
        self.assertEqual(code, 1)
        self.assertIn("FLAGGED, a caption without text cannot pass.", out)

    def test_holding_back_shows_only_what_two_translations_agree_on(self):
        said = {**STEADY, "a1": "El río sube", "a2": "El río subió.", "a3": "El río subió rápido.", "b1": "Cierra la", "b2": "Cierre la puerta."}
        self.ask(model=said)
        plain = self.flicker("run")[1]
        code, out, err = self.flicker("run", "--hold-back", "--show-answers")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(plain.startswith("  Caption"))
        self.assertIn(plain.rstrip("\n"), out)
        held = out.split("Held back")[1]
        self.assertRegex(held, r"all +0 of 3 +0%")
        self.assertIn("Nothing to show yet in 2 of 3 growing captions.", held)
        for line in ('a1  ""', 'a2  "El río"', 'a3  "El río subió rápido."', 'b1  ""', 'b2  "Cierre la puerta."'):
            self.assertIn(line, held)

    def test_the_limit_still_counts_every_translation_when_text_is_held_back(self):
        self.ask(bad=JUMPY)
        code, out, _ = self.flicker("run", "--hold-back", "--max-rewritten", "2")
        self.assertEqual(code, 1)
        self.assertRegex(out.split("Held back")[1], r"all +0 of 3")
        self.assertIn("FLAGGED, at most 2 may rewrite shown text.", out)

    def test_every_repeat_and_every_build_is_shown(self):
        self.ask("again", more=("--repeat", "2"), good=STEADY)
        out = self.flicker("again")[1]
        self.assertIn("repeat-1:", out)
        self.assertIn("repeat-2:", out)
        self.ask("both", command="sweep", good=STEADY, bad=JUMPY)
        code, out, err = self.call("both", command="flicker")
        self.assertEqual((code, err), (0, ""))
        good, bad = out.split("\n\n")
        self.assertRegex(good, r"(?s)^good:.* all +0 of 3")
        self.assertRegex(bad, r"(?s)^bad:.* all +3 of 3")

    def test_what_cannot_be_used_ends_with_exit_2(self):
        self.ask(good=STEADY)
        Path("empty").mkdir()
        for folder, part in (("nowhere", "not a folder"), ("empty", "no saved answers")):
            code, _, err = self.flicker(folder)
            self.assertEqual(code, 2)
            self.assertIn(part, err)
        self.assertEqual(self.flicker("run", "--max-rewritten", "-1")[0], 2)
        self.assertIn("--tasks", self.call("run", command="flicker")[2])
        Path("other.jsonl").write_text("".join(json.dumps({**t, "system": "Other."}) + "\n" for t in TASKS), encoding="utf-8")
        code, _, err = self.call("run", "--tasks", "other.jsonl", command="flicker")
        self.assertEqual(code, 2)
        self.assertIn("another task file", err)
        Path("single.jsonl").write_text(json.dumps(TASKS[0]) + "\n", encoding="utf-8")
        code, _, err = self.call("run", "--tasks", "single.jsonl", command="flicker")
        self.assertEqual(code, 2)
        self.assertIn("continues the one before it", err)

    def test_control_characters_of_a_broken_model_do_not_reach_the_screen(self):
        self.ask(bad={**STEADY, "a2": "\x1b[31mEl \u202erío"})
        out = self.flicker("run", "--show-answers")[1]
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\u202e", out)


class ExampleTests(unittest.TestCase):
    def test_the_example_has_four_growing_captions(self):
        prompts = []
        for name in ("growing", "growing-zh"):
            suite = outcome.Suite(ROOT, ROOT / "examples/captions" / (name + ".jsonl"))
            self.assertEqual([len(chain) for chain in flicker.chains(suite.tasks)], [5, 5, 4, 4])
            prompts.append([task["prompt"] for task in suite.tasks])
        self.assertEqual(*prompts)

    def test_the_shared_start_never_ends_inside_a_word_or_a_number(self):
        for one, other, start in (
                ("Gire a la izquierda", "Gire a la izquierda y camine", "Gire a la izquierda"),
                ("El río sube", "El río subió", "El río"), ("El río sub", "El río subió", "El río"),
                ("No firma nada", "No firmará nada", "No"), ("Pesa mucho.", "Pesa mucho, dice", "Pesa mucho"),
                ("pesa 18 gramos", "pesa 180 gramos", "pesa"), ("pesa 18", "pesa 18,5 gramos", "pesa"),
                ("pesa 18,5 gramos", "pesa 18,7 gramos", "pesa"), ("pesa 1.800 g", "pesa 1.500 g", "pesa"),
                ("a las 9:30", "a las 9:45", "a las"), ("a las 9", "a las 9:45", "a las"), ("il a 1\u202f800", "il a 1\u202f500", "il a"),
                ("son 18, creo", "son 18, dice", "son 18,"), ("at 6 a.m. today", "at 6 p.m. today", "at 6"), ("at 6 p", "at 6 p.m.", "at 6"),
                ("I don", "I don't", "I"), ("dans l'eau", "dans l\u2019eau", "dans"), ("dans l'eau", "dans l'arbre", "dans"),
                ("a well-known", "a well-made", "a"), ("Turn left - now", "Turn left - then", "Turn left -"),
                ("我们的新耳机", "我们的新款耳机", "我们的新"), ("将于3月1日", "将于3月14日", "将于3月"), ("重18.5克", "重18.7克", "重"),
                ("รถไฟมา", "รถไฟมาถึง", "รถไฟมา"), ("ที", "ที่นี่", ""), ("집에 가", "집에 가요", "집에"), ("वह जात", "वह जाता", "वह"),
                ("Hola", "Hola", "Hola"), ("", "Hola", "")):
            for before, after in ((one, other), (other, one)):
                with self.subTest(before=before, after=after):
                    self.assertEqual(flicker.agreed(before, after), start)

    def test_a_missing_full_stop_is_no_rewrite(self):
        self.assertEqual(flicker.step("El río.", "El río subió"), (6, 0))
        self.assertEqual(flicker.step("河水。", "河水上涨"), (2, 0))
        self.assertEqual(flicker.step("", "El río"), (0, 0))


if __name__ == "__main__":
    unittest.main()
