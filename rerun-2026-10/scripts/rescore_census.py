#!/usr/bin/env python3
"""Score the latest complete census attempt per tag with EvalPlus 0.3.1.

Usage: rescore_census.py CENSUS_RESULTS_DIR OUT.jsonl [workers]
Use a fresh output path for pre-upgrade runs. Use one worker by default to
limit timeout noise. EvalPlus executes generated code, so isolate this job.
"""
import argparse
import json
from pathlib import Path
import sys

from score_runs import rescore


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("workers", type=int, nargs="?", default=1)
    a = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[2]
    suite = json.loads((root / "smoke_suite_v1.json").read_text())["suite_tasks"]
    return rescore(a.directory, a.out, a.workers, suite=suite)


if __name__ == "__main__":
    sys.exit(main())
