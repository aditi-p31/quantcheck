"""Show why a flat total can hide a regression. No model, private data or downloads."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parents[1] / "harness/text_screen.py"


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        tasks = [
            {"id": "route", "prompt": "Return BILLING for a duplicate charge.", "checks": {"exact": "BILLING"}},
            {"id": "count", "prompt": "Return the integer 4 in a JSON field named count.",
             "checks": {"json_equals": {"count": 4}}},
            {"id": "name", "prompt": "Return the word Atlas.", "checks": {"exact": "Atlas"}},
        ]

        def lines(name, rows):
            target = path / name
            target.write_text("".join(json.dumps(x) + "\n" for x in rows), encoding="utf-8")
            return str(target)

        common = [sys.executable, "-B", str(SCRIPT), "--tasks", lines("tasks.jsonl", tasks)]
        baseline = str(path / "reference.json")
        for values, options, expected in [
            (["BILLING", '{"count":"4"}', "Atlas"], ["--save", baseline], 0),
            (["OTHER", '{"count":4}', "Atlas"], ["--baseline", baseline, "--fail-on-regression"], 1),
        ]:
            rows = [{"id": t["id"], "prompt": t["prompt"], "answer": v, "finish_reason": "stop"}
                    for t, v in zip(tasks, values)]
            command = common + ["--answers", lines(f"sample-{expected}.jsonl", rows)] + options
            result = subprocess.run(command, text=True, stdout=subprocess.PIPE)
            if result.returncode != expected or json.loads(result.stdout)["passed"] != 2:
                raise SystemExit("Unexpected result from the synthetic example")
        report = json.loads(result.stdout)
        if (report["newly_failed"], report["recovered"]) != (1, 1):
            raise SystemExit("Expected one newly failing and one recovered task")
        print(json.dumps({"synthetic": True, "gate_exit": result.returncode, **report}, indent=2))


if __name__ == "__main__":
    main()
