"""Pinned SQL contract for the unregistered activation MFA verifier candidate."""

from carelog.database.postgres_migrations.v024_activation_functions import (
    COMPLETE_ACCOUNT_ACTIVATION_BODY,
)

BINDINGS_TABLE = "activation_authenticator_bindings"

# Reuse the reviewed lock order and process predicates from v024. The new
# write statements are validated against independent, literal fingerprints.
_EVIDENCE_START = "    -- The decision and every write, in one statement and one snapshot."
_MFA_START = "          -- MFA: a pending authenticator of this identity, enrollment open on"


def _partition_once(body, marker):
    if body.count(marker) != 1:
        raise RuntimeError("Unexpected v024 activation function source")
    return body.split(marker, 1)


_LOCKS, _DECISION = _partition_once(COMPLETE_ACCOUNT_ACTIVATION_BODY, _EVIDENCE_START)
_PROCESS_EVIDENCE, _ = _partition_once(_EVIDENCE_START + _DECISION, _MFA_START)
_FACTOR_OWNER = "                AND mf.user_id = a.user_id\n"
_BEFORE_FACTOR, _AFTER_FACTOR = _partition_once(COMPLETE_ACCOUNT_ACTIVATION_BODY, _FACTOR_OWNER)

_NO_ACTIVE_FACTOR = """
          AND NOT EXISTS (
              SELECT 1
              FROM public.mfa_authenticator_activations AS act
              WHERE act.user_id = a.user_id
                AND NOT EXISTS (
                    SELECT 1
                    FROM public.mfa_authenticator_revocations AS rev
                    WHERE rev.authenticator_id = act.authenticator_id
                )
          )
"""

START_BODY = _LOCKS + _PROCESS_EVIDENCE + _NO_ACTIVE_FACTOR + """
          -- The app uses ids below 2^62 to bind the seed's encrypted envelope.
          AND p_authenticator_id > 0
          AND p_authenticator_id < 4611686018427387904
          -- Match MAX_PENDING_ENROLLMENTS from the existing MFA policy.
          AND (
              SELECT count(*)
              FROM public.mfa_authenticators AS pending
              WHERE pending.user_id = a.user_id
                AND pending.enrollment_expires_at > (clk.now_tz AT TIME ZONE 'UTC')
                AND NOT EXISTS (
                    SELECT 1 FROM public.mfa_authenticator_activations AS act
                    WHERE act.authenticator_id = pending.id
                )
                AND NOT EXISTS (
                    SELECT 1 FROM public.mfa_authenticator_revocations AS rev
                    WHERE rev.authenticator_id = pending.id
                )
          ) < 3
    ),
    enrolled AS (
        INSERT INTO public.mfa_authenticators (
            id, user_id, kind, aad_version, dek_id, provider_id, kek_id, kek_version,
            wrapped_key, payload, created_at, enrollment_expires_at
        )
        SELECT p_authenticator_id, e.user_id, 'totp', p_aad_version, p_dek_id,
               p_provider_id, p_kek_id, p_kek_version, p_wrapped_key, p_payload,
               (clk.now_tz AT TIME ZONE 'UTC'),
               (clk.now_tz AT TIME ZONE 'UTC') + INTERVAL '5 minutes'
        FROM evidence AS e
        CROSS JOIN clock AS clk
        ON CONFLICT (id) DO NOTHING
        RETURNING id, enrollment_expires_at
    ),
    binding AS (
        INSERT INTO public.activation_authenticator_bindings (activation_id, authenticator_id)
        SELECT e.activation_id, f.id FROM evidence AS e CROSS JOIN enrolled AS f
        RETURNING authenticator_id
    )
    SELECT f.enrollment_expires_at FROM enrolled AS f
    JOIN binding AS b ON b.authenticator_id = f.id;
"""

READ_BODY = _PROCESS_EVIDENCE + _NO_ACTIVE_FACTOR + """
    )
    SELECT pg_catalog.jsonb_build_object(
        'id', f.id, 'user_id', f.user_id, 'version', f.version,
        'aad_version', f.aad_version, 'dek_id', pg_catalog.encode(f.dek_id, 'hex'),
        'provider_id', f.provider_id, 'kek_id', f.kek_id, 'kek_version', f.kek_version,
        'wrapped_key', pg_catalog.encode(f.wrapped_key, 'hex'),
        'payload', pg_catalog.encode(f.payload, 'hex'),
        'material_version', (SELECT MAX(material_version) FROM public.recovery_digest_keys)
    )
    FROM evidence AS e
    JOIN public.activation_authenticator_bindings AS b ON b.activation_id = e.activation_id
    JOIN public.mfa_authenticators AS f ON f.id = b.authenticator_id AND f.user_id = e.user_id
    CROSS JOIN clock AS clk
    WHERE f.id = p_authenticator_id AND f.kind = 'totp'
      AND f.enrollment_expires_at > (clk.now_tz AT TIME ZONE 'UTC')
      AND NOT EXISTS (
          SELECT 1 FROM public.mfa_authenticator_activations AS act
          WHERE act.authenticator_id = f.id
      )
      AND NOT EXISTS (
          SELECT 1 FROM public.mfa_authenticator_revocations AS rev
          WHERE rev.authenticator_id = f.id
      );
"""

COMPLETE_BODY = _BEFORE_FACTOR + _FACTOR_OWNER + """
                AND mf.version = p_authenticator_version
                AND EXISTS (
                    SELECT 1 FROM public.activation_authenticator_bindings AS b
                    WHERE b.activation_id = a.id AND b.authenticator_id = mf.id
                )
""" + _AFTER_FACTOR

DEFINITIONS = (
    (
        "start_activation_enrollment",
        (
            ("p_process_token", "bytea"), ("p_authenticator_id", "bigint"),
            ("p_aad_version", "integer"), ("p_dek_id", "bytea"),
            ("p_provider_id", "text"), ("p_kek_id", "text"), ("p_kek_version", "integer"),
            ("p_wrapped_key", "bytea"), ("p_payload", "bytea"),
        ),
        "bytea, bigint, integer, bytea, text, text, integer, bytea, bytea",
        "timestamp without time zone",
        START_BODY,
    ),
    (
        "read_activation_authenticator",
        (("p_process_token", "bytea"), ("p_authenticator_id", "bigint")),
        "bytea, bigint",
        "jsonb",
        READ_BODY,
    ),
    (
        "complete_verified_activation",
        (
            ("p_process_token", "bytea"), ("p_authenticator_id", "bigint"),
            ("p_authenticator_version", "integer"), ("p_time_step", "bigint"),
            ("p_material_version", "integer"), ("p_code_digests", "bytea[]"),
        ),
        "bytea, bigint, integer, bigint, integer, bytea[]",
        "integer",
        COMPLETE_BODY,
    ),
)

FUNCTIONS = ()
for _name, _parameters, _arguments, _result, _body in DEFINITIONS:
    FUNCTIONS += ((_name, _arguments),)

EXPECTED_FUNCTIONS = {
    "start_activation_enrollment": (
        "bytea, bigint, integer, bytea, text, text, integer, bytea, bytea",
        "timestamp without time zone",
        "47b124c4d2305c0f9c9ae70aaf894db35328491a5621f7085e1785f1fc6c021b",
    ),
    "read_activation_authenticator": (
        "bytea, bigint", "jsonb",
        "ae405137dc233522f6ae62851672e45a53e9b639fe47452d749f5b987e801137",
    ),
    "complete_verified_activation": (
        "bytea, bigint, integer, bigint, integer, bytea[]", "integer",
        "8ec0a82535b37e87ba9bc1953d414dd4cf4bee1448047296ad2a38c6894ea250",
    ),
}

ADDITIONAL_PRIVILEGES = {
    "mfa_authenticators": {
        "SELECT": (
            "version", "aad_version", "dek_id", "provider_id",
            "kek_id", "kek_version", "wrapped_key", "payload",
        ),
        "INSERT": (
            "id", "user_id", "kind", "aad_version", "dek_id", "provider_id",
            "kek_id", "kek_version", "wrapped_key", "payload", "created_at",
            "enrollment_expires_at",
        ),
    },
    BINDINGS_TABLE: {
        "SELECT": ("activation_id", "authenticator_id"),
        "INSERT": ("activation_id", "authenticator_id"),
    },
}


def definer_privileges(baseline):
    merged = dict(baseline)
    for table, additions in ADDITIONAL_PRIVILEGES.items():
        existing = dict(merged.get(table, {}))
        for operation, columns in additions.items():
            existing[operation] = existing.get(operation, ()) + columns
        merged[table] = existing
    return merged
