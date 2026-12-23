"""What several runs of one model say together: the counts, the tasks whose result changed, and the settings in words.

Nothing here asks a model or grades an answer. Each repeat has its own record, and the text screen reads each one.
"""
from llm_quantcheck import signs
from llm_quantcheck.card import settings_words

SEED = 42  # of the text screen. A test compares it with harness/text_screen.py
MOST = signs.NAMES[:-1] + ("thinking_removed", "reasoning_fields_left_out")  # of these the highest value of any repeat counts
# If two repeats have different values here, they did not ask the same model or runtime.
SAME = ("model", "server_software", "server_quantization", "server_model_digest", "model_sha256", "server_sha256",
        "template_sha256")


# ---------------------------------------------------------------- the settings

def given(args):
    """True if the run has --repeat, --seed or --temperature. A run without them prints and saves what it always did.

    "tools" does not have these options.
    """
    return getattr(args, "repeat", 1) > 1 or any(getattr(args, name, None) is not None for name in ("seed", "temperature"))


def asked(args):
    """The temperature and the seed of the first repeat, from the options of quick or sweep. No seed is None."""
    return {"temperature": args.temperature or 0, "seed": None if args.no_seed else SEED if args.seed is None else args.seed}


def seed_of(first, repeat):
    """The seed of one repeat. Only with a temperature above 0 each repeat has another one, so that it is another sample."""
    return first["seed"] if first["seed"] is None or not first["temperature"] else first["seed"] + (repeat or 1) - 1


def asked_words(first, times):
    if times == 1:
        return settings_words(first)
    if first["seed"] is None or not first["temperature"]:
        return settings_words(first) + " in every repeat"
    return "temperature %s, seeds %d to %d, another one for each repeat" % (
        first["temperature"], first["seed"], seed_of(first, times))


def not_calibrated(first):
    return "The figures from real runs were made at temperature 0 and say nothing about temperature %s" % first["temperature"]


def rule(times, baseline, stored, target="a target", its="its repeats", of=" of that target"):
    """How the limits hold for several repeats, one sentence for each rule."""
    words = "With %d repeats, %s is flagged if any of %s breaks a limit." % (times, target, its)
    if stored:
        words += (" A task counts as newly failed if it passed in the stored baseline and failed in at least one repeat%s." % of)
    elif baseline:
        words += (" A task counts as passed in the baseline only if it passed in every repeat of the baseline, and as newly "
                  "failed for a target if it failed in at least one repeat of that target.")
    return words


# ---------------------------------------------------------------- the results

def against_every(report, failures, stable):
    """Compare one repeat with the tasks that passed in every repeat of the baseline. "stable" has their numbers."""
    for found in failures:
        found["newly_failed"] = found["number"] in stable
    report["newly_failed"] = sum(found["newly_failed"] for found in failures)
    report["gates_failed"] = [gate for gate in report["gates_failed"] if gate != "new_failure"]
    report["gates_failed"] += ["new_failure"] if report["newly_failed"] else []
    report["status"] = "flagged" if report["gates_failed"] else "within_limits"


def merge(rows, failed, answers, allowed=0):
    """One target from the rows of its repeats. Returns (row, failures).

    "failed" has the failures of each repeat and "answers" its answer texts, or None without a result. The row has the keys of
    one run and more: "passed" is the lowest count, "newly_failed" counts a task once however often it failed, a sign has
    the highest value of any repeat, and a value that is not the same in all repeats is None.
    """
    done = [i for i, row in enumerate(rows) if row["tasks"]]
    row = {key: value if all(other[key] == value for other in rows) else None for key, value in rows[0].items()}
    states = [other["state"] for other in rows]
    row["state"] = next((state for state in ("no_answer", "not_compared") if state in states), "answered")
    row["reason"] = next(("repeat %d: %s" % (i, other["reason"]) for i, other in enumerate(rows, 1) if other["reason"]), "")
    counts = [rows[i]["passed"] for i in done]
    row.update(tasks=rows[done[0]]["tasks"] if done else None, passed=min(counts, default=None), result=None, gates_failed=[])
    for name in MOST + ("system_tasks",):
        if name in row:
            row[name] = max((other[name] for other in rows if other[name] is not None), default=None)
    if "system_passed" in row:
        row["system_passed"] = min((other["system_passed"] for other in rows if other["system_passed"] is not None), default=None)
    if "seconds" in row:
        known = [other["seconds"] for other in rows if other["seconds"] is not None]
        row["seconds"] = round(sum(known), 1) if known else None
    failures = {}
    for i in done:
        for found in failed[i]:
            kept = failures.setdefault(found["number"], dict(found, codes=[], failed_in=[], of=len(done)))
            kept["codes"] += [code for code in found["codes"] if code not in kept["codes"]]
            kept["failed_in"].append(i + 1)
            kept["newly_failed"] = kept["newly_failed"] or found["newly_failed"]
            if "answer" in found:
                kept.setdefault("answers", []).append({"repeat": i + 1, "answer": found["answer"]})
    failures = [failures[number] for number in sorted(failures)]
    if "failure_codes" in row:
        codes, looks = {}, {}
        for i in done:
            for code, count in rows[i]["failure_codes"].items():
                codes[code] = codes.get(code, 0) + count
        for found in failures:
            for kind in found["written_to_find"]:
                looks[kind] = looks.get(kind, 0) + 1
        row.update(failure_codes=dict(sorted(codes.items())), failed_tasks_written_to_find=dict(sorted(looks.items())))
    compared = [rows[i]["newly_failed"] for i in done if rows[i]["newly_failed"] is not None]
    row["newly_failed"] = sum(bool(found["newly_failed"]) for found in failures) if compared else None
    if row["state"] == "answered":
        gates = [gate for other in rows for gate in other["gates_failed"]]
        gates += ["new_failure"] if row["newly_failed"] and row["newly_failed"] > allowed else []
        row["gates_failed"] = sorted(set(gates))
        row["result"] = "flagged" if gates else rows[0]["result"]
    texts = [answers[i] for i in done]
    row.update(
        passed_highest=max(counts, default=None), identical_answers=len(done) == len(rows) and all(t == texts[0] for t in texts),
        repeats=[{"repeat": i, "failed_tasks": [found["task"] for found in failed[i - 1]], **{key: other[key] for key in (
            "state", "reason", "tasks", "passed", "newly_failed", "system_passed", "result", "gates_failed", "seconds",
            "record_sha256") if key in other}} for i, other in enumerate(rows, 1)],
        changed_tasks=[{"number": f["number"], "task": f["task"], "passed": len(done) - len(f["failed_in"]), "of": len(done)}
                       for f in failures if len(f["failed_in"]) < len(done)],
        different_facts=[key for key in SAME if len({rows[i][key] for i in done if rows[i].get(key) is not None}) > 1])
    return row, failures


# ---------------------------------------------------------------- the results in words

def short_rule(baseline):
    """rule() for the short screen of sweep. A stored baseline has one run."""
    return " A model is flagged if any of its repeats breaks the limit." + (
        " Only tasks that passed in every repeat of the baseline count." if baseline and not baseline.startswith("(") else "")


def span(row):
    """The lowest and the highest count of a merged row in which every repeat has a result."""
    return "%s%d of %d" % ("%d to " % row["passed"] if row["passed"] != row["passed_highest"] else "", row["passed_highest"], row["tasks"])


def count_words(row):
    """The same for any merged row, with the number of repeats if it is needed."""
    times, done = len(row["repeats"]), sum(bool(run["tasks"]) for run in row["repeats"])
    if not done:
        return "-"
    same = row["passed"] == row["passed_highest"]
    return span(row) + (" in %d of %d repeats" % (done, times) if done < times else " in all %d repeats" % times if same else "")


def passed_words(row):
    """The same as a sentence about finished repeats."""
    return "%s tasks passed in %s%d repeats" % (span(row), "all " if row["passed"] == row["passed_highest"] else "", len(row["repeats"]))


def changed_words(row, name=None):
    """The tasks whose result changed between the repeats, or one line that says that none did. "name" gives the name of a
    task by its number, if it is another one than in the row.
    """
    times, done = len(row["repeats"]), sum(bool(run["tasks"]) for run in row["repeats"])
    if done < 2:
        words = "%d of %d repeats has a result, so nothing can be compared." % (done, times) if done else "no repeat has a result."
    elif row["changed_tasks"]:
        words = ", ".join("%s: passed %d of %d" % (name(t["number"]) if name else t["task"], t["passed"], t["of"])
                          for t in row["changed_tasks"]) + "."
    elif row["identical_answers"]:
        words = "no task changed its result, all %d repeats gave the same %s." % (
            times, "answer" if row["tasks"] == 1 else "%d answers" % row["tasks"])
    else:
        words = "no task changed its result in %d repeats. " % done + (
            "Not all answers were the same." if done == times else "The others have no result.")
    if row["different_facts"]:
        words += " The repeats differ in %s, so they did not all ask the same thing." % ", ".join(row["different_facts"])
    return words


def rule_of_quick(times, stored):
    return rule(times, None, stored, "the run", "them", "")


def failed_words(found):
    return "failed in %d of %d repeats" % (len(found["failed_in"]), found["of"])
