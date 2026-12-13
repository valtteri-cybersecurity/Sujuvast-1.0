"""Self-tests of the infrastructure checks.

Run: python3 -I infra/checks/infra_checks_selftest.py

The name does not match the pytest patterns on purpose: the shared pytest job
does not install PyYAML, so these tests run only in the cloud checks workflow.
Each negative test changes one real draft in memory and expects a finding.
"""

import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import infra_checks  # noqa: E402

ROLE = infra_checks.ROLE_PREFIX
FUNCTION = infra_checks.FUNCTION_PREFIX

SAFE_WORKFLOW = """
name: Cloud checks
on:
  pull_request:
    paths: ["infra/**"]
permissions:
  contents: read
jobs:
  checks:
    runs-on: ubuntu-24.04
    steps:
      - name: Checks
        run: python3 -I infra/checks/infra_checks.py
"""


def policy(name: str) -> dict:
    """Return a fresh copy of a real policy draft."""
    return infra_checks.load_json(infra_checks.IAM_DIR / name)


def statement(document: dict, sid: str) -> dict:
    """Return the statement with the given Sid."""
    for item in document["Statement"]:
        if item.get("Sid") == sid:
            return item
    raise KeyError(sid)


def findings_of(name: str, document: dict) -> list:
    return infra_checks.check_policy_document(name, document)


class RepositoryFilesTest(unittest.TestCase):
    def test_current_files_pass_every_check(self):
        self.assertEqual(infra_checks.run_all(), [])


class RuntimePolicyTest(unittest.TestCase):
    def test_business_policy_passes(self):
        self.assertEqual(findings_of("runtime-api-business.json", policy("runtime-api-business.json")), [])

    def test_wildcard_action_is_refused(self):
        document = policy("runtime-api-business.json")
        statement(document, "BusinessFieldKey")["Action"] = "kms:*"
        self.assertNotEqual(findings_of("runtime-api-business.json", document), [])

    def test_resource_star_is_refused(self):
        document = policy("runtime-api-business.json")
        statement(document, "DatabaseAccounts")["Resource"] = "*"
        self.assertNotEqual(findings_of("runtime-api-business.json", document), [])

    def test_runtime_may_not_manage_iam(self):
        document = policy("runtime-api-business.json")
        statement(document, "DatabaseAccounts")["Action"] = ["iam:PassRole"]
        self.assertNotEqual(findings_of("runtime-api-business.json", document), [])

    def test_mixed_case_actions_are_caught(self):
        document = policy("runtime-api-business.json")
        item = statement(document, "BusinessFieldKey")
        item["Action"] = ["KMS:Decrypt"]
        item["Resource"] = "${SeedKeyArn}"
        document["Statement"].append({"Sid": "Extra", "Effect": "Allow", "Action": "Iam:PassRole",
                                      "Resource": ROLE + "x"})
        findings = findings_of("runtime-api-business.json", document)
        self.assertTrue(any_contains(findings, "one allowed key"))
        self.assertTrue(any_contains(findings, "iam:passrole"))

    def test_business_runtime_may_not_use_the_seed_key(self):
        document = policy("runtime-api-business.json")
        statement(document, "BusinessFieldKey")["Resource"] = "${SeedKeyArn}"
        self.assertNotEqual(findings_of("runtime-api-business.json", document), [])

    def test_verifier_may_only_decrypt(self):
        document = policy("runtime-envelope-verifier-business-field.json")
        statement(document, "UnwrapOnly")["Action"] = ["kms:Decrypt", "kms:GenerateDataKey"]
        findings = findings_of("runtime-envelope-verifier-business-field.json", document)
        self.assertTrue(any_contains(findings, "kms:generatedatakey"))

    def test_verifier_runs_in_the_vpc(self):
        name = "runtime-envelope-verifier-business-field.json"
        document = policy(name)
        kept = []
        for item in document["Statement"]:
            if item["Sid"] not in ("VpcNetworkInterfaces", "NoEniFromFunctionCode"):
                kept.append(item)
        document["Statement"] = kept
        findings = findings_of(name, document)
        self.assertTrue(any_contains(findings, "network interface rights"))

    def test_kms_use_needs_the_stage_vpc(self):
        document = policy("runtime-api-business.json")
        del statement(document, "BusinessFieldKey")["Condition"]["StringEquals"]["aws:SourceVpc"]
        findings = findings_of("runtime-api-business.json", document)
        self.assertTrue(any_contains(findings, "from the stage VPC"))

    def test_email_needs_the_stage_vpc(self):
        document = policy("runtime-api-identity.json")
        statement(document, "AccountEmailOnly")["Condition"]["StringEquals"]["aws:SourceVpc"] = "vpc-other"
        findings = findings_of("runtime-api-identity.json", document)
        self.assertTrue(any_contains(findings, "from the stage VPC"))

    def test_email_covers_identity_and_configuration_set_only(self):
        document = policy("runtime-api-identity.json")
        statement(document, "AccountEmailOnly")["Resource"] = ["${SesIdentityArn}"]
        self.assertNotEqual(findings_of("runtime-api-identity.json", document), [])

    def test_kms_use_needs_the_encryption_context(self):
        document = policy("runtime-api-business.json")
        del statement(document, "BusinessFieldKey")["Condition"]
        self.assertNotEqual(findings_of("runtime-api-business.json", document), [])

    def test_kms_use_needs_the_purpose(self):
        document = policy("runtime-api-business.json")
        del statement(document, "BusinessFieldKey")["Condition"]["StringEquals"]["kms:EncryptionContext:purpose"]
        self.assertNotEqual(findings_of("runtime-api-business.json", document), [])

    def test_runtime_may_not_connect_as_migrator(self):
        document = policy("runtime-api-business.json")
        statement(document, "DatabaseAccounts")["Resource"] = [infra_checks.DATABASE_PREFIX + "carelog_migrator"]
        self.assertEqual(
            findings_of("runtime-api-business.json", document),
            ["runtime-api-business.json DatabaseAccounts: database account not allowed"],
        )

    def test_database_account_in_any_account_is_refused(self):
        document = policy("runtime-api-business.json")
        statement(document, "DatabaseAccounts")["Resource"] = ["arn:aws:rds-db:*:*:dbuser:*/carelog_app"]
        self.assertNotEqual(findings_of("runtime-api-business.json", document), [])

    def test_unknown_policy_file_is_refused(self):
        self.assertNotEqual(findings_of("runtime-new.json", policy("runtime-api-business.json")), [])
        self.assertNotEqual(findings_of("extra.json", policy("runtime-api-business.json")), [])

    def test_unlisted_runtime_action_is_refused(self):
        document = policy("runtime-api-business.json")
        document["Statement"].append({"Sid": "Ssm", "Effect": "Allow", "Action": "ssm:GetParameter",
                                      "Resource": "arn:aws:ssm:${Region}:${AccountId}:parameter/x"})
        self.assertNotEqual(findings_of("runtime-api-business.json", document), [])

    def test_key_maintenance_may_not_invoke_functions(self):
        document = policy("runtime-key-maintenance.json")
        document["Statement"].append({"Sid": "Invoke", "Effect": "Allow", "Action": "lambda:InvokeFunction",
                                      "Resource": FUNCTION + "envelope-verifier-business-field"})
        self.assertNotEqual(findings_of("runtime-key-maintenance.json", document), [])

    def test_reencrypt_across_keys_is_refused(self):
        document = policy("runtime-key-maintenance.json")
        item = statement(document, "RewrapBusinessFieldOnSameKey")
        del item["Condition"]["Bool"]
        self.assertNotEqual(findings_of("runtime-key-maintenance.json", document), [])

    def test_reencrypt_without_purpose_is_refused(self):
        document = policy("runtime-key-maintenance.json")
        item = statement(document, "RewrapBusinessFieldOnSameKey")
        item["Resource"] = ["${BusinessKeyArn}", "${SeedKeyArn}"]
        self.assertNotEqual(findings_of("runtime-key-maintenance.json", document), [])

    def test_narrow_function_code_eni_deny_is_refused(self):
        document = policy("runtime-api-business.json")
        statement(document, "NoEniFromFunctionCode")["Condition"] = {
            "ArnEquals": {"lambda:SourceFunctionArn": FUNCTION + "api-business"}}
        self.assertNotEqual(findings_of("runtime-api-business.json", document), [])

    def test_function_code_eni_deny_is_required(self):
        document = policy("runtime-api-business.json")
        kept = []
        for item in document["Statement"]:
            if item["Sid"] != "NoEniFromFunctionCode":
                kept.append(item)
        document["Statement"] = kept
        self.assertNotEqual(findings_of("runtime-api-business.json", document), [])

    def test_duplicate_json_keys_are_refused(self):
        with self.assertRaises(infra_checks.DuplicateKeyError):
            json.loads('{"Effect": "Deny", "Effect": "Allow"}',
                       object_pairs_hook=infra_checks._reject_duplicates)


class KeyPolicyTest(unittest.TestCase):
    name = "keypolicy-business-field.json"

    def test_key_policy_passes(self):
        self.assertEqual(findings_of(self.name, policy(self.name)), [])

    def test_root_principal_is_refused(self):
        document = policy(self.name)
        document["Statement"].append({"Sid": "Root", "Effect": "Allow",
                                      "Principal": {"AWS": "arn:aws:iam::${AccountId}:root"},
                                      "Action": "kms:*", "Resource": "*"})
        self.assertNotEqual(findings_of(self.name, document), [])

    def test_key_admin_may_not_decrypt(self):
        document = policy(self.name)
        statement(document, "KeyAdministrationWithoutUse")["Action"].append("kms:Decrypt")
        self.assertNotEqual(findings_of(self.name, document), [])

    def test_other_workload_is_refused(self):
        document = policy(self.name)
        statement(document, "UseApiBusiness")["Principal"]["AWS"] = ROLE + "api-identity"
        self.assertNotEqual(findings_of(self.name, document), [])

    def test_reencrypt_to_another_key_is_refused(self):
        document = policy(self.name)
        del statement(document, "UseKeyMaintenance")["Condition"]["Bool"]
        self.assertNotEqual(findings_of(self.name, document), [])
        document = policy(self.name)
        kept = []
        for item in document["Statement"]:
            if item["Sid"] != "NoReEncryptToAnotherKey":
                kept.append(item)
        document["Statement"] = kept
        self.assertNotEqual(findings_of(self.name, document), [])

    def test_extra_principal_type_is_refused(self):
        document = policy(self.name)
        statement(document, "UseApiBusiness")["Principal"]["Service"] = "lambda.amazonaws.com"
        self.assertNotEqual(findings_of(self.name, document), [])

    def test_extra_admin_action_is_refused(self):
        document = policy(self.name)
        statement(document, "KeyAdministrationWithoutUse")["Action"].append("kms:DisableKeyRotation")
        self.assertNotEqual(findings_of(self.name, document), [])

    def test_neutralised_crypto_deny_is_refused(self):
        document = policy(self.name)
        statement(document, "NoCryptoForAnyoneElse")["Condition"]["Bool"] = {"aws:SecureTransport": "maybe"}
        self.assertNotEqual(findings_of(self.name, document), [])

    def test_deny_for_everyone_else_is_required(self):
        document = policy(self.name)
        item = statement(document, "NoCryptoForAnyoneElse")
        item["Condition"]["ArnNotEquals"]["aws:PrincipalArn"].append(ROLE + "migrator")
        self.assertNotEqual(findings_of(self.name, document), [])


class PrivateLinkTest(unittest.TestCase):
    def test_endpoint_policies_pass(self):
        for name in ("endpoint-kms.json", "endpoint-ses.json"):
            self.assertEqual(findings_of(name, policy(name)), [], name)

    def test_endpoint_refuses_foreign_role(self):
        document = policy("endpoint-kms.json")
        document["Statement"][0]["Condition"]["ArnEquals"]["aws:PrincipalArn"].append(ROLE + "migrator")
        self.assertNotEqual(findings_of("endpoint-kms.json", document), [])

    def test_endpoint_refuses_other_account(self):
        document = policy("endpoint-ses.json")
        del document["Statement"][0]["Condition"]["StringEquals"]["aws:PrincipalAccount"]
        self.assertNotEqual(findings_of("endpoint-ses.json", document), [])

    def test_endpoint_refuses_other_key_or_action(self):
        document = policy("endpoint-kms.json")
        document["Statement"][0]["Resource"].append("*")
        document["Statement"][0]["Action"].append("kms:Encrypt")
        findings = findings_of("endpoint-kms.json", document)
        self.assertTrue(any_contains(findings, "kms:encrypt"))
        self.assertTrue(any_contains(findings, "resource not allowed"))

    def test_key_policy_requires_the_stage_vpc(self):
        name = "keypolicy-authenticator-seed.json"
        document = policy(name)
        kept = []
        for item in document["Statement"]:
            if item["Sid"] != "CryptoOnlyFromTheStageVpc":
                kept.append(item)
        document["Statement"] = kept
        self.assertNotEqual(findings_of(name, document), [])


class ReviewRound3Test(unittest.TestCase):
    """P-01 .. P-13 of the D1-R2 review."""

    def test_ci_may_not_run_functions_outside_the_vpc(self):
        for name in ("deploy-ci-nonprod.json", "deploy-ci-production.json"):
            for sid in ("FunctionsOnlyInTheStageVpc", "FunctionsNeverWithoutVpc",
                        "FunctionsOnlyInPrivateSubnets", "FunctionsOnlyWithTheLambdaSecurityGroup"):
                document = policy(name)
                kept = []
                for item in document["Statement"]:
                    if item["Sid"] != sid:
                        kept.append(item)
                document["Statement"] = kept
                self.assertNotEqual(findings_of(name, document), [], name + sid)

    def test_neutralised_vpc_deny_is_refused(self):
        document = policy("deploy-ci-nonprod.json")
        statement(document, "FunctionsNeverWithoutVpc")["Condition"] = {"Null": {"lambda:VpcIds": "false"}}
        self.assertNotEqual(findings_of("deploy-ci-nonprod.json", document), [])

    def test_scp_denies_internet_paths_and_functions_outside_the_vpc(self):
        document = policy("scp-workload-baseline.json")
        sids = []
        for item in document["Statement"]:
            sids.append(item["Sid"])
        self.assertIn("NoInternetPaths", sids)
        self.assertIn("NoLambdaOutsideVpc", sids)
        kept = []
        for item in document["Statement"]:
            if item["Sid"] != "NoInternetPaths":
                kept.append(item)
        document["Statement"] = kept
        self.assertNotEqual(findings_of("scp-workload-baseline.json", document), [])

    def test_scp_has_no_unexpected_statement(self):
        document = policy("scp-key-administration.json")
        document["Statement"].append({"Sid": "Extra", "Effect": "Deny", "Action": ["iam:*"], "Resource": "*"})
        self.assertNotEqual(findings_of("scp-key-administration.json", document), [])

    def test_key_admin_needs_both_tags(self):
        document = policy("admin-key-admin.json")
        self.assertIn("aws:RequestTag/sujuvast:stage",
                      statement(document, "CreateTaggedApplicationKeys")["Condition"]["Null"])
        statement(document, "CreateTaggedApplicationKeys")["Condition"].pop("StringLike")
        self.assertNotEqual(findings_of("admin-key-admin.json", document), [])

    def test_breakglass_trust_names_the_user_in_a_condition(self):
        document = policy("trust-key-breakglass.json")
        del document["Statement"][0]["Condition"]["ArnEquals"]
        self.assertNotEqual(findings_of("trust-key-breakglass.json", document), [])

    def test_breakglass_user_may_only_assume_breakglass_roles(self):
        document = policy("admin-breakglass-user.json")
        statement(document, "AssumeBreakGlassRolesOnly")["Resource"].append("arn:aws:iam::*:role/*")
        self.assertNotEqual(findings_of("admin-breakglass-user.json", document), [])

    def test_scheduler_may_only_invoke_cleanup(self):
        document = policy("service-scheduler-cleanup.json")
        document["Statement"][0]["Resource"] = FUNCTION + "migrator"
        self.assertNotEqual(findings_of("service-scheduler-cleanup.json", document), [])

    def test_indirect_secret_access_is_refused(self):
        for expression in ("${{ secrets['KEY'] }}", "${{ toJSON(secrets) }}"):
            text = SAFE_WORKFLOW.replace("python3 -I infra/checks/infra_checks.py", "echo " + expression)
            self.assertNotEqual(infra_checks.check_workflow("x.yml", text), [], expression)

    def test_owned_workflow_container_and_runner_are_refused(self):
        text = SAFE_WORKFLOW.replace("runs-on: ubuntu-24.04", "runs-on: self-hosted")
        self.assertNotEqual(infra_checks.check_workflow("cloud-checks.yml", text), [])
        text = SAFE_WORKFLOW.replace("runs-on: ubuntu-24.04",
                                     "runs-on: ubuntu-24.04\n    container: ghcr.io/x/y:latest")
        self.assertNotEqual(infra_checks.check_workflow("cloud-checks.yml", text), [])
        text = SAFE_WORKFLOW.replace("contents: read", "contents: write")
        self.assertNotEqual(infra_checks.check_workflow("cloud-checks.yml", text), [])

    def test_shared_workflow_services_are_not_flagged(self):
        text = SAFE_WORKFLOW.replace("runs-on: ubuntu-24.04",
                                     "runs-on: ubuntu-24.04\n    services:\n      postgres:\n        image: postgres:16")
        self.assertEqual(infra_checks.check_workflow("ci.yml", text), [])

    def test_api_flag_must_be_a_real_boolean(self):
        config = infra_checks.load_json(infra_checks.ENVIRONMENTS_FILE)
        config["environments"]["production"]["api"] = "yes"
        self.assertNotEqual(infra_checks.check_environments(config), [])
        config = infra_checks.load_json(infra_checks.ENVIRONMENTS_FILE)
        config["environments"]["production"]["api"] = False
        config["environments"]["production"]["network"] = None
        self.assertNotEqual(infra_checks.check_environments(config), [])

    def test_budgets_are_pinned(self):
        config = infra_checks.load_json(infra_checks.ENVIRONMENTS_FILE)
        config["environments"]["development"]["monthlyBudgetUsd"] = 20
        self.assertNotEqual(infra_checks.check_environments(config), [])
        config = infra_checks.load_json(infra_checks.ENVIRONMENTS_FILE)
        self.assertEqual(config["environments"]["development"]["monthlyBudgetUsd"], 15)
        self.assertEqual(config["environments"]["production"]["monthlyBudgetUsd"], 30)

    def test_confidential_documents_are_ignored(self):
        self.assertEqual(infra_checks.check_confidential_ignore(), [])
        for name in infra_checks.CONFIDENTIAL_DOCUMENTS:
            self.assertIn("design/" + name, (infra_checks.INFRA_DIR / ".gitignore").read_text())


class KeyAdministrationTest(unittest.TestCase):
    def test_administration_files_pass(self):
        for name in ("admin-key-admin.json", "admin-key-breakglass.json", "admin-breakglass-user.json",
                     "trust-key-admin.json", "trust-key-breakglass.json",
                     "trust-key-rotation-orchestrator.json", "trust-scheduler-cleanup.json",
                     "service-key-rotation-orchestrator.json", "service-scheduler-cleanup.json",
                     "scp-workload-baseline.json", "scp-key-administration.json"):
            self.assertEqual(findings_of(name, policy(name)), [], name)

    def test_admin_may_not_use_keys(self):
        document = policy("admin-key-admin.json")
        statement(document, "ListKeys")["Action"].append("kms:Decrypt")
        self.assertNotEqual(findings_of("admin-key-admin.json", document), [])

    def test_admin_crypto_deny_is_required(self):
        document = policy("admin-key-breakglass.json")
        statement(document, "NeverUseKeys")["Condition"] = {"Bool": {"aws:SecureTransport": "false"}}
        self.assertNotEqual(findings_of("admin-key-breakglass.json", document), [])

    def test_key_admin_trust_is_the_permission_set_only(self):
        document = policy("trust-key-admin.json")
        document["Statement"][0]["Condition"]["ArnLike"]["aws:PrincipalArn"] = "arn:aws:iam::${AccountId}:role/*"
        self.assertNotEqual(findings_of("trust-key-admin.json", document), [])

    def test_breakglass_needs_fresh_mfa(self):
        document = policy("trust-key-breakglass.json")
        document["Statement"][0]["Condition"]["NumericLessThan"]["aws:MultiFactorAuthAge"] = "86400"
        self.assertNotEqual(findings_of("trust-key-breakglass.json", document), [])

    def test_breakglass_admin_may_not_decrypt(self):
        name = "keypolicy-business-field.json"
        document = policy(name)
        statement(document, "BreakGlassAdministrationWithoutUse")["Action"].append("kms:Decrypt")
        findings = findings_of(name, document)
        self.assertTrue(any_contains(findings, "an administrator may not use the key"))

    def test_orchestrator_invokes_rotation_steps_only(self):
        document = policy("service-key-rotation-orchestrator.json")
        document["Statement"][0]["Resource"].append(FUNCTION + "migrator")
        self.assertNotEqual(findings_of("service-key-rotation-orchestrator.json", document), [])

    def test_orchestrator_trust_is_bound_to_the_state_machine(self):
        document = policy("trust-key-rotation-orchestrator.json")
        del document["Statement"][0]["Condition"]["ArnEquals"]
        self.assertNotEqual(findings_of("trust-key-rotation-orchestrator.json", document), [])

    def test_scp_needs_every_protection(self):
        document = policy("scp-workload-baseline.json")
        kept = []
        for item in document["Statement"]:
            if item["Sid"] != "KeyDeletionOnlyByBreakGlass":
                kept.append(item)
        document["Statement"] = kept
        self.assertNotEqual(findings_of("scp-workload-baseline.json", document), [])

    def test_boundary_invoke_is_bound_to_the_orchestrator(self):
        document = policy("boundary-workload.json")
        statement(document, "InvokeOnlyForRotationOrchestrator")["Condition"]["ArnNotEquals"][
            "aws:PrincipalArn"] = [ROLE + "key-maintenance"]
        self.assertNotEqual(findings_of("boundary-workload.json", document), [])


class PinTest(unittest.TestCase):
    def test_changed_policy_needs_a_new_pin(self):
        document = policy("deploy-ci-production.json")
        statement(document, "SstParametersOfThisStage")["Resource"] = (
            "arn:aws:ssm:${Region}:${AccountId}:parameter/*")
        self.assertNotEqual(infra_checks.canonical_sha256(document),
                            infra_checks.POLICY_SHA256["deploy-ci-production.json"])

    def test_every_policy_file_is_pinned(self):
        for name in infra_checks.EXPECTED_POLICY_FILES:
            self.assertIn(name, infra_checks.POLICY_SHA256)

    def test_gate_files_match_their_pins(self):
        self.assertEqual(infra_checks.check_gate_pins(), [])

    def test_forbidden_typescript_constructs_are_listed(self):
        self.assertIn("prototype", infra_checks.FORBIDDEN_TS_TOKENS)
        self.assertEqual(infra_checks.check_typescript_tokens(), [])


class DeployPolicyTest(unittest.TestCase):
    nonprod = "deploy-ci-nonprod.json"
    production = "deploy-ci-production.json"

    def test_deploy_policies_pass(self):
        self.assertEqual(findings_of(self.nonprod, policy(self.nonprod)), [])
        self.assertEqual(findings_of(self.production, policy(self.production)), [])

    def test_ci_may_not_create_roles_or_keys(self):
        for action in ("iam:CreateRole", "kms:PutKeyPolicy", "kms:CreateKey", "iam:AttachRolePolicy"):
            document = policy(self.nonprod)
            statement(document, "ApplicationFunctions")["Action"].append(action)
            self.assertNotEqual(findings_of(self.nonprod, document), [], action)

    def test_pass_role_needs_the_service(self):
        document = policy(self.nonprod)
        del statement(document, "PassPrecreatedRolesToLambdaOnly")["Condition"]
        self.assertNotEqual(findings_of(self.nonprod, document), [])

    def test_pass_role_to_any_role_is_refused(self):
        document = policy(self.nonprod)
        statement(document, "PassPrecreatedRolesToLambdaOnly")["Resource"] = "arn:aws:iam::*:role/*"
        self.assertNotEqual(findings_of(self.nonprod, document), [])

    def test_deny_list_is_required(self):
        document = policy(self.nonprod)
        kept = []
        for item in document["Statement"]:
            if item["Sid"] != "NeverIdentityKeysOrAudit":
                kept.append(item)
        document["Statement"] = kept
        self.assertNotEqual(findings_of(self.nonprod, document), [])

    def test_ci_may_not_add_invoke_permissions(self):
        document = policy(self.nonprod)
        statement(document, "ApplicationFunctions")["Action"].append("lambda:AddPermission")
        self.assertNotEqual(findings_of(self.nonprod, document), [])

    def test_neutralised_deny_list_is_refused(self):
        document = policy(self.nonprod)
        statement(document, "NeverIdentityKeysOrAudit")["Condition"] = {
            "StringEquals": {"aws:RequestedRegion": "nowhere"}}
        self.assertNotEqual(findings_of(self.nonprod, document), [])

    def test_privileged_function_deny_must_be_exact(self):
        document = policy(self.nonprod)
        statement(document, "NoCodeUpdateOfPrivilegedFunctions")["Action"] = ["lambda:UpdateFunctionCode"]
        self.assertNotEqual(findings_of(self.nonprod, document), [])

    def test_ci_may_not_manage_privileged_log_groups(self):
        document = policy(self.production)
        statement(document, "StageLogGroups")["Resource"].append(infra_checks.LOG_PREFIX + "migrator")
        self.assertNotEqual(findings_of(self.production, document), [])

    def test_production_may_not_delete(self):
        document = policy(self.production)
        statement(document, "ApplicationFunctions")["Action"].append("lambda:DeleteFunction")
        self.assertNotEqual(findings_of(self.production, document), [])

    def test_ci_may_not_update_privileged_functions(self):
        document = policy(self.nonprod)
        statement(document, "ApplicationFunctions")["Resource"].append(FUNCTION + "migrator")
        self.assertNotEqual(findings_of(self.nonprod, document), [])

    def test_s3_needs_the_resource_account(self):
        document = policy(self.nonprod)
        del statement(document, "SstStateOfThisStage")["Condition"]
        self.assertNotEqual(findings_of(self.nonprod, document), [])


class BoundaryTest(unittest.TestCase):
    name = "boundary-workload.json"

    def test_boundary_passes(self):
        self.assertEqual(findings_of(self.name, policy(self.name)), [])

    def test_control_plane_action_is_refused(self):
        document = policy(self.name)
        statement(document, "WorkloadMaximum")["Action"].append("iam:CreateRole")
        self.assertNotEqual(findings_of(self.name, document), [])

    def test_not_action_deny_is_required(self):
        document = policy(self.name)
        kept = []
        for item in document["Statement"]:
            if item["Sid"] != "NoControlPlaneFromWorkloads":
                kept.append(item)
        document["Statement"] = kept
        self.assertNotEqual(findings_of(self.name, document), [])

    def test_migrator_binding_is_required(self):
        document = policy(self.name)
        statement(document, "MigratorAccountOnlyForMigrator")["Condition"]["ArnNotEquals"][
            "aws:PrincipalArn"] = ROLE + "api-business"
        self.assertNotEqual(findings_of(self.name, document), [])

    def test_neutralised_boundary_binding_is_refused(self):
        document = policy(self.name)
        statement(document, "ReEncryptOnlyForKeyMaintenance")["Action"] = ["kms:ReEncryptFrom"]
        self.assertNotEqual(findings_of(self.name, document), [])

    def test_dsql_deny_is_required(self):
        document = policy(self.name)
        statement(document, "NoDsql")["Action"] = ["dsql:DbConnect"]
        self.assertNotEqual(findings_of(self.name, document), [])


class TrustPolicyTest(unittest.TestCase):
    name = "trust-github-deploy-production.json"

    def test_production_trust_passes(self):
        self.assertEqual(findings_of(self.name, policy(self.name)), [])

    def test_subject_wildcard_is_refused(self):
        document = policy(self.name)
        condition = document["Statement"][0]["Condition"]
        condition["StringLike"] = condition.pop("StringEquals")
        self.assertNotEqual(findings_of(self.name, document), [])

    def test_nonprod_subject_cannot_assume_production(self):
        self.assertNotEqual(findings_of(self.name, policy("trust-github-deploy-nonprod.json")), [])

    def test_other_branch_is_refused(self):
        document = policy(self.name)
        equals = document["Statement"][0]["Condition"]["StringEquals"]
        key = infra_checks.GITHUB_OIDC_PROVIDER + ":sub"
        equals[key] = equals[key].replace("refs/heads/main", "refs/heads/feature")
        self.assertNotEqual(findings_of(self.name, document), [])


class EnvironmentTest(unittest.TestCase):
    def setUp(self):
        self.config = infra_checks.load_json(infra_checks.ENVIRONMENTS_FILE)
        self.environments = self.config["environments"]

    def check(self):
        return infra_checks.check_environments(self.config)

    def test_current_configuration_passes(self):
        self.assertEqual(self.check(), [])

    def test_nonprod_may_not_share_the_production_account(self):
        self.environments["development"]["account"] = self.environments["production"]["account"]
        self.assertNotEqual(self.check(), [])

    def test_demo_may_not_share_the_nonprod_account(self):
        self.environments["demo"]["account"] = self.environments["development"]["account"]
        self.assertNotEqual(self.check(), [])

    def test_real_account_id_is_refused_in_d1(self):
        self.environments["development"]["account"] = "123456789012"
        self.assertNotEqual(self.check(), [])

    def test_demo_may_not_have_an_api(self):
        self.environments["demo"]["api"] = True
        self.assertNotEqual(self.check(), [])

    def test_production_needs_manual_approval(self):
        self.environments["production"]["deployFrom"] = ["workflow_dispatch:production"]
        self.assertNotEqual(self.check(), [])

    def test_empty_deploy_path_is_refused(self):
        self.environments["production"]["deployFrom"] = []
        self.assertNotEqual(self.check(), [])

    def test_production_may_not_contain_demo_content(self):
        self.environments["production"]["demoContent"] = True
        self.assertNotEqual(self.check(), [])

    def test_only_production_uses_production_mode(self):
        self.environments["test"]["runtimeMode"] = "production"
        self.assertNotEqual(self.check(), [])

    def test_missing_stage_is_reported(self):
        del self.environments["test"]
        self.assertNotEqual(self.check(), [])

    def test_never_expiring_logs_are_refused(self):
        self.environments["production"]["logRetentionDays"] = 0
        self.assertNotEqual(self.check(), [])

    def test_api_throttling_is_required(self):
        self.environments["production"]["apiThrottle"] = None
        self.assertNotEqual(self.check(), [])

    def test_high_concurrency_is_refused(self):
        self.environments["production"]["functionConcurrency"]["api-business"] = 1000
        self.assertNotEqual(self.check(), [])

    def test_zero_budget_is_refused(self):
        self.environments["development"]["monthlyBudgetUsd"] = 0
        self.assertNotEqual(self.check(), [])

    def test_cloud_stage_needs_aws(self):
        production = self.environments["production"]
        production["aws"] = False
        production["account"] = "123456789012"
        production["protect"] = False
        self.assertNotEqual(self.check(), [])

    def test_dev_and_test_share_the_nonprod_account(self):
        self.environments["test"]["account"] = "ACCOUNT_ID_OTHER"
        self.assertNotEqual(self.check(), [])

    def test_placeholder_prefix_cannot_change(self):
        self.config["accountPlaceholderPrefix"] = ""
        self.environments["development"]["account"] = "123456789012"
        self.environments["test"]["account"] = "123456789012"
        self.assertNotEqual(self.check(), [])

    def test_domains_are_pinned(self):
        self.environments["production"]["apiDomain"] = "api.example.com"
        self.assertNotEqual(self.check(), [])

    def test_nat_gateway_is_refused(self):
        self.environments["production"]["network"]["natGateway"] = True
        self.assertNotEqual(self.check(), [])

    def test_ipv6_egress_is_refused(self):
        self.environments["development"]["network"]["ipv6Egress"] = True
        self.assertNotEqual(self.check(), [])

    def test_dns_firewall_is_required(self):
        self.environments["production"]["network"]["dnsFirewall"] = "off"
        self.assertNotEqual(self.check(), [])

    def test_endpoint_zone_count_is_one_or_two(self):
        self.environments["production"]["network"]["endpointAzCount"] = 2
        self.assertEqual(self.check(), [])
        self.environments["production"]["network"]["endpointAzCount"] = 0
        self.assertNotEqual(self.check(), [])

    def test_other_region_is_refused(self):
        self.config["region"] = "us-east-1"
        self.assertNotEqual(self.check(), [])


class WorkflowTest(unittest.TestCase):
    def check(self, text, name="x.yml"):
        return infra_checks.check_workflow(name, text)

    def with_run(self, command):
        return SAFE_WORKFLOW.replace("python3 -I infra/checks/infra_checks.py", command)

    def test_safe_workflow_passes(self):
        self.assertEqual(self.check(SAFE_WORKFLOW), [])

    def test_deploy_commands_are_refused(self):
        commands = (
            "npx sst deploy",
            "npx sst@latest deploy --stage production",
            "sst  --stage x deploy",
            "npm run deploy",
            "pulumi up",
            "aws lambda update-function-code --function-name x",
            "./node_modules/.bin/sst remove",
            "'sst' diff",
        )
        for command in commands:
            self.assertNotEqual(self.check(self.with_run(command)), [], command)

    def test_any_event_with_id_token_is_refused(self):
        text = SAFE_WORKFLOW.replace("pull_request:", "issue_comment:").replace(
            "contents: read", "contents: read\n  id-token: write")
        self.assertNotEqual(self.check(text), [])

    def test_job_level_permissions_are_checked(self):
        text = SAFE_WORKFLOW.replace("runs-on: ubuntu-24.04", "runs-on: ubuntu-24.04\n    permissions: write-all")
        self.assertNotEqual(self.check(text), [])
        text = SAFE_WORKFLOW.replace(
            "runs-on: ubuntu-24.04", "runs-on: ubuntu-24.04\n    permissions:\n      \"id-token\":  write")
        self.assertNotEqual(self.check(text), [])

    def test_environment_is_refused_in_d1(self):
        text = SAFE_WORKFLOW.replace("runs-on: ubuntu-24.04", "runs-on: ubuntu-24.04\n    environment: production")
        self.assertNotEqual(self.check(text), [])

    def test_static_aws_secret_is_refused(self):
        text = SAFE_WORKFLOW.replace(
            "runs-on: ubuntu-24.04",
            "runs-on: ubuntu-24.04\n    env:\n      AWS_SECRET_ACCESS_KEY: ${{ secrets.KEY }}")
        self.assertNotEqual(self.check(text), [])

    def test_pull_request_target_is_refused(self):
        self.assertNotEqual(self.check(SAFE_WORKFLOW.replace("pull_request:", "pull_request_target:")), [])

    def test_permissions_are_required(self):
        self.assertNotEqual(self.check(SAFE_WORKFLOW.replace("permissions:\n  contents: read\n", "")), [])

    def test_owned_workflow_actions_must_be_pinned(self):
        text = SAFE_WORKFLOW.replace("      - name: Checks", "      - uses: actions/checkout@v7\n      - name: Checks")
        self.assertNotEqual(self.check(text, "cloud-checks.yml"), [])

    def test_on_key_read_as_boolean_is_handled(self):
        self.assertEqual(infra_checks.workflow_events({True: ["push"]}), ["push"])

    def test_indirect_tools_are_refused(self):
        for command in ("tofu apply", "cdktf deploy", "terragrunt apply", "python3 -m awscli s3 ls"):
            self.assertNotEqual(self.check(self.with_run(command)), [], command)

    def test_unlisted_action_is_refused(self):
        for uses in ("docker://amazon/aws-cli", "pulumi/actions@v6", "actions/github-script@v8"):
            text = SAFE_WORKFLOW.replace("      - name: Checks", "      - uses: " + uses + "\n      - name: Checks")
            self.assertNotEqual(self.check(text), [], uses)

    def test_reusable_workflow_and_secrets_are_refused(self):
        text = SAFE_WORKFLOW + "  other:\n    uses: org/repo/.github/workflows/x.yml@main\n    secrets: inherit\n"
        self.assertNotEqual(self.check(text), [])
        text = SAFE_WORKFLOW.replace("python3 -I infra/checks/infra_checks.py", "echo ${{ secrets.DEPLOY_KEY }}")
        self.assertNotEqual(self.check(text), [])

    def test_github_token_is_allowed(self):
        text = SAFE_WORKFLOW.replace("python3 -I infra/checks/infra_checks.py", "echo ${{ secrets.GITHUB_TOKEN }}")
        self.assertEqual(self.check(text), [])

    def test_composite_action_is_checked(self):
        text = "runs:\n  using: composite\n  steps:\n    - run: npx sst deploy\n      shell: bash\n"
        self.assertNotEqual(infra_checks.check_action_file("action.yml", text), [])


class SecretScanTest(unittest.TestCase):
    def test_access_key_id_is_found(self):
        text = "key = " + "AKIA" + "ABCDEFGHIJKLMNOP"
        self.assertNotEqual(infra_checks.find_secret_markers("x", text), [])

    def test_secret_key_shape_is_found(self):
        # The 40-character example key of the AWS documentation, split up.
        text = "secret = " + "wJalrXUtnFEMI/K7MDENG" + "/bPxRfiCYEXAMPLEKEY"
        self.assertNotEqual(infra_checks.find_secret_markers("x", text), [])

    def test_github_token_and_ec_key_are_found(self):
        self.assertNotEqual(infra_checks.find_secret_markers("x", "gh" + "p_abc"), [])
        self.assertNotEqual(infra_checks.find_secret_markers("x", "BEGIN EC " + "PRIVATE KEY"), [])

    def test_ordinary_text_passes(self):
        text = "ASIA prefix only, sha 3d3c42e5aac5ba805825da76410c181273ba90b1"
        self.assertEqual(infra_checks.find_secret_markers("x", text), [])


class DeployGateTest(unittest.TestCase):
    def setUp(self):
        self.stages = infra_checks.STAGES_FILE.read_text(encoding="utf-8")
        self.config = infra_checks.SST_CONFIG_FILE.read_text(encoding="utf-8")

    def gate(self, stages=None, config=None):
        if stages is None:
            stages = self.stages
        if config is None:
            config = self.config
        return infra_checks.check_deploy_gate(stages, config)

    def test_current_gate_is_closed(self):
        self.assertEqual(self.gate(), [])

    def test_open_stage_is_reported(self):
        stages = self.stages.replace("readonly string[] = [];", "readonly string[] = ['production'];")
        self.assertNotEqual(self.gate(stages=stages), [])

    def test_marker_in_comment_with_open_list_is_reported(self):
        stages = self.stages.replace(
            "const DEPLOY_ALLOWED_STAGES: readonly string[] = [];",
            "// const DEPLOY_ALLOWED_STAGES: readonly string[] = [];\n"
            "const DEPLOY_ALLOWED_STAGES: readonly string[] = ['production'];")
        self.assertNotEqual(self.gate(stages=stages), [])

    def test_neutralised_gate_body_is_reported(self):
        stages = self.stages.replace(
            "  if (!DEPLOY_ALLOWED_STAGES.includes(stage)) {",
            "  return;\n  if (!DEPLOY_ALLOWED_STAGES.includes(stage)) {")
        self.assertNotEqual(self.gate(stages=stages), [])

    def test_removed_run_gate_is_reported(self):
        config = self.config.replace("    stages.assertDeployAllowed($app.stage);\n", "")
        self.assertNotEqual(self.gate(config=config), [])

    def test_commented_out_gate_is_reported(self):
        config = self.config.replace(
            "    stages.assertDeployAllowed($app.stage);",
            "    // stages.assertDeployAllowed($app.stage);")
        self.assertNotEqual(self.gate(config=config), [])

    def test_resource_before_gate_is_reported(self):
        config = self.config.replace(
            "    const stages = await import('./src/stages');\n    stages.assertDeployAllowed($app.stage);",
            "    new aws.s3.Bucket('x');\n    const stages = await import('./src/stages');\n"
            "    try { stages.assertDeployAllowed($app.stage); } catch (e) {}")
        self.assertNotEqual(self.gate(config=config), [])

    def test_removed_app_gate_is_reported(self):
        config = self.config.replace("    stages.assertDeployAllowed(input?.stage ?? '');\n", "")
        self.assertNotEqual(self.gate(config=config), [])

    def test_comment_stripping_keeps_strings(self):
        self.assertEqual(infra_checks.strip_comments("a = '//x'; // y"), "a = '//x'; ")



DSQL_LIVE_PATH = infra_checks.WORKFLOWS_DIR / "dsql-live.yml"


class DsqlLiveWorkflowTest(unittest.TestCase):
    """DSQL-AUTO-01R: the exception is exact and bound to one file name."""

    def setUp(self):
        self.text = DSQL_LIVE_PATH.read_text(encoding="utf-8")

    def check(self, text, name="dsql-live.yml"):
        return infra_checks.check_workflow(name, text)

    def changed(self, old, new):
        self.assertEqual(self.text.count(old), 1, old)
        return self.text.replace(old, new)

    def test_approved_workflow_passes(self):
        self.assertEqual(self.check(self.text), [])

    def test_same_file_under_other_names_is_refused(self):
        for name in ("x.yml", "ci.yml", "cloud-checks.yml", "dsql-live.yaml", "dsql-live-2.yml"):
            findings = self.check(self.text, name)
            self.assertTrue(any_contains(findings, "OIDC token"), name)
            self.assertTrue(any_contains(findings, "deployment tool in a run step (aws)"), name)
            self.assertTrue(any_contains(findings, "AWS credential variable AWS_ROLE_ARN"), name)

    def test_other_triggers_are_refused(self):
        variants = (
            self.changed("on:\n  push:\n", "on:\n  workflow_dispatch:\n  push:\n"),
            self.changed("      - dsql-ci/run\n", "      - dsql-ci/run\n      - development\n"),
            self.changed("      - dsql-ci/run\n", "      - dsql-ci/*\n"),
            self.changed("on:\n  push:\n", "on:\n  pull_request:\n  push:\n"),
        )
        for text in variants:
            self.assertTrue(any_contains(self.check(text), "only trigger"))

    def test_other_aws_commands_are_refused(self):
        variants = (
            self.changed("aws dsql generate-db-connect-auth-token", "aws dsql generate-db-connect-admin-auth-token"),
            self.changed("aws sts get-caller-identity --query Arn --output text)\"\n          if [ \"${arn}\" = ",
                         "aws sts assume-role --role-arn x)\"\n          if [ \"${arn}\" = "),
            self.changed("aws cloudwatch get-metric-statistics", "aws iam list-roles; aws cloudwatch get-metric-statistics"),
            self.changed("aws dsql generate-db-connect-auth-token", "aws dsql delete-cluster --identifier x; aws dsql generate-db-connect-auth-token"),
        )
        for text in variants:
            self.assertTrue(any_contains(self.check(text), "deployment tool in a run step (aws)"))

    def test_aws_call_of_another_job_is_refused(self):
        text = self.changed("          echo \"ROOT-CERT   PASS     Amazon Root CA 1, SHA-256 checked\"\n",
                            "          aws sts get-caller-identity\n")
        self.assertTrue(any_contains(self.check(text), "job network step"))

    def test_id_token_in_network_job_is_refused(self):
        text = self.changed("    timeout-minutes: 5\n    permissions: {}\n",
                            "    timeout-minutes: 5\n    permissions:\n      id-token: write\n")
        self.assertTrue(any_contains(self.check(text), "job network: permissions differ"))

    def test_wider_permissions_are_refused(self):
        text = self.changed("    permissions:\n      contents: read\n      id-token: write\n    steps:",
                            "    permissions:\n      contents: write\n      id-token: write\n    steps:")
        self.assertTrue(any_contains(self.check(text), "job runtime: permissions differ"))
        text = self.changed("permissions: {}\n\nconcurrency:", "permissions:\n  id-token: write\n\nconcurrency:")
        self.assertTrue(any_contains(self.check(text), "top-level permissions must be empty"))

    def test_tag_pins_are_refused(self):
        text = self.changed("actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9",
                            "actions/upload-artifact@v7")
        self.assertTrue(any_contains(self.check(text), "pinned to a commit SHA"))

    def test_kill_switch_and_branch_condition_are_required(self):
        text = self.text.replace(" && vars.DSQL_CI_ENABLED == 'true'", "", 1)
        self.assertTrue(any_contains(self.check(text), "kill switch condition"))

    def test_environment_file_secrets_and_xtrace_are_refused(self):
        marker = "          set -euo pipefail\n          today="
        for added in ("echo x >> \"${GITHUB_ENV}\"", "set -x", "echo ${{ secrets.X }}"):
            text = self.changed(marker, "          set -euo pipefail\n          " + added + "\n          today=")
            self.assertNotEqual(self.check(text), [], added)

    def test_long_timeout_concurrency_and_extra_job_are_refused(self):
        text = self.changed("    timeout-minutes: 15\n", "    timeout-minutes: 60\n")
        self.assertTrue(any_contains(self.check(text), "timeout-minutes"))
        text = self.changed("  cancel-in-progress: false\n", "  cancel-in-progress: true\n")
        self.assertTrue(any_contains(self.check(text), "one run at a time"))
        text = self.changed("jobs:\n", "jobs:\n  extra:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: echo\n")
        self.assertTrue(any_contains(self.check(text), "exactly gate, network and runtime"))

    def test_other_workflows_keep_the_d1_rules(self):
        text = SAFE_WORKFLOW.replace("contents: read", "contents: read\n  id-token: write")
        self.assertTrue(any_contains(self.check(text, "x.yml"), "OIDC token"))
        self.assertTrue(any_contains(self.check(self_with_aws(), "x.yml"), "deployment tool"))


def self_with_aws() -> str:
    return SAFE_WORKFLOW.replace("python3 -I infra/checks/infra_checks.py", "aws sts get-caller-identity")

def any_contains(findings: list, text: str) -> bool:
    for finding in findings:
        if text in finding:
            return True
    return False


if __name__ == "__main__":
    unittest.main()
