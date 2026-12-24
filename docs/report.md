# Show a result to people who do not read logs

`quantcheck report` makes one web page from the folder of a [`quick`](quick.md) run or a [`sweep`](sweep.md). It says what was checked, which questions failed and what that means.

```sh
quantcheck sweep builds.txt --baseline q4-k-m --repeat 3 --out-dir study
quantcheck report study
```

The page is `study-report.html`, next to the folder. It is one file that loads nothing. The result looks like this:

```markdown
1 of 2 targets is flagged: q2-k. The limits: no task may fail that passed in the baseline q4-k-m.

q2-k, broken: 10 tasks newly failed against the baseline in at least one repeat.
```

This is a real run of two builds of qwen2.5 1.5b, 4-bit and 2-bit. Below the result, the page lists each failed question and what was checked.

## Before you share it

- The folder is checked first. If a file in it was changed, you get no page.
- The page has the names of your models, but no answers. `--include-answers` shows those of the failed questions, each cut after 1000 characters.
- The questions of a pack are public, so they are shown. Of your own questions you see only the ID and the tag, unless you add `--include-prompts`.

## Options

| Option | Use it for |
|---|---|
| `--format markdown` | print the page as Markdown, for a ticket or a pull request |
| `--out FILE` | another file name |
| `--labels labels.json` | add what a person said, see [`label`](label.md) |
| `--tasks FILE` | a `quick` run with your own questions |
| `--baseline RECORD` | a `quick` run with a baseline |

Exit code 0 means the page was made, 1 the folder was changed, 2 something cannot be used.
