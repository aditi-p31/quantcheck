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
           "format": "strict questions: does it keep to a form, such as JSON?"}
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
        raise PackError("unknown pack. The packs are %s. Give one of these names, with --pack in quick and sweep or as --tasks "
                        "builtin:NAME." % " and ".join(known))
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
    """Every question of a pack in ASCII, for every terminal, and the file that also has the rules."""
    from llm_quantcheck import short  # it imports this module
    lines = []
    for number, row in enumerate(path(name).read_text(encoding="utf-8").splitlines(), 1):
        task = json.loads(row)
        lines += ["%2d. System: %s" % (number, short.plain(task["system"])), "    " + short.plain(task["prompt"])] \
            if task.get("system") else ["%2d. %s" % (number, short.plain(task["prompt"]))]
    return lines + ["", "The same questions with the rules for the answers: %s" % path(name)]


def main(argv):
    parser = argparse.ArgumentParser(
        prog="quantcheck packs", allow_abbrev=False,
        description="List the questions that come with quantcheck. Use a pack in place of a task file as builtin:NAME.")
    parser.add_argument("--details", action="store_true",
                        help="print the version, the SHA-256, the limits and the real runs of each pack")
    parser.add_argument("--json", action="store_true", help="print the same as JSON")
    commands = parser.add_subparsers(dest="action", metavar="show NAME")
    show = commands.add_parser("show", help="print the questions of a pack and the path of its file")
    show.add_argument("name", metavar="NAME")
    args = parser.parse_args(argv)
    try:
        if args.action == "show":
            name = args.name
            print("\n".join(questions(name[len(PREFIX):] if name.startswith(PREFIX) else name)))
        elif args.json:
            known = about()
            for name, pack in known["packs"].items():
                pack.update(sha256=sha256(name), count=len(pack["tasks"]))
            print(json.dumps(known, indent=2))
        else:
            print("\n".join(listing() if args.details else short_listing()))
    except PackError as exc:
        return fail(str(exc))
    sys.stdout.flush()
    return 0
