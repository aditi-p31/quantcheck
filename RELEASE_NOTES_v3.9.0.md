# QuantCheck 3.9.0

`python3 -m pip install --upgrade llm-quantcheck`

**New: `quantcheck label`.** Read the answers of all your model files side by side, without seeing which file wrote them, and label each one. The same command then counts the labels of each file, shows what changed against a baseline and where a person and the automatic check do not agree. [The guide](docs/label.md) has a real example.

`quantcheck report FOLDER --labels labels.json` adds the counts to the one-page report, without any question or answer in it.

The other commands, the scoring rules and the study data are unchanged from 3.8.2.
