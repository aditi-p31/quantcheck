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
2. **Environment.** GitHub creates the environment `pypi` in the first run. To make each upload wait for a person, add a
   required reviewer to it in the repository settings.
3. **Version.** Set the same value, for example `3.7.0`, in these three places:
   `__version__` in `src/llm_quantcheck/__init__.py`, `version` in `CITATION.cff` and `VERSION` in
   `harness/compare_fp16.py`. A test and the release workflow both stop if they differ.
4. **Checks.** Get one green run of the full "Check QuantCheck" matrix on the release commit,
   through a pull request, a push to `main` or the "Run workflow" button.
5. **Release.** Push a tag, `v` plus the version, for example `v3.7.0`, on that commit.
   The workflow runs the checks again, builds the files and uploads them. If the environment has a reviewer, the upload waits
   for that person. A GitHub release is a separate step. It also makes a new Zenodo version.
6. **Pages.** In `README.md` and `docs/cli.md`, put `pip install llm-quantcheck` in place of the lines from
   `git clone` to `pip install .`, and remove "It is not on PyPI yet." In `docs/cli-reference.md`, remove the two sentences
   about installing from a checkout before the first release. Do this in a small pull request after the upload in
   step 5, so that nobody meets a command that fails.
7. **Test.** In a clean environment, run the first commands of both pages.

For later releases, repeat steps 3 to 5 and step 7.
