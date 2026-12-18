from psycopg import Cursor


def reserve_client_id(cursor: Cursor) -> int:
    # A new id of the clients identity, taken before the row exists: the AAD
    # of an alias nickname binds the client id, so it is needed before the
    # encryption. A reserved id that is never inserted is only a gap.
    # Aurora DSQL has BIGINT sequences, and nextval() needs USAGE or UPDATE on
    # the sequence there too. The baseline pins this name and its validator
    # requires USAGE on this sequence only, never UPDATE/setval. The same
    # name is used by the PostgreSQL identity and the Profile ACL candidate.
    cursor.execute("SELECT nextval('public.clients_id_seq'::regclass)")

    row = cursor.fetchone()
    # Customer API paths and service checks use the signed 32-bit ID range.
    # DSQL's identity sequence is BIGINT, so refuse exhaustion past the range
    # the application can safely address instead of creating an unusable row.
    if (
        row is None
        or type(row[0]) is not int
        or row[0] < 1
        or row[0] > 2147483647
    ):
        raise RuntimeError("Invalid reserved client identity")
    return row[0]
