"""Independent attack tests of the review fixes of SEC-V1-04 (over HTTP).

Written by the test engineer who did not write the implementation, for the
fixes that an independent review asked for. They use the REAL application,
the REAL PostgreSQL runtime roles and the real rate limiter store. A test that
fails here shows a real weakness: do not weaken the test.

What is attacked:

- the invitation limiter: the admin check comes first, the address budget
  belongs to one organization, the source and global limits still apply (1)
- the read-only inspection of an invitation token (2)
- the version of the recovery digest key: rotation, an instance that holds the
  old key, the race of a regeneration with a rotation, lost markers (3)
- a deadlock between two security changes (7)
- an identity that was deactivated while it was pending (8)

Every account, address, password and key is synthetic.
"""

import dataclasses
import logging
import threading

import psycopg
import pytest
from psycopg import sql

from carelog.api.session_transport import ACTIVATION_COOKIE_NAME
from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.notifications.delivery import LifecycleNotifier
from carelog.security import lifecycle_support
from carelog.security import rate_limit_policy as policy
from carelog.security.lifecycle_gates import InvitationIssuer
from carelog.security.lifecycle_policy import DEVELOPMENT_INVITATION_ISSUE_POLICY
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_TOKEN_POLICY
from carelog.security.mfa_recovery import RecoveryCodeDigester
from carelog.security.operator_commands import OperatorCommands
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from tests.api.auth_http_support import FOREIGN_ORIGIN
from tests.api.auth_http_support import ORIGIN
from tests.api.auth_http_support import SESSION_PATH
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import error_signature
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import world
from tests.api.test_invitations_api import FORBIDDEN
from tests.api.test_invitations_api import TOO_MANY_REQUESTS
from tests.api.test_invitations_api import invitation_path
from tests.api.test_lifecycle_api import INSPECT_PATH
from tests.api.test_lifecycle_api import INVITATIONS_PATH
from tests.api.test_lifecycle_api import RECOVERY_CODES_PATH
from tests.api.test_lifecycle_api import RECOVERY_PATH
from tests.api.test_lifecycle_api import REDEEM_PATH
from tests.api.test_lifecycle_api import assert_failed
from tests.api.test_lifecycle_api import assert_no_cookies_set
from tests.api.test_lifecycle_api import assert_no_store
from tests.api.test_lifecycle_api import inspect_body
from tests.api.test_lifecycle_api import invite_new_address
from tests.api.test_lifecycle_api import new_recovery_codes
from tests.api.test_lifecycle_api import redeem_body
from tests.api.test_lifecycle_api import request_reset
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.api.test_lifecycle_api import start_challenge
from tests.api.test_lifecycle_api import step_up
from tests.api.test_lifecycle_attacks_http import change_authority
from tests.api.test_lifecycle_attacks_http import last_link_token
from tests.api.test_lifecycle_attacks_http import make_second_admin
from tests.api.test_lifecycle_attacks_http import redeem_and_start
from tests.lifecycle_attack_support import Worker
from tests.lifecycle_attack_support import PostAction
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import hold_account_fence
from tests.lifecycle_attack_support import hold_platform_guard
from tests.lifecycle_attack_support import start_worker
from tests.lifecycle_attack_support import wait_for_lock_waiters
from tests.lifecycle_attack_support import CountingFactory
from tests.lifecycle_attack_support import WAIT_SECONDS
from tests.postgres_helpers import insert_invitation
from tests.postgres_helpers import insert_pending_identity
from tests.postgres_helpers import insert_recovery_digest_key_row
from tests.security.test_operator_commands import SyntheticKeyProvider
from tests.test_mfa_flow import DIGEST_KEY
from tests.test_mfa_flow import SCOPE_ID

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, setting, world)

OTHER_SOURCE = ("198.51.100.9", 50000)
INSPECT_KEYS = ["accepted_documents", "expires_at", "flow", "organization_name", "role"]
MOST_REQUESTS = 30


# HELPERS


def use_invitation_limits(env, limiter_policy=DEVELOPMENT_INVITATION_ISSUE_POLICY):
    # The real limits of the development policy (the other tests of the
    # environment use limits that nothing reaches)
    limiter = env.make_limiter(limiter_policy)
    env.reconfigure(invitation_issuer=InvitationIssuer(limiter=limiter))


def invite(browser, org, email):
    return browser.post(INVITATIONS_PATH, {"email": email, "role": "worker"}, org=org)


def limiter_state(env):
    # The rows of the rate limiter and the attempts that they count
    env.cursor.execute(
        "SELECT COUNT(*), COALESCE(SUM(attempt_count), 0) FROM rate_limit_counters"
    )
    return env.cursor.fetchone()


def count_of(env, query, values=()):
    env.cursor.execute(query, values)
    return env.cursor.fetchone()[0]


def make_rotator(env, runtime_roles):
    # The operator commands with the real "operator" capability and a key
    # provider that can make a key of the recovery code digest purpose (the
    # synthetic provider of tests/security/test_operator_commands.py). The
    # provider of the environment holds only the authenticator seed key, so it
    # refuses this purpose and the command answers key-provider-unavailable.
    owner, create_role = runtime_roles
    role, connect = create_role("operator")
    notifier = LifecycleNotifier(env.mailbox, ORIGIN)
    return OperatorCommands(
        connect, notifier=notifier, key_provider=SyntheticKeyProvider(), scope_id=SCOPE_ID
    )


def rotate_key(rotator, reference):
    result = rotator.provision_recovery_digest_key(reference, True)
    assert result.exit_code == 0
    return result


def digester_of_version(material_version):
    # The same key bytes, another version: only the version tells the
    # instances apart, as an instance that was restarted after a rotation
    return RecoveryCodeDigester(key=DIGEST_KEY, material_version=material_version)


def count_sets(env, user_id):
    return count_of(env, "SELECT COUNT(*) FROM mfa_recovery_sets WHERE user_id = %s", (user_id,))


def count_unrevoked_stale_sets(env):
    # Sets that nothing has revoked and whose key version is not the current one
    return count_of(
        env,
        "SELECT COUNT(*) FROM mfa_recovery_sets s WHERE NOT EXISTS ("
        "SELECT 1 FROM mfa_recovery_set_revocations r WHERE r.set_id = s.id) "
        "AND s.material_version <> (SELECT MAX(material_version) FROM recovery_digest_keys)",
    )


def refuse_recovery_codes(account, codes):
    # Every code is tried in a challenge of its own. All are refused alike.
    for code in codes:
        challenger = start_challenge(account)
        response = challenger.post(RECOVERY_PATH, {"recovery_code": code})
        assert_failed(response)
        assert_no_cookies_set(response)


def open_proof_browser(env, account):
    browser = sign_in(env, account)
    step_up(env, browser, account, "recovery-codes")
    return browser


# 1. THE INVITATION LIMITER


ATTACKERS = (
    ("worker_a", "A"),
    ("worker_b", "A"),
    ("outsider", "A"),
    ("outsider", "B"),
    ("bob", "A"),
    ("dual", "A"),
    ("worker_a", "B"),
)


def test_a_caller_who_cannot_invite_spends_no_budget_and_the_victim_can_still_be_invited(world):
    env = world.env
    use_invitation_limits(env)
    victim = "Victim.Review@example.com"
    browsers = []
    for name, organization in ATTACKERS:
        browsers.append((world.browser(name), world.org[organization]))
    invitations_before = env.count("invitations")
    mails_before = len(env.mailbox.messages)
    limiter_before = limiter_state(env)

    refused = []
    rounds = 0
    while rounds < 6:
        for browser, org in browsers:
            refused.append(invite(browser, org, victim))
            refused.append(invite(browser, org, victim.lower()))
        rounds += 1

    # Every attempt is the normal 403, never a 429, and nothing was spent
    for response in refused:
        assert response.status_code == 403
        assert response.json() == FORBIDDEN
    assert limiter_state(env) == limiter_before
    assert env.count("invitations") == invitations_before
    assert len(env.mailbox.messages) == mails_before

    # The admins who may invite the victim are not locked out by the attack
    from_b = invite(world.browser("bob"), world.org["B"], victim)
    from_a = invite(world.browser("alice"), world.org["A"], victim)
    assert from_b.status_code == 202
    assert from_a.status_code == 202


def test_an_admin_who_used_up_an_address_blocks_no_other_organization_and_no_spelling(world):
    env = world.env
    use_invitation_limits(env)
    alice = world.browser("alice")
    bob = world.browser("bob")
    address = "shared.review@example.com"

    statuses = []
    attempts = 0
    while attempts < MOST_REQUESTS:
        response = invite(alice, world.org["A"], address)
        statuses.append(response.status_code)
        attempts += 1
        if response.status_code == 429:
            break
    # The address is normalized, so another spelling is the same bucket
    respelled = invite(alice, world.org["A"], "SHARED.Review@Example.com")
    other_organization = invite(bob, world.org["B"], address)

    assert statuses[len(statuses) - 1] == 429
    assert statuses[0] == 202
    assert respelled.status_code == 429
    assert respelled.json() == TOO_MANY_REQUESTS
    assert other_organization.status_code == 202


def test_the_source_limit_still_stops_a_flood_of_addresses_and_belongs_to_one_source(world):
    env = world.env
    use_invitation_limits(env)
    alice = world.browser("alice")
    bob_elsewhere = world.browser("bob", address=OTHER_SOURCE)

    statuses = []
    index = 0
    while index < MOST_REQUESTS:
        response = invite(alice, world.org["A"], "flood" + str(index) + ".review@example.com")
        statuses.append(response.status_code)
        index += 1
        if response.status_code == 429:
            break
    elsewhere = invite(bob_elsewhere, world.org["B"], "calm.review@example.com")

    # Only the last answer is a 429, and every one before it was accepted
    assert statuses[len(statuses) - 1] == 429
    for status in statuses[:-1]:
        assert status == 202
    assert len(statuses) < MOST_REQUESTS
    assert elsewhere.status_code == 202


def test_the_global_limit_still_stops_a_flood_across_sources_and_organizations(world):
    env = world.env
    rules = []
    for rule in DEVELOPMENT_INVITATION_ISSUE_POLICY.rules:
        limit = 1000
        if rule.dimension == policy.DIMENSION_GLOBAL:
            if rule.window_seconds == 60:
                limit = 3
        rules.append(policy.LimitRule(rule.dimension, rule.window_seconds, limit))
    small_global = dataclasses.replace(DEVELOPMENT_INVITATION_ISSUE_POLICY, rules=tuple(rules))
    use_invitation_limits(env, small_global)
    alice = world.browser("alice")
    bob = world.browser("bob", address=OTHER_SOURCE)

    first = invite(alice, world.org["A"], "global.one.review@example.com")
    second = invite(bob, world.org["B"], "global.two.review@example.com")
    third = invite(alice, world.org["A"], "global.three.review@example.com")
    fourth = invite(bob, world.org["B"], "global.four.review@example.com")

    assert first.status_code == 202
    assert second.status_code == 202
    assert third.status_code == 202
    assert fourth.status_code == 429
    assert fourth.json() == TOO_MANY_REQUESTS


# 2. THE INSPECTION OF AN INVITATION


def snapshot(env):
    return database_snapshot(env.cursor)


def test_inspecting_changes_no_row_of_any_table_and_leaves_the_token_usable(setting, caplog):
    env = setting.env
    admin_browser = sign_in(env, setting.admin)
    email = "inspect.attack@example.com"
    token = invite_new_address(env, admin_browser, setting.org, email)
    before = snapshot(env)

    answers = []
    with caplog.at_level(logging.DEBUG):
        attempts = 0
        while attempts < 4:
            answers.append(Browser().post(INSPECT_PATH, inspect_body(token)))
            attempts += 1

    assert changed_tables(before, snapshot(env)) == []
    for response in answers:
        assert response.status_code == 200
        assert sorted(response.json().keys()) == INSPECT_KEYS
        assert response.json() == answers[0].json()
        assert_no_store(response)
        assert_no_cookies_set(response)
        # Not the token, not the address, not a digest and not an id
        assert token not in response.text
        assert email not in response.text
        assert "digest" not in response.text
        assert "invitation_id" not in response.text
    assert token not in caplog.text
    assert email not in caplog.text

    # Nothing was consumed: the redemption still works, once
    redeemed = Browser().post(REDEEM_PATH, redeem_body(token))
    assert redeemed.status_code == 200
    assert_failed(Browser().post(INSPECT_PATH, inspect_body(token)))


def expire_invitation_of(env, email):
    env.cursor.execute(
        "UPDATE invitations SET issued_at = issued_at - interval '30 days', "
        "expires_at = expires_at - interval '30 days' WHERE email_key = %s",
        (email,),
    )


def test_every_unusable_token_of_any_kind_gets_the_same_answer_from_the_inspection(setting):
    env = setting.env
    admin_browser = sign_in(env, setting.admin)
    org = setting.org
    tokens = {}
    tokens["unknown"] = generate_token()

    tokens["expired"] = invite_new_address(env, admin_browser, org, "gone.time@example.com")
    expire_invitation_of(env, "gone.time@example.com")

    tokens["revoked"] = invite_new_address(env, admin_browser, org, "gone.revoked@example.com")
    revoked_id = count_of(
        env, "SELECT id FROM invitations WHERE email_key = %s", ("gone.revoked@example.com",)
    )
    deleted = admin_browser.send("DELETE", INVITATIONS_PATH + "/" + str(revoked_id), org=org)
    assert deleted.status_code == 204

    tokens["consumed"] = invite_new_address(env, admin_browser, org, "gone.used@example.com")
    assert Browser().post(REDEEM_PATH, redeem_body(tokens["consumed"])).status_code == 200

    tokens["superseded"] = invite_new_address(env, admin_browser, org, "gone.old@example.com")
    superseded_id = count_of(
        env, "SELECT id FROM invitations WHERE email_key = %s", ("gone.old@example.com",)
    )
    resent = admin_browser.post(invitation_path(superseded_id, "/resend"), org=org)
    assert resent.status_code == 202
    fresh_token = last_link_token(env)
    assert fresh_token != tokens["superseded"]

    # Tokens of other purposes are no invitation tokens
    tokens["reset"] = request_reset(env, setting.member.email)
    tokens["session"] = admin_browser.cookies[SESSION_COOKIE_NAME]
    process_token = invite_new_address(env, admin_browser, org, "gone.process@example.com")
    visitor, enrollment, seed = redeem_and_start(env, process_token)
    tokens["activation process"] = visitor.cookies[ACTIVATION_COOKIE_NAME]

    before = snapshot(env)
    answers = {}
    for name in tokens:
        response = Browser().post(INSPECT_PATH, inspect_body(tokens[name]))
        assert_failed(response)
        assert_no_cookies_set(response)
        answers[name] = error_signature(response)

    for name in answers:
        assert answers[name] == answers["unknown"]
    assert changed_tables(before, snapshot(env)) == []
    # The one that replaced the old one still shows what it is for
    assert Browser().post(INSPECT_PATH, inspect_body(fresh_token)).status_code == 200


@pytest.mark.parametrize("change", ["demoted", "deactivated", "organization_inactive"])
def test_an_invitation_of_an_inviter_who_lost_the_authority_cannot_be_inspected(setting, change):
    env = setting.env
    second = make_second_admin(setting)
    inviter_browser = sign_in(env, setting.admin)
    other_browser = sign_in(env, second)
    token = invite_new_address(env, inviter_browser, setting.org, "lost.authority@example.com")
    assert Browser().post(INSPECT_PATH, inspect_body(token)).status_code == 200

    change_authority(env, setting, other_browser, setting.admin.user_id, change)
    response = Browser().post(INSPECT_PATH, inspect_body(token))

    assert_failed(response)
    assert "organization_name" not in response.text


def test_the_inspection_needs_csrf_and_origin_before_it_looks_at_the_token(setting):
    env = setting.env
    admin_browser = sign_in(env, setting.admin)
    token = invite_new_address(env, admin_browser, setting.org, "csrf.inspect@example.com")
    body = inspect_body(token)
    before = snapshot(env)
    limiter_before = limiter_state(env)

    refused = (
        Browser().post(INSPECT_PATH, body, csrf=False),
        Browser().post(INSPECT_PATH, body, origin=False),
        Browser().post(INSPECT_PATH, body, origin=FOREIGN_ORIGIN),
        Browser().post(INSPECT_PATH, body, csrf_header_value="A" * 43),
        Browser().post(INSPECT_PATH, body, csrf=False, origin=FOREIGN_ORIGIN),
    )

    for response in refused:
        assert response.status_code == 403
        assert "organization_name" not in response.text
        assert token not in response.text
    assert changed_tables(before, snapshot(env)) == []
    # A refusal before the route does not even spend the limiter
    assert limiter_state(env) == limiter_before
    assert Browser().post(INSPECT_PATH, body).status_code == 200


def test_the_inspection_of_a_good_token_is_rate_limited_and_the_limit_is_uniform(setting):
    env = setting.env
    admin_browser = sign_in(env, setting.admin)
    token = invite_new_address(env, admin_browser, setting.org, "limit.inspect@example.com")
    env.reconfigure(
        lifecycle_token_limiter=env.make_limiter(DEVELOPMENT_LIFECYCLE_TOKEN_POLICY)
    )

    statuses = []
    limited = None
    attempts = 0
    while attempts < MOST_REQUESTS:
        response = Browser().post(INSPECT_PATH, inspect_body(token))
        statuses.append(response.status_code)
        attempts += 1
        if response.status_code == 429:
            limited = response
            break

    assert limited is not None
    assert statuses[0] == 200
    assert limited.json() == TOO_MANY_REQUESTS
    assert 1 <= int(limited.headers["retry-after"]) <= 3600
    assert_no_store(limited)
    assert_no_cookies_set(limited)
    assert "organization_name" not in limited.text
    assert token not in limited.text


def test_the_flow_of_an_inspection_shows_nothing_about_other_organizations(world):
    env = world.env
    alice = world.browser("alice")
    bob = world.browser("bob")
    org_a = world.org["A"]
    org_b = world.org["B"]
    # worker_b is an active member of B. outsider is an active account that is
    # a member of no organization at all. worker_a is an active member of A
    # and of no other organization.
    member_of_b = "worker_b.sec23@example.com"
    member_of_none = "outsider.sec23@example.com"
    member_of_a = "worker_a.sec23@example.com"
    token_member = invite_new_address(env, alice, org_a, member_of_b)
    token_none = invite_new_address(env, alice, org_a, member_of_none)
    # The mirror case: B invites a member of A. (B cannot invite worker_b, an
    # active member of B: that refusal (422, design 5.2 step 2) is data of
    # B's own organization.)
    token_of_b = invite_new_address(env, bob, org_b, member_of_a)

    shown_member = Browser().post(INSPECT_PATH, inspect_body(token_member))
    shown_none = Browser().post(INSPECT_PATH, inspect_body(token_none))
    shown_of_b = Browser().post(INSPECT_PATH, inspect_body(token_of_b))

    for response in (shown_member, shown_none, shown_of_b):
        assert response.status_code == 200
        assert sorted(response.json().keys()) == INSPECT_KEYS
    # An active account is an active account: the answer does not depend on
    # the memberships that it has elsewhere
    assert shown_member.json()["flow"] == "existing_account"
    assert shown_none.json()["flow"] == "existing_account"
    assert shown_of_b.json()["flow"] == "existing_account"
    first = dict(shown_member.json())
    second = dict(shown_none.json())
    first.pop("expires_at")
    second.pop("expires_at")
    assert first == second
    # The invitation of A tells nothing of B, and the other way round
    assert "Organization B" not in shown_member.text
    assert "Organization B" not in shown_none.text
    assert "Organization A" not in shown_of_b.text
    assert shown_of_b.json()["organization_name"] == "Organization B"


# 4. AN EXPIRED RECORD IS DEAD WITHOUT ANY CLEANUP


def test_an_expired_invitation_and_session_are_refused_although_no_cleanup_ever_ran(setting):
    env = setting.env
    admin_browser = sign_in(env, setting.admin)
    member_browser = sign_in(env, setting.member)
    address = "late.cleanup@example.com"
    token = invite_new_address(env, admin_browser, setting.org, address)
    assert member_browser.get(SESSION_PATH).status_code == 200
    expire_invitation_of(env, address)
    env.cursor.execute(
        "UPDATE sessions SET created_at = created_at - interval '2 days', "
        "expires_at = created_at - interval '1 day' WHERE user_id = %s",
        (setting.member.user_id,),
    )
    invitations = env.count("invitations")
    sessions = env.count("sessions", setting.member.user_id)

    inspected = Browser().post(INSPECT_PATH, inspect_body(token))
    redeemed = Browser().post(REDEEM_PATH, redeem_body(token))
    session_answer = member_browser.get(SESSION_PATH)

    # The rows are all still there: only the expiry time refuses them
    assert env.count("invitations") == invitations
    assert env.count("sessions", setting.member.user_id) == sessions
    assert_failed(inspected)
    assert_failed(redeemed)
    assert session_answer.status_code == 401
    assert env.count("invitation_consumptions") == 0


# 8. A PENDING IDENTITY THAT WAS DEACTIVATED


def deactivate_pending(env, email):
    user_id = insert_pending_identity(env.cursor, email)
    env.cursor.execute(
        "UPDATE users SET is_active = FALSE, lifecycle_state = 'deactivated' WHERE id = %s",
        (user_id,),
    )
    return user_id


@pytest.mark.parametrize("kind", ["member", "member with other spelling", "bootstrap"])
def test_no_invitation_of_any_kind_revives_a_deactivated_pending_identity(setting, kind):
    env = setting.env
    email = "revive.pending@example.com"
    user_id = deactivate_pending(env, email)

    if kind == "bootstrap":
        invitation_id, digest = insert_invitation(
            env.cursor, kind="bootstrap", email=email, operator_reference="REVIVE-1"
        )
        token = generate_token()
        env.cursor.execute(
            "UPDATE invitations SET token_digest = %s WHERE id = %s",
            (hash_token(token, purpose="invitation"), invitation_id),
        )
    else:
        admin_browser = sign_in(env, setting.admin)
        address = email
        if kind == "member with other spelling":
            address = "Revive.Pending@Example.com"
        token = invite_new_address(env, admin_browser, setting.org, address)
    before = snapshot(env)

    inspected = Browser().post(INSPECT_PATH, inspect_body(token))
    redeemed = Browser().post(REDEEM_PATH, redeem_body(token))
    again = Browser().post(REDEEM_PATH, redeem_body(token, password="synthetic revive passphrase 5"))

    # The uniform refusal, and not one row changed (the limiter aside)
    assert_failed(redeemed)
    assert_failed(again)
    assert_no_cookies_set(redeemed)
    assert changed_tables(before, snapshot(env)) == []
    env.cursor.execute(
        "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (user_id,)
    )
    assert env.cursor.fetchone() == (False, "deactivated")
    assert env.count("password_credentials", user_id) == 0
    assert env.count("account_activations", user_id) == 0
    assert Browser().login(email, "synthetic revive passphrase 5").status_code == 401
    # The inspection is no way in either: it only reads, and it is no oracle
    # that tells this refusal apart from any other
    if inspected.status_code != 401:
        assert inspected.json()["flow"] == "new_account"


# 3. THE VERSION OF THE RECOVERY DIGEST KEY


def test_a_rotation_ends_every_old_code_and_an_old_instance_issues_no_new_one(
    setting, runtime_roles
):
    env = setting.env
    account = setting.member
    rotator = make_rotator(env, runtime_roles)
    old_codes = new_recovery_codes(env, account)
    sets_before = count_sets(env, account.user_id)

    rotate_key(rotator, "ATTACK-2")

    # The old codes are refused. The instance still holds the old key and
    # cannot be used to issue a code under it either.
    refuse_recovery_codes(account, (old_codes[0], old_codes[len(old_codes) - 1]))
    browser = open_proof_browser(env, account)
    proofs_used = env.count("step_up_proof_consumptions")
    refused = browser.post(RECOVERY_CODES_PATH)
    assert_generic_unavailable(refused, secrets=tuple(old_codes))
    assert count_sets(env, account.user_id) == sets_before
    assert env.count("step_up_proof_consumptions") == proofs_used
    assert count_unrevoked_stale_sets(env) == 0

    # The instance is restarted with the current key. The same proof (it was
    # not spent by the refusal) now issues codes that work, and the old codes
    # stay refused although the key bytes did not change: the version decides.
    env.reconfigure(recovery_digester=digester_of_version(2))
    issued = browser.post(RECOVERY_CODES_PATH)
    assert issued.status_code == 200
    new_codes = issued.json()["recovery_codes"]
    assert count_sets(env, account.user_id) == sets_before + 1
    refuse_recovery_codes(account, (old_codes[0], old_codes[1]))
    challenger = start_challenge(account)
    accepted = challenger.post(RECOVERY_PATH, {"recovery_code": new_codes[0]})
    assert accepted.status_code == 200
    assert accepted.json() == {"status": "recovery_started"}


def test_an_instance_with_a_newer_version_than_the_database_cannot_use_codes_either(
    setting,
):
    # The digester names version 2 but the database knows only version 1
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    env.reconfigure(recovery_digester=digester_of_version(2))

    refuse_recovery_codes(account, (codes[0],))
    browser = open_proof_browser(env, account)
    refused = browser.post(RECOVERY_CODES_PATH)

    assert_generic_unavailable(refused)
    assert count_sets(env, account.user_id) == 1


def test_a_regeneration_that_commits_after_a_rotation_can_leave_no_usable_set(
    setting,
):
    # The rotation is simulated by the owner inside the lock of the platform
    # guard: the regeneration waits for the guard, the rotation commits (a new
    # key version and a revocation of every set), and only then does the
    # regeneration go on. It must see the new version and refuse.
    env = setting.env
    account = setting.member
    old_codes = new_recovery_codes(env, account)
    browser = open_proof_browser(env, account)
    sets_before = count_sets(env, account.user_id)
    proofs_used = env.count("step_up_proof_consumptions")

    holder = hold_platform_guard(env)
    try:
        worker = start_worker(PostAction(browser, RECOVERY_CODES_PATH))
        wait_for_lock_waiters(env.cursor, 1, "platform_guard")
        cursor = holder.connection.cursor()
        insert_recovery_digest_key_row(cursor, 2)
        cursor.execute(
            "INSERT INTO mfa_recovery_set_revocations (set_id) "
            "SELECT s.id FROM mfa_recovery_sets s WHERE NOT EXISTS ("
            "SELECT 1 FROM mfa_recovery_set_revocations r WHERE r.set_id = s.id)"
        )
    finally:
        holder.release()
    response = worker.finish()

    assert_generic_unavailable(response)
    assert count_sets(env, account.user_id) == sets_before
    assert env.count("step_up_proof_consumptions") == proofs_used
    assert count_unrevoked_stale_sets(env) == 0
    refuse_recovery_codes(account, (old_codes[0],))


def test_a_regeneration_that_commits_before_a_waiting_rotation_is_revoked_by_it(
    setting, runtime_roles, monkeypatch
):
    # The other order. The regeneration holds the guard and has checked the
    # version (the old one is still current). The rotation starts and must
    # wait for the guard. The regeneration commits, then the rotation commits
    # and revokes the new set too: no set under the old key is left usable.
    env = setting.env
    account = setting.member
    rotator = make_rotator(env, runtime_roles)
    new_recovery_codes(env, account)
    browser = open_proof_browser(env, account)
    reached = threading.Event()
    proceed = threading.Event()
    original = lifecycle_support.select_current_recovery_key_version

    def paused(cursor):
        value = original(cursor)
        reached.set()
        assert proceed.wait(WAIT_SECONDS)
        return value

    with monkeypatch.context() as patch:
        patch.setattr(
            "carelog.security.lifecycle_support.select_current_recovery_key_version", paused
        )
        regeneration = start_worker(PostAction(browser, RECOVERY_CODES_PATH))
        assert reached.wait(WAIT_SECONDS)
        rotation = Worker(RotationAction(rotator, "ATTACK-3"))
        rotation.start()
        try:
            wait_for_lock_waiters(env.cursor, 1, "platform_guard")
        finally:
            proceed.set()
        issued = regeneration.finish()
        rotated = rotation.finish()

    assert issued.status_code == 200
    assert rotated.exit_code == 0
    assert count_unrevoked_stale_sets(env) == 0
    env.cursor.execute(
        "SELECT COUNT(*) FROM mfa_recovery_sets s WHERE s.user_id = %s AND NOT EXISTS ("
        "SELECT 1 FROM mfa_recovery_set_revocations r WHERE r.set_id = s.id)",
        (account.user_id,),
    )
    assert env.cursor.fetchone()[0] == 0
    refuse_recovery_codes(account, issued.json()["recovery_codes"][0:1])


class RotationAction:
    # One rotation of the recovery digest key, for a thread
    def __init__(self, rotator, reference):
        self.rotator = rotator
        self.reference = reference

    def __call__(self):
        return self.rotator.provision_recovery_digest_key(self.reference, True)


def test_old_codes_stay_refused_when_the_revocation_markers_are_lost_after_a_rotation(
    setting, runtime_roles
):
    # A restore can bring back a set without its revocation marker. The key
    # version alone must still refuse the codes of an older key.
    env = setting.env
    account = setting.member
    rotator = make_rotator(env, runtime_roles)
    old_codes = new_recovery_codes(env, account)
    rotate_key(rotator, "ATTACK-2")
    env.reconfigure(recovery_digester=digester_of_version(2))
    env.cursor.execute(
        "SELECT COUNT(*) FROM mfa_recovery_set_revocations WHERE set_id IN "
        "(SELECT id FROM mfa_recovery_sets WHERE user_id = %s)",
        (account.user_id,),
    )
    revoked_before = env.cursor.fetchone()[0]
    removed = True
    try:
        env.cursor.execute(
            "DELETE FROM mfa_recovery_set_revocations WHERE set_id IN "
            "(SELECT id FROM mfa_recovery_sets WHERE user_id = %s)",
            (account.user_id,),
        )
    except psycopg.Error:
        removed = False

    refuse_recovery_codes(account, (old_codes[0],))

    assert revoked_before >= 1
    if removed:
        assert count_unrevoked_stale_sets(env) >= 1


def test_a_set_with_version_zero_is_never_redeemable(setting):
    # Sets from before the versioning have version 0. No digester has that
    # version, and the current key version is at least 1.
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    changed = True
    try:
        env.cursor.execute(
            "UPDATE mfa_recovery_sets SET material_version = 0 WHERE user_id = %s",
            (account.user_id,),
        )
    except psycopg.Error:
        changed = False

    refuse_recovery_codes(account, (codes[0],))

    assert env.count("mfa_recovery_code_consumptions") == 0


# 7. A DEADLOCK BETWEEN TWO SECURITY CHANGES


def test_a_deadlock_between_two_security_changes_ends_in_one_whole_result(setting):
    # The regeneration takes the platform guard and then waits for the account
    # fence that the owner holds. The owner then asks for the guard: a real
    # deadlock. PostgreSQL ends one of the two. Either the owner is the victim
    # (the regeneration goes on) or the regeneration is the victim and is
    # retried from the start, so it runs against the committed state. In both
    # cases exactly one new set exists afterwards and the proof is used once.
    env = setting.env
    account = setting.member
    old_codes = new_recovery_codes(env, account)
    browser = open_proof_browser(env, account)
    counting = CountingFactory(env.state)
    env.reconfigure(state_connect=counting)
    sets_before = count_sets(env, account.user_id)
    proofs_used = env.count("step_up_proof_consumptions")
    connections_before = counting.connections

    # A short deadlock timeout for the connections of this test database
    short = sql.SQL("ALTER DATABASE {} SET deadlock_timeout = '200ms'").format(
        sql.Identifier(env.database)
    )
    shortened = True
    try:
        env.cursor.execute(short)
    except psycopg.Error:
        # Only a superuser may set it: the default of one second then applies
        shortened = False
    owner_was_victim = False
    holder = None
    try:
        holder = hold_account_fence(env, account.user_id)
        worker = start_worker(PostAction(browser, RECOVERY_CODES_PATH))
        wait_for_lock_waiters(env.cursor, 1, "account_fences")
        try:
            holder.connection.execute(
                "UPDATE platform_guard SET guard_version = guard_version + 1 WHERE id = 1"
            )
        except psycopg.errors.DeadlockDetected:
            owner_was_victim = True
            holder.connection.rollback()
    finally:
        if holder is not None:
            holder.release()
        if shortened:
            env.cursor.execute(
                sql.SQL("ALTER DATABASE {} RESET deadlock_timeout").format(
                    sql.Identifier(env.database)
                )
            )
    response = worker.finish()

    # Never a 500 and never a half result
    assert response.status_code == 200
    new_codes = response.json()["recovery_codes"]
    assert count_sets(env, account.user_id) == sets_before + 1
    assert env.count("step_up_proof_consumptions") == proofs_used + 1
    if not owner_was_victim:
        # The regeneration was the victim: it ran again from the start
        assert counting.connections - connections_before >= 2
    refuse_recovery_codes(account, (old_codes[0],))
    challenger = start_challenge(account)
    accepted = challenger.post(RECOVERY_PATH, {"recovery_code": new_codes[0]})
    assert accepted.status_code == 200
