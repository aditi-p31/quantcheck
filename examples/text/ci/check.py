"""Example CI job for two service exports. Use trusted inputs and a new JUnit path."""
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "harness"))
import text_screen  # noqa: E402

TASK_LIMIT = 8 * 1024 * 1024


def snapshot_tasks(path, expected, target):
    """Read one bounded file and keep both stages on the approved bytes."""
    def opener(name, flags):
        return os.open(name, flags | getattr(os, "O_NONBLOCK", 0))

    try:
        with open(path, "rb", opener=opener) as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return "invalid_tasks_file"
            data = stream.read(TASK_LIMIT + 1)
    except OSError:
        return "invalid_tasks_file"
    if len(data) > TASK_LIMIT:
        return "tasks_too_large"
    if text_screen.sha(data) != expected:
        return "unexpected_tasks_sha256"
    target.write_bytes(data)
    return None


def run():
    # Keep the selected candidate file separate from the protected CI settings.
    if len(sys.argv) != 3:
        print("Usage: check.py CANDIDATE.jsonl NEW_REPORT.xml", file=sys.stderr)
        return 2
    candidate, xml = sys.argv[1:]
    try:
        tasks, suite_sha, reference, old, new, old_sha, new_sha, floor = (
            os.environ["QC_" + key] for key in
            ("TASKS", "TASKS_SHA256", "REFERENCE", "REFERENCE_MODEL", "CANDIDATE_MODEL",
             "REFERENCE_SHA256", "CANDIDATE_SHA256", "MIN_PASSED"))
        if (not all((tasks, reference, old, new, candidate, xml)) or old == new or int(floor) < 1
                or old_sha == new_sha or not all(map(text_screen.digest_field, (suite_sha, old_sha, new_sha)))):
            raise ValueError
    except (KeyError, ValueError):
        print(json.dumps({"status": "invalid", "reason": "job_settings", "junit_written": False}))
        return 2

    with tempfile.TemporaryDirectory() as work:
        snapshot = Path(work) / "tasks.private.jsonl"
        reason = snapshot_tasks(tasks, suite_sha, snapshot)
        if reason:
            print(json.dumps({"stage": "tasks", "result": {"status": "invalid", "reason": reason},
                              "junit_written": False}))
            return 2
        saved = str(Path(work) / "reference.private.json")
        common = ["--tasks=" + str(snapshot)]
        stage = "reference"
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = text_screen.main(common + ["--answers=" + reference, "--expect-model=" + old,
                                              "--expect-answers-sha256=" + old_sha,
                                              "--min-passed", "1", "--save", saved])
        if not code:
            stage = "candidate"
            with contextlib.redirect_stdout(io.StringIO()) as output:
                code = text_screen.main(common + ["--answers=" + candidate, "--expect-model=" + new,
                                                  "--expect-answers-sha256=" + new_sha,
                                                  "--baseline", saved, "--fail-on-regression",
                                                  "--min-passed=" + floor, "--junit=" + xml])
    # An earlier attempt's passing report can still exist after this attempt fails.
    print(json.dumps({"stage": stage, "result": json.loads(output.getvalue()),
                      "junit_written": stage == "candidate" and code in (0, 1)}, sort_keys=True))
    return code


if __name__ == "__main__":
    try:
        sys.exit(run())
    except OSError:
        print(json.dumps({"status": "invalid", "reason": "private_workspace", "junit_written": False}))
        sys.exit(2)
