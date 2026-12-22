"""Try a bundled pack on several real models and show, for each task, how many of them pass it.

Not a test. A task that models known to work fail is too hard for the pack or its rule is too strict.

    python3 tests/calibrate_pack.py http://127.0.0.1:11500/v1 MODEL [MODEL ...] --out-dir NEW_FOLDER

It runs quantcheck sweep, so the same command again continues a stopped run.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from llm_quantcheck import cli, packs  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url", help="address of an OpenAI-compatible server")
    parser.add_argument("models", nargs="+", metavar="MODEL")
    parser.add_argument("--pack", default="smoke")
    parser.add_argument("--out-dir", required=True, help="folder of the sweep, with the private records")
    parser.add_argument("--max-tokens", type=int, default=96)
    parser.add_argument("--show-answers", action="store_true", help="print the answers of the failed tasks too")
    args = parser.parse_args(argv)
    targets = [word for model in dict.fromkeys(args.models) for word in ("--target", "%s %s" % (args.url, model))]
    with tempfile.TemporaryDirectory() as work:
        summary = os.path.join(work, "summary.json")
        with contextlib.redirect_stdout(io.StringIO()):  # the table of the sweep is also in its folder
            code = cli.main(["sweep", *targets, "--pack", args.pack, "--out-dir", args.out_dir, "--json", summary,
                             "--max-tokens", str(args.max_tokens), "--include-answers"])
        if not os.path.exists(summary):
            return code or 2
        rows = json.loads(Path(summary).read_text(encoding="utf-8"))["targets"]
    done = [row for row in rows if row["state"] == "answered"]
    for row in rows:
        print("%s: %s" % (row["label"], "%d of %d tasks passed" % (row["passed"], row["tasks"]) if row in done
                          else "no result, " + row["reason"]))
    if not done:
        return code
    print("\nPassed by, of %d models:" % len(done))
    for task in packs.about()["packs"][args.pack]["tasks"]:
        failed = [(row["label"], found) for row in done for found in row["failures"] if found["task"] == task]
        print("  %2d  %-16s%s" % (len(done) - len(failed), task,
                                  "  failed by: " + ", ".join(label for label, _ in failed) if failed else ""))
        if args.show_answers:
            for label, found in failed:
                print("        %s (%s): %s" % (label, ", ".join(found["codes"]), ascii(found["answer"][:200])))
    return code


if __name__ == "__main__":
    sys.exit(main())
