# QuantCheck • offline model digest comparison

Use this check when deciding which Ollama tags merit a fresh functional test. It compares saved model-layer identifiers with seven records from the 12 August 2026 census. It also recognizes historical identifiers under other names. It never queries a registry, downloads a model or executes generated code. It makes no claim about any tag today.

## Run the examples

From the repository root, with Python 3.9 or later and no extra packages, run

```sh
python3 -B -m unittest discover -s tests -p test_digests.py
python3 -B harness/check_digests.py --verify-sources rerun-2026-10/serial
python3 -B harness/check_digests.py --snapshot examples/digests/example.json
```

The first command runs ten tests. The second checks the exact bytes of both included inputs and reconstructs all seven rows. The last command intentionally exits **1**. The synthetic example includes a matching tag, a made-up change and an alias whose digest also appears under another name. None are live observations.

To join a verified screen to its census entry, use this example.

```sh
python3 harness/check_digests.py --screen-dir examples/intoto/qwen2.5-coder-3b-instruct-q2_K
```

The example matches the historical model layer and exits 0 **even though the
saved screen calls for review**. Use `intoto.py verify-run --fail-on-flag`
for the score gate. The output separates the census runtime from the recorded
screen’s date, served template and runtime. The pinned census files do not provide
template digests. That field remains null and a current retest remains unknown.
Keep a dated record of the exact configuration you actually screen.

For a real comparison use an existing local manifest and supply its exact tag, or pass a JSON object like `example.json` that maps each observed tag to a lowercase `sha256:` model-layer digest. Keep the source location and observation time with that file.

```sh
python3 -B harness/check_digests.py --manifest saved-manifest.json --tag qwen2.5-coder:3b-instruct-q2_K
```

The manifest reader looks for exactly one layer of type `application/vnd.ollama.image.model`. The caller supplies the tag. The script reads reported digests only. It cannot authenticate the input, confirm the actual bytes, or detect changes to the runtime or chat template.

| Exit | Meaning | How to act |
|---|---|---|
| 0 | Every supplied pair matched its historical record, or source verification succeeded. | Check `unobserved_fixture_tags` before claiming coverage. A match gives no functional clearance. |
| 1 | At least one observed tag has a different digest or lies outside this sample. | Review `historical_tag_for_observed_digest` for aliasing. Test the exact build and template before drawing conclusions. |
| 2 | Input, arguments or source verification failed. | Correct the input. No outcome is available. |

An absent tag means unobserved. A different digest alone proves no improvement. All comparisons return `functional_status: not_evaluated`. Do not use this checker as a release approval.

## Source and attribution

The historical results come from Aditi Patodiya, [Broken on Arrival](https://arxiv.org/abs/2609.05881v3), 2026. The [published per-tag digests](https://github.com/aditi-p31/quantcheck/blob/63c97d8da3df7e691f41b987fe60928414e68a9c/rerun-2026-10/serial/census_digests.json) were joined with the [seven suspects and their HumanEval+ counts](https://github.com/aditi-p31/quantcheck/blob/63c97d8da3df7e691f41b987fe60928414e68a9c/rerun-2026-10/serial/numbers_regroup.json#L66-L102) by tag. The source server log is [unreleased](https://github.com/aditi-p31/quantcheck/blob/63c97d8da3df7e691f41b987fe60928414e68a9c/PROVENANCE.md#L21-L28). These seven records are a selected subset. Other tags also had low full-run scores.

The two unchanged files in `rerun-2026-10/serial/` are © 2026 Aditi Patodiya. The selected, renamed fields in `seven-tags.json` and the illustrative subset in `example.json` derive from those inputs. The example adds synthetic observations. Data reuse follows the [source license](https://github.com/aditi-p31/quantcheck/blob/63c97d8da3df7e691f41b987fe60928414e68a9c/LICENSE-DATA), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Keep this attribution with redistributed data.
