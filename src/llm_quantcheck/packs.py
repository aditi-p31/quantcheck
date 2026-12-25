"""The task files that come with the package, and the name builtin:NAME for them."""
import argparse
import hashlib
import json
import os
import sys

from llm_quantcheck.cli import PACKAGE, fail

FOLDER = PACKAGE / "task_packs"
PREFIX = "builtin:"
GUIDE = "https://github.com/aditi-p31/quantcheck/blob/main/docs/packs.md"
PURPOSE = {"smoke": "easy questions: does the model work at all?",
           "format": "strict questions: does it keep to a form, such as JSON?",
           "translation": "checks for changed names, numbers and terms"}
RECORDS = "A record belongs to one SHA-256 of a pack. Records of two versions of a pack cannot be compared."


class PackError(Exception):
    """A one-line reason why a pack name cannot be used."""


def about():
    """packs.json: the failure kinds, and for each pack what every task was written to find."""
    return json.loads((FOLDER / "packs.json").read_text(encoding="utf-8"))


def path(name):
    known = about()["packs"]
    if name not in known:
        # The name is not repeated, because people paste a key into the wrong option.
        names = list(known)
        raise PackError("unknown pack. The packs are %s and %s. Give one of these names, with --pack in quick and sweep or as "
                        "--tasks builtin:NAME." % (", ".join(names[:-1]), names[-1]))
    return FOLDER / (name + ".jsonl")


def sha256(name):
    return hashlib.sha256(path(name).read_bytes()).hexdigest()


def find(digest):
    """The name of the pack with this SHA-256, or None. So a copy of a pack is known too."""
    return next((name for name in about()["packs"] if sha256(name) == digest), None)


def resolve(value):
    """The path for a task file option. Only builtin:NAME is a pack, so a file named like a pack stays a file."""
    if not value.startswith(PREFIX):
        return value
    if os.path.lexists(value):
        raise PackError("there is also a file named %s. For that file write ./%s." % (ascii(value), ascii(value)[1:-1]))
    return str(path(value[len(PREFIX):]))


def resolve_args(args):
    """Replace every --tasks builtin:NAME by the path of the bundled file."""
    found = list(args)
    for i, arg in enumerate(args):
        if arg.startswith("--tasks="):
            found[i] = "--tasks=" + resolve(arg[len("--tasks="):])
        elif i and args[i - 1] == "--tasks":
            found[i] = resolve(arg)
    return found


def listing():
    known, lines = about(), []
    for name, pack in known["packs"].items():
        kinds = dict.fromkeys(kind for kinds in pack["tasks"].values() for kind in kinds)
        lines += ["%s: %s" % (name, pack["title"]), "  version   %d" % pack["version"],
                  "  tasks     %d" % len(pack["tasks"]), "  sha256    " + sha256(name),
                  "  limit     " + ("%d of %d in quantcheck quick, unless you give another" % (
                      pack["default_min_passed"], len(pack["tasks"])) if pack["default_min_passed"] else "none by default"),
                  "  use       --tasks %s%s" % (PREFIX, name), "  written to find"]
        lines += ["    %-20s %s" % (kind, known["kinds"][kind]) for kind in kinds]
        lines += ["  does not show %s." % pack["does_not_show"], "  real runs"]
        lines += ["    " + line for line in pack["evidence"]] + [""]
    return lines + [RECORDS, "Guide: " + GUIDE]


def short_listing():
    known = about()["packs"]
    lines = ["%-8s %d %s" % (name, len(pack["tasks"]), PURPOSE[name]) for name, pack in known.items()]
    return lines + ["", "Read the questions: quantcheck packs show smoke", "Limits and real runs: quantcheck packs --details"]


def questions(name):
    """Every question of a pack, and the file that also has the rules."""
    from llm_quantcheck import short  # it imports this module

    def display(text):
        return short.quoted(name, text)[1:-1] if name == "translation" else short.plain(text)

    lines = []
    for number, row in enumerate(path(name).read_text(encoding="utf-8").splitlines(), 1):
        task = json.loads(row)
        prefix = "%2d. " % number
        if name == "translation":
            prefix += "[%s] " % task["id"]
        if task.get("system"):
            lines.append(prefix + "System: " + display(task["system"]))
            prefix = "    "
        lines.append(prefix + display(task["prompt"]))
    return lines + ["", "The same questions with the rules for the answers: %s" % path(name)]


def is_translation_subset(data):
    """Only an unedited selection in export order qualifies for multilingual display."""
    original = path("translation").read_bytes()
    if not data or len(data) >= len(original):
        return False
    chosen = set(data.splitlines(keepends=True))
    return data == b"".join(line for line in original.splitlines(keepends=True) if line in chosen)


def export_tasks(name, output, tag=None, ids=None):
    """Keep the exact bytes, order and rules. Never overwrite a user's existing cases."""
    data = path(name).read_bytes()
    lines = data.splitlines(keepends=True)
    if ids or tag is not None:
        selected = set(ids or ())
        if ids and len(ids) != len(selected):
            raise PackError("give each task ID only once.")
        rows = [(json.loads(line), line) for line in lines]
        if selected - {task["id"] for task, _ in rows}:
            raise PackError("unknown task ID. See quantcheck packs --json for the IDs.")
        lines = [line for task, line in rows if (task["id"] in selected if ids else task.get("tag") == tag)]
        if not lines:
            raise PackError("unknown tag. See the tags of this pack in quantcheck packs --json.")
    try:
        with open(output, "xb") as stream:
            stream.write(b"".join(lines))
    except FileExistsError:
        raise PackError("the output file already exists. Give a new name with --out.") from None
    except (OSError, ValueError):
        raise PackError("could not save the task file. Check the --out folder and free space.") from None
    return len(lines)


def main(argv):
    parser = argparse.ArgumentParser(
        prog="quantcheck packs", allow_abbrev=False,
        description="List the questions that come with quantcheck. Use a pack in place of a task file as builtin:NAME.")
    parser.add_argument("--details", action="store_true",
                        help="print the version, the SHA-256, the limits and the real runs of each pack")
    parser.add_argument("--json", action="store_true", help="print the details and the task IDs for each export tag as JSON")
    commands = parser.add_subparsers(dest="action", metavar="{show,export}")
    show = commands.add_parser("show", help="print the questions of a pack and the path of its file")
    show.add_argument("name", metavar="NAME")
    export = commands.add_parser("export", allow_abbrev=False, help="save a pack or selected tasks to a new JSONL file")
    export.add_argument("name", metavar="NAME")
    export.add_argument("--out", metavar="FILE", required=True, help="new UTF-8 task file")
    subset = export.add_mutually_exclusive_group()
    subset.add_argument("--tag", help="only tasks with this tag")
    subset.add_argument("--id", action="append", dest="ids", help="choose an ID, repeat for more, keeping pack order")
    args = parser.parse_args(argv)
    try:
        if args.action in ("show", "export"):
            name = args.name.removeprefix(PREFIX)
            if args.action == "show":
                print("\n".join(questions(name)))
            else:
                if args.json or args.details:
                    raise PackError("use export without --json or --details.")
                count = export_tasks(name, args.out, args.tag, args.ids)
                print("Saved %d task%s. Use the file with --tasks." % (count, "" if count == 1 else "s"))
        elif args.json:
            known = about()
            for name, pack in known["packs"].items():
                # A task can cover several failure kinds but has only one export tag.
                tags = {}
                for line in path(name).read_bytes().splitlines():
                    task = json.loads(line)
                    tags.setdefault(task["tag"], []).append(task["id"])
                pack.update(sha256=sha256(name), count=len(pack["tasks"]), tags=tags)
            print(json.dumps(known, indent=2))
        else:
            print("\n".join(listing() if args.details else short_listing()))
    except PackError as exc:
        return fail(str(exc))
    sys.stdout.flush()
    return 0
