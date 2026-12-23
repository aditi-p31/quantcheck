# QuantCheck

**Some quantized models do not work at all, and nothing warns you. QuantCheck finds out before you ship one.**

`qwen2.5-coder:3b-instruct-q2_K` is in Ollama's official library. Asked to write a small Python function, it answers:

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

## Try it in ten seconds

No model, no GPU, no other packages. You need Python 3.9 or newer:

```sh
git clone --depth 1 https://github.com/aditi-p31/quantcheck
cd quantcheck && pip install .
quantcheck demo
```

You can also [explore the results in your browser](https://huggingface.co/spaces/aditiPatodiya/quantcheck).

<a name="quick-start-with-a-local-code-model"></a>

## Check your own model

| You have | Use |
|---|---|
| A model on a running server (Ollama, vLLM, llama.cpp) | [`quantcheck endpoint`](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli.md#ask-a-running-server) with your own questions |
| A GGUF file and its full-precision original | [`quantcheck compare`](https://github.com/aditi-p31/quantcheck/blob/main/docs/reference.md#checking-any-gguf-before-you-ship) |
| A code model in Ollama | [`quantcheck screen`](https://github.com/aditi-p31/quantcheck/blob/main/docs/reference.md#quick-start-with-a-local-code-model), the 15-task test from the study |
| Saved answers from any model | [`quantcheck text`](https://github.com/aditi-p31/quantcheck/blob/main/examples/text/README.md) |
| A file on Hugging Face | put `hf:OWNER/REPO/FILE.gguf` where a file name goes |

`quantcheck doctor` shows what your machine still needs for each one.

## What you can find out

- **Does this model work at all?** Broken builds repeat themselves, stop early or answer nonsense. QuantCheck counts them as failed.
- **Did the new build break something the old one could do?** Two builds can have the same score and still fail different questions. [Compare them question by question](https://github.com/aditi-p31/quantcheck/blob/main/examples/text/README.md).
- **Can my release pipeline catch this?** Yes. Every check has an exit code, and there is a [CI example](https://github.com/aditi-p31/quantcheck/blob/main/examples/text/ci/README.md) that you can run without a model.

## Found a broken model?

First try the same model one size up. In the study, all seven broken tags were small models at the lowest sizes (2 or 3 bits). A build of the same size made with an importance matrix can work: for the model above it solved 106 to 113 of 164 tasks.

Then [tell us which one it was](https://github.com/aditi-p31/quantcheck/issues/new?template=screen.md), so others can avoid it.

## Good to know

- **A pass is not a promise.** The checks are short. Test the model on your own task too.
- **`quantcheck screen` runs code that the model wrote.** Use a virtual machine or a container.
- **Your prompts and answers stay on your computer,** unless you point QuantCheck at a server somewhere else.
- **It is not on PyPI yet.** The PyPI package named `quantcheck` is a different project.

**More:** [all commands](https://github.com/aditi-p31/quantcheck/blob/main/docs/cli.md) · [all options and limits](https://github.com/aditi-p31/quantcheck/blob/main/docs/reference.md) · [reproduce the paper](https://github.com/aditi-p31/quantcheck/blob/main/docs/reference.md#reproduce-the-papers-numbers) · [dataset](https://huggingface.co/datasets/aditiPatodiya/quantcheck-audit)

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

The code is MIT licensed. The audit data is CC BY 4.0.
