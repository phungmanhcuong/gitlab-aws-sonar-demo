# Changelog

Notable changes to this repository, newest first. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). The service version is in `app/pyproject.toml` (0.1.0).

## Unreleased

### Documentation

- README rewritten for newcomers: the first screen says what the project is, who it is for and why, followed by a
  three-command local quick start (`make setup`, `make check`, `make run`) that was run as written.
- New text guides next to the diagram guide: [docs/aws-gitlab-setup.md](docs/aws-gitlab-setup.md) (GitLab project,
  AWS roles, SonarQube, runner, first deploy, release, rollback, teardown), [docs/exercises.md](docs/exercises.md)
  and [docs/troubleshooting.md](docs/troubleshooting.md).
- README: new sections for the make targets, the three environment variables of the app, the whole-repository
  test run and the GitHub workflow; the pipeline, the `desk-sonar` runner and `sonar-net` are explained in words
  below the diagrams.
- `docs/guide.html`: the test count and coverage are current (18 tests, 100 %; before: 12 tests, 97.5 %), the
  line count is current (244 lines of Python), merge request numbers of the author's private project are removed,
  and the teardown check no longer says that nothing is listed (the state bucket is kept and carries the tag).
- The rollback path is "Operate > Environments" everywhere (the README said "Deployments > Environments").

### Changed

- The app is built on demand: the image and `make run` start the factory `shortlinks.main:create_app`.
  `shortlinks.main:app` still works and builds the app on first use.
- Tests for the scripts, the IAM policy generator and the store error paths; coverage is reported to SonarQube.
- The GitHub copy is analysed by a shared SonarQube through `.github/workflows/sonar.yml`.

## 0.1.0 (2026-11-12)

- First version: the `shortlinks` API, the GitLab CI pipeline, the self-hosted SonarQube quality gate, the
  Terraform stacks for AWS Lambda, API Gateway and DynamoDB, the exercises and the diagram guide.
