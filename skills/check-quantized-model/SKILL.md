---
name: check-quantized-model
description: "Check if a local or quantized LLM really works, with the QuantCheck command line tool. Use when the user asks if a model, GGUF file, Ollama tag or quantized build is broken, damaged or worse than another build; when a local model prints garbage, repeats itself, stops early or no longer calls tools (functions); when the user wants to pick between q2, q3, q4, q5 or q8 builds; or when a release or CI job needs a pass or fail check for a model. Works with Ollama, llama.cpp, LM Studio, vLLM, any OpenAI-compatible server and GGUF files. Not for training, for making a quantized file, or for benchmark scores."
license: MIT
compatibility: "Needs Python 3.9 or newer and a shell. Most checks need a running model server or llama.cpp."
metadata:
  tool: llm-quantcheck
  homepage: https://github.com/aditi-p31/quantcheck
---

# Check if a quantized model works

QuantCheck asks a model easy questions and shows which answers are wrong. A broken build often loads without any error, so a check is the only way to see it.

## 1. Look for the tool

```sh
quantcheck --version
```

Version 3.7.0 or newer is right. If the command is missing or older, ask the user, then install it:

```sh
python3 -m pip install -U llm-quantcheck
```

The PyPI package named `quantcheck`, without `llm-`, is a different project. Do not install it.

## 2. Find the model

```sh
quantcheck quick --list
```

This lists the models of the servers that run on this computer. For a server at another port or address, add `--base-url http://127.0.0.1:PORT/v1` here and in every command below. Use a name exactly as it is printed. If no server is found, ask the user to start it, or use a GGUF file with `--gguf`.

## 3. Pick the check

| The user says | Run |
|---|---|
| "Is this model OK?", "it prints garbage" | `quantcheck quick --model NAME` |
| "Is this GGUF file OK?" | `quantcheck quick --gguf FILE.gguf` |
| "Which of these builds works?" | `quantcheck sweep`, see below |
| "Did the new build get worse?" | `quantcheck quick` on both, the second with `--baseline` |
| "It does not call my tools" | `quantcheck tools --model NAME`. The other checks do not test tool calls |
| "It fails. Should I switch to build X?" | the same check on both builds, without `--baseline`. Compare the two counts |
| "How far is this file from the original?" | `quantcheck compare`, see below |
| "Show me what a broken model looks like" | `quantcheck demo`, needs no model |

**Whole answers:** add `--show-answers` to `quick` and `tools`. Without it the table cuts long questions and answers short.

**A server that needs a key:** add `--key-env VARIABLE` with the name of the environment variable that holds it.

**A model that thinks before it answers:** add `--strip-thinking --max-tokens 2000` to `quick` and `sweep`. Without this it can fail only because it ran out of space.

**Several builds in one table:**

```sh
quantcheck sweep --out-dir builds \
  --target "small=http://127.0.0.1:11434/v1 NAME-q2_K" \
  --target "large=http://127.0.0.1:11434/v1 NAME-q4_K_M"
```

**New build against an old build that works.** The baseline must be the good one. A better build is also flagged if it fails a single question that a broken baseline passed by chance:

```sh
quantcheck quick --model OLD --out-dir old
quantcheck quick --model NEW --out-dir new --baseline old/record.private.json
quantcheck tools --model OLD --out-dir old-tools
quantcheck tools --model NEW --out-dir new-tools --baseline old-tools/tools.private.json
```

**A file against its full-precision original.** This needs llama.cpp and a plain text file of 10 KB or more:

```sh
quantcheck compare --reference ORIGINAL-F16.gguf --quantized BUILD.gguf \
  --text sample.txt --chunks 4 --out-dir comparison
```

`quantcheck doctor` shows what this computer has and what is missing.

## 4. Read the result

| Exit code | Meaning |
|---|---|
| 0 | done. Nothing is flagged, or no limit was set |
| 1 | flagged: too few right answers, or worse than the baseline |
| 2 | no result. The last line says why |
| 3 | llama.cpp could not run the file |
| 4 | `sweep` only: at least one build has no full result |

- Exit code 2, 3 or 4 is not a pass. Say that there is no result and give the reason that was printed.
- `tools` and `sweep` have no limit unless you add `--min-passed N` or `--baseline`. Read the count, not only the exit code. There is no official limit for `tools`. A build that gets far fewer right than another build of the same model is the clearest sign.
- Each run prints the next step. Follow it.
- An output folder must be new, unless you continue a run that stopped.

## 5. Tell the user

1. The model name and the count, for example "0 of 22 easy questions right, flagged".
2. One or two of the wrong answers as printed. Garbage, repeated words and empty answers point to a broken build.
3. What to do next. If a 2-bit or 3-bit build fails, try the q4_K_M build of the same model. If that one fails too, the model may be too weak. If `tools` says that calls were written as text, the chat template or the tool parser of the server may be missing. Even on one server, different builds can use different templates and parsers. Check both before assigning a cause.

Say only what the tool printed. A pass means that this short check found no problem. It does not mean that the model is good or safe.

## Ask first

- Before you download a model, or run `quantcheck fetch` or any `hf:` address. Say how large the file is. `quantcheck hub ls hf:OWNER/REPO` lists the sizes.
- Before you send questions to a server that is not on this computer. A paid server can cost money.
- Before `quantcheck screen`. It runs code that the model wrote.

Never print or save an API key. The files named `private` hold questions and answers. Do not paste them into an issue, a pull request or a chat without asking.

## In CI

Set a limit and let the exit code decide. The two result files hold no questions and no answers:

```sh
quantcheck quick --model NAME --base-url URL --min-passed 18 --junit result.xml --json result.json
```

More: https://github.com/aditi-p31/quantcheck/blob/main/docs/cli.md
