"""Shared helpers of the independent attack tests of SEC-V1-04D-R4B (H1-H3).

The attack tests of tests/test_session_revocation_attacks.py (H1),
tests/test_operation_budget_attacks.py (H2) and
tests/test_http_outcome_model_attacks.py (H3) use the REAL application, the
REAL PostgreSQL runtime roles and the fixtures of tests/api/auth_http_support.py.
This module adds the parts that more than one of them needs:

- FakeMonotonic: an injected monotonic clock for an OperationBudget, so that
  a test moves the time of a budget without waiting for it.
- HeldBusinessTransaction: a business transaction of the application account
  that is kept open. It authorizes a protected write (authorize_write), so it
  holds the membership fence of the user, and it can hold the account fence as
  well, exactly as a business service does between its first statement and its
  commit. The test thread owns the connection, so no thread decides anything.
- small helpers to find the id of a session, to get the context of a session
  and to prove that a copied session is refused by authorize_write.

All data is synthetic.
"""

import time

import psycopg
import pytest

from carelog.database.repositories.bump_account_fence import bump_account_fence
from carelog.security import security_context
from carelog.security.tokens import hash_token
from carelog.services.authorization import OrganizationAccess
from carelog.services.authorization import authorize_write
from carelog.services.exceptions import OrganizationAccessDeniedError
from tests.test_account_lifecycle_repositories import scalar

# The short bound of a fence wait in a test. The production bound is 5 s. The
# polling of the wait helpers is much faster than it.
BOUND_MS = 1500

# A bound that no test reaches (the holder lets go long before)
LONG_BOUND_MS = 20000


class FakeMonotonic:
    # A monotonic clock that a test moves. It is only used for budgets.
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now = self.now + seconds


def get_session_id(cursor, token):
    # The id of the session row of a session token
    digest = hash_token(token, purpose="session")
    return scalar(cursor, "SELECT id FROM sessions WHERE token_digest = %s", (digest,))


def establish_context(env, token):
    # The SecurityContext that a validation of the token gives. It is what a
    # business service holds while it works for the signed-in user.
    outcome = security_context.establish_security_context(
        token, env.auth, env.runtime.session_policy, env.clock
    )
    assert outcome.authenticated is True
    return outcome.context


def assert_write_refused(env, context, organization_id):
    # A protected write on a copied (revoked) session is refused. The refusal
    # is made by the real authorize_write in its own transaction.
    connection = env.connect_app()
    try:
        cursor = connection.cursor()
        with pytest.raises(OrganizationAccessDeniedError):
            authorize_write(cursor, OrganizationAccess(context, organization_id))
        connection.rollback()
    finally:
        connection.close()


def wait_until_running(cursor, pid, fragment, timeout_seconds=20):
    # Waits until the backend with this process id of THIS database runs a
    # statement whose text holds the fragment (for example "pg_sleep"). The
    # time limit stops the test instead of hanging.
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        cursor.execute(
            "SELECT COUNT(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid = %s "
            "AND state = 'active' AND query LIKE %s",
            (pid, "%" + fragment + "%"),
        )
        if cursor.fetchone()[0] >= 1:
            return
        time.sleep(0.01)
    pytest.fail("The statement did not start")


class HeldBusinessTransaction:
    # A business transaction of the application account that stays open until
    # commit() or rollback(). The caller ends it in a finally block.
    #
    # authorize_write writes the membership fence of the user and sets the
    # statement timeout of a business transaction (BUSINESS_STATEMENT_TIMEOUT_MS),
    # as every protected write does.
    def __init__(self, env, context, organization_id, membership_fence=True):
        self.connection = env.connect_app()
        self.cursor = self.connection.cursor()
        self.finished = False
        self.backend_pid = None
        self.context = context
        self.organization_id = organization_id
        try:
            if membership_fence:
                authorize_write(
                    self.cursor, OrganizationAccess(context, organization_id)
                )
            self.cursor.execute("SELECT pg_backend_pid()")
            self.backend_pid = self.cursor.fetchone()[0]
        except BaseException:
            self.rollback()
            raise

    def hold_account_fence(self, user_id):
        # The account fence row, as run_protected_transaction callers write it
        assert bump_account_fence(self.cursor, user_id) is True

    def run_long_statement(self, seconds):
        # A business statement that runs longer than its timeout. Returns the
        # SQLSTATE of the failure, or None when the statement ended normally.
        try:
            self.cursor.execute("SELECT pg_sleep(%s)", (seconds,))
        except psycopg.Error as error:
            return error.sqlstate
        return None

    def commit(self):
        if self.finished:
            return
        self.finished = True
        try:
            self.connection.commit()
        finally:
            self.connection.close()

    def rollback(self):
        # What a service does after an error: the transaction ends and every
        # lock of it is released.
        if self.finished:
            return
        self.finished = True
        try:
            self.connection.rollback()
        finally:
            self.connection.close()
