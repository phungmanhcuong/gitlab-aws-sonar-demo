# Troubleshooting

Problems met while building this project, with the cause and the fix. Each fix is already in `main`; the list
helps when you change the pipeline or adapt it to your own setup.

## AWS refuses the pipeline (OIDC)

A job fails with `AccessDenied` on `sts:AssumeRoleWithWebIdentity`. AWS compares five claims of GitLab's token
with the role's trust policy (`infra/bootstrap/policies.py`); every one must match:

| Claim | Must be | Typical mismatch |
|---|---|---|
| `aud` | `https://gitlab.com` | a changed `aud` in `ci/common.yml` |
| `project_id` | `PROJECT_ID` from `bootstrap.env` | you forked or re-created the project: the id changed |
| `runner_environment` | `gitlab-hosted` | the job ran on a self-hosted runner |
| `ref_protected` | `true` (staging and production roles) | `main` or the `v*` tags are not protected |
| `sub` | `project_path:<PROJECT_PATH>:ref_type:branch:ref:main` for staging, `...:ref_type:tag:ref:v*` for production, `...:ref_type:branch:ref:*` for read-only | the project was renamed or moved to another group |

After correcting `bootstrap.env`, run `bash infra/bootstrap/bootstrap.sh` again: it updates the trust policies.

Related cases:

- **`trust-guard` fails.** The job passes when AWS *refuses* the token. `FAIL: ... accepted a token` means a
  trust policy is too wide. `unexpected error` means AWS answered something other than `AccessDenied`; read the
  error text in the job log.
- **`trust-guard` does not run in merge requests.** It is skipped when `AWS_ACCOUNT_ID` is not set. It must not
  depend on `ROLE_ARN_STAGING`: protected variables are hidden from merge request pipelines, so a rule on that
  variable is always false. The job builds the role ARN from the account id; role ARNs are not secrets.
- **The deploy jobs are missing.** They appear only when `ROLE_ARN_STAGING` (on `main`) or `ROLE_ARN_PRODUCTION`
  (on a tag) is set, and those two variables are visible only on protected refs.
- **"Request ARN is invalid" from a zsh shell.** In zsh, `"$A:role"` applies the `:r` modifier to `$A` and drops
  `:r`. Write `${A}` inside strings.

## IAM and Access Analyzer

- **A policy is over 6,144 characters.** That is IAM's limit for a managed policy. The staging policy was 6,343
  characters; removing read statements that the environment statements already cover brought it to 5,503.
- **Access Analyzer calls `apigateway:TagResource` an invalid action.** IAM still requires it to create a tagged
  HTTP API stage. Grant it; `bootstrap.sh` accepts exactly this finding (and the matching `UntagResource`) and
  stops on any other error.

## SonarQube host

- **`docker compose` is missing.** Docker 25 from the distribution had no Compose plugin. `sonar/setup.sh`
  installs v5.6.1 and verifies its SHA-256.
- **SonarQube does not start: `vm.max_map_count` too low.** Its search engine (Elasticsearch) needs 524288; the
  default was 65530. `setup.sh` writes the value to `/etc/sysctl.d/99-sonarqube.conf`.
- **The setup script stops in the wait loop.** Under `set -e` and `pipefail`, `curl` against a port that is not
  listening yet ends the script. The loop needs `|| true`.
- **The gate passes although the new code has no tests.** With fewer than 20 new lines to cover, SonarQube
  ignores the coverage and duplication conditions (a change with 31.8 % coverage passed). Set
  `sonar.qualitygate.ignoreSmallChanges=false`.
- **`# noqa` does not silence SonarQube.** ruff accepted `random.choice` with `# noqa: S311`; SonarQube 26.11
  still raised `python:S2245` and the gate failed.

## The `desk-sonar` runner

- **The `sonarqube` job is stuck in "pending".** No runner with the tag `desk-sonar` is online, or the runner is
  not allowed to take the job. Check on the host: `sudo docker ps --filter name=desk-sonar-runner`, then
  `sudo docker logs --tail 20 desk-sonar-runner`. The runner is "Protected", so `main` must be a protected branch.
- **The job cannot reach SonarQube.** Job containers must be on the Docker network `sonar-net`
  (`network_mode` in `sonar/runner/config.toml.tmpl`) and `SONAR_HOST_URL` must be `http://sonarqube:9000`.
  `http://localhost:9000` works only on the host itself, through the SSH tunnel.
- **Jobs in gVisor cannot resolve DNS** (`Could not resolve host: gitlab.com`). Docker's embedded DNS
  (127.0.0.11) on a user-defined network does not reach a gVisor (`runsc`) container. The runner uses the
  default runtime `runc`.
- **The scanner gets HTTP 400 on an arm64 host.** pysonar 1.11 reports Linux arm64 as architecture `other`, and
  SonarQube refuses it when the scanner downloads its Java runtime. The job passes
  `-Dsonar.scanner.arch=aarch64` (`ci/quality.yml`).
- **The job asks for another image.** The runner allows one image only, `python:3.13.18-slim-trixie`. Change
  `allowed_images` in `config.toml.tmpl` together with `.python` in `ci/common.yml`.

## Pipeline jobs

- **Lint and types fail on the first push.** Two usual causes: ruff `E501` (a line over 100 characters) and
  mypy strict mode (`dict` is invariant; accept `Mapping` for read-only arguments).
- **SAST and secret detection are skipped.** GitLab's template jobs wait for the previous stage, so a failed lint
  job skipped them. `ci/security.yml` gives them `needs: []` so they start at once.
- **SAST is missing from merge request pipelines.** GitLab's templates run there only with
  `AST_ENABLE_MR_PIPELINES: "true"` (set in `.gitlab-ci.yml`).
- **Trivy: checks bundle not found.** `public.ecr.aws/aquasecurity/trivy-checks:1` answered `MANIFEST_UNKNOWN`.
  Keep the default registry for the checks; use the ECR mirror only for the vulnerability database
  (`TRIVY_DB_REPOSITORY`).
- **The image scan blocks the build.** The first image had 7 HIGH findings: `zlib1g` was fixed in Debian but not
  yet in the newest Python slim image, and `msgpack`, `setuptools` and `urllib3` were bundled inside pip. The
  `Dockerfile` runs `apt-get upgrade` at build time and uninstalls pip.
- **Lambda refuses the image.** Lambda accepts a single image manifest, not an image index. Build with
  `--provenance=false --sbom=false`; the SBOM is kept as a separate artifact of `scan-image`.
- **Auto-merge was dropped without notice.** A failed merge request pipeline cancels "merge when pipeline
  succeeds". After the fix and a green pipeline, merge again by hand.

## Terraform and deploys

- **A tag pipeline fails at `deploy-production`: image not found.** The tag is on a commit that `main` never
  built. Tag a commit whose `main` pipeline pushed an image.
- **A plan waits for the state lock.** The lock is a file in the state bucket (`use_lockfile`, Terraform 1.10 or
  newer). The merge request plan uses `-lock=false` so that it never blocks a deploy.

## Verify the teardown

`infra/bootstrap/teardown.sh` runs after the pipeline's three destroy jobs
(see [aws-gitlab-setup.md](aws-gitlab-setup.md#9-tear-down)). Then check:

```bash
aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Values=gitlab-aws-sonar-demo
aws iam list-roles --query "Roles[?starts_with(RoleName, 'gitlab-aws-sonar-demo-ci-')].RoleName"
```

The second must return an empty list. The first lists only the state bucket, which carries the `Project` tag
and which `teardown.sh` keeps on purpose (it is versioned; empty and delete it yourself). The script also keeps GitLab's OIDC provider, because other projects
in the account may use it. `teardown.sh` continues after a failed delete
(`|| true`), so read its output for errors.
