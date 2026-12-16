"""F32 (C-17): the capacity slot is taken without SKIP LOCKED.

Unit tests with a fake cursor; no database. The PostgreSQL behaviour under
concurrency is covered by tests/test_rate_limit_store.py, the Aurora DSQL
behaviour by probe T-CON-04.
"""

from datetime import datetime
from datetime import timedelta
from datetime import timezone

import psycopg
import pytest

from carelog.database.repositories import acquire_capacity_slot as module
from carelog.database.repositories.acquire_capacity_slot import acquire_capacity_slot
from carelog.database.repositories.auth_statement import AuthStatementError

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
EXPIRES = NOW + timedelta(seconds=30)
LEASE = b"L" * 16
POOL = "password_login"


class FakeCursor:
    # free: the slot numbers that the first SELECT returns.
    # taken: slot numbers whose UPDATE matches no row (a concurrent writer
    # took them after the read).
    def __init__(self, free, taken=(), fail_update=False):
        self.free = list(free)
        self.taken = set(taken)
        self.fail_update = fail_update
        self.statements = []
        self.updated = []
        self._rows = []

    def execute(self, query, params):
        self.statements.append((query, params))
        text = " ".join(query.split())
        if text.startswith("SELECT slot_number"):
            rows = []
            for slot in self.free:
                rows.append((slot,))
            self._rows = rows
            return
        if text.startswith("UPDATE auth_capacity_slots"):
            if self.fail_update:
                raise psycopg.errors.SerializationFailure("conflict")
            slot = params[4]
            self.updated.append(slot)
            if slot in self.taken:
                self._rows = []
            else:
                self._rows = [(slot,)]
            return
        raise AssertionError("unexpected statement")

    def fetchall(self):
        return self._rows

    def fetchone(self):
        if len(self._rows) == 0:
            return None
        return self._rows[0]


def first_index(upper):
    return 0


def last_index(upper):
    return upper - 1


def test_no_statement_uses_skip_locked_or_nowait():
    cursor = FakeCursor([1, 2, 3])
    acquire_capacity_slot(cursor, POOL, 3, LEASE, NOW, EXPIRES)
    for query, params in cursor.statements:
        upper = query.upper()
        assert "SKIP LOCKED" not in upper
        assert "NOWAIT" not in upper
        assert "FOR UPDATE" not in upper


def test_takes_the_randomly_chosen_free_slot(monkeypatch):
    monkeypatch.setattr(module.secrets, "randbelow", last_index)
    cursor = FakeCursor([1, 2, 3])
    assert acquire_capacity_slot(cursor, POOL, 3, LEASE, NOW, EXPIRES) == 3
    assert cursor.updated == [3]


def test_the_choice_comes_from_secrets(monkeypatch):
    calls = []

    def recording(upper):
        calls.append(upper)
        return 0

    monkeypatch.setattr(module.secrets, "randbelow", recording)
    cursor = FakeCursor([4, 7])
    assert acquire_capacity_slot(cursor, POOL, 8, LEASE, NOW, EXPIRES) == 4
    assert calls == [2]


def test_a_slot_taken_after_the_read_moves_to_the_next_candidate(monkeypatch):
    monkeypatch.setattr(module.secrets, "randbelow", first_index)
    cursor = FakeCursor([1, 2, 3], taken={1, 2})
    assert acquire_capacity_slot(cursor, POOL, 3, LEASE, NOW, EXPIRES) == 3
    assert cursor.updated == [1, 2, 3]


def test_every_candidate_taken_is_capacity_full_and_bounded(monkeypatch):
    monkeypatch.setattr(module.secrets, "randbelow", first_index)
    cursor = FakeCursor([1, 2, 3], taken={1, 2, 3})
    assert acquire_capacity_slot(cursor, POOL, 3, LEASE, NOW, EXPIRES) is None
    # One read and one UPDATE per candidate, never more.
    assert len(cursor.statements) == 4
    assert cursor.updated == [1, 2, 3]


def test_no_free_slot_sends_no_update():
    cursor = FakeCursor([])
    assert acquire_capacity_slot(cursor, POOL, 3, LEASE, NOW, EXPIRES) is None
    assert len(cursor.statements) == 1


def test_every_update_checks_again_that_the_slot_is_free(monkeypatch):
    monkeypatch.setattr(module.secrets, "randbelow", first_index)
    cursor = FakeCursor([2])
    acquire_capacity_slot(cursor, POOL, 5, LEASE, NOW, EXPIRES)
    query, params = cursor.statements[1]
    text = " ".join(query.split())
    assert "AND slot_number = %s" in text
    assert "AND slot_number <= %s" in text
    assert "AND (lease_id IS NULL OR expires_at <= %s)" in text
    assert params == (LEASE, NOW, EXPIRES, POOL, 2, 5, NOW)


def test_the_read_is_limited_to_the_pool_size():
    cursor = FakeCursor([1])
    acquire_capacity_slot(cursor, POOL, 6, LEASE, NOW, EXPIRES)
    query, params = cursor.statements[0]
    assert "LIMIT %s" in query
    assert params == (POOL, 6, NOW, 6)


def test_a_conflict_of_the_update_is_raised_not_hidden(monkeypatch):
    # Aurora DSQL and PostgreSQL report a write conflict as 40001. It must
    # reach the store as an error (a certain rollback), never as a slot.
    monkeypatch.setattr(module.secrets, "randbelow", first_index)
    cursor = FakeCursor([1, 2], fail_update=True)
    with pytest.raises(AuthStatementError) as error:
        acquire_capacity_slot(cursor, POOL, 2, LEASE, NOW, EXPIRES)
    assert error.value.sqlstate == "40001"
    assert cursor.updated == []
