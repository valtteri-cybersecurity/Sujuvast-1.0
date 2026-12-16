"""Offline tests for the pinned DSQL security contract."""

import pytest

from carelog.config.errors import StartupSecurityError
from carelog.config.startup import check_production_startup
from carelog.database import postgres_connection
from carelog.database.dsql_acl_validator import CATALOG_QUERIES
from carelog.database.dsql_acl_validator import DsqlSecurityValidationError
from carelog.database.dsql_acl_validator import require_dsql_activation
from carelog.database.dsql_acl_validator import validate_catalog
from carelog.database.dsql_security_matrix import build_matrix
from carelog.database.dsql_security_matrix import expected_table_acl
from carelog.database.dsql_security_matrix import function_contract
from carelog.database.dsql_security_matrix import sequence_contract
from carelog.database.dsql_security_matrix import validate_security_acl
from carelog.database.postgres_permissions import RUNTIME_CAPABILITIES


class Cursor:
    def __init__(self, sections, changed=None, mode=None):
        self.sections = sections
        self.changed = changed
        self.mode = mode
        self.rows = []

    def execute(self, query, parameters=None):
        del parameters
        name = None
        for candidate, statement in CATALOG_QUERIES.items():
            if query == statement:
                name = candidate
                break
        if name is None:
            raise AssertionError("unexpected catalog query")
        self.rows = list(self.sections[name])
        if name != self.changed:
            return
        if self.mode == "error":
            raise RuntimeError("SECRET-DRIVER-DETAIL")
        if self.mode == "missing":
            self.rows = []
        elif self.mode == "extra":
            self.rows.append(("unauthorized",))
        elif self.mode == "duplicate":
            self.rows.append(("duplicate",))
            self.rows.extend(self.rows)

    def fetchall(self):
        return self.rows


def empty_sections():
    sections = {"table_acl": frozenset(), "column_acl": frozenset()}
    for name in CATALOG_QUERIES:
        sections[name] = frozenset()
    return sections


@pytest.mark.parametrize("section", tuple(CATALOG_QUERIES))
@pytest.mark.parametrize("mode", ("missing", "extra", "duplicate", "error"))
def test_catalog_drift_or_error_fails_closed_without_driver_details(section, mode):
    sections = empty_sections()
    if mode == "missing":
        sections[section] = frozenset({("approved",)})
    with pytest.raises(DsqlSecurityValidationError) as caught:
        validate_catalog(Cursor(sections, section, mode), sections, ())
    assert "SECRET" not in str(caught.value)
    assert caught.value.__context__ is None
    assert caught.value.__cause__ is None


def test_matching_empty_probe_does_not_authorize_activation():
    sections = empty_sections()
    assert validate_catalog(Cursor(sections), sections, ()) is True
    with pytest.raises(DsqlSecurityValidationError, match="live security approval"):
        require_dsql_activation()


def test_pinned_release_without_reviewed_rows_remains_closed():
    with pytest.raises(DsqlSecurityValidationError, match="pinned release"):
        validate_security_acl(Cursor(empty_sections()))


@pytest.mark.parametrize("mode", ("test", "development", "staging", "production"))
def test_startup_cannot_activate_dsql_in_any_mode(mode):
    with pytest.raises(StartupSecurityError) as caught:
        check_production_startup(
            environ={"CARELOG_ENV": mode, "CARELOG_DB_ENGINE": "dsql"}
        )
    assert "dsql-live-security-unverified" in caught.value.blockers


def test_matrix_covers_every_table_and_keeps_profile_history_append_only():
    matrix = build_matrix()
    assert len(matrix) == 54
    assert matrix["schema_migrations"]["roles"] == {}
    for name in ("organization_profile_grants", "organization_profile_revocations", "alias_lookup_keys"):
        roles = matrix[name]["roles"]
        assert set(roles["business"]) == {"SELECT"}
        assert set(roles["operator"]) == {"SELECT", "INSERT"}
    assert "UPDATE" not in matrix["visit_notes"]["roles"]["business"]
    assert sequence_contract() == {"public.clients_id_seq": {"business": ("USAGE",)}}
    for signature, roles in function_contract().items():
        if signature.startswith(("accept_invitation(", "complete_account_activation(")):
            assert roles == ()


def test_local_env_file_cannot_bypass_dsql_startup_gate(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("CARELOG_DB_ENGINE=dsql\n", encoding="utf-8")
    monkeypatch.setattr(postgres_connection, "ENV_FILE", path)
    with pytest.raises(StartupSecurityError, match="dsql-live-security-unverified"):
        check_production_startup(environ={"CARELOG_ENV": "test"})


def test_acl_contract_rejects_duplicate_roles():
    roles = {"business": "business", "definer": "definer", "schema_owner": "owner"}
    for capability in RUNTIME_CAPABILITIES:
        roles[capability] = capability
    expected_table_acl(roles)
    roles["operator"] = "business"
    with pytest.raises(ValueError, match="distinct"):
        expected_table_acl(roles)
