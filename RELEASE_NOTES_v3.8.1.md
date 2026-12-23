# QuantCheck 3.8.1

`pip install --upgrade llm-quantcheck`

- `quantcheck tools --model staging --reported-model build-42` requires every server reply to name the expected build. The default still supports servers that omit the model name.
- Tool checks reject ambiguous replies and mismatched baseline metadata. Invalid call types and IDs fail the task. Numbers in text are checked more carefully, including decimals and exponents.
- The command list and quick start now show how to check a GGUF file directly with llama.cpp.

Run the baseline again if an old result lacks the metadata needed for comparison. The published study and its data are unchanged.
