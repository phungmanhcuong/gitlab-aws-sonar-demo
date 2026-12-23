# gitlab-aws-sonar-demo

**What it is.** A small link-shortener API (`shortlinks`, FastAPI) together with everything needed to deliver it
the way a professional team would: a GitLab CI pipeline, a self-hosted SonarQube quality gate, and Terraform that
deploys to AWS (Lambda, API Gateway, DynamoDB).

**Who it is for.** Backend, DevOps and platform engineers who are learning, building or teaching a GitLab-to-AWS
delivery pipeline.

**Why.** It is a complete, working example of four practices that are usually explained one at a time:

- AWS deploys with no stored AWS keys (GitLab's OIDC token is exchanged for a short-lived role session);
- one container image built once, tested on staging and promoted unchanged to production;
- checks that block a merge or a deploy: tests with an 80 % coverage floor, SAST, secret detection, dependency,
  image and Terraform scans, and the SonarQube gate;
- all infrastructure in Terraform, with a manual teardown.

## Quick start (local, no AWS or GitLab account)

You need `git`, `make` and [uv](https://docs.astral.sh/uv/) (uv installs Python 3.13 if you do not have it).
Clone the repository, then run from its root:

```bash
make setup     # install the dependencies into app/.venv
make check     # tests (80 % coverage floor), ruff, mypy
make run       # the API on http://127.0.0.1:8080, links kept in memory
```

`make check` ends with `19 passed`, `Total coverage: 100.00%`, `All checks passed!` and
`Success: no issues found in 5 source files`. With `make run` in one terminal, try the API from another:

```bash
curl http://127.0.0.1:8080/health
# {"status":"ok","env":"local","version":"dev"}
curl -X POST http://127.0.0.1:8080/links -H 'Content-Type: application/json' -d '{"url":"https://docs.gitlab.com/ci/"}'
# {"code":"8cYLsV2","url":"https://docs.gitlab.com/ci/","short_url":"http://127.0.0.1:8080/8cYLsV2","hits":0,...}
```

Interactive API documentation is at <http://127.0.0.1:8080/docs> (switched off in production).

## Where to go next

| You want to | Read |
|---|---|
| Run the pipeline in your own GitLab project and deploy to your own AWS account | [docs/aws-gitlab-setup.md](docs/aws-gitlab-setup.md) |
| Watch the pipeline catch five planted defects | [docs/exercises.md](docs/exercises.md) |
| Fix a problem (OIDC refused, SonarQube runner, Terraform, teardown) | [docs/troubleshooting.md](docs/troubleshooting.md) |
| See the whole system in 22 diagrams, with measured timings and costs | [docs/guide.html](docs/guide.html) |
| Understand why three design choices were made | [docs/adr/](docs/adr/) |
| See what changed | [CHANGELOG.md](CHANGELOG.md) |

`docs/guide.html` is one self-contained page. GitHub and GitLab show HTML files as source, so open it from your
clone in a browser (`open docs/guide.html` on macOS).

## Use this repository

This is a public copy for learning. The delivery pipeline is **GitLab CI**, so GitHub does not run it. The only
GitHub workflow here (`.github/workflows/sonar.yml`) runs the tests and a SonarQube analysis for this copy.
To run the pipeline, push a copy to your own GitLab project:

```bash
git clone https://github.com/phungmanhcuong/gitlab-aws-sonar-demo.git && cd gitlab-aws-sonar-demo
git remote add gitlab git@gitlab.com:<your-group>/gitlab-aws-sonar-demo.git
git push gitlab main
```

With no CI/CD variables set, the pipeline runs the code checks and scans, builds the image and scans it. The AWS
jobs and the SonarQube job appear only after you set their variables:

1. Run `infra/bootstrap/bootstrap.sh` once with your own AWS admin credentials (copy
   `infra/bootstrap/bootstrap.env.example` to `infra/bootstrap/bootstrap.env` and fill it in), then set the CI/CD
   variables it prints.
2. Set up SonarQube with `sonar/setup.sh` on a Docker host you control.

[docs/aws-gitlab-setup.md](docs/aws-gitlab-setup.md) has every step. No account IDs, endpoints or tokens are
stored in this repository: everything comes from your own CI/CD variables.

> **Exercise branches are broken on purpose.** The five `exercise/*` branches add untested code, a weak random
> generator, a fake AWS credential, a dependency with known CVEs and a broken release. The fake credential is not
> committed: the branch carries a script, `scripts/plant_fake_key.py`, that generates it on your machine. Use the
> branches in your own GitLab project to watch the pipeline catch each defect; never deploy them.
> See [docs/exercises.md](docs/exercises.md).

## Architecture

```mermaid
flowchart LR
  dev([Developer]) -->|merge request| gl[GitLab.com]
  gl -->|hosted runners| jobs[lint, tests, SAST, scans, build]
  gl -->|protected main only| runner[desk-sonar runner]
  subgraph desk[Self-hosted Docker host]
    runner -->|sonar-net| sq[(SonarQube + PostgreSQL)]
  end
  jobs -->|OIDC, no keys| aws
  subgraph aws[AWS ap-southeast-1]
    ecr[(ECR, immutable tags)]
    subgraph env[staging / production]
      api[API Gateway HTTPS] --> fn[Lambda alias live] --> db[(DynamoDB)]
    end
  end
  ecr --> fn
```

- Almost every job runs on GitLab's own hosted runners. Only they may use AWS.
- `desk-sonar` is one extra GitLab runner on the same Docker host as SonarQube ("desk" is the name of the author's
  host). It runs only the SonarQube job, only for protected branches, and it cannot use AWS.
- `sonar-net` is the private Docker network on that host. SonarQube listens on `127.0.0.1:9000`, so it is not
  reachable from the internet.
- The region is `ap-southeast-1` (Singapore). It is set in `.gitlab-ci.yml` (`AWS_REGION`), in `bootstrap.env`
  and in the Terraform variable `region`.

## Pipeline

```mermaid
flowchart LR
  subgraph MR[merge request]
    direction TB
    lint[lint + types]
    test[unit tests, 80% coverage]
    sast[SAST + secret detection]
    deps[dependency + IaC scan]
    tf[terraform checks + plan]
    guard[trust-guard]
  end
  subgraph main
    sonar[SonarQube gate] --> deploy_s[deploy staging] --> smoke_s[smoke]
    build[build arm64] --> scan[scan image] --> push[push ECR] --> deploy_s
  end
  subgraph tag[tag vX.Y.Z]
    deploy_p[deploy production, manual] --> smoke_p[smoke] --> release[GitLab release]
  end
  MR --> main --> tag
```

- **Merge request:** fast checks. `trust-guard` proves the AWS trust policies: the job passes only when AWS
  refuses the role it asks for (a branch asks for the staging role, `main` asks for the production role).
- **`main`:** the same checks, then the SonarQube gate, the image build, scan and push, the staging deploy and a
  smoke test: 17 jobs in total. The free SonarQube Community Build analyses one branch only, which is why the gate
  runs on `main`, after the merge and before any deploy
  ([ADR 0001](docs/adr/0001-sonarqube-community-gates-main.md)).
- **Tag `vX.Y.Z`:** nothing is built. The image that `main` built for that commit is deployed to production
  after a manual click ([ADR 0002](docs/adr/0002-build-once-promote.md)).

## Branches, releases, rollback

```mermaid
gitGraph
  commit id: "main"
  branch feature-x
  commit id: "change"
  commit id: "tests"
  checkout main
  merge feature-x id: "merge: staging" tag: "v0.2.0"
  commit id: "next merge: staging"
```

- `main` is protected: changes arrive through merge requests with a green pipeline and resolved threads.
- Every merge to `main` deploys to **staging**. A protected tag `vX.Y.Z` on a commit of `main` deploys that
  same image to **production** after a manual click.
- Rollback: in GitLab, Operate > Environments > the environment > **Re-deploy** on an older deployment.

## Layout

| Path | What |
|---|---|
| `app/` | FastAPI service, its tests, `Dockerfile` (one image for a laptop and for Lambda) |
| `.gitlab-ci.yml`, `ci/` | the pipeline and the parts it includes |
| `infra/bootstrap/` | one-time AWS setup by an admin: state bucket, OIDC roles, permissions boundary; teardown |
| `infra/stacks/shared/` | Terraform: the ECR image repository |
| `infra/stacks/service/` | Terraform: one environment (Lambda, API Gateway, DynamoDB, logs, alarms) |
| `sonar/` | SonarQube + PostgreSQL (Docker Compose), nightly backup, and the `desk-sonar` runner |
| `scripts/` | `security_gate.py` (fails the pipeline on GitLab security report findings), `smoke.py` (smoke test) |
| `tests/` | tests of `scripts/` and of the IAM policy generator `infra/bootstrap/policies.py` |
| `docs/` | setup guide, exercises, troubleshooting, the diagram guide, architecture decisions |

## Development

| Command | What it does |
|---|---|
| `make setup` | `uv sync --locked` in `app/` |
| `make test` | the app's 19 tests; fails under 80 % coverage |
| `make check` | `make test`, then `ruff check`, `ruff format --check` and `mypy` (strict) |
| `make run` | `uvicorn shortlinks.main:create_app --factory --port 8080 --reload` |
| `make image` | builds the Lambda image as `shortlinks:local` (needs Docker); run it with `docker run -p 8080:8080 shortlinks:local` |
| `make tf-check` | `terraform fmt -check` and `terraform validate` on both stacks (needs Terraform 1.10 or newer) |

The app starts through the factory `shortlinks.main:create_app`; `shortlinks.main:app` still works and builds
the app on first use. Three environment variables configure it:

| Variable | Default | Meaning |
|---|---|---|
| `APP_ENV` | `local` | reported by `/health`; `production` switches `/docs` off |
| `APP_VERSION` | `dev` | reported by `/health`; a deploy sets it to the commit SHA |
| `TABLE_NAME` | unset | DynamoDB table name; when unset, links are kept in memory and lost on restart |

The whole-repository test run, which is what the GitHub workflow runs (the app, the scripts, the IAM
policies and the links in the documents):

```bash
uv venv -q --python 3.13 .venv && . .venv/bin/activate
uv pip install -e ./app --group app/pyproject.toml:dev
pytest -q
```

You can point the smoke test at a local server: `python3 scripts/smoke.py http://127.0.0.1:8080 --version dev`
prints six `PASS` lines.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Security: [SECURITY.md](SECURITY.md).

## License

MIT, see [LICENSE](LICENSE).
