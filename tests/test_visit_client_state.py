from unittest.mock import Mock

import pytest

from carelog.database.repositories.select_visit_client_state import (
    select_visit_client_state,
)
from carelog.profiles.errors import ProfileDeniedError
from carelog.profiles.profile_types import ProfileType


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
