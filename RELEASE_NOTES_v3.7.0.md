# quantcheck v3.7.0

The first version on PyPI: `pip install llm-quantcheck`. The command is `quantcheck`.

- `quantcheck quick` asks a running model 22 easy questions and shows which answers are wrong. With `--baseline` it names what an earlier build could do and the new one cannot.
- `quantcheck sweep` does the same for several builds and prints one table.
- `quantcheck tools` checks if a model still calls tools (functions) properly, for people who build agents.
- `quantcheck endpoint` asks any OpenAI-compatible server your own questions.
- `quantcheck card` prints a short text about a result that others can check.
- A GitHub Action, and examples for GitLab CI and Jenkins.
- `quantcheck demo` needs no model, and `quantcheck doctor` shows what your machine still needs.
- The checks of version 3.6 are now sub-commands: `compare`, `screen` and `text`. The scripts in `harness/` still work.

`quick`, `sweep` and `tools` are newer than the paper and are not evaluated in it. No study data or analysis value changes.
