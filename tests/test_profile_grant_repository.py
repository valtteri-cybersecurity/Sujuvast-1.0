"""Fail-closed parsing of operator Profile Grants."""

import pytest

from carelog.database.repositories.profile_grants import load_profile_policy
from carelog.profiles.profile_types import ProfileType


class GrantRows:
    def __init__(self, rows):
        self.rows = rows
        self.parameters = None

    def execute(self, query, parameters):
        self.parameters = parameters

    def fetchall(self):
        return self.rows


def test_missing_grant_allows_no_profile():
    cursor = GrantRows([])
    policy = load_profile_policy(cursor, 23)
    assert policy.organization_id == 23
    assert policy.allowed_profiles == frozenset()
    assert cursor.parameters == (23,)


def test_one_alias_grant_allows_alias_only():
    policy = load_profile_policy(GrantRows([("alias",)]), 23)
    assert policy.allowed_profiles == frozenset({ProfileType.ALIAS})


@pytest.mark.parametrize("rows", [[("person",)], [("unknown",)], [("alias",), ("alias",)]])
def test_invalid_or_duplicate_grant_is_refused(rows):
    with pytest.raises(RuntimeError, match="Invalid organization profile grant"):
        load_profile_policy(GrantRows(rows), 23)
