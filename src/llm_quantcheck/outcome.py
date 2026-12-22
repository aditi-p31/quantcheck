"""What quantcheck quick and quantcheck sweep share: collect a record, read its result again, write result files.

Every result comes from the command line of harness/text_screen.py. Nothing here grades an answer.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

from llm_quantcheck import __version__, card, cli, doctor, endpoint, packs

SCHEMA = "quantcheck.summary.v1"
MAX_TOKENS = 96  # docs/cli.md, HTTP 500 for a repeated token: with 99 or less such an answer can still be scored
SHOWN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._:/+()@,=-]{0,199}")  # cannot break a table or start a formula
NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
SCREEN = "harness/text_screen.py"


class Stop(Exception):
    """A one-line reason. "code" is the exit code of the screen, or 2. "new" is what stderr does not have yet."""

    def __init__(self, message, code=2, new=None):
        super().__init__(message)
        self.code, self.new = code, message if new is None else new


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
    return text


class Suite:
    """One task file: a pack or the user's own."""

    def __init__(self, root, path):
        problems = cli.text_problems(["--tasks", str(path)])
        if problems:
            raise Stop(" ".join(problems))
        self.path = str(path)
        self.data = card.read(self.path, "--tasks")
        self.sha256 = card.sha256(self.data)
        try:
            self.tasks = doctor.load(root, "text_checks").load_tasks(self.path)
        except ValueError as exc:
            raise Stop("--tasks: %s." % exc) from None
        self.pack = packs.find(self.sha256)
        self.about = packs.about()["packs"][self.pack] if self.pack else None

    def name(self, number):
        """How a task is named in a file that others may read. An own task ID can be private, a number is not."""
        return self.tasks[number]["id"] if self.pack else "task_%03d" % (number + 1)

    def looks_for(self, number):
        return self.about["tasks"][self.tasks[number]["id"]] if self.pack else []

    def shown(self):
        return "pack " + self.pack if self.pack else "own task file"


class Tee(io.TextIOBase):
    """Passes stderr on, in the words of our command, and keeps the lines."""

    def __init__(self, stream, place):
        self.stream, self.place, self.kept = stream, place, []

    def write(self, text):
        text = in_our_words(text, self.place)
        self.kept.append(text)
        if self.stream is not None:
            self.stream.write(text)
        return len(text)

    def flush(self):
        if self.stream is not None:
            self.stream.flush()

    def reason(self):
        lines = [line for line in "".join(self.kept).splitlines() if line.startswith("quantcheck")]
        return re.sub(r"^quantcheck[a-z ]*: ", "", lines[-1]) if lines else ""


def run(work, place="--base-url"):
    """Run one of our commands. Returns (exit code, its result on stdout, the last reason on stderr)."""
    out, err = io.StringIO(), Tee(sys.stderr, place)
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


def server_record(root, installed, suite, target, answers, record, options, place):
    """Ask one server through quantcheck endpoint. No limits are given here, so only a failed run is not 0."""
    args = ["--tasks=" + suite.path, "--url=" + target["url"], "--model=" + target["model"],
            "--save-answers=" + str(answers), "--save=" + str(record), "--max-tokens=%d" % options["max_tokens"],
            "--timeout=%s" % options["timeout"]]
    args += ["--key-env=" + target["key_env"]] if target.get("key_env") else []
    args += [flag for flag in ("--no-seed", "--allow-http") if options[flag[2:].replace("-", "_")]]
    finish(record, *run(lambda: endpoint.main(args, root, installed), place))


def file_record(suite, path, record, options):
    """Run one GGUF through quantcheck text --model, which also accepts an hf: input."""
    args = ["text", "--tasks=" + suite.path, "--model=" + path, "--save=" + str(record),
            "--max-tokens=%d" % options["max_tokens"]]
    args += ["--llama-bin=" + options["llama_bin"]] if options["llama_bin"] else []
    finish(record, *run(lambda: cli.main(args)))


def finish(record, code, found, reason):
    if code == 130:
        raise KeyboardInterrupt
    if code or found.get("status") != "measured" or not os.path.isfile(record):
        said = found.get("reason")
        short = "the text screen stopped: %s." % said if said else ""
        raise Stop(("%s %s" % (short, reason)).strip() or "no result", code or 2, short if reason else None)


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
            raise Stop("the text screen does not accept the record: %s" % report.get("reason", "no result"))
        cases = {case.get("name"): case for case in ET.parse(str(xml)).getroot()}
    failures = []
    for number in range(len(suite.tasks)):
        outcome = next(iter(cases["task_%03d" % (number + 1)]), None)
        if outcome is not None:
            failures.append({"number": number + 1, "task": suite.name(number), "codes": outcome.text.split(","),
                             "newly_failed": outcome.get("message") == "new_failure" if baseline else None,
                             "looks_for": suite.looks_for(number)})
    if len(failures) != report["failed"]:
        raise Stop("the result and the JUnit file of the text screen do not agree")
    return report, failures


def answers_of(record):
    """The answers in a record, in the order of the tasks."""
    return [row["answer"] for row in card.parse(card.decode(card.read(str(record), "record"), "record"))["rows"]]


def with_answers(suite, record, failures):
    texts = answers_of(record)
    return [dict(f, prompt=suite.tasks[f["number"] - 1]["prompt"], answer=texts[f["number"] - 1]) for f in failures]


def no_text(failures):
    """How many answers hit the token limit and have no text."""
    return sum({"truncated", "empty_answer"} <= set(f["codes"]) for f in failures)


def no_text_hint(max_tokens):
    return ("hit the limit of %d tokens and gave no text. A model that reasons first can do this and still work. Try a larger "
            "--max-tokens with a new --out-dir." % max_tokens)


def limits_text(minimum, tasks, baseline=None):
    """The limits in words, for a heading. They are options of our command and in no record."""
    found = ["at least %d of %d tasks must pass" % (minimum, tasks)] if minimum is not None else []
    found += ["no task may fail that passed in the baseline %s" % baseline] if baseline else []
    return " and ".join(found) or "none"


# ---------------------------------------------------------------- result files for CI

def new_files(paths, root, installed, ours=()):
    """Refuse result files that cannot be written, before anything is asked. "ours" are digests of files to replace."""
    given = {option: path for option, path in paths.items() if path is not None}
    if len({os.path.realpath(p) for p in given.values()}) != len(given):
        raise Stop("two outputs have the same name.")
    for option, path in given.items():
        if installed and cli.inside(path, root.parent):
            raise Stop("refusing to write inside the installed package. Give an output path outside it.")
        problems = [] if is_ours(path, ours) else cli.text_problems(["--save", path])
        if problems:
            raise Stop(problems[0].replace("--save", option))


def is_ours(path, digests):
    """True if this file has one of the digests, so nobody changed it since our command wrote it."""
    return os.path.isfile(path) and not os.path.islink(path) and card.sha256(Path(path).read_bytes()) in digests


def summary(command, suite, minimum, baseline, targets, code, include):
    """The object for --json. Each target has the keys of row() and its failures."""
    return {"schema": SCHEMA, "command": command, "tool": "QuantCheck", "tool_version": __version__,
            "pack": suite.pack, "tasks_sha256": suite.sha256,
            "limits": {"minimum_passed": minimum, "baseline": baseline,
                       "fail_on_regression": baseline is not None},
            "includes_answers": include, "exit_code": code, "targets": targets}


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
        if target["state"] != "answered":
            case = ET.SubElement(part, "testcase", classname=target["label"], name="target")
            ET.SubElement(case, "error", type=target["state"], message=clean(target["reason"]))
            counts["errors"] = 1
        failed = {f["number"]: f for f in target["failures"]}
        total = target["tasks"] or 0
        for number in range(1, total + 1):
            case = ET.SubElement(part, "testcase", classname=target["label"], name=suite.name(number - 1))
            found = failed.get(number)
            if not found:
                continue
            blocks = "below_minimum" in target["gates_failed"] or (
                "new_failure" in target["gates_failed"] and found["newly_failed"])
            message = ", ".join(found["codes"]) + (" (newly failed)" if found["newly_failed"] else "")
            entry = ET.SubElement(case, "failure" if blocks else "skipped", type=found["codes"][0], message=message if blocks
                                  else "failed outside the limits of this run: " + message)
            text = "looks for: " + ", ".join(found["looks_for"]) if found["looks_for"] else ""
            if include:
                text += "\nprompt: %s\nanswer: %s" % (found["prompt"], found["answer"])
            entry.text = clean(text)
            counts["failures" if blocks else "skipped"] += 1
        part.set("tests", str(total + counts["errors"]))
        for name, value in counts.items():
            part.set(name, str(value))
    return ET.tostring(top, encoding="utf-8", xml_declaration=True)


def write(path, data):
    """Create a new file, private if it can hold answers."""
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as stream:
        stream.write(data)


def results(args, command, suite, minimum, baseline, targets, code):
    """The bytes for --junit and --json by their paths."""
    found = {}
    if args.junit:
        found[args.junit] = junit(suite, targets, args.include_answers) + b"\n"
    if args.json:
        data = summary(command, suite, minimum, baseline, targets, code, args.include_answers)
        found[args.json] = (json.dumps(data, indent=2) + "\n").encode("ascii")
    return found


def write_results(files, ours=()):
    for path, data in files.items():
        if is_ours(path, ours):
            os.unlink(path)
        write(path, data)


# ---------------------------------------------------------------- options that both commands have

class Parser(endpoint.Parser):
    """The parser of quantcheck endpoint under another name. Its errors never repeat a value that can be a key."""

    def error(self, message):
        said = io.StringIO()
        with contextlib.redirect_stderr(said), contextlib.suppress(SystemExit):
            super().error(message)
        cli.note(said.getvalue().strip().replace("quantcheck endpoint", self.prog))
        self.exit(2)


def add_options(parser):
    parser.add_argument("--max-tokens", type=endpoint.positive(int), default=MAX_TOKENS, metavar="N",
                        help="limit for one answer (default %d). A model that reasons first can need far more" % MAX_TOKENS)
    parser.add_argument("--timeout", type=endpoint.positive(float), default=endpoint.TIMEOUT, metavar="SECONDS",
                        help="longest wait for one reply of a server (default %d)" % endpoint.TIMEOUT)
    parser.add_argument("--no-seed", action="store_true", help="leave out the seed, for a server that refuses it")
    parser.add_argument("--allow-http", action="store_true",
                        help="allow http to another machine. The key and the prompts can then be read on the way")
    parser.add_argument("--llama-bin", metavar="DIR", help="folder with llama-server, for a GGUF file")
    group = parser.add_argument_group("result files for CI")
    group.add_argument("--junit", metavar="FILE", help="new JUnit XML, one test case for each task and target")
    group.add_argument("--json", metavar="FILE", help="new JSON summary (%s)" % SCHEMA)
    group.add_argument("--include-answers", action="store_true",
                       help="put the prompt and the answer of each failed task into these two files. They are left out else")


def options_of(args):
    return {name: getattr(args, name) for name in ("max_tokens", "timeout", "no_seed", "allow_http", "llama_bin")}


def check_minimum(value, suite):
    if value is not None and not 1 <= value <= len(suite.tasks):
        raise Stop("--min-passed must be from 1 to %d, the number of tasks." % len(suite.tasks))


def listed_models(server):
    """The model names in the list of a server, or None if it gives no list."""
    rows = server.page(server.url[:-len("/chat/completions")] + "/models").get("data")
    if not isinstance(rows, list):
        return None
    names = [r["id"] for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"].isprintable()]
    if server.leaks(names):
        raise Stop("the model list of the server repeats the key, so it is not shown.")
    return names


def is_listed(model, names):
    return names is None or model in names or model + ":latest" in names


def needs_llama(root, folder):
    """None if llama-server is there, else what is missing. The same lookup as in quantcheck doctor."""
    if doctor.load(root, "compare_fp16").find_binary("llama-server", folder):
        return None
    return "llama-server not found. Fix: %s." % doctor.llama_fix("llama-server", folder).rstrip(".")
