"""Pure checks for the unregistered standalone invitation candidate."""

from carelog.database import postgres_migrate
from carelog.database.postgres_migrations import activation_verifier_read_sql
from carelog.database.postgres_migrations import standalone_invitation_candidate
from carelog.database.postgres_migrations import v024_activation_functions
from carelog.security import operator_commands


def test_the_standalone_candidate_is_not_registered():
    upgrades = []
    for version, table, upgrade in postgres_migrate.MIGRATIONS:
        upgrades.append(upgrade)

    assert standalone_invitation_candidate.upgrade not in upgrades
    assert postgres_migrate.MIGRATIONS[-1][0] == 29
    assert upgrades[-2].__module__.endswith(".v028_documented_invitations")
    assert upgrades[-1].__module__.endswith(".v029_profile_grant_guard")


def test_the_candidate_expands_the_invitation_and_permission_checks():
    assert "standalone" in standalone_invitation_candidate.INVITATION_KIND_CHECK
    assert "standalone" in standalone_invitation_candidate.INVITATION_FIELDS_CHECK
    assert (
        standalone_invitation_candidate.STANDALONE_PERMISSION
        in standalone_invitation_candidate.PLATFORM_PERMISSION_CHECK
    )


def test_standalone_permission_is_not_operator_grantable():
    permission = operator_commands.PLATFORM_PERMISSION_STANDALONE_PROVISIONING

    assert permission not in operator_commands.GRANTABLE_PLATFORM_PERMISSIONS
    assert permission in operator_commands.REVOCABLE_PLATFORM_PERMISSIONS


def test_standalone_redemption_does_not_increment_the_bootstrap_guard():
    body = _function_body("redeem_invitation")

    assert "AND i.kind <> 'standalone'" in body
    assert "AND i.kind = 'standalone'" in body
    assert "FOR UPDATE;" in body


def test_standalone_activation_uses_its_own_permission_and_guard_path():
    body = _function_body("complete_account_activation")

    assert "standalone_i.kind = 'standalone'" in body
    assert "'standalone-organization-provisioning'" in body
    assert "'organization-provisioning'" in body
    assert "i.kind = 'standalone'" in body
    assert (
        "standalone_a.process_digest = pg_catalog.sha256(\n"
        "                          pg_catalog.decode('636172656c6f672d746f6b656e2d76310061637469766174696f6e00', 'hex')"
        in body
    )


def test_standalone_reads_are_open_but_do_not_disclose_a_new_field():
    for name, parameters, argument_types, return_type, body in (
        activation_verifier_read_sql.DEFINITIONS
    ):
        changed = standalone_invitation_candidate._standalone_read_body(body)
        assert "IN ('bootstrap', 'standalone')" in changed
        assert "'standalone'" in changed
        assert "operator_reference" not in changed.split("SELECT", 1)[-1]


def _function_body(name):
    for function_name, parameters, argument_types, return_type, body in (
        v024_activation_functions.DEFINER_FUNCTIONS
    ):
        if function_name == name:
            return standalone_invitation_candidate._standalone_v024_body(name, body)
    raise AssertionError("function not found")
