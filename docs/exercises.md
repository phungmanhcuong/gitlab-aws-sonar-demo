# Exercises: five defects the pipeline must catch

Each `exercise/*` branch adds one defect on purpose. Push the branch to **your own** GitLab project, read the job
that fails, and fix the defect on the branch. Never deploy these branches and never report their defects as
vulnerabilities.

You need the pipeline running in your GitLab project first: see [aws-gitlab-setup.md](aws-gitlab-setup.md).

| # | Branch | Defect | Caught by | Result when measured (12 Nov 2026) |
|---|---|---|---|---|
| 01 | `exercise/01-coverage-drop` | new code without tests | SonarQube gate on `main` | gate failed: coverage of the new code 31.8 %; `deploy-staging` skipped |
| 02 | `exercise/02-weak-random` | short codes from a predictable random generator | SonarQube gate on `main` | gate failed: 1 new issue (rule `python:S2245`); Semgrep rated it only Low |
| 03 | `exercise/03-planted-secret` | an AWS access key in a commit | `secret_detection` + `security-gate` | merge request blocked: 2 Critical findings (key id and secret) |
| 04 | `exercise/04-vulnerable-dependency` | a library with known CVEs | `dependency-scan` (Trivy) | merge request blocked: 5 HIGH findings in `python-multipart` 0.0.6 |
| 05 | `exercise/05-broken-release` | a broken release | `smoke-staging` | smoke test failed; rolled back in 80 s |

## How far each exercise has to go

- **03 and 04 stop at the merge request.** Opening the merge request is enough.
- **01 and 02 must be merged into `main`.** The free SonarQube Community Build analyses `main` only, so the gate
  cannot see a merge request. The change is merged, the gate fails, and nothing is deployed. Practise these on a
  fork.
- **05 needs a staging deploy**, so it needs the AWS setup. Roll back with Re-deploy
  (see [aws-gitlab-setup.md](aws-gitlab-setup.md#8-roll-back)).

## Run one

```bash
git fetch origin && git switch exercise/03-planted-secret
git push -o merge_request.create -o merge_request.target=main gitlab exercise/03-planted-secret
# read the failing job, fix on the branch, push again
```

`origin` is the public repository and `gitlab` is your own GitLab project, as in the setup guide.

## Notes on single exercises

- **03 carries no key.** A public repository should never hold a key-shaped string, so the branch ships a
  script, `scripts/plant_fake_key.py`. Run it, commit the file it writes, and push. The key is fake.
- **01 has 18 new lines to cover.** SonarQube's default ignores the coverage condition for changes with fewer
  than 20 such lines, so this exercise would pass. `sonar/setup.sh` switches that default off
  (`sonar.qualitygate.ignoreSmallChanges=false`).
- **02 shows that `# noqa` does not silence SonarQube.** ruff accepted `random.choice` with `# noqa: S311`;
  SonarQube 26.11 still raised `python:S2245` as a MAJOR issue, and the gate failed.
