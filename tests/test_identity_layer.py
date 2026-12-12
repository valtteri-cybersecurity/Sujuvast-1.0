"""Provider independent identity layer (SEC-21 / SR-21, SEC-V1-01).

The external adapter runs with the real "identity" runtime role on a
disposable PostgreSQL database. Seeding uses the owner connection. All
issuers, subjects and accounts are synthetic.
"""

import pickle
from datetime import timedelta

import psycopg
import pytest

from carelog.database.repositories.insert_external_identity import (
    insert_external_identity,
)
from carelog.security import identity
from carelog.security.password_authentication import PasswordAuthenticationResult
from carelog.security.session_policy import to_database_time
from carelog.security.session_service import SessionUnavailableError
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_postgres_permissions import app_database
from tests.test_postgres_permissions import app_users
from tests.test_session_service import EMAIL
from tests.test_session_service import WIDE_POLICY
from tests.test_session_service import clock
from tests.test_session_service import env
from tests.test_session_service import result_for
from tests.test_session_service import seed_user
from tests.test_session_service import seed_user_with_credential

ISSUER = "https://login.example.test"
OTHER_ISSUER = "https://accounts.example.test"
SUBJECT = "subject-0001"
OTHER_EMAIL = "identity.other.test@example.com"


def make_assertion(clock, issuer=ISSUER, subject=SUBJECT, verified_at=None):
    # Only a test makes this: no production code has the private key.
    if verified_at is None:
        verified_at = clock.now
    return identity.VerifiedExternalAssertion(
        identity._ASSERTION_KEY, issuer, subject, verified_at
    )


def link(cursor, clock, user_id, issuer=ISSUER, subject=SUBJECT):
    return insert_external_identity(
        cursor, user_id, issuer, subject, to_database_time(clock.now)
    )


@pytest.fixture
def adapter(env, runtime_roles, clock):
    owner, create_role = runtime_roles
    role, connect_identity = create_role("identity")
    return identity.ExternalIdentityAdapter(connect_identity, WIDE_POLICY, clock)


# 1. LOCAL PASSWORD


def test_local_password_result_resolves_to_the_internal_user(env):
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    result = result_for(env.cursor, user_id)

    outcome = identity.LocalPasswordIdentityAdapter().resolve(result)

    assert outcome.resolved
    assert outcome.external_code == identity.EXTERNAL_RESOLVED
    assert outcome.identity.user_id == user_id
    assert outcome.identity.method == identity.METHOD_PASSWORD
    assert outcome.identity.binding_id == result.credential_id
    assert outcome.identity.binding_version == result.credential_version


@pytest.mark.parametrize(
    "proof",
    [None, True, 1, "user@example.com", {"user_id": 1}, object()],
)
def test_local_adapter_refuses_anything_but_a_password_result(proof):
    outcome = identity.LocalPasswordIdentityAdapter().resolve(proof)

    assert outcome.reason == identity.REASON_UNVERIFIED
    assert outcome.identity is None
    assert outcome.external_code == identity.EXTERNAL_NOT_RESOLVED


def test_local_adapter_refuses_a_result_of_another_user():
    result = PasswordAuthenticationResult(
        user_id=7,
        auth_generation=1,
        credential_id=3,
        credential_version=1,
        password_verified=True,
        mfa_required=True,
        rehash_required=False,
    )

    outcome = identity.LocalPasswordIdentityAdapter().resolve(result, expected_user_id=8)

    assert outcome.reason == identity.REASON_CONFLICT
    assert outcome.identity is None


# 2. EXTERNAL IDENTITY: EXACT ISSUER AND SUBJECT


def test_linked_external_identity_resolves_to_its_user(env, clock, adapter):
    user_id = seed_user(env.cursor, EMAIL)
    binding_id = link(env.cursor, clock, user_id)

    outcome = adapter.resolve(make_assertion(clock))

    assert outcome.resolved
    assert outcome.identity.user_id == user_id
    assert outcome.identity.method == identity.METHOD_EXTERNAL
    assert outcome.identity.binding_id == binding_id
    assert outcome.identity.binding_version == 1


def test_unknown_external_identity_is_refused(env, clock, adapter):
    user_id = seed_user(env.cursor, EMAIL)
    link(env.cursor, clock, user_id)

    assert adapter.resolve(make_assertion(clock, subject="other")).reason == identity.REASON_UNKNOWN
    assert (
        adapter.resolve(make_assertion(clock, issuer=OTHER_ISSUER)).reason
        == identity.REASON_UNKNOWN
    )


def test_disabled_external_identity_is_refused(env, clock, adapter):
    user_id = seed_user(env.cursor, EMAIL)
    binding_id = link(env.cursor, clock, user_id)
    env.cursor.execute(
        "UPDATE external_identities SET state = 'disabled' WHERE id = %s", (binding_id,)
    )

    assert adapter.resolve(make_assertion(clock)).reason == identity.REASON_DISABLED


def test_external_identity_of_an_inactive_account_is_refused(env, clock, adapter):
    user_id = seed_user(env.cursor, EMAIL)
    link(env.cursor, clock, user_id)
    env.cursor.execute("UPDATE users SET is_active = false, lifecycle_state = 'deactivated' WHERE id = %s", (user_id,))

    assert adapter.resolve(make_assertion(clock)).reason == identity.REASON_INACTIVE_ACCOUNT


def test_two_linked_identities_at_one_issuer_are_a_conflict(env, clock, adapter):
    user_id = seed_user(env.cursor, EMAIL)
    link(env.cursor, clock, user_id)
    link(env.cursor, clock, user_id, subject="subject-0002")

    assert adapter.resolve(make_assertion(clock)).reason == identity.REASON_CONFLICT


def test_identity_of_another_user_than_expected_is_a_conflict(env, clock, adapter):
    user_id = seed_user(env.cursor, EMAIL)
    other_id = seed_user(env.cursor, OTHER_EMAIL)
    link(env.cursor, clock, user_id)

    outcome = adapter.resolve(make_assertion(clock), expected_user_id=other_id)

    assert outcome.reason == identity.REASON_CONFLICT
    assert adapter.resolve(make_assertion(clock), expected_user_id=user_id).resolved


def test_binding_verified_in_the_future_is_refused(env, clock, adapter):
    user_id = seed_user(env.cursor, EMAIL)
    insert_external_identity(
        env.cursor, user_id, ISSUER, SUBJECT, to_database_time(clock.now + timedelta(hours=1))
    )

    assert adapter.resolve(make_assertion(clock)).reason == identity.REASON_UNVERIFIED


def test_assertion_verified_in_the_future_is_refused(env, clock, adapter):
    user_id = seed_user(env.cursor, EMAIL)
    link(env.cursor, clock, user_id)

    assertion = make_assertion(clock, verified_at=clock.now + timedelta(minutes=1))

    assert adapter.resolve(assertion).reason == identity.REASON_UNVERIFIED


def test_email_is_never_an_identifier(env, clock, adapter):
    # A subject or an issuer that looks like the email address of an account
    # does not find that account: there is no email lookup and no merge.
    user_id = seed_user(env.cursor, EMAIL)
    link(env.cursor, clock, user_id)

    outcome = adapter.resolve(make_assertion(clock, subject=EMAIL))

    assert outcome.reason == identity.REASON_UNKNOWN
    env.cursor.execute("SELECT COUNT(*) FROM external_identities")
    assert env.cursor.fetchone()[0] == 1


@pytest.mark.parametrize(
    "proof",
    [
        None,
        {"issuer": ISSUER, "subject": SUBJECT},
        (ISSUER, SUBJECT),
        ISSUER + "#" + SUBJECT,
        "eyJhbGciOiJub25lIn0.e30.",
    ],
)
def test_unverified_external_claims_are_refused_without_database_work(env, clock, proof):
    calls = []

    def connect():
        calls.append(True)
        raise AssertionError("no database work for an unverified claim")

    adapter = identity.ExternalIdentityAdapter(connect, WIDE_POLICY, clock)

    assert adapter.resolve(proof).reason == identity.REASON_UNVERIFIED
    assert calls == []


def test_database_failure_fails_closed(clock):
    adapter = identity.ExternalIdentityAdapter(broken_connect, WIDE_POLICY, clock)

    with pytest.raises(SessionUnavailableError):
        adapter.resolve(make_assertion(clock))


def broken_connect():
    raise psycopg.OperationalError("synthetic connection failure")


# 3. THE VALUES CANNOT BE FORGED OR CHANGED


@pytest.mark.parametrize(
    "issuer",
    [
        "http://login.example.test",
        "https://LOGIN.example.test",
        "https://login.example.test/",
        "https://login.example.test?x=1",
        "https://user@login.example.test",
        "https://login..example.test",
        "https://",
        "https://login.example.test:",
        "https://login.example.test//path",
        " https://login.example.test",
        "https://" + "a" * 250,
    ],
)
def test_non_canonical_issuer_is_refused(clock, issuer):
    with pytest.raises(ValueError):
        make_assertion(clock, issuer=issuer)


@pytest.mark.parametrize("subject", ["", " ", "a b", "ä", "x" * 256, None, 5])
def test_invalid_subject_is_refused(clock, subject):
    with pytest.raises(ValueError):
        make_assertion(clock, subject=subject)


def test_assertion_and_identity_need_the_private_key(clock):
    with pytest.raises(ValueError):
        identity.VerifiedExternalAssertion(object(), ISSUER, SUBJECT, clock.now)
    with pytest.raises(ValueError):
        identity.ResolvedIdentity(object(), 1, identity.METHOD_PASSWORD, 1, 1)


def test_resolved_identity_cannot_be_changed_copied_or_shown(env):
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    resolved = identity.LocalPasswordIdentityAdapter().resolve(
        result_for(env.cursor, user_id)
    ).identity

    with pytest.raises(AttributeError):
        resolved.user_id = 999
    with pytest.raises(AttributeError):
        resolved._user_id = 999
    with pytest.raises(AttributeError):
        del resolved._user_id
    with pytest.raises(TypeError):
        pickle.dumps(resolved)
    assert str(user_id) not in repr(resolved)
    assert resolved.user_id == user_id


def test_outcome_cannot_claim_success_without_an_identity():
    with pytest.raises(ValueError):
        identity.IdentityResolutionOutcome(identity.REASON_RESOLVED, None)
    with pytest.raises(ValueError):
        identity.IdentityResolutionOutcome(identity.REASON_UNKNOWN, object())
    with pytest.raises(ValueError):
        identity.IdentityResolutionOutcome("anything", None)


@pytest.mark.parametrize("expected", [0, -1, "1", True, 1.0])
def test_invalid_expected_user_is_a_programming_error(expected):
    with pytest.raises(ValueError):
        identity.LocalPasswordIdentityAdapter().resolve(None, expected_user_id=expected)


def test_both_adapters_follow_the_same_contract(env, runtime_roles, clock):
    owner, create_role = runtime_roles
    role, connect_identity = create_role("identity")
    adapters = (
        identity.LocalPasswordIdentityAdapter(),
        identity.ExternalIdentityAdapter(connect_identity, WIDE_POLICY, clock),
    )

    for adapter_value in adapters:
        assert callable(adapter_value.resolve)
        outcome = adapter_value.resolve(None)
        assert type(outcome) is identity.IdentityResolutionOutcome
        assert outcome.identity is None
