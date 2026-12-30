"""What quantcheck quick and quantcheck sweep share: collect a record, read its result again, write result files.

Every result comes from the command line of harness/text_screen.py. Nothing here grades an answer.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import weakref
import xml.etree.ElementTree as ET

from llm_quantcheck import __version__, card, cli, doctor, endpoint, packs, reasons, repeats, signs

SCHEMA = "quantcheck.summary.v1"
MAX_TOKENS = 96  # docs/cli-reference.md, HTTP 500 for a repeated token: with 99 or less such an answer can still be scored
SHOWN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._:/+()@,=-]{0,199}")  # cannot break a table or start a formula
NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
SCREEN = "harness/text_screen.py"
TASKS_COPY, BASELINE_COPY = "tasks.jsonl", "baseline.private.json"  # in the private folder of a run
STORED = "(record)"  # the baseline is a stored record and not a target. No label can look like this
WRITTEN = "this task was written to find, whatever its answer was: "
# --min-system-passed is a limit of quick and sweep. The text screen and the card know nothing of it.
SYSTEM_GATE = "below_minimum_system"  # next to below_minimum and new_failure, which are gates of the text screen
OURS = "a limit of quick and sweep, not of the text screen"
NAMES_SHOWN = 20  # model names in one message
VERSION_WAIT = 10  # seconds for llama-server --version
AGAIN = "Run the same command again"  # how a line of quantcheck endpoint begins its advice
MOST_REPEATS = 20
MOST_TAGS = 12  # more of them make a table that nobody reads
FILE_SETTINGS = ("--seed and --temperature are only for a model on a server. The decode settings of a GGUF file belong to the text "
                 "screen and stay fixed (temperature 0, seed 42). To change them, start llama-server -m FILE yourself and %s.")
SCREEN_HELP = "Run quantcheck text --help for the options."  # a hint for another command than ours
ENDPOINT = "quantcheck endpoint: "  # how its lines on stderr begin
# Its lines that a run without any problem has too. The short screen leaves them out, and --details prints them.
ROUTINE = re.compile(ENDPOINT + "(asking .+ for [0-9]+ answers, |reported by the server, not verified: |reported only after the "
                                "answers: |the server reported no number of completion tokens |answers saved: )")


class Stop(Exception):
    """A one-line reason. "code" is the exit code of the screen, or 2. "new" is what stderr does not have yet.

    "change" is True if the same command cannot help, see endpoint.EndpointError. It can also be one of the words in
    reasons.py. "said" is the reason code of the screen. "again" is that of endpoint.EndpointError.
    """
    again = True

    def __init__(self, message, code=2, new=None, change=False, said=None):
        super().__init__(message)
        self.code, self.new, self.change, self.said = code, message if new is None else new, change, said


def shown(value):
    """A name from a server for the table: no local folders, and nothing that breaks a table."""
    value = endpoint.file_name(value)
    if value is None:
        return None
    return str(value) if SHOWN.fullmatch(str(value)) else card.NO_NAME


def plain(text):
    """One line of ASCII, for a table."""
    return " ".join(text.split()).encode("ascii", "replace").decode("ascii")


def in_our_words(text, place):
    """A line of quantcheck endpoint with the options that quick and sweep have. "place" stands for --url."""
    for old, new in (("a new name for --save-answers", "a new --out-dir"), ("a new name to --save-answers", "a new --out-dir"),
                     ("this name for --save-answers", "this --out-dir"), ("--save-answers", "--out-dir"), ("--url", place)):
        text = text.replace(old, new)
    if place == "the target":  # a sweep has no option for the key and none for the model
        text = text.replace("give the name of that variable with --key-env", "write key-env=NAME at the end of the target")
        text = text.replace("the variable of --key-env", "the variable of key-env").replace("the target and --model", "the target")
    return text


class Suite:
    """One task file: a pack or the user's own. It is read once. "path" is a private copy, so that every target and every
    score uses the same bytes, also if the file is changed during the run.
    """

    def __init__(self, root, path):
        problems = cli.text_problems(["--tasks", str(path)])
        if problems:
            raise Stop(" ".join(problems) + " Give a task file, or leave --tasks out for the pack smoke.")
        self.data = card.read(str(path), "--tasks")
        self.sha256 = card.sha256(self.data)
        self.folder = tempfile.mkdtemp(prefix="quantcheck-")
        weakref.finalize(self, shutil.rmtree, self.folder, True)
        self.path = self.keep(TASKS_COPY, self.data)
        try:
            self.tasks = doctor.load(root, "text_checks").load_tasks(self.path)
        except ValueError as exc:
            raise Stop("--tasks: %s.%s %s" % (exc, reasons.allowed_fields(root, str(exc)), cli.TEXT_GUIDES[1])) from None
        self.pack = packs.find(self.sha256)
        self.about = packs.about()["packs"][self.pack] if self.pack else None

    def preserve_custom(self, saved):
        """A task file can predate a pack with the same bytes. Keep its numbering and prompt visibility.

        Only the new translation pack can have this history. An absent field or a different digest is not a match.
        The caller still verifies the index and records as usual.
        """
        if (self.pack == "translation" and isinstance(saved, dict)
                and saved.get("pack", False) is None and saved.get("pack_version", False) is None
                and saved.get("sha256") == self.sha256 and type(saved.get("count")) is int and saved["count"] == len(self.tasks)):
            self.pack = self.about = None

    def keep(self, name, data):
        """Put these bytes into the private folder of this run. Returns the path."""
        path = os.path.join(self.folder, name)
        write(path, data)
        return path

    def name(self, number):
        """How a task is named in a file that others may read. An own task ID can be private, a number is not."""
        return self.tasks[number]["id"] if self.pack else "task_%03d" % (number + 1)

    def written_to_find(self, number):
        return self.about["tasks"].get(self.tasks[number]["id"], []) if self.pack else []

    @property
    def system_tasks(self):
        return sum(task["system"] is not None for task in self.tasks)

    @property
    def version(self):
        return self.about["version"] if self.pack else None

    def shown(self):
        return "pack %s version %d" % (self.pack, self.version) if self.pack else "own task file"


def tags_of(suite, numbers=None):
    """The tags with the numbers of their tasks, in the order of the file. Nothing if there is no use in counting by tag."""
    found = {}
    for number, task in enumerate(suite.tasks, 1):
        if numbers is None or number in numbers:
            found.setdefault(task.get("tag") or "(no tag)", []).append(number)
    return list(found.items()) if 2 <= len(found) <= MOST_TAGS else []


class Tee(io.TextIOBase):
    """Passes stderr on, in the words of our command, and keeps the lines.

    "again" replaces the advice to run the same command again, if that alone would start a new run. "short" is the name of our
    command for the short screen: the ROUTINE lines are left out there, and the others begin with this name.
    """

    def __init__(self, stream, place, again=None, short=None):
        self.stream, self.place, self.again, self.kept = stream, place, again or AGAIN, []
        self.short, self.left_out = short, False

    def write(self, text):
        if text == SCREEN_HELP or (text == "\n" and self.kept[-1:] == [""]):
            self.kept.append("" if text == SCREEN_HELP else "\n")
            return len(text)
        text = in_our_words(text, self.place).replace(AGAIN, self.again)
        self.kept.append(text)
        if self.short:
            ends, self.left_out = self.left_out and text == "\n", bool(ROUTINE.match(text))
            if ends or self.left_out:
                return len(text)
            text = text.replace(ENDPOINT, self.short + ": ")
        if self.stream is not None:
            self.stream.write(text)
        return len(text)

    def flush(self):
        if self.stream is not None:
            self.stream.flush()

    def reason(self):
        lines = [line for line in "".join(self.kept).splitlines() if line.startswith("quantcheck")]
        return re.sub(r"^quantcheck[a-z ]*: ", "", lines[-1]) if lines else ""


def run(work, place="--base-url", again=None, short=None):
    """Run one of our commands. Returns (exit code, its result on stdout, the last reason on stderr)."""
    out, err = io.StringIO(), Tee(sys.stderr, place, again, short)
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = work()
        except SystemExit as stop:
            code = stop.code
    try:
        found = card.parse(out.getvalue())
    except card.Refused:
        found = {}
    return code, found, err.reason()


def server_record(root, installed, suite, target, answers, record, options, place, again=None, about=None, short=None):
    """Ask one server through quantcheck endpoint. No limits are given here, so only a failed run is not 0.

    "about" is an environment for the .run.json file. "short" is for Tee.
    """
    args = ["--tasks=" + suite.path, "--url=" + target["url"], "--model=" + target["model"],
            "--save-answers=" + str(answers), "--save=" + str(record), "--max-tokens=%d" % options["max_tokens"],
            "--timeout=%s" % options["timeout"], "--max-tokens-field=" + options["max_tokens_field"]]
    args += ["--key-env=" + target["key_env"]] if target.get("key_env") else []
    args += ["--key-header=" + options["key_header"]] if target.get("key_env") and options["key_header"] else []
    args += [flag for flag in ("--no-seed", "--allow-http", "--strip-thinking") if options[flag[2:].replace("-", "_")]]
    args += ["--%s=%s" % (name, options[name]) for name in ("seed", "temperature") if options[name] is not None]
    told = {"environment": about} if about else {}
    done = run(lambda: endpoint.main(args, root, installed, told), place, again, short)
    try:
        finish(record, *done, told.get("change", False))
    except Stop as exc:
        exc.again = told.get("again", True)
        raise


def file_record(suite, path, record, options):
    """Run one GGUF through quantcheck text --model, which also accepts an hf: input."""
    args = ["text", "--tasks=" + suite.path, "--model=" + path, "--save=" + str(record),
            "--max-tokens=%d" % options["max_tokens"]]
    args += ["--llama-bin=" + options["llama_bin"]] if options["llama_bin"] else []
    finish(record, *run(lambda: cli.main(args)))


def finish(record, code, found, reason, change=False):
    if code == 130:
        raise KeyboardInterrupt
    if code or found.get("status") != "measured" or not os.path.isfile(record):
        said = found.get("reason")
        short = "the text screen stopped: %s" % reasons.explain(said) if said else ""
        raise Stop(("%s %s" % (short, reason)).strip() or "no result", code or 2, short if reason else None,
                   change or (reasons.change(said) if said else False), said)


def judge(root, suite, record, minimum=None, baseline=None):
    """The result of a saved record under the given limits, read by the replay of the text screen.

    Returns (report, one entry per failed task). The reasons for each task come from its JUnit file.
    """
    with tempfile.TemporaryDirectory(prefix="quantcheck-") as work:
        xml = Path(work, "result.xml")
        args = ["--tasks=" + suite.path, "--replay=" + str(record), "--junit=" + str(xml)]
        args += ["--min-passed=%d" % minimum] if minimum is not None else []
        args += ["--baseline=" + str(baseline), "--fail-on-regression"] if baseline else []
        code, report, _ = card.ask(root, SCREEN, *args)
        if code not in (0, 1) or not xml.is_file():
            raise Stop("the text screen does not accept the record: %s" % report.get("reason", "no result"),
                       said=report.get("reason"))
        cases = {case.get("name"): case for case in ET.parse(str(xml)).getroot()}
    failures = []
    for number in range(len(suite.tasks)):
        outcome = next(iter(cases["task_%03d" % (number + 1)]), None)
        if outcome is not None:
            failures.append({"number": number + 1, "task": suite.name(number), "codes": outcome.text.split(","),
                             "newly_failed": outcome.get("message") == "new_failure" if baseline else None,
                             "written_to_find": suite.written_to_find(number)})
    if len(failures) != report["failed"]:
        raise Stop("the result and the JUnit file of the text screen do not agree")
    return report, failures


def usable_baseline(root, suite, record, files):
    """Stop before the run if a stored record cannot be a baseline. "files" is True for GGUF files, False for servers.

    Returns a private copy of the record. The run uses only this copy.
    """
    if not os.path.isfile(record):
        raise Stop("--baseline: %s Give %s." % ("this is a folder, not a file." if os.path.isdir(record) else "file not found.",
                                                A_RECORD))
    record = suite.keep(BASELINE_COPY, card.read(record, "--baseline"))
    if cli.not_a_record(record):
        raise Stop("--baseline: the text screen does not accept this file, because it is not a record. Give %s." % A_RECORD)
    try:
        report, _ = judge(root, suite, record)
    except Stop as exc:
        if exc.said != "different_suite_or_grader":
            raise Stop("--baseline: %s. This is what the code means: %s. Give %s." % (
                exc, reasons.meaning(exc.said), A_RECORD) if exc.said else "--baseline: %s" % exc) from None
        raise Stop("--baseline: this record is about another task file, another version of the pack or another grader (%s). "
                   "Ask the old build again with this version of quantcheck and these tasks, and use the new record."
                   % exc.said) from None
    if (report["source"] == "imported") is files:
        raise Stop("--baseline: a record of a server and a record of a GGUF file cannot be compared. Give a record of %s."
                   % ("a GGUF file" if files else "a server"))
    if not report["passed"]:
        raise Stop("--baseline: no task passed in this record, so there is nothing to compare with. Give the record of a build "
                   "that passes some of these tasks.")
    return record


A_RECORD = "the record.private.json of an earlier quantcheck quick, or a file that quantcheck text wrote with --save"
COPIED = ("all answers are byte for byte those behind the baseline, with the same reply ids, so no server computed them again. "
          "A cache or a proxy can do that")
ONE_ID = ("all answers are byte for byte those behind the baseline. There is only one reply id, so nothing shows whether they were "
          "computed again")


def replayed(answers, record, baseline):
    """COPIED if a comparison with this baseline would test nothing, ONE_ID if nothing shows whether it would, else None. The rule
    is that of quantcheck endpoint --baseline.
    """
    new, old = (card.parse(card.decode(card.read(str(path), "record"), "record"))["source"] for path in (record, baseline))
    if new["type"] != "imported" or new["answers_sha256"] != old.get("answers_sha256"):
        return None
    return COPIED if len({row["response_id"] for row in saved_rows(answers)}) > 1 else ONE_ID


def cannot_write(exc):
    """The line for a file error at the end of quick or sweep. The folders of the file stay out of it."""
    name = os.path.basename(str(exc.filename or ""))
    return "cannot read or write a file (%s%s). Check that --out-dir, --junit and --json name places where new files can be made." % (
        exc.strerror or type(exc).__name__, ": " + ascii(name)[1:-1] if name else "")


def explained(exc):
    """The text of a Stop, with the meaning of its reason code if it has one."""
    return "%s. %s" % (exc, reasons.explain(exc.said)) if exc.said else str(exc)


def rows_of(record):
    """The answers in a record with their finish reasons, in the order of the tasks."""
    return card.parse(card.decode(card.read(str(record), "record"), "record"))["rows"]


def answers_of(record):
    return [row["answer"] for row in rows_of(record)]


def signs_of(suite, record, failures, unexplained=()):
    return signs.read(suite.tasks, rows_of(record), [f["number"] for f in failures], unexplained)


def saved_rows(answers):
    """The lines of an answers file of quantcheck endpoint, in the order of the tasks."""
    return [card.parse(line) for line in Path(answers).read_text(encoding="utf-8").split("\n") if line]


def thinking_counts(answers):
    """What --strip-thinking changed, read from the answers file. The record has no place for it."""
    return endpoint.thinking_counts(saved_rows(answers))


def without_reason(answers):
    """The numbers of the answers for which the server gave no finish reason. The record has "length" for them."""
    return [number for number, row in enumerate(saved_rows(answers), 1) if "no_finish_reason" in row["collected"]]


def with_answers(suite, record, failures):
    texts = answers_of(record)
    return [dict(f, prompt=suite.tasks[f["number"] - 1]["prompt"], answer=texts[f["number"] - 1]) for f in failures]


def no_text(failures, unexplained=()):
    """How many answers hit the token limit and have no text."""
    return sum({"truncated", "empty_answer"} <= set(f["codes"]) and f["number"] not in unexplained for f in failures)


def no_text_hint(max_tokens):
    return ("hit the limit of %d tokens and gave no text. A model that reasons first can do this and still work. Try a larger "
            "--max-tokens with a new --out-dir." % max_tokens)


def system_text(minimum, tasks):
    return "at least %d of %d tasks with a system message must pass (--min-system-passed, %s)" % (minimum, tasks, OURS)


def allow(report, allowed):
    """--max-newly-failed: take the gate of the text screen away if no more tasks newly failed than that."""
    if allowed and report.get("newly_failed") is not None and report["newly_failed"] <= allowed:
        report["gates_failed"] = [gate for gate in report["gates_failed"] if gate != "new_failure"]
        report["status"] = "flagged" if report["gates_failed"] else "within_limits"
    return report


def limits_text(minimum, tasks, baseline=None, allowed=0):
    """The limits in words, for a heading. They are options of our command and in no record."""
    found = ["at least %d of %d tasks must pass" % (minimum, tasks)] if minimum is not None else []
    found += ["%s may fail that passed in the baseline %s" % (
        "at most %d task%s" % (allowed, "" if allowed == 1 else "s") if allowed else "no task", baseline.strip("()"))] \
        if baseline else []
    return " and ".join(found) or "none"


def with_system_limit(row, minimum):
    """The result of --min-system-passed, added to a row that has the result of the text screen and the signs.

    The keys are there only with the option, so that a run without it writes what it always wrote.
    """
    if minimum is None:
        return
    row.update(minimum_system_passed=minimum, system_passed=None)
    if row["system_tasks"] is None:
        return
    row["system_passed"] = row["system_tasks"] - row["failed_system_tasks"]
    if row["result"] is None:  # not compared with the baseline
        return
    if row["system_passed"] < minimum:
        row["gates_failed"] = [*row["gates_failed"], SYSTEM_GATE]
    row["result"] = "flagged" if row["gates_failed"] else "within_limits"


def identity(kind, name, started, version, repeat=None, times=None):
    """The line above a card. It says what was checked and when, which the card cannot say."""
    return "%s: %s%s. %s with QuantCheck %s. This line is not part of the checked block." % (
        "Model file" if kind == "file" else "Model asked for", shown(name) or card.NO_NAME,
        ", repeat %d of %d" % (repeat, times) if repeat else "",
        "Run started %s" % started if started else "The start of the run was not saved. Made",
        version or "of an unknown version")


def environment(root=None, llama_bin=None, files=False):
    """What a methods section needs. No host name and no user name. The version line is what the program said."""
    found = {"python": platform.python_version(), "system": platform.system(), "release": platform.release(),
             "machine": platform.machine()}
    if files:
        found["llama_server"] = llama_version(doctor.load(root, "compare_fp16").find_binary("llama-server", llama_bin))
    return found


def llama_version(program):
    """The first line that llama-server --version prints, or why it is left out."""
    def left_out(why):
        return {"version_reported": None, "left_out": why}

    if not program:
        return left_out("llama-server is not found")
    try:
        done = subprocess.run([program, "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=VERSION_WAIT)
    except subprocess.TimeoutExpired:
        return left_out("no answer within %d seconds" % VERSION_WAIT)
    except OSError as exc:
        return left_out("it cannot be started (%s)" % (exc.strerror or type(exc).__name__))
    if done.returncode:
        return left_out("--version ended with exit code %d" % done.returncode)
    line = plain(next((x for x in done.stdout.decode("utf-8", "replace").splitlines() if x.strip()), ""))[:200]
    if not line:
        return left_out("--version printed nothing")
    # A script in place of the program could print a folder or the name of this machine.
    if re.search(r"[/\\~]", line) or not line.isprintable() or (platform.node() and platform.node().lower() in line.lower()):
        return left_out("the line can hold a folder or the name of this machine")
    return {"version_reported": line, "note": "said by the program, not verified"}


def all_system_failed(row):
    return bool(row["system_tasks"]) and row["failed_system_tasks"] == row["system_tasks"]


# ---------------------------------------------------------------- result files for CI

def real(path):
    """One form for a path: links and relative parts are resolved, and capital letters do not count, as on many disks."""
    return os.path.realpath(path).casefold()


def is_name_in(path, folder, names):
    """True if the path is the folder itself, or one of these names in it."""
    parent, name = os.path.split(os.path.realpath(path))
    return real(path) == real(folder) or name.casefold() in names and (
        real(parent) == real(folder) or os.path.isdir(folder) and os.path.isdir(parent) and os.path.samefile(parent, folder))


def new_files(paths, root, installed, ours=(), folder=None, names=()):
    """Refuse result files that cannot be written, before anything is asked. "ours" are digests of files to replace.

    "names" are the names that our command uses itself in "folder", which is --out-dir.
    """
    given = {option: path for option, path in paths.items() if path is not None}
    if len({real(p) for p in given.values()}) != len(given):
        raise Stop("two outputs have the same name. Give --junit and --json two names that differ in more than capital letters.")
    for option, path in given.items():
        if folder is not None and is_name_in(path, folder, names):
            raise Stop("%s: this command needs this name in --out-dir for a file of its own. Give another file name." % option)
        if installed and cli.inside(path, root.parent):
            raise Stop("refusing to write inside the installed package. Give an output path outside it.")
        problems = [] if is_ours(path, ours) else cli.text_problems(["--save", path])
        if problems:
            raise Stop(problems[0].replace("--save", option) + ("" if "Give" in problems[0] else
                                                                " Give a file name in a folder where a new file can be made."))


def is_ours(path, digests):
    """True if this file has one of the digests, so nobody changed it since our command wrote it."""
    return os.path.isfile(path) and not os.path.islink(path) and card.sha256(Path(path).read_bytes()) in digests


def summary(command, suite, minimum, baseline, targets, code, include, system=None, allowed=0, times=(None, None)):
    """The object for --json. Each target has the keys of row() and its failures."""
    limits = {"minimum_passed": minimum, "baseline": baseline, "fail_on_regression": baseline is not None}
    limits.update({"max_newly_failed": allowed} if baseline is not None else {})
    limits.update({} if system is None else {"minimum_system_passed": system})
    return {"schema": SCHEMA, "command": command, "tool": "QuantCheck", "tool_version": __version__,
            "pack": suite.pack, "pack_version": suite.version, "tasks_sha256": suite.sha256,
            "started_utc": times[0], "finished_utc": times[1],
            "limits": limits, "includes_answers": include, "exit_code": code, "targets": targets}


def clean(text):
    """XML 1.0 cannot hold control characters, and a broken model can answer with them."""
    return NOT_XML.sub("?", text)


def junit(suite, targets, include):
    """One test suite for each target and one test case for each task.

    A test case is a failure only if it made the result "flagged", so the file and the exit code agree.
    Failed tasks inside the limits, or without limits, are "skipped" as in the JUnit file of the text screen.
    """
    top = ET.Element("testsuites", name="quantcheck")
    for target in targets:
        part = ET.SubElement(top, "testsuite", name=target["label"])
        counts = dict.fromkeys(("failures", "errors", "skipped"), 0)
        if target.get("minimum_system_passed") is not None:
            known = ET.SubElement(part, "properties")
            for name in ("minimum_system_passed", "system_passed", "system_tasks"):
                if target[name] is not None:
                    ET.SubElement(known, "property", name="quantcheck." + name, value=str(target[name]))
        if target.get("reason_code"):
            known = part.find("properties")
            known = ET.SubElement(part, "properties") if known is None else known
            ET.SubElement(known, "property", name="quantcheck.reason_code", value=target["reason_code"])
        if target["state"] != "answered":
            case = ET.SubElement(part, "testcase", classname=target["label"], name="target")
            failure = target["state"] == "context_too_small"
            ET.SubElement(case, "failure" if failure else "error", type=target["state"], message=clean(target["reason"]))
            counts["failures" if failure else "errors"] = 1
        failed = {f["number"]: f for f in target["failures"]}
        total = target["tasks"] or 0
        for number in range(1, total + 1):
            case = ET.SubElement(part, "testcase", classname=target["label"], name=suite.name(number - 1))
            found = failed.get(number)
            if not found:
                continue
            # With repeats, a failed task counts for a limit on the count only if it failed in a repeat that broke this limit.
            gates = target["gates_failed"] if "repeats" not in target else [
                gate for run in target["repeats"] if run["repeat"] in found["failed_in"] for gate in run["gates_failed"]]
            blocks = "below_minimum" in gates or ("new_failure" in target["gates_failed"] and found["newly_failed"])
            message = ", ".join(found["codes"]) + (" (newly failed)" if found["newly_failed"] else "")
            if not blocks and SYSTEM_GATE in gates and suite.tasks[number - 1]["system"] is not None:
                blocks, message = True, message + " (counts for --min-system-passed, %s)" % OURS
            message += ", " + repeats.failed_words(found) if "repeats" in target else ""
            entry = ET.SubElement(case, "failure" if blocks else "skipped", type=found["codes"][0], message=message if blocks
                                  else "failed outside the limits of this run: " + message)
            text = WRITTEN + ", ".join(found["written_to_find"]) if found["written_to_find"] else ""
            if include:
                text += "\nprompt: %s" % found["prompt"]
                text += "".join("\nanswer of repeat %d: %s" % (a["repeat"], a["answer"]) for a in found["answers"]) \
                    if "answers" in found else "\nanswer: %s" % found["answer"]
            entry.text = clean(text)
            counts["failures" if blocks else "skipped"] += 1
        part.set("tests", str(len(part.findall("testcase"))))
        for name, value in counts.items():
            part.set(name, str(value))
    return ET.tostring(top, encoding="utf-8", xml_declaration=True)


def write(path, data):
    """Create a new file, private if it can hold answers."""
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as stream:
        stream.write(data)


def results(args, command, suite, minimum, baseline, targets, code, times=(None, None)):
    """The bytes for --junit and --json by their paths."""
    found, targets = {}, [dict(target, reason_code=reasons.code_in(target["reason"])) for target in targets]
    if args.junit:
        found[args.junit] = junit(suite, targets, args.include_answers) + b"\n"
    if args.json:
        data = summary(command, suite, minimum, baseline, targets, code, args.include_answers, args.min_system_passed,
                       args.max_newly_failed or 0, times)
        data.update(new_settings(args))
        found[args.json] = (json.dumps(data, indent=2) + "\n").encode("ascii")
    return found


def new_settings(args):
    """Non-default checks and sampling options for the JSON file."""
    if getattr(args, "validate_schema", False):
        return {"validate_schema": True}
    if not repeats.given(args):
        return {}
    first = repeats.asked(args)
    return {"repeat": args.repeat, "asked_with": dict(first, seeds=[repeats.seed_of(first, i + 1) for i in range(args.repeat)])}


def replace(path, data):
    """Write one of our own files. A reader sees the old file or the new one, never a part. The name in between is a free one."""
    file, pending = tempfile.mkstemp(".new", Path(path).name + ".", str(Path(path).parent))
    try:
        with open(file, "wb") as stream:
            stream.write(data)
        os.replace(pending, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(pending)
        raise


def write_results(files, ours=()):
    for path, data in files.items():
        if is_ours(path, ours):
            os.unlink(path)
        try:
            write(path, data)
        except FileExistsError:
            raise Stop("a file with the name of --junit or --json was made during the run. It was not changed. Give another "
                       "name.") from None


# ---------------------------------------------------------------- options that both commands have

class Parser(endpoint.Parser):
    """The parser of quantcheck endpoint under another name. Its errors never repeat a value that can be a key."""

    def error(self, message):
        said = io.StringIO()
        with contextlib.redirect_stderr(said), contextlib.suppress(SystemExit):
            super().error(message)
        cli.note(said.getvalue().strip().replace("quantcheck endpoint", self.prog))
        self.exit(2)


def whole(text):
    """A whole number from 0. The name is for Parser.error."""
    value = int(text)
    if not 0 <= value < 10**6:
        raise ValueError
    return value


whole.__name__ = "whole number"


def repeat_count(text):
    value = int(text) if re.fullmatch("[0-9]{1,2}", text) else 0
    if not 1 <= value <= MOST_REPEATS:
        raise ValueError
    return value


endpoint.KINDS["repeat_count"] = "a whole number from 1 to %d" % MOST_REPEATS


def add_options(parser):
    parser.add_argument("--max-newly-failed", type=whole, metavar="N",
                        help="with --baseline: flag a run only if more than N tasks newly failed (default 0). This is " + OURS)
    parser.add_argument("--min-system-passed", type=endpoint.positive(int), metavar="N",
                        help="flag a run in which fewer than N of the tasks with a system message pass (default: off). "
                             "This is " + OURS)
    parser.add_argument("--max-tokens", type=endpoint.positive(int), default=MAX_TOKENS, metavar="N",
                        help="limit for one answer (default %d). A model that reasons first can need far more" % MAX_TOKENS)
    parser.add_argument("--timeout", type=endpoint.positive(float), default=endpoint.TIMEOUT, metavar="SECONDS",
                        help="longest wait for one reply of a server (default %d)" % endpoint.TIMEOUT)
    parser.add_argument("--repeat", type=repeat_count, default=1, metavar="N",
                        help="ask everything N times, from 1 to %d (default 1), and show which tasks change" % MOST_REPEATS)
    endpoint.add_seed_options(parser)
    parser.add_argument("--allow-http", action="store_true",
                        help="allow http to another machine. The key and the prompts can then be read on the way")
    endpoint.add_server_options(parser)
    parser.add_argument("--llama-bin", metavar="DIR", help="folder with llama-server, for a GGUF file")
    group = parser.add_argument_group("result files for CI")
    group.add_argument("--junit", metavar="FILE", help="new JUnit XML, one test case for each task and target")
    group.add_argument("--json", metavar="FILE", help="new JSON summary (%s)" % SCHEMA)
    group.add_argument("--include-answers", action="store_true",
                       help="put the prompt and the answer of each failed task into these two files. They are left out else")


def options_of(args):
    return {name: getattr(args, name) for name in (
        "max_tokens", "timeout", "no_seed", "allow_http", "llama_bin", "key_header", "max_tokens_field", "strip_thinking",
        "seed", "temperature")}


def options_of_repeat(args, repeat):
    """The options for one repeat. At a temperature above 0 each repeat has its own seed."""
    options = options_of(args)
    if repeat and args.temperature and not args.no_seed:
        options["seed"] = repeats.seed_of(repeats.asked(args), repeat)
    return options


def check_settings(args, files, server):
    """Refuse --seed and --temperature for a GGUF file, and a last seed that is too large. "server" says how to go on."""
    if files and (args.seed is not None or args.temperature is not None):
        raise Stop(FILE_SETTINGS % server)
    if (repeats.seed_of(repeats.asked(args), args.repeat) or 0) > endpoint.MAX_SEED:
        raise Stop("--seed is too large for %d repeats. At a temperature above 0 each repeat has the next seed, and the last one "
                   "must not be above %d." % (args.repeat, endpoint.MAX_SEED))


def server_options(args):
    """The given options that change only what a server gets. A GGUF file is always asked in one way."""
    given = vars(args).get("given", {})
    return [option for option, there in (
        ("--no-seed", args.no_seed), ("--strip-thinking", args.strip_thinking), ("--allow-http", args.allow_http),
        ("--key-header", args.key_header is not None), ("--max-tokens-field", "max_tokens_field" in given),
        ("--timeout", "timeout" in given)) if there]


def check_minimum(value, suite):
    if value is not None and not 1 <= value <= len(suite.tasks):
        raise Stop("--min-passed must be from 1 to %d, the number of tasks." % len(suite.tasks))


def check_allowed(value, baseline, suite):
    if value is not None and baseline is None:
        raise Stop("--max-newly-failed needs --baseline, because nothing can newly fail without one. Add --baseline, or leave "
                   "it out.")
    if value is not None and value >= len(suite.tasks):
        raise Stop("--max-newly-failed must be from 0 to %d, because a larger number can never flag a run of %d tasks."
                   % (len(suite.tasks) - 1, len(suite.tasks)))


def check_system_minimum(value, suite):
    if value is None:
        return
    if not suite.system_tasks:
        raise Stop("--min-system-passed cannot be used here: no task of this task file has a system message. Leave it out.")
    if value > suite.system_tasks:
        raise Stop("--min-system-passed must be from 1 to %d, the number of tasks with a system message." % suite.system_tasks)


def listed_models(server):
    """The model names in the list of a server, or None if it gives no list."""
    rows = server.page(server.url[:-len("/chat/completions")] + "/models", first=False).get("data")
    if not isinstance(rows, list):
        return None
    names = [r["id"] for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"].isprintable()]
    if server.leaks(names):
        raise Stop("the model list of the server repeats the key, so it is not shown.")
    return names


def names(models, private=False):
    """Model names for a message. "private" is for a text that is saved: a name that is a path loses its folders."""
    more = len(models) - NAMES_SHOWN
    found = [(shown(m) or card.NO_NAME) if private else ascii(m)[1:-1] for m in models[:NAMES_SHOWN]]
    return ", ".join(found) + (" and %d more" % more if more > 0 else "")


def is_listed(model, names):
    return names is None or model in names or model + ":latest" in names


def needs_llama(root, folder):
    """None if llama-server is there, else what is missing. The same lookup as in quantcheck doctor."""
    if doctor.load(root, "compare_fp16").find_binary("llama-server", folder):
        return None
    return "llama-server not found. Fix: %s." % doctor.llama_fix("llama-server", folder).rstrip(".")
