"""The quantcheck command. It finds a script from the repository and runs it unchanged.

The script's stdout and exit code are kept. Hints from this file go to stderr.
"""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import types

from llm_quantcheck import __version__

PACKAGE = Path(__file__).resolve().parent
BUNDLED = PACKAGE / "_repo"
MARKERS = ("smoke_suite_v1.json", "harness/intoto.py")
RECORD = "examples/intoto/qwen2.5-coder-3b-instruct-q2_K"


class Command:
    """One sub-command.

    script    file to run, relative to the resource root
    prefix    arguments placed before the user's own
    outputs   options that name a file or folder the script writes
    position  index of a positional output path, if there is one
    usage     help text for scripts that have no --help of their own
    count     exact number of arguments, for scripts that would name themselves in the error
    """

    def __init__(self, script, summary, prefix=(), outputs=(), position=None, usage=None, count=None):
        self.script, self.summary, self.prefix = script, summary, prefix
        self.outputs, self.position, self.usage, self.count = outputs, position, usage, count


DEMO_USAGE = """usage: quantcheck demo [text | code | ci]

Offline demos on bundled data. No model or download is needed. Without a name you
see the saved answers of a real model, before and after its file was damaged.

  text   two builds with the same total, one new failure
  code   check the archived code screen record. Expect review_required, 0 of 15
  ci     self-test of the job that compares two service exports
"""

DEMOS = {
    "text": Command("examples/text/demo.py", "text regression demo"),
    "code": Command("harness/intoto.py", "archived code screen", prefix=("verify-run", RECORD)),
    "ci": Command("examples/text/ci/demo.py", "self-test of the export job"),
}

COMMANDS = {
    "verify": Command("harness/intoto.py", "check a saved code screen record folder", prefix=("verify-run",)),
    "digests": Command("harness/check_digests.py", "compare saved model digests with seven historical records"),
    "text": Command("harness/text_screen.py", "check saved answers, or one GGUF, against your own tasks",
                    outputs=("--save", "--junit")),
    "convert-chat": Command(
        "examples/text/from_chat.py", "turn saved chat requests and replies into an answers file", position=2, count=3,
        usage="""usage: quantcheck convert-chat TASKS.jsonl CAPTURES.jsonl NEW_ANSWERS.jsonl

Convert paired, non-streaming chat requests and replies into one private answers
file for "quantcheck text --answers". NEW_ANSWERS.jsonl must not exist yet.
"""),
    "check-exports": Command(
        "examples/text/ci/check.py", "CI job: compare a candidate export with a reference", position=1, count=2,
        usage="""usage: quantcheck check-exports CANDIDATE.jsonl NEW_REPORT.xml

Compare two service exports and write a JUnit report. The policy comes from these
environment variables: QC_TASKS, QC_TASKS_SHA256, QC_REFERENCE, QC_REFERENCE_MODEL,
QC_REFERENCE_SHA256, QC_CANDIDATE_MODEL, QC_CANDIDATE_SHA256, QC_MIN_PASSED.
Exit 0 passed, 1 policy broken, 2 invalid. Guide:
https://github.com/aditi-p31/quantcheck/blob/main/examples/text/ci/README.md
"""),
    "review": Command(
        "examples/ci/review.py", "CI job: turn one check into a pass or hold decision with a receipt", position=2,
        usage="""usage: quantcheck review text CANDIDATE.jsonl NEW_ATTEMPT_DIR
       quantcheck review code SCREEN_DIR NEW_ATTEMPT_DIR
       quantcheck review confirm {text,code} ATTEMPT_DIR

Run one check on recorded data, or confirm a saved decision. The settings come from
these environment variables:

  text          QC_TASKS, QC_TASKS_SHA256, QC_REFERENCE, QC_REFERENCE_MODEL,
                QC_REFERENCE_SHA256, QC_CANDIDATE_MODEL, QC_CANDIDATE_SHA256,
                QC_MIN_PASSED
  code          QC_MODEL_SHA256, QC_STATEMENT_SHA256
  confirm text  QC_RECEIPT_SHA256, QC_TASKS_SHA256, QC_REFERENCE_SHA256,
                QC_CANDIDATE_SHA256, QC_MIN_PASSED
  confirm code  QC_RECEIPT_SHA256, QC_MODEL_SHA256, QC_STATEMENT_SHA256

NEW_ATTEMPT_DIR must not exist yet. Use a new attempt folder after every failed run.
The only pass is exit 0 with {"decision": "pass"}. Guide:
https://github.com/aditi-p31/quantcheck/blob/main/examples/ci/README.md
"""),
    "compare": Command("harness/compare_fp16.py", "compare GGUF builds with a full-precision reference",
                       outputs=("--out-dir", "--logits-dir")),
    "screen": Command("harness/screen_intoto.py", "run the 15-task code screen on one Ollama tag",
                      outputs=("--out-dir",)),
}
# argparse prints "quantcheck verify-run" in the usage of "verify", so that spelling works too.
ALIASES = {"verify-run": "verify"}

GROUPS = (
    ("No model needed", ("demo", "verify", "digests", "text", "convert-chat", "check-exports", "review", "card",
                         "report", "label", "flicker", "doctor", "packs")),
    ("Running server or GGUF file with llama.cpp", ("quick", "sweep")),
    ("Needs a running model server", ("endpoint", "tools")),
    ("Files on the Hugging Face Hub", ("hub ls", "fetch")),
    ("Needs llama.cpp", ("compare", "text --model")),
    ("Needs Ollama and evalplus", ("screen",)),
)
SUMMARIES = {
    "card": "print a short public text about one saved result, or check such a text",
    "demo": "see what a broken model looks like. More demos: text, code, ci",
    "doctor": "show what is installed and which sub-commands are ready",
    "endpoint": "ask an OpenAI-compatible server your own tasks and check the answers",
    "fetch": "download GGUF files, verify them and print where they are",
    "flicker": "live captions: how much shown text a model takes back while the sentence grows",
    "hub ls": "list the GGUF files of a repository with their sizes",
    "label": "read the answers of a sweep or of saved files side by side, label them and count the labels",
    "packs": "list, inspect or export bundled tasks",
    "quick": "check one model with --model NAME or --gguf FILE.gguf",
    "report": "write one page about the folder of a quick run or of a sweep",
    "sweep": "the same tasks on many builds, one after another, in one table",
    "tools": "check if a model still calls tools (functions) properly",
    "text --model": "run your own tasks on one GGUF, a local file or an hf: input",
}

# Printed to stderr after a demo that exits 0.
DEMO_NOTES = {
    "text": (
        "Expected result: flagged. Two made-up builds each pass 2 of 3 tasks, but the new one fails a task",
        "that used to pass. The demo exits 0. A real check with --fail-on-regression would exit 1 here.",
        "Next: quantcheck doctor, or quantcheck text --help to check your own answers. For a model on a running server: "
        "quantcheck quick --list"),
    "code": (
        "Expected result: review_required. The saved record of one archived q2_K build was checked offline.",
        "The build passed 0 of 15 tasks. The demo exits 0. quantcheck verify DIR --fail-on-flag would exit 3 here.",
        "Next: quantcheck doctor, or quantcheck verify DIR for your own record."),
    "ci": ("In an installed copy, check.py is quantcheck check-exports.",),
}
TEXT_GUIDES = (
    "Example input files: https://github.com/aditi-p31/quantcheck/blob/main/examples/text/README.md",
    "Task rules: https://github.com/aditi-p31/quantcheck/blob/main/examples/text/CONTRACT.md",
)

HUB_GUIDE = ("A model can also be a file on the Hugging Face Hub, hf:OWNER/REPO/FILE.gguf. quantcheck then downloads "
             "it before the script starts. See quantcheck fetch --help.")
# Options that take a model file, and whether the script accepts LABEL=PATH there.
MODEL_OPTIONS = {"compare": (("--reference", "--quantized"), True), "text": (("--model",), False)}


def find_root(bundled=BUNDLED, package=PACKAGE):
    """Return (root, installed). The root is None if the scripts are missing."""
    for root, installed in ((bundled, True), (package.parents[1], False)):
        if all((root / name).is_file() for name in MARKERS):
            return root, installed
    return None, False


def help_text():
    lines = ["usage: quantcheck <sub-command> [arguments]", "",
             "Check a quantized model before you release it."]
    for title, names in GROUPS:
        lines += ["", title + ":"]
        for name in names:
            summary = SUMMARIES.get(name) or COMMANDS[name].summary
            lines.append("  %-14s %s" % (name, summary))
    lines += ["", "Run quantcheck <sub-command> --help for its options.",
              "Run quantcheck --version for the version."]
    return "\n".join(lines)


def output_paths(command, args):
    """Every path in args that the script would write to."""
    found = []
    for i, arg in enumerate(args):
        name, equals, value = arg.partition("=")
        # argparse may accept a shortened option, so match prefixes as well.
        if len(name) > 2 and any(option.startswith(name) for option in command.outputs):
            if equals:
                found.append(value)
            elif i + 1 < len(args):
                found.append(args[i + 1])
    if command.position is not None and len(args) > command.position:
        found.append(args[command.position])
    return found


def inside(path, folder):
    """True if path is folder or below it, also through links and for paths that do not exist yet.

    The scripts differ: some expand "~" and some do not, some drop ".." before they follow
    links and some after. A path is refused if any of these readings lands in the folder.
    """
    for form in (path, os.path.expanduser(path)):
        for real in (os.path.realpath(form), os.path.realpath(os.path.abspath(form))):
            for parent in (Path(real), *Path(real).parents):
                try:
                    if os.path.samefile(parent, folder):
                        return True
                except OSError:
                    continue
    return False


def run_script(script, args, name):
    """Run a script the way "python script.py" would, but with our name in its usage lines.

    runpy.run_path is close, but it resets sys.argv[0] to the script path, and argparse
    then prints the file name instead of the sub-command.
    """
    module = types.ModuleType("__main__")
    module.__file__ = str(script)
    code = compile(script.read_bytes(), str(script), "exec", dont_inherit=True)
    saved = sys.argv, sys.path[:], sys.modules["__main__"], sys.dont_write_bytecode
    sys.argv = [name, *args]
    sys.path.insert(0, str(script.parent))
    sys.modules["__main__"] = module
    sys.dont_write_bytecode = True  # never add cache files next to the scripts
    try:
        exec(code, module.__dict__)
    finally:
        sys.argv, sys.path[:], sys.modules["__main__"], sys.dont_write_bytecode = saved
    return 0


def isolate_git(root):
    """Stop the run record from naming a commit of the user's own repository.

    The screen asks git for the commit of the folder it runs from. After an install that
    folder is often a virtual environment inside some other project.
    """
    for name in ("GIT_DIR", "GIT_WORK_TREE"):
        os.environ.pop(name, None)
    known = os.environ.get("GIT_CEILING_DIRECTORIES")
    os.environ["GIT_CEILING_DIRECTORIES"] = str(root.parent) + (os.pathsep + known if known else "")


def note(*lines):
    """Print lines to stderr. Never fall back to stdout and never stop the command."""
    if sys.stderr is None:  # stderr is closed
        return
    try:
        if sys.stdout is not None:
            sys.stdout.flush()  # keep the script's own output first
        for line in lines:
            print(line, file=sys.stderr)
    except OSError:
        pass


def fail(message):
    note("quantcheck: " + message)
    return 2


def option_values(args, option):
    """Values given to one option, as "--name value" or "--name=value"."""
    found = []
    for i, arg in enumerate(args):
        name, equals, value = arg.partition("=")
        if name == option and equals:
            found.append(value)
        elif name == option and i + 1 < len(args) and not args[i + 1].startswith("--"):
            found.append(args[i + 1])
    return found


def hub_inputs(name, args):
    """Places in args that name a file on the Hub, as (index, text before it, hf: input)."""
    options, labels = MODEL_OPTIONS.get(name, ((), False))
    found = []
    for i, arg in enumerate(args):
        option, equals, value = arg.partition("=")
        if option in options and equals:
            before = option + "="
        elif i and args[i - 1] in options:
            before, value = "", arg
        else:
            continue
        label, _, rest = value.partition("=")
        if labels and label and "/" not in label and rest.startswith("hf:"):
            before, value = before + label + "=", rest
        if value.startswith("hf:"):
            found.append((i, before, value))
    return found


class Ready(BaseException):
    """Raised in a rehearsal at the first step that needs the model files. The scripts do not catch it."""


@contextlib.contextmanager
def replaced(module, **values):
    saved = {name: getattr(module, name) for name in values}
    vars(module).update(values)
    try:
        yield
    finally:
        vars(module).update(saved)


def rehearse(root, name, args, places):
    """Let the script do its own checks up to the first step that needs a model.

    Returns None if it gets that far, "" if it refuses its arguments, or its error line.
    No program is started and nothing is written outside a temporary folder.
    """
    from llm_quantcheck import doctor, hub

    def ready(*_):
        raise Ready

    err = io.StringIO()
    with tempfile.TemporaryDirectory(prefix="quantcheck-") as folder, contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(err):
        try:
            if name == "text":
                script = doctor.load(root, "text_screen")
                with replaced(script, live=ready):
                    script.main(args)
                return ""  # its report on stdout says why
            args = list(args)
            for i, before, value in places:  # empty files with the names that the downloads will have
                spec = hub.parse_spec(value)
                revision = hashlib.sha256(spec.revision.encode("utf-8")).hexdigest()
                path = hub.cached_path(folder, spec.repository, revision, spec.file)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                open(path, "ab").close()
                args[i] = before + path
            script = doctor.load(root, "compare_fp16")
            parser = script.build_parser()
            parse = parser.parse_args

            def parse_args(argv):
                options = parse(argv)
                options.out_dir = os.path.join(folder, "out")
                return options
            parser.parse_args = parse_args
            with replaced(script, build_parser=lambda: parser, llama_version=ready):
                script._dispatch(args, {})
        except Ready:
            return None
        except SystemExit:
            return ""
    return (err.getvalue().splitlines() or [""])[-1]


def usable_out_dir(path):
    """True if compare can use this folder: it is empty, or it can be created."""
    path = os.path.abspath(os.path.expanduser(path))
    if os.path.lexists(path) and (os.path.islink(path) or not os.path.isdir(path) or os.listdir(path)):
        return False
    while not os.path.lexists(path):
        path = os.path.dirname(path)
    return os.path.isdir(path) and os.access(path, os.W_OK)


def hub_blockers(root, name, args, places):
    """Reasons not to download yet, because the script would stop anyway.

    Returns None if the script itself reports the problem, for example with wrong options.
    """
    from llm_quantcheck import doctor, hub
    try:
        problem = rehearse(root, name, args, places)
    except hub.HubError:
        return []  # an unusable hf: input. hub.fetch says why, also before any request
    if problem == "":
        return None
    if name == "text":
        folder = (option_values(args, "--llama-bin") or [None])[-1]
        if not doctor.load(root, "compare_fp16").find_binary("llama-server", folder):
            return ["quantcheck text: llama-server not found", "fix: " + doctor.llama_fix("llama-server", folder)]
        return ["quantcheck text: " + p for p in text_problems(args)]
    options = compare_options(root, args)
    if problem is None:
        try:
            usable = usable_out_dir(options.out_dir)
        except OSError:
            usable = False
        if usable:
            return []
        problem = "error: --out-dir must be a new or empty folder in a place you can write to"
    problem = problem.partition("error: ")[2] or problem
    if options.share_only and not problem.startswith(("llama.cpp binaries not found", "--out-dir")):
        problem = "the comparison cannot start. Run it without --share-only to see why."  # the reason can hold a name
    return ["quantcheck compare: " + problem]


def fetch_models(root, name, args):
    """Replace every hf: input by the path of a verified local file. Returns (args, exit code or None)."""
    places = hub_inputs(name, args)
    blockers = hub_blockers(root, name, args, places) if places else None
    if blockers is None:
        return args, None
    if blockers:
        note(*blockers, "Nothing was downloaded.")
        return args, 2
    from llm_quantcheck import hub
    # The user of --share-only asked for output without names. Only messages for "tell" are shown.
    private, stderr = "--share-only" in args, sys.stderr
    quiet = contextlib.redirect_stderr(io.StringIO()) if private else contextlib.nullcontext()
    paths = []

    def tell(line):
        with contextlib.redirect_stderr(stderr):
            note(line)

    def work():
        found = hub.fetch([spec for _, _, spec in places], single=True, tell=tell if private else None)
        paths.extend(items[0]["path"] for items in found)
    with quiet:
        code = hub.finish(work)
    if code:
        if private:
            note("quantcheck compare: a file from the Hub is not available. Use quantcheck fetch to see why.")
        return args, code
    args = list(args)
    for (i, before, _), path in zip(places, paths):
        args[i] = before + path
    return args, None


def not_a_record(path):
    """True for a file that --save did not write, such as an answers file. A pipe is not read, it gives its text once."""
    if not os.path.isfile(path) or os.path.realpath(path).startswith("/dev/"):
        return False
    try:
        with open(path, "rb") as file:
            record = json.load(file)
    except OSError:
        return False
    except (ValueError, RecursionError):  # more than one line, or no JSON
        return True
    return not (isinstance(record, dict) and "sha256" in record)


def text_problems(args):
    """Name the "text" options whose files cannot work. The paths stay out of shared logs."""
    found = []
    for option in ("--tasks", "--answers", "--replay", "--model", "--baseline"):
        for value in option_values(args, option):
            if option == "--model" and value.startswith("hf:"):
                continue
            if not os.path.exists(value):
                found.append(option + ": file not found.")
            elif os.path.isdir(value):
                found.append(option + ": this is a folder, not a file.")
            elif option in ("--replay", "--baseline") and not_a_record(value):
                found.append(option + ": this file is not a record. Give the file that an earlier run wrote with --save. "
                             "To make one from saved answers, run quantcheck text --tasks TASKS --answers ANSWERS "
                             "--save RECORD.")
    for option in ("--save", "--junit"):
        for value in option_values(args, option):
            parent = os.path.dirname(value) or "."
            if os.path.lexists(value):
                found.append(option + ": the target already exists. Give a new file name.")
            elif not os.path.isdir(parent):
                found.append(option + ": the parent folder does not exist.")
            elif not os.access(parent, os.W_OK):
                found.append(option + ": the parent folder is not writable.")
    return found


def compare_options(root, args):
    """What the script reads from its arguments, or None for a help page or wrong arguments."""
    from llm_quantcheck import doctor
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return doctor.load(root, "compare_fp16").build_parser().parse_args(args)
    except SystemExit:
        return None


def compare_problems(root, args):
    """Fixes for llama.cpp programs that "compare" needs and cannot find.

    The script looks for them only after it has created the output folder, and it then
    refuses that folder on the next try.
    """
    from llm_quantcheck import doctor
    script, options = doctor.load(root, "compare_fp16"), compare_options(root, args)
    if options is None:
        return []  # the script says it better
    if options.share_only:
        return []  # its only output is one JSON object, also for this error
    names = ["llama-perplexity"] + (["llama-server"] if options.prompts else [])
    missing = [n for n in names if not script.find_binary(n, options.llama_bin)]
    fixes = dict.fromkeys(doctor.llama_fix(n, options.llama_bin) for n in missing)
    return ["quantcheck: %s not found" % " and ".join(missing), *("fix: " + f for f in fixes)] if missing else []


def explain(name, kind, args, code, problems):
    """Say on stderr what a result means where the script's own output leaves it open."""
    if name == "demo" and not code:
        note(*DEMO_NOTES[kind])
    elif name == "text" and code == 2:
        note(*("quantcheck text: " + p for p in problems), "Run quantcheck text --help for the options.")
    elif name == "text" and not code and ("-h" in args or "--help" in args):
        note(*TEXT_GUIDES, HUB_GUIDE)
    elif name == "compare" and not code and args in (["-h"], ["--help"]):
        note(HUB_GUIDE)
    elif name == "verify" and code == 2:  # only wrong arguments end with 2, never a checked record
        note("Run quantcheck verify --help for the options.")
    elif name == "verify" and code == 1 and not any(os.path.isdir(a) for a in args):
        note("quantcheck verify: the record path is not a folder.")


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(help_text())
        return 0
    if args[0] == "--version":
        print("quantcheck " + __version__)
        return 0
    name, args = args[0], args[1:]
    name = ALIASES.get(name, name)
    wants_help = args in (["-h"], ["--help"])
    kind = None
    root, installed = find_root()

    if name in ("text", "endpoint", "card", "packs"):
        from llm_quantcheck import packs
        if name == "packs":
            return packs.main(args)
        try:
            args = packs.resolve_args(args)
        except packs.PackError as exc:
            return fail(str(exc))
    if name == "quick":
        from llm_quantcheck import quick
        return quick.main(args, root, installed)
    if name == "sweep":
        from llm_quantcheck import sweep
        return sweep.main(args, root, installed)
    if name == "tools":
        from llm_quantcheck import tools
        return tools.main(args, root, installed)
    if name == "report":
        from llm_quantcheck import report
        return report.main(args, root, installed)
    if name == "label":
        from llm_quantcheck import label
        return label.main(args, root, installed)
    if name == "flicker":
        from llm_quantcheck import flicker
        return flicker.main(args, root, installed)
    if name == "doctor":
        from llm_quantcheck import doctor
        return doctor.main(args, root, installed)
    if name in ("fetch", "hub"):
        from llm_quantcheck import hub
        return hub.fetch_main(args) if name == "fetch" else hub.hub_main(args)
    if name == "card":
        from llm_quantcheck import card
        return card.main(args, root)
    if name == "endpoint":
        from llm_quantcheck import endpoint
        return endpoint.main(args, root, installed)
    if name == "demo":
        if "-h" in args or "--help" in args:
            print(DEMO_USAGE, end="")
            return 0
        if not args:
            from llm_quantcheck import demo
            return demo.main(root)
        kind = args.pop(0)
        if kind not in DEMOS:
            return fail("unknown demo %r. Use text, code or ci." % kind)
        if args:
            return fail("demo %s takes no more arguments." % kind)
        command = DEMOS[kind]
    elif name in COMMANDS:
        command = COMMANDS[name]
        if wants_help and command.usage:
            print(command.usage, end="")
            return 0
        if command.count is not None and len(args) != command.count:
            note(command.usage.rstrip())
            return 2
    else:
        return fail("unknown sub-command %r. Run quantcheck --help for the list." % name)

    if root is None:
        return fail("the bundled scripts are missing. Reinstall the package.")
    if installed:
        for path in output_paths(command, args):
            if inside(path, root.parent):
                return fail("refusing to write inside the installed package: %s. "
                            "Give an output path outside it." % path)
        isolate_git(root)
    if name == "compare":
        problems = compare_problems(root, args)
        if problems:
            note(*problems)
            return 2
    args, stop = fetch_models(root, name, args)
    if stop is not None:
        return stop
    if name == "review" and not args:
        note(command.usage.rstrip())
    # Look before the run, because the script may create the --save file itself.
    problems = text_problems(args) if name == "text" else []
    prefix = [str(root / p) if p == RECORD else p for p in command.prefix]
    # argparse adds "verify-run" to the usage line itself.
    label = "quantcheck" if "verify-run" in prefix else "quantcheck " + name
    try:
        code = run_script(root / command.script, prefix + args, label)
    except SystemExit as stop:  # most scripts end with sys.exit
        code = stop.code
    explain(name, kind, args, code, problems)
    return code  # may be a message, which sys.exit prints before it exits with 1
