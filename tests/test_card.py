"""quantcheck card: made from real saved results of the bundled examples, checked back, and never from a bad result."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]
from llm_quantcheck import card, cli  # noqa: E402
import test_compare_fp16 as stand_in  # noqa: E402

JOB = ROOT / "examples/text/ci"
CODE = ROOT / cli.RECORD
COMPARE = ROOT / "examples/compare/llama3.2-1b-instruct"
SECRETS = ("alice", "/Users/", "corp-host", "10.0.0.7", "secret")


def script(name, *args):
    """Run one of the repository's scripts. Returns its exit code."""
    return subprocess.run([sys.executable, "-ISB", str(ROOT / name), *map(str, args)], stdin=subprocess.DEVNULL,
                          capture_output=True).returncode


def quantcheck(*args, cwd=None):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    return subprocess.run([sys.executable, "-B", "-m", "llm_quantcheck", *map(str, args)], env=env, cwd=cwd,
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=300)


def put(path, text):
    """Write UTF-8 and leave the line endings alone, on every system."""
    path.write_bytes(text.encode("utf-8"))


def leaves(value, path=()):
    if isinstance(value, (dict, list)):
        for key, item in value.items() if isinstance(value, dict) else enumerate(value):
            yield from leaves(item, (*path, key))
    else:
        yield path, value


class CardCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="quantcheck test ")  # a space, as in many Windows paths
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()

    def call(self, *args):
        """One in-process call. Returns (exit code, stdout, stderr)."""
        raw, err = io.BytesIO(), io.StringIO()
        out = io.TextIOWrapper(raw, encoding="utf-8", newline="\n")
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["card", *map(str, args)])
            out.flush()
        return code, raw.getvalue().decode("ascii"), err.getvalue()

    def make(self, *args):
        code, out, err = self.call(*args)
        self.assertEqual((code, err), (0, ""))
        return out

    def refuse(self, words, *args):
        code, out, err = self.call(*args)
        self.assertEqual((code, out, err.count("\n")), (2, "", 1), err)
        self.assertIn(words, err)
        self.assertNotIn(str(self.work), err)

    def check(self, block, *args):
        path = self.work / "BLOCK"
        path.write_bytes(block if isinstance(block, bytes) else block.encode("utf-8"))
        code, out, err = self.call("--check", path, *args)
        self.assertEqual((out if code == 2 else err), "")
        return code, out + err

    def text_record(self, answers, name, *policy, folder=JOB):
        target = self.work / name
        code = script("harness/text_screen.py", "--tasks", folder / "tasks.jsonl", "--answers", folder / answers,
                      "--save", target, *policy)
        self.assertTrue(target.is_file())
        return target, code

    def text_args(self, answers="regression.jsonl"):
        baseline, _ = self.text_record("reference.jsonl", "baseline.json")
        policy = ["--min-passed", 2, "--baseline", baseline, "--fail-on-regression"]
        record, _ = self.text_record(answers, "record.json", *policy)
        return ["--tasks", JOB / "tasks.jsonl", *policy, record]

    def compare_folder(self):
        """Run the comparison script itself with the stand-in llama.cpp programs of its own tests."""
        case = stand_in.CommandTests("test_flagged_build_exits_1")
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.addCleanup(case.tearDown)
        code, _, _, out = case.run_cli()
        return Path(out), code, case

    def edited_report(self, change, source=COMPARE):
        rep = json.loads((source / "report.json").read_text(encoding="utf-8"))
        change(rep)
        folder = Path(tempfile.mkdtemp(dir=self.work))
        put(folder / "report.json", json.dumps(rep))
        return folder


class ContentTests(CardCase):
    def test_code_record(self):
        text = self.make(CODE)
        lines = text.splitlines()
        self.assertEqual((lines[0], lines[-1]), (card.BEGIN, card.END))
        self.assertEqual(lines[3], "**Result: review_required.** 0 of 15 tasks solved. The screen asks for 9.")
        facts, record = json.loads(self.make("--format", "json", CODE)), json.loads((CODE / "run_record.json").read_text(encoding="utf-8"))
        verified = json.loads(quantcheck("verify", CODE).stdout)
        for name, key in (("result", "decision"), ("tasks", "n_tasks"), ("passed", "n_pass"), ("threshold", "threshold"),
                          ("recorded_at", "recorded_at_utc"), ("ollama_version", "ollama_version"),
                          ("score_source", "score_source"), ("rescored", "rescored"), ("authenticated", "authenticated"),
                          *((k, k) for k in ("model_sha256", "manifest_sha256", "served_template_sha256"))):
            self.assertEqual(facts[name], verified[key], name)
        self.assertEqual((facts["tool_version"], facts["model"]), (record["harness"]["version"], record["tag"]))
        self.assertEqual(facts["result_sha256"], card.sha256((CODE / "statement.json").read_bytes()))

    def test_text_record(self):
        args = self.text_args()
        text, facts = self.make(*args), json.loads(self.make("--format", "json", *args))
        self.assertEqual(text.splitlines()[3:6], [
            "**Measured: 2 of 3 tasks passed.** Newly failed against the baseline: 1.", "",
            "With the limits given as options for this card (minimum passed: 2, stop on a newly failed task: yes), the "
            "result is flagged, failed gates: new_failure. The saved record holds no limits."])
        self.assertIn("| Recorded at | not recorded |", text)
        self.assertEqual(facts["measured"], {
            "tasks": 3, "passed": 2, "failed": 1, "baseline_passed": 2, "newly_failed": 1, "recovered": 1,
            "failed_both": 0, "same_model": None})
        self.assertEqual(facts["with_given_limits"], {
            "minimum_passed": 2, "fail_on_regression": True, "result": "flagged", "gates_failed": ["new_failure"],
            "note": card.NOT_SAVED})
        self.assertNotIn("result", facts)
        self.assertEqual((facts["tool_version"], facts["recorded_at"]), (None, None))
        for key, path in (("answers_sha256", JOB / "regression.jsonl"), ("tasks_sha256", JOB / "tasks.jsonl"),
                          ("grader_sha256", ROOT / "harness/text_checks.py"), ("result_sha256", args[-1]),
                          ("baseline_sha256", args[5])):
            self.assertEqual(facts[key], card.sha256(Path(path).read_bytes()), key)
        lines = self.make(*self.text_args_again("fixed.jsonl")).splitlines()
        self.assertEqual(lines[3:6], [
            "**Measured: 3 of 3 tasks passed.**", "",
            "With the limits given as options for this card (minimum passed: 2, stop on a newly failed task: yes), the "
            "result is within_limits. The saved record holds no limits."])

    def text_args_again(self, answers):
        for name in ("baseline.json", "record.json"):
            (self.work / name).unlink()
        return self.text_args(answers)

    def test_text_card_without_limits_shows_counts_only(self):
        args = self.text_args()
        tasks = args[:2]
        for more, first in (([], "**Measured: 2 of 3 tasks passed.**"),
                            (args[4:6], "**Measured: 2 of 3 tasks passed.** Newly failed against the baseline: 1.")):
            given = [*tasks, *more, args[-1]]
            text, facts = self.make(*given), json.loads(self.make("--format", "json", *given))
            self.assertEqual(text.splitlines()[3:6], [first, "", card.NO_LIMITS])
            self.assertIsNone(facts["with_given_limits"])
            self.assertEqual(facts["measured"]["passed"], 2)
            for word in ("within_limits", "flagged", "gates", "Limit given"):
                self.assertNotIn(word, text)
            code, message = self.check(text, *given)
            self.assertEqual((code, "No limits were given as options." in message), (0, True))
            self.assertEqual("The baseline comes from the options too." in message, bool(more))
            self.assertEqual(self.check(text.replace(card.NO_LIMITS, "The result is within_limits."), *given)[0], 1)

    def test_no_decision_word_leads_a_text_card(self):
        """The record holds no limits, so a decision word is never bold and never comes before the counts."""
        args = self.text_args()
        tasks, base = args[:2], args[4:6]
        for limits in ([], base, ["--min-passed", 1], ["--min-passed", 3], [*base, "--fail-on-regression"],
                       ["--min-passed", 3, *base], ["--min-passed", 3, *base, "--fail-on-regression"]):
            text = self.make(*tasks, *limits, args[-1])
            body = text.splitlines()[3:]
            self.assertTrue(body[0].startswith("**Measured: 2 of 3 tasks passed.**"))
            self.assertEqual(re.findall(r"\*\*(.*?)\*\*", text), ["Measured: 2 of 3 tasks passed."])
            found = [i for i, line in enumerate(body) if re.search("within_limits|flagged", line)]
            decided = "--min-passed" in limits or "--fail-on-regression" in limits
            self.assertEqual(found, [2] if decided else [])
            if decided:
                self.assertRegex(body[2], r"^With the limits given as options for this card \(.*\), the result is "
                                          r"(within_limits|flagged, failed gates: .*)\. The saved record holds no limits\.$")

    def test_limits_of_a_text_record_are_named_as_given_with_the_card(self):
        """The record holds no limits. A card made with lower limits than the run must say where they come from."""
        put(self.work / "tasks.jsonl", (JOB / "tasks.jsonl").read_bytes().decode())
        rows = [json.loads(line) for line in (JOB / "fixed.jsonl").read_text(encoding="utf-8").splitlines()]
        put(self.work / "bad.jsonl", "".join(json.dumps(dict(r, answer="nonsense")) + "\n" for r in rows))
        record, code = self.text_record("bad.jsonl", "bad.json", "--min-passed", 3, folder=self.work)
        self.assertEqual(code, 1)
        tasks = ["--tasks", JOB / "tasks.jsonl"]
        for low in (0, -1):
            self.refuse("--min-passed must be at least 1", *tasks, "--min-passed", low, record)
        self.assertIn("**Measured: 0 of 3 tasks passed.**\n", self.make(*tasks, "--min-passed", 1, record))

        # A run that was flagged for a regression, and a card made without that rule.
        args = self.text_args()
        for lower in (args[:-2] + args[-1:], [*tasks, "--min-passed", 2, args[-1]]):
            text = self.make(*lower)
            first, _, second = text.splitlines()[3:6]
            self.assertTrue(first.startswith("**Measured: 2 of 3 tasks passed.**"), first)
            self.assertEqual("Newly failed against the baseline: 1." in first, "--baseline" in lower)
            self.assertEqual(second, "With the limits given as options for this card (minimum passed: 2, stop on a newly "
                             "failed task: no), the result is within_limits. The saved record holds no limits.")
            self.assertEqual("| Baseline | none given |" in text, "--baseline" not in lower)
            code, message = self.check(text, *lower)
            self.assertEqual(code, 0)
            self.assertIn("With the limits from the options of this command: within_limits.", message)
            self.assertIn(card.NOT_SAVED, message)
            for old, new, name in ((card.NOT_SAVED, "", "the result with the given limits"),
                                   ("(minimum passed: 2,", "(minimum passed: 3,", "the result with the given limits"),
                                   ("the result is within_limits", "the result is flagged", "the result with the"),
                                   (" Newly failed against the baseline: 1.", "", "Newly failed against the baseline"),
                                   ("Measured: 2 of 3", "Measured: 3 of 3", "Measured"),
                                   ("minimum passed | 2 |", "minimum passed | 3 |", "Limit given for this card: minimum")):
                if old in text:
                    code, message = self.check(text.replace(old, new), *lower)
                    self.assertEqual((code, message.startswith("difference in " + name)), (1, True), message)

    def test_a_shown_ratio_is_on_the_side_of_the_threshold_where_the_ratio_is(self):
        for ratio, shown in ((9.999999, "9.999999"), (10.000001, "10.000001"), (10.0, "10.0"), (9.99994, "9.9999"),
                             (9.99996, "9.99996"), (10.00004, "10.00004"), (10.0001, "10.0001"), (2.51752742, "2.5175"),
                             (9.999999999999998, "9.999999999999998"), (10.000000000000002, "10.000000000000002"),
                             (9.99999949, "9.999999"), (9.9999996, "9.9999996"), (12.00001, "12.0")):
            def change(rep):
                build = rep["builds"][0]
                rep["reference"]["perplexity"]["ppl"], build["perplexity"]["ppl"], build["ratio"] = 1.0, ratio, ratio
                rep["builds"][1]["ratio"] = rep["builds"][1]["perplexity"]["ppl"] = 1.5
                build["flagged"], rep["exit_code"] = ratio >= 10, int(ratio >= 10)
            with self.subTest(ratio=ratio):
                folder = self.edited_report(change)
                text = self.make(folder)
                self.assertIn("| %s | %s |" % (shown, "flagged (provisional)" if ratio >= 10 else "not flagged"), text)
                self.assertEqual(json.loads(self.make("--format", "json", folder))["builds"][0]["ratio"], float(shown))
                self.assertEqual(self.check(text, folder)[0], 0)
        self.assertEqual(card.readable(10.00001, 10.00001), 10.00001)  # 10.0 would read as below the threshold

    def test_bundled_comparison(self):
        text, facts = self.make(COMPARE), json.loads(self.make("--format", "json", COMPARE))
        rep = json.loads((COMPARE / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(text.splitlines()[3], "**Result: not flagged.** 0 of 2 builds failed a gate. This is not a pass.")
        self.assertEqual((facts["tool_version"], facts["recorded_at"]), (rep["quantcheck_version"], rep["created_utc"]))
        self.assertEqual(facts["result_sha256"], card.sha256((COMPARE / "report.json").read_bytes()))
        for row, build in zip([facts["reference"], *facts["builds"]], [rep["reference"], *rep["builds"]]):
            self.assertEqual([row[k] for k in ("file", "file_type", "sha256", "perplexity", "perplexity_se")],
                             [build["name"], build["meta"]["file_type"], build["sha256"], build["perplexity"]["ppl"],
                              build["perplexity"]["ppl_se"]])
        self.assertEqual([(b["ratio"], b["mean_kld"], b["prompts_flagged"]) for b in facts["builds"]],
                         [(2.5175, 0.942697, 7), (1.0451, 0.040769, 0)])
        self.assertIn("| 7 of 12 |", text)

    @unittest.skipIf(os.name == "nt", "the stand-in programs are POSIX scripts")
    def test_flagged_comparison_says_so_first(self):
        folder, code, _ = self.compare_folder()
        self.assertEqual(code, 1)
        text = self.make(folder)
        self.assertEqual(text.splitlines()[3], "**Result: flagged.** 1 of 2 builds failed a gate.")
        self.assertIn("| flagged (provisional) | perplexity_threshold |", text)
        self.assertIn("| not flagged | none |", text)
        self.assertEqual(self.check(text, folder)[0], 0)
        self.assertEqual(self.check(text.replace("Result: flagged.", "Result: not flagged."), folder)[0], 1)

    @unittest.skipIf(os.name == "nt", "the stand-in programs are POSIX scripts")
    def test_quantized_reference_is_named_first(self):
        case = self.compare_folder()[2]
        code, rep, _, out = case.run_cli("--allow-reference-type", ref=case.q4, quantized=[case.q2], out="q4ref")
        self.assertEqual(rep["reference"]["meta"]["file_type"], "Q4_K_M")
        text = self.make(out)
        self.assertNotIn("comparison with a full-precision file", text)
        self.assertIn("### QuantCheck: comparison with a reference file", text)
        self.assertIn("The reference is not an F16, BF16 or F32 file, so a ratio to it does not mean the same",
                      text.splitlines()[3])
        warnings = [len(f["preflight"]["warnings"]) for f in (rep["reference"], *rep["builds"])]
        self.assertGreater(warnings[0], 0)
        facts = json.loads(self.make("--format", "json", out))
        self.assertEqual([f["warnings"] for f in (facts["reference"], *facts["builds"])], warnings)
        self.assertIn("| reference | `q4.gguf` | Q4_K_M | %d |" % warnings[0], text)
        self.assertEqual(self.check(text, out)[0], 0)

    def test_other_warnings_about_the_reference(self):
        def unnamed(rep):
            rep["reference"]["meta"]["file_type"] = None

        def warned(rep):
            rep["reference"]["preflight"]["warnings"].append("it holds quantized tensors")
        for change, words in ((unnamed, "The report has no file type for the reference."),
                              (warned, "The report has a warning about the reference.")):
            self.assertIn(words, self.make(self.edited_report(change)).splitlines()[3])

    def test_mean_kld_just_below_zero_is_shown(self):
        def change(rep):
            rep["builds"][1]["kl"]["mean_kld"] = -0.000012
        self.assertIn("| -1.2e-05 |", self.make(self.edited_report(change)))

    def test_a_failed_prompt_gate_is_flagged(self):
        def change(rep):
            rep["settings"]["fail_on_prompt_flags"] = True
            for build in rep["builds"]:
                build["gates_failed"] = ["prompt_flags"] if build["prompt_summary"]["n_flagged"] else []
                build["gate_failed"] = bool(build["gates_failed"])
            rep["exit_code"] = 1
        text = self.make(self.edited_report(change))
        self.assertEqual(text.splitlines()[3], "**Result: flagged.** 1 of 2 builds failed a gate.")
        self.assertIn("| not flagged | prompt_flags |", text)
        self.assertIn("| Prompt flags stop the check | yes |", text)
        self.assertIn("| Prompt flags stop the check | not recorded |", self.make(COMPARE))

        def off(rep):
            rep["settings"]["fail_on_prompt_flags"] = False
        self.assertIn("| Prompt flags stop the check | no |", self.make(self.edited_report(off)))

    def test_limits_and_words(self):
        for args, banned in (([CODE], "|passed"), ([COMPARE], "|passed"), (self.text_args(), "")):
            text = self.make(*args)
            imported = args[0] == "--tasks"
            self.assertEqual(text.splitlines()[-2], card.IMPORTED if imported else card.ONE_RUN)
            self.assertEqual("One run" in text, not imported)
            facts = json.loads(self.make("--format", "json", *args))
            self.assertEqual((facts["scope"], "limits" in facts), (text.splitlines()[-2], False))
            self.assertNotRegex(text, r"(?i)\b(safe|verified|certified|approved%s)\b" % banned)

    def test_same_bytes_every_time(self):
        for args in ([CODE], [COMPARE], self.text_args()):
            for form in ("markdown", "json"):
                first = quantcheck("card", "--format", form, *args, cwd=self.work)
                self.assertEqual((first.returncode, first.stderr), (0, b""))
                self.assertEqual(first.stdout, quantcheck("card", "--format", form, *args).stdout)
                self.assertEqual(first.stdout.decode("ascii"), self.make("--format", form, *args))
                self.assertNotIn(b"\r", first.stdout)

    def test_guide_shows_the_real_output(self):
        guide = (ROOT / "docs/card-reference.md").read_text(encoding="utf-8")
        blocks = [part.split("```", 1)[0] for part in guide.split("```markdown\n")[1:]]
        self.assertEqual(blocks, [self.make(CODE), self.make(*self.text_args())])


class CheckTests(CardCase):
    def facts(self, args):
        """The facts of one result, to try many edits without running the check again for each."""
        given = card.build_parser().parse_args([str(a) for a in args])
        facts = card.make(ROOT, given.result, given.tasks, given.baseline, given.min_passed, given.fail_on_regression)
        self.assertEqual(self.make(*args), card.markdown(facts))
        return facts

    def results(self):
        text = self.text_args()
        return (("code", [CODE]), ("compare", [COMPARE]), ("text", text),
                ("text without limits", [*text[:2], text[-1]]))

    def test_untouched_block_is_equal(self):
        for name, args in self.results():
            text = self.make(*args)
            size = text.count("\n")
            result, more = {
                "code": ("Result: review_required.", ""), "compare": ("Result: not flagged.", ""),
                "text": ("Measured: 2 of 3 tasks passed. Newly failed against the baseline: 1.",
                         " With the limits from the options of this command: flagged. The baseline comes from the "
                         "options too. The saved record holds no limits."),
                "text without limits": ("Measured: 2 of 3 tasks passed.",
                                        " No limits were given as options. The saved record holds no limits.")}[name]
            part = "lines %d to %d, %s Other text in the file was not checked."
            whole = part % (1, size, result)
            for block, words in ((text, whole), (self.make("--format", "json", *args), "the whole file, " + result),
                                 ("# My model\n\n" + text + "\nMore text.\n", part % (3, size + 2, result)),
                                 (text.replace("\n", "\r\n"), whole), (b"\xef\xbb\xbf" + text.encode(), whole)):
                with self.subTest(name=name):
                    self.assertEqual(self.check(block, *args), (0, "equal: %s%s\n" % (words, more)))

    def test_equal_names_the_real_result_beside_a_made_up_one(self):
        page = ("### QuantCheck: comparison with a reference file\n**Result: within_limits.** 2 of 2 builds are fine.\n"
                "<div hidden>\n\n%s\n</div>\n" % self.make(COMPARE))
        code, message = self.check(page, COMPARE)
        self.assertEqual((code, message.startswith("equal: lines 5 to ")), (0, True), message)
        self.assertIn("Result: not flagged. Other text in the file was not checked.", message)

    def test_every_fact_edited_by_hand_is_found_in_markdown(self):
        for name, args in self.results():
            facts = self.facts(args)
            lines = card.markdown(facts).splitlines()

            def edited(*new):
                return card.difference("\n".join(new), facts)
            self.assertIsNone(edited(*lines))
            for i in range(1, len(lines) - 1):
                cells = lines[i].split("|")
                for c in range(1, len(cells) - 1) if len(cells) > 1 else [0]:
                    new = cells[:c] + [cells[c] + "9 "] + cells[c + 1:]
                    self.assertTrue(edited(*lines[:i], "|".join(new), *lines[i + 1:]), (name, lines[i]))
                self.assertTrue(edited(*lines[:i], *lines[i + 1:]), lines[i])
                self.assertTrue(edited(*lines[:i], "| Reviewed | yes |", *lines[i:]))

    def test_every_fact_edited_by_hand_is_found_in_json(self):
        for name, args in self.results():
            true = self.facts(args)
            facts = json.loads(card.as_json(true))
            for path, value in leaves(facts):
                for new in (not value if type(value) is bool else "x", 9999, None):
                    if new == value:
                        continue
                    copy = json.loads(json.dumps(facts))
                    place = copy
                    for key in path[:-1]:
                        place = place[key]
                    place[path[-1]] = new
                    message = card.difference(json.dumps(copy), true)
                    self.assertTrue(message, (name, path))
                    self.assertIn([k for k in path if isinstance(k, str)][-1], message)
            for change in (lambda d: d.pop("tool"), lambda d: d.update(reviewed=True)):
                copy = dict(facts)
                change(copy)
                self.assertEqual(self.check(json.dumps(copy), *args)[0], 1)

    def test_the_first_difference_is_named(self):
        text = self.make(COMPARE)
        for old, new, name in (("| 7 of 12 |", "| 0 of 12 |", "Prompts with a flag of build 1"),
                               ("| 2.5175 |", "| 1.0175 |", "Ratio of build 1"),
                               ("2026-12-11", "2026-12-21", "Recorded at"), ("version 3.6", "version 3.7", "Tool"),
                               ("`wiki.test.raw`", "`other.raw`", "Text"), ("not flagged.", "pass.", "Result"),
                               ("d1ede02a", "d1ede02b", "SHA-256 of build 1"), ("| Q2_K |", "| Q8_0 |", "Type of build 1")):
            code, message = self.check(text.replace(old, new, 1), COMPARE)
            self.assertEqual((code, message.startswith("difference in %s: the block has" % name)), (1, True), message)

    def test_an_indented_line_is_shown_as_it_is(self):
        text = self.make(COMPARE)
        line = next(line for line in text.split("\n") if line.startswith("**Result"))
        code, message = self.check(text.replace(line, "    " + line, 1), COMPARE)
        self.assertEqual(code, 1, message)
        self.assertIn("the block has %s, expected is %s" % (ascii("    " + line), ascii(line)), message)

    def test_another_result_or_policy_is_a_difference(self):
        args = self.text_args()
        text = self.make(*args)
        self.assertEqual(self.check(text, "--tasks", JOB / "tasks.jsonl", args[-1])[0], 1)
        self.assertEqual(self.check(text, CODE)[0], 1)
        self.assertEqual(self.check(self.make("--format", "json", COMPARE), CODE)[0], 1)

    def test_a_missing_or_wrong_option_does_not_read_as_an_edited_count(self):
        args = self.text_args()
        tasks, base, record = args[:2], args[4:6], args[-1]
        text, data = self.make(*args), self.make("--format", "json", *args)
        for given, start in (
                ([*tasks, "--min-passed", 2, record], "Newly failed against the baseline: the block has 'Newly failed "
                 "against the baseline: 1.', expected is 'nothing'"),
                ([*tasks, "--min-passed", 1, *base, "--fail-on-regression", record], "the result with the given limits: "),
                ([*tasks, *base, record], "the result with the given limits: ")):
            for block in (text, data):
                code, message = self.check(block, *given)
                self.assertEqual((code, message.endswith(". %s\n" % card.FROM_OPTIONS)), (1, True), message)
                self.assertFalse(message.startswith("difference in Measured"), message)
            self.assertTrue(self.check(text, *given)[1].startswith("difference in " + start))
        # The other direction, a count that was edited, and more words after the count.
        plain = self.make(*tasks, "--min-passed", 2, record)
        self.assertIn("the block has 'nothing', expected is 'Newly failed", self.check(plain, *args)[1])
        for new in ("3 of 3 tasks passed.**", "2 of 3 tasks passed.** Fine."):
            message = self.check(text.replace("2 of 3 tasks passed.**", new), *args)[1]
            self.assertTrue(message.startswith("difference in Measured: "), message)
        self.assertNotIn(card.FROM_OPTIONS, self.check(self.make(CODE).replace("0.32.6", "0.32.7"), CODE)[1])

    def test_a_record_of_a_model_run_says_one_run(self):
        """Only records of imported answers have the other last sentence."""
        for source, words in (("imported", card.IMPORTED), ("llama.cpp", card.ONE_RUN)):
            self.assertEqual(card.finish({"source": source}, "", b"", "")["scope"], words)

    def test_block_that_cannot_be_read(self):
        text = self.make(CODE)
        for block in ("", "no card here", text + text, text.replace(card.END, ""), "{", '{"a": 1, "a": 2}',
                      '{"a": NaN}', b"\xff\xfe\x00", text.encode("utf-16")):
            self.assertEqual(self.check(block, CODE)[0], 2, block[:40])
        self.refuse("BLOCK_FILE: file not found", "--check", self.work / "none", CODE)
        self.assertEqual(self.check(text, self.work / "none")[0], 2)

    def test_terminal_codes_in_a_block_are_not_printed(self):
        code, message = self.check(self.make(CODE).replace("| 0.32.6 |", "| \x1b[2J |"), CODE)
        self.assertEqual((code, "\x1b" in message), (1, False))


class RefusalTests(CardCase):
    def test_code_record_that_verify_refuses(self):
        for name, change in (("scored.json", lambda t: t.replace("false", "true", 12)),
                             ("run_record.json", lambda t: t.replace("0.32.6", "0.32.7")),
                             ("statement.json", lambda t: t.replace('"passed": false', '"passed": true')),
                             ("generations.jsonl", lambda t: t + "\n"), ("scored.json", None)):
            folder = Path(tempfile.mkdtemp(dir=self.work)) / "record"
            shutil.copytree(CODE, folder)
            if change:
                before = (folder / name).read_bytes().decode("utf-8")
                put(folder / name, change(before))
                self.assertNotEqual(before, change(before))
            else:
                (folder / name).unlink()
            self.assertEqual(script("harness/intoto.py", "verify-run", folder), 1)
            self.refuse("quantcheck verify does not accept this record", folder)

    def test_text_record_that_the_screen_refuses(self):
        args = self.text_args()
        record = json.loads(args[-1].read_text(encoding="utf-8"))
        tasks = ["--tasks", JOB / "tasks.jsonl"]
        record["rows"][1]["answer"] = "BILLING"
        damaged = self.work / "damaged.json"
        put(damaged, json.dumps(record))
        self.refuse("damaged_record", *tasks, damaged)
        self.refuse("different_suite_or_grader", "--tasks", ROOT / "examples/text/tasks.jsonl", args[-1])
        self.refuse("baseline_required", *tasks, "--fail-on-regression", args[-1])
        self.refuse("invalid_minimum", *tasks, "--min-passed", 4, args[-1])
        self.refuse("Add --tasks", args[-1])
        self.refuse("not a record", *tasks, CODE / "scored.json")
        self.refuse("not a JSON object", *tasks, JOB / "fixed.jsonl")

    def test_report_that_does_not_fit_itself(self):
        def edit(*path):
            def change(rep):
                place = rep
                for key in path[:-2]:
                    place = place[key]
                place[path[-2]] = path[-1]
            return change
        for change, words in (
                (edit("exit_code", 1), "exit code"), (edit("exit_code", 2), "did not finish"), (edit("exit_code", 3), "finish"),
                (edit("exit_code", False), "finish"), (edit("error", "x"), "finish"), (edit("tool", "x"), "not written by"),
                (edit("builds", 0, "ratio", 1.0), "ratio"), (edit("builds", 0, "flagged", True), "flag"),
                (edit("builds", 0, "flagged", None), "flag"), (edit("builds", 0, "perplexity", "ppl", 15.6), "ratio"),
                (edit("builds", 0, "gates_failed", ["perplexity_threshold"]), "gates"),
                (edit("builds", 0, "gates_failed", ["<b>"]), "gates"), (edit("builds", 0, "gate_failed", True), "gates"),
                (edit("builds", 0, "sha256", None), "SHA-256"), (edit("builds", []), "not complete"),
                (edit("reference", None), "reference"), (edit("created_utc", "today"), "date"),
                (edit("created_utc", "2026-99-99T99:99:99Z"), "date"), (edit("created_utc", "2026-12-11T23:25:21+05:30"), "date"),
                (edit("created_utc", "2026-2-1T1:1:1Z"), "date"), (edit("created_utc", 5), "date"),
                (edit("builds", 0, "gates_failed", [[]]), "gates"), (edit("settings", "threshold", 10 ** 400), "threshold"),
                (edit("settings", "chunks", 10 ** 4000), "chunks"), (edit("builds", 0, "perplexity", "ppl_se", -4), "perplexity"),
                (edit("settings", "fail_on_prompt_flags", True), "prompt flags"),
                (edit("settings", "fail_on_prompt_flags", "yes"), "prompt gate"),
                (edit("reference", "preflight", None), "warning list"),
                (edit("quantcheck_version", "3.6 | x"), "version"), (edit("settings", "threshold", "inf"), "threshold"),
                (edit("builds", 0, "prompt_summary", "n_flagged", 13), "prompt flags"),
                (edit("builds", 1, "sha256", json.loads((COMPARE / "report.json").read_text(encoding="utf-8"))
                     ["reference"]["sha256"]), "same SHA-256")):
            with self.subTest(words=words):
                self.refuse(words, self.edited_report(change))

    def test_report_with_a_result_and_a_preflight_stop(self):
        """quantcheck compare ends with exit code 2 on any stop, so it cannot write such a report."""
        for place in (lambda r: r["reference"], lambda r: r["builds"][0], lambda r: r["builds"][1]):
            for stops in (["Architecture differs."], [""], None, "", 0):
                self.refuse("pre-flight stop", self.edited_report(lambda r: place(r)["preflight"].update(stops=stops)))
            self.refuse("pre-flight stop", self.edited_report(lambda r: place(r)["preflight"].pop("stops")))

    def test_a_value_nobody_expected_is_exit_2_and_not_a_difference(self):
        block = self.work / "card.md"
        put(block, self.make(COMPARE))
        for change in (lambda r: r["builds"][0].update(gates_failed=[[]]),
                       lambda r: r["settings"].update(threshold=10 ** 400)):
            folder = self.edited_report(change)
            for args in ([folder], ["--check", block, folder]):
                proc = quantcheck("card", *args)
                self.assertEqual((proc.returncode, proc.stdout, proc.stderr.count(b"\n")), (2, b"", 1), proc.stderr)
        with mock.patch.object(card, "make", side_effect=KeyError("/Users/alice")):  # any other error in the code
            self.refuse("an input has a value that cannot be used", COMPARE)
            self.refuse("an input has a value that cannot be used", "--check", block, COMPARE)

    @unittest.skipIf(os.name == "nt", "the stand-in programs are POSIX scripts")
    def test_comparison_that_stopped_or_kept_no_names(self):
        case = self.compare_folder()[2]
        stopped = case.run_cli(ref=case.q4, quantized=[case.q2], out="stopped")
        self.assertEqual(stopped[0], 2)
        self.refuse("did not finish", stopped[3])
        with self.assertRaises(FileNotFoundError):  # run_cli looks for report.json. Only summary.json is there
            case.run_cli("--share-only", out="shared")
        self.assertTrue(Path(case.tmp, "shared/summary.json").is_file())
        self.refuse("--share-only", Path(case.tmp, "shared"))

    def test_wrong_inputs(self):
        both = Path(tempfile.mkdtemp(dir=self.work))
        for name in ("report.json", "statement.json"):
            put(both / name, "{}")
        self.refuse("one result", both)
        self.refuse("no such file", self.work / "none")
        self.refuse("without report.json", tempfile.mkdtemp(dir=self.work))
        self.refuse("give the folder", CODE / "statement.json")
        self.refuse("are for a record", "--tasks", JOB / "tasks.jsonl", CODE)
        self.refuse("not a JSON object", self.folder_with("report.json", "[]"))
        proc = quantcheck("card")
        self.assertEqual((proc.returncode, proc.stdout), (2, b""))

    def folder_with(self, name, text):
        folder = Path(tempfile.mkdtemp(dir=self.work))
        put(folder / name, text)
        return folder


class PrivacyTests(CardCase):
    def assertPrivate(self, *args):
        for form in ("markdown", "json"):
            text = self.make("--format", form, *args)
            for word in (*SECRETS, str(self.work)):
                self.assertNotIn(word.lower(), text.lower())
        return text

    def test_text_record(self):
        rows = [{"id": "alice-%d" % i, "prompt": "secret question /Users/alice", "checks": {"exact": "secret answer"}}
                for i in range(2)]
        put(self.work / "tasks.jsonl", "".join(json.dumps(r) + "\n" for r in rows))
        put(self.work / "answers.jsonl", "".join(json.dumps(
            {"id": r["id"], "prompt": r["prompt"], "answer": "secret answer", "finish_reason": "stop",
             "model": "http://10.0.0.7:8080/Users/alice", "system_fingerprint": "corp-host"}) + "\n" for r in rows))
        record, _ = self.text_record("answers.jsonl", "alice.json", folder=self.work)
        self.assertIn("alice", record.read_text(encoding="utf-8"))
        text = self.assertPrivate("--tasks", self.work / "tasks.jsonl", record)
        for label in ("http://10.0.0.7:8080/Users/alice", "corp-host"):  # a short name can be guessed from its digest
            digest = card.sha256(label.encode())
            self.assertIn(digest, record.read_text(encoding="utf-8"))
            self.assertNotIn(digest, text)

    def test_code_record(self):
        folder = self.work / "record"
        shutil.copytree(CODE, folder)
        tag = "corp-host:5000/alice/model:q2"
        for name in ("run_record.json", "scored.json"):
            data = json.loads((folder / name).read_text(encoding="utf-8"))
            data["tag"] = tag
            if name == "run_record.json":
                data["runtime"].update(cpu="secret", machine="corp-host", os="/Users/alice")
            put(folder / name, json.dumps(data))
        self.assertEqual(script("harness/intoto.py", "statement", "--run-record", folder / "run_record.json",
                                "--generations", folder / "generations.jsonl", "--scored", folder / "scored.json",
                                "--evaluator-id", "https://10.0.0.7/alice", "--base-url", "https://corp-host/alice",
                                "--out", folder / "statement.json"), 0)
        self.assertEqual(script("harness/intoto.py", "verify-run", folder), 0)
        self.assertIn('"model": "model:q2"', self.assertPrivate(folder))

    @unittest.skipIf(os.name == "nt", "the stand-in programs are POSIX scripts")
    def test_comparison(self):
        case = self.compare_folder()[2]
        # Two files with one name. The script then uses the folder names as labels.
        folders = [Path(case.tmp, name) for name in ("alice", "corp-host")]
        for folder, source in zip(folders, (case.ref, case.q4)):
            folder.mkdir()
            shutil.copy(source, folder / "model.gguf")
        case.map["ppl"]["model.gguf"] = case.map["ppl"]["q4.gguf"]
        prompts = Path(case.tmp, "prompts.jsonl")
        put(prompts, json.dumps({"id": "alice-1", "prompt": "secret question"}) + "\n")
        code, rep, _, out = case.run_cli("--prompts", str(prompts), ref=str(folders[0] / "model.gguf"),
                                         quantized=[str(folders[1] / "model.gguf")], out="clash")
        self.assertEqual((code, rep["reference"]["label"], rep["builds"][0]["label"]), (0, "alice", "corp-host"))
        text = self.assertPrivate(out)
        self.assertIn('"file": "model.gguf"', text)

        def plant(data):
            data["host"]["machine"] = data["reference"]["meta"]["name"] = "corp-host"
            data["llama_cpp"]["perplexity_version"] = "unknown (/Users/alice/bin)"
            data["text"]["name"], data["reference"]["name"] = "/Users/alice/a|b", "C:\\Users\\alice\\ok.gguf"
            data["builds"][0]["notes"] = ["/Users/alice"]
        self.assertIn('"text_file": "name left out"', self.assertPrivate(self.edited_report(plant, Path(out))))

    def test_names(self):
        for value, name in (("a.gguf", "a.gguf"), ("/x/y/a b.gguf", "a b.gguf"), ("host:1/me/m:q2", "m:q2"),
                            ("a|b", card.NO_NAME), ("`x`", card.NO_NAME), ("a\nb", card.NO_NAME), ("<b>", card.NO_NAME),
                            (None, card.NO_NAME), ("", card.NO_NAME), ("x" * 300, card.NO_NAME)):
            self.assertEqual(card.plain_name(value), name)


class HelpTests(CardCase):
    def test_command_list_and_help(self):
        self.assertIn("  card ", cli.help_text())
        proc = quantcheck("card", "--help")
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))
        self.assertIn(b"usage: quantcheck card", proc.stdout)
        guide = (ROOT / "docs/card-reference.md").read_text(encoding="utf-8")
        self.assertIn("Do not install the PyPI package named `quantcheck`", guide)
        self.assertIn("How to get this command: " + card.GUIDE, self.make(CODE))
        for option in set(re.findall(r"--[a-z-]+", proc.stdout.decode())) - {"--help", "--save", "--out-dir"}:
            self.assertIn(option, guide)


if __name__ == "__main__":
    unittest.main()
