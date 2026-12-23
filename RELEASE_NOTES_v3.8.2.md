# QuantCheck 3.8.2

`python3 -m pip install --upgrade llm-quantcheck`

This patch keeps the [3.8.1 tool checks](RELEASE_NOTES_v3.8.1.md), including model identity verification and stricter scoring of tool calls. Existing 3.7.0 and 3.8.0 baselines remain usable.

The temperature test now ignores the local server address when checking for a default score limit. A port such as 41767 could previously fail the test. The release checks use Intel macOS runners alongside Linux and Windows, with extra time for clean installations. The scoring rules and study data are unchanged from 3.8.1.
