# QuantCheck

**Some quantized models do not work at all, and nothing warns you. QuantCheck finds out before you ship one.**

`qwen2.5-coder:3b-instruct-q2_K` is in Ollama's official library. Asked to write a small Python function, its answer begins:

```
 program9 demon
bil: bil
 mess( sports
yun is

 Audi
 program
 program
 program
```

It downloads and runs without an error. It solved 0 of 164 coding tasks. The 4-bit version of the same model solved 132.

It is not the only one. We tested 305 official Ollama tags that can write code, and seven did not work.

## Try it now

No model, no GPU, no other packages. You need Python 3.9 or newer:

```sh
pip install llm-quantcheck
quantcheck demo
```

[Explore the results in your browser](https://huggingface.co/spaces/aditiPatodiya/quantcheck).

<a name="quick-start-with-a-local-code-model"></a>

## Check your own model

With one file and llama.cpp, run `quantcheck quick --gguf FILE.gguf`. No reference model is needed.

For a running Ollama or llama.cpp server, run

```sh
quantcheck quick --list
quantcheck quick --model NAME
```

It asks 22 easy questions and [shows what went wrong](https://github.com/aditi-p31/quantcheck/blob/main/docs/quick.md). For this example we damaged the file of a real model:

```
my-model: 0 of 22 easy tasks passed. FLAGGED, at least 17 must pass.

  Question                                    Answer              Problem
  What color is a ripe banana? Answer ...     888888888888888...  wrong answer
```

Other checks:

| You have | Use |
|---|---|
| Several builds | [`quantcheck sweep`](https://github.com/aditi-p31/quantcheck/blob/main/docs/sweep.md) |
| Files and your own prompts | [Which file should I ship?](https://github.com/aditi-p31/quantcheck/blob/main/docs/choose.md) |
| Answers for human review | [`quantcheck label`](https://github.com/aditi-p31/quantcheck/blob/main/docs/label.md) |
| Names and numbers in translations | [`--pack translation`](https://github.com/aditi-p31/quantcheck/blob/main/docs/packs-reference.md#pack-translation) |
| Rewrites in live captions | [`quantcheck flicker`](https://github.com/aditi-p31/quantcheck/blob/main/docs/flicker.md) |
| A model that calls tools | [`quantcheck tools`](https://github.com/aditi-p31/quantcheck/blob/main/docs/tools.md) |
| Your own questions for a running server | [`quantcheck endpoint`](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli.md#ask-a-running-server) |
| A GGUF file and its full-precision original, on your disk or on Hugging Face | [`quantcheck compare`](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli.md#compare-a-quantized-file-with-its-original) |
| A code model in Ollama | [`quantcheck screen`](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli-reference.md#code-screen), the 15-task test from the study |
| Saved answers from any model | [`quantcheck text`](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli.md#check-answers-that-you-saved) |

`quantcheck doctor` shows what your machine still needs.

**Do you use Claude Code, Codex, Cursor or another coding agent?** [Install the skill](https://github.com/aditi-p31/quantcheck/blob/main/docs/agent-skill.md) and just ask: "Is this model broken?"

## What you can find out

- **Does this model work at all?** Broken builds repeat themselves, stop early or answer nonsense. The quick check flags cut-off and empty answers.
- **Did the new build break something the old one could do?** Two builds can have the same score and still fail different questions. [Compare them question by question](https://github.com/aditi-p31/quantcheck/blob/main/examples/text/README.md).
- **Can my release pipeline catch this?** Yes. Set a limit, and a bad result ends with an error code. There is a [CI example](https://github.com/aditi-p31/quantcheck/blob/main/examples/text/ci/README.md) that you can run without a model.

## Found a broken model?

First try the 4-bit version (`q4_K_M`) of the same model. If that fails too, the model may be too weak for the task. In the study, all seven broken tags were small models at 2 or 3 bits, and for four of them the next size up was broken too.

Then [tell us which one it was](https://github.com/aditi-p31/quantcheck/issues/new?template=screen.md), so others can avoid it.

## Good to know

- **A pass is not a promise.** The checks are short. Test your own task too.
- **`quantcheck screen` runs code that the model wrote.** Use a virtual machine or a container.
- **Your prompts and answers stay on your computer,** unless the model you ask runs somewhere else.
- **The name is `llm-quantcheck`.** The PyPI package named `quantcheck` is a different project.

**More:** [short guide](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli.md) · [all commands in detail](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli-reference.md) · [the study and its data](https://github.com/aditi-p31/quantcheck/blob/main/docs/reference.md) · [reproduce the paper](https://github.com/aditi-p31/quantcheck/blob/main/docs/reference.md#reproduce-the-papers-numbers) · [dataset](https://huggingface.co/datasets/aditiPatodiya/quantcheck-audit)

## Cite

QuantCheck comes from the paper [*Broken on Arrival*](https://arxiv.org/abs/2609.05881), accepted at the TrustAI-BD workshop of IEEE BigData 2026:

```bibtex
@article{patodiya2026brokenonarrival,
  title   = {Broken on Arrival: Non-Functional Quantized {LLM} Artifacts in
             Public Model Registries and How to Catch Them},
  author  = {Patodiya, Aditi},
  journal = {arXiv preprint arXiv:2609.05881},
  year    = {2026},
  doi     = {10.48550/arXiv.2609.05881},
  url     = {https://arxiv.org/abs/2609.05881}
}
```

The tool and the data are archived at [10.5281/zenodo.24211655](https://doi.org/10.5281/zenodo.24211655). The code is MIT licensed. The audit data is CC BY 4.0.
