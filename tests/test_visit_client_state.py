from unittest.mock import Mock

import psycopg
import pytest

from carelog.database.postgres_migrations import alias_storage_candidate
from carelog.database.repositories.select_visit_client_state import (
    select_visit_client_state,
)
from carelog.profiles.errors import ProfileDeniedError
from carelog.profiles.profile_types import ProfileType
from tests.postgres_helpers import insert_client
from tests.postgres_helpers import insert_organization
from tests.postgres_helpers import insert_test_users


@pytest.fixture
def profile_database(migrated_cursor):
    cursor = migrated_cursor
    alias_storage_candidate.upgrade(cursor)

    users = insert_test_users(cursor)
    other_organization_id = insert_organization(cursor, "Other MINI-16 organization")
    person_client_id = insert_client(cursor, users["worker"])
    other_client_id = insert_client(
        cursor, users["worker"], other_organization_id
    )
    cursor.execute(
        """
        INSERT INTO clients (
            organization_id, created_by_user_id, profile_type,
            nickname_revision, nickname_aad_version, nickname_dek_id,
            nickname_provider_id, nickname_kek_id, nickname_kek_version,
            nickname_wrapped_key, nickname_payload, alias_lookup_digest
        ) VALUES (
            %s, %s, 'alias', 1, 2, %s, 'provider', 'kek', 1,
            %s, %s, %s
        ) RETURNING id
        """,
        (
            users.organization_id,
            users["worker"],
            bytes(range(16)),
            b"wrapped",
            bytes(range(35)),
            bytes(range(32)),
        ),
    )
    alias_client_id = cursor.fetchone()[0]

    return (
        cursor,
        users.organization_id,
        person_client_id,
        alias_client_id,
        other_client_id,
    )


@pytest.mark.parametrize("for_update", [False, True])
@pytest.mark.parametrize("profile", [ProfileType.ALIAS, ProfileType.PERSON])
def test_select_client_state(profile, for_update):
    cursor = Mock()
    cursor.fetchone.return_value = (profile.value, None)

    assert select_visit_client_state(
        cursor, 7, 42, for_update
    ) == {
        "profile_type": profile,
        "archived_at": None,
    }

    cursor.execute.assert_called_once()
    sql, params = cursor.execute.call_args.args

    expected = (
        "SELECT profile_type, archived_at FROM clients "
        "WHERE id = %s AND organization_id = %s"
    )

    if for_update:
        expected += " FOR UPDATE"

    assert " ".join(sql.split()) == expected
    assert params == (42, 7)


@pytest.mark.parametrize(
    "profile", [None, "", "unknown", "Alias", "company", 1]
)
def test_unknown_profile_is_refused(profile):
    cursor = Mock()
    cursor.fetchone.return_value = (profile, None)

    with pytest.raises(ProfileDeniedError):
        select_visit_client_state(cursor, 7, 42)


def test_missing_client():
    cursor = Mock()
    cursor.fetchone.return_value = None

    assert select_visit_client_state(cursor, 7, 42) is None


def test_database_failure_is_not_hidden():
    cursor = Mock()
    cursor.execute.side_effect = RuntimeError("Database failure")

    with pytest.raises(RuntimeError, match="Database failure"):
        select_visit_client_state(cursor, 7, 42)


def test_postgres_identifies_alias_profile(profile_database):
    cursor, organization_id, _, alias_client_id, _ = profile_database

    assert select_visit_client_state(
        cursor, organization_id, alias_client_id
    ) == {
        "profile_type": ProfileType.ALIAS,
        "archived_at": None,
    }


def test_postgres_identifies_business_profile(profile_database):
    cursor, organization_id, person_client_id, _, _ = profile_database

    assert select_visit_client_state(
        cursor, organization_id, person_client_id
    ) == {
        "profile_type": ProfileType.PERSON,
        "archived_at": None,
    }


def test_postgres_returns_archived_client_state(profile_database):
    cursor, organization_id, _, alias_client_id, _ = profile_database
    cursor.execute(
        "UPDATE clients SET archived_at = CURRENT_TIMESTAMP WHERE id = %s "
        "RETURNING archived_at",
        (alias_client_id,),
    )
    archived_at = cursor.fetchone()[0]

    assert select_visit_client_state(
        cursor, organization_id, alias_client_id
    ) == {
        "profile_type": ProfileType.ALIAS,
        "archived_at": archived_at,
    }


def test_postgres_does_not_find_client_of_another_organization(profile_database):
    cursor, organization_id, _, _, other_client_id = profile_database

    assert select_visit_client_state(
        cursor, organization_id, other_client_id
    ) is None


def test_postgres_missing_profile_schema_fails_without_default_profile(
    migrated_cursor,
):
    with migrated_cursor.connection.transaction(force_rollback=True):
        migrated_cursor.execute("ALTER TABLE clients DROP COLUMN profile_type")
        with pytest.raises(psycopg.errors.UndefinedColumn):
            select_visit_client_state(migrated_cursor, 1, 1)


def test_postgres_reads_only_minimal_client_state(profile_database):
    cursor, organization_id, person_client_id, _, _ = profile_database

    select_visit_client_state(cursor, organization_id, person_client_id)

    selected_columns = []
    for column in cursor.description:
        selected_columns.append(column.name)
    assert selected_columns == ["profile_type", "archived_at"]
