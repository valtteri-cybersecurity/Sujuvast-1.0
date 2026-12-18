"""Independent attack tests of the activation verifier MFA boundary
(SEC-V1-04F-R03B), at the level of HTTP and of the service.

The database level of the same boundary is in
tests/test_activation_verifier_mfa_attacks.py (the roles, the binding, the
window, the candidate validator, the locks). This file drives the real
application over HTTP with the real login roles, and attacks what the service
does around the verifier calls: an unknown result of a commit, a version that
changes between the read and the completion, a connection that the token
transport guard refuses, a missing or wrong wiring, and the secrets of the
whole flow.

All data is synthetic. A test that fails here shows a real weakness: do not
weaken the test.
"""

import base64
import logging
from datetime import timedelta

import psycopg
import pytest

from carelog.api.session_transport import ACTIVATION_COOKIE_NAME
from carelog.security import account_activation
from carelog.security.lifecycle_support import LifecycleUnavailableError
from carelog.security.lifecycle_support import decode_lifecycle_token
from carelog.security.token_transport import require_safe_token_transport
from carelog.security.tokens import generate_token
from tests.api.auth_http_support import Account
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import assert_outcome_unknown
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.test_lifecycle_api import ACTIVATION_COMPLETE_PATH
from tests.api.test_lifecycle_api import ACTIVATION_START_PATH
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import RECOVERY_CODE_COUNT
from tests.api.test_lifecycle_api import REDEEM_PATH
from tests.api.test_lifecycle_api import assert_failed
from tests.api.test_lifecycle_api import invite_by_owner
from tests.api.test_lifecycle_api import redeem_body
from tests.api.test_lifecycle_api import seed_of
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.api.test_lifecycle_api import wrong_code_for
from tests.lifecycle_attack_support import CommitThenFailFactory
from tests.lifecycle_attack_support import CommitThenFailOnNthFactory
from tests.lifecycle_attack_support import CountingFactory
from tests.lifecycle_attack_support import database_hits
from tests.lifecycle_attack_support import log_hits
from tests.lifecycle_attack_support import response_hits
from tests.lifecycle_attack_support import token_canaries
from tests.security.test_rate_limiter_unit import make_source
from tests.test_activation_verifier_mfa_attacks import binding_count
from tests.test_activation_verifier_mfa_attacks import completion_count
from tests.test_activation_verifier_mfa_attacks import plant_pending
from tests.test_activation_verifier_mfa_attacks import redeem_invited
from tests.test_activation_verifier_mfa_attacks import scalar
from tests.test_activation_verifier_mfa_attacks import start_enrolled
from tests.test_activation_verifier_mfa_attacks import step_count
from tests.test_activation_verifier_mfa_attacks import state_of
from tests.test_mfa_flow import SCOPE_ID
from tests.test_mfa_flow import code_at

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, setting)

# A session setting that the user of the connection may change for itself and
# that the transport guard refuses (the log would then hold bind parameters)
UNSAFE_SETTING = "SET log_parameter_max_length_on_error = 64"


# HELPERS


def complete_body(env, act, code=None):
    if code is None:
        code = code_at(act.seed, env.clock)
    return {"authenticator_id": act.authenticator_id, "code": code}


def user_state(env, user_id):
    return scalar(env, "SELECT lifecycle_state FROM users WHERE id = %s", (user_id,))


def assert_pending_without_traces(env, act):
    # The account stayed pending and nothing of an activation exists
    assert user_state(env, act.user_id) == "pending"
    assert completion_count(env, act.activation_id) == 0
    assert env.count("mfa_authenticator_activations", act.user_id) == 0
    assert env.count("mfa_recovery_sets", act.user_id) == 0
    assert env.count("mfa_recovery_codes", act.user_id) == 0
    if act.authenticator_id is not None:
        assert step_count(env, act.authenticator_id) == 0


def contains_number(text, number):
    # A number as a whole (a code is six digits: it must not be found inside
    # a longer run of digits, such as an identifier or a time)
    start = 0
    while True:
        found = text.find(number, start)
        if found < 0:
            return False
        end = found + len(number)
        before_ok = found == 0 or not text[found - 1].isdigit()
        after_ok = end >= len(text) or not text[end].isdigit()
        if before_ok and after_ok:
            return True
        start = found + 1


def captured_texts(caplog):
    texts = [caplog.text]
    for record in caplog.records:
        texts.append(record.getMessage())
        texts.append(str(record.args))
    return texts


def numbers_in_texts(texts, numbers):
    found = []
    for label in numbers:
        for text in texts:
            if contains_number(text, numbers[label]):
                found.append(label)
                break
    return found


class UnsafeTransportFactory:
    # A verifier connection factory whose connections took a setting that the
    # token transport guard refuses. unsafe_connection is the number of the one
    # connection that is unsafe (1 is the first); 0 makes every connection so.
    def __init__(self, connect, unsafe_connection=0):
        self.connect = connect
        self.unsafe_connection = unsafe_connection
        self.connections = 0

    def __call__(self):
        self.connections += 1
        connection = self.connect()
        if self.unsafe_connection == 0 or self.connections == self.unsafe_connection:
            connection.autocommit = True
            connection.execute(UNSAFE_SETTING)
            connection.autocommit = False
        return connection


def assert_the_guard_refuses(connect):
    # The precondition of the tests below: the guard really refuses such a
    # connection, and a normal one passes it
    connection = UnsafeTransportFactory(connect)()
    try:
        with connection.cursor() as cursor:
            with pytest.raises(LifecycleUnavailableError):
                require_safe_token_transport(cursor)
    finally:
        connection.close()
    normal = connect()
    try:
        with normal.cursor() as cursor:
            require_safe_token_transport(cursor)
    finally:
        normal.close()


class FailingRepository:
    # Stands in for a repository function that sends a raw token: reaching it
    # means that the token was bound before the guard
    def __init__(self, name):
        self.name = name
        self.calls = 0

    def __call__(self, *arguments):
        self.calls += 1
        raise AssertionError(self.name + " was reached")


class ForbiddenProvider:
    # A key provider that must never be used
    def __getattr__(self, name):
        raise AssertionError("the key provider was used")


class BumpVersionOnSecondConnection:
    # A verifier connection factory that models the other writer: before the
    # third connection (R03D: 1 the process read, 2 the authenticator read, 3
    # the completion) it raises the version of the authenticator as the owner,
    # and keeps a snapshot of that state.
    def __init__(self, connect, env, authenticator_id):
        self.connect = connect
        self.env = env
        self.authenticator_id = authenticator_id
        self.connections = 0
        self.snapshot = None

    def __call__(self):
        self.connections += 1
        if self.connections == 3:
            self.env.cursor.execute(
                "UPDATE mfa_authenticators SET version = version + 1 WHERE id = %s",
                (self.authenticator_id,),
            )
            self.snapshot = state_of(self.env)
        return self.connect()


class RolledBackCommitConnection:
    # Delegates to a real connection. commit() rolls back instead, and then
    # raises a driver error: the transaction certainly did not happen, but the
    # caller sees only a failed commit.
    def __init__(self, connection, factory):
        self._connection = connection
        self._factory = factory

    def commit(self):
        self._connection.rollback()
        self._factory.commits += 1
        raise psycopg.OperationalError("synthetic failure instead of the commit")

    def __getattr__(self, name):
        return getattr(self._connection, name)


class RolledBackCommitFactory:
    # Only the connection with the number failing_connection fails (1 is the
    # first). commits counts the failed commits and connections the connections.
    def __init__(self, connect, failing_connection):
        self.connect = connect
        self.failing_connection = failing_connection
        self.commits = 0
        self.connections = 0

    def __call__(self):
        self.connections += 1
        connection = self.connect()
        if self.connections == self.failing_connection:
            return RolledBackCommitConnection(connection, self)
        return connection


# 3. A CODE WORKS ONCE OVER HTTP


def test_a_correct_code_completes_once_and_the_recovery_codes_are_never_shown_again(setting):
    env = setting.env
    act = start_enrolled(setting, "once.http@example.com")
    good = code_at(act.seed, env.clock)
    before_wrong = state_of(env)

    wrong = act.browser.post(ACTIVATION_COMPLETE_PATH, complete_body(env, act, wrong_code_for(good)))

    assert_failed(wrong)
    assert_pending_without_traces(env, act)
    assert state_of(env) == before_wrong

    done = act.browser.post(ACTIVATION_COMPLETE_PATH, complete_body(env, act, good))

    assert done.status_code == 200
    recovery_codes = done.json()["recovery_codes"]
    assert len(recovery_codes) == RECOVERY_CODE_COUNT
    after_completion = state_of(env)
    secrets = {}
    for position in range(len(recovery_codes)):
        secrets["recovery code " + str(position)] = recovery_codes[position]

    # The same code, and the correct code of the next time step, with the old
    # cookie: refused, and not one answer shows a recovery code again
    env.clock.advance(timedelta(seconds=30))
    replays = []
    replays.append(
        act.browser.post(
            ACTIVATION_COMPLETE_PATH,
            complete_body(env, act, good),
            cookie_overrides={ACTIVATION_COOKIE_NAME: act.process_text},
        )
    )
    replays.append(
        act.browser.post(
            ACTIVATION_COMPLETE_PATH,
            complete_body(env, act),
            cookie_overrides={ACTIVATION_COOKIE_NAME: act.process_text},
        )
    )
    for replay in replays:
        assert_failed(replay)
        assert response_hits(replay, secrets) == []
    assert state_of(env) == after_completion
    assert env.count("mfa_recovery_codes", act.user_id) == RECOVERY_CODE_COUNT
    assert completion_count(env, act.activation_id) == 1


# 4. THE VERSION OF THE AUTHENTICATOR CHANGES BETWEEN THE READ AND THE COMPLETION


def test_a_version_raised_between_the_read_and_the_completion_refuses_the_activation(setting):
    env = setting.env
    act = start_enrolled(setting, "bump.http@example.com")
    factory = BumpVersionOnSecondConnection(env.connect_verifier, env, act.authenticator_id)
    env.reconfigure(activation_verifier_connect=factory)

    response = act.browser.post(ACTIVATION_COMPLETE_PATH, complete_body(env, act))

    # The process read, the authenticator read and the completion are three
    # transactions: the stored version of
    # the first one is stale in the second one
    assert_failed(response)
    assert factory.connections == 3
    assert factory.snapshot is not None
    assert state_of(env) == factory.snapshot
    assert_pending_without_traces(env, act)

    # The seed was sealed for revision 1 and open_totp_seed uses the stored
    # version as the revision, so after the bump no retry can open it. The
    # retry must fail closed (a key-service answer) and activate nothing. No
    # application code path bumps the version of a pending authenticator.
    env.reconfigure(activation_verifier_connect=env.connect_verifier)
    retry = act.browser.post(ACTIVATION_COMPLETE_PATH, complete_body(env, act))
    assert retry.status_code == 503
    assert_pending_without_traces(env, act)


# THE CORE THREAT: A STOLEN LEGACY CREDENTIAL PLANTS A FACTOR OF ITS OWN


def test_a_factor_planted_with_a_known_seed_cannot_complete_an_activation_over_http(setting):
    env = setting.env
    act = redeem_invited(setting, "planted.http@example.com")
    # SECRET_BYTE_LENGTH of carelog.security.totp is 32: a shorter seed is refused
    known_seed = bytes(range(1, 33))
    planted_id = plant_pending(env, act.user_id, seed=known_seed)
    before = state_of(env)

    # The attacker holds the process cookie and the "mfa" login, knows the seed
    # of its own pending factor and sends the correct code of it
    response = act.browser.post(
        ACTIVATION_COMPLETE_PATH,
        {"authenticator_id": planted_id, "code": code_at(known_seed, env.clock)},
    )

    assert_failed(response)
    assert state_of(env) == before
    assert binding_count(env, planted_id) == 0
    assert_pending_without_traces(env, act)


# 8. AN UNKNOWN RESULT OF A COMMIT


def test_a_start_with_an_unknown_commit_is_outcome_unknown_and_never_shows_the_seed(
    setting, caplog
):
    env = setting.env
    act = redeem_invited(setting, "unknown.start@example.com")
    caplog.set_level(logging.DEBUG)
    factory = CommitThenFailFactory(env.connect_verifier)
    env.reconfigure(activation_verifier_connect=factory)

    response = act.browser.post(ACTIVATION_START_PATH)

    assert_outcome_unknown(response, secrets=(act.process_text,))
    assert "seed_text" not in response.text
    assert "provisioning_uri" not in response.text
    # The process read (rolled back) and the start (one commit), no retry
    # that would send the token again
    assert factory.connections == 2
    assert factory.commits == 1
    # The database shows what really happened: one pending bound authenticator
    assert env.count("mfa_authenticators", act.user_id) == 1
    assert scalar(
        env,
        "SELECT COUNT(*) FROM activation_authenticator_bindings WHERE activation_id = %s",
        (act.activation_id,),
    ) == 1
    assert log_hits(caplog, {"process token": act.process_text}) == []

    # The person starts again and gets a new factor with the seed shown once
    env.reconfigure(activation_verifier_connect=env.connect_verifier)
    again = act.browser.post(ACTIVATION_START_PATH)
    assert again.status_code == 200
    assert env.count("mfa_authenticators", act.user_id) == 2


def test_a_start_whose_commit_certainly_did_not_happen_saves_nothing(setting):
    env = setting.env
    act = redeem_invited(setting, "rolledback.start@example.com")
    before = state_of(env)
    factory = RolledBackCommitFactory(env.connect_verifier, 2)
    env.reconfigure(activation_verifier_connect=factory)

    response = act.browser.post(ACTIVATION_START_PATH)

    # The client cannot tell the difference: the same body as an unknown commit
    assert_outcome_unknown(response, secrets=(act.process_text,))
    assert "seed_text" not in response.text
    assert factory.connections == 2
    assert factory.commits == 1
    assert state_of(env) == before
    assert env.count("mfa_authenticators", act.user_id) == 0


def test_a_completion_with_an_unknown_commit_never_shows_recovery_codes_and_is_not_repeated(
    setting, caplog
):
    env = setting.env
    act = start_enrolled(setting, "unknown.complete@example.com")
    caplog.set_level(logging.DEBUG)
    # Connection 1 is the process read, 2 the authenticator read, 3 the
    # completion
    factory = CommitThenFailOnNthFactory(env.connect_verifier, 3)
    env.reconfigure(activation_verifier_connect=factory)

    response = act.browser.post(ACTIVATION_COMPLETE_PATH, complete_body(env, act))

    assert_outcome_unknown(response, secrets=(act.process_text, NEW_PASSWORD))
    assert "recovery_codes" not in response.text
    assert factory.connections == 3
    assert factory.commits == 1
    # The database shows the one completed activation
    assert user_state(env, act.user_id) == "active"
    assert completion_count(env, act.activation_id) == 1
    assert env.count("mfa_authenticator_activations", act.user_id) == 1
    assert env.count("mfa_recovery_sets", act.user_id) == 1
    assert env.count("mfa_recovery_codes", act.user_id) == RECOVERY_CODE_COUNT
    assert step_count(env, act.authenticator_id) == 1
    assert log_hits(caplog, {"process token": act.process_text}) == []

    # A replay of the process is refused, and nothing is written again
    env.reconfigure(activation_verifier_connect=env.connect_verifier)
    after = state_of(env)
    replay = act.browser.post(ACTIVATION_COMPLETE_PATH, complete_body(env, act))
    assert_failed(replay)
    assert state_of(env) == after

    # The resolution of the unknown result: the person signs in
    newcomer = sign_in(env, Account(act.user_id, act.email, NEW_PASSWORD, act.seed))
    assert newcomer.session_token is not None


def test_a_completion_whose_commit_certainly_did_not_happen_saves_nothing(setting):
    env = setting.env
    act = start_enrolled(setting, "rolledback.complete@example.com")
    before = state_of(env)
    factory = RolledBackCommitFactory(env.connect_verifier, 3)
    env.reconfigure(activation_verifier_connect=factory)

    response = act.browser.post(ACTIVATION_COMPLETE_PATH, complete_body(env, act))

    assert_outcome_unknown(response, secrets=(act.process_text, NEW_PASSWORD))
    assert "recovery_codes" not in response.text
    assert factory.connections == 3
    assert factory.commits == 1
    assert state_of(env) == before
    assert_pending_without_traces(env, act)

    # Nothing was consumed: the same process completes with a new request
    env.reconfigure(activation_verifier_connect=env.connect_verifier)
    retry = act.browser.post(ACTIVATION_COMPLETE_PATH, complete_body(env, act))
    assert retry.status_code == 200


# 9. NO SECRET LEAVES THE FLOW


def test_no_secret_of_the_activation_is_in_a_log_a_wrong_answer_or_the_database(setting, caplog):
    env = setting.env
    caplog.set_level(logging.DEBUG)
    email = "leak.http@example.com"
    invitation_token = invite_by_owner(setting, email)
    browser = Browser()

    redeemed = browser.post(REDEEM_PATH, redeem_body(invitation_token))
    assert redeemed.status_code == 200
    process_text = browser.cookies[ACTIVATION_COOKIE_NAME]
    started = browser.post(ACTIVATION_START_PATH)
    assert started.status_code == 200
    enrollment = started.json()
    seed = seed_of(enrollment)
    good = code_at(seed, env.clock)
    bad = wrong_code_for(good)
    body = {"authenticator_id": enrollment["authenticator_id"], "code": bad}
    wrong = browser.post(ACTIVATION_COMPLETE_PATH, body)
    assert_failed(wrong)
    body = {"authenticator_id": enrollment["authenticator_id"], "code": good}
    done = browser.post(ACTIVATION_COMPLETE_PATH, body)
    assert done.status_code == 200
    recovery_codes = done.json()["recovery_codes"]
    assert len(recovery_codes) == RECOVERY_CODE_COUNT

    token_secrets = {"password": NEW_PASSWORD}
    token_secrets.update(token_canaries(invitation_token, decode_lifecycle_token(invitation_token)))
    process_secrets = token_canaries(process_text, decode_lifecycle_token(process_text))
    for label in process_secrets:
        token_secrets["process " + label] = process_secrets[label]
    seed_secrets = {
        "seed text": enrollment["seed_text"],
        "seed base32 padded": base64.b32encode(seed).decode("ascii"),
        "seed hex": seed.hex(),
    }
    recovery_secrets = {}
    for position in range(len(recovery_codes)):
        recovery_secrets["recovery code " + str(position)] = recovery_codes[position]
    code_secrets = {"correct code": good, "wrong code": bad}

    everything = {}
    everything.update(token_secrets)
    everything.update(seed_secrets)
    everything.update(recovery_secrets)

    # The log: no token, no password, no seed, no recovery code, no code
    assert log_hits(caplog, everything) == []
    assert numbers_in_texts(captured_texts(caplog), code_secrets) == []

    # The database: only digests and sealed values. (A code is a short number
    # that a digest or an identifier can contain by chance, so only the long
    # secrets are searched in the stored text.)
    assert database_hits(env.cursor, everything) == []
    env.cursor.execute(
        "SELECT wrapped_key, payload FROM mfa_authenticators WHERE id = %s",
        (enrollment["authenticator_id"],),
    )
    wrapped_key, payload = env.cursor.fetchone()
    assert seed not in bytes(wrapped_key)
    assert seed not in bytes(payload)

    # The answers: the seed only in the start answer, the recovery codes only
    # in the last one, and no answer shows a token or the password
    assert response_hits(redeemed, seed_secrets) == []
    assert response_hits(redeemed, recovery_secrets) == []
    assert response_hits(started, recovery_secrets) == []
    assert response_hits(started, token_secrets) == []
    assert response_hits(wrong, everything) == []
    assert response_hits(done, seed_secrets) == []
    assert response_hits(done, token_secrets) == []
    assert numbers_in_texts([wrong.text, str(wrong.headers)], code_secrets) == []
    assert numbers_in_texts([done.text, str(done.headers)], {"wrong code": bad}) == []
    assert numbers_in_texts([redeemed.text, started.text], code_secrets) == []
    # The one place of the seed
    assert enrollment["seed_text"] in started.text


# 9. THE TRANSPORT GUARD RUNS BEFORE THE TOKEN IS A BIND PARAMETER


def test_the_guard_refuses_an_unsafe_connection_before_a_start_binds_the_token(
    setting, monkeypatch, caplog
):
    env = setting.env
    act = redeem_invited(setting, "guard.start@example.com")
    caplog.set_level(logging.DEBUG)
    assert_the_guard_refuses(env.connect_verifier)
    repository = FailingRepository("start_activation_enrollment")
    monkeypatch.setattr(account_activation, "start_activation_enrollment", repository)
    # The process read (connection 1) is safe and really runs; the start
    # (connection 2) is the unsafe one
    factory = UnsafeTransportFactory(env.connect_verifier, unsafe_connection=2)
    env.reconfigure(activation_verifier_connect=factory)
    before = state_of(env)

    response = act.browser.post(ACTIVATION_START_PATH)

    assert_generic_unavailable(response, secrets=(act.process_text,))
    assert repository.calls == 0
    assert factory.connections == 2
    assert state_of(env) == before
    assert log_hits(caplog, {"process token": act.process_text}) == []


def test_the_guard_refuses_an_unsafe_connection_before_the_process_read_binds_the_token(
    setting, monkeypatch, caplog
):
    # R03D: the process read sends the raw process token on the verifier
    # connection, so it is guarded like every other verifier call
    env = setting.env
    act = redeem_invited(setting, "guard.process@example.com")
    caplog.set_level(logging.DEBUG)
    assert_the_guard_refuses(env.connect_verifier)
    process_read = FailingRepository("read_activation_process")
    start = FailingRepository("start_activation_enrollment")
    monkeypatch.setattr(account_activation, "read_activation_process", process_read)
    monkeypatch.setattr(account_activation, "start_activation_enrollment", start)
    factory = UnsafeTransportFactory(env.connect_verifier)
    env.reconfigure(activation_verifier_connect=factory)
    before = state_of(env)

    response = act.browser.post(ACTIVATION_START_PATH)

    assert_generic_unavailable(response, secrets=(act.process_text,))
    assert process_read.calls == 0
    assert start.calls == 0
    assert factory.connections == 1
    assert state_of(env) == before
    assert log_hits(caplog, {"process token": act.process_text}) == []


def test_the_guard_refuses_an_unsafe_connection_before_the_read_binds_the_token(
    setting, monkeypatch, caplog
):
    env = setting.env
    act = start_enrolled(setting, "guard.read@example.com")
    caplog.set_level(logging.DEBUG)
    assert_the_guard_refuses(env.connect_verifier)
    read = FailingRepository("read_activation_authenticator")
    completion = FailingRepository("complete_verified_activation")
    monkeypatch.setattr(account_activation, "read_activation_authenticator", read)
    monkeypatch.setattr(account_activation, "complete_verified_activation", completion)
    # The process read (connection 1) is safe and really runs; the
    # authenticator read (connection 2) is the unsafe one
    factory = UnsafeTransportFactory(env.connect_verifier, unsafe_connection=2)
    env.reconfigure(activation_verifier_connect=factory)
    before = state_of(env)

    response = act.browser.post(ACTIVATION_COMPLETE_PATH, complete_body(env, act))

    assert_generic_unavailable(response, secrets=(act.process_text,))
    assert read.calls == 0
    assert completion.calls == 0
    assert factory.connections == 2
    assert state_of(env) == before
    assert log_hits(caplog, {"process token": act.process_text}) == []


def test_the_guard_refuses_an_unsafe_connection_before_the_completion_binds_the_digests(
    setting, monkeypatch, caplog
):
    env = setting.env
    act = start_enrolled(setting, "guard.complete@example.com")
    caplog.set_level(logging.DEBUG)
    assert_the_guard_refuses(env.connect_verifier)
    completion = FailingRepository("complete_verified_activation")
    monkeypatch.setattr(account_activation, "complete_verified_activation", completion)
    # The process read (1) and the authenticator read (2) are safe and
    # really run; the completion (connection 3) is the unsafe one
    factory = UnsafeTransportFactory(env.connect_verifier, unsafe_connection=3)
    env.reconfigure(activation_verifier_connect=factory)
    before = state_of(env)

    response = act.browser.post(ACTIVATION_COMPLETE_PATH, complete_body(env, act))

    assert_generic_unavailable(response, secrets=(act.process_text, NEW_PASSWORD))
    assert "recovery_codes" not in response.text
    assert completion.calls == 0
    assert factory.connections == 3
    assert state_of(env) == before
    assert_pending_without_traces(env, act)
    assert log_hits(caplog, {"process token": act.process_text}) == []


# 10. THE WIRING OF THE VERIFIER


def test_a_missing_verifier_connection_is_a_503_for_the_start_and_consumes_nothing(setting):
    env = setting.env
    act = redeem_invited(setting, "wiring.start@example.com")
    before = state_of(env)
    env.reconfigure(activation_verifier_connect=None)

    response = act.browser.post(ACTIVATION_START_PATH)

    assert_generic_unavailable(response, secrets=(act.process_text,))
    assert state_of(env) == before
    assert env.count("mfa_authenticators", act.user_id) == 0

    # The process is not consumed: with the wiring back it starts
    env.reconfigure(activation_verifier_connect=env.connect_verifier)
    assert act.browser.post(ACTIVATION_START_PATH).status_code == 200


def test_a_missing_verifier_connection_is_a_503_for_the_completion_and_consumes_nothing(setting):
    env = setting.env
    act = start_enrolled(setting, "wiring.complete@example.com")
    before = state_of(env)
    env.reconfigure(activation_verifier_connect=None)

    response = act.browser.post(ACTIVATION_COMPLETE_PATH, complete_body(env, act))

    assert_generic_unavailable(response, secrets=(act.process_text, NEW_PASSWORD))
    assert "recovery_codes" not in response.text
    assert state_of(env) == before
    assert_pending_without_traces(env, act)

    env.reconfigure(activation_verifier_connect=env.connect_verifier)
    assert act.browser.post(ACTIVATION_COMPLETE_PATH, complete_body(env, act)).status_code == 200


@pytest.mark.parametrize("variant", ["missing", "same_as_activation"])
def test_the_start_refuses_a_wrong_verifier_wiring_before_any_connection_or_key_work(
    setting, variant
):
    env = setting.env
    runtime = env.runtime
    auth = CountingFactory(env.auth)
    activation = CountingFactory(env.connect_activation)
    mfa = CountingFactory(env.mfa)
    verifier = None
    if variant == "same_as_activation":
        verifier = activation

    with pytest.raises(LifecycleUnavailableError):
        account_activation.begin_activation_enrollment(
            generate_token(),
            auth,
            activation,
            mfa,
            ForbiddenProvider(),
            SCOPE_ID,
            runtime.session_policy,
            env.clock,
            verifier_connect=verifier,
        )

    assert auth.connections == 0
    assert activation.connections == 0
    assert mfa.connections == 0


@pytest.mark.parametrize("variant", ["missing", "same_as_activation"])
def test_the_completion_refuses_a_wrong_verifier_wiring_before_any_connection_or_key_work(
    setting, variant
):
    env = setting.env
    runtime = env.runtime
    activation = CountingFactory(env.connect_activation)
    mfa = CountingFactory(env.mfa)
    verifier = None
    if variant == "same_as_activation":
        verifier = activation

    with pytest.raises(LifecycleUnavailableError):
        account_activation.complete_activation(
            generate_token(),
            1,
            "123456",
            make_source(),
            runtime.mfa_limiter,
            activation,
            mfa,
            ForbiddenProvider(),
            SCOPE_ID,
            runtime.recovery_digester,
            runtime.session_policy,
            clock=env.clock,
            verifier_connect=verifier,
        )

    assert activation.connections == 0
    assert mfa.connections == 0
