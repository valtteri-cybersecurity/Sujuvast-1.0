"""Independent attack tests of the review fixes of SEC-V1-04 (database level).

Written by the test engineer who did not write the implementation. They use
the REAL database accounts of the runtime capabilities on a disposable
PostgreSQL test database. A test that fails here shows a real weakness: do not
weaken the test.

What is attacked:

- the retention cleanup: the exact boundary of the retention, the database
  clock, what an activation keeps alive, the markers of kept and removed rows,
  two runs at the same moment, no collateral damage in any other table, and
  the reach of the maintenance account itself (4)
- the activation account and an active identity (5)

All data is synthetic.
"""

from datetime import timedelta
from secrets import token_bytes

from psycopg import sql

from carelog.database.repositories.insert_session import insert_session
from carelog.security.lifecycle_maintenance import run_lifecycle_cleanup
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import run_threads
from tests.postgres_helpers import insert_active_identity
from tests.postgres_helpers import insert_invitation
from tests.postgres_helpers import insert_user
from tests.postgres_helpers import utc_now
from tests.test_account_lifecycle_repositories import FUTURE
from tests.test_account_lifecycle_repositories import new_organization
from tests.test_account_lifecycle_repositories import rows
from tests.test_account_lifecycle_repositories import scalar
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_lifecycle_privileges import close_all
from tests.test_lifecycle_privileges import find_failures
from tests.test_lifecycle_privileges import open_connections
from tests.test_lifecycle_privileges import run
from tests.test_postgres_permissions import app_database

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, runtime_roles)

# The retention of the lifecycle records, in seconds (30 days)
RETENTION = 30 * 24 * 3600

# (name, seconds since the expiry). A negative number is an expiry in the future.
AGES = (
    ("old", RETENTION + 3600),
    ("young", RETENTION - 3600),
    ("just expired", 1),
    ("not expired", -86400),
)

# The tables that a cleanup may change: the five kinds and the markers that go
# with their rows through ON DELETE CASCADE. Nothing else may change.
CLEANUP_TABLES = (
    "sessions",
    "session_revocations",
    "one_time_tokens",
    "one_time_token_consumptions",
    "invitations",
    "invitation_consumptions",
    "invitation_revocations",
    "account_activations",
    "account_activation_completions",
    "password_resets",
    "password_reset_consumptions",
    "step_up_proofs",
    "step_up_proof_consumptions",
)


# HELPERS

# The clock of the database, as every stored time of the lifecycle is made
NOW_SQL = "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')"


def make_connect(runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth_maintenance")
    return connect_as_role


def set_expiry(cursor, table, row_id, seconds_ago):
    # The expiry is calculated by the database from its own clock
    cursor.execute(
        sql.SQL(
            "UPDATE {} SET "
            "issued_at = LEAST(" + NOW_SQL + ", " + NOW_SQL + " - (%s * interval '1 second')) "
            "- interval '1 hour', "
            "expires_at = " + NOW_SQL + " - (%s * interval '1 second') WHERE id = %s"
        ).format(sql.Identifier(table)),
        (seconds_ago, seconds_ago, row_id),
    )


def make_invitation(cursor, organization_id, admin_id, email, seconds_ago):
    invitation_id, digest = insert_invitation(
        cursor, "member", organization_id, email, "worker", admin_id
    )
    set_expiry(cursor, "invitations", invitation_id, seconds_ago)
    return invitation_id


def make_reset(cursor, identity, seconds_ago):
    now = utc_now()
    cursor.execute(
        "INSERT INTO password_resets (user_id, request_digest, auth_generation, "
        "credential_id, credential_version, issued_at, expires_at) "
        "VALUES (%s, %s, 1, %s, %s, %s, %s) RETURNING id",
        (
            identity["user_id"],
            token_bytes(32),
            identity["credential_id"],
            identity["credential_version"],
            now - timedelta(hours=1),
            now + timedelta(hours=1),
        ),
    )
    reset_id = cursor.fetchone()[0]
    set_expiry(cursor, "password_resets", reset_id, seconds_ago)
    return reset_id


def make_proof(cursor, identity, session_id, seconds_ago):
    now = utc_now()
    cursor.execute(
        "INSERT INTO step_up_proofs (user_id, session_id, purpose, proof_digest, "
        "auth_generation, credential_id, credential_version, issued_at, expires_at) "
        "VALUES (%s, %s, 'mfa-change', %s, 1, %s, %s, %s, %s) RETURNING id",
        (
            identity["user_id"],
            session_id,
            token_bytes(32),
            identity["credential_id"],
            identity["credential_version"],
            now - timedelta(hours=1),
            now + timedelta(hours=1),
        ),
    )
    proof_id = cursor.fetchone()[0]
    set_expiry(cursor, "step_up_proofs", proof_id, seconds_ago)
    return proof_id


def make_session(cursor, user_id, seconds_ago):
    session_id = insert_session(cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)
    cursor.execute(
        "UPDATE sessions SET "
        "created_at = LEAST(" + NOW_SQL + ", " + NOW_SQL + " - (%s * interval '1 second')) "
        "- interval '1 hour', "
        "expires_at = " + NOW_SQL + " - (%s * interval '1 second') WHERE id = %s",
        (seconds_ago, seconds_ago, session_id),
    )
    return session_id


def make_activation(cursor, identity, invitation_id, seconds_ago):
    now = utc_now()
    cursor.execute(
        "INSERT INTO account_activations (user_id, invitation_id, process_digest, "
        "auth_generation, credential_id, credential_version, issued_at, expires_at) "
        "VALUES (%s, %s, %s, 1, %s, %s, %s, %s) RETURNING id",
        (
            identity["user_id"],
            invitation_id,
            token_bytes(32),
            identity["credential_id"],
            identity["credential_version"],
            now - timedelta(hours=1),
            now + timedelta(hours=1),
        ),
    )
    activation_id = cursor.fetchone()[0]
    set_expiry(cursor, "account_activations", activation_id, seconds_ago)
    return activation_id


def ids_of(cursor, table):
    found = []
    for row in rows(cursor, sql.SQL("SELECT id FROM {} ORDER BY id").format(sql.Identifier(table))):
        found.append(row[0])
    return found


# 4. THE RETENTION CLEANUP


def test_the_retention_boundary_is_exact_for_every_kind_and_nothing_else_changes(
    migrated_cursor, runtime_roles
):
    cursor = migrated_cursor
    organization_id, admin_id = new_organization(cursor)
    identity = insert_active_identity(cursor, "boundary.person@example.com", False)
    expected_gone = {"sessions": [], "invitations": [], "password_resets": [], "step_up_proofs": []}
    expected_kept = {"sessions": [], "invitations": [], "password_resets": [], "step_up_proofs": []}

    index = 0
    for name, seconds_ago in AGES:
        index += 1
        session_id = make_session(cursor, identity["user_id"], seconds_ago)
        invitation_id = make_invitation(
            cursor, organization_id, admin_id, "boundary" + str(index) + "@example.com", seconds_ago
        )
        reset_id = make_reset(cursor, identity, seconds_ago)
        proof_id = make_proof(cursor, identity, session_id, seconds_ago)

        # A session goes as soon as it has expired. The three kinds of the
        # lifecycle go only after the retention.
        if seconds_ago > 0:
            expected_gone["sessions"].append(session_id)
        else:
            expected_kept["sessions"].append(session_id)
        if seconds_ago > RETENTION:
            expected_gone["invitations"].append(invitation_id)
            expected_gone["password_resets"].append(reset_id)
            expected_gone["step_up_proofs"].append(proof_id)
        else:
            expected_kept["invitations"].append(invitation_id)
            expected_kept["password_resets"].append(reset_id)
            expected_kept["step_up_proofs"].append(proof_id)

    # A proof of an expired session goes with the session (ON DELETE CASCADE
    # of its foreign key), so it is not expected to stay
    kept_proofs = []
    for proof_id in expected_kept["step_up_proofs"]:
        owner_session = scalar(cursor, "SELECT session_id FROM step_up_proofs WHERE id = %s", (proof_id,))
        if owner_session in expected_kept["sessions"]:
            kept_proofs.append(proof_id)
    before = database_snapshot(cursor)

    totals = run_lifecycle_cleanup(make_connect(runtime_roles))

    assert totals["sessions"] == len(expected_gone["sessions"])
    assert totals["invitations"] == len(expected_gone["invitations"])
    assert totals["password_resets"] == len(expected_gone["password_resets"])
    assert ids_of(cursor, "sessions") == expected_kept["sessions"]
    assert ids_of(cursor, "invitations") == expected_kept["invitations"]
    assert ids_of(cursor, "password_resets") == expected_kept["password_resets"]
    assert ids_of(cursor, "step_up_proofs") == kept_proofs
    # No other table changed: no user, no fence, no credential, no permission
    for table in changed_tables(before, database_snapshot(cursor)):
        assert table in CLEANUP_TABLES


def test_an_activation_decides_what_happens_to_its_invitation(migrated_cursor, runtime_roles):
    cursor = migrated_cursor
    organization_id, admin_id = new_organization(cursor)
    cases = (
        # (name, age of the invitation, age of the activation)
        ("both old", RETENTION + 3600, RETENTION + 3600),
        ("activation young", RETENTION + 3600, RETENTION - 3600),
        ("invitation young", RETENTION - 3600, RETENTION + 3600),
        ("activation open", RETENTION + 3600, -86400),
    )
    made = {}
    index = 0
    for name, invitation_age, activation_age in cases:
        index += 1
        identity = insert_active_identity(cursor, "holder" + str(index) + "@example.com", False)
        invitation_id = make_invitation(
            cursor, organization_id, admin_id, "held" + str(index) + "@example.com", invitation_age
        )
        activation_id = make_activation(cursor, identity, invitation_id, activation_age)
        cursor.execute(
            "INSERT INTO account_activation_completions (activation_id) VALUES (%s)",
            (activation_id,),
        )
        made[name] = (invitation_id, activation_id)

    totals = run_lifecycle_cleanup(make_connect(runtime_roles))

    kept_invitations = ids_of(cursor, "invitations")
    kept_activations = ids_of(cursor, "account_activations")
    # Both old: both go. Everything else keeps its activation, and an
    # invitation that an activation refers to is never removed.
    assert made["both old"][0] not in kept_invitations
    assert made["both old"][1] not in kept_activations
    assert made["activation young"][0] in kept_invitations
    assert made["activation young"][1] in kept_activations
    assert made["invitation young"][0] in kept_invitations
    assert made["invitation young"][1] not in kept_activations
    assert made["activation open"][0] in kept_invitations
    assert made["activation open"][1] in kept_activations
    assert totals["invitations"] == 1
    assert totals["account_activations"] == 2
    # The markers follow their activation, never more and never less
    assert scalar(cursor, "SELECT COUNT(*) FROM account_activation_completions") == 2


def test_the_markers_of_kept_invitations_stay_and_those_of_removed_ones_go(
    migrated_cursor, runtime_roles
):
    cursor = migrated_cursor
    organization_id, admin_id = new_organization(cursor)
    first_user = insert_user(cursor, "marker.one@example.com")
    second_user = insert_user(cursor, "marker.two@example.com")
    young_used = make_invitation(cursor, organization_id, admin_id, "m1@example.com", RETENTION - 3600)
    old_used = make_invitation(cursor, organization_id, admin_id, "m2@example.com", RETENTION + 3600)
    young_revoked = make_invitation(cursor, organization_id, admin_id, "m3@example.com", 5)
    old_revoked = make_invitation(cursor, organization_id, admin_id, "m4@example.com", RETENTION + 3600)
    open_revoked = make_invitation(cursor, organization_id, admin_id, "m5@example.com", -86400)
    cursor.execute(
        "INSERT INTO invitation_consumptions (invitation_id, user_id, mode) "
        "VALUES (%s, %s, 'acceptance'), (%s, %s, 'acceptance')",
        (young_used, first_user, old_used, second_user),
    )
    for invitation_id in (young_revoked, old_revoked, open_revoked):
        cursor.execute(
            "INSERT INTO invitation_revocations (invitation_id, reason) VALUES (%s, 'revoked')",
            (invitation_id,),
        )

    run_lifecycle_cleanup(make_connect(runtime_roles))

    # A revoked invitation that has not expired is not removed early, so its
    # revocation (and the consumption of a used one) stays as evidence
    assert ids_of(cursor, "invitations") == [young_used, young_revoked, open_revoked]
    consumed = rows(cursor, "SELECT invitation_id FROM invitation_consumptions ORDER BY 1")
    revoked = rows(cursor, "SELECT invitation_id FROM invitation_revocations ORDER BY 1")
    assert consumed == [(young_used,)]
    assert revoked == [(young_revoked,), (open_revoked,)]


def test_two_cleanup_runs_at_the_same_moment_remove_each_row_exactly_once(
    migrated_cursor, runtime_roles
):
    cursor = migrated_cursor
    organization_id, admin_id = new_organization(cursor)
    total = 12
    for index in range(total):
        make_invitation(
            cursor, organization_id, admin_id, "twin" + str(index) + "@example.com", RETENTION + 3600
        )
    keeper = make_invitation(cursor, organization_id, admin_id, "keeper@example.com", -86400)
    connect = make_connect(runtime_roles)

    first_run = RunAction(connect)
    second_run = RunAction(connect)
    results = run_threads([first_run, second_run])

    removed = results[0]["invitations"] + results[1]["invitations"]
    assert removed == total
    assert ids_of(cursor, "invitations") == [keeper]


class RunAction:
    # One cleanup run with a small batch, for a thread
    def __init__(self, connect):
        self.connect = connect

    def __call__(self):
        return run_lifecycle_cleanup(self.connect, batch_limit=5)


def test_a_run_that_stops_at_its_bound_removes_nothing_that_it_should_keep(
    migrated_cursor, runtime_roles
):
    cursor = migrated_cursor
    organization_id, admin_id = new_organization(cursor)
    for index in range(8):
        make_invitation(
            cursor, organization_id, admin_id, "bound" + str(index) + "@example.com", RETENTION + 3600
        )
    young = make_invitation(cursor, organization_id, admin_id, "young@example.com", RETENTION - 3600)
    fresh = make_invitation(cursor, organization_id, admin_id, "fresh@example.com", -86400)

    first = run_lifecycle_cleanup(make_connect(runtime_roles), batch_limit=3, max_rounds=2)

    assert first["invitations"] == 6
    assert first["rounds"] == 2
    remaining = ids_of(cursor, "invitations")
    assert len(remaining) == 4
    assert young in remaining
    assert fresh in remaining


MAINTENANCE_ATTACKS = (
    ("read an address", "SELECT email FROM invitations"),
    ("read a token digest", "SELECT token_digest FROM invitations"),
    ("read an account", "SELECT email FROM users"),
    ("read a recovery digest", "SELECT code_digest FROM mfa_recovery_codes"),
    ("change an expiry", "UPDATE invitations SET expires_at = expires_at + interval '1 year'"),
    ("extend a session", "UPDATE sessions SET expires_at = expires_at + interval '1 year'"),
    ("create an invitation", "INSERT INTO invitations DEFAULT VALUES"),
    ("create a session", "INSERT INTO sessions DEFAULT VALUES"),
    ("remove a consumption", "DELETE FROM invitation_consumptions"),
    ("remove a revocation", "DELETE FROM invitation_revocations"),
    ("remove a completion", "DELETE FROM account_activation_completions"),
    ("remove a reset marker", "DELETE FROM password_reset_consumptions"),
    ("remove a proof marker", "DELETE FROM step_up_proof_consumptions"),
    ("remove a recovery revocation", "DELETE FROM mfa_recovery_set_revocations"),
    ("remove a code marker", "DELETE FROM mfa_recovery_code_consumptions"),
    ("remove an account", "DELETE FROM users"),
    ("remove a credential", "DELETE FROM password_credentials"),
    ("remove a fence", "DELETE FROM account_fences"),
    ("remove a platform permission", "DELETE FROM platform_permissions"),
    ("truncate an invitation table", "TRUNCATE invitations"),
)


def test_the_maintenance_account_reaches_nothing_but_the_end_times_and_its_deletes(
    runtime_roles,
):
    owner, create_role = runtime_roles
    role, connect = create_role("auth_maintenance")
    connection = connect()
    connection.autocommit = True
    failures = []
    try:
        for label, statement in MAINTENANCE_ATTACKS:
            outcome = run(connection, statement)
            if outcome != "denied":
                failures.append(label + ": " + outcome)
    finally:
        connection.close()

    assert failures == []


# 5. THE ACTIVATION ACCOUNT AND AN ACTIVE IDENTITY


ACTIVE_INSERTS = (
    (
        "active flag",
        "INSERT INTO users (email, display_name, role, is_active) "
        "VALUES ('direct.one@example.com', 'Direct', 'worker', TRUE)",
        (),
    ),
    (
        "lifecycle state",
        "INSERT INTO users (email, display_name, role, lifecycle_state) "
        "VALUES ('direct.two@example.com', 'Direct', 'worker', 'active')",
        (),
    ),
    (
        "both",
        "INSERT INTO users (email, display_name, role, is_active, lifecycle_state) "
        "VALUES ('direct.three@example.com', 'Direct', 'worker', TRUE, 'active')",
        (),
    ),
)


def test_no_account_can_insert_an_identity_that_is_active_or_names_its_state(
    migrated_cursor, runtime_roles, app_database
):
    connections = open_connections(runtime_roles, app_database)
    try:
        failures = find_failures(connections, ACTIVE_INSERTS)
    finally:
        close_all(connections)

    assert failures == []
    # The pattern is a bind parameter: a literal "%" in the SQL text would be
    # read by psycopg as a placeholder.
    assert scalar(
        migrated_cursor, "SELECT COUNT(*) FROM users WHERE email LIKE %s", ("direct.%",)
    ) == 0


def test_the_activation_account_can_insert_no_identity_at_all(migrated_cursor, runtime_roles):
    # SEC-V1-04D-R1B: the activation account lost its last INSERT privilege on
    # users (an uncommitted insert could reserve an address and queue
    # everything behind it). Even the plain pending insert of the former
    # grant is refused with 42501, and no row exists afterwards.
    owner, create_role = runtime_roles
    role, connect = create_role("activation")
    users_before = scalar(migrated_cursor, "SELECT COUNT(*) FROM users")
    connection = connect()
    connection.autocommit = True
    try:
        outcome = run(
            connection,
            "INSERT INTO users (email, display_name, role) "
            "VALUES ('pending.default@example.com', 'Pending', 'worker')",
        )
    finally:
        connection.close()

    assert outcome == "denied"
    assert scalar(migrated_cursor, "SELECT COUNT(*) FROM users") == users_before
    assert scalar(
        migrated_cursor,
        "SELECT COUNT(*) FROM users WHERE email = 'pending.default@example.com'",
    ) == 0


def test_the_activation_account_cannot_make_an_identity_active_by_a_plain_update(
    migrated_cursor, runtime_roles
):
    # The activation account cannot insert an identity (the test above), and it
    # has no UPDATE privilege on users either: only the definer functions write
    # the state columns. A pending identity (a historical row of an older
    # installation, seeded by the owner as an authorized fixture) therefore
    # cannot be made active in one statement, without a credential, an
    # authenticator or a completed activation. The database refuses it by
    # privilege (42501).
    owner, create_role = runtime_roles
    role, connect = create_role("activation")
    migrated_cursor.execute(
        "INSERT INTO users (email, display_name, role) "
        "VALUES ('two.step@example.com', 'Two step', 'worker')"
    )
    connection = connect()
    connection.autocommit = True
    try:
        insert_outcome = run(
            connection,
            "INSERT INTO users (email, display_name, role) "
            "VALUES ('two.step.second@example.com', 'Two step', 'worker')",
        )
        outcome = run(
            connection,
            "UPDATE users SET is_active = TRUE, lifecycle_state = 'active' "
            "WHERE email = 'two.step@example.com'",
        )
    finally:
        connection.close()

    assert insert_outcome == "denied"
    assert outcome == "denied"
    assert scalar(
        migrated_cursor,
        "SELECT COUNT(*) FROM users WHERE email = 'two.step@example.com' AND is_active",
    ) == 0
    assert scalar(
        migrated_cursor, "SELECT COUNT(*) FROM users WHERE email = 'two.step.second@example.com'"
    ) == 0


def test_the_activation_account_cannot_revive_a_deactivated_identity_by_a_plain_update(
    migrated_cursor, runtime_roles
):
    # Only the operator command reactivate-account may bring a deactivated
    # identity back. The activation account has no UPDATE privilege on users,
    # so the database itself refuses this transition.
    owner, create_role = runtime_roles
    gone = insert_user(migrated_cursor, "deactivated.revive@example.com", "worker", False)
    role, connect = create_role("activation")
    connection = connect()
    connection.autocommit = True
    try:
        outcome = run(
            connection,
            "UPDATE users SET is_active = TRUE, lifecycle_state = 'active' WHERE id = "
            + str(gone),
        )
    finally:
        connection.close()

    assert outcome != "allowed"
    migrated_cursor.execute("SELECT lifecycle_state, is_active FROM users WHERE id = %s", (gone,))
    assert migrated_cursor.fetchone() == ("deactivated", False)
