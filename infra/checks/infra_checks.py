"""Local checks of the Sujuvast infrastructure (D1, D1-R).

Run: python3 -I infra/checks/infra_checks.py

The checks read files only. They create no cloud resource, make no network
call and need no AWS credential. Each check returns a list of findings; an
empty list means that the check passed.

Scope: the checks are allowlists of the D1 drafts. They prove that the
drafts in this repository keep the listed rules. They do not prove what AWS
will enforce: IAM Access Analyzer and the policy simulator must confirm that
in D2.
"""

import hashlib
import json
import sys
from pathlib import Path

import yaml

INFRA_DIR = Path(__file__).resolve().parent.parent
REPOSITORY_DIR = INFRA_DIR.parent
CHECKS_DIR = INFRA_DIR / "checks"
IAM_DIR = INFRA_DIR / "iam"
ENVIRONMENTS_FILE = INFRA_DIR / "config" / "environments.json"
STAGES_FILE = INFRA_DIR / "src" / "stages.ts"
SST_CONFIG_FILE = INFRA_DIR / "sst.config.ts"
WORKFLOWS_DIR = REPOSITORY_DIR / ".github" / "workflows"
ACTIONS_DIR = REPOSITORY_DIR / ".github" / "actions"

POLICY_VERSION = "2012-10-17"
REGION = "eu-north-1"
ROOT_DOMAIN = "sujuvast.fi"
ACCOUNT_PLACEHOLDER_PREFIX = "ACCOUNT_ID_"
EXPECTED_DOMAINS = {
    "development": ("dev.sujuvast.fi", "api.dev.sujuvast.fi"),
    "test": ("test.sujuvast.fi", "api.test.sujuvast.fi"),
    "demo": ("demo.sujuvast.fi", None),
    "production": ("sujuvast.fi", "api.sujuvast.fi"),
}
EXPECTED_STAGES = ("local", "development", "test", "demo", "production")
GITHUB_OIDC_PROVIDER = "token.actions.githubusercontent.com"
GITHUB_WORKFLOW_REF = "valtteri-cybersecurity/CareLog/.github/workflows/cloud-deploy.yml"
ROLE_PREFIX = "arn:aws:iam::${AccountId}:role/sujuvast-${Stage}-"
FUNCTION_PREFIX = "arn:aws:lambda:${Region}:${AccountId}:function:sujuvast-${Stage}-"
DATABASE_PREFIX = "arn:aws:rds-db:${Region}:${AccountId}:dbuser:${DbResourceId}/"
LOG_PREFIX = "arn:aws:logs:${Region}:${AccountId}:log-group:/aws/lambda/sujuvast-${Stage}-"

KEY_PURPOSES = {
    "${BusinessKeyArn}": "business-field",
    "${SeedKeyArn}": "authenticator-seed",
}

ENI_ACTIONS = frozenset(
    {
        "ec2:createnetworkinterface",
        "ec2:describenetworkinterfaces",
        "ec2:deletenetworkinterface",
        "ec2:assignprivateipaddresses",
        "ec2:unassignprivateipaddresses",
    }
)
LOG_ACTIONS = frozenset({"logs:createlogstream", "logs:putlogevents"})
CRYPTO_ACTIONS = frozenset(
    {
        "kms:decrypt",
        "kms:encrypt",
        "kms:generatedatakey",
        "kms:generatedatakeywithoutplaintext",
        "kms:reencryptfrom",
        "kms:reencryptto",
        "kms:creategrant",
    }
)

# Every runtime policy: its workload name, whether it runs in the VPC, the
# exact Allow actions, the database accounts and the keys it may use.
RUNTIME_RULES = {
    "runtime-api-business.json": {
        "workload": "api-business",
        "vpc": True,
        "actions": ("kms:generatedatakey", "kms:decrypt", "rds-db:connect"),
        "users": ("carelog_app",),
        "keys": ("${BusinessKeyArn}",),
    },
    "runtime-api-identity.json": {
        "workload": "api-identity",
        "vpc": True,
        "actions": ("kms:generatedatakey", "kms:decrypt", "rds-db:connect", "ses:sendemail"),
        "users": (
            "carelog_auth",
            "carelog_auth_state",
            "carelog_credential",
            "carelog_identity",
            "carelog_rate_limit",
            "carelog_mfa",
        ),
        "keys": ("${SeedKeyArn}",),
    },
    "runtime-api-activation.json": {
        "workload": "api-activation",
        "vpc": True,
        "actions": ("rds-db:connect",),
        "users": ("carelog_activation",),
        "keys": (),
    },
    "runtime-envelope-verifier-business-field.json": {
        "workload": "envelope-verifier-business-field",
        "vpc": True,
        "actions": ("kms:decrypt",),
        "users": (),
        "keys": ("${BusinessKeyArn}",),
    },
    "runtime-envelope-verifier-authenticator-seed.json": {
        "workload": "envelope-verifier-authenticator-seed",
        "vpc": True,
        "actions": ("kms:decrypt",),
        "users": (),
        "keys": ("${SeedKeyArn}",),
    },
    "runtime-key-maintenance.json": {
        "workload": "key-maintenance",
        "vpc": True,
        "actions": (
            "kms:reencryptfrom",
            "kms:reencryptto",
            "rds-db:connect",
        ),
        "users": ("carelog_mfa_maintenance",),
        "keys": ("${BusinessKeyArn}", "${SeedKeyArn}"),
    },
    "runtime-migrator.json": {
        "workload": "migrator",
        "vpc": True,
        "actions": ("rds-db:connect",),
        "users": ("carelog_migrator",),
        "keys": (),
    },
    "runtime-scheduled-cleanup.json": {
        "workload": "scheduled-cleanup",
        "vpc": True,
        "actions": ("rds-db:connect",),
        "users": (
            "carelog_auth_maintenance",
            "carelog_rate_limit_maintenance",
            "carelog_mfa_maintenance",
        ),
        "keys": (),
    },
}

ROTATION_FUNCTIONS = (
    FUNCTION_PREFIX + "key-maintenance",
    FUNCTION_PREFIX + "envelope-verifier-business-field",
    FUNCTION_PREFIX + "envelope-verifier-authenticator-seed",
)
STAGE_VPC = "${VpcId}"

# The workloads that may use each key, and the operations of each workload.
KEY_POLICY_RULES = {
    "keypolicy-business-field.json": {
        "purpose": "business-field",
        "users": {
            "api-business": ("kms:generatedatakey", "kms:decrypt"),
            "envelope-verifier-business-field": ("kms:decrypt",),
            "key-maintenance": ("kms:reencryptfrom", "kms:reencryptto"),
        },
    },
    "keypolicy-authenticator-seed.json": {
        "purpose": "authenticator-seed",
        "users": {
            "api-identity": ("kms:generatedatakey", "kms:decrypt"),
            "envelope-verifier-authenticator-seed": ("kms:decrypt",),
            "key-maintenance": ("kms:reencryptfrom", "kms:reencryptto"),
        },
    },
}
KEY_ADMIN_ROLE = "arn:aws:iam::${AccountId}:role/sujuvast-key-admin"

# The only functions that CI may create or update.
CI_FUNCTIONS = ("api-business", "api-identity", "api-activation", "scheduled-cleanup")
DEPLOY_FILES = {
    "deploy-ci-nonprod.json": False,
    "deploy-ci-production.json": True,
}
DEPLOY_ALLOWED_ACTIONS = frozenset(
    {
        "s3:listbucket",
        "s3:getobject",
        "s3:putobject",
        "s3:deleteobject",
        "ssm:getparameter",
        "ssm:putparameter",
        "lambda:createfunction",
        "lambda:updatefunctioncode",
        "lambda:updatefunctionconfiguration",
        "lambda:getfunction",
        "lambda:getfunctionconfiguration",
        "lambda:putfunctionconcurrency",
        "lambda:tagresource",
        "lambda:listversionsbyfunction",
        "lambda:publishversion",
        "lambda:deletefunction",
        "iam:passrole",
        "apigateway:get",
        "apigateway:post",
        "apigateway:patch",
        "apigateway:put",
        "apigateway:delete",
        "logs:createloggroup",
        "logs:putretentionpolicy",
        "logs:describeloggroups",
        "logs:tagresource",
        "logs:deleteloggroup",
        "cloudfront:createinvalidation",
        "cloudfront:getdistribution",
        "cloudfront:getinvalidation",
    }
)
DEPLOY_REQUIRED_DENY = frozenset(
    {
        "iam:createrole",
        "iam:putrolepolicy",
        "iam:attachrolepolicy",
        "iam:updateassumerolepolicy",
        "iam:createpolicyversion",
        "iam:putrolepermissionsboundary",
        "iam:deleterolepermissionsboundary",
        "iam:createuser",
        "iam:createaccesskey",
        "iam:createopenidconnectprovider",
        "kms:createkey",
        "kms:putkeypolicy",
        "kms:creategrant",
        "kms:schedulekeydeletion",
        "kms:disablekey",
        "kms:disablekeyrotation",
        "kms:decrypt",
        "kms:generatedatakey",
        "rds:deletedbcluster",
        "rds-db:connect",
        "lambda:addpermission",
        "route53:changeresourcerecordsets",
        "cloudtrail:stoplogging",
        "cloudtrail:deletetrail",
        "cloudtrail:updatetrail",
        "cloudtrail:puteventselectors",
    }
)
PRODUCTION_REQUIRED_DENY = frozenset(
    {
        "lambda:deletefunction",
        "apigateway:delete",
        "logs:deleteloggroup",
        "s3:deleteobject",
        "s3:deletebucket",
    }
)

BOUNDARY_ACTIONS = frozenset(
    {
        "logs:createlogstream",
        "logs:putlogevents",
        "kms:generatedatakey",
        "kms:decrypt",
        "kms:reencryptfrom",
        "kms:reencryptto",
        "rds-db:connect",
        "ses:sendemail",
        "lambda:invokefunction",
    }
)
BOUNDARY_ROLE_BINDINGS = {
    "rds-db:connect": ("migrator",),
    "kms:reencryptfrom": ("key-maintenance",),
    "ses:sendemail": ("api-identity",),
    "lambda:invokefunction": ("key-rotation-orchestrator", "scheduler-cleanup"),
}

TRUST_RULES = {
    "trust-github-deploy-production.json": ("production", "main"),
    "trust-github-deploy-nonprod.json": ("nonprod", "development"),
    "trust-github-deploy-demo.json": ("demo", "main"),
}

# Interface endpoint policies: the actions, resources and roles that may pass.
ENDPOINT_RULES = {
    "endpoint-kms.json": {
        "actions": ("kms:generatedatakey", "kms:decrypt", "kms:reencryptfrom", "kms:reencryptto"),
        "resources": ("${BusinessKeyArn}", "${SeedKeyArn}"),
        "roles": (
            "api-business",
            "api-identity",
            "key-maintenance",
            "envelope-verifier-business-field",
            "envelope-verifier-authenticator-seed",
        ),
    },
    "endpoint-ses.json": {
        "actions": ("ses:sendemail",),
        "resources": ("${SesIdentityArn}", "${SesConfigurationSetArn}"),
        "roles": ("api-identity",),
    },
}
# Identity policies of the human key administration roles.
ADMIN_RULES = {
    "admin-key-admin.json": ("kms:createkey", "kms:tagresource", "kms:listkeys", "kms:listaliases"),
    "admin-key-breakglass.json": ("iam:getrole", "iam:getrolepolicy", "iam:updateassumerolepolicy", "iam:putrolepolicy"),
    "admin-breakglass-user.json": ("sts:assumerole",),
}
OTHER_TRUST_FILES = (
    "trust-key-admin.json",
    "trust-key-breakglass.json",
    "trust-key-rotation-orchestrator.json",
    "trust-scheduler-cleanup.json",
)
ROOT_TRUST_FILES = ("trust-key-admin.json", "trust-key-breakglass.json")
BREAKGLASS_USER_ROLES = (
    "arn:aws:iam::${NonprodAccountId}:role/sujuvast-key-breakglass",
    "arn:aws:iam::${ProdAccountId}:role/sujuvast-key-breakglass",
)
ORCHESTRATOR_FILE = "service-key-rotation-orchestrator.json"
SCHEDULER_FILE = "service-scheduler-cleanup.json"
SCP_FILES = {
    "scp-workload-baseline.json": (
        "OnlyApprovedRegions",
        "NoLongLivedIamCredentials",
        "ProtectAudit",
        "NoInternetPaths",
        "NoLambdaOutsideVpc",
        "ProtectKeyAdministrationRoleIdentity",
        "KeyDeletionOnlyByBreakGlass",
        "DatabaseDeletionOnlyByBreakGlass",
    ),
    "scp-key-administration.json": ("ProtectKeyAdministrationRolePolicies",),
}

EXPECTED_POLICY_FILES = frozenset(
    list(RUNTIME_RULES)
    + list(KEY_POLICY_RULES)
    + list(DEPLOY_FILES)
    + list(TRUST_RULES)
    + list(ENDPOINT_RULES)
    + list(ADMIN_RULES)
    + list(OTHER_TRUST_FILES)
    + list(SCP_FILES)
    + [ORCHESTRATOR_FILE, SCHEDULER_FILE, "boundary-workload.json"]
)

# CloudWatch Logs accepts only these retention values.
LOG_RETENTION_VALUES = frozenset(
    {1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827}
)
MAX_THROTTLE_RATE = 50
MAX_THROTTLE_BURST = 100
MAX_FUNCTION_CONCURRENCY = 10
MAX_AURORA_ACU = 2
REQUIRED_FUNCTIONS = frozenset(
    {
        "api-business",
        "api-identity",
        "api-activation",
        "scheduled-cleanup",
        "migrator",
        "key-maintenance",
        "envelope-verifier-business-field",
        "envelope-verifier-authenticator-seed",
    }
)

# Workflow rules. Only workflow_dispatch is a manual event.
MANUAL_EVENTS = ("workflow_dispatch",)
OWNED_WORKFLOWS = ("cloud-checks.yml",)
# In D1 no workflow step may call a deployment tool.
FORBIDDEN_RUN_TOKENS = frozenset(
    {
        "sst",
        "pulumi",
        "terraform",
        "tofu",
        "terragrunt",
        "cdk",
        "cdktf",
        "aws",
        "awscli",
        "sam",
        "serverless",
        "deploy",
        "cloudformation",
    }
)
# The only actions a workflow may use. Anything else (docker images, cloud
# deploy actions, github-script) needs a reviewed change of this list.
ALLOWED_ACTIONS = (
    "actions/checkout",
    "actions/setup-python",
    "actions/setup-node",
    "actions/cache",
    "actions/upload-artifact",
    "actions/download-artifact",
)
FORBIDDEN_RUN_PREFIXES = ("sst@", "aws-cdk", "@pulumi", "pulumi@")

# DSQL-AUTO-01R (owner GO 2026-12-13, reviewed by agent C): the only workflow
# that may request a GitHub OIDC token and call the AWS CLI. Its structure is
# checked exactly (check_dsql_live_workflow); every other workflow keeps every
# D1 rule, and a copy of this workflow under another name is refused.
DSQL_LIVE_WORKFLOW = "dsql-live.yml"
DSQL_LIVE_TRIGGER = {"push": {"branches": ["dsql-ci/run"]}}
DSQL_LIVE_CONCURRENCY = {"group": "dsql-dev-cluster", "cancel-in-progress": False}
DSQL_LIVE_JOB_CONDITION = (
    "github.repository == 'valtteri-cybersecurity/CareLog' && "
    "github.ref == 'refs/heads/dsql-ci/run' && vars.DSQL_CI_ENABLED == 'true'"
)
DSQL_LIVE_JOB_PERMISSIONS = {
    "gate": {"actions": "read", "contents": "read", "id-token": "write"},
    "network": {},
    "runtime": {"contents": "read", "id-token": "write"},
}
# The only AWS CLI calls of each job, matched as exact text.
DSQL_LIVE_AWS_CALLS = {
    "gate": ("aws sts get-caller-identity", "aws cloudwatch get-metric-statistics"),
    "network": (),
    "runtime": (
        "aws sts get-caller-identity",
        "aws dsql generate-db-connect-auth-token",
        "aws configure export-credentials --format env",
    ),
}
DSQL_LIVE_AWS_VARIABLES = ("AWS_ROLE_ARN", "AWS_WEB_IDENTITY_TOKEN_FILE")
DSQL_LIVE_FORBIDDEN_TEXTS = ("GITHUB_ENV", "GITHUB_OUTPUT", "set -x", "secrets.", "continue-on-error")
DSQL_LIVE_MAX_MINUTES = 15
DSQL_LIVE_ALLOWED_JOB_KEYS = frozenset(
    {"name", "needs", "if", "runs-on", "timeout-minutes", "permissions", "steps"}
)
AWS_CREDENTIAL_NAMES = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_ROLE_ARN",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
)
TOKEN_SEPARATORS = " \t\n\r;&|()<>\"'`$={}[],\\"

# Texts that must never appear in the infrastructure files.
SECRET_MARKERS = (
    "aws_secret_access_key",
    "AWS_SECRET_ACCESS_KEY=",
    "AWS_SECRET_ACCESS_KEY:",
    "BEGIN RSA PRIVATE KEY",
    "BEGIN PRIVATE KEY",
    "BEGIN EC PRIVATE KEY",
    "BEGIN ENCRYPTED PRIVATE KEY",
    "BEGIN OPENSSH PRIVATE KEY",
    "ghp_",
    "gho_",
    "ghs_",
    "github_pat_",
)
ACCESS_KEY_PREFIXES = ("AKIA", "ASIA")
ACCESS_KEY_LENGTH = 20
SECRET_KEY_LENGTH = 40
SECRET_KEY_CHARACTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789/+"


class DuplicateKeyError(ValueError):
    """A JSON object has the same key twice."""


def _reject_duplicates(pairs: list) -> dict:
    """Build a JSON object and refuse duplicate keys."""
    result = {}
    for pair in pairs:
        if pair[0] in result:
            raise DuplicateKeyError("duplicate key " + str(pair[0]))
        result[pair[0]] = pair[1]
    return result


def load_json(path: Path) -> object:
    """Read a JSON file. Duplicate keys are an error."""
    with open(path, encoding="utf-8") as handle:
        return json.load(handle, object_pairs_hook=_reject_duplicates)


def as_list(value: object) -> list:
    """Return the value as a list, as IAM allows a single value or a list."""
    if isinstance(value, list):
        return value
    result = []
    result.append(value)
    return result


def lower_actions(value: object) -> list:
    """Return the actions of a statement in lower case (IAM ignores case)."""
    result = []
    for action in as_list(value):
        result.append(str(action).lower())
    return result


def statement_label(name: str, statement: dict) -> str:
    """Return a label for findings."""
    return name + " " + str(statement.get("Sid", "<no Sid>"))


def string_equals(statement: dict) -> dict:
    """Return the StringEquals block of a statement, or an empty mapping."""
    condition = statement.get("Condition")
    if not isinstance(condition, dict):
        return {}
    equals = condition.get("StringEquals")
    if not isinstance(equals, dict):
        return {}
    return equals


def check_policy_document(name: str, document: object) -> list:
    """Return the findings of one policy file."""
    findings = []
    if name not in EXPECTED_POLICY_FILES:
        findings.append(name + ": unknown policy file, add its rules to the checker")
        return findings
    if not isinstance(document, dict):
        findings.append(name + ": the document is not an object")
        return findings
    if document.get("Version") != POLICY_VERSION:
        findings.append(name + ": Version must be " + POLICY_VERSION)
    statements = document.get("Statement")
    if not isinstance(statements, list) or len(statements) == 0:
        findings.append(name + ": Statement must be a non-empty list")
        return findings

    sids = []
    for statement in statements:
        if not isinstance(statement, dict):
            findings.append(name + ": a statement is not an object")
            return findings
        sid = statement.get("Sid")
        if sid is None:
            findings.append(name + ": every statement needs a Sid")
        elif sid in sids:
            findings.append(name + ": duplicate Sid " + str(sid))
        sids.append(sid)
        findings.extend(_check_generic_statement(name, statement))

    if name in RUNTIME_RULES:
        findings.extend(check_runtime_policy(name, statements))
    elif name in KEY_POLICY_RULES:
        findings.extend(check_key_policy(name, statements))
    elif name in DEPLOY_FILES:
        findings.extend(check_deploy_policy(name, statements))
    elif name in TRUST_RULES:
        findings.extend(check_trust_policy(name, statements))
    elif name in ENDPOINT_RULES:
        findings.extend(check_endpoint_policy(name, statements))
    elif name in ADMIN_RULES:
        findings.extend(check_admin_policy(name, statements))
    elif name in OTHER_TRUST_FILES:
        findings.extend(check_other_trust(name, statements))
    elif name == ORCHESTRATOR_FILE:
        findings.extend(check_orchestrator_policy(name, statements))
    elif name == SCHEDULER_FILE:
        findings.extend(check_scheduler_policy(name, statements))
    elif name in SCP_FILES:
        findings.extend(check_scp(name, statements))
    else:
        findings.extend(check_boundary_policy(name, statements))
    return findings


def _check_generic_statement(name: str, statement: dict) -> list:
    """Return the findings that apply to every statement."""
    findings = []
    label = statement_label(name, statement)
    effect = statement.get("Effect")
    if effect != "Allow" and effect != "Deny":
        findings.append(label + ": Effect must be Allow or Deny")
        return findings
    if effect == "Deny":
        return findings

    if "NotAction" in statement or "NotResource" in statement:
        findings.append(label + ": Allow with NotAction or NotResource is not allowed")
    if "NotPrincipal" in statement:
        findings.append(label + ": NotPrincipal is not allowed")
    principal = statement.get("Principal")
    if principal == "*" and not name.startswith("endpoint-"):
        findings.append(label + ": Allow to every principal is not allowed")
    if isinstance(principal, dict):
        for value in as_list(principal.get("AWS", [])):
            if value == "*":
                findings.append(label + ": Allow to everyone is not allowed")
            if str(value).endswith(":root") and name not in ROOT_TRUST_FILES:
                findings.append(label + ": Allow to a whole account is not allowed")

    for action in lower_actions(statement.get("Action", [])):
        if "*" in action or "?" in action:
            findings.append(label + ": wildcard action " + action)
    return findings


def _resource_is_scoped(resource: str) -> bool:
    """Tell whether an Allow resource names this account and stage only."""
    if resource == "*":
        return False
    star = resource.find("*")
    if star >= 0:
        stage = resource.find("${Stage}")
        api = resource.find("${ApiId}")
        if (stage < 0 or stage > star) and (api < 0 or api > star):
            return False
    if resource.startswith("arn:aws:apigateway:${Region}::"):
        return True
    if resource.startswith("arn:aws:s3:::"):
        return True
    if resource.startswith("${"):
        return True
    return "${AccountId}" in resource


def _check_eni_statements(name: str, statements: list, workload: str) -> list:
    """Return the findings of the VPC network interface rules.

    workload is kept for the labels of future rules.
    """
    return _check_eni_rules(name, statements)


def _check_eni_rules(name: str, statements: list) -> list:
    """Return the findings of the VPC network interface rules."""
    findings = []
    has_allow = False
    has_deny = False
    for statement in statements:
        actions = lower_actions(statement.get("Action", []))
        uses_eni = False
        for action in actions:
            if action in ENI_ACTIONS:
                uses_eni = True
        if not uses_eni:
            continue
        label = statement_label(name, statement)
        if statement.get("Effect") == "Allow":
            has_allow = True
            for action in actions:
                if action not in ENI_ACTIONS:
                    findings.append(label + ": network interface rights must stand alone")
            if string_equals(statement).get("aws:RequestedRegion") != "${Region}":
                findings.append(label + ": network interface rights need the region")
        else:
            if statement == expected_eni_deny("NoEniFromFunctionCode"):
                has_deny = True
    if not has_allow:
        findings.append(name + ": a VPC function needs the network interface rights")
    if not has_deny:
        findings.append(name + ": function code must be denied the network interface rights")
    return findings


def check_runtime_policy(name: str, statements: list) -> list:
    """Return the findings of a workload runtime policy."""
    findings = []
    rules = RUNTIME_RULES[name]
    workload = rules["workload"]
    allowed = frozenset(rules["actions"])

    if rules["vpc"]:
        findings.extend(_check_eni_statements(name, statements, workload))

    has_logs = False
    for statement in statements:
        if statement.get("Effect") != "Allow":
            continue
        label = statement_label(name, statement)
        actions = lower_actions(statement.get("Action", []))
        resources = as_list(statement.get("Resource", []))
        is_logs = False
        is_eni = False
        for action in actions:
            if action in LOG_ACTIONS:
                is_logs = True
            elif action in ENI_ACTIONS:
                is_eni = True
                if not rules["vpc"]:
                    findings.append(label + ": a function outside the VPC needs no " + action)
            elif action not in allowed:
                findings.append(label + ": runtime action not allowed " + action)
        if is_logs:
            has_logs = True
            if resources != [LOG_PREFIX + workload + ":*"]:
                findings.append(label + ": logs only to the own log group")
            for action in actions:
                if action not in LOG_ACTIONS:
                    findings.append(label + ": log rights must stand alone")
            continue
        if is_eni:
            continue
        for resource in resources:
            if not _resource_is_scoped(str(resource)):
                findings.append(label + ": resource not scoped " + str(resource))
        findings.extend(_check_runtime_statement(label, statement, actions, resources, rules))
    if not has_logs:
        findings.append(name + ": the own log group rights are missing")
    return findings


def _check_runtime_statement(
    label: str, statement: dict, actions: list, resources: list, rules: dict
) -> list:
    """Return the findings of one runtime statement by service."""
    findings = []
    services = []
    for action in actions:
        service = action.split(":")[0]
        if service not in services:
            services.append(service)
    if len(services) != 1:
        findings.append(label + ": one service per statement")
        return findings
    service = services[0]

    if service == "kms":
        findings.extend(_check_runtime_kms(label, statement, actions, resources, rules))
    elif service == "rds-db":
        for resource in resources:
            user = ""
            if str(resource).startswith(DATABASE_PREFIX):
                user = str(resource)[len(DATABASE_PREFIX) :]
            if user not in rules["users"]:
                findings.append(label + ": database account not allowed")
    elif service == "ses":
        if string_equals(statement).get("ses:FromAddress") != "no-reply@${WebDomain}":
            findings.append(label + ": email needs the fixed sender address")
        if string_equals(statement).get("aws:SourceVpc") != STAGE_VPC:
            findings.append(label + ": email only from the stage VPC")
        if resources != ["${SesIdentityArn}", "${SesConfigurationSetArn}"]:
            findings.append(label + ": email only for the own identity and configuration set")
    return findings


def _check_runtime_kms(
    label: str, statement: dict, actions: list, resources: list, rules: dict
) -> list:
    """Return the findings of a runtime KMS statement."""
    findings = []
    if len(resources) != 1 or resources[0] not in rules["keys"]:
        findings.append(label + ": one allowed key per statement")
        return findings
    equals = string_equals(statement)
    if equals.get("kms:EncryptionContext:app") != "CareLog":
        findings.append(label + ": KMS use needs the app context")
    if equals.get("kms:EncryptionContext:purpose") != KEY_PURPOSES[resources[0]]:
        findings.append(label + ": KMS use needs the purpose of the key")
    if equals.get("aws:SourceVpc") != STAGE_VPC:
        findings.append(label + ": KMS use only from the stage VPC")
    is_reencrypt = False
    for action in actions:
        if action.startswith("kms:reencrypt"):
            is_reencrypt = True
    if is_reencrypt:
        condition = statement.get("Condition", {})
        same_key = ""
        if isinstance(condition.get("Bool"), dict):
            same_key = str(condition["Bool"].get("kms:ReEncryptOnSameKey", ""))
        if same_key != "true":
            findings.append(label + ": ReEncrypt must stay on the same key")
    return findings


KEY_ADMIN_ACTIONS = (
    "kms:DescribeKey",
    "kms:GetKeyPolicy",
    "kms:PutKeyPolicy",
    "kms:GetKeyRotationStatus",
    "kms:EnableKeyRotation",
    "kms:ListResourceTags",
    "kms:TagResource",
    "kms:CancelKeyDeletion",
    "kms:ScheduleKeyDeletion",
    "kms:DisableKey",
    "kms:EnableKey",
)
KEY_DENIED_CRYPTO = (
    "kms:Decrypt",
    "kms:Encrypt",
    "kms:GenerateDataKey",
    "kms:GenerateDataKeyWithoutPlaintext",
    "kms:GenerateDataKeyPair",
    "kms:GenerateDataKeyPairWithoutPlaintext",
    "kms:ReEncryptFrom",
    "kms:ReEncryptTo",
    "kms:CreateGrant",
)
KEY_USE_ACTIONS = {
    "api-business": ("kms:GenerateDataKey", "kms:Decrypt"),
    "api-identity": ("kms:GenerateDataKey", "kms:Decrypt"),
    "envelope-verifier-business-field": ("kms:Decrypt",),
    "envelope-verifier-authenticator-seed": ("kms:Decrypt",),
    "key-maintenance": ("kms:ReEncryptFrom", "kms:ReEncryptTo"),
}
KEY_USE_SIDS = {
    "api-business": "UseApiBusiness",
    "api-identity": "UseApiIdentity",
    "envelope-verifier-business-field": "UseEnvelopeVerifierBusinessField",
    "envelope-verifier-authenticator-seed": "UseEnvelopeVerifierAuthenticatorSeed",
    "key-maintenance": "UseKeyMaintenance",
}
KEY_USERS = {
    "keypolicy-business-field.json": (
        "api-business",
        "envelope-verifier-business-field",
        "key-maintenance",
    ),
    "keypolicy-authenticator-seed.json": (
        "api-identity",
        "envelope-verifier-authenticator-seed",
        "key-maintenance",
    ),
}


KEY_BREAKGLASS_ROLE = "arn:aws:iam::${AccountId}:role/sujuvast-key-breakglass"
FOUNDATION_OPERATOR_ROLE = "${FoundationOperatorRoleArn}"
ADMIN_PRINCIPALS = (KEY_ADMIN_ROLE, KEY_BREAKGLASS_ROLE, FOUNDATION_OPERATOR_ROLE)
FOUNDATION_READ_ACTIONS = (
    "kms:DescribeKey",
    "kms:GetKeyPolicy",
    "kms:GetKeyRotationStatus",
    "kms:ListResourceTags",
)
BREAKGLASS_ONLY_ACTIONS = ("kms:ScheduleKeyDeletion", "kms:DisableKey")


def expected_key_policy(name: str) -> dict:
    """Return the reviewed key policy. Any other content is a finding.

    The key admin creates and manages the key, the break-glass role can
    also disable or schedule the deletion of a key, the foundation operator
    can only read it. No administrator can use the key. Every use needs the
    app and purpose context and must come through the KMS endpoint.
    """
    purpose = KEY_POLICY_RULES[name]["purpose"]
    admin_actions = []
    for action in KEY_ADMIN_ACTIONS:
        if action not in BREAKGLASS_ONLY_ACTIONS:
            admin_actions.append(action)
    statements = []
    statements.append(
        {
            "Sid": "KeyAdministrationWithoutUse",
            "Effect": "Allow",
            "Principal": {"AWS": KEY_ADMIN_ROLE},
            "Action": admin_actions,
            "Resource": "*",
        }
    )
    statements.append(
        {
            "Sid": "BreakGlassAdministrationWithoutUse",
            "Effect": "Allow",
            "Principal": {"AWS": KEY_BREAKGLASS_ROLE},
            "Action": list(KEY_ADMIN_ACTIONS),
            "Resource": "*",
        }
    )
    statements.append(
        {
            "Sid": "FoundationReadOnly",
            "Effect": "Allow",
            "Principal": {"AWS": FOUNDATION_OPERATOR_ROLE},
            "Action": list(FOUNDATION_READ_ACTIONS),
            "Resource": "*",
        }
    )
    principals = []
    for user in KEY_USERS[name]:
        principals.append(ROLE_PREFIX + user)
        condition = {
            "StringEquals": {
                "kms:EncryptionContext:app": "CareLog",
                "kms:EncryptionContext:purpose": purpose,
                "aws:SourceVpc": STAGE_VPC,
            }
        }
        if user == "key-maintenance":
            condition["Bool"] = {"kms:ReEncryptOnSameKey": "true"}
        statements.append(
            {
                "Sid": KEY_USE_SIDS[user],
                "Effect": "Allow",
                "Principal": {"AWS": ROLE_PREFIX + user},
                "Action": list(KEY_USE_ACTIONS[user]),
                "Resource": "*",
                "Condition": condition,
            }
        )
    statements.append(
        {
            "Sid": "NoCryptoForAnyoneElse",
            "Effect": "Deny",
            "Principal": {"AWS": "*"},
            "Action": list(KEY_DENIED_CRYPTO),
            "Resource": "*",
            "Condition": {"ArnNotEquals": {"aws:PrincipalArn": principals}},
        }
    )
    statements.append(
        {
            "Sid": "CryptoOnlyFromTheStageVpc",
            "Effect": "Deny",
            "Principal": {"AWS": "*"},
            "Action": list(KEY_DENIED_CRYPTO),
            "Resource": "*",
            "Condition": {"StringNotEquals": {"aws:SourceVpc": STAGE_VPC}},
        }
    )
    statements.append(
        {
            "Sid": "NoReEncryptToAnotherKey",
            "Effect": "Deny",
            "Principal": {"AWS": "*"},
            "Action": ["kms:ReEncryptFrom", "kms:ReEncryptTo"],
            "Resource": "*",
            "Condition": {"Bool": {"kms:ReEncryptOnSameKey": "false"}},
        }
    )
    return {"Version": POLICY_VERSION, "Statement": statements}


def compare_exact(name: str, statements: list, expected: dict) -> list:
    """Return findings for every statement that differs from the reviewed one."""
    findings = []
    expected_by_sid = {}
    for item in expected["Statement"]:
        expected_by_sid[item["Sid"]] = item
    seen = []
    for statement in statements:
        sid = statement.get("Sid")
        seen.append(sid)
        if sid not in expected_by_sid:
            findings.append(statement_label(name, statement) + ": statement not in the reviewed policy")
        elif statement != expected_by_sid[sid]:
            findings.append(statement_label(name, statement) + ": statement differs from the reviewed policy")
    for sid in expected_by_sid:
        if sid not in seen:
            findings.append(name + " " + sid + ": reviewed statement is missing")
    return findings


def check_key_policy(name: str, statements: list) -> list:
    """Return the findings of a KMS key policy."""
    findings = compare_exact(name, statements, expected_key_policy(name))
    # A second, readable rule: no administration principal may use the key.
    for statement in statements:
        if statement.get("Effect") != "Allow":
            continue
        principal = statement.get("Principal")
        if not isinstance(principal, dict):
            continue
        if principal.get("AWS") in ADMIN_PRINCIPALS:
            for action in lower_actions(statement.get("Action", [])):
                if action in CRYPTO_ACTIONS:
                    findings.append(statement_label(name, statement) + ": an administrator may not use the key")
    return findings


def expected_function_deny() -> dict:
    """Return the reviewed deny of changes to every non-application function."""
    functions = []
    for function in CI_FUNCTIONS:
        functions.append(FUNCTION_PREFIX + function)
    return {
        "Sid": "NoCodeUpdateOfPrivilegedFunctions",
        "Effect": "Deny",
        "Action": [
            "lambda:UpdateFunctionCode",
            "lambda:UpdateFunctionConfiguration",
            "lambda:AddPermission",
            "lambda:CreateFunction",
        ],
        "NotResource": functions,
    }


def expected_vpc_denies() -> list:
    """Return the reviewed denies that keep CI functions in the stage VPC."""
    actions = ["lambda:CreateFunction", "lambda:UpdateFunctionConfiguration"]
    return [
        {
            "Sid": "FunctionsOnlyInTheStageVpc",
            "Effect": "Deny",
            "Action": list(actions),
            "Resource": "*",
            "Condition": {"StringNotEquals": {"lambda:VpcIds": STAGE_VPC}},
        },
        {
            "Sid": "FunctionsNeverWithoutVpc",
            "Effect": "Deny",
            "Action": list(actions),
            "Resource": "*",
            "Condition": {"Null": {"lambda:VpcIds": "true"}},
        },
        {
            "Sid": "FunctionsOnlyInPrivateSubnets",
            "Effect": "Deny",
            "Action": list(actions),
            "Resource": "*",
            "Condition": {
                "ForAnyValue:StringNotEquals": {
                    "lambda:SubnetIds": ["${PrivateSubnetIdA}", "${PrivateSubnetIdB}"]
                }
            },
        },
        {
            "Sid": "FunctionsOnlyWithTheLambdaSecurityGroup",
            "Effect": "Deny",
            "Action": list(actions),
            "Resource": "*",
            "Condition": {
                "ForAnyValue:StringNotEquals": {"lambda:SecurityGroupIds": ["${LambdaSecurityGroupId}"]}
            },
        },
    ]


def check_deploy_policy(name: str, statements: list) -> list:
    """Return the findings of a CI deploy role policy."""
    findings = []
    production = DEPLOY_FILES[name]
    functions = []
    roles = []
    app_log_groups = []
    for function in CI_FUNCTIONS:
        functions.append(FUNCTION_PREFIX + function)
        roles.append(ROLE_PREFIX + function)
        app_log_groups.append(LOG_PREFIX + function)
    denied = []
    has_function_deny = False

    for statement in statements:
        label = statement_label(name, statement)
        actions = lower_actions(statement.get("Action", []))
        if statement.get("Effect") == "Deny":
            # A deny counts only without a condition, so it cannot be
            # neutralised by a condition that is never true.
            if statement.get("Resource") == "*" and "Condition" not in statement:
                for action in actions:
                    denied.append(action)
            elif statement.get("Sid") == "NoCodeUpdateOfPrivilegedFunctions":
                has_function_deny = statement == expected_function_deny()
            continue
        resources = as_list(statement.get("Resource", []))
        for resource in resources:
            if not _resource_is_scoped(str(resource)):
                findings.append(label + ": resource not scoped " + str(resource))
            if str(resource).startswith("arn:aws:s3:::"):
                if string_equals(statement).get("aws:ResourceAccount") != "${AccountId}":
                    findings.append(label + ": S3 rights need aws:ResourceAccount")
        for action in actions:
            if action not in DEPLOY_ALLOWED_ACTIONS:
                findings.append(label + ": deploy action not allowed " + action)
            if production and ("delete" in action or "remove" in action):
                findings.append(label + ": production deploys may not delete " + action)
            if action.startswith("lambda:"):
                for resource in resources:
                    if resource not in functions:
                        findings.append(label + ": CI may change application functions only")
            if action.startswith("logs:"):
                for resource in resources:
                    if resource not in app_log_groups:
                        findings.append(label + ": CI may manage application log groups only")
            if action == "iam:passrole":
                if string_equals(statement).get("iam:PassedToService") != "lambda.amazonaws.com":
                    findings.append(label + ": roles may be passed to Lambda only")
                for resource in resources:
                    if resource not in roles:
                        findings.append(label + ": only pre-created application roles")

    for action in DEPLOY_REQUIRED_DENY:
        if action not in denied:
            findings.append(name + ": the deny list must contain " + action)
    if not has_function_deny:
        findings.append(name + ": the deny of privileged function changes must be exact")
    for expected in expected_vpc_denies():
        if expected not in statements:
            findings.append(name + " " + expected["Sid"] + ": reviewed VPC deny is missing or changed")
    if production:
        for action in PRODUCTION_REQUIRED_DENY:
            if action not in denied:
                findings.append(name + ": production must deny " + action)
    return findings


def _eni_list() -> list:
    """Return the network interface actions in their reviewed spelling."""
    return [
        "ec2:CreateNetworkInterface",
        "ec2:DescribeNetworkInterfaces",
        "ec2:DeleteNetworkInterface",
        "ec2:AssignPrivateIpAddresses",
        "ec2:UnassignPrivateIpAddresses",
    ]


ALL_FUNCTIONS_ARN = "arn:aws:lambda:${Region}:${AccountId}:function:*"


def expected_eni_deny(sid: str) -> dict:
    """Return the reviewed deny of network interface rights for function code."""
    return {
        "Sid": sid,
        "Effect": "Deny",
        "Action": _eni_list(),
        "Resource": "*",
        "Condition": {"ArnLike": {"lambda:SourceFunctionArn": ALL_FUNCTIONS_ARN}},
    }


def expected_boundary() -> dict:
    """Return the reviewed permissions boundary."""
    maximum = [
        "logs:CreateLogStream",
        "logs:PutLogEvents",
        "kms:GenerateDataKey",
        "kms:Decrypt",
        "kms:ReEncryptFrom",
        "kms:ReEncryptTo",
        "ses:SendEmail",
        "lambda:InvokeFunction",
    ]
    not_actions = []
    for action in maximum:
        not_actions.append(action)
    not_actions.append("rds-db:connect")
    for action in _eni_list():
        not_actions.append(action)
    statements = [
        {
            "Sid": "WorkloadMaximum",
            "Effect": "Allow",
            "Action": maximum,
            "Resource": "*",
            "Condition": {"StringEquals": {"aws:ResourceAccount": "${AccountId}"}},
        },
        {
            "Sid": "WorkloadDatabaseLogin",
            "Effect": "Allow",
            "Action": ["rds-db:connect"],
            "Resource": "arn:aws:rds-db:${Region}:${AccountId}:dbuser:*/carelog_*",
        },
        {"Sid": "WorkloadNetworkInterfaces", "Effect": "Allow", "Action": _eni_list(), "Resource": "*"},
        {"Sid": "NoControlPlaneFromWorkloads", "Effect": "Deny", "NotAction": not_actions, "Resource": "*"},
        {
            "Sid": "OnlyApplicationDatabaseAccounts",
            "Effect": "Deny",
            "Action": ["rds-db:connect"],
            "NotResource": "arn:aws:rds-db:${Region}:${AccountId}:dbuser:*/carelog_*",
        },
        {
            "Sid": "KmsOnlyWithApplicationContext",
            "Effect": "Deny",
            "Action": ["kms:GenerateDataKey", "kms:Decrypt", "kms:ReEncryptFrom", "kms:ReEncryptTo"],
            "Resource": "*",
            "Condition": {"StringNotEquals": {"kms:EncryptionContext:app": "CareLog"}},
        },
        {"Sid": "NoDsql", "Effect": "Deny", "Action": ["dsql:*"], "Resource": "*"},
        {
            "Sid": "MigratorAccountOnlyForMigrator",
            "Effect": "Deny",
            "Action": ["rds-db:connect"],
            "Resource": "arn:aws:rds-db:${Region}:${AccountId}:dbuser:*/carelog_migrator",
            "Condition": {"ArnNotEquals": {"aws:PrincipalArn": ROLE_PREFIX + "migrator"}},
        },
        {
            "Sid": "ReEncryptOnlyForKeyMaintenance",
            "Effect": "Deny",
            "Action": ["kms:ReEncryptFrom", "kms:ReEncryptTo"],
            "Resource": "*",
            "Condition": {"ArnNotEquals": {"aws:PrincipalArn": ROLE_PREFIX + "key-maintenance"}},
        },
        {
            "Sid": "EmailOnlyForIdentity",
            "Effect": "Deny",
            "Action": ["ses:SendEmail"],
            "Resource": "*",
            "Condition": {"ArnNotEquals": {"aws:PrincipalArn": ROLE_PREFIX + "api-identity"}},
        },
        {
            "Sid": "InvokeOnlyForRotationOrchestrator",
            "Effect": "Deny",
            "Action": ["lambda:InvokeFunction"],
            "Resource": "*",
            "Condition": {
                "ArnNotEquals": {
                    "aws:PrincipalArn": [
                        ROLE_PREFIX + "key-rotation-orchestrator",
                        ROLE_PREFIX + "scheduler-cleanup",
                    ]
                }
            },
        },
        {
            "Sid": "NoReEncryptToAnotherKey",
            "Effect": "Deny",
            "Action": ["kms:ReEncryptFrom", "kms:ReEncryptTo"],
            "Resource": "*",
            "Condition": {"Bool": {"kms:ReEncryptOnSameKey": "false"}},
        },
        expected_eni_deny("NoEniFromAnyFunctionCode"),
    ]
    return {"Version": POLICY_VERSION, "Statement": statements}


def check_boundary_policy(name: str, statements: list) -> list:
    """Return the findings of the workload permissions boundary."""
    findings = compare_exact(name, statements, expected_boundary())
    allowed = []
    not_action_deny = None
    bound_roles = {}
    has_dsql_deny = False
    has_context_deny = False
    for statement in statements:
        label = statement_label(name, statement)
        actions = lower_actions(statement.get("Action", []))
        if statement.get("Effect") == "Allow":
            for action in actions:
                allowed.append(action)
                if action not in BOUNDARY_ACTIONS and action not in ENI_ACTIONS:
                    findings.append(label + ": boundary action not allowed " + action)
            continue
        if "NotAction" in statement:
            not_action_deny = frozenset(lower_actions(statement["NotAction"]))
        if "dsql:*" in actions:
            has_dsql_deny = True
        condition = statement.get("Condition", {})
        if isinstance(condition.get("StringNotEquals"), dict):
            if condition["StringNotEquals"].get("kms:EncryptionContext:app") == "CareLog":
                has_context_deny = True
        if isinstance(condition.get("ArnNotEquals"), dict):
            arns = as_list(condition["ArnNotEquals"].get("aws:PrincipalArn", []))
            for action in actions:
                bound_roles[action] = sorted(arns)

    expected_maximum = BOUNDARY_ACTIONS.union(ENI_ACTIONS)
    if frozenset(allowed) != expected_maximum:
        findings.append(name + ": the boundary maximum must be exactly the workload actions")
    if not_action_deny != expected_maximum:
        findings.append(name + ": the NotAction deny must equal the workload actions")
    if not has_dsql_deny:
        findings.append(name + ": dsql must be denied")
    if not has_context_deny:
        findings.append(name + ": KMS use without the app context must be denied")
    for action in BOUNDARY_ROLE_BINDINGS:
        expected_roles = []
        for role in BOUNDARY_ROLE_BINDINGS[action]:
            expected_roles.append(ROLE_PREFIX + role)
        if bound_roles.get(action) != sorted(expected_roles):
            findings.append(name + ": " + action + " must be bound to its roles")
    return findings


def check_trust_policy(name: str, statements: list) -> list:
    """Return the findings of a GitHub Actions OIDC trust policy."""
    findings = []
    environment = TRUST_RULES[name][0]
    branch = TRUST_RULES[name][1]
    expected_subject = (
        "repository_owner_id:${GitHubOwnerId}:repository_id:${GitHubRepositoryId}"
        + ":environment:"
        + environment
        + ":job_workflow_ref:"
        + GITHUB_WORKFLOW_REF
        + "@refs/heads/"
        + branch
    )
    if len(statements) != 1:
        findings.append(name + ": exactly one trust statement")
    for statement in statements:
        label = statement_label(name, statement)
        principal = statement.get("Principal")
        federated = ""
        if isinstance(principal, dict):
            federated = str(principal.get("Federated", ""))
            if len(principal) != 1:
                findings.append(label + ": only the GitHub OIDC provider is trusted")
        if federated != "arn:aws:iam::${AccountId}:oidc-provider/" + GITHUB_OIDC_PROVIDER:
            findings.append(label + ": only the GitHub OIDC provider is trusted")
        if lower_actions(statement.get("Action", [])) != ["sts:assumerolewithwebidentity"]:
            findings.append(label + ": Action must be sts:AssumeRoleWithWebIdentity")
        condition = statement.get("Condition")
        if not isinstance(condition, dict):
            findings.append(label + ": a Condition is required")
            continue
        for operator in condition:
            if operator != "StringEquals":
                findings.append(label + ": only StringEquals is allowed, not " + operator)
        equals = string_equals(statement)
        if equals.get(GITHUB_OIDC_PROVIDER + ":aud") != "sts.amazonaws.com":
            findings.append(label + ": the audience must be sts.amazonaws.com")
        if equals.get(GITHUB_OIDC_PROVIDER + ":sub") != expected_subject:
            findings.append(label + ": the subject must be " + expected_subject)
    return findings


def check_endpoint_policy(name: str, statements: list) -> list:
    """Return the findings of an interface endpoint policy."""
    findings = []
    rules = ENDPOINT_RULES[name]
    roles = []
    for role in rules["roles"]:
        roles.append(ROLE_PREFIX + role)
    for statement in statements:
        label = statement_label(name, statement)
        if statement.get("Effect") != "Allow":
            continue
        if statement.get("Principal") != "*":
            findings.append(label + ": an endpoint policy names roles in its condition")
        for action in lower_actions(statement.get("Action", [])):
            if action not in rules["actions"]:
                findings.append(label + ": action not allowed through the endpoint " + action)
        for resource in as_list(statement.get("Resource", [])):
            if resource not in rules["resources"]:
                findings.append(label + ": resource not allowed through the endpoint")
        condition = statement.get("Condition", {})
        if string_equals(statement).get("aws:PrincipalAccount") != "${AccountId}":
            findings.append(label + ": only principals of this account")
        arns = []
        if isinstance(condition.get("ArnEquals"), dict):
            arns = as_list(condition["ArnEquals"].get("aws:PrincipalArn", []))
        if len(arns) == 0:
            findings.append(label + ": the allowed roles must be named")
        for arn in arns:
            if arn not in roles:
                findings.append(label + ": role not allowed through the endpoint")
        if name == "endpoint-ses.json":
            if string_equals(statement).get("ses:FromAddress") != "no-reply@${WebDomain}":
                findings.append(label + ": email needs the fixed sender address")
    return findings


def check_admin_policy(name: str, statements: list) -> list:
    """Return the findings of a key administration identity policy."""
    findings = []
    allowed = ADMIN_RULES[name]
    has_crypto_deny = False
    for statement in statements:
        label = statement_label(name, statement)
        actions = lower_actions(statement.get("Action", []))
        if statement.get("Effect") == "Deny":
            covers = True
            for action in KEY_DENIED_CRYPTO:
                if action.lower() not in actions:
                    covers = False
            if covers and statement.get("Resource") == "*" and "Condition" not in statement:
                has_crypto_deny = True
            continue
        for action in actions:
            if action not in allowed:
                findings.append(label + ": administration action not allowed " + action)
            if action == "kms:createkey":
                tags = statement.get("Condition", {}).get("StringLike", {})
                if "aws:RequestTag/sujuvast:purpose" not in tags:
                    findings.append(label + ": new keys need the purpose tag")
    if name == "admin-breakglass-user.json":
        for statement in statements:
            if statement.get("Effect") != "Allow":
                continue
            for resource in as_list(statement.get("Resource", [])):
                if resource not in BREAKGLASS_USER_ROLES:
                    findings.append(statement_label(name, statement) + ": only the break-glass roles")
            if string_equals(statement) != {} or statement.get("Condition", {}).get("Bool") != {
                "aws:MultiFactorAuthPresent": "true"
            }:
                findings.append(statement_label(name, statement) + ": MFA is required")
        return findings
    if not has_crypto_deny:
        findings.append(name + ": administrators must be denied every crypto operation")
    return findings


def check_other_trust(name: str, statements: list) -> list:
    """Return the findings of the key administration and orchestrator trusts."""
    findings = []
    if len(statements) != 1:
        findings.append(name + ": exactly one trust statement")
        return findings
    statement = statements[0]
    label = statement_label(name, statement)
    principal = statement.get("Principal")
    condition = statement.get("Condition", {})
    if lower_actions(statement.get("Action", [])) != ["sts:assumerole"]:
        findings.append(label + ": Action must be sts:AssumeRole")
    if name == "trust-key-admin.json":
        if principal != {"AWS": "arn:aws:iam::${AccountId}:root"}:
            findings.append(label + ": the key admin trusts its own account only")
        arn = ""
        if isinstance(condition.get("ArnLike"), dict):
            arn = str(condition["ArnLike"].get("aws:PrincipalArn", ""))
        expected = (
            "arn:aws:iam::${AccountId}:role/aws-reserved/sso.amazonaws.com/${Region}/AWSReservedSSO_SujuvastKeyAdmin_*"
        )
        if arn != expected:
            findings.append(label + ": only the key admin permission set may assume the role")
    elif name == "trust-key-breakglass.json":
        if principal != {"AWS": "arn:aws:iam::${ManagementAccountId}:root"}:
            findings.append(label + ": only the management account")
        named = ""
        if isinstance(condition.get("ArnEquals"), dict):
            named = str(condition["ArnEquals"].get("aws:PrincipalArn", ""))
        if named != "arn:aws:iam::${ManagementAccountId}:user/sujuvast-breakglass":
            findings.append(label + ": only the sealed break-glass user")
        mfa = condition.get("Bool", {}).get("aws:MultiFactorAuthPresent")
        age = condition.get("NumericLessThan", {}).get("aws:MultiFactorAuthAge")
        if mfa != "true" or age is None or int(age) > 900:
            findings.append(label + ": break-glass needs a fresh MFA")
    elif name == "trust-scheduler-cleanup.json":
        if principal != {"Service": "scheduler.amazonaws.com"}:
            findings.append(label + ": only the scheduler may assume this role")
        if string_equals(statement).get("aws:SourceAccount") != "${AccountId}":
            findings.append(label + ": the source account is required")
        source = ""
        if isinstance(condition.get("ArnEquals"), dict):
            source = str(condition["ArnEquals"].get("aws:SourceArn", ""))
        if source != "arn:aws:scheduler:${Region}:${AccountId}:schedule/default/sujuvast-${Stage}-cleanup":
            findings.append(label + ": only the cleanup schedule")
    else:
        if principal != {"Service": "states.amazonaws.com"}:
            findings.append(label + ": only Step Functions may assume the orchestrator")
        if string_equals(statement).get("aws:SourceAccount") != "${AccountId}":
            findings.append(label + ": the source account is required")
        source = ""
        if isinstance(condition.get("ArnEquals"), dict):
            source = str(condition["ArnEquals"].get("aws:SourceArn", ""))
        expected = "arn:aws:states:${Region}:${AccountId}:stateMachine:sujuvast-${Stage}-key-rotation"
        if source != expected:
            findings.append(label + ": only the key rotation state machine")
    return findings


def check_orchestrator_policy(name: str, statements: list) -> list:
    """Return the findings of the key rotation orchestrator policy."""
    findings = []
    for statement in statements:
        label = statement_label(name, statement)
        if statement.get("Effect") != "Allow":
            continue
        if lower_actions(statement.get("Action", [])) != ["lambda:invokefunction"]:
            findings.append(label + ": the orchestrator may only invoke the rotation steps")
        for resource in as_list(statement.get("Resource", [])):
            if resource not in ROTATION_FUNCTIONS:
                findings.append(label + ": function not part of the key rotation")
    return findings


def check_scp(name: str, statements: list) -> list:
    """Return the findings of the service control policy."""
    findings = []
    sids = []
    for statement in statements:
        sids.append(statement.get("Sid"))
        if statement.get("Effect") != "Deny":
            findings.append(statement_label(name, statement) + ": an SCP of this design only denies")
        if "Principal" in statement:
            findings.append(statement_label(name, statement) + ": an SCP has no Principal")
    for sid in SCP_FILES[name]:
        if sid not in sids:
            findings.append(name + ": the statement " + sid + " is required")
    for sid in sids:
        if sid not in SCP_FILES[name]:
            findings.append(name + ": unexpected statement " + str(sid))
    return findings


def check_scheduler_policy(name: str, statements: list) -> list:
    """Return the findings of the scheduler execution role policy."""
    findings = []
    for statement in statements:
        label = statement_label(name, statement)
        if lower_actions(statement.get("Action", [])) != ["lambda:invokefunction"]:
            findings.append(label + ": the scheduler may only invoke the cleanup")
        if as_list(statement.get("Resource", [])) != [FUNCTION_PREFIX + "scheduled-cleanup"]:
            findings.append(label + ": the scheduler may only invoke the cleanup function")
    return findings


# SHA-256 of the canonical JSON of every reviewed policy draft. A policy
# change needs a reviewed change of its pin (F-1: exact, not heuristic).
POLICY_SHA256 = {
    "admin-breakglass-user.json": "1295cbb54afd0f3d2381b41ddffe5fc5dd6ee462efa2cf78c951ed887c74701d",
    "admin-key-admin.json": "0345b980a6ede654b584d26156339d3b683cf34862a5ca261fa5ea90d6243004",
    "admin-key-breakglass.json": "b48225ca8a7f2d90331caa93c4e8b4501a4d5900e2584d665c2f7cda973fe814",
    "boundary-workload.json": "81718b33e713e1a1797bfa166d7592fba2bb416dc730bb8d70f0c3432c9d1b66",
    "deploy-ci-nonprod.json": "4a4295010278438633f8dcb80f0a9d5f4bde25cd368b9eb6a6157a6e601ff395",
    "deploy-ci-production.json": "d30fc5da56d12a728661ad66f38b0a026f6fdb32faabf84ed3f80f47a47ed3cb",
    "endpoint-kms.json": "b9a7bedebb7d533648d1decdcc712d9f65ef15b440ea475d3d64ae72f63d169c",
    "endpoint-ses.json": "103e0f060fdead6b3ee9ef96c734aabf78724aef4a2bf7bc166bc0cb53885e7d",
    "keypolicy-authenticator-seed.json": "7d8db134674483c6ed6dca6be6e4d1f20c2748299107b717811c94d9fb2a262e",
    "keypolicy-business-field.json": "ddb54737a376f0486866e572f490c16730d683958399b2efeef65e2a34e4f9ac",
    "runtime-api-activation.json": "89da2e4ccd8f26e70d7a1994358d43272616a89421bd2912ad3960438866c2e7",
    "runtime-api-business.json": "973ab986fc3cd7d1fd51744d0299d82218e7fba9e68f99f0b4ee9ae44bca4768",
    "runtime-api-identity.json": "830ee6a991e12617e9cd46f481decc0cd28eb25ef1927cd0075ecafcb3c26a9b",
    "runtime-envelope-verifier-authenticator-seed.json": "de6fe149022237eeae142e832e071f8a4c5810b89aed768d4c1111f9922d732f",
    "runtime-envelope-verifier-business-field.json": "1ac0ca86c4ccae516140b467ef8f1296f938626893321dbb1f3eed807beaaf78",
    "runtime-key-maintenance.json": "82a24b7d3f13de692a5f47a4b994880b9cb5a207191437df889b6de9b67e8502",
    "runtime-migrator.json": "ece28101dc0153ea1ac68ab26ce668b60e237f2e57c1f96b3b1e0d91f5c15ad2",
    "runtime-scheduled-cleanup.json": "a86f614fb6b10b5cb262ca6ede7dc984d86b424cd8e90ec859f3506c9373b147",
    "scp-key-administration.json": "58a7d90ff2cdba6d255cf74e07bb69b2c93c16af0ce8a3aa91bf732d7d66c2e0",
    "scp-workload-baseline.json": "635b14c8ae33e39e4f3cf03a78a9df8adf38dbe0e59c708fc428357a7213287a",
    "service-key-rotation-orchestrator.json": "abe15e9eb9ee049b19cfa77d557155905406f67b28848145c54ac9ec1e3f9b46",
    "service-scheduler-cleanup.json": "ebea9fba8e4efe1e7364e8d5aecf7cbccd695893a6bc1b7bdea59ea63f661a02",
    "trust-github-deploy-demo.json": "2a3b3b3ff8beb5053782773f885ca6684370b009bdcfa5e9b22c750336e4fe41",
    "trust-github-deploy-nonprod.json": "a06495f2211718d4691b0f29edf8a1ed91ec75cb8a159fcddac79fb231dcacc3",
    "trust-github-deploy-production.json": "64fd0471c8b257a70fe674a8317bdf13cd3d73751f9c9a203ad489643ff41ff5",
    "trust-key-admin.json": "11aa2da2033dd9484cfc06fd8ce667f2019383bfece4ca82f3db4a4581378823",
    "trust-key-breakglass.json": "ef1e78515e8dbf7298bf64515ab482c11c24643b82c92e24578b153be6473a54",
    "trust-key-rotation-orchestrator.json": "641d1f83f07e31a72096daf571ee93ce129439db678e7bff5554802ce1e214a9",
    "trust-scheduler-cleanup.json": "a6f0e33fe58fdcfede4a60b8b33e1a763070dca4bb9fc76fdbd7d225ae31eeca",
}


def canonical_sha256(document: object) -> str:
    """Return the SHA-256 of a JSON document in canonical form."""
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def check_policies(iam_dir: Path) -> list:
    """Return the findings of every policy file in the IAM directory."""
    findings = []
    found = []
    for path in sorted(iam_dir.glob("*")):
        # Hidden entries (for example the placeholders of the local sandbox)
        # are not policy files and are never committed.
        if path.name.startswith("."):
            continue
        found.append(path.name)
        if not path.is_file():
            findings.append(path.name + ": not a policy file")
            continue
        document = None
        try:
            document = load_json(path)
        except ValueError as error:
            findings.append(path.name + ": invalid JSON (" + type(error).__name__ + ")")
            continue
        findings.extend(check_policy_document(path.name, document))
        if POLICY_SHA256.get(path.name) != canonical_sha256(document):
            findings.append(path.name + ": changed without updating the reviewed policy pin")
    for name in sorted(EXPECTED_POLICY_FILES):
        if name not in found:
            findings.append(name + ": the policy file is missing")
    return findings


def check_environments(config: object) -> list:
    """Return the findings of the environment configuration (DEPLOY-02)."""
    findings = []
    if not isinstance(config, dict):
        findings.append("environments: not an object")
        return findings
    if config.get("region") != REGION:
        findings.append("environments: the region must be " + REGION)
    environments = config.get("environments")
    if not isinstance(environments, dict):
        findings.append("environments: the environments object is missing")
        return findings

    for stage in EXPECTED_STAGES:
        if stage not in environments:
            findings.append("environments: missing stage " + stage)
    for stage in environments:
        if stage not in EXPECTED_STAGES:
            findings.append("environments: unexpected stage " + stage)
    if len(findings) > 0:
        return findings

    if config.get("accountPlaceholderPrefix") != ACCOUNT_PLACEHOLDER_PREFIX:
        findings.append("environments: the account placeholder prefix must not change")
    if config.get("rootDomain") != ROOT_DOMAIN:
        findings.append("environments: the root domain must be " + ROOT_DOMAIN)
    if config.get("certificateRegion") != "us-east-1":
        findings.append("environments: CloudFront certificates need us-east-1")
    prefix = ACCOUNT_PLACEHOLDER_PREFIX
    for stage in EXPECTED_DOMAINS:
        entry = environments[stage]
        if entry.get("api") is not EXPECTED_API[stage]:
            findings.append(stage + ": api must be exactly " + str(EXPECTED_API[stage]))
        if entry.get("monthlyBudgetUsd") != EXPECTED_BUDGET[stage]:
            findings.append(stage + ": the monthly budget is pinned to " + str(EXPECTED_BUDGET[stage]))
        if entry.get("aws") is not True:
            findings.append(stage + ": a cloud stage must have aws true")
        expected_domains = EXPECTED_DOMAINS[stage]
        if entry.get("webDomain") != expected_domains[0] or entry.get("apiDomain") != expected_domains[1]:
            findings.append(stage + ": the domains must be the reviewed ones")
    if environments["development"].get("account") != environments["test"].get("account"):
        findings.append("test: development and test share the nonprod account")
    accounts = {}
    domains = []
    for stage in EXPECTED_STAGES:
        entry = environments[stage]
        findings.extend(_check_environment_entry(stage, entry, prefix))
        if entry.get("aws") is True:
            accounts[stage] = entry.get("account")
        for key in ("webDomain", "apiDomain"):
            domain = entry.get(key)
            if domain is None:
                continue
            if domain in domains:
                findings.append(stage + ": domain used twice " + str(domain))
            domains.append(domain)

    production_account = accounts.get("production")
    for stage in accounts:
        if stage != "production" and accounts[stage] == production_account:
            findings.append(stage + ": must not share the production account")
    if accounts.get("demo") == accounts.get("development"):
        findings.append("demo: must not share the nonprod account")
    return findings


def _check_environment_entry(stage: str, entry: dict, prefix: str) -> list:
    """Return the findings of one environment."""
    findings = []
    if entry.get("aws") is not True:
        return findings

    # D1: no real account id may be configured yet (the app() gate relies on it).
    account = entry.get("account")
    if not isinstance(account, str) or not account.startswith(prefix):
        findings.append(stage + ": in D1 the account must be a placeholder")
    budget = entry.get("monthlyBudgetUsd")
    if not isinstance(budget, (int, float)) or budget <= 0:
        findings.append(stage + ": a positive monthly budget is required")
    if len(entry.get("deployFrom", [])) == 0:
        findings.append(stage + ": deployFrom must name the manual deploy path")
    for source in entry.get("deployFrom", []):
        if not str(source).startswith("workflow_dispatch:"):
            findings.append(stage + ": deploys only through workflow_dispatch")

    if entry.get("api") is True:
        findings.extend(_check_api_limits(stage, entry))
        findings.extend(_check_network(stage, entry))
        if sorted(entry.get("kmsKeys", [])) != ["authenticator-seed", "business-field"]:
            findings.append(stage + ": an API stage needs both keys")
        if entry.get("logRetentionDays") not in LOG_RETENTION_VALUES:
            findings.append(stage + ": log retention must be a CloudWatch value above 0")

    if stage == "production":
        if entry.get("runtimeMode") != "production":
            findings.append(stage + ": runtimeMode must be production")
        if entry.get("removal") != "retain" or entry.get("protect") is not True:
            findings.append(stage + ": production must be retained and protected")
        if entry.get("demoContent") is not False:
            findings.append(stage + ": production must not contain demo content")
        for source in entry.get("deployFrom", []):
            if not str(source).endswith("+manual-approval"):
                findings.append(stage + ": production deploys need manual approval")
        return findings

    if entry.get("syntheticDataOnly") is not True:
        findings.append(stage + ": only synthetic data is allowed outside production")
    if entry.get("runtimeMode") == "production":
        findings.append(stage + ": only production may use runtimeMode production")
    if entry.get("protect") is True or entry.get("removal") != "remove":
        findings.append(stage + ": non-production stages must be removable")
    if entry.get("demoContent") is True:
        if entry.get("api") is not False or entry.get("database") != "none":
            findings.append(stage + ": a demo must have no API and no database")
        if len(entry.get("kmsKeys", [])) != 0:
            findings.append(stage + ": a demo must have no keys")
    return findings


EXPECTED_API = {"development": True, "test": True, "demo": False, "production": True}
EXPECTED_BUDGET = {"development": 15, "test": 10, "demo": 2, "production": 30}
EXPECTED_NETWORK_STAGES = ("development", "test", "production")

REQUIRED_NETWORK = {
    "privateSubnetAzCount": 2,
    "internetGateway": False,
    "natGateway": False,
    "ipv6Egress": False,
    "interfaceEndpoints": ["kms", "email"],
    "dnsFirewall": "allowlist-only",
}
ENDPOINT_AZ_COUNTS = (1, 2)


def _check_network(stage: str, entry: dict) -> list:
    """Return the findings of the network of an API stage (PrivateLink only)."""
    findings = []
    network = entry.get("network")
    if not isinstance(network, dict):
        findings.append(stage + ": an API stage needs the network section")
        return findings
    for key in REQUIRED_NETWORK:
        if network.get(key) != REQUIRED_NETWORK[key]:
            findings.append(stage + ": network " + key + " must be " + str(REQUIRED_NETWORK[key]))
    if network.get("endpointAzCount") not in ENDPOINT_AZ_COUNTS:
        findings.append(stage + ": the endpoints use one or two availability zones")
    for key in network:
        if key not in REQUIRED_NETWORK and key != "endpointAzCount":
            findings.append(stage + ": unknown network setting " + key)
    return findings


def _check_api_limits(stage: str, entry: dict) -> list:
    """Return the findings of the usage limits of an API stage."""
    findings = []
    throttle = entry.get("apiThrottle")
    if not isinstance(throttle, dict):
        findings.append(stage + ": API throttling is required")
    else:
        rate = throttle.get("rateLimit")
        burst = throttle.get("burstLimit")
        if not isinstance(rate, int) or rate < 1 or rate > MAX_THROTTLE_RATE:
            findings.append(stage + ": the API rate limit is missing or too high")
        if not isinstance(burst, int) or burst < 1 or burst > MAX_THROTTLE_BURST:
            findings.append(stage + ": the API burst limit is missing or too high")
    concurrency = entry.get("functionConcurrency")
    if not isinstance(concurrency, dict):
        concurrency = {}
    for function in REQUIRED_FUNCTIONS:
        value = concurrency.get(function)
        if not isinstance(value, int) or value < 1 or value > MAX_FUNCTION_CONCURRENCY:
            findings.append(stage + ": reserved concurrency missing or too high for " + function)
    acu = entry.get("auroraMaxAcu")
    if not isinstance(acu, (int, float)) or acu <= 0 or acu > MAX_AURORA_ACU:
        findings.append(stage + ": the Aurora maximum capacity is missing or too high")
    return findings


def workflow_events(workflow: object) -> list:
    """Return the event names of a parsed GitHub Actions workflow."""
    events = []
    if not isinstance(workflow, dict):
        return events
    trigger = None
    if "on" in workflow:
        trigger = workflow["on"]
    elif True in workflow:
        # YAML 1.1 reads the key "on" as the boolean true.
        trigger = workflow[True]
    if isinstance(trigger, str):
        events.append(trigger)
    elif isinstance(trigger, list):
        for event in trigger:
            events.append(str(event))
    elif isinstance(trigger, dict):
        for event in trigger:
            events.append(str(event))
    return events


def run_tokens(command: str) -> list:
    """Split a shell command into lower-case words without a regex."""
    tokens = []
    current = ""
    for character in command.lower():
        if character in TOKEN_SEPARATORS:
            if len(current) > 0:
                tokens.append(current)
            current = ""
        else:
            current = current + character
    if len(current) > 0:
        tokens.append(current)
    return tokens


def check_run_command(label: str, command: str) -> list:
    """Return findings for a run command that calls a deployment tool."""
    findings = []
    for token in run_tokens(command):
        word = token
        slash = word.rfind("/")
        if slash >= 0:
            word = word[slash + 1 :]
        if word in FORBIDDEN_RUN_TOKENS:
            findings.append(label + ": deployment tool in a run step (" + word + ")")
        for prefix in FORBIDDEN_RUN_PREFIXES:
            if word.startswith(prefix):
                findings.append(label + ": deployment tool in a run step (" + word + ")")
    return findings


def _collect_permissions(workflow: dict) -> list:
    """Return the top-level and job-level permissions values."""
    values = []
    values.append(workflow.get("permissions"))
    jobs = workflow.get("jobs")
    if isinstance(jobs, dict):
        for job_name in jobs:
            job = jobs[job_name]
            if isinstance(job, dict) and "permissions" in job:
                values.append(job["permissions"])
    return values


def _walk_steps(workflow: dict) -> list:
    """Return every step mapping of every job."""
    steps = []
    jobs = workflow.get("jobs")
    if not isinstance(jobs, dict):
        return steps
    for job_name in jobs:
        job = jobs[job_name]
        if not isinstance(job, dict):
            continue
        job_steps = job.get("steps")
        if isinstance(job_steps, list):
            for step in job_steps:
                if isinstance(step, dict):
                    steps.append(step)
    return steps


def _is_pinned(uses: str) -> bool:
    """Tell whether a uses value ends with a full 40-character commit SHA."""
    if uses.startswith("./"):
        return True
    at = uses.rfind("@")
    if at < 0:
        return False
    ref = uses[at + 1 :]
    if len(ref) != 40:
        return False
    for character in ref:
        if character not in "0123456789abcdef":
            return False
    return True


def check_workflow(name: str, text: str) -> list:
    """Return the findings of one workflow file (DEPLOY-05)."""
    findings = []
    workflow = None
    try:
        workflow = yaml.safe_load(text)
    except yaml.YAMLError:
        findings.append(name + ": invalid YAML")
        return findings
    if not isinstance(workflow, dict):
        findings.append(name + ": the workflow is not a mapping")
        return findings

    dsql_live = name == DSQL_LIVE_WORKFLOW
    if dsql_live:
        findings.extend(check_dsql_live_workflow(name, workflow, text))

    events = workflow_events(workflow)
    if "pull_request_target" in events:
        findings.append(name + ": pull_request_target is not allowed")

    permissions_values = _collect_permissions(workflow)
    if workflow.get("permissions") is None:
        findings.append(name + ": top-level permissions are required")
    for value in permissions_values:
        if value == "write-all":
            findings.append(name + ": write-all permissions are not allowed")
        if isinstance(value, dict) and "id-token" in value and not dsql_live:
            findings.append(name + ": no workflow may request an OIDC token in D1")

    jobs = workflow.get("jobs")
    if isinstance(jobs, dict):
        for job_name in jobs:
            job = jobs[job_name]
            if isinstance(job, dict) and "environment" in job:
                findings.append(name + ": deployment environments are not allowed in D1")
            if isinstance(job, dict) and name in OWNED_WORKFLOWS:
                for key in ("container", "services"):
                    if key in job:
                        findings.append(name + ": job " + key + " images are not allowed in D1")
                runs_on = job.get("runs-on")
                if not isinstance(runs_on, str) or not runs_on.startswith("ubuntu-"):
                    findings.append(name + ": only GitHub-hosted ubuntu runners are allowed")
    if "workflow_run" in events:
        findings.append(name + ": workflow_run is not allowed")
    permissions = workflow.get("permissions")
    if name in OWNED_WORKFLOWS and permissions != {"contents": "read"}:
        findings.append(name + ": the owned workflow reads contents only")

    for credential in AWS_CREDENTIAL_NAMES:
        if dsql_live and credential in DSQL_LIVE_AWS_VARIABLES:
            continue
        if credential in text:
            findings.append(name + ": AWS credential variable " + credential)
    if "configure-aws-credentials" in text:
        findings.append(name + ": AWS credentials are not allowed in D1")

    if isinstance(jobs, dict):
        for job_name in jobs:
            job = jobs[job_name]
            if isinstance(job, dict) and "uses" in job:
                findings.append(name + ": reusable workflows are not allowed in D1")
            if isinstance(job, dict) and job.get("secrets") == "inherit":
                findings.append(name + ": secrets: inherit is not allowed")

    findings.extend(_check_secret_references(name, text))

    for step in _walk_steps(workflow):
        label = name + " step " + str(step.get("name", "<unnamed>"))
        if "run" in step and not dsql_live:
            # The run steps of the DSQL live workflow are checked per job.
            findings.extend(check_run_command(label, str(step["run"])))
        if "uses" in step:
            uses = str(step["uses"])
            if not _is_allowed_action(uses):
                findings.append(label + ": action not on the allowlist " + uses)
            if (name in OWNED_WORKFLOWS or dsql_live) and not _is_pinned(uses):
                findings.append(label + ": actions must be pinned to a commit SHA")
    return findings


def check_dsql_live_workflow(name: str, workflow: dict, text: str) -> list:
    """Return the findings of the exact structure of the DSQL live workflow."""
    findings = []
    trigger = None
    if "on" in workflow:
        trigger = workflow["on"]
    elif True in workflow:
        trigger = workflow[True]
    if trigger != DSQL_LIVE_TRIGGER:
        findings.append(name + ": the only trigger is a push to dsql-ci/run")
    if workflow.get("permissions") != {}:
        findings.append(name + ": top-level permissions must be empty")
    if workflow.get("concurrency") != DSQL_LIVE_CONCURRENCY:
        findings.append(name + ": one run at a time (concurrency dsql-dev-cluster)")
    for forbidden in DSQL_LIVE_FORBIDDEN_TEXTS:
        if forbidden in text:
            findings.append(name + ": " + forbidden + " is not allowed")
    jobs = workflow.get("jobs")
    if not isinstance(jobs, dict):
        findings.append(name + ": jobs are missing")
        return findings
    job_names = []
    for job_name in jobs:
        job_names.append(str(job_name))
    if sorted(job_names) != sorted(DSQL_LIVE_JOB_PERMISSIONS.keys()):
        findings.append(name + ": the jobs must be exactly gate, network and runtime")
        return findings
    for job_name in jobs:
        job = jobs[job_name]
        label = name + " job " + job_name
        if not isinstance(job, dict):
            findings.append(label + ": not a mapping")
            continue
        for key in job:
            if key not in DSQL_LIVE_ALLOWED_JOB_KEYS:
                findings.append(label + ": key not allowed " + str(key))
        if job.get("permissions") != DSQL_LIVE_JOB_PERMISSIONS[job_name]:
            findings.append(label + ": permissions differ from the approved ones")
        if job.get("if") != DSQL_LIVE_JOB_CONDITION:
            findings.append(label + ": the repository, branch and kill switch condition is required")
        runs_on = job.get("runs-on")
        if not isinstance(runs_on, str) or not runs_on.startswith("ubuntu-"):
            findings.append(label + ": only GitHub-hosted ubuntu runners are allowed")
        minutes = job.get("timeout-minutes")
        if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes < 1 or minutes > DSQL_LIVE_MAX_MINUTES:
            findings.append(label + ": timeout-minutes from 1 to 15 is required")
        steps = job.get("steps")
        if not isinstance(steps, list):
            findings.append(label + ": steps are missing")
            continue
        for step in steps:
            if not isinstance(step, dict) or "run" not in step:
                continue
            step_label = label + " step " + str(step.get("name", "<unnamed>"))
            command = str(step["run"])
            for call in DSQL_LIVE_AWS_CALLS[job_name]:
                command = command.replace(call, "dsql_live_approved_call")
            findings.extend(check_run_command(step_label, command))
    return findings


def _is_allowed_action(uses: str) -> bool:
    """Tell whether a step action is on the allowlist."""
    at = uses.find("@")
    name = uses
    if at >= 0:
        name = uses[:at]
    return name in ALLOWED_ACTIONS


def _check_secret_references(name: str, text: str) -> list:
    """Return findings for secrets other than GITHUB_TOKEN."""
    findings = []
    stripped = text.replace(" ", "")
    if "secrets[" in stripped or "toJSON(secrets" in stripped or "toJson(secrets" in stripped:
        findings.append(name + ": indirect secret access is not allowed")
    if "secrets:" in stripped.replace("secrets:inherit", "") and "secrets." not in stripped:
        findings.append(name + ": passing secrets is not allowed in D1")
    start = text.find("secrets.")
    while start >= 0:
        end = start + len("secrets.")
        while end < len(text) and (text[end].isalnum() or text[end] == "_"):
            end = end + 1
        secret = text[start + len("secrets.") : end]
        if secret != "GITHUB_TOKEN":
            findings.append(name + ": secret " + secret + " is not allowed in D1")
        start = text.find("secrets.", end)
    return findings


def check_action_file(name: str, text: str) -> list:
    """Return the findings of a local composite action."""
    findings = []
    action = None
    try:
        action = yaml.safe_load(text)
    except yaml.YAMLError:
        findings.append(name + ": invalid YAML")
        return findings
    runs = {}
    if isinstance(action, dict) and isinstance(action.get("runs"), dict):
        runs = action["runs"]
    steps = runs.get("steps", [])
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict) and "run" in step:
                findings.extend(check_run_command(name, str(step["run"])))
    for credential in AWS_CREDENTIAL_NAMES:
        if credential in text:
            findings.append(name + ": AWS credential variable " + credential)
    return findings


def workflow_files() -> list:
    """Return every workflow file."""
    paths = []
    for pattern in ("*.yml", "*.yaml"):
        for path in sorted(WORKFLOWS_DIR.glob(pattern)):
            paths.append(path)
    return paths


def check_workflows() -> list:
    """Return the findings of every workflow and local action file."""
    findings = []
    for path in workflow_files():
        findings.extend(check_workflow(path.name, path.read_text(encoding="utf-8")))
    if ACTIONS_DIR.is_dir():
        for path in sorted(ACTIONS_DIR.rglob("action.y*ml")):
            findings.extend(check_action_file(str(path.name), path.read_text(encoding="utf-8")))
    return findings


def unpinned_shared_actions() -> list:
    """Return notes about unpinned actions in workflows that D does not own."""
    notes = []
    for path in workflow_files():
        if path.name in OWNED_WORKFLOWS:
            continue
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(workflow, dict):
            continue
        for step in _walk_steps(workflow):
            if "uses" in step and not _is_pinned(str(step["uses"])):
                notes.append(path.name + ": unpinned action " + str(step["uses"]))
    return notes


def find_secret_markers(name: str, text: str) -> list:
    """Return findings for texts that look like credentials."""
    findings = []
    for marker in SECRET_MARKERS:
        if marker in text:
            findings.append(name + ": contains a credential marker")
    for prefix in ACCESS_KEY_PREFIXES:
        start = text.find(prefix)
        while start >= 0:
            candidate = text[start : start + ACCESS_KEY_LENGTH]
            if _looks_like_access_key(candidate):
                findings.append(name + ": contains an AWS access key id")
            start = text.find(prefix, start + 1)
    for word in _secret_words(text):
        if _looks_like_secret_key(word):
            findings.append(name + ": contains a value shaped like an AWS secret key")
    return findings


def _secret_words(text: str) -> list:
    """Split a text into runs of secret key characters."""
    words = []
    current = ""
    for character in text:
        if character in SECRET_KEY_CHARACTERS:
            current = current + character
        else:
            if len(current) > 0:
                words.append(current)
            current = ""
    if len(current) > 0:
        words.append(current)
    return words


def _looks_like_secret_key(word: str) -> bool:
    """Tell whether a word is 40 mixed-case characters with a digit."""
    if len(word) != SECRET_KEY_LENGTH:
        return False
    has_upper = False
    has_lower = False
    has_digit = False
    for character in word:
        if "A" <= character <= "Z":
            has_upper = True
        elif "a" <= character <= "z":
            has_lower = True
        elif "0" <= character <= "9":
            has_digit = True
    return has_upper and has_lower and has_digit


def _looks_like_access_key(candidate: str) -> bool:
    """Tell whether a text is 20 upper-case letters and digits."""
    if len(candidate) != ACCESS_KEY_LENGTH:
        return False
    for character in candidate:
        is_upper = "A" <= character <= "Z"
        is_digit = "0" <= character <= "9"
        if not is_upper and not is_digit:
            return False
    return True


def check_secrets(paths: list) -> list:
    """Return the findings of the credential scan."""
    findings = []
    for path in paths:
        text = path.read_text(encoding="utf-8")
        findings.extend(find_secret_markers(str(path.name), text))
    return findings


def strip_comments(source: str) -> str:
    """Remove // and /* */ comments of TypeScript, keeping string literals."""
    result = ""
    index = 0
    quote = ""
    length = len(source)
    while index < length:
        character = source[index]
        following = ""
        if index + 1 < length:
            following = source[index + 1]
        if quote != "":
            result = result + character
            if character == "\\" and index + 1 < length:
                result = result + following
                index = index + 2
                continue
            if character == quote:
                quote = ""
            index = index + 1
            continue
        if character in "'\"`":
            quote = character
            result = result + character
            index = index + 1
            continue
        if character == "/" and following == "/":
            end = source.find("\n", index)
            if end < 0:
                end = length
            index = end
            continue
        if character == "/" and following == "*":
            end = source.find("*/", index + 2)
            if end < 0:
                end = length - 2
            index = end + 2
            continue
        result = result + character
        index = index + 1
    return result


def normalize(source: str) -> str:
    """Collapse every run of white space into one space."""
    words = source.split()
    return " ".join(words)


EXPECTED_STAGE_LIST = "const DEPLOY_ALLOWED_STAGES: readonly string[] = [];"
EXPECTED_GATE_FUNCTION = normalize(
    """export function assertDeployAllowed(stage: string): void {
  if (!DEPLOY_ALLOWED_STAGES.includes(stage)) {
    throw new Error('SST commands are disabled in phase ' + DEPLOY_PHASE + ' for this stage.');
  }
}"""
)
EXPECTED_APP_START = normalize(
    """app(input) {
    const stages = require('./src/stages') as typeof import('./src/stages');
    stages.assertDeployAllowed(input?.stage ?? '');"""
)
EXPECTED_RUN_START = normalize(
    """async run() {
    const stages = await import('./src/stages');
    stages.assertDeployAllowed($app.stage);"""
)


def check_deploy_gate(stages_text: str, config_text: str) -> list:
    """Return findings unless the D1 deploy gate is closed (DEPLOY-05)."""
    findings = []
    stages = normalize(strip_comments(stages_text))
    config = normalize(strip_comments(config_text))
    if stages.count("DEPLOY_ALLOWED_STAGES") != 2:
        findings.append("stages.ts: DEPLOY_ALLOWED_STAGES must be declared once and read once")
    if EXPECTED_STAGE_LIST not in stages:
        findings.append("stages.ts: DEPLOY_ALLOWED_STAGES must be empty in D1")
    if EXPECTED_GATE_FUNCTION not in stages:
        findings.append("stages.ts: assertDeployAllowed must keep its reviewed body")
    if stages.count("function assertDeployAllowed") != 1:
        findings.append("stages.ts: assertDeployAllowed must be defined once")
    if config.count("app(input) {") != 1 or EXPECTED_APP_START not in config:
        findings.append("sst.config.ts: app() must start with the gate")
    if config.count("async run() {") != 1 or EXPECTED_RUN_START not in config:
        findings.append("sst.config.ts: run() must start with the gate")
    if "assertDeployAllowed =" in config or "assertDeployAllowed=" in config:
        findings.append("sst.config.ts: the gate must not be replaced")
    return findings


# SHA-256 of the reviewed gate files (N-07). A change of either file needs a
# reviewed change of this pin in the same pull request (CODEOWNERS for infra/).
GATE_FILE_SHA256 = {
    "src/stages.ts": "a0928ad7fc6fe90b53754c5d02bfe7cbabb4f1560b683fbef2ebc171c8f2fb65",
    "sst.config.ts": "a75b06b70f96f415e39d78e10ff49fc6e5dc05c7fb4e3f0c3bf6931379ed24e9",
}
# Constructs that could override the gate at run time.
FORBIDDEN_TS_TOKENS = (
    "prototype",
    "eval(",
    "Function(",
    "globalThis",
    "Reflect.",
    "Object.defineProperty",
    "__proto__",
)


def file_sha256(path: Path) -> str:
    """Return the SHA-256 of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_gate_pins() -> list:
    """Return findings unless the gate files are the reviewed ones."""
    findings = []
    for relative in GATE_FILE_SHA256:
        path = INFRA_DIR / relative
        if not path.is_file():
            findings.append(relative + ": the gate file is missing")
            continue
        if file_sha256(path) != GATE_FILE_SHA256[relative]:
            findings.append(relative + ": changed without updating the reviewed gate pin")
    for path in sorted((INFRA_DIR / "src").glob("stages.*")):
        if path.name != "stages.ts":
            findings.append(path.name + ": a second stages module could shadow the gate")
    return findings


def check_typescript_tokens() -> list:
    """Return findings for constructs that could override the gate."""
    findings = []
    paths = [SST_CONFIG_FILE]
    for path in sorted((INFRA_DIR / "src").glob("*.ts")):
        paths.append(path)
    for path in paths:
        source = strip_comments(path.read_text(encoding="utf-8"))
        for token in FORBIDDEN_TS_TOKENS:
            if token in source:
                findings.append(path.name + ": forbidden construct " + token)
    return findings


CONFIDENTIAL_DOCUMENTS = ("threat-model.md", "handover-agent-a.md", "handover-agent-b.md")


def check_confidential_ignore() -> list:
    """Return findings unless confidential documents are ignored by git."""
    findings = []
    ignore_file = INFRA_DIR / ".gitignore"
    text = ""
    if ignore_file.is_file():
        text = ignore_file.read_text(encoding="utf-8")
    lines = []
    for line in text.splitlines():
        lines.append(line.strip())
    for document in CONFIDENTIAL_DOCUMENTS:
        if "design/" + document not in lines:
            findings.append("infra/.gitignore must ignore design/" + document)
    return findings


def check_single_sst_config() -> list:
    """Return findings for SST configuration files outside infra/sst.config.ts."""
    findings = []
    for path in sorted(REPOSITORY_DIR.rglob("sst.config.*")):
        if "node_modules" in path.parts or ".git" in path.parts:
            continue
        if path != SST_CONFIG_FILE:
            findings.append(str(path.relative_to(REPOSITORY_DIR)) + ": a second SST configuration")
    return findings


def infra_text_files() -> list:
    """Return the text files of the infrastructure directory and workflows."""
    paths = []
    suffixes = (".ts", ".json", ".py", ".md", ".yml", ".yaml")
    for path in sorted(INFRA_DIR.rglob("*")):
        if not path.is_file():
            continue
        if "node_modules" in path.parts or ".sst" in path.parts:
            continue
        # The checker holds the markers it looks for. Its self-tests cover it.
        if path.parent == CHECKS_DIR:
            continue
        if path.suffix in suffixes:
            paths.append(path)
    for path in workflow_files():
        paths.append(path)
    return paths


def run_all() -> list:
    """Run every check and return all findings."""
    findings = []
    findings.extend(check_policies(IAM_DIR))
    findings.extend(check_environments(load_json(ENVIRONMENTS_FILE)))
    findings.extend(check_workflows())
    findings.extend(check_secrets(infra_text_files()))
    findings.extend(
        check_deploy_gate(
            STAGES_FILE.read_text(encoding="utf-8"),
            SST_CONFIG_FILE.read_text(encoding="utf-8"),
        )
    )
    findings.extend(check_single_sst_config())
    findings.extend(check_gate_pins())
    findings.extend(check_confidential_ignore())
    findings.extend(check_typescript_tokens())
    return findings


def main() -> int:
    for note in unpinned_shared_actions():
        print("INFO " + note)
    findings = run_all()
    for finding in findings:
        print("FAIL " + finding)
    if len(findings) > 0:
        return 1
    print("OK: all infrastructure checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
