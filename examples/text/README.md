# A functional check for one chat model

Use this when you have a GGUF or answers exported from your own service. The command runs locally on Python 3.9+ with the standard library. It never executes generated answers. The GGUF path needs a trusted local build of llama.cpp. It needs neither a reference model nor a corpus.

## Try the failure case offline

Run from the repository root.

```sh
python3 examples/text/demo.py
```

Two synthetic builds each solve two of three tasks. The second fixes a structured reply and breaks routing. The demo runs the same command a release job would run, verifies the gate returned 1 and exits 0 when it reproduces the expected change.

## Test a GGUF

Start with [16 short text tasks in five languages](tasks.jsonl). Replace these examples with representative tasks from your product before using a threshold to make a release decision. [The rule guide](CONTRACT.md) explains the seven checks and their limits.

```sh
python3 harness/text_screen.py --tasks examples/text/tasks.jsonl \
  --model current.gguf --llama-bin /path/to/llama.cpp/bin \
  --save current.private.json
```

The default command reports counts without enforcing a threshold. A private save is optional. The runner loads one file on a loopback-only llama-server with one slot, a temporary access key and the embedded chat template. It requests greedy decoding with seed 42, 4,096 context tokens, a 128-token limit, and prompt caching disabled. Set `--max-tokens` before collecting a baseline. A truncated reply fails even if the partial content matches.

Some llama.cpp builds, including b10434 with Qwen2.5, omit one final LF when reporting the template. The screen permits that exact difference. It pins the embedded template with the tokenizer metadata and the exact served template separately. Switching between the two served forms requires a fresh baseline. The binary digest covers the executable, so keep dynamically linked libraries fixed too.

## Test your own service without moving data

Use `--answers responses.jsonl` instead of `--model`. Export one record per task in any order. The ID, prompt and optional system message must agree exactly with the task file. Supply the final assistant text and the actual finish reason. Never replace a missing response with a guessed answer. Here is a complete one-task example.

```sh
printf '%s\n' '{"id":"route","prompt":"Return the queue name BILLING only.","checks":{"exact":"BILLING"}}' > tasks.jsonl
printf '%s\n' '{"id":"route","prompt":"Return the queue name BILLING only.","answer":"BILLING","finish_reason":"stop"}' > responses.jsonl
python3 harness/text_screen.py --tasks tasks.jsonl --answers responses.jsonl --min-passed 1
```

A supplied `role` must be `assistant`. Refusals, tool or function calls, and truncated inputs invalidate the run. Optional `prompt_tokens`, `completion_tokens` and `total_tokens` can appear on each row or in `usage`. Counts must agree with one another and with the response. A nonempty reply cannot have zero completion tokens.

Valid finish reasons are `stop`, `length` and `max_tokens`. The last two indicate a length stop. To score the normal output of [compare_fp16](../../README.md#checking-any-gguf-before-you-ship), pass the task file to its `--prompts` option, then give this command the same file through `--tasks`, plus `--answers compare-report/answers.jsonl --build BUILD_LABEL`. The comparison tool's prompt heuristics and these task rules are separate.

Imported logs provide no independent proof of server identity, decoding, or template. Hold those fixed yourself. Only compare imports to imports. For live GGUF comparisons, the tool also requires matching tokenizer metadata, measured prompt lengths, server binary, template and generation settings. A changed runtime may deserve its own experiment.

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
