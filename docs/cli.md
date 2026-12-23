# Test a model from the command line

`quantcheck` is one command with several checks. It needs Python 3.9 or newer and nothing else.

```sh
git clone --depth 1 https://github.com/aditi-p31/quantcheck
cd quantcheck && pip install .
quantcheck demo
```

| You want to | Run |
|---|---|
| See what your machine still needs | `quantcheck doctor` |
| Check answers that you saved | `quantcheck text` |
| Test a model on a running server | `quantcheck endpoint` |
| Compare a quantized GGUF file with its original | `quantcheck compare` |
| Test a code model in Ollama | `quantcheck screen` |

`quantcheck COMMAND --help` shows the options.

## Ask a running server

This works with any server that speaks the OpenAI chat format, such as Ollama, vLLM or llama.cpp. Write your questions and the answers you expect, one per line. Then give the address and the name of your model:

```sh
printf '%s\n' '{"id":"route","prompt":"Return the queue name BILLING only.","checks":{"exact":"BILLING"}}' > tasks.jsonl
quantcheck endpoint --tasks tasks.jsonl --url http://127.0.0.1:8080/v1 --model my-model \
    --save-answers answers.jsonl --min-passed 1
```

`"status": "within_limits"` means that enough answers were right.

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

[The format of the answers, and all rules for a right answer](../examples/text/README.md).

## Compare a quantized file with its original

You need [llama.cpp](https://github.com/ggml-org/llama.cpp) and any plain text file of 10 KB or more. This example downloads 359 MB from Hugging Face:

```sh
quantcheck compare \
    --reference hf:unsloth/SmolLM2-135M-Instruct-GGUF/SmolLM2-135M-Instruct-F16.gguf \
    --quantized hf:unsloth/SmolLM2-135M-Instruct-GGUF/SmolLM2-135M-Instruct-Q2_K.gguf \
    --text my-text.txt --chunks 4 --out-dir my-comparison
```

If llama.cpp is not on your `PATH`, add `--llama-bin FOLDER`. For files on your disk, give their paths instead of `hf:...`. Exit code 1 means that the quantized file is much worse at predicting your text.

**More:** [every command, option and limit](cli-reference.md)
