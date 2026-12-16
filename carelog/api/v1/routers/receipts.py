# RECEIPT-03: the receipt storage API (Kuittivarasto), /api/v1/receipts.
#
# A new resource beside /api/v1/expenses, whose contract stays as it is.
# Every route needs an organization access (get_current_access); the
# organization and the owner always come from the authorized actor, never
# from a request. Responses never contain envelope values or storage keys.
#
# R1: PUT /receipts/{id}/file is the only route with its own body limit
# (HttpSecurityMiddleware: Content-Length required, at most 10 MiB, counted
# again while streamed). The route checks the session, the membership and
# the ownership of the receipt before it reads the body.
# R4: a file is sent with the type the server decided, nosniff, no-store, a
# sandbox CSP and Cross-Origin-Resource-Policy same-origin; a PDF is always
# an attachment, an image is shown inline.
# R7: counters-only rate limits (business purposes receipt_file and
# receipt_list): per user, per source, per user and source, and global, one
# reservation per request. The upload is counted after the ownership check
# and before the body is read.
#
# NOT WIRED: carelog/api/v1/router.py does not include this router yet. The
# routes need the columns of the unregistered migration v028, so the router
# is included in the same change that registers v028 (together with the
# deleted_at filter of the existing expense paths, A's Q5 condition).

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, status
from fastapi.responses import StreamingResponse

from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.api.client_source import get_trusted_source
from carelog.api.dependencies import get_current_access
from carelog.api.errors import (
    AuthenticationRequiredResponse,
    ForbiddenResponse,
    InvalidInputResponse,
)
from carelog.api.http_security import SANDBOX_CONTENT_SECURITY_POLICY
from carelog.api.security_runtime import get_security_runtime
from carelog.api.v1.schemas.receipts import (
    MAX_INT_VALUE,
    ReceiptClientLink,
    ReceiptCreate,
    ReceiptCreateResponse,
    ReceiptFileNotFoundResponse,
    ReceiptFileResponse,
    ReceiptListResponse,
    ReceiptNotFoundResponse,
    ReceiptResponse,
    ReceiptUpdate,
    ReceiptVisitLink,
)
from carelog.services.authorization import OrganizationAccess
from carelog.config.errors import ConfigurationError
from carelog.config.runtime_mode import get_runtime_mode, is_production_mode
from carelog.services.exceptions import InputValidationError, ReceiptRateLimitedError
from carelog.services.receipt_files import FILE_TYPE_ERROR, MEDIA_TYPES, ReceiptFileError
from carelog.services.receipt_storage import UnavailableReceiptStorage
from carelog.services.receipts import (
    ReceiptProtection,
    create_receipt,
    delete_receipt,
    delete_receipt_file,
    get_receipt,
    link_receipt_visit,
    list_receipts,
    open_receipt_file,
    put_receipt_file,
    require_own_receipt,
    set_receipt_client,
    unlink_receipt_visit,
    update_receipt,
)

router = APIRouter()

# The storage object that the start code of the process sets. Without one,
# file operations fail closed and receipts without files still work.
RECEIPT_STORAGE_ATTRIBUTE = "receipt_storage"

UPLOAD_MEDIA_TYPES = ("image/jpeg", "image/png", "application/pdf")
FILE_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "application/pdf": "pdf",
}

COMMON_RESPONSES = {
    401: {"model": AuthenticationRequiredResponse, "description": "Authentication required"},
    403: {"model": ForbiddenResponse, "description": "Forbidden"},
    422: {"model": InvalidInputResponse, "description": "Invalid input"},
}

RECEIPT_RESPONSES = {
    401: {"model": AuthenticationRequiredResponse, "description": "Authentication required"},
    403: {"model": ForbiddenResponse, "description": "Forbidden"},
    404: {"model": ReceiptNotFoundResponse, "description": "Receipt not found"},
    422: {"model": InvalidInputResponse, "description": "Invalid input"},
}

FILE_RESPONSES = {
    401: {"model": AuthenticationRequiredResponse, "description": "Authentication required"},
    403: {"model": ForbiddenResponse, "description": "Forbidden"},
    404: {"model": ReceiptFileNotFoundResponse, "description": "Receipt file not found"},
}


def get_receipt_protection(request: Request) -> ReceiptProtection:
    # The key provider and the scope id of the security runtime, and the
    # receipt storage of the process. Nothing comes from the request.
    runtime = get_security_runtime(request)
    storage = getattr(request.app.state, RECEIPT_STORAGE_ATTRIBUTE, None)
    if storage is None:
        storage = UnavailableReceiptStorage()
    return ReceiptProtection(runtime.key_provider, runtime.scope_id, storage)


def is_production_process() -> bool:
    # An unreadable mode counts as production: fail closed.
    try:
        return is_production_mode(get_runtime_mode())
    except ConfigurationError:
        return True


def admit_receipt_request(request: Request, access: OrganizationAccess, limiter_name: str) -> None:
    # The subject is the user of the validated session (the session layer
    # authenticated it), never a value of the request. Only that user's own
    # budget can be spent. A rate limited request is 429 with Retry-After;
    # any other refusal or a missing limiter in production is 503.
    runtime = get_security_runtime(request)
    limiter = getattr(runtime, limiter_name)
    if limiter is None:
        if is_production_process():
            raise SecurityRuntimeUnavailableError()
        return

    source = get_trusted_source(request, runtime.trusted_proxy_networks)
    decision = limiter.admit_counters(
        account_key="receipt-user-" + str(access.user_id), source=source
    )
    if decision.allowed:
        return
    retry_after = decision.retry_after_seconds
    if type(retry_after) is int:
        raise ReceiptRateLimitedError(retry_after)
    raise SecurityRuntimeUnavailableError()


def admit_receipt_list(
    request: Request, access: OrganizationAccess = Depends(get_current_access)
) -> None:
    admit_receipt_request(request, access, "receipt_list_limiter")


def admit_receipt_file(
    request: Request, access: OrganizationAccess = Depends(get_current_access)
) -> None:
    admit_receipt_request(request, access, "receipt_file_limiter")


def parse_idempotency_key(text: str) -> UUID:
    if len(text) != 36 or not text.isascii():
        raise InputValidationError("Invalid input")
    try:
        return UUID(text)
    except ValueError:
        raise InputValidationError("Invalid input") from None


@router.get(
    "/receipts",
    response_model=ReceiptListResponse,
    status_code=status.HTTP_200_OK,
    responses=COMMON_RESPONSES,
)
def list_receipts_route(
    client_id: int | None = Query(default=None, gt=0, le=MAX_INT_VALUE),
    no_client: bool = Query(default=False),
    visit_id: int | None = Query(default=None, gt=0, le=MAX_INT_VALUE),
    date_from: str | None = Query(default=None, max_length=10),
    date_to: str | None = Query(default=None, max_length=10),
    category: str | None = Query(default=None, max_length=20),
    cost_class: str | None = Query(default=None, max_length=30),
    after_date: str | None = Query(default=None, max_length=10),
    after_id: int | None = Query(default=None, gt=0, le=MAX_INT_VALUE),
    limit: int = Query(default=20, ge=1, le=20),
    access: OrganizationAccess = Depends(get_current_access),
    admitted: None = Depends(admit_receipt_list),
    protection: ReceiptProtection = Depends(get_receipt_protection),
):
    # Newest first; totals cover the whole filter, not only the page.
    filters = {
        "client_id": client_id,
        "no_client": no_client,
        "visit_id": visit_id,
        "date_from": parse_query_date(date_from),
        "date_to": parse_query_date(date_to),
        "category": category,
        "cost_class": cost_class,
    }
    after = None
    if after_date is not None or after_id is not None:
        if after_date is None or after_id is None:
            raise InputValidationError("Invalid input")
        after = (parse_query_date(after_date), after_id)

    page = list_receipts(access, protection, filters, after, limit)
    next_after = None
    if page["next_after"] is not None:
        next_after = {"expense_date": page["next_after"][0], "id": page["next_after"][1]}
    return {"items": page["items"], "next_after": next_after, "totals": page["totals"]}


def parse_query_date(text):
    if text is None:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise InputValidationError("Invalid input") from None


@router.post(
    "/receipts",
    response_model=ReceiptCreateResponse,
    status_code=status.HTTP_201_CREATED,
    responses=RECEIPT_RESPONSES,
)
def create_receipt_route(
    receipt: ReceiptCreate,
    response: Response,
    idempotency_key: str = Header(alias="Idempotency-Key", max_length=36),
    access: OrganizationAccess = Depends(get_current_access),
    protection: ReceiptProtection = Depends(get_receipt_protection),
):
    # A repeated request with the same key returns the first receipt (200).
    result = create_receipt(
        access,
        protection,
        idempotency_key=parse_idempotency_key(idempotency_key),
        expense_date=receipt.expense_date,
        amount=receipt.amount,
        category=receipt.category,
        cost_class=receipt.cost_class,
        visit_id=receipt.visit_id,
        client_id=receipt.client_id,
        merchant=receipt.merchant,
        notes=receipt.notes,
    )
    if not result["created"]:
        response.status_code = status.HTTP_200_OK
    return result


@router.get(
    "/receipts/{expense_id}",
    response_model=ReceiptResponse,
    status_code=status.HTTP_200_OK,
    responses=RECEIPT_RESPONSES,
)
def read_receipt_route(
    expense_id: int = Path(gt=0, le=MAX_INT_VALUE),
    access: OrganizationAccess = Depends(get_current_access),
    protection: ReceiptProtection = Depends(get_receipt_protection),
):
    # Another worker's or organization's receipt gives the same 404.
    return get_receipt(access, protection, expense_id)


@router.patch(
    "/receipts/{expense_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=RECEIPT_RESPONSES,
)
def update_receipt_route(
    changes: ReceiptUpdate,
    expense_id: int = Path(gt=0, le=MAX_INT_VALUE),
    access: OrganizationAccess = Depends(get_current_access),
    protection: ReceiptProtection = Depends(get_receipt_protection),
):
    sent = changes.model_dump(exclude_unset=True)
    if len(sent) == 0:
        raise InputValidationError("Invalid input")
    update_receipt(access, protection, expense_id, sent)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/receipts/{expense_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=RECEIPT_RESPONSES,
)
def delete_receipt_route(
    expense_id: int = Path(gt=0, le=MAX_INT_VALUE),
    access: OrganizationAccess = Depends(get_current_access),
):
    delete_receipt(access, expense_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put(
    "/receipts/{expense_id}/visit",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=RECEIPT_RESPONSES,
)
def link_receipt_visit_route(
    link: ReceiptVisitLink,
    expense_id: int = Path(gt=0, le=MAX_INT_VALUE),
    access: OrganizationAccess = Depends(get_current_access),
):
    link_receipt_visit(access, expense_id, link.visit_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/receipts/{expense_id}/visit",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=RECEIPT_RESPONSES,
)
def unlink_receipt_visit_route(
    expense_id: int = Path(gt=0, le=MAX_INT_VALUE),
    access: OrganizationAccess = Depends(get_current_access),
):
    # The client of the visit stays on the receipt.
    unlink_receipt_visit(access, expense_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put(
    "/receipts/{expense_id}/client",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=RECEIPT_RESPONSES,
)
def set_receipt_client_route(
    link: ReceiptClientLink,
    expense_id: int = Path(gt=0, le=MAX_INT_VALUE),
    access: OrganizationAccess = Depends(get_current_access),
):
    set_receipt_client(access, expense_id, link.client_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def require_owned_receipt(
    expense_id: int = Path(gt=0, le=MAX_INT_VALUE),
    access: OrganizationAccess = Depends(get_current_access),
) -> int:
    # Synchronous (threadpool): the session, the membership and the
    # ownership of the receipt, before anything reads the body.
    require_own_receipt(access, expense_id)
    return expense_id


def admit_receipt_upload(
    request: Request,
    owned_expense_id: int = Depends(require_owned_receipt),
    access: OrganizationAccess = Depends(get_current_access),
) -> int:
    # Counted after the ownership check, before the body is read
    admit_receipt_request(request, access, "receipt_file_limiter")
    return owned_expense_id


async def read_receipt_upload(
    request: Request,
    owned_expense_id: int = Depends(admit_receipt_upload),
) -> bytes:
    # FastAPI resolves require_owned_receipt first, so a request for another
    # worker's or organization's receipt, or without a session, never has
    # its body read. HttpSecurityMiddleware has checked that Content-Length
    # exists and is within the upload limit, and counts the stream too; the
    # body must be exactly that long.
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media_type not in UPLOAD_MEDIA_TYPES:
        raise ReceiptFileError("type", FILE_TYPE_ERROR)

    expected = int(request.headers["content-length"])
    parts = []
    total = 0
    async for part in request.stream():
        total = total + len(part)
        if total > expected:
            raise InputValidationError("Invalid input")
        parts.append(part)
    if total != expected:
        raise InputValidationError("Invalid input")
    return b"".join(parts)


@router.put(
    "/receipts/{expense_id}/file",
    response_model=ReceiptFileResponse,
    status_code=status.HTTP_201_CREATED,
    responses=RECEIPT_RESPONSES,
)
def upload_receipt_file_route(
    expense_id: int = Path(gt=0, le=MAX_INT_VALUE),
    data: bytes = Depends(read_receipt_upload),
    access: OrganizationAccess = Depends(get_current_access),
    protection: ReceiptProtection = Depends(get_receipt_protection),
):
    # The raw body is the file: Content-Type image/jpeg, image/png or
    # application/pdf. The server decides the stored type from the content.
    put_receipt_file(access, protection, expense_id, data)
    return {"has_file": True}


@router.get(
    "/receipts/{expense_id}/file",
    status_code=status.HTTP_200_OK,
    responses=FILE_RESPONSES,
    response_class=StreamingResponse,
)
def download_receipt_file_route(
    expense_id: int = Path(gt=0, le=MAX_INT_VALUE),
    access: OrganizationAccess = Depends(get_current_access),
    admitted: None = Depends(admit_receipt_file),
    protection: ReceiptProtection = Depends(get_receipt_protection),
):
    # The whole file is authenticated before the first byte is sent.
    opened = open_receipt_file(access, protection, expense_id)
    media_type = opened["media_type"]
    if media_type not in MEDIA_TYPES.values():
        raise InputValidationError("Invalid input")

    disposition = "inline"
    if media_type == "application/pdf":
        disposition = "attachment"
    file_name = "kuitti-" + str(expense_id) + "." + FILE_EXTENSIONS[media_type]

    headers = {
        "Content-Disposition": disposition + '; filename="' + file_name + '"',
        "Content-Length": str(opened["size"]),
        "Content-Security-Policy": SANDBOX_CONTENT_SECURITY_POLICY,
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
    }
    return StreamingResponse(opened["chunks"], media_type=media_type, headers=headers)


@router.delete(
    "/receipts/{expense_id}/file",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=RECEIPT_RESPONSES,
)
def delete_receipt_file_route(
    expense_id: int = Path(gt=0, le=MAX_INT_VALUE),
    access: OrganizationAccess = Depends(get_current_access),
):
    delete_receipt_file(access, expense_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
