# The first check of one model

`quantcheck quick` asks one model 22 short tasks and shows which ones fail. The model is on a server that already
runs, or in one GGUF file. You need no task file.

All output on this page comes from a stand-in server with made-up answers. The command was also run on small real
models, see [Real runs](#real-runs).

## Start

Install quantcheck as the [command guide](cli.md) describes. Start your model server. Then list its models:

```sh
quantcheck quick --list
```

Each line has the address of a server and the name of a model. Now run the check with one of these names:

```sh
quantcheck quick --model demo:q2_k
```

## What you see

This is the output for a stand-in that gives broken answers. The command was
`quantcheck quick --base-url http://127.0.0.1:18080/v1 --model demo:q2_k --out-dir second`:

```text
Measured: 6 of 22 tasks passed (pack smoke version 2).

Failed tasks:
  fruit-color      failed rules: excludes
  next-day         failed rules: excludes
  count-to-five    failed rules: empty_answer
  say-marble       failed rules: truncated, excludes, max_words
  snow-color-es    failed rules: empty_answer
  black-opposite   failed rules: truncated, excludes, max_words
  france-capital   failed rules: excludes
  home-planet      failed rules: excludes
  pick-fruit       failed rules: excludes
  own-name         failed rules: excludes
  shop-address     failed rules: truncated, excludes, max_words
  last-word        failed rules: truncated, excludes, max_words
  weekdays         failed rules: truncated, excludes, max_words
  copy-count       failed rules: truncated, max_words
  birds-left       failed rules: empty_answer
  copy-list        failed rules: empty_answer

What the answers show, read by quick and not by the grader:
  4 of 22 answers: empty or only white space
  6 of 22 answers: at the token limit (96)
  6 of 22 answers: filled for the most part by one short piece of text that repeats
  6 of 22 answers: with a marker of a chat format or a tokenizer in the text, such as <|im_end|> or [/INST]
  3 of the 3 tasks with a system message failed
  To make this fail the run, give --min-system-passed 1, a limit of quick and sweep, not of the text screen.

Limits: at least 17 of 22 tasks must pass (the default of this pack, change it with --min-passed). With these limits the result is flagged.
The default limit of quick is 80 percent of the tasks, rounded down: 17 of 22.
In real runs of this version, two unchanged builds passed 22 and 19 of 22. Seven runs with a defect made on purpose passed 0 to 11.
This limit does not catch a dropped system message: a run with one passed 19 of 22, as many as the smaller unchanged build. The option --min-system-passed 1 flags it.
The runs were made on 2026-12-22 on one Mac: one model family in two sizes, with Ollama 0.40.25, and the unchanged builds also with llama.cpp b10434.
Two builds of one family are too few to call this limit settled.

<!-- quantcheck.card.v1 begin -->
### QuantCheck: saved answers against a task file

**Measured: 6 of 22 tasks passed.**

With the limits given as options for this card (minimum passed: 17, stop on a newly failed task: no), the result is flagged, failed gates: below_minimum. The saved record holds no limits.

| Fact | Value |
| --- | --- |
| Tool | [QuantCheck](https://github.com/aditi-p31/quantcheck), version not recorded |
| Recorded at | not recorded |
| Tasks passed | 6 |
| Tasks failed | 16 |
| Tasks | 22 |
| Baseline | none given |
| Limit given for this card: minimum passed | 17 |
| Limit given for this card: stop on a newly failed task | no |
| Source of the answers | imported |
| SHA-256 of the answers file | `7d436ad62767fb043c4219e5b2f952df9d5813c9843030a1b8b216c43678ca68` |
| SHA-256 of the task file | `85068797139d8125f9cfe8b7b771a5146fb9146b6ee11e17a42a597236a2dc91` |
| SHA-256 of the grader | `4642a60e603db60cd99b6b24d32b5ff5cb2ca0beef384941a4c6ed4685a9a163` |
| Saved result | record of quantcheck text --save, SHA-256 `0dbca7c93ccc58256a0a8103010830d2cee0adac408c306b92674ee26cff3fb5` |

Check this block against the saved result: `quantcheck card --check CARD.md --tasks TASKS.jsonl --min-passed 17 RECORD.json`
How to get this command: https://github.com/aditi-p31/quantcheck/blob/main/docs/card.md

One set of saved answers. The record does not show how or where they were made. This is not a certification, and it says nothing about other files or other settings.
<!-- quantcheck.card.v1 end -->

Files: second/record.private.json holds the answers (private), second/card.md the card.
Check the card: quantcheck card --check second/card.md --tasks builtin:smoke --min-passed 17 second/record.private.json

Next:
  quantcheck compare --help   a GGUF build against its full-precision file (needs llama.cpp)
  quantcheck screen --help    15 code tasks on one Ollama tag (needs Ollama and EvalPlus)
  quantcheck sweep --help     the same tasks on many builds, in one table
This run does not show how good the model is, or that it is fit for your use. Passing means only that these easy tasks gave the expected answers.
It is about the answers of this server now. The model file behind it was not checked.
```

The exit code was 1. For a stand-in with the right answers the output begins like this, and the exit code was 0:

```text
Measured: 22 of 22 tasks passed (pack smoke version 2).

What the answers show, read by quick and not by the grader:
  None of these signs: empty, at the token limit, without a finish reason, identical, repeating, chat format markers, thinking block, failed task with a system message.

Limits: at least 17 of 22 tasks must pass (the default of this pack, change it with --min-passed). With these limits the result is within_limits.
The default limit of quick is 80 percent of the tasks, rounded down: 17 of 22.
In real runs of this version, two unchanged builds passed 22 and 19 of 22. Seven runs with a defect made on purpose passed 0 to 11.
This limit does not catch a dropped system message: a run with one passed 19 of 22, as many as the smaller unchanged build. The option --min-system-passed 1 flags it.
The runs were made on 2026-12-22 on one Mac: one model family in two sizes, with Ollama 0.40.25, and the unchanged builds also with llama.cpp b10434.
Two builds of one family are too few to call this limit settled.
```

The order is always the same:

1. The measured count.
2. The failed tasks, with the names of the failed rules. `--show-answers` adds the prompt and the answer of each failed
   task, and what the task was written to find, whatever its answer was.
3. What the answers show: how many are empty, at the token limit, without a finish reason, identical, repeating, with chat format markers or with a
   thinking block, and how many tasks with a system message failed. If there is none of these, one line says so.
   [The packs guide](packs.md#signs) defines each sign. No sign changes the result.
4. The limits of this run and the result with them.
5. The [card](card.md), a short text that you can publish.
6. The files, the command that checks the card, what you can run next, and what this run does not show.

Progress lines and problems go to stderr.

## Limits and exit codes

With the pack `smoke`, 17 of the 22 tasks must pass. That is 80 percent, rounded down. The output prints the
[real figures](packs.md#what-the-smoke-pack-saw-in-a-real-run) behind this limit. They come from two unchanged builds of one
model family, which are too few to call the limit settled. So read the failed tasks and the signs before you call a model
broken, and also if the result is `within_limits`. Change the limit with `--min-passed N`.

With another pack or your own tasks there is no limit until you give one. Then the output has counts and no result, and the
exit code is 0.

`--baseline RECORD` takes the `record.private.json` of an earlier run with the same tasks. The run is then flagged if a
task fails that passed there. The record must be about the same version of the pack. If it is not, the command says so before
it asks anything. Then ask the old build again. With `--baseline` the limit of the pack is not used. Add `--min-passed` if you want both. A
record of a server and a record of a GGUF file cannot be compared.

`--min-system-passed N` flags the run if fewer than N of the tasks with a system message passed. The pack `smoke` has 3 of
them. In a real run on 2026-12-22 a dropped system message failed these three and no other task, so 19 of 22 passed and the
default limit did not catch it. With 1 as the value, a run in which all tasks with a system message fail is flagged, and that
run was flagged too:

```sh
quantcheck quick --model NAME --min-system-passed 1
```

It is off unless you give it. The [packs guide](packs.md#pack-smoke) says why. If it is off and all these tasks failed, one line says how to turn it on. A task file without a system message refuses it.

**Which limit gives which exit code.** This holds for `quick` and `sweep`:

- `--min-passed`, `--baseline` and the default limit of the pack are limits of the text screen, `quantcheck text`. Its report
  decides about them, and the names of its gates are `below_minimum` and `new_failure`.
- `--min-system-passed` is a limit of this package. The text screen, the record and the card know nothing of it. `quick` and
  `sweep` count the tasks themselves, and the name of the gate is `below_minimum_system`. It can turn exit 0 into 1. It never
  turns another code into 0.

| Exit | Meaning |
|---|---|
| 0 | within all limits, or no limits |
| 1 | flagged by the text screen, or below `--min-system-passed` |
| 2 | no result: an option cannot be used, there is no server, or the run stopped. stderr says why |
| 3 | `llama-server` failed, only with `--gguf` |
| 130 | stopped with Ctrl-C |

Without `--min-system-passed` these are the codes of `quantcheck text`.

## Which server is used

With `--base-url URL`, only that address is contacted. The address ends in `/v1`, for example
`http://127.0.0.1:11434/v1`.

Without it, the command looks for a server on this machine. It sends one `GET /v1/models` to `127.0.0.1` at each of
these ports, all at the same time, and waits at most 3 seconds. It contacts no other address, uses no proxy, follows no redirect and
sends no key. These are the default ports, as read on 2026-12-22:

| Port | Program | Where the port is stated |
|---|---|---|
| 11434 | Ollama | [FAQ](https://github.com/ollama/ollama/blob/main/docs/faq.mdx) |
| 1234 | LM Studio | [OpenAI compatibility](https://lmstudio.ai/docs/developer/openai-compat) |
| 9931 | llama.cpp server | [server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) |
| 8080 | llama.cpp server before [the change of 2026-10-09](https://github.com/ggml-org/llama.cpp/pull/30159) | [server README of build b10434](https://github.com/ggml-org/llama.cpp/blob/b10434/tools/server/README.md) |
| 8080 | MLX server | [SERVER.md](https://github.com/ml-explore/mlx-lm/blob/main/mlx_lm/SERVER.md) |
| 8080 | LocalAI | [README](https://github.com/mudler/LocalAI/blob/master/README.md) |
| 8000 | vLLM | [quickstart](https://github.com/vllm-project/vllm/blob/main/docs/getting_started/quickstart.md) |
| 1337 | Jan | [API server](https://www.jan.ai/docs/desktop/api-server) |
| 5001 | KoboldCpp | [wiki](https://github.com/LostRuins/koboldcpp/wiki) |
| 5000 | text-generation-webui | [OpenAI API](https://github.com/oobabooga/text-generation-webui/blob/main/docs/12%20-%20OpenAI%20API.md) |

The name comes from the port only. Another program can use the same port. Of these servers only Ollama was run with
`--base-url`, at another port. `llama-server` was run only through `--gguf`. The search itself was tried only with stand-ins. The settings of a server, such as `OLLAMA_HOST`, are not read.

- One server found: the run goes on with it.
- None or several: the command stops, says what it found and what to pass.
- A port that answers with HTTP 401 or 503 is named, but not used.

Without `--model` the command stops and names the models of the server. It does not choose one. If the server gives a
model list and your name is not in it, the command stops too, because some servers answer with another model then.

## One GGUF file in place of a server

```sh
quantcheck quick --gguf my-model.gguf --llama-bin DIR
quantcheck quick --gguf hf:OWNER/REPO/FILE.gguf --llama-bin DIR
```

This runs `quantcheck text --model` with `llama-server` from llama.cpp. `DIR` is its folder. Leave `--llama-bin` out if the
program is on `PATH`. If it is missing, one line says so and what to do. The second form downloads the file first, as the
[command guide](cli.md#files-on-the-hugging-face-hub) describes. The record then has the SHA-256 of the model file. A
record of a server has none.

## Files

The run writes a new folder, `quantcheck-quick-TIME` or the one from `--out-dir`:

| File | Content |
|---|---|
| `record.private.json` | the record of `quantcheck text --save`, with all answers |
| `card.md` | the card |
| `answers.jsonl`, `answers.jsonl.run.json` | the answers and what the server says about itself. Only for a server |

If a run stops, the last lines say if it can go on. Then give the same command with `--out-dir` and the folder, and with new
names for `--junit` and `--json` if you use them.

For CI, `--junit FILE` and `--json FILE` write result files. They have no prompts and no answers unless you add
`--include-answers`. The [sweep guide](sweep.md#result-files-for-ci) describes both. If the server does not list the model
or gives no answers, both files are written too and hold the reason. If an option cannot be used, if no server is found, or
if `--model` is missing, no file is written.

## A server with a key

Put the key in an environment variable and give the name of the variable:

```sh
quantcheck quick --base-url https://YOUR-SERVER/v1 --key-env MY_KEY --model NAME
```

`--key-env` needs `--base-url`, so the key goes only to an address that you named. The key is not printed or saved. The
tasks are sent to that server. Plain http to another machine is refused unless you add `--allow-http`. If the key is given in
place of the model name or of a file name, the command stops before it sends or writes anything. A key of fewer than 16
characters is not searched for.

The key is sent as `Authorization: Bearer KEY`. For a server that wants it in another header, give the name of that header:

```sh
quantcheck quick --base-url https://YOUR-SERVER/v1 --key-env MY_KEY --key-header api-key --model NAME
```

The key is then sent in that header as it is, without the word `Bearer`, and no `Authorization` header is sent.

Some servers refuse `max_tokens` and ask for `max_completion_tokens`. The message says so then. Add
`--max-tokens-field max_completion_tokens`. The name goes into `answers.jsonl.run.json`.

Both options were tried only with stand-in servers, not with a hosted server.

## Models that reason first

Some models write a thinking block before the answer. Without an option it is a part of the answer, so most tasks fail. The
output then says how many answers have a thinking block at the start, or a `</think>` without its start, and what to try:

```sh
quantcheck quick --model NAME --strip-thinking --max-tokens 2000 --out-dir NEW-FOLDER
```

`--strip-thinking` removes one thinking block at the start of each answer, and the white space after it, before the answer is
saved. It is off unless you give it. These forms are known:

| Start | End | Where it was read on 2026-12-22 |
|---|---|---|
| `<think>` | `</think>` | [vLLM](https://github.com/vllm-project/vllm/blob/main/docs/features/reasoning_outputs.md), [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md), [Qwen3](https://huggingface.co/Qwen/Qwen3-0.6B) |
| none | `</think>` | [QwQ-32B](https://huggingface.co/Qwen/QwQ-32B): the start can be in the chat template and is then missing in the answer |
| `[THINK]` | `[/THINK]` | [Magistral Small](https://huggingface.co/mistralai/Magistral-Small-2509) |
| `<seed:think>` | `</seed:think>` | [Seed-OSS](https://huggingface.co/ByteDance-Seed/Seed-OSS-36B-Instruct) |
| `<\|START_THINKING\|>` | `<\|END_THINKING\|>` | [tests of llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tests/test-chat.cpp) |
| `<\|channel>thought` | `<channel\|>` | [Gemma](https://ai.google.dev/gemma/docs/capabilities/thinking) |
| `<\|channel\|>analysis<\|message\|>` | `<\|end\|><\|start\|>assistant<\|channel\|>final<\|message\|>` | [harmony format](https://github.com/openai/harmony/blob/main/docs/format.md) |

Many servers take the block out themselves and send it in a field of its own. It is `reasoning_content` in the
[llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) and `reasoning` in
[vLLM](https://github.com/vllm-project/vllm/blob/main/docs/features/reasoning_outputs.md) and
[Ollama](https://github.com/ollama/ollama/blob/main/openai/openai.go). The answer is then clean without the option. With the
option this field is left out of the saved answers too.

What you should know:

- **All text before a `</think>` without its start is taken as the block, whatever it is.** This is needed for models such as
  QwQ-32B. If an answer has this tag for another reason, a part of the real answer is removed too, and a run can pass or an
  answer can become empty because of it.
- One line of the output says how many answers were changed, in how many of them the start was missing, how many are empty
  after it, and how many replies lost such a field. These numbers are in `answers.jsonl.run.json` under `thinking_removed`. The
  file of `--json` has the first and the last. In `answers.jsonl` each changed row says under
  `collected.thinking_removed` which form it was and how many characters were removed. The removed text is not kept.
- The record of `quantcheck text` and the card have no place for this. They do not say that answers were changed. Say it
  yourself if you publish the card.
- A block without an end stays in the answer, because nothing shows where the answer begins. This happens if the token limit
  ends the block. Try a larger `--max-tokens`.
- Only one block is removed. If a model writes several, the answer still starts with one.
- Use the same setting for a baseline.
- It works only for a server and not with `--gguf`, because there `quantcheck text` asks the model and scores the answer itself.

**No real model that reasons first has been run.** The option was tested with stand-in servers only.

## Settings

Each request asks for temperature 0, seed 42 and at most 96 tokens. A server can ignore these. 96 is lower than the 128
of `quantcheck endpoint`. In one of our runs Ollama 0.40.25 sent an error and no text when a model repeated one token, and
with a limit of 99 it sent the answer, which then counted as failed. Change the limit with `--max-tokens`. The
[command guide](cli.md#ask-a-running-server) says more about servers, settings and answers.

A model that reasons first can use up this limit before it writes any text. Then its answers are empty and its tasks fail,
although the model may work. The output has a note in that case. See [Models that reason first](#models-that-reason-first).

## What this does not show

- How good the model is, or that it is fit for your use. The tasks are easy.
- Which model file is behind a server. Use `--gguf` for that.
- What the next run gives. An answer can depend on what the server was asked before.

## Real runs

On 2026-12-22 `quick` was run on one Mac (Apple silicon) with version 2 of the pack `smoke` (22 tasks) and Python 3.9.6. The
model was qwen2.5-coder instruct Q4_K_M in two sizes.

| What was asked | Runtime | Passed | Exit |
|---|---|---|---|
| 1.5b, unchanged | Ollama 0.40.25 | 22 of 22 | 0 |
| 0.5b, unchanged, with `--show-answers`, `--json` and `--junit` | Ollama 0.40.25 | 19 of 22 | 0 |
| 1.5b, system message dropped by a helper | Ollama 0.40.25 | 19 of 22 | 0, with the hint |
| the same with `--min-system-passed 1` | Ollama 0.40.25 | 19 of 22 | 1 |
| 1.5b, 8 MiB of random bytes written into a copy of the file | Ollama 0.40.25 | 0 of 22 | 1 |
| 1.5b, unchanged file with `--gguf`, `--json` and `--junit` | `llama-server` of llama.cpp b10434 | 22 of 22 | 0 |
| 0.5b, unchanged, with `--strip-thinking`. The model sent no thinking block and no answer changed | Ollama 0.40.25 | 19 of 22 | 0 |
| 0.5b, unchanged, with `--max-tokens-field max_completion_tokens`. The server accepted the field | Ollama 0.40.25 | 19 of 22 | 0 |

`--list` was run too. [The packs guide](packs.md#real-runs) has all runs, also those of version 1, and their limits.

Not run on a real model or a real server:

- another model family, and a model that reasons first.
- a file from the Hugging Face Hub (`hf:`), and any lower quantization level. `sweep` was run on levels made from the Q4_K_M
  file, see the packs guide.
- a hosted server, and any server other than the two in the table.
- `--baseline` and `--key-header`, and `--strip-thinking` on a model that sends a thinking block.
- anything on Linux or Windows, and a Python other than 3.9.6.

The tests ran on macOS on 2026-12-22 with Python 3.9.6 and 3.12.13.
