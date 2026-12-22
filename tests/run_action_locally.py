"""Run the shell step of action.yml on this machine, the way GitHub calls it.

GITHUB_ACTION_PATH points at this checkout. GITHUB_OUTPUT, GITHUB_STEP_SUMMARY and RUNNER_TEMP point
into a scratch folder. This is a stand-in for the runner, not the runner itself. Example:

    python3 tests/run_action_locally.py SCRATCH check=code record=examples/intoto/qwen2.5-coder-3b-instruct-q2_K
"""
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
ACTION = ROOT / "action.yml"


def read_action(text=None):
    """Return ({input: default}, {variable: input}, shell script) from action.yml. It has a fixed, simple layout."""
    text = ACTION.read_text(encoding="utf-8") if text is None else text
    inputs = text.split("\ninputs:\n", 1)[1].split("\noutputs:\n", 1)[0]
    defaults = {name: (re.findall("(?m)^    default: '(.*)'$", body) or [""])[0]
                for name, body in re.findall(r"(?m)^  ([\w-]+):\n((?:    .*\n?)+)", inputs)}
    step = text.split("\n  steps:\n", 1)[1]
    variables = dict(re.findall(r"(?m)^        (\w+): \$\{\{ inputs\.([\w-]+) \}\}$", step))
    script = re.sub("(?m)^ {8}", "", step.split("      run: |\n", 1)[1])
    return defaults, variables, script


def find_bash():
    """The bash that the runner uses, or None. On Windows that is the one of Git. The one in System32 starts Linux."""
    if os.name != "nt":
        return shutil.which("bash")
    git = shutil.which("git")
    places = [folder / "bin" / "bash.exe" for folder in Path(git).parents] if git else []
    return next((str(place) for place in places if place.is_file()), None)


def run_action(folder, path=None, cwd=ROOT, checkout=ROOT, **given):
    """Run the step with these inputs. Returns (exit code, outputs, job summary, log)."""
    bash = find_bash()
    if not bash:
        raise RuntimeError("bash is needed. On Windows, install Git")
    defaults, variables, script = read_action()
    given = {name.replace("_", "-"): str(value) for name, value in given.items()}
    unknown = set(given) - set(defaults)
    if unknown:
        raise ValueError("action.yml has no input %s" % ", ".join(sorted(unknown)))
    folder = Path(folder).resolve()
    files = {name: folder / name.lower() for name in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY")}
    for file in files.values():
        file.write_bytes(b"")
    (folder / "step.sh").write_bytes(script.encode("utf-8"))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("QUANTCHECK_", "PYTHON"))}
    env.update({name: str(file) for name, file in files.items()}, RUNNER_TEMP=str(folder),
               GITHUB_ACTION_PATH=str(checkout))
    env.update({name: given.get(source, defaults[source]) for name, source in variables.items()})
    if path is not None:
        env["PATH"] = path
    # The options that the runner uses for "shell: bash".
    proc = subprocess.run([bash, "--noprofile", "--norc", "-e", "-o", "pipefail", str(folder / "step.sh")],
                          cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
    outputs = dict(line.split("=", 1) for line in files["GITHUB_OUTPUT"].read_text(encoding="utf-8").splitlines())
    return (proc.returncode, outputs, files["GITHUB_STEP_SUMMARY"].read_text(encoding="utf-8"),
            (proc.stdout + proc.stderr).decode("utf-8", "replace"))


if __name__ == "__main__":
    if len(sys.argv) < 2 or not all("=" in a for a in sys.argv[2:]):
        sys.exit("usage: run_action_locally.py SCRATCH_FOLDER [INPUT=VALUE ...]")
    code, found, summary, log = run_action(sys.argv[1], **dict(a.split("=", 1) for a in sys.argv[2:]))
    print("exit code: %d\noutputs: %s\n--- log\n%s--- job summary\n%s" % (
        code, found, log.replace("\r\n", "\n"), summary), end="")
    sys.exit(code)
