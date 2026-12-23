"""quantcheck demo: the screen of quantcheck quick for saved answers of a real model. Offline, and nothing is kept on the disk.

The two files in demo_answers are bytes-none.jsonl and bytes-4k-random.jsonl of tests/fixtures/real_answers/v2. The README there
says how they were made.
"""
import json
from pathlib import Path
import sys
import tempfile

from llm_quantcheck import card, cli, outcome, packs, short

ANSWERS = cli.PACKAGE / "demo_answers"
START = ("A real model, qwen2.5-coder 1.5b, answered 22 easy questions. Then 4,096 random bytes were written into its file on "
         "purpose, and it was asked again. These are its saved answers.")
MAX_TOKENS = 96  # with which the answers were made, says that README


def check(root, suite, name, label, minimum, folder):
    """The row, the failed tasks and the answers of one file of saved answers, scored now by the text screen."""
    rows = [json.loads(line) for line in (ANSWERS / (name + ".jsonl")).read_text(encoding="utf-8").split("\n") if line]
    for task, row in zip(suite.tasks, rows):
        row.update(prompt=task["prompt"], **({} if task["system"] is None else {"system": task["system"]}))
    answers, record = Path(folder, name + ".jsonl"), Path(folder, name + ".json")
    answers.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    _, found, _ = card.ask(root, outcome.SCREEN, "--tasks=" + suite.path, "--answers=%s" % answers, "--save=%s" % record)
    if found.get("status") != "measured":
        raise outcome.Stop("the saved answers cannot be scored: %s" % found.get("reason", "no result"))
    report, failures = outcome.judge(root, suite, record, minimum)
    row = {"label": label, "tasks": report["tasks"], "passed": report["passed"], "newly_failed": None,
           "gates_failed": report["gates_failed"], "thinking_removed": None, "reasoning_fields_left_out": None,
           **outcome.signs_of(suite, record, failures)}
    return row, failures, outcome.answers_of(record)


def main(root):
    if root is None:
        return cli.fail("the bundled scripts are missing. Reinstall the package.")
    suite, lines = outcome.Suite(root, packs.path("smoke")), [*short.wrapped(START), ""]
    minimum = suite.about["default_min_passed"]
    try:
        with tempfile.TemporaryDirectory(prefix="quantcheck-") as folder:
            for name in ("unchanged", "damaged"):
                row, failures, texts = check(root, suite, name, name + " file", minimum, folder)
                lines.append(short.headline(row, suite, minimum, False, None))
    except (outcome.Stop, card.Refused, OSError) as exc:
        return cli.fail("demo: %s" % exc)
    lines += ["", *short.failed_table(suite, failures, texts, short.ROWS), "",
              *short.sign_lines(row, 0, MAX_TOKENS, "", None)[0], "",
              "Now check your own model. This lists the models on your running server:", "  quantcheck quick --list"]
    print("\n".join(lines))
    sys.stdout.flush()
    return 0
