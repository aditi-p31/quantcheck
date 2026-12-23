# Does this model work at all?

[QuantCheck](cli.md) asks 22 easy questions. With llama.cpp installed, `quantcheck quick --gguf FILE.gguf` starts a temporary server.

For a running server like Ollama, use

```sh
quantcheck quick --list                # the models on your running server
quantcheck quick --model my-model
```

The result comes first:

```text
my-model: 0 of 22 easy tasks passed. FLAGGED, at least 17 must pass.

  Question                                    Answer              Problem
  What color is a ripe banana? Answer ...     888888888888888...  wrong answer
  Which animal is bigger, an elephant or ...  888888888888888...  wrong answer
  Copy this sentence exactly: The old ...     888888888888888...  wrong answer
  and 19 more

22 answers repeat one short piece of text. 22 were cut off at 96 tokens.

Next: check a larger build of this model. If that one passes, suspect this one.

All answers: quantcheck-quick-20261223T055024Z/record.private.json
Add --show-answers to read whole answers, or --details for all measurements.
```

These are saved answers of a real model, qwen2.5-coder 1.5b, after we wrote 4,096 random bytes into its file. The unchanged file passed all 22.

**A pass means that the model can answer easy questions, not that it is good.** Read the failed questions too, because the limit of 17 [rests on few runs](packs-reference.md#pack-smoke).

## Did the new build get worse?

Keep the result of the build that you trust, then compare:

```sh
quantcheck quick --model old-build --out-dir old
quantcheck quick --model new-build --baseline old/record.private.json
```

```text
new-build: 21 of 22 easy tasks passed, 22 in the baseline. FLAGGED, 1 task that passed there fails now.

  Question that passed before                 Answer  Problem
  There are 20 birds on a fence. 3 birds ...  10      wrong answer

Next: read the failed answers before you reject this build.

All answers: quantcheck-quick-20261223T055025Z/record.private.json
Add --show-answers to read whole answers, or --details for all measurements.
```

The new build is flagged if it fails even one question that the old one passed. For many builds, use [`quantcheck sweep`](sweep.md).

## Ask three times

```sh
quantcheck quick --model my-model --repeat 3
```

This lists the questions whose result changed. One bad repeat flags the model. Three real runs of qwen2.5 1.5b gave the same answers.

## Options that you may need

| Option | Use it for |
|---|---|
| `--base-url URL` | a server at another address, such as `https://YOUR-SERVER/v1`. If it needs a key, add `--key-env NAME`, the name of the variable that holds it |
| `--gguf FILE` | a model file without a server. This needs llama.cpp |
| `--strip-thinking --max-tokens 2000` | a model that thinks before it answers |
| `--tasks FILE` | [your own questions](../examples/text/README.md) |
| `--show-answers` | whole questions and answers on the screen |
| `--details` | everything that was measured |

## Exit codes

| Code | Meaning |
|---|---|
| 0 | OK, or there is no limit |
| 1 | flagged |
| 2 | no result. The last line says why |
| 3 | llama.cpp could not run the file, only with `--gguf` |

All answers are saved in a new folder. Without `--base-url`, only servers on your computer are asked. The model file behind a server is not checked.

**More:** [one page to share](report.md) · [every option, file and limit](quick-reference.md) · [the questions](packs.md) · [GitHub, GitLab and Jenkins](ci.md)
