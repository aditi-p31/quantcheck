# Consume a single CI decision

Use this optional example with Python 3.9+ from the repository root. It runs one local check on recorded data. It never evaluates candidate code, starts a model or downloads anything.

An ordinary `--help` request can exit 0 without checking anything. A wrapper that reuses the last valid JSON on a parsing error can then report an old success. This example runs a fixed command, reads one JSON object from the current process and checks that the result and exit code agree. For text it also checks the JUnit counts. It never reads earlier jobs.

## Use one command per attempt

Choose a **new directory name** in a trusted private workspace. The parent must already exist. Set `ATTEMPT` to that path, including a unique job and retry ID. Keep the checkout, input paths and expected values under trusted job control.

For text, configure the [eight protected variables](../text/ci/README.md#use-your-own-exports) and set `CANDIDATE` to the service export. The digests select the approved task file and the two exact exports. A reported model name alone cannot identify the weights or template. Keep the collector's mapping from each export to its deployment and run ID.

```sh
python3 -ISB examples/ci/review.py text "$CANDIDATE" "$ATTEMPT"
```

For code, set `SCREEN` to the directory containing the [recorded screen](../../docs/reference.md#quick-start-with-a-local-code-model). Set two protected variables, each with 64 lowercase hex digits.

| Variable | Source |
|---|---|
| `QC_MODEL_SHA256` | Expected model layer digest from deployment configuration |
| `QC_STATEMENT_SHA256` | SHA-256 of the exact final `statement.json` bytes for the intended run, including line endings |

An older passing run can have the same weights and template as a new failed run. At collection, confirm the deployment, manifest and served template against the intended configuration. Record the final statement digest under that run's ID in protected CI metadata. Supply it from there. Do not calculate it from the directory chosen for review.

The wrapper checks a private snapshot. Supply regular files up to 8 MiB each and use private temporary storage. The statement links the run record, template, transcript and scores by digest. The verifier checks these links offline with `--fail-on-flag`. A missing or changed statement digest gives exit 2. The direct verifier still accepts screens without this extra setting.

```sh
python3 -ISB examples/ci/review.py code "$SCREEN" "$ATTEMPT"
```

## Consume the result

Read the process status and its single JSON line together. The only success is exit 0 with `{"decision": "pass"}`. Hold on any other result, including missing output. The wrapper takes no additional switches.

| Exit | Decision | Files from this invocation |
|---|---|---|
| 0 | `pass` | Completed check |
| 1 | `hold` | Completed text comparison that broke a policy |
| 3 | `hold` | Completed code screen below 9 of 15 |
| 2 | `inconclusive` | Ignore all files, even if an older directory remains |

A completed check keeps the original checker output in `$ATTEMPT/complete/decision.json`, a private `receipt.json` and, for text, `candidate.xml`. The receipt records the verified input digests, policy, exit code and output file digests. Two exports can have identical decisions and XML even when different answers were graded. Keep the **whole directory private**, including model and runtime details, digests and task positions. POSIX files are owner-only when written. Check access again after transfer. Keep only the short console decision and exit code in a shared log if your team permits it. Never search for the latest report.

An invalid reference, unusable record, output error, missing evidence or unexpected result gives exit 2. An existing attempt directory is preserved. Use a fresh path after inspecting the underlying job privately. A failed code verification that would return 1 in the direct CLI becomes 2 here. The underlying commands retain their original behavior.

These checks rely on a trusted tool and collector. Model names and digest matches cannot prove who produced the records or when. The code verifier checks self-attested results and never rescores the answers.

## Confirm a saved decision

This optional check lets a second engineer match a completed record to the intended inputs without access to the prompts, transcripts or original worker.

1. **On the trusted worker**, require the current exit and matching decision above. For completed outcomes only, record the SHA-256 of the exact `$ATTEMPT/complete/receipt.json` bytes in protected job metadata alongside the attempt ID, original status, expected input digests, policy and tool revision. For example, use the command below in a private step. Keep the original exit code when saving a hold. Never archive an older result after an inconclusive job.
2. **For the reviewer**, copy only that job's `complete` folder into a new private attempt directory. With the same trusted tool revision, set `ATTEMPT` to this directory. Export `QC_RECEIPT_SHA256` from the protected job metadata. Never derive it from the received copy. Set `KIND` to `text` or `code` and export the original controls below.
3. Run the second command in a separate review job. Expect one `saved_decision` value and the original exit code. Exit 2 means the record could not be confirmed. Stop if the evidence, decision or job identity differs.

| Job | Original controls needed for confirmation |
|---|---|
| Text | `QC_TASKS_SHA256`, `QC_REFERENCE_SHA256`, `QC_CANDIDATE_SHA256`, `QC_MIN_PASSED` |
| Code | `QC_MODEL_SHA256`, `QC_STATEMENT_SHA256` |

On the original worker, store this command's output privately.

~~~sh
python3 -ISB -c 'import hashlib, pathlib, sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())' "$ATTEMPT/complete/receipt.json"
~~~

On the review worker, run

~~~sh
python3 -ISB examples/ci/review.py confirm "$KIND" "$ATTEMPT"
~~~

Confirmation reads fixed filenames. It never executes answers, changes the directory or repeats grading. Identical inputs and policy may give the same receipt on a retry. Only the trusted job record connects it to a particular attempt. The receipt is unsigned. A complete older set supplied with all its own older settings can still match.
