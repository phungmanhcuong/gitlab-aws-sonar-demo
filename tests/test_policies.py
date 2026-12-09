"""infra/bootstrap/policies.py: the IAM documents bootstrap.sh renders, checked as JSON."""

import json
import runpy
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "infra" / "bootstrap" / "policies.py"
ACCOUNT = "111122223333"
REGION = "ap-southeast-1"
ARGS = [
    "--account", ACCOUNT, "--region", REGION, "--name", "demo", "--prefix", "shortlinks",
    "--project-path", "group/demo", "--project-id", "4242",
]  # fmt: skip
DOCUMENTS = [
    "trust-readonly", "trust-staging", "trust-production", "ci-readonly", "ci-staging", "ci-production",
    "boundary", "state-bucket",
]  # fmt: skip
BOUNDARY_ARN = f"arn:aws:iam::{ACCOUNT}:policy/shortlinks-boundary"


@pytest.fixture
def render(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Any:
    def run(document: str) -> dict[str, Any]:
        monkeypatch.setattr(sys, "argv", [str(SCRIPT), document, *ARGS])
        runpy.run_path(str(SCRIPT), run_name="__main__")
        return json.loads(capsys.readouterr().out)

    return run


def by_sid(policy: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {statement["Sid"]: statement for statement in policy["Statement"]}


def actions(policy: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    for statement in policy["Statement"]:
        action = statement["Action"]
        found.update([action] if isinstance(action, str) else action)
    return found


@pytest.mark.parametrize("document", DOCUMENTS)
def test_every_document_is_a_policy_with_unique_alphanumeric_sids(render: Any, document: str) -> None:
    policy = render(document)

    assert policy["Version"] == "2012-10-17"
    sids = [statement["Sid"] for statement in policy["Statement"]]
    assert sids and len(sids) == len(set(sids))
    assert all(sid.isalnum() for sid in sids)  # IAM rejects any other character in a Sid


@pytest.mark.parametrize(
    ("document", "sub", "protected"),
    [
        ("trust-readonly", "project_path:group/demo:ref_type:branch:ref:*", False),
        ("trust-staging", "project_path:group/demo:ref_type:branch:ref:main", True),
        ("trust-production", "project_path:group/demo:ref_type:tag:ref:v*", True),
    ],
)
def test_trust_is_scoped_to_this_project_and_the_right_refs(
    render: Any, document: str, sub: str, protected: bool
) -> None:
    (statement,) = render(document)["Statement"]

    assert statement["Effect"] == "Allow"
    assert statement["Action"] == "sts:AssumeRoleWithWebIdentity"
    assert statement["Principal"] == {"Federated": f"arn:aws:iam::{ACCOUNT}:oidc-provider/gitlab.com"}
    assert statement["Condition"]["StringLike"] == {"gitlab.com:sub": sub}
    equals = statement["Condition"]["StringEquals"]
    assert equals["gitlab.com:aud"] == "https://gitlab.com"
    assert equals["gitlab.com:project_id"] == "4242"
    assert equals["gitlab.com:runner_environment"] == "gitlab-hosted"
    assert ("gitlab.com:ref_protected" in equals) is protected
    if protected:
        assert equals["gitlab.com:ref_protected"] == "true"


def test_boundary_caps_pipeline_created_roles_at_link_items_and_logs(render: Any) -> None:
    policy = render("boundary")
    statements = by_sid(policy)

    assert set(statements) == {"Links", "Logs"}
    assert actions(policy) == {
        "dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "logs:CreateLogStream", "logs:PutLogEvents",
    }  # fmt: skip
    assert statements["Links"]["Resource"] == f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/shortlinks-*"
    assert statements["Logs"]["Resource"] == f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/lambda/shortlinks-*"


@pytest.mark.parametrize("env", ["staging", "production"])
def test_deploy_roles_can_only_create_roles_under_the_boundary(render: Any, env: str) -> None:
    statements = by_sid(render(f"ci-{env}"))
    roles = f"arn:aws:iam::{ACCOUNT}:role/shortlinks-{env}-*"

    write = statements[f"{env}WriteRolesOnlyWithBoundary"]
    assert "iam:CreateRole" in write["Action"] and "iam:PutRolePermissionsBoundary" in write["Action"]
    assert write["Resource"] == roles
    assert write["Condition"] == {"StringEquals": {"iam:PermissionsBoundary": BOUNDARY_ARN}}
    # No other statement may create or re-bound a role without that condition.
    for sid, statement in statements.items():
        if sid != write["Sid"]:
            assert not {"iam:CreateRole", "iam:PutRolePermissionsBoundary"} & set(statement["Action"]), sid

    pass_role = statements[f"{env}PassRolesToLambdaOnly"]
    assert pass_role["Action"] == "iam:PassRole" and pass_role["Resource"] == roles
    assert pass_role["Condition"] == {"StringEquals": {"iam:PassedToService": "lambda.amazonaws.com"}}


def test_readonly_role_reads_state_and_both_environments_but_writes_nothing(render: Any) -> None:
    policy = render("ci-readonly")
    statements = by_sid(policy)
    bucket = f"arn:aws:s3:::demo-tfstate-{ACCOUNT}"

    assert statements["StateFiles"]["Action"] == ["s3:GetObject"]
    assert statements["StateFiles"]["Resource"] == [
        f"{bucket}/shared.tfstate", f"{bucket}/service/staging.tfstate", f"{bucket}/service/production.tfstate",
    ]  # fmt: skip
    assert "StateLocks" not in statements
    writes = ("Put", "Create", "Delete", "Update", "Tag", "Untag", "PassRole", "POST", "PATCH", "Set")
    assert not [action for action in actions(policy) if action.split(":")[1].startswith(writes)]
    functions = statements["ReadFunctions"]["Resource"]
    assert f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:shortlinks-staging" in functions
    assert f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:shortlinks-production" in functions


def test_staging_role_pushes_images_and_cannot_touch_production(render: Any) -> None:
    policy = render("ci-staging")
    statements = by_sid(policy)
    bucket = f"arn:aws:s3:::demo-tfstate-{ACCOUNT}"

    assert "ecr:PutImage" in statements["PushImages"]["Action"]
    assert statements["PushImages"]["Resource"] == f"arn:aws:ecr:{REGION}:{ACCOUNT}:repository/shortlinks"
    assert statements["StateFiles"]["Action"] == ["s3:GetObject", "s3:PutObject"]
    assert statements["StateFiles"]["Resource"] == [f"{bucket}/shared.tfstate", f"{bucket}/service/staging.tfstate"]
    assert statements["StateLocks"]["Resource"] == [
        f"{bucket}/shared.tfstate.tflock", f"{bucket}/service/staging.tfstate.tflock",
    ]  # fmt: skip
    assert "production" not in json.dumps(policy)


def test_production_role_cannot_push_images_or_touch_staging(render: Any) -> None:
    policy = render("ci-production")
    statements = by_sid(policy)

    assert "PushImages" not in statements and "ManageRepository" not in statements
    assert not {"ecr:PutImage", "ecr:CreateRepository", "ecr:GetAuthorizationToken"} & actions(policy)
    assert statements["productionPullImage"]["Action"] == ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
    assert statements["StateFiles"]["Resource"] == [
        f"arn:aws:s3:::demo-tfstate-{ACCOUNT}/service/production.tfstate"
    ]
    assert "staging" not in json.dumps(policy)


def test_unscoped_statements_are_limited_to_the_region(render: Any) -> None:
    for document in ("ci-readonly", "ci-staging", "ci-production"):
        for statement in render(document)["Statement"]:
            if statement["Resource"] == "*" and statement["Sid"] != "RegistryLogin":
                assert statement["Condition"] == {"StringEquals": {"aws:RequestedRegion": REGION}}, statement["Sid"]


def test_state_bucket_denies_requests_without_tls(render: Any) -> None:
    (statement,) = render("state-bucket")["Statement"]
    bucket = f"arn:aws:s3:::demo-tfstate-{ACCOUNT}"

    assert statement["Effect"] == "Deny" and statement["Principal"] == "*" and statement["Action"] == "s3:*"
    assert statement["Resource"] == [bucket, f"{bucket}/*"]
    assert statement["Condition"] == {"Bool": {"aws:SecureTransport": "false"}}


def test_every_argument_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "boundary", *ARGS[:-2]])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert exit_info.value.code == 2
