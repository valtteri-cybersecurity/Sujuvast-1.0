from fastapi import FastAPI
from fastapi.testclient import TestClient

from carelog.api.dependencies import get_current_access
from carelog.api.errors import register_exception_handlers
from carelog.api.v1.routers.report_engine import router


def make_client(monkeypatch, mock_export=True):
    application = FastAPI()
    register_exception_handlers(application)
    application.include_router(router, prefix="/api/v1")

    def current_access():
        return object()

    application.dependency_overrides[get_current_access] = current_access

    if mock_export:
        def export_bytes(**kwargs):
            return b"xlsx-bytes"

        monkeypatch.setattr(
            "carelog.api.v1.routers.report_engine.get_report_export",
            export_bytes,
        )
    return application


def test_export_has_download_and_no_store_headers(monkeypatch):
    application = make_client(monkeypatch)
    with TestClient(application) as client:
        response = client.get(
            "/api/v1/reports/export",
            params={"period": "month", "anchor": "2026-03-15"},
        )

        assert response.status_code == 200
        assert response.content == b"xlsx-bytes"
        assert response.headers["content-type"] == (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["content-disposition"] == (
            'attachment; filename="carelog-raportti.xlsx"'
        )


def test_export_rejects_only_one_comparison_parameter(monkeypatch):
    application = make_client(monkeypatch, mock_export=False)
    with TestClient(application) as client:
        response = client.get(
            "/api/v1/reports/export",
            params={
                "period": "month",
                "anchor": "2026-03-15",
                "metric": "service_value",
            },
        )

        assert response.status_code == 422
        assert response.json() == {"detail": "Invalid input"}
