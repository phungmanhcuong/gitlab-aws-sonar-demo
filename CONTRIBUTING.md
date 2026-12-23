# Contributing

## Set up

You need `git`, `make` and [uv](https://docs.astral.sh/uv/). No AWS or GitLab account.

```bash
git clone https://github.com/phungmanhcuong/gitlab-aws-sonar-demo && cd gitlab-aws-sonar-demo
make setup
```

## Check your change

```bash
make check        # the app: tests with an 80 % coverage floor, ruff, mypy
make tf-check     # only if you changed infra/ (needs Terraform)
```

The tests of the scripts, the IAM policies and the documents run with the whole-repository command in the
[README](README.md#development).

## Rules

- **An IAM change comes with a test** in `tests/test_policies.py` that shows what is allowed and what is not.
- **`main` builds, a tag only deploys.** Keep it so: [ADR 0002](docs/adr/0002-build-once-promote.md).
- **A decision that is hard to undo gets an ADR** in [docs/adr](docs/adr/).
- **No account id, endpoint or token** in a commit.
- The `exercise/*` branches are broken on purpose. Do not repair them.
