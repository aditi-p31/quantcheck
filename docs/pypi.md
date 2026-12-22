# QuantCheck

Check a quantized LLM file before you release it. QuantCheck compares saved answers with your
own tasks, compares a GGUF build with a full-precision reference, runs a small code screen and
verifies saved records offline.

## Install

Python 3.9 or newer, no other packages.

```sh
python3 -m pip install llm-quantcheck
quantcheck demo           # offline example, no model needed
quantcheck doctor         # what is ready on this machine
quantcheck quick --list   # models on a running server of this machine
```

If the command `quantcheck` is not found, run `python3 -m llm_quantcheck` in its place.

With pipx: `pipx install llm-quantcheck`.
With uv: `uvx llm-quantcheck demo`.

The package name is `llm-quantcheck`. The PyPI package named `quantcheck` is a different project.

## Sub-commands

| Command | What it does | Needs |
|---|---|---|
| `quantcheck demo` | run an offline demo: `text` (default), `code` or `ci` | nothing |
| `quantcheck verify` | check a saved code screen record folder | nothing |
| `quantcheck digests` | compare saved model digests with seven historical records | nothing |
| `quantcheck text --answers` | check saved answers against your own tasks | nothing |
| `quantcheck text --model` | run your own tasks on one local GGUF | llama.cpp |
| `quantcheck endpoint` | ask a running server your own tasks and check the answers | an OpenAI-compatible server |
| `quantcheck quick` | first check of one model with bundled tasks | an OpenAI-compatible server or llama.cpp |
| `quantcheck sweep` | the same tasks on many builds, in one table | OpenAI-compatible servers or llama.cpp |
| `quantcheck packs` | list the bundled task files | nothing |
| `quantcheck convert-chat` | turn saved chat requests and replies into an answers file | nothing |
| `quantcheck check-exports` | CI job: compare a candidate export with a reference | QC_ settings, see `--help` |
| `quantcheck review` | CI job: turn one check into a pass or hold decision with a receipt | QC_ settings, see `--help` |
| `quantcheck compare` | compare GGUF builds with a full-precision reference | llama.cpp |
| `quantcheck hub ls`, `quantcheck fetch` | list or download GGUF files on the Hugging Face Hub | a network connection |
| `quantcheck screen` | run the 15-task code screen on one Ollama tag | Ollama and EvalPlus, on macOS or Linux |
| `quantcheck card` | print a short public text about one saved result, or check such a text | nothing |
| `quantcheck doctor` | show what is installed and which sub-commands are ready | nothing |

`compare` and `text --model` also take a file on the Hugging Face Hub, as `hf:OWNER/REPO/FILE.gguf`.
`endpoint` checks the answers of a server and records what it reports about itself. It cannot verify the model file behind it.

The code screen runs programs written by a model. Use a test machine or container without
private files or credentials.

## Licence

The code is under the MIT License. The task packs `smoke` and `format` are not in the list of `LICENSE-DATA`, so they fall under
the licence of the code. The files that `LICENSE-DATA` lists are under CC BY 4.0. One of them, `smoke_suite_v1.json` of the
code screen, is in this package.

## Cite

- The paper: Aditi Patodiya, "Broken on Arrival: Non-Functional Quantized LLM Artifacts in Public Model Registries and How to
  Catch Them", 2026, [arXiv:2609.05881](https://arxiv.org/abs/2609.05881), DOI 10.48550/arXiv.2609.05881.
- The archive of the tool and the data: DOI [10.5281/zenodo.24211655](https://doi.org/10.5281/zenodo.24211655). Name the version
  that `quantcheck --version` prints. The archive can hold another version.

The task packs, `quantcheck quick` and `quantcheck sweep` are newer than the paper and are not evaluated in it.

## More

- [Command guide](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli.md)
- [First check of one model](https://github.com/aditi-p31/quantcheck/blob/main/docs/quick.md)
- [Many builds in one table](https://github.com/aditi-p31/quantcheck/blob/main/docs/sweep.md)
- [Bundled tasks](https://github.com/aditi-p31/quantcheck/blob/main/docs/packs.md)
- [GitLab CI and Jenkins](https://github.com/aditi-p31/quantcheck/blob/main/docs/ci.md)
- [Result cards](https://github.com/aditi-p31/quantcheck/blob/main/docs/card.md)
- [Check your own answers](https://github.com/aditi-p31/quantcheck/blob/main/examples/text/README.md)
- [CI example](https://github.com/aditi-p31/quantcheck/blob/main/examples/ci/README.md)
- [Full README](https://github.com/aditi-p31/quantcheck/blob/main/README.md)
- [Paper](https://arxiv.org/abs/2609.05881)
- [Browser demo](https://huggingface.co/spaces/aditiPatodiya/quantcheck)
