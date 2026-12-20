"""Consume only this invocation's completed text or code decision. See README.md."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
SCREEN_FILE_LIMIT = 8 * 1024 * 1024


def require(value):
    if not value:
        raise ValueError


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs))
    return data


def invalid_number(_):
    raise ValueError


def read_decision(proc):
    # A help page can also exit zero. Never recover a result from an older file.
    require(not proc.stderr)
    data = json.loads(proc.stdout.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid_number)
    require(isinstance(data, dict))
    return data


def snapshot_code(source, target, expected):
    """Verify one statement and let the child read exactly this private set of files."""
    def opener(name, flags):
        return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

    require(re.fullmatch("[0-9a-f]{64}", expected))
    for name in ("statement.json", "run_record.json", "scored.json", "generations.jsonl", "served_template.txt"):
        path = source / name
        if name == "served_template.txt" and not path.exists():
            continue  # The verifier requires this file for tags without a template layer.
        require(not path.is_symlink() and path.is_file())
        with open(path, "rb", opener=opener) as stream:
            require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode))
            data = stream.read(SCREEN_FILE_LIMIT + 1)
        require(len(data) <= SCREEN_FILE_LIMIT)
        if name == "statement.json":
            require(hashlib.sha256(data).hexdigest() == expected)
        (target / name).write_bytes(data)


def invoke(*args):
    return subprocess.run([sys.executable, "-ISB", *args], stdin=subprocess.DEVNULL, capture_output=True)


def verify_code(data, rc, expected):
    require(data["model_sha256"] == expected and data["score_source"] == "recorded_per_task"
            and data["authenticated"] is False and data["rescored"] is False)
    require(all(re.fullmatch("[0-9a-f]{64}", data[k]) for k in ("manifest_sha256", "served_template_sha256")))
    require(all(isinstance(data[k], str) and data[k].strip() for k in ("recorded_at_utc", "ollama_version")))
    require(all(type(data[k]) is int for k in ("schema_version", "n_tasks", "threshold", "n_pass")))
    require(data["schema_version"] == 1 and data["n_tasks"] == 15 and data["threshold"] == 9
            and 0 <= data["n_pass"] <= 15)
    passed = data["n_pass"] >= 9
    require((rc, data["decision"]) == ((0, "screen_passed") if passed else (3, "review_required")))


def verify_text(data, rc, report):
    r = data["result"]
    require(data["stage"] == "candidate" and data["junit_written"] is True
            and r["schema"] == "quantcheck.text.v1" and r["source"] == "imported"
            and all(r[k] is True for k in ("answers_digest_checked", "reported_model_checked",
                                           "fail_on_regression")))
    require(all(type(r[k]) is int and 0 <= r[k] <= r["tasks"] for k in
                ("tasks", "minimum_passed", "passed", "failed", "baseline_passed",
                 "newly_failed", "recovered", "failed_both")))
    require(r["minimum_passed"] == int(os.environ["QC_MIN_PASSED"]) > 0 and r["baseline_passed"] > 0
            and r["passed"] + r["failed"] == r["tasks"]
            and r["newly_failed"] <= r["baseline_passed"] and r["recovered"] <= r["passed"]
            and r["baseline_passed"] - r["newly_failed"] + r["recovered"] == r["passed"]
            and r["newly_failed"] + r["failed_both"] == r["failed"])
    below = r["passed"] < r["minimum_passed"]
    flags = (["below_minimum"] if below else []) + (["new_failure"] if r["newly_failed"] else [])
    require(r["gates_failed"] == flags and rc == int(bool(flags))
            and r["status"] == ("flagged" if flags else "within_limits"))
    require(report.is_file() and not report.is_symlink())
    suite = ET.parse(report).getroot()
    failures = r["newly_failed"] + int(below)
    require(suite.tag == "testsuite" and suite.get("name") == "quantcheck.text"
            and suite.get("tests") == str(r["tasks"] + 1) and len(suite.findall("testcase")) == r["tasks"] + 1
            and suite.get("failures") == str(failures) and len(suite.findall(".//failure")) == failures
            and suite.get("skipped") == str(r["failed_both"])
            and len(suite.findall(".//skipped")) == r["failed_both"]
            and not suite.findall(".//error"))


def file_digest(path):
    require(path.is_file() and not path.is_symlink())
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def receipt(kind, folder, rc):
    """Keep the original verdict and link its bytes to the protected inputs."""
    require(kind in ("text", "code") and type(rc) is int)
    require(rc in (0, 1 if kind == "text" else 3))
    if kind == "text":
        names = ("QC_TASKS_SHA256", "QC_REFERENCE_SHA256", "QC_CANDIDATE_SHA256")
        policy = dict(minimum_passed=int(os.environ["QC_MIN_PASSED"]), reference_minimum=1,
                      fail_on_regression=True)
        artifacts = ("decision.json", "candidate.xml")
    else:
        names = ("QC_MODEL_SHA256", "QC_STATEMENT_SHA256")
        policy = dict(minimum_passed=9, tasks=15, score_source="recorded_per_task")
        artifacts = ("decision.json",)
    pins = {key: os.environ[key] for key in names}
    require(all(re.fullmatch("[0-9a-f]{64}", value) for value in pins.values()))
    return dict(schema="quantcheck.ci.v1", kind=kind, exit_code=rc, inputs=pins, policy=policy,
                outputs={name: file_digest(folder / name) for name in artifacts})


def confirm(kind, attempt):
    # An independent job record must pin this receipt before transfer.
    expected = os.environ["QC_RECEIPT_SHA256"]
    require(re.fullmatch("[0-9a-f]{64}", expected))
    folder = Path(attempt) / "complete"
    path = folder / "receipt.json"
    require(folder.is_dir() and not folder.is_symlink() and path.is_file() and not path.is_symlink())
    if kind == "code":
        require(not os.path.lexists(folder / "candidate.xml"))
    with path.open("rb") as stream:
        raw = stream.read(4097)
    require(len(raw) <= 4096 and hashlib.sha256(raw).hexdigest() == expected)
    saved = json.loads(raw.decode("ascii"), object_pairs_hook=unique, parse_constant=invalid_number)
    require(saved == receipt(kind, folder, saved["exit_code"]))
    return saved["exit_code"]


def run(kind, source, attempt):
    require(kind in ("text", "code") and source and not source.startswith("-"))
    target = Path(attempt)
    target.mkdir(mode=0o700)  # Refuse a retry in an existing directory.
    with tempfile.TemporaryDirectory(dir=target.resolve()) as temp:
        stage = Path(temp) / "complete"
        stage.mkdir(mode=0o700)
        if kind == "code":
            expected = os.environ["QC_MODEL_SHA256"]
            require(re.fullmatch("[0-9a-f]{64}", expected))
            with tempfile.TemporaryDirectory() as screen:
                snapshot_code(Path(source), Path(screen), os.environ["QC_STATEMENT_SHA256"])
                proc = invoke(ROOT / "harness/intoto.py", "verify-run", "--fail-on-flag",
                              "--model-sha256=" + expected, "--", screen)
        else:
            xml = stage / "candidate.xml"
            proc = invoke(ROOT / "examples/text/ci/check.py", source, xml)
        data = read_decision(proc)
        if kind == "code":
            verify_code(data, proc.returncode, expected)
        else:
            verify_text(data, proc.returncode, xml)
        (stage / "decision.json").write_bytes(proc.stdout)
        record = receipt(kind, stage, proc.returncode)
        (stage / "receipt.json").write_text(json.dumps(record, sort_keys=True) + "\n", encoding="ascii")
        for name in (*record["outputs"], "receipt.json"):
            (stage / name).chmod(0o600)
        stage.rename(target / "complete")
    return proc.returncode


def main(args):
    saved = args[:1] == ["confirm"]
    field = "saved_decision" if saved else "decision"
    try:
        require(len(args) == 3)
        rc = confirm(*args[1:]) if saved else run(*args)
    except (OSError, ValueError, KeyError, TypeError, RecursionError, ET.ParseError, subprocess.SubprocessError):
        print(json.dumps({field: "inconclusive"}))
        return 2
    print(json.dumps({field: "hold" if rc else "pass"}))
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
