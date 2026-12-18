"""Transactional evidence for both invitation decisions on disposable PostgreSQL."""

import pytest

from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import seed_account
from tests.api.auth_http_support import world
from tests.api.test_lifecycle_api import ACCEPT_PATH
from tests.api.test_lifecycle_api import ACTIVATION_COMPLETE_PATH
from tests.api.test_lifecycle_api import ACTIVATION_START_PATH
from tests.api.test_lifecycle_api import REDEEM_PATH
from tests.api.test_lifecycle_api import count_lifecycle_rows
from tests.api.test_lifecycle_api import invite_new_address
from tests.api.test_lifecycle_api import redeem_body
from tests.api.test_lifecycle_api import seed_of
from tests.document_support import PRIVACY
from tests.document_support import TERMS
from tests.document_support import accept_body
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.test_mfa_flow import code_at

FIXTURES = (app_database, http_env, runtime_roles, world)


def prepare_decision(world, path):
    env = world.env
    email = "document-test@example.com"
    visitor = Browser()
    if path == ACCEPT_PATH:
        account = seed_account(env, email)
        visitor.full_login(env, account)
    token = invite_new_address(env, world.browser("alice"), world.org["A"], email)
    if path == ACCEPT_PATH:
        return visitor, accept_body(token)
    return visitor, redeem_body(token)


@pytest.mark.parametrize("path", [REDEEM_PATH, ACCEPT_PATH])
def test_invitation_records_both_approved_versions_for_the_consuming_user(world, path):
    visitor, body = prepare_decision(world, path)
    env = world.env
    swapped = {"terms_accepted": PRIVACY.document_id, "privacy_acknowledged": TERMS.document_id}
    for invalid in (None, swapped):
        before = count_lifecycle_rows(env)
        response = visitor.post(path, dict(body, acknowledgements=invalid))
        assert response.status_code == 422
        assert count_lifecycle_rows(env) == before

    assert visitor.post(path, body).status_code == 200
    env.cursor.execute(
        """
        SELECT e.document_type, e.document_version_id, e.document_sha256, e.event_type
        FROM account_document_events AS e
        JOIN invitation_consumptions AS c
          ON c.invitation_id = e.invitation_id AND c.user_id = e.user_id
        JOIN users AS u ON u.id = c.user_id
        WHERE u.email = %s
        ORDER BY e.document_type
        """,
        ("document-test@example.com",),
    )
    expected = []
    for document in (PRIVACY, TERMS):
        expected.append((
            document.document_type, document.document_id,
            document.content_sha256, document.document_type,
        ))
    assert env.cursor.fetchall() == expected


@pytest.mark.parametrize("path", [REDEEM_PATH, ACCEPT_PATH])
@pytest.mark.parametrize("failure", ["missing_guard", "missing_policy", "wrong_hash", "second_event"])
def test_failed_document_write_leaves_the_invitation_and_identity_unchanged(world, path, failure):
    visitor, body = prepare_decision(world, path)
    env = world.env
    if failure == "missing_guard":
        env.cursor.execute("DELETE FROM platform_guard")
    elif failure == "missing_policy":
        env.cursor.execute("DELETE FROM account_document_policy")
    elif failure == "wrong_hash":
        env.cursor.execute("UPDATE account_document_policy SET privacy_hash = %s", ("0" * 64,))
    else:
        env.cursor.execute(
            "ALTER TABLE account_document_events ADD CONSTRAINT test_reject_privacy "
            "CHECK (document_type <> 'privacy_acknowledged')"
        )
    before = database_snapshot(env.cursor)
    response = visitor.post(path, body)
    assert_generic_unavailable(response, secrets=(body["invitation_token"],))
    assert changed_tables(before, database_snapshot(env.cursor)) == []


@pytest.mark.parametrize("path", [ACTIVATION_START_PATH, ACTIVATION_COMPLETE_PATH])
def test_missing_guard_stops_activation_without_a_seed_or_recovery_codes(world, path):
    env = world.env
    visitor, body = prepare_decision(world, REDEEM_PATH)
    assert visitor.post(REDEEM_PATH, body).status_code == 200
    request = None
    if path == ACTIVATION_COMPLETE_PATH:
        started = visitor.post(ACTIVATION_START_PATH)
        assert started.status_code == 200
        enrollment = started.json()
        request = {
            "authenticator_id": enrollment["authenticator_id"],
            "code": code_at(seed_of(enrollment), env.clock),
        }

    env.cursor.execute("DELETE FROM platform_guard")
    before = database_snapshot(env.cursor)
    response = visitor.post(path, request)
    assert_generic_unavailable(response)
    assert changed_tables(before, database_snapshot(env.cursor)) == []
