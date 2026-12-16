"""Offline composition and fail-closed checks, not live DSQL evidence."""

import pytest
from unittest.mock import Mock

from carelog.database import dsql_application_baseline as application
from carelog.database import dsql_business_baseline as business
from carelog.database import dsql_acl_validator as acl
from carelog.database import dsql_profile_alias_candidate as profile
from carelog.database import dsql_security_matrix as matrix
from devtools import dsql_release_probe as probe
from carelog.database.dsql_baseline import DsqlBaselineError
from carelog.database.dsql_baseline import check_steps


def test_composition_preserves_business_steps_except_client_and_user_definitions():
    original = business.build_business_baseline_steps("carelog_owner")
    composed = application.build_application_baseline_steps("carelog_owner")
    check_steps(composed)
    by_name = {}
    for step in composed:
        by_name[step.name] = step
    for step in original:
        if step.name not in ("table_clients", "table_users"):
            assert by_name[step.name].digest() == step.digest()
    columns, statement = application.client_definition()
    assert ("first_name", "character varying(100)", False) in columns
    assert ("last_name", "character varying(100)", False) in columns
    assert "GENERATED ALWAYS AS (encode(alias_lookup_digest, 'hex')) STORED" in statement
    assert "nickname_aad_version >= 2" in statement
    assert "first_name IS NULL" in statement
    assert "nickname_payload IS NOT NULL" in statement
    assert "profile_type TEXT NOT NULL DEFAULT 'person'," in statement


def test_profile_foreign_keys_and_identity_match_business_key_width():
    for table, columns in profile.PROFILE_GRANT_TABLE_COLUMNS.items():
        for name, kind, required in columns:
            if name == "organization_id":
                assert kind == "bigint"
                assert "REFERENCES organizations(id)" in profile.PROFILE_GRANT_TABLE_SQL[table]
    grant_sql = profile.PROFILE_GRANT_TABLE_SQL["organization_profile_grants"]
    assert "IDENTITY (CACHE 1)" in grant_sql
    revoke_sql = profile.PROFILE_GRANT_TABLE_SQL["organization_profile_revocations"]
    assert "REFERENCES organization_profile_grants(id)" in revoke_sql


def test_schema_coverage_is_not_runtime_activation_evidence():
    assert application.missing_tables() == ()
    with pytest.raises(DsqlBaselineError, match="evidence missing"):
        application.validate_for_activation(None)


@pytest.mark.parametrize("failed_check", ("columns", "ddl", "acl", "approval"))
def test_activation_requires_every_validation(monkeypatch, failed_check):
    checks = []

    def columns(cursor):
        checks.append("columns")
        if failed_check == "columns":
            raise ValueError("private catalog detail")

    def ddl(cursor, digest):
        checks.append("ddl")
        assert digest == "approved"
        if failed_check == "ddl":
            raise ValueError("private catalog detail")

    def security(cursor, deployment, *, engine):
        checks.append("acl")
        assert deployment == "deployment" and engine == "engine"
        if failed_check == "acl":
            return False
        return True

    def approval():
        checks.append("approval")
        raise ValueError("private catalog detail")

    monkeypatch.setattr(application, "validate_implemented_columns", columns)
    monkeypatch.setattr(probe, "validate_ddl", ddl)
    monkeypatch.setattr(matrix, "validate_security_acl", security)
    monkeypatch.setattr(acl, "require_dsql_activation", approval)
    with pytest.raises(DsqlBaselineError, match="activation validation did not pass") as caught:
        application.validate_for_activation(
            Mock(), "deployment", engine="engine", ddl_digest="approved"
        )
    assert caught.value.__suppress_context__ is True
    stages = ("columns", "ddl", "acl", "approval")
    assert checks == list(stages[:stages.index(failed_check) + 1])


def test_no_grants_or_iam_mapping_are_activated_by_composition():
    for step in application.build_application_baseline_steps("carelog_owner"):
        words = step.statement.upper().split()
        assert "GRANT" not in words
        assert "TRIGGER" not in words
        assert step.statement.count(";") == 0


def test_acceptance_step_is_scheduled_after_its_parent():
    step = application.acceptance_step()
    assert "REFERENCES invitations(id)" in step.statement
    assert "ON DELETE RESTRICT" in step.statement
    names = []
    for scheduled in application.build_application_baseline_steps("carelog_owner"):
        names.append(scheduled.name)
    assert names.index("table_invitations") < names.index(step.name)
