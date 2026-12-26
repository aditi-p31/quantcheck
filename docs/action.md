# Check answers in a GitHub workflow

This action checks saved answers in your workflow. If too few are right, the step fails. The page of the job shows the result. The action starts no model and downloads nothing.

The [GitHub Action tests](https://github.com/aditi-p31/quantcheck/actions/runs/51466927779) check saved answers on Linux, macOS and Windows.

Do you want to ask a running model? Use `quantcheck sweep` in a step of your own: [an example for GitHub](action-reference.md#quick-or-sweep-in-a-workflow-of-your-own), [one for GitLab and Jenkins](ci.md).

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
      - uses: aditi-p31/quantcheck@v3.11.0
        with:
          check: text
          tasks: checks/tasks.jsonl
          answers: checks/answers.jsonl
          min-passed: 14
```

For a fixed copy, use the 40 digits of a commit in place of `v3.11.0`. The number 14 is an example. Choose yours before you see the results.

## What you give it

| Input | Meaning |
|---|---|
| `check` | `text` for saved answers, or `code` for a saved result of `quantcheck screen` |
| `tasks`, `answers` | your [questions](../examples/text/README.md) and the saved answers. `tasks: builtin:smoke` uses [our questions](packs.md) |
| `min-passed` | the smallest number of right answers |
| `baseline` | a record of a build that you trust. The step then fails if a question that this build passed fails now |
| `record` | for `code`: the folder with the result |
| `fail-on-flag` | `false` lets the step pass also if the check is flagged |

For `text`, give `min-passed`, `baseline` or both. The output `decision` is `within_limits` or `flagged` for `text`, `screen_passed` or `review_required` for `code`, and `inconclusive` without a result. Then the step always fails.

Does this check decide about a release? The action cannot see how old a file is or who changed it. [Read how to protect the files](action-reference.md#old-records-and-old-answers) first.

**More:** [every input, output and limit](action-reference.md)
