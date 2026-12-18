"""Independent attack tests of the authentication-wide fresh clock
(SEC-V1-04D-R2B, "Authentication-wide Temporal Integrity").

Written by a test engineer who did not write the implementation. Threat model:
an old transaction, or a request that waits for a lock, must not use anything
that has expired in the meantime. CURRENT_TIMESTAMP is the start of the
caller's transaction and statement_timestamp() the start of a statement that
may then wait. R2B moved every expiry decision of the authentication to one
fresh reading of the database clock (pg_catalog.clock_timestamp()) per
statement, and the Python decisions to a clock that is read after the locks.

What is attacked:

- S1 consume_step_up_proof (proof expiry and session expiry), S2
  validate_step_up_proof, S3 consume_password_reset, S4 consume_one_time_token,
  S5 insert_step_up_proof (session expiry, open proofs, lifetime), S6 the four
  session and process reads of the application (select_authorization_state,
  select_platform_authorization, select_session_is_current,
  select_account_activation). Every statement runs as a real login role with
  exactly the grants of its capability (fixture runtime_roles) or as the
  application account. The table owner only sets up, models time and holds
  locks.
- P1 the policy end of the context in provision_organization, P2 the
  enrollment confirmation, P3 the recovery completion, P4 the password reset
  completion (all three read the service clock after the fences) and P5
  validate_session (reads the clock after the state read).

What the tests show:

- a. A transaction that was opened before an expiry and calls after it is
  refused, at READ COMMITTED, REPEATABLE READ and SERIALIZABLE. In the same
  frozen transaction a plain SELECT with the OLD predicate (the transaction
  clock) is still TRUE: the pre-fix code would have accepted.
- b. The exact boundary (an expiry one microsecond ahead is refused, a far one
  is accepted) and positive controls in old transactions at all three levels.
- c. N parallel consumptions give exactly one success, an expired record none.
- d. A static tripwire over the fixed repository files.
- e. Privileges did not change, and no runtime capability can update a
  session (an expired session cannot be revived by a last-use update, and no
  such column exists).
- f. Services that wait for a fence past an expiry (password change, password
  reset, provisioning, authorize_write, step-up issue, activation completion)
  refuse and leave the final state unchanged. The activation completion
  answers REFUSED, not INVALID_CODE (the R2 NIT).
- g. The service clock is advanced while a service waits behind a held fence
  (P2, P3, P4, P1); a validation clock that moves (P5).

Determinism: no sleep decides an order. A test waits until the database itself
reports the waiting session (the activity view of this database and
pg_blocking_pids) or until the database clock has passed a moment (a poll of
clock_timestamp()), and every wait has a time limit that fails the test. A
precondition that fails because the machine was slow is retried with a larger
margin. Holders are rolled back and threads and connections are closed in
finally blocks. Roles and databases are random (xdist-safe). All data and
secrets are synthetic and never appear in a message of an assertion.
"""

import ast
import time
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from secrets import token_bytes
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from carelog.api.session_transport import RECOVERY_COOKIE_NAME
from carelog.database import postgres_permissions
from carelog.database.repositories.activation_bounded_reads import read_activation_process
from carelog.database.repositories.activation_bounded_reads import read_invitation_summary
from carelog.database.repositories.consume_one_time_token import consume_one_time_token
from carelog.database.repositories.consume_password_reset import consume_password_reset
from carelog.database.repositories.consume_step_up_proof import consume_step_up_proof
from carelog.database.repositories.insert_session import insert_session
from carelog.database.repositories.insert_step_up_proof import insert_step_up_proof
from carelog.database.repositories.select_account_activation import select_account_activation
from carelog.database.repositories.select_authorization_state import (
    select_authorization_state,
)
from carelog.database.repositories.select_platform_authorization import (
    select_platform_authorization,
)
from carelog.database.repositories.select_password_reset import select_password_reset
from carelog.database.repositories.select_session_is_current import select_session_is_current
from carelog.database.repositories.validate_step_up_proof import validate_step_up_proof
from carelog.security import account_activation
from carelog.security import mfa_enrollment
from carelog.security import mfa_recovery
from carelog.security import password_change
from carelog.security import password_reset
from carelog.security import security_context
from carelog.security import session_service
from carelog.security import step_up
from carelog.security.lifecycle_gates import ProvisioningGate
from carelog.security.lifecycle_support import decode_lifecycle_token
from carelog.security.password_policy import DEFAULT_BLOCKLIST
from carelog.security.step_up import hash_step_up_token
from carelog.security.tokens import generate_token
from carelog.security.totp import get_time_step
from carelog.services import authorization
from carelog.services.authorization import OrganizationAccess
from carelog.services.authorization import authorize_write
from carelog.services.exceptions import OrganizationAccessDeniedError
from carelog.services.exceptions import PlatformAccessDeniedError
from carelog.services.platform_provisioning import provision_organization
from tests.api.auth_http_support import http_env
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import RECOVERY_PATH
from tests.api.test_lifecycle_api import RECOVERY_START_PATH
from tests.api.test_lifecycle_api import new_recovery_codes
from tests.api.test_lifecycle_api import invite_by_owner
from tests.api.test_lifecycle_api import request_reset
from tests.api.test_lifecycle_api import seed_of
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.api.test_lifecycle_api import start_challenge
from tests.api.test_lifecycle_api import started_activation
from tests.legacy_activation_matrix import LEGACY_ACTIVATION
from tests.lifecycle_attack_support import RoleSession
from tests.lifecycle_attack_support import RowLockHolder
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import definer_lab
from tests.lifecycle_attack_support import factor_fingerprint
from tests.lifecycle_attack_support import hold_account_fence
from tests.lifecycle_attack_support import hold_platform_guard
from tests.lifecycle_attack_support import join_workers
from tests.lifecycle_attack_support import start_worker
from tests.postgres_helpers import insert_active_identity
from tests.postgres_helpers import insert_membership
from tests.postgres_helpers import insert_organization
from tests.postgres_helpers import insert_user
from tests.postgres_helpers import utc_now
from tests.security.test_rate_limiter_unit import make_source
from tests.test_account_lifecycle_repositories import activation_setup
from tests.test_account_lifecycle_repositories import rows
from tests.test_account_lifecycle_repositories import run_in_parallel
from tests.test_account_lifecycle_repositories import scalar
from tests.test_account_lifecycle_repositories import started_proof
from tests.test_account_lifecycle_repositories import started_reset
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_definer_race_attacks import isolation_level_of
from tests.test_fresh_clock_attacks import ISOLATIONS
from tests.test_fresh_clock_attacks import MAX_EXPIRY_ATTEMPTS
from tests.test_fresh_clock_attacks import OLD_TRANSACTION_DELAY
from tests.test_fresh_clock_attacks import WAIT_FOR_LOCK_SECONDS
from tests.test_fresh_clock_attacks import first_statement
from tests.test_fresh_clock_attacks import margin_text
from tests.test_fresh_clock_attacks import set_expiry_of
from tests.test_fresh_clock_attacks import wait_until_clock_after
from tests.test_mfa_flow import SCOPE_ID
from tests.test_mfa_flow import SOURCE
from tests.test_mfa_flow import authorization_for
from tests.test_mfa_flow import clock
from tests.test_mfa_flow import code_at
from tests.test_mfa_flow import count_rows
from tests.test_mfa_flow import env
from tests.test_mfa_flow import make_limiter
from tests.test_mfa_flow import seed_bytes
from tests.test_organization_authorization import make_context
from tests.test_postgres_permissions import app_database
from tests.test_postgres_permissions import get_table_owner
from tests.test_session_service import EMAIL
from tests.test_session_service import WIDE_POLICY
from tests.test_session_service import FakeClock
from tests.test_session_service import seed_user_with_credential

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (definer_lab, runtime_roles, app_database, http_env, setting, env, clock)

FUTURE = datetime(2099, 1, 1)
PERMISSION = "organization-provisioning"
PROVISION_PURPOSE = "organization-provision"

# The expiry of a repository test is the database clock plus this margin. The
# transaction must start inside it, and the test then waits until it has
# passed. A precondition that fails because the machine was slow is retried
# with a doubled margin (at most MAX_EXPIRY_ATTEMPTS times, then the test
# fails); the attempt that proceeds always has its precondition established.
FROZEN_MARGIN_SECONDS = 1

# The margins (seconds) of a service test: the service must reach its lock
# wait inside the margin, which includes the hashing and the other work that
# precedes the lock. A failed precondition is retried with the next margin.
SERVICE_MARGINS = (2, 4, 8, 16)

# SEC-V1-04D-R4B bounds every fence wait of a password change, a password reset
# and a step-up issue to FENCE_LOCK_TIMEOUT_MS (5 seconds, then 55P03 and a
# generic 503). The tests of SERVICE_MARGINS keep their margins of up to 16
# seconds, which let the expiry pass during one long wait, so they raise the
# bound of the service under test far above the largest margin (for the test
# only). The security assertion is unchanged: the decision after the wait
# refuses. The bound itself is attacked in tests/test_auth_lock_bound_attacks.py.
LONG_FENCE_LOCK_TIMEOUT_MS = 120000

# The activation completion waits inside a definer call whose lock wait is
# bounded to 5 seconds, so the margins must stay below that bound
BOUNDED_WAIT_MARGINS = (2, 3, 4)

# The margin of a control: the lock is released long before the expiry
CONTROL_MARGINS = (60,)

# The cases of the repository tests: name and, after a colon, the role. The
# role "app" is the application account.
FROZEN_CASES = [
    "consume_proof_by_proof:credential",
    "consume_proof_by_proof:auth_state",
    "consume_proof_by_proof:app",
    "consume_proof_by_session:credential",
    "consume_proof_by_session:auth_state",
    "consume_proof_by_session:app",
    "validate_proof_by_proof",
    "validate_proof_by_session",
    "consume_reset",
    "select_reset",
    "consume_token",
    "insert_proof_by_session",
    "authorization_state",
    "platform_authorization",
    "session_is_current",
    "account_activation",
]

# The single use cases of the parallel tests (a real role each)
SINGLE_USE_CASES = [
    "consume_proof_by_proof:credential",
    "consume_reset",
    "consume_token",
]
PARALLEL_CONSUMERS = 4

MARKER_QUERIES = {
    "step_up_proof_consumptions": "SELECT COUNT(*) FROM step_up_proof_consumptions",
    "password_reset_consumptions": "SELECT COUNT(*) FROM password_reset_consumptions",
    "one_time_token_consumptions": "SELECT COUNT(*) FROM one_time_token_consumptions",
    "step_up_proofs": "SELECT COUNT(*) FROM step_up_proofs",
}

STEP_SECONDS = 30
STEP_UP_LIFETIME_SECONDS = 300

# The tables whose privileges R2B did not touch, and the literal privileges of
# every runtime capability on them. A capability that is not listed has no
# privilege on any of these tables.
TOUCHED_TABLES = (
    "sessions",
    "step_up_proofs",
    "step_up_proof_consumptions",
    "password_resets",
    "password_reset_consumptions",
    "one_time_tokens",
    "one_time_token_consumptions",
    "account_activations",
)

STEP_UP_PROOF_COLUMNS = (
    "id",
    "user_id",
    "session_id",
    "purpose",
    "proof_digest",
    "auth_generation",
    "credential_id",
    "credential_version",
    "issued_at",
    "expires_at",
)

EXPECTED_RUNTIME_PRIVILEGES = {
    # EXPECTATION CORRECTED TO THE REGISTERED MATRIX (a strict REDUCTION of the
    # earlier expectation, not a gain). This change was NOT made by
    # SEC-V1-04F-R03D: the registered matrix of the activation capability was
    # reduced in an EARLIER phase (SEC-V1-04F, when the session check moved
    # into the definer function), and this tripwire had been stale since then.
    # The earlier expectation was
    #   sessions: SELECT (id, user_id, auth_generation, expires_at)
    #   account_activations: SELECT (..., issued_at, expires_at)
    # The registered matrix of the activation capability has
    #   - no entry for sessions at all (the whole SELECT was REMOVED: the
    #     activation login proves a session inside the database with the raw
    #     token and never reads a session row), and
    #   - account_activations without the column issued_at (REMOVED).
    # No column and no privilege was added. v025 (F-R04, F-05) removed the
    # rest: the activation capability holds no table privilege at all, so it
    # has no entry here. A further strict reduction.
    "auth": {
        "sessions": {
            "SELECT": (
                "id",
                "user_id",
                "token_digest",
                "auth_generation",
                "assurance_level",
                "created_at",
                "expires_at",
            ),
            "INSERT": (
                "user_id",
                "token_digest",
                "auth_generation",
                "assurance_level",
                "expires_at",
            ),
        },
        "step_up_proofs": {
            "SELECT": STEP_UP_PROOF_COLUMNS,
            "INSERT": (
                "user_id",
                "session_id",
                "purpose",
                "proof_digest",
                "auth_generation",
                "credential_id",
                "credential_version",
                "expires_at",
            ),
        },
        "step_up_proof_consumptions": {"SELECT": ("proof_id",)},
        "one_time_tokens": {
            "SELECT": ("id", "user_id", "purpose", "token_digest", "issued_at", "expires_at"),
            "INSERT": ("user_id", "purpose", "token_digest", "expires_at"),
        },
        "one_time_token_consumptions": {
            "SELECT": ("id", "token_id", "consumed_at"),
            "INSERT": ("token_id",),
        },
    },
    "auth_maintenance": {
        "sessions": {"SELECT": ("id", "expires_at"), "DELETE": True},
        # F36: session_id selects the proofs of an expired session, removed
        # before their session in a bounded batch
        "step_up_proofs": {"SELECT": ("id", "session_id", "expires_at"), "DELETE": True},
        "password_resets": {"SELECT": ("id", "expires_at"), "DELETE": True},
        "one_time_tokens": {"SELECT": ("id", "expires_at"), "DELETE": True},
        "account_activations": {
            "SELECT": ("id", "invitation_id", "expires_at"),
            "DELETE": True,
        },
    },
    "auth_state": {
        "sessions": {"SELECT": ("id", "user_id", "expires_at")},
        "step_up_proofs": {"SELECT": STEP_UP_PROOF_COLUMNS},
        "step_up_proof_consumptions": {"SELECT": ("proof_id",), "INSERT": ("proof_id",)},
    },
    "credential": {
        "sessions": {"SELECT": ("id", "user_id", "auth_generation", "expires_at")},
        "step_up_proofs": {"SELECT": STEP_UP_PROOF_COLUMNS},
        "step_up_proof_consumptions": {"SELECT": ("proof_id",), "INSERT": ("proof_id",)},
    },
    "operator": {
        "sessions": {"SELECT": ("id", "user_id", "expires_at")},
        "account_activations": {
            "SELECT": ("id", "user_id", "invitation_id", "auth_generation", "expires_at")
        },
    },
    "recovery": {
        "sessions": {"SELECT": ("id", "user_id", "expires_at")},
        "password_resets": {
            "SELECT": (
                "id",
                "user_id",
                "request_digest",
                "auth_generation",
                "credential_id",
                "credential_version",
                "issued_at",
                "expires_at",
            ),
            "INSERT": (
                "user_id",
                "request_digest",
                "auth_generation",
                "credential_id",
                "credential_version",
                "expires_at",
            ),
        },
        "password_reset_consumptions": {
            "SELECT": ("reset_id",),
            "INSERT": ("reset_id",),
        },
    },
}

# The earlier expectation of the activation capability on the touched tables
# (before the reduction of the registered matrix in the earlier phase
# SEC-V1-04F, not in R03D). The registered matrix may only be a subset of it.
OLD_ACTIVATION_PRIVILEGES = {
    "sessions": {"SELECT": ("id", "user_id", "auth_generation", "expires_at")},
    "account_activations": {
        "SELECT": (
            "id",
            "user_id",
            "invitation_id",
            "process_digest",
            "auth_generation",
            "credential_id",
            "credential_version",
            "issued_at",
            "expires_at",
        )
    },
}

EXPECTED_APP_PRIVILEGES = {
    "sessions": {"SELECT": ("id", "user_id", "auth_generation", "expires_at")},
    "step_up_proofs": {"SELECT": STEP_UP_PROOF_COLUMNS},
    "step_up_proof_consumptions": {"SELECT": ("proof_id",), "INSERT": ("proof_id",)},
    "account_activations": {"SELECT": ("id", "invitation_id")},
}

# The columns of a session. None of them is a last-use column.
EXPECTED_SESSION_COLUMNS = [
    "assurance_level",
    "auth_generation",
    "created_at",
    "expires_at",
    "id",
    "token_digest",
    "user_id",
]

# The repository files that R2B fixed, and the number of clock readings in
# their SQL (one per statement)
FIXED_REPOSITORIES = {
    "consume_step_up_proof.py": 1,
    "validate_step_up_proof.py": 1,
    "consume_password_reset.py": 1,
    "consume_one_time_token.py": 1,
    "insert_step_up_proof.py": 1,
    "select_authorization_state.py": 1,
    "select_platform_authorization.py": 1,
    "select_session_is_current.py": 1,
    "select_account_activation.py": 1,
    "select_password_reset.py": 1,
}
CTE_REPOSITORIES = (
    "consume_step_up_proof.py",
    "validate_step_up_proof.py",
    "consume_password_reset.py",
    "consume_one_time_token.py",
    "insert_step_up_proof.py",
)
FORBIDDEN_SQL_CLOCKS = (
    "now()",
    "statement_timestamp",
    "transaction_timestamp",
    "localtimestamp",
    "localtime",
    "timeofday",
    "current_date",
)
REPOSITORY_DIRECTORY = (
    Path(__file__).resolve().parent.parent / "carelog" / "database" / "repositories"
)


# SMALL HELPERS FOR THREADS AND WAITS


class CapturedCall:
    # A call for a thread. A result or the type of the exception that the call
    # raised is returned, never the message (a message could hold a value).
    def __init__(self, function, *arguments, **keywords):
        self.function = function
        self.arguments = arguments
        self.keywords = keywords

    def __call__(self):
        try:
            result = self.function(*self.arguments, **self.keywords)
        except Exception as error:
            return ("error", type(error))
        return ("result", result)


class AuthorizeWriteAction:
    # authorize_write in its own transaction of the application account. A
    # refusal rolls the transaction back, as the services do.
    def __init__(self, connect, access):
        self.connect = connect
        self.access = access

    def __call__(self):
        connection = self.connect()
        try:
            cursor = connection.cursor()
            try:
                actor = authorize_write(cursor, self.access)
            except Exception as error:
                connection.rollback()
                return ("error", type(error))
            connection.commit()
            return ("result", actor["id"])
        finally:
            connection.close()


class ExpirySetter:
    # Sets an expiry to the database clock plus an offset (see set_expiry_of)
    def __init__(self, cursor, table, row_id):
        self.cursor = cursor
        self.table = table
        self.row_id = row_id

    def __call__(self, offset):
        return set_expiry_of(self.cursor, self.table, "expires_at", self.row_id, offset)


class AccountFenceHolder:
    def __init__(self, environment, user_id):
        self.environment = environment
        self.user_id = user_id

    def __call__(self):
        return hold_account_fence(self.environment, self.user_id)


class MembershipFenceHolder:
    def __init__(self, environment, organization_id, user_id):
        self.environment = environment
        self.organization_id = organization_id
        self.user_id = user_id

    def __call__(self):
        return RowLockHolder(
            self.environment,
            "UPDATE organization_memberships SET fence_version = fence_version + 1 "
            "WHERE organization_id = %s AND user_id = %s",
            (self.organization_id, self.user_id),
        )


class PlatformGuardHolder:
    def __init__(self, environment):
        self.environment = environment

    def __call__(self):
        return hold_platform_guard(self.environment)


class TotpStepHolder:
    # An uncommitted TOTP step row: an insert of the same step by another
    # transaction waits for this one (the unique constraint)
    def __init__(self, environment, authenticator_id, time_step):
        self.environment = environment
        self.authenticator_id = authenticator_id
        self.time_step = time_step

    def __call__(self):
        return RowLockHolder(
            self.environment,
            "INSERT INTO mfa_totp_steps (authenticator_id, time_step) VALUES (%s, %s)",
            (self.authenticator_id, self.time_step),
        )


class HolderEnvironment:
    # What RowLockHolder needs, for the tests that have no other environment
    def __init__(self, cursor, connect_to_test_postgres):
        self.connect_to_test_postgres = connect_to_test_postgres
        self.database = cursor.connection.info.dbname


class AdvanceClock:
    # Moves a fake service clock forward (the "advance while waiting" step)
    def __init__(self, fake_clock, delta):
        self.fake_clock = fake_clock
        self.delta = delta

    def __call__(self):
        self.fake_clock.advance(self.delta)


class KeepClock:
    def __call__(self):
        return None


class MovableNow:
    # Replaces carelog.services.authorization._now: the server clock plus a
    # shift that the test sets while the service waits for a fence
    def __init__(self):
        self.shift = timedelta(0)

    def __call__(self):
        return datetime.now(timezone.utc) + self.shift


class ShiftNow:
    def __init__(self, movable, delta):
        self.movable = movable
        self.delta = delta

    def __call__(self):
        self.movable.shift = self.delta


class SequenceClock:
    # A validation clock: the first call returns `first`, every later call
    # returns `later`
    def __init__(self, first, later):
        self.first = first
        self.later = later
        self.calls = 0

    def __call__(self):
        self.calls = self.calls + 1
        if self.calls == 1:
            return self.first
        return self.later


class RecordingHook:
    def __init__(self):
        self.organizations = []

    def prepare(self, organization_id):
        self.organizations.append(organization_id)


def wait_for_waiter_before_expiry(cursor, holder_pid, expires_at):
    # One query decides both facts: a session of THIS database waits for a lock
    # that the holder keeps, and the expiry is still in the future. The
    # activity view is read before the clock of the same query, so a wait that
    # is seen with the clock before the expiry began before the expiry and
    # lasts until the holder lets go. Returns True when both facts were seen.
    # Returns False when the expiry had passed before the wait was seen (the
    # machine was too slow): the caller then retries with a larger margin, it
    # never accepts the attempt silently. A time limit fails the test.
    deadline = time.monotonic() + WAIT_FOR_LOCK_SECONDS
    while time.monotonic() < deadline:
        cursor.execute(
            "SELECT COUNT(*) FILTER (WHERE a.wait_event_type = 'Lock' "
            "AND %s = ANY(pg_blocking_pids(a.pid))), "
            "((clock_timestamp() AT TIME ZONE 'UTC') < %s) "
            "FROM pg_stat_activity AS a WHERE a.datname = current_database()",
            (holder_pid, expires_at),
        )
        row = cursor.fetchone()
        waiting = row[0] >= 1
        before_expiry = row[1]
        if waiting and before_expiry is True:
            return True
        if before_expiry is not True:
            return False
        time.sleep(0.01)
    pytest.fail("The call did not wait for the holder")


def wait_for_lock_waiter(cursor, holder_pid):
    # Waits until a session of THIS database waits for a lock that the holder
    # keeps. A time limit fails the test.
    deadline = time.monotonic() + WAIT_FOR_LOCK_SECONDS
    while time.monotonic() < deadline:
        cursor.execute(
            "SELECT COUNT(*) FROM pg_stat_activity AS a "
            "WHERE a.datname = current_database() AND a.wait_event_type = 'Lock' "
            "AND %s = ANY(pg_blocking_pids(a.pid))",
            (holder_pid,),
        )
        if cursor.fetchone()[0] >= 1:
            return
        time.sleep(0.01)
    pytest.fail("The call did not wait for the holder")


def allow_long_fence_waits(monkeypatch, *modules):
    # Raises the fence lock bound of the given service modules (each module
    # binds the constant at import) for the current test only
    for module in modules:
        monkeypatch.setattr(module, "FENCE_LOCK_TIMEOUT_MS", LONG_FENCE_LOCK_TIMEOUT_MS)


def attempt_service_wait(lab, holder_factory, expiry_setter, action, margin_seconds, pass_expiry):
    # One attempt: the holder keeps a lock, the expiry is set to the clock plus
    # the margin, the service starts and waits for the lock. The attempt sees
    # the wait while the expiry is still in the future; with pass_expiry the
    # test then waits until the database clock has passed the expiry. Only
    # then the holder lets go (a rollback). Returns (the outcome of the
    # service, the snapshot taken before the service started), or None if the
    # precondition was not established in time (the attempt is then harmless:
    # a refusal changes nothing).
    cursor = lab.cursor
    holder = None
    workers = []
    ready = False
    before = None
    try:
        holder = holder_factory()
        expires_at = expiry_setter(margin_text(margin_seconds))
        before = database_snapshot(cursor)
        workers.append(start_worker(action))
        ready = wait_for_waiter_before_expiry(cursor, holder.backend_pid, expires_at)
        if ready and pass_expiry:
            wait_until_clock_after(cursor, expires_at)
    finally:
        if holder is not None:
            holder.abandon()
        join_workers(workers)

    outcome = workers[0].finish()
    if not ready:
        return None
    return (outcome, before)


def run_service_wait(lab, holder_factory, expiry_setter, action, margins, pass_expiry=True):
    # attempt_service_wait, repeated with the next margin while the machine is
    # too slow to establish the precondition
    attempt = 0
    while attempt < len(margins):
        result = attempt_service_wait(
            lab, holder_factory, expiry_setter, action, margins[attempt], pass_expiry
        )
        if result is not None:
            return result
        attempt = attempt + 1
    pytest.fail("The service call could not be seen waiting before the expiry")


def run_with_held_fence(cursor, holder, action, before_release):
    # For the tests of the service clock: the action waits for the holder, the
    # test sees the wait, runs before_release (it moves the service clock) and
    # lets the holder go. Returns the outcome of the action.
    worker = start_worker(action)
    try:
        wait_for_lock_waiter(cursor, holder.backend_pid)
        before_release()
    finally:
        holder.abandon()
        join_workers([worker])
    return worker.finish()


# THE SCENARIOS OF THE REPOSITORY TESTS


class Scenario:
    # One repository call that is valid in every respect, and the row whose
    # expiry the test moves. shape tells how to read a result: "id" (an id or
    # None), "bool" (True or False) or "flag" (a dict with a boolean flag).
    def __init__(
        self,
        name,
        role,
        function,
        arguments,
        table,
        row_id,
        shape,
        flag_key,
        marker_table,
        expected_delta,
    ):
        self.name = name
        self.role = role
        self.function = function
        self.arguments = arguments
        self.table = table
        self.column = "expires_at"
        self.row_id = row_id
        self.shape = shape
        self.flag_key = flag_key
        self.marker_table = marker_table
        self.expected_delta = expected_delta

    def open_session(self, lab, isolation):
        level = isolation_level_of(isolation)
        if self.role == "app":
            return open_app_session(lab, level)
        return lab.session(self.role, level)

    def call(self, cursor):
        return self.function(cursor, *self.arguments)

    def is_positive(self, result):
        if self.shape == "id":
            return result is not None
        if self.shape == "bool":
            return result is True
        return result is not None and result[self.flag_key] is True

    def is_negative(self, result):
        if self.shape == "id":
            return result is None
        if self.shape == "bool":
            return result is False
        return result is not None and result[self.flag_key] is False

    def markers(self, cursor):
        if self.marker_table is None:
            return 0
        return scalar(cursor, MARKER_QUERIES[self.marker_table])


def open_app_session(lab, level):
    # A connection of the application account that stays open across
    # statements (the RoleSession of the support module)
    return RoleSession(lab.connect_app, level)


def parse_case(case):
    name, separator, role = case.partition(":")
    return name, role


def identity_with_session(lab, email):
    identity = insert_active_identity(lab.cursor, email, False)
    session_id = insert_session(
        lab.cursor, identity["user_id"], token_bytes(32), 1, "aal2", FUTURE
    )
    assert session_id is not None
    return identity, session_id


def build_scenario(lab, case):
    cursor = lab.cursor
    name, role = parse_case(case)

    if name == "consume_proof_by_proof" or name == "consume_proof_by_session":
        proof = started_proof(lab.env, "proof.r2b@example.com")
        arguments = (proof["digest"], proof["purpose"], proof["user_id"], proof["session_id"])
        table = "step_up_proofs"
        row_id = proof["proof_id"]
        if name == "consume_proof_by_session":
            table = "sessions"
            row_id = proof["session_id"]
        return Scenario(
            name, role, consume_step_up_proof, arguments, table, row_id,
            "id", None, "step_up_proof_consumptions", 1,
        )

    if name == "validate_proof_by_proof" or name == "validate_proof_by_session":
        proof = started_proof(lab.env, "validate.r2b@example.com")
        arguments = (proof["digest"], proof["purpose"], proof["user_id"], proof["session_id"])
        table = "step_up_proofs"
        row_id = proof["proof_id"]
        if name == "validate_proof_by_session":
            table = "sessions"
            row_id = proof["session_id"]
        return Scenario(
            name, "auth_state", validate_step_up_proof, arguments, table, row_id,
            "bool", None, None, 0,
        )

    if name == "consume_reset":
        reset = started_reset(lab.env, "reset.r2b@example.com")
        arguments = (reset["digest"], reset["user_id"])
        return Scenario(
            name, "recovery", consume_password_reset, arguments, "password_resets",
            reset["reset_id"], "id", None, "password_reset_consumptions", 1,
        )

    if name == "select_reset":
        reset = started_reset(lab.env, "select.reset.r2b@example.com")
        return Scenario(
            name, "recovery", select_password_reset, (reset["digest"],), "password_resets",
            reset["reset_id"], "flag", "is_open", None, 0,
        )

    if name == "consume_token":
        user_id = insert_user(cursor, "token.r2b@example.com")
        digest = token_bytes(32)
        cursor.execute(
            "INSERT INTO one_time_tokens (user_id, purpose, token_digest, expires_at) "
            "VALUES (%s, 'activation', %s, %s) RETURNING id",
            (user_id, digest, FUTURE),
        )
        token_id = cursor.fetchone()[0]
        return Scenario(
            name, "auth", consume_one_time_token, ("activation", digest), "one_time_tokens",
            token_id, "id", None, "one_time_token_consumptions", 1,
        )

    if name == "insert_proof_by_session":
        identity, session_id = identity_with_session(lab, "insert.r2b@example.com")
        arguments = (
            identity["user_id"],
            session_id,
            "password-change",
            token_bytes(32),
            identity["credential_id"],
            identity["credential_version"],
            STEP_UP_LIFETIME_SECONDS,
            3,
        )
        return Scenario(
            name, "auth", insert_step_up_proof, arguments, "sessions", session_id,
            "id", None, "step_up_proofs", 1,
        )

    if name == "authorization_state":
        identity, session_id = identity_with_session(lab, "state.r2b@example.com")
        organization_id = insert_organization(cursor, "R2B state organization")
        insert_membership(cursor, organization_id, identity["user_id"], "worker")
        arguments = (organization_id, identity["user_id"], session_id)
        return Scenario(
            name, "app", select_authorization_state, arguments, "sessions", session_id,
            "flag", "session_not_expired", None, 0,
        )

    if name == "platform_authorization":
        identity, session_id = identity_with_session(lab, "platform.r2b@example.com")
        cursor.execute(
            "INSERT INTO platform_permissions (user_id, permission, sequence, "
            "operator_reference) VALUES (%s, %s, 1, 'TEST-R2B')",
            (identity["user_id"], PERMISSION),
        )
        arguments = (identity["user_id"], session_id, PERMISSION)
        return Scenario(
            name, "app", select_platform_authorization, arguments, "sessions", session_id,
            "bool", None, None, 0,
        )

    if name == "session_is_current":
        identity, session_id = identity_with_session(lab, "current.r2b@example.com")
        arguments = (identity["user_id"], session_id)
        return Scenario(
            name, "app", select_session_is_current, arguments, "sessions", session_id,
            "bool", None, None, 0,
        )

    if name == "account_activation":
        setup = activation_setup(lab.env)
        return Scenario(
            name, LEGACY_ACTIVATION, select_account_activation, (setup["process_digest"],),
            "account_activations", setup["activation_id"], "flag", "is_open", None, 0,
        )

    raise AssertionError("unknown case")


def build_case_scenario(lab, case):
    # The role of a case: the part after the colon, or the default of its name
    scenario = build_scenario(lab, case)
    name, role = parse_case(case)
    if role != "":
        scenario.role = role
    return scenario


def begin_before_expiry(lab, scenario, isolation):
    # The connection is opened FIRST (opening it can be slow under load).
    # psycopg starts the transaction and the snapshot only at the first
    # statement, so the order "open the connection, the owner sets the expiry
    # (committed), the first statement" keeps the precondition valid at every
    # isolation level: the snapshot sees the new expiry, and the transaction
    # starts before it. If the first statement shows that the expiry has
    # passed already (a slow machine), the transaction is rolled back, a new
    # expiry with a doubled margin is set and the attempt is repeated. The
    # attempt that is returned always has the verified precondition "the
    # transaction started before the expiry". Returns (session, expires_at).
    session = scenario.open_session(lab, isolation)
    margin_seconds = FROZEN_MARGIN_SECONDS
    attempt = 0
    try:
        while attempt < MAX_EXPIRY_ATTEMPTS:
            expires_at = set_expiry_of(
                lab.cursor,
                scenario.table,
                scenario.column,
                scenario.row_id,
                margin_text(margin_seconds),
            )
            if first_statement(session, expires_at) is True:
                return session, expires_at
            session.rollback()
            margin_seconds = margin_seconds * 2
            attempt = attempt + 1
    except BaseException:
        session.close()
        raise
    session.close()
    pytest.fail("The transaction could not start before the expiry")


def open_old_transaction(lab, scenario, isolation):
    # BEGIN with the isolation level of the attacker, then a measurable delay
    # on the database clock. Returns the session and the start of the
    # transaction (UTC, no zone).
    session = scenario.open_session(lab, isolation)
    try:
        started_at = session.scalar("SELECT transaction_timestamp() AT TIME ZONE 'UTC'")
        wait_until_clock_after(lab.cursor, started_at + OLD_TRANSACTION_DELAY)
    except BaseException:
        session.close()
        raise
    return session, started_at


def old_predicate_is_true(session, scenario):
    # The OLD predicate of the pre-fix code, evaluated by a plain SELECT of the
    # same role in the same transaction on the same row: the expiry against the
    # transaction clock (the start of the transaction)
    session.cursor.execute(
        sql.SQL(
            "SELECT expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') FROM {} WHERE id = %s"
        ).format(sql.Identifier(scenario.table)),
        (scenario.row_id,),
    )
    return session.cursor.fetchone()[0]


# a. AN OLD TRANSACTION THAT CALLS AFTER THE EXPIRY


@pytest.mark.parametrize("isolation", ISOLATIONS)
@pytest.mark.parametrize("case", FROZEN_CASES)
def test_an_expired_row_is_refused_in_an_old_transaction_although_the_transaction_clock_would_have_accepted(
    definer_lab, app_database, case, isolation
):
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    scenario = build_case_scenario(lab, case)
    markers_before = scenario.markers(cursor)

    session, expires_at = begin_before_expiry(lab, scenario, isolation)
    try:
        wait_until_clock_after(cursor, expires_at)
        before = database_snapshot(cursor)
        result = scenario.call(session.cursor)
        # The characterization: inside the same frozen transaction the
        # predicate of the pre-fix code (the transaction clock) is still TRUE,
        # so the pre-fix statement would have accepted this expired row. The
        # fixed statement refused, so the decision uses the fresh clock.
        old_predicate = old_predicate_is_true(session, scenario)
        # The attacker COMMITS what it got
        session.commit()
    finally:
        session.close()

    assert old_predicate is True
    assert scenario.is_negative(result)
    assert scenario.markers(cursor) == markers_before
    assert changed_tables(before, database_snapshot(cursor)) == []


# b. THE EXACT BOUNDARY AND POSITIVE CONTROLS


def refused_and_unchanged(lab, scenario):
    # The call in a new transaction (READ COMMITTED); a refusal is COMMITTED
    cursor = lab.cursor
    markers_before = scenario.markers(cursor)
    before = database_snapshot(cursor)
    session = scenario.open_session(lab, "read_committed")
    try:
        result = scenario.call(session.cursor)
        session.commit()
    finally:
        session.close()
    assert scenario.is_negative(result)
    assert scenario.markers(cursor) == markers_before
    assert changed_tables(before, database_snapshot(cursor)) == []


@pytest.mark.parametrize("case", FROZEN_CASES)
def test_an_expiry_one_microsecond_ahead_of_the_clock_is_refused(
    definer_lab, app_database, case
):
    lab = prepare_lab(definer_lab, app_database)
    scenario = build_case_scenario(lab, case)
    expires_at = set_expiry_of(
        lab.cursor, scenario.table, scenario.column, scenario.row_id, "1 microsecond"
    )
    # The expiry is past on the database clock before the call is made
    wait_until_clock_after(lab.cursor, expires_at)

    refused_and_unchanged(lab, scenario)


@pytest.mark.parametrize("case", FROZEN_CASES)
def test_a_far_expiry_is_accepted(definer_lab, app_database, case):
    # Control of the boundary test: the same call with a far expiry succeeds
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    scenario = build_case_scenario(lab, case)
    set_expiry_of(cursor, scenario.table, scenario.column, scenario.row_id, "1 day")
    markers_before = scenario.markers(cursor)

    session = scenario.open_session(lab, "read_committed")
    try:
        result = scenario.call(session.cursor)
        session.commit()
    finally:
        session.close()

    assert scenario.is_positive(result)
    assert scenario.markers(cursor) == markers_before + scenario.expected_delta


@pytest.mark.parametrize("isolation", ISOLATIONS)
@pytest.mark.parametrize("case", FROZEN_CASES)
def test_a_valid_row_is_accepted_in_an_old_transaction(
    definer_lab, app_database, case, isolation
):
    # Positive control of the frozen tests: an old transaction (the clock moved
    # by a measurable delay since its start) whose evidence is still valid
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    scenario = build_case_scenario(lab, case)
    markers_before = scenario.markers(cursor)

    session, started_at = open_old_transaction(lab, scenario, isolation)
    try:
        result = scenario.call(session.cursor)
        session.commit()
    finally:
        session.close()

    assert scenario.is_positive(result)
    assert scenario.markers(cursor) == markers_before + scenario.expected_delta


@pytest.mark.parametrize("isolation", ISOLATIONS)
def test_an_open_proof_that_ended_in_an_old_transaction_no_longer_counts_against_the_cap(
    definer_lab, app_database, isolation
):
    # S5, the count of the open proofs and the start of the lifetime. The
    # session has a proof that counts against the cap of one. In an old
    # transaction the proof ends. The statement counts the open proofs with
    # the fresh clock, so the new proof is issued, and its lifetime starts at
    # the decision, not at the start of the transaction.
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    identity, session_id = identity_with_session(lab, "cap.r2b@example.com")
    arguments = (
        identity["user_id"],
        session_id,
        "mfa-change",
        token_bytes(32),
        identity["credential_id"],
        identity["credential_version"],
        STEP_UP_LIFETIME_SECONDS,
        1,
    )
    first_id = lab.env.call(
        "auth",
        insert_step_up_proof,
        identity["user_id"],
        session_id,
        "mfa-change",
        token_bytes(32),
        identity["credential_id"],
        identity["credential_version"],
        STEP_UP_LIFETIME_SECONDS,
        1,
    )
    assert first_id is not None
    scenario = Scenario(
        "cap", "auth", insert_step_up_proof, arguments, "step_up_proofs", first_id,
        "id", None, "step_up_proofs", 1,
    )

    session, expires_at = begin_before_expiry(lab, scenario, isolation)
    try:
        wait_until_clock_after(cursor, expires_at)
        moment = scalar(cursor, "SELECT clock_timestamp() AT TIME ZONE 'UTC'")
        # The proof counted when the transaction started; with the transaction
        # clock it would still count (the pre-fix cap would have refused)
        old_predicate = old_predicate_is_true(session, scenario)
        new_id = scenario.call(session.cursor)
        clock_after = session.scalar("SELECT clock_timestamp() AT TIME ZONE 'UTC'")
        session.commit()
    finally:
        session.close()

    assert old_predicate is True
    assert new_id is not None
    assert scalar(cursor, "SELECT COUNT(*) FROM step_up_proofs") == 2
    new_expires_at = scalar(
        cursor, "SELECT expires_at FROM step_up_proofs WHERE id = %s", (new_id,)
    )
    lifetime_start = new_expires_at - timedelta(seconds=STEP_UP_LIFETIME_SECONDS)
    assert lifetime_start >= moment
    assert lifetime_start <= clock_after


@pytest.mark.parametrize("isolation", ISOLATIONS)
def test_an_open_proof_still_counts_against_the_cap_in_an_old_transaction(
    definer_lab, app_database, isolation
):
    # Control of the test above: while the proof is open the cap refuses
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    identity, session_id = identity_with_session(lab, "cap.control.r2b@example.com")
    first_id = lab.env.call(
        "auth",
        insert_step_up_proof,
        identity["user_id"],
        session_id,
        "mfa-change",
        token_bytes(32),
        identity["credential_id"],
        identity["credential_version"],
        STEP_UP_LIFETIME_SECONDS,
        1,
    )
    assert first_id is not None
    arguments = (
        identity["user_id"],
        session_id,
        "mfa-change",
        token_bytes(32),
        identity["credential_id"],
        identity["credential_version"],
        STEP_UP_LIFETIME_SECONDS,
        1,
    )
    scenario = Scenario(
        "cap", "auth", insert_step_up_proof, arguments, "step_up_proofs", first_id,
        "id", None, "step_up_proofs", 1,
    )

    session, started_at = open_old_transaction(lab, scenario, isolation)
    try:
        refused = scenario.call(session.cursor)
        session.commit()
    finally:
        session.close()

    assert refused is None
    assert scalar(cursor, "SELECT COUNT(*) FROM step_up_proofs") == 1


# c. SINGLE USE UNDER PARALLEL CONSUMERS


@pytest.mark.parametrize("case", SINGLE_USE_CASES)
def test_parallel_consumptions_of_a_valid_record_succeed_exactly_once(
    definer_lab, app_database, case
):
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    scenario = build_case_scenario(lab, case)
    argument_sets = []
    for index in range(PARALLEL_CONSUMERS):
        argument_sets.append(scenario.arguments)

    results, errors = run_in_parallel(lab.env, scenario.role, scenario.function, argument_sets)

    assert errors == [None] * PARALLEL_CONSUMERS
    succeeded = 0
    for result in results:
        if result is not None:
            succeeded = succeeded + 1
    assert succeeded == 1
    assert scenario.markers(cursor) == 1


def expire_on_database_clock(cursor, table, row_id):
    # Moves a row of the lifecycle into the past, relative to the DATABASE
    # clock (the row may have been made with a far expiry). issued_at moves
    # back first so that the check expires_at > issued_at stays true. The table
    # name is a constant of the tests, and it is quoted as an identifier.
    cursor.execute(
        sql.SQL(
            "UPDATE {} SET issued_at = (clock_timestamp() AT TIME ZONE 'UTC') - interval '1 hour', "
            "expires_at = (clock_timestamp() AT TIME ZONE 'UTC') - interval '1 minute' "
            "WHERE id = %s"
        ).format(sql.Identifier(table)),
        (row_id,),
    )


@pytest.mark.parametrize("case", SINGLE_USE_CASES)
def test_parallel_consumptions_of_an_expired_record_all_fail(definer_lab, app_database, case):
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    scenario = build_case_scenario(lab, case)
    expire_on_database_clock(cursor, scenario.table, scenario.row_id)
    # The precondition: the owner sees the row as expired on the database clock
    expiry_row = rows(
        cursor,
        sql.SQL(
            "SELECT expires_at <= (clock_timestamp() AT TIME ZONE 'UTC') FROM {} WHERE id = %s"
        ).format(sql.Identifier(scenario.table)),
        (scenario.row_id,),
    )
    assert expiry_row == [(True,)]
    argument_sets = []
    for index in range(PARALLEL_CONSUMERS):
        argument_sets.append(scenario.arguments)

    results, errors = run_in_parallel(lab.env, scenario.role, scenario.function, argument_sets)

    assert errors == [None] * PARALLEL_CONSUMERS
    assert results == [None] * PARALLEL_CONSUMERS
    assert scenario.markers(cursor) == 0


# d. THE STATIC TRIPWIRE


def sql_text_of(path):
    # The text of every SQL string constant of a Python file (comments are not
    # part of the syntax tree)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    texts = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            if type(node.value) is str:
                upper = node.value.upper()
                if "SELECT" in upper or "INSERT" in upper:
                    texts.append(node.value)
    return "\n".join(texts)


def test_the_fixed_repositories_read_one_fresh_clock_per_statement_and_never_the_transaction_clock():
    for name in sorted(FIXED_REPOSITORIES.keys()):
        path = REPOSITORY_DIRECTORY / name
        source = path.read_text(encoding="utf-8")
        statements = sql_text_of(path)
        lowered = statements.lower()

        # No transaction clock anywhere in the file (not even in a comment)
        assert "CURRENT_TIMESTAMP" not in source.upper(), name
        # One reading of the database clock per statement
        assert statements.count("pg_catalog.clock_timestamp()") == FIXED_REPOSITORIES[name], name
        for forbidden in FORBIDDEN_SQL_CLOCKS:
            assert forbidden not in lowered, (name, forbidden)

        # A statement with two or more references reads the clock once in a
        # MATERIALIZED CTE; an inline reading has no CTE
        if name in CTE_REPOSITORIES:
            assert statements.count("WITH clock AS MATERIALIZED") == 1, name
            assert statements.count("CROSS JOIN clock AS clk") == 1, name
        else:
            assert "WITH clock" not in statements, name
            assert "clk." not in statements, name

        # Every comparison of an expiry with the clock is strict (equality is
        # refused), and no line that reads the clock compares with ">=" or "<"
        found_expiry_lines = 0
        for line in statements.splitlines():
            reads_clock = "clk.now_tz" in line or "pg_catalog.clock_timestamp()" in line
            if not reads_clock:
                continue
            assert ">=" not in line, (name, line)
            assert "<" not in line, (name, line)
            if "expires_at" in line:
                assert "expires_at > (" in line, (name, line)
                found_expiry_lines = found_expiry_lines + 1
        assert found_expiry_lines >= 1, name

        # The proof issue keeps issued_at at its column default
        if name == "insert_step_up_proof.py":
            assert "issued_at" not in lowered


# e. PRIVILEGES AND THE SESSION


def test_the_privileges_of_the_touched_tables_did_not_change():
    for capability in sorted(postgres_permissions.RUNTIME_CAPABILITIES.keys()):
        actual = postgres_permissions.get_runtime_privileges(capability)
        expected = EXPECTED_RUNTIME_PRIVILEGES.get(capability, {})
        for table in TOUCHED_TABLES:
            assert actual.get(table) == expected.get(table), (capability, table)

    for table in TOUCHED_TABLES:
        actual = postgres_permissions.APP_COLUMN_PRIVILEGES.get(table)
        assert actual == EXPECTED_APP_PRIVILEGES.get(table), table


def test_the_activation_capability_gained_no_privilege_on_the_touched_tables():
    # The change of EXPECTED_RUNTIME_PRIVILEGES["activation"] is only a
    # reduction: every privilege and column that the registered matrix holds on
    # a touched table was held before, and no new table appeared.
    actual = postgres_permissions.get_runtime_privileges("activation")
    for table in TOUCHED_TABLES:
        registered = actual.get(table)
        if registered is None:
            continue
        earlier = OLD_ACTIVATION_PRIVILEGES.get(table)
        assert earlier is not None, table
        for privilege in registered:
            assert privilege in earlier, (table, privilege)
            for column in registered[privilege]:
                assert column in earlier[privilege], (table, privilege, column)


def test_the_activation_and_verifier_logins_hold_no_privilege_on_the_touched_tables(setting):
    # The live roles of the candidate: no privilege of any kind on a touched
    # table, in the catalog (table and column level) and by a real statement.
    env = setting.env
    cursor = env.cursor
    logins = (
        ("activation", env.activation_role, env.connect_activation),
        ("verifier", env.verifier_role, env.connect_verifier),
    )
    table_privileges = (
        "SELECT",
        "INSERT",
        "UPDATE",
        "DELETE",
        "TRUNCATE",
        "REFERENCES",
        "TRIGGER",
    )
    column_privileges = ("SELECT", "INSERT", "UPDATE", "REFERENCES")
    for label, role, connect in logins:
        for table in TOUCHED_TABLES:
            for privilege in table_privileges:
                assert scalar(
                    cursor,
                    "SELECT has_table_privilege(%s::name, %s::text, %s::text)",
                    (role, table, privilege),
                ) is False, (label, table, privilege)
            for privilege in column_privileges:
                assert scalar(
                    cursor,
                    "SELECT has_any_column_privilege(%s::name, %s::text, %s::text)",
                    (role, table, privilege),
                ) is False, (label, table, privilege)

            # A real statement: refused with 42501 (insufficient privilege)
            connection = connect()
            try:
                connection.autocommit = True
                refused_with = None
                try:
                    connection.execute(sql.SQL("SELECT 1 FROM {} LIMIT 1").format(sql.Identifier(table)))
                except psycopg.errors.InsufficientPrivilege as error:
                    refused_with = error.sqlstate
                assert refused_with == "42501", (label, table)
            finally:
                connection.close()


def test_no_runtime_capability_can_update_a_session():
    # An expired session cannot be revived: no capability updates the expiry,
    # and the table has no last-use column that a last-use update could use
    for capability in sorted(postgres_permissions.RUNTIME_CAPABILITIES.keys()):
        actual = postgres_permissions.get_runtime_privileges(capability)
        privileges = actual.get("sessions", {})
        assert "UPDATE" not in privileges, capability
        assert "TRUNCATE" not in privileges, capability
    app_privileges = postgres_permissions.APP_COLUMN_PRIVILEGES["sessions"]
    assert "UPDATE" not in app_privileges
    assert "DELETE" not in app_privileges


def test_the_live_roles_hold_no_update_privilege_on_a_session_and_the_table_has_no_last_use_column(
    definer_lab, app_database
):
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor

    columns = []
    for row in rows(
        cursor,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = 'sessions' "
        "ORDER BY column_name",
    ):
        columns.append(row[0])
    assert columns == EXPECTED_SESSION_COLUMNS

    names = [lab.app_user]
    for capability in ("auth", "auth_state", "credential", "recovery", "activation"):
        names.append(lab.roles.name(capability))
    for name in names:
        assert scalar(
            cursor, "SELECT has_any_column_privilege(%s, 'sessions', 'UPDATE')", (name,)
        ) is False
        assert scalar(cursor, "SELECT has_table_privilege(%s, 'sessions', 'DELETE')", (name,)) is False


# THE LAB OF THE REPOSITORY AND SERVICE TESTS


def prepare_lab(definer_lab, app_database):
    # The lab of the definer attack tests plus the application account (with
    # the grants of a real installation)
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    definer_lab.connect_app = connect_as_app
    definer_lab.app_user = app_user
    return definer_lab


class SignedInWorld:
    # An active identity with a real session row and the context that a
    # validation of that session would give (the policy end is one hour away)
    def __init__(self, identity, context):
        self.identity = identity
        self.context = context


def signed_in_world(lab, email):
    identity = insert_active_identity(lab.cursor, email, False)
    context = make_context(lab.cursor, identity["user_id"])
    return SignedInWorld(identity, context)


def issue_proof(lab, world, purpose):
    # A real proof row for the session of the context (the owner issues it, as
    # the repository does). Returns (token, proof id).
    token = generate_token()
    proof_id = insert_step_up_proof(
        lab.cursor,
        world.identity["user_id"],
        world.context.session_id,
        purpose,
        hash_step_up_token(token),
        world.identity["credential_id"],
        world.identity["credential_version"],
        STEP_UP_LIFETIME_SECONDS,
        3,
    )
    assert proof_id is not None
    return token, proof_id


# f. A SERVICE THAT WAITS FOR A FENCE PAST AN EXPIRY


@pytest.mark.parametrize("target", ["proof", "session"])
def test_a_password_change_that_waits_for_the_fence_past_the_expiry_is_refused(
    definer_lab, app_database, target, monkeypatch
):
    # S1 at the service level. The proof and the session are valid when the
    # request starts (the read of the proof, Argon2id) and the request then
    # waits for the account fence. The expiry passes during the wait.
    allow_long_fence_waits(monkeypatch, password_change)
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    world = signed_in_world(lab, "change.password.r2b@example.com")
    user_id = world.identity["user_id"]
    token, proof_id = issue_proof(lab, world, "password-change")
    table = "step_up_proofs"
    row_id = proof_id
    if target == "session":
        table = "sessions"
        row_id = world.context.session_id
    fingerprint = factor_fingerprint(cursor, user_id)
    action = CapturedCall(
        password_change.change_password,
        world.context,
        token,
        NEW_PASSWORD,
        lab.roles.connect("credential"),
        DEFAULT_BLOCKLIST,
    )

    outcome, before = run_service_wait(
        lab, AccountFenceHolder(lab, user_id), ExpirySetter(cursor, table, row_id),
        action, SERVICE_MARGINS,
    )

    assert outcome[0] == "result"
    assert outcome[1].reason == password_change.REASON_STEP_UP_REQUIRED
    # The password, its version and the generation are unchanged, no marker
    # was written and no session was revoked
    assert factor_fingerprint(cursor, user_id) == fingerprint
    assert scalar(cursor, "SELECT COUNT(*) FROM step_up_proof_consumptions") == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM session_revocations") == 0
    assert changed_tables(before, database_snapshot(cursor)) == []


def test_a_password_change_that_waits_for_the_fence_inside_the_expiry_succeeds(
    definer_lab, app_database
):
    # Control: the same wait, released long before the expiry
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    world = signed_in_world(lab, "change.password.control.r2b@example.com")
    user_id = world.identity["user_id"]
    token, proof_id = issue_proof(lab, world, "password-change")
    version_before = world.identity["credential_version"]
    action = CapturedCall(
        password_change.change_password,
        world.context,
        token,
        NEW_PASSWORD,
        lab.roles.connect("credential"),
        DEFAULT_BLOCKLIST,
    )

    outcome, before = run_service_wait(
        lab, AccountFenceHolder(lab, user_id),
        ExpirySetter(cursor, "step_up_proofs", proof_id), action, CONTROL_MARGINS,
        pass_expiry=False,
    )

    assert outcome[0] == "result"
    assert outcome[1].reason == password_change.REASON_CHANGED
    assert scalar(cursor, "SELECT COUNT(*) FROM step_up_proof_consumptions") == 1
    assert scalar(
        cursor, "SELECT version FROM password_credentials WHERE user_id = %s", (user_id,)
    ) == version_before + 1


def password_reset_action(setting, token, code):
    runtime = setting.env.runtime
    return CapturedCall(
        password_reset.complete_password_reset,
        token,
        NEW_PASSWORD,
        code,
        None,
        make_source(),
        runtime.lifecycle_token_limiter,
        runtime.mfa_limiter,
        runtime.recovery_limiter,
        runtime.recovery_connect,
        runtime.mfa_connect,
        runtime.key_provider,
        runtime.scope_id,
        runtime.recovery_digester,
        DEFAULT_BLOCKLIST,
        runtime.session_policy,
        clock=runtime.clock,
    )


def prepared_reset(setting):
    # A password reset of the member account and a correct code for it. The
    # clock moves on first, so the code is of a newer step than the last one.
    env = setting.env
    account = setting.member
    token = request_reset(env, account.email)
    reset_id = scalar(
        env.cursor,
        "SELECT id FROM password_resets WHERE user_id = %s ORDER BY id DESC LIMIT 1",
        (account.user_id,),
    )
    env.clock.advance(timedelta(seconds=STEP_SECONDS))
    code = code_at(account.seed, env.clock)
    return token, reset_id, code


def credential_of(cursor, user_id):
    return rows(
        cursor,
        "SELECT version, md5(verifier) FROM password_credentials WHERE user_id = %s",
        (user_id,),
    )


def test_a_password_reset_that_waits_for_the_fence_past_the_expiry_is_refused(
    setting, monkeypatch
):
    # S3 at the service level: the reset is open when the request reads it and
    # when Argon2id has run; the expiry passes while the request waits.
    allow_long_fence_waits(monkeypatch, password_reset)
    env = setting.env
    account = setting.member
    lab_like = env
    token, reset_id, code = prepared_reset(setting)
    credential_before = credential_of(env.cursor, account.user_id)
    action = password_reset_action(setting, token, code)

    outcome, before = run_service_wait(
        lab_like, AccountFenceHolder(env, account.user_id),
        ExpirySetter(env.cursor, "password_resets", reset_id), action, SERVICE_MARGINS,
    )

    assert outcome[0] == "result"
    assert outcome[1].reason == password_reset.REASON_REFUSED
    assert outcome[1].completed is False
    assert credential_of(env.cursor, account.user_id) == credential_before
    assert env.count("password_reset_consumptions") == 0
    assert changed_tables(before, database_snapshot(env.cursor)) == []


def test_a_password_reset_that_waits_for_the_fence_inside_the_expiry_completes(setting):
    # Control of the test above
    env = setting.env
    account = setting.member
    token, reset_id, code = prepared_reset(setting)
    version_before = credential_of(env.cursor, account.user_id)[0][0]
    action = password_reset_action(setting, token, code)

    outcome, before = run_service_wait(
        env, AccountFenceHolder(env, account.user_id),
        ExpirySetter(env.cursor, "password_resets", reset_id), action, CONTROL_MARGINS,
        pass_expiry=False,
    )

    assert outcome[0] == "result"
    assert outcome[1].reason == password_reset.REASON_RESET
    assert env.count("password_reset_consumptions") == 1
    assert credential_of(env.cursor, account.user_id)[0][0] == version_before + 1


class ProvisioningWorld:
    def __init__(self, identity, context, gate, hook):
        self.identity = identity
        self.context = context
        self.gate = gate
        self.hook = hook


def provisioning_world(lab):
    # A founder with the platform permission, a real session and a context
    identity = insert_active_identity(lab.cursor, "founder.r2b@example.com", False)
    lab.cursor.execute(
        "INSERT INTO platform_permissions (user_id, permission, sequence, operator_reference) "
        "VALUES (%s, %s, 1, 'TEST-R2B')",
        (identity["user_id"], PERMISSION),
    )
    context = make_context(lab.cursor, identity["user_id"])
    return ProvisioningWorld(identity, context, ProvisioningGate(), RecordingHook())


def provisioning_action(lab, world, token, request_key=None):
    if request_key is None:
        request_key = uuid4()
    return CapturedCall(
        provision_organization,
        world.context,
        "R2B Care",
        "home_assistance",
        request_key,
        token,
        world.gate,
        world.hook,
        lab.connect_app,
    )


def provisioning_counts(cursor):
    return (
        scalar(cursor, "SELECT COUNT(*) FROM organizations"),
        scalar(cursor, "SELECT COUNT(*) FROM organization_memberships"),
        scalar(cursor, "SELECT COUNT(*) FROM organization_provisioning_requests"),
        scalar(cursor, "SELECT COUNT(*) FROM step_up_proof_consumptions"),
    )


def test_a_provisioning_that_waits_for_the_fence_past_the_session_expiry_is_denied(
    definer_lab, app_database
):
    # S6 (select_platform_authorization): the context of the request still
    # has a policy end an hour away, so only the session expiry of the
    # database statement can refuse
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    world = provisioning_world(lab)
    user_id = world.identity["user_id"]
    token, proof_id = issue_proof(
        lab, SignedInWorld(world.identity, world.context), PROVISION_PURPOSE
    )
    counts = provisioning_counts(cursor)
    action = provisioning_action(lab, world, token)

    outcome, before = run_service_wait(
        lab, AccountFenceHolder(lab, user_id),
        ExpirySetter(cursor, "sessions", world.context.session_id), action, SERVICE_MARGINS,
    )

    assert outcome == ("error", PlatformAccessDeniedError)
    assert world.hook.organizations == []
    assert provisioning_counts(cursor) == counts
    assert changed_tables(before, database_snapshot(cursor)) == []


def test_a_provisioning_that_waits_for_the_fence_inside_the_session_expiry_succeeds(
    definer_lab, app_database
):
    # Control of the test above
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    world = provisioning_world(lab)
    token, proof_id = issue_proof(
        lab, SignedInWorld(world.identity, world.context), PROVISION_PURPOSE
    )
    counts = provisioning_counts(cursor)
    action = provisioning_action(lab, world, token)

    outcome, before = run_service_wait(
        lab, AccountFenceHolder(lab, world.identity["user_id"]),
        ExpirySetter(cursor, "sessions", world.context.session_id), action, CONTROL_MARGINS,
        pass_expiry=False,
    )

    assert outcome[0] == "result"
    assert len(world.hook.organizations) == 1
    after = provisioning_counts(cursor)
    assert after[0] == counts[0] + 1
    assert after[1] == counts[1] + 1
    assert after[2] == counts[2] + 1
    assert after[3] == counts[3] + 1


@pytest.mark.parametrize("passes", [True, False])
def test_the_policy_end_of_the_context_is_checked_again_after_the_fence(
    definer_lab, app_database, monkeypatch, passes
):
    # P1. The policy end of the context is checked before the transaction and
    # again after the fence and the platform check. The server clock is moved
    # past the policy end while the request waits for the fence (the database
    # session is valid all the time), so only the second check can refuse.
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    world = provisioning_world(lab)
    token, proof_id = issue_proof(
        lab, SignedInWorld(world.identity, world.context), PROVISION_PURPOSE
    )
    counts = provisioning_counts(cursor)
    movable = MovableNow()
    monkeypatch.setattr(authorization, "_now", movable)
    before_release = KeepClock()
    if passes:
        before_release = ShiftNow(movable, timedelta(hours=2))
    holder = hold_account_fence(lab, world.identity["user_id"])

    outcome = run_with_held_fence(
        cursor, holder, provisioning_action(lab, world, token), before_release
    )

    if passes:
        # The policy end passed during the wait: denied, nothing was written
        assert outcome == ("error", PlatformAccessDeniedError)
        assert world.hook.organizations == []
        assert provisioning_counts(cursor) == counts
    else:
        # Control: no shift, the same wait, the organization is made
        assert outcome[0] == "result"
        assert len(world.hook.organizations) == 1
        assert provisioning_counts(cursor)[0] == counts[0] + 1


@pytest.mark.parametrize("passes", [True, False])
def test_the_policy_end_is_checked_before_the_replay_of_a_provisioning_request(
    definer_lab, app_database, monkeypatch, passes
):
    # P1 and the replay read. The policy end of the context is checked after
    # the fence and BEFORE the replay check, so a context whose policy end has
    # passed cannot learn (or re-trigger the key hook for) an organization
    # through a replay of an earlier request. The first request succeeds; the
    # same request key and body are then sent again behind a held account
    # fence while the server clock passes the policy end.
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    world = provisioning_world(lab)
    token, proof_id = issue_proof(
        lab, SignedInWorld(world.identity, world.context), PROVISION_PURPOSE
    )
    request_key = uuid4()
    first = provisioning_action(lab, world, token, request_key)()
    assert first[0] == "result"
    assert first[1].replayed is False
    assert len(world.hook.organizations) == 1
    counts = provisioning_counts(cursor)

    movable = MovableNow()
    monkeypatch.setattr(authorization, "_now", movable)
    before_release = KeepClock()
    if passes:
        before_release = ShiftNow(movable, timedelta(hours=2))
    holder = hold_account_fence(lab, world.identity["user_id"])

    outcome = run_with_held_fence(
        cursor, holder, provisioning_action(lab, world, token, request_key), before_release
    )

    assert provisioning_counts(cursor) == counts
    if passes:
        # Denied: no answer about the earlier organization, no second hook call
        assert outcome == ("error", PlatformAccessDeniedError)
        assert len(world.hook.organizations) == 1
    else:
        # Control: the replay of the same request is recognized as a replay
        assert outcome[0] == "result"
        assert outcome[1].replayed is True
        assert outcome[1].organization_id == first[1].organization_id


def test_a_write_authorization_that_waits_for_the_fence_past_the_session_expiry_is_denied(
    definer_lab, app_database
):
    # S6 (select_authorization_state): the context says that the session is
    # valid for an hour; only the flag of the SQL statement (session expiry
    # read after the fence) can refuse the request that started earlier
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    identity = insert_active_identity(cursor, "write.r2b@example.com", False)
    organization_id = insert_organization(cursor, "R2B write organization")
    insert_membership(cursor, organization_id, identity["user_id"], "worker")
    context = make_context(cursor, identity["user_id"])
    access = OrganizationAccess(context, organization_id)
    fence_before = scalar(
        cursor,
        "SELECT fence_version FROM organization_memberships "
        "WHERE organization_id = %s AND user_id = %s",
        (organization_id, identity["user_id"]),
    )
    action = AuthorizeWriteAction(lab.connect_app, access)

    outcome, before = run_service_wait(
        lab, MembershipFenceHolder(lab, organization_id, identity["user_id"]),
        ExpirySetter(cursor, "sessions", context.session_id), action, SERVICE_MARGINS,
    )

    assert outcome == ("error", OrganizationAccessDeniedError)
    assert scalar(
        cursor,
        "SELECT fence_version FROM organization_memberships "
        "WHERE organization_id = %s AND user_id = %s",
        (organization_id, identity["user_id"]),
    ) == fence_before
    assert changed_tables(before, database_snapshot(cursor)) == []


def test_a_write_authorization_that_waits_for_the_fence_inside_the_session_expiry_is_granted(
    definer_lab, app_database
):
    # Control of the test above
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    identity = insert_active_identity(cursor, "write.control.r2b@example.com", False)
    organization_id = insert_organization(cursor, "R2B write control organization")
    insert_membership(cursor, organization_id, identity["user_id"], "worker")
    context = make_context(cursor, identity["user_id"])
    access = OrganizationAccess(context, organization_id)
    action = AuthorizeWriteAction(lab.connect_app, access)

    outcome, before = run_service_wait(
        lab, MembershipFenceHolder(lab, organization_id, identity["user_id"]),
        ExpirySetter(cursor, "sessions", context.session_id), action, CONTROL_MARGINS,
        pass_expiry=False,
    )

    assert outcome == ("result", identity["user_id"])


def test_a_step_up_issue_that_waits_past_the_session_expiry_issues_no_proof(
    setting, monkeypatch
):
    # S5 at the service level. The issue takes a lock first: its first
    # statement records the TOTP step, and a holder that keeps an uncommitted
    # row of the same step makes it wait. The password and the code were
    # verified before; the session expires during the wait; the statement that
    # inserts the proof then refuses (fresh clock) and the whole transaction,
    # including the step, is rolled back.
    allow_long_fence_waits(monkeypatch, step_up)
    env = setting.env
    account = setting.member
    runtime = env.runtime
    browser = sign_in(env, account)
    outcome = security_context.establish_security_context(
        browser.session_token, env.auth, runtime.session_policy, env.clock
    )
    context = outcome.context
    assert context is not None
    env.clock.advance(timedelta(seconds=STEP_SECONDS))
    code = code_at(account.seed, env.clock)
    step = get_time_step(env.clock.now)
    authenticator_id = scalar(
        env.cursor,
        "SELECT id FROM mfa_authenticators WHERE user_id = %s ORDER BY id DESC LIMIT 1",
        (account.user_id,),
    )
    steps_before = env.count("mfa_totp_steps")
    proofs_before = env.count("step_up_proofs")
    action = CapturedCall(
        runtime.lifecycle.issue_step_up,
        runtime,
        context,
        "password-change",
        account.password,
        code,
        make_source(),
    )

    result, before = run_service_wait(
        env, TotpStepHolder(env, authenticator_id, step),
        ExpirySetter(env.cursor, "sessions", context.session_id), action, SERVICE_MARGINS,
    )

    assert result == ("result", None)
    assert env.count("mfa_totp_steps") == steps_before
    assert env.count("step_up_proofs") == proofs_before
    assert changed_tables(before, database_snapshot(env.cursor)) == []


def test_a_step_up_issue_that_waits_inside_the_session_expiry_issues_a_proof(setting):
    # Control of the test above
    env = setting.env
    account = setting.member
    runtime = env.runtime
    browser = sign_in(env, account)
    outcome = security_context.establish_security_context(
        browser.session_token, env.auth, runtime.session_policy, env.clock
    )
    context = outcome.context
    assert context is not None
    env.clock.advance(timedelta(seconds=STEP_SECONDS))
    code = code_at(account.seed, env.clock)
    step = get_time_step(env.clock.now)
    authenticator_id = scalar(
        env.cursor,
        "SELECT id FROM mfa_authenticators WHERE user_id = %s ORDER BY id DESC LIMIT 1",
        (account.user_id,),
    )
    proofs_before = env.count("step_up_proofs")
    action = CapturedCall(
        runtime.lifecycle.issue_step_up,
        runtime,
        context,
        "password-change",
        account.password,
        code,
        make_source(),
    )

    result, before = run_service_wait(
        env, TotpStepHolder(env, authenticator_id, step),
        ExpirySetter(env.cursor, "sessions", context.session_id), action, CONTROL_MARGINS,
        pass_expiry=False,
    )

    assert result[0] == "result"
    assert result[1] is not None
    assert env.count("step_up_proofs") == proofs_before + 1


# 7. THE R2 NIT: AN ACTIVATION THAT WAITED PAST THE PROCESS EXPIRY


def completion_action(setting, process_token, authenticator_id, code):
    runtime = setting.env.runtime
    return CapturedCall(
        account_activation.complete_activation,
        process_token,
        authenticator_id,
        code,
        make_source(),
        runtime.mfa_limiter,
        runtime.activation_connect,
        runtime.mfa_connect,
        runtime.key_provider,
        runtime.scope_id,
        runtime.recovery_digester,
        runtime.session_policy,
        clock=runtime.clock,
        # R03D: the completion runs on the verifier connection (the pre-read
        # read_activation_process and complete_verified_activation). Without
        # this connection the service refuses at once (wiring), so the wait
        # for the guard would never happen.
        verifier_connect=runtime.activation_verifier_connect,
        # F-R04 (6eaf722): the completion counts the process token first; a
        # missing limiter is "unavailable" before any wait, as in
        # carelog/security/lifecycle_api.py.
        token_limiter=runtime.lifecycle_token_limiter,
    )


def test_a_completion_that_waited_for_the_guard_past_the_process_expiry_answers_refused(
    setting,
):
    # The process and its pre-read (read_activation_process, verifier
    # connection) are valid when the call starts. The call waits for the
    # platform guard inside complete_verified_activation (verifier connection,
    # definer function), and the process expires during the wait. The function
    # answers NULL, which the service turns into REFUSED (the fresh clock of
    # the definer function decides, not the transaction clock). The answer is
    # never INVALID_CODE, which would invite another attempt with the same
    # dead process. The wait is seen by wait_for_waiter_before_expiry, which
    # filters by database and holder pid and not by login, so it also sees a
    # wait of the verifier login.
    env = setting.env
    process_token, authenticator_id, code = started_activation(
        setting, "r2b.nit@example.com"
    )
    activation_id = scalar(env.cursor, "SELECT id FROM account_activations ORDER BY id DESC LIMIT 1")
    completions = env.count("account_activation_completions")
    user_id = scalar(env.cursor, "SELECT user_id FROM account_activations WHERE id = %s", (activation_id,))
    action = completion_action(setting, process_token, authenticator_id, code)

    outcome, before = run_service_wait(
        env, PlatformGuardHolder(env),
        ExpirySetter(env.cursor, "account_activations", activation_id), action,
        BOUNDED_WAIT_MARGINS,
    )

    assert outcome[0] == "result"
    assert outcome[1].reason == account_activation.REASON_REFUSED
    assert outcome[1].code_set is None
    assert env.count("account_activation_completions") == completions
    assert scalar(env.cursor, "SELECT lifecycle_state FROM users WHERE id = %s", (user_id,)) == "pending"
    assert changed_tables(before, database_snapshot(env.cursor)) == []


def test_a_completion_that_waited_for_the_guard_inside_the_process_expiry_succeeds(setting):
    # Control of the test above: the same wait, released long before the expiry
    env = setting.env
    process_token, authenticator_id, code = started_activation(
        setting, "r2b.nit.control@example.com"
    )
    activation_id = scalar(env.cursor, "SELECT id FROM account_activations ORDER BY id DESC LIMIT 1")
    completions = env.count("account_activation_completions")
    action = completion_action(setting, process_token, authenticator_id, code)

    outcome, before = run_service_wait(
        env, PlatformGuardHolder(env),
        ExpirySetter(env.cursor, "account_activations", activation_id), action,
        CONTROL_MARGINS, pass_expiry=False,
    )

    assert outcome[0] == "result"
    assert outcome[1].reason == account_activation.REASON_ACTIVATED
    assert env.count("account_activation_completions") == completions + 1


# 7b. THE BOUNDED PRE-READS OF R03D (F-05) IN AN OLD TRANSACTION
#
# The activation login reads an invitation only through
# carelog_definer.read_invitation_summary and the verifier login reads an
# activation process only through carelog_definer.read_activation_process. Both
# answer is_open. Neither login can read the tables, so the old predicate
# cannot be run by the test as a plain SELECT; the transaction clock is shown
# with transaction_timestamp() instead. The decision must use the fresh clock
# of the database function, at every isolation level.

BOUNDED_READ_CASES = ["invitation_summary", "activation_process"]


class BoundedRead:
    # One bounded pre-read: the login that runs it, the repository wrapper, the
    # row whose expiry the test moves and the raw token
    def __init__(self, connect, function, table, row_id, raw_token):
        self.connect = connect
        self.function = function
        self.table = table
        self.row_id = row_id
        self.raw_token = raw_token

    def call(self, cursor):
        return self.function(cursor, self.raw_token)


def build_bounded_read(setting, case):
    env = setting.env
    if case == "invitation_summary":
        token = invite_by_owner(setting, "r2b.bounded.summary@example.com")
        row_id = scalar(env.cursor, "SELECT id FROM invitations ORDER BY id DESC LIMIT 1")
        return BoundedRead(
            env.connect_activation, read_invitation_summary, "invitations", row_id,
            decode_lifecycle_token(token),
        )
    if case == "activation_process":
        process_token, authenticator_id, code = started_activation(
            setting, "r2b.bounded.process@example.com"
        )
        row_id = scalar(env.cursor, "SELECT id FROM account_activations ORDER BY id DESC LIMIT 1")
        return BoundedRead(
            env.connect_verifier, read_activation_process, "account_activations", row_id,
            decode_lifecycle_token(process_token),
        )
    raise AssertionError("unknown case")


def begin_bounded_read_before_expiry(cursor, probe, isolation):
    # As begin_before_expiry of the repository tests: the connection is opened
    # first, the owner sets the expiry, and the first statement of the
    # transaction (it fixes the snapshot of REPEATABLE READ and SERIALIZABLE)
    # shows that the start and the clock are both still before the expiry. A
    # slow machine repeats the attempt with a doubled margin. Returns
    # (session, expires_at).
    session = RoleSession(probe.connect, isolation_level_of(isolation))
    margin_seconds = FROZEN_MARGIN_SECONDS
    attempt = 0
    try:
        while attempt < MAX_EXPIRY_ATTEMPTS:
            expires_at = set_expiry_of(
                cursor, probe.table, "expires_at", probe.row_id, margin_text(margin_seconds)
            )
            if first_statement(session, expires_at) is True:
                return session, expires_at
            session.rollback()
            margin_seconds = margin_seconds * 2
            attempt = attempt + 1
    except BaseException:
        session.close()
        raise
    session.close()
    pytest.fail("The transaction could not start before the expiry")


@pytest.mark.parametrize("isolation", ISOLATIONS)
@pytest.mark.parametrize("case", BOUNDED_READ_CASES)
def test_a_bounded_read_in_an_old_transaction_after_the_expiry_says_not_open(
    setting, case, isolation
):
    cursor = setting.env.cursor
    probe = build_bounded_read(setting, case)

    session, expires_at = begin_bounded_read_before_expiry(cursor, probe, isolation)
    try:
        wait_until_clock_after(cursor, expires_at)
        # The transaction clock is still before the expiry: a decision on it
        # would have said "open"
        transaction_clock_is_before = session.scalar(
            "SELECT (transaction_timestamp() AT TIME ZONE 'UTC') < %s", (expires_at,)
        )
        before = database_snapshot(cursor)
        result = probe.call(session.cursor)
        session.commit()
    finally:
        session.close()

    assert transaction_clock_is_before is True
    assert result is not None
    assert result["is_open"] is False
    assert changed_tables(before, database_snapshot(cursor)) == []


@pytest.mark.parametrize("isolation", ISOLATIONS)
@pytest.mark.parametrize("case", BOUNDED_READ_CASES)
def test_a_bounded_read_in_an_old_transaction_inside_the_expiry_says_open(
    setting, case, isolation
):
    # Control of the test above: the same old transaction, a far expiry
    cursor = setting.env.cursor
    probe = build_bounded_read(setting, case)
    set_expiry_of(cursor, probe.table, "expires_at", probe.row_id, "1 day")

    session = RoleSession(probe.connect, isolation_level_of(isolation))
    try:
        started_at = session.scalar("SELECT transaction_timestamp() AT TIME ZONE 'UTC'")
        wait_until_clock_after(cursor, started_at + OLD_TRANSACTION_DELAY)
        result = probe.call(session.cursor)
        session.commit()
    finally:
        session.close()

    assert result is not None
    assert result["is_open"] is True


@pytest.mark.parametrize("case", BOUNDED_READ_CASES)
def test_a_bounded_read_with_an_expiry_one_microsecond_ahead_says_not_open(setting, case):
    # The exact boundary: the expiry is past on the database clock before the
    # call, in a new transaction
    cursor = setting.env.cursor
    probe = build_bounded_read(setting, case)
    expires_at = set_expiry_of(cursor, probe.table, "expires_at", probe.row_id, "1 microsecond")
    wait_until_clock_after(cursor, expires_at)

    session = RoleSession(probe.connect)
    try:
        result = probe.call(session.cursor)
        session.commit()
    finally:
        session.close()

    assert result is not None
    assert result["is_open"] is False


# g. THE SERVICE CLOCK IS READ AFTER THE FENCES (P2, P3, P4) AND AFTER THE
# STATE READ (P5)


def pending_enrollment(env, clock_value):
    # A pending first authenticator of a new identity and a correct code for it
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    authorization_value = authorization_for(user_id)
    started = mfa_enrollment.begin_first_enrollment(
        authorization_value,
        env.auth,
        env.mfa,
        env.provider,
        SCOPE_ID,
        WIDE_POLICY,
        clock_value,
    )
    assert started.reason == mfa_enrollment.REASON_STARTED
    seed = seed_bytes(started.pending)
    authenticator_id = started.pending.authenticator_id
    return user_id, authorization_value, authenticator_id, code_at(seed, clock_value)


def confirm_action(env, clock_value, authorization_value, authenticator_id, code):
    return CapturedCall(
        mfa_enrollment.confirm_enrollment,
        authorization_value,
        authenticator_id,
        code,
        SOURCE,
        make_limiter(FakeClock(datetime.now(timezone.utc).replace(microsecond=0))),
        env.auth,
        env.state,
        env.mfa,
        env.provider,
        SCOPE_ID,
        WIDE_POLICY,
        clock_value,
    )


def enrollment_rows(cursor):
    return (
        count_rows(cursor, "mfa_authenticator_activations"),
        count_rows(cursor, "mfa_totp_steps"),
    )


def test_an_enrollment_that_ended_while_the_confirmation_waited_for_the_fence_is_refused(
    env, clock, connect_to_test_postgres
):
    # P2, the enrollment expiry. The authenticator is valid when the request
    # starts and expires (the owner shortens the enrollment, the lifetime is not
    # extended) during the wait for the fence. The service clock moves past it
    # but stays inside the TOTP window, so only the expiry can refuse. The
    # expiry and the window are judged on the clock that is read after the
    # fence.
    user_id, authorization_value, authenticator_id, code = pending_enrollment(env, clock)
    ends_at = clock.now + timedelta(seconds=5)
    env.cursor.execute(
        "UPDATE mfa_authenticators SET enrollment_expires_at = %s WHERE id = %s",
        (ends_at.replace(tzinfo=None), authenticator_id),
    )
    holder = hold_account_fence(HolderEnvironment(env.cursor, connect_to_test_postgres), user_id)
    action = confirm_action(env, clock, authorization_value, authenticator_id, code)

    outcome = run_with_held_fence(
        env.cursor, holder, action, AdvanceClock(clock, timedelta(seconds=10))
    )

    assert outcome[0] == "result"
    # The expiry is judged inside the statement that records the step, so the
    # answer is the same as for a code that is out of the window
    assert outcome[1].reason == mfa_enrollment.REASON_INVALID_CODE
    assert enrollment_rows(env.cursor) == (0, 0)


def test_a_code_that_left_the_window_while_the_confirmation_waited_for_the_fence_is_refused(
    env, clock, connect_to_test_postgres
):
    # P2, the TOTP window. The step of the code is the step of the clock when
    # the request starts. During the wait the clock moves two steps on (the
    # window is plus or minus one step), so the step is out of the window of
    # the clock that is read after the fence. The enrollment is still valid.
    user_id, authorization_value, authenticator_id, code = pending_enrollment(env, clock)
    holder = hold_account_fence(HolderEnvironment(env.cursor, connect_to_test_postgres), user_id)
    action = confirm_action(env, clock, authorization_value, authenticator_id, code)

    outcome = run_with_held_fence(
        env.cursor, holder, action, AdvanceClock(clock, timedelta(seconds=2 * STEP_SECONDS))
    )

    assert outcome[0] == "result"
    assert outcome[1].reason == mfa_enrollment.REASON_INVALID_CODE
    assert enrollment_rows(env.cursor) == (0, 0)


@pytest.mark.parametrize("advance_seconds", [0, STEP_SECONDS])
def test_a_confirmation_that_waits_for_the_fence_inside_the_window_activates(
    env, clock, connect_to_test_postgres, advance_seconds
):
    # Controls: no movement, and a movement of one step (still inside the
    # window), do activate the authenticator
    user_id, authorization_value, authenticator_id, code = pending_enrollment(env, clock)
    holder = hold_account_fence(HolderEnvironment(env.cursor, connect_to_test_postgres), user_id)
    action = confirm_action(env, clock, authorization_value, authenticator_id, code)

    outcome = run_with_held_fence(
        env.cursor, holder, action, AdvanceClock(clock, timedelta(seconds=advance_seconds))
    )

    assert outcome[0] == "result"
    assert outcome[1].reason == mfa_enrollment.REASON_ACTIVATED
    assert enrollment_rows(env.cursor) == (1, 1)


class RecoveryWorld:
    def __init__(self, proof_token, authenticator_id, code):
        self.proof_token = proof_token
        self.authenticator_id = authenticator_id
        self.code = code


def started_recovery(setting):
    # A recovery code was redeemed (a proof, no session) and a replacement
    # authenticator was started. Returns what the completion needs.
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    challenger = start_challenge(account)
    redeemed = challenger.post(RECOVERY_PATH, {"recovery_code": codes[0]})
    assert redeemed.status_code == 200
    started = challenger.post(RECOVERY_START_PATH)
    assert started.status_code == 200
    enrollment = started.json()
    seed = seed_of(enrollment)
    proof_token = challenger.cookies[RECOVERY_COOKIE_NAME]
    return RecoveryWorld(proof_token, enrollment["authenticator_id"], code_at(seed, env.clock))


def recovery_action(setting, world):
    runtime = setting.env.runtime
    return CapturedCall(
        mfa_recovery.complete_recovery_enrollment,
        world.proof_token,
        world.authenticator_id,
        world.code,
        make_source(),
        runtime.mfa_limiter,
        runtime.auth_connect,
        runtime.state_connect,
        runtime.mfa_connect,
        runtime.key_provider,
        runtime.scope_id,
        runtime.recovery_digester,
        runtime.session_policy,
        runtime.clock,
    )


def recovery_rows(env):
    return (
        env.count("mfa_challenge_consumptions"),
        env.count("mfa_authenticator_activations"),
        env.count("mfa_authenticator_revocations"),
        env.count("mfa_totp_steps"),
        env.count("mfa_recovery_sets"),
    )


@pytest.mark.parametrize(
    "advance_seconds, expected_reason, changed",
    [
        (mfa_recovery.RECOVERY_PROOF_LIFETIME.total_seconds() + 1, "refused", False),
        (2 * STEP_SECONDS, "invalid_code", False),
        (0, "completed", True),
    ],
)
def test_a_recovery_that_waits_for_the_fence_is_judged_on_the_clock_after_the_wait(
    setting, advance_seconds, expected_reason, changed
):
    # P3. The proof age and the TOTP window are judged on the clock that is
    # read after the guard and the fences. The service clock moves while the
    # completion waits for the account fence: past the age of the proof (the
    # proof is refused), two steps on (the code is out of the window; the
    # proof is not consumed), or not at all (control: the replacement is
    # made). The lifetimes and the window are the real ones.
    env = setting.env
    account = setting.member
    world = started_recovery(setting)
    rows_before = recovery_rows(env)
    holder = hold_account_fence(env, account.user_id)

    outcome = run_with_held_fence(
        env.cursor,
        holder,
        recovery_action(setting, world),
        AdvanceClock(env.clock, timedelta(seconds=advance_seconds)),
    )

    assert outcome[0] == "result"
    assert outcome[1].reason == expected_reason
    if changed:
        assert outcome[1].code_set is not None
        assert recovery_rows(env) != rows_before
        assert env.count("mfa_challenge_consumptions") == rows_before[0] + 1
    else:
        assert outcome[1].code_set is None
        assert recovery_rows(env) == rows_before


@pytest.mark.parametrize(
    "advance_seconds, expected_reason",
    [
        (2 * STEP_SECONDS, password_reset.REASON_INVALID_FACTOR),
        (0, password_reset.REASON_RESET),
    ],
)
def test_a_password_reset_that_waits_for_the_fence_is_judged_on_the_clock_after_the_wait(
    setting, advance_seconds, expected_reason
):
    # P4. The TOTP window is judged on the clock that is read after the fence.
    # The service clock moves two steps on during the wait: the code is out of
    # the window, the reset is not consumed, no step is recorded and the
    # password stays. Control: no movement completes the reset.
    env = setting.env
    account = setting.member
    token, reset_id, code = prepared_reset(setting)
    credential_before = credential_of(env.cursor, account.user_id)
    steps_before = env.count("mfa_totp_steps")
    holder = hold_account_fence(env, account.user_id)

    outcome = run_with_held_fence(
        env.cursor,
        holder,
        password_reset_action(setting, token, code),
        AdvanceClock(env.clock, timedelta(seconds=advance_seconds)),
    )

    assert outcome[0] == "result"
    assert outcome[1].reason == expected_reason
    if expected_reason == password_reset.REASON_RESET:
        assert env.count("password_reset_consumptions") == 1
        assert env.count("mfa_totp_steps") == steps_before + 1
        assert credential_of(env.cursor, account.user_id) != credential_before
    else:
        assert env.count("password_reset_consumptions") == 0
        assert env.count("mfa_totp_steps") == steps_before
        assert credential_of(env.cursor, account.user_id) == credential_before


def test_a_totp_step_that_was_used_for_a_reset_is_refused_for_the_next_reset(setting):
    # Replay: the step of the first reset is recorded, so the same code cannot
    # complete a second reset, also now that the window is read after the
    # fences. The second reset is not consumed.
    env = setting.env
    account = setting.member
    token, reset_id, code = prepared_reset(setting)
    first = password_reset_action(setting, token, code)()
    assert first[0] == "result"
    assert first[1].reason == password_reset.REASON_RESET
    second_token = request_reset(env, account.email)
    consumptions = env.count("password_reset_consumptions")
    steps = env.count("mfa_totp_steps")
    credential_before = credential_of(env.cursor, account.user_id)

    second = password_reset_action(setting, second_token, code)()

    assert second[0] == "result"
    assert second[1].reason == password_reset.REASON_INVALID_FACTOR
    assert env.count("password_reset_consumptions") == consumptions
    assert env.count("mfa_totp_steps") == steps
    assert credential_of(env.cursor, account.user_id) == credential_before


def session_with_token(lab, expires_in):
    # An active identity and a real session row with a token
    identity = insert_active_identity(lab.cursor, "validate.r2b@example.com", False)
    token = generate_token()
    digest = session_service._hash_session_token(token)
    expires_at = utc_now() + expires_in
    session_id = insert_session(lab.cursor, identity["user_id"], digest, 1, "aal2", expires_at)
    assert session_id is not None
    return token


def test_a_session_is_judged_on_the_clock_that_is_read_after_the_state_read(
    definer_lab, app_database
):
    # P5. The first reading of the clock only validates the clock. The
    # decision uses the reading that is taken after the state was read, so a
    # state read that took long (or was retried) cannot use an early reading.
    lab = prepare_lab(definer_lab, app_database)
    token = session_with_token(lab, timedelta(hours=1))
    now = datetime.now(timezone.utc)
    sequence = SequenceClock(now, now + timedelta(hours=2))

    outcome = session_service.validate_session(
        token, lab.roles.connect("auth"), WIDE_POLICY, sequence
    )

    assert outcome.valid is False
    assert outcome.reason == session_service.REASON_EXPIRED
    assert outcome.descriptor is None


def test_the_early_reading_of_the_clock_is_not_the_decision_of_a_session_check(
    definer_lab, app_database
):
    # The mirror: an early reading after the expiry and a later reading before
    # it. The later reading decides.
    lab = prepare_lab(definer_lab, app_database)
    token = session_with_token(lab, timedelta(hours=1))
    now = datetime.now(timezone.utc)
    sequence = SequenceClock(now + timedelta(hours=2), now)

    outcome = session_service.validate_session(
        token, lab.roles.connect("auth"), WIDE_POLICY, sequence
    )

    assert outcome.valid is True
    assert outcome.reason == session_service.REASON_VALID


def test_a_session_check_with_a_clock_before_the_expiry_is_valid(definer_lab, app_database):
    # Control: a constant clock before the expiry
    lab = prepare_lab(definer_lab, app_database)
    token = session_with_token(lab, timedelta(hours=1))
    now = datetime.now(timezone.utc)

    outcome = session_service.validate_session(
        token, lab.roles.connect("auth"), WIDE_POLICY, FakeClock(now)
    )

    assert outcome.valid is True
    assert outcome.reason == session_service.REASON_VALID
    assert outcome.descriptor is not None
