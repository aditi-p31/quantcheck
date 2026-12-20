# Compare two service exports in CI

Run a release check using Python 3.9+ and a trusted checkout. The example
reads an approved task suite and two local exports. It emits one aggregate
JSON result and needs no model, GPU, package install or network access.

## Run a self-test

From the repository root, run `python3 -IB examples/text/ci/demo.py`.

The self-test verifies the regression, the corrected export and a stale
file with a matching model name. It removes its temporary reports and
returns 0 when all three outcomes are expected. Use `check.py` below
to make a release decision and keep the candidate report.

## Try both decisions

Run these commands from the repository root in a POSIX shell. The included
data is synthetic. The first command creates a private temporary directory
for the JUnit reports.

```sh
reports=$(mktemp -d "${TMPDIR:-/tmp}/quantcheck.XXXXXXXX") || exit 2
job=examples/text/ci
export QC_TASKS="$job/tasks.jsonl" QC_REFERENCE="$job/reference.jsonl"
export QC_TASKS_SHA256=378bf47009c29458dd0800bbb1602e8204e6f7b921bcc7ee0a23fe801adfcb80
export QC_REFERENCE_MODEL=router-v1 QC_CANDIDATE_MODEL=router-v2 QC_MIN_PASSED=2
export QC_REFERENCE_SHA256=f6dac10a96ed79ab92304b43831f219f2a317e9fe2292a9068927f2dc83d3ef6
export QC_CANDIDATE_SHA256=c50fffd90acaed581db0bad13a764c82ef320095fcbb113e745b6df88854819f
python3 -ISB "$job/check.py" "$job/fixed.jsonl" "$reports/fixed.xml"
```

Expect exit 0 and three passes. Now try the candidate that breaks routing.
This command deliberately returns **1**. Run it separately from a release job.

```sh
export QC_CANDIDATE_SHA256=b59eac1c7cadb844c9692937586727557965f4b3bb20c36d71925db4d1dab6dc
python3 -ISB "$job/check.py" "$job/regression.jsonl" "$reports/regression.xml"
```

Both the reference and this candidate pass two of three tasks. The new
failure blocks the release even though another task recovered. In JUnit,
`task_002` points to **line 2 of the task file**. The refund answer is on
line 3 in the shuffled candidate file. Join by task ID when investigating
privately. The aggregate and XML omit IDs and answers.
Answer row order can change. The JUnit names follow the task file order.
Keep the suite revision fixed for trend comparisons. Replaying the same
export checks the same evidence again and adds no independent observation.

## Use your own exports

For saved request/response pairs, [convert each build to a private answer file](../README.md#convert-saved-chat-completions) first. The job checks the digest of that converted file.

When changing the grader or service collector, [check the service export](../README.md#check-the-service-export)
and [reimport both builds](../README.md#upgrade-existing-imports).
Check any provider-specific `stop_reason` before exporting either build.
The same value can mean a token limit or a literal stop sequence.

1. Keep the tool, suite, approved reference file and eight `QC_` settings
   in trusted job configuration. Use your own [task rules](../CONTRACT.md)
   and [service export format](../README.md#test-your-own-service-without-moving-data).
   These exports each contain one model and no `build` field. Set the two
   distinct expected model names from deployment configuration.
2. Set `QC_TASKS_SHA256` from the approved version of the suite. An older
   answer key can hide a regression even if every prompt matches. The job
   reads one regular file up to 8 MiB and grades both exports against a
   private copy of the verified bytes. Obtain `QC_REFERENCE_SHA256` and
   `QC_CANDIDATE_SHA256` from trusted collection records for the intended
   runs. Each digest covers the exact file bytes, including line endings,
   and uses 64 lowercase hex digits.
   Never derive these settings from the files selected by the checking job.
   An older file can have the right model name and hide a new failure.
3. Choose a positive minimum in advance. The reference must have at least
   one passing task. The candidate must meet the minimum and retain every
   passing reference task. Use a private temporary directory and a new report
   path for each attempt. The private reference record is temporary.
4. Supply a stable candidate file from a trusted collector. Use the script as
   the final command of the CI step. With `TOOL` pointing to the repository,
   `CANDIDATE` to the new export and `REPORT` to a fresh XML path, run

```sh
python3 -ISB "$TOOL/examples/text/ci/check.py" "$CANDIDATE" "$REPORT"
```

Hold on every nonzero exit. Exit 1 means a policy failed. Exit 2 means
invalid settings, evidence or output. Inspect `stage` for a failed task
check, reference or candidate. A settings error can occur first. Publish XML
only for a completed candidate decision in this attempt. A reference
failure produces no candidate report. Do not pipe the command through
`tee` in a shell that would return the last command's status.

## Repeated jobs in a shared workspace

Use a new directory per attempt. A stale passing XML can survive an
invalid retry. Collect only the exact current path when the job's JSON
says `junit_written: true`. Missing output or a false flag means there is
no usable current report. Never collect all XML from the workspace.

For example, in a POSIX shell with `COLLECT_JUNIT` set to your trusted
local report reader, a private directory makes the current file unambiguous.
The reader must return 0 on successful import, including a failing test.

~~~sh
attempt=$(mktemp -d "${TMPDIR:-/tmp}/quantcheck.XXXXXXXX") || exit 2
report="$attempt/candidate.xml"
rc=0
python3 -ISB "$TOOL/examples/text/ci/check.py" "$CANDIDATE" "$report" >"$attempt/decision.json" || rc=$?
cat "$attempt/decision.json" || exit 2
if [ "$rc" -le 1 ] && [ -f "$report" ]; then
    python3 -ISB -c '
import json, sys
sys.exit(0 if json.load(sys.stdin).get("junit_written") is True else 2)
' <"$attempt/decision.json" || exit 2
    "$COLLECT_JUNIT" "$report" || exit 2
elif [ "$rc" -eq 0 ]; then
    exit 2
fi
exit "$rc"
~~~

An unexpected digest returns 2 with `unexpected_tasks_sha256` for the
suite or `unexpected_answers_sha256` for an export.
Matching the expected bytes cannot prove freshness or which weights ran.
For a shared alias or several labelled builds in one export, use the
[direct CLI with trusted build labels and
file digests](../README.md#verify-the-build-and-the-export).
