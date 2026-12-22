# The same check on many builds

`quantcheck sweep` asks many builds the same tasks, one build after another. It keeps one record for each build and makes
one table. A reader who has the folder can make the table again from the records with one command.

**Not yet tried on real models.** All output on this page comes from a stand-in server with made-up answers. See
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

The output is the table in Markdown. This is the start of it:

```markdown
### QuantCheck sweep: 8 targets, 20 tasks

Tasks: pack smoke, SHA-256 `268d2846849d88dcff5918ef0cbdc62040523719ae2e4e14778a916500a1bd8c`
Made with QuantCheck 3.7.0.dev0. Started 2026-12-22T09:39:18Z, finished 2026-12-22T09:39:18Z (from index.json).
Asked with: at most 96 tokens for one answer, a fixed seed, at most 300 s for one reply of a server.

| Label | Model asked for | Model as reported | Passed | Newly failed | Result with these limits: no task may fail that passed in the baseline f16 | Failed rules | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| f16 (baseline) | demo:f16 | demo:f16 | 20 of 20 | - | measured | - | 0.0 |
| q8-0 | demo:q8_0 | demo:q8_0 | 20 of 20 | 0 | within_limits | - | 0.0 |
| q6-k | demo:q6_k | demo:q6_k | 20 of 20 | 0 | within_limits | - | 0.0 |
| q5-k-m | demo:q5_k_m | demo:q5_k_m | 20 of 20 | 0 | within_limits | - | 0.0 |
| q4-k-m | demo:q4_k_m | demo:q4_k_m | 19 of 20 | 1 | flagged | contains:1 | 0.0 |
| q4-0 | demo:q4_0 | demo:q4_0 | 19 of 20 | 1 | flagged | contains:1 | 0.0 |
| q3-k-m | demo:q3_k_m | demo:q3_k_m | 17 of 20 | 3 | flagged | contains:3 | 0.0 |
| q2-k | demo:q2_k | demo:q2_k | 6 of 20 | 14 | flagged | empty_answer:4 excludes:9 max_words:4 truncated:4 | 0.0 |
```

After it come two more tables, with what the failed tasks look for and with the digests. The last lines were:

```text
Folder: study
Exit 1: Flagged with the limits of this sweep: q4-k-m, q4-0, q3-k-m, q2-k.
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

A key goes only to the server on its own line. Each line can name another variable. The key is not printed or saved.

All lines are checked before the first request. If the server gives a model list, a model that is not in it gets no result.

The tasks are the pack `smoke`, another `--pack NAME`, or your own file with `--tasks FILE`.

## Limits

- `--min-passed N`: a target with fewer passed tasks is flagged.
- `--baseline LABEL`: this target runs first. Another target is flagged if it fails a task that the baseline passed,
  also if both have the same total. This is the rule `--fail-on-regression` of `quantcheck text`.

Without both there are counts and no result. A sweep has no default limit, also not for the pack `smoke`. A baseline must
have passed at least one task. Servers and GGUF files cannot be compared with each other. Two GGUF files need the same
chat template and tokenizer. If a target cannot be compared, its row says `not_compared` and why, and it has counts but no
result.

## Exit codes

| Exit | Meaning |
|---|---|
| 0 | every target has a result and none is flagged, or there are no limits |
| 1 | at least one target is flagged, and every target has a result |
| 2 | an option or a file cannot be used, or a file cannot be written |
| 4 | the sweep is incomplete: a target gave no answers or could not be compared. Others can be flagged too |
| 130 | stopped with Ctrl-C |

0, 1 and 2 mean the same as in `quantcheck text`. 3 is not used, because there it means that `llama-server` failed.

## Stop and go on

A target that does not answer gets a row that says so, and the sweep goes on with the next one.

The same command again skips every target that has a good record, and says so. A record is good if it is the one that
`index.json` names, if its answers were asked with the address, model and settings of the target, and if
`quantcheck text --replay` accepts it. If not, the target is asked again. A target that stopped in the middle goes on where
it was, if that is possible.

The same command can also have the same `--junit` and `--json`. A new start replaces these files if this sweep wrote them
and nobody changed them since.

`--force` asks all targets that you give again. An older record is replaced only when the new one is complete. If a target
gives no answers then, its row has no counts, its older record stays, and a start without `--force` uses it again.

Nothing here notices that a server now has another file under the same model name, or that a local GGUF file was changed.
Use `--force` or a new folder after you change a build.

You can change the limits or add targets for a later start. The old records are then used with the new limits. The table has
the targets of the last start only. Another task file, another `--max-tokens` or another seed setting needs a new folder.

Two sweeps cannot work in the same folder at the same time. The builds are asked one after another, never at the same time.
If one server holds all of them, it loads and unloads the models itself.

## The folder

| File | Content |
|---|---|
| `records/LABEL.private.json` | the record of `quantcheck text --save`, with all answers |
| `answers/LABEL.private.jsonl` and its `.run.json` | the answers and what the server says about itself. Only for a server |
| `cards/LABEL.md` | the [card](card.md) of this target |
| `table.csv`, `table.jsonl`, `table.md` | the table in three forms |
| `tasks.jsonl` | a copy of the task file |
| `index.json` | the version, the options, the targets, the times in UTC, the SHA-256 of every other file in the folder and of the `--junit` and `--json` files |
| `unfinished/` | answers of a target that stopped in the middle. Only there if one did |

`index.json` is written by `quantcheck sweep`. It is not a part of the records, and `quantcheck text` does not read it. An
empty file `.lock` keeps a second sweep out.

The CSV and the JSONL file have one row for each target and these columns:

| Column | Where it comes from |
|---|---|
| `label`, `requested_model`, `minimum_passed`, `baseline`, `max_tokens` | your targets and options. For a GGUF file, `requested_model` is the file |
| `state` | `answered`, `no_answer` or `not_compared` |
| `source`, `tasks`, `passed`, `newly_failed`, `failure_codes` | the record, read by `quantcheck text --replay` |
| `result`, `gates_failed` | the same, with your limits. `measured` means that no limit applies to this row |
| `failed_tasks_look_for` | the kinds of the failed tasks, see [the packs](packs.md). A task can count for more than one kind. Only for a pack |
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

This makes the table and the cards again from the records and compares them with the files. It compares the address, the
model, the token limit and the seed setting in `index.json` with those that the answers were asked with. For a GGUF file
only the token limit can be compared. Then it compares every file with the SHA-256 in `index.json`. For the folder above it printed:

```text
equal: the table in 3 forms and 8 cards were made again from 8 records, and 36 files have the SHA-256 in index.json. 8 of 8 targets have a result. The limits, the times, the seconds, the timeout and the targets without a result are only in index.json and the table. Earlier starts are only in index.json.
```

After one count in `table.md` was changed by hand, it printed this and exited 1:

```text
difference in table.md, line 13 (q4-k-m): the file has '20 of 20', expected is '19 of 20'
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
- These are only in `index.json`, so a change there is not named: the times and versions of earlier starts, which start made
  a target, the start of the last run if there were several, the digests of the `--junit` and `--json` files, and
  `target_sha256` of a local GGUF file.
- The records are not signed. A person can make other records and a new index for them.

A check needs the same grader. If another version of quantcheck has another one, the message names the version that made
the sweep.

## Publish a table

A reader needs the whole folder for the check. Look at it first:

- The records and the answers hold all prompts and answers.
- `index.json` holds the addresses and model names of the targets. For a local GGUF file it holds only the file name.
- The labels and model names are in the table.

To cite the table, give the SHA-256 of `index.json`. It fixes every other file in the folder.

## Result files for CI

`--junit FILE` and `--json FILE` work with `sweep` and with [quick](quick.md). The files must not exist yet, and their
folder must exist. Only a sweep that is continued replaces its own files. For `sweep` they cannot be in the folder of
`--out-dir`.

- **JUnit.** One test suite for each target and one test case for each task. The message of a failure has the names of the
  failed rules. A failed task is a `failure` only if it is part of the reason for a flagged result. If it is inside the limits, or if there are no
  limits, it is `skipped`. A target without a full result has an `error`.
- **JSON.** One object with the schema name `quantcheck.summary.v1`: the limits, the exit code, and for each target the
  counts, the result and the failed tasks. For `sweep` each target also has the columns of the table.

Both files have no prompts and no answers. A task of a pack has its name there. A task of your own file has a number, such
as `task_003`, because its ID can be private. `--include-answers` adds the prompt and the answer of each failed task to both files.
Labels, model names and reasons are always there.

[The action guide](action.md#quick-or-sweep-in-a-workflow-of-your-own) has an example for a workflow.

## What a sweep does not show

- Which model file is behind a server. Use GGUF targets for that.
- How much a result changes from run to run. Each target is asked once.
- That a build is broken because it was flagged. A model that reasons first can use up the 96 tokens and give no text. The
  output has a note then. Try a larger `--max-tokens` in a new folder.
- How good the builds are. The pack `smoke` finds builds that do not function. Two builds with 20 of 20 can still differ.

## Real runs

None has been made yet. The tests ran on macOS on 2026-12-22 with Python 3.9.6 and 3.12.13, with made-up answers.
Linux and Windows were not tried.
