# Releasing to PyPI

Follow this order for the first release. Steps 1, 2 and 5 need the owner's accounts.

1. **Pending trusted publisher.** On pypi.org, open the account's Publishing page and add a
   pending publisher for GitHub with these values:

   | Field | Value |
   |---|---|
   | PyPI project name | `llm-quantcheck` |
   | Owner | `aditi-p31` |
   | Repository name | `quantcheck` |
   | Workflow name | `publish.yml` |
   | Environment name | `pypi` |

   A pending publisher does not reserve the name. Anyone can still take `llm-quantcheck` until
   the first upload, so do not wait long between this step and step 5.
2. **Environment.** In the GitHub repository settings, create an environment named `pypi` and add
   a required reviewer. The upload then waits for that person.
3. **Version.** Set the same value, for example `3.7.0`, in these three places:
   `__version__` in `src/llm_quantcheck/__init__.py`, `version` in `CITATION.cff` and `VERSION` in
   `harness/compare_fp16.py`. A test and the release workflow both stop if they differ.
4. **Checks.** Get one green run of the full "Check QuantCheck" matrix on the release commit,
   through a pull request, a push to `main` or the "Run workflow" button.
5. **Release.** Publish a GitHub release with the tag `v` plus the version, for example `v3.7.0`.
   The workflow runs the checks again, builds the files and uploads them after the review.
6. **README.** Add the Install block below to `README.md` in a small pull request and merge it.
   In `docs/cli.md`, remove the sentence about installing from a checkout before the first release.
7. **Test.** In a clean environment, run the commands of the Install block.

For later releases, repeat steps 3 to 5 and step 7.

## The Install block for the README

`pip install llm-quantcheck` works only after the upload in step 5. So the block is not in the
README before that, and no visitor meets a command that fails. After the upload, put this text
above the "Start here" table of the README:

````markdown
**Install.** Python 3.9 or newer, no other packages. The package name is `llm-quantcheck`. The PyPI package named `quantcheck` is a different project.

```sh
pip install llm-quantcheck
quantcheck demo      # offline example, no model needed
quantcheck doctor    # what is ready on this machine
```

With pipx: `pipx install llm-quantcheck`.
With uv: `uvx llm-quantcheck demo`.
`compare` and `text --model` also take a file on the Hugging Face Hub, as `hf:OWNER/REPO/FILE.gguf`.
`quantcheck endpoint` asks a running OpenAI-compatible server your own tasks and checks the answers.
The `python3 harness/...` commands below still work from a checkout. [All sub-commands](docs/cli.md).
````
