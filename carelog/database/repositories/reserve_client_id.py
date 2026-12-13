from psycopg import Cursor


def reserve_client_id(cursor: Cursor) -> int:
    # A new id of the clients identity, taken before the row exists: the AAD
    # of an alias nickname binds the client id, so it is needed before the
    # encryption. A reserved id that is never inserted is only a gap.
    # Aurora DSQL has BIGINT sequences, and nextval() needs USAGE or UPDATE on
    # the sequence there too; pg_get_serial_sequence is not probed on DSQL.
    # ACTIVATION BLOCKER: the runtime account has no USAGE on any sequence.
    # Agent A's decision (owner approval pending): an explicit permission
    # matrix entry, USAGE on the clients id sequence for the client-writing
    # capability only.
    cursor.execute("SELECT nextval(pg_get_serial_sequence('clients', 'id'))")

    return cursor.fetchone()[0]
