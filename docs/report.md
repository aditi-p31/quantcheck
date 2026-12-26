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

**Baseline tasks kept** counts shared passes across every repeat. Two builds scoring 11/22 may share only nine passes. Use a complete sweep with a named baseline.

**Tasks passed for each tag** shows every language or topic alone, when your questions have a `tag`.

**Passing answers to review** flags longer numbers, repeated placeholders, extra braces or pairs of repeated terms. Grades stay the same.

**Answer text across repeats** includes whitespace changes. **Same grade** counts changed answers that always passed or always failed.

[Caption revisions](packs-reference.md#pack-translation) combine repeats, skipping incomplete pairs.
[`flicker`](flicker.md) shows individual repeats and supports rewrite limits.

## Before sharing

- Reports name your models. `--include-answers` adds failed replies, each cut after 1000 characters.
- Custom questions show IDs and tags unless you add `--include-prompts`.
  Older custom sweeps and repeated runs stay custom. Single quick records matching a public pack byte-for-byte show its questions.

## Options

| Option | Use it for |
|---|---|
| `--format markdown` | print Markdown |
| `--out FILE` | choose a filename |
| `--labels labels.json` | include manual ratings from [`label`](label.md) |
| `--tasks FILE` | custom `quick` questions |
| [`--caption-sequence 1,2,3`](packs-reference.md#your-own-captions) | list task numbers in order. Repeat for each caption |
| `--baseline RECORD` | baseline for `quick` |

Exit 0 means the report was generated, even for flagged sweeps. Changed files return 1, unusable input 2. Use the sweep exit for CI.
