"""One page about the folder of a quick run or of a sweep, for people who do not read logs.

The folder is checked first. The page holds what its records and its index say. It asks no model and grades no answer.
"""
import html
import os
from pathlib import Path
import re
import shlex
import sys

from llm_quantcheck import __version__, card, cli, endpoint, hub, outcome, packs, quick, reasons, repeats, signs, sweep
from llm_quantcheck.cli import note
from llm_quantcheck.outcome import Stop

GUIDE = "https://github.com/aditi-p31/quantcheck/blob/main/docs/report.md"
LONGEST = 1000  # characters of one answer, and of one prompt of an own task file
CHECK_LINE = re.compile(r"`quantcheck card --check CARD\.md --tasks TASKS\.jsonl(?: --min-passed (\d{1,9}))?"
                        r"( --baseline BASELINE\.json)?( --fail-on-regression)? RECORD\.json`")
OF_REPEATS = re.compile(r", repeat (\d{1,2}) of (\d{1,2})\. ")
RESULTS = {"flagged": "flagged", "within_limits": "within the limits", "measured": "counts only"}  # for people who do not know our words
STYLE = """
body{font:16px/1.5 system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#1b1b1b;background:#fff}
h1,h2,h3{line-height:1.25}h2{margin-top:2rem;border-bottom:1px solid #ccc}h3{margin:1.5rem 0 .25rem}
p,li,td,th,h1,h2,h3,pre{overflow-wrap:anywhere}
div{overflow-x:auto;margin:1rem 0}table{border-collapse:collapse}th,td{border:1px solid #ccc;padding:.3rem .6rem;text-align:left;vertical-align:top}
pre{white-space:pre-wrap;background:#f4f4f4;padding:.6rem;margin:.4rem 0}
""".strip()


class Different(Exception):
    """The folder does not check equal."""


# ---------------------------------------------------------------- the two forms of a page

def visible(text):
    """Text without characters that are not seen or that change the order of the others. They are shown as codes."""
    return "".join(c if c.isprintable() or c == "\n" else ascii(c)[1:-1] for c in str(text))


def one_line(text):
    return " ".join(visible(text).split())


def as_html(title, blocks):
    def text(value):
        return html.escape(one_line(value), quote=True)

    lines = ["<!DOCTYPE html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
             # Nothing on the page may load anything, whatever a value holds.
             '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">',
             '<meta name="viewport" content="width=device-width, initial-scale=1">',
             "<title>%s</title>" % text(title), "<style>", STYLE, "</style>", "</head>", "<body>", "<h1>%s</h1>" % text(title)]
    for kind, *parts in blocks:
        if kind in ("h2", "h3", "p"):
            lines.append("<%s>%s</%s>" % (kind, text(parts[0]), kind))
        elif kind == "list":
            lines += ["<ul>", *("<li>%s</li>" % text(item) for item in parts[0]), "</ul>"]
        elif kind == "table":
            rows = [[parts[0], "th"], *([row, "td"] for row in parts[1])]
            lines += ["<div><table>", *("<tr>%s</tr>" % "".join("<%s>%s</%s>" % (cell, text(value), cell) for value in row)
                                        for row, cell in rows), "</table></div>"]
        else:
            lines.append("<pre>%s</pre>" % html.escape(visible(parts[0]), quote=True))
    return "\n".join([*lines, "</body>", "</html>"]) + "\n"


def as_markdown(title, blocks):
    def text(value):
        value = re.sub(r"([\\`*\[\]|~])", r"\\\1", one_line(value))
        value = re.sub(r"(?<![0-9A-Za-z])_|_(?![0-9A-Za-z])", r"\\_", value)
        return html.escape(value, quote=False)

    lines = ["# " + text(title)]
    for kind, *parts in blocks:
        lines.append("")
        if kind in ("h2", "h3"):
            lines.append("#" * int(kind[1]) + " " + text(parts[0]))
        elif kind == "p":
            lines.append(re.sub(r"^([#+=-]|\d+[.)])", r"\\\1", text(parts[0])))
        elif kind == "list":
            lines += ["- " + text(item) for item in parts[0]]
        elif kind == "table":
            lines += card.table(list(map(text, parts[0])), [list(map(text, row)) for row in parts[1]])
        else:  # a fence that is longer than every row of backticks in the text cannot be closed by it
            fence = "`" * max(3, 1 + max(map(len, re.findall("`+", parts[0])), default=0))
            lines += [fence, *visible(parts[0]).split("\n"), fence]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- the folder of a sweep

def of_sweep(root, path):
    found, _ = sweep.check_folder(root, path)
    if found:
        raise Different(found)
    folder = sweep.Folder(path)
    index = folder.read_index()
    options, suite = index["options"], outcome.Suite(root, folder.path / sweep.TASKS)
    suite.preserve_custom(index["tasks"])
    made = sweep.make_rows(root, folder, suite, index)
    merged = sweep.merged_rows(folder, index, made)
    runs = {}
    for entry, (row, failures, _) in zip(index["targets"], made):
        if row["tasks"]:
            server = row["source"] == "imported"
            runs.setdefault(row["label"], []).append({
                "row": row, "failures": failures, "answers": outcome.answers_of(folder.record(sweep.key_of(entry))),
                "repeat": entry.get(sweep.REPEAT), "server": server})
    targets = [{"label": row["label"], "asked": row["requested_model"], "row": row, "failures": failures,
                "runs": runs.get(row["label"], [])} for row, failures in merged]
    known = index["tasks"]
    return {"command": "sweep", "suite": suite, "targets": targets, "times": options.get(sweep.REPEAT, 1),
            "pack": (known["pack"], known["pack_version"]), "limits": sweep.limits_of(index, suite), "baseline": options["baseline"],
            "first": sweep.settings_of(options), "max_tokens": options["max_tokens"], "strip": options["strip_thinking"],
            "started": index["runs"][0]["started_utc"], "finished": index["runs"][-1]["finished_utc"],
            "version": index["tool_version"], "environment": index.get(sweep.ENVIRONMENT), "unsaved": "",
            "check": ["quantcheck sweep --check FOLDER"], "part": (),
            "compared": "Compared: the tables and the cards with the records, and every file with its SHA-256 in index.json. In no record, so "
                        "only compared between index.json and the tables: the limits, the times and the targets without a result. Only in "
                        "index.json: the environment.",
            "digests": [("index.json", card.sha256((folder.path / sweep.INDEX).read_bytes()))]}


# ---------------------------------------------------------------- the folder of quick

def suite_of(root, digest, tasks, saved=None):
    pack = packs.find(digest)
    if saved is not None and not isinstance(saved, dict):
        raise Different("%s: invalid task information" % quick.REPEATS)
    translation = pack == "translation"
    if translation and saved is not None and saved.get("pack", False) is None:
        pack = None
    if not pack and tasks is None:
        raise Stop("the run had a task file of your own, or another version of a pack. Give that file with --tasks FILE.")
    suite = outcome.Suite(root, packs.path(pack) if pack else packs.resolve(tasks))
    if suite.sha256 != digest:
        raise Stop("--tasks: this is not the task file of the run.")
    if saved is not None:
        suite.preserve_custom(saved)
        if translation:
            expected = {"pack": suite.pack, "pack_version": suite.version, "sha256": digest, "count": len(suite.tasks)}
            found = card.json_difference(saved, expected, "tasks")
            if found:
                raise Different("%s: %s" % (quick.REPEATS, found))
    return suite


def one_run(root, folder, tasks, baseline, limits=None, part=None, saved=None):
    """One finished run, checked against its card. Without "limits" they are the ones that the card names.

    "part" is the number of a repeat and how many there are. Returns (suite, run, minimum, True if the card allows newly failed tasks).
    """
    if not Path(folder, "record.private.json").is_file() or not Path(folder, "card.md").is_file():
        raise Stop("this folder holds no finished run of quantcheck quick and no sweep.")
    record = card.parse(card.decode(card.read(str(Path(folder, "record.private.json")), "record"), "record"))
    suite = suite_of(root, record["tasks_sha256"], tasks, saved)
    text = card.decode(card.read(str(Path(folder, "card.md")), "card.md"), "card.md")
    if limits is None:
        found = CHECK_LINE.findall(text)
        if len(found) != 1:
            raise Different("card.md: it does not have the command that checks it")
        minimum, compared, block = int(found[0][0]) if found[0][0] else None, bool(found[0][1]), bool(found[0][2])
        if minimum is not None and not 1 <= minimum <= len(suite.tasks):
            raise Different("card.md: its limit cannot be the one of a run")
        if compared and baseline is None:
            raise Stop("the run had a baseline, and the folder does not hold it. Give that record with --baseline RECORD.")
        if baseline is not None and not compared:
            raise Stop("the card of this run has no baseline, so --baseline does not fit.")
        limits = minimum, baseline, len(suite.tasks) if compared and not block else 0, None
    try:
        run = quick.saved_run(root, suite, folder, *limits)
    except quick.Unlike as exc:
        raise Different(str(exc)) from None
    found = card.difference(text, run["facts"])
    if found:
        raise Different("card.md: " + found)
    above = text.split(card.BEGIN)[0].strip()
    said = OF_REPEATS.search(above)
    part = part or (tuple(map(int, said.groups())) if said else ())  # the folder of one repeat can be read alone
    if (above or part) and above != quick.identity_of(run, *part):
        raise Different("card.md: the line above the card is not the one of this run")
    return suite, dict(run, part=part, line=bool(above)), limits[0], bool(limits[2])


def asked_of(run):
    """The temperature and the seed of one run. Those of a model file are always the standard ones."""
    return {key: run["run"]["requested"].get(key, value) if run["server"] else value for key, value in card.STANDARD.items()}


def compared_words(runs, several):
    """What the check of a folder of quick covers, and what the page only repeats from its files."""
    server, line = runs[0]["server"], all(run["line"] for run in runs)
    only = ([] if line else ["the name of the model that was asked for", "the start", "the version"]) + [
        "the end"] + ["the token limit"] * (not several) + ["the environment"] + [
        "what the server said about itself, except the model name in its replies"] * server + [
        "whether a seed was sent, if the temperature is 0"] * (server and not several)
    return "Compared: the record%s and the card with each other%s%s. %sOnly read from the run file and compared with nothing: %s." % (
        ", the answers" if server else "",
        ", and with them the name of the model, the start and the version" if line else "",
        ", and the temperature and the seed" if server else "",
        "The limits are only in repeats.json. They were compared with the result that it names. " if several else "", ", ".join(only))


def of_quick(root, path, tasks, baseline):
    several = Path(path, quick.REPEATS).is_file()
    unsaved = []
    if several:
        index = quick.read_repeats(path)
        if index["complete"] is not True:
            raise Stop("this run has not finished. Give the same command again to go on, then make the page.")
        options, times = index["options"], index["repeat"]
        if (options["baseline_record_sha256"] is None) != (baseline is None):
            raise Stop("the run had a baseline, and the folder does not hold it. Give that record with --baseline RECORD."
                       if baseline is None else "this run had no baseline, so --baseline does not fit.")
        if baseline is not None and card.sha256(card.read(baseline, "--baseline")) != options["baseline_record_sha256"]:
            raise Stop("--baseline: this is not the record that the run was compared with.")
        minimum, allowed, system = options["minimum_passed"], options["max_newly_failed"], options["minimum_system_passed"]
        first = {key: options[key] for key in ("temperature", "seed")}
        runs = []
        for number in range(1, times + 1):
            try:
                suite, run, _, _ = one_run(root, Path(path, "repeat-%d" % number), tasks, baseline,
                                           (minimum, baseline, allowed, system), (number, times), index["tasks"])
            except Different as exc:
                raise Different("repeat-%d/%s" % (number, exc)) from None
            got = asked_of(run)
            for name, want, was in (
                    ("the SHA-256 of the record", index["record_sha256"].get(str(number)), run["row"]["record_sha256"]),
                    ("max_tokens", options["max_tokens"], run["run"]["requested"]["max_tokens"]),
                    ("temperature", first["temperature"], got["temperature"]),
                    ("seed", repeats.seed_of(first, number), got["seed"])):
                if type(want) is not type(was) or want != was:
                    raise Different("%s: %s is not the one of repeat-%d" % (quick.REPEATS, name, number))
            runs.append(dict(run, repeat=number))
        if index["tasks"]["sha256"] != suite.sha256:
            raise Different("%s: it names another task file" % quick.REPEATS)
        row, failures = repeats.merge([r["row"] for r in runs], [r["failures"] for r in runs], [r["answers"] for r in runs], allowed)
        limits = quick.limits_of(suite, minimum, baseline, allowed, system)
        found = card.json_difference(index.get("result"), quick.result_of(row, limits), "result")
        if found:
            raise Different("%s: %s" % (quick.REPEATS, found))
        digests = [("record of repeat %d" % r["repeat"], r["row"]["record_sha256"]) for r in runs]
    else:
        suite, run, minimum, loose = one_run(root, path, tasks, baseline)
        times, first = 1, asked_of(run)
        runs, row, failures = [dict(run, repeat=None)], run["row"], run["failures"]
        limits = quick.limits_of(suite, minimum, None if loose else baseline, 0, None)
        if loose and row["result"] != "flagged":  # the number is not in the folder, so there can be no result
            row = dict(row, result=None)
        # The card has no place for these two limits of quick. Without --fail-on-regression in the card a run can have had the first one.
        unsaved = ["--max-newly-failed"] * loose + ["--min-system-passed"] * bool(suite.system_tasks)
        digests = [("record.private.json", row["record_sha256"])]
    last, need = runs[-1]["run"], "" if suite.pack else " --tasks TASKS.jsonl"
    place = "FOLDER/repeat-1/" if several else "FOLDER/"
    command = runs[0]["facts"]["check_command"].replace("CARD.md", place + "card.md").replace(
        " RECORD.json", " %srecord.private.json" % place).replace("TASKS.jsonl", "builtin:" + suite.pack if suite.pack else "TASKS.jsonl")
    return {"command": "quick", "suite": suite, "targets": [{
                "label": row["label"], "asked": outcome.shown(runs[0]["asked"]) or card.NO_NAME, "row": row, "failures": failures,
                "runs": runs}], "times": times, "pack": (suite.pack, suite.version),
            "unsaved": " and ".join(unsaved), "part": () if several else run["part"], "compared": compared_words(runs, several), "limits": " and ".join(limits) or "none",
            "baseline": outcome.STORED if baseline else None, "first": first, "max_tokens": last["requested"]["max_tokens"],
            "strip": bool(last["requested"].get("strip_thinking")), "started": runs[0]["run"]["started_utc"],
            "finished": last["finished_utc"], "version": last["quantcheck"], "environment": last.get("environment"),
            "check": [command] + ["The same command with repeat-2 to repeat-%d checks the other repeats." % times] * several
            + ["quantcheck report FOLDER%s%s checks all of it before it writes a page."
               % (need, " --baseline BASELINE.json" if baseline else "")],
            "digests": digests}


# ---------------------------------------------------------------- the page

def cut(text):
    return text if len(text) <= LONGEST else "%s\n(cut here, %d of %d characters)" % (text[:LONGEST], LONGEST, len(text))


def broken_words(row, times):
    """The limits that were broken, each with its count. With repeats the counts are the lowest ones."""
    some, words = " in at least one repeat" if times > 1 else "", []
    if "below_minimum" in row["gates_failed"]:
        words.append("only %d of %d tasks passed%s" % (row["passed"], row["tasks"], some))
    if "new_failure" in row["gates_failed"]:
        words.append("%d task%s newly failed against the baseline%s" % (row["newly_failed"], "" if row["newly_failed"] == 1 else "s", some))
    if outcome.SYSTEM_GATE in row["gates_failed"]:
        words.append("only %d of %d tasks with a system message passed%s" % (row["system_passed"], row["system_tasks"], some))
    return " and ".join(words)


def result_words(data):
    """The result in one sentence, then what a reader needs to understand it."""
    rows, limits = [t["row"] for t in data["targets"]], data["limits"]
    lines = []
    missing = [row["label"] for row in rows if row["state"] != "answered"]
    if missing:
        lines.append("Incomplete sweep. There is no full result for: %s. The reasons are below the table." % ", ".join(missing))
    if len(rows) == 1 and rows[0]["tasks"]:
        count = repeats.passed_words(rows[0]) if data["times"] > 1 and all(r["tasks"] for r in rows[0]["repeats"]) else \
            "%s tasks passed" % repeats.count_words(rows[0]) if data["times"] > 1 else \
            "%d of %d tasks passed" % (rows[0]["passed"], rows[0]["tasks"])
        said = {"within_limits": "which is within the limits", "flagged": "which is flagged with these limits"}.get(rows[0]["result"])
        if data["unsaved"] and rows[0]["result"] != "flagged":
            lines += [count + ". %s, but this may not be the full result: quick may have flagged the run for a limit that is not saved in this "
                      "folder (%s)." % ("The card names no limit" if limits == "none" else "That is within the limit that the card names (%s)"
                                        % limits, data["unsaved"]),
                      "The exit code and the output of that run have the full result. Exit code 1 means flagged."]
        else:
            lines.append(count + (". No limits were given, so there are counts and no result." if limits == "none" else
                                  ", %s: %s." % (said, limits) if said else ". The limits: %s." % limits))
        if data["command"] == "quick" and rows[0]["newly_failed"] is not None and "new_failure" not in rows[0]["gates_failed"]:
            lines.append("Newly failed against the baseline: %d." % rows[0]["newly_failed"])
    elif missing and limits != "none" and not any(row["result"] == "flagged" for row in rows):
        lines.append("The completed checks alone cannot establish that the sweep passed. The limits: %s." % limits)
    elif limits == "none":
        lines.append("%d targets were asked. No limits were given, so there are counts and no result." % len(rows))
    else:
        flagged = [row["label"] for row in rows if row["result"] == "flagged"]
        lines.append("%s flagged%s. The limits: %s." % (
            "No target is" if not flagged else "%d of %d targets %s" % (len(flagged), len(rows), "is" if len(flagged) == 1 else "are"),
            ": " + ", ".join(flagged) if flagged else "", limits))
    if any(row["result"] == "flagged" for row in rows):
        lines += ["%sroken: %s." % ("B" if data["command"] == "quick" else row["label"] + ", b", broken_words(row, data["times"]))
                  for row in rows if row["result"] == "flagged"]
        lines.append("Flagged means that at least one limit was broken. It does not show why the tasks failed.")
    if data["part"]:
        lines.append("This page is about repeat %d of %d alone. The other repeats are not on it." % data["part"])
    if limits != "none" and data["times"] > 1:
        lines.append(repeats.rule_of_quick(data["times"], bool(data["baseline"])) if data["command"] == "quick" else
                     repeats.rule(data["times"], data["baseline"], data["baseline"] == outcome.STORED))
    return lines


def by_tag(target, tags):
    """How many tasks of each tag one target passed. A task with repeats has to pass each time."""
    if target["row"]["state"] != "answered":
        return ["-"] * len(tags)
    failed = {found["number"] for found in target["failures"]}
    return ["%d of %d" % (len(set(these) - failed), len(these)) for _, these in tags]


def task_blocks(data, include_prompts, include_answers):
    suite, blocks, number_of = data["suite"], [], {}
    for target in data["targets"]:
        for found in target["failures"]:
            number_of.setdefault(found["number"], []).append((target, found))
    if not number_of:
        if not any(t["runs"] for t in data["targets"]):
            return [("p", "There are no answers.")]
        incomplete = any(t["row"]["state"] != "answered" for t in data["targets"])
        return [("p", "No task failed in the available runs." if incomplete else "No task failed.")]
    for number in sorted(number_of):
        task = suite.tasks[number - 1]
        blocks.append(("h3", "%s%s" % (task["id"], " (tag: %s)" % task["tag"] if task.get("tag") else "")))
        if suite.pack or include_prompts:
            blocks.append(("p", "The task asks:"))
            blocks.append(("pre", task["prompt"] if suite.pack else cut(task["prompt"])))
            if task["system"] is not None:
                blocks += [("p", "It has this system message:"), ("pre", task["system"] if suite.pack else cut(task["system"]))]
        else:
            blocks.append(("p", "What this task asks is only in your task file. --include-prompts shows it here."))
        for target, found in number_of[number]:
            words = repeats.failed_words(found) if "failed_in" in found else "failed"
            blocks.append(("p", "%s%s. %s" % (target["label"] + " " + words if data["command"] == "sweep" else words.capitalize(),
                                              " (newly failed against the baseline)" if found["newly_failed"] else "",
                                              "What the failed %s:" % ("rule means" if len(found["codes"]) == 1 else "rules mean"))))
            blocks.append(("list", ["%s: %s." % (code, reasons.RULES[code]) for code in found["codes"]]))
            for run in target["runs"] if include_answers else ():
                if number in [f["number"] for f in run["failures"]]:
                    blocks.append(("p", "Its answer%s:" % (" in repeat %d" % run["repeat"] if run["repeat"] else "")))
                    blocks.append(("pre", cut(run["answers"][number - 1]) or "(empty)"))
    return blocks


def sign_items(data):
    items = []
    for target in data["targets"]:
        found = {}  # the repeats with the same signs share one item
        for run in target["runs"]:
            lines = signs.lines(run["row"], run["answers"], [f["number"] for f in run["failures"]], data["max_tokens"], "")
            found.setdefault(" ".join(line.strip().rstrip(".") + "." for line in lines), []).append(run["repeat"])
        for words, numbers in found.items():
            name = "" if numbers == [None] else ", repeat%s %s" % ("" if len(numbers) == 1 else "s", ", ".join(map(str, numbers)))
            items.append("%s%s: %s" % (target["label"], name, words))
    return items


def not_shown(data):
    suite, times, first = data["suite"], data["times"], data["first"]
    lines = ["This run does not show %s." % (suite.about["does_not_show"] if suite.pack else "anything beyond your own tasks")]
    if any(run["server"] for t in data["targets"] for run in t["runs"]):
        lines.append("It is about the answers of a server at that time. The model file behind a server was not checked.")
    if first["temperature"]:
        lines.append(repeats.not_calibrated(first) + ".")
    if times > 1:
        lines.append("The repeats show what came back in these runs. They do not show what the next run gives." + (
            "" if first["temperature"] else " At temperature 0 the seed plays no role in what a model samples, so equal repeats only "
                                            "say that the same answers came back."))
    if data["strip"]:
        lines.append("A thinking block at the start of an answer was removed before the answer was saved (--strip-thinking).")
    return lines


def environment_rows(data):
    about = data["environment"] or {}
    rows = [[name, about[key]] for key, name in (("python", "Python"), ("system", "System"), ("release", "Release of the system"),
                                                 ("machine", "Type of the machine")) if about.get(key)]
    llama = about.get("llama_server")
    if llama:
        rows.append(["llama-server, as it said itself", llama["version_reported"] or "left out: %s" % llama.get("left_out")])
    for target in data["targets"]:
        for key, name in (("server_software", "server software"), ("server_quantization", "quantization"),
                          ("server_model_digest", "model digest")):
            if target["row"].get(key):
                rows.append(["%s: %s, as the server said" % (target["label"], name), target["row"][key]])
    return rows


def retention_blocks(data):
    """Compare the sets of tasks passed on every run, using the checked sweep's merged failures."""
    label, suite = data["baseline"], data["suite"]
    if label in (None, outcome.STORED):
        return []

    def complete(target):
        row = target["row"]
        return (row["state"] == "answered" and row["tasks"] == len(suite.tasks)
                and not row.get("different_facts") and len(target["runs"]) == data["times"])

    baseline = next((t for t in data["targets"] if t["label"] == label), None)
    if not baseline or not complete(baseline):
        return []
    missed = {f["number"] for f in baseline["failures"]}
    total = len(suite.tasks) - len(missed)
    if not total:
        return []
    rows = []
    for target in data["targets"]:
        if target is baseline or not complete(target) or target["row"]["newly_failed"] is None:
            continue
        failed = {f["number"] for f in target["failures"]}
        lost = len(failed - missed)
        added = sorted(missed - failed)
        names = [suite.tasks[i - 1]["id"] if suite.pack else str(i) for i in added[:10]]
        more = " and %d more" % (len(added) - 10) if len(added) > 10 else ""
        rows.append([target["label"], "%d of %d" % (total - lost, total), lost, len(added),
                     (", ".join(names) + more) if names else "-"])
    if not rows:
        return []
    return [("h3", "Baseline tasks kept"),
            ("p", "Only complete comparisons are shown. A pass here requires passing every run for that target. "
             "Lost tasks passed every baseline run and failed at least once here. "
             "Added tasks failed at least once in the baseline and passed every run here. "
             "Added passes do not cancel losses."),
            ("table", ["Target", "Kept", "Lost", "Added", "Added tasks" if suite.pack else "Added task numbers (from 1)"], rows)]


def text_change_blocks(data):
    """One count per task across all answered repeats of a target. Show no extra private identifiers."""
    rows = []
    for target in data["targets"]:
        runs = target["runs"]
        changed, same_grade = [], 0
        if len(runs) >= 2:
            grades_changed = {task["number"] for task in target["row"]["changed_tasks"]}
            for i, answer in enumerate(runs[0]["answers"]):
                if any(run["answers"][i] != answer for run in runs[1:]):
                    changed.append(data["suite"].tasks[i]["id"] if data["suite"].pack else str(i + 1))
                    same_grade += int(i + 1 not in grades_changed)
        names = ", ".join(changed[:10]) + (" and %d more" % (len(changed) - 10) if len(changed) > 10 else "")
        rows.append([target["label"] if data["command"] == "sweep" else "Model",
                     "%d of %d" % (len(runs), data["times"]),
                     "%d of %d" % (len(changed), len(data["suite"].tasks)) if len(runs) >= 2 else "-",
                     str(same_grade) if len(runs) >= 2 else "-", names or "-"])
    return [("h2", "Answer text across repeats"),
            ("p", "Each task counts once if any saved reply differs, including spacing, empty or cut-off text. "
             "Same grade counts those changes where the task always passed or always failed. "
             "At least two answered repeats are needed. A text change alone does not affect the result."),
            ("table", ["Target", "Answered repeats", "Text changed", "Same grade",
                       "Changed tasks" if data["suite"].pack else "Changed task numbers (from 1)"], rows)]


def extended_number(text, term):
    """A digit touching a numeric edge of the required text, with no intact occurrence."""
    start = text.find(term)
    if start < 0:
        return False
    while start >= 0:
        end = start + len(term)
        left = term[0].isdecimal() and start > 0 and text[start - 1].isdecimal()
        right = term[-1].isdecimal() and end < len(text) and text[end].isdecimal()
        if not left and not right:
            return False
        start = text.find(term, start + 1)
    return True


def extra_braces(text, term):
    return "{" + term in text or term + "}" in text


def literal_risks(task, answer):
    """Flag possible transcription issues. Skip ambiguous source occurrences, including overlaps."""
    prompt = task["prompt"]
    number = placeholder = False
    first_end, last_start = len(prompt) + 1, -1
    for value in task["checks"].get("contains", ()):
        term = value.strip()
        start = prompt.find(term)
        if not term or start < 0 or prompt.find(term, start + 1) >= 0:
            continue
        if re.fullmatch(r"\{[A-Za-z_][A-Za-z_0-9]*\}", term):
            if not extra_braces(prompt, term):
                placeholder |= answer.count(term) > 1 or extra_braces(answer, term)
            continue
        if term[0].isdecimal() or term[-1].isdecimal():
            number |= not extended_number(prompt, term) and extended_number(answer, term)
        # Two non-overlapping source terms repeated in the reply may be a second translation or a note.
        if sum(c.isalpha() for c in term) >= 3 and answer.count(term) > 1:
            first_end = min(first_end, start + len(term))
            last_start = max(last_start, start)
    return number, placeholder, first_end <= last_start


def literal_blocks(data):
    """Report possible issues on passing replies. Never include literals, prompts or answer text."""
    suite, rows = data["suite"], []
    for target in data["targets"]:
        counts, flagged = [0, 0, 0], set()
        for run in target["runs"]:
            failed = {item["number"] for item in run["failures"]}
            for i, answer in enumerate(run["answers"], start=1):
                if i in failed or not answer:
                    continue
                risks = literal_risks(suite.tasks[i - 1], answer)
                if any(risks):
                    flagged.add(i)
                    counts = [n + risk for n, risk in zip(counts, risks)]
        if flagged:
            names = [suite.tasks[i - 1]["id"] if suite.pack else str(i) for i in sorted(flagged)[:10]]
            more = " and %d more" % (len(flagged) - 10) if len(flagged) > 10 else ""
            rows.append([target["label"] if data["command"] == "sweep" else "Model",
                         *map(str, counts), ", ".join(names) + more])
    if not rows:
        return []
    return [("h2", "Passing answers to review"),
            ("p", "Look for a longer number, a repeated placeholder or extra braces, or two required terms "
             "that both appear more than once. Each column counts passing replies across runs. "
             "A reply can appear in several columns. Check the saved answers. The grades are unchanged."),
            ("table", ["Target", "Longer number", "Placeholder changes", "Repeated terms",
                       "Affected tasks" if suite.pack else "Task numbers (from 1)"], rows)]


def caption_runs(runs):
    """Index incomplete replies once per run, even when reviewing many short sequences."""
    invalid = {"truncated", "invalid_finish", "invalid_answer", "empty_answer"}
    return [(run["answers"], {f["number"] - 1 for f in run["failures"] if invalid.intersection(f["codes"])})
            for run in runs]


def caption_counts(runs, positions):
    """Compare neighboring partial captions within a run. Never bridge missing text or runs."""
    from llm_quantcheck.flicker import step  # flicker also uses this module to check a sweep
    usable = edits = removed = 0
    for answers, missing in runs:
        for a, b in zip(positions, positions[1:]):
            if a in missing or b in missing:
                continue
            old, new = (answers[i].strip() for i in (a, b))
            if not old or not new:
                continue
            usable += 1
            _, lost = step(old, new)
            if lost:
                edits += 1
                removed += lost
    return usable, edits, removed


def caption_groups(suite, sequences):
    """Map the reviewer's 1-based task numbers, or use only verified translation groups."""
    groups = []
    if sequences:
        seen = set()
        size = len(suite.tasks)
        for sequence in sequences:
            numbers = sequence.split(",")
            if len(numbers) < 2 or any(len(n) > len(str(size)) or not re.fullmatch("[1-9][0-9]*", n)
                                      for n in numbers):
                raise Stop("--caption-sequence expects at least two task numbers, for example 1,2,3.")
            indices = [int(n) - 1 for n in numbers]
            if any(i >= size for i in indices) or any(a >= b for a, b in zip(indices, indices[1:])):
                raise Stop("--caption-sequence needs increasing task numbers from 1 to %d." % size)
            if seen.intersection(indices):
                raise Stop("--caption-sequence cannot use a task in two sequences.")
            seen.update(indices)
            groups.append((", ".join(numbers), indices))
        return groups
    if suite.pack != "translation" and (suite.pack or not packs.is_translation_subset(suite.data)):
        return []
    positions = {task["id"]: i for i, task in enumerate(suite.tasks)}
    for key, pair in (("partial-zh", "English to Chinese"), ("partial-en", "Spanish to English")):
        ids = ["%s-%d" % (key, n) for n in (1, 2, 3)]
        if all(name in positions for name in ids):
            groups.append((pair, [positions[name] for name in ids]))
    return groups


def caption_blocks(data, sequences=None):
    groups = caption_groups(data["suite"], sequences)
    if not groups:
        return []
    rows = []
    for target in data["targets"]:
        runs = caption_runs(target["runs"])
        for label, indices in groups:
            usable, edits, removed = caption_counts(runs, indices)
            rows.append([target["label"] if data["command"] == "sweep" else "Model", label,
                         "%d of %d" % (usable, (len(indices) - 1) * data["times"]),
                         str(edits) if usable else "-", str(removed) if usable else "-"])
    if not rows:
        return []
    heading = "Task numbers (from 1)" if sequences else "Translation"
    note = ("Each row compares adjacent replies in a sequence chosen by the reviewer. Only the selected tasks count. "
            if sequences else "Each run compares independent translations of three growing inputs. ")
    return [("h2", "Caption revisions"),
            ("p", "A revision takes back part of the previous text. Like quantcheck flicker, this ignores "
             "outer whitespace and common punctuation at the end of the previous reply. Removed characters "
             "count Unicode code points after the shared prefix. Incomplete replies are excluded."),
            ("table", ["Target", heading, "Usable updates", "Revisions", "Removed characters"], rows),
            ("p", note + "A rewrite can be correct. "
             "These counts do not measure live flicker or latency and do not affect the result.")]


def report_steps(data, sequences, include_prompts, include_answers, labels, markdown):
    """Retain validated task positions and options, never local paths."""
    if not sequences:
        return data["check"]
    steps = list(data["check"])
    command = "quantcheck report FOLDER"
    if data["command"] == "quick":
        steps.pop()  # replace the default report command
        if not data["suite"].pack:
            command += " --tasks TASKS.jsonl"
        if data["baseline"]:
            command += " --baseline BASELINE.json"
    for sequence in sequences:
        command += " --caption-sequence " + sequence
    for i in range(labels):
        command += " --labels LABELS%d.json" % (i + 1)
    if include_prompts:
        command += " --include-prompts"
    if include_answers:
        command += " --include-answers"
    if markdown:
        command += " --format markdown"
    return steps + [command]


def page(data, include_prompts=False, include_answers=False, sequences=None, labels=0, markdown=False):
    """The page as (title, blocks), the result first. The two forms are made from the same blocks."""
    suite, rows, times = data["suite"], [t["row"] for t in data["targets"]], data["times"]
    blocks = []
    if include_answers:
        blocks.append(("p", "This page holds answers of the model, because it was made with --include-answers. Each one is cut after "
                            "%d characters." % LONGEST))
    if include_prompts and not suite.pack:
        blocks.append(("p", "This page holds prompts of a task file that is not a bundled pack, because it was made with "
                            "--include-prompts. Each one is cut after %d characters." % LONGEST))
    blocks += [("h2", "Result"), *(("p", line) for line in result_words(data))]
    if data["command"] == "sweep":
        blocks.append(("table", ["Target", "Tasks passed", "Newly failed", "Result", "Failed tasks"], [
            [row["label"] + (" (baseline)" if row["label"] == data["baseline"] else ""),
             repeats.count_words(row) if times > 1 else "%d of %d" % (row["passed"], row["tasks"]) if row["tasks"] else "-",
             "-" if row["newly_failed"] is None else row["newly_failed"], RESULTS.get(row["result"], "no result"), len(t["failures"])
             if row["tasks"] else "-"] for t, row in zip(data["targets"], rows)]))
        why = ["%s: %s" % (row["label"], row["reason"]) for row in rows if row["reason"]]
        blocks += [("list", why)] if why else []
        blocks += retention_blocks(data)
    tags = outcome.tags_of(suite)
    if tags:
        blocks += [("p", "Tasks passed%s, for each tag of the task file:" % (" in every repeat" if times > 1 else "")),
                   ("table", ["Target", *(tag for tag, _ in tags)], [[t["label"], *by_tag(t, tags)] for t in data["targets"]])]
    blocks += literal_blocks(data)
    blocks += caption_blocks(data, sequences)
    blocks += [("h2", "Failed tasks"), *task_blocks(data, include_prompts, include_answers)]
    if times > 1:
        blocks += [("h2", "Tasks whose result changed between the repeats"), ("list", [
            "%s: %s" % (row["label"], repeats.changed_words(row, lambda number: suite.tasks[number - 1]["id"])) for row in rows])]
        blocks += text_change_blocks(data)
    items, known = sign_items(data), environment_rows(data)
    if items:
        blocks += [("h2", "Signs in the answers"), ("p", "Counted by quantcheck from the answers and not by the grader. No sign changes "
                                                         "the result."), ("list", items)]
    name, version = data["pack"]
    blocks += [("h2", "What was checked"), ("table", ["Target", "Model asked for", "Model as reported", "SHA-256 of the model file"], [
        [t["label"], t["asked"], t["row"].get("model") or "-", t["row"].get("model_sha256") or "not known, a server was asked"
         if t["runs"] else "-"] for t in data["targets"]])]
    blocks.append(("table", ["Fact", "Value"], [
        ["Started", data["started"]], ["Finished", data["finished"]], ["Made with", "QuantCheck %s, quantcheck %s" % (
            data["version"], data["command"])],
        ["Tasks", "%d, %s" % (len(suite.tasks), "pack %s version %s" % (name, version) if name else "own task file")],
        ["SHA-256 of the task file", suite.sha256],
        ["Asked with", "%s, at most %d tokens for one answer" % (repeats.asked_words(data["first"], times), data["max_tokens"])],
        *([["Repeats", str(times)]] if times > 1 else [["Repeat", "%d of %d" % data["part"]]] if data["part"] else [])]))
    blocks += [("h2", "Environment"), ("table", ["Fact", "Value"], known) if known else ("p", "The folder does not hold it.")]
    blocks += [("h2", "What this does not show"), ("list", not_shown(data))]
    blocks += [("h2", "How to check this page"),
               ("p", "This page was made from the records in the folder of the run, with quantcheck report %s. The folder was checked "
                     "first and was equal. %s" % (__version__, data["compared"])),
               ("p", "The page itself is not signed, so check the folder and make the page again:"),
               ("list", report_steps(data, sequences, include_prompts, include_answers, labels, markdown)),
               ("table", ["File", "SHA-256"], [list(pair) for pair in data["digests"]]), ("p", "Guide: " + GUIDE)]
    return "QuantCheck: %s" % ("%d targets, %d tasks" % (len(rows), len(suite.tasks)) if data["command"] == "sweep"
                               else data["targets"][0]["asked"]), blocks


# ---------------------------------------------------------------- command line

def default_out(folder, end="-report.html"):
    """A file next to the folder. In it, sweep --check would name a file that is not in the index."""
    plain = os.path.normpath(folder)
    if os.path.basename(plain) in ("", ".", ".."):
        raise Stop("give a file name with --out, because the folder was given without its name.")
    return plain + end


def build_parser():
    parser = outcome.Parser(
        prog="quantcheck report", allow_abbrev=False,
        description="Write one page about the folder of a quick run or of a sweep, for people who do not read logs. The folder is "
                    "checked first.",
        epilog="The page is one HTML file that loads nothing. It has no answers, and of an own task file only the IDs and the tags, "
               "unless you ask for more. Exit codes: 0 the page was written, 1 the folder does not check equal and there is no page, "
               "2 the folder or an option cannot be used. Guide: " + GUIDE)
    parser.add_argument("folder", metavar="FOLDER", help="the --out-dir folder of quantcheck quick or quantcheck sweep")
    parser.add_argument("--format", choices=("html", "markdown"), default="html", help="html (default) or markdown")
    parser.add_argument("--out", metavar="FILE", help="new file for the page (default: FOLDER-report.html next to the folder. "
                                                      "Markdown is printed)")
    parser.add_argument("--include-prompts", action="store_true", help="show the prompts of your own task file. Those of a pack are "
                                                                       "always shown")
    parser.add_argument("--include-answers", action="store_true", help="show the answers of the failed tasks, each cut after %d "
                                                                       "characters" % LONGEST)
    parser.add_argument("--labels", metavar="FILE", action="append", help="add what a person said: a file that the page of quantcheck label "
                                                                          "saved. Only for a sweep. Can be repeated for several people")
    parser.add_argument("--tasks", metavar="FILE", help="your own task file, for a folder of quick. A sweep has a copy of it")
    parser.add_argument("--caption-sequence", metavar="1,2,3", action="append",
                        help="measure caption revisions for these task numbers in file order, starting at 1. "
                             "Repeat for separate sequences. Replaces automatic groups in this report only")
    parser.add_argument("--baseline", metavar="RECORD", help="the baseline record of a quick run. A sweep has a copy of it")
    return parser


def main(argv, root, installed):
    args = build_parser().parse_args(argv)
    if root is None:
        return cli.fail("the bundled scripts are missing. Reinstall the package.")
    try:
        if not os.path.isdir(args.folder):
            raise Stop("FOLDER: this is not a folder.")
        out = args.out if args.out is not None or args.format == "markdown" else default_out(args.folder)
        if out is not None:
            outcome.new_files({"--out": out}, root, installed)
            if cli.inside(out, args.folder):
                raise Stop("--out must not be in FOLDER, because the check of a sweep names every file that it did not write.")
        whole = Path(args.folder, sweep.INDEX).is_file()
        if whole and (args.tasks or args.baseline):
            raise Stop("--tasks and --baseline are for a folder of quick. A sweep has copies of both.")
        if args.labels and not whole:
            raise Stop("--labels is for the folder of a sweep.")
        data = of_sweep(root, args.folder) if whole else of_quick(root, args.folder, args.tasks, args.baseline)
        title, blocks = page(data, args.include_prompts, args.include_answers, args.caption_sequence,
                             len(args.labels or []), args.format == "markdown")
        if args.labels:
            from llm_quantcheck import label
            place = blocks.index(("h2", "Failed tasks"))
            blocks[place:place] = label.for_report(root, args.folder, args.labels)
        text = (as_html if args.format == "html" else as_markdown)(title, blocks).encode("utf-8")
        if out is None:
            sys.stdout.flush()
            stream = getattr(sys.stdout, "buffer", None)
            stream.write(text) if stream else sys.stdout.write(text.decode("utf-8"))
            sys.stdout.flush()
        else:
            outcome.write(out, text)
            print("The folder checks equal. The page: %s" % shlex.quote(Path(out).as_posix()))
        return 0
    except Different as exc:
        note("quantcheck report: the folder does not check equal, so there is no page. difference in %s" % exc)
        return 1
    except (Stop, packs.PackError, endpoint.EndpointError, hub.HubError, card.Refused) as exc:
        note("quantcheck report: %s" % (str(exc).rstrip(".") + "."))
    except OSError as exc:
        note("quantcheck report: cannot read or write a file (%s)." % (exc.strerror or type(exc).__name__))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):  # exit 1 has a meaning, so never end with it here
        note("quantcheck report: a file in the folder does not have the expected form.")
    return 2
