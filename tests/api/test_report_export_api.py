from decimal import Decimal
from datetime import date
from io import BytesIO
from zipfile import ZipFile

import pytest

from carelog.services import report_engine


xlsxwriter = pytest.importorskip("xlsxwriter")


def make_summary():
    return {
        "period": {
            "kind": "month",
            "start_date": date(2026, 3, 1),
            "end_date": date(2026, 3, 31),
            "status": "completed",
        },
        "totals": {
            "completed_visit_count": 0,
            "completed_minutes": 0,
            "planned_visit_count": 0,
            "planned_minutes": 0,
            "cancelled_visit_count": 0,
            "distance_km": Decimal("0.00"),
            "service_value": Decimal("0.00"),
            "expense_count": 0,
            "total_amount": Decimal("0.00"),
        },
    }


def make_comparison():
    return {
        "metric": "service_value",
        "unit": "EUR",
        "comparison": "previous",
        "status": "complete",
        "current_value": Decimal("1234.56"),
        "baseline_value": Decimal("1000.00"),
        "absolute_change": Decimal("234.56"),
        "percentage_change": Decimal("23.456"),
        "percentage_point_change": None,
    }


def read_xml(payload):
    with ZipFile(BytesIO(payload)) as archive:
        parts = []
        for name in archive.namelist():
            if name.endswith(".xml"):
                parts.append(archive.read(name).decode("utf-8"))
        return "\n".join(parts)


def test_export_is_a_bounded_xlsx_with_finnish_content():
    payload = report_engine.build_report_export(make_summary(), make_comparison())

    assert payload[:2] == b"PK"
    assert len(payload) <= report_engine.MAX_EXPORT_BYTES
    xml = read_xml(payload)
    assert "CareLog-raportti" in xml
    assert "Toteutunut työaika (min)" in xml
    assert "Kulut yhteensä" in xml
    assert "1234.56" in xml
    assert "1000.00" in xml
    assert "<v>1234.56</v>" in xml
    assert "0.00" in xml
    assert "€-fi-FI" in xml
    assert "<f>" not in xml
    assert "<hyperlink " not in xml.lower()


def test_empty_export_contains_zero_values_and_no_personal_fields():
    payload = report_engine.build_report_export(make_summary())
    xml = read_xml(payload)

    assert "0.00" in xml
    assert "client_id" not in xml
    assert "organization_id" not in xml
    assert "display_name" not in xml


def test_export_writes_untrusted_comparison_text_as_text():
    comparison = make_comparison()
    comparison["metric"] = "=HYPERLINK(\"https://example.invalid\")"

    payload = report_engine.build_report_export(make_summary(), comparison)
    xml = read_xml(payload)

    assert "HYPERLINK" in xml
    assert "<f>" not in xml
    assert "https://example.invalid" in xml


def test_export_rejects_mismatched_comparison_parameters():
    with pytest.raises(report_engine.InputValidationError):
        report_engine.get_report_export(
            object(), "month", metric="service_value"
        )


def test_export_size_limit_is_enforced(monkeypatch):
    monkeypatch.setattr(report_engine, "MAX_EXPORT_BYTES", 1)

    with pytest.raises(ValueError) as error:
        report_engine.build_report_export(make_summary())

    assert str(error.value) == "Report export is too large"
