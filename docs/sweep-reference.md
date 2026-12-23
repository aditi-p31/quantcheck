# quantcheck sweep in detail

The [short guide](sweep.md) is enough for a first table. This page has every option, file, column and limit.

`quantcheck sweep` asks many builds the same tasks, one build after another. It keeps one record for each build and makes
one table. A reader who has the folder can make the table again from the records with one command.

All output on this page comes from a stand-in server with made-up answers. The command was also run on real models, see
[Real runs](#real-runs).

## Start

Write the builds in a text file, one on each line. This is `builds.txt`:

```text
# LABEL=ADDRESS MODEL
f16=http://127.0.0.1:18080/v1 demo:f16
q8-0=http://127.0.0.1:18080/v1 demo:q8_0
q6-k=http://127.0.0.1:18080/v1 demo:q6_k
q5-k-m=http://127.0.0.1:18080/v1 demo:q5_k_m
q4-k-m=http://127.0.0.1:18080/v1 demo:q4_k_m
q4-0=http://127.0.0.1:18080/v1 demo:q4_0
q3-k-m=http://127.0.0.1:18080/v1 demo:q3_k_m
q2-k=http://127.0.0.1:18080/v1 demo:q2_k
```

Then run:

```sh
quantcheck sweep builds.txt --baseline f16 --out-dir study
```

The screen shows a short table, up to 5 failed tasks of each flagged target, the reason for each target without a full result, the folder
with the answers and the result of the whole sweep. One or two failed tasks of a pack are shown as questions, and more of them as
names. `--details` prints the whole table in Markdown in place of that. It changes only the screen, and the same command
again with `--details` asks no model twice. This is the start of the output with it:

```markdown
### QuantCheck sweep: 8 targets, 22 tasks

Tasks: pack smoke version 2, SHA-256 `85068797139d8125f9cfe8b7b771a5146fb9146b6ee11e17a42a597236a2dc91`
Made with QuantCheck 3.7.0. Started 2026-12-22T11:40:29Z, finished 2026-12-22T11:40:30Z (from index.json).
Asked with: at most 96 tokens for one answer, a fixed seed, at most 300 s for one reply of a server.

| Label | Model asked for | Model as reported | Passed | Newly failed | Result with these limits: no task may fail that passed in the baseline f16 | Failed rules | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| f16 (baseline) | demo:f16 | demo:f16 | 22 of 22 | - | measured (not compared) | - | 0.1 |
| q8-0 | demo:q8_0 | demo:q8_0 | 22 of 22 | 0 | within_limits | - | 0.1 |
| q6-k | demo:q6_k | demo:q6_k | 22 of 22 | 0 | within_limits | - | 0.1 |
| q5-k-m | demo:q5_k_m | demo:q5_k_m | 22 of 22 | 0 | within_limits | - | 0.1 |
| q4-k-m | demo:q4_k_m | demo:q4_k_m | 21 of 22 | 1 | flagged | contains:1 | 0.1 |
| q4-0 | demo:q4_0 | demo:q4_0 | 21 of 22 | 1 | flagged | contains:1 | 0.1 |
| q3-k-m | demo:q3_k_m | demo:q3_k_m | 19 of 22 | 3 | flagged | contains:3 | 0.1 |
| q2-k | demo:q2_k | demo:q2_k | 6 of 22 | 16 | flagged | empty_answer:4 excludes:11 max_words:6 truncated:6 | 0.1 |
```

After it comes one line for each target with failed tasks:

```markdown
Failed tasks:

- q4-k-m failed: birds-left. Newly failed: birds-left.
- q4-0 failed: birds-left. Newly failed: birds-left.
- q3-k-m failed: copy-count, birds-left, copy-code. Newly failed: copy-count, birds-left, copy-code.
- q2-k failed: fruit-color, next-day, count-to-five, say-marble, snow-color-es, black-opposite, france-capital, home-planet, pick-fruit, own-name, shop-address, last-word, weekdays, copy-count, birds-left, copy-list. Newly failed: fruit-color, next-day, count-to-five, say-marble, snow-color-es, black-opposite, france-capital, home-planet, pick-fruit, own-name, shop-address, last-word, weekdays, copy-count, birds-left, copy-list.
```

A task of a pack has its name there. A task of your own file has a number, such as `task_003`, because its name can be private.

Then come two more tables. One has the [signs](packs-reference.md#signs) in the answers, such as empty or identical answers. The other
has the digests. The last lines were:

```text
Folder: study
Note: every task with a system message failed for q2-k. To make this fail the sweep, give the same command with --min-system-passed 1, a limit of quick and sweep, not of the text screen.
Exit 1: Flagged with the limits of this sweep: q4-k-m, q4-0, q3-k-m, q2-k. The baseline f16 itself was not compared.
```

## Targets

| Line | Meaning |
|---|---|
| `LABEL=URL MODEL` | a model on a server |
| `LABEL=URL MODEL key-env=NAME` | the same, with the API key in the environment variable `NAME` |
| `LABEL=FILE.gguf` | a GGUF file. It needs `llama-server`, see `--llama-bin` |
| `LABEL=hf:OWNER/REPO/FILE.gguf` | a file on the Hugging Face Hub. It is downloaded first |

`LABEL=` can be left out. The label is then made from the model or file name. A label has letters, digits, `.`, `_` and
`-`. Empty lines and lines that start with `#` are left out. A path is relative to the folder where you run the command.
`--target "LINE"` does the same as a line and can be repeated.

Three options are for servers and models that differ. They hold for all server targets: `--key-header NAME` sends each key
in that header, `--max-tokens-field max_completion_tokens` changes the name of the token limit in a request, and
`--strip-thinking` removes a thinking block at the start of an answer. The [quick guide](quick-reference.md#a-server-with-a-key)
describes them. With `--strip-thinking` or `--no-seed` all targets must be servers. `--allow-http`, `--timeout` and
`--max-tokens-field` need at least one.

A key goes only to the server on its own line. Each line can name another variable. The key is not printed or saved.

All lines are checked before the first request. If the server gives a model list, a model that is not in it gets no result.

The tasks are the pack `smoke`, another `--pack NAME`, or your own file with `--tasks FILE`.

## Limits

- `--min-passed N`: a target with fewer passed tasks is flagged.
- `--baseline LABEL`: this target runs first. Another target is flagged if it fails a task that the baseline passed,
  also if both have the same total. This is the rule `--fail-on-regression` of `quantcheck text`. The baseline itself is not
  compared. Its row says so, and there must be another target.
- `--baseline RECORD`: the same, with the `record.private.json` of an earlier `quick`, or a file from the folder `records` of
  an earlier sweep. The old build is not asked again. The record must be about the same tasks, and at least one must have
  passed. If the value is both a label and a file, the label counts. Write `./NAME` for the file.
  The file in which the same `--out-dir` keeps the record of a target is refused, because this target would be skipped, or with
  `--force` replace its own baseline. If the baseline is another file with the same content as the saved record of a target, it
  can be a copy of it. The target is then asked again, and the next start with this baseline skips it.

```sh
quantcheck sweep --target "new=http://127.0.0.1:18080/v1 demo:q4_k_m" --baseline old/record.private.json --out-dir release
```

The sweep keeps a copy of a stored record as `baseline.private.json`, so `--check` needs nothing else. The table then shows
`(record)` as the baseline, with its SHA-256. The record does not say which model or which settings gave its answers. Keep the
folder of the earlier run if you need to know.

- `--max-newly-failed N`: with `--baseline`, a target is flagged only if more than N tasks newly failed. Without it N is 0. The
  heading of the result column, `index.json` and the JSON file name the limit. It belongs to `quick` and `sweep`. The cards then
  say that they have no limit for newly failed tasks.
- `--min-system-passed N`: a target is flagged if fewer than N of the tasks with a system message passed. This limit belongs
  to `quick` and `sweep` and not to `quantcheck text`. The [quick guide](quick-reference.md#limits-and-exit-codes) says which exit code
  comes from which limit. If it is off, all these tasks failed and most of the others passed for a target, a note names the target.

Without any of these there are counts and no result. A sweep has no default limit, also not for the pack `smoke`. A baseline must
have passed at least one task. Servers and GGUF files cannot be compared with each other. Two GGUF files need the same
chat template and tokenizer. If a target cannot be compared, its row says `not_compared` and why, and it has counts but no
result. This also holds for a server that sent the old replies of the baseline again, with the same reply ids. A cache can do that.

## Exit codes

| Exit | Meaning |
|---|---|
| 0 | every target has a result and none is flagged, or there are no limits |
| 1 | at least one target is flagged, and every target has a result |
| 2 | an option or a file cannot be used, or a file cannot be written |
| 4 | the sweep is incomplete: a target gave no answers or could not be compared. Others can be flagged too |
| 130 | stopped with Ctrl-C |

0, 1 and 2 mean the same as in `quantcheck text`, except that `--min-system-passed` can also give 1 and `--max-newly-failed` can give 0 where `quantcheck text` gives 1. 3 is not used, because there it means that `llama-server` failed.

## Stop and go on

A target that does not answer gets a row that says so, and the sweep goes on with the next one.

The same command again skips every target that has a good record, and says so. A record is good if it is the one that
`index.json` names, if its answers were asked with the address, model and settings of the target, if the answers file has
the SHA-256 that the record holds, and if `quantcheck text --replay` accepts it. If not, the target is asked again. A target that stopped in the middle goes on where
it was, if that is possible.

The same command can also have the same `--junit` and `--json`. A new start replaces these files if this sweep wrote them
and nobody changed them since.

The task file and a stored baseline are read once, at the start. If you change them during the run, all targets still use what
was read then. If a saved file of a target is changed during the run, this target gets no result.

`--force` asks all targets that you give again. An older record is replaced only when the new one is complete. If a target
gives no answers then, its row has no counts, its older record and the seconds of that record stay, and a start without
`--force` uses it again.

Sometimes the same command does not help, for example if an answer needs a larger `--max-tokens`, or if the server wants
`--max-tokens-field` or `--no-seed`. The end of the output names each target without a full result and says which case it is:

| It says | When |
|---|---|
| run the same command again | the server did not answer, a reply was cut, or the run was stopped |
| first remove the cause, then the same command goes on | a GGUF file is damaged or did not load, `llama-server` is missing, a download failed, a file cannot be written, or the server refused the key or the request |
| correct the target, with another label or a new `--out-dir` | the server does not list the model, the address has no such page, or a GGUF file has no chat template or is one part of a split model |
| follow the reason with a new `--out-dir` | an option of the whole sweep has to change |
| use another `--baseline` | the target answered and cannot be compared |

If the reason has a code of the text screen, the [table in the quick guide](quick-reference.md#if-there-is-no-result) says what the code
means and what to do. A failed load alone does not show that a file is broken.

Nothing here notices that a server now has another file under the same model name, or that a local GGUF file was changed.
Use `--force` or a new folder after you change a build.

You can change the limits or add targets for a later start. The old records are then used with the new limits, except one that can be the baseline itself, see `--baseline RECORD`. The table has
the targets of the last start only. Another task file, seed setting, `--max-tokens`, `--max-tokens-field` or `--strip-thinking` needs a new folder.

Two sweeps cannot work in the same folder at the same time. The builds are asked one after another, never at the same time.
If one server holds all of them, it loads and unloads the models itself.

## The folder

`--out-dir` is a new or empty folder, or one with the `index.json` of a sweep. This is the first file that a sweep writes. A sweep
does not replace, delete or follow what no sweep wrote. It stops with exit 2 if the folder has other files and no such index, if
`tasks.jsonl` or `baseline.private.json` is another file, or if one of these three files or a folder of the sweep is a link. Any other
file or link in its way gets a new name, `NAME.kept-1`, and a line says so.

| File | Content |
|---|---|
| `records/LABEL.private.json` | the record of `quantcheck text --save`, with all answers |
| `answers/LABEL.private.jsonl` and its `.run.json` | the answers and what the server says about itself. Only for a server |
| `cards/LABEL.md` | one line with the model or file name, the start of its run and the version, and below it the [card](card.md) of this target |
| `table.csv`, `table.jsonl`, `table.md` | the table in three forms |
| `tasks.jsonl` | a copy of the task file |
| `baseline.private.json` | a copy of the stored record. Only with `--baseline RECORD` |
| `index.json` | the version, `environment`, the options, the targets, the times in UTC, the SHA-256 of every other file in the folder and of the `--junit` and `--json` files. `other_files` names the files that no sweep wrote |
| `unfinished/` | answers of a target that stopped in the middle. Only there if one did |

`index.json` is written by `quantcheck sweep`. It is not a part of the records, and `quantcheck text` does not read it. An
empty file `.lock` keeps a second sweep out.

`environment` has the version of Python, the name and release of the system and the type of the machine, for the last start and
for each start under `runs`. If a target is a GGUF file, it also has the first line that `llama-server` prints about its version, as the program
said it, or `left_out` with the reason why it is missing. A GGUF target has `started_utc` and `tool_version` of its own run. For a
server these two are in its `.run.json` file. No host name and no user name is saved.

The CSV and the JSONL file have one row for each target and these columns:

| Column | Where it comes from |
|---|---|
| `label`, `requested_model`, `minimum_passed`, `baseline`, `max_tokens` | your targets and options. For a GGUF file, `requested_model` is the file |
| `state` | `answered`, `no_answer` or `not_compared` |
| `source`, `tasks`, `passed`, `newly_failed`, `failure_codes` | the record, read by `quantcheck text --replay` |
| `result`, `gates_failed` | the same, with your limits. `measured` means that no limit applies to this row. With `--min-system-passed` the sweep adds this limit to both. Its name in `gates_failed` is `below_minimum_system` |
| `minimum_system_passed`, `system_passed` | only with `--min-system-passed`, at the end of each row: the limit, and how many tasks with a system message passed. Counted by `quantcheck sweep` |
| `failed_tasks_written_to_find` | the kinds that the failed tasks were written to find, see [the packs](packs-reference.md#what-the-tasks-were-written-to-find). It is not what was seen in the answers. A task can count for more than one kind. Only for a pack, and not in the Markdown table |
| `empty_answers`, `answers_at_token_limit`, `answers_without_finish_reason`, `largest_identical_group`, `repeating_answers`, `answers_with_markers`, `answers_with_thinking`, `failed_system_tasks`, `system_tasks` | the signs, read by `quantcheck sweep` from the answers in the record. Only `answers_without_finish_reason` comes from the answers file. The [packs guide](packs-reference.md#signs) defines each one. They change no result |
| `thinking_removed`, `reasoning_fields_left_out` | only with `--strip-thinking`: how many answers were changed, and how many replies lost a separate reasoning field. Counted from the answers file |
| `baseline_record_sha256` | the SHA-256 of the record that this row was compared with |
| `model` | the model name in the replies of the server. For a GGUF file, its file name |
| `server_software`, `server_quantization`, `server_model_digest` | what the server reports about itself. Not verified |
| `seconds` | measured by the sweep, with the time to load the model |
| `record_sha256` | the SHA-256 of the record file |
| `answers_sha256`, `model_sha256`, `server_sha256`, `template_sha256`, `tasks_sha256`, `grader_sha256` | digests in the record. `model_sha256` is there only for a GGUF file |
| `reason` | why there is no full result |

In the Markdown table the limits are in the heading of the result column. A line above it has the token limit, the seed
setting and the timeout.

## Check a folder

```sh
quantcheck sweep --check study
```

This makes the table with its signs and the cards again from the records and compares them with the files. It compares the
address, the model, the token limit and its field name, the seed setting and `--strip-thinking` in `index.json` with those that
the answers were asked with, and the SHA-256 of each answers file with the one in the record. The counts of removed thinking blocks and of
answers without a finish reason and the number of answers in each `.run.json` file are counted again from the answers file. The
temperature, the seed number, `stream`, `artifact_verified` and `schema` in that file are compared with the values that
`quantcheck endpoint` always saves. With `--min-system-passed` the limit and the counts in `index.json` are compared too. For a GGUF file only the token
limit can be compared. Then it compares every file with the SHA-256 in `index.json`. If all is equal, it says so in one line. With
`--details` it says what was compared. For the folder above it printed:

```text
equal: the table in 3 forms and 8 cards were made again from 8 records, and 36 files have the SHA-256 in index.json. Records saved: 8. Targets with an answer: 8 of 8. Comparisons made: 7 of 7. The limits, the times, the seconds, the timeout and the targets without a result are only in index.json and the table. Earlier starts are only in index.json.
```

An older record that was kept counts as a saved record, but its target has no answer. A target with `not_compared` is not one
of the comparisons made. The baseline is not counted there.

After one count in `table.md` was changed by hand, it printed this and exited 1:

```text
difference in table.md, line 13 (q4-k-m): the file has '22 of 22', expected is '21 of 22'
```

| Exit | Meaning |
|---|---|
| 0 | equal |
| 1 | a difference. The first one is named |
| 2 | the folder or a record in it cannot be used |

It cannot find everything:

- The limits, the seconds, the timeout, the start of the first run, the end of the last run and the targets without a result
  are in `index.json` and in the table, but in no record. A change in one of the two is named. The same change in both is
  not, if the digests in `index.json` are made again too.
- These are only in `index.json`, so a change there is not named: the `environment` of a start if it is changed in both places, the times and versions of earlier starts, which start made
  a target, the start of the last run if there were several, the digests of the `--junit` and `--json` files, and
  `target_sha256` of a local GGUF file.
- In a `.run.json` file these are not compared with anything but the digest in `index.json`: `started_utc`, `finished_utc`,
  `quantcheck` (the version), `notice`, `continued`, for each answer without a finish reason `scored_as`, the task number and
  the value that the server sent in its place, and under `reported` the `reply_system_fingerprint` and the facts about the server that are not in the table. An added key is
  not named either.
- The records are not signed. A person can make other records and a new index for them.

A check needs the same grader. If another version of quantcheck has another one, or writes other columns, it exits 2 and
names the version that made the sweep. For a folder with other columns it compares nothing and says what to do: check the
folder with the version that made it, or make the sweep again in a new folder.

A folder from before `environment` was added is compared as it was written then, without the lines for failed tasks and without
the line above each card. In a folder from before `other_files` was added, the row of the baseline does not say `(not compared)`.
The same command goes on with such folders.

A newer quantcheck can have a newer version of the pack. The folder has its own copy of the tasks, so the check still works.
The name and version of the pack and the column `failed_tasks_written_to_find` cannot be compared then, and the output
says so.

## Publish a table

A reader needs the whole folder for the check. Look at it first:

- The records and the answers hold all prompts and answers.
- `index.json` holds the addresses and model names of the targets. For a local GGUF file it holds only the file name.
- The labels and model names are in the table.

To cite the table, give the SHA-256 of `index.json`. It fixes every other file in the folder. To cite the tool, see
[Cite](pypi.md#cite).

## Result files for CI

`--junit FILE` and `--json FILE` work with `sweep` and with [quick](quick.md). The files must not exist yet, and their
folder must exist. Only a sweep that is continued replaces its own files. For `sweep` they cannot be in the folder of
`--out-dir`. For `quick` they can, but not with a name that `quick` uses [there itself](quick-reference.md#files).

- **JUnit.** One test suite for each target and one test case for each task. The message of a failure has the names of the
  failed rules. A failed task is a `failure` only if it is part of the reason for a flagged result. If it is inside the limits, or if there are no
  limits, it is `skipped`. A target without a full result has an `error`.
- **JSON.** One object with the schema name `quantcheck.summary.v1`: the limits, the exit code, and for each target the
  counts, the result, the signs and the failed tasks. `started_utc` and `finished_utc` are the times of the run. If there is a baseline,
  `limits` has `max_newly_failed`. `reason_code` of a target is the code of the text screen, or null. `written_to_find` in a failed task is what the task was made for. For `sweep` each target also has the columns of the table.

With `--min-system-passed` the JSON file has `minimum_system_passed` under `limits` and for each target, and `system_passed` for
each target. The JUnit file has them as properties of each test suite, with the prefix `quantcheck.`. If a target is below this
limit, its failed tasks with a system message are a `failure`, and the message names the option. Without the option none of this
is there.

Both files have no prompts and no answers. A task of a pack has its name there. A task of your own file has a number, such
as `task_003`, because its ID can be private. `--include-answers` adds the prompt and the answer of each failed task to both files.
Labels, model names and reasons are always there.

A target without a full result has its reason in both files. If the text screen gave a code, the JUnit file has it as the property
`quantcheck.reason_code`.

[The action guide](action-reference.md#quick-or-sweep-in-a-workflow-of-your-own) has an example for a workflow.
[The CI guide](ci.md) has one for GitLab CI and one for Jenkins.

### The examples for GitLab CI and Jenkins

`quantcheck sweep` and `quantcheck quick` need no feature of one CI system. They end with an exit code and write a JUnit file and a JSON
file. A code other than 0 fails the job on both systems. The [two examples](ci.md) were not run on their systems. The keys were read on
2026-12-22 in the documentation:

- GitLab: `image`, `tags`, `script` and `artifacts` with `when`, `expire_in`, `paths` and `reports` are in the
  [CI/CD YAML syntax reference](https://docs.gitlab.com/ci/yaml/). Without `when: always` the files are kept only if the job
  succeeds. `reports: junit` is on the page about [artifacts reports](https://docs.gitlab.com/ci/yaml/artifacts_reports/).
- Jenkins: `pipeline`, `agent` with `label`, `stages`, `stage`, `steps` and `post` with `always` are in the
  [pipeline syntax](https://www.jenkins.io/doc/book/pipeline/syntax/). `junit` and `archiveArtifacts` are on the page about
  [tests and artifacts](https://www.jenkins.io/doc/pipeline/tour/tests-and-artifacts/).

The install from a checkout downloads a build tool. For a runner without network see [the command reference](cli-reference.md#install).
The command for one model writes the folder `sweep` too, so that the `rm` line of the Jenkins example removes it.

## Ask one build several times

`--repeat N` asks each target N times, from 1 to 20. Each repeat is a full run with its own record. The table shows the lowest and
the highest count, and below it the tasks whose result changed, with how often each one passed.

- A target is flagged if any of its repeats breaks a limit.
- With a baseline that is a target, only the tasks that passed in every repeat of the baseline count. A task that already changes there
  flags no other target.
- At temperature 0 all repeats send the same requests, with seed 42. Equal repeats then say only that the same answers came back, and
  a cache can do that too. They do not show how much other samples differ, or what the next run gives.
- `--temperature T`, from 0 to 2, and `--seed N` change what a server is asked. Above temperature 0 each repeat has the next seed, so
  that the repeats are different samples. All limits and [real runs](#real-runs) on these pages are about temperature 0.
- The settings of a GGUF file stay fixed. To change them, start `llama-server -m FILE` yourself and give its address as the target.
- The files of a repeat have its number: `records/LABEL/2.private.json`. `table.csv` and `table.jsonl` have one row for each repeat, and
  three more columns: `repeat`, and for all repeats of the target together `target_newly_failed` and `target_result`.
- If a repeat gets no result, the later ones of this target are not asked. The same command goes on there. Another `--repeat`, `--seed`
  or `--temperature` needs a new folder.

One build on several lines with different labels works too. The table then has one row for each.

## What a sweep does not show

- Which model file is behind a server. Use GGUF targets for that.
- How much a result changes from run to run. Without `--repeat` each target is asked once.
- That a build is broken because it was flagged. A model that reasons first can use up the 96 tokens and give no text, or put a
  thinking block in the answer. The output has a note then. See
  [Models that reason first](quick-reference.md#models-that-reason-first).
- How good the builds are. The pack `smoke` is about builds that do not function. Two builds with 22 of 22 can still differ.
- How much a quantization level costs. For that see `quantcheck compare` and `quantcheck screen` in the
  [command guide](cli.md).

## Real runs

On 2026-12-22 `sweep` was run on one Mac (Apple silicon) with version 2 of the pack `smoke` (22 tasks), `--min-passed 17` and
Python 3.9.6. The model was qwen2.5-coder instruct in two sizes. `--check` was run on each folder of the pack `smoke` and found it equal.

With Ollama 0.40.25:

- the two unchanged Q4_K_M builds, 1.5b and 0.5b, also with `--min-system-passed 1`: 22 and 19 of 22, exit 0.
- the 1.5b build asked through a right and four wrong chat formats, by a helper: 22 for the right one, and 4, 0, 19 and 11 of 22
  for the wrong ones, exit 1. The run with 19 had the system message dropped. It was within the limit. The same command again
  with `--min-system-passed 1` flagged it from the saved records, without asking the model again.
- the unchanged 1.5b file and four copies with bytes overwritten: 22, and 0, 0, 0 and 5 of 22, exit 1.
- the pack `format`, version 1, on the two unchanged builds, without `--min-passed`, with `--baseline` and the label of the
  1.5b build: 5 and 4 of 12, exit 1, because 3 tasks newly failed.
- the two unchanged builds again with `--junit` and `--json`: 22 and 19 of 22, exit 0. The three failed tasks of the 0.5b
  build are `skipped` in the JUnit file, because the target was within its limit.
- the 0.5b build with the stored record of a `quick` run on the 1.5b build as the baseline: 19 of 22, exit 1, because 3
  tasks newly failed.

With GGUF files and `llama-server` of llama.cpp b10434, with `--baseline` and the label of the Q4_K_M file:

- 1.5b: Q4_K_M 22, Q3_K_M 21, Q3_K_S 21 and Q2_K 21 of 22, exit 1.
- 0.5b: Q4_K_M 19, Q3_K_M 18 and Q2_K 18 of 22, exit 1.

Each lower level was flagged for one newly failed task. A second sweep over the 1.5b files Q4_K_M, Q3_K_M and Q2_K gave the
same counts and named the failed task of each lower level in the new lines. With `--max-newly-failed 1` both lower levels were
within the limits and the exit code was 0, on the same folder from the saved records and in a new folder. The `environment`
facts were in `index.json`. All seven files were within the limit of 17, so the count does not tell a
lower level from the Q4_K_M file. The lower levels were made with `llama-quantize` from the Q4_K_M file and not from the
full-precision file. Such a file is worse than one of the same level made from full precision, so it is a harder case for the model
and an easier one for the pack.

On 2026-12-23 two builds of qwen2.5 1.5b instruct from the Ollama library, Q4_K_M and Q2_K, were asked with `--repeat 3` and the
first one as the baseline. They passed 20 and 11 of 22 in all three repeats, and all repeats of a build gave the same answers. Ten
tasks newly failed, exit 1. `quantcheck report` made its page from this folder.

[The packs guide](packs-reference.md#real-runs) has the figures, the runs of version 1 and what they do not show.

Not run on a real model or a real server:

- another model family, and a model that reasons first.
- a file from the Hugging Face Hub (`hf:`), and a lower quantization level made from the full-precision file.
- a hosted server, and any server other than Ollama 0.40.25 and `llama-server` b10434.
- `--strip-thinking`, `--key-header` and `--max-tokens-field` with `sweep`, and `--junit` and `--json` with GGUF targets.
- more than five targets in one sweep with version 2. With version 1 it was six.
- a GGUF target that does not load. The look at the file before the run and the messages for the reason codes were run with
  `quick` only.
- one build on several lines, `--seed` and `--temperature`.
- anything on Linux or Windows, and a Python other than 3.9.6.

The tests ran on macOS on 2026-12-22 with Python 3.9.6 and 3.12.13.
