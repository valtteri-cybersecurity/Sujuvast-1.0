"""PostgreSQL invitation decisions with mandatory, release-pinned audit events.

Keep the historical function bodies immutable. Build the new decisions from
their reviewed lock, token, session and MFA predicates. A missing source
marker or a changed fingerprint aborts installation.
"""

from carelog.database.postgres_migrations import activation_verifier_mfa_sql as mfa
from carelog.database.postgres_migrations import activation_verifier_read_sql as reads
from carelog.database.postgres_migrations import activation_verifier_session_sql as session
from carelog.database.postgres_migrations import standalone_invitation_candidate as standalone
from carelog.database.postgres_migrations import v024_activation_functions as original

DOCUMENT_PARAMETERS = (
    ("p_terms_id", "text"),
    ("p_terms_hash", "text"),
    ("p_privacy_id", "text"),
    ("p_privacy_hash", "text"),
)
DOCUMENT_ARGUMENTS = ", text, text, text, text"
ADDITIONAL_PRIVILEGES = {
    "account_document_policy": {
        "SELECT": (
            "terms_id", "terms_hash", "privacy_id", "privacy_hash", "effective_at",
        ),
    },
    "account_document_events": {
        "SELECT": ("user_id", "invitation_id", "document_type"),
        "INSERT": (
            "user_id", "invitation_id", "document_type", "document_version_id",
            "document_sha256", "event_type", "occurred_at",
        ),
    },
}

# One deployment-owned release. No active row means no grant of evidence.
# Do not read the pins from the request or from previous audit events.
_APPROVAL = """    approved AS MATERIALIZED (
        SELECT 1
        FROM public.account_document_policy AS policy
        CROSS JOIN clock AS clk
        WHERE policy.terms_id = p_terms_id
          AND policy.terms_hash = p_terms_hash
          AND policy.privacy_id = p_privacy_id
          AND policy.privacy_hash = p_privacy_hash
          AND policy.effective_at <= (clk.now_tz AT TIME ZONE 'UTC')
    ),
"""

# A single insert takes the identity and invitation ONLY from the successful
# consumption. No ON CONFLICT: any conflict or constraint failure must abort
# the whole decision, including the credential or membership.
_EVENTS = """    events AS (
        INSERT INTO public.account_document_events (
            user_id, invitation_id, document_type, document_version_id,
            document_sha256, event_type, occurred_at
        )
        SELECT c.user_id, c.invitation_id, doc.kind, doc.version_id,
               doc.digest, doc.kind, (clk.now_tz AT TIME ZONE 'UTC')
        FROM consumption AS c
        CROSS JOIN clock AS clk
        CROSS JOIN (VALUES
            ('terms_accepted', p_terms_id, p_terms_hash),
            ('privacy_acknowledged', p_privacy_id, p_privacy_hash)
        ) AS doc(kind, version_id, digest)
        RETURNING 1
    ),
"""

# A pre-upgrade activation or acceptance without both events must never be
# usable as a continuation of the new flow. UNIQUE and CHECK on the ledger
# allow exactly one event of each kind per invitation.
_EVENT_PROOF = """AND (
              SELECT pg_catalog.count(DISTINCT proof.document_type)
              FROM public.account_document_events AS proof
              WHERE proof.invitation_id = a.invitation_id
                AND proof.user_id = a.user_id
          ) = 2"""


def _require_platform_guard(body):
    # The preceding UPDATE or FOR UPDATE can match zero rows. Every write
    # depends on the decision clock, so a missing guard must yield no clock
    # row. Distinguish that outage from an ordinary refusal in the result.
    clock = "        SELECT pg_catalog.clock_timestamp() AS now_tz"
    return standalone._replace_once(
        body, clock, clock + "\n        FROM public.platform_guard WHERE id = 1",
    )


def _documented_function(source, new_name, result_query):
    name, parameters, arguments, result_type, body = source
    body = standalone._standalone_v024_body(name, body)
    body = _require_platform_guard(body)
    body = standalone._replace_once(body, "    evidence AS (", _APPROVAL + "    evidence AS (")
    body = standalone._replace_once(
        body, "          AND pg_catalog.octet_length(p_invitation_token) = 32",
        "          AND pg_catalog.octet_length(p_invitation_token) = 32\n"
        "          AND EXISTS (SELECT 1 FROM approved)",
    )
    body = standalone._replace_once(
        body, "        RETURNING invitation_id\n    ),\n",
        "        RETURNING invitation_id, user_id\n    ),\n" + _EVENTS,
    )
    # NULL is a normal refusal, -1 is a configuration or ledger failure.
    # Neither result commits. The transaction runner alone owns commit.
    body = standalone._replace_once(
        body, result_query + ";",
        "SELECT CASE\n"
        "        WHEN NOT EXISTS (SELECT 1 FROM approved) THEN -1\n"
        "        WHEN NOT EXISTS (SELECT 1 FROM consumption) THEN NULL\n"
        "        WHEN (SELECT pg_catalog.count(*) FROM events) <> 2 THEN -1\n"
        "        ELSE (" + result_query + ")\n"
        "    END;",
    )
    return (new_name, parameters + DOCUMENT_PARAMETERS, arguments + DOCUMENT_ARGUMENTS, result_type, body)


def _continuation(source):
    name, parameters, arguments, result_type, body = source
    if name == "read_verified_acceptance":
        marker = "          AND c.mode = 'acceptance'"
        proof = _EVENT_PROOF.replace("a.invitation_id", "c.invitation_id").replace("a.user_id", "c.user_id")
        body = standalone._replace_once(body, marker, marker + "\n          " + proof)
    elif name in ("read_invitation_summary", "read_activation_process"):
        body = standalone._standalone_read_body(body)
        if name == "read_activation_process":
            marker = "a.expires_at > (clk.now_tz AT TIME ZONE 'UTC')"
            body = standalone._replace_once(body, marker, marker + "\n                " + _EVENT_PROOF)
    else:
        body = standalone._standalone_v024_body(name, body)
        marker = "          AND a.expires_at > (clk.now_tz AT TIME ZONE 'UTC')"
        body = standalone._replace_once(body, marker, marker + "\n          " + _EVENT_PROOF)
        if name in ("start_activation_enrollment", "complete_verified_activation"):
            body = _require_platform_guard(body)
            # Preserve the signatures. A missing guard has a distinct
            # out-of-domain result that the repository treats as an error.
            failure = "-1"
            if name == "start_activation_enrollment":
                failure = "TIMESTAMP '0001-01-01'"
            if not body.rstrip().endswith(";"):
                raise RuntimeError("Unexpected activation decision")
            body = (
                body.rstrip()[:-1] + "\n    UNION ALL SELECT " + failure
                + " WHERE NOT EXISTS (SELECT 1 FROM clock);\n"
            )
    return (name, parameters, arguments, result_type, body)


REDEMPTION = _documented_function(
    original.DEFINER_FUNCTIONS[0], "redeem_documented_invitation", "SELECT p.id\n    FROM process AS p"
)
ACCEPTANCE = _documented_function(
    session.DEFINITIONS[0], "accept_documented_invitation",
    "SELECT m.organization_id\n    FROM membership AS m",
)
NEW_FUNCTIONS = (REDEMPTION, ACCEPTANCE)
REPLACEMENTS = ()
for _source in mfa.DEFINITIONS + reads.DEFINITIONS + (session.DEFINITIONS[1],):
    REPLACEMENTS += (_continuation(_source),)


def signature(definition):
    return definition[0], definition[2]


VERIFIER_FUNCTIONS = (signature(REDEMPTION),) + mfa.FUNCTIONS + (reads.FUNCTIONS[1],)
ACTIVATION_FUNCTIONS = (signature(ACCEPTANCE), session.FUNCTIONS[1], reads.FUNCTIONS[0])

# Independent pins for pg_proc.prosrc, including the inherited guards.
EXPECTED_FUNCTIONS = {
    "redeem_documented_invitation": (
        "bytea, text, text, bytea, integer, text, text, text, text", "bigint",
        "eb206da387c20808f8731cc65e137d4142a2ff1e72cfae0cace17589d17dc02d",
    ),
    "accept_documented_invitation": (
        "bytea, integer, bytea, text, text, text, text", "integer",
        "57201d481e0f65f5f4eca7b9cb0f82e57250993cf58e10c773d6df9da59cb6b6",
    ),
    "start_activation_enrollment": (
        "bytea, bigint, integer, bytea, text, text, integer, bytea, bytea", "timestamp without time zone",
        "4b463c2eeb5b426bf33449d08b5901e3429132ba5e2943bfdd334a3b35045b45",
    ),
    "read_activation_authenticator": (
        "bytea, bigint", "jsonb",
        "c1d9fea8391142927a9811f0cde262a294eec3eafe9c21af7f3011c8c868835a",
    ),
    "complete_verified_activation": (
        "bytea, bigint, integer, bigint, integer, bytea[]", "integer",
        "7639c8b75fdaa29888b472b948d6b1cf65b6048cdb10b72822c9be0deafdb7c5",
    ),
    "read_invitation_summary": (
        "bytea", "jsonb",
        "744f8a67b46b65102dc8737610499339a16948d5981c7596974555545852ec59",
    ),
    "read_activation_process": (
        "bytea", "jsonb",
        "b4cfd30f4d90a463a48cd1347777cc6f4b11a71298be64b71da837f80919db73",
    ),
    "read_verified_acceptance": (
        "bytea, integer, bytea", "integer",
        "2ee10a9ad29b1c6a3e842d5474e4e9697ae6c653b94ddb2546a100487ab937e4",
    ),
}
