# QuantCheck

**Some quantized models do not work at all, and nothing warns you. QuantCheck finds out before you ship one.**

Ollama's official library has a 2-bit build of `qwen2.5-coder:3b` that downloads and runs without an error. It solved 0 of 164
coding tasks. The 4-bit build of the same model solved 132.

## Try it

```sh
pip install llm-quantcheck
quantcheck demo
```

The demo needs no model and no network. You need Python 3.9 or newer and no other packages. `uvx llm-quantcheck demo` and
`pipx install llm-quantcheck` work too.

## Check your own model

With llama.cpp installed, check one local file with `quantcheck quick --gguf FILE.gguf`. This starts a temporary server and needs no reference model.

For a running Ollama or llama.cpp server, run

```sh
quantcheck quick --list
quantcheck quick --model NAME
```

It asks 22 easy questions. For this example we damaged the file of a real model:

```
my-model: 0 of 22 easy tasks passed. FLAGGED, at least 17 must pass.

  Question                                    Answer              Problem
  What color is a ripe banana? Answer ...     888888888888888...  wrong answer
```

| You want to | Use |
|---|---|
| Test names, numbers and partial captions | [`quantcheck quick --model NAME --pack translation`](https://github.com/aditi-p31/quantcheck/blob/main/docs/packs-reference.md#pack-translation) |
| Check several builds in one table | [`quantcheck sweep`](https://github.com/aditi-p31/quantcheck/blob/main/docs/sweep.md) |
| See if a model still calls tools properly | [`quantcheck tools`](https://github.com/aditi-p31/quantcheck/blob/main/docs/tools.md) |
| Ask a running server your own questions | [`quantcheck endpoint`](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli.md#ask-a-running-server) |
| Check answers that you saved | [`quantcheck text`](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli.md#check-answers-that-you-saved) |
| Compare a GGUF file with its full-precision original | [`quantcheck compare`](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli.md#compare-a-quantized-file-with-its-original) |
| Test a code model in Ollama | [`quantcheck screen`](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli-reference.md#code-screen) |
| Stop a release when a new build is worse | the [GitHub Action](https://github.com/aditi-p31/quantcheck/blob/main/docs/action.md), or [GitLab and Jenkins](https://github.com/aditi-p31/quantcheck/blob/main/docs/ci.md) |
| Let a person judge the answers, without seeing which file wrote them | [`quantcheck label`](https://github.com/aditi-p31/quantcheck/blob/main/docs/label.md) |
| See if a live translation keeps rewriting its text | [`quantcheck flicker`](https://github.com/aditi-p31/quantcheck/blob/main/docs/flicker.md) |
| Show a result to people who do not read logs | [`quantcheck report`](https://github.com/aditi-p31/quantcheck/blob/main/docs/report.md) |
| Show a result that others can check | [`quantcheck card`](https://github.com/aditi-p31/quantcheck/blob/main/docs/card.md) |

`quantcheck --help` lists every command. `quantcheck doctor` shows what your machine still needs.

## Good to know

- **A pass is not a promise.** The checks are short. Test the model on your own task too.
- **`quantcheck screen` runs code that the model wrote.** Use a virtual machine or a container without private files.
- **Your prompts and answers stay on your computer,** unless the model you ask runs somewhere else.
- **A server can name any model.** `quick`, `sweep` and `endpoint` record what it reports and cannot verify the file behind it.
- **The name is `llm-quantcheck`.** The PyPI package named `quantcheck` is a different project.

## Cite

- The paper: Aditi Patodiya, "Broken on Arrival: Non-Functional Quantized LLM Artifacts in Public Model Registries and How to
  Catch Them", 2026, [arXiv:2609.05881](https://arxiv.org/abs/2609.05881), DOI 10.48550/arXiv.2609.05881.
- The archive of the tool and the data: DOI [10.5281/zenodo.24211655](https://doi.org/10.5281/zenodo.24211655). Name the version
  that `quantcheck --version` prints. The archive can hold another version.

`quantcheck quick`, `quantcheck sweep`, `quantcheck tools` and their questions are newer than the paper and are not evaluated in it.

## Licence

The code is under the MIT License. The questions of `quick`, `sweep` and `tools` are not in the list of `LICENSE-DATA`, so they fall under
the licence of the code. The files that `LICENSE-DATA` lists are under CC BY 4.0. One of them, `smoke_suite_v1.json` of the
code screen, is in this package.

**More:** [source and guides](https://github.com/aditi-p31/quantcheck) · [all commands in detail](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli-reference.md) · [the study and its data](https://github.com/aditi-p31/quantcheck/blob/main/docs/reference.md) · [try it in your browser](https://huggingface.co/spaces/aditiPatodiya/quantcheck)
