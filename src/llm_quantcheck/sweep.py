"""The same tasks on many builds, one after another, with one saved record for each and one table.

The records are those of quantcheck text. The table and the cards can be made again from them. The index file is
written by this command and is not a part of any record.
"""
import contextlib
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import sys
import time

from llm_quantcheck import __version__, card, cli, doctor, endpoint, hub, outcome, packs, reasons, repeats, short, signs
from llm_quantcheck.cli import note
from llm_quantcheck.outcome import Stop, shown

SCHEMA = "quantcheck.sweep.v1"
GUIDE = "https://github.com/aditi-p31/quantcheck/blob/main/docs/sweep.md"
INCOMPLETE = 4  # 0, 1 and 2 have the meaning of quantcheck text, and 3 is its code for a failed llama-server
NOTICE = ("This index is written by quantcheck sweep. It is not a part of the records. The seconds, the times, the "
          "timeout, the limits and the targets without a result are in no record, so a check can compare them with the "
          "table but not with a record.")
KEPT = " The earlier record is kept, and a start without --force uses it."
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?")
INDEX, TASKS, LOCK = "index.json", "tasks.jsonl", ".lock"
BASELINE = "baseline.private.json"  # a copy of the stored record of --baseline FILE
UNFINISHED = "unfinished"  # new files of a target stand here until its record is complete
INDEX_KEYS = {"schema", "notice", "tool", "tool_version", "tasks", "options", "targets", "runs", "complete", "files",
              "result_files"}
OPTION_KEYS = {"minimum_passed", "baseline", "baseline_record_sha256", "max_tokens", "max_tokens_field", "seed",
               "strip_thinking", "timeout"}
TARGET_KEYS = {"label", "target", "target_sha256", "state", "reason", "seconds", "record_sha256"}
RUN_KEYS = {"tool_version", "started_utc", "finished_utc", "made", "skipped"}
# An index without "environment" is from before 2026-12-22. Its table has no lines for failed tasks and its cards no first line.
ENVIRONMENT = "environment"  # of the last start in the index, and of each start under runs
# Names in "files" that no sweep wrote. In the table of an index without this list, the row of the baseline does not say that it
# was not compared.
OTHERS = "other_files"
MADE_KEYS = {"started_utc", "tool_version"}  # only for a GGUF target. A server target has both in its .run.json file
TABLES = ("table.csv", "table.jsonl", "table.md")
DIGESTS = ("answers_sha256", "model_sha256", "server_sha256", "template_sha256")
COLUMNS = ("label", "requested_model", "model", "source", "state", "tasks", "passed", "newly_failed", "result", "gates_failed",
           "minimum_passed", "baseline", "baseline_record_sha256", "max_tokens", "failure_codes",
           "failed_tasks_written_to_find", *signs.NAMES, "thinking_removed", "reasoning_fields_left_out", "seconds",
           "server_software", "server_quantization", "server_model_digest", "record_sha256", *DIGESTS, "tasks_sha256",
           "grader_sha256", "reason")
SYSTEM_LIMIT = "minimum_system_passed"  # this key and these columns are there only with --min-system-passed
SYSTEM_COLUMNS = (SYSTEM_LIMIT, "system_passed")
ALLOWED = "max_newly_failed"  # this key is there only if --max-newly-failed is not 0
REPEAT = "repeat"  # in the options the number of repeats, in a target its number. Both are there only above 1 repeat
# A limit can be broken by all repeats together, so each row also has the result of its target.
REPEAT_COLUMNS = (REPEAT, "target_newly_failed", "target_result")
SEED, HEAT = "seed_number", "temperature"  # these keys are there only with --seed and --temperature


def columns(options):
    return COLUMNS + (SYSTEM_COLUMNS if SYSTEM_LIMIT in options else ()) + (REPEAT_COLUMNS if REPEAT in options else ())


def key_of(entry):
    """The name of the files of a target, and of one repeat if there are several: LABEL or LABEL/2. A label has no slash."""
    return entry["label"] if REPEAT not in entry else "%s/%d" % (entry["label"], entry[REPEAT])


def name_of(entry):
    return entry["label"] + (", repeat %d" % entry[REPEAT] if entry.get(REPEAT) else "")


def settings_of(options):
    """The temperature and the seed of the first repeat, from the options in the index."""
    return {"temperature": options.get(HEAT, 0), "seed": options.get(SEED, repeats.SEED) if options["seed"] else None}


# ---------------------------------------------------------------- targets

def parse_target(text):
    """Read [LABEL=]URL MODEL [key-env=NAME] or [LABEL=]FILE.gguf or [LABEL=]hf:OWNER/REPO/FILE.gguf."""
    label, equals, rest = text.partition("=")
    if equals and LABEL.fullmatch(label.strip()):
        label, text = label.strip(), rest.strip()
    else:
        label = None
    if re.match("https?://", text):
        parts = text.split()
        key = parts.pop()[len("key-env="):] if len(parts) == 3 and parts[2].startswith("key-env=") else None
        if len(parts) != 2:
            raise Stop("a server target needs an address and one model name")
        endpoint.read_url(parts[0])
        target = {"kind": "server", "url": parts[0], "model": parts[1], "key_env": key, "shown": " ".join(parts)}
        name = parts[1]
    elif text.startswith("hf:") or text.lower().endswith(".gguf"):
        if text.startswith("hf:"):
            hub.parse_spec(text)
        # A local folder can name a person, so only the file name is kept in the index.
        file = text if text.startswith("hf:") else re.split(r"[/\\]", text)[-1]
        target = {"kind": "file", "path": text, "shown": file}
        name = re.split(r"[/\\]", text)[-1].partition("@")[0][:-len(".gguf")]
    else:
        raise Stop("a target is an address and a model name, a .gguf file or an hf: input")
    target["label"] = label or re.sub("[^A-Za-z0-9._-]+", "-", name).strip("-._")[:80]
    if not LABEL.fullmatch(target["label"]) or RESERVED.fullmatch(target["label"]) or target["label"].endswith("."):
        raise Stop("a target needs a usable label. Write LABEL= in front of it")
    target["sha256"] = hashlib.sha256(json.dumps([target.get(k) for k in ("url", "model", "path")]).encode()).hexdigest()
    return target


def read_targets(args):
    lines = [("--target %d" % number, text) for number, text in enumerate(args.target or [], 1)]
    if args.manifest:
        if not os.path.isfile(args.manifest):
            raise Stop("MANIFEST: file not found. Give a text file with one target on each line, or use --target.")
        try:
            text = card.decode(card.read(args.manifest, "MANIFEST"), "MANIFEST")
        except card.Refused as exc:
            raise Stop("%s. Give a text file with one target on each line, or use --target." % exc) from None
        lines = [("line %d of the manifest" % number, line) for number, line in enumerate(text.splitlines(), 1)] + lines
    targets, seen = [], {}
    for place, line in lines:
        if not line.strip() or line.strip().startswith("#"):
            continue
        try:
            target = parse_target(line.strip())
        except (Stop, endpoint.EndpointError, hub.HubError) as exc:
            raise Stop("%s: %s" % (place, str(exc).replace("--url", "the address"))) from None
        if target["label"].lower() in seen:
            raise Stop("%s has the same label as %s: %s. Write another LABEL= in front of it."
                       % (place, seen[target["label"].lower()], target["label"]))
        seen[target["label"].lower()] = place
        targets.append(target)
    if not targets:
        raise Stop("no targets. Give a manifest file or --target.")
    return targets


# ---------------------------------------------------------------- the folder

class Folder:
    """The folder of a sweep. "known" has the SHA-256 of each file that a sweep wrote here, by its name. A file with another
    digest, a link or a folder at one of these names belongs to somebody else. It is never replaced, deleted or followed.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.baseline = self.path / BASELINE
        self.known = {}

    def record(self, label):
        return self.path / "records" / (label + ".private.json")

    def answers(self, label):
        return self.path / "answers" / (label + ".private.jsonl")

    def card(self, label):
        return self.path / "cards" / (label + ".md")

    def of(self, label):
        answers = str(self.answers(label))
        return [self.record(label), Path(answers), Path(answers + ".run.json"), Path(answers + ".partial"), self.card(label)]

    def files(self):
        """Every file in the folder except the index and the lock, by its name with forward slashes."""
        return sorted(p.relative_to(self.path).as_posix() for p in self.path.rglob("*")
                      if p.is_file() and p.relative_to(self.path).as_posix() not in (INDEX, LOCK))

    def is_ours(self, name):
        return outcome.is_ours(self.path / name, [self.known.get(name)])

    def make_room(self, name):
        """What somebody else put at one of our names gets another name, and nothing of it is lost."""
        path, number = self.path / name, 1
        for folder in Path(name).parents:
            if folder.name and (self.path / folder).is_symlink():
                raise Stop("%s in --out-dir is a link now. Nothing was written there. Move it out of the folder, or give a new "
                           "--out-dir." % folder.as_posix())
        if self.is_ours(name) or not os.path.lexists(path):
            return
        while os.path.lexists("%s.kept-%d" % (path, number)):
            number += 1
        os.rename(path, "%s.kept-%d" % (path, number))
        note("quantcheck sweep: %s in --out-dir is not a file that index.json names. It is kept as %s.kept-%d" % (name, name, number))

    def replace(self, name, data):
        """Write one of our own files."""
        self.make_room(name)
        outcome.replace(self.path / name, data)
        self.known[name] = card.sha256(data)

    def move(self, made, name):
        """Give a new file of an answered target its place."""
        self.make_room(name)
        self.known[name] = card.sha256(made.read_bytes())
        os.replace(made, self.path / name)

    def remove(self, name):
        self.make_room(name)
        if self.is_ours(name):
            (self.path / name).unlink()
        self.known.pop(name, None)

    def read_index(self):
        path = self.path / INDEX
        if path.is_symlink():
            raise Stop("index.json is a link. Give the folder of a sweep, or a new one.")
        raw = card.read(str(path), INDEX)
        data = card.parse(card.decode(raw, INDEX))
        if data.get("schema") != SCHEMA:
            raise Stop("index.json was not written by this version of quantcheck sweep. Give the folder of a sweep, or a new one.")
        records = {"records/%s.private.json" % key_of(e): e["record_sha256"] for e in data["targets"]}
        self.known = {TASKS: data["tasks"]["sha256"], BASELINE: data["options"]["baseline_record_sha256"], **records,
                      **data["files"], INDEX: card.sha256(raw)}
        for name in data.get(OTHERS, ()):
            self.known.pop(name, None)
        return data


def asked_for(root, folder, entry, options, tasks_sha256):
    """The first setting in the index that is not the one the answers were asked with, or None.

    "entry" is a target of the index. The settings are in the .run.json file for a server and in the record for a file.
    """
    target, key = parse_target(entry["target"]), key_of(entry)
    if target["kind"] == "server":
        text = card.decode(card.read(str(folder.answers(key)) + ".run.json", ".run.json"), ".run.json")
        saved = card.parse(text)["requested"]
        pairs = (("address", endpoint.read_url(target["url"])[0], saved["url"]), ("model", target["model"], saved["model"]),
                 ("max_tokens", options["max_tokens"], saved["max_tokens"]),
                 ("seed", options["seed"], saved["seed"] is not None), ("task file", tasks_sha256, saved["tasks_sha256"]),
                 ("strip_thinking", options["strip_thinking"], saved.get("strip_thinking", False)),
                 ("max_tokens_field", options["max_tokens_field"], saved.get("max_tokens_field", "max_tokens")))
        about = card.parse(text)
    else:
        saved = card.parse(card.decode(card.read(str(folder.record(key)), "record"), "record"))["source"]
        if saved["type"] == "imported":
            return "the target is a file, the record is about a server"
        pairs = (("max_tokens", options["max_tokens"], saved["decode"]["max_tokens"]),)
    for name, want, got in pairs:
        if type(want) is not type(got) or want != got:
            return "%s: the index has %s, the answers were asked with %s" % (name, ascii(want), ascii(got))
    if target["kind"] == "server":
        name = "answers/%s.private.jsonl" % key
        if not folder.answers(key).is_file():
            return "%s is missing" % name
        record = card.parse(card.decode(card.read(str(folder.record(key)), "record"), "record"))
        if card.sha256(folder.answers(key).read_bytes()) != record["source"]["answers_sha256"]:
            return "the SHA-256 of %s is not the one in the record" % name
        rows = outcome.saved_rows(folder.answers(key))
        tasks = [row["id"] for row in rows if "no_finish_reason" in row["collected"]]
        got = about.get("answers_without_finish_reason", {"count": 0, "tasks": []})
        for key, want, got in (("thinking_removed", endpoint.thinking_counts(rows) if options["strip_thinking"] else None,
                                about.get("thinking_removed")),
                               ("answers_without_finish_reason", [len(tasks), *tasks],
                                [got["count"], *(row["id"] for row in got["tasks"])])):
            if want != got:
                return "%s in %s.run.json does not fit the answers file" % (key, name)
        # quantcheck endpoint always saves these values. A record of the text screen has no place for them.
        first = settings_of(options)
        seed = repeats.seed_of(first, entry.get(REPEAT))
        for key, want, got in (("answers", len(rows), about["answers"]), ("requested.temperature", first["temperature"], saved["temperature"]),
                               ("requested.seed", seed, saved["seed"]), ("requested.stream", False, saved["stream"]),
                               ("artifact_verified", False, about["artifact_verified"]),
                               ("schema", endpoint.SCHEMA, about["schema"])):
            if type(want) is not type(got) or want != got:
                return "%s in %s.run.json: the file has %s, expected is %s" % (key, name, ascii(got), ascii(want))
    return None


def server_facts(folder, label, source):
    """What the .run.json file of quantcheck endpoint adds: the model name in the replies and the server's own facts.

    The record holds the SHA-256 of the answers file and of the model name, so both are compared with it.
    """
    data = card.parse(card.decode(card.read(str(folder.answers(label)) + ".run.json", ".run.json"), ".run.json"))
    reported = data["reported"]
    model = reported["reply_model"]
    if data["answers_sha256"] != source["answers_sha256"]:
        raise Stop("the .run.json file is about other answers than the record")
    if hashlib.sha256(model.encode("utf-8")).hexdigest() != source["reported_model_sha256"]:
        raise Stop("the model name in the .run.json file is not the one of the record")
    server = {**reported.get("server_only_at_the_end", {}), **reported["server"]}
    return {"model": shown(model), "server_software": shown(" ".join(str(server[k]) for k in ("software", "version")
                                                                      if k in server) or None),
            "server_quantization": shown(server.get("quantization")), "server_model_digest": shown(server.get("model_digest"))}


def first_line(folder, entry, times=None):
    """The line above the card of a target: the model or the file, and the start of the run that gave the answers."""
    target, made = parse_target(entry["target"]), entry
    if target["kind"] == "server":
        saved = card.parse(card.decode(card.read(str(folder.answers(key_of(entry))) + ".run.json", ".run.json"), ".run.json"))
        made = {"started_utc": saved["started_utc"], "tool_version": saved["quantcheck"]}
    return outcome.identity(target["kind"], target["model"] if target["kind"] == "server" else
                            re.split(r"[/\\]", target["path"])[-1], made.get("started_utc"), made.get("tool_version"),
                            entry.get(REPEAT), times)


def card_text(folder, entry, facts, old, times=None):
    return ("" if old else first_line(folder, entry, times) + "\n\n") + card.markdown(facts)


def make_row(root, folder, suite, entry, options, baseline_ready, old=False, copies=True, stable=None):
    """One row of the table from the saved record. Returns (row, failures, facts for the card).

    "copies" is False for the folder of an earlier version, which did not look for answers that were not computed again.
    "stable" has the numbers of the tasks that passed in every repeat of the baseline, or is None if there is one record of it.
    A card can be compared with one record only, so with "stable" it has no baseline.
    """
    label, minimum, baseline = entry["label"], options["minimum_passed"], options["baseline"]
    row, system = dict.fromkeys(columns(options)), options.get(SYSTEM_LIMIT)
    target = parse_target(entry["target"])
    row.update(label=label, requested_model=shown(target["model"] if target["kind"] == "server" else target["shown"]),
               max_tokens=options["max_tokens"], state=entry["state"], reason=entry["reason"], minimum_passed=minimum,
               baseline=baseline,
               seconds=entry["seconds"], tasks_sha256=suite.sha256, gates_failed=[], failure_codes={},
               failed_tasks_written_to_find={})
    row.update({REPEAT: entry[REPEAT]} if REPEAT in entry else {})
    if entry["state"] == "no_answer":
        outcome.with_system_limit(row, system)
        return row, [], None
    record = folder.record(key_of(entry))
    against = None if not baseline or label == baseline else (
        folder.baseline if baseline == outcome.STORED else folder.record(baseline if REPEAT not in entry else baseline + "/1"))
    if against and not baseline_ready:
        row.update(state="not_compared", reason="the baseline %s has no result%s" % (
            baseline, " in every repeat" if REPEAT in entry else ""))
        against = None
    if against and stable is not None and not stable:
        row.update(state="not_compared", reason="no task passed in every repeat of the baseline %s, so there is nothing to compare "
                                                "with" % baseline)
        against = None
    try:
        report, failures = outcome.judge(root, suite, record, minimum, against)
    except Stop as exc:
        if not against:
            raise
        # The counts can still be read without the baseline, but a result would hide the missing comparison.
        report, failures = outcome.judge(root, suite, record, minimum)
        row.update(state="not_compared", reason=str(exc) if old else outcome.explained(exc))
        against = None
    olds = [against] if stable is None else [folder.record("%s/%d" % (baseline, i)) for i in range(1, options[REPEAT] + 1)]
    copied = against and copies and target["kind"] == "server" and any(
        outcome.replayed(folder.answers(key_of(entry)), record, old) == outcome.COPIED for old in olds)
    if copied:
        report, failures = outcome.judge(root, suite, record, minimum)
        row.update(state="not_compared", reason=outcome.COPIED + ". Ask again with a new --out-dir and without the cache or the proxy")
        against = None
    if against and stable is not None:
        repeats.against_every(report, failures, stable)
        against = None
    outcome.allow(report, options.get(ALLOWED, 0))
    data = card.read(str(record), "record")
    saved = card.parse(card.decode(data, "record"))
    source = saved["source"]
    complete = row["state"] == "answered"
    codes, looks = report["failure_counts"], {}
    for found in failures:
        for kind in found["written_to_find"]:
            looks[kind] = looks.get(kind, 0) + 1
    row.update(source=report["source"], tasks=report["tasks"], passed=report["passed"],
               newly_failed=report.get("newly_failed"), result=report["status"] if complete else None,
               gates_failed=report["gates_failed"] if complete else [], failure_codes=dict(sorted(codes.items())),
               failed_tasks_written_to_find=dict(sorted(looks.items())), record_sha256=card.sha256(data),
               baseline_record_sha256=card.sha256(against.read_bytes()) if against else None,
               **outcome.signs_of(suite, record, failures, outcome.without_reason(folder.answers(key_of(entry)))
                                  if target["kind"] == "server" else ()),
               grader_sha256=saved["grader_sha256"], **{key: source.get(key) for key in DIGESTS})
    row.update(server_facts(folder, key_of(entry), source) if source["type"] == "imported" else
               {"model": shown(entry["target"].split("/")[-1])})
    if options["strip_thinking"]:
        removed = outcome.thinking_counts(folder.answers(key_of(entry)))
        row.update(thinking_removed=removed["answers_changed"], reasoning_fields_left_out=removed["reasoning_fields_left_out"])
    outcome.with_system_limit(row, system)
    return row, failures, card.make(root, str(record), suite.path, str(against) if against else None, minimum,
                                    against is not None and not options.get(ALLOWED, 0))


def make_rows(root, folder, suite, index):
    """Rows, failures and cards for every target in the index, from the saved records."""
    options, baseline = index["options"], index["options"]["baseline"]
    base = [e for e in index["targets"] if e["label"] == baseline]
    ready = baseline == outcome.STORED or bool(base) and all(e["state"] != "no_answer" for e in base)
    stable = None
    if REPEAT in options and base and ready:
        failed = {f["number"] for e in base for f in outcome.judge(root, suite, folder.record(key_of(e)))[1]}
        stable = set(range(1, len(suite.tasks) + 1)) - failed
    made = [make_row(root, folder, suite, entry, options, ready, ENVIRONMENT not in index, OTHERS in index, stable)
            for entry in index["targets"]]
    for merged, failures in merged_rows(folder, index, made) if REPEAT in options else ():
        for row, _, _ in made:
            if row["label"] == merged["label"]:
                row.update(target_newly_failed=merged["newly_failed"], target_result=merged["result"])
    return made


def merged_rows(folder, index, made):
    """One (row, failures) for each target. Without repeats these are the rows as they are."""
    if REPEAT not in index["options"]:
        return [(row, failures) for row, failures, _ in made]
    found = {}
    for entry, (row, failures, _) in zip(index["targets"], made):
        texts = outcome.answers_of(folder.record(key_of(entry))) if row["tasks"] else None
        found.setdefault(entry["label"], []).append((row, failures, texts))
    return [repeats.merge(*zip(*parts), index["options"].get(ALLOWED, 0)) for parts in found.values()]


# ---------------------------------------------------------------- the table

def counts(value):
    return " ".join("%s:%s" % pair for pair in value.items())


def cell(value):
    if value is None:
        return ""
    if isinstance(value, dict):
        return counts(value)
    return " ".join(value) if isinstance(value, list) else str(value)


def as_csv(rows, names):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(names)
    writer.writerows([cell(row[name]) for name in names] for row in rows)
    return out.getvalue()


def as_jsonl(rows):
    return "".join(json.dumps(row) + "\n" for row in rows)


def failed_lines(rows, failed, baseline):
    """One line for each target with failed tasks. An own task has its number, because its name can be private."""
    lines = []
    for row, failures in zip(rows, failed):
        if failures:
            new = [f["task"] for f in failures if f["newly_failed"]]
            line = "- %s failed: %s." % (row["label"], ", ".join(
                f["task"] + (" (%d of %d repeats)" % (len(f["failed_in"]), f["of"]) if "failed_in" in f else "") for f in failures))
            compared = baseline and row["label"] != baseline and row["newly_failed"] is not None
            lines.append(line + (" Newly failed: %s." % (", ".join(new) or "none") if compared else ""))
    return ["Failed tasks:", "", *lines, ""] if lines else []


def limits_of(index, suite):
    """All limits of a sweep in words, or "none"."""
    options = index["options"]
    limits = outcome.limits_text(options["minimum_passed"], len(suite.tasks), options["baseline"], options.get(ALLOWED, 0))
    if options.get(SYSTEM_LIMIT) is None:
        return limits
    ours = outcome.system_text(options[SYSTEM_LIMIT], suite.system_tasks)
    return ours if limits == "none" else limits + " and " + ours


def as_markdown(rows, index, suite, targets):
    """"targets" are the merged rows with their failures, see merged_rows()."""
    baseline, limits, system = index["options"]["baseline"], limits_of(index, suite), index["options"].get(SYSTEM_LIMIT)

    def text(value):
        return cell(value).replace("|", "\\|") or "-"

    def result(row):
        alone = OTHERS in index and row["label"] == baseline and row["result"]
        return text(row["result"] or row["state"]) + (" (not compared)" if alone else "")

    times = index["options"].get(REPEAT, 1)
    first = [[row["label"] + (" (baseline)" if row["label"] == baseline else ""), text(row["requested_model"]),
              text(row["model"]),
              *([repeats.count_words(row), str(times)] if times > 1 else
                ["%d of %d" % (row["passed"], row["tasks"]) if row["tasks"] else "-"]), text(row["newly_failed"]),
              result(row), text(row["failure_codes"]), text(row["seconds"])] for row, _ in targets]
    strip = index["options"]["strip_thinking"]
    first_asked = settings_of(index["options"])
    seed = "a fixed seed" if index["options"]["seed"] else "no seed"
    if times > 1 or SEED in index["options"] or HEAT in index["options"]:
        seed = repeats.asked_words(first_asked, times)
    lines = ["### QuantCheck sweep: %d targets, %d tasks%s" % (
        len(targets), len(suite.tasks), ", %d repeats" % times if times > 1 else ""), "",
             "Tasks: %s, SHA-256 `%s`" % (suite.shown(), suite.sha256),
             "Made with QuantCheck %s. Started %s, finished %s (from index.json)." % (
                 index["tool_version"], index["runs"][0]["started_utc"], index["runs"][-1]["finished_utc"]),
             "Asked with: at most %d tokens for one answer, %s, at most %g s for one reply of a server." % (
                 index["options"]["max_tokens"], seed, index["options"]["timeout"])]
    if strip:
        lines.append("A thinking block at the start of an answer was removed before the answer was saved (--strip-thinking).")
    if baseline == outcome.STORED:
        lines.append("Baseline: a stored record, SHA-256 `%s`." % index["options"]["baseline_record_sha256"])
    if times > 1:
        lines.append(repeats.rule(times, baseline, baseline == outcome.STORED))
    lines += ["",
             *card.table(["Label", "Model asked for", "Model as reported",
                          *(["Passed, lowest to highest", "Repeats"] if times > 1 else ["Passed"]), "Newly failed",
                          "Result with these limits: " + limits, "Failed rules", "Seconds"], first), ""]
    lines += failed_lines(*zip(*targets), baseline) if ENVIRONMENT in index else []
    if times > 1:
        lines += ["Tasks whose result changed between the repeats of a target:", "",
                  *("- %s: %s" % (row["label"], repeats.changed_words(row)) for row, _ in targets), ""]
    done = [row for row in rows if row["tasks"]]
    if done:
        lines += ["What the answers show, read by quantcheck sweep from the records and not by the grader. These signs change no "
                  "result." + (" The last column counts for --min-system-passed, which is a limit and not a sign." if system is not None
                               else ""), "", *card.table(
                      ["Label", "Empty", "At the token limit", "Without a finish reason", "Largest group of identical answers",
                       "Repeating", "With format markers", "Thinking block at the start, or only its end",
                       "Failed tasks with a system message"]
                      + (["Thinking block removed"] if strip else [])
                      + (["Passed tasks with a system message"] if system is not None else []),
                      [[name_of(row), *(str(row[name]) for name in signs.NAMES[:-2]),
                        "%d of %d" % (row["failed_system_tasks"], row["system_tasks"]) if row["system_tasks"] else "-"]
                       + ([str(row["thinking_removed"])] if strip else [])
                       + (["%d of %d" % (row["system_passed"], row["system_tasks"])] if system is not None else [])
                       for row in done]), ""]
    facts = [[name_of(row), name, "`%s`" % row[name]] for row in rows
             for name in ("server_software", "server_quantization", "server_model_digest", "record_sha256", *DIGESTS)
             if row[name]]
    lines += [*card.table(["Label", "Fact", "Value"], facts), ""] if facts else []
    lines += ["%s: %s" % (name_of(row), text(row["reason"])) for row in rows if row["reason"]]
    lines += [""] if any(row["reason"] for row in rows) else []
    lines += ["The counts and digests come from the saved records. The limits are options of the sweep and the seconds are "
              "measured by it. Neither is in a record. Names and facts that start with server are what a server reported. "
              "They were not verified.", "Check: quantcheck sweep --check FOLDER. Guide: " + GUIDE]
    return "\n".join(lines) + "\n"


def tables(rows, index, suite, targets):
    return dict(zip(TABLES, (as_csv(rows, columns(index["options"])), as_jsonl(rows), as_markdown(rows, index, suite, targets))))


# ---------------------------------------------------------------- the run

def exit_code(rows):
    if any(row["state"] != "answered" for row in rows):
        return INCOMPLETE
    return int(any(row["gates_failed"] for row in rows))


class Sweep:
    def __init__(self, args, root, installed):
        self.args, self.root, self.installed = args, root, installed
        self.suite = outcome.Suite(root, packs.resolve(args.tasks) if args.tasks else packs.path(args.pack or "smoke"))
        outcome.check_minimum(args.min_passed, self.suite)
        outcome.check_system_minimum(args.min_system_passed, self.suite)
        outcome.check_allowed(args.max_newly_failed, args.baseline, self.suite)
        self.targets = read_targets(args)
        self.again = set()  # labels of targets whose last reply is likely to come back the same
        self.change = {}  # labels of targets that the same command alone cannot help, and how they go on, see reasons.py
        labels = [t["label"] for t in self.targets]
        self.stored = self.copy = None  # the bytes of a stored record as the baseline, and a private file with them
        kinds, given = {t["kind"] for t in self.targets}, outcome.server_options(args)
        for option in given:
            if "file" in kinds and option in ("--strip-thinking", "--no-seed"):
                raise Stop("%s works only for a server, and a target is a GGUF file. Leave it out, or put the GGUF files into a "
                           "sweep of their own." % option)
            if "server" not in kinds and option != "--key-header":
                raise Stop("%s works only for a server, and no target is one. Leave it out." % option)
        outcome.check_settings(args, "file" in kinds, "give its address and model name as the target")
        if args.baseline is not None and args.baseline not in labels:
            if not os.path.isfile(args.baseline):
                raise Stop("--baseline is not the label of a target and not a record file. The labels are: %s. Give one of them, or "
                           "the record.private.json of an earlier run."
                           % ", ".join(labels))
            self.copy = outcome.usable_baseline(root, self.suite, args.baseline, "file" in kinds if len(kinds) == 1 else None)
            self.stored = card.read(self.copy, "--baseline")
        elif args.baseline is not None:
            if len(self.targets) == 1:
                raise Stop("--baseline is the only target, so nothing would be compared with it. Add another target, or give the "
                           "record.private.json of an earlier run as --baseline.")
            self.targets.sort(key=lambda t: t["label"] != args.baseline)  # the baseline first, the others in their order
        if "file" in kinds:
            problem = outcome.needs_llama(root, args.llama_bin)
            if problem:
                raise Stop(problem)
        for target in self.targets:  # sends nothing. A wrong address or a missing key stops here and not after an hour
            if target["kind"] == "server":
                try:
                    server, _, _ = endpoint.connect(root, target["url"], target["key_env"], args.timeout, args.allow_http,
                                                      args.key_header if target["key_env"] else None)
                except endpoint.EndpointError as exc:
                    raise Stop("target %s: %s" % (target["label"], outcome.in_our_words(str(exc), "the target"))) from None
                if server.leaks([target["shown"], target["label"], args.out_dir, args.junit, args.json, args.key_header]):
                    raise Stop("the key is part of a target. Give only the name of its variable, as key-env=NAME.")
            elif not target["path"].startswith("hf:") and not os.path.isfile(target["path"]):
                raise Stop("%s: %s" % (target["label"], reasons.file_problem(root, target["path"])
                                       if os.path.lexists(target["path"]) else
                                       "the GGUF file is not found. Give the path of a file that is there."))
        if args.key_header is not None and not any(t.get("key_env") for t in self.targets):
            raise Stop("--key-header needs a target with key-env=NAME. Write that at the end of a target, or leave the option out.")
        if args.out_dir is None:
            raise Stop("--out-dir is missing. Give a new folder, or the folder of a sweep to continue it.")
        if installed and cli.inside(args.out_dir, root.parent):
            raise Stop("refusing to write inside the installed package. Give an --out-dir outside it.")
        self.folder = Folder(args.out_dir)
        if any(path and (cli.inside(path, self.folder.path) or outcome.is_name_in(path, args.out_dir, ()))
               for path in (args.junit, args.json)):
            raise Stop("--junit and --json must not be in the folder of --out-dir. Give them names in another folder.")
        self.options = {"minimum_passed": args.min_passed, "baseline": outcome.STORED if self.stored else args.baseline,
                        "baseline_record_sha256": card.sha256(self.stored) if self.stored else None,
                        "max_tokens": args.max_tokens, "max_tokens_field": args.max_tokens_field, "seed": not args.no_seed,
                        "strip_thinking": args.strip_thinking, "timeout": args.timeout}
        self.options.update({} if args.min_system_passed is None else {SYSTEM_LIMIT: args.min_system_passed})
        self.options.update({ALLOWED: args.max_newly_failed} if args.max_newly_failed else {})
        self.options.update({REPEAT: args.repeat} if args.repeat > 1 else {})
        self.options.update({} if args.seed is None else {SEED: args.seed})
        self.options.update({} if args.temperature is None else {HEAT: args.temperature})
        # Each target with the number of each repeat, or with None if there is one run of it.
        self.jobs = [(t, i) for t in self.targets for i in (range(1, args.repeat + 1) if args.repeat > 1 else (None,))]
        self.keys = [t["label"] if i is None else "%s/%d" % (t["label"], i) for t, i in self.jobs]  # those of key_of()
        self.result_files = []  # SHA-256 of the --junit and --json files of all starts, so that a new start can replace them
        if os.path.lexists(self.folder.path / INDEX):
            self.look()
        for key in self.keys if self.stored else ():
            if self.folder.record(key).is_file() and os.path.samefile(args.baseline, self.folder.record(key)):
                label = key.split("/")[0]
                raise Stop("--baseline is the file in which this --out-dir keeps the record of the target %s. So %s would be skipped, "
                           "or with --force replace its own baseline. Give a new --out-dir. To compare other targets with %s, give "
                           "this label as --baseline." % (label, label, label))
        outcome.new_files({"--junit": args.junit, "--json": args.json}, root, installed, self.result_files)

    def lock(self):
        """Make the folder if it is not there, and keep a second sweep out of it."""
        self.look()
        path = self.folder.path
        if not path.parent.is_dir():
            raise Stop("--out-dir: the parent folder does not exist. Make it first, or give a folder in one that exists.")
        path.mkdir(mode=0o700, exist_ok=True)
        lock = open(path / LOCK, "a+b")
        if not endpoint.lock(lock.fileno()):
            lock.close()
            raise Stop("another sweep is working in this folder. Wait for its end, or give a new folder.")
        return lock

    def look(self):
        """Read what is in the folder and stop if a sweep did not begin it. Changes nothing.

        The index is the first file that a sweep writes, so a folder with other files and without an index is not from a sweep.
        """
        path = self.folder.path
        self.old, self.runs, self.result_files, self.before = {}, [], [], None
        if not os.path.lexists(path):
            return
        if not path.is_dir():
            raise Stop("--out-dir is not a folder. Give a new name.")
        names = os.listdir(path)
        if INDEX not in names:
            if any(name != LOCK or os.lstat(path / name).st_size or not (path / name).is_file() for name in names):
                raise Stop("--out-dir is not empty and holds no sweep. Give a new folder.")
            return
        try:
            self.read_old(path)
        except (card.Refused, KeyError, TypeError, ValueError, AttributeError):
            raise Stop("index.json in --out-dir is damaged or not from this version of quantcheck sweep. Give a new folder.") \
                from None

    def read_old(self, path):
        """Continue in the folder if it holds a sweep. The settings that change an answer must be the same."""
        for name in (LOCK, INDEX, TASKS, BASELINE, "records", "answers", "cards", UNFINISHED, UNFINISHED + "/records",
                     UNFINISHED + "/answers"):
            file = name in (LOCK, INDEX, TASKS, BASELINE)
            if os.path.lexists(path / name) and ((path / name).is_symlink() or not (
                    (path / name).is_file() if file else (path / name).is_dir())):
                raise Stop("%s in --out-dir is a link or not a %s, so it is not from a sweep. Move it out of the folder, or give a "
                           "new --out-dir." % (name, "file" if file else "folder"))
        index = self.folder.read_index()
        self.suite.preserve_custom(index["tasks"])
        self.result_files, self.before = list(index["result_files"]), index["options"]["baseline_record_sha256"]
        same = {"task file": (index["tasks"]["sha256"], self.suite.sha256)}
        for name, words in (("max_tokens", "--max-tokens"), ("seed", "seed setting"),
                            ("strip_thinking", "--strip-thinking setting"), ("max_tokens_field", "--max-tokens-field")):
            same[words] = index["options"][name], self.options[name]
        was, now = settings_of(index["options"]), settings_of(self.options)
        same.update({"--repeat": (index["options"].get(REPEAT, 1), self.args.repeat), "--seed": (was["seed"], now["seed"]),
                     "--temperature": (was["temperature"], now["temperature"])})
        for name, (old, new) in same.items():
            if old != new:
                raise Stop("--out-dir holds a sweep with another %s. Give a new folder." % name)
        self.old, self.runs = {key_of(e): e for e in index["targets"]}, list(index["runs"])
        for target in self.targets:
            known = next((e for e in index["targets"] if e["label"] == target["label"]), None)
            if known and known["target_sha256"] != target["sha256"] and not self.args.force:
                raise Stop("--out-dir holds another target with the label %s. Give another label or a new folder, or "
                           "use --force to replace it." % target["label"])
        # A start that was stopped at once can have saved the index and not yet the copy of the baseline, or the other way round.
        for name, digests in ((TASKS, [self.suite.sha256]), (BASELINE, [
                self.folder.known.get(BASELINE), index["options"]["baseline_record_sha256"], self.options["baseline_record_sha256"]])):
            if os.path.lexists(path / name):
                if not outcome.is_ours(path / name, digests):
                    raise Stop("%s in --out-dir is not the file that the sweep wrote there. It was not changed. Move it out of the "
                               "folder, or give a new --out-dir." % name)
                self.folder.known[name] = card.sha256((path / name).read_bytes())

    def open(self):
        """Look again, now that no other sweep can work here."""
        self.look()

    def begin(self):
        """The index comes first, so that a folder with any other file of a sweep always has one."""
        self.folder.known[TASKS] = self.suite.sha256
        self.save_index(self.index([self.old[key] for key in self.keys if key in self.old], False))
        for name in ("records", "answers", "cards"):
            (self.folder.path / name).mkdir(mode=0o700, exist_ok=True)
        self.keep_inputs()

    def keep_inputs(self):
        """The task file and the stored baseline. Again at the end, because somebody can have changed them during the run."""
        if not self.folder.is_ours(TASKS):
            self.folder.replace(TASKS, self.suite.data)
        if self.stored:
            self.folder.replace(BASELINE, self.stored)
        else:  # of an earlier start. This one has another baseline or none
            self.folder.remove(BASELINE)

    def index(self, entries, complete):
        self.runs[-1]["finished_utc"] = endpoint.now() if complete else None
        about = {"pack": self.suite.pack, "pack_version": self.suite.version, "sha256": self.suite.sha256,
                 "count": len(self.suite.tasks), "file": TASKS}
        return {"schema": SCHEMA, "notice": NOTICE, "tool": "QuantCheck", "tool_version": __version__, ENVIRONMENT: self.runs[-1][ENVIRONMENT],
                "tasks": about, "options": self.options, "targets": entries, "runs": self.runs, "complete": complete,
                "files": {name: digest for name, digest in self.folder.known.items() if digest and name != INDEX}, OTHERS: [],
                "result_files": self.result_files}

    def save_index(self, index):
        self.folder.replace(INDEX, (json.dumps(index, indent=2) + "\n").encode("ascii"))

    def is_baseline(self, key):
        """True if the saved record of a target and the stored baseline have the same content, whatever the form of the JSON is.

        "key" is that of key_of(), also below.
        """
        with contextlib.suppress(OSError, ValueError, RecursionError):
            return json.loads(self.folder.record(key).read_bytes()) == json.loads(self.stored)
        return False

    def usable(self, target, label):
        """True if the saved record of this target is the one in the index and passes the replay of the text screen."""
        known = self.old.get(label)
        if known is None or not self.folder.record(label).is_file() or known["target_sha256"] != target["sha256"]:
            return False
        found = self.unfit(self.folder, known, replay=True)
        if found:
            note("quantcheck sweep: %s: the saved record is not used (%s). It is made again" % (label, found))
        return not found

    def unfit(self, folder, entry, replay=False):
        """Why the saved files of a target of the index cannot be used, or None."""
        record = folder.record(key_of(entry))
        try:
            if replay:
                outcome.judge(self.root, self.suite, record)
            if not record.is_file() or card.sha256(record.read_bytes()) != entry["record_sha256"]:
                return "it is not the record that index.json names"
            found = asked_for(self.root, folder, entry, self.options, self.suite.sha256)
            if not found and parse_target(entry["target"])["kind"] == "server":
                server_facts(folder, key_of(entry), card.parse(record.read_text(encoding="utf-8"))["source"])
            return found
        except (Stop, card.Refused) as exc:
            return str(exc)
        except (endpoint.EndpointError, hub.HubError, KeyError, TypeError, ValueError, AttributeError):
            return "a file is damaged"

    def copies(self, entries):
        """One private copy of the saved files, for every row, score and card. A target whose files were changed after its
        answers were saved has no result.
        """
        seen = Folder(os.path.join(self.suite.folder, "saved"))
        seen.baseline = self.copy and Path(self.copy)
        for name in ("records", "answers"):
            (seen.path / name).mkdir(parents=True)
        for entry in entries:
            if entry["state"] == "answered":
                for path, copy in list(zip(self.folder.of(key_of(entry)), seen.of(key_of(entry))))[:3]:
                    if path.is_file():
                        copy.parent.mkdir(exist_ok=True)
                        outcome.write(copy, path.read_bytes())
                found = self.unfit(seen, entry)
                if found:
                    entry.update(state="no_answer", record_sha256=None, reason=outcome.plain(
                        "its saved files were changed while the sweep was working (%s)" % found))
        return seen

    def ask(self, target, key, repeat):
        """Make the record of one target. Returns the reason why there is none, or an empty text.

        The files are made in their own folder and replace older ones only when the new record is complete.
        """
        label, new = target["label"], Folder(self.folder.path / UNFINISHED)
        record, answers = new.record(key), new.answers(key)
        for path in (record, answers):
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # quantcheck endpoint continues a .partial file, but not one of a run that was stopped in its last step. That one begins again.
        done = doctor.load(self.root, "text_screen").canonical(endpoint.FINISHED) + b"\n"
        for path in new.of(key):
            if self.args.force or not path.name.endswith(".partial") or path.is_file() and path.read_bytes().endswith(done):
                self.folder.make_room(path.relative_to(self.folder.path).as_posix())
        options = outcome.options_of_repeat(self.args, repeat)
        try:
            if target["kind"] == "server":
                server, _, _ = endpoint.connect(self.root, target["url"], target["key_env"], self.args.timeout,
                                                self.args.allow_http, self.args.key_header if target["key_env"] else None)
                listed = outcome.listed_models(server)
                if not outcome.is_listed(target["model"], listed):
                    raise Stop("the server does not list this model. It reports: %s" % (
                        outcome.names(listed, True) or "no model"), change=reasons.TARGET)
                outcome.server_record(self.root, self.installed, self.suite, target, answers, record, options,
                                      "the target", short=None if self.args.details else "quantcheck sweep")
            else:
                problem = None if target["path"].startswith("hf:") else reasons.file_problem(self.root, target["path"])
                if problem:
                    raise Stop(problem, change=reasons.CAUSE)
                outcome.file_record(self.suite, target["path"], record, options)
        except (Stop, endpoint.EndpointError) as exc:
            said, change = str(exc), exc.change
            if target["kind"] == "file" and getattr(exc, "said", None) is None:
                change = change or reasons.CAUSE  # a download that failed. Its reason can be lasting
            elif getattr(exc, "said", None) == "server_failure" and not target["path"].startswith("hf:"):
                said = reasons.with_look(self.root, target["path"], said)
            if change:
                self.change[label] = change
            elif exc.again is None:
                self.again.add(label)
            # In a table there is no option --url. The rest of the reason names no address.
            return outcome.plain(outcome.in_our_words(said, "the target"))
        for made, place in reversed(list(zip(new.of(key), self.folder.of(key)))):  # the record is the last one
            if made.is_file():
                if repeat:  # each target has its own folder then
                    place.parent.mkdir(mode=0o700, exist_ok=True)
                self.folder.move(made, place.relative_to(self.folder.path).as_posix())
        return ""

    def made_by(self, label):
        """The start and the version of the run that made a kept record of a GGUF file. An older index has only those of
        the whole sweep, so then only the version is known.
        """
        if parse_target(self.old[label]["target"])["kind"] == "server":
            return {}
        first = next((run for run in reversed(self.runs) if label in run["made"]), None)
        known = {"tool_version": first["tool_version"]} if first else {}
        return {**known, **{key: self.old[label][key] for key in MADE_KEYS if key in self.old[label]}}

    def run(self):
        entries, made, skipped = [], [], []
        # The baseline can be a copy of a record that is saved here. If the last start had another baseline, nothing shows that such a
        # target was asked apart from it. Without its entry in the index it is asked now.
        for label in self.keys if self.stored and self.options["baseline_record_sha256"] != self.before else ():
            if label in self.old and self.is_baseline(label):
                del self.old[label]
                note("quantcheck sweep: %s: its saved record is the same as the baseline, so it is asked again" % label)
        about = outcome.environment(self.root, self.args.llama_bin, any(t["kind"] == "file" for t in self.targets))
        self.runs.append({"tool_version": __version__, "started_utc": endpoint.now(), "finished_utc": None, "made": made,
                          "skipped": skipped, ENVIRONMENT: about})
        self.begin()
        times, failed = self.args.repeat, {}  # the first repeat of a target without a result. The later ones are not asked in this start
        # Targets of an earlier start that are not named now stay in the table only if they are given again.
        for number, (target, repeat) in enumerate(self.jobs, 1):
            entry = {"label": target["label"], **({REPEAT: repeat} if repeat else {}), "target": target["shown"],
                     "target_sha256": target["sha256"], "state": "answered",
                     "reason": "", "seconds": None, "record_sha256": None}
            label = key_of(entry)
            words = name_of(entry) + (" of %d" % times if repeat else "")
            place = "%d of %d, %s" % (number, len(self.jobs), words)
            usable = self.usable(target, label)
            if usable and not self.args.force:
                note("quantcheck sweep: %s: skipped, its record exists and passes the replay" % place if self.args.details else
                     "quantcheck sweep: %s has its answers from an earlier start" % place)
                entry.update(seconds=self.old[label]["seconds"], record_sha256=self.old[label]["record_sha256"])
                entry.update(self.made_by(label))
                skipped.append(label)
            else:
                begun, started = time.monotonic(), endpoint.now()
                if target["label"] in failed:
                    reason = "not asked, because repeat %d has no result" % failed[target["label"]]
                else:
                    note("quantcheck sweep: %s: start" % place if self.args.details else
                         "quantcheck sweep: %d of %d, %s%s" % (number, len(self.jobs), "repeat %d of %d, " % (repeat, times) if repeat else "",
                                                               short.asking(target["label"], self.suite)))
                    reason = self.ask(target, label, repeat)
                entry["seconds"] = round(time.monotonic() - begun, 1)
                if not reason:
                    entry["record_sha256"] = self.folder.known["records/%s.private.json" % label]
                    entry.update({"started_utc": started, "tool_version": __version__} if target["kind"] == "file" else {})
                else:
                    failed.setdefault(target["label"], repeat)
                    entry.update(state="no_answer", reason=reason)
                    if usable:
                        entry.update(record_sha256=self.old[label]["record_sha256"], seconds=self.old[label]["seconds"],
                                     reason=reason + KEPT)
                        entry.update(self.made_by(label))
                    note("quantcheck sweep: %s: no result. The sweep goes on" % place)
                made.append(label)
            entries.append(entry)
            later = [self.old[key] for key in self.keys[number:] if key in self.old]
            self.save_index(self.index(entries + later, False))
        return self.finish(entries)

    def finish(self, entries):
        nested = ["%s/%s" % (name, t["label"]) for name in ("records", "answers") for t in self.targets] \
            if REPEAT in self.options else []
        for name in (*nested, "records", "answers", ""):
            with contextlib.suppress(OSError):  # it stays if an unfinished target is in it
                os.rmdir(self.folder.path / UNFINISHED / name)
        self.keep_inputs()
        seen, index = self.copies(entries), self.index(entries, True)
        made = make_rows(self.root, seen, self.suite, index)
        rows = [row for row, _, _ in made]
        self.change.update({row["label"]: True for row in rows if outcome.COPIED in (row["reason"] or "")})
        base = self.yardstick(rows)
        for row in rows:
            if base and row["label"] != self.options["baseline"] and row["state"] == "answered" and row["source"] == "imported" and (
                    row["answers_sha256"] == base["answers_sha256"]):
                note("quantcheck sweep: %s: %s" % (name_of(row), outcome.ONE_ID))
        for entry, row in zip(entries, rows):
            entry.update({"system_passed": row["system_passed"]} if SYSTEM_LIMIT in self.options else {})
        for entry, (row, _, facts) in zip(entries, made):
            if facts is not None:
                if REPEAT in entry:
                    self.folder.card(key_of(entry)).parent.mkdir(mode=0o700, exist_ok=True)
                self.folder.replace("cards/%s.md" % key_of(entry),
                                    card_text(seen, entry, facts, False, self.options.get(REPEAT)).encode("ascii"))
            else:  # of an earlier start. This row has no counts
                self.folder.remove("cards/%s.md" % key_of(entry))
        merged = merged_rows(seen, index, made)
        texts = tables(rows, index, self.suite, merged)
        for name, text in texts.items():
            self.folder.replace(name, text.encode("ascii"))
        # From the files as they are now. After a stop in the middle, "known" can have the digest of an older file.
        index["files"] = {name: card.sha256((self.folder.path / name).read_bytes()) for name in self.folder.files()}
        index[OTHERS] = [name for name in index["files"] if not self.folder.is_ours(name)]
        code, shown_too = exit_code([row for row, _ in merged]), merged
        if self.args.include_answers:
            shown_too = merged_rows(seen, index, [
                (row, outcome.with_answers(self.suite, seen.record(key_of(entry)), failures) if failures else failures, facts)
                for entry, (row, failures, facts) in zip(entries, made)])
        targets = [dict(row, failures=failures) for row, failures in shown_too]
        results = outcome.results(self.args, "sweep", self.suite, self.args.min_passed, self.options["baseline"], targets,
                                  code, (index["runs"][0]["started_utc"], index["runs"][-1]["finished_utc"]))
        self.result_files.extend({card.sha256(data) for data in results.values()} - set(self.result_files))
        self.save_index(index)
        outcome.write_results(results, self.result_files)
        slow = [row["label"] for entry, (row, failures, _) in zip(entries, made) if failures and outcome.no_text(
            failures, () if row["source"] != "imported" else outcome.without_reason(seen.answers(key_of(entry))))]
        slow = list(dict.fromkeys(slow))  # a target once, also if several repeats are like this
        rows, failed = [row for row, _ in merged], [failures for _, failures in merged]
        if self.args.details:
            self.print_details(texts["table.md"], rows, slow)
            print("\n".join([*self.report_line(), self.closing(rows, code)]))
        else:
            note("")
            print("\n".join([*short.sweep_lines(self.suite, rows, failed, self.options, short.settings_lines(self.args, self.args.repeat)),
                             *short.sweep_notes(self.suite, rows, slow, self.args), *self.last_lines(rows)]))
        return code

    def print_details(self, table, rows, slow):
        """Everything that was measured: table.md, and what the signs can mean."""
        print(table, end="")
        print("\nFolder: %s" % self.folder.path)
        if self.args.temperature:
            print(repeats.not_calibrated(repeats.asked(self.args)) + ".")
        elif self.suite.pack and not self.suite.about["default_min_passed"]:  # the same rule as in quick
            print("\n".join(self.suite.about["evidence"]))
        if slow:
            print("Note: some answers of %s %s" % (", ".join(slow), outcome.no_text_hint(self.args.max_tokens)))
        thinks = [row["label"] for row in rows if row["answers_with_thinking"]]
        if thinks:
            print("Note: some answers of %s have a thinking block at the start, or a </think> without its start. Try %sa larger "
                  "--max-tokens with a new --out-dir." % (
                ", ".join(thinks), "" if self.args.strip_thinking else "--strip-thinking (only for servers) and "))
        dropped = [row["label"] for row in rows if outcome.all_system_failed(row)]
        if dropped and self.args.min_system_passed is None:
            print("Note: every task with a system message failed for %s%s. To make this fail the sweep, give the same command with "
                  "--min-system-passed 1, %s." % (", ".join(dropped), " in at least one repeat" if REPEAT in self.options else "",
                                                   outcome.OURS))

    def incomplete(self, rows):
        """Which targets have no full result and how to go on, or an empty text."""
        bad = [row["label"] for row in rows if row["state"] != "answered"]
        words = ""
        if bad:
            words = "the sweep is incomplete. No full result for: %s. " % ", ".join(bad)
            base = next((row for row in rows if row["label"] == self.options["baseline"]), None)
            alone = [row["label"] for row in rows if row["state"] == "not_compared"]
            # If the baseline has a record, the text screen refused the comparison with it.
            unlike = [] if base and base["state"] == "no_answer" else [label for label in alone if label not in self.change]
            waits = alone if base and base["label"] in self.change else []  # they need another start of the baseline
            how = self.change.get(base["label"]) if waits else None
            stuck = [label for label in bad if self.change.get(label) is True or (label in waits and how is True)]
            wrong = [label for label in bad if self.change.get(label) == reasons.TARGET]
            cause = [label for label in bad if self.change.get(label) == reasons.CAUSE]
            waits = [label for label in waits if label not in stuck]
            if stuck:
                words += ("The same command again does not help for %s. Follow the reason above, with a new --out-dir. "
                          % ", ".join(stuck))
            if wrong:
                words += ("The same command again does not help for %s. Correct the target as the reason above says, and give it "
                          "another LABEL= or a new --out-dir. " % ", ".join(wrong))
            if cause:
                words += ("For %s, first remove the cause that the reason above names. Then the same command goes on. "
                          % ", ".join(cause))
            if waits:
                words += "%s can be compared once the baseline has a result. " % ", ".join(waits)
            if unlike:
                words += "The same command again does not help for %s. Use another --baseline. " % ", ".join(unlike)
            told = len(stuck) + len(wrong) + len(cause) + len(waits) + len(unlike)
            if told < len(bad):
                words += "Run the same command again to go on%s. " % (" with the others" if told else "")
            back = [label for label in bad if label in self.again] if repeats.given(self.args) else ()
            if back and told < len(bad):
                words += "The same reply can come back%s. " % (" for " + ", ".join(back) if len(back) < len(bad) - told else "")
        return words

    def last_lines(self, rows):
        """The end of the short screen: where the answers are, and the result of the whole sweep."""
        flagged, words = sum(bool(row["gates_failed"]) for row in rows), self.incomplete(rows)
        words = words[:1].upper() + words[1:]
        if flagged:
            words += "%d of %s flagged. Read the failed answers before you reject one." % (flagged, short.models(len(rows)))
        elif self.args.min_passed is None and self.args.baseline is None and self.args.min_system_passed is None:
            default = self.suite.pack and self.suite.about["default_min_passed"] and not self.args.temperature
            words += "No limit was given. " + (
                "Add --min-passed %d to the same command to flag broken builds." % self.suite.about["default_min_passed"] if default
                else "Add --min-passed N or --baseline LABEL to the same command to get a result.")
        elif not words:
            words = "No model is flagged." + (" " + short.NOT_SHOWN["smoke"] if self.suite.pack == "smoke" else "")
        # The table shows already which row is the baseline.
        more = [text for text in self.not_compared(rows) if not text.startswith("The baseline ")]
        place = "All answers: %s" % shlex.quote((self.folder.path / "records").as_posix()) if any(
            row["tasks"] for row in rows) else "Folder: %s" % self.folder.path
        return [place, *self.report_line(), *short.wrapped(" ".join([words.strip(), *more]))]

    def report_line(self):
        """The line about quantcheck report. A sweep without a new option prints what it always printed."""
        if not repeats.given(self.args):
            return []
        return ["One page about this sweep: quantcheck report %s" % shlex.quote(Path(self.folder.path).as_posix())]

    def closing(self, rows, code):
        flagged = [row["label"] for row in rows if row["gates_failed"]]
        words = "Exit %d: %s" % (code, self.incomplete(rows))
        if flagged:
            words += "Flagged with the limits of this sweep: %s." % ", ".join(flagged)
            ours = [row["label"] for row in rows if outcome.SYSTEM_GATE in row["gates_failed"]]
            if ours:
                words += " Below --min-system-passed, %s: %s." % (outcome.OURS, ", ".join(ours))
        elif self.args.min_passed is None and self.args.baseline is None and self.args.min_system_passed is None:
            words += "No limits were given, so there are counts and no result."
        elif all(row["state"] == "answered" for row in rows):
            words += "every target %sis within the limits of this sweep." % (
                "" if self.options["baseline"] in (None, outcome.STORED) else "that was compared ")
        return " ".join([words.strip(), *self.not_compared(rows)])

    def yardstick(self, rows):
        """The row of the baseline, or the digests in the stored record. None if there is no baseline with answers."""
        if self.stored:
            return {"answers_sha256": None, "model_sha256": None, **card.parse(card.decode(self.stored, "--baseline"))["source"]}
        return next((row for row in rows if row["label"] == self.options["baseline"] and row["state"] == "answered"), None)

    def not_compared(self, rows):
        """What a reader must know about the comparison: a baseline that is a target is only the yardstick."""
        base = self.yardstick(rows)
        if base is None:
            return []

        def asked(label):
            target = next(t for t in self.targets if t["label"] == label)
            return (endpoint.read_url(target["url"])[0], target["model"]) if target["kind"] == "server" else os.path.realpath(
                target["path"])
        same = [row["label"] for row in rows if row is not base and row["state"] == "answered" and (
            not self.stored and asked(row["label"]) == asked(base["label"])
            or row["model_sha256"] and row["model_sha256"] == base["model_sha256"])]
        return ([] if self.stored else ["The baseline %s itself was not compared." % base["label"]]) + ([
            "The same model as the baseline: %s. This shows only whether a second run gives the same answers." % ", ".join(same)]
            if same else [])


# ---------------------------------------------------------------- the check of a folder

def table_difference(name, got, want):
    """The first difference of one table, or None. "want" is made from the records."""
    if got == want:
        return None
    if name == "table.md":
        for number, (old, new) in enumerate(zip(got.split("\n"), want.split("\n")), 1):
            if old != new:
                was, now = card.cells(old), card.cells(new)
                at = next((i for i, pair in enumerate(zip(was, now)) if pair[0] != pair[1]), None)
                if at is None or len(was) != len(now):
                    return "table.md, line %d: the file has %s, expected is %s" % (number, ascii(old), ascii(new))
                return "table.md, line %d (%s): the file has %s, expected is %s" % (number, now[0], ascii(was[at]),
                                                                                  ascii(now[at]))
    elif name == "table.csv":
        rows, expected = list(csv.reader(io.StringIO(got))), list(csv.reader(io.StringIO(want)))
        for old, new in zip(rows, expected):
            for column, a, b in zip(expected[0], old, new):
                if a != b:
                    row = new[0] + (", repeat " + new[expected[0].index(REPEAT)] if REPEAT in expected[0] else "")
                    return "table.csv, row %s, column %s: the file has %s, expected is %s" % (row, column, ascii(a), ascii(b))
    else:
        for old, new in zip(got.splitlines(), want.splitlines()):
            if old != new:
                row = json.loads(new)
                try:
                    found = card.json_difference(card.parse(old), row)
                except card.Refused as exc:
                    found = str(exc)
                found = (found or "the line is written in another way").replace("the block", "the file")
                return "table.jsonl, row %s: %s" % (name_of(row), found)
    return "%s: the number of lines or the line ends differ" % name


def keys_difference(name, value, expected, optional=frozenset()):
    """The first key that is missing in a part of the index or that does not belong there, or None."""
    odd = sorted((set(value) ^ expected) - optional)
    return "%s: the key %s is %s" % (name, ascii(odd[0]), "missing" if odd[0] in expected else "not expected") if odd else None


def index_difference(root, folder, index, suite):
    """The first thing in the index that cannot be right, or None. What the table shows is compared with the table."""
    ours = SYSTEM_LIMIT in index["options"]
    options, target = (OPTION_KEYS | {SYSTEM_LIMIT}, TARGET_KEYS | {"system_passed"}) if ours else (OPTION_KEYS, TARGET_KEYS)
    parts = [("index.json", index, INDEX_KEYS, {ENVIRONMENT, OTHERS}),
             ("options", index["options"], options, {ALLOWED, REPEAT, SEED, HEAT})]
    target = target | ({REPEAT} if REPEAT in index["options"] else set())
    parts += [("targets[%d]" % i, entry, target, MADE_KEYS) for i, entry in enumerate(index["targets"])]
    parts += [("runs[%d]" % i, run, RUN_KEYS, {ENVIRONMENT}) for i, run in enumerate(index["runs"])]
    for part in parts:
        found = keys_difference(*part)
        if found:
            return found
    limit = index["options"].get(SYSTEM_LIMIT)
    if ours and (type(limit) is not int or not 1 <= limit <= suite.system_tasks):
        return "%s: the index has %s, expected is a number from 1 to %d, the tasks with a system message" % (
            SYSTEM_LIMIT, ascii(limit), suite.system_tasks)
    allowed = index["options"].get(ALLOWED)
    if ALLOWED in index["options"] and (type(allowed) is not int or not 0 < allowed < len(suite.tasks)
                                        or index["options"]["baseline"] is None):
        return "%s: the index has %s, expected is a number from 1 to %d, and a baseline" % (
            ALLOWED, ascii(allowed), len(suite.tasks) - 1)
    if not set(index.get(OTHERS, ())) <= set(index["files"]):
        return "%s: it has a name that is not in files" % OTHERS
    found = settings_difference(index)
    if found:
        return found
    if index.get(ENVIRONMENT) != index["runs"][-1].get(ENVIRONMENT):
        return "environment: it is not the one of the last start"
    path, want = folder.path / BASELINE, index["options"]["baseline_record_sha256"]
    if want != (card.sha256(path.read_bytes()) if path.is_file() else None) or (want is None) is (
            index["options"]["baseline"] == outcome.STORED):
        return "baseline_record_sha256: it does not fit %s" % BASELINE
    last, made = index["runs"][-1], {label for run in index["runs"] for label in run["made"]}
    for name, got, want in (("notice", index["notice"], NOTICE), ("tool", index["tool"], "QuantCheck"),
                            ("tool_version of the last start", last["tool_version"], index["tool_version"])):
        if got != want:
            return "%s: the index has %s, expected is %s" % (name, ascii(got), ascii(want))
    if sorted(last["made"] + last["skipped"]) != sorted(key_of(entry) for entry in index["targets"]):
        return "runs: the last start does not name the targets of the index"
    for label in last["skipped"]:
        if label not in made:
            return "runs: %s was skipped, but no start made it" % label
    for entry in index["targets"]:
        place = "target of %s: " % name_of(entry)
        try:
            target = parse_target(entry["target"])
        except (Stop, endpoint.EndpointError, hub.HubError):
            return place + "this is not a target"
        # The folders of a local file are not in the index, so its digest cannot be made again.
        if (target["kind"] == "server" or target["path"].startswith("hf:")) and target["sha256"] != entry["target_sha256"]:
            return place + "it does not have the SHA-256 in target_sha256"
        if entry["state"] != "no_answer":
            found = asked_for(root, folder, entry, index["options"], suite.sha256)
            if found:
                return place + found
    return None


def settings_difference(index):
    """The first thing that is wrong with the keys of --repeat, --seed and --temperature, or None."""
    options = index["options"]
    times, seed, heat = options.get(REPEAT), options.get(SEED), options.get(HEAT)
    if REPEAT in options and (type(times) is not int or not 2 <= times <= outcome.MOST_REPEATS):
        return "repeat: the index has %s, expected is a number from 2 to %d" % (ascii(times), outcome.MOST_REPEATS)
    if SEED in options and (type(seed) is not int or not 0 <= seed <= endpoint.MAX_SEED or not options["seed"]):
        return "seed_number: the index has %s, expected is a number from 0 to %d, and seed true" % (ascii(seed), endpoint.MAX_SEED)
    if HEAT in options and (type(heat) not in (int, float) or not 0 <= heat <= endpoint.MAX_TEMPERATURE):
        return "temperature: the index has %s, expected is a number from 0 to %d" % (ascii(heat), endpoint.MAX_TEMPERATURE)
    if times:
        labels = list(dict.fromkeys(entry["label"] for entry in index["targets"]))
        if [(e["label"], e[REPEAT]) for e in index["targets"]] != [(x, i) for x in labels for i in range(1, times + 1)]:
            return "targets: not every target has its repeats from 1 to %d in this order" % times
    return None


def other_pack(suite, about):
    """True if the index names a pack that this quantcheck does not have in that version, so its name cannot be compared."""
    name, version = about.get("pack"), about.get("pack_version")
    if suite.pack or type(name) is not str or not LABEL.fullmatch(name) or type(version) is not int or version < 1:
        return False
    return packs.about()["packs"].get(name, {}).get("version") != version


def kinds_of(folder):
    """failed_tasks_written_to_find of each row in table.jsonl. Only the pack that made the sweep could give it again."""
    text = card.decode(card.read(str(folder.path / "table.jsonl"), "table.jsonl"), "table.jsonl")
    return {key_of(row): row["failed_tasks_written_to_find"] for row in map(card.parse, text.splitlines())}


def check_folder(root, path):
    """The first difference between a sweep folder and its saved records, or None, and what was compared, in many words and in few."""
    folder = Folder(path)
    index = folder.read_index()
    maker = "" if index["tool_version"] == __version__ else (
        ". The sweep was made with quantcheck %s and this is %s, so try that version too" % (
            ascii(index["tool_version"]), __version__))
    found, equal = compare_folder(root, folder, index)
    return found and found + maker, equal


def compare_folder(root, folder, index):
    if index["complete"] is not True:
        raise Stop("this sweep has not finished. Run it again to continue it")
    for entry in index["targets"]:
        if not LABEL.fullmatch(entry["label"]):
            raise Stop("index.json has a label that cannot be used. Check a complete copy of the folder that nobody changed")
        if REPEAT in entry and (type(entry[REPEAT]) is not int or not 1 <= entry[REPEAT] <= outcome.MOST_REPEATS):
            raise Stop("index.json has a repeat that cannot be used. Check a complete copy of the folder that nobody changed")
    head = card.decode(card.read(str(folder.path / "table.csv"), "table.csv"), "table.csv").split("\n")[0]
    if (REPEAT in head.split(",")) != (REPEAT in index["options"]):
        there = REPEAT in index["options"]
        return "index.json, options: repeat is %s, but table.csv has %s column for it" % (
            ("there", "no") if there else ("missing", "a")), None
    if head == ",".join(COLUMNS + (() if SYSTEM_LIMIT in index["options"] else SYSTEM_COLUMNS)
                        + (REPEAT_COLUMNS if REPEAT in index["options"] else ())):
        return "index.json, options: %s is %s, but table.csv has %s columns for it" % (
            (SYSTEM_LIMIT,) + (("there", "no") if SYSTEM_LIMIT in index["options"] else ("missing", "the"))), None
    if head != ",".join(columns(index["options"])):
        same = index["tool_version"] == __version__
        raise Stop("table.csv does not have the columns that this version of quantcheck writes, so nothing was compared. The "
                   "sweep was made with quantcheck %s and this is %s%s. Check the folder with the version that made it, or make "
                   "the sweep again in a new --out-dir" % (ascii(index["tool_version"]), __version__,
                                                           ", so an earlier copy with the same version number made it, or "
                                                           "table.csv was changed" if same else ""))
    if not (folder.path / TASKS).is_file():
        raise Stop("tasks.jsonl is missing. Check a complete copy of the folder.")
    suite = outcome.Suite(root, folder.path / TASKS)
    suite.preserve_custom(index["tasks"])
    unknown = other_pack(suite, index["tasks"])
    if unknown:
        suite.pack, suite.about = index["tasks"]["pack"], {"version": index["tasks"]["pack_version"], "tasks": {}}
    about = {"pack": suite.pack, "pack_version": suite.version, "sha256": suite.sha256,
             "count": len(suite.tasks), "file": TASKS}
    found = card.json_difference(index["tasks"], about, "tasks")
    if found:
        return "index.json, " + found, None
    try:
        found = index_difference(root, folder, index, suite)
        if found:
            return "index.json, " + found, None
        made = make_rows(root, folder, suite, index)
    except (Stop, card.Refused) as exc:
        version = "" if index["tool_version"] == __version__ else (
            ". The sweep was made with quantcheck %s and this is %s" % (index["tool_version"], __version__))
        raise card.Refused((outcome.explained(exc).rstrip(".") if isinstance(exc, Stop) else str(exc)) + version) from None
    rows = [row for row, _, _ in made]
    if unknown:
        kinds = kinds_of(folder)
        for row in rows:
            row["failed_tasks_written_to_find"] = kinds[key_of(row)]

    def text(name):
        return card.decode(card.read(str(folder.path / name), name), name)

    for name, want in tables(rows, index, suite, merged_rows(folder, index, made)).items():
        found = table_difference(name, text(name), want)
        if found:
            return found, None
    for entry, (row, _, facts) in zip(index["targets"], made):
        name = "cards/%s.md" % key_of(entry)
        if facts is not None and text(name) != card_text(folder, entry, facts, ENVIRONMENT not in index,
                                                         index["options"].get(REPEAT)):
            return "%s: %s" % (name, card.markdown_difference(text(name), facts)
                               or "the text outside the card is not the one that this command writes"), None
    for entry in index["targets"]:
        record = folder.record(key_of(entry))
        if entry["record_sha256"] != (card.sha256(record.read_bytes()) if record.is_file() and (
                entry["state"] != "no_answer" or entry["record_sha256"]) else None):
            return "index.json, record_sha256 of %s: it is not the one of the record" % name_of(entry), None
        if SYSTEM_LIMIT in index["options"]:
            want = next(row["system_passed"] for row in rows if name_of(row) == name_of(entry))
            if type(want) is not type(entry["system_passed"]) or want != entry["system_passed"]:
                return "index.json, system_passed of %s: the index has %s, expected is %s" % (
                    name_of(entry), ascii(entry["system_passed"]), ascii(want)), None
    present = {name: card.sha256((folder.path / name).read_bytes()) for name in folder.files()}
    for name in sorted({*present, *index["files"]}):
        if name not in present:
            return "%s: the file is missing" % name, None
        if name not in index["files"]:
            return "%s: the file is not in index.json" % name, None
        if present[name] != index["files"][name]:
            return "index.json, SHA-256 of %s: the index has %s, the file has %s" % (
                name, ascii(index["files"][name]), present[name]), None
    answers, baseline = sum(row["tasks"] is not None for row in rows), index["options"]["baseline"]
    unknown = (" The pack name, its version and the column failed_tasks_written_to_find could not be compared, because this "
               "quantcheck does not have this version of the pack.") if unknown else ""
    cards = sum(facts is not None for _, _, facts in made)
    pairs = "none, there is no baseline" if baseline is None else "%d of %d" % (
        sum(row["newly_failed"] is not None for row in rows), sum(row["label"] != baseline for row in rows))
    few = ["OK, the table and %s fit the saved answers." % ("1 card" if cards == 1 else "%d cards" % cards) + unknown,
           "Add --details to see what was compared and what cannot be."]
    return None, ("equal: the table in 3 forms and %d cards were made again from %d records, and %d files have the SHA-256 "
                  "in index.json. Records saved: %d. %s with an answer: %d of %d. Comparisons made: %s. The limits, the times, "
                  "the seconds, the timeout and the targets without a result are only in index.json and the table. Earlier starts "
                  "are only in index.json."
                  % (cards, answers, len(present), sum(entry["record_sha256"] is not None for entry in index["targets"]),
                     "Repeats of %d targets" % len({row["label"] for row in rows}) if REPEAT in index["options"] else "Targets",
                     answers, len(rows), pairs)
                  + unknown, "\n".join(few))


# ---------------------------------------------------------------- command line

def build_parser():
    parser = outcome.Parser(
        prog="quantcheck sweep", allow_abbrev=False,
        description="Ask many builds the same tasks, one build after another. Writes one record and one card for each "
                    "build, one table as CSV, JSONL and Markdown, and an index.",
        epilog="One target per line: [LABEL=]URL MODEL [key-env=NAME], [LABEL=]FILE.gguf or [LABEL=]hf:OWNER/REPO/FILE.gguf. "
               "Lines that start with # are left out. The same command again skips the targets that have a good record and "
               "replaces its own --junit and --json files. "
               "Exit codes: 0 every target has a result and none is flagged, 1 at least one is flagged, 2 nothing was "
               "run because an option or a file cannot be used, 4 the sweep is incomplete because a target has no full "
               "result. With --check: 0 equal, 1 a difference, 2 the folder cannot be used. Guide: " + GUIDE)
    parser.add_argument("manifest", nargs="?", metavar="MANIFEST", help="text file with one target per line")
    parser.add_argument("--target", action="append", metavar="TARGET", help="one target, written like a line. Can be repeated")
    parser.add_argument("--out-dir", metavar="DIR", help="new folder, or the folder of a sweep to continue it")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--pack", metavar="NAME", help="bundled task pack (default smoke). See quantcheck packs")
    group.add_argument("--tasks", metavar="FILE", help="your own task file in place of a pack")
    parser.add_argument("--min-passed", type=endpoint.positive(int), metavar="N",
                        help="a target below this count is flagged (default: no limit)")
    parser.add_argument("--baseline", metavar="LABEL|RECORD",
                        help="a target, which then runs first, or the record.private.json of an earlier run. A target is "
                             "flagged if it fails a task that passed there")
    parser.add_argument("--details", action="store_true",
                        help="print the whole table.md with all rule names, signs and SHA-256 values. With --check: print "
                             "what was compared")
    parser.add_argument("--force", action="store_true",
                        help="ask all targets again. An older record is replaced when the new one is complete")
    parser.add_argument("--check", metavar="FOLDER",
                        help="make the table and the cards again from the records and name the first difference")
    outcome.add_options(parser)
    return parser


def main(argv, root, installed):
    parser = build_parser()
    args = parser.parse_args(argv)
    if root is None:
        return cli.fail("the bundled scripts are missing. Reinstall the package.")
    lock = None
    try:
        if args.check is not None:
            given = {name for name, value in vars(args)["given"].items() if value is not None}
            if given != {"check"} or args.target or args.force:
                parser.error("--check takes no other options")
            if not os.path.isfile(os.path.join(args.check, INDEX)):
                raise Stop("--check: this is not the folder of a sweep, because there is no index.json in it. Give the --out-dir of "
                           "a sweep.")
            try:
                found, equal = check_folder(root, args.check)
            except card.Refused as exc:
                raise Stop("--check: a file of this folder cannot be used: %s. Check a complete copy of the folder that nobody changed."
                           % str(exc).replace("BLOCK_FILE", "a file in cards")) from None
            print("difference in " + found if found else equal[0 if args.details else 1])
            return int(found is not None)
        sweep = Sweep(args, root, installed)
        lock = sweep.lock()
        sweep.open()
        return sweep.run()
    except (Stop, packs.PackError, endpoint.EndpointError, card.Refused) as exc:
        note("quantcheck sweep: %s" % exc)
    except OSError as exc:
        note("quantcheck sweep: " + outcome.cannot_write(exc))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):  # exit 1 has a meaning, so never end with it here
        note("quantcheck sweep: a file in the folder does not have the expected form. Give a complete folder that nobody "
             "changed, or a new --out-dir.")
    except KeyboardInterrupt:
        note("quantcheck sweep: stopped. Run the same command again to continue.")
        return 130
    finally:
        if lock is not None:
            lock.close()
    return 2
