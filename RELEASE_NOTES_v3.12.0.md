# QuantCheck 3.12.0

`python3 -m pip install --upgrade llm-quantcheck`

**New: results for each language or topic.** Give each question a `tag`, such as `"hindi"`. `quantcheck report` and `quantcheck label` then count each tag on its own. A model can pass every English question and fail the same ones in Hindi, and one total hides that.

It also works on runs that you made with an older version. [The guide](docs/label.md#2-count-the-labels) has a real example.

The scoring rules and the study data are unchanged from 3.11.0.
