"""Make a short public text from one saved result, or check such a text against the result.

The text holds facts that are in the saved result. One exception: a record of quantcheck text holds no
limits. Its card starts with the measured counts, and limits from the options come after them, named as
such. The format is described in
https://github.com/aditi-p31/quantcheck/blob/main/docs/card.md
"""
import argparse
from datetime import datetime
import hashlib
from itertools import zip_longest
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

SCHEMA = "quantcheck.card.v1"
REPOSITORY = "https://github.com/aditi-p31/quantcheck"
GUIDE = REPOSITORY + "/blob/main/docs/card.md"
BEGIN, END = "<!-- %s begin -->" % SCHEMA, "<!-- %s end -->" % SCHEMA
SCOPE = "%s This is not a certification, and it says nothing about other files or other settings."
ONE_RUN = SCOPE % "One run on one machine."
# A record of imported answers does not say how many runs or machines gave them.
IMPORTED = SCOPE % "One set of saved answers. The record does not show how or where they were made."
TITLES = {"compare": "comparison with a reference file", "text": "saved answers against a task file",
          "code": "15-task code screen"}
NOT_SAVED = "The saved record holds no limits."
FROM_OPTIONS = ("The limits and the baseline come from the options of this command. Use the options that the card "
                "names.")
NO_LIMITS = "No limits were given for this card, so it shows counts and no decision. " + NOT_SAVED
# The files that "quantcheck verify" reads. The last one is there only for some models.
CODE_FILES = ("statement.json", "run_record.json", "scored.json", "generations.jsonl", "served_template.txt")
COMPARE_TOOL = "quantcheck compare_fp16"
FULL_PRECISION = ("F16", "BF16", "F32")
DIGEST = re.compile("[0-9a-f]{64}")
VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]{0,39}")
# Anything else could break the Markdown table or hide text in it.
NAME = re.compile(r"[0-9A-Za-z][0-9A-Za-z ._:+()=,-]{0,199}")
# The two forms that llama.cpp programs print, new and old.
LLAMA = re.compile(r"build (\d+), commit ([0-9a-z]+)|version: (\d+) \(([0-9a-z]+)\)", re.ASCII)
NO_NAME = "name left out"
STANDARD = {"temperature": 0, "seed": 42}  # the decode settings of the text screen. A card names only other ones
ASKED = "Decode settings asked for"
NO_RUN_FILE = (ASKED + ": the card has them, and no .run.json file next to the record is about these answers. The record has no place for "
               "these settings. Put the .run.json file of the run next to the record, then check again.")


class Refused(Exception):
    """No card can be made from this input. The message holds no path."""


def require(ok, reason):
    if not ok:
        raise Refused(reason)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def parse(text, *, parse_float=None):
    """Read one JSON object. A repeated key or a value like NaN is an error."""
    def unique(pairs):
        require(len(dict(pairs)) == len(pairs), "a JSON object has the same key twice")
        return dict(pairs)

    def constant(_):
        raise Refused("a JSON number is not finite")

    def finite(text):
        number = float(text)
        require(math.isfinite(number), "a JSON number is not finite")
        return number

    try:
        data = json.loads(text, object_pairs_hook=unique, parse_constant=constant, parse_float=parse_float or finite)
    except (ValueError, RecursionError):
        raise Refused("this is not a JSON object") from None
    require(type(data) is dict, "this is not a JSON object")
    return data


def read(path, what):
    require(os.path.isfile(path), what + ": file not found")
    try:
        return Path(path).read_bytes()
    except OSError:
        raise Refused(what + ": the file cannot be read") from None


def decode(data, what):
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Refused(what + ": the file is not UTF-8 text") from None


def plain_name(value):
    """The last part of a name, without folders or a server address."""
    name = re.split(r"[/\\]", value)[-1] if isinstance(value, str) else ""
    return name if NAME.fullmatch(name) else NO_NAME


def matching(pattern, value, what):
    require(isinstance(value, str) and pattern.fullmatch(value), "the result has no usable " + what)
    return value


def number(value, what, least=0):
    # The bounds also refuse NaN, infinity and whole numbers that do not fit a float.
    require(type(value) in (int, float) and least <= value <= sys.float_info.max, "the result has no usable " + what)
    return value


def count(value, what):
    require(type(value) is int and 0 <= value < 10 ** 12, "the result has no usable " + what)
    return value


def percent(value, what):
    require(number(value, what) <= 100, "the result has no usable " + what)
    return value


def agrees(value, entries, what):
    """The summary number has to be the one that the entries of the same file give. None: the file has no such entries."""
    require(entries is None or value == entries, "the %s does not fit the entries of the same report" % what)
    return value


def flags_of(summary, total, items, what):
    """The number of prompts with a flag. Checked against the list of these prompts and the count of each flag."""
    flagged = count(summary.get("n_flagged"), "prompt flags of " + what)
    require(flagged <= total and count(summary.get("same_as_reference", 0), "prompt counts of " + what) <= total,
            "the result has no usable prompt flags of " + what)
    listed, counts = summary.get("flags_by_prompt_id"), summary.get("flag_counts")
    if listed is not None:
        require(type(listed) is dict and all(type(f) is list and f and all(type(x) is str for x in f) for f in listed.values()),
                "the result has no usable prompt flags of " + what)
        agrees(flagged, len(listed), "number of prompts with a flag of " + what)
        names = [flag for flags in listed.values() for flag in flags]
        agrees(counts, None if counts is None else {name: names.count(name) for name in names}, "count of each flag of " + what)
        require(items is None or set(listed) <= {row.get("id") for row in items if type(row) is dict},
                "a flagged prompt of %s is not in the list of prompts" % what)
    return flagged


def readable(ratio, threshold):
    """The ratio with 4 decimals, or with more if 4 would show it on the other side of the threshold or equal to it."""
    def side(value):
        return (value > threshold) - (value < threshold)
    return next((short for short in (round(ratio, n) for n in range(4, 18)) if side(short) == side(ratio)), ratio)


def utc(value):
    """The date as quantcheck compare writes it, or Refused."""
    try:
        good = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").strftime("%Y-%m-%dT%H:%M:%SZ") == value
    except (TypeError, ValueError):
        good = False
    require(good, "the result has no usable date")
    return value


def ask(root, script, *args):
    """Run one of the repository's checks through its command line. Returns (exit code, result, stderr)."""
    proc = subprocess.run([sys.executable, "-ISB", str(root / script), *map(str, args)],
                          stdin=subprocess.DEVNULL, capture_output=True)
    try:
        data = parse(proc.stdout.decode("utf-8"))
    except (Refused, UnicodeDecodeError):
        data = {}
    return proc.returncode, data, proc.stderr.decode("utf-8", "replace").strip()


def start(check, version, recorded, **result):
    return {"schema": SCHEMA, "check": check, **result, "tool": "QuantCheck", "tool_version": version,
            "repository": REPOSITORY, "recorded_at": recorded}


def finish(facts, name, data, command):
    facts.update(result_file=name, result_sha256=sha256(data), check_command=command,
                 scope=IMPORTED if facts.get("source") == "imported" else ONE_RUN)
    return facts


# ---------------------------------------------------------------- the three kinds of saved result

# What to give if the text screen refuses a record. All other codes are about one of the files.
STEPS = {
    "different_suite_or_grader": "The task file or the QuantCheck version differs from the one that wrote the record. Give the "
                                 "task file of the record with --tasks",
    "baseline_required": "--fail-on-regression needs a baseline. Add --baseline, or leave --fail-on-regression out",
    "invalid_minimum": "Give --min-passed a number from 1 to the number of tasks",
    **dict.fromkeys(("incompatible_sources", "incompatible_live_inputs", "same_export_build", "no_passing_baseline_tasks"),
                    "Give another record with --baseline"),
}
FILES = "Give RESULT and --baseline as quantcheck text --save wrote them, and the task file of that run with --tasks"


def compare_file(entry, what):
    require(type(entry) is dict and type(entry.get("meta")) is dict and type(entry.get("perplexity")) is dict,
            "the report has no complete entry for " + what)
    kind, measured, before = entry["meta"].get("file_type"), entry["perplexity"], entry.get("preflight")
    require(type(before) is dict and type(before.get("warnings")) is list, "the report has no warning list for " + what)
    # The script ends with exit code 2 on any stop, so it never writes a stop and a result in one report.
    require(before.get("stops") == [], "the report has a pre-flight stop, or no list of them, for " + what)
    return {"file": plain_name(entry.get("name")), "file_type": plain_name(kind) if kind else "unknown",
            "sha256": matching(DIGEST, entry.get("sha256"), "SHA-256 of " + what),
            "perplexity": number(measured.get("ppl"), "perplexity of " + what),
            "perplexity_se": number(measured.get("ppl_se"), "perplexity of " + what),
            "warnings": len(before["warnings"])}


def compare_facts(folder):
    """The comparison has no command that checks a saved report, so its own numbers are checked here."""
    data = read(os.path.join(folder, "report.json"), "report.json")
    rep = parse(decode(data, "report.json"))
    require(rep.get("tool") == COMPARE_TOOL, "report.json was not written by quantcheck compare")
    code = rep.get("exit_code")
    require(type(code) is int and code in (0, 1) and "error" not in rep,
            "the comparison did not finish, so it has no result")
    settings, text, builds = rep.get("settings"), rep.get("text"), rep.get("builds")
    require(type(settings) is dict and type(text) is dict and type(builds) is list and builds,
            "the report is not complete")
    threshold = number(settings.get("threshold"), "threshold")
    prompts = rep.get("prompts")
    require(prompts is None or type(prompts) is dict, "the report is not complete")
    total = count(prompts.get("n_prompts"), "number of prompts") if prompts else None
    items = prompts.get("items") if prompts else None
    require(items is None or type(items) is list, "the report is not complete")
    agrees(total, None if items is None else len(items), "number of prompts")
    prompt_gate = settings.get("fail_on_prompt_flags")  # reports before this setting existed do not have it
    require(prompt_gate is None or type(prompt_gate) is bool and (prompts or not prompt_gate),
            "the result has no usable prompt gate")
    reference = compare_file(rep.get("reference"), "the reference")
    chunks, context = count(settings.get("chunks"), "number of chunks"), count(settings.get("ctx"), "context size")

    def same_work(entry, what):
        for name, want, words in (("n_chunks", chunks, "number of chunks"), ("chunks_scored", chunks, "number of scored chunks"),
                                  ("n_ctx", context, "context size")):
            agrees(want, entry["perplexity"].get(name), "%s of %s" % (words, what))
    same_work(rep["reference"], "the reference")
    rows = []
    for i, entry in enumerate(builds, 1):
        what = "build %d" % i
        row = compare_file(entry, what)
        same_work(entry, what)
        ratio, flagged = number(entry.get("ratio"), "ratio of " + what), entry.get("flagged")
        # Reports before gates_failed existed had one gate, the perplexity threshold.
        gates = entry.get("gates_failed", ["perplexity_threshold"] if flagged else [])
        require(reference["perplexity"] > 0 and math.isclose(ratio, row["perplexity"] / reference["perplexity"],
                                                             rel_tol=1e-9)
                and flagged is (ratio >= threshold), "the ratio or the flag of %s does not fit its perplexity" % what)
        require(type(gates) is list and all(g in ("perplexity_threshold", "prompt_flags") for g in gates)
                and ("perplexity_threshold" in gates) is flagged
                and entry.get("gate_failed", bool(gates)) is bool(gates), "the gates of %s do not fit its flag" % what)
        row.update(ratio=readable(ratio, threshold), result="flagged (provisional)" if flagged else "not flagged",
                   gates_failed=list(gates), mean_kld=None, same_top_token_percent=None, prompts_flagged=None)
        if entry.get("kl") is not None:
            require(type(entry["kl"]) is dict, "the report is not complete")
            # llama.cpp works with rounded values, so a mean near zero can come out just below it.
            row["mean_kld"] = number(entry["kl"].get("mean_kld"), "KL divergence of " + what, least=-1)
            row["same_top_token_percent"] = percent(entry["kl"].get("same_top_p_percent"), "percent of the same top token of " + what)
            printed = entry.get("kl_sections")  # by llama.cpp
            if printed:
                agrees(row["same_top_token_percent"], printed["Token probability statistics"]["Same top p"]["value"],
                       "percent of the same top token of " + what)
            if printed and not -0.001 < row["mean_kld"] < 0:  # a value just below zero is shown as it is
                agrees(row["mean_kld"], printed["KL divergence statistics"]["Mean KLD"]["value"], "mean KL divergence of " + what)
        require(prompts or entry.get("prompt_summary") is None, "%s has prompt flags, and the report has no prompts" % what)
        if prompts:
            require(type(entry.get("prompt_summary")) is dict, "the report is not complete")
            row["prompts_flagged"] = flags_of(entry["prompt_summary"], total, items, what)
        require(("prompt_flags" in gates) is bool(prompt_gate and row["prompts_flagged"]),
                "the gates of %s do not fit its prompt flags" % what)
        rows.append(row)
    require(code == int(any(row["gates_failed"] for row in rows)), "the exit code does not fit the builds")
    require(len({row["sha256"] for row in [reference, *rows]}) == len(rows) + 1, "two files have the same SHA-256")
    llama = rep.get("llama_cpp")
    found = LLAMA.search(str(llama.get("perplexity_version"))) if type(llama) is dict else None
    facts = start("compare", matching(VERSION, rep.get("quantcheck_version"), "version"),
                  utc(rep.get("created_utc")), result="flagged" if code else "not flagged")
    facts.update(threshold=threshold, chunks=chunks, context=context,
                 text_file=plain_name(text.get("name")),
                 text_sha256=matching(DIGEST, text.get("sha256"), "SHA-256 of the text"),
                 llama_cpp="build %s, commit %s" % tuple(g for g in found.groups() if g) if found else None,
                 prompts=total, fail_on_prompt_flags=prompt_gate, reference=reference, builds=rows)
    return finish(facts, "report.json", data, "quantcheck card --check CARD.md RESULT_FOLDER")


def code_facts(root, folder):
    with tempfile.TemporaryDirectory(prefix="quantcheck-") as work:
        for name in CODE_FILES:  # check and read the same bytes. "verify" reports what is missing
            path = os.path.join(folder, name)
            if os.path.isfile(path) and not os.path.islink(path):
                Path(work, name).write_bytes(read(path, name))
        code, found, reason = ask(root, "harness/intoto.py", "verify-run", "--fail-on-flag", "--", work)
        require((code, found.get("decision")) in ((0, "screen_passed"), (3, "review_required")),
                "RESULT: quantcheck verify does not accept this record. Give the folder as quantcheck screen wrote it. " + reason)
        statement = Path(work, "statement.json").read_bytes()
        record = parse(decode(Path(work, "run_record.json").read_bytes(), "run_record.json"))
    harness = record.get("harness")
    facts = start("code", matching(VERSION, harness.get("version") if type(harness) is dict else None, "version"),
                  found["recorded_at_utc"], result=found["decision"])  # verify has checked the date
    facts.update(model=plain_name(record.get("tag")), tasks=count(found.get("n_tasks"), "task count"),
                 passed=count(found.get("n_pass"), "task count"), threshold=count(found.get("threshold"), "threshold"),
                 score_source=plain_name(found.get("score_source")), rescored=found.get("rescored") is True,
                 authenticated=found.get("authenticated") is True,
                 ollama_version=matching(VERSION, found.get("ollama_version"), "Ollama version"))
    for key in ("model_sha256", "manifest_sha256", "served_template_sha256"):
        facts[key] = matching(DIGEST, found.get(key), key)
    return finish(facts, "statement.json", statement, "quantcheck card --check CARD.md RESULT_FOLDER")


def run_files(path):
    """The .run.json files that can belong to a record: next to it, or in the folder answers of a sweep."""
    path = Path(os.path.abspath(path))
    found = sorted(path.parent.glob("*.run.json"))
    for folder in list(path.parents)[:2]:  # records/LABEL.private.json or records/LABEL/2.private.json
        if folder.name == "records":
            found.append(folder.parent / "answers" / path.relative_to(folder).with_suffix(".jsonl.run.json"))
    return [file for file in found if file.is_file()]


def saved_settings(path, answers):
    """The temperature and the seed in each .run.json file that is about the answers of this record."""
    found = []
    for file in run_files(path) if answers else ():
        try:
            data = parse(decode(read(str(file), file.name), file.name))
            if data.get("answers_sha256") == answers:
                found.append({key: data["requested"][key] for key in STANDARD})
        except (Refused, KeyError, TypeError):
            continue  # a file of something else
    return found


def is_standard(asked):
    return not asked["temperature"] and asked["seed"] in (None, STANDARD["seed"])


def asked_with(path, answers):
    """The temperature and the seed that the answers were asked with if they are not the standard ones, or None.

    A record of imported answers has no place for them. They are in the .run.json file of quantcheck endpoint, which has the
    SHA-256 of the answers file. Without a seed at temperature 0 there is no entry, as before these options existed.
    """
    found = saved_settings(path, answers)
    if not found:
        return None
    require(all(entry == found[0] for entry in found),
            "two .run.json files are about the answers of this record and have different decode settings")
    heat, seed = found[0]["temperature"], found[0]["seed"]
    require(type(heat) in (int, float) and 0 <= heat <= 2 and (seed is None or type(seed) is int and 0 <= seed < 2 ** 31),
            "the .run.json file has no usable temperature or seed")
    return None if is_standard(found[0]) else found[0]


def settings_words(asked):
    return "temperature %s, %s" % (asked["temperature"], "no seed" if asked["seed"] is None else "seed %d" % asked["seed"])


def text_facts(root, path, tasks, baseline=None, minimum=None, block=False):
    require(minimum is None or minimum > 0, "--min-passed must be at least 1")
    require(tasks, "a record of quantcheck text needs its task file. Add --tasks TASKS.jsonl")
    from llm_quantcheck import cli, doctor, reasons
    record = read(path, "RESULT")
    try:
        schema = str(parse(decode(record, "RESULT")).get("schema"))
    except Refused as exc:
        raise Refused("RESULT cannot be used: %s. Give the file that quantcheck text --save wrote, or the record.private.json of "
                      "quantcheck quick" % exc) from None
    require(schema.startswith("quantcheck.text.record."), "RESULT is not a record that quantcheck text --save wrote. Give that "
            "file, or the record.private.json of quantcheck quick")
    for option, value, step in (("--tasks", tasks, "the task file of the record"),
                                ("--baseline", baseline, "a file that quantcheck text --save wrote")):
        for problem in cli.text_problems([option, str(value)]) if value else ():
            raise Refused(problem if "Give" in problem else "%s Give %s" % (problem, step))
    require(not baseline or not os.path.samefile(path, baseline), "RESULT and --baseline are the same file, so nothing would be "
            "compared. Give the record of another run with --baseline, or leave it out")
    old = read(baseline, "--baseline") if baseline else None
    with tempfile.TemporaryDirectory(prefix="quantcheck-") as work:
        def private(name, data):  # check and read the same bytes
            Path(work, name).write_bytes(data)
            return str(Path(work, name))

        tasks = private("tasks", read(tasks, "--tasks"))
        try:
            doctor.load(root, "text_checks").load_tasks(tasks)
        except ValueError as exc:
            raise Refused("--tasks: %s. Give the task file of the record" % exc) from None
        args = ["--tasks=" + tasks, "--replay=" + private("record", record)]
        command = "quantcheck card --check CARD.md --tasks TASKS.jsonl"
        if minimum is not None:
            args.append("--min-passed=%d" % minimum)
            command += " --min-passed %d" % minimum
        if baseline:
            args.append("--baseline=" + private("baseline", old))
            command += " --baseline BASELINE.json"
        if block:
            args.append("--fail-on-regression")
            command += " --fail-on-regression"
        code, found, _ = ask(root, "harness/text_screen.py", *args)
    if code not in (0, 1) or found.get("status") not in (("flagged",) if code else ("within_limits", "measured")):
        reason = str(found.get("reason", "no result"))
        raise Refused("quantcheck text does not accept this record with these options: %s. %s" % (
            reason, STEPS[reason] if reason in STEPS else "%s. %s" % (reasons.meaning(reason), FILES)))
    saved = parse(decode(record, "RESULT"))
    source = saved["source"]
    # The record holds no version, no date and no limits. What was measured and the result under the
    # limits from the options are two objects, so nobody takes the second for a saved fact.
    facts = start("text", None, None)
    facts["measured"] = {key: found.get(key) for key in (
        "tasks", "passed", "failed", "baseline_passed", "newly_failed", "recovered", "failed_both", "same_model")}
    facts["with_given_limits"] = None if found["status"] == "measured" else {
        "minimum_passed": found["minimum_passed"], "fail_on_regression": found["fail_on_regression"],
        "result": found["status"], "gates_failed": found["gates_failed"], "note": NOT_SAVED}
    facts["source"] = found["source"]
    # The record also has digests of the model and build names. They are left out, because a
    # short name can be guessed from its digest.
    for key in ("answers_sha256", "model_sha256", "server_sha256", "template_sha256"):
        facts[key] = source.get(key)
    facts.update(tasks_sha256=saved["tasks_sha256"], grader_sha256=saved["grader_sha256"],
                 baseline_sha256=sha256(old) if baseline else None)
    asked = asked_with(path, source.get("answers_sha256"))
    facts.update({"asked_with": asked} if asked else {})
    return finish(facts, "record of quantcheck text --save", record, command + " RECORD.json")


def make(root, result, tasks=None, baseline=None, minimum=None, block=False):
    """All facts of one saved result, or Refused."""
    options = tasks or baseline or minimum is not None or block
    if os.path.isdir(result):
        found = [name for name in ("report.json", "statement.json") if os.path.lexists(os.path.join(result, name))]
        require(len(found) < 2, "RESULT holds a comparison and a code screen. Give a folder with one result")
        require(not options, "--tasks, --baseline, --min-passed and --fail-on-regression are for a record of "
                             "quantcheck text. Leave them out for a folder")
        if not found and os.path.lexists(os.path.join(result, "summary.json")):
            raise Refused("a --share-only summary has no file digests and no date, so there is no card for it. Give the folder of a "
                          "run without --share-only")
        require(found, "RESULT is a folder without report.json or statement.json. Give the folder that quantcheck compare or "
                       "quantcheck screen wrote")
        if found == ["statement.json"]:
            return code_facts(root, result)
        try:
            return compare_facts(result)
        except Refused as exc:
            raise Refused("RESULT: %s. Give the folder of a finished run as quantcheck compare wrote it" % exc) from None
    require(os.path.isfile(result), "RESULT: no such file or folder. Give the file or the folder that an earlier run wrote")
    require(os.path.basename(result) not in ("report.json", "statement.json"),
            "give the folder of this file, not the file")
    return text_facts(root, result, tasks, baseline, minimum, block)


# ---------------------------------------------------------------- the two formats

def shown(value):
    if value is None:
        return "not recorded"
    if type(value) is bool:
        return "yes" if value else "no"
    if type(value) is list:
        return ", ".join(value) or "none"
    return str(value)


def table(header, rows):
    return ["| %s |" % " | ".join(cells) for cells in (header, ["---"] * len(header), *rows)]


def decision(facts):
    """The decision word, or None for a text record without given limits."""
    return (facts["with_given_limits"] or {}).get("result") if facts["check"] == "text" else facts["result"]


def counted(facts):
    """What a text record itself shows, in words."""
    found = facts["measured"]
    return "%d of %d tasks passed." % (found["passed"], found["tasks"]), (
        " Newly failed against the baseline: %d." % found["newly_failed"] if found["newly_failed"] else "")


def under_limits(given):
    if not given:
        return NO_LIMITS
    return ("With the limits given as options for this card (minimum passed: %s, stop on a newly failed task: %s), "
            "the result is %s%s. %s" % (
                "none" if given["minimum_passed"] is None else given["minimum_passed"],
                shown(given["fail_on_regression"]), given["result"],
                ", failed gates: " + shown(given["gates_failed"]) if given["gates_failed"] else "", NOT_SAVED))


def markdown(facts):
    code = "`%s`".__mod__
    kind = facts["check"]
    rows = [("Tool", "[QuantCheck](%s), version %s" % (REPOSITORY, shown(facts["tool_version"]))),
            ("Recorded at", shown(facts["recorded_at"]))]
    extra = []
    if kind == "compare":
        failing = sum(bool(b["gates_failed"]) for b in facts["builds"])
        lead = "%d of %d builds failed a gate." % (failing, len(facts["builds"]))
        lead += "" if failing else " This is not a pass."
        kind_of_reference = facts["reference"]["file_type"]
        if kind_of_reference == "unknown":
            lead += " The report has no file type for the reference."
        elif kind_of_reference not in FULL_PRECISION:
            lead += (" The reference is not an F16, BF16 or F32 file, so a ratio to it does not mean the same as a "
                     "ratio to a full-precision file.")
        elif facts["reference"]["warnings"]:
            lead += " The report has a warning about the reference."
        rows += [("Threshold", "%s times the perplexity of the reference" % shown(facts["threshold"])),
                 ("Text", "%s, %d chunks of %d tokens" % (code(facts["text_file"]), facts["chunks"], facts["context"])),
                 ("SHA-256 of the text", code(facts["text_sha256"])), ("llama.cpp", shown(facts["llama_cpp"])),
                 ("Prompt flags stop the check", shown(facts["fail_on_prompt_flags"]))]
        files = [("reference", facts["reference"])] + [("build %d" % i, b) for i, b in enumerate(facts["builds"], 1)]
        rows += [("SHA-256 of the " + name if name == "reference" else "SHA-256 of " + name, code(f["sha256"]))
                 for name, f in files]
        header = ["File", "Name", "Type", "Warnings", "Perplexity", "Ratio", "Perplexity result", "Failed gates"]
        kl, prompts = any(b["mean_kld"] is not None for b in facts["builds"]), facts["prompts"] is not None
        header += (["Mean KLD", "Same top token"] if kl else []) + (["Prompts with a flag"] if prompts else [])
        lines = []
        for name, f in files:
            cells = [name, code(f["file"]), f["file_type"], shown(f["warnings"]),
                     "%s +/- %s" % (f["perplexity"], f["perplexity_se"])]
            if name == "reference":
                cells += [""] * (len(header) - len(cells))
            else:
                cells += [shown(f["ratio"]), f["result"], shown(f["gates_failed"])]
                cells += [shown(f["mean_kld"]), "%s%%" % shown(f["same_top_token_percent"])] if kl else []
                cells += ["%d of %d" % (f["prompts_flagged"], facts["prompts"])] if prompts else []
            lines.append(cells)
        extra = ["", *table(header, lines)]
    elif kind == "text":
        found, given = facts["measured"], facts["with_given_limits"]
        rows += [("Tasks passed", shown(found["passed"])), ("Tasks failed", shown(found["failed"])),
                 ("Tasks", shown(found["tasks"]))]
        if not facts["baseline_sha256"]:
            rows.append(("Baseline", "none given"))
        else:
            rows += [("Tasks the baseline passed", shown(found["baseline_passed"])),
                     ("Newly failed", shown(found["newly_failed"])), ("Recovered", shown(found["recovered"])),
                     ("Failed in both", shown(found["failed_both"]))]
            if found["same_model"] is not None:
                rows.append(("Baseline is the same model file", shown(found["same_model"])))
        if given:
            limit, minimum = "Limit given for this card: ", given["minimum_passed"]
            rows += [(limit + "minimum passed", "none" if minimum is None else shown(minimum)),
                     (limit + "stop on a newly failed task", shown(given["fail_on_regression"]))]
        rows.append(("Source of the answers", facts["source"]))
        if facts.get("asked_with"):
            rows.append((ASKED, "%s. The standard run has %s" % (
                settings_words(facts["asked_with"]), settings_words(STANDARD))))
        rows += [("SHA-256 of the " + label, code(facts[key])) for key, label in (
            ("answers_sha256", "answers file"), ("model_sha256", "model file"), ("server_sha256", "llama-server program"),
            ("template_sha256", "chat template"), ("tasks_sha256", "task file"), ("grader_sha256", "grader"),
            ("baseline_sha256", "baseline record")) if facts[key]]
    else:
        lead = "%d of %d tasks solved. The screen asks for %d." % (facts["passed"], facts["tasks"], facts["threshold"])
        rows += [("Model", code(facts["model"])), ("Tasks solved", shown(facts["passed"])),
                 ("Tasks", shown(facts["tasks"])), ("Threshold", shown(facts["threshold"])),
                 ("Score source", "%s, rescored: %s, authenticated: %s" % (
                     facts["score_source"], shown(facts["rescored"]), shown(facts["authenticated"]))),
                 ("Ollama", facts["ollama_version"]),
                 ("SHA-256 of the model layer", code(facts["model_sha256"])),
                 ("SHA-256 of the manifest", code(facts["manifest_sha256"])),
                 ("SHA-256 of the served template", code(facts["served_template_sha256"]))]
    rows.append(("Saved result", "%s, SHA-256 %s" % (facts["result_file"], code(facts["result_sha256"]))))
    # A decision word leads only if the saved result holds the decision.
    head = ["**Result: %s.** %s" % (facts["result"], lead)] if kind != "text" else [
        "**Measured: %s**%s" % counted(facts), "", under_limits(facts["with_given_limits"])]
    return "\n".join([
        BEGIN, "### QuantCheck: " + TITLES[kind], "", *head, "",
        *table(["Fact", "Value"], rows), *extra, "",
        "Check this block against the saved result: " + code(facts["check_command"]),
        "How to get this command: " + GUIDE, "", facts["scope"], END]) + "\n"


def as_json(facts):
    return json.dumps(facts, indent=2) + "\n"


# ---------------------------------------------------------------- reading a block back

def cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def find_block(text):
    """Return the lines of a page, and the places of the begin and the end mark in it."""
    lines = text.replace("\r\n", "\n").split("\n")
    first, last = [[i for i, line in enumerate(lines) if line.strip() == mark] for mark in (BEGIN, END)]
    require(len(first) == len(last) == 1 and first < last,
            "BLOCK_FILE must hold one card, from the line %s to the line %s" % (BEGIN, END))
    return lines, first[0], last[0]


def read_block(path):
    """The text of BLOCK_FILE. It has to be a JSON object or hold one card."""
    step = "Give --check a file with the text that quantcheck card printed"
    require(os.path.isfile(path), "BLOCK_FILE: file not found. " + step)
    try:
        text = decode(read(path, "BLOCK_FILE"), "BLOCK_FILE")
        parse(text) if is_json(text) else find_block(text)
    except Refused as exc:
        raise Refused("%s%s. %s" % ("" if "BLOCK_FILE" in str(exc) else "BLOCK_FILE: ", exc, step)) from None
    return text


def markdown_difference(text, facts):
    """None if the block is exactly the one that the result gives, or a text that names the first difference."""
    lines, first, last = find_block(text)
    header = []
    for want, got in zip_longest(markdown(facts).rstrip("\n").split("\n"),
                                 [line.rstrip() for line in lines[first:last + 1]]):
        new, was = cells(got or ""), cells(want or "")
        if want == got:
            if len(was) == 1:
                header = []  # not in a table
            elif not header:
                header = was
            continue
        name, old, now = "the text", was[0], new[0]
        if (want or "").startswith("**Result"):
            name = "Result"
        elif (want or "").startswith("**Measured"):
            name = "Measured"
            same, more = counted(facts)
            same = "**Measured: %s**" % same
            rest = got[len(same):] if (got or "").startswith(same) else None
            if rest is not None and re.fullmatch("( Newly failed against the baseline: [0-9]+[.])?", rest):
                name, old, now = "Newly failed against the baseline", more.strip() or "nothing", rest.strip() or "nothing"
        elif facts["check"] == "text" and want == under_limits(facts["with_given_limits"]):
            name = "the result with the given limits"
        elif header and len(was) == len(new) > 1:
            at = next((i for i, pair in enumerate(zip(was, new)) if pair[0] != pair[1]), 0)
            name = was[0] if at == 0 or header == ["Fact", "Value"] else "%s of %s" % (header[at], was[0])
            old, now = was[at], new[at]
        elif len(was) > 1:
            name, old, now = was[0], want, got or "nothing"
        if now == old:  # the lines differ only in white space that the split above removes: show them as they are
            old, now = want or "nothing", got or "nothing"
        return "%s: the block has %s, expected is %s" % (name, ascii(now), ascii(old))
    return None


def json_difference(got, want, name=""):
    if type(got) is dict and type(want) is dict:
        for key in [*want, *(k for k in got if k not in want)]:
            label = "%s.%s" % (name, key) if name else key
            if key not in got or key not in want:
                return "%s: %s" % (ascii(label), "not in the block" if key in want else "not expected")
            found = json_difference(got[key], want[key], label)
            if found:
                return found
        return None
    if type(got) is list and type(want) is list and len(got) == len(want):
        return next(filter(None, (json_difference(a, b, "%s[%d]" % (name, i))
                                  for i, (a, b) in enumerate(zip(got, want)))), None)
    if type(got) is type(want) and got == want:
        return None
    return "%s: the block has %s, expected is %s" % (name, ascii(got), ascii(want))


def is_json(text):
    return text.lstrip().startswith("{")


def equal(text, facts):
    """What to print for an equal block: which part of the file was compared, what it says, and what is not saved."""
    result = "Measured: %s%s" % counted(facts) if facts["check"] == "text" else "Result: %s." % facts["result"]
    if is_json(text):
        words = "the whole file, %s" % result
    else:
        _, first, last = find_block(text)
        words = "lines %d to %d, %s Other text in the file was not checked." % (first + 1, last + 1, result)
    if facts["check"] == "text":
        words += (" With the limits from the options of this command: %s." % decision(facts) if decision(facts)
                  else " No limits were given as options.")
        words += " The baseline comes from the options too." if facts["baseline_sha256"] else ""
        words += " " + NOT_SAVED
    return "equal: " + words


def difference(text, facts):
    if is_json(text):
        found = json_difference(parse(text), json.loads(as_json(facts)))
    else:
        found = markdown_difference(text, facts)
    # A reader who leaves out an option must not think that the card was edited.
    return "%s. %s" % (found, FROM_OPTIONS) if found and facts["check"] == "text" else found


# ---------------------------------------------------------------- command line

def build_parser():
    parser = argparse.ArgumentParser(
        prog="quantcheck card", allow_abbrev=False,
        description="Print a short public text (a card) about one saved result, for a model card or a README. "
                    "With --check, compare such a text with the saved result.",
        epilog="Exit codes. Without --check: 0 card printed, also for a flagged result; 2 no card. "
               "With --check: 0 the card is equal; 1 a difference, the first one is named; 2 an input cannot be "
               "used. Guide: " + GUIDE)
    parser.add_argument("result", metavar="RESULT",
                        help="the --out-dir folder of quantcheck compare, the record file of quantcheck text --save, "
                             "or a code screen record folder that quantcheck verify accepts")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown", help="default: markdown")
    parser.add_argument("--check", metavar="BLOCK_FILE", help="a file with one card, Markdown or JSON")
    group = parser.add_argument_group("only for a record of quantcheck text",
                                      "The record holds answers and no limits. The card starts with the measured "
                                      "counts. If you give limits, a second sentence has the result with them and "
                                      "says that they are not in the record. Without limits the card has counts only.")
    group.add_argument("--tasks", metavar="TASKS.jsonl", help="the task file of the run (needed)")
    group.add_argument("--baseline", metavar="RECORD.json", help="the baseline record of the run")
    group.add_argument("--min-passed", type=int, metavar="N", help="as in quantcheck text, at least 1")
    group.add_argument("--fail-on-regression", action="store_true", help="as in quantcheck text")
    return parser


def main(argv, root):
    args = build_parser().parse_args(argv)
    try:
        require(root, "the bundled scripts are missing. Reinstall the package")
        text = read_block(args.check) if args.check is not None else None
        facts = make(root, args.result, args.tasks, args.baseline, args.min_passed, args.fail_on_regression)
        if text is not None:
            found = difference(text, facts)
            # The first difference is the row or the key of the settings, because their file is not there.
            if found and facts["check"] == "text" and facts["answers_sha256"] and not facts.get("asked_with") and re.search("'(%s|asked_with)'" % ASKED, found) \
                    and not saved_settings(args.result, facts["answers_sha256"]):
                found = NO_RUN_FILE
            output = "difference in " + found if found else equal(text, facts)
        else:
            output = as_json(facts) if args.format == "json" else markdown(facts)
        output.encode("ascii")
    except Exception as exc:  # exit 1 means a difference, so nothing else may end with it
        message = "an input has a value that cannot be used. Give RESULT as the command that made it wrote it"
        if isinstance(exc, Refused):
            message = str(exc)
        elif isinstance(exc, OSError):
            message = "a file cannot be read or written (%s). Give files that can be read" % (exc.strerror or type(exc).__name__)
        print("quantcheck card: %s." % message.rstrip("."), file=sys.stderr)
        return 2
    if text is not None:
        print(output)
        return int(found is not None)
    sys.stdout.flush()
    getattr(sys.stdout, "buffer", sys.stdout).write(  # the same bytes on every system
        output.encode("ascii") if hasattr(sys.stdout, "buffer") else output)
    return 0
