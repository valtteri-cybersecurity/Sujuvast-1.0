"""Unit coverage of acceptance event creation and repository contracts."""

from datetime import datetime
from datetime import timezone
from datetime import timedelta

import pytest

from carelog.database.postgres_migrations import acceptance_history_candidate
from carelog.database.repositories import insert_acceptance_event as insert_repo
from carelog.database.repositories import select_acceptance_events_for_user as select_repo
from carelog.database.repositories.activation_session_proof import call_accept_verified_invitation
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.call_redeem_invitation import call_redeem_invitation
from carelog.security.acceptance_documents import PRIVACY_ACKNOWLEDGED
from carelog.security.acceptance_documents import TERMS_ACCEPTED
from carelog.security.acceptance_documents import build_document_version
from carelog.security.acceptance_documents import DOCUMENT_REGISTRY_EMPTY
from carelog.security.acceptance_documents import PRODUCTION_DOCUMENT_REGISTRY
from carelog.security.acceptance_events import make_acceptance_event
from carelog.security.acceptance_events import prepare_acceptance_events
from tests.document_support import PINS


def document(document_type, document_id):
    return build_document_version(
        document_id,
        document_type,
        "synthetic-test-version-1",
        datetime(2026, 12, 1, tzinfo=timezone.utc),
        ("SYNTHETIC TEST " + document_type).encode("utf-8"),
        "test-fixture:" + document_id,
        synthetic=True,
    )


class FakeCursor:
    def __init__(self, rows):
        self.rows = list(rows)
        self.calls = []

    def execute(self, query, params=None):
        self.calls.append((query, params))

    def fetchone(self):
        if len(self.rows) == 0:
            return None
        return self.rows.pop(0)

    def fetchall(self):
        rows = self.rows
        self.rows = []
        return rows


def test_terms_and_privacy_acknowledgements_create_separate_events():
    terms_event = make_acceptance_event(11, 23, document(TERMS_ACCEPTED, "terms-test-v1"))
    privacy_event = make_acceptance_event(
        11, 23, document(PRIVACY_ACKNOWLEDGED, "privacy-test-v1")
    )

    assert terms_event.document_type == TERMS_ACCEPTED
    assert terms_event.event_type == TERMS_ACCEPTED
    assert privacy_event.document_type == PRIVACY_ACKNOWLEDGED
    assert privacy_event.event_type == PRIVACY_ACKNOWLEDGED


def test_prepare_acceptance_events_validates_versions_and_builds_two_events():
    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    terms = build_document_version(
        "test-terms-v1", TERMS_ACCEPTED, "test-v1", now - timedelta(days=1),
        b"SYNTHETIC TEST TERMS", "test-fixture:terms", synthetic=True
    )
    privacy = build_document_version(
        "test-privacy-v1", PRIVACY_ACKNOWLEDGED, "test-v1", now - timedelta(days=1),
        b"SYNTHETIC TEST PRIVACY NOTICE", "test-fixture:privacy", synthetic=True
    )
    supplied = {
        TERMS_ACCEPTED: terms.document_id,
        PRIVACY_ACKNOWLEDGED: privacy.document_id,
    }

    events = prepare_acceptance_events(
        11, 23, supplied, now, False, {terms.document_id: terms, privacy.document_id: privacy}
    )

    assert events[0].event_type == TERMS_ACCEPTED
    assert events[1].event_type == PRIVACY_ACKNOWLEDGED
    assert events[0].user_id == events[1].user_id == 11
    assert events[0].invitation_id == events[1].invitation_id == 23


def test_prepare_acceptance_events_fails_closed_for_empty_production_registry():
    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    supplied = {
        TERMS_ACCEPTED: "test-terms-v1",
        PRIVACY_ACKNOWLEDGED: "test-privacy-v1",
    }

    with pytest.raises(ValueError, match=DOCUMENT_REGISTRY_EMPTY):
        prepare_acceptance_events(
            11, 23, supplied, now, True, PRODUCTION_DOCUMENT_REGISTRY
        )


@pytest.mark.parametrize("user_id,invitation_id", [(None, 1), (0, 1), (True, 1), (1, 0)])
def test_invalid_identity_binding_is_rejected(user_id, invitation_id):
    with pytest.raises(ValueError):
        make_acceptance_event(user_id, invitation_id, document(TERMS_ACCEPTED, "terms-v1"))


def test_invalid_document_hash_is_rejected():
    invalid = document(TERMS_ACCEPTED, "terms-v1")
    object.__setattr__(invalid, "content_sha256", "0" * 64)

    with pytest.raises(ValueError):
        make_acceptance_event(11, 23, invalid)


def test_candidate_migration_is_not_registered():
    from carelog.database import postgres_migrate

    upgrades = []
    for version, table, upgrade in postgres_migrate.MIGRATIONS:
        upgrades.append(upgrade)
    assert acceptance_history_candidate.upgrade not in upgrades


def test_candidate_schema_is_append_only_and_engine_migration_is_unregistered():
    cursor = FakeCursor([])

    acceptance_history_candidate.upgrade(cursor)

    assert len(cursor.calls) == 1
    query = cursor.calls[0][0]
    assert "CREATE TABLE account_document_events" in query
    assert "GENERATED BY DEFAULT AS IDENTITY" in query
    assert "REFERENCES users(id) ON DELETE RESTRICT" in query
    assert "REFERENCES invitations(id) ON DELETE RESTRICT" in query
    assert "UNIQUE (invitation_id, document_type, event_type)" in query
    assert "terms_accepted" in query
    assert "privacy_acknowledged" in query
    assert "translate(document_sha256" in query
    assert "UPDATE SET" not in query.upper()
    assert "DELETE FROM" not in query.upper()


def test_insert_is_parameterized_append_only_and_idempotent(monkeypatch):
    event = make_acceptance_event(11, 23, document(TERMS_ACCEPTED, "terms-v1"))
    cursor = FakeCursor([(91,)])
    calls = []

    def execute(cursor_arg, query, params):
        calls.append((query, params))
        cursor_arg.execute(query, params)

    monkeypatch.setattr(insert_repo, "execute_auth_statement", execute)

    event_id = insert_repo.insert_acceptance_event(cursor, event)

    assert event_id == 91
    query, params = calls[0]
    assert "INSERT INTO account_document_events" in query
    assert "ON CONFLICT (invitation_id, document_type, event_type) DO NOTHING" in query
    assert "UPDATE" not in query.upper()
    assert "DELETE" not in query.upper()
    assert params == (
        event.user_id,
        event.invitation_id,
        event.document_type,
        event.document_version_id,
        event.document_sha256,
        event.event_type,
    )


def test_exact_duplicate_returns_original_id(monkeypatch):
    event = make_acceptance_event(11, 23, document(TERMS_ACCEPTED, "terms-v1"))
    cursor = FakeCursor(
        [
            None,
            (91, event.user_id, event.document_version_id, event.document_sha256),
        ]
    )

    def execute(cursor_arg, query, params):
        cursor_arg.execute(query, params)

    monkeypatch.setattr(insert_repo, "execute_auth_statement", execute)

    assert insert_repo.insert_acceptance_event(cursor, event) == 91
    assert len(cursor.calls) == 2


def test_reused_idempotency_key_with_different_data_fails(monkeypatch):
    event = make_acceptance_event(11, 23, document(TERMS_ACCEPTED, "terms-v1"))
    cursor = FakeCursor([None, (91, 11, "terms-v0", event.document_sha256)])

    def execute(cursor_arg, query, params):
        cursor_arg.execute(query, params)

    monkeypatch.setattr(insert_repo, "execute_auth_statement", execute)

    with pytest.raises(ValueError, match="conflict"):
        insert_repo.insert_acceptance_event(cursor, event)


def test_history_query_is_scoped_to_user_id(monkeypatch):
    cursor = FakeCursor([])
    calls = []

    def execute(cursor_arg, query, params):
        calls.append((query, params))
        cursor_arg.execute(query, params)

    monkeypatch.setattr(select_repo, "execute_auth_statement", execute)

    assert select_repo.select_acceptance_events_for_user(cursor, 11) == []
    query, params = calls[0]
    assert "WHERE user_id = %s" in query
    assert params == (11,)


def test_user_history_rejects_invalid_id_before_query():
    cursor = FakeCursor([])

    with pytest.raises(ValueError):
        select_repo.select_acceptance_events_for_user(cursor, True)
    assert cursor.calls == []

@pytest.mark.parametrize("row", [None, (-1,), (0,), (True,), (1, 2), ("1",)])
@pytest.mark.parametrize("decision", ["redeem", "accept"])
def test_invalid_document_decision_never_authorizes_a_commit(row, decision):
    cursor = FakeCursor([row])
    with pytest.raises(AuthStatementError) as raised:
        if decision == "redeem":
            call_redeem_invitation(cursor, b"i" * 32, "Test", "verifier", b"p" * 32, 60, PINS)
        else:
            call_accept_verified_invitation(cursor, b"i" * 32, 11, b"s" * 32, PINS)
    assert raised.value.sqlstate is None
    assert len(cursor.calls) == 1
    query, parameters = cursor.calls[0]
    assert decision + "_documented_invitation(" in query
    assert parameters[-4:] == PINS
