"""Show how much text a live translation takes back while the caption grows.

It reads saved answers only. A prompt that starts with the whole prompt before it counts as the next step of the same caption.
"""
from collections import Counter
import json
import os
from pathlib import Path
import unicodedata

from llm_quantcheck import card, cli, endpoint, label, outcome, packs, short, sweep
from llm_quantcheck.cli import note
from llm_quantcheck.outcome import Stop
from llm_quantcheck.report import Different

GUIDE = "https://github.com/aditi-p31/quantcheck/blob/main/docs/flicker.md"
RECORD = "record.private.json"
ENDS = " \t\r\n.,;:!?\u2026\u3002\uff0c\u3001\uff1b\uff1a\uff01\uff1f"  # a full stop that goes away is no rewrite

NO_SPACES = ("CJK", "HIRAGANA", "KATAKANA", "THAI", "LAO", "KHMER", "MYANMAR")  # words are not set apart by spaces


def chains(tasks):
    """Lists of task numbers whose prompts grow from one to the next."""
    found = []
    for number, task in enumerate(tasks):
        before = tasks[number - 1] if number else None
        if (before and task["system"] == before["system"] and task["prompt"] != before["prompt"]
                and task["prompt"].startswith(before["prompt"].rstrip())):
            found[-1].append(number)
        else:
            found.append([number])
    return [chain for chain in found if len(chain) > 1]


def step(before, after):
    """Length of the text on the screen, and how much of its end is taken back."""
    shown = before.strip().rstrip(ENDS)
    kept = len(os.path.commonprefix([shown, after.strip()]))
    return len(shown), len(shown) - kept


def measure(tasks, answers):
    rows = []
    for chain in chains(tasks):
        steps = [(number, *step(answers[last], answers[number])) for last, number in zip(chain, chain[1:])]
        rows.append({"first": tasks[chain[0]]["id"], "tag": tasks[chain[0]]["tag"], "steps": len(steps),
                     "rewritten": [tasks[number]["id"] for number, _, lost in steps if lost],
                     "shown": sum(shown for _, shown, _ in steps), "taken_back": sum(lost for _, _, lost in steps),
                     "tasks": chain, "empty": sum(not answers[number].strip() for number in chain)})
    return rows


def in_word(char):
    """Whether the character belongs to a word or a number that is set apart by spaces."""
    return unicodedata.category(char)[0] in "LMN" and not unicodedata.name(char, "").startswith(NO_SPACES)


def splits(text, cut):
    """Whether a cut at this place would show a part of a word or a number."""
    if not 0 < cut < len(text):
        return False
    left, right = text[cut - 1], text[cut]
    if unicodedata.category(right)[0] == "M" or in_word(left) and in_word(right):
        return True
    for at in (cut - 1, cut):  # a joining mark just before or just after the cut
        around = text[at - 1:at] + text[at + 1:at + 2]
        if len(around) == 2 and (text[at] in "-.'\u2019" and in_word(around[0]) and in_word(around[1])
                                 or text[at] in ",:/\u00a0\u202f" and around.isdigit()):
            return True
    return False


def agreed(before, after):
    """The start that two translations share, without a word or a number they do not share as a whole."""
    before, after = before.strip(), after.strip()
    cut = len(os.path.commonprefix([before, after]))
    while splits(before, cut) or splits(after, cut):
        cut -= 1
    return after[:cut].rstrip()


def hold_back(tasks, answers):
    """What the viewer sees when a growing caption shows only what two translations in a row agree on."""
    shown = list(answers)
    for chain in chains(tasks):
        shown[chain[0]] = ""
        for last, number in zip(chain, chain[1:-1]):
            shown[number] = agreed(answers[last], answers[number])
    return shown


def print_held(tasks, answers, rows, show_answers):
    shown = hold_back(tasks, answers)
    print("\n  Held back, only what two translations in a row agree on:")
    print("\n".join(table(measure(tasks, shown))[0]))
    growing = [number for row in rows for number in row["tasks"][:-1]]
    print("  Nothing to show yet in %d of %d growing captions. The last caption of each is shown in full."
          % (sum(not shown[number] for number in growing), len(growing)))
    if show_answers:
        for row in rows:
            print()
            for number in row["tasks"]:
                print("    %s  %s" % (display_name(tasks[number]["id"]), visible(shown[number])))


def read_answers(path, suite):
    record = card.parse(card.decode(card.read(str(path), RECORD), RECORD))
    if record["tasks_sha256"] != suite.sha256:
        raise Stop("%s: these answers belong to another task file." % path)
    rows = {row["id"]: row["answer"] for row in record["rows"]}
    if set(rows) != {task["id"] for task in suite.tasks} or not all(isinstance(answer, str) for answer in rows.values()):
        raise Stop("%s: an answer is missing." % path)
    return [rows[task["id"]] for task in suite.tasks]


def share(part, whole):
    return "%d%%" % round(100 * part / whole) if whole else "-"


def visible(text):
    """One line for the screen. A broken model can answer with control characters."""
    clean = "".join(c if c.isprintable() or c in "\n\t" else "?" for c in text)
    return json.dumps(clean, ensure_ascii=not short.encodable(clean))


def display_name(text):
    return text if text.isprintable() and short.encodable(text) else ascii(text)[1:-1]


def table(rows):
    whole = {"name": "all", "steps": sum(r["steps"] for r in rows), "n": sum(len(r["rewritten"]) for r in rows),
             "shown": sum(r["shown"] for r in rows), "taken_back": sum(r["taken_back"] for r in rows)}
    cells = [("Caption", "Steps that rewrote shown text", "Shown text taken back")]
    tags = Counter(r["tag"] for r in rows)
    named = [{**r, "name": r["tag"] if r["tag"] and tags[r["tag"]] == 1 else r["first"],
              "n": len(r["rewritten"])} for r in rows]
    for row in named + [whole]:
        cells.append((display_name(row["name"]), "%d of %d" % (row["n"], row["steps"]), share(row["taken_back"], row["shown"])))
    width = [max(len(line[i]) for line in cells) for i in range(2)]
    return ["  %s  %s  %s" % (a.ljust(width[0]), b.ljust(width[1]), c) for a, b, c in cells], whole


def build_parser():
    parser = outcome.Parser(
        prog="quantcheck flicker", allow_abbrev=False, usage="quantcheck flicker FOLDER [--tasks TASKS.jsonl] [--show-answers] [--hold-back] [--max-rewritten N]",
        description="For live captions and translation: how much of the text on the screen does the model take back while the sentence grows?",
        epilog="FOLDER is the --out-dir of quantcheck quick or sweep. No model is asked. Exit codes: 0 done, 1 more steps than "
               "--max-rewritten rewrote shown text, an answer is empty while a limit is set, or the sweep does not check equal, 2 something cannot be used. Guide: " + GUIDE)
    parser.add_argument("folder", metavar="FOLDER", help="the --out-dir folder of quantcheck quick or sweep")
    parser.add_argument("--tasks", metavar="FILE", help="the task file of a quick run. A sweep keeps its own copy")
    parser.add_argument("--show-answers", action="store_true", help="print the text of every step")
    parser.add_argument("--hold-back", action="store_true",
                        help="also count what viewers would see if a caption showed only the text that two translations in a row agree on")
    parser.add_argument("--max-rewritten", type=int, metavar="N", help="exit 1 if more than N steps of a run rewrote shown text")
    return parser


def growing(suite):
    if not chains(suite.tasks):
        raise Stop("no prompt in the task file continues the one before it. See " + GUIDE)
    return suite


def saved_runs(args, root):
    """The task file and a list of (name, answers), one for each run in the folder."""
    if Path(args.folder, sweep.INDEX).is_file():
        data = label.answers_in(root, args.folder)
        for name, reason in data["silent"].items():
            note("quantcheck flicker: %s has no answers and is not counted: %s" % (name, reason))
        return growing(data["suite"]), [
            (name + (", repeat %d" % i if len(runs) > 1 else ""), [answer for answer, _ in rows])
            for name, runs in data["builds"].items() for i, (rows, _) in enumerate(runs, 1)]
    paths = sorted(Path(args.folder).rglob(RECORD))
    if not paths:
        raise Stop("FOLDER has no saved answers. Give the --out-dir of quantcheck quick or sweep.")
    if args.tasks is None:
        raise Stop("give the task file of this run with --tasks.")
    suite = growing(outcome.Suite(root, packs.resolve(args.tasks)))
    return suite, [(path.parent.relative_to(args.folder).as_posix(), read_answers(path, suite)) for path in paths]


def run(args, root):
    suite, runs = saved_runs(args, root)
    code = 0
    for place, (name, answers) in enumerate(runs):
        rows = measure(suite.tasks, answers)
        lines, whole = table(rows)
        print(("\n" if place else "") + "\n".join([display_name(name) + ":"] * (name != ".") + lines))
        if args.show_answers:
            for row in rows:
                print()
                for number in row["tasks"]:
                    task = suite.tasks[number]
                    print("  %s %s  %s" % ("*" if task["id"] in row["rewritten"] else " ", display_name(task["id"]), visible(answers[number])))
            print("\n  * rewrote text that was already on the screen")
        empty = sum(row["empty"] for row in rows)
        if empty:
            print("  %d of %d answers are empty. An empty answer rewrites nothing, so the count above can look too good."
                  % (empty, sum(len(row["tasks"]) for row in rows)))
        if args.hold_back:
            print_held(suite.tasks, answers, rows, args.show_answers)
        if args.max_rewritten is not None and (empty or whole["n"] > args.max_rewritten):
            print("  FLAGGED, %s" % ("a caption without text cannot pass." if empty else "at most %d may rewrite shown text." % args.max_rewritten))
            code = 1
    return code


def main(argv, root, installed):
    args = build_parser().parse_args(argv)
    if root is None:
        return cli.fail("the bundled scripts are missing. Reinstall the package.")
    try:
        if not os.path.isdir(args.folder):
            raise Stop("FOLDER: this is not a folder.")
        if args.max_rewritten is not None and args.max_rewritten < 0:
            raise Stop("--max-rewritten: give 0 or more.")
        return run(args, root)
    except Different as exc:
        note("quantcheck flicker: the folder does not check equal, so nothing was counted. difference in %s" % exc)
        return 1
    except (Stop, packs.PackError, endpoint.EndpointError, card.Refused, ValueError) as exc:
        note("quantcheck flicker: %s" % (str(exc).rstrip(".") + "."))
    except OSError as exc:
        note("quantcheck flicker: cannot read a file (%s)." % (exc.strerror or type(exc).__name__))
    except (KeyError, TypeError, AttributeError):
        note("quantcheck flicker: a file in the folder does not have the expected form.")
    return 2
