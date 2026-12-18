"""Server side session service (SEC-17).

Opaque bearer sessions: a token of 256 random bits (carelog.security.tokens),
only its purpose bound SHA-256 digest is stored. The service does not know
HTTP, cookies, JWT or refresh tokens, creates no MFA, and gives no access to any
organization. It is stateless: no cache, lock, file, thread or connection is
kept between calls, and nothing depends on sticky routing. Every database step
opens its own short connection (a factory is passed in) and closes it.

Operations: issue_session, validate_session, revoke_session,
revoke_all_sessions. Time comes from an injected clock (UTC) and the limits from
a SessionPolicy chosen by the server (session_policy.py). The database clock
sets created_at, so a clock of the application that is far behind it can break
the expiry constraint of the table: that fails closed as a database failure.
The database clock is the authority for the expiry of a session
(SEC-V1-04D-R2C): validate_session judges it on one reading of the database
clock taken by the statement that reads the state, and the injected clock is
only an extra guard that can refuse, never accept. A revocation marker reads no
clock at all.

Issuing and the trust boundary
------------------------------
A session is issued only with BOTH of these, made inside this process:

- the PasswordAuthenticationResult of SEC-16 (it always has mfa_required=True),
- an MfaEvidence for the same user and the same generation, with assurance
  aal2 or higher, made by the MFA service (carelog.security.mfa_service) after
  it checked a TOTP code against a decrypted seed.

A password result alone never gives a session, and a boolean from a caller or a
client is never accepted as MFA proof: only an exact MfaEvidence is. Its
constructor needs a key that is private to this module, so an object cannot be
built from request data. That key only separates data from trusted code in one
process. It does NOT stop code that runs in the process and imports the key, and
the authenticity of the evidence does NOT rest on the object alone (SEC-25).
The database re-checks the facts in the same transaction that issues the
session (see below), so a copy of the object in another process or instance is
worthless without a stored, unconsumed challenge, an active authenticator and an
unused TOTP time step.

Durable single use (SEC-25). The evidence is bound to a persistent challenge of
the table mfa_challenges: the digest of an opaque token, the user, the credential
id and version of the password step, the account generation, the purpose and
issued_at. The transaction of issue_session does three conditional inserts and
the session insert, and commits them together or not at all:

1. the consumption marker of the challenge (unique per challenge: a challenge
   gives at most one session, also for concurrent requests),
2. the accepted TOTP time step of the active authenticator (unique per
   authenticator and step, and the step must be higher than every earlier one),
3. the session (insert_authenticated_session, see below).

If any of them is refused, the transaction is rolled back and nothing remains:
neither the consumption nor the step. A restored backup, a second instance or a
retried request cannot get a second session from the same challenge. The age of
the evidence counts from its issued_at, not from the remaining time: it may be
at most MAX_EVIDENCE_LIFETIME old and its expiry may not be later than issued_at
plus that time. Every attempt of the transaction reads the injected clock again
after its connect (SEC-V1-04D-R2C): the age and expiry checks of the evidence,
the challenge consumption, the TOTP window and the expiry of the new session
use that reading, so a slow connect or a retry never uses an earlier time. The
checks before the transaction are only an early refusal. Because the
statements are conditional inserts guarded by unique constraints, there is no
check-then-act chain. The in-memory consumption of the
object stays as an extra guard against accidental reuse inside one flow. The
session limit is a soft limit: two concurrent statements can both pass it.

The checks of the database are in ONE statement (insert_authenticated_session):
the account is active, the credential has the verified id and version, the
generation is the expected one, and the session limit is not reached. A stale
generation is never replaced by a newer one. Sessions of an older generation
do not count for the session limit. The token is returned only after
the commit succeeded.

- A definite rollback (SQLSTATE 40001 serialization failure or 40P01 deadlock) is
  retried a bounded number of times, with a pause that grows with every attempt
  and has jitter, and with a NEW token. The state is checked again by the
  statement. A deadlock is a definite rollback: PostgreSQL ended this
  transaction, so nothing of it was written.
- A failure before the commit gives SessionUnavailableError, no session.
- A failure DURING the commit is ambiguous. The service raises
  SessionCommitUnknownError, never returns the token and never retries by
  itself, so no second usable session is created. A row that may exist is
  useless because nobody has its token, and it ends at its expiry.

Validation
----------
validate_session reads the session, its revocation marker, the active flag of
the user and the current generation in ONE statement, so the decision uses one
consistent view. It refuses: a malformed token, an unknown digest, a revoked
session, an inactive user, a session of another generation than the current one
(also a generation that is not safe), an expired session (the policy lifetime
counts from created_at too, so a long expires_at written by direct SQL does not
help; the database reading and the injected clock must both be before the
effective expiry, and a missing database reading is an integrity error), and a
too low assurance. Database or crypto failures raise
SessionUnavailableError and never validate (fail closed). The internal reason
codes are for a later audit layer and must never be sent to a client. The
client answer is external_code only.

Contract for SEC-18 (protected writes). Validation alone does not decide a
protected write that races with a revocation: the session can be revoked after
validate_session returned and before the write commits. A protected write must
read the same state (select_session_state) INSIDE its own transaction and must
commit only if that transaction cannot miss a concurrent revocation. Under
snapshot isolation, as in PostgreSQL REPEATABLE READ or Aurora DSQL, two
transactions that write different rows do not conflict, so the write has to
touch a per-account fence row that every revocation and generation change also
writes (like admin_guard), or run SERIALIZABLE with a bounded retry on 40001
and a fresh validation. That fence needs a schema and role decision and is not
built here.

Revocation
----------
A revocation is a marker row that is only added (v018). It is idempotent, it can
not be undone, and a cleanup that removes an expired session removes its marker
with it, but an expired session never validates again. There is no session
renewal: a new session needs fresh evidence, so renewal cannot bypass a
revocation. revoke_all_sessions marks every existing session AND appends a new
generation, which also stops sessions that are issued at the same moment. The
generation is not appended when it is not safe (see below), because the
sessions of such an account never validate anyway.
Deactivation and role changes append a generation in user administration, so
they stop old sessions. A future password change service must append a
generation in the same transaction as the credential change, and must do the
same for deleting or creating a credential.

Decide, then drain (SEC-V1-04D-R4B, H1). A revocation runs two transactions.
Phase 1 (the decision) writes only the marker(s), takes no fence and commits:
from that commit on, no validation, no protected read and no protected write
that reads the state after its fence accepts the session. Phase 2 (the drain)
is the fenced transaction of before, unchanged: it waits for every protected
write that still holds a fence of the account, so a write that read the old
state commits before the revocation is confirmed. Success is reported only
after both phases; a failure of either phase raises (the marker of a
committed phase 1 stays, and repeating the revocation is safe). A business
transaction that holds a fence can therefore delay the confirmation, never
the decision. The marker of revoke_session reads no clock (SEC-V1-04D-R2C):
every existing session gets it, also an expired one that the cleanup has not
removed yet, so a clock skew between this application and the database never
refuses a logout. An existing session that has no marker after phase 1 is an
integrity failure: SessionUnavailableError, and phase 2 does not run.

Time budget (SEC-V1-04D-R4B, H2). Every transaction runner call runs inside the
time budget of the operation (carelog.config.operation_budget): a new attempt
starts only while MINIMUM_ATTEMPT_MS is left, a retry never resets the
budget, the pause before a retry is skipped (and the call fails) when it would
leave less than that, the connect timeout and a transaction-local
statement_timeout (the first statement of the transaction) come from the
budget, and the COMMIT is sent only while time is left. Without an installed
budget the runner installs DEFAULT_OPERATION_BUDGET_SECONDS for the call.

Database integrity (SEC-V1-01, migration 21). The open findings of SEC-14 are
closed in the database, not only in code:

- A generation is below MAX_SAFE_GENERATION (CHECK constraint), and the ledger
  is a gap free chain: generation g > 1 needs generation g - 1 of the same user
  (a generated previous_generation column and a foreign key). With the unique
  constraint, any writer can only append MAX + 1, so a generation can neither
  overflow nor jump to a value that would stop "revoke all sessions". The
  checks of this module for generations at or above MAX_SAFE_GENERATION stay as
  a second line of defence.
- A session (and an MFA challenge) must point to an EXISTING generation row of
  the SAME user (composite foreign key). A session with a future generation
  cannot be stored, so it can never become valid when the generation of the
  account reaches that value later.
- The runtime privileges are split. "auth" issues and validates sessions and
  revokes one session; it cannot append a generation, change a credential or
  activate or revoke an authenticator. "auth_state" appends generations and
  writes the lifecycle markers (revoke_all_sessions, authenticator
  replacement and revocation). "credential" changes a credential together with
  a new generation. User administration of the application account also
  appends generations (deactivation and role changes), and the chain limits it
  to MAX + 1 as well.

Remaining trust boundary. The database cannot verify a TOTP code. An attacker
who controls the "auth" account (its password or code running with it) can
write a session for any active user with the CURRENT generation without a
second factor, and that session validates. Neither the role separation nor a
foreign key proves that MFA was done. This stays a NO-GO item for production
until the credentials of that account are protected by the runtime platform
(SEC-V1-07) and a further split (password and challenge step apart from the
session issuer, and a session bound to a consumed challenge) is decided.

Disaster recovery. A restored database may lack revocations and generations
that were made after the restore point, so old sessions could work again. Before
traffic is opened after a restore, every session must be revoked or every
account must get a new generation. The traffic block of SEC-12 stays until that
is done and checked.

Privacy. Only the digest, the user id, the generation, the assurance level and
the times are stored. No device, browser, address or location data is stored or
logged. Tokens, digests and user data are never put into errors, results or
logs, and the messages are fixed strings.
"""

import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import psycopg

from carelog.config.errors import ConfigurationError
from carelog.config.errors import DatabaseConnectionError
from carelog.database.database_settings import ENGINE_POSTGRES
from carelog.database.postgres_connection import get_database_engine
from carelog.config.operation_budget import DEFAULT_OPERATION_BUDGET_SECONDS
from carelog.config.operation_budget import MINIMUM_ATTEMPT_MS
from carelog.config.operation_budget import OperationBudget
from carelog.config.operation_budget import OperationBudgetExceededError
from carelog.config.operation_budget import get_current_budget
from carelog.config.operation_budget import install_budget
from carelog.config.operation_budget import install_statement_guard
from carelog.config.operation_budget import note_statement_timeout_armed
from carelog.config.operation_budget import remove_budget
from carelog.config.operation_budget import remove_statement_guard
from carelog.database.repositories.advance_auth_generation import (
    advance_auth_generation,
)
from carelog.database.repositories.consume_mfa_challenge import consume_mfa_challenge
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.insert_active_totp_step import insert_active_totp_step
from carelog.database.repositories.insert_authenticated_session import (
    insert_authenticated_session,
)
from carelog.database.repositories.revoke_session_by_digest import (
    revoke_session_by_digest,
)
from carelog.database.repositories.revoke_user_sessions import revoke_user_sessions
from carelog.database.repositories.bump_session_account_fence import (
    bump_session_account_fence,
)
from carelog.database.repositories.bump_session_user_fences import (
    bump_session_user_fences,
)
from carelog.database.repositories.select_account_auth_state import (
    select_account_auth_state,
)
from carelog.database.repositories.select_password_credential import (
    select_password_credential,
)
from carelog.database.repositories.select_session_state import select_session_state
from carelog.database.repositories.select_user import select_user
from carelog.database.repositories.select_user_exists import select_user_exists
from carelog.database.repositories.set_local_lock_timeout import (
    set_local_lock_timeout,
)
from carelog.database.repositories.set_local_statement_timeout import (
    set_local_statement_timeout,
)
from carelog.security.account_fences import FENCE_LOCK_TIMEOUT_MS
from carelog.security.account_fences import bump_security_fences
from carelog.security.mfa_policy import CHALLENGE_PURPOSE_MFA_LOGIN
from carelog.security.password_authentication import PasswordAuthenticationResult
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import MAX_EVIDENCE_LIFETIME
from carelog.security.session_policy import MINIMUM_ISSUE_ASSURANCE
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_policy import get_assurance_rank
from carelog.security.session_policy import read_clock
from carelog.security.session_policy import system_clock
from carelog.security.session_policy import to_database_time
from carelog.security.totp import get_step_bounds
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token

# A generation equal to or above this is an integrity error. It is far below the maximum
# of BIGINT, so the next generation cannot overflow.
MAX_SAFE_GENERATION = 2**62

# Internal reason codes. They are not for a client.
REASON_ISSUED = "issued"
REASON_MFA_REQUIRED = "mfa_required"
REASON_INVALID_EVIDENCE = "invalid_evidence"
REASON_STALE_STATE = "stale_state"
REASON_INACTIVE_ACCOUNT = "inactive_account"
REASON_NOT_ISSUED = "not_issued"
REASON_VALID = "valid"
REASON_INVALID_TOKEN = "invalid_token"
REASON_NOT_FOUND = "not_found"
REASON_REVOKED = "revoked"
REASON_EXPIRED = "expired"
REASON_STALE_GENERATION = "stale_generation"
REASON_ASSURANCE_TOO_LOW = "assurance_too_low"
REASON_INTEGRITY_ERROR = "integrity_error"

ISSUE_REASONS = (
    REASON_ISSUED,
    REASON_MFA_REQUIRED,
    REASON_INVALID_EVIDENCE,
    REASON_STALE_STATE,
    REASON_INACTIVE_ACCOUNT,
    REASON_NOT_ISSUED,
)
VALIDATION_REASONS = (
    REASON_VALID,
    REASON_INVALID_TOKEN,
    REASON_NOT_FOUND,
    REASON_REVOKED,
    REASON_EXPIRED,
    REASON_INACTIVE_ACCOUNT,
    REASON_STALE_GENERATION,
    REASON_ASSURANCE_TOO_LOW,
    REASON_INTEGRITY_ERROR,
)

# What the API layer may tell a client.
EXTERNAL_VALID = "valid"
EXTERNAL_INVALID = "unauthenticated"
EXTERNAL_ISSUED = "issued"
EXTERNAL_NOT_ISSUED = "not_issued"
EXTERNAL_UNAVAILABLE = "temporarily_unavailable"

# Internal codes of SessionUnavailableError.
UNAVAILABLE_DATABASE = "database"
UNAVAILABLE_CONFLICT = "conflict"
UNAVAILABLE_COMMIT_UNKNOWN = "commit_unknown"
UNAVAILABLE_BUDGET = "budget"

UNAVAILABLE_ERROR = "session service is unavailable"
COMMIT_UNKNOWN_ERROR = "session commit result is unknown"
EVIDENCE_ERROR = "invalid MFA evidence"
RESULT_ERROR = "invalid session result"
ARGUMENT_ERROR = "invalid session service argument"
COPY_ERROR = "MFA evidence cannot be copied"
CHANGE_ERROR = "MFA evidence cannot be changed"

SQLSTATE_SERIALIZATION_FAILURE = "40001"
SQLSTATE_DEADLOCK = "40P01"
# The SQLSTATEs of a rollback that is certain, so the transaction can be run
# again from the start.
RETRYABLE_SQLSTATES = (SQLSTATE_SERIALIZATION_FAILURE, SQLSTATE_DEADLOCK)
MAX_REVOKE_ATTEMPTS = 3

# The pause between two attempts of a definite rollback: exponential backoff
# with jitter, so competing requests do not collide again at the same moment.
RETRY_BASE_DELAY_SECONDS = 0.02
RETRY_MAX_DELAY_SECONDS = 0.5

# Errors that mean the database or its connection failed.
DATABASE_ERRORS = (
    psycopg.Error,
    AuthStatementError,
    DatabaseConnectionError,
    ConfigurationError,
    OSError,
    OperationBudgetExceededError,
)

# Outcomes of one database transaction.
STATE_COMMITTED = "committed"
STATE_ROLLED_BACK = "rolled_back"
STATE_RETRY = "retry"

# The key that only this module has. It makes MfaEvidence hard to build from
# data. It is a boundary between data and trusted code, not a defense against
# code that runs in the process (see the module text).
_EVIDENCE_KEY = object()


class SessionUnavailableError(Exception):
    """The database failed or kept conflicting. It is never a success.

    The message is fixed and code is one of the UNAVAILABLE_ codes. The API
    layer gives one generic temporary failure for every account.
    """

    external_code = EXTERNAL_UNAVAILABLE

    def __init__(self, code: str) -> None:
        super().__init__(UNAVAILABLE_ERROR)
        self.code = code

    def __reduce__(self) -> tuple[type, tuple[str]]:
        return (SessionUnavailableError, (self.code,))


class SessionCommitUnknownError(SessionUnavailableError):
    """The commit of a session or revocation has an unknown result.

    For issue_session no token is returned and the caller must not issue a new
    session by itself: a new login is needed. A revocation is idempotent, so
    repeating it is safe.
    """

    def __init__(self) -> None:
        super().__init__(UNAVAILABLE_COMMIT_UNKNOWN)
        self.args = (COMMIT_UNKNOWN_ERROR,)

    def __reduce__(self) -> tuple[type, tuple]:
        return (SessionCommitUnknownError, ())


class MfaEvidence:
    """Proof that MFA was completed for one user, one generation and one challenge.

    Only trusted code of this process can make it (see the module text). It is
    consumed by the first issue_session call. Its fields cannot be assigned and
    it cannot be copied or pickled. Its one-shot marker is a plain list: code
    that runs in the process and reaches into it can reset it. The durable
    protection is in the database transaction of issue_session, not in this
    object (see the module text on the trust boundary).

    It names the stored challenge (only the digest), the credential id and
    version of the password step, the authenticator and its version, and the
    TOTP time step that was accepted. issued_at is the time of the MFA check;
    the age of the evidence counts from it.
    """

    __slots__ = (
        "_user_id",
        "_auth_generation",
        "_assurance_level",
        "_expires_at",
        "_issued_at",
        "_challenge_digest",
        "_credential_id",
        "_credential_version",
        "_authenticator_id",
        "_authenticator_version",
        "_time_step",
        "_unused",
    )

    def __init__(
        self,
        key: object,
        user_id: int,
        auth_generation: int,
        assurance_level: str,
        expires_at: datetime,
        issued_at: datetime,
        challenge_digest: bytes,
        credential_id: int,
        credential_version: int,
        authenticator_id: int,
        authenticator_version: int,
        time_step: int,
    ) -> None:
        valid = True
        if key is not _EVIDENCE_KEY:
            valid = False
        elif type(user_id) is not int:
            valid = False
        elif type(auth_generation) is not int:
            valid = False
        elif get_assurance_rank(assurance_level) < 0:
            valid = False
        elif not _is_aware_utc(expires_at):
            valid = False
        elif not _is_aware_utc(issued_at):
            valid = False
        elif type(challenge_digest) is not bytes:
            valid = False
        elif len(challenge_digest) != 32:
            valid = False
        elif not _is_positive_int(credential_id):
            valid = False
        elif not _is_positive_int(credential_version):
            valid = False
        elif not _is_positive_int(authenticator_id):
            valid = False
        elif not _is_positive_int(authenticator_version):
            valid = False
        elif type(time_step) is not int:
            valid = False
        elif time_step < 0:
            valid = False

        # Raise here, outside of any except block.
        if not valid:
            raise ValueError(EVIDENCE_ERROR)

        object.__setattr__(self, "_user_id", user_id)
        object.__setattr__(self, "_auth_generation", auth_generation)
        object.__setattr__(self, "_assurance_level", assurance_level)
        object.__setattr__(self, "_expires_at", expires_at)
        object.__setattr__(self, "_issued_at", issued_at)
        object.__setattr__(self, "_challenge_digest", challenge_digest)
        object.__setattr__(self, "_credential_id", credential_id)
        object.__setattr__(self, "_credential_version", credential_version)
        object.__setattr__(self, "_authenticator_id", authenticator_id)
        object.__setattr__(self, "_authenticator_version", authenticator_version)
        object.__setattr__(self, "_time_step", time_step)
        # One marker that consume removes. list.pop is atomic.
        object.__setattr__(self, "_unused", [True])

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> None:
        raise AttributeError(CHANGE_ERROR)

    def __reduce__(self) -> tuple:
        raise TypeError(COPY_ERROR)

    def __repr__(self) -> str:
        return "MfaEvidence()"

    @property
    def user_id(self) -> int:
        return self._user_id

    @property
    def auth_generation(self) -> int:
        return self._auth_generation

    @property
    def assurance_level(self) -> str:
        return self._assurance_level

    @property
    def expires_at(self) -> datetime:
        return self._expires_at

    @property
    def issued_at(self) -> datetime:
        return self._issued_at

    @property
    def challenge_digest(self) -> bytes:
        return self._challenge_digest

    @property
    def credential_id(self) -> int:
        return self._credential_id

    @property
    def credential_version(self) -> int:
        return self._credential_version

    @property
    def authenticator_id(self) -> int:
        return self._authenticator_id

    @property
    def authenticator_version(self) -> int:
        return self._authenticator_version

    @property
    def time_step(self) -> int:
        return self._time_step

    def consume(self) -> bool:
        """Return True the first time and False every later time."""
        try:
            self._unused.pop()
        except IndexError:
            return False
        return True


def build_mfa_evidence(
    *,
    user_id: int,
    auth_generation: int,
    assurance_level: str,
    expires_at: datetime,
    issued_at: datetime,
    challenge_digest: bytes,
    credential_id: int,
    credential_version: int,
    authenticator_id: int,
    authenticator_version: int,
    time_step: int,
) -> MfaEvidence:
    """Make an MfaEvidence. Only the MFA service of this process calls this.

    The function is not a protection by itself (see the module text): the
    database transaction of issue_session checks every fact again.
    """
    return MfaEvidence(
        _EVIDENCE_KEY,
        user_id,
        auth_generation,
        assurance_level,
        expires_at,
        issued_at,
        challenge_digest,
        credential_id,
        credential_version,
        authenticator_id,
        authenticator_version,
        time_step,
    )


def _is_aware_utc(value: object) -> bool:
    if type(value) is not datetime:
        return False
    if value.tzinfo is None:
        return False
    return value.utcoffset() == timedelta(0)


def _is_positive_int(value: object) -> bool:
    if type(value) is not int:
        return False
    return value >= 1


@dataclass(frozen=True, slots=True)
class SessionDescriptor:
    """What the caller may know about a valid session.

    It holds no token, digest, email, role or organization. A session does
    not authorize access to any organization.
    """

    session_id: int
    user_id: int
    auth_generation: int
    assurance_level: str
    expires_at: datetime
    # When the session was issued. The step-up check of the MFA lifecycle
    # (fresh authentication) uses it. None only for a descriptor that a test
    # builds by hand.
    issued_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """A new session. The token is the only copy and is not in the repr."""

    token: str = field(repr=False)
    descriptor: SessionDescriptor


@dataclass(frozen=True, slots=True)
class SessionIssueOutcome:
    """The answer of issue_session: a session or a refusal."""

    reason: str
    issued: IssuedSession | None

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in ISSUE_REASONS:
            valid = False
        elif self.reason == REASON_ISSUED:
            if type(self.issued) is not IssuedSession:
                valid = False
        elif self.issued is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)

    @property
    def external_code(self) -> str:
        if self.issued is not None:
            return EXTERNAL_ISSUED
        return EXTERNAL_NOT_ISSUED


@dataclass(frozen=True, slots=True)
class SessionValidationOutcome:
    """The answer of validate_session: a descriptor or a refusal."""

    reason: str
    descriptor: SessionDescriptor | None

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in VALIDATION_REASONS:
            valid = False
        elif self.reason == REASON_VALID:
            if type(self.descriptor) is not SessionDescriptor:
                valid = False
        elif self.descriptor is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)

    @property
    def valid(self) -> bool:
        return self.descriptor is not None

    @property
    def external_code(self) -> str:
        # The only value that may reach a client. It does not depend on why a
        # session was refused.
        if self.descriptor is not None:
            return EXTERNAL_VALID
        return EXTERNAL_INVALID


def issue_session(
    result: object,
    evidence: object,
    auth_connect: Callable,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> SessionIssueOutcome:
    """Issue a session after password and MFA. See the module text.

    result must be the PasswordAuthenticationResult of SEC-16 and evidence an
    MfaEvidence for the same user and generation. The token is in the answer
    only after the commit succeeded. The time checks before the transaction
    are an early refusal; every attempt checks again on its own clock reading,
    and the session times come from the attempt that committed.
    """
    _check_policy(policy)
    now = read_clock(clock)

    if type(result) is not PasswordAuthenticationResult:
        return SessionIssueOutcome(REASON_INVALID_EVIDENCE, None)
    if result.mfa_required is not True:
        return SessionIssueOutcome(REASON_INVALID_EVIDENCE, None)
    if type(evidence) is not MfaEvidence:
        # A password result alone, a boolean or any other value is no MFA
        # proof.
        return SessionIssueOutcome(REASON_MFA_REQUIRED, None)

    # The evidence is used up by the first call that gets here, also when
    # the checks below or the database fail.
    if not evidence.consume():
        return SessionIssueOutcome(REASON_INVALID_EVIDENCE, None)

    if evidence.user_id != result.user_id:
        return SessionIssueOutcome(REASON_INVALID_EVIDENCE, None)
    if evidence.auth_generation != result.auth_generation:
        return SessionIssueOutcome(REASON_STALE_STATE, None)
    # An early refusal only: every attempt checks the time again.
    if not _is_evidence_time_valid(evidence, now):
        return SessionIssueOutcome(REASON_INVALID_EVIDENCE, None)
    # The password step and the second factor must belong together.
    if evidence.credential_id != result.credential_id:
        return SessionIssueOutcome(REASON_STALE_STATE, None)
    if evidence.credential_version != result.credential_version:
        return SessionIssueOutcome(REASON_STALE_STATE, None)
    if get_assurance_rank(evidence.assurance_level) < get_assurance_rank(
        policy.minimum_issue_assurance
    ):
        return SessionIssueOutcome(REASON_MFA_REQUIRED, None)
    if result.auth_generation < 1:
        return SessionIssueOutcome(REASON_STALE_STATE, None)
    if result.auth_generation >= MAX_SAFE_GENERATION:
        return SessionIssueOutcome(REASON_STALE_STATE, None)

    assurance_level = evidence.assurance_level
    # The token and the times of the attempt that ran last. The runner
    # returns the result of that attempt, so they belong to it.
    context = {"token": None, "issued_at": None, "expires_at": None}

    def work(cursor: object) -> tuple:
        # Bounded wait (SEC-V1-04D-R4B): 55P03 -> rollback -> generic 503,
        # never retried.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)

        # The time of this attempt (SEC-V1-04D-R2C): read after the connect
        # and again for every retry, never before the transaction.
        attempt_now = read_clock(clock)
        lowest_step, highest_step = get_step_bounds(attempt_now)
        # The lifetime comes from the server policy only.
        expires_at = attempt_now + policy.absolute_lifetime
        context["issued_at"] = attempt_now
        context["expires_at"] = expires_at
        if not _is_evidence_time_valid(evidence, attempt_now):
            # Nothing was written yet, and nothing is committed.
            return (("refused", REASON_INVALID_EVIDENCE), False)

        # The challenge, the TOTP step and the session are decided in ONE
        # transaction. A refusal of any step rolls back all of them, so a
        # refused attempt neither consumes the challenge nor uses the step.
        consumed = consume_mfa_challenge(
            cursor,
            evidence.challenge_digest,
            CHALLENGE_PURPOSE_MFA_LOGIN,
            result.user_id,
            result.credential_id,
            result.credential_version,
            result.auth_generation,
            to_database_time(attempt_now),
            int(MAX_EVIDENCE_LIFETIME.total_seconds()),
        )
        if consumed is None:
            return (("refused", _diagnose_evidence_refusal(cursor, result)), False)

        recorded = insert_active_totp_step(
            cursor,
            evidence.authenticator_id,
            evidence.authenticator_version,
            result.user_id,
            evidence.time_step,
            lowest_step,
            highest_step,
        )
        if recorded is None:
            return (("refused", _diagnose_evidence_refusal(cursor, result)), False)

        # A new token for every attempt. Only the digest goes to the database.
        token = generate_token()
        digest = hash_token(token, purpose="session")
        context["token"] = token

        inserted = insert_authenticated_session(
            cursor,
            result.user_id,
            result.credential_id,
            result.credential_version,
            result.auth_generation,
            digest,
            assurance_level,
            to_database_time(expires_at),
            policy.max_active_sessions,
        )
        if inserted is None:
            reason = _diagnose_refusal(cursor, result)
            return (("refused", reason), False)
        return (("inserted", inserted[0]), True)

    succeeded = False
    try:
        value = _run_with_retries(auth_connect, work, policy.max_issue_attempts)
        succeeded = True
    finally:
        if not succeeded:
            # No token stays in the frame of a traceback after a failure.
            context["token"] = None

    if value[0] == "refused":
        # Nothing was committed, and the token was never shown.
        context["token"] = None
        return SessionIssueOutcome(value[1], None)

    descriptor = SessionDescriptor(
        session_id=value[1],
        user_id=result.user_id,
        auth_generation=result.auth_generation,
        assurance_level=assurance_level,
        expires_at=context["expires_at"],
        issued_at=context["issued_at"],
    )
    issued = IssuedSession(token=context["token"], descriptor=descriptor)
    return SessionIssueOutcome(REASON_ISSUED, issued)


def validate_session(
    token: object,
    auth_connect: Callable,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
    required_assurance: str = MINIMUM_ISSUE_ASSURANCE,
) -> SessionValidationOutcome:
    """Check a session token. See the module text.

    Validation alone does not make a protected write safe against a race
    with a revocation (contract for SEC-18 in the module text).
    """
    _check_policy(policy)
    if get_assurance_rank(required_assurance) < 0:
        raise ValueError(ARGUMENT_ERROR)
    # A broken clock refuses before any work.
    read_clock(clock)

    digest = _hash_session_token(token)
    if digest is None:
        return SessionValidationOutcome(REASON_INVALID_TOKEN, None)

    def work(cursor: object) -> tuple:
        return (select_session_state(cursor, digest), False)

    state = _run_with_retries(auth_connect, work, policy.max_issue_attempts)
    # The database reading of the state decides the expiry (SEC-V1-04D-R2C).
    # This clock is an extra refuse-only guard, read after the state read and
    # its retries (SEC-V1-04D-R2B), never before them.
    now = read_clock(clock)
    reason = _judge_session(state, policy, now, required_assurance)
    if reason != REASON_VALID:
        return SessionValidationOutcome(reason, None)

    expires_at = _get_effective_expiry(state, policy)
    descriptor = SessionDescriptor(
        session_id=state["id"],
        user_id=state["user_id"],
        auth_generation=state["auth_generation"],
        assurance_level=state["assurance_level"],
        expires_at=expires_at,
        issued_at=_to_utc(state["created_at"]),
    )
    return SessionValidationOutcome(REASON_VALID, descriptor)


def revoke_session(
    token: object,
    auth_connect: Callable,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> bool:
    """Revoke one session. It is idempotent.

    Returns True only when this call revoked the session. A malformed token,
    an unknown session and a revoked session all give False, so the answer
    does not show whether a session exists. The marker reads no clock: an
    expired session that still exists is marked too, and the clock is only
    checked for a broken value before any work. A failure raises
    SessionUnavailableError, and an unknown commit result raises
    SessionCommitUnknownError: repeating the revocation is safe.

    Two transactions (decide, then drain; see the module text). Success is
    returned only after both. Outside an HTTP request or an operator command
    each phase gets its own default budget, so the total may be up to two
    default budgets.
    """
    _check_policy(policy)
    # A broken clock refuses before any work.
    read_clock(clock)

    digest = _hash_session_token(token)
    if digest is None:
        return False

    def decide_work(cursor: object) -> tuple:
        # Phase 1 (SEC-V1-04D-R4B, H1): only the marker, no fence. The
        # bounded wait covers an uncommitted marker of the same session.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)
        inserted = revoke_session_by_digest(cursor, digest)
        # A new statement: it sees the marker of this transaction and every
        # marker that committed before it.
        state = select_session_state(cursor, digest)
        return ((inserted, state), inserted)

    inserted, state = _run_with_retries(
        auth_connect, decide_work, policy.max_issue_attempts
    )
    if state is None:
        # No session has this digest: nothing to revoke and nothing to drain.
        return False
    if state["revoked_at"] is None:
        # Integrity guard (SEC-V1-04D-R2C): the marker reads no clock, so an
        # existing session always has one here. Never report success without
        # a marker.
        raise SessionUnavailableError(UNAVAILABLE_CONFLICT)

    # Phase 2: the fenced transaction of before, unchanged. It waits for
    # every protected write that still holds a fence of the account.
    def work(cursor: object) -> tuple:
        # Bounded wait (SEC-V1-04D-R4B): 55P03 -> rollback -> generic 503,
        # never retried.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)

        # The fences first (SEC-18 and SEC-V1-04): the account fence, then the
        # fences of the memberships. A protected write of this user that is
        # still running commits before this revocation, or sees it.
        if not bump_session_account_fence(cursor, digest):
            # No fence was written. An unknown session has nothing to
            # revoke. A session whose account has no fence row fails closed.
            if select_session_state(cursor, digest) is None:
                return (False, False)
            return (None, False)
        bump_session_user_fences(cursor, digest)
        return (revoke_session_by_digest(cursor, digest), True)

    drained = _run_with_retries(auth_connect, work, policy.max_issue_attempts)
    if drained is None:
        raise SessionUnavailableError(UNAVAILABLE_CONFLICT)
    return inserted


def revoke_all_sessions(
    user_id: object,
    state_connect: Callable,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
) -> int:
    """Revoke every session of an account and append a new generation.

    state_connect opens a connection of the "auth_state" capability: the
    session issuing account ("auth") cannot append a generation (SEC-V1-01).
    user_id must come from a validated session or from an authorized admin
    action, never from a request body.

    Returns the number of sessions that this call marked as revoked. It is
    idempotent. The generation is appended with a compare-and-set, so a
    concurrent change never lowers it, and a session issued at the same
    moment is stopped by the new generation.

    Two transactions (decide, then drain; see the module text). Success is
    returned only after both. Outside an HTTP request or an operator command
    each phase gets its own default budget, so the total may be up to two
    default budgets.
    """
    _check_policy(policy)
    if type(user_id) is not int:
        raise ValueError(ARGUMENT_ERROR)
    if user_id < 1:
        raise ValueError(ARGUMENT_ERROR)

    def decide_work(cursor: object) -> tuple:
        # Phase 1 (SEC-V1-04D-R4B, H1): only the markers, no fence and no
        # generation. The bounded wait covers uncommitted markers.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)
        return (revoke_user_sessions(cursor, user_id), True)

    marked = _run_with_retries(state_connect, decide_work, policy.max_issue_attempts)

    # Phase 2: the fenced transaction of before, unchanged (the fences, the
    # generation and the markers of sessions issued meanwhile).
    def work(cursor: object) -> tuple:
        # Bounded wait (SEC-V1-04D-R4B): 55P03 -> rollback -> generic 503,
        # never retried.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)

        # The fences first (SEC-18), see carelog/services/authorization.py.
        # The account fence comes first (SEC-V1-04). Without a fence row
        # nothing is written: an unknown user has no session to revoke (0),
        # and an existing identity without a fence row fails closed.
        if not bump_security_fences(cursor, user_id):
            if select_user_exists(cursor, user_id):
                return (None, False)
            return (0, False)
        advanced = False
        attempt = 0
        while attempt < MAX_REVOKE_ATTEMPTS:
            attempt += 1
            state = select_account_auth_state(cursor, user_id)
            if state is None:
                # No ledger row, so there is no generation to append.
                advanced = True
                break
            current = state["auth_generation"]
            if type(current) is not int:
                advanced = True
                break
            if current >= MAX_SAFE_GENERATION - 1:
                # The next generation would break the safe limit (the CHECK
                # of migration 21). The markers below still revoke the
                # existing sessions.
                advanced = True
                break
            if advance_auth_generation(cursor, user_id, current) is not None:
                advanced = True
                break

        if not advanced:
            # Another request advanced the generation every time.
            return (None, False)

        count = revoke_user_sessions(cursor, user_id)
        return (count, True)

    count = _run_with_retries(state_connect, work, policy.max_issue_attempts)
    if count is None:
        raise SessionUnavailableError(UNAVAILABLE_CONFLICT)
    return marked + count


def _check_policy(policy: object) -> None:
    if type(policy) is not SessionPolicy:
        raise ValueError(ARGUMENT_ERROR)


def _hash_session_token(token: object) -> bytes | None:
    """Return the digest of a well formed session token, or None."""
    digest = None
    try:
        digest = hash_token(token, purpose="session")
    except (TypeError, ValueError):
        digest = None
    return digest


def _get_sqlstate(error: BaseException) -> str | None:
    sqlstate = getattr(error, "sqlstate", None)
    if type(sqlstate) is str:
        return sqlstate
    return None


def _run_with_retries(
    connect: Callable,
    work: Callable,
    attempts: int,
    sleep: Callable = time.sleep,
    random_fraction: Callable = random.random,
    arm_statement_timeout: bool = True,
) -> object:
    """Run work in a transaction, with a bounded retry of definite rollbacks.

    work(cursor) returns (value, commit). Only a rollback that is certain
    (SQLSTATE 40001 or 40P01, a deadlock that PostgreSQL resolved by ending
    this transaction) is retried, and work runs again from the start, so it
    reads the state again. The pause before a new attempt grows with every
    attempt and has jitter. Other failures raise SessionUnavailableError, and
    a failure of the commit itself raises SessionCommitUnknownError (never
    retried).

    Every attempt, also the first, starts only while MINIMUM_ATTEMPT_MS of
    the time budget is left, else SessionUnavailableError (UNAVAILABLE_BUDGET)
    is raised without a connection. A retry never resets the budget, and the
    pause is skipped (and the call fails) when it would leave less than that.
    arm_statement_timeout=False is only for the definer transactions of the
    account activation, which arm the timeout themselves after the transport
    guard (see arm_statement_timeout below).
    """
    budget_token = None
    if get_current_budget() is None:
        budget_token = install_budget(OperationBudget(DEFAULT_OPERATION_BUDGET_SECONDS))

    try:
        budget = get_current_budget()
        attempt = 0
        while attempt < attempts:
            attempt += 1
            if not budget.allows_new_attempt():
                raise SessionUnavailableError(UNAVAILABLE_BUDGET)
            value, state = _run_transaction(connect, work, arm_statement_timeout)
            if state != STATE_RETRY:
                return value
            if attempt < attempts:
                delay = RETRY_BASE_DELAY_SECONDS * (2 ** (attempt - 1))
                if delay > RETRY_MAX_DELAY_SECONDS:
                    delay = RETRY_MAX_DELAY_SECONDS
                pause = delay * (0.5 + random_fraction() / 2)
                # The pause is slept only if the next attempt still fits.
                if budget.remaining_ms() - pause * 1000 < MINIMUM_ATTEMPT_MS:
                    raise SessionUnavailableError(UNAVAILABLE_BUDGET)
                sleep(pause)
        raise SessionUnavailableError(UNAVAILABLE_CONFLICT)
    finally:
        if budget_token is not None:
            remove_budget(budget_token)


def _is_postgres_engine() -> bool:
    # C6 (adapter security contract v1.1): the engine of the checked settings,
    # read before any connection. Aurora DSQL has no approved compensation
    # for C-09, C-12 and C-13 yet, and a setting that cannot be read is never
    # taken as PostgreSQL: a missing settings file (OSError) or an invalid or
    # missing setting (ValueError, also ConfigurationError) is refused.
    try:
        engine = get_database_engine()
    except (ValueError, OSError):
        return False
    return engine == ENGINE_POSTGRES


def _run_transaction(
    connect: Callable, work: Callable, arm_statement_timeout: bool = True
) -> tuple:
    """Run one transaction with its own connection and close the connection.

    Returns (value, state). The errors are raised outside of the except block,
    so no driver error, which can hold SQL detail, is chained to them.

    After the connect the time budget is checked again. Unless
    arm_statement_timeout is False, the first statement of the transaction
    arms a transaction-local statement_timeout from the budget. The COMMIT is
    sent only while time is left; otherwise the transaction is rolled back
    (a certain rollback, never an unknown result).

    A database engine other than PostgreSQL, or one that cannot be read,
    raises SessionUnavailableError(UNAVAILABLE_DATABASE) before any
    connection (C6).
    """
    if not _is_postgres_engine():
        raise SessionUnavailableError(UNAVAILABLE_DATABASE)

    failed = False
    budget_failed = False
    retry = False
    unknown = False
    in_commit = False
    value = None
    state = STATE_ROLLED_BACK
    connection = None

    budget_token = None
    if get_current_budget() is None:
        budget_token = install_budget(OperationBudget(DEFAULT_OPERATION_BUDGET_SECONDS))
    guard_token = install_statement_guard()

    try:
        try:
            budget = get_current_budget()
            connection = connect()
            # Raises when nothing is left for a statement after the connect.
            statement_timeout_ms = budget.get_statement_timeout_ms()
            with connection.cursor() as cursor:
                if arm_statement_timeout:
                    set_local_statement_timeout(cursor, statement_timeout_ms)
                    note_statement_timeout_armed(cursor)
                value, should_commit = work(cursor)
            if should_commit:
                budget.require_time_for_commit()
                in_commit = True
                connection.commit()
                state = STATE_COMMITTED
            else:
                connection.rollback()
        except DATABASE_ERRORS as error:
            value = None
            if _get_sqlstate(error) in RETRYABLE_SQLSTATES:
                # A conflict or a deadlock is a rollback that is certain, also
                # at the commit.
                retry = True
            elif in_commit:
                unknown = True
            elif isinstance(error, OperationBudgetExceededError):
                budget_failed = True
            else:
                failed = True
    finally:
        # Also an unexpected error closes the connection.
        _close_quietly(connection)
        remove_statement_guard(guard_token)
        if budget_token is not None:
            remove_budget(budget_token)

    if unknown:
        raise SessionCommitUnknownError()
    if budget_failed:
        raise SessionUnavailableError(UNAVAILABLE_BUDGET)
    if failed:
        raise SessionUnavailableError(UNAVAILABLE_DATABASE)
    if retry:
        return (None, STATE_RETRY)
    return (value, state)


def arm_statement_timeout(cursor: object) -> None:
    """Arm the statement timeout of the budget on this cursor now.

    For the three definer transactions of the account activation, which run
    with arm_statement_timeout=False: right after
    require_safe_token_transport (which demands statement_timeout 0) and
    before the definer call. Does nothing without a budget.
    """
    budget = get_current_budget()
    if budget is None:
        return
    set_local_statement_timeout(cursor, budget.get_statement_timeout_ms())
    note_statement_timeout_armed(cursor)


def _close_quietly(connection: object) -> None:
    """Close a connection. A failure to close changes no result."""
    if connection is None:
        return
    try:
        connection.close()
    except DATABASE_ERRORS:
        return


def _diagnose_refusal(cursor: object, result: PasswordAuthenticationResult) -> str:
    """Return the internal reason why no session was inserted.

    The reads run in the transaction that is rolled back. A change that
    happens between the statement and these reads can only make the reason
    less exact: no session exists in any case.
    """
    user = select_user(cursor, result.user_id)
    if user is None:
        return REASON_INACTIVE_ACCOUNT
    if user["is_active"] is not True:
        return REASON_INACTIVE_ACCOUNT

    credential = select_password_credential(cursor, result.user_id)
    if credential is None:
        return REASON_STALE_STATE
    if credential["id"] != result.credential_id:
        return REASON_STALE_STATE
    if credential["version"] != result.credential_version:
        return REASON_STALE_STATE
    if credential["verifier"] is None:
        return REASON_STALE_STATE
    if credential["verifier_format"] != "argon2id":
        return REASON_STALE_STATE

    generation = select_account_auth_state(cursor, result.user_id)
    if generation is None:
        return REASON_STALE_STATE
    if generation["auth_generation"] != result.auth_generation:
        return REASON_STALE_STATE

    # Everything matches, so the session limit was reached (or something
    # changed meanwhile).
    return REASON_NOT_ISSUED


def _diagnose_evidence_refusal(cursor: object, result: PasswordAuthenticationResult) -> str:
    """Return the internal reason why the challenge or the step was refused.

    An inactive account or a changed credential or generation keeps its own
    internal reason. Every other cause (unknown, consumed, expired or foreign
    challenge, replayed step, revoked authenticator) is invalid evidence. The
    reason is internal and never goes to a client.
    """
    reason = _diagnose_refusal(cursor, result)
    if reason == REASON_INACTIVE_ACCOUNT:
        return reason
    if reason == REASON_STALE_STATE:
        return reason
    return REASON_INVALID_EVIDENCE


def _is_safe_generation(value: object) -> bool:
    if type(value) is not int:
        return False
    if value < 1:
        return False
    if value >= MAX_SAFE_GENERATION:
        return False
    return True


def _to_utc(value: object) -> datetime | None:
    """Return a stored UTC time as an aware datetime, or None."""
    if type(value) is not datetime:
        return None
    if value.tzinfo is not None:
        return None
    return value.replace(tzinfo=timezone.utc)


def _get_effective_expiry(state: dict, policy: SessionPolicy) -> datetime:
    """Return the earlier of the stored expiry and created_at plus the policy."""
    expires_at = _to_utc(state["expires_at"])
    created_at = _to_utc(state["created_at"])
    policy_end = created_at + policy.absolute_lifetime
    if policy_end < expires_at:
        return policy_end
    return expires_at


def _is_evidence_time_valid(evidence: MfaEvidence, now: datetime) -> bool:
    """Tell whether the times of MFA evidence are acceptable at the time now.

    The age counts from issued_at, not from the remaining time: expired
    evidence, evidence with a long life (a copy cannot be kept), evidence from
    the future, older than the limit, or with an expiry later than its own
    issue time plus the limit is refused.
    """
    if evidence.expires_at <= now:
        return False
    if evidence.expires_at > now + MAX_EVIDENCE_LIFETIME:
        return False
    if evidence.issued_at > now:
        return False
    if now - evidence.issued_at >= MAX_EVIDENCE_LIFETIME:
        return False
    if evidence.expires_at > evidence.issued_at + MAX_EVIDENCE_LIFETIME:
        return False
    return True


def _judge_session(
    state: dict | None,
    policy: SessionPolicy,
    now: datetime,
    required_assurance: str,
) -> str:
    """Return the internal reason code for a session state."""
    if state is None:
        return REASON_NOT_FOUND
    if state["revoked_at"] is not None:
        return REASON_REVOKED
    if state["user_is_active"] is not True:
        return REASON_INACTIVE_ACCOUNT

    # A generation that is not safe is an integrity error: nothing validates.
    if not _is_safe_generation(state["current_generation"]):
        return REASON_INTEGRITY_ERROR
    if not _is_safe_generation(state["auth_generation"]):
        return REASON_INTEGRITY_ERROR
    if state["auth_generation"] != state["current_generation"]:
        return REASON_STALE_GENERATION

    if _to_utc(state["expires_at"]) is None:
        return REASON_INTEGRITY_ERROR
    if _to_utc(state["created_at"]) is None:
        return REASON_INTEGRITY_ERROR
    # The database clock decides (SEC-V1-04D-R2C): the reading of the
    # statement that read the state. The clock of this application is an
    # extra guard that can only refuse: both must be before the expiry.
    database_now = _to_utc(state["database_now"])
    if database_now is None:
        return REASON_INTEGRITY_ERROR
    effective_expiry = _get_effective_expiry(state, policy)
    if effective_expiry <= database_now:
        return REASON_EXPIRED
    if effective_expiry <= now:
        return REASON_EXPIRED

    if get_assurance_rank(state["assurance_level"]) < get_assurance_rank(
        required_assurance
    ):
        return REASON_ASSURANCE_TOO_LOW
    return REASON_VALID
