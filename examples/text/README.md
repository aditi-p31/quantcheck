# A functional check for one chat model

Use this when you have a GGUF or answers exported from your own service. The command runs locally on Python 3.9+ with the standard library. It never executes generated answers. The GGUF path needs a trusted local build of llama.cpp. It needs neither a reference model nor a corpus.

## Try the failure case offline

Run from the repository root.

```sh
python3 examples/text/demo.py
```

Two synthetic builds each solve two of three tasks. The second fixes a structured reply and breaks routing. The demo runs the same command a release job would run, verifies the gate returned 1 and exits 0 when it reproduces the expected change.

For a job that returns the gate's actual exit status, [compare two service
exports and investigate a failure in JUnit](ci/README.md). It includes a
failing candidate and a corrected export.

## Test a GGUF

Start with [16 short text tasks in five languages](tasks.jsonl). Replace these examples with representative tasks from your product before using a threshold to make a release decision. [The rule guide](CONTRACT.md) explains each check. For a strict label lookup, use `raw_one_of` with the complete allowed replies. The existing `exact` rule trims outer whitespace.

**Upgrading the grader.** Private records for `--baseline` and `--replay` pin the grader file. A record from an earlier grader returns exit 2 with `different_suite_or_grader`, even for unchanged rules. Keep the original checkout to reproduce old results. For a new comparison, import both original exports or rerun both models with the same new grader and approved suite.

```sh
python3 harness/text_screen.py --tasks examples/text/tasks.jsonl \
  --model current.gguf --llama-bin /path/to/llama.cpp/bin \
  --save current.private.json
```

The default command reports counts without enforcing a threshold. A private save is optional. The runner loads one file on a loopback-only llama-server with one slot, a temporary access key and the embedded chat template. It requests greedy decoding with seed 42, 4,096 context tokens, a 128-token limit, and prompt caching disabled. Set `--max-tokens` before collecting a baseline. An answer stopped at the length limit fails even if the partial content matches.

Both `--model` and the prompt stage of `compare_fp16` check the original server reply before saving an answer. They expect one final text choice, with index 0 if present. A failed or incomplete status, a streaming fragment, contradictory token usage or positive audio or cached counts invalidates this uncached text request. Treat exit 3 as an unusable run. A complete response with empty text or a length stop still goes through grading.

Different tasks may legitimately have the same answer. A server that replays the same whole reply can hide a regression. For live GGUF runs, each server process must either omit the top-level response `id` throughout or supply a unique, nonempty printable string without surrounding whitespace on every request. Reused or invalid IDs stop collection with exit 3. Separate servers may use the same counters. Only temporary in-memory digests are used for this check.

The `id` in a task or saved answer identifies the task. It cannot establish whether the model ran again. Check fresh requests with service logs, especially if a provider omits or rewrites response IDs. The new check applies only during live collection. Service imports do not check response IDs.

Live GGUF v2 records can be replayed with the matching suite and grader for historical comparisons. They omit the original response envelope, so replay cannot check its status or usage details. For a comparison covered by the new checks, collect **both** the reference and the candidate again. Regenerate older `compare_fp16` exports from the models if you need those checks.

Some llama.cpp builds, including b10434 with Qwen2.5, omit one final LF when reporting the template. The screen permits that exact difference. It pins the embedded template with the tokenizer metadata and the exact served template separately. Switching between the two served forms requires a fresh baseline. The binary digest covers the executable, so keep dynamically linked libraries fixed too.

## Test your own service without moving data

Have paired chat requests and responses? [Convert them locally](#convert-saved-chat-completions) before grading. If you already have flat answer rows, start here.

Use `--answers responses.jsonl` instead of `--model`. Export one record per task in any order. The ID, prompt and optional system message must agree exactly with the task file. Supply the final assistant text and the actual finish reason. Never replace a missing response with a guessed answer. Here is a complete one-task example.

```sh
printf '%s\n' '{"id":"route","prompt":"Return the queue name BILLING only.","checks":{"exact":"BILLING"}}' > tasks.jsonl
printf '%s\n' '{"id":"route","prompt":"Return the queue name BILLING only.","answer":"BILLING","finish_reason":"stop"}' > responses.jsonl
python3 harness/text_screen.py --tasks tasks.jsonl --answers responses.jsonl --min-passed 1
```

A supplied `role` must be `assistant`. Refusals, tool or function calls, and truncated inputs invalidate the run. Optional `prompt_tokens`, `completion_tokens` and `total_tokens` can appear on each row or in `usage`. Counts must agree with one another and with the response. A nonempty reply cannot have zero completion tokens.

Export one finished answer per row. Omit optional fields the service does not supply. If the row includes a service `status`, use a completed value (`completed`, `succeeded`, `success`, `ok` or `200`, including numeric 200). String comparisons ignore case. Missing or null status is accepted. A streaming chunk, a non-null `delta` or a non-null `incomplete_details` stops import even when the visible text matches. Preserve any failure information from the service.

When present, cached and audio prompt counts and reasoning, audio and prediction completion counts in `prompt_tokens_details` or `completion_tokens_details` must be nonnegative integers or null. Known counts must fit their parent or reported total. Detail fields can occur on the row or under `usage`. Repeated values must agree. For `--answers`, these checks apply to the selected rows. A service can legitimately report a cache hit. Validation cannot recover metadata a collector omitted.

Valid finish reasons are `stop`, `length` and `max_tokens`. The last two indicate a length stop. To score the normal output of [compare_fp16](../../docs/reference.md#checking-any-gguf-before-you-ship), pass the task file to its `--prompts` option, then give this command the same file through `--tasks`, plus `--answers compare-report/answers.jsonl --build BUILD_LABEL`. The comparison tool's prompt heuristics and these task rules are separate.

### Convert saved chat completions

[`from_chat.py`](from_chat.py) takes a task file, one private JSONL file of request/response pairs and a **new** output path. It makes no model calls. Keep the original evidence private. Each JSON object has exactly three fields, a stable `task_id` from the collector and the actual `request` and `response` bodies. Never reconstruct the request from the expected task or match by line number.

Try the following synthetic pair from the repository root in a POSIX shell.

~~~sh
work=$(mktemp -d "${TMPDIR:-/tmp}/quantcheck.XXXXXXXX") || exit 2
cat > "$work/tasks.jsonl" <<'TASKS'
{"id":"refund","prompt":"Route a failed refund.","checks":{"raw_one_of":["BILLING"]}}
TASKS
cat > "$work/captures.jsonl" <<'CAPTURES'
{"task_id":"refund","request":{"messages":[{"role":"user","content":"Route a failed refund."}]},"response":{"object":"chat.completion","id":"run-1","model":"router-v2","choices":[{"index":0,"message":{"role":"assistant","content":"BILLING\n"},"finish_reason":"stop"}]}}
CAPTURES
python3 -ISB examples/text/from_chat.py "$work/tasks.jsonl" "$work/captures.jsonl" "$work/answers.jsonl" &&
python3 -ISB harness/text_screen.py --tasks "$work/tasks.jsonl" --answers "$work/answers.jsonl" --expect-model router-v2 --min-passed 1
~~~

Conversion exits 0. The screen deliberately exits **1** because the reply ends with a newline. A label lookup that requires an exact match would reject it. To try a clean reply, remove `\n` from the capture example and rerun the whole block in a new directory.

For your own collection, run the converter separately for each build. Use local files in a private directory outside source control. Keep HTTP headers, keys and credentials out of the captures.

- Supply a single text user message with an optional preceding system message. Each message contains only `role` and `content`. Both must agree with the task. Use one completed, non-streaming `chat.completion` choice with assistant text, an actual finish reason, a reported model and a unique response ID per request.
- The request can include `messages`, `model`, `stream` (false), `n` (1), `temperature`, `top_p`, `seed`, `stop`, `max_tokens`, `max_completion_tokens`, `frequency_penalty` and `presence_penalty`. Other fields, including tools, legacy functions and `response_format`, stop conversion. They can change the task. Use a collector that accounts for them instead of deleting the fields.
- The converter preserves the response fields including `choices` and `usage`, moves the service ID to `response_id` and uses the task ID as `id`. The requested file appears only after the normal importer validates every row. An existing output or invalid input exits 2. Conversion alone makes no release decision.
- A non-null `stop_reason` needs [provider-specific checks](#check-the-service-export). This adapter stops with `resolve_stop_reason`. Keep those original signals and use a collector that validates their meaning before creating flat exports.
- For the [two-export CI job](ci/README.md#use-your-own-exports), record the SHA-256 of each **converted file** at trusted collection time. Retain the original capture digest and run settings separately. Check the original requests for changes in model names or decoding settings. The converter does not compare these across runs. Pin the weights, template and endpoint behind any model alias. Distinct IDs alone cannot prove fresh inference.

### Check the service export

If your export retains the service's original chat choice, keep it alongside the required flat fields. Preserve the task ID in `id`. Track the service response ID separately in the private collection log.

~~~jsonl
{"id":"queue","prompt":"Route a failed refund. Return one queue.","model":"service-v2","answer":"BILLING","finish_reason":"stop","object":"chat.completion","choices":[{"index":0,"message":{"role":"assistant","content":"BILLING"},"finish_reason":"stop"}]}
~~~

On import, a `choices` field alongside `"object":"chat.completion"` must contain one complete text choice. This check also applies to a `choices` array containing a `delta` object or a `message` object with `content` or `role` even without the marker. Keep the original `message.content` and `finish_reason` identical to the flat `answer` and `finish_reason`. The index, if present, must be integer 0. A mismatch, refusal or streaming fragment stops the job with exit 2. Ordinary flat records and multiple-choice option lists such as `["A","B"]` without the chat marker still work.

**Resolve provider stop signals before exporting either build.** A correct-looking label can be the first part of a cut-off reply. Preserve the original response privately. A matching length stop is graded as a failure even when the label matches.

When supplied, `native_finish_reason` on the row, retained chat choice or message is an optional reason code. Import ignores missing and null values, strips outer whitespace from this code only and compares it without case sensitivity. An unsupported or conflicting code stops import with exit 2 and `inconsistent_native_finish`.

| Required `finish_reason` | Compatible `native_finish_reason` |
|---|---|
| `stop` | `stop`, `end_turn`, `stop_sequence`, `eos`, `eos_token` |
| `length` or `max_tokens` | `length`, `max_tokens`, `max_output_tokens` |

**Check `stop_reason` at the collector.** It can be a literal delimiter or token ID, so the importer leaves it uninterpreted. For a service whose contract requires one of exactly two reason codes, run this example on each reply before writing it. Stop the entire export if any check fails.

~~~python
def check_stop(reply):
    reason = reply["stop_reason"]
    finish = reply["finish_reason"]
    if reason == "end_turn" and finish == "stop":
        return
    if reason == "max_tokens" and finish in ("length", "max_tokens"):
        return
    raise ValueError("unresolved service stop")
~~~

Choose the mapping from trusted service configuration. If the field instead names a matched delimiter, verify it against the configured stops and the service log. Even the literal string `max_tokens` can be a delimiter. Hold if you cannot establish the meaning. Reimport both exports after changing these checks.

Before relying on a collector, send synthetic replies with a trailing newline and distinct Unicode spellings through its export step. Compare the decoded strings with the originals. A job cannot detect trimming or normalization that happened before both copies were saved.

Check that **each task ID stays distinct** through storage and joins. For example, a case-insensitive lookup can merge `Agent` and `agent`, then copy one successful answer into both rows. Stop if the number of distinct storage keys differs from the task count. Use stable IDs such as `case-1` and `case-2`. Confirm intentional repeats against separate requests in the service log. Different task IDs count separately, even when the prompt and system message match.

### Check which model answered

An export can accidentally include replies from an earlier deployment during a rollout. Preserve the service's top-level `model` and `system_fingerprint` values on each response when available. QuantCheck checks each field across the selected build. A change or partial coverage stops the run with exit 2 and `mixed_service_identity`, even when every answer is correct. For each field, use one exact printable string without outer whitespace or leave it unavailable on every row. Missing and null both mean unavailable.

To catch an export entirely from the wrong deployment, supply the expected model label from your release configuration. For example, using the same task above, run

```sh
printf '%s\n' '{"id":"route","prompt":"Return the queue name BILLING only.","answer":"BILLING","finish_reason":"stop","model":"router-q4","system_fingerprint":"fp-7"}' > rollout.jsonl
python3 harness/text_screen.py --tasks tasks.jsonl --answers rollout.jsonl \
  --expect-model router-q4 --min-passed 1 --save rollout.private.json
python3 harness/text_screen.py --tasks tasks.jsonl --replay rollout.private.json \
  --expect-model router-q4 --min-passed 1
```

`--expect-model` matches the candidate's reported model exactly. A different or missing value returns exit 2 and `unexpected_reported_model`. A successful match adds `reported_model_checked: true` to the JSON. Apply the flag separately when recording the incumbent. Model names and fingerprints may differ between builds. Without this flag an entirely unlabeled export can still be graded. Do not add a model label that the service did not report.

Service labels are claims. They cannot establish which weights ran, detect a change behind a stable alias or prove the decoding and template. Keep comparable settings fixed yourself. Only compare imports to imports. For live GGUF comparisons, the tool also requires matching tokenizer metadata, measured prompt lengths, server binary, template and generation settings. A changed runtime may deserve its own experiment.

### Verify the build and the export

`compare_fp16` writes several builds into one `answers.jsonl`. A regression job can accidentally select the reference twice. With `--fail-on-regression`, reusing the same build label from a byte-identical export returns exit 2 and `same_export_build`, including on replay. Distinct labels can legitimately tie. Descriptive comparisons, unlabeled imports and separate exports with the same label remain supported.

To detect the wrong candidate among several labels, keep the **expected** labels in trusted job configuration. Keep the original report in protected storage. The example assumes the same task file was used with `--prompts`, the approved pair is `fp16` and `q2_K`, and the job supplies `SELECTED_BUILD` separately. Run from the repository root with fresh output paths.

```sh
(
set -eu
DIGEST=$(python3 -c 'import json; print(json.load(open("trusted/report.json"))["answers_sha256"])')
python3 harness/text_screen.py --tasks tasks.jsonl --answers compare-report/answers.jsonl \
  --build fp16 --expect-build fp16 --expect-answers-sha256 "$DIGEST" --save reference.private.json
python3 harness/text_screen.py --tasks tasks.jsonl --answers compare-report/answers.jsonl \
  --build "$SELECTED_BUILD" --expect-build q2_K --expect-answers-sha256 "$DIGEST" \
  --baseline reference.private.json --fail-on-regression --save candidate.private.json --junit gate.xml
)
```

For a replay, replace `--answers FILE --build LABEL` with `--replay candidate.private.json`, retain the expected values and choose fresh output paths. Successful checks add `build_label_checked` and `answers_digest_checked` to the JSON, including when a grading rule fails. Wrong or missing labels and digest mismatches stop the run before it writes either output. Repeating a value option with conflicting settings also stops the run.

`--expect-answers-sha256` takes 64 lowercase hexadecimal characters. It covers the **whole original file**, including other builds, whitespace, order and line endings. Older reports may lack this field. Use a digest retained from a trusted copy of that export. Computing it from an unverified candidate at check time defeats the check. A file digest alone cannot tell builds apart, and a changed file can evade the automatic reuse check. A replay compares the digest stored in the private record without rereading the export. Protect the private record and the job configuration. These checks cannot authenticate the labels or model weights.

### Upgrade existing imports

For a new release check, use the original service exports for **both** builds. If you have just one export and the other build's old decision, XML or private replay record, recover the missing export or collect a new pair. A candidate-only minimum can pass while losing a previously successful task. A receipt confirms a past decision without grading it again.

Select both builds again if they share a single original export. Private imports use v4 and retain digests for the file and available labels. Earlier v4 records can still replay with the same suite and grader. They omit the original choice and native finish reason, so reimport the source file to apply those checks. A different suite or grader gives `different_suite_or_grader` first. With matching hashes, v2 and preview v3 imports give `unsupported_record_reimport_or_rerun`. Keep earlier records for historical reports. Changing a version field cannot recover the missing evidence.

### Verify the reference in a later job

When jobs exchange private records, an older reference can pass its own checksum and still be the wrong file for this release. Candidate expectations apply only to the candidate. Check the downloaded reference first, then use the **new checked copy** as the baseline. Reimport older private imports from their original exports before using this workflow.

This example assumes labelled builds, trusted task and export files, and fresh output paths in a private job directory. Set `TOOL` to the checked-out repository and `SUITE` to the task file. Keep expected labels, original file digests and a positive candidate minimum in protected job settings, separate from artifact selection. The digests match when both builds came from the same export. The reference must pass at least one task to support a regression check.

```sh
(
set -eu
python3 -IB "$TOOL/harness/text_screen.py" --tasks "$SUITE" \
  --replay "$DOWNLOADED_REFERENCE" --expect-build "$REF_LABEL" \
  --expect-answers-sha256 "$REF_DIGEST" --min-passed 1 \
  --save verified.private.json || exit "$?"
python3 -IB "$TOOL/harness/text_screen.py" --tasks "$SUITE" \
  --answers "$CANDIDATE_EXPORT" --build "$SELECTED_BUILD" \
  --expect-build "$EXPECTED_BUILD" --expect-answers-sha256 "$CANDIDATE_DIGEST" \
  --baseline verified.private.json --fail-on-regression --min-passed "$FLOOR" \
  --junit gate.xml
)
```

Stop the job on any nonzero exit, including a failed reference check. A reference below the minimum still writes a private record. Check the exit code before using that record. When a service reports model labels, add the corresponding trusted `--expect-model` value to each command. Protect both private records from changes and keep them out of public artifacts.

## Set a release policy

Keep the incumbent's private record and the task file in trusted storage. Protect them from changes by the candidate. An example team that requires at least 14 successes and no newly failing task could run

```sh
python3 harness/text_screen.py --tasks examples/text/tasks.jsonl \
  --model candidate.gguf --llama-bin /path/to/llama.cpp/bin \
  --baseline current.private.json --fail-on-regression --min-passed 14 \
  --save candidate.private.json --junit gate.xml
```

The number 14 is illustrative. Set limits before viewing results. For critical behaviors use a separate required suite with a floor equal to its size. A recovery cannot cancel a new failure when `--fail-on-regression` is active. `--replay candidate.private.json` regrades saved answers instead of generating them again. Repeat a surprising result on the same build before attributing it to quantization.

A regression check protects previously passing tasks. If the baseline passed none,
`--fail-on-regression` stops with exit 2 and `no_passing_baseline_tasks` before
generation. Check the baseline, task format and token limits. To evaluate a
recovery against an absolute requirement, omit that flag and use `--min-passed`
with a positive floor. A baseline comparison alone remains descriptive.

| Exit | Meaning |
|---|---|
| 0 | Measurement completed. Any explicitly configured limits were met. |
| 1 | A configured minimum or regression rule failed. |
| 2 | Input, evidence, comparability or output error. No valid decision. |
| 3 | The server run did not finish correctly. No valid decision. |

CI should treat **every nonzero exit** as a stop. Retain the aggregate JSON, the tool revision and the release decision. JUnit reports policy failures by task number. An observed task failure outside the configured policy appears as skipped. Review any incomplete run even if no JUnit file was created.

## Data and limitations

Standard output contains aggregate counts. Failure counts overlap when a reply breaks multiple rules. JUnit uses ordinal task numbers and fixed reason codes. The optional private record contains task IDs, model answers, hashes, supplied token counts and runtime details. Replay and baseline checks validate these counts again. Reimport original exports or rerun the model for records created before the stricter metadata checks. Keep it out of shared logs, commits and artifacts. It is self-checking. A party that can edit it can also recompute the checksum. Use a fresh destination for every run.

These 16 examples are original diagnostic tasks. They have no calibrated cutoff, do not measure broad chat quality or safety, and have no connection to the paper's seven code-model findings. Check the answers with a domain reviewer before changing a deployed model.
