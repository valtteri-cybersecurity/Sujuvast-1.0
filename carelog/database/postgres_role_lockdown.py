"""Close and reopen a compromised runtime account (SEC-V1-04D-R4, F-04D-8).

PostgreSQL lets every role change its own password, so a stolen runtime
credential cannot be made harmless by a privilege. An administrator closes
the account instead: no new login (ALTER ROLE ... NOLOGIN), every open session
terminated (its transaction rolls back and its locks are released), then the
secret is rotated and the checks of install.sh are run again
(docs/security/account-lifecycle.md, section 20.6.1).

This module is for that administrator procedure only. It opens no
connection, reads no environment variable and never handles a password: the
caller passes an autocommit connection of a superuser. Nothing in the
application (carelog/api, carelog/services, carelog/security,
carelog/config) imports it; a static test keeps it that way. A runtime
account never gets superuser or pg_signal_backend for it.

ALTER ROLE ... NOLOGIN, CONNECTION LIMIT 0 and a new password all affect only
NEW connections, so the sessions are terminated as well. The account can
hold its own pg_authid row in an open transaction (an uncommitted ALTER ROLE
of itself), so the ALTER ROLE runs with a short lock_timeout and is retried
after the sessions were terminated again.
"""

import psycopg
from psycopg import sql

LOCKDOWN_LOCK_TIMEOUT_MS = 3000
LOCKDOWN_TERMINATE_WAIT_MS = 5000
LOCKDOWN_ATTEMPTS = 5


def list_role_sessions(cursor, role_user):
    # The sessions of the account in every database, without the query text
    # (it could hold data). Excludes the caller's own session.
    cursor.execute("""
        SELECT pid, state, backend_start, xact_start, wait_event_type,
               client_addr, datname
        FROM pg_stat_activity
        WHERE usename = %s
          AND pid <> pg_backend_pid()
        ORDER BY pid
    """, (role_user,))

    return cursor.fetchall()


def terminate_role_sessions(cursor, role_user):
    # Terminates every session of the account and waits up to
    # LOCKDOWN_TERMINATE_WAIT_MS for each to end. Returns how many ended.
    cursor.execute("""
        SELECT COUNT(*) FILTER (WHERE pg_terminate_backend(pid, %s))
        FROM pg_stat_activity
        WHERE usename = %s
          AND pid <> pg_backend_pid()
    """, (LOCKDOWN_TERMINATE_WAIT_MS, role_user))

    return cursor.fetchone()[0]


def count_prepared_transactions(cursor, role_user):
    # A prepared transaction keeps its locks without a session. The
    # installation checks require max_prepared_transactions = 0; this is
    # the evidence for the incident record.
    cursor.execute("""
        SELECT COUNT(*)
        FROM pg_prepared_xacts AS x
        WHERE x.owner = %s
    """, (role_user,))

    return cursor.fetchone()[0]


def _require_administrator(connection, role_user):
    # The caller must be a superuser on an autocommit connection, and the
    # target an existing account that is neither the caller nor a superuser.
    if connection.autocommit is not True:
        raise RuntimeError("An autocommit administrator connection is required")

    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT r.rolsuper
            FROM pg_roles AS r
            WHERE r.rolname = current_user
        """)
        caller = cursor.fetchone()

        if caller is None or caller[0] is not True:
            raise RuntimeError("An administrator connection is required")

        cursor.execute("""
            SELECT r.rolsuper, r.rolname = current_user
            FROM pg_roles AS r
            WHERE r.rolname = %s
        """, (role_user,))
        target = cursor.fetchone()

    if target is None:
        raise RuntimeError("Role cannot be locked by this procedure")

    if target[0] is not False or target[1] is not False:
        raise RuntimeError("Role cannot be locked by this procedure")


def _require_runtime_shape(connection, role_user):
    # Only an account with the shape of a runtime account may be opened
    # again: no membership in either direction, no owned database and no
    # owned object in this database. The definer role (NOLOGIN by design,
    # the owner of the definer functions) and the migration account (the
    # owner of the tables) are refused, so the procedure never gives a login
    # to a role that must not have one. Object ownership is seen only in the
    # connected database: call it connected to the CareLog database.
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT
                (SELECT COUNT(*) FROM pg_auth_members AS m
                 WHERE m.member = r.oid OR m.roleid = r.oid),
                (SELECT COUNT(*) FROM pg_database WHERE datdba = r.oid),
                (SELECT COUNT(*) FROM pg_class WHERE relowner = r.oid),
                (SELECT COUNT(*) FROM pg_proc WHERE proowner = r.oid),
                (SELECT COUNT(*) FROM pg_namespace WHERE nspowner = r.oid)
            FROM pg_roles AS r
            WHERE r.rolname = %s
        """, (role_user,))
        counts = cursor.fetchone()

    if counts is None:
        raise RuntimeError("Role cannot be opened by this procedure")

    for count in counts:
        if count != 0:
            raise RuntimeError("Role cannot be opened by this procedure")


def _is_retryable_lock_error(error):
    # A lock wait over the bound, a deadlock, or a concurrent update of the
    # role row ("tuple concurrently updated", an internal error) is retried.
    # Any other error stops the procedure at once.
    if isinstance(error, psycopg.errors.LockNotAvailable):
        return True

    if isinstance(error, psycopg.errors.DeadlockDetected):
        return True

    if isinstance(error, psycopg.errors.InternalError_):
        return True

    return False


def block_role_logins(connection, role_user):
    """Make the account unable to log in and end all of its sessions.

    Returns {"terminated": n, "prepared_transactions": k}. Raises
    RuntimeError with a fixed text when it cannot finish; the caller then
    follows the manual steps of the runbook.
    """
    _require_administrator(connection, role_user)

    statement = sql.SQL("ALTER ROLE {} NOLOGIN").format(sql.Identifier(role_user))
    terminated = 0
    locked = False
    attempt = 0

    while attempt < LOCKDOWN_ATTEMPTS and not locked:
        attempt = attempt + 1

        with connection.cursor() as cursor:
            terminated = terminated + terminate_role_sessions(cursor, role_user)

            try:
                with connection.transaction():
                    cursor.execute(
                        "SELECT set_config('lock_timeout', %s, true)",
                        (str(LOCKDOWN_LOCK_TIMEOUT_MS) + "ms",),
                    )
                    cursor.execute(statement)
                locked = True
            except psycopg.Error as error:
                # A lock wait or a concurrent update of the role row:
                # terminate again and retry. Anything else is not retried.
                if not _is_retryable_lock_error(error):
                    raise RuntimeError(
                        "Role could not be locked. Manual review required"
                    ) from error

                locked = False

    if not locked:
        raise RuntimeError("Role could not be locked. Manual review required")

    # A backend that passed the login check before NOLOGIN was committed may
    # appear in pg_stat_activity only a moment later: terminate until two
    # passes in a row find no session.
    empty_passes = 0
    attempt = 0

    with connection.cursor() as cursor:
        while empty_passes < 2 and attempt < LOCKDOWN_ATTEMPTS:
            attempt = attempt + 1
            terminated = terminated + terminate_role_sessions(cursor, role_user)

            if len(list_role_sessions(cursor, role_user)) == 0:
                empty_passes = empty_passes + 1
            else:
                empty_passes = 0

        if empty_passes < 2:
            raise RuntimeError("Sessions of the role are still open")

        prepared = count_prepared_transactions(cursor, role_user)

    return {"terminated": terminated, "prepared_transactions": prepared}


def allow_role_logins(connection, role_user):
    """Let the account log in again, after the secret was rotated.

    Only for an account closed by block_role_logins: refuses a role with a
    membership or an owned database or object (such as the definer role or
    the migration account), and refuses while the account has a session or
    a prepared transaction. It never sets a password: the administrator
    rotates it with a client-side hash (psql \\password), so it never
    appears in SQL text or a log.
    """
    _require_administrator(connection, role_user)
    _require_runtime_shape(connection, role_user)

    with connection.cursor() as cursor:
        if len(list_role_sessions(cursor, role_user)) != 0:
            raise RuntimeError("Sessions of the role are still open")

        if count_prepared_transactions(cursor, role_user) != 0:
            raise RuntimeError("The role has prepared transactions. Manual review required")

        cursor.execute(
            sql.SQL("ALTER ROLE {} LOGIN").format(sql.Identifier(role_user))
        )
