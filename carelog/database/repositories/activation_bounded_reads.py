"""Parameterized calls to the candidate's bounded activation pre-reads."""

from datetime import datetime

from psycopg import Cursor

from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.auth_statement import execute_auth_statement

INVITATION_SUMMARY_KEYS = (
    "kind",
    "is_open",
    "organization_is_active",
    "organization_name",
    "role",
    "expires_at",
    "account_is_active",
)
ACTIVATION_PROCESS_KEYS = ("user_id", "is_open")

KIND_BOOTSTRAP = "bootstrap"
KIND_MEMBER = "member"
KIND_STANDALONE = "standalone"
INVITATION_KINDS = (KIND_BOOTSTRAP, KIND_MEMBER, KIND_STANDALONE)

# NULL unless the invitation is open.
INVITATION_DETAIL_KEYS = (
    "organization_is_active",
    "organization_name",
    "role",
    "expires_at",
    "account_is_active",
)
# NULL unless the invitation is open and usable.
INVITATION_DISPLAY_KEYS = (
    "organization_name",
    "role",
    "expires_at",
    "account_is_active",
)


def read_invitation_summary(cursor: Cursor, invitation_token: bytes) -> dict | None:
    # Used by the "activation" database capability (SEC-V1-04F-R03D, F-05).
    # A NON-AUTHORITATIVE read: the SECURITY DEFINER function verifies the RAW
    # invitation token inside the database and returns only the kind, whether
    # the invitation is open, the organization's active flag and name, the
    # role, the expiry and whether the invited address has an ACTIVE
    # identity. Never an id, an address or a digest. A closed invitation
    # shows only its kind; an open member invitation of an inactive
    # organization shows only that the organization is inactive; every
    # other field is then None. The decision is made
    # again by the deciding definer functions after their locks. The raw
    # token is a bind parameter, never part of the SQL text and never logged;
    # the caller checked the transport first. Returns None for every unknown
    # or malformed token. A result of any other shape raises
    # AuthStatementError (a 503), never a partial answer.
    execute_auth_statement(
        cursor,
        "SELECT carelog_definer.read_invitation_summary(%s::bytea)",
        (invitation_token,)
    )

    result = cursor.fetchone()

    if result is None:
        return None
    if result[0] is None:
        return None

    stored = _require_keys(result[0], INVITATION_SUMMARY_KEYS)

    if type(stored["kind"]) is not str:
        raise AuthStatementError(None)
    if stored["kind"] not in INVITATION_KINDS:
        raise AuthStatementError(None)
    _require_bool(stored["is_open"])

    # Minimal disclosure (R03D-R1): a closed invitation shows nothing but its
    # kind and that it is closed.
    if stored["is_open"] is False:
        _require_none(stored, INVITATION_DETAIL_KEYS)
        return {
            "kind": stored["kind"],
            "is_open": False,
            "organization_is_active": None,
            "organization_name": None,
            "role": None,
            "expires_at": None,
            "account_is_active": None,
        }

    # Bootstrap and standalone invitations have no organization. A member
    # invitation always tells whether its organization is active.
    if stored["kind"] in (KIND_BOOTSTRAP, KIND_STANDALONE):
        if stored["organization_is_active"] is not None:
            raise AuthStatementError(None)
    else:
        _require_bool(stored["organization_is_active"])

    # An open member invitation of an inactive organization shows nothing
    # more: it is unusable.
    if stored["organization_is_active"] is False:
        _require_none(stored, INVITATION_DISPLAY_KEYS)
        return {
            "kind": stored["kind"],
            "is_open": True,
            "organization_is_active": False,
            "organization_name": None,
            "role": None,
            "expires_at": None,
            "account_is_active": None,
        }

    _require_bool(stored["account_is_active"])
    for name in ("organization_name", "role"):
        if stored[name] is not None:
            if type(stored[name]) is not str:
                raise AuthStatementError(None)

    # jsonb carries the timestamp without time zone as ISO 8601 text. It is
    # turned back into the naive UTC datetime of the column.
    if type(stored["expires_at"]) is not str:
        raise AuthStatementError(None)
    expires_at = None
    invalid_time = False
    try:
        expires_at = datetime.fromisoformat(stored["expires_at"])
    except ValueError:
        invalid_time = True
    if invalid_time:
        raise AuthStatementError(None)
    if expires_at.tzinfo is not None:
        raise AuthStatementError(None)

    return {
        "kind": stored["kind"],
        "is_open": stored["is_open"],
        "organization_is_active": stored["organization_is_active"],
        "organization_name": stored["organization_name"],
        "role": stored["role"],
        "expires_at": expires_at,
        "account_is_active": stored["account_is_active"],
    }


def read_activation_process(cursor: Cursor, process_token: bytes) -> dict | None:
    # Used by the "verifier" database capability (SEC-V1-04F-R03D, F-05),
    # which already carries the raw process token; the activation login never
    # receives one. A NON-AUTHORITATIVE read: the SECURITY DEFINER function
    # verifies the RAW process token inside the database and returns only the
    # identity of an open process and whether it is open (user_id is None
    # for a process that is not open, R03D-R2). The decision is made
    # again by the bound MFA functions. The raw token is a bind parameter,
    # never part of the SQL text and never logged; the caller checked the
    # transport first. Returns None for every unknown or malformed token. A
    # result of any other shape raises AuthStatementError (a 503).
    execute_auth_statement(
        cursor,
        "SELECT carelog_definer.read_activation_process(%s::bytea)",
        (process_token,)
    )

    result = cursor.fetchone()

    if result is None:
        return None
    if result[0] is None:
        return None

    stored = _require_keys(result[0], ACTIVATION_PROCESS_KEYS)

    _require_bool(stored["is_open"])
    if stored["is_open"] is True:
        if type(stored["user_id"]) is not int:
            raise AuthStatementError(None)
    else:
        if stored["user_id"] is not None:
            raise AuthStatementError(None)

    return {
        "user_id": stored["user_id"],
        "is_open": stored["is_open"],
    }


def _require_keys(stored: object, expected_keys: tuple) -> dict:
    # Exactly the expected keys, nothing more and nothing less.
    if type(stored) is not dict:
        raise AuthStatementError(None)
    if len(stored) != len(expected_keys):
        raise AuthStatementError(None)
    for key in expected_keys:
        if key not in stored:
            raise AuthStatementError(None)
    return stored


def _require_bool(value: object) -> None:
    if type(value) is not bool:
        raise AuthStatementError(None)


def _require_none(stored: dict, keys: tuple) -> None:
    # Every named field must be None (minimal disclosure).
    for key in keys:
        if stored[key] is not None:
            raise AuthStatementError(None)
