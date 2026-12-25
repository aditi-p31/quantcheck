# Test a model from the command line

`quantcheck` is one command with several checks. To install it, you need only Python 3.9 or newer.

```sh
pip install llm-quantcheck
quantcheck demo
```

| You want to | Run |
|---|---|
| See if a model works at all | [`quantcheck quick`](quick.md) |
| Check several builds in one table | [`quantcheck sweep`](sweep.md) |
| Choose between model files with your own prompts | [`sweep` and `label`](choose.md) |
| See if a model still calls tools properly | [`quantcheck tools`](tools.md) |
| Ask a model your own questions | `quantcheck endpoint` |
| Check answers that you saved | `quantcheck text` |
| Let a person judge the answers, without seeing which file wrote them | [`quantcheck label`](label.md) |
| See if a live translation keeps rewriting its text | [`quantcheck flicker`](flicker.md) |
| Make one page about a result, for people who do not read logs | [`quantcheck report`](report.md) |
| Compare a quantized GGUF file with its original | `quantcheck compare` |
| Test a code model in Ollama | `quantcheck screen` |
| See what your machine still needs | `quantcheck doctor` |

`compare` and `screen` need other programs, and `quantcheck doctor` names them. `quantcheck COMMAND --help` shows the options.

## Ask a running server

This works with most servers that speak the OpenAI chat format. We tried it with Ollama and llama.cpp. Write your questions and the answers you expect, one per line. Then give the address and the name of your model. For Ollama the address is `http://127.0.0.1:11434/v1`.

```sh
printf '%s\n' '{"id":"capital","prompt":"What is the capital of France? Answer with the city name only.","checks":{"exact":"Paris"}}' > tasks.jsonl
quantcheck endpoint --tasks tasks.jsonl --url http://127.0.0.1:8080/v1 --model my-model \
    --save-answers answers.jsonl --min-passed 1
```

`"status": "within_limits"` means that enough answers were right. What the model said is in `answers.jsonl`.

**Did the new model get worse?** Save a record of the old one, then compare:

```sh
quantcheck endpoint --tasks tasks.jsonl --url http://127.0.0.1:8080/v1 --model old-model \
    --save-answers old.jsonl --save old-record.json
quantcheck endpoint --tasks tasks.jsonl --url http://127.0.0.1:8080/v1 --model new-model \
    --save-answers new.jsonl --baseline old-record.json --fail-on-regression
```

| Exit code | Meaning |
|---|---|
| 0 | The answers are within your limits. |
| 1 | Too few answers are right, or the new model fails a question that the old one passed. |
| 2 | There is no result. The last line says why. |

Does the server need a key? Put it in an environment variable and name that variable with `--key-env`.

## Check answers that you saved

```sh
quantcheck text --tasks tasks.jsonl --answers answers.jsonl --min-passed 1
```

Read about [the format of the answers](../examples/text/README.md#test-your-own-service-without-moving-data) and [all rules for a right answer](../examples/text/CONTRACT.md).

## Compare a quantized file with its original

You need [llama.cpp](https://github.com/ggml-org/llama.cpp) and any plain text file of 10 KB or more. This example downloads 359 MB from Hugging Face:

```sh
quantcheck compare \
    --reference hf:unsloth/SmolLM2-135M-Instruct-GGUF/SmolLM2-135M-Instruct-F16.gguf \
    --quantized hf:unsloth/SmolLM2-135M-Instruct-GGUF/SmolLM2-135M-Instruct-Q2_K.gguf \
    --text my-text.txt --chunks 4 --out-dir my-comparison
```

If llama.cpp is not on your `PATH`, add `--llama-bin FOLDER`. For files on your disk, give their paths instead of `hf:...`. Exit code 1 means that the quantized file is much worse at predicting your text.

**More:** [publish a result](card.md) · [GitHub](action.md), [GitLab and Jenkins](ci.md) · [all commands in detail](cli-reference.md)
