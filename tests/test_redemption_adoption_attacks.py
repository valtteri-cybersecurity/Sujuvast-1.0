"""Independent attack test of finding F-04B (SEC-V1-04B, database level).

Written by the test engineer who did not write the implementation. It uses the
REAL activation account, the REAL application account and the REAL definer
function carelog_definer.redeem_invitation on a disposable PostgreSQL test
database. A test that fails here shows a real weakness: do not weaken it.

The inert identity. Design 20.1 (A1) once kept one write of the activation
account outside the definer functions: INSERT INTO users (email, display_name,
role). SEC-V1-04D-R1B removed that grant (the address-reservation attack: an
uncommitted insert held an address and the lock chains behind it). The
activation account can no longer insert any users row. A pending, inactive row
of an address with no account fence, no generation (account_auth_state), no
credential and no process can therefore exist only as a HISTORICAL row left by
an older installation, which the redemption still adopts and resets. The tests
seed such a row as the table owner, standing in for that older installation.
The F-04B attack stays reachable through it: the attacker holds the activation
credential and a raw dead token, and the row is already there.

Finding F-04B. The lock phase of redeem_invitation (v024, before the one
evidence statement) once inserted an account fence and generation 1 for every
pending users row of the invitation address whose token digest matched, before
the evidence decided anything. Since SEC-V1-04D-R2 there are no adoption
statements any more: the adoption is part of the ONE decision statement (the
CTEs adopted_fence and adopted_generation, rooted in the restart of the row),
so a refused call never adopts, and an adopted row ends with the generations 1
and 2 and a process bound to 2. The fence of an adopted row starts at its
initial version 0, because the statement that bumps an existing fence runs
before the decision statement. Design 20.2 promises that a refused call leaves
nothing but bumped lock counters (fence, guard, organization security_version),
and that "a caller that commits after a NULL gains nothing". The attacker here
holds the activation credential and a raw token that is already dead (an old
invitation mail): the invitation is expired or revoked, or the caller sends a
process lifetime outside the bounds of the function. It calls the function
directly and COMMITS after the NULL answer.

Which assertions confirm F-04B and which are regression guards:

- CONFIRMS F-04B: in test_a_refused_redemption_leaves_no_adoption_row_of_an_inert_identity
  the assertion on adoption_rows (no account_fences row and no
  account_auth_state row of the inert identity after the committed refusal).
- REGRESSION GUARDS (they hold on the current code and must keep holding after
  the fix): the refusal itself, no consumption marker, no activation process,
  no credential, the users row unchanged, the platform guard raised by exactly
  one (since SEC-V1-04D-R1 a redemption of either kind writes the guard in its
  first statement as soon as the token digest matches an invitation), and the
  organization security_version raised by exactly one (the lock of design 5.1
  step 2 that the token digest reaches). The whole-database comparison
  (changed_tables) also fails while F-04B is open, after the precise check.
- POSITIVE CONTROL: test_the_same_inert_identity_is_adopted_by_a_valid_redemption.
  The same arrangement with a usable invitation adopts the inert row (its fence
  and its generation appear), so the negative assertions are not vacuous.
- The "consumed" case cannot have an inert identity (see the comment above
  test_a_refused_redemption_of_a_consumed_invitation_bumps_only_counters). That
  test is a regression guard of the consumed case in the only shape the schema
  allows, and it shows the reason by an executable fact.

The service path (carelog/security/account_activation.py) refuses an expired,
revoked or consumed invitation by its Python lookup before the function is
called, and rolls a NULL answer back (session_service._run_transaction), so
the attack needs the direct call. An invalid lifetime cannot come from the
service at all: LifecyclePolicy keeps it between 5 minutes and 2 hours.

All data is synthetic.
"""

import pytest

from carelog.database import postgres_permissions
from carelog.database.repositories.call_redeem_invitation import call_redeem_invitation
from carelog.database.repositories.insert_member_invitation import insert_member_invitation
from carelog.database.repositories.revoke_member_invitation import revoke_member_invitation
from carelog.security.lifecycle_policy import MAX_PROCESS_LIFETIME
from carelog.security.tokens import decode_token
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from tests.legacy_activation_matrix import LEGACY_ACTIVATION
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.test_account_lifecycle_repositories import insert_inert_pending_row
from tests.test_account_lifecycle_repositories import new_organization
from tests.test_account_lifecycle_repositories import rows
from tests.test_account_lifecycle_repositories import scalar
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_lifecycle_privileges import run
from tests.test_postgres_permissions import app_database
from tests.test_postgres_permissions import get_table_owner

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, runtime_roles)

# The address of the invitation, and the spelling and values of the
# historical inert row
INVITED_EMAIL = "inert.target@example.com"
SQUATTED_SPELLING = "Inert.Target@Example.com"
SQUATTER_NAME = "Squatter"
SQUATTER_ROLE = "admin"

# What the attacker sends to the definer function
REDEEMER_NAME = "Direct Caller"
VERIFIER = "$argon2id$v=19$m=65536,t=3,p=4$test-only-salt$test-only-hash"
VALID_LIFETIME = 3600

# The lifetime of the invitation as the application issues it, in seconds
INVITATION_LIFETIME = 72 * 3600

# The bounds of p_lifetime_seconds in redeem_invitation: at least 1 second and
# at most MAX_PROCESS_LIFETIME (design 20.11). One step outside each bound.
LIFETIME_ZERO = 0
LIFETIME_TOO_LONG = int(MAX_PROCESS_LIFETIME.total_seconds()) + 1

REFUSED_CASES = ["expired", "revoked", "lifetime_zero", "lifetime_too_long"]

# What the inert identity must still have after a refused call
NO_ADOPTION = {"account_fences": [], "account_auth_state": []}


# HELPERS


def run_as(connect, function, *arguments):
    # One transaction of a real account: the repository runs and the
    # transaction is COMMITTED when it returns, also after a NULL answer, as
    # a holder of a stolen credential would do.
    connection = connect()
    try:
        with connection.cursor() as role_cursor:
            result = function(role_cursor, *arguments)
        connection.commit()
    finally:
        connection.close()
    return result


def expire_on_the_database_clock(cursor, invitation_id):
    # The function compares the expiry with the database clock, which a test
    # cannot move forward. The owner moves the invitation ten days into the
    # past instead; its lifetime (expires_at - issued_at) stays the same.
    cursor.execute(
        "UPDATE invitations SET issued_at = issued_at - interval '10 days', "
        "expires_at = expires_at - interval '10 days' WHERE id = %s",
        (invitation_id,),
    )


def invitation_state(cursor, invitation_id):
    # (expired on the database clock, revocation markers, consumption markers)
    return rows(
        cursor,
        "SELECT i.expires_at <= (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'), "
        "(SELECT COUNT(*) FROM invitation_revocations AS r WHERE r.invitation_id = i.id), "
        "(SELECT COUNT(*) FROM invitation_consumptions AS c WHERE c.invitation_id = i.id) "
        "FROM invitations AS i WHERE i.id = %s",
        (invitation_id,),
    )[0]


def adoption_rows(cursor, user_id):
    # The two rows that an adoption gives a pending users row
    return {
        "account_fences": rows(
            cursor,
            "SELECT user_id, fence_version FROM account_fences WHERE user_id = %s",
            (user_id,),
        ),
        "account_auth_state": rows(
            cursor,
            "SELECT user_id, auth_generation FROM account_auth_state "
            "WHERE user_id = %s ORDER BY auth_generation",
            (user_id,),
        ),
    }


def users_row(cursor, user_id):
    return rows(
        cursor,
        "SELECT id, email, display_name, role, is_active, lifecycle_state, "
        "created_at, updated_at FROM users WHERE id = %s",
        (user_id,),
    )


def organization_row(cursor, organization_id):
    return rows(
        cursor,
        "SELECT id, name, is_active, security_version FROM organizations WHERE id = %s",
        (organization_id,),
    )[0]


def guard_rows(cursor):
    return rows(cursor, "SELECT id, guard_version FROM platform_guard ORDER BY id")


def bumped_guard_rows(guard_before):
    # The guard rows after one call that reached the guard: every version is
    # one higher (SEC-V1-04D-R1: a redemption of either kind writes the guard
    # first)
    bumped = []
    for row in guard_before:
        bumped.append((row[0], row[1] + 1))
    return bumped


def consumption_rows(cursor, invitation_id, user_id):
    return rows(
        cursor,
        "SELECT invitation_id, user_id, mode FROM invitation_consumptions "
        "WHERE invitation_id = %s OR user_id = %s ORDER BY id",
        (invitation_id, user_id),
    )


def process_rows(cursor, invitation_id, user_id):
    return rows(
        cursor,
        "SELECT id, user_id, invitation_id, auth_generation FROM account_activations "
        "WHERE invitation_id = %s OR user_id = %s ORDER BY id",
        (invitation_id, user_id),
    )


def credential_rows(cursor, user_id):
    return rows(
        cursor,
        "SELECT id, version, verifier_format FROM password_credentials WHERE user_id = %s",
        (user_id,),
    )


def arrange_invitation(cursor, runtime_roles, app_database):
    # A real member invitation: the application account issues it with the
    # digest of a real token (tokens.hash_token, purpose "invitation"), as the
    # issue service does, and the expiry comes from the database clock. The
    # raw token is what the invitation mail carries.
    owner, create_role = runtime_roles
    app_cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    role, connect_activation = create_role(LEGACY_ACTIVATION)

    organization_id, admin_id = new_organization(cursor)
    token = generate_token()
    invitation_id = run_as(
        connect_as_app,
        insert_member_invitation,
        organization_id,
        INVITED_EMAIL,
        "worker",
        admin_id,
        hash_token(token, purpose="invitation"),
        INVITATION_LIFETIME,
    )
    return {
        "connect_as_app": connect_as_app,
        "connect_activation": connect_activation,
        "organization_id": organization_id,
        "admin_id": admin_id,
        "invitation_id": invitation_id,
        "token": token,
    }


def seed_the_historical_inert_row(cursor, setting):
    # A row of an older installation, written by the table owner: the
    # activation account of that installation could insert the three columns
    # of a users row, and the current one cannot (SEC-V1-04D-R1B). The
    # spelling, the name and the role are the ones that such an attacker chose.
    # lifecycle_state and is_active come from the column defaults. Returns the
    # id of the row.
    insert_inert_pending_row(cursor, SQUATTED_SPELLING, SQUATTER_NAME, SQUATTER_ROLE)
    inert_id = scalar(cursor, "SELECT id FROM users WHERE lower(email) = %s", (INVITED_EMAIL,))

    # It is inert: pending, inactive, no fence, no generation, no credential
    assert rows(
        cursor,
        "SELECT email, display_name, role, is_active, lifecycle_state FROM users WHERE id = %s",
        (inert_id,),
    ) == [(SQUATTED_SPELLING, SQUATTER_NAME, SQUATTER_ROLE, False, "pending")]
    assert adoption_rows(cursor, inert_id) == NO_ADOPTION
    assert credential_rows(cursor, inert_id) == []
    return inert_id


def redeem_as_attacker(setting, lifetime_seconds):
    # The raw token sent straight to carelog_definer.redeem_invitation as the
    # real activation account, without any Python check, and committed.
    process_digest = hash_token(generate_token(), purpose="activation")
    return run_as(
        setting["connect_activation"],
        call_redeem_invitation,
        decode_token(setting["token"]),
        REDEEMER_NAME,
        VERIFIER,
        process_digest,
        lifetime_seconds,
    )


def make_refused(cursor, setting, case):
    # Puts the invitation into the refused state of the case and returns the
    # lifetime that the attacker sends
    invitation_id = setting["invitation_id"]

    if case == "expired":
        expire_on_the_database_clock(cursor, invitation_id)
        assert invitation_state(cursor, invitation_id) == (True, 0, 0)
        return VALID_LIFETIME

    if case == "revoked":
        # The real revocation of the application account
        revoked = run_as(
            setting["connect_as_app"],
            revoke_member_invitation,
            setting["organization_id"],
            invitation_id,
            setting["admin_id"],
        )
        assert revoked is True
        assert invitation_state(cursor, invitation_id) == (False, 1, 0)
        return VALID_LIFETIME

    # The invitation stays open; only the lifetime of the call is out of bounds
    assert invitation_state(cursor, invitation_id) == (False, 0, 0)
    if case == "lifetime_zero":
        return LIFETIME_ZERO
    if case == "lifetime_too_long":
        return LIFETIME_TOO_LONG
    raise AssertionError("unknown case " + case)


# F-04B: A REFUSED REDEMPTION AND AN INERT IDENTITY


@pytest.mark.parametrize("case", REFUSED_CASES)
def test_a_refused_redemption_leaves_no_adoption_row_of_an_inert_identity(
    migrated_cursor, runtime_roles, app_database, case
):
    # Arrange
    cursor = migrated_cursor
    setting = arrange_invitation(cursor, runtime_roles, app_database)
    inert_id = seed_the_historical_inert_row(cursor, setting)
    lifetime_seconds = make_refused(cursor, setting, case)
    invitation_id = setting["invitation_id"]
    organization_id = setting["organization_id"]

    users_before = users_row(cursor, inert_id)
    organization_before = organization_row(cursor, organization_id)
    guard_before = guard_rows(cursor)
    snapshot_before = database_snapshot(cursor)

    # Act: the attacker calls the function and commits its answer
    result = redeem_as_attacker(setting, lifetime_seconds)

    # Assert
    # Regression guard: the call is refused (NULL, the uniform refusal)
    assert result is None

    # CONFIRMS F-04B: a committed refusal must not adopt the inert identity.
    # Design 20.2 allows a refused call nothing but bumped lock counters, and
    # the inert row had no fence to bump.
    assert adoption_rows(cursor, inert_id) == NO_ADOPTION, (
        "F-04B: the refused redemption committed adoption rows "
        "(account_fences, account_auth_state) of the inert identity"
    )

    # Regression guards: no evidence row, and the identity is unchanged
    assert consumption_rows(cursor, invitation_id, inert_id) == []
    assert process_rows(cursor, invitation_id, inert_id) == []
    assert credential_rows(cursor, inert_id) == []
    assert users_row(cursor, inert_id) == users_before

    # Regression guards: only the lock counters that this token reaches moved.
    # The platform guard is one higher (design 5.1 step 1, both kinds since
    # SEC-V1-04D-R1), and a member invitation also locks its organization row
    # (design 5.1 step 2), so its security_version is one higher. The bumps
    # also show that the digest of the token matched, so the lock statements
    # did run and the decision statement was reached and refused: its
    # adoption is part of that statement, so nothing was adopted.
    expected_organization = (
        organization_before[0],
        organization_before[1],
        organization_before[2],
        organization_before[3] + 1,
    )
    assert organization_row(cursor, organization_id) == expected_organization
    assert guard_rows(cursor) == bumped_guard_rows(guard_before)

    # Regression guard: no other table of the database changed at all
    assert changed_tables(snapshot_before, database_snapshot(cursor)) == [
        "organizations",
        "platform_guard",
    ]


def test_the_same_inert_identity_is_adopted_by_a_valid_redemption(
    migrated_cursor, runtime_roles, app_database
):
    # POSITIVE CONTROL of the test above: the same invitation, the same inert
    # row, the same caller and the same committed call, but the invitation is
    # open and the lifetime is valid. The row is adopted: its fence and its
    # generation appear. So the empty rows above come from the refusal, and
    # not from an address, a token or a call that never reaches the row.
    cursor = migrated_cursor
    setting = arrange_invitation(cursor, runtime_roles, app_database)
    inert_id = seed_the_historical_inert_row(cursor, setting)
    assert invitation_state(cursor, setting["invitation_id"]) == (False, 0, 0)
    users_count = scalar(cursor, "SELECT COUNT(*) FROM users")

    activation_id = redeem_as_attacker(setting, VALID_LIFETIME)

    assert activation_id is not None
    adopted = adoption_rows(cursor, inert_id)
    # The fence exists (its version is not part of this control)
    assert len(adopted["account_fences"]) == 1
    assert adopted["account_fences"][0][0] == inert_id
    # Generation 1 (adopted) and generation 2 (the restart for the process)
    assert adopted["account_auth_state"] == [(inert_id, 1), (inert_id, 2)]
    newest_generation = adopted["account_auth_state"][-1][1]
    assert newest_generation == 2
    # The process belongs to the adopted row and to its newest generation
    assert process_rows(cursor, setting["invitation_id"], inert_id) == [
        (activation_id, inert_id, setting["invitation_id"], newest_generation)
    ]
    assert consumption_rows(cursor, setting["invitation_id"], inert_id) == [
        (setting["invitation_id"], inert_id, "redemption")
    ]
    # Adopted, not replaced: the same row, reset to the values of the redemption
    assert scalar(cursor, "SELECT COUNT(*) FROM users") == users_count
    assert rows(
        cursor,
        "SELECT email, display_name, role, is_active, lifecycle_state FROM users WHERE id = %s",
        (inert_id,),
    ) == [(INVITED_EMAIL, REDEEMER_NAME, "worker", False, "pending")]


# THE CONSUMED CASE
#
# A consumed invitation and an inert identity of its address cannot exist
# together, so the consumed case is not a case of the test above:
#
# - users has a unique index on lower(email) (v001): an address has at most
#   one users row;
# - a consumption marker is written only by redeem_invitation, for the users
#   row of the address that the same statement fences and gives a generation
#   (new_fence, or the adoption of the decision statement), and by accept_invitation,
#   only for an ACTIVE identity of the address that has a fence. The
#   activation account cannot insert a marker itself (design 20.4);
# - no account may delete a fence, a generation or a users row (no DELETE
#   grant, ON DELETE RESTRICT), and no code path changes users.email to
#   another address (the definer only rewrites it to the same key).
#
# So once the invitation is consumed, the only row of its address already has
# a fence and a generation. Since SEC-V1-04D-R1B the activation account cannot
# insert any users row (42501, before the unique index is even consulted), and
# the unique index still refuses a second row of the address even for the
# table owner (23505). A consumption marker that points to another identity
# could be written only by the table owner, which would fake the case. The
# test below shows both refusals and guards the consumed refusal in its real
# shape.


def test_a_refused_redemption_of_a_consumed_invitation_bumps_only_counters(
    migrated_cursor, runtime_roles, app_database
):
    # Regression guard (passes on the current code)
    cursor = migrated_cursor
    setting = arrange_invitation(cursor, runtime_roles, app_database)
    identity_id = seed_the_historical_inert_row(cursor, setting)
    invitation_id = setting["invitation_id"]
    organization_id = setting["organization_id"]
    assert redeem_as_attacker(setting, VALID_LIFETIME) is not None
    assert invitation_state(cursor, invitation_id) == (False, 0, 1)

    # No second, inert row of the address can be inserted: the activation
    # account has no INSERT privilege on users any more (42501), and the
    # unique index of the lower case address refuses it for anyone else
    connection = setting["connect_activation"]()
    connection.autocommit = True
    try:
        outcome = run(
            connection,
            "INSERT INTO users (email, display_name, role) "
            "VALUES ('INERT.TARGET@example.com', 'Second squatter', 'admin')",
        )
    finally:
        connection.close()
    assert outcome == "denied"
    assert run(
        cursor.connection,
        "INSERT INTO users (email, display_name, role) "
        "VALUES ('INERT.TARGET@example.com', 'Second squatter', 'admin')",
    ) == "error 23505"

    adoption_before = adoption_rows(cursor, identity_id)
    users_before = users_row(cursor, identity_id)
    credential_before = credential_rows(cursor, identity_id)
    consumptions_before = consumption_rows(cursor, invitation_id, identity_id)
    processes_before = process_rows(cursor, invitation_id, identity_id)
    organization_before = organization_row(cursor, organization_id)
    guard_before = guard_rows(cursor)
    snapshot_before = database_snapshot(cursor)

    result = redeem_as_attacker(setting, VALID_LIFETIME)

    assert result is None
    # The pending identity of the address: its fence is one higher (an allowed
    # lock counter), and nothing else of it changed
    assert len(adoption_before["account_fences"]) == 1
    expected_fence = [(identity_id, adoption_before["account_fences"][0][1] + 1)]
    after = adoption_rows(cursor, identity_id)
    assert after["account_fences"] == expected_fence
    assert after["account_auth_state"] == adoption_before["account_auth_state"]
    assert users_row(cursor, identity_id) == users_before
    assert credential_rows(cursor, identity_id) == credential_before
    assert consumption_rows(cursor, invitation_id, identity_id) == consumptions_before
    assert process_rows(cursor, invitation_id, identity_id) == processes_before
    expected_organization = (
        organization_before[0],
        organization_before[1],
        organization_before[2],
        organization_before[3] + 1,
    )
    assert organization_row(cursor, organization_id) == expected_organization
    assert guard_rows(cursor) == bumped_guard_rows(guard_before)
    assert changed_tables(snapshot_before, database_snapshot(cursor)) == [
        "account_fences",
        "organizations",
        "platform_guard",
    ]
