from psycopg import Cursor


def reserve_client_id(cursor: Cursor) -> int:
    # A new id of the clients identity, taken before the row exists: the AAD
    # of an alias nickname binds the client id, so it is needed before the
    # encryption. A reserved id that is never inserted is only a gap.
    # Aurora DSQL has no sequences; see alias_storage_candidate.py.
    cursor.execute("SELECT nextval(pg_get_serial_sequence('clients', 'id'))")

    return cursor.fetchone()[0]
