"""Validated audit events for account document acknowledgements."""

from dataclasses import dataclass
import hashlib
from datetime import datetime
from typing import Mapping

from carelog.security.acceptance_documents import DocumentVersion
from carelog.security.acceptance_documents import PRODUCTION_DOCUMENT_REGISTRY
from carelog.security.acceptance_documents import PRIVACY_ACKNOWLEDGED
from carelog.security.acceptance_documents import TERMS_ACCEPTED
from carelog.security.acceptance_documents import validate_acknowledgements

EVENT_TYPES = (TERMS_ACCEPTED, PRIVACY_ACKNOWLEDGED)
EVENT_ERROR = "invalid document acknowledgement event"


@dataclass(frozen=True, slots=True)
class AcceptanceEvent:
    user_id: int
    invitation_id: int
    document_type: str
    document_version_id: str
    document_sha256: str
    event_type: str


def make_acceptance_event(
    user_id: object,
    invitation_id: object,
    document: object,
) -> AcceptanceEvent:
    if type(user_id) is not int or user_id < 1:
        raise ValueError(EVENT_ERROR)
    if type(invitation_id) is not int or invitation_id < 1:
        raise ValueError(EVENT_ERROR)
    if type(document) is not DocumentVersion:
        raise ValueError(EVENT_ERROR)
    if document.document_type not in EVENT_TYPES:
        raise ValueError(EVENT_ERROR)
    if type(document.document_id) is not str or len(document.document_id) == 0:
        raise ValueError(EVENT_ERROR)
    if not _is_sha256_hex(document.content_sha256):
        raise ValueError(EVENT_ERROR)
    if type(document.content) is not bytes:
        raise ValueError(EVENT_ERROR)
    if hashlib.sha256(document.content).hexdigest() != document.content_sha256:
        raise ValueError(EVENT_ERROR)
    return AcceptanceEvent(
        user_id=user_id,
        invitation_id=invitation_id,
        document_type=document.document_type,
        document_version_id=document.document_id,
        document_sha256=document.content_sha256,
        event_type=document.document_type,
    )


def prepare_acceptance_events(
    user_id: object,
    invitation_id: object,
    supplied: object,
    now: datetime,
    production: bool,
    registry: Mapping[str, DocumentVersion] = PRODUCTION_DOCUMENT_REGISTRY,
) -> tuple[AcceptanceEvent, AcceptanceEvent]:
    """Validate the pinned documents and build their separate audit events.

    The caller must persist both events in the same transaction that redeems
    the invitation. This helper performs no database work.
    """
    documents = validate_acknowledgements(supplied, registry, now, production)
    terms_event = make_acceptance_event(user_id, invitation_id, documents[0])
    privacy_event = make_acceptance_event(user_id, invitation_id, documents[1])
    return (terms_event, privacy_event)


def _is_sha256_hex(value: object) -> bool:
    if type(value) is not str or len(value) != 64:
        return False
    for character in value:
        if character not in "0123456789abcdef":
            return False
    return True
