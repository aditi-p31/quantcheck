"""The first check of one model: a bundled task pack, a running server or one GGUF file, one short screen of output."""
import contextlib
import datetime
import http.client
import json
import os
from pathlib import Path
import re
import shlex
import sys
import threading
import time

from llm_quantcheck import __version__, card, cli, endpoint, outcome, packs, reasons, short, signs
from llm_quantcheck.cli import note
from llm_quantcheck.outcome import Stop

HOST = "127.0.0.1"
# Default ports, read in the documentation or source of each program on 2026-12-22. docs/quick-reference.md has the links.
PORTS = (
    (11434, "Ollama"),
    (1234, "LM Studio"),
    (9931, "llama.cpp server"),
    (8080, "llama.cpp server before October 2026, MLX server or LocalAI"),
    (8000, "vLLM"),
    (1337, "Jan"),
    (5001, "KoboldCpp"),
    (5000, "text-generation-webui"),
)
WAIT = 2  # seconds for one read
LONGEST = 3  # seconds for all ports together, because they are asked at the same time
SIZE = 4 << 20  # bytes of one model list
GUIDE = "https://github.com/aditi-p31/quantcheck/blob/main/docs/quick.md"
RUN_FILE, RUN_SCHEMA = "run.json", "quantcheck.quick.run.v1"  # of a run on a GGUF file. A server run has answers.jsonl.run.json
RUN_NOTICE = ("Written by quantcheck quick. It is not a part of the record. The model file is named without its folders. The "
              "record has its SHA-256.")
WRITTEN, WRITTEN_SCHEMA = "result_files.json", "quantcheck.quick.result_files.v1"  # only in the folder of a stopped run
RESULTS = ("record.private.json", "card.md", "answers.jsonl", RUN_FILE)
OWN_NAMES = (*RESULTS, "answers.jsonl.partial", "answers.jsonl.run.json", WRITTEN)  # every name that a run uses in its folder
# What keys look like: a known beginning, or a long run of letters and digits.
SECRET = re.compile(r"(?i)(?<![a-z0-9])(sk|hf|gh[a-z]|xox[a-z]|bearer|github_pat)[-_ ]|AIza|AKIA|eyJ|[a-z0-9]{20}")
# These answers can come from a model server that needs a key or is still loading.
MEANINGS = {401: "it asks for a key", 503: "it may still be loading"}


# ---------------------------------------------------------------- servers on this machine

def ask_port(port):
    """One GET of the model list. No key, no proxy and no redirect. Returns model names, or an HTTP status."""
    connection = http.client.HTTPConnection(HOST, port, timeout=WAIT)
    try:
        connection.request("GET", "/v1/models", headers={"User-Agent": "quantcheck/" + __version__,
                                                         "Accept": "application/json"})
        reply = connection.getresponse()
        if reply.status != 200:
            return reply.status
        rows = json.loads(reply.read(SIZE).decode("utf-8")).get("data")
        # Ollama without any model gives null here.
        return [r["id"] for r in rows or [] if isinstance(r["id"], str) and r["id"].isprintable()]
    finally:
        connection.close()


def discover():
    """Ask the default ports of known servers on the loopback address, each once."""
    answers = {}

    def work(port):
        try:
            answers[port] = ask_port(port)
        except Exception:  # whatever else listens there is not a model server
            pass

    threads = [threading.Thread(target=work, args=(port,), daemon=True) for port, _ in PORTS]
    for thread in threads:
        thread.start()
    end = time.monotonic() + LONGEST
    for thread in threads:
        thread.join(max(0, end - time.monotonic()))
    answers = dict(answers)  # a late answer must not change the list any more
    found = [{"url": "http://%s:%d/v1" % (HOST, port), "name": name, "models": answers[port]}
             for port, name in PORTS if isinstance(answers.get(port), list)]
    other = [(port, answers[port]) for port, _ in PORTS
             if isinstance(answers.get(port), int) and answers[port] in MEANINGS]
    return found, other


def show_servers(found, other):
    for server in found:
        note("quantcheck quick: found a server at %s, the default port of %s, models: %d"
             % (server["url"], server["name"], len(server["models"])))
    for port, status in other:
        note("quantcheck quick: port %d answers with HTTP %d, %s. Not used" % (port, status, MEANINGS[status]))


def pick_server(found):
    if not found:
        raise Stop("no model server found on this machine at the default ports (%s). Start one, or give its address "
                   "with --base-url. For a model file, use --gguf." % ", ".join(str(port) for port, _ in PORTS))
    if len(found) > 1:
        raise Stop("%d servers found. Choose one with --base-url, for example --base-url %s" % (len(found), found[0]["url"]))
    return found[0]


def find_server(args, root):
    """Return (address, model names or None). A named address gets the key, a found one never needs one."""
    if args.base_url is None:
        if args.key_env is not None or args.key_header is not None:
            raise Stop("--key-env needs --base-url, so that the key goes only to an address that you name.")
        found, other = discover()
        show_servers(found, other)
        server = pick_server(found)
        return server["url"], server["models"]
    server, _, _ = endpoint.connect(root, args.base_url, args.key_env, args.timeout, args.allow_http, args.key_header)
    if server.leaks([args.model, args.base_url, args.out_dir, args.junit, args.json, args.key_header]):
        raise Stop("the key is part of another option. Give it only in the variable of --key-env.")
    return args.base_url, outcome.listed_models(server)


def list_models(args, root):
    if args.base_url is None:
        if args.key_env is not None or args.key_header is not None:
            raise Stop("--key-env needs --base-url, so that the key goes only to an address that you name.")
        found, other = discover()
        show_servers(found, other)
        if not found:
            pick_server(found)
    else:
        url, models = find_server(args, root)
        if models is None:
            raise Stop("the server at --base-url gave no model list. Check the address, the key and that the server runs.")
        found = [{"url": url, "models": models}]
    for server in found:
        for model in server["models"]:
            print("%s\t%s" % (server["url"], ascii(model)[1:-1]))
        if not server["models"]:
            note("quantcheck quick: the server at %s reports no model" % server["url"])
    return 0


def choose_model(model, listed):
    if model is None:
        if not listed:
            raise Stop("--model is missing, and the server %s."
                       % ("gave no model list" if listed is None else "reports no model. Load or pull one first"))
        if len(listed) == 1:
            raise Stop("the server reports one model. To use it, add --model %s" % shlex.quote(ascii(listed[0])[1:-1]))
        raise Stop("--model is missing. The server reports: %s." % outcome.names(listed))
    if not outcome.is_listed(model, listed):
        saved, new = ("the server does not list the model of --model. %s. Some servers answer with another model then, so nothing "
                      "was asked." % ("It reports: " + outcome.names(listed, private) if listed else "It reports no model")
                      for private in (True, False))
        raise Stop(saved, new=new)


# ---------------------------------------------------------------- the output

def advice(args):
    """What to do if an answer starts with a thinking block."""
    if args.gguf:
        return "Try a larger --max-tokens. --strip-thinking works only for a server"
    if args.strip_thinking:
        return "It has no end or is a second one, so it was left there. Try a larger --max-tokens with a new --out-dir"
    return "Try --strip-thinking and a larger --max-tokens, with a new --out-dir"


def report_lines(suite, report, failures, minimum, default, args, shown_signs, unexplained, row):
    """The measured count, the failed tasks, what the answers show, then the limits.

    With --show-answers each failure has its prompt, its answer and what the task was written to find.
    """
    show, max_tokens = args.show_answers, args.max_tokens
    lines = ["Measured: %d of %d tasks passed (%s)." % (report["passed"], report["tasks"], suite.shown()), ""]
    if failures:
        lines.append("Failed tasks:")
        width = max(len(f["task"]) for f in failures)
        for found in failures:
            lines.append("  %-*s   failed rules: %s" % (width, found["task"], ", ".join(found["codes"])))
            if show:  # as ASCII, because an answer can hold characters that change the terminal
                lines += ["      prompt: " + ascii(found["prompt"]), "      answer: " + ascii(found["answer"])]
                if found["written_to_find"]:
                    lines.append("      %s%s" % (outcome.WRITTEN, ", ".join(found["written_to_find"])))
        silent = outcome.no_text(failures, unexplained)
        if silent:
            lines.append("Note: %d of the failed tasks %s" % (silent, outcome.no_text_hint(max_tokens)))
        lines.append("")
        if not show:
            lines += ["To see the prompts and the answers, add --show-answers and a new --out-dir. "
                      + reasons.rule_words({code for found in failures for code in found["codes"]}), ""]
    lines += ["What the answers show, read by quick and not by the grader:", *shown_signs, ""]
    if report.get("newly_failed") is not None:
        lines += ["Newly failed against the baseline: %d. Recovered: %d." % (report["newly_failed"], report["recovered"]), ""]
    if minimum is None and not report["fail_on_regression"]:
        lines.append("Limits: none given, so there are counts and no result. Set one with --min-passed or --baseline."
                     if args.min_system_passed is None else "Limits of the text screen: none given.")
    else:
        lines.append("Limits: %s (%s). With these limits the result is %s." % (
            outcome.limits_text(minimum, len(suite.tasks), outcome.STORED if report["fail_on_regression"] else None,
                                args.max_newly_failed),
            "the default of this pack, change it with --min-passed" if default else "from the options", report["status"]))
    if args.max_newly_failed:
        lines.append("--max-newly-failed %d is %s. The record and the card do not say this." % (args.max_newly_failed, outcome.OURS))
    if args.min_system_passed is not None:
        lines.append("Limit of quick: %s. %d of %d passed. With all limits of this run the result is %s. The record and the "
                     "card do not say this." % (outcome.system_text(args.min_system_passed, row["system_tasks"]),
                                                row["system_passed"], row["system_tasks"], row["result"]))
    if suite.pack and (default or not suite.about["default_min_passed"]):
        lines += suite.about["evidence"]
    return lines


def next_lines(suite, folder, minimum, baseline, answered, block_new=True):
    record, block = (shlex.quote(Path(folder, name).as_posix()) for name in ("record.private.json", "card.md"))
    limit = " --min-passed %d" % minimum if minimum is not None else ""
    limit += " --baseline %s%s" % (shlex.quote(Path(baseline).as_posix()), " --fail-on-regression" if block_new else "") \
        if baseline else ""
    tasks = "%s%s" % (packs.PREFIX, suite.pack) if suite.pack else "TASKS.jsonl"
    lines = ["Files: %s holds the answers (private), %s the card." % (record, block),
             "Check the card: quantcheck card --check %s --tasks %s%s %s" % (block, tasks, limit, record), "", "Next:",
             "  quantcheck compare --help   a GGUF build against its full-precision file (needs llama.cpp)",
             "  quantcheck screen --help    15 code tasks on one Ollama tag (needs Ollama and EvalPlus)",
             "  quantcheck sweep --help     the same tasks on many builds, in one table"]
    shown = suite.about["does_not_show"] if suite.pack else "anything beyond your own tasks"
    lines.append("This run does not show %s." % shown)
    if answered == "server":
        lines.append("It is about the answers of this server now. The model file behind it was not checked.")
    return lines


def stray(parser, extra):
    """The error for an argument without an option. A key that was pasted here must not be repeated."""
    if any(arg.startswith("-") and arg != "-" for arg in extra):
        parser.error("unrecognized arguments: " + " ".join(extra))
    value = extra[0]
    name = ascii(re.split(r"[/\\]", value)[-1] if not value.startswith("hf:") else value)[1:-1]
    known = {v.strip() for v in os.environ.values() if len(v.strip()) >= endpoint.KEY_LENGTH}
    file = value.lower().endswith(".gguf") or value.startswith("hf:")
    if len(name) > 200 or any(v == value or ("/" not in v and v in value) for v in known) or (SECRET.search(name) and not file):
        name = "that is not shown, because it can be a key"
    parser.error("the argument %s has no option in front of it. %s" % (name, (
        "To check a model file, write --gguf FILE") if file else
        "Write --model NAME for a model on a server, or --gguf FILE for a model file"))


def build_parser():
    parser = outcome.Parser(
        prog="quantcheck quick", allow_abbrev=False,
        description="Ask one model a bundled task pack and show which tasks fail. The model is on a running "
                    "OpenAI-compatible server or in one GGUF file.",
        epilog="Without --base-url, quantcheck sends one GET of the model list to %s at the ports %s, and to no other "
               "address. Exit codes are those of quantcheck text: 0 within the limits or no limits, 1 flagged, 2 no result, "
               "3 llama-server failed. --min-system-passed is no limit of quantcheck text. Below it quick also gives 1. "
               "--max-newly-failed can give 0 where quantcheck text gives 1. "
               "Guide: %s" % (HOST, ", ".join(str(port) for port, _ in PORTS), GUIDE))
    parser.add_argument("--model", metavar="NAME", help="model name on the server")
    parser.add_argument("--base-url", metavar="URL", help="address of the server, for example http://127.0.0.1:11434/v1")
    parser.add_argument("--gguf", metavar="FILE", help="a GGUF file or hf:OWNER/REPO/FILE.gguf in place of a server")
    parser.add_argument("--list", action="store_true", help="print the models that the server reports, and stop")
    parser.add_argument("--show-answers", action="store_true",
                        help="print the prompt and the answer of each failed task on the screen")
    parser.add_argument("--details", action="store_true",
                        help="print everything that was measured: all rule names, limits and signs, what the server says about "
                             "itself, and the card")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--pack", metavar="NAME", help="bundled task pack (default smoke). See quantcheck packs")
    group.add_argument("--tasks", metavar="FILE", help="your own task file in place of a pack")
    parser.add_argument("--min-passed", type=endpoint.positive(int), metavar="N",
                        help="exit 1 below this count (default: "
                             "80 percent of the tasks for smoke without --baseline, else no limit)")
    parser.add_argument("--baseline", metavar="RECORD",
                        help="record.private.json of an earlier run. Exit 1 if a task fails that passed there")
    parser.add_argument("--out-dir", metavar="DIR",
                        help="folder for the record, the answers and the card (default: a new quantcheck-quick-TIME). "
                             "Give the folder of a stopped run to continue it")
    parser.add_argument("--key-env", metavar="NAME", help="name of the environment variable that holds the API key")
    outcome.add_options(parser)
    return parser


def make_folder(args, root, installed, look=False):
    """Return (folder, True if this run made it). With "look" the same is checked and nothing is made."""
    folder = first = args.out_dir or datetime.datetime.now(datetime.timezone.utc).strftime("quantcheck-quick-%Y%m%dT%H%M%SZ")
    number = 1
    while not args.out_dir and os.path.lexists(folder):  # an earlier run in the same second
        number += 1
        folder = "%s-%d" % (first, number)
    if installed and cli.inside(folder, root.parent):
        raise Stop("refusing to write inside the installed package. Give an --out-dir outside it.")
    made = not os.path.lexists(folder)
    if made:
        if not os.path.isdir(os.path.dirname(os.path.abspath(folder))):
            raise Stop("--out-dir: the parent folder does not exist. Make it first, or give a folder in one that exists.")
        if not look:
            os.mkdir(folder, 0o700)
    elif not os.path.isdir(folder):
        raise Stop("--out-dir is not a folder. Give a new name.")
    elif any(os.path.lexists(os.path.join(folder, name)) for name in RESULTS):
        raise Stop("--out-dir already holds a run. Give a new folder.")
    return folder, made


def written_before(folder):
    """The SHA-256 of the --junit and --json files that a stopped run of this folder wrote, and that of the file with this list.
    The rule is that of sweep.
    """
    path = Path(folder or "", WRITTEN)
    if not folder or not os.path.lexists(path):
        return [], None
    data, found = {}, None
    if path.is_file() and not path.is_symlink():
        raw = card.read(str(path), WRITTEN)
        with contextlib.suppress(card.Refused):
            data = card.parse(card.decode(raw, WRITTEN))
            found = data.get("sha256")
    if data.get("schema") != WRITTEN_SCHEMA or type(found) is not list or not all(
            isinstance(x, str) and card.DIGEST.fullmatch(x) for x in found):
        raise Stop("%s in the --out-dir folder was not written by this version of quantcheck. Give a new folder." % WRITTEN)
    return found, card.sha256(raw)


def unfinished(folder):
    """True if a stopped run left answers here that the same settings can go on from."""
    return bool(folder) and os.path.isfile(os.path.join(folder, "answers.jsonl.partial"))


def as_json(data):
    return (json.dumps(data, indent=2) + "\n").encode("ascii")


def check(args, root, installed):
    begun = endpoint.now()
    suite = outcome.Suite(root, packs.resolve(args.tasks) if args.tasks else packs.path(args.pack or "smoke"))
    outcome.check_minimum(args.min_passed, suite)
    outcome.check_system_minimum(args.min_system_passed, suite)
    default = args.min_passed is None and args.baseline is None and suite.pack and suite.about["default_min_passed"]
    minimum = default or args.min_passed
    outcome.check_allowed(args.max_newly_failed, args.baseline, suite)
    ours, listed_in = written_before(args.out_dir)
    outcome.new_files({"--junit": args.junit, "--json": args.json}, root, installed, ours, args.out_dir, OWN_NAMES)
    baseline = None
    if args.baseline is not None:
        # A record that cannot be a baseline stops here and not after the run.
        baseline = outcome.usable_baseline(root, suite, args.baseline, bool(args.gguf))
    make_folder(args, root, installed, look=True)
    options = outcome.options_of(args)
    if args.gguf:
        problem = outcome.needs_llama(root, args.llama_bin)
        if problem:
            raise Stop(problem)
        problem = None if args.gguf.startswith("hf:") else reasons.file_problem(root, args.gguf)
        target = None
    else:
        url, listed = find_server(args, root)
        problem = None
        if args.model is None:
            choose_model(None, listed)
        target = {"url": url, "model": args.model, "key_env": args.key_env}
    name = args.model or os.path.basename(args.gguf)
    row = {"label": outcome.shown(name) or card.NO_NAME, "state": "answered",
           "reason": "", "tasks": None, "passed": None, "newly_failed": None, "result": None, "gates_failed": [],
           "record_sha256": None, **dict.fromkeys(signs.NAMES), "thinking_removed": None, "reasoning_fields_left_out": None,
           "failures": []}
    outcome.with_system_limit(row, args.min_system_passed)

    def finish(code, folder=args.out_dir, times=None):
        files = outcome.results(args, "quick", suite, minimum, outcome.STORED if args.baseline else None, [row], code,
                                times or (begun, endpoint.now()))
        path = Path(folder or "", WRITTEN)
        old = folder and outcome.is_ours(path, [listed_in])  # else a file of somebody else has this name now
        if files and unfinished(folder) and (old or not os.path.lexists(path)):  # so that the same command can replace them
            digests = sorted({card.sha256(data) for data in files.values()} | set(ours))
            outcome.replace(path, as_json({"schema": WRITTEN_SCHEMA, "sha256": digests}))
        outcome.write_results(files, ours)
        if old and not unfinished(folder):
            os.unlink(path)
        return code

    if target or problem:
        try:
            if problem:
                raise Stop(problem)
            choose_model(args.model, listed)
        except Stop as exc:
            row.update(state="no_answer", reason=outcome.plain(str(exc)))
            note("quantcheck quick: no result. %s" % exc.new)
            return finish(2)
    folder, made = make_folder(args, root, installed)
    same = "the same command" + ("" if args.out_dir else " with --out-dir %s" % shlex.quote(folder))
    record, run_file = Path(folder, "record.private.json"), Path(folder, RUN_FILE)
    try:
        if target:
            if not args.details:
                note("quantcheck quick: " + short.asking(row["label"], suite), "")
            outcome.server_record(root, installed, suite, target, Path(folder, "answers.jsonl"), record, options, "--base-url",
                                  "Run %s again" % same, outcome.environment(), None if args.details else "quantcheck quick")
            copied = baseline and outcome.replayed(Path(folder, "answers.jsonl"), record, baseline)
            if copied == outcome.ONE_ID:
                note("quantcheck quick: " + copied)
            elif copied:
                raise Stop("%s. With --baseline this run would test nothing. Start again with a new --out-dir and without the "
                           "cache or the proxy." % copied, change=True)
            run = card.parse(Path(folder, "answers.jsonl.run.json").read_text(encoding="utf-8"))
        else:
            note("quantcheck quick: starting llama-server with %s and asking %d tasks. %s more is printed until all are done"
                 % (row["label"], len(suite.tasks), "If the file is not on this machine yet, it is downloaded first. After that nothing"
                    if args.gguf.startswith("hf:") else "Nothing"))
            run = {"schema": RUN_SCHEMA, "notice": RUN_NOTICE, "quantcheck": __version__, "requested": {
                "model_file": row["label"], "pack": suite.pack, "pack_version": suite.version, "tasks_sha256": suite.sha256,
                "max_tokens": args.max_tokens}, "environment": outcome.environment(root, args.llama_bin, True),
                "started_utc": endpoint.now()}
            outcome.file_record(suite, args.gguf, record, options)
            run.update(answers=len(suite.tasks), record_sha256=card.sha256(record.read_bytes()), finished_utc=endpoint.now())
            outcome.write(run_file, as_json(run))
        report, failures = outcome.judge(root, suite, record, minimum, baseline)
        outcome.allow(report, args.max_newly_failed)
        block_new = args.baseline is not None and not args.max_newly_failed
        text = card.markdown(card.make(root, str(record), suite.path, baseline, minimum, block_new))
    except (Stop, card.Refused) as exc:
        exc = with_advice(exc, args, root, same if target else None, folder)
        if made and not os.listdir(folder):
            os.rmdir(folder)
        elif target:
            note("quantcheck quick: the answers so far are in %s" % folder)
        row.update(state="no_answer", reason=outcome.plain(str(exc)))
        note(("quantcheck quick: no result. %s" % exc.new).rstrip())
        return finish(exc.code, folder)
    except KeyboardInterrupt:
        if made and not os.listdir(folder):
            os.rmdir(folder)
        raise
    first = outcome.identity("server" if target else "file", name, run["started_utc"], run["quantcheck"])
    outcome.write(Path(folder, "card.md"), (first + "\n\n" + text).encode("ascii"))
    unexplained = outcome.without_reason(Path(folder, "answers.jsonl")) if target else ()
    found = outcome.signs_of(suite, record, failures, unexplained)
    shown = signs.lines(found, outcome.answers_of(record), [f["number"] for f in failures], args.max_tokens, advice(args))
    if args.strip_thinking:
        removed = outcome.thinking_counts(Path(folder, "answers.jsonl"))
        row.update(thinking_removed=removed["answers_changed"], reasoning_fields_left_out=removed["reasoning_fields_left_out"])
        shown.append("  --strip-thinking: %s. The record and the card do not say this."
                     % endpoint.thinking_words(removed, report["tasks"]))
    if args.min_system_passed is None and outcome.all_system_failed(found):
        shown.append("  To make this fail the run, give --min-system-passed 1, %s." % outcome.OURS)
    row.update(found)
    row.update(tasks=report["tasks"], passed=report["passed"], newly_failed=report.get("newly_failed"),
               result=report["status"], gates_failed=report["gates_failed"], record_sha256=card.sha256(record.read_bytes()),
               failures=outcome.with_answers(suite, record, failures) if args.include_answers else failures)
    outcome.with_system_limit(row, args.min_system_passed)
    full = outcome.with_answers(suite, record, failures) if args.show_answers else failures
    if args.details:
        lines = [first, *report_lines(suite, report, full, minimum, default, args, shown, unexplained, row), "", text,
                 *next_lines(suite, folder, minimum, args.baseline, "server" if target else "file", block_new)]
    else:
        lines = short.quick_lines(suite, dict(row, recovered=report.get("recovered")), full, outcome.answers_of(record), minimum,
                                  args, advice(args), unexplained, record.as_posix())
    print("\n".join(lines))
    sys.stdout.flush()
    return finish(int(bool(row["gates_failed"])), folder, (run["started_utc"], run["finished_utc"]))


def with_advice(exc, args, root, same, folder):
    """The Stop with what is true for this case: how to go on, or what our own look at the file adds. For the screen and
    for the result files. "same" names the command that goes on, and is None for a GGUF file. Where a repeat alone helps,
    quantcheck endpoint has said so. Where an option or the target must change, there is no advice to repeat.
    """
    if not isinstance(exc, Stop):  # card.Refused
        return Stop(str(exc))
    said, new = str(exc), exc.new
    if exc.said == "server_failure" and same is None and not args.gguf.startswith("hf:"):
        said = new = reasons.with_look(root, args.gguf, said)
    elif exc.said and reasons.code_in(said) is None:
        said = new = outcome.explained(exc)
    more = None
    if exc.change == reasons.CAUSE:
        more = "Remove this cause first. Then %s goes on from the saved answers." % same
    elif exc.again is None and not exc.change:
        more = "T%s goes on from the saved answers, but the same reply can come back." % str(same)[1:]
    if more and same and unfinished(folder):
        said, new = "%s %s" % (said, more), ("%s %s" % (new, more)).strip()
    return Stop(said, exc.code, new, exc.change, exc.said)


def main(argv, root, installed):
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)
    if extra:
        stray(parser, extra)
    if root is None:
        return cli.fail("the bundled scripts are missing. Reinstall the package.")
    if args.gguf and (args.model or args.base_url or args.key_env or args.list):
        parser.error("--gguf takes a file, so --model, --base-url, --key-env and --list do not fit")
    wrong = outcome.server_options(args)
    if args.gguf and wrong:
        parser.error("these options are for a server and do not fit --gguf: %s. Leave them out" % ", ".join(wrong))
    try:
        return list_models(args, root) if args.list else check(args, root, installed)
    except (Stop, packs.PackError, endpoint.EndpointError, card.Refused) as exc:
        note("quantcheck quick: %s" % outcome.in_our_words(str(exc), "--base-url"))
    except OSError as exc:
        note("quantcheck quick: " + outcome.cannot_write(exc))
    except KeyboardInterrupt:
        note("quantcheck quick: stopped.")
        return 130
    return 2
