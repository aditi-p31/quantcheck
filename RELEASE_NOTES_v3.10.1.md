# QuantCheck 3.10.1

`python3 -m pip install --upgrade llm-quantcheck`

**Fixed: `quantcheck label` left out a question when every model file gave an empty answer to it.** The page now shows the question and the counts include it, so they agree with `empty_answers` in the table of the sweep. Labels that you saved with 3.9.0 or 3.10.0 stay valid and count these answers too. Nothing has to run again.

**Labels can be Hindi words**, for example `--words "सही,गलत,अनिश्चित"`. Accents in other languages work too.

The other commands, the scoring rules and the study data are unchanged from 3.10.0.
