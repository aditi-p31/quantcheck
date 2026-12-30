# QuantCheck 3.13.0

`python3 -m pip install --upgrade 'llm-quantcheck[schema]'`

Two new optional checks for `quantcheck tools`, for models that hand work to other software.

- **Is the request complete?** `--validate-schema` checks every tool call against your own tool definition. A call that names the right team but leaves out the required summary now fails.
- **Did the model get enough context?** `--min-ollama-context 64000` reads the window Ollama is really using after each reply. A smaller window stops the run, even if you asked for a larger one.

Try both with [two example support requests](docs/tools-reference.md).

A complete request can still say the wrong thing, so read the answers too. Without the new options, no extra package is needed and your existing commands work as before. The scoring rules and the study data are unchanged from 3.12.0.
