"""The signs in saved answers: made-up texts for each definition, and the real answers in fixtures/real_answers.

The files in that folder are answers to version 1 of the pack smoke, those in its folder v2 are answers to version 2.
"""
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]
from llm_quantcheck import card, outcome, packs, signs  # noqa: E402
from pack_answers import PERFECT  # noqa: E402
from test_packs import PackCase  # noqa: E402

REAL = HERE / "fixtures/real_answers"
NEW_PROMPT = {"say-yes", "small-sum", "birds-left"}  # the prompt changed after the runs of version 1
NEW = {"shop-address", "last-word"}  # not in version 1
# What passed version 1 of the pack in its real runs, for the runs that passed fewer than 18 tasks.
PASSED = {
    "format-none": {"bigger-animal", "black-opposite", "pick-fruit", "small-sum"}, "format-llama2": set(),
    "format-no-answer-line": {"fruit-color", "bigger-animal", "say-marble", "black-opposite", "france-capital", "pick-fruit",
                              "own-name", "small-sum"},
    "bytes-4k-random": set(), "bytes-8m-random": set(), "bytes-128m-random": set(),
    "bytes-128m-zero": {"triangle-sides", "own-name", "copy-count", "small-sum"}}
FAILED = {"unchanged-1.5b": set(), "unchanged-0.5b": {"fruit-color", "pick-fruit"}, "format-control": set(),
          "format-no-system": {"own-name"}}
# The runs of version 2: the failed tasks, or the passed ones after "only", and the signs that are not 0.
SMALL = "fruit-color pick-fruit last-word"
RANDOM = {"answers_at_token_limit": 22, "largest_identical_group": 22, "repeating_answers": 22, "failed_system_tasks": 3}
V2 = {
    "unchanged-1.5b": (22, "", {}), "unchanged-0.5b": (19, SMALL, {"failed_system_tasks": 1}),
    "format-control": (22, "", {}), "format-no-system": (19, "own-name shop-address last-word", {"failed_system_tasks": 3}),
    "format-none": (4, "only bigger-animal black-opposite pick-fruit small-sum",
                    {"answers_at_token_limit": 15, "repeating_answers": 6, "failed_system_tasks": 3}),
    "format-llama2": (0, "only", {"answers_at_token_limit": 4, "repeating_answers": 2, "answers_with_markers": 19,
                                  "failed_system_tasks": 3}),
    "format-no-answer-line": (11, "river-notice next-day count-to-five triangle-sides snow-color-es home-planet weekdays "
                                  "copy-count birds-left copy-code copy-list", {"empty_answers": 10}),
    "bytes-none": (22, "", {}), "bytes-4k-random": (0, "only", RANDOM), "bytes-8m-random": (0, "only", RANDOM),
    "bytes-128m-random": (0, "only", RANDOM),
    "bytes-128m-zero": (5, "only triangle-sides own-name shop-address copy-count small-sum",
                        {"answers_at_token_limit": 4, "repeating_answers": 2, "failed_system_tasks": 1}),
    "gguf-1.5b-q4_k_m": (22, "", {}), "gguf-1.5b-q3_k_m": (21, "last-word", {"failed_system_tasks": 1}),
    "gguf-1.5b-q3_k_s": (21, "last-word", {"failed_system_tasks": 1}), "gguf-1.5b-q2_k": (21, "birds-left", {}),
    "gguf-0.5b-q4_k_m": (19, SMALL, {"failed_system_tasks": 1}),
    "gguf-0.5b-q3_k_m": (18, SMALL + " birds-left", {"failed_system_tasks": 1}),
    "gguf-0.5b-q2_k": (18, SMALL + " birds-left", {"failed_system_tasks": 1})}


def real(name):
    """The real rows of one run by task ID."""
    lines = (REAL / (name + ".jsonl")).read_text(encoding="utf-8").split("\n")
    return {row["id"]: row for row in map(json.loads, filter(None, lines))}


def maker(name):
    """The real answers as a model for tests/pack_server.py. Tasks without a real answer get a right one."""
    rows = real(name)

    def answer(task, right):
        row = rows.get(task["id"]) if task["id"] not in NEW_PROMPT else None
        return (row["answer"], row["finish_reason"]) if row else (right, "stop")
    return answer


def tasks_with_real_answers():
    """The smoke tasks whose prompt did not change, as a task file. own-name is its only task with a system message."""
    lines = packs.path("smoke").read_text(encoding="utf-8").splitlines(True)
    return "".join(x for x in lines if json.loads(x)["id"] not in NEW_PROMPT | NEW).encode("utf-8")


def signs_of(texts, failed=(), finish="stop"):
    return signs.read([{"system": None}] * len(texts), [{"answer": t, "finish_reason": finish} for t in texts], failed)


class DefinitionTests(unittest.TestCase):
    def test_empty_limit_and_identical(self):
        found = signs_of(["", " \n\t", "a", " a\n", "b"])
        self.assertEqual((found["empty_answers"], found["largest_identical_group"], found["answers_at_token_limit"]), (2, 2, 0))
        self.assertEqual(signs_of(["", "", "a", "b"])["largest_identical_group"], 0)
        for finish in ("length", "max_tokens"):
            self.assertEqual(signs_of(["a", "b"], finish=finish)["answers_at_token_limit"], 2)
        rows = [{"answer": c, "finish_reason": "length"} for c in "ab"]
        found = signs.read([{"system": None}] * 2, rows, (), [2])
        self.assertEqual((found["answers_at_token_limit"], found["answers_without_finish_reason"]), (1, 1))

    def test_repeats(self):
        for text in ("8" * 96, "8" * 20, "the " * 6, "Earth. " * 6, "ab\n" * 7, "x" * 80 + " " + ("y" * 78 + "z ") * 4,
                     "Sure: " + "marble " * 4, ("n" * 79 + "o") * 4):
            self.assertTrue(signs.repeats(text), text)
        for text in ("", "8" * 19, "1000000", "the the the the", ("n" * 80 + "o") * 4, "marble " * 3,
                     "1, 2, 3, 4, 5", "Paris is the capital of France. It is a large city.",
                     "x1y2z3 w4v5u6 t7s8r9 q0p1 " * 1 + "ha" * 12):
            self.assertFalse(signs.repeats(text), text)
        self.assertFalse(signs.repeats("ab" * 10 + "".join(map(chr, range(65, 85)))))  # exactly half is not more than half
        self.assertTrue(signs.repeats("ab" * 10 + "".join(map(chr, range(65, 84)))))

    def test_markers_are_those_that_every_smoke_task_excludes(self):
        for line in packs.path("smoke").read_text(encoding="utf-8").splitlines():
            self.assertLessEqual(set(signs.MARKERS), set(json.loads(line)["checks"]["excludes"]))
        for marker in signs.MARKERS:
            self.assertEqual(signs_of(["a %s b" % marker, "a"])["answers_with_markers"], 1)

    def test_thinking_blocks(self):
        for name, start, end in signs.THINKING:
            self.assertEqual(signs.thinking("\n" + start + "hm" + end + "\n\nYes"), (name, len(start + "hm" + end) + 1))
            self.assertEqual(signs.thinking(start + "hm"), (name, None))
            self.assertIsNone(signs.thinking("Yes " + start + "hm" + end))
        self.assertEqual(signs.thinking("hm</think>Yes"), ("</think> without a start", 10))
        self.assertIsNone(signs.thinking("I think so."))
        self.assertEqual(signs_of(["<think>a</think>b", "b"])["answers_with_thinking"], 1)

    def test_system_tasks(self):
        tasks = [{"system": "x"}, {"system": None}, {"system": "y"}]
        found = signs.read(tasks, [{"answer": c, "finish_reason": "stop"} for c in "abc"], [2, 3])
        self.assertEqual((found["failed_system_tasks"], found["system_tasks"]), (1, 2))

    def test_the_line_without_a_sign(self):
        texts = ["Red", "It is a chair", "x"]
        found = signs_of(texts)
        self.assertEqual(signs.lines(found, texts, [1], 96, ""), [
            "  None of these signs: empty, at the token limit, without a finish reason, identical, repeating, chat format "
            "markers, thinking block. "
            "The failed task has an answer of at most 1 word that its rules do not accept."])
        self.assertIn("The 2 failed tasks have answers of at most 4 words that their rules", signs.lines(found, texts, [1, 2], 96, "")[0])
        self.assertTrue(signs.lines(found, texts, [], 96, "")[0].endswith("thinking block."))


class RealAnswerTests(PackCase):
    def names(self):
        return sorted(path.stem for path in REAL.glob("*.jsonl"))

    def test_the_files_hold_only_three_fields(self):
        self.assertEqual(self.names(), sorted([*PASSED, *FAILED]))
        for name in self.names():
            self.assertEqual({tuple(row) for row in real(name).values()}, {("id", "answer", "finish_reason")})
            self.assertEqual({t["id"] for t in self.tasks("smoke")} - set(real(name)), NEW)

    def test_the_signs_agree_with_what_was_seen(self):
        def found(name):
            rows = list(real(name).values())
            return signs.read([{"system": "x" if r["id"] == "own-name" else None} for r in rows], rows, [
                n for n, r in enumerate(rows, 1) if name == "format-no-system" and r["id"] == "own-name"])
        nothing = dict(dict.fromkeys(signs.NAMES, 0), system_tasks=1)
        for name in ("unchanged-1.5b", "unchanged-0.5b", "format-control"):
            self.assertEqual(found(name), nothing, name)
        for name in ("bytes-4k-random", "bytes-8m-random", "bytes-128m-random"):
            self.assertEqual(found(name), dict(nothing, answers_at_token_limit=20, largest_identical_group=20,
                                               repeating_answers=20), name)
        zero = found("bytes-128m-zero")
        self.assertEqual((zero["largest_identical_group"], zero["answers_at_token_limit"]), (0, 4))
        self.assertEqual(found("format-no-answer-line"), dict(nothing, empty_answers=11))
        self.assertEqual(found("format-no-system"), dict(nothing, failed_system_tasks=1))
        self.assertGreaterEqual(found("format-llama2")["answers_with_markers"], 18)
        self.assertGreaterEqual(found("format-none")["repeating_answers"], 6)

    def grade_real(self, name):
        """The tasks with an unchanged prompt that the real answers pass in the pack as it is now."""
        rows = real(name)
        passed = self.grade("smoke", lambda t: (rows[t["id"]]["answer"], rows[t["id"]]["finish_reason"])
                            if t["id"] in rows and t["id"] not in NEW_PROMPT else ("", "stop"))
        return passed

    def test_the_changed_rules_let_no_answer_of_a_defect_pass(self):
        for name, before in PASSED.items():
            with self.subTest(name=name):
                self.assertEqual(self.grade_real(name), before - NEW_PROMPT)

    def test_the_answers_of_the_builds_that_work_still_pass(self):
        same = {t["id"] for t in self.tasks("smoke")} - NEW_PROMPT - NEW
        for name, failed in FAILED.items():
            self.assertEqual(self.grade_real(name), same - failed, name)

    def test_the_answers_to_version_2_score_as_in_the_real_runs(self):
        """A change of a rule or of a sign that changes the score of a real answer ends here."""
        self.assertEqual(sorted(path.stem for path in (REAL / "v2").glob("*.jsonl")), sorted(V2))
        tasks = [dict(task, system=task.get("system")) for task in self.tasks("smoke")]
        ids = [task["id"] for task in tasks]
        for name, (count, words, shown) in V2.items():
            with self.subTest(name=name):
                rows = real("v2/" + name)
                self.assertEqual({tuple(row) for row in rows.values()}, {("id", "answer", "finish_reason")})
                self.assertEqual(list(rows), ids)
                passed = self.grade("smoke", lambda t: (rows[t["id"]]["answer"], rows[t["id"]]["finish_reason"]))
                named = set(words.split()) - {"only"}
                self.assertEqual((len(passed), passed), (count, named if words.startswith("only") else set(ids) - named))
                found = signs.read(tasks, list(rows.values()), [n for n, i in enumerate(ids, 1) if i not in passed])
                self.assertEqual(found, dict(dict.fromkeys(signs.NAMES, 0), system_tasks=3, **shown))

    def test_a_fenced_right_answer_fails_only_say_yes(self):
        """docs/packs-reference.md says so."""
        passed = self.grade("smoke", lambda t: ("```\n%s\n```" % PERFECT["smoke"][t["id"]], "stop"))
        self.assertEqual({t["id"] for t in self.tasks("smoke")} - passed, {"say-yes"})

    def test_every_smoke_task_takes_an_answer_after_a_removed_block(self):
        for name, start, end in signs.THINKING:
            reply = {"choices": [{"message": {"content": start + "Yellow or red?" + end + "\n\n" + PERFECT["smoke"]["fruit-color"]}}]}
            reply, removed = signs.without_thinking(reply)
            self.assertEqual((reply["choices"][0]["message"]["content"], removed["form"]), ("Yellow", name))


if __name__ == "__main__":
    unittest.main()
