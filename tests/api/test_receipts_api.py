# RECEIPT-03: HTTP tests of the receipt routes (R1, R4, error mapping).
#
# The receipt router is not wired into carelog.api.main yet (v028 is not
# registered), so these tests mount it on a test application with the same
# exception handlers and the same HttpSecurityMiddleware. The services are
# replaced here; their database behaviour is tested in
# tests/test_receipts_service.py.

import asyncio
import json
from datetime import date
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from carelog.api.dependencies import get_current_access
from carelog.api.errors import register_exception_handlers
from carelog.api.http_security import (
    CONTENT_SECURITY_POLICY,
    SANDBOX_CONTENT_SECURITY_POLICY,
    HttpSecurityMiddleware,
    is_receipt_file_upload,
)
from carelog.api.route_protection import require_protected_routes
from carelog.api.v1.routers import receipts as receipt_routes
from carelog.services.exceptions import (
    ReceiptFileUnavailableError,
    ReceiptNotFoundError,
)
from carelog.services.receipt_files import ReceiptFileError
from tests.postgres_helpers import make_access


ORGANIZATION_ID = 7
USER_ID = 3
FILE_URL = "/api/v1/receipts/5/file"
TEN_MIB = 10485760


def build_app():
    test_app = FastAPI()
    register_exception_handlers(test_app)
    test_app.add_middleware(HttpSecurityMiddleware)
    test_app.include_router(receipt_routes.router, prefix="/api/v1")
    return test_app


@pytest.fixture
def receipt_app():
    return build_app()


class FakeDecision:
    def __init__(self, allowed, retry_after_seconds=None):
        self.allowed = allowed
        self.retry_after_seconds = retry_after_seconds


class FakeLimiter:
    def __init__(self, purpose, decision=None):
        self.purpose = purpose
        self.calls = []
        self.decision = decision
        if decision is None:
            self.decision = FakeDecision(True)

    def admit_counters(self, *, account_key, source):
        self.calls.append((account_key, source))
        return self.decision


class FakeRuntime:
    def __init__(self, file_limiter, list_limiter):
        self.receipt_file_limiter = file_limiter
        self.receipt_list_limiter = list_limiter
        self.trusted_proxy_networks = ()


@pytest.fixture
def limiters(monkeypatch):
    runtime = FakeRuntime(FakeLimiter("receipt_file"), FakeLimiter("receipt_list"))

    def fake_runtime(request):
        return runtime

    monkeypatch.setattr(receipt_routes, "get_security_runtime", fake_runtime)
    return runtime


@pytest.fixture
def signed_in(receipt_app, limiters):
    def current_access():
        return make_access(USER_ID, ORGANIZATION_ID)

    def protection():
        return "protection"

    receipt_app.dependency_overrides[get_current_access] = current_access
    receipt_app.dependency_overrides[receipt_routes.get_receipt_protection] = protection
    return receipt_app


class Recorder:
    def __init__(self, result=None, error=None):
        self.calls = []
        self.result = result
        self.error = error

    def __call__(self, *arguments, **keywords):
        self.calls.append((arguments, keywords))
        if self.error is not None:
            raise self.error
        return self.result


def call_asgi(application, method, path, headers, body):
    # Calls the application directly and tells whether the body was read
    state = {"body_read": False, "status": None, "body": b""}
    sent = {"done": False}

    async def receive():
        if sent["done"]:
            await asyncio.sleep(0)
            return {"type": "http.disconnect"}
        sent["done"] = True
        state["body_read"] = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            state["status"] = message["status"]
        elif message["type"] == "http.response.body":
            state["body"] = state["body"] + message.get("body", b"")

    raw_headers = [(b"host", b"testserver")]
    for name, value in headers:
        raw_headers.append((name.encode("latin-1"), value.encode("latin-1")))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "root_path": "",
        "query_string": b"",
        "headers": raw_headers,
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }
    asyncio.run(application(scope, receive, send))
    return state


# Route protection


def test_every_receipt_route_needs_an_organization_access(receipt_app):
    require_protected_routes(receipt_app)


def test_upload_path_detection():
    upload = {"method": "PUT"}
    assert is_receipt_file_upload(upload, "/api/v1/receipts/5/file") is True
    assert is_receipt_file_upload(upload, "/api/v1/receipts/2147483647/file") is True
    assert is_receipt_file_upload({"method": "POST"}, "/api/v1/receipts/5/file") is False
    for path in (
        "/api/v1/receipts/x/file",
        "/api/v1/receipts//file",
        "/api/v1/receipts/12345678901/file",
        "/api/v1/receipts/5/file/",
        "/api/v1/receipts/5/visit",
        "/api/v1/expenses/5/file",
        "/api/v1/receipts/５/file",
    ):
        assert is_receipt_file_upload(upload, path) is False


# R1: body limit and order of the checks


def test_unauthenticated_upload_is_refused_without_reading_the_body(receipt_app):
    state = call_asgi(
        receipt_app, "PUT", FILE_URL,
        [("content-type", "image/png"), ("content-length", "4")], b"\x89PNG",
    )
    assert state["status"] == 401
    assert state["body_read"] is False


def test_upload_needs_content_length(receipt_app):
    state = call_asgi(receipt_app, "PUT", FILE_URL, [("content-type", "image/png")], b"x")
    assert state["status"] == 411
    assert state["body_read"] is False


def test_chunked_upload_is_refused(receipt_app):
    state = call_asgi(
        receipt_app, "PUT", FILE_URL,
        [("content-type", "image/png"), ("transfer-encoding", "chunked"),
         ("content-length", "1")], b"x",
    )
    assert state["status"] == 400
    assert state["body_read"] is False


def test_upload_above_ten_mebibytes_is_refused_before_anything(receipt_app):
    state = call_asgi(
        receipt_app, "PUT", FILE_URL,
        [("content-type", "image/png"), ("content-length", str(TEN_MIB + 1))], b"x",
    )
    assert state["status"] == 413
    assert state["body_read"] is False


def test_other_routes_keep_the_global_limit(receipt_app):
    # 256 KiB + 1 to a JSON route of the same router
    state = call_asgi(
        receipt_app, "PUT", "/api/v1/receipts/5/visit",
        [("content-type", "application/json"), ("content-length", str(262145))], b"{}",
    )
    assert state["status"] == 413
    assert state["body_read"] is False


def test_upload_of_another_users_receipt_never_reads_the_body(signed_in, monkeypatch):
    owner_check = Recorder(error=ReceiptNotFoundError("Receipt not found"))
    store = Recorder()
    monkeypatch.setattr(receipt_routes, "require_own_receipt", owner_check)
    monkeypatch.setattr(receipt_routes, "put_receipt_file", store)

    state = call_asgi(
        signed_in, "PUT", FILE_URL,
        [("content-type", "image/png"), ("content-length", "4")], b"\x89PNG",
    )
    assert state["status"] == 404
    assert json.loads(state["body"]) == {"detail": "Receipt not found"}
    assert state["body_read"] is False
    assert store.calls == []
    access = owner_check.calls[0][0][0]
    assert access.organization_id == ORGANIZATION_ID
    assert owner_check.calls[0][0][1] == 5


def test_wrong_content_type_is_refused_without_reading_the_body(signed_in, monkeypatch):
    monkeypatch.setattr(receipt_routes, "require_own_receipt", Recorder())
    store = Recorder()
    monkeypatch.setattr(receipt_routes, "put_receipt_file", store)
    state = call_asgi(
        signed_in, "PUT", FILE_URL,
        [("content-type", "image/svg+xml"), ("content-length", "6")], b"<svg/>",
    )
    assert state["status"] == 415
    assert state["body_read"] is False
    assert store.calls == []


def test_short_body_is_refused(signed_in, monkeypatch):
    monkeypatch.setattr(receipt_routes, "require_own_receipt", Recorder())
    store = Recorder()
    monkeypatch.setattr(receipt_routes, "put_receipt_file", store)
    state = call_asgi(
        signed_in, "PUT", FILE_URL,
        [("content-type", "image/png"), ("content-length", "10")], b"\x89PNG",
    )
    assert state["status"] == 422
    assert store.calls == []


def test_upload_passes_the_exact_body_and_the_actor(signed_in, monkeypatch):
    monkeypatch.setattr(receipt_routes, "require_own_receipt", Recorder())
    store = Recorder(result=9)
    monkeypatch.setattr(receipt_routes, "put_receipt_file", store)
    body = b"%PDF-1.7\n%%EOF\n"
    response = TestClient(signed_in).put(
        FILE_URL, content=body,
        headers={"content-type": "application/pdf", "x-organization-id": "999"},
    )
    assert response.status_code == 201
    assert response.json() == {"has_file": True}
    arguments = store.calls[0][0]
    # The organization comes from the authorized access, never a header
    assert arguments[0].organization_id == ORGANIZATION_ID
    assert arguments[2] == 5
    assert arguments[3] == body


@pytest.mark.parametrize(
    "reason, status_code",
    [("size", 413), ("type", 415), ("structure", 422), ("dimensions", 422)],
)
def test_refused_file_status(signed_in, monkeypatch, reason, status_code):
    monkeypatch.setattr(receipt_routes, "require_own_receipt", Recorder())
    refusal = ReceiptFileError(reason, "Kuitin tiedosto on vioittunut.")
    monkeypatch.setattr(receipt_routes, "put_receipt_file", Recorder(error=refusal))
    response = TestClient(signed_in).put(
        FILE_URL, content=b"\x89PNG", headers={"content-type": "image/png"}
    )
    assert response.status_code == status_code
    assert response.json()["detail"] == "Invalid file"
    assert response.headers["cache-control"] == "no-store"


# R4: download headers


@pytest.mark.parametrize(
    "media_type, disposition, extension",
    [
        ("application/pdf", "attachment", "pdf"),
        ("image/jpeg", "inline", "jpg"),
        ("image/png", "inline", "png"),
    ],
)
def test_download_headers(signed_in, monkeypatch, media_type, disposition, extension):
    opened = {"media_type": media_type, "size": 6, "chunks": iter([b"abc", b"def"])}
    monkeypatch.setattr(receipt_routes, "open_receipt_file", Recorder(result=opened))
    response = TestClient(signed_in).get(FILE_URL)
    assert response.status_code == 200
    assert response.content == b"abcdef"
    assert response.headers["content-type"] == media_type
    assert response.headers["content-disposition"] == (
        disposition + '; filename="kuitti-5.' + extension + '"'
    )
    assert response.headers["content-security-policy"] == SANDBOX_CONTENT_SECURITY_POLICY
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers.get_list("cache-control") == ["no-store"]
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert response.headers["content-length"] == "6"


def test_other_responses_keep_the_normal_policy(signed_in, monkeypatch):
    monkeypatch.setattr(receipt_routes, "delete_receipt", Recorder())
    response = TestClient(signed_in).delete("/api/v1/receipts/5")
    assert response.status_code == 204
    assert response.headers["content-security-policy"] == CONTENT_SECURITY_POLICY


def test_unavailable_file_is_a_plain_404(signed_in, monkeypatch):
    refusal = ReceiptFileUnavailableError("Receipt file is not available")
    monkeypatch.setattr(receipt_routes, "open_receipt_file", Recorder(error=refusal))
    response = TestClient(signed_in).get(FILE_URL)
    assert response.status_code == 404
    assert response.json() == {"detail": "Receipt file not found"}
    assert "content-disposition" not in response.headers


# JSON routes


def create_body(**changes):
    body = {"expense_date": "2026-12-01", "amount": "12.50", "category": "company"}
    for name in changes:
        body[name] = changes[name]
    return body


def test_create_needs_a_valid_idempotency_key(signed_in, monkeypatch):
    create = Recorder(result={"id": 1, "created": True})
    monkeypatch.setattr(receipt_routes, "create_receipt", create)
    client = TestClient(signed_in)
    assert client.post("/api/v1/receipts", json=create_body()).status_code == 422
    response = client.post(
        "/api/v1/receipts", json=create_body(), headers={"Idempotency-Key": "not-a-uuid"}
    )
    assert response.status_code == 422
    assert create.calls == []


def test_create_and_replay(signed_in, monkeypatch):
    key = "3f2504e0-4f89-41d3-9a0c-0305e82c3301"
    create = Recorder(result={"id": 4, "created": True})
    monkeypatch.setattr(receipt_routes, "create_receipt", create)
    client = TestClient(signed_in)
    response = client.post(
        "/api/v1/receipts", json=create_body(merchant="Apteekki"),
        headers={"Idempotency-Key": key},
    )
    assert response.status_code == 201
    assert response.json() == {"id": 4, "created": True}
    keywords = create.calls[0][1]
    assert str(keywords["idempotency_key"]) == key
    assert keywords["amount"] == Decimal("12.50")
    assert keywords["merchant"] == "Apteekki"
    assert create.calls[0][0][0].organization_id == ORGANIZATION_ID

    create.result = {"id": 4, "created": False}
    response = client.post("/api/v1/receipts", json=create_body(), headers={"Idempotency-Key": key})
    assert response.status_code == 200


@pytest.mark.parametrize(
    "extra",
    [{"organization_id": 1}, {"user_id": 2}, {"created_by_user_id": 2}, {"storage_key": "x"}],
)
def test_owner_and_organization_cannot_be_sent(signed_in, monkeypatch, extra):
    create = Recorder(result={"id": 1, "created": True})
    monkeypatch.setattr(receipt_routes, "create_receipt", create)
    response = TestClient(signed_in).post(
        "/api/v1/receipts", json=create_body(**extra),
        headers={"Idempotency-Key": "3f2504e0-4f89-41d3-9a0c-0305e82c3301"},
    )
    assert response.status_code == 422
    assert create.calls == []


def test_list_passes_filters_and_page(signed_in, monkeypatch):
    page = {
        "items": [],
        "next_after": (date(2026, 12, 1), 8),
        "totals": {"count": 0, "sum": Decimal("0"), "customer_sum": Decimal("0"),
                   "company_sum": Decimal("0")},
    }
    listing = Recorder(result=page)
    monkeypatch.setattr(receipt_routes, "list_receipts", listing)
    response = TestClient(signed_in).get(
        "/api/v1/receipts",
        params={"client_id": 3, "date_from": "2026-12-01", "after_date": "2026-12-31",
                "after_id": 9, "limit": 20},
    )
    assert response.status_code == 200
    assert response.json()["next_after"] == {"expense_date": "2026-12-01", "id": 8}
    arguments = listing.calls[0][0]
    assert arguments[2]["client_id"] == 3
    assert arguments[2]["date_from"] == date(2026, 12, 1)
    assert arguments[3] == (date(2026, 12, 31), 9)
    assert arguments[4] == 20


@pytest.mark.parametrize(
    "params",
    [{"limit": 21}, {"limit": 0}, {"after_id": 3}, {"date_from": "1.12.2026"}, {"client_id": 0}],
)
def test_invalid_list_query_is_refused(signed_in, monkeypatch, params):
    listing = Recorder()
    monkeypatch.setattr(receipt_routes, "list_receipts", listing)
    response = TestClient(signed_in).get("/api/v1/receipts", params=params)
    assert response.status_code == 422
    assert listing.calls == []


def test_empty_update_is_refused(signed_in, monkeypatch):
    update = Recorder()
    monkeypatch.setattr(receipt_routes, "update_receipt", update)
    assert TestClient(signed_in).patch("/api/v1/receipts/5", json={}).status_code == 422
    assert update.calls == []


def test_update_sends_only_the_given_fields(signed_in, monkeypatch):
    update = Recorder()
    monkeypatch.setattr(receipt_routes, "update_receipt", update)
    response = TestClient(signed_in).patch("/api/v1/receipts/5", json={"merchant": None})
    assert response.status_code == 204
    assert update.calls[0][0][3] == {"merchant": None}


def test_receipt_of_another_user_is_a_plain_404(signed_in, monkeypatch):
    monkeypatch.setattr(
        receipt_routes, "get_receipt", Recorder(error=ReceiptNotFoundError("Receipt not found"))
    )
    response = TestClient(signed_in).get("/api/v1/receipts/5")
    assert response.status_code == 404
    assert response.json() == {"detail": "Receipt not found"}


# R7: rate limits


def test_upload_is_counted_after_the_ownership_check(signed_in, limiters, monkeypatch):
    order = []

    def owner_check(access, expense_id):
        order.append("owner")

    original = limiters.receipt_file_limiter.admit_counters

    def counted(*, account_key, source):
        order.append("count")
        return original(account_key=account_key, source=source)

    monkeypatch.setattr(receipt_routes, "require_own_receipt", owner_check)
    monkeypatch.setattr(limiters.receipt_file_limiter, "admit_counters", counted)
    monkeypatch.setattr(receipt_routes, "put_receipt_file", Recorder())
    response = TestClient(signed_in).put(
        FILE_URL, content=b"\x89PNG", headers={"content-type": "image/png"}
    )
    assert response.status_code == 201
    assert order == ["owner", "count"]
    # The subject is the session user, never a header or body value
    assert limiters.receipt_file_limiter.calls[0][0] == "receipt-user-" + str(USER_ID)
    assert limiters.receipt_list_limiter.calls == []


def test_rate_limited_upload_is_429_without_reading_the_body(signed_in, limiters, monkeypatch):
    limiters.receipt_file_limiter.decision = FakeDecision(False, 42)
    monkeypatch.setattr(receipt_routes, "require_own_receipt", Recorder())
    store = Recorder()
    monkeypatch.setattr(receipt_routes, "put_receipt_file", store)
    state = call_asgi(
        signed_in, "PUT", FILE_URL,
        [("content-type", "image/png"), ("content-length", "4")], b"\x89PNG",
    )
    assert state["status"] == 429
    assert state["body_read"] is False
    assert store.calls == []


def test_rate_limited_list_has_retry_after(signed_in, limiters, monkeypatch):
    limiters.receipt_list_limiter.decision = FakeDecision(False, 30)
    listing = Recorder()
    monkeypatch.setattr(receipt_routes, "list_receipts", listing)
    response = TestClient(signed_in).get("/api/v1/receipts")
    assert response.status_code == 429
    assert response.headers["retry-after"] == "30"
    assert listing.calls == []


def test_limiter_failure_is_503(signed_in, limiters, monkeypatch):
    limiters.receipt_file_limiter.decision = FakeDecision(False, None)
    opener = Recorder()
    monkeypatch.setattr(receipt_routes, "open_receipt_file", opener)
    response = TestClient(signed_in).get(FILE_URL)
    assert response.status_code == 503
    assert opener.calls == []


def test_missing_limiter_is_allowed_only_outside_production(signed_in, limiters, monkeypatch):
    limiters.receipt_list_limiter = None
    page = {
        "items": [],
        "next_after": None,
        "totals": {"count": 0, "sum": Decimal("0"), "customer_sum": Decimal("0"),
                   "company_sum": Decimal("0")},
    }
    monkeypatch.setattr(receipt_routes, "list_receipts", Recorder(result=page))
    assert TestClient(signed_in).get("/api/v1/receipts").status_code == 200

    monkeypatch.setattr(receipt_routes, "is_production_process", Recorder(result=True))
    assert TestClient(signed_in).get("/api/v1/receipts").status_code == 503
