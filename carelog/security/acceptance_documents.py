"""Pinned document versions used by invitation redemption.

The production registry is intentionally empty until the owner approves the
immutable legal documents. Tests may pass a separate synthetic registry.
Privacy-notice acknowledgement records receipt and review only; it is not a
GDPR consent or a statement of lawful basis.
"""

from dataclasses import dataclass
from datetime import datetime
import hashlib
from types import MappingProxyType
from typing import Mapping

TERMS_ACCEPTED = "terms_accepted"
PRIVACY_ACKNOWLEDGED = "privacy_acknowledged"
DOCUMENT_TYPES = (TERMS_ACCEPTED, PRIVACY_ACKNOWLEDGED)
DOCUMENT_REGISTRY_EMPTY = "accepted document registry is empty"
DOCUMENT_VERSION_INVALID = "accepted document version is not available"


@dataclass(frozen=True, slots=True)
class DocumentVersion:
    document_id: str
    document_type: str
    version: str
    effective_at: datetime
    content: bytes
    content_sha256: str
    immutable_reference: str
    synthetic: bool = False


def build_document_version(
    document_id: str,
    document_type: str,
    version: str,
    effective_at: datetime,
    content: bytes,
    immutable_reference: str,
    synthetic: bool = False,
) -> DocumentVersion:
    _validate_text(document_id)
    _validate_text(version)
    _validate_text(immutable_reference)
    if document_type not in DOCUMENT_TYPES:
        raise ValueError(DOCUMENT_VERSION_INVALID)
    if not _is_aware_datetime(effective_at):
        raise ValueError(DOCUMENT_VERSION_INVALID)
    if type(content) is not bytes or len(content) == 0:
        raise ValueError(DOCUMENT_VERSION_INVALID)
    if type(synthetic) is not bool:
        raise ValueError(DOCUMENT_VERSION_INVALID)
    return DocumentVersion(
        document_id,
        document_type,
        version,
        effective_at,
        content,
        hashlib.sha256(content).hexdigest(),
        immutable_reference,
        synthetic,
    )


def validate_acknowledgements(
    supplied: Mapping[str, str],
    registry: Mapping[str, DocumentVersion],
    now: datetime,
    production: bool,
) -> tuple[DocumentVersion, DocumentVersion]:
    versions = current_documents(registry, now, production)
    require_version_ids(supplied, versions)
    return versions


def require_version_ids(
    supplied: object,
    versions: tuple[DocumentVersion, DocumentVersion],
) -> None:
    if type(supplied) is not dict or set(supplied) != set(DOCUMENT_TYPES):
        raise ValueError(DOCUMENT_VERSION_INVALID)
    for document in versions:
        version_id = supplied.get(document.document_type)
        if type(version_id) is not str or version_id != document.document_id:
            raise ValueError(DOCUMENT_VERSION_INVALID)


def current_documents(
    registry: Mapping[str, DocumentVersion],
    now: datetime,
    production: bool,
) -> tuple[DocumentVersion, DocumentVersion]:
    """Validate the entire active release, including metadata shown before acceptance."""
    if type(registry) not in (dict, type(MappingProxyType({}))):
        raise ValueError(DOCUMENT_VERSION_INVALID)
    if len(registry) == 0:
        raise ValueError(DOCUMENT_REGISTRY_EMPTY)
    # History belongs in the audit ledger. Never let a client pick an older
    # version from a registry containing more than one release.
    if len(registry) != len(DOCUMENT_TYPES):
        raise ValueError(DOCUMENT_VERSION_INVALID)
    if not _is_aware_datetime(now) or type(production) is not bool:
        raise ValueError(DOCUMENT_VERSION_INVALID)

    versions = {}
    for version_id, document in registry.items():
        _validate_text(version_id)
        if type(document) is not DocumentVersion:
            raise ValueError(DOCUMENT_VERSION_INVALID)
        _validate_text(document.document_id)
        if document.document_id != version_id:
            raise ValueError(DOCUMENT_VERSION_INVALID)
        _validate_text(document.version)
        _validate_text(document.immutable_reference)
        if type(document.document_type) is not str or document.document_type not in DOCUMENT_TYPES:
            raise ValueError(DOCUMENT_VERSION_INVALID)
        if document.document_type in versions:
            raise ValueError(DOCUMENT_VERSION_INVALID)
        if not _is_aware_datetime(document.effective_at):
            raise ValueError(DOCUMENT_VERSION_INVALID)
        if type(document.content) is not bytes or len(document.content) == 0:
            raise ValueError(DOCUMENT_VERSION_INVALID)
        if type(document.content_sha256) is not str:
            raise ValueError(DOCUMENT_VERSION_INVALID)
        if type(document.synthetic) is not bool:
            raise ValueError(DOCUMENT_VERSION_INVALID)
        if document.effective_at > now:
            raise ValueError(DOCUMENT_VERSION_INVALID)
        actual_hash = hashlib.sha256(document.content).hexdigest()
        if actual_hash != document.content_sha256:
            raise ValueError(DOCUMENT_VERSION_INVALID)
        if production and document.synthetic:
            raise ValueError(DOCUMENT_VERSION_INVALID)
        versions[document.document_type] = document
    return (versions[TERMS_ACCEPTED], versions[PRIVACY_ACKNOWLEDGED])


PRODUCTION_DOCUMENT_REGISTRY: Mapping[str, DocumentVersion] = MappingProxyType({})


def _validate_text(value: object) -> None:
    if type(value) is not str or len(value.strip()) == 0 or len(value) > 200:
        raise ValueError(DOCUMENT_VERSION_INVALID)
    if value.strip() != value or not value.isprintable():
        raise ValueError(DOCUMENT_VERSION_INVALID)


def _is_aware_datetime(value: object) -> bool:
    if type(value) is not datetime:
        return False
    if value.tzinfo is None:
        return False
    return value.utcoffset() is not None
