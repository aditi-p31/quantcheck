# quantcheck quick in detail

The [short guide](quick.md) is enough for a first check. This page has every option, file, exit code and limit.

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

The short result is the default. It has the count and the result with the limits that decide it, up to 5 failed tasks, the signs that
were found, and what to do next:

- For a pack, a failed task is shown with the start of its question and of the answer. For a task with a system message, the system
  message is shown in place of the question. Up to 5 tasks are shown, 3 if the result is OK, and with other problems or answers first. One
  and the same answer comes at most 3 times. For `translation`, the table uses the task ID because captions can share the same instructions.
  For `translation` or an unedited subset exported from it, `--show-answers` includes the system instruction for each
  failure and keeps translated text readable where the terminal supports it. Control characters are escaped.
- For your own tasks (`--tasks`), a failed task is shown as a number, such as `task_003`, and never with its prompt, its answer or its
  ID. Up to 5 are shown.
- With `--baseline`, only the newly failed tasks are listed if there are any, and one line counts the others.
- If all tasks with a system message failed and most of the others passed, one line says that the model may not see system messages.
- `--show-answers` prints every failed task with its prompt and its whole answer in place of the table.
- After a pass, the last line is the command for the next build. If the address of your server has a longer path than `/v1`, it says
  `--base-url URL`, because such a path can hold a key and a log can be public.

These are the words for the failed rules. If several rules failed, the table of a pack shows only the word that comes first here:

| On the screen | Rule |
|---|---|
| empty | `empty_answer` |
| not text | `invalid_answer` |
| invalid JSON | `invalid_json` |
| wrong JSON | `json_equals` |
| wrong answer | `exact`, `raw_one_of`, `contains` |
| wrong list | `bullet_count` |
| wrong lines | `line_count` |
| cut off | `truncated` |
| no normal end | `invalid_finish` |
| too long | `max_words` |
| unwanted text | `excludes` |

`--details` prints everything that was measured. It changes only the screen. This is the output with it for a stand-in that gives
broken answers. The command was
`quantcheck quick --base-url http://127.0.0.1:18080/v1 --model demo:q2_k --out-dir second --details`:

```text
Model asked for: demo:q2_k. Run started 2026-12-22T15:38:20Z with QuantCheck 3.7.0. This line is not part of the checked block.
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

To see the prompts and the answers, add --show-answers and a new --out-dir. truncated: the answer hit the token limit. empty_answer: the answer has no text. excludes: an unwanted text is there. max_words: the answer has too many words.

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

The exit code was 1. For a stand-in with the right answers the output with `--details` begins like this, and the exit code was 0:

```text
Model asked for: demo:q8_0. Run started 2026-12-22T15:38:21Z with QuantCheck 3.7.0. This line is not part of the checked block.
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

The order with `--details` is always the same:

1. The model name as you gave it, or the file name, the start of the run in UTC and the version of QuantCheck. The same line is
   above the card in `card.md`. It is not a part of the block that `quantcheck card --check` reads.
2. The measured count.
3. The failed tasks, with the names of the failed rules. `--show-answers` adds the prompt and the answer of each failed
   task, and what the task was written to find, whatever its answer was. Without it one line names this option and says what
   the rule names mean.
4. What the answers show: how many are empty, at the token limit, without a finish reason, identical, repeating, with chat format markers or with a
   thinking block, and how many tasks with a system message failed. If there is none of these, one line says so.
   [The packs guide](packs-reference.md#signs) defines each sign. No sign changes the result.
5. The limits of this run and the result with them.
6. The [card](card.md), a short text that you can publish.
7. The files, the command that checks the card, what you can run next, and what this run does not show.

Progress lines and problems go to stderr. Without `--details` these lines are left out there, because every run can have them: what
the server says about itself, not verified, that the model file behind the server was not checked, and answers for which the server
gave no number of tokens. The first two are also in `answers.jsonl.run.json`.

## Limits and exit codes

With the pack `smoke`, 17 of the 22 tasks must pass. That is 80 percent, rounded down. With `--details` the output prints the
[real figures](packs-reference.md#what-the-smoke-pack-saw-in-a-real-run) behind this limit. They come from two unchanged builds of one
model family, which are too few to call the limit settled. So read the failed tasks and the signs before you call a model
broken, and also if the result is `within_limits`. Change the limit with `--min-passed N`.

With `format`, [`translation`](packs-reference.md#pack-translation) or your own tasks there is no limit until you give one. Then the output has counts and no result, and the
exit code is 0.

`--baseline RECORD` takes the `record.private.json` of an earlier run with the same tasks. The run is then flagged if a
task fails that passed there. The record must be about the same version of the pack. If it is not, the command says so before
it asks anything. Then ask the old build again. If the server sends the old replies again, with the same reply ids, there is no
result and the exit code is 2, because nothing was tested. A cache can do that. With `--baseline` the limit of the pack is not used. Add `--min-passed` if you want both. A
record of a server and a record of a GGUF file cannot be compared.

`--max-newly-failed N` goes with `--baseline`. The run is then flagged only if more than N tasks newly failed. Without it N is 0. It
is for a team that accepts a small loss: in our real runs each lower quantization level was flagged for one newly failed task
of 22. A small number of newly failed tasks can still be the ones that matter to you, so read their names.

`--min-system-passed N` flags the run if fewer than N of the tasks with a system message passed. The pack `smoke` has 3 of
them. In a real run on 2026-12-22 a dropped system message failed these three and no other task, so 19 of 22 passed and the
default limit did not catch it. With 1 as the value, a run in which all tasks with a system message fail is flagged, and that
run was flagged too:

```sh
quantcheck quick --model NAME --min-system-passed 1
```

It is off unless you give it. The [packs guide](packs-reference.md#pack-smoke) says why. If it is off, all these tasks failed and most of the others passed, one line says how to turn it on. A task file without a system message refuses it.

**Which limit gives which exit code.** This holds for `quick` and `sweep`:

- `--min-passed`, `--baseline` and the default limit of the pack are limits of the text screen, `quantcheck text`. Its report
  decides about them, and the names of its gates are `below_minimum` and `new_failure`.
- `--min-system-passed` is a limit of this package. The text screen, the record and the card know nothing of it. `quick` and
  `sweep` count the tasks themselves, and the name of the gate is `below_minimum_system`. It can turn exit 0 into 1. It never
  turns another code into 0.
- `--max-newly-failed` is a limit of this package too. If N is not 0 and no more than N tasks newly failed, `quick` and `sweep` leave
  out the gate `new_failure`. So it can turn exit 1 into 0. The card then says that it has no limit for newly failed tasks.

| Exit | Meaning |
|---|---|
| 0 | within all limits, or no limits |
| 1 | flagged by the text screen, or below `--min-system-passed` |
| 2 | no result: an option cannot be used, there is no server, or the run stopped. stderr says why |
| 3 | `llama-server` failed, only with `--gguf` |
| 130 | stopped with Ctrl-C |

Without `--min-system-passed` and `--max-newly-failed` these are the codes of `quantcheck text`.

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
[command guide](cli-reference.md#files-on-the-hugging-face-hub) describes. The record then has the SHA-256 of the model file. A
record of a server has none.

These options are only for a server and are refused with `--gguf`: `--seed`, `--temperature`, `--no-seed`, `--strip-thinking`, `--allow-http`, `--key-header`,
`--max-tokens-field` and `--timeout`.

The file needs a chat template inside. A base model often has none. Then serve it with a template of your own and use
`--base-url`. Before the program starts, `quick` looks at the file. It says if the file is missing, empty, a Git LFS pointer,
not a GGUF file, or ends inside its own header, and exits 2. One line on stderr says that the run starts. Nothing more is printed
until all answers are there.

## If there is no result

The last line says why. A reason of the text screen has a code at its end. These can come up:

| Code | Meaning | What to do |
|---|---|---|
| `check_inputs_or_output` | a file could not be read or written, or `llama-server` could not be started or gave a reply in an unknown form | check the disk and the file, and that `llama-server` runs on this machine |
| `server_failure` | `llama-server` ended or did not get ready with this file, or failed during the run | start `llama-server -m FILE` by hand and read its last lines |
| `missing_chat_template` | the file has no chat template, which can be normal for a base model | serve the model with a template of your own and use its address |
| `expected_single_gguf` | one part of a split model, or no tensors | join the parts with `llama-gguf-split --merge`, or serve the model |
| `missing_tokenizer` | the file has no tokenizer that can be read | use a file with a complete tokenizer |
| `missing_llama_server` | `llama-server` is not found | install llama.cpp, or name its folder with `--llama-bin` |
| `served_template_changed` | `llama-server` used another chat template than the one in the file | unset variables such as `LLAMA_ARG_CHAT_TEMPLATE` |
| `runtime_or_model_changed` | the file or the program changed during the run | run it again when nothing writes to them |
| `insufficient_context` | a prompt and its answer do not fit into the context | a smaller `--max-tokens` or shorter tasks |
| `different_suite_or_grader` | a record is about other tasks, another version of the pack or another grader | ask the old build again |
| `incompatible_live_inputs` | two GGUF files have another chat template or tokenizer, or another `llama-server` or `--max-tokens` was used | use a baseline that was made with the same ones |
| `incompatible_sources` | a record of a server and one of a GGUF file cannot be compared | use a baseline of the same kind |
| `no_passing_baseline_tasks` | no task passed in the baseline | use another baseline |

If a file did not load and is shorter than the tensors in its header need, the reason says so. A failed load alone does not
show that a file is broken. Other codes are explained in the message itself.

## Files

The run writes a new folder, `quantcheck-quick-TIME` or the one from `--out-dir`:

| File | Content |
|---|---|
| `record.private.json` | the record of `quantcheck text --save`, with all answers |
| `card.md` | one line with the model or file name, the start and the version, and below it the card |
| `answers.jsonl`, `answers.jsonl.run.json` | the answers and what the server says about itself. Only for a server |
| `run.json` | only for a GGUF file: the same kind of facts about the run |
| `result_files.json` | only while a run is stopped: the SHA-256 of the `--junit` and `--json` files that it wrote |

`answers.jsonl.partial` is there while the run works or if it stopped. `--junit` and `--json` cannot have one of these names in this
folder. The task file and the baseline are read once, at the start.

Which fact is where:

| Fact | Server | GGUF file |
|---|---|---|
| start and end in UTC, version of QuantCheck | `answers.jsonl.run.json` | `run.json` |
| model | the name you asked for and the one in the replies, in `answers.jsonl.run.json` | the file name without folders in `run.json`, the SHA-256 in the record |
| `environment`: version of Python, name and release of the system, type of the machine | `answers.jsonl.run.json` | `run.json` |
| version of the runtime | what the server reports, in `answers.jsonl.run.json` | the first line of `llama-server --version` under `environment`, as the program said it. If it is left out, `left_out` says why |

No host name and no user name is saved.

If a run stops, the last lines say if it can go on, and with which command. If a cause has to be removed first, or if the same
reply can come back, they say that too. With `--out-dir` it is the same command, also with the
same `--junit` and `--json`. `quick` replaces such a file only if the stopped run of this folder wrote it and nobody changed it
since. Without `--out-dir` add the folder that the line names. If no answer was saved, give new names for `--junit` and
`--json`, or delete the old files.

For CI, `--junit FILE` and `--json FILE` write result files. They have no prompts and no answers unless you add
`--include-answers`. The [sweep guide](sweep-reference.md#result-files-for-ci) describes both. If the server does not list the model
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
[command guide](cli-reference.md#ask-a-running-server) says more about servers, settings and answers.

`--seed N` and `--temperature T`, from 0 to 2, change what a server is asked. They do not work with `--gguf`, because the settings of
a file stay fixed. Above temperature 0 `quick` has no default limit, because that limit comes from runs at temperature 0. The card
then names both values.

`--repeat N` asks everything N times, from 1 to 20. `--out-dir` then has a folder for each repeat, `repeat-1` and so on, and
`repeats.json` with the limits. [The sweep reference](sweep-reference.md#ask-one-build-several-times) says how the limits hold and what
equal repeats show.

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

On 2026-12-23 qwen2.5 1.5b instruct Q4_K_M was asked with `--repeat 3 --temperature 0.7` on the same runtime. 19 to 20 of 22 tasks
passed, and one task changed its result. The page of `quantcheck report` was made from this folder.

`--list` was run too. [The packs guide](packs-reference.md#real-runs) has all runs, also those of version 1, and their limits.

The look at a model file before the run was run once on the same day, with `llama-server` of llama.cpp b10434. A Git LFS
pointer, an empty file, a missing file and a file cut inside its header were named before any server started, with exit code 2.
A copy of the 0.5b file cut after its header was named after the server failed to load it, with exit code 3. For the unchanged
0.5b file, `run.json` with the `environment` facts was written, and the check command that `quick` prints gave "equal".

Not run on a real model or a real server:

- another model family, and a model that reasons first.
- a file from the Hugging Face Hub (`hf:`), and any lower quantization level. `sweep` was run on levels made from the Q4_K_M
  file, see the packs guide.
- a hosted server, and any server other than the two in the table.
- `--seed`.
- `--baseline`, `--max-newly-failed` and `--key-header`, and `--strip-thinking` on a model that sends a thinking block.
- a file with an unknown GGUF version, a file without a chat template and a split GGUF file. The messages for the reason codes
  other than `server_failure`. A stopped run that is continued.
- anything on Linux or Windows, and a Python other than 3.9.6.

The tests ran on macOS on 2026-12-22 with Python 3.9.6 and 3.12.13.
