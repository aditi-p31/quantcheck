# Command reference

All commands in detail. New here? Start with the [short guide](cli.md).

## Install

Install with `python3 -m pip install llm-quantcheck`. The command is `quantcheck`. The longer name
`llm-quantcheck` runs the same program. Python 3.9 or newer is needed and nothing else.
If the command `quantcheck` is not found, run `python3 -m llm_quantcheck` in its place.

To install from a checkout of the repository, on macOS or Linux:

```sh
git clone https://github.com/aditi-p31/quantcheck && cd quantcheck
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/quantcheck demo
```

An install from a checkout downloads the build tool hatchling. For a machine without network, run
`python3 -m pip wheel --no-deps -w dist .` in a checkout elsewhere, copy the file from `dist`, and install it there with
`python3 -m pip install --no-index FILE.whl`.

The package name is `llm-quantcheck`. The PyPI package named `quantcheck` is a different project.
If both are installed, use the `llm-quantcheck` command to be sure you run this one.

Start with `quantcheck demo`, then `quantcheck doctor`. The doctor lists what is ready on
your machine, what each sub-command needs, and one fix for each missing part. It contacts only a local Ollama server and the
[ports on 127.0.0.1 that `quick` tries](quick-reference.md#which-server-is-used). `quantcheck quick --list` shows the models of a
running server.

## Sub-commands

Most of them run a script from this repository without changing it. Arguments, stdout and exit
codes are the same. One addition is that `compare` and `text --model` also accept files on the
Hugging Face Hub, see below. Hints from the command itself go to stderr. `quantcheck <sub-command> --help`
shows the options. With a wrong number of arguments, `convert-chat` and `check-exports` print
their usage to stderr and exit 2 without running the script.

| Command | Script in a checkout | Needs |
|---|---|---|
| `quantcheck demo` | the saved answers of a real model, before and after its file was damaged on purpose, scored by `harness/text_screen.py` | nothing |
| `quantcheck demo text` | `examples/text/demo.py` | nothing |
| `quantcheck demo code` | `harness/intoto.py verify-run examples/intoto/qwen2.5-coder-3b-instruct-q2_K` | nothing |
| `quantcheck demo ci` | `examples/text/ci/demo.py` | nothing |
| `quantcheck verify DIR` | `harness/intoto.py verify-run DIR` | nothing |
| `quantcheck digests` | `harness/check_digests.py` | nothing |
| `quantcheck text --answers` | `harness/text_screen.py --answers` | nothing |
| `quantcheck text --model` | `harness/text_screen.py --model` | llama-server |
| `quantcheck convert-chat` | `examples/text/from_chat.py` | nothing |
| `quantcheck check-exports` | `examples/text/ci/check.py` | QC_ settings, see --help |
| `quantcheck review` | `examples/ci/review.py` | QC_ settings, see --help |
| `quantcheck compare` | `harness/compare_fp16.py` | llama-perplexity, and llama-server for `--prompts` |
| `quantcheck screen` | `harness/screen_intoto.py` | Ollama and EvalPlus 0.3.1 |
| `quantcheck endpoint` | none, new in the package. It then runs `harness/text_screen.py --answers` | a running OpenAI-compatible server |
| `quantcheck hub ls` | none, new in the package | a network connection |
| `quantcheck fetch` | none, new in the package | a network connection |
| `quantcheck card` | none, new in the package. It first runs `harness/intoto.py verify-run` or `harness/text_screen.py --replay` | nothing |
| `quantcheck doctor` | none, new in the package | nothing |
| `quantcheck packs` | none, new in the package | nothing |
| `quantcheck quick` | asks a server or one GGUF, then runs `harness/text_screen.py` | a running server, or llama-server |
| `quantcheck sweep` | the same for many targets | running servers, or llama-server |
| `quantcheck tools` | none, new in the package. [The guide](tools.md) | a running OpenAI-compatible server |
| `quantcheck report` | none, new in the package. [The guide](report.md) | the folder of a `quick` run or of a sweep |
| `quantcheck label` | none, new in the package. [The guide](label.md) | the folder of a sweep, or answers that you saved earlier |

`quantcheck verify-run` is another spelling of `quantcheck verify`.

## First check of a model

`quantcheck quick --model NAME` asks a model on a running server 22 bundled tasks and shows which ones fail. It looks for the
server on this machine, or takes its address with `--base-url`. [The quick reference](quick-reference.md) has the output and all options.

`quantcheck sweep MANIFEST --out-dir FOLDER` does the same for many builds and writes one table. A baseline build,
result files for CI and a check of the finished folder are in [the sweep reference](sweep-reference.md). [The CI guide](ci.md) has
examples for GitLab CI and Jenkins.

The bundled tasks are called packs. `quantcheck packs` lists them. `text`, `endpoint` and `card` take them too, as
`--tasks builtin:NAME`. [The pack reference](packs-reference.md) says what the tasks of each pack were written to
find and what it does not show.

On 2026-12-22 `quick` and `sweep` were run on two sizes of one small real model on one Mac: through Ollama 0.40.25, and on GGUF
files with `llama-server` of llama.cpp b10434. No other model family, no hosted server, and nothing on Linux or Windows was run.
[Real runs](packs-reference.md#real-runs) has the figures and their limits.

## Check your own answers

You need two files with one JSON object per line. The first holds your tasks and their rules.
The second holds the saved answers. This example has one task. Run it in an empty folder.

```sh
printf '%s\n' '{"id":"route","prompt":"Return the queue name BILLING only.","checks":{"exact":"BILLING"}}' > tasks.jsonl
printf '%s\n' '{"id":"route","prompt":"Return the queue name BILLING only.","answer":"BILLING","finish_reason":"stop"}' > responses.jsonl
quantcheck text --tasks tasks.jsonl --answers responses.jsonl --min-passed 1
```

It prints one JSON line with `"passed": 1` and `"status": "within_limits"`, and exits 0.
Change the answer to see `"status": "flagged"` and exit 1.

[All input fields](https://github.com/aditi-p31/quantcheck/blob/main/examples/text/README.md) and
[all task rules](https://github.com/aditi-p31/quantcheck/blob/main/examples/text/CONTRACT.md)
are described in the repository.

## Ask a running server

Use this if your model is already served behind an OpenAI-compatible chat endpoint. The command asks
the server every task, saves the answers and then runs `quantcheck text --answers` on them. The
result on stdout is the same as for a file with the same answers.

This example needs a server on this machine, port 8080. Put the name of your model in place of
`my-model`. Run it in an empty folder.

```sh
printf '%s\n' '{"id":"route","prompt":"Return the queue name BILLING only.","checks":{"exact":"BILLING"}}' > tasks.jsonl
quantcheck endpoint --tasks tasks.jsonl --url http://127.0.0.1:8080/v1 --model my-model \
    --save-answers answers.jsonl --min-passed 1
```

It exits 0 if the model answers `BILLING` and the server reports that the answer is finished, else 1. Exit 2 means one
of two things. If the run failed, the last line on stderr says why and stdout is empty. If the text screen refused the
saved answers or its options, its reason is on stdout, as with `quantcheck text`, and a line on stderr says so. To
score the saved answers again, run `quantcheck text --tasks tasks.jsonl --answers answers.jsonl`.

**Did the new model get worse?** Keep a record of the old one with `--save`, then give it to the new run as `--baseline`:

```sh
quantcheck endpoint --tasks tasks.jsonl --url http://127.0.0.1:8080/v1 --model old-model \
    --save-answers old.jsonl --save old-record.json
quantcheck endpoint --tasks tasks.jsonl --url http://127.0.0.1:8080/v1 --model new-model \
    --save-answers new.jsonl --baseline old-record.json --fail-on-regression
```

The second command exits 1 if the new model fails a task that the old one passed. `newly_failed` in the result is the
number of such tasks.

`--baseline`, `--min-passed`, `--fail-on-regression`, `--save`, `--junit` and `--expect-model` are passed on to
`quantcheck text`. The options are checked before the first request. An option that is given twice with different
values is refused. `--expect-model` is also compared with the first reply, and the run stops there if the name
differs.

- **What the result is about.** An endpoint hides the model file. The result is about the answers of
  that server at that time, not about a file that was checked. `ANSWERS.run.json` says
  `"artifact_verified": false`, every line of the answers file says the same, and the screen reports the
  source as `imported`. In the `--save` record, `reported_model_sha256` is the hash of the model name in
  the replies. It is not the hash of a model file. To check one exact file, use `quantcheck text --model`.
- **What is recorded.** `ANSWERS.run.json` holds the settings that were asked for, the SHA-256 of the
  tasks and answers, the times, and what the server reports about itself: the model name in the
  replies and the facts on its own pages. The pages are read with GET requests, before and after the answers:
  `/v1/models` always, `/props` if the list names llama.cpp, `/version` if it names vLLM, else
  `/api/version` and, if that page exists, `/api/tags` of Ollama. If a page gives the path of the model
  file, the record and stderr show only its last part. A name of the form `OWNER/NAME` in the list of vLLM stays whole.
  The same file name in another folder counts as another model file.
  The model name itself is kept as you and the server write it, in the
  record, in the answers and on stderr. If that name is a path, the whole path is there. All these facts are
  reported by the server and not verified. An Ollama reply repeats the model name of the
  request, so there the digest says more than the name.
- **A server that is not ready.** Before the first new answer, one of these pages can give HTTP 429 or 5xx, take
  longer than 10 seconds or arrive cut. It is then asked for up to 4 times, with a pause of 2, 4 and 8 seconds. If that does
  not help, the run stops and no task is sent. HTTP 501, a 4xx other than 429 and a page that is not JSON mean that the
  server has no such page. A server that gives another 5xx for such a page every time cannot be used with this command.
- **Your files are read once.** The tasks and the baseline are read before the first request. The checks, the hash in
  the record, the prompts and the score all use what was read then, and the score is about the answers as they were
  collected. If one of these files changes during the run, the result stays the same and a line on stderr names the file.
  If you continue a stopped run, the baseline is read again and used as it is then.
- **Facts that came later.** `server` in the record holds what the server reported before the first answer.
  `server_only_at_the_end` holds the facts from the reading after the last answer that were missing before the first one.
  The name of that key is not exact for a continued run. Such a run reads the pages again before it goes on, and also after
  its first new answer if a known fact was missing. So it can have read some of these facts before its last answer.
  Two lines on stderr keep them apart: `reported only after the answers`, and `first reported when the run was
  continued, after a part of the answers`.
- **Settings.** Each request asks for temperature 0, seed 42, at most 128 tokens and no streaming.
  Requests go out one at a time. Change the limit with `--max-tokens`. Use `--no-seed` for a server that
  refuses a seed. `--seed` and `--temperature` send other values. No real server was asked with these two yet.
  A server can ignore any of these without saying so. The context length, the chat template, prompt
  caching and other sampling settings stay as the server has them. Some servers shorten a
  prompt that is too long. For a comparison, use the same settings and the same server setup in both runs.
- **Token counts.** If the server reports more completion tokens than the limit, a line on stderr gives the number of
  such answers, and `answers_over_the_token_limit` in the record holds the counts. The result does not change, because
  some servers count hidden reasoning tokens. If a reply has no such count, another line says so and
  `answers_without_a_token_count` holds the number. Both were only tried with a stand-in server.
- **Which answers count.** A finished text answer with finish reason `stop`, `length` or `max_tokens`
  is scored. A text that hit the token limit is scored as a failure, and so is an empty text. A
  refusal, a tool call, a missing text, another finish reason, a cut reply or a streamed reply stops
  the run. No task is skipped. After such a stop the same command can ask the task again, except in the two cases described
  below under "Ended without a text" and "HTTP 500 for a repeated token". If the new reply is good, the run goes on and
  its files do not show the first reply. This also holds for a missing text with the finish reason `stop` or `length`.
  The model name and the system fingerprint are compared in such a reply too, if it is JSON and gives them. If one of
  them has changed, the run stops as described below under "Stopped runs".
- **Answers without a finish reason.** A server can end an answer and send its text with the finish reason
  `null` or with none. Such an answer never passes, also if its text is right. It is scored as `truncated`, and the
  task is not asked again. The cause can be the model or the server. This was seen on Ollama 0.32.6 with one
  model on one task, where the model repeated one word and the token counts were all zero. The run finished, with that
  answer scored as truncated and marked. Other models were not tried. In the answers file the row has
  `"finish_reason": "length"`, because the text screen knows no other value for this. What the server really sent is
  in the same row under `collected.no_finish_reason`. `ANSWERS.run.json` lists these answers under
  `answers_without_finish_reason`, and a line on stderr gives their number and the task numbers. The `--save` record
  and the result on stdout only show them as truncated.
- **Such an answer in a baseline.** If a record holds an answer without a finish reason and you use it as
  `--baseline`, that task already counts as failed there. A later real failure of the task is then not a new failure,
  and `--fail-on-regression` does not stop for it. The run that writes the record with `--save` says so on stderr. The
  later run cannot tell. Make a new baseline record if the server and not the model was the cause.
- **The same replies again.** A cache or a proxy can send the replies of the baseline a second time. If all answers are
  byte for byte those behind `--baseline`, a line on stderr says so. If there is more than one reply id among them, no
  server computed them again. With `--fail-on-regression` the run then exits 2 and is not scored. The answers stay saved. If
  the server gives every reply the same id, or if there is only one task, this cannot be known, and the exit code stays as
  it is.
- **Ended without a text.** If a chat reply has no finish reason (`null` or none) and no text, there is nothing to
  score and the run stops. This also holds if the whole message is `null` or missing, if the text is `null` and the
  reply has only reasoning, or if the message holds something else that this command cannot score. A refusal, a tool
  call and an error are not part of this case. A run that ended without a text cannot be continued, because another
  try can give another answer and hide the problem. The `.partial` file keeps a note of it. Start again with a new
  name for `--save-answers`, if possible on a newly started server. A new run knows nothing of the old one, so keep
  the old `.partial` file as the trace. Such replies were only tried with a stand-in server and not seen on a real
  one.
- **HTTP 500 for a repeated token.** Ollama 0.40.25 sent HTTP 500 and no text when the same model repeated one token on the
  same task. There is nothing to score then. The run stopped at once with exit 2 and said why. The same command
  again was refused, as above. With `--max-tokens 99` and a newly started server the run finished, and that answer was scored
  as truncated. So a limit of 99 or less should end such an answer first. This is one small model on one machine.
  Other models and other Ollama versions were not tried. Use the same limit for both runs of a comparison.
- **Models that reason first.** The reasoning counts toward the token limit, so 128 tokens can be used up
  before the answer begins. Some servers then send an empty text, which is scored as a failure. Others,
  such as vLLM with a reasoning parser, send no text at all (`null`), and the run stops. In both cases start again
  with a larger `--max-tokens` and a new name for `--save-answers`. If the reasoning is in the answer itself, see
  `--strip-thinking` below.
- **Errors.** HTTP 429 and 5xx are tried up to 4 times for one task, with a pause of 2, 4 and 8 seconds or
  the pause that the server asks for. If it asks for more than 60 seconds, the run stops. Other errors
  stop it at once, and so does the HTTP 500 described above.
- **Time limit.** The reply to one request must be complete after 300 seconds, however slowly the server sends
  its headers or its text. Change that with `--timeout`. Each new try has its own limit, and pauses do not count.
  Finding the address, connecting and the start of https count, but they are not cut short. If they alone
  take longer than the limit, the run stops right after them. If the system gives up a connection before that, the line on
  stderr says that the host cannot be reached.
- **Progress.** A line on stderr gives the number of tasks before the first request. After that, a line
  with the number of answers appears at most every 5 seconds, each time after an answer.
- **Stopped runs.** Saved answers wait in `ANSWERS.partial`. Run the same command again to continue, unless stderr
  says that this is not possible. Answers that are already saved are not asked for again. The run is refused if the
  tasks, the address, the model name or a setting differs, or if a saved line is damaged.
  It stops if the model name or system fingerprint in the
  replies changes. If that happens after the run has saved an answer of its own, it cannot be continued, because another
  try would hide the change. If the first new reply of a continued run has another name, that reply is not saved, and the
  same command works again once the first server is back. The run also stops if the server's own pages, read before and
  after the answers, name another model
  file, digest or version, or no longer give a fact that they gave before the first answer. A change that is undone
  between two readings is not seen. A run that is stopped early has no reading after its last answers, so if another
  model was served then and the first one is back for the next run, that is not seen either. A fact that only a
  continued run gets to see is compared from then on, also in later continued runs. Which model gave the answers
  before that is not known. Such a fact may be missing again when a later run continues, because the server did not
  give it at the start of the run either. `llama-server` as a router should look like this while the model is not
  loaded. That was only tried with a stand-in server. A line on stderr then names the fact. The pages are read again
  after the next answer. The fact must then be back with the same value, or the run stops and that answer is not
  saved. The run can be continued once the server is as it was. If no task is left to ask, the fact must be there at
  once. If a change or a missing fact is found after the last answer, the answers can be mixed, and the `.partial`
  file cannot be continued. A fact with another value counts at the first reading. Only a missing fact is read a second
  time, 2 seconds later. The `.partial` file keeps a note of such a stop, and also of a name that changed during the run and
  of an answer that ended without a text. If that note cannot be written, for example on a full disk, the file is emptied
  and removed, and the same command starts anew. A line on stderr says what was done. If the file could be neither emptied
  nor removed, delete it yourself and do not continue it.
  A second run with the same `ANSWERS` name is refused while the first one works. If another program replaces or removes
  the `.partial` file during the run, the run stops after the next answer and says that the answers are not saved. `ANSWERS`
  itself appears only when every task has an answer. If a run is killed in this last step, the same command gives the
  complete answers their name if they do not have it yet, sends no task and exits 2. Score them with `quantcheck text`. If
  you have moved those files away and a `.partial` file is still there, a new run does not use its answers.
- **Name and folder.** Before the first request the command writes a small file with the name of the record into a new
  folder next to `ANSWERS`, and removes both. If that fails, for example because the name is too long, no task is sent.
  `--save` and `--junit` are tried in the same way. They need a disk with hard links, which exFAT does not have. The answers
  and the record do not need them. If the files cannot be written at the end, for example on a full disk, move the
  `.partial` file to another folder, keep its name, and run the same command with `--save-answers` there.
- **Address.** `/v1/chat/completions` is added to the address, or `/chat/completions` if it ends in
  `/v1` or another version. An address that ends in `/chat/completions` is used as it is.
- **Key.** Put an API key in an environment variable and give the name of that variable with
  `--key-env NAME`. The key is sent only with requests to the address in `--url`. Redirects are not followed.
  The command does not print or save the key. If a reply or page of the server repeats a key of 16 or more characters, the
  run stops and that text is not saved. A shorter key is taken for a placeholder such as `EMPTY` and is
  not searched for. If the server repeats it, it can be in the saved answers or on stderr.
- **Privacy.** The prompts are sent only with requests to the address in `--url`. If it is not on this machine,
  a line on stderr says so. A server on this machine can still pass prompts on, and that cannot be seen from
  outside in every case. Plain http to another machine is refused unless you add `--allow-http`. The answers file is
  private, like the tasks. While the command checks its options, a copy of the tasks and the baseline is in a new folder
  of the temporary directory that only you can open. While it scores, the answers are there too. The folder is then
  removed, but it stays if the command is killed at that moment.
- **Proxy.** For an address on another machine, a proxy from your environment or system settings is used, and a line on
  stderr names it. With `--allow-http` and an http address, that proxy can read the prompts and the key. For
  an address on this machine no proxy is used.
- **Other servers.** `--max-tokens-field max_completion_tokens` is for a server that refuses `max_tokens`. `--key-header NAME`
  sends the key as it is in that header, for example `api-key`, and not as `Authorization: Bearer`. Both were tried only with
  stand-in servers. An address with a query, such as `?api-version=1`, does not work.
- **Removed thinking blocks.** `--strip-thinking` removes one thinking block at the start of each answer, and a separate
  reasoning field, before the answer is saved. It is off by default. A line on stderr and `thinking_removed` in
  `ANSWERS.run.json` say how many answers were changed. The `--save` record does not. The
  [quick guide](quick-reference.md#models-that-reason-first) lists the forms. It was tried only with stand-in servers, and no real model
  that reasons first was run.
- **A newly started server for each run.** An answer can depend on what the server was asked before. On both Ollama
  versions, 0.32.6 and 0.40.25, the same task asked a second time on the same running server got a normal finished
  answer, at temperature 0 with seed 42. On 0.40.25 the server reported 63 of the 64 prompt tokens of that second request
  as taken from its cache. So start the server anew before each run and before each baseline run, and do not stop these
  runs. A continued run can hold another answer than a run without a stop. The same model file behind two servers gave
  different answers for 7 of 14 tasks on 2026-12-21, on llama.cpp server b10434 and Ollama 0.32.6. Compare only runs on
  the same server setup.
- **Paths in the model name.** A llama.cpp server can give the full path of the model file as the model name, and that path is
  then saved in the record and in the answers. If the path is private, start `llama-server` with `--alias NAME`. In a run
  with an alias, no saved file held a local folder path.

What was run, by the maintainer on 2026-12-21, on one Mac with macOS: the 16 example tasks of this repository with one small
model, qwen2.5-coder 0.5b instruct Q4_K_M, on three local server builds. In the first four points each server was newly
started before each run.

- Ollama 0.32.6: the run finished with 16 answers, 3 passed and 13 failed. Task 15 had no finish reason and was scored as
  truncated and marked. `quantcheck text --answers` on the saved file gave the same stdout. A second run on a newly started
  server, with the first one as `--baseline`, gave the same 16 answers and no new failure.
- Ollama 0.40.25, default limit of 128 tokens: the run stopped at task 15 with exit 2, because the server sent HTTP 500.
  The same command again was refused.
- Ollama 0.40.25 with `--max-tokens 99`: the run finished with 16 answers, 4 passed and 12 failed. Task 15 was scored as
  truncated.
- llama.cpp server b10434, started with `--alias`: the run finished with 16 answers, 4 passed and 12 failed. A run stopped
  with Ctrl-C was continued and ended with the same 16 answers.
- llama.cpp server b10434, with an earlier build of this command on the same day: `quantcheck text --answers` on the saved
  file gave the same stdout. Continuing with another `--max-tokens`, another `--model` or `--no-seed` was refused, and so was
  a second run with the same name.

Not tried: other models, other versions of these servers, vLLM, LM Studio, hosted providers, any https address, any server
with a key, and Linux or Windows.

## Files on the Hugging Face Hub

`compare` takes such a file for `--reference` and `--quantized`, and `text` takes one for `--model`.
Write it as `hf:OWNER/REPO/FILE.gguf`. Add `@REVISION` at the end for a branch, a tag or a full
commit id. Without it the branch `main` is used. A value that starts with `hf:` always means the
Hub. For a local path with such a name, write `./hf:...`.

This example downloads 359 MB. It needs llama.cpp: put the folder with `llama-perplexity` in place
of `DIR`, or leave `--llama-bin` out if the program is on `PATH`. `my-text.txt` is any plain text
file of yours. 4 chunks are 4 times 512 tokens, so use 10 KB of English text or more. If the text
is too short, llama.cpp says so only after the download.

```sh
quantcheck hub ls hf:unsloth/SmolLM2-135M-Instruct-GGUF
quantcheck compare \
    --reference hf:unsloth/SmolLM2-135M-Instruct-GGUF/SmolLM2-135M-Instruct-F16.gguf \
    --quantized hf:unsloth/SmolLM2-135M-Instruct-GGUF/SmolLM2-135M-Instruct-Q2_K.gguf \
    --text my-text.txt --chunks 4 --out-dir my-comparison --llama-bin DIR
```

`--out-dir` must be new or empty. After a run that failed, give a new name. The downloaded files
are used again.

`LABEL=hf:...` works in `compare` too. `quantcheck fetch hf:...` only downloads. It prints the local
path, size, SHA-256 and commit.

- **What is checked.** The revision is resolved to a commit id first. If you give a full commit id, the Hub must
  return the same one, or the command stops with exit 2 before it reads the list of files. Every page of that list must
  come from the same commit too, also after a redirect. Any other
  revision, also a shortened commit id, is a name, and the line on stderr shows the commit that it
  became. A download is kept only if its
  size and SHA-256 match the values that the Hub lists for that commit. The cached copy is hashed
  again on every use. There is no option to skip this. If the Hub lists no SHA-256, the file is
  refused. The SHA-256 shows that you have the file from the Hub. It says nothing about its quality.
- **What it is checked against.** With a branch or tag, or without `@REVISION`, the cached copy is
  compared with the values from the Hub. With a full commit id that was fetched before, it is
  compared with the JSON file saved at the first download, and the Hub is not asked. If a field of that
  file is missing or damaged, the Hub is asked as for a new file. The model is downloaded again only
  if its bytes do not match the values from the Hub. The line on
  stderr ends with `checked_against=hub` or `checked_against=saved_record`.
- **What is recorded.** A line on stderr names the repository, file, requested revision, commit,
  size, SHA-256 and time. The same facts are in a small JSON file next to the cached file.
  `compare --share-only` prints none of these lines. It prints only the size and number of the files
  it downloads.
- **Before a download.** The command first checks what it can without the model: the options, the
  llama.cpp programs, the text, task, prompt, template and baseline files, that local model files
  exist, and the output paths. If one of these cannot work, nothing is downloaded. Problems that
  need the model or a running llama.cpp show up later, such as a text that is too short, a baseline
  made with another setup, or a local file that is not a GGUF.
- **Cache.** Files go to the folder in `QUANTCHECK_CACHE`, or to a cache folder for your user.
  `quantcheck doctor` shows the folder and its free space. Files stay there until you delete them.
  A file that was fetched before is not downloaded again. With a full commit id, no request is sent
  at all. If a file of yours is at the place of a cached file, it is not replaced. The command stops, names it and
  downloads nothing. This holds for a file that is not the wanted one and has no usable JSON file next to it, and for a
  place that a link leads out of the cache folder. Do not use a folder that other people can write to. They could change a
  file and the JSON file next to it.
- **Stopped downloads.** Run the same command again. It continues where it stopped. If the storage host sends something of
  another length, such as a web page, the part that is already there is kept.
- **Size.** A model over 10 GB is refused. Run `quantcheck fetch --max-size 20G hf:...` once, then
  use the same input in `compare` or `text`. 1 GB must stay free on the disk. If two inputs end at the
  same file, such as a branch and a commit, its space is counted once and it is downloaded once.
- **Private and gated models.** Ask for access on the model page, then set `HF_TOKEN` to a token that
  can read it. Public files need no token. The token is sent only to huggingface.co, over https,
  and not to the storage host that sends the file. It is never printed or stored. A token saved by
  other Hugging Face tools is not read, and `HF_ENDPOINT` is ignored.
- **Split models.** Name the first part, `NAME-00001-of-0000N.gguf`. `fetch` then gets every part,
  because llama.cpp loads them together from one folder. `compare` and `text` need one file for each
  build and refuse a split model before any download. Join the parts with
  `llama-gguf-split --merge` first.

If a file cannot be used, the command prints one line on stderr, exits 2 and does not start the
check. Run on 2026-12-21 with the example above, llama.cpp b10434 and Python 3.12 on macOS.
Linux and Windows are not tested for this part.

## Code screen

The code screen runs programs written by a model. Use a test machine or container without
private files or credentials. Run the code screen on macOS, Linux or WSL. It does not run on
native Windows. Install the scorer next to the command:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install "llm-quantcheck[code]"
.venv/bin/quantcheck screen --tag qwen2.5-coder:3b-instruct-q3_K_M \
    --out-dir my-first-record --evaluator-id https://github.com/YOUR-NAME --fail-on-flag
```

With uv, run `uv tool install --force "llm-quantcheck[code]"` instead of the first two lines and
then `quantcheck screen`. For one run without an install, use
`uvx --from "llm-quantcheck[code]" quantcheck screen` with the same options.

The `code` extra brings in more than 80 packages. That is a download of roughly 130 MB, and 0.5
to 0.75 GB on disk in our test of 2026-12-21. Only `quantcheck screen` needs it.

## Publish a result

`quantcheck card RESULT` prints a short Markdown text about one saved result, for a model card or a
README. RESULT is the output folder of `quantcheck compare`, a record of `quantcheck text --save` or a
code screen record folder. A flagged comparison or code screen gives a card that says so first. An
unusable result gives no card and exit 2.

A record of `quantcheck text` also needs `--tasks TASKS.jsonl`. It holds no limits, so its card starts with
the measured counts. If you give the limits of the run as options, a second paragraph has the result with them
and says that the saved record holds no limits. Without limits the card shows counts only.

`quantcheck card --check CARD.md RESULT` checks such a text against the saved result. It exits 0 if
the card is equal, 1 for a difference and 2 if an input cannot be used. [The card reference](card-reference.md) has an
example and says what a card does not show. [The action guide](action.md) is about GitHub workflows.

## Good to know

- An installed copy never writes results into its own folder. An output path there is refused with
  exit 2.
- A run record from an installed copy names a QuantCheck version but no git commit. The version
  comes from the bundled `CITATION.cff`. The release check stops a release if it differs from
  `quantcheck --version`. In a development copy the two can differ. Run from a checkout if you
  need the commit in the record.
- A help page exits 0. In CI, read the result of the check itself and not only the exit code.
- The CI guides call `python3 -ISB` on a checkout. That form also ignores Python settings
  from the environment. Keep it for release jobs that must not trust their environment.
- The wheel carries the scripts and small examples only. Study data and results stay in the
  repository. `quantcheck doctor` prints the folder that holds the bundled files.
- To work on the code, run `python -m pip install -U pip` and then `python -m pip install -e .`
  in a virtual environment. Older pip versions, such as 21.2, cannot do an editable install of
  this project.
