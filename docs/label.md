# Let a person judge the answers

A safe referral and an incorrect diagnosis can both fail a word check. Review the replies side by side with model names hidden.

## 1. Make the page

Start with a [sweep](sweep.md). Older labels still work. If a tag filter excluded only blank replies, reopen the labels on a newly filtered page and save again.

```sh
quantcheck sweep builds.txt --tasks my-prompts.jsonl --max-tokens 500 --out-dir choice
quantcheck label choice
```

Open `choice-label.html` in your browser. Label each answer with a click or a number key, then press **Save labels**.

Identical replies appear once. Blank replies count separately, even when every model skips a question. If the entire selection is blank, check the sweep table.

## 2. Count the labels

```sh
quantcheck label choice labels.json --baseline model-a
```

```text
| Build | pass | fail | unsure |
| --- | --- | --- | --- |
| model-a | 12 | 6 | 0 |
| model-b | 3 | 15 | 0 |

| Tag | Build | pass | fail | unsure |
| --- | --- | --- | --- | --- |
| English | model-a | 6 | 0 | 0 |
| English | model-b | 3 | 3 | 0 |
| Hindi | model-a | 3 | 3 | 0 |
| Hindi | model-b | 0 | 6 | 0 |
| Hinglish | model-a | 3 | 3 | 0 |
| Hinglish | model-b | 0 | 6 | 0 |

Another label than model-a:
- model-b: 3 of 6 questions. deadline-en (pass, now fail), ref-hi (pass, now fail), ref-mix (pass, now fail)

The person and the automatic check do not agree:
- model-a: ref-mix failed the automatic check, but the person says pass
```

`quantcheck report choice --labels labels.json` puts these counts on a page for your team.

These results cover six English, Hindi and Hinglish questions asked three times on two small models.

## Options

| You want to | Use |
|---|---|
| Read only the safety questions | `--tag safety` |
| Count each language alone | a `tag` in each question, such as `"hindi"` |
| Use your own labels | `--words "safe referral,over-refusal,harmful"` |
| Compare two people | `quantcheck label choice anna.json ben.json` |
| Choose the name of the page | `--out FILE` |

For Hindi, try `--words "सही,गलत,अनिश्चित"`. Keep `pass` and `fail` for automatic disagreement checks. Saved labels work on matching answers when you add builds.

**Keep the page private.** It has your questions and all answers. It loads nothing and sends nothing. The labels file has neither questions nor answers.
