"""Static checks of the offline IAM plan files (nothing is applied to any account).

They guard the zero-cost list of plan section 17.16 and least privilege; they do not prove
that AWS evaluates the conditions as intended.
"""

import json
import os

from conftest import PHASE0_DIR

IAM_DIR = os.path.join(PHASE0_DIR, "iam")

FORBIDDEN_ALLOW_PREFIXES = ("kms:", "ec2:", "s3:", "rds:", "logs:", "cloudtrail:", "ce:", "organizations:", "lambda:")


def load(name):
    with open(os.path.join(IAM_DIR, name), "r", encoding="utf-8") as handle:
        return json.load(handle)


def as_list(value):
    if isinstance(value, list):
        return value
    return [value]


def actions_of(document, effect):
    found = []
    for statement in document["Statement"]:
        if statement["Effect"] != effect:
            continue
        for action in as_list(statement.get("Action", [])):
            found.append(action)
    return found


def test_the_policy_files_are_valid_json_documents():
    for name in ("operator-policy.json", "boundary.json", "connect.json", "trust.json"):
        document = load(name)
        assert document["Version"] == "2012-10-17", name
        assert len(document["Statement"]) > 0, name


def test_no_policy_allows_a_billed_service_or_a_full_wildcard():
    for name in ("operator-policy.json", "boundary.json", "connect.json"):
        for action in actions_of(load(name), "Allow"):
            assert action != "*", name
            assert not action.endswith(":*"), name + " " + action
            for prefix in FORBIDDEN_ALLOW_PREFIXES:
                assert not action.startswith(prefix), name + " " + action


def test_the_operator_policy_denies_multi_region_and_the_billed_extras():
    denied = actions_of(load("operator-policy.json"), "Deny")
    for action in (
        "dsql:PutMultiRegionProperties",
        "dsql:PutWitnessRegion",
        "dsql:AddPeerCluster",
        "kms:CreateKey",
        "ec2:CreateNatGateway",
        "ec2:CreateVpcEndpoint",
        "cloudtrail:PutEventSelectors",
        "ce:*",
    ):
        assert action in denied, action


def test_cluster_actions_are_limited_to_the_tag_and_the_region():
    for statement in load("operator-policy.json")["Statement"]:
        if statement["Effect"] != "Allow":
            continue
        dsql_actions = []
        for action in as_list(statement["Action"]):
            if action.startswith("dsql:"):
                dsql_actions.append(action)
        if len(dsql_actions) == 0:
            continue
        condition = json.dumps(statement.get("Condition", {}))
        assert "eu-north-1" in condition or "aws:ResourceTag/purpose" in condition, statement["Sid"]


def test_delete_and_admin_connect_reach_only_the_one_cluster():
    """A tag that the operator can write must not open any other cluster."""
    found = 0
    for statement in load("operator-policy.json")["Statement"]:
        if statement["Effect"] != "Allow":
            continue
        actions = as_list(statement["Action"])
        if "dsql:DeleteCluster" in actions or "dsql:DbConnectAdmin" in actions:
            assert statement["Resource"] == "CLUSTER_ARN", statement["Sid"]
            found = found + 1
    assert found == 1
    assert "budgets:ModifyBudget" not in actions_of(load("operator-policy.json"), "Allow")


def test_phase0_roles_can_only_be_created_with_the_boundary():
    for statement in load("operator-policy.json")["Statement"]:
        if statement["Effect"] != "Allow":
            continue
        actions = as_list(statement["Action"])
        if "iam:CreateRole" in actions or "iam:PutRolePolicy" in actions:
            assert statement["Resource"].endswith(":role/dsql-phase0/*")
            assert statement["Condition"]["StringEquals"]["iam:PermissionsBoundary"] == "BOUNDARY_ARN"


def test_the_boundary_lets_a_test_role_connect_and_nothing_else():
    document = load("boundary.json")
    assert actions_of(document, "Allow") == ["dsql:DbConnect"]
    deny_all_else = False
    for statement in document["Statement"]:
        if statement["Effect"] == "Deny" and statement.get("NotAction") == "dsql:DbConnect":
            deny_all_else = statement["Resource"] == "*"
    assert deny_all_else is True
    assert actions_of(load("connect.json"), "Allow") == ["dsql:DbConnect"]
    assert "dsql:DbConnectAdmin" not in actions_of(document, "Allow")


def test_the_plan_files_hold_placeholders_and_no_account_id():
    for name in ("operator-policy.json", "boundary.json", "connect.json", "trust.json"):
        with open(os.path.join(IAM_DIR, name), "r", encoding="utf-8") as handle:
            text = handle.read()
        digits = 0
        for character in text:
            if character in "0123456789":
                digits = digits + 1
            else:
                digits = 0
            assert digits < 12, name + " contains a 12 digit number"
