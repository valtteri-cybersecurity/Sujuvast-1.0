"""Independent attack tests of the database privileges of the account
lifecycle (SEC-V1-04).

The tests open a REAL connection as every runtime role (all capabilities of
carelog/database/postgres_permissions.py) and as the application account, and
send real statements. The expectations are those of the design (the
invariants), written down here as a matrix of "who may do this", and not read
from the grants: a role that is missing from the list of a probe must be
refused by PostgreSQL (SQLSTATE 42501, insufficient privilege).

What is attacked:

- every marker, revocation, completion and ledger table is append-only: no
  role and no application account can update, delete or truncate a row (a
  restored or forged state cannot be repaired from inside the application)
- only the password flows can write a verifier, and only two roles can read it
- nobody but the second factor role can read or write an authenticator secret
- only the operator and the activation role can grant a platform permission or
  change the lifecycle state of an identity
- no column of the schema holds a token, a code or a password in clear (the
  columns are digests, verifiers or wrapped keys)

All data is synthetic. The tables are those of a disposable test database.
"""

import psycopg

from carelog.database import postgres_permissions
from carelog.database.postgres_permissions import RUNTIME_CAPABILITIES
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_postgres_permissions import app_database
from tests.test_postgres_permissions import get_table_owner

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, runtime_roles)

APPEND_ONLY_TABLES = (
    "session_revocations",
    "one_time_token_consumptions",
    "mfa_challenge_consumptions",
    "mfa_authenticator_activations",
    "mfa_authenticator_revocations",
    "mfa_recovery_set_revocations",
    "mfa_recovery_code_consumptions",
    "mfa_totp_steps",
    "account_auth_state",
    "invitation_consumptions",
    "invitation_revocations",
    "account_activation_completions",
    "password_reset_consumptions",
    "step_up_proof_consumptions",
    "platform_permissions",
    "platform_permission_revocations",
    "organization_provisioning_requests",
)

# F36: the one exception to the delete rule. The MFA purge removes the TOTP
# steps of an authenticator that has ended, in bounded batches, before it
# removes the authenticator. Update and truncate stay denied to every role.
APPEND_ONLY_DELETE_ROLES = {
    "mfa_totp_steps": ("mfa_maintenance",),
}

# (label, statement, the roles that may run it). PostgreSQL checks the
# privilege before the constraints, so a statement that is not allowed fails
# with 42501, and an allowed one fails later (or works).
PROBES = (
    ("verifier read", "SELECT verifier FROM password_credentials", ("auth", "credential")),
    (
        "verifier update",
        "UPDATE password_credentials SET verifier = 'x'",
        ("credential", "activation", "recovery"),
    ),
    (
        "verifier insert",
        "INSERT INTO password_credentials DEFAULT VALUES",
        ("credential", "activation"),
    ),
    ("verifier delete", "DELETE FROM password_credentials", ("credential",)),
    ("seed payload read", "SELECT payload FROM mfa_authenticators", ("mfa",)),
    ("seed key read", "SELECT wrapped_key FROM mfa_authenticators", ("mfa",)),
    ("authenticator insert", "INSERT INTO mfa_authenticators DEFAULT VALUES", ("mfa",)),
    ("authenticator update", "UPDATE mfa_authenticators SET id = id", ()),
    ("authenticator delete", "DELETE FROM mfa_authenticators", ("mfa_maintenance",)),
    # F36: the purge removes TOTP steps first, but it can neither read the
    # time step nor write a step (the replay record of an active factor)
    ("totp step delete", "DELETE FROM mfa_totp_steps", ("mfa_maintenance",)),
    ("totp time step read", "SELECT time_step FROM mfa_totp_steps", ("auth", "auth_state", "recovery")),
    (
        "totp step insert",
        "INSERT INTO mfa_totp_steps DEFAULT VALUES",
        ("auth", "auth_state", "recovery"),
    ),
    ("totp step update", "UPDATE mfa_totp_steps SET id = id", ()),
    (
        "recovery set insert",
        "INSERT INTO mfa_recovery_sets DEFAULT VALUES",
        ("auth_state", "activation"),
    ),
    (
        "recovery code insert",
        "INSERT INTO mfa_recovery_codes DEFAULT VALUES",
        ("auth_state", "activation"),
    ),
    ("recovery code update", "UPDATE mfa_recovery_codes SET id = id", ()),
    (
        "recovery digest read",
        "SELECT code_digest FROM mfa_recovery_codes",
        ("auth", "recovery"),
    ),
    (
        "platform permission grant",
        "INSERT INTO platform_permissions DEFAULT VALUES",
        ("operator", "activation"),
    ),
    (
        "lifecycle state change",
        "UPDATE users SET lifecycle_state = 'active'",
        ("activation", "operator"),
    ),
    ("active flag change", "UPDATE users SET is_active = TRUE", ("activation", "operator")),
    # SEC-V1-04D-R1B: no runtime role and not the application account may
    # create an account, so the activation account is probed too
    ("account creation", "INSERT INTO users DEFAULT VALUES", ()),
    ("recovery key write", "INSERT INTO recovery_digest_keys DEFAULT VALUES", ("operator",)),
    (
        "recovery key read",
        "SELECT wrapped_key FROM recovery_digest_keys",
        ("auth", "operator"),
    ),
)

# Words that a column name must not carry unless it is a digest of bytea type
SECRET_WORDS = ("token", "code", "password", "secret", "seed", "link", "plaintext")
# The exact columns (table, column) that carry such a word and hold no secret:
ALLOWED_COLUMNS = (
    # a postal address field of a client
    ("clients", "postal_code"),
    # the number of codes of a recovery set
    ("mfa_recovery_sets", "code_count"),
    # foreign key ids that point to the row of a token or a code
    ("mfa_recovery_code_consumptions", "code_id"),
    ("one_time_token_consumptions", "token_id"),
)


# HELPERS


def open_connections(runtime_roles, app_database):
    # One autocommit connection per runtime capability and one for the
    # application account. Returns (dict of connections, list to close).
    owner, create_role = runtime_roles
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    connections = {}
    for capability in RUNTIME_CAPABILITIES:
        role, connect = create_role(capability)
        connection = connect()
        connection.autocommit = True
        connections[capability] = connection
    application = connect_as_app()
    application.autocommit = True
    connections["app"] = application
    return connections


def close_all(connections):
    for name in connections:
        connections[name].close()


def run(connection, statement):
    # "denied" for 42501, "allowed" if the statement ran, or the other SQLSTATE
    try:
        connection.execute(statement)
    except psycopg.errors.InsufficientPrivilege:
        return "denied"
    except psycopg.Error as error:
        return "error " + str(error.sqlstate)
    return "allowed"


def find_failures(connections, probes):
    failures = []
    for role_name in connections:
        connection = connections[role_name]
        for label, statement, allowed in probes:
            if role_name in allowed:
                continue
            outcome = run(connection, statement)
            if outcome != "denied":
                failures.append(role_name + ": " + label + ": " + outcome)
    return failures


def make_append_only_probes():
    probes = []
    for table in APPEND_ONLY_TABLES:
        probes.append((table + " update", "UPDATE " + table + " SET id = id", ()))
        delete_roles = APPEND_ONLY_DELETE_ROLES.get(table, ())
        probes.append((table + " delete", "DELETE FROM " + table, delete_roles))
        probes.append((table + " truncate", "TRUNCATE " + table, ()))
    return probes


# THE TESTS


def test_no_role_and_no_application_account_can_change_or_remove_a_marker(
    runtime_roles, app_database
):
    connections = open_connections(runtime_roles, app_database)
    try:
        failures = find_failures(connections, make_append_only_probes())
    finally:
        close_all(connections)

    assert failures == []


def test_only_the_intended_roles_can_touch_secrets_identity_state_and_grants(
    runtime_roles, app_database
):
    connections = open_connections(runtime_roles, app_database)
    try:
        failures = find_failures(connections, PROBES)
    finally:
        close_all(connections)

    assert failures == []


def test_no_column_of_the_schema_holds_a_token_a_code_or_a_password_in_clear(migrated_cursor):
    migrated_cursor.execute(
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = current_schema() ORDER BY 1, 2"
    )
    suspicious = []
    for table_name, column_name, data_type in migrated_cursor.fetchall():
        pair = (table_name, column_name)
        if pair in ALLOWED_COLUMNS:
            continue
        if column_name.endswith("_digest"):
            # A digest is binary: a text column of that name could hold a secret
            if data_type != "bytea":
                suspicious.append(table_name + "." + column_name + " (" + data_type + ")")
            continue
        for word in SECRET_WORDS:
            if word in column_name:
                suspicious.append(table_name + "." + column_name)
    assert suspicious == []
