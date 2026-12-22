# The first check of one model

`quantcheck quick` asks one model 20 short tasks and shows which ones fail. The model is on a server that already
runs, or in one GGUF file. You need no task file.

**Not yet tried on real models.** All output on this page comes from a stand-in server with made-up answers. See
[Real runs](#real-runs).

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
Measured: 6 of 20 tasks passed (pack smoke).

Failed tasks:
  fruit-color      failed rules: excludes   looks for: empty_answer, garbled_text, repetition
  next-day         failed rules: excludes   looks for: repetition, empty_answer
  count-to-five    failed rules: empty_answer   looks for: repetition
  say-marble       failed rules: truncated, excludes, max_words   looks for: repetition, copying
  snow-color-es    failed rules: empty_answer   looks for: wrong_language
  black-opposite   failed rules: truncated, excludes, max_words   looks for: wrong_language, empty_answer
  france-capital   failed rules: excludes   looks for: special_tokens
  home-planet      failed rules: excludes   looks for: special_tokens, empty_answer
  pick-fruit       failed rules: excludes   looks for: instruction_ignored
  own-name         failed rules: excludes   looks for: system_ignored, empty_answer
  weekdays         failed rules: truncated, excludes, max_words   looks for: cut_off, repetition
  copy-count       failed rules: truncated, max_words   looks for: cut_off
  birds-left       failed rules: empty_answer   looks for: arithmetic
  copy-list        failed rules: empty_answer   looks for: copying, cut_off
The rules say what was wrong. After "looks for" stands what the task was written to find.

Limits: at least 20 of 20 tasks must pass (the default of this pack, change it with --min-passed). With these limits the result is flagged.
This default is a guess. The expectation that a healthy small model passes the smoke pack is not yet tested on real models.

<!-- quantcheck.card.v1 begin -->
### QuantCheck: saved answers against a task file

**Measured: 6 of 20 tasks passed.**

With the limits given as options for this card (minimum passed: 20, stop on a newly failed task: no), the result is flagged, failed gates: below_minimum. The saved record holds no limits.

| Fact | Value |
| --- | --- |
| Tool | [QuantCheck](https://github.com/aditi-p31/quantcheck), version not recorded |
| Recorded at | not recorded |
| Tasks passed | 6 |
| Tasks failed | 14 |
| Tasks | 20 |
| Baseline | none given |
| Limit given for this card: minimum passed | 20 |
| Limit given for this card: stop on a newly failed task | no |
| Source of the answers | imported |
| SHA-256 of the answers file | `a4ed0ddce1caf0dc434086fb406f3fca330c4617b09eabb61fe29b444cac65d4` |
| SHA-256 of the task file | `268d2846849d88dcff5918ef0cbdc62040523719ae2e4e14778a916500a1bd8c` |
| SHA-256 of the grader | `4642a60e603db60cd99b6b24d32b5ff5cb2ca0beef384941a4c6ed4685a9a163` |
| Saved result | record of quantcheck text --save, SHA-256 `f2eedd72a2ae42db6b501f2ede7fa0f929882ef8a28958bdccbd2bee5efcbe6b` |

Check this block against the saved result: `quantcheck card --check CARD.md --tasks TASKS.jsonl --min-passed 20 RECORD.json`
How to get this command: https://github.com/aditi-p31/quantcheck/blob/main/docs/card.md

One set of saved answers. The record does not show how or where they were made. This is not a certification, and it says nothing about other files or other settings.
<!-- quantcheck.card.v1 end -->

Files: second/record.private.json holds the answers (private), second/card.md the card.
Check the card: quantcheck card --check second/card.md --tasks builtin:smoke --min-passed 20 second/record.private.json

Next:
  quantcheck compare --help   a GGUF build against its full-precision file (needs llama.cpp)
  quantcheck screen --help    15 code tasks on one Ollama tag (needs Ollama and EvalPlus)
  quantcheck sweep --help     the same tasks on many builds, in one table
This run does not show how good the model is, or that it is fit for your use. Passing means only that these easy tasks gave the expected answers.
It is about the answers of this server now. The model file behind it was not checked.
```

The exit code was 1. For a stand-in with the right answers the output begins like this, and the exit code was 0:

```text
Measured: 20 of 20 tasks passed (pack smoke).

Limits: at least 20 of 20 tasks must pass (the default of this pack, change it with --min-passed). With these limits the result is within_limits.
This default is a guess. The expectation that a healthy small model passes the smoke pack is not yet tested on real models.
```

The order is always the same:

1. The measured count.
2. The failed tasks, with the names of the failed rules and what the task was written to find. `--show-answers` adds
   the prompt and the answer of each failed task.
3. The limits of this run and the result with them.
4. The [card](card.md), a short text that you can publish.
5. The files, the command that checks the card, what you can run next, and what this run does not show.

Progress lines and problems go to stderr.

## Limits and exit codes

With the pack `smoke`, every task must pass. This default is a guess and not yet tested on real models, and the output says
so. One missed task is enough for `flagged`, so read the failed task before you call a model broken. Change the limit with
`--min-passed N`. With another pack or your own tasks
there is no limit until you give one. Then the output has counts and no result, and the exit code is 0.

`--baseline RECORD` takes the `record.private.json` of an earlier run with the same tasks. The run is then flagged if a
task fails that passed there. With `--baseline` the limit of the pack is not used. Add `--min-passed` if you want both. A
record of a server and a record of a GGUF file cannot be compared.

| Exit | Meaning |
|---|---|
| 0 | within the limits, or no limits |
| 1 | flagged |
| 2 | no result: an option cannot be used, there is no server, or the run stopped. stderr says why |
| 3 | `llama-server` failed, only with `--gguf` |
| 130 | stopped with Ctrl-C |

These are the codes of `quantcheck text`.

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

The name comes from the port only. Another program can use the same port. None of these programs was run with
`quantcheck quick`. The settings of a server, such as `OLLAMA_HOST`, are not read.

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
tasks are sent to that server. Plain http to another machine is refused unless you add `--allow-http`.

## Settings

Each request asks for temperature 0, seed 42 and at most 96 tokens. A server can ignore these. 96 is lower than the 128
of `quantcheck endpoint`. In one of our runs Ollama 0.40.25 sent an error and no text when a model repeated one token, and
with a limit of 99 it sent the answer, which then counted as failed. Change the limit with `--max-tokens`. The
[command guide](cli.md#ask-a-running-server) says more about servers, settings and answers.

A model that reasons first can use up this limit before it writes any text. Then its answers are empty and its tasks fail,
although the model may work. The output has a note in that case. Try a larger `--max-tokens`.

## What this does not show

- How good the model is, or that it is fit for your use. The tasks are easy.
- Which model file is behind a server. Use `--gguf` for that.
- What the next run gives. An answer can depend on what the server was asked before.

## Real runs

None has been made yet. The tests ran on macOS on 2026-12-22 with Python 3.9.6 and 3.12.13, with made-up answers.
Linux and Windows were not tried.
