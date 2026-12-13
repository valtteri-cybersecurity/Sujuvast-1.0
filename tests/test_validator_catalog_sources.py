"""DSQL-LIVE-03R: validator queries that work on both engines and fail closed.

Unit tests with a fake cursor; no database. The checks against a real
PostgreSQL server run in the existing permission tests.
"""

import pytest

from carelog.database import postgres_permissions


class FakeCursor:
    # Answers each statement with the next prepared row list
    def __init__(self, answers):
        self.answers = list(answers)
        self.statements = []
        self._rows = []

    def execute(self, query, parameters=()):
        self.statements.append((" ".join(query.split()), parameters))
        self._rows = self.answers.pop(0)

    def fetchall(self):
        return self._rows

    def fetchone(self):
        if len(self._rows) == 0:
            return None
        return self._rows[0]


def test_sequences_come_from_pg_class_not_from_pg_sequences():
    query = " ".join(postgres_permissions.SEQUENCES_QUERY.split())
    assert "pg_sequences" not in query
    assert "FROM pg_class AS c" in query
    assert "c.relkind = 'S'" in query
    assert "n.nspname = 'public'" in query


def test_no_membership_passes_when_every_role_answers_false():
    cursor = FakeCursor([[("carelog_auth", False, False), ("postgres", False, False)]])
    postgres_permissions.check_no_role_membership(cursor, "carelog_mfa", "Runtime account")


@pytest.mark.parametrize("member_of, has_member", [(True, False), (False, True), (None, False), (False, None)])
def test_a_membership_or_an_unknown_answer_is_refused(member_of, has_member):
    cursor = FakeCursor([[("carelog_auth", member_of, has_member)]])
    with pytest.raises(RuntimeError) as raised:
        postgres_permissions.check_no_role_membership(cursor, "carelog_mfa", "Runtime account")
    assert "role membership" in str(raised.value)


def test_an_empty_role_catalog_is_refused():
    cursor = FakeCursor([[]])
    with pytest.raises(RuntimeError) as raised:
        postgres_permissions.check_no_role_membership(cursor, "carelog_mfa", "Runtime account")
    assert "role catalog is empty" in str(raised.value)


def test_the_function_catalog_must_show_the_v024_functions():
    complete = []
    for function in postgres_permissions.V024_DEFINER_FUNCTIONS:
        complete.append(function)
    postgres_permissions.check_function_catalog_is_visible(FakeCursor([complete]), "Runtime account")


def test_a_function_catalog_that_hides_a_v024_function_is_refused():
    partial = [postgres_permissions.V024_DEFINER_FUNCTIONS[0]]
    with pytest.raises(RuntimeError) as raised:
        postgres_permissions.check_function_catalog_is_visible(FakeCursor([partial]), "Runtime account")
    assert "function catalog is incomplete" in str(raised.value)


def test_an_empty_function_catalog_is_refused():
    with pytest.raises(RuntimeError):
        postgres_permissions.check_function_catalog_is_visible(FakeCursor([[]]), "Runtime account")


def schema_exists(cursor):
    return True


def test_no_other_definer_function_is_trusted_from_a_hidden_catalog(monkeypatch):
    # The schema exists, but pg_proc shows none of its functions: the empty
    # answer of the absence check must not be reached.
    monkeypatch.setattr(postgres_permissions, "definer_schema_exists", schema_exists)
    cursor = FakeCursor([[], []])
    with pytest.raises(RuntimeError):
        postgres_permissions.check_other_definer_functions(cursor, "carelog_mfa", "Runtime account")
    assert len(cursor.statements) == 1
