# RECEIPT-02: the receipt storage service (Kuittivarasto).
#
# A receipt is an expense row with the v028 columns. The amount, the date,
# the category, the cost class and the client and visit references are
# plaintext; the merchant and the notes are sealed together as one value
# (EXPENSE_RECEIPT_DETAILS), and every file version is sealed with its own
# data key (EXPENSE_ATTACHMENT_CONTENT) and kept in object storage.
#
# Rules (RECEIPT-01, RECEIPT-SEC-01 and A's review conditions):
#   R5  every query has the organization of the authorized actor and the
#       owner, which is always the actor: an admin sees only own receipts
#       until the owner decides otherwise.
#   N1  an attachment is used only after the organization-limited read of
#       its receipt, and only if it belongs to that receipt; the attachment
#       state, expenses.current_attachment_id and these checks are written
#       in one transaction (the expenses row is the common OCC target).
#   N3  the current attachment is always a stored one: it is set in the
#       same transaction that marks it stored.
#   N4  deleted receipts are never listed, summed or changed.
#   B4  the application deletes only pending and deleting attachment rows.
#   R3  revision is always written.
#   S1  no data key leaves the Security Layer: this module handles wrapped
#       keys, objects and digests only.
#   The organization of every AAD binding comes from the authorized actor,
#   never from a row or a request. The client and the visit are not bound
#   (client 0), so a new visit link needs no key call.
#   Logs hold ids and outcome codes only: never a merchant, a note, an
#   amount, a file name or file content.

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from carelog.database.postgres_connection import get_postgres_connection
from carelog.database.repositories import receipts as receipt_records
from carelog.database.repositories.select_client import select_client
from carelog.database.repositories.select_visit import select_visit
from carelog.profiles.profile_types import CustomerOperation
from carelog.security.receipt_protection import (
    ReceiptDataRejectedError,
    ReceiptKeyUnavailableError,
    ReceiptProtectionClosedError,
    open_receipt_details,
    open_receipt_file as open_protected_file,
    require_receipt_sealing,
    seal_receipt_details,
    seal_receipt_file,
)
from carelog.services.authorization import (
    authorize_read,
    authorize_write,
    run_protected_transaction,
    validate_access,
)
from carelog.services.exceptions import (
    ClientNotFoundError,
    InputValidationError,
    ReceiptConflictError,
    ReceiptFileUnavailableError,
    ReceiptNotFoundError,
    ReceiptProtectionUnavailableError,
    VisitNotFoundError,
)
from carelog.services.expenses import (
    validate_amount,
    validate_category,
    validate_expense_date,
    validate_visit_id,
)
from carelog.services.receipt_details import (
    ReceiptDetailsDamagedError,
    has_details,
    parse_details,
    serialize_details,
    validate_details,
)
from carelog.services.receipt_files import MEDIA_TYPES, clean_receipt_file
from carelog.services.profile_gate import require_business_profile
from carelog.services.receipt_storage import ReceiptStorageError, new_storage_key


LOGGER = logging.getLogger(__name__)

# Allowed cost classes ("Kululuokka"): the CHECK of v028 (owner decides).
COST_CLASSES = ("fuel", "groceries", "supplies", "parking", "other")

# A list page opens at most this many details values (KMS budget, C7).
MAX_PAGE_SIZE = 20
DEFAULT_PAGE_SIZE = 20

# Pending uploads older than this are swept.
PENDING_UPLOAD_AGE = timedelta(hours=1)
# Objects without any row are removed only after this age (A's L3): an
# upload writes its row before its object, so a young object may still get
# its row.
ORPHAN_OBJECT_AGE = timedelta(hours=24)
MAX_SWEEP_BATCH = 100

NOT_FOUND_ERROR = "Receipt not found"
CONFLICT_ERROR = "Receipt changed at the same time"
PROTECTION_ERROR = "Receipt protection is not available"
FILE_UNAVAILABLE_ERROR = "Receipt file is not available"
VISIT_NOT_FOUND_ERROR = "Visit not found"
CLIENT_NOT_FOUND_ERROR = "Client not found"
COST_CLASS_ERROR = "Invalid cost class"
CLIENT_ID_ERROR = "Invalid client id"
BOTH_LINKS_ERROR = "A receipt is linked to a visit or to a client, not to both"
CUSTOMER_LINK_ERROR = "A customer purchase needs a visit or a client"
IDEMPOTENCY_KEY_ERROR = "Invalid idempotency key"
PAGE_ERROR = "Invalid page"
EXPENSE_ID_ERROR = "Invalid receipt id"


@dataclass(frozen=True)
class ReceiptProtection:
    """The Security Layer and storage values of the receipt calls.

    key_provider and scope_id come from the security runtime of the process,
    storage from the receipt storage configuration. None of them comes from
    a request.
    """

    key_provider: object
    scope_id: bytes
    storage: object


def require_protection():
    # Refuses before any database work while the write gate is closed.
    try:
        require_receipt_sealing()
    except ReceiptProtectionClosedError:
        raise ReceiptProtectionUnavailableError(PROTECTION_ERROR) from None


# Input checks


def validate_positive_id(value, message):
    if type(value) is not int or value < 1:
        raise InputValidationError(message)
    return value


def validate_optional_id(value, message):
    if value is None:
        return None
    return validate_positive_id(value, message)


def validate_cost_class(cost_class):
    if cost_class is None:
        return None
    if type(cost_class) is not str or cost_class not in COST_CLASSES:
        raise InputValidationError(COST_CLASS_ERROR)
    return cost_class


def validate_idempotency_key(key):
    if type(key) is not UUID:
        raise InputValidationError(IDEMPOTENCY_KEY_ERROR)
    return key


def validate_links(category, visit_id, client_id):
    if visit_id is not None and client_id is not None:
        raise InputValidationError(BOTH_LINKS_ERROR)
    if category == "customer" and visit_id is None and client_id is None:
        raise InputValidationError(CUSTOMER_LINK_ERROR)


# Reads that every write repeats in its own transaction


def read_receipt(cursor, actor, expense_id, for_update=False):
    receipt = receipt_records.select_receipt(
        cursor, actor["organization_id"], actor["id"], expense_id, for_update=for_update
    )
    if receipt is None:
        raise ReceiptNotFoundError(NOT_FOUND_ERROR)
    return receipt


def read_own_visit(cursor, actor, visit_id):
    # The visit must be the actor's own visit of the organization (R5)
    visit = select_visit(
        cursor, actor["organization_id"], visit_id, for_update=True, owner_user_id=actor["id"]
    )
    if visit is None:
        raise VisitNotFoundError(VISIT_NOT_FOUND_ERROR)
    return visit


def check_client(cursor, actor, client_id):
    # A current (not archived) client of the organization (R8: an existing
    # client of the business profile only, while the alias gate is closed;
    # the receipt stores the reference, never a name).
    require_business_profile(actor["organization_id"], CustomerOperation.READ)
    client = select_client(cursor, actor["organization_id"], client_id)
    if client is None or client["archived_at"] is not None:
        raise ClientNotFoundError(CLIENT_NOT_FOUND_ERROR)


# Details


def seal_details(protection, actor, expense_id, revision, merchant, notes):
    # The organization comes from the authorized actor only
    try:
        return seal_receipt_details(
            protection.key_provider,
            scope_id=protection.scope_id,
            organization_id=actor["organization_id"],
            expense_id=expense_id,
            revision=revision,
            plaintext=serialize_details(merchant, notes),
        )
    except (ReceiptProtectionClosedError, ReceiptKeyUnavailableError):
        raise ReceiptProtectionUnavailableError(PROTECTION_ERROR) from None


def open_details(protection, actor, receipt):
    # Returns {"merchant", "notes"}; both None when the receipt has none
    stored = receipt["details_envelope"]
    if stored is None:
        return {"merchant": None, "notes": None}
    try:
        plaintext = open_receipt_details(
            protection.key_provider,
            scope_id=protection.scope_id,
            organization_id=actor["organization_id"],
            expense_id=receipt["id"],
            revision=receipt["revision"],
            stored=stored,
        )
        return parse_details(plaintext)
    except (ReceiptDataRejectedError, ReceiptDetailsDamagedError):
        # A09 security event: ids and an outcome code only
        LOGGER.warning("receipt_details_rejected expense_id=%s", receipt["id"])
        raise ReceiptFileUnavailableError(FILE_UNAVAILABLE_ERROR) from None
    except ReceiptKeyUnavailableError:
        raise ReceiptProtectionUnavailableError(PROTECTION_ERROR) from None


def public_receipt(receipt, details):
    # The values a caller may see: never envelope fields or storage keys
    return {
        "id": receipt["id"],
        "expense_date": receipt["expense_date"],
        "amount": receipt["amount"],
        "category": receipt["category"],
        "cost_class": receipt["cost_class"],
        "visit_id": receipt["visit_id"],
        "client_id": receipt["client_id"],
        "has_file": receipt["current_attachment_id"] is not None,
        "merchant": details["merchant"],
        "notes": details["notes"],
        "updated_at": receipt["updated_at"],
    }


# Receipts


def is_same_receipt(receipt, expense_date, amount, category, cost_class, visit_id, client_id):
    """Tell whether a stored receipt has the plain values of a create request."""
    if receipt["expense_date"] != expense_date:
        return False
    if receipt["amount"] != amount:
        return False
    if receipt["category"] != category or receipt["cost_class"] != cost_class:
        return False
    if receipt["visit_id"] != visit_id:
        return False
    return receipt["own_client_id"] == client_id


def write_details(access, protection, actor, expense_id, expected_revision, merchant, notes):
    # The details are sealed between two transactions, never inside a unit
    # of work that a retry would run again (KMS budget rule). The write
    # then applies only if the revision is still the one the value was
    # sealed against, so a concurrent change is refused, not overwritten.
    sealed = None
    if has_details(merchant, notes):
        sealed = seal_details(protection, actor, expense_id, expected_revision + 1, merchant, notes)

    def work(cursor):
        writer = authorize_write(cursor, access)
        if not receipt_records.write_receipt_details(
            cursor, writer["organization_id"], writer["id"], expense_id,
            expected_revision, expected_revision + 1, sealed,
        ):
            raise ReceiptConflictError(CONFLICT_ERROR)
        return None

    run_protected_transaction(get_postgres_connection, work)


def create_receipt(
    access,
    protection: ReceiptProtection,
    *,
    idempotency_key: UUID,
    expense_date: date,
    amount,
    category: str,
    cost_class: str | None = None,
    visit_id: int | None = None,
    client_id: int | None = None,
    merchant: str | None = None,
    notes: str | None = None,
) -> dict:
    """Save a receipt once per idempotency key. Returns {"id", "created"}.

    A repeated call with the same key returns the first receipt. If that
    receipt was saved but its details were not (the call stopped between
    the two steps), the repeated call completes the details. Merchant or
    notes need the Security Layer write gate.
    """
    validate_access(access)
    idempotency_key = validate_idempotency_key(idempotency_key)
    expense_date = validate_expense_date(expense_date)
    amount = validate_amount(amount)
    category = validate_category(category)
    cost_class = validate_cost_class(cost_class)
    visit_id = validate_visit_id(visit_id)
    client_id = validate_optional_id(client_id, CLIENT_ID_ERROR)
    validate_links(category, visit_id, client_id)
    merchant, notes = validate_details(merchant, notes)
    with_details = has_details(merchant, notes)
    if with_details:
        require_protection()

    def work(cursor):
        actor = authorize_write(cursor, access)
        organization_id = actor["organization_id"]

        existing = receipt_records.select_receipt_id_by_idempotency_key(
            cursor, organization_id, actor["id"], idempotency_key
        )
        if existing is None:
            if visit_id is not None:
                read_own_visit(cursor, actor, visit_id)
            if client_id is not None:
                check_client(cursor, actor, client_id)
            expense_id = receipt_records.insert_receipt(
                cursor, organization_id, actor["id"], expense_date, amount, category,
                cost_class, visit_id, client_id, idempotency_key,
            )
            if expense_id is not None:
                return actor, expense_id, True, True
            # A concurrent call with the same key won
            existing = receipt_records.select_receipt_id_by_idempotency_key(
                cursor, organization_id, actor["id"], idempotency_key
            )
            if existing is None:
                raise ReceiptConflictError(CONFLICT_ERROR)

        # A replay must be the same request (A's L4): another receipt under a
        # used key, or a key of a deleted receipt, is a conflict and changes
        # nothing.
        receipt = receipt_records.select_receipt(cursor, organization_id, actor["id"], existing)
        if receipt is None or not is_same_receipt(receipt, expense_date, amount, category,
                                                  cost_class, visit_id, client_id):
            raise ReceiptConflictError(CONFLICT_ERROR)

        # The details of the same receipt are completed only when it never
        # got any (revision 1)
        incomplete = receipt["revision"] == 1 and receipt["details_envelope"] is None
        return actor, existing, False, incomplete

    actor, expense_id, created, needs_details = run_protected_transaction(
        get_postgres_connection, work
    )

    if with_details and needs_details:
        write_details(access, protection, actor, expense_id, 1, merchant, notes)

    if created:
        LOGGER.info("receipt_created expense_id=%s", expense_id)
    return {"id": expense_id, "created": created}

def get_receipt(access, protection: ReceiptProtection, expense_id: int) -> dict:
    validate_access(access)
    validate_positive_id(expense_id, EXPENSE_ID_ERROR)

    def work(cursor):
        actor = authorize_read(cursor, access)
        return actor, read_receipt(cursor, actor, expense_id)

    actor, receipt = run_protected_transaction(get_postgres_connection, work)
    return public_receipt(receipt, open_details(protection, actor, receipt))


def validate_filters(filters: dict) -> dict:
    checked = {}
    if filters.get("client_id") is not None:
        checked["client_id"] = validate_positive_id(filters["client_id"], CLIENT_ID_ERROR)
    if filters.get("no_client") is True:
        if "client_id" in checked:
            raise InputValidationError(BOTH_LINKS_ERROR)
        checked["no_client"] = True
    if filters.get("visit_id") is not None:
        checked["visit_id"] = validate_positive_id(filters["visit_id"], VISIT_NOT_FOUND_ERROR)
    for name in ("date_from", "date_to"):
        value = filters.get(name)
        if value is not None:
            if type(value) is not date:
                raise InputValidationError(PAGE_ERROR)
            checked[name] = value
    if filters.get("category") is not None:
        checked["category"] = validate_category(filters["category"])
    if filters.get("cost_class") is not None:
        checked["cost_class"] = validate_cost_class(filters["cost_class"])
    return checked


def list_receipts(access, protection: ReceiptProtection, filters: dict | None = None,
                  after: tuple | None = None, limit: int = DEFAULT_PAGE_SIZE) -> dict:
    """Return one keyset page, the next key and the totals of the filter.

    Totals and amounts need no key call; at most one details value per row
    of the page is opened. Files are never opened here.
    """
    validate_access(access)
    if filters is None:
        filters = {}
    checked = validate_filters(filters)
    if type(limit) is not int or limit < 1 or limit > MAX_PAGE_SIZE:
        raise InputValidationError(PAGE_ERROR)
    if after is not None:
        if type(after) is not tuple or len(after) != 2:
            raise InputValidationError(PAGE_ERROR)
        if type(after[0]) is not date:
            raise InputValidationError(PAGE_ERROR)
        validate_positive_id(after[1], PAGE_ERROR)

    def work(cursor):
        actor = authorize_read(cursor, access)
        page = receipt_records.select_receipt_page(
            cursor, actor["organization_id"], actor["id"], checked, after, limit + 1
        )
        totals = receipt_records.select_receipt_totals(
            cursor, actor["organization_id"], actor["id"], checked
        )
        return actor, page, totals

    actor, page, totals = run_protected_transaction(get_postgres_connection, work)

    next_after = None
    if len(page) > limit:
        page = page[0:limit]
        last = page[limit - 1]
        next_after = (last["expense_date"], last["id"])

    items = []
    for receipt in page:
        items.append(public_receipt(receipt, open_details(protection, actor, receipt)))

    return {"items": items, "next_after": next_after, "totals": totals}


def update_receipt(access, protection: ReceiptProtection, expense_id: int,
                   changes: dict) -> None:
    """Change the plain fields and/or the details of a receipt.

    changes may hold expense_date, amount, category, cost_class, merchant and
    notes. New details are sealed against revision + 1 between two
    transactions; when only one of merchant and notes is given, the other is
    read from the stored value. The fields and the details are written in
    one transaction that requires the revision that was read.
    """
    validate_access(access)
    validate_positive_id(expense_id, EXPENSE_ID_ERROR)
    if type(changes) is not dict:
        raise InputValidationError(PAGE_ERROR)

    fields = {}
    for name in changes:
        value = changes[name]
        if name == "expense_date":
            fields[name] = validate_expense_date(value)
        elif name == "amount":
            fields[name] = validate_amount(value)
        elif name == "category":
            fields[name] = validate_category(value)
        elif name == "cost_class":
            fields[name] = validate_cost_class(value)
        elif name != "merchant" and name != "notes":
            raise InputValidationError(PAGE_ERROR)

    details_changed = "merchant" in changes or "notes" in changes
    if details_changed:
        validate_details(changes.get("merchant"), changes.get("notes"))
        require_protection()

    def check_category(receipt):
        category = fields.get("category", receipt["category"])
        has_link = receipt["visit_id"] is not None or receipt["own_client_id"] is not None
        if category == "customer" and not has_link:
            raise InputValidationError(CUSTOMER_LINK_ERROR)

    sealed = None
    expected_revision = None
    if details_changed:
        def work(cursor):
            actor = authorize_read(cursor, access)
            return actor, read_receipt(cursor, actor, expense_id)

        actor, receipt = run_protected_transaction(get_postgres_connection, work)
        check_category(receipt)

        current = {"merchant": None, "notes": None}
        if not ("merchant" in changes and "notes" in changes):
            current = open_details(protection, actor, receipt)
        merchant = changes.get("merchant", current["merchant"])
        notes = changes.get("notes", current["notes"])
        merchant, notes = validate_details(merchant, notes)

        expected_revision = receipt["revision"]
        if has_details(merchant, notes):
            sealed = seal_details(protection, actor, expense_id, expected_revision + 1, merchant, notes)

    def work(cursor):
        actor = authorize_write(cursor, access)
        receipt = read_receipt(cursor, actor, expense_id, for_update=True)
        check_category(receipt)
        if details_changed and receipt["revision"] != expected_revision:
            raise ReceiptConflictError(CONFLICT_ERROR)

        if not receipt_records.update_receipt_fields(
            cursor, actor["organization_id"], actor["id"], expense_id, fields
        ):
            raise ReceiptNotFoundError(NOT_FOUND_ERROR)

        if details_changed:
            if not receipt_records.write_receipt_details(
                cursor, actor["organization_id"], actor["id"], expense_id,
                expected_revision, expected_revision + 1, sealed,
            ):
                raise ReceiptConflictError(CONFLICT_ERROR)
        return None

    run_protected_transaction(get_postgres_connection, work)

def delete_receipt(access, expense_id: int) -> None:
    """Soft delete: the row is hidden and kept for the retention period."""
    validate_access(access)
    validate_positive_id(expense_id, EXPENSE_ID_ERROR)

    def work(cursor):
        actor = authorize_write(cursor, access)
        read_receipt(cursor, actor, expense_id, for_update=True)
        if not receipt_records.soft_delete_receipt(
            cursor, actor["organization_id"], actor["id"], expense_id
        ):
            raise ReceiptNotFoundError(NOT_FOUND_ERROR)
        return None

    run_protected_transaction(get_postgres_connection, work)


def link_receipt_visit(access, expense_id: int, visit_id: int) -> None:
    """Link a receipt to an own visit; its client then comes from the visit.

    No key call: the details and files are not bound to the visit.
    """
    validate_access(access)
    validate_positive_id(expense_id, EXPENSE_ID_ERROR)
    validate_positive_id(visit_id, VISIT_NOT_FOUND_ERROR)

    def work(cursor):
        actor = authorize_write(cursor, access)
        read_receipt(cursor, actor, expense_id, for_update=True)
        read_own_visit(cursor, actor, visit_id)
        if not receipt_records.set_receipt_link(
            cursor, actor["organization_id"], actor["id"], expense_id, visit_id, None
        ):
            raise ReceiptNotFoundError(NOT_FOUND_ERROR)
        return None

    run_protected_transaction(get_postgres_connection, work)


def unlink_receipt_visit(access, expense_id: int) -> None:
    """Remove the visit link; the visit's client is kept on the receipt."""
    validate_access(access)
    validate_positive_id(expense_id, EXPENSE_ID_ERROR)

    def work(cursor):
        actor = authorize_write(cursor, access)
        receipt = read_receipt(cursor, actor, expense_id, for_update=True)
        if receipt["visit_id"] is None:
            return None
        # receipt["client_id"] is the client of the visit here
        if not receipt_records.set_receipt_link(
            cursor, actor["organization_id"], actor["id"], expense_id, None, receipt["client_id"]
        ):
            raise ReceiptNotFoundError(NOT_FOUND_ERROR)
        return None

    run_protected_transaction(get_postgres_connection, work)


def set_receipt_client(access, expense_id: int, client_id: int | None) -> None:
    """Set or clear the client of a receipt that has no visit."""
    validate_access(access)
    validate_positive_id(expense_id, EXPENSE_ID_ERROR)
    client_id = validate_optional_id(client_id, CLIENT_ID_ERROR)

    def work(cursor):
        actor = authorize_write(cursor, access)
        receipt = read_receipt(cursor, actor, expense_id, for_update=True)
        if receipt["visit_id"] is not None:
            raise InputValidationError(BOTH_LINKS_ERROR)
        if client_id is None and receipt["category"] == "customer":
            raise InputValidationError(CUSTOMER_LINK_ERROR)
        if client_id is not None:
            check_client(cursor, actor, client_id)
        if not receipt_records.set_receipt_link(
            cursor, actor["organization_id"], actor["id"], expense_id, None, client_id
        ):
            raise ReceiptNotFoundError(NOT_FOUND_ERROR)
        return None

    run_protected_transaction(get_postgres_connection, work)


# Files


def require_own_receipt(access, expense_id: int) -> None:
    """Refuse unless the receipt exists and belongs to the actor.

    The upload route calls this before it reads the request body (R1), so
    a request for another worker's or another organization's receipt never
    has its body read.
    """
    validate_access(access)
    validate_positive_id(expense_id, EXPENSE_ID_ERROR)

    def work(cursor):
        actor = authorize_write(cursor, access)
        read_receipt(cursor, actor, expense_id)
        return None

    run_protected_transaction(get_postgres_connection, work)


def put_receipt_file(access, protection: ReceiptProtection, expense_id: int,
                     data: bytes) -> int:
    """Store a new file version of a receipt and make it the current one.

    1. checks, type from content, metadata removal (no decoding);
    2. txn 1: the receipt (organization, owner) and a pending row with a new
       random storage key; its IDENTITY id is the AAD revision;
    3. the file is sealed with a new data key in memory (outside every
       transaction: a retry never repeats a key call);
    4. the object is written without overwrite;
    5. txn 2: the sealed values are written into the pending row of THIS
       receipt and organization, which becomes stored; the old version
       becomes deleting and current_attachment_id is set (N1, N3).
    A failure after step 2 leaves a pending row and maybe an object, which
    the sweeper removes. Returns the new attachment id.
    """
    validate_access(access)
    validate_positive_id(expense_id, EXPENSE_ID_ERROR)
    cleaned = clean_receipt_file(data)
    require_protection()
    storage_key = new_storage_key()

    def work(cursor):
        actor = authorize_write(cursor, access)
        receipt = read_receipt(cursor, actor, expense_id, for_update=True)
        attachment_id = receipt_records.insert_pending_attachment(
            cursor, actor["organization_id"], receipt["id"], actor["id"], storage_key,
            cleaned.content_type_code, len(cleaned.data),
        )
        return actor, receipt["id"], attachment_id

    actor, receipt_id, attachment_id = run_protected_transaction(get_postgres_connection, work)

    try:
        sealed = seal_receipt_file(
            protection.key_provider,
            scope_id=protection.scope_id,
            organization_id=actor["organization_id"],
            expense_id=receipt_id,
            attachment_id=attachment_id,
            plaintext=cleaned.data,
        )
    except (ReceiptProtectionClosedError, ReceiptKeyUnavailableError):
        raise ReceiptProtectionUnavailableError(PROTECTION_ERROR) from None

    try:
        protection.storage.put_new(storage_key, sealed["stored_object"])
    except ReceiptStorageError:
        LOGGER.warning("receipt_file_store_failed attachment_id=%s", attachment_id)
        raise ReceiptFileUnavailableError(FILE_UNAVAILABLE_ERROR) from None

    def work(cursor):
        writer = authorize_write(cursor, access)
        receipt = read_receipt(cursor, writer, expense_id, for_update=True)
        organization_id = writer["organization_id"]
        if not receipt_records.complete_attachment(
            cursor, organization_id, receipt["id"], attachment_id, sealed
        ):
            raise ReceiptConflictError(CONFLICT_ERROR)
        old_id = receipt["current_attachment_id"]
        if old_id is not None:
            receipt_records.mark_attachment_deleting(cursor, organization_id, receipt["id"], old_id)
        if not receipt_records.set_current_attachment(
            cursor, organization_id, writer["id"], receipt["id"], attachment_id
        ):
            raise ReceiptConflictError(CONFLICT_ERROR)
        return None

    try:
        run_protected_transaction(get_postgres_connection, work)
    except (ReceiptConflictError, ReceiptNotFoundError):
        # The pending row is gone (swept, or the receipt was deleted): the
        # object of this upload is removed at once
        try:
            protection.storage.delete(storage_key)
        except ReceiptStorageError:
            LOGGER.warning("receipt_file_cleanup_failed attachment_id=%s", attachment_id)
        raise
    LOGGER.info("receipt_file_stored expense_id=%s attachment_id=%s", expense_id, attachment_id)
    return attachment_id


def open_receipt_file(access, protection: ReceiptProtection, expense_id: int) -> dict:
    """Return {"media_type", "size", "chunks"} of the current file.

    The whole file is authenticated before the chunk iterator is returned.
    Any failure gives ReceiptFileUnavailableError and no content.
    """
    validate_access(access)
    validate_positive_id(expense_id, EXPENSE_ID_ERROR)

    def work(cursor):
        actor = authorize_read(cursor, access)
        receipt = read_receipt(cursor, actor, expense_id)
        current = receipt["current_attachment_id"]
        if current is None:
            raise ReceiptFileUnavailableError(FILE_UNAVAILABLE_ERROR)
        attachment = receipt_records.select_attachment(
            cursor, actor["organization_id"], receipt["id"], current
        )
        # N1 and N3: the row of this receipt and organization, stored
        if attachment is None or attachment["state"] != "stored":
            raise ReceiptFileUnavailableError(FILE_UNAVAILABLE_ERROR)
        if attachment["expense_id"] != receipt["id"]:
            raise ReceiptFileUnavailableError(FILE_UNAVAILABLE_ERROR)
        if attachment["organization_id"] != actor["organization_id"]:
            raise ReceiptFileUnavailableError(FILE_UNAVAILABLE_ERROR)
        return actor, receipt, attachment

    actor, receipt, attachment = run_protected_transaction(get_postgres_connection, work)

    if attachment["content_type_code"] not in MEDIA_TYPES:
        raise ReceiptFileUnavailableError(FILE_UNAVAILABLE_ERROR)

    try:
        stored_object = protection.storage.read(attachment["storage_key"])
        chunks = open_protected_file(
            protection.key_provider,
            scope_id=protection.scope_id,
            organization_id=actor["organization_id"],
            expense_id=receipt["id"],
            attachment_id=attachment["id"],
            stored=attachment,
            stored_object=stored_object,
        )
    except (ReceiptStorageError, ReceiptDataRejectedError):
        # A09 security event: ids and an outcome code only
        LOGGER.warning(
            "receipt_file_rejected expense_id=%s attachment_id=%s",
            receipt["id"], attachment["id"],
        )
        raise ReceiptFileUnavailableError(FILE_UNAVAILABLE_ERROR) from None
    except ReceiptKeyUnavailableError:
        raise ReceiptProtectionUnavailableError(PROTECTION_ERROR) from None

    return {
        "media_type": MEDIA_TYPES[attachment["content_type_code"]],
        "size": attachment["plaintext_size"],
        "chunks": chunks,
    }


def delete_receipt_file(access, expense_id: int) -> None:
    """Remove the current file: its row becomes deleting, the sweeper removes
    the object and then the row."""
    validate_access(access)
    validate_positive_id(expense_id, EXPENSE_ID_ERROR)

    def work(cursor):
        actor = authorize_write(cursor, access)
        receipt = read_receipt(cursor, actor, expense_id, for_update=True)
        current = receipt["current_attachment_id"]
        if current is None:
            return None
        organization_id = actor["organization_id"]
        if not receipt_records.set_current_attachment(
            cursor, organization_id, actor["id"], receipt["id"], None
        ):
            raise ReceiptConflictError(CONFLICT_ERROR)
        receipt_records.mark_attachment_deleting(cursor, organization_id, receipt["id"], current)
        return None

    run_protected_transaction(get_postgres_connection, work)


# Maintenance


def sweep_receipt_files(storage, now: datetime | None = None,
                        limit: int = MAX_SWEEP_BATCH) -> int:
    """Remove old pending and all deleting attachments: object first, then
    the row. One bounded batch; returns the number of rows removed.

    A maintenance path without a user: it never reads or changes a receipt
    and deletes only pending and deleting rows that are not current (B4).
    It runs on the application runtime connection (get_postgres_connection,
    the application role with the interim DELETE on expense_attachments of
    B4 a), never on the administrator or migration account. Production
    needs a separate maintenance role and path (B4 c).
    """
    if type(limit) is not int or limit < 1 or limit > MAX_SWEEP_BATCH:
        raise InputValidationError(PAGE_ERROR)
    if now is None:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
    pending_before = now - PENDING_UPLOAD_AGE

    connection = get_postgres_connection()
    removed = 0
    try:
        with connection.cursor() as cursor:
            candidates = receipt_records.select_sweep_candidates(cursor, pending_before, limit)
        connection.commit()

        for attachment in candidates:
            if attachment["state"] == "pending":
                # The row first (a late upload then fails), then the object
                with connection.cursor() as cursor:
                    deleted = receipt_records.delete_old_pending_attachment(
                        cursor, attachment["organization_id"], attachment["id"], pending_before
                    )
                connection.commit()
                if not deleted:
                    continue
                removed = removed + 1
                try:
                    storage.delete(attachment["storage_key"])
                except ReceiptStorageError:
                    LOGGER.warning("receipt_sweep_object_failed attachment_id=%s", attachment["id"])
                continue

            # A deleting row: the object first, then the row
            try:
                storage.delete(attachment["storage_key"])
            except ReceiptStorageError:
                LOGGER.warning("receipt_sweep_object_failed attachment_id=%s", attachment["id"])
                continue
            with connection.cursor() as cursor:
                deleted = receipt_records.delete_swept_attachment(
                    cursor, attachment["organization_id"], attachment["id"]
                )
            connection.commit()
            if deleted:
                removed = removed + 1
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    return removed


def sweep_orphan_objects(storage, after: str | None = None, now: datetime | None = None,
                         limit: int = MAX_SWEEP_BATCH) -> dict:
    """Remove stored objects that no attachment row names (A's L3).

    An object can lose its row when the process stops after the object was
    written and the sweeper then removed the old pending row. One bounded
    page of keys after the given key; returns {"removed", "next_after"} so a
    caller can go on page by page. Objects younger than ORPHAN_OBJECT_AGE
    stay. Runs on the application runtime connection like
    sweep_receipt_files.
    """
    if type(limit) is not int or limit < 1 or limit > MAX_SWEEP_BATCH:
        raise InputValidationError(PAGE_ERROR)
    if now is None:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
    cut = now - ORPHAN_OBJECT_AGE

    keys = storage.list_keys(after=after, limit=limit)
    if len(keys) == 0:
        return {"removed": 0, "next_after": None}

    connection = get_postgres_connection()
    try:
        with connection.cursor() as cursor:
            known = receipt_records.select_known_storage_keys(cursor, keys)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    removed = 0
    for key in keys:
        if key in known:
            continue
        try:
            if storage.stored_at(key) >= cut:
                continue
            storage.delete(key)
        except ReceiptStorageError:
            LOGGER.warning("receipt_orphan_sweep_failed")
            continue
        removed = removed + 1

    next_after = None
    if len(keys) == limit:
        next_after = keys[len(keys) - 1]
    return {"removed": removed, "next_after": next_after}
