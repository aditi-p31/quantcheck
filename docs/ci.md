# The same check on GitLab CI and Jenkins

`quantcheck sweep` and `quantcheck quick` need no feature of one CI system. They end with an exit code and write a JUnit
file and a JSON file. This page has one short example for GitLab CI and one for Jenkins. For GitHub see
[the action guide](action.md#quick-or-sweep-in-a-workflow-of-your-own).

**Neither example was run on its system.** The keys were read on 2026-12-22 in the documentation that each part names.

Both examples compare a new build with the current one. They need a runner that reaches your model server. Replace these parts:

- `FULL_COMMIT_SHA`: the 40 digits of a commit of this repository that has `quantcheck sweep`.
- `MODEL-SERVER`, `MODEL-NOW` and `MODEL-NEW`: the address of your server and the two model names.
- `model-runner`: the tag or label of a runner that reaches the server.

Plain `http` to another machine is refused unless you add `--allow-http`. The install from a checkout downloads a build tool.
For a runner without network see [the command guide](cli.md#install).

## Exit codes

A code other than 0 fails the job on both systems. 1 means that a build was flagged. 4 means that a build gave no full result.
[The sweep guide](sweep.md#exit-codes) has all codes. `quick` has [its own list](quick.md#limits-and-exit-codes).

## GitLab CI

```yaml
# Not run on GitLab. The keys come from its documentation.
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

- `image`, `tags`, `script` and `artifacts` with `when`, `expire_in`, `paths` and `reports` are in the
  [CI/CD YAML syntax reference](https://docs.gitlab.com/ci/yaml/). Without `when: always` the files are kept only if the job
  succeeds.
- `reports: junit` is on the page about [artifacts reports](https://docs.gitlab.com/ci/yaml/artifacts_reports/).

## Jenkins

```groovy
// Not run on Jenkins. The steps come from its documentation.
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

- `pipeline`, `agent` with `label`, `stages`, `stage`, `steps` and `post` with `always` are in the
  [pipeline syntax](https://www.jenkins.io/doc/book/pipeline/syntax/).
- `junit` and `archiveArtifacts` are on the page about [tests and artifacts](https://www.jenkins.io/doc/pipeline/tour/tests-and-artifacts/).
- The `rm` line removes the files of an earlier build in the same workspace, because `sweep` replaces no result file of
  another sweep.

## One model in place of two

Put this command in place of the sweep. It needs the record of an earlier run in a private place. It writes the folder `sweep`
too, so that the `rm` line of the Jenkins example removes it. On Jenkins the command is `.venv/bin/quantcheck`:

```sh
quantcheck quick --base-url https://MODEL-SERVER/v1 --model MODEL-NEW --baseline RECORD.json \
    --out-dir sweep --junit sweep.xml --json sweep.json
```

## What to keep private

`sweep.xml` and `sweep.json` have no prompts and no answers. The folder `sweep` has all of them, so neither example keeps
it. For a server with a key, put the key in a protected variable of the CI system and write `key-env=NAME` at the end of the
target. `--max-newly-failed N` lets a build pass with up to N newly failed tasks, see [the sweep guide](sweep.md#limits).
