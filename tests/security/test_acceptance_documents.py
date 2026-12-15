"""Unit tests for the pinned acceptance-document validation engine."""

from dataclasses import replace
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pytest

from carelog.security.acceptance_documents import DOCUMENT_REGISTRY_EMPTY
from carelog.security.acceptance_documents import DOCUMENT_VERSION_INVALID
from carelog.security.acceptance_documents import PRIVACY_ACKNOWLEDGED
from carelog.security.acceptance_documents import PRODUCTION_DOCUMENT_REGISTRY
from carelog.security.acceptance_documents import TERMS_ACCEPTED
from carelog.security.acceptance_documents import build_document_version
from carelog.security.acceptance_documents import validate_acknowledgements

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
TERMS_ID = "test-terms-v1"
PRIVACY_ID = "test-privacy-v1"


def make_documents():
    terms = build_document_version(
        TERMS_ID,
        TERMS_ACCEPTED,
        "1.0-test",
        NOW - timedelta(days=1),
        b"SYNTHETIC TEST TERMS ONLY",
        "test-fixture:terms-v1",
        synthetic=True,
    )
    privacy = build_document_version(
        PRIVACY_ID,
        PRIVACY_ACKNOWLEDGED,
        "1.0-test",
        NOW - timedelta(days=1),
        b"SYNTHETIC TEST PRIVACY NOTICE ONLY",
        "test-fixture:privacy-v1",
        synthetic=True,
    )
    registry = {TERMS_ID: terms, PRIVACY_ID: privacy}
    supplied = {
        TERMS_ACCEPTED: TERMS_ID,
        PRIVACY_ACKNOWLEDGED: PRIVACY_ID,
    }
    return terms, privacy, registry, supplied


def test_valid_terms_version_is_accepted_in_test_mode():
    terms, privacy, registry, supplied = make_documents()

    accepted = validate_acknowledgements(supplied, registry, NOW, False)

    assert accepted == (terms, privacy)
    assert len(terms.content_sha256) == 64


def test_valid_privacy_notice_is_acknowledged_separately():
    terms, privacy, registry, supplied = make_documents()

    accepted = validate_acknowledgements(supplied, registry, NOW, False)

    assert accepted[0].document_type == TERMS_ACCEPTED
    assert accepted[1].document_type == PRIVACY_ACKNOWLEDGED
    assert accepted[1] == privacy


def test_unknown_document_version_is_rejected():
    terms, privacy, registry, supplied = make_documents()
    supplied[TERMS_ACCEPTED] = "unknown-version"

    with pytest.raises(ValueError, match=DOCUMENT_VERSION_INVALID):
        validate_acknowledgements(supplied, registry, NOW, False)


def test_invalid_document_type_is_rejected():
    with pytest.raises(ValueError, match=DOCUMENT_VERSION_INVALID):
        build_document_version(
            "test-id",
            "marketing-consent",
            "1",
            NOW,
            b"synthetic",
            "test-fixture:invalid-type",
            synthetic=True,
        )


def test_invalid_hash_is_rejected():
    terms, privacy, registry, supplied = make_documents()
    registry[TERMS_ID] = replace(terms, content_sha256="0" * 64)

    with pytest.raises(ValueError, match=DOCUMENT_VERSION_INVALID):
        validate_acknowledgements(supplied, registry, NOW, False)


def test_modified_document_content_is_rejected():
    terms, privacy, registry, supplied = make_documents()
    registry[TERMS_ID] = replace(terms, content=b"CHANGED SYNTHETIC TEST TERMS")

    with pytest.raises(ValueError, match=DOCUMENT_VERSION_INVALID):
        validate_acknowledgements(supplied, registry, NOW, False)


def test_missing_acknowledgement_is_rejected():
    terms, privacy, registry, supplied = make_documents()
    del supplied[PRIVACY_ACKNOWLEDGED]

    with pytest.raises(ValueError, match=DOCUMENT_VERSION_INVALID):
        validate_acknowledgements(supplied, registry, NOW, False)


def test_empty_registry_fails_closed():
    terms, privacy, registry, supplied = make_documents()

    with pytest.raises(ValueError, match=DOCUMENT_REGISTRY_EMPTY):
        validate_acknowledgements(supplied, PRODUCTION_DOCUMENT_REGISTRY, NOW, True)


def test_future_effective_document_is_rejected():
    terms, privacy, registry, supplied = make_documents()
    registry[TERMS_ID] = replace(terms, effective_at=NOW + timedelta(seconds=1))

    with pytest.raises(ValueError, match=DOCUMENT_VERSION_INVALID):
        validate_acknowledgements(supplied, registry, NOW, False)


def test_naive_timestamp_is_rejected():
    terms, privacy, registry, supplied = make_documents()

    with pytest.raises(ValueError, match=DOCUMENT_VERSION_INVALID):
        validate_acknowledgements(supplied, registry, datetime(2026, 12, 14), False)


def test_document_builder_rejects_a_naive_effective_time():
    with pytest.raises(ValueError, match=DOCUMENT_VERSION_INVALID):
        build_document_version(
            "test-id",
            TERMS_ACCEPTED,
            "1-test",
            datetime(2026, 12, 14),
            b"SYNTHETIC TEST TERMS",
            "test-fixture:terms",
            synthetic=True,
        )


def test_terms_and_privacy_document_types_cannot_be_swapped():
    terms, privacy, registry, supplied = make_documents()
    supplied[TERMS_ACCEPTED] = PRIVACY_ID
    supplied[PRIVACY_ACKNOWLEDGED] = TERMS_ID

    with pytest.raises(ValueError, match=DOCUMENT_VERSION_INVALID):
        validate_acknowledgements(supplied, registry, NOW, False)


def test_synthetic_documents_are_rejected_in_production_mode():
    terms, privacy, registry, supplied = make_documents()

    with pytest.raises(ValueError, match=DOCUMENT_VERSION_INVALID):
        validate_acknowledgements(supplied, registry, NOW, True)


def test_production_registry_is_empty_and_immutable():
    assert len(PRODUCTION_DOCUMENT_REGISTRY) == 0
    with pytest.raises(TypeError):
        PRODUCTION_DOCUMENT_REGISTRY[TERMS_ID] = make_documents()[0]


@pytest.mark.parametrize(
    "supplied,registry,now,production",
    [
        (None, {}, NOW, False),
        ({TERMS_ACCEPTED: TERMS_ID}, {}, NOW, False),
        ({TERMS_ACCEPTED: TERMS_ID, PRIVACY_ACKNOWLEDGED: PRIVACY_ID}, None, NOW, False),
        ({TERMS_ACCEPTED: TERMS_ID, PRIVACY_ACKNOWLEDGED: PRIVACY_ID}, {}, NOW, "yes"),
    ],
)
def test_malformed_inputs_fail_closed(supplied, registry, now, production):
    with pytest.raises(ValueError):
        validate_acknowledgements(supplied, registry, now, production)
