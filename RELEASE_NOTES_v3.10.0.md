# QuantCheck 3.10.0

`python3 -m pip install --upgrade llm-quantcheck`

**New: `quantcheck flicker`, for live captions and translation.** A sentence grows while the speaker talks, and some models rewrite text that people are already reading. The command counts how often, from the saved answers of `quick` or `sweep`. `--max-rewritten` turns it into a check for a release. [The guide](docs/flicker.md) has a real example and 18 captions to start with, for Spanish and for Chinese.

The other commands, the scoring rules and the study data are unchanged from 3.9.0.
