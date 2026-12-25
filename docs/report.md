# Review a result

`quantcheck report` explains failures in a [`quick`](quick.md) or [`sweep`](sweep.md) folder.

```sh
quantcheck sweep builds.txt --baseline q4-k-m --repeat 3 --out-dir study
quantcheck report study
```

Open `study-report.html` offline.

```markdown
1 of 2 targets is flagged: q2-k. The limits: no task may fail that passed in the baseline q4-k-m.

q2-k, broken: 10 tasks newly failed against the baseline in at least one repeat.
```

Example with Qwen2.5 1.5B.

**Baseline tasks kept** counts tasks passed every time in both models.
Two files can score 11/22 each yet share only nine passes. Check losses and additions
separately. This requires a complete comparison with a named baseline in the sweep.

**Passing answers to review** flags possible extended numbers and repeated placeholders without changing grades.

**Answer text across repeats** includes whitespace changes.
**Same grade** counts changed replies that always passed or always failed.

For [translation](packs-reference.md#pack-translation), the report adds up caption revisions
across repeats and skips updates with incomplete replies. [`quantcheck flicker`](flicker.md)
shows each repeat and can enforce a rewrite limit.

## Before you share it

- A failed folder check stops the report.
- The page names your models. `--include-answers` adds failed replies, each cut after 1000 characters.
- Pack questions are public. Custom questions show only IDs and tags unless you add `--include-prompts`.
  Older sweeps and repeated runs keep their custom status. For those repeated quick runs, give the original `--tasks FILE`.
  A single quick record identifies tasks by file digest. An exact copy of a bundled pack shows its public questions,
  even if you ran the file before the pack was available.

## Options

| Option | Use it for |
|---|---|
| `--format markdown` | print Markdown |
| `--out FILE` | choose a filename |
| `--labels labels.json` | include manual ratings from [`label`](label.md) |
| `--tasks FILE` | custom `quick` questions |
| [`--caption-sequence 1,2,3`](packs-reference.md#your-own-captions) | compare task numbers in order. Repeat for separate captions |
| `--baseline RECORD` | baseline for `quick` |

Exit 0 means the report was generated, even for flagged or incomplete sweeps. Use the sweep exit for CI. Changed files return 1, unusable input 2.
