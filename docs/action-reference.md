# The GitHub Action in detail

The [short guide](action.md) has the workflow to copy. This page has every input, output and limit.

`action.yml` in this repository runs one QuantCheck check in your workflow. It writes a
[result card](card.md) to the job summary and fails the step if the check says `flagged` or
`review_required`. The card of a text check starts with the measured counts. The decision comes after them,
with the limits from your inputs. It reads saved files only. It starts no model and downloads nothing.

**Status.** GitHub has not run this action yet. The shell step of the action was run on macOS on 2026-12-21 with Python 3.9.6 and 3.12.13,
with stand-ins for the files that GitHub provides. Linux and Windows are not tried until the workflow
`test-action.yml` runs.

## A workflow to copy

```yaml
name: Check the answers
on: [pull_request]
permissions:
  contents: read
jobs:
  quantcheck:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: '3.12'
      - uses: aditi-p31/quantcheck@FULL_COMMIT_SHA
        with:
          check: text
          tasks: checks/tasks.jsonl
          answers: checks/answers.jsonl
          min-passed: 14
```

Replace `FULL_COMMIT_SHA` with the 40 digits of a commit of this repository that has `action.yml`. A
version tag that contains `action.yml` exists only after the next release. The number 14 is an example.
Choose your limit before you look at the results.

The action needs Python 3.9 or newer on the runner. The `actions/setup-python` step provides it. The
action uses `python`, or `python3` if `python` is missing or too old. If neither works, the step stops
with exit 2 and a message.

To run QuantCheck on your own machine, install it from a checkout as the [command guide](cli.md)
describes. Do not install the PyPI package named `quantcheck`. It is a different project.

The action runs QuantCheck directly from its own checkout. QuantCheck needs no other packages, so
nothing is installed and PyPI is not used. The Python environment of your job does not change.

## The two checks

**`check: text`** grades saved answers against your task file, like `quantcheck text`. The
[input fields](../examples/text/README.md) and the [task rules](../examples/text/CONTRACT.md) are the
same. Set `min-passed`, `baseline` or both. With a baseline, a task that passed there and fails now gives
`flagged`, even if the total is the same. Make the baseline once from the answers of the build you trust.
Use a checkout of the same commit as in your workflow. No install is needed:

```sh
git clone https://github.com/aditi-p31/quantcheck ../quantcheck
git -C ../quantcheck checkout FULL_COMMIT_SHA
python3 ../quantcheck/harness/text_screen.py --tasks checks/tasks.jsonl --answers trusted-answers.jsonl \
    --save baseline.private.json
```

The baseline record holds task IDs and answers. Commit it only if everyone who can read the repository
may see them. After a change of the task file or the grader, make it again. An old record gives exit 2 with
`different_suite_or_grader`.

**`check: code`** checks a saved code screen record offline, like `quantcheck verify --fail-on-flag`.
Make the record on your own machine with `quantcheck screen`. The scores are read from the record and not
computed again.

## Old records and old answers

A valid result can still be an old one or one about another model. The action checks what you give it. It
cannot see where the files come from.

- **`check: code`** without `model-sha256` accepts a valid record of any model. Without
  `expect-statement-sha256` it accepts an older record of the same model. An older passing run can have the
  same weights and template as a new failed run.
- **`check: text`** without `expect-answers-sha256` accepts an older answers file. There is no input for a
  digest of the task file. A baseline record fits only the task file it was made with. Without a baseline,
  any task file is accepted.

The log has a notice for each of these three inputs that is empty or not set. Take each expected value from the run
itself when you collect the files. Do not compute it from the files that the workflow is about to check. A
value in the workflow file can be changed by the same pull request as the files. The
[CI guide of the scripts](../examples/ci/README.md) needs both digests for a code record and takes them from
protected job settings. Use that guide if the check decides about a release.

## Inputs

Paths are relative to the workspace. An input of the other check stops the step with exit 2.

| Input | For | Meaning |
|---|---|---|
| `check` | both | `text` or `code`. Required |
| `tasks` | text | the task file, or `builtin:NAME` for a [bundled pack](packs.md). Required for text |
| `answers` | text | the saved answers. Required for text |
| `min-passed` | text | the smallest number of passed tasks, at least 1 and at most 6 digits |
| `baseline` | text | a record from `quantcheck text --save` |
| `expect-model` | text | stop unless the answers report exactly this model name |
| `expect-answers-sha256` | text | stop unless the answers file has this SHA-256 |
| `record` | code | the record folder. Required for code |
| `model-sha256` | code | stop unless the record is about the model layer with this SHA-256 |
| `expect-statement-sha256` | code | stop unless `statement.json` in the record folder has this SHA-256 |
| `fail-on-flag` | both | `true` (default) or `false` |

GitHub only warns about an input name it does not know. Check the names, above all `baseline`.

**Empty values.** An expression such as `${{ vars.BASELINE }}` gives an empty value if the variable is not set or
its name is misspelled, and the action cannot tell an empty value from a missing input. A check with a result
then writes one notice for each optional input that is empty and says what is not looked for:

| Empty or not set | What the notice says |
|---|---|
| `baseline` | newly failed tasks are not looked for |
| `min-passed` | there is no lower limit for the number of passed tasks |
| `expect-model` | answers of another model would also be accepted |
| `expect-answers-sha256` | an older answers file would also be accepted |
| `model-sha256` | a record of another model would also be accepted |
| `expect-statement-sha256` | an older record would also be accepted |

A notice does not fail the step. If `baseline` and `min-passed` are both empty, or if a required input or
`fail-on-flag` is empty, the step stops with exit 2.

## Outputs

| Output | Meaning |
|---|---|
| `decision` | `within_limits`, `flagged`, `screen_passed`, `review_required`, or `inconclusive` |
| `tasks` | number of tasks |
| `passed` | number of passed tasks |
| `newly-failed` | tasks that passed in the baseline and fail now. Empty without a baseline |
| `exit-code` | exit code of the check, also if the step itself does not fail |
| `card` | path of the card file in Markdown, with forward slashes |
| `pack` | name of the bundled pack, if the tasks are one. Empty for another task file |
| `pack-version` | version number of that pack |

If the decision is `inconclusive`, only `decision` and `exit-code` are set.

## When the step fails

| Check | `exit-code` | Step with `fail-on-flag: true` | Step with `fail-on-flag: false` |
|---|---|---|---|
| `within_limits` or `screen_passed` | 0 | succeeds | succeeds |
| `flagged` | 1 | fails | succeeds |
| `review_required` | 3 | fails | succeeds |
| `inconclusive` | 2 | fails | fails |

A help page or an empty run can end with exit 0. The action therefore reads the result of the check and
stops with `inconclusive` unless the result and the exit code agree. A text check without a limit also
stops, because it would have no decision.

The decision comes only from the result on standard output and from the exit code. Text on standard error does
not change it. That text can name a path or repeat an answer, so the action does not copy it. The log says how
many lines there were. If there is no decision, that text can hold the reason. Run the same check on your own
machine to read it.

The log and the job summary have counts, file and model names without folders, and digests. They have no
task text and no answers. On a public repository, everyone can read them.

For `check: text`, the action deletes its own record after the card is made. To check the card later, run
`quantcheck text --save` on the same answers with the same QuantCheck commit. That gives the same record
again. The limits on the card are the inputs of the action. The record does not hold them.

## What is not offered

- **`quantcheck review` and `quantcheck check-exports`.** Their expected digests must come from protected
  job settings. An action input in a workflow file can be changed by the same pull request that changes the
  answers. Use the commands with their own guides for [one decision](../examples/ci/README.md) and for
  [two service exports](../examples/text/ci/README.md).
- **`quantcheck compare`.** It needs the model files and llama.cpp. A saved comparison report is not offered
  either, because QuantCheck has no command of its own that checks one.
- **`quantcheck screen`, `quantcheck endpoint`, `quantcheck quick`, `quantcheck sweep` and `quantcheck text --model`.** They
  need a model or a server. The code screen also runs programs written by a model. The next section shows how to call
  `sweep` yourself.

A person who can change the workflow, the task file or the baseline can also change the outcome. Protect
these files with a review rule if the check decides about a release. Matching digests and model names do not
prove which model gave the answers.

## Quick or sweep in a workflow of your own

This is not a part of the action. **It has not been run on GitHub.** It is a sketch for a workflow that starts its own
model server. The step `Start the model server` is yours: `sweep` starts no server for such targets.

```yaml
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          repository: aditi-p31/quantcheck
          ref: FULL_COMMIT_SHA
          path: quantcheck
          persist-credentials: false
      - run: python -m pip install ./quantcheck
      - name: Start the model server
        run: ./start-my-server.sh
      - name: Compare the new build with the current one
        run: |
          quantcheck sweep --baseline current \
            --target "current=http://127.0.0.1:8080/v1 MODEL-NOW" \
            --target "new=http://127.0.0.1:8080/v1 MODEL-NEW" \
            --out-dir "$RUNNER_TEMP/sweep" --junit sweep.xml --json sweep.json
```

The step fails with exit 1 if the new build fails a task that the current one passed, and with exit 4 if a build gave no
answers. To compare with the last release without asking it again, keep its record in a private place and give the file as
`--baseline RECORD` in place of the label. `quantcheck quick` takes the same option for one model.

`sweep.xml` and `sweep.json` have no prompts and no answers. The folder of the sweep has all of them, so think before you
upload it. The log has the table: labels, model names, counts and digests. For a server with a key, put the key in a
secret, set it as an environment variable of the step, and write `key-env=NAME` at the end of the target.
`--key-header` is for a server that wants the key in another header.

The install from a checkout downloads the build tool. [The command guide](cli-reference.md#install) says how to install without network.
[The CI guide](ci.md) has the same check for GitLab CI and for Jenkins.
