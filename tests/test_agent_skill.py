"""The agent skill names only commands and options that quantcheck has, and keeps to the limits of the skill format."""
import contextlib
import io
import json
from pathlib import Path
import re
import shlex
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from llm_quantcheck import cli  # noqa: E402

NAME = "check-quantized-model"
SKILL = ROOT / "skills" / NAME / "SKILL.md"
GUIDE = ROOT / "docs/agent-skill.md"


def help_of(*command):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            code = cli.main([*command, "--help"])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue()


def commands(text):
    """Every quantcheck command line in the code blocks and between single backticks."""
    blocks = re.findall(r"^```sh\n(.*?)^```", text, re.M | re.S)
    lines = [line for block in blocks for line in block.replace("\\\n", " ").splitlines()]
    lines += re.findall(r"`(quantcheck [^`\n]+)`", re.sub(r"^```.*?^```", "", text, flags=re.M | re.S))
    return [shlex.split(line) for line in lines if line.startswith("quantcheck ")]


def front_matter(text):
    head = re.match(r"---\n(.*?)\n---\n", text, re.S).group(1)
    return dict(re.findall(r"^([a-z-]+): *(.*)$", head, re.M)), text[len(head) + 9:]


class AgentSkill(unittest.TestCase):
    def test_every_command_and_option_exists(self):
        found = commands(SKILL.read_text("utf-8"))
        self.assertGreater(len(found), 15)
        for words in found:
            words = words[1:]
            if words == ["--version"]:
                continue
            sub = words[:2] if words[0] == "hub" else words[:1]
            code, text = help_of(*sub)
            self.assertEqual(code, 0, "no such command: " + " ".join(sub))
            for word in words:
                if word.startswith("--"):
                    self.assertRegex(text, re.escape(word) + r"(?![\w-])", " ".join(words))

    def test_options_named_alone_exist(self):
        text = "".join(help_of(sub)[1] for sub in ("quick", "sweep", "tools"))
        for option in re.findall(r"`(--[a-z-]+)", SKILL.read_text("utf-8")):
            self.assertRegex(text, re.escape(option) + r"(?![\w-])")

    def test_the_format(self):
        """https://agentskills.io/specification, and names that no agent refuses"""
        fields, body = front_matter(SKILL.read_text("utf-8"))
        self.assertLessEqual(set(fields), {"name", "description", "license", "compatibility", "metadata"})
        self.assertEqual(fields["name"], SKILL.parent.name)
        self.assertRegex(NAME, r"^[a-z0-9]+(-[a-z0-9]+)*$")
        description = json.loads(fields["description"])
        self.assertLessEqual(len(description), 1024)
        self.assertNotRegex(description, "[<>]")
        self.assertLessEqual(len(json.loads(fields["compatibility"])), 500)
        self.assertLess(len(body.splitlines()), 500)
        self.assertLess(len(body.split()), 1500)
        self.assertNotRegex(body, r"\$\d|curl|wget|\| *(ba|z)?sh\b")

    def test_the_marketplace_file_and_the_guide_name_the_skill(self):
        market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text("utf-8"))
        plugin = market["plugins"][0]
        self.assertEqual((ROOT / plugin["source"] / plugin["skills"][0] / NAME / "SKILL.md").resolve(), SKILL)
        guide = GUIDE.read_text("utf-8")
        self.assertIn("claude plugin install %s@%s" % (plugin["name"], market["name"]), guide)
        self.assertIn("--skill " + NAME, guide)


if __name__ == "__main__":
    unittest.main()
