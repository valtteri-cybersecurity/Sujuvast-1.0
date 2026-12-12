"""Pinned SQL contract for the session proof of the activation verifier candidate.

SEC-V1-04F-R03C, finding F-03: the v024 function accept_invitation accepted the
STORED session digest as the proof of a session, so anybody who can read
sessions.token_digest could act as that session. Both functions below take the
RAW 32-byte session token instead and compute its purpose-bound digest inside
the database, exactly like the invitation and activation tokens. The stored
digest never works as an argument.
"""

from carelog.database.postgres_migrations.v024_activation_functions import (
    ACCEPT_INVITATION_BODY,
)

# The hex constants are the prefixes of the token digest:
# "carelog-token-v1" 0x00 <purpose> 0x00 (see carelog/security/tokens.py).
# 636172656c6f672d746f6b656e2d763100696e7669746174696f6e00 = "invitation"
# 636172656c6f672d746f6b656e2d76310073657373696f6e00 = "session"

# Reuse the reviewed v024 acceptance. Only the session proof is replaced; the
# locks, the clock, the session conditions and the writes stay the v024 text.
# The new bodies are validated against independent, literal fingerprints.
_SESSION_START = """          AND EXISTS (
              SELECT 1
              FROM public.sessions AS s
"""
_LEGACY_SESSION_PROOF = """              -- The session is proven by the purpose-bound digest of its
              -- token, which only the authenticated request can compute
              -- (SEC-V1-04F, F-03), never by its numeric id. Assurance aal2
              -- is the floor of every issued session (MINIMUM_ISSUE_ASSURANCE).
              WHERE s.token_digest = p_session_digest
                AND pg_catalog.octet_length(p_session_digest) = 32
"""
_MEMBERSHIP_GUARD = (
    "          -- Not an active member yet: an acceptance never changes the role\n"
)


def _partition_once(body, marker):
    if body.count(marker) != 1:
        raise RuntimeError("Unexpected v024 activation function source")
    return body.split(marker, 1)


_BEFORE_SESSION, _FROM_SESSION = _partition_once(ACCEPT_INVITATION_BODY, _SESSION_START)
_GAP, _AFTER_PROOF = _partition_once(_FROM_SESSION, _LEGACY_SESSION_PROOF)
if _GAP != "":
    raise RuntimeError("Unexpected v024 activation function source")
_SESSION_CONDITIONS, _AFTER_SESSION = _partition_once(_AFTER_PROOF, _MEMBERSHIP_GUARD)

_VERIFIED_SESSION_PROOF = """              -- The session is proven by its RAW token (32 bytes): its
              -- purpose-bound digest is computed here, inside the database,
              -- and compared with the stored one (SEC-V1-04F-R03C, F-03). The
              -- stored digest is never accepted as an argument, and the numeric
              -- id never proves a session. Assurance aal2 is the floor of
              -- every issued session (MINIMUM_ISSUE_ASSURANCE).
              WHERE s.token_digest = pg_catalog.sha256(
                        pg_catalog.decode('636172656c6f672d746f6b656e2d76310073657373696f6e00', 'hex')
                        || p_session_token)
                AND pg_catalog.octet_length(p_session_token) = 32
"""

# One text for the session conditions of both functions, so the replay check
# can never be weaker than the first acceptance.
_VERIFIED_SESSION = _SESSION_START + _VERIFIED_SESSION_PROOF + _SESSION_CONDITIONS

ACCEPT_BODY = _BEFORE_SESSION + _VERIFIED_SESSION + _MEMBERSHIP_GUARD + _AFTER_SESSION

READ_BODY = """
    -- The replay answer of an acceptance (SEC-V1-04F-R03C). A read only: no
    -- lock, no write, one statement and one snapshot on one fresh
    -- clock_timestamp() reading. The session is proven exactly as in
    -- accept_verified_invitation.
    WITH clock AS MATERIALIZED (
        SELECT pg_catalog.clock_timestamp() AS now_tz
    )
    SELECT i.organization_id
    FROM public.invitations AS i
    CROSS JOIN clock AS clk
    JOIN public.invitation_consumptions AS c
      ON c.invitation_id = i.id
    JOIN public.users AS u
      ON u.id = c.user_id
    WHERE i.token_digest = pg_catalog.sha256(
              pg_catalog.decode('636172656c6f672d746f6b656e2d763100696e7669746174696f6e00', 'hex')
              || p_invitation_token)
          AND pg_catalog.octet_length(p_invitation_token) = 32
          AND i.kind = 'member'
          -- Accepted by exactly this identity, which is still active.
          AND c.mode = 'acceptance'
          AND c.user_id = p_user_id
          AND u.is_active
          AND u.lifecycle_state = 'active'
""" + _VERIFIED_SESSION + """          -- The organization is still active, as for the first acceptance.
          AND EXISTS (
              SELECT 1
              FROM public.organizations AS o
              WHERE o.id = i.organization_id
                AND o.is_active
          )
          -- The membership of the acceptance is still active.
          AND EXISTS (
              SELECT 1
              FROM public.organization_memberships AS m
              WHERE m.organization_id = i.organization_id
                AND m.user_id = u.id
                AND m.is_active
          );
"""

for _body in (ACCEPT_BODY, READ_BODY):
    if "p_session_digest" in _body:
        raise RuntimeError("Unexpected v024 activation function source")

DEFINITIONS = (
    (
        "accept_verified_invitation",
        (
            ("p_invitation_token", "bytea"),
            ("p_user_id", "integer"),
            ("p_session_token", "bytea"),
        ),
        "bytea, integer, bytea",
        "integer",
        ACCEPT_BODY,
    ),
    (
        "read_verified_acceptance",
        (
            ("p_invitation_token", "bytea"),
            ("p_user_id", "integer"),
            ("p_session_token", "bytea"),
        ),
        "bytea, integer, bytea",
        "integer",
        READ_BODY,
    ),
)

FUNCTIONS = ()
for _name, _parameters, _arguments, _result, _definition_body in DEFINITIONS:
    FUNCTIONS += ((_name, _arguments),)

EXPECTED_FUNCTIONS = {
    "accept_verified_invitation": (
        "bytea, integer, bytea", "integer",
        "067f112a8cdab9452b71e0a0a851704cbf11ed2c59273225a04b944995d5b154",
    ),
    "read_verified_acceptance": (
        "bytea, integer, bytea", "integer",
        "03102f976ade4801ab63350010ac584704071138d6e368853004c0f23947df77",
    ),
}
