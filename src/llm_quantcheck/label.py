"""Let a person label the answers of a sweep or of saved files without seeing which model wrote them, and count the labels.

The folder is checked first. The page asks no model, loads nothing and grades nothing. The same command reads its labels again.
"""
import argparse
from base64 import b64encode
from collections import Counter
from hashlib import sha256
from itertools import combinations
import json
import os
from pathlib import Path
import re
import shlex
import sys
import unicodedata

from llm_quantcheck import card, cli, endpoint, hub, outcome, packs, report, saved, sweep
from llm_quantcheck.cli import note
from llm_quantcheck.outcome import Stop
from llm_quantcheck.report import Different

GUIDE = "https://github.com/aditi-p31/quantcheck/blob/main/docs/label.md"
SCHEMA = "quantcheck.labels.v1"
WORDS = ("pass", "fail", "unsure")
EMPTY, OPEN = "empty", "not labelled"  # columns that nobody can choose as a label
NAMED = 10  # question IDs in one line

SCRIPT = """
'use strict';
const $ = id => document.getElementById(id), data = JSON.parse($('data').textContent), all = data.questions;
const store = 'quantcheck-label-' + data.tasks_sha256 + '-' + data.words.join(), ids = new Set(all.flatMap(q => q.answers.map(a => a.id)));
let labels = {}, at = 0, kept = true, sure = false;
function node(tag, text, cls) { const e = document.createElement(tag); e.textContent = text; e.className = cls || ''; return e }
function take(found) {
  let n = 0;
  for (const [id, word] of Object.entries(found)) if (ids.has(id) && data.words.includes(word)) { labels[id] = word; n++ }
  return n
}
function keep() { try { localStorage.setItem(store, JSON.stringify(labels)); kept = true } catch { kept = false } }
function open(q) { return q.answers.some(a => !labels[a.id]) }
function choose(id, word) { if (labels[id] === word) delete labels[id]; else labels[id] = word; keep(); show() }
function go(to) { if (to >= 0 && to < all.length) { at = to; show(); scrollTo(0, 0) } }
function next() {
  for (let i = 1; i <= all.length; i++) if (open(all[(at + i) % all.length])) return go((at + i) % all.length);
  $('note').textContent = 'Every answer has a label. Save the labels now.'
}
function show() {
  sure = false;
  const q = all[at], n = Object.keys(labels).length, first = q.answers.find(a => !labels[a.id]);
  $('count').textContent = n + ' of ' + ids.size + ' answers labelled'; $('bar').value = n / ids.size;
  $('where').textContent = 'Question ' + (at + 1) + ' of ' + all.length + ' \\u00b7 ' + q.id + (q.tag ? ' \\u00b7 ' + q.tag : '');
  $('system').hidden = !q.system; $('told').textContent = q.system || ''; $('prompt').textContent = q.prompt;
  $('back').disabled = at === 0; $('on').disabled = at === all.length - 1;
  $('answers').replaceChildren(...q.answers.map((a, i) => {
    const box = node('article', '', a === first ? 'now' : ''), text = node('pre', a.text), row = node('div', '', 'words');
    text.dir = 'auto';
    box.append(node('h2', 'Answer ' + (i + 1)));
    if (a.times > 1) box.append(node('p', 'Given ' + a.times + ' times, word for word.'));
    if (a.cut) box.append(node('p', 'This answer may be cut off.', 'warn'));
    data.words.forEach((word, k) => {
      const b = node('button', (k < 9 ? k + 1 + '  ' : '') + word);
      b.setAttribute('aria-pressed', labels[a.id] === word); b.onclick = () => choose(a.id, word); row.append(b)
    });
    box.append(text, row); return box
  }));
  $('empty').textContent = q.empty ? (q.answers.length ? 'Also ' : '') + q.empty +
    (q.empty > 1 ? ' empty answers counted automatically.' : ' empty answer counted automatically.') : '';
  $('note').textContent = kept ? 'This browser remembers your labels.' : 'This browser does not remember your labels. Save them before you close the page.'
}
$('back').onclick = () => go(at - 1); $('on').onclick = () => go(at + 1); $('skip').onclick = next;
$('save').onclick = () => {
  const link = node('a', ''), text = JSON.stringify({schema: data.schema, tasks_sha256: data.tasks_sha256, words: data.words,
    questions: all.map(q => q.number), filtered: data.filtered, labels}, null, 1);
  link.href = URL.createObjectURL(new Blob([text], {type: 'application/json'})); link.download = 'labels.json'; link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  $('note').textContent = 'Saved as labels.json in your downloads. To count them, run your quantcheck label command again with labels.json at its end.'
};
$('again').onclick = () => {
  if (sure) { labels = {}; keep(); at = 0; show(); $('note').textContent = 'All labels are removed. The next person can start.' }
  else { sure = true; $('note').textContent = 'This removes every label on this page. Save them first. Click Start over again to go on.' }
};
$('load').onchange = async e => {
  const file = e.target.files[0]; e.target.value = '';
  try {
    const found = JSON.parse(await file.text());
    if (found.schema !== data.schema || found.tasks_sha256 !== data.tasks_sha256) throw Error();
    const n = take(found.labels); keep(); show(); $('note').textContent = n + ' labels read.'
  } catch { $('note').textContent = 'This is not a labels file for these questions.' }
};
document.onkeydown = e => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const first = all[at].answers.find(a => !labels[a.id]), word = data.words[Number(e.key) - 1];
  if (/^[1-9]$/.test(e.key) && word && first) choose(first.id, word);
  else if (e.key === 'ArrowRight') go(at + 1);
  else if (e.key === 'ArrowLeft') go(at - 1)
};
try { take(JSON.parse(localStorage.getItem(store)) || {}) } catch { }
at = Math.max(0, all.findIndex(open)); show();
"""

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-@HASH@'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Label the answers</title>
<style>
*{box-sizing:border-box}body{font:16px/1.5 system-ui,sans-serif;margin:0;color:#1b1b1b;background:#f5f6f7}
main{max-width:80rem;margin:auto;padding:1.25rem}h1{font-size:1.5rem;margin:0}h2{font-size:1rem;margin:0}p{margin:.4rem 0;color:#444}
header,nav{display:flex;flex-wrap:wrap;gap:.6rem;align-items:center}header{justify-content:space-between}progress{width:100%;margin:.6rem 0}
button,.file{font:inherit;padding:.45rem .9rem;border:1px solid #9aa4ad;border-radius:.4rem;background:#fff;color:inherit;cursor:pointer}
button:disabled{opacity:.45;cursor:default}button[aria-pressed=true]{background:#0b5cad;border-color:#0b5cad;color:#fff}
.file input{position:absolute;opacity:0;width:1px}.file:focus-within,button:focus-visible{outline:3px solid #79b0e8}
section,article{background:#fff;border:1px solid #d5dade;border-radius:.6rem;padding:1rem;margin:1rem 0}
#answers{display:grid;gap:1rem;grid-template-columns:repeat(auto-fit,minmax(min(100%,20rem),1fr))}article{margin:0;display:flex;flex-direction:column}
article.now{border-color:#0b5cad;box-shadow:0 0 0 1px #0b5cad}.words{display:flex;flex-wrap:wrap;gap:.5rem;margin-top:auto}
pre{font:inherit;white-space:pre-wrap;overflow-wrap:anywhere;margin:.6rem 0 1rem}.warn{color:#8f3d00;font-weight:600}#where{color:#555;font-size:.9rem}
</style></head><body><main>
<header><h1>Label the answers</h1><span id="count"></span></header><progress id="bar" max="1"></progress>
<p>The page does not say which model wrote an answer. Keep it private, it holds your questions and all answers.</p>
<nav><button id="back">Back</button><button id="on">Next</button><button id="skip">Next without a label</button>
<button id="save">Save labels</button><label class="file">Open saved labels<input id="load" type="file" accept=".json"></label><button id="again">Start over</button></nav>
<p id="note" role="status"></p><noscript>This page needs JavaScript. It loads nothing from the internet.</noscript>
<section><div id="where"></div><details id="system"><summary>System message</summary><pre id="told" dir="auto"></pre></details><pre id="prompt" dir="auto"></pre></section>
<div id="answers"></div><p id="empty"></p><p>Keys: a number labels the marked answer, the arrows change the question.</p>
</main><script id="data" type="application/json">@DATA@</script><script>@SCRIPT@</script></body></html>
"""


# ---------------------------------------------------------------- the answers of a sweep

def answers_in(root, path):
    """What the folder of a sweep holds: its questions, and for each build its answers and the numbers of the failed ones."""
    if not Path(path, sweep.INDEX).is_file():
        raise Stop("FOLDER: this is not the folder of quantcheck sweep. One model alone is a sweep with one line.")
    found, _ = sweep.check_folder(root, path)
    if found:
        raise Different(found)
    folder = sweep.Folder(path)
    index = folder.read_index()
    suite = outcome.Suite(root, folder.path / sweep.TASKS)
    suite.preserve_custom(index["tasks"])
    builds, silent = {}, {}
    for entry, (row, failures, _) in zip(index["targets"], sweep.make_rows(root, folder, suite, index)):
        if not row["tasks"]:
            silent.setdefault(entry["label"], row["reason"])
            continue
        rows = [(r["answer"], r["finish_reason"] == "length") for r in outcome.rows_of(folder.record(sweep.key_of(entry)))]
        builds.setdefault(entry["label"], []).append((rows, {f["number"] for f in failures}))
    if not builds:
        raise Stop("no build in this sweep has answers.")
    return {"suite": suite, "builds": builds, "silent": silent, "baseline": index["options"]["baseline"]}


def code_of(suite, number, answer):
    """The name of one answer in a labels file. The same answer to the same question has it in every sweep with these questions."""
    text, cut = answer
    data = json.dumps([suite.sha256, number, text, cut]).encode("ascii")
    return "%d-%s" % (number, sha256(data).hexdigest()[:16])


def questions_in(data, tags):
    """The questions with their different answers. The order of the answers says nothing about the builds."""
    suite, found = data["suite"], []
    known = {task.get("tag") for task in suite.tasks}
    for tag in tags or ():
        if tag not in known:
            raise Stop("--tag: no question has the tag %s." % ascii(tag))
    even = len({len(runs) for runs in data["builds"].values()}) == 1  # otherwise "given 3 times" names the build with more runs
    for number, task in enumerate(suite.tasks, 1):
        if tags and task.get("tag") not in tags:
            continue
        given = Counter(rows[number - 1] for runs in data["builds"].values() for rows, _ in runs)
        empty = sum(n for (text, _), n in given.items() if not text.strip())
        answers = sorted(({"id": code_of(suite, number, a), "text": a[0], "cut": a[1] or (number, a[0]) in data.get("cut", ()),
                           "times": n if even else 1} for a, n in given.items() if a[0].strip()), key=lambda a: a["id"].partition("-")[2])
        # A question with only blanks still belongs in the saved question list and every build's counts.
        found.append({"number": number, "id": task["id"], "tag": task.get("tag"), "system": task.get("system"),
                      "prompt": task["prompt"], "answers": answers, "empty": empty})
    return found


def page(suite, words, questions):
    payload = {"schema": SCHEMA, "tasks_sha256": suite.sha256, "words": words, "questions": questions}
    if len(questions) < len(suite.tasks):
        payload["filtered"] = True
    parts = {"HASH": b64encode(sha256(SCRIPT.encode("utf-8")).digest()).decode("ascii"), "SCRIPT": SCRIPT,
             "DATA": json.dumps(payload).replace("<", "\\u003c")}
    return re.sub("@(HASH|SCRIPT|DATA)@", lambda m: parts[m[1]], PAGE)


# ---------------------------------------------------------------- the labels of a person

def read_labels(suite, path):
    name = os.path.basename(path)
    if not os.path.isfile(path):
        raise Stop("LABELS: there is no file %s." % ascii(name))
    try:
        found = card.parse(card.decode(card.read(path, name), name))
        words, labels, numbers = found["words"], found["labels"], found["questions"]
        filtered = found.get("filtered", False)
        good = (type(filtered) is bool and found["schema"] == SCHEMA and check_words(words) and set(labels.values()) <= set(words)
                and all(type(n) is int and 1 <= n for n in numbers))
    except (card.Refused, KeyError, TypeError, AttributeError, argparse.ArgumentTypeError):
        good = False
    if not good:
        raise Stop("LABELS: %s was not saved by the page of quantcheck label." % ascii(name))
    if found["tasks_sha256"] != suite.sha256 or max(numbers, default=0) > len(suite.tasks):
        raise Stop("LABELS: %s belongs to other questions than these answers.%s" % (ascii(name), getattr(suite, "hint", "")))
    return {"name": name, "words": words, "labels": labels, "numbers": sorted(set(numbers)), "filtered": filtered}


def label_of(suite, given, number, answer):
    return EMPTY if not answer[0].strip() else given["labels"].get(code_of(suite, number, answer), OPEN)


def named(suite, items):
    """Question IDs in one line, each with its reason."""
    text = ["%s%s" % (suite.tasks[n - 1]["id"], " (%s)" % why if why else "") for n, why in items]
    return ", ".join(text[:NAMED]) + (" and %d more" % (len(text) - NAMED) if len(text) > NAMED else "")


def counted(data, given, baseline):
    """What one person said about each build, as blocks for the terminal and for the page of quantcheck report."""
    suite, numbers = data["suite"], given["numbers"]
    # Older pages skipped entirely blank questions. An explicit tag selection must stay exact.
    if not given.get("filtered") and len(numbers) < len(suite.tasks):
        every = range(1, len(suite.tasks) + 1)
        missing = set(every) - set(numbers)
        if not any(rows[n - 1][0].strip() for runs in data["builds"].values() for rows, _ in runs for n in missing):
            numbers = every
    said = {name: {n: [label_of(suite, given, n, rows[n - 1]) for rows, _ in runs] for n in numbers} for name, runs in data["builds"].items()}
    totals = {name: Counter(word for words in one.values() for word in words) for name, one in said.items()}
    heads = [*given["words"], *(h for h in (EMPTY, OPEN) if any(t[h] for t in totals.values()))]
    blocks = [("table", ["Build", *heads], [[name, *(str(t[h]) for h in heads)] for name, t in totals.items()])]
    tags = outcome.tags_of(suite, numbers)
    if tags:
        by_tag = {(tag, name): Counter(word for n in these for word in one[n]) for tag, these in tags for name, one in said.items()}
        blocks.append(("table", ["Tag", "Build", *heads], [[tag, name, *(str(t[h]) for h in heads)] for (tag, name), t in by_tag.items()]))
    left = sum(t[OPEN] for t in totals.values())
    if left:
        blocks.append(("p", "%d answers have no label yet, so these counts are not final." % left))
    if baseline in said:
        lines = []
        for name, one in said.items():
            if name != baseline:
                moved = [(n, "%s, now %s" % ("/".join(dict.fromkeys(said[baseline][n])), "/".join(dict.fromkeys(one[n]))))
                         for n in numbers if sorted(one[n]) != sorted(said[baseline][n]) and OPEN not in one[n] + said[baseline][n]]
                lines.append("%s: %s" % (name, "%d of %d questions. %s" % (len(moved), len(numbers), named(suite, moved)) if moved else "none"))
        blocks += [("p", "Another label than %s:" % baseline), ("list", lines)] if lines else []
    found = []
    for name, runs in data["builds"].items() if {"pass", "fail"} <= set(given["words"]) else ():
        for word, failed, text in (("pass", True, "failed the automatic check, but the person says pass"),
                                   ("fail", False, "passed the automatic check, but the person says fail")):
            these = [n for n in numbers if any(bad is not None and label_of(suite, given, n, rows[n - 1]) == word and (n in bad) is failed for rows, bad in runs)]
            found += ["%s: %s %s" % (name, named(suite, [(n, "") for n in these]), text)] if these else []
    return blocks + ([("p", "The person and the automatic check do not agree:"), ("list", found)] if found else [])


def in_lines(blocks):
    lines = []
    for kind, *parts in blocks:
        lines += ["", *(card.table(*parts) if kind == "table" else ["- " + item for item in parts[0]] if kind == "list" else parts)]
        if kind == "list":
            del lines[-len(parts[0]) - 1]  # no empty line between a sentence and its list
    return lines


def for_report(root, folder, paths):
    """The part of the page of quantcheck report with the labels of one person or more."""
    data = answers_in(root, folder)
    given = [read_labels(data["suite"], path) for path in paths]
    blocks = [("h2", "What a person said"), ("p", "A person read the answers without seeing which build wrote them. The counts are answers.")]
    for number, one in enumerate(given, 1):
        blocks += ([("h3", "Person %d" % number)] if len(given) > 1 else []) + counted(data, one, data["baseline"])
    people = [dict(one, name="Person %d" % number) for number, one in enumerate(given, 1)]
    return blocks + [("p", agreement(data, first, second)) for first, second in combinations(people, 2)]


def agreement(data, first, second):
    """Where two people gave the same answer another label."""
    both = sorted(set(first["labels"]) & set(second["labels"]), key=lambda code: int(code.partition("-")[0]))
    suite, here = data["suite"], {code_of(data["suite"], n, a) for runs in data["builds"].values() for rows, _ in runs
                                  for n, a in enumerate(rows, 1)}
    both = [code for code in both if code in here]
    other = [(int(code.partition("-")[0]), "%s, %s" % (first["labels"][code], second["labels"][code])) for code in both
             if first["labels"][code] != second["labels"][code]]
    return "%s and %s: the same label for %d of the %d answers that both labelled.%s" % (
        first["name"], second["name"], len(both) - len(other), len(both), " Different: %s." % named(suite, other) if other else "")


# ---------------------------------------------------------------- command line

def valid_word(word):
    """Allow vowel signs and accents attached to a letter or digit, including in Hindi labels."""
    if not 1 <= len(word) <= 30 or not word[0].isalnum():
        return False
    attached = True
    for ch in word[1:]:
        if ch.isalnum():
            attached = True
        elif ch in "_ /.+-":
            attached = False
        elif not attached or unicodedata.category(ch) not in ("Mn", "Mc"):
            return False
    return True


def check_words(words):
    if not isinstance(words, list) or not 2 <= len(words) <= 9 or not all(isinstance(w, str) for w in words):
        raise argparse.ArgumentTypeError("words")
    words = [w.strip() for w in words]
    unique = {unicodedata.normalize("NFC", w) for w in words}
    if len(unique) != len(words) or {EMPTY, OPEN} & unique or not all(map(valid_word, words)):
        raise argparse.ArgumentTypeError("words")
    return words


def split_words(text):
    return check_words(text.split(","))


def build_parser():
    parser = outcome.Parser(
        prog="quantcheck label", allow_abbrev=False,
        usage="quantcheck label FOLDER                 make the page for a person\n"
              "       quantcheck label FOLDER LABELS.json ...  count the labels of each build\n"
              "       quantcheck label --saved NAME=FILE --saved NAME=FILE [LABELS.json ...]  the same for answers that you already have",
        description="Read the answers of a sweep, or answers that you saved earlier, side by side and label them, without seeing which model "
                    "wrote them. Then count the labels of each build.",
        epilog="The page is one private HTML file that loads nothing. The labels file has no questions and no answers. Exit codes: 0 done, "
               "1 the folder does not check equal, 2 something cannot be used. Guide: " + GUIDE)
    parser.add_argument("folder", metavar="FOLDER", nargs="?", help="the --out-dir folder of quantcheck sweep. Leave it out with --saved")
    parser.add_argument("labels", metavar="LABELS.json", nargs="*", help="labels that the page saved. Give several files to compare people")
    parser.add_argument("--saved", action="append", type=saved.target, metavar="NAME=FILE",
                        help="answers that one model already gave, as JSON lines, a JSON list or CSV. Once for each model")
    parser.add_argument("--questions", metavar="FILE", help="with --saved: a file with the questions, if the answers do not have them")
    parser.add_argument("--fields", type=saved.fields, metavar="ROLE=FIELD,...",
                        help="with --saved: where to find id, prompt, answer, tag and system, for example prompt=text,answer=response")
    parser.add_argument("--tag", action="append", metavar="TAG", help="only the questions with this tag, for example safety. Can be repeated")
    parser.add_argument("--words", type=split_words, metavar="A,B,...", help="2 to 9 labels of your own (default: %s)" % ",".join(WORDS))
    parser.add_argument("--out", metavar="FILE", help="new file for the page (default: FOLDER-label.html next to the folder, or saved-label.html)")
    parser.add_argument("--baseline", metavar="BUILD", help="with LABELS: compare each build with this one (default: the baseline of the sweep, or the first --saved)")
    return parser


def source_of(args, root):
    return saved.answers_in(args.saved, args.questions, args.fields) if args.saved else answers_in(root, args.folder)


def command_of(args):
    """The command that made the page, to be given again with the labels."""
    parts = [part for name, path in args.saved or () for part in ("--saved", "%s=%s" % (name, path))] or [Path(args.folder).as_posix()]
    parts += ["--questions", args.questions] if args.questions else []
    parts += ["--fields", ",".join("%s=%s" % pair for pair in args.fields.items())] if args.fields else []
    return "quantcheck label " + " ".join(map(shlex.quote, parts))


def make_page(args, root, installed):
    out = args.out if args.out is not None else "saved-label.html" if args.saved else report.default_out(args.folder, "-label.html")
    outcome.new_files({"--out": out}, root, installed)
    if args.folder and cli.inside(out, args.folder):
        raise Stop("--out must not be in FOLDER, because the check of a sweep names every file that it did not write.")
    data = source_of(args, root)
    questions = questions_in(data, args.tag)
    if not any(q["answers"] for q in questions):
        raise Stop("there is nothing to label, because every answer is empty.")
    outcome.write(out, page(data["suite"], args.words or list(WORDS), questions).encode("utf-8"))
    print("%d answers to %d questions. Open this page in your browser: %s" % (
        sum(len(q["answers"]) for q in questions), len(questions), shlex.quote(Path(out).as_posix())))
    show("Then count the labels: %s labels.json" % command_of(args))
    return data


def show(text):
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(text.encode(encoding, "backslashreplace").decode(encoding))


def count_labels(args, root):
    data = source_of(args, root)
    if args.baseline is not None and args.baseline not in data["builds"]:
        raise Stop("--baseline: no build with answers has this name. The builds: %s." % ", ".join(data["builds"]))
    given = [read_labels(data["suite"], path) for path in args.labels]
    for one in given:
        show("\n".join(["%s:" % one["name"], *in_lines(counted(data, one, args.baseline or data["baseline"])), ""]))
    for first, second in combinations(given, 2):
        show(agreement(data, first, second))
    return data


def main(argv, root, installed):
    args = build_parser().parse_args(argv)
    if root is None:
        return cli.fail("the bundled scripts are missing. Reinstall the package.")
    try:
        if args.saved:
            args.labels = [path for path in (args.folder, *args.labels) if path]
            args.folder = None
        elif args.questions or args.fields:
            raise Stop("--questions and --fields are for --saved NAME=FILE.")
        elif not args.folder:
            raise Stop("give the folder of quantcheck sweep, or answers that you have with --saved NAME=FILE.")
        elif not os.path.isdir(args.folder):
            raise Stop("FOLDER: this is not a folder. For answers in a file use --saved NAME=FILE.")
        if args.labels and (args.tag or args.words or args.out):
            raise Stop("--tag, --words and --out are for making the page. Leave them out to count labels.")
        if args.baseline is not None and not args.labels:
            raise Stop("--baseline is for counting. Give the labels file too.")
        data = count_labels(args, root) if args.labels else make_page(args, root, installed)
        for line in data.get("notes", ()):
            show(line)
        for name, reason in data["silent"].items():
            print("%s has %s: %s" % (name, "repeats without answers" if name in data["builds"] else "no answers and is not counted", reason))
        return 0
    except Different as exc:
        note("quantcheck label: the folder does not check equal, so nothing was done. difference in %s" % exc)
        return 1
    except (Stop, packs.PackError, endpoint.EndpointError, hub.HubError, card.Refused) as exc:
        note("quantcheck label: %s" % (str(exc).rstrip(".") + "."))
    except OSError as exc:
        note("quantcheck label: cannot read or write a file (%s)." % (exc.strerror or type(exc).__name__))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):  # exit 1 has a meaning, so never end with it here
        note("quantcheck label: a file in the folder does not have the expected form.")
    return 2
