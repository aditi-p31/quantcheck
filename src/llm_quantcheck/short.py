"""The short result on the screen of quick, sweep and demo. --details prints the long one.

Nothing here decides anything. Every count and every result comes from a row that quick or sweep has made already.
"""
import re
import shlex
import sys
import textwrap
import unicodedata
from urllib.parse import urlsplit

from llm_quantcheck import outcome, packs, repeats

WIDTH = 79  # columns of one line, but a path or a command is never broken
QUESTION, ANSWER = 42, 18  # columns of the table
ROWS, ROWS_OK, SAME = 5, 3, 3  # rows, rows of a pack if the result is OK, rows with one and the same answer
FEW = 2  # so many failed tasks of a pack are shown as questions by sweep, and more of them as names
# What the failed rules of harness/text_checks.py mean in two or three words. The most telling comes first.
PROBLEMS = {
    "empty_answer": "empty", "invalid_answer": "not text", "invalid_json": "invalid JSON", "json_equals": "wrong JSON",
    "exact": "wrong answer", "raw_one_of": "wrong answer", "contains": "wrong answer", "bullet_count": "wrong list",
    "line_count": "wrong lines", "truncated": "cut off", "invalid_finish": "no normal end", "max_words": "too long",
    "excludes": "unwanted text"}
KINDS = {"smoke": "easy tasks", "format": "format tasks", "translation": "translation tasks"}
NOT_SHOWN = {
    "smoke": "These are easy tasks. Passing them does not mean that the model is good.",
    "format": "These tasks are strict. Small models that work can fail them, so compare with a build that you trust.",
    "translation": "These checks cover specific words and formats. Read the translations for meaning, even if every task passes."}


# ---------------------------------------------------------------- words

def wrapped(text):
    return textwrap.wrap(text, WIDTH, break_long_words=False, break_on_hyphens=False)


def tasks(number):
    return "%d task%s" % (number, "" if number == 1 else "s")


def models(number):
    return "%d model%s" % (number, "" if number == 1 else "s")


def kind(suite):
    return KINDS.get(suite.pack, "tasks")


def asking(label, suite):
    """The line before a run. The result comes after it."""
    return "asking %s %d question%s ..." % (label, len(suite.tasks), "" if len(suite.tasks) == 1 else "s")


def problems(codes):
    """The failed rules in plain words, the most telling first. If there is no text, only that counts."""
    found = list(dict.fromkeys(words for code, words in PROBLEMS.items() if code in codes))
    return [words for words in found if words in ("empty", "cut off")] if "empty" in found else found


def cut(text, width):
    """The start of a text in one line of ASCII. It can hold characters that change the terminal, so they are escaped."""
    pieces = [ascii(character)[1:-1] for character in text[:width + 1]]
    if len("".join(pieces)) <= width and len(text) <= width:
        return "".join(pieces)
    while len("".join(pieces)) > width - 3:
        pieces.pop()
    return "".join(pieces) + "..."


def plain(text):
    """A text of a bundled task in ASCII, for every terminal. One question is in Spanish and has accents."""
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def encodable(text):
    """Can this terminal show the text without losing characters?"""
    try:
        text.encode(getattr(sys.stdout, "encoding", None) or "utf-8")
    except UnicodeEncodeError:
        return False
    return True


def quoted(pack, text, short_prompt=False):
    """Keep translated text legible on capable terminals. Always escape control characters."""
    if pack == "translation":
        return repr(text) if encodable(text) else ascii(text)
    return ascii(plain(text) if pack and short_prompt else text)


class AnswerDisplay:
    """Only for --show-answers. A subset keeps its private task numbers and its own baseline."""

    def __init__(self, suite):
        self.tasks = suite.tasks
        self.pack = suite.pack
        if self.pack is None and packs.is_translation_subset(suite.data):
            self.pack = "translation"

    def lines(self, found, runs=None, short_prompt=False):
        index = found["number"] - 1
        task = self.tasks[index]
        lines = []
        if self.pack == "translation" and task.get("system"):
            lines.append("      system: " + quoted(self.pack, task["system"]))
        lines.append("      prompt: " + quoted(self.pack, task["prompt"], short_prompt=short_prompt))
        if runs is None:
            lines.append("      answer: " + quoted(self.pack, found["answer"]))
        else:
            lines += ["      answer of repeat %d: %s" % (i, quoted(self.pack, runs[i - 1]["answers"][index]))
                      for i in found["failed_in"]]
        return lines


def question(suite, number, width=QUESTION):
    """Translation tasks can share a system message and source prefix. Identify each by its bundled ID."""
    task = suite.tasks[number - 1]
    if suite.pack == "translation":
        return cut(task["id"], width)
    text = "System: " + task["system"] if task["system"] is not None else task["prompt"]
    return textwrap.shorten(plain(text), width, placeholder=" ...")


def answer(text, codes):
    if not text.strip():
        return "(no text)"
    if "raw_one_of" in codes and text != text.strip():  # only this rule counts white space, so quotes show it
        return cut(repr(text), ANSWER)
    return cut(text.strip(), ANSWER)


def table(rows, gap="  "):
    """Aligned columns. The first row holds the names of the columns."""
    wide = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return [gap + gap.join(cell.ljust(width) for cell, width in zip(row, wide)).rstrip() for row in rows]


# ---------------------------------------------------------------- the parts of the screen of quick

def headline(row, suite, minimum, compared, allowed):
    """The count, the result and the limit that decides it. "compared" is True with a baseline."""
    new = row["newly_failed"]
    text = "%s: %d of %d %s passed" % (row["label"], row["passed"], row["tasks"], kind(suite))
    if "repeats" in row:
        text = "%s: %s %s passed in %d repeats" % (row["label"], repeats.span(row), kind(suite), len(row["repeats"]))
    elif compared:
        text += ", %d in the baseline" % (row["passed"] + new - row["recovered"])
    system, gates = row.get("minimum_system_passed"), row["gates_failed"]
    if minimum is None and not compared and system is None:
        if suite.pack == "translation":
            return text + ". No minimum was set."
        return text + ". No limit was given, so there is no result."
    parts = {}
    if minimum is not None:
        parts["below_minimum"] = "at least %d must pass" % minimum
    if compared:
        parts["new_failure"] = "%s that passed there fail%s now" % (tasks(new) if new else "no task", "" if new > 1 else "s")
        if allowed and new:
            parts["new_failure"] += " (at most %d may)" % allowed
    if system is not None:
        parts[outcome.SYSTEM_GATE] = "at least %d of %d tasks with a system message must pass (%d did)" % (
            system, row["system_tasks"], row["system_passed"])
    return "%s. %s, %s." % (text, "FLAGGED" if gates else "OK", " and ".join(
        words for gate, words in parts.items() if gate in gates or not gates))


def pick(failures, texts, most):
    """Up to "most" failed tasks that show different things: other problems first, then other answers, then the rest.

    One and the same answer comes at most SAME times.
    """
    chosen = []

    def said(found):
        return texts[found["number"] - 1]
    for wanted in (lambda f: problems(f["codes"])[:1] not in [problems(c["codes"])[:1] for c in chosen],
                   lambda f: said(f) not in map(said, chosen),
                   lambda f: list(map(said, chosen)).count(said(f)) < SAME):
        for found in failures:
            if len(chosen) < most and found not in chosen and wanted(found):
                chosen.append(found)
    return sorted(chosen, key=lambda found: found["number"])


def failed_table(suite, failures, texts, most):
    """The failed tasks. Of an own task file only a number and the problem, because prompts and answers can be private."""
    new = [f for f in failures if f["newly_failed"]]
    shown, first = new or failures, " that passed before" if new else ""
    if suite.pack:
        chosen = pick(shown, texts, most)
        title = "Task" if suite.pack == "translation" else "Question"
        rows = [(title + first, "Answer", "Problem")] + [
            (question(suite, f["number"]), answer(texts[f["number"] - 1], f["codes"]), problems(f["codes"])[0])
            for f in chosen]
    else:
        chosen = shown[:ROWS]
        rows = [("Task" + first, "Problem")] + [(f["task"], ", ".join(problems(f["codes"]))) for f in chosen]
    lines, more = table(rows), len(shown) - len(chosen)
    lines += ["  and %d more" % more] if more else []
    if new and len(failures) > len(new):
        lines.append("  %s failed in both runs." % tasks(len(failures) - len(new)).replace(" ", " other ", 1))
    elif not new and failures[0]["newly_failed"] is not None:
        lines.append("  %s in the baseline too." % ("It failed" if len(failures) == 1 else "All %d failed" % len(failures)))
    return lines


def full_list(suite, failures):
    """--show-answers: every failed task with its prompt and its whole answer."""
    display = AnswerDisplay(suite)
    lines = []
    for found in sorted(failures, key=lambda f: (not f["newly_failed"], f["number"])):
        lines.append("  %s: %s%s" % (found["task"], ", ".join(problems(found["codes"])),
                                     " (passed in the baseline)" if found["newly_failed"] else ""))
        lines += display.lines(found, short_prompt=True)
    return lines


def system_dropped(row):
    """True if every task with a system message failed while most of the others passed. If most tasks fail, there is no special
    reason to suspect the system message.
    """
    others = row["tasks"] - row["system_tasks"]
    return outcome.all_system_failed(row) and row["passed"] > 0 and 2 * row["passed"] >= others


def sign_words(row, silent, max_tokens):
    """One sentence for each sign that was found. "silent" counts the answers with no text at the token limit."""
    known = (("repeating_answers", "repeat one short piece of text", "repeats one short piece of text"),
             ("empty_answers", "have no text", "has no text"),
             ("answers_with_markers", "contain chat format markers, such as <|im_end|> or [/INST]",
              "contains chat format markers, such as <|im_end|> or [/INST]"),
             ("answers_at_token_limit", "were cut off at %d tokens" % max_tokens,
              "was cut off at %d tokens" % max_tokens),
             ("answers_without_finish_reason", "came without a finish reason from the server, so they count as cut off",
              "came without a finish reason from the server, so it counts as cut off"))
    same = row["largest_identical_group"]
    found = []
    for name, many, one in known:
        number = row[name]
        if number and not (silent == number and name in ("empty_answers", "answers_at_token_limit")):
            found.append((number, one if number == 1 else many))
    if row["passed"] < row["tasks"] and 2 * same > row["tasks"] and same > row["repeating_answers"]:
        found.append((same, "are one and the same text"))
    return " ".join("%d %s%s." % (number, "" if place else "answer " if number == 1 else "answers ", words)
                    for place, (number, words) in enumerate(found))


def sign_lines(row, silent, max_tokens, advice, system_limit):
    """(lines about what the answers show, True if one of them says what to try next)."""
    lines, helps = wrapped(sign_words(row, silent, max_tokens)), []
    if silent:
        helps.append("%d answer%s no text at the limit of %d tokens. A model that thinks first can do this and still work. "
                     "Try a larger --max-tokens with a new --out-dir." % (silent, " has" if silent == 1 else "s have", max_tokens))
    if row["answers_with_thinking"] and row["passed"] < row["tasks"]:
        number = row["answers_with_thinking"]
        helps.append("%d answer%s with a thinking block. %s." % (number, " starts" if number == 1 else "s start", advice))
    if system_dropped(row):
        helps.append("%s a system message failed. The model may not see system messages.%s" % (
            "The task with" if row["system_tasks"] == 1 else "All %d tasks with" % row["system_tasks"],
            "" if system_limit else " To flag this, add --min-system-passed 1."))
    if 2 * row["answers_with_markers"] > row["tasks"]:
        helps.append("The server may use a chat format that does not fit this model.")
    for text in helps:
        lines += wrapped(text)
    if row["thinking_removed"]:  # a separate field for the thinking is in the line of quantcheck endpoint on stderr
        lines += wrapped("--strip-thinking removed the thinking from %d of %d answers before they were checked." % (
            row["thinking_removed"], row["tasks"]))
    return lines, bool(helps)


def address(url):
    """The address of a server for a command on the screen. A longer path than /v1 can hold a key or a name, so it is left out."""
    return shlex.quote(url) if re.fullmatch("/?(v[0-9]+/?)?", urlsplit(url).path) else "URL"


def compare_command(args, record):
    """quantcheck quick for another build, with the options of this run that change what is asked. Local folders, the name of an
    own task file and the path of an address are left out, because a log can be public.
    """
    words = ["quantcheck", "quick", *(["--base-url", address(args.base_url)] if args.base_url else [])]
    for option, value in (("--key-env", args.key_env), ("--key-header", args.key_header),
                          ("--llama-bin", args.llama_bin and "DIR"), ("--pack", args.pack),
                          ("--tasks", args.tasks and "TASKS.jsonl")):
        words += [option, shlex.quote(value)] if value else []
    words += ["--max-tokens", str(args.max_tokens)] if args.max_tokens != outcome.MAX_TOKENS else []
    words += ["--max-tokens-field", args.max_tokens_field] if "max_tokens_field" in vars(args).get("given", {}) else []
    words += [word for option, value in (("--seed", args.seed), ("--temperature", args.temperature)) if value is not None
              for word in (option, str(value))]
    words += [flag for flag, there in (("--no-seed", args.no_seed), ("--strip-thinking", args.strip_thinking),
                                       ("--allow-http", args.allow_http)) if there]
    return " ".join(words + (["--gguf", "OTHER.gguf"] if args.gguf else ["--model", "OTHER-MODEL"])
                    + ["--baseline", shlex.quote(record)])


def settings_lines(args, times=1):
    """How the server was asked, for a run with --repeat, --seed or --temperature."""
    if not repeats.given(args):
        return []
    first = repeats.asked(args)
    return wrapped("Asked with: %s.%s" % (repeats.asked_words(first, times), " %s." % repeats.not_calibrated(first)
                                          if first["temperature"] else ""))


def quick_lines(suite, row, failures, texts, minimum, args, advice, unexplained, record):
    """The screen of quick. "failures" have the prompts and the answers only with --show-answers."""
    flagged, compared = bool(row["gates_failed"]), args.baseline is not None
    limited = minimum is not None or compared or args.min_system_passed is not None
    lines = [headline(row, suite, minimum, compared, args.max_newly_failed)]
    if not flagged or suite.pack == "translation":
        lines += wrapped(NOT_SHOWN.get(suite.pack, "The result says nothing beyond your own tasks."))
    lines += settings_lines(args)
    if failures:
        lines += ["", *(full_list(suite, failures) if args.show_answers else
                        failed_table(suite, failures, texts, ROWS if flagged or not limited else ROWS_OK))]
    signs, helps = sign_lines(row, outcome.no_text(failures, unexplained), args.max_tokens, advice,
                              args.min_system_passed)
    lines += ["", *signs] if signs else []
    if flagged and not compared and not helps and suite.pack and suite.pack != "translation":
        lines += ["", "Next: check a larger build of this model. If that one passes, suspect this one."]
    if compared and flagged:
        lines += ["", "Next: read the failed answers before you reject this build."]
    if flagged or failures or compared or not limited:
        lines += ["", "All answers: " + shlex.quote(record)]
    if flagged or failures:
        lines += wrapped("Add %s%s." % ("a new --out-dir and " if args.out_dir else "", "--details for all measurements"
                                        if args.show_answers else
                                        "--show-answers to read whole answers, or --details for all measurements"))
    if not flagged and not compared and row["passed"]:
        lines += ["", "Compare another build with this one:", "  " + compare_command(args, record)]
    return lines


def repeat_lines(suite, runs, row, failures, minimum, args, advice, folder):
    """The screen of quick --repeat. "row" and "failures" are those of all repeats, and "runs" has each repeat."""
    times, compared = len(runs), args.baseline is not None
    lines = [headline(row, suite, minimum, compared, args.max_newly_failed)]
    if not row["gates_failed"] or suite.pack == "translation":
        lines += wrapped(NOT_SHOWN.get(suite.pack, "The result says nothing beyond your own tasks."))
    lines += settings_lines(args, times)
    limited = minimum is not None or compared or args.min_system_passed is not None
    lines += wrapped(repeats.rule_of_quick(times, compared)) if limited else []
    if failures:
        shown = failures if args.show_answers else failures[:ROWS]
        width = QUESTION if suite.pack else 0
        title = "Question" if suite.pack and suite.pack != "translation" else "Task"
        rows = [(title, "Failed in", "Problem")] + [
            (question(suite, f["number"], width) if suite.pack else f["task"],
             "%d of %d repeats" % (len(f["failed_in"]), f["of"]), ", ".join(problems(f["codes"])[:1] if suite.pack else problems(f["codes"])))
            for f in shown]
        lines += ["", *table(rows), *(["  and %d more" % (len(failures) - len(shown))] if len(failures) > len(shown) else [])]
        if args.show_answers:
            display = AnswerDisplay(suite)
            for found in shown:
                lines.append("  %s:" % found["task"])
                lines += display.lines(found, runs, short_prompt=True)
    lines += ["", *wrapped("Changed between the repeats: " + repeats.changed_words(row))]
    said = {}  # the repeats with the same signs share one text
    for number, run in enumerate(runs, 1):
        text = " ".join(sign_lines(run["row"], outcome.no_text(run["failures"], run["unexplained"]), args.max_tokens, advice,
                                   args.min_system_passed)[0])
        said.setdefault(text, []).append(number)
    for text, numbers in said.items():
        where = "every repeat" if len(numbers) == times else "repeat " + ", ".join(map(str, numbers))
        lines += ["", *wrapped("In %s: %s" % (where, text))] if text else []
    lines += ["", "All answers: %s, one folder for each repeat" % shlex.quote(folder)]
    return lines + (wrapped("Add a new --out-dir and %s." % (
        "--details for all measurements" if args.show_answers else
        "--show-answers to read whole answers, or --details for all measurements")) if failures else [])


# ---------------------------------------------------------------- the screen of sweep

def sweep_lines(suite, rows, failed, options, settings=()):
    """The table, the names of the failed tasks of each flagged target, and why a target has no result.

    "settings" are the lines of settings_lines().
    """
    baseline, minimum, system = options["baseline"], options["minimum_passed"], options.get("minimum_system_passed")
    limited, times = minimum is not None or baseline or system is not None, options.get("repeat", 1)

    def result(row):
        if row["state"] != "answered":
            return "NO RESULT" if row["state"] == "no_answer" else "NOT COMPARED"
        if row["gates_failed"] or not limited:
            return "FLAGGED" if limited else "-"
        return "baseline" if row["label"] == baseline else "OK"
    head = ("Label", "Passed", *(("Newly failed",) if baseline else ()), *(("Result",) if limited or any(
        row["state"] != "answered" for row in rows) else ()))
    cells = [(row["label"], repeats.count_words(row) if times > 1 else
              "%d of %d" % (row["passed"], row["tasks"]) if row["tasks"] else "-",
              *(("-" if row["newly_failed"] is None else str(row["newly_failed"]),) if baseline else ()), result(row))[:len(head)]
             for row in rows]
    lines = ["%s, %d %s%s%s." % (models(len(rows)), len(suite.tasks), kind(suite),
                                 "" if len(rows) == 1 else " each", ", %d repeats" % times if times > 1 else "")]
    if limited:
        limits = [outcome.limits_text(minimum, len(suite.tasks), baseline, options.get("max_newly_failed", 0))] \
            if minimum is not None or baseline else []
        limits += ["at least %d of %d tasks with a system message must pass" % (system, suite.system_tasks)] \
            if system is not None else []
        lines += wrapped("Limit: %s.%s" % (" and ".join(limits), repeats.short_rule(baseline) if times > 1 else ""))
    lines += [*settings, "", *table([head, *cells])]
    names = []
    for row, failures in zip(rows, failed):
        if not row["gates_failed"]:
            continue
        new = [f for f in failures if f["newly_failed"]] if "new_failure" in row["gates_failed"] else []
        shown = new or failures
        more, start = len(shown) - ROWS, "%s %s: " % (row["label"], "newly failed" if new else "failed")
        if suite.pack and len(shown) <= FEW:
            names += [start + question(suite, f["number"], max(QUESTION, WIDTH - len(start))) for f in shown]
        else:
            names += wrapped("%s%s%s" % (start, ", ".join(f["task"] for f in shown[:ROWS]),
                                         " and %d more" % more if more > 0 else ""))
    lines += ["", *names] if names else []
    if times > 1:
        lines += ["", "Changed between the repeats:", *(line for row in rows for line in wrapped(
            "%s: %s" % (row["label"], repeats.changed_words(row))))]
    reasons = ["%s: %s" % (row["label"], row["reason"]) for row in rows if row["reason"]]  # one line, it can hold a command
    return [*lines, *(["", *reasons] if reasons else []), ""]


def sweep_notes(suite, rows, slow, args):
    """What to try next. "slow" are the targets with answers that have no text at the token limit."""
    texts = [NOT_SHOWN[suite.pack]] if suite.pack and not suite.about["default_min_passed"] else []
    thinks = [row["label"] for row in rows if row["answers_with_thinking"]]
    dropped = [row["label"] for row in rows if row["tasks"] and system_dropped(row)]
    if slow:
        texts.append("Some answers of %s have no text at the limit of %d tokens. A model that thinks first can do this and still work. "
                     "Try a larger --max-tokens with a new --out-dir." % (", ".join(slow), args.max_tokens))
    if thinks:
        texts.append("Some answers of %s start with a thinking block. Try %sa larger --max-tokens with a new --out-dir." % (
            ", ".join(thinks), "" if args.strip_thinking else "--strip-thinking (only for servers) and "))
    if dropped and args.min_system_passed is None:
        texts.append("Every task with a system message failed for %s. The model may not see system messages. To flag this, give the "
                     "same command with --min-system-passed 1." % ", ".join(dropped))
    return [line for text in texts for line in (*wrapped(text), "")]
