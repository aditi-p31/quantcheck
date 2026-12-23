# Check a new build on GitLab CI or Jenkins

These two jobs ask your current model and a new one the same 22 easy questions. If the new one fails a question that the current one passed, the job fails.

**Neither example was run on its system.** We took the keys from the documentation of [GitLab](https://docs.gitlab.com/ci/yaml/) and [Jenkins](https://www.jenkins.io/doc/book/pipeline/syntax/) on 2026-12-22.

Replace these parts:

- `FULL_COMMIT_SHA`: the 40 digits of a commit of this repository that has `quantcheck sweep`
- `MODEL-SERVER`, `MODEL-NOW`, `MODEL-NEW`: the address of your server and the names of the two models
- `model-runner`: the tag or label of a runner that reaches the server

## GitLab CI

```yaml
quantcheck:
  image: python:3.12
  tags:
    - model-runner
  script:
    - git clone https://github.com/aditi-p31/quantcheck quantcheck-src
    - git -C quantcheck-src checkout FULL_COMMIT_SHA
    - python3 -m pip install ./quantcheck-src
    - >-
      quantcheck sweep --baseline current
      --target "current=https://MODEL-SERVER/v1 MODEL-NOW"
      --target "new=https://MODEL-SERVER/v1 MODEL-NEW"
      --out-dir sweep --junit sweep.xml --json sweep.json
  artifacts:
    when: always
    expire_in: 1 week
    paths:
      - sweep.json
    reports:
      junit: sweep.xml
```

## Jenkins

```groovy
pipeline {
    agent { label 'model-runner' }
    stages {
        stage('QuantCheck') {
            steps {
                sh '''
                    set -e
                    rm -rf quantcheck-src .venv sweep sweep.xml sweep.json
                    git clone https://github.com/aditi-p31/quantcheck quantcheck-src
                    git -C quantcheck-src checkout FULL_COMMIT_SHA
                    python3 -m venv .venv
                    .venv/bin/python -m pip install ./quantcheck-src
                    .venv/bin/quantcheck sweep --baseline current \
                      --target "current=https://MODEL-SERVER/v1 MODEL-NOW" \
                      --target "new=https://MODEL-SERVER/v1 MODEL-NEW" \
                      --out-dir sweep --junit sweep.xml --json sweep.json
                '''
            }
        }
    }
    post {
        always {
            junit 'sweep.xml'
            archiveArtifacts artifacts: 'sweep.json'
        }
    }
}
```

The `rm` line removes the files of an earlier build, because `sweep` does not replace them.

## What you get

Both systems fail the job if the code is not 0. 1 means that a build was flagged, and 4 that a build gave no full result.

`sweep.xml` and `sweep.json` have the names of the failed questions, but not their text and no answers. The folder `sweep` has all of them, so neither example keeps it.

## Change it

- **Accept a small loss:** add `--max-newly-failed N`. The job then passes with up to N new failures.
- **A server with a key:** put the key in a protected variable of your CI system and write `key-env=NAME` at the end of the target.
- **A server without https:** plain `http` to another machine is refused unless you add `--allow-http`.
- **Ask only the new model:** use this command in place of the sweep. It needs the record of an earlier run in a private place:

```sh
quantcheck quick --base-url https://MODEL-SERVER/v1 --model MODEL-NEW --baseline RECORD.json \
    --out-dir sweep --junit sweep.xml --json sweep.json
```

On Jenkins the command is `.venv/bin/quantcheck`.

**More:** [all options and codes of sweep](sweep-reference.md) · [where each key comes from](sweep-reference.md#the-examples-for-gitlab-ci-and-jenkins) · [install without a network](cli-reference.md#install) · [GitHub](action.md)
