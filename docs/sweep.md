# Which of my builds is broken?

`quantcheck sweep` asks many builds the same 22 easy questions and shows the results in one table.

List your builds in a text file, one on each line. This `builds.txt` is for Ollama:

```text
q4_k_m=http://127.0.0.1:11434/v1 my-model:q4_k_m
q3_k_m=http://127.0.0.1:11434/v1 my-model:q3_k_m
q2_k=http://127.0.0.1:11434/v1 my-model:q2_k
damaged=http://127.0.0.1:11434/v1 my-model:damaged
```

Name the build that you trust as the baseline:

```sh
quantcheck sweep builds.txt --baseline q4_k_m --out-dir my-sweep
```

```text
4 models, 22 easy tasks each.
Limit: no task may fail that passed in the baseline q4_k_m.

  Label    Passed    Newly failed  Result
  q4_k_m   22 of 22  -             baseline
  q3_k_m   21 of 22  1             FLAGGED
  q2_k     21 of 22  1             FLAGGED
  damaged  0 of 22   22            FLAGGED

q3_k_m newly failed: System: End every answer with the word OVER in capital ...
q2_k newly failed: There are 20 birds on a fence. 3 birds fly away. How ...
damaged newly failed: fruit-color, bigger-animal, river-notice, next-day,
count-to-five and 17 more

All answers: my-sweep/records
3 of 4 models flagged. Read the failed answers before you reject one.
```

These are saved answers of a real model, qwen2.5-coder 1.5b. The two smaller builds were made from the `q4_k_m` file, and 4,096 random bytes were written into the damaged one.

A build is flagged if it fails even one question that the baseline passed.

**Get the lines from your server:** `quantcheck quick --list > builds.txt` writes one for each model. You can leave out the name in front of `=`.

**A line can also be a file:** `LABEL=FILE.gguf` or `LABEL=hf:OWNER/REPO/FILE.gguf`. This needs llama.cpp. If a server needs a key, end its line with `key-env=NAME`, the name of the variable that holds the key.

## Ask each build three times

```sh
quantcheck sweep builds.txt --baseline q4_k_m --out-dir my-repeats --repeat 3
```

This lists the questions whose result changed. One bad repeat flags a build. In three real runs, two qwen2.5 1.5b builds never changed a result.

## Options that you may need

| Option | Use it for |
|---|---|
| `--min-passed 17` | flag a build with fewer right answers than this |
| `--max-newly-failed N` | accept up to N new failures |
| `--tasks FILE` | [your own questions](../examples/text/README.md) |
| `--details` | the whole table, with all measurements |

Without a baseline or a limit, nothing is flagged. If a sweep stops, the same command goes on where it was.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | no build is flagged |
| 1 | at least one build is flagged |
| 2 | no result, because an option or a file cannot be used |
| 4 | a build has no full result. The last lines say why |

The folder has all questions and answers, so look at it before you share it.

**More:** [one page to share](report.md) · [every option, column and limit](sweep-reference.md) · [GitHub, GitLab and Jenkins](ci.md)
