"""Attack tests of the session proof of the invitation acceptance
(SEC-V1-04F-R03C, finding F-03), at the level of HTTP and of the service.

The database level of the same boundary is in
tests/test_session_proof_attacks.py (the roles, the raw session token, the
counters, the concurrency). This file drives the real application with the real
login roles: a signed-in browser accepts an invitation, and the tests attack
what the service and the endpoint do around the two definer calls: a missing
or foreign session, a swapped token, a body that tries to bring its own proof,
a failing database call and the secrets of the whole flow.

All data is synthetic. A test that fails here shows a real weakness: do not
weaken the test.
"""

import base64
import logging

import psycopg
import pytest

from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.security import account_activation
from carelog.security.tokens import decode_token
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from tests.document_support import accept_body
from tests.document_support import acknowledgements
from tests.api.auth_http_support import LOGOUT_PATH
from tests.api.auth_http_support import Account
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import error_signature
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import seed_account
from tests.api.test_activation_verifier_mfa_http_attacks import FailingRepository
from tests.api.test_activation_verifier_mfa_http_attacks import UnsafeTransportFactory
from tests.api.test_activation_verifier_mfa_http_attacks import assert_the_guard_refuses
from tests.api.test_lifecycle_api import ACCEPT_PATH
from tests.api.test_lifecycle_api import ACTIVATION_COMPLETE_PATH
from tests.api.test_lifecycle_api import INSPECT_PATH
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import AUTHENTICATION_REQUIRED
from tests.api.test_lifecycle_api import accept_by_service
from tests.api.test_lifecycle_api import acceptance_context
from tests.api.test_lifecycle_api import assert_failed
from tests.api.test_lifecycle_api import invite_by_owner
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.lifecycle_attack_support import CountingFactory
from tests.lifecycle_attack_support import database_hits
from tests.lifecycle_attack_support import log_hits
from tests.lifecycle_attack_support import response_hits
from tests.lifecycle_attack_support import token_canaries
from tests.test_activation_verifier_mfa_attacks import redeem_invited
from tests.test_activation_verifier_mfa_attacks import start_enrolled
from tests.test_mfa_flow import code_at
from tests.postgres_helpers import deactivate_user_row
from tests.security.test_rate_limiter_unit import make_source
from tests.test_session_proof_attacks import state_of

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, setting)


# HELPERS


def person(setting, label):
    # A person who can really sign in, a signed-in browser and an open
    # invitation of its address. Returns (account, browser, invitation token).
    env = setting.env
    account = seed_account(env, label + ".http.proof.sec27@example.com")
    browser = sign_in(env, account)
    invitation = invite_by_owner(setting, account.email)
    return (account, browser, invitation)


def session_secrets(session_text):
    # Every form in which the raw session token or its stored digest could show
    # up in a text. The labels name the forms, the values are never printed.
    raw = decode_token(session_text)
    digest = hash_token(session_text, purpose="session")
    digest_text = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    secrets = {}
    forms = token_canaries(session_text, raw)
    for label in forms:
        secrets["session " + label] = forms[label]
    digest_forms = token_canaries(digest_text, digest)
    for label in digest_forms:
        secrets["digest " + label] = digest_forms[label]
    return secrets


def membership_count(env, account):
    return env.count("organization_memberships", account.user_id)


def consumption_count(env, account):
    return env.count("invitation_consumptions", account.user_id)


class RaisingRepository:
    # Stands in for a definer call that fails with a driver error whose message
    # carries the parameters (what a careless driver or server would do)
    def __init__(self, texts):
        self.texts = texts
        self.calls = 0

    def __call__(self, *arguments):
        self.calls += 1
        raise psycopg.OperationalError("synthetic failure with " + " ".join(self.texts))


# 16. HTTP BEHAVIOUR


def test_a_signed_in_browser_accepts_and_the_replay_gives_the_same_answer_and_creates_nothing(
    setting,
):
    env = setting.env
    account, browser, invitation = person(setting, "firstreplay")

    first = browser.post(ACCEPT_PATH, accept_body(invitation))

    assert first.status_code == 200
    assert first.json() == {"organization_id": setting.org}
    assert membership_count(env, account) == 1
    assert consumption_count(env, account) == 1
    before = state_of(env)

    replayed = browser.post(ACCEPT_PATH, accept_body(invitation))

    assert replayed.status_code == 200
    assert replayed.json() == first.json()
    assert state_of(env) == before
    assert membership_count(env, account) == 1
    assert consumption_count(env, account) == 1


def test_a_replay_without_a_session_cookie_is_refused_as_unauthenticated(setting):
    env = setting.env
    account, browser, invitation = person(setting, "nocookie")
    assert browser.post(ACCEPT_PATH, accept_body(invitation)).status_code == 200
    before = state_of(env)

    response = Browser().post(ACCEPT_PATH, accept_body(invitation))
    dropped = browser.post(
        ACCEPT_PATH, accept_body(invitation), drop_cookies=(SESSION_COOKIE_NAME,)
    )

    for refused in (response, dropped):
        assert refused.status_code == 401
        assert refused.json() == AUTHENTICATION_REQUIRED
    assert state_of(env) == before


def test_a_replay_with_the_session_of_another_user_is_the_uniform_refusal_and_writes_nothing(
    setting,
):
    env = setting.env
    account, browser, invitation = person(setting, "replayvictim")
    other_account, other_browser, other_invitation = person(setting, "replaystranger")
    assert browser.post(ACCEPT_PATH, accept_body(invitation)).status_code == 200
    before = state_of(env)

    stranger = other_browser.post(ACCEPT_PATH, accept_body(invitation))
    unknown = other_browser.post(ACCEPT_PATH, accept_body(generate_token()))

    assert_failed(stranger)
    assert error_signature(stranger) == error_signature(unknown)
    assert state_of(env) == before
    assert membership_count(env, other_account) == 0


def test_an_open_invitation_cannot_be_accepted_with_the_session_of_another_user(setting):
    env = setting.env
    account, browser, invitation = person(setting, "openvictim")
    other_account, other_browser, other_invitation = person(setting, "openstranger")
    before = state_of(env)

    stranger = other_browser.post(ACCEPT_PATH, accept_body(invitation))

    assert_failed(stranger)
    assert state_of(env) == before
    assert membership_count(env, account) == 0
    assert membership_count(env, other_account) == 0


@pytest.mark.parametrize("field", ["session_token", "session_digest", "session_id"])
def test_the_body_cannot_supply_a_session_token_a_digest_or_an_id(setting, field):
    env = setting.env
    account, browser, invitation = person(setting, "extra" + field.replace("_", ""))
    session_text = browser.session_token
    stored = hash_token(session_text, purpose="session")
    values = {
        "session_token": session_text,
        "session_digest": stored.hex(),
        "session_id": 1,
    }
    body = accept_body(invitation)
    body[field] = values[field]
    before = state_of(env)

    response = browser.post(ACCEPT_PATH, body)

    # The schema forbids every field but the invitation token: nothing of the
    # body is ever a proof of the session
    assert response.status_code == 422
    assert state_of(env) == before
    assert membership_count(env, account) == 0
    assert response_hits(response, session_secrets(session_text)) == []


def test_a_replay_with_a_session_that_was_signed_out_is_refused(setting):
    env = setting.env
    account, browser, invitation = person(setting, "signedout")
    assert browser.post(ACCEPT_PATH, accept_body(invitation)).status_code == 200
    old_browser = browser.clone()
    assert old_browser.session_token is not None
    assert browser.post(LOGOUT_PATH).status_code in (200, 204)
    before = state_of(env)

    replayed = old_browser.post(ACCEPT_PATH, accept_body(invitation))

    assert replayed.status_code == 401
    assert replayed.json() == AUTHENTICATION_REQUIRED
    assert state_of(env) == before


def test_the_service_refuses_the_session_token_of_another_user_with_a_validated_context(setting):
    env = setting.env
    token_a = generate_token()
    token_b = generate_token()
    context_a = acceptance_context(env, "swapa.http.proof.sec27@example.com", token_a)
    acceptance_context(env, "swapb.http.proof.sec27@example.com", token_b)
    invitation_a = invite_by_owner(setting, "swapa.http.proof.sec27@example.com")
    factory = CountingFactory(env.connect_activation)
    env.reconfigure(activation_connect=factory)
    runtime = env.runtime
    before = state_of(env)

    swapped = runtime.lifecycle.accept_invitation(
        runtime, context_a, invitation_a, make_source(), token_b, acknowledgements()
    )

    # Refused by the binding of the raw token to the validated session, before
    # any connection was opened
    assert swapped is None
    assert factory.connections == 0
    assert state_of(env) == before

    genuine = runtime.lifecycle.accept_invitation(
        runtime, context_a, invitation_a, make_source(), token_a, acknowledgements()
    )

    assert genuine == setting.org
    assert factory.connections == 1


# R03C-2: THE SERVICE PATH WITH A VALID CONTEXT WHOSE SESSION ENDS IN THE DATABASE
#
# The context object stays valid in memory (it was made before). Only the
# database knows that the session ended, so a refusal here proves that the
# definer functions check the session themselves and that the replay is not
# answered from a table read.

SESSION_BREAKS = ("revoked", "expired", "stale_generation")
REPLAY_ONLY_BREAKS = ("user_deactivated", "membership_deactivated", "organization_deactivated")


def break_by_owner(setting, context, variant):
    env = setting.env
    if variant == "revoked":
        env.cursor.execute(
            "INSERT INTO session_revocations (session_id) VALUES (%s)", (context.session_id,)
        )
    if variant == "expired":
        env.cursor.execute(
            "UPDATE sessions SET created_at = created_at - interval '2 hours', "
            "expires_at = created_at - interval '1 hour' WHERE id = %s",
            (context.session_id,),
        )
    if variant == "stale_generation":
        env.cursor.execute(
            "INSERT INTO account_auth_state (user_id, auth_generation) VALUES (%s, 2)",
            (context.user_id,),
        )
    if variant == "user_deactivated":
        deactivate_user_row(env.cursor, context.user_id)
    if variant == "membership_deactivated":
        env.cursor.execute(
            "UPDATE organization_memberships SET is_active = FALSE WHERE user_id = %s",
            (context.user_id,),
        )
    if variant == "organization_deactivated":
        env.cursor.execute(
            "UPDATE organizations SET is_active = FALSE WHERE id = %s", (setting.org,)
        )


@pytest.mark.parametrize("variant", SESSION_BREAKS + REPLAY_ONLY_BREAKS)
def test_the_service_replay_with_a_valid_context_is_refused_when_the_database_ended_the_session(
    setting, variant
):
    env = setting.env
    email = "svcreplay" + variant.replace("_", "") + ".http.proof.sec27@example.com"
    session_token = generate_token()
    context = acceptance_context(env, email, session_token)
    invitation = invite_by_owner(setting, email)
    assert accept_by_service(env, context, invitation, session_token) == setting.org
    break_by_owner(setting, context, variant)
    before = state_of(env)

    replayed = accept_by_service(env, context, invitation, session_token)

    assert replayed is None
    assert state_of(env) == before
    assert env.count("invitation_consumptions", context.user_id) == 1


@pytest.mark.parametrize("variant", SESSION_BREAKS)
def test_the_service_acceptance_with_a_valid_context_is_refused_when_the_session_ended(
    setting, variant
):
    env = setting.env
    email = "svcopen" + variant.replace("_", "") + ".http.proof.sec27@example.com"
    session_token = generate_token()
    context = acceptance_context(env, email, session_token)
    invitation = invite_by_owner(setting, email)
    break_by_owner(setting, context, variant)
    before = state_of(env)

    accepted = accept_by_service(env, context, invitation, session_token)

    assert accepted is None
    assert state_of(env) == before
    assert env.count("invitation_consumptions", context.user_id) == 0
    assert env.count("organization_memberships", context.user_id) == 0


# 15. SECRETS DO NOT LEAK


def test_no_session_secret_appears_in_logs_responses_or_object_texts(setting, caplog):
    env = setting.env
    caplog.set_level(logging.DEBUG)
    account, browser, invitation = person(setting, "secretsflow")
    session_text = browser.session_token
    secrets = session_secrets(session_text)
    # The raw token forms only: the digest is legitimately stored in
    # sessions.token_digest, so the database scan uses the raw forms alone
    raw_secrets = {}
    raw_forms = token_canaries(session_text, decode_token(session_text))
    for label in raw_forms:
        raw_secrets["session " + label] = raw_forms[label]

    first = browser.post(ACCEPT_PATH, accept_body(invitation))
    after_first = database_hits(env.cursor, raw_secrets)
    replayed = browser.post(ACCEPT_PATH, accept_body(invitation))
    after_replay = database_hits(env.cursor, raw_secrets)
    refused = browser.post(ACCEPT_PATH, accept_body(generate_token()))
    after_refused = database_hits(env.cursor, raw_secrets)

    assert first.status_code == 200
    assert replayed.status_code == 200
    assert refused.status_code == 401
    assert after_first == []
    assert after_replay == []
    assert after_refused == []
    assert log_hits(caplog, secrets) == []
    for response in (first, replayed, refused):
        assert response_hits(response, secrets) == []

    # The texts of the objects of the service: the context and the outcome
    token = generate_token()
    context = acceptance_context(env, "secretsobject.http.proof.sec27@example.com", token)
    object_invitation = invite_by_owner(setting, "secretsobject.http.proof.sec27@example.com")
    object_secrets = session_secrets(token)
    runtime = env.runtime
    outcome = account_activation.accept_invitation(
        context,
        object_invitation,
        make_source(),
        runtime.lifecycle_token_limiter,
        runtime.activation_connect,
        runtime.session_policy,
        clock=runtime.clock,
        session_token=token,
        acknowledgements=acknowledgements(),
    )
    assert outcome.reason == account_activation.REASON_ACCEPTED
    for text in (repr(context), str(context), repr(outcome), str(outcome)):
        for label in object_secrets:
            assert object_secrets[label] not in text
    assert log_hits(caplog, object_secrets) == []


@pytest.mark.parametrize("path", ["first", "replay"])
def test_a_failing_definer_call_is_a_generic_503_without_any_token_material(
    setting, monkeypatch, caplog, path
):
    env = setting.env
    caplog.set_level(logging.DEBUG)
    account, browser, invitation = person(setting, "failing" + path)
    session_text = browser.session_token
    secrets = session_secrets(session_text)
    digest = hash_token(session_text, purpose="session")
    texts = [session_text, decode_token(session_text).hex(), digest.hex(), invitation]
    failing = RaisingRepository(texts)
    if path == "first":
        monkeypatch.setattr(account_activation, "call_accept_verified_invitation", failing)
    else:
        assert browser.post(ACCEPT_PATH, accept_body(invitation)).status_code == 200
        monkeypatch.setattr(account_activation, "call_read_verified_acceptance", failing)
    before = state_of(env)

    response = browser.post(ACCEPT_PATH, accept_body(invitation))

    assert_generic_unavailable(response, secrets=texts)
    assert failing.calls >= 1
    assert response_hits(response, secrets) == []
    assert log_hits(caplog, secrets) == []
    assert log_hits(caplog, {"invitation token": invitation}) == []
    assert state_of(env) == before


# THE TRANSPORT GUARD RUNS BEFORE THE RAW TOKEN IS BOUND


def test_the_guard_refuses_an_unsafe_connection_before_the_first_acceptance_binds_the_token(
    setting, monkeypatch, caplog
):
    env = setting.env
    account, browser, invitation = person(setting, "guardfirst")
    session_text = browser.session_token
    secrets = session_secrets(session_text)
    caplog.set_level(logging.DEBUG)
    assert_the_guard_refuses(env.connect_activation)
    accept_call = FailingRepository("call_accept_verified_invitation")
    read_call = FailingRepository("call_read_verified_acceptance")
    monkeypatch.setattr(account_activation, "call_accept_verified_invitation", accept_call)
    monkeypatch.setattr(account_activation, "call_read_verified_acceptance", read_call)
    factory = UnsafeTransportFactory(env.connect_activation)
    env.reconfigure(activation_connect=factory)
    before = state_of(env)

    response = browser.post(ACCEPT_PATH, accept_body(invitation))

    assert_generic_unavailable(response, secrets=(session_text, invitation))
    assert accept_call.calls == 0
    assert read_call.calls == 0
    assert factory.connections == 1
    assert state_of(env) == before
    assert log_hits(caplog, secrets) == []


def test_the_guard_refuses_an_unsafe_connection_before_the_replay_binds_the_token(
    setting, monkeypatch, caplog
):
    env = setting.env
    account, browser, invitation = person(setting, "guardreplay")
    session_text = browser.session_token
    secrets = session_secrets(session_text)
    assert browser.post(ACCEPT_PATH, accept_body(invitation)).status_code == 200
    caplog.set_level(logging.DEBUG)
    assert_the_guard_refuses(env.connect_activation)
    accept_call = FailingRepository("call_accept_verified_invitation")
    read_call = FailingRepository("call_read_verified_acceptance")
    monkeypatch.setattr(account_activation, "call_accept_verified_invitation", accept_call)
    monkeypatch.setattr(account_activation, "call_read_verified_acceptance", read_call)
    factory = UnsafeTransportFactory(env.connect_activation)
    env.reconfigure(activation_connect=factory)
    before = state_of(env)

    response = browser.post(ACCEPT_PATH, accept_body(invitation))

    assert_generic_unavailable(response, secrets=(session_text, invitation))
    assert accept_call.calls == 0
    assert read_call.calls == 0
    assert factory.connections == 1
    assert state_of(env) == before
    assert log_hits(caplog, secrets) == []


# 17. R03D: THE WHOLE CHAIN WITH AN ACTIVATION LOGIN THAT HAS NO TABLE PRIVILEGE


def test_the_whole_activation_chain_runs_while_the_activation_login_has_no_table_privilege(
    setting,
):
    # New-account flow: inspect (bounded summary on the activation login),
    # redeem, enroll, complete and sign in. Existing-account flow: inspect,
    # accept and replay. Every pre-read of this chain goes through the two
    # bounded read functions, so the chain works although the activation
    # login of this very database holds no privilege on any table.
    env = setting.env
    email = "chain.zero.sec27@example.com"
    act = start_enrolled(setting, email)
    # start_enrolled redeems; the inspection of a second new address comes first
    other = invite_by_owner(setting, "chain.inspect.sec27@example.com")
    inspected = Browser().post(INSPECT_PATH, {"invitation_token": other})
    assert inspected.status_code == 200
    assert inspected.json()["flow"] == "new_account"

    done = act.browser.post(
        ACTIVATION_COMPLETE_PATH,
        {"authenticator_id": act.authenticator_id, "code": code_at(act.seed, env.clock)},
    )
    assert done.status_code == 200
    newcomer = sign_in(env, Account(act.user_id, act.email, NEW_PASSWORD, act.seed))
    assert newcomer.session_token is not None

    # Existing-account flow: inspect, accept, replay
    account, browser, invitation = person(setting, "chainzero")
    seen = Browser().post(INSPECT_PATH, {"invitation_token": invitation})
    assert seen.status_code == 200
    assert seen.json()["flow"] == "existing_account"
    first = browser.post(ACCEPT_PATH, accept_body(invitation))
    assert first.status_code == 200
    assert first.json() == {"organization_id": setting.org}
    replayed = browser.post(ACCEPT_PATH, accept_body(invitation))
    assert replayed.status_code == 200
    assert replayed.json() == first.json()

    # The metadata of this very database: no table, view or sequence privilege
    # of any kind for the activation login
    env.cursor.execute(
        "SELECT c.relname FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm') ORDER BY c.relname"
    )
    relations = []
    for row in env.cursor.fetchall():
        relations.append(row[0])
    assert len(relations) > 0
    for relation in relations:
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
            env.cursor.execute(
                "SELECT has_table_privilege(%s, %s::regclass, %s)",
                (env.activation_role, "public." + relation, privilege),
            )
            assert env.cursor.fetchone() == (False,), relation + " " + privilege
        for privilege in ("SELECT", "INSERT", "UPDATE", "REFERENCES"):
            env.cursor.execute(
                "SELECT has_any_column_privilege(%s, %s::regclass, %s)",
                (env.activation_role, "public." + relation, privilege),
            )
            assert env.cursor.fetchone() == (False,), relation + " column " + privilege

    # The sequences of the public schema: no USAGE, SELECT or UPDATE either
    env.cursor.execute(
        "SELECT sequencename FROM pg_sequences WHERE schemaname = 'public' ORDER BY sequencename"
    )
    sequences = []
    for row in env.cursor.fetchall():
        sequences.append(row[0])
    assert len(sequences) > 0
    for sequence in sequences:
        for privilege in ("USAGE", "SELECT", "UPDATE"):
            env.cursor.execute(
                "SELECT has_sequence_privilege(%s, %s::regclass, %s)",
                (env.activation_role, "public." + sequence, privilege),
            )
            assert env.cursor.fetchone() == (False,), sequence + " " + privilege
