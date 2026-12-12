"""SecurityContext on real PostgreSQL (SEC-V1-01).

A context is made only from a session that validate_session accepted. The
tests issue real sessions with the "auth" runtime role and try to make a
context from invalid, revoked, expired and stale sessions and by forgery.
"""

import copy
import inspect
import pickle
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import psycopg
import pytest

from carelog.security import security_context
from carelog.security import session_service as service
from carelog.security.session_policy import ASSURANCE_AAL2
from carelog.security.session_policy import ASSURANCE_AAL3
from carelog.security.tokens import decode_token
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_postgres_permissions import app_database
from tests.test_postgres_permissions import app_users
from tests.test_session_service import EMAIL
from tests.test_session_service import WIDE_POLICY
from tests.test_session_service import apply_change
from tests.test_session_service import clock
from tests.test_session_service import env
from tests.test_session_service import issue_token
from tests.test_session_service import result_for
from tests.test_session_service import seed_user_with_credential
from tests.test_session_service import session_id_for
from tests.test_session_service import digest_of

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)


def establish(env, token, clock, required=ASSURANCE_AAL2):
    return security_context.establish_security_context(
        token, env.connect_as_auth, WIDE_POLICY, clock, required
    )


def valid_values():
    return {
        "user_id": 1,
        "session_id": 2,
        "auth_generation": 1,
        "assurance_level": ASSURANCE_AAL2,
        "authenticated_at": NOW,
        "expires_at": NOW + timedelta(hours=1),
        "session_digest": bytes(range(32)),
    }


def build(key, values):
    return security_context.SecurityContext(
        key,
        values["user_id"],
        values["session_id"],
        values["auth_generation"],
        values["assurance_level"],
        values["authenticated_at"],
        values["expires_at"],
        values["session_digest"],
    )


# 1. ONLY FROM AN ACCEPTED SESSION


def test_valid_session_gives_a_context_of_its_own_user(env, clock):
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    token = issue_token(env, result_for(env.cursor, user_id), clock, WIDE_POLICY)

    outcome = establish(env, token, clock)

    assert outcome.authenticated
    assert outcome.external_code == security_context.EXTERNAL_AUTHENTICATED
    context = outcome.context
    assert context.user_id == user_id
    assert context.session_id == session_id_for(env.cursor, digest_of(token))
    assert context.auth_generation == 1
    assert context.assurance_level == ASSURANCE_AAL2
    # authenticated_at is the database time of the session row (UTC)
    env.cursor.execute(
        "SELECT created_at FROM sessions WHERE token_digest = %s", (digest_of(token),)
    )
    created_at = env.cursor.fetchone()[0]
    assert context.authenticated_at == created_at.replace(tzinfo=timezone.utc)
    assert context.expires_at > context.authenticated_at
    assert context.expires_at > clock.now


@pytest.mark.parametrize("token", [None, "", 12345, b"token"])
def test_malformed_token_gives_no_context(env, clock, token):
    outcome = establish(env, token, clock)

    assert outcome.context is None
    assert outcome.reason == service.REASON_INVALID_TOKEN
    assert outcome.external_code == security_context.EXTERNAL_NOT_AUTHENTICATED


def test_unknown_token_gives_no_context(env, clock):
    outcome = establish(env, generate_token(), clock)

    assert outcome.context is None
    assert outcome.reason == service.REASON_NOT_FOUND


def test_revoked_session_gives_no_context(env, clock):
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    token = issue_token(env, result_for(env.cursor, user_id), clock, WIDE_POLICY)
    assert service.revoke_session(token, env.connect_as_auth, WIDE_POLICY) is True

    outcome = establish(env, token, clock)

    assert outcome.context is None
    assert outcome.reason == service.REASON_REVOKED


def test_expired_session_gives_no_context(env, clock):
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    token = issue_token(env, result_for(env.cursor, user_id), clock, WIDE_POLICY)
    clock.advance(WIDE_POLICY.absolute_lifetime + timedelta(seconds=1))

    outcome = establish(env, token, clock)

    assert outcome.context is None
    assert outcome.reason == service.REASON_EXPIRED


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("generation", service.REASON_STALE_GENERATION),
        ("deactivated", service.REASON_INACTIVE_ACCOUNT),
    ],
)
def test_changed_account_state_gives_no_context(env, clock, change, reason):
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    token = issue_token(env, result_for(env.cursor, user_id), clock, WIDE_POLICY)
    apply_change(env, user_id, change)

    outcome = establish(env, token, clock)

    assert outcome.context is None
    assert outcome.reason == reason


def test_too_low_assurance_gives_no_context(env, clock):
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    token = issue_token(env, result_for(env.cursor, user_id), clock, WIDE_POLICY)

    outcome = establish(env, token, clock, required=ASSURANCE_AAL3)

    assert outcome.context is None
    assert outcome.reason == service.REASON_ASSURANCE_TOO_LOW


def test_a_context_is_not_fresh_after_a_later_revocation(env, clock):
    # A context describes one moment. After a revocation the old object still
    # exists, but no new context is made: a protected write must check again.
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    token = issue_token(env, result_for(env.cursor, user_id), clock, WIDE_POLICY)
    first = establish(env, token, clock)
    assert first.authenticated

    assert service.revoke_all_sessions(user_id, env.connect_as_state, WIDE_POLICY) == 1

    assert establish(env, token, clock).context is None


def test_database_failure_gives_no_context(clock):
    def broken_connect():
        raise psycopg.OperationalError("synthetic connection failure")

    with pytest.raises(service.SessionUnavailableError):
        security_context.establish_security_context(
            generate_token(), broken_connect, WIDE_POLICY, clock
        )


def test_client_cannot_supply_identity_or_state():
    # The only request value is the token; the user, role, organization and
    # security state are never parameters.
    parameters = inspect.signature(security_context.establish_security_context).parameters

    assert list(parameters) == [
        "token",
        "auth_connect",
        "policy",
        "clock",
        "required_assurance",
    ]


# 2. FORGERY AND CHANGES ARE REFUSED


@pytest.mark.parametrize("key", [None, object(), "key", security_context])
def test_context_cannot_be_built_without_the_private_key(key):
    with pytest.raises(ValueError):
        build(key, valid_values())


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("user_id", 0),
        ("user_id", "1"),
        ("user_id", True),
        ("session_id", None),
        ("auth_generation", -1),
        ("assurance_level", "admin"),
        ("authenticated_at", datetime(2030, 1, 1)),
        ("expires_at", NOW),
        ("session_digest", bytes(31)),
        ("session_digest", "00" * 32),
        # The same moment in another zone than UTC is refused
        ("expires_at", (NOW + timedelta(hours=1)).astimezone(timezone(timedelta(hours=2)))),
    ],
)
def test_context_refuses_invalid_values_even_with_the_key(name, value):
    values = valid_values()
    values[name] = value

    with pytest.raises(ValueError):
        build(security_context._CONTEXT_KEY, values)


def test_context_cannot_be_changed_copied_pickled_or_shown():
    context = build(security_context._CONTEXT_KEY, valid_values())

    with pytest.raises(AttributeError):
        context.user_id = 99
    with pytest.raises(AttributeError):
        context._user_id = 99
    with pytest.raises(AttributeError):
        context.role = "admin"
    with pytest.raises(AttributeError):
        del context._session_id
    with pytest.raises(TypeError):
        pickle.dumps(context)
    with pytest.raises(TypeError):
        copy.copy(context)
    assert repr(context) == "SecurityContext(<hidden>)"
    assert context.user_id == 1


def test_outcome_cannot_claim_a_forged_context():
    class FakeContext:
        user_id = 1

    with pytest.raises(ValueError):
        security_context.SecurityContextOutcome(service.REASON_VALID, FakeContext())
    with pytest.raises(ValueError):
        security_context.SecurityContextOutcome(service.REASON_VALID, None)
    with pytest.raises(ValueError):
        security_context.SecurityContextOutcome(
            service.REASON_REVOKED, build(security_context._CONTEXT_KEY, valid_values())
        )
    with pytest.raises(ValueError):
        security_context.SecurityContextOutcome("valid_by_client", None)


def test_context_holds_no_token_secret_or_personal_data(env, clock):
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    token = issue_token(env, result_for(env.cursor, user_id), clock, WIDE_POLICY)
    context = establish(env, token, clock).context

    assert set(security_context.SecurityContext.__slots__) == {
        "_user_id",
        "_session_id",
        "_auth_generation",
        "_assurance_level",
        "_authenticated_at",
        "_expires_at",
        # The purpose-bound SHA-256 digest of the session token, kept only as a
        # binding value (SEC-V1-04F-R03C): never the raw token
        "_session_digest",
    }
    for name in security_context.SecurityContext.__slots__:
        value = getattr(context, name)
        assert value != token
        assert value != EMAIL
        if name == "_session_digest":
            assert type(value) is bytes
            assert len(value) == 32
            assert value == hash_token(token, purpose="session")
            assert value != token.encode("ascii")
            assert value != decode_token(token)
    assert token not in repr(context)
    assert not hasattr(context, "__dict__")
