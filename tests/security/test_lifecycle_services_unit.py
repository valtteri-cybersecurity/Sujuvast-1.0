"""Contract tests of the account lifecycle security services (SEC-V1-04, P2).

No database and no network. These tests only pin the contracts that need no
transaction: the policy gate, the early refusals that must happen before any
connection is opened, the invariants of the result objects, the loading of the
recovery code digest key with fake connections and a fake key provider, and the
coding rules of the new modules. Every key, token, code and identifier is
synthetic. The transaction sequences of the services are covered by the
database tests.
"""

import ast
import base64
import hashlib
import inspect
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import psycopg
import pytest

from carelog.config.errors import ConfigurationError
from carelog.database.repositories import activation_bounded_reads
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.security import account_activation
from carelog.security import lifecycle_policy
from carelog.security import lifecycle_support
from carelog.security import mfa_enrollment
from carelog.security import mfa_recovery
from carelog.security import password_change
from carelog.security import password_reset
from carelog.security import recovery_digest_key
from carelog.security import security_context
from carelog.security import session_service
from carelog.security import step_up
from carelog.security import token_transport
from carelog.security import tokens
from carelog.security.errors import EncryptedDataError
from carelog.security.errors import KeyUnavailableError
from carelog.security.key_management import KEY_PURPOSE_RECOVERY_CODE_DIGEST
from carelog.security.lifecycle_gates import InvitationIssuer
from carelog.security.lifecycle_policy import DEVELOPMENT_INVITATION_ISSUE_POLICY
from carelog.security.lifecycle_support import LifecycleUnavailableError
from carelog.security.mfa_policy import MAX_RECOVERY_CODE_COUNT
from carelog.security.mfa_recovery import RecoveryCodeDigester
from carelog.security.mfa_recovery import RecoveryCodeSet
from carelog.security.passwords import DEFAULT_CONFIG
from carelog.security.rate_limit_policy import DIMENSION_ACCOUNT
from carelog.security.password_authentication import PasswordAuthenticationResult
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import to_database_time
from carelog.security.session_service import RETRYABLE_SQLSTATES
from carelog.security.session_service import UNAVAILABLE_DATABASE
from carelog.security.session_service import UNAVAILABLE_ERROR
from carelog.security.session_service import SessionUnavailableError
from tests.document_support import PINS
from tests.security.test_rate_limiter_unit import FakeStore
from tests.security.test_rate_limiter_unit import make_limiter
from tests.security.test_rate_limiter_unit import make_source

KEY = bytes(range(1, 33))
SCOPE_ID = bytes(range(1, 17))
TOKEN_SECRET = "TOKEN-SECRET-LIFECYCLE-UNIT"
CODE_SECRET = "CODE-SECRET-LIFECYCLE-UNIT"


def fail_connect():
    raise AssertionError("no connection may be opened")


# POLICY


def test_development_policy_runs_in_development(monkeypatch):
    monkeypatch.setenv("CARELOG_ENV", "development")

    policy = lifecycle_policy.require_lifecycle_policy(
        lifecycle_policy.DEVELOPMENT_LIFECYCLE_POLICY
    )

    assert policy is lifecycle_policy.DEVELOPMENT_LIFECYCLE_POLICY


@pytest.mark.parametrize("mode", ["production", "staging"])
def test_no_lifecycle_policy_is_approved_in_production(monkeypatch, mode):
    monkeypatch.setenv("CARELOG_ENV", mode)

    with pytest.raises(ConfigurationError):
        lifecycle_policy.require_lifecycle_policy(
            lifecycle_policy.DEVELOPMENT_LIFECYCLE_POLICY
        )
    assert lifecycle_policy.PRODUCTION_APPROVED_POLICIES == ()


def test_missing_runtime_mode_is_never_development(monkeypatch):
    monkeypatch.delenv("CARELOG_ENV", raising=False)

    with pytest.raises(ConfigurationError):
        lifecycle_policy.require_lifecycle_policy(
            lifecycle_policy.DEVELOPMENT_LIFECYCLE_POLICY
        )


@pytest.mark.parametrize("not_a_policy", [None, "policy", object(), 1])
def test_policy_gate_refuses_a_value_that_is_not_a_policy(not_a_policy):
    with pytest.raises(ValueError):
        lifecycle_policy.require_lifecycle_policy(not_a_policy)


def test_step_up_purposes_are_the_four_designed_uses():
    assert lifecycle_policy.STEP_UP_PURPOSES == (
        "password-change",
        "mfa-change",
        "recovery-codes",
        "organization-provision",
    )


def test_services_refuse_to_run_in_production_before_any_work(monkeypatch):
    monkeypatch.setenv("CARELOG_ENV", "production")

    with pytest.raises(ConfigurationError):
        password_reset.request_password_reset(
            "someone@example.com", None, None, fail_connect, fail_connect
        )
    with pytest.raises(ConfigurationError):
        account_activation.redeem_invitation(
            tokens.generate_token(), "Name", "password", None, None, fail_connect, None
        )


# THE INVITATION ISSUE LIMIT (SEC-V1-04 review)


def account_buckets(store, call_index):
    # The buckets of the account dimension of one reservation (both windows)
    found = []
    for counter in store.reserve_calls[call_index].counters:
        if counter.dimension == DIMENSION_ACCOUNT:
            found.append(counter.bucket_id)
    return sorted(found)


def test_the_invitation_account_bucket_belongs_to_the_organization_and_the_address(
    monkeypatch,
):
    monkeypatch.setenv("CARELOG_ENV", "development")
    store = FakeStore()
    limiter = make_limiter(store, policy_value=DEVELOPMENT_INVITATION_ISSUE_POLICY)
    issuer = InvitationIssuer(limiter=limiter)
    source = make_source()

    issuer.admit(1, "target@example.com", source)
    issuer.admit(1, "target@example.com", source)
    issuer.admit(2, "target@example.com", source)
    issuer.admit(1, "other@example.com", source)

    same_pair = account_buckets(store, 0)
    assert len(same_pair) == 2
    assert account_buckets(store, 1) == same_pair
    # Another organization or another address counts in other buckets
    assert account_buckets(store, 2) != same_pair
    assert account_buckets(store, 3) != same_pair
    # The buckets of the other organization do not share a window bucket
    for bucket in account_buckets(store, 2):
        assert bucket not in same_pair


@pytest.mark.parametrize(
    "arguments",
    [
        ("1", "target@example.com"),
        (None, "target@example.com"),
        (True, "target@example.com"),
        (1, None),
        (1, 5),
    ],
)
def test_the_invitation_issuer_checks_the_types_of_its_key(monkeypatch, arguments):
    monkeypatch.setenv("CARELOG_ENV", "development")
    store = FakeStore()
    issuer = InvitationIssuer(
        limiter=make_limiter(store, policy_value=DEVELOPMENT_INVITATION_ISSUE_POLICY)
    )

    with pytest.raises(TypeError):
        issuer.admit(arguments[0], arguments[1], make_source())

    assert store.reserve_calls == []


@pytest.mark.parametrize("arguments", [(0, "target@example.com"), (-1, "a@example.com"), (1, "")])
def test_the_invitation_issuer_refuses_an_empty_key(monkeypatch, arguments):
    monkeypatch.setenv("CARELOG_ENV", "development")
    store = FakeStore()
    issuer = InvitationIssuer(
        limiter=make_limiter(store, policy_value=DEVELOPMENT_INVITATION_ISSUE_POLICY)
    )

    with pytest.raises(ValueError):
        issuer.admit(arguments[0], arguments[1], make_source())

    assert store.reserve_calls == []


# TOKENS


@pytest.mark.parametrize("purpose", ["invitation", "step-up"])
def test_new_token_purposes_are_accepted_and_separate(purpose):
    token = tokens.generate_token()

    digest = tokens.hash_token(token, purpose=purpose)

    assert len(digest) == 32
    for other in tokens.ALLOWED_PURPOSES:
        if other != purpose:
            assert tokens.hash_token(token, purpose=other) != digest


@pytest.mark.parametrize("bad_token", ["", "short", None, 5, "A" * 44, "!" * 43])
def test_lifecycle_token_hash_refuses_a_malformed_token(bad_token):
    assert lifecycle_support.hash_lifecycle_token(bad_token, "invitation") is None
    assert step_up.hash_step_up_token(bad_token) is None


def test_lifecycle_token_hash_matches_the_purpose_bound_digest():
    token = tokens.generate_token()

    assert lifecycle_support.hash_lifecycle_token(token, "invitation") == tokens.hash_token(
        token, purpose="invitation"
    )
    assert step_up.hash_step_up_token(token) == tokens.hash_token(token, purpose="step-up")


# THE RAW TOKEN FOR A DEFINER FUNCTION (SEC-V1-04 section 20)


@pytest.mark.parametrize("bad_token", ["", "short", None, 5, b"x" * 43, "A" * 44, "!" * 43])
def test_a_malformed_lifecycle_token_gives_no_raw_bytes(bad_token):
    assert lifecycle_support.decode_lifecycle_token(bad_token) is None


def test_the_raw_bytes_are_the_bytes_that_the_digest_is_made_of():
    token = tokens.generate_token()

    raw = lifecycle_support.decode_lifecycle_token(token)

    assert isinstance(raw, bytes)
    assert len(raw) == tokens.TOKEN_BYTE_LENGTH
    assert tokens.decode_token(token) == raw
    # The prefix of the digest is the one the definer functions put before
    # the raw token in the database
    for purpose in ("invitation", "activation"):
        prefix = tokens.HASH_LABEL + tokens.HASH_SEPARATOR
        prefix = prefix + purpose.encode("ascii") + tokens.HASH_SEPARATOR
        assert tokens.hash_token(token, purpose=purpose) == hashlib.sha256(prefix + raw).digest()


def test_decode_token_checks_its_argument():
    with pytest.raises(TypeError):
        tokens.decode_token(b"x" * 43)
    with pytest.raises(ValueError):
        tokens.decode_token("!" * 43)


SAFE_SETTINGS = {
    "log_parameter_max_length": "0",
    "log_parameter_max_length_on_error": "0",
    "debug_print_plan": "off",
    "auto_explain.log_parameter_max_length": None,
    "pgaudit.log_parameter": None,
    "dsql_audit.log_parameter": None,
    # SEC-V1-04D-R3: the session, transaction and schema settings
    "debug_print_parse": "off",
    "debug_print_rewritten": "off",
    "standard_conforming_strings": "on",
    "default_transaction_read_only": "off",
    "transaction_read_only": "off",
    "default_transaction_isolation": "read committed",
    "transaction_isolation": "read committed",
    "statement_timeout": "0",
    "idle_in_transaction_session_timeout": "0",
    "transaction_timeout": None,
    "effective_schemas": "{pg_catalog,public}",
    "unapproved_role_settings": "0",
    "inherited_role_settings": "0",
}


def test_the_safe_logging_settings_are_accepted():
    assert token_transport._has_safe_logging_settings(dict(SAFE_SETTINGS)) is True

    loaded = dict(SAFE_SETTINGS)
    loaded["auto_explain.log_parameter_max_length"] = "0"
    loaded["pgaudit.log_parameter"] = "off"
    loaded["dsql_audit.log_parameter"] = "off"
    loaded["transaction_timeout"] = "0"
    assert token_transport._has_safe_logging_settings(loaded) is True


@pytest.mark.parametrize(
    "name, value",
    [
        ("log_parameter_max_length", "-1"),
        ("log_parameter_max_length", "64"),
        ("log_parameter_max_length", None),
        ("log_parameter_max_length_on_error", "-1"),
        ("log_parameter_max_length_on_error", None),
        ("debug_print_plan", "on"),
        ("debug_print_plan", None),
        ("auto_explain.log_parameter_max_length", "-1"),
        ("pgaudit.log_parameter", "on"),
        ("dsql_audit.log_parameter", "on"),
        ("dsql_audit.log_parameter", ""),
        ("debug_print_parse", "on"),
        ("debug_print_parse", None),
        ("debug_print_rewritten", "on"),
        ("debug_print_rewritten", None),
        ("standard_conforming_strings", "off"),
        ("standard_conforming_strings", None),
        ("default_transaction_read_only", "on"),
        ("default_transaction_read_only", None),
        ("transaction_read_only", "on"),
        ("transaction_read_only", None),
        ("default_transaction_isolation", "repeatable read"),
        ("default_transaction_isolation", "serializable"),
        ("default_transaction_isolation", None),
        ("transaction_isolation", "repeatable read"),
        ("transaction_isolation", "serializable"),
        ("transaction_isolation", None),
        ("statement_timeout", "5s"),
        ("statement_timeout", "1ms"),
        ("statement_timeout", None),
        ("idle_in_transaction_session_timeout", "5s"),
        ("idle_in_transaction_session_timeout", None),
        ("transaction_timeout", "5s"),
        ("effective_schemas", "{pg_temp_3,pg_catalog,public}"),
        ("effective_schemas", "{pg_catalog}"),
        ("effective_schemas", '{pg_catalog,"$user",public}'),
        ("effective_schemas", "{public,pg_catalog}"),
        ("effective_schemas", None),
        ("unapproved_role_settings", "1"),
        ("unapproved_role_settings", "2"),
        ("unapproved_role_settings", None),
        ("inherited_role_settings", "1"),
        ("inherited_role_settings", "3"),
        ("inherited_role_settings", None),
    ],
)
def test_a_setting_that_may_log_the_token_is_refused(name, value):
    settings = dict(SAFE_SETTINGS)
    settings[name] = value

    assert token_transport._has_safe_logging_settings(settings) is False


def test_a_missing_setting_is_refused():
    settings = dict(SAFE_SETTINGS)
    del settings["log_parameter_max_length"]

    assert token_transport._has_safe_logging_settings(settings) is False


@pytest.mark.parametrize("name", list(SAFE_SETTINGS))
def test_every_required_setting_is_needed(name):
    # SEC-V1-04D-R3: a result without any one of the judged settings (an old
    # six-key dictionary, a broken query) is refused
    settings = dict(SAFE_SETTINGS)
    del settings[name]

    assert token_transport._has_safe_logging_settings(settings) is False


def test_the_safe_settings_cover_every_required_setting():
    # The fixture above must name exactly the settings of the guard, so a new
    # required setting cannot pass the unit tests unnoticed
    names = []
    for name, allowed_values in token_transport.REQUIRED_SETTINGS:
        names.append(name)

    assert sorted(names) == sorted(SAFE_SETTINGS.keys())


class TransportFakePgconn:
    def __init__(self, ssl_in_use):
        self.ssl_in_use = ssl_in_use


class TransportFakeInfo:
    def __init__(self, parameters):
        self.parameters = parameters

    def get_parameters(self):
        return dict(self.parameters)


class TransportFakeConnection:
    def __init__(self, ssl_in_use, parameters):
        self.pgconn = TransportFakePgconn(ssl_in_use)
        self.info = TransportFakeInfo(parameters)


VERIFIED_PARAMETERS = {"sslmode": "verify-full", "sslrootcert": "/etc/carelog/rds-ca.pem"}


@pytest.mark.parametrize("mode", ["production", "staging"])
def test_production_needs_verified_tls_for_a_raw_token(monkeypatch, mode):
    monkeypatch.setenv("CARELOG_ENV", mode)

    assert token_transport._uses_safe_connection(
        TransportFakeConnection(True, VERIFIED_PARAMETERS)
    ) is True


@pytest.mark.parametrize(
    "ssl_in_use, parameters",
    [
        (False, VERIFIED_PARAMETERS),
        (True, {"sslmode": "require", "sslrootcert": "/etc/carelog/rds-ca.pem"}),
        (True, {"sslmode": "verify-ca", "sslrootcert": "/etc/carelog/rds-ca.pem"}),
        (True, {"sslmode": "verify-full"}),
        (True, {"sslmode": "verify-full", "sslrootcert": ""}),
        (True, {"sslmode": "verify-full", "sslrootcert": "system"}),
        (True, {}),
    ],
)
def test_production_refuses_a_connection_without_verified_tls(monkeypatch, ssl_in_use, parameters):
    monkeypatch.setenv("CARELOG_ENV", "production")

    connection = TransportFakeConnection(ssl_in_use, parameters)

    assert token_transport._uses_safe_connection(connection) is False


def test_an_unreadable_mode_needs_verified_tls(monkeypatch):
    monkeypatch.delenv("CARELOG_ENV", raising=False)

    assert token_transport._uses_safe_connection(TransportFakeConnection(False, {})) is False


@pytest.mark.parametrize("mode", ["development", "test"])
def test_development_and_test_may_use_a_local_connection_without_tls(monkeypatch, mode):
    monkeypatch.setenv("CARELOG_ENV", mode)

    assert token_transport._uses_safe_connection(TransportFakeConnection(False, {})) is True


def test_a_cursor_that_is_not_a_server_binding_cursor_is_refused(monkeypatch):
    # A ClientCursor would put the token into the SQL text. Nothing is read
    # and nothing is sent before the refusal.
    def no_read(cursor):
        raise AssertionError("no setting may be read")

    monkeypatch.setattr(token_transport, "select_token_logging_settings", no_read)

    class ClientCursorLike(psycopg.ClientCursor):
        pass

    for cursor in (object(), None, ClientCursorLike.__new__(ClientCursorLike)):
        with pytest.raises(LifecycleUnavailableError) as error:
            token_transport.require_safe_token_transport(cursor)
        assert error.value.code == token_transport.UNAVAILABLE_TOKEN_TRANSPORT


# BOUNDED LOCK WAITS OF THE DEFINER CALLS (SEC-V1-04D-R1, F-04D-5)
#
# A fake database records every statement of an activation step and every end
# of its transactions, in order. The definer call fails with the SQLSTATE of a
# lock timeout. The real transaction runner of the session service runs the
# step, so the tests show the whole chain: the bound is set right before the
# transport check, the transport check is the last statement before the call,
# and a lock timeout is a generic SessionUnavailableError after the connection
# was closed without a commit, never a retry that would send the token again.

LOCK_NOT_AVAILABLE = "55P03"
FAKE_USER_ID = 7
FAKE_SESSION_ID = 9
FAKE_AUTHENTICATOR_ID = 5
FAKE_TIME_STEP = 57
FAKE_VERIFIER = "$argon2id$v=19$synthetic-unit-verifier"


class RecordingCursor:
    def __enter__(self):
        return self

    def __exit__(self, error_type, error, traceback):
        return False


class RecordingConnection:
    def __init__(self, events):
        self.events = events

    def cursor(self):
        return RecordingCursor()

    def commit(self):
        self.events.append("commit")

    def rollback(self):
        self.events.append("rollback")

    def close(self):
        self.events.append("close")


class DefinerStepDatabase:
    # The fake database of one activation step. The reads say that the
    # invitation or the process is open, and the definer call raises the
    # error of a lock timeout. With fail_read the verifier read of a
    # completion (read_activation_authenticator) raises it instead, so the
    # timeout can hit the read itself.

    def __init__(self, fail_read=False):
        self.events = []
        self.fail_read = fail_read

    def connect(self):
        self.events.append("connect")
        return RecordingConnection(self.events)

    def read_invitation(self, cursor, token):
        # R03D: the bounded read with the RAW token (the activation connection)
        self.events.append("select")
        return {"is_open": True, "kind": "member"}

    def read_process(self, cursor, token):
        # R03D: the bounded read with the RAW token (the verifier connection)
        self.events.append("select")
        return {"is_open": True, "user_id": FAKE_USER_ID}

    def set_lock_timeout(self, cursor, milliseconds):
        self.events.append(("lock_timeout", milliseconds))

    def check_transport(self, cursor):
        self.events.append("transport")

    def set_statement_timeout(self, cursor, milliseconds):
        # The statement timeout of the time budget (SEC-V1-04D-R4B). Only the
        # position matters here, and that the value is a positive number.
        assert type(milliseconds) is int
        assert milliseconds > 0
        self.events.append("statement_timeout")

    def read_authenticator(self, cursor, token, authenticator_id):
        # The verifier read of a completion: a plausible stored row, or the
        # error of a lock timeout
        self.events.append("read")
        if self.fail_read:
            raise AuthStatementError(LOCK_NOT_AVAILABLE)
        return {
            "id": FAKE_AUTHENTICATOR_ID,
            "user_id": FAKE_USER_ID,
            "version": 1,
            "material_version": 1,
        }

    def call_definer(self, cursor, *arguments):
        self.events.append("definer_call")
        raise AuthStatementError(LOCK_NOT_AVAILABLE)


# The raw session token of the accepting context. The context holds only its
# digest (SEC-V1-04F-R03C): the acceptance binds the raw token to it.
ACCEPTING_SESSION_TOKEN = tokens.generate_token()


class UntouchedLimiter:
    # A limiter that fails the test when the code uses it in any way
    def __getattr__(self, name):
        raise AssertionError("the limiter must not be used")


def make_accepting_context():
    # A real context: the acceptance reads its user and its session digest
    now = datetime.now(timezone.utc)
    return security_context.SecurityContext(
        security_context._CONTEXT_KEY,
        FAKE_USER_ID,
        FAKE_SESSION_ID,
        1,
        "aal2",
        now - timedelta(minutes=5),
        now + timedelta(hours=1),
        tokens.hash_token(ACCEPTING_SESSION_TOKEN, purpose="session"),
    )


def fake_password_hash(password, blocklist, config):
    return (FAKE_VERIFIER, None)


def fake_matching_seed(*arguments):
    # The seed is open and the code matches the step
    return FAKE_TIME_STEP


def unit_clock():
    return datetime(2030, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def use_definer_step_database(monkeypatch, database):
    replacements = (
        ("read_invitation_summary", database.read_invitation),
        ("read_activation_process", database.read_process),
        ("set_local_lock_timeout", database.set_lock_timeout),
        ("require_safe_token_transport", database.check_transport),
        ("call_redeem_invitation", database.call_definer),
        ("read_activation_authenticator", database.read_authenticator),
        ("complete_verified_activation", database.call_definer),
        ("call_accept_verified_invitation", database.call_definer),
        ("call_read_verified_acceptance", database.call_definer),
        ("hash_new_password_checked", fake_password_hash),
        ("match_pending_seed", fake_matching_seed),
    )
    for name, replacement in replacements:
        monkeypatch.setattr(account_activation, name, replacement)
    # The arming helper of the session service runs in its own module
    monkeypatch.setattr(
        session_service, "set_local_statement_timeout", database.set_statement_timeout
    )


def run_definer_step(step, connect):
    token = hashlib.sha256(b"synthetic unit token").digest()

    if step == "redeem":
        # The invitation read uses the activation connection and the call the
        # verifier connection; one fake database serves both
        return account_activation._redeem(
            token,
            "Synthetic Person",
            "synthetic unit passphrase",
            connect,
            connect,
            None,
            DEVELOPMENT_POLICY,
            lifecycle_policy.DEVELOPMENT_LIFECYCLE_POLICY,
            DEFAULT_CONFIG,
            PINS,
        )
    if step == "complete" or step == "complete_read":
        return account_activation._complete(
            token,
            FAKE_USER_ID,
            FAKE_AUTHENTICATOR_ID,
            "123456",
            connect,
            None,
            SCOPE_ID,
            RecoveryCodeDigester(key=KEY, material_version=1),
            DEVELOPMENT_POLICY,
            lifecycle_policy.DEVELOPMENT_LIFECYCLE_POLICY.recovery_code_count,
            unit_clock,
        )
    session_bytes = tokens.decode_token(ACCEPTING_SESSION_TOKEN)
    return account_activation._accept(
        make_accepting_context(), token, session_bytes, connect, DEVELOPMENT_POLICY, PINS
    )


# The statements of the transaction that sends the token, after its reads
# (SEC-V1-04D-R4B: the statement timeout is armed after the guard, which
# demands statement_timeout 0, and before the call)
DEFINER_TRANSACTION_END = [
    ("lock_timeout", account_activation.DEFINER_LOCK_TIMEOUT_MS),
    "transport",
    "statement_timeout",
    "definer_call",
    "close",
]

# R03B: the verifier read of a completion is a bounded transaction of its own,
# in front of the one that makes the definer call. It sends the raw token too,
# so it sets the bound and passes the transport check first. It is rolled back.
VERIFIER_READ_TRANSACTION = [
    "connect",
    ("lock_timeout", account_activation.DEFINER_LOCK_TIMEOUT_MS),
    "transport",
    "statement_timeout",
    "read",
]

EXPECTED_DEFINER_STEP_EVENTS = {
    # The read before Argon2id is its own transaction, rolled back. It is a
    # normal runner call, no token is sent in it (no transport check), so the
    # runner arms the statement timeout of the budget right after the connect.
    # The transaction of the verifier that sends the token has nothing to read:
    # it arms the timeout itself (see above).
    # R03D: the pre-read sends the RAW invitation token on the activation
    # connection, so it sets the bound and passes the transport check first
    "redeem": [
        "connect",
        ("lock_timeout", account_activation.DEFINER_LOCK_TIMEOUT_MS),
        "transport",
        "statement_timeout",
        "select",
        "rollback",
        "close",
        "connect",
    ]
    + DEFINER_TRANSACTION_END,
    "complete": VERIFIER_READ_TRANSACTION
    + ["rollback", "close", "connect"]
    + DEFINER_TRANSACTION_END,
    # The lock timeout hits the read itself: no second transaction, no call
    "complete_read": VERIFIER_READ_TRANSACTION + ["close"],
    # R03D: the bound, the guard and the arming come before the bounded read
    "accept": [
        "connect",
        ("lock_timeout", account_activation.DEFINER_LOCK_TIMEOUT_MS),
        "transport",
        "statement_timeout",
        "select",
        "definer_call",
        "close",
    ],
}

# The event of the one statement that failed with the lock timeout
FAILING_EVENT = {
    "redeem": "definer_call",
    "complete": "definer_call",
    "complete_read": "read",
    "accept": "definer_call",
}


def test_the_definer_lock_timeout_is_five_seconds_and_never_retried():
    assert account_activation.DEFINER_LOCK_TIMEOUT_MS == 5000
    # A retry of a lock timeout would send the token a second time
    assert LOCK_NOT_AVAILABLE not in RETRYABLE_SQLSTATES


@pytest.mark.parametrize("step", ["redeem", "complete", "complete_read", "accept"])
def test_a_lock_timeout_of_a_definer_call_is_a_generic_503_without_commit_or_retry(
    monkeypatch, step
):
    database = DefinerStepDatabase(fail_read=(step == "complete_read"))
    use_definer_step_database(monkeypatch, database)

    with pytest.raises(SessionUnavailableError) as raised:
        run_definer_step(step, database.connect)

    # Not an unknown commit: nothing was committed, and the step may be tried
    # again later
    assert type(raised.value) is SessionUnavailableError
    assert raised.value.code == UNAVAILABLE_DATABASE
    assert str(raised.value) == UNAVAILABLE_ERROR
    # No database error is chained to it
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    # The bound right before the transport check, the transport check, the
    # arming of the statement timeout right before the one call, then only
    # the close (an open transaction is rolled back when its connection
    # closes): no commit and no second attempt
    assert database.events == EXPECTED_DEFINER_STEP_EVENTS[step]
    assert database.events.count(FAILING_EVENT[step]) == 1
    if step == "complete_read":
        # The read failed first: the completion call was never reached
        assert "definer_call" not in database.events
    assert "commit" not in database.events


# RESPONSE FLOOR


def test_response_floor_waits_for_the_remaining_time():
    pauses = []

    lifecycle_support.wait_for_response_floor(
        10.0, lifecycle_policy.RESET_REQUEST_RESPONSE_FLOOR, fixed_clock(10.25), pauses.append
    )

    assert pauses == pytest.approx([0.5])


def test_response_floor_does_not_wait_when_it_has_passed():
    pauses = []

    lifecycle_support.wait_for_response_floor(
        10.0, lifecycle_policy.RESET_REQUEST_RESPONSE_FLOOR, fixed_clock(12.0), pauses.append
    )

    assert pauses == []


def fixed_clock(value):
    # A fake monotonic clock that always returns one value.
    def read():
        return value

    return read


def test_reset_request_waits_for_the_floor_without_a_connection():
    pauses = []
    ticks = [100.0, 100.25]

    def monotonic():
        return ticks.pop(0)

    # An identifier that is not text never reaches the limiter or the database.
    outcome = password_reset.request_password_reset(
        12345,
        None,
        None,
        fail_connect,
        fail_connect,
        monotonic=monotonic,
        sleep=pauses.append,
    )

    assert outcome.token is None
    assert outcome.user_id is None
    assert outcome.issued is False
    assert pauses == pytest.approx([0.5])


def make_issued_outcome():
    return password_reset.ResetRequestOutcome("T" * 43, 7)


def fixed_outcome(outcome):
    # A replacement of the request step that returns a fixed outcome.
    def fake_request(*arguments):
        return outcome

    return fake_request

def test_the_reset_link_is_sent_inside_the_floor_after_the_work(monkeypatch):
    # SEC-V1-04 review: no task runs after the response. The service does the
    # work, then sends the link, then waits for the rest of the floor.
    events = []
    ticks = [100.0, 100.25]

    def monotonic():
        return ticks.pop(0)

    def pause(seconds):
        events.append(("pause", seconds))

    def fake_request(*arguments):
        events.append(("work",))
        return make_issued_outcome()

    def deliver(user_id, token, expires_at):
        events.append(("deliver", user_id, token))
        assert expires_at is not None

    monkeypatch.setattr(password_reset, "_request", fake_request)

    outcome = password_reset.request_password_reset(
        "someone@example.com",
        None,
        None,
        fail_connect,
        fail_connect,
        monotonic=monotonic,
        sleep=pause,
        deliver=deliver,
    )

    assert outcome.issued is True
    assert events[0] == ("work",)
    assert events[1] == ("deliver", 7, "T" * 43)
    assert events[2][0] == "pause"
    assert events[2][1] == pytest.approx(0.5)
    assert len(events) == 3


def test_a_reset_that_was_not_inserted_sends_nothing_and_has_the_same_floor(monkeypatch):
    events = []
    ticks = [100.0, 100.25]

    def monotonic():
        return ticks.pop(0)

    def pause(seconds):
        events.append(("pause", seconds))

    def deliver(user_id, token, expires_at):
        events.append(("deliver",))

    monkeypatch.setattr(
        password_reset,
        "_request",
        fixed_outcome(password_reset.ResetRequestOutcome(None, None)),
    )

    outcome = password_reset.request_password_reset(
        "someone@example.com",
        None,
        None,
        fail_connect,
        fail_connect,
        monotonic=monotonic,
        sleep=pause,
        deliver=deliver,
    )

    assert outcome.issued is False
    assert len(events) == 1
    assert events[0][0] == "pause"
    assert events[0][1] == pytest.approx(0.5)


def test_the_floor_is_kept_when_the_delivery_fails(monkeypatch):
    pauses = []
    ticks = [100.0, 100.25]

    def monotonic():
        return ticks.pop(0)

    def deliver(user_id, token, expires_at):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(
        password_reset, "_request", fixed_outcome(make_issued_outcome())
    )

    with pytest.raises(RuntimeError):
        password_reset.request_password_reset(
            "someone@example.com",
            None,
            None,
            fail_connect,
            fail_connect,
            monotonic=monotonic,
            sleep=pauses.append,
            deliver=deliver,
        )

    assert pauses == pytest.approx([0.5])


def test_the_reset_delivery_must_be_callable():
    with pytest.raises(TypeError):
        password_reset.request_password_reset(
            "someone@example.com", None, None, fail_connect, fail_connect, deliver="mail"
        )


# EARLY REFUSALS (no connection is opened)


def test_reset_completion_needs_exactly_one_second_factor():
    token = tokens.generate_token()

    for totp_code, recovery_code in ((None, None), ("123456", CODE_SECRET)):
        outcome = password_reset.complete_password_reset(
            token,
            "new password",
            totp_code,
            recovery_code,
            None,
            None,
            None,
            None,
            fail_connect,
            fail_connect,
            None,
            SCOPE_ID,
            None,
            None,
        )
        assert outcome.reason == password_reset.REASON_REFUSED
        assert outcome.completed is False


def test_reset_completion_refuses_a_malformed_token():
    outcome = password_reset.complete_password_reset(
        "not a token",
        "new password",
        "123456",
        None,
        None,
        None,
        None,
        None,
        fail_connect,
        fail_connect,
        None,
        SCOPE_ID,
        None,
        None,
    )

    assert outcome.reason == password_reset.REASON_REFUSED


def test_reset_with_a_recovery_code_needs_the_recovery_key():
    with pytest.raises(LifecycleUnavailableError):
        password_reset.complete_password_reset(
            tokens.generate_token(),
            "new password",
            None,
            CODE_SECRET,
            None,
            None,
            None,
            None,
            fail_connect,
            fail_connect,
            None,
            SCOPE_ID,
            None,
            None,
        )


def test_activation_completion_needs_the_recovery_key_before_any_read():
    with pytest.raises(LifecycleUnavailableError):
        account_activation.complete_activation(
            tokens.generate_token(),
            1,
            "123456",
            None,
            None,
            fail_connect,
            fail_connect,
            None,
            SCOPE_ID,
            None,
        )


def test_a_stale_recovery_key_ends_the_completion_before_the_code_is_judged(monkeypatch):
    # SEC-V1-04 F3: the stored key version is compared first. A stale key is
    # "unavailable" without telling whether the code was right, and the
    # pending seed is never opened.
    stored = {"user_id": 7, "version": 1, "material_version": 1}
    judged = []

    def read_stored(connect, work, attempts, arm_statement_timeout=True):
        return stored

    def judge(*arguments):
        judged.append(arguments)
        return 1

    monkeypatch.setattr(account_activation, "_run_with_retries", read_stored)
    monkeypatch.setattr(account_activation, "match_pending_seed", judge)

    with pytest.raises(LifecycleUnavailableError):
        account_activation._complete(
            bytes(32),
            7,
            1,
            "123456",
            fail_connect,
            None,
            SCOPE_ID,
            RecoveryCodeDigester(key=KEY, material_version=2),
            DEVELOPMENT_POLICY,
            10,
            account_activation.system_clock,
        )

    assert judged == []


class CountingConnect:
    # A connection factory that only counts its calls and never connects
    def __init__(self):
        self.calls = 0

    def __call__(self):
        self.calls += 1
        raise AssertionError("no connection may be opened")


def start_enrollment(verifier, token_limiter):
    return account_activation.begin_activation_enrollment(
        tokens.generate_token(),
        fail_connect,
        fail_connect,
        fail_connect,
        None,
        SCOPE_ID,
        verifier_connect=verifier,
        token_limiter=token_limiter,
        source=None,
    )


def complete_enrollment(verifier, token_limiter):
    return account_activation.complete_activation(
        tokens.generate_token(),
        1,
        "123456",
        None,
        None,
        fail_connect,
        fail_connect,
        None,
        SCOPE_ID,
        RecoveryCodeDigester(key=KEY),
        verifier_connect=verifier,
        token_limiter=token_limiter,
    )


@pytest.mark.parametrize("call", [start_enrollment, complete_enrollment])
def test_the_activation_steps_need_the_token_limiter_before_any_read(call):
    # F-R04 (R03D-R5, F9): without the lifecycle token limiter nothing is read
    verifier = CountingConnect()

    with pytest.raises(LifecycleUnavailableError) as raised:
        call(verifier, None)

    assert raised.value.code == "wiring"
    assert verifier.calls == 0


@pytest.mark.parametrize("call", [start_enrollment, complete_enrollment])
def test_the_process_is_read_only_inside_the_token_limiter(monkeypatch, call):
    # The limiter decides first: an attempt that it refuses reads no process
    verifier = CountingConnect()
    purposes = []

    def refuse(limiter, purpose, account_key, source, pool, operation):
        purposes.append(purpose)
        return None

    monkeypatch.setattr(account_activation, "run_rate_limited_with_key", refuse)

    assert call(verifier, object()) is None
    assert purposes == ["lifecycle_token"]
    assert verifier.calls == 0


def test_activation_completion_refuses_a_malformed_process_token():
    outcome = account_activation.complete_activation(
        "not a token",
        1,
        "123456",
        None,
        None,
        fail_connect,
        fail_connect,
        None,
        SCOPE_ID,
        RecoveryCodeDigester(key=KEY),
    )

    assert outcome.reason == account_activation.REASON_REFUSED
    assert outcome.code_set is None


def test_invitation_redemption_refuses_a_malformed_token():
    outcome = account_activation.redeem_invitation(
        "not a token", "Name", "password", None, None, fail_connect, None
    )

    assert outcome.reason == account_activation.REASON_REFUSED
    assert outcome.process is None


@pytest.mark.parametrize("bad_token", ["", "not a token", None, 5, "A" * 44, "!" * 43])
def test_invitation_inspection_refuses_a_malformed_token_before_any_work(bad_token):
    # No limiter, no connection: the attempt of a token that cannot exist needs
    # no budget and no lookup.
    assert account_activation.inspect_invitation(bad_token, None, None, fail_connect) is None


def test_the_invitation_summary_has_a_fixed_shape():
    summary = account_activation.InvitationSummary(
        "Organization", "worker", account_activation.FLOW_NEW_ACCOUNT, "later"
    )
    bootstrap = account_activation.InvitationSummary(
        None, None, account_activation.FLOW_EXISTING_ACCOUNT, "later"
    )

    assert summary.flow == "new_account"
    assert bootstrap.organization_name is None
    assert sorted(summary.__slots__) == ["expires_at", "flow", "organization_name", "role"]
    with pytest.raises(ValueError):
        account_activation.InvitationSummary("Organization", "worker", "other", "later")
    with pytest.raises(ValueError):
        account_activation.InvitationSummary(5, "worker", "new_account", "later")
    with pytest.raises(ValueError):
        account_activation.InvitationSummary("Organization", 5, "new_account", "later")


def test_activation_enrollment_refuses_a_malformed_process_token():
    outcome = account_activation.begin_activation_enrollment(
        "not a token", fail_connect, fail_connect, fail_connect, None, SCOPE_ID
    )

    assert outcome.reason == mfa_enrollment.REASON_REFUSED


def test_invitation_acceptance_needs_a_security_context():
    with pytest.raises(TypeError):
        account_activation.accept_invitation(
            None,
            tokens.generate_token(),
            None,
            None,
            fail_connect,
            session_token=ACCEPTING_SESSION_TOKEN,
        )


def refused_acceptance(session_token):
    # An acceptance with a valid context and invitation token. The limiter and
    # the connection fail the test when they are touched.
    return account_activation.accept_invitation(
        make_accepting_context(),
        tokens.generate_token(),
        make_source(),
        UntouchedLimiter(),
        fail_connect,
        session_token=session_token,
    )


def test_an_acceptance_without_a_session_token_is_refused_before_any_work():
    outcome = refused_acceptance(None)

    assert outcome.reason == account_activation.REASON_REFUSED
    assert outcome.organization_id is None


@pytest.mark.parametrize("bad_token", ["", "not a token", 5, b"x" * 32, "A" * 44, "!" * 43])
def test_an_acceptance_with_a_malformed_session_token_is_refused_before_any_work(bad_token):
    outcome = refused_acceptance(bad_token)

    assert outcome.reason == account_activation.REASON_REFUSED
    assert outcome.organization_id is None


def test_an_acceptance_with_the_token_of_another_session_is_refused_before_any_work():
    # A well formed token whose digest differs from the digest of the context
    other = tokens.generate_token()
    assert other != ACCEPTING_SESSION_TOKEN

    outcome = refused_acceptance(other)

    assert outcome.reason == account_activation.REASON_REFUSED
    assert outcome.organization_id is None


def test_an_acceptance_with_the_stored_digest_as_session_token_is_refused_before_any_work():
    digest = tokens.hash_token(ACCEPTING_SESSION_TOKEN, purpose="session")
    encoded = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    candidates = [digest, digest.hex(), encoded]

    for candidate in candidates:
        outcome = refused_acceptance(candidate)

        assert outcome.reason == account_activation.REASON_REFUSED
        assert outcome.organization_id is None


def test_password_change_needs_a_security_context():
    with pytest.raises(TypeError):
        password_change.change_password(
            None, tokens.generate_token(), "new password", fail_connect, None
        )


def test_step_up_issue_needs_a_security_context():
    with pytest.raises(TypeError):
        step_up.issue_step_up_proof(
            None,
            "password-change",
            "password",
            "123456",
            None,
            None,
            None,
            fail_connect,
            fail_connect,
            None,
            SCOPE_ID,
        )


def test_recovery_regeneration_needs_a_security_context():
    with pytest.raises(TypeError):
        mfa_recovery.regenerate_recovery_codes(
            None, tokens.generate_token(), fail_connect, RecoveryCodeDigester(key=KEY)
        )


def test_recovery_completion_needs_the_recovery_key_before_any_read():
    with pytest.raises(LifecycleUnavailableError):
        mfa_recovery.complete_recovery_enrollment(
            tokens.generate_token(),
            1,
            "123456",
            None,
            None,
            fail_connect,
            fail_connect,
            fail_connect,
            None,
            SCOPE_ID,
            None,
        )


def test_recovery_completion_refuses_a_malformed_proof():
    outcome = mfa_recovery.complete_recovery_enrollment(
        "not a token",
        1,
        "123456",
        None,
        None,
        fail_connect,
        fail_connect,
        fail_connect,
        None,
        SCOPE_ID,
        RecoveryCodeDigester(key=KEY),
    )

    assert outcome.reason == mfa_recovery.REASON_REFUSED
    assert outcome.code_set is None


def test_recovery_enrollment_refuses_a_malformed_proof():
    outcome = mfa_recovery.begin_recovery_enrollment_with_proof(
        "not a token", fail_connect, fail_connect, None, SCOPE_ID
    )

    assert outcome.reason == mfa_recovery.REASON_STEP_UP_REQUIRED


# RECOVERY TIMES PER ATTEMPT (SEC-V1-04D-R2C)
#
# The repository statements are fakes. The connect factory moves the service
# clock before every connection, as a slow connect or a retry pause would do,
# and the first attempt ends in a certain rollback (40001).

RECOVERY_START = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
CONNECT_DELAY = timedelta(seconds=40)
# Positions of the time arguments after the cursor
CHALLENGE_NOW = 6
PROOF_CONSUME_NOW = 2
PROOF_ISSUED_AT = 5
PROOF_EXPIRES_AT = 6


class MovingClock:
    # A service clock that the connect factory moves
    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now


class MovingConnect:
    def __init__(self, clock):
        self.clock = clock
        self.events = []

    def __call__(self):
        self.clock.now = self.clock.now + CONNECT_DELAY
        self.events.append("connect")
        return RecordingConnection(self.events)


class RecordingStep:
    # Replaces a repository statement and records the arguments after the
    # cursor. One value per call, the last one for every later call; an
    # exception is raised.
    def __init__(self, values):
        self.values = values
        self.calls = []

    def __call__(self, cursor, *arguments):
        self.calls.append(arguments)
        index = len(self.calls) - 1
        value = self.values[-1]
        if index < len(self.values):
            value = self.values[index]
        if isinstance(value, Exception):
            raise value
        return value


def no_statement(cursor, *arguments):
    return None


def use_recovery_fakes(monkeypatch):
    monkeypatch.setattr(mfa_recovery, "set_local_lock_timeout", no_statement)
    monkeypatch.setattr(session_service, "set_local_statement_timeout", no_statement)


def test_a_recovery_proof_is_consumed_on_the_clock_of_each_attempt(monkeypatch):
    use_recovery_fakes(monkeypatch)
    consume = RecordingStep([AuthStatementError("40001"), 11])
    monkeypatch.setattr(mfa_recovery, "consume_recovery_proof", consume)
    clock = MovingClock(RECOVERY_START)
    connect = MovingConnect(clock)

    consumed = mfa_recovery.consume_recovery_proof_once(
        tokens.generate_token(), FAKE_USER_ID, connect, DEVELOPMENT_POLICY, clock
    )

    assert consumed is True
    assert connect.events.count("connect") == 2
    first_time = RECOVERY_START + CONNECT_DELAY
    second_time = RECOVERY_START + CONNECT_DELAY + CONNECT_DELAY
    assert consume.calls[0][PROOF_CONSUME_NOW] == to_database_time(first_time)
    assert consume.calls[1][PROOF_CONSUME_NOW] == to_database_time(second_time)


def test_a_recovery_redemption_takes_its_times_from_the_attempt_that_committed(monkeypatch):
    use_recovery_fakes(monkeypatch)
    challenge = RecordingStep([1])
    code = RecordingStep([1])
    proof = RecordingStep([AuthStatementError("40001"), 21])
    monkeypatch.setattr(mfa_recovery, "consume_mfa_challenge", challenge)
    monkeypatch.setattr(mfa_recovery, "consume_recovery_code", code)
    monkeypatch.setattr(mfa_recovery, "insert_recovery_proof", proof)
    clock = MovingClock(RECOVERY_START)
    connect = MovingConnect(clock)
    result = PasswordAuthenticationResult(
        user_id=FAKE_USER_ID,
        auth_generation=1,
        credential_id=10,
        credential_version=1,
        password_verified=True,
        mfa_required=True,
        rehash_required=False,
    )
    challenge_digest = hashlib.sha256(b"synthetic challenge").digest()
    code_digest = hashlib.sha256(b"synthetic code").digest()

    outcome = mfa_recovery._redeem(
        result, challenge_digest, code_digest, 1, connect, DEVELOPMENT_POLICY, clock
    )

    first_time = RECOVERY_START + CONNECT_DELAY
    second_time = RECOVERY_START + CONNECT_DELAY + CONNECT_DELAY
    expires_at = second_time + mfa_recovery.RECOVERY_PROOF_LIFETIME
    assert outcome.reason == mfa_recovery.REASON_REDEEMED
    assert connect.events.count("connect") == 2
    assert challenge.calls[0][CHALLENGE_NOW] == to_database_time(first_time)
    assert challenge.calls[1][CHALLENGE_NOW] == to_database_time(second_time)
    assert proof.calls[1][PROOF_ISSUED_AT] == to_database_time(second_time)
    assert proof.calls[1][PROOF_EXPIRES_AT] == to_database_time(expires_at)
    assert outcome.proof.expires_at == expires_at


# RECOVERY CODE BATCH


def test_recovery_code_batch_needs_a_digester():
    with pytest.raises(LifecycleUnavailableError):
        mfa_recovery.new_recovery_code_batch(1, None, 3)
    with pytest.raises(TypeError):
        mfa_recovery.new_recovery_code_batch(1, object(), 3)


@pytest.mark.parametrize("count", [0, -1, True, 2.0, MAX_RECOVERY_CODE_COUNT + 1])
def test_recovery_code_batch_refuses_a_bad_count(count):
    with pytest.raises(ValueError):
        mfa_recovery.new_recovery_code_batch(1, RecoveryCodeDigester(key=KEY), count)


def test_recovery_code_batch_has_distinct_codes_and_bound_digests():
    digester = RecoveryCodeDigester(key=KEY)

    codes, digests = mfa_recovery.new_recovery_code_batch(7, digester, 10)

    assert len(codes) == 10
    assert len(set(codes)) == 10
    assert len(digests) == 10
    for index in range(len(codes)):
        assert len(digests[index]) == 32
        assert digests[index] == digester.digest(7, codes[index])
    # A digest is bound to its user
    assert digester.digest(8, codes[0]) != digests[0]


# RESULT OBJECTS


def test_redemption_outcome_cannot_be_forged():
    process = account_activation.ActivationProcess(TOKEN_SECRET, 1800)

    with pytest.raises(ValueError):
        account_activation.RedemptionOutcome("redeemed", None)
    with pytest.raises(ValueError):
        account_activation.RedemptionOutcome("refused", process)
    with pytest.raises(ValueError):
        account_activation.RedemptionOutcome("unknown", None)
    assert account_activation.RedemptionOutcome("redeemed", process).process is process


def test_activation_outcome_cannot_be_forged():
    codes = RecoveryCodeSet((CODE_SECRET,))

    with pytest.raises(ValueError):
        account_activation.ActivationOutcome("activated", None)
    with pytest.raises(ValueError):
        account_activation.ActivationOutcome("invalid_code", codes)
    assert account_activation.ActivationOutcome("activated", codes).code_set is codes
    assert account_activation.ActivationOutcome("invalid_code", None).code_set is None


def test_acceptance_outcome_cannot_be_forged():
    with pytest.raises(ValueError):
        account_activation.AcceptanceOutcome("accepted", None)
    with pytest.raises(ValueError):
        account_activation.AcceptanceOutcome("refused", 5)
    assert account_activation.AcceptanceOutcome("accepted", 5).organization_id == 5


def test_password_change_outcome_cannot_be_forged():
    with pytest.raises(ValueError):
        password_change.PasswordChangeOutcome("weak_password")
    with pytest.raises(ValueError):
        password_change.PasswordChangeOutcome("changed", "too_short")
    with pytest.raises(ValueError):
        password_change.PasswordChangeOutcome("unknown")
    assert password_change.PasswordChangeOutcome("changed").changed is True
    assert password_change.PasswordChangeOutcome("refused").changed is False


def test_password_reset_outcome_cannot_be_forged():
    with pytest.raises(ValueError):
        password_reset.PasswordResetOutcome("weak_password")
    with pytest.raises(ValueError):
        password_reset.PasswordResetOutcome("reset", "too_short")
    with pytest.raises(ValueError):
        password_reset.PasswordResetOutcome("unknown")
    assert password_reset.PasswordResetOutcome("reset").completed is True


def test_step_up_outcome_cannot_be_forged():
    proof = step_up.StepUpProof(TOKEN_SECRET, "password-change", 300)

    with pytest.raises(ValueError):
        step_up.StepUpOutcome("issued", None)
    with pytest.raises(ValueError):
        step_up.StepUpOutcome("refused", proof)
    assert step_up.StepUpOutcome("issued", proof).external_code == step_up.EXTERNAL_ISSUED
    assert step_up.StepUpOutcome("refused", None).external_code == step_up.EXTERNAL_REFUSED


def test_recovery_completion_outcome_cannot_be_forged():
    codes = RecoveryCodeSet((CODE_SECRET,))

    with pytest.raises(ValueError):
        mfa_recovery.RecoveryCompletionOutcome("completed", None)
    with pytest.raises(ValueError):
        mfa_recovery.RecoveryCompletionOutcome("refused", codes)
    assert mfa_recovery.RecoveryCompletionOutcome("completed", codes).code_set is codes
    assert mfa_recovery.RecoveryCompletionOutcome("invalid_code", None).code_set is None


def test_secrets_are_not_in_any_repr():
    objects = [
        account_activation.ActivationProcess(TOKEN_SECRET, 1800),
        step_up.StepUpProof(TOKEN_SECRET, "mfa-change", 300),
        password_reset.ResetRequestOutcome(TOKEN_SECRET, 1),
        RecoveryCodeSet((CODE_SECRET,)),
        account_activation.ActivationOutcome(
            "activated", RecoveryCodeSet((CODE_SECRET,))
        ),
        mfa_recovery.RecoveryCompletionOutcome(
            "completed", RecoveryCodeSet((CODE_SECRET,))
        ),
        RecoveryCodeDigester(key=KEY),
    ]

    for item in objects:
        text = repr(item) + str(item)
        assert TOKEN_SECRET not in text
        assert CODE_SECRET not in text
        assert str(KEY) not in text


# LOADING OF THE RECOVERY CODE DIGEST KEY


class FakeCursor:
    def __init__(self, row):
        self.row = row

    def __enter__(self):
        return self

    def __exit__(self, exc_type, error, traceback):
        return False

    def execute(self, query, params=()):
        return None

    def fetchone(self):
        return self.row


class FakeConnection:
    def __init__(self, row):
        self.row = row
        self.closed = False

    def cursor(self):
        return FakeCursor(self.row)

    def commit(self):
        return None

    def rollback(self):
        return None

    def close(self):
        self.closed = True


class FakeConnect:
    # Each call returns a new connection, and every connection is kept.
    def __init__(self, row=None, error=None):
        self.row = row
        self.error = error
        self.connections = []

    def __call__(self):
        if self.error is not None:
            raise self.error
        connection = FakeConnection(self.row)
        self.connections.append(connection)
        return connection


class FakeProvider:
    def __init__(self, provider_id="fake-kms", key=KEY, error=None, connect=None):
        self.provider_id = provider_id
        self.key = key
        self.error = error
        self.connect = connect
        self.contexts = []
        self.open_connections_at_unwrap = None

    def create_data_key(self, *, context):
        raise AssertionError("a runtime never creates the recovery key")

    def unwrap_data_key(self, wrapped, *, context):
        self.contexts.append(context)
        if self.connect is not None:
            open_count = 0
            for connection in self.connect.connections:
                if not connection.closed:
                    open_count += 1
            self.open_connections_at_unwrap = open_count
        if self.error is not None:
            raise self.error
        return self.key


def make_row(provider_id="fake-kms", material_version=1):
    return (
        1,
        material_version,
        provider_id,
        "recovery-kek",
        1,
        bytes(16),
        b"wrapped-key-bytes",
    )


def test_the_stored_key_is_unwrapped_into_a_digester():
    connect = FakeConnect(make_row())
    provider = FakeProvider()

    digester = recovery_digest_key.load_recovery_digester(
        connect, provider, SCOPE_ID, False
    )

    assert type(digester) is RecoveryCodeDigester
    codes, digests = mfa_recovery.new_recovery_code_batch(3, digester, 1)
    assert digests[0] == RecoveryCodeDigester(key=KEY).digest(3, codes[0])
    assert len(provider.contexts) == 1
    assert provider.contexts[0].key_purpose == KEY_PURPOSE_RECOVERY_CODE_DIGEST
    assert provider.contexts[0].scope_id == SCOPE_ID


def test_the_digester_carries_the_material_version_of_the_stored_key():
    # SEC-V1-04 review: a set of codes is stored with the version of the key
    # that made it, so the digester must know the version of its key.
    digester = recovery_digest_key.load_recovery_digester(
        FakeConnect(make_row(material_version=4)), FakeProvider(), SCOPE_ID, False
    )

    assert digester.material_version == 4


def test_a_digester_made_without_a_version_has_version_one():
    assert RecoveryCodeDigester(key=KEY).material_version == 1


@pytest.mark.parametrize("version", [0, -1, "1", None, 1.0, True])
def test_a_digester_needs_a_positive_integer_material_version(version):
    # A bool is not accepted as a version number either.
    with pytest.raises(ValueError):
        RecoveryCodeDigester(key=KEY, material_version=version)


def test_a_digester_does_not_show_its_version_or_key_in_its_repr():
    digester = RecoveryCodeDigester(key=KEY, material_version=7)

    assert "7" not in repr(digester)
    assert str(KEY) not in repr(digester)


def test_the_key_is_unwrapped_after_the_connection_was_closed():
    connect = FakeConnect(make_row())
    provider = FakeProvider(connect=connect)

    recovery_digest_key.load_recovery_digester(connect, provider, SCOPE_ID, False)

    assert len(connect.connections) == 1
    assert provider.open_connections_at_unwrap == 0


def test_no_stored_key_gives_no_digester():
    provider = FakeProvider()

    digester = recovery_digest_key.load_recovery_digester(
        FakeConnect(None), provider, SCOPE_ID, False
    )

    assert digester is None
    assert provider.contexts == []


@pytest.mark.parametrize(
    "error", [KeyUnavailableError("synthetic"), EncryptedDataError("synthetic")]
)
def test_a_provider_failure_gives_no_digester(error):
    digester = recovery_digest_key.load_recovery_digester(
        FakeConnect(make_row()), FakeProvider(error=error), SCOPE_ID, False
    )

    assert digester is None


@pytest.mark.parametrize("key", [bytes(32), b"short", bytes(range(1, 31)), None, "text"])
def test_an_unusable_key_gives_no_digester(key):
    digester = recovery_digest_key.load_recovery_digester(
        FakeConnect(make_row()), FakeProvider(key=key), SCOPE_ID, False
    )

    assert digester is None


def test_a_row_of_another_provider_gives_no_digester():
    # Stored data never decides which provider is called.
    digester = recovery_digest_key.load_recovery_digester(
        FakeConnect(make_row("other-kms")), FakeProvider(), SCOPE_ID, False
    )

    assert digester is None


@pytest.mark.parametrize("provider_id", ["dev-kms", "test-kms"])
def test_production_never_uses_a_development_or_test_provider(provider_id):
    row = make_row(provider_id)

    production = recovery_digest_key.load_recovery_digester(
        FakeConnect(row), FakeProvider(provider_id=provider_id), SCOPE_ID, True
    )
    development = recovery_digest_key.load_recovery_digester(
        FakeConnect(row), FakeProvider(provider_id=provider_id), SCOPE_ID, False
    )

    assert production is None
    assert type(development) is RecoveryCodeDigester


def test_a_database_failure_is_not_hidden():
    connect = FakeConnect(error=psycopg.OperationalError("synthetic"))

    with pytest.raises(SessionUnavailableError):
        recovery_digest_key.load_recovery_digester(
            connect, FakeProvider(), SCOPE_ID, False
        )


def test_the_loader_checks_its_arguments():
    with pytest.raises(TypeError):
        recovery_digest_key.load_recovery_digester(
            "connect", FakeProvider(), SCOPE_ID, False
        )
    with pytest.raises(TypeError):
        recovery_digest_key.load_recovery_digester(
            FakeConnect(make_row()), FakeProvider(), SCOPE_ID, "yes"
        )
    with pytest.raises(ValueError):
        recovery_digest_key.load_recovery_digester(
            FakeConnect(make_row()), FakeProvider(), SCOPE_ID, False, policy=None
        )


# VALIDATION OF THE BOUNDED ACTIVATION READS (SEC-V1-04F-R03D-R1 and R2)
#
# The repository accepts only the shapes that the minimal disclosure of the
# database functions can produce, and refuses everything else with
# AuthStatementError(None) (a 503 for the service), never a partial answer.
# The cursor returns one row with the jsonb value as a Python value.

SUMMARY_BASE_KEYS = (
    "kind",
    "is_open",
    "organization_is_active",
    "organization_name",
    "role",
    "expires_at",
    "account_is_active",
)
SUMMARY_DETAIL_FIELDS = (
    "organization_is_active",
    "organization_name",
    "role",
    "expires_at",
    "account_is_active",
)
SUMMARY_DISPLAY_FIELDS = ("organization_name", "role", "expires_at", "account_is_active")
SUMMARY_TIME_TEXT = "2030-01-02T03:04:05.123456"
SUMMARY_TIME = datetime(2030, 1, 2, 3, 4, 5, 123456)
SUMMARY_TOKEN = bytes(range(32))

# The values that a detail field may never have when it must be None
SUMMARY_NON_NONE = {
    "organization_is_active": True,
    "organization_name": "Organization",
    "role": "worker",
    "expires_at": SUMMARY_TIME_TEXT,
    "account_is_active": False,
}


def open_member_summary():
    return {
        "kind": "member",
        "is_open": True,
        "organization_is_active": True,
        "organization_name": "Organization",
        "role": "worker",
        "expires_at": SUMMARY_TIME_TEXT,
        "account_is_active": True,
    }


def open_bootstrap_summary():
    return {
        "kind": "bootstrap",
        "is_open": True,
        "organization_is_active": None,
        "organization_name": None,
        "role": None,
        "expires_at": SUMMARY_TIME_TEXT,
        "account_is_active": False,
    }


def inactive_organization_summary():
    return {
        "kind": "member",
        "is_open": True,
        "organization_is_active": False,
        "organization_name": None,
        "role": None,
        "expires_at": None,
        "account_is_active": None,
    }


def closed_summary(kind):
    return {
        "kind": kind,
        "is_open": False,
        "organization_is_active": None,
        "organization_name": None,
        "role": None,
        "expires_at": None,
        "account_is_active": None,
    }


def changed_summary(base, changes):
    value = dict(base)
    for key in changes:
        value[key] = changes[key]
    return value


def without_key(base, name):
    value = {}
    for key in base:
        if key != name:
            value[key] = base[key]
    return value


def read_summary_from(row):
    return activation_bounded_reads.read_invitation_summary(FakeCursor(row), SUMMARY_TOKEN)


def read_process_from(row):
    return activation_bounded_reads.read_activation_process(FakeCursor(row), SUMMARY_TOKEN)


def refused_summary_cases():
    cases = []
    # A closed invitation with ANY detail field that is not None
    for kind in ("member", "bootstrap"):
        for key in SUMMARY_DETAIL_FIELDS:
            value = changed_summary(closed_summary(kind), {key: SUMMARY_NON_NONE[key]})
            cases.append(pytest.param(value, id="closed_" + kind + "_" + key))
    # An open member invitation of an inactive organization with a display field
    for key in SUMMARY_DISPLAY_FIELDS:
        value = changed_summary(inactive_organization_summary(), {key: SUMMARY_NON_NONE[key]})
        cases.append(pytest.param(value, id="inactive_organization_" + key))
    # An open bootstrap invitation with an organization flag
    for flag in (True, False):
        value = changed_summary(open_bootstrap_summary(), {"organization_is_active": flag})
        cases.append(pytest.param(value, id="bootstrap_flag_" + str(flag)))
    # An unknown or malformed kind, open or closed
    for kind in ("other", "", "MEMBER", None, 5, True):
        cases.append(
            pytest.param(
                changed_summary(open_member_summary(), {"kind": kind}),
                id="open_kind_" + repr(kind),
            )
        )
        cases.append(
            pytest.param(
                changed_summary(closed_summary("member"), {"kind": kind}),
                id="closed_kind_" + repr(kind),
            )
        )
    # is_open that is not a boolean
    for flag in ("true", 1, 0, None):
        cases.append(
            pytest.param(
                changed_summary(open_member_summary(), {"is_open": flag}),
                id="is_open_" + repr(flag),
            )
        )
    # An open member invitation: the organization flag, the account flag and
    # the expiry must have their types
    cases.append(
        pytest.param(
            changed_summary(open_member_summary(), {"organization_is_active": None}),
            id="member_flag_none",
        )
    )
    cases.append(
        pytest.param(
            changed_summary(open_member_summary(), {"account_is_active": None}),
            id="member_account_none",
        )
    )
    cases.append(
        pytest.param(
            changed_summary(open_member_summary(), {"expires_at": None}), id="member_expiry_none"
        )
    )
    cases.append(
        pytest.param(
            changed_summary(open_member_summary(), {"expires_at": "not a time"}),
            id="member_expiry_invalid",
        )
    )
    cases.append(
        pytest.param(
            changed_summary(open_member_summary(), {"expires_at": "2030-01-02T03:04:05+00:00"}),
            id="member_expiry_with_zone",
        )
    )
    cases.append(
        pytest.param(
            changed_summary(open_member_summary(), {"organization_name": 5}),
            id="member_name_not_text",
        )
    )
    cases.append(
        pytest.param(
            changed_summary(open_member_summary(), {"role": 5}), id="member_role_not_text"
        )
    )
    # The wrong set of keys and values that are not an object
    cases.append(pytest.param(without_key(open_member_summary(), "role"), id="missing_key"))
    cases.append(
        pytest.param(
            changed_summary(open_member_summary(), {"extra": 1}), id="additional_key"
        )
    )
    for value in ([], "text", 5, True):
        cases.append(pytest.param(value, id="not_an_object_" + repr(value)))
    return cases


@pytest.mark.parametrize("value", refused_summary_cases())
def test_the_invitation_summary_read_refuses_every_shape_that_the_minimal_disclosure_never_gives(
    value,
):
    with pytest.raises(AuthStatementError) as raised:
        read_summary_from((value,))

    assert raised.value.sqlstate is None


def test_the_invitation_summary_read_accepts_an_open_usable_member_invitation():
    result = read_summary_from((open_member_summary(),))

    assert result == {
        "kind": "member",
        "is_open": True,
        "organization_is_active": True,
        "organization_name": "Organization",
        "role": "worker",
        "expires_at": SUMMARY_TIME,
        "account_is_active": True,
    }


def test_the_invitation_summary_read_accepts_an_open_bootstrap_invitation():
    result = read_summary_from((open_bootstrap_summary(),))

    assert result == {
        "kind": "bootstrap",
        "is_open": True,
        "organization_is_active": None,
        "organization_name": None,
        "role": None,
        "expires_at": SUMMARY_TIME,
        "account_is_active": False,
    }


def test_the_invitation_summary_read_accepts_an_open_member_invitation_of_an_inactive_organization():
    result = read_summary_from((inactive_organization_summary(),))

    assert result == inactive_organization_summary()
    assert sorted(result.keys()) == sorted(SUMMARY_BASE_KEYS)


@pytest.mark.parametrize("kind", ["member", "bootstrap"])
def test_the_invitation_summary_read_accepts_a_closed_invitation_with_no_detail(kind):
    result = read_summary_from((closed_summary(kind),))

    assert result == closed_summary(kind)


def test_the_invitation_summary_read_gives_none_for_an_unknown_token():
    # A SQL NULL (an unknown or malformed token) and no row at all
    assert read_summary_from((None,)) is None
    assert read_summary_from(None) is None


def open_process():
    return {"user_id": 7, "is_open": True}


def closed_process():
    return {"user_id": None, "is_open": False}


def test_the_process_read_accepts_an_open_process_with_an_integer_user_id():
    assert read_process_from((open_process(),)) == {"user_id": 7, "is_open": True}


def test_the_process_read_accepts_a_closed_process_without_a_user_id():
    assert read_process_from((closed_process(),)) == {"user_id": None, "is_open": False}


def test_the_process_read_gives_none_for_an_unknown_token():
    assert read_process_from((None,)) is None
    assert read_process_from(None) is None


def refused_process_cases():
    cases = []
    # A closed process with a user id
    for user_id in (7, 0, "7", True):
        cases.append(
            pytest.param(
                {"user_id": user_id, "is_open": False}, id="closed_with_" + repr(user_id)
            )
        )
    # An open process without an integer user id (a bool is not an integer)
    for user_id in (None, "7", 7.0, True, [7]):
        cases.append(
            pytest.param(
                {"user_id": user_id, "is_open": True}, id="open_with_" + repr(user_id)
            )
        )
    # is_open that is not a boolean
    for flag in ("true", 1, 0, None):
        cases.append(
            pytest.param({"user_id": 7, "is_open": flag}, id="is_open_" + repr(flag))
        )
    # The wrong set of keys and values that are not an object
    cases.append(pytest.param({"is_open": True}, id="missing_user_id"))
    cases.append(pytest.param({"user_id": 7}, id="missing_is_open"))
    cases.append(pytest.param({"user_id": 7, "is_open": True, "extra": 1}, id="additional_key"))
    for value in ([], "text", 5, True):
        cases.append(pytest.param(value, id="not_an_object_" + repr(value)))
    return cases


@pytest.mark.parametrize("value", refused_process_cases())
def test_the_process_read_refuses_every_shape_that_the_minimal_disclosure_never_gives(value):
    with pytest.raises(AuthStatementError) as raised:
        read_process_from((value,))

    assert raised.value.sqlstate is None


# CODING RULES OF THE NEW MODULES

NEW_MODULES = [
    lifecycle_policy,
    lifecycle_support,
    step_up,
    account_activation,
    password_change,
    password_reset,
    recovery_digest_key,
    mfa_recovery,
    mfa_enrollment,
    token_transport,
]
FORBIDDEN_NODE_TYPES = (
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
    ast.IfExp,
    ast.NamedExpr,
)


@pytest.mark.parametrize("module", NEW_MODULES)
def test_module_follows_the_coding_rules(module):
    tree = ast.parse(inspect.getsource(module))

    for node in ast.walk(tree):
        assert not isinstance(node, FORBIDDEN_NODE_TYPES)
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name != "re"
        if isinstance(node, ast.ImportFrom):
            assert node.module != "re"


@pytest.mark.parametrize("module", NEW_MODULES)
def test_module_has_no_module_level_mutable_state(module):
    tree = ast.parse(inspect.getsource(module))

    for node in tree.body:
        if isinstance(node, ast.Assign):
            assert not isinstance(node.value, (ast.List, ast.Dict, ast.Set))
