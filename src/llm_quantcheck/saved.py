"""Read answers that were saved by another program, so that a person can label them with quantcheck label.

One file for each model: JSON lines, a JSON list, or CSV. No model is asked. An error names a file and a field, never an answer.
"""
import csv
from hashlib import sha256
import io
import json
import os
import re

from llm_quantcheck import card
from llm_quantcheck.outcome import Stop

ROLES = ("id", "prompt", "answer", "tag", "system")
# A file may have one known field for the prompt and one for the answer. With more of them the user names the right one.
# "a.0.b" goes into objects and lists.
ID = ("custom_id", "id", "question_id", "task_id", "prompt_id", "doc_id", "sample_id", "case_id")
PROMPT = ("prompt", "question", "instruction", "query", "input", "body.messages.-1.content")
ANSWER = ("answer", "response.body.choices.0.message.content", "choices.0.message.content", "response", "output", "reply",
          "completion", "prediction", "generated_text", "model_output")
TAG, SYSTEM = ("tag", "category"), ("system", "system_prompt")
KNOWN = dict(zip(ROLES, (ID, PROMPT, ANSWER, TAG, SYSTEM)))
CUT = ("finish_reason", "stop_reason", "choices.0.finish_reason", "response.body.choices.0.finish_reason")
COMMON = {"base", "chat", "gguf", "instruct", "large", "medium", "mini", "model", "small"}  # no hint at one model
MISSING = object()


def target(text):
    """NAME=FILE of --saved."""
    name, _, path = text.partition("=")
    name = name.strip()
    # The joiners belong to names in Indian scripts and Persian. A bar would break the table of the counts.
    if not path or not 0 < len(name) <= 100 or not re.sub("[\u200c\u200d]", "", name).isprintable() or re.search("^-|[|`<>]", name):
        raise ValueError
    return name, path


def fields(text):
    """ROLE=FIELD,... of --fields."""
    found = {}
    for part in text.split(","):
        role, _, field = (p.strip() for p in part.partition("="))
        if role not in ROLES or not field or role in found:
            raise ValueError
        found[role] = field
    return found


target.__name__, fields.__name__ = "NAME=FILE", "list such as prompt=text,answer=response"


def at(row, field):
    """The value of a field. A field with this exact name wins over a way into an object."""
    if field in row:
        return row[field]
    for part in field.split("."):
        if isinstance(row, dict) and part in row:
            row = row[part]
        elif isinstance(row, list) and re.fullmatch("-?[0-9]{1,6}", part) and -len(row) <= int(part) < len(row):
            row = row[int(part)]
        else:
            return MISSING
    return row


def rows_in(path, option, known):
    """The objects of a file. Lists inside an object that has one of the known fields are not the answers."""
    what = "%s %s" % (option, ascii(os.path.basename(path)))
    text = card.decode(card.read(path, what), what)
    if path.lower().endswith(".csv"):
        csv.field_size_limit(2**31 - 1)
        try:
            rows = list(csv.DictReader(io.StringIO(text, newline=""), strict=True))
        except csv.Error:
            raise Stop("%s: this is not a CSV file." % what) from None
        if any(None in row or None in row.values() for row in rows):
            raise Stop("%s: a line has more or fewer columns than the first line." % what)
    else:
        try:
            rows = json.loads(text)
        except (ValueError, RecursionError):
            rows = []
            for number, line in enumerate(text.split("\n"), 1):
                try:
                    rows += [json.loads(line)] if line.strip() else []
                except (ValueError, RecursionError):
                    raise Stop("%s: line %d is not JSON. Give JSON lines, a JSON list or a .csv file." % (what, number)) from None
        if isinstance(rows, dict):
            lists = [v for v in rows.values() if isinstance(v, list) and v and all(isinstance(r, dict) for r in v)]
            rows = lists[0] if len(lists) == 1 and all(at(rows, field) is MISSING for field in known) else [rows]
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
        raise Stop("%s: there is no list of answers in this file." % what)
    return what, rows


def pick(what, rows, role, given, needed):
    """The field for a role: the one that the user named, else the known one. Two known ones with different texts are not guessed."""
    def which(problem):
        return Stop("%s: %s Name it with --fields %s=FIELD. The fields are: %s." % (
            what, problem, role, ", ".join(ascii(k)[1:-1] for k in list(rows[0])[:30])))
    there = 2 if role == "answer" else 1  # a request that failed has no answer, so half of them is enough
    has = [field for field in ([given[role]] if role in given else KNOWN[role])
           if sum(at(row, field) is not MISSING for row in rows) * there >= len(rows)]
    if role in given:
        if needed and not has:
            raise Stop("%s: not every answer has the field %s." % (what, ascii(given[role])))
        return has[0] if has else None
    if role in ("prompt", "answer"):
        has = [field for field in has if any(isinstance(at(row, field), (str, int, float)) and at(row, field) != "" for row in rows)] or has[:1]
    if role in ("prompt", "answer") or role == "id" and has[:1] != ["custom_id"]:
        has = has[:1] + [field for field in has[1:] if any(at(row, field) != at(row, has[0]) for row in rows)]
        if len(has) > 1 and (needed or role == "id"):
            raise which("which field has the %s, %s?" % (role, " or ".join(map(ascii, has))))
    if not has and needed:
        raise which("which field has the %s?" % role)
    return has[0] if has else None


def words_of(what, value, field, empty=False):
    if empty and (value is None or value != value):  # NaN is not equal to itself
        return ""
    if type(value) in (int, float):
        value = json.dumps(value)
    if not isinstance(value, str):
        raise Stop("%s: the field %s does not hold text. Name the field inside it, for example --fields answer=response.text." % (
            what, ascii(field)))
    return value.encode("utf-8", "replace").decode("utf-8")  # half a surrogate pair cannot be written to a page


def read(path, option, given, prompts=True, answers=True):
    """One file: {"what", "use": {role: field}, "found": {question: {"prompt", "tag", "system", "answers", "seen"}}, "cut", "failed"}.

    With a file of questions the answers need no prompt. Those that they have are in "seen", to be compared."""
    role = "answer" if answers else "prompt"
    what, rows = rows_in(path, option, [given[role]] if role in given else KNOWN[role])
    use = {"prompt": pick(what, rows, "prompt", given, True) if prompts else None}
    use["id"] = pick(what, rows, "id", given, not use["prompt"] or "id" in given and answers)
    use["answer"] = pick(what, rows, "answer", given, True) if answers else None
    if answers and use["answer"] == use["prompt"]:
        raise Stop("%s: the same field cannot be the prompt and the answer. Use --fields prompt=FIELD,answer=FIELD." % what)
    use.update({role: pick(what, rows, role, given, role in given and prompts and answers) for role in ("tag", "system")})
    asked = [f for f in ([given["prompt"]] if "prompt" in given else []) or PROMPT if f != use["answer"]]
    found, cut, failed = {}, {}, 0
    for row in rows:
        def said(role):
            value = at(row, use[role]) if use[role] else None
            return None if value is None or value is MISSING else words_of(what, value, use[role])
        prompt = said("prompt")
        key = said("id") if use["id"] else prompt
        if not key or not key.strip():
            raise Stop("%s: an answer has no question ID." % what)
        if answers and at(row, use["answer"]) is MISSING:
            failed += 1
            continue
        seen = {v.strip() for v in (at(row, f) for f in asked) if isinstance(v, str) and v.strip()} if not prompts else set()
        before = found.setdefault(key, {"prompt": prompt, "tag": said("tag") or None, "system": said("system") or None,
                                        "answers": [], "seen": []})
        if (before["prompt"] or "").strip() != (prompt or "").strip():
            raise Stop("%s: the question ID %s has two different prompts." % (what, ascii(key)))
        if answers:
            text = words_of(what, at(row, use["answer"]), use["answer"], True)
            before["answers"].append(text)
            before["seen"] += [seen] if seen else []
            ends = [end for end in (at(row, field) for field in CUT) if isinstance(end, str)]
            cut[key, text] = cut.get((key, text), False) or ends[:1] in (["length"], ["max_tokens"]) if ends else None
    return {"what": what, "use": use, "found": found, "failed": failed, "cut": cut}


def in_order(key):
    """Question 2 comes before question 10, in whatever order the files have them."""
    return [int(part) if n % 2 else part for n, part in enumerate(re.split(r"([0-9]+)", key))], key


class Questions:
    """What quantcheck label needs to know of a task file."""
    hint = (" Give the files that made the page, and the same --questions. A file that you add needs an answer to every question of "
            "the page.")

    def __init__(self, tasks):
        self.tasks = tasks
        # Labels stay good when a file is added, also one with other spaces at the edges or without the system prompt.
        self.sha256 = sha256(json.dumps([[t["id"], t["prompt"].strip()] for t in tasks]).encode("ascii")).hexdigest()


def answers_in(saved, questions=None, given=None):
    """The same as label.answers_in, from files. Also says what a person should know before the labels are made."""
    given = given or {}
    names = [name for name, _ in saved]
    if len(set(names)) != len(names):
        raise Stop("--saved: two files have the same name.")
    files = {name: read(path, "--saved", given, prompts=not questions) for name, path in saved}
    source = read(questions, "--questions", {k: v for k, v in given.items() if k != "answer"}, answers=False) if questions else None
    for role in ("prompt", "tag", "system") if source else ():
        if role in given and given[role] not in [one["use"][role] for one in (source, *files.values())]:
            raise Stop("--fields: no file has the field %s in every row." % ascii(given[role]))
    asked = source["found"] if source else {}
    every = list(asked) or sorted({key for one in files.values() for key in one["found"]}, key=in_order)
    shared = [key for key in every if all(key in one["found"] for one in files.values())]
    if not shared:
        raise Stop("no question is in every file. The question IDs must be the same in each of them.")
    tasks, builds = [], {name: [] for name in names}
    for key in shared:
        ones = [asked[key]] if source else [one["found"][key] for one in files.values()]
        if len({one["prompt"].strip() for one in ones}) > 1:
            raise Stop("the question %s does not have the same prompt in every file. Check that an ID means the same question in "
                       "each of them." % ascii(key))
        for one in files.values() if source else ():
            if any(ones[0]["prompt"].strip() not in seen for seen in one["found"][key]["seen"]):
                raise Stop("%s: the question %s has another prompt here than in the file of --questions. Check that an ID means the "
                           "same question in both." % (one["what"], ascii(key)))
        same = {role: ones[0][role] if len({one[role] for one in ones}) == 1 else None for role in ("tag", "system")}
        tasks.append(dict(same, id=key, prompt=ones[0]["prompt"]))
    for name, one in files.items():
        times = {len(one["found"][key]["answers"]) for key in shared}
        if len(times) > 1:
            raise Stop("%s: some questions have more answers than others. Save every question the same number of times." % one["what"])
        # An automatic result is not known, so the second part is None.
        builds[name] = [([(one["found"][key]["answers"][run], False) for key in shared], None) for run in range(times.pop())]
    # "Cut off" is shown only if every file can say it. Otherwise it would tell which file an answer is from.
    ends = [one["cut"] for one in files.values()]
    number = {key: n for n, key in enumerate(shared, 1)}
    cut = {(number[key], text) for one in ends for (key, text), end in one.items() if end and key in number} if all(
        None not in one.values() for one in ends) else set()
    uses = [", ".join("%s=%s" % (role, one["use"][role]) for role in ROLES if one["use"][role]) for one in files.values()]
    notes = ["Fields used%s: %s." % ("" if len(set(uses)) == 1 else " in " + name, use)
             for name, use in (zip(names, uses) if len(set(uses)) > 1 else [("", uses[0])])]
    notes += ["%s: %d answer%s left out, because the field %s is not there." % (
        name, one["failed"], " is" if one["failed"] == 1 else "s are", one["use"]["answer"]) for name, one in files.items() if one["failed"]]
    left = len({key for one in files.values() for key in one["found"]} | set(asked)) - len(shared)
    if left:
        notes.append("%d question%s left out, because not every file has an answer to %s." % (
            left, " is" if left == 1 else "s are", "it" if left == 1 else "them"))
    words = {word.lower(): word for name in names for word in [name, *re.findall(r"[^\W\d_]{4,}", name)]
             if word == name or word.lower() not in COMMON}
    said = "\n".join({text for runs in builds.values() for rows, _ in runs for text, _ in rows})
    told = [word for word in words.values() if re.search(r"(?<!\w)%s(?!\w)" % re.escape(word), said, re.I)]
    if told:
        notes.append("Some answers contain the name %s, so a reader can guess who wrote them." % " or ".join(told))
    return {"suite": Questions(tasks), "builds": builds, "silent": {}, "baseline": names[0], "notes": notes, "cut": cut}
