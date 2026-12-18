"""F36 (DSQL-LIVE-03R): one cleanup transaction stays below 3,000 rows.

Aurora DSQL allows at most 3,000 changed rows per transaction, and rows
removed by ON DELETE CASCADE are taken to count until probe T-LIM-01 shows
otherwise. These unit tests need no database: they pin the caps, the worst
case of each round and the order of the statements. The behaviour on
PostgreSQL is covered by tests/test_mfa_flow.py and
tests/test_account_lifecycle_repositories.py.
"""

from datetime import datetime

import pytest

from carelog.database.repositories import delete_expired_auth_records as auth_records
from carelog.database.repositories import delete_expired_lifecycle_records as lifecycle_records
from carelog.database.repositories import delete_expired_mfa_records as mfa_records
from carelog.security import lifecycle_maintenance
from carelog.security.mfa_policy import MAX_PENDING_ENROLLMENTS
from carelog.security.mfa_policy import MAX_PURGE_BATCH
from carelog.security.mfa_policy import MAX_RECOVERY_CODE_COUNT

DSQL_ROW_LIMIT = 3000
CUTOFF = datetime(2026, 12, 13, 12, 0)


class RecordingCursor:
    # Keeps every statement, sends nothing, answers with zero rows
    def __init__(self):
        self.statements = []
        self.rowcount = 0

    def execute(self, query, parameters=()):
        self.statements.append((" ".join(query.split()), parameters))


def limits_of(cursor):
    limits = []
    for query, parameters in cursor.statements:
        limits.append(parameters[-1])
    return limits


# THE WORST CASE OF ONE TRANSACTION


def test_one_mfa_purge_stays_below_the_row_limit_at_the_largest_batch():
    recovery_set_rows = 2 + 2 * MAX_RECOVERY_CODE_COUNT
    worst = (
        mfa_records.TOTP_STEP_LIMIT * 1
        + mfa_records.CHALLENGE_LIMIT * 2
        + mfa_records.AUTHENTICATOR_LIMIT * 4 * 2
        + mfa_records.RECOVERY_SET_LIMIT * recovery_set_rows
    )
    assert worst == mfa_records.MAX_ROWS_PER_CALL
    assert worst < DSQL_ROW_LIMIT


def test_one_lifecycle_round_stays_below_the_row_limit_at_the_largest_batch():
    activation_rows = 2 + 1 + MAX_PENDING_ENROLLMENTS
    worst = (
        auth_records.STEP_UP_DRAIN_LIMIT * 2
        + auth_records.SESSION_LIMIT * 2
        + auth_records.ONE_TIME_TOKEN_LIMIT * 2
        + lifecycle_records.ACTIVATION_LIMIT * activation_rows
        + lifecycle_records.INVITATION_LIMIT * 3
        + lifecycle_records.PASSWORD_RESET_LIMIT * 2
        + lifecycle_records.STEP_UP_PROOF_LIMIT * 2
    )
    assert worst == 2300
    assert worst < DSQL_ROW_LIMIT


# THE CAPS ARE APPLIED; THE BATCH SIZE ONLY LOWERS THEM


def test_the_mfa_purge_caps_every_kind_at_the_largest_batch():
    cursor = RecordingCursor()
    mfa_records.delete_expired_mfa_records(cursor, CUTOFF, MAX_PURGE_BATCH)
    assert limits_of(cursor) == [1000, 150, 100, 100, 10]


def test_a_small_mfa_batch_is_used_as_it_is():
    cursor = RecordingCursor()
    mfa_records.delete_expired_mfa_records(cursor, CUTOFF, 5)
    assert limits_of(cursor) == [5, 5, 5, 5, 5]


def test_the_auth_cleanup_caps_every_kind_at_the_largest_batch():
    cursor = RecordingCursor()
    auth_records.delete_expired_auth_records(cursor, lifecycle_maintenance.MAX_BATCH_LIMIT)
    assert limits_of(cursor) == [250, 150, 150]


def test_the_lifecycle_cleanup_caps_every_kind_at_the_largest_batch():
    cursor = RecordingCursor()
    lifecycle_records.delete_expired_lifecycle_records(
        cursor, CUTOFF, lifecycle_maintenance.MAX_BATCH_LIMIT
    )
    assert limits_of(cursor) == [50, 100, 150, 150]


# CHILD ROWS FIRST, AND ONLY OF PARENTS THAT ARE REMOVED


def test_the_totp_steps_go_first_and_only_for_removable_authenticators():
    cursor = RecordingCursor()
    mfa_records.delete_expired_mfa_records(cursor, CUTOFF, 10)
    first = cursor.statements[0][0]
    assert first.startswith("DELETE FROM mfa_totp_steps")
    # The two conditions of the authenticator deletes: an expired enrollment
    # that was never activated, or a revocation before the cutoff
    assert "a.enrollment_expires_at < %s AND NOT EXISTS ( SELECT 1 FROM mfa_authenticator_activations" in first
    assert "OR EXISTS ( SELECT 1 FROM mfa_authenticator_revocations AS r" in first
    assert "r.revoked_at < %s" in first
    assert cursor.statements[0][1] == (CUTOFF, CUTOFF, 10)


def test_an_authenticator_is_removed_only_without_steps():
    cursor = RecordingCursor()
    mfa_records.delete_expired_mfa_records(cursor, CUTOFF, 10)
    authenticator_deletes = 0
    for query, parameters in cursor.statements:
        if query.startswith("DELETE FROM mfa_authenticators"):
            authenticator_deletes += 1
            assert "NOT EXISTS ( SELECT 1 FROM mfa_totp_steps AS s WHERE s.authenticator_id = a.id )" in query
    assert authenticator_deletes == 2


def test_the_proofs_of_expired_sessions_go_first_and_a_session_waits_for_them():
    cursor = RecordingCursor()
    auth_records.delete_expired_auth_records(cursor, 10)
    first = cursor.statements[0][0]
    second = cursor.statements[1][0]
    assert first.startswith("DELETE FROM step_up_proofs")
    assert "s.expires_at <= (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')" in first
    assert second.startswith("DELETE FROM sessions")
    assert "NOT EXISTS ( SELECT 1 FROM step_up_proofs AS p WHERE p.session_id = s.id )" in second


# THE CLEANUP RUN CONTINUES WHILE A KIND REACHED ITS CAP


@pytest.mark.parametrize("kind", lifecycle_maintenance.CLEANUP_KINDS)
def test_a_kind_at_its_cap_runs_another_round(monkeypatch, kind):
    rounds = []

    def fake_round(connect, batch_limit, retention_seconds, policy):
        counts = {}
        for name in lifecycle_maintenance.CLEANUP_KINDS:
            counts[name] = 0
        if len(rounds) == 0:
            counts[kind] = lifecycle_maintenance.KIND_CAPS[kind]
        rounds.append(counts)
        return counts

    monkeypatch.setattr(lifecycle_maintenance, "_run_one_round", fake_round)
    totals = lifecycle_maintenance.run_lifecycle_cleanup(
        object, batch_limit=lifecycle_maintenance.MAX_BATCH_LIMIT
    )

    assert totals["rounds"] == 2
    assert totals[kind] == lifecycle_maintenance.KIND_CAPS[kind]


def test_the_effective_limit_is_the_smaller_of_batch_and_cap():
    assert lifecycle_maintenance.effective_limit(3, "sessions") == 3
    assert lifecycle_maintenance.effective_limit(250, "account_activations") == 50
