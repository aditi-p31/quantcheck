"""Offline self-test of the two-export job. Use check.py for release decisions."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

JOB = Path(__file__).resolve().parent
TASKS = "378bf47009c29458dd0800bbb1602e8204e6f7b921bcc7ee0a23fe801adfcb80"
REFERENCE = "f6dac10a96ed79ab92304b43831f219f2a317e9fe2292a9068927f2dc83d3ef6"
REGRESSION = "b59eac1c7cadb844c9692937586727557965f4b3bb20c36d71925db4d1dab6dc"
FIXED = "c50fffd90acaed581db0bad13a764c82ef320095fcbb113e745b6df88854819f"


def check(work, name, file, expected, code):
    xml = work / (name + ".xml")
    # These pins belong to the bundled examples only. Ignore real job settings.
    env = dict(os.environ, TMPDIR=str(work), QC_TASKS=str(JOB / "tasks.jsonl"), QC_TASKS_SHA256=TASKS,
               QC_REFERENCE=str(JOB / "reference.jsonl"), QC_REFERENCE_SHA256=REFERENCE,
               QC_REFERENCE_MODEL="router-v1", QC_CANDIDATE_MODEL="router-v2",
               QC_MIN_PASSED="2", QC_CANDIDATE_SHA256=expected)
    proc = subprocess.run([sys.executable, "-ISB", JOB / "check.py", JOB / file, xml],
                          cwd=work, env=env, capture_output=True, text=True, timeout=30)
    data = json.loads(proc.stdout)
    if proc.returncode != code or proc.stderr or data["stage"] != "candidate":
        raise ValueError
    result = data["result"]
    if code == 2:
        if xml.exists() or result.get("reason") != "unexpected_answers_sha256":
            raise ValueError
        return
    expected_counts = (3, 2, 2, 1, 1) if code else (3, 2, 3, 0, 1)
    fields = ("tasks", "baseline_passed", "passed", "newly_failed", "recovered")
    failed = [r.get("name") for r in ET.parse(xml).getroot() if r.find("failure") is not None]
    if (tuple(result[k] for k in fields) != expected_counts
            or result["gates_failed"] != (["new_failure"] if code else [])
            or failed != (["task_002"] if code else [])
            or not result["answers_digest_checked"] or not result["reported_model_checked"]):
        raise ValueError


def main():
    if len(sys.argv) != 1:
        print("The self-test accepts no inputs. Use check.py for private exports.", file=sys.stderr)
        return 2
    try:
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            check(work, "regression", "regression.jsonl", REGRESSION, 1)
            check(work, "corrected", "fixed.jsonl", FIXED, 0)
            check(work, "stale", "fixed.jsonl", REGRESSION, 2)
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError, subprocess.SubprocessError):
        print("Self-test failed. Restore the original files and use private writable temporary storage.",
              file=sys.stderr)
        return 2
    print("QuantCheck self-test | synthetic service exports")
    print("BLOCK   Regression  2/3 passed, same as reference. One new refund failure, one recovery. Job exit 1.")
    print("PASS    Corrected   3/3 passed. Job exit 0.")
    print("INVALID Stale file  The model name matched but the file digest differed. No XML. Job exit 2.")
    print("Self-test passed (exit 0). Use check.py for release decisions.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
