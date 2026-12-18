"""A synthetic, immutable two-document release for disposable PostgreSQL only."""

from datetime import datetime
from datetime import timezone
from types import MappingProxyType

from carelog.security import acceptance_documents as documents

EFFECTIVE = datetime(2020, 1, 1, tzinfo=timezone.utc)
TERMS = documents.build_document_version(
    "test-terms-v1", documents.TERMS_ACCEPTED, "terms-1", EFFECTIVE,
    b"SYNTHETIC TEST TERMS ONLY", "test-fixture:terms-v1", synthetic=True,
)
PRIVACY = documents.build_document_version(
    "test-privacy-v2", documents.PRIVACY_ACKNOWLEDGED, "notice-2", EFFECTIVE,
    b"SYNTHETIC TEST PRIVACY NOTICE ONLY", "test-fixture:privacy-v2", synthetic=True,
)
REGISTRY = MappingProxyType({TERMS.document_id: TERMS, PRIVACY.document_id: PRIVACY})
PINS = (TERMS.document_id, TERMS.content_sha256, PRIVACY.document_id, PRIVACY.content_sha256)


def acknowledgements():
    return {
        documents.TERMS_ACCEPTED: TERMS.document_id,
        documents.PRIVACY_ACKNOWLEDGED: PRIVACY.document_id,
    }


def accept_body(token):
    return {"invitation_token": token, "acknowledgements": acknowledgements()}


def install_test_documents(cursor, monkeypatch):
    assert cursor.connection.info.dbname.startswith("carelog_test_")
    monkeypatch.setattr(documents, "PRODUCTION_DOCUMENT_REGISTRY", REGISTRY)
    cursor.execute(
        """
        INSERT INTO public.account_document_policy (
            release_key, terms_id, terms_hash, privacy_id, privacy_hash, effective_at
        )
        VALUES (1, %s, %s, %s, %s, %s)
        """,
        (*PINS, EFFECTIVE.replace(tzinfo=None)),
    )
