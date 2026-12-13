# RECEIPT-02: SQL of the receipt storage (expenses with the v028 columns and
# expense_attachments). No commit here: the service runs every function in
# its own protected transaction.
#
# Rules of every statement (R5, N1, N4):
#   - organization_id and the owner (expenses.user_id) are always in the
#     WHERE clause of a receipt, so another organization's or another
#     worker's row is never read or changed (IDOR).
#   - a deleted receipt (deleted_at) is never listed, summed or changed.
#   - an attachment is read only together with its receipt: same
#     organization, same receipt id.
#   - updated_at is written explicitly (Aurora DSQL has no triggers), and
#     revision is always written (it is nullable on DSQL, R3).
#   - only Aurora DSQL-safe SQL: no SKIP LOCKED, NOWAIT, advisory locks or
#     SET TRANSACTION (S11); bounded batches.

from psycopg import Cursor, sql


UTC_NOW_SQL = "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')"

RECEIPT_COLUMNS = """
    e.id,
    e.expense_date,
    e.amount,
    e.category,
    e.cost_class,
    e.visit_id,
    e.client_id,
    v.client_id,
    e.current_attachment_id,
    e.revision,
    e.details_aad_version,
    e.details_dek_id,
    e.details_provider_id,
    e.details_kek_id,
    e.details_kek_version,
    e.details_wrapped_key,
    e.details_payload,
    e.updated_at
"""

# The visit is joined only within the organization of the receipt
RECEIPT_FROM = """
    FROM expenses AS e
    LEFT JOIN visits AS v
      ON v.organization_id = e.organization_id
     AND v.id = e.visit_id
"""

RECEIPT_OWNER_FILTER = """
    WHERE e.organization_id = %s
      AND e.user_id = %s
      AND e.deleted_at IS NULL
"""

# Columns that update_receipt_fields may change
UPDATABLE_FIELDS = ("expense_date", "amount", "category", "cost_class")


def receipt_from_row(row) -> dict:
    # The client of a receipt: its own client_id, or the client of its visit
    client_id = row[6]
    if client_id is None:
        client_id = row[7]

    details = None
    if row[16] is not None:
        details = {
            "aad_version": row[10],
            "dek_id": bytes(row[11]),
            "provider_id": row[12],
            "kek_id": row[13],
            "kek_version": row[14],
            "wrapped_key": bytes(row[15]),
            "payload": bytes(row[16]),
        }

    return {
        "id": row[0],
        "expense_date": row[1],
        "amount": row[2],
        "category": row[3],
        "cost_class": row[4],
        "visit_id": row[5],
        "own_client_id": row[6],
        "client_id": client_id,
        "current_attachment_id": row[8],
        "revision": row[9],
        "details_envelope": details,
        "updated_at": row[17],
    }


def select_receipt_id_by_idempotency_key(cursor: Cursor, organization_id: int, user_id: int,
                                         idempotency_key) -> int | None:
    # Deleted receipts count too: a key is never used twice.
    cursor.execute(
        """
        SELECT id FROM expenses
        WHERE organization_id = %s
          AND created_by_user_id = %s
          AND idempotency_key = %s
        """,
        (organization_id, user_id, idempotency_key),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return row[0]


def insert_receipt(cursor: Cursor, organization_id: int, user_id: int, expense_date, amount,
                   category: str, cost_class, visit_id, client_id, idempotency_key) -> int | None:
    # Returns the new id, or None when the idempotency key already exists.
    # The owner and the creator are the same user (R5).
    cursor.execute(
        """
        INSERT INTO expenses (
            organization_id, expense_date, amount, category, cost_class,
            visit_id, client_id, idempotency_key, revision,
            user_id, created_by_user_id
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 1, %s, %s)
        ON CONFLICT (organization_id, created_by_user_id, idempotency_key) DO NOTHING
        RETURNING id
        """,
        (organization_id, expense_date, amount, category, cost_class,
         visit_id, client_id, idempotency_key, user_id, user_id),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return row[0]


def select_receipt(cursor: Cursor, organization_id: int, user_id: int, expense_id: int,
                   for_update: bool = False) -> dict | None:
    statement = "SELECT " + RECEIPT_COLUMNS + RECEIPT_FROM + RECEIPT_OWNER_FILTER + " AND e.id = %s"
    if for_update:
        statement = statement + " FOR UPDATE OF e"
    cursor.execute(statement, (organization_id, user_id, expense_id))
    row = cursor.fetchone()
    if row is None:
        return None
    return receipt_from_row(row)


def write_receipt_details(cursor: Cursor, organization_id: int, user_id: int, expense_id: int,
                          expected_revision: int, new_revision: int, sealed) -> bool:
    # sealed: the details_* column values, or None to remove them. The
    # details were sealed against new_revision; the row must still have
    # expected_revision.
    values = (None, None, None, None, None, None, None)
    if sealed is not None:
        values = (
            sealed["aad_version"],
            sealed["dek_id"],
            sealed["provider_id"],
            sealed["kek_id"],
            sealed["kek_version"],
            sealed["wrapped_key"],
            sealed["payload"],
        )
    cursor.execute(
        """
        UPDATE expenses
        SET details_aad_version = %s,
            details_dek_id = %s,
            details_provider_id = %s,
            details_kek_id = %s,
            details_kek_version = %s,
            details_wrapped_key = %s,
            details_payload = %s,
            revision = %s,
            updated_by_user_id = %s,
            updated_at = """ + UTC_NOW_SQL + """
        WHERE organization_id = %s
          AND user_id = %s
          AND id = %s
          AND deleted_at IS NULL
          AND revision = %s
        """,
        values + (new_revision, user_id, organization_id, user_id, expense_id, expected_revision),
    )
    return cursor.rowcount == 1


def update_receipt_fields(cursor: Cursor, organization_id: int, user_id: int, expense_id: int,
                          changes: dict) -> bool:
    assignments = []
    values = []
    for name in UPDATABLE_FIELDS:
        if name in changes:
            assignments.append(sql.SQL("{} = %s").format(sql.Identifier(name)))
            values.append(changes[name])
    if len(assignments) == 0:
        return True

    assignments.append(sql.SQL("updated_by_user_id = %s"))
    values.append(user_id)
    statement = sql.SQL(
        "UPDATE expenses SET {}, updated_at = " + UTC_NOW_SQL + " "
        "WHERE organization_id = %s AND user_id = %s AND id = %s AND deleted_at IS NULL"
    ).format(sql.SQL(", ").join(assignments))
    values.append(organization_id)
    values.append(user_id)
    values.append(expense_id)
    cursor.execute(statement, values)
    return cursor.rowcount == 1


def set_receipt_link(cursor: Cursor, organization_id: int, user_id: int, expense_id: int,
                     visit_id, client_id) -> bool:
    # visit_id and client_id are written together, so the single-client
    # rule (one of them is NULL) holds in every state.
    cursor.execute(
        """
        UPDATE expenses
        SET visit_id = %s,
            client_id = %s,
            updated_by_user_id = %s,
            updated_at = """ + UTC_NOW_SQL + """
        WHERE organization_id = %s
          AND user_id = %s
          AND id = %s
          AND deleted_at IS NULL
        """,
        (visit_id, client_id, user_id, organization_id, user_id, expense_id),
    )
    return cursor.rowcount == 1


def soft_delete_receipt(cursor: Cursor, organization_id: int, user_id: int,
                        expense_id: int) -> bool:
    cursor.execute(
        """
        UPDATE expenses
        SET deleted_at = """ + UTC_NOW_SQL + """,
            updated_by_user_id = %s,
            updated_at = """ + UTC_NOW_SQL + """
        WHERE organization_id = %s
          AND user_id = %s
          AND id = %s
          AND deleted_at IS NULL
        """,
        (user_id, organization_id, user_id, expense_id),
    )
    return cursor.rowcount == 1


# The receipt list


def build_list_filter(organization_id: int, user_id: int, filters: dict):
    # Returns (where text, values) for the list and its totals. Every part
    # is a fixed text; the values are parameters.
    parts = [RECEIPT_OWNER_FILTER]
    values = [organization_id, user_id]

    if filters.get("client_id") is not None:
        parts.append(" AND (e.client_id = %s OR v.client_id = %s)")
        values.append(filters["client_id"])
        values.append(filters["client_id"])
    if filters.get("no_client") is True:
        parts.append(" AND e.client_id IS NULL AND e.visit_id IS NULL")
    if filters.get("visit_id") is not None:
        parts.append(" AND e.visit_id = %s")
        values.append(filters["visit_id"])
    if filters.get("date_from") is not None:
        parts.append(" AND e.expense_date >= %s")
        values.append(filters["date_from"])
    if filters.get("date_to") is not None:
        parts.append(" AND e.expense_date <= %s")
        values.append(filters["date_to"])
    if filters.get("category") is not None:
        parts.append(" AND e.category = %s")
        values.append(filters["category"])
    if filters.get("cost_class") is not None:
        parts.append(" AND e.cost_class = %s")
        values.append(filters["cost_class"])

    return "".join(parts), values


def select_receipt_page(cursor: Cursor, organization_id: int, user_id: int, filters: dict,
                        after, limit: int) -> list[dict]:
    # Keyset page, newest first: (expense_date, id) descending. after is the
    # (expense_date, id) of the last row of the previous page, or None.
    where, values = build_list_filter(organization_id, user_id, filters)
    statement = "SELECT " + RECEIPT_COLUMNS + RECEIPT_FROM + where
    if after is not None:
        statement = statement + " AND (e.expense_date, e.id) < (%s, %s)"
        values.append(after[0])
        values.append(after[1])
    statement = statement + " ORDER BY e.expense_date DESC, e.id DESC LIMIT %s"
    values.append(limit)
    cursor.execute(statement, values)
    receipts = []
    for row in cursor.fetchall():
        receipts.append(receipt_from_row(row))
    return receipts


def select_receipt_totals(cursor: Cursor, organization_id: int, user_id: int,
                          filters: dict) -> dict:
    # Count and exact sums of the whole filter, never of one page only.
    # Customer purchases and own company costs are summed separately.
    where, values = build_list_filter(organization_id, user_id, filters)
    cursor.execute(
        "SELECT count(*), "
        "COALESCE(sum(e.amount), 0), "
        "COALESCE(sum(CASE WHEN e.category = 'customer' THEN e.amount ELSE 0 END), 0), "
        "COALESCE(sum(CASE WHEN e.category = 'company' THEN e.amount ELSE 0 END), 0) "
        + RECEIPT_FROM + where,
        values,
    )
    row = cursor.fetchone()
    return {"count": row[0], "sum": row[1], "customer_sum": row[2], "company_sum": row[3]}


# Attachments


def insert_pending_attachment(cursor: Cursor, organization_id: int, expense_id: int,
                              user_id: int, storage_key: str, content_type_code: int,
                              plaintext_size: int) -> int:
    # The id comes from the IDENTITY default (no sequence privilege). It is
    # the revision of the file's AAD, so the envelope is written later by
    # complete_attachment, while the row is still pending.
    cursor.execute(
        """
        INSERT INTO expense_attachments (
            organization_id, expense_id, created_by_user_id, storage_key,
            content_type_code, plaintext_size, state
        )
        VALUES (%s, %s, %s, %s, %s, %s, 'pending')
        RETURNING id
        """,
        (organization_id, expense_id, user_id, storage_key, content_type_code, plaintext_size),
    )
    return cursor.fetchone()[0]


def complete_attachment(cursor: Cursor, organization_id: int, expense_id: int,
                        attachment_id: int, sealed: dict) -> bool:
    # The sealed values of this pending row of this receipt and organization;
    # the row becomes stored in the same statement (N1, N3).
    cursor.execute(
        """
        UPDATE expense_attachments
        SET ciphertext_size = %s,
            ciphertext_sha256 = %s,
            chunk_size = %s,
            aad_version = %s,
            dek_id = %s,
            provider_id = %s,
            kek_id = %s,
            kek_version = %s,
            wrapped_key = %s,
            state = 'stored',
            stored_at = """ + UTC_NOW_SQL + """
        WHERE organization_id = %s
          AND expense_id = %s
          AND id = %s
          AND state = 'pending'
          AND plaintext_size = %s
        """,
        (sealed["ciphertext_size"], sealed["ciphertext_sha256"], sealed["chunk_size"],
         sealed["aad_version"], sealed["dek_id"], sealed["provider_id"], sealed["kek_id"],
         sealed["kek_version"], sealed["wrapped_key"],
         organization_id, expense_id, attachment_id, sealed["plaintext_size"]),
    )
    return cursor.rowcount == 1


ATTACHMENT_COLUMNS = """
    id, organization_id, expense_id, storage_key, content_type_code,
    plaintext_size, ciphertext_size, ciphertext_sha256, chunk_size,
    aad_version, dek_id, provider_id, kek_id, kek_version, wrapped_key,
    state, created_at, stored_at
"""


def optional_bytes(value):
    # bytea values of a pending row are NULL
    if value is None:
        return None
    return bytes(value)


def attachment_from_row(row) -> dict:
    return {
        "id": row[0],
        "organization_id": row[1],
        "expense_id": row[2],
        "storage_key": row[3],
        "content_type_code": row[4],
        "plaintext_size": row[5],
        "ciphertext_size": row[6],
        "ciphertext_sha256": optional_bytes(row[7]),
        "chunk_size": row[8],
        "aad_version": row[9],
        "dek_id": optional_bytes(row[10]),
        "provider_id": row[11],
        "kek_id": row[12],
        "kek_version": row[13],
        "wrapped_key": optional_bytes(row[14]),
        "state": row[15],
        "created_at": row[16],
        "stored_at": row[17],
    }


def select_attachment(cursor: Cursor, organization_id: int, expense_id: int,
                      attachment_id: int) -> dict | None:
    # N1: the attachment must belong to this receipt of this organization
    cursor.execute(
        "SELECT " + ATTACHMENT_COLUMNS + " FROM expense_attachments "
        "WHERE organization_id = %s AND expense_id = %s AND id = %s",
        (organization_id, expense_id, attachment_id),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return attachment_from_row(row)


def mark_attachment_deleting(cursor: Cursor, organization_id: int, expense_id: int,
                             attachment_id: int) -> bool:
    cursor.execute(
        """
        UPDATE expense_attachments
        SET state = 'deleting'
        WHERE organization_id = %s
          AND expense_id = %s
          AND id = %s
          AND state = 'stored'
        """,
        (organization_id, expense_id, attachment_id),
    )
    return cursor.rowcount == 1


def set_current_attachment(cursor: Cursor, organization_id: int, user_id: int, expense_id: int,
                           attachment_id) -> bool:
    cursor.execute(
        """
        UPDATE expenses
        SET current_attachment_id = %s,
            updated_by_user_id = %s,
            updated_at = """ + UTC_NOW_SQL + """
        WHERE organization_id = %s
          AND user_id = %s
          AND id = %s
          AND deleted_at IS NULL
        """,
        (attachment_id, user_id, organization_id, user_id, expense_id),
    )
    return cursor.rowcount == 1


def select_sweep_candidates(cursor: Cursor, pending_before, limit: int) -> list[dict]:
    # Old pending rows (an upload that never finished) and every deleting
    # row, oldest first, in a bounded batch.
    cursor.execute(
        "SELECT " + ATTACHMENT_COLUMNS + " FROM expense_attachments "
        "WHERE (state = 'pending' AND created_at < %s) OR state = 'deleting' "
        "ORDER BY created_at, id LIMIT %s",
        (pending_before, limit),
    )
    candidates = []
    for row in cursor.fetchall():
        candidates.append(attachment_from_row(row))
    return candidates


def delete_old_pending_attachment(cursor: Cursor, organization_id: int, attachment_id: int,
                                  pending_before) -> bool:
    # An unfinished upload: the row goes first, so a late upload can no
    # longer complete it (complete_attachment needs the pending row). Its
    # envelope may still be NULL, so it is never moved to deleting.
    cursor.execute(
        """
        DELETE FROM expense_attachments
        WHERE organization_id = %s
          AND id = %s
          AND state = 'pending'
          AND created_at < %s
        """,
        (organization_id, attachment_id, pending_before),
    )
    return cursor.rowcount == 1


def delete_swept_attachment(cursor: Cursor, organization_id: int, attachment_id: int) -> bool:
    # B4: only a pending or deleting row, and never the current version of a
    # receipt (also on Aurora DSQL, which has no foreign key here). Used for
    # deleting rows, after their object is gone.
    cursor.execute(
        """
        DELETE FROM expense_attachments AS a
        WHERE a.organization_id = %s
          AND a.id = %s
          AND a.state IN ('pending', 'deleting')
          AND NOT EXISTS (
              SELECT 1 FROM expenses AS e
              WHERE e.organization_id = a.organization_id
                AND e.current_attachment_id = a.id
          )
        """,
        (organization_id, attachment_id),
    )
    return cursor.rowcount == 1


def select_known_storage_keys(cursor: Cursor, storage_keys: list) -> set:
    # The keys of the given list that have an attachment row in any state
    # and any organization (the orphan sweep). A bounded list; the statement
    # text is built from placeholders only.
    if len(storage_keys) == 0:
        return set()
    placeholders = []
    for key in storage_keys:
        placeholders.append("%s")
    cursor.execute(
        "SELECT storage_key FROM expense_attachments WHERE storage_key IN ("
        + ", ".join(placeholders) + ")",
        storage_keys,
    )
    known = set()
    for row in cursor.fetchall():
        known.add(row[0])
    return known
