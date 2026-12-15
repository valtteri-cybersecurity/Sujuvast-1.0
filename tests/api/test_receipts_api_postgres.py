# RECEIPT-05/06: the receipt routes end to end on the PostgreSQL test server: the real routes
# (on a test application with the same middleware and exception handlers, because the router is
# not wired into carelog.api.main before v028 is registered), the real service and repository,
# the unregistered v028 applied by hand, a local object storage in a temporary directory and the
# development key provider. The Security Layer write gate is opened only inside the tests that
# need it (monkeypatch); its shipped value stays False. Only synthetic data.

import os
import uuid

import pytest
from fastapi.testclient import TestClient

from carelog.api.dependencies import get_current_access
from carelog.api.v1.routers import receipts as receipt_routes
from carelog.database.postgres_migrations import v028_receipts
from carelog.security import envelope as env
from carelog.services import receipts
from carelog.services.receipt_storage import LocalReceiptStorage
from tests.api.test_receipts_api import build_app
from tests.postgres_helpers import (
    insert_membership,
    insert_organization,
    insert_test_users,
    insert_user,
    insert_visit,
    make_access,
)
from tests.security.test_receipt_file_envelope import RecordingProvider
from tests.test_receipts_service import png_bytes

SCOPE_ID = bytes(range(1, 17))
RECEIPT_FIELDS = {
    "id", "expense_date", "amount", "category", "cost_class", "visit_id", "client_id",
    "has_file", "merchant", "notes",
}


class FakeRuntime:
    # No receipt limiters: allowed in test mode only (production refuses)
    receipt_file_limiter = None
    receipt_list_limiter = None
    trusted_proxy_networks = ()


class World:
    pass


@pytest.fixture
def world(migrated_cursor, connect_to_test_postgres, monkeypatch, tmp_path):
    cursor = migrated_cursor
    v028_receipts.upgrade(cursor)
    users = insert_test_users(cursor)
    database = cursor.connection.info.dbname

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr("carelog.services.receipts.get_postgres_connection", get_test_connection)

    root = tmp_path / "receipt-objects"
    root.mkdir(mode=0o700)
    os.chmod(root, 0o700)
    storage = LocalReceiptStorage(root, {"CARELOG_ENV": "test"})
    provider = RecordingProvider()
    protection = receipts.ReceiptProtection(provider, SCOPE_ID, storage)

    def fake_runtime(request):
        return FakeRuntime()

    monkeypatch.setattr(receipt_routes, "get_security_runtime", fake_runtime)

    app = build_app()
    result = World()
    result.cursor = cursor
    result.users = users
    result.root = root
    result.storage = storage
    result.provider = provider
    result.app = app
    result.current = {"access": users.access("worker")}

    def current_access():
        return result.current["access"]

    def receipt_protection():
        return protection

    app.dependency_overrides[get_current_access] = current_access
    app.dependency_overrides[receipt_routes.get_receipt_protection] = receipt_protection
    result.client = TestClient(app)
    return result


@pytest.fixture
def open_gate(monkeypatch):
    monkeypatch.setattr(env, "ORGANIZATION_SEALING_ENABLED", True)


def act_as(world, access):
    world.current["access"] = access


def create(world, key=None, **body):
    payload = {"expense_date": "2026-12-01", "amount": "12.50", "category": "company"}
    for name in body:
        payload[name] = body[name]
    if key is None:
        key = str(uuid.uuid4())
    return world.client.post("/api/v1/receipts", json=payload, headers={"Idempotency-Key": key})


def visit_client(world, visit_id):
    world.cursor.execute("SELECT client_id FROM visits WHERE id = %s", (visit_id,))
    return world.cursor.fetchone()[0]


def test_the_json_contract_matches_the_frontend_gateway(world):
    key = str(uuid.uuid4())
    first = create(world, key=key, cost_class="parking")
    assert first.status_code == 201
    assert first.json()["created"] is True
    replay = create(world, key=key, cost_class="parking")
    assert replay.status_code == 200
    assert replay.json() == {"id": first.json()["id"], "created": False}

    page = world.client.get("/api/v1/receipts").json()
    assert set(page.keys()) == {"items", "next_after", "totals"}
    assert len(page["items"]) == 1
    item = page["items"][0]
    assert set(item.keys()) == RECEIPT_FIELDS
    # Amounts are decimal strings, never floats
    assert item["amount"] == "12.50"
    assert item["expense_date"] == "2026-12-01"
    assert item["cost_class"] == "parking"
    assert item["has_file"] is False
    assert page["totals"] == {"count": 1, "sum": "12.50", "customer_sum": "0.00", "company_sum": "12.50"}
    assert page["next_after"] is None
    assert world.provider.create_contexts == []


def test_several_receipts_on_one_visit_and_the_client_filter(world):
    visit_id = insert_visit(world.cursor, world.users["worker"])
    client_id = visit_client(world, visit_id)
    for amount in ("4.20", "12.50", "3.30"):
        response = create(world, amount=amount, category="customer", visit_id=visit_id)
        assert response.status_code == 201
    create(world, amount="6.00")

    by_visit = world.client.get("/api/v1/receipts", params={"visit_id": visit_id}).json()
    assert by_visit["totals"]["count"] == 3
    assert by_visit["totals"]["sum"] == "20.00"
    for item in by_visit["items"]:
        assert item["visit_id"] == visit_id
        # The client of a visit receipt comes from the visit
        assert item["client_id"] == client_id

    by_client = world.client.get("/api/v1/receipts", params={"client_id": client_id}).json()
    assert by_client["totals"]["count"] == 3
    without_client = world.client.get("/api/v1/receipts", params={"no_client": "true"}).json()
    assert without_client["totals"]["count"] == 1

    # A visit and a client together are refused
    assert create(world, category="customer", visit_id=visit_id, client_id=client_id).status_code == 422


def test_encrypted_file_upload_and_download(world, open_gate):
    receipt_id = create(world, merchant="Apteekki").json()["id"]
    original = png_bytes()
    upload = world.client.put(
        f"/api/v1/receipts/{receipt_id}/file", content=original, headers={"content-type": "image/png"}
    )
    assert upload.status_code == 201

    # The stored object is ciphertext: no PNG signature, no metadata, no merchant
    keys = world.storage.list_keys(limit=10)
    assert len(keys) == 1
    stored = (world.root / keys[0][0:2] / keys[0]).read_bytes()
    assert b"\x89PNG" not in stored
    assert b"Matti" not in stored
    assert stored[0] == 2

    download = world.client.get(f"/api/v1/receipts/{receipt_id}/file")
    assert download.status_code == 200
    assert download.headers["content-type"] == "image/png"
    assert download.headers["content-disposition"] == f'inline; filename="kuitti-{receipt_id}.png"'
    assert download.headers["content-security-policy"].startswith("sandbox;")
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.headers.get_list("cache-control") == ["no-store"]
    # The file comes back cleaned of its metadata
    assert download.content.startswith(b"\x89PNG")
    assert b"Matti" not in download.content

    item = world.client.get(f"/api/v1/receipts/{receipt_id}").json()
    assert item["has_file"] is True
    assert item["merchant"] == "Apteekki"


def test_pdf_is_always_an_attachment(world, open_gate):
    receipt_id = create(world).json()["id"]
    pdf = b"%PDF-1.7\n1 0 obj\n<< >>\nendobj\ntrailer\n%%EOF\n"
    assert world.client.put(
        f"/api/v1/receipts/{receipt_id}/file", content=pdf, headers={"content-type": "application/pdf"}
    ).status_code == 201
    download = world.client.get(f"/api/v1/receipts/{receipt_id}/file")
    assert download.headers["content-disposition"] == f'attachment; filename="kuitti-{receipt_id}.pdf"'
    assert download.content == pdf


def test_access_control_of_receipts_and_files(world, open_gate):
    receipt_id = create(world).json()["id"]
    assert world.client.put(
        f"/api/v1/receipts/{receipt_id}/file", content=png_bytes(), headers={"content-type": "image/png"}
    ).status_code == 201

    other_organization = insert_organization(world.cursor, "Toinen org")
    stranger = insert_user(world.cursor, "stranger.receipts@example.com", "admin")
    insert_membership(world.cursor, other_organization, stranger, "admin")
    unwraps_before = len(world.provider.unwrap_contexts)

    for access in (world.users.access("other_worker"), world.users.access("admin"),
                   make_access(stranger, other_organization)):
        act_as(world, access)
        assert world.client.get(f"/api/v1/receipts/{receipt_id}").status_code == 404
        assert world.client.get(f"/api/v1/receipts/{receipt_id}/file").status_code == 404
        refused = world.client.put(
            f"/api/v1/receipts/{receipt_id}/file", content=png_bytes(), headers={"content-type": "image/png"}
        )
        assert refused.status_code == 404
        assert refused.json() == {"detail": "Receipt not found"}
        assert world.client.delete(f"/api/v1/receipts/{receipt_id}").status_code == 404
        listed = world.client.get("/api/v1/receipts").json()
        assert listed["totals"]["count"] == 0

    # Nothing of the receipt was opened or written for them
    assert len(world.provider.unwrap_contexts) == unwraps_before
    assert len(world.storage.list_keys(limit=10)) == 1


def test_closed_gate_refuses_files_and_details_and_stores_nothing(world):
    assert env.ORGANIZATION_SEALING_ENABLED is False
    refused = create(world, merchant="Apteekki")
    assert refused.status_code == 503
    receipt_id = create(world).json()["id"]
    upload = world.client.put(
        f"/api/v1/receipts/{receipt_id}/file", content=png_bytes(), headers={"content-type": "image/png"}
    )
    assert upload.status_code == 503
    assert world.storage.list_keys(limit=10) == []
    assert world.provider.create_contexts == []
    world.cursor.execute("SELECT count(*) FROM expense_attachments")
    assert world.cursor.fetchone()[0] == 0
    world.cursor.execute("SELECT count(*) FROM expenses")
    assert world.cursor.fetchone()[0] == 1


def test_deleted_receipt_is_gone_from_lists_and_totals(world):
    keep = create(world, amount="1.00").json()["id"]
    gone = create(world, amount="9.00").json()["id"]
    assert world.client.delete(f"/api/v1/receipts/{gone}").status_code == 204
    page = world.client.get("/api/v1/receipts").json()
    ids = []
    for item in page["items"]:
        ids.append(item["id"])
    assert ids == [keep]
    assert page["totals"]["sum"] == "1.00"
    assert world.client.get(f"/api/v1/receipts/{gone}").status_code == 404
    # The row is kept for the retention period
    world.cursor.execute("SELECT deleted_at IS NOT NULL FROM expenses WHERE id = %s", (gone,))
    assert world.cursor.fetchone()[0] is True
