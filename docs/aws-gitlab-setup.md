# Set up the pipeline in your own GitLab project and AWS account

This page takes you from a clone to a running staging and production environment, and back to an empty AWS
account. Run the service locally first (see the [README](../README.md#quick-start-local-no-aws-or-gitlab-account)).

Timings and costs on this page were measured on the author's setup on 12 Nov 2026. The same steps with diagrams
are in [guide.html](guide.html) (open it from your clone in a browser).

You can stop after any step. The pipeline adds jobs as you add variables:

| You have done | The pipeline runs |
|---|---|
| Step 1 only | lint, types, tests, SAST, secret detection, dependency and Terraform scans, image build and image scan |
| Steps 1 to 3 | the same, plus `trust-guard`, the Terraform plan on merge requests, the image push, the staging deploy and its smoke test |
| Steps 1 to 5 | the same, plus the SonarQube quality gate before the staging deploy |

## What you need

- A project on GitLab.com. The Free plan is enough.
- For steps 2 and 3: an AWS account, the AWS CLI v2 and credentials of an administrator. They are used once, on
  your machine, and never stored in GitLab.
- For steps 4 and 5: a Linux host with Docker, systemd and `sudo`, and about 6 GB of free memory (the limits are
  3 GB for SonarQube, 512 MB for PostgreSQL, 256 MB for the runner and 2 GB for the job it runs). `sonar/setup.sh` was written for an arm64 host and
  keeps its data under `/mnt/data/sonarqube`. The commands below reach the host as `ssh desk`; replace `desk`
  with your own SSH host name.

## 1. Push the code to GitLab

```bash
git clone https://github.com/phungmanhcuong/gitlab-aws-sonar-demo.git && cd gitlab-aws-sonar-demo
git remote add gitlab git@gitlab.com:<your-group>/gitlab-aws-sonar-demo.git
git push gitlab main
```

## 2. Create the AWS roles (once, as an administrator)

```bash
cp infra/bootstrap/bootstrap.env.example infra/bootstrap/bootstrap.env   # fill in; the file is git-ignored
bash infra/bootstrap/bootstrap.sh
```

`bootstrap.env` has five values: the region, the GitLab project name (`NAME`), the resource prefix (`PREFIX`),
the project path (`PROJECT_PATH`, for example `your-group/gitlab-aws-sonar-demo`) and the numeric project id
(`PROJECT_ID`, shown in Settings > General).

The script can be run again; each step updates what exists. It creates:

- GitLab's OIDC identity provider in the account, if it is missing. OIDC lets a pipeline job prove to AWS which
  project and branch it runs for, so no AWS key has to be stored.
- The Terraform state bucket `<NAME>-tfstate-<account>`: private, versioned, encrypted, TLS only.
- Three roles the pipeline can assume, each limited by its trust policy:

  | Role | Who may assume it | What it can do |
  |---|---|---|
  | `<NAME>-ci-readonly` | any branch of your project | read, for `terraform plan` |
  | `<NAME>-ci-staging` | protected `main` | push images, deploy staging |
  | `<NAME>-ci-production` | protected tags `v*` | deploy production |

  All three accept only your project id and only GitLab-hosted runners
  ([ADR 0003](adr/0003-oidc-roles-per-stage.md)).
- The permissions boundary `<PREFIX>-boundary`. A role that the pipeline itself creates (the Lambda function's
  role) must carry it; it allows DynamoDB items and log lines, nothing else.

Every policy is checked by IAM Access Analyzer before it is created. Two findings are expected and accepted:
Access Analyzer does not know `apigateway:TagResource` and `apigateway:UntagResource`, but IAM requires them to
create a tagged API Gateway stage.

## 3. Configure the GitLab project

Set the CI/CD variables that the bootstrap printed (Settings > CI/CD > Variables). None of them is a secret.

| Variable | Protected | Value |
|---|---|---|
| `AWS_ACCOUNT_ID` | no | your 12-digit account id |
| `TF_STATE_BUCKET` | no | `<NAME>-tfstate-<account>` |
| `ROLE_ARN_READONLY` | no | `arn:aws:iam::<account>:role/<NAME>-ci-readonly` |
| `ROLE_ARN_STAGING` | yes | `arn:aws:iam::<account>:role/<NAME>-ci-staging` |
| `ROLE_ARN_PRODUCTION` | yes | `arn:aws:iam::<account>:role/<NAME>-ci-production` |

A protected variable is given only to pipelines on protected branches and tags, so a merge request pipeline
cannot read the two deploy role ARNs.

Then protect the branch and the release tags:

- Settings > Merge requests: merge only when the pipeline succeeds and all threads are resolved; semi-linear
  history; delete the source branch.
- Protected branch `main`: push "No one", merge "Maintainers".
- Protected tags `v*`: create "Maintainers".

The same two protections through the API (`GITLAB_TOKEN` is a personal access token with the `api` scope):

```bash
P=<project id>; G=https://gitlab.com/api/v4/projects/$P; H="PRIVATE-TOKEN: $GITLAB_TOKEN"
curl -X DELETE -H "$H" "$G/protected_branches/main"
curl -X POST   -H "$H" "$G/protected_branches?name=main&push_access_level=0&merge_access_level=40"
curl -X POST   -H "$H" "$G/protected_tags?name=v*&create_access_level=40"
```

Check: `git push gitlab main` is now refused with
`remote: GitLab: You are not allowed to push code to protected branches on this project.`

Required approvals and enforced CODEOWNERS need GitLab Premium. On Free, `.gitlab/CODEOWNERS` only lists
reviewers.

## 4. Install SonarQube

```bash
scp -r sonar desk:~/sonarqube-setup && ssh desk 'bash ~/sonarqube-setup/setup.sh'
ssh -N -L 9000:127.0.0.1:9000 desk      # then open http://localhost:9000
```

`setup.sh` can be run again. It:

1. sets the kernel limit `vm.max_map_count=524288` that SonarQube's search engine needs (the usual default is
   65530);
2. installs the Docker Compose plugin v5.6.1 if the host has none, and verifies its SHA-256;
3. generates the database password and starts SonarQube Community Build 26.11 with PostgreSQL 17 as a systemd
   service (`sonarqube.service`);
4. replaces the default `admin`/`admin` login with a random password, stored in
   `/mnt/data/sonarqube/secrets/admin.pw`;
5. creates the project `gitlab-aws-sonar-demo`, a quality gate "Demo Gate" (a copy of the built-in "Sonar way")
   and a token that can analyse this one project and nothing else, stored in
   `/mnt/data/sonarqube/secrets/ci.token`;
6. sets `sonar.qualitygate.ignoreSmallChanges=false`. By default SonarQube skips the coverage condition when a
   change has fewer than 20 new lines to cover; merges here are small, so every one must meet the gate.

SonarQube listens on `127.0.0.1:9000` only, which is why people reach it through the SSH tunnel above. The
database is dumped every night at 19:30 UTC and seven days of dumps are kept (`sonar/backup.sh`). On the author's
host SonarQube was ready about 35 s after start and used 2.48 GiB of memory.

Add two more CI/CD variables:

| Variable | Settings | Value |
|---|---|---|
| `SONAR_HOST_URL` | protected | `http://sonarqube:9000` (the Compose service name on the private network `sonar-net`) |
| `SONAR_TOKEN` | masked, hidden, protected | the content of `/mnt/data/sonarqube/secrets/ci.token` |

## 5. Start the runner next to SonarQube

GitLab's hosted runners cannot reach a SonarQube that listens on a private address, so one job, `sonarqube`, runs
on a runner on the same host.

1. In GitLab: Settings > CI/CD > Runners > New project runner. Tag `desk-sonar`, tick "Protected", leave
   "Run untagged jobs" off. GitLab shows a token that starts with `glrt-`; save it to a file.
2. Start the runner. The token arrives on standard input, so it never appears in a command line or a log:

   ```bash
   ssh desk 'bash ~/sonarqube-setup/runner/install.sh' < token-file
   ```

The runner takes one job at a time, only from protected branches, from one allowed image
(`python:3.13.18-slim-trixie`), without privileges and without service containers. Code from an unmerged branch
never runs on your host.

Check: a merge request pipeline has no `sonarqube` job, and Settings > CI/CD > Runners shows `desk-sonar` as
protected.

## 6. First deploy to staging

Merge any change into `main` (or run a pipeline on `main`). The pipeline has 17 jobs and took 269 s from the
commit to a tested staging environment on the author's setup; a merge request pipeline took 94 to 118 s.

What happens, in order:

1. the checks and scans that merge requests also run;
2. the SonarQube analysis; the job log ends with `QUALITY GATE STATUS: PASSED`, and a failed gate stops the deploy;
3. the image is built for arm64, scanned with Trivy and pushed to ECR under the commit SHA. ECR tags cannot be
   overwritten;
4. `deploy-staging` runs `terraform apply`: Terraform looks the tag up in ECR, pins the Lambda function to the
   image digest and moves the alias `live` to the new version;
5. `smoke-staging` sends four requests that must succeed and two that must be refused (an unknown code, a URL
   that is not http or https).

Check: the URL is on the Operate > Environments page.

```bash
curl https://<api-id>.execute-api.ap-southeast-1.amazonaws.com/health
# {"status":"ok","env":"staging","version":"<SHA of main>"}
```

The first request after a deploy is slow because Lambda starts a new container (7.4 s on staging, 2.3 s on
production when measured); later requests took 52 ms at the median.

## 7. Release to production

```bash
git tag -a v0.1.0 -m "First release" <sha on main> && git push gitlab v0.1.0
```

The tag pipeline builds nothing. Start `deploy-production` by hand; `smoke-production` and `release` follow. The
commit must be one that `main` already built: otherwise Terraform does not find the image in ECR and nothing is
deployed. The author's first release took 107 s (deploy 70 s, smoke test 27 s, release 10 s).

## 8. Roll back

Operate > Environments > the environment > **Re-deploy** on an older deployment. This applies that older commit
again: Lambda publishes a new version with the older image and the alias moves to it.

## 9. Tear down

Remove things in the reverse order of creation:

1. On a `main` pipeline, run the manual job `destroy-staging`.
2. On a `vX.Y.Z` tag pipeline, run the manual job `destroy-production`. Only a tag pipeline may use the production
   role. The job first switches off the deletion protection of the production table.
3. On a `main` pipeline, run the manual job `destroy-shared` (the ECR repository).
4. On your machine, with administrator credentials: `bash infra/bootstrap/teardown.sh`. It deletes the three
   roles, their policies and the permissions boundary.

Two things stay on purpose: the state bucket (it is versioned; empty and delete it when you are sure) and
GitLab's OIDC provider (other projects in the account may use it).

Check what is left with the project's tag. Only the state bucket should be listed, until you delete it:

```bash
aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Values=gitlab-aws-sonar-demo
```

The repository has no script that removes SonarQube and the runner from the Docker host.

## What it costs

The author's demo (about 100 requests, 4 images) cost a few US cents per month: about US$0.03 for ECR storage,
and under US$0.01 each for API Gateway and DynamoDB. Lambda and CloudWatch Logs stayed in the free tier. On
GitLab Free, a merge request pipeline used about 6 of the 400 monthly compute minutes and a `main` pipeline about
9. The full table is in section 12 of [guide.html](guide.html).

If something fails, see [troubleshooting.md](troubleshooting.md).
