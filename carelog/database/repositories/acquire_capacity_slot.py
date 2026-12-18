import secrets
from datetime import datetime

from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def acquire_capacity_slot(
    cursor: Cursor,
    pool: str,
    max_slots: int,
    lease_id: bytes,
    now: datetime,
    expires_at: datetime
) -> int | None:

    # Used by the "rate_limit" database capability.
    # Takes one free slot of the pool. A slot is free when it has no lease or
    # its lease has expired. Only the first max_slots slots of the pool are
    # used. If no slot is free, nothing is changed (capacity is full).
    #
    # F32 (C-17): the same on PostgreSQL and Aurora DSQL, without FOR UPDATE
    # SKIP LOCKED, which Aurora DSQL does not support.
    # 1. Read the free slot numbers (at most max_slots). Nothing is locked.
    # 2. Try them in a random order. Each try is ONE conditional UPDATE that
    #    checks again that the slot is free, so two transactions can never
    #    hold the same slot:
    #    - PostgreSQL: an UPDATE of a row that another transaction is
    #      changing waits (bounded by the lock timeout of the transaction),
    #      then checks the condition on the new row and matches no row if
    #      the slot was taken. The next candidate is tried.
    #    - Aurora DSQL: the UPDATE does not wait. Two transactions that take
    #      the same slot conflict at commit; one of them gets SQLSTATE 40001,
    #      a certain rollback, which the store reports as a conflict.
    #    The random order spreads concurrent callers over the free slots,
    #    so fewer of them meet on the same row.
    # 3. When every candidate was taken by others, the capacity is full.
    # The number of statements is bounded by max_slots plus one.
    #
    # A lease that has expired is taken over here. The lease time must be at
    # least as long as the longest time the heavy operation can run, because
    # the database cannot know whether the operation is still running.
    # Returns the slot number, or None if the capacity is full.
    execute_auth_statement(
        cursor,
        """
        SELECT slot_number
        FROM auth_capacity_slots
        WHERE pool = %s
          AND slot_number <= %s
          AND (lease_id IS NULL OR expires_at <= %s)
        ORDER BY slot_number
        LIMIT %s
        """,
        (pool, max_slots, now, max_slots)
    )

    candidates = []
    for row in cursor.fetchall():
        candidates.append(row[0])

    while len(candidates) > 0:
        # secrets: the order must not be predictable, or an attacker could
        # make every caller meet on the same slot.
        index = secrets.randbelow(len(candidates))
        slot_number = candidates.pop(index)

        execute_auth_statement(
            cursor,
            """
            UPDATE auth_capacity_slots
            SET lease_id = %s, leased_at = %s, expires_at = %s
            WHERE pool = %s
              AND slot_number = %s
              AND slot_number <= %s
              AND (lease_id IS NULL OR expires_at <= %s)
            RETURNING slot_number
            """,
            (lease_id, now, expires_at, pool, slot_number, max_slots, now)
        )

        row = cursor.fetchone()

        if row is not None:
            return row[0]

    return None
