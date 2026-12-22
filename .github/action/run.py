"""The one step of action.yml. It runs a check from this checkout and writes the card to the job summary.

Settings come from QUANTCHECK_ environment variables, which action.yml fills from its inputs.
Nothing is installed or downloaded. The log gets counts and fixed words only, no paths and no answers.
"""
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from llm_quantcheck import card, packs  # noqa: E402

# Input names, and which check they belong to. "check" and "fail-on-flag" belong to both.
INPUTS = {"text": ("tasks", "answers", "baseline", "min-passed", "expect-model", "expect-answers-sha256"),
          "code": ("record", "model-sha256", "expect-statement-sha256")}

# What a run without these inputs does not look for. An empty value looks the same as a missing one here.
OPTIONAL = {"text": {"baseline": "newly failed tasks are not looked for.",
                     "min-passed": "there is no lower limit for the number of passed tasks.",
                     "expect-model": "answers of another model would also be accepted.",
                     "expect-answers-sha256": "an older answers file would also be accepted."},
            "code": {"model-sha256": "a record of another model would also be accepted.",
                     "expect-statement-sha256": "an older record would also be accepted."}}


class Stop(Exception):
    """No valid decision. The message is safe for a public log."""


def setting(name):
    return os.environ.get("QUANTCHECK_" + name.upper().replace("-", "_"), "")


def need(ok, message):
    if not ok:
        raise Stop(message)


def ask(script, *args):
    """Run one check. Its decision is the result on standard output and the exit code, and nothing else."""
    code, found, errors = card.ask(ROOT, script, *args)
    if errors:  # it can name a path or repeat an answer, so only its length goes into the public log
        lines = len(errors.splitlines())
        print("The check wrote %d line%s to standard error. That text is not shown here, because it can name a path."
              % (lines, "" if lines == 1 else "s"))
    return code, found


def check_text(work):
    """The release check of examples/text/README.md: saved answers, a minimum, a baseline record."""
    tasks, answers, baseline, minimum = map(setting, ("tasks", "answers", "baseline", "min-passed"))
    need(tasks and answers, "check: text needs the inputs tasks and answers")
    need(baseline or minimum, "check: text needs min-passed, baseline or both")
    need(not minimum or (minimum.isascii() and minimum.isdigit() and len(minimum) < 7 and int(minimum) > 0),
         "min-passed must be a positive whole number with at most 6 digits")
    try:
        tasks = packs.resolve(tasks)  # builtin:NAME is a pack of this checkout
    except packs.PackError as exc:
        raise Stop("tasks: " + str(exc).rstrip(".")) from None
    record = Path(work, "record.private.json")
    policy = ["--min-passed=" + minimum] if minimum else []
    policy += ["--baseline=" + baseline, "--fail-on-regression"] if baseline else []
    pins = ["--%s=%s" % (name, setting(name)) for name in ("expect-model", "expect-answers-sha256") if setting(name)]
    code, found = ask("harness/text_screen.py", "--tasks=" + tasks, "--answers=" + answers, "--save=%s" % record,
                      *policy, *pins)
    # A help page or a broken run can also exit 0, so the result must fit the exit code.
    need((code, found.get("status")) in ((0, "within_limits"), (1, "flagged")) and record.is_file(),
         "the check gave no valid decision (exit %d, %s)" % (code, found.get("reason", "no reason given")))
    facts = card.make(ROOT, str(record), tasks, baseline or None, int(minimum) if minimum else None, bool(baseline))
    counts = facts["measured"]
    need([card.decision(facts), counts["tasks"], counts["passed"], counts["newly_failed"]]
         == [found["status"], found["tasks"], found["passed"], found.get("newly_failed")],
         "the saved record does not give the same result again")
    pack = packs.find(facts["tasks_sha256"])
    return code, facts, dict(counts, pack=pack, pack_version=packs.about()["packs"][pack]["version"] if pack else None)


def check_code(_):
    """The offline check of README.md: verify a saved code screen record."""
    record, model, statement = map(setting, ("record", "model-sha256", "expect-statement-sha256"))
    need(record, "check: code needs the input record")
    need(os.path.isdir(record), "record must be a folder")
    need(not statement or card.DIGEST.fullmatch(statement),
         "expect-statement-sha256 must be 64 lowercase hex digits")
    code, found = ask("harness/intoto.py", "verify-run", "--fail-on-flag",
                      *(["--model-sha256=" + model] if model else []), "--", record)
    need((code, found.get("decision")) in ((0, "screen_passed"), (3, "review_required")),
         "the record was not accepted (exit %d). Run quantcheck verify on it to see why" % code)
    facts = card.make(ROOT, record)
    need([facts[k] for k in ("result", "tasks", "passed", "model_sha256")]
         == [found[k] for k in ("decision", "n_tasks", "n_pass", "model_sha256")], "the record changed during the check")
    need(not statement or facts["result_sha256"] == statement, "statement.json does not have the expected SHA-256")
    return code, facts, facts


def add_to_summary(text):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    need(path, "GITHUB_STEP_SUMMARY is not set")
    with open(path, "a", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    need(text in Path(path).read_text(encoding="utf-8"), "the job summary does not hold the card")


def write_outputs(**values):
    lines = ["%s=%s\n" % (name.replace("_", "-"), "" if value is None else value) for name, value in values.items()]
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8", newline="\n") as stream:
        stream.write("".join(lines))


def main():
    try:
        kind, stop_on_flag = setting("check"), setting("fail-on-flag")
        need(kind in INPUTS, "the input check must be text or code")
        need(stop_on_flag in ("true", "false"), "fail-on-flag must be true or false")
        for name in INPUTS["code" if kind == "text" else "text"]:
            need(not setting(name), "the input %s does not belong to check: %s" % (name, kind))
        folder = tempfile.mkdtemp(prefix="quantcheck-", dir=os.environ.get("RUNNER_TEMP"))
        with tempfile.TemporaryDirectory(dir=folder) as work:  # holds the private record
            code, facts, counts = (check_text if kind == "text" else check_code)(work)
        word = card.decision(facts)
        path, text = Path(folder, "card.md"), card.markdown(facts)
        path.write_bytes(text.encode("ascii"))
        add_to_summary(text)
        write_outputs(decision=word, tasks=counts["tasks"], passed=counts["passed"],
                      newly_failed=counts.get("newly_failed"), exit_code=code,
                      card=path.as_posix(),  # a back slash would be lost in an unquoted shell word on Windows
                      **{name: counts[name] for name in ("pack", "pack_version") if counts.get("pack")})
    except Exception as exc:  # exit 1 means flagged, so nothing else may end with it
        # Refused can repeat a message about the record, and other errors can name a path.
        reason = str(exc) if isinstance(exc, Stop) else "an input cannot be used"
        print("::error title=QuantCheck::%s. There is no decision." % reason)
        try:
            write_outputs(decision="inconclusive", exit_code=2)
        except (KeyError, OSError):
            print("GITHUB_OUTPUT cannot be written.")
        return 2
    for name, meaning in OPTIONAL[kind].items():
        if not setting(name):
            print("::notice title=QuantCheck::%s is empty or not set, so %s" % (name, meaning))
    print("QuantCheck: %s, %d of %d tasks" % (word, counts["passed"], counts["tasks"]))
    if code and stop_on_flag == "true":
        print("::error title=QuantCheck::The check says %s. The card is in the job summary." % word)
        return code
    return 0


if __name__ == "__main__":
    sys.exit(main())
